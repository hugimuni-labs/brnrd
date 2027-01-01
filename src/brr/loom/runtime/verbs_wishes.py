"""Read wishes or write explicit wish facts through the existing ledger."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon2.facts import Fact
from .home import Home, home_of_room, mint, resolve_home, strand_of_room
from .ledger import append, read_facts
from .waits import GRAMMAR, wish_waiters
from .wishes import WISH_KINDS, Say, waits_on, waits_word, wishes, wish_line
from .refusals import Parser, refuse


def _room_path(arg: str | None) -> Path:
    raw = arg or os.environ.get("BRNRD_ROOM")
    if not raw:
        raise SystemExit("no --room and BRNRD_ROOM is unset")
    return Path(raw)


def _context(args, *, need_thread: bool = True):
    if args.room or os.environ.get("BRNRD_ROOM"):
        if args.home:
            raise ValueError("--home is not allowed inside a strand room")
        room = _room_path(args.room)
        thread = None
        if need_thread:
            from .lifecycle import own_thread
            thread = own_thread(room)
        return home_of_room(room), "strand:" + strand_of_room(room), thread
    return Home(resolve_home(args.home)[0]), "person:operator", None


def checkpointed_wishes(home):
    """The wishes projection: newest checkpoint plus tail, else the narrow kinds fold."""
    from .checkpoint import Fallback, load_wishes
    try:
        loaded = load_wishes(home)
        if loaded is not None:
            return loaded.to_wishes()
    except Fallback:
        pass
    from .ledger import read_kinds
    return wishes(read_kinds(home, (*WISH_KINDS, "wish.same")))


def _declare(args, how: str) -> None:
    """This body said how it ends: the jack lets its first stop through."""
    from .jack import declare
    from .verbs_loom import _room
    declare(_room(args.room), how)


def say_span(raw: str, facts) -> Say:
    match = re.fullmatch(r"(.+?)(?:@(\d+)\+(\d+))?", raw)
    if not match:
        raise ValueError("--say expects L or L@off+len")
    ident, offset, length = match.groups()
    letters = {str(f.data.get("id", f.id)): f for f in facts if f.kind == "letter"}
    if ident not in letters:
        raise ValueError(f"--say: no letter {ident}")
    off, size = int(offset or 0), int(length) if length is not None else None
    if off + (size or 0) > len(letters[ident].data.get("body", "")):
        raise ValueError(f"--say: span past the end of {ident}")
    return Say(ident, off, size)


def wish_fact(facts, *, by, ident, says=(), line=None, thread=None, sender=None, parent=None, rec=None, kind=None):
    known = wishes(facts)
    current = known.get(ident)
    if parent is not None and parent not in known:
        raise ValueError(f"--parent: no wish {parent}")
    if ident == "new":
        ident = "w-" + mint(12)
        if not line or not line.strip():
            raise ValueError("wish new requires --line")
        if not thread:
            raise ValueError("wish new requires --thread outside a thread room")
    elif current is None:
        from .ids import resolve_wish
        ident = resolve_wish(known, ident)
        current = known[ident]
    data = {
        "wish": ident, "says": [Say.read(say).row() for say in says],
        "from": sender or (current.sender if current else "person"),
        "line": line if line is not None else current.line,
        "thread": thread if thread is not None else current.thread,
    }
    if parent is not None:
        data["parent"] = parent
    if rec is not None:
        data["rec"] = rec
    if kind is not None:
        data["kind"] = kind
    if data["from"] == "resident" and not (parent or (current and current.parent)):
        raise ValueError("an ask needs the wish it unblocks: ask --for <wish>")
    return Fact(kind="wish", by=by, id=ident if current is None else "wish:" + mint(12), data=data)


def _arguments(parser):
    parser.add_argument("--home")
    parser.add_argument("--room")
    parser.add_argument("--thread")


def _ask_presentation_arguments(parser):
    parser.add_argument("--ask-type", choices=("action", "choice"))
    parser.add_argument("--step", action="append", help="one exact, copyable step; repeat for more steps")


def _ask_presentation(args, current=None):
    ask_type = args.ask_type or (current.ask_type if current else "")
    steps = args.step if args.step is not None else (current.steps if current and ask_type == "action" else [])
    rec = args.rec if args.rec is not None else (current.rec if current else "")
    if args.step is not None and ask_type != "action":
        raise ValueError("--step requires an action ask")
    if ask_type == "action" and (not steps or any(not step.strip() for step in steps)):
        raise ValueError("an action ask needs nonblank --step text")
    if ask_type == "choice" and not rec.strip():
        raise ValueError("a choice ask needs --rec")
    return {"ask_type": ask_type, "steps": steps, "rec": rec}


def _retype_ask(home, facts, args, by, thread):
    current = wishes(facts).get(args.id)
    if not current or current.sender != "resident" or not current.open:
        raise ValueError("ask presentation requires an open resident ask id")
    if thread and thread not in {current.thread, home.main_thread()}:
        raise ValueError("only the ask's thread or inbox can retype it")
    fields = _ask_presentation(args, current)
    if not fields["ask_type"]:
        raise ValueError("retyping a legacy ask requires --ask-type")
    if any(getattr(current, field) != value for field, value in fields.items()):
        append(home, Fact(kind="ask.presentation", by=by, id="ask.presentation:" + mint(12),
                          data={"wish": current.id, **fields}))


def _wish_arguments(parser):
    _arguments(parser)
    _ask_presentation_arguments(parser)
    parser.add_argument("--rec", help="recommendation on the ask being retyped")
    parser.add_argument("id", nargs="?", help="the wish; omitted only with --needs, which then lists every waiting row")
    parser.add_argument("more", nargs="*", metavar="W-ID", help="with --default-at: more asks that share it")
    parser.add_argument("--default-at", dest="default_at", metavar="WHEN",
                        help="on open asks: unless they answer by then, you are woken to do what --default says, "
                             "and the ask shows as owed until it is closed or restated")
    parser.add_argument("--default", help="with --default-at: what you do then, e.g. \"close it: <why>\" "
                                          "(without it, the ask's rec)")
    parser.add_argument("--say", action="append", default=[])
    parser.add_argument("--line")
    parser.add_argument("--parent")
    parser.add_argument("--from", dest="sender", choices=("person", "resident"))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--read")
    action.add_argument("--clear-wait", action="store_true", help="clear your thread's wait on the wish")
    action.add_argument("--result")
    action.add_argument("--accept", choices=("word", "act", "implied"))
    action.add_argument("--drop")
    parser.add_argument("--force", action="store_true", help="drop even while other wishes ride on it")
    parser.add_argument("--same-as", dest="same_as", metavar="W-ID",
                        help="merge this wish into W-ID: its letters move there, and it closes as the same")
    parser.add_argument("--deliver", action="store_true")
    parser.add_argument("--replaces", metavar="DELIVERY-ID",
                        help="with --result --deliver, the previous revision on this wish")
    parser.add_argument("--ref")
    parser.add_argument("--wait", help="the condition that reopens the park: " + GRAMMAR)
    parser.add_argument("--until", help="when the park re-asks its thread if nothing resolved")
    parser.add_argument("--top", metavar="LETTER",
                        help="the person's letter that puts this wish on top of their order")
    parser.add_argument("--pick", metavar="WHY", help="the resident works this wish next, and why")
    parser.add_argument("--goal", metavar="GOAL",
                        help="the active goal this wish serves (its file name under goals/), or none; "
                             "use alone or with --pick. A body's link is an attempt and names all four of "
                             "--because, --expect, --by and --cost")
    parser.add_argument("--because", help="with --goal: why this should move the goal")
    parser.add_argument("--expect", help="with --goal: what must come back, checkable by anyone (a reply, a count, a payment)")
    parser.add_argument("--by", help="with --goal: when to judge it: YYYY-MM-DDTHH:MM:SSZ, +<n>h or +<n>d")
    parser.add_argument("--cost", help="with --goal: the most it may cost (money, hours, calls)")
    parser.add_argument("--judge", choices=("keep", "change", "stop"),
                        help="the verdict on the wish's open attempt, with --came and --hit; "
                             "keep takes a new --by, change a new --expect and --by")
    parser.add_argument("--came", help="with --judge: what came back, and where it was read")
    parser.add_argument("--hit", choices=("yes", "no"), help="with --judge: did the expectation come true")
    parser.add_argument("--spent", help="with --judge: what it cost, in the words of --cost")
    from .trust import ANSWERS
    parser.add_argument("--answer", choices=ANSWERS,
                        help="how the person answered this ask: took the rec, changed it, or said never")
    parser.add_argument("--left", action="append", default=[],
                        help="a step still to do; repeat for each, the whole list (same to repeat, none with --deliver to clear)")
    parser.add_argument("--need", action="append", default=[],
                        help='a requirement row: "<words>", <n>:"<new words>" to replace row n, '
                             "or <n> with --met or --dropped")
    parser.add_argument("--no-need", dest="no_need", action="store_true",
                        help="with --say: the cited letter asks nothing new of this wish")
    parser.add_argument("--needs", action="store_true", help="list every requirement row of the wish")
    parser.add_argument("--met", metavar="KIND:REF", help="with --need <n>: the receipt that meets row n; "
                        "on an ask, letter:<id>: the person's letter that answered it, which closes it")
    parser.add_argument("--dropped", action="store_true",
                        help="with --need <n> and --say <letter>: the person let row n go")
    parser.add_argument("--proposed", action="store_true",
                        help="with --need: the row is my proposal, waiting on the person")
    parser.add_argument("--source", metavar="FILE", help="with --need: the row comes from this file of the person's")
    parser.add_argument("--not-yet", dest="not_yet", metavar="N,N",
                        help="with --deliver: waiting rows this delivery does not meet, named to the person")


class SeekFacts:
    """A cmd_wish snapshot whose wishes projection starts from the checkpoint.

    The full fact list loads only if a branch asks for facts beyond the
    checkpointed projection; the common reads and writes never do.
    """
    def __init__(self, home):
        self.home = home
        self._loaded = None
        self._told = None
        self._state = None

    def _checkpoint(self):
        if self._state is None:
            from .checkpoint import Fallback, load_wishes
            try:
                loaded = load_wishes(self.home)
            except Fallback:
                loaded = None
            self._state = loaded

    def told_wishes(self):
        if self._told is None:
            if self._loaded is not None:
                return wishes(self._loaded)
            self._checkpoint()
            if self._state is not None:
                self._told = self._state.to_wishes()
            else:
                self._loaded = read_facts(self.home)
                self._told = wishes(self._loaded)
        return self._told

    def strand_gen(self, strand: str) -> int:
        self._checkpoint()
        return self._state.gens.get(strand, 0) if self._state is not None else _gen(self._facts(), strand)

    def _facts(self):
        if self._loaded is None:
            self._loaded = read_facts(self.home)
        return self._loaded

    def __iter__(self):
        return iter(self._facts())

    def __len__(self):
        return len(self._facts())

    def __getitem__(self, index):
        return self._facts()[index]


def _set_default(home, facts, args, by, thread) -> int:
    """``wish <ask> [<ask> …] --default-at <when> [--default "<what you do then>"]``: a promise with its date.

    A letter can say "closed on the 26th unless you object" of ten asks at once; this is that, on the asks."""
    from datetime import datetime, timezone

    from .ids import resolve_wish
    from .waits import _instant, when
    allowed = {"id", "more", "default_at", "default", "home", "room"}
    if extra := sorted(name for name, value in vars(args).items() if name not in allowed and value):
        raise ValueError(f"--default-at takes no other wish change (given: {', '.join(extra)})")
    if args.default_at is None or not args.id:
        raise ValueError("--default and more than one wish go with --default-at <when>")
    if not by.startswith("strand:"):
        raise ValueError("--default-at: only a body says what it will do")
    now = datetime.now(timezone.utc)
    due = when(args.default_at, now, "--default-at")
    if _instant(due) <= now:
        raise ValueError(f"--default-at {due} has passed: do it now, then close the ask (--drop \"<why>\")")
    found, rows = wishes(facts), []
    for ident in dict.fromkeys(resolve_wish(found, raw) for raw in (args.id, *args.more)):
        ask = found[ident]
        if ask.sender != "resident" or not ask.parent or not ask.open:
            raise ValueError(f"--default-at: {ident} is not an open ask")
        if thread not in (ask.thread, home.main_thread()):
            raise ValueError(f"--default-at: {ident} is an ask of thread:{ask.thread}; only it or the inbox dates it")
        what = " ".join((args.default if args.default is not None else ask.rec).split())
        if not what:
            raise ValueError(f"--default-at: {ident} has no rec, so say what you do then: --default \"close it: <why>\"")
        fact = wish_fact(facts, by=by, ident=ident)
        fact.data.update(default_at=due, default=what)
        rows.append(fact)
    for fact in rows:
        append(home, fact)
        _say([f"{fact.data['wish']}: unless they answer by {due}, you do this: {fact.data['default']}"])
        print(fact.data["wish"])
    return 0


def cmd_wish(args):
    try:
        home, by, thread = _context(args)
        facts = SeekFacts(home)
        if args.replaces is not None and not (args.result and args.deliver):
            raise ValueError("--replaces goes with --result and --deliver")
        if args.default_at is not None or args.default is not None or args.more:
            return _set_default(home, facts, args, by, thread)
        if args.id is None and not args.needs:
            raise ValueError("wish: name the wish (wish <w-id> …); only --needs goes without one")
        if args.id is not None and args.id != "new":
            # Any form the loom printed: the w-id, or a prefix of it; else the closest, refused.
            from .ids import resolve_wish
            args.id = resolve_wish(wishes(facts), args.id)
        if args.ask_type is not None or args.step is not None or args.rec is not None:
            if (args.say or args.left or args.force or args.deliver or args.clear_wait or
                    any(getattr(args, flag) is not None for flag in (
                        "goal", "judge", "top", "pick", "answer", "read", "result", "accept", "drop",
                        "line", "sender", "thread", "parent", "ref", "wait", "until"))):
                raise ValueError("ask presentation takes no other wish changes")
            _retype_ask(home, facts, args, by, thread)
            print(args.id)
            return 0
        if args.met is not None and not args.need and not args.needs and not args.dropped:
            return _ask_met(home, facts, args, by)
        if (args.needs or args.met is not None or args.dropped
                or (args.need and not args.say and not any(x is not None for x in (
                    args.line, args.sender, args.thread, args.parent)))):
            return _cmd_needs(home, facts, args, by)
        if args.not_yet is not None and not args.deliver:
            raise ValueError("--not-yet goes with --deliver")
        if (args.proposed or args.source is not None) and not args.need:
            raise ValueError("--proposed and --source go with --need")
        if args.same_as is not None:
            return _merge(home, facts, args, by)
        if args.force and args.drop is None:
            raise ValueError("--force requires --drop or --same-as")
        if args.judge is not None:
            for row in _judge_facts(home, args, facts, by):
                append(home, row)
            print(args.id)
            return 0
        if args.goal is None and any(getattr(args, flag) is not None for flag in ATTEMPT_PARTS + JUDGE_PARTS):
            raise ValueError("--because, --expect, --by and --cost go with --goal; --came, --hit and --spent with --judge")
        if args.goal is not None:
            goal = _goal_fact(home, args, facts, by)
            pick = _rank_fact(args, facts, by) if args.pick is not None else None
            if goal.data.get("expect"):
                _say(_dead_attempts(wishes(facts), goal.data["goal"]))
            append(home, goal)
            if pick is not None:
                append(home, pick)
            print(args.id)
            return 0
        if args.top is not None or args.pick is not None:
            conflicting = any(x is not None for x in (
                args.read, args.result, args.accept, args.drop, args.answer, args.line,
                args.sender, args.thread, args.parent, args.ref, args.wait, args.until))
            if conflicting or args.deliver or args.clear_wait or args.say or args.need or args.force:
                raise ValueError("--top and --pick take no other wish change (--left may go with --pick)")
            rank = _rank_fact(args, facts, by)
            left = _left_fact(args, facts, by) if args.left else None
            append(home, rank)
            if left is not None:
                _record_left(home, facts, left)
                _declare(args, "left")
            print(args.id)
            return 0
        if args.answer is not None:
            append(home, _answer_fact(args, facts, by))
            print(args.id)
            return 0
        if args.clear_wait:
            if args.wait is not None or args.until is not None:
                raise ValueError("--clear-wait takes neither --wait nor --until")
            args.read = "wait cleared"
        actions = any(x is not None for x in (args.read, args.result, args.accept, args.drop))
        left = _left_fact(args, facts, by) if args.left else None
        if left is not None and not actions:
            if args.say or any(x is not None for x in (args.line, args.sender, args.thread, args.parent)):
                raise ValueError("--left restates what is left; it takes no touch flags")
            _record_left(home, facts, left)
            _declare(args, "left")
            print(args.id)
            return 0
        if left is not None and args.result is None:
            raise ValueError("--left goes alone or with --result")
        if args.deliver and args.result is None:
            raise ValueError("--deliver requires --result")
        if args.ref is not None and args.accept is None and args.answer is None:
            raise ValueError("--ref requires --accept or --answer")
        if (args.wait is not None or args.until is not None) and args.read is None:
            raise ValueError("--wait and --until go with --read \"waiting: …\"")
        touches = args.say or any(x is not None for x in (args.line, args.sender, args.thread, args.parent))
        if args.id != "new" and not actions and not touches:
            current = wishes(facts).get(args.id)
            if current is None:
                raise ValueError(f"no wish {args.id}")
            print(wish_line(current))
            return 0
        if actions:
            found = wishes(facts)
            if args.id == "new" or args.id not in found:
                raise ValueError(f"no wish {args.id}; create it with wish new first")
            if args.say or args.sender or args.thread or args.parent or (args.line is not None and args.result is None):
                raise ValueError("touch flags cannot accompany a reading, result or verdict")
            data = {"wish": args.id}
            if args.read is not None:
                kind = "wish.read"
                data.update(reading=args.read, by="person" if by.startswith("person:") else "resident")
                if thread is not None:
                    data["thread"] = thread
                if args.wait is not None and not args.read.startswith("waiting:"):
                    data["reading"] = "waiting: " + args.read
                if data["reading"].startswith("waiting:"):
                    data["wait"] = _wait(home, facts, args.id, args.wait, args.until, thread=thread, writer=by)
                    if by.startswith("strand:"):
                        from . import unasked
                        unasked.check(found, args.id, data["wait"].get("on"), data["reading"], unasked.people(facts),
                                      facts)
                    _guard_long_park(home, facts, args.id, data["wait"], args.read, thread, by)
            elif args.result is not None:
                result_kind, sep, ref = args.result.partition(":")
                if not sep or not result_kind or not ref or not args.line:
                    raise ValueError("--result requires kind:ref and --line")
                kind = "wish.result"
                data.update(kind=result_kind, ref=ref, line=args.line, delivered=args.deliver)
                if result_kind == "host":
                    data.update(store_host_file(home, ref))
                if args.deliver:
                    from .needs import refuse_held
                    if args.replaces is not None:
                        results = found[args.id].results
                        if not any(r.get("delivery_id") == args.replaces and r.get("delivered") for r in results):
                            raise ValueError("--replaces must name a delivery on this wish")
                        if any(r.get("replaces") == args.replaces and r.get("delivered") for r in results):
                            raise ValueError("--replaces must name the current revision")
                        data["replaces"] = args.replaces
                    named = refuse_held(found[args.id], args.not_yet)
                    if named:
                        data["not_yet"] = [r["n"] for r in named]
                    held = _verified(home, facts, data)
                    if held is not None:
                        left = _held_left(args, facts, by, held, left)
                    else:
                        _cost(home, facts, data, found)
            else:
                if args.drop is not None and by.startswith("strand:") and found[args.id].attempt_open:
                    raise ValueError(f"{args.id} has an open attempt under goal {found[args.id].attempt['goal']}: "
                                     f"judge it first (wish {args.id} --judge stop --came \"…\" --hit yes|no), "
                                     "so an attempt is never dropped unjudged")
                if args.drop is not None and not args.force:
                    waiters = wish_waiters(home, facts, found, args.id, datetime.now(timezone.utc))
                    if waiters:
                        lines = [f"{wish.id} · thread:{thread} · {json.dumps(read['reading'], ensure_ascii=False)}"
                                 for wish, read, thread in waiters]
                        lines.append("Write to the waiting thread(s) first, or pass --force.")
                        print("\n".join(lines), file=sys.stderr)
                        return 1
                kind = "wish.verdict"
                data.update({"as": "accepted" if args.accept else "dropped",
                             "evidence": args.accept or "word",
                             "ref": args.ref if args.accept else args.drop})
            fact = Fact(kind=kind, by=by, id=kind + ":" + mint(12), data=data)
        else:
            if args.need and args.no_need:
                raise ValueError("--need or --no-need, not both")
            if args.no_need and not args.say:
                raise ValueError("--no-need goes with --say <letter>")
            if args.no_need and args.id != "new":
                from .needs import remind_no_need
                remind_no_need(wishes(facts).get(args.id))
            says = [say_span(s, facts) for s in args.say]
            if by.startswith("strand:") and args.id != "new" and not args.need and not args.no_need:
                _first_stamp_says_need(facts, args.id, says)
            fact = wish_fact(facts, by=by, ident=args.id,
                             says=says, line=args.line,
                             thread=args.thread or (thread if args.id == "new" else None), sender=args.sender,
                             parent=args.parent)
            if args.line is not None and fact.data["from"] == "resident" and by.startswith("strand:"):
                from .raises import alone, merge_of
                alone(args.line)
                asked = wishes(facts).get(args.id)
                if asked is not None and asked.answered_by == "reply":
                    # The line says which merge would answer it, so a new line says it anew.
                    fact.data["merges"] = merge_of(args.line, asked.kind, lambda number: _repo(facts, number))
        target = fact.data["thread"] if "thread" in fact.data else wishes(facts)[args.id].thread
        # Ending a wish only records the end. A thread folder removed from main must not keep
        # its wishes open for ever; a delivery or a park still needs the thread.
        ends = (fact.kind == "wish.verdict" and args.accept != "implied") or (
            fact.kind == "wish.result" and not args.deliver)
        if not ends and not home.routable(target):
            raise ValueError("wish: thread must exist on main")
        if fact.kind == "wish":
            from .lifecycle import CLOSED, read_thread, reopen_for
            if not by.startswith("strand:"):
                if read_thread(home, target).get("status") in CLOSED:
                    raise ValueError(f"wish: {target} is closed on main, and a wish placed there "
                                     "reopens it; place it from a strand room, which lands the reopen")
            else:
                from .lifecycle import effects
                from .verbs_loom import _room
                reopened = reopen_for(_room(args.room), [fact])
                for opened in reopened:
                    append(home, opened)
                _say(effects(home, [fact], reopened))
        closing = (fact.kind == "wish.verdict" and args.accept == "implied"
                   and by.startswith("strand:"))
        if closing:
            from .ask_actions import resident_close

            current = found[args.id]
            if resident_close(current):
                print(args.id)
                return 0
            if current.verdict or not args.ref or not args.ref.strip():
                raise ValueError("implied close needs an unjudged wish and --ref evidence")
        if actions and kind == "wish.result" and data.get("delivered") and by.startswith("strand:"):
            from .home import is_channel

            delivering = found[args.id]
            if delivering.sender == "person":
                target = _delivery_target(home, delivering, thread, facts=facts, quiet=True)
                if target is None or is_channel(target):
                    data["ios_alert"] = True
        append(home, fact)
        if fact.kind == "wish":
            for row in _touch_rows(facts, fact, args, by):
                append(home, row)
        if closing:
            _tell_closed(home, args, current, thread)
        if left is not None:
            _record_left(home, facts, left)
        # A park is a reading that says what it waits on, the one the board shows.
        if actions and kind == "wish.result" and data.get("unverified"):
            # Held: the body hears the fact at this boundary, and its left says it.
            print(f"wish: held, not delivered: {data['unverified']}", file=sys.stderr)
            if by.startswith("strand:"):
                _declare(args, "left")
            return 1
        if actions and kind == "wish.result" and by.startswith("strand:"):
            if args.deliver:
                if left is None and (delivering.left or {}).get("steps"):
                    print("Previous steps remain open. To clear completed steps, include --left none "
                          "with the final delivery.", file=sys.stderr)
                _tell_delivered(home, args, wishes(facts)[args.id], data, thread, fact.id)
            _declare(args, "result")
        elif actions and kind == "wish.read" and by.startswith("strand:") and "wait" in data:
            _declare(args, "park")
            _say([_wakes(home, facts, by, data)])
            if data["wait"].get("reminder"):
                _say([data["wait"]["reminder"]])
            _rest_line(args, data)
        if fact.kind == "wish" and args.id == "new":
            _related(home, fact.data["line"], facts, fact.data["thread"])
        print(fact.data["wish"])
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        return refuse("wish", exc)


def _merge(home, facts, args, by) -> int:
    """``wish <dup> --same-as <w-id>``: the answer to a "same as?" offer, or a duplicate seen later.

    The duplicate's letters move onto the kept wish as one stamp, and the duplicate closes
    as dropped, ``same_as`` the kept one. Nothing the person said is lost: the words now sit
    where they belong, which is the whole point of preferring a duplicate to a wrong link."""
    from .ids import resolve_wish
    others = [flag for flag in ("goal", "top", "pick", "answer", "read", "result", "accept", "drop",
                                "line", "sender", "thread", "parent", "ref", "wait", "until")
              if getattr(args, flag, None) is not None]
    if others or args.say or args.left or args.need or args.deliver or args.clear_wait:
        raise ValueError("--same-as takes no other wish change (only --force)")
    found = wishes(facts)
    dup = found.get(args.id)
    if dup is None:
        raise ValueError(f"no wish {args.id}")
    keep = resolve_wish(found, args.same_as)
    if keep == dup.id:
        raise ValueError(f"--same-as: {dup.id} is itself")
    if not dup.open:
        raise ValueError(f"--same-as: {dup.id} is {dup.state} already")
    if not found[keep].open:
        raise ValueError(f"--same-as: {keep} is {found[keep].state}; reopen it, or merge the other way")
    if by.startswith("strand:") and dup.attempt_open:
        raise ValueError(f"--same-as: {dup.id} has an open attempt under goal {dup.attempt['goal']}: "
                         f"judge it first (wish {dup.id} --judge stop --came \"…\" --hit yes|no), "
                         "so an attempt is never closed unjudged")
    if not args.force:
        waiters = wish_waiters(home, facts, found, dup.id, datetime.now(timezone.utc))
        if waiters:
            lines = [f"{wish.id} · thread:{thread} · {json.dumps(read['reading'], ensure_ascii=False)}"
                     for wish, read, thread in waiters]
            lines.append("Write to the waiting thread(s) first, or pass --force.")
            print("\n".join(lines), file=sys.stderr)
            return 1
    moved = [say for say in dup.says if say not in found[keep].says]
    if moved:
        append(home, wish_fact(facts, by=by, ident=keep, says=moved))
    append(home, Fact(kind="wish.verdict", by=by, id="wish.verdict:" + mint(12),
                      data={"wish": dup.id, "as": "dropped", "evidence": "implied", "ref": keep, "same_as": keep}))
    _say([f"{dup.id} is the same as {keep}: "
          + (f"{len(moved)} letter{'s' if len(moved) != 1 else ''} moved" if moved else "no letter to move")
          + f", {dup.id} closed"])
    print(keep)
    return 0


def _first_stamp_says_need(facts, ident, says) -> None:
    """A strand's first stamp of a person's letter onto a wish names a row or says it carries none."""
    from .dispositions import is_person, letter_index
    letters = letter_index(facts)
    current = wishes(facts).get(ident)
    for say in says:
        letter = letters.get(say.letter)
        if letter is None or not is_person(letter):
            continue
        if current is None or not any(s.letter == say.letter for s in current.says):
            raise ValueError(
                f"the first stamp of {say.letter} onto {ident} says what it asks of the wish: "
                '--need "<words>" (a new row), --need <n>:"<words>" (row n changed), '
                "or --no-need (it asks nothing new)")


def _touch_rows(facts, fact, args, by) -> list:
    """Rows written beside a touch: ``--need`` with ``--say``, and a child's carried rows."""
    from .needs import birth_facts, carried_facts
    from .wishes import Wish
    ident = fact.data["wish"]
    rows = []
    if args.need:
        current = wishes(facts).get(ident) or Wish(ident)
        says = fact.data.get("says") or []
        rows += birth_facts(current, args.need, by=by, source=_need_source(args, says),
                            state="proposed" if args.proposed else "open")
    if (fact.id == ident and fact.data.get("parent") and fact.data.get("from") != "resident"):
        parent = wishes(facts).get(fact.data["parent"])
        if parent is not None and parent.needs:
            rows += carried_facts(parent, ident, by=by)
    return rows


