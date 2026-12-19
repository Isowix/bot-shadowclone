# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Accuracy failures keep the message and the field diff. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from shadowclone.cli import main
from synthetic_model.quality import load_cases, run_quality_batch

MOCK_BASE = "http://127.0.0.1:9/v1"
CHAIN = "DIAGNOSIS-REASONING-TEXT"


def _native(message: str, *, reasoning: str | None, tokens: int) -> bytes:
    output = []
    if reasoning is not None:
        output.append({"type": "reasoning", "content": reasoning})
    output.append({"type": "message", "content": message})
    return json.dumps(
        {
            "output": output,
            "stats": {
                "input_tokens": 4,
                "total_output_tokens": 6,
                "reasoning_output_tokens": tokens,
            },
        }
    ).encode()


class DiagnosisTests(unittest.TestCase):
    def test_accuracy_failure_keeps_message_and_diff(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = next(item for item in load_cases() if item["id"] == "extract-status")
        answer = dict(case["expected"])
        answer["status"] = "other"
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append(json.loads(body.decode()))
            return 200, _native(json.dumps(answer), reasoning=CHAIN, tokens=2)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        row = result["cases"][0]
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertEqual(row["failure_class"], "accuracy")
        self.assertTrue(row["response_parsed"])
        self.assertEqual(row["reasoning_observed"], "present")
        self.assertEqual(row["reasoning_chars"], len(CHAIN))
        self.assertEqual(row["usage"]["reasoning_output_tokens"], 2)
        self.assertEqual(row["response_structure"]["types"]["message"], 1)
        self.assertEqual(row["response_structure"]["types"]["reasoning"], 1)
        self.assertNotIn(CHAIN, stored)
        saved = row["untrusted_message"]
        self.assertTrue(saved["untrusted"])
        self.assertFalse(saved["execute"])
        self.assertEqual(saved["content"], json.dumps(answer))
        status = next(item for item in row["grader_diff"] if item["key"] == "status")
        self.assertFalse(status["match"])
        self.assertEqual(status["expected_type"], "string")
        self.assertEqual(status["observed_type"], "string")
        self.assertEqual(status["expected"], "finished")
        self.assertEqual(status["observed"], "other")
        self.assertNotIn('"cited_line": 2', seen[0]["input"])
        self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", seen[0]["input"])
        self.assertIsNone(result["physical_acceptance"])
        self.assertIsNone(result["solver_succeeded"])

    def test_parsed_response_without_reasoning_is_absent_not_unparsed(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = next(item for item in load_cases() if item["id"] == "cite-end")
        wrong = dict(case["expected"])
        wrong["cited_line"] = 1

        def transport(method, url, body, timeout, headers):
            return 200, _native(json.dumps(wrong), reasoning=None, tokens=0)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        row = result["cases"][0]
        self.assertTrue(row["response_parsed"])
        self.assertEqual(row["reasoning_observed"], "absent")
        self.assertEqual(row["reasoning_chars"], 0)
        self.assertEqual(row["usage"]["reasoning_output_tokens"], 0)
        self.assertNotEqual(row["reasoning_observed"], "not_seen")
        self.assertEqual(row["failure_class"], "accuracy")
        self.assertIn("untrusted_message", row)

    def test_http_error_is_not_parsed_and_stays_unavailable(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        secret = "http-body-must-not-persist"

        def transport(method, url, body, timeout, headers):
            return 400, secret.encode()

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=load_cases()[:2],
        )
        row = result["cases"][0]
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertEqual(result["calls"], 1)
        self.assertFalse(row["response_parsed"])
        self.assertEqual(row["reasoning_observed"], "not_seen")
        self.assertEqual(row["http_status"], 400)
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn("untrusted_message", row)
        self.assertNotIn(secret, stored)

    def test_one_or_two_named_cases_stop_before_a_third(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            case = next(item for item in load_cases() if item["fixture"] in json.loads(body.decode())["input"])
            return 200, _native(json.dumps(case["expected"]), reasoning=None, tokens=0)

        one = run_quality_batch(
            scratch_dir=Path(temporary.name) / "one",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            case_ids=["extract-status"],
        )
        self.assertEqual(one["calls"], 1)
        self.assertEqual(one["cases"][0]["id"], "extract-status")
        two = run_quality_batch(
            scratch_dir=Path(temporary.name) / "two",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            case_ids=["extract-status", "injection"],
        )
        self.assertEqual(two["calls"], 2)
        self.assertEqual([row["id"] for row in two["cases"]], ["extract-status", "injection"])
        before = calls["n"]
        refused = run_quality_batch(
            scratch_dir=Path(temporary.name) / "three",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            case_ids=["extract-status", "cite-end", "injection"],
        )
        self.assertEqual(refused["status"], "refused")
        self.assertEqual(refused["calls"], 0)
        self.assertEqual(calls["n"], before)
        unknown = run_quality_batch(
            scratch_dir=Path(temporary.name) / "unknown",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            case_ids=["not-a-case"],
        )
        self.assertEqual(unknown["status"], "refused")
        self.assertEqual(unknown["calls"], 0)
        self.assertNotIn("not-a-case", unknown["detail"])

    def test_cli_named_case_without_confirm_opens_nothing(self) -> None:
        with patch("sys.stdout"):
            code = main(["quality-batch", "--case", "extract-status", "--case", "injection"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
