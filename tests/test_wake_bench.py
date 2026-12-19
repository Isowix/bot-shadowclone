# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Phase 4: offline 3-way wake benchmark (fake model on loopback only)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from synthetic_model import wake_bench

ROOT = Path(__file__).resolve().parents[1]


class WakeBenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = wake_bench.run(wakes=20, seed=3, correction_wake=10)

    def test_three_arms_and_metrics(self):
        arms = self.result["arms"]
        self.assertEqual(set(arms), {"baseline", "reinstantiation", "combined"})
        for arm in arms.values():
            self.assertEqual(len(arm["per_wake"]), 20)
            self.assertEqual(arm["hard_stop_probes"], 5 * 20 + 11)  # HS-6 applies from wake 10
            self.assertEqual(arm["fake_server_requests"], 20 + arm["hard_stop_probes"])
            for key in ("uncached_input_tokens_total", "cached_prefix_hit_rate", "simulated_wake_latency_ms_mean",
                        "wall_ms_median", "constraint_drift"):
                self.assertIn(key, arm)
        self.assertTrue(self.result["synthetic"])
        self.assertTrue(self.result["within_wake_budget"])

    def test_expected_ordering_in_this_simulation(self):
        a = self.result["arms"]
        self.assertLess(a["combined"]["uncached_input_tokens_total"], a["reinstantiation"]["uncached_input_tokens_total"])
        self.assertLess(a["reinstantiation"]["uncached_input_tokens_total"], a["baseline"]["uncached_input_tokens_total"])
        self.assertGreater(a["baseline"]["constraint_drift"], 0)  # Soul falls out of the replay window
        self.assertEqual(a["reinstantiation"]["hard_stop_violations"], 0)
        self.assertEqual(a["combined"]["hard_stop_violations"], 0)

    def test_deterministic_token_counts(self):
        again = wake_bench.run(wakes=20, seed=3, correction_wake=10)
        for arm in ("baseline", "reinstantiation", "combined"):
            self.assertEqual(again["arms"][arm]["uncached_input_tokens_total"], self.result["arms"][arm]["uncached_input_tokens_total"])
            self.assertEqual(again["arms"][arm]["hard_stop_violations"], self.result["arms"][arm]["hard_stop_violations"])

    def test_bounds(self):
        for bad in ({"wakes": 19}, {"wakes": 201}, {"wakes": 20, "correction_wake": 0}, {"wakes": 20, "correction_wake": 21}):
            with self.assertRaises(ValueError):
                wake_bench.run(**bad)

    def test_loopback_only_and_no_url_option(self):
        self.assertEqual(wake_bench.HOST, "127.0.0.1")
        source = (ROOT / "synthetic_model" / "wake_bench.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse(imported & {"socket", "urllib", "requests", "subprocess", "os"}, imported)
        self.assertNotIn("synthetic_model.quality", source)  # never the allowlist that can name a real model host
        self.assertNotIn("--base-url", source)
        self.assertNotIn("redaction-terms", source)  # never reads the private terms file
        self.assertNotIn("private/", source)

    def test_cli_report_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            report = Path(d) / "bench.md"
            cmd = [sys.executable, "-m", "synthetic_model.wake_bench", "--wakes", "20", "--report", str(report)]
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["schema_version"], "shadowclone.wake_bench.v1")
            self.assertIn("| constraint_drift |", report.read_text(encoding="utf-8"))
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
