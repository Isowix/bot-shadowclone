# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Deterministic run pipeline. The model provider is never contacted."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
from pathlib import Path

from shadowclone.assess import build_packets, journal_text
from shadowclone.contract import (
    EVIDENCE_VERSION,
    FIELD_NAMES,
    NOTE_VERSION,
    RESULT_VERSION,
    canonical_bytes,
    empty_decisions,
    sha256_bytes,
    spec_sha256,
)
from shadowclone.extract import AmbiguousEvidence, extract
from shadowclone.journal import Journal, prepare_state_dir
from shadowclone.read import check_directory, format_time, read_artifact, redact_text
from shadowclone.surface import (
    EXPORT_NAMES,
    approvals_for,
    bot_record,
    decide_run_status,
    decide_tool,
    events_for,
    make_approval,
    make_event,
    make_run,
    max_seq,
    model_ref,
    tool_catalog,
    write_export,
)


def _now_default() -> datetime:
    return datetime.now(timezone.utc)


def bind_config(config: dict, base: Path) -> dict:
    """Resolve local-fixture roots inside base. Unimplemented nodes stay unreachable."""
    nodes = {}
    for node in config["nodes"]:
        bound = dict(node)
        if node["transport"] == "local-fixture":
            try:
                bound["root_path"] = check_directory(base, node["root"])
            except ValueError as exc:
                reason = str(exc)
                code = "vault_path" if "vault" in reason else "invalid_root"
                if "symlink" in reason:
                    code = "symlink_escape"
                raise ValueError(code) from exc
        else:
            bound["root_path"] = None
        nodes[node["id"]] = bound
    bound_config = dict(config)
    bound_config["nodes_by_id"] = nodes
    return bound_config


def _result_shell(
    spec: dict, *, duplicate: bool, interrupted: bool, in_progress: bool, attempt: int | None
) -> dict:
    shell = {
        "schema_version": RESULT_VERSION,
        "ok": True,
        "duplicate": duplicate,
        "interrupted": interrupted,
        "in_progress": in_progress,
        "spec_id": spec["spec_id"],
        "spec_sha256": spec_sha256(spec),
        "evidence": None,
        "escalation": None,
        "draft_note": None,
        "decisions": empty_decisions(),
        "errors": [],
    }
    shell.update(clone_surface(spec, attempt))
    return shell


def _finished_copy(stored: dict) -> dict:
    copied = copy.deepcopy(stored)
    copied["duplicate"] = True
    copied["in_progress"] = False
    return copied


def _rows(records: list[dict], key: str, kind: str) -> list[dict]:
    return [record for record in records if record.get("request_key") == key and record.get("type") == kind]


def run_key(spec: dict, config: dict, rules: list[dict]) -> str:
    """Bind the run to the spec, the node roots, the limits, and the policy."""
    by_id = config.get("nodes_by_id") or {}
    nodes = []
    for node in config["nodes"]:
        pinned = by_id.get(node["id"], {})
        root = pinned.get("root_path")
        nodes.append(
            {
                "id": node["id"],
                "transport": node["transport"],
                "available": node["available"],
                "root": None if root is None else str(root),
            }
        )
    return sha256_bytes(
        canonical_bytes({"spec": spec, "nodes": nodes, "limits": config["limits"], "policy": rules})
    )


def _overlaps_evidence(state_dir: Path, config: dict) -> bool:
    try:
        state = state_dir.resolve()
    except OSError:
        return False
    for node in (config.get("nodes_by_id") or {}).values():
        root = node.get("root_path")
        if root is None:
            continue
        try:
            root_path = Path(root).resolve()
        except OSError:
            continue
        if state == root_path or state in root_path.parents or root_path in state.parents:
            return True
    return False


