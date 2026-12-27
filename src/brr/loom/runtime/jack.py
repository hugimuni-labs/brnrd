"""The jack speaks the hook protocol and fails open."""

from __future__ import annotations

import fcntl
import json
import math
import os
import re
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

from brr.pause import read_paused_record

from .home import atomic_write, home_of_room, mint
from .pausing import describe
from .waits import GRAMMAR
from .port import CLOCK, Boundary, PortError, answered, clock, parse_boundary
from .providers import harness

_HEADER_LINE = re.compile(rf"<!-- port (\S+) gen (\d+)(?: · {CLOCK})? · owed([^>]*)-->")
_ITEM_LINE = re.compile(r"^- (\S+) · from \S+ · reply \S+")
from . import tooltrace


def _boundary_text(room: Path) -> str:
    path = room / "port" / "in" / "boundary.md"
    if not path.is_file():
        return ""
    return path.read_text()


_STATE_HELD = threading.local()


#: How long a writer waits for the room's jack-state lock before skipping its write.
STATE_LOCK_WAIT = 5.0


@contextmanager
def _state_lock(room: Path, timeout: float | None = None):
    """Serialize jack-state read/modify/write across hooks and threads.

    Reentrant per thread. Yields True when the lock is held, False when it could
    not be had within the deadline: a writer must then skip rather than replace
    the file without the lock, so two writers can never interleave snapshots.
    Readers use ``_state`` without a lock; the file is replaced atomically."""
    key = str(Path(room))
    held = getattr(_STATE_HELD, "depth", None)
    if held is None:
        held = _STATE_HELD.depth = {}
    if held.get(key):
        held[key] += 1
        try:
            yield True
        finally:
            held[key] -= 1
        return
    wait = STATE_LOCK_WAIT if timeout is None else timeout
    handle = None
    try:
        lock_path = Path(room) / "port" / "jack-state.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a")
    except OSError:
        handle = None
    locked = False
    if handle is not None:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.01)
            except OSError:
                break
    if not locked:
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass
        yield False
        return
    held[key] = 1
    try:
        yield True
    finally:
        held.pop(key, None)
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            handle.close()
        except OSError:
            pass


def _state(room: Path) -> dict:
    """Read jack-state without creating a lock or touching the port directory."""
    path = room / "port" / "jack-state.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text())


def _set_state(room: Path, **updates) -> None:
    path = room / "port" / "jack-state.json"
    with _state_lock(room) as locked:
        if not locked:
            return
        state = _state(room)
        state.update(updates)
        atomic_write(path, json.dumps(state) + "\n")


# How long one stop hook may run: long enough to sleep through an exhausted
# five-hour window instead of leaving. The body's adapter pins the hook
# timeout from the same number, in BRNRD_STOP_TIMEOUT.
PARK = 6 * 3600.0
MARGIN = 90.0
#: Written by the loom into a held body's port when more bodies are live than
#: ``max_held`` allows; the stop hook then lets the body leave.
DISPLACED = "displaced"


def _cache_access(stdin_text: str) -> str:
    """Claude reports the effective TTL, including settings/credit overrides.

    Authentication alone cannot tell whether a subscription is using paid
    credits. Read the CLI's own cache-write buckets rather than guessing.
    """
    if harness(os.environ.get('BRNRD_BODY_SHELL') or '') != 'claude':
        return ''
    try:
        path = Path(json.loads(stdin_text)['transcript_path'])
        with path.open('rb') as handle:
            handle.seek(max(path.stat().st_size - 200_000, 0))
            lines = handle.read().decode(errors='replace').splitlines()
        for line in reversed(lines):
            try:
                creation = json.loads(line)['message']['usage']['cache_creation']
                if creation.get('ephemeral_5m_input_tokens', 0) > 0:
                    return '5m'
                if creation.get('ephemeral_1h_input_tokens', 0) > 0:
                    return '1h'
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return ''


def _wait(room: Path, stdin_text: str = '') -> float | None:
    path = room / "port" / "wait"
    if path.is_file():
        return float(path.read_text().strip())
    from .adapters import resolve
    shell = os.environ.get("BRNRD_BODY_SHELL")
    if not shell:
        return None
    try:
        # Absent file: the shell declares no lifetime. A home may override.
        lifetime = float((resolve(home_of_room(room), shell) / "cache").read_text().strip())
    except (OSError, ValueError, OverflowError):
        return None
    if shell == "claude" and _cache_access(stdin_text) == "5m":
        lifetime = 300.0
    # A lifetime too short to leave the safety margin cannot buy a hold.
    return lifetime - 300 if math.isfinite(lifetime) and lifetime > 300 else None


def _stop_timeout() -> float:
    return float(os.environ.get("BRNRD_STOP_TIMEOUT") or PARK + 60)


_AGE = re.compile(r" \d+[smhd](?= ·|$)")


def _ageless(line: str) -> str:
    """A thread line without its ages: an hour passing on an idle child or a PR's push is not news."""
    return _AGE.sub("", line)


_TICK = r"(?:<1 min|\d+h \d+ min|\d+h|\d+ min)"
_BODY = re.compile(rf" \(for {_TICK}(?:, long)?\)| for {_TICK}| \(long\)| \(dip \d+ since [\d:]+Z\)"
                   r"|(?<=\()dip \d+ since [\d:]+Z; |(?<=swap) [\d.]+ of [\d.]+ \w+")
_HELD = re.compile(r"(?<=; held by )[^;]+")
_SIZE = re.compile(r" \d+ MB(?: \(\d+\))?$")


def _steady(line: str) -> str:
    """A ``body:`` line without its counters: a minute passing, a dip counted or swap
    moving is not news; a degraded state entered, or its kind changing, is. Who holds the
    memory is kept by name, in one order: sizes that pass each other are no news either."""
    return _HELD.sub(lambda held: ", ".join(sorted(_SIZE.sub("", name) for name in held[0].split(", "))),
                     _BODY.sub("", line))


PRICE = "<!-- rest price: "
_LAPSE = re.compile(r" [\d.]+%(?: at \S+ [\d:]+Z)?")


def _said_key(line: str) -> str:
    """What makes a boundary line news. Ages, ticking counters and a gauge's percent and reset
    clock are not: a rolling window's reset moves every minute it stands unused."""
    if line.startswith(("opened: ", "asks: ")):
        return _ageless(line)
    if line.startswith("body: "):
        return _steady(line)
    if line.startswith(("held next: ", PRICE)):
        return _LAPSE.sub("", line)
    return line


_ASK_HEADS = ("  unsettled asks carried by the letter this person replied to:",
              "  recent open asks raised to this person")
_ASK_AGE = re.compile(r' · (?:raised \S+ ago|\S+)(?= · ")')


def _asks_once(unit: list[str], seen: dict[str, str]) -> list[str]:
    """A letter's unit with each ask block an earlier letter already showed cut to one line.

    The key is the block without its ages; ``seen`` maps it to the letter it was shown with."""
    ident = _ITEM_LINE.match(unit[0]).group(1)
    out, i = [unit[0]], 1
    while i < len(unit):
        j = i + 1
        if unit[i].startswith(_ASK_HEADS):
            while j < len(unit) and unit[j].startswith("    "):
                j += 1
            key = _ASK_AGE.sub("", "\n".join(unit[i:j]))
            if key in seen:
                line = f"  open asks: unchanged since {seen[key]}"
                out.extend([] if line in out else [line])
                i = j
                continue
            seen[key] = ident
        out.extend(unit[i:j])
        i = j
    return out


GONE_WIDTH = 100


def _gone_label(key: str) -> str:
    """What a row that left is called: enough of its first line to know which one, never the row again.

    A goal row is one line of a thousand characters; said whole when it arrived, it was said whole a
    second time on leaving (seen 2026-12-27 01:40Z: three goals, twice).
    """
    line = key.split("\n")[0]
    return line if len(line) <= GONE_WIDTH else line[:GONE_WIDTH].rstrip() + "…"


def _slot(key: str) -> str:
    """The place a line holds: a line that changed in place (``body:``, ``asks:``,
    one ``opened:`` thread, the session pace) is said anew, never also as gone."""
    if key.startswith(("opened: ", "waiting: ")):
        return " ".join(key.split()[:2])
    # ``session pace:`` is two words. The first does not end in a colon, so a changed
    # sentence would otherwise be said as new and again as gone.
    if key.startswith("session pace:"):
        return "session pace:"
    # ``5h claude:`` likewise: one line per engine, said anew when a number moves.
    if key.startswith("5h "):
        return " ".join(key.split()[:2])
    head = key.split(" ", 1)[0]
    return head if head.endswith((":", "?")) else key


def _news(text: str, state: dict, plan_changed: bool, *,
          letters_only: bool = False) -> tuple[str, list[str], list[str], dict[str, str]]:
    """The boundary minus what an earlier boundary already said: (news, said, told, asks).

    The wake shows everything; a post shows a line only when it is new, the
    status line only when the plan moved, and an owed letter only the first
    time. A live boundary that repeated 54 rows and every owed letter cost
    ~1.7k tokens a call (wake-vision). The port header names the letters
    shown here; one ``owed:`` line names the ones still owed from before.
    """
    header = _HEADER_LINE.search(text)
    asks = dict(state.get("asks_said") or {})
    if header is None:
        return "", [], [], asks
    before = set(state.get("said", []))
    said: list[str] = []
    units: list[list[str]] = []
    for line in text[header.end():].splitlines():
        if line.startswith("  ") and units:
            units[-1].append(line)
        elif line.startswith(PRICE):
            # Only a stop says it (``_stop_footer``); once said it stays said until it changes.
            said.extend({_said_key(line)} & before)
        elif line.startswith(("first-word: ", "next wake: ", "runs: ")):
            continue
        elif line.strip() and line != "owed:":
            units.append([line])
    known = set(state.get("told", []))
    told: list[str] = []
    body: list[str] = []
    letters: list[str] = []
    skipped: list[str] = []
    for unit in units:
        # Past its allocation the warning has its own pace (``_over``), so it is never said nor gone.
        if unit[0].startswith("budget: "):
            continue
        item = _ITEM_LINE.match(unit[0])
        if item:
            told.append(item.group(1))
            if item.group(1) in known:
                skipped.append(item.group(1))
            else:
                letters.extend(_asks_once(unit, asks))
            continue
        if letters_only:
            continue
        status = unit[0].startswith("status:")
        key = ("status: · plan " + unit[0].partition(" · plan ")[2] if status
               else _said_key(unit[0]) if unit[0].startswith(("opened: ", "asks: "))
               else _said_key("\n".join(unit)))
        said.append(key)
        if (plan_changed if status else key not in before):
            body.extend(unit)
    # A row that left (a child settled, a line cleared) is news too; the status line moves, it never leaves.
    # A thread line that changed is said anew, not gone: its slot (``opened: <thread>``, ``idle:``) is still here.
    slots = {_slot(key) for key in said}
    footer_prefixes = ("wakes at: ", "held next: ")
    body.extend("gone: " + _gone_label(key) for key in state.get("said", [])
                if not letters_only and key not in said and _slot(key) not in slots
                and not key.startswith(("status:", PRICE, *footer_prefixes)))
    if not body and not letters:
        return "", said, told, asks
    shown = [item.group(1) for line in letters if (item := _ITEM_LINE.match(line))]
    owed = (["owed: " + " ".join(skipped) + " (shown before)"] if skipped and not letters_only else []) \
        + (["owed:"] if letters else [])
    head = f"<!-- port {header.group(1)} gen {header.group(2)} · {clock()} · owed {' '.join(shown)} -->"
    footer = []
    if not letters_only:
        # A status line at the foot shows only when its text changed since it was last shown.
        footer = [line for line in body if line.startswith(footer_prefixes)]
        body = [line for line in body if not line.startswith(footer_prefixes)]
    return "\n".join([head, *body, *owed, *letters, *footer, ""]), said, told, asks


def attend_letters(room: Path) -> str:
    """The letter portion of a post, with the same shown receipt and state."""
    state = _state(room)
    if state.get("reincarnated"):
        return ""
    text = _boundary_text(room)
    parsed = parse_boundary(text)
    known = set(state.get("told", []))
    unshown = {letter.id for letter in parsed.letters if not letter.compact} - known
    if not unshown:
        return ""
    known.update(set(parsed.ids) - unshown | answered(room))
    news, _, _, asks = _news(text, {"told": known, "asks_said": state.get("asks_said")}, False, letters_only=True)
    if news:
        shown = parse_boundary(news)
        _shown(room, shown, _boundary_reading(room, "attend"), shown.ids)
        _set_state(room, told=sorted(set(state.get("told", [])) | set(shown.ids)), asks_said=asks)
        news = _with(news, _kits_in_letters(room, news))
    return news


def _stop_news(room: Path, text: str, parsed: Boundary, dropped: str | None = None) -> str:
    """What a stop shows: the boundary minus what the wake or a call already said.

    A stop that blocked, a letter that woke a held body and a keepalive each
    repeated the whole boundary (~3 KB with 13 thread rows) though the body
    had read all of it; across held strands that was most of the jack's
    spend. A body that has seen no boundary yet still gets it whole. Letters
    already shown come back as their ids on one ``owed:`` line.
    """
    # Letters a dropped post carried come first, whole, whatever path this stop took.
    dropped = _undelivered(room, "", final=True) if dropped is None else dropped
    state = _state(room)
    if "said" not in state:
        return dropped + "".join(line for line in text.splitlines(keepends=True)
                                 if not line.startswith(PRICE))
    plan = next((line.partition(" · plan ")[2] for line in text.splitlines()
                 if line.startswith("status:")), "")
    news, said, told, asks = _news(text, state, plan != state.get("plan", ""))
    _set_state(room, said=said, told=told, plan=plan, asks_said=asks)
    header = _HEADER_LINE.search(text)
    if not news and parsed.ids and header:
        news = (f"<!-- port {header.group(1)} gen {header.group(2)} · {clock()} · owed  -->\n"
                f"owed: {' '.join(parsed.ids)} (shown before)\n")
    return dropped + news


