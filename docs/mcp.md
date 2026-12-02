# Kit MCP servers

`brnrd runtime mcp list` shows server IDs and kit commits from installed reviewed manifests. It works offline. A draft's `mcp_declarations` are discoveries for review. Put a reviewed local entry in `mcp_servers` before signing and importing the kit.

A published npm server takes four lines. [examples/kits/everything.json](../examples/kits/everything.json) lists the Everything reference server this way:

```json
{
  "id": "everything",
  "npm": "@modelcontextprotocol/server-everything@2.4.0",
  "integrity": "sha512-UmDlgGHtETDRXDlnOGZtBCLkfY8Gjq45RsyJ0i3qMbfculso+nK33n5bJahAzL68Gi80BZqdhzE/lCiUG3HCBA==",
  "args": ["stdio"]
}
```

The version is exact and the integrity is the registry's (`npm view PACKAGE@VERSION dist.integrity`). Add `"bin"` when the package has more than one. A kit may list MCP servers and no skills; its `source` is then the server's own repository at the reviewed commit, for the licence.

`kit import` installs the package into the kit version's directory under `mcp/<id>/`, with lifecycle scripts off. It refuses, and installs nothing, unless the lock holds that exact version with that integrity and every dependency was installed from a package carrying a sha512 integrity (no links, no git sources). Import honours the account's npm configuration, such as a private registry or a proxy; lifecycle scripts stay off whatever it says, so no package code runs at import. Dependencies resolve once, at import, within the ranges the package declares; the lock written then is the record, and its digest is checked at every launch. A launch runs `node` and the package's bin entry from that directory and fetches nothing, so it works with no network. Import needs `node`, `npm` and network access to GitHub and the registry. Use needs only `node`.

A local executable entry uses an ID, an absolute executable path and literal arguments.

```json
{
  "id": "echo",
  "transport": "stdio",
  "command": "/opt/echo/bin/echo-mcp",
  "args": []
}
```

Install the executable before review. Check the executable and every argument, including any script the executable will load. brnrd starts it directly with a private working directory and a small environment. The process runs with the machine user's filesystem permissions and inherits any OS sandbox already applied to the caller. Use executables you trust with those permissions.

Run the desired command to see the scope lines and exact mark format. Ask the owner for a letter containing one scope line, then cite it in `BRNRD_SAY`:

- `mcp use KIT/SERVER@COMMIT` covers initialization, tool discovery and all calls for that version.
- `mcp call KIT/SERVER@COMMIT TOOL` covers calls to one tool with any schema-valid input, including initialization and the schema lookup needed for dispatch.

The same letter can authorize successive commands within its scope. Use a `look` mark for a tool list or schema, and a `final` mark for a call. The mark still names the exact act. A call mark includes the canonical input digest, which also appears in the audit receipt. A new kit commit requires a new owner grant. Server data and tool annotations do not enter the grant decision.

- `brnrd runtime mcp tools KIT/SERVER` lists tool names.
- `brnrd runtime mcp tools KIT/SERVER TOOL` prints one input schema.
- `brnrd runtime mcp call KIT/SERVER TOOL --input FILE` checks a JSON object against that schema and prints the server result and receipt ID. A server tool error returns a receipt and exits nonzero.

Use `KIT/SERVER@COMMIT` when more than one installed version declares the same server. Each connection ends with its command, so server session state is lost between invocations. The runtime supervises and reaps the direct server child. Descendants can outlive that connection and are outside the runtime's process supervision. A process per room and server with idle expiry is follow-up work. A timeout ends the connection and the receipt can report an unknown outcome. Review that outcome before making another call. The audit journal stores request and result digests alongside the scope and outcome.

This release supports stdio and refuses entries that require keys.
