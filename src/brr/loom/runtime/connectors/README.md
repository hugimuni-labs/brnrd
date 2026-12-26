Publish input drops atomically: write a temporary name, then rename it to `.md` in the drop directory.

A connector speaks native: its in/out files contain only its own chat and user ids.
The loom owns names: it adds and strips `channel:<instance>/` at the folder boundary.
`channels.toml` maps `instance:user` → person.

On a shared resident each adapter declares `scope` (`global` or `machine`).
Relay is global; direct Telegram and the local web directory are machine owned.
An optional executable `identity` prints a public transport identity (Telegram's
bot id), never a credential. It lets migration recognize a copied bot even under
another instance name. Custom shared adapters must supply their scope explicitly.
The loom migrates enabled local entries to `connector.declared` facts; inspect or
retry with `brnrd runtime machines connectors status` / `migrate`. Secrets stay
local. Competing owners remain conflicts rather than last-writer transfers.
This declaration does not implement server relay enrollment or rescue mode.

Ordinary shared input, drop admission, output and presence use the same owner
check and the router's live shared/local fence. A local lease alone is not
enough. Owner or authority loss retains complete drops and pending drafts;
it closes pollers and suppresses queued presence, including working-off.
An output blocked before invoking transport records a local aborted intention
so that recovery can retry safely. A transport attempt without a receipt stays
uncertain and is never blindly retried.

An optional executable `presence` receives a JSON array on stdin. Each operation
is `{"verb":"seen","letter":{...}}` or
`{"verb":"working","on":true|false,"letter":{...}}`. The letter carries its
native id (`native`) and chat (`chat`), alongside its admitted/booted progress
row. The loom calls seen once a body on this machine is shown the letter, and
working once that body has read it (its next call after the words were
displayed). First word, body end, lease loss or 300 s turns working off;
while working, the loom renews it every four seconds. A stalled loom's snapshot
expires after ten seconds. Admission shows nothing: the cloud holding a message
says nothing about the resident. Calls run outside the tick and are best effort.
Platforms without an off primitive let their indicator expire. GitHub has
seen only. A connector without this executable needs no placeholder.

`letter.presence` facts carry `letter`, `step` (`admitted`, `stamped`, `booted`,
`read`, `first-word`) and numeric Unix `at`, using the original event time. Booted rows
also name `strand` and `gen`; connector rows carry `channel`, `native`, `chat`.
The first-word clock consumes these rows, deriving the same steps directly
when the send has arrived before the observer's next tick. Feedback success
is never evidence that a reply was delivered. A connector reports what did not reach the chat on stderr
(or a nonzero exit); the loom writes one `presence:` line per distinct failure
to its log.
