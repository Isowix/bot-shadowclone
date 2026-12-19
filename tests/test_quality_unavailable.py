# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Every HTTP body stores the constant unavailable. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from synthetic_model.quality import load_cases, run_quality_batch

MOCK_BASE = "http://127.0.0.1:9/v1"
TOKEN = "SummerToken2026"


def _saved(scratch: Path, result: dict) -> str:
    text = json.dumps(result)
    for path in scratch.rglob("*"):
        if path.is_file():
            text += "\n" + path.read_text(encoding="utf-8", errors="replace")
    return text


class UnavailableDiagnosticTests(unittest.TestCase):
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

    def _assert_unavailable(self, status: int, body: bytes, secret: str) -> None:
        result, saved = self._run(status, body)
        row = result["cases"][0]
        self.assertEqual(row["http_status"], status)
        self.assertEqual(row["http_diagnostic"], "unavailable")
        self.assertNotIn(secret, saved)

    def test_code_token_is_unavailable(self) -> None:
        body = json.dumps({"field": "input", "type": "string", "code": TOKEN}).encode()
        self._assert_unavailable(400, body, TOKEN)

    def test_field_token_is_unavailable(self) -> None:
        body = json.dumps({"field": TOKEN, "type": "string", "code": "invalid_type"}).encode()
        self._assert_unavailable(400, body, TOKEN)

    def test_type_token_is_unavailable(self) -> None:
        body = json.dumps({"field": "input", "type": TOKEN, "code": "invalid_type"}).encode()
        self._assert_unavailable(400, body, TOKEN)

    def test_every_body_form_is_unavailable(self) -> None:
        secret = "body-secret-marker"
        forms = (
            b"",
            secret.encode(),
            b'{"error":"rejected"}',
            json.dumps({"field": "input", "type": "string", "code": "invalid_type", "detail": secret}).encode(),
            json.dumps({"api_key": secret}).encode(),
            json.dumps({"password": secret}).encode(),
        )
        for status in (400, 404, 405, 422, 500):
            for body in forms:
                self._assert_unavailable(status, body, secret)


if __name__ == "__main__":
    unittest.main()
