"""A kit lists a published npm MCP server; import installs it at the pin, a launch never fetches."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import tarfile
import threading

import pytest

from brr.loom.runtime import audit, kits
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home

from test_kits import reviewed_source  # noqa: F401 - shared kit import fixture
from test_mcp import owner_letter
from test_project_repos import _home

pytestmark = pytest.mark.skipif(not (shutil.which("node") and shutil.which("npm")),
                                reason="needs node and npm")

PACKAGE = "brnrd-fixture-mcp"
SERVER = r"""#!/usr/bin/env node
const readline = require("readline");
const send = (message) => process.stdout.write(JSON.stringify({jsonrpc: "2.0", ...message}) + "\n");
readline.createInterface({input: process.stdin}).on("line", (line) => {
  const {id, method, params} = JSON.parse(line);
  if (method === "initialize") {
    send({id, result: {protocolVersion: params.protocolVersion, capabilities: {tools: {}},
                       serverInfo: {name: "fixture", version: "1.0.0"}}});
  } else if (method === "tools/list") {
    send({id, result: {tools: [{name: "add", inputSchema: {type: "object",
      properties: {a: {type: "number"}, b: {type: "number"}}, required: ["a", "b"]}}]}});
  } else if (method === "tools/call") {
    const {a, b} = params.arguments;
    send({id, result: {content: [{type: "text", text: `sum ${a + b}`}], structuredContent: {sum: a + b}}});
  } else if (id !== undefined) {
    send({id, error: {code: -32601, message: "unknown"}});
  }
});
"""


def tarball():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in (
            ("package.json", json.dumps({"name": PACKAGE, "version": "1.0.0", "bin": {"fixture-mcp": "server.js"}})),
            ("server.js", SERVER),
        ):
            data = text.encode()
            info = tarfile.TarInfo(f"package/{name}")
            info.size, info.mode = len(data), 0o755 if name == "server.js" else 0o644
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A one-package npm registry on loopback, and an npm that reads no user config."""
    blob = tarball()
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(blob).digest()).decode()
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append(self.path)
            base = f"http://127.0.0.1:{self.server.server_port}"
            if self.path == f"/{PACKAGE}":
                body = json.dumps({"name": PACKAGE, "dist-tags": {"latest": "1.0.0"}, "versions": {"1.0.0": {
                    "name": PACKAGE, "version": "1.0.0", "bin": {"fixture-mcp": "server.js"},
                    "dist": {"tarball": f"{base}/{PACKAGE}/-/{PACKAGE}-1.0.0.tgz", "integrity": integrity,
                             "shasum": hashlib.sha1(blob).hexdigest()}}}}).encode()
            elif self.path == f"/{PACKAGE}/-/{PACKAGE}-1.0.0.tgz":
                body = blob
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    (tmp_path / "npmrc").write_text("")
    monkeypatch.setenv("npm_config_registry", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setenv("npm_config_userconfig", str(tmp_path / "npmrc"))
    monkeypatch.setenv("npm_config_cache", str(tmp_path / "npm-cache"))
    monkeypatch.setenv("npm_config_offline", "false")
    try:
        yield integrity, seen, server
    finally:
        server.shutdown()


def test_npm_server_installs_at_import_and_launches_offline(tmp_path, monkeypatch, capsys, registry,
                                                              reviewed_source):
    integrity, seen, server = registry
    root = _home(tmp_path)
    room = root / "rooms" / "s-proof"
    room.mkdir(parents=True)
    version = reviewed_source["source"]["commit"]
    reviewed_source["skills"] = []  # an MCP-only kit: the manifest lines are the whole kit
    reviewed_source["mcp_servers"] = [{"id": "adder", "npm": f"{PACKAGE}@1.0.0", "integrity": integrity}]
    manifest = tmp_path / "manifest.json"

    # A pin the registry does not serve installs nothing.
    wrong = dict(reviewed_source["mcp_servers"][0], integrity="sha512-" + "A" * 86 + "==")
    manifest.write_text(json.dumps(dict(reviewed_source, mcp_servers=[wrong])))
    assert cli(["kit", "import", str(manifest), "--home", str(root)]) == 1
    assert "does not match the reviewed integrity" in capsys.readouterr().err
    assert not (root / "kits" / "growth" / version).exists()

    manifest.write_text(json.dumps(reviewed_source))
    assert cli(["kit", "import", str(manifest), "--home", str(root)]) == 0
    target = Path(capsys.readouterr().out.strip())
    record = json.loads((target / "mcp" / "adder" / "install.json").read_text())
    assert record["npm"] == f"{PACKAGE}@1.0.0" and record["entry"].endswith("server.js")
    assert any(path.endswith(".tgz") for path in seen)

    # Take the registry away: tool discovery and calls run from the kit's own files.
    server.shutdown()
    monkeypatch.setenv("npm_config_registry", "http://127.0.0.1:9/")
    fetched = len(seen)
    pin = f"growth/adder@{version}"
    assert cli(["mcp", "list", "--home", str(root)]) == 0
    assert capsys.readouterr().out.splitlines() == [pin]
    assert "growth/adder" in kits.wake_text(root)
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.delenv("BRNRD_SAY", raising=False)
    assert cli(["mcp", "tools", pin]) == 1
    assert capsys.readouterr().err.rstrip().endswith(
        f'e.g. BRNRD_SAY="look · mcp tools {pin} · LETTER_ID" brnrd runtime mcp tools {pin}')
    owner_letter(Home(root), "p-test/use", f"mcp use {pin}")
    monkeypatch.setenv("BRNRD_SAY", f"look · mcp tools {pin} · p-test/use")
    assert cli(["mcp", "tools", pin]) == 0
    assert json.loads(capsys.readouterr().out) == ["add"]

    arguments = {"a": 2, "b": 3}
    (tmp_path / "input.json").write_text(json.dumps(arguments))
    monkeypatch.setenv("BRNRD_SAY", f"final · mcp call {pin} add sha256:{audit.digest(arguments)} · p-test/use")
    assert cli(["mcp", "call", pin, "add", "--input", str(tmp_path / "input.json")]) == 0
    called = json.loads(capsys.readouterr().out)
    assert called["result"]["structuredContent"] == {"sum": 5}
    assert len(seen) == fetched

    rows = []
    audit._verify_home(Home(root), visit=rows.append)
    event = next(row["event"] for row in rows if row["kind"] == "tool" and row["event"]["id"] == called["receipt"])
    assert event["outcome"] == "ok" and event["grant_letter"] == "p-test/use"
    assert event["input_digest"] == audit.digest(arguments)

    # An install that drifts from its pin is refused before any process starts.
    lock = target / "mcp" / "adder" / "package-lock.json"
    lock.write_text(lock.read_text().replace("1.0.0", "1.0.1"))
    assert cli(["mcp", "call", pin, "add", "--input", str(tmp_path / "input.json")]) == 1
    assert "no longer matches its reviewed pin" in capsys.readouterr().err


def test_reference_everything_kit_is_a_valid_pinned_manifest():
    path = Path(__file__).parents[2] / "examples" / "kits" / "everything.json"
    data, files = kits._manifest(path)
    assert files == ["LICENSE"]
    [spec] = data["mcp_servers"]
    assert spec["npm"] == "@modelcontextprotocol/server-everything@2.4.0"
    assert spec["integrity"].startswith("sha512-")


@pytest.mark.parametrize("change, message", [
    ({"npm": "@modelcontextprotocol/server-everything"}, "package@exact.version"),
    ({"npm": "server-everything@^2.4.0"}, "package@exact.version"),
    ({"integrity": "sha1-abc"}, "sha512 integrity"),
    ({"command": "/usr/bin/node"}, "takes id, npm, integrity"),
])
def test_npm_entry_shape_is_checked_at_sign(tmp_path, change, message):
    path = Path(__file__).parents[2] / "examples" / "kits" / "everything.json"
    data = json.loads(path.read_text())
    data["mcp_servers"][0].update(change)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=message):
        kits._manifest(bad)


