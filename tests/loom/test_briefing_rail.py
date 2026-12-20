"""Step 3 of body-rails (§5): one body at a time moves onto the run rail.

An agy seat's wake says run and stop; every other body keeps the old wait
verbs. The lease's shell is what the wake reads.
"""

from io import StringIO

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.briefing import OLD_WAIT, RAIL_WAIT, lease_shell, on_rail, section
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.selfrepo import init_self, room, run_wake
from _step import home_with_install
from test_wake import commit, write_thread


@pytest.mark.parametrize("shell, expected", [
    ("agy", True), ("agy/gemini-pro", True),
    ("claude", False), ("claude/opus", False), ("codex", False), ("codex/gpt-6-sol", False),
    ("grok", False), ("vibe", False), ("opencode", False), ("opencode-go", False), ("", False),
])
def test_on_rail_matches_only_the_moved_body(shell, expected):
    assert on_rail(shell) is expected


def test_an_agy_seat_reads_run_and_stop_and_no_old_wait_verb():
    text = section(None, shell="agy")
    assert "brnrd runtime run -- <cmd>" in text
    assert "ending your turn is the wait" in text
    assert "stop holds while runs are in flight" in text
    assert "brnrd runtime run -- gh pr checks N --watch" in text
    # A park on the rail is the wish's own --read/--wait, the one the stop guard accepts.
    assert 'brnrd runtime wish <w-id> --read "waiting: <what>" --wait <condition>' in text
    assert "pr:owner/repo#N" in text and "wish:<w-id>" in text
    assert "brnrd runtime expect" not in text
    assert "`sense <name>" not in text
    assert "brnrd runtime attend" not in text
    assert OLD_WAIT not in text and RAIL_WAIT in text


@pytest.mark.parametrize("shell", ["claude", "codex", "grok", "vibe", "opencode", "opencode-go", "", None])
def test_every_other_body_keeps_the_old_wait_verbs(shell):
    text = section(None, shell=shell)
    assert "brnrd runtime expect" in text
    assert "`sense <name>" in text
    assert "brnrd runtime attend" in text
    assert "brnrd runtime run -- <cmd>" not in text
    assert text == section(None)


def test_the_rail_briefing_stays_within_the_wake_ceiling():
    old = len(section(None).encode("utf-8"))
    rail = len(section(None, shell="agy").encode("utf-8"))
    # Preserve the accepted agy text against the shorter legacy wait block.
    assert rail <= old + 330


def _lease(thread, shell, gen=1):
    return Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": f"s-aaaa-{thread}{gen}", "gen": gen,
        "install": "aaaa", "router_gen": 1, "shell": shell, "core": shell, "repos": [],
    })


def test_lease_shell_reads_the_threads_newest_lease_only():
    facts = [_lease("work", "fake", 1), _lease("other", "agy", 1), _lease("work", "agy", 2)]
    assert lease_shell(facts, "work") == "agy"
    assert lease_shell(facts, "other") == "agy"
    assert lease_shell(facts, "missing") == ""
    assert lease_shell([_lease("work", "agy")], "work") == "agy"


def _agy_ledger(tmp_path, monkeypatch, shell):
    monkeypatch.delenv("BRNRD_ROOM", raising=False)
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root / "self", "work", "Wish work\n\n## Plan\n\n- [ ] Build\n\n## Notes\nKeep notes")
    write_thread(root / "self", "other", "Another thread")
    commit(root / "self", "threads")
    home = home_with_install(root, "aaaa")
    clone = room(root, "s-aaaa-test")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, _lease("work", shell))
    return home, clone.parent


def test_the_wake_of_an_agy_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "agy")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_another_body_keeps_the_old_wait_verbs(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "fake")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime expect" in text
    assert "brnrd runtime run -- <cmd>" not in text
    facts = read_facts(_home)
    assert lease_shell(facts, "work") == "fake"
