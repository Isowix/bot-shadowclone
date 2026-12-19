# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Phase 4: provenance claims from an anchored export (shared provenance.v1)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from shadowclone import cli, provenance
from shadowclone.contract import ContractError
from shadowclone.packet import packet_claims
from shadowclone.pipeline import run_request

ROOT = Path(__file__).resolve().parents[1]
STAMP = "2026-12-04T22:00:00Z"


class PacketClaimsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config, spec = cli._prepare(ROOT / "examples" / "demo-config.json", ROOT / "examples" / "demo-spec.json", ROOT)
        self.result = run_request(config, spec, Path(self.tmp.name), now=datetime(2026, 11, 7, tzinfo=timezone.utc))
        self.run_dir = Path(self.tmp.name) / self.result["export"]["directory"]
        self.anchor = self.result["export"]["manifest_sha256"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_claims_are_valid_and_fresh_against_the_export(self):
        claims = packet_claims(self.run_dir, self.anchor, STAMP)
        self.assertTrue(claims)
        lines, problems = provenance.extract_blocks(provenance.fence(claims))
        parsed, more = provenance.parse_claims(lines)
        self.assertEqual((problems, more, len(parsed)), ([], [], len(claims)))
        evidence = self.run_dir / "evidence.json"
        run_id = self.result["run"]["runId"]
        manifest = {f"runs/{run_id}/evidence.json": hashlib.sha256(evidence.read_bytes()).hexdigest()}
        verdicts = provenance.judge(parsed, manifest, provenance.parse_stamp(STAMP))
        self.assertEqual({v["status"] for v in verdicts}, {"fresh"})
        self.assertTrue(all(c["run_id"] == run_id for c in claims))

    def test_claims_need_an_outside_digest(self):
        for bad in (None, "", "0" * 63, "A" * 64):
            with self.assertRaises(ContractError):
                packet_claims(self.run_dir, bad, STAMP)
        with self.assertRaises(ContractError):  # a digest that does not match
            packet_claims(self.run_dir, "0" * 64, STAMP)
        with self.assertRaises(ContractError):
            packet_claims(self.run_dir, self.anchor, "2026-12-04 22:00")

    def test_conflicting_facts_give_no_claim(self):
        evidence = self.run_dir / "evidence.json"
        doc = json.loads(evidence.read_text(encoding="utf-8"))
        doc["fields"]["original_supervisor_status"]["conflicts"] = [{"note": "two statuses"}]
        evidence.write_text(json.dumps(doc), encoding="utf-8")
        manifest_path = self.run_dir / "manifest.json"
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        m["sha256"]["evidence.json"] = hashlib.sha256(evidence.read_bytes()).hexdigest()
        data = (json.dumps(m) + "\n").encode()
        manifest_path.write_bytes(data)
        (self.run_dir / "manifest.sha256").write_text(hashlib.sha256(data).hexdigest() + "\n")
        claims = packet_claims(self.run_dir, hashlib.sha256(data).hexdigest(), STAMP)
        self.assertFalse(any(c["claim"].startswith("supervisor_status") for c in claims))

    def test_export_without_run_id_gives_no_claims(self):
        manifest_path = self.run_dir / "manifest.json"
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        m["run"].pop("runId", None)
        data = (json.dumps(m) + "\n").encode()
        manifest_path.write_bytes(data)
        (self.run_dir / "manifest.sha256").write_text(hashlib.sha256(data).hexdigest() + "\n")
        with self.assertRaises(ContractError):
            packet_claims(self.run_dir, hashlib.sha256(data).hexdigest(), STAMP)

    def test_cli_claims(self):
        r = subprocess.run([sys.executable, "-m", "shadowclone", "claims", "--run-dir", str(self.run_dir),
                            "--expect-manifest-sha256", self.anchor, "--retrieved-at", STAMP],
                           capture_output=True, text=True, cwd=ROOT, check=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("```provenance\n"))
        r = subprocess.run([sys.executable, "-m", "shadowclone", "claims", "--run-dir", str(self.run_dir)],
                           capture_output=True, text=True, cwd=ROOT, check=False)
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