def _need_source(args, says) -> dict:
    if says:
        return says[0] if isinstance(says[0], dict) else Say.read(says[0]).row()
    if args.source is not None:
        return {"file": args.source}
    if args.proposed:
        return {"proposal": True}
    raise ValueError("a row names its source: --say <letter>, --source <file of theirs>, or --proposed")


def _cmd_needs(home, facts, args, by) -> int:
    """``--needs`` reads; ``--need`` alone adds rows; ``--need <n> --met|--dropped`` settles one."""
    from .needs import birth_facts, listing, numbers, state_fact
    if args.id is None:
        if not args.needs or args.need or args.met is not None or args.dropped:
            raise ValueError("wish: name the wish; only --needs reads every wish")
        from .needs import all_waiting
        print(all_waiting(wishes(facts)))
        return 0
    current = wishes(facts).get(args.id)
    if current is None:
        raise ValueError(f"no wish {args.id}")
    others = (args.read, args.result, args.accept, args.drop, args.goal, args.top, args.pick, args.answer,
              args.wait, args.until, args.not_yet)
    if args.left or args.deliver or args.clear_wait or args.no_need or any(x is not None for x in others):
        raise ValueError("--need, --needs, --met and --dropped take no other wish change")
    if args.needs:
        if args.need or args.met is not None or args.dropped:
            raise ValueError("--needs only reads")
        print(listing(current))
        return 0
    if args.met is not None or args.dropped:
        if args.met is not None and args.dropped:
            raise ValueError("--met or --dropped, not both")
        ns = numbers(args.need)
        if len(ns) != 1 or len(args.need) != 1:
            raise ValueError("--met and --dropped settle one row: --need <n>")
        n = ns[0]
        if args.met is not None:
            from .verify import check
            from .dispositions import result_of
            result = result_of(args.met)
            row = current.needs.get(n)
            if row is None:
                raise ValueError(f"--need {n}: {args.id} has no row {n}")
            checked = check(home, facts, result["kind"], result["ref"], str(row["words"]))
            if not checked.ok:
                raise ValueError(f"--met {args.met}: not borne out: {checked.line}")
            fact = state_fact(current, n, "met", by=by, ref=f"{result['kind']}:{result['ref']}",
                              **{"word" if checked.word else "verified": checked.line})
        else:
            if len(args.say) != 1:
                raise ValueError("--dropped names the person's letter that let it go: --say <letter>")
            say = say_span(args.say[0], facts)
            from .dispositions import is_person, letter_index
            letter = letter_index(facts).get(say.letter)
            if letter is None or not is_person(letter):
                raise ValueError("--dropped: only a person's letter drops a row")
            fact = state_fact(current, n, "dropped", by=by, why=f"dropped on {say.letter}")
        append(home, fact)
        print(f"{args.id} row {n}: {fact.data['state']}")
        return 0
    rows = birth_facts(current, args.need, by=by, source={}, state="proposed" if args.proposed else "open")
    source = _need_source(args, [])
    for row in rows:
        row.data["source"] = source
    for row in rows:
        append(home, row)
    print("\n".join(f"{args.id} row {row.data['n']}" for row in rows))
    return 0


