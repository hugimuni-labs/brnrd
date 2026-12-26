"""The run rail is the one briefing every seat reads.

The old wait verbs are gone; every shell gets the same text, and its wake
carries the rail. The lease's shell is still read (``lease_shell``).
"""

from io import StringIO

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.briefing import DOORS, RAIL_WAIT, lease_shell, section
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.selfrepo import init_self, room, run_wake
from _step import home_with_install
from test_wake import commit, write_thread


def _assert_rail_text(text):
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
    assert "brnrd runtime job" not in text
    assert "stay aliases for one release" not in text
    assert RAIL_WAIT in text


@pytest.mark.parametrize("shell", [
    "agy", "agy/gemini-pro", "grok", "claude", "claude/opus", "vibe", "codex",
    "codex/gpt-6-sol", "opencode-go", "opencode-go/deepseek-v4.1-flash",
    "copilot", "deepseek", "openrouter", "opencode", "fake", "", None,
])
def test_every_shell_reads_the_same_rail_text(shell):
    text = section(None, shell=shell)
    _assert_rail_text(text)
    assert text == section(None)


def test_a_walled_rail_body_is_told_that_run_carries_its_wrapped_command_s_mark():
    # Claude is the walled body: mark.loom_verbs_only refuses an unmarked `run -- <cmd>`
    # because the wrapped command is the call's reach, so the wall note must say so.
    assert "no mark required, except `brnrd runtime run -- <cmd>`" in DOORS
    assert "the wrapped command is the call's reach" in DOORS
    assert "`look · <what>` for a watch or read" in DOORS
    assert "`change · <what it does> · <for> · <back>` for a job" in DOORS
    # The wall note names BRNRD_SAY once, in its opening sentence; the examples give the mark's value only.
    assert DOORS.count("BRNRD_SAY") == 1
    # The two shapes the note shows are the two marks mark.parse accepts for a run.
    from brr.loom.runtime.mark import parse
    look, why = parse("look · gh pr checks 1 --watch", owed=("l-1",))
    assert look is not None and look.reach == "look", why
    change, why = parse("change · run sleep 90 · waiting on the hold · ends in 90s", owed=("l-1",))
    assert change is not None and change.reach == "change", why


def test_the_briefing_carries_the_rail_wait_and_fits_the_wake_ceiling():
    text = section(None)
    assert len(text.encode("utf-8")) <= len(RAIL_WAIT.encode("utf-8")) + 9000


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


@pytest.mark.parametrize("shell", ["agy", "grok", "vibe", "codex", "claude", "opencode-go",
                                   "copilot", "deepseek", "openrouter", "opencode", "fake"])
def test_the_wake_of_every_seat_carries_the_rail_text(shell, tmp_path, monkeypatch):
    home, seat = _agy_ledger(tmp_path, monkeypatch, shell)
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    _assert_rail_text(text)
    assert lease_shell(read_facts(home), "work") == shell
