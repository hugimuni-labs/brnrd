"""A question to a person is an ask, and an unchanged ask is raised once a day (requests R3b).

``send`` to a channel calls both. ``capture`` turns a letter with a question
in it into an ask under the wish it unblocks, so the letter is the ask's first
raise; ``refuse`` stops a raise of an ask that nothing moved since it was last
raised less than ``RAISE_GAP`` ago. Beyond that rule the body judges when to
raise (design.md §4, §5 of threads/requests in the self).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .home import is_channel

RAISE_GAP = timedelta(hours=24)


class RaiseError(ValueError):
    pass


#: How long an ask's line may be: it is shown in lists, notices and the write box, never in place of the letter.
LINE_CHARS = 160
#: The shortest line that still says what it asks about ("Which port?"). Of 252 asks in the first home's ledger
#: two were shorter, "Drop them?" and "Which one?"; the shortest others are 12 ("Members: ok?") and 19 (2026-12-26).
LINE_FLOOR = 11
_ITEM = re.compile(r"(?:[-*+•]|\d{1,3}[.)])\s+")
_ASKED = re.compile(r"\?[\"'”’)\]*_`]*(?=\s|$)")
_SENTENCE = re.compile(r"(?<=[!?])\s+|(?<=\w{3}\.)\s+(?=[^a-z])")


def _said(body: str) -> list[str]:
    """The body's own lines, stripped: no quoted (``>``) and no code lines."""
    said, fenced = [], False
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fenced = not fenced
            continue
        if not fenced and not raw.startswith(("    ", "\t")) and not line.startswith(">"):
            said.append(line)
    return said


def questions(body: str) -> list[str]:
    """Lines ending in ``?``, skipping quoted (``>``) and code lines."""
    return [line for line in _said(body) if line.endswith("?")]


def ask_line(body: str) -> str:
    """The line an ask made from ``body`` goes by: its first question whole, and how many more it asks.

    A list item counts even when words follow its question ("1. Which one? Pick any."), and loses its number or
    bullet. One question too long for a line keeps the sentence that asks, cut at a word if that is still too long."""
    asked = []
    for line in _said(body):
        text = _ITEM.sub("", line, count=1) if _ITEM.match(line) else line
        if line.endswith("?"):
            asked.append(text)
        elif text != line and (ends := list(_ASKED.finditer(text))):
            asked.append(text[:ends[-1].end()])
    if not asked:
        return ""
    first, more = asked[0], len(asked) - 1

    def tail() -> str:
        return f" (+{more} more)" if more else ""

    if len(first + tail()) > LINE_CHARS:
        asking = [s for s in _SENTENCE.split(first) if _ASKED.search(s)]
        if asking:
            first, more = asking[0], more + len(asking) - 1
    if len(first + tail()) > LINE_CHARS:
        room = LINE_CHARS - len(tail()) - 1
        cut = first[:room + 1]
        first = (cut.rsplit(None, 1)[0] if " " in cut else cut[:room]).rstrip(" ,;:") + "…"
    return first + tail()


def alone(line: str) -> str:
    """``line`` when it can be read alone; refused when it is too short to name what it asks about.

    An ask is read in lists, days after its letter. A number is a name: "Merge #12?" passes."""
    said = " ".join((line or "").split())
    if len(said) < LINE_FLOOR and not re.search(r"\d", said):
        raise ValueError(f"the ask would read, whole, \"{said}\": in a list nobody can tell what it is about. "
                         "Put the thing asked about in the question itself, "
                         "e.g. \"Drop the 25 Time Machine snapshots?\"")
    return line


_PULL = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)|(?<![\w/.-])((?:[\w.-]+/)?[\w.-]+)?#(\d+)\b")
#: "Merge #12?", "May I merge it?", "ready for you to merge", "Your merge publishes it"; not "merged", "do not merge".
_MERGE = re.compile(r"(?<!not )(?<!n't )(?<!n’t )\bmerge\b", re.IGNORECASE)
_READY = re.compile(r"\bready for (?:you to|your) merge\b", re.IGNORECASE)
_TWO = re.compile(r"\band (?:who|what|which|when|where|how|may|shall|should|can|could|do|does|will)\b|\(\+\d+ more\)",
                  re.IGNORECASE)


