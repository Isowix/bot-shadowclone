# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Allowlisted reads. Checks run before any byte is returned."""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from shadowclone.contract import sha256_bytes

VAULT_COMPONENTS = frozenset({"vault", "syncthing", ".obsidian"})
GEOMETRY_MARKER = "BEGIN SYNTHETIC GEOMETRY PAYLOAD"

REDACTION_CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "redaction.v1.json"
# Evidence redaction does not honour pointer phrasing ("stored in ..."): a value
# next to pointer words is still redacted. This is the redaction.v1 exemption flag.
POINTER_EXEMPTION = False


def _load_secret_patterns(path: Path = REDACTION_CONTRACT) -> tuple[re.Pattern, ...]:
    """Evidence-profile patterns from the shared redaction contract, in list order.

    Fails closed: a missing or unreadable contract stops the import rather than
    letting evidence through unredacted.
    """
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        patterns = tuple(
            re.compile(item["pattern"]) for item in doc["secret_patterns"] if "evidence" in item["profiles"]
        )
    except (OSError, ValueError, KeyError, TypeError, re.error) as exc:
        raise RuntimeError(f"shared redaction contract unusable: {type(exc).__name__}") from None
    if doc.get("contract") != "redaction.v1" or not patterns:
        raise RuntimeError("shared redaction contract unusable: wrong contract or no evidence patterns")
    return patterns


_SECRET_PATTERNS = _load_secret_patterns()


