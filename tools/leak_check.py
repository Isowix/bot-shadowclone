#!/usr/bin/env python3
# Licensed under the Apache License, Version 2.0. See LICENSE.
"""Leak guard: refuse private installation details in tracked content.

Shared by agent-reinstantiation and ShadowClone (byte-identical, pinned by
contracts/SHARED.sha256). Two pattern sets, both loaded at run time:
- Generic patterns: "leak_patterns" in the committed contracts/redaction.v1.json
  (private IPv4 ranges, e-mail addresses, home-directory and Windows user
  paths, tailnet names, GPU/CPU model strings, RAM sizes).
- Private terms (never committed): the "terms" list in the git-ignored
  private/redaction-terms.json (names, hostnames, accounts). Without that
  file only the generic set runs, and the output says so.
If contracts/redaction.v1.json is missing or unreadable the check fails
closed (exit 2).

Modes:
  --tracked        scan every tracked file (and members of tracked .tar files)
  --staged         scan the staged versions (pre-commit hook)
  --rev REV        scan the tree of one commit
  --range A..B     scan every commit in a range (tree + commit message + author)
  --message FILE   scan a commit message file plus the author and committer
                   identity this commit will get (commit-msg hook)
Exit 0 when clean, 1 when anything matches, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import contracts_check  # noqa: E402  (shared loader, same folder)
sys.path.pop(0)

SHOW = False
ALLOW: list[re.Pattern] = []


def redaction_doc() -> dict:
    return contracts_check.load_contract("redaction.v1.json", ROOT)


def private_terms() -> list[str] | None:
    return contracts_check.private_terms(ROOT)


def allow_lines() -> list[re.Pattern]:
    return [re.compile(p) for p in redaction_doc()["leak_allow_lines"]]


def compile_patterns(terms: list[str] | None) -> re.Pattern:
    parts = list(redaction_doc()["leak_patterns"])
    for t in terms or []:
        parts.append(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])")
    return re.compile("|".join(f"(?:{p})" for p in parts), re.IGNORECASE)


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def scan_text(label: str, data: bytes, pat: re.Pattern, hits: list[str]) -> None:
    if b"\0" in data[:8192]:
        return
    text = data.decode("utf-8", errors="replace")
    for n, line in enumerate(text.splitlines(), 1):
        if pat.search(line) and not any(a.search(line) for a in ALLOW):
            shown = f" [{pat.search(line).group(0)}]" if SHOW else " [match hidden]"
            hits.append(f"{label}:{n}:{shown}")  # private values are hidden unless --show


def is_private_path(path: str) -> bool:
    """Private files are refused by path, whatever they contain (shared rule: redaction.v1 private_paths)."""
    return contracts_check.is_private_path(path, ROOT)


def scan_blob(path: str, data: bytes, pat: re.Pattern, hits: list[str]) -> None:
    if is_private_path(path):
        hits.append(f"{path}: private file path (never tracked)")
        return
    if path.endswith(".tar"):
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tf:
                for m in tf.getmembers():
                    if is_private_path(m.name):
                        hits.append(f"{path}!{m.name}: private file path (never bundled)")
                    f = tf.extractfile(m)
                    if f is not None:
                        scan_text(f"{path}!{m.name}", f.read(), pat, hits)
                    scan_text(f"{path}!{m.name}(header)", f"{m.name} {m.uname} {m.gname}".encode(), pat, hits)
        except tarfile.TarError:
            hits.append(f"{path}: unreadable tar")
        return
    scan_text(path, data, pat, hits)
    scan_text(f"{path}(name)", path.encode(), pat, hits)


def scan_rev(rev: str, pat: re.Pattern, hits: list[str]) -> None:
    for line in _git("ls-tree", "-r", "-z", rev).split(b"\0"):
        if not line:
            continue
        meta, path = line.split(b"\t", 1)
        _mode, kind, sha = meta.split()
        if kind != b"blob":
            continue
        scan_blob(path.decode(), _git("cat-file", "blob", sha.decode()), pat, hits)


def identities() -> str:
    """Author and committer this commit will carry: hook env first, then git var."""
    import os
    parts = []
    for who in ("AUTHOR", "COMMITTER"):
        name, email = os.environ.get(f"GIT_{who}_NAME"), os.environ.get(f"GIT_{who}_EMAIL")
        if name is not None or email is not None:
            parts.append(f"{name or ''} <{email or ''}>")
        else:
            try:
                parts.append(_git("var", f"GIT_{who}_IDENT").decode("utf-8", "replace").rsplit(">", 1)[0] + ">")
            except subprocess.CalledProcessError:
                parts.append("")
    return "\n".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--tracked", action="store_true")
    g.add_argument("--staged", action="store_true")
    g.add_argument("--rev")
    g.add_argument("--range")
    g.add_argument("--message")
    ap.add_argument("--require-private-terms", action="store_true")
    ap.add_argument("--show", action="store_true", help="print matched text (local debugging only)")
    args = ap.parse_args(argv)
    global SHOW, ALLOW
    SHOW = args.show
    try:
        ALLOW = allow_lines()
        terms = private_terms()
        pat = compile_patterns(terms)
    except (contracts_check.ContractFileError, KeyError, re.error) as exc:
        print(f"leak-check: shared redaction contract unusable ({exc}); refusing", file=sys.stderr)
        return 2
    if terms is None:
        print("leak-check: private terms not available (no private config); generic patterns only", file=sys.stderr)
        if args.require_private_terms:
            return 2
    hits: list[str] = []
    if args.tracked:
        for p in _git("ls-files", "-z").split(b"\0"):
            if p and (ROOT / p.decode()).is_file():
                scan_blob(p.decode(), (ROOT / p.decode()).read_bytes(), pat, hits)
    elif args.staged:
        for p in _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\0"):
            if p:
                scan_blob(p.decode(), _git("show", f":{p.decode()}"), pat, hits)
    elif args.message:
        # Comment lines are scanned too: --cleanup=verbatim (or whitespace) keeps them in the commit.
        msg = Path(args.message).read_bytes()
        scan_text("commit message", msg, pat, hits)
        scan_text("author/committer", identities().encode("utf-8"), pat, hits)
    elif args.rev:
        scan_rev(args.rev, pat, hits)
    else:
        for rev in _git("rev-list", "--reverse", args.range).decode().split():
            before = len(hits)
            scan_rev(rev, pat, hits)
            meta = _git("log", "-1", "--format=%an <%ae>%n%cn <%ce>%n%B", rev)
            scan_text(f"{rev[:7]}(commit message/author)", meta, pat, hits)
            print(f"{rev[:7]} {'clean' if len(hits) == before else str(len(hits) - before) + ' hit(s)'}")
    for h in hits[:200]:
        print(h)
    print(f"leak-check: {'clean' if not hits else str(len(hits)) + ' hit(s)'}"
          f" ({'generic + private terms' if terms else 'generic only'})")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
