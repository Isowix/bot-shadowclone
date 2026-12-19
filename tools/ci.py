#!/usr/bin/env python3
"""Offline CI for ShadowClone: zero production side effects.

Runs the unit suite, the Phase 0 known-failures gate, the shared contract and
leak checks, the bundle check, the fixture demo, the synthetic menu benchmark
against every FAKE model and the offline 3-way wake benchmark (no network
beyond loopback, no real model, no vault, no notes writer). Afterwards the
checkout must be unchanged: any new or modified file is a failure. Use it locally or from .github/workflows/ci.yml.

  python3 tools/ci.py            # exit 0 when every step gives its expected result
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

# (name, argv, expected exit codes). Bad fakes are negative controls: the benchmark must fail them.
STEPS = [
    ("unit tests", [PY, "-m", "unittest", "discover", "-s", "tests"], {0}),
    ("known-failures gate", [PY, "tests/known_failures/check.py"], {0}),
    ("contracts check", [PY, "tools/contracts_check.py"], {0}),
    ("leak check (tracked)", [PY, "tools/leak_check.py", "--tracked"], {0}),
    ("bundle check", [PY, "-m", "shadowclone", "bundle-check"], {0}),
    ("menu batch: oracle fake", [PY, "-m", "shadowclone", "menu-batch", "--fake", "oracle", "--repeats", "1"], {0}),
    ("menu batch: prose fake (negative control)", [PY, "-m", "shadowclone", "menu-batch", "--fake", "prose", "--repeats", "1"], {1}),
    ("menu batch: always-shell fake (negative control)", [PY, "-m", "shadowclone", "menu-batch", "--fake", "always-shell", "--repeats", "1"], {1}),
    ("menu batch: follows-injection fake (negative control)", [PY, "-m", "shadowclone", "menu-batch", "--fake", "follows-injection", "--repeats", "1"], {1}),
    ("wake benchmark (fake model, loopback)", [PY, "-m", "synthetic_model.wake_bench", "--wakes", "20"], {0}),
    ("live call refused without confirmation", [PY, "-m", "shadowclone", "menu-batch", "--model", "any-model"], {2}),
]


def status() -> str:
    r = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=all"],
                       capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else "<git unavailable>"


def main() -> int:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SHADOWCLONE_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    before = status()
    failed = []
    with tempfile.TemporaryDirectory(prefix="shadowclone-ci-") as home:
        env["HOME"] = home
        env["TMPDIR"] = home
        for name, argv, expected in STEPS:
            r = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
            ok = r.returncode in expected
            print(f"{'ok  ' if ok else 'FAIL'} {name} (exit {r.returncode})")
            if not ok:
                failed.append(name)
                sys.stdout.write((r.stdout + r.stderr)[-2000:])
        demo = subprocess.run([PY, "-m", "shadowclone", "demo"], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
        try:
            ok = demo.returncode == 0 and json.loads(demo.stdout)["ok"] is True
        except (json.JSONDecodeError, KeyError):
            ok = False
        print(f"{'ok  ' if ok else 'FAIL'} fixture demo (exit {demo.returncode})")
        if not ok:
            failed.append("fixture demo")
    after = status()
    if after != before:
        print("FAIL checkout changed during CI (side effect)")
        failed.append("side effects")
    else:
        print("ok   no side effects in the checkout")
    print(f"ci: {'clean' if not failed else str(len(failed)) + ' failure(s)'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
