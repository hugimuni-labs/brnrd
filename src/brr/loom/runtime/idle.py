"""What an idle body could move, and the one mess it should not walk past (conatus step 1).

The keepalive said "nothing new arrived: stop", and a body took the hook's
word over stance's "fuel left and a queue ahead: take its top". When the
week's fuel is ahead of pace, the keepalive and a quiet-face boundary carry
the top candidate acts instead, each drawn from what is already derived:
the person's order, a red or stale own pull request, the stalest wait, a
wish never read, a child thread quiet for days with nothing in hand. They are
inputs: the body first names what the person and it need most now and the
route there, takes the act on that route and logs the pick, or says what the
route waits on.
Behind pace a thread's own block carries nothing: resting is then the right call.
The person can lower the share of a week an engine may spend on that
(``initiative_share``, default 100, or ``initiative_share_<shell>``). A letter
is never gated by it.

The inbox's idle block shows active goals and every engine whose week is
ahead of pace. The scheduled pass still draws candidates across open threads.
One unease line rides the same places, on every thread, whatever the pace. The loom writes ``port/in/idle.md``
and ``port/in/unease.md``; the jack reads those and the gauge, never the ledger.
A show is one quiet face, named by its fact, or one keepalive. Rendering the
same face again does not count.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .home import is_git
from .usage import _reset

TOP = 3
WEEK = 7 * 86400.0
STALE_PR = 86400.0
QUIET_THREAD = 3 * 86400.0
# ``idle.md``'s mtime is the stamp: acts are derived at most this often per room, as the board paces its parts.
EVERY = 300.0
# Shown this many times with the same key, the unease line says nothing was done about it.
SHOWN_ACT = 5
HEAD = "no letter owed, fuel ahead of pace"
_NO_GOALS = "no active goal: write one under goals/"
_GOAL_FIELDS = ("stands", "next", "now", "stake")
_ASK = (": first name in one line what the person and you need most now, and the route there. "
        'These are inputs, not a menu: take one only if it is on that route (`wish <id> --pick "<why>"`), '
        "or say in one line what the route waits on")
# Words that put a wish's next step in a person's hands; their names are added from the ledger.
WAITS_ON = r"his|her|hers|him|he|she|the person"
_WAKE_NOTE = re.compile(r"\[(?:Folded|Cut|the wake (?:folded|cut)) [^\]\n]*\]\n")
# Fixed parts of a wake, and the loom's own reservation around them, recomputed at this pace
# while the README is unchanged. A README edit busts both at once. One slot per root and
# thread: the next key drops the previous parts, README included.
_CUT: dict[tuple, tuple[float, tuple[int, int], tuple[int | None, int]]] = {}
_AROUND: dict[str, tuple[tuple, float, int]] = {}
_WAKE = None


def ahead(value, now: float | None = None, *, share: float = 100.0) -> bool:
    """Used fuel is under ``share`` percent of the week that has elapsed.

    Share 100 is today's test, the same comparison: fuel left exceeds time
    left. Below that, used < share × elapsed. An unknown or refreshing gauge,
    or one with no week window, is not ahead. A letter's answer does not call this.
    """
    week = next((w for w in (value or {}).get("windows") or ()
                 if isinstance(w, dict) and w.get("name") == "week"), None)
    if week is None or not _reset(week):
        return False
    now = time.time() if now is None else now
    to_go = min(max(_reset(week) - now, 0.0) / WEEK, 1.0)
    try:
        left = float(week["left_pct"]) / 100
        share = float(share)
    except (KeyError, TypeError, ValueError):
        return False
    # At 100 the algebra (1 - left) < (1 - to_go) is not the same float
    # comparison. Keep the one the gates have always used.
    if share == 100:
        return left > to_go
    if share <= 0:
        return False
    return (1.0 - left) < (share / 100.0) * (1.0 - to_go)


def pace(value, now: float | None = None, *, share: float = 100.0) -> str:
    """``week 92% left, 78% of it to go``, and the share when it is not 100."""
    week = next(w for w in value["windows"] if w.get("name") == "week")
    now = time.time() if now is None else now
    to_go = min(max(_reset(week) - now, 0.0) / WEEK, 1.0)
    text = f"week {float(week['left_pct']):g}% left, {to_go:.0%} of it to go"
    if float(share) != 100:
        text += f", initiative share {float(share):g}%"
    return text


def share_for(home, shell: str | None) -> float:
    """The percent of this shell's week initiative may spend."""
    from .config import initiative_share
    return initiative_share(home.root, shell)


def _age(seconds: float) -> str:
    from .threads import _age as age
    return age(seconds)


def _epoch(at: str) -> float:
    return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()


def _people(facts) -> frozenset[str]:
    """Each person's name a letter came from, for reading whom a wish's next step waits on."""
    from .ledger import kind_facts
    from .project import cached_projection
    return cached_projection(facts, "idle.people", (), lambda rows: frozenset(
        re.sub(r"^(?:person:|p-)", "", sender) for f in kind_facts(rows, "letter")
        if (sender := str(f.data.get("from") or "")).startswith(("person:", "p-"))) - {""})


