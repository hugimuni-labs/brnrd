"""The heavy gate (gate.py): heavy commands from different rooms take turns.

Through the callers a body really uses: ``brnrd runtime run`` from two rooms, and
the pre hook (jack.execute) whose rewritten command a shell then runs. The heavy
command is a stand-in named ``pytest``, so the default ``heavy`` list matches it.
"""
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import config, gate, jack
from brr.loom.runtime.ledger import append
from brr.loom.runtime.selfrepo import room
from brr.daemon2.facts import Fact
from _step import wait_until
from test_marks import _bash, _out, walled  # noqa: F401 (walled is a fixture)
from test_wishes import command, ledger  # noqa: F401 (ledger is a fixture)


WORK = """#!{python}
import sys, time
from pathlib import Path
name, events, release = sys.argv[1:4]
with open(events, "a") as out:
    out.write(f"start {{name}}\\n")
print("job started", flush=True)
for _ in range(1200):
    if Path(release).exists():
        break
    time.sleep(0.05)
with open(events, "a") as out:
    out.write(f"end {{name}}\\n")
"""


@pytest.fixture
def heavy(tmp_path, monkeypatch):
    """A ``pytest`` that logs its start and end and runs until its release file exists."""
    monkeypatch.setenv("BRNRD_GATE_DIR", str(tmp_path / "gate"))
    monkeypatch.delenv(gate.HELD, raising=False)  # this suite may itself run behind the gate
    folder = tmp_path / "bin"
    folder.mkdir()
    work = folder / "pytest"
    work.write_text(WORK.format(python=sys.executable))
    work.chmod(0o755)
    events = tmp_path / "events"
    events.touch()
    return work, events


def lines(events):
    return events.read_text().splitlines()


def started(events, name):
    return lambda: f"start {name}" in lines(events)


def stop(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):  # gone, or a group left with only its zombie
        pass


# -- brnrd runtime run, from two rooms ------------------------------------------


@pytest.fixture
def two_rooms(ledger):
    home, seat = ledger
    other = room(home.root, "s-aaaa-two").parent
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "other", "strand": "s-aaaa-two", "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    return home, seat, other


def heavy_run(home, seat, work, *args):
    out = command(home, seat, "run", "--", str(work), *args)
    fields = dict(line.split(": ", 1) for line in out.splitlines())
    return int(fields["pid"]), Path(fields["log"])


def test_two_heavy_runs_from_two_rooms_take_turns(two_rooms, heavy, tmp_path, monkeypatch):
    home, seat, other = two_rooms
    work, events = heavy
    # Started from inside a gated call: a run outlives that call, so its slot is not the run's.
    monkeypatch.setenv(gate.HELD, "1")
    first, second = tmp_path / "release-a", tmp_path / "release-b"
    a = heavy_run(home, seat, work, "a", str(events), str(first))
    pids = [a[0]]
    try:
        wait_until(started(events, "a"), 20, lambda: a[1].read_text())
        b = heavy_run(home, other, work, "b", str(events), str(second))
        pids.append(b[0])
        # Today both run at once: b's log says "job started" and nothing waits.
        wait_until(lambda: "waiting behind" in b[1].read_text(), 20, lambda: b[1].read_text())
        assert "waiting behind pytest from s-aaaa-test" in b[1].read_text()
        assert lines(events) == ["start a"]
        first.touch()
        wait_until(started(events, "b"), 20, lambda: b[1].read_text())
        assert lines(events) == ["start a", "end a", "start b"]
        assert "in after" in b[1].read_text()
        second.touch()
        wait_until(lambda: "end b" in lines(events), 20, lambda: b[1].read_text())
    finally:
        first.touch()
        second.touch()
        for pid in pids:
            stop(pid)


