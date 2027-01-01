"""Wishes are a projection of ledger facts (``wish`` and its ``wish.*`` kinds), never a second store."""

from __future__ import annotations

import hashlib
import posixpath
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable

from brr.daemon2.facts import Fact, union

from .home import HOME_THREAD


@dataclass(frozen=True)
class Say:
    """A span of a letter a wish cites. ``size`` None cites from ``offset`` to the end;
    ``quote`` is kept when the quote could not be placed, and then it cites the whole letter."""
    letter: str
    offset: int = 0
    size: int | None = None
    quote: str | None = None

    @classmethod
    def read(cls, raw) -> "Say":
        """A ``{"letter": …}`` row, or an old ``[id, off, size]`` / ``[id, 0, None, quote]``."""
        if isinstance(raw, Say):
            return raw
        if isinstance(raw, dict):
            raw = [raw.get("letter"), raw.get("offset", 0), raw.get("size"), raw.get("quote")]
        if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= 4:
            raise ValueError(f"say {raw!r}: not a say")
        letter, offset, size, quote = (*raw, *(0, None, None)[len(raw) - 1:])
        if not isinstance(letter, str) or not letter:
            raise ValueError(f"say {raw!r}: no letter id")
        if type(offset) is not int or offset < 0 or (size is not None and (type(size) is not int or size < 0)):
            raise ValueError(f"say {raw!r}: offset and size are counts")
        if quote is not None and not isinstance(quote, str):
            raise ValueError(f"say {raw!r}: a quote is text")
        return cls(letter, offset, size, quote)

    def row(self) -> dict:
        return {"letter": self.letter, "offset": self.offset,
                **({"size": self.size} if self.size is not None else {}),
                **({"quote": self.quote} if self.quote is not None else {})}

    def text(self, body: str) -> str:
        """The words cited; an unplaced quote (at 0, no size) cites the whole letter."""
        return body[self.offset:] if self.size is None else body[self.offset:self.offset + self.size]


def answer_edges(letter: Fact) -> tuple[str, list[str]]:
    """Only explicit Desk answers count. A quoted reply or About is context.

    Preserve the ordinary links on the letter for provenance. A later
    assistant stamp may still identify a real answer after reading it.
    """
    data = letter.data
    links = [str(link) for link in data.get("links") or ()]
    if "desk" in data and _person(letter):
        return "", [link for link in links if link == data.get("wish")]
    return str(data.get("re") or ""), links


def read_says(rows) -> list[Say]:
    """Every say a row holds that can be read; a bad one is left out, never raised."""
    found = []
    for raw in rows or ():
        try:
            found.append(Say.read(raw))
        except ValueError:
            continue
    return found


