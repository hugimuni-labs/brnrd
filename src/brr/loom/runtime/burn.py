"""Who spends each 5h window, and what a molt costs, in the window's own points.

One line per engine with a ``session`` window, at every boundary and the wake::

    5h claude: 90% left · reset in 211m · burn 31%/h (board-focus 22, inbox 9) · molt 0.7%

Numbers, not verdicts (letter 11978): the body does the arithmetic.

- ``left`` and ``reset in`` come from the collector's reading. Every number is
  taken as of that reading's ``at``, so the line moves once per refresh, not at
  every tool call: its bytes cost every thread.
- ``burn`` is points per hour over the 30 minutes before the reading, split by
  the thread whose room wrote each request. Requests from outside this home's
  rooms (a person's own session, another install) are ``other``.
- Points per token is measured, not assumed: the points used since the window
  opened over the weighted tokens every transcript on this machine sent in that
  time. Under ``MIN_USED`` points the ratio is noise and burn is omitted.
- ``molt`` is the median weighted tokens from a new body's first request to its
  first act (the ``molt.cost`` fact's time), over the thread's last ten molts on
  this engine, else the engine's last ten, in the same points.

Transcripts are read forward from where the last read stopped, as ``spend`` does.
Only rows inside the window are kept.
"""

from __future__ import annotations

import json
import re
import statistics
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

from .ledger import kind_facts
from .providers import PROVIDERS
from .spend import _table, claude_projects, codex_home, weights
from .usage import _reset, gauge_windows

WINDOW = 5 * 3600
RECENT = 1800
MIN_USED = 5
MOLTS = 10
TOP = 3
# A first read of a long transcript starts this far from its end: the window is five hours.
_TAIL = 16 * 1024 * 1024
_IDENT = re.compile(r'"type":"thread\.started","thread_id":"([0-9a-f-]+)"')


def _stamp(raw) -> float | None:
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def claude_weight(usage: dict, engine: str = "") -> float:
    w = weights(engine)
    return sum(w[name] * float(usage.get(field) or 0) for name, field in (
        ("input", "input_tokens"), ("output", "output_tokens"),
        ("cache_read", "cache_read_input_tokens"), ("cache_creation", "cache_creation_input_tokens")))


def codex_weight(usage: dict, engine: str = "") -> float:
    w = weights(engine)
    cached = float(usage.get("cached_input_tokens") or 0)
    return (w["input"] * (float(usage.get("input_tokens") or 0) - cached)
            + w["cache_read"] * cached
            + w["cache_creation"] * float(usage.get("cache_write_input_tokens") or 0)
            + w["output"] * float(usage.get("output_tokens") or 0))


def _claude_parser(engine: str = ""):
    """A transcript row parser that weighs each request on ``engine``'s table."""
    def parse(line: bytes, seen: set) -> tuple[float, float] | None:
        if b'"usage"' not in line:
            return None
        try:
            row = json.loads(line)
            message = row["message"]
            usage = message["usage"]
        except (ValueError, KeyError, TypeError):
            return None
        if row.get("type") != "assistant" or not isinstance(usage, dict):
            return None
        key = message.get("id") or row.get("requestId")
        if key in seen:
            return None
        if key:
            seen.add(key)
        at = _stamp(row.get("timestamp"))
        return None if at is None else (at, claude_weight(usage, engine))
    return parse


class _Codex:
    """A rollout's cumulative total, so a repeated ``token_count`` adds nothing."""

    def __init__(self):
        self.total: float | None = 0.0

    def tail(self) -> None:
        """The read starts mid-session: its first total is a baseline, not a request."""
        self.total = None

    def __call__(self, line: bytes, _seen) -> tuple[float, float] | None:
        if b'"token_count"' not in line:
            return None
        try:
            row = json.loads(line)
            usage = row["payload"]["info"]["total_token_usage"]
        except (ValueError, KeyError, TypeError):
            return None
        if not isinstance(usage, dict):
            return None
        total = codex_weight(usage, "codex")
        if self.total is None:
            self.total = total
            return None
        delta, self.total = total - self.total, max(total, self.total)
        at = _stamp(row.get("timestamp"))
        return (at, delta) if at is not None and delta > 0 else None