def _ask_met(home, facts, args, by) -> int:
    """``wish <ask> --met letter:<id>``: the person's own letter answered the ask, so it closes now.

    The close is a verdict ``answered`` on that letter, never a result: a result would wait on the
    person to grant an answer they gave themselves (#3077). The board shows it with an undo, which
    reopens the ask. An action ask closes only on a checked act or the person's own "done"."""
    from .dispositions import is_person, letter_index, resolve
    others = (args.read, args.result, args.accept, args.drop, args.goal, args.top, args.pick, args.answer,
              args.wait, args.until, args.not_yet, args.line, args.sender, args.thread, args.parent, args.ref)
    if args.say or args.left or args.deliver or args.clear_wait or args.no_need or any(x is not None for x in others):
        raise ValueError("--met letter:<id> on an ask takes no other wish change")
    ask = wishes(facts).get(args.id)
    if ask is None:
        raise ValueError(f"no wish {args.id}")
    if ask.sender != "resident":
        raise ValueError("--met settles one row: --need <n> (without --need, --met closes an ask "
                         "on the person's letter that answered it)")
    kind, sep, raw = args.met.partition(":")
    if kind != "letter" or not sep or not raw.strip():
        raise ValueError(f"--met {args.met}: an ask closes on the person's letter that answered it: --met letter:<id>")
    if ask.ask_type == "action":
        raise ValueError(f"{args.id} asks the person to act: it closes on a checked act "
                         f"(wish {args.id} --accept act --ref <receipt>) or on their own 'done', never on a letter alone")
    letters = letter_index(facts)
    ident = resolve(letters, raw.strip())
    if ident is None:
        raise ValueError(f"--met {args.met}: no such letter")
    letter = letters[ident]
    if not is_person(letter):
        raise ValueError(f"--met {args.met}: not a person's letter; only their own words answer their ask")
    if letter.at < ask.born:
        raise ValueError(f"--met {args.met}: written before {args.id} was asked, so it cannot answer it")
    if not ask.open:
        print(f"{args.id} · {ask.state}")
        return 0
    append(home, Fact(kind="wish.verdict", by=by, id="wish.verdict:" + mint(12),
                      data={"wish": args.id, "as": "answered", "evidence": "letter", "ref": ident}))
    print(f"{args.id} · answered in {ident}")
    return 0


