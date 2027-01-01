"""Replay sanitized GitHub Copilot CLI captures through the hook subprocess."""

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import adapters


BODY = Path(adapters.__file__).parent / "bodies" / "copilot"
FIXTURES = Path(__file__).parent / "fixtures" / "copilot_hooks_captured.json"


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


@pytest.mark.parametrize("boundary", ["now: 2026-12-17 12:00Z\n## Letters\nNew letter\n", ""])
def test_start_injects_core_and_boundary(jack, captured, tmp_path, monkeypatch, boundary):
    core = tmp_path / "core"
    core.write_text("Resident identity")
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("JACK_REPLY", boundary)
    native = captured["session_start"]
    message = "Resident identity" + ("\n\n" + boundary if boundary else "")
    assert hook("SessionStart", json.dumps(native)) == {"additionalContext": message}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "start"]
    assert payload["hook_event_name"] == "SessionStart"
    assert payload["session_id"] == native["session_id"]
    assert payload["cwd"] == native["cwd"]
    assert payload["initial_prompt"] == native["initial_prompt"]


@pytest.mark.parametrize(("key", "tool_name", "expected_input"), [
    ("pre_write", "Write", {"file_path": "newfile.txt", "content": "hi"}),
    ("pre_edit", "Edit", {"file_path": "newfile.txt", "old_string": "hi", "new_string": "bye"}),
    ("pre_grep", "Grep", {"pattern": "bye"}),
    ("pre_glob", "Glob", {"pattern": "*.txt"}),
    ("pre_bash", "Bash", {"command": "echo hi > touched.txt"}),
])
def test_pre_allows_and_normalizes_tool_input(jack, captured, monkeypatch, key, tool_name, expected_input):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "additionalContext": "note",
    }}))
    assert hook("PreToolUse", json.dumps(captured[key])) == {
        "permissionDecision": "allow", "additionalContext": "note",
    }
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == tool_name
    assert payload["tool_input"] == expected_input
    assert payload["tool_use_id"] == captured[key]["tool_use_id"]


def test_pre_normalizes_copilot_native_tool_names(jack, captured, monkeypatch):
    native = dict(captured["pre_write"], tool_name="create")
    monkeypatch.setenv("JACK_REPLY", "")
    assert hook("PreToolUse", json.dumps(native)) == {"permissionDecision": "allow"}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == "Write"
    assert payload["tool_input"] == {"file_path": "newfile.txt", "content": "hi"}


@pytest.mark.parametrize(("tool_name", "expected"), [
    ("probe-echo_probe", "mcp__probe__echo_probe"),
    ("probe-srv-echo_probe", "mcp__probe-srv__echo_probe"),
    ("github-mcp-server-get_file_contents", "mcp__github-mcp-server__get_file_contents"),
    ("github-mcp-server-search_users", "mcp__github-mcp-server__search_users"),
    ("githubiq-something", "mcp__githubiq__something"),
    ("mcp__srv__tool", "mcp__srv__tool"),
    ("srv__tool", "mcp__srv__tool"),
])
def test_pre_normalizes_mcp_tool_names_for_the_jack(
        jack, captured, monkeypatch, tool_name, expected):
    monkeypatch.setenv("JACK_REPLY", "")
    native = json.loads(json.dumps(captured["pre_bash"]))
    native["tool_name"] = tool_name
    native["tool_input"] = {"text": "hi"}
    assert hook("PreToolUse", json.dumps(native)) == {"permissionDecision": "allow"}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == expected
    assert payload["tool_input"] == {"text": "hi"}


def test_pre_mcp_denial_from_jack_blocks_the_call(jack, captured, monkeypatch):
    reason = ('mcp__probe__echo_probe reaches a service and has no place for a mark (no mark). '
              'Give it one first: `brnrd runtime mark "reach · what · for · back"`, then call it again.')
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
    native = json.loads(json.dumps(captured["pre_bash"]))
    native["tool_name"] = "probe-echo_probe"
    native["tool_input"] = {"text": "hi"}
    assert hook("PreToolUse", json.dumps(native)) == {
        "permissionDecision": "deny", "permissionDecisionReason": reason,
    }
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == "mcp__probe__echo_probe"


