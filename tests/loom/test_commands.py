"""Exact direct-chat commands traverse the router and real body observer."""
import json
import time

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, body_limits
from brr.loom.runtime.selfrepo import git
from _step import Loom, kill_bodies, wait_until, mail
from test_composer_wake import _home, _Composer, _leases


@pytest.mark.parametrize("text, core", [("wake claude/opus", "opus"), ("/molt claude/opus", "opus"), ("reincarnate claude/opus", "opus"), ("/WAKE claude/opus", "opus"), ("wake claude", "")])
def test_idle_exact_command_selects_body_before_routing(tmp_path, monkeypatch, text, core):
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("control", "second", text)
    loom.start()
    try:
        wait_until(lambda: _leases(loom, "second"), 10, loom.dump)
        lease = next(f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second")
        source = "continue command" if text.startswith(("/molt", "reincarnate")) else "wake word"
        assert (lease.data["shell"], lease.data["core"], lease.data["body_source"]) == ("claude", core, source)
        assert ident not in {f.id for f in mail(home.root, loom.facts(), "second")}
        assert (home.root / "self/threads/second/seat").read_text() == "body: spare/y\n"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("text, target", [("wake claude/opus", ("claude", "opus")), ("reincarnate", ("spare", "y")), ("molt", ("spare", "y"))])
def test_running_exact_command_replaces_body_and_keeps_original_work(tmp_path, monkeypatch, text, target):
    home = _home(tmp_path, monkeypatch)
    # The real process is signalled through the normal grace/proof path.
    with (home.root / "loom/config.toml").open("a") as stream:
        stream.write("\nstop_grace = 0.05\n")
    loom = Loom(home.root)
    composer = _Composer(loom.home)
    original = composer.says("request", "second", "carry on with this")
    loom.start()
    try:
        wait_until(lambda: home.starts.is_file() and home.starts.read_text(), 10, loom.dump)
        command = composer.says("switch", "second", text)
        wait_until(lambda: len(_leases(loom, "second")) == 2, 10, loom.dump)
        assert _leases(loom, "second") == [("spare", "y"), target]
        owed = {f.id for f in mail(home.root, loom.facts(), "second")}
        assert original in owed and command not in owed
        ended = next(f for f in loom.facts() if f.kind == "attempt.ended" and f.data["thread"] == "second")
        assert ended.data["cause"] == "reincarnated"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("text, refused", [("wake missing/core", True), ("wake claude/banana", True),
                                            ("wake claude/", True), ("please wake claude/opus", False)])
def test_invalid_arguments_are_refused_and_prose_reaches_seat(tmp_path, monkeypatch, text, refused):
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("command", "second", text)
    loom.start()
    try:
        if refused:
            wait_until(lambda: any(f.id == f"letter.disposed:{ident}" for f in loom.facts()), 10, loom.dump)
            assert _leases(loom, "second") == []
            assert any(f.kind == "letter" and f.id.startswith("loom/wake-refused-") for f in loom.facts())
        else:
            wait_until(lambda: _leases(loom, "second"), 10, loom.dump)
            assert _leases(loom, "second") == [("spare", "y")]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_resolver_reports_precedence(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    (home.root / "loom/preferences.toml").write_text('model.default = "spare/default"\nmodel.inbox = "claude/opus"\nmodel.second = "spare/thread"\n')
    assert adapters.resolve_body(Loom(home.root).home, [], "second")[2] == "this thread's seat pin"
    assert adapters.resolve_body(Loom(home.root).home, [], "second", text="") == ("spare", "thread", "preferences model.second")
    assert adapters.resolve_body(Loom(home.root).home, [], "inbox", text="") == ("claude", "opus", "preferences model.inbox")


def test_limit_evidence_is_per_core_and_survives_replay(tmp_path):
    from brr.loom.runtime.home import Home
    lease = Fact(by="loom:test", kind="lease", data={"strand": "s", "gen": 1, "shell": "claude", "core": "fable", "body_source": "seat pin"})
    evidence = body_limits.limit_evidence([lease], "s", 1, "You've reached your Fable limit")
    ended = Fact(by="loom:test", kind="attempt.ended", data={"evidence": evidence})
    assert body_limits.dry_core([ended], "claude", "fable")
    assert not body_limits.dry_core([ended], "claude", "opus")
    assert body_limits.next_core([ended], "claude", "fable") == ("claude", "opus")
    assert body_limits.limit_evidence([lease], "s", 1, "Connection closed mid-response") == {}


@pytest.mark.parametrize("core, successor", [("fable", "opus"), ("echo", None)])
def test_failed_core_with_healthy_shell_gauge_falls_past_pin_or_parks(tmp_path, monkeypatch, core, successor):
    import sys
    from pathlib import Path
    from brr.loom.runtime import usage
    from test_lifecycle import _parked_home
    starts = tmp_path / "core-starts"
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    program = (f"import os, sys\nfrom pathlib import Path\n"
               f"with Path({str(starts)!r}).open('a') as out: out.write(sys.argv[2] + '\\n')\n"
               f"if sys.argv[2] == {core!r}:\n"
               "    print(\"You've reached your Fable limit\", flush=True)\n"
               "    sys.exit(1)\n"
               f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n")
    home = _parked_home(tmp_path, monkeypatch, run=program, left="100")
    (home.root / "self/threads/inbox/seat").write_text(f"body: claude/{core}\n")
    git(home.root / "self", "add", "threads")
    git(home.root / "self", "commit", "--allow-empty", "-m", "Pin the core under test")
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(lambda: any(f.kind == "attempt.ended" and f.data.get("evidence", {}).get("core_limit") for f in loom.facts()), 10, loom.dump)
        if successor:
            wait_until(lambda: not mail(home.root, loom.facts(), "inbox"), 10, loom.dump)
            assert starts.read_text().splitlines() == [core, successor]
            assert not any("limit is reached" in sent["body"] or "continuing on" in sent["body"]
                           for sent in home.sent)
            assert _leases(loom, "inbox")[0] == ("claude", core)
            assert _leases(loom, "inbox")[-1] == ("claude", successor)
            move = next(f for f in loom.facts() if f.kind == "body.moved")
            assert move.data["from_core"] == core and move.data["to_core"] == successor
            assert next(f for f in reversed(loom.facts()) if f.kind == "lease").data["body_source"] == "quota recovery"
        else:
            wait_until(lambda: any(f.kind == "body.parked" for f in loom.facts()), 10, loom.dump)
            time.sleep(0.3)
            assert starts.read_text().splitlines() == [core]
            assert mail(home.root, loom.facts(), "inbox")
        assert (home.root / "self/threads/inbox/seat").read_text() == f"body: claude/{core}\n"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_transport_retries_before_terminal_failure(tmp_path, monkeypatch):
    message = "Connection closed mid-response"
    from test_lifecycle import _parked_home
    starts = tmp_path / "failed-starts"
    program = (f"from pathlib import Path\n"
               f"with Path({str(starts)!r}).open('a') as out: out.write('start\\n')\n"
               f"raise SystemExit({message!r})")
    home = _parked_home(tmp_path, monkeypatch, run=program, left="100")
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(lambda: any("could not take your letter" in sent["body"] for sent in home.sent), 15, loom.dump)
        assert starts.read_text().splitlines() == ["start", "start"]
        notice = next(sent for sent in home.sent if "could not take your letter" in sent["body"])
        assert "claude/echo" in notice["body"] and "seat pin" in notice["body"]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("command", ["continue on claude/opus", "Continue on opus."])
def test_continue_selects_opus_and_recovers_the_original_letter_after_login(tmp_path, monkeypatch, command):
    from pathlib import Path

    from brr.loom.runtime import loom as runtime, usage
    from brr.loom.runtime.board import compute
    from brr.loom.runtime.config import load_config
    from test_lifecycle import _parked_home

    logged_in = tmp_path / "logged-in"
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    run = (
        "import os, sys\nfrom pathlib import Path\n"
        f"if not Path({str(logged_in)!r}).exists():\n"
        "    raise SystemExit('Failed to authenticate: OAuth session expired and could not be refreshed')\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    home = _parked_home(tmp_path, monkeypatch, run=run, left="100")
    repo = home.root / "self"
    (repo / "threads/inbox/seat").write_text("body: claude/fable\n")
    git(repo, "add", "threads/inbox/seat")
    git(repo, "commit", "-m", "Choose Fable")
    (repo / "people/ada/channels.toml").write_text(
        'channels = ["relay:telegram:42", "relay:loom:ada"]\n')
    loom = Loom(home.root)
    web = _Composer(loom.home).says("web-request", "inbox", "please help with the app")
    home.person.says("opus", command)
    monkeypatch.setattr(runtime, "AUTH_RETRY_SECONDS", 3)
    original = "letter:relay:telegram:42:park"

    def failures():
        return [f for f in loom.facts() if f.kind == "attempt.ended"
                and f.data.get("evidence", {}).get("auth_block")]

    loom.start()
    try:
        wait_until(lambda: failures() and any("claude auth login" in m["body"] for m in home.sent), 15, loom.dump)
        assert _leases(loom, "inbox")[0] == ("claude", "opus")
        assert original in {f.id for f in mail(home.root, loom.facts(), "inbox")}
        assert failures()[0].data["dispositions"][0]["outcome"] == "retry"
        parts = compute(loom.home, loom.facts(), load_config(home.root), {}, {}, "ada")
        inbox = parts["thread/inbox"]
        assert inbox["board"]["state"] == "mine"
        assert "Claude Code is logged out on the Mac" in inbox["board"]["why"]
        messages = [row for key, rows in parts.items() if key.startswith("conversation/") for row in rows]
        assert {row["re"] for row in messages if row["id"].startswith("loom/auth-block-")
                and "claude auth login" in row["body"]} == {original, web}
        assert web in {f.id for f in mail(home.root, loom.facts(), "inbox")}

        home.person.says("again", "are you there?")
        wait_until(lambda: len(failures()) >= 2, 15, loom.dump)
        login_notices = [m for m in home.sent if "claude auth login" in m["body"]]
        assert sorted(m["to"] for m in login_notices) == ["loom:ada", "telegram:42"]
        assert not any("healthy limit" in m["body"] or "OAuth" in m["body"] for m in home.sent)
        logged_in.touch()
        wait_until(lambda: not {original, web}.intersection(
            f.id for f in mail(home.root, loom.facts(), "inbox")), 15, loom.dump)
        assert set(_leases(loom, "inbox")) == {("claude", "opus")}
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_fallback_skips_dry_cores_and_expires_only_the_recorded_core(monkeypatch):
    monkeypatch.setattr(body_limits.time, "time", lambda: 100)
    facts = [Fact(by="loom:test", kind="attempt.ended", data={"evidence": {"core_limit": {
        "shell": "claude", "core": core, "until": until}}})
        for core, until in [("fable", 200), ("opus", 300), ("sonnet", 99)]]
    assert body_limits.next_core(facts, "claude", "fable") == ("claude", "sonnet")
    assert not body_limits.dry_core(facts, "claude", "sonnet")
    assert body_limits.dry_core(facts, "claude", "opus")["until"] == 300


def test_strangers_exact_words_reach_the_seat(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    _Composer(loom.home).says("stranger", "second", "wake claude/opus", login="eve")
    loom.start()
    try:
        wait_until(lambda: _leases(loom, "second"), 10, loom.dump)
        assert _leases(loom, "second") == [("spare", "y")]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_unknown_reset_backoff_stops_at_known_weekly_reset(tmp_path, monkeypatch):
    from brr.loom.runtime import usage
    from brr.loom.runtime.home import Home
    monkeypatch.setattr(body_limits.time, "time", lambda: 1000.0)
    monkeypatch.setattr(usage, "reading", lambda *args, **kwargs: {"windows": [
        {"name": "week", "resets_at": "1970-01-01T00:20:00+00:00"}]})
    lease = Fact(by="loom:test", kind="lease", data={"strand": "s", "gen": 1, "shell": "claude", "core": "fable"})
    limit = body_limits.limit_evidence([lease], "s", 1, "You've reached your Fable limit", home=Home(tmp_path))["core_limit"]
    assert limit["until"] == 1200


def test_quiet_running_ticks_do_not_walk_person_letters_or_wake_history(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    from brr.loom.runtime.ledger import LedgerView
    facts = LedgerView(Fact(by="loom:test", id=f"old-{i}", kind="speech", hlc=(i + 1, 0, "test"), data={}) for i in range(20000))
    facts.append(Fact(by="person:ada", id="initial-person-input", kind="letter", hlc=(20001, 0, "test"), data={"from": "person:ada", "to": "thread:work"}))
    scans = []
    monkeypatch.setattr(runtime, "_person_dms", lambda *args: scans.append(1) or [])
    for _ in range(100):
        assert runtime._commands(None, facts, "work", ("claude", "fable")) == []
    assert len(scans) == 1
    facts.append(Fact(by="loom:test", id="body-output", kind="letter", hlc=(20002, 0, "test"), data={"from": "s-worker", "to": "thread:work"}))
    assert runtime._commands(None, facts, "work", ("claude", "fable")) == []
    assert len(scans) == 1
    facts.append(Fact(by="person:ada", id="person-input", kind="letter", hlc=(20003, 0, "test"), data={"from": "person:ada", "to": "thread:work"}))
    assert runtime._commands(None, facts, "work", ("claude", "fable")) == []
    assert len(scans) == 2
    assert runtime._wake_choice(facts, "work") is None
    monkeypatch.setattr(runtime, "_uncached_wake_choice", lambda *args: pytest.fail("quiet wake history scan"))
    for _ in range(100):
        assert runtime._wake_choice(facts, "work") is None


def test_resolver_names_automatic_move_as_quota_recovery():
    from brr.loom.runtime.home import Home
    facts = [Fact(by="loom:test", kind="lease", data={"thread": "work"}),
             Fact(by="loom:test", kind="body.moved", data={"thread": "work", "to_shell": "claude", "to_core": "opus"})]
    assert adapters.resolve_body(None, facts, "work") == ("claude", "opus", "quota recovery")


def test_repeated_real_core_failures_recover_quietly_and_increase_hold(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from brr.loom.runtime import usage
    from test_lifecycle import _parked_home
    clock = [time.time()]
    monkeypatch.setattr(body_limits, "time", SimpleNamespace(time=lambda: clock[0]))
    starts = tmp_path / "repeated-core-starts"
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    program = ("import os, sys\nfrom pathlib import Path\n"
               f"with Path({str(starts)!r}).open('a') as out: out.write(sys.argv[2] + '\\n')\n"
               "if sys.argv[2] == 'fable':\n"
               "    print(\"You've reached your Fable limit\", flush=True)\n"
               "    sys.exit(1)\n"
               f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n")
    home = _parked_home(tmp_path, monkeypatch, run=program, left="100")
    (home.root / "self/threads/inbox/seat").write_text("body: claude/fable\n")
    git(home.root / "self", "add", "threads")
    git(home.root / "self", "commit", "-m", "Pin Fable for repeated-limit proof")
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(lambda: starts.is_file() and starts.read_text().splitlines() == ["fable", "opus"]
                   and not mail(home.root, loom.facts(), "inbox"), 15, loom.dump)
        first = next(f.data["evidence"]["core_limit"] for f in loom.facts()
                     if f.kind == "attempt.ended" and f.data.get("evidence", {}).get("core_limit"))
        clock[0] = first["until"] + 1
        home.person.says("again", "please answer another question")
        wait_until(lambda: starts.is_file() and starts.read_text().splitlines() == ["fable", "opus", "fable", "opus"]
                   and not mail(home.root, loom.facts(), "inbox"), 15, loom.dump)
        limits = [f.data["evidence"]["core_limit"] for f in loom.facts()
                  if f.kind == "attempt.ended" and f.data.get("evidence", {}).get("core_limit")]
        assert len(limits) == 2
        assert limits[1]["until"] - clock[0] == 1800
        assert limits[1]["spell"] == limits[0]["spell"]
        assert not any("limit is reached" in sent["body"] or "continuing on" in sent["body"] for sent in home.sent)
        assert len([f for f in loom.facts() if f.kind == "body.moved"]) == 2
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_router_retries_command_after_authority_refusal_without_new_input(tmp_path, monkeypatch):
    from brr.loom.runtime import router as routing
    from brr.loom.runtime.ledger import LedgerView

    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("fenced-command", "second", "wake claude/opus")
    from connector_support import directories
    from brr.loom.runtime.connector import drain
    drain(loom.home, "relay", directories(loom.home)[0])
    facts = LedgerView(loom.facts())
    assert any(f.id == ident for f in facts)
    router = routing.Router(loom.home)
    monkeypatch.setattr(routing, "_routable", lambda *args: ["second"])

    # Authority expires between the initial router check and the command write.
    # Later checks stay fenced, so neither tick starts a process in this test.
    checks = iter([True, False])
    monkeypatch.setattr(router, "armed", lambda: next(checks, False))
    router.route(facts, {}, ("spare", "y"))
    assert not any(f.id == f"letter.disposed:{ident}" for f in facts)

    # No ledger refresh or new letter: the same revision must be retried.
    checks = iter([True, True])
    router.route(facts, {}, ("spare", "y"))
    disposition = next(f for f in facts if f.id == f"letter.disposed:{ident}")
    assert disposition.data["dispositions"][0]["body"] == "claude/opus"


@pytest.mark.parametrize("already_running", [False, True])
def test_continue_survives_restart_and_named_wake_is_one_off(tmp_path, monkeypatch, already_running):
    import sys
    from pathlib import Path

    from brr.loom.runtime import usage
    from brr.loom.runtime.project import fold

    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["codex"])
    home = _home(tmp_path, monkeypatch)
    # Keep the test gauge fresh while the connector and router process the command.
    monkeypatch.setattr(usage, "CACHE_TTL", 30)
    self_repo = home.root / "self"
    (self_repo / "threads/second/seat").write_text("body: claude/echo\n")
    git(self_repo, "add", "threads/second/seat")
    git(self_repo, "commit", "-m", "Keep the conflicting Claude seat pin.")
    bodies = home.root / "loom/bodies"
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    gate = tmp_path / "release-codex"
    starts = tmp_path / "codex-starts"
    codex = bodies / "codex/run"
    codex.write_text(
        f"#!{sys.executable}\nimport os, sys, time\nfrom pathlib import Path\n"
        f"with Path({str(starts)!r}).open('a') as out: out.write('start\\n')\n"
        f"while not Path({str(gate)!r}).exists(): time.sleep(0.02)\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    (bodies / "codex/usage").write_text(
        f"#!{sys.executable}\nprint('{{\"windows\":[{{\"name\":\"session\",\"left_pct\":70}}]}}')\n"
    )
    (bodies / "codex/usage").chmod(0o755)
    if not already_running:
        gate.touch()

    def leases(loom):
        return [f.data for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second"]

    def released(loom):
        return "second" not in fold(loom.facts()).holder

    loom = Loom(home.root)
    composer = _Composer(loom.home)
    loom.start()
    try:
        if already_running:
            composer.says("initial", "second", "a letter for Codex", body="codex")
            wait_until(starts.is_file, 10, loom.dump)
        else:
            wait_until(lambda: usage.reading(loom.home, "codex", cached_only=True), 10, loom.dump)
        command = composer.says("continue", "second", "Continue on Codex.")
        wait_until(lambda: any(f.id == f"letter.disposed:{command}" for f in loom.facts()), 10, loom.dump)
        if already_running:
            assert len(leases(loom)) == 1
            gate.touch()
        wait_until(lambda: leases(loom) and released(loom), 10, loom.dump)
        assert len(leases(loom)) == 1
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors

    loom = Loom(home.root)
    loom.start()
    try:
        composer.says("next", "second", "another question")
        wait_until(lambda: len(leases(loom)) == 2 and released(loom), 10, loom.dump)
        assert (leases(loom)[1]["shell"], leases(loom)[1]["body_source"]) == ("codex", "continue command")
        assert starts.read_text().splitlines() == ["start", "start"]
        assert leases(loom)[0]["body_source"] == ("wake word" if already_running else "continue command")
        assert next(f.data["dispositions"][0]["continuation"]
                    for f in loom.facts() if f.id == f"letter.disposed:{command}") == "codex"
        composer.says("override", "second", "wake spare/y")
        wait_until(lambda: len(leases(loom)) == 3, 10, loom.dump)
        assert (leases(loom)[2]["shell"], leases(loom)[2]["body_source"]) == ("spare", "wake word")
        assert adapters.resolve_body(loom.home, loom.facts(), "second") == (
            "claude", "echo", "this thread's seat pin"
        )
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_a_fuel_refusal_names_its_override_and_the_override_starts_the_body(tmp_path, monkeypatch):
    """His 11739: fuel is the one refusal, and its own words name the word that starts the body anyway."""
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    composer = _Composer(loom.home)
    ident = composer.says("continue", "second", "continue on claude")
    loom.start()
    try:
        wait_until(lambda: any(f.id == f"letter.disposed:{ident}" for f in loom.facts()), 10, loom.dump)
        [refused] = [f for f in loom.facts() if f.kind == "letter" and f.id.startswith("loom/wake-refused-")]
        assert "isn't available with a healthy limit right now. Reply wake claude to start it anyway." \
            in refused.data["body"]
        assert _leases(loom, "second") == []
        composer.says("override", "second", "wake claude")
        wait_until(lambda: _leases(loom, "second"), 10, loom.dump)
        lease = next(f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second")
        assert (lease.data["shell"], lease.data["body_source"]) == ("claude", "wake word")
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_wake_word_names_a_tank_and_the_key_starts_the_body(tmp_path, monkeypatch):
    """``/molt claude/opus@key`` picks the key tank on the same shell and core."""
    home = _home(tmp_path, monkeypatch)
    tanks = home.root / "loom/bodies/claude/tanks"
    tanks.write_text("plan\nnative\nkey env=ANTHROPIC_API_KEY\n")
    with (home.root / "loom/config.toml").open("a") as stream:
        stream.write('\ncredit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-test-key")
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("tank", "second", "/molt claude/opus@key")
    loom.start()
    try:
        wait_until(lambda: _leases(loom, "second"), 10, loom.dump)
        lease = next(f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second")
        assert (lease.data["shell"], lease.data["core"], lease.data.get("tank")) == ("claude", "opus", "key")
        assert ident not in {f.id for f in mail(home.root, loom.facts(), "second")}
        disposed = next(f for f in loom.facts() if f.id == f"letter.disposed:{ident}")
        assert disposed.data["dispositions"][0]["body"] == "claude/opus@key"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_wake_word_refuses_a_tank_it_cannot_run(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("tank", "second", "wake claude/opus@key")
    loom.start()
    try:
        wait_until(lambda: any(f.id == f"letter.disposed:{ident}" for f in loom.facts()), 10, loom.dump)
        refused = next(f for f in loom.facts() if f.kind == "letter" and f.id.startswith("loom/wake-refused-"))
        assert "cannot run" in refused.data["body"] and "key tank" in refused.data["body"]
        assert _leases(loom, "second") == []
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_wake_word_refuses_codex_core_on_a_chatgpt_login(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    codex = tmp_path / "codex-login"
    codex.mkdir()
    (codex / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt"}))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    # The parked home shadows codex with no gauge; give it one so a wake can name it.
    usage = home.root / "loom/bodies/codex/usage"
    usage.write_text("import json; print(json.dumps({'windows': [{'name': 'session', 'left_pct': 90}]}))\n")
    usage.chmod(0o755)
    loom = Loom(home.root)
    ident = _Composer(loom.home).says("chatgpt", "second", "/wake codex/core")
    loom.start()
    try:
        wait_until(lambda: any(f.id == f"letter.disposed:{ident}" for f in loom.facts()), 10, loom.dump)
        refused = next(f for f in loom.facts() if f.kind == "letter" and f.id.startswith("loom/wake-refused-"))
        assert "codex/core cannot run" in refused.data["body"]
        assert "Codex on a ChatGPT login refuses the model 'core'" in refused.data["body"]
        assert "Nothing was started" in refused.data["body"]
        assert _leases(loom, "second") == []
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_named_molt_rests_then_failed_key_pin_falls_back_with_persons_letter(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    from brr.loom.runtime import usage
    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime.project import fold

    home = _home(tmp_path, monkeypatch)
    home.fuel.write_text("100")
    claude = home.root / "loom/bodies/claude"
    (claude / "tanks").write_text("plan\nnative\nkey env=ANTHROPIC_API_KEY\n")
    with (home.root / "loom/config.toml").open("a") as stream:
        stream.write('\ncredit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-test-key")
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    (claude / "run").write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys\nfrom pathlib import Path\n"
        "if sys.argv[2] == 'opus':\n"
        "    sys.exit('Credit balance is too low')\n"
        "if sys.argv[2] == 'echo' and os.environ['BRNRD_THREAD'] == 'second':\n"
        "    from brr.loom.runtime.fakebody import Ctx\n"
        "    ctx = Ctx(Path(sys.argv[1]))\n"
        "    letter, = ctx.owed()\n"
        "    assert letter.body.strip() == 'okay molt to fable, thanks, it was a great session'\n"
        "    ctx.send('thread:second', note='acknowledged', re=letter.id)\n"
        "    subprocess.run([sys.executable, '-m', 'brr.loom.runtime', 'molt', '--room', str(ctx.room),\n"
        "                    '--why', 'carry on', '--body', 'claude/fable', '--reason', 'person requested Fable',\n"
        "                    '--stay'], check=True)\n"
        "    sys.exit(0)\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    self_repo = home.root / "self"
    seat = self_repo / "threads/second/seat"

    def pin(body):
        seat.write_text(f"body: {body}\n")
        git(self_repo, "add", "threads/second/seat")
        git(self_repo, "commit", "-m", f"Seat second on {body}")

    pin("claude/echo")

    loom = Loom(home.root)
    composer = _Composer(loom.home)

    def rested(count):
        facts = loom.facts()
        return (sum(f.kind == "lease" and f.data["thread"] == "second" for f in facts) == count
                and "second" not in fold(facts).holder)

    loom.start()
    try:
        inject_letter(home.root, to="thread:second", sender="p-ada",
                      body="okay molt to fable, thanks, it was a great session")
        wait_until(lambda: rested(2), 25, loom.dump)
        pin("claude/opus@key")
        composer.says("later", "second", "another question after resting")
        wait_until(lambda: rested(3), 15, loom.dump)
        assert _leases(loom, "second") == [("claude", "echo"), ("claude", "fable"), ("claude", "fable")]

        # An explicit one-shot wake clears the continuation, exposing the pin.
        composer.says("one-shot", "second", "wake claude/fable")
        wait_until(lambda: rested(4), 15, loom.dump)
        ident = composer.says("arrival", "second", "please answer this letter")
        wait_until(lambda: rested(6), 25, loom.dump)
        leases = [f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second"]
        pin, fallback = leases[-2:]
        assert (pin.data["core"], pin.data["tank"]) == ("opus", "key")
        assert fallback.data["core"] == "fable"
        reason = "seat pin failed to start: claude/opus@key: Credit balance is too low"
        assert reason in fallback.data["body_source"]
        wake = loom.home.room(fallback.data["strand"]) / "port/wake.md"
        assert reason in wake.read_text()
        assert ident in wake.read_text()
        ended = next(f for f in loom.facts() if f.kind == "attempt.ended"
                     and f.data["strand"] == pin.data["strand"])
        assert {"id": ident, "outcome": "retry", "reason": "seat pin failed to start"} in ended.data["dispositions"]

        composer.says("next", "second", "please answer another letter")
        wait_until(lambda: rested(7), 25, loom.dump)
        assert _leases(loom, "second")[-1] == ("claude", "fable")
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("author, error, failures", [
    ("person", "Credit balance is too low", 1),
    ("thread", "Credit balance is too low", 1),
    ("person", "startup refused", 2),
])
def test_failed_key_pin_falls_back_with_original_letter(tmp_path, monkeypatch, author, error, failures):
    import sys
    from pathlib import Path

    from brr.loom.runtime import usage
    from brr.loom.runtime.project import fold

    home = _home(tmp_path, monkeypatch)
    home.fuel.write_text("100")
    claude = home.root / "loom/bodies/claude"
    (claude / "tanks").write_text("plan\nnative\nkey env=ANTHROPIC_API_KEY\n")
    with (home.root / "loom/config.toml").open("a") as stream:
        stream.write('\ncredit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-test-key")
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    sent = tmp_path / "sent-letter"
    (claude / "run").write_text(
        f"#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\n"
        "if sys.argv[2] == 'opus':\n"
        f"    sys.exit({error!r})\n"
        "if os.environ['BRNRD_THREAD'] == 'inbox':\n"
        "    from brr.loom.runtime.fakebody import Ctx\n"
        "    ctx = Ctx(Path(sys.argv[1]))\n"
        "    trigger = next((letter for letter in ctx.owed()\n"
        "                    if letter.body.strip() == 'forward to second'), None)\n"
        f"    sent = Path({str(sent)!r})\n"
        "    if trigger is not None and not sent.exists():\n"
        "        ident = ctx.send('thread:second', 'please answer this letter', cite=trigger.id)\n"
        "        sent.write_text(ident)\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    self_repo = home.root / "self"
    seat = self_repo / "threads/second/seat"

    def pin(body):
        seat.write_text(f"body: {body}\n")
        git(self_repo, "add", "threads/second/seat")
        git(self_repo, "commit", "-m", f"Seat second on {body}")

    pin("claude/fable")

    loom = Loom(home.root)
    composer = _Composer(loom.home)

    def rested(count):
        facts = loom.facts()
        return (sum(f.kind == "lease" and f.data["thread"] == "second" for f in facts) == count
                and "second" not in fold(facts).holder)

    loom.start()
    try:
        composer.says("working", "second", "establish a working seat")
        wait_until(lambda: rested(1), 25, loom.dump)
        pin("claude/opus@key")
        if author == "person":
            ident = composer.says("arrival", "second", "please answer this letter")
        else:
            composer.says("forward", "inbox", "forward to second")
            wait_until(sent.is_file, 25, loom.dump)
            ident = sent.read_text()
        wait_until(lambda: rested(2 + failures), 25, loom.dump)
        leases = [f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "second"]
        assert [(lease.data["core"], lease.data.get("tank")) for lease in leases[1:-1]] == [
            ("opus", "key")
        ] * failures
        if failures == 2:
            first = next(f for f in loom.facts() if f.kind == "attempt.ended"
                         and f.data["strand"] == leases[1].data["strand"])
            assert {"id": ident, "outcome": "retry", "reason": "first failed attempt"} in first.data["dispositions"]
        pin, fallback = leases[-2:]
        assert (pin.data["core"], pin.data["tank"]) == ("opus", "key")
        assert fallback.data["core"] == "fable"
        reason = f"seat pin failed to start: claude/opus@key: {error}"
        assert reason in fallback.data["body_source"]
        wake = loom.home.room(fallback.data["strand"]) / "port/wake.md"
        assert reason in wake.read_text()
        assert ident in wake.read_text()
        ended = next(f for f in loom.facts() if f.kind == "attempt.ended"
                     and f.data["strand"] == pin.data["strand"])
        assert {"id": ident, "outcome": "retry", "reason": "seat pin failed to start"} in ended.data["dispositions"]

        composer.says("next", "second", "please answer another letter")
        wait_until(lambda: rested(3 + failures), 25, loom.dump)
        assert _leases(loom, "second")[-1] == ("claude", "fable")
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("eligible", [True, False])
def test_fresh_key_pin_uses_measured_spend_fallback(tmp_path, monkeypatch, eligible):
    import sys
    from datetime import datetime, timezone
    from pathlib import Path

    from brr.loom.runtime import usage

    home = _home(tmp_path, monkeypatch)
    home.fuel.write_text("100")
    bodies = home.root / "loom/bodies"
    (bodies / "claude/tanks").write_text("plan\nnative\nkey env=ANTHROPIC_API_KEY\n")
    with (home.root / "loom/config.toml").open("a") as stream:
        stream.write('\ncredit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-test-key")
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    (bodies / "claude/run").write_text(
        f"#!{sys.executable}\nimport os, sys\n"
        "if sys.argv[2] == 'opus':\n"
        "    sys.exit('Credit balance is too low')\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    (bodies / "codex/run").write_text(fake.read_text())
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex", "grok", "vibe"])
    (home.root / "loom/preferences.toml").write_text(
        'spend.burn = ["vibe", "grok", "codex"]\nspend.keep = "claude"\n'
    )
    gauge = home.root / "loom/usage/codex.json"
    gauge.parent.mkdir(exist_ok=True)
    now = time.time()
    gauge.write_text(json.dumps({"at": now, "windows": [{
        "name": "week", "left_pct": 35 if eligible else 0,
        "resets_at": datetime.fromtimestamp(now + 86400, timezone.utc).isoformat(),
    }]}))
    self_repo = home.root / "self"
    (self_repo / "threads/second/seat").write_text("body: claude/opus@key\n")
    git(self_repo, "add", "threads/second/seat")
    git(self_repo, "commit", "-m", "Pin fresh thread to Opus on credits")

    loom = Loom(home.root)
    ident = _Composer(loom.home).says("arrival", "second", "please answer this letter")

    def ended():
        return [f.data for f in loom.facts()
                if f.kind == "attempt.ended" and f.data["thread"] == "second"]

    loom.start()
    try:
        wait_until(lambda: len(ended()) >= 2, 30, loom.dump)
        if eligible:
            assert _leases(loom, "second") == [("claude", "opus"), ("codex", "")]
            assert ended()[0]["dispositions"] == [
                {"id": ident, "outcome": "retry", "reason": "seat pin failed to start"},
            ]
            lease = next(f for f in loom.facts()
                         if f.kind == "lease" and f.data["thread"] == "second" and f.data["shell"] == "codex")
            assert lease.data["tank"] == "plan"
            assert lease.data["body_source"] == "seat pin failed to start: claude/opus@key: Credit balance is too low"
            assert ident in (loom.home.room(lease.data["strand"]) / "port/wake.md").read_text()
        else:
            assert _leases(loom, "second") == [("claude", "opus")] * 2
            assert [attempt["dispositions"][0]["reason"] for attempt in ended()] == [
                "first failed attempt", "failure message owed to author",
            ]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("failures", [1, 2])
def test_fresh_pin_retries_and_a_later_molt_recovers_the_original_letter(tmp_path, monkeypatch, failures):
    import sys
    from pathlib import Path

    from brr.loom.runtime import usage
    from brr.loom.runtime.project import fold

    home = _home(tmp_path, monkeypatch)
    home.fuel.write_text("100")
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    claude = home.root / "loom/bodies/claude/run"
    attempts = tmp_path / "opus-attempts"
    claude.write_text(
        f"#!{sys.executable}\nimport os, sys\nfrom pathlib import Path\n"
        "if sys.argv[2] == 'opus':\n"
        f"    attempts = Path({str(attempts)!r})\n"
        "    with attempts.open('a') as log: log.write('start\\n')\n"
        f"    if len(attempts.read_text().splitlines()) <= {failures}:\n"
        "        sys.exit('startup refused')\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    self_repo = home.root / "self"
    (self_repo / "threads/second/seat").write_text("body: claude/opus\n")
    git(self_repo, "add", "threads/second/seat")
    git(self_repo, "commit", "-m", "Pin a fresh thread")

    loom = Loom(home.root)
    composer = _Composer(loom.home)

    def rested(count):
        facts = loom.facts()
        return (sum(f.kind == "lease" and f.data["thread"] == "second" for f in facts) == count
                and "second" not in fold(facts).holder)

    loom.start()
    try:
        ident = composer.says("original", "second", "please answer this later")
        wait_until(lambda: rested(2), 25, loom.dump)
        ends = [f.data for f in loom.facts() if f.kind == "attempt.ended" and f.data["thread"] == "second"]
        assert ends[0]["dispositions"][0]["reason"] == "first failed attempt"
        if failures == 1:
            assert ends[1]["cause"] == "idle"
            assert _leases(loom, "second") == [("claude", "opus")] * 2
        else:
            assert ends[1]["dispositions"][0]["reason"] == "failure message owed to author"
            assert ident not in {f.id for f in mail(home.root, loom.facts(), "second")}
            composer.says("switch", "second", "/molt claude/fable")
            wait_until(lambda: rested(3), 15, loom.dump)
            lease = next(f for f in reversed(loom.facts()) if f.kind == "lease" and f.data["thread"] == "second")
            assert lease.data["core"] == "fable"
            assert ident in (loom.home.room(lease.data["strand"]) / "port/wake.md").read_text()
        assert ident not in {f.id for f in mail(home.root, loom.facts(), "second")}
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("route", ["wake", "wake fable", "molt fable", "reincarnate claude/fable", "composer",
                                    "legacy refill", "measured refill", "reset advanced", "reset drift", "continue refill"])
def test_live_fable_limit_reaches_requested_seat(tmp_path, monkeypatch, route):
    import sys
    from pathlib import Path
    from datetime import datetime, timezone
    from brr.loom.runtime import usage
    from brr.loom.runtime.ledger import append

    explicit = route in {"wake", "wake fable", "molt fable", "reincarnate claude/fable", "composer"}
    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    seat = home.root / "self/threads/second/seat"
    seat.write_text("body: claude/fable\n")
    git(home.root / "self", "add", "threads")
    git(home.root / "self", "commit", "-m", "Seat Fable")
    starts = tmp_path / "starts"
    fake = Path(usage.__file__).parent / "bodies/fake/run"
    (home.root / "loom/bodies/claude/run").write_text(
        f"#!{sys.executable}\n"
        "import os, sys\nfrom pathlib import Path\n"
        "if os.environ['BRNRD_THREAD'] == 'second':\n"
        f"    with Path({str(starts)!r}).open('a') as out: out.write(sys.argv[2] + '\\n')\n"
        f"if {explicit!r} and sys.argv[2] == 'fable': raise SystemExit(\"You've reached your Fable limit\")\n"
        f"os.execv({str(fake)!r}, [{str(fake)!r}, *sys.argv[1:]])\n"
    )
    now = time.time()
    old_reset = now + 86400
    limit = {"shell": "claude", "core": "fable", "until": now + 3600, "count": 8}
    if route != "legacy refill":
        limit.update(refused_at=now - 60, week_left=28, reset_cap=old_reset)
    append(loom.home, Fact(kind="attempt.ended", by="loom:test",
                           at=datetime.fromtimestamp(now - 60, timezone.utc).isoformat(),
                           data={"strand": "s-prev", "gen": 1, "evidence": {"core_limit": limit}}))
    reset_shift = {"reset advanced": 86400, "reset drift": 5}.get(route, 0)
    fresh = {"at": now, "windows": [{
        "name": "week", "left_pct": {"legacy refill": 100, "measured refill": 80}.get(route, 28),
        "resets_at": datetime.fromtimestamp(old_reset + reset_shift,
                                           timezone.utc).isoformat(),
    }]}
    original = usage.reading
    def read(home, shell, *args, **kwargs):
        if shell != "claude":
            return original(home, shell, *args, **kwargs)
        if route == "continue refill":
            if kwargs.get("fresh"):
                fresh["windows"][0]["left_pct"] = 100
            elif fresh["windows"][0]["left_pct"] != 100:
                return None
        return fresh

    monkeypatch.setattr(usage, "reading", read)
    composer = _Composer(loom.home)
    composer.says("request", "second", "please help")
    if route == "composer":
        composer.says("pick", "second", "try this body", body="fable")
    elif explicit:
        composer.says("wake", "second", "/wake claude/fable" if route == "wake" else route)
    elif route == "continue refill":
        composer.says("continue", "second", "continue on fable")
    loom.start()
    try:
        def started_cores():
            if not starts.exists():
                return []
            # An append can create the file before publishing the first line.
            return starts.read_text().split("\n")[:-1]

        wait_until(started_cores, 10, loom.dump)
        if route == "reset drift":
            assert started_cores() == ["opus"]
            assert not any(f.kind == "core.refilled" for f in loom.facts())
        else:
            assert started_cores()[:1] == ["fable"]
        if explicit:
            wait_until(lambda: ("claude", "opus") in _leases(loom, "second"), 10, loom.dump)
            wait_until(lambda: not mail(home.root, loom.facts(), "second"), 10, loom.dump)
            wait_until(lambda: len(started_cores()) >= 2, 10, loom.dump)
            assert started_cores() == ["fable", "opus"]
            wait_until(lambda: any(m["to"] == "loom:ada" and "limit" in m["body"]
                                   and "claude/fable" in m["body"] for m in home.sent), 10, loom.dump)
            assert sum(f.kind == "attempt.ended" and
                       f.data.get("evidence", {}).get("core_limit", {}).get("core") == "fable"
                       for f in loom.facts()) == 2
        elif route != "reset drift":
            assert any(f.kind == "core.refilled" for f in loom.facts())
            if route == "continue refill":
                assert any(f.kind == "lease" and f.data.get("thread") == "second"
                           and f.data["body_source"] == "continue command"
                           and not f.data.get("probe_core") for f in loom.facts())
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_dated_core_limit_reads_provider_timezone(monkeypatch):
    from datetime import datetime

    now = datetime.fromisoformat("2026-12-23T02:33:41+00:00").timestamp()
    monkeypatch.setattr(body_limits.time, "time", lambda: now)
    lease = Fact(by="loom:test", kind="lease",
                 data={"strand": "s", "gen": 1, "shell": "claude", "core": "fable"})
    limit = body_limits.limit_evidence(
        [lease], "s", 1, "You've reached your Fable limit · resets Dec 26 at 1pm (Europe/Paris)"
    )["core_limit"]
    assert limit["known_reset"]
    assert limit["until"] == datetime.fromisoformat("2026-12-26T12:00:00+00:00").timestamp()


def test_named_wake_retries_the_same_parked_core_once(tmp_path, monkeypatch):
    from brr.loom.runtime.ledger import append
    from test_lifecycle import _parked_home

    home = _parked_home(tmp_path, monkeypatch, run='raise SystemExit("You\'ve reached your Fable limit")')
    loom = Loom(home.root)
    append(loom.home, Fact(kind="attempt.ended", by="loom:test",
                           data={"strand": "s-prev", "gen": 1, "evidence": {"core_limit": {
                               "shell": "claude", "core": "echo", "until": time.time() + 3600,
                           }}}))
    loom.start()
    try:
        wait_until(lambda: any(f.kind == "body.parked" for f in loom.facts()), 10, loom.dump)
        home.person.says("wake", "/wake claude/echo")
        wait_until(lambda: len([f for f in loom.facts() if f.kind == "body.parked"]) == 2, 15, loom.dump)
        facts = loom.facts()
        assert [(f.data["shell"], f.data["core"]) for f in facts if f.kind == "body.started"] == [("claude", "echo")]
        assert sum(f.kind == "attempt.ended" and
                   f.data.get("evidence", {}).get("core_limit", {}).get("core") == "echo" for f in facts) == 2
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_composer_command_skips_disposition_without_id(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime

    home = _home(tmp_path, monkeypatch)
    letter = Fact(kind="letter", by="person:ada",
                  data={"from": "person:ada", "to": "thread:second", "wake": "claude/opus"})
    facts = [Fact(kind="letter.disposed", by="loom:test", data={"dispositions": [{}]}), letter]
    monkeypatch.setattr(runtime, "_person_dms", lambda *args: [(letter, "channel:test")])
    monkeypatch.setattr(runtime, "_wake_letter", lambda *args, **kwargs: letter.id)

    assert runtime._commands(home, facts, "second", ("spare", "y"), parked=True) == [letter.id]


def test_composer_pick_changes_once_across_released_seats(tmp_path, monkeypatch):
    import sys
    from brr.loom.runtime import usage

    home = _home(tmp_path, monkeypatch)
    loom = Loom(home.root)
    for shell in ("spare", "claude"):
        (home.root / f"loom/bodies/{shell}/run").write_text(
            f"#!{sys.executable}\n"
            "import sys\nfrom pathlib import Path\n"
            "from brr.loom.runtime.fakebody import Ctx\n"
            "ctx = Ctx(Path(sys.argv[1]))\n"
            "for letter in ctx.owed():\n"
            "    ctx.send('thread:' + ctx.thread, note='ok', re=letter.id)\n"
        )
    original = usage.reading
    monkeypatch.setattr(usage, "reading", lambda home, shell, *args, **kwargs:
                        {"windows": []} if shell == "claude" else original(home, shell, *args, **kwargs))
    composer = _Composer(loom.home)

    def releases():
        return sum(f.kind == "released" and f.data.get("thread") == "second" for f in loom.facts())

    from brr.loom.runtime.ledger import append

    append(loom.home, Fact(kind="letter.disposed", by="loom:test", data={}))

    loom.start()
    try:
        for index, pick in enumerate(("claude/opus", "claude/opus", "claude/sonnet", "claude/opus"), 1):
            ident = composer.says(f"pick-{index}", "second", "please help", body=pick)
            wait_until(lambda: releases() >= index, 15, loom.dump)
            dispositions = {f.id for f in loom.facts() if f.kind == "letter.disposed"}
            assert (f"letter.disposed:{ident}#wake" in dispositions) == (index != 2)
        assert _leases(loom, "second") == [
            ("claude", "opus"), ("spare", "y"), ("claude", "sonnet"), ("claude", "opus")
        ]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_named_wake_reports_an_active_login_block(tmp_path, monkeypatch):
    from test_lifecycle import _parked_home

    home = _parked_home(tmp_path, monkeypatch, left="100",
                        run="raise SystemExit('Failed to authenticate: OAuth session expired')")
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(lambda: any(f.kind == "attempt.ended" and
                               f.data.get("evidence", {}).get("auth_block") for f in loom.facts()),
                   15, loom.dump)
        home.person.says("retry", "wake claude/echo")
        wait_until(lambda: any("logged out" in m["body"] and "Nothing was started" in m["body"]
                               for m in home.sent), 10, loom.dump)
        assert _leases(loom, "inbox") == [("claude", "echo")]
        assert any("please help" in f.data["body"] for f in mail(home.root, loom.facts(), "inbox"))
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("signed_out", [True, False], ids=["sign-in", "startup"])
@pytest.mark.parametrize("continued", [False, True], ids=["seat", "continued"])
def test_pin_uses_funded_body_without_a_finished_alternative(tmp_path, monkeypatch, signed_out, continued):
    from brr.loom.runtime import loom as runtime, usage
    from test_lifecycle import _parked_home

    restored = tmp_path / "restored"
    failure = "Failed to authenticate: OAuth session expired" if signed_out else "startup failed"
    home = _parked_home(
        tmp_path, monkeypatch, left="100",
        run=f"from pathlib import Path\nimport time\n"
            f"if not Path({str(restored)!r}).exists(): raise SystemExit({failure!r})\n"
            "time.sleep(30)",
    )
    monkeypatch.setattr(runtime, "AUTH_RETRY_SECONDS", 0.1)
    def spend(home, *, paced, exclude=""):
        assert not paced
        return "spare"

    monkeypatch.setattr(adapters, "spend_choice", spend)
    if signed_out:
        spare = home.root / "loom/bodies/spare/run"
        spare.write_text(spare.read_text().replace(
            "time.sleep(30)", f"while not pathlib.Path({str(restored)!r}).exists(): time.sleep(0.05)"
        ))
    original_reading = usage.reading

    def reading(home, shell, after=0, **kwargs):
        if shell == "claude" and after:
            if restored.exists():
                return {"windows": [{"name": "week"}], "at": time.time()}
            return {"windows": [], "error": "log in", "at": time.time()}
        return original_reading(home, shell, after, **kwargs)

    monkeypatch.setattr(usage, "reading", reading)
    loom = Loom(home.root)
    if continued:
        from brr.loom.runtime.ledger import append

        append(loom.home, Fact(kind="letter.disposed", by="loom:aaaa", id="letter.disposed:cmd", data={
            "dispositions": [{"id": "cmd", "outcome": "done", "thread": "inbox",
                              "body": "claude/echo", "continuation": "claude/echo"}]}))
    loom.start()
    try:
        def ended():
            return [f for f in loom.facts() if f.kind == "attempt.ended"
                    and f.data.get("thread") == "inbox"]

        wait_until(lambda: len(ended()) >= 2, 15, loom.dump)
        assert ended()[1].data["dispositions"][0]["reason"] == adapters.PIN_FALLBACK
        wait_until(home.starts.is_file, 10, loom.dump)
        assert _leases(loom, "inbox")[:3] == [("claude", "echo"), ("claude", "echo"), ("spare", "")]
        if signed_out:
            assert adapters.resolve_seat(loom.home, loom.facts(), "inbox")[2].endswith(
                "Claude Code is logged out")
            wait_until(lambda: any("carries on with spare" in m["body"] for m in home.sent), 10, loom.dump)
            assert sum("claude auth login" in m["body"] for m in home.sent) == 1
            restored.touch()
            assert adapters.resolve_seat(loom.home, loom.facts(), "inbox")[:3] == (
                "claude", "echo", "continue command" if continued else adapters.SEAT_PIN)
            home.person.says("back", "pick up from here")
            wait_until(lambda: len(_leases(loom, "inbox")) >= 4, 15, loom.dump)
            assert _leases(loom, "inbox")[3] == ("claude", "echo")
            wait_until(lambda: any(
                f.kind == "body.started" and f.data.get("gen") == 4 for f in loom.facts()
            ), 10, loom.dump)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_inbox_wake_survives_release_and_router_restart(tmp_path, monkeypatch):
    from test_lifecycle import _parked_home

    home = _parked_home(tmp_path, monkeypatch)
    run = home.root / "loom/bodies/spare/run"
    run.write_text(run.read_text().replace("time.sleep(30)", """
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(pathlib.Path(sys.argv[1]))
for letter in ctx.owed():
    ctx.send('thread:' + ctx.thread, note='ok', re=letter.id)
"""))
    for index in (1, 2):
        loom = Loom(home.root)
        home.person.says(f"switch-{index}", "/wake spare/y" if index == 1 else "more work")
        loom.start()
        try:
            wait_until(lambda: sum(f.kind == "released" and f.data.get("thread") == "inbox"
                                   for f in loom.facts()) >= index, 15, loom.dump)
            assert _leases(loom, "inbox") == [("spare", "y")] * index
        finally:
            loom.halt()
            kill_bodies(loom)
        assert not loom.errors


@pytest.mark.parametrize("cause,code,tank,expected", [
    ("idle", 0, "", ("spare", "y")),
    ("failed", 1, "", ("claude", "echo")),
    ("idle", 1, "", ("claude", "echo")),
    ("idle", 0, "key", ("claude", "echo")),
])
def test_recovery_requires_success_and_unchanged_pin(tmp_path, monkeypatch, cause, code, tank, expected):
    from test_lifecycle import _parked_home

    home = Loom(_parked_home(tmp_path, monkeypatch).root).home
    attempt = {"thread": "inbox", "strand": "s", "gen": 1}
    facts = [
        Fact(kind="lease", by="loom:test", data=dict(
            attempt, shell="spare", core="y", body_source=adapters.PIN_FALLBACK,
            configured_pin="claude/echo", remember_body=True, tank=tank)),
        Fact(kind="attempt.ended", by="loom:test", data=dict(attempt, cause=cause, code=code)),
    ]
    assert adapters.resolve_seat(home, facts, "inbox")[:2] == expected
    assert adapters.resolve_seat(home, facts, "inbox", text="body: claude/opus\n")[:2] == ("claude", "opus")


def test_failed_collector_with_stale_fuel_allows_real_start_and_retry(tmp_path, monkeypatch):
    from test_lifecycle import _parked_home

    home = _parked_home(tmp_path, monkeypatch, left="100", run="raise SystemExit('startup failed')")
    path = home.root / "loom/usage/claude.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": time.time() - 86400, "windows": [{"name": "week", "left_pct": 83}]}))
    (home.root / "loom/bodies/claude/usage").write_text("#!/bin/sh\nexit 1\n")
    monkeypatch.setattr(adapters, "spend_choice", lambda home, *, paced, exclude="": "spare")
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(home.starts.is_file, 25, loom.dump)
        assert _leases(loom, "inbox")[:3] == [("claude", "echo"), ("claude", "echo"), ("spare", "")]
        assert json.loads(path.read_text())["failed_at"] > time.time() - 60
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_replayed_inbox_core_fallback_expires_but_manual_choice_sticks(monkeypatch):
    from types import SimpleNamespace
    from brr.loom.runtime.ledger import LedgerView

    clock = [100]
    monkeypatch.setattr(body_limits, "time", SimpleNamespace(time=lambda: clock[0]))
    facts = []

    def run(gen, core, source, **evidence):
        attempt = dict(thread="inbox", strand=f"s{gen}", gen=gen)
        facts.extend([
            Fact(id=f"lease:{gen}", at=f"2026-01-01T00:0{gen}:00+00:00", kind="lease", by="loom:test", data=dict(
                attempt, shell="claude", core=core, body_source=source,
                configured_pin="claude/fable", remember_body=True)),
            Fact(id=f"end:{gen}", at=f"2026-01-01T00:0{gen}:01+00:00", kind="attempt.ended", by="loom:test", data=dict(
                attempt, cause="failed" if evidence else "idle", code=int(bool(evidence)), evidence=evidence)),
        ])

    run(1, "fable", adapters.SEAT_PIN, core_limit=dict(
        shell="claude", core="fable", refused_at=90, until=110))
    run(2, "opus", "quota recovery")
    run(3, "opus", adapters.SEAT_PIN)
    for history in (facts, LedgerView(facts)):
        clock[0] = 100
        assert adapters._working_inbox_body(history, "inbox", "claude/fable") == "claude/opus"
        clock[0] = 111
        assert adapters._working_inbox_body(history, "inbox", "claude/fable") == "claude/fable"
    run(4, "opus", "wake word")
    run(5, "opus", adapters.SEAT_PIN)
    assert adapters._working_inbox_body(LedgerView(facts), "inbox", "claude/fable") == "claude/opus"
