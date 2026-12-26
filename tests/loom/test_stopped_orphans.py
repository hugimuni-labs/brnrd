"""A stopped call dies with its body. A live body's stopped call survives the reap.

The body-end case goes through a real loom: the jack pauses a setsid parent,
the body kills that parent while it is stopped, the sleep is reparented to
pid 1 still in state T, and the body's own exit has to finish it. The sweep
goes through ``Reaper._pass``.
"""

import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brr import pause
from brr.daemon2.facts import Fact
from brr.loom.runtime import pausing, reap
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, inject_letter, read_facts

from _step import Loom, wait_until, write_thread
from test_lifecycle import bodies


def test_the_modules_under_test_are_this_checkout():
    root = Path(__file__).resolve().parents[2]
    assert Path(reap.__file__).resolve().is_relative_to(root / "src")
    assert Path(pausing.__file__).resolve().is_relative_to(root / "src")


def _stat(pid: int) -> str:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return out.stdout.strip()[:1]


def _ppid(pid: int) -> int:
    out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True)
    text = out.stdout.strip()
    return int(text) if text.isdigit() else 0


def _footprint(pid: int) -> str:
    """How much the stopped process holds, before the pass removes it.

    Linux CI has no `footprint`. ``VmRSS`` is the resident size there.
    macOS reports the `Footprint:` line, e.g. `976 KB`.
    """
    status = Path(f"/proc/{pid}/status")
    if status.is_file():
        for line in status.read_text(errors="replace").splitlines():
            if line.startswith("VmRSS:"):
                return line.split(":", 1)[1].strip()
        return ""
    tool = Path("/usr/bin/footprint")
    if not tool.is_file():
        return ""
    out = subprocess.run([str(tool), "-p", str(pid), "--noCategories"],
                         capture_output=True, text=True, check=False)
    found = re.search(r"Footprint:\s+(\S+\s+\S+)", out.stdout)
    return found.group(1) if found else ""


def _gone(pid: int) -> bool:
    return _stat(pid) in ("", "Z")


