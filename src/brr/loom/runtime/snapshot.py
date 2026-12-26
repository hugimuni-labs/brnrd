"""Snapshot v1: what the loom already knows, pushed to the home board.

The contract is threads/inbox/loom-snapshot.md in the self repo. Every field
is read from a projection the loom keeps anyway (the threads table, main's
READMEs, the ledger fold, loom/usage, config); a value it lacks is omitted.
Only thread READMEs and ledger heads are read: never people/** or a body.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .adapters import body_label
from .home import Home, thread_of
from .project import cached_projection, fold, is_notice, projection_cache, sender_threads
from .wishes import progress, wish_plans
from .tally import partitioned, stage, stage_counted

STATES = {"working", "holding", "idle", "parked", "failed", "molted", "settled", "stopped"}
# The threads table's words for a start waiting on fuel; the board says parked.
_PARKED = {"paced", "pending"}
_PR = re.compile(r"https://github\.com/[^\s/]+/[^\s/]+/pull/\d+")
_SENTENCE = re.compile(r"(?<=[.!?])\s")
LOG = 200
HEAD = 280
WISHES = 100
# What a home accumulates without bound; the cloud refuses a snapshot over 1 MB
# (daemons._MAX_LOOM_BYTES). Each limit keeps the newest entries the board shows; the
# parts push carries the full history (assemble(..., full=True)).
STRANDS = 5       # newest strands per thread, plus any still working, holding or parked
RECEIPTS = 3      # newest PR receipts per thread
OPENED_FOR = 5    # newest opened-for rows per thread
DONE = 20         # newest Done lines per thread (latestReceipt reads the last)
SAYS = 5          # says per wish: the first (where it was heard) and the newest SAYS - 1
RESULTS = 5       # newest results per wish
NEEDS = 8         # requirement rows per wish, waiting ones first
STEPS = 5         # steps of a wish's last left
SETTLED = 100     # settled/retired threads in the snapshot, newest by last_at; open ones all stay
_LIVE_STRAND = {"working", "holding", "parked"}


def _newest(rows: list, n: int) -> list:
    """The newest ``n`` rows of a chronological list; a shorter one unchanged."""
    return rows if len(rows) <= n else rows[-n:]


def _says(rows: list) -> list:
    """A wish's says: the first (where it was heard) and the newest ``SAYS - 1``."""
    return rows if len(rows) <= SAYS else rows[:1] + rows[-(SAYS - 1):]


def _needs(wish) -> dict | None:
    from .needs import board_rows
    if not wish.needs:
        return None
    board = board_rows(wish)
    rows = board["rows"]
    return {**board, "rows": rows[:NEEDS]} if len(rows) > NEEDS else board

# Cadence, in seconds of ``clock``: tests replace both.
ASSEMBLE_EVERY = 3
# An unchanged ledger, main and config still reassemble this often: presence,
# fuel and ages read the clock and files the ledger does not hold.
REASSEMBLE = 30
DEBOUNCE = 10
IDLE = 60
clock = time.monotonic


def withheld(exc: BaseException) -> bool:
    """brnrd.dev refused the lane because the repo's publish consent withholds it (the default for a fresh connect,
    until the person says yes there): a state only that person changes, told by status code, never by the text."""
    from brr.gates.cloud_publisher import PUBLISH_WITHHELD_STATUS
    return getattr(exc, "status_code", None) == PUBLISH_WITHHELD_STATUS

_TEXTS: dict[str, str] = {}
_MAIN_TEXTS: dict[Path, tuple[str, dict[str, str], dict[str, str]]] = {}


def _iso(value) -> str:
    # A ledger time is already UTC ISO text: its first 19 characters are the answer. A board
    # recompute asks ~76,000 times, and parsing and formatting each was a tenth of it.
    if type(value) is str and len(value) > 19 and value[10] == "T" and value[19] in ".+" and value.endswith("+00:00"):
        return value[:19] + "Z"
    when = (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, (int, float))
            else datetime.fromisoformat(value))
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _instant(value) -> datetime:
    """A time at full precision, for ordering; ``_iso`` truncates to the second and is for display."""
    when = (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, (int, float))
            else datetime.fromisoformat(value))
    return when.astimezone(timezone.utc)


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _thread_texts(home: Home) -> tuple[dict[str, str], dict[str, str]]:
    """README text and body pins, reused together until main moves."""
    from .adapters import seat_body
    from .lifecycle import main_tree
    from .selfrepo import git

    repo = home.root / "self"
    if not (repo / ".git").exists():
        return ({p.parent.name: p.read_text() for p in (repo / "threads").glob("*/README.md")},
                {p.parent.name: seat_body(p.read_text()) for p in (repo / "threads").glob("*/seat")})
    tip, blobs = main_tree(repo)
    cached = _MAIN_TEXTS.get(repo)
    if cached and cached[0] == tip:
        return cached[1], cached[2]
    texts, seats = {}, {}
    for path, blob in blobs.items():
        parts = path.split("/")
        if len(parts) != 3 or parts[2] not in {"README.md", "seat"}:
            continue
        if blob not in _TEXTS:
            _TEXTS[blob] = git(repo, "cat-file", "blob", blob, check=False).stdout
        if parts[2] == "README.md":
            texts[parts[1]] = _TEXTS[blob]
        elif body := seat_body(_TEXTS[blob]):
            seats[parts[1]] = body
    _MAIN_TEXTS[repo] = (tip, texts, seats)
    return texts, seats


