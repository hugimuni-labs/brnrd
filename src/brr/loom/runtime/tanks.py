"""Tanks a body spends: plan, native credits, a key on the same harness.

A body declares its tanks in its own folder ``bodies/<shell>/tanks``, one tank
per line in the order the loom spends them::

    plan
    native
    key env=ANTHROPIC_API_KEY

``key unsupported`` declares a tank this body has no tested way to spend: it is
never spent, and never silently missing. A body folder with no tanks file spends
its plan and whatever native credits its provider reports.

A tank that costs money has a floor (remaining balance) and, when
``credit_daily_cap_usd`` is set, a daily cap (spend today, UTC); both live in
``loom/config.toml``. The key itself is a secret
source, read at boot into the process environment only: never printed, never on
argv, never in a fact.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TANK_NAMES = ("plan", "native", "key")
#: Plan windows a credits tank may pay past; a local budget meter is not a plan.
PLAN_WINDOWS = frozenset({"session", "week"})
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True)
class Tank:
    name: str
    supported: bool = True
    env: str = ""


def read(folder) -> tuple[Tank, ...]:
    """The tanks a body folder declares in its ``tanks`` file; plan and native when it has none.

    Reads the folder directly, with no resolver call, so the manifest check can
    consult the tanks reader without resolving the same body again.
    """
    path = Path(folder) / "tanks"
    if not path.is_file():
        return (Tank("plan"), Tank("native"))
    seen: set[str] = set()
    tanks: list[Tank] = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        name = parts[0]
        if name not in TANK_NAMES:
            raise ValueError(f"{path}:{number}: unknown tank {name!r} (tanks: {', '.join(TANK_NAMES)})")
        if name in seen:
            raise ValueError(f"{path}:{number}: tank {name!r} declared twice")
        seen.add(name)
        if len(parts) == 2 and parts[1] == "unsupported":
            tanks.append(Tank(name, supported=False))
        elif name == "key" and len(parts) == 2 and parts[1].startswith("env=") and _NAME.fullmatch(parts[1][4:]):
            tanks.append(Tank(name, True, parts[1][4:]))
        elif name == "key":
            raise ValueError(f"{path}:{number}: a key tank is 'key env=<VAR>' or 'key unsupported'")
        elif len(parts) == 1:
            tanks.append(Tank(name))
        else:
            raise ValueError(f"{path}:{number}: expected '<tank>' or '<tank> unsupported'")
    if not tanks:
        raise ValueError(f"{path}: declares no tank")
    order = [TANK_NAMES.index(tank.name) for tank in tanks]
    if order != sorted(order) or ("plan" in seen and tanks[0].name != "plan"):
        raise ValueError(f"{path}: tanks are declared in the order plan, native, key")
    return tuple(tanks)


def declared(home, shell: str) -> tuple[Tank, ...]:
    """The tanks ``shell`` declares, in spend order; read from its body folder."""
    from .adapters import resolve

    if not shell:
        return (Tank("plan"), Tank("native"))
    try:
        folder = resolve(home, shell)
    except ValueError:
        return (Tank("plan"), Tank("native"))
    return read(folder)


def _tank(home, shell: str, name: str) -> Tank | None:
    return next((tank for tank in declared(home, shell) if tank.name == name), None)


def is_plan_window(window) -> bool:
    return isinstance(window, dict) and window.get("name") in PLAN_WINDOWS


def dry_plan_windows(gauge, config) -> list[dict]:
    """Plan windows at or below the floor."""
    return [window for window in (gauge or {}).get("windows", ())
            if is_plan_window(window) and isinstance(window.get("left_pct"), (int, float))
            and window["left_pct"] <= config.hold_floor_pct]


def _utc_day(now: float) -> tuple[str, float]:
    moment = datetime.fromtimestamp(now, timezone.utc)
    start = datetime(moment.year, moment.month, moment.day, tzinfo=timezone.utc).timestamp()
    return moment.strftime("%Y-%m-%d"), start


def _state_path(home) -> Path:
    return home.root / "loom" / "tanks.json"


def _read_state(home) -> dict:
    try:
        value = json.loads(_state_path(home).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def note_usage(home, shell: str, gauge, now: float | None = None) -> None:
    """Keep today's high-water mark of the provider's spent credits for the daily cap."""
    from .home import atomic_write
    from .usage import credit_reading

    now = time.time() if now is None else now
    used = credit_reading(gauge).get("used")
    if type(used) not in (int, float):
        return
    day, _start = _utc_day(now)
    state = _read_state(home)
    entry = state.get(shell) if isinstance(state.get(shell), dict) else {}
    prior = entry.get("native") if isinstance(entry.get("native"), dict) else {}
    if prior.get("day") == day:
        baseline = float(prior.get("baseline", used))
        high = max(float(used), float(prior.get("used", used)))
    else:
        baseline, high = float(used), float(used)
    fresh = {"day": day, "baseline": baseline, "used": high}
    if fresh == prior:
        return
    entry["native"] = fresh
    state[shell] = entry
    path = _state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(state, sort_keys=True) + "\n")


def spent_today(home, shell: str, tank: str, gauge=None, now: float | None = None, facts=None) -> float:
    """What this paid tank spent so far today (UTC), in dollars."""
    now = time.time() if now is None else now
    if tank == "key":
        from .providers import spent_usd
        _day, start = _utc_day(now)
        # A folder that ran on the plan before a key lease must not bill those
        # earlier plan rows as key spend.
        return spent_usd(home, f"{shell}-key", start, windows=key_lease_windows(home, shell, facts=facts))
    day, _start = _utc_day(now)
    state = _read_state(home)
    entry = state.get(shell) if isinstance(state.get(shell), dict) else {}
    native = entry.get("native") if isinstance(entry.get("native"), dict) else {}
    if native.get("day") != day:
        return 0.0
    used = float(native.get("used", 0.0))
    if gauge is not None:
        from .usage import credit_reading
        current = credit_reading(gauge).get("used")
        if type(current) in (int, float):
            used = max(used, float(current))
    return max(0.0, used - float(native.get("baseline", used)))


def _fresh(payload, now: float) -> bool:
    from .usage import CACHE_TTL, _past_reset
    try:
        if not 0 <= now - float(payload["at"]) < CACHE_TTL or _past_reset(payload, now):
            return False
    except (ValueError, KeyError, TypeError):
        return False
    return True


def _key_spec(config) -> str | None:
    return getattr(config, "credit_key", None)


def _default_key_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "brnrd" / "anthropic-api-key-default"


def _key_path(config) -> str:
    """Where the key is expected, named in words: the configured file, the env name, or the default file."""
    spec = _key_spec(config)
    if spec:
        source, _, arg = str(spec).partition(":")
        if source.strip() == "file" and arg.strip():
            return str(Path(arg.strip()).expanduser())
        if source.strip() == "env" and arg.strip():
            return f"env {arg.strip()}"
    return str(_default_key_path())


def next_day_start(now: float | None = None) -> float:
    """The next UTC midnight after ``now``: when a daily cap resets."""
    now = time.time() if now is None else now
    _day, start = _utc_day(now)
    return start + 86400.0


def _key_room_folder(room: Path) -> str:
    """The transcript folder claude writes for a room booted on the key tank."""
    from .spend import claude_projects
    room = Path(room).resolve()
    cwd = room if room.name == "self" else room / "self"
    return str(claude_projects() / re.sub(r"[^A-Za-z0-9]", "-", str(cwd)))


def _lease_on_key(data: dict) -> bool:
    return data.get("tank") == "key" or data.get("body_source") == "API credits"


def _fact_time(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


#: shell -> [cache key, facts view held alive, windows]; one view per shell avoids a full ledger read per strip.
_KEY_WINDOWS: dict[str, list] = {}


def key_lease_windows(home, shell: str, facts=None) -> dict[str, list[tuple[float, float | None]]]:
    """Per transcript folder, the ``[start, end)`` spans of its key-tank leases.

    A room can run on its plan and later on the key in the same folder after a
    molt; rows before the key lease's start are plan rows and do not count as
    key spend. A span ends where the next lease for that folder starts.
    Callers that hold a ledger view pass it in; without one the ledger is read.
    Windows are cached by ``(id(facts), lease rows)``, and each strand's folder
    is resolved once.
    """
    from .ledger import kind_facts, read_facts
    if facts is None:
        facts = read_facts(home)
    rows = kind_facts(facts, "lease")
    key = (id(facts), len(rows), str(home.root), shell)
    cached = _KEY_WINDOWS.get(shell)
    if cached is not None and cached[0] == key:
        return cached[2]
    folders: dict[str, str] = {}
    leases: dict[str, list[tuple[float, bool]]] = {}
    for fact in rows:
        data = fact.data
        if data.get("shell") != shell:
            continue
        strand = str(data.get("strand") or "")
        if not strand:
            continue
        at = _fact_time(fact.at)
        if at is None:
            continue
        if strand not in folders:
            try:
                folders[strand] = _key_room_folder(home.room(strand))
            except ValueError:
                folders[strand] = ""
        folder = folders[strand]
        if not folder:
            continue
        leases.setdefault(folder, []).append((at, _lease_on_key(data)))
    windows: dict[str, list[tuple[float, float | None]]] = {}
    for folder, entries in leases.items():
        entries.sort(key=lambda row: row[0])
        spans = []
        for index, (start, on_key) in enumerate(entries):
            if not on_key:
                continue
            end = entries[index + 1][0] if index + 1 < len(entries) else None
            if end is None or end > start:
                spans.append((start, end))
        if spans:
            windows[folder] = spans
    _KEY_WINDOWS[shell] = [key, facts, windows]
    return windows


def key_secret(home, config=None) -> str | None:
    """The key for a key tank, or None when unset or unreadable; never logged."""
    from .config import ConfigError, load_config, resolve_secret

    config = config or load_config(home.root)
    spec = _key_spec(config)
    try:
        if spec:
            value = resolve_secret(spec)
        else:
            path = _default_key_path()
            value = path.read_text(encoding="utf-8") if path.is_file() else ""
    except (ConfigError, OSError, UnicodeError):
        return None
    value = value.strip()
    return value or None


def native_usable(home, shell: str, gauge, config, now: float | None = None) -> bool:
    """Provider-reported credits on the body's own login may pay past a dry plan."""
    return native_problem(home, shell, gauge, config, now) is None


