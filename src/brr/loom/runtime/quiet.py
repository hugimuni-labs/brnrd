"""A child thread resting while its opener is owed words: the loom tells the opener once.

The rest is read off the ledger on the tick: a live park on a child thread (a wish.read
with a wait the loom will not resolve soon: not ci: and not at: within the hour), or a
body exit (the thread's latest body event is attempt.ended) with open work. The opener is
the thread in ``opened-by`` of the child's README; a thread opened by a person or the
loom gets nothing new.

"Owed words": the opener's latest letter to the child is newer than the child's latest
letter to the opener, or the child never wrote it one. Because that count is high on a
busy home (about 25 rests a day here), the property is narrowed to the deadlock it
describes: the opener is itself at rest on a wait a letter would answer (a ``letter:``
leaf in its live park).

"At rest" is the opener's own state: its latest body event is an exit (or it has none),
and any of its live parks waits on a letter. Parks outlive wakes, so the park need not
have been written in the current one.

A rest older than a day is history, not news: only a park written or an exit within the
last 24 hours is told. A settled child thread (closed, and not reopened since) is never
owed words and gets no notice.

The notice is a loom letter to the opener, and its id derives from the child, the rest
state (the park's wish, wait and reading verbatim, or the exit's cause) and the debt it
answers (the opener's latest letter to the child, or the rest moment when the opener
never wrote one), so one rest writes one notice per owed letter. Writing it is the
record "told".
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from brr.daemon2.facts import Fact

from .ledger import has_fact, kind_facts
from .project import cached_projection, sender_threads


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _known(facts, ident: str) -> bool:
    return has_fact(facts)(ident)


def _opened_by(home) -> dict[str, str]:
    """thread -> opener thread, from main's READMEs (a person's or the loom's thread is none)."""
    from .lifecycle import main_snapshot
    snapshot = main_snapshot(home)
    children: dict[str, str] = {}
    for name, data in snapshot.items():
        opener = str(data.get("opened-by") or "")
        if not opener.startswith("thread:"):
            continue
        parent = opener.removeprefix("thread:")
        if parent and parent != name and parent in snapshot:
            children[name] = parent
    return children


def _latest_edges(rows, writers) -> dict[tuple[str, str], tuple[int, str]]:
    """(sender thread, to thread) -> (position, id) of the latest letter between them.

    ``writers`` is the view's own strand -> thread map: asked of ``rows``, a plain
    list, it replayed every letter and lease through a fresh fold on each new letter.
    """
    latest: dict[tuple[str, str], tuple[int, str]] = {}
    index = 0
    for fact in kind_facts(rows, "letter"):
        sender = writers.get(str(fact.data.get("from") or ""))
        to = str(fact.data.get("to") or "")
        if sender is None or not to.startswith("thread:"):
            continue
        latest[(sender, to.removeprefix("thread:"))] = (index, str(fact.id))
        index += 1
    return latest


def _thread_states(rows) -> dict[str, tuple[str, Fact | None, Fact | None]]:
    """thread -> (latest event kind, that fact, latest body.started fact or None).

    ``body.started`` names the strand and gen, not the thread; its lease does."""
    threads: dict[tuple[str, object], str] = {}
    for fact in rows:
        if fact.kind == "lease":
            threads[(str(fact.data.get("strand")), fact.data.get("gen"))] = str(fact.data.get("thread"))
    states: dict[str, tuple[str, Fact | None, Fact | None]] = {}
    for fact in rows:
        if fact.kind not in {"body.started", "attempt.ended"}:
            continue
        thread = str(fact.data.get("thread") or "") or threads.get(
            (str(fact.data.get("strand")), fact.data.get("gen")), "")
        if not thread:
            continue
        _kind, _fact, start = states.get(thread, (None, None, None))
        if fact.kind == "body.started":
            states[thread] = ("start", fact, fact)
        else:
            states[thread] = ("end", fact, start)
    return states


def _edges(facts) -> dict[tuple[str, str], tuple[int, str]]:
    return cached_projection(facts, "rest-letter-edges", (),
                             lambda rows: _latest_edges(rows, sender_threads(facts)),
                             kinds=("letter", "lease", "router"))


