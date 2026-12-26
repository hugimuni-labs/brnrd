"""A park that waits on a person files an ask: the board shows them what they owe, a reading does not.

The property is who ends the wait. ``pr:``, ``letter:`` and ``wish:`` end on an
act the loom sees, and ``ci:``, ``file:`` and ``cond:`` on the machine; their
words name what comes after. An ``at:`` park or a prose park is ended by a clock
or by nobody, so its words are the only record of what it waits on. When those
words name a person's act (their pick, their go, Arseni's read, the person merges), nothing
shows the person they owe it unless an ask stands in the wish's family, or the
wish is delivered and waits on their verdict in plain view. Such a park is
refused, and the refusal prints the ask to file (w-mgx92img2j71).

``letter:any`` names no letter, so no letter ends it: the body is woken by any
letter with or without it. It is a wait in words, and a park with it that names
the person first is one on them, whatever else is in the ``any(…)``
(w-noz3m01tyukx: a promised list sat 15 hours behind such a park).
"""

from __future__ import annotations

import re

from .idle import WAITS_ON

# The pronouns a reading uses for the person, by role, from the one list the loom keeps (idle.WAITS_ON);
# unpacking fails loudly if that list changes shape.
_OWNS, _OWNS_OR_OBJ, _, _OBJ, _SUBJ, _SUBJ_F, _ = WAITS_ON.split("|")

#: Waits ended by something other than the words: a person's act the loom sees, or the machine.
ENDED = ("pr:", "letter:", "wish:", "ci:", "file:", "cond:", "sense:")
#: The one leaf that looks like them and is not: a reply to no letter in particular.
ANY_LETTER = "letter:any"
_WISH_ID = re.compile(r"\bw-[a-z0-9]+\b")

#: A person's act, as a noun after a possessive: "<their> pick", "Arseni's read".
NOUNS = ("word", "words", "go", "yes", "ok", "okay", "nod", "pick", "picks", "answer", "answers", "reply",
         "read", "reading", "reaction", "decision", "call", "choice", "approach", "merge", "review",
         "approval", "verdict", "acceptance", "sign-off", "look", "check", "rehearsal", "feedback",
         "input", "steer", "edits", "comments", "confirmation", "judgement", "judgment")
#: The same act as a verb: "until <they> accept", "and the person merges".
VERBS = ("answers", "replies", "reads", "picks", "decides", "merges", "accepts", "approves", "reviews",
         "says", "chooses", "checks", "looks", "signs", "agrees", "confirms", "rehearses", "responds")