def _answer_fact(args, facts, by):
    """``--answer``: the reader's word on how an ask was answered, against its rec."""
    from .trust import answer_fact
    ask = wishes(facts).get(args.id)
    if ask is None or ask.sender != "resident":
        raise ValueError(f"--answer: {args.id} is not an ask")
    if not ask.rec:
        raise ValueError(f"--answer: {args.id} has no rec, so there is nothing to take or change")
    ref = args.ref or ask.answer
    if not ref:
        raise ValueError(f"--answer: no reply is bound to {args.id} yet; name it with --ref <letter>")
    return answer_fact(by, args.id, args.answer, ref)


def _rank_fact(args, facts, by):
    """``--top``: the person's order, citing the letter of theirs that moved it.
    ``--pick``: the resident's choice of what to build, with its why."""
    from .wishes import _person
    if args.top is not None and args.pick is not None:
        raise ValueError("--top is the person's order and --pick is yours: one at a time")
    current = wishes(facts).get(args.id)
    if current is None:
        raise ValueError(f"no wish {args.id}")
    if current.sender != "person" or not current.open:
        raise ValueError(f"{args.id} is not an open wish to the resident; only those are ranked or picked")
    if args.pick is not None:
        if not by.startswith("strand:"):
            raise ValueError("--pick: only a body picks what it builds")
        if not args.pick.strip():
            raise ValueError("--pick needs its why")
        return Fact(kind="wish.pick", by=by, id="wish.pick:" + mint(12),
                    data={"wish": args.id, "why": " ".join(args.pick.split())})
    from .dispositions import resolve
    letters = {str(f.data.get("id", f.id)): f for f in facts if f.kind == "letter"}
    ident = resolve(letters, args.top) if args.top not in letters else args.top
    if ident is None or not _person(letters[ident]):
        raise ValueError(f"--top {args.top}: not a person's letter; their order is theirs alone")
    return Fact(kind="wish.top", by=by, id="wish.top:" + mint(12), data={"wish": args.id, "ref": ident})


#: The expectation an attempt carries on its goal link (threads/attempts in the self), and the verdict's words.
ATTEMPT_PARTS = ("because", "expect", "by", "cost")
JUDGE_PARTS = ("came", "hit", "spent")


