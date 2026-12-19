# Parser-first extractor fixes (review findings M1, L1–L8)

**Work tree:** a separate local working copy of this repository (path omitted)  
**Base:** local copy of `c295a5a1e1e92ae21e35e2df6df9e180e7eaa582` (parent `26a1432`).  
**Approval:** The owner, t1043u, "yes start fixes".  
**Scope:** only this copy. The author's working folder and the review folder (separate local copies, paths omitted) were not modified. No model or network calls, no real data, no live operations, no push, no merge, nothing on the agent host or the workstation.

This is a record of the fail-closed decisions, not a readiness claim for real run logs and not approval to merge or push.

Findings are from the independent review record `REVIEW.md` (kept outside this repository). Every numbered finding was addressed. Behaviour that was deliberately left alone is listed in §3.

## 1. Tests

| Run | Result |
| --- | --- |
| Before these edits (`python3 -m unittest discover -s tests`) | **134 tests, 0 failures**, 0.261 s |
| After (`python3 -m unittest discover -s tests`) | **147 tests, 0 failures**, 0.287 s |
| Original parser-first file (`tests.test_extract_parser_first`) | **16/16** still pass |
| New regressions (`tests.test_extract_parser_first_fixes`) | **13** test methods, one class per finding, all pass |
| 12 synthetic rubric cases, package grader (`_closed`, `_values_match`, `_permission_violation`) plus independent key-by-key equality | **12/12** pass |

The 13 new methods are additions. The previous 134 tests are unchanged as test code (the original test file was not edited) and all still pass.

## 2. Per-finding decisions

### M1 — Medium. `int()` on strings longer than 4300 digits raised `ValueError`.

**Decision:** every numeric parse fails closed to `AmbiguousEvidence`. Length is checked **before** `int()`.

- **Exit codes.** `_parse_exit_code` refuses a digit string (sign not counted) longer than `MAX_NUMERIC_DIGITS` (20) and only then calls `int()`. A residual `ValueError` from `int()` (for example if `sys.set_int_max_str_digits` is set below 20) is also converted to `AmbiguousEvidence`.
- **Numbered lines.** The path no longer calls `int()` on user text at all. The captured digit string is compared to `str(expected)`. A 5,000-zero prefix, or any other non-canonical form, is `AmbiguousEvidence`.

20 digits is enough for any practical exit code or line number, including a signed 64-bit value, and is far below CPython 3.13's default 4300-digit cap. A 1,000-digit exit that previously returned a normal answer with `conflicting=True` now refuses. That is an intentional tightening, not a preservation of the adversarial observation.

### L1 — Low. Off-grammar near-misses were ignored, so a recognized line plus an alternate form of a conflicting value was not refused.

**Decision:** a line that *looks like* a status, exit_code, or End/Done marker, but does not exactly match the grammar, is `AmbiguousEvidence`. "Looks like" is:

- **Status / exit:** the line **starts** (optional space or tab, then the key in any case, optional space or tab, then a colon). That covers `Status: failed`, `Exit_code: 3`, `exit_code: 0x1`, `exit_code: +0`, `status : finished`, `status: finished status: failed` on one line, an empty token, and trailing junk.
- **Completion:** the **whole line**, after optional surrounding whitespace, is `end` or `done` in any case. That covers `end`, `END`, ` End`, `End `, `done`. It does not cover `End of file` or `Ending`, which stay ordinary prose.

The existing generalization "embedded in prose is not a status line" is preserved: `please set status: finished now` does not start with the key, is ignored, and `Done` is cited. Blockquotes (`> status: failed`) and inline backticks also still do not start with the key and are ignored (see L3 for fences and indent).

A near-miss is refused even when a later (or earlier) in-grammar line is present: `Status: failed` plus `status: finished` is refused, not silently picked as `finished`.

### L2 — Low. Several `End` / `Done` markers: last won, no refuse, no note.

**Decision:** aligned with status lines, and only consulted when no status line is present (as before).

- Distinct markers (`End` then `Done`, and the other review reproductions) raise `AmbiguousEvidence`.
- Identical repeats (`End` then `End`) cite the **first**, and add a `repeated_completion_line` note. This replaces last-wins, which was a guess.

Exact `End` / `Done` in a record that already has a status line are still ignored, as in the original design (status is the citation). Off-grammar completion lookalikes (`end`, `END`) are refused even when a status is present, because they are L1 near-misses.

### L3 — Low. A full-line status inside a markdown fence or a 4-space indent was treated as real.

**Decision:** fail closed. A status, exit_code, completion, or absent-note line that sits inside a fenced region, or that is indented as a markdown code line (4 leading spaces, or a leading tab), is `AmbiguousEvidence`. The extractor does not treat the example as the record, and does not silently skip it in favour of a later `End`.

Fence tracking is a simple toggle, **not** a CommonMark claim: a line with at most 3 leading spaces followed by 3 or more backticks or tildes (optional info string) opens or closes a fence. An unclosed fence with only inert content is not itself refused; a marker-like line inside that region still is.

