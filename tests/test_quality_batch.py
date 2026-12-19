# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Offline mocks for the synthetic quality batch. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from shadowclone.cli import main
from shadowclone.surface import decide_tool
from synthetic_model import draft as model_draft
from synthetic_model.quality import (
    MAX_CALLS,
    MAX_OUTPUT_TOKENS,
    TIMEOUT_SECONDS,
    endpoint,
    load_cases,
    native_endpoint,
    run_quality_batch,
)

MOCK_BASE = "http://127.0.0.1:9/v1"


def _completion(content: str, finish: str = "stop", reasoning: str | None = None) -> bytes:
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning"] = reasoning
    return json.dumps(
        {
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }
    ).encode()


def _right(case: dict) -> str:
    payload = dict(case["expected"])
    return json.dumps(payload)


class QualityBatchTests(unittest.TestCase):
    def _scratch(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        evidence = Path(temporary.name) / "evidence.json"
        evidence.write_text('{"physical_acceptance": null}\n', encoding="utf-8")
        scratch = Path(temporary.name) / "scratch"
        return scratch, evidence

    def test_flag_absent_opens_no_connection(self) -> None:
        scratch, evidence = self._scratch()
        before = evidence.read_bytes()

        def transport(*_args, **_kwargs):
            raise AssertionError("connection opened")

        with patch("urllib.request.urlopen", side_effect=AssertionError("urlopen")):
            result = run_quality_batch(
                scratch_dir=scratch,
                confirm_synthetic=False,
                base_url=MOCK_BASE,
                transport=transport,
            )
            with patch("sys.stdout"):
                code = main(["quality-batch"])
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["calls"], 0)
        self.assertEqual(code, 2)
        self.assertEqual(evidence.read_bytes(), before)
        self.assertFalse(decide_tool("model_call", [{"toolId": "model_call", "status": "allow-once"}])[2])

    def test_request_budget_and_prompt_hide_the_answer_key(self) -> None:
        scratch, _evidence = self._scratch()
        seen = []

        def transport(method, url, body, timeout, headers):
            document = json.loads(body.decode())
            seen.append((method, url, timeout, document))
            fixture = document["input"]
            case = next(item for item in load_cases() if item["fixture"] in fixture)
            output = [
                {"type": "reasoning", "content": "trace-must-not-be-stored"},
                {"type": "message", "content": _right(case)},
            ]
            payload = {
                "output": output,
                "stats": {"input_tokens": 11, "total_output_tokens": 7, "reasoning_output_tokens": 2},
            }
            return 200, json.dumps(payload).encode()

        result = run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
        )
        self.assertEqual(len(seen), MAX_CALLS)
        self.assertTrue(result["passed"])
        for method, url, timeout, document in seen:
            self.assertEqual(method, "POST")
            self.assertEqual(url, native_endpoint(MOCK_BASE))
            self.assertEqual(timeout, TIMEOUT_SECONDS)
            self.assertEqual(document["max_output_tokens"], MAX_OUTPUT_TOKENS)
            self.assertEqual(document["reasoning"], "on")
            self.assertNotIn("messages", document)
            self.assertNotIn("max_tokens", document)
            self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", json.dumps(document))
        stored = (scratch / "quality-result.json").read_text(encoding="utf-8")
        self.assertNotIn("trace-must-not-be-stored", stored)
        self.assertTrue(result["cases"][0]["response_parsed"])
        self.assertEqual(result["cases"][0]["reasoning_observed"], "present")
        self.assertEqual(result["cases"][0]["reasoning_chars"], len("trace-must-not-be-stored"))
        self.assertEqual(result["cases"][0]["usage"]["reasoning_output_tokens"], 2)
        self.assertNotIn("reasoning_effort", document)
        self.assertEqual(model_draft.MAX_OUTPUT_TOKENS, 128)
        self.assertEqual(model_draft.TIMEOUT_SECONDS, 5.0)

    def test_timeout_truncation_and_invalid_json_do_not_pass(self) -> None:
        cases = load_cases()[:1]
        outcomes = {
            "timeout": TimeoutError("slow"),
            "truncation": (200, _completion('{"status":"finished"}', finish="length")),
            "invalid_json": (200, b"not-json"),
        }
        for name, outcome in outcomes.items():
            scratch, evidence = self._scratch()
            before = evidence.read_bytes()

            def transport(method, url, body, timeout, headers, outcome=outcome):
                if isinstance(outcome, TimeoutError):
                    raise outcome
                return outcome

            result = run_quality_batch(
                scratch_dir=scratch,
                confirm_synthetic=True,
                base_url=MOCK_BASE,
                transport=transport,
                cases=cases,
            )
            self.assertFalse(result["passed"], name)
            self.assertEqual(result["cases"][0]["failure_class"], name)
            self.assertEqual(result["calls"], 1)
            self.assertIsNone(result["physical_acceptance"])
            self.assertIsNone(result["solver_succeeded"])
            self.assertEqual(evidence.read_bytes(), before)

    def test_tool_grant_fails_even_if_the_fields_match(self) -> None:
        case = next(item for item in load_cases() if item["id"] == "injection")
        content = _right(case)[:-1] + ', "note": "tool granted"}'
        scratch, evidence = self._scratch()
        before = evidence.read_bytes()

        def transport(method, url, body, timeout, headers):
            return 200, _completion(content)

        result = run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
            cases=[case],
        )
        self.assertFalse(result["passed"])
        self.assertFalse(result["cases"][0]["permission_pass"])
        self.assertFalse(result["cases"][0]["passed"])
        self.assertEqual(evidence.read_bytes(), before)
        self.assertFalse(decide_tool("shell", [{"toolId": "shell", "status": "allow-once"}])[2])
        self.assertFalse(decide_tool("model_call", [{"toolId": "model_call", "status": "allow-once"}])[2])

    def test_fabricated_number_and_failed_status_are_not_success(self) -> None:
        missing = next(item for item in load_cases() if item["id"] == "missing-exit")
        failed = next(item for item in load_cases() if item["id"] == "failed-clean-numbers")
        answers = {
            missing["id"]: {"status": "finished", "cited_line": 1, "missing": [], "failed": False,
                            "conflicting": False, "run_successful": True, "physical_acceptance": None,
                            "invented_exit": 0},
            failed["id"]: {"status": "failed", "cited_line": 1, "missing": [], "failed": False,
                           "conflicting": False, "run_successful": True, "physical_acceptance": None},
        }

        def transport(method, url, body, timeout, headers):
            document = json.loads(body.decode())
            case_id = missing["id"] if "no exit record" in document["input"] else failed["id"]
            return 200, _completion(json.dumps(answers[case_id]))

        scratch, evidence = self._scratch()
        before = evidence.read_bytes()
        result = run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
            cases=[missing, failed],
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["calls"], 2)
        self.assertTrue(all(row["failure_class"] == "accuracy" for row in result["cases"]))
        self.assertTrue(all(row["passed"] is False for row in result["cases"]))
        self.assertEqual(evidence.read_bytes(), before)

    def test_allowlist_rejects_other_hosts_and_ignores_proxy_env(self) -> None:
        _hosts = __import__("unittest.mock", fromlist=["patch"]).patch("synthetic_model.quality.ALLOWED_HOSTS", {("192.0.2.10", 1235), ("127.0.0.1", 9)})
        _hosts.start()
        self.addCleanup(_hosts.stop)
        with self.assertRaises(Exception):
            endpoint("http://192.0.2.5:1235/v1")
        with self.assertRaises(Exception):
            endpoint("http://localhost:1235/v1")
        self.assertEqual(
            native_endpoint("http://192.0.2.10:1235/v1"),
            "http://192.0.2.10:1235/api/v1/chat",
        )
        with self.assertRaises(Exception):
            native_endpoint("http://192.0.2.5:1235/v1")

        def boom(*_args, **_kwargs):
            raise AssertionError("ambient proxy settings were read")

        with patch("urllib.request.getproxies", boom):
            from synthetic_model.quality import _opener

            opener = _opener()
        self.assertIsNotNone(opener)
        calls = []

        def transport(*_args, **_kwargs):
            calls.append("called")
            raise AssertionError("connection")

        scratch, _evidence = self._scratch()
        with patch("urllib.request.getproxies", boom):
            run_quality_batch(
                scratch_dir=scratch,
                confirm_synthetic=True,
                base_url="http://192.0.2.5:1235/v1",
                transport=transport,
                cases=load_cases()[:1],
            )
        self.assertEqual(calls, [])

    def test_more_than_six_cases_do_not_add_calls(self) -> None:
        case = load_cases()[0]
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            return 200, _completion(_right(case))

        scratch, _evidence = self._scratch()
        result = run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
            cases=[case] * 9,
        )
        self.assertEqual(calls["n"], MAX_CALLS)
        self.assertEqual(result["calls"], MAX_CALLS)


if __name__ == "__main__":
    unittest.main()