def _parts(args) -> dict:
    """The attempt parts given, whitespace folded; ``by`` stored as an instant."""
    parts = {k: " ".join(str(getattr(args, k, None) or "").split()) for k in ATTEMPT_PARTS
             if getattr(args, k, None) is not None}
    if "by" in parts:
        from .waits import when
        parts["by"] = when(parts["by"], datetime.now(timezone.utc), "--by")
    return parts


def _goal_fact(home, args, facts, by):
    """``--goal``: link a wish to the active goal it serves, so the board counts it there; ``none`` unlinks.

    A body's link to a goal is an attempt: it names why it should work, what must come back, by when,
    and the most it may cost, or it is refused. A person's link needs none of them. Written again before
    its date, the old expectation stays on the record as moved, never replaced quietly.
    """
    from .idle import active_goals
    if (any(x is not None for x in (args.top, args.read, args.result, args.accept, args.drop,
                                   args.answer, args.line, args.sender, args.thread, args.parent,
                                   args.ref, args.wait, args.until, getattr(args, "judge", None),
                                   *(getattr(args, k, None) for k in JUDGE_PARTS)))
            or args.left or args.clear_wait or args.say or args.force or args.deliver):
        raise ValueError("--goal goes alone or with --pick")
    found = wishes(facts)
    if args.id not in found:
        raise ValueError(f"no wish {args.id}")
    goal = args.goal.strip()
    parts = _parts(args)
    standing = found[args.id].attempt if found[args.id].attempt_open else None
    if goal == "none":
        goal = ""
        if parts:
            raise ValueError("--goal none unlinks: it takes no --because, --expect, --by or --cost")
    elif goal not in {g["id"] for g in active_goals(home)}:
        names = ", ".join(sorted(g["id"] for g in active_goals(home))) or "none landed"
        raise ValueError(f"--goal {goal}: not an active goal on the self's main (active: {names})")
    if by.startswith("strand:") and standing and standing["goal"] != goal:
        # Unlinked or moved to another goal, the open attempt would stand unjudged where no row reads it.
        where = f"linking it to goal {goal}" if goal else "unlinking"
        raise ValueError(f"{args.id} has an open attempt under goal {standing['goal']}: judge it before "
                         f"{where} (wish {args.id} --judge stop --came \"…\" --hit yes|no)")
    if goal and (parts or (by.startswith("strand:") and not standing)):
        # A re-link to the goal of the attempt that stands needs no parts: it would only move them.
        missing = [f"--{k}" for k in ATTEMPT_PARTS if not parts.get(k)]
        if missing:
            raise ValueError(
                f"--goal {goal}: work for a goal is an attempt; name {', '.join(missing)} "
                f"(wish {args.id} --goal {goal} --because \"why it should work\" --expect \"what must come back\" "
                "--by +14d --cost \"the most it may cost\")")
    fact = Fact(kind="wish.goal", by=by, id="wish.goal:" + mint(12), data={"wish": args.id, "goal": goal, **parts})
    from .selfrepo import floor_refusal
    message = floor_refusal(home, facts, extra=fact)
    if message:
        raise ValueError(message)
    return fact


def _judge_facts(home, args, facts, by) -> list:
    """``--judge``: the verdict on the open attempt (``wish.judged``); keep and change write the next expectation.

    The verdict is the attempt's, never the wish's: the work can be delivered and accepted while
    the attempt did not come true. The wish's measured tokens ride beside ``--spent`` when it has a thread.
    """
    if (any(x is not None for x in (args.top, args.pick, args.read, args.result, args.accept, args.drop,
                                   args.answer, args.line, args.sender, args.thread, args.parent,
                                   args.ref, args.wait, args.until, args.goal, args.because, args.cost))
            or args.left or args.clear_wait or args.say or args.force or args.deliver):
        raise ValueError("--judge goes with --came, --hit, --spent, and the next --expect or --by only")
    found = wishes(facts)
    wish = found.get(args.id)
    if wish is None:
        raise ValueError(f"no wish {args.id}")
    if not wish.attempt_open:
        raise ValueError(f"{args.id} has no open attempt to judge; one starts with "
                         f"wish {args.id} --goal <goal> --because … --expect … --by … --cost …")
    came = " ".join(str(args.came or "").split())
    if not came or args.hit is None:
        raise ValueError("--judge needs --came \"what came back, and where it was read\" and --hit yes|no")
    need = {"keep": ("by",), "change": ("expect", "by"), "stop": ()}[args.judge]
    given = [k for k in ("expect", "by") if getattr(args, k) is not None]
    if sorted(given) != sorted(need):
        what = " and ".join(f"--{k}" for k in need) or "no --expect or --by"
        raise ValueError(f"--judge {args.judge} takes {what}")
    attempt = wish.attempt
    data = {"wish": args.id, "of": attempt["id"], "verdict": args.judge, "came": came, "hit": args.hit == "yes"}
    if args.spent is not None:
        data["spent"] = " ".join(args.spent.split())
    _cost(home, facts, data, found)
    if "cost" in data:
        data["tokens"] = data.pop("cost")
    rows = [Fact(kind="wish.judged", by=by, id="wish.judged:" + mint(12), data=data)]
    if need:
        nxt = {k: attempt[k] for k in ATTEMPT_PARTS if attempt.get(k)}
        nxt.update(_parts(args))
        rows.append(Fact(kind="wish.goal", by=by, id="wish.goal:" + mint(12),
                         data={"wish": args.id, "goal": attempt["goal"], **nxt}))
    return rows


def _dead_attempts(found: dict, goal: str) -> list[str]:
    """What this goal already tried and judged stop or change, newest first: read before writing the next."""
    from .wishes import _short
    rows = sorted(((a["judged"]["at"], w, a) for w in found.values() for a in w.attempts
                   if a["goal"] == goal and a.get("judged") and a["judged"].get("verdict") in ("stop", "change")),
                  key=lambda r: r[0], reverse=True)
    if not rows:
        return []
    return [f"goal {goal}: judged before, read before this one:",
            *(f"  {a['judged']['verdict']} · {w.id} ({at[:10]}): {_short(w.line, 50)} · "
              f"expected {_short(a['expect'], 50)} · came {_short(a['judged'].get('came', ''), 60)}"
              for at, w, a in rows[:5])]


HOST_FILE_MAX = 1 << 30


def store_host_file(home, raw: str) -> dict:
    """A ``host:<path>`` result: the file's bytes go into the home's blob store
    as they are now, and the result records where it was and what it is."""
    import hashlib
    import mimetypes
    path = Path(os.path.expanduser(raw)).resolve()
    if not path.is_file():
        raise ValueError(f"--result host:{raw}: no regular file at {path}")
    size = path.stat().st_size
    if size > HOST_FILE_MAX:
        raise ValueError(f"--result host:{raw}: {size} bytes is past the 1 GiB a done may carry; "
                         "put it where the person can fetch it and deliver that link")
    folder = home.root / "blobs"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".host.{os.getpid()}.{mint(6)}.tmp"
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source, tmp.open("wb") as copy:
            for chunk in iter(lambda: source.read(1 << 20), b""):
                digest.update(chunk)
                copy.write(chunk)
            copy.flush()
            os.fsync(copy.fileno())
        sha = digest.hexdigest()
        os.replace(tmp, folder / sha)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(ref=str(path), sha256=sha, size=size, name=path.name,
                mime=mimetypes.guess_type(path.name)[0] or "application/octet-stream")


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def _verified(home, facts, data) -> str | None:
    """Done is true (``verify``): the forge's word on the result goes into ``data``.
    A result the forge does not bear out is not delivered; its fact is returned."""
    from .verify import check
    checked = check(home, facts, data["kind"], data["ref"], data["line"], sha256=data.get("sha256", ""))
    if not checked.ok:
        data.update(delivered=False, unverified=checked.line)
        return checked.line
    data["word" if checked.word else "verified"] = checked.line
    if checked.weakened:
        data["weakened"] = checked.weakened
    return None


def _held_left(args, facts, by, held: str, left):
    """A held delivery's left: its fact first, then the steps the body wrote beside it."""
    if not by.startswith("strand:"):
        return left
    steps = left.data["steps"] if left is not None else []
    if left is not None and not steps:
        # A failed handoff cannot clear the existing plan.
        steps = (wishes(facts)[args.id].left or {}).get("steps", [])
    steps = [held, *steps]
    strand = by.removeprefix("strand:")
    return Fact(kind="wish.left", by=by, id="wish.left:" + mint(12),
                data={"wish": args.id, "steps": steps, "gen": _gen(facts, strand)})


def _gen(facts, strand: str) -> int:
    if getattr(facts, 'strand_gen', None) is not None:
        return facts.strand_gen(strand)
    return max((int(f.data["gen"]) for f in facts if f.kind == "lease" and f.data.get("strand") == strand),
               default=0)


def _direct_delivery(facts, thread: str, opener: str, wish: str) -> bool:
    from .ledger import kind_facts
    from .project import sender_threads

    if opener.startswith("person:"):
        return True
    writers = sender_threads(facts)
    return any(grant.data["thread"] == thread and wish in grant.data["wishes"]
               and f"thread:{writers.get(grant.by.removeprefix('strand:'))}" == opener
               for grant in kind_facts(facts, "wish.delivery.grant"))


