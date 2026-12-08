"""Grants: the owner's sentence an act that cannot be undone points at (threads/judged-acts).

The one rule: a call marked ``final`` (mark.py) runs only when its ``for``
names a letter of the owner's: its id, or the number it ends with. A letter a
body held (``send --hold``: out of the person's pattern, or not them) grants
nothing: the café's ask waits for the second path, and the owner's answer
there is the grant. Only the owner grants: Sasha's or Nastya's letter does
not, by design. The body's own word never grants: a strand's letter carries
``from: <strand>``, written by the port, never ``person:``. A standing
sentence ("merge green ones yourself") is a letter like any other: the mark
cites the letter it was said in.

The owner is a person with ``people/<name>/agreement.md`` on the self's main,
read from git, so a room cannot enrol one. A final act that ran is written as
``guard.granted`` with the letter it leaned on, one that did not as
``guard.refused``: ``trust`` counts both. One act is one fact: the hook and the
door both judge the same call, and the ``stand-in``'s check and its door both
judge the same gh act, so :func:`note` writes a judgement only when the same
strand has not written the same one (class, target, letter) in the last
:data:`SAME_ACT` seconds. The hook writes only once nothing else refuses the call.

A bare number is the end of a letter id only for a letter of the last
:data:`RECENT_DAYS` days: the person's Telegram letters ran through the numbers pull
requests carry now, and "for 2771" meaning the PR must not lean on the person's letter
2771 of last spring. An older or standing letter is cited by its full id, or by the
section of the owner's agreement that cites it: ``agreement#merges`` names every letter the
``{#merges}`` section of ``people/<name>/agreement.md`` on the self's main cites in brackets
(``[4514, 10-19]``), at any age. Inside the agreement's brackets a number can only be a
letter, which is the ambiguity the window guards against; a citation that names no owner
letter still grants nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from brr.daemon2.facts import Fact

from .home import is_git


RECENT_DAYS = 30
SAME_ACT = 600


@dataclass(frozen=True)
class Grant:
    letter: str
    wish: str
    person: str
    at: str = ""
    words: str = ""

    def said(self) -> str:
        """The letter as the body sees it at the moment it leans on it: its date and first words."""
        when = _when(self.at)
        stamp = when.strftime("%Y-%m-%d %H:%MZ") if when else "an unknown date"
        words = " ".join(self.words.split())
        words = words if len(words) <= 60 else words[:59].rstrip() + "…"
        return f"{self.letter} ({stamp}: \"{words}\")" if words else f"{self.letter} ({stamp})"


@dataclass(frozen=True)
class Judged:
    """One final act's verdict, not yet written (:func:`note` writes it)."""
    granted: bool
    line: str
    what: str
    grant: Grant | None = None