def _displayed_ids(text: str) -> list[str]:
    header = _HEADER_LINE.search(text)
    return header.group(3).split() if header else []


def _boundary_reading(room: Path, event: str, **updates) -> dict:
    now = time.time()
    tick = time.monotonic()
    previous = None if event == "wake" else _state(room).get("reading_tick")
    _set_state(room, reading_tick=tick, **updates)
    return {"event": event, "at": now,
            "previous_gap": tick - previous if previous is not None and previous <= tick else None}


def _shown(room: Path, parsed: Boundary, boundary: dict, displayed: list[str]) -> None:
    # A molted body receipts nothing: its carry letter is the successor's wake, and a
    # shown fact from the author leaves the thread with no debt to start a body on.
    if _state(room).get("reincarnated"):
        return
    if not parsed.strand:
        raise ValueError("boundary names owed letters and no strand")
    # A receipt that shows nothing and names no letter this gen has not receipted says
    # nothing new. Written at every tool call of a body owing one letter, it was 23% of
    # a week's ledger and made every live body's boundary render again (cpu-shown).
    state = _state(room).get("receipted") or {}
    receipted = set(state.get("ids") or ()) if state.get("gen") == parsed.gen else set()
    if not displayed and receipted.issuperset(parsed.ids):
        return
    stem = mint(5)
    ids = " ".join(parsed.ids)
    timing = f"boundary: {json.dumps(dict(boundary, displayed=displayed))}\n" if displayed else ""
    text = (
        "---\n"
        "kind: shown\n"
        f"id: {parsed.strand}/{stem}\n"
        f"strand: {parsed.strand}\n"
        f"gen: {parsed.gen}\n"
        f"ids: {ids}\n"
        f"{timing}"
        "---\n"
    )
    atomic_write(room / "port" / "out" / f"{stem}.md", text)
    unread = set(_state(room).get("unread") or ()) | set(displayed)
    _set_state(room, receipted={"gen": parsed.gen, "ids": sorted(receipted.union(parsed.ids))},
               unread=sorted(unread))


def _read(room: Path) -> None:
    """The body's first call after a boundary displayed letters: it has read them.

    One receipt per display, written at the next pre. The loom turns it into the
    ``read`` step, which is when a person's chat starts showing typing (Arseni's
    12620: eyes when the letter is shown, typing when the body reads it).
    """
    state = _state(room)
    unread = state.get("unread") or []
    if not unread or state.get("reincarnated"):
        return
    try:
        parsed = parse_boundary(_boundary_text(room))
    except PortError:
        return
    if not parsed.strand:
        return
    stem = mint(5)
    atomic_write(room / "port" / "out" / f"{stem}.md", (
        "---\nkind: shown\n"
        f"id: {parsed.strand}/{stem}\nstrand: {parsed.strand}\ngen: {parsed.gen}\n"
        f"ids: {' '.join(unread)}\nread: {' '.join(unread)}\n---\n"))
    _set_state(room, unread=[])


LEFT_EVERY = 60.0


def _left(room: Path, fresh: bool) -> str:
    """``left in room:`` from ``reap.left`` on this room only, or nothing when it is clean.

    It reads the ledger and fetches, so a post reuses a read younger than
    ``LEFT_EVERY``; a stop reads again. A failure is logged and shows nothing:
    a broken check must not hold every stop.
    """
    state = _state(room)
    if fresh or time.time() - float(state.get("left_at") or 0) >= LEFT_EVERY:
        from .reap import left
        try:
            lines = left(home_of_room(room), room.name)
        except Exception:
            try:
                with (room / "port" / "left-errors.log").open("a") as handle:
                    handle.write(traceback.format_exc())
            except OSError:
                pass
            lines = []
        _set_state(room, left=lines, left_at=time.time())
    else:
        lines = list(state.get("left") or ())
    return "".join(["left in room: only this room holds these; the stop waits until each is cleared\n",
                    *(f"- {line}\n" for line in lines)]) if lines else ""


def _session_miss(room: Path, parsed: Boundary) -> str:
    """Processes still running in this body's session, or nothing when it is clean.

    The body is the live pid recorded at ``body.started`` for this boundary's
    strand and gen (proven by ``lstart`` and the room's ``.body`` lock). Jobs
    and senses run in their own sessions, so they are not
    listed. A failed check returns nothing: a broken check never holds every stop.
    """
    if not (parsed.strand and parsed.gen):
        return ""
    from .running import section
    return section(room, parsed.strand, parsed.gen)


def _streamed(room: Path, state: dict) -> str:
    """The stream lines this body has not seen (``stream.unread``), marked as seen."""
    from .stream import unread
    try:
        lines, mark = unread(room, state.get("stream") or {})
    except OSError:
        return ""
    if not lines:
        return ""
    _set_state(room, stream=mark)
    return "stream:\n" + "\n".join(lines)


def _clocked(text: str) -> str:
    header = _HEADER_LINE.match(text)
    if header:
        fresh = re.sub(rf"(?: · {CLOCK})? · owed", f" · {clock()} · owed", header.group())
        return fresh + text[header.end():]
    return f"now: {clock()}\n" + text


def _json(payload: dict) -> str:
    if isinstance(payload.get("reason"), str):
        payload["reason"] = _clocked(payload["reason"])
    hook = payload.get("hookSpecificOutput", {})
    if isinstance(hook.get("additionalContext"), str):
        hook["additionalContext"] = _clocked(hook["additionalContext"])
    return json.dumps(payload, separators=(",", ":")) + "\n"


def _hand() -> bool:
    return os.environ.get("BRNRD_BODY_JACK") == "hand"


def _harness_stop(stdin_text: str) -> bool:
    """This Stop belongs to a harness that turns a block into a model turn.

    Claude, Codex and Grok send ``stop_hook_active`` on Stop: false on the
    first stop, true after a block continued the turn. A quiet deadline must
    not answer with a block. That would be inference with nothing new to say.
    A payload without the key is the fake body and the older tests, which
    still take the keepalive block.
    """
    try:
        payload = json.loads(stdin_text or "{}")
    except ValueError:
        return False
    return isinstance(payload, dict) and "stop_hook_active" in payload


def _rest_recorded(room: Path, parsed: Boundary) -> bool:
    """This generation has an explicit rest on record.

    ``rest --why`` writes a ``rest.why`` fact. The room copy of that reason
    is cleared on the next tool call, and the boundary line ``held next:
    rest`` is only the prompt to record one. Neither is the record.
    """
    if not parsed.strand or not parsed.gen:
        return False
    said = _state(room).get("rest_reason") or {}
    if said.get("gen") == parsed.gen and said.get("why"):
        return True
    from .ledger import read_kinds
    for fact in read_kinds(home_of_room(room), ("rest.why",)):
        data = fact.data or {}
        if data.get("strand") == parsed.strand and data.get("gen") == parsed.gen:
            return True
    return False


def _block(room: Path, text: str, parsed: Boundary, *, cap: bool = True) -> str:
    count = int(_state(room).get("stop_blocks") or 0)
    if cap and _hand() and count >= 3:
        return ""
    boundary = _boundary_reading(room, "stop")
    if parsed.ids and text:
        _shown(room, parsed, boundary, _displayed_ids(text))
    _working(room, stop_blocks=count + 1)
    return _json({"decision": "block", "reason": _with(text, _kits_in_letters(room, text))})


def _working(room: Path, **state) -> None:
    """A stop that blocks gives the body work: it is no longer held, dry or displaced."""
    _set_state(room, held_at=None, dry=None, rest_reason=None, **state)
    (room / "port" / DISPLACED).unlink(missing_ok=True)


def _order(room: Path) -> str:
    """The loom's word on a dry hold, from a person's wake: ``release`` takes
    the turn now, whatever the fuel; ``end`` lets this body go, so the next
    gen starts on another."""
    path = room / "port" / "in" / "hold"
    return path.read_text().strip() if path.is_file() else ""


def _boundary_line(text: str, prefix: str) -> str:
    return next((line.removeprefix(prefix) for line in text.splitlines()
                 if line.startswith(prefix)), "")


def _stop_footer(room: Path, text: str, *, resting: bool) -> str:
    """The held move and the price of resting, each only when it changed since this
    session last showed it (at the wake, after a call or at a stop): ``said`` in the state."""
    move = _boundary_line(text, "held next: ")
    if not move:
        return ""
    said = _state(room).get("said") or []
    price = _boundary_line(text, PRICE).removesuffix(" -->")
    lines, keys = [], []
    if (key := _said_key(f"{PRICE}{price} -->")) not in said and resting and price and move != f"rest costs {price}":
        lines.append(f"rest price: {price}")
        keys.append(key)
    if (key := _said_key(f"held next: {move}")) not in said:
        lines.append(f"{move} · before resting, name what you and the person need most now and what its route waits on"
                     if move.startswith("rest costs ") or " · rest costs " in move else
                     f"keep going on what you and the person need most now, not on what is next · top held: {move}")
        keys.append(key)
    if keys:
        _set_state(room, said=[*said, *keys])
    return "\n".join(lines)


def _poll(room: Path, stdin_text: str = '', *, ceiling: float | None = None) -> str:
    from .usage import dry_until_for
    home = home_of_room(room)
    shell = os.environ.get("BRNRD_BODY_SHELL")
    begun = time.monotonic()
    # Leave before the shell kills this hook: a killed hook ends the body.
    if ceiling is None:
        ceiling = begun + max(_stop_timeout() - MARGIN, 0.0)
    wait = _wait(room, stdin_text)
    deadline = ceiling if wait is None else min(begun + wait, ceiling)
    parked = released = rested = False
    # Held since the first stop with nothing to do; a keepalive turn keeps the
    # mark, real work clears it. The loom displaces the longest held first.
    if not _state(room).get("held_at"):
        _set_state(room, held_at=time.time())
    # One ledger read. A rest recorded while this hook sleeps cannot be this
    # body's: the model is not running. A letter still wins, below.
    recorded = _harness_stop(stdin_text) and _rest_recorded(
        room, parse_boundary(_boundary_text(room)))
    # A post the engine dropped carried letters the body never read: a stop shows them, once.
    # The turn is over: an entry the scroll still leaves undecided is resolved as dropped here.
    dropped = _undelivered(room, stdin_text, final=True)
    # A parked hook must not keep the ledger view in memory while it sleeps.
    from .ledger import release_reader
    release_reader(home_of_room(room))
    while True:
        if shell in {"claude", "codex"} and _wait_outage(room, ceiling) == "end":
            return ""
        order = _order(room)
        if _state(room).get("reincarnated") or order == "end":
            return ""
        if order == "release" and not released:
            # One release for this hold; the next dry stop sleeps again.
            (room / "port" / "in" / "hold").unlink(missing_ok=True)
            released = True
        text = _boundary_text(room)
        parsed = parse_boundary(text)
        if parsed.settled is not None:
            return ""
        if shell and not _hand() and not released:
            until = dry_until_for(home, shell, on_key=os.environ.get("BRNRD_TANK") == "key")
            if until is not None or parked and _refilling(home, shell):
                # Out of fuel: sleep in the hook, letters wait. A turn now
                # would fail, and leaving loses the conversation. A refill
                # past this hook's lifetime is the loom's to wait for.
                if until is not None and time.monotonic() + until - time.time() > ceiling:
                    return ""
                if not parked:
                    # The loom reads this: a live body held dry tells the person.
                    _set_state(room, dry=time.time())
                parked = True
                time.sleep(1.0)
                continue
            if parked:
                # The cache went cold while parked; a keepalive would pay a
                # full rewrite for nothing. Hold on letters until the ceiling.
                parked = False
                _set_state(room, dry=None)
                deadline = ceiling
        done = answered(room) if parsed.ids else set()
        if dropped and set(parsed.ids) - done:
            news = _stop_news(room, text, parsed, dropped)
            note = _in_flight_note(room)
            return _block(room, "\n\n".join(filter(None, (news.rstrip(), note))), parsed)
        if (set(parsed.ids) - done if _hand() else
                any(not letter.compact and letter.id not in done for letter in parsed.letters)):
            news = _stop_news(room, text, parsed)
            note = _in_flight_note(room)
            return _block(room, "\n\n".join(filter(None, (news.rstrip(), note))), parsed)
        # A run ending wins the hold, as a letter does; while runs are still
        # going the stop keeps holding up to its deadline (see below).
        ended_runs, running_runs = _soft(room, _runs_pending, room, default=(0, 0))
        if ended_runs:
            return _block(room, "", parsed, cap=False)
        if recorded and not running_runs:
            if not rested:
                _soft(room, _rested, room, 0)
            # Explicit rest, and nothing owed on this boundary. Leave. An idle
            # card is not a reason to start a turn on the way out.
            return ""
        if (room / "port" / DISPLACED).exists():
            # Over the loom's max_held: leave warm memory for a body with work.
            # The next letter to this thread starts a fresh one.
            return ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if running_runs:
                # The hook deadline ends the turn; the loom wakes a fresh body
                # when a run ends (runs.observe writes the notice).
                return ""
            if _hand():
                return ""
            # A harness with nothing new stays in this hook, idle card or not.
            # A block here would be a model turn with nothing to say. Empty
            # before the ceiling would end the session, which is rest's job,
            # already returned above. The ceiling is the resource limit.
            # The fake body sends no stop_hook_active, so it still blocks.
            if _harness_stop(stdin_text):
                if time.monotonic() >= ceiling:
                    return ""
                deadline = ceiling
                continue
            idle = _idle(room, home, shell)
            # First quiet stop: hold again by blocking. The shell ends a hook
            # that outlives its timeout. With no cache lifetime this is the ceiling.
            news = _stop_news(room, text, parsed)
            wakes = _boundary_line(text, "wakes at: ") or "the next letter"
            rest = "\n".join(filter(None, (rest_reason(_state(room), parsed.gen), f"wakes at: {wakes}"))) + "\n"
            extra = _unease(room)
            reason = idle(rest + news, extra) if idle else (
                rest + news + (extra + "\n" if extra else ""))
            _boundary_reading(room, "stop")
            return _json({"decision": "block", "reason": reason})
        if not rested:
            rested = True
            _soft(room, _rested, room, running_runs)
        time.sleep(min(0.2, remaining))


