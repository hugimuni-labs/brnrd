"""#3077: an ask the person answered in their own letter closes on that letter, without a second confirmation."""
from io import StringIO

from brr.loom.runtime.ask_actions import apply_ask_action, resident_close
from brr.loom.runtime.ledger import inject_letter, read_facts
from brr.loom.runtime.selfrepo import run_wake

from test_wishes import command, heard, ledger, view  # noqa: F401 - ledger is a fixture


def choice_ask(home, seat):
    parent = heard(home, seat, "File the issue")
    return parent, command(home, seat, "ask", "Which account files it?", "--for", parent,
                           "--ask-type", "choice", "--rec", "StrayUnicorn")


def test_a_choice_ask_closes_on_the_persons_letter_with_no_granting_step(ledger):
    home, seat = ledger
    _, ask = choice_ask(home, seat)
    letter = inject_letter(home.root, to="thread:inbox", body="file as StrayUnicorn")
    out = command(home, seat, "wish", ask, "--met", "letter:" + letter)
    assert out == f"{ask} · answered in {letter}"
    closed = view(home, ask)
    assert (closed.state, closed.open, closed.answer) == ("answered", False, letter)
    assert not closed.results
    assert resident_close(closed)["ref"] == letter
    # A second stamp is a no-op on a closed ask, never a second verdict.
    before = read_facts(home)
    assert command(home, seat, "wish", ask, "--met", "letter:" + letter) == f"{ask} · answered"
    assert read_facts(home) == before


def test_the_board_undo_reopens_the_ask(ledger):
    home, seat = ledger
    _, ask = choice_ask(home, seat)
    letter = inject_letter(home.root, to="thread:inbox", body="file as StrayUnicorn")
    command(home, seat, "wish", ask, "--met", "letter:" + letter)
    close = view(home, ask).verdict["id"]
    apply_ask_action(home, ask, "reopen", request_id="undo-1", close=close)
    reopened = view(home, ask)
    assert reopened.open and reopened.answer == "" and reopened.verdict is None
    notices = [f for f in read_facts(home) if f.kind == "letter" and "undid your close" in f.data.get("body", "")]
    assert len(notices) == 1 and letter in notices[0].data["body"]


def test_only_the_persons_own_later_letter_answers(ledger):
    home, seat = ledger
    early = inject_letter(home.root, to="thread:inbox", body="file as StrayUnicorn")
    parent, ask = choice_ask(home, seat)
    assert "written before" in command(home, seat, "wish", ask, "--met", "letter:" + early, ok=False)
    assert "no such letter" in command(home, seat, "wish", ask, "--met", "letter:nope", ok=False)
    assert "letter:<id>" in command(home, seat, "wish", ask, "--met", "pr:#12", ok=False)
    assert "--need <n>" in command(home, seat, "wish", parent, "--met", "letter:" + early, ok=False)
    assert view(home, ask).open


def test_an_action_ask_still_closes_only_on_a_checked_act_or_done(ledger):
    home, seat = ledger
    parent = heard(home, seat, "Use Grok")
    ask = command(home, seat, "ask", "Log in to Grok", "--for", parent,
                  "--ask-type", "action", "--step", "grok login")
    letter = inject_letter(home.root, to="thread:inbox", body="I have no Grok account")
    refused = command(home, seat, "wish", ask, "--met", "letter:" + letter, ok=False)
    assert "--accept act" in refused
    assert view(home, ask).open


def test_the_wake_lists_the_persons_letters_since_an_open_ask(ledger):
    home, seat = ledger
    inject_letter(home.root, to="thread:inbox", body="an older letter")
    _, ask = choice_ask(home, seat)
    letter = inject_letter(home.root, to="thread:inbox", body="file as StrayUnicorn")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    line = next(row for row in text.splitlines() if "wrote since it was asked" in row)
    assert "file as StrayUnicorn" in line and "an older letter" not in line
    assert f"wish {ask} --met letter:<id>" in line
    command(home, seat, "wish", ask, "--met", "letter:" + letter)
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    assert "wrote since it was asked" not in output.getvalue()
