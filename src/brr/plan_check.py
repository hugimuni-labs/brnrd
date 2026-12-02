"""One-shot quota readings and a local comparison with the previous reading."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import usage_samples
from .runner_auth_health import credential_fingerprint


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _claude_logged_in() -> bool:
    # Even `claude auth status` initializes ~/.claude.json on an empty HOME.
    # Require completed onboarding and a saved account before checking credential
    # metadata. This also keeps an unrelated macOS keychain entry from making an
    # empty profile look signed in.
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    config = Path(override).expanduser() if override else Path.home()
    profile = _read_json(config / ".claude.json")
    if profile.get("hasCompletedOnboarding") is not True or not profile.get("oauthAccount"):
        return False

    credentials = (config if override else config / ".claude") / ".credentials.json"
    oauth = _read_json(credentials).get("claudeAiOauth")
    if isinstance(oauth, dict) and oauth.get("accessToken"):
        return True
    if not override and sys.platform == "darwin":
        stamp = credential_fingerprint("claude")
        return bool(stamp and stamp.startswith("keychain:"))
    return False


def _codex_logged_in() -> bool:
    # Even `codex login status` creates the arg0 shim directory. Check the
    # subscription login file or macOS Keychain metadata without starting Codex.
    config = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()
    auth = _read_json(config / "auth.json")
    tokens = auth.get("tokens")
    if isinstance(tokens, dict) and tokens.get("access_token") and tokens.get("refresh_token"):
        return True
    if sys.platform != "darwin" or not config.is_dir():
        return False

    # Codex's direct keyring backend uses the canonical home to scope the item.
    try:
        digest = hashlib.sha256(os.fsencode(config.resolve())).hexdigest()[:16]
        result = subprocess.run(
            ["security", "find-generic-password", "-s", "Codex Auth", "-a", f"cli|{digest}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _read_quota(shell: str) -> dict | None:
    if shell == "claude":
        try:
            from .claude_usage import capture_levels
        except ImportError:
            return None

        return capture_levels()
    from .codex_usage import probe_rate_limits

    return probe_rate_limits()


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def _windows(shell: str, levels: dict, now: float) -> list[dict]:
    rows = []

    def add(name, used, reset):
        used, reset = _number(used), _number(reset)
        if used is not None:
            rows.append({"name": name, "left": min(100, max(0, 100 - used)),
                         "reset": reset if reset is not None and reset > now else None})

    if shell == "claude":
        for key, name in (("session", "Session"), ("week", "Week")):
            add(name, levels.get(f"{key}_used_percentage"), levels.get(f"{key}_resets_at"))
        for model, bucket in (levels.get("week_models") or {}).items():
            add(f"Week ({model})", bucket.get("used_percentage"), bucket.get("resets_at"))
    else:
        quota = levels.get("quota") or {}
        for slot in ("primary", "secondary"):
            minutes = quota.get(f"{slot}_window_minutes")
            name = {300: "Session", 10080: "Week"}.get(minutes)
            if name is None:
                name = f"{minutes:g} min" if minutes else slot.capitalize()
            add(name, quota.get(f"{slot}_used_percent"), quota.get(f"{slot}_resets_at"))
    return rows


def _duration(seconds: float) -> str:
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h" if days else f"{hours}h {minutes}m"


def _save(path: Path, sample: dict) -> None:
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
        ) as handle:
            tmp = Path(handle.name)
            try:
                json.dump(sample, handle)
                handle.close()
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
    except OSError:
        # Even with an unwritable cache the live reading is useful.
        pass


def _show_windows(cache: Path, shell: str, label: str, levels: dict) -> None:
    now = time.time()
    windows = _windows(shell, levels, now)
    if not windows:
        print(f"{label}: quota unavailable. Check your CLI sign-in and try again.")
        return

    at = usage_samples.observed_at(levels, now)
    path = cache / f"{shell}.json"
    previous = _read_json(path)
    old_at = _number(previous.get("at"))
    historical = previous.get("windows")
    if not isinstance(historical, list):
        historical = []
    carry = []
    print(f"{label}:")
    for row in windows:
        name, left, reset = row["name"], row["left"], row["reset"]
        old = next((item for item in historical
                    if isinstance(item, dict) and item.get("name") == name
                    and item.get("reset") == reset), {})
        old_left = _number(old.get("left"))
        # Keep the older point during quick rechecks so they don't postpone the
        # first estimate. Each window can reset independently.
        baseline_at = _number(old.get("at"))
        span = at - baseline_at if baseline_at is not None else -1
        can_compare = (
            reset is not None and old_left is not None
            and 0 <= span and 0 <= old_left <= 100
        )
        min_span = usage_samples.BURN_MIN_SPAN_MINUTES * 60
        carry.append(old if can_compare and span < min_span else {**row, "at": at})
        reset_text = "reset time unavailable" if reset is None else f"resets in {_duration(reset - now)}"
        if can_compare and span >= min_span:
            burn_per_second = max(0, old_left - left) / span
            unused = max(0, left - burn_per_second * (reset - at))
            lapse = f"about {unused:.0f}% could lapse at the measured pace"
        else:
            lapse = f"{left:g}% could lapse if usage stops"
        print(f"  {name}: {left:g}% left, {reset_text}. {lapse}.")
    if old_at is None or at >= old_at:
        _save(path, {"at": at, "windows": carry})


def run() -> None:
    cache_root = os.environ.get("XDG_CACHE_HOME")
    cache = (Path(cache_root) if cache_root and Path(cache_root).is_absolute()
             else Path.home() / ".cache") / "brnrd" / "plan-check"
    for shell, label in (("claude", "Claude Code"), ("codex", "Codex")):
        if shutil.which(shell) is None:
            print(f"{label}: not installed.")
            continue
        signed_in = _claude_logged_in() if shell == "claude" else _codex_logged_in()
        if not signed_in:
            print(f"{label}: not signed in.")
            continue
        _show_windows(cache, shell, label, _read_quota(shell) or {})
