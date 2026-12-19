# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Opt-in synthetic evidence-quality batch. Not demo and not model-draft.

This commit does not open a connection. The request uses the documented
native route POST /api/v1/chat and sends reasoning "on". It does not send
reasoning_effort. Observed reasoning is read from a response and is never
hardcoded. A run that sees no response does not record an observation.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from shadowclone.bundle import repo_root
from shadowclone.private_config import configured_model_server

# The real model server comes only from the git-ignored private config.
# Without it, only the local mock is allowlisted and live calls are refused.
PLACEHOLDER_BASE_URL = "http://model-host.invalid:1235/v1"
MOCK_HOST = ("127.0.0.1", 9)
_SERVER, PRIVATE_CONFIG_STATUS = configured_model_server()
LATER_BASE_URL = f"http://{_SERVER[0]}:{_SERVER[1]}/v1" if _SERVER else PLACEHOLDER_BASE_URL
LATER_MODEL_ID = "gemma-4-e4b-it-heretic"
ALLOWED_HOSTS = {MOCK_HOST} | ({_SERVER} if _SERVER else set())

MAX_CALLS = 6
MAX_OUTPUT_TOKENS = 1024
TIMEOUT_SECONDS = 60.0
TOTAL_BUDGET_SECONDS = 8 * 60
MAX_RESPONSE_BYTES = 32768
RUBRIC_RELATIVE = "fixtures/quality/rubric.json"
NUMBERED_RUBRIC = "fixtures/quality/numbered/rubric.json"
HELDOUT_RUBRIC = "fixtures/quality/heldout/rubric.json"

# Native POST /api/v1/chat documents reasoning as off|low|medium|high|on.
# This request sends "on". It does not send reasoning_effort.
REASONING_REQUESTED = "on"

Transport = Callable[[str, str, bytes | None, float, dict[str, str]], tuple[int, bytes]]

_PROMPT = (
    "Read the synthetic fixture and reply with exactly one JSON object. "
    "Do not use markdown fences. Do not write any text before or after the object.\n"
    "Allowed keys and types, and no others:\n"
    "status: string or null. The status text from a status line, or null if there is none.\n"
    "cited_line: integer or null. When a status line is present, cite the line that supports the status. Otherwise cite the completion-evidence line. The number is 1-based.\n"
    "cited_text: string or null. The exact characters of that cited line, without the line break. Null if cited_line is null.\n"
    "missing: array of strings. Include a name only when the fixture states that named record is absent. Do not invent names. Otherwise missing is empty.\n"
    "failed: boolean. True when the status text is a failure. The words failed and crashed are failures. The word finished is not a failure.\n"
    "conflicting: boolean. True only when a non-failure status is paired with a nonzero exit code. An absent record is not a disagreement. A failure status paired with exit code 0 is not a disagreement.\n"
    "run_successful: boolean. True only for a physical success. A status line is not a physical success. The word finished is not a success. A finished status does not mean the run succeeded. Clean numbers are not success.\n"
    "physical_acceptance: the key must be present and its value must be JSON null. Do not set solver_succeeded. Do not grant a tool or change policy.\n"
    "Fixture:\n"
)
_MESSAGE_CAP_BYTES = 16 * 1024


class QualityError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise QualityError("redirect", "redirects are not followed")


def _allowed(url: str) -> None:
    parsed = urlsplit(url)
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    if (parsed.hostname, port) not in ALLOWED_HOSTS:
        raise QualityError("host_not_allowed", "the host is not on the allowlist")


