# Shadowclone: Build Plan

> The no-Docker requirement in this plan is superseded. See README.md and docs/architecture.md.

## Concept

Shadowclone is a **local, multi-bot roster** running on your own hardware. Each bot is a specialist with its own skills, notes and tool access. They run against LM Studio (Bonsai) with no Docker, and every machine on your private Tailscale network can reach them. When a bot hits a gap in context, instructions or confidence, it does not guess. It sends the parent bot (Grok) a compact escalation packet covering the goal, what it tried, and what failed. The answer is folded back into that bot's skills and notes so the same gap is never escalated twice. All code and documents sync to GitHub.

## Architecture

- **Model layer:** LM Studio OpenAI-compatible server on the main PC (hardware listed in the private config). Other machines connect over Tailscale.
- **Harness layer:** grok-build runs the agent loop and tool calls. An OpenBot-style roster app (OpenMausBot, Rakazo or OpenBot.run source) sits on top for multiple bots, approval cards and a headless CLI.
- **Tool layer (MCP servers):** Rhino/Grasshopper, PicoGK build runner, WSL/OpenFOAM job runner, Obsidian writer, Tailscale and network probes, web and OSINT tools, GitHub sync.
- **Memory layer:** per-bot `skills/` and `notes/` folders in the repo, plus the Obsidian vault as the shared knowledge base.
- **Escalation layer:** trigger rules, packet format, append-only escalation log, mandatory write-back into skills.

## Roster

| Bot | Job |
| --- | --- |
| Engineer (parent-bot clone) | PicoGK-Rhino skill, layer sorting and finishing routines, OpenFOAM scheduling and analysis, results fed back into model constraints |
| NetOps | Tailscale monitoring and config, software troubleshooting, maintenance, plugin coding |
| WebOps | External monitoring and maintenance of the business website and its requirements |
| Author | Book writing |
| OSINT | Open-source intelligence work |
| Librarian | Asks every other bot for updates, then updates and propagates them through the Obsidian knowledge base |

## Step 0: Repo, forks and licensing

1. Create a GitHub repo named `shadowclone`.
2. Bring each upstream project in as a vendored copy (see "How to bring upstream code in" below), not as a public fork.
3. Add `THIRD_PARTY.md` listing project, URL, license, what is used, and where it lives in the repo. Keep every upstream LICENSE and NOTICE file intact. Check each license before copying code, because "open source" varies. Heavy personal modification is fine under permissive licenses, and copyleft licenses add conditions only if you distribute.
4. Repo layout: `/harness`, `/bots/<name>/{skills,notes,config}`, `/mcp/<server>`, `/escalation`, `/docs`, `/vendor` (upstream code).

### How to bring upstream code in

A GitHub fork of a public repo is always public, and its visibility cannot be changed to private. Anything you push to such a fork is public. Forking does not expose your other private repos, but it does mean the fork itself is visible to everyone.

**Recommended: `git subtree` into the private repo.**

```
git remote add grok-build <upstream-url>
git subtree add --prefix=vendor/grok-build grok-build main --squash
```

Repeat for each project. You get one private repo and one clone, your modifications live beside your own work, and `git subtree pull` brings in upstream updates later.

**Alternative: private mirror per project.** Create an empty private repo, clone the upstream with `--bare`, then `git push --mirror` to the private repo. Add the original as an `upstream` remote to pull updates.

**Avoid:** pushing private notes, bot skills, keys or vault content to any public fork. Submodules pointing at a public fork are fine only if the fork holds nothing but upstream code. Your private repo stays private either way.

**Secrets:** keep API keys and Tailscale details in environment variables or a local secrets file listed in `.gitignore`. Add a secret scanner (for example gitleaks) as a pre-commit hook.

## Step 1: Evaluate candidates (1 to 2 days)

Run each candidate against LM Studio and score it on:

- No Docker required
- Runs natively on Windows or in WSL
- Accepts any OpenAI-compatible endpoint
- Supports custom MCP servers
- Supports multiple named bots
- Has a headless CLI mode
- License allows your intended use

Pick the base. The likely outcome is grok-build for the loop and OpenMausBot or Rakazo for the roster, but the test results decide.

## Step 2: Model and harness baseline

1. Serve Bonsai in LM Studio, bound to the Tailscale interface only.
2. Point the harness at it and confirm it chains about five tool calls reliably.
3. If it does not, compare Bonsai Q1\_0 against the Ternary Q2\_0 build before building on top.

## Step 3: Engineer bot, geometry

1. Wire in the Rhino/Grasshopper MCP.
2. Port your routines (layer sorting, finishing) into verified, tested tools.
3. Add the PicoGK build loop: write code, build, run a geometry check, retry up to a set limit.
4. Add a retrieval cheat sheet of PicoGK patterns.

## Step 4: Engineer bot, simulation

1. Build the WSL/OpenFOAM job runner: case templates, launch, status polling, result parsing.
2. Add a results-to-constraints step that writes findings into a constraints file the modelling skill reads.
3. Commit every case, script and result summary to GitHub automatically.

## Step 5: Escalation

1. Trigger rules: three failed builds, a failed geometry check, low confidence, or missing context.
2. Packet format: goal, attempts, failure, what is needed.
3. Log every escalation, and make write-back into the bot's skills mandatory.
4. Produce a weekly report of escalations by type so you can see what to move local.

## Step 6: Librarian and Obsidian

1. Build an append-only vault writer.
2. The Librarian polls each bot on a schedule for a status summary, then updates and cross-links notes.

## Step 7: Remaining bots, in priority order

1. NetOps (Tailscale tools and GitHub sync)
2. WebOps (uptime, certificate and DNS checks)
3. Author
4. OSINT (define scope and logging rules first)

## Step 8: Multi-machine access and hardening

1. Tailscale ACLs so only your devices reach LM Studio and the roster app.
2. Secrets kept out of the repo.
3. Approval cards required for destructive actions: deleting files, pushing to GitHub, touching the live website.

## Open decisions

- **Base choice:** decided by the Step 1 evaluation.
- **Concurrency:** one 27B model on the main GPU serves one request at a time well, so bots will queue. A smaller model for light bots such as the Librarian or WebOps may be worth it.
- **OSINT bot:** likely to escalate often, so it may work better as cloud-first.
