"""The body switch: only runnable cores in the menu, starting status in the snapshot, chat menus."""

import json
import time

import pytest
from datetime import datetime, timedelta, timezone

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, snapshot
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts


def _lease(strand, shell, core, gen=1):
    return Fact(kind="lease", by="loom:aaaa", id=f"lease:t:{strand}", data={
        "thread": "t", "strand": strand, "gen": gen, "shell": shell, "core": core})


def _ended(strand, *, failed, reads=False, gen=1):
    evidence = {"tail": "", **({"reads": {"calls": 3}} if reads else {}), "first_word_s": {}}
    return Fact(kind="attempt.ended", by="loom:aaaa", id=f"attempt.ended:{strand}:{gen}", data={
        "thread": "t", "strand": strand, "gen": gen,
        "cause": "failed" if failed else "idle", "evidence": evidence})


def test_a_core_whose_every_lease_failed_before_work_is_never_offered_again():
    facts = [
        _lease("s-aaaa-bad1", "codex", "core"), _ended("s-aaaa-bad1", failed=True),
        _lease("s-aaaa-good", "codex", "gpt-6.1-sol"), _ended("s-aaaa-good", failed=True, reads=True),
        _lease("s-aaaa-open", "claude", "opus"),
    ]
    assert adapters.unproven_cores(facts) == {("codex", "core")}
    assert adapters.lease_cores(facts) == {"codex": ["gpt-6.1-sol"], "claude": ["opus"]}
    # A core with one failed start and one working lease stays proven.
    facts.append(_lease("s-aaaa-ok", "codex", "core", gen=2))
    facts.append(_ended("s-aaaa-ok", failed=True, reads=True, gen=2))
    assert adapters.unproven_cores(facts) == set()
    assert adapters.lease_cores(facts)["codex"] == ["core", "gpt-6.1-sol"]


def test_the_wake_catalog_does_not_list_a_refused_core(tmp_path):
    from brr.loom.runtime.loom import WAKE, _shell_cores, _wake_body
    home = Home(tmp_path)
    facts = [_lease("s-aaaa-bad1", "codex", "core"), _ended("s-aaaa-bad1", failed=True)]
    assert "core" not in _shell_cores(home, facts, "t", "codex", ("claude", ""))
    said = _wake_body(home, facts, "t", ("claude", ""), WAKE.fullmatch("wake codex/core"))
    assert isinstance(said, str) and "No core 'core'" in said


def _codex_login(tmp_path, monkeypatch, mode):
    folder = tmp_path / "codex-login"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "auth.json").write_text(json.dumps({"auth_mode": mode}))
    monkeypatch.setenv("CODEX_HOME", str(folder))


