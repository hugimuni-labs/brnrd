"""Failed-start quota evidence is scoped to a core, independent of shell gauges."""

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from brr.runner_failures import QUOTA_EXHAUSTED, classify_failure
from .ledger import LedgerView, kind_facts


def _clock_reset(tail, now):
    match = re.search(
        r"resets?\s+(?:(?P<month>[A-Za-z]{3})\s+(?P<day>\d{1,2})\s+)?"
        r"(?:at\s+)?(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>am|pm)\b"
        r"(?:\s*\((?P<zone>[^)]+)\))?", tail, re.I)
    if not match or int(match["hour"]) not in range(1, 13) or int(match["minute"] or 0) > 59:
        return None
    try:
        local = (datetime.fromtimestamp(now, ZoneInfo(match["zone"])) if match["zone"]
                 else datetime.fromtimestamp(now).astimezone())
        hour = int(match["hour"]) % 12 + (12 if match["half"].lower() == "pm" else 0)
        reset = local.replace(hour=hour, minute=int(match["minute"] or 0), second=0, microsecond=0)
        if match["month"]:
            month = ("jan feb mar apr may jun jul aug sep oct nov dec".split()
                     .index(match["month"].lower()) + 1)
            year = local.year + (1 if local.month == 12 and month == 1 else
                                 -1 if local.month == 1 and month == 12 else 0)
            reset = reset.replace(year=year, month=month, day=int(match["day"]))
        elif reset.timestamp() <= now:
            reset += timedelta(days=1)
        return reset.timestamp() if reset.timestamp() > now else None
    except (ValueError, ZoneInfoNotFoundError):
        return None


def _latest_limit(facts, shell, core):
    leases = {(f.data.get("strand"), f.data.get("gen")): (f.data.get("shell"), f.data.get("core"))
              for f in kind_facts(facts, "lease")}
    for fact in reversed(kind_facts(facts, "attempt.ended")):
        evidence = fact.data.get("evidence", {})
        limit = evidence.get("core_limit")
        if limit and (limit["shell"], limit["core"]) == (shell, core):
            cleared = f"core.refilled:{fact.id}"
            if (cleared in facts.by_id if isinstance(facts, LedgerView)
                    else any(f.id == cleared for f in kind_facts(facts, "core.refilled"))):
                return None
            return dict(limit, refusal=fact.id,
                        refused_at=limit.get("refused_at") or datetime.fromisoformat(fact.at).timestamp())
        if (leases.get((fact.data.get("strand"), fact.data.get("gen"))) == (shell, core)
                and any(value is not None for value in evidence.get("first_word_s", {}).values())):
            # A completed run proves the core recovered, including a manual probe.
            return None
    return None


def _week(gauge, now):
    from .usage import _reset

    if not gauge or gauge.get("error"):
        return None
    weeks = [(_reset(window), window.get("left_pct"))
             for window in gauge.get("windows", [])
             if re.search(r"week|7d", str(window.get("name", "")), re.I)]
    return min((week for week in weeks if not week[0] or week[0] > now),
               key=lambda week: week[0] or float("inf"), default=None)


def refilled(limit, gauge, now):
    if (gauge or {}).get("at", 0) <= limit["refused_at"]:
        return False
    week = _week(gauge, now)
    if week is None:
        return False
    reset, left = week
    baseline = limit.get("week_left")
    # Providers can recompute the same reset a few seconds later.
    if limit.get("reset_cap") and reset > limit["reset_cap"] + 3600:
        return True
    # Old rows have no baseline. A confirmed full week after the refusal
    # invalidates those rows once; new rows require comparable observations.
    if "week_left" not in limit:
        return left == 100
    return (isinstance(baseline, (int, float)) and isinstance(left, (int, float))
            and left >= baseline + 5)


def limit_evidence(facts, strand, gen, tail, *, home=None):
    if classify_failure(detail=tail) != QUOTA_EXHAUSTED:
        return {}
    lease = next((f for f in reversed(kind_facts(facts, "lease"))
                  if f.data.get("strand") == strand and f.data.get("gen") == gen), None)
    if not lease:
        return {}
    shell, core = lease.data["shell"], lease.data["core"]
    now = time.time()
    from .usage import reading
    gauge = reading(home, shell, cached_only=True) if home is not None else None
    previous = _latest_limit(facts, shell, core)
    if previous and ((previous.get("known_reset") and previous["until"] <= now)
                     or previous.get("reset_cap", float("inf")) <= now
                     or refilled(previous, gauge, now)):
        previous = None
    count = int(previous.get("count", 1)) + 1 if previous else 1
    spell = previous.get("spell") if previous else None
    stated = _clock_reset(tail, now)
    week = _week(gauge, now)
    reset, left = week if week else (0, None)
    cap = reset or None
    if cap is None and previous and previous.get("reset_cap", 0) > now:
        cap = previous["reset_cap"]
    delay = min(900 * 2 ** min(count - 1, 10), 7 * 86400)
    until = stated or now + delay
    if cap is not None:
        until = min(until, cap)
    return {"core_limit": {"shell": shell, "core": core, "until": until,
                           "count": count, "spell": spell or f"{strand}:{gen}",
                           "known_reset": stated is not None, "refused_at": now,
                           "week_left": left,
                           **({"reset_cap": cap} if cap else {}),
                           "source": lease.data.get("body_source", "lease")}}


def dry_core(facts, shell, core):
    """Latest core refusal; quiet ticks use an indexed, revision-bound cache."""
    if isinstance(facts, LedgerView):
        revision = (len(facts.by_kind["attempt.ended"]), len(facts.by_kind["core.refilled"]))
        key = ("core-limit", shell, core)
        prior = facts.cache.get(key)
        if prior is None or prior[0] != revision:
            prior = (revision, _latest_limit(facts, shell, core))
            facts.cache[key] = prior
        limit = prior[1]
    else:
        limit = _latest_limit(facts, shell, core)
    return limit if limit and limit["until"] > time.time() else None


def reconcile_limit(home, facts, shell, core, gauge, now):
    """Clear a proven refusal durably, so spending after a refill cannot revive it."""
    limit = dry_core(facts, shell, core)
    if not limit or not refilled(limit, gauge, now):
        return limit
    from .loom import _record
    refusal = limit["refusal"]
    facts.append(_record(home, "core.refilled", {"shell": shell, "core": core, "refusal": refusal},
                         f"core.refilled:{refusal}"))
    return None


def next_core(facts, shell, core, *, home=None):
    """Strongest remaining bundled core on the same subscription, below this core."""
    from brr.runner_cores import all_cores
    entries = [e for e in all_cores().values() if e["shell"] == shell and e.get("model")]
    rank = next((e.get("cost_rank") for e in entries if e["model"] == core), None)
    if rank is None:
        return None
    from .usage import reading
    gauge = reading(home, shell, cached_only=True) if home is not None else None
    now = time.time()
    for entry in sorted(entries, key=lambda e: e.get("cost_rank") or 0, reverse=True):
        model = entry["model"]
        if (entry.get("cost_rank") or 0) < rank and not reconcile_limit(home, facts, shell, model, gauge, now):
            return shell, model
    return None
