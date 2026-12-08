"""A wish's requirements: rows the person's letters set, kept in the ledger as ``wish.need``.

A row is one fact about what the person wants: a number within the wish, the words, a
source (a span of their letter, a file of theirs, or the resident's proposal) and a state.
Rows are never rewritten: new words are a new row that replaces the old one, and a state
change (met, dropped) is a later fact on the same number. ``--left`` stays the resident's
next steps; rows are the person's, and only their letter drops one.
"""

from __future__ import annotations

import re

from brr.daemon2.facts import Fact

from .home import mint

# open: asked, not yet answered; proposed: the resident's, waiting on the person.
WAITING = frozenset({"open", "proposed"})
# changed: a later row replaced it; dropped: the person let it go. Neither counts any more.
GONE = frozenset({"changed", "dropped"})
STATES = ("open", "proposed", "met", "changed", "dropped")


def fold(wish, fact) -> None:
    """One ``wish.need`` fact onto ``wish.needs``: a birth when it carries words, else a state."""
    d = fact.data
    n = int(d["n"])
    row = wish.needs.get(n)
    if row is None:
        if d.get("words") is None:
            return
        row = {"n": n, "words": d["words"], "state": d["state"], "source": d.get("source") or {},
               "at": fact.at, "by": fact.by}
        for key in ("of", "replaces", "why"):
            if d.get(key) is not None:
                row[key] = d[key]
        wish.needs[n] = row
        old = wish.needs.get(int(d["replaces"])) if d.get("replaces") is not None else None
        if old is not None:
            old.update(state="changed", by_row=n, settled_at=fact.at)
        return
    row.update(state=d["state"], settled_at=fact.at)
    for key in ("ref", "why", "verified", "word", "source_of_state"):
        if d.get(key) is not None:
            row[key] = d[key]


def cross(found: dict) -> None:
    """A row met on a child marks the parent's row it was carried from."""
    for wish in found.values():
        for row in wish.needs.values():
            of = row.get("of")
            if row["state"] != "met" or not of:
                continue
            parent = found.get(of["wish"])
            target = parent.needs.get(int(of["n"])) if parent else None
            if target is not None and target["state"] in WAITING:
                target.update(state="met", ref=row.get("ref"), via=wish.id, settled_at=row.get("settled_at"),
                              **{k: row[k] for k in ("verified", "word") if row.get(k)})


def live(wish) -> list[dict]:
    return [row for row in wish.needs.values() if row["state"] not in GONE]


def counts(wish) -> dict:
    rows = live(wish)
    return {"total": len(rows), "met": sum(r["state"] == "met" for r in rows),
            "open": sum(r["state"] == "open" for r in rows),
            "proposed": sum(r["state"] == "proposed" for r in rows),
            # met against a check (verify.check on the ref) or on someone's word: one bar, two shades
            "checked": sum(r["state"] == "met" and bool(r.get("verified")) for r in rows)}


def waiting(wish) -> list[dict]:
    return [row for row in live(wish) if row["state"] in WAITING]


def born_after(wish, at: str) -> list[dict]:
    """Waiting rows written after ``at``: what the person asked once the work was handed over."""
    return [row for row in waiting(wish) if row["at"] > at]


def remind_no_need(wish) -> None:
    """``--no-need`` onto a delivered wish passes, with the two answers printed once.

    A thanks or "any update?" after a delivery asks nothing; a correction does, and
    12754 (2026-12-07) was one stamped --no-need. The reminder names the row and the
    verdict at the moment of stamping; it does not judge which the letter is."""
    if wish is not None and wish.state in ("delivered", "expired"):
        import sys
        print(f"--no-need on {wish.id} ({wish.state}): if the letter asks for a change, write it "
              f'as a row (--need "<words>"); if it accepts or drops the work, record the verdict '
              f"(wish {wish.id} --accept word --ref <letter>, or --drop <letter>)", file=sys.stderr)


def count_line(wish) -> str:
    """The wake's one line: ``rows: 41 · 30 met · 7 open · 2 proposed, waiting on the person``."""
    c = counts(wish)
    if not wish.needs:
        return ""
    line = f"rows: {c['total']} · {c['met']} met · {c['open']} open"
    if c["proposed"]:
        line += f" · {c['proposed']} proposed, waiting on the person"
    return line


