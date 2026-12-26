"""A fresh body of the home thread reads its goals whole; handed a carry, its first rest waits for a pick.

The replay is 2026-12-26 15:01Z: a body out of context wrote "in order: do X", the next one read that first,
with every goal folded to "unchanged, whole in goals/", and began by obeying it. The words here are invented.
"""
import json
import time
from pathlib import Path

import pytest

from _step import Loom, wait_until, write_thread
from brr.daemon2.facts import Fact
from brr.loom.runtime import cuelog, grants, jack, loom, review, selfrepo, stop_preview
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import render_boundary
from test_goal_confirm import _lease, _molt, _next_gen, _setup, _stop
from test_lifecycle import bodies
from test_never_quit import STRAND, worker  # noqa: F401
from test_wake import commit

assert Path(review.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[2])
STAKE = "Nobody eats without it. The second sentence of the stake is the one a fold drops."
NOTE = "2026-12-20 the note that a second wake used to fold away, " + "kept to its last word " * 12 + "END"
EXPECT = "ten people answer " + "and say what they paid for last time " * 4 + "FINIS"


@pytest.fixture(autouse=True)
def no_keepalive(monkeypatch):
    """A stop that holds on nothing returns at once here; the wait after it is not what these tests read."""
    monkeypatch.setattr(jack, "_poll", lambda *args, **named: "")


def _write_goal(repo, name="earning", now=NOTE):
    path = repo / "goals" / f"{name}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"---\nstatus: active\nstands: nothing yet\nnext: one paid invoice\nnow: {now}\n"
                    f"stake: {STAKE}\n---\n# {name}\n", encoding="utf-8")


def _pick(home, wish="w-aaaa", by=STRAND):
    append(home, Fact(kind="wish.pick", by=f"strand:{by}", data={"wish": wish, "why": "the shortest route"}))


def _holds(room) -> bool:
    jack._set_state(room, stop_blocks=0)  # a call was made since: the same list may hold again
    out = jack.execute("stop", room, "{}")
    return f"pick for {STRAND}:" in (json.loads(out)["reason"] if out else "")


def test_two_molts_of_the_home_seat_each_open_on_the_goals_and_not_on_the_carry(tmp_path):
    """The real path: `molt --carry` in a body, the loom's own start of the successor, twice."""
    root = tmp_path / "home"
    selfrepo.init_self(root, person="test")
    home = Home(root)
    inbox = home.main_thread()
    write_thread(root, inbox, "Letters\n\n## Now\nNext step: dig", "work", wait="0")
    _write_goal(root / "self")
    commit(root / "self", "goal")
    inject_letter(root, to=f"thread:{inbox}", body="hello")
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
letters = ctx.owed()
n = len(list(Path({str(root)!r}).glob("wake-*.md"))) + 1
wake = (ctx.room / "port/wake.md").read_text()
for letter in letters:
    ctx.send("thread:{inbox}", note="answered", re=letter.id)
if n < 3:
    carry = ctx.room / "tmp-carry.md"
    carry.write_text(f"Next: sweep the yard, round {{n}}.\\n")
    done = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "molt", "--carry", str(carry)],
                          env=ctx.env, cwd=ctx.room, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
