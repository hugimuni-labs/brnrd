"""The board: one view model, computed in the loom, shipped in parts (self threads/web-main design §D1, §D2, §D7).

``compute`` derives every part from what the loom already holds: ``index`` (threads with their board
state, calls and steps, wishes, presence, fuel, every other part's hash, and ``beads_delta`` when
the beads part moved), one ``thread/<id>`` per thread (its newest letters, its strands' tool tape,
and ``chain``: each wish's ancestors up to its root plus the person letters among them) and
``beads`` (each item's parent and a label, so a client walks chains itself). ``GET /v1/loom/beads?since=<hash>``
returns the delta from that hash when the loopback still holds it, else the whole part. ``Parts``
recomputes them on its own thread whenever the ledger or a room's trace moves; ``serve`` is the
loopback shell over it on 127.0.0.1 (config ``board_port``), which also serves the SvelteKit build,
so the board needs no cloud hop and no dev server.
The same parts are PUT to the cloud when a gate is configured. The index carries the last beads
delta so a cloud reader patches without a second 1 MB GET.
"""

from __future__ import annotations

import functools
import gzip
import hashlib
import html as html_text
from collections import Counter
from datetime import datetime, timezone
import json
import mimetypes
import os
import re
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .dispositions import letter_index, triaged
from .config import read_array
from .connector import instances
from .ledger import kind_facts
from .home import Home, atomic_write, channel_parts, is_channel, mint, thread_of
from .port import _front
from .lifecycle import CLOSED, main_snapshot
from .person_names import names as person_names
from .project import cached_projection, fold, is_notice, projection_cache, sender_threads
from .snapshot import _iso, accepted_by_kind, assemble
from .wishes import EXPIRES, WISH_KINDS, Say, _person, receipt, told as told_of, waits_on, wishes
from . import tooltrace
from .tally import counted, laps, probe
from .views import EPOCH, VERSION as VIEW_VERSION, VIEWS, counts as view_counts, problems as view_problems
from brr import emotes
from brr.marks import word as mark_word

TICK = 0.25  # seconds between stats of the ledger and the rooms; a still home costs a few stats
# A repeat of the same verdict on the same wish within this many seconds is the same letter (10099: a slow
# agree pressed three times landed three); the cloud's intake folds by the same window.
VERDICT_REPEAT_S = 600
TAPE = 1.0  # a tape alone moves the board at most once per this: its tool calls coalesce, nothing else recomputes
TOOLS = 120  # tool lines kept per strand
LETTERS = 200  # letters per thread part; older ones by ?before=
# What a push stores. GET serves LETTERS and pages only the stored rows, so this is the history brnrd.dev can reach.
PUSH_HISTORY = 500  # newest letters, and the same cap on each strand's tape
PARTS_CAP = 4_000_000  # raw gzip body; the server refuses a larger one before gunzip
LABEL = 80  # characters of a bead's label
PLAN_CAP = 2048  # the inbox README's own rule for its Plan; the loom enforces no cap
UPLOAD_MAX = 10 << 20  # one file, the cloud's cap too (telegram_media_max_mb): one limit on both boards
UPLOADS_HELD = 64 << 20  # every file put and not yet sent
BEAD_DELTAS = 8  # previous beads hashes a ?since= GET can still patch from
CITE_CAP = 20  # newest letter ids that name topics/<id>, any thread
TOPIC_QUOTE = 200  # characters of the newest entry, for unfold
TOPIC_CITE = re.compile(r"topics/([a-z0-9-]+)")


def _person_side(sender: str) -> bool:
    return sender.startswith(("person:", "p-", "stranger:"))


def _say(raw) -> tuple:
    """``(letter, offset, size, quote)``, whichever shape the loom holds a say in."""
    say = Say.read(raw)
    return say.letter, say.offset, say.size, say.quote



_READMES: dict[Path, tuple[tuple, tuple[list[dict], int | None]]] = {}
_TOPICS: dict[Path, tuple[tuple, str]] = {}


def _plan(self_root: Path, thread: str) -> tuple[list[dict], int | None]:
    """Reuse the parsed plan until the README changes on disk."""
    path = self_root / "threads" / thread / "README.md"
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        held = _READMES.get(path)
        if held is None or held[0] != stamp:
            held = _READMES[path] = (stamp, _parse_steps(path.read_text(), thread))
    except OSError:
        return [], None
    return held[1]


def _topic_text(path: Path) -> str:
    """A topic page, re-read only when its stat moved."""
    st = path.stat()
    stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
    held = _TOPICS.get(path)
    if held is None or held[0] != stamp:
        held = _TOPICS[path] = (stamp, path.read_text())
    return held[1]


def topic_newest(text: str) -> tuple[str, str]:
    """A topic page's newest ``### YYYY-MM-DD · title`` entry as (date, title), its
    links dropped; the first listed wins a tie. ``("", "")`` without a dated entry.

    Copied from the seed wake (``core/loom/wake``); ``test_topic_newest_matches_the_seed_wake``
    parses one page through both and asserts equal.
    """
    best = ("", "")
    for line in text.splitlines():
        if not line.startswith("### "):
            continue
        date, sep, rest = line[4:].partition(" · ")
        if not (sep and len(date) == 10 and date[4] == date[7] == "-"
                and date.replace("-", "").isdigit()):
            continue
        title = rest.split(" · [", 1)[0].strip()
        if title and date > best[0]:
            best = (date, title)
    return best


def topics_of(self_root: Path, letters: list) -> list[dict]:
    """The topics part: one row per page, newest-entry first. Cites are the newest ``CITE_CAP`` letters
    whose body names ``topics/<id>``, any thread.
    """
    folder = self_root / "topics"
    if not folder.is_dir():
        return []
    cites: dict[str, list[str]] = {}
    for row in letters:
        for slug in dict.fromkeys(TOPIC_CITE.findall(str(row.get("body") or ""))):
            cites.setdefault(slug, []).append(row["id"])
    out = []
    for page in sorted(folder.glob("*.md")):
        if page.name == "README.md":
            continue
        try:
            text = _topic_text(page)
        except OSError:
            continue
        slug = page.stem
        title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), slug)
        at, line = topic_newest(text)
        entries = sum(1 for ln in text.splitlines() if ln.startswith("### "))
        quote = ""
        if at:
            lines = text.splitlines()
            for i, ln in enumerate(lines):
                if ln.startswith("### ") and ln[4:].startswith(at):
                    block = []
                    for rest in lines[i + 1:]:
                        if rest.startswith("### "):
                            break
                        block.append(rest)
                    quote = " ".join(" ".join(block).split())[:TOPIC_QUOTE]
                    break
        ids = cites.get(slug, [])[-CITE_CAP:]
        ids.reverse()
        row = {"id": slug, "title": title, "at": at, "line": line[:LABEL], "entries": entries,
               "cites": ids, "quote": quote}
        out.append({k: v for k, v in row.items() if v not in (None, "", [], 0)})
    out.sort(key=lambda r: (-int((r.get("at") or "0").replace("-", "") or 0), r["id"]))
    return out


def plan_bytes(self_root: Path, thread: str) -> int | None:
    """Bytes of a thread's ``## Plan`` section, the part of its README every wake carries."""
    return _plan(self_root, thread)[1]


STEP_RE = re.compile(r"\s·\s*re:\s*(.*)$")


def steps_of(self_root: Path, thread: str) -> list[dict]:
    """A thread's steps (6lozd): the top-level rows of its ``## Plan``, each with the wishes its ``· re:`` tail cites.
    A row is done as the loom's ``receipt`` reads it: a PR or a sha, or an ``[x]`` box; a file link alone is a mention."""
    rows, _ = _plan(self_root, thread)
    return [dict(row, wishes=list(row["wishes"])) for row in rows]


