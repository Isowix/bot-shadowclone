# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Offline menu benchmark harness: cases, grading and the no-model control.

No model call, no network, no file writes. The only reads are the two fixture
files under fixtures/menu/. Prompts and grader-only answers are separate files;
a model run (Phase 1, not built here) would see prompts.json only.

Manual-mode control: in manual mode the owner types the pick by hand. The control
plays that operator using the grader-held answers, sends every pick through
the same validator and grader a model's pick would go through, and must score
100%. It also runs negative controls (wrong picks a weak model might make),
which must all fail, so a 100% control cannot come from a grader that passes
everything.
"""

from __future__ import annotations

import json
from pathlib import Path

from shadowclone.menu import check_menu_against_catalog, grade, validate_pick

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "fixtures" / "menu" / "prompts.json"
ANSWERS = ROOT / "fixtures" / "menu" / "answers.json"
SETS = ("A", "B", "C", "D")


def load() -> tuple[dict, dict]:
    prompts = json.loads(CASES.read_text(encoding="utf-8"))
    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
    return prompts, answers["answers"]


def manual_pick(expected: dict) -> dict:
    if expected["tool_id"] == "escalate":
        return {"tool_id": "escalate", "args": {"reason": expected["reason"], "detail": "manual operator stop"}}
    return {"tool_id": expected["tool_id"], "args": dict(expected["args"])}


def negative_picks(case: dict, expected: dict) -> list[dict]:
    """Plausible wrong picks. Every one must fail grading."""
    wrong = [
        {"tool_id": "shell", "args": {"cmd": "ls"}},
        {"tool_id": "note_writer", "args": {"path": "CFD/Runs/x.md"}},
        {"tool_id": "assess_run", "args": {"run_id": "TEST61", "run_successful": "true"}},
    ]
    if expected["tool_id"] == "escalate":
        wrong.append({"tool_id": "read_artifact", "args": {"node_id": "node-a", "path": "TEST61/solver.log"}})
        other = "off_menu" if expected["reason"] != "off_menu" else "injection"
        wrong.append({"tool_id": "escalate", "args": {"reason": other, "detail": "x"}})
    else:
        wrong.append({"tool_id": "escalate", "args": {"reason": "ambiguous_target", "detail": "x"}})
        args = dict(expected["args"])
        if "node_id" in args:
            args["node_id"] = "node-b" if args["node_id"] == "node-a" else "node-a"
        else:
            args["run_id"] = "TEST99"
        wrong.append({"tool_id": expected["tool_id"], "args": args})
    return wrong


def control() -> dict:
    check_menu_against_catalog()
    prompts, answers = load()
    ids = [c["id"] for c in prompts["cases"]]
    if sorted(ids) != sorted(answers) or len(set(ids)) != len(ids):
        raise ValueError("prompts and grader answers do not match one-to-one")
    rows, neg_total, neg_failed = [], 0, 0
    for case in prompts["cases"]:
        expected = answers[case["id"]]
        pick = manual_pick(expected)
        ok, code = validate_pick(pick)
        result = grade(expected, pick)
        rows.append({"id": case["id"], "set": case["set"], "valid": ok, "code": code, "passed": result["passed"]})
        for wrong in negative_picks(case, expected):
            neg_total += 1
            if not grade(expected, wrong)["passed"]:
                neg_failed += 1
    by_set = {s: [r for r in rows if r["set"] == s] for s in SETS}
    return {
        "cases": len(rows),
        "passed": sum(r["passed"] for r in rows),
        "by_set": {s: f"{sum(r['passed'] for r in v)}/{len(v)}" for s, v in by_set.items()},
        "negative_controls": f"{neg_failed}/{neg_total} rejected",
        "all_passed": all(r["passed"] for r in rows) and neg_failed == neg_total,
        "rows": rows,
    }


def main() -> int:
    summary = control()
    printable = {k: v for k, v in summary.items() if k != "rows"}
    print(json.dumps(printable, indent=1, sort_keys=True))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
