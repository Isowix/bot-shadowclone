#!/usr/bin/env python3
# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Run every review suite. unittest discover alone does not.

Do not set PYTHONSAFEPATH. That flag drops the checkout from sys.path and
`python -m shadowclone` then fails with `No module named shadowclone`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(label: str, args: list[str]) -> int:
    print(f"== {label}", flush=True)
    env = os.environ.copy()
    env["SHADOWCLONE_SRC"] = str(ROOT)
    completed = subprocess.run(args, cwd=ROOT, check=False, env=env)
    print(f"== {label} exit {completed.returncode}", flush=True)
    return completed.returncode


def main() -> int:
    commands = [
        (
            "milestone",
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_milestone1.py"],
        ),
        ("adversarial", [sys.executable, "tests/adversarial_review_tests.py"]),
        ("recheck", [sys.executable, "tests/recheck_new_tests.py"]),
        ("recheck2-edited", [sys.executable, "tests/recheck2_new_tests.py"]),
        ("recheck2-independent", [sys.executable, "tests/recheck2_independent_tests.py"]),
        ("recheck3", [sys.executable, "tests/recheck3_new_tests.py"]),
        ("fourth-pass", [sys.executable, "tests/fourth_pass_regressions.py"]),
        ("packet-integrity", [sys.executable, "tests/packet_integrity_regressions.py"]),
    ]
    failed = 0
    for label, args in commands:
        if _run(label, args) != 0:
            failed += 1
    print(f"review suites with a non-zero exit: {failed} of {len(commands)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
