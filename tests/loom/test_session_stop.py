"""A body cannot stop while processes it started still run in its own session."""

import json
import os
import re
import signal
import subprocess
import sys

from brr.loom.runtime.port import render_boundary
from brr.pause import list_all_processes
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

mode, root, room, wish, out, shell = sys.argv[1:7]
room, out = Path(room), Path(out)
lock = (room / ".body").open("a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
home = Home(Path(root))
append(home, Fact(kind="body.started", by=f"loom:{home.install_id()}", data={
    "strand": room.name, "gen": 1, "shell": shell, "core": "fake", "readme": "",
    "pid": os.getpid(), "lstart": _ps_field(os.getpid(), "lstart") or ""}))
env = {k: v for k, v in os.environ.items()
       if k not in ("BRNRD_BODY_JACK", "BRNRD_BODY_SHELL", "BRNRD_ROOM")}
env["BRNRD_THREAD"] = "work"
env["BRNRD_ROOM"] = str(room)


def jack_stop():
    proc = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "jack", "--event", "stop", "--room", str(room)],
        input="{}", capture_output=True, text=True, env=env, cwd=room, timeout=60)
    return proc.stdout


if mode in ("leave", "twice"):
    child = subprocess.Popen(["sleep", "600"])
    (out.parent / "sleep.pid").write_text(str(child.pid))
elif mode == "orphan":
    started = subprocess.run(
        ["/bin/sh", "-c", "sleep 600 >/dev/null 2>&1 & echo $!"],
        start_new_session=True, env=env, cwd=str(room), capture_output=True, text=True, timeout=20)
    (out.parent / "sleep.pid").write_text(started.stdout.strip())
elif mode == "probe":
    # A hook of this body starts the loom's fuel probe and exits before it answers.
    script, pid_file = out.parent / "usage", out.parent / "sleep.pid"
    script.write_text(f"#!/bin/sh\necho $$ > '{pid_file}.new'\nmv '{pid_file}.new' '{pid_file}'\nexec sleep 600\n")
    script.chmod(0o755)
    subprocess.run([sys.executable, "-c", f"""
import os, threading, time
from pathlib import Path
from brr.loom.runtime import usage
gauge = Path({str(home.root)!r}) / "loom/usage/fake.json"
threading.Thread(target=usage._refresh, args=(gauge, Path({str(script)!r})), daemon=True).start()
while not Path({str(pid_file)!r}).exists():
    time.sleep(0.02)
os._exit(0)
"""], env=env, cwd=str(room), timeout=20)
elif mode == "sense":
    runner = subprocess.Popen(["sleep", "600"], start_new_session=True, env=env, cwd=str(room))
    (out.parent / "sleep.pid").write_text(str(runner.pid))
    append(home, Fact(kind="sense", by="strand:" + room.name, id="sense:test-fake", data={
        "sense": "work/fake", "thread": "work", "command": "sleep 600", "every": 0,
        "for": 0, "lines": None, "pid": runner.pid, "install": home.install_id(),
        "log": str(out.parent / "sense.log")}))
    time.sleep(0.2)
elif mode == "helper":
    # argv[0] names the helper; /bin/sh stays alive running sleep (the `: ` keeps
    # the shell from exec'ing the final command and taking another name).
    helper = subprocess.Popen([sys.argv[7], "-c", "sleep 600; :"], executable="/bin/sh",
                              env=env, cwd=room)
    (out.parent / "helper.pid").write_text(str(helper.pid))
    sleeper = subprocess.Popen(["sleep", "600"], env=env, cwd=room)
    (out.parent / "sleep.pid").write_text(str(sleeper.pid))
