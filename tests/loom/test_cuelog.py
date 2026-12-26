"""Each cue a body is shown is counted, with the act or the exit that followed it.

The stops here are the jack's own output. The session rows keep the shape Claude Code and
Codex wrote on 2026-12-26 around three stops of one body, with the words replaced.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import cuelog, cues, cuesessions, gauge, jack, usage
from brr.loom.runtime.home import home_of_room
from brr.loom.runtime.ledger import append, kind_facts, read_facts
from brr.loom.runtime.port import render_boundary
from test_goal_confirm import _goal, _lease, _molt
from test_jack import STRAND, _letter
from test_never_quit import worker  # noqa: F401
from test_next_boot import _land, _row, body  # noqa: F401
from test_stop_once import HOME_BODY, _boundary, _fuel
from test_wake import commit

assert Path(cuelog.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[2])

SEAT = "s-ae66-seat00"
RESET = "2027-01-02 12:00Z"
# The per-stop question as bodies read it until 2026-12-26: the gauge still names it in old sessions.
GOALS = f"goals for {SEAT}:7. Which matters most now, and what is its next move? or {cues.DEMAND}\n- earning · next: one paid invoice"
HEAD = "now: 2026-12-26 15:09Z\n" + jack.STOP.format(n="1 thing")
CAN_MOVE = ("Rest held: w-big can move and codex has 94% left. Before stopping, decide what most needs to move "
            'across the goals you hold. Take that step, or record why it must wait with `brnrd runtime rest --why "<reason>"`.')
WOKE = (f"<!-- port {SEAT} gen 7 · 2026-12-26 14:21Z · owed loom/cond-1 -->\nowed:\n"
        "- loom/cond-1 · from loom · reply - — look at the clock\n"
        f"held next: rest costs fuel lapsing if unspent: claude session 69% at 2026-12-26 14:40Z, week 99% at {RESET}")


def _shown(room):
    log = room / "port" / "reincarnate-errors.log"
    assert not log.exists() or "cuelog" not in log.read_text(), log.read_text()
    return [f.data for f in kind_facts(read_facts(home_of_room(room)), "cue.shown")]


def _at(clock: str) -> str:
    return f"2026-12-26T{clock}.000Z"


def _fact(kind, clock, ident, by=f"strand:{SEAT}", **data):
    return Fact(kind=kind, by=by, at=f"2026-12-26T{clock}+00:00", id=ident, data=data)


# --- the jack's own output ---------------------------------------------------

@HOME_BODY
def test_every_hold_of_a_real_stop_is_a_named_cue_and_the_body_sees_nothing_new(body, monkeypatch):  # noqa: F811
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
        "wish": "w-free", "says": [{"letter": "p-test/build"}], "from": "person", "line": "Build it", "thread": thread}))
    _fuel(root)
    _boundary(room, [_letter()], plan="plan 0/1")
    jack._set_state(room, readme_acts=["published"], context=300000, stops=0, turn_open=False)

    printed = []
    monkeypatch.setattr(jack, "execute", lambda *args, real=jack.execute: printed.append(real(*args)) or printed[-1])
    code, out = jack.run("stop", room, "{}")
    assert (code, out) == (0, printed[0]), "recording changed what the body reads"
    (fact,) = _shown(room)
    assert fact["event"] == "stop" and fact["gen"] == 1
    held = {"letter", "pick", "open work", "can move", "context mark", "next boot", "README"}
    assert set(fact["asks"]) == held



@pytest.mark.parametrize("text, name", [
    (jack.LEFT.format(named="w-a (parked)"), "steps left"),
    (jack.END.format(plan="0/1", settle="", grammar="at:<when>"), "open work"),
    (jack.README.format(did="a park", thread="t", facts=""), "README"),
    (jack.MARK.format(k=160, mark=150, census="scroll: 1", rearm=50), "context mark"),
    ("unease: cut 4 of 9 README bytes at wake. Whole on disk.", "unease"),
    ("Ada still waiting 12 min: brnrd runtime send --re l-1 --to channel:x \"…\"", "person still waiting"),
    ("face? b·w·d for quiet (x): `brnrd runtime face take` wears it", "face?"),
    ("this wait idles 5.9 h with 6.1 days of fuel in hand; the wish's grant: x", "long wait"),
])
def test_each_hold_is_one_cue_under_its_own_name(text, name):
    assert cuelog.asks(text) == [name]


def test_a_cue_nobody_named_is_counted_and_a_pointer_a_letter_or_a_refusal_is_not():
    assert cuelog.asks("Tell them now: `brnrd runtime send --to person:x`") == ["other: Tell them now: `brnrd"]
    for line in ("idle: 2 more opened here (brnrd runtime threads)", "owed: l-1 (shown before)",
                 "the wall held this call: run it again as `brnrd runtime run -- x`",
                 "1 waiting, none to act on: 1 on CI/PRs"):
        assert cuelog.asks(line) == [], line
    letter = "- l-1 · from p-ada · reply thread:x — hello\n  goals for s-a:1. brnrd runtime rest --why?"
    assert cuelog.asks(letter) == ["letter"]
    # Before a call the jack speaks about that call: only a person waiting is a cue there.
    assert cuelog.asks("e.g. brnrd runtime send\nleft? w-a (no left yet)", pre=True) == []


def test_a_goal_the_wake_says_is_unmoved_is_a_cue():
    held = "x\n## Held\ngoal growth: next: a user · stake: all{}\n  mine\n## Grants\n"
    assert cuelog.wake_asks(held.format(" · unmoved 11d")) == ["goal unmoved"]
    assert cuelog.wake_asks(held.format("")) == []


def test_a_silent_stop_records_a_rest_with_the_fuel_it_left_and_the_letter_that_ends_it(worker, monkeypatch):  # noqa: F811
    room, now = worker
    monkeypatch.setattr(usage, "dry_until", lambda *args: None)
    monkeypatch.setattr(cuelog, "ahead_now", lambda home: ["claude"])
    owed = render_boundary(STRAND, 1, "work", [_letter()], set(), {"s-ab12-bbbbbb": "tb"})

    def sleep(seconds):
        now[0] += seconds
        if now[0] > 100:
            (room / "port/in/boundary.md").write_text(owed)

    monkeypatch.setattr(jack.time, "sleep", sleep)
    _, out = jack.run("stop", room, '{"stop_hook_active": false}')
    assert "p-test/abcde" in out
    rest, woke = _shown(room)
    assert rest == {"strand": STRAND, "gen": 1, "event": "rest", "asks": [], "shell": "claude",
                    "ahead": ["claude"], "runs": 0}
    assert (woke["event"], woke["asks"]) == ("woke", ["letter"])


# --- what followed: the three stops of 2026-12-26 ------------------------------

def _claude(clock, kind, text=""):
    if kind == "end":
        return {"type": "assistant", "timestamp": _at(clock),
                "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}}
    return {"type": "attachment", "timestamp": _at(clock), "attachment": {
        "type": "hook_blocking_error", "hookEvent": "Stop", "blockingError": {"blockingError": text}}}


SESSION = [
    _claude("14:21:10", "stop", WOKE),
    _claude("14:22:13", "end"),
    _claude("15:02:00", "stop", WOKE),
    _claude("15:09:35", "end"),
    _claude("15:09:48", "stop", f"{HEAD}\n\nSTOP PREVIEW · read only · x\nREQUIRED · 0\n\n{GOALS}"),
    _claude("15:10:12", "end"),
    _claude("17:44:00", "stop", WOKE),
    _claude("17:51:33", "end"),
    _claude("17:51:50", "stop", f"{HEAD}\n\n{CAN_MOVE}"),
    _claude("17:52:12", "end"),
]
FACTS = [
    _fact("lease", "11:00:00", "lease", by="loom:ae66", strand=SEAT, thread="inbox", shell="claude", gen=7),
    _fact("note", "14:22:10", "n1", re="loom/cond-1", why="looked"),
    *(_fact("goal.confirm", f"15:{clock}", clock, goal=clock, body=f"{SEAT}:7", why="waits on a person")
      for clock in ("09:56", "10:04", "10:09")),
    _fact("wish", "17:49:10", "w-one", wish="w-one", line="a", thread="one", says=[]),
    _fact("wish.read", "17:52:00", "p1", wish="w-big", reading="waiting: the worker",
          wait={"on": "any(wish:w-one, wish:w-two)"}),
]


def _folded():
    shown, fuel = cuesessions.fold(cuesessions.claude_rows(json.dumps(row) for row in SESSION), SEAT, "claude")
    return shown, fuel


def test_three_stops_read_back_as_an_exit_an_act_and_a_quiet_rest():
    shown, fuel = _folded()
    done = cuelog.deeds(FACTS)
    stops = [s.at for s in shown if s.event in cuelog.STOPS]
    said = {name: cuelog.answer(s, done[SEAT], stops) for s in shown if s.event == "stop" for name in s.asks}
    assert said["goals question"][:2] == ("exit", "goal --confirm")
    # Parked on a worker opened two minutes before: that is the move, not a way around it.
    assert said["can move"][:2] == ("act", "park on work just begun")

    assert (fuel[0][1], fuel[0][2]) == ("claude", 99.0)
    rests = [s for s in shown if s.event == "rest"]
    assert [datetime.fromtimestamp(s.at, timezone.utc).strftime("%H:%M") for s in rests] == ["14:22", "15:10", "17:52"]
    for rest in rests:
        rest.ahead = ["claude"]
    day = datetime(2026, 12, 26, tzinfo=timezone.utc).timestamp()
    got = cuelog.table(shown, done, day, day + 86400)
    # Only the 14:22Z rest came with no cue holding any stop of its turn.
    assert got["rests"] == {"all": 3, "unknown": 0, "ahead": 3, "quiet": 1, "quiet_runs": 0}
    assert got["cues"]["goals question"]["exit"] == {"goal --confirm": 1}


def test_an_old_park_is_an_exit_and_a_later_stop_ends_the_window():
    old = [f for f in FACTS if f.id != "w-one"]
    assert ("exit", "park") in [row[1:] for row in cuelog.deeds(old)[SEAT]]
    cue = cuelog.Showing(0.0, SEAT, "stop", ["README"])
    done = [(50.0, "exit", "--note"), (70.0, "act", cuelog.LANDED), (90.0, "act", "letter")]
    assert cuelog.answer(cue, done, [0.0, 60.0])[1] == "--note"
    assert cuelog.answer(cue, done, [0.0, 80.0])[1] == cuelog.LANDED
    assert cuelog.answer(cue, done, [0.0])[1:] == ("letter", 1.5)
    assert cuelog.answer(cue, [(cuelog.WITHIN * 60 + 1, "act", "letter")], [0.0]) == ("exit", "nothing", None)


def test_a_codex_rollout_gives_the_same_cues():
    def said(clock, role, text, **more):
        return json.dumps({"timestamp": _at(clock), "type": "response_item", "payload": {
            "type": "message", "role": role, "content": [{"type": "input_text", "text": text}], **more}},
            separators=(",", ":"))

    rows = [said("15:00:00", "developer", WOKE), said("15:09:35", "assistant", "done", phase="final_answer"),
            said("15:09:48", "user", '<hook_prompt hook_run_id="stop:3:/x">' + f"{HEAD}\n\n{GOALS}"
                 .replace("<", "&lt;").replace(">", "&gt;") + "</hook_prompt>"),
            said("15:10:12", "assistant", "done", phase="final_answer")]
    shown, fuel = cuesessions.fold(cuesessions.codex_rows(rows), SEAT, "codex")
    assert [(s.event, s.asks) for s in shown] == [
        ("start", ["letter", "rest price"]), ("stop", ["goals question"]), ("rest", [])]
    assert fuel[0][1:3] == ("claude", 99.0)


def test_the_gauge_prints_the_cues_of_its_window_and_each_side_of_a_split(worker, capsys):  # noqa: F811
    room, _now = worker
    home = home_of_room(room)
    now = datetime.now(timezone.utc)
    when = [(now - timedelta(hours=hours)).isoformat() for hours in (30, 2)]
    for at, name in zip(when, ("README", "goals question")):
        append(home, Fact(kind="cue.shown", by=f"strand:{STRAND}", id=f"cue.shown:{name}", at=at, data={
            "strand": STRAND, "gen": 1, "event": "stop", "asks": [name]}))
    argv = ["--home", str(home.root), "--days", "7"]
    assert gauge.main(argv) == 0
    whole = capsys.readouterr().out
    assert "| README | 1 |" in whole and "| goals question | 1 |" in whole and "nothing 1" in whole
    assert gauge.main([*argv, "--split", (now - timedelta(hours=10)).isoformat()]) == 0
    before, after = capsys.readouterr().out.split("cues, ")[1:]
    assert "README" in before and "goals question" not in before
    assert "goals question" in after and "README" not in after
    assert gauge.main([*argv, "--split", "2020-01-01"]) == 1
