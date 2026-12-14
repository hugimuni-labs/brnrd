"""An unconfirmed goal is a stop miss. One confirm holds for this body only."""
from pathlib import Path

import json

from brr.daemon2.facts import Fact
from brr.loom.runtime import cues, jack
from brr.loom.runtime.home import home_of_room
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import render_boundary
from test_never_quit import STRAND, worker  # noqa: F401
from test_wake import commit
from test_wishes import command

ROOT = Path(__file__).resolve().parents[2]
assert Path(cues.__file__).resolve().is_relative_to(ROOT)
COMMAND = "brnrd runtime goal growth --confirm"


def _write_goal(home, now):
    repo = home.root / "self"
    path = repo / "goals" / "growth.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "---\nstatus: active\n"
        'stands: "1 of 4 accounts pays"\nnext: 3 paying\n'
        f"now: {now}\nstake: brnrd has no future without paying users\n"
        "---\n# Growth\n", encoding="utf-8")
    commit(repo, "goal growth")


def _stop(room):
    return json.loads(jack.execute("stop", room, "{}"))


def test_a_cue_needs_a_trigger_a_text_and_a_demand():
    assert cues.cue("a new body, an unresolved goal", "growth", COMMAND) == f"- growth: {COMMAND}"
    for args in (("", "growth", COMMAND), ("fired", "", COMMAND), ("fired", "growth", "  ")):
        try:
            cues.cue(*args)
        except ValueError as exc:
            assert "trigger" in str(exc)
        else:
            raise AssertionError(args)


def test_one_confirm_clears_a_goal_that_waits_on_a_person_and_only_for_this_body(worker):
    room, _now = worker
    home = home_of_room(room)
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": STRAND, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    _write_goal(home, "waits on Alexandra")
    body = f"{STRAND}:1"
    line = cues.cue(cues.TRIGGER, "growth · next: 3 paying", COMMAND)

    first = _stop(room)
    assert first["decision"] == "block"
    assert f"goals to confirm for {body}" in first["reason"]
    assert line in first["reason"]
    assert "waits on Alexandra" in (home.root / "self" / "goals" / "growth.md").read_text()

    assert command(home, room, "goal", "growth", "--confirm") == "growth"
    assert command(home, room, "goal", "growth", "--confirm") == "growth"
    held = [fact for fact in read_facts(home) if fact.kind == "goal.confirm"]
    assert len(held) == 1
    assert held[0].by == f"strand:{STRAND}" and held[0].at
    assert held[0].data == {"goal": "growth", "body": body}
    assert COMMAND not in _stop(room)["reason"]

    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 2, "work", [], set(), {}))
    again = _stop(room)
    assert f"goals to confirm for {STRAND}:2" in again["reason"]
    assert line in again["reason"]
    assert command(home, room, "goal", "growth", "--confirm") == "growth"
    bodies = {fact.data["body"] for fact in read_facts(home) if fact.kind == "goal.confirm"}
    assert bodies == {body, f"{STRAND}:2"}
    assert "not an active goal" in command(home, room, "goal", "missing", "--confirm", ok=False)
