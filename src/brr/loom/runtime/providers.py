"""Providers that run on the claude harness: another key, maybe another endpoint.

A provider is its own body shell (``bodies/<name>``), not a claude core:
fuel is read and gated per shell, so an empty Claude week must not hold a
body that does not spend it. It appears only once ``loom/providers.toml``
names its key::

    opencode-go.key = "env: OPENCODE_API_KEY"
    opencode-go.model = "deepseek-v4.1-flash"

``key`` is a secret source (``env:``, ``file:`` or ``command:``), read at
each use and never stored. Optional per provider: ``model``, ``url`` (the
Anthropic-compatible base), ``usage_url`` and ``budget_usd`` (the dollars the
person allows a month, where the provider reports spend and no limit).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    url: str = ""  # empty: Anthropic's own endpoint
    usage_url: str = ""
    budget_usd: float = 0
    runs_on: str = ""
    fuel_reading: str = ""
    label: str = ""  # the service a menu names after "Claude Code on"


PROVIDERS = {
    p.name: p
    for p in (
        Provider(
            "opencode-go",
            "deepseek-v4.1-flash",
            "https://opencode.ai/inference/go/anthropic",
            "https://opencode.ai/inference/go/v1/usage",
            runs_on="[OpenCode Go](https://opencode.ai/docs/go/)",
            fuel_reading="5-hour, week and month, from Go's usage endpoint",
            label="OpenCode Go",
        ),
        Provider(
            "deepseek",
            "deepseek-flash",
            "https://api.deepseek.com/anthropic",
            "https://api.deepseek.com/user/balance",
            runs_on="DeepSeek's Anthropic-compatible API",
            fuel_reading="balance against `budget_usd`; `unmetered` without one",
            label="DeepSeek",
        ),
        Provider(
            "openrouter",
            "z-ai/glm-5.3:free",
            "https://openrouter.ai/api",
            "https://openrouter.ai/api/v1/key",
            runs_on="[OpenRouter](https://openrouter.ai/docs/guides/coding-agents/claude-code-integration)",
            fuel_reading="the key's limit, or this month's use against `budget_usd`",
            label="OpenRouter",
        ),
    )
}

FIELDS = {"key", "model", "url", "usage_url", "budget_usd"}

#: Anthropic list price, dollars per million tokens: input, 5 minute cache
#: write, 1 hour cache write, cache read, output. platform.claude.com, 2026-12-15.
PRICES = {
    "claude-fable": (8, 10, 16, 0.2, 40),
    "claude-opus": (4, 5, 8, 0.2, 20),
    "claude-sonnet": (2, 2.5, 4, 0.1, 10),
    "claude-haiku": (0.1, 0.125, 0.2, 0.01, 0.5),
}
#: Haiku's price for a request whose prompt is over 100,000 tokens.
HAIKU_LONG = (0.5, 0.625, 1, 0.05, 2.5)


def harness(shell: str) -> str:
    """The harness a shell runs: claude for a provider, else the shell itself."""
    return "claude" if shell in PROVIDERS else shell


def settings(home, name: str) -> dict[str, str]:
    """``<name>.*`` from ``loom/providers.toml``; an unknown field is refused."""
    from .config import ConfigError, read_values

    from .tick_inputs import once

    path = home.root / "loom" / "providers.toml"
    found = {}
    # Every body's boundary asks each shell's settings (fuel lines, lapsing
    # fuel): read the file once per tick, not once per question.
    for key, value in once("providers.toml", str(path), lambda: read_values(path)).items():
        owner, _, field = key.rpartition(".")
        if owner not in PROVIDERS or field not in FIELDS:
            raise ConfigError(
                f"{path}: unknown key {key!r} (providers: {', '.join(PROVIDERS)}; "
                f"fields: {', '.join(sorted(FIELDS))})"
            )
        if owner == name:
            found[field] = str(value).strip()
    return found


def configured(home, name: str) -> bool:
    from .config import ConfigError

    try:
        return bool(settings(home, name).get("key"))
    except (ConfigError, OSError):
        return False


def service(name: str) -> str:
    """A provider's service name, or the shell name itself."""
    provider = PROVIDERS.get(name)
    return (provider.label or name) if provider else name


