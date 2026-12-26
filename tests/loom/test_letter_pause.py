"""A letter landing mid-call pauses the body's tool call; resume lets it finish (4538)."""

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

from brr import pause
from brr.loom.runtime import pausing
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import inject_letter

from _step import Loom, wait_until, write_thread
from test_lifecycle import bodies


def _stat(pid):
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def test_letter_mid_call_pauses_it_and_resume_finishes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started, go, finish = (root / name for name in ("seen.json", "started", "go", "finish"))
    work = root / "work.py"
    work.write_text(f'''import time
from pathlib import Path
n = 0
while not Path({str(finish)!r}).exists():
    print("tick", n, flush=True)
    n += 1
    time.sleep(0.05)
print("finished", flush=True)
''')
    # Claude Code's shape: the call is a wrapper shell it waits on, output in a
    # task file it unlinks when the call ends, the end reported as a failure.
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
time.sleep(0.2)  # lstart's second would read this call as begun before the boundary
out = ctx.room / "task.output"
with out.open("w") as handle:
    call = subprocess.Popen(["/bin/sh", "-c", f": fake-tool-wrapper; {{sys.executable}} {str(work)!r}; echo done"],
                            stdout=handle, stderr=handle)
ctx.handoff({str(started)!r}, "1")
code = call.wait()
out.unlink()
view = ctx.jack("post", {{"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "error": "Exit code 1"}})
for letter in view.letters:
    ctx.send(f"thread:{{own}}", note="read", re=letter.id)
paused = json.loads((ctx.room / "port/.paused.json").read_text())
ctx.handoff({str(seen)!r}, json.dumps({{"code": code, "raw": view.raw, "paused": paused,
    "letters": [letter.body for letter in view.letters]}}))
while not Path({str(go)!r}).exists():
    time.sleep(0.05)
resumed = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "resume"], capture_output=True, text=True)
ctx.handoff({str(go)!r}, resumed.stdout)
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="run the long check")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        time.sleep(0.3)
        inject_letter(root, to="thread:work", body="stop: wrong branch")
        wait_until(seen.exists, 15, loom.dump)
        got = json.loads(seen.read_text())
        [record] = got["paused"]
        pid, kept = record["pid"], record["output"]
        assert "work.py" in record["argv"] and kept.endswith(f"/port/paused/{pid}.out")
        assert _stat(pid).startswith("T")
        before = open(kept).read()
        time.sleep(0.3)
        assert open(kept).read() == before and before.startswith("tick 0\n")
        go.write_text("")
        wait_until(lambda: go.read_text(), 10, loom.dump)
        finish.write_text("")
        wait_until(lambda: open(kept).read().endswith("finished\n"), 10, loom.dump)
    finally:
        finish.write_text("")
        loom.halt()
    assert not loom.errors
    # The call returned at once, its wrapper killed; the work was not.
    assert got["code"] == -9
    context = json.loads(got["raw"])["hookSpecificOutput"]
    assert context["hookEventName"] == "PostToolUseFailure"
    assert context["additionalContext"].partition(chr(10))[2].startswith(f"paused: {record['argv'].split()[0].rsplit('/', 1)[-1]} ")
    assert kept in context["additionalContext"]
    assert "re-park" not in context["additionalContext"], "a real job is not a poll loop"
    assert got["letters"] == ["stop: wrong branch"]
    assert go.read_text().startswith("resume: ")
    assert len(open(kept).read().splitlines()) > len(before.splitlines())


