"""A body label may name its tank: claude/opus@key boots on the API key by request."""
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, providers, tanks, usage
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.port import PortError, write_send
from brr.loom.runtime.selfrepo import git

from test_wishes import ledger  # noqa: F401

FUTURE = 9_000_000_000


def _key_config(home, *, cap=10.0):
    path = home.root / "loom" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    path.write_text(existing + f'\ncredit_key = "env: TANK_KEY"\ncredit_daily_cap_usd = {cap}\n')


def _plan_ok():
    return {"at": time.time(), "windows": [
        {"name": "week", "left_pct": 80, "resets_at": FUTURE}]}


def _plan_dry():
    return {"at": time.time(), "windows": [
        {"name": "week", "left_pct": 0, "resets_at": FUTURE}]}


def test_body_labels_take_an_optional_tank():
    assert adapters.parse_body("claude/opus@key") == ("claude", "opus")
    assert adapters.parse_choice("claude/opus@key") == ("claude", "opus", "key")
    assert adapters.parse_choice("claude@native") == ("claude", "", "native")
    assert adapters.parse_choice("codex/gpt-6.1-sol@plan") == ("codex", "gpt-6.1-sol", "plan")
    assert adapters.body_label("claude", "opus", "key") == "claude/opus@key"
    assert adapters.body_label("claude", "", "key") == "claude@key"
    assert adapters.body_label("claude", "opus") == "claude/opus"
    with pytest.raises(ValueError, match="unknown tank"):
        adapters.parse_body("claude/opus@plasma")
    with pytest.raises(ValueError, match="shell or shell/core"):
        adapters.parse_body("bad/")


def test_send_refuses_unknown_unsupported_and_unusable_tank_labels(ledger, monkeypatch):
    home, seat = ledger
    _key_config(home)
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    kwargs = dict(to="thread:t1", sender="s-aaaa-test", body="Work", wish="new:Work",
                  repo_sources=("none",))
    with pytest.raises(PortError, match="unknown tank"):
        write_send(seat, body_choice="claude/opus@plasma", **kwargs)
    with pytest.raises(PortError, match="does not support the key tank"):
        write_send(seat, body_choice="codex@key", **kwargs)
    monkeypatch.delenv("TANK_KEY", raising=False)
    with pytest.raises(PortError, match="secret is not set") as missing:
        write_send(seat, body_choice="claude/opus@key", **kwargs)
    assert "credit_key" in str(missing.value)
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    path = home.root / "loom" / "config.toml"
    path.write_text(path.read_text().replace("credit_daily_cap_usd = 10.0", "credit_daily_cap_usd = 0"))
    with pytest.raises(PortError, match="daily cap") as capped:
        write_send(seat, body_choice="claude/opus@key", **kwargs)
    assert "credit_daily_cap_usd" in str(capped.value)
    assert not (home.root / "self/threads/t1").exists()


def _route_once(monkeypatch, home, thread):
    from brr.loom.runtime import lifecycle, loom, repos, router as routing
    monkeypatch.setattr(routing, "_routable", lambda home, facts: [thread])
    monkeypatch.setattr(routing, "main_snapshot", lambda home: {})
    monkeypatch.setattr(routing, "mail_by_thread", lambda facts, snap: {thread: [
        Fact(kind="letter", by="person:operator", id=f"letter:{thread}",
             data={"to": f"thread:{thread}"})]})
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
    facts = router.begin_tick(router.reader.refresh(home))
    facts = router.route(facts, {}, ("fake", "haiku"))
    return [f.data for f in facts if f.kind == "lease" and f.data.get("thread") == thread][-1]


def _booted_tank(monkeypatch, home, lease):
    from brr.loom.runtime import loom as runtime
    lease_fact = Fact(kind="lease", by="loom:aaaa", id="lease:new-work:1", data=lease)
    seen = []

    def spawn(room, argv, shell, thread, tank="plan"):
        seen.append((shell, thread, tank))
        return SimpleNamespace(pid=1), None

    monkeypatch.setattr(runtime, "_spawn", spawn)
    room = home.room(lease["strand"])
    (room / "port").mkdir(parents=True, exist_ok=True)
    run = SimpleNamespace(home=home, facts=[lease_fact],
                          o=SimpleNamespace(strand=lease["strand"], gen=lease["gen"], until=0),
                          c=SimpleNamespace(thread=lease["thread"], shell=lease["shell"], core=lease["core"]),
                          room=room, folder=adapters.resolve(home, lease["shell"]), values={}, bodies={})
    runtime._hand_spawn(run, None, None)
    return seen