def words(home, name: str) -> str:
    """How every body menu names this shell: ``opencode-go (model, Claude Code on OpenCode Go)``.

    A provider carries its configured model (never its key) and the harness it
    runs on; any other shell is its own name.
    """
    from .config import ConfigError
    provider = PROVIDERS.get(name)
    if provider is None:
        return name
    try:
        conf = settings(home, name)
    except (ConfigError, OSError):
        conf = {}
    model = conf.get("model") or provider.model
    return f"{name} ({model}, Claude Code on {provider.label or name})"


def configured_providers(home) -> list[tuple[str, str]]:
    """``(name, words)`` for each provider whose key is configured, in registry order.

    Only whether ``loom/providers.toml`` names a key is read; the key and its
    source never enter the record or any output.
    """
    return [(name, words(home, name)) for name in PROVIDERS if configured(home, name)]


def installed(home, shell: str) -> bool:
    """Can ``shell`` start here: its harness on PATH, and for a provider a key named.

    OpenCode is found by its install path too (``~/.opencode/bin/opencode``), so a
    person who installed it through setup needs no PATH edit.
    """
    import shutil
    if shell == "opencode":
        from brr.opencode_body import find_binary
        found = find_binary() is not None
    else:
        found = shutil.which(harness(shell)) is not None
    return found and (shell not in PROVIDERS or configured(home, shell))


def body_env(
    provider: Provider, conf: dict[str, str], core: str
) -> tuple[str, dict[str, str]]:
    """``(model, environment changes)``; an empty value means remove the variable."""
    from .config import resolve_secret

    key = resolve_secret(conf["key"])
    model = core or conf.get("model") or provider.model
    url = conf.get("url") or provider.url
    # A subscription token must never reach another endpoint, nor win over a key.
    env = {
        "CLAUDE_CODE_OAUTH_TOKEN": "",
        "ANTHROPIC_AUTH_TOKEN": "",
        "ANTHROPIC_BASE_URL": url,
    }
    if not url:
        env["ANTHROPIC_API_KEY"] = key
        return model, env
    env["ANTHROPIC_AUTH_TOKEN"] = key
    env["ANTHROPIC_API_KEY"] = ""
    # Background calls and subagents ask by family; every family is this model.
    for family in ("HAIKU", "SONNET", "OPUS", "FABLE"):
        env[f"ANTHROPIC_DEFAULT_{family}_MODEL"] = model
    env["CLAUDE_CODE_SUBAGENT_MODEL"] = model
    return model, env


def launch(name: str) -> None:
    """``bodies/<name>/run <room> <core>``: set the environment, then the claude body."""
    from .home import home_of_room

    room, core = Path(sys.argv[1]), sys.argv[2]
    home = home_of_room(room.parent if room.name == "self" else room)
    provider = PROVIDERS[name]
    model, changes = body_env(provider, settings(home, name), core)
    for key, value in changes.items():
        # ANTHROPIC_API_KEY beside a token must be present and empty, not absent.
        if value or (
            key == "ANTHROPIC_API_KEY" and changes.get("ANTHROPIC_AUTH_TOKEN")
        ):
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    run = Path(__file__).parent / "bodies" / "claude" / "run"
    os.execv(str(run), [str(run), sys.argv[1], model])


def _rooms_file(home, name: str) -> Path:
    return home.root / "loom" / "usage" / f"{name}.rooms"


