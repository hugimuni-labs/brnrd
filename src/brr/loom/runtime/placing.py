"""Placing a person's letter on a wish: the strong signals, and "same as?" when there are none.

A wrong link is worse than a duplicate (linking design, rule 1). A duplicate is a row the person
merges in one move; a wrong link hides their words on a wish they were not about. So the loom
reads only signals that are almost never wrong:

- **reply**: the letter replies to one of ours, and that one has its wish;
- **quote**: a ``>`` line of theirs is words from one of ours, and that one has its wish.

When the resident's pick disagrees with a strong signal, the send says so. When the resident
opens a new wish whose headline shares rare words with an open one, the new wish carries a
"same as?" offer naming it; ``wish <new> --same-as <w-id>`` merges it. Signals never make that
offer: on the real ledger they were almost never right about a new wish (see ``same_as``).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .recall import words

# A quote shorter than this, in letters and digits, is too common to place anything.
MIN_QUOTE = 12
SAME_AS = 3
# Headline words two lines must share, each rare: on at most RARE of the open lines.
SAME_WORDS = 4
RARE = 0.05


@dataclass(frozen=True)
class Signal:
    kind: str  # "reply" | "quote"
    letter: str  # our letter it points at
    wishes: tuple[str, ...]

    def words(self) -> str:
        how = "replies to" if self.kind == "reply" else "quotes"
        return f"it {how} {self.letter}, on {' and '.join(self.wishes)}"


def _person(letter) -> bool:
    from .wishes import _person as person
    return person(letter)


def letter_wishes(found: dict, letters: dict, ident: str) -> tuple[str, ...]:
    """The wishes a letter of ours was written for: named on it, delivered by it, or
    a reply to a letter a wish cites. An ask's letter stands for the wish it unblocks."""
    letter = letters.get(ident)
    if letter is None:
        return ()
    named: list[str] = []
    if letter.data.get("wish"):
        named.append(str(letter.data["wish"]))
    answered = str(letter.data.get("re") or "")
    for wish in found.values():
        if any(r.get("ref") == ident for r in wish.results):
            named.append(wish.id)
        elif answered and any(say.letter == answered for say in wish.says):
            named.append(wish.id)
    out: list[str] = []
    for ident_ in named:
        wish = found.get(ident_)
        if wish is not None and wish.sender == "resident" and wish.parent:
            ident_ = wish.parent
        if ident_ in found and ident_ not in out:
            out.append(ident_)
    return tuple(out)


def quotes(body: str) -> list[str]:
    """Each run of ``>`` lines, as one quote."""
    runs, run = [], []
    for line in str(body).splitlines():
        if line.lstrip().startswith(">"):
            run.append(line.lstrip()[1:].strip())
        elif run:
            runs.append(" ".join(run))
            run = []
    if run:
        runs.append(" ".join(run))
    return [q for q in runs if sum(ch.isalnum() for ch in q) >= MIN_QUOTE]


def signals(facts: Iterable, letter_id: str, *, found: dict | None = None,
            letters: dict | None = None) -> list[Signal]:
    """The strong signals on a person's letter, reply first."""
    from .dispositions import place
    from .wishes import wishes
    facts = list(facts)
    if letters is None:
        letters = {str(f.data.get("id", f.id)): f for f in facts if f.kind == "letter"}
    letter = letters.get(letter_id)
    if letter is None or not _person(letter):
        return []
    found = wishes(facts) if found is None else found
    out: list[Signal] = []
    answered = str(letter.data.get("re") or "")
    if answered in letters and not _person(letters[answered]):
        named = letter_wishes(found, letters, answered)
        if named:
            out.append(Signal("reply", answered, named))
    said = quotes(str(letter.data.get("body") or ""))
    if said:
        ours = sorted((f for f in letters.values() if not _person(f) and f.at <= letter.at
                       and str(f.data.get("id", f.id)) != letter_id), key=lambda f: f.at, reverse=True)
        for quote in said:
            source = next((f for f in ours if place(str(f.data.get("body") or ""), quote)), None)
            if source is None:
                continue
            ident = str(source.data.get("id", source.id))
            named = letter_wishes(found, letters, ident)
            if named and not any(s.letter == ident for s in out):
                out.append(Signal("quote", ident, named))
    return out


def pointed_to(sigs: list[Signal]) -> list[str]:
    return list(dict.fromkeys(w for s in sigs for w in s.wishes))


def disagree(sigs: list[Signal], picked: str, letter: str) -> str:
    """The warning when the resident's pick is none of the wishes a strong signal names; else ""."""
    if not sigs or picked in pointed_to(sigs):
        return ""
    why = "; ".join(s.words() for s in sigs)
    return f"{letter} tied to {picked}, but {why}: if it belongs there, --wish {pointed_to(sigs)[0]}"


def same_as(found: dict, new: str, line: str) -> list[str]:
    """The open person wishes a new wish may be the same as: its headline shares at least
    ``SAME_WORDS`` rare words with theirs (each on at most ``RARE`` of the open lines).

    Replayed over 212 new wishes of 2026-11-26..12-10 (linking README, k9qvw): the letter's
    body against every line offered on 86% of them, mostly on the product's own words
    (brnrd, loom, thread); a strong signal offered on 14% and was almost never right, since
    a reply that gets a new wish is a reply that changed the subject. Headline against
    headline on rare words offers on 7%. Its own family (parent, child, sibling) is never
    a duplicate: a thread's wish carries its parent's line by design."""
    if new not in found and not line:
        return []
    mine = set(words(line or found[new].line))
    me = found.get(new)
    family = {me.parent} if me is not None and me.parent else set()
    rows = [w for w in found.values() if w.open and w.sender == "person" and w.id != new]
    df: dict[str, int] = {}
    for w in rows:
        for word in set(words(w.line)):
            df[word] = df.get(word, 0) + 1
    cap = max(1, int(len(rows) * RARE))
    scored = []
    for w in rows:
        if w.id in family or w.parent == new or (w.parent and w.parent in family):
            continue
        shared = [word for word in mine & set(words(w.line)) if df[word] <= cap]
        if len(shared) >= SAME_WORDS:
            scored.append((-len(shared), w.at, w.id))
    return [ident for *_, ident in sorted(scored)][:SAME_AS]


def offer_line(found: dict, new: str, candidates: list[str]) -> str:
    from .wishes import _short
    named = " · ".join(f'{w} "{_short(found[w].line, 40)}"' for w in candidates if w in found)
    return f"same as? new {new} may be {named}: if so, wish {new} --same-as {candidates[0]}"