def _when(at: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


_OWNERS: dict[Path, tuple[str, frozenset[str]]] = {}


def owners(self_repo: Path) -> set[str]:
    """``person:<name>`` for each ``people/<name>/agreement.md`` on the self's main."""
    from .lifecycle import main_tip
    from .guards import _git
    self_repo = Path(self_repo)
    if not is_git(self_repo):
        return set()
    tip = main_tip(self_repo)
    prior = _OWNERS.get(self_repo)
    if prior is not None and prior[0] == tip:
        return set(prior[1])
    listing = _git(self_repo, "ls-tree", "-r", "--name-only", tip, "people/")
    found = frozenset(f"person:{path.split('/')[1]}" for path in listing.stdout.splitlines()
                      if re.fullmatch(r"people/[^/]+/agreement\.md", path))
    if listing.returncode == 0:
        _OWNERS[self_repo] = (tip, found)
    return set(found)


_ANCHOR = re.compile(r"^agreement#([A-Za-z0-9_-]+)$")


def agreement_cites(self_repo: Path, owner: set[str], anchor: str) -> set[str]:
    """The letters the ``{#anchor}`` section of each owner's agreement on the self's main
    cites in brackets: numbers of three digits or more, and full ids. Dates (``10-19``)
    and stems are not letters here."""
    from .lifecycle import main_tip
    from .guards import _git
    self_repo = Path(self_repo)
    if not is_git(self_repo):
        return set()
    tip = main_tip(self_repo)
    found: set[str] = set()
    for person in sorted(owner):
        name = person.partition(":")[2]
        shown = _git(self_repo, "show", f"{tip}:people/{name}/agreement.md")
        if shown.returncode != 0:
            continue
        section: list[str] = []
        inside = False
        for line in shown.stdout.splitlines():
            if line.startswith("## "):
                inside = f"{{#{anchor}}}" in line
                continue
            if inside:
                section.append(line)
        for bracket in re.findall(r"\[([^\]]+)\]", "\n".join(section)):
            for token in re.split(r"[\s,]+", bracket):
                token = token.strip(".;()")
                if re.fullmatch(r"\d{3,}", token) or ":" in token or "/" in token:
                    found.add(token)
    return found


def standing_words(self_repo: Path, cited: str, owner: set[str]) -> set[str]:
    """What each ``agreement#<anchor>`` word in ``cited`` names (:func:`agreement_cites`)."""
    found: set[str] = set()
    for word in re.split(r"[\s,]+", cited or ""):
        match = _ANCHOR.match(word.strip(".,;()[]"))
        if match:
            found |= agreement_cites(self_repo, owner, match.group(1))
    return found


def letter_for(facts: Iterable[Fact], cited: str, owner: set[str], now: datetime | None = None,
               standing: set[str] = frozenset()) -> Grant | None:
    """The newest owner letter ``cited`` names (a full id, or the number an id of the last
    :data:`RECENT_DAYS` days ends with), unheld. ``standing`` holds what the owner's
    agreement cites (:func:`standing_words`): full ids, or numbers matched at any age."""
    from .dispositions import held
    facts = list(facts)
    since = (now or datetime.now(timezone.utc)) - timedelta(days=RECENT_DAYS)
    words = {w.strip(".,;()[]") for w in re.split(r"[\s,]+", cited or "") if w.strip(".,;()[]")}
    if not words or any(word.startswith('draft:') for word in words):
        return None
    words = {word for word in words if not _ANCHOR.match(word)} | set(standing)
    waiting = held(facts)
    stamped = {}
    for f in facts:
        if f.kind == "wish":
            for say in f.data.get("says") or ():
                if isinstance(say, dict) and say.get("letter"):
                    stamped.setdefault(str(say["letter"]), str(f.data.get("wish") or ""))
    best: tuple[str, Grant] | None = None
    for f in facts:
        if f.kind != "letter":
            continue
        ident = str(f.data.get("id", f.id))
        tail = re.split(r"[:/]", ident)[-1]
        if ident not in words:
            if not (tail.isdigit() and tail in words):
                continue
            when = _when(f.at)
            if tail not in standing and (when is None or when < since):
                continue
        person = str(f.data.get("from") or "")
        if person not in owner or ident in waiting:
            continue
        if best is None or f.at > best[0]:
            best = (f.at, Grant(ident, stamped.get(ident, str(f.data.get("wish") or "")), person,
                                f.at, str(f.data.get("body") or "")))
    return best[1] if best else None


def record(home, strand: str, gen: int | None, thread: str, cls: str, target: str, grant: Grant) -> Fact:
    from .ledger import append
    from .home import mint
    return append(home, Fact(kind="guard.granted", by=f"strand:{strand}", id="guard.granted:" + mint(12),
                             data={"strand": strand, "gen": gen, "thread": thread, "class": cls, "target": target,
                                   "letter": grant.letter, "wish": grant.wish}))


def refused(home, strand: str, gen: int | None, thread: str, cls: str, target: str) -> Fact:
    """A final act stopped for want of the person's sentence: the other side of ``guard.granted``, counted by ``trust``."""
    from .ledger import append
    from .home import mint
    return append(home, Fact(kind="guard.refused", by=f"strand:{strand}", id="guard.refused:" + mint(12),
                             data={"strand": strand, "gen": gen, "thread": thread, "class": cls, "target": target}))


def mcp_scopes(what: str) -> tuple[str, ...]:
    """Owner scopes that cover an exact MCP mark, broadest first."""
    action = what.split()
    if len(action) < 3 or action[0] != "mcp" or action[1] not in ("tools", "call"):
        return ()
    suffix = ""
    if len(action) >= 6 and action[-3:-1] == ["with", "keys"]:
        suffix = " " + " ".join(action[-3:])
        action = action[:-3]
    server = f"mcp use {action[2]}{suffix}"
    if action[1] == "call" and len(action) == 5:
        return server, f"mcp call {action[2]} {action[3]}{suffix}"
    return (server,)


def judge(room: Path, what: str, cited: str) -> Judged:
    """The verdict for one act marked final in ``room``; nothing is written."""
    from .home import home_of_room
    from .ledger import read_facts
    room = Path(room)
    home = home_of_room(room)
    owner = owners(home.root / "self")
    facts = read_facts(home)
    grant = letter_for(facts, cited, owner, standing=standing_words(home.root / "self", cited, owner))
    who = " or ".join(sorted(o.partition(":")[2] for o in owner)) or "the owner"
    if grant is None:
        return Judged(False, (f"refused: {what} cannot be undone, and {cited or 'its mark'} names no letter of {who}'s "
                              f"(a bare number names only a letter of the last {RECENT_DAYS} days; an older one, "
                              f"its full id, or `agreement#<section>` when the owner's agreement cites it). Ask: `brnrd runtime ask \"{what}?\" --for <w-id> --rec \"yes\"`; "
                              f"the person's answer is the letter the mark then cites."), what)
    scopes = mcp_scopes(what)
    if scopes and not set(scopes).intersection(line.strip() for line in grant.words.splitlines()):
        return Judged(False, f"refused: {grant.letter} does not cover this MCP act. Ask for one scope line:\n"
                      + "\n".join(scopes), what)
    return Judged(True, f"granted: {what} (final) by {grant.said()}", what, grant)


def _written(facts: list, kind: str, strand: str, target: str, letter: str | None, now: datetime) -> bool:
    for f in reversed(facts):
        if f.kind != kind or f.data.get("strand") != strand or f.data.get("class") != "final":
            continue
        if f.data.get("target") != target or (letter is not None and f.data.get("letter") != letter):
            continue
        when = _when(f.at)
        if when is not None and (now - when).total_seconds() <= SAME_ACT:
            return True
    return False


def note(room: Path, judged: Judged) -> Fact | None:
    """Write one final act's verdict, once per act (:data:`SAME_ACT`); None when already written."""
    import os
    from .home import home_of_room, strand_of_room
    from .ledger import read_facts
    from .publish import _gen
    room = Path(room)
    home = home_of_room(room)
    thread = os.environ.get("BRNRD_THREAD", "")
    strand = strand_of_room(room)
    facts = read_facts(home)
    kind = "guard.granted" if judged.granted else "guard.refused"
    letter = judged.grant.letter if judged.grant else None
    if _written(facts, kind, strand, judged.what, letter, datetime.now(timezone.utc)):
        return None
    gen = _gen(facts, strand)
    if judged.grant is None:
        return refused(home, strand, gen, thread, "final", judged.what)
    return record(home, strand, gen, thread, "final", judged.what, judged.grant)


def final(room: Path, what: str, cited: str) -> tuple[bool, str]:
    """``(granted, line)`` for one act marked final at a door that does it; the verdict is written once."""
    judged = judge(room, what, cited)
    note(room, judged)
    return judged.granted, judged.line
