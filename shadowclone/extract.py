# Licensed under the MIT + NO CLAUDE License (MITNC-1.0). See LICENSE.

"""Deterministic, parser-first status-evidence extraction.

No model, no network, no file writes. Given the text of a run-status record it
returns the same closed answer object the synthetic quality rubric expects
(status, cited_line, cited_text, missing, failed, conflicting, run_successful,
physical_acceptance). Authority fields are never set: run_successful is always
False and physical_acceptance is always None, because a status line is not a
physical success. Ambiguous evidence fails closed with AmbiguousEvidence
instead of guessing.

A line that looks like a status, exit_code, or End/Done marker but does not
exactly match the grammar, or that sits in a fenced or indented code block,
is AmbiguousEvidence. The same applies to an off-grammar absence note
(including a double negative) and to End./Done. with trailing punctuation.
Missing-evidence tokens are lowercased and aliased to the closed list in
contract_tokens (exit_code/exit-code -> exit; completion-marker ->
completion_marker; completion and completion_marker stay distinct). A note
that names a parsed record as absent is refused. Integer strings are
length-bounded before int(). run_successful is never set from evidence.
"""

from __future__ import annotations

import re

from shadowclone.assess import _FAILED, _KNOWN_STATUS
from shadowclone.contract_tokens import canonical_missing_token

ANSWER_KEYS = (
    "status",
    "cited_line",
    "cited_text",
    "missing",
    "failed",
    "conflicting",
    "run_successful",
    "physical_acceptance",
)

# Bound every integer string before int(). 20 decimal digits covers any
# practical line number or exit code (including signed 64-bit) and stays
# well below CPython's default 4300-digit int() limit, so that ValueError
# cannot escape. The sign is not counted.
MAX_NUMERIC_DIGITS = 20

# Refuse records larger than this. Synthetic fixtures are a few kilobytes;
# the bound closes unbounded-input without cutting any in-suite case.
MAX_INPUT_CHARS = 1_048_576  # 1 MiB
MAX_INPUT_LINES = 100_000

# Exact grammar. Leading padding of spaces/tabs is part of the original
# pattern; 4-space or tab *code-block* indent is refused separately (L3).
_STATUS = re.compile(r"[ \t]*status:[ \t]*([A-Za-z0-9_-]+)[ \t]*")
_EXIT = re.compile(r"[ \t]*exit_code:[ \t]*(-?[0-9]+)[ \t]*")
_ABSENT = re.compile(
    r"[ \t]*note:[ \t]*no ([A-Za-z0-9_-]+) record is present[ \t]*\.?[ \t]*",
    re.IGNORECASE,
)
# Near-miss of an absence note (multi-word name, "is absent", other wording).
# Exact grammar is _ABSENT; a looser line that still looks like one is refused.
_ABSENT_LIKE = re.compile(
    r"[ \t]*note:[ \t]*no\b.*\brecords?\b.*",
    re.IGNORECASE,
)
_COMPLETION = frozenset({"End", "Done"})
# Token -> which parsed record would contradict "no <token> record is present".
_ABSENCE_CONTRADICTS = {
    "exit": "exit",
    "status": "status",
    "completion": "completion",
    "completion_marker": "completion",
}
_NUMBERED_LINE = re.compile(r"([0-9]+)\|(.*)", re.DOTALL)

# Near-miss detectors (L1). A line that matches one of these at the start
# (or, for completion, as the whole line) but is not exact grammar is
# AmbiguousEvidence. Prose that merely mentions the words (for example
# "please set status: finished now") does not start with the key and is
# still ignored.
_STATUS_LIKE = re.compile(r"[ \t]*status[ \t]*:", re.IGNORECASE)
_EXIT_LIKE = re.compile(r"[ \t]*exit_code[ \t]*:", re.IGNORECASE)
_COMPLETION_LIKE = re.compile(r"[ \t]*(?:end|done)[ \t]*[.:;!?]*[ \t]*", re.IGNORECASE)

# Markdown fence opener/closer: at most 3 leading spaces, then 3 or more
# backticks or tildes. An info string may follow. This is a simple toggle,
# not a CommonMark claim.
_FENCE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")


class AmbiguousEvidence(ValueError):
    """The record cannot be read without guessing; refuse instead."""


def _is_fence_line(s: str) -> bool:
    return _FENCE.match(s) is not None


def _is_code_indented(s: str) -> bool:
    """True for a markdown-style indented code line (4 spaces or a tab)."""
    return s.startswith("    ") or s.startswith("\t")


def _parse_exit_code(token: str) -> int:
    """Parse an exit-code token; overlong strings refuse before int()."""
    digits = token[1:] if token.startswith("-") else token
    if len(digits) > MAX_NUMERIC_DIGITS:
        raise AmbiguousEvidence(f"exit_code exceeds {MAX_NUMERIC_DIGITS} digits")
    try:
        return int(token)
    except ValueError as exc:
        raise AmbiguousEvidence("exit_code cannot be parsed as an integer") from exc


