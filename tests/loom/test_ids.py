"""Every id the loom prints is taken back, and a miss shows the closest (self threads/linking, step 1)."""
import shlex
from datetime import datetime, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import ids
from brr.loom.runtime.grants import letter_for
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import parse_frontmatter
from brr.loom.runtime.wishes import wishes
from test_wishes import command, heard, ledger  # noqa: F401  (fixture)
from test_doors import person  # noqa: F401  (fixture)

DRAFT = ("letter:cloud:loom:Gurio:draft-06e43337-ad01-47cf-9648-b5335432617c-"
         "d5ed1ab6460b22e317c204e8ae46d238522f421e6500e6a42efa3d0e6ccd86d1")
OTHER = ("letter:cloud:loom:Gurio:draft-0727a844-ad01-47cf-9648-b5335432617c-"
         "aaaa1ab6460b22e317c204e8ae46d238522f421e6500e6a42efa3d0e6ccd86d1")
LETTERS = {DRAFT: "make it so", OTHER: "and this", "s-ae66-jpqlgq/6looq": "design v2",
           "cloud:telegram:1:4243": "say yes"}


@pytest.mark.parametrize("raw, want", [
    (DRAFT, DRAFT),                       # the whole 120-character id
    ("draft-06e43337", DRAFT),            # the short draft the board prints
    ("draft-06e4", DRAFT),                # a unique prefix of it
    ("s-ae66-jpqlgq/6looq", "s-ae66-jpqlgq/6looq"),
    ("6looq", "s-ae66-jpqlgq/6looq"),     # the stem
    ("4243", "cloud:telegram:1:4243"),    # a Telegram number
])
def test_every_printed_form_names_its_letter(raw, want):
    assert ids.resolve(LETTERS, raw, "letter") == want


def test_a_form_naming_two_is_refused_with_both():
    with pytest.raises(ValueError) as refused:
        ids.resolve(LETTERS, "draft-0", "letter")
    text = str(refused.value)
    assert "names 2 letters" in text and DRAFT in text and OTHER in text


def test_a_miss_shows_the_three_closest_with_their_lines():
    with pytest.raises(ValueError) as refused:
        ids.resolve(LETTERS, "6loqo", "letter")
    lines = str(refused.value).splitlines()
    assert lines[0] == "no letter 6loqo; closest:"
    assert lines[1] == "  s-ae66-jpqlgq/6looq · design v2" and len(lines) == 4


def test_a_short_prefix_names_nothing():
    assert ids.matches(LETTERS, "draft") == []


def test_send_refuses_an_unknown_wish_with_the_closest(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    later = inject_letter(home.root, to="thread:work", body="and the footer")
    typo = ident[:-2] + ("zz" if not ident.endswith("zz") else "yy")
    refused = command(home, seat, "send", "--re", later, "--to", "thread:other",
                      "--wish", typo, "--no-need", "on it", ok=False)
    assert f"no wish {typo}; closest:" in refused and f"  {ident} · Make the landing" in refused
    assert not list((seat / "port/out").glob("*.md"))


def test_send_and_wish_take_a_wish_prefix(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    later = inject_letter(home.root, to="thread:work", body="thanks")
    command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident[:8], "--no-need", "ok")
    assert any(say.letter == later for say in wishes(read_facts(home))[ident].says)
    assert ident in command(home, seat, "wish", ident[:8])
    refused = command(home, seat, "wish", "w-nothere", ok=False)
    assert "no wish w-nothere; closest:" in refused and ident in refused


def _board_letter(home, ident, body, sender="p-test"):
    append(home, Fact(kind="letter", by=f"person:{sender}", id=ident,
                      data={"id": ident, "to": "thread:work", "body": body, "from": sender}))


def test_send_re_takes_the_short_draft_and_records_the_whole_id(ledger):
    home, seat = ledger
    _board_letter(home, DRAFT, "a board letter")
    letter = command(home, seat, "send", "--re", "draft-06e43337", "--to", "thread:other", "--chatter", "ok")
    sent = parse_frontmatter((seat / "port/out" / (letter.split("/")[1] + ".md")).read_text())
    assert sent["re"] == DRAFT and sent["chatter"] == DRAFT


def test_send_re_refuses_a_letter_form_that_names_none(ledger):
    home, seat = ledger
    _board_letter(home, DRAFT, "a board letter")
    refused = command(home, seat, "send", "--re", "draft-06e43338", "--to", "thread:other", "--chatter", "ok",
                      ok=False)
    assert "no letter draft-06e43338; closest:" in refused and DRAFT in refused


def test_one_refusal_lists_everything_missing_and_its_command_goes(person, monkeypatch):
    """The mark and the disposition, both, in one refusal; the corrected line goes once filled."""
    home, seat = person
    append(home, Fact(kind="letter", by="loom:aaaa", id="cloud:telegram:1:4243",
                      at=datetime.now(timezone.utc).isoformat(),
                      data={"id": "cloud:telegram:1:4243", "body": "say yes", "from": "person:test",
                            "to": "thread:inbox"}))
    monkeypatch.setenv("BRNRD_MARKS", "1")
    refused = command(home, seat, "send", "--re", "4243", "--to", "channel:mine/42", "yes", ok=False)
    assert "send: 2 things missing:" in refused
    assert "refused at the door" in refused and "no disposition yet" in refused
    line = refused.split("every flag in place (fill each <…>):\n  ", 1)[1].splitlines()[0]
    words = shlex.split(line)
    assert words[0].startswith("BRNRD_SAY=final · reply on cloud:telegram:1:4243")
    assert words[1:4] == ["brnrd", "runtime", "send"] and "--wish" in words and "--need" in words
    filled = words[4:]
    at = filled.index("<w-id>")
    filled[at:at + 3] = ["new:say yes"]  # a new wish: its line is what the letter asks, no --need
    monkeypatch.setenv("BRNRD_SAY", words[0].split("=", 1)[1])
    assert command(home, seat, *words[3:4], *filled)


def test_the_need_goes_after_its_wish_in_the_corrected_command(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    later = inject_letter(home.root, to="thread:work", body="Keep the headline")
    refused = command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident, "on it",
                      ok=False)
    line = refused.split("every flag in place (fill each <…>):\n  ", 1)[1].splitlines()[0]
    words = shlex.split(line)
    at = words.index("--wish")
    assert words[at + 1:at + 4] == [ident, "--need", "<words>"]
    words[at + 3] = "the headline"
    assert command(home, seat, *words[2:])


def test_a_mark_cites_the_short_draft_of_an_owner_letter():
    now = datetime.now(timezone.utc).isoformat()
    facts = [Fact(kind="letter", by="loom:aaaa", id=i, at=now,
                  data={"id": i, "body": b, "from": "person:arseni"}) for i, b in ((DRAFT, "merge it"), (OTHER, "x"))]
    owner = {"person:arseni"}
    assert letter_for(facts, "draft-06e43337", owner).letter == DRAFT
    assert letter_for(facts, "draft-0", owner) is None  # two letters: neither
