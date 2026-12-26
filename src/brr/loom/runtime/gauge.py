"""The wake gauge: what the boots of a window cost before they produced, in one line.

Four facts feed it, all measured: ``wake.sizes`` (one per boot, bytes per
part and the total), ``attempt.ended``'s ``evidence.reads`` (calls and bytes
read before the body's first line), ``wish.result`` (delivered wishes) and
``molt.cost`` (what the last molt cost the wake it opened). The molt's read
bytes are the same ``before_bytes`` already stored on the cost fact, copied
from ``tooltrace.reads``; this module does not count that trace again.
An unknown is said, never counted as zero.

Under that line, the cues (cuelog.py): how often each was shown and what the body did
next. ``--sessions`` adds the days before cues were recorded, read back from the engines'
own session files; each ``--split`` cuts the window at an instant, to compare the sides;
``--thread`` keeps one thread's bodies.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

from .ledger import kind_facts

ORDER = ("core", "briefing", "readme", "generated", "notes", "tree", "people", "topics",
         "loom", "occasion", "recipe")


def _since(facts, kind, cut):
    return [f for f in kind_facts(facts, kind) if f.at >= cut]


def gauge(facts, days=7, now=None, spent=None):
    cut = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
    sizes = _since(facts, "wake.sizes", cut)
    ends = _since(facts, "attempt.ended", cut)
    parts = {}
    for fact in sizes:
        for name, size in (fact.data.get("parts") or {}).items():
            parts[name] = parts.get(name, 0) + int(size)
    reads = [f.data["evidence"]["reads"] for f in ends
             if isinstance((f.data.get("evidence") or {}).get("reads"), dict)]
    sized = [r for r in reads if r.get("bytes") is not None]
    delivered = {f.data.get("wish") for f in _since(facts, "wish.result", cut) if f.data.get("delivered")}
    from .moltcost import first_seconds

    costs = _since(facts, "molt.cost", cut)
    out = {"days": days, "boots": len(sizes) or len(ends), "sized_boots": len(sizes),
           "wake_total": sum(int(f.data.get("total") or 0) for f in sizes), "parts": parts,
           "delivered": len(delivered), "traced": len(reads), "sized_reads": len(sized),
           "before_bytes": sum(r["before_bytes"] or 0 for r in sized),
           "read_bytes": sum(r["bytes"] or 0 for r in sized),
           "before_calls": sum(int(r.get("before") or 0) for r in reads),
           "molts": len(costs),
           "molt_seconds": [seconds for f in costs if (seconds := first_seconds(f.data)) is not None],
           "molt_tokens": [int(f.data["tokens"]) for f in costs if isinstance(f.data.get("tokens"), int)],
           "molt_parks": sum(len((f.data.get("reset") or {}).get("parks") or []) for f in costs),
           "molt_asks": sum(len((f.data.get("reset") or {}).get("asks") or []) for f in costs),
           "molt_scars": sum(len(f.data.get("repeated") or []) for f in costs),
           "molt_carry": [int(f.data["carry_bytes"]) for f in costs if isinstance(f.data.get("carry_bytes"), int)],
           "molt_read": [int(f.data["read_bytes"]) for f in costs if isinstance(f.data.get("read_bytes"), int)],
           "spent": None, "unknown_spend": 0}
    if spent is not None:
        values = {s: spent(s) for s in {str(f.data.get("strand")) for f in (sizes or ends)}}
        known = [v for v in values.values() if v is not None]
        out["spent"] = sum(known) if known else None
        out["unknown_spend"] = len(values) - len(known)
    return out


def line(g):
    from .spend import format_tokens
    bits = [f"{g['days']:g}d: {g['boots']} boots"]
    if g["spent"] is not None:
        bits.append(f"spent {format_tokens(g['spent'])}"
                    + (f" ({g['unknown_spend']} strands unknown)" if g["unknown_spend"] else ""))
    elif g["unknown_spend"]:
        bits.append("spent unknown")
    if g["sized_boots"]:
        total = g["wake_total"]
        shares = sorted(g["parts"].items(), key=lambda kv: (ORDER.index(kv[0]) if kv[0] in ORDER else len(ORDER), kv[0]))
        mix = ", ".join(f"{n} {s / total:.0%}" for n, s in shares if total and s)
        bits.append(f"wake {total / g['sized_boots'] / 1000:.1f} KB avg ({mix})")
    else:
        bits.append("wake size unknown (no wake.sizes yet)")
    bits.append(f"{g['boots'] / g['delivered']:.1f} boots per delivered wish" if g["delivered"]
                else f"{g['boots']} boots, 0 delivered")
    if g["sized_reads"] and g["read_bytes"]:
        bits.append(f"{g['before_bytes'] / g['read_bytes']:.0%} of read bytes before a first line "
                    f"({g['sized_reads']} bodies traced)")
    elif g["traced"]:
        bits.append(f"{g['before_calls'] / g['traced']:.1f} calls before a first line, bytes unknown")
    else:
        bits.append("reads before a first line unknown (no trace yet)")
    from .moltcost import clause
    bits.append(clause(g["molts"], g["molt_seconds"], g["molt_tokens"], g["molt_parks"], g["molt_asks"], g["molt_scars"],
                       g["molt_carry"], g["molt_read"]))
    return " · ".join(bits)


def _spent(home, facts):
    from .providers import harness
    from .spend import READERS
    shells = {str(f.data.get("strand")): str(f.data.get("shell") or "") for f in kind_facts(facts, "lease")}

    def spent(strand):
        shell = shells.get(strand, "")
        reader = READERS.get(harness(shell))
        return int(reader(home.room(strand), shell)) if reader else None
    return spent


def cues(home, facts, days: float, *, sessions=False, split=(), thread: str = "",
         now=None) -> str:
    """The cue tables of the window: one, and one more for each ``split`` inside it."""
    from . import cuelog
    until = (now or datetime.now(timezone.utc)).timestamp()
    since = until - days * 86400
    shown, read = cuelog.showings(facts, since), ""
    if sessions:
        from . import cuesessions
        # The files end where the facts begin, so nothing is counted twice.
        first = min((s.at for s in shown), default=until)
        past, files = cuesessions.showings(home, facts, since, first)
        shown += past
        read = f"\n\n{files} session files read (Claude and Codex harnesses; other engines keep no hook text)"
    if thread:
        mine = {str(f.data.get("strand")) for f in kind_facts(facts, "lease") if f.data.get("thread") == thread}
        shown = [s for s in shown if s.strand in mine]
    done = cuelog.deeds(facts, cuelog.landings(home, since))
    edges = [since, until]
    for cut in split:
        at = datetime.fromisoformat(cut.replace("Z", "+00:00"))
        edges.append((at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp())
        if not since < edges[-1] < until:
            raise ValueError(f"gauge: --split {cut} is outside the last {days:g} days")
    edges.sort()

    def when(stamp):
        return f"{datetime.fromtimestamp(stamp, timezone.utc):%Y-%m-%d %H:%MZ}"
    return "\n\n".join(cuelog.render(cuelog.table(shown, done, a, b), f"{when(a)} to {when(b)}")
                       for a, b in zip(edges, edges[1:])) + read


def main(argv):
    from .home import home_for
    from .ledger import read_facts
    from .refusals import Parser, refuse
    parser = Parser(verb="gauge")
    parser.add_argument("--home")
    parser.add_argument("--room")
    parser.add_argument("--days", type=float, default=7)
    parser.add_argument("--sessions", action="store_true",
                        help="read cues shown before they were recorded from the engines' session files")
    parser.add_argument("--split", action="append", default=[], metavar="<when>",
                        help="cut the cue table at this instant (UTC); may be given again")
    parser.add_argument("--thread", default="", help="count only this thread's bodies in the cue table")
    args = parser.parse_args(argv)
    home = home_for(args.home, args.room)
    facts = read_facts(home)
    try:
        shown = cues(home, facts, args.days, sessions=args.sessions, split=args.split, thread=args.thread)
    except ValueError as exc:
        return refuse("gauge", exc)
    print(line(gauge(facts, args.days, spent=_spent(home, facts))))
    print("\n" + shown)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
