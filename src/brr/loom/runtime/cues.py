"""One cue, handed to a body: a trigger, a text, and a demand.

The goal check is the only caller. There is no cue file and no list.
The text leads with the acts that move a goal; the demand ends it, the exit
for a route that only waits. The stop holds the body until it makes one.
"""

from __future__ import annotations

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


def goal_cues(home, body: str) -> str:
    """One cue for the home thread's body, then every active goal and its next, one per line."""
    from .idle import active_goals
    from .ledger import read_facts

    if not body or ":" not in body:
        return ""
    facts = read_facts(home)
    if resolved(facts, body):
        return ""
    goals = active_goals(home)
    if not goals:
        return ""
    rows = [f"- {goal['id']} · next: {' '.join(goal['next'].split())}" for goal in goals]
    return "\n".join([cue(TRIGGER, f"goals for {body}. {ACTS}", DEMAND), *rows])


def _started(facts, strand: str, gen: str) -> str:
    """When this generation's lease began. An earlier act belongs to the previous body."""
    found = [fact.at for fact in facts if fact.kind == "lease"
             and str(fact.data.get("strand")) == strand and str(fact.data.get("gen")) == gen]
    return max(found) if found else ""


def resolved(facts, body: str) -> bool:
    """This body already picked, linked an attempt, judged one, or confirmed with why."""
    strand, _, gen = body.rpartition(":")
    if not strand or not gen:
        return False
    if any(fact.kind == "goal.confirm" and fact.data.get("body") == body
           and str(fact.data.get("why") or "").strip() for fact in facts):
        return True
    started = _started(facts, strand, gen)
    if not started:
        return False
    by = f"strand:{strand}"
    for fact in facts:
        if fact.by != by or fact.at < started:
            continue
        if fact.kind == "wish.pick":
            return True
        goal = str(fact.data.get("goal") or "").strip()
        if fact.kind == "wish.goal" and goal and goal != "none":
            return True
        if fact.kind == "wish.judged":
            return True
    return False


def confirm_goal(home, goal: str, by: str, body: str, why: str):
    """Record that ``by`` confirmed ``goal`` for ``body``, with why.

    Who is the fact's ``by``. When is the fact's ``at``. Why is what the
    route waits on and on whom: a move is recorded by its own act. A second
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
    return append(home, Fact(
        kind="goal.confirm", by=by, id=f"goal.confirm:{goal}:{body}",
        data={"goal": goal, "body": body, "why": why.strip()},
    ))
