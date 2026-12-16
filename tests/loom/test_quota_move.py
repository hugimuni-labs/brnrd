"""Permission and crash replay for cross-subscription quota continuation."""
import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, usage
from brr.loom.runtime.config import ConfigError
from brr.loom.runtime.home import Home
from brr.loom.runtime.loom import _wake_choice


@pytest.mark.parametrize("override, expected", [
    ('', None),
    ('quota.inbox = ["codex"]\n', ('codex', '')),
    ('quota.inbox = []\n', None),
    ('quota.inbox = []\nquota.inbox-seat = ["codex/selected"]\n', ('codex', 'selected')),
])
def test_role_permission_overrides_default(tmp_path, monkeypatch, override, expected):
    home = Home(tmp_path)
    monkeypatch.setattr(Home, 'main_thread', lambda self: 'inbox-seat')
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text('quota.default = ["codex"]\n' + override)
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    monkeypatch.setattr(usage, 'reading', lambda *args, **kwargs: {'windows': [{'left_pct': 75}]})
    assert adapters.quota_choice(home, 'inbox-seat', 'claude') == expected


@pytest.mark.parametrize('gauge', [None, {'windows': []}, {'windows': [{'left_pct': 0}]},
    {'error': 'probe failed', 'windows': [{'left_pct': 90}]},
    {'windows': [{'left_pct': 90}, {'left_pct': 0}]}])
def test_unknown_failed_or_dry_target_is_not_permission_to_move(tmp_path, monkeypatch, gauge):
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text('quota.default = ["codex"]\n')
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    monkeypatch.setattr(usage, 'reading', lambda *args, **kwargs: gauge)
    assert adapters.quota_choice(Home(tmp_path), 'work', 'claude') is None


def test_birth_order_and_spend_are_not_move_permission(tmp_path, monkeypatch):
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text(
        'bodies.order = ["claude", "codex"]\nspend.burn = ["codex"]\nspend.keep = "claude"\n')
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    assert adapters.quota_choice(Home(tmp_path), 'work', 'claude') is None


@pytest.mark.parametrize('value', ['"codex"', '[1]', '["codex/"]'])
def test_invalid_move_permission_is_refused(tmp_path, value):
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text(f'quota.default = {value}\n')
    with pytest.raises(ConfigError):
        adapters.quota_choice(Home(tmp_path), 'work', 'claude')


def test_durable_move_routes_after_crash_and_manual_wake_wins():
    lease = Fact(kind='lease', by='loom:test', data={'thread': 'work'})
    move = Fact(kind='body.moved', by='loom:test', data={'thread': 'work', 'to_shell': 'codex', 'to_core': ''})
    wake = Fact(kind='letter.disposed', by='loom:test', data={
        'dispositions': [{'thread': 'work', 'body': 'claude/opus'}]})
    assert _wake_choice([lease, move], 'work') == ('codex', '')
    assert _wake_choice([lease, wake, move], 'work') == ('claude', 'opus')
    assert _wake_choice([lease, move, lease], 'work') is None


@pytest.mark.parametrize('permission, expected', [
    ('', None), ('quota.work = []\n', None),
    ('quota.work = ["codex"]\n', ('codex', '')),
])
def test_pinned_seat_needs_its_own_permission(tmp_path, monkeypatch, permission, expected):
    home = Home(tmp_path)
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text('quota.default = ["codex"]\n' + permission)
    seat = home.thread_dir('work') / 'seat'
    seat.parent.mkdir(parents=True)
    seat.write_text('body: claude/opus\n')
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    monkeypatch.setattr(usage, 'reading', lambda *args, **kwargs: {'windows': [{'left_pct': 75}]})
    assert adapters.quota_choice(home, 'work', 'claude') == expected


@pytest.mark.parametrize('order, expected', [
    ('["claude"]', None), ('["claude", "codex"]', ('codex', '')),
])
def test_installed_target_must_also_be_enabled(tmp_path, monkeypatch, order, expected):
    import shutil
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text(
        f'bodies.order = {order}\nquota.default = ["codex"]\n')
    monkeypatch.setattr(shutil, 'which', lambda shell: f'/fake/{shell}')
    monkeypatch.setattr(usage, 'reading', lambda *args, **kwargs: {'windows': [{'left_pct': 75}]})
    assert adapters.quota_choice(Home(tmp_path), 'work', 'claude') == expected


