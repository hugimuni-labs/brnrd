"""A bare ok, placed (oks.py): one candidate takes it, several take the newest and say so, an irreversible one asks which."""

from __future__ import annotations

import pytest

import connector_support as relay
from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.wishes import wishes
from test_loom_relay import FakeClient, home, kinds  # noqa: F401  (fixture)
from test_loom_relay_composer import composer, owner, said  # noqa: F401  (fixture)


def delivered(home, ident, line):
    append(home, Fact(kind="wish", by="person:arseni", id=ident, data={
        "wish": ident, "says": [["arseni/board", 0, None]], "from": "person", "line": line, "thread": "first"}))
    append(home, Fact(kind="wish.result", by="strand:s-aaaa-first1", id=f"wish.result:{ident}", data={
        "wish": ident, "kind": "pr", "ref": "#1", "line": line, "delivered": True}))


def asked(home, ident, line, kind):
    if not any(f.id == "w-cccccccccccc" for f in read_facts(home)):
        append(home, Fact(kind="wish", by="person:arseni", id="w-cccccccccccc", data={
            "wish": "w-cccccccccccc", "says": [["arseni/work", 0, None]], "from": "person", "line": "work",
            "thread": "first"}))
    append(home, Fact(kind="wish", by="strand:s-aaaa-first1", id=ident, data={
        "wish": ident, "says": [], "from": "resident", "line": line, "thread": "first", "kind": kind,
        "parent": "w-cccccccccccc"}))


def ok(owner, ident, text="ok", **reply):
    event = composer(ident, thread="inbox", text=text)
    event["reply_to"].update(reply)
    relay.pull_once(owner, FakeClient([event]), 0)
    return said(owner)[-1]


def found(owner):
    return wishes(read_facts(owner))


def notices(owner, kind):
    return [f for f in kinds(owner, "letter") if f.data.get("id", "").startswith(f"loom/{kind}-")
            or f.id.startswith(f"loom/{kind}-")]


def test_one_delivery_takes_a_bare_ok_unbound(owner):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    letter = ok(owner, "ev_1")
    assert found(owner)["w-aaaaaaaaaaa1"].state == "accepted"
    assert letter.data["wish"] == "w-aaaaaaaaaaa1"
    assert not notices(owner, "ok-took")


def test_several_take_the_newest_and_the_loom_says_which(owner):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    delivered(owner, "w-aaaaaaaaaaa2", "the rail")
    ok(owner, "ev_1")
    now = found(owner)
    assert (now["w-aaaaaaaaaaa1"].state, now["w-aaaaaaaaaaa2"].state) == ("delivered", "accepted")
    told, = notices(owner, "ok-took")
    assert "Took your ok as: the rail" in told.data["body"] and told.data["to"].startswith("channel:")


def test_an_ok_is_for_what_came_since_the_person_last_wrote(owner):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    ok(owner, "ev_1", text="thanks, looking later")
    ok(owner, "ev_2")
    assert found(owner)["w-aaaaaaaaaaa1"].state == "delivered"


def test_prose_is_never_placed(owner):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    ok(owner, "ev_1", text="ok but the rail is wrong")
    assert found(owner)["w-aaaaaaaaaaa1"].state == "delivered"


def test_a_lone_ask_waiting_on_the_person_is_answered_by_the_ok(owner):
    asked(owner, "w-bbbbbbbbbbb1", "Scope it to the board?", "scope")
    letter = ok(owner, "ev_1")
    assert found(owner)["w-bbbbbbbbbbb1"].answer == letter.id


@pytest.mark.parametrize("how", ["press", "number"])
def test_an_irreversible_ask_among_several_asks_which_and_the_pick_is_placed(owner, how):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    asked(owner, "w-bbbbbbbbbbb1", "Merge brnrd#9?", "merge")
    first = ok(owner, "ev_1")
    now = found(owner)
    assert now["w-aaaaaaaaaaa1"].state == "delivered" and not now["w-bbbbbbbbbbb1"].answer
    which = next(w for w in now.values() if w.line == "Which one did your ok mean?")
    assert [c.rsplit(" · ", 1)[1] for c in which.choices] == ["w-aaaaaaaaaaa1", "w-bbbbbbbbbbb1"]
    mail, = notices(owner, "which")
    assert "1. the board · w-aaaaaaaaaaa1" in mail.data["body"] and which.id in mail.data["links"]
    assert first.data.get("wish") is None
    if how == "press":
        pick = ok(owner, "ev_2", text=f"{which.choices[0]} &{which.id}", wish=which.id, verdict="agree")
    else:
        pick = ok(owner, "ev_2", text="1", re=mail.id)
    now = found(owner)
    assert now["w-aaaaaaaaaaa1"].state == "accepted" and not now["w-bbbbbbbbbbb1"].answer
    assert now[which.id].answer == pick.id


def test_a_pick_of_the_ask_answers_it(owner):
    delivered(owner, "w-aaaaaaaaaaa1", "the board")
    asked(owner, "w-bbbbbbbbbbb1", "Merge brnrd#9?", "merge")
    ok(owner, "ev_1")
    mail, = notices(owner, "which")
    pick = ok(owner, "ev_2", text="2", re=mail.id)
    now = found(owner)
    assert now["w-bbbbbbbbbbb1"].answer == pick.id and now["w-aaaaaaaaaaa1"].state == "delivered"