class _Rows:
    """One transcript's requests as ``(at, weighted)``, read forward."""

    def __init__(self, make):
        self.offset, self.rows, self.seen, self.make, self.parse = 0, [], set(), make, make()

    def read(self, path: Path, since: float) -> list[tuple[float, float]]:
        try:
            size = path.stat().st_size
            if size < self.offset:
                self.__init__(self.make)
            if size > self.offset:
                with path.open("rb") as handle:
                    start = self.offset or max(0, size - _TAIL)
                    handle.seek(start)
                    chunk = handle.read(size - start)
                if start and not self.offset:
                    # A tail read starts inside a line; the first whole one follows its newline.
                    chunk = chunk[chunk.find(b"\n") + 1:]
                    start = size - len(chunk)
                    getattr(self.parse, "tail", lambda: None)()
                end = chunk.rfind(b"\n") + 1
                self.offset = start + end
                for line in chunk[:end].splitlines():
                    row = self.parse(line, self.seen)
                    if row is not None:
                        self.rows.append(row)
        except OSError:
            pass
        self.rows = [row for row in self.rows if row[0] >= since]
        return self.rows


_FILES: dict[tuple[Path, str], _Rows] = {}


def _rows(path: Path, since: float, make, engine: str = "") -> list[tuple[float, float]]:
    key = (path, _table(engine))
    reader = _FILES.get(key)
    if reader is None:
        reader = _FILES[key] = _Rows(make)
    return reader.read(path, since)


def _forget(since: float) -> None:
    """Drop readers with nothing left in the window, so a long-lived loom holds only live files."""
    for key in [key for key, reader in _FILES.items() if not reader.rows and not _recent(key[0], since)]:
        del _FILES[key]


def _munged(room: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(Path(room).resolve() / "self"))


_LEASES: list = [None, None]


def _fold_leases(facts):
    """Every lease row and the newest per strand, read again only when a lease is added."""
    rows = kind_facts(facts, "lease")
    key = (id(facts), len(rows))
    if _LEASES[0] == key:
        return _LEASES[1]
    every, by_strand = [], {}
    for lease in rows:
        if lease.kind == "lease" and lease.data.get("strand"):
            data = lease.data
            strand = str(data["strand"])
            thread = str(data.get("thread") or "")
            shell = str(data.get("shell") or "")
            on_key = data.get("tank") == "key" or data.get("body_source") == "API credits"
            started = _stamp(lease.at)
            every.append((strand, thread, shell, started, on_key))
            by_strand[strand] = (thread, shell, started, on_key)
    value = (every, by_strand)
    _LEASES[:] = [key, value]
    return value


def _leases(facts) -> dict[str, tuple[str, str, float | None, bool]]:
    """``strand -> (thread, shell, started_at, key)`` for its newest lease."""
    return _fold_leases(facts)[1]


def _all_leases(facts) -> list[tuple[str, str, str, float | None, bool]]:
    """Every lease as ``(strand, thread, shell, started_at, key)``."""
    return _fold_leases(facts)[0]


def _recent(path: Path, since: float) -> bool:
    try:
        return path.stat().st_mtime >= since
    except OSError:
        return False


