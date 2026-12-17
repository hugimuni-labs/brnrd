"""PR 2: the key tank's spend on the strip, counted from its lease, and the strip's availability order."""

from __future__ import annotations

import dataclasses
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import config as config_mod, providers, snapshot, tanks
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def _request(path: Path, stamp: float, ident: str, tokens: int = 100_000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps({
            "type": "assistant",
            "timestamp": _iso(stamp),
            "message": {"id": ident, "model": "claude-opus-5-5",
                        "usage": {"output_tokens": tokens}},
        }) + "\n")


def _key_home(tmp_path, monkeypatch, cap: float = 10.0) -> Home:
    home = Home(tmp_path / "home")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom/config.toml").write_text(
        f'credit_key = "env: TANK_KEY"\ncredit_daily_cap_usd = {cap:g}\n')
    return home


def _key_run(home: Home, now: float, *, plan_rows: bool = False):
    """A room transcript with rows before and after its key lease; returns the transcript folder."""
    strand = "s-test-key001"
    room = home.room(strand)
    (room / "self").mkdir(parents=True)
    tanks.note_key_room(home, "claude", room)
    folder = Path(providers._rooms_file(home, "claude-key").read_text().strip())
    key_start = now - 600
    plan_start = now - 1800
    if plan_rows:
        append(home, Fact(kind="lease", by="loom:test", at=_iso(plan_start),
                          data={"strand": strand, "thread": "work", "gen": 1, "shell": "claude"}))
        _request(folder / "a.jsonl", plan_start + 300, "plan-row")
        _request(folder / "a.jsonl", key_start - 60, "just-before-key")
    _request(folder / "a.jsonl", key_start + 60, "key-row")
    append(home, Fact(kind="lease", by="loom:test", at=_iso(key_start),
                      data={"strand": strand, "thread": "work", "gen": 2, "shell": "claude",
                            "tank": "key"}))
    return folder, key_start


def test_key_spend_counts_only_from_the_key_lease_start(tmp_path, monkeypatch):
    now = time.time()
    home = _key_home(tmp_path, monkeypatch)
    _key_run(home, now, plan_rows=True)
    # One opus request of 100k output tokens is 2.00 USD; the two pre-lease rows do not count.
    assert tanks.spent_today(home, "claude", "key", None, now) == pytest.approx(2.0)
    row = tanks.key_spend_row(home, "claude", config_mod.load_config(home.root), now)
    assert row["spent_usd"] == pytest.approx(2.0)
    assert row["cap_usd"] == 10.0 and row["resets_at"].endswith("Z")
    strip_row = next(r for r in snapshot._fuel(home, {}, 10) if r["shell"] == "key")
    assert strip_row["tank"] == "key" and strip_row["state"] == "ok"
    assert strip_row["spent_usd"] == pytest.approx(2.0)
    assert strip_row["cap_usd"] == 10.0


def test_the_key_row_is_dry_at_its_daily_cap(tmp_path, monkeypatch):
    now = time.time()
    home = _key_home(tmp_path, monkeypatch, cap=1.0)
    _key_run(home, now)
    strip_row = next(r for r in snapshot._fuel(home, {}, 10) if r["shell"] == "key")
    assert strip_row["state"] == "dry" and strip_row["cap_usd"] == 1.0


def test_a_key_tank_with_no_cap_has_no_cap_on_the_row(tmp_path, monkeypatch):
    now = time.time()
    home = _key_home(tmp_path, monkeypatch)
    _key_run(home, now)
    real = config_mod.load_config
    monkeypatch.setattr(config_mod, "load_config",
                        lambda root: dataclasses.replace(real(root), credit_daily_cap_usd=None))
    row = tanks.key_spend_row(
        home, "claude", SimpleNamespace(credit_daily_cap_usd=None, credit_key="env: TANK_KEY"), now)
    assert row["spent_usd"] == pytest.approx(2.0)
    assert "cap_usd" not in row and "resets_at" not in row
    row = next(r for r in snapshot._fuel(home, {}, 10) if r["shell"] == "key")
    assert "cap_usd" not in row and row["state"] == "ok"


def test_fuel_rows_sort_by_availability_with_missing_last(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    home = Home(tmp_path)
    folder = tmp_path / "loom/usage"
    folder.mkdir(parents=True)

    def write(shell: str, windows: list, **extra) -> None:
        (folder / f"{shell}.json").write_text(json.dumps({
            "at": time.time(), "windows": windows, **extra}))

    write("claude", [{"name": "session", "left_pct": 15}, {"name": "week", "left_pct": 48}])
    write("codex", [{"name": "session", "left_pct": 93}])
    write("grok", [{"name": "week", "left_pct": 32}])
    write("drained", [{"name": "session", "left_pct": 0}])
    write("vibe", [], state="unmetered", reason="no gauge")
    rows = snapshot._fuel(home, {}, 10)
    assert [r["shell"] for r in rows] == ["codex", "grok", "claude", "drained", "vibe"]
