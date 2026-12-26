"""boundary.md, wake.md, and the files a body writes into port/out."""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from brr.daemon2.facts import Fact
from .ledger import FRESH_MOLT, LEGACY_FRESH_MOLT, LedgerView, kind_facts
from .project import cached_projection
from .openings import finish as finish_opening, retryable as retryable_opening

#: The whole wake a body received, in the order it was built (loom.write_wake): what a
#: resting stop measures the next boot against (nextboot.py).
RECEIVED = "received.md"
from . import refs as refs_mod

from .home import (
    atomic_write, channel_parts, home_of_room, is_channel, mint, strand_of_room, thread_of,
)


def wake_parts(env) -> tuple[str, str]:
    """(core, occasion) for a body with a system slot.

    The core is "" when the self's recipe kept it in the wake; the occasion
    is then the whole wake, so the core is never lost.
    """
    core = env.get("BRNRD_CORE", "")
    text = Path(core).read_text() if core and Path(core).is_file() else ""
    if not text:
        return "", Path(env["BRNRD_WAKE"]).read_text()
    return text, Path(env["BRNRD_OCCASION"]).read_text()


class PortError(RuntimeError):
    """A port file or an address the loom will not guess its way past."""


class Missing(PortError):
    """Everything a send lacks, in one refusal (self threads/linking, step 1).

    Each item is ``(why, add, after)``: the rule's words, the flag that supplies it (or the mark,
    for the door), and the ``--wish`` value it binds after, if any. The send verb prints the whole
    command with every ``add`` in place, so one copy answers every rule at once."""

    def __init__(self, items: list[tuple[str, str, str | None]], re: str | None = None):
        self.items, self.re = list(items), re
        count = len(self.items)
        head = "send: one thing missing" if count == 1 else f"send: {count} things missing"
        super().__init__(head + ":\n" + "\n".join(
            f"  {n}. {why}\n     add: {add}" for n, (why, add, _after) in enumerate(self.items, 1)))


class NeedMissing(ValueError):
    """A first stamp onto a person's wish that says nothing of what it asks: a flag to add, not a stop."""

    def __init__(self, text: str, wish: str):
        super().__init__(text)
        self.wish = wish


CLOCK = r"\d{4}-\d\d-\d\d \d\d:\d\dZ"


def clock(now=None) -> str:
    # Read the clock through time.time() so a frozen-clock test (which patches
    # time.time) freezes this header too; gmtime(None) would read the OS clock.
    if now is None:
        now = time.time()
    return time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(now))


_HEADER = re.compile(rf"<!-- port (\S+) gen (\d+)(?: · {CLOCK})? · owed([^>]*)-->")
_ITEM = re.compile(
    r"^- (?P<id>\S+) · from (?P<sender>\S+) · reply (?P<reply>\S+)"
    r"(?P<mark> · compact)? — (?P<first>.*)$"
)


@dataclass
class LetterView:
    id: str
    sender: str
    reply: str
    body: str
    compact: bool = False


@dataclass
class Boundary:
    strand: str = ""
    gen: int = 0
    ids: list[str] = field(default_factory=list)
    letters: list[LetterView] = field(default_factory=list)
    settled: str | None = None
    first_words: dict[str, str] = field(default_factory=dict)


def parse_boundary(text: str) -> Boundary:
    """Parse a boundary or the owed section of a wake. Empty text is nothing owed.

    A non-empty text with no port header, or a header that disagrees with the
    letter list, is corrupt. The jack fails open on that; it does not guess.
    """
    if not text or not text.strip():
        return Boundary()
    header = _HEADER.search(text)
    if header is None:
        raise PortError("boundary has no port header")
    ids = header.group(3).split()
    letters: list[LetterView] = []
    current: LetterView | None = None
    settled = None
    first_words = {}
    for line in text[header.end():].splitlines():
        # Continuation first: a blank line inside a body renders as two
        # spaces, and must not end the letter (#2223 review).
        if line.startswith("  ") and current is not None:
            current.body += "\n" + line[2:]
            continue
        if line.startswith("first-word: "):
            _, ident, at = line.split(maxsplit=2)
            first_words[ident] = at
            current = None
            continue
        if line.startswith("settled:"):
            settled = line.partition(":")[2].strip()
            current = None
            continue
        # Only a "- " line is a letter. Any other line is the loom telling the
        # body something: a jack still running the code from before a move
        # meets kinds it never knew (moved: crashed one at a0552d77), so it
        # skips them instead of listing them.
        if not line.startswith("- "):
            current = None
            continue
        match = _ITEM.match(line)
        if match:
            current = LetterView(
                id=match.group("id"), sender=match.group("sender"),
                reply=match.group("reply"), body=match.group("first"),
                compact=bool(match.group("mark")),
            )
            letters.append(current)
            continue
        raise PortError(f"boundary line is not a letter: {line!r}")
    if [letter.id for letter in letters] != ids:
        raise PortError("owed ids do not match the letter list")
    return Boundary(strand=header.group(1), gen=int(header.group(2)),
                    ids=ids, letters=letters, settled=settled, first_words=first_words)


def _reply(letter: Fact, sender_threads: dict[str, str], own: str,
           channels: dict[str, str]) -> str:
    """Where an answer goes: the sender's thread, a person's chat, or nowhere.

    ``-`` means nobody is waiting for words. A thread never names itself: a
    live haiku body answered its own thread, owed itself the answer, and its
    successor acknowledged that into three more.
    """
    thread = sender_threads.get(letter.by.removeprefix("strand:"))
    if thread and thread != own:
        return f"thread:{thread}"
    # A notice about a person's letter (a late one that climbed, say) answers to
    # the chat the letter came from: the body was told `-` and noted an answer
    # nobody heard (live, 2026-10-12).
    return (channels.get(str(letter.data.get("id")))
            or channels.get(str(letter.data.get("about")), "-"))


def letter_attachments(root: Path, facts: list[Fact]) -> dict[str, list[str]]:
    """Resolve a letter's cited source into lines both body deliveries can use.

    Bodies share the host filesystem: name the stored blob, without copying
    it into each room or putting binary data in the wake. The line says what
    the file is, read from its bytes (``attachment.line``).
    """
    if isinstance(facts, LedgerView):
        return facts.project_letters("attachments", str(root.resolve()),
                                     lambda rows, selected: _letter_attachments(root, rows, selected))
    return cached_projection(facts, "attachments", str(root.resolve()),
                             lambda rows: _letter_attachments(root, rows))


def _letter_attachments(root, facts, selected=None):
    sources = facts.by_id if isinstance(facts, LedgerView) else {f.id: f for f in kind_facts(facts, "source")}
    blobs = facts.by_id if isinstance(facts, LedgerView) else {f.id: f for f in kind_facts(facts, "blob")}
    folder = root.resolve() / "blobs"
    result = {}
    for letter in (kind_facts(facts, "letter") if selected is None else selected):
        if letter.kind != "letter":
            continue
        source = sources.get(letter.data.get("cites"))
        if source is None or source.kind != "source":
            continue
        lines = []
        # Follow this source's blob facts: identical bytes can arrive under
        # different filenames (and hence MIME types) in another source.
        for ref in source.after:
            blob_fact = blobs.get(ref)
            blob = blob_fact.data if blob_fact is not None and blob_fact.kind == "blob" else None
            if blob is not None and blob["sha"] in source.data.get("blobs", ()):
                from .attachment import line
                lines.append(line(folder / blob["sha"], blob["mime"], blob["size"]))
        from .attachment import too_large
        missing = list(source.data.get("blobs_missing", ()))
        large = list(source.data.get("blobs_large", ()))
        # One rule for every line: the file's own place in the message,
        # 1-based, "k of N" when N > 1. Missing and large carry their index;
        # the fetched files fill the places left over, in the order they came.
        taken = set(missing) | {index for index, _ in large}
        total = max(len(lines) + len(missing) + len(large), max(taken, default=-1) + 1)
        free = [index for index in range(total) if index not in taken]

        def label(index):
            return f"attachment {index + 1} of {total}" if total > 1 else "attachment"

        lines = [line.replace("attachment: ", f"{label(index)}: ", 1) for index, line in zip(free, lines)]
        lines.extend(f"{label(index)} could not be fetched" for index in missing)
        lines.extend(too_large(label(index), size) for index, size in large)
        result[letter.id] = lines
    return result


#: A triage branch's flag on ``send``.
_TRIAGE_FLAG = {"correction": "correction", "silent": "silent", "held": "hold"}


def letter_replies(facts: list[Fact]) -> dict[str, str]:
    """Reply context for inbound sources; an unknown native id is not a letter id."""
    if isinstance(facts, LedgerView):
        return facts.project_letters("reply-context", (), _letter_replies)
    # The build gets sources and letters only: the senders' threads come from the
    # view. Asked of those rows they were a whole replay, and one without a lease.
    from .project import sender_threads
    return cached_projection(facts, "reply-context", (),
                             lambda rows: _letter_replies(rows, threads=sender_threads(facts)))


# A non-reply is read against the last turns on its channel, from the person and the resident;
# a letter within BURST seconds of the person's previous one, with nothing of ours
# between, follows that one directly and carries nothing extra.
TURNS = 4
BURST = 600


def _letter_body(facts, fact: Fact) -> str:
    """A letter's text, restoring a stripped checkpoint body from its ledger row."""
    data = fact.data or {}
    if "body" in data:
        return str(data.get("body") or "")
    body_of = getattr(facts, "body_of", None)
    if body_of is not None:
        return str(body_of(fact) or "")
    return str(data.get("body") or "")


def _letter_replies(facts, selected=None, threads=None):
    sources = facts.by_id if isinstance(facts, LedgerView) else {f.id: f for f in kind_facts(facts, "source")}
    letters = facts.named_letters if isinstance(facts, LedgerView) else {str(f.data.get("id") or f.id): f for f in kind_facts(facts, "letter")}
    result = {}
    picked = None if selected is None else {letter.id for letter in selected}
    turns: dict[str, list[Fact]] = {}
    # Canonical order: a letter is read against the turns before it, so its
    # line never changes once projected.
    for letter in kind_facts(facts, "letter"):
        source_fact = sources.get(letter.data.get("cites"))
        source = source_fact.data if source_fact is not None and source_fact.kind == "source" else {}
        channel = str(letter.data.get("to") or "")
        if not is_channel(channel):
            channel = str(source.get("channel") or "")
        before = turns.setdefault(channel, []) if channel else []
        if channel:
            before.append(letter)
        if picked is not None and letter.id not in picked or letter.data.get("to") == channel:
            continue
        native = source.get("re")
        if native in (None, ""):
            before = before[:-1]
            if not before or _follows(before[-1], letter):
                continue
            if threads is None:
                from .project import sender_threads
                threads = sender_threads(facts)
            result[letter.id] = "\n".join(
                ["not a reply; the conversation before it on this channel:"]
                + [_turn_line(turn, letter, threads, _letter_body(facts, turn))
                   for turn in before[-TURNS:]])
            continue
        target = letters.get(letter.data.get("re"))
        if target is not None:
            first = _letter_body(facts, target).split("\n", 1)[0]
            result[letter.id] = f"replying to your {letter.data['re']}: {first}"
        else:
            result[letter.id] = f"replying to an earlier message ({native})"
    return result


