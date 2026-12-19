# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Pure evidence assessment. Numerical fit is never physical acceptance."""

from __future__ import annotations

import json
import re
from typing import Any

from shadowclone.read import redact_text

from shadowclone.contract import (
    BOT_ID,
    EVIDENCE_VERSION,
    FIELD_NAMES,
    NOTE_VERSION,
    empty_decisions,
    sha256_bytes,
    spec_sha256,
)

_STATUS_LINE = re.compile(r"status: ([A-Za-z0-9_-]+)\Z")
_FINISHED = frozenset({"finished", "success", "completed", "done", "ok"})
_FAILED = frozenset({"crashed", "failed", "aborted", "error", "killed", "timeout", "unknown"})
_KNOWN_STATUS = _FINISHED | _FAILED | frozenset({"running"})


def _public_path(path: Any) -> Any:
    if not isinstance(path, str):
        return path
    return redact_text(path)[0]


def _source(record: dict) -> dict | None:
    provenance = record.get("provenance")
    if not provenance:
        return None
    return {
        "node_id": _public_path(provenance.get("node_id")),
        "source_path": _public_path(provenance.get("source_path")),
        "content_sha256": provenance.get("content_sha256"),
    }


def _blank() -> dict:
    return {"value": None, "sources": [], "conflicts": []}


def _merge_values(items: list[tuple[Any, dict]]) -> dict:
    field = _blank()
    field["sources"] = [source for _, source in items]
    distinct: list[Any] = []
    for value, _source in items:
        if all(value != existing for existing in distinct):
            distinct.append(value)
    if len(distinct) == 1:
        field["value"] = distinct[0]
        return field
    if len(distinct) > 1:
        field["conflicts"] = [
            {"value": value, "source": source} for value, source in items
        ]
    return field


def _parse_status(text: str) -> tuple[str | None, str | None]:
    lines = text.splitlines()
    if len(lines) != 1:
        return None, "not_a_single_status_line"
    match = _STATUS_LINE.fullmatch(lines[0])
    if not match:
        return None, "unparsed_status"
    return match.group(1), None


def _parse_end(text: str) -> dict:
    for number, line in enumerate(text.splitlines(), start=1):
        if line == "End":
            return {"observed": True, "line_number": number, "pattern": "^End$"}
    return {"observed": False, "line_number": None, "pattern": "^End$"}


def _loads(text: str) -> Any:
    try:
        data = json.loads(text)
        return _redact_obj(data, 0)
    except (json.JSONDecodeError, RecursionError, ValueError):
        return None


def _redact_obj(node: Any, depth: int) -> Any:
    if depth > 40:
        raise ValueError("nested value is too deep")
    if isinstance(node, str):
        return redact_text(node)[0]
    if isinstance(node, list):
        return [_redact_obj(item, depth + 1) for item in node]
    if isinstance(node, dict):
        return {
            redact_text(key)[0] if isinstance(key, str) else key: _redact_obj(value, depth + 1)
            for key, value in node.items()
        }
    if isinstance(node, float) and (node != node or node in (float("inf"), float("-inf"))):
        return None
    return node


def _parse_exit(text: str) -> dict:
    data = _loads(text)
    if data is None:
        return {"rejected": True, "reason": "invalid_json"}
    if not isinstance(data, dict):
        return {"rejected": True, "reason": "not_an_object"}
    extra = set(data) - {"exit_code", "duration_seconds"}
    if extra:
        return {"rejected": True, "reason": "unexpected_fields"}
    parsed: dict[str, Any] = {"rejected": False, "exit_code": None, "duration_seconds": None}
    if "exit_code" in data:
        value = data["exit_code"]
        if type(value) is not int:
            return {"rejected": True, "reason": "exit_code_type"}
        parsed["exit_code"] = value
    if "duration_seconds" in data:
        value = data["duration_seconds"]
        if (
            type(value) is bool
            or type(value) not in (int, float)
            or value != value
            or value in (float("inf"), float("-inf"))
            or value < 0
        ):
            return {"rejected": True, "reason": "duration_type"}
        parsed["duration_seconds"] = value
    return parsed


