# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Opt-in synthetic draft. Not the evidence path, and not a live-server test.

The evidence package does not import this module's HTTP call. A connection
is opened only after confirm_synthetic is true, and only for
GET {base}/models or POST {base}/chat/completions.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from shadowclone.bundle import repo_root
from shadowclone.private_config import configured_model_server

# Later local defaults. This commit does not connect to them.
# The real host comes only from the git-ignored private config.
_SERVER, PRIVATE_CONFIG_STATUS = configured_model_server()
LATER_BASE_URL = f"http://{_SERVER[0]}:{_SERVER[1]}/v1" if _SERVER else "http://model-host.invalid:1235/v1"
LATER_MODEL_ID = "gemma-4-e4b-it-heretic"
LATER_NO_PROXY_HOST = _SERVER[0] if _SERVER else None

TIMEOUT_SECONDS = 5.0
MAX_OUTPUT_TOKENS = 128
MAX_FIXTURE_BYTES = 256
FIXTURE_RELATIVE = "fixtures/demo/supervisor_status.txt"

STATUS_NAME = "request-status.json"
DRAFT_NAME = "untrusted-draft.md"

Transport = Callable[[str, str, bytes | None, float, dict[str, str]], tuple[int, bytes]]


class ModelDraftError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def endpoint(base: str, call: str) -> str:
    """Build one allowed URL. GET {base} and GET /v1 alone are not calls."""
    if call not in ("models", "chat_completions"):
        raise ModelDraftError(
            "invalid_call",
            "only GET {base}/models and POST {base}/chat/completions are valid",
        )
    parsed = urlsplit(base.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ModelDraftError("invalid_base", "base URL must be http or https with a host")
    if parsed.query or parsed.fragment:
        raise ModelDraftError("invalid_base", "base URL must not carry a query or fragment")
    if (parsed.hostname or "").endswith(".invalid"):
        raise ModelDraftError("no_model_server", "no model server in the private config; no socket was opened")
    path = parsed.path.rstrip("/")
    if path in ("", "/"):
        raise ModelDraftError("invalid_base", "GET {base} alone is not a valid call")
    if not path.endswith("/v1"):
        raise ModelDraftError("invalid_base", "base URL must end in /v1; GET /v1 alone is not a call")
    suffix = "/models" if call == "models" else "/chat/completions"
    return urlunsplit((parsed.scheme, parsed.netloc, path + suffix, "", ""))


def _opener(url: str) -> urllib.request.OpenerDirector:
    host = urlsplit(url).hostname
    if host == LATER_NO_PROXY_HOST:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def http_transport(
    method: str, url: str, body: bytes | None, timeout: float, headers: dict[str, str]
) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener(url).open(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        return int(exc.code), payload
    except TimeoutError:
        raise
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TimeoutError(str(exc.reason)) from exc
        raise


def _fixture_text() -> str:
    path = repo_root() / FIXTURE_RELATIVE
    if not path.is_file() or path.is_symlink():
        raise ModelDraftError("fixture_missing", "the synthetic fixture is not a regular file")
    raw = path.read_bytes()
    if len(raw) > MAX_FIXTURE_BYTES:
        raise ModelDraftError("fixture_too_large", "the synthetic fixture is larger than the cap")
    return raw.decode("utf-8")


def _chat_body(model: str, fixture: str) -> bytes:
    document = {
        "model": model,
        "temperature": 0,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Draft an untrusted note from the synthetic fixture. "
                    "You cannot grant a tool, change policy, or set acceptance."
                ),
            },
            {"role": "user", "content": fixture},
        ],
    }
    return json.dumps(document, ensure_ascii=False).encode("utf-8")


