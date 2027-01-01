"""brnrd.dev composer letters arrive over the relay as letters on their thread."""

from __future__ import annotations

import pytest

import connector_support as relay
from brr.loom.runtime.ledger import read_facts
from test_loom_relay import FakeClient, home, kinds  # noqa: F401  (fixture)


# The reply_to POST /v1/dashboard/loom/letters enqueues (source="web").
def composer(ident="ev_w1", *, thread="first", text="please look", body=None, login="arseni"):
    reply_to = {"platform": "loom", "thread": thread, "message_id": ident, "user_id": login}
    if body is not None:
        reply_to["body"] = body
    return {"event_id": ident, "body": text, "source": "web", "reply_to": reply_to, "attachments": []}


@pytest.fixture
def owner(home):
    person = home.root / "self" / "people" / "arseni"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text('channels = ["relay:loom:arseni"]\n')
    return home


@pytest.mark.parametrize("body", [None, "claude/opus"])
def test_composer_letter_lands_on_its_thread_from_the_owner_once(owner, body):
    client = FakeClient([composer(body=body)], cursor=1)
    relay.pull_once(owner, client, 0)
    relay.pull_once(owner, client, 0)
    source, = kinds(owner, "source")
    letter, = [fact for fact in kinds(owner, "letter") if not fact.data.get("notice")]
    assert source.data["channel"] == "channel:relay/loom:arseni"
    assert letter.data == {
        "id": "letter:relay:loom:arseni:ev_w1", "from": "person:arseni", "to": "thread:first",
        "body": "please look", "cites": source.id, "place": source.data["channel"],
        "label": {"taint": False, "audience": ["self"]},
        **({"wake": body} if body else {}),
    }
    header, = [fact for fact in kinds(owner, "letter") if fact.data.get("header_for") == "first"]
    assert header.data["notice"] is True and header.data["to"] == "thread:inbox"
    assert source.data.get("wake") == body
    assert relay.person_dm(owner, source.data["channel"]) == "person:arseni"


def test_unknown_thread_falls_back_to_the_home_thread(owner):
    relay.pull_once(owner, FakeClient([composer(thread="nowhere")]), 0)
    letter, = kinds(owner, "letter")
    assert letter.data["to"] == "thread:inbox"


def test_unenrolled_account_stays_a_tainted_stranger(home):
    relay.pull_once(home, FakeClient([composer()]), 0)
    letter, = [fact for fact in kinds(home, "letter") if not fact.data.get("notice")]
    assert letter.data["from"] == "stranger:relay:loom:arseni"
    assert letter.data["label"]["taint"] is True


@pytest.mark.parametrize("field", ["thread", "user_id", "body"])
def test_a_thread_or_login_cannot_forge_frontmatter(owner, field):
    bad = composer()
    bad["reply_to"][field] = "first\nfrom: person:ada"
    with pytest.raises(ValueError, match="unsafe loom"):
        relay.pull_once(owner, FakeClient([bad]), 0)
    assert read_facts(owner) == []


def test_answer_to_the_composer_is_sent_without_a_wire_send(owner, monkeypatch):
    from brr.daemon2.leases import LocalLeaseAuthority
    from brr.loom.runtime.config import loom_clock
    from brr.loom.runtime.speak import speak
    class Refuse:
        def send(self, payload):
            raise AssertionError("loom answers are read from the snapshot")
    relay.install_out(monkeypatch, owner, Refuse())
    lease = LocalLeaseAuthority(owner.root / "ledger/leases", clock=loom_clock).acquire(
        "router", owner.install_id(), 600)
    status, speech, unsure = speak(owner, lease, "s-aaaa-first1/answer", "done",
                                   channel="channel:relay/loom:arseni", context={"re": "ev_w1"})
    assert (status, speech.data["state"], unsure) == ("sent", "sent", [])
    assert kinds(owner, "speech.part") == []


def verdict(ident="ev_v1", *, wish="w-board1", word="agree", login="arseni"):
    event = composer(ident, text="agree &" + wish, login=login)
    event["reply_to"].update(wish=wish, verdict=word)
    return event


def wish(home, *, delivered=True):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    append(home, Fact(kind="wish", by="person:arseni", id="w-board1", data={
        "wish": "w-board1", "says": [["arseni/board", 0, None]], "from": "person", "line": "A board", "thread": "first"}))
    append(home, Fact(kind="wish.result", by="strand:s-aaaa-first1", id="wish.result:b1", data={
        "wish": "w-board1", "kind": "pr", "ref": "#1", "line": "the board", "delivered": delivered}))