elif mode == "caffeinate":
    # argv[0] is "caffeinate" while /bin/sh runs the sleep, so ps shows the same
    # command text a real caffeinate does.
    host_timer = subprocess.Popen(["caffeinate", "-c", "sleep 600; :", "-i", "-t", "600"],
                                  executable="/bin/sh", env=env, cwd=room)
    (out.parent / "host-caffeinate.pid").write_text(str(host_timer.pid))
    launcher = ("import subprocess; p = subprocess.Popen("
                "['caffeinate', '-c', 'sleep 600; :', '-i', '-t', '300'], executable='/bin/sh',"
                " stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL);"
                " print(p.pid)")
    started = subprocess.run([sys.executable, "-c", launcher], env=env, cwd=room,
                             capture_output=True, text=True, timeout=20)
    (out.parent / "short-caffeinate.pid").write_text(started.stdout.strip())
    sleeper = subprocess.Popen(["sleep", "600"], env=env, cwd=room)
    (out.parent / "sleep.pid").write_text(str(sleeper.pid))
    time.sleep(0.3)
elif mode == "run":
    started = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "run", "--room", str(room),
         "--name", "keep", "--", "sleep", "600"],
        capture_output=True, text=True, env=env, cwd=room, timeout=60)
    assert started.returncode == 0, started.stderr + started.stdout
    pid = int(next(line.split(":", 1)[1] for line in started.stdout.splitlines()
                   if line.startswith("pid:")))
    (out.parent / "run.pid").write_text(str(pid))
    time.sleep(0.2)
if mode == "twice":
    first = jack_stop()
    time.sleep(1.2)
    out.write_text(json.dumps({"first": first, "second": jack_stop()}))
else:
    text = jack_stop()
    if mode == "helper":
        (out.parent / "alive.txt").write_text(json.dumps([helper.poll(), sleeper.poll()]))
    out.write_text(text)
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


