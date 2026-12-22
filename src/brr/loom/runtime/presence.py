"""Advisory computer presence. Never used to decide authority."""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

from .gitlease import ALIVE, LEDGERS
from .ledger import kind_facts

AWAKE_SECONDS = 300
wall_clock = time.time
POLL_FRESH_SECONDS = 240  # Two follower beat intervals; stale observations say nothing.


def names(facts):
    result = {}
    for fact in kind_facts(facts, "machines.name"):
        if fact.data.get("install"):
            result[str(fact.data["install"])] = str(fact.data["name"])
    return result


def last_fact(facts, install):
    if hasattr(facts, "latest_install_at"):
        return facts.latest_install_at(install)
    rows = [f for f in facts if f.by == f"loom:{install}"
            or (f.hlc is not None and f.hlc[2] == install)]
    def timestamp(fact):
        at = datetime.fromisoformat(fact.at)
        return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()
    return max((timestamp(f) for f in rows), default=None)


def status(gate, facts, install, *, now=None):
    if gate is None or gate.polled is None or not 0 <= gate.clock() - gate.polled < POLL_FRESH_SECONDS:
        return "unobserved", None
    if ALIVE + install in getattr(gate, "alive_pending", ()):
        return "unobserved", None
    now = wall_clock() if now is None else now
    lease = gate.view("inbox") if gate else None
    if lease and lease.get("holder") == install and not lease.get("expired"):
        return "awake", now
    seen = gate.seen.get(ALIVE + install) if gate else None
    try:
        at = float(seen.body["at"])
        if not math.isfinite(at):
            raise ValueError("nonfinite presence")
    except (AttributeError, KeyError, TypeError, ValueError):
        return "unknown", last_fact(facts, install)
    at = max(at, last_fact(facts, install) or at)
    return ("awake" if now - min(at, now) < AWAKE_SECONDS else "asleep"), at


def resolve(name, facts, gate, local):
    known = names(facts)
    reachable = {local}
    if gate:
        reachable.update(ref[len(LEDGERS):] for ref in gate.seen if ref.startswith(LEDGERS))
    matches = [install for install, value in known.items() if value.casefold() == name.casefold()]
    if len(matches) == 1 and matches[0] in reachable:
        return matches[0]
    available = ", ".join(sorted(value for install, value in known.items() if install in reachable)) or "none"
    old = []
    for install in matches:
        if install not in reachable:
            at = last_fact(facts, install)
            old.append(f"{known[install]} last seen {stamp(at)}")
    reason = "ambiguous" if len(matches) > 1 else "unreachable" if matches else "unknown"
    raise ValueError(f"send: {reason} computer {name!r}" + ("; " + "; ".join(old) if old else "")
                     + f"; available computers: {available}")


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ") if at is not None else "unknown"


def notify_waiting(home, facts, gate, inventory, pins, install):
    """Cheap until an unreported foreign pin needs a presence judgement."""
    from .home import notice_id
    from .lifecycle import CLOSED
    candidates = [(thread, row, pins[thread]) for thread, row in inventory.items()
                  if row.get("status") not in CLOSED and pins.get(thread) not in (None, install)]
    if not candidates:
        return
    has_id = facts.has_id if hasattr(facts, "has_id") else lambda ident: any(f.id == ident for f in facts)
    candidates = [(thread, row, pin) for thread, row, pin in candidates
                  if not has_id(notice_id("computer-waiting", thread))]
    if not candidates:
        return
    judged = [(thread, row, pin, *status(gate, facts, pin)) for thread, row, pin in candidates]
    judged = [row for row in judged if row[3] in {"asleep", "unknown"}]
    if not judged:
        return
    grants = {f.data.get("strand"): f.data.get("thread") for f in kind_facts(facts, "lease")}
    started = {grants.get(f.data.get("strand")) for f in kind_facts(facts, "body.started")}
    known = names(facts)
    from .loom import notice
    for thread, row, pin, condition, at in judged:
        if thread in started:
            continue
        computer = known.get(pin, pin)
        wording = (f"{computer} is asleep; last seen at {stamp(at)}."
                   if condition == "asleep" else f"{computer}: last heard from at {stamp(at)}.")
        opener = str(row.get("opened-by", "")).removeprefix("thread:")
        notice(home, facts, "computer-waiting", thread, wording,
               "The work waits for that computer; it will not move elsewhere.", thread=opener)