def _delivery_target(home, wish, thread, *, facts=None, quiet=False) -> str | None:
    """Send a receipt to the opener or the original chat, or explain why there is no send."""
    from .lifecycle import read_thread
    from .project import reply_channels
    from .spend import door

    person = wish.sender == "person"
    opener = ""
    if not person or thread != home.main_thread():
        opener = read_thread(home, thread).get("opened-by") or ""
    target = None
    if not person:
        if not opener.startswith("thread:"):
            print("not delivered: resident wish has no thread opener")
            return
        recipient = door(home, opener)
        if recipient == thread:
            print("not delivered: opener's door resolves to this thread")
            return
        target = f"thread:{recipient}"
    else:
        if facts is None:
            facts = read_facts(home)
        if thread != home.main_thread() and not _direct_delivery(facts, thread, opener, wish.id):
            target = f"thread:{door(home, opener)}"
        if target is None:
            chats = reply_channels(facts, home)
            target = next((chats[s.letter] for s in reversed(wish.says) if s.letter in chats), None)
            if target is None:
                if not quiet:
                    print("not delivered: no reply channel for the wish")
                return
    return target


def _cost(home, facts, data, found) -> None:
    """What the wish cost, counted from the engines' records, kept on the delivering result.
    A meter never holds a delivery: a failure to count leaves the result without a cost."""
    from . import cost
    try:
        counted = cost.wish_cost(home, facts, data["wish"], found=found)
    except Exception as exc:  # noqa: BLE001
        print(f"wish: cost not counted: {exc}", file=sys.stderr)
        return
    # A wish worked only in the home thread has no rooms of its own to count: no line, not a zero.
    if counted is not None and counted["threads"]:
        data["cost"] = cost.stored(counted)


def _tell_closed(home, args, wish, thread) -> None:
    from .port import write_send
    from .verbs_loom import _room

    if target := _delivery_target(home, wish, thread):
        room = _room(args.room)
        line = " ".join(wish.line.split())
        write_send(room, to=target, sender=strand_of_room(room), receipt=True,
                   body=f"I closed &{wish.id} ({line}) because it was done. Say if it needs more work.")


def _in_chat(home, ref: str, chat: str) -> bool:
    """``ref`` names a letter the person sees in ``chat``: one sent there, or one they wrote from it."""
    from .project import reply_channels
    facts = read_facts(home)
    ident = ref.strip()
    names = {ident, ident.removeprefix("letter:"), f"letter:{ident.removeprefix('letter:')}"}
    for fact in facts:
        if fact.kind == "letter" and str(fact.data.get("id") or fact.id) in names and fact.data.get("to") == chat:
            return True
    chats = reply_channels(facts, home)
    return any(chats.get(name) == chat for name in names)


def _tell_delivered(home, args, wish, result, thread, delivery_id=None) -> None:
    from .home import is_channel
    from .port import write_send
    from .verbs_loom import _room

    target = _delivery_target(home, wish, thread)
    if target is None:
        return
    channel = is_channel(target)
    if channel and result.get("kind") == "letter" and _in_chat(home, result["ref"], target):
        # The result is a letter already in this person's chat: a receipt would only repeat it, in the
        # ledger's words. The wish.result fact and the board record the delivery.
        print("delivered: the result is a letter in the person's chat; no receipt sent there", file=sys.stderr)
        return
    room = _room(args.room)
    ref = result['ref']
    if channel and ref.startswith("/"):
        # A person reads the path where they keep the file: ~/Documents/…, not the home's full path.
        home_dir = str(Path.home())
        ref = "~" + ref[len(home_dir):] if ref.startswith(home_dir + "/") else ref
    body = f"delivered &{wish.id}: {wish.line}\n{result['line']}: {ref}\n"
    from .needs import delivery_line
    rows = delivery_line(wish, [wish.needs[n] for n in result.get("not_yet") or () if n in wish.needs])
    if rows:
        body += rows + "\n"
    if result.get("cost"):
        from .cost import line
        body += line(result["cost"]) + "\n"
    for said in (result.get("verified"), result.get("word"), result.get("weakened")):
        # In a chat, the check that only restates the path above ("<path> is on this machine")
        # is the ledger's, not the person's: it stays on the wish.result fact.
        # The bare label ("letter:… on the body's word, unverified") is the ledger's provenance, and says
        # nothing a person can use; a check that found something ("… did not answer") still goes.
        from .verify import WORD
        if channel and said == f"{result.get('kind')}:{result['ref']} {WORD}":
            continue
        if said and not (channel and said == result.get("verified") and said.startswith(result['ref'] + " ")):
            body += said + "\n"
    attach = None
    if result.get("kind") == "host":
        body += f"file: {result['name']} · {_size(result['size'])} · sha256 {result['sha256']}\n"
        attach = f"{result['sha256']} {result['name']}"
    if channel:
        body += "Reply ok to accept, or say what is off.\n"
    write_send(room, to=target, sender=strand_of_room(room), body=body, receipt=True, notification=("delivery", wish.id), delivery_receipt=delivery_id,
               **({"attach": attach} if channel and attach else {}))
    if wish.sender == "person" and not channel:
        print(f"delivered to {target.removeprefix('thread:')}, not to the person: "
              "the opener did not grant delivery", file=sys.stderr)


def _rest_line(args, data) -> None:
    """A long park is where reincarnating is a judgement due: say the stakes once, on stderr.
    Past the mark, a census of the scroll goes above it and the question is what would die."""
    from .reincarnate import MARK, census, contexts, long_wait, rest_line
    wait = data.get("wait") or {}
    condition = str(wait.get("on") or wait.get("condition") or "") if isinstance(wait, dict) else str(wait)
    if not long_wait(condition):
        return
    from .jack import _set_state, _state
    from .verbs_loom import _room
    said, context = "", 0
    try:
        room = _room(args.room)
        state = _state(room)
        # The park has no hook stdin; the jack kept the scroll's path. Its context is 0
        # before a gen's first stop, and stale after a long turn, so read the scroll here.
        path = state.get("transcript") or ""
        context = (contexts(json.dumps({"transcript_path": path}), 0)[1] if path else 0) \
            or int(state.get("context") or 0)
        if context >= MARK:
            from .project import sender_threads
            facts = read_facts(home_of_room(room))
            thread = sender_threads(facts).get(strand_of_room(room)) or ""
            said, kept = census(room, thread, state, facts)
            _set_state(room, scroll=kept)
    except Exception:  # noqa: BLE001 - the size is a courtesy; the park is already written
        pass
    print(rest_line(condition, context, said), file=sys.stderr)


def _say(lines) -> None:
    """A verb's side effects, on stderr: stdout stays the id."""
    for line in lines:
        if line:
            print(line, file=sys.stderr)


def _wakes(home, facts, by: str, data: dict) -> str:
    """Which thread a park's notice wakes, and on what (waits.parker)."""
    from .waits import parker
    wait = data.get("wait") or {}
    on, until = wait.get("on"), wait.get("until")
    thread = parker(home, facts, wishes(facts)[data["wish"]], dict(data, writer=by))
    if on and on.startswith("cond:"):
        when = f"on each firing of {on}, until it is re-read" + (f" or {until}" if until else "")
    else:
        when = (f"when {on} resolves" + (f", or at {until} if it has not" if until else "")) if on else \
            (f"at {until} to re-judge it" if until else "")
    return f"parked: wakes thread:{thread} {when}".rstrip() if when else "parked: nothing wakes it; re-read it yourself"


def _related(home, line, facts, thread) -> None:
    """Advice beside a new wish: the closest threads, on stderr; stdout stays the id."""
    from .recall import related_line
    said = related_line(home, line, facts=facts, exclude={thread})
    if said:
        print(said, file=sys.stderr)


def _recall(argv: list[str]) -> int:
    """``recall "<words>"``: the closest topic pages with their heads, then the closest threads."""
    from .recall import recall_text
    parser = Parser(verb="recall", prog="python -m brr.loom.runtime recall")
    parser.add_argument("words", nargs="+")
    parser.add_argument("--room")
    parser.add_argument("--home")
    args = parser.parse_args(argv)
    try:
        home = _context(args)[0]
        sys.stdout.write(recall_text(home, " ".join(args.words), facts=read_facts(home)))
    except (OSError, ValueError) as exc:
        return refuse("recall", exc)
    return 0


def _wait(home, facts, ident, condition, until, default=None, *, thread=None, writer=None):
    """A park's ``wait``: its condition with the repo filled in, its deadline and its turn."""
    from datetime import datetime, timezone
    from . import waits
    from .config import load_config
    now = datetime.now(timezone.utc)
    found = wishes(facts)
    if condition is not None:
        condition = waits.canonical(condition, now, repo=lambda number: _repo(facts, number),
                                    scope=thread or found[ident].thread)
        for leaf in waits.leaves(condition):
            if leaf.startswith("wish:") and leaf[5:] not in found:
                raise ValueError(f"--wait {condition}: no wish {leaf[5:]}")
    wait = waits.park(found[ident], condition, until, now, found=found, default=default,
                      turn=float(load_config(home.root).turn or 0), owner=thread or writer)
    wait["thread"] = thread or found[ident].thread
    return wait