def _rested(room: Path, running: int) -> None:
    """This stop ends the turn: one ``cue.shown`` fact with no cue in it, and the fuel there was."""
    _set_state(room, rested_gen=parse_boundary(_boundary_text(room)).gen)  # A body woken warm is not a fresh one.
    _record_cues(room, "rest", [], running)


def _record_cues(room: Path, event: str, found: list[str], running: int = 0) -> None:
    """What this output asked of the body, counted for the gauge (cuelog.py). The body never sees it."""
    header = _HEADER_LINE.search(_boundary_text(room))
    if header is None:
        return
    from .cuelog import record
    record(room, event, found, strand=header.group(1), gen=int(header.group(2)),
           shell=os.environ.get("BRNRD_BODY_SHELL") or "", runs=running)


def _count_cues(room: Path, event: str, out: str) -> None:
    """The cues in one finished hook output."""
    if not out and event != "start":
        return
    from .cuelog import HELD, asks, wake_asks
    if event == "start":
        wake = room / "port" / "received.md"
        if wake.is_file() and (found := wake_asks(wake.read_text(encoding="utf-8"))):
            _record_cues(room, "wake", found)
    if not out:
        return
    text = out
    if out.startswith("{"):
        payload = json.loads(out)
        hook = payload.get("hookSpecificOutput") or {}
        text = payload.get("reason") or hook.get("additionalContext") or hook.get("permissionDecisionReason") or ""
    if found := asks(text, pre=event == "pre"):
        _record_cues(room, "woke" if event == "stop" and not HELD.search(text) else event, found)


def _unease(room: Path) -> str:
    """The one unease line, counted as shown. No mark: each keepalive counts.

    A missing file says nothing. A quiet-face render counts by its fact instead.
    """
    try:
        from . import idle
        return idle.present_unease(room)
    except Exception:
        try:
            with (room / "port" / "idle-errors.log").open("a") as handle:
                handle.write(traceback.format_exc())
        except OSError:
            pass
        return ""


def _idle(room: Path, home, shell: str | None):
    """The keepalive's idle block, when the loom wrote one and an engine is inside its share.

    The room's own gauge is the first word, read against this shell's initiative
    share. A ``fuel readings:`` line shows that another engine is
    inside its own share, so the inbox still moves when this shell is behind.
    A failed read says nothing: the keepalive then says what it said before.
    """
    path = room / "port" / "in" / "idle.md"
    if not shell or _hand() or not path.is_file():
        return None
    from . import idle
    from .usage import reading
    try:
        lines = "\n".join(
            "fuel readings:" + line.removeprefix("fuel to burn:")
            if line.startswith("fuel to burn:") else line
            for line in path.read_text().split("\n")
        )
        value = reading(home, shell)
        share = idle.share_for(home, shell)
        fuel = next((line.removeprefix("fuel readings:").strip()
                     for line in lines.splitlines() if line.startswith("fuel readings:")), "")
        ahead = idle.ahead(value, share=share)
        if not lines.strip() or not (ahead or fuel):
            return None
        if idle.is_goal_block(lines):
            return lambda news, extra: news + idle.close_block(lines, extra)
        pace_text = None if ahead else fuel
        return lambda news, extra: idle.close_block(
            idle.keepalive(lines, value, news, pace_text=pace_text, share=share), extra)
    except Exception:
        try:
            with (room / "port" / "idle-errors.log").open("a") as handle:
                handle.write(traceback.format_exc())
        except OSError:
            pass
        return None


def _refilling(home, shell: str) -> bool:
    """Parked, and the gauge has no fresh reading yet: keep waiting."""
    from .usage import reading
    return reading(home, shell) is None


_TAINT_TOOLS = {"WebFetch", "WebSearch"}


def _note_tool(room: Path, stdin_text: str) -> None:
    """A web tool taints. Read and Bash do not. A failed write raises.

    Bash can reach anything. Tainting every shell call would taint every
    strand, which is the same as having no labels. The sandbox owns that
    reach. The failure is logged by ``run``; a non-empty jack error log
    taints the strand, so the label fails closed while the work stays open.
    """
    if not stdin_text or not stdin_text.strip():
        return
    try:
        payload = json.loads(stdin_text)
    except json.JSONDecodeError:
        return
    if not isinstance(payload, dict):
        return
    tool = payload.get("tool_name")
    if tool not in _TAINT_TOOLS:
        return
    stem = mint(5)
    atomic_write(
        room / "port" / "out" / f"taint-{stem}.json",
        json.dumps({"tool": tool}, separators=(",", ":")) + "\n",
    )


def _soft(room: Path, fn, *args, default=None):
    """A reincarnation step that fails says nothing: logged apart, since jack-errors.log
    taints the strand, and a broken tally must not end a held body."""
    try:
        return fn(*args)
    except Exception:
        try:
            with (room / "port" / "reincarnate-errors.log").open("a") as handle:
                handle.write(traceback.format_exc())
        except OSError:
            pass
        return default


def _turn(room: Path, stdin_text: str) -> None:
    """At a stop: what the turn that ends here left behind for the README, and the context's size."""
    from . import reincarnate
    state = _state(room)
    if not state.get("turn_open"):
        return
    heads = reincarnate.heads(room)
    did = reincarnate.acts(room, float(state.get("turn_at") or 0))
    _, now = reincarnate.contexts(stdin_text, 0)
    if not now and os.environ.get("BRNRD_BODY_SHELL") == "opencode":
        # OpenCode has no JSONL transcript at transcript_path; its room DB
        # session_message carries the last assistant message's input+cache-read.
        try:
            from brr.opencode_body import context_tokens
            now = context_tokens(room)
        except Exception:  # noqa: BLE001 - a missing DB leaves the context at 0
            now = 0
    # Acts since the README last changed that change what it says (reincarnate.acts).
    readme = reincarnate.readme_hash(room, os.environ.get("BRNRD_THREAD") or "")
    if readme != state.get("readme_seen"):
        # Rewritten this turn: only the acts written after it are left behind.
        thread = os.environ.get("BRNRD_THREAD") or ""
        did, kept = reincarnate.acts(room, reincarnate.readme_mtime(room, thread)), []
    else:
        kept = state.get("readme_acts") or []
    unread = [*kept, *(x for x in did if x not in kept)]
    _set_state(room, heads=heads, context=now or state.get("context") or 0,
               turn_open=False, readme_seen=readme, readme_acts=unread)


def _people(room: Path, parsed: Boundary, at: str) -> str:
    """The people lines (people.py): tallied at every boundary, said at a post only when a
    person or their page date is new, and carried by a stop block that blocks anyway.
    It never blocks a stop by itself: the body decides whether something happened."""
    from . import people
    state = _state(room)
    from .home import home_of_room
    repo = home_of_room(room).root / "self"
    lines, key, kept = people.tally(room / "self", parsed, state.get("people") or {},
                                    names_repo=repo if (repo / ".git").exists() else None)
    news = key != state.get("people_said")
    _set_state(room, people=kept, **({"people_said": key} if at == "post" else {}))
    if at == "stop" or (at == "post" and news):
        return "\n".join(lines)
    return ""


def _transcript_path(stdin_text: str) -> str:
    try:
        return str(json.loads(stdin_text).get("transcript_path") or "")
    except (ValueError, AttributeError, TypeError):
        return ""


def _tool_use_id(stdin_text: str) -> str:
    try:
        return str(json.loads(stdin_text).get("tool_use_id") or "")
    except (ValueError, AttributeError, TypeError):
        return ""


def _pending(room: Path, stdin_text: str, letters: list[str], runs: list[str] = ()) -> None:
    """Letters and run results a post showed wait for the scroll to say the body got them.

    The engine can cancel a post hook after it ran (seen-marks item 3: a
    ``hook_cancelled PostToolUseFailure``); its letters never reached the
    body, and the next post said ``owed … (shown before)``. With no scroll to
    read (an engine whose transcript rows this reader does not parse, or a post
    with no transcript path), what a post showed counts as seen, as before. Run
    results work the same way: a dropped post never writes ``delivered``.
    """
    tool, path = _tool_use_id(stdin_text), _transcript_path(stdin_text)
    if not (tool and path and (letters or runs)) or not _reads_rows():
        return
    with _state_lock(room) as locked:
        if not locked:
            return
        pending = list(_state(room).get("pending") or [])
        entry = {"tool": tool, "transcript": path, "letters": letters}
        if runs:
            entry["runs"] = list(runs)
        pending.append(entry)
        _set_state(room, pending=pending[-PENDING_KEPT:])


# Calls whose post showed letters and that the scroll has not yet settled.
PENDING_KEPT = 8


def _runs_context(room: Path):
    """(home, thread, strand, gen) for this hook's room, or None outside a home."""
    try:
        home = home_of_room(room)
    except ValueError:
        return None
    thread = os.environ.get("BRNRD_THREAD") or ""
    if not thread:
        try:
            for line in _boundary_text(room).splitlines():
                if line.startswith("status: thread "):
                    thread = line.split()[2]
                    break
        except OSError:
            pass
    try:
        gen = parse_boundary(_boundary_text(room)).gen or 0
    except Exception:  # noqa: BLE001 - a broken boundary never costs a run report
        gen = 0
    return home, thread, room.name, gen


def _runs_blocked(room: Path) -> set[str]:
    """Runs whose post or stop block is still waiting for delivery confirmation."""
    state = _state(room)
    blocked = set()
    pending = state.get("pending") or []
    if isinstance(pending, dict):
        pending = [pending]
    for entry in pending:
        blocked.update(str(rid) for rid in (entry.get("runs") or ()))
    block = state.get("run_block")
    if isinstance(block, dict):
        blocked.update(str(rid) for rid in (block.get("runs") or ()))
    return blocked


def _reason_has_content(reason: str) -> bool:
    return any(line.strip() and not line.startswith("now: ") for line in reason.splitlines())


#: Engines whose hook transcript rows this reader parses as delivery proof:
#: Claude's attachment/user/assistant rows (and the providers on it) and
#: Codex's ``response_item`` rows. An engine outside this set that sends a
#: transcript path in its own format (agy, copilot, grok, vibe, opencode) is
#: never read for proof: a shown post counts as delivered and any following
#: hook confirms a stop block, the path that already works with no transcript.
ROW_ENGINES = frozenset({"claude", "codex"})


def _reads_rows() -> bool:
    """Can this body's transcript rows be read as proof of delivery?"""
    name = os.environ.get("BRNRD_BODY_SHELL") or ""
    if not name or name == "fake":
        return True  # unset and the fake body speak Claude's rows
    return harness(name) in ROW_ENGINES


def _codex_payload(row) -> dict | None:
    """The payload of a Codex rollout row (``type: response_item``), or None."""
    if not isinstance(row, dict) or row.get("type") != "response_item":
        return None
    payload = row.get("payload")
    return payload if isinstance(payload, dict) else None


def _message_texts(payload: dict) -> list[str]:
    """The text parts of a ``response_item`` message payload, empty for any other row."""
    if not isinstance(payload, dict) or payload.get("type") != "message":
        return []
    content = payload.get("content")
    if isinstance(content, str):
        return [content]
    out = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") in {"input_text", "output_text", "text"}:
                text = part.get("text")
                if isinstance(text, str):
                    out.append(text)
    return out


def _carries_stop_block(row, expect: list[str]) -> bool:
    """Does this transcript row record the Stop block carrying every result line?"""
    if not isinstance(row, dict):
        return False

    def covers(text) -> bool:
        return isinstance(text, str) and all(line in text for line in expect)

    if row.get("type") == "attachment":
        attachment = row.get("attachment")
        if isinstance(attachment, dict) and attachment.get("type") == "hook_blocking_error" \
                and attachment.get("hookName") == "Stop":
            error = attachment.get("blockingError")
            if isinstance(error, dict):
                error = error.get("blockingError")
            if covers(error):
                return True
    if row.get("type") == "user":
        message = row.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str) and content.startswith("Stop hook feedback:") and covers(content):
            return True
        if isinstance(content, list):
            for part in content:
                if (isinstance(part, dict) and part.get("type") == "text"
                        and str(part.get("text") or "").startswith("Stop hook feedback:")
                        and covers(part.get("text"))):
                    return True
    payload = _codex_payload(row)
    if payload is not None and payload.get("role") == "user":
        # Codex records a Stop block as a user message wrapped in <hook_prompt>;
        # ordinary user text that quotes the result line is not the block.
        for text in _message_texts(payload):
            if text.lstrip().startswith("<hook_prompt") and covers(text):
                return True
    return False


#: How much new transcript after a recorded stop block is scanned for the row that carries it.
STOP_SCROLL_LIMIT = 8 * 1024 * 1024


