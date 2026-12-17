"""Replay captured OpenCode v2.5.1 hook payloads through the bodies/opencode bridge.

The bridge is JavaScript running inside the OpenCode server; node imports it
here and plays a captured-OpenCode server context against a fake jack. Each
payload in the fixture came from a live OpenCode run (tools read/write/edit/
grep/glob/shell captured 2026-12-16; patch is synthetic, see the fixture note).
The shell-guard contract from #3220 lives here too because #3220 is not on
main yet: the bridge's translated payloads are fed to the loom jack and must
reach the Bash-keyed guards.
"""

import json
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from brr import opencode_body
from brr.loom.runtime import adapters, cant, jack, mark


BODY = Path(adapters.__file__).parent / "bodies" / "opencode"
BRIDGE = BODY / "bridge.js"
FIXTURES = Path(__file__).parent / "fixtures" / "opencode_hooks_captured.json"
_CAPTURED = json.loads(FIXTURES.read_text())
NODE = shutil.which("node")

HARNESS = r"""
import { readFileSync, writeFileSync } from "node:fs"
import { pathToFileURL } from "node:url"

const [bridgePath, scenarioPath, outPath] = process.argv.slice(2)
const plugin = (await import(pathToFileURL(bridgePath).href)).default
const scenario = JSON.parse(readFileSync(scenarioPath, "utf8"))
const prompts = []
const hooks = { session: {}, tool: {}, permission: {} }
const ctx = {
  app: { version: "2.5.1" },
  location: { directory: scenario.cwd || "" },
  session: {
    hook: async (name, cb) => { hooks.session[name] = cb },
    prompt: async (input) => { prompts.push(input); return { ...input, delivery: "steer" } },
  },
  tool: { hook: async (name, cb) => { hooks.tool[name] = cb } },
  permission: { hook: async (name, cb) => { hooks.permission[name] = cb } },
}
await plugin.setup(ctx)
const results = []
for (const step of scenario.steps) {
  const ev = JSON.parse(JSON.stringify(step.event ?? {}))
  const record = { action: step.action }
  try {
    if (step.action === "context") {
      ev.system = ev.system ?? []
      await hooks.session["context"](ev)
      record.system = ev.system
    } else if (step.action === "before") {
      await hooks.tool["execute.before"](ev)
      record.ok = true
      record.input = ev.input
    } else if (step.action === "after") {
      await hooks.tool["execute.after"](ev)
      record.result = ev.result
      record.error = ev.error ? ev.error.message : undefined
    } else if (step.action === "idle") {
      await hooks.session["experimental.idle"](ev)
    } else if (step.action === "prompt") {
      await hooks.session["prompt"](ev)
    }
  } catch (err) {
    record.ok = false
    record.error = err && err.message ? err.message : String(err)
    if (ev.input !== undefined) record.input = ev.input
  }
  results.push(record)
}
writeFileSync(outPath, JSON.stringify({ results, prompts }))
"""

FAKE_JACK = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
args = sys.argv[1:]
payload = json.load(sys.stdin)
with Path(os.environ["JACK_CALLS"]).open("a") as f:
    f.write(json.dumps([args, payload]) + "\\n")
if os.environ.get("JACK_SLEEP"):
    time.sleep(float(os.environ["JACK_SLEEP"]))
if os.environ.get("JACK_EXIT"):
    sys.exit(int(os.environ["JACK_EXIT"]))
replies_path = Path(os.environ["JACK_REPLIES"])
replies = json.loads(replies_path.read_text())
event = args[1] if len(args) > 1 else ""
queue = replies.get(event) or []
if queue:
    reply = queue.pop(0)
    replies[event] = queue
    replies_path.write_text(json.dumps(replies))
    sys.stdout.write(reply if isinstance(reply, str) else json.dumps(reply))
elif os.environ.get("JACK_DEFAULT"):
    sys.stdout.write(os.environ["JACK_DEFAULT"])
