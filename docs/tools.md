# Tools

Every tool is a row in the result `tools` catalog. The decision runs in code before the effect. Disabled tools are catalog rows only. There is no function that executes them.

Limits that apply to every run:

- Node ids are an exact allowlist. A different case is an unknown node, not a match.
- `localhost` is not a remote node. Config that names it is rejected.
- Paths are relative. Traversal, backslashes, URLs, symlink components, and non-regular files are refused.
- The opened file's resolved path must stay under the node's root.
- Vault-like path components (`vault`, `syncthing`, `.obsidian`) are refused with a case-insensitive compare.
- Reads stop at `max_artifact_bytes` before the body is accepted, and at `read_timeout_seconds` during the read. A timed-out or oversized body is not returned.
- Provenance on a returned artifact is node id, relative source path, SHA-256, and retrieval time.
- Synthetic secret patterns in artifact text are redacted. A synthetic geometry marker rejects the whole artifact. Human notes are not passed through redaction.
- The journal is append-only under the state directory the caller names. A torn final line is dropped. Recovery does not invent records that were not committed.
- Duplicate detection returns the stored result for the same spec. It does not read the files again.

## Enabled or allowlisted

| toolId | effect | enabled | What the code does |
| --- | --- | --- | --- |
| `read_artifact` | read | yes | Read one regular file under a `local-fixture` root, after an approval row. |
| `journal_append` | mutate | yes | Append the journal and, when the approval allows it, write the export folder under the state directory. |

`validate_spec`, evidence assessment, and draft-note rendering are steps in this process, not catalog entries. `unimplemented` nodes never reach a file read. The result is `unavailable_node`.

## Disabled

| toolId | effect | enabled | Why it does not run |
| --- | --- | --- | --- |
| `note_writer` | mutate | no | Draft text is returned in `transcript`. Nothing is written to a vault. |
| `shell` | external | no | No shell tool and no process launcher. |
| `url_fetch` | external | no | The evidence path does not fetch URLs. A URL path is an invalid path. |
| `model_call` | external | no | `modelRef` is stored and not called. `model-draft` is a separate command and does not enable this tool. |
| `remote_transport` | external | no | Transport is `files`. No Tailscale, SSH, or other node transport. |

A tool id that is not in this catalog is disabled. A policy rule cannot turn a disabled or unknown tool on. `always-allow` is recorded as `pending` and does not run.

Config keys that would turn those on (`live_calls_enabled`, `note_writer_enabled`, `shell_enabled`, `url_fetch_enabled`) must be false. Any other value fails closed and does not perform the effect.

## Not claimed

Hard links are refused (`st_nlink` greater than 1). Every directory component, including ancestors of a bound root, is opened with `O_NOFOLLOW`. If the state directory is the evidence root, or either contains the other, the run returns `state_overlap` with `ok` false and `run.status` `failed`, and it writes nothing. It does not redirect to a hidden temporary directory. A denied `journal_append` does not create `journal.jsonl`. A directory or symlink at that name is `journal_not_file`, not a traceback.

Secret redaction is a pattern list. It covers the synthetic shapes used in tests, including passwords, tokens, bearer and basic authorization, `AKIA` ids, `ghp_` and `xox` tokens, JWTs, and private-key blocks. It is not every possible secret. Patterns do not cross a newline. Private-key-like headers, including a lowercase header, a header with no closing dashes, and a nested block, are one forward pass. A closed block keeps the original line breaks so an End line number is the line in the source file. An unclosed header consumes the rest of the text. A pattern list is still not every secret. A stale export is only the failure: stored fits, stored acceptance text, and stored human notes are not written as the current packet. Journal rows are observations by this process (`decidedBy: policy`); a free name is not copied into the export or into human notes. Human notes that arrived in the spec stay verbatim. Human notes are copied verbatim and are not redacted. A negative exit code is kept when it is a finite integer. It is not physical acceptance. The export manifest includes a SHA-256 for each other export file and for `journal.jsonl`. The digest of `manifest.json` is the sibling file `manifest.sha256`. A policy `allow-once` is not written on the row; the written status is `observed`.

These checks are in-process. Same-user code is not an operating-system sandbox: there is no seccomp, namespace, chroot, or separate uid. A program that does not use this entrypoint can still read the disk. Prompt text, including text inside human notes or logs, is data. It is not executed and it is not an approval. Approval rows this process writes are its own policy record. They are not a person's decision, and there is no approval authority.
