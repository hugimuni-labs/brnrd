"""A time for the person reading, on the machine's own clock.

The ledger, the self and the body's wake keep Z. What a person reads (a notice, a
CLI refusal, the time the loom will next wake) is told in the zone of the machine
the loom runs on, with the zone named, so "by about 14:03" is never a guess about
which clock. ``TZ`` decides the zone, as it does for every other program there.
"""

from __future__ import annotations

from datetime import datetime, timezone


def local(when: datetime | float | int) -> datetime:
    """``when`` (an instant or an epoch) on the machine's clock, zone attached."""
    if isinstance(when, datetime):
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        return when.astimezone()
    return datetime.fromtimestamp(when).astimezone()


def person_time(when: datetime | float | int, fmt: str = "%H:%M") -> str:
    """``when`` formatted on the machine's clock, followed by the zone's name: ``08:00 CET``."""
    at = local(when)
    return f"{at.strftime(fmt)} {at.tzname() or at.strftime('%z')}"


def beside_z(when: datetime | float | int, fmt: str = "%H:%M") -> str:
    """`` (08:00 CET)`` for a Z line a person also reads, or ``""`` where the machine runs on UTC."""
    at = local(when)
    if not at.utcoffset():
        return ""
    return f" ({person_time(at, fmt)})"
