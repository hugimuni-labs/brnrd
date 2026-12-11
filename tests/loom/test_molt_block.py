"""A person's block on the molt, through the real verbs."""

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ask_actions import apply_ask_action
from brr.loom.runtime.blocks import standing
from brr.loom.runtime.board import Parts
from brr.loom.runtime.config import load_config
from brr.loom.runtime.connector import addressed, ingest
from brr.loom.runtime.home import mint
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import fact_from_port, parse_frontmatter
from brr.loom.runtime.wishes import wishes
from test_wishes import cli, command, heard, ledger  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def no_ambient_room(monkeypatch):
    monkeypatch.delenv("BRNRD_ROOM", raising=False)
    monkeypatch.setenv("BRNRD_THREAD", "work")


def molt(seat):
    return cli(["molt", "--room", str(seat), "--why", "context is heavy"])


def say(home, body="Do not molt until this is settled", **more):
    return inject_letter(home.root, to="thread:work", body=body, **more)


def blocked_on_ask(home, seat):
    """A wish, an ask for it, and the person's letter blocking the molt on the ask."""
    wish = heard(home, seat, "Ship the thing")
    ask = command(home, seat, "ask", "Delete the old data?", "--for", wish, "--rec", "yes")
    command(home, seat, "wish", wish, "--left", "wait for the answer")
    letter = say(home)
    block = command(home, seat, "block", "--cites", letter, "--until", ask)
    return wish, ask, letter, block


def test_a_blocked_molt_is_refused_and_says_what_it_waits_on(ledger):
    home, seat = ledger
    _, ask, letter, block = blocked_on_ask(home, seat)
    for result in (molt(seat), cli(["molt", "--room", str(seat), "--why", "x", "--fresh"])):
        assert result.returncode == 1
        for said in (block, ask, letter, "Delete the old data?", "blocked by a person"):
            assert said in result.stderr
        assert "molt --carry" not in result.stderr
    assert not list((seat / "port/out").glob("*.md"))


def test_the_persons_answer_lifts_it_and_the_molt_goes(ledger):
    home, seat = ledger
    wish, ask, *_ = blocked_on_ask(home, seat)
    say(home, "Yes, delete it", re=ask)
    command(home, seat, "wish", wish, "--left", "delete it")
    result = molt(seat)
    assert result.returncode == 0, result.stderr
    assert standing(read_facts(home)) == []


def test_nothing_the_resident_or_another_person_does_lifts_it(ledger):
    home, seat = ledger
    wish, ask, *_, block = blocked_on_ask(home, seat)
    yes = say(home, "sounds fine, I think")
    command(home, seat, "wish", ask, "--say", yes, "--no-need")
    command(home, seat, "wish", ask, "--result", "url:https://example.com", "--line", "done", "--deliver")
    command(home, seat, "wish", ask, "--accept", "word", "--ref", yes)
    say(home, "yes", re=ask, sender="p-someone")
    assert "is not a body's to run" in command(home, seat, "block", "--lift", block, ok=False)
    command(home, seat, "wish", wish, "--left", "still waiting")
    result = molt(seat)
    assert result.returncode == 1 and block in result.stderr


def test_a_wish_block_lifts_on_the_persons_accept_not_a_reply(ledger):
    home, seat = ledger
    wish = heard(home, seat, "Ship the thing")
    command(home, seat, "wish", wish, "--left", "ship")
    letter = say(home)
    command(home, seat, "block", "--cites", letter, "--until", wish)
    say(home, "not yet", re=wish)
    command(home, seat, "wish", wish, "--accept", "word", "--ref", letter)
    assert molt(seat).returncode == 1
    # The board's agree writes the verdict in the person's name.
    append(home, Fact(kind="wish.verdict", by="person:p-test", id="wish.verdict:" + mint(12), data={
        "wish": wish, "as": "accepted", "evidence": "word", "ref": letter}))
    assert standing(read_facts(home)) == []
    result = molt(seat)
    assert result.returncode == 0, result.stderr


def test_the_operator_lifts_it_from_outside_a_room(ledger):
    home, seat = ledger
    wish, *_, block = blocked_on_ask(home, seat)
    assert block in command(home, seat, "block", person=True)
    command(home, seat, "block", "--lift", block, person=True)
    assert standing(read_facts(home)) == []
    assert molt(seat).returncode == 0


