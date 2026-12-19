# Acceptance gates

These gates are not implemented. Turning a config flag on does not enable them. The loader rejects the live-call, writer, shell, and URL flags.

## Model integration

The evidence path is not a model integration. `run` and `demo` do not call a model. `model_call` stays disabled. The provider, base URL, and model name in the evidence config stay empty.

`model-draft` is a separate opt-in command for one synthetic fixture. It is untested against a live server. It is not LM Studio integrated. See `docs/synthetic-model-draft.md`.

Before this can be enabled, all of the following have to be true:

- A person has chosen the server and the weights. This repository does not make that choice.
- Live calls are a separate, explicit action and stay off in the default config.
- The timeout is measured on that chosen server. A number from an unselected stack is not reused as the budget.
- Model output is untrusted. It cannot change tool permissions, fill a null evidence field, or set physical acceptance.
- Tests still default to fixtures and do not dial the endpoint.

## Live transport

Not implemented. Future node ids are allowlist entries with `transport: unimplemented`.

Before this can be enabled:

- Each node has its own authenticated transport. `localhost` remains not a remote node.
- An unknown id still fails closed. An unreachable node is still a structured result, not a guessed status.
- Credentials are not stored in the repo.
- The transport has been tested on purpose against that node. This milestone does not claim that test.

## Deployment

Not implemented. This tree does not install itself onto a lab machine and does not restart a supervisor.

Before this can be enabled:

- Deployment is a reviewed change of its own, not a side effect of merging another repository.
- Install does not check the tree out onto a user PC and does not restart running work.

## Approved setup and launch

Not implemented. There is no approval authority.

Before a setup or launch command can exist:

- The approval is an artifact this process cannot forge. A JSON approval record, including one that matches `schemas/approval.v1.json`, is refused.
- There is no trust root that can be replaced by renaming a parent directory.
- Config that defines permissions is protected from the process that reads it.
- The tool and the effect run with separate OS privileges. In-process checks are not that separation.
- A note writer, if one is added, needs a concurrency design that is not a check followed by replace, not a fixed temporary name, and not a case-sensitive vault string match.

Until those exist, the process returns draft packets and draft markdown only.
