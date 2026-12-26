"""An ask names the wish it unblocks, and waits on its thread's opener: real verbs."""
import json
import shutil
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.config import load_config
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.lifecycle import main_snapshot
from brr.loom.runtime.registry import UndeclaredFact
from brr.loom.runtime.selfrepo import room
from brr.loom.runtime import snapshot
from brr.loom.runtime.wishes import Wish, waits_on, wishes
from test_wake import cli
from test_wishes import command, ledger, view  # noqa: F401  (ledger is a fixture)

FIXTURE = Path(__file__).parent / "fixtures" / "live-wishes-2026-10-20.jsonl"


def turns(home):
    doc = snapshot.assemble(home, read_facts(home), load_config(home.root))
    return {t["id"]: (t["turn"], t.get("waits_on")) for t in doc["threads"]}


def child(home, seat, thread, strand):
    """Open <thread> from the seat's thread for a wish, and lease a strand on it."""
    line = f"Split out {thread}"
    command(home, seat, "send", "--to", f"thread:{thread}", "--wish", f"new:{line}", "Fresh")
    wish = next(w.id for w in wishes(read_facts(home)).values() if w.line == line)
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": strand, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    return wish, room(home.root, strand).parent


def test_an_ask_without_the_wish_it_unblocks_is_refused(ledger):
    home, seat = ledger
    letter = inject_letter(home.root, to="thread:work", body="Please decide")
    root = command(home, seat, "wish", "new", "--line", "Decide", "--say", letter)
    stderr = command(home, seat, "wish", "new", "--from", "resident", "--line", "Need you here", "--say", letter, ok=False)
    assert "ask --for <wish>" in stderr
    raw = Fact(kind="wish", by="strand:s-aaaa-test", id="w-rawask", data={
        "wish": "w-rawask", "says": [[letter, 0, None]], "from": "resident", "line": "x", "thread": "work"})
    with pytest.raises(UndeclaredFact, match="ask --for <wish>"):
        append(home, raw)
    # A touch cannot turn a parentless wish into an ask either.
    assert "ask --for <wish>" in command(home, seat, "wish", root, "--from", "resident", ok=False)
    assert view(home, root).sender == "person"
    ask = command(home, seat, "wish", "new", "--from", "resident", "--line", "Need you here", "--parent", root)
    assert view(home, ask).parent == root
    assert set(wishes(read_facts(home))) == {root, ask}


def test_ask_writes_the_wish_and_its_recommendation(ledger):
    home, seat = ledger
    letter = inject_letter(home.root, to="thread:work", body="Please decide")
    root = command(home, seat, "wish", "new", "--line", "Decide", "--say", letter)
    ask = command(home, seat, "ask", "Pick a name", "--for", root, "--rec", "Call it loom")
    made = view(home, ask)
    assert (made.sender, made.parent, made.thread, made.line) == ("resident", root, "work", "Pick a name")
    # The rec is the asker's proposal: it never reads as an answer.
    assert (made.state, made.reading, made.reads, made.rec) == ("heard", "", [], "Call it loom")
    assert made.origin == "said"
    bare = command(home, seat, "ask", "Pick a colour", "--for", root)
    assert view(home, bare).state == "heard"
    assert "no wish w-missing" in command(home, seat, "ask", "Which half first?", "--for", "w-missing", ok=False)
    assert "--home" in command(home, seat, "ask", "Which half first?", "--for", root, "--home", str(home.root), ok=False)
    outside = cli(["ask", "Which half first?", "--for", root, "--home", str(home.root)])
    assert outside.returncode == 1 and "only a strand asks" in outside.stderr
    assert cli(["ask", "x", "--room", str(seat)]).returncode == 2
    assert len(wishes(read_facts(home))) == 3


def mail(seat, ident):
    """The letters a seat sent that carry an ask id."""
    out = seat / "port" / "out"
    return [p.read_text() for p in sorted(out.iterdir()) if ident in p.read_text()] if out.exists() else []


