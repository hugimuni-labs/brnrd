"""Asks are a pull (requests R4): live, moved, stale; a done thread; a rank word owes nothing."""
from datetime import datetime, timedelta, timezone

from brr.loom.runtime.jack import _ageless
from brr.loom.runtime.ledger import Fact, append, inject_letter, read_facts
from brr.loom.runtime.pull import band_line, done_line, flavour
from brr.loom.runtime.wishes import wishes
from test_requests_raises import TO, asks, channel, person_wish
from test_wish_tree import body  # noqa: F401  (fixture)
from test_wishes import command, ledger  # noqa: F401  (ledger is a fixture)

STRAND = "s-aaaa-test"


def pr(home, kind, number):
    append(home, Fact(kind=kind, by=f"strand:{STRAND}", data={
        "thread": "work", "repo": "o/r", "number": number, "head": "abc",
        **({"url": f"https://github.com/o/r/pull/{number}"} if kind == "pr.opened" else {"merge_commit": "def"})}))


def state(home, seat):
    facts = read_facts(home)
    found = wishes(facts)
    ask, = asks(home)
    return facts, found, ask


def test_an_ask_is_live_then_moved_by_its_pr_then_stale_when_it_merges(ledger):
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "#12 is green. Merge #12?")
    facts, found, ask = state(home, seat)
    assert flavour(facts, ask, found, seat) == ("live", "")
    pr(home, "pr.opened", 12)
    facts, found, ask = state(home, seat)
    assert flavour(facts, ask, found, seat) == ("moved", "#12 opened")
    # Another pull request is not this ask's news.
    pr(home, "pr.merged", 13)
    pr(home, "pr.merged", 12)
    facts, found, ask = state(home, seat)
    assert flavour(facts, ask, found, seat) == ("stale", "#12 merged")


def test_a_letter_of_theirs_moves_an_ask_and_a_closed_parent_or_thread_stales_it(ledger):
    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "Merge the parser?")
    inject_letter(home.root, to="thread:work", body="back now")
    facts, found, ask = state(home, seat)
    assert flavour(facts, ask, found, seat) == ("moved", "a letter of theirs")
    assert flavour(facts, ask, found, seat, closed={"work"}) == ("stale", "work settled")
    command(home, seat, "wish", root, "--drop", "not wanted")
    facts, found, ask = state(home, seat)
    assert flavour(facts, ask, found, seat) == ("stale", f"{root} dropped")


def test_the_band_says_each_ask_and_only_its_flavour_is_news(ledger):
    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "Merge #12?")
    facts, found, ask = state(home, seat)
    now = datetime.now(timezone.utc)
    line = band_line(facts, found, "work", "inbox", seat, now=now)
    assert line.startswith(f'asks: {ask.id} live blocks {root} "Merge #12?" 0h')
    later = band_line(facts, found, "work", "inbox", seat, now=now + timedelta(days=2))
    assert later.endswith(" 2d") and _ageless(later) == _ageless(line)
    assert band_line(facts, found, "other", "inbox", seat) == ""
    # The home thread sees every thread's asks, each with where it lives.
    assert " on work " in band_line(facts, found, "inbox", "inbox", seat)
    pr(home, "pr.merged", 12)
    facts, found, _ = state(home, seat)
    assert _ageless(band_line(facts, found, "work", "inbox", seat, now=now)) != _ageless(line)


def test_a_rank_word_owes_nothing_and_wish_top_still_records_the_order(body):
    """His 10095: putting a wish first is the body's judgement on reading his
    letter, never a keyword match; ``wish --top`` and the order it feeds stay."""
    from test_wish_tree import render
    home, seat = body
    root = person_wish(home, seat, "Ship the parser")
    order = inject_letter(home.root, to="thread:work", body="Do the lexer first, then the rest")
    assert "top? " not in render(home)
    command(home, seat, "wish", root, "--top", order)
    assert [t["ref"] for t in wishes(read_facts(home))[root].tops] == [order]