def _kill(pid: int) -> None:
    for sig in (signal.SIGCONT, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            return


def _wait(predicate, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _write(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.write(fd, text.encode())
    os.close(fd)


# Parent calls setsid and forks; the child execs sleep in that session, then
# the parent is stopped and killed. The sleep stays T, ppid 1, in the dead
# leader's group. That is the leak.
_ORPHAN = """
import os, sys, time
os.setsid()
child = os.fork()
if child == 0:
    fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    os.execv("/bin/sleep", ["sleep", "300"])
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
os.write(fd, str(os.getpid()).encode())
os.close(fd)
time.sleep(300)
"""

_HOLDER = """
import fcntl, os, sys, time
os.setsid()
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o644)
fcntl.flock(fd, fcntl.LOCK_EX)
child = os.fork()
if child == 0:
    os.setsid()
    out = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.write(out, str(os.getpid()).encode())
    os.close(out)
    os.execv("/bin/sleep", ["sleep", "300"])
out = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
os.write(out, str(os.getpid()).encode())
os.close(out)
time.sleep(300)
"""


def _spawn(script: str, *args: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", script, *args])


def _read_pid(path: Path) -> int:
    assert _wait(lambda: path.is_file() and path.stat().st_size > 0), f"no pid in {path.name}"
    return int(path.read_text())


def _started(pid: int) -> float:
    found = next((proc.started_at for proc in pause.list_all_processes() if proc.pid == pid), None)
    assert found is not None, pid
    return found


def _lstart(pid: int) -> str:
    out = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "lstart="],
                         capture_output=True, text=True, check=False,
                         env={**os.environ, "LC_ALL": "C"})
    text = out.stdout.strip()
    assert text, pid
    return text


def _orphan(directory: Path) -> tuple[int, int, float, str]:
    """Stop a setsid parent and its sleep, kill the parent. Return sleep, leader, start, lstart."""
    directory.mkdir(parents=True, exist_ok=True)
    child_file, leader_file = directory / "child", directory / "leader"
    proc = _spawn(_ORPHAN, str(child_file), str(leader_file))
    try:
        sleep_pid, leader = _read_pid(child_file), _read_pid(leader_file)
        started, lstart = _started(leader), _lstart(leader)
        os.kill(leader, signal.SIGSTOP)
        os.kill(sleep_pid, signal.SIGSTOP)
        assert _wait(lambda: _stat(sleep_pid) == "T" and _stat(leader) == "T")
        os.kill(leader, signal.SIGKILL)
        proc.wait(timeout=30)
        assert _wait(lambda: _stat(sleep_pid) == "T" and _ppid(sleep_pid) == 1), (
            f"sleep {_stat(sleep_pid)} ppid {_ppid(sleep_pid)}")
        assert os.getpgid(sleep_pid) == leader and os.getsid(sleep_pid) == leader
        return sleep_pid, leader, started, lstart
    except Exception:
        _kill(proc.pid)
        raise


def _record(port: Path, leader: int, started: float) -> None:
    now = time.time()
    pause.write_paused_record(port, [{
        "pid": leader, "argv": "python setsid-parent", "started_at": started,
        "stopped_at": now, "resumes_at": now + 600,
        "pgid": leader, "sid": leader, "groups": [leader], "sessions": [leader],
    }])


def _begin(home: Home, strand: str, pid: int, lstart: str, *, at: float | None = None) -> None:
    when = datetime.fromtimestamp(time.time() if at is None else at, timezone.utc).isoformat()
    append(home, Fact(
        kind="body.started", by="loom:0001", id=f"body.started:{strand}:1", at=when,
        data={"strand": strand, "gen": 1, "pid": pid, "shell": "fake", "core": "test",
              "readme": "x", "lstart": lstart}))


def _etime(pid: int) -> int:
    rows = pause.stopped_processes() or []
    return next((row.age for row in rows if row.pid == pid), -1)


def test_a_body_ending_kills_the_stopped_sleep_its_parent_left(tmp_path, monkeypatch):
    """The recorded setsid parent is already dead when the body exits.

    Today's release only SIGCONTs a pid that still matches, so the sleep
    stays T under pid 1. The body's exit is the real caller.
    """
    monkeypatch.setattr(pausing, "MIN_AGE", 0.4)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    started, seen, go = root / "started", root / "seen", root / "go"
    child_file, parent_file = root / "child.pid", root / "parent.pid"
    work = root / "work.py"
    _write(work, _ORPHAN)
    bodies(root, f'''import os, signal, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
time.sleep(0.2)
child_file, parent_file = Path({str(child_file)!r}), Path({str(parent_file)!r})
subprocess.Popen(["/bin/sh", "-c", ": fake-tool-wrapper; {sys.executable} {str(work)!r} "
                  + str(child_file) + " " + str(parent_file)])
while not (child_file.is_file() and parent_file.is_file() and child_file.stat().st_size
           and parent_file.stat().st_size):
    time.sleep(0.02)
ctx.handoff({str(started)!r}, "1")
paused = ctx.room / "port" / ".paused.json"
while not paused.is_file():
    time.sleep(0.02)
os.kill(int(parent_file.read_text()), signal.SIGKILL)
ctx.handoff({str(seen)!r}, child_file.read_text())
while not Path({str(go)!r}).exists():
    time.sleep(0.05)
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="run the long check")
    loom = Loom(root)
    child = None
    loom.start()
    try:
        wait_until(started.exists, 20, loom.dump)
        time.sleep(0.3)
        inject_letter(root, to="thread:work", body="stop: wrong branch")
        wait_until(seen.exists, 20, loom.dump)
        child = int(seen.read_text())
        assert _wait(lambda: _stat(child) == "T" and _ppid(child) == 1), (
            f"orphan shape {_stat(child)} ppid {_ppid(child)}")
        before = _footprint(child)
        print(f"FOOTPRINT body-end before {before}", flush=True)
        assert before, "footprint returned nothing for the stopped sleep"
        go.write_text("1")
        wait_until(lambda: any(fact.kind == "released" for fact in loom.facts()), 20, loom.dump)
        assert _gone(child), f"stopped sleep {child} outlived the body ({_stat(child)}); footprint was {before}"
    finally:
        go.write_text("1")
        if child is not None:
            _kill(child)
        loom.halt()
    assert not loom.errors


def test_the_reap_pass_kills_a_gone_bodys_stopped_child_and_spares_a_live_one(tmp_path, monkeypatch):
    """``Reaper._pass`` is the caller. An unrecorded sleep is not the loom's."""
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    pause_room, sess_room, live_room = (home.room(name) for name in ("0001-pause", "0001-sess", "0001-live"))
    for room in (pause_room, sess_room, live_room):
        (room / "port").mkdir(parents=True)
    kill: list[int] = []
    holder = None
    try:
        pause_sleep, pause_leader, pause_started, _lstart_pause = _orphan(tmp_path / "pause")
        kill.append(pause_sleep)
        _record(pause_room / "port", pause_leader, pause_started)
        sess_sleep, sess_leader, _started_sess, sess_lstart = _orphan(tmp_path / "sess")
        kill.append(sess_sleep)
        # The sleep forked after the leader. The fact has to be that old, or a
        # sweep that skips a process older than the body would spare this one.
        _begin(home, "0001-sess", sess_leader, sess_lstart, at=_started_sess)

        holder = _spawn(_HOLDER, str(live_room / ".body"), str(tmp_path / "live-child"), str(tmp_path / "live-holder"))
        live_child = _read_pid(tmp_path / "live-child")
        live_pid = _read_pid(tmp_path / "live-holder")
        kill.append(live_child)
        os.kill(live_child, signal.SIGSTOP)
        assert _wait(lambda: _stat(live_child) == "T")
        assert os.getsid(live_child) == live_child  # left the holder's session
        _record(live_room / "port", live_child, _started(live_child))
        _begin(home, "0001-live", live_pid, _lstart(live_pid))

        stranger = subprocess.Popen(["/bin/sleep", "300"]).pid
        kill.append(stranger)
        os.kill(stranger, signal.SIGSTOP)
        assert _wait(lambda: _stat(stranger) == "T")

        before_pause, before_sess = _footprint(pause_sleep), _footprint(sess_sleep)
        print(f"FOOTPRINT sweep pause-before {before_pause} sess-before {before_sess}", flush=True)
        assert before_pause and before_sess
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert _gone(pause_sleep), (
            f"dead pause group still {_stat(pause_sleep)}; footprint was {before_pause}")
        assert _gone(sess_sleep), (
            f"dead body.started session still {_stat(sess_sleep)}; footprint was {before_sess}")
        assert _stat(live_child) == "T", f"live body's stopped child was {_stat(live_child)}"
        assert _stat(stranger) == "T", f"unrecorded sleep was {_stat(stranger)}"
        facts = [fact for fact in read_facts(home) if fact.kind == "loom.stopped"]
        assert {fact.data.get("pid") for fact in facts} == {pause_sleep, sess_sleep}
        for fact in facts:
            assert fact.by == "loom:0001" and fact.data["install"] == "0001"
            assert fact.data["command"] == "sleep"
            assert isinstance(fact.data["age"], int) and fact.data["age"] >= 0
    finally:
        for pid in kill:
            _kill(pid)
        if holder is not None and holder.poll() is None:
            _kill(holder.pid)
            holder.wait(timeout=30)


def _run_started(tmp_path: Path, strand: str, *, at: float | None, wait_older: bool) -> tuple[str, list]:
    """One dead body's session, through ``Reaper._pass``. Returns the sleep's state and its facts."""
    home = Home(tmp_path / "home", install="0001")
    (home.room(strand) / "port").mkdir(parents=True)
    kill: list[int] = []
    try:
        sleep_pid, leader, _started_at, lstart = _orphan(tmp_path / strand)
        kill.append(sleep_pid)
        if wait_older:
            assert _wait(lambda: _etime(sleep_pid) >= 2, timeout=8), _etime(sleep_pid)
        _begin(home, strand, leader, lstart, at=at)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        state = _stat(sleep_pid)
        facts = [fact for fact in read_facts(home)
                 if fact.kind == "loom.stopped" and fact.data.get("pid") == sleep_pid]
        return state, facts
    finally:
        for pid in kill:
            _kill(pid)


def test_the_reap_pass_spares_a_stopped_process_older_than_its_session(tmp_path, monkeypatch):
    """The session id is a dead body pid, and this process started before that body.

    A reused pid makes the numbers match. The process is older than the fact,
    so it is not that body's child.
    """
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    state, facts = _run_started(tmp_path, "0001-older", at=None, wait_older=True)
    assert state == "T", state
    assert facts == []


def test_the_reap_pass_spares_a_stopped_process_behind_an_expired_fact(tmp_path, monkeypatch):
    """A ``body.started`` fact older than the room's life does not name a session.

    The sleep started after that fact, so age alone would not spare it.
    """
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    at = time.time() - reap.ROOM_AGE - reap.EVERY - 60
    state, facts = _run_started(tmp_path, "0001-expired", at=at, wait_older=False)
    assert state == "T", state
    assert facts == []


def test_collect_exit_ends_a_backgrounded_child_of_a_body_that_exited_on_its_own(tmp_path):
    """The body exited cleanly and left a child running in its own group."""
    from brr.loom.runtime import loom
    child_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys\n"
        "child = subprocess.Popen(['/bin/sleep', '300'])\n"
        "open(sys.argv[1], 'w').write(str(child.pid))\n"
        "sys.exit(0)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script, str(child_file)],
                            start_new_session=True)
    child = None
    try:
        assert proc.wait(timeout=10) == 0
        child = _read_pid(child_file)
        assert not _gone(child), f"child {child} did not survive its parent"
        code = loom._collect_exit(loom.Body("0001-body", "work", 1, proc))
        assert code == 0
        assert _wait(lambda: _gone(child)), f"backgrounded child {child} outlived its exited body"
    finally:
        if child is not None:
            _kill(child)


def test_collect_exit_spares_a_resumed_paused_call_but_not_an_orphan(tmp_path):
    """A paused call resumed in the background survives the body's own exit.

    The room's ``.resumed.json`` written by ``resume_pids`` names the call; the
    rest of the body's group is still ended and written down.
    """
    from brr.loom.runtime import loom
    home = Home(tmp_path / "home", install="0001")
    strand = "0001-resumed"
    port = home.root / "rooms" / strand / "port"
    port.mkdir(parents=True)
    orphan_file, resumed_file = tmp_path / "orphan.pid", tmp_path / "resumed.pid"
    script = (
        "import subprocess, sys\n"
        "orphan = subprocess.Popen(['/bin/sleep', '300'])\n"
        "resumed = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
        "open(sys.argv[1], 'w').write(str(orphan.pid))\n"
        "open(sys.argv[2], 'w').write(str(resumed.pid))\n"
        "sys.exit(0)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script, str(orphan_file), str(resumed_file)],
                            start_new_session=True)
    orphan = resumed = None
    try:
        assert proc.wait(timeout=10) == 0
        orphan, resumed = _read_pid(orphan_file), _read_pid(resumed_file)
        assert not _gone(orphan) and not _gone(resumed)
        now = time.time()
        pause.write_paused_record(port, [{
            "pid": resumed, "argv": "python -c time.sleep(300)", "started_at": _started(resumed),
            "stopped_at": now, "resumes_at": now + 600, "output": str(tmp_path / "resumed.out"),
            "pgid": proc.pid, "sid": proc.pid, "groups": [proc.pid], "sessions": [proc.pid],
        }])
        resumed_records = pause.resume_pids(port)
        assert [item["pid"] for item in resumed_records] == [resumed]
        assert not pause.read_paused_record(port)
        code = loom._collect_exit(loom.Body(strand, "work", 1, proc), home=home)
        assert code == 0
        assert _wait(lambda: _gone(orphan)), f"orphan {orphan} outlived its exited body"
        time.sleep(0.2)
        assert not _gone(resumed), f"resumed call {resumed} was ended with the body's group"
        facts = [f for f in read_facts(home) if f.kind == "process.ended"]
        assert [f.data["pid"] for f in facts] == [orphan]
        assert facts[0].data["path"] == "exit" and facts[0].data["strand"] == strand
        assert [item["pid"] for item in pause.read_resumed_record(port)] == [resumed]
    finally:
        for pid in (orphan, resumed):
            if pid is not None:
                _kill(pid)


_RUNNING_TREE = """
import os, sys, time
os.setsid()
leader_file, child_file = sys.argv[1], sys.argv[2]
open(leader_file, 'w').write(str(os.getpid()))
child = os.fork()
if child == 0:
    open(child_file, 'w').write(str(os.getpid()))
    os.execv("/bin/sleep", ["sleep", "300"])
time.sleep(300)
"""


def test_reaping_a_room_ends_a_running_tree_in_its_dead_body_session(tmp_path, monkeypatch):
    """A body exited without ending its group; its room is still reaped."""
    from brr.loom.runtime.selfrepo import init_self, room as clone_room
    from datetime import timedelta
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-tree"
    write_thread(home.root, "work",
                 "---\nid: work\nstatus: open\ntense: plan\n---\n# work", "quit-now", wait="0")
    append(home, Fact(kind="lease", by="router:0001", id=f"lease:{strand}",
                      data=dict(thread="work", strand=strand, gen=1)))
    room = clone_room(home.root, strand).parent
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    append(home, Fact(kind="released", by="loom:0001", id=f"released:{strand}:1", at=old,
                      data=dict(thread="work", strand=strand, gen=1, why="done", install="0001")))
    append(home, Fact(kind="port.drained", by="loom:0001", id=f"port.drained:{strand}:1",
                      data=dict(thread="work", strand=strand, gen=1)))
    leader_file, child_file = tmp_path / "leader.pid", tmp_path / "child.pid"
    proc = _spawn(_RUNNING_TREE, str(leader_file), str(child_file))
    child = None
    try:
        leader = _read_pid(leader_file)
        lstart = _lstart(leader)
        child = _read_pid(child_file)
        _begin(home, strand, leader, lstart)
        assert not _gone(child) and os.getsid(child) == leader
        os.kill(leader, signal.SIGKILL)
        proc.wait(timeout=30)
        _exit(home, strand, at=time.time())
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert _wait(lambda: _gone(child)), f"running child {child} outlived its reaped room's session"
    finally:
        _kill(proc.pid)
        if child is not None:
            _kill(child)


def _reapable_room(home: Home, strand: str, thread: str = "work") -> Path:
    from datetime import timedelta
    from brr.loom.runtime.selfrepo import room as clone_room
    write_thread(home.root, thread,
                 f"---\nid: {thread}\nstatus: open\ntense: plan\n---\n# {thread}", "quit-now", wait="0")
    append(home, Fact(kind="lease", by="router:0001", id=f"lease:{strand}",
                      data=dict(thread=thread, strand=strand, gen=1)))
    room = clone_room(home.root, strand).parent
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    append(home, Fact(kind="released", by="loom:0001", id=f"released:{strand}:1", at=old,
                      data=dict(thread=thread, strand=strand, gen=1, why="done", install="0001")))
    append(home, Fact(kind="port.drained", by="loom:0001", id=f"port.drained:{strand}:1",
                      data=dict(thread=thread, strand=strand, gen=1)))
    return room


def _live_tree(tmp_path: Path):
    leader_file, child_file = tmp_path / "leader.pid", tmp_path / "child.pid"
    proc = _spawn(_RUNNING_TREE, str(leader_file), str(child_file))
    leader = _read_pid(leader_file)
    child = _read_pid(child_file)
    return proc, leader, child


def _stop_tree(proc: subprocess.Popen, child: int | None) -> None:
    _kill(proc.pid)
    if child is not None:
        _kill(child)
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def test_reap_spares_a_live_setsid_process_named_by_a_dead_room_with_another_lstart(
        tmp_path, monkeypatch):
    """A dead room's old pid is now a live process with a different lstart."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-dead"
    room = _reapable_room(home, strand)
    proc, leader, child = _live_tree(tmp_path)
    try:
        _begin(home, strand, leader, "Mon Jan  1 00:00:00 2001")
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert not _gone(leader) and not _gone(child)
    finally:
        _stop_tree(proc, child)


def test_reap_spares_a_live_setsid_process_when_ps_fails(tmp_path, monkeypatch):
    """ps times out: an unreadable lstart must not read as the pid being gone."""
    from brr.loom.runtime import loom
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-dead"
    room = _reapable_room(home, strand)
    proc, leader, child = _live_tree(tmp_path)
    try:
        _begin(home, strand, leader, "Mon Jan  1 00:00:00 2001")
        monkeypatch.setattr(loom, "_ps_field", lambda *args, **kwargs: None)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert not _gone(leader) and not _gone(child)
    finally:
        _stop_tree(proc, child)


def test_reap_spares_a_live_body_with_empty_recorded_lstart_named_by_a_dead_room(
        tmp_path, monkeypatch):
    """The live body's own lstart was unreadable at start (""); ps fails again now."""
    from brr.loom.runtime import loom
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _reapable_room(home, "0001-dead")
    proc, leader, child = _live_tree(tmp_path)
    try:
        append(home, Fact(kind="body.started", by="loom:0001", id="body.started:0001-live:1",
                          data={"strand": "0001-live", "gen": 1, "pid": leader, "shell": "fake",
                                "core": "test", "readme": "x", "lstart": ""}))
        _begin(home, "0001-dead", leader, "Mon Jan  1 00:00:00 2001")
        monkeypatch.setattr(loom, "_ps_field", lambda *args, **kwargs: None)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert not _gone(leader) and not _gone(child)
    finally:
        _stop_tree(proc, child)


def _exit(home: Home, strand: str, at: float, code: int = 0) -> None:
    """The fact the loom writes when it collects a body (``body.exited``)."""
    when = datetime.fromtimestamp(at, timezone.utc).isoformat()
    append(home, Fact(
        kind="body.exited", by="loom:0001", id=f"body.exited:{strand}:1", at=when,
        data={"strand": strand, "gen": 1, "code": code}))


def _dead_body_tree(tmp_path: Path):
    """A setsid leader and its child; the leader is killed and the child keeps sid=pgid=leader."""
    proc, leader, child = _live_tree(tmp_path)
    lstart = _lstart(leader)
    os.kill(leader, signal.SIGKILL)
    proc.wait(timeout=30)
    assert not _gone(child) and os.getsid(child) == leader and os.getpgid(child) == leader
    return proc, leader, child, lstart


def test_reap_spares_a_reused_group_whose_member_started_after_the_bodys_end(tmp_path, monkeypatch):
    """(d) The gone body pid names a group whose member started after that body's exit fact."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-reused"
    room = _reapable_room(home, strand)
    proc, leader, child, lstart = _dead_body_tree(tmp_path)
    try:
        _begin(home, strand, leader, lstart)
        _exit(home, strand, at=_started(child) - 5)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert not _gone(child), f"member {child} of a reused pid's session was ended"
    finally:
        _stop_tree(proc, child)


def test_reap_ends_a_gone_bodys_member_that_started_before_its_end(tmp_path, monkeypatch):
    """(e) The orphan that started before the body's recorded end is still ended, and written down."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-orphan"
    room = _reapable_room(home, strand)
    proc, leader, child, lstart = _dead_body_tree(tmp_path)
    try:
        _begin(home, strand, leader, lstart)
        end = time.time()
        assert _started(child) <= end
        _exit(home, strand, at=end)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        assert _wait(lambda: _gone(child)), f"orphan {child} survived its body's reap"
        [fact] = [f for f in read_facts(home)
                  if f.kind == "process.ended" and f.data.get("pid") == child]
        assert fact.by == "loom:0001"
        assert fact.data["path"] == "reap" and fact.data["strand"] == strand
        assert fact.data["stopped"] is False
        assert "sleep" in fact.data["command"]
        assert isinstance(fact.data["age"], int) and fact.data["age"] >= 0
    finally:
        _stop_tree(proc, child)


@pytest.mark.parametrize("spare", [True, False])
def test_reap_bounds_a_gone_bodys_group_by_the_rooms_port_mtime(tmp_path, monkeypatch, spare):
    """Without a body.exited fact the room's port mtime is the recorded end."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-port"
    room = _reapable_room(home, strand)
    (room / "port").mkdir()
    proc, leader, child, lstart = _dead_body_tree(tmp_path)
    try:
        _begin(home, strand, leader, lstart)
        started = _started(child)
        stamp = started - 5 if spare else started + 5
        os.utime(room / "port", (stamp, stamp))
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not room.exists(), room
        if spare:
            assert not _gone(child), f"member {child} started after the port mtime was ended"
        else:
            assert _wait(lambda: _gone(child)), f"member {child} started before the port mtime survived"
    finally:
        _stop_tree(proc, child)


def _paused_gone_leader(tmp_path: Path, home: Home, strand: str):
    """A room whose pause record names a gone leader of a live member tree."""
    room = _reapable_room(home, strand)
    (room / "port").mkdir(exist_ok=True)
    proc, leader, child = _live_tree(tmp_path)
    os.kill(leader, signal.SIGKILL)
    proc.wait(timeout=30)
    assert not _gone(child) and os.getsid(child) == leader and os.getpgid(child) == leader
    _record(room / "port", leader, time.time())
    return room, proc, leader, child


def test_reap_spares_a_pause_records_gone_leader_group_after_the_rooms_end(tmp_path, monkeypatch):
    """A pause-record group whose leader is gone is bounded by the room's last body.exited.

    The member started after that end: the gone leader's number was reused.
    """
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-paused-reused"
    room, proc, leader, child = _paused_gone_leader(tmp_path, home, strand)
    try:
        _exit(home, strand, at=_started(child) - 5)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._remove(room, "room", strand, facts=read_facts(home))
        assert not room.exists(), room
        assert not _gone(child), f"member {child} of a pause record's gone leader was ended"
    finally:
        _stop_tree(proc, child)


def test_reap_ends_a_pause_records_gone_leader_member_started_before_the_rooms_end(
        tmp_path, monkeypatch):
    """The same pause record with a member that started before the room's last body.exited."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-paused-orphan"
    room, proc, leader, child = _paused_gone_leader(tmp_path, home, strand)
    try:
        end = time.time()
        assert _started(child) <= end
        _exit(home, strand, at=end)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._remove(room, "room", strand, facts=read_facts(home))
        assert not room.exists(), room
        assert _wait(lambda: _gone(child)), f"member {child} of a pause record's gone leader survived"
        [fact] = [f for f in read_facts(home)
                  if f.kind == "process.ended" and f.data.get("pid") == child]
        assert fact.by == "loom:0001"
        assert fact.data["path"] == "reap" and fact.data["strand"] == strand
        assert fact.data["stopped"] is False
        assert "sleep" in fact.data["command"]
    finally:
        _stop_tree(proc, child)


@pytest.mark.parametrize("spare", [True, False])
def test_reap_bounds_a_pause_records_gone_leader_by_the_rooms_port_mtime(
        tmp_path, monkeypatch, spare):
    """Without a body.exited fact the room's port mtime bounds a pause record's gone leader."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-paused-port"
    room, proc, leader, child = _paused_gone_leader(tmp_path, home, strand)
    try:
        started = _started(child)
        stamp = started - 5 if spare else started + 5
        os.utime(room / "port", (stamp, stamp))
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._remove(room, "room", strand, facts=read_facts(home))
        assert not room.exists(), room
        if spare:
            assert not _gone(child), f"member {child} started after the port mtime was ended"
        else:
            assert _wait(lambda: _gone(child)), f"member {child} started before the port mtime survived"
    finally:
        _stop_tree(proc, child)


def test_reap_spares_a_pause_records_gone_leader_member_with_no_recorded_end(tmp_path, monkeypatch):
    """With no body.exited fact and no readable port mtime nothing is taken."""
    from brr.loom.runtime.selfrepo import init_self
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    monkeypatch.setattr(reap, "_port_mtime", lambda room: None)
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-paused-nobound"
    room, proc, leader, child = _paused_gone_leader(tmp_path, home, strand)
    try:
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._remove(room, "room", strand, facts=read_facts(home))
        assert not room.exists(), room
        assert not _gone(child), f"member {child} was ended with no recorded end"
    finally:
        _stop_tree(proc, child)


def test_collect_exit_records_each_process_it_ends(tmp_path):
    """Every process the loom ends at a body's exit gets a process.ended fact."""
    from brr.loom.runtime import loom
    home = Home(tmp_path / "home", install="0001")
    child_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys\n"
        "child = subprocess.Popen(['/bin/sleep', '300'])\n"
        "open(sys.argv[1], 'w').write(str(child.pid))\n"
        "sys.exit(0)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script, str(child_file)],
                            start_new_session=True)
    child = None
    try:
        assert proc.wait(timeout=10) == 0
        child = _read_pid(child_file)
        code = loom._collect_exit(loom.Body("0001-body", "work", 1, proc), home=home)
        assert code == 0
        assert _wait(lambda: _gone(child))
        [fact] = [f for f in read_facts(home) if f.kind == "process.ended"]
        assert fact.by == "loom:0001"
        data = fact.data
        assert data["pid"] == child and data["path"] == "exit"
        assert data["strand"] == "0001-body" and data["stopped"] is False
        assert "sleep" in data["command"]
        assert isinstance(data["age"], int) and data["age"] >= 0
    finally:
        if child is not None:
            _kill(child)


def test_collect_exit_records_a_timed_out_body_and_its_group(tmp_path):
    """The timeout branch kills a still-running body's group and writes each one down."""
    from brr.loom.runtime import loom
    home = Home(tmp_path / "home", install="0001")
    child_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen(['/bin/sleep', '300'])\n"
        "open(sys.argv[1], 'w').write(str(child.pid))\n"
        "time.sleep(300)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script, str(child_file)],
                            start_new_session=True)
    child = None
    try:
        child = _read_pid(child_file)
        code = loom._collect_exit(loom.Body("0001-body", "work", 1, proc), home=home)
        assert code != 0
        facts = {f.data["pid"]: f.data for f in read_facts(home) if f.kind == "process.ended"}
        assert {proc.pid, child} <= set(facts)
        assert all(d["path"] == "timeout" and d["strand"] == "0001-body" for d in facts.values())
        assert _wait(lambda: _gone(child))
    finally:
        if child is not None:
            _kill(child)
        _kill(proc.pid)


def test_end_group_records_each_process_it_ends(tmp_path):
    """``_end_group`` is the body's exit path; every member it ends gets one fact."""
    from brr.loom.runtime import loom
    home = Home(tmp_path / "home", install="0001")
    leader_file, child_file = tmp_path / "leader.pid", tmp_path / "child.pid"
    proc = _spawn(_RUNNING_TREE, str(leader_file), str(child_file))
    child = None
    try:
        leader = _read_pid(leader_file)
        child = _read_pid(child_file)
        os.kill(child, signal.SIGSTOP)
        assert _wait(lambda: _stat(child) == "T")
        loom._end_group(leader, home=home, strand="0001-sig", path="timeout")
        assert _wait(lambda: _gone(leader) and _gone(child))
        facts = {f.data["pid"]: f.data for f in read_facts(home) if f.kind == "process.ended"}
        assert {leader, child} <= set(facts)
        assert all(d["path"] == "timeout" and d["strand"] == "0001-sig" for d in facts.values())
        assert facts[child]["stopped"] is True and facts[leader]["stopped"] is False
        assert isinstance(facts[child]["age"], int) and facts[child]["age"] >= 0
    finally:
        _stop_tree(proc, child)


def test_end_group_an_empty_group_calls_no_ps(tmp_path, monkeypatch):
    """A clean exit whose group is already empty costs neither ps."""
    from brr.loom.runtime import loom
    home = Home(tmp_path / "home", install="0001")
    done = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    assert done.wait(timeout=10) == 0
    calls: list[str] = []
    monkeypatch.setattr(pause, "list_all_processes", lambda: calls.append("list_all_processes") or [])
    monkeypatch.setattr(pause, "stopped_processes", lambda: calls.append("stopped_processes") or [])
    loom._end_group(done.pid, home=home, strand="0001-sig", path="exit")
    assert calls == []
    assert [f for f in read_facts(home) if f.kind == "process.ended"] == []


def test_process_ended_facts_are_capped_at_fifty_a_pass(tmp_path):
    from brr.loom.runtime import ended
    home = Home(tmp_path / "home", install="0001")
    rows = [{"pid": 100 + n, "command": "/bin/sleep 300", "age": 4,
             "path": "reap", "strand": "0001-cap", "stopped": False} for n in range(60)]
    assert ended.CAP == 50
    assert ended.write(home, rows) == 50
    assert len([f for f in read_facts(home) if f.kind == "process.ended"]) == 50
    assert ended.write(home, rows, budget=0) == 0