def _states(facts) -> dict[str, tuple[str, Fact | None, Fact | None]]:
    return cached_projection(facts, "rest-thread-states", (), _thread_states,
                             kinds=("body.started", "attempt.ended", "lease", "router"))


HISTORY = timedelta(hours=24)


def _news(at: object, now: datetime) -> bool:
    """A rest within the last day; an older rest is history, not news."""
    try:
        return _dt(str(at)) >= now - HISTORY
    except (TypeError, ValueError):
        return False


def _settled_threads(rows) -> set[str]:
    """Threads closed and not reopened since: never owed words."""
    closed: dict[str, str] = {}
    for fact in kind_facts(rows, "thread.closed"):
        thread = str(fact.data.get("thread") or "")
        if thread:
            closed[thread] = max(closed.get(thread, ""), str(fact.at))
    reopened: dict[str, str] = {}
    for fact in kind_facts(rows, "thread.reopened"):
        thread = str(fact.data.get("thread") or "")
        if thread:
            reopened[thread] = max(reopened.get(thread, ""), str(fact.at))
    return {thread for thread, at in closed.items() if reopened.get(thread, "") < at}


def _settled(facts) -> set[str]:
    return cached_projection(facts, "rest-settled-threads", (), _settled_threads,
                             kinds=("thread.closed", "thread.reopened"))


def _owed(edges: dict, opener: str, child: str) -> bool:
    opener_to_child = edges.get((opener, child))
    child_to_opener = edges.get((child, opener))
    if child_to_opener is None:
        return True
    return opener_to_child is not None and opener_to_child[0] > child_to_opener[0]


def _owed_by(edges: dict, opener: str, child: str) -> str | None:
    """The id of the opener's latest letter to the child: the debt a notice answers."""
    edge = edges.get((opener, child))
    return edge[1] if edge is not None else None


def _parked_now(read: dict, start: Fact | None) -> bool:
    """A park written in or after the thread's latest body start (not left behind by a wake)."""
    if start is None:
        return True
    try:
        return _dt(str(read.get("at"))) >= _dt(start.at)
    except (TypeError, ValueError):
        return True


def _wait_leaves(read: dict) -> list[str]:
    from .waits import leaves
    on = str((read.get("wait") or {}).get("on") or "")
    return leaves(on) if on else []


def _letter_wait(read: dict) -> bool:
    return any(part.startswith("letter:") for part in _wait_leaves(read))


def _loom_soon(read: dict, now: datetime) -> bool:
    """A park the loom resolves itself soon: a ci: wait, or an at: within the hour."""
    from .waits import parse_instant
    parts = _wait_leaves(read)
    if not parts:
        return False

    def soon(part: str) -> bool:
        if part.startswith("ci:"):
            return True
        if part.startswith("at:"):
            due = parse_instant(part[3:])
            return due is not None and due - now <= timedelta(hours=1)
        return False

    return all(soon(part) for part in parts)


def _last_note(facts, writers: dict[str, str], child: str) -> str | None:
    for fact in reversed(kind_facts(facts, "note")):
        strand = fact.by.removeprefix("strand:")
        if writers.get(strand) != child:
            continue
        text = fact.data.get("why") or fact.data.get("note") or ""
        return str(text) or None
    return None


def _parks(found: dict, facts) -> dict[str, tuple[object, dict]]:
    """thread -> its latest live park (wish, read), skipping parks its thread closed on."""
    from .waits import closed_parks, live_rows, park_thread
    gone = closed_parks(facts)
    latest: dict[str, tuple[object, dict]] = {}
    for wish, read in live_rows(found, facts):
        if gone(read):
            continue
        thread = park_thread(wish, read, facts)
        prior = latest.get(thread)
        if prior is None or str(read.get("at") or "") >= str(prior[1].get("at") or ""):
            latest[thread] = (wish, read)
    return latest