def _stop_block_in_scroll(path: Path, start: int, expect: list[str]) -> bool:
    """Scan the scroll after ``start`` for a row that carries the Stop block's result lines."""
    try:
        with path.open("rb") as handle:
            handle.seek(max(start, 0))
            tail = b""
            read = 0
            while read < STOP_SCROLL_LIMIT:
                chunk = handle.read(min(1_048_576, STOP_SCROLL_LIMIT - read))
                if not chunk:
                    break
                read += len(chunk)
                tail += chunk
                lines = tail.split(b"\n")
                tail = lines.pop()
                for line in lines:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if _carries_stop_block(row, expect):
                        return True
            if tail.strip():
                try:
                    row = json.loads(tail.decode("utf-8", "replace"))
                except ValueError:
                    row = None
                if _carries_stop_block(row, expect):
                    return True
    except (OSError, TypeError, ValueError):
        return False
    return False


def _confirm_run_block(room: Path, event: str, stdin_text: str) -> None:
    """A block that carried run results was accepted: mark those runs delivered.

    Proof is the transcript: a row after the block's recorded offset in the same
    file (same device and inode), carrying every reported result line. A missing,
    replaced, truncated or rewritten transcript is never proof; the block is
    cleared and the result reported again. With no transcript at all (the fake
    body and the tests) any following hook is proof, as before.
    """
    state = _state(room)
    block = state.get("run_block")
    if not isinstance(block, dict):
        return
    rids = [str(rid) for rid in (block.get("runs") or [])]
    if not rids:
        _set_state(room, run_block=None)
        return
    expect = [str(line) for line in (block.get("expect") or [])]
    if not expect:
        expect = [f"run {rid} ended" for rid in rids]
    path = _transcript_path(stdin_text) or state.get("transcript") or ""
    recorded = str(block.get("transcript") or "")
    if (recorded or path) and _reads_rows():
        if not recorded or recorded != path or not Path(path).is_file():
            _set_state(room, run_block=None)
            return
        try:
            info = Path(path).stat()
        except OSError:
            _set_state(room, run_block=None)
            return
        if block.get("ino") is not None and (info.st_dev, info.st_ino) != (block.get("dev"), block.get("ino")):
            _set_state(room, run_block=None)
            return
        try:
            start = int(block.get("size") or 0)
        except (TypeError, ValueError):
            start = 0
        if info.st_size < start or not _stop_block_in_scroll(Path(path), start, expect):
            _set_state(room, run_block=None)
            return
    context = _runs_context(room)
    if context is not None:
        home, _thread, strand, gen = context
        block_gen = block.get("gen")
        if isinstance(block_gen, int) and isinstance(gen, int) and gen and block_gen and block_gen != gen:
            # A stale block from a previous generation never confirms the successor's run.
            _set_state(room, run_block=None)
            return
        from . import runs as runrail
        for rid in rids:
            meta = runrail.read_meta(home, rid)
            if meta is not None:
                runrail.mark_delivered(home, meta, "stop", strand, gen)
    _set_state(room, run_block=None)


def _confirm_pending_runs(room: Path, stdin_text: str, final: bool = False) -> None:
    """Confirm or drop run results a post showed, by the same scroll check as letters.

    Confirmed runs are marked delivered; dropped ones lose the pending claim so
    the next report shows them again; an undecided entry stays pending through
    the first stop that sees it (stamped with that stop's token) and is resolved
    as dropped at a later stop, so the run result is reported once more.
    """
    pending = _state(room).get("pending") or []
    if isinstance(pending, dict):
        pending = [pending]
    if not any(entry.get("runs") for entry in pending):
        return
    context = _runs_context(room)
    if context is None:
        return
    home, _thread, strand, gen = context
    from . import runs as runrail
    current = _tool_use_id(stdin_text)
    stop_token = int(_state(room).get("pending_stops") or 0) if final else 0
    scrolls: dict[str, list[str]] = {}
    kept: list[dict] = []
    changed = False
    for entry in pending:
        rids = [str(rid) for rid in (entry.get("runs") or [])]
        if not rids:
            kept.append(entry)
            continue
        tool, path = entry.get("tool") or "", entry.get("transcript") or ""
        if tool and tool == current:
            kept.append(entry)
            continue
        if path and _reads_rows():
            if path not in scrolls:
                try:
                    with Path(path).open("rb") as handle:
                        handle.seek(max(Path(path).stat().st_size - 400_000, 0))
                        scrolls[path] = handle.read().decode(errors="replace").splitlines()
                except (OSError, TypeError, ValueError):
                    scrolls[path] = []
            verdict = _arrived(scrolls[path], tool) if scrolls[path] else True
        else:
            verdict = True
        if verdict is None and final:
            stamped = entry
            entry, resolve = _stop_undecided(entry, stop_token)
            if not resolve:
                if entry is not stamped:
                    changed = True
                kept.append(entry)
                continue
            verdict = False
        if verdict is None:
            kept.append(entry)
            continue
        changed = True
        if verdict is True:
            for rid in rids:
                meta = runrail.read_meta(home, rid)
                if meta is not None:
                    runrail.mark_delivered(home, meta, "post", strand, gen)
        rest = {key: value for key, value in entry.items() if key != "runs"}
        if rest.get("letters"):
            kept.append(rest)
    if changed:
        _set_state(room, pending=kept[-PENDING_KEPT:] if kept else [])


def _run_report(room: Path, event: str, stdin_text: str = "") -> tuple[str, list[str], list[str]]:
    """Claim this thread's ended-undelivered runs and render them, batched.

    A run claimed by a notice is left to its letter; a run already shown and
    awaiting confirmation is not shown twice. A claim error renders too, so an
    unwritable claim folder does not silence a result. Returns (text, run ids,
    the result lines that prove delivery).
    """
    context = _runs_context(room)
    if context is None:
        return "", [], []
    home, thread, strand, gen = context
    if not thread:
        return "", [], []
    from . import runs as runrail
    blocked = _runs_blocked(room)
    claimed: list[dict] = []
    rids: list[str] = []
    for meta, res in runrail.ready(home, thread):
        try:
            if res is None:
                continue
            rid = str(meta["id"])
            if rid in blocked:
                continue
            verdict = runrail.claim_hook(home, meta, strand, gen)
            if verdict in {"new", "same", "error"}:
                claimed.append(res)
                rids.append(rid)
        except Exception:  # noqa: BLE001 - one run's I/O never loses the rest of the batch
            continue
    if not claimed:
        return "", [], []
    if event == "post" and not (_tool_use_id(stdin_text) and _transcript_path(stdin_text) and _reads_rows()):
        # No scroll to confirm delivery: a shown post counts as delivered.
        for rid in rids:
            meta = runrail.read_meta(home, rid)
            if meta is not None:
                runrail.mark_delivered(home, meta, "post", strand, gen)
    expect = [runrail.report_line(res) for res in claimed]
    return runrail.report_block(claimed), rids, expect


def _in_flight_note(room: Path) -> str:
    """The runs a stop block leaves going while a letter is owed, named.

    A stop that blocks on an owed letter returns at once so the body can answer
    it; it does not hold on a run still in flight. Naming the run here says it
    is still going and that its end will be delivered, so the body is not left
    thinking the guard ignored the run; the end reaches it at the next post or
    stop, as with any undelivered run.
    """
    try:
        context = _runs_context(room)
        if context is None:
            return ""
        home, thread, _strand, _gen = context
        if not thread:
            return ""
        from . import runs as runrail
        block = runrail.in_flight_block(runrail.in_flight(home, thread))
        if not block:
            return ""
        return block + "\n  Answer the letter first; the run's end will be delivered when it finishes."
    except Exception:  # noqa: BLE001 - a missing run record never costs the stop block
        return ""


def _runs_pending(room: Path) -> tuple[int, int]:
    """(ended and reportable now, still running) for this thread's undelivered runs."""
    context = _runs_context(room)
    if context is None:
        return 0, 0
    home, thread, strand, gen = context
    if not thread:
        return 0, 0
    from . import runs as runrail
    blocked = _runs_blocked(room)
    ended = running = 0
    for meta, res in runrail.ready(home, thread):
        if res is None:
            running += 1
            continue
        rid = str(meta["id"])
        if rid in blocked:
            continue
        claim = runrail.read_claim(home, meta)
        if claim.get("by") == "notice":
            continue
        if claim.get("by") == "hook" and (
                claim.get("strand") != strand or claim.get("gen") != gen) and runrail.claim_body_alive(home, claim):
            continue
        if runrail.claim_lock_busy(home, meta):
            # A fresh holder is deciding it: keep holding instead of returning an empty block.
            running += 1
            continue
        ended += 1
    return ended, running


def _attach_runs(room: Path, out: str, gen: int, stdin_text: str = "") -> str:
    """Append this stop's ended-run report to a block reason and mark it for confirmation."""
    try:
        payload = json.loads(out)
    except ValueError:
        return out
    if not isinstance(payload, dict) or payload.get("decision") != "block" or not isinstance(payload.get("reason"), str):
        return out
    with _state_lock(room) as locked:
        if not locked:
            return out if _reason_has_content(payload["reason"]) else ""
        text, rids, expect = _run_report(room, "stop", stdin_text)
        if not text:
            return out if _reason_has_content(payload["reason"]) else ""
        # An engine whose transcript rows this reader does not parse has no scroll
        # to prove: its next hook confirms the block, as with no transcript at all.
        path = (_transcript_path(stdin_text) or _state(room).get("transcript") or "") if _reads_rows() else ""
        try:
            info = Path(path).stat() if path else None
        except OSError:
            info = None
        _set_state(room, run_block={"runs": rids, "expect": expect, "at": time.time(), "gen": gen,
                                    "size": info.st_size if info else 0, "transcript": path,
                                    "dev": info.st_dev if info else None,
                                    "ino": info.st_ino if info else None})
    payload["reason"] = (payload["reason"].rstrip() + '\n' + text).lstrip('\n')
    return json.dumps(payload, separators=(",", ":")) + '\n'


def _letter_lines(news: str) -> list[str]:
    """The letters block of a ``_news`` text: after the bare ``owed:`` line, before the footer."""
    lines = news.splitlines()
    if "owed:" not in lines:
        return []
    block = lines[lines.index("owed:") + 1:]
    return [line for line in block if not line.startswith(("wakes at: ", "held next: "))]


def _post_row(row: dict, tool: str, kind: str) -> bool:
    attachment = row.get("attachment") or {}
    return (attachment.get("type") == kind and attachment.get("toolUseID") == tool
            and str(attachment.get("hookEvent") or "").startswith("PostToolUse"))


#: What the jack's ``_json`` clock puts first in every hook additionalContext: a
#: ``now: <YYYY-MM-DD HH:MMZ>`` line, or the refreshed boundary header.
_NOW_CLOCK = re.compile(r"^now: \d{4}-\d{2}-\d{2} \d{2}:\d{2}Z\n")
_PORT_HEADER = re.compile(r"^<!-- port \S+ gen \d+ · \d{4}-\d{2}-\d{2} \d{2}:\d{2}Z · owed ")


def _hook_output(text: str) -> bool:
    """Does a Codex developer message carry the jack's hook output?

    The jack sends every hook's additionalContext through ``_json``, which clocks
    it: a ``now: <YYYY-MM-DD HH:MMZ>`` first line, or the refreshed ``<!-- port
    <strand> gen <n> · <clock> · owed ... -->`` boundary header. Codex writes
    developer messages of its own (``<command_sessions>…``, instructions) that
    carry neither, and those are no proof a post reached the body. A very long
    hook message is wrapped by Codex in its ``Warning: truncated output`` notice
    before that marker."""
    head = text
    if head.startswith("Warning: truncated output"):
        _, separator, rest = head.partition("\n\n")
        head = rest if separator else ""
    return bool(_NOW_CLOCK.match(head) or _PORT_HEADER.match(head))


def _arrived(lines: list[str], tool: str) -> bool | None:
    """Did the post of ``tool`` reach the body? None while the scroll cannot say.

    Only the post's own rows count: the pre hook writes a context row for every
    call. Dropped needs positive evidence, a cancelled post or a model turn
    after the call's result with no post row before it; calls in one turn can
    run their hooks before an earlier call's post row is on disk.

    Claude transcripts carry the post row as a ``hook_additional_context`` or
    ``hook_cancelled`` attachment. Codex rollouts carry the call's result as a
    ``function_call_output`` / ``custom_tool_call_output`` response_item keyed
    by ``call_id``, then the post's context as a ``developer`` message carrying
    the jack's own output (``_hook_output``); an unrelated developer message
    (``<command_sessions>…``) proves nothing and leaves the post undecided. An
    assistant message after the result is not a drop on Codex either: real
    rollouts record a post's developer row after the assistant message as well
    (measured 2026-12-20: 4 rows in 467 rollouts, and 7,159 of 29,707 calls
    read dropped at the first later hook although a jack-marked developer row
    followed the result), so the call stays undecided until the hook's output
    is there or the scan ends.
    """
    result = False
    for line in lines:
        if not result and tool not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if _post_row(row, tool, "hook_additional_context"):
            return True
        if _post_row(row, tool, "hook_cancelled"):
            return False
        if result and row.get("type") == "assistant":
            return False
        payload = _codex_payload(row)
        if payload is not None:
            kind = payload.get("type")
            if kind in {"function_call_output", "custom_tool_call_output"}:
                if result or payload.get("call_id") == tool:
                    result = True
            elif kind == "message" and payload.get("role") == "developer" and result:
                if any(_hook_output(text) for text in _message_texts(payload)):
                    return True
            continue
        content = (row.get("message") or {}).get("content") if row.get("type") == "user" else None
        if isinstance(content, list) and any(isinstance(part, dict) and part.get("tool_use_id") == tool
                                             for part in content):
            result = True
    return None


def _stop_undecided(entry: dict, token: int) -> tuple[dict, bool]:
    """An undecided pending entry at a stop: stamp it once, resolve it one stop later.

    Real rollouts (inbox vwktm, 2026-12-20) show a post's developer row can still
    follow the stop cut, so the first stop that sees an entry undecided leaves it
    pending; a later stop still undecided resolves it as dropped. Returns
    (entry to keep, resolve_now)."""
    stamp = entry.get("stop_undecided")
    if stamp == token:
        return entry, False
    if stamp is None:
        return {**entry, "stop_undecided": token}, False
    return entry, True


