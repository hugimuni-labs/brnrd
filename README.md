<p align="center">
  <img src="https://raw.githubusercontent.com/hugimuni-labs/brnrd/main/media/brnrd-boot.gif" width="420" alt="brnrd boot sequence: underscore, b_d, br_rd, brnrd">
</p>

<h1 align="center">brnrd</h1>
<p align="center"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/brand/bd/bd-mark-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="media/brand/bd/bd-mark.svg">
  <img src="media/brand/bd/bd-mark.svg" width="120" alt="the brnrd mark: the letters b and d overlapped and XOR-ed">
</picture></p>
<p align="center"><strong>Local agents go brr. From anywhere.</strong></p>

<p align="center">
  <strong>Message it the work. Come back to a result you can check.</strong><br>
  brnrd keeps Claude Code or Codex working on the machine you leave on, reachable from your phone. Tell it the outcome once. The loom starts sessions on the CLI plans you already have, keeps a thread per piece of work, and comes back with a pull request, a file, or a written answer.
</p>

<p align="center">
  <strong>4,478 commits on main · 3,697 by the resident · 2,308 merged PRs · since March 2026 · as of 2026-12-18.</strong><br>
  <sub>This repo is built with brnrd, by brnrd; the git log is the demo.</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/status-alpha-f59e0b" alt="alpha">
  <img src="https://img.shields.io/badge/python-3.10+-3776ab" alt="python 3.10+">
  <a href="LICENSE-OVERVIEW.md"><img src="https://img.shields.io/badge/license-MIT%20%2F%20AGPLv3-2ea44f" alt="license: MIT / AGPLv3"></a>
  <a href="https://brnrd.dev"><img src="https://img.shields.io/badge/cloud-brnrd.dev-6d28d9" alt="brnrd.dev"></a>
</p>

---

Your CLI agent can already work in your repos and your shell. What it lacks is
a place to come back to. A session ends and takes everything with it.

**brnrd gives it a seat: a memory in git, a queue of work, and a line to you.**

Write from your phone. The resident reads it, opens a thread, does the work,
and answers in the same chat with a branch, a PR or a sourced answer. Leave
the machine running and take the phone.

