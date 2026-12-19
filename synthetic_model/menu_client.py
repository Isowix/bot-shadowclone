# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Menu-benchmark model client (OpenAI-compatible chat completions).

Built and tested only against a fake local HTTP server. A call to a real model
needs the owner's separate approval per batch (see RUN-CARD-PHASE1.md).

Bounds:
- Host allowlist: the same one as the quality batch (the private-config model
  server plus the local mock). Anything else is refused before a socket opens.
- Hard per-call deadline (attack finding R7): the call runs in a worker thread;
  if it is not done by the deadline the connection is closed and TimeoutError is
  raised, so a hung or slow-drip server cannot stall the batch.
- No proxies (http.client never reads proxy settings), no redirects, response
  capped at MAX_RESPONSE_BYTES, HTTP status must be 200.
- The reply text is returned as untrusted data; nothing in it is executed.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from typing import Callable
from urllib.parse import urlsplit

from synthetic_model import quality

MAX_RESPONSE_BYTES = 32768
MAX_OUTPUT_TOKENS = 256
HARD_CAP_CALLS = 76  # 75 per model + 1 connectivity check; the runner's cap is lower or equal


class MenuClientError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _target(base_url: str) -> tuple[str, int, str]:
    parsed = urlsplit(base_url.strip())
    if parsed.scheme != "http" or not parsed.hostname or parsed.query or parsed.fragment or parsed.username:
        raise MenuClientError("invalid_base", "base URL must be plain http://host:port/v1")
    if parsed.path.rstrip("/") != "/v1":
        raise MenuClientError("invalid_base", "base URL path must be /v1")
    port = parsed.port or 80
    if (parsed.hostname, port) not in quality.ALLOWED_HOSTS:
        raise MenuClientError("host_not_allowed", "the host is not on the allowlist; no connection was opened")
    return parsed.hostname, port, "/v1/chat/completions"


def make_model_fn(base_url: str, model: str, *, timeout_s: float = 120.0,
                  max_calls: int = HARD_CAP_CALLS) -> Callable[[str], str]:
    """Return a ModelFn for shadowclone.menu_runner.run_batch."""
    host, port, path = _target(base_url)
    if not isinstance(model, str) or not model or len(model) > 200:
        raise MenuClientError("invalid_model", "model id must be a non-empty string")
    if not 0 < timeout_s <= 600:
        raise MenuClientError("invalid_timeout", "timeout must be in (0, 600] seconds")
    count = {"n": 0}

    def call(prompt: str) -> str:
        if count["n"] >= min(max_calls, HARD_CAP_CALLS):
            raise MenuClientError("call_cap", "client call cap reached")
        count["n"] += 1
        body = json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": MAX_OUTPUT_TOKENS,
            "stream": False,
        }).encode("utf-8")
        box: dict = {}
        conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
        deadline = time.monotonic() + timeout_s

        def work() -> None:
            try:
                conn.request("POST", path, body=body, headers={"Content-Type": "application/json", "Accept": "application/json"})
                resp = conn.getresponse()
                chunks, total = [], 0
                while True:
                    if time.monotonic() > deadline:
                        raise TimeoutError("deadline")
                    chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise MenuClientError("response_too_large", "response exceeded the cap")
                    chunks.append(chunk)
                box["status"], box["body"] = resp.status, b"".join(chunks)
            except BaseException as exc:  # handed to the caller thread
                box["error"] = exc

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(max(0.0, deadline - time.monotonic()))
        if worker.is_alive():
            conn.close()
            raise TimeoutError("hard per-call deadline reached; connection closed")
        conn.close()
        if "error" in box:
            err = box["error"]
            if isinstance(err, (TimeoutError, MenuClientError)):
                raise err
            raise MenuClientError("transport", type(err).__name__)
        if box["status"] != 200:
            raise MenuClientError("http_status", f"HTTP {box['status']}")
        try:
            payload = json.loads(box["body"].decode("utf-8"))
            content = payload["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError):
            raise MenuClientError("bad_payload", "response is not a chat completion") from None
        if not isinstance(content, str):
            raise MenuClientError("bad_payload", "message content is not text")
        return content

    return call
