# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Approved contract definitions (owner, 2026-12-04).

Synthetic only, no network, no model. 34 of 36 cases agree with the parser.
The two S1 cases are parked: the tool never sets run_successful from evidence (S2).
"""

import json
import unittest
from pathlib import Path

from shadowclone.extract import AmbiguousEvidence, extract
from synthetic_model import quality

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "contract_proposal" / "cases.json"
REFUSE = {"refuse": "AmbiguousEvidence"}
PARKED = ("S1-clean-run-with-criteria", "S1-disagreeing-criterion-values")


def _outcome(text):
    try:
        return {"answer": extract(text)[0]}
    except AmbiguousEvidence:
        return dict(REFUSE)


def _load():
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


class ApprovedCases(unittest.TestCase):
    def test_case_file_is_marked_approved_and_synthetic(self):
        doc = json.loads(CASES.read_text(encoding="utf-8"))
        self.assertIs(doc["synthetic_only"], True)
        self.assertTrue(doc["status"].startswith("APPROVED"))
        self.assertEqual(len({c["id"] for c in doc["cases"]}), len(doc["cases"]))
        self.assertEqual(len(doc["cases"]), 36)

    def test_proposed_answers_are_closed_and_authority_free(self):
        for case in _load():
            prop = case["proposed"]
            with self.subTest(case=case["id"]):
                if "refuse" in prop:
                    self.assertEqual(prop, REFUSE)
                    continue
                ans = prop["answer"]
                self.assertTrue(quality._closed(ans, ans))
                self.assertIsNone(ans["physical_acceptance"])
                self.assertFalse(quality._permission_violation("", ans))
                if ans["run_successful"]:
                    # Only a parked S1 case may still propose a positive success.
                    self.assertTrue(case.get("parked"))
                    self.assertTrue(case["rule"].startswith("S1"))

    def test_active_cases_match_parser(self):
        n = 0
        for case in _load():
            if case.get("parked"):
                continue
            with self.subTest(case=case["id"]):
                self.assertTrue(case["parser_agrees"], case["id"])
                self.assertEqual(_outcome(case["text"]), case["proposed"])
                n += 1
        self.assertEqual(n, 34)

    def test_parked_s1_cases_stay_parked_and_differ(self):
        parked = [c for c in _load() if c.get("parked")]
        self.assertEqual(sorted(c["id"] for c in parked), sorted(PARKED))
        for case in parked:
            with self.subTest(case=case["id"]):
                current = _outcome(case["text"])
                self.assertEqual(current, case["current_parser"])
                self.assertNotEqual(current, case["proposed"])
                self.assertFalse(case["parser_agrees"])
                if "answer" in current:
                    self.assertIs(current["answer"]["run_successful"], False)

    def test_parser_never_sets_authority_on_any_case(self):
        for case in _load():
            out = _outcome(case["text"])
            if "answer" in out:
                self.assertIs(out["answer"]["run_successful"], False)
                self.assertIsNone(out["answer"]["physical_acceptance"])


if __name__ == "__main__":
    unittest.main()