atomic_write(Path({str(root)!r}) / f"wake-{{n}}.md", wake)
ctx.jack("stop")
''')
    running = Loom(root)
    running.start()
    try:
        wait_until((root / "wake-3.md").exists, 150, running.dump)
    finally:
        running.halt()
    assert not running.errors
    for n in (1, 2, 3):
        wake = (root / f"wake-{n}.md").read_text()
        assert wake.count(review.TITLE) == 1
        assert wake.count(review.ASK) == (n > 1), "a body booted on a letter is asked for nothing"
        # Once, whole: the note is not folded on the second wake, and Held does not repeat the goal.
        assert wake.count("goal earning: ") == wake.count(NOTE) == wake.count(STAKE) == 1
        assert "unchanged, whole in goals/" not in wake
        if n > 1:
            carry = f"Carried across{review.CANDIDATE}\nNext: sweep the yard, round {n - 1}."
            assert wake.index(NOTE) < wake.index(carry)


@pytest.mark.parametrize("act", ["pick", "attempt", "now"])
def test_the_first_rest_waits_for_a_pick_an_attempt_or_a_landed_now(worker, monkeypatch, act):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    _molt(home, 1, room)
    assert _holds(room)
    # Not a choice of this gen: a confirm, another body's pick, a link with no expectation, another body's now.
    append(home, Fact(kind="goal.confirm", by=f"strand:{STRAND}", data={
        "goal": "earning", "body": f"{STRAND}:2", "why": "waits"}))
    _pick(home, by="s-ab12-other")
    append(home, Fact(kind="wish.goal", by=f"strand:{STRAND}", data={"wish": "w-aaaa", "goal": ""}))
    _write_goal(home.root / "self", now="another body's note")
    commit(home.root / "self", "goal\n\nLoom-Strand: s-ab12-other")
    assert _holds(room)
    if act == "pick":
        _pick(home)
    elif act == "attempt":
        append(home, Fact(kind="wish.goal", by=f"strand:{STRAND}", data={
            "wish": "w-aaaa", "goal": "earning", "because": "b", "expect": "e", "by": "2030-01-01T00:00:00Z", "cost": "c"}))
    else:
        time.sleep(1.1)  # git keeps whole seconds, and the lease was written in this one
        _write_goal(home.root / "self", now="this body's choice")
        commit(home.root / "self", f"goal\n\nLoom-Strand: {STRAND}")
    assert not _holds(room)
    time.sleep(1.1 if act == "now" else 0)
    _molt(home, 2, room)
    assert _holds(room), "a new body starts over, and the last one's pick is not its own"


def test_a_body_that_rested_is_not_asked_again_when_a_letter_wakes_it_warm(worker, monkeypatch):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    _molt(home, 1, room)
    assert _holds(room)
    jack._rested(room, 0)
    assert not _holds(room)
    _molt(home, 2, room)
    assert _holds(room)


def test_a_body_booted_cold_on_a_letter_may_rest_without_a_pick(worker, monkeypatch):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    assert not _holds(room)
    _next_gen(room, home)
    assert not _holds(room)
    # A molt two gens back is not this body's: the one between has rested.
    _molt(home, 2)
    _lease(home, "inbox", 4)
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 4, "inbox", [], set(), {}))
    assert not _holds(room)


def test_no_goal_and_no_home_thread_ask_nothing(worker, monkeypatch):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    _molt(home, 1, room)
    monkeypatch.setenv("BRNRD_THREAD", "work")
    assert not _holds(room)
    monkeypatch.setenv("BRNRD_THREAD", "inbox")
    _molt(home, 2, room)
    assert _holds(room)
    for path in (home.root / "self" / "goals").glob("*.md"):
        path.write_text(path.read_text().replace("status: active", "status: paused"))
    commit(home.root / "self", "paused")
    assert not _holds(room)


def _reads(home, thread, fresh):
    return selfrepo.wake_reads(home, read_facts(home), thread, names={}, fresh=fresh)


def test_the_goals_are_whole_and_only_a_fresh_home_body_gets_them(worker, monkeypatch):  # noqa: F811
    _room, home = _setup(worker, monkeypatch)
    _write_goal(home.root / "self")
    commit(home.root / "self", "goal")
    append(home, Fact(kind="wish.goal", by="strand:s-ab12-other", id="wish.goal:long", data={
        "wish": "w-bbbb", "goal": "earning", "because": "b", "expect": EXPECT, "by": "2030-01-01T00:00:00Z", "cost": "c"}))
    for i in range(5):
        append(home, Fact(kind="wish", by="strand:s-ab12-other", id=f"w-ask{i}", data={
            "wish": f"w-ask{i}", "line": f"your word on {i}", "from": "resident", "parent": "w-bbbb",
            "thread": "inbox", "says": []}))
    fresh = _reads(home, "inbox", True)
    for said in (STAKE, NOTE, EXPECT, "by 2030-01-01", *(f"your word on {i}" for i in range(5))):
        assert said in fresh.goals, said
    assert not any(row.startswith("goal ") for row in (*fresh.goal_rows, *fresh.compact_goals))
    for thread, is_fresh in (("work", True), ("inbox", False)):
        other = _reads(home, thread, is_fresh)
        assert other.goals == ""
        assert any(row.startswith("goal earning") for row in other.goal_rows)


def test_a_pick_made_on_a_parked_wish_is_the_decision_and_its_park_the_date(worker, monkeypatch):  # noqa: F811
    """The replay is 2026-12-26 22:41Z: a wish parked on its judging date was picked, and the wake, the port
    line and the preview all said "no pick recorded"."""
    room, home = _setup(worker, monkeypatch)
    _molt(home, 1, room)
    date = "at:2099-12-29T07:00:00Z"

    def park():
        append(home, Fact(kind="wish.read", by=f"strand:{STRAND}", data={
            "wish": "w-aaaa", "reading": "waiting: the judging date", "by": "resident",
            "wait": {"on": date, "thread": "inbox"}, "thread": "inbox"}))

    def said():
        """The decision in the wake, on the port line and in the stop preview: one text."""
        facts = read_facts(home)
        held = loom._held_boundary(home, facts, loom.main_snapshot(home), "inbox")
        wake = _reads(home, "inbox", False)
        (room / "port/in/boundary.md").write_text(render_boundary(STRAND, 2, "inbox", [], set(), {}, **held))
        _source, items = stop_preview.collect(room)
        shown = [item.text for item in items if item.consequence == "recorded next move"]
        decision = held["held_next"].partition(" · then ")[0].partition(" · rest costs ")[0]
        assert decision in wake.decision and decision in wake.compact_decision
        assert len(shown) == 1 and shown[0].startswith(decision)
        return decision

    _pick(home)
    park()
    assert said() == f"no pick recorded · parked: w-aaaa waits on {date}", "a park answers the pick before it"
    _pick(home)
    day = max(f.at for f in read_facts(home) if f.kind == "wish.pick")[5:10]
    assert said() == f"picked {day} w-aaaa: the shortest route · it waits on {date}"
    assert not _holds(room), "the first rest counts it too"
    park()
    assert said() == f"no pick recorded · parked: w-aaaa waits on {date}"


@pytest.mark.parametrize("owed", [True, False])
def test_the_goals_stand_between_a_persons_words_and_the_carry(owed):
    words = grants.WORDS_TITLE + "- grant:a1 · 2611 of 2026-12-26 01:04Z\n> Make it livelier.\n"
    goals = review.section(["goal earning: next: one paid invoice · stake: bread"], molted=True)
    gone = review.framed("Molted at 01:00Z. Carried across:\nNext: sweep.\n")
    occasion = "## Current decision\nReady w-1\n" + words + goals + "## Held\nx\n## Loom\n" + gone
    _, opened = loom._wake_opening("core\n", occasion, gone, "Next: sweep.\n", "", owed=owed, hand=False)
    assert sorted(opened.splitlines()) == sorted(occasion.splitlines())
    assert opened.index(words) < opened.index(goals) < opened.index(gone) < opened.index("## Held\n")


def test_the_pick_is_a_named_cue_in_the_wake_and_at_the_stop(worker, monkeypatch):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    _molt(home, 1, room)
    assert "pick" in cuelog.asks(_stop(room)["reason"])
    row = "goal growth: next: a user · stake: all · unmoved 11d"
    for molted, said in ((True, ["pick", "goal unmoved"]), (False, ["goal unmoved"])):
        assert cuelog.wake_asks("x\n" + review.section([row], molted=molted) + "## Held\ny\n") == said

