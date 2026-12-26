"""Native shell calls must reach Bash-keyed loom guards in both tool phases."""

import json
import runpy
from pathlib import Path

import pytest

from brr import hooks
from brr.loom.runtime import adapters, cant, jack, manifest, mark


BODIES = Path(__file__).parents[2] / "src/brr/loom/runtime/bodies"
# The offered bodies whose manifest declares the shell-guard contract: a body
# that does not declare it is not covered here, and tests/loom/test_manifest.py
# refuses any offered body that leaves that field unsupported.
ORDER = [shell for shell in adapters.default_order()
         if manifest.parse(BODIES / shell)["contract"] == "shell-guard"]
# Kiro is opt-in and still held to the same guard contract.
ORDER.append("kiro")

# Sources describe the retained payload fields; commands are never executed.
SHELLS = {
    # Existing fixture: tests/loom/test_jack.py::test_a_refused_call_is_written_ended
    # (the r1 Bash call). Claude's native vocabulary needs no translation.
    "claude": {"tool_name": "Bash", "tool_use_id": "r1",
               "tool_input": {"command": "rm -rf x"}},
    # Captured Codex 0.172 hook: s-ae66-yc00mx/port/tools.jsonl:1.
    # That hook records Bash and cmd from tool_input.command (tooltrace.note).
    "codex": {"tool_name": "Bash", "tool_use_id": "exec-63a1b222-5bb6-473f-897f-64e75ce6a9fb",
              "tool_input": {"command": "pwd; rg --files memory/scars/git memory/scars/shell | head -40; cat INDEX.md | head -35; cat topics/wake.md | head -60"}},
    # Existing shell fixture: tests/loom/test_gate.py::test_a_grok_shell_call_is_gated.
    # Captured spelling also occurs at s-ae66-2mfc94/port/tools.jsonl:35.
    "grok": {"tool_name": "run_terminal_command", "tool_use_id": "c", "cwd": "/w",
             "tool_input": {"command": "work a events x", "description": "suite"}},
    # Captured name: s-ae66-d4stei/port/tools.jsonl:3. Captured command input:
    # same room's port/body.log, effect-1115710b-b1f7-5b6b-b332-8be00f309f52,
    # detail.input.command (local path replaced with /room/brnrd).
    # Envelope: Vibe's core/hooks/models.py,
    # PreToolInvocation/PostToolInvocation (installed mistral-vibe 2.25.8).
    "vibe": {"tool_name": "file_system.bash",
             "tool_input": {"command": "cd /room/brnrd && git diff --stat"}},
    # Native payload also exercised through the wrapper in test_kiro_body.py.
    "kiro": {"tool_name": "execute_bash", "tool_input": {"command": "git status"}},
}


def shell_payload(body, event):
    if body == "opencode":
        # The bridge (bodies/opencode/bridge.js, TOOL_MAP) renames the captured native
        # shell call before the jack sees it; the bridge itself runs under node in
        # tests/loom/test_opencode_body.py::test_shell_guard_contract_from_3220.
        fixture = Path(__file__).with_name("fixtures") / "opencode_hooks_captured.json"
        native = json.loads(fixture.read_text())["tools"]["shell"][event]
        assert native["tool"] == "shell"
        assert 'shell: "Bash"' in (BODIES / "opencode" / "bridge.js").read_text()
        return {"tool_name": "Bash", "tool_use_id": native["id"], "tool_input": native["input"]}
    if body == "copilot":
        # The copilot body translates its native envelope before entering the shared jack.
        fixture = Path(__file__).with_name("fixtures") / "copilot_hooks_captured.json"
        native = json.loads(fixture.read_text())[f"{event}_bash"]
        translate = runpy.run_path(str(BODIES / "copilot" / "hook"))["jack_payload"]
        payload = translate(native["hook_event_name"], native)
        assert payload["tool_input"]["command"] == native["tool_input"]["command"]
        return payload
    if body == "kiro":
        # Exercise the native envelope through the same bridge as the CLI hook.
        translate = runpy.run_path(str(BODIES / "kiro" / "run"))["tool_hook"]
        forwarded = []
        translate.__globals__["jack"] = lambda phase, payload: forwarded.append(payload) or {}
        assert translate(event, SHELLS[body]) == 0
        return forwarded[0]
    if body != "agy":
        return SHELLS[body]
    # The agy body translates its native envelope before entering the shared jack.
    fixture = Path(__file__).with_name("fixtures") / "agy_hooks_captured.json"
    native = json.loads(fixture.read_text())[f"shell_{event}"]
    translate = runpy.run_path(str(BODIES / "agy" / "hook"))["jack_payload"]
    payload = translate(native["hookEventName"], native)
    assert payload["tool_input"]["command"] == native["toolCall"]["args"]["CommandLine"]
    return payload


