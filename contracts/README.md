# Shared contracts

Status: Phase 1 merged; Phase 2 adds `wake-budget.v1.json`; Phase 3 adds the shared private-path rule (`redaction.v1.json` `private_paths`, `tools/private_paths.py`); Phase 4 adds `provenance.v1.json`.

agent-reinstantiation and ShadowClone stay separate repositories. This folder is
the thin, deterministic boundary between them. Every file listed in
`contracts/SHARED.sha256` is byte-identical in both repos. Each repo's tests
and its pre-commit hook (`tools/contracts_check.py --staged`) fail if a copy
drifts from that repo's own pins. Equality *between* the two repos (a file and
its pin changed together in one repo only) is checked with
`python3 tools/contracts_check.py --compare-with <other repo root>`; the tests
cannot run that, because the other repo is not present. Run it before pushing
either repo.

| File | Contract | What it fixes |
|---|---|---|
| `naming.v1.json` | `naming.v1` | `bot_id` is a lowercase kebab slug: `shadowclone.bot.v1` `botId`, Soul/Handoff frontmatter `bot:`, and `bots/<bot_id>/` all resolve through it. New cross-repo fields are snake_case; camelCase v1 fields stay only for back-compat. |
| `redaction.v1.json` | `redaction.v1` | One list of secret patterns (profiles `evidence` and `notes`), the pointer-phrase exemption as a per-consumer flag, and the generic leak patterns. Real private terms live only in the git-ignored `private/redaction-terms.json`. Its `private_paths` section is the one rule for which paths the leak scanner and bundle lists treat as private (any `private` component, file-name prefixes and substrings; `..` refused). |
| `write-ownership.v1.json` | `write_ownership.v1` | Exactly one writer per path. Tier 1 = skill notes only (automatic, logged appends); Tier 2 = owner-locked (Soul, Corrections, standing rules). |
| `wake-budget.v1.json` | `wake_budget.v1` | What a routine wake loads (boot anchor, manifest, Soul, Handoff, optional Corrections), byte/token ceilings, on-demand paths, the two verification tiers (routine vs change), and that unattended updates may write Tier 1 skill notes only. Checked by `contracts_check.py`. |
| `provenance.v1.json` | `provenance.v1` | Provenance claims in a note (fenced `provenance` block, one JSON object per line: `claim`, `source`, `run_id`, `sha256`, `retrieved_at`, `expires`) and how freshness is judged against `manifest.sha256`. Checked by `contracts_check.py --provenance`. |
| `skill-frontmatter.v1.json` | `skill_frontmatter.v1` | Frontmatter for Tier 1 skill notes: `schema: shadowclone.skill.v1`, snake_case keys. |
| `test-vectors/manifest_sha256.v1.json` | `manifest_sha256.v1` | Shared vector: both repos' validators must give the same entries and problems. |
| `test-vectors/bot_id.v1.json`, `test-vectors/redaction.v1.json`, `test-vectors/private_paths.v1.json`, `test-vectors/provenance.v1.json` | | Shared vectors for slugs, redaction profiles, the private-path rule and provenance verdicts. |

Shared code (also pinned): `tools/manifest_sha256.py`, `tools/private_paths.py` and `tools/provenance.py`
(ShadowClone keeps both in `shadowclone/`), `tools/contracts_check.py`,
`tools/leak_check.py`, `tools/hooks/pre-commit`, `tools/hooks/commit-msg`.

`manifest.sha256` format: one line per file, 64 lowercase hex digits, two
spaces, a relative POSIX path. `#` lines are comments. One leading `./` is
accepted and normalised away (so `sha256sum`-style manifests pass); after that,
absolute paths, `.`/`..` components, backslashes and duplicates are still
refused. The manifest never lists itself (compared case-insensitively); the
trust anchor travels outside the notes.

Canonical home: agent-reinstantiation (contracts stay there for now, per the owner's
earlier decision); ShadowClone carries a pinned copy.

To change a shared file: change it in both repos in the same review, then
regenerate `SHARED.sha256` in both (identical bytes).
