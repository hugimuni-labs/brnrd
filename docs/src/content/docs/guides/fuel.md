---
title: "Fuel: what keeps brnrd thinking"
description: Start free on Google Antigravity (a Google sign-in) or on OpenCode's free models (no account), or bring an existing GitHub Copilot plan, then add a paid fuel when you want one — the same list brnrd setup ai shows, with prices as read on 2026-12-16.
---

brnrd can start free: Google Antigravity with your Google account, a weekly
limit on its $0 plan, or OpenCode's free models with no account at all. Someone
who already has GitHub Copilot on any plan can bring that instead. Paid
fuel is optional and can be added any time: the same four rows `brnrd setup ai`
offers are below, with the price each provider's own page showed on
**2026-12-16** and a link to the page. Prices change; the date travels with
every copy of the list.

## Start free

A new `brnrd setup` with no AI installed offers **1. Install Antigravity and
sign in with Google to start free** as its default (antigravity.google/pricing,
read 2026-12-17 10:33Z: Individual plan $0/month, Gemini 4 Hydrogen, a baseline
agent quota refreshed weekly, a weekly rate limit, no card mentioned). It runs

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
```

(antigravity.google/docs/getting-started, read 2026-12-17 10:34Z) and reads
`agy --version` back. Then it runs `agy login` for the Google sign-in (a
browser tab opens; with no browser it prints a link and takes the code back),
checks `agy login --status`, and writes the body choice `agy` to
`loom/preferences.toml`.

An `agy` body runs **unsandboxed**: its headless approval flag
(`--dangerously-skip-permissions`) auto-approves agy's own terminal sandbox
along with every permission prompt, the same posture as a Codex body. What
gates an `agy` body is the PreToolUse hook (the jack's `deny`, which the body
honours) and the marks doors (the `gh` shim and the loom's verbs).

**2. Install OpenCode and start free** stays as the choice for someone with no
Google account, or when Antigravity will not install or sign in. It runs

```bash
curl -fsSL https://opencode.ai/v2/install | bash -s -- --version 2.5.1
```

then reads `opencode --version` back, refuses any series but 2.5.x, and writes
the body choice `opencode/opencode/deepseek-v4.1-flash-free` to
`loom/preferences.toml`. `opencode/big-pickle` is the second free model.
Nothing is asked for: no account, no card. OpenCode's free models have a daily
request limit (opencode.ai/pricing, read 2026-12-16 23:29Z).

The install paths are found on their own (`~/.local/bin/agy`,
`~/.opencode/bin/opencode`), so you do not edit `PATH`. `brnrd setup ai` sets or
changes this later.

**3. I have GitHub Copilot** is only offered to someone who already has
Copilot; it is never the default and never above Antigravity. Copilot works on
any plan — every plan, Free included, includes the Copilot CLI — and Copilot
Free has a small monthly allowance GitHub does not publish. Setup runs

```bash
curl -fsSL https://gh.io/copilot-install | PREFIX="$HOME/.local" bash
```

(github.com/github/copilot-cli, read 2026-12-17 11:46Z), reads
`copilot --version` back, and runs `copilot login` (a browser tab or, headless,
a device code) unless a GitHub sign-in is already stored or
`COPILOT_GITHUB_TOKEN` is set. It then writes the body choice `copilot` to
`loom/preferences.toml` and puts `copilot` first in `bodies.order`. The
`copilot` body runs `copilot -p <wake> --output-format json --trust-folder
--no-auto-update`, with hooks in `.github/hooks/brnrd.json` routed through the
loom jack. MCP tools — servers you configured and Copilot's built-in GitHub
servers alike — pass through the jack under the same rule as Claude: when the
marks switch is on (`audit = "on"` and `doors = "on"` in `loom/config.toml`),
a call runs only with a one-shot mark (`brnrd runtime mark "reach · what ·
for · back"`) just before it, and is refused without one; with the switch off
the harness's own permissions are the only gate. See [MCP servers](../mcp/).
Its own model pick is used unless a core is named.

## The list

