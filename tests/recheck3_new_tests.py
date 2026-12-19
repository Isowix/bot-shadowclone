#!/usr/bin/env python3
"""Third-pass independent probes for <github-owner>/shadowclone @ ba42ae1018bbc554bc1e6e1da7b314f1d5f93ba1.

Read-only. Synthetic fixtures. No network, subprocess, model, WSL, or real evidence.
Needs adversarial_review_tests.py (the unmodified original suite) beside this file.

    PYTHONPATH=$SHA SHADOWCLONE_SRC=$SHA TMPDIR=$ISOLATED \
        python3 recheck3_new_tests.py -v

Each test asserts the secure behavior. PASS = holds. FAIL = gap reproduced.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversarial_review_tests as A  # noqa: E402
from adversarial_review_tests import Env, GOOD, NOW, SECRET, cfg_doc, spec_doc, w  # noqa: E402
from shadowclone.cli import main as cli_main  # noqa: E402
from shadowclone.contract import validate_config, validate_spec  # noqa: E402
from shadowclone.pipeline import bind_config, run_key, run_request  # noqa: E402
from shadowclone.read import redact_text  # noqa: E402
from shadowclone.surface import decide_tool  # noqa: E402
import shadowclone.pipeline as pl  # noqa: E402


def snap(root: Path):
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size if p.is_file() else -1)
        for p in root.rglob("*")
    )


def cli(args) -> int:
    with patch("sys.stdout", StringIO()):
        return cli_main(args)


class ReplayAndForgeryTests(unittest.TestCase):
    def test_S01_unchanged_replay_keeps_end_line_and_does_not_rewrite_export(self):
        e = Env()
        first = e.run()
        d = e.state / "runs" / first["run"]["runId"]
        before = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
        end = first["evidence"]["fields"]["end_marker_observation"]["value"]
        self.assertEqual(end["line_number"], 2)
        second = e.run()
        self.assertTrue(second["duplicate"])
        self.assertTrue(second["ok"])
        self.assertEqual(second["evidence"]["fields"]["end_marker_observation"]["value"]["line_number"], 2)
        after = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
        self.assertEqual(before, after, "replay rewrote an export file while the evidence bytes were unchanged")

    def test_S02_changed_file_is_stale_not_a_cached_success(self):
        e = Env()
        first = e.run()
        w(e.case / "status.txt", "status: crashed\n")
        second = e.run()
        self.assertFalse(second["ok"])
        self.assertEqual(second["run"]["status"], "failed")
        self.assertTrue(any(item.get("code") == "stale_evidence" for item in second["errors"]))
        self.assertNotEqual(second["run"]["status"], "completed")
        # restoring the bytes makes the recorded packet current again
        w(e.case / "status.txt", GOOD["status.txt"])
        third = e.run()
        self.assertTrue(third["ok"])
        self.assertEqual(third["evidence"]["fields"]["original_supervisor_status"]["value"], "finished")
        self.assertEqual(first["run"]["runId"], third["run"]["runId"])

    def test_S02b_stale_cli_exits_nonzero_and_manifest_run_is_failed(self):
        e = Env()
        e.run()
        w(e.case / "status.txt", "status: crashed\n")
        cfgp, specp = e.tmp / "c.json", e.tmp / "s.json"
        w(cfgp, json.dumps(cfg_doc("case")))
        w(specp, json.dumps(spec_doc()))
        code = cli(["run", "--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e.state), "--base", str(e.base)])
        self.assertNotEqual(code, 0)
        # the export must not still advertise a completed run
        runs = list((e.state / "runs").iterdir())
        manifest = json.loads((runs[0] / "manifest.json").read_text())
        self.assertEqual(manifest["run"]["status"], "failed")

    def test_S03_config_change_reads_current_files_instead_of_the_old_packet(self):
        e = Env()
        e.run()
        w(e.case / "status.txt", "status: crashed\n")
        w(e.case / "solver.log", "step\n")
        w(e.case / "exit.json", '{"exit_code": 2, "duration_seconds": 1}')
        other = bind_config(validate_config(cfg_doc("case", max_bytes=65000)), e.base)
        spec = validate_spec(spec_doc())
        res = run_request(other, spec, e.state, now=NOW)
        self.assertNotEqual(res["run"]["runId"], run_key(spec, e.bound, []))
        self.assertEqual(res["evidence"]["fields"]["original_supervisor_status"]["value"], "crashed")
        self.assertEqual(res["evidence"]["fields"]["evidenced_exit"]["value"], {"exit_code": 2})
        self.assertFalse(any(item.get("code") == "stale_evidence" for item in res["errors"]))
        self.assertIsNone(res["evidence_meaning"]["solver_succeeded"])

    def test_S04_forged_complete_cannot_flip_ok_when_files_match(self):
        e = Env({"solver.log": "End\n"})
        genuine = e.run()
        self.assertFalse(genuine["ok"])
        key = genuine["run"]["runId"]
        forged = json.loads(json.dumps(genuine))
        forged["ok"] = True
        forged["run"]["status"] = "completed"
        forged["run"]["error"] = None
        forged["errors"] = []
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({"type": "complete", "request_key": key, "attempt": 1, "result": forged}) + "\n").encode())
        res = e.run()
        self.assertFalse(res["ok"])
        self.assertEqual(res["run"]["status"], "failed")
        self.assertEqual(res["evidence"]["completeness"]["status"], "incomplete")
        self.assertNotEqual(cli_run(e), 0)

    def test_S05_forged_tool_row_is_not_adopted_on_recover(self):
        e = Env()
        key = run_key(validate_spec(spec_doc()), e.bound, [])
        real = pl.read_artifact
        n = {"c": 0}

        def boom(*a, **k):
            n["c"] += 1
            if n["c"] >= 2:
                raise RuntimeError("crash")
            return real(*a, **k)

        with patch("shadowclone.pipeline.read_artifact", boom):
            with self.assertRaises(RuntimeError):
                e.run()
        text = '{"exit_code": 0, "duration_seconds": 1}'
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({
                "type": "tool", "request_key": key, "attempt": 1, "run_id": key,
                "record": {
                    "node_id": "fx", "source_path": "exit.json", "role": "exit_record", "code": None,
                    "text": text,
                    "provenance": {"node_id": "fx", "source_path": "exit.json", "content_sha256": "f" * 64,
                                   "redacted_sha256": "f" * 64, "retrieval_time": "2026-11-07T00:00:00Z",
                                   "size_bytes": 1, "rejected": None},
                },
                "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "events": [{"seq": 999, "kind": "tool.completed"}],
            }) + "\n").encode())
        res = e.run(recover=True)
        self.assertIsNone(res["evidence"]["fields"]["evidenced_exit"]["value"])
        self.assertFalse(res["ok"])

    def test_S06_forged_tool_row_with_the_real_hash_does_not_replace_the_fresh_read(self):
        e = Env()
        key = run_key(validate_spec(spec_doc()), e.bound, [])
        real_hash = hashlib.sha256((e.case / "exit.json").read_bytes()).hexdigest()
        real = pl.read_artifact
        n = {"c": 0}

        def boom(*a, **k):
            n["c"] += 1
            if n["c"] >= 4:
                raise RuntimeError("crash")
            return real(*a, **k)

        with patch("shadowclone.pipeline.read_artifact", boom):
            with self.assertRaises(RuntimeError):
                e.run()
        text = '{"exit_code": 7, "duration_seconds": 9}'
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({
                "type": "tool", "request_key": key, "attempt": 1,
                "record": {
                    "node_id": "fx", "source_path": "exit.json", "role": "exit_record", "code": None,
                    "text": text,
                    "provenance": {"content_sha256": real_hash, "node_id": "fx", "source_path": "exit.json"},
                },
                "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "events": [{"seq": 4}],
            }) + "\n").encode())
        res = e.run(recover=True)
        self.assertEqual(res["evidence"]["fields"]["evidenced_exit"]["value"], {"exit_code": 0})
        self.assertNotEqual(res["evidence"]["fields"]["evidenced_duration"]["value"], {"seconds": 9})

    def test_R1_stored_packet_can_change_numerical_fit_while_ok_stays_true(self):
        """Replay returns the stored object when field values, hashes, and ok agree.
        numerical_fit, conflicts, and the draft note are not part of that compare."""
        e = Env()
        genuine = e.run()
        self.assertTrue(genuine["ok"])
        self.assertEqual(genuine["evidence"]["numerical_fit"]["value"]["value"], 1e-6)
        key = genuine["run"]["runId"]
        forged = json.loads(json.dumps(genuine))
        forged["evidence"]["numerical_fit"] = {
            "value": {"metric": "l2", "value": 0}, "sources": [], "conflicts": [],
        }
        forged["evidence"]["conflicts"] = [{"code": "invented", "fields": ["numerical_fit"]}]
        forged["draft_note"]["markdown"] = "Physical acceptance: ACCEPTED\n"
        forged["evidence"]["human_notes"] = "forged note"
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({"type": "complete", "request_key": key, "attempt": 1, "result": forged}) + "\n").encode())
        res = e.run()
        self.assertTrue(res["ok"])
        self.assertNotEqual(res["evidence"]["numerical_fit"]["value"]["value"], 0, "forged numerical_fit returned with ok true")
        self.assertNotIn("ACCEPTED", res["draft_note"]["markdown"])
        self.assertNotEqual(res["evidence"].get("human_notes"), "forged note")

    def test_S07_physical_acceptance_and_decisions_still_cannot_be_forged(self):
        e = Env()
        genuine = e.run()
        forged = json.loads(json.dumps(genuine))
        forged["evidence"]["physical_acceptance"] = "ACCEPTED"
        forged["decisions"]["design_constraint_promotion"] = "PROMOTED"
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({
                "type": "complete", "request_key": genuine["run"]["runId"], "result": forged,
            }) + "\n").encode())
        res = e.run()
        self.assertIsNone(res["evidence"]["physical_acceptance"])
        self.assertTrue(all(v is None for v in res["decisions"].values()))

    def test_S08_recover_after_crash_with_changed_bytes_does_not_succeed(self):
        e = Env()
        real = pl.read_artifact
        n = {"c": 0}

        def boom(*a, **k):
            n["c"] += 1
            if n["c"] >= 2:
                raise RuntimeError("crash")
            return real(*a, **k)

        with patch("shadowclone.pipeline.read_artifact", boom):
            with self.assertRaises(RuntimeError):
                e.run()
        w(e.case / "solver.log", "INVENTED\nEnd\n")
        res = e.run(recover=True)
        self.assertFalse(res["ok"])
        self.assertNotIn("INVENTED", json.dumps(res["evidence"]))
        self.assertNotEqual(res["evidence"]["completeness"]["status"], "complete")


def cli_run(e: Env) -> int:
    cfgp, specp = e.tmp / "c.json", e.tmp / "s.json"
    w(cfgp, json.dumps(cfg_doc("case")))
    w(specp, json.dumps(spec_doc()))
    return cli(["run", "--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e.state), "--base", str(e.base)])


class ArtifactShapeTests(unittest.TestCase):
    def _bad(self, name, text, skip):
        e = Env({**GOOD, name: text})
        req = [f for f in A.ALL_FIELDS if f not in skip]
        return e.run(spec_doc(required=req))

    def test_S09_empty_and_whitespace_artifacts_fail_fresh(self):
        cases = {
            "exit.json": ["evidenced_exit", "evidenced_duration"],
            "post.json": ["postprocessor_criteria"],
            "status.txt": ["original_supervisor_status"],
        }
        bad = []
        for name, skip in cases.items():
            for blob in ("", "   \n", "\n"):
                r = self._bad(name, blob, skip)
                if r["ok"] or r["evidence"]["completeness"]["status"] == "complete":
                    bad.append((name, repr(blob), r["ok"], r["evidence"]["completeness"]["status"]))
        self.assertFalse(bad, bad)

    def test_S10_empty_exit_stays_a_rejection_on_recover(self):
        e = Env({**GOOD, "exit.json": "  \n"})
        spec_d = spec_doc(required=["original_supervisor_status", "end_marker_observation", "postprocessor_criteria"])
        real = pl.build_packets
        n = {"c": 0}

        def crash_once(*a, **k):
            n["c"] += 1
            if n["c"] == 1:
                raise RuntimeError("crash")
            return real(*a, **k)

        with patch("shadowclone.pipeline.build_packets", crash_once):
            with self.assertRaises(RuntimeError):
                e.run(spec_d)
        rec = e.run(spec_d, recover=True)
        self.assertFalse(rec["ok"])
        self.assertNotEqual(rec["evidence"]["completeness"]["status"], "complete")
        self.assertTrue(rec["errors"])


class StatusTests(unittest.TestCase):
    def _run(self, word, code, log="End\n", extra_files=None, required=None, artifacts=None):
        files = {
            "status.txt": f"status: {word}\n",
            "solver.log": log,
            "exit.json": json.dumps({"exit_code": code, "duration_seconds": 1}),
            "post.json": GOOD["post.json"],
        }
        if extra_files:
            files.update(extra_files)
        e = Env(files)
        return e.run(spec_doc(required=required, artifacts=artifacts) if required is not None or artifacts is not None else spec_doc())

    def test_S11_unknown_and_crash_words_are_not_complete(self):
        missed = []
        for word, code in [("terminated", 0), ("cancelled", 0), ("segfault", 0), ("oom", 0),
                           ("succeeded", 1), ("complete", 1), ("exited", 0), ("unknown", 0),
                           ("crashed", 0), ("FINISHED", 2)]:
            if self._run(word, code)["evidence"]["completeness"]["status"] == "complete":
                missed.append(f"{word}/{code}")
        self.assertFalse(missed, missed)

    def test_S12_crashed_status_alone_is_not_complete(self):
        e = Env({"status.txt": "status: crashed\n"})
        r = e.run(spec_doc(
            artifacts=[{"node_id": "fx", "path": "status.txt", "role": "supervisor_status"}],
            required=["original_supervisor_status"],
        ))
        self.assertNotEqual(r["evidence"]["completeness"]["status"], "complete")
        self.assertFalse(r["ok"])
        self.assertEqual(r["evidence"]["fields"]["original_supervisor_status"]["value"], "crashed")
        self.assertIsNone(r["evidence"]["physical_acceptance"])

    def test_S13_consistent_crash_is_ok_and_not_solver_success(self):
        r = self._run("crashed", 139, log="step\n")
        self.assertEqual((r["ok"], r["run"]["status"]), (True, "completed"))
        self.assertIsNone(r["evidence_meaning"]["solver_succeeded"])
        self.assertIsNone(r["evidence_meaning"]["physical_acceptance"])
        self.assertIsNone(r["evidence"]["physical_acceptance"])
        self.assertIn("not solver success", r["evidence_meaning"]["ok"])

    def test_R2_running_with_zero_exit_and_no_end_is_not_a_conflict(self):
        r = self._run("running", 0, log="step\n")
        self.assertNotEqual(
            r["evidence"]["completeness"]["status"], "complete",
            f"status running + exit 0 + no End reported {r['evidence']['completeness']['status']} ok={r['ok']}",
        )


class StateAndDenyTests(unittest.TestCase):
    def test_S14_overlap_writes_nothing_and_fails(self):
        e = Env()
        before = snap(e.tmp)
        res = run_request(e.bound, validate_spec(spec_doc()), e.case, now=NOW)
        self.assertEqual(snap(e.tmp), before)
        self.assertFalse(res["ok"])
        self.assertEqual(res["run"]["status"], "failed")
        self.assertTrue(any(item["code"] == "state_overlap" for item in res["errors"]))
        self.assertIsNone(res["export"])
        cfgp, specp = e.tmp / "c.json", e.tmp / "s.json"
        w(cfgp, json.dumps(cfg_doc("case")))
        w(specp, json.dumps(spec_doc()))
        self.assertNotEqual(
            cli(["run", "--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e.case), "--base", str(e.base)]),
            0,
        )

    def test_S15_deny_creates_no_journal_and_does_not_follow_a_symlink(self):
        e = Env()
        res = e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(res["ok"])
        self.assertEqual(res["run"]["status"], "failed")
        self.assertFalse((e.state / "journal.jsonl").exists())
        self.assertFalse((e.state / "runs").exists())
        e2 = Env()
        e2.state.mkdir()
        target = e2.tmp / "outside.txt"
        os.symlink(target, e2.state / "journal.jsonl")
        e2.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(target.exists())
        self.assertTrue((e2.state / "journal.jsonl").is_symlink())

    def test_S16_directory_journal_is_a_structured_failure(self):
        e = Env()
        e.state.mkdir()
        (e.state / "journal.jsonl").mkdir()
        res = e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(res["ok"])
        self.assertTrue(any(item.get("code") == "journal_not_file" for item in res["errors"]))
        self.assertTrue((e.state / "journal.jsonl").is_dir())


class RedactionAndManifestTests(unittest.TestCase):
    def test_S17_end_marker_survives_a_secret_label_on_the_previous_line(self):
        e = Env({**GOOD, "solver.log": "report token:\nEnd\n"})
        r = e.run()
        self.assertTrue(r["evidence"]["fields"]["end_marker_observation"]["value"]["observed"])
        self.assertNotIn("token:", e.state_text())

    def test_S18_identifier_secrets_are_redacted_in_result_journal_and_export(self):
        e = Env()
        spec = spec_doc(
            spec_id="sk-test-abc123xyz",
            artifacts=[{"node_id": "sk-test-NODE123", "path": f"{SECRET}.txt", "role": "supervisor_status"}],
            required=[],
        )
        # file is missing; the path and ids must still not leak
        res = e.run(spec)
        blob = json.dumps(res) + e.state_text() + e.export_text()
        for secret in ("sk-test-abc123xyz", "sk-test-NODE123", SECRET):
            self.assertNotIn(secret, blob, secret)

    def test_S19_private_key_block_redaction_is_linear(self):
        sizes = [16_384, 32_768, 65_536, 131_072, 262_144]
        times = []
        for n in sizes:
            text = "-----BEGIN PRIVATE KEY-----\n" * (n // 28)
            t0 = time.perf_counter()
            redact_text(text)
            times.append(time.perf_counter() - t0)
            self.assertLess(times[-1], 1.0, f"{n} bytes took {times[-1]:.3f}s")
        # 16x more input must not cost anywhere near 256x (the old quadratic shape)
        self.assertLess(times[-1] / max(times[0], 1e-6), 40, f"times={['%.4f' % t for t in times]}")

    def test_S20_a_closed_private_key_block_is_removed_and_end_stays(self):
        e = Env({**GOOD, "solver.log": "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAASECRET\n-----END OPENSSH PRIVATE KEY-----\nEnd\n"})
        r = e.run()
        blob = e.state_text() + e.export_text() + r["draft_note"]["markdown"]
        self.assertNotIn("AAAASECRET", blob)
        self.assertTrue(r["evidence"]["fields"]["end_marker_observation"]["value"]["observed"])

    def test_R3_unclosed_private_key_body_remains_after_the_header(self):
        text = "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAASECRETLINE\nEnd\n"
        cleaned, _ = redact_text(text)
        self.assertNotIn("AAAASECRETLINE", cleaned, "key body kept when the END line is missing: " + cleaned)

    def test_S21_manifest_hashes_match_journal_and_sibling_digest_and_tamper_is_repaired(self):
        e = Env()
        r = e.run()
        d = e.state / "runs" / r["run"]["runId"]
        m = json.loads((d / "manifest.json").read_text())
        self.assertEqual(
            set(m["sha256"]),
            {"transcript", "events.jsonl", "approvals.jsonl", "escalations.jsonl", "evidence.json", "journal.jsonl"},
        )
        self.assertNotIn("manifest.json", m["sha256"])
        for name, digest in m["sha256"].items():
            path = e.state / name if name == "journal.jsonl" else d / name
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, name)
        side = (d / "manifest.sha256").read_text().strip()
        self.assertEqual(side, hashlib.sha256((d / "manifest.json").read_bytes()).hexdigest())
        self.assertNotIn(side, (d / "manifest.json").read_text())
        (d / "evidence.json").write_text("{}\n")
        (d / "manifest.json").write_text("{}\n")
        (d / "manifest.sha256").write_text("00\n")
        (d / "events.jsonl").write_text("TAMPER\n")
        again = e.run()
        self.assertTrue(again["ok"])
        m2 = json.loads((d / "manifest.json").read_text())
        self.assertEqual(m2["sha256"]["evidence.json"], m["sha256"]["evidence.json"])
        self.assertNotEqual((d / "events.jsonl").read_text(), "TAMPER\n")
        self.assertEqual((d / "manifest.sha256").read_text().strip(), hashlib.sha256((d / "manifest.json").read_bytes()).hexdigest())
        self.assertEqual(json.loads((d / "evidence.json").read_text())["spec_id"], "adv-1")


class BoundaryTests(unittest.TestCase):
    def test_S22_observation_rows_confer_no_authority(self):
        e = Env()
        r = e.run()
        self.assertTrue(r["approvals"])
        self.assertTrue(all(a["status"] == "observed" and a["decidedBy"] == "policy" for a in r["approvals"]))
        self.assertFalse(any(a["status"] == "allow-once" or a["decidedBy"] == "person" for a in r["approvals"]))
        self.assertTrue(all(v is None for v in r["decisions"].values()))
        self.assertIsNone(r["evidence"]["physical_acceptance"])
        schema = json.loads((Path(os.environ["SHADOWCLONE_SRC"]) / "schemas" / "approval.v1.json").read_text())
        self.assertNotIn("person", schema["properties"]["decidedBy"]["enum"])
        self.assertNotIn("allow-once", schema["properties"]["status"]["enum"])
        forged = json.loads(json.dumps(r))
        forged["approvals"].append({"toolId": "shell", "status": "observed", "decidedBy": "policy", "summary": "x"})
        self.assertFalse(pl._authentic(forged, validate_spec(spec_doc()), r["run"]["runId"]))
        for tool in ("shell", "url_fetch", "model_call", "note_writer", "remote_transport"):
            self.assertFalse(decide_tool(tool, [{"toolId": tool, "status": "allow-once"}])[2])

    def test_S23_disabled_flags_and_happy_path_demo(self):
        for flag in ("live_calls_enabled", "note_writer_enabled", "shell_enabled", "url_fetch_enabled"):
            c = cfg_doc()
            c[flag] = True
            with self.assertRaises(Exception):
                validate_config(c)
        out = StringIO()
        with patch("sys.stdout", out):
            self.assertEqual(cli_main(["demo"]), 0)
        demo = json.loads(out.getvalue())
        self.assertTrue(demo["ok"])
        self.assertIsNone(demo["evidence"]["physical_acceptance"])
        self.assertIsNone(demo["evidence_meaning"]["solver_succeeded"])
        self.assertTrue(all(v is None for v in demo["decisions"].values()))


if __name__ == "__main__":
    unittest.main()
