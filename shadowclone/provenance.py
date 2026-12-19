# Licensed under the Apache License, Version 2.0. See LICENSE.

"""Shared provenance-claim rule (contract provenance.v1).

One implementation, byte-identical in agent-reinstantiation (tools/) and
ShadowClone (shadowclone/). A Handoff (or any note) may carry claims in a
fenced block whose info string is "provenance", one JSON object per line:

    {"claim": "...", "source": "logs/x.md", "run_id": null,
     "sha256": "<64 hex>", "retrieved_at": "2026-12-04T22:00:00Z", "expires": null}

A claim is fresh only while the notes manifest still lists its source with the
same digest (and, when the file is read, the file still has that digest) and it
has not expired. Anything else is reported, never silently trusted. This module
parses and judges; it reads no files itself. Callers pass the parsed manifest
entries and, optionally, a function that hashes a source file.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

FIELDS = ("claim", "source", "run_id", "sha256", "retrieved_at", "expires")
STATUSES = ("fresh", "unknown_source", "stale", "file_mismatch", "expired", "future_dated")
FENCE = "provenance"
MAX_CLAIMS = 200
MAX_CLAIM_CHARS = 500
MAX_SOURCE_CHARS = 300
MAX_BLOCK_BYTES = 65536
CLOCK_SKEW = timedelta(minutes=5)

_HEX = re.compile(r"^[0-9a-f]{64}$")
_RUN_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_FENCE_OPEN = re.compile(r"^(`{3,}|~{3,})[ \t]*provenance[ \t]*$")
_ANY_FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
_CONTROL = re.compile("[\\x00-\\x1f\\x7f\\u2028\\u2029]")


def parse_stamp(value: object) -> datetime | None:
    """UTC timestamp YYYY-MM-DDTHH:MM:SSZ, or None if malformed."""
    if not isinstance(value, str) or not _STAMP.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def extract_blocks(text: str) -> tuple[list[str], list[str]]:
    """Return (claim lines, problems) from every ```provenance fence in a markdown text."""
    lines, problems = [], []
    fence = None
    size = 0
    for number, line in enumerate(text.splitlines(), 1):
        if fence is None:
            match = _FENCE_OPEN.match(line.strip())
            if match:
                fence = match.group(1)
            else:
                other = _ANY_FENCE.match(line.strip())
                if other and FENCE in other.group(2).casefold():
                    # "Provenance", "provenance json", "{provenance}": a reader may take these as claims, the check would not.
                    problems.append(f"line {number}: fence info string must be exactly '{FENCE}'")
            continue
        if line.strip().startswith(fence[0] * 3) and set(line.strip()) == {fence[0]} and len(line.strip()) >= len(fence):
            fence = None
            continue
        size += len(line.encode("utf-8")) + 1
        if size > MAX_BLOCK_BYTES:
            problems.append(f"provenance blocks exceed {MAX_BLOCK_BYTES} bytes")
            return lines, problems
        if line.strip():
            lines.append(line.strip())
    if fence is not None:
        problems.append("unclosed provenance fence")
    return lines, problems


def _source_problem(source: object) -> str | None:
    if not isinstance(source, str) or not source or len(source) > MAX_SOURCE_CHARS:
        return "source must be a non-empty relative path"
    if _CONTROL.search(source) or "\\" in source or source.startswith("/") or ":" in source.split("/")[0]:
        return "source must be a relative POSIX path"
    parts = source.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "source must not contain empty, '.' or '..' components"
    return None


def parse_claims(lines: list[str]) -> tuple[list[dict], list[str]]:
    """Validate claim lines. Returns (claims, problems); a malformed line is a problem, not a claim."""
    claims, problems = [], []
    if len(lines) > MAX_CLAIMS:
        return [], [f"more than {MAX_CLAIMS} provenance claims"]
    for index, line in enumerate(lines, 1):
        try:
            doc = json.loads(line)
        except (ValueError, RecursionError):
            problems.append(f"claim {index}: not one JSON object")
            continue
        if not isinstance(doc, dict) or set(doc) != set(FIELDS):
            problems.append(f"claim {index}: keys must be exactly {', '.join(FIELDS)}")
            continue
        claim = doc["claim"]
        if not isinstance(claim, str) or not claim.strip() or len(claim) > MAX_CLAIM_CHARS or _CONTROL.search(claim):
            problems.append(f"claim {index}: claim must be one line of 1-{MAX_CLAIM_CHARS} characters")
            continue
        problem = _source_problem(doc["source"])
        if problem:
            problems.append(f"claim {index}: {problem}")
            continue
        if doc["run_id"] is not None and not (isinstance(doc["run_id"], str) and _RUN_ID.match(doc["run_id"])):
            problems.append(f"claim {index}: run_id must be null or [A-Za-z0-9._-]{{1,128}}")
            continue
        if not isinstance(doc["sha256"], str) or not _HEX.match(doc["sha256"]):
            problems.append(f"claim {index}: sha256 must be 64 lowercase hex digits")
            continue
        retrieved = parse_stamp(doc["retrieved_at"])
        if retrieved is None:
            problems.append(f"claim {index}: retrieved_at must be YYYY-MM-DDTHH:MM:SSZ")
            continue
        if doc["expires"] is not None:
            expires = parse_stamp(doc["expires"])
            if expires is None or expires <= retrieved:
                problems.append(f"claim {index}: expires must be null or a later YYYY-MM-DDTHH:MM:SSZ")
                continue
        claims.append(doc)
    return claims, problems


def judge(claims: list[dict], manifest: dict, now: datetime, file_digest=None, is_private=None) -> list[dict]:
    """One verdict per claim: status (first failing reason, else fresh) plus all reasons.

    manifest maps relative path -> lowercase hex digest (the parsed notes manifest).
    file_digest(path) returns the current digest of a source or None if unreadable.
    is_private(path) returns True for private paths; those are refused as unknown_source.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    verdicts = []
    for index, claim in enumerate(claims, 1):
        reasons = []
        source = claim["source"]
        listed = None if (is_private and is_private(source)) else manifest.get(source)
        if listed is None:
            reasons.append("unknown_source")
        elif listed != claim["sha256"]:
            reasons.append("stale")
        elif file_digest is not None and file_digest(source) != claim["sha256"]:
            reasons.append("file_mismatch")
        if claim["expires"] is not None and now >= parse_stamp(claim["expires"]):
            reasons.append("expired")
        if parse_stamp(claim["retrieved_at"]) > now + CLOCK_SKEW:
            reasons.append("future_dated")
        verdicts.append({"index": index, "source": source, "status": reasons[0] if reasons else "fresh", "reasons": reasons})
    return verdicts


def make_claim(claim: str, source: str, sha256: str, retrieved_at: str, run_id: str | None = None, expires: str | None = None) -> dict:
    """Build one claim and validate it with the same rule a reader uses."""
    doc = {"claim": claim, "source": source, "run_id": run_id, "sha256": sha256, "retrieved_at": retrieved_at, "expires": expires}
    claims, problems = parse_claims([json.dumps(doc, ensure_ascii=False)])
    if problems:
        raise ValueError(problems[0])
    return claims[0]


def fence(claims: list[dict]) -> str:
    """Render claims as a fenced provenance block for a Handoff."""
    body = "".join(json.dumps(c, ensure_ascii=False, sort_keys=False) + "\n" for c in claims)
    return "```" + FENCE + "\n" + body + "```\n"
