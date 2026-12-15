"""One cue, handed to a body: a trigger, a text, and a demand.

The goal check is the only caller. There is no cue file and no list.
The text leads with the acts that move a goal; the demand ends it, the exit
for a route that only waits. The stop holds the body until it makes one.
"""

from __future__ import annotations

import time

from .refusals import MARK

#: An attempt started or judged within this many seconds keeps its goal from being stuck.
FRESH = 3 * 86400.0

TRIGGER = "a new body, an unresolved goal"
ACTS = ("Which matters most now, and what is its next move? Make it and record it: "
        'a pick (wish <w-id> --pick "<why>"), '
        "an attempt (wish <w-id> --goal <goal> --because … --expect … --by … --cost …), "
        "a judgement of one due, or, when the route only waits,")
DEMAND = 'goal <id> --confirm --why "<what it waits on and on whom>"'


def cue(trigger: str, text: str, demand: str) -> str:
    """One cue. ``trigger`` is what fired, ``text`` is the line the body reads,
    ``demand`` ends that line: the last act, the one that only records a wait."""
    if not all(isinstance(part, str) and part.strip() for part in (trigger, text, demand)):
        raise ValueError("a cue needs a trigger, a text and a demand")
    return f"{text.strip()} {demand.strip()}"


def _rows(home, facts) -> tuple[list[dict], dict]:
    """The active goals as the tree derives them (``trying``, ``judged``), and the told wishes."""
    from .board import goal_progress
    from .idle import active_goals
    from .wishes import told

    found = told(facts)
    return goal_progress(active_goals(home), found, {}), found


def _stuck(row: dict, found: dict, now: float | None = None) -> str:
    """Why a goal is stuck: empty when it has an open attempt (the ``trying`` list the tree renders) or
    one started or judged within ``FRESH``; else the date of its last attempt act, or ``never``."""
    from .idle import _epoch

    if row.get("trying"):
        return ""
    now = time.time() if now is None else now
    acts = []
    for wish in found.values():
        for attempt in wish.attempts:
            if attempt["goal"] == row["id"]:
                acts += [attempt["at"], *([attempt["judged"]["at"]] if attempt.get("judged") else [])]
    if not acts:
        return "never"
    last = max(acts)
    return "" if now - _epoch(last) <= FRESH else last[:10]


def _unstuck_demand(goal: str) -> str:
    """The act that clears a stuck goal: an attempt linked to it."""
    return f"wish <w-id> --goal {goal} --because … --expect … --by … --cost …"


def goal_cues(home, body: str) -> str:
    """One cue for the home thread's body, then every goal still unresolved for it and its next, one per line."""
    if not body or ":" not in body:
        return ""
    from .ledger import read_facts

    facts = read_facts(home)
    rows, found = _rows(home, facts)
    stuck_since = {row["id"]: _stuck(row, found) for row in rows}
    open_rows = [row for row in rows if not resolved(facts, body, row["id"], found, stuck_since[row["id"]])]
    if not open_rows:
        return ""
    lines = []
    for row in open_rows:
        since = stuck_since[row["id"]]
        stuck = ""
        if since:
            stuck = ("stuck: no open attempt ever, a confirm is refused" if since == "never"
                     else f"stuck: no open attempt since {since}, a confirm is refused")
        lines.append(f"- {row['id']} · " + (f"{stuck} · " if stuck else "")
                     + f"next: {' '.join(row['next'].split())}")
    return "\n".join([cue(TRIGGER, f"goals for {body}. {ACTS}", DEMAND), *lines])


def _started(facts, strand: str, gen: str) -> str:
    """When this generation's lease began. An earlier act belongs to the previous body."""
    found = [fact.at for fact in facts if fact.kind == "lease"
             and str(fact.data.get("strand")) == strand and str(fact.data.get("gen")) == gen]
    return max(found) if found else ""


def resolved(facts, body: str, goal: str, found: dict, stuck: str = "") -> bool:
    """This goal is settled for this body: its own confirm (never on a stuck goal), an attempt linked to
    it, a verdict on a wish linked to it, or a pick of one."""
    strand, _, gen = body.rpartition(":")
    if not strand or not gen:
        return False
    if not stuck and any(fact.kind == "goal.confirm" and fact.data.get("body") == body
                         and fact.data.get("goal") == goal
                         and str(fact.data.get("why") or "").strip() for fact in facts):
        return True
    started = _started(facts, strand, gen)
    if not started:
        return False
    by = f"strand:{strand}"
    for fact in facts:
        if fact.by != by or fact.at < started:
            continue
        if fact.kind == "wish.goal":
            if str(fact.data.get("goal") or "").strip() == goal:
                return True
        elif fact.kind in ("wish.pick", "wish.judged"):
            wish = found.get(str(fact.data.get("wish") or ""))
            if wish is not None and wish.goal == goal:
                return True
    return False


def confirm_goal(home, goal: str, by: str, body: str, why: str, now: float | None = None):
    """Record that ``by`` confirmed ``goal`` for ``body``, with why.

    Who is the fact's ``by``. When is the fact's ``at``. Why is what the
    route waits on and on whom: a move is recorded by its own act. A goal with no
    open attempt, and none started or judged in 3 days, is refused. A second
    confirm of the same goal by the same body keeps the first. Another goal is
    its own fact.
    """
    from brr.daemon2.facts import Fact

    from .idle import active_goals

    if not isinstance(why, str) or not why.strip():
        raise ValueError(DEMAND)
    names = [row["id"] for row in active_goals(home)]
    if goal not in names:
        shown = ", ".join(names) or "none"
        raise ValueError(f"goal {goal}: not an active goal (active: {shown})")
    if not body:
        raise ValueError("goal --confirm needs this body's boundary")
    from .ledger import append, read_facts

    facts = read_facts(home)
    for fact in facts:
        if (fact.kind == "goal.confirm" and fact.data.get("goal") == goal
                and fact.data.get("body") == body):
            return fact
    rows, found = _rows(home, facts)
    row = next(row for row in rows if row["id"] == goal)
    if since := _stuck(row, found, now):
        when = "ever" if since == "never" else f"since {since}"
        raise ValueError(
            f"goal {goal}: no open attempt {when}, and none started or judged in the last 3 days. "
            f"A wait does not clear a stuck goal; an attempt does.{MARK}brnrd runtime {_unstuck_demand(goal)}")
    return append(home, Fact(
        kind="goal.confirm", by=by, id=f"goal.confirm:{goal}:{body}",
        data={"goal": goal, "body": body, "why": why.strip()},
    ))
