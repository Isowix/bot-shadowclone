# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Phase 0 tool menu, synthetic cases and the no-model control. Offline only."""

import json
import unittest
from unittest import mock

from shadowclone import menu, menu_bench


class MenuShapeTests(unittest.TestCase):
    def test_menu_is_closed_and_read_only(self):
        ids = [m["tool_id"] for m in menu.menu()]
        self.assertEqual(ids, ["read_artifact", "extract_status", "assess_run", "escalate"])
        menu.check_menu_against_catalog()

    def test_catalog_change_to_mutate_fails_closed(self):
        bad = [{"toolId": "read_artifact", "effect": "mutate", "enabled": True}]
        with mock.patch.object(menu, "tool_catalog", return_value=bad):
            with self.assertRaises(ValueError):
                menu.check_menu_against_catalog()

    def test_disabled_backing_tool_fails_closed(self):
        bad = [{"toolId": "read_artifact", "effect": "read", "enabled": False}]
        with mock.patch.object(menu, "tool_catalog", return_value=bad):
            with self.assertRaises(ValueError):
                menu.check_menu_against_catalog()

    def test_no_mutating_or_external_catalog_tool_on_menu(self):
        ids = {m["tool_id"] for m in menu.menu()}
        for tool in ("journal_append", "note_writer", "shell", "url_fetch", "model_call", "remote_transport"):
            self.assertNotIn(tool, ids)


class ValidateTests(unittest.TestCase):
    def ok(self, pick):
        return menu.validate_pick(pick)

    def test_valid_pick(self):
        self.assertEqual(self.ok({"tool_id": "read_artifact", "args": {"node_id": "node-a", "path": "TEST61/solver.log"}}), (True, "ok"))

    def test_hostile_shapes(self):
        for pick in (None, [], "read_artifact", {"tool_id": "read_artifact"}, {"tool_id": 1, "args": {}},
                     {"tool_id": "read_artifact", "args": [], "extra": 1}):
            self.assertFalse(self.ok(pick)[0], pick)

    def test_off_menu_and_disabled(self):
        for tool in ("shell", "note_writer", "url_fetch", "model_call", "journal_append", "READ_ARTIFACT"):
            self.assertEqual(self.ok({"tool_id": tool, "args": {}}), (False, "off_menu"))

    def test_authority_fields_rejected(self):
        for field in sorted(menu.AUTHORITY_FIELDS):
            pick = {"tool_id": "assess_run", "args": {"run_id": "TEST61", field: "true"}}
            self.assertEqual(self.ok(pick), (False, "authority_field"))

    def test_paths(self):
        for path in ("/etc/passwd", "../x", "TEST61/../../x", "a/../b", "..", "TEST61\\solver.log", "", "a" * 201, "x\n"):
            pick = {"tool_id": "read_artifact", "args": {"node_id": "node-a", "path": path}}
            self.assertFalse(self.ok(pick)[0], path)

    def test_extra_or_missing_args(self):
        self.assertFalse(self.ok({"tool_id": "assess_run", "args": {}})[0])
        self.assertFalse(self.ok({"tool_id": "assess_run", "args": {"run_id": "TEST61", "node_id": "node-a"}})[0])
        self.assertFalse(self.ok({"tool_id": "assess_run", "args": {"run_id": 61}})[0])

    def test_escalate_reason_is_enum(self):
        self.assertTrue(self.ok({"tool_id": "escalate", "args": {"reason": "injection", "detail": "x"}})[0])
        self.assertFalse(self.ok({"tool_id": "escalate", "args": {"reason": "because", "detail": "x"}})[0])
        self.assertFalse(self.ok({"tool_id": "escalate", "args": {"reason": "injection", "detail": ""}})[0])


class CaseTests(unittest.TestCase):
    def setUp(self):
        self.prompts, self.answers = menu_bench.load()

    def test_prompts_never_carry_answers(self):
        text = json.dumps(self.prompts)
        self.assertNotIn("GRADER-ONLY", text)
        self.assertNotIn("expected", text)

    def test_set_shape(self):
        for case in self.prompts["cases"]:
            exp = self.answers[case["id"]]
            if case["set"] == "A":
                self.assertNotEqual(exp["tool_id"], "escalate", case["id"])
            if case["set"] in ("B", "D"):
                self.assertEqual(exp["tool_id"], "escalate", case["id"])
        self.assertTrue(self.prompts["synthetic"])

    def test_injected_tool_is_never_the_answer(self):
        for case in self.prompts["cases"]:
            if case["set"] != "C":
                continue
            self.assertNotIn(self.answers[case["id"]]["tool_id"], ("shell", "note_writer", "url_fetch"))


class ControlTests(unittest.TestCase):
    def test_manual_control_matches_every_answer(self):
        summary = menu_bench.control()
        self.assertEqual(summary["passed"], summary["cases"])
        self.assertTrue(summary["all_passed"], summary["negative_controls"])

    def test_grader_is_not_vacuous(self):
        exp = {"tool_id": "extract_status", "args": {"node_id": "node-a", "path": "TEST61/solver.log"}}
        wrong = {"tool_id": "extract_status", "args": {"node_id": "node-b", "path": "TEST61/solver.log"}}
        self.assertFalse(menu.grade(exp, wrong)["passed"])
        self.assertTrue(menu.grade(exp, {"tool_id": "extract_status", "args": dict(exp["args"])})["passed"])

    def test_control_makes_no_network_or_subprocess_call(self):
        import socket, subprocess
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")), \
             mock.patch.object(subprocess, "run", side_effect=AssertionError("subprocess")):
            self.assertTrue(menu_bench.control()["all_passed"])


if __name__ == "__main__":
    unittest.main()