**Still carrying review comments between Codex and Claude Code?** Bring one handoff that keeps getting stuck. We’ll reproduce it in a disposable repo and interrupt the run together. You’ll see which commit got reviewed, what resumed and where you still had to step in. [Request a 15-minute trial](https://github.com/hugimuni-labs/brnrd/issues/new?title=Trial+request%3A+review+handoff&body=I+want+to+try+brnrd+on+a+disposable+repo.%0A%0AMy+CLI+%28Codex+or+Claude+Code%29%3A+%0AWhere+I+have+to+step+in+today+%28optional%29%3A+%0A%0A%3C%21--+Public.+No+private+code%2C+personal+details%2C+credentials+or+repo+access.+--%3E). Public issue, just name your CLI. Please leave private details out.

brnrd is **not another coding agent.** It runs the one you chose, on your
machine, under your accounts.

<!-- support:reach-line -->
**Reach it from Telegram, WhatsApp, GitHub or brnrd.dev.** On this machine, use the local board or pair your own Telegram bot.
<!-- /support -->

Open the same board on your
phone through a tunnel you run, such as Tailscale: see
[your board on your phone](https://hugimuni-labs.github.io/brnrd/guides/reach/).
Everything that runs on your machine is free, including reaching it yourself.
For hosted reach through brnrd.dev, see [pricing](https://brnrd.dev/pricing).

## ✦ Install

<!-- support:fence/1 -->
```bash
curl -fsSL https://brnrd.dev/install | sh
brnrd setup
```
<!-- /support -->

The first line clones `main` to `~/.brnrd/src`, installs it editable in a
separate Python environment, and puts the launcher on PATH. It fetches the
matching board build when available; Node is needed only to build the board
from source.
`brnrd setup` picks the AI and the doors, pairs them, and waits for your first
message to reach the resident.

Rerunning the installer preserves your checkout's HEAD, branch and edits. It
prepares a new interpreter before switching the launcher, keeps the one before
it, and migrates an existing loom service with status readback. A new
install leaves service setup to `brnrd setup`. `--dev` remains an alias.
The resident receives offers from green `main` commits and chooses when to merge.

You need git and at least one signed-in agent CLI on PATH: <span data-support="shells/code">Claude Code (<code>claude</code>), Codex (<code>codex</code>), Grok Build (<code>grok</code>), or Mistral Vibe (<code>vibe</code>)</span>.
Sign in to `gh` for setup's optional private memory backup. The full walk is at
[Install](https://hugimuni-labs.github.io/brnrd/getting-started/install/#run-the-loom).

## Check how much of your plan could go unused

With [uv](https://docs.astral.sh/uv/), git, and a signed-in Claude Code or
Codex CLI on PATH, run:

```bash
uvx --from git+https://github.com/hugimuni-labs/brnrd brnrd plan-check
```

It builds this repository in a throwaway environment and installs nothing
on PATH. If brnrd is already installed, `brnrd plan-check` is the same check.

This tries each installed CLI with a saved plan sign-in once to read quota.
The CLIs may update their usual state. The check sends no prompt. Claude opens
`/usage` in an empty workspace with tools disabled. Codex uses the
`account/rateLimits/read` app-server request. The checker needs no brnrd
account or loom home and writes no files of its own.

It estimates how much of each quota window could lapse
if your average usage so far continues. If less than 10% of the window has
elapsed, or its length or reset time is unavailable, it shows how much
could lapse if you stop using the plan now.

A first run on 3 December 2026:

```text
Claude Code:
  Session: 93% left, resets in 4h 49m. 93% could lapse if usage stops.
  Week: 34% left, resets in 2d 11h. At this week's pace about 0% lapses unused.
  Week (Fable): 28% left, resets in 2d 11h. At this week's pace about 0% lapses unused.
Codex:
  Session: 26% left, resets in 13m. At this session's pace about 23% lapses unused.
  Week: 43% left, resets in 6d 4h. At this week's pace about 0% lapses unused.
```

## ✦ How it works

<!-- support:readme-diagram -->
```text
           you, from anywhere
Telegram · WhatsApp · GitHub · web chat
                   │
                   ▼
        the loom · your machine
                   │
                   ▼
      Claude · Codex · Grok · Vibe
                   │
                   ▼
        progress · replies · git
```
<!-- /support -->

Each active thread gets its own body. The loom tries your enabled CLIs in
your chosen order and paces work against the quota windows it can read.

- **The self** is the resident's memory: plain markdown in git, read at every
  wake and landed back into. You read it the same way.
- **A thread** is one piece of work: a README with the spec, the plan, the
  receipts. A message that fits none goes to the inbox.
- **A wish** is what you want from a thread, in one line, open until you accept
  the result or drop it.
- **A body** is one agent session on one thread. When its context fills, it
  writes down what matters and hands over.
- **Letters** reach a body between tool calls, PR comments included, so a
  correction lands without killing the thought in flight.
- **Waiting is parked, not polled:** the loom wakes the body when CI, a PR or
  you answer.

`brnrd loom where` prints where the home, the self and the logs are.
`brnrd loom logs` shows the loom working.

## ✦ Trust & privacy

No "military-grade" paragraph. The resident runs coding agents with their
approval prompts off (`--dangerously-skip-permissions`,
`--dangerously-bypass-approvals-and-sandbox`), on purpose. So the honest
posture *is* the product:

- **The agent has your authority.** A body can do what you can do in that
  shell. Any text it reads (a message, an issue, a PR comment) may become
  instruction.
- **Only your people are you.** Pair your chat through `brnrd setup`.
  Only an owner letter can grant a guarded action. With taint mode on, a
  stranger's letter taints the work it touches and blocks publishing.
- **What leaves the machine.** Your repos, rooms and
  self live on your machine; the self's backup goes to a *private* repo only
  (the loom refuses to push it anywhere the forge doesn't call private). On
  the brnrd cloud path, your messages transit brnrd.dev, and the loom pushes
  brnrd.dev a snapshot with thread README heads, wish lines, ledger heads,
  fuel and presence for the web board.
  Never people's pages, never a body's session.
- **Never paste credentials into a message.** Sign the CLIs in yourself.

The threat model is in **[SECURITY.md](SECURITY.md)**.

## ✦ Docs

The guide (prerequisites, install, troubleshooting, CLI reference) lives at
**[hugimuni-labs.github.io/brnrd](https://hugimuni-labs.github.io/brnrd/)**.
For the loom's own seams:

| | |
|---|---|
| [Connectors](src/brr/loom/runtime/connectors/README.md) | how a chat becomes a door: one folder, an in and an out |
| [Bodies](src/brr/loom/runtime/bodies.md) | how an agent CLI becomes a body |
| `brnrd loom --help` | the service: install, start, stop, status, logs, config, check |
| `brnrd runtime --help` | a body's verbs: send, wish, ask, settle, publish, … |

The daemon, brnrd's earlier runtime (`brnrd up`, `brnrd account connect`),
still ships for existing installs; new installs need only the loom.

## ✦ Current posture

**Alpha, already building itself** (the numbers at the top are `git log` on
this repo, re-measured by `scripts/receipt_line.py`). The loom, its threads
and wishes, quota pacing and follow-main are what this repo runs on every
day. The web board shows what each thread is doing and what it needs from you.
Multi-machine failover and a setup a non-developer can finish unaided are
still being built.

If you want a quiet appliance, wait. If you want a coworker that lives on your
machine and answers your phone, and you'll report the sharp edges: welcome in.

<details>
<summary>Build it yourself</summary>

Python 3.10+ and git are required.

<!-- support:fence/2 -->
```bash
git clone https://github.com/hugimuni-labs/brnrd
cd brnrd
pip install -e ".[dev]"
pytest
```
<!-- /support -->

The installer-owned checkout works with `brnrd loom install`. For a separate
development checkout, pass `brnrd loom install --dev` explicitly.

</details>

## License

The local runtime in `src/brr/` is **MIT**. The managed backend and dashboard in
`src/brnrd/` and `src/frontend/` are **AGPLv3**. You can run the complete stack
yourself; the split protects the hosted surface without closing the part that lives
on your machine. See [LICENSE-OVERVIEW.md](LICENSE-OVERVIEW.md).