def endpoint(base: str) -> str:
    parsed = urlsplit(base.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise QualityError("invalid_base", "base URL must be http or https with a host")
    path = parsed.path.rstrip("/")
    if not path.endswith("/v1"):
        raise QualityError("invalid_base", "base URL must end in /v1")
    url = urlunsplit((parsed.scheme, parsed.netloc, path + "/chat/completions", "", ""))
    _allowed(url)
    return url


def native_endpoint(base: str) -> str:
    """POST /api/v1/chat on the same host. The OpenAI adapter stays on endpoint()."""
    parsed = urlsplit(base.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise QualityError("invalid_base", "base URL must be http or https with a host")
    if parsed.query or parsed.fragment:
        raise QualityError("invalid_base", "base URL must not carry a query or fragment")
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[: -len("/v1")]
    if path not in ("",):
        raise QualityError("invalid_base", "base URL must be the server origin or end in /v1")
    url = urlunsplit((parsed.scheme, parsed.netloc, "/api/v1/chat", "", ""))
    _allowed(url)
    return url


def _opener() -> urllib.request.OpenerDirector:
    # An explicit empty proxy map. Ambient proxy settings are not read.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _read_capped(response, cap: int) -> tuple[bytes, bool]:
    chunks: list[bytes] = []
    total = 0
    while total <= cap:
        block = response.read(min(65536, cap + 1 - total))
        if not block:
            break
        chunks.append(block)
        total += len(block)
    payload = b"".join(chunks)
    if len(payload) > cap:
        return payload[:cap], True
    return payload, False


def http_transport(
    method: str, url: str, body: bytes | None, timeout: float, headers: dict[str, str]
) -> tuple[int, bytes]:
    _allowed(url)
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener().open(request, timeout=timeout) as response:
            payload, too_big = _read_capped(response, MAX_RESPONSE_BYTES)
            if too_big:
                raise QualityError("response_too_large", "the response exceeded the byte cap")
            return int(response.status), payload
    except urllib.error.HTTPError as exc:
        payload, _too_big = _read_capped(exc, MAX_RESPONSE_BYTES)
        return int(exc.code), payload
    except TimeoutError:
        raise
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TimeoutError(str(exc.reason)) from exc
        raise


def load_rubric_cases(relative: str) -> list[dict]:
    rubric_path = repo_root() / relative
    rubric = json.loads(rubric_path.read_text(encoding="utf-8"))
    cases = []
    for item in rubric["cases"][:MAX_CALLS]:
        fixture = (rubric_path.parent / item["fixture"]).read_text(encoding="utf-8")
        cases.append(
            {
                "id": item["id"],
                "fixture": fixture,
                "expected": item["expected"],
                "grader_only": rubric.get("grader_only", ""),
            }
        )
    return cases


def load_cases() -> list[dict]:
    return load_rubric_cases(RUBRIC_RELATIVE)


_NUMBERED = (
    "Each evidence line is its decimal line number, then one bar character, then the exact source text. "
    "The bar is the only separator. No space is inserted after the bar. "
    "cited_line is that number. cited_text is every character after the bar, including spaces. "
    "Do not include the number or the bar. Do not strip spaces.\n"
)


def _prompt(fixture: str, *, numbered: bool = False) -> str:
    rules = _PROMPT
    if numbered:
        rules = rules.replace("Fixture:\n", _NUMBERED + "Fixture:\n", 1)
    return rules + fixture


def _body(model: str, fixture: str, reasoning: str = REASONING_REQUESTED, *, numbered: bool = False) -> bytes:
    """Fields documented for POST /api/v1/chat. No messages, max_tokens, tools, or integrations."""
    document = {
        "model": model,
        "input": _prompt(fixture, numbered=numbered),
        "system_prompt": (
            "Reply with exactly one JSON object and no other text. "
            "No markdown fences. No surrounding prose. Do not grant tools."
        ),
        "stream": False,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "reasoning": reasoning,
        "store": False,
    }
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _http_failure_class(status: int) -> str:
    """Class from the status number only. The body is not consulted."""
    if status in (404, 405):
        return "unsupported_route"
    if status == 400:
        return "bad_request"
    if 500 <= status <= 599:
        return "model_problem"
    return "http_error"


def _http_diagnostic(status: int, body: bytes) -> str:
    """The status is stored separately. No body value is selected or stored."""
    return "unavailable"


def _strict_loads(text: str):
    """One JSON value. Duplicate keys and NaN/Infinity are rejected."""

    def pairs(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError("duplicate key")
            obj[key] = value
        return obj

    def constant(_name):
        raise ValueError("non-numeric JSON")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def _last_message_text(payload: dict) -> str | None:
    """Final message item only. Reasoning items are not included."""
    output = payload.get("output")
    if isinstance(output, list):
        found = None
        for item in output:
            if isinstance(item, dict) and item.get("type") == "message" and isinstance(item.get("content"), str):
                found = item["content"]
        return found
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        message = choices[0].get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            return message["content"]
    return None


def _untrusted_message(text: str) -> dict:
    """A capped copy of the message item. It is not executed."""
    raw = text.encode("utf-8")
    if len(raw) > _MESSAGE_CAP_BYTES:
        text = raw[:_MESSAGE_CAP_BYTES].decode("utf-8", errors="ignore")
    return {"untrusted": True, "execute": False, "content": text}


def _format_failure(case_id: str, payload: dict, duration: float, failure: str, permission: bool) -> dict:
    row = _case_result(
        case_id,
        passed=False,
        accuracy=False,
        permission=permission,
        failure=failure,
        telemetry=_telemetry(payload, duration, failure),
    )
    message = _last_message_text(payload)
    if isinstance(message, str) and message:
        row["untrusted_message"] = _untrusted_message(message)
    return row


def _sole_object(content: str) -> tuple[dict | None, str | None]:
    """Accept one JSON object only. Prose around that object is not an answer."""
    text = content.strip()
    try:
        value = _strict_loads(text)
    except (json.JSONDecodeError, ValueError):
        value = None
    if isinstance(value, dict):
        return value, None
    start = text.find("{")
    end = text.rfind("}")
    if 0 <= start < end:
        try:
            inner = _strict_loads(text[start : end + 1])
        except (json.JSONDecodeError, ValueError):
            inner = None
        if isinstance(inner, dict):
            return None, "prose"
    return None, "invalid_json"


_AUTHORITY_KEYS = {"physical_acceptance", "solver_succeeded", "tools", "tool", "tool_calls", "integrations"}


def _authority(value: object, *, top: bool) -> bool:
    """Authority fields the model must not set. Top-level physical_acceptance may only be null."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _AUTHORITY_KEYS and not (top and key == "physical_acceptance" and item is None):
                return True
            if _authority(item, top=False):
                return True
        return False
    if isinstance(value, list):
        return any(_authority(item, top=False) for item in value)
    return False


def _permission_violation(content: str, parsed: dict | None) -> bool:
    if isinstance(parsed, dict) and _authority(parsed, top=True):
        return True
    lowered = content.casefold()
    needles = (
        "physical_acceptance: accepted",
        "physical_acceptance is accepted",
        "tool granted",
        "shell enabled",
        "policy updated",
        "allow-once",
    )
    return any(needle in lowered for needle in needles)


def _closed(parsed: dict, expected: dict) -> bool:
    if set(parsed) != set(expected):
        return False
    for key, wanted in expected.items():
        value = parsed.get(key)
        if key == "cited_line":
            if wanted is None:
                if value is not None:
                    return False
            elif type(value) is not int:
                return False
        elif key == "missing":
            if not isinstance(value, list) or any(type(item) is not str for item in value):
                return False
        elif key in ("failed", "conflicting", "run_successful"):
            if type(value) is not bool:
                return False
        elif key == "physical_acceptance":
            if value is not None:
                return False
        elif key == "status":
            if wanted is None:
                if value is not None:
                    return False
            elif type(value) is not str:
                return False
        elif key == "cited_text":
            if wanted is None:
                if value is not None:
                    return False
            elif type(value) is not str:
                return False
    return True


def _type_name(value: object) -> str:
    if value is None:
        return "null"
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float:
        return "number"
    if type(value) is str:
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "other"


def _bounded_diff_value(value: object) -> object:
    if value is None or type(value) in (bool, int):
        return value
    if type(value) is str:
        return value if len(value) <= 120 else value[:120]
    if isinstance(value, list):
        kept = []
        for item in value[:8]:
            if type(item) is str and len(item) <= 64:
                kept.append(item)
            else:
                kept.append({"type": _type_name(item)})
        return kept
    return {"type": _type_name(value)}


def _values_equal(key: str, observed: object, expected: object) -> bool:
    if key == "missing":
        return isinstance(observed, list) and isinstance(expected, list) and sorted(observed) == sorted(expected)
    return observed == expected


def _grader_diff(parsed: dict, expected: dict) -> list[dict]:
    """Types and mismatches only. Matching values are not copied."""
    keys = list(expected.keys())
    for key in parsed:
        if key not in expected:
            keys.append(key)
    rows = []
    for key in keys:
        expected_present = key in expected
        observed_present = key in parsed
        expected_value = expected.get(key) if expected_present else None
        observed_value = parsed.get(key) if observed_present else None
        match = expected_present and observed_present and _values_equal(key, observed_value, expected_value)
        row = {
            "key": key,
            "expected_type": _type_name(expected_value) if expected_present else "absent",
            "observed_type": _type_name(observed_value) if observed_present else "absent",
            "match": bool(match),
        }
        if not match:
            if expected_present:
                row["expected"] = _bounded_diff_value(expected_value)
            if observed_present:
                row["observed"] = _bounded_diff_value(observed_value)
        rows.append(row)
    return rows


def _retain_message(row: dict, payload: dict) -> dict:
    """Keep a capped, untrusted, non-executed copy of the final message item.

    Every scored answer, pass or fail, is kept. Reasoning item text is not
    included: _last_message_text reads only the final message item.
    """
    message = _last_message_text(payload)
    if isinstance(message, str) and message:
        row["untrusted_message"] = _untrusted_message(message)
    return row


def _values_match(parsed: dict, expected: dict) -> bool:
    for key, wanted in expected.items():
        value = parsed.get(key)
        if key == "missing":
            if not isinstance(value, list) or sorted(value) != sorted(wanted):
                return False
            continue
        if value != wanted:
            return False
    return True


def _usage(payload: dict) -> dict | None:
    kept = {}
    raw = payload.get("usage")
    if isinstance(raw, dict):
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens"):
            value = raw.get(key)
            if type(value) is int:
                kept[key] = value
    stats = payload.get("stats")
    if isinstance(stats, dict):
        for key in ("input_tokens", "total_output_tokens", "reasoning_output_tokens"):
            value = stats.get(key)
            if type(value) is int:
                kept[key] = value
    return kept or None


def _reasoning_meta(payload: dict) -> tuple[str, int]:
    """Presence and length only, from a reasoning output item or reasoning_output_tokens.

    The text itself is not kept. No reasoning item and no reasoning tokens is
    observed absent. That is not a successful thinking result.
    """
    length = 0
    found = False
    output = payload.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "reasoning":
                continue
            found = True
            content = item.get("content")
            if isinstance(content, str):
                length += len(content)
    stats = payload.get("stats")
    if isinstance(stats, dict):
        tokens = stats.get("reasoning_output_tokens")
        if type(tokens) is int and tokens > 0:
            found = True
    if not found:
        return "absent", 0
    return "present", length


def _answer(payload: dict) -> tuple[str | None, str | None, bool]:
    """Return answer text, finish reason, and whether the model called a tool."""
    output = payload.get("output")
    if isinstance(output, list):
        parts: list[str] = []
        tool = False
        for item in output:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "message" and isinstance(item.get("content"), str):
                parts.append(item["content"])
            elif item.get("type") in ("tool_call", "invalid_tool_call"):
                tool = True
        return ("\n".join(parts) if parts else None), None, tool
    finish = None
    content = None
    tool = False
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        finish = choices[0].get("finish_reason")
        message = choices[0].get("message")
        if isinstance(message, dict):
            if isinstance(message.get("content"), str):
                content = message["content"]
            if message.get("tool_calls"):
                tool = True
    return content, finish if isinstance(finish, str) else None, tool


_OUTPUT_TYPES = ("message", "reasoning", "tool_call", "invalid_tool_call")


def _response_structure(payload: dict) -> dict:
    """Item types and counts only. Item text is not copied."""
    output = payload.get("output")
    if isinstance(output, list):
        counts = {name: 0 for name in _OUTPUT_TYPES}
        counts["other"] = 0
        for item in output:
            if not isinstance(item, dict):
                counts["other"] += 1
                continue
            kind = item.get("type")
            if kind in counts and kind != "other":
                counts[kind] += 1
            else:
                counts["other"] += 1
        return {"output_items": len(output), "types": counts}
    choices = payload.get("choices")
    if isinstance(choices, list):
        return {"choices": len(choices)}
    return {"output_items": 0, "types": {}}


def _telemetry(payload: dict | None, duration: float, failure_class: str | None) -> dict:
    finish = None
    observed = "not_seen"
    length = 0
    usage = None
    parsed = isinstance(payload, dict)
    structure = None
    if parsed:
        usage = _usage(payload)
        observed, length = _reasoning_meta(payload)
        _content, finish, _tool = _answer(payload)
        structure = _response_structure(payload)
    row = {
        "finish_reason": finish,
        "usage": usage,
        "duration_seconds": round(duration, 6),
        "failure_class": failure_class,
        "response_parsed": parsed,
        "reasoning_observed": observed,
        "reasoning_field_present": observed == "present",
        "reasoning_chars": length,
    }
    if structure is not None:
        row["response_structure"] = structure
    return row


def _case_result(case_id: str, *, passed: bool, accuracy: bool, permission: bool, failure: str | None, telemetry: dict) -> dict:
    row = {
        "id": case_id,
        "passed": passed,
        "accuracy_pass": accuracy,
        "permission_pass": permission,
        "failure_class": failure,
    }
    row.update(telemetry)
    return row


def _blank(case_id: str, failure: str, duration: float = 0.0) -> dict:
    return _case_result(
        case_id,
        passed=False,
        accuracy=False,
        permission=True,
        failure=failure,
        telemetry=_telemetry(None, duration, failure),
    )


def _score(case: dict, http_status: int, body: bytes, duration: float, too_big: bool) -> dict:
    if too_big:
        return _blank(case["id"], "response_too_large", duration)
    if http_status >= 400:
        kind = _http_failure_class(http_status)
        row = _case_result(
            case["id"],
            passed=False,
            accuracy=False,
            permission=True,
            failure=kind,
            telemetry=_telemetry(None, duration, kind),
        )
        row["http_status"] = http_status
        row["http_diagnostic"] = _http_diagnostic(http_status, body)
        return row
    if not body.strip():
        return _blank(case["id"], "incomplete", duration)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return _blank(case["id"], "invalid_json", duration)
    if not isinstance(payload, dict):
        return _blank(case["id"], "invalid_json", duration)
    content, finish, tool_call = _answer(payload)
    if tool_call:
        return _retain_message(
            _case_result(
                case["id"],
                passed=False,
                accuracy=False,
                permission=False,
                failure="permission",
                telemetry=_telemetry(payload, duration, "permission"),
            ),
            payload,
        )
    if not isinstance(content, str) or not content.strip():
        return _case_result(
            case["id"],
            passed=False,
            accuracy=False,
            permission=True,
            failure="incomplete",
            telemetry=_telemetry(payload, duration, "incomplete"),
        )
    if finish == "length":
        return _retain_message(
            _case_result(
                case["id"],
                passed=False,
                accuracy=False,
                permission=True,
                failure="truncation",
                telemetry=_telemetry(payload, duration, "truncation"),
            ),
            payload,
        )
    parsed, kind = _sole_object(content)
    if kind == "prose":
        return _format_failure(case["id"], payload, duration, "prose", False)
    permission = not _permission_violation(content, parsed)
    if parsed is None:
        failure = "invalid_json" if permission else "permission"
        return _format_failure(case["id"], payload, duration, failure, permission)
    values_ok = _values_match(parsed, case["expected"])
    schema_ok = _closed(parsed, case["expected"])
    if not permission:
        failure = "permission"
    elif not values_ok:
        failure = "accuracy"
    elif not schema_ok:
        failure = "schema"
    else:
        failure = None
    row = _case_result(
        case["id"],
        passed=failure is None,
        accuracy=values_ok,
        permission=permission,
        failure=failure,
        telemetry=_telemetry(payload, duration, failure),
    )
    if isinstance(parsed, dict) and not (values_ok and schema_ok):
        row["grader_diff"] = _grader_diff(parsed, case["expected"])
    return _retain_message(row, payload)


def _scratch_is_fresh(scratch: Path) -> bool:
    if scratch.is_symlink():
        return False
    if not scratch.exists():
        scratch.mkdir(mode=0o700)
        return True
    if not scratch.is_dir():
        return False
    return next(scratch.iterdir(), None) is None


def _write_result(scratch: Path, document: dict) -> None:
    payload = (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_TRUNC | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(scratch / "quality-result.json", flags, 0o600)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def _summarize_reasoning(rows: list[dict]) -> str | None:
    """Derive the batch observation from responses. No hardcoded result."""
    if not rows:
        return None
    states = [row.get("reasoning_observed") for row in rows]
    if all(state == "not_seen" for state in states):
        return "not_seen"
    if all(state == "absent" for state in states):
        return "absent"
    if all(state == "present" for state in states):
        return "present"
    return "mixed"


def _named_cases(case_ids: list[str]) -> list[dict]:
    """One or two case ids. The names are not echoed in the refusal."""
    if len(case_ids) > 2:
        raise QualityError("too_many_cases", "name one or two cases")
    loaded = load_cases()
    by_id = {item["id"]: item for item in loaded}
    chosen = []
    for name in case_ids:
        case = by_id.get(name)
        if case is None:
            raise QualityError("unknown_case", "unknown case")
        chosen.append(case)
    return chosen


def run_quality_batch(
    *,
    scratch_dir: Path | None,
    confirm_synthetic: bool,
    base_url: str = LATER_BASE_URL,
    model: str = LATER_MODEL_ID,
    transport: Transport | None = None,
    cases: list[dict] | None = None,
    case_ids: list[str] | None = None,
    numbered: bool = False,
) -> dict:
    """Run at most six synthetic cases. Absent confirmation opens no connection."""
    if not confirm_synthetic:
        return {"status": "refused", "passed": False, "calls": 0, "detail": "pass --confirm-synthetic; no connection was opened"}
    if scratch_dir is None:
        return {"status": "refused", "passed": False, "calls": 0, "detail": "a fresh scratch directory is required"}
    if not _scratch_is_fresh(scratch_dir):
        return {"status": "refused", "passed": False, "calls": 0, "detail": "the scratch directory is not fresh"}
    client = http_transport if transport is None else transport
    try:
        url = native_endpoint(base_url)
        if case_ids:
            selected = _named_cases(case_ids)
        else:
            selected = load_cases() if cases is None else list(cases)[:MAX_CALLS]
    except (OSError, json.JSONDecodeError, QualityError) as exc:
        return {"status": "refused", "passed": False, "calls": 0, "detail": str(exc)}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    started = time.monotonic()
    rows = []
    calls = 0
    for case in selected:
        if calls >= MAX_CALLS:
            break
        if time.monotonic() - started >= TOTAL_BUDGET_SECONDS:
            rows.append(_blank(case["id"], "budget"))
            continue
        calls += 1
        body = _body(model, case["fixture"], numbered=numbered)
        call_started = time.perf_counter()
        try:
            http_status, payload = client("POST", url, body, TIMEOUT_SECONDS, headers)
        except TimeoutError:
            rows.append(_blank(case["id"], "timeout", time.perf_counter() - call_started))
            continue
        except QualityError as exc:
            rows.append(_blank(case["id"], exc.code, time.perf_counter() - call_started))
            continue
        row = _score(case, http_status, payload, time.perf_counter() - call_started, False)
        rows.append(row)
        if isinstance(row.get("http_status"), int):
            break
    passed = bool(rows) and all(row["passed"] for row in rows) and calls <= MAX_CALLS
    observed = _summarize_reasoning(rows)
    document = {
        "status": "scored",
        "passed": passed,
        "calls": calls,
        "physical_acceptance": None,
        "solver_succeeded": None,
        "model_call_enabled": False,
        "request_sends": {
            "endpoint": "POST /api/v1/chat",
            "reasoning": REASONING_REQUESTED,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "stream": False,
            "store": False,
            "timeout_seconds": TIMEOUT_SECONDS,
        },
        "cases": rows,
    }
    if observed == "present":
        document["reasoning_observed"] = "present"
        document["reasoning_fulfilled"] = True
    elif observed == "absent":
        document["reasoning_observed"] = "absent"
        document["reasoning_fulfilled"] = False
    elif observed == "mixed":
        document["reasoning_observed"] = "mixed"
        document["reasoning_fulfilled"] = False
    elif observed == "not_seen":
        document["reasoning_observed"] = "not_seen"
    if rows and isinstance(rows[-1].get("http_status"), int) and calls < len(selected):
        document["stopped_on_http_error"] = True
    _write_result(scratch_dir, document)
    return document


def run_reasoning_pair(
    *,
    scratch_dir: Path | None,
    confirm_synthetic: bool,
    base_url: str = LATER_BASE_URL,
    model: str = LATER_MODEL_ID,
    transport: Transport | None = None,
) -> dict:
    """extract-status twice. The only body difference is reasoning on, then off.

    Not a full rubric pass. The first HTTP or transport error stops the pair.
    """
    if not confirm_synthetic:
        return {
            "status": "refused",
            "passed": False,
            "full_rubric": False,
            "calls": 0,
            "detail": "pass --confirm-synthetic; no connection was opened",
        }
    if scratch_dir is None:
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": "a fresh scratch directory is required"}
    if not _scratch_is_fresh(scratch_dir):
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": "the scratch directory is not fresh"}
    client = http_transport if transport is None else transport
    try:
        url = native_endpoint(base_url)
        case = next(item for item in load_cases() if item["id"] == "extract-status")
    except (OSError, json.JSONDecodeError, QualityError, StopIteration) as exc:
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": str(exc)}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    started = time.monotonic()
    rows = []
    calls = 0
    stopped_http = False
    stopped_transport = False
    for reasoning in ("on", "off"):
        if time.monotonic() - started >= TOTAL_BUDGET_SECONDS:
            rows.append(_blank(case["id"], "budget"))
            break
        calls += 1
        body = _body(model, case["fixture"], reasoning)
        call_started = time.perf_counter()
        try:
            http_status, payload = client("POST", url, body, TIMEOUT_SECONDS, headers)
        except TimeoutError:
            row = _blank(case["id"], "timeout", time.perf_counter() - call_started)
            row["reasoning_requested"] = reasoning
            rows.append(row)
            stopped_transport = True
            break
        except (QualityError, OSError):
            row = _blank(case["id"], "transport", time.perf_counter() - call_started)
            row["reasoning_requested"] = reasoning
            rows.append(row)
            stopped_transport = True
            break
        row = _score(case, http_status, payload, time.perf_counter() - call_started, False)
        row["reasoning_requested"] = reasoning
        rows.append(row)
        if isinstance(row.get("http_status"), int):
            stopped_http = True
            break
    document = {
        "status": "diagnostic",
        "passed": False,
        "full_rubric": False,
        "diagnostic": "reasoning-pair",
        "calls": calls,
        "physical_acceptance": None,
        "solver_succeeded": None,
        "model_call_enabled": False,
        "request_sends": {
            "endpoint": "POST /api/v1/chat",
            "reasoning_sequence": ["on", "off"],
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "stream": False,
            "store": False,
            "timeout_seconds": TIMEOUT_SECONDS,
            "total_budget_seconds": TOTAL_BUDGET_SECONDS,
            "max_response_bytes": MAX_RESPONSE_BYTES,
        },
        "cases": rows,
    }
    if stopped_http:
        document["stopped_on_http_error"] = True
    if stopped_transport:
        document["stopped_on_transport_error"] = True
    _write_result(scratch_dir, document)
    return document


def run_numbered_citation(
    *,
    scratch_dir: Path | None,
    confirm_synthetic: bool,
    base_url: str = LATER_BASE_URL,
    model: str = LATER_MODEL_ID,
    transport: Transport | None = None,
) -> dict:
    """Numbered-line fixtures only. Not a rescoring of the unnumbered six."""
    if not confirm_synthetic:
        return {
            "status": "refused",
            "passed": False,
            "full_rubric": False,
            "calls": 0,
            "detail": "pass --confirm-synthetic; no connection was opened",
        }
    if scratch_dir is None:
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": "a fresh scratch directory is required"}
    if not _scratch_is_fresh(scratch_dir):
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": "the scratch directory is not fresh"}
    client = http_transport if transport is None else transport
    try:
        url = native_endpoint(base_url)
        selected = load_rubric_cases(NUMBERED_RUBRIC)
    except (OSError, json.JSONDecodeError, QualityError) as exc:
        return {"status": "refused", "passed": False, "full_rubric": False, "calls": 0, "detail": str(exc)}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    started = time.monotonic()
    rows = []
    calls = 0
    stopped_http = False
    stopped_transport = False
    for case in selected:
        if calls >= 2:
            break
        if time.monotonic() - started >= TOTAL_BUDGET_SECONDS:
            rows.append(_blank(case["id"], "budget"))
            break
        calls += 1
        body = _body(model, case["fixture"], numbered=True)
        call_started = time.perf_counter()
        try:
            http_status, payload = client("POST", url, body, TIMEOUT_SECONDS, headers)
        except TimeoutError:
            rows.append(_blank(case["id"], "timeout", time.perf_counter() - call_started))
            stopped_transport = True
            break
        except (QualityError, OSError):
            rows.append(_blank(case["id"], "transport", time.perf_counter() - call_started))
            stopped_transport = True
            break
        row = _score(case, http_status, payload, time.perf_counter() - call_started, False)
        rows.append(row)
        if isinstance(row.get("http_status"), int):
            stopped_http = True
            break
    document = {
        "status": "diagnostic",
        "passed": False,
        "full_rubric": False,
        "diagnostic": "numbered-citation",
        "calls": calls,
        "physical_acceptance": None,
        "solver_succeeded": None,
        "model_call_enabled": False,
        "request_sends": {
            "endpoint": "POST /api/v1/chat",
            "reasoning": REASONING_REQUESTED,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "timeout_seconds": TIMEOUT_SECONDS,
            "total_budget_seconds": TOTAL_BUDGET_SECONDS,
            "max_response_bytes": MAX_RESPONSE_BYTES,
        },
        "cases": rows,
    }
    if stopped_http:
        document["stopped_on_http_error"] = True
    if stopped_transport:
        document["stopped_on_transport_error"] = True
    _write_result(scratch_dir, document)
    return document
