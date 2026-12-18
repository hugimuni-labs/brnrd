"""What one piece of work cost: tokens by kind, wall time and bodies, per wish.

The count is the machine's, never a body's word about itself. It is read from
each engine's own records of the rooms that worked the wish:

- Claude Code keeps a transcript per session under ``~/.claude/projects``,
  named by the body's working directory, with subagents beside it. A message's
  usage is repeated on every content block it wrote, so rows are deduped by
  ``message.id``: summing rows counts about 2x (``spend.py``). Both sums are
  kept so the table can show the gap.
- Codex keeps a rollout whose ``token_count`` events carry a running total.
  The window's cost is the last total inside it minus the last before it.
  ``codex exec --json`` also prints the engine's own per-turn usage into the
  body log (``turn.completed``): that is the reconciliation figure.

The unit is a wish, from its first letter (or its birth, if later letters are
absent) to the result that delivered it. Its rooms are every strand leased for
the wish's thread and for each thread whose bodies wrote on the wish. The home
thread, and the thread that told the wish, are left out: their bodies read and
review many letters at once, so their share of one wish is not known, and the
line says so. Another wish open on the same threads in the same span is named
("shared with"), never split by a guess.

Kinds stay apart: input, output, cache read, cache write. ``weighted`` is the
loom's budget unit (``spend.weights`` per engine), fresh-input equivalents.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .providers import harness
from .spend import claude_projects, codex_home, format_tokens, weights

KINDS = ("input", "output", "cache_read", "cache_write")
_CLAUDE = {"input": "input_tokens", "output": "output_tokens",
           "cache_read": "cache_read_input_tokens", "cache_write": "cache_creation_input_tokens"}
_IDENT = re.compile(r'"type":"thread\.started","thread_id":"([0-9a-f-]+)"')
# Shells with a reader. Any other shell's bodies are named as not counted.
READ = ("claude", "codex")


def _epoch(raw) -> float | None:
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def zero() -> dict:
    return dict.fromkeys(KINDS, 0)


def add(into: dict, other: dict) -> dict:
    for kind in KINDS:
        into[kind] += int(other.get(kind) or 0)
    return into


def raw(usage: dict) -> int:
    return sum(int(usage.get(kind) or 0) for kind in KINDS)


def weighted(usage: dict, engine: str = "") -> int:
    names = {"cache_write": "cache_creation"}
    w = weights(engine)
    return int(sum(w[names.get(kind, kind)] * int(usage.get(kind) or 0) for kind in KINDS))


def _within(at: float | None, since: float | None, until: float | None) -> bool:
    if at is None:
        return since is None and until is None
    return (since is None or at >= since) and (until is None or at <= until)


def claude_room(room: Path, since: float | None = None, until: float | None = None) -> dict:
    """A Claude body's usage in ``[since, until]``, deduped, with the row sum beside it."""
    folder = claude_projects() / re.sub(r"[^A-Za-z0-9]", "-", str(Path(room).resolve() / "self"))
    out = {"usage": zero(), "naive": zero(), "messages": 0, "subagent_messages": 0,
           "sessions": 0, "models": set()}
    if not folder.is_dir():
        return dict(out, usage=None)
    files = sorted([*folder.glob("*.jsonl"), *folder.glob("*/subagents/*.jsonl")])
    seen: set = set()
    for path in files:
        counted = False
        try:
            handle = path.open("rb")
        except OSError:
            continue
        with handle:
            for line in handle:
                if b'"usage"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    message = row["message"]
                    usage = message["usage"]
                except (ValueError, KeyError, TypeError):
                    continue
                if row.get("type") != "assistant" or not isinstance(usage, dict):
                    continue
                if not _within(_epoch(row.get("timestamp")), since, until):
                    continue
                kinds = {kind: int(usage.get(field) or 0) for kind, field in _CLAUDE.items()}
                add(out["naive"], kinds)
                key = message.get("id") or row.get("requestId")
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                add(out["usage"], kinds)
                counted = True
                if path.parent.name == "subagents":
                    out["subagent_messages"] += 1
                else:
                    out["messages"] += 1
                if message.get("model"):
                    out["models"].add(message["model"])
        if counted and path.parent == folder:
            out["sessions"] += 1
    return out


def _codex_usage(total: dict) -> dict:
    """Codex counts cached input inside ``input_tokens``; the kinds here are disjoint."""
    cached = int(total.get("cached_input_tokens") or 0)
    return {"input": int(total.get("input_tokens") or 0) - cached, "cache_read": cached,
            "cache_write": int(total.get("cache_write_input_tokens") or 0),
            "output": int(total.get("output_tokens") or 0)}


