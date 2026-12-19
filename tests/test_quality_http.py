# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Native request contract and HTTP error classes. No network.

The class comes from the status number. The body is a short diagnostic only.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import MAX_CALLS, MAX_OUTPUT_TOKENS, load_cases, run_quality_batch

MOCK_BASE = "http://127.0.0.1:9/v1"
DOCUMENTED_FIELDS = {
    "model",
    "input",
    "system_prompt",
    "stream",
    "max_output_tokens",
    "reasoning",
    "store",
}


def _right(case: dict) -> bytes:
    message = json.dumps(case["expected"])
    return json.dumps(
        {"output": [{"type": "message", "content": message}], "stats": {"reasoning_output_tokens": 0}}
    ).encode()


class NativeBodyTests(unittest.TestCase):
    def test_body_is_the_documented_field_set(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = load_cases()[0]
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append(json.loads(body.decode()))
            return 200, _right(case)

        run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        document = seen[0]
        self.assertEqual(set(document), DOCUMENTED_FIELDS)
        self.assertIsInstance(document["model"], str)
        self.assertEqual(document["model"], "mock-model")
        self.assertIsInstance(document["input"], str)
        self.assertIn(case["fixture"], document["input"])
        self.assertIsInstance(document["system_prompt"], str)
        self.assertIs(document["stream"], False)
        self.assertIs(document["store"], False)
        self.assertEqual(document["reasoning"], "on")
        self.assertIsInstance(document["max_output_tokens"], int)
        self.assertEqual(document["max_output_tokens"], 1024)
        self.assertEqual(document["max_output_tokens"], MAX_OUTPUT_TOKENS)
        for absent in ("messages", "max_tokens", "tools", "integrations", "reasoning_effort", "temperature"):
            self.assertNotIn(absent, document)
        self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", json.dumps(document))


class HttpErrorTests(unittest.TestCase):
    def _run(self, responses: list[tuple[int, bytes]], n_cases: int = 3):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            index = calls["n"]
            calls["n"] += 1
            status, payload = responses[min(index, len(responses) - 1)]
            return status, payload

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=load_cases()[:n_cases],
        )
        return result, calls["n"], temporary

    def test_bad_request_stops_the_batch(self) -> None:
        result, calls, _temporary = self._run([(400, b'{"error":"rejected"}')])
        row = result["cases"][0]
        self.assertEqual(calls, 1)
        self.assertEqual(result["calls"], 1)
        self.assertEqual(len(result["cases"]), 1)
        self.assertEqual(row["failure_class"], "bad_request")
        self.assertEqual(row["http_status"], 400)
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn("rejected", json.dumps(result))
        self.assertEqual(row["reasoning_observed"], "not_seen")
        self.assertNotEqual(row["reasoning_observed"], "absent")
        self.assertFalse(result["passed"])
        self.assertEqual(result["reasoning_observed"], "not_seen")
        self.assertNotIn("reasoning_fulfilled", result)
        self.assertTrue(result["stopped_on_http_error"])

    def test_unsupported_route_is_status_404_and_405(self) -> None:
        for status in (404, 405):
            result, calls, _temporary = self._run([(status, b"missing route")])
            self.assertEqual(calls, 1)
            self.assertEqual(result["cases"][0]["failure_class"], "unsupported_route")
            self.assertEqual(result["cases"][0]["http_status"], status)

    def test_model_problem_is_5xx(self) -> None:
        for status in (500, 503):
            result, calls, _temporary = self._run([(status, b"model failed")])
            self.assertEqual(calls, 1)
            self.assertEqual(result["cases"][0]["failure_class"], "model_problem")
            self.assertEqual(result["cases"][0]["http_status"], status)

    def test_other_status_stays_http_error(self) -> None:
        result, calls, _temporary = self._run([(422, b"unprocessable")])
        self.assertEqual(calls, 1)
        self.assertEqual(result["cases"][0]["failure_class"], "http_error")
        self.assertEqual(result["cases"][0]["http_status"], 422)
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        self.assertNotIn("unprocessable", json.dumps(result))

    def test_missing_body_stays_unknown_and_class_stays_on_status(self) -> None:
        result, _calls, _temporary = self._run([(400, b"")])
        row = result["cases"][0]
        self.assertEqual(row["failure_class"], "bad_request")
        self.assertEqual(row["http_status"], 400)
        self.assertEqual(row["http_diagnostic"], "unavailable")

    def test_body_text_does_not_choose_the_class(self) -> None:
        result, calls, _temporary = self._run([(404, b"bad_request retry with another protocol")])
        self.assertEqual(calls, 1)
        self.assertEqual(result["cases"][0]["failure_class"], "unsupported_route")
        self.assertEqual(result["calls"], 1)

    def test_diagnostic_redacts_secrets_and_clips(self) -> None:
        secret = "bearer sk-supersecretvalue"
        blob = (secret + " " + ("x" * 400)).encode()
        result, _calls, temporary = self._run([(400, blob)])
        diagnostic = result["cases"][0]["http_diagnostic"]
        self.assertNotIn("sk-supersecretvalue", diagnostic)
        self.assertNotIn("supersecretvalue", diagnostic)
        self.assertLessEqual(len(diagnostic), 160)
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertNotIn("sk-supersecretvalue", stored)
        self.assertLess(len(stored), 8000)

    def test_success_then_http_error_does_not_send_the_rest(self) -> None:
        case = load_cases()[0]
        result, calls, _temporary = self._run([(200, _right(case)), (400, b"no")], n_cases=MAX_CALLS)
        self.assertEqual(calls, 2)
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["cases"][0]["passed"], True)
        self.assertEqual(result["cases"][1]["failure_class"], "bad_request")
        self.assertEqual(result["cases"][1]["reasoning_observed"], "not_seen")
        self.assertTrue(result["stopped_on_http_error"])
        self.assertFalse(result["passed"])

    def test_reasoning_tokens_count_as_present_without_storing_text(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = load_cases()[0]
        marker = "q" * 19

        def transport(method, url, body, timeout, headers):
            payload = {
                "output": [
                    {"type": "reasoning", "content": marker},
                    {"type": "message", "content": json.dumps(case["expected"])},
                ],
                "stats": {"reasoning_output_tokens": 4, "input_tokens": 1, "total_output_tokens": 2},
            }
            return 200, json.dumps(payload).encode()

        result = run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        self.assertEqual(result["cases"][0]["reasoning_observed"], "present")
        self.assertEqual(result["cases"][0]["reasoning_chars"], len(marker))
        self.assertEqual(result["cases"][0]["usage"]["reasoning_output_tokens"], 4)
        self.assertNotIn(marker, json.dumps(result))

    def test_token_count_without_an_item_is_present_and_a_thinking_field_is_not(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        case = load_cases()[0]
        seen = {}

        def transport(method, url, body, timeout, headers):
            if not seen:
                seen["first"] = True
                payload = {
                    "output": [{"type": "message", "content": json.dumps(case["expected"])}],
                    "stats": {"reasoning_output_tokens": 2},
                }
            else:
                payload = {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": json.dumps(case["expected"]), "thinking": "zzzz"},
                            "finish_reason": "stop",
                        }
                    ]
                }
            return 200, json.dumps(payload).encode()

        first = run_quality_batch(
            scratch_dir=Path(temporary.name) / "a",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        second = run_quality_batch(
            scratch_dir=Path(temporary.name) / "b",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=[case],
        )
        self.assertEqual(first["cases"][0]["reasoning_observed"], "present")
        self.assertEqual(first["cases"][0]["reasoning_chars"], 0)
        self.assertEqual(second["cases"][0]["reasoning_observed"], "absent")
        self.assertNotIn("zzzz", json.dumps(second))


if __name__ == "__main__":
    unittest.main()