def _note_room(home, name: str, room: Path) -> None:
    """Keep the transcript folder of each body, to count its spend later."""
    from .spend import claude_projects

    cwd = room if room.name == "self" else room / "self"
    folder = claude_projects() / re.sub(r"[^A-Za-z0-9]", "-", str(cwd.resolve()))
    path = _rooms_file(home, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{folder}\n")


def price(model: str, usage: dict) -> float:
    """Dollars for one request's ``usage``; an unknown model is priced as Opus."""
    name = next(
        (family for family in PRICES if model.startswith(family)), "claude-opus"
    )
    fresh = usage.get("input_tokens") or 0
    read = usage.get("cache_read_input_tokens") or 0
    write = usage.get("cache_creation_input_tokens") or 0
    hour = (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
    rate = PRICES[name]
    if name == "claude-haiku" and fresh + read + write > 100_000:
        rate = HAIKU_LONG
    return (
        fresh * rate[0]
        + (write - hour) * rate[1]
        + hour * rate[2]
        + read * rate[3]
        + (usage.get("output_tokens") or 0) * rate[4]
    ) / 1e6


def spent_usd(home, name: str, since: float, *, windows=None) -> float:
    """What this provider's transcripts cost since ``since``, one price per request.

    ``windows`` optionally maps a transcript folder to the ``(start, end)``
    spans that count (a key lease's span), so rows from an earlier plan run
    in the same folder are left out.
    """
    try:
        folders = set(_rooms_file(home, name).read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0.0
    requests: dict[str, float] = {}
    for folder in map(Path, folders):
        spans = (windows or {}).get(str(folder))
        if spans:
            cutoff = min(max(since, start) for start, _end in spans)

            def counts(at, spans=spans):
                return any(max(since, start) <= at and (end is None or at < end)
                           for start, end in spans)
        else:
            cutoff = since

            def counts(at, cutoff=cutoff):
                return at >= cutoff
        for path in [*folder.glob("*.jsonl"), *folder.glob("*/subagents/*.jsonl")]:
            try:
                if path.stat().st_mtime < cutoff:
                    continue
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                if '"usage"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    message = row["message"]
                    at = datetime.fromisoformat(
                        row["timestamp"].replace("Z", "+00:00")
                    ).timestamp()
                    if counts(at) and row.get("type") == "assistant":
                        # A streamed request repeats; the last line has its totals.
                        requests[message["id"]] = price(
                            str(message.get("model")), message["usage"]
                        )
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    return sum(requests.values())


def _fetch(url: str, key: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "User-Agent": "brnrd",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def _epoch(stamp) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _left(used: float, budget: float) -> float:
    return max(0.0, min(100.0, 100.0 * (1 - used / budget)))


def readings(
    home, name: str, now: float | None = None
) -> list[tuple[str, float, float | None]]:
    """``(window, left percent, reset epoch)``; no rows means the provider states no limit."""
    rows, _ = _fuel_reading(home, name, now)
    return rows


def _fuel_reading(home, name, now=None):
    from .config import resolve_secret

    provider, conf = PROVIDERS[name], settings(home, name)
    budget = float(conf.get("budget_usd") or provider.budget_usd)
    found = _fetch(conf.get("usage_url") or provider.usage_url, resolve_secret(conf["key"]))
    if name == "opencode-go":
        meters = found["usage"]
        return [(window, _left(meters[meter]["percent"], 100), _epoch(meters[meter].get("resetsAt")))
                for meter, window in (("rolling", "session"), ("weekly", "week"), ("monthly", "month"))
                if meter in meters], None
    if name == "openrouter":
        data = found["data"]
        if data.get("limit"):
            return [("budget", _left(data["limit"] - data["limit_remaining"], data["limit"]), None)], None
        return ([("month", _left(data["usage_monthly"], budget), None)] if budget else []), None
    available = found["is_available"]
    balances = found["balance_infos"] if available else found.get("balance_infos", [])
    dollars = next((float(b["total_balance"]) for b in balances if b["currency"] == "USD"), None)
    credits = {"available": available, "balance": dollars, "currency": "USD" if dollars is not None else None}
    if not available:
        return [("balance", 0.0, None)], credits
    if not budget or dollars is None:
        return [], credits
    return [("balance", max(0.0, min(100.0, 100.0 * dollars / budget)), None)], credits


def usage(name: str) -> None:
    """``bodies/<name>/usage``: the gauge, or ``unmetered`` where there is none to read."""
    from .home import Home
    from .usage import print_windows

    home = Home(Path(os.environ["BRNRD_GAUGE_HOME"]))
    try:
        rows, credits = _fuel_reading(home, name)
    except Exception as exc:  # noqa: BLE001 - an error is the reading, never a crash
        print_windows([], error=str(exc) or type(exc).__name__)
        return
    print_windows(rows, state=None if rows else "unmetered", credits=credits)
