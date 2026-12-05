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