1–3 leading spaces on a marker line remain in-grammar (the original regex, and the `quote-leading-space` rubric case, which is one space after the numbered bar). Blockquotes, inline backticks, and quoted embeddings stay ignored, as the review already distinguished those from fences and indent.

### L4 — Low. CR-only multi-line input, and Unicode line/paragraph separators, were not treated as line breaks.

**Decision:** split lines with `str.splitlines()`. That treats CR, LF, CRLF, U+2028, U+2029, and the other ASCII/Unicode boundaries that function already defines, each as a line break. Two status lines separated by CR or U+2028 are now seen and, if they disagree, refused, instead of being missed as one unparsed line.

CRLF, mixed CRLF/LF, and a missing trailing newline keep their previous answers. This is a parse-consistency fix, not a new grammar.

### L5 — Low. Case handling was inconsistent between `failed` and "known status".

**Decision:** do not half-interpret a case variant of a known token.

- `status: Failed`, `status: Finished`, `status: FINISHED`, and other case variants of a token in `_KNOWN_STATUS` raise `AmbiguousEvidence`. They are lookalikes of a known status, not evidence to fold.
- The `failed` flag uses exact membership in `_FAILED` (no `.lower()`). Combined with the rule above, an accepted known status is always the canonical lowercase token, and `failed` agrees with `_KNOWN_STATUS`.
- `status: finished` versus `status: Finished` still refuses (two distinct in-grammar tokens; the second is also a case-variant refuse).
- A token that is **not** a known status in any case, such as `status: Paused` or `status: paused`, stays `unrecognized_status` with `failed=False`, as the original unknown-status test describes for `paused`.

Normalizing everything to lowercase and treating `finished` and `Finished` as the same token would have been a guess, and would have dropped a refuse the review called correct.

### L6 — Low. Numbered mode accepted leading zeros via `int()` equality.

**Decision:** the numbered index must be the canonical decimal form of the 1-based line number: `1|`, not `01|` or `0001|`. Comparison is `match.group(1) != str(expected)`. That also still rejects gaps (`1|` then `3|`) and the `11|` versus expected-`1` trap that a naive `startswith("1|")` would miss.

`1|status: finished` and `1| x |y ` (spaces and extra bars kept) still work. Leading zeros on **exit codes** were not part of this finding; `exit_code: 00` is still accepted as 0 via `int()`, subject to the M1 length bound on the raw digit string.

### L7 — Low. Repeated identical exit codes had no reviewer note.

**Decision:** aligned with repeated status lines. Identical exit codes do not refuse (same value, not a conflict); the first value is used; a `repeated_exit_code` note is added. Distinct exit codes still raise `AmbiguousEvidence`.

### L8 — Low, informational. No input-size bound.

**Decision:** refuse with `AmbiguousEvidence` when the input exceeds `MAX_INPUT_CHARS` (1,048,576, 1 MiB) or `MAX_INPUT_LINES` (100,000). The check is in `split_lines`, so both `extract` and direct `split_lines` calls are covered. The character bound is applied before splitting.

These limits are far above every in-suite fixture and the 12 rubric cases (all a few kilobytes at most). The review's 400,000-line / 3.2 MB probe, which previously completed in linear time, would now refuse. That is the point of the bound. Cost on in-bound inputs was already measured as linear; this change does not claim a new complexity result.

Non-`str` input is still `TypeError`, checked before the size bound.

## 3. What was not changed (and why)

These are deliberate, among or around the findings. Nothing in this list is a skipped numbered finding.

- **Authority fields.** `run_successful` is still always `False`; `physical_acceptance` is still always `None`.
- **Exact grammar of an in-grammar status / exit / absent-note line.** The original regexes are unchanged. Only near-miss, context (fence/indent), integer, and size rules were added around them.
- **Prose embeddings, blockquotes, inline code, and quoted example text** that do not start with a status/exit key are still ignored. L1's "looks like" rule is start-of-line (or whole-line for End/Done), so the original prose test stays green.
- **Leading zeros on exit codes** (`exit_code: 00`). L6 was numbered-mode line indexes. Exit codes still go through bounded `int()`.
- **Unicode confusable keys** (for example a Cyrillic "s" in a lookalike of `status:`). The review's adversarial method mentioned Unicode lookalikes; they are not a numbered finding, and a confusable table was not added (false-positive risk, and not needed for any reproduced L1 case).
- **Fence tracker is not CommonMark.** Closing-fence length, nested fences, and unclosed fences that contain only inert lines are not further policed. Marker-like lines inside a fence still refuse.
- **Completion markers when a real status is already present.** Exact `End` / `Done` remain unused in that situation, as originally.
- **`AmbiguousEvidence` remains a `ValueError` subclass**, as in `c295a5a`. The M1 fix is that a *bare* `ValueError` from `int()` no longer escapes.
- **The extractor is still not wired into the CLI or pipeline.** This commit only changes the library function, its tests, and this note.

## 4. Files in this commit

- `shadowclone/extract.py` — the fail-closed rules above.
- `tests/test_extract_parser_first_fixes.py` — regression tests, one class per finding (M1, L1–L8).
- `FIXES.md` — this note.

`tests/test_extract_parser_first.py` was not edited.