def _undelivered(room: Path, stdin_text: str, final: bool = False) -> str:
    """The letters a post showed that the scroll says never reached the body, once.

    The read and the replace are one lock scope so a concurrent post's pending row
    cannot be erased by a stale snapshot. ``final`` is the turn-end stop hook: an
    entry the scroll still leaves undecided is stamped there and resolved as
    dropped at a later stop."""
    with _state_lock(room) as locked:
        if not locked:
            return ""
        return _undelivered_locked(room, stdin_text, final)


def _undelivered_locked(room: Path, stdin_text: str, final: bool = False) -> str:
    pending = _state(room).get("pending") or []
    if isinstance(pending, dict):
        pending = [pending]
    current = _tool_use_id(stdin_text)
    if not pending or all(entry.get("tool") == current for entry in pending):
        return ""
    stop_token = int(_state(room).get("pending_stops") or 0) if final else 0
    scrolls: dict[str, list[str]] = {}
    kept: list[dict] = []
    dropped: list[str] = []
    for entry in pending:
        tool, path = entry.get("tool") or "", entry.get("transcript") or ""
        if tool == current:
            kept.append(entry)
            continue
        if path not in scrolls:
            try:
                with Path(path).open("rb") as handle:
                    handle.seek(max(Path(path).stat().st_size - 400_000, 0))
                    scrolls[path] = handle.read().decode(errors="replace").splitlines()
            except (OSError, TypeError, ValueError):
                scrolls[path] = []
        verdict = _arrived(scrolls[path], tool) if scrolls[path] and _reads_rows() else True
        if verdict is None and final:
            entry, resolve = _stop_undecided(entry, stop_token)
            if not resolve:
                kept.append(entry)
                continue
            verdict = False
        if verdict is None:
            kept.append(entry)
        elif verdict is False:
            dropped.extend(entry.get("letters") or [])
    _set_state(room, pending=kept)
    if not dropped:
        return ""
    return "not delivered: the engine dropped the call that carried these letters.\nowed:\n" + "\n".join(dropped) + "\n"


def _keep_transcript(room: Path, stdin_text: str) -> None:
    """The scroll's path, kept for a park, which has no hook stdin to read it from."""
    path = _transcript_path(stdin_text)
    if path and path != _state(room).get("transcript"):
        _set_state(room, transcript=path)


def _opened(room: Path) -> None:
    """A stop that returns work opens the next turn."""
    _set_state(room, turn_open=True, turn_at=time.time())


# A delegate's report in a letter head; the whole report stays in the room.
DELEGATE_HEAD = 800


def _delegate(room: Path, stdin_text: str) -> None:
    """A background delegate finished: a letter from this strand to itself.

    The harness's own task notification cannot cross a held stop hook, so the
    report waited for some other letter (mock 3: done 20:45, read 21:23). The
    letter carries ``at`` now: a thread writes to itself only on a timer, and
    the loom makes it due in the tick that drains it. A foreground delegate
    already answered in its tool result and is not in ``background_tasks``.
    """
    payload = json.loads(stdin_text)
    agent = str(payload.get("agent_id") or "")
    if not agent or agent not in {str(task.get("id")) for task in payload.get("background_tasks") or ()
                                  if isinstance(task, dict)}:
        return
    report = str(payload.get("last_assistant_message") or "").strip() or "(no final message)"
    path = room / "delegates" / f"{agent}.md"
    atomic_write(path, report + "\n")
    head = report if len(report) <= DELEGATE_HEAD else report[:DELEGATE_HEAD - 1].rstrip() + "…"
    strand, stem = room.name, mint(5)
    thread = os.environ["BRNRD_THREAD"]
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    atomic_write(room / "port" / "out" / f"{stem}.md", (
        "---\n"
        "kind: letter\n"
        f"id: {strand}/{stem}\n"
        f"to: thread:{thread}\n"
        f"from: {strand}\n"
        f"at: {at}\n"
        "---\n"
        f"delegate {payload.get('agent_type') or 'agent'} {agent} finished; full report: {path}\n"
        f"{head}\n"
    ))


def _delegate_call(stdin_text: str) -> bool:
    """A delegate's tool call runs the room's hooks too (2.1.303: ``agent_id``).

    The boundary is the body's: a delegate that sees it pays ~1 KB a call
    and may act on it (a haiku delegate reported it as injected instructions),
    and marking letters shown there hides them from the body. Only the taint
    counts: a delegate's web fetch is the strand's.
    """
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
    except json.JSONDecodeError:
        return False
    return isinstance(payload, dict) and bool(payload.get("agent_id"))


def _delegates(room: Path, stdin_text: str, seen: bool) -> None:
    """A delegate mid-work, one file each, its mtime the last call: a pause would stop its call.

    One file per delegate, not a key in jack-state: delegates' hooks run
    alongside the body's, and that file has one writer at a time.
    """
    agent = str(json.loads(stdin_text).get("agent_id") or "")
    if not agent or "/" in agent:
        return
    path = room / "port" / "live-delegates" / agent
    if seen:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    else:
        path.unlink(missing_ok=True)


def _hook_event(stdin_text: str) -> str:
    """A failed call (a paused one too) runs PostToolUseFailure, answered in its own name."""
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
    except json.JSONDecodeError:
        payload = {}
    failed = isinstance(payload, dict) and payload.get("hook_event_name") == "PostToolUseFailure"
    return "PostToolUseFailure" if failed else "PostToolUse"


def _guards(room: Path):
    """Guards fail apart from the jack: a broken guard must not cost the
    boundary, nor taint the strand through jack-errors.log."""
    from .guards import for_room
    try:
        return for_room(room, os.environ.get("BRNRD_THREAD", ""))
    except Exception:
        try:
            with (room / "port" / "guard-errors.log").open("a") as handle:
                handle.write(traceback.format_exc())
        except OSError:
            pass
        return [], [f"all: guards unreadable, see {room / 'port' / 'guard-errors.log'}"]


def _guard_warnings(room: Path, at: str, stdin_text: str) -> tuple[str, bool]:
    """A call that trips a guard hears the guard's own words. A guard never refuses
    (threads/judged-acts); the second value stays for the callers' shape."""
    from .guards import trips
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
    except json.JSONDecodeError:
        return "", False
    if not isinstance(payload, dict) or not payload.get("tool_name"):
        return "", False
    guards, _errors = _guards(room)
    return "\n".join(trips(guards, room, at, payload)), False


def _marked(room: Path, stdin_text: str):
    """``(decision, payload)`` for one call's mark (mark.py); ``(None, {})`` when it cannot be read.

    A mark that cannot be judged never costs the call: the wall still holds it."""
    from . import mark
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
        if not isinstance(payload, dict) or not payload.get("tool_name"):
            return None, {}
        try:
            owed = tuple(parse_boundary(_boundary_text(room)).ids)
        except PortError:
            owed = ()
        return mark.rule(mark.judge(payload, room, owed), room), payload
    except Exception:  # noqa: BLE001 - fail open to the wall, never to a crossing
        return None, {}


def _gated(room: Path, stdin_text: str) -> dict | None:
    """A heavy shell call's input, rewritten to wait for the host's heavy gate (gate.py).

    None leaves the call as it came: not a shell call, not heavy, the gate off
    (``heavy_limit = 0``), or anything that cannot be read."""
    from . import gate
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
        given = payload.get("tool_input") if isinstance(payload, dict) else None
        if payload.get("tool_name") not in tooltrace.SHELL_TOOLS or not isinstance(given, dict):
            return None
        return gate.rewrite(given, home_of_room(room).root, room.name)
    except Exception:  # noqa: BLE001 - fail open: the call runs ungated
        return None


def _cant(room: Path, stdin_text: str) -> str:
    """A message to a person saying a hand is missing, held once per wake (cant.py)."""
    from . import cant
    try:
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict):
            return ""
        held = cant.hold(room, payload, _state(room))
        if held:
            _set_state(room, cant_held=time.time())
        return held
    except Exception:  # noqa: BLE001 - a check that cannot run never costs the send
        return ""


def _wall_hit(room: Path, stdin_text: str) -> str:
    from . import mark
    try:
        payload = json.loads(stdin_text)
        if not (isinstance(payload, dict) and mark.wall_hit(payload)):
            return ""
        return mark.HIT + "\n" + _refused_hand(room, payload, "wall")
    except Exception:  # noqa: BLE001
        return ""


def _refused_hand(room: Path, payload: dict | str, by: str) -> str:
    """``refused: <hand> by <wall|site|guard>`` and that hand's standing grants (grants.refused_hand):
    the body reads what the person granted before it tells them a hand is missing."""
    from . import mark
    from .grants import refused_hand
    from .ledger import read_facts
    try:
        payload = json.loads(payload) if isinstance(payload, str) else payload
        given = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        tool = str(payload.get("tool_name") or "")
        if tool == "Bash":
            hand = mark.program(str(given.get("command") or ""))
        elif tool == "WebFetch":
            hand = mark.host(str(given.get("url") or ""))
        else:
            hand = tool
        return refused_hand(read_facts(home_of_room(room)), hand, by).rstrip("\n")
    except Exception:  # noqa: BLE001 - the list is a bonus; the call never pays for it
        return ""


def _site_refused(room: Path, stdin_text: str) -> str:
    """Report an explicit remote access refusal once per hand per body."""
    from . import notes
    try:
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict) or payload.get("hook_event_name") != "PostToolUseFailure":
            return ""
        response = payload.get("tool_response")
        stderr = response.get("stderr", "") if isinstance(response, dict) else ""
        diagnostic = f"{payload.get('error', '')}\n{stderr}"
        if not re.search(
            r"\bHTTP(?:/[\d.]+)?[ :]+(?:401|403)\b"
            r"|\b(?:401\s+Unauthorized|403\s+Forbidden)\b"
            r"|\bGraphQL:\s*Resource not accessible by integration\b"
            r"|\bthe requested URL returned error:\s*(?:401|403)\b"
            r"|\bPermission to [^\s]+ denied\b"
            r"|(?:^|\n)(?:gh:\s*)?Bad credentials\b",
            diagnostic, re.IGNORECASE,
        ):
            return ""
        key = notes._hand_key(payload)
        shown = list(_state(room).get("refused_hands") or ())
        if not key or key in shown:
            return ""
        _set_state(room, refused_hands=shown + [key])
        return _refused_hand(room, payload, "site")
    except Exception:  # noqa: BLE001
        return ""


def _guard_miss(room: Path) -> str:
    """A broken path guard, as one section of the stop's block."""
    from .guards import violations
    guards, _errors = _guards(room)
    lines = violations([g for g in guards if g.paths], room)
    return ("a path guard is broken; undo the change, or ask the person who set it"
            " (send-self, publish and settle refuse until then):\n" + "\n".join(lines)) if lines else ""


def _kept_miss(room: Path) -> str:
    """Uncommitted writes in a kept folder since this body began. A check that cannot run never costs the stop."""
    from .library import written_since
    try:
        since = (room / "port" / "library.json").stat().st_mtime
        lines = written_since(room, since)
    except Exception:
        return ""
    return ((
        "uncommitted changes in a kept folder since waking. Commit what you wrote, "
        "only those paths: `python -m brr.loom.runtime lib commit <name> -m \"<what and why>\" <path>...`. "
        "Leave what is the person's; the loom reports it after an hour:\n") + "\n".join(lines)) if lines else ""


def _receipt_miss(room: Path) -> str:
    """This gen's channel sends that cite nothing (cites.py)."""
    from .cites import section
    return section(room)


def _notes_at(room: Path, stdin_text: str) -> str:
    """Notes this call touches, once per body (notes.py). A note that cannot be read never costs the call."""
    from . import notes, scar_log
    try:
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict) or not payload.get("tool_name"):
            return ""
        seen_path = room / "port" / "notes-shown.json"
        try:
            seen = json.loads(seen_path.read_text())
        except (OSError, ValueError):
            seen = {}
        body = str(payload.get("session_id") or "")
        mine = seen.get("body") == body
        shown = set(seen.get("shown", [])) if mine else set()
        text, paths = notes.shown_at(room, payload, shown)
        if paths:
            seen_path.write_text(json.dumps({"body": body, "shown": sorted(shown | set(paths))}) + "\n")
        try:
            scar_log.record_displays(room, payload, paths)
        except OSError:
            pass  # The note still opens when its count cannot be written.
        return text
    except Exception:  # noqa: BLE001
        return ""


def _kits_at_call(room: Path, stdin_text: str) -> str:
    """Kit skills this call's act names, once per body gen (kit_notes.py)."""
    try:
        from . import notes
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict) or not payload.get("tool_name"):
            return ""
        return _kits(room, parse_boundary(_boundary_text(room)).gen, [notes.act(payload)])
    except Exception:  # noqa: BLE001
        return ""


def _kits_in_letters(room: Path, news: str, wishes: bool = False) -> str:
    """Kit skills named by the letters this boundary shows, and at a start by the thread's wish lines."""
    try:
        from . import notes
        parsed = parse_boundary(news)
        texts = [letter.body for letter in parsed.letters]
        thread = os.environ.get("BRNRD_THREAD") or ""
        if wishes and thread:
            readme = room / "self" / "threads" / thread / "README.md"
            if readme.is_file():
                front = readme.read_text(encoding="utf-8").split("\n---", 1)[0]
                texts += [line.partition(":")[2] for line in front.splitlines() if line.startswith("wish-")]
        gen = parsed.gen or parse_boundary(_boundary_text(room)).gen
        return _kits(room, gen, [notes.prose_act(text) for text in texts])
    except Exception:  # noqa: BLE001
        return ""


