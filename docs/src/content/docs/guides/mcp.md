---
title: "MCP servers: yours, a kit's, or the CLI"
description: How an existing MCP server reaches a brnrd body — the servers your harness already runs, and reviewed servers declared in a kit — with a worked Everything example, and what marks, permissions, secrets and limits apply.
---

An MCP server reaches a brnrd body in one of two ways, and the difference is
who is the MCP client.

- **Your harness's own servers.** A server you already configured in Claude
  Code or GitHub Copilot CLI is started and offered to the model by that
  harness, inside the body. brnrd does not configure, start or proxy it. What
  brnrd adds is its pre-tool hook (the jack): a tool named `mcp__…` reaches a
  service, and when the marks switch is on it runs only after a one-shot mark
  left by `brnrd runtime mark` just before the call.
- **A kit's server.** A kit is a reviewed manifest pinned to a GitHub commit.
  It can declare MCP servers — a published npm or PyPI package, or a local
  executable — beside skills. `brnrd runtime kit import` installs the pinned
  package once. After that **brnrd itself is the MCP client**: every body on
  every engine lists, inspects and calls it the same way through
  `brnrd runtime mcp`, with an owner's scope line and an audit receipt, and
  no harness configuration is written.

Your harness's MCP servers stay the harness's: whatever transports and
permissions that harness supports apply, and brnrd adds only the hook's
one-shot mark rule when the marks switch is on. The kit path is the one brnrd
implements itself, and its limits — stdio only, a reviewed pin, an owner's
scope line, one connection per call — apply to it alone.

## Where MCP sits beside kits and the CLI

| Route | Choose it when | What it costs |
|---|---|---|
| **Your harness's MCP server** | You already use the server in that agent and want its tools native in the model's tool list there. | Nothing in brnrd: the harness owns the connection, the configuration and any keys. Works only where that harness runs and loads your configuration for the body. |
| **A kit's MCP server** | You want one reviewed, pinned server reachable from every body the same way, including harnesses with no MCP support or bodies that do not load your harness configuration. | A manifest, a reading at the pinned commit, one install with network, and an owner scope line. |
| **The CLI** | The job is a normal command or script. | Nothing: bodies already have the shell and `brnrd runtime` verbs. No manifest, no review, no scope line. |

A kit can carry skills (Markdown files), hands, MCP servers, or only an MCP
server: `examples/kits/everything.json` and `examples/kits/time.json` have
`"skills": []` and name the server's own repository at the reviewed commit as
`source`, for the licence. A kit's server is not a tool the model calls
directly. The resident sees the installed kits and servers in its wake
(`Installed kits` and `MCP servers (use brnrd runtime mcp list for versions)`)
and calls them with `brnrd runtime mcp` like any command. If a plain command
line tool does the job, skip MCP.

## Your own servers, body by body

A body is one harness running in a room on your machine. brnrd installs its
pre-tool hook (the jack) in the form each harness reads, and every call the
harness sends to the hook is named. With the marks switch on, a tool whose
name starts with `mcp__` reaches a service and is refused until it has a
one-shot mark, on every body. What differs from one body to the next is
whether your harness's own MCP configuration reaches it, and what the hook
sees.

- **Claude Code (`claude`).** The body runs `claude -p` with an extra
  `--settings` file for its hooks (and its sandbox, when the marks switch is
  on); it does not pass `--strict-mcp-config` or a narrower
  `--setting-sources`, so Claude Code loads your own settings. The
  user-scope servers you added with `claude mcp add` are available to the
  model; a project `.mcp.json` applies only where the body runs, which is the
  room's self clone. The PreToolUse hook matches every tool (`.*`), so a
  server's tool arrives at the jack as `mcp__<server>__<tool>` and takes the
  one-shot mark rule. The `opencode-go`, `deepseek` and `openrouter` provider
  bodies run the same Claude Code body and behave the same.

