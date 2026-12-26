"""The loom tells an opener once when its child rests while the opener is owed words.

Through the loom's own tick with fake bodies: the opener parks on letter:any; the child
writes only a note (or nothing) and parks; the opener is started with the notice.
"""
from __future__ import annotations

import json

from brr.loom.runtime.ledger import inject_letter, read_facts
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.selfrepo import init_self
from _step import Loom, kill_bodies, wait_until, write_thread
from test_lifecycle import bodies


def _home(tmp_path):
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "opener", "Opener", "opener", wait="0")
    write_thread(
        root,
        "child",
        "---\nid: child\nstatus: open\ntense: plan\nopened-by: thread:opener\n---\n# Child\n",
        "child",
        wait="0",
    )
    return root


def _bodies(root, *, child_action: str, condition: str):
    seen = root / "opener-started"
    marker = root / "opener-noticed"
    child_done = root / "child-done"
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
seen, marker, done = Path({str(seen)!r}), Path({str(marker)!r}), Path({str(child_done)!r})
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args, "--room", str(ctx.room)],
                          capture_output=True, text=True, env=ctx.env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
if own == "opener":
    for letter in ctx.owed():
        if letter.id.startswith("loom/rest-"):
            atomic_write(marker, letter.body)
            ctx.send("thread:opener", note="seen notice", re=letter.id)
        elif not seen.exists():
            seen.write_text("1")
            wish = verb("wish", "new", "--line", "hear from child", "--say", letter.id)
            verb("wish", wish, "--read", "waiting: the child's report", "--wait", "letter:any")
            ctx.send("thread:child", "go", cite=letter.id)
            ctx.send("thread:opener", note="dispatched", re=letter.id)
        else:
            ctx.send("thread:opener", note="read", re=letter.id)
elif own == "child":
    for letter in ctx.owed():
        action = {child_action!r}
        if action == "note":
            ctx.send("thread:child", note="the report as a note", re=letter.id)
        elif action == "letter":
            ctx.send("thread:opener", "the report as a letter", re=letter.id)
        else:
            ctx.send("thread:child", note="seen", re=letter.id)
        wish = verb("wish", "new", "--line", "child work", "--say", letter.id)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", {condition!r})
        atomic_write(done, "1")
while True:
    view = ctx.jack("stop")
    if view.kind == "block" and view.letters:
        for letter in view.letters:
            ctx.send("thread:" + own, note="seen", re=letter.id)
        continue
    break
''')
    return marker, child_done


def _run(root, loom):
    inject_letter(root, to="thread:opener", body="start the child")
    loom.start()


def test_a_child_that_writes_only_a_note_and_parks_wakes_the_opener_once(tmp_path):
    root = _home(tmp_path)
    marker, done = _bodies(root, child_action="note", condition="pr:hugimuni-labs/brnrd#1")
    loom = Loom(root)
    _run(root, loom)
    try:
        wait_until(marker.exists, 20, loom.dump)
        assert "child" in marker.read_text() and "came to rest" in marker.read_text()
        facts = read_facts(loom.home)
        notices = [f for f in facts if f.id.startswith("loom/rest-")]
        assert len(notices) == 1 and notices[0].data["to"] == "thread:opener"
        body = notices[0].data["body"]
        assert "waiting: the merge" in body
        assert "pr:hugimuni-labs/brnrd#1" in body
        assert "the report as a note" in body
        writers = sender_threads(facts)
        starts = [f for f in facts if f.kind == "body.started"
                  and writers.get(str(f.data.get("strand"))) == "opener"]
        assert len(starts) >= 2
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_a_child_that_answers_by_letter_then_parks_gets_no_notice(tmp_path):
    root = _home(tmp_path)
    marker, done = _bodies(root, child_action="letter", condition="pr:hugimuni-labs/brnrd#2")
    loom = Loom(root)
    _run(root, loom)
    try:
        wait_until(done.exists, 20, loom.dump)
        wait_until(lambda: any(f.kind == "attempt.ended" and f.data.get("thread") == "child"
                               for f in loom.facts()), 20, loom.dump)
        assert not marker.exists()
        assert not [f for f in read_facts(loom.home) if f.id.startswith("loom/rest-")]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_a_child_that_parks_on_ci_gets_no_notice(tmp_path):
    root = _home(tmp_path)
    marker, done = _bodies(root, child_action="note", condition="ci:hugimuni-labs/brnrd@abcdef1234")
    loom = Loom(root)
    _run(root, loom)
    try:
        wait_until(done.exists, 20, loom.dump)
        wait_until(lambda: any(f.kind == "attempt.ended" and f.data.get("thread") == "child"
                               for f in loom.facts()), 20, loom.dump)
        assert not marker.exists()
        assert not [f for f in read_facts(loom.home) if f.id.startswith("loom/rest-")]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_an_opener_woken_between_park_and_rest_is_still_told_once(tmp_path):
    """Parks outlive wakes: a woken opener that rests without re-parking still hears of the rest."""
    root = _home(tmp_path)
    parked = root / "opener-parked"
    rested = root / "opener-rested"
    done = root / "child-done"
    marker = root / "opener-noticed"
    bodies(root, f'''import subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