def _kits(room: Path, gen: int, acts: list) -> str:
    """A kit line that cannot be built never costs the call or the letter."""
    try:
        from .kit_notes import shown
        return shown(room, gen, acts)
    except Exception:  # noqa: BLE001
        return ""


def _with(text: str, extra: str) -> str:
    return text.rstrip("\n") + "\n" + extra + "\n" if extra else text


def _saw(room: Path, stdin_text: str) -> None:
    """A marked call's end, for its notes' record: worked, or blocked and why (notes.saw)."""
    from . import notes
    try:
        payload = json.loads(stdin_text)
        if not isinstance(payload, dict):
            return
        failed = payload.get("hook_event_name") == "PostToolUseFailure"
        why = str(payload.get("error") or "")
        if not why and failed:
            response = payload.get("tool_response")
            why = str(response.get("stderr", "") if isinstance(response, dict) else response or "")
        notes.saw(room, payload, failed, why)
    except Exception:  # noqa: BLE001
        return


def _hand_miss(room: Path, state: dict) -> str:
    """Something blocked this body at a service: one line for its note, asked once."""
    from . import notes
    try:
        blocked = [(k, why) for k, why in notes.blocked_since(room, float(state.get("booted_at") or 0))
                   if k not in set(state.get("hands_asked") or ())]
    except Exception:  # noqa: BLE001
        return ""
    if not blocked:
        return ""
    _set_state(room, hands_asked=sorted(set(state.get("hands_asked") or ()) | {k for k, _ in blocked}))
    return ("something blocked you this wake; add one line on what blocked, and what got you past it, "
            "to the note its call showed you, or to memory/limbs/<name>.md in the self with a "
            "`trigger:` line naming it:\n" + "\n".join(f"- {k}" + (f": {why}" if why else "") for k, why in blocked))


def _known_miss(room: Path) -> str:
    """A known folder this body touched: a nudge to tidy or note it, once per folder (library.known_nudge)."""
    from .library import known_nudge
    try:
        return known_nudge(room)
    except Exception:
        return ""


def _touch(room: Path, stdin_text: str) -> None:
    from .library import touch
    try:
        touch(room, stdin_text)
    except Exception:  # noqa: BLE001 - a lost touch costs a nudge, never the hook
        return


def _lib_changes(room: Path) -> str:
    from .library import changes
    try:
        return changes(room)
    except Exception:  # noqa: BLE001 - a missed line costs a notice, never the hook
        return ""


#: Words shown whole up to this many characters; a longer letter shows its head and where the rest is.
SPOKEN = 400


def _speech(letter, ident: str, age: int, heard: bool = False, mark: str = "", remind: bool = False) -> str:
    """A person's owed letter as speech: who, where, when, their words, and the send that answers.

    The clock is the backstop, never the headline: a body hears a person talking
    before it hears that it owes them (Arseni's 12620, 2026-12-06). Once ``heard`` (a
    boundary or an earlier refusal showed the letter whole) the words shrink to
    their head: the status line, not the letter again. ``mark`` leads the send when a
    refusal holds the body for this letter: the line runs as printed (seen-marks, qfbik).
    ``remind`` is the one line a pre says once the letter has waited ten minutes.
    """
    reply = letter.reply if letter is not None else ""
    who = (letter.sender if letter is not None else "").split(":", 1)[-1].removeprefix("p-") or "someone"
    who = who[:1].upper() + who[1:]
    where = ""
    if reply.startswith("channel:"):
        where = " on " + reply.removeprefix("channel:").split("/", 1)[-1].split(":", 1)[0]
    when = "just now" if age < 60 else f"{age // 60} min ago"
    words = " ".join((letter.body if letter is not None else "").split())
    limit = 80 if heard else SPOKEN
    rest = ""
    if len(words) > limit:
        words = words[:limit - (0 if heard else 100)].rstrip() + "…"
        rest = f" (whole: brnrd runtime letter {ident})"
    line = (f"{who}{where}, {when}: \u201c{words}\u201d{rest}" if words
            else f"{who}{where}, {when}, wrote {ident}")
    send = f'brnrd runtime send --re {ident} --to {reply} "…"' if reply and reply != "-" else ""
    if send and mark and reply.startswith("channel:"):
        send = f"{mark} {send}"
    if remind:
        return f"{who} still waiting {age // 60} min" + (": " + send if send else "")
    tail = f"live chat, {who} is waiting for you" if where else f"{who} is waiting for you"
    if age > 60:
        tail += f", no word back for {age} s"
    return line + "\n  " + tail + (": " + send if send else "")


def _first_word(room: Path, stdin_text: str = "", *, refuse: bool = False) -> tuple[str, bool]:
    """A live clock, independent of the loom's cached rendering; one refusal per letter."""
    from datetime import datetime
    import shlex
    try:
        parsed = parse_boundary(_boundary_text(room))
    except PortError:
        # A missing/corrupt clock must not bypass the independent act guards.
        return "", False
    done = answered(room)
    waiting = []
    letters = {letter.id: letter for letter in parsed.letters}
    for ident, at in parsed.first_words.items():
        if ident in done or ident not in parsed.ids:
            continue
        waiting.append((ident, max(0, int(time.time() - datetime.fromisoformat(at).timestamp()))))
    # Each letter is spoken once; ``spoken`` holds its stage: 0 said, 1 reminded past ten minutes.
    spoken = dict(_state(room).get("spoken") or {})
    stages = dict(spoken)
    if not refuse:
        # A start or post shows the letter whole in its own block, so the speech is its head.
        lines = [_speech(letters.get(ident), ident, age, True) for ident, age in waiting if ident not in spoken]
        stages.update((ident, int(age > 600)) for ident, age in waiting if ident not in spoken)
        if stages != spoken:
            _set_state(room, spoken=stages)
        return "\n".join(lines), False
    tool = ""
    try:
        payload = json.loads(stdin_text or "{}")
        tool = str(payload.get("tool_name") or "")
        args = payload.get("tool_input") or {}
        command = args.get("command", args.get("cmd", ""))
        words = shlex.split(command)
    except (ValueError, TypeError, AttributeError):
        words = []
    # A marked call names its program after its assignments: BRNRD_SAY="…" brnrd runtime send.
    while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0], re.S):
        words = words[1:]
    # Only the command itself, never a description or quoted prose mentioning send.
    sending = (len(words) >= 3 and Path(words[0]).name == "brnrd" and words[1:3] == ["runtime", "send"])
    sending |= (len(words) >= 4 and Path(words[0]).name in {"python", "python3"}
                and words[1:4] == ["-m", "brr.loom.runtime", "send"])
    # Reading what the person sent, a photo included, is how a reply starts: never held for one.
    reading = tool == "Read" or (len(words) >= 3 and Path(words[0]).name == "brnrd"
                                 and words[1:3] == ["runtime", "letter"])
    refused = set(_state(room).get("first_word_refused", []))
    overdue = [ident for ident, age in waiting
               if age > 120 and ident not in refused and not sending and not reading]
    # A pre is not a boundary and shows no letters: it speaks only the words a refusal
    # must carry, whole, and one line once a letter has waited ten minutes. A send is the answer.
    from .verbs_loom import ready_mark
    lines = []
    for ident, age in waiting:
        if ident in overdue:
            lines.append(_speech(letters.get(ident), ident, age, False, ready_mark(room, ident)))
        elif age > 600 and spoken.get(ident, 0) < 1 and not sending:
            lines.append(_speech(letters.get(ident), ident, age, remind=True))
        else:
            continue
        stages[ident] = int(age > 600)
    if stages != spoken:
        _set_state(room, spoken=stages)
    text = "\n".join(lines)
    if not overdue:
        return text, False
    from .grants import refused as record_refusal
    for ident in overdue:
        record_refusal(home_of_room(room), room.name, parsed.gen,
                       next((line.split(" · thread ", 1)[1].split(" · ", 1)[0]
                             for line in _boundary_text(room).splitlines() if " · thread " in line), ""),
                       "first-word", ident)
        refused.add(ident)
    _set_state(room, first_word_refused=sorted(refused))
    return text, True


def _wait_outage(room: Path, deadline: float) -> str:
    """Wait outside all ledger and hook state locks."""
    from . import outage_hold

    state = outage_hold.read(room).get("state", "")
    if state != "hold":
        return state
    from .ledger import release_reader
    release_reader(home_of_room(room))
    while state == "hold":
        remaining = deadline - time.monotonic()
        if remaining <= 0 or _order(room) == "end":
            return "end"
        time.sleep(min(0.25, remaining))
        state = outage_hold.read(room).get("state", "")
    return state