def test_send_opens_a_thread_whose_first_boot_carries_brnrd_tank_key(ledger, monkeypatch):
    home, seat = ledger
    _key_config(home)
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    write_send(seat, to="thread:key-work", sender="s-aaaa-test", body="Build it",
               wish="new:Build it", body_choice="claude/opus@key", repo_sources=("none",))
    seat_file = git(home.root / "self", "show", "main:threads/key-work/seat").stdout
    assert seat_file.splitlines()[0] == "body: claude/opus@key"
    assert adapters.resolve_seat(home, [], "key-work") == (
        "claude", "opus", "this thread's seat pin", "key")
    # Even with the plan dry, the requested key tank makes the first lease and boot.
    dry = _plan_dry()
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: dry if shell == "claude" else None)
    lease = _route_once(monkeypatch, home, "key-work")
    assert (lease["shell"], lease["core"], lease.get("tank")) == ("claude", "opus", "key")
    assert _booted_tank(monkeypatch, home, lease) == [("claude", "key-work", "key")]


def test_molt_onto_key_carries_the_tank_to_the_next_lease(ledger, monkeypatch):
    from brr.loom.runtime import port
    from brr.loom.runtime.loom import _uncached_wake_choice, _wake_selection_full
    home, seat = ledger
    _key_config(home)
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    room = home.room("s-aaaa-test")
    (room / "port").mkdir(parents=True, exist_ok=True)
    fact_id = port.write_reincarnate(seat, "carry on", body="claude/opus@key", reason="burns the key")
    fields = port.parse_frontmatter((seat / "port/out" / f"{fact_id.split('/')[-1]}.md").read_text())
    assert fields["next_body"] == "claude/opus@key"
    molt = Fact(kind="reincarnate", by="strand:s-aaaa-test", id=fact_id, data={
        "strand": "s-aaaa-test", "gen": 1, "why": "carry on",
        "body": "claude/opus@key", "body_reason": "burns the key"})
    lease = Fact(kind="lease", by="loom:aaaa", id="lease:work:1", data={
        "thread": "work", "strand": "s-aaaa-test", "gen": 1, "shell": "claude", "core": "opus"})
    assert _uncached_wake_choice([lease, molt], "work") == (
        "claude", "opus", "chosen by brnrd: burns the key")
    assert _wake_selection_full([lease, molt], "work") == (
        "claude", "opus", "chosen by brnrd: burns the key", "key")
    from brr.loom.runtime.ledger import append, read_facts
    append(home, molt)
    selection = adapters.resolve_seat(home, read_facts(home), "work")
    assert selection == ("claude", "opus", "chosen by brnrd: burns the key", "key")
    next_lease = {"thread": "work", "strand": "s-aaaa-test", "gen": 2, "shell": selection[0],
                  "core": selection[1], "body_source": selection[2], "tank": selection[3]}
    assert _booted_tank(monkeypatch, home, next_lease) == [("claude", "work", "key")]
    # A molt onto an unusable key tank is refused with the cause.
    path = home.root / "loom" / "config.toml"
    path.write_text(path.read_text().replace("credit_daily_cap_usd = 10.0", "credit_daily_cap_usd = 0"))
    with pytest.raises(PortError, match="credit_daily_cap_usd"):
        port.write_reincarnate(seat, "again", body="claude/opus@key", reason="burns the key")


def test_seat_file_preferences_and_quota_lists_round_trip_the_tank(tmp_path, monkeypatch):
    home = Home(tmp_path)
    (tmp_path / "loom").mkdir(parents=True, exist_ok=True)
    _key_config(home)
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: claude/opus@key\n")
    assert adapters.seat_body(seat.read_text()) == "claude/opus@key"
    assert adapters.resolve_body(home, [], "work") == ("claude", "opus", "this thread's seat pin")
    assert adapters.resolve_seat(home, [], "work") == (
        "claude", "opus", "this thread's seat pin", "key")
    adapters.prefer(home, "default", "claude/opus@key")
    assert adapters.default_body(home) == "claude/opus@key"
    (tmp_path / "loom/preferences.toml").write_text(
        'model.default = "claude/opus@key"\nquota.work = ["claude/sonnet@key"]\n')
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    monkeypatch.setattr(usage, "reading", lambda *a, **k: _plan_ok())
    assert adapters.quota_target(home, "work", "codex") == ("claude", "sonnet", "key")
    assert adapters.quota_choice(home, "work", "codex") == ("claude", "sonnet")
    (tmp_path / "loom/preferences.toml").write_text('quota.work = ["codex@key"]\n')
    from brr.loom.runtime.config import ConfigError
    with pytest.raises(ConfigError, match="does not support the key tank"):
        adapters.quota_target(home, "work", "claude")