def row_line(row: dict, width: int = 120) -> str:
    words = " ".join(str(row["words"]).split())
    if len(words) > width:
        words = words[:width - 1] + "…"
    tail = ""
    if row["state"] == "met" and row.get("ref"):
        tail = f" · {row['ref']}"
    elif row["state"] == "changed":
        tail = f" · by row {row.get('by_row')}"
    elif row["state"] == "dropped" and row.get("why"):
        tail = f" · {row['why']}"
    number = letter_number(row)
    return f"{row['n']}. [{row['state']}] {words}{tail}" + (f" ({number})" if number else "")


def letter_number(row: dict) -> str:
    """The number a person's letter ends with (``12796``), the way the person names it; "" for a row from a file."""
    letter = str((row.get("source") or {}).get("letter") or "")
    return re.split(r"[:/]", letter)[-1] if letter else ""


def wake_rows(wish, indent: str = "    ", limit: int = 5) -> list[str]:
    """Each waiting row, one line, with its letter; past ``limit`` one line says how many more and where."""
    rows = waiting(wish)
    lines = [f"{indent}{row_line(row)}" for row in rows[:limit]]
    if len(rows) > limit:
        lines.append(f"{indent}+{len(rows) - limit} more: wish {wish.id} --needs")
    return lines


# "row #2", never a bare "#2": "PR #2" in a step is a pull request (the person's note on #3072, 2026-12-08).
_CITE = re.compile(r"\brows? #(\d+)(?:-(\d+))?", re.IGNORECASE)


def uncited(wish, steps) -> list[dict]:
    """Waiting rows a left does not carry: a step cites a row as ``row #n`` (or ``rows #n-m``), or by its letter's number."""
    text = " ".join(steps)
    cited = set()
    for match in _CITE.finditer(text):
        first = int(match.group(1))
        cited.update(range(first, int(match.group(2) or first) + 1))
    words = set(re.findall(r"[A-Za-z0-9]+", text))
    return [row for row in waiting(wish) if row["n"] not in cited and letter_number(row) not in words]


def source_line(row: dict) -> str:
    src = row.get("source") or {}
    if src.get("letter"):
        span = f"@{src.get('offset', 0)}+{src['size']}" if src.get("size") is not None else ""
        return f"letter {src['letter']}{span}"
    if src.get("file"):
        return f"file {src['file']}"
    if src.get("proposal"):
        return "my proposal"
    if row.get("of"):
        return f"carried from {row['of']['wish']} row {row['of']['n']}"
    return "-"


def all_waiting(found: dict) -> str:
    """``wish --needs`` with no id: every waiting row of every person's wish still open or delivered."""
    blocks = []
    for wish in sorted(found.values(), key=lambda w: w.id):
        if wish.sender == "resident" or wish.state in {"accepted", "dropped", "expired", "answered"}:
            continue
        rows = waiting(wish)
        if rows:
            blocks.append(f"{wish.id} · {wish.state} · {wish.thread} · {count_line(wish)}")
            blocks += [f"  {row_line(r, 400)}" for r in rows]
    return "\n".join(blocks) or "no waiting rows on any wish"


def listing(wish) -> str:
    """``wish <id> --needs``: every row, open ones first, then the rest in number order."""
    if not wish.needs:
        return f"{wish.id}: no rows"
    head = count_line(wish)
    order = sorted(wish.needs.values(), key=lambda r: (r["state"] not in WAITING, r["n"]))
    return "\n".join([f"{wish.id} · {head}", *(f"{row_line(r, 400)} ({source_line(r)})" for r in order)])


def next_n(wish) -> int:
    return max(wish.needs, default=0) + 1


_REPLACE = re.compile(r"(\d+):(.+)", re.S)


def birth_facts(wish, specs, *, by: str, source: dict, state: str = "open") -> list[Fact]:
    """Rows from ``--need "<words>"`` or ``--need 7:"<new words>"`` (a new row replacing 7)."""
    out, n = [], next_n(wish)
    for spec in specs:
        spec = str(spec).strip()
        if not spec:
            raise ValueError("--need: a row has words")
        if spec.isdigit():
            raise ValueError(f"--need {spec}: a bare number names a row; settle it with --met or --dropped, "
                             "or write the row's words")
        replaces = None
        match = _REPLACE.fullmatch(spec)
        if match and int(match.group(1)) in wish.needs:
            replaces, spec = int(match.group(1)), match.group(2).strip()
            if wish.needs[replaces]["state"] in GONE:
                raise ValueError(f"--need {replaces}: row is {wish.needs[replaces]['state']}; change the live row")
        elif match and spec.split(":", 1)[0].isdigit():
            raise ValueError(f"--need {match.group(1)}: {wish.id} has no row {match.group(1)}")
        data = {"wish": wish.id, "n": n, "words": spec, "state": state, "source": source}
        if replaces is not None:
            data["replaces"] = replaces
        out.append(Fact(kind="wish.need", by=by, id="wish.need:" + mint(12), data=data))
        n += 1
    return out


