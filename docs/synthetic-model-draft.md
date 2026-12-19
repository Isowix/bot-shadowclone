# Synthetic model draft

`model-draft` is an opt-in command. It is not `demo`, not `run`, and not `model_call`. It is untested against a live server. It is not LM Studio integrated.

The evidence path stays fail-closed. `model_call` stays disabled. Model text cannot grant a tool, change a policy, set `physical_acceptance`, set `solver_succeeded`, or overwrite an evidence export. The command writes only `untrusted-draft.md` and `request-status.json` into the scratch directory the caller passes. It reads one fixture already in the repo, `fixtures/demo/supervisor_status.txt`. It does not ingest an arbitrary file.

## Calls this client will make later

Only these two shapes are valid:

- `GET {base}/models`
- `POST {base}/chat/completions`

`GET {base}` and `GET /v1` alone are not calls. The request body sets `max_tokens` to 128. The client timeout is 5 seconds.

Later local defaults, written here and in the command, and not contacted by this commit:

- base URL `http://<model-host>:1235/v1`
- model id `gemma-4-e4b-it-heretic`

Bypass a proxy for that exact host:

```bash
export NO_PROXY=<model-host>
export no_proxy=<model-host>
```

The client also opens that host with an empty proxy handler, so a proxy environment does not receive that one host.

## Offline test

```bash
python3 -m unittest tests.test_model_draft -v
```

The tests use a local mock at `http://127.0.0.1:9/v1`. They do not dial `<model-host>`.

## Later WSL command, not run

```bash
export NO_PROXY=<model-host>
export no_proxy=<model-host>
python3 -m venv --without-pip /tmp/sc-venv
/tmp/sc-venv/bin/python -m shadowclone model-draft \
  --scratch-dir /tmp/shadowclone-model-scratch \
  --confirm-synthetic
```

Without `--confirm-synthetic` the command refuses and opens no socket. `demo` never calls this command.

## What this commit did not run

- No connection to `http://<model-host>:1235`, `http://<model-host>:1235/v1`, `localhost:1235`, or any other model endpoint
- No `GET /v1/models` and no `POST /v1/chat/completions` against `gemma-4-e4b-it-heretic`
- No WSL run
- No CFD, vault, node, or supervisor contact
- No weight download, no GPU step, and no firewall change
- No proof that `NO_PROXY` works on a real proxy
