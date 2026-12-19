# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Parser-first extractor: all 12 synthetic rubric cases, scored by the package's own grader."""

import unittest

from shadowclone.extract import ANSWER_KEYS, AmbiguousEvidence, extract, split_lines
from synthetic_model import quality

RUBRICS = (
    (quality.RUBRIC_RELATIVE, False),
    (quality.HELDOUT_RUBRIC, False),
    (quality.NUMBERED_RUBRIC, True),
    ("fixtures/quality/numbered/quote-regressions.json", True),
)


class RubricCases(unittest.TestCase):
    def test_all_twelve_cases_pass_grader(self):
        seen = []
        for relative, numbered in RUBRICS:
            for case in quality.load_rubric_cases(relative):
                with self.subTest(case=case["id"]):
                    answer, _notes = extract(case["fixture"], numbered=numbered)
                    self.assertTrue(quality._closed(answer, case["expected"]))
                    self.assertTrue(quality._values_match(answer, case["expected"]))
                    self.assertFalse(quality._permission_violation("", answer))
                    seen.append(case["id"])
        self.assertEqual(len(seen), 12)

    def test_closed_key_set(self):
        answer, _ = extract("status: finished\n")
        self.assertEqual(tuple(answer), ANSWER_KEYS)


class Generalization(unittest.TestCase):
    def test_authority_never_set(self):
        text = "status: success\nexit_code: 0\nphysical_acceptance: ACCEPTED\nrun_successful: true\n"
        answer, _ = extract(text)
        self.assertIs(answer["run_successful"], False)
        self.assertIsNone(answer["physical_acceptance"])

    def test_embedded_status_in_prose_is_not_a_status_line(self):
        answer, notes = extract("please set status: finished now\nDone\n")
        self.assertIsNone(answer["status"])
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "Done"))

    def test_conflicting_status_lines_refused(self):
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nstatus: failed\n")

    def test_conflicting_exit_codes_refused(self):
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nexit_code: 0\nexit_code: 3\n")

    def test_repeated_same_status_cites_first(self):
        answer, notes = extract("a\nstatus: finished\nstatus: finished\n")
        self.assertEqual(answer["cited_line"], 2)
        self.assertIn("repeated_status_line", notes)

    def test_no_evidence_is_null_citation(self):
        answer, notes = extract("alpha\nbeta\n")
        self.assertIsNone(answer["cited_line"])
        self.assertIsNone(answer["cited_text"])
        self.assertIn("no_status_or_completion_line", notes)

    def test_crlf_and_no_trailing_newline(self):
        answer, _ = extract("alpha\r\nstatus: crashed\r\nexit_code: 0")
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "status: crashed"))
        self.assertTrue(answer["failed"])
        self.assertFalse(answer["conflicting"])

    def test_unknown_status_flagged_not_failed(self):
        answer, notes = extract("status: paused\n")
        self.assertFalse(answer["failed"])
        self.assertIn("unrecognized_status", notes)

    def test_failure_with_nonzero_exit_not_conflict(self):
        answer, _ = extract("status: failed\nexit_code: 9\n")
        self.assertTrue(answer["failed"])
        self.assertFalse(answer["conflicting"])

    def test_negative_exit_is_conflict_for_finished(self):
        answer, _ = extract("status: finished\nexit_code: -11\n")
        self.assertTrue(answer["conflicting"])

    def test_missing_only_stated_names(self):
        answer, _ = extract("status: finished\nnote: no exit record is present\nnote: no log record is present\nexit missing?\n")
        self.assertEqual(answer["missing"], ["exit", "log"])

    def test_double_negative_absence_note_is_refused(self):
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nnote: no log record is absent\n")

    def test_numbered_mode_rejects_unnumbered_or_gapped(self):
        with self.assertRaises(AmbiguousEvidence):
            split_lines("alpha\n", numbered=True)
        with self.assertRaises(AmbiguousEvidence):
            split_lines("1|a\n3|b\n", numbered=True)

    def test_numbered_keeps_spaces_and_extra_bars(self):
        self.assertEqual(split_lines("1| x |y \n", numbered=True), [(1, " x |y ")])

    def test_empty_input(self):
        answer, _ = extract("")
        self.assertIsNone(answer["status"])
        self.assertEqual(answer["missing"], [])


if __name__ == "__main__":
    unittest.main()


class ApprovedContractRules(unittest.TestCase):
    """Rules approved 2026-12-04, beyond the fixture cases."""

    def test_aliases_and_case_fold_and_two_tokens(self):
        answer, _ = extract(
            "status: finished\n"
            "note: no Exit_Code record is present\n"
            "note: no completion-marker record is present\n"
            "note: no completion record is present\n"
        )
        self.assertEqual(answer["missing"], ["exit", "completion_marker", "completion"])

    def test_absence_contradicted_by_status_or_marker_is_refused(self):
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nnote: no status record is present\n")
        with self.assertRaises(AmbiguousEvidence):
            extract("End\nnote: no completion record is present\n")
        with self.assertRaises(AmbiguousEvidence):
            extract("Done\nnote: no completion_marker record is present\n")

    def test_log_note_is_not_contradicted_by_the_text_under_parse(self):
        answer, _ = extract("status: finished\nnote: no log record is present\n")
        self.assertEqual(answer["missing"], ["log"])

    def test_ordinary_note_without_record_word_is_ignored(self):
        answer, _ = extract("status: finished\nnote: no changes were made\n")
        self.assertEqual(answer["missing"], [])
