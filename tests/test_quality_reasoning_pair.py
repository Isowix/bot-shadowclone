# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""extract-status twice. Only reasoning changes. No network."""

from __future__ import annotations

import json
import unittest
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from shadowclone.cli import main
from synthetic_model.quality import (
    MAX_RESPONSE_BYTES,
    TIMEOUT_SECONDS,
    TOTAL_BUDGET_SECONDS,
    QualityError,
    _NoRedirect,
    _body,
    _opener,
    run_quality_batch,
    run_reasoning_pair,
)

MOCK_BASE = "http://127.0.0.1:9/v1"
CHAIN = "PAIR-REASONING-TEXT"


def _reply(content: str) -> bytes:
    return json.dumps(
        {
            "output": [
                {"type": "reasoning", "content": CHAIN},
                {"type": "message", "content": content},
            ],
            "stats": {"input_tokens": 4, "total_output_tokens": 6, "reasoning_output_tokens": 3},
        }
    ).encode()


class ReasoningPairTests(unittest.TestCase):
    def test_two_requests_differ_only_by_reasoning(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append((method, url, timeout, json.loads(body.decode())))
            return 200, _reply('{"status":"other"}')

        result = run_reasoning_pair(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="gemma-4-e4b-it-heretic",
            transport=transport,
        )
        self.assertEqual(len(seen), 2)
        self.assertEqual(result["calls"], 2)
        self.assertEqual(result["status"], "diagnostic")
        self.assertFalse(result["full_rubric"])
        self.assertFalse(result["passed"])
        self.assertEqual([row["reasoning_requested"] for row in result["cases"]], ["on", "off"])
        first = seen[0][3]
        second = seen[1][3]
        self.assertEqual(first["reasoning"], "on")
        self.assertEqual(second["reasoning"], "off")
        without = []
        for document in (first, second):
            copy = dict(document)
            copy.pop("reasoning")
            without.append(copy)
        self.assertEqual(without[0], without[1])
        self.assertEqual(seen[0][2], TIMEOUT_SECONDS)
        self.assertEqual(seen[1][2], TIMEOUT_SECONDS)
        self.assertEqual(result["request_sends"]["total_budget_seconds"], TOTAL_BUDGET_SECONDS)
        self.assertEqual(result["request_sends"]["max_response_bytes"], MAX_RESPONSE_BYTES)
        self.assertEqual(result["request_sends"]["reasoning_sequence"], ["on", "off"])
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertNotIn(CHAIN, stored)
        self.assertNotIn(CHAIN, json.dumps(result))
        self.assertEqual(_body("gemma-4-e4b-it-heretic", "fixture") and json.loads(_body("m", "x"))["reasoning"], "on")

    def test_confirm_is_required(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            raise AssertionError("connection opened")

        result = run_reasoning_pair(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=False,
            base_url=MOCK_BASE,
            transport=transport,
        )
        self.assertEqual(result["status"], "refused")
        self.assertEqual(result["calls"], 0)
        self.assertEqual(calls["n"], 0)
        with patch("sys.stdout"):
            code = main(["quality-batch", "--reasoning-pair"])
        self.assertEqual(code, 2)

    def test_http_error_stops_the_pair(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            return 400, b"secret-error-body"

        result = run_reasoning_pair(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
        )
        stored = (Path(temporary.name) / "scratch" / "quality-result.json").read_text(encoding="utf-8")
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result["calls"], 1)
        self.assertTrue(result["stopped_on_http_error"])
        self.assertEqual(result["cases"][0]["http_status"], 400)
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        self.assertEqual(result["cases"][0]["reasoning_observed"], "not_seen")
        self.assertNotIn("secret-error-body", stored)

    def test_transport_error_stops_the_pair(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            raise TimeoutError("slow")

        result = run_reasoning_pair(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            transport=transport,
        )
        self.assertEqual(calls["n"], 1)
        self.assertTrue(result["stopped_on_transport_error"])
        self.assertEqual(result["cases"][0]["failure_class"], "timeout")
        self.assertNotIn("slow", json.dumps(result))

    def test_budget_stops_before_the_second_call(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        calls = {"n": 0}
        ticks = iter([0, 0, TOTAL_BUDGET_SECONDS])

        def transport(method, url, body, timeout, headers):
            calls["n"] += 1
            return 200, _reply("{}")

        with patch("synthetic_model.quality.time.monotonic", side_effect=lambda: next(ticks)):
            result = run_reasoning_pair(
                scratch_dir=Path(temporary.name) / "scratch",
                confirm_synthetic=True,
                base_url=MOCK_BASE,
                transport=transport,
            )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result["cases"][-1]["failure_class"], "budget")

    def test_no_proxy_and_no_redirect(self) -> None:
        empty = urllib.request.ProxyHandler({})
        self.assertEqual(empty.proxies, {})
        with patch("urllib.request.getproxies", side_effect=AssertionError("ambient proxies were read")):
            opener = _opener()
        self.assertTrue(any(isinstance(handler, _NoRedirect) for handler in opener.handlers))
        with self.assertRaises(QualityError):
            _NoRedirect().redirect_request(None, None, 302, "moved", {}, "http://127.0.0.1:9/elsewhere")
        self.assertEqual(MAX_RESPONSE_BYTES, 32768)
        self.assertEqual(TIMEOUT_SECONDS, 60.0)
        self.assertEqual(TOTAL_BUDGET_SECONDS, 480)

    def test_default_batch_still_sends_reasoning_on(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        seen = []

        def transport(method, url, body, timeout, headers):
            seen.append(json.loads(body.decode())["reasoning"])
            return 200, _reply("{}")

        run_quality_batch(
            scratch_dir=Path(temporary.name) / "scratch",
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            case_ids=["extract-status"],
        )
        self.assertEqual(seen, ["on"])

    def test_pair_flag_with_a_named_case_opens_nothing(self) -> None:
        with patch("sys.stdout"):
            code = main(["quality-batch", "--reasoning-pair", "--case", "extract-status"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