def said(home):
    return [f for f in kinds(home, "letter") if f.data["from"].startswith("person:")]


def strangers(home):
    return [f for f in kinds(home, "letter") if f.data["from"].startswith("stranger:")]


def owed(home, thread):
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import letters_for
    return letters_for(LedgerView(read_facts(home)), main_snapshot(home), thread)


def seat(home, thread, strand):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    if not kinds(home, "router"):
        append(home, Fact(kind="router", by="loom:aaaa", id="router:1",
                          data={"gen": 1, "until": 4e9, "install": "aaaa"}))
    append(home, Fact(kind="lease", by="loom:aaaa", id=f"lease:{thread}:1",
                      data={"thread": thread, "strand": strand, "gen": 1, "router_gen": 1, "install": "aaaa"}))


def show(home, strand, letters):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    append(home, Fact(kind="shown", by=f"strand:{strand}", id=f"{strand}/shown",
                      data={"strand": strand, "gen": 1, "ids": [f.id for f in letters]}))


# The local board (threads/live-board/board.py) writes every letter to the inbox;
# brnrd.dev writes the thread its composer was open on. Either way the wish decides.
@pytest.mark.parametrize("given_on", ["inbox", "second"])
def test_an_agree_is_a_notice_on_the_wishs_thread_and_the_inbox_owed_by_nobody(owner, given_on):
    wish(owner)
    event = verdict()
    event["reply_to"]["thread"] = given_on
    relay.pull_once(owner, FakeClient([event]), 0)
    letter, = said(owner)
    assert letter.data["to"] == "thread:first"
    assert kinds(owner, "wish.verdict")[0].data["as"] == "accepted"
    first, = owed(owner, "first")
    inbox, = owed(owner, "inbox")
    assert owed(owner, "second") == []
    for notice in (first, inbox):
        assert notice.data["from"] == "loom" and notice.data["notice"] is True
        assert notice.data["body"].startswith('verdict: agree on w-board1 "A board" from person:arseni')
        assert "nothing owed" in notice.data["body"]
    # Shown once to a body on its thread, a notice is done; the other still waits for its reader.
    seat(owner, "first", "s-aaaa-first1")
    show(owner, "s-aaaa-first1", [first])
    assert owed(owner, "first") == [] and owed(owner, "inbox") == [inbox]


def test_an_agree_on_a_settled_thread_reaches_the_inbox_once(owner):
    # Live, 2026-12-02: the notice to the closed thread climbed to the inbox and
    # sat beside the inbox's own, the same verdict twice.
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import active_owners
    wish(owner)
    readme = owner.thread_dir("first") / "README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled"))
    relay.pull_once(owner, FakeClient([verdict()]), 0)
    assert kinds(owner, "wish.verdict")[0].data["as"] == "accepted"
    notices = [f for f in kinds(owner, "letter") if f.data.get("notice") and "verdict: agree" in f.data["body"]]
    assert [f.data["to"] for f in notices] == ["thread:inbox"]
    assert [f.action for f in active_owners(read_facts(owner), main_snapshot(owner)) if f.action == "climb"] == []
    assert owed(owner, "inbox") == notices


def test_a_correct_is_owed_on_the_wishs_thread_and_only_noticed_by_the_inbox(owner):
    wish(owner)
    event = verdict(word="correct")
    event["reply_to"]["thread"] = "inbox"
    relay.pull_once(owner, FakeClient([event]), 0)
    letter, = said(owner)
    assert owed(owner, "first") == [letter]
    notice, = owed(owner, "inbox")
    assert notice.data["notice"] is True and "the letter is owed on thread first" in notice.data["body"]
    seat(owner, "first", "s-aaaa-first1")
    show(owner, "s-aaaa-first1", [letter])
    seat(owner, "inbox", "s-aaaa-inbox1")
    show(owner, "s-aaaa-inbox1", [notice])
    assert owed(owner, "first") == [letter]  # shown is not answered: his correction still asks for work
    assert owed(owner, "inbox") == []


def test_a_correct_on_a_settled_thread_is_owed_by_the_inbox(owner):
    # Silence settles a thread whose wishes are only delivered; the router skips
    # closed threads, so his correction would otherwise wait on nobody.
    wish(owner)
    readme = owner.thread_dir("first") / "README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled"))
    relay.pull_once(owner, FakeClient([verdict(word="correct")]), 0)
    notice, = owed(owner, "inbox")
    assert notice.data["from"] == "loom" and "thread first is settled" in notice.data["body"]
    seat(owner, "inbox", "s-aaaa-inbox1")
    show(owner, "s-aaaa-inbox1", [notice])
    assert owed(owner, "inbox") == [notice]  # shown is not answered: it asks for work


