#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""Shared-contract checks for agent-reinstantiation and ShadowClone.

Byte-identical in both repos (pinned by contracts/SHARED.sha256). Standard
library only. Never prints private terms or secret text.

Checks:
  pins        every file listed in contracts/SHARED.sha256 matches its hash
  ownership   contracts/write-ownership.v1.json gives each path exactly one
              writer, Tier 1 is skill notes only, Tier 2 is owner-only
  skills      (--skills-dir) every Tier 1 skill note has shadowclone.skill.v1
              frontmatter and its writer is the single owner of its folder
              (the automated no-concurrent-writer check)

  compare     (--compare-with OTHER_ROOT) the other repo's SHARED.sha256 is
              byte-identical and its copies match it (cross-repo drift; the
              tests cannot run this because the other repo is not present)

Usage:
  python3 tools/contracts_check.py
  python3 tools/contracts_check.py --staged          (pre-commit: check the index)
  python3 tools/contracts_check.py --skills-dir path/with/skills
  python3 tools/contracts_check.py --compare-with ../other-repo
Exit 0 = clean, 1 = problems, 2 = a contract file is missing or unreadable.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"
TERMS_MAX_BYTES = 256 * 1024
# Logical shared path -> where each repo keeps it. First existing one wins.
ALIASES = {
    "tools/manifest_sha256.py": ("tools/manifest_sha256.py", "shadowclone/manifest_sha256.py"),
    "tools/private_paths.py": ("tools/private_paths.py", "shadowclone/private_paths.py"),
    "tools/provenance.py": ("tools/provenance.py", "shadowclone/provenance.py"),
}
PROVENANCE_MAX_BYTES = 1024 * 1024
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SKILL_SOURCES = ("escalation", "execution", "owner")


class ContractFileError(Exception):
    pass


def _staged_bytes(root: Path, relative: str) -> bytes | None:
    """Bytes of a path as staged in the index, or None when it is not staged."""
    import subprocess
    r = subprocess.run(["git", "-C", str(root), "show", f":{relative}"], capture_output=True, check=False)
    return r.stdout if r.returncode == 0 else None


def load_contract(name: str, root: Path | None = None) -> dict:
    path = (root or ROOT) / "contracts" / name
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractFileError(f"contracts/{name} missing or unreadable: {type(exc).__name__}") from None
    if not isinstance(doc, dict):
        raise ContractFileError(f"contracts/{name} is not an object")
    return doc


# ---------------------------------------------------------------- naming
def bot_id_re(root: Path | None = None) -> re.Pattern:
    return re.compile(load_contract("naming.v1.json", root)["bot_id"]["pattern"])


def is_bot_id(value: object, root: Path | None = None) -> bool:
    max_len = load_contract("naming.v1.json", root)["bot_id"]["max_length"]
    return isinstance(value, str) and len(value) <= max_len and bot_id_re(root).fullmatch(value) is not None


def slugify(display: str, root: Path | None = None) -> str | None:
    """Display name -> bot_id, or None when it cannot be done without guessing (non-ASCII)."""
    if not isinstance(display, str) or any(ord(ch) > 127 for ch in display):
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", display.lower()).strip("-")
    return slug if is_bot_id(slug, root) else None


# ---------------------------------------------------------------- redaction
def secret_patterns(profile: str, root: Path | None = None) -> list[re.Pattern]:
    doc = load_contract("redaction.v1.json", root)
    if profile not in doc.get("profiles", {}):
        raise ContractFileError(f"unknown redaction profile {profile!r}")
    return [re.compile(item["pattern"]) for item in doc["secret_patterns"] if profile in item["profiles"]]


def pointer_exemption(root: Path | None = None) -> tuple[re.Pattern, dict]:
    item = load_contract("redaction.v1.json", root)["pointer_exemption"]
    return re.compile(item["pattern"]), dict(item["default"])


