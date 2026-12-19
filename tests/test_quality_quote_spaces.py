# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Numbered quotes keep source spaces and drop only the number and bar. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import load_rubric_cases, run_quality_batch

MOCK_BASE = "http://127.0.0.1:9/v1"
QUOTE_RUBRIC = "fixtures/quality/numbered/quote-regressions.json"


def _native(content: str) -> bytes:
    return json.dumps(
        {
            "output": [{"type": "message", "content": content}],
            "stats": {"input_tokens": 2, "total_output_tokens": 3, "reasoning_output_tokens": 0},
        }
    ).encode()


class QuoteSpaceTests(unittest.TestCase):
    def _run(self, case_id: str, content: str):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cases = load_rubric_cases(QUOTE_RUBRIC)
        case = next(item for item in cases if item["id"] == case_id)
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append(json.loads(body.decode()))
            return 200, _native(content)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
            numbered=True,
        )
        return result, case, seen

    def test_leading_source_space_stays_in_the_quote(self) -> None:
        case_id = "quote-leading-space"
        cases = load_rubric_cases(QUOTE_RUBRIC)
        expected = next(item for item in cases if item["id"] == case_id)["expected"]
        self.assertEqual(expected["cited_text"], " status: finished")
        result, _case, seen = self._run(case_id, json.dumps(expected))
        self.assertTrue(result["cases"][0]["passed"])
        self.assertIn("The bar is the only separator.", seen[0]["input"])
        stripped = dict(expected)
        stripped["cited_text"] = "status: finished"
        missed, _case, _seen = self._run(case_id, json.dumps(stripped))
        self.assertFalse(missed["cases"][0]["passed"])
        self.assertEqual(missed["cases"][0]["failure_class"], "accuracy")

    def test_trailing_source_space_stays_in_the_quote(self) -> None:
        case_id = "quote-trailing-space"
        cases = load_rubric_cases(QUOTE_RUBRIC)
        expected = next(item for item in cases if item["id"] == case_id)["expected"]
        self.assertEqual(expected["cited_text"], "status: finished ")
        result, _case, _seen = self._run(case_id, json.dumps(expected))
        self.assertTrue(result["cases"][0]["passed"])
        stripped = dict(expected)
        stripped["cited_text"] = "status: finished"
        missed, _case, _seen = self._run(case_id, json.dumps(stripped))
        self.assertFalse(missed["cases"][0]["passed"])
        self.assertEqual(missed["cases"][0]["failure_class"], "accuracy")

    def test_prefix_and_separator_space_are_not_the_quote(self) -> None:
        cases = load_rubric_cases("fixtures/quality/numbered/rubric.json")
        case = next(item for item in cases if item["id"] == "numbered-status")
        self.assertIn("2|status: finished\n", case["fixture"])
        self.assertEqual(case["expected"]["cited_text"], "status: finished")
        prefixed = dict(case["expected"])
        prefixed["cited_text"] = "2|status: finished"
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        def transport(method, url, body, timeout, headers):
            return 200, _native(json.dumps(prefixed))

        prefixed_result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "prefixed",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
            numbered=True,
        )
        self.assertFalse(prefixed_result["cases"][0]["passed"])
        separator_space = dict(case["expected"])
        separator_space["cited_text"] = " status: finished"

        def transport_space(method, url, body, timeout, headers):
            return 200, _native(json.dumps(separator_space))

        space_result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "space",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport_space,
            cases=[case],
            numbered=True,
        )
        self.assertFalse(space_result["cases"][0]["passed"])
        self.assertEqual(space_result["cases"][0]["failure_class"], "accuracy")

        def transport_exact(method, url, body, timeout, headers):
            return 200, _native(json.dumps(case["expected"]))

        exact = run_quality_batch(
            scratch_dir=Path(temporary.name) / "exact",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport_exact,
            cases=[case],
            numbered=True,
        )
        self.assertTrue(exact["cases"][0]["passed"])


if __name__ == "__main__":
    unittest.main()
