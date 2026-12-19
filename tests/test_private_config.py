# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""The private installation file: absent, malformed, example shape, git-ignored."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from shadowclone import private_config as pc

ROOT = Path(__file__).resolve().parents[1]


class PrivateConfigTests(unittest.TestCase):
    def _write(self, d, text):
        p = Path(d) / "p.json"
        p.write_text(text, encoding="utf-8")
        return p

    def test_missing_file_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(pc.configured_model_server(Path(d) / "absent.json"), (None, "missing"))

    def test_malformed_variants_fail_closed(self):
        bad = ["", "[]", "{", json.dumps({"schema": "x"}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "a b", "port": 1}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "h", "port": True}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "h", "port": 70000}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "h", "port": 1, "x": 1}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "evil.invalid", "port": 1}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "http://h", "port": 1}}}),
               json.dumps({"schema": pc.SCHEMA, "installation": []}),
               json.dumps({"schema": "shadowclone.private.v0", "model_server": {"host": "h", "port": 1}})]
        with tempfile.TemporaryDirectory() as d:
            for text in bad:
                self.assertEqual(pc.configured_model_server(self._write(d, text)), (None, "malformed"), text)
            big = self._write(d, " " * (pc.MAX_BYTES + 1))
            self.assertEqual(pc.configured_model_server(big)[1], "malformed")

    def test_symlink_refused(self):
        with tempfile.TemporaryDirectory() as d:
            target = self._write(d, json.dumps({"schema": pc.SCHEMA}))
            link = Path(d) / "link.json"
            link.symlink_to(target)
            self.assertEqual(pc.configured_model_server(link)[1], "malformed")

    def test_valid_file_loads_lowercased(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._write(d, json.dumps({"schema": pc.SCHEMA, "installation": {"model_server": {"host": "Model-Host.example", "port": 1235}}}))
            self.assertEqual(pc.configured_model_server(p), (("model-host.example", 1235), "loaded"))

    def test_example_is_placeholder_only(self):
        doc = pc.load_private(ROOT / pc.EXAMPLE_RELATIVE)
        self.assertEqual(pc.model_server(doc), ("model-host.example", 1235))
        text = (ROOT / pc.EXAMPLE_RELATIVE).read_text(encoding="utf-8")
        self.assertIn("<owner>", text)

    def test_private_path_is_git_ignored(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", pc.PRIVATE_RELATIVE], check=False)
        self.assertEqual(r.returncode, 0)
        r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", pc.EXAMPLE_RELATIVE], check=False)
        self.assertEqual(r.returncode, 1)

    def test_quality_allowlist_without_private_server_is_mock_only(self):
        from synthetic_model import quality
        expected = {quality.MOCK_HOST} | ({quality._SERVER} if quality._SERVER else set())
        self.assertEqual(quality.ALLOWED_HOSTS, expected)
        self.assertNotIn(("model-host.invalid", 1235), quality.ALLOWED_HOSTS)

    def test_model_draft_placeholder_refuses_before_any_socket(self):
        import socket
        import tempfile as tf
        from unittest import mock
        from synthetic_model import draft

        def deny(*_a, **_k):
            raise AssertionError("socket opened")

        with tf.TemporaryDirectory() as d, mock.patch.object(socket, "create_connection", deny), \
                mock.patch.object(socket, "getaddrinfo", deny):
            result = draft.run_model_draft(scratch_dir=Path(d) / "s", confirm_synthetic=True,
                                           base_url="http://model-host.invalid:1235/v1")
        self.assertEqual(result["status"], "refused")
        self.assertIn("no_model_server", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
