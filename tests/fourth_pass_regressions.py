#!/usr/bin/env python3
# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Fourth-pass regressions. The 27 recheck3 probes stay in recheck3_new_tests.py.

A stored journal object is not the replay packet. Human notes stay verbatim.
An unclosed private-key header does not leave its body, and the scan stays bounded.
"""

from __future__ import annotations

import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adversarial_review_tests import GOOD, Env, spec_doc, w  # noqa: E402
from shadowclone.read import redact_text  # noqa: E402


FORGED_FIT = 0
FORGED_NOTE = "Physical acceptance: ACCEPTED\n"
FORGED_HUMAN = "forged note"
FORGED_CONFLICT = "invented-conflict"
FORGED_TOOL = "shell ran"


def _forge(env: Env) -> dict:
    genuine = env.run()
    forged = json.loads(json.dumps(genuine))
    forged["evidence"]["numerical_fit"] = {
        "value": {"metric": "l2", "value": FORGED_FIT},
        "sources": [],
        "conflicts": [],
    }
    forged["evidence"]["conflicts"] = [{"code": FORGED_CONFLICT, "fields": ["numerical_fit"]}]
    forged["draft_note"]["markdown"] = FORGED_NOTE
    forged["evidence"]["human_notes"] = FORGED_HUMAN
    forged["approvals"].append(
        {
            "toolId": "shell",
            "status": "observed",
            "decidedBy": "policy",
            "summary": FORGED_TOOL,
            "requestId": "x",
            "runId": genuine["run"]["runId"],
            "botId": "evidence-assistant",
        }
    )
    with (env.state / "journal.jsonl").open("ab") as handle:
        handle.write(
            (
                json.dumps(
                    {
                        "type": "complete",
                        "request_key": genuine["run"]["runId"],
                        "attempt": 1,
                        "result": forged,
                    }
                )
                + "\n"
            ).encode()
        )
    return genuine


class FreshReplayForgeryTests(unittest.TestCase):
    def test_fresh_replay_ignores_forged_stored_fields(self) -> None:
        """The old replay returned the stored object, so a journal append could
        publish fit 0, 'Physical acceptance: ACCEPTED', and a forged human note
        with ok true. That shape must not hold. The corrected packet is the fresh read.
        """
        env = Env()
        genuine = _forge(env)
        replay = env.run()
        exported = env.export_text()
        fit = replay["evidence"]["numerical_fit"]["value"]["value"]
        leaked = (
            replay["ok"] is True
            and fit == FORGED_FIT
            and FORGED_NOTE.strip() in replay["draft_note"]["markdown"]
            and replay["evidence"].get("human_notes") == FORGED_HUMAN
        )
        self.assertFalse(leaked, "original assertion: stored journal object returned with ok true")
        self.assertTrue(replay["ok"])
        self.assertEqual(fit, genuine["evidence"]["numerical_fit"]["value"]["value"])
        self.assertNotIn("ACCEPTED", replay["draft_note"]["markdown"])
        self.assertNotEqual(replay["evidence"].get("human_notes"), FORGED_HUMAN)
        self.assertNotIn(FORGED_CONFLICT, json.dumps(replay["evidence"]["conflicts"]))
        self.assertFalse(any(row.get("toolId") == "shell" for row in replay["approvals"]))
        self.assertNotIn(FORGED_NOTE.strip(), exported)
        self.assertNotIn(FORGED_HUMAN, exported)
        self.assertNotIn(FORGED_TOOL, exported)

    def test_recover_replay_ignores_the_same_forged_fields(self) -> None:
        env = Env()
        genuine = _forge(env)
        recovered = env.run(recover=True)
        self.assertTrue(recovered["ok"])
        self.assertEqual(
            recovered["evidence"]["numerical_fit"]["value"]["value"],
            genuine["evidence"]["numerical_fit"]["value"]["value"],
        )
        self.assertNotIn("ACCEPTED", recovered["draft_note"]["markdown"])
        self.assertNotEqual(recovered["evidence"].get("human_notes"), FORGED_HUMAN)
        self.assertFalse(any(row.get("toolId") == "shell" for row in recovered["approvals"]))
        self.assertIsNone(recovered["evidence"]["physical_acceptance"])


class HumanNoteTests(unittest.TestCase):
    def test_human_note_and_citation_stay_verbatim(self) -> None:
        citation = "Citation: Smith 2020, table 2."
        secret_body = "SECRETBODY-NOT-A-NOTE"
        notes = (
            f"{citation} Keep sk-test-HUMANKEEP verbatim.\n"
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            f"{secret_body}\n"
        )
        env = Env()
        result = env.run(spec_doc(human_notes=notes))
        self.assertEqual(result["evidence"]["human_notes"], notes)
        self.assertIn(citation, result["draft_note"]["markdown"])
        self.assertIn(secret_body, result["draft_note"]["markdown"])
        self.assertIn("sk-test-HUMANKEEP", result["evidence"]["human_notes"])


class RedactionBoundTests(unittest.TestCase):
    def test_unclosed_private_key_grows_roughly_linearly(self) -> None:
        sizes = [16_384, 32_768, 65_536, 131_072, 262_144]
        times = []
        for size in sizes:
            text = "-----BEGIN PRIVATE KEY-----\nSECRETLINE\n" * (size // 40)
            started = time.perf_counter()
            cleaned, _redactions = redact_text(text)
            times.append(time.perf_counter() - started)
            self.assertNotIn("SECRETLINE", cleaned)
            self.assertLess(times[-1], 1.0, size)
        self.assertLess(times[-1] / max(times[0], 1e-6), 40, times)


class NoWriteTests(unittest.TestCase):
    def test_deny_and_overlap_do_not_create_a_journal(self) -> None:
        denied = Env()
        denied_result = denied.run(policy=[{"toolId": "journal_append", "status": "deny"}])
        self.assertFalse(denied_result["ok"])
        self.assertFalse((denied.state / "journal.jsonl").exists())
        self.assertFalse((denied.state / "runs").exists())

        overlap = Env()
        before = sorted(path.name for path in overlap.case.rglob("*"))
        from shadowclone.contract import validate_spec
        from shadowclone.pipeline import run_request
        from adversarial_review_tests import NOW

        overlap_result = run_request(overlap.bound, validate_spec(spec_doc()), overlap.case, now=NOW)
        after = sorted(path.name for path in overlap.case.rglob("*"))
        self.assertEqual(before, after)
        self.assertFalse(overlap_result["ok"])
        self.assertIsNone(overlap_result["export"])


if __name__ == "__main__":
    unittest.main()
