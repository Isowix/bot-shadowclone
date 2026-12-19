#!/usr/bin/env python3
# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Compare the legacy review suites against the pinned list.

Runs tests/run_review_suites.py, collects per-suite test counts, exit codes and
FAIL/ERROR test names, and diffs them with tests/known_failures/pinned.txt.
Exit 0 only when the results match exactly. A newly passing pinned failure is
also reported, because it changes what the old suites claim.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINNED = Path(__file__).with_name("pinned.txt")


def observed() -> set[tuple[str, str, str]]:
    out = subprocess.run(
        [sys.executable, "tests/run_review_suites.py"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False,
    )
    text = out.stdout
    rows: set[tuple[str, str, str]] = set()
    suite = None
    for line in text.splitlines():
        m = re.match(r"^== (\S+) exit (-?\d+)$", line)
        if m:
            rows.add((m.group(1), "exit", m.group(2)))
            continue
        m = re.match(r"^== (\S+)$", line)
        if m:
            suite = m.group(1)
            continue
        if suite is None:
            continue
        m = re.match(r"^Ran (\d+) tests?", line)
        if m:
            rows.add((suite, "ran", m.group(1)))
            continue
        m = re.match(r"^(FAIL|ERROR): (\S+)", line)
        if m:
            rows.add((suite, m.group(1), m.group(2)))
    return rows


def pinned() -> set[tuple[str, str, str]]:
    rows = set()
    for line in PINNED.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        suite, kind, value = line.split("\t")
        rows.add((suite, kind, value))
    return rows


def main() -> int:
    want, got = pinned(), observed()
    missing, extra = sorted(want - got), sorted(got - want)
    for row in missing:
        print("PINNED BUT NOT SEEN:", "\t".join(row))
    for row in extra:
        print("SEEN BUT NOT PINNED:", "\t".join(row))
    if missing or extra:
        print("known-failures check: CHANGED")
        return 1
    listed = sum(1 for row in want if row[1] in ("FAIL", "ERROR"))
    print(f"known-failures check: unchanged ({len(want)} pinned rows)")
    print(f"Phase 0 gate: {listed} pinned legacy failures count as listed exceptions "
          "(owner, 2026-11-30); any other failure or change fails the gate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