def _rollout(ident: str) -> Path | None:
    found = sorted([*(codex_home() / "sessions").glob(f"*/*/*/rollout-*-{ident}.jsonl"),
                    *(codex_home() / "archived_sessions").glob(f"rollout-*-{ident}.jsonl")])
    return found[-1] if found else None


def codex_room(room: Path, since: float | None = None, until: float | None = None) -> dict:
    """A Codex body's usage in the window, and the engine's own turn totals for the whole body."""
    out = {"usage": zero(), "engine": None, "messages": 0, "subagent_messages": 0,
           "sessions": 0, "models": set(), "naive": None}
    try:
        text = (Path(room) / "port" / "body.log").read_text(errors="replace")
    except OSError:
        # A reaped room takes the log that names the body's rollouts: no record, not a zero.
        return dict(out, usage=None)
    engine = zero()
    for line in text.splitlines():
        if '"turn.completed"' in line:
            try:
                add(engine, _codex_usage(json.loads(line).get("usage") or {}))
            except (ValueError, AttributeError):
                continue
    out["engine"] = engine
    for ident in dict.fromkeys(_IDENT.findall(text)):
        path = _rollout(ident)
        if path is None:
            continue
        before, last, turns = zero(), None, 0
        try:
            handle = path.open("rb")
        except OSError:
            continue
        with handle:
            for line in handle:
                if b'"token_count"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    total = row["payload"]["info"]["total_token_usage"]
                except (ValueError, KeyError, TypeError):
                    continue
                at = _epoch(row.get("timestamp"))
                if since is not None and at is not None and at < since:
                    before = _codex_usage(total)
                elif _within(at, since, until):
                    last = _codex_usage(total)
                    turns += 1
        if last is not None:
            add(out["usage"], {kind: last[kind] - before[kind] for kind in KINDS})
            out["messages"] += turns
            out["sessions"] += 1
    return out


READERS = {"claude": claude_room, "codex": codex_room}


def _first_letter(wish, facts) -> str:
    """The earliest letter the wish was told in, or its birth."""
    letters = {s.letter for s in wish.says}
    stamps = [f.at for f in facts if f.kind == "letter" and f.data.get("id") in letters]
    return min([wish.born, *stamps]) if wish.born else min(stamps, default="")


def _delivered(wish) -> dict | None:
    """The newest delivered result. The loom also marks a "PR opened" receipt delivered, and a
    wish can be delivered again after a correction: the work ran until the last of them."""
    done = [r for r in wish.results if r.get("delivered")]
    return max(done, key=lambda r: str(r.get("at") or "")) if done else None


def leases_all(facts):
    from .ledger import kind_facts
    return [f for f in kind_facts(facts, "lease") if f.kind == "lease"]


def wish_threads(home, wish, facts) -> list[str]:
    """The wish's own thread and every thread whose bodies wrote on it, without the home thread.

    A thread opened for the wish parks, leaves steps or delivers on it, so the
    ledger names it; no README is read (a cold read of main costs seconds).
    """
    from .ledger import kind_facts
    seats = {f.data.get("strand"): f.data.get("thread") for f in leases_all(facts)}
    found = [wish.thread]
    for fact in facts:
        if not fact.kind.startswith("wish.") and fact.kind != "place.touched":
            continue
        named = fact.data.get("wish") == wish.id or wish.id in (fact.data.get("wishes") or ())
        if named and str(fact.by).startswith("strand:"):
            found.append(seats.get(fact.by.removeprefix("strand:")))
    return [t for t in dict.fromkeys(found) if t and t != home.main_thread()]