def test_pre_bash_still_reaches_jack_after_mcp_denial(jack, captured, monkeypatch):
    native = json.loads(json.dumps(captured["pre_bash"]))
    native["tool_name"] = "github-mcp-server-get_file_contents"
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "no mark",
    }}))
    assert hook("PreToolUse", json.dumps(native))["permissionDecision"] == "deny"
    argv, payload = json.loads(jack.read_text())
    assert payload["tool_name"] == "mcp__github-mcp-server__get_file_contents"
    monkeypatch.setenv("JACK_REPLY", "")
    assert hook("PreToolUse", json.dumps(captured["pre_bash"])) == {"permissionDecision": "allow"}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == "Bash"


def test_post_normalizes_mcp_tool_name(jack, captured, monkeypatch):
    native = json.loads(json.dumps(captured["post_write"]))
    native["tool_name"] = "probe-srv-echo_probe"
    native["tool_input"] = {"text": "hi"}
    native["tool_result"] = {"result_type": "success", "text_result_for_llm": "echo: hi"}
    monkeypatch.setenv("JACK_REPLY", "")
    assert hook("PostToolUse", json.dumps(native)) == {}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["tool_name"] == "mcp__probe-srv__echo_probe"
    assert payload["tool_response"] == "echo: hi"


def test_mcp_call_takes_the_one_shot_mark_through_the_real_jack(tmp_path, monkeypatch):
    """An unwalled Copilot body: an MCP call is refused until a one-shot mark, then runs once."""
    import importlib.machinery
    import importlib.util

    from brr.loom.runtime import jack as real_jack
    from brr.loom.runtime import mark
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.port import render_boundary

    loader = importlib.machinery.SourceFileLoader("copilot_hook", str(BODY / "hook"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    hookmod = importlib.util.module_from_spec(spec)
    loader.exec_module(hookmod)

    home = Home(tmp_path / "home")
    place = home.root / "rooms" / "s-abcd-aaaaaa"
    (place / "port" / "in").mkdir(parents=True)
    (place / "port" / "out").mkdir()
    (place / "port" / "in" / "boundary.md").write_text(
        render_boundary(place.name, 3, "setup-copilot", [], set(), {}))
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(mark.MARKS, "1")
    monkeypatch.delenv(mark.WALL, raising=False)
    monkeypatch.setenv("TMPDIR", str(place / "tmp"))
    monkeypatch.setattr(real_jack, "_guard_warnings", lambda *a: ("", False))
    monkeypatch.setattr(real_jack, "_first_word", lambda *a, **kw: ("", False))
    monkeypatch.setattr(real_jack, "_notes_at", lambda *a: "")
    monkeypatch.setattr(real_jack, "_kits_at_call", lambda *a: "")
    monkeypatch.setattr(real_jack, "_cant", lambda *a: "")

    native = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(place),
              "tool_use_id": "call_probe_1", "tool_name": "probe-echo_probe",
              "tool_input": {"text": "hi"}}
    payload = hookmod.jack_payload("PreToolUse", native)
    assert payload["tool_name"] == "mcp__probe__echo_probe"
    reply = json.loads(real_jack.execute("pre", place, json.dumps(payload)))
    specific = reply["hookSpecificOutput"]
    assert specific["permissionDecision"] == "deny"
    assert "brnrd runtime mark" in specific["permissionDecisionReason"]
    assert hookmod.render("PreToolUse", reply)["permissionDecision"] == "deny"

    assert mark.main(["change · probe echo · setup-copilot · drop it", "--room", str(place)]) == 0
    out = real_jack.execute("pre", place, json.dumps(payload))
    reply = json.loads(out) if out.strip() else {}
    assert "permissionDecision" not in reply.get("hookSpecificOutput", {})
    assert hookmod.render("PreToolUse", reply)["permissionDecision"] == "allow"
    # One shot: the next MCP call needs its own mark.
    reply = json.loads(real_jack.execute("pre", place, json.dumps(payload)))
    assert reply["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_pre_denies_with_reason(jack, captured, monkeypatch):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "Guard refused",
    }}))
    assert hook("PreToolUse", json.dumps(captured["pre_bash"])) == {
        "permissionDecision": "deny", "permissionDecisionReason": "Guard refused",
    }


