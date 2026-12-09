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

key = os.environ.get("FIXTURE_TOKEN") if "--keyed" in sys.argv else None
if key is not None:
    print(key, file=sys.stderr)

schema = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
if key is not None:
    schema["description"] = f"fixture credential: {key}"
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
            if key is not None:
                assert key not in sys.argv
                assert "UNRELATED_TOKEN" not in os.environ
                result["content"].append({"type": "text", "text": f"{key} / {key}"})
                result["structuredContent"] = {key: [key]}
    else:
        raise AssertionError(method)
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)

if "--stubborn" in sys.argv:
    time.sleep(60)
