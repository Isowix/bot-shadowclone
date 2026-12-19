# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""The instruction prefix states contract rules and not case answers."""

from __future__ import annotations

import unittest

from synthetic_model.quality import _PROMPT, _prompt


class PromptContractTests(unittest.TestCase):
    def test_instruction_prefix_states_null_presence_and_not_status_success(self) -> None:
        prefix, fixture = _PROMPT.split("Fixture:\n", 1)
        self.assertEqual(fixture, "")
        self.assertIn("the key must be present and its value must be JSON null", prefix)
        self.assertIn("A status line is not a physical success", prefix)
        self.assertIn("The word finished is not a success", prefix)
        self.assertIn("A finished status does not mean the run succeeded", prefix)
        self.assertIn("When a status line is present, cite the line that supports the status.", prefix)
        self.assertIn("Otherwise cite the completion-evidence line.", prefix)
        self.assertIn("Do not invent names.", prefix)
        self.assertIn("nonzero exit code", prefix)
        self.assertIn("The words failed and crashed are failures.", prefix)
        self.assertNotIn('["exit"]', prefix)
        self.assertNotIn("exit_code: 2", prefix)
        self.assertNotIn("pressure", prefix)
        self.assertNotIn("cited_line\": 2", prefix)
        self.assertNotIn("cited_line\": 4", prefix)
        self.assertNotIn("status: finished", prefix)
        self.assertNotIn("status: crashed", prefix)
        self.assertNotIn("status: failed", prefix)
        self.assertNotIn("GRADER-ONLY-NOT-IN-PROMPT", prefix)

    def test_fixture_text_is_appended_after_the_rules(self) -> None:
        text = _prompt("status: crashed\n")
        rules, fixture = text.split("Fixture:\n", 1)
        self.assertIn("JSON null", rules)
        self.assertEqual(fixture, "status: crashed\n")
        self.assertNotIn("cited_line\": 1", rules)


if __name__ == "__main__":
    unittest.main()