@pytest.mark.parametrize("body", ORDER)
@pytest.mark.parametrize("event", ["pre", "post"])
def test_native_shell_reaches_bash_guard(tmp_path, monkeypatch, body, event):
    """Use the loom dispatch, observing the real Bash-keyed guard's input."""
    payload = shell_payload(body, event)  # Every offered body needs a sourced fixture.
    room = tmp_path / "rooms/s-ab12-aaaaaa"
    (room / "port/in").mkdir(parents=True)
    (room / "port/out").mkdir()
    monkeypatch.setenv("BRNRD_BODY_SHELL", body)
    seen = []
    if event == "pre":
        original = cant.hold

        def observe(room, payload, state):
            if payload.get("tool_name") == "Bash":
                seen.append(payload["tool_input"]["command"])
            return original(room, payload, state)

        monkeypatch.setattr(cant, "hold", observe)
    else:
        original = mark.wall_hit

        def observe(payload):
            if payload.get("tool_name") == "Bash":
                seen.append(payload["tool_input"]["command"])
            return original(payload)

        monkeypatch.setattr(mark, "wall_hit", observe)
    jack.execute(event, room, json.dumps(payload))
    assert seen == [payload["tool_input"]["command"]]


@pytest.mark.parametrize("body", ORDER)
@pytest.mark.parametrize("phase", [hooks.PHASE_PRE_TOOL, hooks.PHASE_POST_TOOL])
def test_generic_hook_dispatch_uses_same_shell_vocabulary(tmp_path, monkeypatch, body, phase):
    seen = []

    def observe(ctx, payload, *args):
        seen.append(payload)
        return None

    monkeypatch.setattr(hooks, "_await_lease_input", observe)
    monkeypatch.setattr(hooks, "record_boundary", lambda *a: None)
    monkeypatch.setattr(hooks, "compute_neutral", lambda phase, ctx, payload: observe(ctx, payload) or {})
    event = "pre" if phase == hooks.PHASE_PRE_TOOL else "post"
    payload = shell_payload(body, event)
    hooks.run_hook(phase, json.dumps(payload), {"BRR_RUNNER": body})
    assert len(seen) == 1
    assert seen[0]["tool_name"] == "Bash"
    assert seen[0]["tool_input"] == payload["tool_input"]


@pytest.mark.parametrize("name", ["file_system.bash", "bash"])
def test_vibe_shell_translation_keeps_its_native_timeout(tmp_path, name):
    payload = {"tool_name": name, "tool_input": {"command": "brnrd await", "timeout": 17}}
    translated = hooks.as_claude_tool("vibe", payload)
    assert translated["tool_name"] == "Bash"
    assert translated["vibe_tool_name"] == name
    assert hooks.as_claude_tool("vibe", translated) == translated
    ctx = hooks.HookContext({"BRR_RUNNER": "vibe", "BRR_OUTBOX_DIR": str(tmp_path)})
    assert hooks._await_lease_input(ctx, translated, {}) is None
    assert translated["tool_input"] == payload["tool_input"]