def wish_cost(home, facts, ident: str, *, until: str | None = None, found: dict | None = None) -> dict | None:
    """The cost of one wish, or None if there is no such wish. ``found``: the caller's
    ``wishes(facts)``, when it has one (folding the ledger is most of the cost)."""
    from .ledger import kind_facts
    from .wishes import wishes

    found = wishes(facts) if found is None else found
    wish = found.get(ident)
    if wish is None:
        return None
    start = _first_letter(wish, facts)
    done = _delivered(wish)
    end = until or (done or {}).get("at") or datetime.now(timezone.utc).isoformat()
    since, upto = _epoch(start), _epoch(end)
    threads = wish_threads(home, wish, facts)
    leases = [f for f in kind_facts(facts, "lease")
              if f.kind == "lease" and f.data.get("thread") in threads and f.data.get("strand")]
    # A lease is a body; a body that ended before the wish began is not this wish's.
    order = sorted(leases, key=lambda f: f.at)
    strands: dict[str, dict] = {}
    for index, lease in enumerate(order):
        later = [f.at for f in order[index + 1:] if f.data.get("thread") == lease.data.get("thread")]
        if lease.at > end or (later and later[0] < start):
            continue
        strands.setdefault(lease.data["strand"], {"thread": lease.data["thread"],
                                                   "shell": str(lease.data.get("shell") or ""),
                                                   "gen": lease.data.get("gen"), "at": lease.at})
    rows, usage, unread, lost = [], zero(), set(), set()
    for strand, seat in strands.items():
        _count(home, strand, seat, (since, upto), rows, usage, unread, lost)
    molts = sum(1 for f in kind_facts(facts, "reincarnate")
                if f.kind == "reincarnate" and f.data.get("strand") in strands and start <= f.at <= end)
    shared = sorted(w.id for w in found.values()
                    if w.id != wish.id and not w.ask_type and w.thread in threads
                    and w.born <= end and ((_delivered(w) or {}).get("at") or end) >= start)
    engines = sorted({r["shell"] for r in rows if r.get("usage") is not None and raw(r["usage"])})
    # The thread whose body told the wish reads and reviews it; its bodies hold other work too.
    seats = {f.data.get("strand"): f.data.get("thread") for f in leases_all(facts)}
    born_by = next((f.by for f in facts if f.kind == "wish" and f.data.get("wish") == wish.id), "")
    teller = seats.get(str(born_by).removeprefix("strand:")) if str(born_by).startswith("strand:") else None
    total_weighted = sum(weighted(row["usage"], str(row.get("shell") or ""))
                         for row in rows if row.get("usage") is not None)
    return {"wish": wish.id, "line": wish.line, "threads": threads,
            "teller": teller if teller and teller not in threads else None, "start": start, "end": end,
            "delivered": done is not None and until is None, "seconds": max(0, int((upto or 0) - (since or 0))),
            "bodies": len(strands), "molts": molts, "usage": usage, "weighted": total_weighted,
            "raw": raw(usage), "engines": engines, "unread": sorted(unread), "lost": sorted(lost), "shared": shared,
            "rows": rows}


def _count(home, strand, seat, window, rows, usage, unread, lost) -> None:
    """One body into the sums: read, or named as a shell with no reader or a record that is gone."""
    reader = READERS.get(harness(seat["shell"]))
    if reader is None:
        unread.add(seat["shell"] or "unknown")
        rows.append({"strand": strand, **seat, "usage": None, "why": "no reader"})
        return
    read = reader(home.room(strand), *window)
    if read["usage"] is None:
        lost.add(seat["shell"])
        rows.append({"strand": strand, **seat, **read, "why": "no record left"})
        return
    add(usage, read["usage"])
    rows.append({"strand": strand, **seat, **read})


def thread_cost(home, facts, thread: str) -> dict:
    """Every body ever leased for a thread, whole: no window."""
    from .ledger import kind_facts
    rows, usage, unread, lost, seen = [], zero(), set(), set(), set()
    for lease in kind_facts(facts, "lease"):
        strand = lease.data.get("strand")
        if lease.kind != "lease" or lease.data.get("thread") != thread or not strand or strand in seen:
            continue
        seen.add(strand)
        seat = {"thread": thread, "shell": str(lease.data.get("shell") or ""), "gen": lease.data.get("gen"),
                "at": lease.at}
        _count(home, strand, seat, (None, None), rows, usage, unread, lost)
    total_weighted = sum(weighted(row["usage"], str(row.get("shell") or ""))
                         for row in rows if row.get("usage") is not None)
    return {"thread": thread, "bodies": len(rows), "usage": usage, "weighted": total_weighted,
            "raw": raw(usage), "unread": sorted(unread), "lost": sorted(lost), "rows": rows,
            "engines": sorted({r["shell"] for r in rows if r.get("usage") is not None and raw(r["usage"])})}


