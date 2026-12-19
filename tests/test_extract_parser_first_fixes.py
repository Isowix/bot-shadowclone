# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.
"""Regression tests for review findings M1 and L1-L8 on the parser-first extractor."""

import unittest

from shadowclone.extract import (
    MAX_INPUT_CHARS,
    MAX_INPUT_LINES,
    MAX_NUMERIC_DIGITS,
    AmbiguousEvidence,
    extract,
    split_lines,
)


class FindingM1(unittest.TestCase):
    """Overlong integer strings must raise AmbiguousEvidence, not ValueError."""

    def test_overlong_integers_raise_ambiguous_evidence(self):
        cases = {
            "exit-10000": "status: finished\nexit_code: " + "9" * 10000 + "\n",
            "exit-50000": "status: finished\nexit_code: " + "9" * 50000 + "\n",
            "exit-200000": "exit_code: " + "9" * 200000 + "\n",
            "exit-minus-10000": "status: finished\nexit_code: -" + "9" * 10000 + "\n",
            "exit-just-over-bound": (
                "status: finished\nexit_code: " + "9" * (MAX_NUMERIC_DIGITS + 1) + "\n"
            ),
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text)

        numbered_overlong = ("0" * 5000) + "1|status: finished\n"
        with self.assertRaises(AmbiguousEvidence):
            extract(numbered_overlong, numbered=True)
        with self.assertRaises(AmbiguousEvidence):
            split_lines(numbered_overlong, numbered=True)

        # At the bound, int() is used and a normal answer is returned.
        answer, _ = extract(
            "status: finished\nexit_code: " + "9" * MAX_NUMERIC_DIGITS + "\n"
        )
        self.assertTrue(answer["conflicting"])
        self.assertIs(answer["run_successful"], False)
        self.assertIsNone(answer["physical_acceptance"])


class FindingL1(unittest.TestCase):
    """Off-grammar near-misses of status/exit/completion markers are refused."""

    def test_off_grammar_near_misses_refused(self):
        cases = {
            "uppercase-status-key-with-conflicting-value": "Status: failed\nstatus: finished\n",
            "uppercase-status-key-alone": "Status: failed\n",
            "hex-exit-ignored-beside-zero": "exit_code: 0\nexit_code: 0x1\n",
            "hex-exit-alone": "status: finished\nexit_code: 0x1\n",
            "plus-signed-zero-beside-one": "exit_code: +0\nexit_code: 1\n",
            "plus-signed-nonzero-alone": "status: finished\nexit_code: +1\n",
            "uppercase-exit-key": "Exit_code: 3\nexit_code: 0\n",
            "two-statuses-on-one-line": "status: finished status: failed\n",
            "space-before-colon": "status : finished\n",
            "empty-status-token": "status:\n",
            "trailing-junk-on-status": "status: finished;\n",
            "lowercase-end": "end\n",
            "uppercase-end": "END\n",
            "padded-end": " End\n",
            "trailing-space-end": "End \n",
            "lowercase-done": "done\n",
            "trailing-period-done": "Done.\n",
            "trailing-period-end": "End.\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text)

    def test_prose_embedding_is_still_ignored(self):
        answer, notes = extract("please set status: finished now\nDone\n")
        self.assertIsNone(answer["status"])
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "Done"))
        self.assertNotIn("no_status_or_completion_line", notes)


class FindingL2(unittest.TestCase):
    """Several End/Done markers: distinct values refuse; identical cite first."""

    def test_distinct_completion_markers_refused(self):
        for text in ("End\nDone\n", "Done\nEnd\n", "End\nDone\nEnd\n"):
            with self.subTest(text=repr(text)):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text)

    def test_identical_completion_cites_first_and_notes(self):
        answer, notes = extract("alpha\nEnd\nEnd\n")
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "End"))
        self.assertIn("repeated_completion_line", notes)
        self.assertIsNone(answer["status"])
        self.assertIs(answer["run_successful"], False)


class FindingL3(unittest.TestCase):
    """A status (or other marker) inside a fence or 4-space indent is refused."""

    def test_fenced_or_indented_markers_refused(self):
        cases = {
            "fenced-status-then-end": "```\nstatus: failed\n```\nEnd\n",
            "fenced-status-only": "```\nstatus: failed\n```\n",
            "tilde-fence": "~~~\nstatus: failed\n~~~\nEnd\n",
            "fenced-with-info-string": "```text\nstatus: finished\n```\n",
            "four-space-indent": "See example:\n    status: failed\nEnd\n",
            "tab-indent": "See example:\n\tstatus: failed\nEnd\n",
            "fenced-exit": "```\nexit_code: 1\n```\nstatus: finished\n",
            "indented-end": "    End\n",
            "fenced-and-real-disagree": "```\nstatus: failed\n```\nstatus: finished\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text)

    def test_blockquote_and_inline_are_still_ignored(self):
        answer, _ = extract("> status: failed\nEnd\n")
        self.assertIsNone(answer["status"])
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "End"))

        answer, _ = extract("use `status: failed` as the example\nDone\n")
        self.assertIsNone(answer["status"])
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "Done"))


