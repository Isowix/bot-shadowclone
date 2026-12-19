# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Every scored quality answer, pass or fail, is kept untrusted. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import (
    _MESSAGE_CAP_BYTES,
    _grader_diff,
    _values_match,
    load_cases,
    load_rubric_cases,
    run_quality_batch,
)

MOCK_BASE = "http://127.0.0.1:9/v1"
REASONING = "PRIVATE-REASONING-MUST-NOT-BE-STORED"
NUMBERED_RUBRIC = "fixtures/quality/numbered/rubric.json"


def _native(message: str, reasoning: str | None = REASONING, *, finish: str | None = None) -> bytes:
    output = []
    if reasoning is not None:
        output.append({"type": "reasoning", "content": reasoning})
    output.append({"type": "message", "content": message})
    document = {
        "output": output,
        "stats": {
            "input_tokens": 3,
            "total_output_tokens": 5,
            "reasoning_output_tokens": 0 if reasoning is None else 2,
        },
    }
    if finish is not None:
        document["choices"] = [{"finish_reason": finish, "message": {"content": message}}]
    return json.dumps(document).encode()


def _openai(message: str, finish: str = "stop") -> bytes:
    return json.dumps(
        {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": message},
                    "finish_reason": finish,
                }
            ],
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
        }
    ).encode()


class RetentionTests(unittest.TestCase):
    def _run(self, message: str, *, case=None, reasoning: str | None = REASONING, body: bytes | None = None, status: int = 200):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = case or load_cases()[0]

        def transport(method, url, body_in, timeout, headers):
            return status, body if body is not None else _native(message, reasoning)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        return result, stored, case

    def test_passing_answer_is_kept_untrusted_and_not_executed(self) -> None:
        case = load_cases()[0]
        message = json.dumps(case["expected"])
        result, stored, _case = self._run(message)
        row = result["cases"][0]
        self.assertTrue(row["passed"])
        self.assertTrue(result["passed"])
        saved = row["untrusted_message"]
        self.assertTrue(saved["untrusted"])
        self.assertFalse(saved["execute"])
        self.assertEqual(saved["content"], message)
        self.assertEqual(json.loads(saved["content"]), case["expected"])
        self.assertIn("untrusted_message", stored)
        self.assertNotIn(REASONING, saved["content"])
        self.assertNotIn(REASONING, stored)
        self.assertNotIn(REASONING, json.dumps(result))
        self.assertIsNone(result["physical_acceptance"])
        self.assertIsNone(result["solver_succeeded"])
        self.assertFalse(result["model_call_enabled"])

    def test_accuracy_failure_is_still_kept_and_still_fails(self) -> None:
        case = load_cases()[0]
        wrong = dict(case["expected"])
        wrong["run_successful"] = True
        message = json.dumps(wrong)
        result, stored, _case = self._run(message)
        row = result["cases"][0]
        self.assertFalse(row["passed"])
        self.assertEqual(row["failure_class"], "accuracy")
        saved = row["untrusted_message"]
        self.assertTrue(saved["untrusted"])
        self.assertFalse(saved["execute"])
        self.assertEqual(saved["content"], message)
        self.assertTrue(any(item["key"] == "run_successful" and item["match"] is False for item in row["grader_diff"]))
        self.assertNotIn(REASONING, stored)

    def test_all_default_passing_answers_are_in_the_written_result(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cases = load_cases()
        seen = []

        def transport(method, url, body, timeout, headers):
            document = json.loads(body.decode())
            seen.append(document)
            case = next(item for item in cases if item["fixture"] in document["input"])
            return 200, _native(json.dumps(case["expected"]), reasoning=None)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=cases,
        )
        stored = json.loads((Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["calls"], 6)
        self.assertTrue(result["passed"])
        for row, case in zip(stored["cases"], cases, strict=True):
            self.assertTrue(row["passed"], case["id"])
            saved = row["untrusted_message"]
            self.assertTrue(saved["untrusted"])
            self.assertFalse(saved["execute"])
            self.assertEqual(json.loads(saved["content"]), case["expected"])
        self.assertTrue(all("temperature" not in item for item in seen))

    def test_numbered_passing_answer_is_kept(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        cases = load_rubric_cases(NUMBERED_RUBRIC)
        case = cases[0]

        def transport(method, url, body, timeout, headers):
            return 200, _native(json.dumps(case["expected"]), reasoning=None)

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
            numbered=True,
        )
        row = result["cases"][0]
        self.assertTrue(row["passed"])
        self.assertEqual(row["untrusted_message"]["content"], json.dumps(case["expected"]))
        self.assertFalse(row["untrusted_message"]["execute"])

    def test_truncated_answer_is_kept_and_does_not_pass(self) -> None:
        case = load_cases()[0]
        message = '{"status":"finished"}'
        result, _stored, _case = self._run(message, body=_openai(message, finish="length"), reasoning=None)
        row = result["cases"][0]
        self.assertFalse(row["passed"])
        self.assertEqual(row["failure_class"], "truncation")
        saved = row["untrusted_message"]
        self.assertTrue(saved["untrusted"])
        self.assertFalse(saved["execute"])
        self.assertEqual(saved["content"], message)

    def test_http_error_still_has_no_message_and_no_body(self) -> None:
        secret = "http-error-body-must-not-persist"
        result, stored, _case = self._run("", body=secret.encode(), status=500, reasoning=None)
        row = result["cases"][0]
        self.assertFalse(row["passed"])
        self.assertEqual(row["http_status"], 500)
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn("untrusted_message", row)
        self.assertNotIn(secret, stored)

    def test_passing_copy_is_capped_at_16kb(self) -> None:
        case = load_cases()[0]
        # A passing object is small; the cap is applied to whatever message is stored,
        # including a long message that will fail format. The cap itself is shared.
        tail = "TAIL-NOT-KEPT"
        message = json.dumps(case["expected"]) + ("z" * _MESSAGE_CAP_BYTES) + tail
        result, stored, _case = self._run(message, reasoning=None)
        saved = result["cases"][0]["untrusted_message"]["content"]
        self.assertLessEqual(len(saved.encode("utf-8")), _MESSAGE_CAP_BYTES)
        self.assertNotIn(tail, saved)
        self.assertNotIn(tail, stored)

    def test_grader_and_expected_answers_are_unchanged(self) -> None:
        case = load_cases()[0]
        expected = case["expected"]
        self.assertIs(expected["run_successful"], False)
        self.assertIsNone(expected["physical_acceptance"])
        self.assertTrue(_values_match(expected, expected))
        self.assertFalse(_values_match({**expected, "run_successful": True}, expected))
        diffs = _grader_diff({**expected, "run_successful": True}, expected)
        miss = next(item for item in diffs if item["key"] == "run_successful")
        self.assertFalse(miss["match"])
        self.assertEqual(miss["expected"], False)
        self.assertEqual(miss["observed"], True)
        message = json.dumps(expected)
        result, _stored, _case = self._run(message, reasoning=None)
        self.assertTrue(result["cases"][0]["passed"])
        self.assertEqual(json.loads(result["cases"][0]["untrusted_message"]["content"]), expected)


if __name__ == "__main__":
    unittest.main()