def _guard_long_park(home, facts, ident, park, reading, thread, by):
    """Remind about available fuel; refuse only overnight, ahead-of-pace parks."""
    from datetime import datetime, timezone
    from . import usage, waits
    from .config import load_config
    current = wishes(facts)[ident]
    on = park.get("on", "")
    if (not by.startswith("strand:") or current.thread != thread
            or current.state != "granting" or not on.startswith("at:")):
        return
    hours = (waits._instant(on[3:]) - datetime.now(timezone.utc)).total_seconds() / 3600
    if hours <= 4:
        return
    shell = os.environ.get("BRNRD_BODY_SHELL")
    if not shell:
        return
    value = usage.reading(home, shell)
    week = next((w for w in (value or {}).get("windows", []) if w.get("name") == "week"), None)
    floor = load_config(home.root).hold_floor_pct
    if week is None or week["left_pct"] <= floor:
        return
    pace = usage.week_pace(week)
    days = week["left_pct"] / 100 * 7
    reminder = (f"this wait idles {hours:.1f} h with {days:.1f} days of fuel in hand; "
                + f"the wish's grant: {current.line}")
    if (hours > 8 and pace is not None and pace[2] > 0
            and not (reading.startswith("idle:") and reading[5:].strip())):
        raise ValueError(reminder + '; say why with --read "idle: <why>" or shorten')
    park["reminder"] = reminder


def _repo(facts, number):
    """The repo a bare ``#N`` names: a pull request opened on this ledger, else the loom's own origin."""
    if number is not None:
        from .waits import pr_repo
        repos = {pr_repo(f.data) for f in facts if f.kind == "pr.opened"
                 and str(f.data.get("number")) == str(number)} - {None}
        if len(repos) == 1:
            return repos.pop()
    from .receipts import source_root
    from .selfrepo import git
    from .update import slug
    root = source_root()
    if not (root / ".git").exists():
        return None
    url = git(root, "remote", "get-url", "origin", check=False).stdout.strip()
    return slug(url) if url else None


def _left_fact(args, facts, by):
    """The whole list of what is left on a wish, latest wins; ``same`` restates the last one."""
    if not by.startswith("strand:"):
        raise ValueError("--left: only the body working a wish says what is left on it")
    current = wishes(facts).get(args.id)
    if current is None:
        raise ValueError(f"no wish {args.id}")
    steps = [" ".join(step.split()) for step in args.left]
    if any(not step for step in steps):
        raise ValueError("--left: a step is empty")
    if steps == ["none"] and args.deliver and args.result:
        steps = []
    elif steps == ["none"]:
        raise ValueError("--left none: nothing left is a delivery: --result <kind>:<ref> --line … --deliver")
    data = {"wish": args.id, "steps": [] if steps == ["same"] else steps,
            "gen": _gen(facts, by.removeprefix("strand:"))}
    if steps == ["same"]:
        if current.left is None:
            raise ValueError(f"--left same: {args.id} has no left yet; write its steps")
        data["same"] = True
    return Fact(kind="wish.left", by=by, id="wish.left:" + mint(12), data=data)


def _record_left(home, facts, left):
    """Record the plan and list waiting rows that remain on the wish independently."""
    from .needs import row_line, uncited

    current = wishes(facts)[left.data["wish"]]
    steps = current.left["steps"] if left.data.get("same") else left.data["steps"]
    kept = uncited(current, steps)
    append(home, left)
    if kept:
        print(f"--left kept {len(kept)} waiting row(s) on {current.id}: "
              + " | ".join(row_line(row, 80) for row in kept))


def _person_dm(home, facts, person: str | None) -> str | None:
    """The person's direct channel an ask is mailed to, or None when there is none.

    The chat their latest letter came from, as a reply would go: the first entry
    in channels.toml is only the fallback. An ask that went there reached an old
    own bot for days while they wrote from the cloud one (11-03). The operator is
    the first person page with a channel, else whoever wrote last.
    """
    from .board import person_of
    from .connector import person_dm
    from .project import reply_channels
    try:
        name, instance, user = person_of(home, person)
        static = f"channel:{instance}/{user}"
    except LookupError:
        name, static = person, None
    channels = reply_channels(facts, home)
    for fact in sorted((f for f in facts if f.kind == "letter"), key=lambda f: f.at, reverse=True):
        sender = str(fact.data.get("from", ""))
        channel = channels.get(str(fact.data.get("id")))
        if (channel and sender.startswith("person:") and (name is None or sender == f"person:{name}")
                and person_dm(home, channel) == sender):
            return channel
    return static


def _mailed(facts, room, to, marker):
    """A letter to ``to`` whose body starts with ``marker`` left this room:
    still in its port, or in the ledger. One pass over the facts the ask
    already read; a letter that only quotes the marker further in is not it."""
    from .port import PortError, parse_frontmatter
    out = Path(room) / "port" / "out"
    for path in sorted(out.glob("*.md")) if out.is_dir() else ():
        try:
            sent = parse_frontmatter(path.read_text())
        except PortError:
            continue
        if sent.get("to") == to and sent["body"].startswith(marker):
            return True
    return any(f.kind == "letter" and (f.data or {}).get("to") == to
               and str((f.data or {}).get("body", "")).startswith(marker) for f in facts)


def _ask_in_chat(facts, room, to, ident):
    """A letter to ``to`` already links ask ``ident`` (``send --for`` filed it): the person has the question in
    their chat, so a restated ask (new choices, a new rec) rides on the wish alone and is not mailed again.
    Read from this room's port, then the ledger, like :func:`_mailed`."""
    from .port import PortError, parse_frontmatter
    out = Path(room) / "port" / "out"
    for path in sorted(out.glob("*.md")) if out.is_dir() else ():
        try:
            sent = parse_frontmatter(path.read_text())
        except PortError:
            continue
        if sent.get("to") == to and ident in str(sent.get("links") or "").split():
            return True
    from .raises import _links
    return any(f.kind == "letter" and (f.data or {}).get("to") == to and ident in _links(f.data or {})
               for f in facts)


def _ask_recipient(home, facts, main, thread, parent, head):
    """Apply the inbox opener's right to answer or forward an ask."""
    from .lifecycle import CLOSED

    opener = (main.get(thread) or {}).get("opened-by") or ""
    opener_thread = main.get(opener.removeprefix("thread:"))
    if ((head == "operator" or head.startswith("person:")) and thread != home.main_thread()
            and opener.startswith("thread:") and opener_thread is not None
            and opener_thread.get("status") not in CLOSED
            and not _direct_delivery(facts, thread, opener, parent)):
        from .spend import door
        head = f"thread:{door(home, opener)}"
    return head


