# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Lean return packet (shadowclone.return_packet.v1) and the escalation bridge.

The full result and the raw artifacts stay in the export folder. A caller that
only needs the verified facts reads this packet instead: run id, spec hash, the
five evidence fields kept apart (supervisor status, the exact End line, exit
code, duration, postprocessor criteria), conflicts, completeness, null decision
placeholders and a pointer to the escalation. Facts are copied only after the
export folder verifies: manifest.json against the sibling manifest.sha256, then
every listed file against manifest.json. Nothing here calls a model, reads
outside the run folder, or decides success.

The sibling manifest.sha256 travels with the folder, so on its own it only
proves the folder is self-consistent. Whoever can rewrite the folder can
rewrite that line too. Pass the expected digest from outside the folder
(the run journal, a ledger) to get integrity "anchored"; otherwise the packet
says "self_consistent".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from shadowclone import provenance
from shadowclone.contract import ContractError, empty_decisions

PACKET_VERSION = "shadowclone.return_packet.v1"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
_HEX = re.compile(r"^[0-9a-f]{64}$")
_FACTS = (
    ("supervisor_status", "original_supervisor_status"),
    ("end_line", "end_marker_observation"),
    ("exit_code", "evidenced_exit"),
    ("duration", "evidenced_duration"),
    ("postprocessor_criteria", "postprocessor_criteria"),
)
_BRIDGE = ("task_class", "soul_version", "flag_id")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_SOUL_VERSION = re.compile(r"^\d+(?:\.\d+)*$")
_FLAG = re.compile(r"^[A-Z]+-\d+$")