@dataclass
class Wish:
    id: str
    says: list[Say] = field(default_factory=list)
    sender: str = "person"
    line: str = ""
    thread: str = ""
    parent: str = ""
    reading: str = ""
    # An ask's recommendation: the asker's proposal, never a reading of the person's answer.
    rec: str = ""
    ask_type: str = ""
    steps: list[str] = field(default_factory=list)
    presentation: str = ""
    # An ask's kind: the verb and act it was for (ASK_KINDS), the row its answer counts in.
    kind: str = ""
    reads: list[dict] = field(default_factory=list)
    results: list[dict] = field(default_factory=list)
    verdict: dict | None = None
    at: str = ""
    origin: str = "derived"
    born: str = ""
    lefts: list[dict] = field(default_factory=list)
    # The person's requirements, by row number (needs.py): kept, never replaced whole like a left.
    needs: dict[int, dict] = field(default_factory=dict)
    stamps: list[dict] = field(default_factory=list)
    # The headline's versions, oldest first: each line a stamp set, with the letters that stamp carried (12798).
    lines: list[dict] = field(default_factory=list)
    # An ask's answer: the first letter of whoever it waits on that replies to it,
    # cites it, replies to a letter that raised it, or is stamped on it.
    answer: str = ""
    answered_by: str = "reply"
    # An ask's short replies, named by the resident (ask/send --choice): each is a button that sends its words.
    choices: list[str] = field(default_factory=list)
    # ``owner/repo#N`` of the pull request a reply ask is about merging: its merge answers the ask too.
    merges: str = ""
    # What the asker said happens with no answer, and when. A restated ask drops both.
    default_at: str = ""
    default: str = ""
    deferred_until: float = 0
    # The last time a person's letter named the wish (a stamp, or a verdict letter):
    # one after the delivery means they looked, so it stays delivered and never expires.
    heard_at: str = ""
    reopened_at: str = ""
    # Rank is the person's alone: the letter a wish was said in, and each later
    # letter of theirs that moved it to the top. Pick is the resident's.
    said_at: str = ""
    tops: list[dict] = field(default_factory=list)
    pick: dict | None = None
    # The goal this wish serves, by its file name under the self's goals/; empty: none named.
    goal: str = ""
    # Each expectation written on a goal link, oldest first (an attempt): goal, because, expect,
    # by, cost, the link fact's id, and ``judged`` once a wish.judged names that link.
    attempts: list[dict] = field(default_factory=list)
    # "same as?": open wishes this new one may duplicate (placing.py); a board offer, never an ask.
    same: list[str] = field(default_factory=list)

    @property
    def same_as(self) -> str:
        """The wish this one was merged into; empty: none."""
        return str((self.verdict or {}).get("same_as") or "")

    def deferred(self, now: float) -> bool:
        return now < self.deferred_until

    def deferral_line(self) -> str:
        until = datetime.fromtimestamp(self.deferred_until, timezone.utc)
        return f"put off by the person until {until:%Y-%m-%d %H:%M:%SZ}"

    @property
    def default_due(self) -> float:
        """When the default falls due, epoch seconds; 0: none set. A person's "later" moves it."""
        if not self.default_at:
            return 0.0
        return max(datetime.fromisoformat(self.default_at.replace("Z", "+00:00")).timestamp(), self.deferred_until)

    @property
    def ranked_at(self) -> str:
        """When the person last put this wish on top; empty: never, so it is idle."""
        return max([self.said_at, *(t["at"] for t in self.tops)])

    @property
    def attempt(self) -> dict | None:
        """The current expectation: the last one written, judged or not; None: never one."""
        return self.attempts[-1] if self.attempts else None

    @property
    def attempt_open(self) -> bool:
        """An expectation stands and has no verdict yet."""
        return bool(self.attempts) and not self.attempts[-1].get("judged")

    @property
    def left(self) -> dict | None:
        """What is left: the latest restated list, never merged with older ones."""
        return self.lefts[-1] if self.lefts else None

    @property
    def state(self) -> str:
        if self.verdict:
            # Old verdicts explicitly closed the wish. A new delivery-only
            # verdict remains on the result even while its wish needs work.
            if self.verdict.get("delivery_only"):
                return "granting"
            return self.verdict["as"]
        if self.answer:
            return "answered"
        delivered = max((r["at"] for r in self.results if r["delivered"]), default="")
        if delivered:
            # A row the person wrote after the handover is work again, not a footnote on it.
            from .needs import born_after
            if born_after(self, delivered):
                return "granting"
            # Delivered, then expired once nobody looked for EXPIRES: never an
            # acceptance. A correct or a steer after it keeps it delivered.
            if self.heard_at <= delivered and (
                    datetime.now(timezone.utc) - datetime.fromisoformat(delivered) > EXPIRES):
                return "expired"
            return "delivered"
        if self.results:
            return "granting"
        if any(read["by"] == "person" for read in self.reads):
            return "scoped"
        return "read" if self.reads else "heard"

    @property
    def open(self) -> bool:
        return self.state not in SHUT

    @property
    def derived_unconfirmed(self) -> bool:
        return self.origin == "derived" and self.state in {"heard", "read"}

    def unconfirmed(self, now: datetime | None = None) -> bool:
        """Age is assessed by the reader; silence never becomes acceptance."""
        return (self.state == "delivered" or self.derived_unconfirmed) and (
            (now or datetime.now(timezone.utc)) - datetime.fromisoformat(self.at)
            > timedelta(days=60))


ASK_DEFERRAL = 7 * 24 * 60 * 60
EXPIRES = timedelta(days=3)
# A request nobody owes anything on any more: in no queue, done for its thread.
SHUT = frozenset({"accepted", "dropped", "expired", "answered"})


def fold_ask(wish: Wish, data: dict) -> None:
    """What one ``wish`` fact says of the ask's own ending; both folds (here, wishviews) call it."""
    wish.merges = data.get("merges", wish.merges)
    wish.default_at, wish.default = data.get("default_at") or "", data.get("default") or ""


def _person(letter) -> bool:
    # The sender is data.from: the connector writes a person's
    # channel letters, so letter.by is loom:<install> for them.
    return str(letter.data.get("from", "")).startswith(("p-", "person:"))


def boot_install(fact: Fact) -> str | None:
    """Install named by a router grant or loom start, including legacy rows."""
    install = fact.data.get("install")
    if install:
        return str(install)
    return fact.by.removeprefix("loom:") if fact.by.startswith("loom:") else None