def _key_missing(config) -> str:
    where = _key_path(config)
    if where.startswith("env "):
        name = where[4:]
        return (f"the key tank's secret is not set (env {name} is empty): set {name}, "
                f"or run: brnrd runtime config set credit_key \"file: {_default_key_path()}\"")
    return (f"the key tank's secret is not set: put the key at {where} "
            f"(brnrd runtime config set credit_key \"file: {where}\" changes it)")


def daily_cap(config) -> float | None:
    """The daily spend cap in USD (``credit_daily_cap_usd``); None when unset: no cap."""
    cap = getattr(config, "credit_daily_cap_usd", None)
    return None if cap is None else float(cap)


def key_problem(home, shell: str, config, now: float | None = None, facts=None) -> str | None:
    """Why the key tank cannot pay now, in words with the fix; None when it can."""
    if getattr(config, "allow_credits", "on") != "on":
        return ("credits are off in the loom config (allow_credits = off): "
                "brnrd runtime config set allow_credits on")
    tank = _tank(home, shell, "key")
    if tank is None or not tank.supported:
        return f"body {shell!r} does not support a key tank"
    if not tank.env:
        return f"body {shell!r} declares a key tank with no environment variable"
    if key_secret(home, config) is None:
        return _key_missing(config)
    now = time.time() if now is None else now
    cap = daily_cap(config)
    if cap is not None:
        spent = spent_today(home, shell, "key", None, now, facts=facts)
        if spent >= cap:
            return (f"the key tank spent {spent:.2f} of {cap:g} USD today (daily cap reached): "
                    "brnrd runtime config set credit_daily_cap_usd N (or off to clear it)")
    return None


