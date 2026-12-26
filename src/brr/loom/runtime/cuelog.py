"""Which cues a body was shown, and what it did next.

A cue is a line the jack or the wake puts in front of a body that asks it for a move it
was not making: the line holds the stop, names a runtime verb that writes, or tells the
body what to decide or name. Three things that look like one are not. A refusal, a wall hit
or a scar note is about the call in hand. A pointer to a listing (``brnrd runtime threads``)
asks for nothing. The ids of letters already shown (``owed: … (shown before)``) carry no ask
of their own. ``NAMED`` gives the known cues their names; a line that has the property and no
name is still counted, as ``other: <its first words>``.

:func:`asks` reads the hook's own output, so a cue counted live and one read back from an
engine's session file are the same cue. The jack writes one ``cue.shown`` fact per output that
asks for something, and one per rest, with the engines whose week was ahead of pace. The body
sees none of it.

:func:`table` pairs each showing with what the same strand recorded before its next stop, or
within ``WITHIN`` minutes. An act anywhere in that window wins over an exit. Pairing is order
in time, never cause: cues shown together share one answer.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from .ledger import kind_facts

KIND = "cue.shown"
WITHIN = 30
#: A park on work this body began this many minutes before the cue is that work, not an exit.
BEGUN = 30
#: ``rest --why`` is written by the stop it explains, a moment after that stop began.
REST_GRACE = 60.0

_SPEECH = (
    ("person still waiting", re.compile(r"^\S.* still waiting \d+ min(?::|$)")),
    ("person waiting", re.compile(r"^\s*(?:live chat, )?\S.* is waiting for you(?:,|:|$)")),
)
NAMED = (
    *_SPEECH,
    ("letter", re.compile(r"^(?:- \S+ · from .+ · reply \S+|owed letters, each with its reply)")),
    ("goals question", re.compile(r"^goals for \S+:\d+\. ")),
    ("pick", re.compile(r"^pick for \S+:\d+: ")),
    ("can move", re.compile(r"^Rest held: ")),
    ("steps left", re.compile(r"^(?:left\? |what is left on a wish moved)")),
    ("open work", re.compile(r"^Work left on this thread ")),
    ("README", re.compile(r"^Before resting: ")),
    ("context mark", re.compile(r"^context \d+k, past the ")),
    ("next boot", re.compile(r"^next boot of ")),
    ("left in room", re.compile(r"^left in room: ")),
    ("session processes", re.compile(r"^still running in this body's session")),
    ("receipts", re.compile(r"^irreversible acts this gen made")),
    ("broken guard", re.compile(r"^a path guard is broken")),
    ("kept folder", re.compile(r"^uncommitted changes in a kept folder")),
    ("known folder", re.compile(r"^you touched the known folder")),
    ("hand note", re.compile(r"^something blocked you this wake")),
    ("paused call", re.compile(r"^paused: ")),
    ("unease", re.compile(r"^unease: ")),
    ("face?", re.compile(r"^face\? ")),
    ("idle acts", re.compile(r"^(?:no letter owed, fuel ahead of pace|fuel ahead of pace \()")),
    ("keep going", re.compile(r"^keep going on what you ")),
    ("before resting, name", re.compile(r"^(?!Before).* · before resting, name what you ")),
    ("rest price", re.compile(r"^(?:rest price: |held next: rest costs |rest costs )")),
    ("old asks", re.compile(r"^asks too old to wait on: ")),
    ("held next", re.compile(r"^held next: ")),
    ("long wait", re.compile(r"^this wait idles ")),
    ("over budget", re.compile(r"^budget: ")),
)
#: Cues whose instructions run over several lines, up to the next blank one.
_LONG = frozenset(("steps left", "open work", "README", "context mark", "session processes", "receipts", "old asks"))
#: Lines about the call in hand, or under a named cue as its own instructions.
_NOT = re.compile(r"^(?:now: |note \(|<!-- |owed: |gone: |status: |wakes at: |opened: |idle: |runs? |refused|no mark|"
                  r"the wall held|asks: |goal |people: |stream|New since the last held stop|Rest held on |- |\* )")
_LOOKS = "threads|wishes|letter|preview|asks|graph|recall|cost|ledger|trust|scars|receipt|lib|gauge|runtime"
_ASKS = re.compile(rf"brnrd runtime (?!(?:{_LOOKS})\b)[a-z]|\?$")
_UNMOVED = re.compile(r"^goal \S+: .* · unmoved \d+d$", re.M)
_HELD = re.compile(r"^## Held\n(.*?)(?=^## |\Z)", re.M | re.S)
_ASKED = re.compile(r"^## Goals, whole\nYou are a fresh body: ", re.M)
_GOALS = re.compile(r"^## Goals, whole\n(.*?)(?=^## |\Z)", re.M | re.S)

#: The events where a turn ended: the window after a cue closes at the next one.
STOPS = ("stop", "rest", "woke")
HELD = re.compile(r"^Rest held", re.M)
ACTS = {"wish.result": "result", "wish.pick": "pick", "wish.judged": "judgement", "wish.verdict": "wish closed",
        "branch.published": "commit", "pr.opened": "commit", "pr.merged": "commit", "page": "page"}
EXITS = {"goal.confirm": "goal --confirm", "note": "--note", "hold": "hold", "reincarnate": "molt"}
LANDED = "self landing"
READ = (KIND, "letter", "wish", "wish.goal", "wish.read", "wish.left", "rest.why", "run", "lease", *ACTS, *EXITS)


@dataclass
class Showing:
    """One hook output, or one rest. ``event``: start, wake, pre, post, stop (cues held it), rest
    (it was let go, nothing said), woke (what a letter or a clock said to end the hold)."""

    at: float
    strand: str
    event: str
    asks: list[str] = field(default_factory=list)
    shell: str = ""
    ahead: list[str] | None = None  # engines ahead of pace; None when no reading was at hand
    runs: int = 0


def asks(text: str, *, pre: bool = False) -> list[str]:
    """The names of the cues in one hook output, each once, in order.

    ``pre``: before a call the jack speaks about that call, so only a waiting person counts.
    Indented lines are a letter's words or a row under a cue already named."""
    found: list[str] = []
    preview = section = False
    for line in text.splitlines():
        if not line.strip():
            preview = section = False
            continue
        if line.startswith("STOP PREVIEW"):
            preview = True  # it repeats the holds below it
        if preview:
            continue
        rows = _SPEECH if pre or line[0].isspace() else NAMED
        name = next((name for name, shape in rows if shape.search(line)), "")
        if name:
            section = name in _LONG
        elif not (pre or section or line[0].isspace() or _NOT.search(line)) and _ASKS.search(line):
            name = "other: " + " ".join(line.split()[:4])
        if name and name not in found:
            found.append(name)
    return found


