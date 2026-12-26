"""``goal --confirm`` records a wait, and refuses one on a stuck goal. No stop asks for it."""
from pathlib import Path

import json
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import cues, jack, refusals
from brr.loom.runtime.home import home_of_room
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import render_boundary
from test_never_quit import STRAND, worker  # noqa: F401
from test_wake import commit
from test_wishes import command

ROOT = Path(__file__).resolve().parents[2]
assert Path(cues.__file__).resolve().is_relative_to(ROOT)
WHY = "the route waits on Alexandra"


def _goal(home, name, now, nxt):
    repo = home.root / "self"
    path = repo / "goals" / f"{name}.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "---\nstatus: active\n"
        f'stands: "stands"\nnext: {nxt}\n'
        f"now: {now}\nstake: the stake\n"
        f"---\n# {name}\n", encoding="utf-8")


def _lease(home, thread, gen):
    if not any(fact.kind == "router" for fact in read_facts(home)):
        append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": STRAND, "gen": gen,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))


def _stop(room):
    return json.loads(jack.execute("stop", room, "{}"))


def _unversioned(home):
    """A row production cannot write (``ledger.append`` always stamps ``v``): any read of picks, or a full one, raises on it."""
    path = home.root / "ledger" / "facts" / "ab12" / f"{STRAND}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as out:
        out.write(json.dumps({"kind": "wish.pick", "by": f"strand:{STRAND}", "id": f"{STRAND}/x",
                              "at": "2026-12-14T23:00:00+00:00", "data": {"wish": "w-x", "why": "ack"}}) + "\n")
    with pytest.raises(ValueError, match="unsupported fact version"):
        read_facts(home)


def _when(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _wish(home, ident):
    note = f"L-{ident}"
    append(home, Fact(kind="letter", by="loom:aaaa", at=_when(31), id=note, data={
        "id": note, "from": "person:test", "to": "thread:inbox", "body": "x"}))
    append(home, Fact(kind="wish", by="strand:s-ab12-other", at=_when(30), id=ident, data={
        "wish": ident, "line": f"line of {ident}", "from": "person", "thread": "inbox",
        "says": [{"letter": note}]}))


def _attempt(home, ident, goal, days, by="strand:s-ab12-other", judged=0):
    """``ident`` linked to ``goal`` with an expectation ``days`` ago; ``judged`` days ago when given."""
    link = f"wish.goal:{ident}:{goal}:{days}"
    append(home, Fact(kind="wish.goal", by=by, at=_when(days), id=link, data={
        "wish": ident, "goal": goal, "because": "b", "expect": "e", "by": _when(-7), "cost": "c"}))
    if judged:
        append(home, Fact(kind="wish.judged", by=by, at=_when(judged), id=f"wish.judged:{link}", data={
            "wish": ident, "of": link, "verdict": "stop", "came": "no", "hit": False}))
    return link


def _setup(worker, monkeypatch):
    room, _now = worker
    monkeypatch.setenv("BRNRD_THREAD", "inbox")
    home = home_of_room(room)
    _lease(home, "inbox", 1)
    _goal(home, "growth", "waits on Alexandra", "3 paying")
    _goal(home, "earning", "no invoice yet", "one paid invoice")
    commit(home.root / "self", "goals")
    _wish(home, "w-aaaa")
    _wish(home, "w-bbbb")
    return room, home


def _next_gen(room, home):
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 2, "work", [], set(), {}))
    _lease(home, "inbox", 2)


def _molt(home, gen, room=None):
    """The seat's body of ``gen`` hands a carry to the next one, whose lease (and boundary) this writes."""
    append(home, Fact(kind="reincarnate", by=f"strand:{STRAND}", data={
        "strand": STRAND, "gen": gen, "why": "Carried across the molt.", "carry": "Next: sweep the yard."}))
    _lease(home, "inbox", gen + 1)
    if room is not None:
        (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, gen + 1, "inbox", [], set(), {}))