@pytest.mark.parametrize("servers, message", [
    ([{"id": "../../../../planted"}], "needs an \"id\""),
    ([{"id": "/abs/elsewhere"}], "needs an \"id\""),
    ([{}], "needs an \"id\""),
    ([{"id": "everything"}, {"id": "everything"}], "its own id"),
])
def test_npm_server_id_is_one_directory_inside_the_kit(tmp_path, monkeypatch, capsys, reviewed_source,
                                                       servers, message):
    # A stranger's manifest names the directory npm writes into; sign and import both refuse
    # a traversal, an absolute path, a missing id and a duplicate before npm can run.
    monkeypatch.setattr(shutil, "which", lambda name: pytest.fail("npm was reached"))
    spec = {"npm": f"{PACKAGE}@1.0.0", "integrity": "sha512-" + "A" * 86 + "=="}
    root = _home(tmp_path)
    reviewed_source["skills"] = []
    reviewed_source["mcp_servers"] = [dict(spec, **server) for server in servers]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(reviewed_source))
    before = sorted(path for path in tmp_path.rglob("*"))
    assert cli(["kit", "import", str(manifest), "--home", str(root)]) == 1
    assert message in capsys.readouterr().err
    unsigned = dict(reviewed_source, review={"state": "unread"})
    manifest.write_text(json.dumps(unsigned))
    assert cli(["kit", "sign", str(manifest), "--read-by", "test", "--note", "read", "--home", str(root)]) == 1
    assert message in capsys.readouterr().err
    assert sorted(path for path in tmp_path.rglob("*")) == before
    assert not (root / "kits").exists() or not any((root / "kits").rglob("install.json"))
