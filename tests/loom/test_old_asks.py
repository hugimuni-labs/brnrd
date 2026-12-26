"""An ask that nobody touched for three days is no reason to wait; a promised close and a merge end it themselves.

2026-12-26 18:50Z: eleven asks stood on the person, and one of them was a question still open. Ten had been
announced as closing that morning with no date on any of them, one was answered by its merge, and one read,
whole, "Drop them?".
"""
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import cuelog, raises, unasked, waits
from brr.loom.runtime.ledger import LedgerView, append, inject_letter, read_facts
from brr.loom.runtime.pull import band_line
from brr.loom.runtime.wishes import told as folded
from brr.loom.runtime.wishviews import WishState
from test_goal_fuel import WHYS, WISH, _confirm, seat  # noqa: F401 - seat is a fixture
from test_never_quit import STRAND, worker  # noqa: F401 - worker is a fixture
from test_waits import later, told
from test_wishes import command, heard, ledger, view  # noqa: F401 - ledger is a fixture

ON = "any(letter:any, at:2030-01-01T09:00:00Z)"
WAITS = "waiting: whether the person posts the reply"


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def old(home, parent, ident="w-aaaaaaaaaaaa", days=4, line="Will you post the reply to Steve_Canada?", thread="work", **data):
    """An open ask born ``days`` ago: a verb writes only now."""
    append(home, Fact(kind="wish", by="strand:s-aaaa-test", id=ident, at=ago(days), data={
        "wish": ident, "line": line, "from": "resident", "parent": parent, "thread": thread, "says": [], **data}))
    return ident


def band(home):
    facts = read_facts(home)
    return band_line(facts, folded(facts), "work", "inbox")


# 2: an old ask is no wait

@pytest.mark.parametrize("on", [ON, "at:2030-01-01T09:00:00Z"])
def test_an_ask_untouched_for_three_days_licenses_no_park(ledger, on):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    ask = old(home, wish)
    park = ("wish", wish, "--read", "waiting: his word on the reply", "--wait", on)
    refused = command(home, room, *park, ok=False)
    assert f"{ask} · untouched 4d" in refused and "Steve_Canada" in refused
    for way in ("--line", "--drop", "&<w-id>"):
        assert way in refused
    # Restated whole, it is asked again, and the same park passes.
    command(home, room, "wish", ask, "--line", "Will you post the reply to Steve_Canada on Reddit today?")
    command(home, room, *park)


