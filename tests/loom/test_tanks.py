"""Tanks inside one body: plan, native credits, a key on the same harness."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, providers, tanks, usage
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home

FUTURE = 9_000_000_000


def _key(home, monkeypatch, key="sk-tank"):
    path = home.root / "loom" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('credit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", key)


def _no_key(home, monkeypatch):
    path = home.root / "loom" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('credit_key = "env: ABSENT_TANK_KEY"\n')
    monkeypatch.delenv("ABSENT_TANK_KEY", raising=False)


def _dry_plan(**extra):
    payload = {"at": time.time(), "windows": [
        {"name": "session", "left_pct": 0, "resets_at": FUTURE}]}
    payload.update(extra)
    return payload


def _key_facts(model="claude-opus-5-5", source="API credits"):
    return [
        Fact(kind="lease", by="loom:a", id="lease:work:1", data={
            "thread": "work", "strand": "s-x", "gen": 1, "shell": "claude",
            "core": model, "body_source": source}),
        Fact(kind="seat.model", by="loom:a", id="seat.model:s-x:1", data={
            "thread": "work", "strand": "s-x", "gen": 1, "shell": "claude", "model": model}),
    ]


def test_every_bundled_body_declares_its_tanks(tmp_path):
    home = Home(tmp_path)
    assert [(t.name, t.supported, t.env) for t in tanks.declared(home, "claude")] == [
        ("plan", True, ""), ("native", True, ""), ("key", True, "ANTHROPIC_API_KEY")]
    for shell in ("codex", "grok"):
        assert [(t.name, t.supported) for t in tanks.declared(home, shell)] == [
            ("plan", True), ("native", True), ("key", False)]
    bodies = Path(tanks.__file__).parent / "bodies"
    folders = [p for p in bodies.iterdir() if p.is_dir() and (p / "run").is_file()]
    assert folders and all((p / "tanks").is_file() for p in folders)


def test_a_bad_tank_declaration_is_refused(tmp_path):
    folder = tmp_path / "loom" / "bodies" / "odd"
    folder.mkdir(parents=True)
    (folder / "run").write_text("#!/bin/sh\n")
    (folder / "tanks").write_text("plan\nkey\n")
    with pytest.raises(ValueError, match="key env"):
        tanks.declared(Home(tmp_path), "odd")
    (folder / "tanks").write_text("native\nplan\n")
    with pytest.raises(ValueError, match="order"):
        tanks.declared(Home(tmp_path), "odd")
    (folder / "tanks").write_text("plan\nplasma\n")
    with pytest.raises(ValueError, match="unknown tank"):
        tanks.declared(Home(tmp_path), "odd")


def test_an_unsupported_key_tank_is_never_spent(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = home.root / "loom" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('credit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-codex")
    assert tanks.key_usable(home, "codex", load_config(home.root)) is False
    with pytest.raises(ValueError, match="no supported key tank"):
        tanks.boot_env(home, "codex")


def test_dry_plan_moves_a_pinned_seat_to_the_key_tank_on_the_same_body(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _quota_target
    home = Home(tmp_path)
    _key(home, monkeypatch)
    (tmp_path / "loom" / "preferences.toml").write_text('quota.work = ["codex"]\n')
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: claude/claude-opus-5-5\n")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex"])
    gauges = {"claude": _dry_plan(),
              "codex": {"at": time.time(), "windows": [{"name": "week", "left_pct": 80, "resets_at": FUTURE}]}}
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    assert _quota_target(home, [], "work", "claude", "claude-opus-5-5", None, True) == (
        "claude", "claude-opus-5-5")


def test_an_unpinned_dry_seat_takes_a_permitted_plan_body_before_the_key(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _quota_target
    home = Home(tmp_path)
    _key(home, monkeypatch)
    (tmp_path / "loom" / "preferences.toml").write_text('quota.work = ["codex"]\n')
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex"])
    gauges = {"claude": _dry_plan(),
              "codex": {"at": time.time(), "windows": [{"name": "week", "left_pct": 80, "resets_at": FUTURE}]}}
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    assert _quota_target(home, [], "work", "claude", "claude-opus-5-5", None, True) == ("codex", "")


def _route_once(monkeypatch, home, thread="work"):
    """Route one unpinned thread through Router.route; the slow edges are cut out."""
    from brr.loom.runtime import lifecycle, loom, repos, router as routing
    from _step import write_thread

    write_thread(home.root, thread, "Route proof", "answer-fast", wait="0")
    monkeypatch.setattr(routing, "_routable", lambda home, facts: [thread])
    monkeypatch.setattr(routing, "main_snapshot", lambda home: {})
    monkeypatch.setattr(routing, "mail_by_thread", lambda facts, snap: {thread: [
        Fact(kind="letter", by="person:operator", id=f"letter:{thread}", data={"to": f"thread:{thread}"})]})
    monkeypatch.setattr(routing, "readme_for", lambda home, thread: None)
    monkeypatch.setattr(routing, "heir_of", lambda *a: None)
    monkeypatch.setattr(routing.Router, "_unrouted", lambda self, facts, known: facts)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    monkeypatch.setattr(loom, "_closures", lambda home, facts, threads: facts)
    monkeypatch.setattr(loom, "_person_dms", lambda *a: [])
    monkeypatch.setattr(loom, "_wake_choice", lambda *a: None)
    monkeypatch.setattr(adapters, "repos", lambda text, home=None: [])
    monkeypatch.setattr(repos, "require_body_author", lambda home: None)
    monkeypatch.setattr(loom, "_policy", lambda home, thread: {})
    monkeypatch.setattr(loom, "_start", lambda home, strand, thread, gen, bodies, facts, choice, **kw: facts)
    router = routing.Router(home)
    facts = router.begin_tick([])
    facts = router.route(facts, {}, ("fake", "haiku"))
    return next(f.data for f in facts if f.kind == "lease" and f.data.get("thread") == thread)


def _routing_home(tmp_path, monkeypatch, order):
    home = Home(tmp_path)
    path = home.root / "loom" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('body = "claude/opus"\ncredit_key = "env: TANK_KEY"\n')
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    (tmp_path / "loom" / "preferences.toml").write_text(
        "bodies.order = [" + ", ".join(f'"{name}"' for name in order) + "]\n")
    return home


def test_an_unpinned_dry_default_thread_takes_a_plan_body_before_the_key(tmp_path, monkeypatch):
    home = _routing_home(tmp_path, monkeypatch, ["claude", "opencode-go"])
    gauges = {"claude": _dry_plan(),
              "opencode-go": {"at": time.time(), "windows": [
                  {"name": "week", "left_pct": 80, "resets_at": FUTURE}]}}
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    monkeypatch.setattr(providers, "installed", lambda home, shell: shell in {"claude", "opencode-go"})
    lease = _route_once(monkeypatch, home)
    assert (lease["shell"], lease["core"], lease["body_source"]) == (
        "opencode-go", "", "body order after config body")


def test_an_unpinned_dry_default_thread_uses_the_key_when_no_plan_body_can_run(tmp_path, monkeypatch):
    home = _routing_home(tmp_path, monkeypatch, ["claude"])
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: _dry_plan() if shell == "claude" else None)
    monkeypatch.setattr(providers, "installed", lambda home, shell: shell == "claude")
    lease = _route_once(monkeypatch, home)
    assert (lease["shell"], lease["core"], lease["body_source"]) == ("claude", "opus", "API credits")


def test_a_pinned_dry_seat_keeps_its_key_path_over_a_plan_body(tmp_path, monkeypatch):
    home = _routing_home(tmp_path, monkeypatch, ["claude", "opencode-go"])
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: claude/opus\n")
    gauges = {"claude": _dry_plan(),
              "opencode-go": {"at": time.time(), "windows": [
                  {"name": "week", "left_pct": 80, "resets_at": FUTURE}]}}
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    monkeypatch.setattr(providers, "installed", lambda home, shell: shell in {"claude", "opencode-go"})
    lease = _route_once(monkeypatch, home)
    assert (lease["shell"], lease["core"], lease["body_source"]) == ("claude", "opus", "API credits")


def test_refill_moves_back_to_the_plan_on_the_same_body(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    gauge = _dry_plan()
    monkeypatch.setattr(usage, "reading",
                        lambda home, shell, *a, **k: gauge if shell == "claude" else None)
    facts = _key_facts()
    assert adapters.resolve_body(home, facts, "work") == ("claude", "claude-opus-5-5", "API credits")
    gauge["windows"][0]["left_pct"] = 90
    assert adapters.resolve_body(home, facts, "work") == (
        "claude", "claude-opus-5-5", "back on the plan")


def test_move_back_records_plan_funding_and_wake_says_back_on_the_plan(tmp_path):
    from brr.loom.runtime.loom import _record_move_back, _wake_selection
    from brr.loom.runtime.seatmodel import chosen
    home = Home(tmp_path)
    facts = _key_facts()
    _record_move_back(home, facts, "work", "s-x", 1, "claude-opus-5-5", ("claude", "claude-opus-5-5"))
    move = next(f for f in facts if f.kind == "body.moved")
    assert (move.data["from_shell"], move.data["to_shell"]) == ("claude", "claude")
    assert move.data["funding"] == "plan" and move.data["to_core"] == "claude-opus-5-5"
    selection = _wake_selection(facts, "work")
    assert selection == ("claude", "claude-opus-5-5", "back on the plan")
    assert chosen(selection[2], selection[1]) == "back on the plan"


def test_api_credit_move_replays_with_its_source_model_and_board_label():
    from brr.loom.runtime.loom import _wake_selection
    from brr.loom.runtime.seatmodel import chosen
    move = Fact(kind="body.moved", by="loom:test", data={
        "thread": "inbox", "from_shell": "claude", "from_core": "claude-opus-5-5",
        "to_shell": "claude", "to_core": "claude-opus-5-5", "funding": "api-credits"})
    selection = _wake_selection([move], "inbox")
    assert selection[:2] == ("claude", "claude-opus-5-5")
    assert chosen(selection[2], selection[1]) == "on API credits"


def test_plan_return_waits_for_a_turn_boundary_before_switching_a_live_seat(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _plan_return_target
    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    gauge = {"at": time.time(), "windows": [{"name": "session", "left_pct": 90, "resets_at": FUTURE}]}
    monkeypatch.setattr(usage, "reading",
                        lambda home, shell, *a, **k: gauge if shell == "claude" else None)
    facts = _key_facts()
    room = tmp_path / "room"
    (room / "port").mkdir(parents=True)
    (room / "port/jack-state.json").write_text('{"turn_open": true}')
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "running", True, False, room) is None
    (room / "port/jack-state.json").write_text('{"turn_open": false}')
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "running", True, False, room) == ("claude", "claude-opus-5-5")


def test_a_seat_pin_to_another_body_wins_over_the_key_tank(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex"])
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: codex\n")
    monkeypatch.setattr(usage, "reading",
                        lambda home, shell, *a, **k: _dry_plan() if shell == "claude" else None)
    assert adapters.resolve_body(home, _key_facts(), "work") == (
        "codex", "", "this thread's seat pin")


def test_a_seat_pin_to_another_model_keeps_its_model_on_the_key_tank(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: claude/claude-sonnet-5-5\n")
    monkeypatch.setattr(usage, "reading",
                        lambda home, shell, *a, **k: _dry_plan() if shell == "claude" else None)
    assert adapters.resolve_body(home, _key_facts(), "work") == (
        "claude", "claude-sonnet-5-5", "API credits")


def test_a_manual_claude_seat_is_not_held_on_the_key_tank(tmp_path, monkeypatch):
    from dataclasses import replace
    from brr.loom.runtime.loom import _plan_return_target
    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    monkeypatch.setattr(usage, "reading", lambda *a, **k: {
        "at": time.time(), "windows": [{"name": "session", "left_pct": 90, "resets_at": FUTURE}]})
    facts = _key_facts()
    facts[0] = replace(facts[0], data={**facts[0].data, "body_source": "wake word"})
    room = tmp_path / "room"
    (room / "port").mkdir(parents=True)
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "parked", False, False, room) is None


def test_native_credits_tank_stops_at_its_floor(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _no_key(home, monkeypatch)
    gauge = _dry_plan(credits={"available": True, "balance": 4.0})
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    config = load_config(home.root)
    assert tanks.native_usable(home, "claude", gauge, config) is False
    assert usage.dry_until(home, "claude") is not None
    gauge["credits"]["balance"] = 6.0
    assert tanks.native_usable(home, "claude", gauge, config) is True
    assert usage.dry_until(home, "claude") is None


def test_native_credits_tank_stops_at_its_daily_cap(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _no_key(home, monkeypatch)
    path = home.root / "loom" / "config.toml"
    path.write_text(path.read_text() + "credit_daily_cap_usd = 15\n")
    # Fixed noon UTC so now and now+60 never straddle UTC midnight.
    now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    first = _dry_plan(credits={"available": True, "balance": 500, "used": 10}, at=now)
    tanks.note_usage(home, "claude", first, now)
    later = _dry_plan(credits={"available": True, "balance": 480, "used": 30}, at=now)
    tanks.note_usage(home, "claude", later, now + 60)
    config = load_config(home.root)
    assert tanks.spent_today(home, "claude", "native", later, now + 60) == pytest.approx(20)
    assert tanks.native_usable(home, "claude", later, config, now + 60) is False
    path.write_text(path.read_text().replace("credit_daily_cap_usd = 15", "credit_daily_cap_usd = 25"))
    assert tanks.native_usable(home, "claude", later, load_config(home.root), now + 60) is True


def test_key_tank_stops_at_its_daily_cap(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    path = home.root / "loom" / "config.toml"
    path.write_text(path.read_text() + "credit_daily_cap_usd = 1\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    room = tmp_path / "rooms" / "s-test"
    (room / "self").mkdir(parents=True)
    tanks.note_key_room(home, "claude", room)
    folder = Path(providers._rooms_file(home, "claude-key").read_text().strip())
    folder.mkdir(parents=True)
    now = time.time()
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = json.dumps({"type": "assistant", "timestamp": stamp, "message": {
        "id": "m1", "model": "claude-opus-5-5",
        "usage": {"input_tokens": 0, "output_tokens": 100_000}}})
    (folder / "a.jsonl").write_text(row + "\n")
    assert tanks.key_usable(home, "claude", load_config(home.root), now) is False
    path.write_text(path.read_text().replace("credit_daily_cap_usd = 1", "credit_daily_cap_usd = 10"))
    assert tanks.key_usable(home, "claude", load_config(home.root), now) is True


def test_key_tank_has_no_daily_cap_by_default_and_the_menu_says_so(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    room = tmp_path / "rooms" / "s-test"
    (room / "self").mkdir(parents=True)
    tanks.note_key_room(home, "claude", room)
    folder = Path(providers._rooms_file(home, "claude-key").read_text().strip())
    folder.mkdir(parents=True)
    now = time.time()
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = json.dumps({"type": "assistant", "timestamp": stamp, "message": {
        "id": "m1", "model": "claude-opus-5-5",
        "usage": {"input_tokens": 0, "output_tokens": 100_000}}})
    (folder / "a.jsonl").write_text(row + "\n")
    config = load_config(home.root)
    assert config.credit_daily_cap_usd is None
    assert tanks.key_usable(home, "claude", config, now) is True
    words = tanks.key_menu_words(home, "claude", config, now)
    assert words.endswith(" USD today · no daily cap") and " of " not in words


def test_native_credits_tank_has_no_daily_cap_by_default(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _no_key(home, monkeypatch)
    now = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    first = _dry_plan(credits={"available": True, "balance": 500, "used": 10}, at=now)
    tanks.note_usage(home, "claude", first, now)
    later = _dry_plan(credits={"available": True, "balance": 480, "used": 300}, at=now)
    tanks.note_usage(home, "claude", later, now + 60)
    config = load_config(home.root)
    assert config.credit_daily_cap_usd is None
    assert tanks.spent_today(home, "claude", "native", later, now + 60) == pytest.approx(290)
    assert tanks.native_usable(home, "claude", later, config, now + 60) is True


def test_key_tank_boots_claude_code_with_the_key_from_the_tank(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch, key="sk-tank-secret")
    room = tmp_path / "rooms" / "s-test"
    (room / "port").mkdir(parents=True)
    (room / "port/wake.md").write_text("hello\n")
    captured = tmp_path / "env.json"
    argv_file = tmp_path / "argv.json"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"open({str(captured)!r}, 'w').write(json.dumps(dict(os.environ)))\n"
        f"open({str(argv_file)!r}, 'w').write(json.dumps(sys.argv))\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "PYTHONPATH": str(Path(adapters.__file__).parents[3]),
           "BRNRD_TANK": "key", "BRNRD_JACK": "/bin/true", "BRNRD_WAIT": "1",
           "BRNRD_STOP_TIMEOUT": "60", "BRNRD_WAKE": str(room / "port/wake.md"),
           "ANTHROPIC_AUTH_TOKEN": "should-go", "ANTHROPIC_BASE_URL": "http://x",
           "CLAUDE_CODE_OAUTH_TOKEN": "oauth"}
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("BRNRD_CORE", None)
    run = Path(tanks.__file__).parent / "bodies" / "claude" / "run"
    done = subprocess.run([str(run), str(room), "claude-opus-5-5"], env=env,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    seen = json.loads(captured.read_text())
    assert seen["ANTHROPIC_API_KEY"] == "sk-tank-secret"
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in seen and "ANTHROPIC_AUTH_TOKEN" not in seen
    assert "ANTHROPIC_BASE_URL" not in seen
    assert "sk-tank-secret" not in argv_file.read_text()
    assert "sk-tank-secret" not in (room / ".claude" / "settings.json").read_text()


def test_a_key_funded_seat_runs_through_a_dry_plan_and_stops_when_the_key_tank_stops(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _key(home, monkeypatch)
    gauge = _dry_plan()
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    config = load_config(home.root)
    # A plan seat is gated at the boundary, so the next boot can switch to the key.
    assert tanks.binding_window(home, "claude", gauge, config, on_key=False)["name"] == "session"
    assert usage.on_credits(home, "claude", gauge, config) is True
    # A seat already booted on the key tank is not gated by the dry plan.
    assert tanks.binding_window(home, "claude", gauge, config, on_key=True) is None
    assert usage.dry_until_for(home, "claude", on_key=True) is None
    # Until the key tank stops at its daily cap: then the dry plan gates again.
    path = home.root / "loom" / "config.toml"
    path.write_text(path.read_text() + "credit_daily_cap_usd = 0\n")
    assert tanks.binding_window(home, "claude", gauge, load_config(home.root), on_key=True)["name"] == "session"


def test_native_credits_cover_a_dry_plan_seat_until_the_tank_stops(tmp_path, monkeypatch):
    home = Home(tmp_path)
    _no_key(home, monkeypatch)
    gauge = _dry_plan(credits={"available": True, "balance": 100, "used": 1})
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    config = load_config(home.root)
    assert tanks.binding_window(home, "claude", gauge, config) is None
    assert usage.on_credits(home, "claude", gauge, config) is True
    gauge["credits"]["balance"] = 5.0  # at the default 5 dollar floor
    assert tanks.binding_window(home, "claude", gauge, config)["name"] == "session"
    assert usage.on_credits(home, "claude", gauge, config) is False


def _observe_home(tmp_path, monkeypatch, thread="work"):
    from _step import write_thread
    home = Home(tmp_path)
    _key(home, monkeypatch)
    write_thread(home.root, thread, "Tank proof", "answer-fast", wait="0")
    (home.root / "loom/config.toml").write_text('credit_key = "env: TANK_KEY"\n')
    return home


def _lease_facts(strand, shell="claude", core="claude-opus-5-5", source="wake word", gen=1):
    return [
        Fact(kind="lease", by="loom:t", id=f"lease:work:{gen}", data={
            "thread": "work", "strand": strand, "gen": gen, "shell": shell,
            "core": core, "body_source": source}),
        Fact(kind="seat.model", by="loom:t", id=f"seat.model:{strand}:{gen}", data={
            "thread": "work", "strand": strand, "gen": gen, "shell": shell, "model": core}),
    ]


def test_a_parked_plan_seat_with_a_dry_plan_targets_its_key_tank_on_the_same_body(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch)
    gauge = _dry_plan()
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    strand = "s-test-park"
    facts = _lease_facts(strand) + [
        Fact(kind="body.parked", by="loom:t", id=f"body.parked:{strand}:1:aaaaaa", data={
            "strand": strand, "gen": 1, "shell": "claude", "core": "claude-opus-5-5",
            "window": "session", "left_pct": 0, "until": FUTURE}),
    ]
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert context.target == ("claude", "claude-opus-5-5")
    assert context.target_funding == "api-credits"
    assert observation.target == "claude/claude-opus-5-5"


def _moved_and_tank(monkeypatch, runtime, home, facts, strand, observation, context):
    """Run the chosen move and spawn the next lease; returns (body.moved data, wake source, tanks)."""
    from types import SimpleNamespace
    after = runtime._execute_body(home, {}, facts, observation, context)
    moved = next(f for f in after if f.kind == "body.moved")
    selection = runtime._wake_selection(after, "work")
    next_facts = list(after) + [Fact(kind="lease", by="loom:t", id="lease:work:2", data={
        "thread": "work", "strand": strand, "gen": 2, "shell": selection[0],
        "core": selection[1], "body_source": selection[2]})]
    seen = []

    def spawn(room, argv, shell, thread, tank="plan"):
        seen.append(tank)
        return SimpleNamespace(pid=1), None

    monkeypatch.setattr(runtime, "_spawn", spawn)
    room = home.room(strand)
    (room / "port").mkdir(parents=True, exist_ok=True)
    run = SimpleNamespace(home=home, facts=next_facts,
                          o=SimpleNamespace(strand=strand, gen=2, until=FUTURE),
                          c=SimpleNamespace(thread="work", shell=selection[0], core=selection[1]),
                          room=room, folder=adapters.resolve(home, selection[0]), values={}, bodies={})
    runtime._hand_spawn(run, None, None)
    return moved.data, selection, seen


def test_a_model_limit_move_on_a_pinned_seat_is_plan_funded_and_boots_on_the_plan(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch)
    gauge = {"at": time.time(), "windows": [{"name": "week", "left_pct": 80, "resets_at": FUTURE}]}
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    strand = "s-test-limit"
    facts = _lease_facts(strand, core="fable", source="this thread's seat pin") + [
        Fact(kind="body.parked", by="loom:t", id=f"body.parked:{strand}:1:aaaaaa", data={
            "strand": strand, "gen": 1, "shell": "claude", "core": "fable",
            "window": "week", "left_pct": 80, "until": FUTURE}),
        Fact(kind="lease", by="loom:t", id="lease:inbox:prev", data={
            "thread": "inbox", "strand": "s-prev", "gen": 1, "shell": "claude",
            "core": "fable", "body_source": "this thread's seat pin"}),
        Fact(kind="attempt.ended", by="loom:t", id="attempt.ended:s-prev:1", data={
            "strand": "s-prev", "gen": 1, "evidence": {"core_limit": {
                "shell": "claude", "core": "fable", "until": FUTURE}}}),
    ]
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert context.target == ("claude", "opus")
    assert context.target_funding == ""
    moved, selection, tanks = _moved_and_tank(monkeypatch, runtime, home, facts, strand, observation, context)
    assert (moved["to_shell"], moved["to_core"]) == ("claude", "opus")
    assert "funding" not in moved
    assert selection == ("claude", "opus", "quota recovery")
    assert tanks == ["plan"]


def test_a_dry_week_on_a_pinned_seat_switches_to_the_key_on_the_same_core(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch)
    gauge = {"at": time.time(), "windows": [{"name": "week", "left_pct": 0, "resets_at": FUTURE}]}
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    strand = "s-test-week"
    facts = _lease_facts(strand, core="fable", source="this thread's seat pin") + [
        Fact(kind="body.parked", by="loom:t", id=f"body.parked:{strand}:1:aaaaaa", data={
            "strand": strand, "gen": 1, "shell": "claude", "core": "fable",
            "window": "week", "left_pct": 0, "until": FUTURE}),
    ]
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert context.target == ("claude", "fable")
    assert context.target_funding == "api-credits"
    moved, selection, tanks = _moved_and_tank(monkeypatch, runtime, home, facts, strand, observation, context)
    assert (moved["to_shell"], moved["to_core"], moved["funding"]) == ("claude", "fable", "api-credits")
    assert selection == ("claude", "fable", "API credits")
    assert tanks == ["key"]


def test_a_held_dry_plan_seat_lets_go_so_the_next_boot_uses_the_key_tank(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch)
    gauge = _dry_plan()
    monkeypatch.setattr(usage, "reading", lambda *a, **k: gauge)
    strand = "s-test-held"
    facts = _lease_facts(strand) + [
        Fact(kind="body.started", by="loom:t", id=f"body.started:{strand}:1", data={
            "strand": strand, "gen": 1, "pid": 999999, "shell": "claude", "core": "claude-opus-5-5"}),
    ]
    room = home.room(strand)
    (room / "port").mkdir(parents=True)
    (room / "port/jack-state.json").write_text('{"dry": 1.0}')
    runtime._observe_body(home, facts, strand, "work", 1, {}, alive=True)
    assert (room / "port/in/hold").read_text() == "end\n"
