# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Borrow-now records. Files only: no transport, no model call, no second bot."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import stat
from pathlib import Path

from shadowclone.contract import BOT_ID, ContractError, StateError
from shadowclone.read import redact_text

POLICY_VERSION = "shadowclone.policy.v1"
_RUN_ID = re.compile(r"^[0-9a-f]{64}$")
EXPORT_NAMES = (
    "manifest.json",
    "transcript",
    "events.jsonl",
    "approvals.jsonl",
    "escalations.jsonl",
    "evidence.json",
)
_CATALOG = (
    {"toolId": "read_artifact", "effect": "read", "enabled": True},
    {"toolId": "journal_append", "effect": "mutate", "enabled": True},
    {"toolId": "note_writer", "effect": "mutate", "enabled": False},
    {"toolId": "shell", "effect": "external", "enabled": False},
    {"toolId": "url_fetch", "effect": "external", "enabled": False},
    {"toolId": "model_call", "effect": "external", "enabled": False},
    {"toolId": "remote_transport", "effect": "external", "enabled": False},
)
_POLICY_STATUS = frozenset({"deny", "allow-once", "always-allow"})


def bot_record() -> dict:
    return {
        "botId": BOT_ID,
        "name": "Evidence assistant",
        "role": "evidence",
        "instructionsPath": None,
        "instructionsHash": None,
    }


def tool_catalog() -> list[dict]:
    return [dict(item) for item in _CATALOG]


def model_ref(config: dict) -> dict:
    model = config["model"]
    return {
        "provider": model["provider"],
        "baseUrl": model["base_url"],
        "modelName": model["model_name"],
    }


def load_policy(document: object) -> list[dict]:
    """A policy file can narrow an enabled tool. It cannot enable a new one."""
    if not isinstance(document, dict):
        raise ContractError("invalid_shape", "policy must be an object")
    allowed = {"schema_version", "rules"}
    if set(document) - allowed:
        raise ContractError("invalid_shape", "policy has unsupported fields")
    if document.get("schema_version") != POLICY_VERSION:
        raise ContractError("invalid_shape", "policy schema_version is not supported")
    rules = document.get("rules")
    if not isinstance(rules, list):
        raise ContractError("invalid_shape", "policy rules must be a list")
    normalized = []
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict) or set(rule) != {"toolId", "status"}:
            raise ContractError("invalid_shape", f"rules[{index}] is invalid")
        if not isinstance(rule["toolId"], str) or rule["toolId"] == "":
            raise ContractError("invalid_shape", f"rules[{index}].toolId is invalid")
        if rule["status"] not in _POLICY_STATUS:
            raise ContractError("invalid_shape", f"rules[{index}].status is invalid")
        normalized.append({"toolId": rule["toolId"], "status": rule["status"]})
    return normalized


def decide_tool(tool_id: str, rules: list[dict]) -> tuple[str, str | None, bool]:
    """Return status, decidedBy, and whether the tool may run.

    `always-allow` is left pending. A person can decide that later.
    Unknown and disabled tools stay denied even if a rule allows them.
    """
    tool = next((item for item in _CATALOG if item["toolId"] == tool_id), None)
    matched = [item for item in rules if item["toolId"] == tool_id]
    if tool is None or not tool["enabled"]:
        return "deny", "policy", False
    if any(item["status"] == "deny" for item in matched):
        return "deny", "policy", False
    if any(item["status"] == "always-allow" for item in matched):
        return "pending", None, False
    return "allow-once", "policy", True


def decide_run_status(approvals: list[dict], codes: list[str | None]) -> str:
    if any(row.get("status") == "pending" for row in approvals):
        return "needs-input"
    if "read_timeout" in codes:
        return "timed-out"
    if "failed" in codes:
        return "failed"
    return "completed"


def summary_text(text: str) -> str:
    cleaned, _redactions = redact_text(text.replace("\n", " "))
    return cleaned[:240]


def make_event(seq: int, run_id: str, kind: str, at: str, summary: str) -> dict:
    return {
        "seq": seq,
        "runId": run_id,
        "botId": BOT_ID,
        "kind": kind,
        "at": at,
        "summary": summary_text(summary),
    }


def make_approval(seq: int, run_id: str, tool_id: str, summary: str, status: str, decided_by: str | None) -> dict:
    """Record that a tool ran or was refused. The row is not an external grant."""
    written = {"allow-once": "observed"}.get(status, status)
    if written not in ("pending", "observed", "deny"):
        written = "pending"
    if decided_by == "person":
        decided_by = None
    return {
        "requestId": f"{run_id}:{seq}",
        "runId": run_id,
        "botId": BOT_ID,
        "toolId": tool_id,
        "summary": summary_text(summary),
        "status": written,
        "decidedBy": decided_by,
    }


def make_run(run_id: str, status: str, started_at: str | None, completed_at: str | None, error: str | None) -> dict:
    return {
        "runId": run_id,
        "idempotencyKey": run_id,
        "botId": BOT_ID,
        "status": status,
        "startedAt": started_at,
        "completedAt": completed_at,
        "error": error,
    }


def max_seq(records: list[dict]) -> int:
    highest = 0
    for record in records:
        for event in record.get("events") or []:
            if isinstance(event, dict) and type(event.get("seq")) is int and event["seq"] > highest:
                highest = event["seq"]
    return highest


def _process_approval(row: dict) -> bool:
    """A process observation. decidedBy is not a free name, and disabled tools are not recorded."""
    if row.get("decidedBy") != "policy":
        return False
    if row.get("status") not in ("pending", "observed", "deny"):
        return False
    tool = next((item for item in _CATALOG if item["toolId"] == row.get("toolId")), None)
    return tool is not None and bool(tool["enabled"])