def _seconds_between(earlier: Fact, later: Fact) -> float | None:
    try:
        return (datetime.fromisoformat(later.at) - datetime.fromisoformat(earlier.at)).total_seconds()
    except (TypeError, ValueError):
        return None


def _follows(previous: Fact, letter: Fact) -> bool:
    """``letter`` is a later letter of a burst: the person's previous one came just before, unanswered."""
    if is_channel(str(previous.data.get("to") or "")):
        return False
    seconds = _seconds_between(previous, letter)
    return seconds is not None and seconds < BURST


def _turn_line(turn: Fact, letter: Fact, threads: dict[str, str], body: str | None = None) -> str:
    text = body if body is not None else str(turn.data.get("body") or "")
    first = " ".join(text.split("\n", 1)[0].split())
    first = first if len(first) <= 160 else first[:159] + "…"
    sender = str(turn.data.get("from") or "")
    who = threads.get(sender, sender) if is_channel(str(turn.data.get("to") or "")) else sender
    seconds = _seconds_between(turn, letter)
    age = ""
    if seconds is not None:
        minutes = max(0, int(seconds // 60))
        age = " · " + (f"{minutes // 1440}d" if minutes >= 1440 else
                       f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m") + " before"
    return f"{turn.data.get('id', turn.id)} · {who}{age} — {first}"


def _letter_lines(letter: Fact, reply: str, compact: bool,
                  attachments: list[str] | tuple[str, ...] = (), context: str = "") -> list[str]:
    body = str(letter.data.get("body") or "")
    first, *rest = body.split("\n") if body else [""]
    mark = " · compact" if compact else ""
    lines = [
        f"- {letter.data['id']} · from {letter.data.get('from', '')} · "
        f"reply {reply}{mark} — {first}"
    ]
    if not compact:
        lines.extend(f"  {extra}" for extra in rest)
    # The file is the letter's content: it sits under the text, before the conversation tail.
    lines.extend(f"  {attachment}" for attachment in attachments)
    lines.extend(f"  {line}" for line in context.splitlines())
    return lines


#: A child thread's ``now`` word that earns it a line: a body is on it or waiting on fuel.
MOVING = frozenset({"working", "holding", "paced", "pending", "unidentified"})


@dataclass
class BoundaryText:
    """A rendered boundary with slots for the two accounting fields."""

    header: str
    status: str
    before_over: str
    after_over: str
    _display: tuple[str, str] | None = field(default=None, init=False)
    _text: str = field(default="", init=False)

    def with_budget(self, budget: str = "", over: str = "") -> str:
        display = (budget, over)
        if self._display != display:
            budget_suffix = f" · {budget}" if budget else ""
            over_line = f"{over}\n" if over else ""
            self._text = (
                f"{self.header}{budget_suffix}{self.status}\n"
                f"{self.before_over}{over_line}{self.after_over}"
            )
            self._display = display
        return self._text


def opened_line(line: str) -> bool:
    return line.startswith("opened: ") or (
        line.startswith("idle: ") and "more opened here" in line)


def opened_lines(thread: str, opened, forge: str = "", *, opened_since: float | None = None) -> list[str]:
    children, idle = [], 0
    for row in opened:
        if row['opened-by'] != f"thread:{thread}" or row['status'] in {"settled", "retired"}:
            continue
        now, _, detail = row['now'].partition(' ')
        # A pull request's age is said in minutes too: a kept render may be 30 s old (loom.RENDER_MAX_AGE).
        prs = [re.sub(r" (\d+)s$", lambda m: f" {int(m[1]) // 60}m", pr) for pr in row.get('prs') or []]
        # Only a moving thread gets a line (wake-vision); a due park is moving by the notice it owes.
        moved = row.get('activity_at', 0) > opened_since if opened_since is not None else bool(prs)
        if now not in MOVING and not row['owed'] and not moved:
            idle += 1
            continue
        # Child fuel is not a change of state; ages cost at most one write a minute.
        if re.fullmatch(r"\d+[smhd]", detail):
            now += ' ' + (f"{int(detail[:-1]) // 60}m" if detail.endswith('s') else detail)
        # The jack reads ``split()[1:3]`` and what follows `` · owed ``: new fields go after it.
        fields = [f"owed {row['owed']}", *prs]
        if row.get('waits'):
            fields.append(f"waits {row['waits']}")
        if row.get('headline'):
            fields.append(row['headline'])
        if forge:
            fields.append(f"{forge}/{row['thread']}")
        children.append(f"opened: {row['thread']} {now} · " + " · ".join(fields))
    if idle:
        children.append(f"idle: {idle} more opened here (brnrd runtime threads)")
    return children


def render_boundary(strand: str, gen: int, thread: str, letters: list[Fact],
                    shown: set[str], sender_threads: dict[str, str], fuel: str = "",
                    settled: str | None = None,
                    channels: dict[str, str] | None = None,
                    opened: list[dict] | tuple[dict, ...] = (), plan: str = "",
                    replies: dict[str, str] | None = None,
                    attachments: dict[str, list[str]] | None = None,
                    reply_context: dict[str, str] | None = None,
                    budget: str = "", over: str = "", repaired: str = "",
                    body: str = "", face: str = "", left: str = "", moved: str = "",
                    library: str = "", forge: str = "", band: str = "",
                    done: str = "", room: str = "", cited: str = "", idle: str = "",
                    park_reminder: str = "", next_wake: str = "",
                    waits: tuple[str, ...] | list[str] = (), held_next: str = "",
                    rest_price: str = "", pace: str = "",
                    runs: tuple[str, ...] | list[str] = (),
                    heavy_holds: tuple[str, ...] | list[str] = (),
                    defer_budget: bool = False) -> str | BoundaryText:
    """Shown letters keep their first line, reply context and attachments when compacted.

    ``budget`` sits before the plan: the jack compares what follows `` · plan ``,
    and spend that moves on every call is not news.
    """
    from .dispositions import is_person

    # The port header and letter blocks must use the same person-first order.
    letters = sorted(letters, key=lambda letter: not is_person(letter))
    lines = [
        f"<!-- port {strand} gen {gen} · {clock()} · owed "
        + " ".join(str(letter.data['id']) for letter in letters) + " -->",
        f"status: thread {thread}"
        + (f" · {fuel}" if fuel else ""),
        "owed:",
    ]
    lines[2:2] = waits
    lines[2:2] = heavy_holds
    if runs:
        # This thread's runs still in flight: what the next body's wake lists.
        lines[2:2] = [f"runs: {row}" for row in runs]
    if park_reminder:
        lines.insert(2, park_reminder)
    lines[2:2] = [f"first-word: {letter.data.get('id', letter.id)} {letter.at}"
                  for letter in letters if is_person(letter)]
    if left:
        # What the stop will ask for; never after `` · plan``, so it wakes nobody.
        lines.insert(2, left)
    if band:
        # The open asks (requests R4): the jack says it again only when a flavour changes.
        lines.insert(2, band)
    if done:
        lines.insert(2, done)
    if moved:
        # Its own line too: the jack shows a new one once, at the next post.
        lines.insert(2, moved)
    if cited:
        # A closure the README cites (boot-review §3a): shown once, never a step.
        lines.insert(2, cited)
    if idle:
        # A quiet face with fuel ahead of pace: what this thread could move (idle.py), one unit to the jack.
        lines.insert(2, idle.rstrip("\n"))
    if face:
        # Its own line, never after `` · plan``: a proposal is not news that wakes a held body.
        lines.insert(2, face)
    over_slot = object()
    lines.insert(2, over_slot)
    if repaired:
        lines.insert(2, repaired)
    if library:
        lines.insert(2, library)
    if body:
        lines.insert(2, body)
    if room:
        # A person's channel off their own baseline (roomsense): every body on the seat sees it.
        lines.insert(2, room)
    if settled is not None:
        lines.insert(2, f"settled: {settled}")
    lines[2:2] = opened_lines(thread, opened, forge)
    for letter in letters:
        compact = str(letter.data["id"]) in shown
        reply = replies.get(letter.id, "-") if replies is not None else _reply(letter, sender_threads, thread, channels or {})
        lines.extend(_letter_lines(letter, reply, compact, (attachments or {}).get(letter.id, ()),
                                   (reply_context or {}).get(letter.id, "")))
        if not compact and is_channel(reply):
            from .dispositions import is_person
            if is_person(letter):
                lines.append(
                    'Intake guidance: Acknowledge with send --ack --re <letter> --to <reply> '
                    '--wish <id>|new:"<outcome>" [--need "<requirement>" --says "<source>"]; '
                    'repeat --wish for each outcome. For an explicit answer, use send --answer <ask>.'
                )
    if pace:
        # Its own line, not the status line: the jack shows the status line only when the plan moves,
        # and fuel written there reaches the body at a wake, not at the step where the burn changed.
        lines.insert(2, pace)
    if rest_price:
        lines.append(f"<!-- rest price: {rest_price} -->")
    if next_wake:
        lines.append(f"wakes at: {next_wake}")
    if held_next:
        lines.append(f"held next: {held_next}")
    lines.append("")
    over_index = lines.index(over_slot)
    text = BoundaryText(
        "\n".join(lines[:2]),
        f" · {plan}" if plan else "",
        "".join(f"{line}\n" for line in lines[2:over_index]),
        "\n".join(lines[over_index + 1:]),
    )
    return text if defer_budget else text.with_budget(budget, over)


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise PortError("port file missing frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise PortError("port file unclosed frontmatter")
    found: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise PortError(f"port frontmatter not key: value: {line!r}")
        key, value = line.split(":", 1)
        found[key.strip()] = _unquote(value.strip())
    body = text[end + 5:]
    if body.startswith("\n"):
        body = body[1:]
    found["body"] = body.rstrip("\n")
    return found


def _quote(value) -> str:
    """One line per field: a value with a newline, or one that opens with a
    quote, is written as a JSON string. A raw newline would end the field and
    make its next line a field of its own, or close the frontmatter early."""
    value = str(value)
    return json.dumps(value) if "\n" in value or "\r" in value or value != value.strip() or value.startswith('"') else value


def _unquote(value: str) -> str:
    if value.startswith('"'):
        try:
            loaded = json.loads(value)
        except ValueError:
            return value
        if isinstance(loaded, str):
            return loaded
    return value


def _front(fields: dict[str, str], body: str = "") -> str:
    lines = ["---", *[f"{key}: {_quote(value)}" for key, value in fields.items()], "---"]
    text = "\n".join(lines) + "\n"
    if body:
        text += body if body.endswith("\n") else body + "\n"
    return text


def write_port(room: Path, stem: str, text: str) -> None:
    atomic_write(Path(room) / "port" / "out" / f"{stem}.md", text)
    from .wake import poke
    if Path(room).parent.name == "rooms":
        poke(home_of_room(room).root)


def _full_re(room: Path, re: str) -> str:
    """A bare stem that names exactly one owed letter becomes its full id.

    The router demo's haiku answered ``--re imf8b`` for ``p-test/imf8b``: the
    answer handled nothing, the letter stayed owed, and the body answered it
    twice. Anything else passes through untouched; a reply may name a letter
    that is no longer owed.
    """
    if "/" in re:
        return re
    path = room / "port" / "in" / "boundary.md"
    try:
        ids = parse_boundary(path.read_text()).ids if path.is_file() else []
    except PortError:
        return re
    matches = [item for item in ids if item.endswith("/" + re)]
    return matches[0] if len(matches) == 1 else re


def _letter_re(letters: dict, re: str) -> str:
    """``--re`` in any form the loom prints (ids.matches) as the one full letter id it names.

    A whole id the ledger does not hold passes as given, as it always has: a notice (``loom/…``), a
    reply naming a letter held elsewhere (``<strand>/<stem>``, ``cloud:…``). A short form that
    names several letters, or a prefix (``draft-06e4``) that names none, is refused with the
    closest letters and their first lines."""
    from .ids import PREFIX_MIN, letter_pool, matches, refusal
    found = matches(letters, re)
    if len(found) == 1:
        return found[0]
    if not found and ("/" in re or ":" in re or len(re) < PREFIX_MIN):
        return re
    raise PortError("send --re: " + refusal("letter", re, found, letter_pool(letters)))


_CLEAN_KINDS = frozenset({"found", "done", "failed", "question", "proposal"})


def clean_accepts(room: Path, kind: str | None, refs: list[str] | tuple[str, ...],
                  body: str) -> bool:
    """A clean letter is an enum, checked refs, and no free text.

    A ref is a path that exists in the self or the room, or an ``https://``
    URL checked for shape only. Nothing is fetched.
    """
    if kind not in _CLEAN_KINDS:
        return False
    if body.strip():
        return False
    if not refs:
        return False
    return all(_ref_ok(Path(room), ref) for ref in refs)


def _done_is_published(room: Path, strand: str, facts, refs) -> None:
    """A clean strand's ``done`` that names a project checkout says the work
    is on the source. A tainted strand cannot publish: its ``done`` is the
    handoff, and its opener publishes.
    """
    from .adapters import repos, seat_text
    from .home import home_of_room
    from .project import sender_threads
    from .publish import unpublished
    if room.name == "self":
        room = room.parent
    try:
        home = home_of_room(room)
    except ValueError:
        return
    thread = sender_threads(facts).get(strand)
    if thread is None:
        return
    declared = {name for name, _source in repos(seat_text(home, thread), home)}
    for name in sorted({Path(ref).parts[0] for ref in refs
                        if ref and not ref.startswith("https://") and Path(ref).parts}):
        if name not in declared:
            continue
        left = unpublished(facts, thread, name, room / name)
        if left:
            raise PortError(
                f"send: {name} has {left[1]} commit(s) on loom/{thread} that are not "
                f"published, so `done` would name work its reader cannot fetch. "
                f"Run `publish {name}` first, or send --kind failed if it cannot be pushed."
            )


def _ref_ok(room: Path, ref: str) -> bool:
    if not isinstance(ref, str) or not ref or any(ch in ref for ch in " \n\t"):
        return False
    if ref.startswith("https://"):
        host = ref[8:].split("/", 1)[0]
        return bool(host) and host not in {".", ".."} and ".." not in host
    if ref.startswith("/") or "\\" in ref or "://" in ref:
        return False
    parts = Path(ref).parts
    if not parts or any(part in {".", ".."} for part in parts):
        return False
    return any((root / ref).exists() for root in _ref_roots(room))


def _ref_roots(room: Path) -> list[Path]:
    roots = [room]
    if (room / "self").is_dir():
        roots.append(room / "self")
    if room.name == "self":
        roots.append(room.parent.parent / "self")
    if room.parent.name == "rooms":
        roots.append(room.parent.parent / "self")
    return roots


def _refuse_other_loom(home, thread: str) -> None:
    """A thread whose README names another loom in ``for:`` never runs here.

    Refusing here tells the writer now, instead of a notice after the router
    declines it (2026-10-16: two PR verdicts sent to ``thread:arseni``, whose
    ``for:`` held prose, printed ids and reached nobody).
    """
    from .config import load_config
    from .router import readme_for
    target = readme_for(home, thread)
    name = load_config(home.root).name
    if target and target != name:
        raise PortError(
            f"send: thread {thread} says `for: {target}`, and this loom is {name or '(unnamed)'}: "
            "a letter there is never run here. Words for a person go to the reply address "
            "on their letter; to run the thread here, empty its `for:`")


def _check_grant(home, to: str, sender: str, opening: str | None, note, reincarnate) -> None:
    """``--budget`` rides a letter to a thread: the one opening it, or a later letter from the opener.

    A later letter sets the thread's allocation again, lower or higher. The
    fold counts a grant only from the parent's strands as well; this is the
    refusal its writer reads now.
    """
    if is_channel(to) or note is not None or reincarnate is not None:
        raise PortError("send: --budget is for a letter to a thread, without --note")
    if opening is not None:
        return
    from .ledger import read_facts
    from .lifecycle import read_thread
    from .project import sender_threads
    from .spend import door
    thread = thread_of(to)
    opener = str(read_thread(home, thread).get("opened-by", ""))
    hears = door(home, opener) if opener.startswith("thread:") else None
    mine = sender_threads(read_facts(home)).get(sender)
    if not mine or mine != hears:
        raise PortError(
            f"send: --budget sets thread {thread}'s allocation, and only "
            f"{f'thread:{hears}' if hears else 'its opener (none)'} may: ask it by letter")


OPEN_NEEDS_WISH = ('send: opening a thread needs the wish behind it: '
                   '--wish <id> | --wish new:"<line>"')


_URL = r"(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>`]+"


_SELF_PATH = r"INDEX\.md|(?:threads|goals|topics|memory)/(?:[\w.-]+/)*[\w.-]*[\w-]/?"


# Match fences before code spans. A span containing only one self path is a mention.
_SELF_MENTIONS = re.compile(
    r"(?P<fence>^ {0,3}(?P<marker>`{3,}|~{3,})[^\n]*\n"
    r".*?(?:^ {0,3}(?P=marker)[`~]*[ \t]*(?=\n|$)|\Z))"
    rf"|(?<!`)(?P<path_ticks>`+)(?P<code_path>{_SELF_PATH})(?P=path_ticks)(?!`)"
    r"|(?<!`)(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`)"
    r"|\[[^\]\n]*\](?:\((?:[^()\n]|\([^()\n]*\))*\)|\[[^\]\n]*\])"
    r"|^ {0,3}\[[^\]\n]+\]:[^\n]*"
    rf"|{_URL}"
    rf"|(?<![\w/.:@~%-])(?P<path>{_SELF_PATH})(?![\w/-])",
    re.MULTILINE | re.DOTALL,
)
_PRIVATE_PATH = re.compile(r"(?<![\w/.:@~%-])people/(?:[\w.-]+/)*[\w.-]*[\w-]/?")


def forge_paths(home, body: str, *, markdown: bool) -> str:
    """Render channel letters using the canonical self's landed tree."""
    from urllib.parse import quote

    from .selfrepo import forge_threads, git, is_git

    mentions = [(m, m["path"] or m["code_path"]) for m in _SELF_MENTIONS.finditer(body)
                if m["path"] or m["code_path"]]
    private = dict.fromkeys(m[0].rstrip("/") for m in
                            _PRIVATE_PATH.finditer(re.sub(_URL, " ", body)))
    if not mentions and not private:
        return body
    repo = home.root / "self"
    if not is_git(repo):
        return body
    threads = forge_threads(repo) if mentions else None
    paths = dict.fromkeys(path.rstrip("/") for _, path in mentions) if threads else {}
    candidates = paths.keys() | private.keys()
    if not candidates:
        return body
    listing = git(repo, "--literal-pathspecs", "ls-tree", "-tz", "--full-tree",
                  "refs/heads/main", "--", *sorted(candidates), check=False)
    kinds = {}
    if listing.returncode == 0:
        for entry in listing.stdout.rstrip("\0").split("\0"):
            if entry:
                metadata, path = entry.split("\t", 1)
                kinds[path] = metadata.split()[1]
    for path in private:
        if path in kinds:
            raise PortError(f"send: {path} is private to the self")
    if not threads:
        return body
    urls = {}
    base = threads.removesuffix("/threads")
    for path in paths:
        kind = kinds.get(path)
        if kind not in {"blob", "tree"}:
            print(f"send: {path} is missing on self main", file=sys.stderr)
            continue
        browse = base.replace("/tree/main", "/blob/main") if kind == "blob" else base
        urls[path] = f"{browse}/{quote(path)}"
    for mention, label in reversed(mentions):
        url = urls.get(label.rstrip("/"))
        if url:
            link = f"[{label}]({url})" if markdown else url
            body = body[:mention.start()] + link + body[mention.end():]
    return body


def _latest_between(facts, sender: str, to: str) -> str | None:
    """The newest letter either way between ``sender``'s thread and ``to``: what a follow-up cites."""
    from .home import thread_of
    from .project import sender_threads
    if not to.startswith("thread:"):
        return None
    threads = sender_threads(facts)
    own, other = threads.get(sender), thread_of(to)
    latest = None
    for fact in facts:
        if fact.kind != "letter":
            continue
        source, dest = threads.get(str(fact.data.get("from") or "")), str(fact.data.get("to") or "")
        if (source == own and dest == to) or (source == other and own and dest == f"thread:{own}"):
            latest = str(fact.data.get("id") or fact.id)
    return latest


def _refuse_unopened(room: Path, re: str) -> None:
    """The first answer to a letter whose file this body never opened is refused, once.

    Letter 11349 was a photo of a notebook page; the body answered the caption.
    The refusal names the file; a second send goes as written."""
    from .attachment import unopened
    from .jack import _set_state, _state
    missed = unopened(room, re)
    said = set(_state(room).get("attachments_said") or ())
    if not missed or re in said:
        return
    _set_state(room, attachments_said=sorted(said | {re}))
    raise PortError(
        f"send: {re} carries a file this body never opened: " + ", ".join(missed)
        + ". It is part of the letter: open it, then send again (a second send goes as written).")


def _words_owed_at_thread(letter: Fact | None, own: str, writers: dict[str, str],
                          letters: dict[str, Fact]) -> str | None:
    """The thread address a letter's answer is owed at, or None when no thread is.

    The same walk ``owners.reply_address`` makes for the reply address shown on the letter's line:
    the sender strand's thread, then a notice's ``about``. A channel or ``-`` returns None."""
    seen = set()
    while letter is not None and letter.id not in seen:
        seen.add(letter.id)
        sender = writers.get(letter.by.removeprefix("strand:"))
        if sender and sender != own:
            return f"thread:{sender}"
        about = letter.data.get("about")
        letter = letters.get(about) if isinstance(about, str) else None
    return None


def _own_reply(room: Path, home, facts, re: str | None, to: str) -> str | None:
    """The person letter an unmarked send answers on that letter's own reply address, or None.

    Only behind the marks switch, and only with no mark given: a typed mark is judged as typed."""
    import os
    from .dispositions import is_person, letter_index
    from .mark import MARKS, SAY
    from .project import reply_channels
    if os.environ.get(MARKS) != "1" or os.environ.get(SAY, "").strip() or not re:
        return None
    re = _full_re(room, re)
    letter = (facts.named_letters if isinstance(facts, LedgerView) else letter_index(facts)).get(re)
    if letter is None or not is_person(letter) or reply_channels(facts, home).get(re) != to:
        return None
    return re


def _newest_router(facts) -> tuple[int, str] | None:
    """The newest router gen this ledger shows, and the install that holds it."""
    from .ledger import kind_facts
    newest = None
    for fact in kind_facts(facts, "router"):
        try:
            gen = int(fact.data["gen"])
        except (KeyError, TypeError, ValueError):
            continue
        if newest is None or gen > newest[0]:
            newest = (gen, str(fact.data.get("install") or ""))
    return newest


def _newest_router_gen(facts) -> int | None:
    """The newest router gen this ledger shows: what a channel letter is drafted under."""
    newest = _newest_router(facts)
    return newest[0] if newest else None


@retryable_opening
def write_send(room: Path, *, to: str, sender: str, body: str = "",
               re: str | None = None, note: str | None = None,
               clean: bool = False, kind: str | None = None,
               refs: tuple[str, ...] | list[str] = (),
               reincarnate: str | None = None, body_choice: str | None = None,
               spend: bool = False, on: str | None = None,
               at: str | None = None, repo_sources: tuple[str, ...] | list[str] = (),
               wish: str | tuple | list | None = None,
               budget: int | None = None, chatter: list[str] | None = None,
               echo: list[str] | None = None, reopen: bool = False,
               ask_for: str | None = None, choices: tuple[str, ...] | list[str] = (),
               attach: str | None = None,
               triage: tuple[str, str] | None = None, receipt: bool = False,
               may_deliver: bool = False, page: tuple[str, str] | None = None,
               without: str | None = None, not_answer: tuple[str, ...] | list[str] | None = None,
               notification: tuple[str, str] | None = None,
               delivery_receipt: str | None = None, ack: bool = False,
               _opening_pending: tuple[Path, str] | None = None) -> str:
    """Write one letter (or note) into port/out, with the wish stamps it carries.

    ``receipt`` is the loom's own letter for a verified delivery (verbs_wishes): its words are
    the loom's. When addressed to a person's chat, it passes the door with no mark.
    The fence still holds it. ``may_deliver`` grants a new thread that route for its
    opening wishes.

    ``attach`` is ``<sha256> <name>``: a file from the home's blob store that a
    channel which carries files sends beside the text (a ``host:`` delivery).

    ``wish`` items are a ``w-id`` or ``new:"line"``, or a dict with ``value``
    and the ``says``, ``refs`` and ``answered`` bound to it. ``chatter`` is
    the letters this send cites as no wish (``[]``: the ``--re`` letter). A
    reply to a person letter that has no disposition yet must carry one.
    ``echo`` gathers the graph this send wrote, one line per wish.
    A question in a letter to a channel files an ask under ``ask_for``
    (raises.py); a bare ``chatter`` there opts out. ``triage`` is the
    ``--re`` letter's other branches (dispositions.py): ``(branch, detail)``
    for a correction, a silent letter or a held one.
    """
    home = home_of_room(Path(room))
    queued, captured = False, None
    # Every rule that a flag answers is collected here and refused once, before anything is written.
    missing: list[tuple[str, str, str | None]] = []
    if re and re.startswith("draft:"):
        raise PortError("send: a draft accepts only a draft comment")
    if spend and body_choice is not None:
        raise PortError("send: --spend and --body are exclusive")
    if is_channel(to):
        from .loom import _fenced
        from .ledger import read_facts, shared_reader
        from .mark import door_refusal
        seen = shared_reader(home).now(home) if ack else read_facts(home)
        refusal = said = None
        answered = None if note is not None or reincarnate is not None or receipt else _own_reply(
            Path(room), home, seen, re, to)
        if answered:
            # No mark typed, and none to judge: the letter answered is the letter cited (qfbik). The
            # door still asks the one rule, so a held letter or one not the owner's grants nothing.
            from .grants import final
            from .mark import FINAL_EXAMPLE, _fix
            if final(Path(room), f"reply on {answered}", answered)[0]:
                said = f"final · reply on {answered} · {answered}"
            else:
                refusal = _fix(f"refused at the door: no mark, and {answered} is no unheld letter of the "
                               "owner's to stand for one", "prefix the command with a mark", FINAL_EXAMPLE)
        elif note is None and reincarnate is None and not receipt:
            refusal = door_refusal(room)
        if refusal:
            missing.append((refusal, 'BRNRD_SAY="final · <what> · <letter it serves>" before the command', None))
        from .loom import _handed_away
        from .project import fold
        from .router import pinned_to
        state = fold(seen)
        lease = next((f for f in reversed(state.accepted) if f.kind == "lease"
                      and f.data.get("strand") == sender), None)
        pinned_writer = bool(lease and lease.data.get("pin") == home.install_id()
                             and lease.data.get("install") == home.install_id()
                             and state.holder.get(lease.data["thread"]) == (sender, lease.data["gen"])
                             and pinned_to(seen, lease.data["thread"], home) == home.install_id())
        if _handed_away(home, seen) and not pinned_writer:
            raise PortError(
                "send: this machine handed the inbox lease to another; a letter to a person "
                "would go out from here. Send to a thread or land with send-self."
            )
        # A lapse is not a refusal: the words are kept in port/out (the reaper
        # leaves a room whose outbox is not empty) under the router gen seen
        # now. The loom sends them once this install holds every gen since
        # (Router._held_since); another install's gen in between holds them
        # for review as stale-speech, never re-stamped. Only this install's
        # own lapse queues: once another install's gen is the newest here, a
        # gen stamped now would be the new holder's, and it would send at once.
        queued = _fenced(home, seen) and not pinned_writer
        newest = _newest_router(seen)
        captured = newest[0] if newest else None
        if queued and (newest is None or newest[1] != home.install_id()):
            held = f"router gen {newest[0]} is {newest[1] or 'unknown'}'s" if newest else "no router gen is known"
            raise PortError(
                f"send: this machine does not hold the inbox lease ({held}); a letter to a person "
                "would go out from here. Send to a thread or land with send-self."
            )
    opening = None
    if at is not None:
        from .timers import stored_when
        if is_channel(to) or note is not None or reincarnate is not None:
            raise PortError("send: --at is only for a thread letter, without --note or --reopen")
        at = stored_when(at)
    if note is not None and not re:
        raise PortError("send: --note requires --re")
    if note is not None and body:
        raise PortError("send: --note is the whole no-answer; drop the body")
    opening_only = ("send: --body is only for opening a new thread; "
                    "--spend is only for opening a new thread; "
                    "--repo is only for opening a new thread")
    if is_channel(to):
        if body_choice is not None or repo_sources or spend:
            raise PortError(opening_only)
        try:
            carrier, chat = channel_parts(to, home)
        except ValueError as exc:
            from .ledger import read_facts
            from .project import sender_threads
            from .loom import notice
            facts = read_facts(home)
            notice(home, facts, 'speech-refused', f'{sender}:{to}', str(exc),
                   'choose an enabled channel and write a fresh letter',
                   thread=sender_threads(facts).get(sender))
            raise PortError(str(exc)) from exc
        if note is None and reincarnate is None and not clean and not body.strip() and not attach:
            # brnrd#2774: a $(cat …) that failed sent a blank message to a person. A --clean
            # letter's words are its schema (kind and refs), and a file is a message of its own.
            raise PortError(f"send: the body is empty; nothing goes to {to}. A body read from "
                            "a file or a command is checked to be there in the same call")
        from .connector import instances
        kind_of_carrier = instances(home).get(carrier)
        platform = (chat or "").partition(":")[0]
        markdown = kind_of_carrier == "web" or (
            kind_of_carrier == "relay" and platform in {"loom", "github"}
        )
        body = forge_paths(home, body, markdown=markdown)
    else:
        thread = thread_of(to)
        if home.routable(thread):
            if body_choice is not None or repo_sources or spend:
                raise PortError(opening_only)
        else:
            if note is not None or reincarnate is not None:
                raise PortError(f"send: no thread {thread} on main")
            opening = thread
    target_install = None
    if on is not None:
        if opening is None:
            raise PortError("send: --on is only for opening a new thread")
        from .presence import resolve
        from .router import gate_for
        from .config import load_config
        from .ledger import read_facts
        gate = gate_for(home, load_config(home.root))
        if gate:
            from .gitlease import Unreachable
            try:
                gate.poll()
            except Unreachable as exc:
                raise PortError(f"send: cannot resolve a computer while the lease remote is unreachable: {exc}") from exc
        target_install = resolve(on, read_facts(home), gate, home.install_id())
    if may_deliver and opening is None:
        raise PortError("send: --may-deliver is only for opening a new thread")
    if opening is not None:
        from .library import entries
        known = [entry for entry in entries(home)[0] if entry.source]
        if not repo_sources and len(known) > 1:
            shown = "\n".join(f"  {entry.name}; for: {entry.purpose}" for entry in known)
            raise PortError("send: a new thread must choose --repo; library holds:\n" + shown
                            + "\nUse --repo <name>, or --repo none for self-only work such as research.")
        if "none" in repo_sources and len(repo_sources) != 1:
            raise PortError("send: --repo none must stand alone")
    # Resolve before any stamp. A refusal writes no letter and opens no thread.
    if opening is not None and spend:
        from .adapters import spend_choice
        try:
            chosen = spend_choice(home)
        except ValueError as exc:
            raise PortError(str(exc)) from exc
        if chosen:
            body_choice = chosen
    if note is None and reincarnate is None and not is_channel(to):
        _refuse_other_loom(home, thread_of(to))
    if note is None and reincarnate is None and at is None and not is_channel(to):
        from .ledger import read_facts
        from .project import sender_threads
        if sender_threads(read_facts(home)).get(sender) == thread_of(to):
            raise PortError(
                f"send: {to} is your own thread, and a thread does not write to itself without --at. "
                "Answer to the reply address on the letter's line; where that is `-`, "
                "settle the letter with --re <id> --note \"<what you did>\"")
    if budget is not None:
        _check_grant(home, to, sender, opening, note, reincarnate)
    if re:
        re = _full_re(Path(room), re)
        if note is None and reincarnate is None:
            _refuse_unopened(Path(room), re)
    if note is not None and body:
        raise PortError("send: --note is the whole no-answer; drop the body")
    # A picture or a page a person is sent: a round of a wish (self threads/made-screen, step 3).
    pictured = is_channel(to) and note is None and reincarnate is None and bool(attach or page)
    asked = [wish] if isinstance(wish, (str, dict)) else list(wish or ())
    asked = [item if isinstance(item, dict) else {"value": item} for item in asked]
    first: dict = {}
    for item in asked:
        first.setdefault(item["value"], item)
    asked = list(first.values())
    if ack:
        if (not is_channel(to) or not re or not body.strip() or not asked
                or any(item.get("answered") or item.get("refs") for item in asked)
                or any((note, clean, triage, ask_for, choices, attach, page, reincarnate, budget))
                or chatter is not None):
            raise PortError("send --ack: use a person reply with text and wish stamps, without delivery or ask flags")
        from .acknowledgments import resume
        from .dispositions import is_person
        from .project import sender_threads
        if re not in seen.named_letters:
            re = _letter_re(seen.named_letters, re)
        incoming = seen.named_letters.get(re)
        if incoming is None or not is_person(incoming):
            raise PortError("send --ack: --re must name a person letter")
        if missing:
            raise Missing(missing, re)
        thread = sender_threads(seen).get(sender)
        if thread is None:
            raise PortError("send --ack: room has no thread")
        request = [thread, to, re, body, asked, list(not_answer or ())]
        previous = resume(Path(room), home, request, captured)
        if previous is not None:
            return previous
    if opening is not None and not asked:
        raise PortError(OPEN_NEEDS_WISH)
    stem = mint(5)
    letter_id = f"{sender}/{stem}"
    wish_stamps, results, cited, need_rows = [], [], set(), []
    letters: dict = {}
    if triage is not None:
        from .dispositions import triage as triage_field
        branch, detail = triage
        try:
            triage = triage_field(branch, detail)
        except ValueError as exc:
            raise PortError(f"send: {exc}") from exc
        if not re:
            raise PortError(f"send --{_TRIAGE_FLAG[branch]} disposes the --re letter: name it")
        if asked or chatter is not None:
            raise PortError(f"send --{_TRIAGE_FLAG[branch]} is a branch of its own: drop --wish and --chatter")
        if branch == "silent" and note is None and len(body.split()) > 1:
            raise PortError("send --silent says one word or nothing: --note \"<what it was>\" or a single word")
        if branch == "held" and (note is not None or not body.strip()):
            raise PortError("send --hold is the check through a second path: a letter with words, never a --note")
    if asked or chatter is not None or re:
        from .dispositions import is_person, letter_index, result_of, say_of
        from .ledger import read_facts, read_kinds
        narrow = note is not None and not asked and chatter is None and not refs_mod.tokens(note)
        if ack:
            facts, letters = seen, seen.named_letters
        else:
            facts = read_kinds(home, ("letter",)) if narrow else read_facts(home)
            letters = letter_index(facts)
        if re and re not in letters:
            re = _letter_re(letters, re)
        if narrow and re in letters and is_person(letters[re]):
            # A person's letter also settles through notes, replies and wishes.
            facts = read_facts(home)
            letters = letter_index(facts)
            if re and re not in letters:
                re = _letter_re(letters, re)
    if note is not None and re and not is_channel(to):
        from .ledger import read_kinds
        from .project import sender_threads
        writers = sender_threads(read_kinds(home, ("router", "lease")))
        own = writers.get(sender)
        if own is not None and own != thread_of(to):
            reply = _words_owed_at_thread(letters.get(re), own, writers, letters)
            if reply == to:
                raise PortError(
                    f"send: a note is read by nobody; {to} is waiting for words; "
                    "send the same call without --note, the words as the body")
            if reply is not None:
                raise PortError(
                    f"send: a note is read by nobody; {reply} is waiting for words; "
                    f"send the letter to {reply} without --note, the words as the body")
    if chatter is not None:
        from .dispositions import resolve_or_refuse
        named = []
        for raw in chatter:
            try:
                named.append(resolve_or_refuse(letters, raw))
            except ValueError as exc:
                raise PortError(f"send --chatter: {exc}") from exc
        if not chatter and not re and not is_channel(to):
            raise PortError("send --chatter names the letters it cites, or needs --re")
        # A bare --chatter cites the --re letter; a notice it answers is no letter and cites nothing.
        chatter = list(dict.fromkeys(named or ([re] if re in letters else [])))
        cited.update(chatter)
    if triage is not None:
        cited.add(re)
    if asked:
        from .lifecycle import own_thread
        from .registry import admit
        from .verbs_wishes import say_span, wish_fact
        from .wishes import Say
        if not re and opening is None:
            missing.append(("--wish stamps the letter it answers, unless the letter opens a thread; "
                            "to name a wish in a follow-up without stamping one, write &<w-id> in the body",
                            "--re <id>", None))
            asked = []
        line = next((l.strip() for l in (note or body).splitlines() if l.strip()), letter_id)[:160]
        for item in asked:
            value = item["value"]
            ident, wished = ("new", value[4:]) if value.startswith("new:") else (value, None)
            try:
                if item.get("says"):
                    says = [say_of(letters, raw, re if re in letters else None) for raw in item["says"]]
                elif re:
                    says = [say_span(re, facts)]
                else:
                    # Nothing to cite but the opening letter itself: a
                    # resident's say, so the fold reports the wish as derived.
                    says = [Say(letter_id)] if ident == "new" else []
                stamp = wish_fact(facts, by="strand:" + sender, ident=ident, says=says, line=wished,
                                  thread=opening or (own_thread(Path(room)) if ident == "new" else None))
                admit(stamp)
                try:
                    rows = _need_facts(facts, stamp, item, re, letters, says, sender)
                except NeedMissing as exc:
                    missing.append((str(exc), '--need "<words>" (or --no-need)', value))
                    rows = []
                for row in rows:
                    admit(row)
                need_rows += rows
                refs_of = [result_of(raw) for raw in item.get("refs") or ()]
            except ValueError as exc:
                raise PortError(f"send: {exc}") from exc
            if item.get("answered"):
                if note is not None:
                    raise PortError("send --answered: a note has no words to be the receipt")
                answer = {"kind": "letter", "ref": letter_id, "delivered": True}
                if is_channel(to):
                    answer["ios_alert"] = True
                from .needs import refuse_held
                from .wishes import wishes as fold
                held_wish = fold([*facts, stamp, *need_rows]).get(stamp.data["wish"])
                try:
                    named = refuse_held(held_wish, item.get("not_yet")) if held_wish is not None else []
                except ValueError as exc:
                    raise PortError(f"send --answered: {exc}") from exc
                if named:
                    answer["not_yet"] = [r["n"] for r in named]
                refs_of.append(answer)
            elif item.get("not_yet"):
                raise PortError("send: --not-yet names what a delivery leaves; it goes with --answered")
            if pictured:
                # A picture or page sent to a person is a round of the wish it names.
                refs_of.append({"kind": "round", "ref": letter_id})
            for result in refs_of:
                fact = Fact(kind="wish.result", by="strand:" + sender, id="wish.result:" + mint(12),
                            data={"wish": stamp.data["wish"], "line": line, "delivered": False, **result})
                admit(fact)
                results.append(fact)
            cited.update(say.letter for say in says)
            wish_stamps.append(stamp)
            from .wishes import _person as said_by_person
            placed = [say.letter for say in says if say.letter in letters and said_by_person(letters[say.letter])]
            if placed:
                # Placing a person's letter (linking design, rule 1): strong signals warn, words only offer.
                from .placing import disagree, offer_line, same_as, signals
                from .wishes import wishes as fold_wishes
                found = fold_wishes(facts)
                sigs = signals(facts, placed[0], found=found, letters=letters)
                warning = disagree(sigs, stamp.data["wish"], placed[0])
                if warning and echo is not None:
                    echo.append(warning)
                if ident == "new":
                    candidates = same_as(found, stamp.data["wish"], wished or "")
                    if candidates:
                        offer = Fact(kind="wish.same", by="strand:" + sender, id="wish.same:" + mint(12),
                                     data={"wish": stamp.data["wish"], "candidates": candidates,
                                           "letter": placed[0]})
                        admit(offer)
                        need_rows.append(offer)
                        if echo is not None:
                            echo.append(offer_line(found, stamp.data["wish"], candidates))
            if echo is not None:
                from .dispositions import echo as echo_line
                echo.append(echo_line(stamp.data["wish"], says, [
                    "answered" if r["kind"] == "letter" and r["ref"] == letter_id else f"{r['kind']}:{r['ref']}"
                    for r in refs_of], letters))
    if pictured and not asked and chatter is None and triage is None and re in letters:
        results += _inferred_round(facts, re, letter_id, sender, body, attach, page)
    fresh = [str(s.data.get("line", "")) for s in wish_stamps if not s.id.startswith("wish:")]
    if echo is not None and (fresh or opening is not None):
        # Recall at the act: the closest threads, settled ones included.
        from .recall import related_line
        query = " ".join(fresh + ([opening.replace("-", " "), body[:600]] if opening else []))
        line = related_line(home, query, facts=facts, exclude={s.data["thread"] for s in wish_stamps})
        if line:
            echo.append(line)
    if (re in letters and note is None and reincarnate is None and not is_channel(to)
            and thread_of(to) != home.main_thread()):
        from .dispositions import is_person
        from .project import sender_threads
        if is_person(letters[re]) and sender_threads(facts).get(sender) == home.main_thread():
            try:
                carried, rows = _carried(home, facts, wish_stamps, re, thread_of(to), sender, without=without)
            except ValueError as exc:
                raise PortError(f"send: {exc}") from exc
            need_rows += rows
            wish_stamps += carried
            if echo is not None:
                echo += [f"{s.data['wish']} → thread:{s.data['thread']}" if s.id.startswith("wish:")
                         else f"{s.data['wish']} on thread:{s.data['thread']}, child of {s.data['parent']}"
                         for s in carried]
    if re and re in letters and re not in cited:
        from .dispositions import disposed, is_person
        if is_person(letters[re]) and re not in disposed(facts, Path(room)):
            from .project import sender_threads
            from .wishes import steers_refusal, wishes
            steer = steers_refusal(wishes(facts), sender_threads(facts).get(sender))
            missing.append((
                f"{re} is a person letter with no disposition yet; "
                + (steer + '--wish new:"<line>"' if steer else 'carry one: --wish <w-id>|new:"<line>"')
                + ' [--says "quote"] [--ref kind:ref] [--answered [--not-yet N,N]];'
                + ' a later letter onto a wish adds --need "<words>" or --no-need; --chatter if it wants nothing;'
                ' --correction <path> if it changes a page, scar or README;'
                ' --silent joke|test|mistake with one word or a --note;'
                ' --hold out-of-pattern|sender-mismatch with the check, when it is irreversible and unlike them'
                ' or not them (out of pattern but reversible: --wish, and say it loudly)',
                '--wish <w-id> --need "<words>" (an existing wish; --no-need if it asks nothing new)'
                ' | --wish new:"<line>" | --chatter', None))
    if echo is not None and re in letters and not asked and reincarnate is None:
        from .dispositions import is_person
        from .wishes import untouched_line, wishes
        found = wishes(facts)
        if is_person(letters[re]) and not any(re in {say.letter for say in w.says} for w in found.values()):
            from .project import sender_threads
            echo.append(untouched_line(found, sender_threads(facts).get(sender), re,
                                       str(letters[re].data.get("body") or "")))
    links, misses, concerns = [], [], []
    review_asks = False
    if refs_mod.tokens(note or body):
        from .ledger import read_facts
        from .lifecycle import main_snapshot
        facts = facts if letters else read_facts(home)
        links, misses = refs_mod.link(facts, main_snapshot(home), note or body)
    # A thread letter answers something: a letter, a wish, or an item it names.
    # A reopen's parent is the thread it reopens, as a reincarnation's is; a budget
    # raise's is the thread it funds; a --clean handoff's is the strand whose
    # work it publishes.
    if (not is_channel(to) and opening is None and note is None and reincarnate is None and at is None
            and not reopen and budget is None and not clean
            and not re and not asked and not chatter and not links):
        from .ledger import read_facts
        latest = _latest_between(read_facts(home), sender, to)
        missing.append((f"a letter to {to} cites nothing. A follow-up answers the letter it follows: "
                        + (f"--re {latest} (the latest between you)" if latest else "--re <id>")
                        + ", or names what it is about with an &ref in the body (&<w-id>, &<letter>)",
                        f"--re {latest}" if latest else "--re <id>", None))
    if is_channel(to) and note is None and reincarnate is None:
        from .ledger import read_facts
        from .project import sender_threads
        from .raises import RaiseError, about as ask_about, capture, linked_asks, refuse
        from .registry import admit
        from .wishes import wishes as all_wishes
        facts = seen if ack else read_facts(home)
        found = all_wishes(facts)
        links.extend(a.id for a in linked_asks(found, refs_mod.bare_asks(body)) if a.id not in links)
        named_asks = linked_asks(found, links)
        # Only the send verb asks the resident to review a reply. The ask
        # verb's own card still treats a native reply as its answer.
        review_asks = not_answer is not None and bool(named_asks)
        if echo is not None:
            echo.extend(f'linked {a.id}: "{a.line}"' for a in named_asks)
        try:
            refuse(facts, Path(room), links)
            ask = None if ack or chatter is not None else capture(
                facts, by="strand:" + sender, thread=sender_threads(facts).get(sender),
                main=home.main_thread(), body=body, links=links, ask_for=ask_for,
                choices=choices)
        except RaiseError as exc:
            from .dispositions import disposed, is_person
            from .welcome import onboarding_tree
            if (not asked and ask_for is None and not choices and triage is None
                    and found.keys() <= onboarding_tree(found)
                    and re in letters and [ident for ident, letter in letters.items() if is_person(letter)] == [re]
                    and re not in disposed(facts, Path(room))):
                from shlex import join
                retry = join(["brnrd", "runtime", "send", "--room", str(room), "--re", re,
                              "--to", to, "--chatter", "--", body])
                raise PortError(
                    "send: if the first letter requests no work, mark it as chatter to send this reply:\n"
                    + retry) from exc
            raise PortError(str(exc)) from exc
        except ValueError as exc:
            raise PortError(f"send: {exc}") from exc
        if ask is None and choices:
            raise PortError("send: --choice names the replies of the ask this letter files, and it files none "
                            "(it raises an ask already open, or asks nothing): restate that ask's choices with "
                            "`ask \"<its line>\" --for <wish> --choice …`")
        if ask is not None:
            admit(ask)
            wish_stamps.append(ask)
            links.append(ask.data["wish"])
            if echo is not None:
                echo.append(f"ask {ask.data['wish']} under {ask.data['parent']}: {ask.data['line']}")
        concerns = ask_about(found, sender_threads(facts).get(sender), links)
    # Only the send verb passes not_answer: the loom's own letters (receipts, relays) are never asked.
    if re in letters and not_answer is not None:
        from .raises import ask_lines, plausible_answers, unsettled
        from .wishes import wishes as all_wishes
        open_asks = unsettled(all_wishes(facts), letters, re,
                              {*not_answer, *(item["value"] for item in asked)} - {"all"})
        if "all" in not_answer:
            plausible = plausible_answers(open_asks, letters[re], letters)
            if plausible:
                lines = [f'  {a.id} · "{a.line}" · {why}\n'
                         f'    --answer {a.id} or --not-answer {a.id} "<why>"'
                         for a, why in plausible]
                missing.append(("send: --not-answer all cannot dismiss a plausible answer; "
                                "give each ask its own verdict:\n" + "\n".join(lines),
                                " ".join(f"--not-answer {ask.id}" for ask, _ in plausible), None))
            # The judgement stays, the typing goes: 'all' settles every ask listed, and prints them as it passes.
            not_answer = [a for a in not_answer if a != "all"] + [a.id for a in open_asks]
            if open_asks and echo is not None:
                echo += [f"not answering {len(open_asks)} ask(s), each stays open:", *ask_lines(open_asks)]
            open_asks = []
        if ack and open_asks:
            if echo is not None:
                echo += ["Pending review on " + re + ":", *ask_lines(open_asks)]
            open_asks = []
        if open_asks:
            # No verdict given: only a plausible answer is asked for (a direct raise, or a recent ask
            # sharing its words). The rest stay open, recorded and printed as 'all' would.
            plausible = [a for a, _ in plausible_answers(open_asks, letters[re], letters)]
            rest = [a for a in open_asks if a not in plausible]
            not_answer = [*not_answer, *(a.id for a in rest)]
            if rest and echo is not None:
                echo += [f"not answering {len(rest)} ask(s), each stays open:", *ask_lines(rest)]
            open_asks = plausible
        if open_asks:
            missing.append((
                f"{re} replies to a letter that carried {len(open_asks)} open ask(s); say for each whether it answers"
                " (newest first, oldest last):\n" + "\n".join(ask_lines(open_asks))
                + "\n--wish <ask> stamps the letter on it as the answer; --not-answer <ask> if it does not;"
                " --not-answer all for every one listed that it does not answer",
                " ".join(f"--not-answer {a.id}" for a in open_asks)
                + " (or --wish <ask> for one it answers)", None))
    if missing:
        raise Missing(missing, re)
    if misses:
        if echo is not None:
            echo.append(refs_mod.miss_words(misses))
        if not is_channel(to):
            from .ledger import read_facts
            from .loom import notice
            notice(home, read_facts(home), "ref-unknown", letter_id,
                   f"{letter_id} from {sender}: {refs_mod.miss_words(misses)}",
                   "nothing to look for: those ids do not exist", thread=thread_of(to), passive=True)
    if echo is not None and chatter:
        from .dispositions import short
        echo.append("chatter ← " + ", ".join(f"({short(ident)})" for ident in chatter))
    fields = {
        "kind": "note" if note is not None else "letter",
        "id": letter_id, "to": to, "from": sender,
    }
    if delivery_receipt:
        fields["delivery_receipt"] = delivery_receipt
    if notification is not None:
        fields["notification_kind"], fields["notification_ref"] = notification
    if is_channel(to) and note is None:
        fields["queued_at"] = str(time.time())
        if captured is not None:
            fields["router_gen"] = str(captured)
    if re and note is None and body.strip() and re in letters:
        from .dispositions import is_person
        if is_person(letters[re]):
            fields["sent_at"] = str(time.time())
    if at is not None:
        fields["at"] = at
    if budget is not None:
        fields["budget"] = str(budget)
        if opening is None:
            # A later letter sets the thread's allocation; unmarked letters
            # from before this mark was written were raises and still add.
            fields["budget_sets"] = "yes"
    if re:
        fields["re"] = re
    if chatter:
        fields["chatter"] = " ".join(chatter)
    if triage is not None:
        fields["triage"] = triage
    if links:
        fields["links"] = " ".join(links)
    if review_asks:
        fields["review_asks"] = "yes"
    if concerns:
        fields["about"] = " ".join(concerns)
    if not_answer:
        fields["not_answer"] = " ".join(not_answer)
    if reincarnate:
        fields["reincarnate"] = reincarnate
    if attach:
        if not is_channel(to) or note is not None:
            raise PortError("send: a file goes only on a letter to a channel")
        _blob_of(home.root, attach)
        fields["attach"] = attach
    if page is not None:
        fields["page_url"], fields["page_name"] = page
    if note is not None:
        fields["note"] = note
    elif clean:
        # Schema decides. A passing letter is taint 0. Anything else keeps
        # the sender's label, including a jack log that tainted them.
        from .labels import label_inputs, strand_label
        _strand, facts, self_root, log = label_inputs(Path(room))
        sender_label = strand_label(facts, sender, self_root=self_root, jack_log=log)
        fields["clean"] = kind or ""
        if refs:
            fields["refs"] = " ".join(refs)
        if kind == "done" and not sender_label.taint:
            _done_is_published(Path(room), sender, facts, refs)
        if clean_accepts(Path(room), kind, list(refs), body):
            fields["label"] = f"taint=0; audience={','.join(sorted(sender_label.audience))}"
            body = ""
        else:
            fields["label"] = sender_label.trailer()
    text = _front(fields, "" if note is not None else body)
    if wish_stamps or need_rows or results or opening is not None:
        # All of these facts use the non-sense ledger route. Check before
        # reopening a thread or letting the router see an outbox file.
        from .ledger_spool import preflight
        preflight(home, "send", "wish")
    reopened = []
    if wish_stamps:
        from .dispositions import is_person
        from .lifecycle import effects, read_thread, reopen_for
        work = wish_stamps
        if is_channel(to) and re in letters and is_person(letters[re]):
            # A reply can cite a settled thread's work without addressing the thread.
            work = [stamp for stamp in wish_stamps
                    if not stamp.data.get("thread")
                    or read_thread(home, stamp.data["thread"]).get("status") != "settled"]
        reopened = reopen_for(Path(room), work)
        if echo is not None:
            echo.extend(effects(home, work, reopened))
    if opening is not None:
        from .lifecycle import open_thread
        pending, fingerprint = _opening_pending
        opened_for = [stamp.data["wish"] for stamp in wish_stamps]
        facts = [*reopened, *wish_stamps, *need_rows, *results]
        if may_deliver:
            facts.append(Fact(kind="wish.delivery.grant", by=f"strand:{sender}",
                              data={"thread": opening, "wishes": opened_for}))
        state = {"request": fingerprint, "thread": opening, "letter": letter_id,
                 "text": text, "facts": [fact.row() for fact in facts],
                 "repos": list(repo_sources), "wishes": opened_for}

        def prepare(message, files):
            state.update(message=message, files=files)
            atomic_write(pending, json.dumps(state), sync_directory=True)

        open_thread(Path(room), opening, sender, body, body_choice, repo_sources,
                    opened_for=opened_for,
                    wish_lines={stamp.data["wish"]: stamp.data.get("line", "") for stamp in wish_stamps},
                    letter=letter_id, opening_install=target_install, prepare=prepare)
        return finish_opening(Path(room), pending, state)
    if ack:
        from .acknowledgments import resume
        letter_id = resume(Path(room), home, request, captured, {
            "id": letter_id, "text": text,
            "facts": [f.row() for f in (*reopened, *wish_stamps, *need_rows)],
        })
    else:
        write_port(room, stem, text)
    if wish_stamps and not ack:
        from .ledger import append
        for fact in reopened:
            append(home, fact)
        for stamp in wish_stamps:
            append(home, stamp)
        for row in need_rows:
            append(home, row)
    if results:
        from .ledger import append
        for result in results:
            append(home, result)
    if is_channel(to) and note is None:
        # The send door: a letter to a person's channel, recorded with its mark (refused above without one).
        from .audit import passage
        passage(Path(room), "send", "letter", to, inferred=said)
        if queued:
            print(f"Queued for delivery: this install's inbox lease (router gen {captured}) has lapsed. "
                  "The letter goes out when this install holds the lease again; if another machine "
                  "takes over first, it is held for review and sent by no one.", file=sys.stderr)
    return letter_id


def _round_wishes(facts, answers: str) -> list[str]:
    """The open wishes whose says cite the letter a picture answers: the candidates for its round.

    A shut wish (accepted, dropped, expired, answered) takes no new round.
    """
    from .wishes import SHUT, wishes
    return sorted(w.id for w in wishes(facts).values()
                  if w.state not in SHUT and answers in {say.letter for say in w.says})


def _ambiguous(answers: str, found: list[str]) -> str:
    return (f"send: this picture answers {answers}, which open wishes {', '.join(found)} cite; "
            f"name its round's wish: --wish <w-id>")


def round_refusal(room: Path, *, to: str, re: str | None, named: bool, chatter: bool, triage: bool) -> None:
    """Refuse an ambiguous round before anything is published (send --page publishes before write_send).

    Called by the send verb with what the send names; write_send makes the same check again.
    """
    if not is_channel(to) or not re or named or chatter or triage:
        return
    from .dispositions import letter_index
    from .ledger import read_facts
    facts = read_facts(home_of_room(Path(room)))
    answers = _full_re(Path(room), re)
    if answers not in letter_index(facts):
        return
    found = _round_wishes(facts, answers)
    if len(found) > 1:
        raise PortError(_ambiguous(answers, found))


def _inferred_round(facts, answers: str, letter_id: str, sender: str, body: str,
                    attach: str | None, page) -> list:
    """The round a picture or page makes when the send names no wish.

    Its wish is the one whose says cite the letter it answers. None: nothing is
    written, since a picture can be chatter. Two or more: refused, naming them.
    """
    from .registry import admit
    found = _round_wishes(facts, answers)
    if not found:
        return []
    if len(found) > 1:
        raise PortError(_ambiguous(answers, found))
    shown = page[1] if page else (attach or "").partition(" ")[2]
    line = next((l.strip() for l in body.splitlines() if l.strip() and not l.startswith("http")), shown)[:160]
    fact = Fact(kind="wish.result", by="strand:" + sender, id="wish.result:" + mint(12),
                data={"wish": found[0], "line": line, "delivered": False, "kind": "round", "ref": letter_id})
    admit(fact)
    return [fact]


def _need_facts(facts, stamp, item, re, letters, says, sender) -> list:
    """``--need`` rows for one ``--wish`` group, or the refusal of a first stamp that says none.

    The first stamp of a person's letter onto an existing wish must add a row, change
    one (``7:"<words>"``) or say the letter asks nothing new of it (``--no-need``)."""
    from .dispositions import is_person
    from .needs import birth_facts
    from .wishes import Wish, wishes
    needs, no_need = list(item.get("needs") or ()), bool(item.get("no_need"))
    ident = stamp.data["wish"]
    if needs and no_need:
        raise ValueError(f"--wish {ident}: --need or --no-need, not both")
    if no_need:
        from .needs import remind_no_need
        remind_no_need(wishes(facts).get(ident))
    if not needs:
        # A birth is exempt: its line is what the letter asks, and the loom drafts no row from it.
        if not no_need and stamp.id != ident and re in letters and is_person(letters[re]):
            known = wishes(facts).get(ident)
            if (known is not None and known.sender != "resident"
                    and not any(say.letter == re for say in known.says)):
                raise NeedMissing(
                    f"--wish {ident}: the first stamp of {re} onto it says what it asks of the wish: "
                    '--need "<words>" (a new row), --need <n>:"<words>" (row n changed), '
                    "or --no-need (it asks nothing new)", ident)
        return []
    wish = wishes(facts).get(ident) or Wish(ident)
    source = says[0].row() if says else {"proposal": True}
    return birth_facts(wish, needs, by="strand:" + sender, source=source)


def _carried(home, facts, stamped, re, target, sender, without=None) -> tuple[list, list]:
    """The home thread forwarding a person letter carries the wish it says.

    The first forward moves the wish to the target thread, rows and all; a later
    forward of the same letter, once the wish has left home, makes a child wish
    there, which takes the parent's waiting rows (``--without`` leaves some out).
    """
    from .needs import carried_facts, numbers
    from .registry import admit
    from .verbs_wishes import say_span, wish_fact
    from .wishes import wishes
    seen = [*facts, *stamped]
    known = wishes(seen)
    says_re = {w.id for w in known.values() if any(say.letter == re for say in w.says)}
    out, rows = [], []
    for ident in sorted(says_re):
        wish = known[ident]
        if wish.parent in says_re or wish.thread == target or any(
                w.parent == ident and w.thread == target for w in known.values()):
            continue
        if wish.thread == home.main_thread():
            stamp = wish_fact(seen, by="strand:" + sender, ident=ident, thread=target)
        else:
            stamp = wish_fact(seen, by="strand:" + sender, ident="new", line=wish.line,
                              thread=target, parent=ident, says=[say_span(re, facts)])
            for row in carried_facts(wish, stamp.data["wish"], by="strand:" + sender,
                                     without=numbers(without) if without else ()):
                admit(row)
                rows.append(row)
        admit(stamp)
        out.append(stamp)
    return out, rows


def write_reincarnate(room: Path, why: str, *, fresh: bool = False,
                      cites: str | None = None, carry: str | None = None,
                      friction: dict | None = None, body: str | None = None,
                      reason: str | None = None, stay: bool = False) -> str:
    """Record a molt using the existing reincarnate wire and ledger kind.

    ``body`` names the successor's ``shell/core`` and ``reason`` says why: the
    next lease on this thread runs it, and the board says "chosen by brnrd".
    """
    if not why:
        raise PortError("molt: --why is empty")
    if stay and body is None:
        raise PortError("molt: --stay requires --body")
    if body is not None:
        from .adapters import body_label, core_refusal, menu_line, parse_choice, tank_refusal
        try:
            shell, core, tank = parse_choice(body)
        except ValueError as exc:
            try:
                hint = menu_line(home_of_room(Path(room)))
            except Exception:
                hint = ""
            raise PortError(f"molt: {exc}" + (f"; {hint}" if hint else "")) from exc
        try:
            refusal = core_refusal(shell, core) or tank_refusal(home_of_room(Path(room)), shell, tank)
        except Exception:
            refusal = ""
        if refusal:
            raise PortError(f"molt: --body {body!r}: {refusal}")
        body = body_label(shell, core, tank)
        reason = " ".join(str(reason or "").split())
        if not reason:
            try:
                from .adapters import menu_line
                hint = menu_line(home_of_room(Path(room)))
            except Exception:
                hint = ""
            raise PortError('molt: --body needs --reason "<why this body>"' + (f"; {hint}" if hint else ""))
    elif reason:
        raise PortError("molt: --reason explains a --body")
    from .ledger import read_facts
    from .project import sender_threads
    from .merge import send_to_self
    from .selfrepo import git, resolve_clone

    room = Path(room)
    strand = strand_of_room(room)
    home = home_of_room(room)
    facts = read_facts(home)
    thread = sender_threads(facts).get(strand)
    if thread is None:
        raise PortError("molt: room has no thread")
    if cites:
        from .cites import check_cite
        check_cite(facts, cites, thread)
    if friction is not None:
        # Refused before anything lands: a molt with a friction that cannot be recorded does not go.
        from .friction import check as check_friction
        friction = dict(friction, **dict(zip(("line", "at"), check_friction(
            home, friction["line"], friction.get("sink"), friction.get("at")))))
    from .blocks import refusal as blocked
    # Before anything lands, and for --fresh too: a person said not yet.
    said = blocked(facts, thread)
    if said:
        raise PortError(said)
    from .wishes import owed_lefts, wishes
    owed = owed_lefts(wishes(facts), facts, thread, strand)
    if owed:
        # The successor reads what is left from the wish, not from this body's memory.
        raise PortError("molt: say what is left first, then molt:\n" + "\n".join(
            f'  brnrd runtime wish {ident} --left "<step>" --left "<step>"   ({why}; --left same if nothing moved)'
            for ident, why in owed))
    held = unreplied_held(facts, strand, room)
    if held:
        # A person who wrote to this body hears from it before a stranger takes over.
        raise PortError("molt: reply to each person letter you hold first, even with just an ack:\n" + "\n".join(
            f'  brnrd runtime send --re {ident} --to {channel} "…"   (from {letter.data.get("from") or letter.by})'
            for ident, (letter, channel) in held.items()))
    clone = resolve_clone(room)
    path = f"threads/{thread}/README.md"
    if not fresh and git(clone, "diff", "HEAD", "--quiet", "--", path, check=False).returncode:
        git(clone, "add", "--", path)
        git(clone, "commit", "--only", "-m", f"molt: {why}", "--", path)
    if not fresh and not _current_label(clone, strand).taint:
        outcome = send_to_self(clone)
        if outcome.status != "merged":
            raise PortError(outcome.stderr or f"molt: landing {outcome.status}: {', '.join(outcome.files)}")
    stem = mint(5)
    fact_id = f"{strand}/{stem}"
    fields = {"kind": "reincarnate", "id": fact_id, "why": why}
    from .jack import _set_state, _state
    fields["context"] = str(int(_state(room).get("context") or 0))
    if carry is not None:
        fields["carry"] = carry
    if fresh:
        fields["fresh"] = "true"
    if cites:
        fields["cites"] = cites
    if body is not None:
        # `body` in a port file is its text; the choice travels as `next_body`.
        fields["next_body"] = body
        fields["body_reason"] = reason
        if stay:
            fields["stay"] = "true"
    if friction is not None:
        from .friction import room_gen, facts_for
        from .ledger import append
        recorded = facts_for(home, read_facts(home), by="strand:" + strand, thread=thread, strand=strand,
                             gen=room_gen(room), line=friction["line"], sink=friction.get("sink"),
                             at=friction.get("at"))
        for fact in reversed(recorded):
            append(home, fact)
        fields["friction"] = recorded[0].id
        fields["friction_line"] = friction["line"]
        fields["friction_sink"] = friction.get("sink") or ""
    write_port(room, stem, _front(fields))
    write_send(room, to=f"thread:{thread}", sender=strand,
               body=FRESH_MOLT if fresh else why, reincarnate=fact_id)
    _set_state(room, reincarnated=True)
    return fact_id


def _words(value) -> tuple:
    return tuple(value.split()) if isinstance(value, str) else tuple(value or ())


def answered(room: Path, *, strict=False) -> set[str]:
    """Letter ids a reply or note from this strand already answers, drained or not.

    The loom drains port/out on its tick and regenerates the boundary later; in
    between, the boundary still lists those letters as owed. A slow loom made a
    stop re-show letters the body had answered (stop-list, and again once the
    reply had left port/out for the ledger: stop-answered) and refused a reincarnation
    whose ack was not yet drained (reincarnate-flake). The stop and the reincarnation both
    read it here: port/out, then this strand's own ledger file. In that order:
    the loom writes the ledger line before it unlinks the file, so a drain that
    lands between the two reads is still seen by the second (ledger first lost it)."""
    found = set()
    for path in (room / "port" / "out").glob("*.md"):
        try:
            fields = parse_frontmatter(path.read_text())
        except (PortError, OSError):
            if strict:
                raise
            continue
        if fields.get("kind") in {"letter", "note"} and fields.get("re"):
            found.add(fields["re"])
    return found | (_ledger_answered(room, strict=True) if strict else _ledger_answered(room))


def _ledger_answered(room: Path, *, strict=False) -> set[str]:
    """Letter ids this strand's drained letters and notes name in ``re``.

    Only the strand's own file, and only lines that carry a ``re``: a stop
    reads it at every attempt, never the whole ledger."""
    try:
        root = home_of_room(room).root / "ledger" / "facts"
    except ValueError:
        return set()
    found = set()
    by = f"strand:{room.name}"
    for path in root.glob(f"*/{room.name}.jsonl"):
        try:
            lines = path.read_text().splitlines()
        except OSError:
            if strict:
                raise
            continue
        for line in lines:
            if '"re"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                if strict:
                    raise
                continue
            ref = (row.get("data") or {}).get("re")
            if row.get("kind") in {"letter", "note"} and row.get("by") == by and isinstance(ref, str) and ref:
                found.add(ref)
    return found


def unreplied_held(facts, strand: str, room: Path) -> dict:
    """Person letters with a chat to answer on, shown to this strand, that no letter answers yet.

    A reply counts once it is written: its delivery receipt may come after the
    reincarnate, and the loom may not have drained it from port/out yet.
    """
    from .owners import unanswered_letters
    from .project import is_notice, reply_channels
    channels = reply_channels(facts)
    shown = {ident for f in facts if f.kind == "shown" and f.data.get("strand") == strand
             for ident in _words(f.data.get("ids"))}
    replied = {f.data.get("re") for f in facts if f.kind == "letter" and not is_notice(f)} | answered(room)
    return {ident: (letter, channels[ident]) for ident, letter in unanswered_letters(facts).items()
            if ident in shown and ident in channels and ident not in replied}


def _current_label(room: Path | None, strand: str):
    from .labels import CLEAN, label_inputs, strand_label
    if room is None:
        return CLEAN
    _strand, facts, self_root, log = label_inputs(Path(room))
    return strand_label(facts, strand, self_root=self_root, jack_log=log)


def fact_from_taint(text: str, strand: str, fact_id: str) -> Fact:
    """The jack's ``taint-*.json``. WebFetch and WebSearch only."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PortError(f"taint file is not json: {exc}") from exc
    if not isinstance(payload, dict):
        raise PortError("taint file is not an object")
    tool = payload.get("tool")
    if tool not in {"WebFetch", "WebSearch"}:
        raise PortError(f"taint file tool {tool!r} is not a taint source")
    return Fact(
        kind="label.tainted", by=f"strand:{strand}", id=fact_id,
        data={"strand": strand, "tool": tool},
    )


def _blob_of(root: Path, attach: str) -> Path:
    """``<sha256> <name>`` → the stored blob, or PortError."""
    sha, _, name = attach.partition(" ")
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not name.strip():
        raise PortError(f"attach {attach!r}: expected <sha256> <name>")
    blob = Path(root) / "blobs" / sha
    if not blob.is_file():
        raise PortError(f"attach: no blob {sha} in the home's store")
    return blob


def fact_from_port(fm: dict[str, str], strand: str, gen: int | None,
                   room: Path | None = None) -> Fact:
    """Turn one ingested port file into a fact. ``gen`` is the strand's live lease.

    A ``clean`` claim is checked again here. The file's own ``label`` line is
    not a way to become clean: only the schema does that.
    """
    kind = fm.get("kind")
    fact_id = fm.get("id")
    if not fact_id:
        raise PortError("port file has no id")
    if kind in {"letter", "note", "reincarnate", "face", "left-asked"} and gen is None:
        shown_kind = "molt" if kind == "reincarnate" else kind
        raise PortError(f"strand {strand} has no lease; refusing {shown_kind} {fact_id}")
    if kind == "letter":
        data: dict = {
            "id": fact_id, "to": fm["to"], "body": fm.get("body", ""),
            "from": strand, "gen": gen,
        }
        if not is_channel(data["to"]):
            thread_of(data["to"])
        if fm.get("at") is not None:
            from .timers import parse_instant
            if is_channel(data["to"]) or fm.get("reincarnate") or parse_instant(fm["at"]) is None:
                raise PortError("send --at: expected a thread letter with YYYY-MM-DDTHH:MM:SSZ")
            data["at"] = fm["at"]
        if fm.get("re"):
            data["re"] = fm["re"]
        if fm.get("chatter"):
            data["chatter"] = fm["chatter"].split()
        if fm.get("triage"):
            data["triage"] = fm["triage"]
        if fm.get("links"):
            data["links"] = fm["links"].split()
        if fm.get("review_asks") == "yes":
            data["review_asks"] = True
        if fm.get("about"):
            data["about"] = fm["about"].split()
        if fm.get("not_answer"):
            data["not_answer"] = fm["not_answer"].split()
        if fm.get("edit"):
            data["edit"] = fm["edit"]
        if fm.get("attach"):
            if not is_channel(data["to"]):
                raise PortError(f"letter {fact_id}: a file goes only on a letter to a channel")
            if room is not None:
                _blob_of(home_of_room(Path(room)).root, fm["attach"])
            data["attach"] = fm["attach"]
        if fm.get("delivery_receipt"):
            data["delivery_receipt"] = fm["delivery_receipt"]
        if fm.get("page_url") and fm.get("page_name"):
            data["page"] = {"url": fm["page_url"], "name": fm["page_name"]}
        if fm.get("reincarnate"):
            data["reincarnate"] = fm["reincarnate"]
            if data["body"] == LEGACY_FRESH_MOLT:
                data["body"] = FRESH_MOLT
        if fm.get("budget"):
            try:
                data["budget"] = int(fm["budget"])
            except ValueError as exc:
                raise PortError(f"letter {fact_id}: budget {fm['budget']!r} is not a count") from exc
            if fm.get("budget_sets") == "yes":
                data["budget_sets"] = True
        if fm.get("clean"):
            refs = (fm.get("refs") or "").split()
            sender = _current_label(room, strand)
            if room is not None and clean_accepts(Path(room), fm.get("clean"), refs, data["body"]):
                data["body"] = ""
                data["clean"] = fm["clean"]
                data["refs"] = refs
                data["label"] = {"taint": False, "audience": sorted(sender.audience)}
            else:
                data["label"] = sender.as_dict()
        if fm.get("queued_at") and is_channel(data["to"]):
            data["queued_at"] = float(fm["queued_at"])
        if fm.get("sent_at"):
            data["sent_at"] = float(fm["sent_at"])
        if fm.get("router_gen") and is_channel(data["to"]):
            try:
                data["router_gen"] = int(fm["router_gen"])
            except ValueError as exc:
                raise PortError(f"letter {fact_id}: router_gen {fm['router_gen']!r} is not a gen") from exc
        return Fact(kind="letter", by=f"strand:{strand}", data=data, id=fact_id)
    if kind == "note":
        if not fm.get("re") or not fm.get("note"):
            raise PortError(f"note {fact_id} requires re and note")
        return Fact(
            kind="note", by=f"strand:{strand}", id=fact_id,
            data={"re": fm["re"], "why": fm["note"], "gen": gen,
                  **({"chatter": fm["chatter"].split()} if fm.get("chatter") else {}),
                  **({"triage": fm["triage"]} if fm.get("triage") else {})},
        )
    if kind == "shown":
        owner = fm.get("strand") or strand
        if owner != strand:
            raise PortError(f"shown strand {owner} is not room {strand}")
        if "gen" not in fm:
            raise PortError(f"shown {fact_id} has no gen")
        return Fact(
            kind="shown", by=f"strand:{strand}", id=fact_id,
            data={"strand": owner, "gen": int(fm["gen"]), "ids": fm.get("ids", "").split(),
                  **({"read": fm["read"].split()} if fm.get("read") else {})},
        )
    if kind == "left-asked":
        # The jack refused a stop on these wishes; once asked, the next stop passes.
        return Fact(kind="left.asked", by=f"strand:{strand}", id=fact_id,
                    data={"strand": strand, "gen": gen, "wishes": fm.get("wishes", "").split(),
                          **({"letters": fm["letters"].split()} if fm.get("letters") else {})})
    if kind == "reincarnate":
        if not fm.get("why"):
            raise PortError(f"molt {fact_id} has no why")
        return Fact(
            kind="reincarnate", by=f"strand:{strand}", id=fact_id,
            data={"strand": strand, "gen": gen, "why": fm["why"], **({"fresh": True} if fm.get("fresh") == "true" else {}),
                  **({"cites": fm["cites"]} if fm.get("cites") else {}),
                  **({"context": int(fm["context"])} if fm.get("context", "").isdigit() else {}),
                  **({"carry": fm["carry"]} if "carry" in fm else {}),
                  **({"body": fm["next_body"], "body_reason": fm.get("body_reason", "")} if fm.get("next_body") else {}),
                  **({"continuation": fm["next_body"]} if fm.get("next_body") and fm.get("stay") == "true" else {}),
                  **({"friction": {"id": fm["friction"], "line": fm.get("friction_line", ""),
                                   "sink": fm.get("friction_sink", "")}} if fm.get("friction") else {})},
        )
    if kind == "face":
        from .faces import face_of
        try:
            face = face_of(fm["face"]) if fm.get("face") else None
        except ValueError as exc:
            raise PortError(str(exc)) from exc
        return Fact(kind="face", by=f"strand:{strand}", id=fact_id,
                    data={"strand": strand, "gen": gen, "face": face})
    raise PortError(f"unknown port kind {kind!r}")