def format_time(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("retrieval time must be timezone-aware")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_directory_nofollow(path: Path) -> int | None:
    """Open a directory without following any path component, including ancestors."""
    text = os.fspath(path)
    if not text.startswith("/"):
        return None
    parts = PurePosixPath(text).parts[1:]
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except OSError:
        os.close(fd)
        return None


def _header_is_private_key(header: str) -> bool:
    folded = header.casefold().strip()
    if "private key" not in folded or len(folded) > 80:
        return False
    return all(character.isalnum() or character == " " for character in folded)


def _ascii_lower(text: str) -> str:
    return text.translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"))


def _with_same_newlines(span: str) -> str:
    """Replace a block without moving later lines in the original file."""
    return "[REDACTED:secret]" + ("\n" * span.count("\n"))


def _redact_marked_blocks(text: str, begin: str, end: str) -> tuple[str, int]:
    """Replace begin/end blocks in one forward scan. A missing end does not backtrack."""
    parts: list[str] = []
    cursor = 0
    count = 0
    while cursor < len(text):
        start = text.find(begin, cursor)
        if start < 0:
            parts.append(text[cursor:])
            break
        finish = text.find(end, start + len(begin))
        parts.append(text[cursor:start])
        stop = len(text) if finish < 0 else finish + len(end)
        parts.append(_with_same_newlines(text[start:stop]))
        count += 1
        if finish < 0:
            return "".join(parts), count
        cursor = stop
    return "".join(parts), count


def _marker_header(text: str, lowered: str, marker_at: int, marker: str) -> tuple[str, int] | None:
    """Return the header and the index just after it. A missing close ends at the line."""
    content_at = marker_at + len(marker)
    dashes = lowered.find("-----", content_at)
    newline = lowered.find("\n", content_at)
    if dashes < 0 or (newline >= 0 and newline < dashes):
        stop = newline if newline >= 0 else len(text)
        return text[content_at:stop], stop
    return text[content_at:dashes], dashes + 5


def _redact_private_keys(text: str) -> tuple[str, int]:
    """One forward pass. Nested and unclosed private-key-like blocks are consumed once."""
    begin = "-----begin "
    end_mark = "-----end "
    lowered = _ascii_lower(text)
    parts: list[str] = []
    cursor = 0
    count = 0
    length = len(text)
    while cursor < length:
        start = lowered.find(begin, cursor)
        if start < 0:
            parts.append(text[cursor:])
            break
        parsed = _marker_header(text, lowered, start, begin)
        if parsed is None or not _header_is_private_key(parsed[0]):
            parts.append(text[cursor:start + len(begin)])
            cursor = start + len(begin)
            continue
        pos = parsed[1]
        depth = 1
        while pos < length and depth > 0:
            marker = lowered.find("-----", pos)
            if marker < 0:
                pos = length
                break
            if lowered.startswith(begin, marker):
                nested = _marker_header(text, lowered, marker, begin)
                if nested is not None and _header_is_private_key(nested[0]):
                    depth += 1
                    pos = nested[1]
                else:
                    pos = marker + 5
                continue
            if lowered.startswith(end_mark, marker):
                closing = _marker_header(text, lowered, marker, end_mark)
                if closing is not None and _header_is_private_key(closing[0]):
                    depth -= 1
                    pos = closing[1]
                    continue
            pos = marker + 5
        parts.append(text[cursor:start])
        parts.append(_with_same_newlines(text[start:pos]))
        count += 1
        cursor = pos
    return "".join(parts), count


def redact_text(text: str) -> tuple[str, list[dict]]:
    """Redact secret-shaped text. Human notes must not be passed here.

    Patterns do not cross a newline, so a following End marker stays intact.
    An unclosed private-key header consumes the rest of the text in that same pass.
    A pattern list is still not every secret.
    """
    redactions: list[dict] = []
    cleaned, private_count = _redact_private_keys(text)
    if private_count:
        redactions.append({"kind": "secret", "count": private_count})
    cleaned, synthetic_count = _redact_marked_blocks(
        cleaned, "BEGIN SYNTHETIC PRIVATE KEY", "END SYNTHETIC PRIVATE KEY"
    )
    if synthetic_count:
        redactions.append({"kind": "secret", "count": synthetic_count})
    for pattern in _SECRET_PATTERNS:
        matches = list(pattern.finditer(cleaned))
        if not matches:
            continue
        redactions.append({"kind": "secret", "count": len(matches)})
        cleaned = pattern.sub("[REDACTED:secret]", cleaned)
    return cleaned, redactions


def _within(child: str, parent: str) -> bool:
    child_path = Path(child)
    parent_path = Path(parent)
    try:
        child_path.relative_to(parent_path)
    except ValueError:
        return False
    return True


def _vault_component(name: str) -> bool:
    return name.casefold() in VAULT_COMPONENTS


def path_parts(relative: str) -> tuple[str | None, tuple[str, ...]]:
    """Return (error_code, parts). Reject traversal, URLs, and vault-like names."""
    if not isinstance(relative, str) or relative == "" or "\x00" in relative:
        return "invalid_path", ()
    if "\\" in relative or relative.startswith("//") or "://" in relative:
        return "invalid_path", ()
    if relative.startswith("/"):
        return "invalid_path", ()
    parts = PurePosixPath(relative).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return "invalid_path", ()
    if any(_vault_component(part) for part in parts):
        return "vault_path", ()
    return None, parts


def _failure(code: str, message: str) -> dict:
    return {
        "ok": False,
        "code": code,
        "message": message,
        "text": None,
        "provenance": None,
        "redactions": [],
    }


def _close_all(fds: list[int]) -> None:
    for fd in reversed(fds):
        try:
            os.close(fd)
        except OSError:
            pass


def check_directory(base: Path, relative: str) -> Path:
    """Open a relative directory inside base without following symlinks."""
    code, parts = path_parts(relative)
    if code == "invalid_path":
        raise ValueError("invalid root")
    if code == "vault_path":
        raise ValueError("vault root")
    if any(_vault_component(part) for part in base.parts):
        raise ValueError("vault base")
    try:
        base_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise ValueError("base is not an openable directory") from exc
    fds = [base_fd]
    try:
        current = base_fd
        for part in parts:
            try:
                current = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.EMLINK):
                    raise ValueError("symlink root") from exc
                raise ValueError("root cannot be opened") from exc
            fds.append(current)
        resolved = Path(os.path.realpath(f"/proc/self/fd/{current}"))
        base_real = Path(os.path.realpath(base))
        if not _within(str(resolved), str(base_real)):
            raise ValueError("root escapes base")
        if any(_vault_component(part) for part in resolved.parts):
            raise ValueError("vault root")
        return resolved
    finally:
        _close_all(fds)


