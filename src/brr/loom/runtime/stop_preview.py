"""Read-only stop observations. Never dispatch a stop, fetch refs or consume reminders."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from brr.pause import PAUSED_CONTROL_NAME

from .home import home_of_room
from .port import answered, parse_boundary


@dataclass(frozen=True)
class Item:
    group: str
    text: str
    source: str
    consequence: str
    action: str
    letter: bool = False
    hold: str = ""  # the stop section (jack._stop_block) that says this row in full


def owed_letters(parsed, done):
    return tuple(letter for letter in parsed.letters if letter.id not in done)


def _stamp(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


def _revision(room):
    from .ledger import MARKER

    port = room / "port"
    facts = home_of_room(room).root / "ledger/facts"
    paths = [port / "in/boundary.md", port / "jack-state.json", port / PAUSED_CONTROL_NAME,
             port / "out", *sorted((port / "out").iterdir()), facts / MARKER,
             *sorted(facts.glob(f"*/{room.name}.jsonl"))]
    return tuple((p, _stamp(p)) for p in paths)


def _unknown(source, problem):
    return Item("unknown", str(problem), source, "snapshot incomplete", "retry preview")


def _pauses(room):
    try:
        records = json.loads((room / "port" / PAUSED_CONTROL_NAME).read_text())
    except FileNotFoundError:
        return []
    if not isinstance(records, list):
        raise ValueError("invalid pause record")
    return [record["argv"] for record in records]


def collect(room: Path, *, state=None, said=()):
    """``said``: the keys of boundary lines this session already showed (jack._news); they are left out."""
    from . import cites, jack, reap, reincarnate

    items = []

    def observe(source, read, fallback=None):
        try:
            return read()
        except Exception as exc:
            items.append(_unknown(source, f"{type(exc).__name__} · {exc}"))
            return fallback

    before = observe("input revisions", lambda: _revision(room))
    path = room / "port/in/boundary.md"
    text = observe("boundary", path.read_text, "")
    parsed = observe("boundary", lambda: parse_boundary(text))
    if not parsed or not parsed.gen or parsed.strand != room.name:
        return "unknown", (*items, _unknown("boundary", "missing or mismatched generation"))
    lines = text.splitlines()
    status = next((line for line in lines if line.startswith("status: thread ")), "")
    thread = status.removeprefix("status: thread ").partition(" · ")[0]
    source = f"{parsed.strand} gen {parsed.gen}"
    version = lines[0].partition(" · owed")[0].removeprefix("<!-- port ")
    # At stop use the snapshot from before one-shot reminders were consumed.
    if state is None:
        state = observe("jack-state", lambda: jack._state(room), {})
    if not isinstance(state, dict):
        items.append(_unknown("jack-state", "invalid state"))
        state = {}

    done = observe("outbox and ledger", lambda: answered(room, strict=True))
    letters = sorted(owed_letters(parsed, done or set()), key=lambda letter: letter.id not in parsed.first_words)
    for letter in letters:
        action = "record a note" if letter.reply == "-" else f"reply to {letter.reply}"
        items.append(Item("required" if done is not None else "unknown", letter.id, source,
                          "reply owed" if done is not None else "reply unverified", action, True, hold="owed letters"))

    pending = observe("outbox", lambda: sorted((room / "port/out").glob("*.md")), [])
    if pending:
        items.append(Item("waiting", f"{len(pending)} queued writes", "port/out",
                          "ledger may lag", "check drain before repeating"))
    for ident, why in observe("left?", lambda: jack._pending_lefts(room, text), []):
        items.append(Item("required", f"{ident} · {why}", "boundary", "steps due", "restate --left", hold="steps left"))
    plan = status.partition(" · plan ")[2]
    if observe("plan", lambda: jack._end_miss(room, plan)):
        items.append(Item("required", plan, "boundary", "open work", "record a disposition", hold="open work"))
    for line in lines:
        if jack._said_key(line) in said:
            continue
        if line.startswith(("waiting: ", "wakes at: ")):
            items.append(Item("waiting", line, "boundary", "wake dependency", "check before resuming"))
        elif line.startswith("moved: "):
            items.append(Item("current", line, "boundary", "loaded revision", "review affected work"))
        elif line.startswith("held next: "):
            decision, _, rest = line.removeprefix("held next: ").partition("rest costs ")
            if decision := decision.removesuffix(" · "):
                items.append(Item("current", decision, "boundary", "recorded next move", "review current work",
                                  hold="held move"))
            if rest:
                items.append(Item("optional", rest, "boundary", "cost of resting", "weigh remaining fuel", hold="held move"))
        elif line.startswith("asks: "):
            items.append(Item("judgment", line, "boundary", "decision pending", "review next move"))

    for name in observe("room", lambda: reap.loose(room), []):
        items.append(Item("required", name, "room root", "loose file", "move or discard",
                          hold="left in room"))
    for line in state.get("left") or []:
        items.append(Item("judgment", line.partition("; ")[0], "last room check", "may be stale", "verify checkout",
                          hold="left in room"))
    items.append(Item("unknown", "remote refs, session processes, path guards and wake size",
                      "outside preview", "live status unverified", "see stop diagnostics"))
    for command in observe("paused calls", lambda: _pauses(room), []):
        items.append(Item("required", command, PAUSED_CONTROL_NAME, "call suspended", "resume or drop",
                          hold="paused call"))
    if thread:
        for key in observe("receipts", lambda: cites.uncited(
                room, thread, room.name, float(state.get("booted_at") or 0)), []):
            items.append(Item("required", key, "channel sends", "receipt due", "record under ## Misses",
                              hold="receipts"))
        goals = observe("goals", lambda: jack._goal_miss(room, parsed, thread=thread), "")
        for goal in goals.splitlines()[1:]:
            items.append(Item("judgment", goal, "goal cue", "unresolved", "record a goal decision", hold="goals"))
        if observe("pick", lambda: jack._pick_miss(room, parsed, thread=thread), ""):
            items.append(Item("judgment", "no pick this gen", "ledger", "undecided", "record a pick", hold="pick"))
    else:
        items.append(_unknown("boundary", "no thread for goals or receipts"))
    for act in state.get("readme_acts") or []:
        items.append(Item("judgment", act, "jack-state", "handover reminder", "update thread README",
                          hold="README"))
    due = observe("context", lambda: jack._due_mark(state))
    if "context" in state and due is not None:
        threshold = (int(state["mark_at"]) + reincarnate.REARM
                     if state.get("mark_at") is not None else reincarnate.MARK)
        items.append(Item("judgment" if due else "optional",
                          f"context {state['context']} · next mark {threshold}", "jack-state",
                          "context mark reached" if due else "context in use", "consider hold or molt",
                          hold="context mark"))
    else:
        items.append(_unknown("jack-state", "context unavailable"))
    if observe("ledger", lambda: jack._rendered_before_ledger(room)):
        items.append(_unknown("ledger", "boundary may be stale · newer strand facts"))
    if before != observe("input revisions", lambda: _revision(room)):
        items.append(_unknown("input revisions", "inputs changed · all rows may be stale"))
    return version, tuple(items)


def render(snapshot, *, expand=False, below=()):
    """``below``: the holds the same block says in full; their rows are counted here, not repeated."""
    source, items = snapshot
    out = [f"STOP PREVIEW · read only · {source}"]
    for group in ("required", "current", "waiting", "judgment", "optional", "unknown"):
        found = [item for item in items if item.group == group]
        rows = [item for item in found if item.hold not in below]
        if group == "current" and not rows:
            continue
        out.append(f"{group.upper()} · {len(rows)}"
                   + (f" · {len(found) - len(rows)} in full below" if len(found) > len(rows) else ""))
        hidden = 0
        for index, item in enumerate(rows):
            if index >= 8 and not expand and not item.letter and group != "unknown":
                hidden += 1
                continue
            out.append(f"  {item.text} · {item.source} · {item.consequence} → {item.action}")
        if hidden:
            out.append(f"  {hidden} more · brnrd runtime preview --expand")
    return "\n".join(out)


def first_stop(room, state, holds=()):
    # The held move is the block's last line (jack._stop_footer).
    return render(collect(room, state=state, said=state.get("said") or ()), below=(*holds, "held move"))


def main(argv):
    from .refusals import Parser
    from .verbs_loom import _room
    parser = Parser(verb="preview")
    parser.add_argument("--room")
    parser.add_argument("--expand", action="store_true")
    args = parser.parse_args(argv)
    print(render(collect(_room(args.room).resolve()), expand=args.expand))
    return 0