def test_at_limit_zero_runs_ran_as_they_did(two_rooms, heavy, tmp_path):
    home, seat, other = two_rooms
    work, events = heavy
    config.set_value(home.root, "heavy_limit", 0)
    release = tmp_path / "release"
    a = heavy_run(home, seat, work, "a", str(events), str(release))
    b = heavy_run(home, other, work, "b", str(events), str(release))
    try:
        wait_until(lambda: {"start a", "start b"} <= set(lines(events)), 20, lambda: b[1].read_text())
        assert "brnrd gate" not in a[1].read_text() + b[1].read_text()
    finally:
        release.touch()
        stop(a[0])
        stop(b[0])


# -- the pre hook's rewrite, run by a shell ---------------------------------------


def rewritten(place, line):
    out = _out(jack.execute("pre", place, _bash(line)))
    assert out["permissionDecision"] == "allow"
    return out["updatedInput"]["command"]


def run(script, said=None):
    err = open(said, "w") if said else subprocess.PIPE
    return subprocess.Popen(["/bin/sh", "-c", script], stdout=subprocess.PIPE, stderr=err,
                            text=True, start_new_session=True)


def test_the_hook_routes_a_heavy_call_through_the_gate_and_keeps_its_exit(walled, heavy, tmp_path):
    home, place = walled
    work, events = heavy
    release = tmp_path / "release"
    release.touch()
    script = rewritten(place, f"{work} a {events} {release}; exit 3")
    assert gate.MARK in script
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=60)
    assert done.returncode == 3 and lines(events) == ["start a", "end a"], done.stderr
    # A call that is not heavy is left exactly as it came.
    assert "updatedInput" not in _out(jack.execute("pre", place, _bash("git status")))
    assert "updatedInput" not in _out(jack.execute("pre", place, _bash("grep -rn pytest src")))


@pytest.mark.parametrize("limit, after", [(None, ["start a", "end a", "start b"]), (2, None)])
def test_two_calls_wait_at_limit_one_and_overlap_at_two(walled, heavy, tmp_path, limit, after):
    home, place = walled
    work, events = heavy
    if limit is not None:  # unset is the default, 1
        config.set_value(home.root, "heavy_limit", limit)
    first, second = tmp_path / "release-a", tmp_path / "release-b"
    a = run(rewritten(place, f"{work} a {events} {first}"))
    procs = [a]
    try:
        wait_until(started(events, "a"), 20, events.read_text)
        said = tmp_path / "b.err"
        b = run(rewritten(place, f"{work} b {events} {second}"), said)
        procs.append(b)
        if after is None:
            wait_until(started(events, "b"), 20, events.read_text)
            assert lines(events) == ["start a", "start b"]
            return
        # Today b starts at once and this times out on "start b" in the events.
        wait_until(lambda: "waiting behind" in said.read_text(), 20, events.read_text)
        assert "waiting behind pytest from s-abcd-aaaaaa, running" in said.read_text()
        assert "(heavy_limit 1)" in said.read_text() and lines(events) == ["start a"]
        first.touch()
        wait_until(started(events, "b"), 20, events.read_text)
        assert lines(events) == after
        second.touch()
        b.communicate(timeout=30)
    finally:
        first.touch()
        second.touch()
        for proc in procs:
            stop(proc.pid)
            proc.communicate()


@pytest.mark.parametrize("who", ["call", "holder"])
def test_a_killed_holder_lets_the_waiter_in(walled, heavy, tmp_path, who):
    home, place = walled
    work, events = heavy
    first, second = tmp_path / "release-a", tmp_path / "release-b"
    a = run(rewritten(place, f"{work} a {events} {first}"))
    procs = [a]
    try:
        wait_until(started(events, "a"), 20, events.read_text)
        b = run(rewritten(place, f"{work} b {events} {second}"))
        procs.append(b)
        slot = Path(os.environ["BRNRD_GATE_DIR"]) / "slot-0.json"
        wait_until(lambda: b.poll() is None and slot.exists(), 5, "no holder")
        holder = json.loads(slot.read_text())
        # The call's shell and its work die (the body was cut), or the holder alone does.
        if who == "call":
            os.killpg(a.pid, signal.SIGKILL)
        else:
            os.kill(holder["holder"], signal.SIGKILL)
        wait_until(started(events, "b"), 20, events.read_text)
        assert lines(events)[-1] == "start b"
    finally:
        first.touch()
        second.touch()
        for proc in procs:
            stop(proc.pid)
            proc.communicate()


