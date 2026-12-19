# Architecture

Milestone 1 is one headless process. It validates a spec, reads allowlisted files, and returns draft packets. A later management UI can read that same result. It does not need a second worker core, and this milestone does not build the UI.

## Supersession

The committed build plan says the roster runs with no Docker, against one named local model server and harness. Both lines are superseded:

- Model loading and serving are not decided. No server and no weights are selected. The example config keeps an empty provider, an empty base URL, and an empty model name. Live calls are disabled. This program has no HTTP client.
- Docker is an option under review. It is not approved for installation. Nothing in this milestone installs Docker, starts a container, or changes a machine.

The plan file itself is unchanged apart from a pointer at the top. The attached planning copy differs from the committed file in two places: it names three upstream app repositories, and it describes the Author role as a writing assistant, editor, and copywriter. Those repositories are design sources only. They are not imported.

## What this process is

Python 3.12.3 is the interpreter on the machine used to write and run the tests (`python3 --version`). Its license file at `/usr/lib/python3.12/LICENSE.txt` is the Python Software Foundation License Version 2. That license is permissive. This repository does not modify Python, and it stays Apache-2.0. The program uses the standard library only. PyYAML 6.0.1 (MIT) is installed on that machine and is not imported. Config is JSON.

The entrypoint is `python3 -m shadowclone`. Permission checks run in the tool functions before a read or a journal append. There is no system prompt and no model call, so a prompt is not the security boundary. The same-user process is not an operating-system sandbox. A program that does not use this entrypoint can still read the disk.

Public pages for three Axiom pull requests returned 404 on 2026-11-07, so those pages were not copied. The reader and the journal are written against the failure modes named for this milestone: a JSON file is not an approval; there is no trust root to replace; config is not protected and is not treated as one; there is no OS separation claim; notes are not written, so there is no check-then-replace race, no fixed temp file, and no case-sensitive vault write. Vault-like path components are still rejected with a case-insensitive compare.

## Runtime options that were inspected and not used

| Candidate | What was inspected | License read | Why it is not the milestone 1 core |
| --- | --- | --- | --- |
| grok-build | Not installed (`grok` was not on `PATH`). Public README and `LICENSE` at `https://github.com/xai-org/grok-build`. Rust is installed (`rustc 1.83.0`) but this repo does not build it. | Apache-2.0 for the first-party `LICENSE` fetched from `main`. The project says third-party and vendored code keep their own licenses. | It is a model-driven tool loop with shell and web tools. Milestone 1 has no model and no shell. It was not run. |
| Hermes Agent | Not installed. Docs cited in the comparison below. | MIT, Copyright (c) 2025 Nous Research, from `https://raw.githubusercontent.com/NousResearch/hermes-agent/main/LICENSE`. | A model tool loop with a terminal tool. Useful as a later candidate, not as this core. Not run. This is Nous Research's Hermes Agent, not the Harness commercial CI product. |
| `@grok/agent-sdk` | Not installed in this repo. The local skill description says it discovers `bot/agent.ts`, serves over HTTP, and needs a model credential for turns. | No license file for the package was on disk, so it was not adopted. | A model-turn framework. Milestone 1 does not take model turns. |
| Node.js 22.23.4 | Present. No package was added. | Not used. | A second runtime would be larger than the standard library for a deterministic read. |
| OpenBot, OpenMausBot, Rakazo | Public homepages and `LICENSE` files only. Not cloned, not vendored, not submodules, not dependencies. | OpenBot: PolyForm Noncommercial 1.0.0. OpenMausBot and Rakazo: Apache-2.0. | Desktop or roster apps. Their UI and branding are not copied, and their frameworks are not combined into this process. |

No compatibility is claimed for a candidate that was not executed.

## Three layers

These stay separate.

1. **Inference server and model loading.** Undecided. The config slot is empty. This process never loads a model.
2. **Agent tool loop.** Not part of milestone 1. The pipeline order is fixed in code: validate, read, assess, return drafts.
3. **Tool-execution isolation.** In-process allowlists, size and time caps, and a state directory. Not a container, not a separate user, and not a claim that the host is sandboxed.

## Comparison of later runtime placements

This comparison is documentation. It does not select a server, install software, or record a benchmark. No model endpoint was contacted, including any port on localhost.

### (a) Host model server and a native or WSL harness