def waits_on_person(wish, people=()) -> bool:
    """The newer of the latest park and the latest left's first step puts the next step in a person's hands.

    A read that is a finding, not a park, says nothing about who moves next.
    """
    said = []
    if wish.reads and wish.reads[-1]["reading"].startswith("waiting:"):
        said.append((wish.reads[-1]["at"], wish.reads[-1]["reading"]))
    if wish.left and wish.left.get("steps"):
        said.append((wish.left["at"], str(wish.left["steps"][0])))
    if not said:
        return False
    words = "|".join([WAITS_ON, *(re.escape(name) for name in sorted(people))])
    return re.search(rf"\b(?:{words})\b", max(said)[1], re.IGNORECASE) is not None


def _shared(home, facts, now: float | None) -> dict:
    """The reads boredom draws on, once per call however many threads are ranked."""
    from .lifecycle import CLOSED, main_snapshot
    from .queues import queues
    from .receipts import receipts
    from .threads import pr_cards
    from .waits import parker, unresolved
    from .wishes import told, waits_on
    now = time.time() if now is None else now
    found = told(facts)
    main = main_snapshot(home)
    heads = waits_on(found, main)
    heard: dict[str, list] = {}
    for wish in sorted(found.values(), key=lambda w: (w.born, w.id)):
        if wish.open and wish.state == "heard" and wish.sender != "resident":
            heard.setdefault(wish.thread, []).append(wish)
    return {
        "now": now, "found": found, "main": main, "q": queues(found, heads),
        "people": _people(facts), "cards": pr_cards(home),
        "receipts": receipts(facts, home.install_id()), "parked": [(parker(home, facts, wish, read), wish, read)
                   for wish, read in unresolved(found, facts)],
        "heard": heard,
        "open": [name for name, row in main.items() if row.get("status") not in CLOSED],
    }


def _top_wish(shared, thread: str, held: set[str]):
    return next((w for w in [*shared["q"].mine, *shared["q"].idle]
                 if w.thread == thread and w.id not in shared["q"].blocked and w.id not in held
                 and not waits_on_person(w, shared["people"])), None)


def _top_line(wish) -> str:
    from .wishes import _short
    return (f'{wish.id} is this thread\'s top in their order ({wish.state}): "{_short(wish.line, 60)}"'
            f' — `wish {wish.id} --pick "<why>"` and build its next step')


def _prs(shared, thread: str) -> list[tuple]:
    out = []
    for receipt in shared["receipts"].get(thread, ()):
        card = shared["cards"].get(f"{receipt.repo}#{receipt.number}") or {}
        if receipt.merge_commit or card.get("state") != "open":
            continue
        try:
            age = shared["now"] - _epoch(card["pushed"])
        except (KeyError, TypeError, ValueError):
            age = 0.0
        out.append((receipt, card, age))
    return out


def _stale_line(receipt, card, age: float) -> str:
    return (f"#{receipt.number} {card.get('ci') or 'pending'}, untouched {_age(age)}: "
            "push what it lacks, ask for its review, or close it")


def _park_line(wish, read, now: float) -> str:
    from .wishes import _short
    reading = read["reading"].removeprefix("waiting:").strip()
    return (f'{wish.id} parked {_age(now - _epoch(read["at"]))} on "{_short(reading, 50)}": '
            "check whether it turned; re-park, or move it")


def _heard_line(wish) -> str:
    from .wishes import _short
    if wish.sender == "self":
        # A friction a body recorded: the resident's own work item, nobody's ask.
        return (f'own {wish.id}: "{_short(wish.line, 60)}" — build it, move it, or '
                f'`wish {wish.id} --drop "<why>"`')
    return (f'{wish.id} is heard, never read: "{_short(wish.line, 60)}" — '
            f'`wish {wish.id} --read "<what it asks>"`')


def _quiet_line(row) -> str:
    match = re.fullmatch(r"idle (\d+)d", row["now"])
    if (row["status"] in {"settled", "retired"} or not match or row["owed"] or row.get("prs")
            or row.get("waits") or int(match[1]) * 86400 < QUIET_THREAD):
        return ""
    return (f"thread {row['thread']} quiet {match[1]}d with nothing in hand: "
            "write to it with its next step, or settle it")


def _held(shared, thread: str) -> tuple[list, set[str]]:
    parked = sorted(((wish, read) for owner, wish, read in shared["parked"] if owner == thread),
                    key=lambda row: row[1]["at"])
    return parked, {wish.id for wish, _ in parked}


def _one(shared, thread: str, children) -> list[str]:
    """One thread's acts, in the order a thread's own block has always used."""
    parked, held = _held(shared, thread)
    out: list[str] = []
    top = _top_wish(shared, thread, held)
    if top is not None:
        out.append(_top_line(top))
    for receipt, card, age in _prs(shared, thread):
        if card.get("ci") == "red":
            out.append(f"#{receipt.number} is red: read the failing run, fix and push")
        elif age >= STALE_PR:
            out.append(_stale_line(receipt, card, age))
    for wish, read in [row for row in parked if not row[1]["wait"].get("on")][:1]:
        out.append(_park_line(wish, read, shared["now"]))
    for wish in shared["heard"].get(thread, ()):
        if not (top and wish.id == top.id):
            out.append(_heard_line(wish))
    for row in children:
        line = _quiet_line(row)
        if line:
            out.append(line)
    return out[:TOP]