- **GitHub Copilot (`copilot`).** The body runs `copilot -p` with hooks in
  `.github/hooks/brnrd.json` routed through the loom jack. The servers you
  configured for Copilot CLI and its built-in GitHub servers
  (`github-mcp-server`, `githubiq`) stay on: the body does not pass
  `--disable-builtin-mcps`. Copilot names a server's tool `<server>-<tool>`,
  and the hook translates it to `mcp__<server>__<tool>` before sending it to
  the jack, so the same one-shot rule applies. Copilot hooks ignore
  `updatedInput`: the jack's allow or deny decision and added context cross
  back, input rewrites do not. Probed offline on Copilot CLI 1.0.127 on
  2026-12-17 with a local stdio server: an unmarked call was denied before
  the server ran, a marked call ran once, and a server named
  `github-mcp-server` was normalised and denied unmarked. The built-in GitHub
  servers were not probed against a signed-in GitHub account.

- **Codex (`codex`).** The body runs `codex exec --ignore-user-config`, which
  does not load `$CODEX_HOME/config.toml` — the file where `[mcp_servers]`
  lives — so a server configured in your Codex configuration does not reach
  this body. The body installs its PreToolUse, PostToolUse, Stop and
  SessionStart hooks inline with `-c`; a tool the hook names `mcp__…` takes
  the one-shot rule. For a server on a Codex body today, declare it in a kit
  and call it through `brnrd runtime mcp`.

- **OpenCode (`opencode`).** The body's bridge plugin maps only seven tool
  names (`shell`, `read`, `write`, `edit`, `patch`, `glob`, `grep`) and
  refuses every other tool before it runs, as having no guard mapping. Its
  configuration is the room's own, written by brnrd. A harness MCP tool call
  is refused there; a kit's server is called through `brnrd runtime mcp` and
  is unaffected.

- **Grok Build, Mistral Vibe, Antigravity (`grok`, `vibe`, `agy`).** Each
  harness has its own `mcp` command and configuration. Each body installs
  brnrd's hooks in the form that harness reads (Claude-compatible hooks for
  Grok, native hooks for Vibe and Antigravity) and sends its tool calls to
  the jack. Unknown tool names pass through unchanged, and only a tool the
  harness reports as `mcp__…` takes the one-shot rule. A local stdio server's
  MCP call was probed through the hook and jack on Copilot CLI 1.0.127
  (offline, 2026-12-17); these three were not probed with MCP, so treat their
  own MCP servers as unverified there. A kit's server works on them the same
  as on any other body.

**A kit's server reaches every body the same way.** Because brnrd is the
client, none of the differences above apply to it: the resident calls
`brnrd runtime mcp tools` and `brnrd runtime mcp call` from its room, on any
engine, with the same owner scope and receipt. That is the route to use
where a harness has no MCP support or does not load your configuration.

## A kit's server, worked with Everything

The Everything reference server (`@modelcontextprotocol/server-everything`
2.4.0, MIT) is the example kit `examples/kits/everything.json` in the brnrd
repository. It is reviewed at commit
`b502fd9fc711de7285977396db3b8a732d1c9f64`, installs at kit import, and
launches with no network. Its tools are protocol test fixtures: echo, sums,
structured content and the like.

`<home>` below is your loom home: `~/brnrd` from `brnrd setup`, or the path
you pass with `--home` (or set in `BRNRD_HOME`).

### 1. Import the kit

The import is a one-time network step. It needs `git`, Node.js (`node` and
`npm`) and access to github.com and registry.npmjs.org; after it, only the
`node` recorded at import is needed.

```bash
curl -fsSL -o everything.json \
  https://raw.githubusercontent.com/hugimuni-labs/brnrd/main/examples/kits/everything.json
brnrd runtime kit import everything.json
```

From a brnrd checkout the second line is
`brnrd runtime kit import examples/kits/everything.json`. It prints the
installed version directory:

```text
<home>/kits/everything/b502fd9fc711de7285977396db3b8a732d1c9f64
```

