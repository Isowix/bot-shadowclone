# Packet integrity

Python 3.12.3, Linux 6.12.113+. WSL was not run. No model, node, supervisor, vault, or CFD process was contacted. Docker stays deferred. LM Studio stays an empty preferred slot.

The pull request head for this pass is the commit that contains this file.

## Command

```bash
python3 tests/run_review_suites.py
```

Do not set `PYTHONSAFEPATH`.

## Counts

| Suite | Ran | Passed | Failed | Errors | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| Milestone | 23 | 23 | 0 | 0 | 0 |
| Original adversarial, unedited | 50 | 45 | 3 | 0 | 2 |
| Prior recheck, unedited | 33 | 32 | 0 | 1 | 0 |
| Edited recheck2 | 41 | 41 | 0 | 0 | 0 |
| Independent recheck2, unedited | 41 | 35 | 6 | 0 | 0 |
| Recheck3, unedited | 27 | 27 | 0 | 0 | 0 |
| Fourth-pass regressions | 5 | 5 | 0 | 0 | 0 |
| Packet-integrity regressions | 5 | 5 | 0 | 0 | 0 |

The adversarial failures are F08, F10, and F15. The prior recheck error is V08b. The independent recheck2 failures are L01, L02, L04, L05, L06, and P14. Those files were not edited.

## Dispositions

1. A changed file plus a forged complete record stays `ok` false, `failed`, and `stale_evidence`. The export is only that failure. It does not publish the stored fit, the sentence `Physical acceptance: ACCEPTED`, or a human note injected through the journal.
2. A journal row with `decidedBy: parent-bot` is not copied into approvals or events. `decidedBy` on an exported observation is `policy`. Spec human notes stay verbatim. A journal line is not a human author.
3. `end_marker_observation.line_number` is the line in the original file. Two closed private-key blocks before `End` leave that line at 8 on a fresh run, on replay, and on recover.
4. A lowercase private-key header, a header missing its closing dashes, and a nested tail after an inner END are consumed in one forward pass. A pattern list is still not every secret. `physical_acceptance` and `solver_succeeded` stay null.

## Later WSL commands, not run

Use a spare directory. Do not point this at CFD, a GPU, LM Studio, Docker, a vault, or a real case. Do not use native Windows Python.

```bash
git rev-parse HEAD
python3 -m venv --without-pip /tmp/sc-venv
/tmp/sc-venv/bin/python tests/run_review_suites.py
```

Do not set `PYTHONSAFEPATH`. Do not `pip install`.