def merge_of(line: str, kind: str | None, repo) -> str:
    """``owner/repo#N`` when the ask is one question, whether to merge one pull request; else "".

    ``repo(number)`` names the repo of a bare ``#N``. The kind says it is a merge; without one the words must:
    the question itself, or a sentence that opens with it. An ask that asks a second thing is not over when
    the pull request is merged, so it gets none."""
    line = line or ""
    named = {(m[1] or m[3] or "", m[2] or m[4]) for m in _PULL.finditer(line)}
    if len({number for _, number in named}) != 1 or line.count("?") > 1 or _TWO.search(line):
        return ""
    if kind != "merge" and not _READY.search(line) and not any(
            _MERGE.search(s) and (s.rstrip().endswith("?") or _MERGE.match(s)) for s in _SENTENCE.split(line)):
        return ""
    number = next(iter(named))[1]
    said = max((name for name, _ in named), key=len)
    owner = said if "/" in said else repo(number) or ""
    # "brnrd#12" says which repo; a different one with the same number is not it.
    if "/" not in owner or said and owner != said and owner.rpartition("/")[2] != said:
        return ""
    return f"{owner}#{number}"


def _links(data: dict) -> list[str]:
    value = data.get("links") or ()
    return value.split() if isinstance(value, str) else [str(v) for v in value]


#: An ask's named replies (``--choice``): each is a button on the person's card, so a few short words each.
CHOICES, CHOICE_CHARS = 4, 40


def choices_of(choices, ask_for: str | None = "") -> list[str]:
    """The ``--choice`` words an ask carries, checked: short, distinct, and only on an ask.

    ``ask_for`` None: a send that files no ask, where a choice has nothing to sit on."""
    words = [" ".join(str(c).split()) for c in choices or ()]
    if not words:
        return []
    if ask_for is None:
        raise ValueError("--choice goes with --for: a choice is a reply to an ask")
    if any(not w for w in words):
        raise ValueError("--choice is empty")
    if len(words) > CHOICES:
        raise ValueError(f"--choice: at most {CHOICES}; the person can always write something else")
    if long := [w for w in words if len(w) > CHOICE_CHARS]:
        raise ValueError(f"--choice is a button, at most {CHOICE_CHARS} characters: {long[0]!r}")
    if len({w.casefold() for w in words}) < len(words):
        raise ValueError("--choice: the same reply twice")
    if any(w.casefold() == "other" for w in words):
        raise ValueError("--choice: 'other' is the card's own button, for anything else")
    return words


def linked_asks(found: dict, links) -> list:
    return [found[i] for i in links if i in found and found[i].open and found[i].sender == "resident"]


def recent_by_person(home, facts, found, people, now: datetime | None = None) -> dict[str, list[str]]:
    """Each person's eight latest raises of still-open asks, across enrolled channels."""
    from .connector import person_dm
    from .dispositions import is_person
    from .ledger import kind_facts
    from .threads import _age

    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=7)
    open_ids = {ask.id for ask in linked_asks(found, found)}
    if not open_ids:
        return {}
    channels = {}
    raised: dict[str, dict[str, datetime]] = {}
    for letter in kind_facts(facts, "letter"):
        channel = str(letter.data.get("to") or "")
        if not is_channel(channel) or is_person(letter):
            continue
        ids = open_ids.intersection(_links(letter.data))
        if not ids:
            continue
        at = datetime.fromisoformat(letter.at)
        if not cutoff <= at <= now:
            continue
        if channel not in channels:
            channels[channel] = person_dm(home, channel)
        person = channels[channel]
        if person not in people:
            continue
        times = raised.setdefault(person, {})
        for ident in ids:
            times[ident] = max(at, times.get(ident, at))

    result = {}
    for person, times in raised.items():
        ordered = sorted(times, key=lambda ident: (times[ident], ident), reverse=True)
        rows = ["recent open asks raised to this person (last 7 days):"]
        for ident in ordered[:8]:
            ask = found[ident]
            age = _age((now - times[ident]).total_seconds())
            rows.append(f'  {ident} · thread:{ask.thread} · raised {age} ago · "{ask.line}"')
        if len(ordered) > 8:
            rows.append(f"  {len(ordered) - 8} more")
        result[person] = rows
    return result


def about(found: dict, thread: str | None, links) -> list[str]:
    """The thread's open asks a letter to the person does not already link.

    12805 (2026-12-07) answered an ask by replying to a letter that never named
    it, so the answer found nothing. A letter to a person from a thread with an
    open ask carries it as ``about``: a reply to the letter can answer the ask,
    and the letter is not a raise of it (``last_raises`` reads ``links`` only)."""
    if thread is None:
        return []
    return [w.id for w in found.values()
            if w.thread == thread and w.open and w.sender == "resident" and w.id not in links]