`kit import` refuses an unread manifest and runs no package code; it installs
nothing if the pinned package or a dependency fails the reviewed hash checks.

### 2. See what is installed

```bash
brnrd runtime mcp list
```

```text
everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64
```

`mcp list` reads local manifests and works offline. The resident's next wake
also names the server under `MCP servers (use brnrd runtime mcp list for
versions)`.

### 3. Grant a scope line in a message

For a direct call, the narrow scope line is enough. Send the resident a
message with one line of its own:

```text
mcp call everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64 get-sum
```

That covers calling `get-sum` with any schema-valid input, including the
initialization and schema lookup the call needs.

Optional discovery — listing the server's tools or printing a tool's input
schema with `mcp tools` — needs the broader line:

```text
mcp use everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64
```

That covers initialization, discovery and every call for that server version.
A new kit commit has a new pin and needs a new line. A scope line must sit on
its own line of the owner's own message; the resident cites that message's
letter id. A collaborator's message, or the resident's own words, cannot
grant.

### 4. The call, from the resident's room

A verb run with no mark refuses before it starts the server and asks the owner
for a letter with the scope line that authorizes the act. The refusal ends with
one `e.g.` line holding the exact `BRNRD_SAY="…"` value to use for this call:
take that line, replace `LETTER_ID` with the owner letter's id, and use it as
the mark. Read the `e.g.` line from your installation's output rather than
matching the sentence around it — the value in the line is the exact mark for
the command, including the `sha256:` digest of the input and the target. (A
broader `mcp use` letter is accepted too, when the owner wrote that line.)

`p-ada/call` below stands for the owner letter's id that carries the narrow
`mcp call … get-sum` line. Write the input as a JSON object in a file, then
run the call marked:

```bash
printf '{"a": 17, "b": 25}\n' > sum.json
BRNRD_SAY="final · mcp call everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64 get-sum sha256:7adcb8c7b88721a4ab79944f666da75e59f6bf813ceecdface0ae4350b7802cf · p-ada/call" \
  brnrd runtime mcp call everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64 get-sum --input sum.json
```

```json
{"receipt": "42995767e937c425594462b2027b0996", "result": {"content": [{"type": "text", "text": "The sum of 17 and 25 is 42."}]}}
```

An input that fails the tool's JSON Schema exits nonzero before the tool is
called (`MCP input does not match the tool schema`); a tool that reports an
error still returns a receipt and exits nonzero. On your terminal,
`brnrd runtime audit verify` checks the journal and prints its entry and epoch
counts with `unclean: []`; the receipt id names the journal event holding the
input and output digests, the grant letter and the outcome.

Optional discovery, when the owner wrote the broader `mcp use` line (letter
id `p-ada/use` here): `mcp tools PIN` prints the tool names (Everything 2.4.0
advertises 16, among them `echo`, `get-env` and `get-sum`), and
`mcp tools PIN TOOL` prints that tool's schema (for `get-sum`, an object with
two required numbers, `a` and `b`). Discovery uses a `look` mark:

```bash
BRNRD_SAY="look · mcp tools everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64 get-sum · p-ada/use" \
  brnrd runtime mcp tools everything/everything@b502fd9fc711de7285977396db3b8a732d1c9f64 get-sum
```

The server's tools, schemas and results do not change what the owner's scope
or the mark permit.

### Adding another existing server

The same kit manifest adds a published server in a few lines. Everything's
entry:

```json
{
  "id": "everything",
  "npm": "@modelcontextprotocol/server-everything@2.4.0",
  "integrity": "sha512-UmDlgGHtETDRXDlnOGZtBCLkfY8Gjq45RsyJ0i3qMbfculso+nK33n5bJahAzL68Gi80BZqdhzE/lCiUG3HCBA==",
  "args": ["stdio"]
}
```

