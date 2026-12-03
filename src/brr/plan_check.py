"""Read quota and project unused capacity from the current window."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

from .runner_auth_health import credential_fingerprint

_SESSION_MINUTES = 300
_WEEK_MINUTES = 7 * 24 * 60


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _claude_logged_in(config: Path, *, custom: bool) -> bool:
    # Even `claude auth status` initializes ~/.claude.json on an empty HOME.
    # Require completed onboarding and a saved account before checking credential
    # metadata. This also keeps an unrelated macOS keychain entry from making an
    # empty profile look signed in.
    profile = _read_json((config if custom else Path.home()) / ".claude.json")
    if profile.get("hasCompletedOnboarding") is not True or not profile.get("oauthAccount"):
        return False

    credentials = config / ".credentials.json"
    oauth = _read_json(credentials).get("claudeAiOauth")
    if isinstance(oauth, dict) and oauth.get("accessToken"):
        return True
    if not custom and sys.platform == "darwin":
        stamp = credential_fingerprint("claude")
        return bool(stamp and stamp.startswith("keychain:"))
    return False


def _codex_sign_in(config: Path) -> Literal["plan", "api-key"] | None:
    # Even `codex login status` creates the arg0 shim directory. Check the
    # subscription login file or macOS Keychain metadata without starting Codex.
    auth = _read_json(config / "auth.json")
    tokens = auth.get("tokens")
    if isinstance(tokens, dict) and tokens.get("access_token") and tokens.get("refresh_token"):
        return "plan"
    if auth.get("OPENAI_API_KEY") and not tokens:
        return "api-key"
    if sys.platform != "darwin" or not config.is_dir():
        return None

    # Codex's direct keyring backend uses the canonical home to scope the item.
    try:
        digest = hashlib.sha256(os.fsencode(config.resolve())).hexdigest()[:16]
        result = subprocess.run(
            ["security", "find-generic-password", "-s", "Codex Auth", "-a", f"cli|{digest}"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=5, check=False,
        )
        return "plan" if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _read_quota(shell: str) -> dict | None:
    if shell == "claude":
        try:
            from .claude_usage import capture_levels
        except ImportError:
            return None

        return capture_levels(packaged_workspace=True)
    from .codex_usage import probe_rate_limits

    return probe_rate_limits()


def _number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def _windows(shell: str, levels: dict) -> list[tuple]:
    rows = []

    def add(name, used, reset, minutes):
        used, reset = _number(used), _number(reset)
        if used is not None:
            rows.append((name, min(100, max(0, used)), reset, minutes))

    if shell == "claude":
        for key, name, minutes in (
            ("session", "Session", _SESSION_MINUTES),
            ("week", "Week", _WEEK_MINUTES),
        ):
            add(name, levels.get(f"{key}_used_percentage"),
                levels.get(f"{key}_resets_at"), minutes)
        for model, bucket in (levels.get("week_models") or {}).items():
            add(f"Week ({model})", bucket.get("used_percentage"),
                bucket.get("resets_at"), _WEEK_MINUTES)
    else:
        quota = levels.get("quota") or {}
        for slot in ("primary", "secondary"):
            minutes = _number(quota.get(f"{slot}_window_minutes"))
            name = {_SESSION_MINUTES: "Session", _WEEK_MINUTES: "Week"}.get(minutes)
            if name is None:
                name = f"{minutes:g} min" if minutes and minutes > 0 else slot.capitalize()
            add(name, quota.get(f"{slot}_used_percent"), quota.get(f"{slot}_resets_at"), minutes)
    return rows


def _duration(seconds: float) -> str:
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h" if days else f"{hours}h {minutes}m"


def _show_windows(shell: str, label: str, levels: dict) -> bool:
    windows = _windows(shell, levels)
    if not windows:
        print(f"{label}: quota unavailable. Check your CLI sign-in and try again.")
        return False

    now = time.time()
    weekly_lapse = False
    print(f"{label}:")
    for name, used, reset, minutes in windows:
        left = 100 - used
        remaining = max(0, reset - now) if reset and reset > 0 else None
        reset_text = "reset time unavailable" if remaining is None else f"resets in {_duration(remaining)}"
        lapse = f"{left:g}% could lapse if usage stops"
        if remaining is not None and minutes and minutes > 0:
            length = minutes * 60
            elapsed = max(0, min(length, length - remaining))
            if elapsed >= length * 0.1:
                unused = max(0, 100 - used / (elapsed / length))
                period = {_SESSION_MINUTES: "session", _WEEK_MINUTES: "week"}.get(minutes, "window")
                lapse = f"At this {period}'s pace about {unused:.0f}% lapses unused"
                if minutes == _WEEK_MINUTES and unused >= 10:
                    weekly_lapse = True
        print(f"  {name}: {left:g}% left, {reset_text}. {lapse}.")
    return weekly_lapse


def run() -> None:
    weekly_lapse = False
    for shell, label in (("claude", "Claude Code"), ("codex", "Codex")):
        if shutil.which(shell) is None:
            print(f"{label}: not installed.")
            continue
        if shell == "claude":
            override = os.environ.get("CLAUDE_CONFIG_DIR")
            config = Path(override or "~/.claude").expanduser().resolve()
            signed_in = _claude_logged_in(config, custom=bool(override))
        else:
            config = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser().resolve()
            sign_in = _codex_sign_in(config)
            if sign_in == "api-key":
                print("Codex: API key sign-in has no plan quota to read.")
                continue
            signed_in = sign_in == "plan"
        if not signed_in:
            print(f"{label}: no saved sign-in found in {config}. "
                  f"Run {shell} once and sign in, then try again.")
            continue
        if _show_windows(shell, label, _read_quota(shell) or {}):
            weekly_lapse = True
    if weekly_lapse:
        print("\nA brnrd resident spends quota that would lapse on work you have queued: https://brnrd.dev")