def _observe_home(tmp_path, monkeypatch, *, cap=10.0, gauge=None):
    from _step import write_thread
    home = Home(tmp_path)
    write_thread(home.root, "work", "Tank label proof", "answer-fast", wait="0")
    path = home.root / "loom" / "config.toml"
    path.write_text(f'credit_key = "env: TANK_KEY"\ncredit_daily_cap_usd = {cap}\n')
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauge or _plan_ok())
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    return home


def _key_lease_facts(strand, source="this thread's seat pin"):
    return [
        Fact(kind="lease", by="loom:aaaa", id=f"lease:work:{strand}", data={
            "thread": "work", "strand": strand, "gen": 1, "shell": "claude",
            "core": "opus", "body_source": source, "tank": "key"}),
    ]


def _spawn_after(monkeypatch, runtime, home, after, strand):
    selection = runtime._wake_selection_full(after, "work")
    lease = Fact(kind="lease", by="loom:aaaa", id="lease:work:2", data={
        "thread": "work", "strand": strand, "gen": 2, "shell": selection[0],
        "core": selection[1], "body_source": selection[2],
        **({"tank": selection[3]} if selection[3] else {})})
    seen = []

    def spawn(room, argv, shell, thread, tank="plan"):
        seen.append(tank)
        return SimpleNamespace(pid=1), None

    monkeypatch.setattr(runtime, "_spawn", spawn)
    room = home.room(strand)
    (room / "port").mkdir(parents=True, exist_ok=True)
    run = SimpleNamespace(home=home, facts=after + [lease],
                          o=SimpleNamespace(strand=strand, gen=2, until=0),
                          c=SimpleNamespace(thread="work", shell=selection[0], core=selection[1]),
                          room=room, folder=adapters.resolve(home, selection[0]), values={}, bodies={})
    runtime._hand_spawn(run, None, None)
    return selection, seen