def test_a_resumed_call_outlives_the_body_that_resumed_it(tmp_path, monkeypatch):
    """Resume lets a paused call finish in the background: the body's own exit
    must not take it down with the body's process group.

    The body exits on its own before ``finish`` exists, and the test waits for
    the recorded ``body.exited`` (the group end has run by then) before writing
    it, so the race the old test kept losing is decided the same way each time.
    """
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started, go, finish = (root / name for name in ("seen.json", "started", "go", "finish"))
    work = root / "work.py"
    work.write_text(f'''import time
from pathlib import Path
n = 0
while not Path({str(finish)!r}).exists():
    print("tick", n, flush=True)
    n += 1
    time.sleep(0.05)
print("finished", flush=True)
''')
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
time.sleep(0.2)  # lstart's second would read this call as begun before the boundary
out = ctx.room / "task.output"
with out.open("w") as handle:
    call = subprocess.Popen(["/bin/sh", "-c", f": fake-tool-wrapper; {{sys.executable}} {str(work)!r}; echo done"],
                            stdout=handle, stderr=handle)
ctx.handoff({str(started)!r}, "1")
code = call.wait()
out.unlink()
view = ctx.jack("post", {{"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "error": "Exit code 1"}})
for letter in view.letters:
    ctx.send(f"thread:{{own}}", note="read", re=letter.id)
paused = json.loads((ctx.room / "port/.paused.json").read_text())
ctx.handoff({str(seen)!r}, json.dumps({{"code": code, "raw": view.raw, "paused": paused,
    "letters": [letter.body for letter in view.letters]}}))
while not Path({str(go)!r}).exists():
    time.sleep(0.05)
resumed = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "resume"], capture_output=True, text=True)
ctx.handoff({str(go)!r}, resumed.stdout)
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="run the long check")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        time.sleep(0.3)
        inject_letter(root, to="thread:work", body="stop: wrong branch")
        wait_until(seen.exists, 15, loom.dump)
        got = json.loads(seen.read_text())
        [record] = got["paused"]
        pid, kept = record["pid"], record["output"]
        assert "work.py" in record["argv"] and kept.endswith(f"/port/paused/{pid}.out")
        assert _stat(pid).startswith("T")
        go.write_text("")
        wait_until(lambda: go.read_text(), 10, loom.dump)
        assert go.read_text().startswith("resume: ")
        wait_until(lambda: any(f.kind == "body.exited" for f in loom.facts()), 10, loom.dump)
        assert not any(f.kind == "body.exited" and f.data.get("code") != 0 for f in loom.facts())
        finish.write_text("")
        wait_until(lambda: open(kept).read().endswith("finished\n"), 10, loom.dump)
    finally:
        finish.write_text("")
        loom.halt()
    assert not loom.errors
    assert len(open(kept).read().splitlines()) > 2


def test_a_paused_sleep_loop_is_told_to_re_park_as_a_typed_wait(tmp_path, monkeypatch):
    """A body polling CI in a shell loop learns the loom's rest from the pause itself."""
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started, finish = (root / name for name in ("seen.json", "started", "finish"))
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
time.sleep(0.2)
call = subprocess.Popen(["/bin/sh", "-c", ": fake-tool-wrapper; /bin/sh -c 'until [ -e {finish} ]; do sleep 0.05; done'"])
ctx.handoff({str(started)!r}, "1")
call.wait()
view = ctx.jack("post", {{"hook_event_name": "PostToolUseFailure", "tool_name": "Bash", "error": "Exit code 1"}})
for letter in view.letters:
    ctx.send(f"thread:{{own}}", note="read", re=letter.id)
subprocess.run([sys.executable, "-m", "brr.loom.runtime", "drop"], capture_output=True, text=True)
ctx.handoff({str(seen)!r}, view.raw)
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="watch CI")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        time.sleep(0.3)
        inject_letter(root, to="thread:work", body="any news?")
        wait_until(seen.exists, 15, loom.dump)
    finally:
        finish.write_text("")
        loom.halt()
    assert not loom.errors
    said = json.loads(seen.read_text())["hookSpecificOutput"]["additionalContext"]
    assert said.partition(chr(10))[2].startswith("paused: sh ") and "sleep or poll loop" in said
    assert "hand the wait to the loom: `brnrd runtime run -- <cmd>`" in said
    assert 'brnrd runtime wish <w-id> --read "waiting: <what>" --wait <condition>' in said