def _done(text: str) -> list[dict]:
    """``## Done`` lines; a line naming a PR is that PR's receipt."""
    rows, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line == "## Done"
        elif inside and line.startswith("- "):
            item = line[2:].strip()
            url = _PR.search(item)
            words = item.partition(" — ")[2] or item
            rows.append({"kind": "pr", "ref": url.group(0), "line": words} if url else {"line": item})
    return rows


def _state(now: str) -> str | None:
    word = now.split(" ", 1)[0]
    word = "parked" if word in _PARKED else word
    word = "molted" if word == "reincarnated" else word
    return word if word in STATES else None


def _fuel_availability(row: dict) -> float | None:
    """How much fuel a row has left: its lowest gauge, or the key cap left; None when missing."""
    gauges = row.get("gauges") or []
    if gauges:
        lefts = [float(g["left_pct"]) for g in gauges
                 if isinstance(g.get("left_pct"), (int, float))]
        return min(lefts) if lefts else None
    if row.get("tank") == "key" and isinstance(row.get("spent_usd"), (int, float)):
        cap = row.get("cap_usd")
        if cap is None:
            return 100.0
        if cap <= 0:
            return 0.0
        return max(0.0, min(100.0, 100.0 * (1 - row["spent_usd"] / cap)))
    return None


def _fuel_order(row: dict):
    """Live readings first (most fuel first), the key row after the plan shells, then stale rows,
    then unmetered, error and no-reading rows.

    A stale row's old left_pct ranks nothing; the key row is paid money, so it
    follows the plan shells even when uncapped.
    """
    state = row.get("state")
    if state == "stale":
        return (2, 0.0, row["shell"])
    if state not in ("error", "unmetered") and row.get("tank") == "key":
        return (1, 0.0, row["shell"])
    left = _fuel_availability(row) if state not in ("error", "unmetered") else None
    return (3, 0.0, row["shell"]) if left is None else (0, -left, row["shell"])


def _fuel(home: Home, cores: dict[str, list[str]], floor: float, facts=None) -> list[dict]:
    """One row per shell the status line names, in name order.

    The status line pulls the seated shell forward; the board has no seat, so
    the order is the status line's with that pull left out. A collector error
    with no window is ``fails`` (or the known fault's own safe wording, such as
    grok's expired key), the same word the line uses, and the error text stays
    in the file. ``unmetered`` is that word with no error key, carrying the
    collector's reason for hover. A failed probe that kept its last good
    windows shows them as stale with their own read_at.
    """
    from . import tanks
    from .config import initiative_share, load_config
    from .tick_inputs import read_json
    from .usage import (FAILS, UNMETERED, _SHELL_NAME, _past_reset, collector_failed,
                        credit_reading, error_words, gauge_windows, known_unmetered,
                        on_credits, session_pace, session_pace_line, usage_files)
    config, now = load_config(home.root), time.time()
    found = []
    for path in usage_files(home):
        shell = path.name.removesuffix(".json")
        if not _SHELL_NAME.fullmatch(shell):
            continue
        valid, payload = read_json(path)
        if not valid:
            continue
        try:
            windows = gauge_windows(payload)
            credits = credit_reading(payload)
            known = {"credits": credits} if credits.get("available") is not None or set(credits) - {"available"} else {}
            failed = collector_failed(payload)
            if not windows:
                extra = {**known, **({"cores": cores[shell]} if cores.get(shell) else {})}
                if windows is not None and failed:
                    found.append({"shell": shell, "state": "error",
                                  "error": error_words(payload) or FAILS, "gauges": [], **extra})
                elif windows is not None and known_unmetered(payload):
                    row = {"shell": shell, "state": UNMETERED, "gauges": [], **extra}
                    reason = payload.get("reason")
                    if isinstance(reason, str) and reason.strip():
                        row["reason"] = reason
                    found.append(row)
                continue
            gauges = [{"window": w["name"], "left_pct": w["left_pct"],
                       **({"ai_credit_total": w["ai_credit_total"]} if "ai_credit_total" in w else {}),
                       **({"resets_at": _iso(w["resets_at"])} if w.get("resets_at") else {})}
                      for w in windows]
            pace = session_pace_line(session_pace(payload))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        state = ("stale" if failed or _past_reset(payload, now)
                 else "credits" if on_credits(home, shell, payload, config, now, facts=facts)
                 else "dry" if any(tanks.below_seat_floor(g, floor) for g in gauges) else "ok")
        share = initiative_share(home.root, shell)
        found.append({"shell": shell, "state": state, "gauges": gauges, **known,
                      **({"error": error_words(payload) or FAILS} if failed else {}),
                      **({"read_at": _iso(float(payload["at"]))} if payload.get("at") else {}),
                      **({"pace": pace} if pace else {}),
                      **({"initiative_share": share} if share != 100 else {}),
                      **({"cores": cores[shell]} if cores.get(shell) else {})})
    try:
        key = tanks.key_spend_row(home, "claude", config, now, facts=facts)
    except (OSError, ValueError, KeyError, TypeError):
        key = None
    if key is not None:
        cap = key.get("cap_usd")
        found.append({"shell": "key", "tank": "key",
                      "state": "dry" if cap is not None and key["spent_usd"] >= cap else "ok",
                      **key})
    found.sort(key=_fuel_order)
    return found


