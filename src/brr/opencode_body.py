"""OpenCode as a brnrd body: its room XDG tree, config, bridge and token totals.

Pinned to OpenCode v2.5.1 (anomalyco/opencode commit d98c6c183c72d0f9aa66108721b2a27c04936df2).
The bridge plugin runs inside the OpenCode server and translates its v2 plugin hooks
into the loom jack's Claude-shaped hook protocol. Everything the body keeps lives
under ``<room>/port/opencode``: data (opencode.db), config (opencode.json + the
installed plugin), cache and state. It persists for the room's life, never tmp/.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from .loom.runtime.home import atomic_write

DEFAULT_MODEL = "opencode-go/deepseek-v4.1-flash"
#: The free models OpenCode answers on with no account and no card (probed 2026-12-16).
FREE_MODEL = "opencode/deepseek-v4.1-flash-free"
FREE_ALT_MODEL = "opencode/big-pickle"
DEFAULT_KEY = "file: ~/.config/brnrd/opencode-go-key"
BRIDGE_NAME = "brnrd.js"
PINNED = "2.5.1"
PINNED_SERIES = ("2", "5")


def find_binary() -> str | None:
    """The OpenCode CLI: ``BRNRD_OPENCODE_BIN``, then ``~/.opencode/bin/opencode``, then PATH."""
    chosen = os.environ.get("BRNRD_OPENCODE_BIN")
    if chosen:
        return chosen
    installed = Path.home() / ".opencode" / "bin" / "opencode"
    if installed.is_file():
        return str(installed)
    return shutil.which("opencode")


def binary() -> str:
    """The OpenCode CLI, or SystemExit when it is not installed."""
    found = find_binary()
    if not found:
        raise SystemExit("opencode binary not found (~/.opencode/bin/opencode)")
    return found


def probe_version(exe: str, env: dict | None = None) -> str:
    """What ``<exe> --version`` says, or the reason it could not be read."""
    try:
        probe = subprocess.run([exe, "--version"], capture_output=True, text=True, env=env, timeout=15)
        return (probe.stdout or probe.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc) or "unreadable version"


def check_version(exe: str, env: dict | None = None) -> str:
    """The guards rely on hook semantics verified on v2.5.1; refuse any other series."""
    reported = probe_version(exe, env)
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", reported)
    if not match or (match.group(1), match.group(2)) != PINNED_SERIES:
        raise SystemExit(
            f"bodies/opencode requires OpenCode 2.5.x (verified on {PINNED}); found {reported or 'no version'}"
        )
    return reported


def xdg_root(room: Path | str) -> Path:
    """The room's private OpenCode tree (persistent, outside tmp/)."""
    return Path(room) / "port" / "opencode"


def model_ref(core: str) -> str | None:
    """``provider/model`` for ``opencode run --model``; a bare core is on opencode-go."""
    core = (core or "").strip()
    if not core:
        return None
    return core if "/" in core else f"opencode-go/{core}"


def go_key(home) -> str:
    """The OpenCode Go key source named in ``loom/providers.toml``, or ``""`` when none is configured."""
    from .loom.runtime import providers
    try:
        return str(providers.settings(home, "opencode-go").get("key") or "").strip()
    except Exception:  # noqa: BLE001 - a broken providers.toml is read as no key named
        return ""


def default_model(home) -> str:
    """The free model on a home with no OpenCode Go key; the Go default when one is named."""
    return DEFAULT_MODEL if go_key(home) else FREE_MODEL


def key_expression(home) -> str:
    """The provider key as an opencode.json substitution (``{file:...}`` or ``{env:...}``).

    Read from ``loom/providers.toml`` (the same key opencode-go uses today), never
    printing or copying the secret: OpenCode reads the file itself at request time.
    """
    from .loom.runtime import providers
    try:
        source = (providers.settings(home, "opencode-go").get("key") or DEFAULT_KEY).strip()
    except Exception:  # noqa: BLE001 - a broken providers.toml falls back to the documented path
        source = DEFAULT_KEY
    kind, _, value = source.partition(":")
    value = value.strip()
    if kind == "file" and value:
        return "{file:" + value + "}"
    if kind == "env" and value:
        return "{env:" + value + "}"
    return "{file:" + DEFAULT_KEY.split(":", 1)[1].strip() + "}"