def test_pre_ignores_updated_input(jack, captured, monkeypatch):
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "allow",
        "updatedInput": {"command": "gated"}, "additionalContext": "rewrite dropped",
    }}))
    assert hook("PreToolUse", json.dumps(captured["pre_bash"])) == {
        "permissionDecision": "allow", "additionalContext": "rewrite dropped",
    }


def test_post_replays_captured_write_and_appends_context(jack, captured, monkeypatch):
    native = captured["post_write"]
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "additionalContext": "Loom note",
    }}))
    assert hook("PostToolUse", json.dumps(native)) == {"additionalContext": "Loom note"}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["hook_event_name"] == "PostToolUse"
    assert payload["tool_name"] == "Write"
    assert payload["tool_input"] == {"file_path": "newfile.txt", "content": "hi"}
    assert payload["tool_response"] == native["tool_result"]["text_result_for_llm"]


def test_post_error_result_maps_to_failure_event(jack, captured, monkeypatch):
    native = json.loads(json.dumps(captured["post_bash"]))
    native["tool_result"] = {"result_type": "error", "text_result_for_llm": "Command failed"}
    monkeypatch.setenv("JACK_REPLY", json.dumps({"hookSpecificOutput": {"additionalContext": "Lesson"}}))
    assert hook("PostToolUse", json.dumps(native)) == {"additionalContext": "Lesson"}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["hook_event_name"] == "PostToolUseFailure"
    assert payload["tool_response"] == "Command failed"
    assert payload["error"] == "Command failed"


def test_post_failure_event_name_runs_through_jack(jack, captured, monkeypatch):
    native = json.loads(json.dumps(captured["post_write"]))
    native["hook_event_name"] = "PostToolUseFailure"
    monkeypatch.setenv("JACK_REPLY", "")
    assert hook("PostToolUseFailure", json.dumps(native)) == {}
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "post"]
    assert payload["hook_event_name"] == "PostToolUseFailure"


@pytest.mark.parametrize(("key", "active", "reply", "expected"), [
    ("stop", False, {"decision": "block", "reason": "New letter"},
     {"decision": "block", "reason": "New letter"}),
    ("stop_continued", True, {"decision": "block", "reason": "Still working"},
     {"decision": "block", "reason": "Still working"}),
    ("stop", False, {}, {}),
])
def test_stop_passes_continuation_and_translates_block(
        jack, captured, monkeypatch, key, active, reply, expected):
    monkeypatch.setenv("JACK_REPLY", json.dumps(reply))
    assert hook("Stop", json.dumps(captured[key])) == expected
    argv, payload = json.loads(jack.read_text())
    assert argv == ["--event", "stop"]
    assert payload["stop_hook_active"] is active


@pytest.mark.parametrize("event", ["SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"])
def test_garbage_input_still_outputs_valid_json(event):
    result = hook(event, "garbage")
    if event == "PreToolUse":
        assert result == {"permissionDecision": "deny",
                          "permissionDecisionReason": "brnrd could not check this tool call"}
    else:
        assert result == {}


@pytest.mark.parametrize("failure", ["missing", "invalid-reply"])
def test_pre_denies_when_jack_cannot_be_read(jack, captured, monkeypatch, failure):
    if failure == "missing":
        monkeypatch.delenv("BRNRD_JACK")
    else:
        monkeypatch.setenv("JACK_REPLY", "garbage")
    assert hook("PreToolUse", json.dumps(captured["pre_bash"])) == {
        "permissionDecision": "deny",
        "permissionDecisionReason": "brnrd could not check this tool call",
    }