def _letter_parks(found: dict, facts) -> dict[str, list[tuple[object, dict]]]:
    """thread -> every live park of its that waits on a letter."""
    from .waits import closed_parks, live_rows, park_thread
    gone = closed_parks(facts)
    out: dict[str, list[tuple[object, dict]]] = {}
    for wish, read in live_rows(found, facts):
        if gone(read) or not _letter_wait(read):
            continue
        thread = park_thread(wish, read, facts)
        out.setdefault(thread, []).append((wish, read))
    return out


def _wait_text(read: dict) -> str:
    wait = read.get("wait") or {}
    on = str(wait.get("on") or "")
    until = str(wait.get("until") or "")
    if on:
        return on + (f" (until {until})" if until else "")
    return f"{json.dumps(wait, sort_keys=True)} (prose park)"


def _write(home, facts, child: str, opener: str, subject: str, what: str, advice: str) -> None:
    from .loom import notice
    notice(home, facts, "rest", subject, what, advice, thread=opener)


def _rest_candidates(home, facts, now: datetime | None = None):
    """(child, opener, subject, what, advice) for every rest due a notice, in ledger order."""
    from .wishes import told
    children = _opened_by(home)
    if not children:
        return []
    now = now or datetime.now(timezone.utc)
    found = told(facts)
    parks = _parks(found, facts)
    letter_parks = _letter_parks(found, facts)
    states = _states(facts)
    edges = _edges(facts)
    writers = sender_threads(facts)
    settled = _settled(facts)
    open_threads: set[str] | None = None

    def open_work(thread: str) -> bool:
        nonlocal open_threads
        if open_threads is None:
            open_threads = {wish.thread for wish in found.values() if wish.open}
        return thread in open_threads

    def opener_ready(opener: str) -> bool:
        """At rest now, with any live park on a letter (a park outlives its wake)."""
        state = states.get(opener)
        if state is not None and state[0] != "end":
            return False
        return bool(letter_parks.get(opener))

    out = []
    for child, opener in children.items():
        if child in settled:
            continue
        state = states.get(child)
        start = state[2] if state else None
        park = parks.get(child)
        if park is not None and _parked_now(park[1], start):
            wish, read = park
            on = str((read.get("wait") or {}).get("on") or "")
            reading = str(read.get("reading") or "")
            owed_id = _owed_by(edges, opener, child) or str(read.get("at") or "")
            subject = f"{child}:park:{wish.id}:{on}:{reading}:{owed_id}"
            if not _loom_soon(read, now) and _news(read.get("at"), now) \
                    and opener_ready(opener) and _owed(edges, opener, child):
                what = (
                    f"Thread {child}, opened by you, came to rest at {read.get('at') or ''}.\n"
                    f"It parked on: {reading}\n"
                    f"Its wait: {_wait_text(read)}"
                )
                note = _last_note(facts, writers, child)
                if note:
                    what += f"\nIts last note: {note}"
                out.append((child, opener, subject, what,
                            "You are owed words there: write it a letter, or let it rest."))
            continue
        if state is not None and state[0] == "end":
            end = state[1]
            cause = str(end.data.get("cause") or "")
            owed_id = _owed_by(edges, opener, child) or str(end.id)
            subject = f"{child}:exit:{cause}:{owed_id}"
            if not _news(end.at, now) or not opener_ready(opener) \
                    or not _owed(edges, opener, child) or not open_work(child):
                continue
            code = end.data.get("code")
            what = (
                f"Thread {child}, opened by you, came to rest at {end.at}: "
                f"its body exited ({cause}, code {code}) with open work."
            )
            note = _last_note(facts, writers, child)
            if note:
                what += f"\nIts last note: {note}"
            out.append((child, opener, subject, what,
                        "You are owed words there: send it a letter or start it again."))
    return out


def observe_rests(home, facts, armed: bool, now: datetime | None = None):
    """Tell an opener once when its child rests while it is owed words and itself at rest on a letter wait."""
    if not armed:
        return facts
    from .home import notice_id
    for child, opener, subject, what, advice in _rest_candidates(home, facts, now):
        ident = notice_id("rest", subject)
        if not _known(facts, ident):
            _write(home, facts, child, opener, subject, what, advice)
    return facts
