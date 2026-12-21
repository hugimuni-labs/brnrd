"""A done can be a file on the host: stored at --result, carried where the channel takes files."""
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.port import PortError, fact_from_port
from test_wishes import command, heard, ledger  # noqa: F401 - the fixture
from test_doors import person  # noqa: F401 - the fixture


def test_a_host_result_stores_the_bytes_and_records_what_they_are(ledger, tmp_path):
    home, seat = ledger
    ident = heard(home, seat, "A report")
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF the report")
    command(home, seat, "wish", ident, "--result", f"host:{report}", "--line", "The report", "--deliver")
    result = next(f for f in read_facts(home) if f.kind == "wish.result").data
    sha = hashlib.sha256(b"%PDF the report").hexdigest()
    assert result == dict(result, kind="host", ref=str(report.resolve()), sha256=sha, size=15,
                               name="report.pdf", mime="application/pdf", delivered=True)
    # The done is the bytes as delivered, whatever sits at the path later.
    report.write_bytes(b"rewritten")
    assert (home.root / "blobs" / sha).read_bytes() == b"%PDF the report"


def test_a_host_result_refuses_what_is_not_a_file(ledger, tmp_path):
    home, seat = ledger
    ident = heard(home, seat, "A report")
    for ref in (str(tmp_path), str(tmp_path / "missing")):
        said = command(home, seat, "wish", ident, "--result", f"host:{ref}", "--line", "x", ok=False)
        assert "no regular file" in said
    assert not any(f.kind == "wish.result" for f in read_facts(home))


def test_the_delivery_letter_names_the_file_and_stamps_it(monkeypatch, tmp_path):
    import brr.loom.runtime.port as port
    import brr.loom.runtime.project as project
    import brr.loom.runtime.verbs_loom as verbs_loom
    from brr.loom.runtime import verbs_wishes
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.wishes import Say
    sent = []
    monkeypatch.setattr(verbs_wishes, "read_facts", lambda home: [])
    monkeypatch.setattr(project, "reply_channels", lambda facts, home: {"L1": "channel:mine/42"})
    monkeypatch.setattr(port, "write_send", lambda room, **kw: sent.append(kw))
    monkeypatch.setattr(verbs_loom, "_room", lambda raw: tmp_path / "s-aaaa-work")
    monkeypatch.setattr(verbs_wishes, "strand_of_room", lambda room: "s-aaaa-work")
    wish = SimpleNamespace(id="w-want", line="A report", sender="person", says=[Say("L1")], needs={})
    sha = "ab" * 32
    verbs_wishes._tell_delivered(Home(tmp_path), SimpleNamespace(room=None), wish, dict(
        kind="host", ref="/h/report.pdf", line="The report", sha256=sha, size=1258291, name="report.pdf"), "inbox", "wish.result:report")
    assert sent[0]["body"] == ("delivered &w-want: A report\nThe report: /h/report.pdf\n"
                               f"file: report.pdf · 1.2 MB · sha256 {sha}\n"
                               "Reply ok to accept, or say what is off.\n")
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.board import letters_of
    # The lease is stamped first: a letter stamped before its strand's lease has
    # no holder and is not accepted (main went red on a slow runner, 2026-12-21).
    lease = Fact(kind="lease", by="loom:aaaa", data={"thread": "work", "strand": "s-aaaa-work", "gen": 1})
    fact = fact_from_port(dict(kind="letter", id="s-aaaa-work/report", to=sent[0]["to"],
                               body=sent[0]["body"], delivery_receipt=sent[0]["delivery_receipt"]),
                          "s-aaaa-work", 1)
    rows, _ = letters_of([lease, fact])
    assert rows[0]["delivery_receipt"] == "wish.result:report"
    assert sent[0]["attach"] == f"{sha} report.pdf"
    assert sent[0]["receipt"] is True  # it passes the door under the wish's grant


def test_the_loom_takes_a_file_only_on_a_channel_letter_from_its_store(tmp_path):
    room = tmp_path / "home" / "rooms" / "s-aaaa-work"
    room.mkdir(parents=True)
    sha = hashlib.sha256(b"x").hexdigest()
    letter = dict(kind="letter", id="s-aaaa-work/abcde", to="channel:mine/42", body="hi",
                  attach=f"{sha} x.txt")
    with pytest.raises(PortError, match="no blob"):
        fact_from_port(letter, "s-aaaa-work", 1, room=room)
    (tmp_path / "home" / "blobs").mkdir()
    (tmp_path / "home" / "blobs" / sha).write_bytes(b"x")
    assert fact_from_port(letter, "s-aaaa-work", 1, room=room).data["attach"] == f"{sha} x.txt"
    with pytest.raises(PortError, match="only on a letter to a channel"):
        fact_from_port(dict(letter, to="thread:other"), "s-aaaa-work", 1, room=room)
    with pytest.raises(PortError, match="expected <sha256> <name>"):
        fact_from_port(dict(letter, attach="../../etc/passwd x"), "s-aaaa-work", 1, room=room)


