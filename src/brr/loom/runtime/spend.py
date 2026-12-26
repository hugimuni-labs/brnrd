"""What a thread's bodies spent, read from each harness's own usage records.

The unit is the daemon's (5921cc6d): cost-weighted tokens, in fresh-input
equivalents. About 96% of raw tokens are cache re-reads, so a raw count
measures context size times calls, not work.

Claude Code writes one transcript row per content block, each repeating its
message's usage: summing rows counts 2.13x (153 local transcripts,
2026-10-21). Rows are keyed by ``message.id``. Codex's rollout carries a
cumulative total; its last ``token_count`` is the session.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .ledger import kind_facts
from .providers import harness

WEIGHTS = {"input": 1.0, "output": 5.0, "cache_read": 0.1, "cache_creation": 1.25}
#: Per-engine overrides of ``WEIGHTS``. OpenCode Go bills cache reads at 0.02 of
#: fresh input; its bodies run Claude Code, so the transcript is Claude's but
#: the bill is Go's. Every other engine keeps ``WEIGHTS``.
ENGINE_WEIGHTS = {"opencode-go": {**WEIGHTS, "cache_read": 0.02}}


def weights(engine: str = "") -> dict[str, float]:
    """The weight table for one engine; an empty or unknown engine gets ``WEIGHTS``."""
    return ENGINE_WEIGHTS.get(str(engine or ""), WEIGHTS)


def _table(engine: str = "") -> str:
    """The weight table's key: the engine when it has its own table, else '' for ``WEIGHTS``."""
    engine = str(engine or "")
    return engine if engine in ENGINE_WEIGHTS else ""

_TOKENS = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([km]?)\s*$", re.IGNORECASE)


