---
title: CLI reference
description: The shipped brnrd command tree and common project settings.
---

This page reflects the public command tree printed by the installed CLI on
2026-07-17. Run `brnrd <command> --help` for the exact options in your version.

## Core workflow

| Command | Purpose |
|---|---|
| `brnrd` (no arguments) | Narrated guided setup: checks for a Runner, pairs your account (approve in browser), picks memory, offers a door, and queues the first run that writes `AGENTS.md`. Resumable; the default onboarding path. |
| `brnrd init [url]` | Set up a repo directly, no account or door needed; the interview runs by default on a TTY. |
| `brnrd run "<instruction>"` | Run one task through the configured Runner. |
| `brnrd review <pack>` | Validate or project a diffense review pack; supports `--check`, `--pr-body`, `--pr-title`, `--relay`, and `--json`. |
| `brnrd up [--foreground] [--dev-reload]` | Start the daemon; shortcut for `daemon up`. |
| `brnrd down` | Stop the daemon; shortcut for `daemon down`. |

## Gates and accounts

| Command | Purpose |
|---|---|
| `brnrd gate setup <gate>` | Authenticate and bind a gate in one flow. |
| `brnrd gate auth <gate>` | Authenticate <span data-support="gates/all"><code>telegram</code>, <code>slack</code>, <code>github</code>, <code>cloud</code>, or <code>signal</code></span>. |
| `brnrd gate bind <repo> <gate>` | Bind a repo-local gate. |
| `brnrd gate list [--json]` | Show gates configured here. |
| `brnrd account connect [url]` | Pair with brnrd, prepare account home + external knowledge, create/adopt their private GitHub remotes, then install and start the native user service; `--local-memory` explicitly skips remote linking. Also accepts `--daemon-name`, `--no-service`, `--defaults`, and Linux linger controls. |
| `brnrd account disconnect` | Revoke this machine's token on brnrd.dev and remove the local gate identity (loom home and repo), keeping the account home and its durable memory. See [Leaving brnrd](../../guides/leaving/). |
| `brnrd add [folder]` | Add the project in this folder (or `folder`) to the brnrd `brnrd setup` made; no pairing. `--home` picks the home. |
| `brnrd account add <repo>` | Add a repo to the connected account home. |
| `brnrd account relabel <old> <new>` | Follow a repo that changed address (e.g. renamed org), carrying its memory to the new label; supports `--dry-run` and `--yes`. |
| `brnrd account status [--json]` | Show the resolved home and its repos. |
| `brnrd home link` | Retry or customize the private GitHub remotes for resident memory and project knowledge; managed connect normally performs this automatically. |
| `brnrd home manifest [--json]` | Count what the resolved home holds — kb pages, warp items, topics, run records, surface pages, git state. |
| `brnrd home sweep-orphans [--delete]` | List (and, with `--delete`, remove) project homes holding nothing but default scaffold. |

The retired top-level spellings `auth`, `bind`, `setup`, `add`, and `connect`
are not aliases. Use the noun-first commands above.

## Your board on your phone

The board on your phone through a tunnel you run (Tailscale, cloudflared, ngrok), with a sign-in in front. See [Your board on your phone](../../guides/reach/).

| Command | Purpose |
|---|---|
| `brnrd reach on <name> [--port N]` | Serve the guarded board on 127.0.0.1 for your tunnel's HTTPS name (default port 4778); restart the loom after. |
| `brnrd reach link [--host <name>] [--no-qr]` | Print a one-use sign-in link and its QR code, good for 10 minutes. |
| `brnrd reach logout` | Sign out every device and cancel unused links. |
| `brnrd reach status` | Show the port, the names, and how many devices are signed in. |
| `brnrd reach off` | Turn the guarded board off after the next loom restart. |

## Daemon lifecycle

| Command | Purpose |
|---|---|
| `brnrd daemon up [--foreground] [--dev-reload]` | Start the installed service, or foreground daemon when selected. |
| `brnrd daemon down` | Stop it. |
| `brnrd daemon status` | Show service and foreground status. |
| `brnrd daemon install` | Install the systemd user service or macOS LaunchAgent; supports `--no-start`. |
| `brnrd daemon uninstall` | Remove the service. |
| `brnrd daemon logs [-n LINES] [--no-follow]` | Read or follow service logs. |
| `brnrd gc [--dry-run]` | Prune daemon-accumulated state past its retention window; `--dry-run` prints counts and bytes without deleting. |

## Knowledge, diagnostics, and resident tools

| Command | Purpose |
|---|---|
| `brnrd docs [topic]` | Read the documentation bundled with the tool. |
| `brnrd kb "<query>" [--limit N]` | Search home and repo knowledge. |
| `brnrd portal state [--json] [--path PATH]` | Inspect live daemon portal state. |
| `brnrd portal facets [--json] [--path PATH]` | List the portal facet catalogue and live population. |
| `brnrd do --reply EVENT-ID (--promise WHAT \| --no-follow-up)` | Reply from a live wake, recording either the derived follow-up or that the correspondent's event carries none. |
| `brnrd agent inject [--task TEXT]` | Print the wake context a daemon task would receive. |
| `brnrd ergonomics summary [--days N] [--json]` | Summarize captured agent-ergonomics records. |
| `brnrd ergonomics list [--issue ID] [--days N] [--limit N] [--json]` | List captured records. |
| `brnrd ergonomics clear [--before YYYY-MM-DD]` | Delete captured records. |

## Runners, bench, and completions

| Command | Purpose |
|---|---|
| `brnrd runners list [--json] [--all]` | List configured profiles and bundled Cores. |
| `brnrd runners doctor` | Check runner catalog health: stale cores, missing shells, auth issues. |
| `brnrd bench scenarios` | List scripted seam probes. |
| `brnrd bench run [--scenario NAME] [--shell SHELL]` | Run a probe in a sandbox; it spends real Runner quota. |
| `brnrd completions bash` | Print Bash completions. |
| `brnrd completions zsh` | Print Zsh completions. |
| `brnrd completions fish` | Print Fish completions. |

The bench runner also accepts `--root`, `--timeout`, and repeatable
`--config KEY=VALUE` options.

## Common project settings

`.brr/config` uses `key=value` lines:

```ini
environment=worktree
shell=codex
core=default
runner_policy=fixed
```

See [Runs & environments](../../concepts/environments/) and
[Models & quota](../../guides/models/) before changing these settings.