def test_off_prints_nothing_and_a_wait_has_a_ceiling(walled, heavy, tmp_path):
    home, place = walled
    work, events = heavy
    config.set_value(home.root, "heavy_limit", 0)
    take = gate.invocation(home.root, "pytest from s-x", "$$")
    off = subprocess.run(["/bin/sh", "-c", f'echo "[$({take})]"'], capture_output=True, text=True, timeout=30)
    assert off.stdout == "[]\n" and off.stderr == ""
    config.set_value(home.root, "heavy_limit", 1)
    config.set_value(home.root, "heavy_wait", 1)
    first, second = tmp_path / "release-a", tmp_path / "release-b"
    a = run(rewritten(place, f"{work} a {events} {first}"))
    try:
        wait_until(started(events, "a"), 20, events.read_text)
        second.touch()  # b ends as soon as it starts; a never ends on its own
        b = subprocess.run(["/bin/sh", "-c", rewritten(place, f"{work} b {events} {second}")],
                           capture_output=True, text=True, timeout=60)
        # A hung holder does not stall the next one past heavy_wait: b ran ungated, beside a.
        assert "past heavy_wait; running ungated" in b.stderr, b.stderr
        assert lines(events)[:3] == ["start a", "start b", "end b"]
    finally:
        first.touch()
        stop(a.pid)
        a.communicate()


def test_limit_zero_leaves_the_hook_byte_for_byte(walled, heavy, tmp_path, monkeypatch):
    home, place = walled
    work, events = heavy
    config.set_value(home.root, "heavy_limit", 0)
    line = _bash(f"{work} a {events} {tmp_path / 'release'}")
    off = jack.execute("pre", place, line)
    monkeypatch.setattr(jack, "_gated", lambda *a: None)  # the hook as it was
    assert off == jack.execute("pre", place, line)


def test_a_grok_shell_call_is_gated(walled, heavy):
    home, place = walled
    work, events = heavy
    call = json.dumps({"tool_name": "run_terminal_command", "tool_use_id": "c", "cwd": "/w",
                       "tool_input": {"command": f"{work} a {events} x", "description": "suite"}})
    out = _out(jack.execute("pre", place, call))
    assert gate.MARK in out["updatedInput"]["command"] and out["updatedInput"]["description"] == "suite"


def test_a_marked_heavy_call_is_lifted_and_gated(walled, heavy, tmp_path):
    home, place = walled
    work, events = heavy
    out = _out(jack.execute("pre", place, _bash(f"BRNRD_SAY=look {work} a {events} x")))
    assert out["updatedInput"]["dangerouslyDisableSandbox"] is True
    assert gate.MARK in out["updatedInput"]["command"]


# -- what counts, and the config ------------------------------------------------


@pytest.mark.parametrize("line, found", [
    ("cd ../brnrd && PYTHONPATH=src python -m pytest -q tests/x 2>&1 | tail", "pytest"),
    ("perl -e 'alarm 590; exec @ARGV' python3 -X dev -m pytest -x", "pytest"),
    ("uv run pytest", "pytest"),
    ("ls; .venv/bin/pytest -k x", "pytest"),
    ("npm --prefix src/frontend run build", "npm run build"),
    ("cd web && npm test", "npm test"),
    ("npx playwright test", "playwright"),
    ("grep -rn pytest src", None),
    ("which pytest", None),
    ("command -v pytest && command -V npx", None),
    ("command pytest -q", "pytest"),
    ("git commit -m 'run pytest'", None),
    ("npm run dev", None),
    ("brnrd runtime run -- pytest", None),
    ("brnrd runtime run -- x; pytest -q", "pytest"),
    ("uv run --with x pytest", "pytest"),
    ("FOO=1 env -u X vite build", "vite"),
    ("echo 'unbalanced", None),
])
def test_what_counts_as_heavy(line, found):
    assert gate.heavy(line, config.DEFAULT_HEAVY) == found