def test_a_worker_body_with_the_same_goals_is_not_held(worker):
    room, _now = worker
    home = home_of_room(room)
    _lease(home, "work", 1)
    _goal(home, "growth", "waits on Alexandra", "3 paying")
    _goal(home, "earning", "no invoice yet", "one paid invoice")
    commit(home.root / "self", "goals")
    reason = _stop(room)["reason"]
    assert "pick for" not in reason
    # A worker's stop decides from its own thread and never reads the ledger for a pick.
    _unversioned(home)
    assert "pick for" not in _stop(room)["reason"]
    log = room / "port" / "reincarnate-errors.log"
    assert not log.exists() or "unsupported fact version" not in log.read_text()


def test_a_goal_read_that_raises_never_takes_the_home_stop_down(worker, monkeypatch):
    room, _now = worker
    monkeypatch.setenv("BRNRD_THREAD", "inbox")
    home = home_of_room(room)
    _lease(home, "inbox", 1)
    _goal(home, "growth", "waits on Alexandra", "3 paying")
    commit(home.root / "self", "goals")
    letter = Fact(kind="letter", by="person:test", id="p-test/first",
                  data={"id": "p-test/first", "from": "p-test", "to": "thread:inbox", "body": "hello"})
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 1, "inbox", [letter], set(), {}))
    _unversioned(home)
    held = _stop(room)
    assert held["decision"] == "block"
    assert "owed letters" in held["reason"] and "p-test/first" in held["reason"]
    assert "pick for" not in held["reason"]
    assert "unsupported fact version" in (room / "port" / "reincarnate-errors.log").read_text()


def test_a_confirm_is_recorded_once_for_an_active_goal_and_no_stop_asks_for_it(worker, monkeypatch):
    room, home = _setup(worker, monkeypatch)
    _attempt(home, "w-aaaa", "growth", 5)
    assert cues.DEMAND not in _stop(room)["reason"]
    assert refusals.VERB["goal"] == cues.DEMAND
    assert "--confirm --why" in command(home, room, "goal", "growth", "--confirm", ok=False)
    for _ in range(2):
        assert command(home, room, "goal", "growth", "--confirm", "--why", WHY) == "growth"
    fact, = [fact for fact in read_facts(home) if fact.kind == "goal.confirm"]
    assert fact.by == f"strand:{STRAND}" and fact.data == {"goal": "growth", "why": WHY, "body": f"{STRAND}:1"}
    assert "not an active goal" in command(home, room, "goal", "missing", "--confirm", "--why", WHY, ok=False)


def test_a_stuck_goal_cannot_be_confirmed(worker, monkeypatch):
    room, home = _setup(worker, monkeypatch)
    _attempt(home, "w-aaaa", "growth", 9, judged=8)
    refusal = command(home, room, "goal", "growth", "--confirm", "--why", WHY, ok=False)
    since = _when(8)[:10]
    assert "goal growth" in refusal and f"since {since}" in refusal
    assert "does not clear" in refusal
    assert "wish <w-id> --goal growth --because … --expect … --by … --cost …" in refusal
    assert not [fact for fact in read_facts(home) if fact.kind == "goal.confirm"]
    never = command(home, room, "goal", "earning", "--confirm", "--why", WHY, ok=False)
    assert "goal earning" in never and "no open attempt ever" in never


def test_a_confirm_is_accepted_with_an_open_attempt(worker, monkeypatch):
    room, home = _setup(worker, monkeypatch)
    _attempt(home, "w-aaaa", "growth", 20)
    assert command(home, room, "goal", "growth", "--confirm", "--why", WHY) == "growth"


def test_a_confirm_is_accepted_within_three_days_of_a_verdict(worker, monkeypatch):
    room, home = _setup(worker, monkeypatch)
    _attempt(home, "w-aaaa", "growth", 20, judged=2)
    assert command(home, room, "goal", "growth", "--confirm", "--why", WHY) == "growth"
    _attempt(home, "w-bbbb", "earning", 20, judged=4)
    assert "goal earning" in command(home, room, "goal", "earning", "--confirm", "--why", WHY, ok=False)
