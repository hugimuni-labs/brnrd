"""A fresh body of the home thread reads every active goal whole; after a molt it then picks what to do.

The body is new and has sunk nothing; what it used to read first was the last body's "next: do X"
(a carry, or the README's Now), with the goals folded to "unchanged, whole in goals/" (w-cadiwhazs6rq).
So the first wake of a gen prints the goals above both. A body handed a carry is also asked for one
recorded choice, and its first rest waits for it: the carry is what would choose for it. A body booted
cold on a letter answers it and may rest; asking all of them, some 30 a day, would teach empty picks.
A letter that reaches a warm body builds no wake, and once the body has rested the question is not put
again. Workers have their wish instead.
"""

from __future__ import annotations

TITLE = "## Goals, whole\n"
DEMAND = ('wish <w-id> --pick "<why>", an attempt '
          "(wish <w-id> --goal <goal> --because … --expect … --by … --cost …), or a goal's new now:, landed")
ASK = f"You are a fresh body: from these, pick what to do next and record it: {DEMAND}."
#: Closes the line above the carry, in place of its colon.
CANDIDATE = " by your predecessor, whose next step is one candidate for your pick:"
#: What :func:`miss` reads of the ledger.
KINDS = ("lease", "wish.pick", "wish.goal", "reincarnate")


def section(goal_rows: list[str], *, molted: bool) -> str:
    """The goals whole, under the one ask when a carry was handed over; ``""`` when no goal is active."""
    return TITLE + (ASK + "\n" if molted else "") + "".join(f"{row}\n" for row in goal_rows) if goal_rows else ""


def handed(facts, thread: str, gen: int) -> bool:
    """The body before this gen molted with a carry (the reading of ``loom._handover``)."""
    before = {f.data.get("strand") for f in facts if f.kind == "lease"
              and f.data.get("thread") == thread and f.data.get("gen") == gen - 1}
    return any(f.kind == "reincarnate" and f.data.get("gen") == gen - 1 and f.data.get("strand") in before
               and f.data.get("carry") for f in facts)


def framed(gone: str) -> str:
    """``since_gone``'s text with the carry named as the predecessor's."""
    first, newline, rest = gone.partition("\n")
    return first.removesuffix(":") + CANDIDATE + newline + rest if first.endswith("Carried across:") else gone


def decided(home, facts, strand: str, gen: int) -> bool:
    """This gen recorded a pick, started an attempt, or landed a goal's ``now:``."""
    from .cues import _started
    started = _started(facts, strand, str(gen))
    if not started:
        return False
    if any(f.by == f"strand:{strand}" and f.at >= started
           and (f.kind == "wish.pick" or f.kind == "wish.goal" and f.data.get("expect")) for f in facts):
        return True
    return _landed_now(home, strand, started)


def _landed_now(home, strand: str, started: str) -> bool:
    """A commit of this strand on the self's main changed a goal's ``now:`` line since ``started``."""
    from .lifecycle import main_tip
    from .selfrepo import git
    repo = home.root / "self"
    said = git(repo, "log", f"--since={started}", "-G^now:", "--format=%(trailers:key=Loom-Strand,valueonly)",
               main_tip(repo), "--", "goals/").stdout
    return strand in said.split()


def miss(home, strand: str, gen: int) -> str:
    """What the first rest after a molt is held on, or ``""``."""
    from .idle import active_goals
    from .ledger import read_kinds
    if not active_goals(home):
        return ""
    facts = read_kinds(home, KINDS)
    if not handed(facts, home.main_thread(), gen) or decided(home, facts, strand, gen):
        return ""
    return f"pick for {strand}:{gen}: this gen has recorded none. Record what you chose to do next: {DEMAND}."
