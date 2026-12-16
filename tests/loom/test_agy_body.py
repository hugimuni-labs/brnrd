"""Adapter tests using inputs derived from https://antigravity.google/docs/hooks/."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import adapters


BODY = Path(adapters.__file__).parent / "bodies" / "agy"
FIXTURES = Path(__file__).parent / "fixtures" / "agy_hooks_doc_derived.json"


@pytest.fixture
def doc_derived():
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
print(os.environ.get("JACK_REPLY", ""))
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


def test_start_injects_core_and_boundary(jack, doc_derived, tmp_path, monkeypatch):
    core = tmp_path / "core"
    core.write_text("Resident identity")
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"additionalContext": "New letter"}}))
    native = doc_derived["SessionStart"]
    assert hook("SessionStart", json.dumps(native)) == {
        "injectSteps": [{"systemMessage": {"systemMessage": "Resident identity\n\nNew letter"}}],
    }
    assert json.loads(jack.read_text()) == [["--event", "start"], {
        "hook_event_name": "SessionStart", "session_id": native["conversationId"],
        "transcript_path": native["transcriptPath"], "cwd": native["cwd"],
    }]


@pytest.mark.parametrize(("reply", "expected"), [
    ({}, {"decision": "auto_approve"}),
    ({"permissionDecision": "deny", "permissionDecisionReason": "Guard refused"},
     {"decision": "deny", "reason": "Guard refused"}),
    ({"permissionDecision": "allow", "updatedInput": {"command": "gated npm test", "WaitMsBeforeAsync": 5000}},
     {"decision": "auto_approve", "overwrite": {"CommandLine": "gated npm test", "WaitMsBeforeAsync": 5000}}),
])
def test_pre_passes_command_to_jack(jack, doc_derived, monkeypatch, reply, expected):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": reply}))
    assert hook("PreToolUse", json.dumps(doc_derived["PreToolUse"])) == expected
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == "Bash"
    assert payload["tool_use_id"] == "toolu_01"
    assert payload["tool_input"] == {"command": "npm test", "WaitMsBeforeAsync": 5000}


@pytest.mark.parametrize(("tool", "guard_name"), [("write_file", "Write"), ("edit_file", "Edit")])
def test_pre_passes_file_mutations_to_jack(jack, doc_derived, monkeypatch, tool, guard_name):
    native = doc_derived["PreToolUse"]
    native["toolCall"].update(name=tool, args={"Path": "/workspace/project/INDEX.md"})
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"permissionDecision": "deny"}}))
    assert hook("PreToolUse", json.dumps(native))["decision"] == "deny"
    _, payload = json.loads(jack.read_text())
    assert payload["tool_name"] == guard_name
    assert payload["tool_input"] == {"file_path": "/workspace/project/INDEX.md"}


@pytest.mark.parametrize(("with_result", "error"), [(True, ""), (False, "Command failed"), (False, "")])
def test_post_appends_note_to_available_output(jack, doc_derived, monkeypatch, with_result, error):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"additionalContext": "Loom note"}}))
    native = doc_derived["PostToolUse"]
    if not with_result:
        del native["result"]
    native["error"] = error
    output = native.get("result") or error
    expected = {"overwriteResult": output + "\n\nLoom note"} if output else {}
    assert hook("PostToolUse", json.dumps(native)) == expected
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["tool_use_id"] == doc_derived["PreToolUse"]["toolCall"]["id"]
    assert payload["hook_event_name"] == ("PostToolUseFailure" if error else "PostToolUse")
    assert payload["tool_response"] == native.get("result")


@pytest.mark.parametrize("repeated", [False, True])
def test_stop_passes_continuation_and_translates_jack_decision(jack, doc_derived, monkeypatch, repeated):
    native = dict(doc_derived["Stop"], continuationActive=repeated)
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
def test_pre_denies_when_jack_cannot_be_read(jack, doc_derived, monkeypatch, failure):
    if failure == "missing":
        monkeypatch.delenv("BRNRD_JACK")
    else:
        monkeypatch.setenv("JACK_REPLY", "garbage")
    assert hook("PreToolUse", json.dumps(doc_derived["PreToolUse"]))["decision"] == "deny"


@pytest.mark.parametrize("model", ["", "gemini-pro"])
def test_run_installs_room_hooks_and_launches_headless(tmp_path, jack, monkeypatch, doc_derived, model):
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
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("BRNRD_OCCASION", str(occasion))
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "370")
    result = subprocess.run(
        [sys.executable, str(BODY / "run"), str(room), model], capture_output=True, text=True, check=True,
    )
    launched_cwd, argv = json.loads(result.stdout)
    assert Path(launched_cwd).samefile(room)
    assert argv == ["-p", "Incoming letter", "--output-format", "stream-json"] + (
        ["--model", model] if model else []
    )
    hooks = json.loads((room / ".agents/hooks.json").read_text())["brnrd"]
    assert hooks.keys() == doc_derived.keys()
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


def test_usage_is_unmetered():
    result = subprocess.run(
        [sys.executable, str(BODY / "usage")], capture_output=True, text=True, check=True,
    )
    usage = json.loads(result.stdout)
    assert usage["state"] == "unmetered" and usage["windows"] == []
