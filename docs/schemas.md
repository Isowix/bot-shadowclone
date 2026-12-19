# Schemas

The JSON files in `schemas/` are the versioned contracts. The Python validators are what enforce them. A later UI reads `shadowclone.result.v1` from this same process. It does not add a second worker.

| Schema | Milestone 1 |
| --- | --- |
| `shadowclone.spec.v1` | Input shape. Human notes and human interpretation are preserved verbatim. The spec cannot set `botId` or supply a skill. |
| `shadowclone.config.v1` | Allowlist, limits, and an empty model slot. Not a trust root. |
| `shadowclone.bot.v1` | One bot identity. `instructionsPath` and `instructionsHash` are null. Still what the runtime emits. |
| `shadowclone.bot.v2` | snake_case successor (`bot_id`, `display_name`, `role`, `instructions_path`, `instructions_sha256`, `soul_version`). Defined and mapped from v1 (`packet.bot_v2_from_v1`); not emitted yet. |
| `shadowclone.tool.v1` | Catalog entry: `toolId`, `effect`, `enabled`. |
| `shadowclone.policy.v1` | Optional local rules, now typed per rule. They cannot enable a disabled tool. |
| `shadowclone.run.v1` | One run. `idempotencyKey` does not start a second run. |
| `shadowclone.event.v1` | Redacted event. `seq` is per bot. |
| `shadowclone.approval.v1` | Approval row. `person` is not written. |
| `shadowclone.escalation.v1` | Stored packet. `destination` and `writeBackPath` are null. Optional nullable bridge fields `task_class`, `soul_version`, `flag_id` (snake_case) map into the reinstantiation disagreement log; not emitted yet. |
| `shadowclone.skill.v1` | Instruction record shape. The result list is empty. Tier 1 skill notes carry `schema: shadowclone.skill.v1` frontmatter with snake_case fields (`contracts/skill-frontmatter.v1.json`). |
| `shadowclone.evidence.v1` | Six evidence fields, numerical fit, conflicts, and provenance. `physical_acceptance` is null. |
| `shadowclone.draft_note.v1` | Draft markdown. `writer` is `disabled`. Human notes have their own field. |
| `shadowclone.manifest.v1` | The export folder index. `transport` is `files`. |
| `shadowclone.result.v1` | The one object a later UI reads, together with that folder. |
| `shadowclone.return_packet.v1` | Lean return packet built on demand by `python3 -m shadowclone packet --run-dir <export folder>`. Verifies `manifest.json` against `manifest.sha256` and every listed file before reading. Each fact (`supervisor_status`, `end_line`, `exit_code`, `duration`, `postprocessor_criteria`) carries `value`, `conflicting` and `sources`; a conflicting fact has value null. `completeness` and `decisions` are null placeholders. `export.integrity` is `anchored` only when `--expect-manifest-sha256` supplies the digest from outside the folder; otherwise `self_consistent` (the sibling `manifest.sha256` can be rewritten by whoever rewrites the folder). Always `draft_only`. Writes nothing. `python3 -m shadowclone claims --run-dir <dir> --expect-manifest-sha256 <hex>` turns its non-conflicting facts into provenance claims (`contracts/provenance.v1.json`) for a Handoff; it refuses without the outside digest. |

Evidence fields stay distinct:

- `original_supervisor_status`
- `end_marker_observation` (a line that is exactly `End`)
- `evidenced_exit`
- `evidenced_duration`
- `postprocessor_criteria`
- `human_interpretation`

An unknown value is null. Disagreeing sources for one field leave that value null and record the conflict. A cross-field conflict keeps both observations and adds a conflict record. A numerical fit is never copied into `physical_acceptance`. `decisions` stays null: interpretation, the next test, acceptance, and design-constraint promotion are not made here.

Human notes are copied from the spec onto `evidence.human_notes` and `draft_note.human_notes`. Tools do not rewrite them. The markdown embeds a JSON string of the same notes so a reader can round-trip it. The structured field is the verbatim copy.

Naming (Phase 1): `botId` in every schema is a lowercase kebab slug (`contracts/naming.v1.json`). camelCase v1 fields stay for back-compat only; new cross-repo fields are snake_case.