def test_a_two_day_old_ask_still_licenses_the_park(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    old(home, wish, days=2)
    command(home, room, "wish", wish, "--read", WAITS, "--wait", ON)


def test_what_touches_an_ask(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    ask = old(home, wish)
    now = datetime.now(timezone.utc)

    def is_fresh():
        facts = read_facts(home)
        return ask in unasked.fresh(facts, [folded(facts)[ask]], now)

    def letter(ident, at, **data):
        append(home, Fact(kind="letter", by="strand:s-aaaa-test", id=ident, at=at, data={
            "id": ident, "from": "s-aaaa-test", "body": "x", **data}))

    assert not is_fresh()
    # Mail to another thread, and a letter that only carries the thread's open asks, put nothing before the person.
    letter("L-1", ago(1), to="thread:inbox", links=[ask])
    letter("L-2", ago(1), to="channel:mine/42", about=[ask])
    assert not is_fresh()
    letter("L-3", ago(1), to="channel:mine/42", links=[ask])
    assert is_fresh()


def test_a_letter_of_theirs_bound_to_the_ask_touches_it(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    ask = old(home, wish, days=9)
    append(home, Fact(kind="letter", by="strand:s-aaaa-test", id="L-raise", at=ago(8), data={
        "id": "L-raise", "from": "s-aaaa-test", "to": "channel:mine/42", "body": "x", "links": [ask],
        "review_asks": True}))
    append(home, Fact(kind="letter", by="person:test", id="p-1", at=ago(1), data={
        "id": "p-1", "from": "person:test", "to": "thread:work", "body": "not sure yet", "re": "L-raise"}))
    facts = read_facts(home)
    found = folded(facts)
    assert found[ask].open and unasked.fresh(facts, [found[ask]]) == {ask}


def test_an_old_ask_does_not_let_every_goal_wait(seat):  # noqa: F811
    room, home = seat
    for goal, days in (("growth", 9), ("ownership", 1), ("earning", 4)):
        old(home, WISH[goal], ident=f"w-{goal}", days=days, thread="inbox", line=f"your go on {goal}, please?")
    _confirm(room, "growth")
    _confirm(room, "ownership")
    refused = _confirm(room, "earning", ok=False)
    assert "No open ask shows them that" in refused and "w-ownership" not in refused
    old_ones = refused.split("too old to count: ")[1].split(")")[0]
    assert sorted(old_ones.split(", ")) == ["w-earning", "w-growth"]


def test_the_seat_is_told_once_by_name_at_a_stop(seat):  # noqa: F811
    from test_goal_confirm import _stop
    room, home = seat
    ask = old(home, WISH["growth"], thread="inbox", days=5)
    old(home, WISH["growth"], ident="w-young0000000", thread="inbox", days=1)
    old(home, WISH["growth"], ident="w-dated0000000", thread="inbox", days=5,
        default_at="2030-01-01T00:00:00+00:00", default="close it")
    first = _stop(room)["reason"]
    assert "asks too old to wait on: 1" in first and f"{ask} · untouched 5d" in first and "Steve_Canada" in first
    assert "w-young0000000 ·" not in first and "w-dated0000000 ·" not in first
    [fact] = [f for f in read_facts(home) if f.kind == "ask.told"]
    assert fact.data["wish"] == ask
    # The next body of the seat is not told again; the same ask, restated and old again, would be.
    assert unasked.tell_old(home, STRAND, 2) == ""
    append(home, Fact(kind="wish", by=f"strand:{STRAND}", id="wish:again", data={
        "wish": ask, "line": "Will you post it?", "from": "resident", "thread": "inbox", "says": []}))
    assert unasked.tell_old(home, STRAND, 2) == ""
    assert ask in unasked.tell_old(home, STRAND, 2, now=datetime.now(timezone.utc) + timedelta(days=4))


def test_the_cue_has_its_name():
    text = ("asks too old to wait on: 1, each untouched for over 3 days. They no longer count.\n"
            '- w-x · untouched 5d · "Post it?"\nFor each:\n' + unasked.WAYS)
    assert cuelog.asks(text) == ["old asks"]


# 3: a promised close happens

def test_one_call_dates_many_asks_and_each_is_owed_until_closed_or_restated(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    # Two under one parent: a park on the parent could have carried only one of the dates.
    asks = [command(home, room, "ask", f"Keep the {name} question open?", "--for", wish) for name in ("lawyer", "disk")]
    command(home, room, "wish", *asks, "--default-at", "+1h", "--default", "close it: not worth your week")
    assert [view(home, a).default for a in asks] == ["close it: not worth your week"] * 2
    assert view(home, asks[0]).line == "Keep the lawyer question open?"
    assert told(home) == [] and "owed" not in band(home)
    letters = told(home, now=later(hours=2))
    assert len(letters) == 2 and told(home, now=later(hours=3)) == []
    for ask in asks:
        [said] = [x.data["body"] for x in letters if f"default due on {ask}" in x.data["body"]]
        assert "close it: not worth your week" in said and "never defaulted" in said
    lapsed = [f.data["wish"] for f in read_facts(home) if f.kind == "ask.answer" and f.data["as"] == "lapsed"]
    assert sorted(lapsed) == sorted(asks)


def test_a_due_default_stays_owed_in_the_band_and_licenses_no_wait(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    closed = old(home, wish, days=1, default_at=ago(0.1), default="close it")
    restated = old(home, wish, ident="w-bbbbbbbbbbbb", days=1, default_at=ago(0.1), default="close it")
    assert band(home).count("owed (default due since") == 2
    command(home, room, "wish", wish, "--read", WAITS, "--wait", ON, ok=False)
    command(home, room, "wish", closed, "--drop", "closed as told")
    command(home, room, "wish", restated, "--line", "Will you post the reply, yes or no?")
    assert "owed" not in band(home) and view(home, restated).default_at == ""


def test_an_answer_before_the_date_ends_the_default(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    ask = command(home, room, "ask", "Keep the lawyer question open?", "--for", wish)
    command(home, room, "wish", ask, "--default-at", "+1h", "--default", "close it")
    inject_letter(home.root, to="thread:work", body="keep it", re=ask)
    assert told(home, now=later(hours=2)) == []


def test_ask_default_at_wakes_once_even_when_its_park_is_replaced(ledger):
    home, room = ledger
    wish = heard(home, room, "Decide the name")
    ask = command(home, room, "ask", "Which name do we take?", "--for", wish, "--rec", "loom", "--default-at", "+1h")
    # The next park on the wish replaces the one that carried the date.
    command(home, room, "wish", wish, "--read", "the build", "--wait", "at:+9h")
    [letter] = told(home, now=later(hours=2))
    assert f"default due on {ask}" in letter.data["body"]
    # Kept, the park's own notice is the only one, also after the wish is parked again.
    other = heard(home, room, "Decide the colour")
    command(home, room, "ask", "Which colour do we take?", "--for", other, "--rec", "blue", "--default-at", "+1h")
    [letter] = told(home, now=later(hours=2))
    assert "Your rec was: blue" in letter.data["body"]
    command(home, room, "wish", other, "--read", "the build", "--wait", "at:+9h")
    assert told(home, now=later(hours=3)) == []


def test_what_a_default_refuses(ledger):
    home, room = ledger
    wish = heard(home, room, "The morning list")
    ask = command(home, room, "ask", "Keep the lawyer question open?", "--for", wish)
    refuse = lambda *a: command(home, room, "wish", *a, ok=False)  # noqa: E731
    assert "has no rec" in refuse(ask, "--default-at", "+1h")
    assert "is not an open ask" in refuse(ask, wish, "--default-at", "+1h", "--default", "close it")
    assert view(home, ask).default_at == "", "all or none"
    assert "has passed" in refuse(ask, "--default-at", "2026-01-01T00:00:00Z", "--default", "close it")
    assert "no other wish change" in refuse(ask, "--default-at", "+1h", "--default", "close it", "--drop", "x")
    assert "go with --default-at" in refuse(ask, wish)


def test_both_folds_read_the_same_ask(ledger):
    home, room = ledger
    wish = heard(home, room, "Ship it")
    ask = command(home, room, "ask", "Merge owner/repo#12?", "--for", wish, "--kind", "merge")
    command(home, room, "wish", ask, "--default-at", "+1h", "--default", "close it")
    facts = read_facts(home)
    state = WishState()
    state.ingest(facts)
    one, two = folded(facts)[ask], state.finalize()[ask]
    assert (one.merges, one.default_at, one.default) == (two.merges, two.default_at, two.default)
    assert one.merges == "owner/repo#12" and one.default == "close it"


# 4: the merge answers a merge question

ASK_3401 = ("owner/repo#3401, green: a reply to your own letter would no longer need my typed mark. "
            "It relaxes a guard on me, so I did not merge it. Merge it?")


@pytest.mark.parametrize("line, kind", [(ASK_3401, []), ("Merge owner/repo#3401?", []),
                                        ("The mark change, owner/repo#3401: take it?", ["--kind", "merge"])])
def test_the_merge_answers_the_ask_and_wakes_the_asker(ledger, line, kind):
    home, room = ledger
    wish = heard(home, room, "The typed mark")
    ask = command(home, room, "ask", line, "--for", wish, "--choice", "Merge it", "--choice", "Leave it", *kind)
    assert view(home, ask).merges == "owner/repo#3401" and view(home, ask).choices == ["Merge it", "Leave it"]
    facts = LedgerView(read_facts(home))
    assert waits.forge_wants(folded(facts), facts) == {"pr:owner/repo#3401"}
    waits.observe_waits(home, facts, True, {"pr:owner/repo#3401": {"state": "closed", "at": "now", "url": "u"}})
    assert view(home, ask).open
    waits.observe_waits(home, LedgerView(read_facts(home)), True,
                        {"pr:owner/repo#3401": {"state": "merged", "at": "now", "url": "u"}})
    assert view(home, ask).state == "answered"
    [letter] = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "loom"]
    assert letter.data["to"] == "thread:work" and letter.data["body"].startswith(f"closed &{ask}: ")


def test_a_reply_still_answers_a_merge_question(ledger):
    home, room = ledger
    wish = heard(home, room, "The typed mark")
    ask = command(home, room, "ask", ASK_3401, "--for", wish)
    inject_letter(home.root, to="thread:work", body="leave it", re=ask)
    assert view(home, ask).state == "answered"


def test_another_shape_given_is_kept_and_a_new_line_names_its_own_merge(ledger):
    home, room = ledger
    wish = heard(home, room, "The typed mark")
    kept = command(home, room, "ask", "Merge owner/repo#12?", "--for", wish, "--answered-by", "reply")
    assert view(home, kept).merges == ""
    ask = command(home, room, "ask", "Merge owner/repo#13?", "--for", wish)
    command(home, room, "wish", ask, "--line", "Merge owner/repo#14 instead?")
    assert view(home, ask).merges == "owner/repo#14"
    command(home, room, "wish", ask, "--line", "owner/repo#14 is on hold, please do not merge.")
    assert view(home, ask).merges == ""


def test_a_question_sent_in_a_letter_is_answered_by_its_merge(ledger):
    home, room = ledger
    wish = heard(home, room, "The typed mark")
    fact = raises.capture(read_facts(home), by="strand:s-aaaa-test", thread="work", main="inbox",
                          body=f"Two things done today.\n\n{ASK_3401}", links=[], ask_for=wish,
                          choices=["Merge #3401", "Leave #3401"])
    assert fact.data["merges"] == "owner/repo#3401"


def test_what_is_not_one_merge_question():
    repo = lambda number: "owner/repo"  # noqa: E731
    for line, kind in (
            ("Do I merge #3395 (green), and who makes the APNs key?", "merge"),  # it asks a second thing
            ("Merge #12 or #13?", "merge"), ("Merge it?", "merge"),
            ("README loop #3289: on hold, please do not merge. Record it again?", None),
            ("#3272 is green and draft. Its proof is one live run. Run it once?", None),
            ("The stack is merged (#12). Grant 3M for the next?", None),
            ("Merge other#12?", None)):  # not the repo this number is known in
        assert raises.merge_of(line, kind, repo) == "", line
    assert raises.merge_of("Merge repo#12?", None, repo) == "owner/repo#12"


# 5: a line that can be read alone

def test_an_ask_too_short_to_name_its_subject_is_refused(ledger):
    home, room = ledger
    wish = heard(home, room, "Free disk space")
    assert "Put the thing asked about" in command(home, room, "ask", "Drop them?", "--for", wish, ok=False)
    with pytest.raises(ValueError, match="Put the thing asked about"):
        raises.capture(read_facts(home), by="strand:s-aaaa-test", thread="work", main="inbox",
                       body="There are 25 Time Machine snapshots, about 77 GB.\n\nDrop them?", links=[], ask_for=wish)
    ask = command(home, room, "ask", "Drop the 25 Time Machine snapshots?", "--for", wish)
    assert "Put the thing asked about" in command(home, room, "wish", ask, "--line", "Drop them?", ok=False)
    # The shortest asks the person answered in the first home, and a number names its subject.
    for line in ("Members: ok?", "Build it like this?", "Shall I merge her PR?", "Merge #12?"):
        raises.alone(line)