def test_an_ask_waits_on_the_opener_until_it_asks_onward(ledger):
    home, seat = ledger
    wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    ask = command(home, mid, "ask", "Which half first?", "--for", wish)
    assert view(home, ask).thread == "mid"
    # The wait wakes its head: one letter to work, carrying the ask id.
    [letter] = mail(mid, ask)
    assert "to: thread:work" in letter and "Which half first?" in letter
    # mid was opened by work, and work has not asked anyone: work's turn, not the person's.
    assert turns(home)["mid"][0] != "yours"
    assert turns(home)["mid"][1] == ["thread:work"]
    assert f"{ask} · heard · Which half first? · - · their word moves: thread:work" in command(home, seat, "asks")
    assert "their word moves: thread:work" in command(home, seat, "wishes")
    onward = command(home, seat, "ask", "Which half first?", "--for", ask, "--rec", "the parser")
    assert mail(seat, onward) == []  # work's head is the operator: no thread to wake.
    # work asked onward for mid's ask; work has no opener on record, so both wait on the operator.
    assert turns(home)["mid"] == ("yours", ["operator"])
    assert turns(home)["work"] == ("yours", ["operator"])
    lines = command(home, seat, "asks").splitlines()
    assert any(line.startswith(ask) and line.endswith("their word moves: operator") for line in lines)
    assert any(line.startswith(onward) and line.endswith("their word moves: operator") for line in lines)
    # Once the person answers work's ask, the wait falls back to work.
    command(home, seat, "wish", onward, "--accept", "word", "--ref", "parser first", person=True)
    assert turns(home)["mid"][1] == ["thread:work"]
    assert "work" not in {t for t, (turn, _w) in turns(home).items() if turn == "yours"}


@pytest.mark.parametrize("shape", ["merge:hugimuni-labs/brnrd#12", "press", "file:receipt.md", "date:+1h"])
def test_a_shaped_ask_mails_the_opener(ledger, shape):
    home, seat = ledger
    wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    named = ["--choice", "ready"] if shape == "press" else []
    ask = command(home, mid, "ask", "Ready to proceed?", "--for", wish, "--answered-by", shape, *named)
    [letter] = mail(mid, ask)
    assert "to: thread:work" in letter
    assert f"ask {ask} from thread:mid: Ready to proceed?" in letter


def test_an_ask_under_a_settled_opener_waits_on_the_operator_and_mails_nobody(ledger):
    home, seat = ledger
    _wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    wish, leaf = child(home, mid, "leaf", "s-aaaa-leaf")
    command(home, seat, "settle", "mid", "--why", "split done")
    assert main_snapshot(home)["mid"]["status"] == "settled"
    ask = command(home, leaf, "ask", "Keep going?", "--for", wish)
    assert mail(leaf, ask) == []
    assert turns(home)["leaf"] == ("yours", ["operator"])


def test_an_ask_that_waits_on_the_person_is_mailed_to_their_direct_channel(ledger):
    # Typing an ask is sending it (requests R3), and a retry never mails twice.
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    _wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    wish, leaf = child(home, mid, "leaf", "s-aaaa-leaf")
    command(home, seat, "settle", "mid", "--why", "split done")
    ask = command(home, leaf, "ask", "Keep going?", "--for", wish, "--rec", "yes")
    sent, = mail(leaf, ask)
    assert "to: channel:mine/42" in sent
    assert f"ask {ask} from thread:leaf: Keep going?" in sent and "rec: yes" in sent
    assert f"Reply to this message to answer &{ask}." in sent
    assert command(home, leaf, "ask", "Keep going?", "--for", wish) == ask
    assert len(mail(leaf, ask)) == 1


def test_an_ask_goes_to_the_chat_the_person_last_wrote_from(ledger):
    # 11-03: every ask went to the first channels.toml entry (an old own bot)
    # while he wrote from the cloud one, and never reached him.
    from brr.loom.runtime.connector import ingest
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake", "cloud=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text(
        'channels = ["mine:42", "cloud:telegram:42"]\n')
    _wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    wish, leaf = child(home, mid, "leaf", "s-aaaa-leaf")
    command(home, seat, "settle", "mid", "--why", "split done")
    ingest(home, "mine", dict(id="old", kind="letter", to="channel:mine/42", **{"from": "mine:42"},
                              body="from the own bot", thread="work"), [])
    ingest(home, "cloud", dict(id="new", kind="letter", to="channel:cloud/telegram:42",
                               **{"from": "cloud:telegram:42"}, body="from the cloud bot", thread="work"), [])
    ask = command(home, leaf, "ask", "Keep going?", "--for", wish)
    sent, = mail(leaf, ask)
    assert "to: channel:cloud/telegram:42" in sent
    # A stranger on the same connector never steers it.
    ingest(home, "mine", dict(id="odd", kind="letter", to="channel:mine/99", **{"from": "mine:99"},
                              body="hi", thread="work"), [])
    other = command(home, leaf, "ask", "And the tests?", "--for", wish)
    assert "to: channel:cloud/telegram:42" in mail(leaf, other)[0]
    # He writes from the own bot again: the next ask follows him there.
    ingest(home, "mine", dict(id="back", kind="letter", to="channel:mine/42", **{"from": "mine:42"},
                              body="back here", thread="work"), [])
    third = command(home, leaf, "ask", "Ship it now?", "--for", wish)
    assert "to: channel:mine/42" in mail(leaf, third)[0]


