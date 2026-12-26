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

A standing grant (``grant.standing``, see :func:`check`) is cited as ``grant:<id>`` and
stands for the person's letter it quotes; the rest of the rule is unchanged.

A pinned word (``grant.pinned``, see :func:`words`) is the same verb's other half: a
person's own words kept for one seat and printed whole in its every wake. It permits nothing.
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
    words = {word for word in words if not _ANCHOR.match(word) and not _GRANT_WORD.match(word)}
    words |= _named_ids(facts, words) | set(standing)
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


def _named_ids(facts: list, words: set[str]) -> set[str]:
    """The full letter id each word names in a form the loom prints (ids.matches): a last segment,
    ``<strand>/<stem>`` or a prefix like ``draft-06e43337``, when it names exactly one letter. A bare
    number stays the recent-window rule's alone; a word naming two letters names neither; a word
    with no digit is read as prose ("merge", "draft-"), never as an id: an owner's letter is a
    board draft (a uuid) or a chat number, and both carry one."""
    from .ids import matches
    ids = [str(f.data.get("id", f.id)) for f in facts if f.kind == "letter"]
    named = set()
    for word in words:
        if word.isdigit() or word in ids or not any(c.isdigit() for c in word):
            continue
        found = matches(ids, word)
        if len(found) == 1:
            named.add(found[0])
    return named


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
    """Owner scopes that cover an exact MCP mark, narrowest first."""
    action = what.split()
    if len(action) < 3 or action[0] != "mcp" or action[1] not in ("tools", "call"):
        return ()
    suffix = ""
    if len(action) >= 6 and action[-3:-1] == ["with", "keys"]:
        suffix = " " + " ".join(action[-3:])
        action = action[:-3]
    server = f"mcp use {action[2]}{suffix}"
    if action[1] == "call" and len(action) == 5:
        return f"mcp call {action[2]} {action[3]}{suffix}", server
    return (server,)


def judge(room: Path, what: str, cited: str) -> Judged:
    """The verdict for one act marked final in ``room``; nothing is written."""
    from .home import home_of_room
    from .ledger import read_facts
    room = Path(room)
    home = home_of_room(room)
    owner = owners(home.root / "self")
    facts = read_facts(home)
    by_grant, unknown = cited_grants(facts, cited)
    who = " or ".join(sorted(o.partition(":")[2] for o in owner)) or "the owner"
    if unknown:
        return Judged(False, (f"refused: {what} cannot be undone, and " + ", ".join(f"grant:{i}" for i in unknown)
                              + " names no standing grant. Fix: cite a standing grant from `brnrd runtime grant --list`\n"
                              "  e.g. brnrd runtime grant --list"), what)
    grant = letter_for(facts, cited, owner,
                       standing=standing_words(home.root / "self", cited, owner) | by_grant)
    if grant is None:
        return Judged(False, (f"refused: {what} cannot be undone, and {cited or 'its mark'} names no letter of {who}'s. "
                              f"Fix: ask the person with `brnrd runtime ask \"{what}?\" --for <w-id> --rec \"yes\"`, "
                              f"or cite their letter id (or `agreement#<section>`)\n"
                              f"  e.g. brnrd runtime ask \"{what}?\" --for <w-id> --rec \"yes\""), what)
    scopes = mcp_scopes(what)
    if scopes and not set(scopes).intersection(line.strip() for line in grant.words.splitlines()):
        return Judged(False, (f"refused: {grant.letter} does not cover this MCP act. "
                              f"Fix: ask the person for a letter with the scope line `{scopes[0]}`\n"
                              f"  e.g. {scopes[0]}"), what)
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


# --- standing grants: a person's sentence that lasts, kept with their words -------------
#
# ``grant --re <letter> --quote "<their words>" --hand "<hand>" "<label>"`` writes
# ``grant.standing``, refused unless the quote is in the cited letter and that letter is a
# person's, unheld. A final mark cites ``grant:<id>`` as it cites a letter: the grant stands
# for its letter, and :func:`letter_for` still asks that letter to be the owner's. The wake
# lists them under ``## Grants``; a refused hand prints its own (:func:`refused_hand`). No
# call is matched to a grant: the body reads the list and cites one, or asks.

STANDING = "grant.standing"
DROPPED = "grant.dropped"
QUOTE_WORDS = 3
LINE_MAX = 120
WAKE_MAX = 8
GRANTS_TITLE = "## Grants\n"