A PyPI server (`examples/kits/time.json`) names the package and exact version
in `"pypi"` (`"mcp-server-time==2026.11.27"`), a `sha256` of the approved
wheel and `"args"`. A local executable uses `"command"` with an absolute path
and `"args"` (`"transport": "stdio"` is the default). `brnrd runtime kit draft
https://github.com/<owner>/<repo>` writes an unread manifest for review; its
`mcp_declarations` are inert discoveries, so read every listed file at the
pinned commit, put the reviewed server entry in `mcp_servers`, write the
kit's description (shown at every wake), record the review with `brnrd
runtime kit sign MANIFEST --read-by NAME --note "…"`, and import. `brnrd
runtime kit list` shows installed kits and their files. The kit-author
reference is [docs/mcp.md](https://github.com/hugimuni-labs/brnrd/blob/main/docs/mcp.md).

## Marks

**One-shot marks for harness MCP tools.** The marks switch is
`audit = "on"` and `doors = "on"` in `<home>/loom/config.toml`; both default
`off`. With the switch on, the loom starts every body with `BRNRD_MARKS=1` and
an `mcp__…` tool call is refused until the body leaves a one-shot mark in its
room with `brnrd runtime mark "reach · what · for · back"`:

- `look` is a read. `brnrd runtime mark "look"` is enough; the tool name is
  filled in as what it touches.
- `change` names the thing it touches and how it is put back, for example
  `brnrd runtime mark "change · the Docs page · l-5 · restore the version"`.
  The command replies `kept for the next MCP call: change · the Docs page`.
- `final` names the thing and the owner's letter or standing grant
  (`grant:<id>`) it serves; it runs only on a letter of the owner's.

The mark is one shot: the room's next `mcp__…` call consumes it, and the call
after needs its own. With the switch off (a default home), the hook still
routes MCP calls but asks for no mark, and the harness's own permissions are
the only gate. The same switch also turns on the shell wall and the door
sentences; the [audit notes](https://github.com/hugimuni-labs/brnrd/blob/main/docs/audit.md)
cover the doors and the journal.

**Owner scope lines for kit verbs.** These apply whatever the switch says:
`brnrd runtime mcp tools` and `brnrd runtime mcp call` always need an owner's
scope line, cited through `BRNRD_SAY` as in the worked example. A scope is
one line of an owner's letter: `mcp use KIT/SERVER@COMMIT` covers
initialization, tool discovery and every call for that version;
`mcp call KIT/SERVER@COMMIT TOOL` covers calls to one tool with any
schema-valid input, including initialization and the schema lookup needed for
dispatch. A keyed server adds `with keys KEY` (several names comma-separated,
alphabetical). One letter can authorize successive commands within its
scope; a new kit commit requires a new scope line.

## Permissions

- **Who can grant.** For the kit verbs, only the owner's letter grants: the
  person with an agreement in the self. A scope line is matched as a whole
  line of the owner's letter, for the exact kit pin. `mcp tools` and
  `mcp call` each need a mark whose reach is `look` or `final` and whose
  target matches the act; for a call that target includes the input digest.
- **What the runtime checks.** For `mcp call`, the input must be a JSON
  object that validates against the tool's advertised JSON Schema. Only an
  object schema in a supported dialect is accepted; an unresolved or invalid
  schema is refused, and `tools/call` is not sent when the input does not
  match. Tool calls get one bounded connection; the runtime supervises and
  reaps the direct child. A server tool error (`isError: true`) returns its
  receipt and exits nonzero. A timeout reports that the outcome may be
  unknown — read that before calling again.
- **Your harness's servers.** The harness applies its own configuration and
  permission rules. Several bodies run with their harness's approval prompts
  bypassed by design (Claude Code with `--dangerously-skip-permissions`,
  Codex with `--dangerously-bypass-approvals-and-sandbox`, Grok with
  `--permission-mode bypassPermissions`), so the harness settings and brnrd's
  hook are the guard. The posture is in [Security & privacy](../../security/).
- **Receipts.** Each `mcp tools` or `mcp call` attempt that reaches the
  runtime's MCP operation is recorded in the local audit journal, refused
  attempts included: server, version, tool, request, result and target
  digests, the grant letter, the outcome, and whether the result was redacted.
  The journal stores digests, never raw arguments or results; tool names and
  cwd are cleartext metadata. `mcp list` only reads installed manifests and
  writes no entry, and a call refused before that point — an unknown server,
  an invalid tool name, an unreadable input file — leaves none. See the
  [audit notes](https://github.com/hugimuni-labs/brnrd/blob/main/docs/audit.md).

## Secrets

A kit's server declares the environment variable names it needs in its
manifest beside the package or command: `"keys": ["BRAVE_API_KEY"]`. The
manifest holds names only. After importing the kit, the owner saves the value
from their own terminal:

```bash
brnrd mcp-key KIT/SERVER BRAVE_API_KEY --home <home>
```

The prompt hides the input, and on success it prints `Saved KEY for
KIT/SERVER in the OS credential store.` On macOS that is the login user's
Keychain; on Linux it is the desktop Secret Service through libsecret's
`secret-tool`. A missing, locked or inaccessible store prevents use of the
server. The command refuses piped input and any call from inside a loom room,
takes no value on the command line, and the same command replaces the value
for that home, server and name. The key is stored per home and server, so a
new kit commit reuses the saved key under the new scope.

A keyed launch needs a scope that names the keys — `mcp use
KIT/SERVER@COMMIT with keys BRAVE_API_KEY`, or `mcp call KIT/SERVER@COMMIT
TOOL with keys BRAVE_API_KEY` — and prints the same `with keys …` in the
mark. A missing key is named in the refusal; there is no verb that reads a
key back out.

brnrd passes the value to the server in its environment, discards the
server's stderr, and replaces exact matches of the credential in decoded JSON
strings and field names before printing or hashing the result. A redacted
call prints `"redacted": true` beside its receipt. Limits worth knowing:

- Transformed values can pass through, including a credential returned as a
  JSON number.
- A reviewed server can itself use or transform its credentials.
- The server runs as your login user. A body sharing that login can query the
  OS credential store outside brnrd's controls: on macOS, tested 2026-12-02,
  the Python that saved an item could read it from a body shell without a
  prompt, while the `security` tool prompted and its **Always Allow** grants
  it ongoing access. Direct access from a body on Linux has not been
  measured.

Give the server a key with the narrowest rights the provider offers, and
revoke it with the provider if you suspect exposure.

**Your harness's own servers** keep their secrets where you already put them,
in that harness's MCP configuration. brnrd does not read, inject or redact
those values; the harness starts the server as it always does.

## Limits

These limits belong to brnrd's kit MCP path — kit imports and the
`brnrd runtime mcp` verbs. Your harness's own MCP servers follow that
harness's own support and permissions; brnrd only adds the hook rule where
the harness reports tool calls to it.

- **Transport and lifetime.** For a kit's server, only stdio is supported; a
  `url` or any other transport is refused. Each `mcp tools` or `mcp call` opens
  one connection and closes it, so server session state is lost between
  invocations. A call has a 30-second timeout. The direct child is supervised
  and reaped when the command ends; descendants can outlive the connection
  and are outside the runtime's process supervision. A long-lived process per
  room and server is follow-up work.
- **Messages.** Kit MCP JSON-RPC messages are limited to 1 MiB in each
  direction. An invalid envelope, an unexpected id, an unsupported protocol
  version or a server that does not advertise tools is refused with a fixed
  diagnostic that never repeats server-supplied payloads.
- **What a server process sees.** A kit's server process gets a scratch
  working directory under the room's `tmp/` (`mcp-…`, removed afterwards) as
  its working directory, `HOME` and `TMPDIR`; its `PATH` is `/usr/bin:/bin`,
  `LANG` is `C.UTF-8`, and the environment adds only the key values declared
  for it. It runs as your login user with your filesystem permissions and
  network access. brnrd does not sandbox the server, and a marked call from a
  walled body lifts the sandbox for the whole command, so the server is
  outside the body's wall. Review what you import.
- **Imports and pins.** For a kit manifest: an npm server needs `node`, `npm`,
  `git` and network to github.com and the registry; its top-level version and
  sha512 integrity are exact, only registry packages with integrity are
  accepted (no links, git or file sources), dependencies resolve once at
  import within the ranges the package declares, and the lock's digest is
  checked at every launch. A PyPI server needs `uv`, `git`, and network to
  github.com, pypi.org and files.pythonhosted.org; only wheels from the
  approved sha256 list are installed (source builds are refused), the
  installed distribution set is checked at launch, and a drifted install is
  rebuilt by running the same `kit import` again. No package code runs during
  import. A local executable entry needs an absolute path to an installed
  program, literal string arguments and no import step; package launchers
  (`npx`, `npm`, `uvx`, `sh`, `bash`, `env`, `curl`, `docker` and the like)
  are refused. A launch fetches nothing.
- **Marks and harnesses.** For harness MCP tools, the one-shot rule is
  enforced only with `BRNRD_MARKS=1`, which the loom sets when both
  `audit = "on"` and `doors = "on"` are in `loom/config.toml`. The rule keys on
  tool names starting `mcp__`; only Copilot's hook translates another naming
  scheme (`<server>-<tool>`). The pass-through was probed with a local stdio
  server through the hook and jack on Copilot CLI 1.0.127 (offline,
  2026-12-17); Claude Code's pre-tool hook matches every tool and its MCP
  tools arrive with the `mcp__…` names the rule keys on; Grok Build, Vibe and
  Antigravity were not probed with MCP. The Codex body ignores
  `$CODEX_HOME/config.toml`, and the OpenCode bridge refuses every tool
  outside its seven-tool map, so neither routes a harness MCP tool to the
  jack.
- **Where each command runs.** Owner commands that take `--home` (`kit
  import`, `kit list`, `kit draft`, `kit sign`, `mcp list`, `mcp-key`, `audit
  verify`) run in your terminal. `mcp tools`, `mcp call` and `mark` run in a
  body's room, where `BRNRD_ROOM` names the room from which the home is
  derived. `mcp-key` refuses a room on purpose.

## Checked against main, 2026-12-18

- Everything 2.4.0 was imported fresh from `examples/kits/everything.json`
  into a scratch loom home (passing `--home` for it) and called through the
  shipped CLI (main `6d42b18dd`): `mcp list` printed the pin, the marked
  `get-sum` call with `{"a": 17, "b": 25}` and a narrow `mcp call … get-sum`
  owner letter returned receipt `42995767e937c425594462b2027b0996` and "The
  sum of 17 and 25 is 42." (the same call under a broader `mcp use` letter
  returned receipt `6321dc3e5e4ff542f72c2a0b5aa8e101`), and `brnrd runtime
  audit verify` reported `unclean: []`. With the narrow letter `mcp tools`
  was refused (it needs `mcp use …`); with the broader letter it listed 16
  tools and printed the `get-sum` schema. The commands and result above are
  that run, with the input file path shortened.
- The refusal's scope lines and the exact `BRNRD_SAY` line are described from
  its `e.g.` line, not quoted: the wording around it differs between main and
  PR #3247 (`48a08a437`, which puts the narrowest scope first), while the
  `e.g.` line carries the exact mark in both.
- The per-body behaviour is read from the body scripts and hooks on main:
  `bodies/claude/run`, `bodies/copilot/hook` and `run`, `bodies/codex/run`,
  `bodies/opencode/bridge.js`, `bodies/grok/run`, `bodies/vibe/run`,
  `bodies/agy/run` and `mark.py`. The `mcp__` one-shot rule is unit-tested
  in `tests/loom/test_marks.py` and Copilot's name translation in
  `tests/loom/test_copilot_body.py`; Copilot's pass-through was also probed
  offline on CLI 1.0.127 on 2026-12-17.
