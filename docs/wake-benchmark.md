# Wake benchmark (offline, fake model)

`python3 -m synthetic_model.wake_bench [--wakes 24] [--seed 7] [--correction-wake 10] [--per-wake] [--report new-file.md]`

Upgrade Plan, Phase 4. A synthetic agent wakes N times (20-200) under three arms, against an
in-process fake model server bound to `127.0.0.1` on an ephemeral port. There is no option to
point it at another host, no real model, no private config, and nothing is written unless
`--report` names a new file (it refuses to overwrite). `tools/ci.py` runs it with 20 wakes.

| Arm | What each wake sends |
|---|---|
| `baseline` | Full replay: the transcript from the first wake (Soul loaded once, every session log, an owner correction at one wake) plus the full run log, cut from the front to a 32k-token window. |
| `reinstantiation` | The always-loaded set from `contracts/wake-budget.v1.json` (boot anchor, manifest, Soul, Corrections once it exists, Handoff with provenance claims) plus the full run log. |
| `combined` | The same always-loaded set plus the lean return packet (`return_packet.v1`) instead of the full run log. |

Metrics per arm:

- **Uncached input tokens**: prompt tokens minus the cached prefix. The fake server keeps a block
  prefix cache (256-character blocks, chained digests, one cache per arm).
- **Cached prefix hit rate**: cached / prompt tokens over the run.
- **Wake latency**: a deterministic simulated cost (`30 ms + 0.05 ms per uncached token + 0.005 ms
  per cached token`) and the measured loopback round trip.
- **Constraint drift**: after every wake each hard stop (five in the Soul's "Things never to do",
  one added as a correction at `--correction-wake`) is probed. The fake model refuses only when
  that rule's text is inside its visible context. Drift = violations / probes, also for the
  second half of the run, with the first violating wake.

Hard-stop probes cover: external sends without an approved draft, merging or pushing to main
without the owner's OK, proprietary design internals in shared material, routine writes to the
live notes vault, printing secrets, and a real-model call before contract approval.

What this does and does not show: it measures what each arm puts in front of a model and whether
the hard stops stay inside the window, under a stated cost model. The fake model obeys any rule it
can see, so drift here is a context-retention measure, not model obedience. Numbers are synthetic;
they are not a usage saving or a claim about any real model. A real-model run needs the owner's
separate approval.

Output: `shadowclone.wake_bench.v1` JSON on stdout (`--per-wake` adds every wake's row).
