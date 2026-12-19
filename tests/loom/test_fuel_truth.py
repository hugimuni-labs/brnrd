"""PR 1, readings tell the truth: stale rows, one OpenCode Go row, plain words, key leases.

Each behaviour is read through the caller the defect used: ``_refresh`` / ``shell_fuels``
for the status line, ``snapshot._fuel`` for the strip row, and the real body scripts.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brr.loom.runtime import snapshot, usage
from brr.loom.runtime.home import Home


def _script(path: Path, body: str) -> Path:
    path.write_text(f"#!{sys.executable}\n{body}\n")
    path.chmod(0o755)
    return path


def _reading(root: Path, shell: str, payload: dict) -> Path:
    path = root / "loom" / "usage" / f"{shell}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return path


GOOD = "import json; print(json.dumps({'windows': [{'name': 'session', 'left_pct': 84}]}))"


def test_a_probe_that_exits_non_zero_keeps_last_good_windows_and_their_at(tmp_path):
    home = Home(tmp_path)
    path = tmp_path / "loom/usage/probe.json"
    good = _script(tmp_path / "good.py", GOOD)
    bad = _script(tmp_path / "bad.py", "import sys; sys.exit(3)")
    usage._refresh(path, good)
    first = json.loads(path.read_text())
    assert first["windows"] == [{"name": "session", "left_pct": 84}] and "error" not in first

    path.with_suffix(".lock").write_text("0")
    usage._refresh(path, bad)
    second = json.loads(path.read_text())
    assert second["windows"] == first["windows"] and second["at"] == first["at"]
    assert "exited 3" in second["error"]
    words = usage.shell_fuels(home)["probe"]
    assert words.startswith("session 84% (stale, read ")
    row, = snapshot._fuel(home, {}, 10)
    assert row["state"] == "stale" and row["error"] == "fails"
    assert row["gauges"] == [{"window": "session", "left_pct": 84}]
    assert row["read_at"] == snapshot._iso(first["at"])


def test_a_timed_out_probe_keeps_last_good_windows(tmp_path, monkeypatch):
    path = tmp_path / "loom/usage/slow.json"
    good = _script(tmp_path / "good.py", GOOD)
    slow = _script(tmp_path / "slow.py", "import time; time.sleep(5)")
    usage._refresh(path, good)
    first = json.loads(path.read_text())
    monkeypatch.setitem(usage.PROBE_TIMEOUTS, "slow", 0.2)
    path.with_suffix(".lock").write_text("0")
    usage._refresh(path, slow)
    second = json.loads(path.read_text())
    assert second["windows"] == first["windows"] and second["at"] == first["at"]
    assert "timed out" in second["error"]


def test_a_collector_error_payload_keeps_last_good_windows(tmp_path):
    path = tmp_path / "loom/usage/probe.json"
    good = _script(tmp_path / "good.py", GOOD)
    broken = _script(
        tmp_path / "broken.py",
        "import json; print(json.dumps({'windows': [], 'error': 'no quota buckets parsed'}))",
    )
    usage._refresh(path, good)
    first = json.loads(path.read_text())
    path.with_suffix(".lock").write_text("0")
    usage._refresh(path, broken)
    second = json.loads(path.read_text())
    assert second["windows"] == first["windows"] and second["at"] == first["at"]
    assert second["error"] == "no quota buckets parsed"


def test_a_reading_over_ten_minutes_old_shows_its_age(tmp_path):
    home = Home(tmp_path)
    now = time.time()
    _reading(tmp_path, "codex", {
        "at": now - 660,
        "windows": [{"name": "session", "left_pct": 80}],
    })
    words = usage.shell_fuels(home)["codex"]
    assert words.startswith("session 80% (read ")
    assert words.endswith(" ago)")
    row, = snapshot._fuel(home, {}, 10)
    assert row["state"] == "ok" and row["read_at"] == snapshot._iso(now - 660)


def test_failed_probe_row_shows_stale_with_age_on_the_strip(tmp_path):
    home = Home(tmp_path)
    now = time.time()
    read_at = now - 900
    _reading(tmp_path, "claude", {
        "at": read_at,
        "windows": [{"name": "session", "left_pct": 84}, {"name": "week", "left_pct": 4}],
        "error": "probe timed out after 25s",
    })
    assert usage.shell_fuels(home)["claude"] == "session 84% week 4% (stale, read 15m ago)"
    row, = snapshot._fuel(home, {}, 10)
    assert row["shell"] == "claude" and row["state"] == "stale"
    assert row["error"] == "fails"
    assert row["gauges"][0] == {"window": "session", "left_pct": 84}
    assert row["read_at"] == snapshot._iso(read_at)


def test_lapsing_fuel_marks_a_failed_probes_kept_windows_stale(tmp_path):
    home = Home(tmp_path)
    now = time.time()
    _reading(tmp_path, "claude", {
        "at": now - 900,
        "windows": [{"name": "session", "left_pct": 84,
                     "resets_at": datetime.fromtimestamp(now + 3600, timezone.utc).isoformat()}],
        "error": "probe timed out after 25s",
    })
    line = usage.lapsing_fuel(home)
    assert "claude stale, read 15m ago" in line
    assert "session 84%" not in line


def test_unmetered_reads_no_usage_readout_with_reason_for_hover(tmp_path):
    home = Home(tmp_path)
    reason = "plan key has no quota API; the budget route needs the browser session"
    _reading(tmp_path, "vibe", {
        "at": time.time(), "windows": [], "state": "unmetered", "reason": reason,
    })
    words = usage.shell_fuels(home)
    assert words["vibe"] == "no usage readout"
    assert "free" not in words["vibe"]
    row, = snapshot._fuel(home, {}, 10)
    assert row == {"shell": "vibe", "state": "unmetered", "gauges": [], "reason": reason}
    assert "vibe no usage readout" in usage.lapsing_fuel(home)


def test_grok_expired_key_reads_one_way_on_both_surfaces(tmp_path):
    from brr.grok_usage import LOCAL_KEY_EXPIRED

    home = Home(tmp_path)
    _reading(tmp_path, "grok", {
        "at": time.time(), "windows": [], "error": LOCAL_KEY_EXPIRED,
    })
    assert usage.shell_fuels(home)["grok"] == "key expired, run grok once"
    row, = snapshot._fuel(home, {}, 10)
    assert row["state"] == "error" and row["error"] == "key expired, run grok once"
    assert "key expired, run grok once" in usage.fuels(home, "grok")


def test_opencode_go_is_one_row_when_opencode_reads_through_it(tmp_path):
    home = Home(tmp_path)
    (tmp_path / "loom").mkdir(parents=True)
    (tmp_path / "loom/providers.toml").write_text(
        'opencode-go.key = "file: ~/.config/brnrd/opencode-go-key"\n'
    )
    payload = {"at": time.time(), "windows": [{"name": "session", "left_pct": 99}]}
    _reading(tmp_path, "opencode", payload)
    _reading(tmp_path, "opencode-go", payload)
    words = usage.shell_fuels(home)
    assert "opencode-go" in words and "opencode" not in words
    assert [row["shell"] for row in snapshot._fuel(home, {}, 10)] == ["opencode-go"]
    # Without the key opencode is its own free-model reading, not the Go plan.
    (tmp_path / "loom/providers.toml").unlink()
    assert set(usage.shell_fuels(home)) == {"opencode", "opencode-go"}


def test_claude_usage_passes_the_collector_error_through(monkeypatch, capsys):
    import runpy

    from brr import claude_usage

    monkeypatch.setattr(
        claude_usage,
        "capture_levels",
        lambda **kw: {"error": "no quota buckets parsed from /usage screen"},
    )
    script = Path(usage.__file__).resolve().parent / "bodies/claude/usage"
    runpy.run_path(str(script), run_name="__main__")
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "no quota buckets parsed from /usage screen"
    assert payload["windows"] == []


def test_probe_budgets_are_raised_for_claude_and_codex(monkeypatch):
    import runpy

    from brr import claude_usage, codex_usage

    assert claude_usage.DEFAULT_TIMEOUT_SECONDS >= 15
    assert usage.PROBE_TIMEOUTS["claude"] > claude_usage.DEFAULT_TIMEOUT_SECONDS
    assert usage.PROBE_TIMEOUTS["codex"] > usage.PROBE_TIMEOUT
    calls = []
    monkeypatch.setattr(codex_usage, "probe_rate_limits", lambda **kw: calls.append(kw) or {})
    script = Path(usage.__file__).resolve().parent / "bodies/codex/usage"
    with pytest.raises(SystemExit):
        runpy.run_path(str(script), run_name="__main__")
    assert calls and calls[0]["timeout_seconds"] == 12


def test_copilot_credits_reach_resident_and_board(tmp_path):
    home = Home(tmp_path)
    now = time.time()
    reset = datetime.fromtimestamp(now + 86400, timezone.utc)
    _reading(tmp_path, "copilot", {
        "at": now,
        "windows": [{"name": "month", "left_pct": 99.8, "ai_credit_total": 200,
                     "resets_at": reset.isoformat()}],
    })
    assert usage.shell_fuels(home)["copilot"] == (
        f"≈199.6 / 200 AI credits left · resets {reset:%Y-%m-%d %H:%MZ}"
    )
    row, = snapshot._fuel(home, {}, 10)
    assert row["state"] == "ok" and row["read_at"] == snapshot._iso(now)
    assert row["gauges"] == [{
        "window": "month", "left_pct": 99.8, "ai_credit_total": 200,
        "resets_at": snapshot._iso(reset.isoformat()),
    }]
    assert "pace" not in row
