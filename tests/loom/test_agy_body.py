"""Replay sanitized Antigravity captures through the hook subprocess."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import adapters


BODY = Path(adapters.__file__).parent / "bodies" / "agy"
FIXTURES = Path(__file__).parent / "fixtures" / "agy_hooks_captured.json"


@pytest.fixture
def captured():
    return json.loads(FIXTURES.read_text())


@pytest.fixture
def jack(tmp_path, monkeypatch):
    jack = tmp_path / "fake jack"
    jack.write_text(f"""#!{sys.executable}
import json
import os
import sys
from pathlib import Path

Path(os.environ["JACK_CALL"]).write_text(json.dumps([sys.argv[1:], json.load(sys.stdin)]))
sys.stdout.write(os.environ.get("JACK_REPLY", ""))
""")
    jack.chmod(0o755)
    call = tmp_path / "jack call.json"
    monkeypatch.setenv("BRNRD_JACK", str(jack))
    monkeypatch.setenv("JACK_CALL", str(call))
    monkeypatch.delenv("JACK_REPLY", raising=False)
    return call


def hook(name, raw):
    result = subprocess.run(
        [sys.executable, str(BODY / "hook"), name, "5"],
        input=raw, text=True, capture_output=True, check=True,
    )
    return json.loads(result.stdout)


@pytest.mark.parametrize("boundary", ["now: 2026-12-16 15:06Z\n## Letters\nNew letter\n", ""])
def test_start_injects_core_and_boundary(jack, captured, tmp_path, monkeypatch, boundary):
    core = tmp_path / "core"
    core.write_text("Resident identity")
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("JACK_REPLY", boundary)
    native = captured["shell_start"]
    message = "Resident identity" + ("\n\n" + boundary if boundary else "")
    assert hook("SessionStart", json.dumps(native)) == {
        "injectSteps": [{"systemMessage": {"systemMessage": message}}],
    }
    assert json.loads(jack.read_text()) == [["--event", "start"], {
        "hook_event_name": "SessionStart", "session_id": native["conversationId"],
        "transcript_path": native["transcriptPath"], "cwd": native["cwd"],
    }]


@pytest.mark.parametrize(("reply", "expected"), [
    ({}, {"decision": "allow"}),
    ({"permissionDecision": "deny", "permissionDecisionReason": "Guard refused"},
     {"decision": "deny", "reason": "Guard refused"}),
    ({"permissionDecision": "allow", "updatedInput": {"command": "gated npm test", "WaitMsBeforeAsync": 5000, "toolSummary": "Echo ok command"}},
     {"decision": "allow", "overwrite": {"CommandLine": "gated npm test", "WaitMsBeforeAsync": 5000, "toolSummary": "Echo ok command"}}),
])
def test_pre_passes_command_to_jack(jack, captured, monkeypatch, reply, expected):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": reply}))
    assert hook("PreToolUse", json.dumps(captured["shell_pre"])) == expected
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == "Bash"
    assert payload["tool_use_id"] == captured["shell_pre"]["toolCall"]["id"]
    assert payload["tool_input"] == {"command": "echo ok", "WaitMsBeforeAsync": 5000, "toolSummary": "Echo ok command"}


@pytest.mark.parametrize(("tool", "guard_name"), [("write_file", "Write"), ("edit_file", "Edit")])
def test_pre_passes_file_mutations_to_jack(jack, captured, monkeypatch, tool, guard_name):
    native = captured["shell_pre"]
    native["toolCall"].update(name=tool, args={"Path": "/workspace/project/INDEX.md"})
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"permissionDecision": "deny"}}))
    assert hook("PreToolUse", json.dumps(native))["decision"] == "deny"
    _, payload = json.loads(jack.read_text())
    assert payload["tool_name"] == guard_name
    assert payload["tool_input"] == {"file_path": "/workspace/project/INDEX.md"}


def test_post_replays_captured_read(jack, captured, monkeypatch):
    native = captured["read_post"]
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"additionalContext": "Loom note"}}))
    assert hook("PostToolUse", json.dumps(native)) == {
        "overwriteResult": native["result"] + "\n\nLoom note",
    }
    assert json.loads(jack.read_text()) == [["--event", "post"], {
        "hook_event_name": "PostToolUse",
        "session_id": native["conversationId"],
        "transcript_path": native["transcriptPath"],
        "cwd": native["cwd"],
        "tool_name": "Read",
        "tool_use_id": native["toolCall"]["id"],
        "tool_input": {"file_path": native["toolCall"]["args"]["Path"]},
        "tool_response": native["result"],
    }]


def test_pre_replays_captured_denial(jack, captured, monkeypatch):
    native = captured["shell_denied_pre"]
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "permissionDecision": "deny", "permissionDecisionReason": "Probe refused",
    }}))
    assert hook("PreToolUse", json.dumps(native)) == {"decision": "deny", "reason": "Probe refused"}
    _, payload = json.loads(jack.read_text())
    assert payload["tool_name"] == "Bash"
    assert payload["tool_input"]["command"] == "touch blocked-marker"


@pytest.mark.parametrize(("with_result", "error"), [(True, ""), (False, "Command failed"), (False, "")])
def test_post_appends_note_to_available_output(jack, captured, monkeypatch, with_result, error):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"additionalContext": "Loom note"}}))
    native = captured["shell_post"]
    if not with_result:
        del native["result"]
    native["error"] = error
    output = native.get("result") or error
    expected = {"overwriteResult": output + "\n\nLoom note"} if output else {}
    assert hook("PostToolUse", json.dumps(native)) == expected
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["tool_use_id"] == captured["shell_pre"]["toolCall"]["id"]
    assert payload["hook_event_name"] == ("PostToolUseFailure" if error else "PostToolUse")
    assert payload["tool_response"] == native.get("result")


@pytest.mark.parametrize("repeated", [False, True])
def test_stop_passes_continuation_and_translates_jack_decision(jack, captured, monkeypatch, repeated):
    native = dict(captured["read_stop"], continuationActive=repeated)
    if not repeated:
        monkeypatch.setenv("JACK_REPLY", json.dumps({"decision": "block", "reason": "New letter"}))
    assert hook("Stop", json.dumps(native)) == (
        {} if repeated else {"decision": "continue", "reason": "New letter"}
    )
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "stop"]
    assert payload["stop_hook_active"] is repeated


@pytest.mark.parametrize("event", ["SessionStart", "PreToolUse", "PostToolUse", "Stop"])
def test_garbage_input_still_outputs_valid_json(event):
    result = hook(event, "garbage")
    if event == "PreToolUse":
        assert result["decision"] == "deny"
    else:
        assert result == {}


@pytest.mark.parametrize("failure", ["missing", "invalid-reply"])
def test_pre_denies_when_jack_cannot_be_read(jack, captured, monkeypatch, failure):
    if failure == "missing":
        monkeypatch.delenv("BRNRD_JACK")
    else:
        monkeypatch.setenv("JACK_REPLY", "garbage")
    assert hook("PreToolUse", json.dumps(captured["shell_pre"]))["decision"] == "deny"


@pytest.mark.parametrize("model", ["", "gemini-pro"])
def test_run_installs_room_hooks_and_launches_headless(tmp_path, jack, monkeypatch, model):
    # The only agy on PATH for this test is a stub that records argv and cwd.
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    agy = fake_bin / "agy"
    agy.write_text(f"""#!{sys.executable}
