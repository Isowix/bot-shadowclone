# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Saved HTTP records keep status, not body text. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import load_cases, run_quality_batch

MOCK_BASE = "http://127.0.0.1:9/v1"
CHAIN = "PRIVATE-CHAIN-TEXT"
API_KEY = "stored-key-value-991"
PASSWORD = "stored-password-value-77"


def _saved(scratch: Path, result: dict) -> str:
    text = json.dumps(result)
    for path in scratch.rglob("*"):
        if path.is_file():
            text += "\n" + path.read_text(encoding="utf-8", errors="replace")
    return text


class DiagnosticPrivacyTests(unittest.TestCase):
    def _run(self, status: int, body: bytes):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        scratch = Path(temporary.name) / "scratch"

        def transport(method, url, payload, timeout, headers):
            return status, body

        result = run_quality_batch(
            scratch_dir=scratch,
            confirm_synthetic=True,
            base_url=MOCK_BASE,
            model="mock-model",
            transport=transport,
            cases=load_cases()[:1],
        )
        return result, _saved(scratch, result)

    def test_private_chain_text_is_absent(self) -> None:
        result, saved = self._run(400, f"thought: {CHAIN} then a secret step".encode())
        row = result["cases"][0]
        self.assertEqual(row["http_status"], 400)
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn(CHAIN, saved)

    def test_api_key_value_is_absent(self) -> None:
        body = json.dumps({"api_key": API_KEY, "field": "input", "type": "string", "code": "invalid_type"}).encode()
        result, saved = self._run(400, body)
        self.assertEqual(result["cases"][0]["http_status"], 400)
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        self.assertNotIn(API_KEY, saved)

    def test_password_value_is_absent(self) -> None:
        body = json.dumps({"password": PASSWORD}).encode()
        result, saved = self._run(500, body)
        self.assertEqual(result["cases"][0]["http_status"], 500)
        self.assertEqual(result["cases"][0]["failure_class"], "model_problem")
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        self.assertNotIn(PASSWORD, saved)

    def test_allowlisted_field_type_and_code_are_kept(self) -> None:
        body = json.dumps({"field": "input", "type": "string", "code": "invalid_type"}).encode()
        result, saved = self._run(400, body)
        row = result["cases"][0]
        self.assertEqual(row["http_status"], 400)
        self.assertEqual(row["failure_class"], "bad_request")
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn("invalid_type", saved)
        other, other_saved = self._run(404, body)
        self.assertEqual(other["cases"][0]["http_status"], 404)
        self.assertEqual(other["cases"][0]["http_diagnostic"], "unavailable")
        self.assertNotIn("field=input", other_saved)

    def test_free_text_becomes_unavailable(self) -> None:
        body = json.dumps(
            {
                "field": "input",
                "type": "string",
                "code": "invalid_type",
                "detail": CHAIN,
            }
        ).encode()
        result, saved = self._run(400, body)
        self.assertEqual(result["cases"][0]["http_status"], 400)
        self.assertEqual(result["cases"][0]["http_diagnostic"], "unavailable")
        self.assertNotIn(CHAIN, saved)


if __name__ == "__main__":
    unittest.main()