def key_usable(home, shell: str, config, now: float | None = None, facts=None) -> bool:
    """The body's key tank can pay now: declared and supported, a key set, under its cap."""
    return key_problem(home, shell, config, now, facts=facts) is None


def native_problem(home, shell: str, gauge, config, now: float | None = None) -> str | None:
    """Why the native credits tank cannot pay now, in words; None when it can."""
    from .usage import credit_reading

    if getattr(config, "allow_credits", "on") != "on":
        return ("credits are off in the loom config (allow_credits = off): "
                "brnrd runtime config set allow_credits on")
    tank = _tank(home, shell, "native")
    if tank is None or not tank.supported:
        return f"body {shell!r} does not support a native credits tank"
    credits = credit_reading(gauge)
    if credits.get("available") is not True:
        return "the provider reports no credits balance for this body"
    now = time.time() if now is None else now
    if not _fresh(gauge, now):
        return "the credits balance is stale"
    balance = credits.get("balance")
    if type(balance) in (int, float) and balance <= float(getattr(config, "credit_floor_usd", 5.0)):
        return (f"the credits balance is {balance:.2f} USD, at or below the floor of "
                f"{float(getattr(config, 'credit_floor_usd', 5.0)):g} USD")
    cap = daily_cap(config)
    if cap is not None:
        spent = spent_today(home, shell, "native", gauge, now)
        if spent >= cap:
            return (f"native credits spent {spent:.2f} of {cap:g} USD today (daily cap reached): "
                    "brnrd runtime config set credit_daily_cap_usd N (or off to clear it)")
    return None