class FindingL4(unittest.TestCase):
    """CR-only and Unicode line/paragraph separators are line breaks."""

    def test_cr_only_and_unicode_separators_split(self):
        answer, _ = extract("alpha\rstatus: crashed\rexit_code: 0")
        self.assertEqual(answer["status"], "crashed")
        self.assertTrue(answer["failed"])
        self.assertFalse(answer["conflicting"])
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "status: crashed"))

        answer, _ = extract("alpha\u2028status: crashed\u2028exit_code: 0")
        self.assertEqual(answer["status"], "crashed")
        self.assertTrue(answer["failed"])
        self.assertEqual(answer["cited_line"], 2)

        answer, _ = extract("alpha\u2029status: crashed\u2029exit_code: 0")
        self.assertEqual(answer["status"], "crashed")
        self.assertEqual(answer["cited_line"], 2)

        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\u2028status: failed")
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\u2029status: failed")
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\rstatus: failed")

        # CRLF, including a missing trailing newline, is unchanged.
        answer, _ = extract("alpha\r\nstatus: crashed\r\nexit_code: 0")
        self.assertEqual((answer["cited_line"], answer["cited_text"]), (2, "status: crashed"))


class FindingL5(unittest.TestCase):
    """Case variants of a known status token are refused, not half-interpreted."""

    def test_case_variant_of_known_status_refused(self):
        for text in (
            "status: Failed\n",
            "status: Finished\n",
            "status: FINISHED\n",
            "status: CRASHED\n",
            "status: Success\n",
            "status: OK\n",
        ):
            with self.subTest(text=repr(text)):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text)

    def test_exact_and_unknown_case_unchanged(self):
        answer, notes = extract("status: failed\n")
        self.assertEqual(answer["status"], "failed")
        self.assertTrue(answer["failed"])
        self.assertNotIn("unrecognized_status", notes)

        answer, notes = extract("status: finished\n")
        self.assertEqual(answer["status"], "finished")
        self.assertFalse(answer["failed"])

        # A token that is not a known status in any case stays unrecognized.
        answer, notes = extract("status: Paused\n")
        self.assertEqual(answer["status"], "Paused")
        self.assertFalse(answer["failed"])
        self.assertIn("unrecognized_status", notes)

        # Distinct exact tokens, including a case pair, still refuse.
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nstatus: Finished\n")


class FindingL6(unittest.TestCase):
    """Numbered mode requires the canonical decimal index, no leading zeros."""

    def test_leading_zeros_refused(self):
        for text in (
            "01|status: finished\n",
            "0001|status: finished\n",
            "1|alpha\n02|status: finished\n",
            ("0" * 1000) + "1|status: finished\n",
        ):
            with self.subTest(text=text[:40]):
                with self.assertRaises(AmbiguousEvidence):
                    extract(text, numbered=True)
                with self.assertRaises(AmbiguousEvidence):
                    split_lines(text, numbered=True)

        answer, _ = extract("1|status: finished\n", numbered=True)
        self.assertEqual(answer["status"], "finished")
        self.assertEqual(answer["cited_line"], 1)
        self.assertEqual(split_lines("1| x |y \n", numbered=True), [(1, " x |y ")])
        # Two-digit canonical form on line 10 must still be accepted.
        text = "\n".join(f"{i}|x" for i in range(1, 11)) + "\n"
        lines = split_lines(text, numbered=True)
        self.assertEqual(lines[-1], (10, "x"))


class FindingL7(unittest.TestCase):
    """Repeated identical exit codes cite the first value and add a note."""

    def test_repeated_identical_exit_code_notes(self):
        answer, notes = extract("status: finished\nexit_code: 0\nexit_code: 0\n")
        self.assertFalse(answer["conflicting"])
        self.assertEqual(answer["status"], "finished")
        self.assertIn("repeated_exit_code", notes)
        self.assertIs(answer["run_successful"], False)

        # Distinct exits still refuse; the note is not a substitute for that.
        with self.assertRaises(AmbiguousEvidence):
            extract("status: finished\nexit_code: 0\nexit_code: 3\n")


class FindingL8(unittest.TestCase):
    """Input over the documented size bound is AmbiguousEvidence."""

    def test_input_size_bound(self):
        with self.assertRaises(AmbiguousEvidence):
            extract("x" * (MAX_INPUT_CHARS + 1))
        with self.assertRaises(AmbiguousEvidence):
            split_lines("x" * (MAX_INPUT_CHARS + 1))
        with self.assertRaises(AmbiguousEvidence):
            extract("\n" * (MAX_INPUT_LINES + 1))
        with self.assertRaises(AmbiguousEvidence):
            split_lines("\n" * (MAX_INPUT_LINES + 1))

        # Under the bound, an inert record still returns a closed null citation.
        answer, notes = extract("x" * 1000)
        self.assertIsNone(answer["status"])
        self.assertIsNone(answer["cited_line"])
        self.assertEqual(tuple(answer), (
            "status",
            "cited_line",
            "cited_text",
            "missing",
            "failed",
            "conflicting",
            "run_successful",
            "physical_acceptance",
        ))
        self.assertIn("no_status_or_completion_line", notes)
        self.assertIs(answer["run_successful"], False)
        self.assertIsNone(answer["physical_acceptance"])

        # Non-str is still TypeError, not AmbiguousEvidence.
        with self.assertRaises(TypeError):
            extract(b"status: finished\n")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