def _authentic(result: dict, spec: dict, key: str) -> bool:
    if not isinstance(result, dict) or result.get("schema_version") != RESULT_VERSION:
        return False
    if result.get("spec_sha256") != spec_sha256(spec):
        return False
    evidence = result.get("evidence")
    if not isinstance(evidence, dict) or evidence.get("physical_acceptance") is not None:
        return False
    decisions = result.get("decisions")
    if not isinstance(decisions, dict) or any(value is not None for value in decisions.values()):
        return False
    enabled = {item["toolId"] for item in tool_catalog() if item.get("enabled")}
    for row in result.get("approvals") or []:
        if not isinstance(row, dict):
            return False
        if row.get("decidedBy") not in ("policy", None):
            return False
        if row.get("toolId") not in enabled:
            return False
        if row.get("status") not in ("pending", "observed", "deny"):
            return False
    run = result.get("run")
    if not isinstance(run, dict) or run.get("runId") != key:
        return False
    return True


def _admissible_records(records: list[dict], key: str) -> list[dict]:
    """Tool rows this process wrote. A forged row without that binding is ignored."""
    admitted = []
    for item in _rows(records, key, "tool"):
        events = item.get("events") or []
        if not any(isinstance(event, dict) and type(event.get("seq")) is int for event in events):
            continue
        record = item.get("record")
        if not isinstance(record, dict):
            continue
        text = record.get("text")
        stamp = item.get("text_sha256")
        if isinstance(text, str):
            if stamp != sha256_bytes(text.encode("utf-8")):
                continue
        elif text is not None or stamp is not None:
            continue
        admitted.append(record)
    return admitted


def _evidence_agrees(stored: dict, packets: dict) -> bool:
    evidence = stored.get("evidence")
    derived = packets["evidence"]
    if not isinstance(evidence, dict):
        return False
    if evidence.get("physical_acceptance") is not None:
        return False
    if evidence.get("completeness") != derived.get("completeness"):
        return False
    stored_fields = evidence.get("fields") or {}
    for name, field in derived["fields"].items():
        stored_field = stored_fields.get(name) or {}
        if stored_field.get("value") != field.get("value"):
            return False
    stored_hashes = [item.get("content_sha256") for item in evidence.get("artifacts") or []]
    derived_hashes = [item.get("content_sha256") for item in derived.get("artifacts") or []]
    return stored_hashes == derived_hashes


def _public(value: object) -> object:
    if isinstance(value, str):
        return redact_text(value)[0]
    return value


def _artifact_key(node_id: object, path: object, role: object) -> tuple[object, object, object]:
    return (_public(node_id), _public(path), role)


def _content_hash(record: dict) -> object:
    provenance = record.get("provenance")
    if not isinstance(provenance, dict):
        return None
    return provenance.get("content_sha256")


def _same_observation(prior: dict, fresh: dict) -> bool:
    """Same bytes, or the same refusal. A matching hash wins over a stored rejection code."""
    prior_hash = _content_hash(prior)
    fresh_hash = _content_hash(fresh)
    if prior_hash is not None or fresh_hash is not None:
        return prior_hash == fresh_hash
    return prior.get("code") == fresh.get("code")


def _records_for(records: list[dict], artifact: dict) -> list[dict]:
    raw = (artifact["node_id"], artifact["path"], artifact["role"])
    public = _artifact_key(artifact["node_id"], artifact["path"], artifact["role"])
    return [
        record
        for record in records
        if (record.get("node_id"), record.get("source_path"), record.get("role")) in (raw, public)
    ]


def _covers(records: list[dict], spec: dict) -> bool:
    return all(_records_for(records, artifact) for artifact in spec["artifacts"])


def _read_spec(config: dict, spec: dict, moment: datetime) -> list[dict]:
    return [_retrieve_one(config, artifact, moment) for artifact in spec["artifacts"]]


def _expected_outcome(packets: dict) -> tuple[bool, str, list[str]]:
    complete = packets["evidence"]["completeness"]["status"] == "complete" and not packets["errors"]
    codes = [item.get("code") for item in packets["errors"] if isinstance(item, dict)]
    if complete:
        return True, "completed", codes
    return False, "failed", codes


def _outcome_agrees(stored: dict, packets: dict) -> bool:
    ok, status, codes = _expected_outcome(packets)
    run = stored.get("run") or {}
    stored_codes = [item.get("code") for item in stored.get("errors") or [] if isinstance(item, dict)]
    return bool(stored.get("ok")) is ok and run.get("status") == status and stored_codes == codes