def test_an_ask_says_where_it_went(ledger):
    home, seat = ledger
    _wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    wish, leaf = child(home, mid, "leaf", "s-aaaa-leaf")
    command(home, seat, "settle", "mid", "--why", "split done")
    out = cli(["ask", "Keep going?", "--for", wish, "--room", str(leaf)])
    assert out.returncode == 0 and "on the board only" in out.stderr
    from brr.loom.runtime.board import Parts

    board = Parts(home, lambda: load_config(home.root))
    board.step()
    ref = next(w.id for w in wishes(read_facts(home)).values() if w.line == "Keep going?")
    assert board.parts["index"]["ios_alerts"][ref] == {"kind": "ask", "thread": "leaf", "wish": ref}
    assert cli(["ask", "Keep going?", "--for", wish, "--room", str(leaf)]).returncode == 0
    board.step()
    assert set(board.parts["index"]["ios_alerts"]) == {ref}
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    out = cli(["ask", "Go on with it?", "--for", wish, "--room", str(leaf)])
    assert "sent to channel:mine/42" in out.stderr
    again = cli(["ask", "Go on with it?", "--for", wish, "--room", str(leaf)])
    assert "already sent to channel:mine/42" in again.stderr


def test_the_chain_reaches_a_person_and_survives_a_loop():
    def ask(ident, thread, parent):
        return Wish(ident, sender="resident", thread=thread, parent=parent, line="x")
    found = {w.id: w for w in (ask("a", "leaf", "w-root"), ask("b", "mid", "a"), ask("c", "top", "b"),
                               Wish("w-root", thread="leaf"))}
    main = {"leaf": {"opened-by": "thread:mid"}, "mid": {"opened-by": "thread:top"},
            "top": {"opened-by": "person:arseni"}}
    assert waits_on(found, main) == {"a": "person:arseni", "b": "person:arseni", "c": "person:arseni"}
    # An ask for a different wish does not carry another thread's wait.
    found["b"] = ask("b", "mid", "w-root")
    assert waits_on(found, main)["a"] == "thread:mid"
    # Two threads that opened each other and asked each other: the wait stops, it does not spin.
    loop = {w.id: w for w in (ask("x", "p", "y"), ask("y", "q", "x"))}
    heads = waits_on(loop, {"p": {"opened-by": "thread:q"}, "q": {"opened-by": "thread:p"}})
    assert heads == {"x": "thread:p", "y": "thread:q"}
    # An opener that is settled, or not on main, will never wake for it: the operator's.
    main["mid"]["status"] = "settled"
    assert waits_on(found, main)["a"] == "operator"
    assert waits_on(found, {"leaf": {"opened-by": "thread:gone"}})["a"] == "operator"


def test_an_ask_on_the_seeded_inbox_waits_on_the_operator_not_on_loom():
    # The seed's inbox says opened-by: person:loom; nobody is named loom, so
    # the onboarding asks there must reach the operator's DM, not a dead name.
    found = {"a": Wish("a", sender="resident", thread="inbox", parent="w-root", line="What should I call you?"),
             "w-root": Wish("w-root", thread="inbox")}
    assert waits_on(found, {"inbox": {"opened-by": "person:loom"}}) == {"a": "operator"}
    assert waits_on(found, {"inbox": {"opened-by": "person:sasha"}}) == {"a": "person:sasha"}