def wishes(facts: Iterable[Fact]) -> dict[str, Wish]:
    """Every wish, folded from its facts.

    On the tick's ledger view this is :func:`told`: the same result, kept until
    one of its kinds grows. Unkept, each call unions and walks the whole ledger
    (2.5 s on a 155k-fact home). A plain list, such as a ``read_facts`` copy or a
    what-if with an unwritten stamp, is folded fresh.
    """
    from .ledger import LedgerView
    if isinstance(facts, LedgerView):
        return told(facts)
    if getattr(facts, 'told_wishes', None) is not None:
        return facts.told_wishes()
    ordered = union(facts)
    letters = {str(f.data.get("id", f.id)): f for f in ordered if f.kind == "letter"}
    found: dict[str, Wish] = {}
    for fact in ordered:
        if fact.kind not in {"wish", "wish.read", "wish.result", "wish.verdict", "wish.left",
                             "wish.top", "wish.pick", "wish.goal", "wish.judged", "ask.deferred", "wish.reopened",
                             "ask.presentation", "wish.need", "wish.same"}:
            continue
        d = fact.data
        ident = d["wish"]
        if fact.kind == "wish":
            wish = found.setdefault(ident, Wish(ident, born=fact.at))
            if fact.id != ident:
                wish.stamps.append({"at": fact.at, "by": fact.by,
                                    "letters": [say.letter for say in read_says(d.get("says"))]})
            for say in read_says(d.get("says")):
                if say not in wish.says:
                    wish.says.append(say)
            if not wish.lines or wish.lines[-1]["line"] != d["line"]:
                wish.lines.append({"at": fact.at, "line": d["line"],
                                   "letters": [say.letter for say in read_says(d.get("says"))]})
            wish.sender, wish.line, wish.thread = d["from"], d["line"], d["thread"]
            wish.parent = d.get("parent") or wish.parent
            wish.rec = d.get("rec") or wish.rec
            if d.get("ask_type"):
                wish.ask_type = d["ask_type"]
                wish.steps = d["steps"]
                wish.presentation = fact.id
            kind = d.get("kind")
            wish.kind = ("molt" if kind == "reincarnate" else kind) or wish.kind
            wish.answered_by = d.get("answered_by") or wish.answered_by
            if d.get("choices"):
                wish.choices = [str(c) for c in d["choices"]]
            fold_ask(wish, d)
            wish.verdict = None
        else:
            if ident not in found:
                continue
            wish = found[ident]
            if fact.kind == "ask.presentation":
                wish.ask_type = d["ask_type"]
                wish.steps = d["steps"]
                wish.rec = d["rec"]
                wish.presentation = fact.id
                continue
            if fact.kind == "wish.same":
                # An offer, not news on the wish: its age stays the last stamp's.
                wish.same = [str(w) for w in d.get("candidates") or () if w != ident]
                continue
            if fact.kind == "wish.need":
                # A requirement is the plan's contract, not news: the wish's age stays the last stamp's.
                from .needs import fold
                fold(wish, fact)
                continue
            if fact.kind == "ask.deferred":
                at = datetime.fromisoformat(fact.at).timestamp()
                # A second press on a stale device must not extend an active deferral.
                if not wish.deferred(at):
                    wish.deferred_until = at + d["seconds"]
                continue
            if fact.kind == "wish.reopened":
                if (wish.verdict or {}).get("id") != d["close"]:
                    continue
                wish.verdict = None
                wish.reopened_at = fact.at
            elif fact.kind == "wish.read":
                wish.reading = d["reading"]
                wish.reads.append(dict(d, at=fact.at, writer=fact.by))
            elif fact.kind == "wish.result":
                wish.results.append(dict(d, at=fact.at, writer=fact.by, delivery_id=fact.id))
            elif fact.kind == "wish.top":
                wish.tops.append({"at": fact.at, "ref": d.get("ref"), "by": fact.by})
                continue
            elif fact.kind == "wish.pick":
                wish.pick = {"at": fact.at, "why": d.get("why", ""), "by": fact.by}
                continue
            elif fact.kind == "wish.goal":
                # Which goal the work serves: a link, not news on the wish.
                wish.goal = str(d.get("goal") or "")
                if d.get("expect") and wish.goal:
                    wish.attempts.append({"id": fact.id, "goal": wish.goal, "at": fact.at, "writer": fact.by,
                                          **{k: str(d.get(k) or "") for k in ("because", "expect", "by", "cost")},
                                          "judged": None})
                continue
            elif fact.kind == "wish.judged":
                # The verdict lands on the link it names; a verdict is not news on the wish either.
                for attempt in wish.attempts:
                    if attempt["id"] == d.get("of"):
                        attempt["judged"] = dict(d, at=fact.at, writer=fact.by)
                continue
            elif fact.kind == "wish.left":
                steps = wish.left["steps"] if d.get("same") and wish.left else list(d.get("steps") or ())
                wish.lefts.append({"steps": steps, "at": fact.at, "by": fact.by, "gen": d.get("gen")})
                # A left is the plan, not news on the wish: its age stays the last stamp's.
                continue
            else:
                wish.verdict = dict(d, at=fact.at, writer=fact.by, id=fact.id)
        wish.at = fact.at
    from .needs import cross
    cross(found)
    asked = [w for w in found.values() if w.sender == "resident"]
    if asked:
        _answer(asked, letters, ordered)
    named: dict[str, str] = {}
    for letter in letters.values():
        if letter.data.get("wish") and _person(letter):
            named[str(letter.data["wish"])] = max(named.get(str(letter.data["wish"]), ""), letter.at)
    # A follower's newer boot cannot tell us what code the router has loaded.
    router_gen, router_install, start = None, None, None
    starts = {}
    for fact in ordered:
        if fact.kind == "router":
            try:
                gen = int(fact.data["gen"])
            except (KeyError, TypeError, ValueError):
                continue
            if router_gen is None or gen > router_gen:
                router_gen = gen
                router_install = boot_install(fact)
        elif fact.kind == "loom.started":
            start = fact.data
            if install := boot_install(fact):
                starts[install] = start
    if router_install is not None:
        start = starts.get(router_install)
    for wish in found.values():
        for result in wish.results:
            if not result["delivered"] and start and start.get("commit"):
                from .receipts import held_merge
                # Merged and in the code the loom runs: delivered, until a rollback.
                if (merge := held_merge(result, start)):
                    result.update(delivered=True, held=merge)
        scope = (wish.verdict or {}).get("delivery_id")
        if scope and scope != delivery_id(wish):
            wish.verdict = None
        wish.heard_at = max([named.get(wish.id, ""), wish.reopened_at, *(s["at"] for s in wish.stamps
                             if any(i in letters and _person(letters[i]) for i in s["letters"]))])
        if wish.sender == "person":
            wish.said_at = min((letters[s.letter].at for s in wish.says
                                if s.letter in letters and _person(letters[s.letter])), default="")
        def own_say(say):
            letter = letters.get(say.letter)
            if letter is None:
                return False
            return _person(letter) if wish.sender == "person" else letter.by.startswith("strand:")
        # An ask cites no letter: the resident who writes it is the one saying it.
        asked = wish.sender == "resident" and not wish.says
        wish.origin = ("own" if wish.sender == "self" else
                       "said" if asked or (wish.says and all(map(own_say, wish.says))) else "derived")
    return found