def _verified_records(config: dict, spec: dict, admitted: list[dict], moment: datetime) -> list[dict]:
    """Keep a journal row only when a fresh read of that file has the same hash."""
    verified = []
    for artifact in spec["artifacts"]:
        fresh = _retrieve_one(config, artifact, moment)
        if any(_same_observation(prior, fresh) for prior in _records_for(admitted, artifact)):
            verified.append(fresh)
    return verified


def _write_stale_failure_export(
    state_dir: Path,
    config: dict,
    spec: dict,
    key: str,
    started: str | None,
    stamp: str,
    paths: list[str],
) -> dict:
    """A stale export carries the failure only. Stored claims and stored notes are not current."""
    shell = _shell(config, spec, duplicate=True, interrupted=False, in_progress=False)
    shell["ok"] = False
    shell["run"] = make_run(key, "failed", started, stamp, "evidence files changed since the recorded read")
    shell["evidence"] = {
        "schema_version": EVIDENCE_VERSION,
        "spec_id": _public(spec["spec_id"]),
        "spec_sha256": spec_sha256(spec),
        "fields": {name: {"value": None, "sources": [], "conflicts": []} for name in FIELD_NAMES},
        "numerical_fit": {"value": None, "sources": [], "conflicts": []},
        "physical_acceptance": None,
        "conflicts": [],
        "completeness": {"status": "incomplete", "missing": list(spec.get("required_fields") or [])},
        "artifacts": [],
        "human_notes": None,
        "draft_only": True,
    }
    shell["draft_note"] = {
        "schema_version": NOTE_VERSION,
        "spec_id": _public(spec["spec_id"]),
        "draft": True,
        "writer": "disabled",
        "human_notes": None,
        "human_notes_sha256": None,
        "human_interpretation": None,
        "markdown": "Stale failure. Stored scientific claims and stored human notes were not exported.\n",
    }
    shell["decisions"] = empty_decisions()
    shell["events"] = []
    shell["approvals"] = []
    shell["escalation"] = None
    shell["errors"] = [
        {
            "code": "stale_evidence",
            "message": "re-read of the evidence files does not match the recorded packet",
            "paths": paths,
        }
    ]
    shell["export"] = _export_ref(key)
    write_export(state_dir, shell)
    _note_manifest_digest(state_dir, shell)
    return shell


def _note_manifest_digest(state_dir: Path, shell: dict) -> None:
    export = shell.get("export")
    run = shell.get("run") or {}
    run_id = run.get("runId")
    if not isinstance(export, dict) or not isinstance(run_id, str):
        return
    path = state_dir / "runs" / run_id / "manifest.sha256"
    try:
        if path.is_symlink() or not path.is_file():
            return
        digest = path.read_text(encoding="utf-8").strip()
    except OSError:
        return
    export["manifest_sha256"] = digest
    export["manifest_sha256_note"] = (
        "This digest is not inside manifest.json, because a file cannot contain the digest of its own bytes."
    )


def _rebuilt(
    config: dict,
    spec: dict,
    key: str,
    packets: dict,
    existing: list[dict],
    begins: list[dict],
    stamp: str,
    *,
    duplicate: bool,
    state_dir: Path,
) -> dict:
    status = "failed"
    error = "evidence is not complete"
    if packets["evidence"]["completeness"]["status"] == "complete" and not packets["errors"]:
        status = "completed"
        error = None
    shell = _shell(config, spec, duplicate=duplicate, interrupted=packets["interrupted"], in_progress=False)
    started = begins[0].get("started_at") if begins else stamp
    shell["run"] = make_run(key, status, started, stamp, error)
    shell["events"] = events_for(existing, key)
    enabled = {item["toolId"] for item in tool_catalog() if item.get("enabled")}
    shell["approvals"] = [
        row for row in approvals_for(existing, key) if row.get("toolId") in enabled
    ]
    shell["escalation"] = packets["escalation"]
    shell["escalation"]["escalationId"] = f"esc-{key}"
    shell["evidence"] = packets["evidence"]
    shell["draft_note"] = packets["draft_note"]
    shell["decisions"] = packets["decisions"]
    shell["errors"] = packets["errors"]
    shell["interrupted"] = packets["interrupted"]
    shell["ok"] = status == "completed"
    shell["export"] = _export_ref(key)
    write_export(state_dir, shell)
    _note_manifest_digest(state_dir, shell)
    return shell