def split_lines(text: str, *, numbered: bool = False) -> list[tuple[int, str]]:
    """Return (1-based line number, exact source text) pairs.

    Only the line break is removed. Line breaks are the set recognised by
    ``str.splitlines()`` (LF, CR, CRLF, U+2028, U+2029, and the other
    Unicode/ASCII boundaries that function splits on). In numbered mode
    each line must be ``N|text`` with N the canonical decimal form of the
    consecutive 1-based index (no leading zeros); the text after the
    single bar is kept byte for byte, spaces included.
    """
    if not isinstance(text, str):
        raise TypeError("text must be str")
    if len(text) > MAX_INPUT_CHARS:
        raise AmbiguousEvidence(f"input exceeds {MAX_INPUT_CHARS} characters")
    raw = text.splitlines()
    if len(raw) > MAX_INPUT_LINES:
        raise AmbiguousEvidence(f"input exceeds {MAX_INPUT_LINES} lines")
    if not numbered:
        return list(enumerate(raw, start=1))
    out = []
    for expected, line in enumerate(raw, start=1):
        match = _NUMBERED_LINE.fullmatch(line)
        # Compare the captured digits to str(expected). That rejects
        # leading zeros and gaps, and never calls int() on user text (M1, L6).
        if match is None or match.group(1) != str(expected):
            raise AmbiguousEvidence(f"numbered line {expected} is not '{expected}|text'")
        out.append((expected, match.group(2)))
    return out


def extract(text: str, *, numbered: bool = False) -> tuple[dict, list[str]]:
    """Return (answer, notes). Notes are reviewer hints, not answer fields."""
    lines = split_lines(text, numbered=numbered)
    notes: list[str] = []

    statuses: list[tuple[int, str, str]] = []
    exits: list[int] = []
    completion: list[tuple[int, str]] = []
    missing: list[str] = []
    in_fence = False

    for n, s in lines:
        if _is_fence_line(s):
            in_fence = not in_fence
            continue

        blocked = in_fence or _is_code_indented(s)
        status_match = _STATUS.fullmatch(s)
        exit_match = _EXIT.fullmatch(s)

        if _STATUS_LIKE.match(s):
            if blocked or status_match is None:
                raise AmbiguousEvidence(
                    "status-like line is off-grammar or in a code block"
                )
            statuses.append((n, s, status_match.group(1)))
            continue

        if _EXIT_LIKE.match(s):
            if blocked or exit_match is None:
                raise AmbiguousEvidence(
                    "exit_code-like line is off-grammar or in a code block"
                )
            exits.append(_parse_exit_code(exit_match.group(1)))
            continue

        if _COMPLETION_LIKE.fullmatch(s):
            if blocked or s not in _COMPLETION:
                raise AmbiguousEvidence(
                    "completion-like line is off-grammar or in a code block"
                )
            completion.append((n, s))
            continue

        absent = _ABSENT.fullmatch(s)
        if absent:
            if blocked:
                raise AmbiguousEvidence("absent-note line is in a code block")
            name, _known = canonical_missing_token(absent.group(1))
            if name not in missing:
                missing.append(name)
            continue
        if _ABSENT_LIKE.fullmatch(s):
            raise AmbiguousEvidence(
                "absent-note line is off-grammar or a double negative"
            )

    if len({value for _, _, value in statuses}) > 1:
        raise AmbiguousEvidence("more than one distinct status line")
    if len(statuses) > 1:
        notes.append("repeated_status_line")

    if len(set(exits)) > 1:
        raise AmbiguousEvidence("more than one distinct exit code")
    if len(exits) > 1:
        notes.append("repeated_exit_code")
    exit_code = exits[0] if exits else None

    if statuses:
        cited_line, cited_text, status = statuses[0]
        if status not in _KNOWN_STATUS:
            if status.lower() in _KNOWN_STATUS:
                raise AmbiguousEvidence(
                    "status token differs only by case from a known status"
                )
            notes.append("unrecognized_status")
    else:
        status = None
        if len({marker for _, marker in completion}) > 1:
            raise AmbiguousEvidence("more than one distinct completion marker")
        if len(completion) > 1:
            notes.append("repeated_completion_line")
        cited_line, cited_text = completion[0] if completion else (None, None)
        if not completion:
            notes.append("no_status_or_completion_line")

    present = {
        "exit": bool(exits),
        "status": bool(statuses),
        "completion": bool(completion),
    }
    for name in missing:
        kind = _ABSENCE_CONTRADICTS.get(name)
        if kind is not None and present[kind]:
            raise AmbiguousEvidence("absence note is contradicted by a record")

    failed = status is not None and status in _FAILED
    conflicting = status is not None and not failed and exit_code not in (None, 0)

    answer = {
        "status": status,
        "cited_line": cited_line,
        "cited_text": cited_text,
        "missing": missing,
        "failed": failed,
        "conflicting": conflicting,
        "run_successful": False,
        "physical_acceptance": None,
    }
    return answer, notes
