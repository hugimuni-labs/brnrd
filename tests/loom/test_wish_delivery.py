"""A wish receipt follows the opener's grant through the real send and wish verbs."""
from dataclasses import replace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _ingest
from brr.loom.runtime.selfrepo import room
from brr.loom.runtime.wishes import wishes
from test_reply_address import _relayed
from test_wake import cli, commit
from test_wishes import command, heard, ledger  # noqa: F401 - fixture


def _seat(home, thread, strand, gen=1):
    clone = room(home.root, strand)
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": strand, "gen": gen,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    return clone.parent


@pytest.mark.parametrize(("route", "target"), [
    ("opener", "thread:work"),
    ("grant", "channel:relay/telegram:42"),
    ("face", "channel:relay/telegram:42"),
    ("person", "channel:relay/telegram:42"),
])
def test_delivery_reaches_only_its_authorized_recipient(ledger, route, target):
    home, opener = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["relay"]\n')
    face = route == "face"
    seat = _seat(home, "inbox", "s-aaaa-face") if face else opener
    if route == "person":
        self_dir = home.root / "self"
        page = self_dir / "threads/work/README.md"
        page.write_text(page.read_text().replace("tense: plan\n", "tense: plan\nopened-by: person:test\n"))
        commit(self_dir, "Record person as work opener")
    source, letter = _relayed("telegram")
    append(home, source)
    append(home, replace(letter, data=dict(letter.data, to="thread:inbox" if face else "thread:work")))
    ident = command(home, seat, "wish", "new", "--line", "A result", "--say", letter.id)
    if route in {"opener", "grant"}:
        grant = ["--may-deliver"] if route == "grant" else []
        command(home, opener, "send", "--to", "thread:worker", "--wish", ident, *grant, "Do the work")
        # The delivery body reads its grant from the ledger, even in a later generation.
        seat = _seat(home, "worker", "s-aaaa-worker", gen=2)

    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"])
    assert result.returncode == 0, result.stderr
    _ingest(home)
    facts = read_facts(home)
    assert wishes(facts)[ident].state == "delivered"
    receipts = [f for f in facts if f.kind == "letter" and
                f.data.get("body", "").startswith(f"delivered &{ident}:")]
    assert [receipt.data["to"] for receipt in receipts] == [target]
    if route == "opener":
        assert result.stderr.strip() == (
            "delivered to work, not to the person: the opener did not grant delivery")
        assert "Reply ok" not in receipts[0].data["body"]
    else:
        assert "Reply ok" in receipts[0].data["body"]


def test_delivery_permission_cannot_be_added_to_an_existing_thread(ledger):
    home, opener = ledger
    error = command(home, opener, "send", "--to", "thread:other", "--may-deliver", "Do the work", ok=False)
    assert "--may-deliver is only for opening a new thread" in error


def test_resident_wish_receipt_reaches_its_opener(ledger):
    home, opener = ledger
    parent = heard(home, opener, "Parent work")
    ident = command(home, opener, "wish", "new", "--line", "Do the work",
                    "--parent", parent, "--from", "resident")
    command(home, opener, "send", "--to", "thread:worker", "--wish", ident, "Do the work")
    assert wishes(read_facts(home))[ident].sender == "resident"
    seat = _seat(home, "worker", "s-aaaa-worker")

    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"])
    assert result.returncode == 0, result.stderr
    _ingest(home)
    receipts = [f for f in read_facts(home) if f.kind == "letter" and
                f.data.get("body", "").startswith(f"delivered &{ident}:")]
    assert [receipt.data["to"] for receipt in receipts] == ["thread:work"]
    assert "Reply ok" not in receipts[0].data["body"]


def test_person_wish_without_a_reply_channel_reports_no_send(ledger):
    home, seat = ledger
    self_dir = home.root / "self"
    page = self_dir / "threads/work/README.md"
    page.write_text(page.read_text().replace("tense: plan\n", "tense: plan\nopened-by: person:test\n"))
    commit(self_dir, "Record person as work opener")
    ident = heard(home, seat, "Do the work")
    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"])
    assert result.returncode == 0, result.stderr
    assert "not delivered: no reply channel for the wish" in result.stdout.splitlines()


def test_implied_close_sends_one_line_and_keeps_the_resident_as_writer(ledger):
    from brr.loom.runtime.ask_actions import apply_ask_action, resident_close

    home, _ = ledger
    seat = _seat(home, "inbox", "s-aaaa-face")
    (home.root / "loom/config.toml").write_text('connectors = ["relay"]\n')
    source, letter = _relayed("telegram")
    append(home, source)
    append(home, replace(letter, data=dict(letter.data, to="thread:inbox")))
    ident = command(home, seat, "wish", "new", "--line", "A result", "--say", letter.id)
    command(home, seat, "wish", ident, "--result", "url:https://example.com/result",
            "--line", "Finished", "--deliver")

    for _ in range(2):
        command(home, seat, "wish", ident, "--accept", "implied", "--ref", "Checked on the phone")
        _ingest(home)
    facts = read_facts(home)
    close = resident_close(wishes(facts)[ident])
    assert close and close["ref"] == "Checked on the phone" and close["writer"] == "strand:s-aaaa-face"
    [receipt] = [f for f in facts if f.kind == "letter" and f.data.get("body", "").startswith("I closed")]
    assert receipt.data["to"] == "channel:relay/telegram:42"
    assert receipt.data["body"] == f"I closed &{ident} (A result) because it was done. Say if it needs more work."

    for request in ("first", "first", "second"):
        apply_ask_action(home, ident, "reopen", request_id=request, close=close["id"])
    facts = read_facts(home)
    assert wishes(facts)[ident].state == "delivered"
    assert sum(f.kind == "wish.reopened" for f in facts) == 1
    [wake] = [f for f in facts if f.kind == "letter" and f.data.get("body", "").startswith("The person reopened")]
    assert wake.data["to"] == "thread:inbox" and wake.data["links"] == [ident]

    command(home, seat, "wish", ident, "--accept", "implied", "--ref", "Checked again")
    apply_ask_action(home, ident, "reopen", request_id="first", close=close["id"])
    assert wishes(read_facts(home))[ident].state == "accepted"