| Row | Fuel and price, as read on 2026-12-16 | What it buys | How you connect | What the fuel bar shows |
|---|---|---|---|---|
| **1** | **Claude (Pro · Max · Ultra)** — claude.com/pricing: Pro $20/mo ($17/mo yearly, $200 up front) · Max $100/mo · Ultra $200/mo | Claude Code, the `claude` body. Every plan has 5-hour and weekly limits | run `claude`, then `/login`; come back and press Enter | `session` (5 h) and `week`; dry at ≤3%; tanks plan → native credits → key, shown as "on credits" |
| **2** | **ChatGPT / Codex** — chatgpt.com/pricing (shown in EUR from this host): Free €0/mo · Go €8/mo · Plus €23/mo · Pro from €103/mo (Pro 100 €103, Pro 200 €229, Pro 500 €510) | Codex CLI, the `codex` body, under the ChatGPT plan | run `codex login`; come back and press Enter | `session` (5 h) and `week`; dry at ≤3% |
| **3** | **OpenCode Go** — opencode.ai/pricing: Go $10/mo · Go Plus $40/mo (+ VAT or sales tax where it applies); 3/6/12 months of Go $28.50 / $55.50 / $108, of Go Plus $114 / $222 / $432 | The `opencode` body on Go models; shared 5-hour, weekly and monthly limits; the free models stay usable when Go limits run out | paste a key from the OpenCode Console: saved to `~/.config/brnrd/opencode-go-key` | `session`, `week`, `month` from `opencode.ai/inference/go/v1/usage` |
| **4** | **An Anthropic API key** — claude.com/pricing API tab, per MTok: Sonnet 5.5 $2 in / $10 out (cache read $0.10, write $2.50) · Opus 5.5 $4 / $20 · Haiku 5.5 $0.10 / $0.50 up to 100K prompt ($0.50 / $2.50 above) · Fable 5.2 $8 / $40 | Pay as you go on the Claude Platform, no monthly fee. On the Claude body it is the **key tank**: when the plan is dry, the same body and model keep going on the key, bounded by a floor of $5 and a cap of $10 per UTC day | paste a key from the Claude Console: saved to `~/.config/brnrd/anthropic-api-key-default` | no balance endpoint: brnrd prices its own requests and the board says **"on credits"** |

Other provider keys (DeepSeek, OpenRouter) stay in `loom/providers.toml` for
now; they get a row once their own pages are read the same way.

## GitHub Copilot (any plan)

1. If the Copilot CLI is not installed, setup runs the install line above; if
   it is, `brnrd setup` uses the one already there.
2. Sign in with your GitHub account: `copilot login` opens a browser (or
   prints a device code when there is no browser). A stored sign-in in
   `~/.copilot/config.json`, or `COPILOT_GITHUB_TOKEN` in the environment,
   counts.
3. Run `brnrd setup ai`, pick `3`, and press Enter when done. The body is
   `copilot`; its model comes from the seat's core, else Copilot's own pick.
4. Headless Copilot reports per-run usage only, with no remaining-allowance
   figure, so the fuel bar reads `unmetered`: GitHub AI Credits, and for
   Copilot Free a small monthly allowance GitHub does not publish.

## Claude

1. Install Claude Code and run `claude`, then `/login` in the browser.
2. Run `brnrd setup ai`, pick `1`, and press Enter when done. brnrd re-reads
   the gauge and puts `claude` first in `bodies.order` and in `model.default`.
3. The board's fuel strip and header line show `session` and `week` from
   `/usage`; a body sits dry at 3% left or less until the window refills.

With a key tank set (see **An Anthropic API key**), a dry plan window keeps
the same body going on the key and the fuel line says **on credits**.

## ChatGPT / Codex

1. Run `codex login` in the browser.
2. Run `brnrd setup ai`, pick `2`, and press Enter when done.
3. The bars are `session` and `week`, read from Codex's own rate limits.

## OpenCode Go

