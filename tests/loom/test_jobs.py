"""Detached jobs run across body teardown and wake the thread on exit or death."""

import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from brr.loom.runtime import loom
from _step import wait_until
from test_waits import told
from test_wishes import command, heard, ledger, view  # noqa: F401 (fixture)


WORK = """
import sys
import time
from pathlib import Path

print("job started", flush=True)
for _ in range(600):
    if Path(sys.argv[1]).exists():
        sys.exit(7)
    time.sleep(0.1)
sys.exit(1)
"""


def receipt(home, wish):
    wait = view(home, wish).reads[-1]["wait"]
    marker = Path(wait["on"].removeprefix("file:"))
    return wait["job"]["pid"], marker, marker.with_name("output.log")


def stop_job(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def test_job_survives_the_looms_body_teardown(ledger, tmp_path):
    home, seat = ledger
    wish = heard(home, seat, "Render the film")
    release = tmp_path / "release"
    adapter = tmp_path / "run"
    adapter.with_name("jack").write_text("hooks\n")
    cli = [sys.executable, "-m", "brr.loom.runtime"]
    adapter.write_text(
        "#!/bin/sh\nset -e\n"
        + shlex.join([*cli, "job", "--wish", wish, "--name", "render", "--",
                     sys.executable, "-c", WORK, str(release)])
        + "\nexec sleep 60\n"
    )
    adapter.chmod(0o755)
    (seat / "port").mkdir(exist_ok=True)
    proc, output = loom._spawn(seat, [str(adapter)], "fake", "work")
    strand = seat.name
    body = loom.Body(strand, "work", 1, proc, output)
    context = SimpleNamespace(bodies={strand: body}, room=seat, values={},
                              o=loom.Observation(strand, gen=1, alive=True, closed=False, gauge="ok", now=0),
                              c=SimpleNamespace(pid=proc.pid))
    pid = None
    try:
        wait_until(lambda: view(home, wish).reads or proc.poll() is not None, 10,
                   lambda: (seat / "port/body.log").read_text())
        assert proc.poll() is None, (seat / "port/body.log").read_text()
        pid, marker, log = receipt(home, wish)
        wait_until(lambda: "job started" in log.read_text(), 10, "job did not start")
        assert told(home) == []
        # The loom signals the body's entire group and collects the body.
        loom._hand_signal(context, None, None)
        loom._hand_collect(context, None, None)
        assert not loom.body_alive(seat)
        assert context.values["code"] in {-signal.SIGTERM, -signal.SIGKILL}
        assert os.getsid(pid) == pid
        assert not marker.exists()
        release.touch()
        wait_until(marker.exists, 10, "job did not finish after body teardown")
        assert marker.read_text() == "7\n"
        [letter] = told(home)
        assert letter.data["to"] == "thread:work"
        assert "(7)" in letter.data["body"]
    finally:
        if proc.poll() is None:
            loom._end_group(proc.pid)
        if strand in context.bodies:
            loom._hand_collect(context, None, None)
        if pid is not None:
            stop_job(pid)


def test_killed_job_writes_an_exit_marker_and_wakes_its_thread(ledger, tmp_path):
    home, seat = ledger
    wish = heard(home, seat, "Render the film")
    command(home, seat, "job", "--wish", wish, "--", sys.executable, "-c", WORK,
            str(tmp_path / "release"))
    pid, marker, log = receipt(home, wish)
    try:
        wait_until(lambda: "job started" in log.read_text(), 10, "job did not start")
        assert told(home) == []
        os.kill(pid, signal.SIGKILL)

        def launcher_dead():
            state = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True,
            ).stdout.strip()
            return not state or state.startswith("Z")

        wait_until(launcher_dead, 10, "launcher did not die")
        assert told(home) == []
        assert not marker.exists()
        stop_job(pid)

        # Observe through the same file-wait pass as the loom tick.
        letters = []

        def woke():
            letters.extend(told(home))
            return letters

        wait_until(woke, 10, "no wake letter for a dead job")
        [letter] = letters
        assert letter.data["to"] == "thread:work"
        assert "job died without an exit code" in letter.data["body"]
        assert marker.read_text() == "125 job died without an exit code\n"
        assert told(home) == []
    finally:
        stop_job(pid)


def _release_room(home, seat):
    from datetime import datetime, timedelta, timezone
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    strand = seat.name
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    append(home, Fact(kind="released", by="loom:aaaa", id=f"released:{strand}:1", at=old,
                      data=dict(thread="work", strand=strand, gen=1, why="done", install="aaaa")))
    append(home, Fact(kind="port.drained", by="loom:aaaa", id=f"port.drained:{strand}:1",
                      data=dict(thread="work", strand=strand, gen=1)))


def _running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_reap_spares_a_job_whose_wait_is_open(ledger, tmp_path, monkeypatch):
    from brr.loom.runtime import reap
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home, seat = ledger
    wish = heard(home, seat, "Render the film")
    release = tmp_path / "release"
    command(home, seat, "job", "--wish", wish, "--name", "render", "--",
            sys.executable, "-c", WORK, str(release))
    pid, marker, log = receipt(home, wish)
    try:
        wait_until(lambda: "job started" in log.read_text(), 10, "job did not start")
        _release_room(home, seat)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not seat.exists(), "the room was not reaped"
        assert _running(pid), "a job with an open wait was ended by the reap"
        assert not marker.exists()
    finally:
        stop_job(pid)


def test_reap_ends_a_job_with_no_open_wait(ledger, tmp_path, monkeypatch):
    from brr.loom.runtime import reap
    monkeypatch.setattr(reap, "floor", lambda path: (1 << 62, 1))
    home, seat = ledger
    wish = heard(home, seat, "Render the film")
    release = tmp_path / "release"
    command(home, seat, "job", "--wish", wish, "--name", "render", "--",
            sys.executable, "-c", WORK, str(release))
    pid, marker, log = receipt(home, wish)
    try:
        wait_until(lambda: "job started" in log.read_text(), 10, "job did not start")
        command(home, seat, "wish", wish, "--read", "no longer waiting on the job")
        _release_room(home, seat)
        reaper = reap.Reaper(home, lambda *_: None)
        reaper._pass()
        assert reaper.failing is None, reaper.failing
        assert not seat.exists(), "the room was not reaped"
        wait_until(lambda: not _running(pid), 10, "job survived the reap with no open wait")
    finally:
        stop_job(pid)