def tank_problem(home, shell: str, tank: str, gauge, config, now: float | None = None) -> str | None:
    """Why a tank named in a body label cannot pay now, in words; None when it can."""
    if tank == "key":
        return key_problem(home, shell, config, now)
    if tank == "native":
        return native_problem(home, shell, gauge, config, now)
    return None


#: How a menu names the service a key tank pays.
KEY_LABELS = {"claude": "Anthropic API key"}


def key_menu_words(home, shell: str, config, now: float | None = None, facts=None) -> str | None:
    """``Anthropic API key · 3.10 of 10 USD today`` (or ``· 3.10 USD today · no daily cap``)."""
    tank = _tank(home, shell, "key")
    if tank is None or not tank.supported or not tank.env:
        return None
    if key_secret(home, config) is None:
        return None
    now = time.time() if now is None else now
    cap = daily_cap(config)
    spent = spent_today(home, shell, "key", None, now, facts=facts)
    label = KEY_LABELS.get(shell, f"{shell} API key")
    if cap is None:
        return f"{label} · {spent:.2f} USD today · no daily cap"
    return f"{label} · {spent:.2f} of {cap:g} USD today"


def key_present(config) -> bool:
    """Whether a key tank has a key source to use, without running a command source.

    The board reads the strip on every usage change, so it must not resolve the
    secret: a ``command:`` source can pop a password prompt or hang. A
    configured command counts as present; only boot resolves its value.
    """
    spec = _key_spec(config)
    if not spec:
        return _default_key_path().is_file()
    source, colon, arg = str(spec).partition(":")
    source, arg = source.strip(), arg.strip()
    if not colon or not arg:
        return False
    if source == "file":
        return Path(arg).expanduser().is_file()
    if source == "env":
        return bool(os.environ.get(arg, "").strip())
    return source == "command"


def key_transcript_stamp(home, shell: str = "claude") -> tuple:
    """``(name, mtime_ns, size)`` of each file in the key tank's transcript folders.

    A key request writes no usage file; the board splices the key row only on a
    usage stamp change, so these files must move the stamp or a capped key gone
    dry would keep reading ok.
    """
    from .providers import _rooms_file
    try:
        folders = _rooms_file(home, f"{shell}-key").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    def scan(folder, include_subagents=False):
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name.endswith(".jsonl"):
                        try:
                            st = entry.stat()
                        except OSError:
                            continue
                        yield (f"key:{entry.path}", st.st_mtime_ns, st.st_size)
                    if include_subagents and entry.is_dir():
                        yield from scan(os.path.join(entry.path, "subagents"))
        except OSError:
            return

    found = [row for line in dict.fromkeys(folders) for row in scan(str(Path(line)), True)]
    found.sort()
    return tuple(found)