def test_a_thread_is_done_when_every_request_on_it_is_shut(ledger):
    home, seat = ledger
    root = person_wish(home, seat, "Ship the parser")
    assert done_line(wishes(read_facts(home)), "work", "inbox") == ""
    command(home, seat, "wish", root, "--drop", "not wanted")
    assert done_line(wishes(read_facts(home)), "work", "inbox").startswith("done: no open request on work")
    assert done_line(wishes(read_facts(home)), "other", "inbox") == ""


def test_the_stop_never_holds_on_a_rank_word_and_the_band_is_news_on_change(body):
    from test_wish_tree import render, stop
    import json
    from brr.loom.runtime import jack
    from brr.loom.runtime.loom import _ingest
    home, seat = body
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    command(home, seat, "wish", root, "--left", "parser")
    inject_letter(home.root, to="thread:work", body="Lexer first please")
    render(home)
    held = stop(seat)
    assert "order word" not in (json.loads(held)["reason"] if held else "")
    # The band is said at a post when a flavour changes, and not when only its age does.
    command(home, seat, "send", "--to", TO, "Merge #12?")
    # Every letter settled, so the band is the only thing a post could say.
    import re
    for ident in re.search(r"owed (.*) -->", render(home))[1].split():
        command(home, seat, "send", "--re", ident, "--to", "thread:work", "--chatter", "--note", "read")
    _ingest(home)
    render(home)
    jack.execute("post", seat, "{}")
    assert "asks: " not in jack.execute("post", seat, "{}")
    pr(home, "pr.merged", 12)
    render(home)
    assert "stale (#12 merged)" in jack.execute("post", seat, "{}")


def test_boundary_reads_the_outbox_once_for_all_asks(ledger, monkeypatch):
    from pathlib import Path

    from brr.loom.runtime.ledger import shared_reader
    from brr.loom.runtime.loom import _pull

    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "Merge #12?")
    command(home, seat, "send", "--to", TO, "Merge #13?")
    assert len(asks(home)) == 2
    outbox = seat / "port" / "out"
    outbox.mkdir(parents=True, exist_ok=True)
    scans = []
    glob = Path.glob

    def counted(path, pattern, *args, **kwargs):
        if path == outbox and pattern == "*.md":
            scans.append(path)
        return glob(path, pattern, *args, **kwargs)

    monkeypatch.setattr(Path, "glob", counted)
    facts = shared_reader(home).refresh(home)
    band = _pull(home, facts, "work", STRAND, seat)["band"]
    assert "Merge #12?" in band and "Merge #13?" in band
    assert len(scans) == 1


def test_a_successor_sees_when_a_put_off_ask_returns(body, capsys, monkeypatch):
    import time

    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.ask_actions import apply_ask_action
    from test_wish_tree import render, wake

    home, seat = body
    root = person_wish(home, seat, "Ship the parser")
    ident = command(home, seat, "ask", "Merge #12?", "--for", root)
    start = datetime(2030, 1, 1, tzinfo=timezone.utc)
    expiry = start + timedelta(days=7)
    apply_ask_action(home, ident, "later", request_id="first", now=start.timestamp())
    clock = expiry.timestamp() - 1
    monkeypatch.setattr(time, "time", lambda: clock)
    line = "put off by the person until 2030-01-08 00:00:00Z"

    def run(*args):
        assert main([args[0], "--room", str(seat), *args[1:]]) == 0
        return capsys.readouterr().out

    band = next(row for row in render(home).splitlines() if row.startswith("asks: "))
    assert f'asks: {ident} "Merge #12?" {line}, do not ask again before then' == band
    assert f"{ident} · {line} · Merge #12?" in wake(seat)
    for args in (("asks",), ("wishes",), ("wishes", "--all")):
        out = run(*args)
        assert f"put off\n{ident} · {line} · Merge #12?" in out
        assert "their word moves:" not in out
    assert ident not in run("wishes", "--queues")

    clock = expiry.timestamp()
    band = next(row for row in render(home).splitlines() if row.startswith("asks: "))
    assert f'asks: {ident} live blocks {root} "Merge #12?"' in band
    assert f"{ident} · heard · Merge #12?" in wake(seat)
    for args in (("asks",), ("wishes", "--all")):
        out = run(*args)
        assert line not in out
        assert f"{ident} · heard · Merge #12? · - · their word moves:" in out
    assert ident in run("wishes", "--queues")