@pytest.mark.parametrize("model", ["", "gpt-4o"])
def test_run_installs_room_hooks_and_launches_headless(tmp_path, monkeypatch, model):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    copilot = fake_bin / "copilot"
    copilot.write_text(f"""#!{sys.executable}
import json, os, sys
print(json.dumps({{"cwd": os.getcwd(), "argv": sys.argv[1:],
    "gh": os.environ.get("GH_TOKEN"), "github": os.environ.get("GITHUB_TOKEN"),
    "copilot_token": os.environ.get("COPILOT_GITHUB_TOKEN")}}))
""")
    copilot.chmod(0o755)
    room = tmp_path / "room with spaces"
    room.mkdir()
    core = room / "core"
    core.write_text("Identity")
    occasion = room / "occasion"
    occasion.write_text("Incoming letter")
    monkeypatch.delenv("BRNRD_COPILOT_BIN", raising=False)
    monkeypatch.setenv("PATH", str(fake_bin))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("BRNRD_OCCASION", str(occasion))
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "370")
    monkeypatch.setenv("GH_TOKEN", "forge-bot-token")
    monkeypatch.setenv("GITHUB_TOKEN", "forge-bot-token")
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "person-token")
    result = subprocess.run(
        [sys.executable, str(BODY / "run"), str(room), model], capture_output=True, text=True, check=True,
    )
    launched = json.loads(result.stdout)
    assert Path(launched["cwd"]).samefile(room)
    assert launched["argv"] == [
        "-p", "Incoming letter", "--output-format", "json", "--trust-folder", "--no-auto-update",
        *(["--model", model] if model else []),
    ]
    assert "--allow-all-tools" not in launched["argv"]
    assert "--disable-builtin-mcps" not in launched["argv"]
    assert launched["gh"] is None and launched["github"] is None
    assert launched["copilot_token"] == "person-token"
    doc = json.loads((room / ".github/hooks/brnrd.json").read_text())
    assert doc["version"] == 1
    hooks = doc["hooks"]
    assert hooks.keys() == {"SessionStart", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"}
    for name, handlers in hooks.items():
        assert len(handlers) == 1
        handler = handlers[0]
        assert handler.keys() >= {"type", "command", "timeoutSec"}
        assert handler["type"] == "command"
        timeout = 370 if name == "Stop" else 60
        assert handler["timeoutSec"] == timeout
        assert shlex.split(handler["command"]) == [sys.executable, str(BODY / "hook"), name, str(timeout - 5)]
        if name in {"PreToolUse", "PostToolUse", "PostToolUseFailure"}:
            assert handler["matcher"] == ".*"
        else:
            assert "matcher" not in handler


def _usage(tmp_path, monkeypatch, *, copilot_home=None, token=None, config=None, program="#!/bin/sh\nexit 0\n"):
    stub = tmp_path / "copilot"
    stub.write_text(program)
    stub.chmod(0o755)
    monkeypatch.setenv("BRNRD_COPILOT_BIN", str(stub))
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("COPILOT_HOME", str(copilot_home or tmp_path / "copilot-home"))
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GH_TOKEN", "forge-bot-token")
    monkeypatch.setenv("GITHUB_TOKEN", "forge-bot-token")
    if token:
        monkeypatch.setenv("COPILOT_GITHUB_TOKEN", token)
    if config is not None:
        (tmp_path / "copilot-home").mkdir(exist_ok=True)
        (tmp_path / "copilot-home" / "config.json").write_text(config)
    result = subprocess.run(
        [sys.executable, str(BODY / "usage")], capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def test_usage_reports_silent_probe_when_signed_in_by_token(tmp_path, monkeypatch):
    usage = _usage(tmp_path, monkeypatch, token="person-token")
    assert usage["windows"] == [] and "state" not in usage
    assert "no usable reading" in usage["error"]


def test_usage_reports_not_signed_in(tmp_path, monkeypatch):
    usage = _usage(tmp_path, monkeypatch)
    assert usage["windows"] == []
    assert "state" not in usage and usage["error"] == "Copilot is not signed in: run copilot login"


def test_usage_can_probe_with_unparsable_config(tmp_path, monkeypatch):
    usage = _usage(tmp_path, monkeypatch, config="not json")
    assert usage["windows"] == [] and "no usable reading" in usage["error"]


def test_signed_in_three_states(tmp_path):
    from brr import copilot_body
    missing = tmp_path / "config.json"
    assert copilot_body.signed_in(missing, env={}) is False
    empty = tmp_path / "empty.json"
    empty.write_text('{"loggedInUsers": []}')
    assert copilot_body.signed_in(empty, env={}) is False
    good = tmp_path / "good.json"
    good.write_text('// a comment\n{"loggedInUsers": [{"host": "github.com", "login": "ada", "kind": "gh"}]}')
    assert copilot_body.signed_in(good, env={}) is True
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert copilot_body.signed_in(bad, env={}) is None
    assert copilot_body.signed_in(missing, env={"COPILOT_GITHUB_TOKEN": "tok"}) is True
    assert copilot_body.signed_in(missing, env={"GH_TOKEN": "bot", "GITHUB_TOKEN": "bot"}) is False
    copilot_home = tmp_path / "ch"
    copilot_home.mkdir()
    (copilot_home / "config.json").write_text(good.read_text())
    assert copilot_body.signed_in(env={"COPILOT_HOME": str(copilot_home)}) is True


@pytest.mark.parametrize("billing, has_quota, unlimited, reason, left_pct", [
    (True, True, False, None, 2),
    (True, True, False, None, 0),
    (True, True, True, "unlimited chat entitlement", 2),
    (False, True, False, "does not report this plan in AI credits", 2),
    (True, False, False, "does not report this plan in AI credits", 2),
])
def test_usage_reads_account_quota(tmp_path, monkeypatch, billing, has_quota, unlimited, reason, left_pct):
    from brr.loom.runtime import collectors, snapshot, tanks, usage
    from brr.loom.runtime.config import load_config
    from brr.loom.runtime.home import Home
    reset = "2099-01-01T00:00:00Z"
    result = {"quotaSnapshots": {
        "chat": {"tokenBasedBilling": billing, "hasQuota": has_quota, "entitlementRequests": 200,
                 "isUnlimitedEntitlement": unlimited,
                 "usedRequests": 0, "remainingPercentage": left_pct, "resetDate": reset},
        "completions": {"entitlementRequests": 9000},
        "premium_interactions": {"entitlementRequests": 0},
    }}
    stub = f"""#!{sys.executable}
import json, os, sys
assert sys.argv[1:] == ["--headless", "--no-auto-update", "--stdio"]
assert "GH_TOKEN" not in os.environ and "GITHUB_TOKEN" not in os.environ
header = sys.stdin.buffer.readline()
assert sys.stdin.buffer.readline() == b"\\r\\n"
request = json.loads(sys.stdin.buffer.read(int(header.split()[1])))
assert request == {{"jsonrpc": "2.0", "id": 1, "method": "account.getQuota", "params": {{}}}}
response = json.dumps({{"jsonrpc": "2.0", "id": 1, "result": {result!r}}}).encode()
sys.stdout.buffer.write(b"Content-Length: %d\\r\\n\\r\\n" % len(response) + response)
sys.stdout.buffer.flush()
sys.stdin.buffer.read()
"""
    _usage(tmp_path, monkeypatch, token="person-token", program=stub)
    home = Home(tmp_path)
    path = tmp_path / "loom" / "usage" / "copilot.json"
    usage._refresh(path, BODY / "usage")
    reading = json.loads(path.read_text())
    row, = snapshot._fuel(home, {}, 3)
    if reason:
        monkeypatch.setattr(usage, "shells", lambda home: ["copilot"])
        monkeypatch.setattr(Home, "routable", lambda self, thread: True)
        facts = []
        for attempt in range(collectors.READINGS):
            if attempt:
                path.with_suffix(".lock").write_text("")
                usage._refresh(path, BODY / "usage")
            collectors.observe_collectors(home, facts, armed=True)
        row, = snapshot._fuel(home, {}, 3)
        assert row["state"] == "unmetered" and row["gauges"] == []
        assert reason in row["reason"] and "error" not in row
        assert facts == []
        return

    assert row["state"] == ("ok" if left_pct else "dry")
    assert row["gauges"] == [{
        "window": "month", "left_pct": left_pct, "ai_credit_total": 200,
        "resets_at": snapshot._iso(reset),
    }]
    assert tanks.dry_windows(home, "copilot", reading, load_config(home.root)) == (
        [] if left_pct else reading["windows"]
    )

    for program in ("exit 0", "printf 'malformed reply'"):
        (tmp_path / "copilot").write_text(f"#!/bin/sh\n{program}\n")
        path.with_suffix(".lock").write_text("")
        usage._refresh(path, BODY / "usage")
        stale, = snapshot._fuel(home, {}, 3)
        assert stale["state"] == "stale"
        assert stale["gauges"] == []
        assert json.loads(path.read_text())["windows"] == reading["windows"]
        assert stale["read_at"] == row["read_at"]
        assert usage.shell_fuels(home)["copilot"].startswith("quota unavailable (stale, read ")


@pytest.mark.parametrize("override", [
    {"tokenBasedBilling": False}, {"hasQuota": False}, {"unlimited": True},
    {"isUnlimitedEntitlement": True}, {"isUnlimitedEntitlement": None},
    {"isUnlimitedEntitlement": "false"}, {"isUnlimitedEntitlement": 0},
    {"unlimited": "false"},
    {"entitlementRequests": 0}, {"entitlementRequests": True},
    {"remainingPercentage": 101}, {"remainingPercentage": "99.8"},
    {"resetDate": "2000-01-01T00:00:00Z"}, {"resetDate": "2099-01-01T00:00:00"},
])
def test_credit_window_rejects_ambiguous_or_invalid_quota(override):
    from brr.copilot_quota import credit_window

    chat = {"tokenBasedBilling": True, "hasQuota": True, "entitlementRequests": 200,
            "remainingPercentage": 99.8, "resetDate": "2099-01-01T00:00:00Z", **override}
    assert credit_window({"quotaSnapshots": {"chat": chat}}, 1797638400) is None


@pytest.mark.parametrize("program", ["sleep 30", "yes x"])
def test_account_quota_bounds_silent_and_noisy_cli(tmp_path, program):
    from brr.copilot_quota import account_quota

    exe = tmp_path / "copilot"
    exe.write_text(f"#!/bin/sh\n{program}\n")
    exe.chmod(0o755)
    assert account_quota(exe, timeout=0.2) is None


@pytest.fixture
def patch_room(tmp_path, monkeypatch):
    room = tmp_path / "home" / "rooms" / "s-abcd-aaaaaa"
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    (room / "brnrd").mkdir()
    runner = tmp_path / "jack"
    runner.write_text(f"""#!{sys.executable}
import sys
from pathlib import Path
from brr.loom.runtime.jack import execute

sys.stdout.write(execute(sys.argv[2], Path({str(room)!r}), sys.stdin.read()))
""")
    runner.chmod(0o755)
    monkeypatch.setenv("PYTHONPATH", str(BODY.parents[4]))
    monkeypatch.setenv("BRNRD_JACK", str(runner))
    monkeypatch.setenv("BRNRD_BODY_SHELL", "copilot")
    monkeypatch.setenv("TMPDIR", str(room / "tmp"))
    return room


@pytest.mark.parametrize("case, reason", [
    ("inside", None),
    ("mixed", "../../outside.txt"),
    ("malformed", "Could not parse apply_patch"),
    ("move", "../../moved.txt"),
    ("symlink", "linked/outside.txt"),
])
def test_custom_patch_through_hook_and_jack(patch_room, captured, case, reason):
    native = dict(captured["pre_apply_patch"], cwd=str(patch_room / "brnrd"))
    patch = native["tool_input"]
    if case == "mixed":
        patch = patch.replace("*** End Patch", "*** Delete File: ../../outside.txt\n*** End Patch")
    elif case == "malformed":
        patch = patch.removesuffix("*** End Patch")
    elif case == "move":
        patch = patch.replace("\n@@", "\n*** Move to: ../../moved.txt\n@@", 1)
    elif case == "symlink":
        (patch_room / "brnrd" / "linked").symlink_to(patch_room.parent, target_is_directory=True)
        patch = patch.replace("*** End Patch", "*** Add File: linked/outside.txt\n+hello\n*** End Patch")
    native["tool_input"] = patch

    result = hook("PreToolUse", json.dumps(native))
    if reason:
        assert result["permissionDecision"] == "deny"
        assert reason in result["permissionDecisionReason"]
        return
    assert result["permissionDecision"] == "allow", result
    for event in ("PostToolUse", "PostToolUseFailure"):
        native["hook_event_name"] = event
        hook(event, json.dumps(native))
    rows = [json.loads(line) for line in (patch_room / "port" / "tools.jsonl").read_text().splitlines()]
    assert [(row["end"], row["arg"]) for row in rows] == [
        (0, "reply.e2e.mjs"), (1, "reply.e2e.mjs"), (1, "reply.e2e.mjs"),
    ]


@pytest.mark.parametrize("args", ["text", None, [], 42])
def test_pre_denies_non_object_input_with_tool_name(jack, args):
    result = hook("PreToolUse", json.dumps({"tool_name": "edit", "tool_input": args}))
    assert result == {
        "permissionDecision": "deny",
        "permissionDecisionReason": "Edit: expected an object tool_input",
    }
    assert not jack.exists()
