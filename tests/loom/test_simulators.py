"""A simulator a body booted goes down once its owners have ended; anyone else's stays."""

import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import simulators, tooltrace
from brr.loom.runtime.home import Home
from brr.loom.runtime.jobs import identity

DEVICE = "0962A4E1-E327-4731-837B-CE445F606A0B"
T = 1_798_234_800.0


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


@pytest.fixture
def home(tmp_path):
    (tmp_path / "loom/jobs").mkdir(parents=True)
    (tmp_path / "loom/install-id").write_text("ab12\n")
    return Home(tmp_path)


def call(home, strand, at, command="xcrun simctl boot X"):
    """One call through the real pre hook, its time set to ``at``."""
    port = home.room(strand) / "port"
    port.mkdir(parents=True, exist_ok=True)
    tooltrace.note(home.room(strand), json.dumps(
        {"tool_name": "Bash", "tool_use_id": "t", "tool_input": {"command": command}}), "pre")
    path = port / "tools.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[-1]["at"] = at
    path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))


def run(home, strand, started, ended, command="zsh -ec 'xcrun simctl bootstatus X -b'"):
    folder = home.root / "loom/jobs" / "r-abcdefgh"
    folder.mkdir()
    (folder / "run.json").write_text(json.dumps({
        "id": "r-abcdefgh", "strand": strand, "command": command, "pid": os.getpgrp(), "identity": identity(os.getpgrp()),
        "started": iso(started), "exit": str(folder / "exit"), "log": str(folder / "output.log")}))
    if ended:
        (folder / "exit").write_text("143\n")
        os.utime(folder / "exit", (ended, ended))


@pytest.mark.parametrize("command, boots", [
    ("xcrun simctl boot X", True), ("set -e\nxcrun simctl bootstatus X -b", True),
    ("xcodebuild -scheme TapTest -destination id=X test", True), ("flutter run -d X", True),
    ("open -a Simulator", True), ("xcrun simctl list devices booted", False),
    ("xcodebuild -scheme Brnrd build", False), ("grep -rn simctl src", False), (None, False)])
def test_what_can_boot_a_simulator(command, boots):
    assert tooltrace.boots_simulator(command) is boots


def test_a_call_past_the_cut_is_still_marked(home):
    call(home, "s-ab12-a", T, "true " + "x" * 200 + "\nxcrun simctl boot X")
    assert simulators._marked(home.room("s-ab12-a"), T - 1, T + 1)


def test_the_body_that_booted_it_ended(home):
    call(home, "s-ab12-a", T - 5)
    assert simulators.leftover(home, [("s-ab12-a", T - 100, T + 100)], {DEVICE: T}) == [DEVICE]


def test_booted_before_the_body_began_stays(home):
    call(home, "s-ab12-a", T + 5)
    assert simulators.leftover(home, [("s-ab12-a", T + 1, T + 100)], {DEVICE: T}) == []


def test_the_persons_own_stays(home):
    call(home, "s-ab12-a", T - 5, "ls")
    call(home, "s-ab12-b", T - 5000)  # its boot was long before this one
    assert simulators.leftover(home, [("s-ab12-a", T - 100, T + 100), ("s-ab12-b", T - 6000, T + 9)],
                               {DEVICE: T}) == []


def test_another_bodys_exit_never_takes_a_live_owners(home):
    call(home, "s-ab12-a", T - 5)
    lives = [("s-ab12-a", T - 100, None), ("s-ab12-b", T - 100, T + 50)]
    assert simulators.leftover(home, lives, {DEVICE: T}) == []


def test_a_run_owns_what_it_booted_until_it_ends_even_after_its_body(home):
    run(home, "s-ab12-a", T - 60, None)
    lives = [("s-ab12-a", T - 100, T - 10)]
    assert simulators.leftover(home, lives, {DEVICE: T}) == []


def test_a_stopped_run_leaves_one_and_it_goes(home):
    # 2026-12-25: `--stop` skipped the script's EXIT trap and the device stayed up.
    run(home, "s-ab12-a", T - 60, T + 60)
    assert simulators.leftover(home, [("s-ab12-a", T - 100, T + 600)], {DEVICE: T}) == [DEVICE]


def test_after_exit_shuts_it_down_and_a_failure_never_raises(home, monkeypatch):
    proc = SimpleNamespace(pid=7, started_at=T, command=(
        f"launchd_sim /Volumes/External/CoreSimulator/Devices/{DEVICE}/data/var/run/launchd_bootstrap.plist"))
    monkeypatch.setattr("brr.pause.list_all_processes", lambda: [proc])
    monkeypatch.setattr(simulators.sys, "platform", "darwin")
    done, logs = [], []
    monkeypatch.setattr(simulators, "_shutdown", lambda device: done.append(device) or 0)
    call(home, "s-ab12-a", T - 5)
    facts = [Fact(kind="body.started", by="loom:ab12", at=iso(T - 100), data={"strand": "s-ab12-a", "gen": 1})]
    simulators.after_exit(home, facts, "s-ab12-a", 1, lambda _home, line: logs.append(line)).join(10)
    assert done == [DEVICE] and "shutdown exit 0" in logs[0]
    monkeypatch.setattr("brr.pause.list_all_processes", lambda: 1 / 0)
    simulators.after_exit(home, facts, "s-ab12-a", 1, lambda _home, line: logs.append(line)).join(10)
    assert "ZeroDivisionError" in logs[1]


def test_off_darwin_nothing_is_read(home, monkeypatch):
    monkeypatch.setattr(simulators.sys, "platform", "linux")
    assert simulators.after_exit(home, [], "s-ab12-a", 1, None) is None
