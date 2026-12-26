"""A note is a ledger record, not a letter: `send` refuses one where words are owed at a thread.

The inbox of 2026-12-25 rested on a worker's report that it sent as a note to the opener's
thread: the note settled the letter in the ledger and woke nobody. Through the real `send`.
"""

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import waits
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.loom import _ingest
from brr.loom.runtime.port import parse_frontmatter
from brr.loom.runtime.selfrepo import init_self, room
from _step import home_with_install
from test_wake import cli, commit, write_thread

OPEN = "s-aaaa-open"
WORK = "s-aaaa-test"


@pytest.fixture
def two_threads(tmp_path):
    root = tmp_path / "home"
    init_self(root, person="test")
    for name in ("inbox", "work"):
        write_thread(root / "self", name, name.title())
    commit(root / "self", "threads")
    home = home_with_install(root, "aaaa")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    for strand, thread in ((OPEN, "inbox"), (WORK, "work")):
        append(home, Fact(kind="lease", by="loom:aaaa", data={
            "thread": thread, "strand": strand, "gen": 1,
            "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": []}))
    return home, room(home.root, OPEN).parent, room(home.root, WORK).parent


def opener_letter(home, opener_room):
    ident = f"{OPEN}/report-ask"
    append(home, Fact(kind="letter", by=f"strand:{OPEN}", id=ident, data={
        "id": ident, "from": OPEN, "to": "thread:work", "body": "stage two report", "gen": 1}))
    return ident


def out_files(seat):
    return list((seat / "port/out").glob("*.md"))


def test_a_workers_note_to_the_openers_thread_is_refused_and_writes_nothing(two_threads):
    home, opener_room, worker_room = two_threads
    letter = opener_letter(home, opener_room)
    before = [f.id for f in read_facts(home)]
    refused = cli(["send", "--room", str(worker_room), "--re", letter,
                   "--to", "thread:inbox", "--note", "the whole report"])
    assert refused.returncode == 1
    assert "a note is read by nobody; thread:inbox is waiting for words" in refused.stderr
    assert "send the same call without --note, the words as the body" in refused.stderr
    last = refused.stderr.rstrip("\n").splitlines()[-1]
    assert last == '  e.g. brnrd runtime send --re <letter id> --to thread:<thread> "the words"'
    assert out_files(worker_room) == []
    assert [f.id for f in read_facts(home)] == before


def test_the_same_call_as_a_letter_lands_and_meets_the_openers_park(two_threads):
    home, opener_room, worker_room = two_threads
    letter = opener_letter(home, opener_room)
    wish = cli(["wish", "new", "--room", str(opener_room), "--line", "Read the report", "--say", letter])
    assert wish.returncode == 0, wish.stderr
    ident = wish.stdout.strip()
    parked = cli(["wish", ident, "--room", str(opener_room), "--read",
                  "waiting: the worker's report", "--wait", f"letter:{letter}"])
    assert parked.returncode == 0, parked.stderr
    sent = cli(["send", "--room", str(worker_room), "--re", letter,
                "--to", "thread:inbox", "the whole report"])
    assert sent.returncode == 0, sent.stderr
    [path] = out_files(worker_room)
    fields = parse_frontmatter(path.read_text())
    assert fields["kind"] == "letter" and fields["re"] == letter and fields["to"] == "thread:inbox"
    assert "the whole report" in path.read_text()
    _ingest(home)
    facts = read_facts(home)
    before = {f.id for f in facts}
    waits.observe_waits(home, facts, True, {})
    notices = [f for f in read_facts(home) if f.kind == "letter" and f.id not in before]
    assert len(notices) == 1
    assert notices[0].data["to"] == "thread:inbox"
    assert f"{letter} was answered by {sent.stdout.strip()}" in notices[0].data["body"]


def test_a_note_to_the_senders_own_thread_still_works(two_threads):
    home, opener_room, worker_room = two_threads
    letter = opener_letter(home, opener_room)
    sent = cli(["send", "--room", str(worker_room), "--re", letter,
                "--to", "thread:work", "--note", "read it"])
    assert sent.returncode == 0, sent.stderr
    [path] = out_files(worker_room)
    assert parse_frontmatter(path.read_text())["kind"] == "note"
    _ingest(home)
    assert any(f.kind == "note" and f.data.get("re") == letter for f in read_facts(home))


def test_a_settle_note_to_another_thread_is_kept_when_the_letter_owes_no_words(two_threads):
    home, opener_room, worker_room = two_threads
    letter = inject_letter(home.root, to="thread:work", body="thanks")
    sent = cli(["send", "--room", str(worker_room), "--re", letter,
                "--to", "thread:inbox", "--chatter", "--note", "seen"])
    assert sent.returncode == 0, sent.stderr
    [path] = out_files(worker_room)
    assert parse_frontmatter(path.read_text())["kind"] == "note"