def _trusted_journal_row(record: dict) -> bool:
    """Journal text is not an author. Only this process's own observation rows are copied."""
    kind = record.get("type")
    approval = record.get("approval")
    if kind == "begin":
        return not isinstance(approval, dict) or _process_approval(approval)
    if kind in ("tool", "close"):
        return isinstance(approval, dict) and _process_approval(approval)
    return False


def events_for(records: list[dict], key: str) -> list[dict]:
    found = []
    for record in records:
        if record.get("request_key") != key or not _trusted_journal_row(record):
            continue
        for event in record.get("events") or []:
            if isinstance(event, dict):
                found.append(event)
    found.sort(key=lambda item: item.get("seq", 0))
    return found


def approvals_for(records: list[dict], key: str) -> list[dict]:
    found = []
    for record in records:
        if record.get("request_key") != key or not _trusted_journal_row(record):
            continue
        row = record.get("approval")
        if isinstance(row, dict):
            found.append(row)
    return found


def _mkdir(parent_fd: int, name: str) -> int:
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            raise StateError("state_symlink", "export directory must not be a symlink") from exc
        raise StateError("state_error", "export directory cannot be opened") from exc


def _write_new(dir_fd: int, name: str, payload: bytes) -> None:
    try:
        existing = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:
        existing = None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            os.unlink(name, dir_fd=dir_fd)
            existing = None
        else:
            raise StateError("state_error", "export file cannot be opened") from exc
    if existing is not None:
        os.close(existing)
        os.unlink(name, dir_fd=dir_fd)
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _file_matches(dir_fd: int, name: str, payload: bytes) -> bool:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        return False
    try:
        chunks = []
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            chunks.append(block)
        return b"".join(chunks) == payload
    finally:
        os.close(fd)


def write_export(state_dir: Path, result: dict) -> None:
    """Write one run folder. A file that does not match the result is replaced."""
    run = result.get("run")
    if not isinstance(run, dict) or not _RUN_ID.fullmatch(str(run.get("runId", ""))):
        raise StateError("state_error", "run id cannot be used as a directory name")
    run_id = run["runId"]
    state_fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        runs_fd = _mkdir(state_fd, "runs")
        try:
            run_fd = _mkdir(runs_fd, run_id)
            try:
                events = result.get("events") or []
                approvals = result.get("approvals") or []
                escalation = result.get("escalation")
                transcript = ""
                note = result.get("draft_note")
                if isinstance(note, dict) and isinstance(note.get("markdown"), str):
                    transcript = note["markdown"]
                escalation_lines = []
                if isinstance(escalation, dict):
                    escalation_lines.append(escalation)
                evidence = result.get("evidence")
                bodies = {
                    "transcript": transcript.encode("utf-8"),
                    "events.jsonl": _jsonl(events),
                    "approvals.jsonl": _jsonl(approvals),
                    "escalations.jsonl": _jsonl(escalation_lines),
                    "evidence.json": (
                        json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
                    ).encode("utf-8")
                    if isinstance(evidence, dict)
                    else b"",
                }
                manifest = {
                    "bot": result["bot"],
                    "modelRef": result["modelRef"],
                    "transport": "files",
                    "run": run,
                    "skills": [],
                    "files": {
                        "transcript": "transcript",
                        "events": "events.jsonl",
                        "approvals": "approvals.jsonl",
                        "escalations": "escalations.jsonl",
                        "evidence": "evidence.json",
                    },
                    "sha256": {name: hashlib.sha256(payload).hexdigest() for name, payload in bodies.items()},
                    "manifest_digest_note": (
                        "The SHA-256 of manifest.json is the sibling file manifest.sha256. "
                        "It is not a field in this file, because a digest cannot live inside the bytes it hashes."
                    ),
                }
                journal_bytes = _run_journal_bytes(_read_regular(state_fd, "journal.jsonl"), run_id)
                if journal_bytes is not None:
                    manifest["sha256"]["journal.jsonl"] = hashlib.sha256(journal_bytes).hexdigest()
                bodies["manifest.json"] = (
                    json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                ).encode("utf-8")
                bodies["manifest.sha256"] = (hashlib.sha256(bodies["manifest.json"]).hexdigest() + "\n").encode(
                    "utf-8"
                )
                for name in (
                    "transcript",
                    "events.jsonl",
                    "approvals.jsonl",
                    "escalations.jsonl",
                    "evidence.json",
                    "manifest.json",
                    "manifest.sha256",
                ):
                    if not _file_matches(run_fd, name, bodies[name]):
                        _write_new(run_fd, name, bodies[name])
            finally:
                os.close(run_fd)
        finally:
            os.close(runs_fd)
    finally:
        os.close(state_fd)


def _run_journal_bytes(raw: bytes | None, run_id: str) -> bytes | None:
    """Bytes of this run's journal lines. Later runs share the file and must not change this digest."""
    if raw is None:
        return None
    kept: list[bytes] = []
    for line in raw.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and (item.get("request_key") == run_id or item.get("run_id") == run_id):
            kept.append(line)
    if not kept:
        return b""
    return b"\n".join(kept) + b"\n"


def _read_regular(dir_fd: int, name: str) -> bytes | None:
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd)
    except OSError:
        return None
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        chunks: list[bytes] = []
        while True:
            block = os.read(descriptor, 65536)
            if not block:
                return b"".join(chunks)
            chunks.append(block)
    finally:
        os.close(descriptor)


def _jsonl(rows: list[dict]) -> bytes:
    lines = [
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for row in rows
    ]
    if not lines:
        return b""
    return ("\n".join(lines) + "\n").encode("utf-8")