def parse_tokens(raw: str) -> int:
    """``2m``, ``500k`` or a plain count; anything else, or zero, is refused."""
    match = _TOKENS.match(str(raw or ""))
    if not match:
        raise ValueError(f"--budget {raw!r}: expected a token count like 500k or 2m")
    value = round(float(match.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[match.group(2).lower()])
    if value <= 0:
        raise ValueError(f"--budget {raw!r}: a budget is a positive count")
    return value


def format_tokens(n: int | float) -> str:
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n // 1_000}k"
    return str(n)


class _Reader:
    """One file read forward from where the last tick stopped."""

    def __init__(self):
        self.offset, self.total, self.seen, self.first = 0, 0.0, set(), None


_FILES: dict[tuple[Path, str], _Reader] = {}


def _claude_rows(path: Path, engine: str = "") -> float:
    reader = _FILES.setdefault((path, _table(engine)), _Reader())
    try:
        size = path.stat().st_size
        if size < reader.offset:
            reader.__init__()
        if size == reader.offset:
            return reader.total
        with path.open("rb") as handle:
            handle.seek(reader.offset)
            chunk = handle.read(size - reader.offset)
    except OSError:
        return reader.total
    # Only whole lines: the harness may be mid-write on the last one.
    end = chunk.rfind(b"\n") + 1
    reader.offset += end
    for line in chunk[:end].splitlines():
        if b'"usage"' not in line:
            continue
        try:
            row = json.loads(line)
            message = row["message"]
            usage = message["usage"]
        except (ValueError, KeyError, TypeError):
            continue
        if row.get("type") != "assistant" or not isinstance(usage, dict):
            continue
        key = message.get("id") or row.get("requestId")
        if key in reader.seen:
            continue
        if key:
            reader.seen.add(key)
        w = weights(engine)
        weighted = sum(w[name] * float(usage.get(field) or 0) for name, field in (
            ("input", "input_tokens"), ("output", "output_tokens"),
            ("cache_read", "cache_read_input_tokens"),
            ("cache_creation", "cache_creation_input_tokens")))
        reader.total += weighted
        if reader.first is None:
            reader.first = weighted
    return reader.total


def claude_projects() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"


# A full glob of a room's sessions, restated on a timer, was a tenth of the main
# thread. An append does not move the directory mtime, so the key is the live
# session file (newest jsonl, and its subagents). Older sessions stay in the
# sum. HOLD is the backstop for a write to one of them: a blind hold would
# freeze the +5% the jack repeats (``over_line``) and the budget segment.
HOLD = 60.0
_SESSIONS: dict[tuple[Path, str], tuple] = {}


def _session_folder(room: Path) -> Path:
    return claude_projects() / re.sub(r"[^A-Za-z0-9]", "-", str(Path(room).resolve() / "self"))


def _session_mark(folder: Path, live: tuple[Path, ...], subagents: Path | None):
    """Folder mtime, the live subagents directory, and each live file. None if one vanished."""
    try:
        marks = [folder.stat().st_mtime_ns]
        marks.append(subagents.stat().st_mtime_ns if subagents is not None else 0)
        for path in live:
            st = path.stat()
            marks.append((path, st.st_mtime_ns, st.st_size))
    except OSError:
        return None
    return tuple(marks)


def _sum_sessions(folder: Path, engine: str = "", watch=None):
    """One glob: the total, the live files, their directory, and the sum of the rest."""
    if watch is not None:
        watch.update(_stamps([folder]))
        sessions = list(folder.glob("*/"))
        watch.update(_stamps(sessions))
        watch.update(_stamps(folder.glob("*/subagents")))
    files = [*folder.glob("*.jsonl"), *folder.glob("*/subagents/*.jsonl")]
    top = [path for path in files if path.parent == folder]
    newest = max(top, key=lambda path: path.stat().st_mtime) if top else None
    sub = newest.parent / newest.stem / "subagents" if newest is not None else None
    if sub is not None and not sub.is_dir():
        sub = None
    live = tuple(path for path in files if path == newest or (sub is not None and path.parent == sub))
    if watch is not None:
        watch.update(_stamps(files))
    total = sum(_claude_rows(path, engine) for path in files)
    historical = total - sum(_claude_rows(path, engine) for path in live)
    return total, live, sub, historical


def claude_spent(room: Path, engine: str = "", *, watch=None) -> float:
    """Every session Claude Code kept for the body's working directory.

    A body runs in ``<room>/self``; Claude names its folder by that path with
    each non-alphanumeric character a dash. Subagents keep their own files
    under ``<session>/subagents/``: their spend is the strand's too. ``engine``
    picks the weight table: OpenCode Go bodies write Claude transcripts too.
    """
    folder = _session_folder(room)
    if watch is not None:
        watch.update(_stamps([folder]))
    if not folder.is_dir():
        return 0.0
    now = time.monotonic()
    key = (folder, _table(engine))
    state = _SESSIONS.get(key)
    # (full_at, marks, live, subagents, total, historical)
    if watch is None and state is not None and now - state[0] < HOLD:
        marks = _session_mark(folder, state[2], state[3])
        if marks is not None and marks == state[1]:
            return state[4]
        if marks is not None and state[1] is not None and marks[0] == state[1][0] and marks[1] == state[1][1]:
            total = state[5] + sum(_claude_rows(path, engine) for path in state[2])
            _SESSIONS[key] = (state[0], marks, state[2], state[3], total, state[5])
            return total
    total, live, sub, historical = _sum_sessions(folder, engine, watch)
    _SESSIONS[key] = (now, _session_mark(folder, live, sub), live, sub, total, historical)
    return total


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


_ROLLOUTS: dict[str, Path | None] = {}


def _codex_total(path: Path) -> float:
    """The last cumulative ``total_token_usage`` in a rollout, weighted."""
    reader = _FILES.setdefault(path, _Reader())
    try:
        size = path.stat().st_size
        if size == reader.offset:
            return reader.total
        with path.open("rb") as handle:
            handle.seek(max(size - 200_000, 0))
            lines = handle.read().splitlines()
    except OSError:
        return reader.total
    reader.offset = size
    for line in reversed(lines):
        if b'"token_count"' not in line:
            continue
        try:
            usage = json.loads(line)["payload"]["info"]["total_token_usage"]
        except (ValueError, KeyError, TypeError):
            continue
        if not isinstance(usage, dict):
            continue
        cached = float(usage.get("cached_input_tokens") or 0)
        w = weights("codex")
        reader.total = (w["input"] * (float(usage.get("input_tokens") or 0) - cached)
                        + w["cache_read"] * cached
                        + w["cache_creation"] * float(usage.get("cache_write_input_tokens") or 0)
                        + w["output"] * float(usage.get("output_tokens") or 0))
        break
    return reader.total


def codex_spent(room: Path, engine: str = "", *, watch=None) -> float:
    """Each ``codex exec`` names its session in the body log's ``thread.started``."""
    log = Path(room) / "port" / "body.log"
    if watch is not None:
        watch.update(_stamps([log]))
    try:
        text = log.read_text(errors="replace")
    except OSError:
        return 0.0
    total = 0.0
    for ident in dict.fromkeys(re.findall(r'"type":"thread\.started","thread_id":"([0-9a-f-]+)"', text)):
        if not (rollout := _ROLLOUTS.get(ident)) or not rollout.is_file():
            found = sorted([*(codex_home() / "sessions").glob(f"*/*/*/rollout-*-{ident}.jsonl"),
                            *(codex_home() / "archived_sessions").glob(f"rollout-*-{ident}.jsonl")])
            _ROLLOUTS[ident] = found[-1] if found else None
        if _ROLLOUTS[ident] is not None:
            if watch is not None:
                watch.update(_stamps([_ROLLOUTS[ident]]))
            total += _codex_total(_ROLLOUTS[ident])
        elif watch is not None:
            watch[None] = None  # The rollout may not have been created yet.
    return total


READERS = {"claude": claude_spent, "codex": codex_spent}

# A tick reads every live thread. The integer is reused for this long; the
# session glob under it is not. ``claude_spent`` restates a room only when its
# live session's stamp moves, or HOLD has passed.
TTL = 15.0
_THREADS: dict[tuple[str, str], tuple[float, int | None]] = {}


# Released is a ledger state, not evidence that every writer has flushed.
# Keep the total while its inputs are unchanged. Metadata checks also catch
# a subagent created after release without walking the historical sessions.
_RELEASED: dict[tuple[Path, str], tuple[str, float, dict]] = {}


def _stamp(path):
    if path is not None:
        try:
            st = path.stat()
            return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns
        except FileNotFoundError:
            return None
    return False


def _stamps(paths):
    return {path: _stamp(path) for path in paths}


def thread_spent(home, facts, thread: str) -> int | None:
    """Weighted tokens over every strand leased for ``thread``.

    None when no strand of the thread ran on a shell with a reader: an
    unknown is not a zero.
    """
    key = (str(home.root), thread)
    cached = _THREADS.get(key)
    if cached and time.monotonic() - cached[0] < TTL:
        return cached[1]
    strands = {}
    active = {}
    released = set()
    for fact in kind_facts(facts, "lease", "released"):
        strand = fact.data.get("strand")
        if fact.kind == "lease":
            active[strand] = fact
            if fact.data.get("thread") == thread:
                strands[strand] = fact
        elif fact.data.get("thread") == thread:
            released.add((strand, fact.data.get("gen")))
    total, known = 0.0, False
    for strand, lease in strands.items():
        engine = str(lease.data.get("shell") or "")
        reader = READERS.get(harness(engine))
        if not reader or not strand:
            continue
        known = True
        room = home.room(strand)
        cache_key = room, engine
        if active[strand] != lease or (strand, lease.data.get("gen")) not in released:
            _RELEASED.pop(cache_key, None)
            total += reader(room, engine)
            continue
        prior = _RELEASED.get(cache_key)
        if prior and prior[0] == lease.id and all(_stamp(path) == mark for path, mark in prior[2].items()):
            total += prior[1]
            continue
        watch = {}
        value = reader(room, engine, watch=watch)
        _RELEASED[cache_key] = lease.id, value, watch
        total += value
    value = int(total) if known else None
    _THREADS[key] = (time.monotonic(), value)
    return value


def allocation(facts, thread: str, opener: str, writers: dict[str, str], default: int,
               door: str | None = None) -> int | None:
    """The thread's allocation: the opening letter's ``budget`` (or ``default``), plus
    each later grant; a later letter marked ``budget_sets`` sets the total instead.

    Only a thread opened by another thread has one: it is the parent a
    strand returns to. A grant counts only from a strand of that parent or
    of its ``door``, so a body cannot set its own by writing a port file.
    The mark is written by the sender now; letters already in the ledger were
    written as raises and keep adding.
    """
    if not opener.startswith("thread:"):
        return None
    from .project import cached_projection
    # Once per thread per new letter or lease (``writers`` is the leases' sender
    # table), not once per body boundary: a one-slot cache keyed on the ledger's
    # length missed at every renewal and at every other body's thread.
    parents = {opener.removeprefix("thread:"), door}
    from .ledger import LedgerView
    if isinstance(facts, LedgerView):
        from .threadviews import read
        return read(facts).allocation(thread, parents, writers, default)
    return cached_projection(facts, "allocation", (thread, opener, default, door),
                             lambda letters: _allocation(letters, thread, parents, writers, default),
                             kinds=("letter", "lease"))


def _allocation(facts, thread, parents, writers, default) -> int:
    total, first = None, True
    for letter in kind_facts(facts, "letter"):
        if letter.kind != "letter" or letter.data.get("to") != f"thread:{thread}":
            continue
        grant = letter.data.get("budget")
        from_parent = writers.get(str(letter.data.get("from"))) in parents
        if first:
            first = False
            total = int(grant) if from_parent and isinstance(grant, int) and grant > 0 else default
        elif from_parent and isinstance(grant, int) and grant > 0:
            total = int(grant) if letter.data.get("budget_sets") else total + grant
    return default if total is None else total


def budget_text(spent: int | None, allocated: int | None) -> str:
    """The status segment: ``spent 1.2M/2M``, or ``spent 1.2M`` with no allocation."""
    if spent is None:
        return ""
    return f"spent {format_tokens(spent)}" + (f"/{format_tokens(allocated)}" if allocated else "")


def door(home, opener: str) -> str:
    """The thread that hears a breach and may raise it: the opener when a body can
    run there, else the home thread. A ``for:`` naming another loom (or prose) is
    never run here, so a letter there reaches nobody (brnrd#2619)."""
    from .config import load_config
    from .router import readme_for
    thread = opener.removeprefix("thread:")
    if opener.startswith("thread:") and home.routable(thread):
        target = readme_for(home, thread)
        if not target or target == load_config(home.root).name:
            return thread
    return home.main_thread()


def body_spent(room: Path, shell: str) -> tuple[int | None, int | None]:
    """``(this body, its boot)``: the newest session's weighted total, and its first
    message's (the wake read in, before the first act). None where unknown."""
    engine = shell
    shell = harness(shell)
    if shell == "codex":
        try:
            text = (Path(room) / "port" / "body.log").read_text(errors="replace")
        except OSError:
            return None, None
        idents = re.findall(r'"type":"thread\.started","thread_id":"([0-9a-f-]+)"', text)
        path = _ROLLOUTS.get(idents[-1]) if idents else None
        return (int(_codex_total(path)), None) if path else (None, None)
    if shell != "claude":
        return None, None
    folder = claude_projects() / re.sub(r"[^A-Za-z0-9]", "-", str(Path(room).resolve() / "self"))
    try:
        session = max(folder.glob("*.jsonl"), key=lambda path: path.stat().st_mtime)
    except (ValueError, OSError):
        return None, None
    total = _claude_rows(session, engine) + sum(_claude_rows(path, engine) for path in folder.glob(f"{session.stem}/subagents/*.jsonl"))
    first = _FILES[(session, _table(engine))].first
    return int(total), None if first is None else int(first)


def over_line(thread: str, door: str, spent: int, allocated: int,
              body: int | None = None, boot: int | None = None) -> str:
    """The fact a strand past its allocation reads at the crossing and every +5% (jack ``_over``).
    Nothing is refused: the boot already spent what a refusal would save (letters 10224 and 10228)."""
    over = (spent - allocated) * 100 // allocated
    this = ("; this body " + format_tokens(body) + (f", its boot {format_tokens(boot)}" if boot else "")) if body else ""
    return (f"budget: thread {thread} is over its allocation by {format_tokens(spent - allocated)} "
            f"({format_tokens(spent)} of {format_tokens(allocated)}, +{over}%){this}. "
            f"thread:{door} has the notice and sets the new total; you go on.")


def over_notice(thread: str, spent: int, allocated: int, boot: int | None) -> tuple[str, str]:
    """The opener's notice at the crossing: what and how a new total is sized, then the act."""
    size = ""
    if boot:
        boots = max(allocated // boot, 1)
        size = (f" A boot there costs about {format_tokens(boot)}: the current total "
                f"{format_tokens(allocated)} is about {boots} boot{'s' * (boots != 1)}.")
    return (f"thread {thread} is over its allocation by {format_tokens(spent - allocated)} "
            f"({format_tokens(spent)} of {format_tokens(allocated)}).{size} "
            "Read what it spent against what came back.",
            f'set the new total with `send --to thread:{thread} --budget <total>` '
            f"(now {format_tokens(allocated)}), or settle it")
