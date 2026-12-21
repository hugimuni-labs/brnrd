"""Step 3 of body-rails (§5): one body at a time moves onto the run rail.

A moved body's seat reads run and stop; every other body keeps the old
wait verbs. The lease's shell is what the wake reads.
"""

from io import StringIO

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.briefing import DOORS, OLD_WAIT, RAIL_WAIT, lease_shell, on_rail, section
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.selfrepo import init_self, room, run_wake
from _step import home_with_install
from test_wake import commit, write_thread


@pytest.mark.parametrize("shell, expected", [
    ("agy", True), ("agy/gemini-pro", True),
    ("grok", True), ("grok/grok-4.7", True),
    ("claude", True), ("claude/opus", True),
    ("vibe", True), ("vibe/some-model", True),
    ("codex", True), ("codex/gpt-6-sol", True),
    ("opencode-go", True), ("opencode-go/deepseek-v4.1-flash", True),
    ("copilot", True), ("copilot/gpt-4o", True),
    ("deepseek", True), ("deepseek/deepseek-v4.1-pro", True),
    ("openrouter", True), ("openrouter/anthropic/claude-opus", True),
    ("opencode", True), ("opencode/deepseek-v4.1-pro", True),
    ("fake", False), ("", False),
])
def test_on_rail_matches_only_the_moved_body(shell, expected):
    assert on_rail(shell) is expected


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
    assert OLD_WAIT not in text and RAIL_WAIT in text


def test_an_agy_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="agy"))


def test_a_grok_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="grok"))


def test_a_vibe_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="vibe"))


def test_a_codex_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="codex"))


def test_a_claude_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="claude"))


def test_an_opencode_go_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="opencode-go"))


def test_a_copilot_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="copilot"))


def test_a_deepseek_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="deepseek"))


def test_an_openrouter_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="openrouter"))


def test_an_opencode_seat_reads_run_and_stop_and_no_old_wait_verb():
    _assert_rail_text(section(None, shell="opencode"))


@pytest.mark.parametrize("shell", ["fake", "", None])
def test_every_other_body_keeps_the_old_wait_verbs(shell):
    text = section(None, shell=shell)
    assert "brnrd runtime expect" in text
    assert "`sense <name>" in text
    assert "brnrd runtime attend" in text
    assert "brnrd runtime run -- <cmd>" not in text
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


def test_the_rail_briefing_stays_within_the_wake_ceiling():
    old = len(section(None).encode("utf-8"))
    for shell in ("agy", "grok", "vibe", "codex", "claude", "opencode-go",
                  "copilot", "deepseek", "openrouter", "opencode"):
        rail = len(section(None, shell=shell).encode("utf-8"))
        assert rail <= old + 300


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


def test_the_wake_of_a_grok_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "grok")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_a_vibe_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "vibe")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_a_codex_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "codex")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_a_claude_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "claude")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_an_opencode_go_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "opencode-go")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_a_copilot_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "copilot")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_a_deepseek_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "deepseek")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_an_openrouter_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "openrouter")
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert "brnrd runtime run -- <cmd>" in text
    assert "brnrd runtime expect" not in text


def test_the_wake_of_an_opencode_seat_carries_the_rail_text(tmp_path, monkeypatch):
    _home, seat = _agy_ledger(tmp_path, monkeypatch, "opencode")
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


@pytest.mark.parametrize("shells, rail", [
    (("agy", "fake"), False),
    (("grok", "fake"), False),
    (("fake", "agy"), True),
    (("vibe", "fake"), False),
    (("fake", "vibe"), True),
    (("codex", "fake"), False),
    (("fake", "codex"), True),
    (("agy", "claude"), True),
    (("claude", "agy"), True),
])
def test_a_thread_that_changed_body_reads_the_old_verbs_of_its_newest_lease(
        tmp_path, monkeypatch, shells, rail):
    """Lease order: a thread that ran on agy then a non-rail body (fake) reads the newest lease's text."""
    home, seat = _agy_ledger(tmp_path, monkeypatch, shells[0])
    append(home, _lease("work", shells[1], gen=2))
    output = StringIO()
    assert run_wake(seat, "work", stdout=output) == 0
    text = output.getvalue()
    assert ("brnrd runtime run -- <cmd>" in text) is rail
    assert ("brnrd runtime expect" in text) is not rail
    assert lease_shell(read_facts(home), "work") == shells[1]
