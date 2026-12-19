#!/usr/bin/env python3
"""Bounded second-recheck adversarial tests for <github-owner>/shadowclone PR #1,
pinned to fad6cd10b404988c621b424cbaf775635e45e540.

Review-only; synthetic fixtures; no network/subprocess/model/WSL. Reuses helpers from the
unmodified original suite (adversarial_review_tests.py) which must sit next to this file.
The prior recheck_new_tests.py (N01-N13 intent) is run separately, unmodified.

    SHADOWCLONE_SRC=/path/to/checkout TMPDIR=/path/to/isolated/tmp \
        python3 recheck2_new_tests.py -v

Convention: tests assert SECURE/CORRECT behavior.  PASS = holds, FAIL = issue reproduced.
Ids: P-xx = probe of a claimed second-pass fix; M-xx = new finding; L-xx = documented limitation shown.
"""

from __future__ import annotations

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
from shadowclone.journal import Journal  # noqa: E402
from shadowclone.pipeline import bind_config, run_key, run_request  # noqa: E402
from shadowclone.read import redact_text  # noqa: E402
import shadowclone.pipeline as pl  # noqa: E402

JF = "journal.jsonl"


def key_for(env: Env, spec_d=None, rules=None) -> str:
    return run_key(validate_spec(spec_d or spec_doc()), env.bound, list(rules or []))


def append(env: Env, rec: dict) -> None:
    with (env.state / JF).open("ab") as fh:
        fh.write((json.dumps(rec) + "\n").encode())


def snapshot(root: Path):
    return sorted((str(p.relative_to(root)), p.stat().st_size if p.is_file() else -1) for p in root.rglob("*"))


# ------------------------------------------------------------------ N06: false-complete
class FalseCompleteTests(unittest.TestCase):
    def _narrow(self, name, text, skip, role_files=None):
        e = Env({**GOOD, name: text})
        req = [f for f in A.ALL_FIELDS if f not in skip]
        return e.run(spec_doc(required=req))

    def test_P01_malformed_artifacts_not_complete_fresh(self):
        cases = {
            "exit.json": ('{"exit_code": "banana"}', ["evidenced_exit", "evidenced_duration"]),
            "post.json": ('{"criteria": "nope"}', ["postprocessor_criteria"]),
            "status.txt": ("status: finished\nstatus: crashed\n", ["original_supervisor_status"]),
        }
        bad = []
        for name, (text, skip) in cases.items():
            r = self._narrow(name, text, skip)
            if (r["evidence"]["completeness"]["status"], r["ok"]) == ("complete", True):
                bad.append(name)
        self.assertFalse(bad, bad)

    def test_P01b_empty_or_whitespace_artifacts_not_complete(self):
        """Empty/whitespace file: journal_text()->None but the new rejection code is gated on raw_text.strip()."""
        cases = {
            "exit.json": ["evidenced_exit", "evidenced_duration"],
            "post.json": ["postprocessor_criteria"],
            "status.txt": ["original_supervisor_status"],
        }
        bad = []
        for name, skip in cases.items():
            for blob in ("", "   \n", "\n\n"):
                r = self._narrow(name, blob, skip)
                if (r["evidence"]["completeness"]["status"], r["ok"], r["errors"]) == ("complete", True, []):
                    bad.append((name, blob))
        self.assertFalse(bad, f"empty artifact read, rejected silently, run complete/ok with no error: {bad}")

    def test_P02_recover_keeps_rejection_error(self):
        e = Env({**GOOD, "exit.json": '{"exit_code": "banana"}'})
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
        self.assertEqual((rec["run"]["status"], rec["ok"]), ("failed", False))
        self.assertIn("exit_record_rejected", [x["code"] for x in rec["errors"]])

    def test_P02b_recover_empty_exit_record(self):
        e = Env({**GOOD, "exit.json": ""})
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
        self.assertNotEqual((rec["run"]["status"], rec["ok"]), ("completed", True))