def _body(facts, fact) -> str:
    """A letter's text, restored lazily from the ledger when a compact view stripped it."""
    data = fact.data or {}
    if "body" in data:
        return str(data.get("body") or "")
    body_of = getattr(facts, "body_of", None)
    if body_of is not None:
        return str(body_of(fact) or "")
    return str(data.get("body") or "")


def _log_rows(accepted, writers, done_refs, wish_threads, body_of=None) -> list[dict]:
    # Hydrate only the rows this page shows: the last LOG past/failed letters and receipts.
    shown = [f for f in accepted if f.kind == "letter"
             or (f.kind == "wish.result" and f.data.get("delivered"))][-LOG:]
    rows = []
    for f in shown:
        d = f.data
        if f.kind == "letter":
            strand = f.by.removeprefix("strand:") if f.by.startswith("strand:") else None
            thread = writers.get(strand) if strand else None
            if thread is None:
                try:
                    thread = thread_of(d.get("to"))
                except ValueError:
                    pass
            body = str(body_of(f) or "") if body_of is not None else str(d.get("body") or "")
            ref = next((u for u in _PR.findall(body) if u in done_refs.get(thread, ())), None)
            kind = "notice" if is_notice(f) else "receipt" if ref else "letter"
            row = {"id": d.get("id") or f.id, "at": _iso(f.at), "from": d.get("from") or strand,
                   "to": d.get("to"), "thread": thread, "kind": kind, "head": body[:HEAD], "ref": ref}
        else:
            row = {"id": f.id, "at": _iso(f.at), "from": f.by.removeprefix("strand:"),
                   "thread": wish_threads.get(d.get("wish")), "kind": "receipt",
                   "head": str(d.get("line") or "")[:HEAD], "ref": d.get("ref")}
        rows.append({k: v for k, v in row.items() if v})
    return rows


def _bare(entry: dict) -> dict:
    return {k: v for k, v in entry.items() if v not in (None, "", [], {})}


def _wish_rows(told, facts) -> list[dict]:
    """Open wishes first, then by the newest result, else the wish itself."""
    from .ledger import kind_facts
    letter_rows = kind_facts(facts, "letter")
    letters = {str(f.data.get("id", f.id)): f for f in letter_rows}
    answers = {}
    for f in letter_rows:
        if f.data.get("wish") and f.data.get("verdict"):
            old = answers.get(f.data["wish"])
            if old is None or _when(f.at) >= _when(old.at):
                answers[f.data["wish"]] = f

    def last(wish):
        return max((_when(r["at"]) for r in wish.results), default=_when(wish.at))
    plans = wish_plans(told, facts)
    rows = []
    for w in sorted(told.values(), key=lambda w: (not w.open, -last(w).timestamp(), w.id))[:WISHES]:
        says = []
        for say in w.says:
            letter = letters.get(say.letter)
            if letter is None:
                continue
            text = say.text(_body(facts, letter))
            says.append(_bare({"id": say.letter, "from": letter.data.get("from"),
                               "at": _iso(letter.at), "head": text[:HEAD]}))
        says = _says(says)
        answer = answers.get(w.id)
        left, since, parked = plans[w.id]
        rows.append(_bare({
            "id": w.id, "thread": w.thread, "from": w.sender, "line": w.line, "state": w.state,
            "origin": w.origin, "at": _iso(w.at), "says": says, "reading": w.reading, "rec": w.rec,
            # What the loom watches for this park, while it stands.
            "wait": _bare({"on": parked["wait"].get("on"), "since": _iso(parked["at"]),
                           "until": parked["wait"].get("until")}) if parked is not None else None,
            "results": _newest([_bare({"kind": r.get("kind"), "ref": r.get("ref"), "line": r.get("line"),
                                       "delivered": bool(r.get("delivered")), "at": _iso(r["at"]),
                                       "not_yet": r.get("not_yet")})
                                for r in w.results], RESULTS),
            "left": _bare({"steps": left["steps"][:STEPS], "gen": left["gen"], "by": left["by"],
                           "at": _iso(left["at"])}) if left else None,
            "steered": [i for letters in since for i in letters],
            # The person's requirements: total, met, open and proposed counts for the x/y bar, then the rows.
            "needs": _needs(w),
            "verdict": _bare({"as": w.verdict["as"], "evidence": w.verdict.get("evidence"),
                              "at": _iso(w.verdict["at"])}) if w.verdict else None,
            "answer": {"verdict": answer.data["verdict"], "at": _iso(answer.at),
                       "head": _body(facts, answer)[:HEAD]}
            if answer is not None and _when(answer.at) > _when(w.at) else None}))
    return rows