def wake_asks(text: str) -> list[str]:
    """The wake's own cues: a goal said to stand unmoved, and the pick asked after a molt."""
    parts = [found.group(1) for shape in (_HELD, _GOALS) if (found := shape.search(text))]
    return [*(["pick"] if _ASKED.search(text) else []),
            *(["goal unmoved"] if any(_UNMOVED.search(part) for part in parts) else [])]


def ahead_now(home) -> list[str]:
    """Every engine whose week is ahead of its own share, from readings already on disk."""
    from .idle import ahead, share_for
    from .usage import reading, shells
    return [name for name in shells(home)
            if ahead(reading(home, name, cached_only=True), share=share_for(home, name))]


def record(room, event: str, found: list[str], *, strand: str, gen: int, shell: str = "", runs: int = 0) -> None:
    """One fact for one showing. It never waits on another writer: a cue lost to a held lock
    is a hole in a count, a hook that waits costs the body."""
    from brr.daemon2.facts import Fact

    from .home import home_of_room
    from .ledger import LockContended, try_append
    from .port import mint
    home = home_of_room(room)
    data = {"strand": strand, "gen": gen, "event": event, "asks": found}
    if event == "rest":
        data.update(shell=shell, ahead=ahead_now(home), runs=runs)
    try:
        try_append(home, Fact(kind=KIND, by=f"strand:{strand}", id="cue.shown:" + mint(12), data=data))
    except LockContended:
        pass


