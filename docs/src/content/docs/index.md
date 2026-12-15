---
title: brnrd
description: Local coding agents, reachable from anywhere, with continuity across runs.
---

**Local agents go brr. From anywhere.**

A co-maintainer that lives on your machine: survives reboots, remembers who it
is, works both your Claude and Codex subscriptions, and leaves receipts —
commits, pull requests, a card you can read. Not a session you reopen: a
resident with continuity across runs.

Needs a machine that's on: a laptop that doesn't sleep, a Mac mini, a home
server, or [a $5 VPS](./guides/vps-install/) (about ten minutes to set up).

<!-- support:docs-intro -->
Send a task from Telegram, Slack, GitHub, the web, WhatsApp or Signal. Watch the progress card
change while the agent works. Correct course at runner boundaries. Get a
branch, a pull request, or an answer back in the same thread.
<!-- /support -->

brnrd is **not another coding agent**. It runs the CLI agents you already
chose, locally and under your rules, and gives each repo a resident with
continuity across runs.

## Shells and doors

<!-- support:shells -->
Bundled coding-agent shells: Claude Code (`claude`), Codex (`codex`), Grok Build (`grok`), Mistral Vibe (`vibe`). Sign in to at least one on the machine that runs brnrd.
<!-- /support -->

<!-- support:doors -->
| Self-hosted door | Code shipped | Hosted configuration |
| --- | --- | --- |
| Telegram | yes | deployment dependent |
| Slack | yes | self-hosted only |
| GitHub | yes | deployment dependent |
| Web dashboard | yes | built in |
| WhatsApp | yes | deployment dependent |
| Signal | yes | self-hosted only |

Code shipped does not mean configured or healthy. Each self-hosted door needs its own setup; brnrd.dev reports its current hosted configuration separately.
<!-- /support -->

## The loop

<!-- support:docs-diagram -->
```text
you · Telegram / Slack / GitHub / dashboard / WhatsApp / Signal
                               │
                               ▼
                          a small gate
                               │
                               ▼
            brnrd daemon · your machine · your repo
                               │
                  Claude · Codex · Grok · Vibe
                               │
                               ▼
                    progress · replies · git
```
<!-- /support -->

Your checkout, `.git`, and run execution stay on your machine; with
`brnrd account connect`, dashboard publishing continuously mirrors derived
project knowledge—including any code quoted there—to brnrd.dev, but it does
not read your source tree. Read [Security & privacy](./security/) before
opening a gate.

**Self-hosted gates and local execution are free, with no brnrd account
required.** `brnrd account connect` layers a managed account on top — one
account across repos, continuity, and the live dashboard — without moving
where runs execute. See [Connect](./getting-started/connect/) to compare the
two doors.

## Start here

<!-- support:install/main -->
```bash
curl -fsSL https://brnrd.dev/install | sh
```
<!-- /support -->

<!-- support:install/npm -->
```bash
npm install -g brnrd
```
<!-- /support -->

```bash
brnrd --version
```

1. [Check the prerequisites](./getting-started/prerequisites/) — terminal, GitHub,
   and one coding-agent CLI.
2. [Install brnrd](./getting-started/install/) — the full picture, including
   what it puts where and how it updates.
3. [Choose a managed or self-hosted connection](./getting-started/connect/).
4. [Send your first task](./getting-started/first-task/).

## Current posture

brnrd is **alpha software, already used to build itself**. The resident loop,
local daemon, managed Telegram path, live dashboard, runner switching,
worktree/Docker execution, and git handoff are real. Public docs,
multi-project proving, managed billing/failover, and some operational polish
are still release work.

If you want a quiet appliance, wait. If you want a local agent coworker with a
remote door and are willing to report sharp edges, start with the install.

Source: [hugimuni-labs/brnrd](https://github.com/hugimuni-labs/brnrd). Managed service information:
[brnrd.dev](https://brnrd.dev).