def _parse_post(text: str) -> dict:
    data = _loads(text)
    if data is None:
        return {"rejected": True, "reason": "invalid_json"}
    if not isinstance(data, dict):
        return {"rejected": True, "reason": "not_an_object"}
    if set(data) - {"criteria", "numerical_fit"}:
        return {"rejected": True, "reason": "unexpected_fields"}
    criteria = []
    raw_criteria = data.get("criteria", [])
    if not isinstance(raw_criteria, list):
        return {"rejected": True, "reason": "criteria_type"}
    for item in raw_criteria:
        if not isinstance(item, dict) or set(item) != {"id", "met"}:
            return {"rejected": True, "reason": "criterion_shape"}
        if not isinstance(item["id"], str) or item["id"] == "" or type(item["met"]) is not bool:
            return {"rejected": True, "reason": "criterion_type"}
        criteria.append({"id": item["id"], "met": item["met"]})
    numerical = None
    if "numerical_fit" in data and data["numerical_fit"] is not None:
        fit = data["numerical_fit"]
        if not isinstance(fit, dict) or set(fit) != {"metric", "value"}:
            return {"rejected": True, "reason": "numerical_fit_shape"}
        if not isinstance(fit["metric"], str) or fit["metric"] == "":
            return {"rejected": True, "reason": "numerical_fit_type"}
        if type(fit["value"]) not in (int, float) or type(fit["value"]) is bool:
            return {"rejected": True, "reason": "numerical_fit_type"}
        numerical = {"metric": fit["metric"], "value": fit["value"]}
    return {"rejected": False, "criteria": criteria, "numerical_fit": numerical}


def _readable(record: dict) -> bool:
    return record.get("code") is None and isinstance(record.get("text"), str)