def _epoch(at) -> float:
    from .idle import _epoch as epoch
    return epoch(at)


def showings(facts, since: float) -> list[Showing]:
    out = []
    for fact in kind_facts(facts, KIND):
        if (at := _epoch(fact.at)) >= since:
            d = fact.data
            out.append(Showing(at, d["strand"], d["event"], list(d["asks"]), d.get("shell", ""), d.get("ahead"),
                               d.get("runs", 0)))
    return out


def landings(home, since: float) -> list[tuple[float, str]]:
    """``(when, strand)`` for each commit a strand landed on the self's main."""
    import subprocess
    done = subprocess.run(
        ["git", "-C", str(home.root / "self"), "log", "main", f"--since=@{int(since)}",
         "--format=%ct %(trailers:key=Loom-Strand,valueonly,separator=%x20)"],
        capture_output=True, text=True, timeout=60)
    rows = [line.split() for line in done.stdout.splitlines()] if done.returncode == 0 else []
    return [(float(row[0]), row[1]) for row in rows if len(row) > 1]


def deeds(facts, landed=()) -> dict[str, list[tuple[float, str, str]]]:
    """Per strand, in time: ``(at, "act" | "exit", name)`` for everything it recorded that answers a cue."""
    threads = {str(f.data.get("strand")): str(f.data.get("thread")) for f in kind_facts(facts, "lease")}
    out: dict[str, list[tuple[float, str, str]]] = {}
    begun: dict[str, list[tuple[float, str]]] = {}
    rows = [f for f in kind_facts(facts, *READ) if f.by.startswith("strand:") and f.kind != KIND]
    for fact in sorted(rows, key=lambda f: f.at):
        strand, at, d = fact.by.partition(":")[2], _epoch(fact.at), fact.data
        kind, name = "act", ACTS.get(fact.kind, "")
        if fact.kind in EXITS:
            kind, name = "exit", EXITS[fact.kind]
        elif fact.kind == "letter" and d.get("to") and d["to"] != f"thread:{threads.get(strand)}":
            name = "letter"
        elif fact.kind == "wish":
            begun.setdefault(strand, []).append((at, f"wish:{d.get('wish')}"))
            name = "ask" if d.get("from") == "resident" else ""
        elif fact.kind == "wish.goal" and d.get("expect"):
            name = "attempt"
        elif fact.kind == "run":
            timer = str(d.get("command") or "").split()[:1] == ["sleep"]
            kind, name = ("exit", "timer") if timer else ("act", "run")
        elif fact.kind == "wish.read" and (d.get("wait") or str(d.get("reading")).startswith("waiting:")):
            on = str((d.get("wait") or {}).get("on") or "")
            own = any(ref in on and at - when <= BEGUN * 60 for when, ref in begun.get(strand, ()))
            kind, name = ("act", "park on work just begun") if own else ("exit", "park")
        elif fact.kind == "wish.left":
            kind, name = "exit", "--left same" if d.get("same") else "--left"
        elif fact.kind == "rest.why" and d.get("why") != "no reason given":
            kind, name = "exit", "rest --why"
        if name:
            out.setdefault(strand, []).append((at, kind, name))
    for at, strand in landed:
        out.setdefault(strand, []).append((at, "act", LANDED))
    for done in out.values():
        done.sort()
    return out


