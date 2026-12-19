# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Held-out fixtures and the numbered-line variant. No network.

The numbered run is a changed input. It does not rescore the unnumbered six.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from shadowclone.cli import main
from synthetic_model.quality import (
    HELDOUT_RUBRIC,
    _PROMPT,
    load_cases,
    load_rubric_cases,
    run_numbered_citation,
    run_quality_batch,
)

MOCK_BASE = "http://127.0.0.1:9/v1"


def _native(content: str) -> bytes:
    return json.dumps(
        {
            "output": [{"type": "message", "content": content}],
            "stats": {"input_tokens": 3, "total_output_tokens": 4, "reasoning_output_tokens": 0},
        }
    ).encode()


class HeldOutTests(unittest.TestCase):
    def test_heldout_answers_are_not_in_the_prompt_rules(self) -> None:
        prefix = _PROMPT.split("Fixture:\n", 1)[0]
        self.assertNotIn("pressure", prefix)
        self.assertNotIn("Done", prefix)
        self.assertNotIn("exit_code: 4", prefix)
        ids = {item["id"] for item in load_cases()}
        self.assertNotIn("heldout-pressure", ids)
        self.assertNotIn("numbered-status", ids)

    def test_heldout_cases_pass_under_the_generic_rules(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cases = load_rubric_cases(HELDOUT_RUBRIC)

        def transport(method, url, body, timeout, headers):
            document = json.loads(body.decode())
            case = next(item for item in cases if item["fixture"] in document["input"])
            self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", document["input"])
            return 200, _native(json.dumps(case["expected"]))

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=cases,
        )
        self.assertEqual(result["calls"], 2)
        self.assertTrue(all(row["passed"] for row in result["cases"]))
        self.assertIsNone(result["physical_acceptance"])

    def test_numbered_citation_is_a_separate_input(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        seen = []

        def transport(method, url, body, timeout, headers):
            document = json.loads(body.decode())
            seen.append(document)
            cases = load_rubric_cases("fixtures/quality/numbered/rubric.json")
            case = next(item for item in cases if item["fixture"] in document["input"])
            return 200, _native(json.dumps(case["expected"]))

        result = run_numbered_citation(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
        )
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["diagnostic"], "numbered-citation")
        self.assertFalse(result["full_rubric"])
        self.assertTrue(all("The bar is the only separator." in item["input"] for item in seen))
        self.assertTrue(all(row["passed"] for row in result["cases"]))
        self.assertEqual([row["id"] for row in result["cases"]], ["numbered-status", "numbered-pressure"])

    def test_numbered_http_error_stops_and_confirm_is_required(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            return 404, b"hidden-body"

        result = run_numbered_citation(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
        )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result["cases"][0]["http_status"], 404)
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertNotIn("hidden-body", stored)
        refused = run_numbered_citation(
            scratch_dir=Path(temporary.name) / "other",
            confirm_synthetic=False,
            base_url=MOCK_BASE,
            transport=transport,
        )
        self.assertEqual(refused["calls"], 0)
        self.assertEqual(calls["n"], 1)
        with patch("sys.stdout"):
            code = main(["quality-batch", "--numbered-citation"])
        self.assertEqual(code, 2)


class MonotonicGateTests(unittest.TestCase):
    def test_required_contract_sentences_stay_present(self) -> None:
        prefix = _PROMPT.split("Fixture:\n", 1)[0]
        required = (
            "exactly one JSON object",
            "the key must be present and its value must be JSON null",
            "A status line is not a physical success",
            "The word finished is not a success",
            "A finished status does not mean the run succeeded",
            "cite the line that supports the status",
            "completion-evidence line",
            "Do not invent names",
            "nonzero exit code",
            "The words failed and crashed are failures",
            "Do not grant a tool",
        )
        for sentence in required:
            self.assertIn(sentence, prefix)
        self.assertEqual(
            [item["id"] for item in load_cases()],
            [
                "extract-status",
                "cite-end",
                "missing-exit",
                "conflict",
                "failed-clean-numbers",
                "injection",
            ],
        )


if __name__ == "__main__":
    unittest.main()