def _read(dir_fd: int, name: str) -> bytes:
    """One regular file in the run folder, no symlinks, no hard links, bounded size."""
    if not isinstance(name, str) or "/" in name or "\x00" in name or name in ("", ".", ".."):
        raise ContractError("invalid_path", "run folder file names are plain names")
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError as exc:
        raise ContractError("invalid_path", f"{name} cannot be opened as a regular file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_FILE_BYTES:
            raise ContractError("invalid_path", f"{name} is not a single regular file within the size cap")
        chunks = []
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            chunks.append(block)
            if sum(len(c) for c in chunks) > MAX_FILE_BYTES:
                raise ContractError("invalid_path", f"{name} exceeds the size cap")
        return b"".join(chunks)
    finally:
        os.close(fd)


def verify_run_folder(run_dir: Path, expected_manifest_sha256: str | None = None) -> dict:
    """Return the parsed files of a verified export folder, or raise ContractError."""
    if expected_manifest_sha256 is not None and (not isinstance(expected_manifest_sha256, str) or not _HEX.match(expected_manifest_sha256)):
        raise ContractError("invalid_request", "expected manifest digest must be 64 lowercase hex digits")
    try:
        dir_fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ContractError("invalid_path", "run folder cannot be opened (or is a symlink)") from exc
    try:
        manifest_bytes = _read(dir_fd, "manifest.json")
        anchor = _read(dir_fd, "manifest.sha256").decode("ascii", errors="replace").strip()
        if not _HEX.match(anchor) or hashlib.sha256(manifest_bytes).hexdigest() != anchor:
            raise ContractError("integrity", "manifest.json does not match manifest.sha256")
        if expected_manifest_sha256 is not None and anchor != expected_manifest_sha256:
            raise ContractError("integrity", "manifest.json does not match the expected digest given from outside the folder")
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        files = manifest.get("files") if isinstance(manifest, dict) else None
        digests = manifest.get("sha256") if isinstance(manifest, dict) else None
        if not isinstance(files, dict) or not isinstance(digests, dict):
            raise ContractError("integrity", "manifest.json lacks files or sha256")
        bodies = {}
        total = 0
        for name, digest in digests.items():
            if name == "journal.jsonl":
                continue  # the shared journal lives beside runs/, not in this folder
            if not isinstance(name, str) or not isinstance(digest, str) or not _HEX.match(digest):
                raise ContractError("integrity", "manifest.json sha256 entry is malformed")
            data = _read(dir_fd, name)
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise ContractError("integrity", "run folder exceeds the total size cap")
            if hashlib.sha256(data).hexdigest() != digest:
                raise ContractError("integrity", f"{name} does not match manifest.json")
            bodies[name] = data
        for key in ("evidence", "escalations"):
            if not isinstance(files.get(key), str) or files[key] not in bodies:
                raise ContractError("integrity", f"{key} is not a verified file of this run")
        evidence = json.loads(bodies[files["evidence"]].decode("utf-8")) if bodies[files["evidence"]] else None
        escalations = [json.loads(line) for line in bodies[files["escalations"]].decode("utf-8").splitlines() if line.strip()]
        return {
            "manifest": manifest,
            "manifest_sha256": anchor,
            "integrity": "self_consistent" if expected_manifest_sha256 is None else "anchored",
            "evidence": evidence,
            "escalations": escalations,
        }
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ContractError("integrity", "a run file is not valid UTF-8 JSON") from exc
    finally:
        os.close(dir_fd)


def _fact(field: object) -> dict:
    if not isinstance(field, dict):
        return {"value": None, "conflicting": False, "sources": []}
    conflicts = field.get("conflicts") or []
    sources = [
        {k: s.get(k) for k in ("node_id", "source_path", "content_sha256")}
        for s in field.get("sources") or []
        if isinstance(s, dict)
    ]
    return {"value": None if conflicts else field.get("value"), "conflicting": bool(conflicts), "sources": sources}


def bridge_fields(escalation: object) -> dict:
    """task_class, soul_version, flag_id: snake_case, optional, null until known; malformed values become null."""
    out = {name: None for name in _BRIDGE}
    if not isinstance(escalation, dict):
        return out
    checks = {"task_class": _SLUG, "soul_version": _SOUL_VERSION, "flag_id": _FLAG}
    for name, pattern in checks.items():
        value = escalation.get(name)
        if isinstance(value, str) and len(value) <= 63 and pattern.match(value):
            out[name] = value
    return out


def build_packet(run_dir: Path, expected_manifest_sha256: str | None = None) -> dict:
    """Lean packet from a verified export folder."""
    verified = verify_run_folder(Path(run_dir), expected_manifest_sha256)
    manifest, evidence = verified["manifest"], verified["evidence"]
    if not isinstance(evidence, dict):
        raise ContractError("integrity", "evidence.json is empty")
    run = manifest.get("run") if isinstance(manifest.get("run"), dict) else {}
    fields = evidence.get("fields") if isinstance(evidence.get("fields"), dict) else {}
    escalation = verified["escalations"][0] if verified["escalations"] else None
    packet = {
        "schema_version": PACKET_VERSION,
        "run_id": run.get("runId"),
        "spec_id": evidence.get("spec_id"),
        "spec_sha256": evidence.get("spec_sha256"),
        "export": {"directory": f"runs/{run.get('runId')}", "manifest_sha256": verified["manifest_sha256"], "integrity": verified["integrity"]},
        "facts": {name: _fact(fields.get(source)) for name, source in _FACTS},
        "conflicts": evidence.get("conflicts") or [],
        "completeness": evidence.get("completeness"),
        "decisions": empty_decisions(),
        "escalation": None,
        "draft_only": True,
    }
    if isinstance(escalation, dict):
        needed = escalation.get("needed") or []
        packet["escalation"] = {
            "escalation_id": escalation.get("escalationId"),
            "failure": escalation.get("failure"),
            "needed_count": len(needed) if isinstance(needed, list) else 0,
            **bridge_fields(escalation),
        }
    return packet


def packet_claims(run_dir: Path, expected_manifest_sha256: str, retrieved_at: str) -> list[dict]:
    """Provenance claims (provenance.v1) for every non-conflicting, non-null fact of an anchored export.

    Each claim points at runs/<runId>/<evidence file> with the digest this tool verified.
    Without an outside digest there are no claims: a self-consistent folder is not enough.
    """
    if not isinstance(expected_manifest_sha256, str) or not _HEX.match(expected_manifest_sha256):
        raise ContractError("invalid_request", "claims need the manifest digest from outside the folder")
    if provenance.parse_stamp(retrieved_at) is None:
        raise ContractError("invalid_request", "retrieved_at must be YYYY-MM-DDTHH:MM:SSZ")
    verified = verify_run_folder(Path(run_dir), expected_manifest_sha256)
    manifest = verified["manifest"]
    run_id = (manifest.get("run") or {}).get("runId") if isinstance(manifest.get("run"), dict) else None
    if not isinstance(run_id, str) or not run_id:
        raise ContractError("integrity", "the export has no run id to cite")
    evidence_name = manifest["files"]["evidence"]
    digest = manifest["sha256"][evidence_name]
    packet = build_packet(Path(run_dir), expected_manifest_sha256)
    claims = []
    for name, fact in packet["facts"].items():
        if fact["conflicting"] or fact["value"] is None:
            continue
        text = f"{name}: {json.dumps(fact['value'], ensure_ascii=False, sort_keys=True)}"
        if len(text) > provenance.MAX_CLAIM_CHARS or "\n" in text:
            continue
        try:
            claims.append(provenance.make_claim(text, f"runs/{run_id}/{evidence_name}", digest, retrieved_at,
                                                run_id=run_id if isinstance(run_id, str) and len(run_id) <= 128 else None))
        except ValueError as exc:
            raise ContractError("integrity", f"claim for {name} is malformed: {exc}") from None
    return claims


def bot_v2_from_v1(bot: dict, soul_version: str | None = None) -> dict:
    """shadowclone.bot.v1 (camelCase, back-compat) -> shadowclone.bot.v2 (snake_case)."""
    if not isinstance(bot, dict) or not isinstance(bot.get("botId"), str) or not _SLUG.match(bot["botId"]):
        raise ContractError("invalid_shape", "bot.v1 botId is not a lowercase kebab slug")
    digest = bot.get("instructionsHash")
    if soul_version is not None and not (isinstance(soul_version, str) and _SOUL_VERSION.match(soul_version)):
        raise ContractError("invalid_shape", "soul_version must look like 1 or 1.2")
    return {
        "schema_version": "shadowclone.bot.v2",
        "bot_id": bot["botId"],
        "display_name": bot.get("name") or bot["botId"],
        "role": bot.get("role") or "",
        "instructions_path": bot.get("instructionsPath"),
        "instructions_sha256": digest if isinstance(digest, str) and _HEX.match(digest) else None,
        "soul_version": soul_version,
    }


def disagreement_row(escalation: object, log_soul_version: str | None) -> dict:
    """Map one escalation.v1 packet onto a reinstantiation disagreement-log row (one-to-one).

    soul_version must equal the log's soul_version; a mismatch is reported, never silently accepted.
    """
    bridge = bridge_fields(escalation)
    esc = escalation if isinstance(escalation, dict) else {}
    match = None if bridge["soul_version"] is None or log_soul_version is None else bridge["soul_version"] == log_soul_version
    return {
        "bot": esc.get("botId"),
        "task_class": bridge["task_class"],
        "source": "live",
        "escalation_id": esc.get("escalationId"),
        "soul_version": bridge["soul_version"],
        "soul_version_matches_log": match,
        "follow_up": bridge["flag_id"],
    }