def _run(tmp_path, home, seat, mode, wish="", shell="fake", extra=()):
    script = tmp_path / "body.py"
    script.write_text(BODY)
    out, done, err = tmp_path / "out.txt", tmp_path / "done", tmp_path / "err.log"
    env = {k: v for k, v in os.environ.items()
           if k not in ("BRNRD_BODY_JACK", "BRNRD_BODY_SHELL", "BRNRD_ROOM")}
    env["BRNRD_THREAD"] = "work"
    with err.open("wb") as log:
        proc = subprocess.Popen(
            [sys.executable, str(script), mode, str(home.root), str(seat), wish, str(out), shell, *extra],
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
        keep = re.search(r"keep one as a run[^:]*: `([^`]+)`", reason)
        assert end and end.group(1) == f"kill {sleep_pid}", reason
        assert keep and keep.group(1) == f"kill {sleep_pid} && brnrd runtime run -- sleep 600", reason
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


def test_a_stop_is_refused_for_an_orphan_left_by_a_tool_shell_of_its_own_session(ledger, tmp_path):  # noqa: F811
    """The real Claude shape: an own-session tool shell starts `sleep 600 &` and exits."""
    home, seat, wish = _setup(ledger)
    text = _run(tmp_path, home, seat, "orphan", wish)
    held = json.loads(text)
    orphan = int((tmp_path / "sleep.pid").read_text())
    try:
        assert _alive(orphan), "the tool shell's background sleep did not outlive it"
        row = next(p for p in list_all_processes() if p.pid == orphan)
        assert row.ppid == 1, "the orphan is reparented to init"
        sid = os.getsid(orphan)
        assert sid != orphan and not _alive(sid), "its session leader is gone"
        assert held["decision"] == "block", text
        reason = held["reason"]
        assert f"pid {orphan}" in reason and "sleep 600" in reason
        end = re.search(r"end them all: `([^`]+)`", reason)
        keep = re.search(r"keep one as a run[^:]*: `([^`]+)`", reason)
        assert end and end.group(1) == f"kill {orphan}", reason
        assert keep and keep.group(1) == f"kill {orphan} && brnrd runtime run -- sleep 600", reason
        ran = subprocess.run(f"kill {orphan}", shell=True, capture_output=True, text=True)
        assert ran.returncode == 0, ran.stderr
        wait_until(lambda: not _alive(orphan), 10, "the printed kill left the orphan running")
    finally:
        if _alive(orphan):
            try:
                os.kill(orphan, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_the_looms_fuel_probe_left_by_a_hook_does_not_refuse_the_stop(ledger, tmp_path):  # noqa: F811
    # It carried the room in its environment, so the stop was held on it now and then with nothing to clear.
    home, seat, wish = _setup(ledger)
    text = _run(tmp_path, home, seat, "probe", wish)
    probe = int((tmp_path / "sleep.pid").read_text())
    try:
        row = next(p for p in list_all_processes() if p.pid == probe)
        assert row.ppid == 1, "the hook that started it is gone"
        assert "still running" not in text, text
    finally:
        os.kill(probe, signal.SIGKILL)


def test_a_recorded_sense_does_not_refuse_the_stop(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    runner = None
    try:
        text = _run(tmp_path, home, seat, "sense", wish)
        runner = int((tmp_path / "sleep.pid").read_text())
        assert os.getsid(runner) == runner
        assert "still running in this body's session" not in text and "Rest held on" not in text, text
    finally:
        if runner is not None:
            try:
                os.killpg(runner, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_a_declared_harness_helper_is_not_listed_while_an_undeclared_sleep_is(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    helper_bin = tmp_path / "codex-code-mode-host"
    helper = sleeper = None
    try:
        text = _run(tmp_path, home, seat, "helper", wish, shell="codex", extra=(str(helper_bin),))
        helper = int((tmp_path / "helper.pid").read_text())
        sleeper = int((tmp_path / "sleep.pid").read_text())
        assert json.loads((tmp_path / "alive.txt").read_text()) == [None, None], \
            "both children were running when the stop was asked"
        held = json.loads(text)
        assert held["decision"] == "block", text
        reason = held["reason"]
        assert f"pid {sleeper}" in reason and "sleep 600" in reason
        assert f"pid {helper}" not in reason and "codex-code-mode-host" not in reason, reason
        end = re.search(r"end them all: `([^`]+)`", reason)
        assert end and end.group(1) == f"kill {sleeper}", reason
    finally:
        for pid in (helper, sleeper):
            if pid and _alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def test_the_hosts_caffeinate_timers_are_not_listed_while_a_body_command_is(ledger, tmp_path):  # noqa: F811
    home, seat, wish = _setup(ledger)
    host = short = sleeper = None
    try:
        text = _run(tmp_path, home, seat, "caffeinate", wish)
        host = int((tmp_path / "host-caffeinate.pid").read_text())
        short = int((tmp_path / "short-caffeinate.pid").read_text())
        sleeper = int((tmp_path / "sleep.pid").read_text())
        held = json.loads(text)
        assert held["decision"] == "block", text
        reason = held["reason"]
        assert f"pid {sleeper}" in reason and "sleep 600" in reason
        assert f"pid {host}" not in reason and f"pid {short}" not in reason, reason
        assert "caffeinate" not in reason, reason
        end = re.search(r"end them all: `([^`]+)`", reason)
        assert end and end.group(1) == f"kill {sleeper}", reason
    finally:
        for pid in (host, short, sleeper):
            if pid and _alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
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


def test_a_declared_run_does_not_refuse_the_stop(ledger, tmp_path):  # noqa: F811
    """A run in flight is a declared run, not a leftover of the body to kill."""
    home, seat, wish = _setup(ledger)
    run_pid = None
    try:
        text = _run(tmp_path, home, seat, "run", wish)
        run_pid = int((tmp_path / "run.pid").read_text())
        assert os.getsid(run_pid) == run_pid, "a run runs in its own session"
        assert _alive(run_pid), "the run was ended by the stop"
        assert "still running in this body's session" not in text, text
    finally:
        if run_pid is not None:
            try:
                os.killpg(run_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