def test_preferences_cache_observes_edits_and_removal(tmp_path, monkeypatch):
    from brr.loom.runtime import config
    home = Home(tmp_path)
    path = tmp_path / 'loom/preferences.toml'
    path.parent.mkdir()
    path.write_text('quota.default = ["codex"]\n')
    real_read = config.read_values
    reads = []
    def read(path):
        reads.append(path)
        return real_read(path)
    monkeypatch.setattr(config, 'read_values', read)
    for _ in range(5):
        assert adapters._preferences(home)[1]['quota.default'] == ['codex']
    assert reads == [path]
    path.write_text('quota.default = []\n')
    assert adapters._preferences(home)[1]['quota.default'] == []
    path.unlink()
    assert adapters._preferences(home)[1] == {}
    assert reads == [path, path, path]


def test_target_choice_never_starts_a_collector(tmp_path, monkeypatch):
    import json
    import time
    home = Home(tmp_path)
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text('quota.default = ["codex"]\n')
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    def unexpected(*args, **kwargs):
        pytest.fail('quota target inspection must not launch a collector')
    monkeypatch.setattr(usage.threading, 'Thread', unexpected)
    path = tmp_path / 'loom/usage/codex.json'
    path.parent.mkdir()
    assert adapters.quota_choice(home, 'work', 'claude') is None
    value = {'at': time.time(), 'windows': [{'name': 'session', 'left_pct': 75}]}
    path.write_text(json.dumps(value))
    assert adapters.quota_choice(home, 'work', 'claude') == ('codex', '')
    value['at'] -= usage.CACHE_TTL + 1
    path.write_text(json.dumps(value))
    assert adapters.quota_choice(home, 'work', 'claude') is None
    assert path.resolve() not in usage._REFRESHING


def test_source_shell_is_skipped_even_with_another_core(tmp_path, monkeypatch):
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/preferences.toml').write_text(
        'quota.default = ["claude/sonnet", "codex"]\n')
    monkeypatch.setattr(adapters, 'installed_shells', lambda home: ['claude', 'codex'])
    monkeypatch.setattr(usage, 'reading', lambda *args, **kwargs: {'windows': [{'left_pct': 75}]})
    assert adapters.quota_choice(Home(tmp_path), 'work', 'claude') == ('codex', '')


@pytest.mark.parametrize("installed, gauge, offered", [
    ([], {"windows": [{"left_pct": 70}]}, False),
    (["codex"], None, False),
    (["codex"], {"windows": []}, False),
    (["codex"], {"windows": [{"left_pct": 0}]}, False),
    (["codex"], {"error": "failed", "windows": [{"left_pct": 70}]}, False),
    (["codex"], {"windows": [{"left_pct": 70}]}, True),
])
def test_continue_only_offers_installed_healthy_targets(tmp_path, monkeypatch, installed, gauge, offered):
    from brr.loom.runtime.loom import _continue_targets
    monkeypatch.setattr(adapters, "installed_shells", lambda home: installed)
    def cached(home, shell, *, cached_only):
        assert cached_only
        return gauge
    monkeypatch.setattr(usage, "reading", cached)
    assert _continue_targets(Home(tmp_path), [], "work", ("claude", "opus")) == (
        [("codex", "")] if offered else [])


@pytest.mark.parametrize("text", ["Continue on Codex.", "continue on codex please", " continue on Codex!  "])
def test_conversational_continue_punctuation(text):
    from brr.loom.runtime.loom import CONTINUE
    assert CONTINUE.fullmatch(text.strip())[1].lower() == "codex"