# The home thread routes letters; it holds no answer of its own. Older ledgers carry letters it wrote under its
# former name `brnrd` (#2500 dropped the routing alias, not the history), so that name still reads as a relay.
RELAYS = frozenset({HOME_THREAD, "brnrd"})
# The seed's inbox README says ``opened-by: person:loom``: the loom opened it,
# and no person is named loom. An ask there waits on the operator.
LOOM_OPENER = "person:loom"


def _answer(asked: list[Wish], letters: dict, ordered: list[Fact]) -> None:
    """Each ask's answer, if it has one. The asking thread's own letters never answer
    it: its mail links the ask, and its raises do too."""
    # The latest lease names the thread a strand writes for.
    writers = {str(f.data.get("strand")): str(f.data.get("thread")) for f in ordered if f.kind == "lease"}
    raised: dict[str, set[str]] = {}
    replies_to: dict[str, list[str]] = {}
    for ident, letter in letters.items():
        re, links = answer_edges(letter)
        replies_to.setdefault(re, []).append(ident)
        if links:
            raised[ident] = set(links)
    closed = {letter.data["closes_ask"]: ident for ident, letter in letters.items()
              if letter.by.startswith("loom:") and letter.data.get("closes_ask")}
    # Only a letter that replies to the ask, replies to a letter linking it, or
    # links it can answer it: index those, so each ask reads its own few letters
    # and never every letter (asks x letters was the snapshot's largest cost).
    place = {ident: at for at, ident in enumerate(letters)}
    linking: dict[str, list[str]] = {}
    for ident, links in raised.items():
        for link in links:
            linking.setdefault(link, []).append(ident)
    for ask in asked:
        verdict = ask.verdict or {}
        if verdict.get("as") == "answered" and verdict.get("ref") in letters:
            # The resident stamped the person's letter that answered it (wish <ask> --met letter:).
            ask.answer = verdict["ref"]
            continue
        if ask.id in closed or ask.answered_by != "reply":
            ask.answer = closed.get(ask.id, "")
            continue

        def answers(letter) -> bool:
            if letter.at < ask.born:
                return False
            re, links = answer_edges(letter)
            replies = re == ask.id or ask.id in raised.get(re, ())
            if _person(letter):
                # A reminder can carry several existing asks. Its reply is
                # evidence to review, and a stamp (above) is what answers one.
                if ask.id in raised.get(re, ()) and letters[re].data.get("review_asks"):
                    return False
                return replies or ask.id in links
            # A thread asked onward answers only by replying: a mention is not an answer.
            # The home thread relays to the person and never answers for them.
            writer = writers.get(letter.by.removeprefix("strand:"))
            return (letter.by.startswith("strand:") and replies
                    and writer != ask.thread and writer not in RELAYS)
        stamped = [i for s in ask.stamps for i in s["letters"] if i in letters and _person(letters[i])]
        if stamped:
            ask.answer = stamped[0]
            continue
        near = {*replies_to.get(ask.id, ()), *linking.get(ask.id, ())}
        for link in linking.get(ask.id, ()):
            near.update(replies_to.get(link, ()))
        ask.answer = next((i for i in sorted(near, key=place.__getitem__) if answers(letters[i])), "")


WISH_KINDS = ("wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need", "wish.top", "wish.pick", "wish.goal",
              "wish.judged",
              # A merged result reads delivered only by the commit the loom runs: without
              # loom.started here, told() keeps a finished wish granting and Next build.
              "loom.started",
              "letter", "lease", "ask.deferred", "wish.reopened", "ask.presentation")


def told(facts) -> dict[str, Wish]:
    """``wishes`` once per change to its kinds: a held tick never walks the ledger."""
    from .project import cached_projection
    return cached_projection(facts, "wishes", (), wishes, kinds=WISH_KINDS)


ONBOARDING_WISH = 'brnrd knows the person it works for'


