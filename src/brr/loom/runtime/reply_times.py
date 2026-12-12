"""Measure person letters from connector intake through display and confirmed reply."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil
from statistics import median

from .dispositions import is_person
from .ledger import kind_facts
from .letter_presence import timestamp
from .project import cached_projection, is_notice


def _id(fact):
    return str(fact.data.get("id") or fact.id)


def reply_times(facts, person):
    return cached_projection(
        facts, "reply-times", person, lambda rows: _summarize(rows, person),
        kinds=("source", "letter", "shown", "letter.read", "body.started", "speech"),
    )


def _summarize(facts, person):
    messages = _message_times(facts, person)
    return messages, daily_times(messages)


def _message_times(facts, person):
    sources = {f.id: f for f in kind_facts(facts, "source")}
    letters = kind_facts(facts, "letter")
    inbound = {_id(f): f for f in letters if is_person(f) and f.data.get("from") == f"person:{person}"}
    starts = {(f.data.get("strand"), f.data.get("gen")): timestamp(f) for f in kind_facts(facts, "body.started")}
    intake, channels, reads, replies, sent = {}, {}, {}, {}, {}
    for ident, letter in inbound.items():
        source = sources.get(letter.data.get("cites"))
        intake[ident] = timestamp(source or letter)
        channels[ident] = source.data.get("channel") if source else None

    def record(times, ident, at):
        if ident not in inbound and isinstance(ident, str):
            ident = f"letter:{ident}"
        if ident in intake and at >= intake[ident]:
            times[ident] = min(at, times.get(ident, at))

    for fact in kind_facts(facts, "shown", "letter.read", "speech"):
        d = fact.data
        if fact.kind == "letter.read":
            record(reads, d.get("letter"), timestamp(fact))
        elif fact.kind == "speech":
            if fact.by.startswith("loom:") and d.get("state") == "sent":
                at = timestamp(fact)
                key = d.get("key")
                sent[key] = min(at, sent.get(key, at))
        else:
            start = starts.get((d.get("strand"), d.get("gen")))
            if (wait := d.get("wait")) and start is not None:
                at = max(start, wait["boundary_at"])
                for row in wait["letters"]:
                    record(reads, row["letter"], at)
            for ident in d.get("read") or ():
                record(reads, ident, timestamp(fact))

    for fact in letters:
        if not fact.by.startswith("strand:") or is_notice(fact) or _id(fact) not in sent:
            continue
        parent = fact.data.get("re")
        if not isinstance(parent, str):
            continue
        if parent not in inbound:
            parent = f"letter:{parent}"
        if channels.get(parent) and fact.data.get("to") == channels[parent]:
            record(replies, parent, sent[_id(fact)])

    return {
        ident: {
            "day": datetime.fromtimestamp(at, timezone.utc).date().isoformat(),
            "intake_to_read": round(reads[ident] - at, 3) if ident in reads else None,
            "read_to_reply": round(replies[ident] - reads[ident], 3)
            if ident in replies and ident in reads and replies[ident] >= reads[ident] else None,
            "replied": ident in replies,
        }
        for ident, at in intake.items()
    }


def daily_times(messages, limit=7):
    """Cohort by intake date in UTC. Report coverage with each distribution."""
    if not messages:
        return []
    days = defaultdict(list)
    for row in messages.values():
        days[row["day"]].append(row)

    def stats(rows, key):
        values = sorted(row[key] for row in rows if row[key] is not None)
        return {"n": len(values), "median": median(values) if values else None,
                "p90": values[ceil(len(values) * 0.9) - 1] if values else None}

    latest = datetime.fromisoformat(max(days)).date()
    dates = ((latest - timedelta(days=i)).isoformat() for i in range(limit))
    return [
        {"day": day, "messages": len(days[day]),
         "intake_to_read": stats(days[day], "intake_to_read"),
         "read_to_reply": stats(days[day], "read_to_reply")}
        for day in dates
    ]
