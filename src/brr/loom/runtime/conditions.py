"""Recurrence without a clock: the tick's sweeps as conditions a seat parks on.

Each condition is a query over facts the tick already holds. A ``Firing`` is
one subject for which it is true; its key carries the episode, so a wish
touched again and stale again is a new firing. Its notice id derives from
``<name>|<key>`` (``notice_id("cond", …)``), so it is written once on any
install, and writing it is the record: nothing else is stored.

- ``signal-unread``: an owed loom notice unsettled for ``UNREAD``.
- ``ask-moot``: an open ask whose parent wish ended.
- ``wish-stale``: an open wish untouched for ``STALE``, with no live park.
- ``room-kept``: a room the reaper keeps for leftovers in a checkout whose
  thread has since merged a pull request on that repo. Commits already on
  main need no condition: the reaper's own leftovers check reaps the room.
- ``pass-due``: when the home thread has had no body start for
  ``pass_quiet_hours`` (default 4) and its shell is ahead of pace. The last
  start identifies the episode. Whatever the pace, one daily pass per local
  date stands beside it, ``LEAD`` before the person usually starts writing
  (``_session_start``); with nothing learned yet, 24 hours after the last
  pass, or after the home body's last rest. A pass already sent since then
  counts as the day's. An explicit ``pass_hour`` replaces both with one pass
  a day at that hour.
  Both settings at ``off``, or ``BRNRD_LOOM_PASS=off`` in tests, silence it.
  The home thread receives the notice with readings and up to three
  candidate moves. A pending onboarding wake takes precedence.
- ``attempt-due``: an attempt (a goal link with an expectation) whose ``by``
  has passed with no verdict. The key is the wish, the date and the whole
  weeks since it, so a new date fires again and an unjudged one fires again
  every ``JUDGE_AGAIN``: ``signal-unread`` skips the loom's own notices, so
  nothing else would bring it back. Like ``pass-due`` it skips the routing
  and wakes the wish's thread, or the home thread once that one is settled.

A firing goes to its thread when a seat holds it; otherwise to the thread of
a live ``cond:`` park that names the condition (the inbox's); with neither it
is not told yet, and is told on the first tick a park exists, since the
condition still holds. ``pass-due`` skips that routing. A ``cond:`` park
stands: ``waits.outcome`` never resolves it, so one park keeps receiving the
firings routed to it until it is re-read.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

NAMES = ("signal-unread", "ask-moot", "wish-stale", "room-kept", "pass-due", "attempt-due")
#: An attempt past its date and still unjudged is told again this often.
JUDGE_AGAIN = timedelta(days=7)
#: Conditions told straight to their own thread: a seat and a ``cond:`` park are not required.
DIRECT = ("pass-due", "attempt-due")
#: A loom notice owed this long without a disposition is unread.
UNREAD = timedelta(hours=24)
#: An open wish with no fact and no left this long, and no park, is stale.
STALE = timedelta(days=7)
#: Seconds between evaluations: the queries fold the ledger.
EVERY = 60
#: Parent states that prompt a review of the standing ask.
ENDED = frozenset({"delivered", "accepted", "dropped", "expired", "answered"})

#: The daily pass comes this long before the person's usual session start.
LEAD = timedelta(hours=1)
#: Local dates before today that the usual session start is learned from.
LEARN_DAYS = 14
#: Silence before a letter that makes it the start of a session. A calendar day's
#: first letter is not one: an evening that runs past midnight writes it at 00:30.
SESSION_GAP = timedelta(hours=6)

_KEPT_IN = re.compile(r"^(?:leftovers in|a stash in) ([^:\s]+)")


@dataclass(frozen=True)
class Firing:
    name: str
    key: str
    thread: str
    what: str
    can: str

    @property
    def subject(self) -> str:
        return f"{self.name}|{self.key}"


def parse(text: str) -> tuple[str, ...]:
    """The names a ``cond:`` condition lists, sorted; ``all`` is every one."""
    listed = [part.strip() for part in text.split(",") if part.strip()]
    if listed == ["all"]:
        return tuple(sorted(NAMES))
    unknown = [name for name in listed if name not in NAMES]
    if not listed or unknown:
        raise ValueError(f"--wait cond:{text}: expected all or a comma list of {', '.join(NAMES)}")
    return tuple(sorted(set(listed)))


def _instant(text) -> datetime | None:
    from .waits import _instant as instant
    return instant(str(text or ""))


def _age(since: datetime, now: datetime) -> str:
    from .idle import _age as age
    return age((now - since).total_seconds())


def _first(body: str) -> str:
    from .wishes import _short
    return _short(next((line for line in str(body).splitlines() if line.strip()), ""), 100)


def signal_unread(facts, state, now: datetime) -> list[Firing]:
    from .home import notice_id
    from .ledger import kind_facts
    own = notice_id("cond", "").rpartition("-")[0] + "-"
    rows = []
    for letter in kind_facts(facts, "letter"):
        data = letter.data
        ident = str(data.get("id") or letter.id)
        to = str(data.get("to") or "")
        if (data.get("from") != "loom" or not letter.by.startswith("loom:") or data.get("notice")
                or not to.startswith("thread:") or ident.startswith(own) or ident in state.handled):
            continue
        at = _instant(letter.at)
        if at is None or now - at < UNREAD:
            continue
        rows.append(Firing("signal-unread", ident, to[len("thread:"):],
                           f"signal-unread: {ident} to {to} has had no disposition for {_age(at, now)}: "
                           f"{_first(data.get('body', ''))}",
                           f"read {ident}, then file it or dismiss it with a why: a reply or a note re: {ident}"))
    return rows


def ask_moot(found: dict) -> list[Firing]:
    rows = []
    for ask in found.values():
        if not ask.open or ask.sender != "resident" or not ask.parent:
            continue
        parent = found.get(ask.parent)
        if parent is None or parent.state not in ENDED:
            continue
        rows.append(Firing("ask-moot", f"{ask.id}|{parent.state}", ask.thread,
                           f"ask-moot: {ask.id} (\"{_first(ask.line)}\") asks for {parent.id}, which is {parent.state}",
                           f"Your question {ask.id} is still open. If it still needs an answer, keep it or move it "
                           f"with `brnrd runtime wish {ask.id} --parent <wish-id>`. "
                           "Drop it with a reason only if its answer is no longer needed."))
    return rows


def wish_stale(found: dict, now: datetime) -> list[Firing]:
    from .waits import live
    parked = {wish.id for wish, _read in live(found)}
    rows = []
    for wish in found.values():
        if not wish.open or wish.sender == "resident" or wish.state == "delivered" or wish.id in parked:
            continue
        touched = max([wish.at, wish.born, *(left["at"] for left in wish.lefts)])
        at = _instant(touched)
        if at is None or now - at < STALE:
            continue
        left = "; ".join(wish.left["steps"]) if wish.left else "no left yet"
        rows.append(Firing("wish-stale", f"{wish.id}|{touched}", wish.thread,
                           f"wish-stale: {wish.id} (\"{_first(wish.line)}\", {wish.state}) on thread:{wish.thread} "
                           f"untouched for {_age(at, now)}, no park; last left: {_first(left)}",
                           f"give {wish.id} a --left, park it on what it waits for, drop it with a why, or ask"))
    return rows


def room_kept(home, facts) -> list[Firing]:
    from .ledger import kind_facts
    from .project import sender_threads
    from .reap import KEPT
    try:
        kept = json.loads((home.root / KEPT).read_text()).get("kept") or {}
    except (OSError, ValueError, AttributeError):
        return []
    if not kept:
        return []
    threads = sender_threads(facts)
    leased: dict[str, str] = {}
    for lease in kind_facts(facts, "lease"):
        leased.setdefault(str(lease.data.get("strand")), lease.at)
    merged = kind_facts(facts, "pr.merged")
    rows = []
    for strand, why in sorted(kept.items()):
        match = _KEPT_IN.match(str(why))
        thread = threads.get(strand)
        if not match or not thread:
            continue
        repo = match.group(1)
        since = leased.get(strand, "")
        pr = next((f for f in reversed(merged) if f.data.get("thread") == thread
                   and f.data.get("repo") == repo and f.at >= since), None)
        if pr is None:
            continue
        number = pr.data.get("number")
        rows.append(Firing("room-kept", f"{strand}|{repo}#{number}", thread,
                           f"room-kept: {strand} (thread:{thread}) is kept for {why}, and {repo}#{number} "
                           f"merged as {str(pr.data.get('merge_commit') or '')[:8]}",
                           f"if what it holds is in #{number}, reap it: `brnrd runtime reap {strand} --force "
                           f"--why \"in {repo}#{number}\"`; else land what is not"))
    return rows


def _last_home_body(facts, kind):
    from .home import HOME_THREAD
    from .ledger import kind_facts
    from .project import sender_threads

    threads = sender_threads(facts)
    return next((row for row in reversed(kind_facts(facts, kind))
                 if threads.get(row.data.get("strand")) == HOME_THREAD), None)


def _pass_readings(facts, now: datetime) -> str:
    from .ledger import kind_facts

    person = next((row for row in reversed(kind_facts(facts, "letter"))
                   if str(row.data.get("from", "")).startswith(("person:", "p-"))), None)
    ended = _last_home_body(facts, "body.exited")

    def elapsed(row):
        at = _instant(row.at) if row else None
        return _age(at, now) + " ago" if at is not None else "unknown"

    ended_at = _instant(ended.at) if ended else None
    quiet = f"It has been quiet for {_age(ended_at, now)}." if ended_at else "A quiet moment."
    return f"{quiet} Last person letter: {elapsed(person)}. Last home body ended: {elapsed(ended)}."


def _local_now(now: datetime) -> datetime:
    """``now`` on the machine's local clock, as ``body_limits`` reads a reset."""
    return datetime.fromtimestamp(now.timestamp()).astimezone()


