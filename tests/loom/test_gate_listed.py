"""A run's gate holder is not a process the stop offers to kill.

The holder is started the way ``brnrd runtime run`` starts it, with real
processes. ``running.section`` reads the live process list. Nothing here
stands in for ``ps``.
"""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append
from brr.loom.runtime.runs import in_flight
from brr.pause import list_all_processes, process_gone
from test_wishes import ledger  # noqa: F401  (fixture)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _end(pid: int, group: bool = False) -> None:
    if not pid or not _alive(pid):
        return
    try:
        if group:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _row(pid: int):
    return next((proc for proc in list_all_processes() if proc.pid == pid), None)


def _reparented(pid: int, timeout: float = 10):
    """The live process once init has adopted it, which is the stop's orphan shape."""
    deadline = time.time() + timeout
    row = None
    while time.time() < deadline:
        row = _row(pid)
        if row is not None and row.ppid == 1 and _alive(pid):
            return row
        time.sleep(0.05)
    raise AssertionError(f"pid {pid} was not reparented to init; last {row}")


def _env(seat: Path, gate: Path) -> dict:
    drop = {"BRNRD_BODY_JACK", "BRNRD_BODY_SHELL", "BRNRD_ROOM", "BRNRD_GATE_HELD"}
    env = {key: value for key, value in os.environ.items() if key not in drop}
    env["BRNRD_ROOM"] = str(seat)
    env["BRNRD_THREAD"] = "work"
    env["BRNRD_GATE_DIR"] = str(gate)
    return env


_BODY = r'''
import fcntl
import os
import sys
import time
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from brr.loom.runtime.loom import _ps_field
from brr.loom.runtime.running import section

root, room, ready, go, out = sys.argv[1:6]
room = Path(room)
lock = (room / ".body").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
home = Home(Path(root))
append(home, Fact(kind="body.started", by=f"loom:{home.install_id()}", data={
    "strand": room.name, "gen": 1, "shell": "fake", "core": "fake", "readme": "",
    "pid": os.getpid(), "lstart": _ps_field(os.getpid(), "lstart") or ""}))
Path(ready).write_text(str(os.getpid()))
while not Path(go).exists():
    time.sleep(0.02)
Path(out).write_text(section(room, room.name, 1))
'''


def _serve(home, seat, tmp_path):
    """A live body in its own session. It renders the section itself, as the stop hook does.

    The caller's own process is not the body. ``members`` walks from the caller up to the
    body and, finding none, would follow the chain through init and list nothing."""
    script = tmp_path / "body.py"
    script.write_text(_BODY)
    ready, go, out = tmp_path / "body.ready", tmp_path / "body.go", tmp_path / "body.out"
    err = tmp_path / "body.err"
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[2] / "src")
    env["PYTHONPATH"] = src if not env.get("PYTHONPATH") else src + os.pathsep + env["PYTHONPATH"]
    log = err.open("wb")
    proc = subprocess.Popen(
        [sys.executable, str(script), str(home.root), str(seat), str(ready), str(go), str(out)],
        start_new_session=True, cwd=seat, env=env, stderr=log)
    deadline = time.time() + 20
    while time.time() < deadline and not ready.exists():
        if proc.poll() is not None:
            break
        time.sleep(0.02)
    log.close()
    assert ready.exists(), err.read_text() if err.exists() else "the body never recorded itself"
    return proc, go, out, err


def _section(go: Path, out: Path, err: Path, proc, timeout: float = 20) -> str:
    go.write_text("1")
    deadline = time.time() + timeout
    while time.time() < deadline and not out.exists():
        if proc.poll() is not None:
            break
        time.sleep(0.02)
    assert out.exists(), err.read_text() if err.exists() else "the body never rendered the section"
    return out.read_text()


def _orphan(seat: Path, env: dict, line: str) -> int:
    """A process the shell backgrounded and then left, with the room in its environment."""
    started = subprocess.run(
        ["/bin/sh", "-c", line], start_new_session=True, env=env, cwd=seat,
        capture_output=True, text=True, timeout=20)
    assert started.returncode == 0, started.stderr
    return int(started.stdout.strip())


def _record(gate: Path, holder: int, watched: int) -> None:
    """The slot record the holder writes: who holds the slot, and which pid it watches."""
    gate.mkdir(parents=True, exist_ok=True)
    (gate / "slot-0.json").write_text(json.dumps({
        "label": "sleep from the test", "pid": watched, "holder": holder, "since": time.time(),
    }))


def _show(row, text: str) -> str:
    return (f"holder {row.pid} ppid {row.ppid} sid {os.getsid(row.pid)}\n"
            f"command: {row.command}\nsection:\n{text or '(empty)'}")


def _heavy(tmp_path: Path) -> Path:
    """A command the default heavy list matches, so ``runtime run`` takes a slot."""
    path = tmp_path / "bin" / "pytest"
    path.parent.mkdir()
    path.write_text(f"#!{sys.executable}\nimport time\nwhile True:\n    time.sleep(30)\n")
    path.chmod(0o755)
    return path


