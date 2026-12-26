"""The last goal confirmed as waiting on one person is refused while the week's fuel is ahead of pace.

The stop of 2026-12-26 15:09Z, replayed: three confirms, each "Waits on Arseni", on a week 99% left.
Two of the goals had an open ask to him; ``earning`` had none. A worker was out, on a wish of no goal.
"""
import contextlib
import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import cues, idle
from brr.loom.runtime.__main__ import main
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.lifecycle import main_snapshot
from brr.loom.runtime.wishes import told, waits_on
from test_goal_confirm import _attempt, _goal, _next_gen, _setup, _stop, _wish
from test_never_quit import STRAND, worker  # noqa: F401
from _step import write_thread
from test_wake import commit

assert Path(cues.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[2])
WHYS = {
    "earning": "Waits on Arseni: the 12-28 meeting sheet goes 2026-12-27 09:00Z (w-b38eczg88llh), job list parked to "
               "12-30, the Scaleway settings ask on 12-29; no first-invoice route is open without his go on the gift notes",
    "growth": "Waits on Arseni: his go to send the ten gift notes, the README loop hold and Sasha's 15 minutes at the iMac",
    "ownership": "Waits on Arseni: his word on #3272's live proof run, parked to 2026-12-29 07:00Z",
}
WISH = {"growth": "w-aaaa", "earning": "w-bbbb", "ownership": "w-cccc"}
TRIED = "drafted the invoice page; Stripe needs his identity check"


def _fuel(home, left, days):
    path = home.root / "loom" / "usage" / "fake.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    reset = datetime.fromtimestamp(time.time() + days * 86400, timezone.utc).isoformat()
    # Ten minutes old: past the gauge's cache age, as it is between two refreshes.
    path.write_text(json.dumps({"at": time.time() - 600, "windows": [
        {"name": "session", "left_pct": 80.0, "resets_at": reset}, {"name": "week", "left_pct": left, "resets_at": reset}]}))


@pytest.fixture
def seat(worker, monkeypatch):  # noqa: F811
    room, home = _setup(worker, monkeypatch)
    _goal(home, "ownership", "one attempt", "a stranger's outcome")
    commit(home.root / "self", "third goal")
    append(home, Fact(kind="letter", by="person:arseni", id="p-arseni/one", data={
        "id": "p-arseni/one", "from": "p-arseni", "to": "thread:inbox", "body": "x"}))
    _wish(home, "w-cccc")
    for goal, wish in WISH.items():
        _attempt(home, wish, goal, 5)
    _fuel(home, 99.0, 6.87)
    return room, home


def _ask(home, goal):
    append(home, Fact(kind="wish", by="strand:s-ab12-other", id=f"w-ask-{goal}", data={
        "wish": f"w-ask-{goal}", "line": f"your go on {goal}", "from": "resident", "parent": WISH[goal],
        "thread": "inbox", "says": []}))


def _out(home, goal=""):
    """A worker out on a wish of its own thread, which serves ``goal`` or none."""
    write_thread(home.root, "churn", "---\nid: churn\nstatus: open\ntense: plan\n"
                 "opened-by: thread:inbox\n---\n# Churn\n", "churn")
    append(home, Fact(kind="letter", by="loom:aaaa", id="L-churn", data={
        "id": "L-churn", "from": "thread:inbox", "to": "thread:churn", "body": "x"}))
    append(home, Fact(kind="wish", by="strand:s-ab12-other", id="w-dddd", data={
        "wish": "w-dddd", "line": "a body is not displaced", "from": "person", "thread": "churn",
        "says": [{"letter": "L-churn"}]}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "churn", "strand": "s-ab12-churn", "gen": 1, "install": "aaaa", "router_gen": 1,
        "shell": "fake", "core": "fake", "repos": []}))
    if goal:
        _attempt(home, "w-dddd", goal, 0)


def _confirm(room, goal, *more, ok=True, why=None):
    """The verb itself, in this process: what it wrote to stderr."""
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = main(["goal", "--room", str(room), goal, "--confirm", "--why", why or WHYS[goal], *more])
    assert code == (0 if ok else 1), err.getvalue()
    return err.getvalue()


def test_the_stop_of_1509_refuses_the_third_confirm_once_and_a_tried_move_rests(seat):
    room, home = seat
    _ask(home, "growth")
    _ask(home, "ownership")
    _out(home)
    first = _stop(room)["reason"]
    assert all(f"- {goal} · next" in first for goal in WISH)
    _confirm(room, "earning")
    _confirm(room, "growth")
    refused = _confirm(room, "ownership", ok=False)
    assert "(earning, growth, ownership) only waits on arseni" in refused
    assert "week 99% left, 98% of it to go" in refused
    assert "No open ask shows them that earning waits on them" in refused and "--tried" in refused
    # The stop holds on that one goal, in its own words and with nothing added to them.
    held = _stop(room)["reason"]
    assert "- ownership · next" in held and "- earning" not in held and "fuel for a move" not in held
    assert "--tried" in _confirm(room, "ownership", "--tried", "  ", ok=False)
    _confirm(room, "ownership", "--tried", TRIED)
    assert cues.DEMAND not in _stop(room)["reason"]
    # Recorded, and the next wake shows it under its goal alone.
    facts = read_facts(home)
    found = told(facts)
    rows = idle.goal_lines(home, told=found, waits=waits_on(found, main_snapshot(home)), facts=facts)
    assert [TRIED in row for row in rows] == [row.startswith("goal ownership") for row in rows]
    late = idle.goal_lines(home, time.time() + 4 * 86400, told=found, waits={}, facts=facts)
    assert not any(TRIED in row for row in late)
    # A new body starts over.
    _next_gen(room, home)
    _confirm(room, "earning")
    _confirm(room, "growth")
    assert "only waits on arseni" in _confirm(room, "ownership", ok=False)


@pytest.mark.parametrize("why", ["dry", "unknown", "asks", "worker", "pick", "another"])
def test_a_seat_that_may_rest_still_rests(seat, why):
    room, home = seat
    if why == "dry":
        _fuel(home, 40.0, 6.0)
    elif why == "unknown":
        (home.root / "loom" / "usage" / "fake.json").unlink()
    elif why == "asks":
        for goal in WISH:
            _ask(home, goal)
    elif why == "worker":
        _out(home, "growth")
    elif why == "pick":
        append(home, Fact(kind="wish.pick", by=f"strand:{STRAND}", data={"wish": "w-aaaa", "why": "the next step"}))
    _confirm(room, "earning")
    if why == "another":
        _confirm(room, "growth", why="waits on the union's reply, due 12-29")
    elif why != "pick":
        _confirm(room, "growth")
    _confirm(room, "ownership")
    assert cues.goal_cues(home, f"{STRAND}:1") == ""  # what the stop reads


def test_tried_on_a_goal_already_confirmed_is_not_dropped_in_silence(seat):
    room, home = seat
    _confirm(room, "earning")
    _confirm(room, "earning")
    assert "already confirmed" in _confirm(room, "earning", "--tried", TRIED, ok=False)
