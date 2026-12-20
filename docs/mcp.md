# Kit MCP servers

This is the kit-author reference for reviewed kit MCP servers. The public
guide — your harness's own MCP servers, a kit's server worked end to end with
Everything, and marks, permissions, secrets and limits — is
[src/content/docs/guides/mcp.md](src/content/docs/guides/mcp.md).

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

[examples/kits/time.json](../examples/kits/time.json) lists the published PyPI Time server:

```json
{
  "id": "time",
  "pypi": "mcp-server-time==2026.11.27",
  "sha256": "2166a84f10d0f0be374f1dd7346a022f68e6229332487a2040aafd9aa2616080",
  "args": ["--local-timezone", "UTC"]
}
```

Use the SHA-256 from the release's wheel file details on PyPI. For a release with a wheel per platform, list the SHA-256 of each approved wheel in an array. Import chooses the best compatible approved wheel for the current Python and platform, then hashes the bytes before installing. Use `"bin"` to select a console script when the wheel declares several.

PyPI import needs `uv`, GitHub and PyPI access. It refuses packages or dependencies that need a source build. Dependencies resolve once at import and are installed alongside the server in the kit version's `mcp/<id>/site/` directory. The author pin covers the server wheel. The install receipt lists each resolved distribution and the SHA-256 of the specific wheel that was installed. No package code runs during import. Each launch checks that the distribution names and versions match the receipt, then starts the recorded local Python and console entry with no network fetch. If the interpreter disappeared or the distributions drifted, run the same `kit import` again. It rebuilds the affected PyPI server after staging a complete replacement.

A local executable entry uses an ID, an absolute executable path and literal arguments.

```json
{
  "id": "echo",
  "transport": "stdio",
  "command": "/opt/echo/bin/echo-mcp",
  "args": []
}
```

Install the executable before review. Check the executable and every argument, including any script the executable will load. brnrd starts it directly with a private working directory and a small environment. The process runs with the machine user's filesystem permissions and inherits any OS sandbox the caller itself is inside; a marked call from a walled body lifts the body's sandbox for the whole command, so the body's wall does not contain the server. Use executables you trust with those permissions and network access.

Run the desired command to see the scope lines and exact mark format. Ask the owner for a letter containing one scope line, then cite it in `BRNRD_SAY`:

- `mcp use KIT/SERVER@COMMIT` covers initialization, tool discovery and all calls for that version.
- `mcp call KIT/SERVER@COMMIT TOOL` covers calls to one tool with any schema-valid input, including initialization and the schema lookup needed for dispatch.

The same letter can authorize successive commands within its scope. Use a `look` mark for a tool list or schema, and a `final` mark for a call. The mark still names the exact act. A call mark includes the canonical input digest, which the audit journal stores as the entry's input digest under the printed receipt id. A new kit commit requires a new owner grant. Server data and tool annotations do not enter the grant decision.

- `brnrd runtime mcp tools KIT/SERVER` lists tool names.
- `brnrd runtime mcp tools KIT/SERVER TOOL` prints one input schema.
- `brnrd runtime mcp call KIT/SERVER TOOL --input FILE` checks a JSON object against that schema and prints the server result and receipt ID. A server tool error returns a receipt and exits nonzero.

Use `KIT/SERVER@COMMIT` when more than one installed version declares the same server. Each connection ends with its command, so server session state is lost between invocations. The runtime supervises and reaps the direct server child. Descendants can outlive that connection and are outside the runtime's process supervision. A process per room and server with idle expiry is follow-up work. A timeout ends the connection and the receipt can report an unknown outcome. Review that outcome before making another call. The audit journal stores request and result digests alongside the scope and outcome.

## Keys for stdio servers

Add `"keys": ["BRAVE_API_KEY"]` to the server entry for [Brave's published stdio server](https://github.com/brave/brave-search-mcp-server/blob/main/server.json), alongside its npm version, integrity and arguments. Put variable names in the manifest.

After importing the kit, the owner runs `brnrd mcp-key KIT/SERVER BRAVE_API_KEY --home PATH` from their own terminal. The prompt hides the input and confirms the variable name after storage. The same command replaces the value for that home, server and name. macOS uses the login user's Keychain. Linux uses the desktop Secret Service through libsecret's `secret-tool`. A missing, locked or inaccessible store prevents use of the keyed server. The command accepts neither piped input nor calls from a loom room.

A keyed launch needs a separate owner scope even for discovery. Append `with keys BRAVE_API_KEY` to the normal scope and to the mark. With several keys, list the names in alphabetical order separated by commas. A call still needs its final mark with the input digest. A missing key is named in the refusal. The runtime has no credential read verb.

brnrd passes the credential value to the server through its environment. In ordinary use, the owner scope and mark control when brnrd launches the server, and the audit journal records the authorization. The client discards server stderr and replaces exact matches in result strings and field names before showing the result to the body. A redacted call prints `"redacted": true` next to its receipt. The journal stores that flag and a digest of the scrubbed output. Transformed values can pass through, including an all-digit credential returned as a JSON number.

A body runs as your login user. On macOS, Keychain trusts the Python executable that saved the item. In our test, the same Python read the item from a body shell without a prompt or a brnrd grant. The macOS `security` tool prompted for approval instead. Choosing **Always Allow** grants that tool ongoing access to the item. The scope, mark and redaction protect ordinary brnrd use. A body that deliberately queries the OS credential store can act outside those controls. We have yet to measure direct credential-store access from a body on Linux.

Give the server a key with the narrowest rights the provider offers. If you suspect the key was exposed, revoke it with the provider.
