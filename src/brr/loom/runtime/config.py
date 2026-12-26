"""``loom/config.toml``: the knobs one home's looms share.

Flat ``key = value`` lines only: ``[sections]`` are ignored. Enable folders
with ``connectors = ["inbox=addon"]`` (name=folder; a bare folder uses its own name). A few-line
file, parsed here, so the loom takes no TOML dependency on Python 3.10.

``KEYS`` is the one declaration: name, kind, default, help. The dataclass,
the parser, the file ``init`` seeds and ``brnrd loom config`` all derive from
it. An unknown key or a value of the wrong kind is refused at load with the
file, the key and the nearest known key; a typo never silently becomes a
default. ``BRNRD_LOOM_CLOCK_SKEW_S`` is test-only: production leaves it unset
and ``loom_clock`` is ``time.time``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

import ast
import difflib
import os
import re
import subprocess
import time
from dataclasses import dataclass, make_dataclass
from pathlib import Path


DEFAULT_TTL = 30.0
DEFAULT_SKEW = 5.0
DEFAULT_MARGIN = 1.0
#: After ``settled:`` is on the boundary, a body may still land what it
#: was holding and exit, and for a model that is one more turn. A body
#: that never comes back is signalled at this deadline. 3s killed the
#: settle test's ``send-self`` mid-land.
DEFAULT_STOP_GRACE = 60.0
#: Seen on one host going over the CPU bar together (gate.py).
DEFAULT_HEAVY = ("pytest", "npm test", "npm run build", "npm run check", "vite", "playwright",
                 "chromium", "cargo build")


class ConfigError(ValueError):
    """``loom/config.toml`` names a key the loom does not know, or misuses one."""


@dataclass(frozen=True)
class Key:
    """One knob. ``kind`` is ``text``, ``path`` (``~`` expanded), ``secret``
    (how to get a value: ``command:``, ``file:`` or ``env:``), ``seconds``
    (a number >= 0), ``dollars`` (a number >= 0; unset and ``off`` when the default is None),
    ``positive`` (a number > 0), ``percent`` (0 or more, and
    at most ``ceiling`` when the key sets one), ``hour`` (an integer 0 to 23,
    or ``off``), ``quiet_hours`` (positive hours or ``off``), ``count`` (a whole number >= 0), ``words`` (an array of
    commands) or ``choice``."""

    name: str
    kind: str
    default: object
    help: str
    choices: tuple[str, ...] = ()
    ceiling: float | None = None


KEYS: tuple[Key, ...] = (
    Key("cost_on_pr", "choice", "off",
        "Write what the pull request's wish has cost so far (tokens, time, bodies) above its footer at "
        "publish --pr. Off by default: a public pull request shows it to everyone.",
        choices=("off", "on")),
    Key("ledger_spool", "choice", "all",
        "Durable ledger writer: all routes every append through the loom's writer; senses stages "
        "only sense registration and runner output; off keeps direct writes. Read at each write; "
        "restart the loom after changing it. Offline writes retain their committed return.",
        choices=("off", "senses", "all")),
    Key("audit", "choice", "off",
        "Record tool-hook digests in the local durable journal. Record-only, fail-open; read at loom start.",
        choices=("off", "on")),
    Key("doors", "choice", "off",
        "Sensors at send (to a person), publish and the gh shim's merge/release/close/comment: each passage "
        "and its BRNRD_SAY sentence go into the audit journal, and a passage without one tells the person, "
        "once per 15 min. Nothing is refused. Needs audit = on; read at loom start.",
        choices=("off", "on")),
    Key("name", "text", None,
        "This loom's name. A thread whose README says `for: <name>` runs only on the loom of that name; unset matches none."),
    Key("body", "text", None,
        "The body a login service runs: a shell (e.g. claude), which uses the harness's own "
        "model choice, or shell/core to pin a model (e.g. claude/sonnet). "
        "`brnrd loom install` writes one when unset."),
    Key("author", "text", None,
        "`Name <email>` for every commit a body makes. Unset: the loom's own."),
    Key("forge_token", "secret", None,
        "How to get the forge token `publish` pushes with and a body's gh uses: "
        "\"command: gh auth token\", \"file: ~/path\" or \"env: NAME\". Read at each "
        "use and at body start, never stored. Install and loom start set it: \"command: gh auth "
        "token\" when gh is signed in, the App's `forge-token` verb once the home holds a "
        "cloud gate; any other value is left alone. Unset: the machine's own git setup."),
    Key("gh", "choice", "auto",
        "A body's `gh`: auto uses the forge token above when the home has one, "
        "else the machine's gh login; off signs it out.",
        choices=("auto", "off")),
    Key("update", "choice", "auto",
        "How the loom follows new code: dev offers origin's main to merge into its checkout "
        "once its CI is green; take checks the merged tree, then re-execs at an idle tick. stable does the same with "
        "origin's newest release tag (vX.Y.Z) instead of main, so the same checkout follows releases; off stays put. "
        "auto: the checkout's own `git config brnrd.update` (stable or dev; the npm launcher sets stable), else dev for a git checkout, else off.",
        choices=("auto", "dev", "stable", "off")),
    Key("update_take", "choice", "on",
        "on: automatically take a clean update with no own commits at idle, once every check on its SHA "
        "passes. off: keep every update as an offer for the resident. Applies to this installation.",
        choices=("on", "off")),
    Key("connectors", "names", (),
        "Enabled folders or named channels, e.g. [\"inbox=addon\"]. Home folders override bundled folders; default: none."),
    Key("relay_state", "path", None,
        "The account's cloud gate state directory (holds gates/cloud.json). "
        'Read by the account-backed connector folder.'),
    Key("guard", "choice", "on",
        "on: letters from strangers, web reads and tainted strands taint what they touch, "
        "and a tainted strand cannot publish, push to self or open threads. off: every "
        "strand is clean and nothing is shielded.",
        choices=("on", "off")),
    Key("hold_floor_pct", "percent", 3.0,
        "A quota window with this percent or less left counts as exhausted: a held body stays held."),
    Key("allow_credits", "choice", "on",
        "on: let a body continue past a dry plan on its credits tanks (native credits, then a key). "
        "off: keep the plan quota gate.",
        choices=("on", "off")),
    Key("credit_floor_usd", "dollars", 5.0,
        "A paid tank stops when its remaining balance is at or below this many dollars "
        "(where the provider reports a balance)."),
    Key("credit_daily_cap_usd", "dollars", None,
        "A paid tank stops for the rest of the UTC day when its spend today reaches this many dollars. "
        "Unset: no daily cap (a key with a limit is bounded at its provider). Set one with "
        "`brnrd runtime config set credit_daily_cap_usd 30`, or clear it with `off`."),
    Key("credit_key", "secret", None,
        "How to get the API key a body's key tank boots with (never printed or recorded): "
        "\"file: ~/.config/brnrd/anthropic-api-key-default\", \"env: NAME\" or \"command: ...\". "
        "Unset: the file $XDG_CONFIG_HOME/brnrd/anthropic-api-key-default (~/.config/brnrd/...)."),
    Key("disk_floor_pct", "percent", 5.0,
        "The disk floor, as a percent of the home's volume (never under 5 GiB): below it the loom "
        "is degraded, reaps rooms at once and prunes package caches."),
    Key("memory_floor", "choice", "on",
        "on: while macOS reports memory pressure critical, or warn with more than memory_swap_gb "
        "of swap used, the loom is degraded and worker threads take turns: a wanted one starts "
        "when no other worker is live, and a live one at rest leaves for it. The inbox always starts. "
        "off: bodies start whatever the pressure. Elsewhere it reads nothing.",
        choices=("on", "off")),
    Key("memory_swap_gb", "positive", 6.0,
        "GB of swap used past which a warn pressure makes workers take turns (memory_floor). An absolute "
        "amount: macOS grows its swap total on demand, so a share of it is nearly always high."),
    Key("max_held", "positive", None,
        "Most live bodies this install keeps warm, the home thread's not counted. Past it, the "
        "body held longest with nothing to do leaves at its stop hook, once it has held a minute; one "
        "holding on its own run goes last, and not in its first 20 minutes. A working body is never "
        "cut, and the next letter to its thread starts a fresh one. Unset: every body holds."),
    Key("warm_body_seconds", "seconds", 1800.0,
        "Seconds a parked body may stay warm with nothing to do. Past it the loom asks it to leave "
        "at its stop hook: its wait stays in the ledger and the next letter starts a fresh body. "
        "A body in a live chat turn or still working is never cut, nor the home thread's. "
        "0: a parked body stays warm until it exits on its own."),
    Key("thread_budget", "positive", 2_000_000,
        "Weighted tokens a thread opened by another thread may spend before its strand is told, at "
        "every boundary, to write to its parent for more. `send --budget` overrides it."),
    Key("turn", "seconds", 7200.0,
        "Seconds between a park's turns. A park that needs someone’s word (letter:, wish:, pr:, prose) "
        "wakes its thread once a turn while the week's fuel is ahead of pace and the thread has acts "
        "it could move; the park stays. 0: parks carry no turn."),
    Key("pass_hour", "hour", "off",
        "Fixed local pass hour, 0 to 23. A missed hour fires later that day. "
        "Off learns the daily hour and uses pass_quiet_hours."),
    Key("pass_quiet_hours", "quiet_hours", 4,
        "Hours after the home thread's last body rests for a pass when fuel is ahead of pace. "
        "Whatever the pace, one daily pass comes about an hour before you usually start writing, "
        "learned from your letters of the last 14 days, or 24 hours after the last pass until then. "
        "Off disables both. An explicit pass_hour takes precedence."),
    Key("initiative_share", "percent", 100.0,
        "Percent of each engine's week the resident may spend on its own initiative. "
        "Default 100. initiative_share_<shell> (for example initiative_share_codex) overrides one engine. "
        "Answering a letter is never capped. From 0 to 100.",
        ceiling=100.0),
    Key("stop_grace", "seconds", DEFAULT_STOP_GRACE,
        "Seconds a settled thread's body may take to land and exit before it is signalled."),
    Key("router_ttl", "positive", DEFAULT_TTL,
        "Seconds a router lease lasts; a silent router is replaced after this."),
    Key("max_skew", "seconds", DEFAULT_SKEW,
        "Clock skew, in seconds, a router lease must tolerate; grants stop at until - max_skew - margin."),
    Key("margin", "seconds", DEFAULT_MARGIN,
        "Extra seconds, beyond max_skew, a router stops granting before its lease ends."),
    Key("lease_remote", "text", None,
        "The self's https URL whose refs/leases/inbox decides which install routes and runs "
        "connectors, so two machines can share one resident; that lease lasts router_ttl but at "
        "least 180 s. Unset, the router lease is this machine's alone."),
    Key("lease_token", "secret", None,
        "An HTTPS token source for the shared inbox lease and ledger shuttle. Use a "
        "dedicated GitHub bot credential with write access to the self, independent of "
        "brnrd.dev (for example \"file: ~/.config/brnrd/lease-token\"). "
        "Unset: use forge_token. A configured source that fails does not fall back."),
    Key("lease_mode", "choice", "contested",
        "contested: a holder that cannot reach lease_remote keeps routing unless a peer's "
        "ledger moved there in the last 10 minutes; strict: it stops at the end of its ttl.",
        choices=("contested", "strict")),
    Key("run_limit", "count", 4,
        "How many brnrd runtime run commands one thread may have in flight before another is "
        "refused; 0: no limit."),
    Key("heavy_limit", "count", 1,
        "How many heavy local commands (see heavy) may run at once on this machine, across "
        "every room, home and engine of this OS user; the rest wait in line and say what they wait "
        "behind. 0: off, every command runs as it did. Read at each heavy command, so a change "
        "applies to the next one in line."),
    Key("heavy_wait", "positive", 1200.0,
        "Seconds a heavy command waits for its turn at most; past it, it runs ungated and says so, "
        "so one hung holder cannot stall every heavy command on the machine."),
    Key("heavy", "words", DEFAULT_HEAVY,
        "Commands that count as heavy, each the words it starts with after any env, npx, uv run, "
        "python -m or perl -e launcher (options may sit between: npm --prefix web run build). "
        "A body's shell call and brnrd runtime run running one of them wait for heavy_limit."),
    Key("board_port", "text", None,
        "Loopback port the board's parts are served on (127.0.0.1); unset, the board is off. Read at start."),
    Key("reach_port", "text", None,
        "Loopback port of the guarded board a tunnel you run forwards to (127.0.0.1; `brnrd reach on` sets it); "
        "every request needs a sign-in from `brnrd reach link`. Unset, it is off. Read at start."),
    Key("reach_hosts", "text", None,
        "The HTTPS names the guarded board answers on, comma separated (your tunnel's address, e.g. "
        "mac.tail1234.ts.net); a leading dot matches any name under it. Read at start."),
)
BY_NAME = {k.name: k for k in KEYS}

# No table of per-shell values exists (``connectors`` is name=folder). A flat
# default plus one key per engine is the form: ``initiative_share_codex = 50``.
_SHARE_SHELL = re.compile(r"initiative_share_([A-Za-z0-9][A-Za-z0-9._-]*)\Z")


def share_shell(name: str) -> str | None:
    """The engine ``initiative_share_<shell>`` names, else None."""
    found = _SHARE_SHELL.fullmatch(name)
    return found.group(1) if found else None


def _share_key(name: str) -> Key | None:
    shell = share_shell(name)
    if shell is None:
        return None
    return Key(name, "percent", 100.0,
               "Percent of this engine's week initiative may spend. Overrides initiative_share.",
               ceiling=100.0)

#: Derived, not written out a second time: one field per ``KEYS`` row.
LoomConfig = make_dataclass(
    "LoomConfig",
    [(k.name, object, k.default) for k in KEYS],
    frozen=True,
    namespace={"__module__": __name__, "__doc__": "The effective config; fields mirror ``KEYS``."},
)


def loom_clock() -> float:
    """Wall clock plus ``BRNRD_LOOM_CLOCK_SKEW_S``.

    Test-only. Two loom processes on one home export different values so a
    test can skew their lease clocks. The variable is read here and nowhere
    else; fact timestamps stay on the wall clock.
    """
    raw = os.environ.get("BRNRD_LOOM_CLOCK_SKEW_S", "")
    if not raw:
        return time.time()
    try:
        skew = float(raw)
    except ValueError:
        return time.time()
    return time.time() + skew


def _literal(raw: str) -> object:
    if raw.startswith("["):
        try:
            return ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return raw
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {'"', "'"}:
        return raw[1:-1]
    try:
        return float(raw) if "." in raw else int(raw)
    except ValueError:
        return raw


def config_path(root: Path | str) -> Path:
    return Path(root) / "loom" / "config.toml"


def _coerce(key: Key, value: object, path: Path) -> object:
    def refuse(want: str) -> ConfigError:
        return ConfigError(f"{path}: {key.name} must be {want}, not {value!r}")

    if key.kind == "names":
        if not isinstance(value, (list, tuple)) or any(
                not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:=[A-Za-z0-9][A-Za-z0-9._-]*)?", v) for v in value):
            raise refuse('an array of "folder" or "name=folder" strings')
        names = [v.split("=", 1)[0] for v in value]
        if len(set(names)) != len(names):
            raise refuse("unique connector names")
        return tuple(value)
    if key.kind == "words":
        if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) or not v.split() for v in value):
            raise refuse('an array of commands, e.g. ["pytest", "npm run build"]')
        return tuple(" ".join(v.split()) for v in value)
    if key.kind == "count":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (
                isinstance(value, float) and not value.is_integer()):
            raise refuse("a whole number, 0 or more")
        return int(value)
    if key.kind in {"text", "path"}:
        if not isinstance(value, str):
            raise refuse("a quoted string")
        value = value.strip()
        if not value:
            return None
        return os.path.expanduser(value) if key.kind == "path" else value
    if key.kind == "secret":
        if not isinstance(value, str):
            raise refuse("a quoted string")
        value = value.strip()
        if not value:
            return None
        try:
            return _secret_source(value)
        except ConfigError:
            raise refuse('"command: <shell>", "file: <path>" or "env: <NAME>"') from None
    if key.kind == "choice":
        if value not in key.choices:
            raise refuse(" or ".join(f'"{c}"' for c in key.choices))
        return value
    if key.kind == "quiet_hours":
        from math import isfinite

        if value == "off":
            return "off"
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value or not isfinite(value):
            raise refuse('a positive number of hours, or "off"')
        return value
    if key.kind == "hour":
        if value == "off":
            return "off"
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (
                isinstance(value, float) and not value.is_integer()):
            raise refuse('an hour from 0 to 23, or "off"')
        number = int(value)
        if number not in range(24):
            raise refuse('an hour from 0 to 23, or "off"')
        return number
    if value == "" and key.default is None:
        # A number with no default renders as "" in the seeded file: unset.
        return None
    if key.kind == "dollars":
        if isinstance(value, str) and value.strip().lower() == "off" and key.default is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise refuse('a number of dollars' + (', or "off"' if key.default is None else ""))
        number = float(value)
        if number < 0:
            raise refuse("0 or more")
        return number
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise refuse("a number")
    number = float(value)
    if key.kind == "positive" and number <= 0:
        raise refuse("greater than 0")
    if number < 0 or (key.ceiling is not None and number > key.ceiling):
        if key.ceiling is not None:
            raise refuse(f"from 0 to {key.ceiling:g}")
        raise refuse("0 or more")
    return number


def _without_comment(line: str) -> str:
    """Keep hashes inside a quoted source (shell commands often need them)."""
    quote = ""
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == "\\" and quote == '"':
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == "#":
            return line[:index]
    return line


def read_values(path: Path | str) -> dict[str, object]:
    """Read the shared flat TOML grammar, without applying a key registry."""
    path = Path(path)
    found: dict[str, object] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = _without_comment(line).strip()
            if not line or "=" not in line:
                continue
            key, _, raw = line.partition("=")
            key = key.strip()
            if key in found:
                # The last line used to win, so a hand edit above an appended
                # line was silently ignored. Writers fold; a reader refuses.
                raise ConfigError(f"{path}: {key} is set twice; keep one line")
            found[key] = _literal(raw.strip())
    return found


def _set_key(line: str) -> str | None:
    """The key an uncommented ``key = value`` line sets, else None."""
    line = _without_comment(line).strip()
    if not line or "=" not in line:
        return None
    return line.partition("=")[0].strip()


_FOLDED = "# folded, an earlier duplicate the last line overrode: "


def fold_config(root: Path | str) -> list[str]:
    """Comment out every line a later line of the same key overrode.

    The value in effect does not change: the reader used to keep the last
    line. Returns the keys folded, so a caller can say so.
    """
    path = config_path(root)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    last: dict[str, int] = {}
    for index, line in enumerate(lines):
        key = _set_key(line)
        if key is not None:
            last[key] = index
    folded = []
    for index, line in enumerate(lines):
        key = _set_key(line)
        if key is not None and last[key] != index:
            lines[index] = _FOLDED + line
            folded.append(key)
    if folded:
        from .home import atomic_write
        atomic_write(path, "\n".join(lines) + "\n")
    return sorted(set(folded))


def set_value(root: Path | str, name: str, value: object) -> None:
    """Set one key in place, keeping every other line as written.

    The line that sets ``name`` is replaced; with none, the seeded template's
    commented ``# name = ...`` line is; with neither, the line is appended.
    Any other line setting ``name`` is folded, so the file says it once.
    A value of the wrong kind, or an initiative share outside 0 to 100, is
    refused before the file changes.
    """
    path = config_path(root)
    key = BY_NAME.get(name) or _share_key(name)
    if key is None:
        raise ConfigError(f"{path}: unknown key {name!r}")
    _coerce(key, value, path)
    seed_config(root)
    path = config_path(root)
    lines = path.read_text(encoding="utf-8").splitlines()
    setting = f"{name} = {_render_value(value)}"
    live = [i for i, line in enumerate(lines) if _set_key(line) == name]
    template = [i for i, line in enumerate(lines)
                if re.match(rf"#\s*{re.escape(name)}\s*=", line.strip())]
    if live:
        lines[live[-1]] = setting
        for index in live[:-1]:
            lines[index] = _FOLDED + lines[index]
    elif template:
        lines[template[-1]] = setting
    else:
        lines.append(setting)
    from .home import atomic_write
    atomic_write(path, "\n".join(lines) + "\n")


def read_array(path: Path, key: str) -> list[str]:
    values = read_values(path).get(key, [])
    if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
        raise ConfigError(f"{path}: {key} must be an array of strings")
    return values


#: Keys a release removed: still accepted in a file, and ignored. The reincarnation
#: trigger they tuned is gone (boot-review design v2): a body reincarnates by choice.
RETIRED = frozenset({"shed_excess", "shed_hold"})


def load_config_report(root: Path | str, *, unknown=None) -> tuple[LoomConfig, frozenset[str]]:
    """Effective config and explicit keys. ``unknown`` warns and skips unknown keys.

    Only diagnostic readers should opt in; runtime and editing remain strict.
    """
    path = config_path(root)
    found = read_values(path)
    values: dict[str, object] = {}
    shares: dict[str, float] = {}
    for name, value in found.items():
        shell = share_shell(name)
        if shell is not None:
            shares[shell] = float(_coerce(_share_key(name), value, path))
            continue
        key = BY_NAME.get(name)
        if key is None and name in RETIRED:
            continue  # read and ignored for a release, so a file that names it still loads
        if key is None:
            near = difflib.get_close_matches(name, list(BY_NAME), n=1)
            hint = f" (did you mean {near[0]}?)" if near else f" (known: {', '.join(BY_NAME)})"
            message = f"{path}: unknown key {name!r}{hint}"
            if unknown is not None:
                unknown(message)
                continue
            raise ConfigError(message)
        values[name] = _coerce(key, value, path)
    # Not a field: the dataclass stays one field per KEYS row. The tick caches
    # this object, so the overrides ride with it.
    cfg = LoomConfig(**values)
    object.__setattr__(cfg, "_initiative_shares", shares)
    return cfg, frozenset(found)


def initiative_share(root: Path | str, shell: str | None = None) -> float:
    """Percent of ``shell``'s week initiative may spend. Default 100; a per-shell key wins."""
    cfg = load_config(root)
    overrides = getattr(cfg, "_initiative_shares", {})
    if shell and shell in overrides:
        return float(overrides[shell])
    return float(cfg.initiative_share)