def test_call_begun_before_the_last_boundary_is_left_running(tmp_path, monkeypatch):
    """A background task returned at once; the boundary after it is the body's, and so is the letter."""
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started = root / "seen.json", root / "started"
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
call = subprocess.Popen(["/bin/sh", "-c", ": fake-tool-wrapper; sleep 30; echo done"])
time.sleep(1.1)
while ctx.jack("post").letters:
    time.sleep(0.03)
ctx.handoff({str(started)!r}, "1")
deadline = time.monotonic() + 15
while not (view := ctx.jack("post")).letters and time.monotonic() < deadline:
    time.sleep(1.5)  # a long generation: no boundary for a while
alive = call.poll() is None
call.kill()
ctx.handoff({str(seen)!r}, json.dumps({{"alive": alive, "letters": [letter.body for letter in view.letters],
    "paused": (ctx.room / "port/.paused.json").exists()}}))
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="start the background job")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        inject_letter(root, to="thread:work", body="how is it going?")
        wait_until(seen.exists, 20, loom.dump)
    finally:
        loom.halt()
    assert not loom.errors
    assert json.loads(seen.read_text()) == {"alive": True, "letters": ["how is it going?"], "paused": False}


def test_call_while_a_delegate_works_is_left_running(tmp_path, monkeypatch):
    """A delegate's calls are the body's children too, and its failure hook stays silent."""
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started = root / "seen.json", root / "started"
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="delegated", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
ctx.jack("post", {{"agent_id": "d1", "agent_type": "general-purpose", "tool_name": "Bash"}})
time.sleep(1.1)
call = subprocess.Popen(["/bin/sh", "-c", ": fake-tool-wrapper; sleep 30; echo done"])
ctx.handoff({str(started)!r}, "1")
time.sleep(3)
alive = call.poll() is None
call.kill()
view = ctx.jack("post")
ctx.handoff({str(seen)!r}, json.dumps({{"alive": alive, "letters": [letter.body for letter in view.letters],
    "paused": (ctx.room / "port/.paused.json").exists()}}))
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="hand it to a delegate")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        inject_letter(root, to="thread:work", body="any news?")
        wait_until(seen.exists, 20, loom.dump)
    finally:
        loom.halt()
    assert not loom.errors
    assert json.loads(seen.read_text()) == {"alive": True, "letters": ["any news?"], "paused": False}


def test_call_running_a_brnrd_verb_is_left_running(tmp_path, monkeypatch):
    """A brnrd verb takes the ledger lock: stopped, it would freeze every writer (pause-deadlock)."""
    monkeypatch.setattr(pausing, "MIN_AGE", 0.5)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="30")
    seen, started = root / "seen.json", root / "started"
    verb = root / "bin/brnrd"
    verb.parent.mkdir(parents=True)
    verb.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    verb.chmod(0o755)
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="on it", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
time.sleep(1.1)
call = subprocess.Popen(["/bin/sh", "-c", ": fake-tool-wrapper; {verb} runtime send --to channel:mine hi"])
ctx.handoff({str(started)!r}, "1")
time.sleep(3)
alive = call.poll() is None
call.kill()
view = ctx.jack("post")
ctx.handoff({str(seen)!r}, json.dumps({{"alive": alive, "letters": [letter.body for letter in view.letters],
    "paused": (ctx.room / "port/.paused.json").exists()}}))
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    (root / "loom/bodies/fake/pause").write_text("fake-tool-wrapper\n")
    inject_letter(root, to="thread:work", body="reply to him")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(started.exists, 15, loom.dump)
        inject_letter(root, to="thread:work", body="and one more thing")
        wait_until(seen.exists, 20, loom.dump)
    finally:
        loom.halt()
        subprocess.run(["pkill", "-f", str(verb)], check=False)
    assert not loom.errors
    assert json.loads(seen.read_text()) == {"alive": True, "letters": ["and one more thing"], "paused": False}


