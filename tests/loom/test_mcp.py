"""Exercise the room CLI against a real stdio server and journal."""
import json
import os
from pathlib import Path
import sys

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import audit, kits, mcp
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append

from test_kits import reviewed_source  # noqa: F401 - shared kit import fixture
from test_project_repos import _home

FIXTURE = Path(__file__).parent / "fixtures" / "mcp_echo.py"


def owner_letter(home, ident, words):
    # The port stamps this identity on an authenticated owner's letter.
    append(home, Fact(kind="letter", by="person:test", id=ident,
                      data={"id": ident, "from": "person:test", "to": "thread:work", "body": words}))


def test_mcp_cli(tmp_path, monkeypatch, capsys, reviewed_source):
    root = _home(tmp_path)
    home = Home(root)
    room = root / "rooms" / "s-proof"
    room.mkdir(parents=True)
    pid_file = tmp_path / "pid"
    args_file = tmp_path / "input.json"
    manifest = tmp_path / "manifest.json"
    reviewed_source["mcp_servers"] = [
        {"id": "echo", "command": sys.executable, "args": [str(FIXTURE), str(pid_file), "--stubborn"]},
        {"id": "keyed", "key": "secret", "command": sys.executable},
    ]
    reviewed_source["mcp_declarations"] = [{"id": "inert", "command": "npx"}]
    manifest.write_text(json.dumps(reviewed_source))
    assert cli(["kit", "import", str(manifest), "--home", str(root)]) == 0
    capsys.readouterr()
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.delenv("BRNRD_MARKS", raising=False)
    monkeypatch.delenv("BRNRD_SAY", raising=False)
    version = reviewed_source["source"]["commit"]
    pin = f"growth/echo@{version}"

    def run(*args, expected=0):
        assert cli(["mcp", *args]) == expected
        return capsys.readouterr()

    def cite(target, ident, reach="final"):
        monkeypatch.setenv("BRNRD_SAY", f"{reach} · {target} · {ident}")

    def check_reaped():
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
        assert not list((room / "tmp").glob("mcp-*"))

    def call(tool, arguments, ident, expected=0):
        args_file.write_text(json.dumps(arguments))
        target = f"mcp call {pin} {tool} sha256:{audit.digest(arguments)}"
        cite(target, ident)
        return run("call", pin, tool, "--input", str(args_file), expected=expected)

    listing = run("list", "--home", str(root)).out
    assert listing.splitlines() == [pin, f"growth/keyed@{version}"]
    assert "growth/echo" in kits.wake_text(root)
    assert "names a key" in run("tools", "growth/keyed", expected=1).err
    args_file.write_text('{"text":"private echo"}')
    refusal = run("call", pin, "echo", "--input", str(args_file), expected=1).err
    # One fix with one example line: the narrowest applicable scope for this call.
    assert refusal.count(f"`mcp call {pin} echo`") == 1
    assert f"`mcp use {pin}`" not in refusal
    assert "Ask for one scope line" not in refusal and refusal.count("e.g.") == 1

    owner_letter(home, "p-test/other", f"mcp use growth/echo@{'0' * 40}")
    owner_letter(home, "p-test/echo", f"mcp call {pin} echo")
    owner_letter(home, "p-test/use", f"mcp use {pin}")
    owner_letter(home, "p-test/fail", f"mcp call {pin} fail")
    cite(f"mcp tools {pin}", "p-test/other", "look")
    assert "owner authorization required" in run("tools", pin, expected=1).err
    wrong_server = call("echo", {"text": "private echo"}, "p-test/other", expected=1).err
    assert f"`mcp call {pin} echo`" in wrong_server and f"`mcp use {pin}`" not in wrong_server
    wrong_tool = call("echo", {"text": "private echo"}, "p-test/fail", expected=1).err
    assert f"`mcp call {pin} echo`" in wrong_tool and f"`mcp use {pin}`" not in wrong_tool
    assert "owner authorization required" in call("fail", {"text": "private input"}, "p-test/echo", expected=1).err
    cite(f"mcp tools {pin}", "p-test/echo", "look")
    tools_refusal = run("tools", pin, expected=1).err
    assert f"`mcp use {pin}`" in tools_refusal and f"`mcp call {pin}`" not in tools_refusal
    assert not pid_file.exists()

    cite(f"mcp tools {pin}", "p-test/use", "look")
    assert json.loads(run("tools", pin).out) == ["echo", "fail"]
    check_reaped()
    cite(f"mcp tools {pin} echo", "p-test/use", "look")
    assert json.loads(run("tools", pin, "echo").out)["required"] == ["text"]
    assert not pid_file.with_suffix(".calls").exists()

    # Exercise both the running writer and the offline journal path.
    writer = audit.start(home, True)
    try:
        assert "does not match" in call("echo", {"text": 1}, "p-test/echo", expected=1).err
        assert not pid_file.with_suffix(".calls").exists()
        result = json.loads(call("echo", {"text": "private echo"}, "p-test/echo").out)
        assert result["result"]["content"][0]["text"] == "private echo"
        first = json.loads(call("echo", {"text": "first reusable input"}, "p-test/use").out)
        second = json.loads(call("echo", {"text": "second reusable input"}, "p-test/use").out)
        failed = json.loads(call("fail", {"text": "private input"}, "p-test/use", expected=1).out)
        assert failed["result"]["isError"]
        check_reaped()
        monkeypatch.setattr(mcp, "TIMEOUT", 2)
        assert "outcome may be unknown" in call("echo", {"text": "sleep fixture"}, "p-test/use", expected=1).err
        check_reaped()
        rows = []
        audit._verify_home(home, visit=rows.append)
    finally:
        writer.close()

    receipts = {row["event"]["id"]: row["event"] for row in rows if row["kind"] == "tool"}
    event = receipts[result["receipt"]]
    assert event["outcome"] == "ok" and event["grant_letter"] == "p-test/echo"
    assert event["server"] == "growth/echo" and event["version"] == version
    assert event["input_digest"] == audit.digest({"text": "private echo"})
    for result, text in ((first, "first reusable input"), (second, "second reusable input")):
        event = receipts[result["receipt"]]
        assert event["outcome"] == "ok" and event["grant_letter"] == "p-test/use"
        assert event["input_digest"] == audit.digest({"text": text})
    assert receipts[failed["receipt"]]["outcome"] == "tool-error"
    for payload in ("private echo", "private input", "fixture failure"):
        assert payload not in json.dumps(rows)
    assert "outcome-unknown" in {event["outcome"] for event in receipts.values()}
    assert pid_file.with_suffix(".calls").read_text().splitlines() == ["echo", "echo", "echo", "fail", "echo"]