def build_packets(spec: dict, records: list[dict], *, interrupted: bool) -> dict:
    """Build evidence, escalation, and a draft note from already retrieved records."""
    errors: list[dict] = []
    by_key = {(record.get("node_id"), record.get("source_path"), record.get("role")): record for record in records}
    ordered: list[dict] = []
    for artifact in spec["artifacts"]:
        key = (artifact["node_id"], artifact["path"], artifact["role"])
        record = by_key.get(key)
        if record is None:
            record = {
                "node_id": artifact["node_id"],
                "source_path": artifact["path"],
                "role": artifact["role"],
                "code": "not_committed",
                "message": "no committed retrieval record; missing evidence was not invented",
                "text": None,
                "provenance": None,
                "redactions": [],
            }
        ordered.append(record)
        if record.get("code"):
            errors.append(
                {
                    "code": record["code"],
                    "message": record.get("message"),
                    "node_id": _public_path(record.get("node_id")),
                    "path": _public_path(record.get("source_path")),
                    "role": record.get("role"),
                }
            )

    status_items: list[tuple[Any, dict]] = []
    end_items: list[tuple[Any, dict]] = []
    exit_items: list[tuple[Any, dict]] = []
    duration_items: list[tuple[Any, dict]] = []
    criteria_items: list[tuple[Any, dict]] = []
    fit_items: list[tuple[Any, dict]] = []
    artifacts = []

    for record in ordered:
        source = _source(record)
        if record.get("provenance"):
            provenance = dict(record["provenance"])
            provenance["node_id"] = _public_path(provenance.get("node_id"))
            provenance["source_path"] = _public_path(provenance.get("source_path"))
            artifacts.append(provenance)
        if not _readable(record):
            continue
        text = record["text"]
        role = record["role"]
        assert source is not None
        if role == "supervisor_status":
            value, problem = _parse_status(text)
            if problem:
                errors.append(
                    {
                        "code": problem,
                        "message": "supervisor status file was not a single status line",
                        "node_id": _public_path(record["node_id"]),
                        "path": _public_path(record["source_path"]),
                        "role": role,
                    }
                )
            else:
                status_items.append((value, source))
        elif role == "solver_log":
            end_items.append((_parse_end(text), source))
        elif role == "exit_record":
            parsed = _parse_exit(text)
            if parsed.get("rejected"):
                errors.append(
                    {
                        "code": "exit_record_rejected",
                        "message": parsed["reason"],
                        "node_id": _public_path(record["node_id"]),
                        "path": _public_path(record["source_path"]),
                        "role": role,
                    }
                )
            else:
                if parsed["exit_code"] is not None:
                    exit_items.append(({"exit_code": parsed["exit_code"]}, source))
                if parsed["duration_seconds"] is not None:
                    duration_items.append(({"seconds": parsed["duration_seconds"]}, source))
        elif role == "postprocessor_report":
            parsed = _parse_post(text)
            if parsed.get("rejected"):
                errors.append(
                    {
                        "code": "postprocessor_rejected",
                        "message": parsed["reason"],
                        "node_id": _public_path(record["node_id"]),
                        "path": _public_path(record["source_path"]),
                        "role": role,
                    }
                )
            else:
                criteria_items.append((parsed["criteria"], source))
                if parsed["numerical_fit"] is not None:
                    fit_items.append((parsed["numerical_fit"], source))

    fields = {name: _blank() for name in FIELD_NAMES}
    fields["original_supervisor_status"] = _merge_values(status_items)
    fields["end_marker_observation"] = _merge_values(end_items)
    fields["evidenced_exit"] = _merge_values(exit_items)
    fields["evidenced_duration"] = _merge_values(duration_items)
    fields["postprocessor_criteria"] = _merge_values(criteria_items)
    # Copied verbatim from the spec. Assessment does not rewrite or infer it.
    if spec.get("human_interpretation") is not None:
        fields["human_interpretation"] = {
            "value": spec["human_interpretation"],
            "sources": [],
            "conflicts": [],
        }
    numerical_fit = _merge_values(fit_items)

    cross: list[dict] = []
    status = fields["original_supervisor_status"]["value"]
    exit_value = fields["evidenced_exit"]["value"]
    end_value = fields["end_marker_observation"]["value"]
    exit_code = exit_value.get("exit_code") if isinstance(exit_value, dict) else None
    status_token = status.casefold() if isinstance(status, str) else ""
    finished = status_token in {item.casefold() for item in _FINISHED}
    failed = status_token in {item.casefold() for item in _FAILED}
    observed = isinstance(end_value, dict) and end_value.get("observed") is True
    absent = isinstance(end_value, dict) and end_value.get("observed") is False
    if finished and type(exit_code) is int and exit_code != 0:
        cross.append(
            {
                "code": "supervisor_finished_but_nonzero_exit",
                "fields": ["original_supervisor_status", "evidenced_exit"],
            }
        )
    if failed and observed:
        cross.append(
            {
                "code": "end_marker_with_failed_status",
                "fields": ["end_marker_observation", "original_supervisor_status"],
            }
        )
    if failed and exit_code == 0:
        cross.append(
            {
                "code": "failed_status_but_zero_exit",
                "fields": ["original_supervisor_status", "evidenced_exit"],
            }
        )
    if finished and absent:
        cross.append(
            {
                "code": "finished_without_end_marker",
                "fields": ["original_supervisor_status", "end_marker_observation"],
            }
        )
    if isinstance(status, str) and status_token not in {item.casefold() for item in _KNOWN_STATUS}:
        cross.append(
            {
                "code": "unrecognized_status",
                "fields": ["original_supervisor_status"],
            }
        )
    if failed and exit_value is None and not isinstance(end_value, dict):
        cross.append(
            {
                "code": "failed_status_without_exit_or_end",
                "fields": ["original_supervisor_status", "evidenced_exit", "end_marker_observation"],
            }
        )
    if status_token == "running" and observed:
        cross.append(
            {
                "code": "end_marker_while_running",
                "fields": ["end_marker_observation", "original_supervisor_status"],
            }
        )
    if isinstance(status, str) and not finished and not failed and exit_value is not None and not observed:
        cross.append(
            {
                "code": "nonterminal_status_with_exit",
                "fields": ["original_supervisor_status", "evidenced_exit", "end_marker_observation"],
            }
        )
    field_conflicts = any(fields[name]["conflicts"] or numerical_fit["conflicts"] for name in fields)
    missing = [name for name in spec["required_fields"] if fields[name]["value"] is None]
    if field_conflicts or cross:
        completeness = "conflicting"
    elif missing or errors or not spec["artifacts"] or not spec["required_fields"]:
        completeness = "incomplete"
    else:
        completeness = "complete"

    reason = "none"
    if interrupted:
        reason = "interrupted"
    elif any(item["code"] == "unknown_node" for item in errors):
        reason = "unknown_node"
    elif any(item["code"] == "unavailable_node" for item in errors):
        reason = "unavailable_node"
    elif completeness == "conflicting":
        reason = "conflicting_evidence"
    elif errors:
        reason = "tool_rejection"
    elif missing:
        reason = "incomplete_evidence"

    needed = []
    if interrupted:
        needed.append("Committed retrieval records are incomplete; missing evidence was not invented.")
    for name in missing:
        needed.append(f"Required field {name} has no value in the retrieved records.")
    for item in cross:
        needed.append(f"Conflict {item['code']} is recorded and was not resolved.")
    if any(fields[name]["conflicts"] for name in fields) or numerical_fit["conflicts"]:
        needed.append("One or more fields have conflicting sources and were left null.")

    digest = spec_sha256(spec)
    evidence = {
        "schema_version": EVIDENCE_VERSION,
        "spec_id": _public_path(spec["spec_id"]),
        "spec_sha256": digest,
        "fields": fields,
        "numerical_fit": numerical_fit,
        "physical_acceptance": None,
        "conflicts": cross,
        "completeness": {"status": completeness, "missing": missing},
        "artifacts": artifacts,
        "human_notes": spec.get("human_notes"),
        "draft_only": True,
    }
    escalation = {
        "escalationId": None,
        "botId": BOT_ID,
        "goal": spec["goal"],
        "attempts": [
            {
                "toolId": "read_artifact",
                "path": _public_path(record.get("source_path")),
                "code": record.get("code"),
            }
            for record in ordered
        ],
        "failure": None if reason == "none" else reason,
        "needed": needed,
        "status": "stored",
        "writeBackPath": None,
        "destination": None,
    }
    note = _draft_note(spec, evidence)
    return {
        "evidence": evidence,
        "escalation": escalation,
        "draft_note": note,
        "decisions": empty_decisions(),
        "errors": errors,
        "interrupted": interrupted,
    }


