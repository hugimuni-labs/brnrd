"""Grants: the owner's sentence an act that cannot be undone points at (threads/judged-acts).

A call marked ``final`` (mark.py) uses a dashboard confirmation or its
``for`` names a letter of the owner's: its id, or the number it ends with. A letter a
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
    confirm_id: str = ""
    call: dict | None = None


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
    words = {word for word in words if not _ANCHOR.match(word) and not _GRANT_WORD.match(word)} | set(standing)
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


def judge(room: Path, what: str, cited: str, *, call=None) -> Judged:
    """The verdict for one act marked final in ``room``; nothing is written."""
    from .home import home_of_room
    from .ledger import read_facts
    import os
    room = Path(room)
    home = home_of_room(room)
    thread = os.environ.get("BRNRD_THREAD", "")
    if not cited or cited == "confirm":
        from . import confirm
        if not thread or call is None:
            return Judged(False, "A dashboard confirmation needs the thread and the exact call.", what)
        from .wishes import told
        candidates = [w for w in told(read_facts(home)).values() if w.thread == thread and w.open]
        wish = max(candidates, key=lambda w: (w.ranked_at, w.at), default=None)
        wish_id = wish.id if wish else ""
        ident = confirm.ask(home, thread, what, wish_id, call, why=wish.line if wish else "")
        return Judged(False, f'Waiting for his press {ident}: brnrd runtime wish {wish_id or "<w-id>"} '
                      f'--read "waiting: his confirm {ident}" --wait confirm:{ident}, '
                      f'then run the same call with "· confirm:{ident}".', what)
    if cited.startswith("confirm:"):
        from . import confirm
        ident = cited.removeprefix("confirm:")
        facts = read_facts(home)
        row = confirm.entry(facts, ident)
        if row is not None and call is not None:
            req = row["request"]
            if (req["thread"] == thread and req["what"] == what
                    and req["digest"] == confirm.digest(home.install_id(), thread, what, call)
                    and confirm.state(home, facts, req, confirm.now())[0] == "given"):
                return Judged(True, f"granted: {what} by confirmation {ident}", what,
                              Grant(ident, req["for"], ""), ident, call)
        return Judged(False, f"Confirmation {ident} is unavailable for this call.", what)
    owner = owners(home.root / "self")
    facts = read_facts(home)
    by_grant, unknown = cited_grants(facts, cited)
    who = " or ".join(sorted(o.partition(":")[2] for o in owner)) or "the owner"
    if unknown:
        return Judged(False, (f"refused: {what} cannot be undone, and " + ", ".join(f"grant:{i}" for i in unknown)
                              + " names no standing grant (one written with `grant --re <letter> --quote` "
                              "from a person's letter, not dropped). `brnrd runtime grant --list` shows them."), what)
    grant = letter_for(facts, cited, owner,
                       standing=standing_words(home.root / "self", cited, owner) | by_grant)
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


def note(room: Path, judged: Judged, *, door=False) -> Fact | None:
    """Write one final act's verdict, once per act (:data:`SAME_ACT`); None when already written."""
    import os
    from .home import home_of_room, strand_of_room
    from .ledger import read_facts
    from .publish import _gen
    room = Path(room)
    home = home_of_room(room)
    thread = os.environ.get("BRNRD_THREAD", "")
    strand = strand_of_room(room)
    if judged.confirm_id and judged.grant is not None:
        from . import confirm
        with confirm.locked(home):
            fresh = judge(room, judged.what, "confirm:" + judged.confirm_id, call=judged.call)
            if not fresh.granted:
                raise ValueError(fresh.line)
            facts = read_facts(home)
            gen = _gen(facts, strand)
            confirm.put(home, "used", judged.confirm_id, {"id": judged.confirm_id, "strand": strand,
                        "thread": thread, "gen": gen, "stage": "door" if door else "hook"})
            return record(home, strand, gen, thread, "final", judged.what, judged.grant)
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

    def number(self) -> str:
        return re.split(r"[:/]", self.letter)[-1]

    def line(self) -> str:
        """``- grant:<id> · <hand> · <label> (<letter number>)``, at most :data:`LINE_MAX` chars."""
        head, tail = f"- grant:{self.id} · {self.hand} · ", f" ({self.number()})"
        room = LINE_MAX - len(head) - len(tail)
        label = " ".join(self.label.split())
        label = label if len(label) <= room else label[:max(0, room - 1)].rstrip() + "…"
        return head + label + tail


def _flat(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


def find_letter(facts: Iterable[Fact], cited: str, now: datetime | None = None) -> Fact | None:
    """The letter ``cited`` names: its full id, or the number a letter of the last
    :data:`RECENT_DAYS` days ends with (the newest such)."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=RECENT_DAYS)
    cited = (cited or "").strip()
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
                            str(d.get("hand") or ""), str(d.get("label") or ""), f.at))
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
            return 0
        strand = by.removeprefix("strand:")
        if args.drop:
            ident = args.drop.removeprefix("grant:")
            if ident not in {g.id for g in standing(facts)}:
                raise ValueError(f"grant: no standing grant:{ident}")
            append(home, Fact(kind=DROPPED, by=by, id=f"{DROPPED}:{mint(12)}",
                              data={"grant": ident, "thread": thread or "", "strand": strand}))
            print(f"dropped grant:{ident}")
            return 0
        if not by.startswith("strand:"):
            raise ValueError("grant: only a strand writes a grant, from a person's letter; run it inside a thread room")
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
