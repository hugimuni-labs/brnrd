"""Bulk disposal must stop at a plausible answer, through the real reply verb."""
import json
import shlex
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import fact_from_port
from brr.loom.runtime.wishes import wishes
from test_requests_raises import TO, channel, person_wish, sent
from test_wishes import command, ledger  # noqa: F401


def carried(home, seat, line, *, raised=False, rec="", card="", age=0, born=None, ident="w-aaaaaaaaaaaa"):
    channel(home)
    root = person_wish(home, seat, "Record a clean setup")
    append(home, Fact(id=ident, kind="wish", by="strand:s-aaaa-test",
                      at=born or (datetime.now(timezone.utc) - timedelta(hours=age)).isoformat(), data={
        "wish": ident, "thread": "work", "from": "resident", "parent": root,
        "line": line, "rec": rec, "says": [],
    }))
    if card:
        first = command(home, seat, "send", "--to", TO, f"{card} &{ident}")
        append(home, fact_from_port(sent(seat, first), "s-aaaa-test", 1))
    body = f"Still open: &{ident}" if raised else "The morning status."
    parent = command(home, seat, "send", "--to", TO, body)
    append(home, fact_from_port(sent(seat, parent), "s-aaaa-test", 1))
    return parent, ident


def test_yellowcat_letter_requires_its_own_verdict_but_unrelated_letters_pass(ledger):
    # Copied from the ledger: 2026-12-11 16:16Z and the ask's 12-08 card line.
    case = json.loads((Path(__file__).parent / "fixtures/yellowcat-answer.json").read_text())
    home, seat = ledger
    parent, ask = carried(home, seat, case["line"], ident=case["ask_id"])
    reply = inject_letter(home.root, to="thread:work", body=case["body"], re=parent)
    before = list((seat / "port/out").iterdir())
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                      "--not-answer", "all", "I will check.", ok=False)
    assert ask in refused and case["line"] in refused and "yellowcat" in refused.lower()
    assert f"--answer {ask}" in refused and f"--not-answer {ask}" in refused
    assert list((seat / "port/out").iterdir()) == before
    explicit = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                       "--not-answer", ask, "The commands were for maintenance; setup permission is separate.")
    assert sent(seat, explicit)["not_answer"] == ask
    append(home, fact_from_port(sent(seat, explicit), "s-aaaa-test", 1))
    assert wishes(read_facts(home))[ask].open
    unrelated = inject_letter(home.root, to="thread:work", re=parent,
                              body="I have done the update. What do you plan to do next?")
    passed = command(home, seat, "send", "--re", unrelated, "--to", TO, "--chatter",
                     "--not-answer", "all", "I will check the dashboard.")
    assert sent(seat, passed)["not_answer"] == ask
    # An explicit answer still stamps the person's letter and removes the obligation.
    command(home, seat, "send", "--re", reply, "--to", TO, "--answer", ask,
            "The clean setup is authorized.")
    assert wishes(read_facts(home))[ask].answer == reply


def test_a_direct_raise_needs_a_verdict_even_without_shared_words(ledger):
    home, seat = ledger
    parent, ask = carried(home, seat, "May I rename it?", raised=True)
    reply = inject_letter(home.root, to="thread:work", body="Go ahead.", re=parent)
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                      "--not-answer", "all", "Understood.", ok=False)
    assert ask in refused and "raised" in refused and "May I rename it?" in refused
    result = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                     "--not-answer", ask, "That permission referred to another rename.")
    assert sent(seat, result)["not_answer"] == ask


def test_with_no_verdict_flag_only_the_direct_raise_is_asked_for(ledger):
    """12805 stays caught with no flag at all: the ask the answered letter itself raised is listed
    alone and the reply is refused; the older ask that letter only carried is left open unasked."""
    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    old = "w-bbbbbbbbbbbb"
    append(home, Fact(id=old, kind="wish", by="strand:s-aaaa-test",
                      at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(), data={
        "wish": old, "thread": "work", "from": "resident", "parent": root, "line": "Cut alpha?", "says": []}))
    parent, ask = carried(home, seat, "May I rename it?", raised=True)
    assert sent(seat, parent)["links"].split() == [ask] and sent(seat, parent)["about"].split() == [old]
    reply = inject_letter(home.root, to="thread:work", body="Go ahead.", re=parent)
    before = list((seat / "port/out").iterdir())
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter", "Understood.", ok=False)
    assert "carried 1 open ask(s)" in refused and "--wish <ask>" in refused and f"--not-answer {ask}" in refused
    assert [line.split()[0] for line in refused.splitlines() if line.startswith("  w-")] == [ask]
    assert old not in refused and list((seat / "port/out").iterdir()) == before
    result = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                     "--not-answer", ask, "That permission referred to another rename.")
    assert sorted(sent(seat, result)["not_answer"].split()) == sorted([ask, old])


@pytest.mark.parametrize("source", ["rec", "card"])
def test_distinctive_card_words_require_review(ledger, source):
    home, seat = ledger
    parent, ask = carried(home, seat, "May I proceed?", **{source: "Rotate the Yellowcat credential."})
    reply = inject_letter(home.root, to="thread:work", body="yellowcat is ready", re=parent)
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                      "--not-answer", "all", "Understood.", ok=False)
    assert ask in refused and "yellowcat" in refused.lower()
    # Explicit per-ask review and bulk review of the remaining asks can coexist.
    result = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                     "--not-answer", ask, "--not-answer", "all", "This concerns the other credential.")
    assert sent(seat, result)["not_answer"] == ask


@pytest.mark.parametrize(("line", "body", "age", "raised"), [
    ("Good question about the review", "Good question, small change", 0, False),
    ("Review the small change", "Review, small change", 0, False),
    ("Rotate Yellowcat", "Yellowcat is ready", 49, False),
])
def test_bulk_review_ignores_common_words_and_stale_asks(ledger, line, body, age, raised):
    home, seat = ledger
    parent, ask = carried(home, seat, line, age=age, raised=raised)
    reply = inject_letter(home.root, to="thread:work", re=parent, body=body)
    result = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                     "--not-answer", "all", "I will check.")
    assert sent(seat, result)["not_answer"] == ask


def test_plausible_refusal_prints_runnable_reply(ledger):
    home, seat = ledger
    parent, ask = carried(home, seat, "Rotate Yellowcat")
    reply = inject_letter(home.root, to="thread:work", re=parent, body="Yellowcat is ready")
    body = "I'll check; this concerns another machine."
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                      "--not-answer", "all", "--", body, ok=False)
    retry = shlex.split(next(line.strip() for line in refused.splitlines()
                             if line.strip().startswith("brnrd runtime send ")))
    from test_wake import cli
    result = cli(retry[2:])
    assert result.returncode == 0, result.stderr
    message = sent(seat, result.stdout.strip())
    assert message["not_answer"] == ask
    assert message["body"] == body


@pytest.mark.parametrize(("age", "born", "raised", "body"), [
    (49, None, True, "Go ahead"),
    (0, "2026-01-01T00:00:00", False, "Yellowcat is ready"),
])
def test_bulk_review_preserves_direct_raises_and_unknown_age(ledger, age, born, raised, body):
    home, seat = ledger
    parent, ask = carried(home, seat, "Rotate Yellowcat", age=age, born=born, raised=raised)
    reply = inject_letter(home.root, to="thread:work", re=parent, body=body)
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter",
                      "--not-answer", "all", "I will check.", ok=False)
    assert "cannot dismiss a plausible answer" in refused
    assert f"--answer {ask}" in refused