def test_a_chat_receipt_for_a_file_in_the_persons_folder_reads_as_their_path(monkeypatch, tmp_path):
    """A stranger's first task (threads/first-task): the receipt said the full path twice,
    the second time as the loom's own check. In a chat it is ~/… once."""
    import brr.loom.runtime.port as port
    import brr.loom.runtime.project as project
    import brr.loom.runtime.verbs_loom as verbs_loom
    from brr.loom.runtime import verbs_wishes
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.wishes import Say
    sent = []
    monkeypatch.setattr(verbs_wishes, "read_facts", lambda home: [])
    monkeypatch.setattr(project, "reply_channels", lambda facts, home: {"L1": "channel:mine/42"})
    monkeypatch.setattr(port, "write_send", lambda room, **kw: sent.append(kw))
    monkeypatch.setattr(verbs_loom, "_room", lambda raw: tmp_path / "s-aaaa-work")
    monkeypatch.setattr(verbs_wishes, "strand_of_room", lambda room: "s-aaaa-work")
    monkeypatch.setattr(verbs_wishes.Path, "home", classmethod(lambda cls: Path("/Users/dana")))
    wish = SimpleNamespace(id="w-want", line="A recap", sender="person", says=[Say("L1")], needs={})
    ref = "/Users/dana/Documents/halvard/recap.md"
    verbs_wishes._tell_delivered(Home(tmp_path), SimpleNamespace(room=None), wish, dict(
        kind="file", ref=ref, line="The recap", verified=f"{ref} is on this machine"), "inbox")
    assert sent[0]["body"] == ("delivered &w-want: A recap\nThe recap: ~/Documents/halvard/recap.md\n"
                               "Reply ok to accept, or say what is off.\n")


def test_send_attach_stores_the_file_and_a_file_to_a_person_keeps_the_mark(person, monkeypatch, tmp_path):
    from brr.loom.runtime import audit, mark
    from brr.loom.runtime.port import parse_frontmatter
    home, seat = person
    picture = tmp_path / "board.png"
    picture.write_bytes(b"\x89PNG board")
    sha = hashlib.sha256(b"\x89PNG board").hexdigest()
    writer = audit.Writer(home, doors=True)
    try:
        monkeypatch.setenv(mark.MARKS, "1")
        said = command(home, seat, "send", "--to", "channel:mine/42", "--attach", str(picture), "unmarked", ok=False)
        assert "refused at the door" in said
        assert "a file goes only on a letter to a channel" in command(
            home, seat, "send", "--to", "thread:work", "--attach", str(picture), "x", ok=False)
        monkeypatch.setenv(audit.SAY, "change · picture to Ada · l-1 · say sorry")
        ident = command(home, seat, "send", "--to", "channel:mine/42", "--attach", str(picture), "the board")
    finally:
        writer.close()
    [letter] = [parse_frontmatter(p.read_text()) for p in Path(seat).rglob("*.md")
                if "attach:" in p.read_text() and ident.rpartition("/")[2] in p.read_text()]
    assert letter["attach"] == f"{sha} board.png" and letter["to"] == "channel:mine/42"
    assert (home.root / "blobs" / sha).read_bytes() == b"\x89PNG board"


def test_generated_file_url_receipt_keeps_delivery_details(monkeypatch, tmp_path):
    from brr.loom.runtime import cost, needs, port, verbs_loom, verbs_wishes
    from brr.loom.runtime.home import Home

    sent = []
    monkeypatch.setattr(verbs_wishes, "_delivery_target", lambda *args: "channel:mine/42")
    monkeypatch.setattr(verbs_loom, "_room", lambda raw: tmp_path / "s-aaaa-work")
    monkeypatch.setattr(verbs_wishes, "strand_of_room", lambda room: "s-aaaa-work")
    monkeypatch.setattr(port, "write_send", lambda room, **kw: sent.append(kw))
    monkeypatch.setattr(needs, "delivery_line", lambda wish, rows: "Still open: confirm how the proposal will be reviewed.")
    monkeypatch.setattr(cost, "line", lambda data: "Cost: 2 minutes")

    import json
    fixture = Path(__file__).parents[2] / "src/frontend/e2e/chat-delivery.fixture.json"
    delivery = json.loads(fixture.read_text())
    wish = SimpleNamespace(id=delivery["wish"], line=delivery["title"], sender="person", needs={})
    result = {
        "kind": "file",
        "ref": delivery["ref"],
        "line": delivery["summary"],
        "cost": {"wall_s": 120},
        "verified": "The document opens and the proposal includes a review checklist.",
        "weakened": "The deployment itself still needs an independent check.",
    }
    verbs_wishes._tell_delivered(
        Home(tmp_path), SimpleNamespace(room=None), wish, result, "inbox", delivery["delivery_id"])
    assert sent[0]["delivery_receipt"] == delivery["delivery_id"]
    assert sent[0]["body"] == delivery["body"]