parked, rested, done, marker = map(Path, {[str(parked), str(rested), str(done), str(marker)]!r})
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args, "--room", str(ctx.room)],
                          capture_output=True, text=True, env=ctx.env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
if own == "opener":
    for letter in ctx.owed():
        if letter.id.startswith("loom/rest-"):
            atomic_write(marker, letter.body)
            ctx.send("thread:opener", note="seen notice", re=letter.id)
        elif not parked.exists():
            wish = verb("wish", "new", "--line", "hear from child", "--say", letter.id)
            verb("wish", wish, "--read", "waiting: the child's report", "--wait", "letter:any")
            ctx.send("thread:child", "go", cite=letter.id)
            ctx.send("thread:opener", note="dispatched", re=letter.id)
            atomic_write(parked, wish)
        else:
            ctx.send("thread:opener", note="unrelated read", re=letter.id)
            atomic_write(rested, "1")
    ctx.jack("stop")
elif own == "child":
    for letter in ctx.owed():
        while not rested.exists():
            time.sleep(0.05)
        ctx.send("thread:child", note="the report as a note", re=letter.id)
        wish = verb("wish", "new", "--line", "child work", "--say", letter.id)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", "pr:hugimuni-labs/brnrd#3")
        atomic_write(done, "1")
    ctx.jack("stop")
