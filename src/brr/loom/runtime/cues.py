"""One cue, handed to a body: a trigger, a text, and a demand.

The goal check is the only caller. There is no cue file and no list.
A demand is refused at the stop until this body answers it.
"""

from __future__ import annotations

TRIGGER = "a new body, an unresolved goal"


def cue(trigger: str, text: str, demand: str) -> str:
    """One cue. ``trigger`` is what fired, ``text`` is what the body resolves,
    ``demand`` is the command the stop refuses until this body answers it."""
    if not all(isinstance(part, str) and part.strip() for part in (trigger, text, demand)):
        raise ValueError("a cue needs a trigger, a text and a demand")
    return f"- {text.strip()}: {demand.strip()}"


def goal_cues(home, body: str) -> str:
    """Each active goal this body has not confirmed, as one cue."""
    from .idle import active_goals

    from .ledger import read_facts

    if not body:
        return ""
    goals = active_goals(home)
    if not goals:
        return ""
    facts = read_facts(home)
    rows = []
    for goal in goals:
        if confirmed(facts, goal["id"], body):
            continue
        nxt = " ".join(goal["next"].split())
        rows.append(cue(
            TRIGGER,
            f"{goal['id']} · next: {nxt}",
            f"brnrd runtime goal {goal['id']} --confirm",
        ))
    if not rows:
        return ""
    return (f"goals to confirm for {body}, each with its command "
            "(one confirm holds for this body only):\n" + "\n".join(rows))


def confirmed(facts, goal: str, body: str) -> bool:
    return any(fact.kind == "goal.confirm" and fact.data.get("goal") == goal
               and fact.data.get("body") == body for fact in facts)


def confirm_goal(home, goal: str, by: str, body: str):
    """Record that ``by`` confirmed ``goal`` at this moment, for ``body`` only.

    Who is the fact's ``by``. When is the fact's ``at``. A second confirm of the
    same goal by the same body keeps the first.
    """
    from brr.daemon2.facts import Fact

    from .idle import active_goals

    names = [row["id"] for row in active_goals(home)]
    if goal not in names:
        shown = ", ".join(names) or "none"
        raise ValueError(f"goal {goal}: not an active goal (active: {shown})")
    if not body:
        raise ValueError("goal --confirm needs this body's boundary")
    from .ledger import append, read_facts

    facts = read_facts(home)
    for fact in facts:
        if fact.kind == "goal.confirm" and fact.data.get("goal") == goal and fact.data.get("body") == body:
            return fact
    return append(home, Fact(
        kind="goal.confirm", by=by, id=f"goal.confirm:{goal}:{body}",
        data={"goal": goal, "body": body},
    ))