def test_cap_reached_moves_the_key_seat_to_the_plan_with_its_reason(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    from brr.loom.runtime.seatmodel import chosen
    home = _observe_home(tmp_path, monkeypatch, cap=0)
    strand = "s-test-keystop"
    facts = _key_lease_facts(strand)
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert context.target == ("claude", "opus")
    assert context.target_funding == "plan"
    assert "daily cap" in context.target_reason and "credit_daily_cap_usd" in context.target_reason
    after = runtime._execute_body(home, {}, facts, observation, context)
    moved = next(f for f in after if f.kind == "body.moved")
    assert (moved.data["to_shell"], moved.data["to_core"]) == ("claude", "opus")
    assert moved.data["funding"] == "plan"
    assert "daily cap" in moved.data["reason"]
    selection, seen = _spawn_after(monkeypatch, runtime, home, after, strand)
    assert selection[:3] == ("claude", "opus", "back on the plan: " + moved.data["reason"])
    assert selection[3] == "plan"
    assert seen == ["plan"]
    assert chosen(selection[2], selection[1], selection[3]) == selection[2]
    notice = next(f for f in after if f.kind == "letter" and f.data.get("to") == "thread:work"
                  and "back on the plan" in str(f.data.get("body", "")))
    assert "daily cap" in notice.data["body"]


def test_a_named_key_seat_stays_on_the_key_while_the_plan_has_fuel(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch, cap=10, gauge=_plan_ok())
    strand = "s-test-keylive"
    facts = _key_lease_facts(strand, source="chosen by brnrd: burns the key")
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert context.target is None and context.target_funding == ""
    assert observation.gauge == "ok" and observation.target == ""
    row = runtime.TABLE[runtime.row_for(facts, observation)]
    assert row.next == "running" and "move" not in row.commands
    assert not any(f.kind == "body.moved" for f in facts)
    assert _booted_tank(monkeypatch, home, dict(facts[0].data)) == [("claude", "work", "key")]


def test_plan_dry_too_parks_the_key_seat_until_the_next_utc_day(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    fixed = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    gauge = {"at": fixed, "windows": [{"name": "week", "left_pct": 0, "resets_at": FUTURE}]}
    home = _observe_home(tmp_path, monkeypatch, cap=0, gauge=gauge)
    monkeypatch.setattr(runtime.time, "time", lambda: fixed)
    strand = "s-test-keypark"
    facts = _key_lease_facts(strand)
    home.room(strand).mkdir(parents=True)
    observation, context = runtime._observe_body(home, facts, strand, "work", 1, {})
    assert observation.gauge == "empty"
    assert context.target is None
    after = runtime._execute_body(home, {}, facts, observation, context)
    parked = next(f for f in after if f.kind == "body.parked")
    assert parked.data["window"] == "key"
    midnight = datetime(2026, 12, 17, 0, 0, 0, tzinfo=timezone.utc).timestamp()
    assert parked.data["until"] == midnight


def test_a_running_key_seat_lets_go_when_the_key_stops_paying(tmp_path, monkeypatch):
    from brr.loom.runtime import loom as runtime
    home = _observe_home(tmp_path, monkeypatch, cap=0)
    strand = "s-test-keyletgo"
    facts = _key_lease_facts(strand) + [
        Fact(kind="body.started", by="loom:aaaa", id=f"body.started:{strand}:1", data={
            "strand": strand, "gen": 1, "pid": 999999, "shell": "claude", "core": "opus"}),
    ]
    room = home.room(strand)
    (room / "port").mkdir(parents=True)
    (room / "port/jack-state.json").write_text('{"dry": 1.0}')
    runtime._observe_body(home, facts, strand, "work", 1, {}, alive=True)
    assert (room / "port/in/hold").read_text() == "end\n"


def test_menu_line_lists_the_key_tank_and_never_seated_bodies(tmp_path, monkeypatch):
    home = Home(tmp_path)
    (tmp_path / "loom").mkdir(parents=True, exist_ok=True)
    adapters.prefer(home, "default", "claude/opus")
    (tmp_path / "loom/config.toml").write_text(
        'credit_key = "env: TANK_KEY"\ncredit_daily_cap_usd = 10\n')
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    room = tmp_path / "rooms" / "s-test"
    (room / "self").mkdir(parents=True)
    tanks.note_key_room(home, "claude", room)
    folder = Path(providers._rooms_file(home, "claude-key").read_text().strip())
    folder.mkdir(parents=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = json.dumps({"type": "assistant", "timestamp": stamp, "message": {
        "id": "m1", "model": "claude-opus-5-5",
        "usage": {"input_tokens": 0, "output_tokens": 155_000}}})
    (folder / "a.jsonl").write_text(row + "\n")
    line = adapters.menu_line(home, cores={"claude": ["opus"]})
    assert "claude/opus@key · Anthropic API key · 3.10 of 10 USD today" in line
    assert "agy" in line and "opencode" in line
    monkeypatch.delenv("TANK_KEY")
    assert "@key" not in adapters.menu_line(home, cores={"claude": ["opus"]})


def test_the_board_thread_row_says_on_api_credits(tmp_path, monkeypatch):
    from brr.loom.runtime import snapshot
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.threadrow import work_row
    from _step import home_with_install, write_thread
    root = tmp_path / "home"
    write_thread(root, "work", "Work\n", "quit-now")
    home = home_with_install(root, "aaaa")
    append(home, Fact(kind="lease", by="loom:aaaa", id="lease:work:s-aaaa-keyst", data={
        "thread": "work", "strand": "s-aaaa-keyst", "gen": 1, "shell": "claude", "core": "opus",
        "body_source": "this thread's seat pin", "tank": "key"}))
    monkeypatch.setattr("brr.loom.runtime.loom.body_alive", lambda room: True)
    doc = snapshot.assemble(home, read_facts(home), load_config(home.root))
    row = next(t for t in doc["threads"] if t["id"] == "work")
    assert "on API credits" in row["strands"][-1]["body"]
    working = {**row, "strands": [{**row["strands"][-1], "state": "working"}]}
    assert "on API credits is working" in work_row(working, {})["line"]
