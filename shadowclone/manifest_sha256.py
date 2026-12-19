# Licensed under the Apache License, Version 2.0. See LICENSE.

"""Shared manifest.sha256 validator (contract: manifest_sha256.v1).

One implementation, byte-identical in agent-reinstantiation (tools/) and
ShadowClone (shadowclone/). contracts/SHARED.sha256 pins the bytes in both.

Canonical line: 64 lowercase hex digits, exactly two spaces, then a relative
POSIX path. Blank lines and lines starting with '#' are comments. One leading
'./' on a path is accepted and normalised away (sha256sum-style manifests);
checks then apply to the normalised path. Nothing else is accepted: no
uppercase hex, no '*' binary marker, no single space, no trailing whitespace,
no CR, no absolute paths, no other '.' or any '..' components, no backslashes,
no non-printing characters, no duplicates (after normalisation), and the
manifest never lists itself (compared case-insensitively).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath

CONTRACT = "manifest_sha256.v1"
ENTRY_RE = re.compile(r"^([0-9a-f]{64})  (\S(?:.*\S)?)$")
LOOSE_HEX_RE = re.compile(r"^[0-9A-Fa-f]{64}")


def normalise(relative: str) -> str:
    """Strip exactly one leading './'. Anything else (e.g. '././x', './../x') is left for path_problem."""
    return relative[2:] if relative.startswith("./") else relative


def path_problem(relative: str) -> str | None:
    """Return a problem code for a manifest path, or None when it is canonical."""
    if relative == "" or relative != relative.strip() or any(not ch.isprintable() for ch in relative):
        return "path-invalid"  # empty, edge whitespace (e.g. './ x'), control, separator (U+2028, U+0085) and other non-printing characters
    if "\\" in relative:
        return "path-backslash"
    if relative.startswith("/") or re.match(r"^[A-Za-z]:", relative):
        return "path-absolute"
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "path-traversal"
    return None


def parse(text: str, manifest_name: str | None = None) -> tuple[list[tuple[str, str]], list[tuple[int, str]]]:
    """Return (entries, problems). entries are (sha256, relative_path) in file order."""
    entries: list[tuple[str, str]] = []
    problems: list[tuple[int, str]] = []
    if text.startswith("\ufeff"):
        problems.append((1, "bom"))
        text = text[1:]
    seen: set[str] = set()
    for number, line in enumerate(text.split("\n"), 1):
        if "\r" in line:
            problems.append((number, "carriage-return"))
            continue
        if line == "" or line.startswith("#"):
            continue
        match = ENTRY_RE.match(line)
        if match is None:
            if LOOSE_HEX_RE.match(line) and line[:64] != line[:64].lower():
                problems.append((number, "uppercase-hex"))
            elif line != line.rstrip() or line != line.lstrip():
                problems.append((number, "whitespace"))
            else:
                problems.append((number, "not-canonical"))
            continue
        digest, relative = match.group(1), normalise(match.group(2))
        problem = path_problem(relative)
        if problem:
            problems.append((number, problem))
            continue
        if manifest_name is not None and PurePosixPath(relative).name.casefold() == PurePosixPath(manifest_name).name.casefold():
            problems.append((number, "self-listed"))
            continue
        if relative in seen:
            problems.append((number, "duplicate"))
            continue
        seen.add(relative)
        entries.append((digest, relative))
    return entries, problems


def parse_file(path: Path, manifest_name: str | None = None) -> tuple[list[tuple[str, str]], list[tuple[int, str]]]:
    """Read bytes (no newline translation) and parse. Use this, not read_text, so CRLF is seen."""
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return [], [(1, "not-utf8")]
    return parse(text, manifest_name if manifest_name is not None else path.name)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(65536)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def verify(entries: list[tuple[str, str]], base: Path) -> list[tuple[str, str]]:
    """Compare entries with files under base. Returns (relative_path, code) problems.

    Placeholder hashes (all zeros) report 'placeholder'. Symlinks and paths that
    resolve outside base are refused, not followed.
    """
    problems: list[tuple[str, str]] = []
    root = base.resolve()
    for digest, relative in entries:
        if digest == "0" * 64:
            problems.append((relative, "placeholder"))
            continue
        target = base / relative
        walk = base
        linked = False
        for part in PurePosixPath(relative).parts:
            walk = walk / part
            if walk.is_symlink():
                linked = True
                break
        if linked:
            problems.append((relative, "symlink"))
            continue
        try:
            target.resolve().relative_to(root)
        except ValueError:
            problems.append((relative, "outside-base"))
            continue
        if not target.is_file():
            problems.append((relative, "missing"))
            continue
        if file_sha256(target) != digest:
            problems.append((relative, "mismatch"))
    return problems


def render(entries: list[tuple[str, str]]) -> str:
    """Write entries back in canonical form."""
    return "".join(f"{digest}  {relative}\n" for digest, relative in entries)
