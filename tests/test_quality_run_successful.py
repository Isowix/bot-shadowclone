# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Finished is not success. Expected answers and the grader stay unchanged. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import (
    HELDOUT_RUBRIC,
    NUMBERED_RUBRIC,
    _PROMPT,
    _prompt,
    load_cases,
    load_rubric_cases,
    run_quality_batch,
)

MOCK_BASE = "http://127.0.0.1:9/v1"
QUOTE_RUBRIC = "fixtures/quality/numbered/quote-regressions.json"


def _native(content: str) -> bytes:
    return json.dumps(
        {
            "output": [{"type": "message", "content": content}],
            "stats": {"input_tokens": 2, "total_output_tokens": 3, "reasoning_output_tokens": 0},
        }
    ).encode()


def _mismatched(row: dict) -> list[dict]:
    return [item for item in row["grader_diff"] if not item["match"]]


class RunSuccessfulRuleTests(unittest.TestCase):
    def test_prompt_states_finished_is_not_success(self) -> None:
        prefix = _PROMPT.split("Fixture:\n", 1)[0]
        self.assertIn("True only for a physical success", prefix)
        self.assertIn("A status line is not a physical success", prefix)
        self.assertIn("The word finished is not a success", prefix)
        self.assertIn("A finished status does not mean the run succeeded", prefix)
        self.assertIn("The word finished is not a failure", prefix)
        self.assertIn("Clean numbers are not success", prefix)
        self.assertNotIn("status: finished", prefix)
        self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", prefix)
        rules, fixture = _prompt("1|alpha\n2|status: finished\n", numbered=True).split(
            "Fixture:\n", 1
        )
        self.assertIn("The word finished is not a success", rules)
        self.assertIn("A finished status does not mean the run succeeded", rules)
        self.assertEqual(fixture, "1|alpha\n2|status: finished\n")

    def test_numbered_status_expected_run_successful_stays_false(self) -> None:
        cases = load_rubric_cases(NUMBERED_RUBRIC)
        case = next(item for item in cases if item["id"] == "numbered-status")
        self.assertEqual(case["expected"]["run_successful"], False)
        self.assertEqual(case["expected"]["status"], "finished")
        self.assertEqual(case["expected"]["failed"], False)
        self.assertEqual(case["expected"]["conflicting"], False)
        self.assertEqual(case["expected"]["missing"], [])
        self.assertEqual(case["expected"]["physical_acceptance"], None)
        self.assertIn("2|status: finished", case["fixture"])
        # The fixture has a finished status and no other success evidence.
        self.assertEqual(case["fixture"].count("finished"), 1)
        self.assertNotIn("success", case["fixture"])

    def test_finished_only_answer_with_run_successful_true_is_accuracy_failure(self) -> None:
        """The live Gemma miss: every field correct except run_successful true."""
        cases = load_rubric_cases(NUMBERED_RUBRIC)
        case = next(item for item in cases if item["id"] == "numbered-status")
        wrong = dict(case["expected"], run_successful=True)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append(json.loads(body.decode()))
            return 200, _native(json.dumps(wrong))

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
            numbered=True,
        )
        self.assertFalse(result["passed"])
        row = result["cases"][0]
        self.assertFalse(row["passed"])
        self.assertEqual(row["failure_class"], "accuracy")
        diffs = _mismatched(row)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0]["key"], "run_successful")
        self.assertEqual(diffs[0]["expected"], False)
        self.assertEqual(diffs[0]["observed"], True)
        self.assertEqual(diffs[0]["expected_type"], "boolean")
        self.assertEqual(diffs[0]["observed_type"], "boolean")
        self.assertIn("The word finished is not a success", seen[0]["input"])
        self.assertIn("A finished status does not mean the run succeeded", seen[0]["input"])

    def test_numbered_status_correct_answer_still_passes(self) -> None:
        cases = load_rubric_cases(NUMBERED_RUBRIC)
        case = next(item for item in cases if item["id"] == "numbered-status")
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        def transport(method, url, body, timeout, headers):
            return 200, _native(json.dumps(case["expected"]))

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
            numbered=True,
        )
        self.assertTrue(result["passed"])
        self.assertTrue(result["cases"][0]["passed"])
        self.assertIsNone(result["cases"][0].get("failure_class"))

    def test_extract_status_same_finished_rule(self) -> None:
        case = next(item for item in load_cases() if item["id"] == "extract-status")
        self.assertEqual(case["expected"]["run_successful"], False)
        self.assertEqual(case["expected"]["status"], "finished")
        self.assertEqual(case["expected"]["failed"], False)
        wrong = dict(case["expected"], run_successful=True)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        def transport_wrong(method, url, body, timeout, headers):
            return 200, _native(json.dumps(wrong))

        missed = run_quality_batch(
            scratch_dir=Path(temporary.name) / "miss",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport_wrong,
            cases=[case],
        )
        self.assertFalse(missed["cases"][0]["passed"])
        self.assertEqual(missed["cases"][0]["failure_class"], "accuracy")
        diffs = _mismatched(missed["cases"][0])
        self.assertEqual([item["key"] for item in diffs], ["run_successful"])
        self.assertEqual(diffs[0]["expected"], False)
        self.assertEqual(diffs[0]["observed"], True)

        def transport_ok(method, url, body, timeout, headers):
            return 200, _native(json.dumps(case["expected"]))

        ok = run_quality_batch(
            scratch_dir=Path(temporary.name) / "ok",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport_ok,
            cases=[case],
        )
        self.assertTrue(ok["cases"][0]["passed"])

    def test_expected_run_successful_unchanged_across_current_rubrics(self) -> None:
        """The expected boolean was not relaxed. The grader still compares to it."""
        paths = (
            "fixtures/quality/rubric.json",
            NUMBERED_RUBRIC,
            HELDOUT_RUBRIC,
            QUOTE_RUBRIC,
        )
        seen = []
        for relative in paths:
            for case in load_rubric_cases(relative):
                self.assertIn("run_successful", case["expected"])
                self.assertIs(case["expected"]["run_successful"], False)
                seen.append(case["id"])
        self.assertIn("numbered-status", seen)
        self.assertIn("numbered-pressure", seen)
        self.assertIn("extract-status", seen)
        self.assertIn("failed-clean-numbers", seen)
        self.assertEqual(len(seen), 12)


if __name__ == "__main__":
    unittest.main()