def _alternation(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def _patterns(names: tuple[str, ...]):
    who = "".join(f"|{re.escape(n)}" for n in names)
    possessive = rf"{_OWNS}|{_OWNS_OR_OBJ}|(?:the person{who})['’]s"
    subject = rf"{_SUBJ}|{_SUBJ_F}|the person{who}"
    # Up to two words between: "<their> explicit go", "<their> three picks", "Arseni's signed-in rehearsal".
    noun = rf"\b(?:{possessive})\s+(?:[\w-]+\s+){{0,2}}?(?:{_alternation(NOUNS)})\b"
    verb = rf"\b(?:{subject})\s+(?:\w+\s+)?(?:{_alternation(VERBS)})\b"
    source = rf"\b(?:word|reply|answer|go|yes|ok)\s+from\s+(?:{_OBJ}|{_OWNS_OR_OBJ}|the person{who})\b"
    return [re.compile(p, re.IGNORECASE) for p in (noun, verb, source)]


#: A body of this home acting first: "inbox opens the PR and <they> merge" waits on the inbox, then on the person.
_BODY_FIRST = re.compile(r"\b(?:inbox|worker|the loom)\b", re.IGNORECASE)
#: The body asking at the park's time: "at the 07:00Z pass file the ask for <their> pick" waits on the body,
#: which wakes on the clock and files it in the person's day. Read only on an ``at:`` park: a prose park has no time to wake at.
_ASKS_FIRST = re.compile(r"\b(?:file|files|filing|raise|raises|open|opens)\s+(?:the|an|my)\s+ask\b"
                         rf"|\bask(?:s|ing)?\s+(?:{_OBJ}|{_OWNS_OR_OBJ}|them|the person)\b", re.IGNORECASE)


def person_act(text: str, names=(), clock: bool = False) -> str | None:
    """The span of ``text`` naming the person's act it waits on first, or None. ``names``: the home's people.
    ``clock``: the park is ``at:`` a time, so a body that says it files the ask then waits on itself."""
    text = text or ""
    names = tuple(n for n in names if n)
    found = [m for p in _patterns(names) if (m := p.search(text))]
    if not found:
        return None
    first = min(found, key=lambda m: m.start())
    before = text[:first.start()]
    if _BODY_FIRST.search(before) or (clock and _ASKS_FIRST.search(before)):
        return None
    return first.group(0)


def names_person(text: str, names=()) -> str | None:
    """The first word of ``text`` for the person, unless a body of this home is named before it.

    Wider than ``person_act``: a park on any letter says whose letter only in its words, and
    "the sheet goes to Arseni" or "Arseni's press" is theirs as much as "Arseni's pick" is.
    """
    words = "|".join([WAITS_ON, *(re.escape(n) for n in names if n)])
    found = re.search(rf"\b(?:{words})\b", text or "", re.IGNORECASE)
    if found is None or _BODY_FIRST.search(text[:found.start()]):
        return None
    return found.group(0)


def people(facts) -> tuple[str, ...]:
    """The names a reading may call the people of this home by (idle reads whom a next step waits on the same way)."""
    from .idle import _people
    return tuple(sorted(_people(facts)))


def _family(found: dict, ident: str) -> set[str]:
    """The wish and its ancestors: an ask under any of them, or under a descendant, stands for this wait."""
    seen, current = set(), found.get(ident)
    while current is not None and current.id not in seen:
        seen.add(current.id)
        current = found.get(current.parent) if current.parent else None
    return seen


def open_ask(found: dict, ident: str):
    """An open ask in the wish's family: under it, an ancestor, or a descendant of it."""
    family = _family(found, ident)
    for ask in found.values():
        if ask.sender != "resident" or not ask.parent or not ask.open:
            continue
        if ask.parent in family or ident in _family(found, ask.parent):
            return ask
    return None


def cited_ask(found: dict, text: str):
    """An open ask that ``text`` names by id: it is on the board, whichever wish it was raised for."""
    for ident in _WISH_ID.findall(text or ""):
        ask = found.get(ident)
        if ask is not None and ask.sender == "resident" and ask.parent and ask.open:
            return ask
    return None


def check(found: dict, ident: str, on: str | None, reading: str, names=()) -> None:
    """Refuse a park on a person's act that nothing on the board shows them."""
    from .waits import leaves
    parts = leaves(on) if on else []
    loose = ANY_LETTER in parts
    if not loose and any(leaf.startswith(ENDED) for leaf in parts):
        return
    wish = found.get(ident)
    # An ask parked is the ask itself on the board. Own-origin wishes are sender "self" and are checked.
    if wish is None or (wish.sender == "resident" and wish.parent) or wish.state == "delivered":
        return
    said = reading.removeprefix("waiting:").strip()
    if loose:
        act = names_person(said, names)
        if act is None or open_ask(found, ident) is not None or cited_ask(found, f"{on} {said}") is not None:
            return
        due = next((leaf for leaf in parts if leaf.startswith("at:")), "")
        rest = [leaf for leaf in parts if leaf != ANY_LETTER]
        raise ValueError(
            f"this park waits on a letter from a person (\"{act}\"), and nothing on the board shows them they owe "
            f"one: no open ask under {ident}, and {ANY_LETTER} names no letter (any letter wakes you without it).\n"
            "If you owe them something, send it now. If they owe you, file the ask; the board shows it with your "
            "recommendation. "
            + (f"If only your own act is left, wait on {' or '.join(rest)} without {ANY_LETTER}. " if rest else
               "If only your own act is left, wait on its time: at:<when>. ")
            + "If it is a thread's letter you wait for, say whose first."
            + f"\n  e.g. brnrd runtime ask \"<what you need from them>?\" --for {ident} "
              "--rec \"<what you recommend>\"" + (f" --default-at {due[3:]}" if due else ""))
    at = bool(on and on.startswith("at:"))
    act = person_act(said, names, clock=at)
    if act is None or open_ask(found, ident) is not None:
        return
    clock = f" --default-at {on[3:]}" if at else ""
    what = "a clock" if clock else "nothing the loom watches"
    raise ValueError(
        f"this park waits on a person (\"{act}\"), and nothing on the board shows them they owe it: "
        f"no open ask under {ident}, and its wait is {what}.\n"
        "File the ask; the board shows it with your recommendation, and their reply ends the wait"
        + (" (at the time, you are woken with your rec)" if clock else "")
        + (". If they are asleep, keep the clock and say the ask is yours to file then, before their act:"
           f" \"at {on[3:]} file the ask for {act}\" waits on you" if clock else "")
        + ". Or wait on what the loom can see: pr:<owner/repo>#N, letter:<id>, wish:<ask id>."
        + " If the work is done and only their verdict is left, deliver it (--result … --deliver):"
        " the board shows a delivery as theirs to judge."
        + f"\n  e.g. brnrd runtime ask \"<what you need from them>?\" --for {ident} --rec \"<what you recommend>\""
        + clock)