def waits_on(found: dict[str, Wish], main: dict, *, now: float | None = None,
             include_deferred: bool = False) -> dict[str, str]:
    """Who each open ask waits on, derived and never stored.

    An ask is an open wish a resident made, on the thread that asked. It waits
    on that thread's opener. When the opener is a thread that asked onward
    for it (an open ask whose parent is this ask), the wait passes along to
    that thread's opener, until it reaches a person or a thread that has not
    asked. A thread with no opener on record, or one opened by a thread that
    is settled or gone, waits on the operator, as the owners table reads it:
    nobody else will wake for it.
    """
    from .lifecycle import CLOSED
    source = found.ask_rows() if hasattr(found, "ask_rows") else found.values()
    asks = {}
    for w in source:
        if w.open and w.sender == "resident" and (w.parent or w.line != ONBOARDING_WISH):
            asks[w.id] = w
    now = time.time() if now is None else now
    onward: dict[tuple[str, str], Wish] = {}
    for w in asks.values():
        onward.setdefault((w.thread, w.parent), w)
    heads: dict[str, str] = {}
    for ask in asks.values():
        if not include_deferred and ask.deferred(now):
            continue
        seen, current = set(), ask
        while True:
            seen.add(current.id)
            head = str(main.get(current.thread, {}).get("opened-by") or "operator")
            if head == LOOM_OPENER:
                head = "operator"
            opener = head.removeprefix("thread:")
            if head.startswith("thread:") and (opener not in main or main[opener].get("status") in CLOSED):
                head = "operator"
            nxt = onward.get((opener, current.id)) if head.startswith("thread:") else None
            if nxt is None and opener in RELAYS:
                # The home thread opened it for the person and relays the ask: it waits on them.
                head = "operator"
            if nxt is None or nxt.id in seen:
                break
            current = nxt
        heads[ask.id] = head
    return heads


def progress(found: dict[str, Wish], thread: str) -> dict | None:
    """A thread's plan is its person wishes: delivered or accepted over all not dropped."""
    # A compact wish view (the checkpointed loom's) builds a Wish from its stored
    # row on every value access, so ``values()`` decodes every wish in the home;
    # called once per thread row of a boundary or the board, that was most of a
    # tick after #3261. Its thread index serves one thread's rows instead.
    pool = found.iter_rows(thread=thread) if hasattr(found, "iter_rows") else found.values()
    # ``state`` is worked out on every read: read it once per row.
    rows = [(w, state) for w in pool if w.thread == thread and w.sender == "person"
            and (state := w.state) != "dropped"]
    if not rows:
        return None
    plan = {"done": sum(state in {"delivered", "accepted", "expired"} for _, state in rows), "total": len(rows)}
    waiting = sorted((w for w, state in rows if state not in SHUT and state != "delivered"), key=lambda w: w.at)
    if waiting:
        plan["next"] = waiting[0].line
    return plan


# A step's receipt: a pull request URL, 'PR #n' or 'brnrd#n', or a commit sha; a markdown link
# to one of those counts too. A link to a file of the self is a mention, a receipt only under [x].
# A bare #n is context (an issue, a label row), never a receipt.
RECEIPT = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)|(https://github\.com/\S+/pull/\d+)|\b(?:PR |brnrd)#(\d{3,})\b"
                     r"|\b((?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40})\b")


def receipt(thread: str, row: str, box: bool | None = None) -> tuple[str, str] | None:
    """``(kind, ref)`` that makes a Plan row's step done, read before its ` · re:` tail.

    An open ``[ ]`` box is never done. A PR, a pull URL or a sha is a receipt. A link
    to a file of the self (named from its root) is a mention: it counts only when the
    box is ``[x]``, and an ``[x]`` with nothing to cite is done as the README's own row."""
    if box is False:
        return None
    step = row.rpartition(" · re: ")[0] if " · re: " in row else row
    mention = None
    for hit in RECEIPT.finditer(step):
        link, url, number, sha = hit.groups()
        if link is not None:
            if re.search(r"/pull/\d+$", link):
                return "pr", link
            if mention is None and not re.match(r"[a-z]+:", link):
                mention = "file", posixpath.normpath(posixpath.join("threads", thread, link.split("#")[0]))
            continue
        if url is not None:
            return "pr", url
        return ("pr", "#" + number) if number is not None else ("commit", sha)
    if box:
        return mention or ("box", f"threads/{thread}/README.md")
    return None


def landed_results(found: dict[str, Wish], main: dict, by: str) -> list[Fact]:
    """A landed Plan row that ``receipt`` reads as done grants each open wish it cites, no
    verb to forget. A row that only links a doc, or says it waits, grants nothing.

    One result per wish and ref, never delivered: delivered stays declared. The id is
    the pair's, so the same receipt on two rows or two landings is one fact."""
    from .owners import plan_citations
    out, seen = [], {(w.id, r["ref"]) for w in found.values() for r in w.results}
    for thread, data in sorted(main.items()):
        for box, row in data.get("plan_rows") or ():
            got = receipt(thread, row, box)
            if got is None:
                continue
            kind, ref = got
            line = _short(row.rpartition(" · re: ")[0].strip(), 160)
            for ident in plan_citations(row):
                wish = found.get(ident)
                if wish is None or not wish.open or (ident, ref) in seen:
                    continue
                seen.add((ident, ref))
                key = hashlib.sha256(f"{ident} {ref}".encode()).hexdigest()[:12]
                out.append(Fact(kind="wish.result", by=by, id="wish.result:landed-" + key, data={
                    "wish": ident, "kind": kind, "ref": ref, "line": line, "delivered": False}))
    return out