def bridge_source() -> Path:
    return Path(__file__).parent / "loom" / "runtime" / "bodies" / "opencode" / "bridge.js"


def write_config(room: Path | str, home, core: str = "") -> Path:
    """Write the room's opencode.json and install the bridge plugin; return the XDG root.

    The ``providers`` block is written only when ``loom/providers.toml`` names an
    OpenCode Go key: on a free-only home there is no key file to point at, and
    OpenCode runs its free models with no account and no card.
    """
    root = xdg_root(room)
    for sub in ("data", "config/opencode/plugins", "cache", "state"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    config = {
        "$schema": "https://opencode.ai/config.json",
        "model": model_ref(core) or default_model(home),
        # Deny Code Mode's `execute` action: v2.5.1 then drops the Code Mode
        # instructions and offers its tools directly (docs/permissions: a deny
        # on execute removes Code Mode and lists its tools directly). The bridge
        # refuses every tool outside TOOL_MAP, so only the mapped ones can run.
        "permissions": [{"action": "execute", "resource": "*", "effect": "deny"}],
    }
    if go_key(home):
        config["providers"] = {
            "opencode-go": {"settings": {"apiKey": key_expression(home)}},
        }
    atomic_write(root / "config/opencode/opencode.json", json.dumps(config, indent=2) + "\n")
    text = bridge_source().read_text(encoding="utf-8")
    target = root / "config/opencode/plugins" / BRIDGE_NAME
    if not target.is_file() or target.read_text(encoding="utf-8") != text:
        atomic_write(target, text)
    return root


def xdg_env(room: Path | str) -> dict[str, str]:
    """Environment that keeps OpenCode's data, config, cache and state inside the room."""
    root = xdg_root(room)
    return {
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
    }


def database(room: Path | str) -> Path:
    return xdg_root(room) / "data" / "opencode" / "opencode.db"


def read_tokens(db: Path | str) -> dict:
    """Token and cost totals summed from ``session_v2`` (includes the title request).

    OpenCode stores per-session totals in ``session_v2``: input excludes cached
    input, output is visible output, cache_read/cache_write are separate. Cost is
    whatever the provider reported: 0 on the Go subscription. Reads read-only.
    """
    db = Path(db)
    empty = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
    if not db.is_file():
        return empty
    uri = "file:" + quote(str(db.resolve())) + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            row = conn.execute(
                "select coalesce(sum(tokens_input),0), coalesce(sum(tokens_output),0), "
                "coalesce(sum(tokens_reasoning),0), coalesce(sum(tokens_cache_read),0), "
                "coalesce(sum(tokens_cache_write),0), coalesce(sum(cost),0) from session_v2"
            ).fetchone()
    except sqlite3.Error:
        return empty
    return {"input": row[0], "output": row[1], "reasoning": row[2],
            "cache_read": row[3], "cache_write": row[4], "cost": float(row[5])}


def room_tokens(room: Path | str) -> dict:
    """Tokens spent in a room's OpenCode sessions, from its ``session_v2`` totals."""
    return read_tokens(database(room))


def context_tokens(room: Path | str) -> int:
    """Context size at the last assistant message: its input plus cache-read tokens.

    The jack's ``contexts`` reads Claude's JSONL transcript; OpenCode keeps its
    messages in ``session_message`` (JSON ``data.tokens``). The latest assistant
    message across the room's sessions is what the molt mark measures.
    """
    db = database(room)
    if not db.is_file():
        return 0
    uri = "file:" + quote(str(db.resolve())) + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            rows = conn.execute(
                "select data from session_message where type = 'assistant' "
                "order by time_created desc, seq desc"
            ).fetchall()
    except sqlite3.Error:
        return 0
    for (raw,) in rows:
        try:
            tokens = (json.loads(raw) or {}).get("tokens") or {}
            cache = tokens.get("cache") or {}
            total = int(tokens.get("input") or 0) + int(cache.get("read") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
        if total > 0:
            return total
    return 0
