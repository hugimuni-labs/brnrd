"""The home thread's body gets one goal cue. One act clears that body only."""
from pathlib import Path

import json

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


def _next_gen(room, home):
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 2, "work", [], set(), {}))
    _lease(home, "inbox", 2)


def test_a_cue_needs_a_trigger_a_text_and_a_demand():
    assert cues.cue(cues.TRIGGER, "make a move, or", cues.DEMAND) == f"make a move, or {cues.DEMAND}"
    assert refusals.VERB["goal"] == cues.DEMAND
    for args in (("", "growth", cues.DEMAND), ("fired", "", cues.DEMAND), ("fired", "growth", "  ")):
        try:
            cues.cue(*args)
        except ValueError as exc:
            assert "trigger" in str(exc)
        else:
            raise AssertionError(args)


def test_a_worker_body_with_the_same_goals_is_not_held(worker):
    room, _now = worker
    home = home_of_room(room)
    _lease(home, "work", 1)
    _goal(home, "growth", "waits on Alexandra", "3 paying")
    _goal(home, "earning", "no invoice yet", "one paid invoice")
    commit(home.root / "self", "goals")
    reason = _stop(room)["reason"]
    assert "goals for" not in reason
    assert cues.DEMAND not in reason


@pytest.mark.parametrize("act", ["pick", "goal", "judged", "confirm"])
def test_one_act_clears_the_home_body_and_not_the_next_gen(worker, act):
    room, _now = worker
    home = home_of_room(room)
    _lease(home, "inbox", 1)
    _goal(home, "growth", "waits on Alexandra", "3 paying")
    _goal(home, "earning", "no invoice yet", "one paid invoice")
    commit(home.root / "self", "goals")
    body = f"{STRAND}:1"
    first = _stop(room)
    assert first["decision"] == "block"
    lines = first["reason"].splitlines()
    lead = next(line for line in lines if line.startswith(f"goals for {body}. "))
    # The real acts lead; the confirm is the last of them, and the line ends on it.
    assert lead.index('--pick "<why>"') < lead.index("--goal <goal> --because") < lead.index(
        "a judgement of one due") < lead.index(cues.DEMAND)
    assert lead.endswith(cues.DEMAND)
    at = lines.index(lead)
    assert sorted(lines[at + 1:at + 3]) == ["- earning · next: one paid invoice", "- growth · next: 3 paying"]
    assert first["reason"].count(cues.DEMAND) == 1
    assert "waits on Alexandra" in (home.root / "self" / "goals" / "growth.md").read_text()

    by = f"strand:{STRAND}"
    if act == "pick":
        append(home, Fact(kind="wish.pick", by=by, data={"wish": "w-aaaa", "why": WHY}))
    elif act == "goal":
        append(home, Fact(kind="wish.goal", by=by, data={"wish": "w-aaaa", "goal": "growth"}))
    elif act == "judged":
        append(home, Fact(kind="wish.judged", by=by, data={
            "wish": "w-aaaa", "of": "w-aaaa", "verdict": "keep", "came": "the route",
            "hit": False,
        }))
    else:
        assert "--confirm --why" in command(home, room, "goal", "growth", "--confirm", ok=False)
        assert command(home, room, "goal", "growth", "--confirm", "--why", WHY) == "growth"
        assert command(home, room, "goal", "growth", "--confirm", "--why", WHY) == "growth"
        assert command(home, room, "goal", "earning", "--confirm", "--why", "sell the setup") == "earning"
        held = [fact for fact in read_facts(home) if fact.kind == "goal.confirm"]
        assert len(held) == 2
        growth = next(fact for fact in held if fact.data["goal"] == "growth")
        assert growth.by == by and growth.at and growth.data["why"] == WHY
        assert growth.data["body"] == body
        assert "not an active goal" in command(
            home, room, "goal", "missing", "--confirm", "--why", WHY, ok=False)

    assert cues.DEMAND not in _stop(room)["reason"]
    _next_gen(room, home)
    again = _stop(room)
    assert f"goals for {STRAND}:2. {cues.ACTS} {cues.DEMAND}" in again["reason"]
    assert again["reason"].count(cues.DEMAND) == 1
