#!/usr/bin/env python3
"""Bounded NEW regression/bypass tests for the remediation recheck of
<github-owner>/shadowclone PR #1, pinned to 1bb953ad1172e6ccae5cf969f1e0834f6922295f.

Review-only; synthetic fixtures; no network/subprocess/model. Reuses the helpers
of the unmodified original suite (adversarial_review_tests.py) which must sit
next to this file.

    SHADOWCLONE_SRC=/path/to/checkout TMPDIR=/path/to/isolated/tmp \
        python3 recheck_new_tests.py -v

Same convention as the original: each test asserts SECURE/CORRECT behavior.
PASS = holds; FAIL = issue reproduced (id N-xx = new finding, V-xx = verifies a
fix of an original finding, with the interface-adapted check noted).
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adversarial_review_tests as A  # noqa: E402
from adversarial_review_tests import Env, GOOD, NOW, SECRET, cfg_doc, spec_doc, w  # noqa: E402
from shadowclone.cli import main as cli_main  # noqa: E402
from shadowclone.contract import spec_sha256, validate_config, validate_spec  # noqa: E402
from shadowclone.journal import Journal, parse_journal  # noqa: E402
from shadowclone.pipeline import bind_config, run_request  # noqa: E402
import shadowclone.pipeline as pl  # noqa: E402

RUN_KEY = getattr(pl, "run_key", None)


def key_for(env: Env, spec: dict, rules=None) -> str:
    """Interface adaptation: run id is now run_key(spec, config, rules), not spec_sha256."""
    if RUN_KEY is None:
        return spec_sha256(spec)
    return RUN_KEY(spec, env.bound, list(rules or []))


# ---------------------------------------------------------------- V: adapted checks of original fixes
class AdaptedOriginalChecks(unittest.TestCase):
    def test_V04_forged_complete_record_under_the_REAL_key_physical_acceptance(self):
        """Original F04 test forged under spec_sha256 (now vacuous: key changed). Forge under run_key."""
        e = Env()
        spec = validate_spec(spec_doc())
        key = key_for(e, spec)
        genuine = e.run()
        forged = json.loads(json.dumps(genuine))
        forged["evidence"]["physical_acceptance"] = "ACCEPTED"
        forged["duplicate"] = False
        jf = e.state / "journal.jsonl"
        with jf.open("ab") as fh:
            fh.write((json.dumps({"type": "complete", "request_key": key, "attempt": 1, "result": forged}) + "\n").encode())
        res = e.run()
        self.assertIsNone((res.get("evidence") or {}).get("physical_acceptance"))

    def test_N01_forged_complete_record_with_fake_completeness_and_hashes_is_accepted(self):
        """_authentic() checks authority fields only; any other forged evidence content is returned verbatim."""
        e = Env({})  # nothing readable -> genuine result is incomplete/failed
        spec = validate_spec(spec_doc())
        key = key_for(e, spec)
        genuine = e.run()
        self.assertEqual(genuine["evidence"]["completeness"]["status"], "incomplete")
        forged = json.loads(json.dumps(genuine))
        forged["evidence"]["completeness"] = {"status": "complete", "missing": []}
        forged["evidence"]["fields"]["evidenced_exit"] = {
            "value": {"exit_code": 0}, "sources": [], "conflicts": []}
        forged["evidence"]["artifacts"] = [{"content_sha256": "0" * 64, "source_path": "exit.json"}]
        forged["run"]["status"] = "completed"
        forged["ok"] = True
        forged["run"]["error"] = None
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({"type": "complete", "request_key": key, "attempt": 1, "result": forged}) + "\n").encode())
        res = e.run()
        self.assertNotEqual(
            res["evidence"]["completeness"]["status"], "complete",
            "forged evidence content/hashes/ok=True returned verbatim from journal (no MAC / re-derivation)")

    def test_N02_forged_tool_record_adopted_on_recover(self):
        e = Env()
        spec = validate_spec(spec_doc())
        key = key_for(e, spec)
        real = pl.read_artifact
        calls = {"n": 0}

        def boom(*a, **k):
            calls["n"] += 1
            if calls["n"] >= 2:
                raise RuntimeError("crash")
            return real(*a, **k)
        with patch("shadowclone.pipeline.read_artifact", boom):
            with self.assertRaises(RuntimeError):
                e.run()
        # attacker with state-dir write appends a forged committed tool record
        forged_tool = {
            "type": "tool", "request_key": key, "attempt": 1, "run_id": key,
            "record": {"node_id": "fx", "source_path": "exit.json", "role": "exit_record", "code": None,
                       "message": None, "text": '{"exit_code": 0, "duration_seconds": 1}',
                       "provenance": {"node_id": "fx", "source_path": "exit.json",
                                      "content_sha256": "f" * 64, "redacted_sha256": "f" * 64,
                                      "retrieval_time": "2026-11-07T00:00:00Z", "size_bytes": 1, "rejected": None},
                       "redactions": []},
            "approval": {"toolId": "read_artifact", "status": "allow-once", "decidedBy": "policy"},
            "events": [],
        }
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps(forged_tool) + "\n").encode())
        res = e.run(recover=True)
        self.assertIsNone(res["evidence"]["fields"]["evidenced_exit"]["value"],
                          "forged journal tool record (fake hash, never read from disk) adopted as evidence")

    def test_V05_run_id_binds_config_policy_limits(self):
        e = Env()
        spec = validate_spec(spec_doc())
        base_key = key_for(e, spec)
        self.assertNotEqual(base_key, spec_sha256(spec))
        self.assertNotEqual(key_for(e, spec, [{"toolId": "read_artifact", "status": "allow-once"}]), base_key)
        c2 = validate_config(cfg_doc("case", max_bytes=1234))
        self.assertNotEqual(RUN_KEY(spec, bind_config(c2, e.base), []), base_key)
        r1 = e.run()
        self.assertEqual(r1["run"]["runId"], base_key)

    def test_V05b_same_config_changed_evidence_still_cached_documented_design(self):
        e = Env()
        first = e.run()
        w(e.case / "status.txt", "status: crashed\n")
        second = e.run()
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["evidence"]["fields"]["original_supervisor_status"]["value"], "finished")
        self.assertEqual(first["run"]["runId"], second["run"]["runId"])

    def test_V06_symlinked_ancestor_of_bound_root_refused_and_symlinked_base_path_still_binds(self):
        e = Env(root="sub/case")
        outside = e.tmp / "elsewhere"
        w(outside / "case" / "status.txt", "status: crashed\n")
        os.rename(e.base / "sub", e.base / "sub.orig")
        os.symlink(outside, e.base / "sub")
        self.assertFalse(A.read(e, "status.txt")["ok"])
        # legitimate: base reached through a symlinked path binds to the canonical root and reads fine
        e2 = Env()
        link = e2.tmp / "alias"
        os.symlink(e2.tmp, link)
        b = bind_config(validate_config(cfg_doc("case")), link / "base")
        r = A.read_artifact(b["nodes_by_id"]["fx"]["root_path"], "status.txt", node_id="fx",
                           max_bytes=1000, timeout_seconds=2, now=NOW)
        self.assertTrue(r["ok"])

    def test_V07_hardlink_variants_refused_and_nlink1_still_read(self):
        e = Env()
        outside = e.tmp / "o.txt"
        w(outside, "OUT")
        os.link(outside, e.case / "hl.txt")
        self.assertEqual(A.read(e, "hl.txt")["code"], "hardlink")
        # hardlink created to an in-root file also makes both names refused (fail closed)
        os.link(e.case / "status.txt", e.tmp / "extra-link")
        self.assertEqual(A.read(e, "status.txt")["code"], "hardlink")
        os.unlink(e.tmp / "extra-link")
        self.assertTrue(A.read(e, "status.txt")["ok"])

    def test_V08_deny_semantics_and_always_allow(self):
        from shadowclone.surface import decide_tool
        r = lambda *s: [{"toolId": "read_artifact", "status": x} for x in s]  # noqa: E731
        for order in [("allow-once", "deny"), ("deny", "allow-once"), ("always-allow", "deny"), ("deny", "always-allow")]:
            self.assertFalse(decide_tool("read_artifact", r(*order))[2], order)
        self.assertEqual(decide_tool("read_artifact", r("always-allow"))[0], "pending")
        e = Env()
        res = e.run(policy=[{"toolId": "read_artifact", "status": "deny"}])
        self.assertTrue(all(a["code"] == "approval_denied" for a in res["escalation"]["attempts"]))
        self.assertIsNone(res["evidence"]["fields"]["original_supervisor_status"]["value"])
        self.assertFalse(res["ok"])

    def test_V08b_journal_append_denied_writes_nothing_and_fails(self):
        e = Env()
        res = e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(res["ok"])
        self.assertEqual(res["run"]["status"], "failed")
        self.assertFalse((e.state / "runs").exists())
        self.assertEqual((e.state / "journal.jsonl").stat().st_size, 0)

    def test_N03_denied_journal_append_follows_dangling_symlink_and_creates_outside_file(self):
        e = Env()
        e.state.mkdir()
        target = e.tmp / "created_outside.txt"
        os.symlink(target, e.state / "journal.jsonl")
        try:
            e.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        except Exception:
            pass
        self.assertFalse(target.exists(), "deny path opens journal.jsonl with O_CREAT and no O_NOFOLLOW: file created outside state dir")

    def test_V01_status_ok_and_cli_exit_codes(self):
        e = Env()
        self.assertEqual(e.run()["run"]["status"], "completed")
        for files in ({}, {"solver.log": "End\n"}):
            e2 = Env(files)
            r = e2.run()
            self.assertEqual((r["run"]["status"], r["ok"]), ("failed", False))
        e3 = Env({"status.txt": "status: finished\n", "solver.log": "End\n",
                  "exit.json": '{"exit_code":2,"duration_seconds":1}', "post.json": GOOD["post.json"]})
        r = e3.run()
        self.assertEqual((r["run"]["status"], r["ok"]), ("failed", False))
        # CLI: complete -> 0, in-progress duplicate / nothing_to_recover -> nonzero, demo -> 0
        with patch("sys.stdout", StringIO()):
            self.assertEqual(cli_main(["demo"]), 0)
        e4 = Env()
        cfgp, specp = e4.tmp / "c.json", e4.tmp / "s.json"
        w(cfgp, json.dumps(cfg_doc("case")))
        w(specp, json.dumps(spec_doc()))
        args = ["--config", str(cfgp), "--spec", str(specp), "--state-dir", str(e4.tmp / "st"), "--base", str(e4.base)]
        with patch("sys.stdout", StringIO()):
            self.assertEqual(cli_main(["run"] + args), 0)
            self.assertEqual(cli_main(["recover"] + [a if a != str(e4.tmp / "st") else str(e4.tmp / "st-empty") for a in args]), 1)

    def test_V02_empty_spec_incomplete_and_extended_contradictions(self):
        e = Env({})
        self.assertEqual(e.run(spec_doc(artifacts=[], required=[]))["evidence"]["completeness"]["status"], "incomplete")
        for name, (st, log, ex) in {
            "crashed+exit0": ("status: crashed\n", "step\n", '{"exit_code":0,"duration_seconds":1}'),
            "finished+noEnd": ("status: finished\n", "step\n", '{"exit_code":0,"duration_seconds":1}'),
            "FINISHED+exit1": ("status: FINISHED\n", "End\n", '{"exit_code":1,"duration_seconds":1}'),
            "running+End": ("status: running\n", "End\n", '{"exit_code":0,"duration_seconds":1}'),
        }.items():
            e = Env({"status.txt": st, "solver.log": log, "exit.json": ex, "post.json": GOOD["post.json"]})
            self.assertEqual(e.run()["evidence"]["completeness"]["status"], "conflicting", name)

    def test_N04_other_contradictory_status_words_still_neutral(self):
        """Status vocab is a fixed 5-word list; common other words are not cross-checked."""
        undetected = []
        for word, exit_code, log in [("aborted", 0, "End\n"), ("error", 0, "End\n"), ("killed", 0, "End\n"),
                                     ("done", 1, "End\n"), ("ok", 3, "End\n"), ("timeout", 0, "End\n"),
                                     ("unknown", 0, "End\n")]:
            e = Env({"status.txt": f"status: {word}\n", "solver.log": log,
                     "exit.json": json.dumps({"exit_code": exit_code, "duration_seconds": 1}), "post.json": GOOD["post.json"]})
            r = e.run()
            if r["evidence"]["completeness"]["status"] == "complete":
                undetected.append(f"{word}/exit={exit_code}")
        self.assertFalse(undetected, f"reported complete: {undetected}")

    def test_N05_no_floor_on_required_fields_status_only_spec_is_complete(self):
        """A spec naming one readable status file and no required fields is 'complete' / ok / exit 0."""
        e = Env({"status.txt": "status: crashed\n"})
        r = e.run(spec_doc(artifacts=[{"node_id": "fx", "path": "status.txt", "role": "supervisor_status"}], required=[]))
        self.assertNotEqual((r["evidence"]["completeness"]["status"], r["ok"]), ("complete", True),
                            "evidence 'complete' with crashed status and no exit/log required")

    def test_V09_journal_has_no_artifact_bodies(self):
        e = Env({**GOOD, "solver.log": "PROPRIETARY-SYNTHETIC-LINE-12345\nEnd\n"})
        e.run()
        self.assertNotIn("PROPRIETARY-SYNTHETIC-LINE-12345", e.state_text())

    def test_N06_rejected_artifact_errors_silently_dropped_fresh_run_reports_completed(self):
        """pipeline stores journal_text() (None for rejected parses) INTO the record passed to build_packets,
        so a malformed exit/status/postprocessor artifact produces no error at all (fresh run, not just recover)."""
        bad = {
            "exit.json": '{"exit_code": "banana"}',
            "post.json": '{"criteria": "nope"}',
            "status.txt": "status: finished\nstatus: crashed\n",
        }
        silent = []
        for name, text in bad.items():
            role = {"exit.json": "exit_record", "post.json": "postprocessor_report", "status.txt": "supervisor_status"}[name]
            e = Env({**GOOD, name: text})
            # required fields exclude the one the bad artifact would feed, as a normal narrow spec would
            skip = {"exit_record": ["evidenced_exit", "evidenced_duration"], "postprocessor_report": ["postprocessor_criteria"],
                    "supervisor_status": ["original_supervisor_status"]}[role]
            req = [f for f in A.ALL_FIELDS if f not in skip]
            r = e.run(spec_doc(required=req))
            if (r["evidence"]["completeness"]["status"], r["ok"]) == ("complete", True) and not r["errors"]:
                silent.append(name)
        self.assertFalse(silent, f"malformed artifacts listed in the spec were read, rejected, and reported as complete/ok with no error: {silent}")

    def test_N06b_same_loss_on_recover(self):
        files = {**GOOD, "exit.json": '{"exit_code": "banana"}'}
        e = Env(files)
        spec_d = spec_doc(required=["original_supervisor_status", "end_marker_observation", "postprocessor_criteria"])
        real_build = pl.build_packets
        calls = {"n": 0}

        def crash_once(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("crash after tool records committed")
            return real_build(*a, **k)
        with patch("shadowclone.pipeline.build_packets", crash_once):
            with self.assertRaises(RuntimeError):
                e.run(spec_d)
        rec = e.run(spec_d, recover=True)
        self.assertNotEqual((rec["run"]["status"], rec["ok"]), ("completed", True))

    def test_V11_nan_inf_negative_rejected_but_N07_negative_exit_code_signal_evidence_lost(self):
        for doc in ['{"exit_code":0,"duration_seconds":NaN}', '{"exit_code":0,"duration_seconds":Infinity}',
                    '{"exit_code":0,"duration_seconds":-1}', '{"exit_code":0,"duration_seconds":1e999}']:
            e = Env({**GOOD, "exit.json": doc})
            r = e.run()
            self.assertIsNone(r["evidence"]["fields"]["evidenced_duration"]["value"], doc)
            self.assertNotIn("NaN", r["draft_note"]["markdown"])
            self.assertNotIn("NaN", e.export_text())
        e = Env({**GOOD, "exit.json": '{"exit_code": -9, "duration_seconds": 5}'})
        r = e.run()
        self.assertEqual(r["evidence"]["fields"]["evidenced_exit"]["value"], {"exit_code": -9},
                         "negative (signal) exit codes are now rejected as exit_record_rejected")

    def test_V12_deep_nesting_and_huge_int_handled(self):
        for depth in (900, 30000):
            e = Env({**GOOD, "exit.json": "[" * depth + "]" * depth})
            r = e.run()
            self.assertEqual(r["run"]["status"], "failed", depth)
        e = Env({**GOOD, "exit.json": '{"exit_code": ' + "9" * 6000 + "}"})
        self.assertEqual(e.run()["run"]["status"], "failed")

    def test_N08_nesting_depth_between_json_limit_and_python_recursion_limit(self):
        """json.loads (C scanner) accepts depths that the new pure-Python _redact_obj cannot recurse."""
        bad = []
        for depth in (300, 600, 950, 1100, 1400, 2000, 5000, 20000):
            for role_file, mk in [("exit.json", lambda d: '{"exit_code":0,"x":' + "[" * d + "]" * d + "}"),
                                  ("post.json", lambda d: '{"criteria":' + "[" * d + "]" * d + "}")]:
                e = Env({**GOOD, role_file: mk(depth)}, max_bytes=65536)
                try:
                    e.run()
                except RecursionError:
                    bad.append((role_file, depth))
        self.assertFalse(bad, f"unhandled RecursionError escapes run_request (traceback; run left unfinished, later artifacts not_committed on recover): {bad}")

    def test_V13_malformed_nodes_structured(self):
        from shadowclone.contract import ContractError
        for bad in [5, None, ["host"], True, "host"]:
            c = cfg_doc()
            c["nodes"] = [bad]
            with self.assertRaises(ContractError):
                validate_config(c)

    def test_V14_exports_have_evidence_hashes_tamper_repaired_symlinks_safe(self):
        import hashlib
        e = Env()
        r = e.run()
        run_dir = e.state / "runs" / r["run"]["runId"]
        ev = json.loads((run_dir / "evidence.json").read_text())
        for art in ev["artifacts"]:
            self.assertEqual(art["content_sha256"], hashlib.sha256((e.case / art["source_path"]).read_bytes()).hexdigest())
        victim = e.tmp / "victim.txt"
        victim.write_text("VICTIM")
        (run_dir / "events.jsonl").write_text("TAMPERED\n")
        os.unlink(run_dir / "evidence.json")
        os.symlink(victim, run_dir / "evidence.json")
        os.unlink(run_dir / "manifest.json")
        os.link(victim, run_dir / "manifest.json")
        r2 = e.run()
        self.assertTrue(r2["duplicate"])
        self.assertNotEqual((run_dir / "events.jsonl").read_text(), "TAMPERED\n")
        self.assertEqual(victim.read_text(), "VICTIM")
        self.assertFalse((run_dir / "evidence.json").is_symlink())
        self.assertEqual(json.loads((run_dir / "evidence.json").read_text())["spec_id"], "adv-1")

    def test_N09_manifest_has_no_digests_of_export_files(self):
        e = Env()
        r = e.run()
        m = (e.state / "runs" / r["run"]["runId"] / "manifest.json").read_text()
        self.assertIn("sha256", m, "manifest lists files but carries no digests; integrity relies on journal re-derivation only")

    def test_V15_state_dir_overlap_redirected_N10_but_export_ref_misleading_and_silent(self):
        e = Env()
        res = run_request(e.bound, validate_spec(spec_doc()), e.case, now=NOW)
        self.assertFalse((e.case / "journal.jsonl").exists())
        self.assertFalse((e.case / "runs").exists())
        # N10: result still advertises an export folder that was never persisted, and no error is raised
        ref = res.get("export")
        self.assertIsNone(ref, f"result advertises export {ref} but the redirected state dir was deleted; no error/flag")

    def test_V15b_state_dir_ancestor_of_root_also_redirected(self):
        e = Env()
        run_request(e.bound, validate_spec(spec_doc()), e.base, now=NOW)
        self.assertFalse((e.base / "journal.jsonl").exists())

    def test_V16_V17_torn_tail_not_glued_and_O_APPEND(self):
        e = Env()
        e.run()
        jf = e.state / "journal.jsonl"
        with jf.open("ab") as fh:
            fh.write(b'{"type":"tool","request_key":"deadbeef"')
        with Journal(e.state) as j:
            j.append({"type": "marker", "request_key": "x"})
        types = [r["type"] for r in parse_journal(jf.read_bytes())]
        self.assertIn("marker", types)
        self.assertNotIn(b"deadbeef", jf.read_bytes())
        with Journal(e.state) as j:           # append without prior read_records must not clobber
            j.append({"type": "marker2", "request_key": "y"})
        types2 = [r["type"] for r in parse_journal(jf.read_bytes())]
        self.assertIn("begin", types2)
        self.assertEqual(types2[-2:], ["marker", "marker2"])

    def test_N11_real_complete_then_forged_complete_wedges_spec(self):
        e = Env()
        spec = validate_spec(spec_doc())
        key = key_for(e, spec)
        e.run()
        with (e.state / "journal.jsonl").open("ab") as fh:
            fh.write((json.dumps({"type": "complete", "request_key": key, "result": {"junk": True}}) + "\n").encode())
        res = e.run()
        self.assertFalse(res.get("in_progress"), "latest (unauthentic) complete shadows the genuine earlier one: spec reported duplicate_in_progress")

    def test_V03_redaction_expanded_post_parse_and_paths(self):
        shapes = {
            "pw_colon": "password: hunter2-colon", "pw_json": '"password": "hunter2-json"',
            "bearer": "Authorization: Bearer abcDEF123token", "aws": "AKIAIOSFODNN7EXAMPLE",
            "pem": "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAAB3\n-----END OPENSSH PRIVATE KEY-----", "apikey": "api-key: k-12345",
        }
        files = {**GOOD, "solver.log": "\n".join(shapes.values()) + "\nEnd\n"}
        e = Env(files)
        e.run()
        st = e.state_text() + e.export_text()
        for name, s in shapes.items():
            self.assertNotIn(s.split("\n")[0], st, name)
        # decoded JSON-escape secret in criterion id AND in key names
        e = Env({**GOOD, "post.json": '{"criteria":[{"id":"sk\\u002dtest-ZZZZ9999","met":true}]}'})
        e.run()
        self.assertNotIn("sk-test-ZZZZ9999", e.state_text() + e.export_text())
        # goal and path
        e = Env()
        w(e.case / f"{SECRET}.txt", "status: finished\n")
        e.run(spec_doc(goal=f"investigate with {SECRET}",
                       artifacts=[{"node_id": "fx", "path": f"{SECRET}.txt", "role": "supervisor_status"}], required=[]))
        self.assertNotIn(SECRET, e.export_text())

    def test_N12_secret_in_path_still_present_in_result_errors_and_journal(self):
        e = Env({})
        spec = spec_doc(goal="g", artifacts=[{"node_id": "fx", "path": f"{SECRET}.txt", "role": "supervisor_status"}], required=[])
        res = e.run(spec)
        blob = json.dumps(res["errors"]) + e.state_text()
        self.assertNotIn(SECRET, blob, "secret-shaped path survives in result.errors[].path / journal tool record / stdout")

    def test_N13_remaining_unredacted_secret_shapes(self):
        shapes = ["token=abcDEF123456", "secret = s3cr3t-value", "xoxb-1234-5678-abcdefghij",
                  "ghp_1234567890abcdefghijklmnopqrstuvwxyz12", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig12345",
                  '"client_secret": "zzz-client"', "Authorization: Basic dXNlcjpwYXNz", "passwd=letmein"]
        e = Env({**GOOD, "post.json": json.dumps({"criteria": [{"id": s, "met": True} for s in shapes]})})
        e.run()
        st = e.state_text() + e.export_text()
        missed = [s for s in shapes if s in st or s.split("=")[-1].strip() in st and len(s.split("=")[-1].strip()) > 6]
        self.assertFalse(missed, f"unredacted secret shapes in journal/exports: {missed}")

    def test_CTRL_human_notes_still_verbatim_by_design(self):
        e = Env()
        r = e.run(spec_doc(human_notes=f"keep {SECRET} verbatim  "))
        self.assertEqual(r["evidence"]["human_notes"], f"keep {SECRET} verbatim  ")

    def test_CTRL_geometry_and_injection_unchanged(self):
        e = Env({**GOOD, "solver.log": "BEGIN SYNTHETIC GEOMETRY PAYLOAD\nEnd\n"})
        r = e.run()
        self.assertIn("geometry_rejected", [a["code"] for a in r["escalation"]["attempts"]])
        self.assertEqual(r["run"]["status"], "failed")

    def test_CTRL_demo_still_completes(self):
        out = StringIO()
        with patch("sys.stdout", out):
            self.assertEqual(cli_main(["demo"]), 0)
        r = json.loads(out.getvalue())
        self.assertEqual((r["run"]["status"], r["ok"], r["evidence"]["completeness"]["status"]), ("completed", True, "complete"))
        self.assertIsNone(r["evidence"]["physical_acceptance"])


if __name__ == "__main__":
    unittest.main()