_ACCEPTED = threading.local()


def accepted_by_kind(facts, state):
    """Index the fold's accepted stream, including its synthetic letters.

    A ledger view's reducer appends to this list and replaces it on replay.
    The board and publisher keep independent indexes on their own threads.
    """
    from .ledger import LedgerView

    rows = state.accepted
    prior = getattr(_ACCEPTED, "index", None) if isinstance(facts, LedgerView) else None
    if prior is not None and prior[0] is rows:
        _, offset, indexed = prior
    else:
        offset, indexed = 0, {}
    end = len(rows)
    for fact in rows[offset:end]:
        indexed.setdefault(fact.kind, []).append(fact)
    if isinstance(facts, LedgerView):
        _ACCEPTED.index = (rows, end, indexed)
    return indexed


class View:
    """The projections every section reads, each read once per assemble."""

    @stage_counted("view")
    def __init__(self, home: Home, facts: list, config, told: dict | None = None, full: bool = False):
        from .lifecycle import main_snapshot
        from .receipts import receipts
        from .selfrepo import forge_threads
        from .threads import _table_inputs, thread_table
        from .wishes import told as told_wishes, waits_on
        self.home, self.facts, self.config, self.full = home, facts, config, full
        self.table = [row for row in thread_table(home, facts) if row["thread"] != "operator"]
        self.main = main_snapshot(home)
        self.activity = cached_projection(facts, "thread-table", repr(self.main),
                                          lambda rows: _table_inputs(rows, self.main))[4]
        self.state = fold(facts)
        self.accepted = accepted_by_kind(facts, self.state)
        self.writers = sender_threads(facts)
        self.texts, self.seats = _thread_texts(home)
        self.forge = forge_threads(home.root / "self")
        self.held = {strand: thread for thread, (strand, _gen) in self.state.holder.items()}
        self.ends = {f.data["strand"]: f.data["cause"]
                     for f in self.accepted.get("attempt.ended", ())}
        self.leases, cores = {}, {}
        from .ledger import kind_facts
        # Outside the fold's accepted rows: written by the jack, read only here (seatmodel.py).
        self.models = {(f.data.get("strand"), f.data.get("gen")): f for f in kind_facts(facts, "seat.model")}
        self.lease_order = []
        for f in self.accepted.get("lease", ()):
            if f.data.get("shell"):
                self.lease_order.append(f)
                self.leases.setdefault(f.data["thread"], {})[f.data["strand"]] = f
                if f.data.get("core"):
                    cores.setdefault(f.data["shell"], set()).add(f.data["core"])
        self.cores = {shell: sorted(c) for shell, c in cores.items()}
        from .adapters import unproven_cores
        bad = unproven_cores((*self.accepted.get("lease", ()), *self.accepted.get("attempt.ended", ())))
        if bad:
            self.cores = {shell: [core for core in values if (shell, core) not in bad]
                          for shell, values in self.cores.items()}
            self.cores = {shell: values for shell, values in self.cores.items() if values}
        # The ledger view's own wish projection, the one every boundary reads: a
        # second derivation here was a full replay at every assemble, without
        # leases or loom.started, so its answers and deliveries could differ.
        self.told = told if told is not None else told_wishes(facts)
        # The full board's wishes are materialized. Group them once so a
        # thread's plan only examines wishes that could belong to it.
        self.wishes_by_thread = None
        if not hasattr(self.told, "iter_rows"):
            self.wishes_by_thread = {}
            for ident, wish in self.told.items():
                self.wishes_by_thread.setdefault(wish.thread, {})[ident] = wish
        self.shipped = receipts(facts, home.install_id())
        # An open ask is the person's turn unless it waits on a thread that has not asked onward.
        self.waits: dict[str, list[str]] = {}
        for ident, head in sorted(waits_on(self.told, self.main).items()):
            self.waits.setdefault(self.told[ident].thread, []).append(head)
        self.asked = {t for t, hs in self.waits.items() if any(not h.startswith("thread:") for h in hs)}


def _turn(v: View, row: dict) -> str:
    from .lifecycle import CLOSED
    thread, now, owed_by = row["thread"], _state(row["now"]), row["owed-by"]
    if v.main.get(thread, {}).get("status") in CLOSED:
        return "none"
    if "operator" in owed_by.split(", ") or thread in v.asked:
        return "yours"
    if now in {"parked", "failed"}:
        return "blocked"
    if row["owed"] or now == "working" or any(
            owed_by.startswith(w) for w in ("body:", "loom:", "opener:")):
        return "mine"
    return "none"


