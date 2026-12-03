<p align="center">
  <img src="https://raw.githubusercontent.com/hugimuni-labs/brnrd/main/media/brnrd-boot.gif" width="420" alt="brnrd boot sequence: underscore, b_d, br_rd, brnrd">
</p>

<h1 align="center">brnrd</h1>
<p align="center"><strong>Local agents go brr. From anywhere.</strong></p>

<p align="center">
  <strong>A resident for the machine you leave on: Claude Code or Codex, kept at work 24/7, reachable from your phone.</strong><br>
  brnrd runs the loom, a small service that wakes your coding agent with its own memory, hands it the letters you send from Telegram, WhatsApp or brnrd.dev, and keeps every piece of work in a thread until it lands. No API key: it runs the CLI subscriptions you already have. It leaves receipts: commits, PRs, a README you can read.
</p>

<p align="center">
  <strong>3,810 commits on main · 3,051 by the resident · 2,039 merged PRs · since March 2026 · as of 2026-12-02.</strong><br>
  <sub>This repo is built with brnrd, by brnrd; the git log is the demo.</sub>
</p>

https://github.com/user-attachments/assets/2357758c-fa35-47ba-92b1-f02d51c338e3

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
and answers in the same chat with a branch, a PR or a sourced answer. Close the
laptop lid on the desk, not the one in your bag.

brnrd is **not another coding agent.** It runs the one you chose, on your
machine, under your accounts.

**Reach it from Telegram, WhatsApp, brnrd.dev or a page on this machine.** Or
run your own Telegram bot, with more locally managed connectors coming.

## ✦ Install

```bash
curl -fsSL https://brnrd.dev/install | sh
brnrd setup
```

The first line clones `main` to `~/.brnrd/src`, installs it editable in a
separate Python environment, and puts the launcher on PATH. It fetches the
matching board build; Node is needed only to build your own frontend changes.
`brnrd setup` picks the AI and the doors, pairs them, and waits for your first
message to reach the resident.

Rerunning the installer preserves your checkout's HEAD, branch and edits. It
prepares a new interpreter before switching the launcher, keeps the one before
it, and migrates an existing loom service with status readback. A new
install leaves service setup to `brnrd setup`. `--dev` remains an alias.
The resident receives offers from green `main` commits and chooses when to merge.

You need git, a signed-in `claude` or `codex` on PATH, and `gh` signed in if
the resident should back up its memory or open PRs. The full walk is at
[Install](https://hugimuni-labs.github.io/brnrd/getting-started/install/#run-the-loom).

## Check how much of your plan could go unused

With [uv](https://docs.astral.sh/uv/), git, and a signed-in Claude Code or
Codex CLI on PATH, run:

```bash
uvx --from git+https://github.com/hugimuni-labs/brnrd brnrd plan-check
```

It builds this repository in a throwaway environment and installs nothing
on PATH. If brnrd is already installed, `brnrd plan-check` is the same check.

This runs your signed-in `claude` and `codex` once each to read quota. They
may update their usual state, and the check sends no prompt. Claude opens
`/usage` in an empty workspace with tools disabled. Codex uses the
`account/rateLimits/read` app-server request. The checker needs no brnrd
account or loom home and writes no files of its own.

On the first run, it estimates how much of each quota window could lapse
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

```text
            you, from anywhere
 Telegram · WhatsApp · brnrd.dev · a local page
                     │
                     ▼
           the loom · your machine
                     │
            ┌────────┼────────┐
            ▼        ▼        ▼
         Claude    Codex    Grok
            │        │        │
            └────────┼────────┘
                     ▼
         progress · replies · git
```

Each thread gets its own body, on whichever AI has fuel left; the loom paces
the work to each quota's week.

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
- **Only your people are you.** A chat counts as a person once it's paired
  through `brnrd setup`. Anyone else arrives labelled a stranger, and their
  letter is marked tainted, not obeyed as yours.
- **Local stays local, with one stated exception.** Your repos, rooms and
  self live on your machine; the self's backup goes to a *private* repo only
  (the loom refuses to push it anywhere the forge doesn't call private). On
  the brnrd cloud path, your messages transit brnrd.dev, and the loom pushes
  brnrd.dev a snapshot of thread READMEs and ledger heads for the web board.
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
and wishes, Telegram and brnrd.dev doors, quota pacing and follow-main are
what this repo runs on every day. The web board, multi-machine failover and a
setup a non-developer finishes unaided are still being built, in the open.

If you want a quiet appliance, wait. If you want a coworker that lives on your
machine and answers your phone, and you'll report the sharp edges: welcome in.

<details>
<summary>Build it yourself</summary>

Python 3.10+ and git are required.

```bash
git clone https://github.com/hugimuni-labs/brnrd
cd brnrd
pip install -e ".[dev]"
pytest
```

The installer-owned checkout works with `brnrd loom install`. For a separate
development checkout, pass `brnrd loom install --dev` explicitly.

</details>

## License

The local runtime in `src/brr/` is **MIT**. The managed backend and dashboard in
`src/brnrd/` and `src/frontend/` are **AGPLv3**. You can run the complete stack
yourself; the split protects the hosted surface without closing the part that lives
on your machine. See [LICENSE-OVERVIEW.md](LICENSE-OVERVIEW.md).