LM Studio's developer docs describe a local API server. `https://lmstudio.ai/docs/developer/core/server` says the server can be started from the Developer tab or with `lms server start`, on localhost or on the network, and that clients can use OpenAI-compatible endpoints. `https://lmstudio.ai/docs/developer/openai-compat` lists `/v1/chat/completions` and shows a client `base_url` of `http://localhost:1234/v1` as an example. `https://lmstudio.ai/docs/developer` also describes `llmster` as a headless daemon started with `lms daemon up` and `lms server start`. Server settings at `https://lmstudio.ai/docs/developer/core/server/settings` include just-in-time loading and "Only Keep Last JIT Loaded Model" to limit how many models stay resident. Authentication is off unless it is turned on (`https://lmstudio.ai/docs/developer/core/authentication`).

That is a host inference server. It is not a harness, and it is not selected here. The documented example port is not written into this repo's config.

A native or WSL harness would be a separate process that calls whatever server is later chosen. Hermes's Windows guide (`https://hermes-agent.nousresearch.com/docs/user-guide/windows-native`) says the CLI runs on Windows 10 and 11 without WSL and without Docker, and that local servers are reached from Windows or, for WSL, via WSL networking. Its WSL guide says the CLI and tool runtimes live inside the Linux VM while Windows programs live outside it, so a call to a host model server crosses that boundary.

### (b) Host model server and a container harness

The inference server stays on the host. Only the tool loop moves into a container.

Docker's networking page (`https://docs.docker.com/desktop/networking/`) says a container reaches a host service at `host.docker.internal`, and that publishing a container port with `-p` makes that port available on the host's localhost. Hermes's Docker page says the same split from the harness side: inside the Hermes container, `localhost` and `127.0.0.1` are the container itself; a host inference server on macOS or Windows is configured as `http://host.docker.internal:8000/v1`, while a server in another container is addressed by container name (`https://hermes-agent.nousresearch.com/docs/user-guide/docker`).

So a container harness does not see the host's localhost as its own localhost. That routing has to be explicit. It was not tested here.

### (c) Container model serving

Container serving is not adopted. The sources disagree with each other, and they do not show a selected model on this machine.

`https://docs.docker.com/ai/model-runner/` says Docker Model Runner can serve OpenAI-compatible and Ollama-compatible APIs. On Linux it says the engines run inside a container. On macOS and Windows it says the engines do not run inside a container; they run in a sandboxed environment (Job Objects on Windows). The same page says the Model Runner API is not authenticated, and any client that can reach it can pull, load, and run models.

`https://docs.docker.com/ai/model-runner/inference-engines/` says, in its comparison table, that vLLM's platforms are "Linux x86_64 only". Later on the same page, the vLLM support table lists "Windows with WSL2" and "NVIDIA CUDA" as "Supported (Docker Desktop 4.54+)". llama.cpp is listed for Windows x64 with NVIDIA CUDA when the driver is 576.57 or newer. Those statements were not resolved by running either engine.

NVIDIA's CUDA on WSL guide (`https://docs.nvidia.com/cuda/wsl-user-guide/`) says CUDA on WSL requires WSL 2, Docker is supported with the NVIDIA Container Toolkit, CUDA Toolkit 13.x supports Turing and later, and with that toolkit only `--gpus all` is supported. Docker's Windows GPU page (`https://docs.docker.com/desktop/features/gpu/`) says `--gpus` passthrough to Linux containers is available on the WSL 2 backend and shows an nbody sample. That shows a CUDA container path. It does not show that any particular weight file fits in VRAM beside a live solver.

No model was loaded. Usefulness for the shared CFD machine is not established. The workstation's GPU was not checked against the Turing-and-later line in the CUDA on WSL guide.

## Hermes Agent, as a later harness candidate

Hermes Agent was not installed and was not run. "Verified" means the cited page says it. It does not mean this repository exercised it.

| Question | Status | Source |
| --- | --- | --- |
| OpenAI-compatible endpoint | Verified, as a documented config path. The custom provider is "any other OpenAI-compatible endpoint." `lmstudio` is a separate named provider in their example, defaulting to `http://127.0.0.1:1234/v1`. | `https://hermes-agent.nousresearch.com/docs/developer-guide/adding-providers` and `https://github.com/NousResearch/hermes-agent/blob/main/cli-config.yaml.example` |
| Tool calling | Verified as a harness feature that is detected per provider ("vision, streaming, and tool use"). Not verified for an unnamed local model, because no model was loaded. | `https://hermes-agent.nousresearch.com/docs/integrations` |
| CLI / headless | Verified. `hermes chat -q` is a single query. `hermes serve` is described as starting the backend headless. | `https://hermes-agent.nousresearch.com/docs/user-guide/skills/bundled/autonomous-ai-agents/autonomous-ai-agents-hermes-agent` and `https://hermes-agent.nousresearch.com/docs/reference/cli-commands` |
| Permissions and allowlists | Verified as a product feature, and not an OS sandbox. Toolsets select tools (`hermes chat --toolsets`). Dangerous commands can prompt, and `command_allowlist` can persist a pattern. The security page says deny rules are "not a complete shell interpreter or an OS capability sandbox." The same page says dangerous-command checks are skipped for several container backends because the container is treated as the boundary. | `https://hermes-agent.nousresearch.com/docs/reference/toolsets-reference` and `https://hermes-agent.nousresearch.com/docs/user-guide/security` |
| Persistence | Verified. Sessions are stored in `~/.hermes/state.db`. The Docker guide says `/opt/data` holds config, sessions, and memories, and it warns that SQLite WAL on a Windows bind mount can corrupt. | `https://hermes-agent.nousresearch.com/docs/user-guide/sessions` and the Docker page above |
| Approval model | Verified as configurable (`manual`, `smart`, `off`, plus a YOLO bypass). Not an external signature and not an authority this milestone can reuse. | Security page above |
| License | Verified MIT, as fetched. | Raw `LICENSE` URL above |
| Windows, WSL, container | Verified as documented install paths: native Windows without Docker, a WSL2 guide, and a Docker guide. Not run on the agent host or the workstation. | Windows native guide, WSL guide, Docker guide |