_TICK_CONFIG = ContextVar("loom_tick_config", default=None)


@contextmanager
def tick_config(root, config, stamp=None):
    root = Path(root)
    token = _TICK_CONFIG.set((root, root.resolve(), config, stamp))
    try:
        yield
    finally:
        _TICK_CONFIG.reset(token)


def load_config(root: Path | str) -> LoomConfig:
    snapshot = _TICK_CONFIG.get()
    if snapshot is not None:
        from .tick_inputs import once, watch_stamp
        path = Path(root)
        if path == snapshot[0] or once("config-root", path, path.resolve) == snapshot[1]:
            watch_stamp(config_path(path), snapshot[3])
            return snapshot[2]
    return load_config_report(root)[0]


def _render_value(value: object) -> str:
    if isinstance(value, (list, tuple)):
        import json
        return json.dumps(list(value))
    if value is None:
        return '""'
    if isinstance(value, str):
        return f'"{value}"'
    return repr(value)


def render_config() -> str:
    """The file ``init`` seeds: every key commented out at its default."""
    out = [
        "# brnrd loom config: the knobs this home's looms share.",
        "# Flat `key = value` lines; [sections] are not read. Every line below is",
        "# commented out at its default: uncomment one to change it. An unknown",
        "# key, or a value of the wrong kind, is refused when the loom starts.",
        "# `brnrd loom config` prints what is in effect and where each came from.",
    ]
    for key in KEYS:
        out += ["", f"# {key.help}", f"# {key.name} = {_render_value(key.default)}"]
    return "\n".join(out) + "\n"