def thread(v: View, row: dict) -> dict:
    from .threads import opened_for
    thread = row["thread"]
    data = v.main.get(thread, {})
    now = _state(row["now"])
    turn = _turn(v, row)
    blocked_on = row["restart"] if turn == "blocked" else None
    from .loom import CLAUDE_LOGIN, _auth_block, _subscription_name
    if turn != "none" and now != "working" and _auth_block(v.facts, thread, v.home.install_id()):
        turn, blocked_on = "blocked", CLAUDE_LOGIN
    elif now == "parked" and (holder := v.state.holder.get(thread)):
        park = v.state.bodies.get(holder[0])
        if park and park.kind == "body.parked" and park.data.get("window"):
            lease = v.leases.get(thread, {}).get(holder[0])
            if lease:
                name = _subscription_name(lease.data["shell"])
                reset = datetime.fromtimestamp(park.data["until"]).astimezone()
                blocked_on = f"{name}'s {park.data['window']} limit is reached until about {reset:%H:%M}."
    strands = []
    from .tanks import _lease_on_key
    for strand, lease in v.leases.get(thread, {}).items():
        word = now if v.held.get(strand) == thread else _state(v.ends.get(strand, ""))
        body = body_label(lease.data["shell"], lease.data.get("core") or "")
        if _lease_on_key(lease.data):
            body += " on API credits"
        strands.append({"id": strand, "body": body,
                        **({"state": word} if word else {}), "since": _iso(lease.at)})
    if not v.full and len(strands) > STRANDS:
        keep = set(range(len(strands) - STRANDS, len(strands)))
        keep.update(i for i, s in enumerate(strands) if s.get("state") in _LIVE_STRAND)
        strands = [s for i, s in enumerate(strands) if i in keep]
    last = v.activity.get(thread)
    told = v.told
    opened_for_rows = [{"wish": ident, **({"line": told[ident].line, "state": told[ident].state}
                                          if ident in told else {})}
                       for ident in opened_for(data)]
    receipts_rows = [{k: val for k, val in {
        "repo": r.repo, "number": r.number, "url": r.url, "head": r.head,
        "state": r.state(), "merge_commit": r.merge_commit, "load": r.load()}.items()
        if val not in (None, "")} for r in v.shipped.get(thread, ())]
    done_rows = _done(v.texts.get(thread, ""))
    if not v.full:
        opened_for_rows, receipts_rows, done_rows = (
            _newest(opened_for_rows, OPENED_FOR), _newest(receipts_rows, RECEIPTS), _newest(done_rows, DONE))
    plan_wishes = told if v.wishes_by_thread is None else v.wishes_by_thread.get(thread, {})
    entry = {"id": thread, "title": _SENTENCE.split(data.get("headline", ""), 1)[0],
             "status": data.get("status"), "turn": turn, "rest": row.get("rest"),
             "seat": v.seats.get(thread),
             "blocked_on": blocked_on,
             "opened_by": data.get("opened-by"),
             "waits_on": v.waits.get(thread),
             "opened_for": opened_for_rows,
             "plan": progress(plan_wishes, thread), "strands": strands,
             "receipts": receipts_rows,
             "done": done_rows, "owed": row["owed"],
             "last_at": _iso(last) if last else None,
             "url": f"{v.forge}/{thread}" if v.forge else None}
    return {k: val for k, val in entry.items() if val not in (None, "", [])}


# Letters on the resident row. More than this, and the row grows without a bound.
SEAT_LETTERS = 5


def _person_letter(sender: str) -> bool:
    return sender.startswith(("person:", "p-", "stranger:"))


def _seat_strand(v: View, thread: str, seated: bool) -> str | None:
    held = v.state.holder.get(thread)
    if seated and held:
        return held[0]
    leases = v.leases.get(thread, {})
    if not leases:
        return held[0] if held else None
    return max(leases, key=lambda strand: leases[strand].at)


def _seat_letters(v: View, strand: str | None) -> tuple[list[dict], int]:
    """Person letters this strand was shown, since its last reply, newest five."""
    if not strand:
        return [], 0
    shown_at: dict[str, str] = {}
    for fact in v.accepted.get("shown", ()):
        if fact.data.get("strand") != strand:
            continue
        for ident in fact.data.get("ids") or []:
            shown_at.setdefault(str(ident), fact.at)
    letters = {str(fact.data.get("id") or fact.id): fact
               for fact in v.accepted.get("letter", ())}
    reply_at = ""
    for fact in letters.values():
        if fact.by != f"strand:{strand}":
            continue
        data = fact.data
        if data.get("re") or str(data.get("to") or "").startswith("channel:"):
            if fact.at > reply_at:
                reply_at = fact.at
    filed: dict[str, object] = {}
    for wish in v.told.values():
        for say in wish.says:
            filed.setdefault(say.letter, wish)
    chatter: set[str] = set()
    for kind in ("letter", "note"):
        for fact in v.accepted.get(kind, ()):
            chatter.update(map(str, fact.data.get("chatter") or ()))
    rows = []
    for ident, shown in shown_at.items():
        fact = letters.get(ident)
        if fact is None or not _person_letter(str(fact.data.get("from") or "")):
            continue
        if reply_at and shown <= reply_at:
            continue
        rows.append((shown, ident))
    rows.sort(reverse=True)
    more = max(0, len(rows) - SEAT_LETTERS)
    out = []
    for _shown, ident in rows[:SEAT_LETTERS]:
        wish = filed.get(ident)
        if wish is not None:
            out.append({"id": ident, "filed": "wish", "wish": wish.id, "state": wish.state})
        elif ident in chatter:
            out.append({"id": ident, "filed": "chatter"})
        else:
            out.append({"id": ident, "filed": "open"})
    return out, more


