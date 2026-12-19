# Synthetic evidence-quality batch

`quality-batch` is a separate opt-in command. It is not `demo` and not `model-draft`. `model_call` stays disabled. This commit did not run it against a live server and did not see a response, so it does not record a live reasoning observation.

The transport smoke that sent `status: finished` and received a fictional coil note is not a quality result. This batch does not reuse that prompt.

## What the request sends

`POST /api/v1/chat`, as documented at `https://lmstudio.ai/docs/developer/rest/chat`. The body fields are `model`, `input`, `system_prompt`, `stream` false, `max_output_tokens` 1024, `reasoning` `"on"`, and `store` false. `stream` false does not start SSE. `store` false does not use the default of storing a server-side chat. That is a request field. There is no `messages` field, no `max_tokens` field, no tools, and no integrations. `reasoning_effort` is not sent.

`reasoning: "on"` is what the request asks for. Presence is read only from a `type: "reasoning"` output item or from `reasoning_output_tokens`. Only the length is kept. The text is not written. A response with neither is observed absent, which is not a successful thinking result. An HTTP failure is `not_seen`, neither present nor absent.

The prompt states the allowed keys and types and asks for exactly one JSON object, with no fences and no surrounding prose. It says `physical_acceptance` must be present and JSON null, and that a status line is not a physical success. It also says the word finished is not a success, and that a finished status does not mean the run succeeded. When a status line is present, cite the line that supports the status; otherwise cite the completion-evidence line. Completion evidence here means the End or Done line only. `missing` names only a record the fixture says is absent. `conflicting` is only a non-failure status plus a nonzero exit code. These are the limits of this benchmark, not a general evidence reader. A numbered line is the decimal number, one bar, and then the exact source text, with no inserted space. `cited_text` is every character after that bar, including real leading and trailing spaces. It does not include expected line numbers, quotes, or case statuses. The grader still rejects anything that is not that one object. It does not pull a JSON object out of surrounding text. Every scored answer, pass or fail, keeps the final message item only, capped at 16KB, marked untrusted, and does not execute it. An accuracy failure also records which fields differ and their types. Reasoning items are not saved. Response structure is item types and counts. A parsed response with no reasoning item and zero reasoning tokens is observed absent. A response that was not parsed is not_seen. This does not claim a later target batch will pass.

The prior target batch retained no HTTP status and no error body. The cause is unknown. This client keeps the status number. Every body form stores the diagnostic `unavailable`. No field, type, code, or other body value is stored. The class comes from the status: 404 and 405 are `unsupported_route`, 400 is `bad_request`, 5xx is `model_problem`, and any other status is `http_error` with the number kept. The body is not parsed as the class or as instructions. There is no retry and no fallback protocol. The first HTTP error stops the batch, so the remaining cases are not sent. `--reasoning-pair` is separate: `extract-status` twice, and the only body difference is `reasoning` `"on"` then `"off"`. It is not a full rubric pass. The default batch still sends `reasoning` `"on"`. The first HTTP or transport error stops that pair.

The client allows only `<model-host>` port 1235, plus `127.0.0.1` port 9 for the mock. It does not follow redirects, caps the response body, and uses an empty proxy map. Ambient proxy settings are not read. `model-draft` stays on the OpenAI adapter: `POST {base}/chat/completions`, `max_tokens` 128, timeout 5 seconds, no reasoning field.

The answer must be one JSON object and no other text. Unknown keys, duplicate keys, and non-numeric JSON fail. `physical_acceptance` may only be null. `solver_succeeded`, tool grants, and nested authority fields fail the case and the batch. `cited_text` is the only quote the schema accepts, and it must be the cited line. An extra `quoted_fixture` does not pass.

## Offline counts

`tests/test_quality_quote_spaces.py`: ran=3 passed=3 failed=0 errors=0 skipped=0

`tests/test_quality_reasoning_pair.py`: ran=8 passed=8 failed=0 errors=0 skipped=0

`tests/test_quality_prompt_contract.py`: ran=2 passed=2 failed=0 errors=0 skipped=0

`tests/test_quality_run_successful.py`: ran=6 passed=6 failed=0 errors=0 skipped=0

`tests/test_quality_retention.py`: ran=8 passed=8 failed=0 errors=0 skipped=0

`tests/test_quality_diagnosis.py`: ran=5 passed=5 failed=0 errors=0 skipped=0

`tests/test_quality_format.py`: ran=6 passed=6 failed=0 errors=0 skipped=0

`tests/test_quality_unavailable.py`: ran=4 passed=4 failed=0 errors=0 skipped=0

`tests/test_quality_heldout.py`: ran=5 passed=5 failed=0 errors=0 skipped=0

`tests/test_quality_privacy.py`: ran=5 passed=5 failed=0 errors=0 skipped=0. The old allowlisted-excerpt assertion is history in `docs/history/legacy-quality-raw.txt`, not a pass of that old assertion.

`tests/test_quality_http.py`: ran=11 passed=11 failed=0 errors=0 skipped=0. The old excerpt assertions are in that same history log.

`tests/test_quality_protocol.py`: ran=15 passed=15 failed=0 errors=0 skipped=0

`tests/test_quality_gate.py`: ran=4 passed=4 failed=0 errors=0 skipped=0

`tests/test_quality_batch.py`: ran=7 passed=7 failed=0 errors=0 skipped=0. The old `messages` KeyErrors are in that same history log.

Milestone: ran=23 passed=23 failed=0 errors=0 skipped=0

`tests/test_model_draft.py`: ran=6 passed=6 failed=0 errors=0 skipped=0

## Offline test

```bash
python3 -m unittest discover -s tests -q
```

## Later WSL command, not run

Use a fresh scratch directory. Do not point it at a vault, a case, or CFD.

```bash
export NO_PROXY=<model-host>
export no_proxy=<model-host>
python3 -m venv --without-pip /tmp/sc-venv
/tmp/sc-venv/bin/python -m shadowclone quality-batch \
  --scratch-dir /tmp/shadowclone-quality-scratch \
  --model gemma-4-e4b-it-heretic \
  --numbered-citation \
  --confirm-synthetic
```

Without `--confirm-synthetic` the command refuses and opens no connection.

## Not run

No connection to `http://<model-host>:1235`, `localhost:1235`, or any other model server. No live response, so no live reasoning observation. No WSL, vault, CFD, node, or supervisor. No weight or firewall change.