def _assess_without_persistence(
    config: dict, spec: dict, rules: list[dict], moment: datetime, capture: list | None = None
) -> dict:
    """Return an assessment when the state directory is not a safe place to write."""
    stamp = format_time(moment)
    key = run_key(spec, config, rules)
    retrieved = []
    for artifact in spec["artifacts"]:
        _status, _decided_by, execute = decide_tool("read_artifact", rules)
        if execute:
            retrieved.append(_retrieve_one(config, artifact, moment))
        else:
            retrieved.append(_refused_read(artifact, _status))
    if capture is not None:
        capture.extend(retrieved)
    packets = build_packets(spec, retrieved, interrupted=False)
    packets["escalation"]["escalationId"] = f"esc-{key}"
    _redact_escalation(packets["escalation"])
    shell = _shell(config, spec, duplicate=False, interrupted=False, in_progress=False)
    shell["run"] = make_run(
        key,
        "failed",
        stamp,
        stamp,
        "state directory overlaps an evidence root",
    )
    shell["evidence"] = packets["evidence"]
    shell["draft_note"] = packets["draft_note"]
    shell["decisions"] = packets["decisions"]
    shell["escalation"] = packets["escalation"]
    shell["errors"] = list(packets["errors"]) + [
        {
            "code": "state_overlap",
            "message": "state directory overlaps an evidence root; nothing was written",
        }
    ]
    shell["ok"] = False
    shell["export"] = None
    return shell


def _redact_escalation(escalation: dict) -> None:
    goal = escalation.get("goal")
    if isinstance(goal, str):
        escalation["goal"] = redact_text(goal)[0]
    for item in escalation.get("attempts") or []:
        path = item.get("path")
        if isinstance(path, str):
            item["path"] = redact_text(path)[0]


def _retrieve_one(config: dict, artifact: dict, now: datetime) -> dict:
    nodes = config["nodes_by_id"]
    limits = config["limits"]
    record = {
        "node_id": artifact["node_id"],
        "source_path": artifact["path"],
        "role": artifact["role"],
        "code": None,
        "message": None,
        "text": None,
        "provenance": None,
        "redactions": [],
    }
    node = nodes.get(artifact["node_id"])
    if node is None:
        record["code"] = "unknown_node"
        record["message"] = "node id is not on the allowlist"
        return record
    if node["transport"] != "local-fixture" or node["available"] is not True:
        record["code"] = "unavailable_node"
        record["message"] = "node transport is unimplemented or the node is unavailable"
        return record
    loaded = read_artifact(
        node["root_path"],
        artifact["path"],
        node_id=artifact["node_id"],
        max_bytes=limits["max_artifact_bytes"],
        timeout_seconds=limits["read_timeout_seconds"],
        now=now,
    )
    record["code"] = loaded["code"]
    record["message"] = loaded["message"]
    record["text"] = loaded["text"]
    record["provenance"] = loaded["provenance"]
    record["redactions"] = loaded["redactions"]
    return record


def _shell(config: dict, spec: dict, *, duplicate: bool, interrupted: bool, in_progress: bool) -> dict:
    return {
        "schema_version": RESULT_VERSION,
        "ok": True,
        "duplicate": duplicate,
        "interrupted": interrupted,
        "in_progress": in_progress,
        "spec_id": _public(spec["spec_id"]),
        "spec_sha256": spec_sha256(spec),
        "evidence_meaning": {
            "ok": "listed evidence is mutually consistent; this is not solver success",
            "solver_succeeded": None,
            "physical_acceptance": None,
        },
        "bot": bot_record(),
        "modelRef": model_ref(config),
        "transport": "files",
        "tools": tool_catalog(),
        "run": None,
        "events": [],
        "approvals": [],
        "escalation": None,
        "skills": [],
        "evidence": None,
        "draft_note": None,
        "decisions": empty_decisions(),
        "errors": [],
        "export": None,
    }