def test_a_block_naming_the_unknown_is_refused_when_set(ledger):
    home, seat = ledger
    wish = heard(home, seat, "Ship the thing")
    letter = say(home)
    assert "no such ask or wish" in command(
        home, seat, "block", "--cites", letter, "--until", "w-nothing", ok=False)
    assert "no such letter" in command(
        home, seat, "block", "--cites", "p-test/nothing", "--until", wish, ok=False)
    append(home, Fact(kind="letter", by="strand:s-aaaa-test", id="s-aaaa-test/own", data={
        "id": "s-aaaa-test/own", "to": "thread:work", "body": "block myself", "from": "s-aaaa-test"}))
    assert "not a person's letter" in command(
        home, seat, "block", "--cites", "s-aaaa-test/own", "--until", wish, ok=False)
    assert standing(read_facts(home)) == []


def person_home(home):
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')


def telegram(home, native, body="Hold the molt", **more):
    ingest(home, "mine", dict(id=native, kind="letter", to="channel:mine/42",
                              body=body, thread="work", **{"from": "mine:42"}, **more), [])
    return f"letter:mine:{native}"


def asked(home, seat, *shape):
    """The real path: ``ask`` mails them, the loom takes the mail and the platform receipts it."""
    wish = heard(home, seat, "Ship the thing")
    ask = command(home, seat, "ask", "Delete the old data?", "--for", wish, "--rec", "yes", *shape)
    command(home, seat, "wish", wish, "--left", "wait for the answer")
    [path] = (seat / "port/out").glob("*.md")
    mail = fact_from_port(parse_frontmatter(path.read_text()), "s-aaaa-test", 1, room=seat)
    path.unlink()
    append(home, mail)
    append(home, Fact(kind="speech.part", by="loom:aaaa", id="part:1", data={
        "key": mail.data["id"], "channel": mail.data["to"], "receipt": {"message_id": "42:900"}}))
    return wish, ask, mail


def test_only_a_reply_to_the_message_that_asked_lifts_it(ledger):
    home, seat = ledger
    person_home(home)
    _, ask, mail = asked(home, seat)
    letter = telegram(home, "1")
    said = cli(["block", "--room", str(seat), "--cites", letter, "--until", ask])
    assert said.returncode == 0, said.stderr
    assert "reply to the message that asked" in said.stderr and "Tell them" in said.stderr
    telegram(home, "2", "yes")
    assert standing(read_facts(home))
    assert "even a plain yes" in molt(seat).stderr
    reply = telegram(home, "3", "yes", re="42:900")
    [landed] = [f for f in read_facts(home) if f.id == reply]
    assert landed.data["re"] == mail.data["id"] != ask
    assert standing(read_facts(home)) == []


def test_an_ask_no_message_carries_says_there_is_nothing_to_reply_to(ledger):
    home, seat = ledger
    *_, block = blocked_on_ask(home, seat)  # no channel, so the ask mails nobody
    said = molt(seat).stderr
    assert "nothing to reply to" in said and f"block --lift {block}" in said


@pytest.mark.parametrize("kind,action", [("action", "done"), ("action", "decline"), ("choice", "your-call")])
def test_a_board_press_on_a_typed_ask_lifts_it(ledger, kind, action):
    home, seat = ledger
    person_home(home)
    shape = ["--ask-type", kind] + (["--step", "Open it"] if kind == "action" else [])
    _, ask, _ = asked(home, seat, *shape)
    command(home, seat, "block", "--cites", telegram(home, "1"), "--until", ask)
    presentation = wishes(read_facts(home))[ask].presentation
    source = Fact(kind="source", by="loom:aaaa", id="source:mine:press", data={
        "from": "person:ada", "to": "thread:work", "channel": "channel:mine/42",
        "label": {"taint": False, "audience": ["self"]}, "presentation": presentation})
    apply_ask_action(home, ask, action, request_id=source.id, source=source)
    assert standing(read_facts(home)) == []


def test_a_board_verdict_on_the_ask_lifts_it(ledger):
    home, seat = ledger
    person_home(home)
    _, ask, _ = asked(home, seat)
    command(home, seat, "block", "--cites", telegram(home, "1"), "--until", ask)
    Parts(home, lambda: load_config(home.root), person="ada").send("agreed", wish=ask, verdict="agree")
    [drop] = (home.root / "loom/connectors/mine/state/in").glob("*.md")
    ingest(home, "mine", addressed("mine", parse_frontmatter(drop.read_text())), [])
    assert standing(read_facts(home)) == []
