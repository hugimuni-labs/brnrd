"""Time enters ownership as an observation on an accepted letter."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from brr.daemon2.facts import Fact

from .home import Home
from .ledger import LedgerView, append, kind_facts
from .project import fold

_INSTANT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_DURATION = re.compile(r"^\+(\d+)([mhd])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}

def parse_instant(value: str) -> datetime | None:
    if not isinstance(value, str) or not _INSTANT.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def stored_when(text: str, now: datetime | None = None) -> str:
    """The absolute instant to store on a letter."""
    text = text.strip()
    if parse_instant(text) is not None:
        return text
    match = _DURATION.fullmatch(text)
    if match is None:
        raise ValueError(
            "send --at: expected YYYY-MM-DDTHH:MM:SSZ, +<n>m, +<n>h, +<n>d"
        )
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        delta = timedelta(**{_UNITS[match.group(2)]: int(match.group(1))})
        return (now + delta).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OverflowError:
        raise ValueError("send --at: duration is outside the supported calendar") from None


def observe_due(home: Home, facts: list, armed: bool) -> list:
    """Check only held facts; only the router-lease holder writes observations.

    An ordinary tick reads no file or git here. A newly due letter uses the
    ledger's normal durable append, with an id derived from the letter.
    """
    if not armed:
        return facts
    from .project import cached_projection
    now = datetime.now(timezone.utc)
    def schedule(rows):
        seen = {f.id for f in kind_facts(rows, "letter.due")}
        handled = fold(rows).handled
        return [(f.id, due) for f in kind_facts(rows, "letter")
                if f.id not in handled and f"due:{f.id}" not in seen
                and (due := parse_instant(f.data.get("at"))) is not None]
    scheduled = cached_projection(facts, "due-schedule", (), schedule)
    passed = {ident for ident, due in scheduled if due <= now}
    if not passed:
        return facts
    state = fold(facts)
    for letter in state.accepted:
        if letter.kind != "letter" or letter.id not in passed or letter.id in state.handled:
            continue
        stored = append(home, Fact(
            kind="letter.due", by=f"loom:{home.install_id()}", id=f"due:{letter.id}",
            data={"letter": letter.id}, after=(letter.id,),
        ))
        facts.append(stored)
    if isinstance(facts, LedgerView):
        for ident in passed:
            facts.timed.pop(ident, None)
    return facts
