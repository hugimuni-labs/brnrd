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