def claude_requests(home, facts, since: float, engine: str = "claude") -> list[tuple[float, float, str]]:
    """``(at, weighted, thread)`` for every request of ``engine`` on this machine since ``since``.

    A lease on the key tank does not draw on the Claude plan: each lease row
    is folded by its own start and end, so a strand that moved plan to key or
    key to plan has every row filed under the tank of the lease that was live.
    A provider shell on the claude harness (opencode-go) is asked for by its
    own name and read from its rooms on its own weight table; ``claude`` leaves
    provider-only folders out.
    """
    claude_folders, elsewhere, folded = set(), set(), {}
    for strand, thread, shell, started, on_key in _all_leases(facts):
        if shell != "claude" and shell not in PROVIDERS:
            continue
        try:
            folder = _munged(home.room(strand))
        except ValueError:
            continue
        if shell == "claude":
            claude_folders.add(folder)
        else:
            # Another provider's requests do not draw on the Claude gauge.
            elsewhere.add(folder)
        folded.setdefault(folder, []).append(
            (0.0 if started is None else started, thread, shell, on_key))
    for entries in folded.values():
        entries.sort(key=lambda row: row[0])
    starts = {folder: [row[0] for row in entries] for folder, entries in folded.items()}
    root = claude_projects()
    out = []
    try:
        folders = [entry for entry in root.iterdir() if entry.is_dir()]
    except OSError:
        return []
    for folder in folders:
        entries = folded.get(folder.name, [])
        if engine == "claude":
            if folder.name in elsewhere - claude_folders:
                continue
        elif not any(row[2] == engine for row in entries):
            continue
        for path in [*folder.glob("*.jsonl"), *folder.glob("*/subagents/*.jsonl")]:
            if not _recent(path, since):
                continue
            for at, weight in _rows(path, since, lambda: _claude_parser(engine), engine):
                if entries:
                    slot = bisect_right(starts[folder.name], at) - 1
                    if slot < 0:
                        # Rows before the folder's first lease start are earlier plan rows.
                        thread, shell = entries[0][1], entries[0][2]
                        if shell != engine:
                            continue
                    else:
                        _, thread, shell, on_key = entries[slot]
                        if shell != engine or on_key:
                            continue
                elif engine == "claude":
                    thread = "other"
                else:
                    continue
                out.append((at, weight, thread))
    return out


def _codex_rollouts(since: float, now: float):
    sessions = codex_home() / "sessions"
    days = {datetime.fromtimestamp(stamp).strftime("%Y/%m/%d") for stamp in (since - 86400, since, now)}
    for day in sorted(days):
        yield from (sessions / day).glob("rollout-*.jsonl")


def codex_requests(home, facts, since: float, now: float) -> list[tuple[float, float, str]]:
    idents = {}
    for strand, (thread, shell, _started, _on_key) in _leases(facts).items():
        if shell != "codex":
            continue
        try:
            log = home.room(strand) / "port" / "body.log"
        except ValueError:
            continue
        if _recent(log, since):
            try:
                idents.update(dict.fromkeys(_IDENT.findall(log.read_text(errors="replace")), thread))
            except OSError:
                continue
    out = []
    for path in _codex_rollouts(since, now):
        if _recent(path, since):
            thread = next((t for ident, t in idents.items() if path.stem.endswith(ident)), "other")
            out.extend((at, weight, thread) for at, weight in _rows(path, since, _Codex, "codex"))
    return out


def requests(home, facts, shell: str, since: float, now: float) -> list[tuple[float, float, str]]:
    if shell == "claude" or shell in PROVIDERS:
        return claude_requests(home, facts, since, shell)
    if shell == "codex":
        return codex_requests(home, facts, since, now)
    return []


_MOLT: dict[str, float | None] = {}
_MEDIAN: dict[tuple, float | None] = {}


def _molt_weight(home, shell: str, strand: str, until: float, key: str) -> float | None:
    """Weighted tokens a body sent up to its first act; read once per ``molt.cost`` fact."""
    if key in _MOLT:
        return _MOLT[key]
    total, found = 0.0, False
    try:
        room = home.room(strand)
    except ValueError:
        return None
    if shell == "claude" or shell in PROVIDERS:
        folder = claude_projects() / _munged(room)
        paths = [*folder.glob("*.jsonl"), *folder.glob("*/subagents/*.jsonl")]
        parse = _claude_parser(shell)
    elif shell == "codex":
        try:
            text = (room / "port" / "body.log").read_text(errors="replace")
        except OSError:
            text = ""
        wanted = set(_IDENT.findall(text))
        paths = [path for path in (codex_home() / "sessions").glob("*/*/*/rollout-*.jsonl")
                 if any(path.stem.endswith(ident) for ident in wanted)] if wanted else []
        parse = None
    else:
        paths, parse = [], None
    for path in paths:
        seen, reader = set(), parse or _Codex()
        try:
            with path.open("rb") as handle:
                for line in handle:
                    row = reader(line, seen)
                    if row is None:
                        continue
                    if row[0] > until:
                        break
                    total, found = total + row[1], True
        except OSError:
            continue
    _MOLT[key] = total if found else None
    return _MOLT[key]