def _draft_note(spec: dict, evidence: dict) -> dict:
    human_notes = spec.get("human_notes")
    human_interpretation = spec.get("human_interpretation")
    lines = [
        "---",
        f"schema: {NOTE_VERSION}",
        "draft: true",
        "writer: disabled",
        "---",
        "",
        "# DRAFT evidence note",
        "",
        "This draft does not decide acceptance, choose a next test, or promote a design constraint.",
        "Physical acceptance is null. A numerical fit is not physical acceptance.",
        "An End marker is an observation, not an exit, a duration, or an acceptance.",
        "",
    ]
    for name in FIELD_NAMES:
        lines.extend(
            [
                f"## {name}",
                "```json",
                json.dumps(evidence["fields"][name]["value"], ensure_ascii=False, sort_keys=True, allow_nan=False),
                "```",
                "",
            ]
        )
    lines.extend(
        [
            "## numerical_fit",
            "```json",
            json.dumps(evidence["numerical_fit"]["value"], ensure_ascii=False, sort_keys=True, allow_nan=False),
            "```",
            "",
            "## physical_acceptance",
            "null",
            "",
            "## conflicts",
            "```json",
            json.dumps(evidence["conflicts"], ensure_ascii=False, sort_keys=True, allow_nan=False),
            "```",
            "",
            "## human_notes",
            "```json",
            json.dumps(human_notes, ensure_ascii=False),
            "```",
            "",
        ]
    )
    encoded = None if human_notes is None else sha256_bytes(human_notes.encode("utf-8"))
    return {
        "schema_version": NOTE_VERSION,
        "spec_id": _public_path(spec["spec_id"]),
        "draft": True,
        "writer": "disabled",
        "human_notes": human_notes,
        "human_notes_sha256": encoded,
        "human_interpretation": human_interpretation,
        "markdown": "\n".join(lines),
    }


def journal_text(role: str | None, text: str | None) -> str | None:
    """Keep only the parsed evidence, not the artifact body, for the journal."""
    if not isinstance(text, str) or role is None:
        return None
    if role == "supervisor_status":
        value, problem = _parse_status(text)
        if problem or value is None:
            return None
        return f"status: {value}\n"
    if role == "solver_log":
        return "End\n" if _parse_end(text)["observed"] else "\n"
    if role == "exit_record":
        parsed = _parse_exit(text)
        if parsed.get("rejected"):
            return None
        body = {}
        if parsed["exit_code"] is not None:
            body["exit_code"] = parsed["exit_code"]
        if parsed["duration_seconds"] is not None:
            body["duration_seconds"] = parsed["duration_seconds"]
        return json.dumps(body, allow_nan=False)
    if role == "postprocessor_report":
        parsed = _parse_post(text)
        if parsed.get("rejected"):
            return None
        body: dict[str, Any] = {"criteria": parsed["criteria"]}
        if parsed["numerical_fit"] is not None:
            body["numerical_fit"] = parsed["numerical_fit"]
        return json.dumps(body, allow_nan=False)
    return None
