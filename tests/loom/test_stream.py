"""A body sees a stream: lines that touch its thread, shown once at its next boundary, waking nobody."""

import fcntl
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone

from brr.daemon2.facts import Fact
from brr.loom.runtime import senses, stream, waits
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import render_boundary

from _step import wait_until
from test_wishes import command, heard, ledger, view  # noqa: F401 (fixture)


@contextmanager
def alive(room):
    """A body holds the flock on ``room/.body`` while it runs (``loom.body_alive``)."""
    path = room / ".body"
    path.touch()
    fd = os.open(path, os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def test_a_line_goes_only_to_a_live_holder_and_is_read_once(ledger):
    home, seat = ledger
    facts = read_facts(home)
    assert not stream.say(home, facts, "work", "wait w-x", "then(…) 1/2: ci is green")
    with alive(seat):
        assert stream.say(home, facts, "work", "wait w-x", "then(…) 1/2: ci is green")
        assert not stream.say(home, facts, "nobody-holds-this", "wait w-y", "x")
    lines, mark = stream.unread(seat, {})
    assert len(lines) == 1 and lines[0].endswith("wait w-x        then(…) 1/2: ci is green")
    assert stream.unread(seat, mark) == ([], mark)


def test_many_unread_lines_are_counted_and_a_cut_stream_reads_from_the_top(tmp_path):
    room = tmp_path / "room"
    path = stream.path_of(room)
    path.parent.mkdir(parents=True)
    path.write_text("".join(stream.line("sense x", f"line {n}") + "\n" for n in range(20)))
    lines, mark = stream.unread(room, {})
    assert lines[0].startswith("(8 earlier stream lines") and lines[-1].endswith("line 19")
    path.write_text(stream.line("sense x", "after the cut") + "\n")
    lines, _ = stream.unread(room, mark)
    assert lines == [lines[0]] and lines[0].endswith("after the cut")


def test_the_jack_shows_unread_lines_at_the_next_post_and_not_again(tmp_path):
    room = tmp_path / "rooms" / "s-ab12-aaaaaa"
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    (room / "port" / "in" / "boundary.md").write_text(render_boundary("s-ab12-aaaaaa", 1, "ta", [], set(), {}))
    execute("start", room, "{}")
    assert execute("post", room, "{}") == ""
    stream.path_of(room).write_text(stream.line("sense deploy", "exited 1: 2 failed", "fyi") + "\n")
    said = json.loads(execute("post", room, "{}"))["hookSpecificOutput"]["additionalContext"]
    assert "stream:\n" in said and "sense deploy" in said and "exited 1: 2 failed   · fyi" in said
    assert execute("post", room, "{}") == ""


def test_a_then_wait_streams_each_step_and_its_end_is_still_a_notice(ledger):
    home, seat = ledger
    wish = heard(home, seat, "Land the pair")
    repo = "hugimuni-labs/brnrd"
    command(home, seat, "wish", wish, "--read", "waiting: main, then the PR",
            "--wait", f"then(ci:{repo}@abc1234, pr:{repo}#2419)")
    read = view(home, wish).reads[-1]
    ci = waits.want_leaf(f"ci:{repo}@abc1234", read["at"])
    now = datetime.now(timezone.utc)
    with alive(seat):
        waits.observe_waits(home, read_facts(home), True, {}, now)
        assert stream.unread(seat, {})[0] == []
        waits.observe_waits(home, read_facts(home), True, {ci: {"state": "green"}}, now)
        lines, mark = stream.unread(seat, {})
        assert len(lines) == 1 and f"then(…) 1/2: ci:{repo}@abc1234 is green" in lines[0]
        # The same step on the next pass is not news again.
        waits.observe_waits(home, read_facts(home), True, {ci: {"state": "green"}}, now)
        assert stream.unread(seat, mark)[0] == []
        before = {f.id for f in read_facts(home)}
        merged = {ci: {"state": "green"}, f"pr:{repo}#2419": {"state": "merged", "at": "t", "url": "u"}}
        waits.observe_waits(home, read_facts(home), True, merged, now)
        [notice] = [f for f in read_facts(home) if f.id not in before and f.kind == "letter"]
        assert "then(…) came true, 2/2" in notice.data["body"]


def test_what_a_sense_hears_reaches_the_body_that_is_present(ledger):
    home, seat = ledger
    heard(home, seat, "Watch the build")
    senses._HEARD.pop(str(home.root), None)
    with alive(seat):
        senses.observe(home, read_facts(home))  # the first pass takes the count
        append(home, Fact(kind="sense", by="strand:" + seat.name, id="sense:old-1", data={
            "sense": "work/build", "thread": "work", "command": "true", "every": 0, "for": 0,
            "lines": None, "pid": 0, "install": home.install_id(), "log": ""}))
        for n, line in enumerate(("step 1 of 2", "step 2 of 2"), 1):
            append(home, Fact(kind="sense.said", by="loom:aaaa", id=f"sense.said:sense:old-1#{n}",
                              data={"sense": "work/build", "run": "sense:old-1", "line": line, "code": 0}))
        append(home, Fact(kind="sense.exited", by="loom:aaaa", id="sense.exited:sense:old-1", data={
            "sense": "work/build", "run": "sense:old-1", "code": 0, "last": "step 2 of 2", "why": "exited"}))
        senses.observe(home, read_facts(home))
    lines, _ = stream.unread(seat, {})
    assert [line.split("  ", 1)[1].split("   ·")[0].strip() for line in lines] == [
        "sense build     step 1 of 2", "sense build     step 2 of 2", "sense build     exited 0: step 2 of 2"]
