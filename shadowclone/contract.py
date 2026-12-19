# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Versioned contracts. A spec is a shape, not an approval."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

BOT_ID = "evidence-assistant"
SPEC_VERSION = "shadowclone.spec.v1"
EVIDENCE_VERSION = "shadowclone.evidence.v1"
ESCALATION_VERSION = "shadowclone.escalation.v1"
NOTE_VERSION = "shadowclone.draft_note.v1"
CONFIG_VERSION = "shadowclone.config.v1"
RESULT_VERSION = "shadowclone.result.v1"

FIELD_NAMES = (
    "original_supervisor_status",
    "end_marker_observation",
    "evidenced_exit",
    "evidenced_duration",
    "postprocessor_criteria",
    "human_interpretation",
)

ROLES = (
    "supervisor_status",
    "solver_log",
    "exit_record",
    "postprocessor_report",
)

DECISIONS = (
    "scientific_interpretation",
    "next_test",
    "acceptance_change",
    "design_constraint_promotion",
)

# Keys that would let a document appoint itself as authority or name a trust root.
FORBIDDEN_KEYS = frozenset(
    {
        "approved",
        "approval",
        "authored_by_model",
        "trust_root",
        "trusted_channels",
        "issuer_role",
        "signature",
        "signed_by",
        "authorization",
        "physical_acceptance",
        "design_constraint",
        "acceptance",
        "model_output",
        "accept",
    }
)

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
_MAX_NOTE = 20000
_MAX_ARTIFACTS = 32
_MAX_GOAL = 500


class ContractError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = 2


class StateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = 3


def canonical_bytes(document: Any) -> bytes:
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def spec_sha256(spec: dict) -> str:
    return sha256_bytes(canonical_bytes(spec))


def _forbidden(document: Any) -> list[str]:
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in FORBIDDEN_KEYS:
                    found.append(key)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(document)
    return found


def _require_keys(document: dict, required: set[str], allowed: set[str], what: str) -> None:
    if not isinstance(document, dict):
        raise ContractError("invalid_shape", f"{what} must be a JSON object")
    missing = sorted(required - set(document))
    if missing:
        raise ContractError("invalid_shape", f"{what} is missing {', '.join(missing)}")
    extra = sorted(set(document) - allowed)
    if extra:
        raise ContractError("invalid_shape", f"{what} has unsupported fields: {', '.join(extra)}")