def read_artifact(
    root: Path,
    relative: str,
    *,
    node_id: str,
    max_bytes: int,
    timeout_seconds: float,
    now: datetime,
) -> dict:
    """Read one regular file under root, or return a structured refusal."""
    code, parts = path_parts(relative)
    if code is not None:
        message = "path is not an allowlisted relative file"
        if code == "vault_path":
            message = "vault-like path components are rejected"
        return _failure(code, message)
    fds: list[int] = []
    try:
        root_fd = open_directory_nofollow(Path(root))
        if root_fd is None:
            return _failure("symlink_escape", "artifact root is not a stable directory")
        fds.append(root_fd)
        current = root_fd
        for part in parts[:-1]:
            try:
                current = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current
                )
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.EMLINK, errno.ENOTDIR):
                    return _failure("symlink_escape", "a path component is a symlink")
                if exc.errno == errno.ENOENT:
                    return _failure("not_found", "path does not exist")
                return _failure("invalid_path", "a path component cannot be opened")
            fds.append(current)
        try:
            file_fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=current,
            )
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.EMLINK):
                return _failure("symlink_escape", "the file path is a symlink")
            if exc.errno == errno.ENOENT:
                return _failure("not_found", "file does not exist")
            return _failure("invalid_path", "file cannot be opened")
        fds.append(file_fd)
        info = os.fstat(file_fd)
        if not stat.S_ISREG(info.st_mode):
            return _failure("not_regular_file", "only regular files can be read")
        if info.st_nlink > 1:
            return _failure("hardlink", "hardlinked files are refused")
        real = os.path.realpath(f"/proc/self/fd/{file_fd}")
        root_real = os.path.realpath(root)
        if not _within(real, root_real):
            return _failure("symlink_escape", "the opened file is outside the root")
        if any(_vault_component(part) for part in Path(real).parts):
            return _failure("vault_path", "the resolved path is vault-like")
        if info.st_size > max_bytes:
            return _failure("oversized", "file exceeds the size cap")
        deadline = time.monotonic() + timeout_seconds
        chunks: list[bytes] = []
        remaining = info.st_size
        while remaining > 0:
            if time.monotonic() >= deadline:
                return _failure("read_timeout", "read exceeded the timeout")
            try:
                block = os.read(file_fd, min(65536, remaining))
            except OSError:
                return _failure("invalid_path", "read failed")
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        raw = b"".join(chunks)
    finally:
        _close_all(fds)

    text = raw.decode("utf-8", errors="replace")
    content_hash = sha256_bytes(raw)
    retrieved = format_time(now)
    if GEOMETRY_MARKER in text:
        return {
            "ok": False,
            "code": "geometry_rejected",
            "message": "geometry-shaped payload was rejected",
            "text": None,
            "redactions": [{"kind": "geometry", "count": 1}],
            "provenance": {
                "node_id": node_id,
                "source_path": relative,
                "content_sha256": content_hash,
                "redacted_sha256": None,
                "retrieval_time": retrieved,
                "size_bytes": len(raw),
                "rejected": "geometry_payload",
            },
        }
    redacted, redactions = redact_text(text)
    redacted_hash = sha256_bytes(redacted.encode("utf-8"))
    return {
        "ok": True,
        "code": None,
        "message": None,
        "text": redacted,
        "redactions": redactions,
        "provenance": {
            "node_id": node_id,
            "source_path": relative,
            "content_sha256": content_hash,
            "redacted_sha256": redacted_hash,
            "retrieval_time": retrieved,
            "size_bytes": len(raw),
            "rejected": None,
        },
    }