def _export_ref(run_id: str) -> dict:
    return {"directory": f"runs/{run_id}", "files": list(EXPORT_NAMES)}


def _refused_read(artifact: dict, status: str) -> dict:
    code = "approval_pending" if status == "pending" else "approval_denied"
    return {
        "node_id": artifact["node_id"],
        "source_path": artifact["path"],
        "role": artifact["role"],
        "code": code,
        "message": "the tool was not run",
        "text": None,
        "provenance": None,
        "redactions": [],
    }


def run_request(
    config: dict,
    spec: dict,
    state_dir: Path,
    *,
    now: datetime | None = None,
    recover: bool = False,
    policy: list[dict] | None = None,
    parser_first_extract: bool = False,
) -> dict:
    """Run the deterministic pipeline.

    ``parser_first_extract`` is OFF by default. When it is off, this calls the
    unchanged pipeline and returns its result untouched. When it is on, the
    same pipeline runs, and the records it read in memory are also passed to
    the deterministic parser-first extractor (``shadowclone.extract``). The
    extractor output is attached as an advisory ``parser_first_extraction``
    key on the returned result only. It is not written to the journal or the
    export, and it does not change evidence, decisions, run status, or the run
    key. No model is called in either mode.
    """
    if parser_first_extract is not True:
        return _run_request(config, spec, state_dir, now=now, recover=recover, policy=policy)
    captured: list[dict] = []
    result = _run_request(
        config, spec, state_dir, now=now, recover=recover, policy=policy, capture=captured
    )
    result["parser_first_extraction"] = parser_first_block(captured)
    return result


PARSER_FIRST_ROLES = ("supervisor_status",)


def parser_first_block(records: list[dict]) -> dict:
    """Apply the parser-first extractor to the run-status records read in memory.

    Only ``supervisor_status`` records are passed, because the extractor reads
    a run-status record. Ambiguous text is refused (``ambiguous_evidence``),
    never guessed. The extractor's behaviour is used as is.
    """
    items = []
    for record in records:
        role = record.get("role")
        if role not in PARSER_FIRST_ROLES:
            continue
        item = {
            "node_id": _public(record.get("node_id")),
            "source_path": _public(record.get("source_path")),
            "role": role,
            "answer": None,
            "notes": [],
            "refused": None,
        }
        text = record.get("text")
        if not isinstance(text, str):
            item["refused"] = "no_text"
            item["read_code"] = record.get("code")
        else:
            try:
                answer, notes = extract(text)
            except AmbiguousEvidence as exc:
                item["refused"] = "ambiguous_evidence"
                item["message"] = str(exc)
            else:
                item["answer"] = answer
                item["notes"] = list(notes)
        items.append(item)
    return {
        "mode": "parser-first",
        "model_called": False,
        "advisory": "deterministic extractor output; does not change evidence, decisions or run status",
        "roles": list(PARSER_FIRST_ROLES),
        "items": items,
    }