def test_the_live_ledger_replays_with_no_parentless_ask(ledger):
    home, seat = ledger
    shutil.copy(FIXTURE, home.facts_dir() / "live.jsonl")
    births = [json.loads(line) for line in FIXTURE.read_text().splitlines()]
    births = [b for b in births if b["kind"] == "wish" and b["id"] == b["data"]["wish"]]
    assert births and all(b["data"]["from"] == "person" for b in births)
    told = wishes(read_facts(home))
    assert {b["id"] for b in births} <= set(told)
    assert waits_on(told, {}) == {}



def test_a_retried_ask_finishes_the_one_that_half_happened(ledger):
    home, seat = ledger
    wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    out = mid / "port" / "out"
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o500)
    try:
        command(home, mid, "ask", "Which half first?", "--for", wish, "--rec", "the parser", ok=False)
    finally:
        out.chmod(0o700)
    [half] = [w for w in wishes(read_facts(home)).values() if w.sender == "resident"]
    assert mail(mid, half.id) == []
    # The retry mails the ask the failed try wrote, and writes no second ask.
    ask = command(home, mid, "ask", "Which half first?", "--for", wish, "--rec", "the parser")
    assert ask == half.id
    assert len(mail(mid, ask)) == 1
    # Once the mail has left, another retry sends nothing, also after the loom drained the port.
    command(home, mid, "ask", "Which half first?", "--for", wish, "--rec", "the parser")
    [sent] = mail(mid, ask)
    for path in out.iterdir():
        path.unlink()
    body = sent.split("---\n", 2)[2]
    # A letter that only quotes the ask, or goes elsewhere, is not its mail.
    inject_letter(home.root, to="thread:work", body="fwd: " + body)
    inject_letter(home.root, to="thread:mid", body=body)
    command(home, mid, "ask", "Which half first?", "--for", wish, "--rec", "the parser")
    [again] = mail(mid, ask)
    for path in out.iterdir():
        path.unlink()
    inject_letter(home.root, to="thread:work", body=body)
    retry = cli(["ask", "--room", str(mid), "Which half first?", "--for", wish, "--rec", "the parser"])
    assert retry.returncode == 0 and f"reused {ask}" in retry.stderr
    assert mail(mid, ask) == []
    asks = [w for w in wishes(read_facts(home)).values() if w.sender == "resident"]
    assert [w.id for w in asks] == [ask] and asks[0].reads == [] and asks[0].stamps == []


def test_merge_answer_uses_the_forge_watch_and_closes_exactly_once(ledger):
    from brr.loom.runtime import waits
    from brr.loom.runtime.ledger import LedgerView
    from test_wishes import heard

    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parent = heard(home, seat, "Ship both changes")
    repo = "hugimuni-labs/brnrd"
    ask = command(home, seat, "ask", "First change landed?", "--for", parent,
                  "--answered-by", f"merge:{repo}#12")
    assert turns(home)["work"] == ("yours", ["operator"])
    pending = command(home, seat, "ask", "Second change landed?", "--for", parent,
                      "--answered-by", f"merge:{repo}#13")
    reply = command(home, seat, "ask", "Which change first?", "--for", parent, "--answered-by", "reply")
    assert "to: channel:mine/42" in mail(seat, reply)[0]
    assert "to: channel:mine/42" in mail(seat, ask)[0]
    assert "to: channel:mine/42" in mail(seat, pending)[0]
    heads = waits_on(wishes(read_facts(home)), main_snapshot(home))
    assert heads[ask] == heads[reply] == "operator"
    assert view(home, ask).answered_by == f"merge:{repo}#12"
    inject_letter(home.root, to="thread:work", body="Start with the first", re=reply)
    inject_letter(home.root, to="thread:work", body="Looks landed", re=ask)
    assert view(home, reply).state == "answered"
    assert view(home, ask).open

    class Forge:
        def pull(self, repo, number):
            return {"state": "merged" if number == 12 else "closed", "at": "now",
                    "url": f"https://github.com/{repo}/pull/{number}"}

    facts = LedgerView(read_facts(home))
    watcher = waits.Watcher()
    wants = waits.forge_wants(wishes(facts), facts)
    assert wants == {f"pr:{repo}#12", f"pr:{repo}#13"}
    waits.observe_waits(home, facts, True, {f"pr:{repo}#12": {"state": "unreadable"}})
    assert view(home, ask).open
    watcher._poll(Forge(), wants)
    waits.observe_waits(home, facts, False, watcher.states)
    assert view(home, ask).open
    waits.observe_waits(home, facts, True, watcher.states)
    waits.observe_waits(home, LedgerView(read_facts(home)), True, watcher.states)
    assert view(home, ask).state == "answered"
    assert view(home, pending).open
    [letter] = [fact for fact in read_facts(home) if fact.kind == "letter"
                and fact.data.get("from") == "loom"]
    assert letter.data["to"] == "thread:work"
    assert letter.data["body"].startswith(f"closed &{ask}: pr:{repo}#12 merged")
    assert f"https://github.com/{repo}/pull/12" in letter.data["body"]


