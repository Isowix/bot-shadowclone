# Phase 0 exit gate (as ruled 2026-11-30)

Source: concept plan (20 Nov) §6 Phase 0, plus the owner's rulings. All box-only.

| Gate item | How it is checked | State |
|---|---|---|
| Offline suites: 0 failures and 0 errors, skips listed | `python3 -m unittest discover -s tests` fully green **and** `python3 tests/known_failures/check.py` unchanged. The 11 pinned legacy failures count as listed exceptions (owner, 2026-11-30). The adversarial suite's 2 skips are listed in the check's output. | checked |
| Parser 100% on the 12 legacy cases and every new case | existing quality and contract-proposal tests | contract approved 2026-12-04; 34 of 36 cases agree; two S1 cases parked (S2 stands). See [contract definitions](contract-definitions.md). |
| Independent review: no High, Medium-High or Medium | second-reviewer attack on copies | menu runner and the six earlier commits: see the attack records |
| Contract definitions approved by the owner | [contract definitions](contract-definitions.md); `fixtures/contract_proposal/cases.json` | approved 2026-12-04 |
| Menu, synthetic sets A–D, no-model control, manual entry | `python3 -m shadowclone.menu_bench`; `python3 -m shadowclone menu-manual --picks FILE` | built |

`run_successful` is never set by the tool. Success is recorded only by the owner, outside the tool.