def test_a_runs_holder_is_left_out_of_the_session(ledger, tmp_path, monkeypatch):  # noqa: F811
    """The slot holder of this body's own run is reparented to init and was listed."""
    home, seat = ledger
    gate = tmp_path / "gate"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(gate))
    work = _heavy(tmp_path)
    body, go, out, err = _serve(home, seat, tmp_path)
    run_pid = holder = None
    try:
        started = subprocess.run(
            [sys.executable, "-m", "brr.loom.runtime", "run", "--room", str(seat),
             "--name", "heavy", "--", str(work)],
            capture_output=True, text=True, env=_env(seat, gate), cwd=seat, timeout=60)
        assert started.returncode == 0, started.stderr + started.stdout
        run_pid = int(next(line.split(":", 1)[1] for line in started.stdout.splitlines()
                           if line.startswith("pid:")))
        deadline = time.time() + 20
        record = None
        while time.time() < deadline:
            found = list(gate.glob("slot-*.json"))
            if found:
                record = json.loads(found[0].read_text())
                row = _row(int(record["holder"]))
                if row is not None and row.ppid == 1:
                    break
            record = None
            time.sleep(0.05)
        log = next((line.split(":", 1)[1].strip() for line in started.stdout.splitlines()
                    if line.startswith("log:")), "")
        assert record is not None, Path(log).read_text() if log else started.stdout
        holder = int(record["holder"])
        watched = int(record["pid"])
        row = _row(holder)
        assert row is not None and row.ppid == 1, row
        assert os.getsid(holder) == holder, "the holder is its own session"
        assert watched == run_pid and _alive(watched), record
        assert in_flight(home, "work"), "the run record is what holds the stop"
        text = _section(go, out, err, body)
        assert f"pid {holder}" not in text, _show(row, text)
        assert text == "", _show(row, text)
    finally:
        _end(run_pid, group=True)
        _end(holder)
        _end(body.pid, group=True)


def test_a_stray_whose_command_says_gate_is_still_listed(ledger, tmp_path, monkeypatch):  # noqa: F811
    """Matching the word is not the test. A stray that merely says it stays listed."""
    home, seat = ledger
    gate = tmp_path / "gate"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(gate))
    body, go, out, err = _serve(home, seat, tmp_path)
    pid = None
    try:
        line = f"{sys.executable} -c 'import time; time.sleep(600)' gate >/dev/null 2>&1 & echo $!"
        pid = _orphan(seat, _env(seat, gate), line)
        row = _reparented(pid)
        assert "gate" in row.command, row.command
        text = _section(go, out, err, body)
        assert f"pid {pid}" in text, _show(row, text)
    finally:
        _end(pid)
        _end(body.pid, group=True)


def test_a_holder_watching_a_live_process_is_not_listed(ledger, tmp_path, monkeypatch):  # noqa: F811
    """The record names a sleep, not a gate. What it watches is still alive."""
    home, seat = ledger
    gate = tmp_path / "gate"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(gate))
    body, go, out, err = _serve(home, seat, tmp_path)
    holder = watched = None
    try:
        env = _env(seat, gate)
        watched = _orphan(seat, env, "sleep 600 >/dev/null 2>&1 & echo $!")
        _reparented(watched)
        holder = _orphan(seat, env, "sleep 600 >/dev/null 2>&1 & echo $!")
        row = _reparented(holder)
        assert "gate" not in row.command
        _record(gate, holder, watched)
        text = _section(go, out, err, body)
        assert f"pid {holder}" not in text, _show(row, text)
        assert f"pid {watched}" in text, text
    finally:
        _end(holder)
        _end(watched)
        _end(body.pid, group=True)


def test_a_holder_whose_watched_process_is_gone_is_listed(ledger, tmp_path, monkeypatch):  # noqa: F811
    """A lingerer of a process that was not a run is keeping a slot nothing uses."""
    home, seat = ledger
    gate = tmp_path / "gate"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(gate))
    body, go, out, err = _serve(home, seat, tmp_path)
    holder = None
    try:
        gone = subprocess.Popen(["sleep", "600"], cwd=seat)
        os.kill(gone.pid, signal.SIGKILL)
        gone.wait(timeout=5)
        assert process_gone(gone.pid)
        holder = _orphan(seat, _env(seat, gate), "sleep 600 >/dev/null 2>&1 & echo $!")
        row = _reparented(holder)
        _record(gate, holder, gone.pid)
        assert process_gone(gone.pid)
        text = _section(go, out, err, body)
        assert f"pid {holder}" in text, _show(row, text)
    finally:
        _end(holder)
        _end(body.pid, group=True)


def test_a_holder_of_a_gone_run_is_not_listed(ledger, tmp_path, monkeypatch):  # noqa: F811
    """The same lingerer, watching a run this body recorded, stays out of the section."""
    home, seat = ledger
    gate = tmp_path / "gate"
    monkeypatch.setenv("BRNRD_GATE_DIR", str(gate))
    body, go, out, err = _serve(home, seat, tmp_path)
    holder = None
    try:
        gone = subprocess.Popen(["sleep", "600"], cwd=seat)
        os.kill(gone.pid, signal.SIGKILL)
        gone.wait(timeout=5)
        assert process_gone(gone.pid)
        append(home, Fact(kind="run", by=f"strand:{seat.name}", id="run:r-gonerun01", data={
            "id": "r-gonerun01", "thread": "work", "strand": seat.name, "name": "gone",
            "command": "sleep 600", "pid": gone.pid, "install": home.install_id(),
            "log": str(tmp_path / "gone.log"), "exit": str(tmp_path / "gone.exit"),
            "started": "2026-12-26T22:50:00Z"}))
        holder = _orphan(seat, _env(seat, gate), "sleep 600 >/dev/null 2>&1 & echo $!")
        row = _reparented(holder)
        _record(gate, holder, gone.pid)
        assert process_gone(gone.pid)
        text = _section(go, out, err, body)
        assert f"pid {holder}" not in text, _show(row, text)
    finally:
        _end(holder)
        _end(body.pid, group=True)
