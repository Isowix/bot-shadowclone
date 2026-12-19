# Stale return agreement

Python 3.12.3, Linux 6.12.113+. The live WSL call was not made. No model, vault, node, or CFD process was contacted. `78a36a78819333530953e1c2eab5cdb4412655c9` was not amended.

A stale run now returns the same failure packet that it writes. `numerical_fit`, a journal-injected human note, and a physical-acceptance sentence are absent from the return value and from every export file. `physical_acceptance` and `solver_succeeded` stay null. Replay and recover use that same packet.

## Commands

```bash
python3 tests/packet_integrity_regressions.py -q
python3 -m unittest tests.test_model_draft -q
```

## Counts

| Suite | Ran | Passed | Failed | Errors | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tests/packet_integrity_regressions.py` | 5 | 5 | 0 | 0 | 0 |
| `tests/test_model_draft.py` | 6 | 6 | 0 | 0 | 0 |
| `test_milestone1.py` | 23 | 23 | 0 | 0 | 0 |
| `recheck3_new_tests.py` with `SHADOWCLONE_SRC` | 27 | 27 | 0 | 0 | 0 |
| original adversarial, unedited | 50 | 45 | 3 | 0 | 2 |
| prior recheck, unedited | 33 | 31 | 1 | 1 | 0 |

The adversarial failures remain F08, F10, and F15. The two skips are unchanged. The prior recheck error remains V08b. V05b now fails because it still expects the cached status word `finished`; the failure packet returns null so it matches the export. That assertion was not edited.

`model-draft` stays opt-in and untested against `http://<model-host>:1235/v1`.
