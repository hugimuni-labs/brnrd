"""Asks are a pull (requests R4): every open ask is live, moved or stale, said
at the boundary in one ``asks:`` band. One whose default came due is owed, and
stays first in the band until it is closed or restated.

All derived at every render. The band is news only when it changes
(design.md §4 of threads/requests in the self). A person's order is the
body's judgement on reading the letter, recorded with ``wish --top``; no
keyword match asks for it (prompts-remake, letter 10095).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from .ledger import LedgerView, kind_facts
from .raises import last_raise, last_raises, move, prs

BAND = 5
# The kinds that move or stale an ask; the band reads no others.
MOVES = ("letter", "wish", "pr.opened", "pr.merged")


def _projects(facts) -> bool:
    """A view that caches projections: a LedgerView, or the tick's SharedFacts.

    Keyed on LedgerView alone, every render on the checkpointed tick walked
    every letter once per open ask (2026-12-21).
    """
    return isinstance(facts, LedgerView) or hasattr(facts, "project")


def flavour(facts, ask, found: dict, room: Path | None, closed=frozenset(), *,
            raised: dict[str, datetime] | None = None) -> tuple[str, str]:
    """``(live|moved|stale, why)``: stale when its premise is gone, moved when
    something happened since it was last raised, else live."""
    parent = found.get(ask.parent)
    if parent is not None and not parent.open:
        return "stale", f"{parent.id} {parent.state}"
    if ask.thread in closed:
        return "stale", f"{ask.thread} settled"
    named = prs(ask)
    merged = sorted(str(f.data.get("number")) for f in kind_facts(facts, "pr.merged")
                    if str(f.data.get("number")) in named) if named else []
    if merged:
        return "stale", f"#{merged[0]} merged"
    since = raised.get(ask.id) if raised is not None else None
    if raised is None and room is not None:
        since = last_raise(facts, room, ask.id)
    since = since or datetime.fromisoformat(ask.born or ask.at)
    if _projects(facts):
        from .project import cached_projection
        # Each render asked every open ask to walk every letter; the answer
        # changes only with a fact of MOVES or with what the ask is matched on.
        why = cached_projection(facts, "ask-move", (ask.id, ask.parent, tuple(sorted(named)), since),
                                lambda rows: move(rows, ask, since), kinds=MOVES)
    else:
        why = move(facts, ask, since)
    return ("moved", why) if why else ("live", "")


def thread_asks(found: dict, thread: str, main: str) -> list:
    """The open asks a boundary shows: its thread's, or every thread's at the home thread."""
    return sorted((w for w in found.values() if w.sender == "resident" and w.open
                   and (thread == main or w.thread == thread)), key=lambda w: w.born or w.at)


def _age(at: str, now: datetime) -> str:
    seconds = (now - datetime.fromisoformat(at)).total_seconds()
    return f"{int(seconds // 86400)}d" if seconds >= 86400 else f"{int(seconds // 3600)}h"


def band_line(facts, found: dict, thread: str, main: str, room: Path | None = None,
              closed=frozenset(), now: datetime | None = None) -> str:
    """Put-off asks come first, then active asks ordered by flavour.
    The jack ignores the active rows’ ages when detecting a change."""
    from .wishes import _short
    now = now or datetime.fromtimestamp(time.time(), timezone.utc)
    order = {"owed": -1, "stale": 0, "moved": 1, "live": 2}
    asks = thread_asks(found, thread, main)
    if not asks:
        return ""
    at = now.timestamp()
    active, items = [], []
    for ask in asks:
        if ask.deferred(at):
            where = f" on {ask.thread}" if thread == main else ""
            items.append(f'{ask.id}{where} "{_short(ask.line, 50)}" {ask.deferral_line()}, '
                         'do not ask again before then')
        else:
            active.append(ask)
    raised = last_raises(facts, room, {ask.id for ask in active}) if room is not None and active else {}
    relevant = facts if _projects(facts) else kind_facts(facts, *MOVES)
    rows = [(ask, "owed", f"default due since {ask.default_at}: {_short(ask.default, 80)}; close or restate it")
            if 0 < ask.default_due <= at else
            (ask, *flavour(relevant, ask, found, room, closed, raised=raised)) for ask in active]
    rows.sort(key=lambda row: order[row[1]])
    shown = max(BAND, sum(row[1] == "owed" for row in rows))
    for ask, kind, why in rows[:shown]:
        where = f" on {ask.thread}" if thread == main else ""
        what = f" ({why})" if why else f" blocks {ask.parent}" if ask.parent else ""
        items.append(f'{ask.id} {kind}{what}{where} "{_short(ask.line, 50)}" {_age(ask.born or ask.at, now)}')
    more = f" · +{len(rows) - shown} more: brnrd runtime asks" if len(rows) > shown else ""
    return "asks: " + " · ".join(items) + more


def done_line(found: dict, thread: str, main: str) -> str:
    """A thread whose every request is shut is done; settle stays its own act."""
    rows = [w for w in found.values() if w.thread == thread]
    if thread == main or not rows or any(w.open for w in rows):
        return ""
    return f'done: no open request on {thread} — settle {thread} --why "<what it became>" opens the topic round'
