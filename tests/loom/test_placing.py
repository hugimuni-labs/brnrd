"""Placing a person's letter on a wish (linking design, step 2): reply and quote signals warn on a
pick they disagree with, a new wish carries a "same as?" offer, and --same-as merges it."""
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import fact_from_port, parse_frontmatter
from brr.loom.runtime.placing import quotes, signals
from brr.loom.runtime.wishes import wishes
from test_wake import cli
from test_wishes import command, heard, ledger  # noqa: F401  (fixture)


def _ours(home, seat, re, wish, body):
    """Our reply on ``wish`` to the person letter ``re``; returns its letter id."""
    sent = cli(["send", "--room", str(seat), "--to", "thread:other", "--re", re, "--wish", wish, "--no-need", body])
    assert sent.returncode == 0, sent.stderr
    # The loom ingests a send's port file at its next boundary; here, by hand.
    port = seat / "port/out" / (sent.stdout.strip().split("/")[1] + ".md")
    fact = fact_from_port(parse_frontmatter(port.read_text()), "s-aaaa-test", 1)
    append(home, fact)
    return str(fact.data["id"])


def _new(home, seat, re, line):
    sent = cli(["send", "--room", str(seat), "--to", "thread:other", "--re", re, "--wish", f"new:{line}", "ok"])
    assert sent.returncode == 0, sent.stderr
    return next(w.id for w in wishes(read_facts(home)).values() if w.line == line), sent.stderr


def test_a_reply_to_our_letter_places_it_on_that_letters_wish(ledger):
    home, seat = ledger
    old = heard(home, seat, "Hovered column holds still")
    first = inject_letter(home.root, to="thread:work", body="and keep it pinned")
    ours = _ours(home, seat, first, old, "Pinned, on the hovered column.")
    reply = inject_letter(home.root, to="thread:work", body="yes, that", re=ours)
    assert [(s.kind, s.letter, s.wishes) for s in signals(read_facts(home), reply)] == [("reply", ours, (old,))]
    new, said = _new(home, seat, reply, "Something else")
    assert f"{reply} tied to {new}, but it replies to {ours}, on {old}: if it belongs there, --wish {old}" in said
    # A signal alone never offers "same as?": a reply given a new wish changed the subject (k9qvw).
    assert "same as?" not in said and wishes(read_facts(home))[new].same == []


def test_a_pick_the_signal_agrees_with_is_silent(ledger):
    home, seat = ledger
    old = heard(home, seat, "Hovered column holds still")
    first = inject_letter(home.root, to="thread:work", body="and keep it pinned")
    ours = _ours(home, seat, first, old, "Pinned, on the hovered column.")
    reply = inject_letter(home.root, to="thread:work", body="yes, that", re=ours)
    sent = cli(["send", "--room", str(seat), "--to", "thread:other", "--re", reply, "--wish", old, "--no-need", "ok"])
    assert sent.returncode == 0, sent.stderr
    assert "tied to" not in sent.stderr and "same as?" not in sent.stderr


def test_a_quote_of_our_words_places_it(ledger):
    home, seat = ledger
    old = heard(home, seat, "Hovered column holds still")
    first = inject_letter(home.root, to="thread:work", body="and keep it pinned")
    ours = _ours(home, seat, first, old, "The column now stays pinned while you hover it.")
    quoting = inject_letter(home.root, to="thread:work", body="> stays pinned while you hover it\n\ngood, ship")
    assert [(s.kind, s.letter, s.wishes) for s in signals(read_facts(home), quoting)] == [("quote", ours, (old,))]
    # A quote too short to place anything, or one of nobody's words, is no signal.
    assert quotes("> ok\nfine") == []
    stray = inject_letter(home.root, to="thread:work", body="> words nobody here ever wrote down\nhm")
    assert signals(read_facts(home), stray) == []


def test_words_alone_offer_but_never_warn(ledger):
    home, seat = ledger
    old = heard(home, seat, "Hovered column holds still")
    letter = inject_letter(home.root, to="thread:work", body="the hovered column jumps again")
    new, said = _new(home, seat, letter, "Hovered column holds still on scroll too")
    assert "tied to" not in said
    assert f"same as? new {new} may be {old}" in said
    # Headlines sharing only three words, or only the letter's words, offer nothing (replay, k9qvw).
    near = inject_letter(home.root, to="thread:work", body="hovered column holds still, but the badge?")
    badge, quiet = _new(home, seat, near, "Hovered column badge holds")
    assert "same as?" not in quiet and wishes(read_facts(home))[badge].same == []
    # Nothing near it: no offer, nothing written.
    alone = inject_letter(home.root, to="thread:work", body="buy bread")
    lone, quiet = _new(home, seat, alone, "Bread")
    assert "same as?" not in quiet and wishes(read_facts(home))[lone].same == []


def test_same_as_moves_the_letters_and_closes_the_duplicate(ledger):
    home, seat = ledger
    old = heard(home, seat, "Hovered column holds still")
    letter = inject_letter(home.root, to="thread:work", body="the hovered column jumps again")
    new, _ = _new(home, seat, letter, "Hovered column holds still on scroll too")
    # On the board, the open duplicate carries its offer; once merged, the verdict names the kept wish.
    from brr.loom.runtime.board import letters_of
    entry = {e["wish"]: e for e in letters_of(read_facts(home))[1]}
    assert entry[new]["same"] == [{"wish": old, "line": "Hovered column holds still"}]
    assert "same" not in entry[old]
    assert command(home, seat, "wish", new, "--same-as", old) == old
    entry = {e["wish"]: e for e in letters_of(read_facts(home))[1]}
    assert entry[new]["verdict"]["same_as"] == old and "same" not in entry[new]
    # The resident merged on its own judgement, not on a word of his: implied.
    assert entry[new]["verdict"]["evidence"] == "implied"
    found = wishes(read_facts(home))
    assert letter in {s.letter for s in found[old].says}
    assert found[new].state == "dropped" and found[new].same_as == old and found[old].open
    # Twice, onto itself, or onto a shut wish: refused, nothing written.
    assert "dropped already" in command(home, seat, "wish", new, "--same-as", old, ok=False)
    other = inject_letter(home.root, to="thread:work", body="another hovered column note")
    third, _ = _new(home, seat, other, "Third")
    assert "is itself" in command(home, seat, "wish", third, "--same-as", third, ok=False)
    assert "is dropped" in command(home, seat, "wish", third, "--same-as", new, ok=False)
    assert "takes no other wish change" in command(home, seat, "wish", third, "--same-as", old,
                                                   "--line", "x", ok=False)