''')
    inject_letter(root, to="thread:opener", body="start the child")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(parked.exists, 20, loom.dump)
        inject_letter(root, to="thread:opener", body="an unrelated letter")
        wait_until(rested.exists, 20, loom.dump)
        wait_until(done.exists, 20, loom.dump)
        wait_until(marker.exists, 20, loom.dump)
        facts = read_facts(loom.home)
        notices = [f for f in facts if f.id.startswith("loom/rest-")]
        assert len(notices) == 1 and notices[0].data["to"] == "thread:opener"
        body = notices[0].data["body"]
        assert "child" in body and "came to rest" in body
        assert "waiting: the merge" in body
        writers = sender_threads(facts)
        starts = [f for f in facts if f.kind == "body.started"
                  and writers.get(str(f.data.get("strand"))) == "opener"]
        assert len(starts) >= 3
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_a_second_brief_and_a_second_rest_with_the_same_park_words_is_told_again(tmp_path):
    """One notice per rest per owed letter: a second brief earns a second notice."""
    root = _home(tmp_path)
    wish_file = root / "child-wish"
    count_file = root / "child-rests"
    first = root / "notice-1"
    second = root / "notice-2"
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
wish_file, count_file, first, second = map(Path, {[str(wish_file), str(count_file), str(first), str(second)]!r})
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args, "--room", str(ctx.room)],
                          capture_output=True, text=True, env=ctx.env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
if own == "opener":
    for letter in ctx.owed():
        if letter.id.startswith("loom/rest-"):
            if not first.exists():
                atomic_write(first, letter.body)
                ctx.send("thread:child", "second brief", cite=letter.id)
            else:
                atomic_write(second, letter.body)
            ctx.send("thread:opener", note="seen notice", re=letter.id)
        else:
            wish = verb("wish", "new", "--line", "hear from child", "--say", letter.id)
            verb("wish", wish, "--read", "waiting: the child's report", "--wait", "letter:any")
            ctx.send("thread:child", "first brief", cite=letter.id)
            ctx.send("thread:opener", note="dispatched", re=letter.id)
    ctx.jack("stop")
elif own == "child":
    for letter in ctx.owed():
        ctx.send("thread:child", note="the report as a note", re=letter.id)
        if wish_file.exists():
            wish = wish_file.read_text().strip()
        else:
            wish = verb("wish", "new", "--line", "child work", "--say", letter.id)
            atomic_write(wish_file, wish)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", "pr:hugimuni-labs/brnrd#1")
        n = int(count_file.read_text()) if count_file.exists() else 0
        atomic_write(count_file, str(n + 1))
    ctx.jack("stop")
''')
    inject_letter(root, to="thread:opener", body="start the child")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(first.exists, 30, loom.dump)
        wait_until(second.exists, 30, loom.dump)
        facts = read_facts(loom.home)
        notices = [f for f in facts if f.id.startswith("loom/rest-")]
        assert len(notices) == 2
        assert notices[0].id != notices[1].id
        assert all(f.data["to"] == "thread:opener" for f in notices)
        assert "waiting: the merge" in notices[0].data["body"]
        assert "waiting: the merge" in notices[1].data["body"]
        assert count_file.read_text().strip() == "2"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_an_old_rest_or_a_settled_child_gets_no_notice_and_a_fresh_rest_gets_one(tmp_path):
    """Only rests within the last day count, and a settled thread is never owed words."""
    from datetime import datetime, timedelta, timezone

    from brr.daemon2.facts import Fact
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import append

    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "opener", "Opener", "opener", wait="0")
    for name in ("old", "settled", "fresh"):
        write_thread(
            root, name,
            f"---\nid: {name}\nstatus: open\ntense: plan\nopened-by: thread:opener\n---\n# {name}\n",
            name, wait="0",
        )
    home = Home(root)
    now = datetime.now(timezone.utc)
    two_days = (now - timedelta(days=2)).isoformat()
    an_hour = (now - timedelta(hours=1)).isoformat()
    append(home, Fact(kind="attempt.ended", by="loom:test", at=two_days,
                      id="attempt.ended:old:1",
                      data={"strand": "s-aaaa-old", "gen": 1, "thread": "old",
                            "cause": "idle", "code": 0}))
    append(home, Fact(kind="wish", by="loom:test", at=two_days, id="w-old1",
                      data={"wish": "w-old1", "from": "resident", "thread": "old",
                            "line": "child work", "says": []}))
    append(home, Fact(kind="thread.closed", by="loom:test", at=an_hour,
                      id="thread.closed:settled:1", data={"thread": "settled"}))
    append(home, Fact(kind="attempt.ended", by="loom:test", at=an_hour,
                      id="attempt.ended:settled:1",
                      data={"strand": "s-aaaa-settled", "gen": 1, "thread": "settled",
                            "cause": "settled", "code": 0}))
    append(home, Fact(kind="wish", by="loom:test", at=an_hour, id="w-settled1",
                      data={"wish": "w-settled1", "from": "resident", "thread": "settled",
                            "line": "child work", "says": []}))
    parked = root / "opener-parked"
    marker = root / "opener-noticed"
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
parked, marker = Path({str(parked)!r}), Path({str(marker)!r})
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args, "--room", str(ctx.room)],
                          capture_output=True, text=True, env=ctx.env)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
if own == "opener":
    for letter in ctx.owed():
        if letter.id.startswith("loom/rest-"):
            atomic_write(marker, letter.body)
            ctx.send("thread:opener", note="seen notice", re=letter.id)
        else:
            wish = verb("wish", "new", "--line", "hear from child", "--say", letter.id)
            verb("wish", wish, "--read", "waiting: the child's report", "--wait", "letter:any")
            ctx.send("thread:opener", note="parked", re=letter.id)
            atomic_write(parked, wish)
elif own == "fresh":
    for letter in ctx.owed():
        ctx.send("thread:fresh", note="the report as a note", re=letter.id)
        wish = verb("wish", "new", "--line", "child work", "--say", letter.id)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", "pr:hugimuni-labs/brnrd#1")
ctx.jack("stop")
''')
    inject_letter(root, to="thread:opener", body="park and rest")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(parked.exists, 20, loom.dump)

        def opener_rested():
            facts = loom.facts()
            writers = sender_threads(facts)
            return any(f.kind == "attempt.ended"
                       and writers.get(str(f.data.get("strand"))) == "opener" for f in facts)

        wait_until(opener_rested, 20, loom.dump)
        inject_letter(root, to="thread:fresh", body="go")
        wait_until(marker.exists, 20, loom.dump)
        facts = read_facts(loom.home)
        notices = [f for f in facts if f.id.startswith("loom/rest-")]
        assert len(notices) == 1 and notices[0].data["to"] == "thread:opener"
        body = notices[0].data["body"]
        assert "Thread fresh, opened by you" in body
        assert "Thread old" not in body and "Thread settled" not in body
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors
