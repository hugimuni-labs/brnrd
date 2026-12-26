"""One cue, handed to a body: a trigger, a text, and a demand.

The goal check is the only caller. There is no cue file and no list.
The text leads with the acts that move a goal; the demand ends it, the exit
for a route that only waits. The stop holds the body until it makes one.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone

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


def _confirms(facts, body: str) -> dict:
    """This body's confirms by goal."""
    return {fact.data.get("goal"): fact for fact in facts if fact.kind == "goal.confirm"
            and fact.data.get("body") == body and str(fact.data.get("why") or "").strip()}


def resolved(facts, body: str, goal: str, found: dict, stuck: str = "") -> bool:
    """This goal is settled for this body: its own confirm (never on a stuck goal), an attempt linked to
    it, a verdict on a wish linked to it, or a pick of one."""
    return (not stuck and goal in _confirms(facts, body)) or _acted(facts, body, goal, found)


def _acted(facts, body: str, goal: str, found: dict) -> bool:
    """This body moved the goal: an attempt linked to it, a verdict on a wish linked to it, or a pick of one."""
    strand, _, gen = body.rpartition(":")
    if not strand or not gen:
        return False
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


def _person_named(why: str, names) -> set[str]:
    """Who a confirm waits on: the names in it, or every name when it says only a pronoun or "the person"."""
    from .idle import WAITS_ON

    said = {name for name in names if re.search(rf"\b{re.escape(name)}\b", why, re.IGNORECASE)}
    return said or (set(names) if re.search(rf"\b(?:{WAITS_ON})\b", why, re.IGNORECASE) else set())


def _fuel_ahead(home, facts, now: float | None) -> str:
    """The home seat's week in words when it is ahead of pace, else empty. An unknown gauge is not ahead."""
    from . import idle
    from .config import load_config
    from .loom import pace_shell
    from .usage import last_reading

    shell = pace_shell(facts, load_config(home.root), home.main_thread())
    value = last_reading(home, shell) if shell else None
    share = idle.share_for(home, shell)
    return f"{shell} {idle.pace(value, now, share=share)}" if idle.ahead(value, now, share=share) else ""


def _worker_on_a_goal(home, facts, main: dict, found: dict, goals: set[str]) -> bool:
    """A thread the home thread opened has a body now, on an open wish that serves an active goal.

    Read from the lease, not the room: a body behind the wall cannot open another room's lock.
    """
    from .board import goal_held
    from .lifecycle import CLOSED
    from .project import fold

    held = {thread for thread in fold(facts).holder
            if main.get(thread, {}).get("opened-by") == f"thread:{home.main_thread()}"
            and main[thread].get("status") not in CLOSED}
    return any(wish.open and wish.thread in held and goal_held(wish, found) in goals for wish in found.values())


def _all_on_one_person(home, facts, rows, found: dict, goal: str, body: str, why: str, now: float | None) -> str:
    """Why this confirm is refused, or empty: with it, every active goal would only wait on one person
    while the week's fuel is ahead of pace, and this body tried nothing (w-noz3m01tyukx).

    Rest stays open to a seat whose every goal has a fresh ask on the board (``unasked.fresh``), whose worker is on a goal,
    or whose fuel is not ahead; and to any seat that says what it tried.
    """
    from . import unasked
    from .lifecycle import main_snapshot
    from .wishes import waits_on

    ids = [row["id"] for row in rows]
    said = {name: fact.data for name, fact in _confirms(facts, body).items()}
    if any(name != goal and name not in said for name in ids):
        return ""  # not the last one: another goal is still open, or was moved by an act
    if any(data.get("tried") for data in said.values()) or any(_acted(facts, body, name, found) for name in ids):
        return ""
    whys = {**{name: str(said[name]["why"]) for name in ids if name in said}, goal: why}
    names = unasked.people(facts)
    common = set.intersection(*(_person_named(text, names) for text in whys.values()))
    if not common or not (pace := _fuel_ahead(home, facts, now)):
        return ""
    main = main_snapshot(home)
    from .board import goal_progress
    when = None if now is None else datetime.fromtimestamp(now, timezone.utc)
    asks = {row["id"]: [found[ask["wish"]] for ask in row["asks"]] + unasked.cited_asks(found, whys[row["id"]])
            for row in goal_progress(rows, found, waits_on(found, main), now=now, facts=facts)}
    young = unasked.fresh(facts, [ask for some in asks.values() for ask in some], when)
    bare = [name for name in ids if not any(ask.id in young for ask in asks[name])]
    if not bare or _worker_on_a_goal(home, facts, main, found, set(ids)):
        return ""
    return (
        f"goal {goal}: with this, every active goal ({', '.join(ids)}) only waits on {', '.join(sorted(common))}, "
        f"and there is fuel for a move ({pace}). No open ask shows them that {', '.join(bare)} waits on them"
        + (f" (too old to count: {', '.join(old)})" if (old := [a.id for name in bare for a in asks[name]]) else "")
        + ".\n"
        "One of these, on any one goal, then this confirm passes or is not needed: "
        'a pick (wish <w-id> --pick "<why>"), an attempt '
        "(wish <w-id> --goal <goal> --because … --expect … --by … --cost …), "
        f"the ask {bare[0]} waits on (ask \"<what you need>?\" --for <w-id> --rec \"…\"), "
        "or the move you tried and what stopped it, which the next wake reads:"
        f'{MARK}brnrd runtime goal {goal} --confirm --why "<what it waits on and on whom>" '
        '--tried "<the move, and what stopped it>"')


def tried_line(facts, goal: str, now: float) -> str:
    """The goal's newest ``--tried``, for ``FRESH`` seconds: a wake knows what the last body ran into."""
    from .idle import _epoch
    from .ledger import kind_facts
    from .wishes import _short

    rows = [fact for fact in kind_facts(facts, "goal.confirm")
            if fact.kind == "goal.confirm" and fact.data.get("goal") == goal and fact.data.get("tried")]
    last = max(rows, key=lambda fact: fact.at, default=None)
    if last is None or now - _epoch(last.at) > FRESH:
        return ""
    return f"  tried · {last.at[:16].replace('T', ' ')}Z: {_short(' '.join(last.data['tried'].split()), 200)}"


def confirm_goal(home, goal: str, by: str, body: str, why: str, now: float | None = None,
                 tried: str | None = None):
    """Record that ``by`` confirmed ``goal`` for ``body``, with why.

    Who is the fact's ``by``. When is the fact's ``at``. Why is what the
    route waits on and on whom: a move is recorded by its own act. A goal with no
    open attempt, and none started or judged in 3 days, is refused. So is the
    confirm that would leave every goal waiting on one person with fuel to spare
    (``_all_on_one_person``), unless ``tried`` says what this body tried. A second
    confirm of the same goal by the same body keeps the first. Another goal is
    its own fact.
    """
    from brr.daemon2.facts import Fact

    from .idle import active_goals

    if not isinstance(why, str) or not why.strip():
        raise ValueError(DEMAND)
    if tried is not None and not tried.strip():
        raise ValueError('goal --tried names the move you tried and what stopped it: --tried "<the move, and what stopped it>"')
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
            if tried is not None and fact.data.get("tried") != tried.strip():
                raise ValueError(f"goal {goal}: already confirmed by this body, and the first confirm stands; "
                                 "put --tried on the confirm of a goal still open")
            return fact
    rows, found = _rows(home, facts)
    row = next(row for row in rows if row["id"] == goal)
    if since := _stuck(row, found, now):
        when = "ever" if since == "never" else f"since {since}"
        raise ValueError(
            f"goal {goal}: no open attempt {when}, and none started or judged in the last 3 days. "
            f"A wait does not clear a stuck goal; an attempt does.{MARK}brnrd runtime {_unstuck_demand(goal)}")
    if tried is None and (message := _all_on_one_person(home, facts, rows, found, goal, body, why, now)):
        raise ValueError(message)
    return append(home, Fact(
        kind="goal.confirm", by=by, id=f"goal.confirm:{goal}:{body}",
        data={"goal": goal, "body": body, "why": why.strip(), **({"tried": tried.strip()} if tried else {})},
    ))