def key_spend_row(home, shell: str, config, now: float | None = None, facts=None) -> dict | None:
    """The strip's key-tank reading: spent today, the cap when one is set, and its reset."""
    tank = _tank(home, shell, "key")
    if tank is None or not tank.supported or not tank.env:
        return None
    if not key_present(config):
        return None
    now = time.time() if now is None else now
    cap = daily_cap(config)
    spent = round(spent_today(home, shell, "key", None, now, facts=facts), 4)
    row = {"spent_usd": spent}
    if cap is not None:
        row["cap_usd"] = cap
        row["resets_at"] = datetime.fromtimestamp(
            next_day_start(now), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return row


def boot_env(home, shell: str) -> dict[str, str]:
    """Environment changes for a body booted on its key tank; raises ValueError if unavailable.

    The secret is returned for the process environment only: never printed, never on argv.
    """
    from .config import load_config

    tank = _tank(home, shell, "key")
    if tank is None or not tank.supported or not tank.env:
        raise ValueError(f"body {shell!r} has no supported key tank")
    secret = key_secret(home, load_config(home.root))
    if not secret:
        raise ValueError("the key tank's secret is not set (credit_key)")
    changes = {tank.env: secret}
    if shell == "claude":
        # Only the auth changes at boot: the API key takes the place of the plan login.
        changes.update({"CLAUDE_CODE_OAUTH_TOKEN": "", "ANTHROPIC_AUTH_TOKEN": "", "ANTHROPIC_BASE_URL": ""})
    return changes


def note_key_room(home, shell: str, room: Path) -> None:
    """Keep the transcript folder of a body booted on the key tank, to count its spend."""
    from .providers import _rooms_file

    folder = _key_room_folder(room)
    path = _rooms_file(home, f"{shell}-key")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        known = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        known = []
    if folder not in known:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{folder}\n")


def below_seat_floor(window: dict, floor: float) -> bool:
    """AI credit balances wait only at exhaustion."""
    return window["left_pct"] <= (0 if "ai_credit_total" in window else floor)


def plan_ok(gauge, config) -> bool:
    """A fresh, successful reading with every gating window above the floor."""
    from .usage import collector_failed

    if not gauge or collector_failed(gauge) or not gauge.get("windows"):
        return False
    return all(isinstance(window, dict) and isinstance(window.get("left_pct"), (int, float))
               and not below_seat_floor(window, config.hold_floor_pct)
               for window in gauge["windows"])


def key_window(now: float) -> dict:
    """The key tank as a dry window: a daily cap resets at the next UTC midnight."""
    return {"name": "key", "left_pct": 0,
            "resets_at": datetime.fromtimestamp(next_day_start(now), timezone.utc).isoformat()}


def dry_windows(home, shell: str, gauge, config, *, on_key: bool = False, tank: str = "",
                now: float | None = None) -> list[dict]:
    """The windows that gate a seat of ``shell`` now.

    A dry plan window is covered by the native credits tank (the provider pays
    past the plan on the same login), or, for a seat already booted on the key
    tank, by the key tank. Other windows gate at the floor. AI credit balances gate only at exhaustion.
    A seat that named ``@key`` gates on the key tank itself when it cannot pay;
    a key-booted seat whose plan is not dry gates the same way so the jack holds.
    """
    now = time.time() if now is None else now
    if tank == "key" and not key_usable(home, shell, config, now):
        return [key_window(now)]
    native = native_usable(home, shell, gauge, config, now) if tank != "plan" else False
    key = (on_key or tank == "key") and key_usable(home, shell, config, now)
    dry = []
    for window in (gauge or {}).get("windows", ()):
        if not isinstance(window, dict) or not isinstance(window.get("left_pct"), (int, float)):
            continue
        if not below_seat_floor(window, config.hold_floor_pct):
            continue
        if is_plan_window(window) and (native or key):
            continue
        dry.append(window)
    if on_key and not key and not dry:
        dry.append(key_window(now))
    return dry


def binding_window(home, shell: str, gauge, config, *, on_key: bool = False, tank: str = "",
                   now: float | None = None) -> dict | None:
    dry = dry_windows(home, shell, gauge, config, on_key=on_key, tank=tank, now=now)
    return dry[0] if dry else None


def key_needed(home, shell: str, gauge, config, now: float | None = None) -> bool:
    """A plan-funded seat whose plan is dry (and nothing else is), and whose key tank can pay."""
    now = time.time() if now is None else now
    if not dry_plan_windows(gauge, config):
        return False
    other = [window for window in (gauge or {}).get("windows", ())
             if isinstance(window, dict) and not is_plan_window(window)
             and isinstance(window.get("left_pct"), (int, float))
             and window["left_pct"] <= config.hold_floor_pct]
    if other:
        return False
    if native_usable(home, shell, gauge, config, now):
        return False
    return key_usable(home, shell, config, now)