def test_a_correct_on_a_settled_thread_climbs_to_its_open_opener_alone(owner):
    wish(owner)
    readme = owner.thread_dir("first") / "README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled\nopened-by: thread:second"))
    relay.pull_once(owner, FakeClient([verdict(word="correct")]), 0)
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import active_owners
    letter, = said(owner)
    fate, = [f for f in active_owners(read_facts(owner), main_snapshot(owner)) if f.letter.id == letter.id]
    assert (fate.action, fate.thread) == ("climb", "second")  # the router lands it there
    notice, = owed(owner, "inbox")  # the passive notice of a correct, as on any thread
    assert notice.data["notice"] is True and "owed on thread first" in notice.data["body"]


def test_a_verdict_on_an_inbox_wish_is_one_notice_there(owner):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    append(owner, Fact(kind="wish", by="person:arseni", id="w-board1", data={
        "wish": "w-board1", "says": [["arseni/board", 0, None]], "from": "person", "line": "A board", "thread": "inbox"}))
    relay.pull_once(owner, FakeClient([verdict(), verdict("ev_v2", word="correct")]), 0)
    agree, correct = said(owner)
    notice, = (f for f in kinds(owner, "letter") if f.data["from"] == "loom")
    assert notice.data["body"].startswith("verdict: agree")
    assert set(f.id for f in owed(owner, "inbox")) == {notice.id, correct.id}


def test_an_owners_agree_on_a_delivered_wish_accepts_it_once(owner):
    wish(owner)
    relay.pull_once(owner, FakeClient([verdict()]), 0)
    letter, = said(owner)
    fact, = kinds(owner, "wish.verdict")
    assert (fact.id, fact.by) == (f"wish.verdict:{letter.id}", "person:arseni")
    assert fact.data == {"wish": "w-board1", "as": "accepted", "evidence": "word", "ref": letter.id}
    # The relay forgets it delivered the event: the same drop is drained again.
    (relay.directories(owner)[1] / "messages.json").unlink()
    relay.pull_once(owner, FakeClient([verdict()]), 0)
    assert len(said(owner)) == len(kinds(owner, "wish.verdict")) == 1
    assert len(kinds(owner, "letter")) == 3  # his agree and one notice each to first and inbox


def test_a_strangers_agree_or_an_undelivered_wish_accepts_nothing(home, owner):
    wish(owner, delivered=False)
    relay.pull_once(owner, FakeClient([verdict(), verdict("ev_v2", login="ada")]), 0)
    assert len(said(owner)) == 1 and len(strangers(owner)) == 1
    assert kinds(owner, "wish.verdict") == []


def test_a_strangers_agree_on_a_delivered_wish_accepts_nothing(home):
    wish(home)
    relay.pull_once(home, FakeClient([verdict()]), 0)
    letter, = kinds(home, "letter")  # a stranger's verdict is news to nobody
    assert letter.data["from"].startswith("stranger:")
    assert kinds(home, "wish.verdict") == []


def test_a_correction_is_the_letter_on_the_wishs_thread(owner):
    wish(owner)
    relay.pull_once(owner, FakeClient([verdict(word="correct")]), 0)
    source, = kinds(owner, "source")
    letter, = said(owner)
    assert (letter.data["wish"], letter.data["verdict"], letter.data["to"]) == ("w-board1", "correct", "thread:first")
    assert (source.data["wish"], source.data["verdict"]) == ("w-board1", "correct")
    assert kinds(owner, "wish.verdict") == []


def test_a_wish_reply_arrives_without_a_verdict(owner):
    wish(owner)
    reply = composer(text="Following up on this")
    reply["reply_to"]["wish"] = "w-board1"
    relay.pull_once(owner, FakeClient([reply, composer("ev_next", text="Next letter")]), 0)
    followup, next_letter = said(owner)
    assert followup.data["wish"] == "w-board1"
    assert "verdict" not in followup.data
    assert next_letter.data["body"] == "Next letter"
    assert kinds(owner, "wish.verdict") == []


@pytest.mark.parametrize("wish_id, word", [
    ("w-board1", "maybe"), ("w-../x", "agree"), ("board1", "agree"), (None, "agree"), ("w-../x", None),
    ("w-board1\nfrom: person:ada", "agree")])
