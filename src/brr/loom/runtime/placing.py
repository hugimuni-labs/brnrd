"""Placing a person's letter on a wish: the strong signals, and "same as?" when there are none.

A wrong link is worse than a duplicate (linking design, rule 1). A duplicate is a row the person
merges in one move; a wrong link hides their words on a wish they were not about. So the loom
reads only signals that are almost never wrong:

- **reply**: the letter replies to one of ours, and that one has its wish;
- **quote**: a ``>`` line of theirs is words from one of ours, and that one has its wish.

Words only break ties. When the resident's pick disagrees with a strong signal, the send says so.
When the resident opens a new wish and the signals or the words point elsewhere, the new wish
carries a "same as?" offer naming those wishes; ``wish <new> --same-as <w-id>`` merges it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

# A quote shorter than this, in letters and digits, is too common to place anything.
MIN_QUOTE = 12
SAME_AS = 3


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


def same_as(found: dict, sigs: list[Signal], body: str, new: str) -> list[str]:
    """The open wishes a new wish may be the same as: strong signals first, then shared words."""
    from .wishes import pointed
    out = [w for w in pointed_to(sigs) if w != new and w in found and found[w].open]
    for wish in pointed(found, None, body):
        if wish.id != new and wish.sender == "person" and wish.id not in out:
            out.append(wish.id)
    return out[:SAME_AS]


def offer_line(found: dict, new: str, candidates: list[str]) -> str:
    from .wishes import _short
    named = " · ".join(f'{w} "{_short(found[w].line, 40)}"' for w in candidates if w in found)
    return f"same as? new {new} may be {named}: if so, wish {new} --same-as {candidates[0]}"
