# Known failures in the legacy review suites

Status: pinned 2026-11-29 on `6b85cd5`; carried onto `local/phase0-menu`. Not pushed.

**Phase 0 gate ruling (owner, 2026-11-30):** these 11 pinned failures count as **listed exceptions** to the gate rule "all offline suites pass with 0 failures and 0 errors". The gate passes only when `unittest discover` is fully green **and** `check.py` reports the pinned list unchanged. Any new failure, any pinned failure that starts passing, or any count change fails the gate until it is recorded here with a reason.

`tests/run_review_suites.py` exits non-zero for **3 of 8** suites. These failures come from old review assertions that were deliberately left unedited when the behaviour was changed on purpose. They are **not** a clean bill of health, and they must not hide new failures.

## Check

```
python3 tests/known_failures/check.py
```

The check runs every review suite and compares each suite's test count, exit code and FAIL/ERROR test names with `pinned.txt`. It exits 0 only when they match exactly. Any new failure, newly passing test, changed count or changed exit code prints a line and exits 1. That is a finding to record, not something to re-pin silently. Re-pinning needs a written reason in this file.

## Pinned failures (11 tests in 3 suites)

| Suite | Kind | Test | Ran |
|---|---|---|---|
| adversarial | FAIL | F08 denied journal append still writes journal and run is completed | 50 (2 skipped) |
| adversarial | FAIL | F10 approvals are self-issued by the process | |
| adversarial | FAIL | F15 state dir may overlap evidence root | |
| recheck | ERROR | V08b journal append denied writes nothing and fails | 33 |
| recheck | FAIL | V05b same config, changed evidence still cached (documented design) | |
| recheck2-independent | FAIL | L01 same-config evidence change returns cached result | 41 |
| recheck2-independent | FAIL | L02 one required field is enough for complete ok | |
| recheck2-independent | FAIL | L04 deny path still touches state dir | |
| recheck2-independent | FAIL | L05 manifest does not hash itself or the journal | |
| recheck2-independent | FAIL | L06 allow-once rows do not gate or authorize anything | |
| recheck2-independent | FAIL | P14 manifest hashes match and tamper repaired | |

Passing suites: milestone (23), recheck2-edited (41), recheck3 (27), fourth-pass (5), packet-integrity (5).

Note: HANDOVER.md lists F08, F10, F15, V08b and V05b. The six recheck2-independent failures were not named there, but the 20 Nov record counts them ("recheck2-independent 41 (6 failures)").