def _moves(wish: Wish, strand: str, since: str, alone: bool) -> list[tuple[str, str]]:
    """``(at, why)`` for each thing that changed what is left on ``wish``."""
    me = "strand:" + strand
    moves = [(wish.born, "new")]
    moves += [(s["at"], "steered: " + ", ".join(_letter_word(x) for x in s["letters"]))
              for s in wish.stamps if s["letters"]]
    moves += [(r["at"], f"result {_short(r['ref'], 40)}") for r in wish.results if not r["delivered"]]
    moves += [(s["at"], "named by this body") for s in wish.stamps
              if s["by"] == me and not s["letters"] and s["at"] >= since]
    moves += [(r["at"], "named by this body") for r in wish.reads
              if r.get("writer") == me and r["at"] >= since and not r["reading"].startswith("waiting:")]
    if alone and since:
        # The thread's only open wish: all of this body's work is its work.
        moves.append((since, "this body's work"))
    return moves


def _answered(wish: Wish, asks: dict[str, str]) -> str:
    """When ``wish`` last said what is left: a left, a park, an ask, a delivery, a verdict.

    ``asks`` is the newest birth of a resident wish under each parent, built in
    one walk by the caller.
    """
    times = [left["at"] for left in wish.lefts]
    times += [r["at"] for r in wish.reads if r["reading"].startswith("waiting:")]
    times += [r["at"] for r in wish.results if r["delivered"]]
    if wish.id in asks:
        times.append(asks[wish.id])
    if wish.verdict:
        times.append(wish.verdict["at"])
    return max(times, default="")


def owed_lefts(found: dict[str, Wish], facts: Iterable[Fact], thread: str, strand: str) -> list[tuple[str, str]]:
    """``(wish, why)`` for each open person wish on ``thread`` moved since it last said
    what is left, and not yet asked of this body at a stop. Derived at every read."""
    from .ledger import kind_facts
    # One walk: the tick's CompactWishes builds a Wish at every value read, and
    # walking every wish once per open row cost the inbox boundary about 180 ms
    # a render (43 rows x 1070 wishes, 2026-12-21).
    rows = []
    asks: dict[str, str] = {}
    for w in found.values():
        if w.sender == "resident" and w.parent:
            asks[w.parent] = max(asks.get(w.parent, ""), w.born)
        if w.thread == thread and w.open and w.sender == "person":
            rows.append(w)
    if not rows:
        return []
    # The lease is this body's start on every install; body.started stays on one machine.
    since = max((f.at for f in kind_facts(facts, "lease") if f.data.get("strand") == strand), default="")
    asked: dict[str, str] = {}
    for f in kind_facts(facts, "left.asked"):
        if f.data.get("strand") == strand and f.at >= since:
            for ident in f.data.get("wishes") or ():
                asked[ident] = max(asked.get(ident, ""), f.at)
    out = []
    for wish in sorted(rows, key=lambda w: w.born):
        answered = max(_answered(wish, asks), asked.get(wish.id, ""))
        moves = _moves(wish, strand, since, len(rows) == 1)
        if wish.state == "delivered":
            # Handed over and waiting on a verdict: only a steer reopens what is left.
            moves = [m for m in moves if m[1].startswith("steered")]
        late = [m for m in moves if m[0] > answered]
        if late:
            out.append((wish.id, "no left yet" if not wish.lefts else max(late)[1]))
    return out


def left_line(owed: list[tuple[str, str]]) -> str:
    """The boundary line the jack refuses a stop on."""
    if not owed:
        return ""
    named = " · ".join(f"{ident} ({why})" for ident, why in owed[:STEERS * 2])
    more = f" · +{len(owed) - STEERS * 2} more" if len(owed) > STEERS * 2 else ""
    return f"left? {named}{more}"


def _letter_word(ident: str) -> str:
    """A person letter by its number, others by their id."""
    return ident.rpartition(":")[2] if ident.startswith("letter:") else ident


def opened_results(found: dict[str, Wish], opened: Iterable[Fact], by: str) -> list[Fact]:
    """A ``pr.opened`` is a result on its thread's wish when the thread has exactly one
    open person wish: no other wish could own the work. Same id as a landed row's."""
    # One pass over the wishes, grouped by thread: scanning all of them per
    # pr.opened was quadratic (1063 wishes x 691 opened, 2.6 s on a live copy,
    # and CompactWishes rebuilds a Wish per value access).
    seen = set()
    open_by_thread: dict[str, list[Wish]] = {}
    for w in found.values():
        for r in w.results:
            seen.add((w.id, r["ref"]))
        if w.open and w.sender == "person":
            open_by_thread.setdefault(w.thread, []).append(w)
    out = []
    for fact in opened:
        thread, url = fact.data.get("thread"), fact.data.get("url")
        rows = open_by_thread.get(thread, ())
        # A wish born after the pull request was not what it was opened for.
        if len(rows) != 1 or not url or (rows[0].id, url) in seen or rows[0].born > fact.at:
            continue
        ident = rows[0].id
        seen.add((ident, url))
        key = hashlib.sha256(f"{ident} {url}".encode()).hexdigest()[:12]
        out.append(Fact(kind="wish.result", by=by, id="wish.result:landed-" + key, data={
            "wish": ident, "kind": "pr", "ref": url, "line": f"PR #{fact.data.get('number')} opened",
            "delivered": False}))
    return out