def execute(event: str, room: Path, stdin_text: str) -> str:
    """Return the hook's stdout. Raise on trouble; ``run`` turns that into fail-open."""
    room = Path(room)
    if event not in {"start", "pre", "post", "stop", "subagent-stop"}:
        raise ValueError(f"unknown jack event {event!r}")
    if event in {"pre", "post", "stop"}:
        with _state_lock(room) as locked:
            if locked:
                if event == "stop":
                    # One token per stop event: an undecided pending entry is stamped at
                    # the first stop that sees it and resolved at a later stop.
                    _set_state(room, pending_stops=int(_state(room).get("pending_stops") or 0) + 1)
                _soft(room, _confirm_run_block, room, event, stdin_text)
                _soft(room, _confirm_pending_runs, room, stdin_text, event == "stop")
    shell = os.environ.get("BRNRD_BODY_SHELL")
    outage_ceiling = None
    if event in {"post", "stop"} and shell in {"claude", "codex"}:
        outage_ceiling = time.monotonic() + max(_stop_timeout() - MARGIN, 0)
        if _wait_outage(room, outage_ceiling) == "end":
            return ""

    if event in {"pre", "post"} and shell in {"grok", "vibe"}:
        # Grok calls the jack directly; Vibe's adapter also translates, so
        # this shared normalization must be idempotent. Every reader below
        # (guards, marks, notes and traces) sees the same tool vocabulary.
        from brr.hooks import as_claude_tool
        try:
            payload = json.loads(stdin_text)
        except (ValueError, TypeError):
            payload = None
        if isinstance(payload, dict):
            translated = as_claude_tool(shell, payload)
            if translated != payload:
                stdin_text = json.dumps(translated)
    if event == "subagent-stop":
        _delegates(room, stdin_text, False)
        _delegate(room, stdin_text)
        return ""
    if event == "pre":
        # Not a boundary: letters wait for the call's result. A delegate's
        # call is guarded too, since the act is the strand's.
        said, refuse = _guard_warnings(room, "pre", stdin_text)
        if shell in {"claude", "codex"}:
            from . import outage_hold
            if outage_hold.read(room).get("state") == "end":
                refuse = True
                said = "Inbox authority passed through another lease. End this attempt."
        guard_refused = refuse
        _soft(room, _read, room)
        first, first_refuse = _first_word(room, stdin_text, refuse=True)
        said = "\n".join(filter(None, (first, said, _notes_at(room, stdin_text), _kits_at_call(room, stdin_text))))
        refuse = refuse or first_refuse
        decision, payload = _marked(room, stdin_text)
        marked = decision.record() if decision else None
        by = "refused by a guard:\n" if refuse else "refused:\n"
        held = _cant(room, stdin_text)
        if held:
            said = "\n".join(filter(None, (said, held)))
            refuse = True
        if decision is not None and decision.verdict == "refuse":
            said = "\n".join(filter(None, (said, decision.why if decision.mark else "no mark: " + decision.why)))
            refuse = guard_refused = True
        elif decision is not None and decision.why:
            said = "\n".join(filter(None, (said, decision.why)))
        if decision is not None and decision.judged is not None and (not refuse or not decision.judged.granted):
            # One final act, one fact (grants.note): a grant only for a call that goes on to run.
            from .grants import note as note_final
            try:
                note_final(room, decision.judged)
            except Exception:  # noqa: BLE001 - a lost receipt never costs the call; the door writes its own
                pass
        tooltrace.note(room, stdin_text, "pre")
        from .audit import note as audit_note
        audit_note(room, stdin_text, "pre", mark=marked)
        if guard_refused:
            said = "\n".join(filter(None, (said, _refused_hand(room, payload or stdin_text, "guard"))))
        if refuse:
            # A refused call gets no post hook; its end is written here.
            tooltrace.note(room, stdin_text, "refused")
            judged = decision.judged if decision is not None else None
            grant = {"letter": None, "granted": False} if judged is not None and not judged.granted else None
            audit_note(room, stdin_text, "refused", mark=marked, grant=grant)
            return _json({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": _clocked(by + said)}})
        gated = _gated(room, stdin_text)
        if decision is not None and decision.verdict == "lift":
            # The wall is lifted for this one call: the engine's own flag, set by the hook, never typed.
            lifted = dict(gated or payload.get("tool_input") or {}, dangerouslyDisableSandbox=True)
            out = {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": lifted}
            if said:
                out["additionalContext"] = said
            return _json({"hookSpecificOutput": out})
        if gated is not None:
            out = {"hookEventName": "PreToolUse", "permissionDecision": "allow", "updatedInput": gated}
            if said:
                out["additionalContext"] = said
            return _json({"hookSpecificOutput": out})
        return _json({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "additionalContext": said}}) if said else ""
    guarded = _guard_warnings(room, "post", stdin_text)[0] if event == "post" else ""
    if event == "post":
        guarded = "\n".join(filter(None, (guarded, _wall_hit(room, stdin_text) or _site_refused(room, stdin_text))))
    if event == "post":
        guarded = "\n".join(filter(None, (_first_word(room)[0], guarded)))
    if event == "post":
        tooltrace.note(room, stdin_text, "post")
        from .audit import note as audit_note
        audit_note(room, stdin_text, "post")
        _keep_transcript(room, stdin_text)
        _touch(room, stdin_text)
        _saw(room, stdin_text)
        from .moltcost import observe as molt_observe
        molt_observe(room, stdin_text)
        from .seatmodel import observe as model_observe
        _soft(room, model_observe, room, stdin_text)
        guarded = "\n".join(filter(None, (guarded, _lib_changes(room))))
        _note_tool(room, stdin_text)
        if _delegate_call(stdin_text):
            _delegates(room, stdin_text, True)
            return _json({"hookSpecificOutput": {"hookEventName": _hook_event(stdin_text),
                                                 "additionalContext": guarded}}) if guarded else ""
        # A call begun before this is not the body's current one (pausing.py):
        # a background call returns at once, so a boundary always follows it.
        _set_state(room, stop_blocks=0, boundary_at=time.time(), held_at=None, turn_open=True, rest_reason=None)
        (room / "port" / DISPLACED).unlink(missing_ok=True)
        if _state(room).get("reincarnated"):
            # A call made after the molt is still guarded and traced; the letters wait for the successor.
            return _json({"hookSpecificOutput": {"hookEventName": _hook_event(stdin_text),
                                                 "additionalContext": guarded}}) if guarded else ""
    elif event == "start":
        from .reincarnate import base, heads, readme_hash
        _set_state(room, boundary_at=time.time(), turn_open=True, turn_at=time.time(),
                   booted_at=time.time(), stops=0, stop_holds=[], scroll={}, mark_at=None, declared=None,
                   transcript=_transcript_path(stdin_text),
                   heads=_soft(room, heads, room, default={}),
                   readme_seen=_soft(room, readme_hash, room, os.environ.get("BRNRD_THREAD") or ""),
                   readme_base=_soft(room, base, room, default=""))
    text = ordinary = _boundary_text(room)
    startup = None
    if event == "start":
        from .port import opened_line
        try:
            startup_path = room / "port" / "in" / "start-opened.md"
            snapshot = startup_path.read_text()
            startup_path.unlink()
            startup = snapshot
        except OSError:
            pass
        else:
            lines = [line for line in text.splitlines(keepends=True) if not opened_line(line)]
            lines[2:2] = [startup] if startup else []
            text = "".join(lines)
    parsed = parse_boundary(text)
    opened = [[line.split()[1], line.split()[2], _ageless(line.rpartition(" · owed ")[2])]
              for line in text.splitlines() if line.startswith("opened: ")]
    plan = next((line.partition(" · plan ")[2] for line in text.splitlines()
                 if line.startswith("status:")), "")
    if event == "start":
        _soft(room, _people, room, parsed, "start")
        broken = _guards(room)[1]
        if broken:
            text = "".join(f"guards: skipped {line}\n" for line in broken) + text
        left = _left(room, True)
        text = left + text
        first = _first_word(room)[0]
        if first:
            text = first + "\n" + text
        boundary = _boundary_reading(room, "wake")
        text = _with(text, _kits_in_letters(room, _boundary_text(room), wishes=True))
        if not (_boundary_line(text, "kit ") or parsed.ids or opened or plan or broken or left
                or _boundary_line(text, "held next: ") or _boundary_line(text, "runs: ")
                or _boundary_line(text, "idle: ")):
            return ""
        if parsed.ids:
            _shown(room, parsed, boundary, parsed.ids)
        _over(room, next((line for line in text.splitlines() if line.startswith("budget: ")), ""))
        # The next post compares against the ordinary boundary so folded rows
        # only surface when they actually change.
        baseline = ordinary if startup is not None else text
        _set_state(room, plan=plan,
                   **dict(zip(("said", "told", "asks_said"), _news(baseline, {}, True)[1:])))
        text = "".join(line for line in text.splitlines(keepends=True)
                       if not line.startswith(PRICE))
        return _clocked(text if text.endswith("\n") else text + "\n")
    if event == "post":
        state = _state(room)
        streamed = _streamed(room, state)
        plan_changed = plan != state.get("plan", "")
        settled_changed = parsed.settled is not None and parsed.settled != state.get("settled")
        paused = describe(read_paused_record(room / "port"))
        hook = _hook_event(stdin_text)
        over = _over(room, next((line for line in text.splitlines() if line.startswith("budget: ")), ""))
        left = _left(room, False).rstrip("\n")
        people = _soft(room, _people, room, parsed, "post", default="")
        # A left in room is news when it changes; the stop still holds on it every time.
        if left == state.get("left_said", ""):
            left = ""
        else:
            _set_state(room, left_said=left)
        # Every line is news the first time it appears; only the status line waits on the plan.
        dropped = _undelivered(room, stdin_text)
        news, said, told, asks = _news(text, state, plan_changed)
        with _state_lock(room) as locked:
            if locked:
                runs_text, runs_ids, _expect = _soft(room, _run_report, room, "post", stdin_text,
                                                     default=("", [], []))
                _pending(room, stdin_text, _letter_lines(news) + _letter_lines(dropped), runs_ids)
            else:
                runs_text, runs_ids = "", []
        boundary = _boundary_reading(room, "post", said=said, told=told, asks_said=asks)
        if not news:
            if parsed.ids:
                _shown(room, parsed, boundary, [])
            _set_state(room, plan=plan)
            if parsed.settled is not None:
                _set_state(room, settled=parsed.settled)
            if (not paused and not over and not guarded and not left and not people and not dropped
                    and not streamed and not runs_text):
                return ""
            return _json({"hookSpecificOutput": {"hookEventName": hook, "additionalContext": "\n".join(
                filter(None, (dropped, guarded, paused, over, left, people, streamed, runs_text)))}})
        text = dropped + news
        if runs_text:
            text = text.rstrip("\n") + "\n" + runs_text + "\n"
        if streamed:
            text = text.rstrip("\n") + "\n" + streamed + "\n"
        text = _with(text, _kits_in_letters(room, news))
        if people:
            text = text.rstrip("\n") + "\n" + people + "\n"
        if over:
            text = over + "\n" + text
        if left:
            text = left + "\n" + text
        if guarded:
            text = guarded + "\n" + text
        if paused:
            text = paused + "\n" + text
        if settled_changed:
            _set_state(room, settled=parsed.settled)
        if parsed.ids:
            _shown(room, parsed, boundary, _displayed_ids(news))
        _set_state(room, plan=plan)
        return _json({"hookSpecificOutput": {
            "hookEventName": hook, "additionalContext": text}})
    if _state(room).get("reincarnated") or _order(room) == "end" or parsed.settled is not None:
        return ""
    state = _state(room)
    path = _transcript_path(stdin_text) or state.get("transcript") or ""
    _set_state(room, stops=int(state.get("stops") or 0) + 1, transcript=path)
    _soft(room, _turn, room, stdin_text)
    # A stop with a run in flight ends the turn: the hold is the wait. A one-shot
    # notice (next boot, README, mark, rest price) waits for a stop with no run
    # going, so it never spends the first bare stop and the run's end comes back
    # through the hold, as the rail text promises.
    _ended, running = _soft(room, _runs_pending, room, default=(0, 0))
    out = _stop_block(room, text, plan, notices=not running) or _rest_hold(room, parsed, running=running)
    resting = not out
    if resting:
        if outage_ceiling is None:
            out = _poll(room, stdin_text)
        else:
            out = _poll(room, stdin_text, ceiling=outage_ceiling)
    if out:
        out = _soft(room, _attach_runs, room, out, parsed.gen, stdin_text, default=out)
        _opened(room)
        footer = _stop_footer(room, _boundary_text(room), resting=resting)
        if footer:
            payload = json.loads(out)
            if isinstance(payload.get("reason"), str):
                payload["reason"] = payload["reason"].rstrip() + "\n" + footer
                out = json.dumps(payload, separators=(",", ":")) + "\n"
    return out


def rest_reason(state: dict, gen: int) -> str:
    said = state.get("rest_reason") or {}
    return f"resting because {said['why']}" if said.get("gen") == gen else ""


def _rest_hold(room: Path, parsed: Boundary, *, running: bool = False, beside: bool = False):
    """Hold once per generation and top wish, then record the reason for resting.

    ``running``: a run is in flight, so the stop belongs to the run hold in
    ``_poll``. A pending rest reason is still recorded; the rest-price notice waits.
    ``beside``: other holds block this stop, so nothing rests: return the hold as a
    ``(name, text)`` section for their block, or nothing, and record no reason.
    """
    from brr.daemon2.facts import Fact

    from .adapters import burn_fuel
    from .ledger import append, kind_facts, read_kinds
    from .lifecycle import main_snapshot
    from .queues import movable, queues
    from .waits import unresolved
    from .wishes import WISH_KINDS, told, waits_on

    thread = os.environ.get("BRNRD_THREAD")
    if not (thread and parsed.strand and parsed.gen) or _dry(room):
        return ""
    state = _state(room)
    held = state.get("rest_held") or {}
    held_wishes = held["wishes"] if held.get("gen") == parsed.gen else []
    pending = state.get("rest_pending") or {}
    if pending.get("gen") != parsed.gen:
        pending = {}
    if beside and pending:
        # The body already said why it rests: the reason is written at the stop that rests.
        return ""
    home = home_of_room(room)
    fuel = burn_fuel(home)
    if not (fuel or pending or held_wishes):
        return ""
    held_line = next((line for line in _boundary_text(room).splitlines()
                      if line.startswith("held next: ")), "")
    if held_line.endswith(" · 0 movable rows"):
        # The loom's own boundary render already counted the movable rows for
        # this thread: none. Only a pending rest reason needs writing; jumping
        # the wish fold keeps a parked hook small.
        if not pending:
            return ""
        facts, free = read_kinds(home, ("rest.why",)), []
    else:
        facts = read_kinds(home, (*WISH_KINDS, "rest.why", "thread.closed", "thread.reopened"))
        found = told(facts)
        queue = queues(found, waits_on(found, main_snapshot(home)))
        parked = {wish.id for wish, _ in unresolved(found, facts)}
        free = [wish.id for wish in movable(queue, thread, parked)]
    asked = bool(free) and free[0] in held_wishes
    if beside and asked:
        return ""
    if not pending and asked:
        pending = {"id": f"rest.why:{parsed.strand}:{parsed.gen}:{free[0]}", "why": "no reason given"}
    if pending:
        if not any(fact.id == pending["id"] for fact in kind_facts(facts, "rest.why")):
            append(home, Fact(kind="rest.why", by=f"strand:{parsed.strand}", id=pending["id"],
                              data={"strand": parsed.strand, "gen": parsed.gen,
                                    "why": pending["why"], "wishes": free}))
        _set_state(room, rest_pending=None, rest_reason={"gen": parsed.gen, "why": pending["why"]})
        return ""
    if running:
        # The run hold wins; the rest-price notice comes at the next stop with no run going.
        return ""
    if not free or not fuel:
        return ""
    shell, left = fuel
    name = f"{free[0]} can move"
    text = (f"Rest held: {name} and {shell} has {left:g}% left. "
            + (f"Also movable: {', '.join(free[1:])}. " if free[1:] else "")
            + "Before stopping, decide what most needs to move across the goals you hold. "
            "Take that step, park on its actual dependency, or record why it must wait with "
            '`brnrd runtime rest --why "<reason>"`.')
    if beside:
        _set_state(room, rest_held={"gen": parsed.gen, "wishes": [*held_wishes, free[0]]})
        return name, text
    preview = _first_preview(room, state, [name])
    since = _holds_since(room, [name])
    _working(room, rest_held={"gen": parsed.gen, "wishes": [*held_wishes, free[0]]})
    return _json({"decision": "block", "reason": "\n\n".join(filter(None, (since, text, preview)))})


def _holds_since(room: Path, names: list[str]) -> str:
    """Which holds are new since the last block of this session and which of its holds are
    gone, so a hold that shows only once another is cleared is named; the names are kept."""
    last = _state(room).get("stop_holds") or []
    _set_state(room, stop_holds=names)
    new = [name for name in names if name not in last]
    gone = [name for name in last if name not in names]
    if not (last and new):
        return ""
    return f"New since the last held stop: {', '.join(new)}." + (f" Held then, not now: {', '.join(gone)}." if gone else "")


_OVER = re.compile(r" of (\S+), \+(\d+)%\)")
OVER_STEP = 5


def _over(room: Path, line: str) -> str:
    """The ``budget:`` line when the allocation is crossed and at every further
    +5%, never at every call: going over is an exchange with the opener, said
    when it moves (prompts-remake, letter 10095)."""
    if not line:
        return ""
    found = _OVER.search(line)
    allocated, step = (found.group(1), int(found.group(2)) // OVER_STEP) if found else (line, 0)
    said = _state(room).get("over_said") or ["", -1]
    if said[0] == allocated and step <= said[1]:
        return ""
    _set_state(room, over_said=[allocated, step])
    return line


def _pick_miss(room: Path, parsed: Boundary, *, thread: str | None = None) -> str:
    """The home thread's body, handed a carry, has not said what it chose to do (review.py). Read off the ledger
    until this gen has rested once; a worker's stop never pays for that read. Writes nothing: the preview asks too."""
    if not parsed.strand or not parsed.gen or _state(room).get("rested_gen") == parsed.gen:
        return ""
    try:
        home = home_of_room(room)
    except ValueError:
        return ""
    if (os.environ.get("BRNRD_THREAD") if thread is None else thread) != home.main_thread():
        return ""
    from .review import miss
    return miss(home, parsed.strand, parsed.gen)


def _letter_miss(room: Path, parsed: Boundary, done: set[str]) -> str:
    thread = os.environ.get("BRNRD_THREAD") or "<thread>"
    rows = []
    from .stop_preview import owed_letters
    for letter in owed_letters(parsed, done):
        rows.append(f"- {letter.id}: brnrd runtime send --re {letter.id} --to thread:{thread} --note \"<what you did>\""
                    if letter.reply == "-" else
                    f"- {letter.id}: brnrd runtime send --re {letter.id} --to {letter.reply} \"<answer>\"")
    return "owed letters, each with its reply (a reply or --note already sent counts, drained or not):\n" + "\n".join(rows) if rows else ""


STOP = "Rest held on {n}. Clear each, then stop. Full list repeated at each stop until cleared."


def _first_preview(room: Path, state: dict, holds: list[str]) -> str:
    if state.get("stops") != 1:
        return ""
    from .stop_preview import first_stop
    return _soft(room, first_stop, room, state, holds, default="Stop preview unavailable")


def _stop_block(room: Path, text: str, plan: str, *, notices: bool = True) -> str:
    """Everything the stop holds on, in one block (stop-list).

    Each miss is a section with its exact command: owed letters, a left in
    room, processes still running in the body's session, wishes whose left
    moved, an end not yet said, a broken guard, a kept folder's writes, an
    irreversible act with no receipt, a known folder touched, a paused call
    still undecided. The block comes back whole at
    every stop after a call until it is empty. The notices said once and the
    movable wish (``_rest_hold``) come in the same block, never a stop later.
    A stop again with no call and the same misses passes: a body that has read the list and cannot clear it
    is never trapped; the wishes asked about become ``left.asked`` facts then,
    and the wake shows them stale.

    ``notices`` False: the once-per-generation notices (README, mark, next boot)
    are not asked — a run in flight owns the stop and ``_poll`` holds it.
    """
    if _dry(room):
        # A turn without fuel fails; the hold sleeps instead.
        return ""
    text, lefts = _settled_render(room, text)
    parsed = parse_boundary(text)
    if parsed.settled is not None:
        return ""
    paused = describe(read_paused_record(room / "port")).rstrip("\n")
    letters = _letter_miss(room, parsed, answered(room))
    held = [(name, section) for name, section in (
        ("owed letters", letters),
        # A read that fails costs this line, never the stop's other sections.
        ("pick", _soft(room, _pick_miss, room, parsed, default="")),
        ("left in room", _left(room, True).rstrip("\n")),
        ("session processes", _soft(room, _session_miss, room, parsed, default="")),
        ("steps left", LEFT.format(named=" · ".join(f"{ident} ({why})" for ident, why in lefts)) if lefts else ""),
        ("open work", _end_miss(room, plan)),
        ("broken guard", _guard_miss(room)),
        ("kept folder", _kept_miss(room)),
        ("receipts", _receipt_miss(room)),
        ("paused call", paused),
    ) if section]
    state = _state(room)
    count = int(state.get("stop_blocks") or 0)
    # Ages move between two stops with no call between them; they are not a new miss.
    seen = _ageless("\n\n".join(section for _, section in held))
    # A list the body has read and done nothing about passes as it is: no notice is spent on it.
    same = bool(count) and seen == state.get("stop_said")
    # Said once each, beside whatever else holds, and never part of ``seen``.
    once = [(name, section) for name, section in (
        ("context mark", _mark_miss(room, state)),
        ("next boot", _soft(room, _boot_miss, room, parsed, state, default="")),
        ("old asks", _soft(room, _old_asks, room, parsed, state, default="")),
        ("README", _readme_miss(room, state)),
    ) if section] if notices and not (count >= 3 if _hand() else same and held) else []
    if (count >= 3) if _hand() else (same and not once):
        # Stopped again with nothing done since the same list: let it through.
        _asked(room, parsed, [ident for ident, _ in lefts])
        return ""
    known = _known_miss(room)
    if held or once or known:
        # The hand line rides a stop that already holds; alone it never holds one (notes.py).
        known = "\n\n".join(filter(None, (known, _hand_miss(room, state))))
    if not held and not once and not known:
        return ""
    row = _soft(room, lambda: _rest_hold(room, parsed, beside=True)) if notices else None
    # The README stays last: an act after its landing asks for it again.
    named = [*held, *([("known folder", known)] if known else []), *([row] if row else []), *once]
    if len(named) > 1 and named[-1][0] == "README":
        named[-1] = ("README", named[-1][1] + "\nDo this one last: an act after it asks again.")
    sections = [section for _, section in named]
    names = [name for name, _ in named]
    since = _holds_since(room, names)
    preview = _first_preview(room, state, names)
    news = _stop_news(room, text, parsed) if parsed.ids else ""
    boundary = _boundary_reading(room, "stop")
    if parsed.ids:
        _shown(room, parsed, boundary, _displayed_ids(news))
    _working(room, stop_blocks=count + 1, stop_said=seen)
    head = STOP.format(n=f"{len(sections)} thing{'s' * (len(sections) > 1)}")
    people = _soft(room, _people, room, parsed, "stop", default="")
    running = _in_flight_note(room) if letters else ""
    return _json({"decision": "block", "reason": "\n\n".join(
        [head, *([since] if since else []), *([preview] if preview else []), *sections,
         *([running] if running else []),
         *([news] if news else []), *([people] if people else [])])})


END = """Work left on this thread (plan {plan}), with no disposition recorded. Choose one:
- a result: brnrd runtime wish <w-id> --result <kind>:<ref> --line "<what it is>" [--deliver]
- the steps still left: brnrd runtime wish <w-id> --left "<step>" --left "<step>"
- an ask: brnrd runtime ask "<question>" --for <w-id> --rec "<your call>"
  Use --answered-by with reply (default), press for a board press (its button named by --choice), merge:<owner/repo>#N, file:<self path> on main, or date:<when>.
- a park with its reason: brnrd runtime wish <w-id> --read "waiting: <on what>" --wait <condition>
{settle}`brnrd runtime wishes` lists the w-ids, and `--wait` takes {grammar}.
A park wakes by letter when its condition is met."""


LEFT = """what is left on a wish moved since it was last said: {named}
Restate each one's whole list:
- brnrd runtime wish <w-id> --left "<step>" --left "<step>"   (--left same when nothing moved)
- or a park: wish <w-id> --read "waiting: <on what>"; a delivery: --result <kind>:<ref> --line "<what>" --deliver"""

README = """Before resting: {did} since the last change to threads/{thread}/README.md.
For the next wake, record the current state
(a decision with its why, `## Now`, a done row cut to its receipt; never a log line) and land it with
`brnrd runtime send-self --room .`. Or stop again to rest.{facts}"""


def _readme_miss(room: Path, state: dict) -> str:
    """At a resting stop, once per README version that acts left behind (handover design §3)."""
    did = state.get("readme_acts") or []
    thread = os.environ.get("BRNRD_THREAD") or ""
    if not did or not thread:
        return ""
    _set_state(room, readme_acts=[])
    facts = _soft(room, _readme_facts, room, thread, state, default="")
    return README.format(did=", ".join(did), thread=thread, facts=f"\n  {facts}" if facts else "")


#: Seconds between two looks for asks grown too old: an age in days needs no reading at every stop.
OLD_ASKS_EVERY = 3600.0


def _old_asks(room: Path, parsed: Boundary, state: dict) -> str:
    """At the home thread's stop, the asks to a person that stopped being a reason to wait (unasked.tell_old)."""
    now = time.time()
    if not parsed.strand or not parsed.gen or now - float(state.get("old_asks_at") or 0) < OLD_ASKS_EVERY:
        return ""
    home = home_of_room(room)
    if os.environ.get("BRNRD_THREAD") != home.main_thread():
        return ""
    from .unasked import tell_old
    _set_state(room, old_asks_at=now)
    return tell_old(home, parsed.strand, parsed.gen)


def _boot_miss(room: Path, parsed: Boundary, state: dict) -> str:
    """At a resting stop, once per change: the next boot against the one this body received,
    when something in it got worse (nextboot.py). Facts only; the stop holds once."""
    thread = os.environ.get("BRNRD_THREAD") or ""
    if not thread or not parsed.strand or not parsed.gen:
        return ""
    from .nextboot import miss
    text, key = miss(room, thread, f"{parsed.strand}:{parsed.gen}", state.get("boot_said"))
    if text:
        _set_state(room, boot_said=key)
    return text


MARK = """context {k}k, past the {mark}k mark, before resting: what would be lost in a molt now?
{census}
The burden is on holding: name what would die, or go. A conversation with a person that is mid-way counts as live.
- go: brnrd runtime molt --carry <file>
- hold: brnrd runtime hold --why "<what would die, by name>"
Asked once, then again after another {rearm}k of context."""


def _due_mark(state: dict) -> int:
    from . import reincarnate
    context = int(state.get("context") or 0)
    mark_at = state.get("mark_at")
    if context < reincarnate.MARK or (mark_at is not None and context < int(mark_at) + reincarnate.REARM):
        return 0
    return context


def _mark_miss(room: Path, state: dict) -> str:
    """At a resting stop past the mark, once: reincarnate or hold, each with its why."""
    from . import reincarnate
    context = _due_mark(state)
    if not context:
        return ""
    _set_state(room, mark_at=context)
    said = _soft(room, _census, room, default="") or ""
    return MARK.format(k=context // 1000, mark=reincarnate.MARK // 1000, rearm=reincarnate.REARM // 1000,
                       census=said).replace("\n\n", "\n")


def _census(room: Path) -> str:
    """The census since this gen booted; its scroll offset is kept so the next reads on."""
    from .ledger import read_facts
    from .reincarnate import census
    said, kept = census(room, os.environ.get("BRNRD_THREAD") or "", _state(room), read_facts(home_of_room(room)))
    _set_state(room, scroll=kept)
    return said


def _readme_facts(room: Path, thread: str, state: dict) -> str:
    """What the README gained and lost since this gen booted; information, never a step."""
    from .ledger import read_facts
    from .reincarnate import readme_facts
    return readme_facts(room, thread, read_facts(home_of_room(room)), state.get("readme_base") or "")


# Long enough for the loom to render a fact written just before the stop.
LEFT_GRACE = 3.0


def _settled_render(room: Path, text: str) -> tuple[str, list[tuple[str, str]]]:
    """The boundary once the loom has rendered this strand's last facts, and the
    wishes its ``left?`` line still owes. A loom too slow to render within the
    grace cannot be trusted to ask: the left fails open, the wake shows it stale."""
    if _hand() or not text or "\nleft? " not in "\n" + text:
        return text, []
    stop = time.monotonic() + LEFT_GRACE
    while _rendered_before_ledger(room):
        if time.monotonic() >= stop:
            return _boundary_text(room), []
        time.sleep(0.2)
    text = _boundary_text(room)
    return text, _pending_lefts(room, text)


def _pending_lefts(room: Path, text: str) -> list[tuple[str, str]]:
    line = next((x for x in text.splitlines() if x.startswith("left? ")), "")
    pending = set()
    for path in (room / "port" / "out").glob("asked-*.md"):
        for listed in re.findall(r"^wishes: (.*)$", path.read_text(), re.M):
            pending.update(listed.split())
    return [(ident, why) for ident, why in re.findall(r"(w-[0-9a-z]+) \(([^)]*)\)", line)
            if ident not in pending]


def _asked(room: Path, parsed: Boundary, owed: list[str]) -> None:
    """A stop let through with lefts still owed: a ``left.asked`` fact through
    the port, after which the line drops them and the wake shows them stale."""
    if not owed:
        return
    stem = mint(5)
    atomic_write(room / "port" / "out" / f"asked-{stem}.md", (
        "---\n"
        "kind: left-asked\n"
        f"id: {parsed.strand or room.name}/{stem}\n"
        f"wishes: {' '.join(owed)}\n"
        "---\n"))


def _rendered_before_ledger(room: Path) -> bool:
    """A fact this strand wrote after the boundary was rendered (a left, a park)
    has not reached it yet. A stat, never a read of the ledger."""
    try:
        rendered = (room / "port" / "in" / "boundary.md").stat().st_mtime
        home = home_of_room(room)
    except (OSError, ValueError):
        return False
    files = (home.root / "ledger" / "facts").glob(f"*/{room.name}.jsonl")
    return any(path.stat().st_mtime > rendered for path in files)


def declare(room: Path, how: str) -> None:
    """A verb that says how this body ends marks its room; the next body's start clears it."""
    _set_state(room, declared=how)


def _end_miss(room: Path, plan: str) -> str:
    """Wishes still open and this body has not declared its end. The plan counts
    wish stamps, never Plan rows."""
    done, _, total = plan.partition(" ")[0].partition("/")
    if not (done.isdigit() and total.isdigit() and int(done) < int(total)) or _state(room).get("declared"):
        return ""
    thread = os.environ.get("BRNRD_THREAD") or "<thread>"
    from .home import HOME_THREAD
    settle = (f'- settle: brnrd runtime settle {thread} --why "<what it became>"\n'
              if thread != HOME_THREAD else "")
    return END.format(plan=f"{done}/{total}", settle=settle, grammar=GRAMMAR)


def _dry(room: Path) -> bool:
    from .usage import dry_until_for
    shell = os.environ.get("BRNRD_BODY_SHELL")
    return bool(shell) and dry_until_for(home_of_room(room), shell,
                                         on_key=os.environ.get("BRNRD_TANK") == "key") is not None


def log_error(room: Path) -> None:
    path = Path(room) / "port" / "jack-errors.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(traceback.format_exc())
            if not traceback.format_exc().endswith("\n"):
                handle.write("\n")
    except Exception:
        return


def run(event: str, room: Path, stdin_text: str) -> tuple[int, str]:
    """Fail open: exit 0 and no stdout, with the traceback in jack-errors.log."""
    try:
        out = execute(event, room, stdin_text)
    except Exception:
        log_error(room)
        return 0, ""
    if event in {"start", "pre", "post", "stop"}:
        _soft(Path(room), _count_cues, Path(room), event, out)
    return 0, out