def _wake_line(v: View, thread: str, row: dict, seated: bool, strand: str | None,
               word: str | None = None) -> str | None:
    """What the row says will happen next. The next-message line only when nothing else will wake it.

    A working seat has no clause: the inbox always has a park, and that park is not what the seat is doing.
    Holding keeps its reasons.
    """
    if word == "working":
        return None
    from .timers import parse_instant
    owed_by = str(row.get("owed-by") or "")
    person_owed = bool(row.get("owed")) and ("person" in owed_by or owed_by.startswith("operator"))
    reasons = []
    body = v.state.bodies.get(strand) if strand else None
    if body is not None and body.kind == "body.parked":
        until = body.data.get("until")
        window = body.data.get("window") or "a window"
        when = _iso(until) if isinstance(until, (int, float)) and not isinstance(until, bool) and until else ""
        reasons.append(f"a park on {window}" + (f" until {when}" if when else ""))
    now = datetime.now(timezone.utc)
    soon = None
    for fact in v.accepted.get("letter", ()):
        if fact.data.get("to") != f"thread:{thread}" or fact.id in v.state.handled:
            continue
        at = parse_instant(fact.data.get("at"))
        if at is not None and at > now and (soon is None or at < soon):
            soon = at
    if soon is not None:
        reasons.append(f"a timed letter at {soon:%Y-%m-%d %H:%MZ}")
    if row.get("waits"):
        reasons.append(str(row["waits"]))
    if person_owed:
        reasons.append("a letter from you still owed")
    if seated and person_owed and len(reasons) == 1:
        return "waiting on you"
    if not reasons:
        return None if seated else "starts on your next message"
    if seated:
        return "waiting on " + ", and ".join(reasons)
    return "wakes on " + ", and ".join(reasons)


def _moved_line(v: View, thread: str, strand: str, since) -> str | None:
    """The line of the person's wish this seat touched last since its lease began.

    A left, a pick, a park or other read, or a result, each stamped by this strand and already
    recorded with its time on the wish; the newest wins. None when the seat has moved nothing."""
    me, best, line = f"strand:{strand}", _instant(since), None
    for wish in v.told.values():
        if wish.thread != thread or wish.sender != "person" or not wish.open:
            continue
        marks = [m["at"] for m in wish.lefts if m.get("by") == me]
        marks += [wish.pick["at"]] if wish.pick and wish.pick.get("by") == me else []
        marks += [r["at"] for r in (*wish.reads, *wish.results) if r.get("writer") == me]
        for at in marks:
            if _instant(at) >= best:
                best, line = _instant(at), wish.line
    return line


def _starting_words(v: View, shell: str, core: str, tank: str) -> str:
    """``starting claude/opus on the key, the plan is at 3%``: who starts, on which tank, why."""
    label = body_label(shell, core)
    row = next((r for r in _fuel(v.home, v.cores, v.config.hold_floor_pct) if r["shell"] == shell), None)
    gauges = [g for g in (row or {}).get("gauges") or [] if isinstance(g.get("left_pct"), (int, float))]
    if tank == "key":
        low = min((g["left_pct"] for g in gauges), default=None)
        detail = f"the plan is at {low:g}%" if low is not None else ((row or {}).get("error") or "fuel unknown")
        return f"starting {label} on the key, {detail}"
    if tank == "native":
        return f"starting {label} on native credits"
    detail = (", ".join(f"{g.get('window') or 'fuel'} {g['left_pct']:g}% left" for g in gauges)
              or (row or {}).get("error") or "fuel unknown")
    return f"starting {label} on the plan, {detail}"


