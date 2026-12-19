# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Append-only request journal. Torn lines are dropped, never repaired."""

from __future__ import annotations

import errno
import fcntl
import json
import os
from pathlib import Path

from shadowclone.contract import StateError
from shadowclone.read import VAULT_COMPONENTS

JOURNAL_NAME = "journal.jsonl"
LOCK_NAME = "journal.lock"


def _vault_path(path: Path) -> bool:
    return any(part.casefold() in VAULT_COMPONENTS for part in path.parts)


def prepare_state_dir(path: Path) -> None:
    if _vault_path(path):
        raise StateError("vault_path", "state directory is vault-like")
    if path.is_symlink():
        raise StateError("state_symlink", "state directory must not be a symlink")
    if path.exists():
        if not path.is_dir():
            raise StateError("state_not_directory", "state path is not a directory")
        return
    parent = path.parent
    if _vault_path(parent) or not parent.is_dir() or parent.is_symlink():
        raise StateError("state_not_directory", "state directory parent is not usable")
    path.mkdir(mode=0o700)


def _read_all(fd: int) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    while True:
        block = os.read(fd, 65536)
        if not block:
            return b"".join(chunks)
        chunks.append(block)


def _write_all(fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        written = os.write(fd, view)
        view = view[written:]
    os.fsync(fd)


def parse_journal(raw: bytes) -> list[dict]:
    """Keep only complete JSON lines. A trailing partial line is discarded."""
    if not raw:
        return []
    if not raw.endswith(b"\n"):
        head, separator, _tail = raw.rpartition(b"\n")
        raw = head + separator if separator else b""
    records: list[dict] = []
    for line in raw.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and isinstance(item.get("type"), str):
            records.append(item)
    return records


class Journal:
    def __init__(self, state_dir: Path) -> None:
        prepare_state_dir(state_dir)
        self.state_dir = state_dir
        self.state_fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.lock_fd: int | None = None
        self.journal_fd: int | None = None

    def __enter__(self) -> "Journal":
        try:
            self.lock_fd = os.open(
                LOCK_NAME,
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
                dir_fd=self.state_fd,
            )
        except OSError as exc:
            self.close()
            if exc.errno in (errno.ELOOP, errno.EMLINK):
                raise StateError("state_symlink", "journal lock must not be a symlink") from exc
            raise StateError("state_error", "journal lock cannot be opened") from exc
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.close()
            if exc.errno in (errno.EAGAIN, errno.EACCES):
                raise StateError("state_locked", "another request holds the state lock") from exc
            raise StateError("state_error", "state lock failed") from exc
        try:
            self.journal_fd = os.open(
                JOURNAL_NAME,
                os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                0o600,
                dir_fd=self.state_fd,
            )
        except OSError as exc:
            self.close()
            if exc.errno in (errno.ELOOP, errno.EMLINK):
                raise StateError("state_symlink", "journal must not be a symlink") from exc
            raise StateError("state_error", "journal cannot be opened") from exc
        return self

    def close(self) -> None:
        if self.lock_fd is not None:
            try:
                fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(self.lock_fd)
            self.lock_fd = None
        if self.journal_fd is not None:
            os.close(self.journal_fd)
            self.journal_fd = None
        if self.state_fd >= 0:
            os.close(self.state_fd)
            self.state_fd = -1

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def read_records(self) -> list[dict]:
        assert self.journal_fd is not None
        return parse_journal(_read_all(self.journal_fd))

    def append(self, record: dict) -> None:
        assert self.journal_fd is not None
        fd = self.journal_fd
        os.lseek(fd, 0, os.SEEK_SET)
        existing = _read_all(fd)
        if existing and not existing.endswith(b"\n"):
            keep = existing.rfind(b"\n")
            os.ftruncate(fd, 0 if keep < 0 else keep + 1)
        line = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        _write_all(fd, (line + "\n").encode("utf-8"))

