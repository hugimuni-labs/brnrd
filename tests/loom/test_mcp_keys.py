"""Owner CLI and room CLI share a credential store, with no value in their outputs."""

import json
import sys

import pytest

from brr.cli import main as owner_cli
from brr.loom.runtime import audit, mcp_keys
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home

from test_kits import reviewed_source  # noqa: F401 - shared kit import fixture
from test_mcp import FIXTURE, owner_letter
from test_project_repos import _home


def test_keyed_mcp_owner_and_room_cli(tmp_path, monkeypatch, capsys, reviewed_source):
    root = _home(tmp_path)
    room = root / "rooms" / "s-proof"
    room.mkdir(parents=True)
    data = {}
    reads = []
    secret = 'fixture_"with_quote"_☃'

    class Store:
        def read(self, service, key):
            reads.append((service, key))
            return data.get((service, key))

        def write(self, service, key, value):
            data[service, key] = value

    monkeypatch.setattr(mcp_keys, "store", Store)
    monkeypatch.setattr(mcp_keys.getpass, "getpass", lambda prompt: secret)
    for name in ("BRNRD_ROOM", "BRNRD_WAKE", "BRNRD_BODY_SHELL"):
        monkeypatch.delenv(name, raising=False)

    version = reviewed_source["source"]["commit"]
    pin = f"growth/echo@{version}"
    pid = tmp_path / "pid"
    reviewed_source["review"] = {"state": "unread"}
    reviewed_source["mcp_servers"] = [
        {"id": "echo", "command": sys.executable, "keys": ["FIXTURE_TOKEN"],
         "args": [str(FIXTURE), str(pid), "--keyed"]},
    ]
    manifest = tmp_path / "kit.json"
    manifest.write_text(json.dumps(reviewed_source))
    home = ["--home", str(root)]
    assert cli(["kit", "sign", str(manifest), "--read-by", "test", "--note", "read", *home]) == 0
    assert cli(["kit", "import", str(manifest), *home]) == 0
    capsys.readouterr()

    key_command = ["mcp-key", "growth/echo", "FIXTURE_TOKEN", *home]
    with pytest.raises(SystemExit) as exc:
        owner_cli(key_command)
    assert exc.value.code == 1
    assert "interactive terminal" in capsys.readouterr().err
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    with pytest.raises(SystemExit) as exc:
        owner_cli(key_command)
    assert exc.value.code == 1
    assert "owner's terminal" in capsys.readouterr().err
    assert not data

    owner_letter(Home(root), "p-test/plain", f"mcp use {pin}")
    owner_letter(Home(root), "p-test/keyed", f"mcp use {pin} with keys FIXTURE_TOKEN")
    mark = f"look · mcp tools {pin} with keys FIXTURE_TOKEN"
    monkeypatch.setenv("BRNRD_SAY", f"{mark} · p-test/plain")
    assert cli(["mcp", "tools", pin]) == 1
    assert f"mcp use {pin} with keys FIXTURE_TOKEN" in capsys.readouterr().err
    assert not reads and not pid.exists()

    monkeypatch.setenv("BRNRD_SAY", f"{mark} · p-test/keyed")
    assert cli(["mcp", "tools", pin]) == 1
    missing = capsys.readouterr().err
    assert "Missing MCP keys: FIXTURE_TOKEN" in missing
    assert not pid.exists()

    monkeypatch.delenv("BRNRD_ROOM")
    owner_cli(key_command)
    stdout, stderr = capsys.readouterr()
    assert "Saved FIXTURE_TOKEN for growth/echo" in stdout
    assert secret not in stdout + stderr and list(data.values()) == [secret]

    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("FIXTURE_TOKEN", "ambient override")
    monkeypatch.setenv("UNRELATED_TOKEN", "ambient unrelated")
    monkeypatch.setenv("BRNRD_SAY", f"look · mcp tools {pin} echo with keys FIXTURE_TOKEN · p-test/keyed")
    assert cli(["mcp", "tools", pin, "echo"]) == 0
    stdout, stderr = capsys.readouterr()
    assert not stderr
    assert json.loads(stdout)["description"] == "fixture credential: [REDACTED]"

    arguments = {"text": "hello"}
    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps(arguments))
    owner_letter(Home(root), "p-test/wrongtool", f"mcp call {pin} fail with keys FIXTURE_TOKEN")
    monkeypatch.setenv(
        "BRNRD_SAY",
        f"final · mcp call {pin} echo sha256:{audit.digest(arguments)} with keys FIXTURE_TOKEN · p-test/wrongtool",
    )
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_file)]) == 1
    wrong = capsys.readouterr().err
    assert f"`mcp call {pin} echo with keys FIXTURE_TOKEN`" in wrong
    assert f"`mcp use {pin} with keys FIXTURE_TOKEN`" not in wrong
    monkeypatch.setenv(
        "BRNRD_SAY",
        f"final · mcp call {pin} echo sha256:{audit.digest(arguments)} with keys FIXTURE_TOKEN · p-test/keyed",
    )
    assert cli(["mcp", "call", pin, "echo", "--input", str(input_file)]) == 0
    stdout, stderr = capsys.readouterr()
    result = json.loads(stdout)
    assert not stderr and secret not in stdout
    assert result["redacted"] is True
    assert result["result"]["content"][1]["text"] == "[REDACTED] / [REDACTED]"
    assert result["result"]["structuredContent"] == {"[REDACTED]": ["[REDACTED]"]}
    rows = []
    audit._verify_home(Home(root), visit=rows.append)
    event = next(row["event"] for row in rows if row.get("event", {}).get("id") == result["receipt"])
    assert event["redacted"] and event["output_digest"] == audit.digest(result["result"])
    assert secret not in json.dumps(rows, ensure_ascii=False)