## Cost, routing, and the shared machine

Docker Desktop's Windows install page says the WSL 2 backend needs 8 GB of system RAM and hardware virtualization (`https://docs.docker.com/desktop/setup/install/windows-install/`). The WSL 2 backend page says Docker requests the CPU and memory it needs because WSL 2 allocates memory dynamically (`https://docs.docker.com/desktop/features/wsl/`). Settings for a memory limit in the Desktop UI apply to Mac, Linux, and Windows Hyper-V; on WSL 2 the memory limit is the WSL 2 utility VM (`https://docs.docker.com/desktop/settings-and-maintenance/settings/`). Microsoft's WSL config page says the default `[wsl2] memory` is 50% of Windows memory (`https://learn.microsoft.com/en-us/windows/wsl/wsl-config`). Resource Saver on WSL pauses the engine inside the `docker-desktop` distribution and does not reduce memory use, because Docker does not own the WSL VM (`https://docs.docker.com/desktop/use-desktop/resource-saver`).

Docker Desktop is not a model server. Model Runner is a separate feature, and on Windows its engines are not containers. It is also not a full security boundary: Hermes's own security page says command deny rules are not an OS sandbox, and Model Runner's page says its API is unauthenticated. This comparison did not find a Docker page that calls Desktop a complete security boundary.

GPU memory is the physical GPU's memory. The inference-engines page documents `gpu_memory_utilization` with an example of `0.9` for vLLM, which is a large share of the card. No utilization was measured on the agent host's GPU or on the workstation's GPU. Those cards also run, or can run, live CFD. A second GPU user on the same card contends with that work. This milestone did not measure a serialized request rate. LM Studio's "only keep the last JIT model" setting is a documented way to avoid leaving several models resident; it is not a benchmark.

Install and upkeep are also not free. Docker Desktop adds a WSL integration and an engine to patch. Hermes's native installer clones a checkout and bootstraps a Python environment; its Docker image is a different artifact with a persistent volume and the WAL warning above. None of that was installed here.

Reproducibility for milestone 1 is the standard-library tree, `python3 -m unittest`, and `python3 -m shadowclone bundle-check`, which hashes the listed files and prints the checkout's `HEAD`. It does not depend on an image digest. A container image can pin a later harness, but that pin does not exist until someone builds and records it.

Localhost routing, in short: a service bound in WSL is reachable from Windows `localhost` when `localhostForwarding` is true, which Microsoft's page says is the default. A container's localhost is the container. Publishing a port, or using `host.docker.internal`, is a separate hop. This program does not open any of those hops. An unknown node id and an unimplemented node are structured results. `localhost` is rejected if a config tries to use it as a remote node.

## Recommendation

The later placement adopted for this project is a host model server plus a native or WSL worker. Docker is deferred. It is not installed here, and this milestone does not start a container.

LM Studio is the preferred host server. Its base URL, model name, and weights are still undecided, so the example config leaves `provider`, `base_url`, and `model_name` empty. Nothing in this process calls them. This was not live-tested against a model server.

This code needs Linux interfaces: `fcntl`, `/proc/self/fd`, `O_DIRECTORY`, and `dir_fd`. Native Windows fails at import. WSL was not run for this review, so this document does not claim a WSL test.

(b) and (c) stay deferred with Docker. A container harness would still need `host.docker.internal` rather than container localhost, and container model serving was not shown to be the right path for the shared CFD machine. The owner still chooses the weights and when a model call may be turned on. Milestone 1 does not make that call.

## Records this milestone writes