def opened_results_of(facts, by: str) -> list[Fact]:
    """``opened_results`` over the ledger, once per change to a kind it reads.

    A held tick asks every tick; the answer moves only when a wish row, a letter
    or a ``pr.opened`` arrives, never on a renewal.
    """
    from .project import cached_projection
    return cached_projection(
        facts, "opened-results", (by,),
        lambda rows: opened_results(told(facts), [f for f in rows if f.kind == "pr.opened"], by),
        kinds=WISH_KINDS + ("pr.opened",))


def plan_word(found: dict[str, Wish], thread: str) -> str:
    plan = progress(found, thread)
    return f"{plan['done']}/{plan['total']}" if plan else "—"


STEERS = 3


def steer_candidates(found: dict[str, Wish], thread: str) -> list[Wish]:
    """Open person wishes a follow-up on ``thread`` may steer, newest first."""
    return sorted((w for w in found.values() if w.thread == thread and w.open
                   and w.sender == "person"), key=lambda w: w.at, reverse=True)


def pointed(found: dict[str, Wish], thread: str | None, body: str) -> list[Wish]:
    """Open wishes and asks on ``thread`` (every thread: None) a letter's words point at:
    named by id, or sharing two words with its line; named first, then by words shared."""
    from .recall import MIN_SHARED, words
    said = set(words(body))
    rows = []
    for w in found.values():
        if (thread is not None and w.thread != thread) or not w.open:
            continue
        named, shared = w.id in body, len(said & set(words(w.line)))
        if named or shared >= MIN_SHARED:
            rows.append((not named, -shared, w.at, w))
    return [row[-1] for row in sorted(rows, key=lambda row: row[:3])][:STEERS]


def untouched_line(found: dict[str, Wish], thread: str | None, letter: str, body: str) -> str:
    """Said at the act, once: a reply to a person letter that touched no wish,
    and what the letter's words point at (prompts-remake, letter 10095)."""
    rows = pointed(found, thread, body) if thread else []
    if not rows:
        return f"{letter} touched no wish"
    named = " · ".join(f'{w.id} "{_short(w.line, 40)}"' for w in rows)
    return f"{letter} touched no wish; its words point at {named} (if it steers one: wish <w-id> --say {letter})"


def steers_refusal(found: dict[str, Wish], thread: str | None) -> str:
    rows = steer_candidates(found, thread) if thread else []
    if not rows:
        return ""
    named = " | ".join(f'--wish {w.id} ("{_short(w.line, 40)}")' for w in rows[:STEERS])
    more = f" | wishes --thread {thread}" if len(rows) > STEERS else ""
    return f"if it steers a wish on {thread}: {named}{more}; else "


def _short(value: str, size: int) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= size else text[:size - 1] + "…"


def waits_word(head: str) -> str:
    return f" · their word moves: {head}"


def wish_line(wish: Wish, *, now: float | None = None) -> str:
    state = wish.state
    if wish.sender == "resident" and state not in SHUT and wish.deferred(time.time() if now is None else now):
        state = wish.deferral_line()
    if wish.origin == "derived":
        state += ", derived"
    if wish.unconfirmed():
        state += ", unconfirmed"
    ref = wish.results[-1]["ref"] if wish.results else "-"
    return f"{_short(wish.id, 48)} · {state} · {_short(wish.line, 160)} · {_short(ref, 120)}"


def wish_plan(wish: Wish) -> tuple[dict | None, list[list[str]]]:
    """Latest remaining steps and the letter groups that arrived after them."""
    left = wish.left
    after = max(wish.born, left["at"]) if left is not None else wish.born
    return left, [stamp["letters"] for stamp in wish.stamps
                  if stamp["letters"] and stamp["at"] > after]


def wish_plans(told: dict, facts=None, *, thread=None) -> dict:
    """Project the plan and newest applicable park of each wish for compact summaries."""
    from .waits import live, park_thread, unresolved

    parks = live(told) if facts is None else unresolved(told, facts)
    parked = {}
    for wish, read in parks:
        if thread is not None and park_thread(wish, read, facts) != thread:
            continue
        if wish.id not in parked or read["at"] >= parked[wish.id]["at"]:
            parked[wish.id] = read
    return {wish.id: (*wish_plan(wish), parked.get(wish.id)) for wish in told.values()}


def wish_tree(wish: Wish, bodies: dict[str, str] | None = None, rows=(), *, plan=None,
              heard: list[tuple[str, str]] = ()) -> list[str]:
    """One open wish as the wake shows it: done from its results, the latest left,
    and the steers that came after it. ``rows`` are Plan rows, read only for a wish
    that has no left yet. ``heard`` is ``(at, letter)`` for each person letter, oldest first:
    an open ask lists those since it was raised, so the body checks each for its answer."""
    lines = [wish_line(wish)]
    if wish.sender == "resident":
        return lines + ask_heard(wish, bodies, heard)
    from .needs import count_line, wake_rows
    if wish.needs:
        # One count line and the first five waiting rows, then how many more; the whole list is one read away.
        lines.append(f"  {count_line(wish)} · whole list: wish {wish.id} --needs")
        lines += wake_rows(wish)
    refs = list(dict.fromkeys(r["ref"] for r in wish.results))
    if refs:
        more = f" · +{len(refs) - 5}" if len(refs) > 5 else ""
        lines.append("  done: " + " · ".join(_short(ref, 60) for ref in refs[-5:]) + more)
    left, since, parked = plan if plan is not None else wish_plans({wish.id: wish})[wish.id]
    if left is not None:
        steps = " · ".join(_short(step, 100) for step in left["steps"][:8]) or "(no step listed)"
        lines.append(f"  left (gen {left['gen']}, {left['at'][5:16].replace('T', ' ')}): {steps}")
    elif wish.state != "delivered":
        from .owners import plan_citations
        cited = [_short(row.rpartition(" · re: ")[0] or row, 80) for box, row in rows
                 if box is not False and wish.id in plan_citations(row) and receipt(wish.thread, row) is None]
        lines.append("  left: none said yet" + ("; README rows citing it: " + " · ".join(cited[:3]) if cited else ""))
    if parked is not None:
        condition = parked["wait"].get("on")
        if condition:
            lines.append("  waits on: " + _short(condition, 120))
    if since:
        said = [f'{_letter_word(i)} "{_short(bodies.get(i, "") if bodies is not None else "", 60)}"'
                for letters in since[-3:] for i in letters[:1]]
        lines.append("  steered since: " + " · ".join(said))
    return lines


