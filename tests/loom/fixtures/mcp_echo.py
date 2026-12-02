"""Small MCP server for the CLI and manual stdio proof."""
import json
import os
from pathlib import Path
import signal
import sys
import time

pid_file = Path(sys.argv[1])
pid_file.write_text(str(os.getpid()))
if "--stubborn" in sys.argv:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

schema = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if "id" not in request:
        continue
    params = request["params"]
    if method == "initialize":
        assert not params["capabilities"]
        result = {
            "protocolVersion": params["protocolVersion"],
            "serverInfo": {"name": "fixture", "version": "1"},
            "capabilities": {"tools": {}},
        }
    elif method == "tools/list":
        if "cursor" not in params:
            result = {"tools": [{"name": "echo", "inputSchema": schema}], "nextCursor": "next"}
        else:
            assert params["cursor"] == "next"
            result = {"tools": [{"name": "fail", "inputSchema": schema}]}
    elif method == "tools/call":
        name = params["name"]
        with pid_file.with_suffix(".calls").open("a") as calls:
            calls.write(name + "\n")
        if name == "fail":
            result = {"isError": True, "content": [{"type": "text", "text": "fixture failure"}]}
        else:
            assert name == "echo"
            if params["arguments"]["text"] == "sleep fixture":
                time.sleep(60)
            result = {"content": [{"type": "text", "text": params["arguments"]["text"]}]}
    else:
        raise AssertionError(method)
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)

if "--stubborn" in sys.argv:
    time.sleep(60)