def test_paused_call_holding_the_ledger_lock_is_resumed_before_the_loom_waits(tmp_path, monkeypatch):
    """Whatever the call is, a stopped holder of the ledger lock is resumed, not waited on for CAP."""
    from brr.loom.runtime import ledger, loom
    monkeypatch.setattr(pausing, "MIN_AGE", 0)
    monkeypatch.setattr(loom, "_PAUSED", {})
    monkeypatch.setattr(ledger, "ON_CONTENDED", loom._free_ledger)
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work")
    inject_letter(root, to="thread:work", body="first")
    home = Home(root)
    port = home.room("s-test") / "port"
    port.mkdir(parents=True)
    locked, finished = tmp_path / "locked", tmp_path / "finished"
    work = tmp_path / "work.py"
    work.write_text(f'''import fcntl, time
from pathlib import Path
with open({str(home.facts_dir() / ".lock")!r}, "a+") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    Path({str(locked)!r}).write_text("1")
    time.sleep(1)
Path({str(finished)!r}).write_text("1")
''')
    since = time.time() - 1
    call = subprocess.Popen(["/bin/sh", "-c", f": fake-tool-wrapper; {sys.executable} {work}"])
    try:
        wait_until(locked.exists, 10, lambda: "")
        [record] = pausing.pause_call(port, os.getpid(), re.compile("fake-tool-wrapper"), since)
        assert _stat(record["pid"]).startswith("T")
        loom._PAUSED[port] = home
        # The loom's own write: unfixed, it waits on the stopped holder until CAP.
        writer = threading.Thread(target=inject_letter, args=(root,), kwargs={"to": "thread:work", "body": "second"},
                                  daemon=True)
        writer.start()
        writer.join(10)
        assert not writer.is_alive()
        wait_until(finished.exists, 10, lambda: "")
    finally:
        os.kill(call.pid, signal.SIGKILL) if call.poll() is None else None
        pause.resume_pids(port)
    assert "which held the ledger lock: " in (root / "loom/loom.log").read_text()
    assert not pause.read_paused_record(port) and not loom._PAUSED


def test_spool_start_resumes_paused_writer_lock_holder(tmp_path, monkeypatch):
    """The independent writer must release the same paused-call deadlock as direct append."""
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import ledger, ledger_spool, loom
    monkeypatch.setattr(pausing, "MIN_AGE", 0)
    monkeypatch.setattr(loom, "_PAUSED", {})
    monkeypatch.setattr(ledger, "ON_CONTENDED", loom._free_ledger)
    home = Home(tmp_path / "home", install="aaaa")
    lock = ledger_spool._root(home) / "writer.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    port = home.room("s-test") / "port"
    port.mkdir(parents=True)
    locked, finished = tmp_path / "locked", tmp_path / "finished"
    work = tmp_path / "holder.py"
    work.write_text(f'''import fcntl, time
from pathlib import Path
with open({str(lock)!r}, "a+") as handle:
    fcntl.flock(handle, fcntl.LOCK_EX)
    Path({str(locked)!r}).write_text("1")
    time.sleep(1)
Path({str(finished)!r}).write_text("1")
''')
    since = time.time() - 1
    call = subprocess.Popen(["/bin/sh", "-c", f": fake-tool-wrapper; {sys.executable} {work}"])
    writer = None
    try:
        wait_until(locked.exists, 10, lambda: "")
        [record] = pausing.pause_call(port, os.getpid(), re.compile("fake-tool-wrapper"), since)
        assert _stat(record["pid"]).startswith("T")
        loom._PAUSED[port] = home
        writer = ledger_spool.Writer(home).start(wait=True)
        wait_until(finished.exists, 10, lambda: str(writer.error))
        stored = ledger.append(home, Fact(kind="note", by="loom:aaaa", id="after-resume"))
        assert stored.hlc is not None
        assert stored in ledger.read_facts(home)
        assert writer.error is None
        assert not pause.read_paused_record(port) and not loom._PAUSED
    finally:
        if writer is not None:
            writer.close()
        if call.poll() is None:
            call.kill()
        pause.resume_pids(port)
    assert "which held the ledger lock: " in (home.root / "loom/loom.log").read_text()