"""


@pytest.fixture
def captured():
    return json.loads(FIXTURES.read_text())


def run_bridge(tmp_path, steps, replies=None, *, core="Resident identity", cwd="/workspace/room/self",
               extra_env=None):
    """Run the real bridge under node with a recording fake jack; return (results, prompts, calls)."""
    if NODE is None:
        pytest.skip("node is not installed")
    (tmp_path / "harness.mjs").write_text(HARNESS)
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"cwd": cwd, "steps": steps}))
    out = tmp_path / "out.json"
    calls = tmp_path / "jack-calls.jsonl"
    call_file = tmp_path / "jack"
    call_file.write_text(FAKE_JACK)
    call_file.chmod(0o755)
    replies_file = tmp_path / "replies.json"
    replies_file.write_text(json.dumps(replies or {}))
    core_file = tmp_path / "core.md"
    core_file.write_text(core)
    env = dict(os.environ)
    env.update({
        "BRNRD_JACK": str(call_file),
        "JACK_CALLS": str(calls),
        "JACK_REPLIES": str(replies_file),
        "BRNRD_CORE": str(core_file),
        "BRNRD_STOP_TIMEOUT": "30",
    })
    env.update(extra_env or {})
    result = subprocess.run(
        [NODE, str(tmp_path / "harness.mjs"), str(BRIDGE), str(scenario), str(out)],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(out.read_text())
    recorded = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
    return payload["results"], payload["prompts"], recorded


def test_bridge_registers_experimental_idle(captured):
    """The stop hold rests on experimental.idle; removing it must fail here loudly."""
    source = BRIDGE.read_text()
    assert 'ctx.session.hook("experimental.idle"' in source
    assert captured["opencode_version"] == "2.5.1"


@pytest.mark.parametrize("boundary", ["now: 2026-12-16 17:00Z\n## Letters\nNew letter\n", ""])
def test_start_injects_core_and_boundary_once(tmp_path, boundary):
    sid = "ses_start_1"
    replies = {"start": [boundary, boundary]}
    steps = [
        {"action": "context", "event": {"sessionID": sid}},
        {"action": "context", "event": {"sessionID": sid}},
        {"action": "context", "event": {"sessionID": "ses_other"}},
    ]
    results, prompts, calls = run_bridge(tmp_path, steps, replies)
    expected = "Resident identity" + ("\n\n" + boundary if boundary else "")
    system = results[0]["system"]
    assert system == [{"type": "text", "text": expected}]
    assert results[1]["system"] == []  # once per session, not on every step
    assert results[2]["system"] == [{"type": "text", "text": expected}]  # another session starts fresh
    assert [c[0] for c in calls] == [["--event", "start"]] * 2
    assert calls[0][1] == {
        "hook_event_name": "SessionStart", "session_id": sid,
        "transcript_path": "", "cwd": "/workspace/room/self",
    }


def test_live_wake_capture_shows_core_and_agents_once(captured):
    """The captured system array from the live wake: core once, boundary once, AGENTS.md once."""
    wake = captured["wake_capture"]
    parts = wake["system_parts"]
    assert sum(p["core_matches"] for p in parts) == 1
    assert sum(p["boundary_matches"] for p in parts) == 1
    injected = [p for p in parts if p["core_matches"]]
    assert len(injected) == 1 and injected[0]["index"] == len(parts) - 1
    sources = [s for p in parts for s in (p.get("instruction_sources") or [])]
    assert sources.count("core/instructions") == 1
    assert "core/codemode" not in sources  # permissions deny execute removes Code Mode's prompt part
    assert wake["claude_md_marker"] not in " ".join(p.get("head", "") for p in parts)


def test_start_missing_jack_still_injects_core(tmp_path):
    env = {"BRNRD_JACK": str(tmp_path / "missing-jack")}
    results, _, _ = run_bridge(tmp_path, [{"action": "context", "event": {"sessionID": "ses_x"}}],
                               extra_env=env)
    assert results[0]["system"] == [{"type": "text", "text": "Resident identity"}]


@pytest.mark.parametrize(("reply", "expected"), [
    ({"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "Guard refused"}},
     "Guard refused"),
    ({"hookSpecificOutput": {"permissionDecision": "deny"}}, "Denied by brnrd"),
])
def test_pre_shell_deny_passes_reason_to_jack(tmp_path, captured, reply, expected):
    pre = captured["tools"]["shell"]["pre"]
    results, _, calls = run_bridge(tmp_path, [{"action": "before", "event": pre}], {"pre": [reply]})
    assert results[0]["ok"] is False
    assert results[0]["error"] == expected
    argv, payload = calls[0]
    assert argv == ["--event", "pre"]
    assert payload["hook_event_name"] == "PreToolUse"
    assert payload["tool_name"] == "Bash"
    assert payload["tool_use_id"] == pre["id"]
    assert payload["tool_input"] == {"command": "echo TOOL_OUT_OK"}


def test_pre_rewrites_updated_input(tmp_path, captured):
    pre = captured["tools"]["shell"]["pre"]
    reply = {"hookSpecificOutput": {"permissionDecision": "allow",
                                     "updatedInput": {"command": "gated npm test", "timeout": 5000}}}
    results, _, _ = run_bridge(tmp_path, [{"action": "before", "event": pre}], {"pre": [reply]})
    assert results[0]["ok"] is True
    assert results[0]["input"] == {"command": "gated npm test", "timeout": 5000}


@pytest.mark.parametrize(("tool", "name", "claude_input"), [
    ("read", "Read", {"file_path": "note.txt"}),
    ("write", "Write", {"file_path": "note.txt", "content": "alpha"}),
    ("edit", "Edit", {"file_path": "note.txt", "old_string": "alpha", "new_string": "beta"}),
    ("grep", "Grep", {"pattern": "beta", "path": "note.txt"}),
    ("glob", "Glob", {"pattern": "*.txt"}),
    ("patch", "apply_patch", {"patchText": _CAPTURED["tools"]["patch"]["pre"]["input"]["patchText"]}),
])
def test_pre_maps_captured_tools_and_mutations(tmp_path, captured, tool, name, claude_input):
    pre = captured["tools"][tool]["pre"]
    results, _, calls = run_bridge(tmp_path, [{"action": "before", "event": pre}], {"pre": [{}]})
    assert results[0]["ok"] is True
    argv, payload = calls[0]
    assert argv == ["--event", "pre"]
    assert payload["tool_name"] == name
    assert payload["tool_input"] == claude_input


def test_unmapped_tool_is_denied_without_calling_jack(tmp_path, captured):
    # webfetch is offered by v2.5.1 (captured tool_list) and deliberately unmapped.
    assert "webfetch" in captured["tool_list"]
    assert "patch" not in captured["tool_list"]
    event = {"tool": "webfetch", "input": {"url": "https://example.com"},
             "id": "call_x", "sessionID": "ses_y", "agent": "build", "messageID": "msg_z", "codemode": False}
    results, _, calls = run_bridge(tmp_path, [{"action": "before", "event": event}])
    assert results[0]["ok"] is False
    assert "no guard mapping" in results[0]["error"]
    assert calls == []


@pytest.mark.parametrize("failure", ["missing", "garbage", "exit", "timeout"])
def test_pre_fails_closed(tmp_path, captured, failure):
    pre = captured["tools"]["shell"]["pre"]
    if failure == "missing":
        env = {"BRNRD_JACK": str(tmp_path / "no-jack")}
        results, _, _ = run_bridge(tmp_path, [{"action": "before", "event": pre}], extra_env=env)
    elif failure == "garbage":
        results, _, _ = run_bridge(tmp_path, [{"action": "before", "event": pre}], {"pre": ["garbage"]})
    elif failure == "exit":
        results, _, _ = run_bridge(tmp_path, [{"action": "before", "event": pre}], extra_env={"JACK_EXIT": "2"})
    else:
        env = {"JACK_SLEEP": "1", "BRNRD_PRE_TIMEOUT": "0.2"}
        results, _, _ = run_bridge(tmp_path, [{"action": "before", "event": pre}], extra_env=env)
    assert results[0]["ok"] is False
    assert results[0]["error"] == "brnrd could not check this tool call"


@pytest.mark.parametrize("with_pre_note", [False, True])
def test_post_appends_note_and_passes_bash_response(tmp_path, captured, with_pre_note):
    pre = captured["tools"]["shell"]["pre"]
    post = captured["tools"]["shell"]["post"]
    pre_reply = {"hookSpecificOutput": {"additionalContext": "Pre note"}} if with_pre_note else {}
    post_reply = {"hookSpecificOutput": {"additionalContext": "Loom note"}}
    steps = [{"action": "before", "event": pre}, {"action": "after", "event": post}]
    results, _, calls = run_bridge(tmp_path, steps, {"pre": [pre_reply], "post": [post_reply]})
    assert results[1]["result"]["content"][-1] == {
        "type": "text", "text": "Pre note\n\nLoom note" if with_pre_note else "Loom note",
    }
    assert post["result"]["content"] == [{"type": "text", "text": "TOOL_OUT_OK\n"}]  # fixture untouched
    argv, payload = calls[1]
    assert argv == ["--event", "post"]
    assert payload["hook_event_name"] == "PostToolUse"
    assert payload["tool_name"] == "Bash"
    assert payload["tool_use_id"] == pre["id"]
    assert payload["tool_input"] == {"command": "echo TOOL_OUT_OK"}
    assert payload["tool_response"] == {"stdout": "TOOL_OUT_OK\n", "stderr": "", "exit_code": 0}


def test_post_failure_branch(tmp_path, captured):
    pre = captured["tools"]["shell"]["pre"]
    error = captured["tools"]["shell"]["error_post"]
    steps = [{"action": "before", "event": pre},
             {"action": "after", "event": dict(error, id=pre["id"])}]
    replies = {"pre": [{"hookSpecificOutput": {"additionalContext": "Pre note"}}],
               "post": [{"hookSpecificOutput": {"additionalContext": "Loom note"}}]}
    results, _, calls = run_bridge(tmp_path, steps, replies)
    assert results[1]["error"] == "Pre note\n\nLoom note" or "Loom note" in (results[1]["error"] or "")
    argv, payload = calls[1]
    assert argv == ["--event", "post"]
    assert payload["hook_event_name"] == "PostToolUseFailure"
    assert payload["tool_name"] == "Bash"
    assert payload["tool_use_id"] == pre["id"]
    assert payload["error"] == "brnrd could not check this tool call" or "DENIED-BY-PROBE" in payload["error"]


def test_stop_hold_prompts_same_session_and_tracks_continuation(tmp_path, captured):
    idle = captured["idle"]
    pre = dict(captured["tools"]["shell"]["pre"], sessionID=idle["sessionID"])
    replies = {"stop": [{"decision": "block", "reason": "New letter"}, "", ""]}
    steps = [
        {"action": "idle", "event": idle},
        {"action": "idle", "event": idle},
        {"action": "before", "event": pre},
        {"action": "idle", "event": idle},
    ]
    results, prompts, calls = run_bridge(tmp_path, steps, replies)
    assert prompts == [{"sessionID": idle["sessionID"], "text": "New letter"}]
    stops = [c for c in calls if c[0] == ["--event", "stop"]]
    assert [c[1]["stop_hook_active"] for c in stops] == [False, True, False]
    assert all(c[1]["hook_event_name"] == "Stop" for c in stops)
    assert all(c[1]["session_id"] == idle["sessionID"] for c in stops)


def test_stop_idle_without_block_does_not_prompt(tmp_path, captured):
    results, prompts, calls = run_bridge(tmp_path, [{"action": "idle", "event": captured["idle"]}],
                                         {"stop": [""]})
    assert prompts == []
    assert [c[0] for c in calls] == [["--event", "stop"]]


def test_run_writes_config_installs_bridge_and_launches_headless(tmp_path, monkeypatch):
    home = tmp_path / "home"
    room = home / "rooms/s-test-aaaaaa"
    (room / "self").mkdir(parents=True)
    core = tmp_path / "core.md"
    core.write_text("Resident identity")
    occasion = tmp_path / "occasion.md"
    occasion.write_text("Incoming letter")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    stub = fake_bin / "opencode"
    stub.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                    "if sys.argv[1:] == ['--version']:\n    print(os.environ.get('STUB_VERSION', '2.5.1'))\n    raise SystemExit(0)\n"
                    "print(json.dumps([os.getcwd(), sys.argv[1:], {k: os.environ.get(k) for k in "
                    "('XDG_DATA_HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_STATE_HOME','OPENCODE_DISABLE_AUTOUPDATE')}]))\n")
    stub.chmod(0o755)
    monkeypatch.setenv("BRNRD_OPENCODE_BIN", str(stub))
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("BRNRD_OCCASION", str(occasion))
    monkeypatch.setenv("BRNRD_WAKE", str(occasion))
    for model in ("", "deepseek-v4.1-pro", "other/model"):
        result = subprocess.run([sys.executable, str(BODY / "run"), str(room), model],
                                capture_output=True, text=True, check=True)
        launched = json.loads(result.stdout)
        cwd, argv, env = launched
        assert Path(cwd).samefile(room / "self")
        expected_model = "opencode-go/" + model if model and "/" not in model else (model or None)
        expected = ["run", "--standalone", "--auto", "--format", "json"]
        if expected_model:
            expected += ["--model", expected_model]
        expected.append("Incoming letter")
        assert argv == expected
        root = room / "port/opencode"
        assert env["XDG_DATA_HOME"] == str(root / "data")
        assert env["XDG_CONFIG_HOME"] == str(root / "config")
        assert env["XDG_CACHE_HOME"] == str(root / "cache")
        assert env["XDG_STATE_HOME"] == str(root / "state")
        assert env["OPENCODE_DISABLE_AUTOUPDATE"] == "1"
        config = json.loads((root / "config/opencode/opencode.json").read_text())
        # No providers.toml names an OpenCode Go key here: the home is keyless and starts free.
        assert config["model"] == (expected_model or opencode_body.FREE_MODEL)
        assert "providers" not in config
        assert config["permissions"] == [{"action": "execute", "resource": "*", "effect": "deny"}]
        assert (root / "config/opencode/plugins/brnrd.js").read_text() == BRIDGE.read_text()


@pytest.mark.parametrize("go_key, core, expected, keyed", [
    (None, "", opencode_body.FREE_MODEL, False),
    (None, "opencode/deepseek-v4.1-flash-free", "opencode/deepseek-v4.1-flash-free", False),
    (None, "opencode/big-pickle", "opencode/big-pickle", False),
    ('opencode-go.key = "file: ~/.config/brnrd/opencode-go-key"\n', "", opencode_body.DEFAULT_MODEL, True),
    ('opencode-go.key = "env: GO_KEY"\n', "opencode-go/deepseek-v4.1-flash",
     "opencode-go/deepseek-v4.1-flash", True),
])
def test_write_config_writes_providers_only_when_a_go_key_is_named(tmp_path, go_key, core, expected, keyed):
    from brr.loom.runtime.home import Home
    home = Home(tmp_path / "home")
    (home.root / "loom").mkdir(parents=True)
    if go_key:
        (home.root / "loom/providers.toml").write_text(go_key)
    room = home.root / "rooms/s-test-aaaaaa"
    (room / "self").mkdir(parents=True)
    opencode_body.write_config(room, home, core)
    config = json.loads((room / "port/opencode/config/opencode/opencode.json").read_text())
    assert config["model"] == expected
    assert config["permissions"] == [{"action": "execute", "resource": "*", "effect": "deny"}]
    if keyed:
        assert config["providers"]["opencode-go"]["settings"]["apiKey"]
    else:
        assert "providers" not in config


def test_find_binary_prefers_env_then_install_path_then_path(tmp_path, monkeypatch):
    monkeypatch.delenv("BRNRD_OPENCODE_BIN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert opencode_body.find_binary() is None
    exe = tmp_path / "home/.opencode/bin/opencode"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    assert opencode_body.find_binary() == str(exe)
    monkeypatch.setenv("BRNRD_OPENCODE_BIN", "/custom/opencode")
    assert opencode_body.find_binary() == "/custom/opencode"


def test_run_refuses_versions_outside_2_5(tmp_path, monkeypatch):
    import pytest as _pytest
    home = tmp_path / "home"
    room = home / "rooms/s-test-aaaaaa"
    (room / "self").mkdir(parents=True)
    core = tmp_path / "core.md"
    core.write_text("Resident identity")
    occasion = tmp_path / "occasion.md"
    occasion.write_text("Incoming letter")
    stub = tmp_path / "opencode"
    stub.write_text(f"#!{sys.executable}\nimport os, sys\nif sys.argv[1:] == ['--version']:\n"
                    "    print(os.environ.get('STUB_VERSION', '2.5.1'))\n    raise SystemExit(0)\n"
                    "print('launched')\n")
    stub.chmod(0o755)
    monkeypatch.setenv("BRNRD_OPENCODE_BIN", str(stub))
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("BRNRD_CORE", str(core))
    monkeypatch.setenv("BRNRD_OCCASION", str(occasion))
    monkeypatch.setenv("BRNRD_WAKE", str(occasion))
    for version in ("2.6.0", "1.9.4", "unknown-version", ""):
        monkeypatch.setenv("STUB_VERSION", version)
        result = subprocess.run([sys.executable, str(BODY / "run"), str(room), ""],
                                capture_output=True, text=True)
        assert result.returncode != 0
        assert "OpenCode 2.5.x" in result.stderr and "2.5.1" in result.stderr
        assert "launched" not in result.stdout
    for version in ("2.5.1", "2.5.9"):
        monkeypatch.setenv("STUB_VERSION", version)
        result = subprocess.run([sys.executable, str(BODY / "run"), str(room), ""],
                                capture_output=True, text=True, check=True)
        assert result.stdout.strip() == "launched"


def test_context_tokens_reads_last_assistant_message(tmp_path):
    room = tmp_path / "room"
    db = opencode_body.database(room)
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("create table session_message (id text primary key, session_id text, type text, seq integer, "
                 "time_created integer, time_updated integer, data text)")
    rows = [
        ("m1", "s", "user", 1, 100, 100, json.dumps({"text": "hi"})),
        ("m2", "s", "assistant", 2, 200, 200, json.dumps({"tokens": {"input": 4793, "output": 3, "reasoning": 22, "cache": {"read": 3584, "write": 0}}})),
        ("m3", "s", "assistant", 3, 300, 300, json.dumps({"tokens": {"input": 106, "output": 6, "reasoning": 49, "cache": {"read": 8320, "write": 0}}})),
        ("m4", "s", "idle", 4, 400, 400, json.dumps({"outcome": "succeeded"})),
    ]
    conn.executemany("insert into session_message values (?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    assert opencode_body.context_tokens(room) == 106 + 8320
    assert opencode_body.context_tokens(tmp_path / "empty") == 0


def test_key_expression_uses_provider_config(tmp_path):
    from brr.loom.runtime.home import Home
    (tmp_path / "loom").mkdir()
    home = Home(tmp_path, "aaaa")
    assert opencode_body.key_expression(home) == "{file:~/.config/brnrd/opencode-go-key}"
    (tmp_path / "loom/providers.toml").write_text('opencode-go.key = "file: ~/.secrets/go-key"\n')
    assert opencode_body.key_expression(home) == "{file:~/.secrets/go-key}"
    (tmp_path / "loom/providers.toml").write_text('opencode-go.key = "env: MY_GO_KEY"\n')
    assert opencode_body.key_expression(home) == "{env:MY_GO_KEY}"


def test_room_tokens_reads_session_v2_totals(tmp_path):
    room = tmp_path / "room"
    db = opencode_body.database(room)
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("create table session_v2 (id text primary key, cost real, tokens_input integer, "
                 "tokens_output integer, tokens_reasoning integer, tokens_cache_read integer, "
                 "tokens_cache_write integer)")
    conn.executemany("insert into session_v2 values (?,?,?,?,?,?,?)", [
        ("ses_a", 0.0, 15354, 173, 217, 13312, 0),
        ("ses_b", 0.0, 5339, 17, 71, 11904, 0),
    ])
    conn.commit()
    conn.close()
    assert opencode_body.room_tokens(room) == {
        "input": 20693, "output": 190, "reasoning": 288,
        "cache_read": 25216, "cache_write": 0, "cost": 0.0,
    }
    assert opencode_body.room_tokens(tmp_path / "empty") == {
        "input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0,
    }


def test_jack_turn_reads_opencode_context_from_db(tmp_path, monkeypatch):
    home = tmp_path / "home"
    room = home / "rooms/s-ctx-aaaaaa"
    (room / "port").mkdir(parents=True)
    (room / "self/core/loom").mkdir(parents=True)
    (room / "self/core/loom/wake").write_text("wake")
    (room / "self/threads/ctx").mkdir(parents=True)
    db = opencode_body.database(room)
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("create table session_message (id text primary key, session_id text, type text, seq integer, "
                 "time_created integer, time_updated integer, data text)")
    conn.execute("insert into session_message values (?,?,?,?,?,?,?)",
                 ("m1", "s", "assistant", 1, 200, 200,
                  json.dumps({"tokens": {"input": 4793, "cache": {"read": 3584, "write": 0}}})))
    conn.commit()
    conn.close()
    monkeypatch.setenv("BRNRD_BODY_SHELL", "opencode")
    monkeypatch.setenv("BRNRD_THREAD", "ctx")
    jack._set_state(room, turn_open=True, turn_at=0)
    jack._turn(room, json.dumps({"transcript_path": ""}))
    state = json.loads((room / "port/jack-state.json").read_text())
    assert state["context"] == 4793 + 3584


def test_usage_script_reads_unmetered_until_a_go_key_is_named(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime import providers
    home = tmp_path / "home"
    (home / "loom").mkdir(parents=True)
    monkeypatch.setenv("BRNRD_GAUGE_HOME", str(home))
    calls = []
    monkeypatch.setattr(providers, "usage", lambda name: calls.append(name))
    runpy.run_path(str(BODY / "usage"), run_name="__main__")
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "unmetered" and payload["windows"] == [] and calls == []
    (home / "loom/providers.toml").write_text('opencode-go.key = "file: ~/.config/brnrd/opencode-go-key"\n')
    runpy.run_path(str(BODY / "usage"), run_name="__main__")
    assert calls == ["opencode-go"]


def test_shell_guard_contract_from_3220(tmp_path, captured, monkeypatch):
    """#3220's contract for this body: a native shell call reaches the Bash-keyed loom guards."""
    room = tmp_path / "rooms/s-ab12-aaaaaa"
    (room / "port/in").mkdir(parents=True)
    (room / "port/out").mkdir()
    monkeypatch.setenv("BRNRD_BODY_SHELL", "opencode")
    pre = captured["tools"]["shell"]["pre"]
    post = captured["tools"]["shell"]["post"]
    replies = {"pre": [{}], "post": [{"hookSpecificOutput": {"additionalContext": "note"}}]}
    _, _, calls = run_bridge(tmp_path, [{"action": "before", "event": pre},
                                        {"action": "after", "event": post}], replies)
    translated = {c[0][1]: c[1] for c in calls}
    command = pre["input"]["command"]
    assert translated["pre"]["tool_name"] == "Bash"
    assert translated["pre"]["tool_input"]["command"] == command
    assert translated["post"]["tool_name"] == "Bash"
    assert translated["post"]["tool_input"]["command"] == command

    seen = []
    if True:
        original = cant.hold

        def observe(room_, payload, state):
            if payload.get("tool_name") == "Bash":
                seen.append(("pre", payload["tool_input"]["command"]))
            return original(room_, payload, state)

        monkeypatch.setattr(cant, "hold", observe)
        original_hit = mark.wall_hit

        def observe_hit(payload):
            if payload.get("tool_name") == "Bash":
                seen.append(("post", payload["tool_input"]["command"]))
            return original_hit(payload)

        monkeypatch.setattr(mark, "wall_hit", observe_hit)
    jack.execute("pre", room, json.dumps(translated["pre"]))
    jack.execute("post", room, json.dumps(translated["post"]))
    assert [where for where, _ in seen] == ["pre", "post"]
    assert [cmd for _, cmd in seen] == [command, command]