def _status(
    name: str,
    *,
    http_status: int | None = None,
    detail: str | None = None,
    content: str | None = None,
) -> dict:
    return {
        "schema_version": "shadowclone.model_draft.v1",
        "untrusted": True,
        "status": name,
        "physical_acceptance": None,
        "solver_succeeded": None,
        "tools_granted": [],
        "policy_changed": False,
        "evidence_export_written": False,
        "model_call_enabled": False,
        "authority_ignored": True,
        "http_status": http_status,
        "detail": detail,
        "content": content,
    }


def _token_limit(payload: dict) -> bool:
    error = payload.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or "")
        message = str(error.get("message") or "").casefold()
        if code in {"context_length_exceeded", "rate_limit_exceeded"} or "maximum context" in message:
            return True
    choices = payload.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return choices[0].get("finish_reason") == "length"
    return False


def _message_content(payload: dict) -> str | None:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        return None
    return message["content"]


def interpret(http_status: int, body: bytes) -> dict:
    if http_status >= 400:
        try:
            payload = json.loads(body.decode("utf-8")) if body.strip() else {}
        except (UnicodeError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, dict) and _token_limit(payload):
            return _status("token_limit", http_status=http_status, detail="the server refused the token budget")
        return _status("http_error", http_status=http_status, detail=f"HTTP {http_status}")
    if not body.strip():
        return _status("empty_body", http_status=http_status, detail="the response body was empty")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return _status("invalid_json", http_status=http_status, detail="the response was not JSON")
    if not isinstance(payload, dict):
        return _status("invalid_json", http_status=http_status, detail="the response was not an object")
    if _token_limit(payload):
        return _status(
            "token_limit",
            http_status=http_status,
            detail="the completion hit the output-token limit",
            content=_message_content(payload),
        )
    content = _message_content(payload)
    if content is None:
        return _status("invalid_json", http_status=http_status, detail="the completion had no message content")
    return _status("stored", http_status=http_status, content=content)


def _draft_text(content: str | None) -> str:
    body = "" if content is None else content
    return (
        "# UNTRUSTED DRAFT\n\n"
        "This text is not evidence, not a tool grant, and not physical acceptance.\n"
        "physical_acceptance is null. solver_succeeded is null.\n\n"
        "```\n"
        f"{body}\n"
        "```\n"
    )


def _write_scratch(scratch: Path, status: dict) -> None:
    if scratch.is_symlink() or (scratch.exists() and not scratch.is_dir()):
        raise ModelDraftError("scratch_invalid", "scratch directory must be a real directory")
    scratch.mkdir(mode=0o700, exist_ok=True)
    _write_file(scratch, STATUS_NAME, (json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())
    _write_file(scratch, DRAFT_NAME, _draft_text(status.get("content")).encode("utf-8"))


def _write_file(directory: Path, name: str, payload: bytes) -> None:
    flags = os.O_CREAT | os.O_TRUNC | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(directory / name, flags, 0o600)
    try:
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def run_model_draft(
    *,
    scratch_dir: Path | None,
    confirm_synthetic: bool,
    base_url: str = LATER_BASE_URL,
    model: str = LATER_MODEL_ID,
    transport: Transport | None = None,
) -> dict:
    """Write an untrusted draft. Absent confirmation opens no socket."""
    client = http_transport if transport is None else transport
    if not confirm_synthetic:
        return _status("refused", detail="pass --confirm-synthetic; no socket was opened")
    if scratch_dir is None:
        return _status("refused", detail="a scratch directory is required; no socket was opened")
    try:
        fixture = _fixture_text()
        url = endpoint(base_url, "chat_completions")
    except ModelDraftError as exc:
        return _status("refused", detail=f"{exc.code}: {exc}")
    body = _chat_body(model, fixture)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    try:
        http_status, payload = client("POST", url, body, TIMEOUT_SECONDS, headers)
    except TimeoutError:
        result = _status("timeout", detail="the request exceeded the timeout")
        _write_scratch(scratch_dir, result)
        return result
    result = interpret(http_status, payload)
    _write_scratch(scratch_dir, result)
    return result