def _pass_lines(home, facts) -> tuple[str, list[str]]:
    """The week's pace for the home thread's shell, then up to three candidate moves.

    Either helper failing still leaves the pass: the schedule only opens the door.
    Only a new notice reaches here.
    """
    from . import idle
    from .config import load_config
    from .home import HOME_THREAD
    from .loom import _log, _turn_pace
    try:
        said = _turn_pace(home, facts, load_config(home.root))(HOME_THREAD)
    except Exception as exc:  # noqa: BLE001 - the pass is the notice; the pace is an extra line
        _log(home, f"pass: pace skipped ({type(exc).__name__}: {exc})")
        said = ""
    try:
        candidates = idle.candidates(home, facts, HOME_THREAD)[:3]
    except Exception as exc:  # noqa: BLE001 - same: a candidate failure must not swallow the pass
        _log(home, f"pass: candidates skipped ({type(exc).__name__}: {exc})")
        candidates = []
    return said, candidates


def _has_fact(facts):
    from .ledger import LedgerView

    if isinstance(facts, LedgerView):
        return facts.by_id.__contains__
    if hasattr(facts, "has_id"):
        return facts.has_id
    return {f.id for f in facts}.__contains__


def _pass_schedule(home, facts, now: datetime, has_fact):
    """Return the next unsent pass key and its UTC instant."""
    import os

    from . import idle
    from .config import load_config
    from .home import HOME_THREAD
    from .loom import pace_shell
    from .welcome import first_wake_pending

    if os.environ.get("BRNRD_LOOM_PASS") == "off":
        return None
    config = load_config(home.root)
    hour, quiet = config.pass_hour, config.pass_quiet_hours
    if hour == quiet == "off" or first_wake_pending(home, facts):
        return None
    shell = pace_shell(facts, config, HOME_THREAD)
    share = idle.share_for(home, shell)
    if shell and share <= 0:
        return None
    if hour != "off":
        return _daily(hour * 60, now, has_fact)
    quiet_pass = _quiet_pass(home, facts, now, has_fact, shell, share, quiet)
    daily = _learned_daily(facts, now, has_fact)
    return min(filter(None, (quiet_pass, daily)), key=lambda row: row[1])


