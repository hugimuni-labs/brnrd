# Kit MCP servers

`brnrd runtime mcp list` shows server IDs and kit commits from installed reviewed manifests. It works offline. A draft's `mcp_declarations` are discoveries for review. Put a reviewed local entry in `mcp_servers` before signing and importing the kit.

An entry uses an ID, an absolute executable path and literal arguments.

```json
{
  "id": "echo",
  "transport": "stdio",
  "command": "/opt/echo/bin/echo-mcp",
  "args": []
}
```

Install the executable before review. Check the executable and every argument, including any script the executable will load. brnrd starts it directly with a private working directory and a small environment. The process runs with the machine user's filesystem permissions and inherits any OS sandbox already applied to the caller. Use executables you trust with those permissions.

Run the desired command once to get the exact scope line. Ask the owner for a letter containing that line, then cite the letter in `BRNRD_SAY="final · EXACT_SCOPE_LINE · LETTER_ID"`. The scope includes the full kit commit, operation, tool when specified, and the canonical input digest for a call. A call scope also authorizes that invocation's initialization and schema lookup. The server's data and tool annotations do not enter the grant decision.

- `brnrd runtime mcp tools KIT/SERVER` lists tool names.
- `brnrd runtime mcp tools KIT/SERVER TOOL` prints one input schema.
- `brnrd runtime mcp call KIT/SERVER TOOL --input FILE` checks a JSON object against that schema and prints the server result and receipt ID. A server tool error returns a receipt and exits nonzero.

Use `KIT/SERVER@COMMIT` when more than one installed version declares the same server. Each connection ends with its command. A timeout ends the connection and the receipt can report an unknown outcome. Review that outcome before making another call. The audit journal stores request and result digests alongside the scope and outcome.

This release supports stdio and refuses entries that require keys.