Milestone 1 records follow the borrow-now list from the bot-interface design note. They are this worker's own records. The three-repo survey is not copied into this repository, and none of those applications is vendored.

A later management UI reads the result object and the export folder. It does not need a second worker core. The deferred roster, approval-card UI, computers, browsers, Docker sandboxes, and activity panel are not implemented.

| Record | Fields this worker writes | Milestone 1 behavior |
| --- | --- | --- |
| Bot identity | `botId`, `name`, `role`, `instructionsPath`, `instructionsHash` | One bot, `evidence-assistant`. The id is not a provider or CLI name. Instruction path and hash are null. `botId` is on the run, every event, every approval, and the escalation packet. |
| Tool catalog | `toolId`, `effect` (`read`, `mutate`, or `external`), `enabled` | Closed list. Unknown or disabled tools do not run. No marketplace. |
| Run | `runId`, `idempotencyKey`, `status`, `startedAt`, `completedAt`, `error` | `status` is `completed`, `failed`, `needs-input`, or `timed-out`. The same idempotency key does not start a second run. |
| Event | `seq`, `runId`, `kind`, `at`, `summary` | `kind` is `message`, `tool.called`, `tool.completed`, `approval`, or `status`. `seq` is per bot and is not reused. `summary` is redacted and is not the artifact body. |
| Approval | `requestId`, `runId`, `toolId`, `summary`, `status`, `decidedBy` | Rows are observations that a tool ran. A policy file may still say `deny` or `allow-once` for an enabled tool; the written status for a run is `observed`, not `allow-once`. `always-allow` stays `pending` and does not run. `decidedBy` is `policy` or null. `person` is not in the schema. Nothing reads the row as a grant. |
| Escalation | `escalationId`, `goal`, `attempts`, `failure`, `needed`, `status`, `writeBackPath` | One stored packet per finished run. `status` is `stored`. It is not sent and it grants no tools. |
| Skill document | `name`, `description`, `path`, `hash`, `origin` | The shape exists. The list is empty. No skill file and no skill script is written. |
| Export folder | `manifest.json`, `transcript`, `events.jsonl`, `approvals.jsonl`, `escalations.jsonl` | One run, one folder under the state directory. A finished manifest is not rewritten. |

These boundaries are fields with no implementation behind them:

- Transport is `files`. The result does not name HTTP, a websocket, or a desktop IPC channel.
- A pending approval has no person attached. The policy file is the only decider in this milestone.
- `modelRef` copies the provider, base URL, and model name from config. Those values stay empty until a server is chosen. Nothing calls them. LM Studio is the preferred later server; that preference is not a filled-in URL.
- Escalation `destination` and `writeBackPath` are null. The packet is stored and not delivered.
- There is no peer list, channel, or chief. More bots would reuse `botId` on the existing rows.

OpenBot, OpenMausBot, and Rakazo stay design sources. They are not dependencies. Their branding and UI are not copied.

## Review limits that stay

An independent review of `66e00095ab510e30bd1e055850cd5eb21b46129e` is addressed in the offline process. Same-user code is still not an OS sandbox: there is no seccomp, mount namespace, chroot, or separate user. The adversarial suite skips that check, and it skips a torn read of a file changed while it is being read. The content hash is the bytes actually read.

Process-issued rows are `status: observed` and `decidedBy: policy`. There is no external approver. The row is not a grant of acceptance, a design constraint, or a new tool. `physical_acceptance` stays null, and `evidence_meaning.solver_succeeded` stays null. `ok` means the listed evidence is mutually consistent. A replay re-reads the artifact files. When the bytes match, the returned packet is that fresh read, not the stored journal object, and the export is that fresh packet. If the bytes differ, the result is `stale_evidence` with `ok` false. A rejected parse, including an empty file, stays an error on a fresh run and on recover. A journal row is used only when a fresh read of that file has the same hash. A hash stored beside the journal is not a trust root. A state directory that overlaps an evidence root returns `state_overlap` with `ok` false and writes nothing. A denied journal write does not create `journal.jsonl`. The export manifest hashes `journal.jsonl` with the other export files. The digest of `manifest.json` is the sibling `manifest.sha256`, because that digest cannot live inside the bytes it hashes. Unrecognized supervisor status text is a conflict, not `complete`. Redaction is still a pattern list, not every secret, and it does not cross a newline.

## Safety choices that stay deferred

- No note writer. Draft markdown is returned. A writer would need a concurrency design this milestone does not have.
- No approval authority and no trust root.
- No live model call, including when a base URL is later typed into config, until the model gate in `docs/acceptance-gates.md` is actually met. The current loader rejects `live_calls_enabled: true` and never opens a socket.
- No transport implementation. Future node names in the example config are comments and allowlist ids only.