def _inbox(shared, thread: str, children) -> list[str]:
    """Every open thread's acts, most owed first, each line carrying its thread.

    Reds, then each thread's top in the person's order, then stales, prose parks,
    heard-never-read wishes, and the quiet children this thread already opened.
    The children table is the boundary's; it is not run again here.
    """
    order = {w.id: n for n, w in enumerate([*shared["q"].mine, *shared["q"].idle])}
    items: list[tuple] = []
    for name in shared["open"]:
        parked, held = _held(shared, name)
        top = _top_wish(shared, name, held)
        if top is not None:
            items.append(((1, order.get(top.id, 10**9), name, top.id), f"{name}: {_top_line(top)}"))
        for receipt, card, age in _prs(shared, name):
            ident = (name, str(receipt.repo), receipt.number)
            if card.get("ci") == "red":
                items.append(((0, -age, *ident), f"{name}: #{receipt.number} is red: read the failing run, fix and push"))
            elif age >= STALE_PR:
                items.append(((2, -age, *ident), f"{name}: {_stale_line(receipt, card, age)}"))
        prose = sorted((row for row in parked if not row[1]["wait"].get("on")), key=lambda row: row[1]["at"])
        if prose:
            wish, read = prose[0]
            items.append(((3, read["at"], name, wish.id), f"{name}: {_park_line(wish, read, shared['now'])}"))
        for wish in shared["heard"].get(name, ()):
            if top and wish.id == top.id:
                continue
            items.append(((4, wish.born, wish.id), f"{name}: {_heard_line(wish)}"))
    for row in children:
        line = _quiet_line(row)
        if not line:
            continue
        days = int(re.fullmatch(r"idle (\d+)d", row["now"])[1])
        items.append(((5, -days, row["thread"]), f"{thread}: {line}"))
    items.sort(key=lambda item: item[0])
    return [line for _, line in items[:TOP]]


def candidates(home, facts, thread: str, children=(), now: float | None = None) -> list[str]:
    """Up to ``TOP`` acts, most owed first, one line each.

    The inbox ranks across every open thread and prefixes each line with its
    thread. Any other thread's list is its own work, unprefixed, as before.

    ``children`` are the boundary's own ``thread_table`` rows for what this
    thread opened: the table is the dearest read here, so it is never run twice.
    """
    from .home import HOME_THREAD
    shared = _shared(home, facts, now)
    if thread == HOME_THREAD:
        return _inbox(shared, thread, children)
    return _one(shared, thread, children)


_GOALS: dict = {}


def active_goals(home, tip: str | None = None) -> list[dict[str, str]]:
    """Read the public fields of active, landed goals, once per self main tip: every boundary asks."""
    from .lifecycle import main_tip

    repo = home.root / "self"
    if not is_git(repo):
        return []
    tip = tip or main_tip(repo)
    key = (str(repo), tip)
    if key not in _GOALS:
        if len(_GOALS) > 16:
            _GOALS.clear()
        _GOALS[key] = _read_goals(repo, tip)
    return [dict(goal) for goal in _GOALS[key]]


def _read_goals(repo, tip: str) -> list[dict[str, str]]:
    from .selfrepo import ReadmeError, git, parse_frontmatter

    goals = []
    entries = git(repo, "ls-tree", "-z", tip, "goals/").stdout
    for entry in entries.split("\0"):
        meta, _, path = entry.partition("\t")
        if not path.endswith(".md") or not meta.startswith(("100644 blob ", "100755 blob ")):
            continue
        try:
            goal, _ = parse_frontmatter(git(repo, "show", f"{tip}:{path}").stdout)
        except ReadmeError:
            continue
        if goal.get("status") != "active":
            continue
        if not all(isinstance(goal.get(field), str) and goal[field] for field in _GOAL_FIELDS):
            continue
        goals.append({"id": Path(path).stem, **{field: goal[field] for field in _GOAL_FIELDS}})
    return goals


