"""Advisory computer presence. Never used to decide authority."""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

from .gitlease import ALIVE, LEDGERS

AWAKE_SECONDS = 300


def names(facts):
    result = {}
    for fact in facts:
        if fact.kind == "machines.name" and fact.data.get("install"):
            result[str(fact.data["install"])] = str(fact.data["name"])
    return result


def last_fact(facts, install):
    rows = [f for f in facts if f.by == f"loom:{install}"
            or (f.hlc is not None and f.hlc[2] == install)]
    def timestamp(fact):
        at = datetime.fromisoformat(fact.at)
        return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()
    return max((timestamp(f) for f in rows), default=None)


def status(gate, facts, install, *, now=None):
    now = time.time() if now is None else now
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