def _named(data: dict, key: str) -> list[str]:
    value = data.get(key) or ()
    return value.split() if isinstance(value, str) else [str(v) for v in value]


def unsettled(found: dict, letters: dict, re: str, settled) -> list:
    """Open asks a reply to the person letter ``re`` must say it answers or not.

    The person's letter replies to one of ours; the asks that one linked, or was
    ``about``, are what its words may answer. Each is settled by stamping the letter on it
    (``--wish <ask>``: a stamp is the answer), by ``--not-answer <ask>`` now or in
    an earlier reply to the same letter, or by having been answered already."""
    from .dispositions import is_person
    letter = letters.get(re)
    if letter is None or not is_person(letter):
        return []
    parent = str(letter.data.get("re") or "")
    named = [parent]
    if parent in letters:
        named += _named(letters[parent].data, "links") + _named(letters[parent].data, "about")
    for other in letters.values():
        if str(other.data.get("re") or "") == re:
            settled = {*settled, *_named(other.data, "not_answer")}
    out = []
    for ident in dict.fromkeys(named):
        ask = found.get(ident)
        if (ask is None or not ask.open or ask.sender != "resident" or ident in settled
                or ask.answer or any(re in s["letters"] for s in ask.stamps)):
            continue
        out.append(ask)
    return out


# Ordinary conversation and work verbs are not evidence of an answer. Keep
# names (including lowercase names), identifiers and domain terms case-insensitive.
_ANSWER_STOP = frozenset("""
    the and for that this with you your yours our ours they their them its
    from have has had was were are will would could should may can must not
    but what when where which who why how does did done doing do let lets
    please thanks thank yes now then there here about into just also all any
    some same another other only still first next last before after since
    been being more most much each these those want like need know think
    mean believe understand plan proceed permission ahead use using used
    run ran running send sent says said letter reply ask asked open clean
    setup update updated updates check record recording commands command
    good question change review small too
""".split())


def plausible_answers(asks, letter, letters: dict) -> list[tuple[object, str]]:
    """Asks that bulk disposal must leave to an explicit verdict.

    A direct raise is strong evidence at any age, even for 'yes'. Otherwise
    score overlap only for asks up to 48 hours old or whose age is unknown.
    A rare word of six characters is enough, two shorter
    terms are enough, and terms shared by many candidate asks weigh less.
    This only requires review; it never infers an answer or closes an ask.
    """
    from collections import Counter

    def words(text):
        return {word for word in re.findall(r"[^\W_]+", text.casefold())
                if len(word) >= 3 and word not in _ANSWER_STOP and not word.isdecimal()}

    parent = letters.get(str(letter.data.get("re") or ""))
    raised = set(_links(parent.data)) if parent else set()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    documents = {}
    for ask in asks:
        try:
            born = datetime.fromisoformat(str(ask.born).replace("Z", "+00:00"))
        except ValueError:
            born = None
        if born is not None and born.tzinfo is not None and born < cutoff:
            continue
        text = f"{ask.line} {ask.rec} {' '.join(ask.steps)}"
        # The card also shows the surrounding words of the first raise.
        first = next((f for f in letters.values()
                      if is_channel(str(f.data.get("to") or "")) and ask.id in _links(f.data)), None)
        if first:
            text += " " + str(first.data.get("body") or "")
        documents[ask.id] = words(text)
    frequency = Counter(word for terms in documents.values() for word in terms)
    incoming = words(str(letter.data.get("body") or ""))
    out = []
    for ask in asks:
        if ask.id in raised:
            out.append((ask, "raised in the letter this person replied to"))
            continue
        shared = incoming & documents.get(ask.id, set())
        score = sum((2 if len(word) >= 6 else 1) / frequency[word] for word in shared)
        if score >= 2:
            out.append((ask, "shared distinctive words: " + ", ".join(sorted(shared))))
    return out


def ask_lines(asks, now: datetime | None = None) -> list[str]:
    """One line per ask with its age, newest first and oldest last: an ask weeks old reads as stale."""
    from .threads import _age
    now = now or datetime.now(timezone.utc)

    def age(ask) -> str:
        try:
            born = datetime.fromisoformat(str(ask.born).replace("Z", "+00:00"))
        except ValueError:
            return "?"
        return _age((now - born).total_seconds()) if born.tzinfo is not None else "?"

    ordered = sorted(asks, key=lambda a: str(a.born), reverse=True)
    return [f"  {a.id} · {age(a)} · \"{a.line[:80]}\"" for a in ordered]