def presence(v: View) -> dict | None:
    """The inbox seat, working or empty.

    An empty seat is still a presence, so the board can say the sentence.
    ``now`` is the wish line the seat moved last since it was seated (``doing`` "moved"), else the
    plan's next wish line from ``progress`` (``doing`` "plan"), not live activity.
    A left step, when the seat wrote one, is the last thing it said it would do.
    """
    thread = v.home.main_thread()
    row = next((item for item in v.table if item["thread"] == thread), None)
    if row is None:
        return None
    word = _state(row["now"])
    seated = word in {"working", "holding"} and thread in v.state.holder
    strand = _seat_strand(v, thread, seated)
    lease = v.leases.get(thread, {}).get(strand) if strand else None
    shell = (lease.data.get("shell") if lease else None) or ""
    core = (lease.data.get("core") or "") if lease else ""
    label = body_label(shell, core) if shell else None
    if seated and lease is not None:
        since = _iso(lease.at)
    else:
        end = v.state.ends.get(thread)
        body = v.state.bodies.get(strand) if strand else None
        since = _iso(end.at) if end is not None else _iso(body.at) if body is not None else None
    plan = progress(v.told, thread) or {}
    moved = _moved_line(v, thread, strand, lease.at) if seated and strand and lease is not None else None
    now_line = moved or plan.get("next")
    step = None
    if now_line:
        match = next((wish for wish in v.told.values()
                      if wish.thread == thread and wish.sender == "person"
                      and wish.line == now_line and wish.left and wish.left.get("steps")), None)
        if match is not None:
            step = match.left["steps"][0]
    letters, more = _seat_letters(v, strand)
    from .seatmodel import seat as seat_model
    model = seat_model(v.models, v.lease_order, strand, lease) if seated else {}
    entry = {
        "strand": strand, "thread": thread,
        "state": word if seated else "empty",
        "since": since, "now": now_line, "doing": ("moved" if moved else "plan") if now_line else None,
        "step": step, "owed": row["owed"],
        "body": label if seated else None,
        "last_body": None if seated else label,
        "shell": shell or None,
        **model,
        "letters": letters, "letters_more": more or None,
        "wait": _wake_line(v, thread, row, seated, strand, word),
    }
    if not seated:
        # A wake word recorded since the last lease, with the new body not leased
        # yet: the seat is starting it, not resting. Who, on which tank and why.
        from .loom import _wake_selection_full
        woken = _wake_selection_full(v.facts, thread)
        if woken:
            w_shell, w_core, w_source, w_tank = woken
            w_tank = w_tank or ("key" if w_source == "API credits" else "")
            entry.update(state="starting", body=body_label(w_shell, w_core, w_tank), shell=w_shell,
                         last_body=None, starting=_starting_words(v, w_shell, w_core, w_tank))
    return {k: val for k, val in entry.items() if val not in (None, "", [], {})}


def fuel(v: View) -> list[dict]:
    return _fuel(v.home, v.cores, v.config.hold_floor_pct, getattr(v, "facts", None))


def bodies(v: View) -> dict:
    from .adapters import home_body_menu
    # A broken preferences file still falls back to the config's body.
    from .loom import WAKE_VERBS
    menu = home_body_menu(v.home, v.cores, fallback=v.config.body, facts=getattr(v, "facts", None), include_unavailable=True)
    return {**menu, "commands": ["/" + verb for verb in WAKE_VERBS]}

def log(v: View) -> list[dict]:
    done_refs = {row["thread"]: {d["ref"] for d in _done(v.texts.get(row["thread"], "")) if "ref" in d}
                 for row in v.table}
    return _log_rows(v.state.accepted, v.writers, done_refs, {w.id: w.thread for w in v.told.values()},
                     lambda f: _body(v.facts, f))


def _raise(step, fn, *args):
    fn(*args)


def _thread_rows(v: View) -> list[dict]:
    """Every thread, but only the newest ``SETTLED`` settled ones unless ``full`` (parts keep all)."""
    from .lifecycle import CLOSED
    rows = [thread(v, row) for row in v.table]
    if v.full:
        return rows
    closed = sorted((row for row in rows if row.get("status") in CLOSED),
                    key=lambda row: row.get("last_at") or "", reverse=True)[:SETTLED]
    kept = {row["id"] for row in closed}
    return [row for row in rows if row.get("status") not in CLOSED or row["id"] in kept]


@stage_counted("assemble")
def assemble(home: Home, facts: list, config, guard=_raise, told: dict | None = None,
             skip: tuple[str, ...] = (), full: bool = False) -> dict:
    """The snapshot document, ``at`` included; pure reads of what is held.

    ``skip`` names sections a caller would drop: they are not built. Each section runs through ``guard`` as ``publisher.<section>``: the loop's
    guard leaves a section that raises out of this document and keeps its streak.
    ``full`` keeps every thread and history for the board's parts push, whose gzip bodies take up
    to 4 MB decoded; the snapshot itself stays bounded under the cloud's 1 MB cap.
    """
    v = View(home, facts, config, told, full)
    sections = {"presence": presence, "fuel": fuel, "bodies": bodies,
                "threads": _thread_rows,
                "log": log, "wishes": lambda v: _wish_rows(v.told, v.facts)}
    doc = {"v": 1, "at": _iso(time.time())}
    for name, section in sections.items():
        if name in skip:
            continue
        with stage(name):
            guard(f"publisher.{name}", lambda name=name, section=section: doc.__setitem__(name, section(v)))
    return {k: val for k, val in doc.items() if val not in (None, [], {})}