def answer(showing: Showing, done, stops) -> tuple[str, str, float | None]:
    """``(act | exit, what, minutes)``: what the strand recorded first in this showing's window.

    An act beats an exit, and any other act beats a self landing: a body lands its notes at
    most stops, so a landing alone is the weakest act there is."""
    end = showing.at + WITHIN * 60
    after = bisect_right(stops, showing.at)
    if after < len(stops):
        end = min(end, stops[after])
    row = [(at, kind, name) for at, kind, name in done
           if showing.at < at <= end + (REST_GRACE if name == "rest --why" else 0)]
    acts = [r for r in row if r[1] == "act"]
    first = next((r for r in acts if r[2] != LANDED), None) or next(iter(acts or row), None)
    return (first[1], first[2], (first[0] - showing.at) / 60) if first else ("exit", "nothing", None)


def table(shown: list[Showing], done: dict, start: float, end: float) -> dict:
    """Per cue: shown, acts, exits by kind, minutes to the act; and the rests of the same period."""
    by: dict[str, list[Showing]] = {}
    for showing in sorted(shown, key=lambda s: s.at):
        by.setdefault(showing.strand, []).append(showing)
    cues: dict[str, dict] = {}
    # Ahead of pace is the body's own engine: some engine nobody uses is ahead at every rest.
    rests = {"all": 0, "unknown": 0, "ahead": 0, "quiet": 0, "quiet_runs": 0}
    for strand, rows in by.items():
        stops = [s.at for s in rows if s.event in STOPS]
        held = False  # a stop of this turn was held by a cue
        for row in rows:
            inside = start <= row.at < end
            if inside and row.asks:
                kind, what, minutes = answer(row, done.get(strand, ()), stops)
                for name in row.asks:
                    cell = cues.setdefault(name, {"shown": 0, "act": 0, "landing": 0, "exit": {}, "minutes": []})
                    cell["shown"] += 1
                    if kind == "act":
                        cell["act"] += 1
                        cell["landing"] += what == LANDED
                        cell["minutes"].append(minutes)
                    else:
                        cell["exit"][what] = cell["exit"].get(what, 0) + 1
            if inside and row.event == "rest":
                own = row.shell in (row.ahead or ())
                rests["all"] += 1
                rests["unknown"] += row.ahead is None
                rests["ahead"] += own
                if own and not held:
                    rests["quiet"] += 1
                    rests["quiet_runs"] += bool(row.runs)
            if row.event == "stop":
                held = held or bool(row.asks)
            elif row.event in ("rest", "woke", "start"):
                held = False
    return {"cues": cues, "rests": rests, "days": (end - start) / 86400, "bodies": len({s.strand for s in shown if start <= s.at < end})}


def render(measured: dict, title: str) -> str:
    """One markdown table and the line about rests."""
    from statistics import median as middle  # not at the top: every hook imports this file
    cues, rests = measured["cues"], measured["rests"]
    if not cues and not rests["all"]:
        return f"cues, {title}: none on record"
    out = [f"cues, {title}, {measured['bodies']} strands:", "",
           "| cue | shown | per day | per 100 rests | act | only a self landing | exit | median min to act | exits by kind |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for name, cell in sorted(cues.items(), key=lambda kv: (-kv[1]["shown"], kv[0])):
        exits = sorted(cell["exit"].items(), key=lambda kv: (-kv[1], kv[0]))
        share = f"{cell['act']} ({cell['act'] / cell['shown']:.0%})"
        median = f"{middle(cell['minutes']):.1f}" if cell["minutes"] else "-"
        rate = f"{100 * cell['shown'] / rests['all']:.0f}" if rests["all"] else "-"
        out.append(f"| {name.replace('|', '/')} | {cell['shown']} | {cell['shown'] / measured['days']:.1f} | {rate} | {share} | {cell['landing']} | "
                   f"{sum(n for _, n in exits)} | {median} | {', '.join(f'{k} {n}' for k, n in exits) or '-'} |")
    unknown = f", {rests['unknown']} with no fuel reading" if rests["unknown"] else ""
    out += ["", f"rests: {rests['all']}{unknown} · the body's own week ahead of pace: {rests['ahead']} · "
                f"of those, quiet (no cue held any stop of that turn): {rests['quiet']}, "
                f"{rests['quiet_runs']} of them with a run in flight"]
    return "\n".join(out)