def _run_request(
    config: dict,
    spec: dict,
    state_dir: Path,
    *,
    now: datetime | None = None,
    recover: bool = False,
    policy: list[dict] | None = None,
    capture: list | None = None,
) -> dict:
    rules = list(policy or [])
    moment = now if now is not None else _now_default()
    if _overlaps_evidence(state_dir, config):
        return _assess_without_persistence(config, spec, rules, moment, capture)
    stamp = format_time(moment)
    key = run_key(spec, config, rules)
    journal_status, _journal_by, journal_execute = decide_tool("journal_append", rules)
    if not journal_execute:
        prepare_state_dir(state_dir)
        journal_path = state_dir / "journal.jsonl"
        if journal_path.is_symlink() or journal_path.is_dir():
            shell = _shell(config, spec, duplicate=False, interrupted=False, in_progress=False)
            shell["ok"] = False
            shell["export"] = None
            shell["run"] = make_run(key, "failed", stamp, stamp, "journal path is not a regular file")
            shell["errors"] = [
                {
                    "code": "journal_not_file",
                    "message": "journal.jsonl is a symlink or a directory; nothing was written",
                }
            ]
            return shell
        shell = _shell(config, spec, duplicate=False, interrupted=False, in_progress=False)
        shell["ok"] = False
        shell["run"] = make_run(key, "failed", stamp, stamp, "journal_append denied by policy")
        shell["approvals"] = [
            make_approval(1, key, "journal_append", "write the export folder", journal_status, "policy")
        ]
        return shell
    with Journal(state_dir) as journal:
        existing = journal.read_records()
        begins = _rows(existing, key, "begin")
        completes = _rows(existing, key, "complete")
        authentic = [
            item
            for item in completes
            if isinstance(item.get("result"), dict) and _authentic(item["result"], spec, key)
        ]
        if authentic:
            admitted = _admissible_records(existing, key)
            if not _covers(admitted, spec):
                refused = build_packets(spec, admitted, interrupted=False)
                _redact_escalation(refused["escalation"])
                return _rebuilt(
                    config, spec, key, refused, existing, begins, stamp, duplicate=True, state_dir=state_dir
                )
            fresh = _read_spec(config, spec, moment)
            stale = [
                str(artifact["path"])
                for artifact, record in zip(spec["artifacts"], fresh, strict=True)
                if not any(_same_observation(prior, record) for prior in _records_for(admitted, artifact))
            ]
            if stale:
                started = begins[0].get("started_at") if begins else stamp
                return _write_stale_failure_export(state_dir, config, spec, key, started, stamp, stale)
            if capture is not None:
                capture.extend(fresh)
            derived = build_packets(spec, fresh, interrupted=False)
            _redact_escalation(derived["escalation"])
            # Hashes match the files. The packet is the fresh read, not the stored journal object.
            return _rebuilt(
                config, spec, key, derived, existing, begins, stamp, duplicate=True, state_dir=state_dir
            )
        if begins and not recover:
            shell = _shell(config, spec, duplicate=True, interrupted=True, in_progress=True)
            shell["events"] = events_for(existing, key)
            shell["approvals"] = approvals_for(existing, key)
            shell["run"] = make_run(key, "needs-input", begins[0].get("started_at"), None, None)
            shell["errors"] = [
                {
                    "code": "duplicate_in_progress",
                    "message": "an unfinished run exists; recover it instead of starting another",
                }
            ]
            return shell
        if not begins and recover:
            shell = _shell(config, spec, duplicate=False, interrupted=True, in_progress=False)
            shell["run"] = make_run(key, "needs-input", None, None, "no committed run")
            shell["errors"] = [
                {"code": "nothing_to_recover", "message": "no committed run exists for this spec"}
            ]
            return shell

        seq = max_seq(existing)
        all_events = events_for(existing, key)
        all_approvals = approvals_for(existing, key)
        if begins:
            started = begins[0].get("started_at")
            retrieved = _verified_records(config, spec, _admissible_records(existing, key), moment)
        else:
            started = stamp
            seq += 1
            started_event = make_event(seq, key, "status", stamp, "run started")
            journal.append(
                {
                    "type": "begin",
                    "request_key": key,
                    "attempt": 1,
                    "run_id": key,
                    "started_at": started,
                    "events": [started_event],
                }
            )
            all_events.append(started_event)
            retrieved = []
            for artifact in spec["artifacts"]:
                status, decided_by, execute = decide_tool("read_artifact", rules)
                seq += 1
                approval = make_approval(
                    seq,
                    key,
                    "read_artifact",
                    f"read_artifact {artifact['path']}",
                    status,
                    decided_by,
                )
                approval_event = make_event(seq, key, "approval", stamp, approval["summary"])
                seq += 1
                called = make_event(
                    seq,
                    key,
                    "tool.called",
                    stamp,
                    f"read_artifact {artifact['node_id']} {artifact['path']}",
                )
                if execute:
                    record = _retrieve_one(config, artifact, moment)
                else:
                    record = _refused_read(artifact, status)
                raw_text = record.get("text")
                minimized = journal_text(record.get("role"), raw_text if isinstance(raw_text, str) else None)
                stored = dict(record)
                stored["text"] = minimized
                if minimized is None and isinstance(raw_text, str) and stored.get("code") is None:
                    stored["code"] = {
                        "supervisor_status": "not_a_single_status_line",
                        "exit_record": "exit_record_rejected",
                        "postprocessor_report": "postprocessor_rejected",
                    }.get(stored.get("role"), "unparsed_artifact")
                    stored["message"] = "artifact text was rejected and was not stored"
                stored["node_id"] = _public(stored.get("node_id"))
                stored["source_path"] = _public(stored.get("source_path"))
                if isinstance(stored.get("provenance"), dict):
                    provenance = dict(stored["provenance"])
                    provenance["node_id"] = _public(provenance.get("node_id"))
                    if isinstance(provenance.get("source_path"), str):
                        provenance["source_path"] = redact_text(provenance["source_path"])[0]
                    stored["provenance"] = provenance
                text_sha = sha256_bytes(minimized.encode("utf-8")) if isinstance(minimized, str) else None
                seq += 1
                completed = make_event(
                    seq,
                    key,
                    "tool.completed",
                    stamp,
                    f"read_artifact {artifact['path']} {record.get('code')}",
                )
                tool_events = [approval_event, called, completed]
                journal.append(
                    {
                        "type": "tool",
                        "request_key": key,
                        "attempt": 1,
                        "run_id": key,
                        "record": stored,
                        "text_sha256": text_sha,
                        "approval": approval,
                        "events": tool_events,
                    }
                )
                retrieved.append(record)
                all_approvals.append(approval)
                all_events.extend(tool_events)

        journal_status, journal_by, journal_execute = decide_tool("journal_append", rules)
        seq += 1
        journal_approval = make_approval(
            seq, key, "journal_append", "write the export folder", journal_status, journal_by
        )
        journal_event = make_event(seq, key, "approval", stamp, journal_approval["summary"])
        seq += 1
        note_event = make_event(seq, key, "message", stamp, "draft evidence note")
        if capture is not None:
            capture.extend(retrieved)
        packets = build_packets(spec, retrieved, interrupted=bool(begins))
        packets["escalation"]["escalationId"] = f"esc-{key}"
        _redact_escalation(packets["escalation"])
        codes = [record.get("code") for record in retrieved]
        status = decide_run_status(all_approvals + [journal_approval], codes)
        error = None
        if status == "failed":
            error = "a tool effect failed"
        elif status == "timed-out":
            error = "a read exceeded the timeout"
        elif status == "needs-input":
            error = "an approval is pending"
        if status == "completed" and packets["evidence"]["completeness"]["status"] != "complete":
            status = "failed"
            error = "evidence is not complete"
        seq += 1
        status_event = make_event(seq, key, "status", stamp, f"run {status}")
        closing = [journal_event, note_event, status_event]
        journal.append(
            {
                "type": "close",
                "request_key": key,
                "attempt": 1,
                "run_id": key,
                "approval": journal_approval,
                "events": closing,
            }
        )
        all_events.extend(closing)
        all_approvals.append(journal_approval)
        shell = _shell(
            config,
            spec,
            duplicate=False,
            interrupted=packets["interrupted"],
            in_progress=False,
        )
        shell["run"] = make_run(key, status, started, stamp, error)
        shell["events"] = all_events
        shell["approvals"] = all_approvals
        shell["escalation"] = packets["escalation"]
        shell["skills"] = []
        shell["evidence"] = packets["evidence"]
        shell["draft_note"] = packets["draft_note"]
        shell["decisions"] = packets["decisions"]
        shell["errors"] = packets["errors"]
        shell["interrupted"] = packets["interrupted"]
        shell["ok"] = status == "completed"
        if journal_execute:
            shell["export"] = _export_ref(key)
        journal.append({"type": "complete", "request_key": key, "attempt": 1, "result": shell})
        if journal_execute:
            write_export(state_dir, shell)
            _note_manifest_digest(state_dir, shell)
        return shell