def goal_lines(home, now: float | None = None, *, told=None, waits=None,
               repo=None, tip: str | None = None, facts=None,
               previous_tip: str = "", expand: bool = False, whole: bool = False) -> list[str]:
    """Read landed goals. Age follows the last commit that touched each file.

    ``whole`` folds nothing: a fresh body's reading (review.py, :func:`goal_tree`).

    ``repo`` and ``tip`` read a commit other than the home self's main. The landing
    measures the tree about to leave, not the one already on main.
    """
    from .lifecycle import main_tip
    from .selfrepo import git

    own = home.root / "self"
    repo = Path(repo) if repo is not None else own
    if not is_git(repo):
        return []
    now = time.time() if now is None else now
    if tip is None:
        tip = main_tip(repo)
    if is_git(own) and repo.resolve() == own.resolve() and tip == main_tip(own):
        goals = active_goals(home, tip)
    else:
        goals = _read_goals(repo, tip)
    previous = {g["id"]: g["now"] for g in active_goals(home, previous_tip)} if previous_tip else {}
    resolved = set()
    lines = []
    if told is not None:
        from .board import goal_progress

        goals = goal_progress(goals, told, waits or {}, now=now, facts=facts)
        if expand and facts is not None:
            from .home import notice_id
            from .ledger import kind_facts
            from .waits import live_rows, subject

            notices = {fact.id for fact in kind_facts(facts, "letter")}
            resolved = {wish.id for wish, read in live_rows(told, facts)
                        if notice_id("wait", subject(wish, read)) in notices}
    for goal in goals:
        name = goal["id"]
        path = f"goals/{name}.md"
        changed = git(repo, "log", "-1", "--format=%ct", tip, "--", f":(literal){path}").stdout.strip()
        days = int((now - int(changed)) // 86400) if changed else 0
        unmoved = f" · unmoved {days}d" if days >= 3 else ""
        if told is None:
            lines.append(f"goal {name}: {goal['stands']} · next: {goal['next']}"
                         f" · now: {goal['now']} · stake: {goal['stake']}{unmoved}")
            continue
        note = goal["now"]
        if previous.get(name) == note:
            date = re.match(r"\d{4}-\d{2}-\d{2}", note)
            day = date[0] if date else datetime.fromtimestamp(int(changed), timezone.utc).date().isoformat()
            note = f"{day} · unchanged, whole in goals/"
        stake = " ".join(goal["stake"].split())
        if not whole:
            stake = re.split(r"[.!?;](?:\s|$)", stake, maxsplit=1)[0]
        next_step = " ".join(goal["next"].split())
        from .cues import tried_line
        tried = tried_line(facts, name, now) if facts is not None else ""
        lines.append("\n".join([
            f"goal {name}: next: {next_step} · stake: {stake}{unmoved}",
            *goal_tree(dict(goal, now=note), compact=not whole, expand=expand, now=now, resolved=resolved,
                       whole=whole),
            *([tried] if tried else []),
        ]))
    return lines


def _attempt_wait(goal: dict, attempt: dict) -> str:
    """Who this attempt waits on, from the asks that block it and from its park. Empty when neither says."""
    asks = [a for a in (goal.get("asks") or ()) if a.get("blocks") == attempt.get("wish")]
    parts = [f"{a.get('waits', '')}: {a.get('wish', '')}"
             for a in sorted(asks, key=lambda a: (a.get("at", ""), a.get("wish", "")))]
    if attempt.get("park"):
        parts.append(" ".join(str(attempt["park"]).split()))
    if not parts:
        return ""
    return " · waits on " + " · ".join(parts)


#: The compact cuts of :func:`goal_tree` and what each becomes in a whole one, in characters:
#: a title, a judged title, an ask or expectation, a verdict.
WHOLE = {50: 110, 40: 80, 70: 600, 60: 240}


def goal_tree(goal: dict, *, compact=False, expand=False, now=0, resolved=(), whole=False) -> list[str]:
    """A goal's branches at a decision moment (linking step 5): what waits on the person, what is mine,
    and what we are trying with what we expect (threads/attempts).

    ``yours``: its open asks, oldest first, at most three. ``mine``: the first runnable step, else the
    goal's ``now``. ``overdue`` and ``trying``: every unjudged attempt with its expectation and date,
    and who it waits on when an ask or a park says so. ``judged``: the last three verdicts and the
    score. A delivery is not listed: it is output, not progress. ``whole`` lists every ask, and keeps
    whole what a choice turns on: expectations and waits. Costs go, titles and verdicts keep their first words.
    """
    from .wishes import _short as short

    def _short(text, size):
        return short(text, WHOLE.get(size, size) if whole else size)

    out = []
    asks = sorted(goal.get("asks") or (), key=lambda a: (a["at"], a["wish"]))
    shown = asks if whole else asks[:3]
    for ask in shown:
        out.append(f"  yours · {ask['wish']}: {_short(ask['line'], 70)} · since {ask['at'][:10]}")
    if len(asks) > len(shown):
        out.append(f"  yours · +{len(asks) - len(shown)} more open asks: brnrd runtime asks")
    if (move := goal.get("move")) and (not compact or expand):
        out.append(f"  mine · ready {move['wish']}: {move['step']}")
    if compact or whole or not move:
        out.append(f"  mine · now: {goal['now']}")
    for t in goal.get("trying") or ():
        moved = f" · moved {t['moved']}× before judging" if t["moved"] else ""
        moved += f" · delivered {t['sent'][5:10]}" if t.get("sent") else ""
        wait = _attempt_wait(goal, t)
        if compact:
            try:
                due = _epoch(t["by"])
            except ValueError:
                due = now
            if not expand or (due > now + 3 * 86400 and t["wish"] not in resolved):
                if not wait and not t.get("sent"):
                    wait = " · no recorded wait"
                out.append(f"  trying · {t['wish']}: by {t['by'][:10]}{moved}{wait}")
                continue
            status = "overdue" if t["overdue"] else "trying"
            line, expect, cost = (_short(" ".join(t[field].split()), size)
                                  for field, size in (("line", 50), ("expect", 70), ("cost", 40)))
            judge = f" · judge it: wish {t['wish']} --judge keep|change|stop" if t["overdue"] else ""
            out.append(f"  {status} · {t['wish']}: {line} · expects {expect}"
                       f" · by {t['by'][:10]} · cost {cost}{moved}{judge}{wait}")
            continue
        if t["overdue"]:
            out.append(f"  overdue · {t['wish']}: {_short(t['line'], 50)} · expected {_short(t['expect'], 70)}"
                       f" · by {t['by'][0 if whole else 5:10]}{moved} · judge it: wish {t['wish']} --judge keep|change|stop{wait}")
        else:
            out.append(f"  trying · {t['wish']}: {_short(t['line'], 50)} · expects {_short(t['expect'], 70)}"
                       f" · by {t['by'][0 if whole else 5:10]}{'' if whole else ' · cost ' + _short(t['cost'], 40)}{moved}{wait}")
    for j in goal.get("judged") or ():
        came = "came true" if j["hit"] else "did not come true"
        sent = f"delivered {j['sent'][5:10]}, " if j.get("sent") else ""
        out.append(f"  {j['verdict']} · {_short(j['line'], 40)} ({sent}judged {j['at'][5:10]}): {came}; "
                   f"{_short(j['came'], 60)}")
    score = goal.get("score") or {}
    if score.get("judged"):
        out.append(f"  judged {score['judged']} · came true {score['hit']}")
    if "trying" in goal and not goal["trying"]:
        if compact:
            out.append("  no open attempt: wish --goal …")
        else:
            out.append(f"  no open attempt: what are we trying, and what do we expect? "
                       f"wish <w-id> --goal {goal['id']} --because … --expect … --by … --cost …")
    if goal.get("unexpected"):
        out.append(f"  {goal['unexpected']} linked with no expectation: give each its four parts, or --goal none")
    return out


#: Days without a fact after which an open wish counts as stale, and the counts the pile line gives.
STALE_DAYS = (7, 14, 30)
#: Past this many wishes untouched for 14 days, the pile line stops being quiet.
STALE_LOUD = 30


def pile_lines(told: dict, now: float | None = None) -> list[str]:
    """The whole open list once, as a shape (linking step 5, design part 5), for the home thread's wake.

    Delivered wishes wait on the person's verdict and expire on their own: they are not the pile.
    The five stalest are named, so the morning pass can give three of them an outcome.
    """
    from .wishes import _short
    now = time.time() if now is None else now
    rows = []
    for wish in told.values():
        if not wish.open or wish.state == "delivered" or not wish.at:
            continue
        try:
            moved = datetime.fromisoformat(wish.at).timestamp()
        except ValueError:
            continue
        rows.append((int((now - moved) // 86400), wish))
    if not rows:
        return []
    rows.sort(key=lambda r: (-r[0], r[1].id))
    counts = [sum(age > days for age, _ in rows) for days in STALE_DAYS]
    if not counts[0]:
        return []  # A pile with nothing stale is not news.
    head = (f"pile: {len(rows)} open wishes · untouched " +
            " · ".join(f">{days}d {n}" for days, n in zip(STALE_DAYS, counts)))
    stalest = " · ".join(f"{w.id} {age}d {_short(w.line, 36)}" for age, w in rows[:5] if age > STALE_DAYS[0])
    work = ("give three an outcome this pass: drop, `--same-as <w-id>`, settle with what it became, "
            "or keep with a new `--left` and a date")
    if counts[1] >= STALE_LOUD:
        work = f"{counts[1]} past 14d is past {STALE_LOUD}: work three before resting; " + work
    return [head, f"  stalest · {stalest}", f"  {work}"]


def inbox_block(home) -> str:
    lines = goal_lines(home) or [_NO_GOALS]
    if fuel := fuel_line(home):
        lines.append(fuel)
    return "\n".join(lines) + "\n"


def is_goal_block(block: str) -> bool:
    return block.startswith(("goal ", _NO_GOALS))


def close_block(block: str, unease: str) -> str:
    """Put unease after the block. A goal is a stop miss, not a line to read."""
    if unease:
        block += unease + "\n"
    return block


def fuel_line(home, now: float | None = None) -> str:
    """``fuel readings: codex week 65% left, 3.8d to reset; grok 71%, 1.5d``.

    Every configured engine whose week is ahead of its own initiative share,
    in ``shells`` order. An engine below its share, or with no reading, is
    left out. Cached readings only: this never starts a collector.
    """
    from .usage import reading, shells
    parts = []
    for name in shells(home):
        share = share_for(home, name)

        def display(value, share=share):
            at = time.time() if now is None else now
            if not ahead(value, at, share=share):
                return None
            week = next(w for w in value["windows"] if isinstance(w, dict) and w.get("name") == "week")
            days = max(_reset(week) - at, 0.0) / 86400
            return f"{float(week['left_pct']):g}%", f"{days:.1f}d"

        shown = display(reading(home, name, cached_only=True, display=display))
        if shown is None:
            continue
        pct, days = shown
        if not parts:
            parts.append(f"{name} week {pct} left, {days} to reset")
        else:
            parts.append(f"{name} {pct} left, {days}")
    return ("fuel readings: " + "; ".join(parts)) if parts else ""


def wants_block(home, shell, thread: str) -> bool:
    """Whether this boundary keeps an idle block.

    A thread's own block follows its room's shell and that shell's share.
    The inbox's boredom is the resident's: any configured engine ahead of
    its own share is enough.
    """
    from .home import HOME_THREAD
    from .usage import reading
    if shell:
        share = share_for(home, shell)

        def display(value):
            return ahead(value, share=share)

        if display(reading(home, shell, display=display)):
            return True
    return thread == HOME_THREAD and bool(fuel_line(home))


def render(lines: list[str], fuel: str = "") -> str:
    """The block a quiet face and ``idle.md`` carry: one unit to the jack's news."""
    if not lines and not fuel:
        return ""
    text = f"{HEAD}{_ASK}\n"
    if fuel:
        text += fuel.rstrip("\n") + "\n"
    return text + "".join(f"  - {line}\n" for line in lines)


def keepalive(lines: str, value, stop_news: str, *, pace_text: str | None = None,
               share: float = 100.0) -> str:
    """The pace fact, the derived act rows, and the stop's news.

    The instruction that used to follow the pace is gone. A goal is a stop miss.
    """
    said = pace(value, share=share) if pace_text is None else pace_text
    kept = [line for line in lines.splitlines() if line.startswith("  - ") or line.startswith("fuel readings:")]
    return f"fuel ahead of pace ({said})\n" + "".join(line + "\n" for line in kept) + stop_news


def _seed_wake():
    """The packaged wake recipe. It imports nothing and has no suffix, so it is loaded by path."""
    global _WAKE
    if _WAKE is None:
        import importlib.util
        from importlib.machinery import SourceFileLoader
        from .selfrepo import seed_root
        path = seed_root() / "core" / "loom" / "wake"
        loader = SourceFileLoader("brnrd_seed_wake", str(path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        if spec is None:
            raise ImportError(f"seed wake has no spec: {path}")
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        _WAKE = module
    return _WAKE


def _bytes_removed(original: str, rendered: str) -> int:
    """Original bytes no longer visible: the wake's own fold and clip notes are not original."""
    notes = sum(len(match.group(0).encode("utf-8")) for match in _WAKE_NOTE.finditer(rendered))
    kept = len(rendered.encode("utf-8")) - notes
    return max(0, len(original.encode("utf-8")) - kept)


def _around(home, root: Path, thread: str, facts, key: tuple) -> tuple[int, int]:
    """Bytes ``run_wake`` reserves before the recipe fits the README (briefing, topic heads,
    wishes), and how many of them it gets back by folding the wishes."""
    slot = _AROUND.get(thread)
    if slot and slot[0] == key and time.monotonic() - slot[1] < EVERY:
        base = slot[2]
    else:
        from .briefing import lease_shell, section as briefing_section
        from .selfrepo import _wake_topics
        base = len((briefing_section(home, shell=lease_shell(facts, thread))
                    + _wake_topics(root, thread, None)).encode("utf-8"))
        _AROUND[thread] = (key, time.monotonic(), base)
    extra, foldable = "", 0
    try:
        from .lifecycle import main_snapshot
        from .selfrepo import wishes_foldable
        from .wishes import told, waits_on, wake_wishes
        main = main_snapshot(home)
        found = told(facts)
        extra = wake_wishes(facts, thread, main.get(thread, {}).get("plan_rows") or (), told=found)
        foldable = wishes_foldable(thread, extra)
        if thread == home.main_thread():
            from .queues import queues, render
            extra += render(queues(found, waits_on(found, main)))
    except Exception:  # noqa: BLE001 - a wishes section that fails reserves nothing; the cut still reads the rest
        extra, foldable = "", 0
    return base + len(extra.encode("utf-8")), foldable


def _readme_stamp(path: Path) -> tuple[int, int, int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns, stat.st_ino


def readme_cut(home, facts, thread: str, root: Path | None = None,
               scratch: Path | None = None, room: Path | None = None, *,
               around: int | None = None, foldable: int = 0) -> tuple[int, int, str, int] | None:
    """``(cut, size, text, budget)``: README bytes the next wake would not show, the file's
    size, its text, and the recipe's budget in that wake.

    The one count for the unease line and the compaction (compact.py), and the stop's
    table's own: the wake is ``nextboot.render`` of the self's recipe at ``root`` (the
    home's by default), never the packaged seed, and the count is ``nextboot.shape``'s.
    The reservation is ``run_wake``'s, measured against an empty occasion: the next
    letter's size is not known at a quiet stop. The loom parts around the recipe are
    what ``room`` received at its last wake (``nextboot.reserved``); without one, rebuilt
    here (:func:`_around`). ``foldable`` of them are the Wishes' to give back when the
    README would be cut (``nextboot.next_wake``); it is read with ``around`` when that is
    not given. ``scratch`` holds the part, the occasion and the core, the
    home's loom/ by default (a body cannot write there: its room's port/). One render
    per README and recipe budget in ``EVERY``. None when it cannot be measured, or when the
    recipe refuses the wake (exit 3): trimming the README would not deliver it.
    """
    import subprocess

    from . import nextboot
    from .nextboot import recipe_limit, reserved
    root = Path(root) if root is not None else home.root / "self"
    path = root / "threads" / thread / "README.md"
    try:
        stamp = _readme_stamp(path)
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if stamp is None:
        return None
    size = len(text.encode("utf-8"))
    key = (str(root), thread, *stamp)
    if around is None:
        around, foldable = reserved(room), nextboot.foldable(room)
        if around is None:
            around, foldable = _around(home, root, thread, facts, key)
    try:
        limit = recipe_limit(root, around)
    except ValueError:
        return None
    slot = _CUT.get(key)
    if slot and slot[1] == (limit, foldable) and time.monotonic() - slot[0] < EVERY:
        cut, limit = slot[2]
    else:
        loom = Path(scratch) if scratch is not None else home.root / "loom"
        work = loom / "wake-next" / (thread.replace("/", "_") or "_")
        try:
            now, _wake, around = nextboot.next_wake(room, thread, text, around, foldable, clone=root, scratch=work)
            asked, limit = (limit, foldable), recipe_limit(root, around)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        cut = None if now.refused else now.cut
        for old in [item for item in _CUT if item[:2] == key[:2] and item != key]:
            del _CUT[old]
        _CUT[key] = (time.monotonic(), asked, (cut, limit))
    return None if cut is None else (cut, size, text, limit)


def _readme_unease(home, facts, thread: str, room=None) -> tuple[str, str] | None:
    """The README is cut at wake when the recipe folds or clips it and the wake still fits.

    The line names what a compaction of its biggest dated section would free and
    the command (compact.hint), and stays at every stop until the cut is gone.
    """
    return _cut_unease(readme_cut(home, facts, thread, room=Path(room) if room else None), thread)


def _cut_unease(found, thread: str) -> tuple[str, str] | None:
    if not found or found[0] <= 0:
        return None
    cut, size, text, _budget = found
    from .compact import hint
    more = hint(text, cut, thread)
    more = f" {more[0].upper()}{more[1:]}" if more else ""
    return (f"readme:{thread}",
            f"unease: cut {cut} of {size} README bytes at wake. Whole on disk.{more}")


def landed_cut(clone: Path, thread: str) -> str:
    """The line ``send-self`` prints when the README it landed is cut at wake, else "".

    The README has no budget of its own: it gets what the wake's other parts leave.
    So this is :func:`readme_cut` on the landed file, against what the thread's last wake
    really held around it (``wake.sizes``), with Held at its share when it took less.
    Letters are left out, as at the stop: they have no ceiling, and reserving for one
    would flag every README. "" outside a home's room, or when the recipe refuses the
    wake whatever the README.
    """
    from .home import home_of_room
    from .ledger import kind_facts, read_facts
    from .nextboot import loom_bytes
    from .selfrepo import HELD_SHARE, wake_budget
    room = clone.parent
    if clone.name != "self" or room.parent.name != "rooms":
        return ""
    home = home_of_room(room)
    facts = read_facts(home)
    woken = [fact.data for fact in kind_facts(facts, "wake.sizes") if fact.data.get("thread") == thread]
    last = woken[-1] if woken else {}
    held = wake_budget() // HELD_SHARE
    around, foldable = loom_bytes(last.get("parts"), held), int(last.get("foldable") or 0)
    if around is None:  # a thread that never woke, or woke minimal
        stamp = _readme_stamp(clone / "threads" / thread / "README.md") or ()
        around, foldable = _around(home, clone, thread, facts, (str(clone), thread, *stamp))
        around += held
    found = readme_cut(home, facts, thread, clone, room / "port",
                       room if last.get("strand") == room.name else None, around=around, foldable=foldable)
    if not found or found[0] <= 0:
        return ""
    cut, size, _text, budget = found
    return (f"threads/{thread}/README.md is {size} bytes and a wake would cut {cut} of them "
            f"({budget}-byte budget, shared with the wake's other parts). "
            "Move older Now entries to an archive file in the thread's folder and link it from the README.")


def _who(home, head: str) -> str:
    """Who an ask waits on, as a person would say it. Never a hardcoded name."""
    from .person_names import label, names
    repo = home.root / "self"
    if head.startswith(("person:", "p-")):
        return label(head, names(repo))
    if head != "operator":
        return head
    titled = names(repo)
    if len(titled) == 1:
        return next(iter(titled.values()))
    folder = repo / "people"
    on_disk = sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []
    if len(on_disk) == 1:
        return on_disk[0]
    return "the person"


def _ask_unease(home, facts, now: float) -> tuple[str, str] | None:
    """The oldest ask to a person, older than seven days, with no answer. Inbox only."""
    from .lifecycle import main_snapshot
    from .waits import wish_waiters
    from .wishes import told, waits_on
    found = told(facts)
    heads = waits_on(found, main_snapshot(home))
    oldest = None
    for wish in found.values():
        head = heads.get(wish.id, "")
        if not (wish.open and wish.sender == "resident" and not wish.answer and head
                and not head.startswith("thread:")):
            continue
        try:
            age = now - _epoch(wish.born)
        except (TypeError, ValueError):
            continue
        if age <= WEEK:
            continue
        if oldest is None or (wish.born, wish.id) < (oldest[0].born, oldest[0].id):
            oldest = (wish, age, head)
    if oldest is None:
        return None
    wish, age, head = oldest
    waiters = wish_waiters(home, facts, found, wish.id, datetime.fromtimestamp(now, timezone.utc))
    advice = "follow it up once, or close it"
    if waiters:
        threads = ", ".join(f"thread:{thread}" for thread in sorted({thread for _, _, thread in waiters}))
        advice = f"write to {threads} first · {len(waiters)} ride on this"
    return (f"ask:{wish.id}",
            f"unease: ask {wish.id} to {_who(home, head)} unanswered {_age(age)}: {advice}")


def unease(home, facts, thread: str, room, now: float | None = None) -> tuple[str, str]:
    """``(key, line)`` for the one mess, first source wins; ``("", "")`` when there is none.

    A README cut at wake, then (inbox only) the oldest unanswered ask to a person
    older than seven days. A scar's block count is not a source: ``hands.json`` is
    keyed by program, so the same count would land on every scar that names it.
    Per-scar attribution is a later step.
    """
    from .home import HOME_THREAD
    now = time.time() if now is None else now
    found = _readme_unease(home, facts, thread, room)
    if found:
        return found
    if thread == HOME_THREAD:
        found = _ask_unease(home, facts, now)
        if found:
            return found
    return "", ""


_UNEASE_JOBS: queue.SimpleQueue = queue.SimpleQueue()
_UNEASE_LOCK = threading.Lock()
_UNEASE_PENDING: set[tuple[Path, str]] = set()
_UNEASE_WORKER: threading.Thread | None = None
_UNEASE_RETRY_AT: dict[tuple[Path, str], float] = {}


def unease_pending(home, thread: str) -> bool:
    with _UNEASE_LOCK:
        return (home.root, thread) in _UNEASE_PENDING


def queue_unease(home, facts, thread: str, room: Path) -> bool:
    """Hand the recipe to one serial worker, with at most one measure per thread in flight."""
    from .home import HOME_THREAD
    from .nextboot import foldable, reserved

    global _UNEASE_WORKER
    key = (home.root, thread)
    with _UNEASE_LOCK:
        if _UNEASE_WORKER is None or not _UNEASE_WORKER.is_alive():
            _UNEASE_WORKER = threading.Thread(
                target=_measure_unease, args=(_UNEASE_JOBS,), name="readme-unease", daemon=True,
            )
            _UNEASE_WORKER.start()
        if key in _UNEASE_PENDING:
            return True
        now = time.monotonic()
        for expired in [item for item, retry_at in _UNEASE_RETRY_AT.items() if retry_at <= now]:
            del _UNEASE_RETRY_AT[expired]
        if key in _UNEASE_RETRY_AT:
            return False
        _UNEASE_PENDING.add(key)
    try:
        root = home.root / "self"
        readme = root / "threads" / thread / "README.md"
        stamp = _readme_stamp(readme)
        # Keep the mutable tick projections on the tick thread.
        around, spare = reserved(room), foldable(room)
        if around is None and stamp is not None:
            around, spare = _around(home, root, thread, facts, (str(root), thread, *stamp))
        fallback = _ask_unease(home, facts, time.time()) if thread == HOME_THREAD else None
        _UNEASE_JOBS.put((home, thread, room, readme, stamp, around, spare, fallback))
        return True
    except BaseException:
        with _UNEASE_LOCK:
            _UNEASE_PENDING.discard(key)
        raise


def _defer_unease(key: tuple[Path, str]) -> None:
    with _UNEASE_LOCK:
        _UNEASE_RETRY_AT[key] = time.monotonic() + EVERY


def _measure_unease(jobs: queue.SimpleQueue) -> None:
    while True:
        home, thread, room, readme, stamp, around, spare, fallback = jobs.get()
        key = (home.root, thread)
        result = error = None
        try:
            if _readme_stamp(readme) == stamp:
                cut = readme_cut(home, (), thread, room=room, around=around,
                                 foldable=spare) if stamp is not None else None
                result = _cut_unease(cut, thread) or fallback or ("", "")
        except Exception as exc:  # noqa: BLE001 - keep the previous receipt and back off
            error = exc
            _defer_unease(key)
        finally:
            with _UNEASE_LOCK:
                _UNEASE_PENDING.discard(key)
        if error is not None:
            logging.getLogger(__name__).warning("unease for %s skipped: %s", thread, error)
        try:
            if result is not None and _readme_stamp(readme) == stamp and room.is_dir():
                publish_unease(room, *result)
        except Exception as exc:  # noqa: BLE001 - keep the previous receipt and back off
            _defer_unease(key)
            logging.getLogger(__name__).warning("unease for %s skipped: %s", thread, exc)


def publish_unease(room, key: str, line: str) -> None:
    """``port/in/unease.md`` is the line without its shown-count.

    No key clears the count and leaves an empty file. The file's mtime is the
    stamp: a boundary reuses it inside ``EVERY`` while the README is unchanged.
    """
    from .home import atomic_write
    room = Path(room)
    path = room / "port" / "in" / "unease.md"
    record = room / "port" / "unease.json"
    if not key or not line:
        record.unlink(missing_ok=True)
        atomic_write(path, "")
        return
    atomic_write(path, key.rstrip("\n") + "\n" + line.rstrip("\n") + "\n")


def present_unease(room, now: float | None = None, mark: str | None = None) -> str:
    """The line as shown. The same ``mark`` counts once; no mark counts every call.

    Five or more adds the acted-on suffix. A quiet-face render passes its fact
    as the mark. A keepalive passes none, and leaves the last mark in place so
    that face is not counted again on the next render. A key that is not the
    one published is dropped. An empty file is a computed miss: it stays, so
    its mtime still throttles, and the count record is cleared.
    """
    from .home import atomic_write
    room = Path(room)
    path = room / "port" / "in" / "unease.md"
    record_path = room / "port" / "unease.json"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        record_path.unlink(missing_ok=True)
        return ""
    key, _, base = text.partition("\n")
    key, base = key.strip(), base.strip()
    if not key or not base:
        record_path.unlink(missing_ok=True)
        return ""
    now = time.time() if now is None else now
    try:
        kept = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kept = {}
    entry = kept.get(key) if isinstance(kept, dict) else None
    held = entry if isinstance(entry, dict) and entry.get("since") else None
    if held and mark and held.get("mark") == mark:
        count = int(held.get("n") or 0)
        since = str(held["since"])
    else:
        if held:
            count = int(held.get("n") or 0) + 1
            since = str(held["since"])
        else:
            count = 1
            since = time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(now))
        stored = {"n": count, "since": since}
        kept_mark = mark or (held.get("mark") if held else None)
        if kept_mark:
            stored["mark"] = kept_mark
        atomic_write(record_path, json.dumps({key: stored}, sort_keys=True) + "\n")
    if count < SHOWN_ACT:
        return base
    return (f"{base} (shown {count} times since {since}, nothing changed: "
            "act, take it to the person, or retire it)")