def test_a_letter_never_stops_a_waiter_holding_the_queue():
    # pausing.py skips a call with a brnrd helper under it: a stopped waiter would keep the
    # admission lock and hold every room's heavy command until the pause ends.
    from brr.pause import _looks_like_brnrd
    assert _looks_like_brnrd(gate.invocation(Path("/h"), "pytest from s-x", "1").split(" ", 1)[1])
    assert not _looks_like_brnrd("python -m pytest -q tests/loom")


def test_the_limit_and_the_list_are_config(tmp_path):
    root = tmp_path / "home"
    assert config.load_config(root).heavy_limit == 1
    config.set_value(root, "heavy_limit", 3)
    config.set_value(root, "heavy", ["make check"])
    loaded = config.load_config(root)
    assert (loaded.heavy_limit, loaded.heavy) == (3, ("make check",))
    for bad in (-1, 1.5, "two"):
        with pytest.raises(config.ConfigError):
            config.set_value(root, "heavy_limit", bad)
    assert gate.heavy("make check -j8", loaded.heavy) == "make check"


def test_live_post_names_an_overdue_gate_holder_once(tmp_path, monkeypatch):
    from brr.loom.runtime import jack
    from brr.loom.runtime.port import render_boundary
    from test_jack import STRAND, _room

    root = tmp_path / "gate"
    room = _room(tmp_path)
    boundary = room / "port" / "in" / "boundary.md"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(root))
    now = 1999
    monkeypatch.setattr(gate.time, "time", lambda: now)

    def publish_boundary():
        boundary.write_text(render_boundary(
            STRAND, 1, "other", [], set(), {},
            heavy_holds=gate.long_holds(),
        ))

    warning = "heavy gate: pytest from s-demo (r-demo) · holding for at least 30m"
    fd, _ = gate.take(root, 1, {"label": "pytest from s-demo (r-demo)", "since": 200})
    try:
        publish_boundary()
        assert warning not in jack.execute("start", room, "{}")
        now = 2000
        publish_boundary()
        posted = jack.execute("post", room, "{}")
        assert warning in json.loads(posted)["hookSpecificOutput"]["additionalContext"]
        assert warning not in jack.execute("post", room, "{}")
    finally:
        os.close(fd)
    publish_boundary()
    assert warning not in boundary.read_text()


def test_overdue_warning_survives_concurrent_admission(tmp_path, monkeypatch):
    import fcntl
    import threading
    from concurrent.futures import ThreadPoolExecutor, TimeoutError

    monkeypatch.setenv("BRNRD_GATE_DIR", str(tmp_path))
    fd, _ = gate.take(tmp_path, 1, {"label": "holder", "since": 100})
    read_attempted = threading.Event()
    real_flock = fcntl.flock

    def observe_flock(lock, operation):
        if operation & fcntl.LOCK_SH:
            read_attempted.set()
        return real_flock(lock, operation)

    monkeypatch.setattr(fcntl, "flock", observe_flock)
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            with (tmp_path / "admit").open("rb") as admit:
                fcntl.flock(admit, fcntl.LOCK_EX)
                warning = worker.submit(gate.long_holds, 1900)
                assert read_attempted.wait(timeout=5)
                with pytest.raises(TimeoutError):
                    warning.result(timeout=0.1)
            assert warning.result(timeout=5) == ["heavy gate: holder · holding for at least 30m"]
    finally:
        os.close(fd)


def test_heavy_hold_snapshot_is_shared_for_one_tick(monkeypatch):
    from brr.loom.runtime.loom import _heavy_holds
    from brr.loom.runtime.tick_inputs import tick_inputs

    reads = iter([["first"], ["second"]])
    monkeypatch.setattr(gate, "long_holds", lambda: next(reads))
    with tick_inputs():
        assert _heavy_holds() == ("first",)
        assert _heavy_holds() == ("first",)
    with tick_inputs():
        assert _heavy_holds() == ("second",)
