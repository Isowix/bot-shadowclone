# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""The one private file: shared redaction terms plus installation details.

Real installation details (model server address, node names and hardware,
bot names, account names) and the private redaction terms live only in
``private/redaction-terms.json`` (schema ``redaction_terms.v1``, shared with
agent-reinstantiation; see contracts/redaction.v1.json). That path is
git-ignored and must never be committed. The tracked file
``examples/redaction-terms.example.json`` shows the shape with placeholders.
The old ``private/shadowclone.private.json`` is no longer read.

Missing file: nothing private is known, so no real model host is allowlisted
and every live call is refused (fail closed). Malformed file: same, and the
status says ``malformed``. Nothing here opens a connection.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from shadowclone.bundle import repo_root

SCHEMA = "redaction_terms.v1"
PRIVATE_RELATIVE = "private/redaction-terms.json"
LEGACY_RELATIVE = "private/shadowclone.private.json"
EXAMPLE_RELATIVE = "examples/redaction-terms.example.json"
MAX_BYTES = 65536
_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")


class PrivateConfigError(ValueError):
    pass


def private_path() -> Path:
    return repo_root() / PRIVATE_RELATIVE


def load_private(path: Path | None = None) -> dict | None:
    """Return the private document, None if absent. Raises PrivateConfigError if malformed."""
    p = Path(path) if path is not None else private_path()
    if not p.exists() and not p.is_symlink():
        return None
    if p.is_symlink() or not p.is_file():
        raise PrivateConfigError("private config must be a regular file, not a link")
    raw = p.read_bytes()
    if len(raw) > MAX_BYTES:
        raise PrivateConfigError("private config is too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise PrivateConfigError("private config is not valid JSON") from None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise PrivateConfigError(f"private config must be an object with schema {SCHEMA}")
    return doc


def model_server(doc: dict | None) -> tuple[str, int] | None:
    """(host, port) of the model server, or None when not configured."""
    if doc is None:
        return None
    installation = doc.get("installation")
    if installation is None:
        return None
    if not isinstance(installation, dict):
        raise PrivateConfigError("installation must be an object")
    server = installation.get("model_server")
    if server is None:
        return None
    if not isinstance(server, dict) or set(server) != {"host", "port"}:
        raise PrivateConfigError("model_server must have exactly host and port")
    host, port = server["host"], server["port"]
    if not isinstance(host, str) or _HOST.fullmatch(host.lower()) is None or host.lower().endswith(".invalid"):
        raise PrivateConfigError("model_server.host must be a plain host name or IPv4 address")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise PrivateConfigError("model_server.port must be an integer 1-65535")
    return host.lower(), port


def configured_model_server(path: Path | None = None) -> tuple[tuple[str, int] | None, str]:
    """Return (server or None, status) where status is loaded, missing or malformed."""
    try:
        doc = load_private(path)
        server = model_server(doc)
    except (PrivateConfigError, OSError):
        return None, "malformed"
    if doc is None:
        if path is None and (repo_root() / LEGACY_RELATIVE).exists():
            return None, "legacy_only"
        return None, "missing"
    return server, "loaded" if server else "no_model_server"
