# Contract definitions (approved 2026-12-04)

Status: approved. Synthetic cases live in `fixtures/contract_proposal/cases.json`
(36 cases: 34 agree with the parser; two S1 cases are parked). The parser
(`shadowclone/extract.py`) is the implementation. Approving the contract and
landing the parser change do not set `run_successful` from evidence, do not
call a model, and do not change the default run output.

## Success (S2)

`run_successful` is never set from evidence. It is always `false` in the tool.
Success is recorded only by the owner, outside the tool. On a disagreement
the tool gives `conflicting: true` with nulls, or an escalation / refusal,
rather than a success flag.

S1 (setting `run_successful` from a criteria spec) is parked. The two S1
cases that would have required a different parser (`S1-clean-run-with-criteria`,
`S1-disagreeing-criterion-values`) stay in the fixture as parked rows; they
are not gaps to close.

## Missing evidence (M1–M3, M7)

A record is missing only when a note says exactly `no <name> record is present`.
Silence is not missing. Repeated notes for the same name are listed once.

## Token list (M2; two-token ruling)

Closed list, lowercased: `exit`, `status`, `completion`, `completion_marker`,
`log`. Aliases: `exit_code` and `exit-code` mean `exit`; `completion-marker`
means `completion_marker`. `completion` and `completion_marker` are two
tokens, not aliases of each other. Unknown names are kept, lowercased, and
flagged as declared-missing. Implemented in `shadowclone/contract_tokens.py`.

## Refusals (M4, M5, M6, K3)

The parser refuses (`AmbiguousEvidence`) rather than guessing when:

- a note names a parsed record as absent (for example `no exit record is present`
  beside an `exit_code:` line). `status` notes are contradicted by a status
  line; `completion` and `completion_marker` notes are contradicted by an
  exact `End` or `Done` line. A `log` note is not treated as contradicted by
  the text under parse (there is no separate log record in this grammar).
- an absence note is off-grammar (for example `no exit code record is present`,
  a multi-word name).
- a double negative (`no <name> record is absent`).
- a completion marker has trailing punctuation (`Done.`, `End.`).

## Conflicts (C1–C8)

Same-field disagreement (two statuses, two exit codes, two different
completion markers) is refused. Cross-field disagreement (a non-failure
status with a nonzero exit) is `conflicting: true`. Failure plus exit 0
is not a conflict.

## Completion markers (K1–K5)

Only `End` and `Done`, exact, with no padding and no punctuation. Other
words, and prose that contains those words, are not markers. Case or
padding near-misses are already refused.