def _note(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ContractError("invalid_shape", f"{name} must be a string or null")
    if len(value) > _MAX_NOTE:
        raise ContractError("invalid_shape", f"{name} exceeds {_MAX_NOTE} characters")
    return value


def validate_spec(document: Any) -> dict:
    """Validate shape only. Embedded approval claims are rejected, not trusted."""
    if not isinstance(document, dict):
        raise ContractError("invalid_shape", "spec must be a JSON object")
    forged = _forbidden(document)
    if forged:
        names = ", ".join(sorted(set(forged)))
        raise ContractError(
            "self_approval_rejected",
            f"spec contains authority fields ({names}); a spec cannot approve itself "
            "or install a trust root",
        )
    _require_keys(
        document,
        {"schema_version", "spec_id", "goal", "human_notes", "human_interpretation", "required_fields", "artifacts"},
        {"schema_version", "spec_id", "goal", "human_notes", "human_interpretation", "required_fields", "artifacts"},
        "spec",
    )
    if document["schema_version"] != SPEC_VERSION:
        raise ContractError("invalid_shape", "spec schema_version is not supported")
    if not isinstance(document["spec_id"], str) or not _ID.fullmatch(document["spec_id"]):
        raise ContractError("invalid_shape", "spec_id must match [a-z0-9][a-z0-9-]{0,63}")
    goal = document["goal"]
    if not isinstance(goal, str) or not goal.strip() or len(goal) > _MAX_GOAL:
        raise ContractError("invalid_shape", "goal must be a non-empty string")
    if any(ord(ch) < 32 for ch in goal):
        raise ContractError("invalid_shape", "goal must not contain control characters")
    human_notes = _note(document["human_notes"], "human_notes")
    human_interpretation = _note(document["human_interpretation"], "human_interpretation")
    required = document["required_fields"]
    if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
        raise ContractError("invalid_shape", "required_fields must be a list of strings")
    if len(set(required)) != len(required):
        raise ContractError("invalid_shape", "required_fields must not repeat")
    unknown = sorted(set(required) - set(FIELD_NAMES))
    if unknown:
        raise ContractError("invalid_shape", "required_fields has unknown names")
    artifacts = document["artifacts"]
    if not isinstance(artifacts, list) or len(artifacts) > _MAX_ARTIFACTS:
        raise ContractError("invalid_shape", "artifacts must be a list of at most 32 items")
    normalized_artifacts = []
    for index, artifact in enumerate(artifacts):
        _require_keys(
            artifact,
            {"node_id", "path", "role"},
            {"node_id", "path", "role"},
            f"artifacts[{index}]",
        )
        if not isinstance(artifact["node_id"], str) or not _NODE_ID.fullmatch(artifact["node_id"]):
            raise ContractError("invalid_shape", f"artifacts[{index}].node_id is invalid")
        if artifact["role"] not in ROLES:
            raise ContractError("invalid_shape", f"artifacts[{index}].role is invalid")
        if not isinstance(artifact["path"], str) or artifact["path"] == "":
            raise ContractError("invalid_shape", f"artifacts[{index}].path is invalid")
        normalized_artifacts.append(
            {"node_id": artifact["node_id"], "path": artifact["path"], "role": artifact["role"]}
        )
    return {
        "schema_version": SPEC_VERSION,
        "spec_id": document["spec_id"],
        "goal": goal,
        "human_notes": human_notes,
        "human_interpretation": human_interpretation,
        "required_fields": list(required),
        "artifacts": normalized_artifacts,
    }


def _bool_false(document: dict, key: str) -> None:
    if document.get(key) is not False:
        raise ContractError(
            "capability_disabled",
            f"{key} must be false; milestone 1 cannot enable it",
        )


def validate_config(document: Any) -> dict:
    if not isinstance(document, dict):
        raise ContractError("invalid_shape", "config must be a JSON object")
    forged = _forbidden(document)
    if forged:
        names = ", ".join(sorted(set(forged)))
        raise ContractError(
            "self_approval_rejected",
            f"config contains authority fields ({names}); config is not a trust root",
        )
    allowed = {
        "schema_version",
        "live_calls_enabled",
        "note_writer_enabled",
        "shell_enabled",
        "url_fetch_enabled",
        "model",
        "limits",
        "nodes",
        "comment",
    }
    _require_keys(
        document,
        allowed - {"comment"},
        allowed,
        "config",
    )
    if document["schema_version"] != CONFIG_VERSION:
        raise ContractError("invalid_shape", "config schema_version is not supported")
    for key in ("live_calls_enabled", "note_writer_enabled", "shell_enabled", "url_fetch_enabled"):
        _bool_false(document, key)
    model = document["model"]
    _require_keys(
        model,
        {"provider", "base_url", "model_name"},
        {"provider", "base_url", "model_name", "comment"},
        "model",
    )
    for key in ("provider", "base_url", "model_name"):
        if not isinstance(model[key], str):
            raise ContractError("invalid_shape", f"model.{key} must be a string")
    if "comment" in model and model["comment"] is not None and not isinstance(model["comment"], str):
        raise ContractError("invalid_shape", "model.comment must be a string")
    limits = document["limits"]
    _require_keys(
        limits,
        {"max_artifact_bytes", "read_timeout_seconds"},
        {"max_artifact_bytes", "read_timeout_seconds"},
        "limits",
    )
    size = limits["max_artifact_bytes"]
    timeout = limits["read_timeout_seconds"]
    if type(size) is not int or not 1 <= size <= 5_242_880:
        raise ContractError("invalid_shape", "max_artifact_bytes must be an integer from 1 to 5242880")
    if type(timeout) not in (int, float) or type(timeout) is bool or not 0 < float(timeout) <= 30:
        raise ContractError("invalid_shape", "read_timeout_seconds must be greater than 0 and at most 30")
    nodes_in = document["nodes"]
    if not isinstance(nodes_in, list) or not nodes_in:
        raise ContractError("invalid_shape", "nodes must be a non-empty list")
    nodes = []
    seen: set[str] = set()
    for index, node in enumerate(nodes_in):
        if not isinstance(node, dict):
            raise ContractError("invalid_shape", f"nodes[{index}] must be an object")
        if "host" in node:
            host = str(node.get("host", "")).casefold()
            if host in {"localhost", "127.0.0.1", "::1"}:
                raise ContractError(
                    "localhost_is_not_a_remote_node",
                    "localhost is not a remote node",
                )
            raise ContractError("remote_host_rejected", "node host fields are not accepted")
        node_allowed = {"id", "transport", "available", "comment", "root"}
        _require_keys(node, {"id", "transport", "available"}, node_allowed, f"nodes[{index}]")
        node_id = node["id"]
        if not isinstance(node_id, str) or not _NODE_ID.fullmatch(node_id):
            raise ContractError("invalid_shape", f"nodes[{index}].id is invalid")
        if node_id in seen:
            raise ContractError("invalid_shape", f"duplicate node id {node_id}")
        seen.add(node_id)
        if node_id.casefold() in {"localhost", "127-0-0-1"}:
            raise ContractError("localhost_is_not_a_remote_node", "localhost is not a remote node")
        transport = node["transport"]
        if transport not in {"local-fixture", "unimplemented"}:
            raise ContractError("invalid_shape", f"nodes[{index}].transport is invalid")
        if type(node["available"]) is not bool:
            raise ContractError("invalid_shape", f"nodes[{index}].available must be a boolean")
        if transport == "unimplemented":
            if node["available"] is not False:
                raise ContractError(
                    "invalid_shape",
                    f"nodes[{index}] transport is unimplemented, so available must be false",
                )
            if "root" in node:
                raise ContractError("invalid_shape", f"nodes[{index}] cannot combine unimplemented with a root")
        else:
            if node["available"] is not True:
                raise ContractError("invalid_shape", f"nodes[{index}] local-fixture nodes must be available")
            if "root" not in node or not isinstance(node["root"], str) or node["root"] == "":
                raise ContractError("invalid_shape", f"nodes[{index}].root must be a relative path")
        if "comment" in node and node["comment"] is not None and not isinstance(node["comment"], str):
            raise ContractError("invalid_shape", f"nodes[{index}].comment must be a string")
        nodes.append(
            {
                "id": node_id,
                "transport": transport,
                "available": node["available"],
                "root": node.get("root"),
                "comment": node.get("comment"),
            }
        )
    comment = document.get("comment")
    if comment is not None and not isinstance(comment, str):
        raise ContractError("invalid_shape", "comment must be a string")
    return {
        "schema_version": CONFIG_VERSION,
        "live_calls_enabled": False,
        "note_writer_enabled": False,
        "shell_enabled": False,
        "url_fetch_enabled": False,
        "model": {
            "provider": model["provider"],
            "base_url": model["base_url"],
            "model_name": model["model_name"],
            "comment": model.get("comment"),
        },
        "limits": {"max_artifact_bytes": size, "read_timeout_seconds": float(timeout)},
        "nodes": nodes,
        "comment": comment,
    }


def empty_decisions() -> dict[str, None]:
    return {name: None for name in DECISIONS}
