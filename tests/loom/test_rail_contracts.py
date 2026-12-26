"""Contract tests for the bodies moved onto the run rail without a live boot.

Copilot, DeepSeek, OpenRouter and OpenCode v2 had no lease in the seven days
before 2026-12-21, so each is moved on two contracts its hooks must keep,
asked through the path the engine really uses:

- its stop hook holds while a run is in flight and returns the run's end:
  DeepSeek and OpenRouter run Claude Code through ``providers.launch`` (the
  claude hook path), Copilot through its translator hook (``bodies/copilot/hook``),
  OpenCode v2 through the bridge plugin's ``experimental.idle`` -> jack stop
  call and the prompt that follows a block;
- its wake reads the run rail: ``briefing.section`` and ``run_wake`` with a
  lease shell of that body carry the rail text, not the old wait verbs.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from io import StringIO
from pathlib import Path

import pytest

from brr.loom.runtime import adapters, jack
from brr.loom.runtime.briefing import section
from brr.loom.runtime.selfrepo import run_wake

from test_runs import _holding, _kill, _parse, _seat
from test_wishes import command, ledger  # noqa: F401 (fixture)

BODIES = Path(adapters.__file__).parent / "bodies"
COPILOT = BODIES / "copilot"
FIXTURES = Path(__file__).parent / "fixtures"
NODE = shutil.which("node")

CONTRACT_BODIES = ("copilot", "deepseek", "openrouter", "opencode")


def _real_jack(tmp_path, seat):
    """An executable that runs the loom's real jack against ``seat`` on stdin."""
    exe = tmp_path / "real-jack"
    exe.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        "from brr.loom.runtime import jack\n"
        "args = sys.argv[1:]\n"
        "event = args[args.index('--event') + 1]\n"
        f"code, out = jack.run(event, Path({str(seat)!r}), sys.stdin.read())\n"
        "sys.stdout.write(out)\n"
        "raise SystemExit(code)\n"
    )
    exe.chmod(0o755)
    return exe


def _start_long_run(home, seat, tmp_path):
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('working', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print('done line', flush=True)\n"
              "sys.exit(3)\n")
    out = command(home, seat, "run", "--name", "held", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    return info["run"].strip(), int(info["pid"]), release


def _held_while_in_flight(start, release, seat, wait=60):
    """Run the body's stop hook in a thread: still held while the run goes, back when it ends."""
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("out", start()))
    thread.start()
    assert _holding(seat, thread), "the stop hook returned while the run was still in flight"
    release.touch()
    thread.join(wait)
    assert not thread.is_alive(), "the stop hook did not return when the run ended"
    return box["out"]


@pytest.mark.parametrize("shell", ["deepseek", "openrouter"])
def test_deepseek_and_openrouter_stop_hooks_hold_a_run_in_flight_and_report_its_end(
        shell, ledger, tmp_path, monkeypatch):
    """DeepSeek and OpenRouter run Claude Code, so their hooks are Claude's Stop JSON."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", shell)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    rid, pid, release = _start_long_run(home, seat, tmp_path)
    try:
        out = _held_while_in_flight(
            lambda: jack.execute("stop", seat, json.dumps({
                "hook_event_name": "Stop", "stop_hook_active": False,
            })), release, seat)
        payload = json.loads(out)
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 3" in payload["reason"]
        assert "done line" in payload["reason"]
    finally:
        _kill(pid)


def test_a_copilot_stop_hook_holds_a_run_in_flight_and_reports_its_end(
        ledger, tmp_path, monkeypatch):
    """The Copilot translator speaks to the real jack and returns its block in Copilot's shape."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", "copilot")
    monkeypatch.setenv("BRNRD_ROOM", str(seat))
    monkeypatch.setenv("BRNRD_JACK", str(_real_jack(tmp_path, seat)))
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    captured = json.loads((FIXTURES / "copilot_hooks_captured.json").read_text())
    stop = json.dumps(captured["stop"])
    rid, pid, release = _start_long_run(home, seat, tmp_path)

    def copilot_stop():
        done = subprocess.run([sys.executable, str(COPILOT / "hook"), "Stop", "95"],
                              input=stop, text=True, capture_output=True, check=True)
        return json.loads(done.stdout)

    try:
        payload = _held_while_in_flight(copilot_stop, release, seat)
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 3" in payload["reason"]
        assert "done line" in payload["reason"]
    finally:
        _kill(pid)


def test_an_opencode_stop_hook_holds_a_run_in_flight_and_reports_its_end(
        ledger, tmp_path, monkeypatch):
    """The OpenCode bridge calls the real jack on experimental.idle and prompts on a block."""
    if NODE is None:
        pytest.skip("node is not installed")
    from test_opencode_body import BRIDGE, HARNESS
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    captured = json.loads((FIXTURES / "opencode_hooks_captured.json").read_text())
    (tmp_path / "harness.mjs").write_text(HARNESS)
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"cwd": str(seat / "self"),
                                    "steps": [{"action": "idle", "event": captured["idle"]}]}))
    out_path = tmp_path / "out.json"
    core = tmp_path / "core.md"
    core.write_text("Resident identity")
    env = dict(os.environ, BRNRD_JACK=str(_real_jack(tmp_path, seat)),
               BRNRD_ROOM=str(seat), BRNRD_BODY_SHELL="opencode", BRNRD_CORE=str(core),
               BRNRD_STOP_TIMEOUT="95", BRNRD_THREAD="work")
    rid, pid, release = _start_long_run(home, seat, tmp_path)

    def opencode_stop():
        result = subprocess.run([NODE, str(tmp_path / "harness.mjs"), str(BRIDGE),
                                 str(scenario), str(out_path)],
                                capture_output=True, text=True, env=env, timeout=60)
        assert result.returncode == 0, result.stderr
        return json.loads(out_path.read_text())

    try:
        payload = _held_while_in_flight(opencode_stop, release, seat)
        assert payload["prompts"], "the bridge did not prompt the session with the stop block"
        text = payload["prompts"][0]["text"]
        assert f"run {rid} ended: exit 3" in text
        assert "done line" in text
    finally:
        _kill(pid)


def test_every_contract_body_reads_the_rail_not_the_old_verbs():
    for shell in CONTRACT_BODIES:
        text = section(None, shell=shell)
        assert "brnrd runtime run -- <cmd>" in text, shell
        assert "brnrd runtime expect" not in text, shell
        assert "brnrd runtime attend" not in text, shell


def _lease_ledger(tmp_path, monkeypatch, shell):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    from brr.loom.runtime.selfrepo import init_self, room
    from _step import home_with_install
    from test_wake import commit, write_thread
    monkeypatch.delenv("BRNRD_ROOM", raising=False)
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root / "self", "work", "Wish work\n\n## Plan\n\n- [ ] Build\n\n## Notes\nKeep notes")
    commit(root / "self", "threads")
    home = home_with_install(root, "aaaa")
    clone = room(root, "s-aaaa-test")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": "s-aaaa-work1", "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": shell, "core": shell, "repos": [],
    }))
    return clone.parent


@pytest.mark.parametrize("shell", CONTRACT_BODIES)
def test_the_wake_of_every_contract_body_carries_the_rail_text(shell, tmp_path, monkeypatch):
    seat = _lease_ledger(tmp_path, monkeypatch, shell)
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text, shell
    assert "brnrd runtime expect" not in text, shell
