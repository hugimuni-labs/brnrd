"""Tests for src/brr/pause.py and its CLI/hooks wiring.

Real subprocess children throughout, driven with `os.kill` and read back
with `ps -o stat` (T = stopped) — a mocked signal would only prove the mock
fires, not that SIGSTOP/SIGCONT/SIGTERM/SIGKILL do what this feature
depends on them doing.
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from brr import hooks, pause
from brr.cli import main


def _ps_state(pid: int) -> str:
    out = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True, text=True, check=False,
    )
    return out.stdout.strip()[:1]


def _wait_until(predicate, timeout: float = 30.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    ok = predicate()
    while not ok and time.monotonic() < deadline:
        time.sleep(interval)
        ok = predicate()
    return ok


def _spawn_chain(tmp_path):
    """A root process with one child, which itself has one child (`sleep`).

    Returns the root `Popen`; the root itself is never a pause target (a
    run's Shell process is never touched) — its child is the "qualifying
    child" and that child's own child is the grandchild both stop steps
    are supposed to reach.
    """
    inner = tmp_path / "inner.py"
    inner.write_text("import subprocess, time\n"
                      "subprocess.Popen(['sleep', '30'])\n"
                      "time.sleep(30)\n")
    outer = tmp_path / "outer.py"
    outer.write_text(
        "import subprocess, sys, time\n"
        f"subprocess.Popen([{sys.executable!r}, {str(inner)!r}])\n"
        "time.sleep(30)\n"
    )
    root = subprocess.Popen([sys.executable, str(outer)])
    return root


@pytest.fixture
def chain(tmp_path):
    root = _spawn_chain(tmp_path)
    try:
        yield root
    finally:
        # Read before the root dies: its orphans go to init, out of reach.
        stray = pause.descendants(root.pid)
        if root.poll() is None:
            root.kill()
        try:
            root.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        # Reap anything still alive under the root — best-effort, tests
        # must not leak stopped/zombie processes into the rest of the suite.
        for proc in stray + pause.descendants(root.pid):
            try:
                import os
                import signal
                os.kill(proc.pid, signal.SIGCONT)
                os.kill(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


def _child_and_grandchild(root_pid, timeout=30.0):
    """Poll until the chain has grown its child + grandchild, return both pids."""
    found = {}

    def _ready():
        kids = pause.descendants(root_pid)
        if len(kids) >= 2:
            found["kids"] = kids
            return True
        return False

    assert _wait_until(_ready, timeout=timeout), "chain never grew a grandchild"
    kids = found["kids"]
    child = next(p for p in kids if p.ppid == root_pid)
    grandchild = next(p for p in kids if p.ppid == child.pid)
    return child, grandchild


class TestPausableChildren:
    def test_filters_by_since_ts_and_brnrd_argv(self):
        now = time.time()
        old = pause.ProcInfo(pid=1, ppid=100, started_at=now - 100, command="sleep 30")
        unparsed = pause.ProcInfo(pid=2, ppid=100, started_at=None, command="sleep 30")
        brnrd_hook = pause.ProcInfo(
            pid=3, ppid=100, started_at=now + 1, command="brnrd hook post-tool")
        brnrd_await = pause.ProcInfo(
            pid=4, ppid=100, started_at=now + 1, command="/usr/local/bin/brnrd await")
        fresh = pause.ProcInfo(pid=5, ppid=100, started_at=now + 1, command="sleep 30")
        snapshot = [old, unparsed, brnrd_hook, brnrd_await, fresh]
        result = pause.pausable_children(100, now, snapshot=snapshot)
        assert [p.pid for p in result] == [5]

    def test_fresh_descendant_of_an_old_process_is_protected_with_its_ancestor(self):
        # A long-lived direct child may be an MCP server. Its fresh children
        # belong to that server, not to the tool call after the boundary.
        now = time.time()
        old_parent = pause.ProcInfo(pid=10, ppid=1, started_at=now - 100, command="sleep 9999")
        fresh_child = pause.ProcInfo(pid=11, ppid=10, started_at=now + 1, command="sleep 30")
        result = pause.pausable_children(1, now, snapshot=[old_parent, fresh_child])
        assert result == []

    def test_helper_anywhere_in_a_fresh_subtree_protects_its_wrapper(self):
        now = time.time()
        wrapper = pause.ProcInfo(
            pid=10, ppid=1, started_at=now + 1, command="zsh -lc worker")
        hook = pause.ProcInfo(
            pid=11, ppid=10, started_at=now + 1,
            command="/usr/local/bin/brnrd hook post-tool")
        assert pause.pausable_children(1, now, snapshot=[wrapper, hook]) == []

    def test_checkout_path_is_not_mistaken_for_a_helper(self):
        now = time.time()
        tool = pause.ProcInfo(
            pid=10, ppid=1, started_at=now + 1,
            command="zsh -lc 'cd /work/brnrd && pytest'")
        assert pause.pausable_children(1, now, snapshot=[tool]) == [tool]


def test_pause_stops_child_and_grandchild_deepest_first(chain, tmp_path):
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    records = pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    assert records and records[0]["pid"] == child.pid
    assert _wait_until(lambda: _ps_state(child.pid) == "T")
    assert _wait_until(lambda: _ps_state(grandchild.pid) == "T")
    # The root itself is never touched.
    assert _ps_state(chain.pid) not in ("T",)
    on_disk = pause.read_paused_record(tmp_path)
    assert on_disk == records


def test_pause_is_idempotent_when_already_paused(chain, tmp_path):
    _child_and_grandchild(chain.pid)
    since = time.time() - 60
    first = pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    assert first
    second = pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    assert second is None
    assert pause.read_paused_record(tmp_path) == first


def test_resume_does_not_continue_a_reused_stopped_member(tmp_path):
    """A member pid that now belongs to someone else stays untouched."""
    import os
    import signal

    proc = subprocess.Popen(["sleep", "30"])
    try:
        os.kill(proc.pid, signal.SIGSTOP)
        assert _wait_until(lambda: _ps_state(proc.pid) == "T")
        live = next(item for item in pause.list_all_processes() if item.pid == proc.pid)
        pause.write_paused_record(tmp_path, [{
            "pid": 2**31 - 1, "argv": "python check.py",
            "started_at": 1.0, "stopped_at": time.time(), "resumes_at": time.time() + 600,
            "stopped": [{"pid": proc.pid, "started_at": (live.started_at or 0) - 60}],
        }])
        assert pause.resume_pids(tmp_path) == []
        assert _ps_state(proc.pid) == "T"
        assert pause.read_paused_record(tmp_path) == []
    finally:
        proc.kill()
        proc.wait(timeout=30)


def test_resume_continues_a_stopped_grandchild_after_its_recorded_parent_dies(chain, tmp_path, capsys):
    """The recorded pid can die and leave its stopped child reparented.

    Resume used to match the zombie, clear the record, and leave the child
    in state T. The next resume then said nothing was paused.
    """
    import os
    import signal

    from brr.loom.runtime.verbs_loom import _resume

    child, grandchild = _child_and_grandchild(chain.pid)
    room = tmp_path / "room"
    port = room / "port"
    port.mkdir(parents=True)
    try:
        assert pause.pause_run_children(
            runner_pid=chain.pid, since_ts=time.time() - 60, outbox_dir=port, cap_seconds=600,
        )
        assert _wait_until(lambda: _ps_state(child.pid) == "T")
        assert _wait_until(lambda: _ps_state(grandchild.pid) == "T")
        os.kill(child.pid, signal.SIGKILL)
        assert _wait_until(lambda: _ps_state(child.pid) in ("", "Z"))
        assert _ps_state(grandchild.pid) == "T"
        assert _resume(["--room", str(room)]) == 0
        out = capsys.readouterr().out
        assert "nothing paused" not in out
        assert _wait_until(lambda: _ps_state(grandchild.pid) in ("S", "R"))
        assert pause.read_paused_record(port) == []
    finally:
        for pid in (grandchild.pid,):
            try:
                os.kill(pid, signal.SIGCONT)
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def test_resume_revives_child_and_grandchild(chain, tmp_path):
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    assert _wait_until(lambda: _ps_state(child.pid) == "T")
    assert _wait_until(lambda: _ps_state(grandchild.pid) == "T")
    resumed = pause.resume_pids(tmp_path)
    assert resumed
    assert _wait_until(lambda: _ps_state(child.pid) in ("S", "R"))
    assert _wait_until(lambda: _ps_state(grandchild.pid) in ("S", "R"))
    assert pause.read_paused_record(tmp_path) == []


def test_resume_still_continues_when_the_resumed_record_cannot_be_written(
    chain, tmp_path, monkeypatch,
):
    """An unwritable port must not leave the paused call stopped.

    `.resumed.json` is bookkeeping for the body's exit; it sits behind the
    SIGCONT, never in front of it.
    """
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    assert _wait_until(lambda: _ps_state(child.pid) == "T")
    assert _wait_until(lambda: _ps_state(grandchild.pid) == "T")

    def no_room(_outbox_dir, _records):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pause, "write_resumed_record", no_room)
    resumed = pause.resume_pids(tmp_path)
    assert resumed
    assert _wait_until(lambda: _ps_state(child.pid) in ("S", "R"))
    assert _wait_until(lambda: _ps_state(grandchild.pid) in ("S", "R"))
    assert pause.read_paused_record(tmp_path) == []


def test_resume_only_pid_leaves_others_paused_and_recorded(chain, tmp_path):
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    resumed = pause.resume_pids(tmp_path, only_pid=999999)  # nothing matches
    assert resumed == []
    assert len(pause.read_paused_record(tmp_path)) == 1
    assert _ps_state(child.pid) == "T"


def test_drop_terminates_a_cooperative_process(chain, tmp_path):
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    dropped = pause.drop_pids(tmp_path, grace_seconds=2.0)
    assert dropped
    # The recorded child (and its own grandchild) exit under SIGTERM — a
    # plain python/sleep process with no handler installed. Terminated but
    # unreaped (its parent, `chain`, never calls wait()) shows as a zombie
    # ("Z") rather than vanishing outright; either is "not running". The
    # root (playing the run's Shell) is never a drop target and must
    # survive.
    assert _wait_until(lambda: _ps_state(child.pid) in ("", "Z"))
    assert _wait_until(lambda: _ps_state(grandchild.pid) in ("", "Z"))
    assert _ps_state(chain.pid) not in ("", "Z")
    assert pause.read_paused_record(tmp_path) == []


def test_release_all_clears_the_record(chain, tmp_path):
    """The run ending terminates the stopped tree. The root, which was never paused, stays."""
    child, grandchild = _child_and_grandchild(chain.pid)
    since = time.time() - 60
    pause.pause_run_children(
        runner_pid=chain.pid, since_ts=since, outbox_dir=tmp_path, cap_seconds=600,
    )
    pause.release_all(tmp_path)
    assert pause.read_paused_record(tmp_path) == []
    assert _wait_until(lambda: _ps_state(child.pid) in ("", "Z"))
    assert _wait_until(lambda: _ps_state(grandchild.pid) in ("", "Z"))
    assert _ps_state(chain.pid) not in ("", "Z", "T")


def test_resume_refuses_a_reused_pid_record(tmp_path):
    proc = subprocess.Popen(["sleep", "30"])
    try:
        live = next(item for item in pause.list_all_processes() if item.pid == proc.pid)
        pause.write_paused_record(tmp_path, [{
            "pid": proc.pid, "argv": "sleep 30",
            "started_at": (live.started_at or 0) - 60,
            "stopped_at": time.time(), "resumes_at": time.time() + 600,
        }])
        assert pause.resume_pids(tmp_path) == []
        assert proc.poll() is None
        assert pause.read_paused_record(tmp_path) == []
    finally:
        proc.kill()
        proc.wait(timeout=30)


def test_drop_refuses_a_reused_pid_record(tmp_path):
    proc = subprocess.Popen(["sleep", "30"])
    try:
        live = next(item for item in pause.list_all_processes() if item.pid == proc.pid)
        pause.write_paused_record(tmp_path, [{
            "pid": proc.pid, "argv": "sleep 30",
            "started_at": (live.started_at or 0) - 60,
            "stopped_at": time.time(), "resumes_at": time.time() + 600,
        }])
        assert pause.drop_pids(tmp_path, grace_seconds=0) == []
        assert proc.poll() is None
        assert pause.read_paused_record(tmp_path) == []
    finally:
        proc.kill()
        proc.wait(timeout=30)


def test_overdue_records_names_only_records_past_their_cap(tmp_path):
    now = time.time()
    fresh = {"pid": 1, "argv": "sleep 30", "stopped_at": now, "resumes_at": now + 600}
    stale = {"pid": 2, "argv": "sleep 30", "stopped_at": now - 700, "resumes_at": now - 100}
    pause.write_paused_record(tmp_path, [fresh, stale])
    overdue = pause.overdue_records(tmp_path, now=now)
    assert overdue == [stale]


def test_describe_paused_uses_basename_and_first_arg():
    records = [{"pid": 1, "argv": "/usr/bin/sleep 300 extra-arg"}]
    assert pause.describe_paused(records) == "sleep 300"


class TestBoundaryLine:
    def test_read_paused_reflects_the_control_file(self, tmp_path):
        from brr.hooks import HookContext

        env = {"BRR_OUTBOX_DIR": str(tmp_path)}
        ctx = HookContext(env)
        assert hooks._read_paused(ctx) is None
        pause.write_paused_record(
            tmp_path, [{"pid": 123, "argv": "sleep 300", "stopped_at": 0, "resumes_at": 600}],
        )
        assert hooks._read_paused(ctx) == "sleep 300"

    def test_format_delta_renders_paused_chip_and_stands_gateless(self):
        payload = {
            "run": {}, "attention": {"pending_event_count": 0},
            "resources": {}, "card": {}, "produce": {},
            "outbound": {}, "notices": [],
        }
        line = hooks.format_delta(payload, paused="sleep 300")
        assert line is not None
        assert "paused: sleep 300 · brnrd resume | brnrd drop" in line


class TestCLI:
    def _pause_one(self, tmp_path):
        proc = subprocess.Popen(["sleep", "30"])
        pause.write_paused_record(
            tmp_path,
            [{
                "pid": proc.pid, "argv": "sleep 30",
                "started_at": next(
                    item.started_at for item in pause.list_all_processes()
                    if item.pid == proc.pid
                ),
                "stopped_at": time.time(), "resumes_at": time.time() + 600,
            }],
        )
        import os
        import signal
        os.kill(proc.pid, signal.SIGSTOP)
        return proc

    def test_resume_verb_revives_and_prints(self, tmp_path, capsys):
        proc = self._pause_one(tmp_path)
        try:
            assert _wait_until(lambda: _ps_state(proc.pid) == "T")
            rc = main(["resume", "--outbox", str(tmp_path)])
            assert rc == 0
            out = capsys.readouterr().out
            assert "resumed 1 process" in out
            assert _wait_until(lambda: _ps_state(proc.pid) in ("S", "R"))
            assert pause.read_paused_record(tmp_path) == []
        finally:
            proc.kill()
            proc.wait(timeout=30)

    def test_drop_verb_terminates_and_prints(self, tmp_path, capsys):
        proc = self._pause_one(tmp_path)
        rc = main(["drop", "--outbox", str(tmp_path)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "dropped 1 process" in out
        assert _wait_until(lambda: proc.poll() is not None)
        assert pause.read_paused_record(tmp_path) == []

    def test_resume_with_nothing_paused_is_a_clean_no_op(self, tmp_path, capsys):
        rc = main(["resume", "--outbox", str(tmp_path)])
        assert rc == 0
        assert "nothing paused" in capsys.readouterr().out


@pytest.mark.skipif(not sys.platform.startswith(("linux", "darwin")), reason="no exact start time read here")
def test_a_process_begun_after_a_mark_starts_after_it():
    """lstart is cut to the second (on Linux read up to 1.7 s early), so a call begun after a boundary looked begun before it."""
    for _ in range(5):
        mark = time.time()
        proc = subprocess.Popen(["sleep", "30"])
        try:
            started = next(item.started_at for item in pause.list_all_processes() if item.pid == proc.pid)
        finally:
            proc.kill()
            proc.wait(timeout=30)
        # Linux: a clock tick and /proc/uptime's centisecond; darwin: a microsecond. Nothing like a second.
        assert mark - 0.05 <= started <= time.time()