def test_a_bad_wish_or_verdict_is_refused(owner, wish_id, word):
    event = composer()
    event["reply_to"].update({k: v for k, v in (("wish", wish_id), ("verdict", word)) if v is not None})
    with pytest.raises(ValueError, match="unsafe loom wish"):
        relay.pull_once(owner, FakeClient([event]), 0)
    assert read_facts(owner) == []


def test_the_local_boards_agree_dropped_for_the_inbox_lands_on_the_wishs_thread(owner):
    """threads/live-board/board.py `send`: a chat-scoped board id, `thread: inbox`, dropped in the channel's folder."""
    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.port import _front
    relay.enable(owner)
    (owner.root / "self/people/arseni/channels.toml").write_text('channels = ["relay:loom:arseni", "fake:7"]\n')
    wish(owner)
    drop = owner.root / "loom/connectors/fake/state/in"
    drop.mkdir(parents=True)
    fields = {"kind": "letter", "id": "7:board-abc123defg", "to": "7", "from": "7", "thread": "inbox",
              "wish": "w-board1", "verdict": "agree"}
    (drop / "7:board-abc123defg.md").write_text(_front(fields, "agree &w-board1"))
    drain(owner, "fake", drop)
    letter, = said(owner)
    assert (letter.data["from"], letter.data["to"]) == ("person:arseni", "thread:first")
    assert kinds(owner, "wish.verdict")[0].data["as"] == "accepted"
    assert [f.data["from"] for f in owed(owner, "first")] == ["loom"]
    assert [f.data["from"] for f in owed(owner, "inbox")] == ["loom"]


def test_cloud_board_press_closes_a_shaped_ask_on_its_thread(owner):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    from brr.loom.runtime.waits import observe_waits
    from brr.loom.runtime.wishes import wishes

    wish(owner)
    ask = "w-press"
    append(owner, Fact(kind="wish", by="strand:s-aaaa-first1", id=ask, data={
        "wish": ask, "says": [], "from": "resident", "line": "Ready?", "thread": "first",
        "parent": "w-board1", "answered_by": "press"}))
    relay.pull_once(owner, FakeClient([verdict(wish=ask)]), 0)
    observe_waits(owner, read_facts(owner), True)
    assert wishes(read_facts(owner))[ask].state == "answered"
    [closure] = owed(owner, "first")
    assert closure.data["body"].startswith(f"closed &{ask}: board press agree (letter:relay:loom:")
    assert owed(owner, "inbox") == []


@pytest.mark.parametrize("thread", ["inbox", "first"])
@pytest.mark.parametrize("answered_by", ["reply", "press"])
def test_typed_agree_answer_stays_owed_on_the_asking_thread(owner, thread, answered_by):
    """Replay the 2026-12-11 19:33Z composer shape, through real intake and ownership."""
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    from brr.loom.runtime.waits import observe_waits
    from brr.loom.runtime.wishes import wishes

    ask = "w-leads"
    wish(owner)
    append(owner, Fact(kind="wish", by="strand:s-aaaa-inbox1", id=ask, data={
        "wish": ask, "says": [], "from": "resident", "line": "Which leads?", "thread": thread,
        "parent": "w-board1", "answered_by": answered_by}))
    text = "Use the two drafted nudges. Leave the other leads for tomorrow.\nI will handle the meetings."
    event = verdict(wish=ask)
    event["body"] = text
    event["reply_to"]["thread"] = "second"
    relay.pull_once(owner, FakeClient([event]), 0)
    observe_waits(owner, read_facts(owner), True)
    letter, = said(owner)
    assert letter.data["to"] == "thread:" + thread and letter.data["body"] == text
    assert letter in owed(owner, thread)
    assert not any(f.data.get("re") == letter.id for f in kinds(owner, "note"))
    assert wishes(read_facts(owner))[ask].state == "answered"
    if thread != "inbox":
        notice, = owed(owner, "inbox")
        assert text.splitlines()[0] in notice.data["body"]
    seat(owner, thread, "s-aaaa-reader1")
    show(owner, "s-aaaa-reader1", owed(owner, thread))
    assert letter in owed(owner, thread)  # reading is not replying


@pytest.mark.parametrize("text", ["", "agree &w-board1", "done &w-board1", "ok", "OK!!!", "Okay…",
                                  "YES!", "👍", "👍️!", "Use both &w-board1"])
