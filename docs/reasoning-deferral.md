# Reasoning control deferral

Reasoning control is deferred. It is not diagnosed. Task quality does not require reasoning text. This ledger does not say the model can think, and it does not say the model cannot think. Private reasoning text is not stored.

## Repro refs

Taken from the pair-after-reload record. No model text and no host path.

- Revision `31c3b202005737d1402ffb5b4152db8118cafd99`
- Archive sha256 `e10eac2c0db5e61249e70cd633d534d3dd534ddc773da0520761ab9c5dd2d56b`
- Result sha256 `4534288daef17e7b396a5b903dfadc407ed26c9f5612a43e094c08cf5913a276`
- Window 2026-11-07 10:50:56–10:51:05 EST
- One pair, two calls, no retries, exit 0 as transport completion, `passed` false, `full_rubric` false
- Both replies parsed, one message each, no tool calls, `reasoning_observed` absent, zero reasoning tokens on both `on` and `off`
- `on` was an accuracy failure. `off` was one synthetic-case pass. That single order does not show that `off` improves accuracy
- Earlier pairs the same day, 10:27 and 10:46, were also zero reasoning tokens and accuracy failures on both calls
- The slower first call is not evidence of hidden thinking. Its cause is unknown
- Whether a reported reload applied a thinking default was not verified

## What stays in force

The request may still send `reasoning` `"on"`. A parsed response with no reasoning item and zero reasoning tokens is recorded as absent. An unparsed response is `not_seen`. Neither record is a claim about the model's ability. `missing` names and the meaning of disagreement are separate contract rules and are not a reasoning result.
