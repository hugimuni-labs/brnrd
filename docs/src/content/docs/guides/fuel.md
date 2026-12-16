---
title: "Fuel: what keeps brnrd thinking"
description: Start free on OpenCode's free models, then add a paid fuel when you want one — the same list brnrd setup ai shows, with prices as read on 2026-12-16.
---

brnrd answers with no account and no card on OpenCode's free models. Paid fuel
is optional and can be added any time: the same four rows `brnrd setup ai`
offers are below, with the price each provider's own page showed on
**2026-12-16** and a link to the page. Prices change; the date travels with
every copy of the list.

## Start free

A new `brnrd setup` with no AI installed offers **1. Install OpenCode and start
free** as its default. It runs

```bash
curl -fsSL https://opencode.ai/v2/install | bash
```

then reads `opencode --version` back, refuses any series but 2.5.x, and writes
the body choice `opencode/opencode/deepseek-v4.1-flash-free` to
`loom/preferences.toml`. `opencode/big-pickle` is the second free model.
Nothing is asked for: no account, no card. OpenCode's free models have a daily
request limit (opencode.ai/pricing, read 2026-12-16 23:29Z).

The install path is found on its own (`~/.opencode/bin/opencode`), so you do
not edit `PATH`. `brnrd setup ai` sets or changes this later.

## The list

| Row | Fuel and price, as read on 2026-12-16 | What it buys | How you connect | What the fuel bar shows |
|---|---|---|---|---|
| **1** | **Claude (Pro · Max · Ultra)** — claude.com/pricing: Pro $20/mo ($17/mo yearly, $200 up front) · Max $100/mo · Ultra $200/mo | Claude Code, the `claude` body. Every plan has 5-hour and weekly limits | run `claude`, then `/login`; come back and press Enter | `session` (5 h) and `week`; dry at ≤3%; tanks plan → native credits → key, shown as "on credits" |
| **2** | **ChatGPT / Codex** — chatgpt.com/pricing (shown in EUR from this host): Free €0/mo · Go €8/mo · Plus €23/mo · Pro from €103/mo (Pro 100 €103, Pro 200 €229, Pro 500 €510) | Codex CLI, the `codex` body, under the ChatGPT plan | run `codex login`; come back and press Enter | `session` (5 h) and `week`; dry at ≤3% |
| **3** | **OpenCode Go** — opencode.ai/pricing: Go $10/mo · Go Plus $40/mo (+ VAT or sales tax where it applies); 3/6/12 months of Go $28.50 / $55.50 / $108, of Go Plus $114 / $222 / $432 | The `opencode` body on Go models; shared 5-hour, weekly and monthly limits; the free models stay usable when Go limits run out | paste a key from the OpenCode Console: saved to `~/.config/brnrd/opencode-go-key` | `session`, `week`, `month` from `opencode.ai/inference/go/v1/usage` |
| **4** | **An Anthropic API key** — claude.com/pricing API tab, per MTok: Sonnet 5.5 $2 in / $10 out (cache read $0.10, write $2.50) · Opus 5.5 $4 / $20 · Haiku 5.5 $0.10 / $0.50 up to 100K prompt ($0.50 / $2.50 above) · Fable 5.2 $8 / $40 | Pay as you go on the Claude Platform, no monthly fee. On the Claude body it is the **key tank**: when the plan is dry, the same body and model keep going on the key, bounded by a floor of $5 and a cap of $10 per UTC day | paste a key from the Claude Console: saved to `~/.config/brnrd/anthropic-api-key-default` | no balance endpoint: brnrd prices its own requests and the board says **"on credits"** |

Other provider keys (DeepSeek, OpenRouter) stay in `loom/providers.toml` for
now; they get a row once their own pages are read the same way.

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
| unmetered | a known state with no quota to read: OpenCode's free models, Antigravity headless, the Vibe plan |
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