@stage_counted("hash")
def digest(doc: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in doc.items() if k != "at"},
                                     sort_keys=True).encode()).hexdigest()


class Publisher:
    """Assemble every few seconds; PUT on a settled change, else once a minute.

    Build and PUT each have one worker slot. The tick consumes completed builds
    and records section health. Each failed section is omitted from its document,
    and each failed PUT is reported on the tick until the next successful PUT.
    """

    def __init__(self, home: Home, log, guard=_raise):
        self.home, self.log, self.guard = home, log, guard
        self.doc = self.sum = self.sent = None
        self.assembled = self.changed = self.attempted = None
        from .ledger import LedgerReader

        self.inputs, self.full = None, 0.0
        self.reader = LedgerReader()
        self.states, self.projections = {}, {}
        self.builder: threading.Thread | None = None
        self.built = None
        self.worker: threading.Thread | None = None
        self.failing: tuple[Exception, object] | None = None

    def step(self, config) -> None:
        from .gates import state_dir
        gate = state_dir(self.home.root, config)
        if gate is None:
            return
        now = clock()
        if self.builder is not None and not self.builder.is_alive():
            self.builder.join()
            self.builder = None
            result, sections, error = self.built
            self.built = None

            def check(exc):
                if exc is not None:
                    raise exc

            # Health belongs to the tick. The worker only records the section outcomes.
            for name, exc in sections:
                self.guard(name, lambda exc=exc: check(exc))
            check(error)
            if result is not None:
                doc, checksum = result
                if checksum != self.sum:
                    self.doc, self.sum, self.changed = doc, checksum, now
        if self.builder is None and (self.assembled is None or now - self.assembled >= ASSEMBLE_EVERY):
            self.assembled = now
            self.builder = threading.Thread(target=self._build, args=(config, now),
                                            name="loom-snapshot-build", daemon=True)
            self.builder.start()
        self._after(gate, now)

    @partitioned("pubcpu", ("read", "view", "assemble", "presence", "fuel", "bodies", "threads",
                             "log", "wishes", "hash", "git", "subprocess"))
    def _build(self, config, now) -> None:
        from .lifecycle import main_tip
        from .selfrepo import SelfError
        from .checkpoint import LockContended
        from .routerviews import retained_shared

        sections = []

        def guard(name, fn):
            try:
                fn()
            except Exception as exc:
                sections.append((name, exc))
            else:
                sections.append((name, None))

        result, error = None, None
        try:
            with stage("read"):
                # The builder owns its views so the tick can advance its own independently.
                facts = retained_shared(self.home, states=self.states)
                if facts is None:
                    facts = self.reader.refresh(self.home)
            try:
                tip = main_tip(self.home.root / "self")
            except (SelfError, OSError):
                tip = None
            inputs = (facts, facts.semantic_revision, tip, config)
            if inputs != self.inputs or now - self.full >= REASSEMBLE:
                with projection_cache(self.projections):
                    doc = assemble(self.home, facts, config, guard)
                result = doc, digest(doc)
                self.inputs, self.full = inputs, now
        except LockContended:
            pass  # retry on the next assembly interval
        except Exception as exc:
            error = exc
        finally:
            self.built = result, sections, error

    @stage_counted("dispatch")
    def _after(self, gate: Path, now) -> None:
        if self.doc is not None and not (self.worker and self.worker.is_alive()):
            self._push(gate, now)
        if self.failing is not None:
            raise self.failing[0].with_traceback(self.failing[1])

    def _push(self, gate: Path, now) -> None:
        settled = self.sum != self.sent and now - self.changed >= DEBOUNCE
        if self.attempted is None or settled or now - self.attempted >= IDLE:
            self.attempted, self.sent = now, self.sum
            doc = dict(self.doc, at=_iso(time.time()))
            self.worker = threading.Thread(target=self._put, args=(gate, doc),
                                           name="loom-snapshot", daemon=True)
            self.worker.start()

    def _put(self, state_dir: Path, doc: dict) -> None:
        from brr.gates import cloud
        try:
            state = cloud._load_state_from_dir(state_dir)
            if not state.get("brnrd_url") or not state.get("token"):
                raise RuntimeError("cloud state has no URL or token")
            cloud._request(state["brnrd_url"], "PUT", "/v1/daemons/loom", token=state["token"],
                           json=doc, retry=False)
            self.failing = None
        except Exception as exc:
            from .gates import as_loom
            exc = as_loom(exc)
            # Withheld is the board's condition, said once by the parts pusher (board.BoardWithheld); this push
            # keeps its idle pace and raises nothing, so one missing yes is not a second degraded step.
            # The home gate's refusal is the parts pusher's to tell too (board.Pusher._tell_refused): quiet here.
            self.failing = None if withheld(exc) or isinstance(exc, cloud.HomeSubscriptionNeeded) \
                else (exc, exc.__traceback__)