def _parse_steps(text: str, thread: str) -> tuple[list[dict], int | None]:
    found = re.search(r"^## Plan\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    plan = found.group(1) if found else ""
    out = []
    for row in re.findall(r"^- (.+)$", plan, re.M):
        open_box = row.startswith("[ ]")  # one-progress: an open box is never a receipt, whatever it mentions
        box = False if open_box else (True if re.match(r"^\[[xX]\]", row) else None)
        row = re.sub(r"^\[[ xX]\]\s*", "", row)
        tail = STEP_RE.search(row)
        cites = re.split(r",\s*", tail.group(1).strip()) if tail else []
        body = row[:tail.start()] if tail else row
        got = None if open_box else receipt(thread, body, box)
        rc = got[1] if got else None
        out.append({"text": body.strip(), "wishes": [c for c in cites if c.startswith("w-")], "receipt": rc})
    return out, len(plan.encode()) if found else None


def asked_in(facts) -> dict[str, str]:
    """The letter each ask was asked in: the first letter of the resident's to a person's channel that links it
    (``send --for``, or ``ask`` mailing a person), so the card can show the question in the words around it. A
    letter to a thread that links an ask (the loom's reopened or handed-back notice) was not where it was asked."""
    return cached_projection(facts, "board-asked-in", (), _asked_in, kinds=("letter",))


def _asked_in(letters):
    from .raises import _links, is_channel
    first: dict[str, str] = {}
    for f in letters:
        d = f.data or {}
        if (f.kind == "letter" and not _person_side(str(d.get("from", "")))
                and is_channel(str(d.get("to", "")))):
            for ident in _links(d):
                first.setdefault(ident, str(d.get("id") or f.id))
    return first


def verdict_letters(facts) -> tuple[dict, dict]:
    """``(raised, said)``: when each wish was last raised (its last ``wish`` fact), and the person's latest verdict
    letter per wish (a person letter carrying ``wish`` and ``verdict`` agree|correct), both read from the ledger."""
    return cached_projection(facts, "board-verdict-letters", (), _verdict_letters, kinds=("wish", "letter"))


def _verdict_letters(rows):
    raised, said = {}, {}
    for f in rows:
        d = f.data or {}
        if f.kind == "wish":
            raised[d.get("wish")] = f.at
        elif (f.kind == "letter" and d.get("wish") and d.get("verdict") in {"agree", "correct"}
              and _person_side(str(d.get("from", "")))):
            said[(str(d["wish"]), d.get("delivery_id"))] = {"verdict": d["verdict"], "letter": str(d.get("id") or f.id), "at": f.at}
    return raised, said


MEANWHILE = 3


def meanwhile_of(parent, told: dict, held: set, limit: int = MEANWHILE) -> list[dict]:
    """What keeps moving while an ask on ``parent`` waits: open wishes of the person under the same goal
    (or, with no goal, on the same thread) that no person's answer holds up, most recently moved first."""
    def kin(w):
        return w.goal == parent.goal if parent.goal else w.thread == parent.thread
    free = [w for w in told.values() if w.id != parent.id and w.sender == "person" and w.open
            and w.state != "delivered" and w.id not in held and kin(w)]
    free.sort(key=lambda w: w.at, reverse=True)
    return [{"wish": w.id, "line": w.line, "state": w.state} for w in free[:limit]]


def calls_of(threads: list[dict], told: dict, facts=()) -> dict[str, list[dict]]:
    """Each thread's calls: the one action each wish waiting on the person names (your-call.md, 4uwjt agreed in 4886).

    ask (red): an open ask whose wait reaches a person (waits_on, the loom's own rule); its line is
    the question. verdict: a delivered or expired wish with no verdict, on the open thread opened for it,
    else the open thread it was said on, else the inbox; its last delivered result is the link.
    Either is ``closed`` once the person's verdict letter for the wish lands after it was raised (your-call.md, 4907):
    the card collapses, and the loom's own verdict stays the resident's to stamp.
    """
    from .queues import held_move

    raised, said = verdict_letters(facts)
    letters = asked_in(facts)
    main = {t["id"]: {"opened-by": t.get("opened_by"), "status": t.get("status")} for t in threads}
    live = {t["id"] for t in threads if t.get("status") not in CLOSED}
    opened = {}
    for t in threads:
        for o in t.get("opened_for") or []:
            opened.setdefault(o["wish"], t["id"])
    calls: dict[str, list[dict]] = {}
    waits = waits_on(told, main)
    # Wishes a person's answer holds up; everything else under the same goal or thread still moves.
    held = {told[i].parent for i, head in waits.items() if not head.startswith("thread:") and told[i].parent}
    for ident, head in waits.items():
        w = told[ident]
        if not head.startswith("thread:") and w.state != "delivered":
            call = {"kind": "ask", "wish": ident, "line": w.line, "waits": head, "actionable": True,
                    "at": _iso(raised.get(ident, w.at)), "raised": raised.get(ident, w.at)}
            if w.ask_type:
                call.update(ask_type=w.ask_type, steps=w.steps, rec=w.rec, presentation=w.presentation)
            # How the person answers (board-lens rule 3): named replies are buttons, a press is one button, anything
            # else is a reply to the letter the ask was asked in.
            if w.answered_by != "reply":
                call["answered_by"] = w.answered_by
            if w.choices:
                call["choices"] = list(w.choices)
            if letter := letters.get(ident):
                call["letter"] = letter
            if parent := told.get(w.parent):
                call["parent"] = parent.id
                call["blocks"] = parent.line
                if parent.left and parent.left["steps"]:
                    call["next"] = held_move(parent, [w])
                if meanwhile := meanwhile_of(parent, told, held):
                    call["meanwhile"] = meanwhile
            calls.setdefault(w.thread, []).append(call)
    for w in told.values():
        if w.verdict or w.state not in {"delivered", "expired"}:
            continue
        home = next((t for t in (opened.get(w.id), w.thread) if t in live), "inbox")
        result = [r for r in w.results if r.get("delivered")][-1]
        calls.setdefault(home, []).append({"kind": "verdict", "wish": w.id, "line": w.line, "ref": result.get("ref"),
                                           "result": result.get("line"), "delivery_id": result.get("delivery_id"), "at": _iso(result["at"]), "raised": max(result["at"], w.reopened_at)})
    for c in (c for cs in calls.values() for c in cs):
        if (w := told.get(c["wish"])) and w.heard_at:
            c["touched_at"] = _iso(w.heard_at)
        at = c.pop("raised")
        v = max((v for scope in {None, c.get("delivery_id")}
                 if (v := said.get((c["wish"], scope)))), key=lambda v: v["at"], default=None)
        if v and v["at"] > at:
            c["closed"] = {"verdict": v["verdict"], "letter": v["letter"], "at": _iso(v["at"])}
    rank_asks([c for cs in calls.values() for c in cs if c["kind"] == "ask" and not c.get("closed")], told)
    return calls


def ios_alerts(home, threads, raw, facts, main):
    """Opaque targets for calls the account holder can resolve on this board."""
    from .verbs_wishes import _ask_recipient

    alerts = {}
    for thread in threads:
        for call in (thread.get("board") or {}).get("calls") or ():
            if call.get("closed") or call.get("stale"):
                continue
            if (wish := raw.get(call["wish"])) is None:
                continue
            if call["kind"] == "ask" and wish.sender == "resident" and call.get("actionable"):
                head = _ask_recipient(home, facts, main, wish.thread, wish.parent, call["waits"])
                if head == "operator" or head.startswith("person:"):
                    alerts[wish.id] = {"kind": "ask", "thread": thread["id"], "wish": wish.id}
            elif call["kind"] == "verdict" and wish.sender == "person" and (ref := call.get("delivery_id")):
                if any(r.get("delivery_id") == ref and r.get("ios_alert") for r in wish.results):
                    alerts[ref] = {"kind": "delivery", "thread": thread["id"], "wish": wish.id}
    return alerts


def goal_held(wish, told: dict) -> str:
    """The goal an ask holds up: the first ``wish --goal`` on it or up its parents; ``""`` for none."""
    seen = set()
    while wish is not None and wish.id not in seen:
        if wish.goal:
            return wish.goal
        seen.add(wish.id)
        wish = told.get(wish.parent)
    return ""


def rank_asks(asks: list[dict], told: dict) -> None:
    """The resident's order for the person's open asks, in place (letter 12064): ``rank`` 1 is the one to
    answer first, and ``why`` says in one line what it holds. An ask that holds a goal comes before an ask
    that holds only a wish; within each, the oldest first."""
    held = {c["wish"]: goal_held(told.get(c["wish"]), told) for c in asks}
    asks.sort(key=lambda c: (not held[c["wish"]], c["at"], c["wish"]))
    for n, c in enumerate(asks, 1):
        c["rank"] = n
        # Only a goal is worth a line on the person's card; "holds only its wish" and the age were the loom talking to itself
        # (board-lens rule 3). The rank still orders the card.
        if goal := held[c["wish"]]:
            c["why"] = f"holds the {goal} goal"


#: The view parts both servers serve at ``/v1/loom/view/<name>`` (design §3 step 3).
VIEW_PATHS = frozenset(f"view/{name}" for name in VIEWS)

#: The answer letter's path on both servers: the cloud's ``routers/loom.py`` and the loopback ``handler``.
LETTERS_PATH = "/v1/loom/letters"


def ask_actions(c: dict) -> list[dict]:
    """An ask's buttons (board-lens rule 3), the same set the web's ``askButtons`` draws: no done.

    A press is one button named by what it does. Named choices are one button each, sending its words as the
    answer. An ask answered by a reply always ends with the button that opens the box on the ask: ``other`` after
    named choices, ``reply`` alone. A merge, a file or a date answers the rest: no button."""
    wish = c["wish"]

    def send(i: int, label: str, style: str = "") -> dict:
        body = {"body": f"{label} &{wish}", "wish": wish, "verdict": "agree"}
        return {"id": f"choice-{i}", "label": label, **({"style": style} if style else {}),
                "post": LETTERS_PATH, "body": body, "hides": True}

    choices = c.get("choices") or []
    shape = c.get("answered_by") or "reply"
    # An action ask has one button; a reply ask that names several choices shows each, steps or not.
    if shape == "press" or (c.get("ask_type") == "action" and len(choices) < 2):
        return [send(0, (choices or ["done"])[0], "primary")]
    if shape != "reply":
        return []
    return [*(send(i, label, "primary" if i == 0 else "") for i, label in enumerate(choices)),
            {"id": "answer", "label": "other" if choices else "reply", "compose": {"wish": wish, "verdict": "agree"}}]


def yours_view(threads: list[dict], told: dict) -> dict:
    """``view/yours``: the person's open calls as a view (views.py), what the web's ``focusLists`` draws today.

    Every call on every thread's board that is neither closed nor stale. Asks newest first,
    then verdicts in the loom's rank: a goal first, then the oldest. ``hides`` stands in for the web's pending answer.
    ``at`` is the newest moment a row shows, not the clock, so an unchanged view keeps its hash and is not pushed.
    """
    cards = []
    for t in threads:
        for c in (t.get("board") or {}).get("calls") or ():
            if c.get("closed") or c.get("stale"):
                continue
            goal = goal_held(told.get(c["wish"]) or told.get(c.get("parent")), told)
            cards.append((c, t["id"], goal))

    def order(card):
        c, _, goal = card
        if c["kind"] == "ask":
            instant = datetime.fromisoformat(c["at"].replace("Z", "+00:00")) if c["at"] else None
            return (-(instant.timestamp()) if instant else float("inf"), c["wish"])
        return (c.get("rank", float("inf")), not goal, c["at"], c["wish"])

    sections, newest, keys = [], [], set()
    for kind, sid, title in (("ask", "asks", "Things only you have"), ("verdict", "judge", "Work to judge")):
        rows = []
        for c, thread, goal in sorted((x for x in cards if x[0]["kind"] == kind), key=order):
            key = f"call:{c['wish']}:{c.get('delivery_id') or ''}"
            if key in keys:  # a key twice would refuse the whole view; the first in the order stands
                continue
            keys.add(key)
            ask = kind == "ask"
            # A parked ask can come with no time (board_state's "at": parked_at or ""): the row then has none.
            moved = max(c["at"] or "", c.get("touched_at") or "")
            newest.append(moved)
            if ask:
                actions = ask_actions(c)
            else:
                answer = {"body": f"agree &{c['wish']}", "wish": c["wish"], "verdict": "agree"}
                draft = {"wish": c["wish"], "verdict": "correct", "draft": f"Not quite on &{c['wish']}, I think: "}
                if c.get("delivery_id"):
                    answer["delivery_id"] = draft["delivery_id"] = c["delivery_id"]
                actions = [{"id": "agree", "label": "accept", "style": "primary", "post": LETTERS_PATH,
                            "body": answer, "hides": True},
                           {"id": "correct", "label": "correct", "compose": draft}]
            row = {"key": key, "kind": kind, "mark": {"kind": "ask" if ask else "delivery", "state": "open"},
                   "title": c["line"] or c["wish"], **({"at": c["at"]} if c["at"] else {}),
                   **({"moved_at": moved} if moved else {}), "open": {"view": "thread", "id": thread},
                   **({"actions": actions} if actions else {})}
            if line := (c.get("why") if ask else c.get("result")):
                row["line"] = line
            if goal:
                row["goal"] = goal
            rows.append(row)
        if rows:
            sections.append({"id": sid, "title": title, "rows": rows})
    return {"view": "yours", "v": VIEW_VERSION, "at": max(newest, default="") or EPOCH, "title": "Yours",
            "sections": sections}


# The Work tab's column order (order.ts RANK): working, then what waits on the person, stuck, waiting, quiet, settled.
_WORK_RANK = {"seated": 0, "your-call": 1, "mine": 2, "waiting": 3, "quiet": 4, "settled": 5}


def _work_rank(t: dict) -> float:
    board = t.get("board") or {}
    state = board.get("state") or "quiet"
    # A thread with work left and no body (order.ts rank) sits after the ones that wait on the person or a reason.
    return 3.5 if state == "mine" and board.get("stall") else _WORK_RANK.get(state, 4)


def _work_order(a: dict, b: dict) -> int:
    """order.ts ``sortThreads`` with no letters held: the newest letter's time from the index row, else last_at."""
    def cmp(x: str, y: str) -> int:
        return (x > y) - (x < y)

    if rank := (_work_rank(a) > _work_rank(b)) - (_work_rank(a) < _work_rank(b)):
        return rank
    state = (a.get("board") or {}).get("state") or "quiet"
    if state == "your-call":
        by = cmp(str((a.get("board") or {}).get("since")), str((b.get("board") or {}).get("since")))
    elif state == "quiet":
        by = cmp(b.get("opened_at") or "", a.get("opened_at") or "")
    else:
        by = cmp(b.get("letter_at") or b.get("last_at") or "", a.get("letter_at") or a.get("last_at") or "")
    return by or cmp(a["id"], b["id"])


def _utc(stamp) -> str:
    """*stamp* as the view contract's time (UTC, ending in Z), or "" when it is not a time."""
    if not isinstance(stamp, str) or not stamp:
        return ""
    if stamp.endswith("Z"):
        return stamp
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return ""
    if moment.tzinfo is None:
        return ""
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def work_view(threads: list[dict], told: list[dict], inbox: str) -> dict:
    """``view/work``: every thread but the inbox as a view (views.py), what the web's ``PhoneWork`` draws today.

    *threads* are the index rows (``index_thread``) with the thread part's ``board.calls`` and ``activity``. The order
    is the web's column order (order.ts ``sortThreads``); the sections are PhoneWork's: the live threads, then quiet,
    then settled. A live thread's state word is ``to judge`` when a delivery on it waits on the person's verdict.
    ``moved_at`` is the newest time the row shows, so the Work tab's counter counts a thread that moved.
    """
    by_wish = {w["wish"]: w for w in told}
    judging = set()
    for t in threads:
        for c in (t.get("board") or {}).get("calls") or ():
            if c["kind"] == "verdict" and not c.get("closed") and not c.get("stale"):
                judging.add((by_wish.get(c["wish"]) or {}).get("thread") or t["id"])

    def word(t: dict) -> str:
        state = (t.get("board") or {}).get("state") or "quiet"
        if state == "settled":
            return "settled"
        if t["id"] in judging or any(mark == "due" for _, mark in t.get("row") or ()):
            return "to judge"
        return {"seated": "working", "quiet": "quiet"}.get(state, "waiting")

    sections: dict[str, list] = {"live": [], "quiet": [], "settled": []}
    newest = []
    for t in sorted((t for t in threads if t["id"] != inbox), key=functools.cmp_to_key(_work_order)):
        board, said = t.get("board") or {}, word(t)
        activity = (t.get("activity") or [{}])[0]
        moved = max(filter(None, map(_utc, (t.get("last_at"), t.get("letter_at"), board.get("since"),
                                            t.get("opened_at"), activity.get("at")))), default="")
        opened = _utc(t.get("opened_at"))
        newest.append(moved)
        row = {"key": f"thread:{t['id']}", "kind": "thread", "mark": {"kind": "thread", "state": "one"},
               "title": t["id"], "line": " · ".join(x for x in (said, activity.get("line") or t.get("title")
                                                               or board.get("why")) if x),
               **({"at": opened} if opened else {}), **({"moved_at": moved} if moved else {}),
               "open": {"view": "thread", "id": t["id"]}}
        sections["live" if said not in ("quiet", "settled") else said].append(row)
    titles = {"live": "Threads", "quiet": "Quiet", "settled": "Settled"}
    return {"view": "work", "v": VIEW_VERSION, "at": max(newest, default="") or EPOCH, "title": "Work",
            "sections": [{"id": sid, "title": titles[sid], "rows": rows} for sid, rows in sections.items() if rows]}



def _verdict_state(said) -> str | None:
    """item.ts ``verdictOf``: a verdict as the ledger keeps it (accepted, agree, correct, drop...) as agree, correct or drop."""
    said = said if isinstance(said, str) else ""
    if re.match(r"(accepted|agree|agreed|done)$", said):
        return "agree"
    if said.startswith("correct"):
        return "correct"
    if re.match(r"drop|declin", said):
        return "drop"
    return None


def _resident_close(w: dict) -> dict | None:
    """item.ts ``residentClose``: the wish's verdict when the resident closed it on implied evidence."""
    v = w.get("verdict") or {}
    if v.get("as") == "accepted" and v.get("evidence") == "implied" and str(v.get("writer") or "").startswith("strand:"):
        return v
    return None


def made_rows(told: list[dict], letters: list[dict]) -> list[dict]:
    """item.ts ``judgedDeliveries``: each judged delivery, newest first, as ``{wish, result, at, as | resident}``.

    A delivery's verdict is the wish's own when it names that delivery (or, naming none, the newest), else the last
    verdict letter the person wrote on it. A wish the resident closed itself is one row, its closing time.
    """
    said_by: dict[str, list] = {}
    for letter in letters:
        if letter.get("person") and letter.get("wish") and letter.get("verdict"):
            said_by.setdefault(letter["wish"], []).append(letter)
    out = []
    for w in told:
        v = w.get("verdict")
        done = [r for r in w.get("results") or () if r.get("delivered") or r.get("delivery_id")]
        deliveries = []
        for i, r in enumerate(sorted(done, key=lambda r: str(r.get("at") or ""), reverse=True)):
            said = [l for l in said_by.get(w["wish"], ())
                    if (l.get("delivery_id") == r["delivery_id"] if r.get("delivery_id")
                        else i == 0 and not l.get("delivery_id"))]
            mine = bool(v) and (v.get("delivery_id") == r.get("delivery_id") if v.get("delivery_id") else i == 0)
            deliveries.append((r, said, v if mine else None))
        if close := _resident_close(w):
            result = next((r for r, _, verdict in deliveries if verdict), {})
            out.append({"wish": w, "result": result, "at": close.get("at") or "", "resident": True,
                        "evidence": close.get("ref")})
            continue
        for r, said, verdict in deliveries:
            at = (verdict or {}).get("at") or (said[-1].get("at") if said else None)
            as_ = (verdict or {}).get("as") or (said[-1].get("verdict") if said else None)
            if at and _verdict_state(as_):
                out.append({"wish": w, "result": r, "at": at, "as": as_})
    return sorted(out, key=lambda row: row["at"], reverse=True)


def made_key(row: dict) -> str:
    """made.ts ``madeKey``: a judged delivery's key, its delivery id, else its wish and time; a sent thing's own key."""
    if "sent" in row:
        return row["sent"]["key"]
    return "made:" + (row["result"].get("delivery_id") or row["wish"]["wish"] + row["at"])


# What a resident letter to a person carried for reading (self threads/made-shelf): a live page, a file on GitHub
# meant for reading or looking at, a file attached. made.ts ``sentThings`` keeps the same rule; the shared fixture
# (made.fixture.json) holds both to it.
SENT_PAGE = re.compile(r"https?://[^\s/()<>]+/p/([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])")
SENT_FILE = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/blob/[^\s/]+/([^\s()<>\[\]\"'`#?]+)")
SENT_READ = re.compile(r"\.(md|html?|pdf|txt|csv|png|jpe?g|gif|webp|svg|mp4|mov|webm)$", re.I)
SENT_PICTURE = re.compile(r"\.(png|jpe?g|gif|webp|svg)$", re.I)
SENT_TITLE = 200


def _sent_in(letter: dict) -> list[dict]:
    """The things one letter carried, in the order written: ``{key, kind, title, url?, sha?, fold}``.

    ``fold`` is what a judged delivery names when it is the same thing: a page's token, a file's path in its repo.
    """
    body = str(letter.get("body") or "")
    found: dict[str, dict] = {}
    page = letter.get("page") or {}
    for url in [str(page.get("url") or ""), *(m.group(0) for m in SENT_PAGE.finditer(body))]:
        if m := SENT_PAGE.fullmatch(url):
            found.setdefault(f"made:page:{m.group(1)}", {"kind": "page", "url": url, "fold": m.group(1)})
    for m in SENT_FILE.finditer(body):
        path = m.group(2).rstrip(".,;:!")
        if not SENT_READ.search(path):
            continue
        url = m.group(0)[:m.start(2) - m.start(0)] + path
        found.setdefault(f"made:file:{m.group(1)}/{path}",
                         {"kind": "picture" if SENT_PICTURE.search(path) else "file", "url": url, "fold": path,
                          "name": path.rsplit("/", 1)[-1]})
    for blob in letter.get("blobs") or ():
        sha = str(blob.get("sha") or "")
        if re.fullmatch(r"[0-9a-f]{64}", sha):
            found.setdefault(f"made:blob:{sha}", {"kind": "picture" if str(blob.get("mime") or "").startswith("image/")
                                                  else "file", "sha": sha, "fold": sha,
                                                  "name": str(blob.get("name") or "")})
    first = next((line.strip().lstrip("#").strip() for line in body.splitlines() if line.strip()), "")
    first = first.rstrip(":").strip()[:SENT_TITLE]
    out = []
    for key, thing in found.items():
        # One thing: the letter's first line names it. Several: each its own name, where it has one.
        title = first if len(found) == 1 or thing["kind"] == "page" else thing.get("name") or first
        out.append({"key": key, **{k: v for k, v in thing.items() if k != "name"}, "title": title or thing["kind"]})
    return out


def _folds(result: dict) -> str | None:
    """The page token or file path a judged delivery's ref names, to meet the same thing sent by letter."""
    ref = str(result.get("ref") or "")
    if m := SENT_PAGE.search(ref):
        return m.group(1)
    if m := SENT_FILE.search(ref):
        return m.group(2).rstrip(".,;:!")
    if SENT_READ.search(ref) and not re.match(r"[a-z]+:", ref):
        return ref.lstrip("./")
    return None


def sent_rows(letters: list[dict], judged: list[dict], inbox: str = "inbox") -> list[dict]:
    """made.ts ``sentThings``: each thing a resident letter to a person's channel carried, once, at its latest send.

    A thing a judged delivery already names stays that row (the verdict is the stronger fact), so it is not here.
    """
    named = {f for row in judged if (f := _folds(row.get("result") or {}))}
    out: dict[str, dict] = {}
    for letter in sorted(letters, key=lambda l: str(l.get("at") or "")):
        if letter.get("person") or letter.get("notice") or not str(letter.get("to") or "").startswith("channel:"):
            continue
        for thing in _sent_in(letter):
            if thing["fold"] in named:
                continue
            out[thing["key"]] = {"sent": {**thing, "letter": letter["id"],
                                          "thread": (letter.get("threads") or [inbox])[0]},
                                 "at": str(letter.get("at") or "")}
    return sorted(out.values(), key=lambda row: (row["at"], row["sent"]["key"]), reverse=True)


_TITLES: dict[tuple, str | None] = {}


def made_look(home: Home, facts):
    """``look`` for :func:`made_view`: what the loom can read about a sent thing that its letter does not say.

    A page: its ``<title>``, and whether it is withdrawn or past its days. A file in this home's own self: its first
    heading (Markdown) or ``<title>`` (HTML), read from the self's main checkout.
    """
    from .pages import expired, fold_pages
    pages = fold_pages(kind_facts(facts, "page"))
    root = home.root / "self"
    try:
        remote = re.search(r'\[remote "origin"\][^\[]*?url\s*=\s*(\S+)', (root / ".git" / "config").read_text())
    except OSError:
        remote = None
    slug = re.sub(r"(\.git)?/*$", "", remote.group(1)).split("github.com", 1)[-1].strip(":/") if remote else ""

    def title_of(path: Path, html: bool, key: tuple) -> str | None:
        if key not in _TITLES:
            try:
                with path.open("rb") as stream:
                    head = stream.read(1 << 16).decode("utf-8", "replace")
            except OSError:
                return None
            m = (re.search(r"<title[^>]*>(.*?)</title>", head, re.S | re.I) if html
                 else re.search(r"^#\s+(.+)$", head, re.M))
            _TITLES[key] = (re.sub(r"\s+", " ", html_text.unescape(m.group(1))).strip()[:SENT_TITLE] or None) if m else None
        return _TITLES[key]

    def look(sent: dict) -> dict:
        if sent["kind"] == "page":
            page = pages.get(sent["fold"])
            if page is None:
                return {}
            if page.revoked or expired(page.made):
                return {"gone": "page withdrawn" if page.revoked else "page expired"}
            title = title_of(home.root / "blobs" / page.sha, True, ("page", page.sha))
            return {"title": title} if title else {}
        mine = f"made:file:{slug}/"
        if not slug or not sent["key"].startswith(mine):
            return {}
        path = sent["key"].removeprefix(mine)
        if not re.search(r"\.(md|html?)$", path, re.I):
            return {}
        # The path is a letter's words, kept forever: one that cannot be a file (a NUL, a name past the system's
        # length) is a row without a heading, never a board that cannot render.
        try:
            file = (root / path).resolve()
            if not file.is_relative_to(root.resolve()) or not file.is_file():  # a link's path never leaves the self
                return {}
            stat = file.stat()
        except (OSError, ValueError):
            return {}
        title = title_of(file, not path.lower().endswith(".md"), ("self", path, stat.st_mtime_ns, stat.st_size))
        return {"title": title} if title else {}

    return look


def made_view(told: list[dict], letters: list[dict], inbox: str, look=None) -> dict:
    """``view/made``: the judged deliveries and the things sent to read, as a view (views.py); made.ts draws the same.

    One section a day (UTC, as the ledger keeps it), newest first; a row is a delivery with the person's verdict on
    it (mark verdict/<state>, kind ``delivery``), a wish the resident closed itself (kind ``closed``), or a thing a
    resident letter carried to a person (kind ``page``, ``file`` or ``picture``, mark letter/res; ``url`` opens the
    thing, ``letter`` is the letter that carried it). ``look`` (:func:`made_look`) adds what only the loom can read:
    a page's or a self file's own title, and a page gone. The search and the chips stay in the client: they filter
    the rows sent, they do not decide which exist. The loom reads every letter, so a verdict the web's window does
    not hold is here too, and so is every thing sent since the first letter.
    """
    sections: dict[str, list] = {}
    keys, newest = set(), []
    judged = made_rows(told, letters)
    rows = judged + sent_rows(letters, judged, inbox)
    for row in sorted(rows, key=lambda row: (row["at"], made_key(row)), reverse=True):
        at, key = _utc(row["at"]), made_key(row)
        if not at or key in keys:  # a key twice would refuse the whole view; the newest stands
            continue
        keys.add(key)
        newest.append(at)
        if sent := row.get("sent"):
            seen = look(sent) if look else {}
            sections.setdefault(at[:10], []).append({
                "key": key, "kind": sent["kind"], "mark": {"kind": "letter", "state": "res"},
                "title": seen.get("title") or sent["title"], **({"line": seen["gone"]} if seen.get("gone") else {}),
                "at": at, "moved_at": at, "open": {"view": "thread", "id": sent["thread"]},
                **({"url": sent["url"]} if sent.get("url") and not seen.get("gone") else {}),
                "letter": sent["letter"]})
            continue
        w, result = row["wish"], row["result"]
        state = "agree" if row.get("resident") else _verdict_state(row["as"])
        line = "brnrd closed it" if row.get("resident") else mark_word("verdict", state)
        sections.setdefault(at[:10], []).append({
            "key": key, "kind": "closed" if row.get("resident") else "delivery",
            "mark": {"kind": "verdict", "state": state},
            "title": result.get("line") or w.get("line") or w["wish"],
            "line": " · ".join(x for x in (line, row.get("evidence")) if x),
            "at": at, "moved_at": at, **({"goal": w["goal"]} if w.get("goal") else {}),
            "open": {"view": "thread", "id": w.get("thread") or inbox}})
    return {"view": "made", "v": VIEW_VERSION, "at": max(newest, default="") or EPOCH, "title": "Made",
            "sections": [{"id": day, "title": f"{int(day[8:])} {datetime.fromisoformat(day).strftime('%b')}", "rows": rows}
                         for day, rows in sections.items()]}


def verdict_deadline(call: dict) -> float | None:
    if call["kind"] == "verdict" and not call.get("closed") and not call.get("stale"):
        return datetime.fromisoformat(call["at"].replace("Z", "+00:00")).timestamp() + EXPIRES.total_seconds()
    return None


def board_state(t: dict, calls: list[dict], left: int = 0, end: tuple | None = None,
                parked: str | None = None, person: str | None = None, parked_at: str | None = None,
                parked_wish: str | None = None, *, from_person: bool = False, now: float | None = None) -> dict:
    """A column's state from one rule table (your-call.md), first match wins; the page only renders it.

    settled: status is closed. seated: a held strand works or holds, or the resident has the turn
    and an open wish still needs work, or an owed letter is from a person (``from_person``; a loom
    notice alone is not, and the column stays quiet until a body is held). your call: a call names
    the person's action (red when one is an ask). Old verdicts
    stay on the card without making a call. mine: the resident owes a move the loom will not make
    (a parked or failed strand, a letter owed by the
    operator, or an open thread with work left and no body that declared its end: wake or settle).
    waiting: work left, and the last body declared why it stopped (a `waiting:` read, or a paced/stopped end).
    quiet: nothing left (4987; named apart from the strand end cause `idle`, icjy2: a thread greys only when no wish on it is open).
    ``since`` orders your call by when the thread entered it; ``why`` names the move a mine column waits on.
    ``left`` counts its open wishes not yet delivered; ``end`` is the last body's (cause, at); ``parked`` is the
    newest resident `waiting:` read on one of them, ``parked_at`` when it was written: a read that names
    ``person`` waits on the person, so the column is their call and reads so (9mswfh0474 4): an ask call on
    ``parked_wish`` with the read as its line, the one block every call renders as (5092).
    """
    if t.get("status") in CLOSED:
        return {"state": "settled"}
    held = next((s for s in reversed(t.get("strands") or []) if s.get("state") in {"working", "holding"}), None)
    now = time.time() if now is None else now
    cards = [
        dict(c, stale=True) if (deadline := verdict_deadline(c)) is not None and deadline < now else c
        for c in calls
    ]
    shown = {"calls": cards} if cards else {}
    calls = [c for c in cards if not c.get("closed") and not c.get("stale")]
    # Whose move is apart from motion (4909): open calls badge the column, seated or not.
    calling = {"open": len(calls), "red": any(c["kind"] == "ask" for c in calls)} if calls else {}
    if t.get("turn") == "blocked" and t.get("blocked_on"):
        return {"state": "mine", "why": t["blocked_on"], **shown, **calling}
    if held or (t.get("turn") == "mine" and (left or from_person)):
        word = held["state"] if held else (t.get("strands") or [{}])[-1].get("state") or "starting"
        rest = {"why": t["rest"]} if word == "holding" and t.get("rest") else {}
        return {"state": "seated", "strand": word, **rest, **shown, **calling}
    if calls:
        return {"state": "your-call", **calling, **shown, "since": min(c["at"] for c in calls)}
    last = (t.get("strands") or [{}])[-1].get("state")
    if t.get("turn") == "blocked" or last in {"parked", "failed"}:
        return {"state": "mine", "why": f"{last or 'strand'}: {t.get('blocked_on') or 'restart'}", **shown}
    answered = [c["wish"] for c in shown.get("calls", []) if c["kind"] == "ask"]
    if answered:  # the person has said done and the ask is still open: accepting it is the thread's move
        return {"state": "mine", "why": f"the person said done: wish {answered[0]} --accept", **shown}
    if t.get("turn") == "yours":  # no ask reaches the person, so the operator owns a letter here
        return {"state": "mine", "why": f"{t.get('owed') or 'a'} letter(s) owed by the operator: retry or attention --note", **shown}
    if not left:
        return {"state": "quiet", **shown}
    if parked and person and re.search(rf"\b{re.escape(person)}\b", parked, re.I):
        ask = {"kind": "ask", "wish": parked_wish, "line": parked, "waits": person, "at": parked_at or ""}
        return {"state": "your-call", "waits": True, "open": 1, "red": True,
                "calls": [*shown.get("calls", []), ask], "since": parked_at or ""}
    if parked:
        return {"state": "waiting", "why": parked, **shown}
    cause, at = end or (None, None)
    if cause in {"paced", "stopped"}:
        return {"state": "waiting", "why": f"{cause} {at[:16].replace('T', ' ')}", **shown}
    cause = "molted" if cause == "reincarnated" else cause
    ended = f"ended {cause} {at[:16].replace('T', ' ')}" if cause else "no body yet"
    return {"state": "mine", "stall": True,
            "why": f"no body, {left} open wish{'es' if left > 1 else ''} ({ended}): wake or settle", **shown}


DONE = {"delivered", "accepted", "dropped", "declined", "expired", "answered"}


def thread_marks(threads: list[dict], told: dict, unanswered: dict[str, tuple[str, ...]]) -> dict[str, dict]:
    """Two marks on a column, from stamps already on record; neither is a state (9mswfh0474 3, 6).

    ready: every wish on the thread or opened for it is delivered or past it (the settle candidate).
    unanswered: the loom's own list (owners.unanswered_by_thread, the one the wake and status line read):
    the person's letters with no delivered reply on their channel, placed on each thread whose Plan cites them (8u0ru).
    """
    marks: dict[str, dict] = {}
    by_thread = {}
    states_by_id = {}
    for wish in told.values():
        states_by_id[wish.id] = wish.state
        by_thread.setdefault(wish.thread, {})[wish.id] = wish.state
    for t in threads:
        mine = {o["wish"] for o in t.get("opened_for") or []}
        states = dict(by_thread.get(t["id"], {}))
        states.update((ident, states_by_id[ident]) for ident in mine if ident in states_by_id)
        states = list(states.values())
        if states and all(s in DONE for s in states):
            marks.setdefault(t["id"], {})["ready"] = True
    for thread, ids in unanswered.items():
        if ids:
            marks.setdefault(thread, {})["unanswered"] = list(ids)
    return marks


def letter_files(facts, root: Path | None = None) -> dict[str, list[dict]]:
    """Letter id → the files its source carried, ``{sha, mime, size}`` in the order they came.

    The letter fact names its source (``cites``); the source names the blob facts it stored (``after``), each
    with the bytes' sha, type and size (port._letter_attachments reads the same chain for the body's lines). A
    picture-only letter has an empty body, so without these the board drew it as a bare time.
    Resident letters name their file directly in ``attach`` (sha and filename). With the home root, read its
    type and size from that same blob store, including letters sent before this projection existed."""
    blobs = {f.id: f.data for f in kind_facts(facts, "blob")}
    by_source: dict[str, list[dict]] = {}
    for source in kind_facts(facts, "source"):
        named = set(source.data.get("blobs") or ())
        files = [{"sha": b["sha"], "mime": str(b.get("mime") or ""), "size": int(b.get("size") or 0)}
                 for ref in source.after if (b := blobs.get(ref)) is not None and b.get("sha") in named]
        if files:
            by_source[source.id] = files
    files = {str(f.data.get("id") or f.id): by_source[cites] for f in kind_facts(facts, "letter")
             if (cites := f.data.get("cites")) in by_source}
    if root is not None:
        from .attachment import sniff
        for f in kind_facts(facts, "letter"):
            sha, _, name = str(f.data.get("attach") or "").partition(" ")
            if not re.fullmatch(r"[0-9a-f]{64}", sha):
                continue
            path = root / "blobs" / sha
            try:
                with path.open("rb") as stream:
                    mime = sniff(stream.read(64)) or "application/octet-stream"
                size = path.stat().st_size
            except OSError:
                continue
            files[str(f.data.get("id") or f.id)] = [{"sha": sha, "name": name, "mime": mime, "size": size}]
    return files


_LETTER_WISH_KINDS = tuple(kind for kind in WISH_KINDS if kind.startswith("wish")) + ("wish.same", "letter")


def _letter_wishes(facts):
    # The public letters reader has always used the wish and letter rows only.
    return cached_projection(facts, "board-letter-wishes", (), wishes, kinds=_LETTER_WISH_KINDS)


def _letters_of(facts, typed: dict | None = None, told: dict | None = None, root: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Every accepted letter, full text, with the stamps it has gathered; and every wish with its stamps."""
    state = fold(facts)
    writers = sender_threads(facts)
    shown: dict[str, list] = {}
    sent: dict[str, dict] = {}
    for f in kind_facts(facts, "shown", "speech"):
        if f.kind == "shown":
            for ident in f.data.get("ids") or []:
                seen = shown.setdefault(str(ident), [])
                if all(s["strand"] != f.data.get("strand") for s in seen):  # first sight per strand
                    seen.append({"strand": f.data.get("strand"), "at": _iso(f.at)})
        elif f.kind == "speech" and f.by.startswith("loom:"):
            sent[str(f.data.get("key"))] = {"state": f.data.get("state"), "at": _iso(f.at)}
    told = told if told is not None else _letter_wishes(facts)
    index = letter_index(kind_facts(facts, "letter"))
    heard = {}
    audiences = {}
    decisions = {}
    for f in kind_facts(facts, "wish", "letter", "wish.verdict"):
        if (scope := f.data.get("delivery_id")):
            key = (f.data.get("wish"), scope)
            if f.kind == "wish.verdict" and f.data.get("as") == "accepted":
                decisions[key] = {"decision": "agree", "decision_at": _iso(f.at)}
            elif f.kind == "letter" and _person(f) and f.data.get("verdict") in {"agree", "correct"}:
                decisions[key] = {"decision": f.data["verdict"], "decision_at": _iso(f.at)}
        if f.kind == "wish":
            heard.setdefault(f.data["wish"], f.at)
        elif f.kind == "letter" and (delivery_id := f.data.get("delivery_receipt")):
            target = f.data.get("to")
            if is_channel(target):
                audiences[delivery_id] = "person"
            elif isinstance(target, str) and target.startswith("thread:"):
                audiences[delivery_id] = target
    answered: dict[str, list] = {}
    every = []
    for w in told.values():
        stamps = [{"stamp": "heard", "at": _iso(heard.get(w.id, w.at))}]
        if w.origin == "derived":
            stamps.append({"stamp": "derived", "at": _iso(heard.get(w.id, w.at))})
        stamps += [{"stamp": "read", "at": _iso(r["at"]), "by": r.get("by")} for r in w.reads]
        stamps += [{"stamp": "delivered" if r.get("delivered") else "result", "at": _iso(r["at"]),
                    "ref": r.get("ref"), "line": r.get("line")} for r in w.results]
        if w.verdict:
            stamps.append({"stamp": w.verdict["as"], "at": _iso(w.verdict["at"])})
        entry = {"wish": w.id, "line": w.line, "state": w.state, "origin": w.origin,
                 "thread": w.thread, "stamps": stamps}
        # What it serves and what it unblocks (wish --goal; an ask's parent), and whether a person asked for it:
        # a say of theirs, or a say that replies to one of theirs (design: goals hold yours and the resident's own).
        links = {"goal": w.goal or None, "parent": w.parent or None,
                 "yours": any(_asked(index, ident) for ident, *_ in map(_say, w.says)) or None}
        # Each say as the loom placed it: a span, the whole letter, or a quote it could not find in the letter.
        says = []
        for ident, offset, size, quote in map(_say, w.says):
            body = str(index[ident].data.get("body") or "") if ident in index else ""
            if quote is not None:
                says.append({"id": ident, "quote": quote, "cites": "unplaced"})
            elif size is None:
                says.append({"id": ident, "quote": body[offset:], "cites": "whole"})
            else:
                says.append({"id": ident, "quote": body[offset:offset + size], "cites": "span"})
        from .needs import board_rows
        every.append(dict(entry, **{k: v for k, v in links.items() if v}, at=_iso(heard.get(w.id, w.at)),
                          says=says, sender=w.sender, needs=board_rows(w) if w.needs else None,
                          # "same as?": the open wishes this one may duplicate, while it is open itself.
                          **({"same": [{"wish": o, "line": told[o].line} for o in w.same
                                       if o in told and told[o].open]} if w.same and w.open else {}),
                          **({"versions": [dict(v, at=_iso(v["at"])) for v in w.lines]} if len(w.lines) > 1 else {}),
                          results=[{k: _iso(v) if k == "at" else v for k, v in r.items()
                                    if k in {"kind", "ref", "line", "delivered", "held", "at", "delivery_id", "not_yet", "cost", "replaces"}}
                                   | decisions.get((w.id, r.get("delivery_id")), {})
                                   | ({"audience": audience} if (audience := audiences.get(r.get("delivery_id"))) else {})
                                   for r in w.results],
                          verdict={k: _iso(v) if k == "at" else v for k, v in w.verdict.items()
                                   if k in {"as", "evidence", "ref", "at", "delivery_id", "delivery_only", "writer", "id", "same_as"}} if w.verdict else None))
        for ident in dict.fromkeys(s["id"] for s in says):
            answered.setdefault(ident, []).append(entry)
    # Chatter: letters a reply or note cites as wanting nothing (send --chatter).
    chattered: dict[str, list] = {}
    for f in kind_facts(facts, "letter", "note"):
        if f.kind in {"letter", "note"}:
            for ident in f.data.get("chatter") or ():
                chattered.setdefault(str(ident), []).append(str(f.data.get("id") or f.id))
    filed = triaged(facts)
    # A note that cites a letter took it off the owed list: a body's settle (``send --re … --note``), or the loom's
    # own note on a verdict press ("an agree is a notice: no reply owed").
    noted = {str(f.data["re"]): True for f in kind_facts(facts, "note") if f.data.get("re")}
    # A loom command the person typed ("wake codex", "continue on claude"): the loom acted on it and disposed of it as a wake.
    # A composer's chosen body has its own id (``<letter>#wake``) and leaves the letter's text owed, so it is not here.
    commanded = {str(d["id"]): True for f in kind_facts(facts, "letter.disposed")
                 for d in f.data.get("dispositions") or () if d.get("id")
                 and str(d.get("reason") or "").startswith("wake:") and "#" not in str(d["id"])}
    files = letter_files(facts, root)
    rows = []
    for f in accepted_by_kind(facts, state).get("letter", ()):
        d = f.data
        ident = str(d.get("id") or f.id)
        strand = f.by.removeprefix("strand:") if f.by.startswith("strand:") else None
        # A letter sits in the column it was written on and the one it went to.
        threads = [writers.get(strand)] if strand else []
        try:
            threads.append(thread_of(d.get("to")))
        except (ValueError, TypeError):
            pass
        threads = list(dict.fromkeys(t for t in threads if t))
        sender = str(d.get("from") or strand or f.by)
        row = {"id": ident, "at": _iso(f.at), "from": sender, "to": d.get("to"), "threads": threads,
               "person": _person_side(sender), "notice": is_notice(f), "body": str(d.get("body") or ""),
               "re": d.get("re"), "wish": d.get("wish"), "shown": shown.get(ident),
               "delivery_id": d.get("delivery_id"), "verdict": d.get("verdict"),
               "delivery_receipt": d.get("delivery_receipt"),
               "sent": sent.get(ident), "wishes": answered.get(ident), "chatter": chattered.get(ident),
               "triage": filed.get(ident),
               "typed_by": (typed or {}).get(ident), "blobs": files.get(ident), "pressed_at": d.get("pressed_at"),
               "from_draft": d.get("from_draft"), **({"desk": d["desk"]} if "desk" in d else {})}
        page = d.get("page")
        if (isinstance(page, dict) and isinstance(page.get("url"), str) and page.get("url")
                and isinstance(page.get("name"), str) and page.get("name")):
            row["page"] = {"url": page["url"], "name": page["name"]}
        rows.append({k: v for k, v in row.items() if v not in (None, "", [], False)})
    # What answers a letter: the letters whose re names it (replies, routes, notes).
    answers: dict[str, list] = {}
    ids = {row["id"] for row in rows}
    resident_replies = set()
    for row in rows:
        if parent := row.get("re"):
            parent = str(parent)
            if parent not in ids and f"letter:{parent}" in ids:
                parent = f"letter:{parent}"
            answers.setdefault(parent, []).append(row["id"])
            if not row.get("person") and not row.get("notice") and row["from"] != "loom":
                resident_replies.add(parent)
    # Processed (the marks' one rule, the web reads only this flag): a person letter that became a wish, got a
    # resident reply, was closed as chatter, was filed by a triage branch (silent, held, correction), or was
    # settled by a note. A loom notice in reply is not one of these. A cite may name the letter without its
    # ``letter:`` prefix; it counts the same.
    def cited(table: dict, ident: str):
        return table.get(ident) or (table.get(ident.removeprefix("letter:")) if ident.startswith("letter:") else None)
    for row in rows:
        if row["id"] in answers:
            row["answers"] = answers[row["id"]]
        ident = row["id"]
        if row.get("person") and (row.get("wishes") or ident in resident_replies
                                  or cited(chattered, ident) or cited(filed, ident) or cited(noted, ident)
                                  or cited(commanded, ident)):
            row["processed"] = True
        elif row.get("person"):
            row["open"] = True  # the same rule read the other way: the stamp and the mark never disagree
    # A wish's letters: the ones its says cite, then every letter whose re reaches one of them, in time order.
    # Walked over a reply map, not rows × wishes: a reply joins when it comes after what it answers,
    # and a cited letter takes its replies whenever they came.
    place = {row["id"]: n for n, row in enumerate(rows)}
    replies: dict[str, list] = {}
    for row in rows:
        if re_ := str(row.get("re") or ""):
            replies.setdefault(re_ if re_ in place else f"letter:{re_}", []).append(row["id"])
            if re_ not in place:
                replies.setdefault(re_, []).append(row["id"])
    for w in every:
        tied = {s["id"]: -1 for s in w["says"]}
        todo = list(tied)
        while todo:
            ident = todo.pop()
            for child in replies.get(ident, ()):
                if child not in tied and place[child] > tied[ident]:
                    tied[child] = place[child]
                    todo.append(child)
        w["letters"] = sorted((i for i in tied if i in place), key=place.__getitem__)
    return rows, every


class _LetterRows:
    def __init__(self):
        self.states = None
        self.found = None
        self.rows = None

    def get(self, facts, found):
        states = tuple((w.id, w.state) for w in found.values())
        if self.rows is None or self.states != states or self.found is not found:
            self.rows = _letters_of(facts, told=found)
            self.states, self.found = states, found
        return self.rows


def _letter_base(facts, told=None):
    """Internal shared rows. Callers must copy a row before adding fields."""
    if told is not None and told is not told_of(facts):
        return _letters_of(facts, told=told)
    found = told if told is not None else _letter_wishes(facts)
    core = cached_projection(facts, "board-letter-rows", (), lambda _: _LetterRows())
    return core.get(facts, found)


def _letter_overlays(facts, rows, typed, root):
    files = letter_files(facts, root)
    out = []
    for row in rows:
        ident = row["id"]
        extra = {}
        if (typed or {}).get(ident):
            extra["typed_by"] = typed[ident]
        if files.get(ident):
            extra["blobs"] = files[ident]
        out.append(dict(row, **extra) if extra else row)
    return out


def _board_letters(facts, typed=None, told=None, root=None):
    """Borrow unchanged base rows; only the outer lists and written rows are owned."""
    rows, every = _letter_base(facts, told)
    return _letter_overlays(facts, rows, typed, root), list(every)


def letters_of(facts, typed: dict | None = None, told: dict | None = None,
               root: Path | None = None) -> tuple[list[dict], list[dict]]:
    # Public callers keep owned dictionaries, including every nested value.
    import copy
    if told is not None and told is not told_of(facts):
        return _letters_of(facts, typed, told, root)
    rows, every = copy.deepcopy(_letter_base(facts, told))
    return _letter_overlays(facts, rows, typed, root), every


def _asked(index: dict, ident: str) -> bool:
    """A person wrote ``ident``, or ``ident`` replies to a letter a person wrote: one step up, no further."""
    letter = index.get(ident)
    if letter is None:
        return False
    if _person(letter):
        return True
    re_ = str(letter.data.get("re") or "")
    up = index.get(re_) or index.get(f"letter:{re_}")
    return up is not None and _person(up)


def _person_owed(facts, home: Home) -> dict[str, bool]:
    """Threads whose owed letters include one from a person.

    The letters are the owed list ``thread_table`` already built. ``from`` on those letters is the
    sender; this does not decide owed again.
    """
    from .threads import _table_inputs
    main = main_snapshot(home)
    owed = cached_projection(facts, "thread-table", repr(main), lambda rows: _table_inputs(rows, main))[3]
    return {thread: True for thread, letters in owed.items()
            if any(_person_side(str(letter.data.get("from") or "")) for letter in letters)}


def _reply_holder(facts):
    """``(thread, id) → who holds the reply`` a ``letter:<id>`` park waits for, from that thread's side.

    The id may name a letter or the note that held one (followed by its ``re``). The holder is the letter's
    sender; when the thread wrote it itself, its addressee."""
    from .dispositions import letter_index, resolve
    index, writers = letter_index(kind_facts(facts, "letter")), sender_threads(facts)
    notes = {f.id: f for f in kind_facts(facts, "note")}

    def holder(thread: str, raw: str) -> str | None:
        ident = resolve(index, raw)
        if ident is None and raw in notes:
            ident = resolve(index, str(notes[raw].data.get("re") or ""))
        if ident is None:
            return None
        data = index[ident].data
        sender = str(data.get("from") or index[ident].by).removeprefix("strand:")
        sender = writers.get(sender, sender.removeprefix("thread:"))
        if sender == thread:
            sender = str(data.get("to") or "").removeprefix("thread:")
        if sender.startswith("channel:"):
            return "you"
        return "the loom" if sender.startswith("loom:") else sender or None

    return holder


def _thread_history(rows):
    opened = {}  # a thread opens with its first letter or lease, whichever came first: idle keeps that place (4921)
    ends = {}  # strand → its last body's (cause, at)
    for f in rows:
        name = f.data.get("thread") if f.kind == "lease" else None
        if f.kind == "letter":
            try:
                name = thread_of(f.data.get("to"))
            except (ValueError, TypeError):
                name = None
        if name and (name not in opened or f.at < opened[name]):
            opened[name] = f.at
        if f.kind == "attempt.ended":
            ends[f.data.get("strand")] = (f.data.get("cause"), _iso(f.at))
    return opened, ends


def board_threads(home: Home, facts, config, person: str | None = None, typed: dict | None = None) -> tuple[dict, dict, list, dict]:
    """``(snapshot, told, letters, wish rows)``: snapshot v1 with each thread's board state, steps and opening."""
    lap = laps("bt")
    raw = told_of(facts)  # the projection the beads read too: one union of the wish facts per change
    lap("told")
    # The index carries no log, so none is built (it was a twelfth of a recompute, then dropped).
    # Parts keep every thread and full history (gzip, 4 MB cap); the bounded snapshot is the dashboard's.
    snap = assemble(home, facts, config, told=raw, skip=("log",), full=True)
    lap("assemble")
    root = home.root / "self"
    main_name = home.main_thread()
    for t in snap.get("threads") or []:
        t["steps"] = steps_of(root, t["id"])
        if t.get("plan") and (size := plan_bytes(root, t["id"])) is not None:
            t["plan"] = dict(t["plan"], bytes=size, **({"cap": PLAN_CAP} if t["id"] == main_name else {}))
    lap("steps")
    letters, told = _board_letters(facts, typed, raw, home.root)
    lap("letters")
    calls = calls_of(snap.get("threads") or [], raw, facts)
    lap("calls")
    opened, ends = cached_projection(facts, "board-thread-history", (), _thread_history,
                                     kinds=("lease", "letter", "attempt.ended"))
    lap("scan")
    left, parked, own_wishes = {}, {}, {}
    for w in raw.values():
        own_wishes.setdefault(w.thread, []).append(w)
        if not w.open or w.state == "delivered":
            continue
        left[w.thread] = left.get(w.thread, 0) + 1
    from .waits import _bucket, parker, unresolved
    now = time.time()
    # An outgoing report assigns follow-up to its recipient/resident; it is not unowned work.
    strand_threads = {t['strands'][-1]['id']: t['id'] for t in snap.get('threads', []) if t.get('strands')}
    reported = set()
    for letter in letters:
        sender = str(letter.get('from') or '').removeprefix('strand:')
        thread = strand_threads.get(sender)
        if thread and letter.get('to') and letter['to'] not in {thread, 'thread:' + thread} and not letter.get('notice'):
            reported.add(thread)
    reply_from = _reply_holder(facts)
    row_parks = {}
    row_asks = waits_on(raw, main_snapshot(home))
    wish_rows_by_id = {row["wish"]: row for row in told if row.get("yours") and row["state"] != "delivered"}
    wish_overlays = {}
    for wish, read in unresolved(raw, facts):
        if read.get("by") == "person" or wish.deferred(now):
            continue
        if row := wish_rows_by_id.get(wish.id):
            row = dict(row)
            wish_overlays[wish.id] = row
            wish_rows_by_id[wish.id] = row
            on = (read.get("wait") or {}).get("on")
            row["park"] = "person" if on and _bucket(on, raw, row_asks) == "on you" else "stuck"
            if row["park"] == "stuck" and on:
                kind, _, target = on.partition(":")
                labels = {"ci": "CI", "pr": "a pull request", "letter": "a reply",
                          "file": "a file", "sense": "a job", "cond": "a condition"}
                if kind in labels:
                    row["park_phrase"] = "Waiting on " + labels[kind]
                elif kind == "at":
                    row["park_phrase"] = "Waiting until " + target.replace("T", " ").replace("Z", " UTC")
                elif kind == "wish" and (dependency := raw.get(target)) and dependency.thread:
                    row["park_phrase"] = "Waiting on " + dependency.thread
        thread = parker(home, facts, wish, read)
        row_parks.setdefault(thread, []).append((wish, read))
        at = _iso(read["at"])
        if at > parked.get(thread, ("",))[0]:
            parked[thread] = (at, read["reading"], wish.id)
    told = [wish_overlays.get(row["wish"], row) for row in told]
    lap("waits")
    from .owners import unanswered_by_thread
    marks = thread_marks(snap.get("threads") or [], raw, unanswered_by_thread(facts, main_snapshot(home)))
    lap("marks")
    person_owed = _person_owed(facts, home)
    lap("owed")
    for t in snap.get("threads") or []:
        last = ((t.get("strands") or [{}])[-1]).get("id")
        at, why, wid = parked.get(t["id"], (None, None, None))
        t["board"] = board_state(t, calls.get(t["id"], []), left.get(t["id"], 0), ends.get(last), why, person, at, wid,
                                 from_person=bool(person_owed.get(t["id"])), now=now)
        if t["board"]["state"] != "settled":
            t["board"].update(marks.get(t["id"], {}))
        from .threadrow import rendered_work_row
        t["work"] = rendered_work_row(home.root, t, raw, own_wishes.get(t["id"], ()),
                             row_parks.get(t["id"], ()), now=now, person=person, ask_waits=row_asks, reported=t["id"] in reported,
                             letter_threads={on[7:]: reply_from(t["id"], on[7:])
                                             for _, read in row_parks.get(t["id"], ())
                                             if (on := (read.get("wait") or {}).get("on") or "").startswith("letter:")})
        if t["id"] in opened:
            t["opened_at"] = _iso(opened[t["id"]])
    lap("state")
    return snap, raw, letters, told


@functools.lru_cache(maxsize=1 << 16)
def _clipped(text: str) -> str:
    return " ".join(text.split())[:LABEL]


def _label(text) -> str:
    # Every bead is labelled at every recompute and a body never changes: split each one once.
    return _clipped(str(text or ""))


def _bead_row(beads, ident: str) -> list | None:
    """One ``beads_of`` row for ``ident``, or None when the walker has no parent map for it."""
    if ident in beads.letters:
        f = beads.letters[ident]
        sender = "loom" if is_notice(f) else str(f.data.get("from") or f.by)
        return [*beads.parent(ident), sender, _iso(f.at), _label(f.data.get("body"))]
    if ident in beads.wishes:
        w = beads.wishes[ident]
        return [*beads.parent(ident), w.sender, _iso(w.at), _label(w.line)]
    if ident in beads.writers:
        return [*beads.parent(ident), None, None, beads.writers[ident]]
    name = ident.removeprefix("thread:")
    if ident.startswith("thread:") and name in beads.main:
        return [*beads.parent(ident), None, None, _label(beads.main[name].get("title"))]
    return None


def beads_of(facts, main: dict, beads=None) -> dict[str, list]:
    """Every letter, wish, strand and thread as ``id → [parent, edge, from, at, label]`` (design §D3)."""
    from .asks import Beads
    beads = beads or Beads(facts, main)
    out: dict[str, list] = {}
    for ident in beads.letters:
        out[ident] = _bead_row(beads, ident)
    for ident in beads.wishes:
        out[ident] = _bead_row(beads, ident)
    for strand, thread in beads.writers.items():
        out.setdefault(strand, _bead_row(beads, strand))
    for name in beads.main:
        out.setdefault(f"thread:{name}", _bead_row(beads, f"thread:{name}"))
    return out


def chain_of(beads, idents, rows: dict[str, list] | None = None) -> dict[str, list]:
    """``idents`` and each one's ancestors up to its root, as ``beads_of`` rows (a few KB per thread)."""
    row_for = rows.get if rows is not None else functools.partial(_bead_row, beads)
    out: dict[str, list] = {}
    for ident in idents:
        if not ident:
            continue
        row = row_for(ident)
        if row:
            out[ident] = row
        for up, _edge in beads.chain(ident)[0]:
            if up in out:
                continue
            row = row_for(up)
            if row:
                out[up] = row
    return out


def beads_delta(since: str, was: dict, now: dict, new_hash: str) -> dict:
    """The patch from beads at ``since`` to ``now``: ``set`` the rows that moved, ``drop`` the ids that left."""
    return {
        "since": since,
        "hash": new_hash,
        "set": {k: v for k, v in now.items() if was.get(k) != v},
        "drop": [k for k in was if k not in now],
    }


def compose_deltas(deltas: dict, since: str, current: str | None) -> dict | None:
    """Walk ``deltas[cur] → hash`` from ``since`` to ``current``, merging set/drop. None if the walk breaks.

    A later set undoes an earlier drop, and the reverse. The inbox sends letters in bursts, so a client
    that held b1 while the index moved b1→b2→b3 asks ``?since=b1`` and must get both rows at hash=current.
    """
    if not current:
        return None
    if since == current:
        return {"since": since, "hash": current, "set": {}, "drop": []}
    set_, drop, cur, seen = {}, set(), since, set()
    while cur != current:
        if cur in seen:
            return None
        seen.add(cur)
        step = deltas.get(cur)
        if step is None:
            return None
        for ident, row in (step.get("set") or {}).items():
            set_[ident] = row
            drop.discard(ident)
        for ident in step.get("drop") or ():
            drop.add(ident)
            set_.pop(ident, None)
        cur = step.get("hash")
        if not cur:
            return None
    return {"since": since, "hash": current, "set": set_, "drop": list(drop)}


def chain_starts(walker, thread: dict, mine: list, wished_here: list) -> list[str]:
    """Wish roots, opened-for, and letters whose parent is a letter outside this part — not every letter."""
    mine_ids = {row["id"] for row in mine}
    starts = [w["wish"] for w in wished_here]
    starts += [o["wish"] for o in thread.get("opened_for") or []]
    for row in mine:
        up, _edge = walker.parent(row["id"])
        if up and up not in mine_ids and up in walker.letters:
            starts.append(row["id"])
    return starts


def digest(part) -> str:
    """A part's hash: sha256 of its canonical JSON, cut to 16 (design §D1)."""
    return hashlib.sha256(json.dumps(part, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


# What a column header, the rail and the column order read off the index. The index is fetched whole on every letter.
_INDEX_THREAD = ("id", "title", "status", "last_at", "opened_at", "blocked_on", "seat", "computer")
# Every board key the column order sorts by (order.ts sortThreads, rank).
_INDEX_BOARD = ("state", "since", "stall")


ROW = 10  # wishes on a thread's overview row, newest kept
LIVE_ROW = {"heard", "read", "scoped", "granting", "delivered"}  # a wish still moving, the overview's ○


def wish_rows(threads: list[dict], told: list[dict]) -> dict[str, list[list[str]]]:
    """Each open thread's overview row (board-focus design, distance one): its newest ``ROW`` wishes, oldest first,
    each ``[id, mark]`` with mark one of open, asked (an ask to the person hangs on it), due (a delivery waits
    on the person's verdict) and agreed.

    A wish sits on the row of the thread opened for it, else the one it was said on. An ask is not a mark of its
    own: it marks the wish it blocks. Dropped, declined, answered and expired wishes are left out; a delivery
    nobody judged in time is not a verdict to give.
    """
    home = {}
    for t in threads:
        for o in t.get("opened_for") or []:
            home.setdefault(o["wish"], t["id"])
    cards = [c for t in threads for c in (t.get("board") or {}).get("calls") or ()]
    live = [c for c in cards if not c.get("closed") and not c.get("stale")]
    asked = {c.get("parent") or c.get("wish") for c in live if c["kind"] == "ask"}
    due = {c["wish"] for c in live if c["kind"] == "verdict"}
    agreed = {c["wish"] for c in cards if (c.get("closed") or {}).get("verdict") == "agree"}
    shown = {t["id"] for t in threads if t.get("status") not in CLOSED}
    rows: dict[str, list] = {}
    for w in sorted(told, key=lambda w: (w.get("at") or "", w["wish"])):
        if w.get("parent") and w.get("sender") == "resident":
            continue
        ident, state = w["wish"], w.get("state")
        mark = ("asked" if ident in asked else "due" if ident in due
                else "agreed" if state == "accepted" or ident in agreed
                else "open" if state in LIVE_ROW else None)
        name = home.get(ident) if home.get(ident) in shown else w.get("thread")
        if mark and name in shown:
            rows.setdefault(name, []).append([ident, mark])
    return {name: row[-ROW:] for name, row in rows.items()}


ACTIVITY = 20  # newest events on the activity list


def activity_of(facts, told: list[dict], limit: int | None = ACTIVITY) -> list[dict]:
    """The board's activity list, newest first, from facts already in the ledger: a delivery, the person's
    verdict, an ask to them, a merged pull request. Each is ``{at, kind, line, wish?, thread?}``."""
    events = []
    by_id = {w["wish"]: w for w in told}
    for w in told:
        for r in w.get("results") or ():
            if r.get("delivered"):
                events.append({"at": r["at"], "kind": "delivered", "wish": w["wish"], "thread": w.get("thread"),
                               "line": r.get("line") or w["line"]})
        if w.get("parent") and w.get("sender") == "resident" and not w.get("internal_assignment"):
            events.append({"at": w["at"], "kind": "ask", "wish": w["wish"], "thread": w.get("thread"),
                           "line": w["line"]})
    for (wish, _), v in verdict_letters(facts)[1].items():
        if wish in by_id:
            events.append({"at": _iso(v["at"]), "kind": v["verdict"], "wish": wish,
                           "thread": by_id[wish].get("thread"), "line": by_id[wish]["line"]})
    for f in kind_facts(facts, "pr.merged", "pr.opened"):
        if limit is not None and f.kind == "pr.opened":
            continue
        d = f.data or {}
        events.append({"at": _iso(f.at), "kind": f.kind.removeprefix("pr."), "thread": d.get("thread"),
                       "line": f"{d.get('repo') or ''}#{d.get('number') or ''}"})
    events.sort(key=lambda e: e["at"] or "", reverse=True)
    return [{k: v for k, v in e.items() if v} for e in events[:limit]]


def index_thread(thread: dict, counts: dict | None, letters: list | None = None,
                 wishes: list | None = None) -> dict:
    """A thread row on the index: id, title, status, the board's sort keys, wish counts, last_at, opened_at, letter_at.

    The row carries every key the column order sorts by: the board state, ``since`` (Needs you), ``stall``
    (Stuck), ``opened_at`` (Quiet) and ``letter_at``, the newest letter's time (everything else). A cold load
    then sorts the columns before the thread parts arrive, and the order does not move when they land.
    """
    row = {k: thread.get(k) for k in _INDEX_THREAD}
    row["letter_at"] = max((r.get("at") or "" for r in letters or ()), default=None)
    board = thread.get("board") or {}
    row["board"] = {k: board[k] for k in _INDEX_BOARD if board.get(k) not in (None, "")}
    if counts:
        row["counts"] = counts
    if wishes:
        row["row"] = wishes
    return {k: v for k, v in row.items() if v not in (None, "", [], {})}


def thread_body(thread: dict) -> dict:
    """Steps, strands, calls and the rest, on the thread part the client already holds."""
    return {k: v for k, v in thread.items() if k != "id"}


# The composer and chat share the inbox body's face.
RESTING_FACE = "b-_-d"
AWAKE_FACE = "b°O°d"


def mood_frames(face: str) -> list[str]:
    for name in emotes.VOCABULARY:
        mood = emotes.lookup(name)
        for sequence in mood.sequences:
            if face in sequence:
                return [face, *sequence]
    return [face]


def machines_of(home: Home, facts) -> list[dict]:
    """The installs of this resident and which one leads: ``[{id, lead, here, gen?, seen?}]``, the leader first.

    The leader is the install whose ``router`` / ``router.renewed`` fact carries the highest gen (a gen has one
    holder). The ledger shuttle brings a peer's facts up to a couple of minutes late, so this is a read of
    what this install has heard, not of the lease ref; ``seen`` is the newest beat heard, and it is not a
    liveness claim (a renewal alone never recomputes the board). An install with a ledger and no router
    fact is a follower. Empty when no router fact has been heard.
    """
    from .renewals import snapshots
    newest: dict[str, tuple[int, object]] = {}
    for f in [*kind_facts(facts, "router", "router.renewed"), *snapshots(home)]:
        if f.kind not in {"router", "router.renewed"}:
            continue
        who = f.data.get("install")
        try:
            gen = int(f.data["gen"])
        except (KeyError, TypeError, ValueError):
            continue
        if who and (who not in newest or (gen, f.at) >= (newest[who][0], newest[who][1].at)):
            newest[who] = (gen, f)
    if not newest:
        return []
    lead = max(newest, key=lambda who: newest[who][0])
    here = home.install_id()
    ids = set(newest) | {here}
    folder = home.root / "ledger" / "facts"
    if folder.is_dir():
        ids |= {p.name for p in folder.iterdir() if p.is_dir()}
    from .config import load_config
    from .installs import display_name
    names = {f.data["install"]: f.data["name"] for f in kind_facts(facts, "machines.name")
             if f.data.get("install") and f.data.get("name")}
    names[here] = display_name(load_config(home.root))
    rows = []
    for who in ids:
        row: dict = {"id": who, "name": names.get(who, "Other computer"),
                     "lead": who == lead, "here": who == here}
        if who in newest:
            row["gen"], row["seen"] = newest[who][0], _iso(newest[who][1].at)
        rows.append(row)
    return sorted(rows, key=lambda r: (not r["lead"], r["id"]))


GOAL_STALL = 24 * 3600


def goal_progress(goals: list[dict], told: dict, waits: dict[str, str], now: float | None = None,
                  *, facts=None) -> list[dict]:
    """Each active goal with what the ledger says about the work linked to it (``wish --goal``).

    ``waits`` is ``waits_on``: who each open ask waits on. ``progress``: the linked wishes counted by
    state; ``asks``: the open asks on them that wait on a person (not on another thread), each with
    the wish it blocks; ``delivery``: the latest delivered result; ``moved``: the last fact on any of
    them, and ``stalled`` once that is older than a day. ``blocked`` holds only when every open
    linked wish waits on a person’s ask. The first runnable recorded step appears as ``move``.

    Attempts (a link with an expectation): ``trying``, every unjudged one, with ``overdue`` past its
    date and ``moved`` when it was rewritten before judging; ``judged``, the last three verdicts,
    newest first; ``score``, judged N and came true M; ``unexpected``, open linked wishes with no
    expectation. A delivery is not progress: only a verdict says whether the goal moved.
    """
    now = time.time() if now is None else now
    from .wishes import wish_plans

    groups = {}
    for wish in told.values():
        if wish.goal:
            groups.setdefault(wish.goal, []).append(wish)
    plans = wish_plans({w.id: w for group in groups.values() for w in group if w.open}, facts)
    held = {told[i].parent for i in waits if i in told and told[i].state != "delivered"}
    out = []
    for goal in goals:
        linked = groups.get(goal["id"], [])
        ids = {w.id for w in linked}
        asks = [told[i] for i, head in waits.items()
                if i in told and told[i].parent in ids and not head.startswith("thread:")
                and told[i].state != "delivered"]
        waiting = {a.parent for a in asks}
        live = [w for w in linked if w.open]
        delivered = [(r["at"], w, r) for w in linked for r in w.results if r.get("delivered")]
        row = dict(goal, progress=dict(Counter(w.state for w in linked)),
                   asks=[{"wish": a.id, "line": a.line, "blocks": a.parent, "waits": waits[a.id], "at": _iso(a.at)}
                         for a in asks],
                   blocked=bool(live) and all(w.id in waiting for w in live))
        for w in sorted(live, key=lambda w: (w.at, w.id), reverse=True):
            left, steered, parked = plans[w.id]
            if w.id in held or w.state == "delivered" or parked or steered or not left or not left["steps"]:
                continue
            row["move"] = {"wish": w.id, "step": " ".join(left["steps"][0].split())[:240]}
            break
        row.update(_attempt_rows(goal["id"], told, linked, now))
        for t in row["trying"]:
            plan = plans.get(t["wish"])
            parked = plan[2] if plan else None
            if parked:
                on = parked["wait"].get("on") or parked["reading"].removeprefix("waiting:").strip()
                if on:
                    t["park"] = on
        if delivered:
            at, w, r = max(delivered, key=lambda d: d[0])
            row["delivery"] = {"wish": w.id, "line": r.get("line") or w.line, "ref": r.get("ref"),
                               "delivery_id": r.get("delivery_id"), "at": _iso(at)}
        if linked:
            moved = max(w.at for w in linked)
            row["moved"] = _iso(moved)
            row["stalled"] = bool(live) and now - datetime.fromisoformat(moved).timestamp() > GOAL_STALL
        out.append(row)
    return out


def _attempt_rows(goal: str, told: dict, linked: list, now: float) -> dict:
    """The attempts under one goal (threads/attempts): open ones, the last verdicts, the score."""
    trying, judged = [], []
    for w in told.values():
        for i, a in enumerate(w.attempts):
            if a["goal"] != goal:
                continue
            if a.get("judged"):
                judged.append({"wish": w.id, "line": w.line, "expect": a["expect"], "by": a["by"],
                               "verdict": a["judged"].get("verdict", ""), "hit": bool(a["judged"].get("hit")),
                               "came": a["judged"].get("came", ""), "at": _iso(a["judged"]["at"]),
                               "sent": _sent(w, a)})
            elif i == len(w.attempts) - 1:
                try:
                    due = datetime.fromisoformat(a["by"].replace("Z", "+00:00")).timestamp()
                except ValueError:
                    due = now
                trying.append({"id": a.get("id"), "wish": w.id, "line": w.line, "expect": a["expect"], "by": a["by"],
                               "cost": a["cost"], "because": a["because"], "overdue": now >= due,
                               "moved": sum(1 for b in w.attempts[:i] if not b.get("judged")),
                               "sent": _sent(w, a)})
    judged.sort(key=lambda j: j["at"], reverse=True)
    trying.sort(key=lambda t: (not t["overdue"], t["by"]))
    expected = {t["wish"] for t in trying}
    return {"trying": trying, "judged": judged[:3],
            "score": {"judged": len(judged), "hit": sum(1 for j in judged if j["hit"])},
            "unexpected": sum(1 for w in linked if w.open and w.id not in expected and not w.attempt_open)}


def _sent(w, a: dict) -> str:
    """When the attempt's work was delivered: its wish's newest delivery after the attempt began and
    before its verdict; empty while nothing is. Shown under the attempt, never counted as progress."""
    end = (a.get("judged") or {}).get("at") or "￿"
    ats = [r["at"] for r in w.results if r.get("delivered") and a["at"] <= r["at"] <= end]
    return _iso(max(ats)) if ats else ""


def goal_blocker(goals: list[dict], told: dict, waits: dict[str, str], thread: str, home_thread: str, *, facts=None,
                 rows: list[dict] | None = None) -> str:
    """What holds the top goal, said first in a wake's next lines (letter 12062): the home thread's is the
    first active goal; another thread's is the first goal one of its open wishes serves, else nothing.

    A goal every live wish of which waits on the person names its oldest ask; one with a runnable step
    names that step; otherwise an open ask, an unresolved dependency on a live
    attempt, or the goal's recorded ``now:``. ``rows`` is ``goal_progress`` when the caller holds it."""
    from .wishes import _short

    if rows is None:
        rows = goal_progress(goals, told, waits, facts=facts)
    if thread != home_thread:
        served = {goal_held(w, told) for w in told.values() if w.thread == thread and w.open
                  and w.state != "delivered"}
        rows = [row for row in rows if row["id"] in served]
    if not rows:
        return ""
    goal = rows[0]
    asks = sorted(goal["asks"], key=lambda a: (a["at"], a["wish"]))
    if asks and (goal["blocked"] or not goal.get("move")):
        return f"goal {goal['id']} waits on ask {asks[0]['wish']}: {_short(asks[0]['line'], 80)}"
    if move := goal.get("move"):
        return f"goal {goal['id']} · ready {move['wish']}: {_short(move['step'], 80)}"
    for attempt in goal["trying"]:
        on = attempt.get("park", "")
        wish = told[attempt["wish"]]
        if on and not on.startswith("at:") and wish.open and wish.state != "delivered":
            return f"goal {goal['id']} · {wish.id} waits on {_short(on, 160)}: {_short(wish.line, 80)}"
    return f"goal {goal['id']} · recorded now: {_short(goal['now'], 160)}"


CONVERSATION_PAGE = 50


def conversation_parts(home: Home, person: str | None, letters: list[dict], timings=None) -> dict[str, list[dict]]:
    """Page the enrolled person's letters and direct resident replies before applying any thread limits."""
    from .connector import person_dm

    if not person:
        return {}
    sender = f"person:{person}"
    channels = {
        row["to"] for row in letters
        if not row.get("person") and str(row.get("to", "")).startswith("channel:")
    }
    direct = {channel for channel in channels if person_dm(home, channel) == sender}
    from .plain import for_person

    fields = ("id", "at", "from", "to", "body", "person", "threads", "re", "page", "blobs", "notice", "from_draft", "desk", "pressed_at", "wish", "verdict", "delivery_id", "delivery_receipt")
    wake_notices = ("loom/auth-block-", "loom/parked-", "loom/failed-message-", "loom/wake-refused-",
                    "loom/welcome-")
    rows = [
        {key: row[key] for key in fields if key in row}
        for row in letters
        if (row.get("notice") and row["from"] == "loom" and row.get("to") in direct
            and row["id"].startswith(wake_notices))
        or (not row.get("notice") and (
            row["from"] == sender
            or (not row.get("person") and row["from"] != "loom" and row.get("to") in direct)
        ))
    ]
    # This is the person's chat, so it reads a reply as every other chat does (``router.speak_out``):
    # the words without the ledger's ids. The thread parts keep the letter as written.
    for row in rows:
        if timings is not None and row["id"] in timings:
            row["timing"] = timings[row["id"]]
        if not row.get("person") and row.get("body"):
            row["body"] = for_person(row["body"])
    rows.sort(key=lambda row: (row["at"], row["id"]))
    return conversation_pages(rows)


def conversation_pages(rows: list[dict]) -> dict[str, list[dict]]:
    """Fixed pages of ``CONVERSATION_PAGE`` from the oldest, the remainder kept on the newest page.

    A reload opens the chat at the newest page alone. Cut at every 50th letter, that page held one letter
    right after a boundary (2026-12-10 20:54Z: a reload showed the person's last letter under "Older messages"
    and nothing else of the day). Folding the remainder in keeps the newest page at least a page long; the
    older pages never move, so only the newest refetches when a letter lands."""
    count = max(1, len(rows) // CONVERSATION_PAGE)
    starts = [i * CONVERSATION_PAGE for i in range(count)] + [len(rows)]
    return {f"conversation/{n}": rows[starts[n]:starts[n + 1]] for n in range(count) if rows[starts[n]:starts[n + 1]]}


def ask_sources(calls: list[dict], wishes: dict, letters: dict) -> list[dict]:
    """Keep the source letters of open asks and their parent wishes outside the paged thread history."""
    seen, sources = set(), {}
    for call in calls:
        if call["kind"] != "ask" or call.get("closed") or call.get("stale"):
            continue
        ident = call["wish"]
        while ident and ident not in seen and (wish := wishes.get(ident)):
            seen.add(ident)
            for say in wish["says"]:
                if letter := letters.get(say["id"]):
                    sources[letter["id"]] = letter
            ident = wish.get("parent")
    return list(sources.values())


def compute(home: Home, facts, config, tools: dict, live: dict, person: str | None = None,
            typed: dict | None = None, computers: dict | None = None) -> dict[str, dict]:
    """Every part by name. The index is hashes, counts and short rows; fat rows ride in their own part.

    ``thread/<id>`` carries that thread's letters, wishes, steps, strands and calls. Wishes with no
    thread on the board ride in ``unthreaded``, not on the index: the client fetches the index whole
    on every letter.
    """
    from .asks import Beads
    from .idle import active_goals
    from .drafts import board_drafts
    from .faces import faces

    lap = laps("rc")
    snap, raw, letters, told = board_threads(home, facts, config, person, typed)
    lap("threads")
    identity = _as(home, person)
    if identity["person"]:
        snap.update(board_drafts(facts, identity["person"], letters))
    threads = snap.get("threads") or []
    for thread in threads:
        if computer := (computers or {}).get(thread["id"]):
            thread["computer"] = computer
    from .reply_times import reply_times
    timings, timing_days = reply_times(facts, identity["person"]) if identity["person"] else ({}, [])
    parts = conversation_parts(home, identity["person"], letters, timings)
    by_thread: dict[str, list] = {}
    by_letter = {row["id"]: row for row in letters}
    by_wish = {row["wish"]: row for row in told}
    # A resident-created wish that opened a thread is an assignment unless
    # the board also has a person-facing call for it.
    opened_for = {opened["wish"] for thread in threads for opened in thread.get("opened_for") or ()}
    person_asks = {
        call["wish"] for thread in threads for call in (thread.get("board") or {}).get("calls") or ()
        if call["kind"] == "ask"
    }
    for ident in opened_for - person_asks:
        if (row := by_wish.get(ident)) and row.get("sender") == "resident" and row.get("parent"):
            by_wish[ident] = dict(row, internal_assignment=True)
    told = [by_wish[row["wish"]] for row in told]
    for row in letters:
        for name in row.get("threads") or ():
            by_thread.setdefault(name, []).append(row)
    # A wish row ships in its thread's part; the index keeps counts by state, so a moved wish resends one thread.
    wished: dict[str, list] = {}
    for row in told:
        wished.setdefault(row.get("thread"), []).append(row)
    known = {t["id"] for t in threads}
    counts = {name: dict(Counter(row["state"] for row in rows)) for name, rows in wished.items() if name in known}
    main = main_snapshot(home)
    walker = Beads(facts, main, accepted=accepted_by_kind(facts, fold(facts)))
    inbox = home.main_thread()
    activities: dict[str, list[dict]] = {}
    lap("conversations")
    all_activity = activity_of(facts, told, limit=None)
    lap("activity")
    for event in all_activity:
        if thread := event.get("thread"):
            activities.setdefault(thread, []).append(event)
    bead_rows = beads_of(facts, main, walker)
    lap("beads")
    for t in threads:
        mine = by_thread.get(t["id"], [])
        wished_here = wished.get(t["id"], [])
        # thread_body first: a snapshot key named id, count, letters or wishes must not overwrite the part.
        part = {
            **thread_body(t),
            "id": t["id"], "count": len(mine), "letters": mine, "wishes": wished_here,
            **taped(t, tools, live)}
        if sources := ask_sources((t.get("board") or {}).get("calls") or [], by_wish, by_letter):
            part["ask_sources"] = sources
        if t["id"] != inbox:
            if events := activities.get(t["id"]):
                part["activity"] = events
            part["chain"] = chain_of(walker, chain_starts(walker, t, mine, wished_here), bead_rows)
        parts[f"thread/{t['id']}"] = part
    lap("chains")
    parts["beads"] = bead_rows
    parts["topics"] = topics_of(home.root / "self", letters)
    lap("topics")
    loose = [row for name, rows in wished.items() if name not in known for row in rows]
    if loose:
        parts["unthreaded"] = loose
    # A view goes out only when it keeps the contract; a broken one is named and left out, never pushed.
    yours = yours_view(threads, raw)
    if wrong := view_problems(yours):
        sys.stderr.write(f"view/yours refused: {'; '.join(wrong[:3])}\n")
    else:
        parts["view/yours"] = yours
    rows = wish_rows(threads, told)
    # Work reads what the web's Work reads: the index row (its letter_at and wish row) with the board's calls and
    # the thread part's activity.
    work = work_view([{**index_thread(t, None, by_thread.get(t["id"]), rows.get(t["id"])),
                       "board": t.get("board") or {}, "activity": activities.get(t["id"]) or []} for t in threads],
                     told, inbox)
    if wrong := view_problems(work):
        sys.stderr.write(f"view/work refused: {'; '.join(wrong[:3])}\n")
    else:
        parts["view/work"] = work
    made = made_view(told, letters, inbox, made_look(home, facts))
    if wrong := view_problems(made):
        sys.stderr.write(f"view/made refused: {'; '.join(wrong[:3])}\n")
    else:
        parts["view/made"] = made
    lap("views")
    hashes = {name: digest(part) for name, part in parts.items()}
    lap("hash")
    worn = faces(facts).get(inbox, {}).get("face") if kind_facts(facts, "face") else None
    mood = {"idle": [RESTING_FACE], "running": mood_frames(worn or AWAKE_FACE)}
    index = {"v": 1, **{k: v for k, v in snap.items() if k not in {"at", "log"}},
             "threads": [index_thread(t, counts.get(t["id"]), by_thread.get(t["id"]), rows.get(t["id"])) for t in threads],
             "activity": [e for e in all_activity if e["kind"] != "opened"][:ACTIVITY],
             "wishes": counts, **identity, "person_names": person_names(home.root / "self"), "parts": hashes, "faces": mood}
    if timing_days:
        index["reply_times"] = timing_days
    from .update import offer_status
    if offered := offer_status(facts, home.install_id()):
        index["update_offer"] = offered
    if machines := machines_of(home, facts):
        index["machines"] = machines
    from .reap import rooms_cached
    if (measured := rooms_cached(home)) is not None:
        index["rooms"] = measured
    found = told_of(facts)
    owners = {t["id"]: {"opened-by": t.get("opened_by"), "status": t.get("status")} for t in threads}
    index["goals"] = goal_progress(active_goals(home), found, waits_on(found, owners), facts=facts)
    from .desk import projects
    index["desk_projects"] = projects(home, threads, found, index["goals"])
    index["ios_alerts"] = ios_alerts(home, threads, raw, facts, main)
    parts["index"] = index
    lap("index")
    return parts


def taped(thread: dict, tools: dict, live: dict) -> dict:
    """A thread part's ``tools`` and ``live``: its strands' tapes, the one thing a tape move changes."""
    strands = [s["id"] for s in thread.get("strands") or ()]
    return {"tools": {s: tools[s] for s in strands if s in tools}, "live": {s: live[s] for s in strands if s in live}}


def _as(home: Home, person: str | None) -> dict:
    """The index's ``person`` and ``via``: who a letter typed on the board goes out as (the header's "as ... via ...")."""
    try:
        name, instance, user = person_of(home, person)
    except LookupError:
        return {"person": person, "via": None}
    return {"person": name, "via": f"channel:{instance}/{user}"}


def window(part: dict, before: str | None = None, until: str | None = None, most: int = LETTERS) -> dict:
    """A thread part cut to its newest ``most`` letters older than ``before``; ``until`` reaches back to a target."""
    rows = part.get("letters") or []
    ids = [row["id"] for row in rows]
    end = ids.index(before) if before in ids else len(rows)
    start = max(0, end - most)
    if until in ids:
        start = min(start, ids.index(until))
    return dict(part, letters=rows[start:end], more=start > 0)


class Tools:
    """Each room's tape, re-read only when its trace moved: a few stats per room per tick.

    The rooms are listed again every ``every`` seconds; between listings only a room whose
    tape moved within that span is stat'ed, so a home of hundreds of dead rooms costs a few
    stats per tick, and a quiet room that wakes shows within ``every`` seconds.
    """

    EVERY = 2.0

    def __init__(self, home: Home, every: float | None = None):
        self.home = home
        self.every = self.EVERY if every is None else every
        self.tools, self.live, self.sig = {}, {}, {}
        self.listed, self.ports, self.hot = None, [], {}

    def read(self) -> bool:
        """Re-read the rooms whose trace moved; True when any did. A codex room's calls come from its body.log."""
        now = time.monotonic()
        whole = self.listed is None or now - self.listed >= self.every
        if whole:
            self.listed, self.ports = now, list((self.home.root / "rooms").glob("*/port"))
            self.hot = {strand: at for strand, at in self.hot.items() if now - at < self.every}
        moved, sig = False, {} if whole else dict(self.sig)
        for port in self.ports if whole else [self.home.root / "rooms" / s / "port" for s in self.hot]:
            strand, stamp = port.parent.name, []
            for name in ("tools.jsonl", "body.log", ".paused.json"):
                if name == "body.log" and stamp[0]:
                    stamp.append(None)
                    continue
                try:
                    st = (port / name).stat()
                    stamp.append((st.st_mtime_ns, st.st_size))
                except OSError:
                    stamp.append(None)
            if not (stamp[0] or stamp[1]):
                sig.pop(strand, None)
                continue
            sig[strand] = tuple(stamp)
            if self.sig.get(strand) == sig[strand]:
                continue
            self.hot[strand] = now
            rows = tooltrace.read(port.parent, limit=TOOLS)
            self.tools[strand] = [{"at": _iso(r["at"]), "end": r["end"] and _iso(r["end"]), "tool": r["tool"],
                                   "arg": r["arg"], "cmd": r.get("cmd", ""), "say": r.get("say", ""),
                                   "by": r.get("by", ""), "failed": bool(r.get("failed"))} for r in rows]
            live = tooltrace.live(port.parent)
            self.live[strand] = {"open": [{"at": _iso(c["at"]), "tool": c["tool"], "arg": c["arg"],
                                           "cmd": c.get("cmd", ""), "by": c.get("by", "")} for c in live["open"]],
                                 "say": live["say"], "last_end": live["last_end"] and _iso(live["last_end"]),
                                 "paused": bool(live["paused"]),
                                 "paused_at": _iso(min(c["stopped_at"] for c in live["paused"]))
                                 if live["paused"] else None}
            moved = True
        for gone in set(self.tools) - set(sig):
            self.tools.pop(gone, None)
            self.live.pop(gone, None)
            moved = True
        self.sig = sig
        return moved


class Parts:
    """The parts, recomputed whole on their own thread on a ledger change or verdict deadline.

    A tape alone moving (a body's tool call) re-cuts only the ``tools`` and ``live`` of the thread parts
    over the last compute, at most once per ``TAPE`` s: with bodies live the tapes move several times a
    second, and a whole compute is a large share of a core (busy-cpu). It shares the process's ledger
    reader (one fold, not two), but keeps its own projection cache: a board never sees a tick's
    half-written state. ``changed`` wakes the event streams.

    ``pace`` bounds what recomputing may take: after one that used ``c`` CPU seconds, the next waits
    until ``pace * c`` has passed since it began, so recomputes stay near ``1/pace`` of a core however
    fast the ledger moves (2026-12-07 00:29Z: 67 in 11 min, 38% of a core). A change in that wait is
    not lost, it is in the next one. A person's own letter, and a reply to them, never waits. 0 is no bound.
    """

    def __init__(self, home: Home, config_of, log=None, person: str | None = None, pace: float = 0.0,
                 clock=None, gate=None):
        from .ledger import shared_reader
        self.home, self.config_of, self.log, self.person = home, config_of, log, person
        from .local_chat import LocalChat
        self.local_chat = LocalChat()
        self.recovery = None
        self.gate = gate
        self.reader, self.cache, self.tape = shared_reader(home), {}, Tools(home)
        self.parts: dict[str, dict] = {}
        self.hashes: dict[str, str] = {}
        self.bead_deltas: dict[str, dict] = {}  # previous beads hash → delta, for GET ?since=
        self.revision = None
        self.computer_inputs = self.computer_status = None
        self.computer_threads, self.computers = {}, {}
        self.pace, self.clock, self.not_before = pace, clock or (lambda: time.monotonic()), 0.0
        self.owed = False  # a typed note seen while paced, still to be computed
        self.heard = 0  # conversation letters shown by the last compute
        self.conversation_cursor = None
        self.verdict_deadline: float | None = None
        self.ask_deadline: float | None = None
        self.taped, self.tape_at = False, None  # a tape move not shown yet; when the last one was
        self.usage = None  # loom/usage stamp at the last fuel read; the status line reads those files live
        # Which strand typed a letter through the board: the board's own note, outside the self repo.
        self.typed_path, self.typed, self.typed_mtime = home.root / "loom/board/typed.json", {}, None
        # When the person last opened each tab (POST /v1/loom/seen), for the badges: one person, one small file.
        self.seen_path, self.seen_moved = home.root / "loom/board/seen.json", 0
        self.changed = threading.Condition()
        self.stop = threading.Event()
        self.said: dict[tuple[str, str, str | None], tuple[float, dict]] = {}  # (wish, verdict) -> (when, the answer sent)
        # Files the page put (POST /v1/loom/files), by token, until a letter names them: RAM only, the oldest out first.
        self.uploads: dict[str, tuple[str, str, bytes]] = {}
        # A file a letter already took, by the draft that sent it: a retry of that send (its answer lost) names it again.
        self.spent: dict[str, str] = {}

    def upload(self, name: str | None, mime: str | None, content: bytes) -> dict:
        """Hold one file for the next letter that names it; the answer is the token the letter carries."""
        from .attachment import sniff
        if not content:
            raise ValueError("an empty file")
        if len(content) > UPLOAD_MAX:
            raise ValueError(f"a file is at most {UPLOAD_MAX >> 20} MB")
        clean = re.sub(r"[^A-Za-z0-9._ -]+", "_", (name or "").replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")[:100]
        declared = (mime or "").split(";")[0].strip().lower()
        kind = sniff(content[:64]) or (declared if re.fullmatch(r"[a-z]+/[a-z0-9.+-]+", declared)
                                       else "application/octet-stream")
        token = mint(24)
        with self.changed:
            while self.uploads and sum(len(c) for _, _, c in self.uploads.values()) + len(content) > UPLOADS_HELD:
                self.uploads.pop(next(iter(self.uploads)))
            self.uploads[token] = (clean or "file", kind, content)
        return {"file": token, "name": clean or "file", "mime": kind, "size": len(content)}

    @counted("board")
    def step(self) -> bool:
        """One recompute when the ledger moved, one re-cut of the tapes when only they did, and a fuel splice when
        only ``loom/usage`` moved. True when a part's hash moved.

        Fuel is what the status line reads on each wake. A whole compute stays on the ledger: usage files move
        on their own, and splicing the fuel rows into the index is the whole of that change.
        """
        facts = self.reader.refresh(self.home)
        self.taped |= self.tape.read()
        self.owed |= self._typed()
        # semantic_revision: the loom's own router.renewed heartbeat (6 a minute) is no change here.
        from .lifecycle import main_tip
        repo = self.home.root / "self"
        revision = (id(facts), facts.semantic_revision,
                    main_tip(repo) if (repo / ".git").exists() else "")
        computers = self._computers(facts, revision[2])
        revision += (computers,)
        now = self.clock()
        usage = self._usage_stamp()
        wall = time.time()
        verdict_aged = self.verdict_deadline is not None and self.verdict_deadline < wall
        ask_due = self.ask_deadline is not None and self.ask_deadline <= wall
        due = revision != self.revision or self.owed or verdict_aged or ask_due or not self.parts
        if due and self.parts and now < self.not_before and self._person_letters(facts) <= self.heard:
            due = False
        if due:
            heard, began = self._person_letters(facts) if self.pace else 0, time.thread_time()
            with projection_cache(self.cache), probe("recompute"):
                ask_deadline = min(
                    (w.deferred_until for w in told_of(facts).values()
                     if w.sender == "resident" and w.deferred(wall) and w.open),
                    default=None,
                )
                parts = compute(self.home, facts, self.config_of(), self.tape.tools, self.tape.live, self.person,
                                self.typed, computers)
            not_before = now + self.pace * (time.thread_time() - began)
            verdict_at = min(
                (deadline for name, part in parts.items() if name.startswith("thread/")
                 for call in (part.get("board") or {}).get("calls", [])
                 if (deadline := verdict_deadline(call)) is not None),
                default=None,
            )
            hashes = dict(parts["index"]["parts"], index=digest(parts["index"]))  # compute hashed the others
            old_hash, old_beads = self.hashes.get("beads"), self.parts.get("beads")
            new_hash = hashes.get("beads")
            if old_beads is not None and old_hash and old_hash != new_hash:
                delta = beads_delta(old_hash, old_beads, parts["beads"], new_hash)
                self.bead_deltas[old_hash] = delta
                while len(self.bead_deltas) > BEAD_DELTAS:
                    self.bead_deltas.pop(next(iter(self.bead_deltas)))
                parts["index"] = dict(parts["index"], beads_delta=delta, beads_deltas=dict(self.bead_deltas))
                hashes["index"] = digest(parts["index"])
            self.revision, self.taped, self.tape_at, self.owed = revision, False, now, False
            self.heard, self.not_before = heard, not_before
            self.ask_deadline, self.verdict_deadline = ask_deadline, verdict_at
            self.usage = usage
        elif self.taped and (self.tape_at is None or now - self.tape_at >= TAPE):
            self.taped, self.tape_at = False, now
            parts, hashes = self._retaped()
            if usage != self.usage:
                parts, hashes = self._with_fuel(parts, hashes, usage, facts)
        elif usage != self.usage:
            parts, hashes = self._with_fuel(dict(self.parts), dict(self.hashes), usage, facts)
        else:
            return False
        if hashes == self.hashes:
            return False
        with self.changed:
            self.parts, self.hashes = parts, hashes
            self.changed.notify_all()
        return True

    def _computers(self, facts, tip):
        """Check time-sensitive presence without rebuilding every thread's pin on a quiet poll."""
        from .presence import names, status
        from .router import computer_pins

        inputs = (facts, tip, len(kind_facts(facts, "machines.pin")), len(kind_facts(facts, "machines.name")),
                  getattr(facts, "rebuilds", 0))
        changed = not tip or self.computer_inputs is None or self.computer_inputs[0] is not facts \
            or self.computer_inputs[1:] != inputs[1:]
        if changed:
            inventory = main_snapshot(self.home)
            known = names(facts)
            threads = {}
            for thread, pin in computer_pins(facts, inventory).items():
                if pin and thread in inventory:
                    threads.setdefault((pin, known.get(pin, pin)), []).append(thread)
            changed = threads != self.computer_threads
            self.computer_threads, self.computer_inputs = threads, inputs
        conditions = {pin: status(self.gate, facts, pin)[0] for pin, _ in self.computer_threads}
        if changed or conditions != self.computer_status:
            self.computer_status = conditions
            self.computers = {thread: {"install": pin, "name": name, "status": conditions[pin]}
                              for (pin, name), threads in self.computer_threads.items() for thread in threads}
        return self.computers

    def _person_letters(self, facts) -> int:
        """Count new conversation letters so their presence can bypass the pace."""
        letters = kind_facts(facts, "letter")
        cursor = self.conversation_cursor
        _, offset, count = cursor if cursor is not None and cursor[0] is letters else (None, 0, 0)
        end = len(letters)
        count += sum(_person(f) or str(f.data.get("to") or "").startswith("channel:")
                     for f in letters[offset:end])
        self.conversation_cursor = letters, end, count
        return count

    def _usage_stamp(self) -> tuple:
        """``(name, mtime_ns, size)`` for each ``loom/usage/*.json`` and each key-tank transcript file.

        The status line reads the usage files at each wake; the key row also moves
        when a key request appends to its room's transcript.
        """
        directory = self.home.root / "loom" / "usage"
        if not directory.is_dir():
            return ()
        found = []
        for path in sorted(directory.glob("*.json")):
            try:
                st = path.stat()
            except OSError:
                continue
            found.append((path.name, st.st_mtime_ns, st.st_size))
        from . import tanks
        return (*found, *tanks.key_transcript_stamp(self.home))

    def _fuel_rows(self, index: dict, facts=None) -> list:
        from .snapshot import _fuel
        cores = {row["shell"]: row["cores"] for row in index.get("fuel") or []
                 if isinstance(row, dict) and row.get("cores")}
        return _fuel(self.home, cores, self.config_of().hold_floor_pct, facts=facts)

    def _with_fuel(self, parts: dict, hashes: dict, usage: tuple, facts=None) -> tuple[dict, dict]:
        """The index's fuel rows, replaced when they differ. Cores already on a row stay until the next compute."""
        self.usage = usage
        index = parts.get("index")
        if not isinstance(index, dict):
            return parts, hashes
        fuel = self._fuel_rows(index, facts)
        if (index.get("fuel") or []) == fuel:
            return parts, hashes
        index = dict(index)
        if fuel:
            index["fuel"] = fuel
        else:
            index.pop("fuel", None)
        parts = dict(parts, index=index)
        hashes = dict(hashes, index=digest(index))
        return parts, hashes

    def _retaped(self) -> tuple[dict, dict]:
        """The last compute with each thread part's tapes cut fresh: only a part whose tapes moved is hashed again."""
        parts, hashes = dict(self.parts), dict(self.hashes)
        index = parts["index"]
        for t in index.get("threads") or ():
            name = f"thread/{t['id']}"
            part = parts.get(name)
            if part is None:
                continue
            tape = taped(part, self.tape.tools, self.tape.live)
            if tape["tools"] != part["tools"] or tape["live"] != part["live"]:
                parts[name] = dict(part, **tape)
                hashes[name] = digest(parts[name])
        if hashes != self.hashes:
            parts["index"] = dict(index, parts={k: v for k, v in hashes.items() if k != "index"})
            hashes["index"] = digest(parts["index"])
        return parts, hashes

    def _typed(self) -> bool:
        mtime = self.typed_path.stat().st_mtime if self.typed_path.exists() else None
        if mtime == self.typed_mtime:
            return False
        self.typed, self.typed_mtime = json.loads(self.typed_path.read_text()) if mtime else {}, mtime
        return True

    def send(self, body: str, typed_by: str | None = None, wish: str | None = None,
             verdict: str | None = None, delivery_id: str | None = None,
             thread: str | None = None, from_draft: str | None = None, aside: bool = False, *,
             ask_action: str | None = None, ask_request: str | None = None, files: list[str] | None = None,
             re_: str | None = None, pressed_at: str | None = None, desk: dict | None = None) -> dict:
        """One letter as the person, dropped where the channel's own letters land.

        ``re_`` is the ledger id of the letter it answers, written as the envelope's ``re`` (the field a chat's
        reply carries): the intake binds it to that letter whatever door the letter left by (connector
        ``reply_for_letter``). An id that names no letter in this home is refused here.

        ``files`` are tokens ``upload`` answered: they go beside the letter, where a connector puts a picture's
        bytes, so the intake stores them as the letter's blobs (connector.drain).

        ``aside`` asks the intake for a thread of its own instead of ``thread`` (aside.py). It is refused
        here, before anything is dropped, when no engine has fuel: the composer keeps the text.

        ``wish`` ties it to the wish a call names; ``verdict`` is agree or correct, as the relay writes
        them: an agree on a delivered wish is the intake's own acceptance (connector.ingest), a correct
        is the letter itself. A done on an ask goes as agree too; the intake stamps nothing on an ask.
        """
        if pressed_at is not None:
            from .send_trace import press_time
            pressed_at = press_time(pressed_at)
        files = list(files or ())
        if not body.strip() and not files:
            raise ValueError("empty letter")
        if len(files) > 10 or any(not isinstance(f, str) or not (
                f in self.uploads or (from_draft and self.spent.get(f) == from_draft)) for f in files):
            raise ValueError("a file is gone from the board: attach it again")
        if files and ask_action:
            raise ValueError("an answer to an ask carries no file")
        if wish and not re.fullmatch(r"w-[A-Za-z0-9]{1,32}", wish):
            raise ValueError("wish is a wish id")
        if verdict not in (None, "agree", "correct"):
            raise ValueError("verdict is agree or correct")
        if verdict and not wish:
            raise ValueError("a decision must name the request it answers")
        if delivery_id and (not wish or not verdict or not re.fullmatch(r"wish\.result:[A-Za-z0-9_.:-]{1,128}", delivery_id)):
            raise ValueError("invalid delivery id")
        if typed_by and not re.fullmatch(r"s-[a-z0-9]{2,8}-[a-z0-9]{4,12}", typed_by):
            raise ValueError("typed_by is a strand id")
        if thread is not None and not self.home.routable(thread):
            raise ValueError("unknown thread")
        from .drafts import ID
        if from_draft and not re.fullmatch(ID, from_draft):
            raise ValueError("invalid from_draft")
        if re_ is not None:
            from .connector import reply_for_letter
            from .ledger import read_facts
            if aside or ask_action:
                raise ValueError("an aside or an ask's button answers no letter")
            if not isinstance(re_, str) or len(re_) > 200 or not reply_for_letter(read_facts(self.home), re_):
                raise ValueError("re names no letter in this home")
        from .ask_actions import action_message_id
        ask_id = action_message_id(wish, ask_action, ask_request, verdict=verdict,
                                   aside=aside, from_draft=from_draft)
        if ask_id:
            return self._send(body, typed_by, wish, None, thread=thread, ask_action=ask_action, native=ask_id)
        if aside:
            if wish or verdict:
                raise ValueError("an aside is a new letter, not a verdict")
            from .aside import engine
            engine(self.home)
            return self._send(body, typed_by, None, None, None, None, from_draft, aside=True, files=files, pressed_at=pressed_at)
        if wish and verdict and not from_draft:
            with self.changed:
                again = self.said.get((wish, verdict, delivery_id))
                if again and time.monotonic() - again[0] < VERDICT_REPEAT_S:
                    return again[1]
                sent = self._send(body, typed_by, wish, verdict, delivery_id, thread, files=files, re_=re_, desk=desk)
                self.said[(wish, verdict, delivery_id)] = (time.monotonic(), sent)
                return sent
        return self._send(body, typed_by, wish, verdict, delivery_id, thread, from_draft, files=files, re_=re_,
                          pressed_at=pressed_at, desk=desk)

    def draft(self, data: dict) -> dict:
        from .drafts import desk_fields, fields as draft_fields

        kind = "draft.dropped" if data.get("drop") is True else "draft"
        body = "" if kind == "draft.dropped" else data.get("body")
        fields = draft_fields(kind, data.get("id"), data.get("rev"), body)
        fields.update(desk_fields(data.get("desk")))
        thread = data.get("thread") or self.home.main_thread()
        if not self.home.routable(thread):
            raise ValueError("unknown thread")
        instance, user = person_channel(self.home, self.person)
        ident = f"{user}:board-{mint(10)}"
        drop = self.home.root / "loom/connectors" / instance / "state/in"
        drop.mkdir(parents=True, exist_ok=True)
        envelope = dict(fields, kind=kind, id=ident, to=user, thread=thread, **{"from": user})
        atomic_write(drop / f"{ident}.md", _front(envelope, body))
        from .wake import poke
        poke(self.home.root)
        return {"id": data["id"], "thread": thread}

    def seen(self) -> dict[str, datetime]:
        """The last-seen time of each tab, from ``seen.json``; nothing when it is missing or unreadable."""
        try:
            raw = json.loads(self.seen_path.read_text())
        except (OSError, ValueError):
            return {}
        out = {}
        for name, stamp in (raw.items() if isinstance(raw, dict) else ()):
            if name in VIEWS and isinstance(stamp, str):
                try:
                    out[name] = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                except ValueError:
                    continue
        return out

    def counts(self) -> dict[str, int]:
        """The badge per held view (``views.counts``), the same count brnrd.dev makes."""
        with self.changed:
            held = {name: self.parts.get(f"view/{name}") for name in VIEWS}
        return view_counts({k: v for k, v in held.items() if v is not None}, self.seen())

    def mark_seen(self, view: str) -> dict:
        """A tab was opened: its badge goes to zero. Wakes the event streams, which send the new counts."""
        if view not in VIEWS:
            raise ValueError(f"no view {view!r}")
        stamps = {name: at.strftime("%Y-%m-%dT%H:%M:%S.%fZ") for name, at in self.seen().items()}
        stamps[view] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.seen_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.seen_path, json.dumps(stamps, sort_keys=True))
        with self.changed:
            self.seen_moved += 1
            self.changed.notify_all()
        return {"counts": self.counts()}

    def note_post(self, origin: str, route: str, letter: str, wish: str | None, verdict: str | None) -> None:
        """What this server saw on an accepted POST. Never the body: an overview joins on the letter id."""
        from brr.daemon2.facts import Fact
        from .ledger import append
        data = {"origin": origin, "route": route, "letter": letter}
        if wish:
            data["wish"] = wish
        if verdict:
            data["verdict"] = verdict
        append(self.home, Fact(kind="board.post", by=f"loom:{self.home.install_id()}",
                               id="board.post:" + mint(12), data=data))

    def _send(self, body: str, typed_by: str | None, wish: str | None, verdict: str | None,
              delivery_id: str | None = None, thread: str | None = None,
              from_draft: str | None = None, aside: bool = False, *,
              ask_action: str | None = None, native: str | None = None, files: list[str] | None = None,
              re_: str | None = None, pressed_at: str | None = None, desk: dict | None = None) -> dict:
        instance, user = person_channel(self.home, self.person)
        lands = thread or self.home.main_thread()
        # A retry of Send names the same letter, even before its ledger echo.
        from .drafts import desk_fields, send_id

        native = native or (send_id(from_draft, body) if from_draft else f"board-{mint(10)}")
        ident = f"{user}:{native}"
        drop = self.home.root / "loom/connectors" / instance / "state/in"
        drop.mkdir(parents=True, exist_ok=True)
        fields = {"kind": "letter", "id": ident, "to": user, "from": user, "thread": lands,
                  **desk_fields(desk),
                  **({"from_draft": from_draft} if from_draft else {}),
                  **({"pressed_at": pressed_at} if pressed_at else {}),
                  **({"aside": "yes"} if aside else {}),
                  **({"ask_action": ask_action} if ask_action else {}),
                  **({"delivery_id": delivery_id} if delivery_id else {}),
                  **({"re": re_} if re_ else {}),
                  **({"wish": wish} if wish else {}), **({"verdict": verdict} if wish and verdict else {})}
        if typed_by:
            with self.changed:
                typed = json.loads(self.typed_path.read_text()) if self.typed_path.exists() else {}
                typed[f"letter:{instance}:{ident}"] = typed_by
                self.typed_path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(self.typed_path, json.dumps(typed))
        if files:
            from .attachment import _EXT
            folder = drop / f"{ident}.d"
            folder.mkdir(exist_ok=True)
            with self.changed:
                # A retry finds its files already beside the letter: only the ones not yet written go.
                held = [self.uploads.pop(token) for token in files if token in self.uploads]
                if from_draft:
                    self.spent.update(dict.fromkeys(files, from_draft))
            for index, (name, mime, content) in enumerate(held):
                # The extension types the blob (connector.ingest guesses the mime from the name).
                ext = Path(name).suffix[1:].lower()
                ext = ext if ext.isalnum() else _EXT.get(mime, "")
                atomic_write(folder / (f"{index}.{ext}" if ext else str(index)), content)
        atomic_write(drop / f"{ident}.md", _front(fields, body))
        from .wake import poke
        poke(self.home.root)
        # An aside's thread is named at the intake; the board finds it on the next index.
        return {"id": f"letter:{instance}:{ident}", "thread": lands, **({"aside": True} if aside else {})}

    def run(self) -> None:
        while not self.stop.is_set():
            try:
                self.step()
            except Exception as exc:  # a torn read is retried next tick
                if self.log:
                    self.log(self.home, f"board: {type(exc).__name__}: {exc}")
            self.stop.wait(TICK)


class BoardWithheld(RuntimeError):
    """The cloud refused the board for want of the person's yes (``PUBLISH_WITHHELD_STATUS``): only they give it."""


def ship_part(key: str, part):
    """The copy a push stores. A thread keeps its newest ``PUSH_HISTORY`` letters and the same cap on each tape.

    ``count`` stays the full letter count. Older letters remain on the local loom; brnrd.dev cannot page them.
    """
    if not key.startswith("thread/") or not isinstance(part, dict):
        return part
    out = dict(part)
    rows = out.get("letters")
    if isinstance(rows, list) and len(rows) > PUSH_HISTORY:
        out["letters"] = rows[-PUSH_HISTORY:]
    tools = out.get("tools")
    if isinstance(tools, dict):
        capped = {}
        for strand, calls in tools.items():
            if isinstance(calls, list) and len(calls) > PUSH_HISTORY:
                capped[strand] = calls[-PUSH_HISTORY:]
            else:
                capped[strand] = calls
        out["tools"] = capped
    return out


def _part_log(parts, message: str) -> None:
    """One line in the loom log, through the board's logger when it has one."""
    log = getattr(parts, "log", None)
    home = getattr(parts, "home", None)
    if log is None or home is None:
        return
    log(home, message)


def held_blob(held: dict, root: Path, sha: str) -> Path | None:
    """The blob file for ``sha`` when a held letter carried it (its ``blobs``), else None: never any other blob."""
    named = any(blob.get("sha") == sha
                for name, part in held.items() if name.startswith(("conversation/", "thread/"))
                for row in (part if isinstance(part, list) else part.get("letters") or ())
                if isinstance(row, dict)
                for blob in row.get("blobs") or ())
    path = root / "blobs" / sha
    return path if named and re.fullmatch(r"[0-9a-f]{64}", sha) and path.is_file() else None


class FileAnswers:
    """Answer brnrd.dev's wants for chat pictures from ``blobs/``, so the cloud never stores one.

    A browser asks the cloud for ``/v1/loom/file/<sha>``; the cloud holds the want in RAM (``brnrd.file_proxy``)
    and this thread, parked on ``GET /v1/daemons/loom/files/wanted``, answers each with ``PUT`` (the bytes of a
    picture a held letter carried) or ``DELETE`` (anything else). A failure waits ``RETRY`` s; a cloud without
    the route (404) waits ``ABSENT`` s, so an older server costs one request in ten minutes.
    """

    WAIT, RETRY, ABSENT = 25.0, 30.0, 600.0

    def __init__(self, parts, gate, ready=None):
        """``gate`` is the cloud gate's directory, or a callable answering it (None: no cloud, nothing to do).
        ``ready`` says the cloud holds this board (the Pusher's first push landed): before it no browser can want a
        picture, so nothing is asked."""
        self.parts = parts
        self.gate = gate
        self.ready = ready
        self.told: str | None = None

    def run(self) -> None:
        """Until the board stops (``parts.stop``, as ``Parts.run``)."""
        stop = self.parts.stop
        while not stop.is_set():
            pause = self.once()
            if pause:
                stop.wait(pause)

    def once(self) -> float:
        """One long-poll and its answers; the pause before the next."""
        from brr.gates import cloud
        if self.ready is not None and not self.ready():
            return self.RETRY
        try:
            gate = self.gate() if callable(self.gate) else self.gate
            if gate is None:
                return self.ABSENT
            state = cloud._load_state_from_dir(gate)
            if not state.get("brnrd_url") or not state.get("token"):
                return self.RETRY
            base = state["brnrd_url"].rstrip("/") + "/v1/daemons/loom/files/"
            headers = {"Authorization": f"Bearer {state['token']}"}
            resp = cloud._send("GET", base + "wanted", params={"wait": self.WAIT}, headers=headers,
                               timeout=self.WAIT + 15)
            if resp.status_code == 404:
                return self.ABSENT
            if not 200 <= resp.status_code < 300:
                raise RuntimeError(f"GET /v1/daemons/loom/files/wanted -> {resp.status_code}")
            with self.parts.changed:
                held = self.parts.parts
            shas = [str(sha) for sha in resp.json().get("shas") or () if re.fullmatch(r"[0-9a-f]{64}", str(sha))]
            for sha in shas[:20]:
                path = held_blob(held, self.parts.home.root, sha)
                if path is None:
                    cloud._send("DELETE", base + sha, headers=headers, timeout=30)
                else:
                    cloud._send("PUT", base + sha, data=path.read_bytes(), headers=headers, timeout=60)
            self.told = None
            return 0.0
        except Exception as exc:
            message = f"loom pictures: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}"
            if message != self.told:
                _part_log(self.parts, message)
                self.told = message
            return self.RETRY


class Pusher:
    """The parts whose hash moved, PUT to the cloud (``/v1/daemons/loom/parts``), at most once per ``EVERY`` s.

    The PUT runs on its own thread, one at a time; the cloud answers the hashes it holds, so a restart or a lost
    push resends exactly what it lacks. A batch stays under ``PARTS_CAP`` gzip bytes, the index in the last one.
    A 413 is about that body: one over-cap part is named once, a batch of several is recorded and the loop
    goes on, and the first of those is raised when the step ends. Any other non-2xx raises at once, so a
    withheld board stays on the path it had. Hashes update for the batches that land.
    """

    EVERY, RETRY, BATCH = 3.0, 60.0, 3_000_000

    def __init__(self, parts: Parts):
        self.parts = parts
        self.sent: dict[str, str] = {}
        self.attempted: float | None = None
        self.worker: threading.Thread | None = None
        self.failing: tuple[Exception, object] | None = None
        #: The home gate's refusal while it stands (cloud.HomeSubscriptionNeeded), and the monotonic instant
        #: its Retry-After ends: no push before then, and the loom is told once, not a degraded step.
        self.refused = None
        self.refused_until = 0.0
        self.told: str | None = None
        #: key -> hash already named as over the cap. Unchanged, the next step does not send it again.
        self.over: dict[str, str] = {}
        # sha last accepted by the cloud, and tokens whose revoke the cloud has.
        # Empty after a restart, so the next push sends every live page again.
        self.page_sha: dict[str, str] = {}
        self.page_dead: set[str] = set()
        # Last ledger fold for pages. At most once per RETRY: the verb already pushed.
        self.page_looked: float | None = None
        # A page the cloud refused. Not raised from step, and it does not pace parts.
        self.page_failing: tuple[Exception, object] | None = None
        # The last page error already written to the loom log. Cleared on success.
        self.page_told: str | None = None

    def step(self, config) -> None:
        from .gates import state_dir
        # The gate the snapshot reads: relay_state names it, else loom/gates (a home migrate:gates moved).
        gate = state_dir(self.parts.home.root, config)
        if gate is None:
            return
        with self.parts.changed:
            held, hashes = self.parts.parts, self.parts.hashes
        now = time.monotonic()
        busy = self.worker is not None and self.worker.is_alive()
        wait = self.RETRY if self.failing else self.EVERY
        if self.refused is not None:
            self._tell_refused(self.refused)
        ready = not busy and now >= self.refused_until and (
            self.attempted is None or now - self.attempted >= wait)
        parts_due = any(h != self.sent.get(k) and self.over.get(k) != h for k, h in hashes.items())
        # A pages-only tick must not ride an empty parts batch: that would drop every part.
        # The fold is once a minute, and only on a tick free to push. An idle loom
        # does not stat the ledger on every pass to learn that no page moved.
        pages_due = self._pages_due(now) if ready else False
        if ready and (parts_due or pages_due):
            self.attempted = now
            self.worker = threading.Thread(
                target=self._put, args=(gate, held, hashes, not parts_due, pages_due),
                name="loom-parts", daemon=True)
            self.worker.start()
        if self.failing is not None:
            raise self.failing[0].with_traceback(self.failing[1])

    def _wrapped(self, keys: list[str], batch: dict) -> bytes:
        return gzip.compress(json.dumps({"keys": keys, "parts": batch}, separators=(",", ":")).encode(), 6)

    def _withhold(self, key: str, digest: str, nbytes: int) -> None:
        """Name an over-cap part once. The same hash is not sent again."""
        if self.over.get(key) == digest:
            return
        self.over[key] = digest
        _part_log(self.parts, f"parts withheld {key}: {nbytes} bytes, over 4 MB")

    def batches(self, held: dict, hashes: dict) -> list[bytes]:
        """The gzip bodies of one push: every changed part once, the index last, each body under the cap."""
        keys = sorted(hashes)
        moved = sorted((k for k in keys if self.sent.get(k) != hashes[k] and self.over.get(k) != hashes[k]),
                       key=lambda k: k == "index")
        ready: list[tuple[str, dict, int]] = []
        for key in moved:
            part = ship_part(key, held[key])
            entry = {"hash": hashes[key], "part": part}
            alone = self._wrapped(keys, {key: entry})
            if len(alone) > PARTS_CAP:
                self._withhold(key, hashes[key], len(alone))
                continue
            self.over.pop(key, None)
            ready.append((key, entry, len(alone)))
        groups, batch, size = [], {}, 0
        for key, entry, one in ready:
            if batch and size + one > self.BATCH:
                groups.append(batch)
                batch, size = {}, 0
            batch[key], size = entry, size + one
        if batch:
            groups.append(batch)
        bodies = []
        for group in groups:
            raw = self._wrapped(keys, group)
            if len(raw) <= PARTS_CAP:
                bodies.append(raw)
                continue
            for key, entry in group.items():
                one = raw if len(group) == 1 else self._wrapped(keys, {key: entry})
                if len(one) > PARTS_CAP:
                    self._withhold(key, hashes[key], len(one))
                else:
                    bodies.append(one)
        return bodies

    def _pages_due(self, now: float) -> bool:
        """True when a page fact is ahead of what this process last pushed.

        At most one ledger fold per RETRY. A non-Home never is. The verb already
        pushed the page; this look is the retry and the expiry path.
        """
        if not isinstance(self.parts.home, Home):
            return False
        if self.page_looked is not None and now - self.page_looked < self.RETRY:
            return False
        self.page_looked = now
        from .pages import pages_unsynced
        return pages_unsynced(self.parts.home, self.page_sha, self.page_dead)

    def _put(self, state_dir: Path, held: dict, hashes: dict, pages_only: bool = False,
             sync_pages: bool = True) -> None:
        from brr.gates import cloud
        try:
            state = cloud._load_state_from_dir(state_dir)
            if not state.get("brnrd_url") or not state.get("token"):
                raise RuntimeError("cloud state has no URL or token")
            if not pages_only:
                url = state["brnrd_url"].rstrip("/") + "/v1/daemons/loom/parts"
                headers = {"Authorization": f"Bearer {state['token']}", "Content-Type": "application/json",
                           "Content-Encoding": "gzip"}
                refused_batches = []
                for body in self.batches(held, hashes):
                    resp = cloud._send("PUT", url, data=body, headers=headers, timeout=60)
                    if not 200 <= resp.status_code < 300:
                        if (refused := cloud.home_refusal(resp)) is not None:
                            refused.retry_after = cloud._retry_after_s(resp)
                            raise refused
                        err = RuntimeError(f"PUT /v1/daemons/loom/parts -> {resp.status_code}: {resp.text[:200]}")
                        err.status_code = resp.status_code  # type: ignore[attr-defined]
                        if resp.status_code == 413:
                            named = list((json.loads(gzip.decompress(body)).get("parts") or {}))
                            if len(named) == 1:
                                self._withhold(named[0], hashes.get(named[0], ""), len(body))
                                continue
                            refused_batches.append(err)
                            _part_log(self.parts, str(err).splitlines()[0])
                            continue
                        raise err
                    self.sent = dict(resp.json().get("hashes") or {})
                if refused_batches:
                    raise refused_batches[0]
                self.failing, self.refused, self.told = None, None, None
        except cloud.HomeSubscriptionNeeded as exc:
            # A state only the person changes: no degraded step, one notice, the next push after Retry-After.
            self.failing, self.refused = None, exc
            self.refused_until = time.monotonic() + (exc.retry_after or self.RETRY)
            return
        except Exception as exc:
            from .snapshot import withheld
            if withheld(exc):
                # One named condition for the missing yes, raised until the first 2xx clears it, at RETRY pace.
                exc = BoardWithheld("board withheld: the person has not said yes to showing it on brnrd.dev;"
                                    " they answer there, signed in")
            self.failing = (exc, exc.__traceback__)
            return
        if sync_pages:
            self._sync_pages(state)

    def _sync_pages(self, state: dict) -> None:
        """Push pages without pacing or degrading the parts lane.

        A 451 is the activity lane itself, so it stays on the shared failing
        path. Any other page refusal stays here, and the next parts push still
        runs at EVERY.
        """
        if not isinstance(self.parts.home, Home):
            return
        from brr.gates import cloud
        from .pages import sync_cloud
        try:
            sync_cloud(self.parts.home, state, self.page_sha, self.page_dead)
            self.page_failing = None
            self.page_told = None
        except cloud.HomeSubscriptionNeeded as exc:
            self.failing, self.refused = None, exc
            self.refused_until = time.monotonic() + (exc.retry_after or self.RETRY)
        except Exception as exc:
            from .snapshot import withheld
            if withheld(exc):
                exc = BoardWithheld("board withheld: the person has not said yes to showing it on brnrd.dev;"
                                    " they answer there, signed in")
                self.failing = (exc, exc.__traceback__)
                return
            self.page_failing = (exc, exc.__traceback__)
            self._tell_page(exc)

    def _tell_page(self, exc: Exception) -> None:
        """One loom-log line per distinct page error. The route and the status, never the token."""
        said = str(exc).splitlines()[0]
        if self.page_told == said:
            return
        self.page_told = said
        log = getattr(self.parts, "log", None)
        if log is not None:
            log(self.parts.home, said)


    def _tell_refused(self, refused) -> None:
        """One passive notice per refusal (its text names the trial's end and the account page)."""
        said = str(refused)
        if self.told == said:
            return
        from .ledger import read_facts
        from .loom import notice
        home = self.parts.home
        notice(home, read_facts(home), "home-subscription", said,
               f"brnrd.dev holds the hosted board, phone messages and the relay for this account: {said}",
               "the loom keeps working on this computer; the board's push asks again after the server's "
               "Retry-After and lands on its own once the account subscribes", passive=True)
        self.told = said


def person_channel(home: Home, person: str | None) -> tuple[str, str]:
    """``(instance, user)``: the person's first direct channel on an enabled connector, from people/*/channels.toml."""
    return person_of(home, person)[1:]


def person_of(home: Home, person: str | None) -> tuple[str, str, str]:
    """``(name, instance, user)``: who the board writes as, and the channel it writes through.

    A ``web`` door (the page itself) comes first: a letter typed here is answered here, not in a chat.
    """
    enabled = instances(home)
    for path in sorted((home.root / "self/people").glob("*/channels.toml")):
        if person and path.parent.name != person:
            continue
        for entry in sorted(read_array(path, "channels"), key=lambda e: enabled.get(e.partition(":")[0]) != "web"):
            instance, _, user = entry.partition(":")
            own_relay = enabled.get(instance) == "relay" and re.fullmatch(r"loom:[A-Za-z0-9._-]+", user)
            if instance in enabled and user and (":" not in user or own_relay):
                channel_parts(f"channel:{instance}/{user}", home)
                return path.parent.name, instance, user
    raise LookupError("no person with a direct channel on an enabled connector")


def spa_root() -> Path | None:
    """The SvelteKit build the loopback serves: ``BRNRD_FRONTEND_DIR`` (as the cloud's ``brnrd.spa``), else the
    checkout's ``src/frontend/build``, else the one a wheel ships (``frontend/``, built by release.yml); ``None``
    until one exists. Read per request, so a rebuild lands without a re-exec."""
    configured = os.environ.get("BRNRD_FRONTEND_DIR")
    if configured:
        root = Path(configured).expanduser()
        return root.resolve() if root.is_dir() else None
    for root in (Path(__file__).resolve().parents[3] / "frontend" / "build", Path(__file__).resolve().parent / "frontend"):
        if root.is_dir():
            return root.resolve()
    return None


def spa_file(root: Path, url_path: str) -> Path | None:
    """What a GET of ``url_path`` reads from the build: the file, its prerendered ``<path>.html`` or ``<path>/index.html``,
    else the ``200.html`` shell (the client router owns the path), but never the shell under ``_app/``, where every
    URL is the build's own and a missing chunk must 404 for SvelteKit's stale-build recovery. Nothing outside ``root``."""
    rel = url_path.lstrip("/")
    candidate = (root / rel).resolve()
    if candidate.is_relative_to(root):
        if candidate.is_file():
            return candidate
        if candidate != root and (sibling := candidate.with_name(candidate.name + ".html")).is_file():
            return sibling
        if (child := candidate / "index.html").is_file():
            return child
    if rel == "_app" or rel.startswith("_app/"):
        return None
    shell = root / "200.html"
    return shell if shell.is_file() else None


def handler(parts: Parts, port: int, spa=spa_root, door=None):
    """The board's request handler. Bare, it is the loopback: our own loopback names only, and nothing a
    tunnel or proxy forwarded. With ``door`` (``reach.Door``) it is the reach port: the door's names, its
    sign-in in front of every request, and the page's https origin for a write."""
    from .reach import forwarded
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{host}" for host in hosts}

    def host_ok(headers) -> bool:
        if door is not None:
            return door.host_ok(headers.get("Host"))
        return headers.get("Host") in hosts and not forwarded(headers)

    def origin_ok(headers) -> bool:
        if door is not None:
            return door.origin_ok(headers.get("Origin"), headers.get("Host"))
        return headers.get("Origin") in origins

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, payload, etag: str | None = None):
            if etag and self.headers.get("If-None-Match") == f'"{etag}"':
                self.send_response(HTTPStatus.NOT_MODIFIED)
                self.send_header("ETag", f'"{etag}"')
                self.end_headers()
                return
            raw = json.dumps(payload, separators=(",", ":")).encode()
            self.send_response(HTTPStatus.OK if etag or "error" not in payload else HTTPStatus.NOT_FOUND)
            self.send_header("Content-Type", "application/json")
            if len(raw) > 4096 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                raw = gzip.compress(raw, 5)
                self.send_header("Content-Encoding", "gzip")
            if etag:
                self.send_header("ETag", f'"{etag}"')
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if not host_ok(self.headers):  # DNS rebinding: only our own names; a forwarded request is not local
                self.send_error(HTTPStatus.FORBIDDEN, "host")
                return
            if door is not None and not door.admit(self):
                return
            url = urlsplit(self.path)
            # Before the SPA fallback: an unknown token is 404, not 200.html.
            if url.path.startswith("/p/"):
                return self._page(url.path.removeprefix("/p/"))
            if url.path == "/v1/loom/local" and door is None:
                sample = parts.recovery.sample if parts.recovery else None
                return self._json({"delayed": bool(sample and time.monotonic() - sample[0] >= 30)})
            if url.path == "/v1/site":
                from .site import frontend_tree
                return self._json({"deployment": "loopback", "tree": frontend_tree(spa()), "features": []})
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            path = url.path.removeprefix("/v1/loom/")
            with parts.changed:
                held, hashes, deltas = parts.parts, parts.hashes, parts.bead_deltas
            if url.path == "/v1/loom/send-owner":
                return self._json({"owner": "loopback:" + digest(str(parts.home.root.resolve()))})
            if url.path == "/v1/loom/events":
                return self._events()
            if path == "beads" and query.get("since"):
                since = query["since"]
                current = hashes.get("beads")
                composed = compose_deltas(deltas, since, current)
                if composed is not None:
                    return self._json(composed, composed["hash"])
                part = held.get("beads")
                if part is None:
                    return self._json({"error": "no part beads"})
                return self._json(part, current)
            if found := re.fullmatch(r"file/([0-9a-f]{64})", path):
                return self._blob(found[1], held)
            if re.fullmatch(r"conversation/[0-9]{1,10}", path):
                part = held.get(path)
                if part is not None:
                    return self._json(part, hashes[path])
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if path in {"index", "beads", "topics", "unthreaded", *VIEW_PATHS} or path.startswith("thread/"):
                part = held.get(path)
                if part is None:
                    return self._json({"error": f"no part {path}"})
                if path.startswith("thread/") and ("before" in query or "until" in query):
                    return self._json(window(part, query.get("before"), query.get("until")))
                if path.startswith("thread/"):
                    cut = window(part)
                    return self._json(cut, digest(cut))
                return self._json(part, hashes[path])
            if not url.path.startswith("/v1/"):
                return self._file(url.path)
            self.send_error(HTTPStatus.NOT_FOUND)

        def _page(self, token: str):
            """GET /p/<token>. The body is ``not found`` and the token is not in it: the link is the key."""
            from .pages import page_headers, read_page
            body = read_page(parts.home, token)
            if body is None:
                raw = b"not found"
                self.send_response(HTTPStatus.NOT_FOUND)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(HTTPStatus.OK)
            for name, value in page_headers():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _blob(self, sha: str, held: dict):
            """GET /v1/loom/file/<sha>: a file a held letter carried (its ``blobs``), never any other blob."""
            path = held_blob(held, parts.home.root, sha)
            if path is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            from .attachment import sniff
            raw = path.read_bytes()
            mime = sniff(raw[:64])
            images = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/heic"}
            self.send_response(HTTPStatus.OK)
            if mime not in images:
                from urllib.parse import quote
                mime = "application/octet-stream"
                name = (parse_qs(urlsplit(self.path).query).get("name") or ["file"])[0]
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name, safe=""))
                self.send_header("Content-Security-Policy", "sandbox")
            self.send_header("Content-Type", mime)
            self.send_header("X-Content-Type-Options", "nosniff")
            # named by its sha: the bytes under one name never change
            self.send_header("Cache-Control", "private, max-age=31536000, immutable")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _file(self, url_path: str):
            root = spa()
            found = spa_file(root, url_path) if root else None
            if found is None:
                self.send_error(HTTPStatus.NOT_FOUND, "no SPA build" if root is None else None)
                return
            raw = found.read_bytes()
            kind = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html",
                    ".json": "application/json", ".svg": "image/svg+xml", ".woff2": "font/woff2"}.get(found.suffix)
            kind = kind or mimetypes.guess_type(found.name)[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
            # hashed chunks never change under one name; every page points at one build's chunks, so it revalidates
            immutable = url_path.startswith("/_app/immutable/")
            self.send_header("Cache-Control", "public, max-age=31536000, immutable" if immutable else "no-cache")
            if len(raw) > 4096 and kind != "font/woff2" and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                raw = gzip.compress(raw, 5)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            # A write needs our own Host (DNS rebinding), an Origin from our set (a missing one is not
            # ours) and Sec-Fetch-Site: same-origin. The page's fetch sets only Content-Type; a browser
            # attaches the other two on a same-origin POST, and both are forbidden headers, so the page
            # cannot set them. A client that omits either is not the page. A foreign page cannot send
            # application/json without a preflight we never answer. Same gate for every POST on this server.
            origin = self.headers.get("Origin")
            if not host_ok(self.headers):
                self.send_error(HTTPStatus.FORBIDDEN, "host")
                return
            if door is not None and not door.admit(self):
                return
            if not origin_ok(self.headers) or (self.headers.get("Sec-Fetch-Site") or "").strip() != "same-origin":
                self.send_error(HTTPStatus.FORBIDDEN, "origin")
                return
            expected = self.headers.get("X-Outbox-Account")
            if expected is not None and expected != "loopback:" + digest(str(parts.home.root.resolve())):
                self.send_error(HTTPStatus.CONFLICT, "account changed")
                return
            if self.path == "/v1/loom/trace":
                from .send_trace import clean_trace, TRACE_CAP
                raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), TRACE_CAP + 1))
                for record in clean_trace(raw):
                    if parts.log:
                        parts.log(parts.home, "board-send " + json.dumps(record, ensure_ascii=True))
                self.send_response(204)
                self.end_headers()
                return
            if urlsplit(self.path).path == "/v1/loom/files":
                self._upload()
                return
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                self.send_error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
                return
            if self.path == "/v1/loom/local" and door is None:
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                    if not 0 < size <= 131072:
                        raise ValueError("Check message size.")
                    turn = json.loads(self.rfile.read(size))
                    return self._json(parts.local_chat.reply(turn))
                except (ValueError, RecursionError) as exc:
                    return self._json({"failure": str(exc) if type(exc) is ValueError else "Invalid turn."})
            if self.path not in {"/v1/loom/letters", "/v1/loom/drafts", "/v1/loom/seen"}:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            try:
                data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1 << 20)))
                if self.path == "/v1/loom/drafts":
                    self._json(parts.draft(data))
                    return
                if self.path == "/v1/loom/seen":
                    self._json(parts.mark_seen(data.get("view")))
                    return
                wish, verdict = data.get("wish") or None, data.get("verdict") or None
                sent = parts.send(str(data["body"]), data.get("typed_by") or None, wish, verdict,
                                  data.get("delivery_id") or None, data.get("thread") or None,
                                  data.get("from_draft") or None, data.get("aside") is True,
                                  ask_action=data.get("ask_action"), ask_request=data.get("ask_request"),
                                  files=data.get("files") or None, re_=data.get("re") or None, desk=data.get("desk"),
                                  pressed_at=self.headers.get("X-Pressed-At") or data.get("pressed_at"))
            except (ValueError, KeyError, TypeError, AttributeError, LookupError) as exc:
                raw = json.dumps({"error": str(exc)}).encode()
                self.send_response(HTTPStatus.BAD_REQUEST)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            try:
                parts.note_post(origin, urlsplit(self.path).path, sent["id"],
                                wish if isinstance(wish, str) else None,
                                verdict if isinstance(verdict, str) else None)
            except Exception as exc:  # the letter landed; its record must not turn the answer into an error
                if parts.log:
                    parts.log(parts.home, f"board: {type(exc).__name__}: {exc}")
            self._json(sent)

        def _upload(self):
            # Raw bytes, typed by Content-Type: not a CORS-safelisted type for an image, and the Origin and
            # Sec-Fetch-Site gate above already ran, so only the page puts a file.
            raw_length = (self.headers.get("Content-Length") or "").strip()
            length = int(raw_length) if raw_length.isdecimal() else -1
            try:
                if length < 0:
                    raise ValueError("a file upload needs its length")
                if length > UPLOAD_MAX:
                    raise ValueError(f"a file is at most {UPLOAD_MAX >> 20} MB")
                name = (parse_qs(urlsplit(self.path).query).get("name") or [""])[0]
                held = parts.upload(name, self.headers.get("Content-Type"), self.rfile.read(length))
            except ValueError as exc:
                raw = json.dumps({"error": str(exc)}).encode()
                self.send_response(HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length > UPLOAD_MAX else HTTPStatus.BAD_REQUEST)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)
                return
            self._json(held)

        def _events(self):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b": " + b" " * 2048 + b"\n\n")  # past a proxy's first buffer
            seen, mark, told = None, None, None
            try:
                while not parts.stop.is_set():
                    with parts.changed:
                        if parts.hashes.get("index") == seen and parts.seen_moved == mark:
                            parts.changed.wait(15)
                        current, opened = parts.hashes.get("index"), parts.seen_moved
                    moved = bool(current) and current != seen
                    if moved:
                        seen = current
                        self.wfile.write(f"event: index\ndata: {current}\n\n".encode())
                    # After the index: a badge moves when the views move (the index hash covers them) or a tab opens.
                    if moved or opened != mark:
                        mark = opened
                        if (fresh := parts.counts()) != told:
                            told, moved = fresh, True
                            self.wfile.write(f"event: counts\ndata: {json.dumps(fresh, separators=(',', ':'))}\n\n".encode())
                    if not moved:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


class LoopbackServer(ThreadingHTTPServer):
    """``socketserver`` queues 5 unaccepted connections. A page asks for its scripts all at once, and macOS resets
    each connection past the queue, so the page failed to start; 128 is the kernel's own ceiling there."""

    request_queue_size = 128
    daemon_threads = True


def serve(parts: Parts, port: int, spa=spa_root) -> ThreadingHTTPServer:
    """The loopback shell: GET ``/v1/loom/{index,thread/<id>,beads,topics,unthreaded,events}`` (beads takes ``?since=<hash>``),
    GET ``/p/<token>`` for a page this home published, POST ``/v1/loom/letters``, and every other GET outside
    ``/v1/`` from the SPA build ``spa()`` names (its ``/`` is the board), on 127.0.0.1. A page is loopback too."""
    server = LoopbackServer(("127.0.0.1", port), handler(parts, port, spa))
    if port == 0:  # a test's free port: the Host check needs the bound one
        server.RequestHandlerClass = handler(parts, server.server_address[1], spa)
    threading.Thread(target=server.serve_forever, name="board-http", daemon=True).start()
    return server