def capture(facts, *, by: str, thread: str | None, main: str, body: str, links, ask_for: str | None,
            choices: tuple[str, ...] | list[str] = ()):
    """The ask fact a question to a person makes, or None when it asks nothing new.

    A letter that already links an open ask is that ask's raise. The parent is
    ``ask_for``, else the thread's only open person wish; the home thread
    relays for every thread, so it always names ``--for``.
    """
    from .verbs_wishes import _repo, wish_fact
    from .wishes import steer_candidates, wishes
    if not questions(body) or thread is None:
        return None
    found = wishes(facts)
    if linked_asks(found, links):
        return None
    parent = ask_for
    if parent is None:
        rows = [] if thread == main else steer_candidates(found, thread)
        if len(rows) != 1:
            named = " | ".join(f"--for {w.id}" for w in rows[:5])
            raise RaiseError(
                "send: a question to a person is an ask under the wish it unblocks: "
                + (f"name one: {named}" if rows else "name it with --for <w-id>")
                + ", or --chatter if it asks nothing")
        parent = rows[0].id
    fact = wish_fact(facts, by=by, ident="new", line=alone(ask_line(body)), thread=thread,
                     sender="resident", parent=parent)
    if merges := merge_of(fact.data["line"], None, lambda number: _repo(facts, number)):
        fact.data["merges"] = merges
    if choices:
        fact.data["choices"] = list(choices)
    return fact


def last_raise(facts, room: Path, ask: str) -> datetime | None:
    """When a letter to a channel last linked ``ask``: the ledger, or this room's unsent port."""
    return last_raises(facts, room, {ask}).get(ask)


def last_raises(facts, room: Path, asks: set[str]) -> dict[str, datetime]:
    """Read channel raises from the ledger and pending outbox once for these asks."""
    from .ledger import kind_facts
    from .port import PortError, parse_frontmatter

    times: dict[str, datetime] = {}

    def record(links: set[str], at: datetime) -> None:
        for ask in links:
            times[ask] = max(times.get(ask, at), at)

    for fact in kind_facts(facts, "letter"):
        if is_channel(str(fact.data.get("to", ""))) and (links := asks.intersection(_links(fact.data))):
            record(links, datetime.fromisoformat(fact.at))
    out = Path(room) / "port" / "out"
    for path in out.glob("*.md") if out.is_dir() else ():
        try:
            sent = parse_frontmatter(path.read_text())
            if is_channel(str(sent.get("to", ""))) and (links := asks.intersection(_links(sent))):
                record(links, datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))
        except (FileNotFoundError, PortError):
            # Ingestion can remove a pending letter between listing and reading it.
            continue
    return times


PR = re.compile(r"(?:/pull/|#)(\d+)\b")


def prs(wish) -> set[str]:
    """The pull requests an ask names in its line or rec, by number."""
    return set(PR.findall(f"{wish.line} {wish.rec}"))


def move(facts, wish, since: datetime) -> str:
    """What moved the ask after ``since``, or "": a person wrote, the ask or its
    parent was restated (rec, line, steer), or a pull request it names moved.
    A body's own read or left never counts."""
    from .wishes import _person
    named = prs(wish)
    for f in facts:
        if datetime.fromisoformat(f.at) <= since:
            continue
        if f.kind == "letter" and _person(f):
            return "a letter of theirs"
        if f.kind == "wish" and f.data.get("wish") in (wish.id, wish.parent):
            return "restated"
        if f.kind in ("pr.opened", "pr.merged") and str(f.data.get("number")) in named:
            return f"#{f.data.get('number')} {f.kind.partition('.')[2]}"
    return ""


def moved(facts, wish, since: datetime) -> bool:
    return bool(move(facts, wish, since))


def refuse(facts, room: Path, links, now: datetime | None = None) -> None:
    """Raise ``RaiseError`` when a linked ask is unchanged and was raised under a day ago."""
    from .wishes import wishes
    now = now or datetime.now(timezone.utc)
    for ask in linked_asks(wishes(facts), links):
        last = last_raise(facts, room, ask.id)
        if last is not None and now - last < RAISE_GAP and not moved(facts, ask, last):
            again = (last + RAISE_GAP).strftime("%Y-%m-%d %H:%MZ")
            raise RaiseError(
                f"send: {ask.id} was raised at {last.strftime('%Y-%m-%d %H:%MZ')} and nothing moved since; "
                f"raise it again after {again}, or when it moves (a letter of theirs, a new rec), "
                "or remove the ask ID from the letter")
