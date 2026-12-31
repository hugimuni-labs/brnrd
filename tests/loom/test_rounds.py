"""A picture or page sent to a person is a round of its wish (self threads/made-screen, step 3).

The round is a ``wish.result`` of kind ``round`` whose ref is the letter that carried the picture.
It rides on ``send --wish W``; with no wish named, the wish the answered letter's says name is
inferred: one writes the round, none writes nothing, two or more refuse.
"""
from pathlib import Path

from brr.loom.runtime.board import compute
from brr.loom.runtime.config import load_config
from brr.loom.runtime.ledger import inject_letter, read_facts
from test_wishes import command, ledger  # noqa: F401 - the fixture
from test_doors import person  # noqa: F401 - the fixture


def _rounds(home):
    return [(f.data["wish"], f.data["ref"], f.data["line"]) for f in read_facts(home)
            if f.kind == "wish.result" and f.data.get("kind") == "round"]


def _said(home, seat, *lines):
    """A letter of his, and the wishes that cite it."""
    letter = inject_letter(home.root, to="thread:work", body="Please: draw the first screen")
    return letter, [command(home, seat, "wish", "new", "--line", line, "--say", letter) for line in lines]


def _picture(tmp_path, name="screen.png"):
    path = tmp_path / name
    path.write_bytes(b"\x89PNG " + name.encode())
    return str(path)


def test_a_picture_sent_with_its_wish_is_a_round_of_it(person, tmp_path):
    home, seat = person
    letter, [wish] = _said(home, seat, "A first screen")
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", _picture(tmp_path), "--wish", wish, "round one")
    assert _rounds(home) == [(wish, ident, "round one")]


def test_with_no_wish_named_the_one_wish_its_letter_says_takes_the_round(person, tmp_path):
    home, seat = person
    letter, [wish] = _said(home, seat, "A first screen")
    first = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", _picture(tmp_path, "one.png"), "round one")
    second = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                     "--attach", _picture(tmp_path, "two.png"), "")
    assert _rounds(home) == [(wish, first, "round one"), (wish, second, "two.png")]


def test_a_picture_whose_letter_no_wish_says_writes_nothing_and_goes(person, tmp_path):
    home, seat = person
    letter = inject_letter(home.root, to="thread:work", body="look at this")
    command(home, seat, "send", "--to", "channel:mine/42", "--re", letter, "--chatter", "seen")
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", _picture(tmp_path), "a picture for fun")
    assert ident and _rounds(home) == []


def test_a_picture_whose_letter_two_wishes_say_is_refused_with_both(person, tmp_path):
    home, seat = person
    letter, wishes = _said(home, seat, "A first screen", "A second screen")
    said = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                   "--attach", _picture(tmp_path), "which one", ok=False)
    assert all(w in said for w in wishes) and "--wish <w-id>" in said
    assert _rounds(home) == []
    # nothing went out
    assert not [p for p in Path(seat).rglob("*.md") if "which one" in p.read_text()]
    command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
            "--attach", _picture(tmp_path), "--wish", wishes[1], "this one")
    assert [w for w, _ref, _line in _rounds(home)] == [wishes[1]]


def test_the_board_carries_the_rounds_on_the_wish(person, tmp_path):
    home, seat = person
    letter, [wish] = _said(home, seat, "A first screen")
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", _picture(tmp_path), "--wish", wish, "round one")
    parts = compute(home, read_facts(home), load_config(home.root), {}, {})
    [row] = [w for w in parts["thread/work"]["wishes"] if w["wish"] == wish]
    assert {"kind": "round", "ref": ident, "line": "round one", "delivered": False}.items() <= next(
        r for r in row["results"] if r["kind"] == "round").items()


def test_a_picture_that_is_no_round_is_never_held_by_the_refusal(person, tmp_path):
    """The refusal is for a round whose wish is ambiguous; a picture that is chatter, or answers nothing, goes."""
    home, seat = person
    letter, _wishes = _said(home, seat, "A first screen", "A second screen")
    assert command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                   "--attach", _picture(tmp_path), "--chatter", "a picture for fun")
    assert command(home, seat, "send", "--to", "channel:mine/42",
                   "--attach", _picture(tmp_path, "loose.png"), "unasked, answering nothing")
    assert command(home, seat, "send", "--to", "channel:mine/42", "--re", letter, "words only, no picture")
    assert _rounds(home) == []


def test_wish_on_a_channel_letter_without_a_picture_does_what_it_did(person, tmp_path):
    """--wish W on a plain letter stamps the wish and writes no result, round or other."""
    home, seat = person
    letter, [wish] = _said(home, seat, "A first screen")
    before = [f for f in read_facts(home) if f.kind == "wish.result"]
    command(home, seat, "send", "--to", "channel:mine/42", "--re", letter, "--wish", wish, "on it")
    facts = read_facts(home)
    assert [f for f in facts if f.kind == "wish.result"] == before
    stamps = [f for f in facts if f.kind == "wish" and f.data.get("wish") == wish]
    assert len(stamps) == 2 and letter in {s["letter"] for s in stamps[-1].data["says"]}


def _page_facts(home):
    return [f for f in read_facts(home) if f.kind == "page"]


def test_a_refused_page_send_publishes_nothing_and_the_retry_publishes_once(person, tmp_path):
    """send --page publishes before the letter is written; an ambiguous round is refused before that."""
    home, seat = person
    config = home.root / "loom/config.toml"
    config.write_text(config.read_text() + 'board_port = "4777"\n')
    letter, wishes = _said(home, seat, "A first screen", "A second screen")
    page = tmp_path / "screen.html"
    page.write_text("<html><p>round one</p></html>")
    said = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                   "--page", str(page), "which one", ok=False)
    assert "--wish <w-id>" in said
    assert _page_facts(home) == [] and _rounds(home) == []
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--page", str(page), "--wish", wishes[0], "this one")
    assert len(_page_facts(home)) == 1
    assert _rounds(home) == [(wishes[0], ident, "this one")]


def test_a_shut_wish_takes_no_round_and_does_not_make_the_letter_ambiguous(person, tmp_path):
    home, seat = person
    letter, (done, open_) = _said(home, seat, "A first screen", "A second screen")
    command(home, seat, "wish", done, "--accept", "word")
    # one shut, one open: the open one takes the round, nothing refused
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", _picture(tmp_path), "round one")
    assert _rounds(home) == [(open_, ident, "round one")]
    command(home, seat, "wish", open_, "--accept", "word")
    # every wish it cites is shut: the picture goes and no round hangs on a closed wish
    assert command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                   "--attach", _picture(tmp_path, "late.png"), "a late picture")
    assert [w for w, _r, _l in _rounds(home)] == [open_]


def test_private_html_attachment_stays_a_file(person, tmp_path):
    home, seat = person
    letter, [wish] = _said(home, seat, "A private interactive file")
    path = tmp_path / "private.html"
    path.write_text("<html><button onclick='alert(1)'>Try</button></html>")
    ident = command(home, seat, "send", "--to", "channel:mine/42", "--re", letter,
                    "--attach", str(path), "--wish", wish, "Your file")
    assert _page_facts(home) == []
    assert _rounds(home) == [(wish, ident, "Your file")]