def carried_facts(parent, child_id: str, *, by: str, without=()) -> list[Fact]:
    """A child born for a thread takes the parent's waiting rows by reference.
    Rows left out (``--without``) are written dropped on the child, so the leaving is recorded."""
    out = []
    left_out = {int(n) for n in without}
    unknown = left_out - set(parent.needs)
    if unknown:
        raise ValueError(f"--without: {parent.id} has no row {', '.join(map(str, sorted(unknown)))}")
    for i, row in enumerate(waiting(parent), start=1):
        data = {"wish": child_id, "n": i, "words": row["words"], "state": row["state"],
                "source": row.get("source") or {}, "of": {"wish": parent.id, "n": row["n"]}}
        if row["n"] in left_out:
            data.update(state="dropped", why="left out by the opener (--without)")
        out.append(Fact(kind="wish.need", by=by, id="wish.need:" + mint(12), data=data))
    return out


def state_fact(wish, n: int, state: str, *, by: str, **extra) -> Fact:
    if n not in wish.needs:
        raise ValueError(f"--need {n}: {wish.id} has no row {n}")
    if wish.needs[n]["state"] in GONE:
        raise ValueError(f"--need {n}: row is {wish.needs[n]['state']}")
    return Fact(kind="wish.need", by=by, id="wish.need:" + mint(12),
                data={"wish": wish.id, "n": n, "state": state, **{k: v for k, v in extra.items() if v is not None}})


def numbers(raw) -> list[int]:
    out = []
    for part in ",".join(raw if isinstance(raw, (list, tuple)) else [raw]).split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(f"row numbers are numbers: {part!r}")
        out.append(int(part))
    return out


def held_delivery(wish, not_yet) -> tuple[list[dict], list[dict]]:
    """The delivery gate: rows still waiting and not named by ``--not-yet`` hold it.
    Returns (holding, named); a named number that is not a waiting row is refused."""
    rows = {r["n"]: r for r in waiting(wish)}
    named = numbers(not_yet) if not_yet else []
    stray = [n for n in named if n not in rows]
    if stray:
        raise ValueError(f"--not-yet: no waiting row {', '.join(map(str, stray))} on {wish.id}")
    return [r for n, r in rows.items() if n not in named], [rows[n] for n in named]


def refuse_held(wish, not_yet) -> list[dict]:
    """Any result written delivered while rows wait: refused unless the delivery names them.
    The gate holds by the property, whichever verb writes it (wish --deliver, send --answered).
    Returns the named rows."""
    holding, named = held_delivery(wish, not_yet)
    if holding:
        raise ValueError(
            f"{wish.id} has {len(holding)} waiting row(s) this delivery does not name: "
            + " | ".join(row_line(r, 80) for r in holding)
            + f". Meet each (wish {wish.id} --need <n> --met kind:ref), or name what this "
            "delivery leaves: --not-yet " + ",".join(str(r["n"]) for r in holding))
    return named


def delivery_line(wish, named: list[dict]) -> str:
    c = counts(wish)
    if not c["total"]:
        return ""
    line = f"rows: {c['met']} of {c['total']} met"
    if named:
        line += "; not in this delivery: " + "; ".join(f"{r['n']}. {' '.join(str(r['words']).split())}"
                                                       for r in named)
    return line


def board_rows(wish) -> dict:
    """The board's data per wish: counts for the x/y bar and the rows, waiting ones first."""
    order = sorted(wish.needs.values(), key=lambda r: (r["state"] not in WAITING, r["n"]))
    return {**counts(wish), "rows": [
        {"n": r["n"], "words": r["words"], "state": r["state"], "source": source_line(r),
         **({"ref": r["ref"]} if r.get("ref") else {}),
         **({"met_by": "checked" if r.get("verified") else "word"} if r["state"] == "met" else {}),
         **({"by_row": r["by_row"]} if r.get("by_row") else {}),
         # the letter a row came from, for the board to tie each letter to what it changed (12798)
         **({"letter": r["source"]["letter"]} if (r.get("source") or {}).get("letter") else {}),
         **({"at": r["at"]} if r.get("at") else {})} for r in order]}
