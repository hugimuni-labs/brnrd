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
brnrd runs Claude Code (<code>claude</code>), Codex (<code>codex</code>), Grok Build (<code>grok</code>), or Mistral Vibe (<code>vibe</code>) on your machine.
<!-- /support -->

<!-- support:doors -->
| Door | Carried by | Code shipped | Hosted configuration |
| --- | --- | --- | --- |
| Telegram | direct Telegram gate or managed cloud gate | yes | deployment dependent |
| Slack | self-hosted Slack gate | yes | self-hosted only |
| GitHub | GitHub gate or managed GitHub App | yes | deployment dependent |
| Web dashboard | built-in web control surface | yes | built in |
| WhatsApp | managed cloud gate; no standalone WhatsApp gate | yes | deployment dependent |
| Signal | self-hosted Signal gate | yes | self-hosted only |

Code shipped does not mean configured or healthy. Each self-hosted door needs its own setup; brnrd.dev reports its current hosted configuration separately.
<!-- /support -->

Live today: <span data-support="self-hosted-live-list">Claude Code, Codex, Grok Build, Mistral Vibe, Telegram, Slack (self-hosted gate), GitHub, the web dashboard, WhatsApp (through brnrd.dev's managed cloud gate), and Signal (self-hosted gate)</span>. GitHub here is a notification and
task channel — issues and PRs in, progress and replies out — not a chat surface. This
list answers "can I self-host this" — every entry ships on `main` (checked by
`tests/test_support_matrix.py`, which fails the day this page and the gate code
disagree, after this list went stale for a full day the first time). brnrd.dev's
own hosted convenience layer answers a narrower question — has *this* deployment been
configured for a given door yet — and can legitimately show fewer doors live than this
page while a gate is finalizing setup on the hosted side. Every self-hosted door still
needs your own credentials regardless of this list (a bot token, a linked device, an
app registration) — that per-operator cost isn't what "live" answers here. The
landing's own shelf goes one step further for brnrd.dev's *own* deployment: a door can
ship and still read `ready` there — code done, no confirmed identity behind it yet (no
Signal number, no WhatsApp Business number, no Slack app) — which is the maintainer's
setup to finish, not yours to chase for self-hosting.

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

<!-- support:fence/7 -->
```bash
curl -fsSL https://brnrd.dev/install | sh     # or: npm install -g brnrd
brnrd --version
```
<!-- /support -->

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