def seed_config(root: Path | str) -> bool:
    """Write the commented file unless one exists. True when it wrote.

    An existing file is folded instead, so a home written by an appending
    writer loads under the reader that refuses duplicates.
    """
    path = config_path(root)
    if path.exists():
        fold_config(root)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_config(), encoding="utf-8")
    return True


def describe_config(root: Path | str) -> list[tuple[str, object, str, str]]:
    """``(key, effective value, source, help)`` for every key, in ``KEYS`` order."""
    cfg, from_file = load_config_report(root)
    rows = [
        (k.name, getattr(cfg, k.name), "file" if k.name in from_file else "default", k.help)
        for k in KEYS
    ]
    for shell, number in sorted(getattr(cfg, "_initiative_shares", {}).items()):
        rows.append((f"initiative_share_{shell}", number, "file",
                     "Percent of this engine's week initiative may spend. Overrides initiative_share."))
    return rows


SECRET_SOURCES = ("command", "file", "env")
_SECRET_TIMEOUT = 30


def _secret_source(spec: str) -> str:
    """``spec`` normalised to ``<source>: <arg>``; a ``file:`` path is ``~``-expanded."""
    source, colon, arg = spec.partition(":")
    source, arg = source.strip(), arg.strip()
    if not colon or source not in SECRET_SOURCES or not arg:
        raise ConfigError(f"not a secret source: {spec!r}")
    if source == "env" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", arg):
        raise ConfigError(f"not a secret source: {spec!r}")
    if source == "file":
        arg = os.path.expanduser(arg)
    return f"{source}: {arg}"


