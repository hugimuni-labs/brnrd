"""A body cannot stop while processes it started still run in its own session."""

import json
import os
import re
import signal
import subprocess
import sys

from brr.loom.runtime.port import render_boundary
from test_wishes import heard, ledger  # noqa: F401  (fixture)

from _step import wait_until

BODY = r'''
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from brr.loom.runtime.loom import _ps_field

mode, root, room, wish, out = sys.argv[1:6]
room, out = Path(room), Path(out)
lock = (room / ".body").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
home = Home(Path(root))
append(home, Fact(kind="body.started", by=f"loom:{home.install_id()}", data={
    "strand": room.name, "gen": 1, "shell": "fake", "core": "fake", "readme": "",
    "pid": os.getpid(), "lstart": _ps_field(os.getpid(), "lstart") or ""}))
env = {k: v for k, v in os.environ.items()
       if k not in ("BRNRD_BODY_JACK", "BRNRD_BODY_SHELL", "BRNRD_ROOM")}
env["BRNRD_THREAD"] = "work"


def jack_stop():
    proc = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "jack", "--event", "stop", "--room", str(room)],
        input="{}", capture_output=True, text=True, env=env, cwd=room, timeout=60)
    return proc.stdout


if mode in ("leave", "twice"):
    child = subprocess.Popen(["sleep", "600"])
    (out.parent / "sleep.pid").write_text(str(child.pid))
elif mode == "job":
    started = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "job", "--room", str(room),
         "--wish", wish, "--name", "keep", "--", "sleep", "600"],
        capture_output=True, text=True, env=env, cwd=room, timeout=60)
    assert started.returncode == 0, started.stderr + started.stdout
    job = int(next(line.split(":", 1)[1] for line in started.stdout.splitlines()
                   if line.startswith("pid:")))
    (out.parent / "job.pid").write_text(str(job))
    time.sleep(0.2)
if mode == "twice":
    first = jack_stop()
    time.sleep(1.2)
    out.write_text(json.dumps({"first": first, "second": jack_stop()}))
else:
    out.write_text(jack_stop())
(out.parent / "done").write_text("1")
'''


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _setup(ledger):  # noqa: F811
    home, seat = ledger
    for sub in ("in", "out"):
        (seat / "port" / sub).mkdir(parents=True, exist_ok=True)
    (seat / "port" / "wait").write_text("0\n")
    (seat / "port" / "in" / "boundary.md").write_text(
        render_boundary(seat.name, 1, "work", [], set(), {}))
    wish = heard(home, seat, "Keep the render")
    return home, seat, wish


def _run(tmp_path, home, seat, mode, wish=""):
    script = tmp_path / "body.py"
    script.write_text(BODY)
    out, done, err = tmp_path / "out.txt", tmp_path / "done", tmp_path / "err.log"
    env = {k: v for k, v in os.environ.items()
           if k not in ("BRNRD_BODY_JACK", "BRNRD_BODY_SHELL", "BRNRD_ROOM")}
    env["BRNRD_THREAD"] = "work"
    with err.open("wb") as log:
        proc = subprocess.Popen(
            [sys.executable, str(script), mode, str(home.root), str(seat), wish, str(out)],
            env=env, cwd=seat, start_new_session=True, stderr=log)
    try:
        wait_until(done.exists, 45, lambda: err.read_text() if err.exists() else "body produced nothing")
    finally:
        proc.wait(timeout=10)
    return out.read_text()


def test_a_stop_is_refused_while_a_child_still_runs_in_the_bodys_session(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    text = _run(tmp_path, home, seat, "leave", wish)
    held = json.loads(text)
    assert held["decision"] == "block"
    reason = held["reason"]
    sleep_pid = int((tmp_path / "sleep.pid").read_text())
    try:
        assert f"pid {sleep_pid}" in reason and "sleep 600" in reason
        end = re.search(r"end them all: `([^`]+)`", reason)
        keep = re.search(r"keep one as a job[^:]*: `([^`]+)`", reason)
        assert end and end.group(1) == f"kill {sleep_pid}", reason
        assert keep and keep.group(1) == f"kill {sleep_pid} && brnrd runtime job --wish {wish} -- sleep 600", reason
        # The end command is paste-ready: it ends the process as printed.
        ran = subprocess.run(f"kill {sleep_pid}", shell=True, capture_output=True, text=True)
        assert ran.returncode == 0, ran.stderr
        wait_until(lambda: not _alive(sleep_pid), 10, "the printed kill left the sleep running")
    finally:
        if _alive(sleep_pid):
            try:
                os.kill(sleep_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_a_second_stop_with_no_call_between_is_not_a_new_miss_when_the_age_moves(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    try:
        text = _run(tmp_path, home, seat, "twice", wish)
    finally:
        sleep_pid = int((tmp_path / "sleep.pid").read_text())
        if _alive(sleep_pid):
            try:
                os.kill(sleep_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    pair = json.loads(text)
    assert "Rest held on" in pair["first"] and "still running in this body's session" in pair["first"]
    assert "Rest held on" not in pair["second"] or "still running in this body's session" not in pair["second"]


def test_a_clean_session_stops_as_before(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    text = _run(tmp_path, home, seat, "clean", wish)
    assert "still running in this body's session" not in text and "Rest held on" not in text, text


def test_a_declared_job_does_not_refuse_the_stop(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    job = None
    try:
        text = _run(tmp_path, home, seat, "job", wish)
        job = int((tmp_path / "job.pid").read_text())
        assert os.getsid(job) == job, "a job runs in its own session"
        assert _alive(job), "the job was ended by the stop"
        assert "still running in this body's session" not in text and "Rest held on" not in text, text
    finally:
        if job is not None:
            try:
                os.killpg(job, signal.SIGKILL)
            except ProcessLookupError:
                pass