# ------------------------------------------------------------------ journal forgery / re-derivation
class JournalTrustTests(unittest.TestCase):
    def test_P03_forged_complete_with_fake_evidence_is_rederived(self):
        e = Env({})
        genuine = e.run()
        key = genuine["run"]["runId"]
        forged = json.loads(json.dumps(genuine))
        forged["evidence"]["completeness"] = {"status": "complete", "missing": []}
        forged["evidence"]["fields"]["evidenced_exit"] = {"value": {"exit_code": 0}, "sources": [], "conflicts": []}
        forged["evidence"]["artifacts"] = [{"content_sha256": "0" * 64}]
        forged.update(ok=True)
        forged["run"].update(status="completed", error=None)
        append(e, {"type": "complete", "request_key": key, "attempt": 1, "result": forged})
        res = e.run()
        self.assertEqual(res["evidence"]["completeness"]["status"], "incomplete")
        self.assertFalse(res["ok"])

    def test_M01_forged_complete_flips_ok_status_errors_with_genuine_evidence(self):
        """_evidence_agrees() compares completeness/field values/hashes only; run.status, ok, errors,
        escalation and approvals of the stored record are returned verbatim."""
        e = Env({})
        genuine = e.run()
        self.assertFalse(genuine["ok"])
        key = genuine["run"]["runId"]
        forged = json.loads(json.dumps(genuine))
        forged["ok"] = True
        forged["run"].update(status="completed", error=None)
        forged["errors"] = []
        forged["escalation"]["failure"] = None
        forged["escalation"]["needed"] = []
        append(e, {"type": "complete", "request_key": key, "attempt": 1, "result": forged})
        res = e.run()
        self.assertEqual((res["ok"], res["run"]["status"]), (False, "failed"),
                         f"forged ok/status accepted: ok={res['ok']} status={res['run']['status']} errors={res['errors']}")

    def test_M01b_forged_complete_flips_ok_even_when_it_is_the_only_record_after_real_run_with_cli(self):
        e = Env({"solver.log": "End\n"})
        genuine = e.run()
        key = genuine["run"]["runId"]
        forged = json.loads(json.dumps(genuine))
        forged["ok"] = True
        forged["run"].update(status="completed", error=None)
        append(e, {"type": "complete", "request_key": key, "attempt": 1, "result": forged})
        cfgp, specp = e.tmp / "c.json", e.tmp / "s.json"
        w(cfgp, json.dumps(cfg_doc("case")))
        w(specp, json.dumps(spec_doc()))
        with patch("sys.stdout", StringIO()):
            code = cli_main(["run", "--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e.state), "--base", str(e.base)])
        self.assertNotEqual(code, 0, "CLI exit 0 on a forged 'completed' record over genuinely incomplete evidence")

    def test_M02_forged_tool_row_with_valid_text_sha256_and_seq_is_adopted_on_recover(self):
        """Admissibility binding (events[].seq + sha256(text)) needs no secret: a forger computes it."""
        import hashlib
        e = Env()
        key = key_for(e)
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
        append(e, {
            "type": "tool", "request_key": key, "attempt": 1, "run_id": key,
            "record": {"node_id": "fx", "source_path": "exit.json", "role": "exit_record", "code": None, "message": None,
                       "text": text,
                       "provenance": {"node_id": "fx", "source_path": "exit.json", "content_sha256": "f" * 64,
                                      "redacted_sha256": "f" * 64, "retrieval_time": "2026-11-07T00:00:00Z",
                                      "size_bytes": 1, "rejected": None},
                       "redactions": []},
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "approval": {"toolId": "read_artifact", "status": "allow-once", "decidedBy": "policy"},
            "events": [{"seq": 999, "kind": "tool.completed"}],
        })
        res = e.run(recover=True)
        self.assertIsNone(res["evidence"]["fields"]["evidenced_exit"]["value"],
                          "well-formed forged tool row (never read from disk, fake content hash) adopted as evidence")

    def test_L01_same_config_evidence_change_returns_cached_result(self):
        """A changed file must not be a silent cached success.

        The original probe asserted the bad cached value with no signal:
            self.assertEqual(second["evidence"]["fields"]["original_supervisor_status"]["value"], "finished")
            self.assertEqual(second["errors"], first["errors"])
            self.assertNotIn("stale", json.dumps(second).lower())
        That silent-success shape is kept below as the assertion that must not hold.
        The corrected check is a structured staleness failure. The recorded status
        value may remain "finished" (the prior suite's V05b still reads that
        observation); ok and run.status must not say the packet is current.
        """
        e = Env()
        first = e.run()
        w(e.case / "status.txt", "status: crashed\n")
        second = e.run()
        silent = (
            second.get("duplicate") is True
            and second["evidence"]["fields"]["original_supervisor_status"]["value"] == "finished"
            and second["errors"] == first["errors"]
            and "stale" not in json.dumps(second).lower()
            and second["ok"] is True
            and second["run"]["status"] == "completed"
        )
        self.assertFalse(silent, "original assertion: cached success with no staleness signal")
        self.assertTrue(second["duplicate"])
        self.assertFalse(second["ok"])
        self.assertNotEqual(second["run"]["status"], "completed")
        self.assertTrue(any(item.get("code") == "stale_evidence" for item in second["errors"]))

    def test_P04_real_complete_then_junk_complete_does_not_wedge(self):
        e = Env()
        first = e.run()
        append(e, {"type": "complete", "request_key": first["run"]["runId"], "result": {"junk": True}})
        res = e.run()
        self.assertFalse(res.get("in_progress"))
        self.assertTrue(res["ok"])

    def test_P05_missing_tool_rows_fail_closed(self):
        e = Env()
        first = e.run()
        jf = e.state / JF
        kept = [l for l in jf.read_text().splitlines() if '"type":"tool"' not in l]
        jf.write_text("\n".join(kept) + "\n")
        res = e.run()
        self.assertFalse(res["ok"])
        self.assertNotEqual(res["evidence"]["completeness"]["status"], "complete")


# ------------------------------------------------------------------ status contradictions / empty required
class ContradictionTests(unittest.TestCase):
    def _run(self, word, code, log="End\n"):
        e = Env({"status.txt": f"status: {word}\n", "solver.log": log,
                 "exit.json": json.dumps({"exit_code": code, "duration_seconds": 1}), "post.json": GOOD["post.json"]})
        return e.run()

    def test_P06_expanded_vocabulary_flagged(self):
        missed = []
        for word, code in [("aborted", 0), ("error", 0), ("killed", 0), ("done", 1), ("ok", 3), ("timeout", 0),
                           ("unknown", 0), ("FAILED", 0), ("Finished", 2)]:
            if self._run(word, code)["evidence"]["completeness"]["status"] == "complete":
                missed.append(f"{word}/{code}")
        self.assertFalse(missed, missed)

    def test_M03_vocabulary_is_still_a_fixed_list(self):
        missed = []
        for word, code in [("terminated", 0), ("cancelled", 0), ("failure", 0), ("succeeded", 1), ("complete", 1),
                           ("exited", 0), ("stopped", 0), ("diverged", 0), ("segfault", 0), ("oom", 0)]:
            if self._run(word, code)["evidence"]["completeness"]["status"] == "complete":
                missed.append(f"{word}/{code}")
        self.assertFalse(missed, f"contradictions not flagged for status words outside the fixed lists: {missed}")

    def test_P07_empty_required_is_incomplete(self):
        e = Env({})
        self.assertEqual(e.run(spec_doc(artifacts=[], required=[]))["evidence"]["completeness"]["status"], "incomplete")
        e = Env()
        self.assertEqual(e.run(spec_doc(required=[]))["evidence"]["completeness"]["status"], "incomplete")

    def test_L02_one_required_field_is_enough_for_complete_ok(self):
        """A crashed status with no exit and no end marker is not a consistent packet.

        The original probe asserted the bad success:
            self.assertEqual((completeness, ok, run.status), ("complete", True, "completed"))
        That shape must not hold. The status value itself is still recorded.
        """
        e = Env({"status.txt": "status: crashed\n"})
        r = e.run(spec_doc(artifacts=[{"node_id": "fx", "path": "status.txt", "role": "supervisor_status"}],
                           required=["original_supervisor_status"]))
        silent = (r["evidence"]["completeness"]["status"], r["ok"], r["run"]["status"]) == ("complete", True, "completed")
        self.assertFalse(silent, "original assertion: crashed status alone was complete/ok")
        self.assertNotEqual(r["evidence"]["completeness"]["status"], "complete")
        self.assertFalse(r["ok"])
        self.assertEqual(r["evidence"]["fields"]["original_supervisor_status"]["value"], "crashed")
        self.assertIsNone(r["evidence"]["physical_acceptance"])

    def test_L03_ok_true_does_not_mean_solver_succeeded(self):
        """ok means the listed evidence is consistent. It does not mean the solver succeeded.

        The original probe asserted (ok, run.status) == (True, "completed") for a
        consistent crash packet. That assertion stays. The result also says, in
        fields, that solver success and physical acceptance are null.
        """
        e = Env({"status.txt": "status: crashed\n", "solver.log": "step\n",
                 "exit.json": '{"exit_code": 139, "duration_seconds": 2}', "post.json": GOOD["post.json"]})
        r = e.run()
        self.assertEqual((r["ok"], r["run"]["status"]), (True, "completed"))
        self.assertEqual(r["evidence"]["fields"]["evidenced_exit"]["value"], {"exit_code": 139})
        self.assertIsNone(r["evidence"]["physical_acceptance"])
        self.assertIsNone(r["evidence_meaning"]["solver_succeeded"])
        self.assertIsNone(r["evidence_meaning"]["physical_acceptance"])
        self.assertIn("not solver success", r["evidence_meaning"]["ok"])

    def test_P08_negative_exit_code_retained(self):
        e = Env({**GOOD, "exit.json": '{"exit_code": -9, "duration_seconds": 5}'})
        self.assertEqual(e.run()["evidence"]["fields"]["evidenced_exit"]["value"], {"exit_code": -9})


# ------------------------------------------------------------------ deep JSON / DoS
class DosTests(unittest.TestCase):
    def test_P09_deep_and_wide_json_handled_fresh_and_recover(self):
        for depth in (41, 100, 950, 1000, 1500, 5000, 30000):
            for fname, mk in [("exit.json", lambda d: '{"exit_code":0,"x":' + "[" * d + "]" * d + "}"),
                              ("post.json", lambda d: '{"criteria":' + "[" * d + "]" * d + "}"),
                              ("exit.json", lambda d: "[" * d + "]" * d)]:
                e = Env({**GOOD, fname: mk(depth)})
                try:
                    r = e.run()
                except RecursionError:
                    self.fail(f"RecursionError at depth {depth} in {fname}")
                self.assertFalse(r["ok"], (depth, fname))
        wide = '{"exit_code":0,"duration_seconds":1,' + ",".join(f'"k{i}":{i}' for i in range(20000)) + "}"
        e = Env({**GOOD, "exit.json": wide}, max_bytes=1_000_000)
        self.assertFalse(e.run()["ok"])  # unexpected_fields rejection, no crash

    def test_P09b_legit_shallow_nesting_still_parses(self):
        e = Env({**GOOD, "post.json": json.dumps({"criteria": [{"id": "c", "met": True}], "numerical_fit": {"metric": "m", "value": 1}})})
        self.assertTrue(e.run()["ok"])

    def test_M04_quadratic_regex_on_private_key_marker_without_end(self):
        """redact_text() is quadratic on repeated '-----BEGIN ... PRIVATE KEY-----' with no END marker.
        read_artifact redacts the full body (<= 5 MiB cap) after the read; the read timeout does not cover it."""
        text = "-----BEGIN PRIVATE KEY-----\n" * (80000 // 28)
        t0 = time.perf_counter()
        redact_text(text)
        dt = time.perf_counter() - t0
        self.assertLess(dt, 0.5, f"redact_text took {dt:.2f}s on 80 KB (quadratic; 1 MiB would be ~minutes, 5 MiB ~an hour)")

    def test_M04b_end_to_end_run_blocked_by_hostile_log_size_scaling(self):
        sizes = [20000, 40000]
        times = []
        for n in sizes:
            e = Env({**GOOD, "solver.log": "-----BEGIN PRIVATE KEY-----\n" * (n // 28) + "End\n"})
            t0 = time.perf_counter()
            e.run()
            times.append(time.perf_counter() - t0)
        self.assertLess(times[1] / max(times[0], 1e-6), 3.0, f"time doubled input -> x{times[1] / times[0]:.1f}")


# ------------------------------------------------------------------ state overlap / symlink denial
class StateTests(unittest.TestCase):
    def test_P10_state_overlap_writes_nothing(self):
        for variant in ("equal", "inside", "ancestor"):
            e = Env()
            target = {"equal": e.case, "inside": e.case / "st", "ancestor": e.base}[variant]
            before_tmp = snapshot(e.tmp)
            run_request(e.bound, validate_spec(spec_doc()), target, now=NOW)
            self.assertEqual(snapshot(e.tmp), before_tmp, variant)
        # nothing in system temp either
        self.assertEqual([p for p in Path(tempfile_dir()).glob("shadowclone-state-*")], [])

    def test_P10b_state_overlap_via_symlinked_state_path(self):
        e = Env()
        link = e.tmp / "statelink"
        os.symlink(e.case, link)
        before = snapshot(e.case)
        try:
            run_request(e.bound, validate_spec(spec_doc()), link, now=NOW)
        except Exception:
            pass
        self.assertEqual(snapshot(e.case), before)

    def test_M05_state_overlap_reports_ok_true_exit_zero(self):
        """_assess_without_persistence computes ok/status before appending the state_overlap error."""
        e = Env()
        res = run_request(e.bound, validate_spec(spec_doc()), e.case, now=NOW)
        self.assertIn("state_overlap", [x["code"] for x in res["errors"]])
        self.assertIsNone(res["export"])
        self.assertFalse(res["ok"], f"ok={res['ok']} run.status={res['run']['status']} with a state_overlap error and nothing persisted")

    def test_M05b_cli_exit_on_state_overlap(self):
        e = Env()
        cfgp, specp = e.tmp / "c.json", e.tmp / "s.json"
        w(cfgp, json.dumps(cfg_doc("case")))
        w(specp, json.dumps(spec_doc()))
        out = StringIO()
        with patch("sys.stdout", out):
            code = cli_main(["run", "--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e.case), "--base", str(e.base)])
        self.assertNotEqual(code, 0, f"CLI exit {code} though nothing was persisted ({json.loads(out.getvalue())['errors'][-1]['code']})")

    def test_P11_deny_with_dangling_symlink_journal_creates_nothing(self):
        e = Env()
        e.state.mkdir()
        target = e.tmp / "created_outside.txt"
        os.symlink(target, e.state / JF)
        e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(target.exists())

    def test_P11b_deny_with_symlink_to_existing_file_not_modified(self):
        e = Env()
        e.state.mkdir()
        victim = e.tmp / "victim.txt"
        victim.write_text("V")
        os.symlink(victim, e.state / JF)
        e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertEqual(victim.read_text(), "V")

    def test_M06_deny_with_directory_named_journal_raises_unstructured(self):
        e = Env()
        e.state.mkdir()
        (e.state / JF).mkdir()
        try:
            r = e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        except Exception as exc:  # noqa: BLE001
            self.fail(f"{type(exc).__name__} escaped (expected structured result or StateError)")
        self.assertFalse(r["ok"])

    def test_L04_deny_path_still_touches_state_dir(self):
        """A denied journal write must not create journal.jsonl.

        The original probe asserted the empty file was created:
            self.assertTrue((e.state / JF).exists())
            self.assertEqual((e.state / JF).stat().st_size, 0)
        That side effect must not hold. The locked F08 and V08b assertions still
        require the empty file; they are not edited, and they fail on this rule.
        """
        e = Env()
        res = e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        created = (e.state / JF).exists()
        self.assertFalse(created, "original assertion: deny created an empty journal.jsonl")
        self.assertFalse(res["ok"])
        self.assertNotEqual(res["run"]["status"], "completed")
        self.assertFalse((e.state / "runs").exists())


def tempfile_dir() -> str:
    import tempfile
    return tempfile.gettempdir()


# ------------------------------------------------------------------ redaction / paths / export hashes
class RedactionAndExportTests(unittest.TestCase):
    SHAPES = ["token=abcDEF123456", "secret = s3cr3t-value", "xoxb-1234-5678-abcdefghij",
              "ghp_1234567890abcdefghijklmnopqrstuvwxyz12", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig12345",
              '"client_secret": "zzz-client"', "Authorization: Basic dXNlcjpwYXNz", "passwd=letmein",
              "password: hunter2", "AKIAIOSFODNN7EXAMPLE", "api-key: k-12345", "Authorization: Bearer abc123"]

    def test_P12_declared_shapes_redacted_everywhere(self):
        e = Env({**GOOD, "post.json": json.dumps({"criteria": [{"id": s, "met": True} for s in self.SHAPES]})})
        res = e.run()
        blob = e.state_text() + e.export_text() + json.dumps(res)
        for s in self.SHAPES:
            core = s.split("=")[-1].split(": ")[-1].strip('" ')
            self.assertNotIn(core, blob, s)

    def test_P13_secret_path_not_in_errors_journal_exports(self):
        e = Env({})
        res = e.run(spec_doc(artifacts=[{"node_id": "fx", "path": f"{SECRET}.txt", "role": "supervisor_status"}], required=[]))
        self.assertNotIn(SECRET, json.dumps(res) + e.state_text() + e.export_text())

    def test_M07_other_spec_supplied_strings_unredacted(self):
        """spec_id and node_id regexes admit 'sk-test-...'; they are echoed unredacted."""
        e = Env()
        spec = spec_doc(spec_id="sk-test-abc123xyz",
                        artifacts=[{"node_id": "sk-test-NODE123", "path": "status.txt", "role": "supervisor_status"}], required=[])
        res = e.run(spec)
        blob = json.dumps(res) + e.state_text() + e.export_text()
        self.assertNotIn("sk-test-abc123xyz", blob)
        self.assertNotIn("sk-test-NODE123", blob)

    def test_M08_multiline_redaction_can_swallow_following_log_line(self):
        """`\\bsecret\\s*[:=]\\s*\\S+` lets \\s* span newlines: 'token:\\nEnd' redacts the End marker."""
        e = Env({**GOOD, "solver.log": "step 1\nreport token:\nEnd\n"})
        r = e.run()
        end = r["evidence"]["fields"]["end_marker_observation"]["value"]
        self.assertTrue(end and end["observed"], f"End marker erased by redaction; end={end} completeness={r['evidence']['completeness']['status']}")

    def test_P14_manifest_hashes_match_and_tamper_repaired(self):
        import hashlib
        e = Env()
        r = e.run()
        d = e.state / "runs" / r["run"]["runId"]
        m = json.loads((d / "manifest.json").read_text())
        # Original expected set omitted journal.jsonl. The corrected map hashes it
        # with the export files. manifest.json stays out of the map.
        self.assertEqual(
            set(m["sha256"]),
            {"transcript", "events.jsonl", "approvals.jsonl", "escalations.jsonl", "evidence.json", "journal.jsonl"},
        )
        self.assertNotIn("manifest.json", m["sha256"])
        for name, digest in m["sha256"].items():
            path = (e.state / name) if name == "journal.jsonl" else (d / name)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, name)
        (d / "evidence.json").write_text("{}")
        (d / "manifest.json").write_text("{}")
        (d / "events.jsonl").write_text("X")
        r2 = e.run()
        self.assertTrue(r2["duplicate"])
        m2 = json.loads((d / "manifest.json").read_text())
        for name, digest in m2["sha256"].items():
            path = (e.state / name) if name == "journal.jsonl" else (d / name)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest, name)
        self.assertNotEqual((d / "events.jsonl").read_text(), "X")
        self.assertEqual(json.loads((d / "evidence.json").read_text())["spec_id"], "adv-1")

    def test_M09_duplicate_replay_rewrites_evidence_with_lossy_end_line_number(self):
        """journal_text() reduces solver.log to 'End\\n'; re-derivation on the first duplicate then disagrees with the stored
        evidence (End line_number 2 vs 1) and _rebuilt() replaces both the returned evidence and the exported files."""
        e = Env()
        first = e.run()
        d = e.state / "runs" / first["run"]["runId"]
        before = (d / "evidence.json").read_text()
        second = e.run()
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["evidence"]["fields"]["end_marker_observation"]["value"],
                         first["evidence"]["fields"]["end_marker_observation"]["value"],
                         "duplicate replay changed recorded End line_number (2 -> 1)")
        self.assertEqual((d / "evidence.json").read_text(), before, "exported evidence.json silently rewritten on replay")

    def test_L05_manifest_does_not_hash_itself_or_the_journal(self):
        """journal.jsonl is hashed with the export files. manifest.json is not.

        The original probe asserted both were absent:
            self.assertNotIn("manifest.json", m["sha256"])
            self.assertNotIn("journal.jsonl", m["sha256"])
        The journal half of that assertion was the gap. A digest of manifest.json
        cannot live inside the bytes it hashes, so it is the sibling manifest.sha256.
        """
        import hashlib
        e = Env()
        r = e.run()
        d = e.state / "runs" / r["run"]["runId"]
        m = json.loads((d / "manifest.json").read_text())
        self.assertNotIn("manifest.json", m["sha256"])
        self.assertIn("journal.jsonl", m["sha256"])
        self.assertFalse("journal.jsonl" not in m["sha256"], "original assertion: journal digest was missing")
        side = (d / "manifest.sha256").read_text().strip()
        self.assertEqual(side, hashlib.sha256((d / "manifest.json").read_bytes()).hexdigest())
        self.assertNotIn(side, (d / "manifest.json").read_text())

    def test_P15_existing_test_nonvacuous_goal_redaction(self):
        e = Env()
        r = e.run(spec_doc(goal=f"collect {SECRET}"))
        self.assertIn("[REDACTED:secret]", r["escalation"]["goal"])
        self.assertNotIn(SECRET, e.export_text())


# ------------------------------------------------------------------ F10 impact + boundaries
class ApprovalRowImpactTests(unittest.TestCase):
    def test_L06_allow_once_rows_do_not_gate_or_authorize_anything(self):
        """F10 stays a failing original assertion. Impact test: rows are inert records in this milestone."""
        e = Env()
        r = e.run()
        self.assertTrue(all(a["decidedBy"] == "policy" for a in r["approvals"]))
        self.assertTrue(all(a["status"] == "observed" for a in r["approvals"]))
        self.assertFalse(any(a["status"] == "allow-once" or a["decidedBy"] == "person" for a in r["approvals"]))
        self.assertTrue(all(v is None for v in r["decisions"].values()))
        self.assertIsNone(r["evidence"]["physical_acceptance"])
        # a forged approvals row cannot add a person or a new tool through _authentic
        forged = json.loads(json.dumps(r))
        forged["approvals"].append({"toolId": "shell", "status": "allow-once", "decidedBy": "policy", "summary": "x"})
        forged["approvals"].append({"toolId": "read_artifact", "status": "allow-once", "decidedBy": "person", "summary": "x"})
        self.assertFalse(pl._authentic(forged, validate_spec(spec_doc()), r["run"]["runId"]))
        # Original assertion required the schema to offer a person grant:
        #   self.assertIn("person", schema["properties"]["decidedBy"]["enum"])
        # The corrected schema does not list person or allow-once.
        schema = json.loads((Path(os.environ.get("SHADOWCLONE_SRC", ".")) / "schemas" / "approval.v1.json").read_text())
        self.assertNotIn("person", schema["properties"]["decidedBy"]["enum"])
        self.assertNotIn("allow-once", schema["properties"]["status"]["enum"])
        self.assertIn("observed", schema["properties"]["status"]["enum"])

    def test_CTRL_disabled_capabilities_still_fail_closed(self):
        from shadowclone.surface import decide_tool
        for t in ["shell", "url_fetch", "model_call", "note_writer", "remote_transport", "unknown"]:
            self.assertFalse(decide_tool(t, [{"toolId": t, "status": "allow-once"}])[2], t)
        for flag in ["live_calls_enabled", "note_writer_enabled", "shell_enabled", "url_fetch_enabled"]:
            c = cfg_doc()
            c[flag] = True
            with self.assertRaises(Exception):
                validate_config(c)

    def test_CTRL_no_write_outside_state_dir_and_no_network(self):
        e = Env()
        before = snapshot(e.base)
        with patch("socket.socket.connect", side_effect=AssertionError("net")), patch("os.system", side_effect=AssertionError("exec")):
            e.run()
        self.assertEqual(snapshot(e.base), before)

    def test_CTRL_prior_path_controls_hold(self):
        e = Env()
        outside = e.tmp / "o.txt"
        w(outside, "OUT")
        os.link(outside, e.case / "hl.txt")
        self.assertEqual(A.read(e, "hl.txt")["code"], "hardlink")
        os.symlink(outside, e.case / "sl.txt")
        self.assertFalse(A.read(e, "sl.txt")["ok"])
        self.assertFalse(A.read(e, "../o.txt")["ok"])


if __name__ == "__main__":
    unittest.main()
