"""One stop names every hold at once, and says nothing this session was already shown.

Seen on 2026-12-26: a body tried to rest and was held seven times in a row, one new thing
each time, with the rest price and the held move printed again under every one of them.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import jack, nextboot
from brr.loom.runtime.home import home_of_room
from brr.loom.runtime.ledger import append
from brr.loom.runtime.port import render_boundary
from test_goal_confirm import _goal, _lease, _molt
from test_jack import STRAND, _letter, _rest_wish, rest_room  # noqa: F401
from test_next_boot import _REAL_POLL, _land, _row, body  # noqa: F401
from test_wake import commit

assert Path(jack.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[2])
HOME_BODY = pytest.mark.parametrize("body", [("inbox", "quiet")], indirect=True, ids=["inbox"])
PRICE = "fuel lapsing if unspent: codex week {left}% at 2027-01-02 00:{minute}Z · 1 movable rows"


def _boundary(room, letters=(), **named):
    (room / "port" / "in" / "boundary.md").write_text(
        render_boundary(STRAND, 1, "inbox", list(letters), set(), {}, **named))


def _stop(room) -> str:
    out = jack.execute("stop", room, "{}")
    return json.loads(out)["reason"] if out else ""


def _fuel(root):
    usage = root / "loom" / "usage"
    usage.mkdir(parents=True, exist_ok=True)
    (usage.parent / "preferences.toml").write_text('spend.burn = ["codex"]\nspend.keep = "claude"\n')
    now = datetime.now(timezone.utc)
    (usage / "codex.json").write_text(json.dumps({"at": now.timestamp(), "windows": [
        {"name": "week", "left_pct": 99, "resets_at": (now + timedelta(days=6)).isoformat()}]}))


@HOME_BODY
def test_seven_holds_arrive_as_one_block(body, monkeypatch):  # noqa: F811
    root, room, thread, rows = body
    home = home_of_room(room)
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    _lease(home, thread, 0)
    _molt(home, 0)
    _goal(home, "earning", "no invoice yet", "one paid invoice")
    commit(root / "self", "goals")
    _land(root, room, thread, rows + _row(6, 2000))
    append(home, Fact(kind="letter", by="person:test", id="p-test/build", data={
        "id": "p-test/build", "to": "thread:inbox", "from": "p-test", "body": "Build it"}))
    append(home, Fact(kind="wish", id="w-free", by="person:test", data={
        "wish": "w-free", "says": [{"letter": "p-test/build"}], "from": "person", "line": "Build it",
        "thread": thread}))
    _fuel(root)
    _boundary(room, [_letter()], plan="plan 0/1")
    # A turn already tallied: it published after the README last changed.
    jack._set_state(room, readme_acts=["published"], context=300000, stops=0, turn_open=False)

    reason = _stop(room)
    assert "Rest held on 7 things" in reason
    for hold in ("- p-test/abcde: brnrd runtime send", "pick for", "Work left on this thread",
                 "w-free can move and codex has 99% left", "context 300k", f"next boot of {thread}",
                 "Before resting: published since the last change"):
        assert reason.count(hold) == 1, hold
    # The preview counts what a section says in full, and repeats none of it.
    preview = reason.partition("STOP PREVIEW")[2].partition("\n\n")[0]
    assert "REQUIRED · 0 · 2 in full below" in preview
    for row in ("p-test/abcde", "plan 0/1", "earning", "published", "context 300000"):
        assert row not in preview, row
    # The README is asked for after everything whose clearing would ask for it again.
    assert reason.index("Before resting: published") > reason.index(f"next boot of {thread}")
    assert "Do this one last" in reason
    assert "New since the last held stop" not in reason
    # Nothing done since: the read list lets the next stop through, with no eighth notice.
    assert _stop(room) == ""


@HOME_BODY
def test_a_second_stop_with_nothing_changed_repeats_no_price_and_no_held_move(body, monkeypatch):  # noqa: F811
    _root, room, _thread, _rows = body
    monkeypatch.setattr(jack, "_poll", _REAL_POLL)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", str(jack.MARGIN + 0.2))
    waits = ["waiting: w-old on pr:o/r#1 since 2026-12-20T00:00:00Z · overdue, past 2d"]
    named = dict(waits=waits, band="asks: 1 open", held_next="w-held · Send the draft",
                 rest_price=PRICE.format(left=99, minute=59))
    _boundary(room, **named)
    started = jack.execute("start", room, "{}")
    assert "overdue, past 2d" in started and "asks: 1 open" in started and "held next: w-held" in started

    first = _stop(room)
    assert first.count("rest price: ") == 1
    for shown in ("overdue, past 2d", "asks: 1 open", "w-held"):
        assert shown not in first, shown
    # The gauge ticked and its rolling reset moved: still nothing new.
    _boundary(room, **{**named, "rest_price": PRICE.format(left=98, minute="04")})
    for _ in range(2):
        again = _stop(room)
        assert "rest price" not in again and "top held" not in again and "w-held" not in again
    # A call in between shows none of it again either, and forgets nothing.
    assert jack.execute("post", room, "{}") == ""
    assert "rest price" not in _stop(room)
    # A held move that changed is said, once, also in the block of a first stop.
    jack._set_state(room, stops=0, stop_blocks=0)
    _boundary(room, [_letter()], **{**named, "held_next": "w-first · Read it"})
    held = _stop(room)
    assert "STOP PREVIEW" in held and held.count("w-first · Read it") == 1, held
    jack._set_state(room, stop_blocks=0)
    _boundary(room, **{**named, "held_next": "w-next · Merge it"})
    assert _stop(room).count("w-next · Merge it") == 1
    assert "w-next" not in _stop(room)


@HOME_BODY
def test_a_total_a_few_bytes_over_with_the_readme_whole_passes(body, monkeypatch):  # noqa: F811
    root, room, thread, _rows = body
    real = nextboot.render

    def over(*args, **named):
        wake, why = real(*args, **named)
        return wake + "x" * 500 + "\n", why

    monkeypatch.setattr(nextboot, "render", over)
    before, now, budget, *_ = nextboot._measure(room, thread)
    assert before.total <= budget < now.total and not now.cut
    assert "next boot" not in _stop(room)


def test_a_hold_that_a_cleared_one_uncovers_says_so(rest_room):  # noqa: F811
    home = home_of_room(rest_room)
    _rest_wish(home)
    _rest_wish(home, "w-top")
    first = _stop(rest_room)
    assert "w-top can move" in first and "Also movable: w-free." in first
    append(home, Fact(kind="wish.read", id="wish.read:park", by=f"strand:{STRAND}", data={
        "wish": "w-top", "reading": "waiting: CI", "by": "resident", "wait": {"on": "ci:owner/repo@abcd"}}))
    jack.execute("post", rest_room, "{}")
    assert ("New since the last held stop: w-free can move. Held then, not now: w-top can move."
            in _stop(rest_room))