def molt_weight(home, facts, shell: str, thread: str) -> float | None:
    """Median weighted cost to first act of the last ``MOLTS`` molts: the thread's, else the engine's."""
    leases = _leases(facts)
    every = kind_facts(facts, "molt.cost")
    key = (shell, thread, id(facts), len(every), len(leases))
    if key in _MEDIAN:
        return _MEDIAN[key]
    rows = [fact for fact in every
            if leases.get(str(fact.data.get("strand")), ("", ""))[1] == shell]
    own = [fact for fact in rows if fact.data.get("thread") == thread]
    chosen = sorted(own or rows, key=lambda fact: fact.at)[-MOLTS:]
    values = [value for fact in chosen
              if (until := _stamp(fact.at)) is not None
              and (value := _molt_weight(home, shell, str(fact.data.get("strand")), until, fact.id)) is not None]
    if len(_MEDIAN) > 64:
        _MEDIAN.clear()
    _MEDIAN[key] = statistics.median(values) if values else None
    return _MEDIAN[key]


_WINDOW: dict[tuple, tuple[tuple, dict]] = {}


def window(home, facts, shell: str, payload) -> dict | None:
    """The engine's 5h window as of its reading: left, reset, ratio and recent spend by thread."""
    windows = gauge_windows(payload)
    session = next((row for row in windows or [] if row["name"] == "session"), None)
    if session is None:
        return None
    at = float(payload["at"])
    key = (str(home.root), shell)
    reset = _reset(session)
    left = float(session["left_pct"])
    reading_key = (at, reset, left)
    if key in _WINDOW and _WINDOW[key][0] == reading_key:
        return _WINDOW[key][1]
    start = reset - WINDOW if reset > at else at - RECENT
    rows = [row for row in requests(home, facts, shell, min(start, at - RECENT), at) if row[0] <= at]
    used = 100 - left
    spent = sum(weight for stamp, weight, _ in rows if stamp >= start)
    ratio = used / spent if used >= MIN_USED and spent > 0 else None
    by: dict[str, float] = {}
    for stamp, weight, thread in rows:
        if stamp > at - RECENT:
            by[thread] = by.get(thread, 0.0) + weight
    value = {"left": left, "reset_min": max(0, round((reset - at) / 60)) if reset else None,
             "ratio": ratio, "recent": by}
    _WINDOW[key] = (reading_key, value)
    _forget(min(start, at - RECENT))
    return value


def line(home, facts, shell: str, payload, thread: str, seated: bool) -> str:
    found = window(home, facts, shell, payload)
    if found is None:
        return ""
    parts = [f"5h {shell}: {found['left']:g}% left"]
    if found["reset_min"] is not None:
        parts.append(f"reset in {found['reset_min']}m")
    ratio = found["ratio"]
    if ratio is not None:
        per_h = {name: weight * ratio * 3600 / RECENT for name, weight in found["recent"].items()}
        text = f"burn {sum(per_h.values()):.0f}%/h"
        top = [f"{name} {rate:.0f}" for name, rate in sorted(per_h.items(), key=lambda row: -row[1])[:TOP]
               if rate >= 0.5]
        parts.append(text + (f" ({', '.join(top)})" if top else ""))
        if seated:
            molt = molt_weight(home, facts, shell, thread)
            if molt is not None:
                parts.append(f"molt {molt * ratio:.1f}%")
    return " · ".join(parts)


def lines_for(home, facts, shell: str, thread: str) -> str:
    """One line per engine with a session window, the seated engine first."""
    from .tick_inputs import read_json_value
    from .usage import _SHELL_NAME, usage_files

    out = []
    for path in sorted(usage_files(home), key=lambda path: (path.stem != shell, path.stem)):
        name = path.stem
        if not _SHELL_NAME.fullmatch(name):
            continue
        def project(payload, _stamp, name=name):
            try:
                text = line(home, facts, name, payload, thread, name == shell)
            except (KeyError, TypeError, ValueError):
                text = ""
            return text, text

        if text := read_json_value(path, project):
            out.append(text)
    return "\n".join(out)