def duration(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes = rest // 60
    if hours >= 48:
        return f"{hours // 24}d{hours % 24}h"
    return f"{hours}h{minutes:02d}m" if hours else f"{minutes}m"


def cache_share(usage: dict) -> int:
    total = raw(usage)
    return round(100 * usage["cache_read"] / total) if total else 0


def not_counted(cost: dict) -> list[str]:
    said = [f"{shell} bodies" for shell in cost.get("unread") or ()]
    said += [f"{shell} bodies with no record left" for shell in cost.get("lost") or ()]
    if cost.get("teller"):
        said.append(f"{cost['teller']}'s reading and review")
    return said


def line(cost: dict) -> str:
    """The one line a person reads on a phone next to the result."""
    if cost.get("wish") and not cost.get("threads"):
        return f"cost not counted: the work stayed in {cost.get('teller') or 'the home thread'}, whose bodies hold many letters at once"
    bodies = f"{cost['bodies']} bod{'y' if cost['bodies'] == 1 else 'ies'}"
    text = (f"cost {format_tokens(cost['weighted'])} weighted ({format_tokens(cost['raw'])} raw, "
            f"{cache_share(cost['usage'])}% cache reads)")
    if "seconds" in cost:
        text += f" · {duration(cost['seconds'])}"
    text += f" · {bodies}"
    if cost.get("shared"):
        text += f" · shared with {', '.join(cost['shared'])}"
    missing = not_counted(cost)
    if missing:
        text += f" · not counted: {', '.join(missing)}"
    return text


def stored(cost: dict) -> dict:
    """What a wish.result keeps: enough for the board row, no transcript re-read."""
    return {"wish": cost["wish"], "usage": dict(cost["usage"]), "weighted": cost["weighted"], "raw": cost["raw"],
            "seconds": cost["seconds"], "bodies": cost["bodies"], "molts": cost["molts"],
            "engines": cost["engines"], "unread": cost["unread"], "lost": cost["lost"], "shared": cost["shared"],
            "threads": cost["threads"], "teller": cost.get("teller"), "start": cost["start"], "end": cost["end"]}


def _n(value) -> str:
    return f"{int(value):,}"


def table(cost: dict) -> str:
    """The plain table ``brnrd runtime cost`` prints, for a person to check by hand."""
    head = (f"wish {cost['wish']}: {' '.join(cost['line'].split())}" if cost.get("wish")
            else f"thread {cost['thread']}")
    out = [head]
    if cost.get("wish"):
        state = "delivered" if cost["delivered"] else "so far"
        out.append(f"window {cost['start'][:19]}Z → {cost['end'][:19]}Z ({state}, {duration(cost['seconds'])})"
                   f" · threads {', '.join(cost['threads']) or '-'}")
    out.append(line(cost))
    out.append("")
    cols = ("strand", "thread", "gen", "engine", "msgs", "input", "output", "cache read", "cache write",
            "weighted", "naive row sum", "engine's own")
    grid = [cols]
    for r in cost["rows"]:
        if r.get("usage") is None:
            grid.append((r["strand"], r["thread"], str(r.get("gen") or ""), r["shell"] or "?", "-",
                         *(f"not counted: {r.get('why') or 'no reader'}",) + ("",) * 6))
            continue
        u = r["usage"]
        naive = weighted(r["naive"], r["shell"]) if r.get("naive") else None
        engine = weighted(r["engine"], r["shell"]) if r.get("engine") else None
        msgs = str(r["messages"]) + (f"+{r['subagent_messages']} sub" if r.get("subagent_messages") else "")
        grid.append((r["strand"], r["thread"], str(r.get("gen") or ""), r["shell"], msgs,
                     _n(u["input"]), _n(u["output"]), _n(u["cache_read"]), _n(u["cache_write"]),
                     _n(weighted(u, r["shell"])),
                     _n(naive) if naive is not None else "-",
                     _n(engine) if engine is not None else "none kept"))
    u = cost["usage"]
    grid.append(("total", "", "", ",".join(cost["engines"]) or "-", "", _n(u["input"]), _n(u["output"]),
                 _n(u["cache_read"]), _n(u["cache_write"]), _n(cost["weighted"]), "", ""))
    widths = [max(len(str(row[i])) for row in grid) for i in range(len(cols))]
    for row in grid:
        out.append("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    out.append("")
    out.append(f"raw {_n(cost['raw'])} tokens; weighted = input + 5·output + 0.1·cache read + 1.25·cache write "
               "(opencode-go cache read 0.02).")
    out.append("naive row sum: the same files summed row by row, as a script that does not dedupe "
               "message ids would.")
    out.append("engine's own: Codex's turn.completed usage for the whole body; Claude Code bodies run "
               "`claude -p` in text mode and keep no total besides the transcript.")
    if cost.get("molts") is not None and cost.get("wish"):
        out.append(f"bodies {cost['bodies']}, of which {cost['molts']} began at a molt")
    return "\n".join(out)


def main(argv) -> int:
    """``brnrd runtime cost <w-id | thread:name> [--json]``: the table a person can check."""
    from .ledger import read_facts
    from .refusals import Parser, refuse
    from .verbs_wishes import _context

    parser = Parser(verb="cost", prog="python -m brr.loom.runtime cost")
    parser.add_argument("what", help="a wish id (w-…) or thread:<name>")
    parser.add_argument("--json", action="store_true", help="the numbers as JSON")
    parser.add_argument("--room")
    parser.add_argument("--home")
    args = parser.parse_args(argv)
    try:
        home, _by, _thread = _context(args)
        facts = read_facts(home)
        if args.what.startswith("thread:"):
            counted = thread_cost(home, facts, args.what.removeprefix("thread:"))
        else:
            counted = wish_cost(home, facts, args.what.lstrip("&"))
            if counted is None:
                raise ValueError(f"no wish {args.what}")
        if args.json:
            for row in counted["rows"]:
                row["models"] = sorted(row.get("models") or ())
            print(json.dumps(counted, indent=2, default=str))
        else:
            print(table(counted))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        return refuse("cost", exc)