def ask_heard(ask: Wish, bodies: dict[str, str] | None, heard) -> list[str]:
    """The person's letters since an open ask was raised: one may already answer it (#3077)."""
    since = [ident for at, ident in heard if at >= ask.born]
    if not since:
        return []
    said = " · ".join(
        f'{_letter_word(i)} "{_short(bodies.get(i, "") if bodies is not None else "", 60)}"'
        for i in since[-3:])
    more = f" · +{len(since) - 3} more" if len(since) > 3 else ""
    if ask.ask_type == "action":
        close = f"closes on a checked act (wish {ask.id} --accept act --ref <receipt>) or their own 'done'"
    else:
        close = f"if one answers it: wish {ask.id} --met letter:<id>"
    return [f"  the person wrote since it was asked: {said}{more} · {close}"]


def _delivered_lines(wish: Wish) -> list[str]:
    """A delivered wish's one line, and its count line while rows it left wait."""
    from .needs import count_line, waiting
    return [wish_line(wish)] + ([f"  {count_line(wish)}"] if waiting(wish) else [])


class _LetterBodies:
    """Letter id to text for wake quotes; a stripped compact letter hydrates on use."""

    def __init__(self, source, letters):
        self._source = source
        self._letters = {str(f.data.get("id", f.id)): f for f in letters}
        self._cache: dict[str, str] = {}

    def get(self, ident, default=""):
        if ident in self._cache:
            return self._cache[ident]
        fact = self._letters.get(ident)
        if fact is None:
            return default
        data = fact.data or {}
        text = data.get("body")
        if text is None:
            body_of = getattr(self._source, "body_of", None)
            text = body_of(fact) if body_of is not None else None
        value = "" if text is None else str(text)
        self._cache[ident] = value
        return value


def wake_wishes(facts: Iterable[Fact], thread: str, plan_rows=(), told: dict | None = None) -> str:
    source = facts
    facts = list(facts)
    told = wishes(facts) if told is None else told
    rows = [w for w in told.values() if w.thread == thread and w.open]
    if not rows:
        return ""
    rows.sort(key=lambda w: (w.sender != "resident", w.id))
    bodies = _LetterBodies(source, [f for f in facts if f.kind == "letter"])
    heard = sorted((f.at, str(f.data.get("id", f.id))) for f in facts if f.kind == "letter" and _person(f)) \
        if any(w.sender == "resident" for w in rows) else []
    section = "## Wishes\n"
    # The last reopen, while the wish that reopened it is still open here.
    held = {w.id for w in rows}
    reopen = max((f for f in facts if f.kind == "thread.reopened" and f.data.get("thread") == thread
                  and f.data.get("wish") in held), key=lambda f: f.at, default=None)
    if reopen is not None:
        d = reopen.data
        section += (f"reopened {reopen.at[5:16].replace('T', ' ')}: {d['wish']} placed by "
                    f"{reopen.by.removeprefix('strand:')} on a thread {d['was']}"
                    + (f" as: {_short(d['why'], 120)}" if d.get("why") else "") + "\n")
    # A delivered wish waits only on its acceptance; its result is the receipt, so
    # it takes its one line, without the tree, instead of crowding the README out.
    plans = wish_plans({w.id: w for w in rows[:20]}, facts, thread=thread)
    section += "".join(line + "\n" for w in rows[:20]
                       for line in (_delivered_lines(w) if w.state == "delivered" else wish_tree(w, bodies, plan_rows, plan=plans[w.id], heard=heard)))
    if len(rows) > 20:
        section += f"+{len(rows) - 20} more · wishes --thread {thread}\n"
    return section


def insert_wishes(prompt: str, section: str) -> str:
    """Follow the Plan, or the thread README when it has no Plan yet."""
    start = prompt.find("## Plan\n")
    if start < 0:
        start = prompt.find("## threads/")
    end = prompt.find("\n## ", start + 3) if start >= 0 else -1
    if end < 0:
        return prompt + "\n" + section
    return prompt[:end + 1] + section + prompt[end + 1:]


def delivery_id(wish: Wish | None) -> str | None:
    """The fact that offered the current delivery."""
    return next((r.get("delivery_id") for r in reversed(wish.results) if r["delivered"]), None) if wish else None