def test_button_equivalent_agrees_remain_passive(owner, text):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append

    wish(owner)
    append(owner, Fact(kind="wish", by="strand:s-aaaa-first1", id="wish:choices:1", data={
        "wish": "w-board1", "says": [], "from": "person", "line": "A board", "thread": "first",
        "choices": ["Use both"]}))
    event = verdict()
    event["body"] = text
    relay.pull_once(owner, FakeClient([event]), 0)
    letter, = said(owner)
    assert all(f.data["from"] == "loom" for f in owed(owner, "first"))
    assert any(f.data.get("re") == letter.id for f in kinds(owner, "note"))
    assert kinds(owner, "wish.verdict")[0].data["as"] == "accepted"


@pytest.mark.parametrize("text", ["Yes, it works 👌", "ok, but wait", "👍 use both", "Do it &w-other"])
def test_agree_with_more_than_acknowledgement_is_owed_and_still_accepts(owner, text):
    wish(owner)
    event = verdict()
    event["body"] = text
    relay.pull_once(owner, FakeClient([event]), 0)
    letter, = said(owner)
    assert letter in owed(owner, "first")
    assert any(text in f.data["body"] for f in owed(owner, "inbox"))
    assert kinds(owner, "wish.verdict")[0].data["as"] == "accepted"


def test_delivery_scope_survives_relay_and_controls_acceptance(owner):
    wish(owner)
    old = verdict("ev_old")
    old["reply_to"]["delivery_id"] = "wish.result:previous"
    current = verdict("ev_current")
    current["reply_to"]["delivery_id"] = "wish.result:b1"
    relay.pull_once(owner, FakeClient([old, current]), 0)
    earlier, later = said(owner)
    assert earlier.data["delivery_id"] == "wish.result:previous"
    assert "verdict" not in earlier.data
    accepted, = kinds(owner, "wish.verdict")
    assert accepted.data["delivery_id"] == later.data["delivery_id"] == "wish.result:b1"
    assert accepted.data["ref"] == later.id


def test_a_composer_reply_binds_to_a_letter_that_went_out_on_telegram(owner):
    """The board's ``re`` is a ledger letter id: written in the conversation it goes to that letter's thread
    with ``re`` set, whatever door the letter left by; from a thread on screen it stays there."""
    from test_loom_relay import speak
    answered = speak(owner, "s-aaaa-second", "second", chat="relay/telegram:42")
    chat = composer("ev_r1", thread="inbox", text="the left one")
    chat["reply_to"]["re"] = answered
    here = composer("ev_r2", thread="first", text="and here")
    here["reply_to"]["re"] = answered
    relay.pull_once(owner, FakeClient([chat, here]), 0)
    first, second = said(owner)
    assert (first.data["re"], first.data["to"]) == (answered, "thread:second")
    assert (second.data["re"], second.data["to"]) == (answered, "thread:first")


def test_a_composer_reply_to_no_letter_lands_unbound_and_an_unsafe_one_is_refused(owner):
    unknown = composer("ev_u1", thread="inbox")
    unknown["reply_to"]["re"] = "s-aaaa-gone/zz"
    relay.pull_once(owner, FakeClient([unknown]), 0)
    letter, = said(owner)
    assert "re" not in letter.data and letter.data["to"] == "thread:inbox"
    bad = composer("ev_u2")
    bad["reply_to"]["re"] = "x\nfrom: person:ada"
    with pytest.raises(ValueError, match="unsafe loom re"):
        relay.pull_once(owner, FakeClient([bad]), 0)


def test_desk_reference_is_context_even_when_the_words_are_yes(owner):
    wish(owner)
    event = composer(thread="inbox", text="yes")
    desk = {"about": {"kind": "result", "id": "wish.result:b1", "label": "Guide", "thread": "first"}}
    event["reply_to"].update(desk=desk, from_draft="discussion")
    relay.pull_once(owner, FakeClient([event]), 0)
    letter, = said(owner)
    assert letter.data["to"] == "thread:inbox" and letter.data["desk"] == desk
    assert not {"re", "wish", "verdict", "links"}.intersection(letter.data)
    assert not kinds(owner, "wish.verdict")


def test_desk_destination_lost_after_admission_preserves_unsent_text(owner):
    event = composer(thread="gone", text="check the report")
    event["reply_to"].update(desk={}, from_draft="review")
    with pytest.raises(ValueError, match="desk thread unavailable"):
        relay.pull_once(owner, FakeClient([event]), 0)
    assert not said(owner)
    saved, = kinds(owner, "draft")
    assert saved.data["thread"] == "gone" and saved.data["body"] == event["body"]
    from brr.loom.runtime.drafts import board_drafts
    projected, = board_drafts(read_facts(owner), saved.by.removeprefix("person:"), [])["drafts"]
    assert projected["desk"] == {} and projected["thread"] == "gone"