def test_a_wake_refuses_codex_core_on_a_chatgpt_login_and_other_codex_cores_stay(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import WAKE, _core_for, _shell_cores, _wake_body
    home = Home(tmp_path / "home")
    facts = [_lease("s-aaaa-codex", "codex", "core")]
    _codex_login(tmp_path, monkeypatch, "chatgpt")
    assert "core" not in _shell_cores(home, facts, "t", "codex", ("claude", ""))
    assert _core_for(home, facts, "t", "codex", ("claude", "")) is None
    said = _wake_body(home, facts, "t", ("claude", ""), WAKE.fullmatch("wake codex/core"))
    assert isinstance(said, str)
    assert "codex/core cannot run" in said
    assert "Codex on a ChatGPT login refuses the model 'core'" in said
    # A bare wake or molt on a thread already seated on codex/core is refused too.
    retry = _wake_body(home, facts, "t", ("codex", "core"), WAKE.fullmatch("wake"))
    assert isinstance(retry, str) and "ChatGPT login" in retry
    other = _wake_body(home, facts, "t", ("claude", ""), WAKE.fullmatch("wake codex/gpt-5.6-sol"))
    assert other == ("codex", "gpt-5.6-sol", "")
    _codex_login(tmp_path, monkeypatch, "apikey")
    assert "core" in _shell_cores(home, facts, "t", "codex", ("claude", ""))
    assert _wake_body(home, facts, "t", ("claude", ""), WAKE.fullmatch("wake codex/core")) == (
        "codex", "core", "")


def test_presence_says_who_is_starting_on_which_tank_and_why(tmp_path):
    root = tmp_path / "home"
    (root / "self/threads/inbox").mkdir(parents=True)
    (root / "self/threads/inbox/README.md").write_text(
        "---\nid: inbox\nstatus: open\ntense: plan\n---\n# The inbox\n")
    home = Home(root, install="aaaa")
    now = time.time()
    reset = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    (root / "loom/usage").mkdir(parents=True)
    (root / "loom/usage/claude.json").write_text(json.dumps({
        "at": now, "windows": [
            {"name": "session", "left_pct": 96, "resets_at": reset},
            {"name": "week", "left_pct": 3, "resets_at": reset}]}))
    (root / "loom/config.toml").write_text('body = "claude/opus"\nhold_floor_pct = 5\n')
    append(home, Fact(kind="lease", by="loom:aaaa", id="lease:inbox:1", data={
        "thread": "inbox", "strand": "s-aaaa-old1", "gen": 1, "shell": "claude", "core": "opus",
        "body_source": "this thread's seat pin"}))
    append(home, Fact(kind="letter.disposed", by="loom:aaaa", id="letter.disposed:cmd", data={
        "dispositions": [{"id": "cmd", "outcome": "done", "reason": "wake: on claude/opus@key",
                          "thread": "inbox", "body": "claude/opus@key", "continuation": None}]}))
    doc = snapshot.assemble(home, read_facts(home), load_config(home.root))
    seat = doc["presence"]
    assert seat["state"] == "starting"
    assert seat["body"] == "claude/opus@key"
    assert seat["starting"] == "starting claude/opus on the key, the plan is at 3%"
    from brnrd import schemas
    schemas.LoomPresenceIn.model_validate(seat)


def test_the_telegram_connector_publishes_the_switch_commands(tmp_path, monkeypatch):
    import importlib.machinery
    import importlib.util
    import sys
    from pathlib import Path

    from brr.loom.runtime import connector
    from _step import write_thread

    root = tmp_path / "home"
    write_thread(root, "inbox", "Brnrd", "quit-now")
    (root / "loom/config.toml").write_text('body = "claude/opus"\n')
    folder = Path(connector.__file__).parent / "connectors/telegram"
    monkeypatch.setenv("BRNRD_STATE", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("BRNRD_HOME", str(root))
    monkeypatch.delitem(sys.modules, "common", raising=False)
    monkeypatch.syspath_prepend(str(folder))
    loader = importlib.machinery.SourceFileLoader("telegram_in_menu", str(folder / "in"))
    spec = importlib.util.spec_from_loader("telegram_in_menu", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    try:
        menu = module.wake_commands()
        assert [c["command"] for c in menu] == ["wake", "molt"]
        assert all(3 <= len(c["description"]) <= 256 for c in menu)
        assert "claude/opus" in menu[0]["description"]
        calls = []
        monkeypatch.setattr(module, "call", lambda method, payload, **kw: calls.append((method, payload)))
        module.publish_commands()
        assert calls and calls[0][0] == "setMyCommands"
        assert calls[0][1]["commands"] == menu
    finally:
        sys.modules.pop("common", None)


def test_the_composer_wake_command_leases_and_starts_a_body_end_to_end(tmp_path, monkeypatch):
    """The receipt the inbox asked for: '/wake claude/sonnet' through the composer path to a test thread."""
    from _step import Loom, kill_bodies, wait_until
    from test_composer_wake import _Composer

    from test_composer_wake import _home
    home = _home(tmp_path, monkeypatch)
    home.fuel.write_text("100")  # a healthy gauge: the switch is not parked on fuel
    loombox = Loom(home.root)
    ident = _Composer(loombox.home).says("ev_proof", "inbox", "/wake claude/sonnet")
    loombox.start()
    try:
        wait_until(lambda: any(f.kind == "lease" and f.data["thread"] == "inbox" and f.data["shell"] == "claude"
                               and f.data["core"] == "sonnet" for f in loombox.facts()), 15, loombox.dump)
        lease = next(f for f in loombox.facts() if f.kind == "lease" and f.data["thread"] == "inbox"
                     and f.data["shell"] == "claude" and f.data["core"] == "sonnet")

        def start_line():
            log = home.root / "loom/loom.log"
            if not log.is_file():
                return None
            return next((line for line in log.read_text().splitlines()
                         if " thread inbox " in line and " pid " in line
                         and line.split()[-1] == "claude/sonnet"), None)

        wait_until(lambda: start_line() is not None, 15, loombox.dump)
        start = start_line()
        print("PROOF lease:", lease.at, lease.by, lease.id, json.dumps(lease.data, sort_keys=True))
        print("PROOF start:", start)
        assert lease.data["shell"] == "claude" and lease.data["core"] == "sonnet"
        assert lease.data["body_source"] == "wake word"
        from _step import mail
        assert ident not in {f.id for f in mail(home.root, loombox.facts(), "inbox")}
    finally:
        loombox.halt()
        kill_bodies(loombox)
    assert not loombox.errors


def test_advertised_codex_cores_are_available_before_any_lease(tmp_path, monkeypatch, capsys):
    from brr import runner_cores
    from brr.loom.runtime.loom import WAKE, _wake_body, _wake_catalog
    from brr.loom.runtime.verbs_loom import _send, body_lines

    home = Home(tmp_path)
    _codex_login(tmp_path, monkeypatch, "chatgpt")
    (tmp_path / "codex-login/models_cache.json").write_text(json.dumps({
        "models": [{"slug": core} for core in ("gpt-6.2-sol", "gpt-6.3-astra", "core")]
    }))
    monkeypatch.setattr(runner_cores, "_codex_feed_cache_path", lambda: tmp_path / "feed.json")
    real_which = runner_cores.shutil.which
    monkeypatch.setattr(runner_cores.shutil, "which", lambda binary: (
        "/synthetic/codex" if binary == "codex" else real_which(binary)))
    monkeypatch.setattr(runner_cores, "_probe_shell_models_cached", lambda shell, *a, **kw: (
        pytest.fail("Codex discovery spawned a help probe with a feed on disk") if shell == "codex" else ()))
    leased = ("claude", "opus")
    menu = adapters.home_body_menu(home, facts=[])
    delegation = " ".join(body_lines(home, [], None))
    room = tmp_path / "rooms/s-ae66-test"
    room.mkdir(parents=True)
    with pytest.raises(SystemExit) as help_exit:
        _send(["--room", str(room), "--help"])
    assert help_exit.value.code == 0
    send_help = capsys.readouterr().out
    refusal = _wake_body(home, [], "inbox", leased, WAKE.fullmatch("/molt codex/6.3-astra"))
    assert _wake_catalog(home, [], "inbox", leased) in refusal
    assert "local discovery may be incomplete" in refusal.lower()
    for core in ("gpt-6.2-sol", "gpt-6.3-astra"):
        assert core in refusal
        assert f"codex/{core}" in menu["choices"]
        assert f"codex/{core}" in delegation
        assert f"codex/{core}" in send_help
        assert _wake_body(home, [], "inbox", leased, WAKE.fullmatch(f"/molt codex/{core}")) == (
            "codex", core, "")
    assert "codex/core" not in menu["choices"]
