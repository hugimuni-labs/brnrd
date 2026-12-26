"""The 5h line: left, reset, burn by thread and a molt's cost, rendered through the boundary."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import burn, ledger, loom
from brr.loom.runtime.home import Home
from brr.loom.runtime.jack import _news
from brr.loom.runtime.port import render_boundary

from _step import write_thread

SEAT = "s-0000-seat"


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z")


def _request(path, stamp: float, tokens: int, ident: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps({"type": "assistant", "timestamp": _iso(stamp),
                                 "message": {"id": ident, "usage": {"input_tokens": tokens}}}) + "\n")


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(burn, "_FILES", {})
    monkeypatch.setattr(burn, "_WINDOW", {})
    monkeypatch.setattr(burn, "_MOLT", {})
    monkeypatch.setattr(burn, "_MEDIAN", {})
    monkeypatch.setattr(burn, "_LEASES", [None, None])
    return tmp_path / "claude" / "projects"


def _gauge(root, at: float, left: float, reset: float) -> None:
    folder = root / "loom/usage"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "claude.json").write_text(json.dumps({"at": at, "windows": [
        {"name": "session", "left_pct": left, "resets_at": _iso(reset)},
        {"name": "week", "left_pct": 97, "resets_at": _iso(at + 5 * 86400)}]}))


def test_the_boundary_prints_left_reset_burn_by_thread_and_molt(tmp_path, fresh):
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand, molted = f"s-{install}-a", f"s-{install}-m"
    now = time.time()
    at, reset = now - 60, now - 60 + 211 * 60
    old = at - 6 * 3600
    facts = ledger.LedgerView([
        Fact(kind="lease", by=f"loom:{install}", data={"strand": strand, "thread": "a", "shell": "claude", "gen": 1}),
        Fact(kind="lease", by=f"loom:{install}", data={"strand": molted, "thread": "a", "shell": "claude", "gen": 1}),
        Fact(kind="molt.cost", by=f"loom:{install}", at=_iso(old),
             data={"strand": molted, "thread": "a", "gen": 2, "tokens": 1}),
    ])
    room = fresh / burn._munged(home.room(strand)) / "one.jsonl"
    # 1.6M weighted since the window opened and 16 points used: 1e-5 points a token.
    _request(room, at - 3600, 1_000_000, "r1")
    _request(room, at - 600, 500_000, "r2")
    _request(room, at - 600, 500_000, "r2")  # the harness writes a request once per content block
    _request(room, at + 30, 9_000_000, "r3")  # after the reading: not in its numbers
    _request(fresh / "-Users-someone-elsewhere" / "x.jsonl", at - 1200, 100_000, "o1")
    # The molted body: 50k to its first act, then a warm turn that is not the boot.
    boot = fresh / burn._munged(home.room(molted)) / "boot.jsonl"
    _request(boot, old - 30, 30_000, "m1")
    _request(boot, old - 10, 20_000, "m2")
    _request(boot, old + 100, 999_999, "m3")
    _gauge(root, at, 84, reset)

    context = SimpleNamespace(thread="a", fuel="", why="", shell="claude")
    (home.room(strand) / "port/in").mkdir(parents=True)
    loom._boundary(home, facts, strand, 1, context)
    text = (home.room(strand) / "port/in/boundary.md").read_text()

    want = "5h claude: 84% left · reset in 211m · burn 12%/h (a 10, other 2) · molt 0.5%"
    assert want in text.splitlines()
    status = next(row for row in text.splitlines() if row.startswith("status:"))
    assert "5h" not in status


def test_under_five_points_used_the_burn_is_not_guessed(tmp_path, fresh):
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    now = time.time()
    _request(fresh / "-Users-someone" / "x.jsonl", now - 300, 400_000, "o1")
    _gauge(root, now, 97, now + 4 * 3600)
    line = burn.lines_for(home, ledger.LedgerView([]), "claude", "a")
    assert line == "5h claude: 97% left · reset in 240m"


def test_burn_waits_for_new_window_calibration_and_keeps_recent_requests(tmp_path, fresh):
    home = Home(tmp_path / "home")
    facts = ledger.LedgerView([])
    reset = time.time()
    transcript = fresh / "-Users-someone" / "x.jsonl"

    _request(transcript, reset - 600, 400_000, "old")
    _gauge(home.root, reset - 60, 80, reset)
    assert "burn 40%/h" in burn.lines_for(home, facts, "claude", "a")

    _gauge(home.root, reset, 100, reset + burn.WINDOW)
    assert burn.lines_for(home, facts, "claude", "a") == "5h claude: 100% left · reset in 300m"

    _request(transcript, reset + 60, 100_000, "new")
    _gauge(home.root, reset + 120, 95, reset + burn.WINDOW)
    assert burn.lines_for(home, facts, "claude", "a") == (
        "5h claude: 95% left · reset in 298m · burn 50%/h (other 50)"
    )


def test_a_codex_rollout_counts_its_cumulative_total_once():
    parse = burn._Codex()
    row = {"timestamp": "2026-11-28T12:48:05Z", "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 1000, "cached_input_tokens": 0, "output_tokens": 0}}}}
    first = parse(json.dumps(row).encode(), set())
    again = parse(json.dumps(row).encode(), set())
    assert first[1] == 1000 and again is None


def _token_count(path, stamp: str, total: int) -> None:
    with path.open("a") as handle:
        handle.write(json.dumps({"timestamp": stamp, "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": total, "cached_input_tokens": 0,
                                  "output_tokens": 0}}}}) + "\n")


def test_a_rollout_read_from_its_tail_counts_only_what_follows_the_first_total(tmp_path, monkeypatch):
    rollout = tmp_path / "rollout.jsonl"
    for minute, total in enumerate((1_000_000, 2_000_000, 3_000_000)):
        _token_count(rollout, f"2026-11-28T10:0{minute}:00Z", total)
    _token_count(rollout, "2026-11-28T12:00:00Z", 3_000_500)
    _token_count(rollout, "2026-11-28T12:01:00Z", 3_001_000)
    lines = rollout.read_bytes().splitlines(keepends=True)
    monkeypatch.setattr(burn, "_TAIL", len(b"".join(lines[-3:])) + 5)
    reader = burn._Rows(burn._Codex)
    rows = reader.read(rollout, 0.0)
    assert [weight for _, weight in rows] == [500, 500]
    _token_count(rollout, "2026-11-28T12:02:00Z", 3_002_000)
    assert [weight for _, weight in reader.read(rollout, 0.0)] == [500, 500, 1000]


@pytest.mark.parametrize("lease_extra", [{"tank": "key"}, {"body_source": "API credits"}])
def test_a_key_tank_lease_does_not_count_against_the_claude_plan(tmp_path, fresh, lease_extra):
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand = f"s-{install}-a"
    now = time.time()
    started = now - 600
    facts = ledger.LedgerView([Fact(
        kind="lease", by=f"loom:{install}", at=_iso(started),
        data={"strand": strand, "thread": "a", "shell": "claude", "gen": 1, **lease_extra},
    )])
    room = fresh / burn._munged(home.room(strand)) / "one.jsonl"
    _request(room, started - 120, 1000, "plan-row")
    _request(room, started, 2000, "key-at-start")
    _request(room, started + 120, 3000, "key-row")
    rows = burn.claude_requests(home, facts, now - 3600)
    assert len(rows) == 1
    at, weight, thread = rows[0]
    assert (weight, thread) == (burn.claude_weight({"input_tokens": 1000}), "a")
    assert at == pytest.approx(started - 120, abs=1e-3)


def test_a_strand_moved_from_key_back_to_plan_folds_each_lease(tmp_path, fresh):
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand = f"s-{install}-a"
    now = time.time()
    key_start, plan_start = now - 1200, now - 600
    facts = ledger.LedgerView([
        Fact(kind="lease", by=f"loom:{install}", at=_iso(key_start),
             data={"strand": strand, "thread": "a", "gen": 1, "shell": "claude", "tank": "key"}),
        Fact(kind="lease", by=f"loom:{install}", at=_iso(plan_start),
             data={"strand": strand, "thread": "a", "gen": 2, "shell": "claude"}),
    ])
    room = fresh / burn._munged(home.room(strand)) / "one.jsonl"
    _request(room, key_start + 60, 2000, "key-row")
    _request(room, plan_start + 60, 1000, "plan-row")
    rows = burn.claude_requests(home, facts, now - 3600)
    assert len(rows) == 1
    at, weight, thread = rows[0]
    assert (weight, thread) == (burn.claude_weight({"input_tokens": 1000}), "a")
    assert at == pytest.approx(plan_start + 60, abs=1e-3)


def test_a_plan_lease_keeps_counting_its_plan_rows(tmp_path, fresh):
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand = f"s-{install}-a"
    now = time.time()
    started = now - 600
    facts = ledger.LedgerView([Fact(
        kind="lease", by=f"loom:{install}", at=_iso(started),
        data={"strand": strand, "thread": "a", "shell": "claude", "gen": 1},
    )])
    room = fresh / burn._munged(home.room(strand)) / "one.jsonl"
    _request(room, started - 120, 1000, "before")
    _request(room, started + 120, 3000, "after")
    rows = burn.claude_requests(home, facts, now - 3600)
    assert [(weight, thread) for _, weight, thread in rows] == [
        (burn.claude_weight({"input_tokens": 1000}), "a"),
        (burn.claude_weight({"input_tokens": 3000}), "a"),
    ]


def test_go_cache_reads_weigh_go_prices_and_claude_keeps_its_own(tmp_path, fresh):
    usage = {"input_tokens": 10_000, "cache_read_input_tokens": 1_000_000}
    assert burn.claude_weight(usage) == 110_000
    assert burn.claude_weight(usage, "opencode-go") == 30_000
    root = tmp_path / "home"
    write_thread(root, "a", "# a\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand = f"s-{install}-a"
    now = time.time()
    started = now - 600
    facts = ledger.LedgerView([Fact(
        kind="lease", by=f"loom:{install}", at=_iso(started),
        data={"strand": strand, "thread": "a", "shell": "opencode-go", "gen": 1})])
    room = fresh / burn._munged(home.room(strand)) / "one.jsonl"
    room.parent.mkdir(parents=True)
    room.write_text(json.dumps({"type": "assistant", "timestamp": _iso(started + 60),
                                "message": {"id": "g1", "usage": usage}}) + "\n")
    rows = burn.requests(home, facts, "opencode-go", now - 3600, now)
    assert [(weight, thread) for _, weight, thread in rows] == [(30_000, "a")]
    assert burn.claude_requests(home, facts, now - 3600) == []


def test_a_moved_number_is_the_same_line_said_anew_and_not_gone():
    first = "5h claude: 84% left · reset in 211m · burn 32%/h (board-focus 19, inbox 10)"
    second = "5h claude: 80% left · reset in 206m · burn 30%/h (board-focus 18, inbox 9)"
    _, said, _, _ = _news(render_boundary(SEAT, 1, "inbox", [], set(), {}, pace=first), {"said": []}, False)
    same, _, _, _ = _news(render_boundary(SEAT, 1, "inbox", [], set(), {}, pace=first), {"said": said}, False)
    news, _, _, _ = _news(render_boundary(SEAT, 1, "inbox", [], set(), {}, pace=second), {"said": said}, False)
    assert first not in same
    assert second in news.splitlines()
    assert not any(row.startswith("gone:") for row in news.splitlines())
