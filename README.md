![ShadowClone banner](docs/assets/banner.jpg)

# Shadowclone

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](https://github.com/the-shop/mitnc/blob/main/LICENSE)

Shadowclone is an open-source research project for a local roster of specialist agents that run on your own hardware. Each specialist would have its own notes, skills, and tools, and would escalate a gap instead of guessing. The long-term roster in `Shadowclone Build Plan.md` includes an engineer, network operations, web operations, an author, OSINT, and a librarian that writes a shared knowledge base.

This repository holds **Milestone 1**, the first built stage: one headless, read-only evidence assistant, plus the offline tooling added since (a read-only tool menu and menu benchmark, synthetic quality batches, a wake benchmark, and leak guards). The later roster stages are planned, not built. Model loading is not decided, and no harness is selected. Docker is an option under review, not an installed runtime. The no-Docker line in the build plan is superseded; see `docs/architecture.md`.

Shadowclone is the runtime companion to the separate **agent-reinstantiation** repository. The two projects stay separate codebases and share only the contracts in `contracts/`, which are byte-identical in both and pinned by `contracts/SHARED.sha256`.

## Milestone 1

One headless specialist: a read-only evidence assistant.

It checks the shape of a spec you give it, reads existing files through an allowlist, and returns three drafts in one result:

- an evidence packet
- an escalation packet
- a draft note

Supervisor status, an `End` line, an evidenced exit, an evidenced duration, postprocessor criteria, and human interpretation stay separate. Missing values are null. Conflicts are recorded and not resolved. A numerical fit is not physical acceptance. The assistant does not choose the next test, change acceptance, or promote a result into a design constraint. Human notes are copied verbatim and are not rewritten.

The same result carries one bot identity, a tool catalog, a run, redacted events, approval rows, one escalation packet, and an empty skill list. A finished run also writes one export folder: `manifest.json`, `transcript`, `events.jsonl`, `approvals.jsonl`, and `escalations.jsonl`. A later management UI can read that folder. This milestone does not build that UI, and it does not add a second worker.

`modelRef` is copied from config and is not called. `transport` is `files`. An escalation packet is stored and not sent.

## Non-goals

- No model call and no chosen model server
- No Tailscale, SSH, or other live transport
- No deployment and no supervisor control
- No shell and no URL fetch
- No vault writer and no skill writer
- No approval authority and no trust root
- No roster UI and no extra specialists
- No claim that these checks are an operating-system sandbox

Prompt text found in notes or logs is data. It is not executed.

## Install

Requires Python 3.12 or newer on Linux. The reader uses `fcntl`, `/proc/self/fd`, `O_DIRECTORY`, and `dir_fd`. Native Windows fails at import. WSL was not tested here. There are no third-party packages and no network install.

The later worker is meant to sit beside a host model server, with LM Studio preferred. Docker is deferred. The example config leaves the provider, base URL, and model name empty until those are chosen.

```bash
git clone https://github.com/<github-owner>/shadowclone.git
cd shadowclone
python3 -m unittest discover -s tests -v
python3 -m shadowclone demo
python3 -m shadowclone bundle-check
```

`bundle-check` hashes the files in `bundle/FILES.txt` and prints the checkout `HEAD`. The commit id is not stored in the tree.

## Config

`examples/config.example.json` is the example. The model provider, base URL, and model name are empty. Live calls, the note writer, the shell, and URL fetch are false. `agent-host` and `workstation` are named with `transport: unimplemented` and are not contacted. `localhost` is not a remote node.

Private installation details (model server address, real node names and hardware, bot and account names) and the private redaction terms live only in `private/redaction-terms.json` (schema `redaction_terms.v1`, the same file name and shape agent-reinstantiation uses), which is git-ignored, marked `export-ignore`, refused by bundle lists, and must never be committed. `examples/redaction-terms.example.json` shows the shape with placeholders. The old `private/shadowclone.private.json` is no longer read. Without the private file, no real model host is allowlisted and every live call is refused.

Shared contracts: `contracts/` holds the files shared byte-for-byte with agent-reinstantiation (bot_id slug, `redaction.v1.json`, single-writer ownership, Tier 1 skill frontmatter, the `wake-budget.v1.json` wake ceilings and verification tiers, test vectors), pinned by `contracts/SHARED.sha256` and checked by `tools/contracts_check.py`. Secret redaction in `shadowclone/read.py` loads its patterns from `contracts/redaction.v1.json` (profile `evidence`) and fails closed if it is missing. `bundle-check` validates `bundle/*.sha256` with the shared `manifest_sha256` validator. A single leading `./` on a manifest path is accepted and normalised away; `..`, absolute paths and duplicates after normalisation are still refused.

Leak guard: `tools/leak_check.py` refuses private details in tracked content (generic patterns from `contracts/redaction.v1.json`, plus the `terms` list from the private file). Install the hooks once per clone with `git config core.hooksPath tools/hooks`: `pre-commit` checks staged files and runs the shared-contract check, and `commit-msg` checks the message plus the author and committer identity. Manual checks: `python3 tools/leak_check.py --tracked` (the test suite runs this too) and `python3 tools/leak_check.py --range main..HEAD` (every commit, including messages and authors).

`examples/demo-config.json` adds one local fixture root, `fixtures/demo`, used only by the offline demo. Those files are synthetic.

## Run

From the repository root:

`demo` does not call a model. `model-draft` is the opt-in transport check. `quality-batch` is a separate synthetic scoring command and was not run live. See `docs/synthetic-model-draft.md` and `docs/quality-batch.md`.

```bash
python3 -m shadowclone demo
python3 -m shadowclone validate-spec --spec examples/demo-spec.json
python3 -m shadowclone run \
  --base . \
  --config examples/demo-config.json \
  --spec examples/demo-spec.json \
  --state-dir /tmp/shadowclone-state
python3 -m shadowclone recover \
  --base . \
  --config examples/demo-config.json \
  --spec examples/demo-spec.json \
  --state-dir /tmp/shadowclone-state
```

`run` writes an append-only journal and one export folder inside the state directory you pass. It does not write a vault note or a skill. The same spec does not start a second run. Exit 0 means `ok` is true and `run.status` is `completed`: the listed evidence was present and mutually consistent. That is not solver success and not physical acceptance. `evidence_meaning.solver_succeeded` and `physical_acceptance` stay null. Exit 1 means the packet was incomplete, conflicting, stale, overlapping the evidence root, or otherwise not a consistent packet. Exit 2 means the spec, config, or arguments were rejected. Exit 3 means the state directory could not be used. A replay re-reads the files. If they differ, the result is `stale_evidence` and is not `ok`. Rows that record a tool ran use `status: observed` and `decidedBy: policy`. They are not an external approval.

An optional policy file may deny or allow-once an enabled tool. It cannot enable shell, network, or a model call. See `schemas/policy.v1.json`.

Evidence-contract rules (success is never set from evidence, the missing-token list, refusals and completion markers) are in [docs/contract-definitions.md](docs/contract-definitions.md).

## Tests

Offline CI: `python3 tools/ci.py` runs the unit suite, the known-failures gate, the contract and leak checks, `bundle-check`, the fixture demo, the oracle fake batch and the bad fakes as negative controls, checks that a live call without confirmation is refused, and fails if the checkout changed. No secrets, no real model, no vault. `.github/workflows/ci.yml` runs the same script on pull requests.

Lean return packet: `python3 -m shadowclone packet --run-dir <export folder>` prints a `shadowclone.return_packet.v1` built only from verified files (see `docs/schemas.md`). `claims` turns an export verified against an outside digest into provenance claims (shared `contracts/provenance.v1.json`).

Wake benchmark: `python3 -m synthetic_model.wake_bench` compares full replay, reinstantiation-only and combined wakes against an in-process fake model on loopback (uncached input tokens, cached-prefix hit rate, wake latency, constraint drift with hard-stop probes). Synthetic only; see `docs/wake-benchmark.md`.

`unittest discover` only collects `test*.py`. It does not run the adversarial or recheck scripts. This command runs every review suite:

```bash
python3 tests/run_review_suites.py
```

It runs, in order:

```bash
python3 -m unittest discover -s tests -p 'test_milestone1.py'
python3 tests/adversarial_review_tests.py
python3 tests/recheck_new_tests.py
python3 tests/recheck2_new_tests.py
python3 tests/recheck2_independent_tests.py
python3 tests/recheck3_new_tests.py
python3 tests/fourth_pass_regressions.py
```

`tests/recheck2_new_tests.py` is the edited in-tree probe. `tests/recheck2_independent_tests.py` is the byte-for-byte independent script. Report those two runs separately. The independent script's failures are the old assertions that the edited file inverted.

Count failures, errors, and skips separately. A skip is not a pass. Do not set `PYTHONSAFEPATH`. With that flag Python omits the checkout from `sys.path`, and `python -m shadowclone` reports `No module named shadowclone`.

The unedited F10 test asserts both that read rows are `allow-once` and that no row is `allow-once`. The observation schema meets the second assertion and fails the first. That test is left as written.

### Later isolated WSL install

This was not run. Do it later on a spare directory inside WSL. Leave CFD, GPU, LM Studio, Docker, the vault, and real case files alone. Do not use native Windows Python. The reader imports `fcntl` and uses `/proc/self/fd`, `O_DIRECTORY`, and `dir_fd`.

1. `git rev-parse HEAD` must be the commit you intend to test. If it is `main` or anything else, stop.
2. `python3 -m venv --without-pip /tmp/sc-venv` and use `/tmp/sc-venv/bin/python`. Python 3.12. Do not `pip install`. Do not set `PYTHONSAFEPATH`.
3. From the checkout, run `python3 tests/run_review_suites.py`. Do not edit assertions. Do not point the tool at real evidence. A green `unittest discover` run is not clearance.

## Layout

- `shadowclone/` — the headless package
- `schemas/` — versioned contracts
- `docs/architecture.md` — runtime choice, the model and Docker comparison, and the UI fields
- `docs/tools.md` — every tool and its limits
- `docs/acceptance-gates.md` — gates that are not on
- `docs/schemas.md` — what each schema means
- `fixtures/demo/` — synthetic files for the demo

## License

This repository's original work is licensed under the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE) (SPDX `LicenseRef-MITNC-1.0`). Copyright (c) 2026 bot-shadowclone contributors. Hash-pinned shared contract files and shared tools keep their existing license headers so the pins stay byte-identical across the companion repos.