1. Subscribe at opencode.ai and copy an API key from the OpenCode Console.
2. Run `brnrd setup ai`, pick `3`, and paste the key at the hidden prompt. It
   is saved to `~/.config/brnrd/opencode-go-key` as readable only by you
   (0600), and `opencode-go.key = "file: ~/.config/brnrd/opencode-go-key"` is
   written to `loom/providers.toml`. The key is never printed.
3. brnrd re-reads the gauge at once and shows `session`, `week` and `month`.
   The body is `opencode` with model `opencode-go/deepseek-v4.1-flash`.

## An Anthropic API key

1. Create a key in the Claude Console.
2. Run `brnrd setup ai`, pick `4`, and paste the key at the hidden prompt. It
   is saved to `~/.config/brnrd/anthropic-api-key-default` (0600), the default
   `credit_key` path the key tank reads; `loom/config.toml` is left alone.
3. There is no balance endpoint, so the board does not show a balance: it
   prices the body's own requests, keeps a floor of $5 and a cap of $10 per UTC
   day, and marks the fuel line **on credits** while the plan is dry and the
   key is paying.

## What the bar means

| State | Meaning |
|---|---|
| ok | every window is above the 3% floor (`hold_floor_pct`) |
| dry | a window is at or below the floor: a body waits until it refills |
| on credits | the plan is dry and a credits tank (native credits, or the key tank) is paying past it |
| stale | a reading older than a window's reset that has already passed; shown with `?` |
| unmetered | a known state with no quota to read: OpenCode's free models, Antigravity headless, GitHub Copilot, the Vibe plan |
| error / quota unavailable | the collector could not read the gauge |

The same reading shows in three places: the board's fuel strip and header
line, the fuel line in the loom's status and stop notice
(`fuel claude session 91% week 76%`), and the list `brnrd setup ai` prints.

## Add or switch later

- `brnrd setup ai` re-reads every installed harness, shows the same fuel list
  as this page, and lets you pick a row to add fuel or change the order.
- `bodies.order` in `loom/preferences.toml` is the ranked list; `model.default`
  is the first. The free OpenCode stays on the list after any paid head, so a
  dry paid plan falls to the free models rather than stopping.
- `brnrd setup` asks for fuel once, after the first answer in your chat.

## Dates and sources

Every price and term above was read from the provider's own page on
**2026-12-16** (Z time in the table); nothing is written from memory.

| Source | Read |
|---|---|
| [claude.com/pricing](https://claude.com/pricing) | 2026-12-16 23:29Z |
| [chatgpt.com/pricing](https://chatgpt.com/pricing) | 2026-12-16 23:29Z |
| [opencode.ai/pricing](https://opencode.ai/pricing) | 2026-12-16 23:29Z |
| [opencode.ai/docs/console/go](https://opencode.ai/docs/console/go/) | 2026-12-16 23:29Z (plan terms) |
| [opencode.ai/docs](https://opencode.ai/docs/) | 2026-12-16 20:21Z (install line, free models) |
| [antigravity.google/pricing](https://antigravity.google/pricing) and [docs/plans](https://antigravity.google/docs/plans) | 2026-12-17 10:33Z (free plan $0/month, Gemini 4 Hydrogen, weekly quota) |
| [antigravity.google/docs/getting-started](https://antigravity.google/docs/getting-started) | 2026-12-17 10:34Z (CLI install line for macOS and Linux) |
| [antigravity.google/docs/cli/install](https://antigravity.google/docs/cli/install) and [docs/cli/headless](https://antigravity.google/docs/cli/headless) | 2026-12-17 10:35Z (`agy login`, `--no-browser`, `--status`; headless uses cached credentials) |
| [docs.github.com/en/copilot/get-started/plans](https://docs.github.com/en/copilot/get-started/plans) and [how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli](https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli) | 2026-12-17 10:35Z (all plans include the Copilot CLI; Free's monthly allowance is unpublished) |
| [github.com/github/copilot-cli](https://github.com/github/copilot-cli) README and `copilot help hooks` / `copilot help config` on CLI 1.0.127 | 2026-12-17 11:46–11:55Z (install line with `PREFIX`, `copilot login`, `--output-format json`, `--trust-folder`, hooks) |