@pytest.mark.parametrize("available, disabled, stale, blocked", [
    (True, False, False, False),
    (False, False, False, True),
    (None, False, False, True),
    (True, True, False, True),
    (True, False, True, True),
])
def test_credit_availability_at_the_stop_gate(tmp_path, monkeypatch, available, disabled, stale, blocked):
    import time
    from brr.loom.runtime.config import config_path

    home = Home(tmp_path)
    if disabled:
        path = config_path(home.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('allow_credits = "off"\n')
    reading = {"at": time.time() - (usage.CACHE_TTL if stale else 0),
               "credits": {"available": available},
               "windows": [{"name": "week", "left_pct": 0}]}
    monkeypatch.setattr(usage, "reading", lambda *args, **kwargs: reading)
    assert usage.below_floor(home, "claude") is blocked
    assert (usage.dry_until(home, "claude") is not None) is blocked
    reading["windows"][0]["name"] = "budget"
    assert usage.below_floor(home, "claude")


@pytest.mark.parametrize("budget, expected", [
    (100, ("anthropic-api", "claude-opus-5-5")),
    (1, ("anthropic-api", "claude-opus-5-5")),
    (0, ("codex", "")),
    ("pending", None),
    (None, ("codex", "")),
])
def test_claude_plan_exhaustion_uses_api_credits_before_quota_preferences(tmp_path, monkeypatch, budget, expected):
    from brr.loom.runtime.loom import _quota_target

    home = Home(tmp_path)
    (tmp_path / "loom").mkdir()
    (tmp_path / "loom/preferences.toml").write_text('quota.inbox = ["codex"]\n')
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    installed = ["claude", "codex"] if budget is None else ["claude", "codex", "anthropic-api"]
    monkeypatch.setattr(adapters, "installed_shells", lambda home: installed)
    gauges = {
        "codex": {"windows": [{"name": "week", "left_pct": 70}]},
        "anthropic-api": None if budget == "pending" else {"windows": [{"name": "month", "left_pct": budget}]},
    }
    monkeypatch.setattr(usage, "reading", lambda home, shell, **kwargs: gauges[shell])
    assert _quota_target(home, [], "inbox", "claude", "opus", None, True, "claude-opus-5-5") == expected


def test_api_credit_move_replays_with_its_source_model_and_board_label():
    from brr.loom.runtime.loom import _wake_selection
    from brr.loom.runtime.seatmodel import chosen

    move = Fact(kind="body.moved", by="loom:test", data={
        "thread": "inbox", "to_shell": "anthropic-api",
        "to_core": "claude-opus-5-5", "funding": "api-credits",
    })
    selection = _wake_selection([move], "inbox")
    assert selection[:2] == ("anthropic-api", "claude-opus-5-5")
    assert chosen(selection[2], selection[1]) == "on API credits"


def _credit_facts(model="claude-opus-5-5"):
    return [
        Fact(kind="lease", by="loom:a", id="lease:work:1", data={
            "thread": "work", "strand": "s-x", "gen": 1, "shell": "anthropic-api",
            "core": model, "body_source": "API credits"}),
        Fact(kind="seat.model", by="loom:a", id="seat.model:s-x:1", data={
            "thread": "work", "strand": "s-x", "gen": 1, "shell": "anthropic-api", "model": model}),
    ]


def test_dry_session_moves_to_api_credits_and_refill_moves_back(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _quota_target
    home = Home(tmp_path)
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex", "anthropic-api"])
    gauges = {
        "claude": {"windows": [{"name": "session", "left_pct": 0, "resets_at": 9_000_000_000}]},
        "anthropic-api": {"windows": [{"name": "month", "left_pct": 100}]},
    }
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    # Session dry: the Claude seat moves to the API on the observed model.
    assert _quota_target(home, _credit_facts(), "work", "claude", "opus", None, True,
                         "claude-opus-5-5") == ("anthropic-api", "claude-opus-5-5")
    # The API-credit seat stays on credits while the plan still binds.
    seat = _credit_facts()
    assert adapters.resolve_body(home, seat, "work") == (
        "anthropic-api", "claude-opus-5-5", "API credits")
    # The 5h window refills: the seat returns to (claude, the same model).
    gauges["claude"] = {"windows": [{"name": "session", "left_pct": 90}]}
    assert _quota_target(home, seat, "work", "anthropic-api", "claude-opus-5-5", None, False) == (
        "claude", "claude-opus-5-5")
    assert adapters.resolve_body(home, seat, "work") == (
        "claude", "claude-opus-5-5", "back on the plan")


def test_week_dry_then_refill_at_reset_returns_to_plan(tmp_path, monkeypatch):
    home = Home(tmp_path)
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex", "anthropic-api"])
    reset = 9_000_000_100
    gauges = {
        "claude": {"windows": [
            {"name": "session", "left_pct": 80, "resets_at": reset},
            {"name": "week", "left_pct": 0, "resets_at": reset}]},
        "anthropic-api": {"windows": [{"name": "month", "left_pct": 100}]},
    }
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    seat = _credit_facts()
    assert adapters.resolve_body(home, seat, "work") == (
        "anthropic-api", "claude-opus-5-5", "API credits")
    # At the weekly reset a fresh reading shows the new week.
    gauges["claude"] = {"windows": [
        {"name": "session", "left_pct": 85, "resets_at": reset + 18000},
        {"name": "week", "left_pct": 100, "resets_at": reset + 604800}]}
    assert adapters.resolve_body(home, seat, "work") == (
        "claude", "claude-opus-5-5", "back on the plan")


def test_move_back_records_plan_funding_and_wake_says_back_on_the_plan(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _record_move_back, _wake_selection
    from brr.loom.runtime.seatmodel import chosen
    home = Home(tmp_path)
    facts = _credit_facts()
    _record_move_back(home, facts, "work", "s-x", 1, "claude-opus-5-5", ("claude", "claude-opus-5-5"))
    move = next(f for f in facts if f.kind == "body.moved")
    assert move.data["funding"] == "plan" and move.data["to_shell"] == "claude"
    assert move.data["to_core"] == "claude-opus-5-5"
    selection = _wake_selection(facts, "work")
    assert selection == ("claude", "claude-opus-5-5", "back on the plan")
    assert chosen(selection[2], selection[1]) == "back on the plan"


def test_plan_return_waits_for_a_turn_boundary_before_switching_a_live_seat(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import _plan_return_target
    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    gauge = {"windows": [{"name": "session", "left_pct": 90}]}
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauge if shell == "claude" else None)
    facts = _credit_facts()
    room = tmp_path / "room"
    (room / "port").mkdir(parents=True)
    (room / "port/jack-state.json").write_text('{"turn_open": true}')
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "running", True, False, room) is None
    (room / "port/jack-state.json").write_text('{"turn_open": false}')
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "running", True, False, room) == ("claude", "claude-opus-5-5")


def test_re_pinned_seat_off_the_plan_is_not_held_on_api_credits(tmp_path, monkeypatch):
    home = Home(tmp_path)
    monkeypatch.setattr(Home, "main_thread", lambda self: "inbox")
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex", "anthropic-api", "opencode-go"])
    seat = home.thread_dir("work") / "seat"
    seat.parent.mkdir(parents=True)
    seat.write_text("body: opencode-go/deepseek-v4.1-flash\n")
    gauges = {
        "claude": {"windows": [{"name": "session", "left_pct": 0, "resets_at": 9_000_000_000}]},
        "anthropic-api": {"windows": [{"name": "month", "left_pct": 100}]},
    }
    monkeypatch.setattr(usage, "reading", lambda home, shell, *a, **k: gauges.get(shell))
    assert adapters.resolve_body(home, _credit_facts(), "work") == (
        "opencode-go", "deepseek-v4.1-flash", "this thread's seat pin")


def test_manual_anthropic_api_seat_is_not_moved_back(tmp_path, monkeypatch):
    from dataclasses import replace
    from brr.loom.runtime.loom import _plan_return_target
    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude"])
    monkeypatch.setattr(usage, "reading", lambda *a, **k: {"windows": [{"name": "session", "left_pct": 90}]})
    facts = _credit_facts()
    facts[0] = replace(facts[0], data={**facts[0].data, "body_source": "wake word"})
    room = tmp_path / "room"
    (room / "port").mkdir(parents=True)
    assert _plan_return_target(home, facts, "work", "s-x", 1, "claude-opus-5-5",
                               "parked", False, False, room) is None