def _quiet_pass(home, facts, now: datetime, has_fact, shell, share, quiet):
    """The pass ``quiet`` hours after the home body's rest, while its shell is ahead of pace."""
    from . import idle
    from .home import notice_id
    from .usage import reading

    start = _last_home_body(facts, "body.started")
    if start is None:
        return None
    key = f"quiet|{start.id}"
    if has_fact(notice_id("cond", f"pass-due|{key}")):
        return None
    if _home_runs(facts):
        rest = now
    else:
        fuel = reading(home, shell, cached_only=True) if shell else None
        # No week reading says nothing about pace: the daily pass still stands.
        if not any(isinstance(window, dict) and window.get("name") == "week"
                   for window in (fuel or {}).get("windows") or ()):
            return None
        if not idle.ahead(fuel, now.timestamp(), share=share):
            return None
        rest = max(_instant(start.at), _instant(_last_home_body(facts, "body.exited").at))
    try:
        return key, rest + timedelta(hours=quiet)
    except OverflowError:
        return None  # The configured interval reaches beyond the calendar.


def _wall(day, minute: int = 0) -> datetime:
    """The UTC instant of a local wall time, its zone resolved on that date, DST included."""
    return datetime(day.year, day.month, day.day, *divmod(minute, 60)).astimezone(timezone.utc)