def resolve_secret(spec: str, *, env: dict[str, str] | None = None) -> str:
    """Run a secret source now and return the value.

    Called at each use, never once at load: the bot's App token expires
    hourly, so a value read at start goes stale under a running loom. The
    value is returned, never logged; an error names the source, not the value.
    ``env``, when given, is a command source's whole environment.
    """
    source, _, arg = _secret_source(spec).partition(": ")
    if source == "command":
        from .start_deadline import remaining

        timeout = remaining(_SECRET_TIMEOUT)
        try:
            proc = subprocess.run(["sh", "-c", arg], capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        except subprocess.TimeoutExpired:
            raise ConfigError(f"secret command timed out after {timeout:g}s: {arg}") from None
        except OSError:
            raise ConfigError(f"secret command could not start: {arg}") from None
        except UnicodeError:
            raise ConfigError(f"secret command returned non-UTF-8 text: {arg}") from None
        if proc.returncode != 0:
            raise ConfigError(f"secret command exited {proc.returncode}: {arg}")
        value = proc.stdout
    elif source == "file":
        try:
            value = Path(arg).read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigError(f"secret file {arg}: {exc.strerror or type(exc).__name__}") from None
        except UnicodeError:
            raise ConfigError(f"secret file {arg}: not UTF-8 text") from None
    else:
        value = os.environ.get(arg, "")
    value = value.strip()
    if not value:
        raise ConfigError(f"secret {source}: {arg} gave nothing")
    return value


def secret_shell(spec: str) -> str:
    """A shell snippet that prints the secret when run: what a ``gh`` shim
    evaluates at each call."""
    import shlex
    source, _, arg = _secret_source(spec).partition(": ")
    if source == "command":
        return arg
    if source == "file":
        return f"cat {shlex.quote(arg)}"
    return f"printenv {shlex.quote(arg)}"


def granting_window(now: float, until: float, max_skew: float, margin: float) -> bool:
    """True while a router may still grant. It stops at ``until - max_skew - margin``."""
    return now < until - max_skew - margin