import json, os, sys
print(json.dumps([os.getcwd(), sys.argv[1:]]))
""")
    agy.chmod(0o755)
    room = tmp_path / "room with spaces"
    room.mkdir()
    core = room / "core"
    core.write_text("Identity")
    occasion = room / "occasion"
    occasion.write_text("Incoming letter")
    monkeypatch.setenv("PATH", str(fake_bin))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # ~/.local/bin/agy of this machine is not this test's
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("BRNRD_OCCASION", str(occasion))
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "370")
    result = subprocess.run(
        [sys.executable, str(BODY / "run"), str(room), model], capture_output=True, text=True, check=True,
    )
    launched_cwd, argv = json.loads(result.stdout)
    assert Path(launched_cwd).samefile(room)
    assert argv == ["-p", "Incoming letter", "--output-format", "stream-json",
                    "--dangerously-skip-permissions"] + (
        ["--model", model] if model else []
    )
    hooks = json.loads((room / ".agents/hooks.json").read_text())["brnrd"]
    assert hooks.keys() == {"SessionStart", "PreToolUse", "PostToolUse", "Stop"}
    for name in hooks:
        (entry,) = hooks[name]
        if name in {"SessionStart", "Stop"}:
            handler = entry
        else:
            assert entry["matcher"] == "*"
            (handler,) = entry["hooks"]
        assert handler.keys() == {"type", "command", "timeout"}
        assert handler["type"] == "command"
        timeout = 370 if name == "Stop" else 60
        assert handler["timeout"] == timeout
        assert shlex.split(handler["command"]) == [sys.executable, str(BODY / "hook"), name, str(timeout - 5)]


def test_usage_is_unmetered(tmp_path, monkeypatch):
    stub = tmp_path / "agy"
    stub.write_text("#!/bin/sh\nexit 0\n")  # login --status: signed in
    stub.chmod(0o755)
    monkeypatch.setenv("BRNRD_AGY_BIN", str(stub))
    result = subprocess.run(
        [sys.executable, str(BODY / "usage")], capture_output=True, text=True, check=True,
    )
    usage = json.loads(result.stdout)
    assert usage["state"] == "unmetered" and usage["windows"] == []


def test_usage_reports_not_signed_in(tmp_path, monkeypatch):
    stub = tmp_path / "agy"
    stub.write_text("#!/bin/sh\nexit 1\n")  # login --status: not signed in
    stub.chmod(0o755)
    monkeypatch.setenv("BRNRD_AGY_BIN", str(stub))
    result = subprocess.run(
        [sys.executable, str(BODY / "usage")], capture_output=True, text=True, check=True,
    )
    usage = json.loads(result.stdout)
    assert usage["windows"] == []
    assert "state" not in usage and usage["error"] == "Antigravity is not signed in: run agy login"


def test_signed_in_is_none_when_the_status_check_times_out(tmp_path, monkeypatch):
    from brr import agy_body
    stub = tmp_path / "agy"
    stub.write_text("#!/bin/sh\nsleep 5\nexit 0\n")
    stub.chmod(0o755)
    monkeypatch.setattr(agy_body, "LOGIN_STATUS_TIMEOUT", 0.3)
    assert agy_body.signed_in(str(stub)) is None


@pytest.mark.parametrize("fraction,reset,groups,expected", [
    (0.96, "2026-12-23T13:40:05Z", 1, 96),
    (0, "2026-12-23T13:40:05Z", 1, 0),
    (True, "2026-12-23T13:40:05Z", 1, None),
    (float("nan"), "2026-12-23T13:40:05Z", 1, None),
    (1.01, "2026-12-23T13:40:05Z", 1, None),
    (0.5, "2026-12-23T13:40:05", 1, None),
    (0.5, "unknown", 1, None),
    (0.5, "2026-12-23T13:40:05Z", 2, None),
])
def test_weekly_allowance(fraction, reset, groups, expected, monkeypatch):
    from brr.agy_body import usage_windows

    bucket = {"window": "weekly", "remaining_fraction": fraction, "reset_time": reset}
    payload = {"status": "SUCCESS", "command": {
        "name": "usage", "data": {"groups": [{"buckets": [bucket]}] * groups},
    }}

    def run(argv, *, capture_output, text, timeout, check):
        assert argv == ["agy", "usage", "--json"]
        assert timeout == 5
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload))

    monkeypatch.setattr(subprocess, "run", run)
    windows, reason = usage_windows("agy")
    if expected is None:
        assert windows == []
    else:
        assert windows == [("week", expected, 1798033205.0)]
    assert bool(reason) == (groups > 1)