def cmd_ask(args):
    """A resident asks a person: a wish from:resident under the wish it unblocks."""
    try:
        home, by, thread = _context(args)
        if thread is None:
            raise ValueError("ask: only a strand asks; run it inside a thread room")
        facts = read_facts(home)
        if args.rec is not None and not args.rec.strip():
            raise ValueError("ask: --rec is empty")
        # A retry of an ask that half-happened finishes it: the same open ask
        # (thread, parent, line) is reused, and mailed only if no mail for it left.
        same = next((w for w in wishes(facts).values() if w.open and w.sender == "resident"
                     and (w.thread, w.parent, w.line) == (thread, args.wish, args.what)), None)
        from .raises import alone, merge_of
        from .waits import answer_shape, when
        if args.default_at is not None and args.rec is None:
            raise ValueError("ask --default-at needs --rec: the default is what you recommend")
        presentation = _ask_presentation(args, same)
        from .raises import choices_of
        choices = choices_of(args.choice)
        shape = answer_shape(args.answered_by, datetime.now(timezone.utc)) if args.answered_by else "reply"
        if shape == "press" and len(choices) != 1:
            raise ValueError("ask --answered-by press: one button, named by what it does: give it one --choice")
        if shape not in ("reply", "press") and choices:
            raise ValueError(f"ask --answered-by {shape.partition(':')[0]}: the answer is not a reply, so no --choice")
        if args.default_at is not None:
            args.default_at = when(args.default_at, datetime.now(timezone.utc), "--default-at")
        if same is None:
            alone(args.what)
            # The rec rides on the ask itself: a wish.read would read as the person's answer.
            fact = wish_fact(facts, by=by, ident="new", line=args.what, thread=thread,
                             sender="resident", parent=args.wish, rec=args.rec, kind=args.kind)
            if presentation["ask_type"]:
                fact.data.update(presentation)
            fact.data["answered_by"] = answer_shape(args.answered_by, datetime.fromisoformat(fact.at))
            if args.answered_by is None and (
                    merges := merge_of(args.what, args.kind, lambda number: _repo(facts, number))):
                fact.data["merges"] = merges
                _say([f"the merge of {merges} answers it too, and wakes you"])
            if choices:
                fact.data["choices"] = choices
            if args.default_at is not None:
                fact.data.update(default_at=args.default_at, default=args.rec)
            from .lifecycle import reopen_for
            from .verbs_loom import _room
            # A body that settled its own thread and asks again holds open work there.
            from .lifecycle import effects
            reopened = reopen_for(_room(args.room), [fact])
            for opened in reopened:
                append(home, opened)
            _say(effects(home, [fact], reopened))
            append(home, fact)
            ident = fact.data["wish"]
        else:
            ident = same.id
            if args.answered_by is not None:
                proposed = answer_shape(args.answered_by, datetime.fromisoformat(same.born.replace("Z", "+00:00")))
                if proposed != same.answered_by:
                    raise ValueError(f"ask: {ident} already waits for {same.answered_by}")
            print(f"ask: reused {ident}, the open ask with this line for {args.wish}", file=sys.stderr)
        if same is not None:
            if presentation["ask_type"]:
                args.id = ident
                _retype_ask(home, facts, args, by, thread)
            rec = args.rec if not presentation["ask_type"] else None
            if ((rec is not None and same.rec != rec) or (args.kind is not None and same.kind != args.kind)
                    or (choices and choices != same.choices)):
                restated = wish_fact(facts, by=by, ident=ident, rec=rec, kind=args.kind)
                if choices:
                    restated.data["choices"] = choices
                append(home, restated)
            if args.default_at is not None:
                dated = wish_fact(facts, by=by, ident=ident)
                dated.data.update(default_at=args.default_at, default=args.rec)
                append(home, dated)
        # A thread that waits on another must wake it: a wish alone is mail to nobody.
        from .lifecycle import main_snapshot
        from .port import write_send
        from .verbs_loom import _room
        facts = read_facts(home)
        found = wishes(facts)
        main = main_snapshot(home)
        head = waits_on(found, main).get(ident, "")
        head = _ask_recipient(home, facts, main, thread, args.wish, head)
        ask = found[ident]
        details = (f"rec: {ask.rec}\n" if ask.rec else "")
        if ask.steps:
            details += "\n".join(f"{i}. {step}" for i, step in enumerate(ask.steps, 1)) + "\n"
        if ask.choices:
            details += "replies: " + " · ".join(ask.choices) + "\n"
        room = _room(args.room)
        marker = f"ask {ident} from thread:{thread}: "
        if head.startswith("thread:") and not _mailed(facts, room, head, marker):
            body = marker + args.what + "\n" + details
            # The &ref is the mail's parent: a thread letter cites what it answers.
            body += f"Answer &{ident}, or ask onward with: ask \"<what>\" --for {ident}\n"
            write_send(room, to=head, sender=strand_of_room(room), body=body)
            _say([f"mailed {head}: a body there wakes on it"])
        elif head == "operator" or head.startswith("person:"):
            # The &ref binds the person’s reply to this ask.
            to = _person_dm(home, facts, head.removeprefix("person:") if head != "operator" else None)
            if to is None:
                print(f"ask: their word moves {ident}. No person has a direct channel: "
                      "it is on the board only; raise it from the inbox", file=sys.stderr)
            elif not _mailed(facts, room, to, marker) and not _ask_in_chat(facts, room, to, ident):
                body = marker + args.what + "\n" + details
                body += f"Reply to this message to answer &{ident}.\n"
                binary = shape == "reply" and [choice.casefold() for choice in ask.choices] == ["yes", "no"]
                write_send(room, to=to, sender=strand_of_room(room), body=body,
                           notification=("yes_no" if binary else "question", ident))
                _say([f"sent to {to}: their reply answers {ident}"])
            else:
                _say([f"already sent to {to}: not sent again"])
        if args.default_at is not None:
            # The asking wish parks on the ask; at its deadline the body is woken with its own rec.
            data = {"wish": args.wish, "reading": f"waiting: ask {ident}: {args.what}", "by": "resident",
                    "wait": _wait(home, facts, args.wish, "wish:" + ident, args.default_at,
                                  default=args.rec, thread=thread, writer=by)}
            if thread is not None:
                data["thread"] = thread
            append(home, Fact(kind="wish.read", by=by, id="wish.read:" + mint(12), data=data))
        _declare(args, "ask")
        if args.kind is None and (same is None or not same.kind):
            print("ask: no --kind; its answer counts under (no kind) in asks --calibrate", file=sys.stderr)
        if same is None:
            _related(home, args.what, facts, thread)
        print(ident)
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        return refuse("ask", exc)


def _ask_arguments(parser):
    _ask_presentation_arguments(parser)
    parser.add_argument("--room")
    parser.add_argument("--home")
    parser.add_argument("what")
    parser.add_argument("--for", dest="wish", required=True, help="the wish this ask unblocks")
    parser.add_argument("--answered-by", metavar="SHAPE",
                        help="reply (default), press, merge:<owner/repo>#N, file:<self path>, or date:<when>")
    parser.add_argument("--rec", help="what you recommend; kept on the ask as its rec, apart from the answer")
    parser.add_argument("--choice", action="append", default=[], metavar="WORDS",
                        help="a short reply the person can send with one press (repeat, at most 4); with "
                             "--answered-by press, the one button's name (required). A restated ask keeps its "
                             "choices unless new ones are given; they are never cleared")
    parser.add_argument("--default-at", dest="default_at",
                        help="if nobody answers by then, you are woken to carry out your rec; "
                             "on asks already open: wish <ask> … --default-at <when>")
    from .trust import ASK_KINDS
    parser.add_argument("--kind", type=lambda kind: "molt" if kind == "reincarnate" else kind, choices=ASK_KINDS,
                        help="the act the ask is for: the row its answer counts in (asks --calibrate)")


def cmd_wishes(args):
    try:
        home, _by, _thread = _context(args, need_thread=False)
        buckets = {name: [] for name in ("in hand", "asks (yours)", "put off", "delivered", "heard", "done")}
        from .lifecycle import main_snapshot
        told = checkpointed_wishes(home)
        now = time.time()
        heads = waits_on(told, main_snapshot(home), now=now)
        if args.queues:
            from .queues import queues, render, render_idle
            found = queues(told, heads)
            print(render(found) + (render_idle(found) if args.all else ""), end="")
            return 0
        streamed = hasattr(told, "iter_rows")
        rows = told.iter_rows(args.thread) if streamed else sorted(
            told.values(), key=lambda w: (w.at, w.id), reverse=True)
        sortable = {name: [] for name in buckets}
        for w in rows:
            if (not streamed and args.thread and w.thread != args.thread) or (not args.all and not w.open):
                continue
            bucket = ("done" if not w.open else "asks (yours)" if w.sender == "resident" else
                      "delivered" if w.state == "delivered" else "heard" if w.state == "heard" else "in hand")
            if bucket == "asks (yours)" and w.deferred(now):
                bucket = "put off"
            line = wish_line(w, now=now) + (waits_word(heads[w.id]) if w.id in heads else "")
            sortable[bucket].append((w.at, w.id, line))
        for name, items in sortable.items():
            if items:
                items.sort(key=lambda item: (item[0], item[1]), reverse=True)
                print(name + "\n" + "\n".join(item[2] for item in items))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        return refuse("wishes", exc)


def add_wishes_parsers(subparsers):
    parser = subparsers.add_parser("wish")
    _wish_arguments(parser)
    parser.set_defaults(func=cmd_wish)
    parser = subparsers.add_parser("wishes")
    _arguments(parser)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--queues", action="store_true", help="mine in the person's order, theirs, Next build")
    parser.set_defaults(func=cmd_wishes)


def _body_key(room: Path) -> str:
    from .port import PortError, parse_boundary
    path = room / "port" / "in" / "boundary.md"
    if not path.is_file():
        raise ValueError("goal --confirm needs this body's boundary")
    try:
        parsed = parse_boundary(path.read_text())
    except PortError as exc:
        raise ValueError("goal --confirm needs this body's boundary") from exc
    if not parsed.strand or not parsed.gen:
        raise ValueError("goal --confirm needs this body's boundary")
    return f"{parsed.strand}:{parsed.gen}"


def _confirm_goal(args) -> None:
    if not args.confirm:
        raise ValueError("goal: --confirm records this body's confirm")
    if not args.why or not str(args.why).strip():
        from .cues import DEMAND
        raise ValueError(DEMAND)
    from .cues import confirm_goal
    from .verbs_loom import _room
    home, by, _thread = _context(args)
    confirm_goal(home, args.goal, by, _body_key(_room(args.room)), args.why, tried=args.tried)
    print(args.goal)


def _goal(argv: list[str]) -> int:
    parser = Parser(verb="goal", prog="brnrd runtime goal")
    _arguments(parser)
    parser.add_argument("goal", help="the active goal's file name under goals/")
    parser.add_argument("--confirm", action="store_true",
                        help="record that one goal's route only waits, for this body, with --why")
    parser.add_argument("--why", default=None,
                        help="what the route waits on and on whom")
    parser.add_argument("--tried", default=None,
                        help="the move you tried for this goal and what stopped it; the next wakes show it")
    args = parser.parse_args(argv)
    try:
        _confirm_goal(args)
    except ValueError as exc:
        return refuse("goal", exc)
    return 0


def _wish(argv):
    parser = Parser(verb="wish", prog="python -m brr.loom.runtime wish")
    _wish_arguments(parser)
    return cmd_wish(parser.parse_args(argv))


def _ask(argv):
    parser = Parser(verb="ask", prog="python -m brr.loom.runtime ask")
    _ask_arguments(parser)
    return cmd_ask(parser.parse_args(argv))


def _wishes(argv):
    parser = Parser(verb="wishes", prog="python -m brr.loom.runtime wishes")
    _arguments(parser)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--queues", action="store_true", help="mine in the person's order, theirs, Next build")
    return cmd_wishes(parser.parse_args(argv))