def test_file_answer_reads_self_main_and_date_answer_waits_for_its_instant(ledger):
    from datetime import timedelta
    from brr.loom.runtime import waits
    from brr.loom.runtime.ledger import LedgerView
    from test_wake import commit
    from test_wishes import heard

    home, seat = ledger
    parent = heard(home, seat, "Gather receipts")
    file_ask = command(home, seat, "ask", "Receipt present?", "--for", parent,
                       "--answered-by", "file:receipt.md")
    date_ask = command(home, seat, "ask", "Deadline passed?", "--for", parent,
                       "--answered-by", "date:+1h")
    assert command(home, seat, "ask", "Deadline passed?", "--for", parent,
                   "--answered-by", "date:+1h") == date_ask
    due = waits._instant(view(home, date_ask).answered_by.removeprefix("date:"))
    repo = home.root / "self"
    (repo / "receipt.md").touch()
    facts = LedgerView(read_facts(home))
    waits.observe_waits(home, facts, True, now=due - timedelta(seconds=1))
    assert view(home, file_ask).open and view(home, date_ask).open
    commit(repo, "land empty receipt")
    waits.observe_waits(home, facts, True, now=due)
    assert view(home, file_ask).state == view(home, date_ask).state == "answered"


def test_press_answer_uses_the_board_verdict_letter(ledger):
    from brr.loom.runtime import waits
    from brr.loom.runtime.board import Parts
    from brr.loom.runtime.connector import addressed, ingest
    from brr.loom.runtime.port import parse_frontmatter
    from test_wishes import heard

    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parent = heard(home, seat, "Get a board decision")
    ask = command(home, seat, "ask", "Is it ready?", "--for", parent, "--answered-by", "press", "--choice", "ready")
    assert "to: channel:mine/42" in mail(seat, ask)[0]
    inject_letter(home.root, to="thread:work", body="Yes", re=ask)
    waits.observe_waits(home, read_facts(home), True)
    assert view(home, ask).open
    sent = Parts(home, lambda: load_config(home.root), person="ada").send(
        f"done &{ask}", wish=ask, verdict="agree")
    [drop] = (home.root / "loom/connectors/mine/state/in").glob("*.md")
    ingest(home, "mine", addressed("mine", parse_frontmatter(drop.read_text())), [])
    waits.observe_waits(home, read_facts(home), True)
    assert view(home, ask).state == "answered"
    [letter] = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "loom"]
    assert letter.data["to"] == "thread:work"
    assert letter.data["body"].startswith(f"closed &{ask}: board press agree ({sent['id']})")


def test_an_ask_names_its_choices_and_a_press_names_its_one_button(ledger):
    home, seat = ledger
    wish, mid = child(home, seat, "mid", "s-aaaa-mid")
    picked = command(home, mid, "ask", "Which port?", "--for", wish, "--choice", "8080", "--choice", "9090")
    assert view(home, picked).choices == ["8080", "9090"]
    pressed = command(home, mid, "ask", "Restart the box?", "--for", wish, "--answered-by", "press",
                      "--choice", "restarted")
    assert view(home, pressed).choices == ["restarted"] and view(home, pressed).answered_by == "press"
    for named in ([], ["--choice", "a", "--choice", "b"]):
        assert "give it one --choice" in command(home, mid, "ask", "Restart both?", "--for", wish,
                                                 "--answered-by", "press", *named, ok=False)
    assert "no --choice" in command(home, mid, "ask", "Landed?", "--for", wish, "--answered-by",
                                    "merge:hugimuni-labs/brnrd#12", "--choice", "yes", ok=False)
    assert "at most 4" in command(home, mid, "ask", "Pick a port?", "--for", wish,
                                  *[a for c in "abcde" for a in ("--choice", c)], ok=False)