@dataclass(frozen=True)
class Standing:
    id: str
    letter: str
    person: str
    quote: str
    hand: str
    label: str
    at: str = ""
    thread: str = ""

    def number(self) -> str:
        return short_id(self.letter)

    def line(self) -> str:
        """``- grant:<id> · <hand> · <label> (<letter number>)``, at most :data:`LINE_MAX` chars."""
        head, tail = f"- grant:{self.id} · {self.hand} · ", f" ({self.number()})"
        room = LINE_MAX - len(head) - len(tail)
        label = " ".join(self.label.split())
        label = label if len(label) <= room else label[:max(0, room - 1)].rstrip() + "…"
        return head + label + tail


def short_id(ident: str) -> str:
    """The shortest form of a letter id every verb takes back (ids.matches): a board draft's
    100-character last segment as ``draft-`` and eight characters, else the last segment."""
    from .ids import tail
    last = tail(ident)
    draft = re.match(r"draft-[0-9a-f]{8}(?=-)", last)
    return draft[0] if draft else last


def _flat(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def find_letter(facts: Iterable[Fact], cited: str, now: datetime | None = None) -> Fact | None:
    """The letter ``cited`` names: its full id, or the number a letter of the last
    :data:`RECENT_DAYS` days ends with (the newest such)."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=RECENT_DAYS)
    cited = (cited or "").strip()
    facts = list(facts)
    named = _named_ids(facts, {cited}) if cited else set()
    cited = next(iter(named), cited)
    best = None
    for f in facts:
        if f.kind != "letter":
            continue
        ident = str(f.data.get("id", f.id))
        if ident != cited:
            tail = re.split(r"[:/]", ident)[-1]
            when = _when(f.at)
            if not (cited.isdigit() and tail == cited and when is not None and when >= since):
                continue
        if best is None or f.at > best.at:
            best = f
    return best


def check(facts: list, cited: str, quote: str, now: datetime | None = None) -> Fact:
    """The person's letter a grant may rest on, or ValueError saying why it may not."""
    from .dispositions import held, is_person
    words = quote.split()
    if len(words) < QUOTE_WORDS:
        raise ValueError(f"grant: --quote is their words, at least {QUOTE_WORDS} of them, copied from the letter")
    letter = find_letter(facts, cited, now)
    if letter is None:
        raise ValueError(f"grant: no letter {cited} (a full id, or the number of a letter of the last {RECENT_DAYS} days)")
    ident = str(letter.data.get("id", letter.id))
    if not is_person(letter):
        raise ValueError(f"grant: {ident} is not a person's letter (from {letter.data.get('from') or 'nobody'}); "
                         "only a person grants")
    if ident in held(facts):
        raise ValueError(f"grant: {ident} was held (out of pattern, or not them); a held letter grants nothing")
    if _flat(quote) not in _flat(letter.data.get("body")):
        raise ValueError(f"grant: --quote is not in {ident}; copy their words as they wrote them")
    return letter


def standing(facts: Iterable[Fact], now: datetime | None = None) -> list[Standing]:
    """Every grant that stands: written, not dropped, and its quote still in its person's letter."""
    from .dispositions import held, is_person, letter_index
    facts = list(facts)
    letters = letter_index(facts)
    waiting = held(facts)
    dropped = {str(f.data.get("grant")) for f in facts if f.kind == DROPPED}
    out = []
    for f in facts:
        if f.kind != STANDING:
            continue
        d = f.data
        ident, cited = str(d.get("grant") or ""), str(d.get("letter") or "")
        letter = letters.get(cited)
        if (not ident or ident in dropped or letter is None or not is_person(letter) or cited in waiting
                or len(str(d.get("quote") or "").split()) < QUOTE_WORDS
                or _flat(d.get("quote")) not in _flat(letter.data.get("body"))):
            continue
        out.append(Standing(ident, cited, str(d.get("person") or ""), str(d.get("quote") or ""),
                            str(d.get("hand") or ""), str(d.get("label") or ""), f.at,
                            str(d.get("thread") or "")))
    return sorted(out, key=lambda g: g.at, reverse=True)


_GRANT_WORD = re.compile(r"^grant:([A-Za-z0-9]+)$")


def cited_grants(facts: Iterable[Fact], cited: str) -> tuple[set[str], list[str]]:
    """The letters the ``grant:<id>`` words in ``cited`` stand for, and the ids that name no standing grant."""
    ids = [m.group(1) for w in re.split(r"[\s,]+", cited or "")
           if (m := _GRANT_WORD.match(w.strip(".,;()[]")))]
    if not ids:
        return set(), []
    found = {g.id: g.letter for g in standing(facts)}
    return {found[i] for i in ids if i in found}, [i for i in ids if i not in found]


def grants_section(facts: Iterable[Fact], limit: int = WAKE_MAX) -> str:
    """``## Grants``: one line per standing grant, newest first, at most ``limit``; ``""`` when none."""
    rows = standing(facts)
    if not rows:
        return ""
    text = GRANTS_TITLE + "".join(g.line() + "\n" for g in rows[:limit])
    if len(rows) > limit:
        text += f"[{len(rows) - limit} more: brnrd runtime grant --list]\n"
    return text


def _hand_match(hand: str, grant_hand: str) -> bool:
    a, b = _flat(hand), _flat(grant_hand)
    return bool(a and b) and (a in b or b in a or a.split()[0] == b.split()[0])


def refused_hand(facts: Iterable[Fact], hand: str, by: str) -> str:
    """``refused: <hand> by <wall|site|guard>``, then that hand's standing grants, or that it has none."""
    rows = standing(facts)
    mine = [g for g in rows if _hand_match(hand, g.hand)]
    head = f"refused: {hand or 'this call'} by {by}"
    if mine:
        return head + "; its grants (a final mark may cite one):\n" + "".join(g.line() + "\n" for g in mine[:WAKE_MAX])
    others = f" ({len(rows)} on other hands: brnrd runtime grant --list)" if rows else ""
    return head + "; no grant on this hand" + others + "\n"


# --- pinned words: what a person asked of a seat, in their words, across every molt ------
#
# A molt carries what the body writes, and a body writes a paraphrase. On 2026-12-26 a charge
# was gone after two molts: each carry was true to the one before, and a newer, shorter letter
# had become "the standing word". ``grant --re <letter> --pin [--quote "<part>"]`` writes
# ``grant.pinned`` with the exact slice of the letter; :func:`words_section` prints it in every
# wake of that thread. Nothing but a drop that says why (``--why``, or ``--by <newer letter>``)
# ends it: not a newer letter, not a newer pin, not a carry.
#
# It is not a ``grant.standing``: that one is a permission a final mark cites, for every
# thread, with its whitespace flattened and dropped without a reason. A charge permits nothing.

PINNED = "grant.pinned"
WORDS_TITLE = "## Standing words\n"
WORDS_HELP = ("What a person asked of this seat, quoted by the loom. Your carry does not replace it. Ends only with "
              "`brnrd runtime grant --drop grant:<id>` and `--why \"<what was done>\"` or `--by <newer letter>`.\n")
#: One pin's words. A longer letter is pinned by the part that stands.
WORD_BYTES = 1200
#: All the words a wake prints whole. Past it the older pins are one line each.
WORDS_BYTES = 2400


@dataclass(frozen=True)
class Word:
    id: str
    letter: str
    said: str
    quote: str
    thread: str

    def _head(self) -> str:
        when = _when(self.said)
        stamp = when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%MZ") if when else "an unknown date"
        return f"- grant:{self.id} · {short_id(self.letter)} of {stamp}"

    def whole(self) -> str:
        """The words with ``> `` before each line, so none of them reads as a heading of the wake."""
        return self._head() + "\n" + "".join(f"> {line}\n" for line in self.quote.split("\n"))

    def line(self) -> str:
        first = " ".join(self.quote.split())
        first = first if len(first) <= 60 else first[:59].rstrip() + "…"
        return f"{self._head()} · \"{first}\" · whole: brnrd runtime grant --list\n"


def exact(body: str, quote: str) -> str:
    """The slice of ``body`` that ``quote`` names, as the person typed it, or ``""``."""
    found = re.search(r"\s+".join(map(re.escape, quote.split())), body, re.IGNORECASE) if quote.split() else None
    return found[0] if found else ""


def words(facts: Iterable[Fact], thread: str | None = None) -> list[Word]:
    """The pinned words of ``thread`` (of every thread without one), newest pin first.

    A drop that gives no reason ends nothing. As with :func:`standing`, a fact whose words
    are not in its person's letter stands for nothing."""
    from .dispositions import held, is_person, letter_index
    from .ledger import kind_facts
    pins = [f for f in kind_facts(facts, PINNED) if thread is None or f.data.get("thread") == thread]
    if not pins:
        return []
    ended = {str(f.data.get("grant")) for f in kind_facts(facts, DROPPED)
             if str(f.data.get("why") or "").strip() or f.data.get("letter")}
    pins = [f for f in pins if str(f.data.get("grant")) not in ended]
    if not pins:
        return []
    letters = letter_index(kind_facts(facts, "letter"))
    waiting = held(facts)
    out = []
    for f in sorted(pins, key=lambda f: f.at, reverse=True):
        cited, quote = str(f.data.get("letter") or ""), str(f.data.get("quote") or "")
        letter = letters.get(cited)
        if (letter is None or not is_person(letter) or cited in waiting or not quote.strip()
                or quote not in str(letter.data.get("body") or "")):
            continue
        out.append(Word(str(f.data.get("grant")), cited, letter.at, quote, str(f.data.get("thread") or "")))
    return out


def _fit_words(rows: list[Word]) -> tuple[list[Word], list[Word]]:
    """``(whole, folded)``: the newest pins that fit :data:`WORDS_BYTES`, and every older one."""
    used = 0
    for i, row in enumerate(rows):
        used += len(row.whole().encode("utf-8"))
        if i and used > WORDS_BYTES:
            return rows[:i], rows[i:]
    return rows, []


def words_section(facts: Iterable[Fact], thread: str) -> str:
    """``## Standing words`` for a wake of ``thread``; ``""`` when nothing is pinned."""
    rows = words(facts, thread)
    if not rows:
        return ""
    whole, folded = _fit_words(rows)
    text = WORDS_TITLE + WORDS_HELP + "".join(w.whole() for w in whole)
    text += "".join(w.line() for w in folded[:WAKE_MAX])
    if len(folded) > WAKE_MAX:
        text += f"[{len(folded) - WAKE_MAX} older: brnrd runtime grant --list]\n"
    return text


def pin(home, facts: list, cited: str, quote: str | None, thread: str, by: str) -> str:
    """Pin a person's letter, or the quoted part, to ``thread``; what the verb prints."""
    from .home import mint
    from .ledger import append, read_facts
    if not thread:
        raise ValueError("grant: --pin keeps words for a thread's seat; run it inside a thread room")
    named = find_letter(facts, cited)
    whole = str(named.data.get("body") or "").strip() if named is not None else ""
    letter = check(facts, cited, quote if quote is not None else whole)
    text = exact(str(letter.data.get("body") or ""), quote) if quote is not None else whole
    ident = str(letter.data.get("id", letter.id))
    if not text:
        raise ValueError(f"grant: --quote is not in {ident}; copy their words as they wrote them")
    if (size := len(text.encode("utf-8"))) > WORD_BYTES:
        raise ValueError(f"grant: {size} bytes to pin, at most {WORD_BYTES}; --quote the part that stands")
    if same := next((w for w in words(facts, thread) if w.letter == ident and w.quote == text), None):
        raise ValueError(f"grant: already pinned as grant:{same.id}")
    pinned = mint(8)
    append(home, Fact(kind=PINNED, by=by, id=f"{PINNED}:{pinned}",
                      data={"grant": pinned, "letter": ident, "person": str(letter.data.get("from") or ""),
                            "quote": text, "thread": thread, "strand": by.removeprefix("strand:")}))
    rows = words(read_facts(home), thread)
    said = next(w for w in rows if w.id == pinned).whole()
    if folded := _fit_words(rows)[1]:
        said += (f"past {WORDS_BYTES} bytes, one line each in the wake now: "
                 + ", ".join(f"grant:{w.id}" for w in folded) + "\n")
    return said


def _release(facts: list, word: Word, why: str, newer: str | None, by: str, thread: str) -> dict:
    """The reason a drop of ``word`` records, or ValueError saying why it may not be dropped."""
    from .dispositions import held, is_person
    if by.startswith("strand:") and thread != word.thread:
        raise ValueError(f"grant: grant:{word.id} is pinned to thread:{word.thread}; only that seat drops it")
    if not why and not newer:
        raise ValueError(f"grant: grant:{word.id} is a person's standing word; --drop needs --why \"<what was done>\" "
                         "or --by <the letter that replaced it>")
    if not newer:
        return {"why": why}
    letter = find_letter(facts, newer)
    ident = str(letter.data.get("id", letter.id)) if letter is not None else ""
    if letter is None or not is_person(letter) or ident in held(facts):
        raise ValueError(f"grant: --by {newer} names no letter of a person's")
    said, came = _when(word.said), _when(letter.at)
    if ident == word.letter or said is None or came is None or came <= said:
        raise ValueError(f"grant: --by {newer} is not newer than {short_id(word.letter)}")
    return {"letter": ident, **({"why": why} if why else {})}


def main(argv: list[str] | None = None) -> int:
    from .home import mint
    from .ledger import append, read_facts
    from .refusals import Parser, refuse
    from .verbs_wishes import _context
    parser = Parser(verb="grant", prog="brnrd runtime grant")
    parser.add_argument("--room")
    parser.add_argument("--home")
    parser.add_argument("--re", dest="letter", help="the person's letter that grants it")
    parser.add_argument("--quote", help="their words, copied from that letter")
    parser.add_argument("--hand", help="the hand it is for: a program, a host, a service")
    parser.add_argument("--list", action="store_true", help="every standing grant")
    parser.add_argument("--drop", metavar="GRANT", help="grant:<id> that no longer stands")
    parser.add_argument("--pin", action="store_true",
                        help="print the letter (or --quote) word for word in every wake of this thread; permits nothing")
    parser.add_argument("--why", help="with --drop: what was done; a pinned word needs this or --by")
    parser.add_argument("--by", dest="newer", metavar="LETTER", help="with --drop: the person's newer letter that replaced it")
    parser.add_argument("label", nargs="?", help="what it grants, short")
    args = parser.parse_args(argv)
    try:
        import os
        if args.room or os.environ.get("BRNRD_ROOM"):
            from .home import home_of_room
            from .verbs_loom import _room
            room = _room(args.room)
            home, by, thread = home_of_room(room), "strand:" + room.name, os.environ.get("BRNRD_THREAD", "")
        else:
            home, by, thread = _context(args)
        facts = read_facts(home)
        if args.list:
            print("".join(g.line() + "\n" for g in standing(facts)) or "no standing grants", end="")
            if pinned := words(facts):
                print("\nstanding words:")
                print("".join(f"thread:{w.thread}\n{w.whole()}" for w in pinned), end="")
            return 0
        strand = by.removeprefix("strand:")
        if args.drop:
            ident = args.drop.removeprefix("grant:")
            word = next((w for w in words(facts) if w.id == ident), None)
            why = " ".join((args.why or "").split())
            if word is not None:
                reason = _release(facts, word, why, args.newer, by, thread or "")
            elif ident not in {g.id for g in standing(facts)}:
                raise ValueError(f"grant: no standing grant:{ident}")
            else:
                reason = {"why": why} if why else {}
            append(home, Fact(kind=DROPPED, by=by, id=f"{DROPPED}:{mint(12)}",
                              data={"grant": ident, "thread": thread or "", "strand": strand, **reason}))
            print(f"dropped grant:{ident}")
            return 0
        if not by.startswith("strand:"):
            raise ValueError("grant: only a strand writes a grant, from a person's letter; run it inside a thread room")
        if args.pin:
            if not (args.letter or "").strip():
                raise ValueError("grant: --pin needs --re <the person's letter>")
            if args.hand or args.label:
                raise ValueError("grant: --pin keeps their words and permits nothing; leave out --hand and the label")
            print(pin(home, facts, args.letter, args.quote, thread or "", by), end="")
            return 0
        missing = [flag for flag, value in (("--re", args.letter), ("--quote", args.quote), ("--hand", args.hand),
                                            ("a label", args.label)) if not (value or "").strip()]
        if missing:
            raise ValueError("grant: needs " + ", ".join(missing))
        letter = check(facts, args.letter, args.quote)
        ident = mint(8)
        cited = str(letter.data.get("id", letter.id))
        append(home, Fact(kind=STANDING, by=by, id=f"{STANDING}:{ident}",
                          data={"grant": ident, "letter": cited, "person": str(letter.data.get("from") or ""),
                                "quote": " ".join(args.quote.split()), "hand": args.hand.strip(),
                                "label": " ".join(args.label.split()), "thread": thread or "", "strand": strand}))
        g = next(g for g in standing(read_facts(home)) if g.id == ident)
        print(g.line()[2:])
        return 0
    except (ValueError, OSError) as exc:
        return refuse("grant", exc)