def private_terms(root: Path | None = None) -> list[str] | None:
    """Terms from the git-ignored private file, or None when it is absent or unusable."""
    doc = load_contract("redaction.v1.json", root)
    path = (root or ROOT) / doc["private_terms_file"]
    if not path.exists() and not path.is_symlink():
        return None  # absent: generic patterns only, and callers say so
    # Present but unusable fails closed: a stale or mistyped file must not silently drop the terms.
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > TERMS_MAX_BYTES:
            raise ContractFileError(f"{doc['private_terms_file']} is a link, not a file, or too large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ContractFileError(f"{doc['private_terms_file']} is unreadable or not JSON") from None
    if not isinstance(data, dict) or data.get("schema") != doc["private_terms_schema"]:
        raise ContractFileError(f"{doc['private_terms_file']} must have schema {doc['private_terms_schema']}")
    terms = data.get("terms")
    if not isinstance(terms, list):
        raise ContractFileError(f"{doc['private_terms_file']} has no terms list")
    return [t for t in terms if isinstance(t, str) and t.strip()]


# ---------------------------------------------------------------- pins
def _load_shared_module(base: Path, logical: str):
    """Load a shared module from this repo's own copy (tools/ or ShadowClone's package), by file path."""
    import importlib.util
    for candidate in ALIASES[logical]:
        path = base / candidate
        if path.is_file() and not path.is_symlink():
            spec = importlib.util.spec_from_file_location("_shared_" + PurePosixPath(logical).stem, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise ContractFileError(f"{logical} missing")


def _load_manifest_module(base: Path):
    """Load the shared manifest validator from this repo's own copy, by file path."""
    return _load_shared_module(base, "tools/manifest_sha256.py")


_PRIVATE_PATHS: dict = {}


def is_private_path(relative: str, root: Path | None = None) -> bool:
    """Shared private-path rule (redaction.v1 private_paths, implemented in private_paths.py)."""
    base = root or ROOT
    key = str(base)
    if key not in _PRIVATE_PATHS:
        module = _load_shared_module(base, "tools/private_paths.py")
        try:
            rules = module.check_rules(load_contract("redaction.v1.json", base)["private_paths"])
        except ValueError as exc:
            raise ContractFileError(str(exc)) from None
        _PRIVATE_PATHS[key] = (module, rules)
    module, rules = _PRIVATE_PATHS[key]
    return module.is_private_path(relative, rules)


def _read_shared(base: Path, logical: str, staged: bool) -> tuple[bytes | None, str]:
    """Return (bytes, problem) for a pinned file from the work tree or the index."""
    for candidate in ALIASES.get(logical, (logical,)):
        if staged:
            data = _staged_bytes(base, candidate)
            if data is not None:
                return data, ""
            continue
        path = base / candidate
        if path.is_symlink():
            return None, "symlink refused"
        if path.is_file():
            return path.read_bytes(), ""
    return None, "missing"


def check_pins(root: Path | None = None, staged: bool = False) -> list[str]:
    import hashlib
    base = root or ROOT
    manifest = _load_manifest_module(base)
    raw, problem = _read_shared(base, "contracts/SHARED.sha256", staged)
    if raw is None:
        return [f"contracts/SHARED.sha256: {problem}"]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return ["contracts/SHARED.sha256: not UTF-8"]
    entries, problems = manifest.parse(text, "SHARED.sha256")
    out = [f"contracts/SHARED.sha256 line {n}: {code}" for n, code in problems]
    for digest, logical in entries:
        data, problem = _read_shared(base, logical, staged)
        if data is None:
            out.append(f"{logical}: {problem}")
        elif hashlib.sha256(data).hexdigest() != digest:
            out.append(f"{logical}: differs from the shared pin")
    return out


def compare_with(other: Path, root: Path | None = None) -> list[str]:
    """Cross-repo drift: the other repo's pins file is byte-identical and its copies match it."""
    base = root or ROOT
    mine, theirs = base / "contracts" / "SHARED.sha256", other / "contracts" / "SHARED.sha256"
    if not theirs.is_file() or theirs.is_symlink():
        return [f"{other}: contracts/SHARED.sha256 missing"]
    out = [] if mine.read_bytes() == theirs.read_bytes() else ["contracts/SHARED.sha256 differs between the two repos"]
    out += [f"other repo: {line}" for line in check_pins(other)]
    return out


# ---------------------------------------------------------------- ownership
def _is_dir(path: str) -> bool:
    return path.endswith("/")


def check_ownership(doc: dict) -> list[str]:
    out: list[str] = []
    writers = set(doc.get("writers", []))
    rows = doc.get("paths", [])
    for row in rows:
        path, writer, tier = row.get("path", ""), row.get("writer"), row.get("tier")
        if writer not in writers:
            out.append(f"{path}: writer {writer!r} is not declared")
        if re.search(r"<(?!bot_id>)[^>]*>", path):
            out.append(f"{path}: only <bot_id> may be a placeholder")
        if tier == 1 and not (path.startswith("skills/") and "append-only" in row.get("mode", "")):
            out.append(f"{path}: Tier 1 is skill notes only (append-only under skills/)")
        if tier == 2 and writer != "owner":
            out.append(f"{path}: Tier 2 is owner-locked")
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            pa, pb = a.get("path", ""), b.get("path", "")
            if pa == pb:
                out.append(f"{pa}: listed twice (one writer per path)")
            elif (_is_dir(pa) and pb.startswith(pa)) or (_is_dir(pb) and pa.startswith(pb)):
                if a.get("writer") != b.get("writer"):
                    out.append(f"{pa} / {pb}: nested paths with different writers")
    return out


def owner_of(relative: str, doc: dict) -> tuple[dict | None, str | None]:
    """Return (row, bot_id) for a logical relative path, matching <bot_id> as one slug segment."""
    best: tuple[int, dict | None, str | None] = (-1, None, None)
    for row in doc.get("paths", []):
        pattern = re.escape(row["path"]).replace(re.escape("<bot_id>"), "(?P<bot_id>[^/]+)")
        regex = "^" + pattern + (".+$" if _is_dir(row["path"]) else "$")
        m = re.match(regex, relative)
        if m and len(row["path"]) > best[0]:
            best = (len(row["path"]), row, m.groupdict().get("bot_id"))
    return best[1], best[2]


# ---------------------------------------------------------------- skill notes
def parse_frontmatter(text: str) -> dict[str, str] | None:
    lines = text.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        return None
    meta: dict[str, str] = {}
    for line in lines[1:]:
        line = line.rstrip("\r")
        if line == "---":
            return meta
        if ":" in line:
            key, _, value = line.partition(":")
            key = key.strip()
            if key in meta:
                meta[key + "\x00dup"] = value.strip()
            meta[key] = value.strip()
    return None


def _null(value: str | None) -> bool:
    return value is None or value in ("", "null", "~")


def check_skill_note(relative: str, text: str, doc: dict, root: Path | None = None) -> list[str]:
    out: list[str] = []
    spec = load_contract("skill-frontmatter.v1.json", root)
    row, path_bot = owner_of(relative, doc)
    if row is None or row.get("tier") != 1:
        return [f"{relative}: not under a Tier 1 skill-notes folder"]
    meta = parse_frontmatter(text)
    if meta is None:
        return [f"{relative}: missing frontmatter"]
    if any(k.endswith("\x00dup") for k in meta):
        out.append(f"{relative}: duplicate frontmatter key")
    for key in spec["required"]:
        if _null(meta.get(key)):
            out.append(f"{relative}: missing {key}")
    allowed = set(spec["required"]) | set(spec["optional_nullable"])
    for key in meta:
        if "\x00" not in key and key not in allowed:
            out.append(f"{relative}: unknown key {key} (snake_case contract fields only)")
    if meta.get("schema") and meta["schema"] != spec["schema_value"]:
        out.append(f"{relative}: schema must be {spec['schema_value']}")
    if meta.get("tier") and meta["tier"] != "1":
        out.append(f"{relative}: tier must be 1 (skill notes only)")
    bot = meta.get("bot_id")
    if bot and not is_bot_id(bot, root):
        out.append(f"{relative}: bot_id is not a lowercase kebab slug")
    if bot and path_bot and bot != path_bot:
        out.append(f"{relative}: bot_id does not match its folder")
    if meta.get("writer") and meta["writer"] != row["writer"]:
        out.append(f"{relative}: writer is not the single owner of this folder ({row['writer']})")
    if meta.get("source") and meta["source"] not in SKILL_SOURCES:
        out.append(f"{relative}: source must be one of {', '.join(SKILL_SOURCES)}")
    if meta.get("source") == "escalation" and _null(meta.get("escalation_id")):
        out.append(f"{relative}: escalation_id is required when source is escalation")
    for key in ("review_by", "updated"):
        if meta.get(key) and not DATE_RE.match(meta[key]):
            out.append(f"{relative}: {key} must be YYYY-MM-DD")
    task = meta.get("task_class")
    if not _null(task) and not is_bot_id(task, root):
        out.append(f"{relative}: task_class must be a lowercase kebab slug or null")
    return out


def check_skills_dir(base: Path, doc: dict, root: Path | None = None) -> list[str]:
    """Every *.md under base/skills is a Tier 1 note with one writer per folder."""
    out: list[str] = []
    writers: dict[str, set[str]] = {}
    for path in sorted((base / "skills").rglob("*.md")) if (base / "skills").is_dir() else []:
        relative = path.relative_to(base).as_posix()
        if path.is_symlink():
            out.append(f"{relative}: symlink refused")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        out += check_skill_note(relative, text, doc, root)
        meta = parse_frontmatter(text) or {}
        writers.setdefault(PurePosixPath(relative).parent.as_posix(), set()).add(meta.get("writer", ""))
    for folder, seen in sorted(writers.items()):
        if len(seen) > 1:
            out.append(f"{folder}: {len(seen)} different writers (concurrent writers are not allowed)")
    return out


# ---------------------------------------------------------------- wake budget
WAKE_ROLES = ("boot_anchor", "manifest", "soul", "handoff", "corrections")


def check_wake_budget(doc: dict, ownership: dict) -> list[str]:
    """wake_budget.v1: well-formed ceilings, no overlap with on-demand, auto updates limited to Tier 1."""
    out: list[str] = []
    if doc.get("contract") != "wake_budget.v1":
        return ["wake-budget.v1.json: contract is not wake_budget.v1"]
    roles = [row.get("role") for row in doc.get("always_loaded", [])]
    for need in ("boot_anchor", "manifest", "soul", "handoff"):
        if need not in roles:
            out.append(f"wake-budget: always_loaded lacks {need}")
    if len(roles) != len(set(roles)):
        out.append("wake-budget: a role is listed twice")
    total = doc.get("total_max_tokens")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
        out.append("wake-budget: total_max_tokens must be a positive integer")
        total = None
    token_sum = 0
    for row in doc.get("always_loaded", []):
        role, path = row.get("role"), row.get("path")
        if role not in WAKE_ROLES:
            out.append(f"wake-budget: unknown role {role!r}")
        for key in ("max_bytes", "max_tokens"):
            value = row.get(key)
            if value is None and key == "max_tokens":
                continue
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                out.append(f"wake-budget: {role} {key} must be a positive integer")
        if isinstance(row.get("max_tokens"), int) and row.get("required"):
            token_sum += row["max_tokens"]
        if path is not None:
            if re.search(r"<(?!bot_id>)[^>]*>", path) or path.startswith("/") or ".." in path.split("/"):
                out.append(f"wake-budget: {role} path {path!r} is not a logical notes path")
            if path.endswith("/"):
                out.append(f"wake-budget: {role} must name a file, not a folder")
            for lazy in doc.get("on_demand", []):
                if path == lazy or (lazy.endswith("/") and path.startswith(lazy)):
                    out.append(f"wake-budget: {path} is both always-loaded and on-demand")
        elif role != "boot_anchor":
            out.append(f"wake-budget: {role} needs a path")
    if total is not None and token_sum > total:
        out.append(f"wake-budget: required ceilings ({token_sum}) exceed total_max_tokens ({total})")
    tiers = doc.get("auto_update", {}).get("allowed_tiers")
    if not (isinstance(tiers, list) and len(tiers) == 1 and type(tiers[0]) is int and tiers[0] == 1):
        out.append("wake-budget: auto_update.allowed_tiers must be exactly [1] (skill notes only)")
    for path in doc.get("auto_update", {}).get("owner_approval_required_for", []):
        row, _bot = owner_of(path.replace("<bot_id>", "demo-bot"), ownership)
        if row is None or row.get("writer") != "owner":
            out.append(f"wake-budget: {path} is not an owner-written path in write-ownership.v1")
    change = doc.get("verification_tiers", {}).get("change", {})
    if change.get("exam_replay", {}).get("parent_consulted") != "disputes_only":
        out.append("wake-budget: change tier exam replay must consult the parent on disputes only")
    return out


# ---------------------------------------------------------------- provenance
def check_provenance_contract(doc: dict, root: Path | None = None) -> list[str]:
    """provenance.v1.json must say what the shared module enforces."""
    module = _load_shared_module(root or ROOT, "tools/provenance.py")
    out: list[str] = []
    if doc.get("contract") != "provenance.v1":
        return ["provenance.v1.json: contract is not provenance.v1"]
    if doc.get("fence") != module.FENCE:
        out.append("provenance.v1.json: fence differs from provenance.py")
    if tuple(doc.get("fields") or {}) != module.FIELDS:
        out.append("provenance.v1.json: fields differ from provenance.py")
    if tuple(doc.get("statuses") or ()) != module.STATUSES:
        out.append("provenance.v1.json: statuses differ from provenance.py")
    limits = doc.get("limits") or {}
    expected = {"max_claims": module.MAX_CLAIMS, "max_claim_chars": module.MAX_CLAIM_CHARS,
                "max_source_chars": module.MAX_SOURCE_CHARS, "max_block_bytes": module.MAX_BLOCK_BYTES,
                "clock_skew_minutes": int(module.CLOCK_SKEW.total_seconds() // 60)}
    if limits != expected:
        out.append("provenance.v1.json: limits differ from provenance.py")
    return out


def _read_small(path: Path) -> str:
    """A regular, non-symlink UTF-8 file within PROVENANCE_MAX_BYTES."""
    if path.is_symlink() or not path.is_file():
        raise ContractFileError(f"{path.name}: not a regular file")
    if path.stat().st_size > PROVENANCE_MAX_BYTES:
        raise ContractFileError(f"{path.name}: larger than {PROVENANCE_MAX_BYTES} bytes")
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise ContractFileError(f"{path.name}: not UTF-8") from None


def check_provenance(note: Path, manifest_path: Path, now, notes_root: Path | None = None,
                     root: Path | None = None) -> tuple[list[dict], list[str]]:
    """Judge the provenance claims in one note against a manifest.sha256. Returns (verdicts, problems)."""
    base = root or ROOT
    module = _load_shared_module(base, "tools/provenance.py")
    manifest_module = _load_manifest_module(base)
    lines, problems = module.extract_blocks(_read_small(note))
    claims, more = module.parse_claims(lines)
    problems += more
    entries, manifest_problems = manifest_module.parse(_read_small(manifest_path), manifest_path.name)
    problems += [f"{manifest_path.name}:{line}: {code}" for line, code in manifest_problems]
    if problems:
        return [], problems
    listed = {relative: digest for digest, relative in entries}

    def file_digest(source: str) -> str | None:
        digest = listed.get(source)
        if notes_root is None or digest is None:
            return digest
        return digest if not manifest_module.verify([(digest, source)], notes_root) else None

    def private(source: str) -> bool:
        return is_private_path(source, base)

    return module.judge(claims, listed, now, file_digest if notes_root is not None else None, private), []


def _provenance_main(args: argparse.Namespace) -> int:
    from datetime import datetime, timezone
    module = _load_shared_module(ROOT, "tools/provenance.py")
    now = datetime.now(timezone.utc) if args.now is None else module.parse_stamp(args.now)
    if now is None or not args.manifest:
        print("contracts-check: --provenance needs --manifest and an optional --now YYYY-MM-DDTHH:MM:SSZ", file=sys.stderr)
        return 2
    try:
        verdicts, problems = check_provenance(Path(args.provenance), Path(args.manifest), now,
                                              Path(args.notes_root) if args.notes_root else None)
    except (ContractFileError, OSError, ValueError) as exc:
        print(f"contracts-check: provenance unreadable: {exc}", file=sys.stderr)
        return 2
    if problems:
        for line in problems[:50]:
            print(f"provenance: {line}")
        print(f"provenance: malformed ({len(problems)} problem(s))")
        return 2
    for verdict in verdicts:  # claim text is never printed; only index, source and status
        print(f"provenance: claim {verdict['index']} {verdict['status']} ({verdict['source']})")
    stale = sum(1 for v in verdicts if v["status"] != "fresh")
    print(f"provenance: {len(verdicts)} claim(s), {stale} not fresh")
    return 1 if stale else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Shared-contract checks")
    ap.add_argument("--skills-dir", help="Root that contains skills/<bot_id>/notes/*.md")
    ap.add_argument("--staged", action="store_true", help="check pinned files as staged in the index (pre-commit)")
    ap.add_argument("--compare-with", help="root of the other repo; fail if the shared files differ")
    ap.add_argument("--provenance", help="note with ```provenance claims to judge (only this check runs)")
    ap.add_argument("--manifest", help="manifest.sha256 the claims are judged against (with --provenance)")
    ap.add_argument("--notes-root", help="also hash each source file under this root (with --provenance)")
    ap.add_argument("--now", help="UTC YYYY-MM-DDTHH:MM:SSZ to judge expiry at (default: now)")
    args = ap.parse_args(argv)
    if args.provenance:
        return _provenance_main(args)
    try:
        problems = check_pins(staged=args.staged)
        if args.compare_with:
            problems += compare_with(Path(args.compare_with))
        ownership = load_contract("write-ownership.v1.json")
        problems += check_ownership(ownership)
        problems += check_wake_budget(load_contract("wake-budget.v1.json"), ownership)
        problems += check_provenance_contract(load_contract("provenance.v1.json"))
        load_contract("redaction.v1.json")
        is_private_path("private/x")
        secret_patterns("evidence")
        secret_patterns("notes")
        pointer_exemption()
        if args.skills_dir:
            problems += check_skills_dir(Path(args.skills_dir), ownership)
    except (ContractFileError, KeyError, re.error) as exc:
        print(f"contracts-check: contract unreadable: {exc}", file=sys.stderr)
        return 2
    for line in problems[:200]:
        print(line)
    print(f"contracts-check: {'clean' if not problems else str(len(problems)) + ' problem(s)'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