def _daily(minute: int, now: datetime, has_fact, last: datetime | None = None):
    """The next local date without its pass, at ``minute`` of the day; ``last`` is any pass already sent."""
    from .home import notice_id

    day = _local_now(now).date()
    while (has_fact(notice_id("cond", f"pass-due|{day.isoformat()}"))
           or (last is not None and last >= _wall(day, minute) - LEAD)):
        day += timedelta(days=1)
    return day.isoformat(), _wall(day, minute)


def _learned_daily(facts, now: datetime, has_fact):
    from .home import notice_id

    last = _last_pass(facts)
    start = _session_start(facts, now)
    if start is not None:
        return _daily((start - int(LEAD.total_seconds() // 60)) % (24 * 60), now, has_fact, last)
    rest = _last_home_body(facts, "body.exited") or _last_home_body(facts, "body.started")
    since = last or (_instant(rest.at) if rest else None)
    at = since + timedelta(hours=24) if since else now
    # Keyed by the date it fires on, so a late one is that day's pass.
    day = _local_now(max(now, at)).date()
    while has_fact(notice_id("cond", f"pass-due|{day.isoformat()}")):
        day += timedelta(days=1)
        at = max(at, _wall(day))
    return day.isoformat(), at


def _session_start(facts, now: datetime) -> int | None:
    """The person's usual session start, in minutes of the local day, or None with nothing to learn from.

    Each of the last ``LEARN_DAYS`` full local dates gives its first letter to the home
    thread that follows ``SESSION_GAP`` of silence. The usual start is the one nearest
    all the others around the clock: a median that midnight does not split."""
    from .home import HOME_THREAD
    from .ledger import kind_facts

    today = _local_now(now).date()
    oldest = today - timedelta(days=LEARN_DAYS)
    # Two days more, for the silence before the oldest date's first letter.
    since = (oldest - timedelta(days=2)).isoformat()
    written = sorted(at for row in kind_facts(facts, "letter")
                     if row.at[:10] >= since and str(row.data.get("from", "")).startswith(("person:", "p-"))
                     and row.data.get("to") == f"thread:{HOME_THREAD}"
                     and (at := _instant(row.at)) is not None)
    first: dict = {}
    before = None
    for at in written:
        if before is None or at - before >= SESSION_GAP:
            local = _local_now(at)
            if oldest <= local.date() < today:
                first.setdefault(local.date(), local.hour * 60 + local.minute)
        before = at

    def apart(a: int, b: int) -> int:
        return min((a - b) % (24 * 60), (b - a) % (24 * 60))

    starts = sorted(first.values())
    return min(starts, key=lambda start: sum(apart(start, other) for other in starts), default=None)


def _last_pass(facts) -> datetime | None:
    """When the last pass notice, daily or quiet, was written.

    A notice carries its key only as the hash in its id, so the keys it could have are hashed."""
    from .home import HOME_THREAD, notice_id
    from .ledger import kind_facts
    from .project import sender_threads

    own = notice_id("cond", "").rpartition("-")[0] + "-"
    quiet = None
    for row in reversed(kind_facts(facts, "letter")):
        if row.data.get("from") != "loom" or not row.id.startswith(own):
            continue
        at = _instant(row.at)
        if at is None:
            continue
        if quiet is None:
            threads = sender_threads(facts)
            quiet = {notice_id("cond", f"pass-due|quiet|{start.id}") for start in kind_facts(facts, "body.started")
                     if threads.get(start.data.get("strand")) == HOME_THREAD}
        day = _local_now(at).date()
        if row.id in quiet or any(
                row.id == notice_id("cond", f"pass-due|{(day + timedelta(days=shift)).isoformat()}")
                for shift in (0, -1, 1)):
            return at
    return None


def next_pass(home, facts, now: datetime) -> datetime | None:
    """The drive's next pass, due immediately if the threshold already passed."""
    schedule = _pass_schedule(home, facts, now, _has_fact(facts))
    return max(now, schedule[1]) if schedule else None


def pass_after_rest(home, facts, now: datetime) -> timedelta | None:
    """How long after the running home body rests its quiet pass comes, or None.

    While that body runs the pass counts from its end, so :func:`next_pass` names an
    instant that moves with the clock; a line shown at boundaries says the interval."""
    schedule = _pass_schedule(home, facts, now, _has_fact(facts))
    if schedule and schedule[0].startswith("quiet|") and _home_runs(facts):
        return schedule[1] - now
    return None


def _home_runs(facts) -> bool:
    """Whether the home thread's last body started and has not ended."""
    start, ended = _last_home_body(facts, "body.started"), _last_home_body(facts, "body.exited")
    if start is None:
        return False
    if ended is None or _instant(ended.at) < _instant(start.at):
        return True
    return _instant(ended.at) == _instant(start.at) and (
        (ended.data.get("strand"), ended.data.get("gen")) != (start.data.get("strand"), start.data.get("gen")))


def pass_due(home, facts, now: datetime, has_fact) -> list[Firing]:
    """Tell the home thread when the episode or local date is due."""
    from .home import HOME_THREAD

    schedule = _pass_schedule(home, facts, now, has_fact)
    if schedule is None or now < schedule[1]:
        return []
    key, _ = schedule
    readings = _pass_readings(facts, now)
    pace, candidates = _pass_lines(home, facts)
    if pace:
        readings = f"{readings} {pace.rstrip('.')}."
    what = (
        f"{readings}\n"
        "A moment to look up. Where are we? What do the person and I need most now? "
        "Is there a move from here I would sign?\n"
        "If there is, I take it and note in one line why. "
        "If there is not, one line saying what the route waits on is a whole answer."
    )
    lines = "\n".join(["Things in reach, not a list to work through:", *candidates]) if candidates else ""
    return [Firing("pass-due", key, HOME_THREAD, what, lines)]


def attempt_due(home, found: dict, now: datetime) -> list[Firing]:
    """Each attempt whose date has passed with no verdict, once per week since its date."""
    from .home import HOME_THREAD
    from .lifecycle import CLOSED, read_thread
    rows = []
    for wish in found.values():
        attempt = wish.attempt
        if not wish.attempt_open:
            continue
        due = _instant(attempt["by"])
        if due is None or now < due:
            continue
        weeks = int((now - due) / JUDGE_AGAIN)
        thread = wish.thread or HOME_THREAD
        try:
            settled = home is None or not home.routable(thread) or read_thread(home, thread).get("status") in CLOSED
        except (OSError, ValueError):
            settled = True
        late = f", {_age(due, now)} late" if weeks else ""
        rows.append(Firing(
            "attempt-due", f"{wish.id}|{attempt['by']}|{weeks}", HOME_THREAD if settled else thread,
            f"attempt-due: {wish.id} (\"{_first(wish.line)}\") under goal {attempt['goal']} expected "
            f"\"{_first(attempt['expect'])}\" by {attempt['by'][:16]}Z{late}; cost limit: {_first(attempt['cost'])}",
            f"judge it: `brnrd runtime wish {wish.id} --judge keep|change|stop --came \"what came back, and where "
            "you read it\" --hit yes|no`; keep takes a new --by, change a new --expect and --by. "
            "If only the person knows what came back, ask them."))
    return rows


def firings(home, facts, found: dict, state, now: datetime, has_fact) -> list[Firing]:
    return [*signal_unread(facts, state, now), *ask_moot(found), *wish_stale(found, now),
            *room_kept(home, facts), *pass_due(home, facts, now, has_fact), *attempt_due(home, found, now)]


def parks(home, facts, found: dict) -> tuple[dict[str, str], dict[str, set[str]]]:
    """Each condition’s original destination and any thread-owned subscriptions."""
    from .waits import parker, unresolved
    rows = sorted(unresolved(found, facts), key=lambda row: row[1]["at"])
    first: dict[str, str] = {}
    subscribed: dict[str, set[str]] = {}
    for wish, read in rows:
        on = str(read["wait"].get("on") or "")
        if not on.startswith("cond:"):
            continue
        thread = parker(home, facts, wish, read)
        for name in parse(on[5:]):
            first.setdefault(name, thread)
            if read.get("thread"):
                subscribed.setdefault(name, set()).add(thread)
    return first, subscribed


_LAST: dict[str, float] = {}


def observe_conditions(home, facts, armed: bool, now: datetime | None = None, force: bool = False):
    """Write one ``cond`` notice per new firing that has somewhere to go; only the lease holder writes."""
    if not armed:
        return facts
    key = str(home.root)
    if not force and time.monotonic() - _LAST.get(key, -EVERY) < EVERY:
        return facts
    _LAST[key] = time.monotonic()
    from .home import notice_id
    from .loom import notice
    from .project import fold
    from .wishes import told
    now = now or datetime.now(timezone.utc)
    found = told(facts)
    state = fold(facts)
    parked, subscribed = parks(home, facts, found)
    held = set(state.holder)
    has_fact = _has_fact(facts)
    for firing in firings(home, facts, found, state, now, has_fact):
        if has_fact(notice_id("cond", firing.subject)):
            continue
        # pass-due always wakes the home thread, attempt-due its wish's. The notice is the wake: route
        # starts a body for an owed letter on an unheld thread, the same path
        # every other notice uses.
        primary = firing.thread if firing.name in DIRECT or firing.thread in held else parked.get(firing.name)
        if primary is None:
            continue
        others = () if firing.name in DIRECT else sorted(subscribed.get(firing.name, set()) - {primary})
        # Keep the original firing id as its completion marker. Write it last
        # so a partial fanout can retry without duplicating existing notices.
        for thread in others:
            notice(home, facts, "cond", f"{firing.subject}|thread:{thread}", firing.what, firing.can, thread=thread)
        notice(home, facts, "cond", firing.subject, firing.what, firing.can, thread=primary)
    return facts
