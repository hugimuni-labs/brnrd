"""``python -m brr.loom.runtime <loom|send|molt|hold|jack|attention>``."""

from __future__ import annotations

import argparse
import gc
import json
import os
import sys
from pathlib import Path

from .home import Home, home_of_room, mint, resolve_home, strand_of_room
from .jack import run as run_jack
from .ledger import read_facts
from .raises import choices_of
from .loom import pending_bodies, run as run_loom
from .port import Missing, PortError, write_reincarnate, write_send
from .spend import parse_tokens
from .project import fold, is_notice
from .selfrepo import SelfError
from .refusals import Parser, refuse


def _room(arg: str | None) -> Path:
    raw = arg or os.environ.get("BRNRD_ROOM")
    if not raw:
        raise SystemExit("no --room and BRNRD_ROOM is unset")
    return Path(raw)


def _menu_hint(argv: list[str]) -> str:
    """The one body menu for a parser's --help, when the room names a home."""
    room = None
    for index, arg in enumerate(argv):
        if arg == "--room" and index + 1 < len(argv):
            room = Path(argv[index + 1])
        elif arg.startswith("--room="):
            room = Path(arg.partition("=")[2])
    if room is None and os.environ.get("BRNRD_ROOM"):
        room = Path(os.environ["BRNRD_ROOM"])
    if room is None:
        return ""
    try:
        from .adapters import menu_line
        return menu_line(home_of_room(room))
    except Exception:  # help must print without a home
        return ""


def _body_help(argv: list[str], what: str) -> str:
    """The --body help line; the menu line is read only when --help asks for it."""
    if "-h" not in argv and "--help" not in argv:
        return f"{what} (see: brnrd runtime body)"
    line = _menu_hint(argv)
    return f"{what} ({line})" if line else f"{what} (see: brnrd runtime body)"


def _loom(argv: list[str]) -> int:
    parser = Parser(verb="loom", prog="python -m brr.loom.runtime loom")
    parser.add_argument("--home")
    parser.add_argument("--install", default=None)
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--core", default="haiku")
    parser.add_argument("--tick", type=float, default=0.2)
    parser.add_argument("--breath", type=float, default=None,
                        help="seconds a quiet loop waits for news; default ten ticks")
    if argv[:1] == ["check"]:
        from .check import run
        return run(argv[1:])
    args = parser.parse_args(argv)
    args.home, _ = resolve_home(args.home)
    adapter = args.adapter
    core = args.core
    # The service argv carries no --adapter. The home's body is the choice.
    # An explicit --adapter keeps the old hand path (tests pass fake).
    if adapter is None:
        from .config import fold_config
        from .service import _require_body
        # A home an appending writer left with a key set twice loads once folded.
        fold_config(Path(args.home).expanduser().resolve())
        choice = _require_body(Path(args.home).expanduser().resolve())
        from .adapters import parse_body
        adapter, core = parse_body(choice)
    # The board rebuilds many short-lived containers over a long-lived ledger.
    # A larger young-generation budget cuts repeated scans of that live heap.
    thresholds = gc.get_threshold()
    if 0 < thresholds[0] < 7000:
        gc.set_threshold(7000, *thresholds[1:])
    try:
        run_loom(
            args.home, adapter=adapter, core=core, tick=args.tick,
            install=args.install, breath=args.breath,
        )
    finally:
        gc.set_threshold(*thresholds)
    return 0


def _attention(argv: list[str]) -> int:
    parser = Parser(verb="attention", prog="python -m brr.loom.runtime attention")
    parser.add_argument("--home")
    parser.add_argument("--room")
    parser.add_argument("--install", default=None)
    parser.add_argument("--note", metavar="LETTER_ID")
    parser.add_argument("--why")
    args = parser.parse_args(argv)
    from .home import home_for
    home = home_for(args.home, args.room)
    if args.install is not None:
        home = Home(home.root, install=args.install)
    if args.note:
        if not args.why or not args.why.strip():
            parser.error("--note requires --why")
        from brr.daemon2.facts import Fact
        from .ledger import append
        from .home import mint
        from .owners import letter_owners
        from .lifecycle import main_snapshot
        if args.note not in letter_owners(read_facts(home), main_snapshot(home)):
            parser.error("--note names no accepted letter")
        append(home, Fact(kind="note", by="person:operator", id="operator-note:" + mint(12),
                          data={"re": args.note, "why": args.why}))
    from .usage import fuel, shells
    for shell in shells(home):
        line = fuel(home, shell)
        if line:
            print(line)
    # No state of its own: the loom's notices that no body has settled yet.
    state = fold(read_facts(home))
    from datetime import datetime, timezone
    for strand, fact in pending_bodies(state.accepted).items():
        if fact.kind == "body.parked" and strand in {s for s, _g in state.holder.values()}:
            d = fact.data
            thread = next(t for t, (s, _g) in state.holder.items() if s == strand)
            until = datetime.fromtimestamp(d["until"], timezone.utc).isoformat()
            left = d.get("left_pct", 0)
            sys.stdout.write(f"parked · {thread} · {d['shell']} {d['window']} {left:g}% · until {until}\n")
    from .owners import letter_owners
    from .lifecycle import main_snapshot
    for ident, fate in letter_owners(read_facts(home), main_snapshot(home)).items():
        if fate.owner == 'operator' or (is_notice(fate.letter) and not fate.done):
            sys.stdout.write(f"{ident} · {fate.owner}:{fate.thread or '-'} · {fate.reason}\n")
    return 0


class _Wish(argparse.Action):
    """``--wish`` opens a group; ``--says``, ``--ref``, ``--answered``, ``--need`` and ``--no-need`` after it bind to it.

    A ``--ref`` before any ``--wish`` stays the clean letter's ref.
    """

    def __call__(self, parser, namespace, value, option=None):
        if namespace.wish is None:
            namespace.wish = []
        groups = namespace.wish
        if self.dest == "wish":
            groups.append({"value": value, "says": [], "refs": [], "needs": [], "answered": False, "no_need": False, "not_yet": None})
        elif self.dest == "ref" and not groups:
            namespace.ref = (namespace.ref or []) + [value]
        elif not groups:
            parser.error(f"{option} binds to the --wish before it")
        elif self.dest in ("answered", "no_need"):
            groups[-1][self.dest] = True
        elif self.dest == "not_yet":
            groups[-1]["not_yet"] = value
        else:
            groups[-1][self.dest + ("" if self.dest == "says" else "s")].append(value)


def _send(argv: list[str]) -> int:
    parser = Parser(verb="send", prog="python -m brr.loom.runtime send")
    parser.add_argument("--room")
    parser.add_argument("--to")
    parser.add_argument("--on", help="open a new thread on the named computer")
    parser.add_argument("--re")
    parser.add_argument("--forward", action="store_true",
                        help="move the --re letter to --to; the body stays the original")
    parser.add_argument("--off-topic", action="store_true",
                        help="send the --re letter back to the inbox; no --to")
    parser.add_argument("--note")
    parser.add_argument("--ack", action="store_true",
                        help="acknowledge a person letter with explicit wish stamps, leaving unresolved asks open")
    parser.add_argument("--wish", "--answer", dest="wish", action=_Wish, default=None,
                        help='w-id or new:"<line>"; --answer is the explicit verdict on an ask')
    parser.add_argument("--says", action=_Wish, help='"quote" or <letter id>:"quote"; never refused')
    parser.add_argument("--answered", action=_Wish, nargs=0, help="this send's words are the receipt")
    parser.add_argument("--need", action=_Wish,
                        help='after --wish: a requirement the --re letter sets, "<words>", or 7:"<new words>" '
                             "to replace row 7; repeat for each")
    parser.add_argument("--no-need", dest="no_need", action=_Wish, nargs=0,
                        help="after --wish: the --re letter asks nothing new of this wish")
    parser.add_argument("--not-yet", dest="not_yet", metavar="N,N", action=_Wish,
                        help="after --wish ... --answered: the waiting rows this delivery leaves")
    parser.add_argument("--without", metavar="N,N",
                        help="a forwarded letter's child wish leaves these parent rows out, recorded")
    parser.add_argument("--chatter", action="store_true", help="cites the --re letter as no wish; use for a first reply, "
                             "including a conversational question, when the letter requests no work")
    parser.add_argument("--not-answer", dest="not_answer", action="append", default=[], metavar="ASK",
                        help="an open ask the --re letter's thread carried that this person letter does not answer; 'all' skips asks needing an explicit verdict")
    parser.add_argument("--correction", metavar="PATH", help="the --re letter changes this page, scar or README")
    parser.add_argument("--silent", metavar="KIND", help="joke, test or mistake: one word or a --note")
    parser.add_argument("--hold", metavar="WHY", help="out-of-pattern or sender-mismatch: this send is the check")
    parser.add_argument("--for", dest="ask_for", metavar="W-ID",
                        help="a question to a person files an ask under this wish")
    parser.add_argument("--choice", action="append", default=[], metavar="WORDS",
                        help="with --for: a short reply the person can send with one press; repeat for each")
    parser.add_argument("--chatter-of", dest="chatter_of", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--reopen", metavar="TEXT")
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM:SSZ, +<n>m, +<n>h, or +<n>d")
    parser.add_argument("--body", dest="body_choice", metavar="SHELL[/CORE][@TANK]",
                        help=_body_help(argv, "the new thread's body"))
    parser.add_argument("--spend", action="store_true",
                        help="when there is a choice, open on the first eligible engine in spend order")
    parser.add_argument("--may-deliver", action="store_true",
                        help="allow a new thread to deliver its opening wishes to the person")
    parser.add_argument("--repo", action="append", default=[])
    parser.add_argument("--budget", metavar="TOKENS",
                        help="weighted tokens, e.g. 2m: a new thread's allocation, or the opener's "
                             "new total for the thread (sets it, lower or higher)")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--kind", default=None)
    parser.add_argument("--ref", action=_Wish, default=None, help="after --wish: kind:ref; before: a clean ref")
    parser.add_argument("--attach", metavar="PATH",
                        help="a letter to a channel carries this file: a picture as a photo, else a document. HTML previews are static")
    parser.add_argument("--page", metavar="PATH",
                        help="publish self-contained HTML and include its link. Anyone with the link can open it")
    parser.add_argument("body", nargs="?")
    # --chatter=<id>,… names the letters; a bare --chatter never eats the body after it.
    args = parser.parse_args([part for arg in argv for part in (
        ["--chatter-of", arg.partition("=")[2]] if arg.startswith("--chatter=") else [arg])])
    chatter = (None if args.chatter_of is None and not args.chatter
               else [i for i in (args.chatter_of or "").split(",") if i.strip()])
    branches = [(b, v) for b, v in (("correction", args.correction), ("silent", args.silent),
                                     ("held", args.hold)) if v is not None]
    echo: list[str] = []
    published = None
    room = _room(args.room)
    try:
        if args.on is not None and (args.forward or args.off_topic or args.reopen is not None
                                    or args.ack or args.note is not None or args.attach or args.page):
            raise PortError("send: --on is only for opening a new thread with its first assignment")
        if args.re and args.re.startswith("draft:"):
            if args.note is None or any(arg not in {"re", "note", "room", "to"} and value
                                        for arg, value in vars(args).items()) or args.to:
                raise PortError("send: a draft accepts only --re draft:<id> --note")
            from .drafts import comment
            from .home import home_of_room
            sys.stdout.write(comment(home_of_room(room), strand_of_room(room), args.re, args.note) + "\n")
            return 0
        if args.forward or args.off_topic:
            if args.forward and args.off_topic:
                raise PortError("send: one move: --forward or --off-topic")
            if not args.re:
                raise PortError("send: --re names the letter a move sends on")
            if args.off_topic and args.to:
                raise PortError("send: --off-topic has no --to; the inbox is the destination")
            if args.forward and not args.to:
                raise PortError("send: --forward needs --to thread:<id>")
            if _move_extras(args):
                raise PortError("send: a move sends the letter as it is; drop the body and the other flags")
            from .intake import forward, off_topic
            sender = strand_of_room(room)
            moved = (off_topic(room, sender, args.re) if args.off_topic
                     else forward(room, sender, args.re, args.to))
            sys.stdout.write(moved + "\n")
            return 0
        if not args.to:
            raise PortError("send: --to is required")
        if len(branches) > 1:
            raise PortError("send: one branch per letter: --correction, --silent or --hold")
        if args.at is not None and args.reopen is not None:
            raise PortError("send: --at cannot be used with --reopen")
        if args.spend and args.body_choice is not None:
            raise PortError("send: --spend and --body are exclusive")
        if args.reopen is not None:
            from .home import thread_of
            from .lifecycle import land_status
            if (args.body is not None or args.note is not None or args.body_choice is not None
                    or args.repo or args.spend or args.may_deliver):
                raise PortError("send: --reopen supplies the letter text; drop the body, --note, --spend and --may-deliver")
            land_status(room, thread_of(args.to), "open", f"reopen {thread_of(args.to)}")
        if args.ack and (args.attach or args.page or args.reopen):
            raise PortError("send --ack: an acknowledgment carries only text and wish stamps")
        attach = None
        if args.attach is not None:
            from .home import home_of_room, is_channel
            if not is_channel(args.to) or args.note is not None:
                raise PortError("send --attach: a file goes only on a letter to a channel")
            from .verbs_wishes import store_host_file
            stored = store_host_file(home_of_room(room), args.attach)
            attach = f"{stored['sha256']} {stored['name']}"
        body = args.reopen if args.reopen is not None else args.body or ""
        page = None
        published = None
        if args.page is not None:
            if args.note is not None:
                raise PortError("send: --page is a letter, not a --note")
            # an ambiguous round is refused before the page is published: a version is permanent
            from .port import round_refusal
            round_refusal(room, to=args.to, re=args.re, named=bool(args.wish), chatter=chatter is not None,
                          triage=bool(branches))
            from .home import home_of_room, is_channel
            from .pages import publish_file
            published = publish_file(home_of_room(room), room, args.page)
            if published.problem and not published.url:
                raise PortError(published.problem)
            if is_channel(args.to):
                body = f"{body}\n{published.url}".strip()
            page = (published.url, published.name)
        letter_id = write_send(
            room, to=args.to, sender=strand_of_room(room), body=body, on=args.on,
            re=args.re, note=args.note, clean=args.clean, kind=args.kind,
            refs=tuple(args.ref or ()), body_choice=args.body_choice, spend=args.spend,
            repo_sources=args.repo, at=args.at, may_deliver=args.may_deliver,
            wish=args.wish, budget=None if args.budget is None else parse_tokens(args.budget),
            chatter=chatter, ask_for=args.ask_for, choices=choices_of(args.choice, args.ask_for), triage=branches[0] if branches else None,
            echo=echo, reopen=args.reopen is not None, attach=attach, page=page,
            without=args.without, not_answer=args.not_answer, ack=args.ack,
        )
    except Missing as exc:
        return refuse("send", f"{exc}{corrected_send(room, args, argv, exc)}")
    except (PortError, SelfError, ValueError, OSError) as exc:
        return refuse("send", f"{exc}{_ready_reply(room, args, argv, exc, branches, chatter)}")
    sys.stdout.write(letter_id + "\n")
    # stdout stays the letter id; the graph this send wrote goes beside it.
    sys.stderr.write("".join(line + "\n" for line in echo))
    if published is not None and published.url:
        sys.stderr.write(published.url + "\n")
        if published.note:
            sys.stderr.write(published.note + "\n")
    return 0


def ready_mark(room: Path, letter: str) -> str:
    """The final mark a reply to ``letter`` carries, when that mark would be granted; else "".

    Only for a reply: the letter cited is the letter answered, so naming it takes no judgement
    (qfbik). A merge, a publish or a delivery names its letter by the body's own judgement."""
    from .grants import judge
    what = f"reply on {letter}"
    try:
        granted = judge(room, what, letter).granted
    except Exception:  # noqa: BLE001 - a hint never costs the refusal it rides on
        return ""
    return f'BRNRD_SAY="final · {what} · {letter}"' if granted else ""


def _first_choice(add: str) -> str:
    """The flags an item adds when copied as is: its text before any alternative or aside."""
    for stop in (" | ", " ("):
        add = add.split(stop, 1)[0]
    return add.strip()


def corrected_send(room: Path, args, argv: list[str], exc) -> str:
    """The whole send with every missing flag in place, and its mark when the door wanted one.

    A ``--need`` goes right after the ``--wish`` it binds to; the rest go at the end. A placeholder
    (``<w-id>``) stays where only judgement can fill it. Printed, never run."""
    import shlex
    words, prefix, tail, granted = list(argv), "", [], False
    for _why, add, after in exc.items:
        if add.startswith("BRNRD_SAY="):
            answered = exc.re or args.re
            prefix = ready_mark(room, answered) if answered and args.note is None else ""
            granted = bool(prefix)
            prefix = prefix or _first_choice(add).removesuffix(" before the command")
            continue
        try:
            tokens = shlex.split(_first_choice(add))
        except ValueError:
            tokens = _first_choice(add).split()
        at = next((i + 2 for i in range(len(words) - 1)
                   if after is not None and words[i] == "--wish" and words[i + 1] == after), None)
        at = at if at is not None else next((i + 1 for i, w in enumerate(words)
                                             if after is not None and w == f"--wish={after}"), None)
        if at is None:
            tail += tokens
        else:
            words[at:at] = tokens
    delimiter = words.index("--") if "--" in words else len(words)
    words[delimiter:delimiter] = tail
    line = shlex.join(["brnrd", "runtime", "send", *words])
    if granted and len(exc.items) == 1:
        return "\n  ready, the same send with its mark: " + f"{prefix} {line}"
    return "\n  the whole send, every flag in place (fill each <…>):\n  " + (f"{prefix} {line}" if prefix else line)


def _ready_reply(room: Path, args, argv: list[str], exc: object, branches: list, chatter) -> str:
    """A reply to a person refused at the door for its mark: the same send, marked. Printed, never run."""
    from .home import is_channel
    if ("refused at the door" not in str(exc) or not args.re or args.note is not None
            or not is_channel(args.to or "")):
        return ""
    mark = ready_mark(room, args.re)
    if not mark:
        return ""
    import shlex
    line = f"{mark} {shlex.join(['brnrd', 'runtime', 'send', *argv])}"
    if not (args.wish or chatter is not None or branches):
        from .dispositions import disposed, is_person
        facts = read_facts(home_of_room(room))
        letter = next((f for f in facts if f.kind == "letter" and f.data.get("id") == args.re), None)
        if letter is not None and is_person(letter) and args.re not in disposed(facts, room):
            return ("\n  marked, it still needs a disposition (--wish <w-id>|new:\"<line>\", or --chatter): "
                    + line)
    return "\n  ready, the same send with its mark: " + line


def _move_extras(args) -> bool:
    """A forward or a return carries the letter that already exists."""
    return bool(args.ack or args.body or args.note or args.wish or args.without or args.chatter or args.chatter_of
                or args.correction or args.silent or args.hold or args.ask_for
                or args.reopen or args.at or args.body_choice or args.spend
                or args.may_deliver or args.repo or args.budget or args.clean
                or args.kind or args.ref or args.attach or args.page)


def _molt(argv: list[str]) -> int:
    """End the context with a carry, accepting the legacy why and fresh start."""
    parser = Parser(verb="molt", prog="brnrd runtime molt")
    parser.add_argument("--room")
    handover = parser.add_mutually_exclusive_group(required=True)
    handover.add_argument("--carry", type=Path, metavar="FILE")
    handover.add_argument("--why", help="leave a text note instead of a carry file")
    parser.add_argument("--fresh", action="store_true", help="start from main (requires --why)")
    parser.add_argument("--cites", metavar="LETTER_ID", help="the letter on this thread it answers: its receipt")
    parser.add_argument("--body", metavar="SHELL[/CORE][@TANK]",
                        help=_body_help(argv, "the body the next context runs on"))
    parser.add_argument("--reason", metavar="WHY", help="why that body (with --body); the board shows it")
    parser.add_argument("--stay", action="store_true", help="continue on --body after the successor rests")
    from .friction import SINKS
    parser.add_argument("--friction", metavar="LINE", help="what cost this gen most, recorded as brnrd runtime friction")
    parser.add_argument("--sink", choices=SINKS, help="where the friction went (with --friction)")
    parser.add_argument("--at", help="the path in the self that carries it (with --friction)")
    args = parser.parse_args(argv)
    try:
        room = _room(args.room)
        if (args.sink or args.at) and not args.friction:
            raise PortError("--sink and --at describe a --friction")
        friction = ({"line": args.friction, "sink": args.sink, "at": args.at}
                    if args.friction is not None else None)
        fresh = args.fresh
        carry = None
        if args.carry is not None:
            if fresh:
                raise PortError("--fresh requires --why")
            carry = args.carry.read_bytes().decode("utf-8")
            if not carry.strip():
                raise PortError("--carry file is empty")
            why = "Carried across the molt."
        else:
            why = args.why
            if not fresh:
                sys.stderr.write(_stakes(room))
        fact_id = write_reincarnate(room, why, fresh=fresh, carry=carry, cites=args.cites, friction=friction,
                                    body=args.body, reason=args.reason, stay=args.stay)
    except (PortError, SelfError, ValueError, OSError) as exc:
        return refuse("molt", exc)
    if not fresh:
        from .reincarnate import wake_preview
        sys.stderr.write(wake_preview(room, why, carry, args.carry))
    if args.body and not args.stay:
        sys.stderr.write("This body is for the next session. The seat pin and standing continuation still apply on later wakes.\n")
    sys.stdout.write(fact_id + "\n")
    return 0


def body_lines(home, facts, strand: str | None) -> list[str]:
    """This seat's body and how it was chosen, every body it can run, and their fuel."""
    from .adapters import body_label, menu_line
    from .ledger import kind_facts
    from .seatmodel import seat
    from .usage import fuels
    leases = [f for f in kind_facts(facts, "lease") if f.data.get("shell")]
    mine = next((f for f in reversed(leases) if strand and f.data.get("strand") == strand), None)
    models = {(f.data.get("strand"), f.data.get("gen")): f for f in kind_facts(facts, "seat.model")}
    lines = []
    shell = ""
    if mine is not None:
        shell = mine.data["shell"]
        said = seat(models, leases, strand, mine)
        words = [body_label(shell, mine.data.get("core") or "")]
        words += [said[k] for k in ("model", "chosen") if said.get(k)]
        if said.get("model_was"):
            words.append(f"was {said['model_was']}")
        lines.append("now: " + " · ".join(words))
    can_run = menu_line(home, facts=facts)
    if can_run:
        lines.append(can_run)
    fuel = fuels(home, shell, facts)
    if fuel:
        lines.append(fuel)
    lines.append('to switch: brnrd runtime molt --carry <file> --body <shell[/core][@tank]> --reason "<why>"')
    return lines


def _body(argv: list[str]) -> int:
    parser = Parser(verb="body", prog="brnrd runtime body")
    parser.add_argument("--room")
    args = parser.parse_args(argv)
    try:
        room = _room(args.room)
        home = home_of_room(room)
        from .ledger import shared_reader
        lines = body_lines(home, shared_reader(home).now(home), strand_of_room(room))
    except (PortError, ValueError, OSError) as exc:
        return refuse("body", exc)
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


def _stakes(room) -> str:
    """What the next context starts from, said once more before the seat goes."""
    from .jack import _state
    from .ledger import read_facts
    from .project import sender_threads
    from .reincarnate import STAKES, readme_facts
    try:
        facts = read_facts(home_of_room(room))
        thread = sender_threads(facts).get(strand_of_room(room)) or ""
        said = readme_facts(room, thread, facts, _state(room).get("readme_base") or "") if thread else ""
    except Exception:  # noqa: BLE001 - facts inform the reincarnation; they never block it
        said = ""
    return f"{STAKES}\n" + (f"{said}\n" if said else "")


#: Words that name no particular thing: a why made only of these is a bare hold.
_GENERIC = set("""a an the it its this that my our of on in for to and or but with is are be still
just some all everything nothing stuff things context warm cache cached live work working busy
ongoing progress current state needed need needs mid way midway mid-way hold holding keep keeping
going reasoning thread here now yet more later continue continuing wip tbd n/a na none""".split())


def bare(why: str) -> bool:
    """A hold's why that names nothing that would die: fewer than three words of substance."""
    words = [w.strip(".,;:!?()'\"`").lower() for w in why.split()]
    return sum(1 for w in words if w and w not in _GENERIC and len(w) > 1) < 3


def _rest(argv: list[str]) -> int:
    from .jack import _boundary_text, _set_state
    from .port import parse_boundary

    parser = Parser(verb="rest", prog="python -m brr.loom.runtime rest")
    parser.add_argument("--room")
    parser.add_argument("--why", required=True)
    args = parser.parse_args(argv)
    why = " ".join(args.why.split())
    if bare(why):
        return refuse("rest", "rest: name why the runnable work can wait; a generic why is no reason.")
    try:
        room = _room(args.room)
        boundary = parse_boundary(_boundary_text(room))
        if not boundary.gen or boundary.strand != strand_of_room(room):
            return refuse("rest", "rest: no active boundary for this room")
        _set_state(room, rest_pending={"gen": boundary.gen, "why": why, "id": "rest.why:" + mint(12)})
    except (PortError, OSError, ValueError) as exc:
        return refuse("rest", str(exc))
    print(f"resting because {why}")
    return 0


def _hold(argv: list[str]) -> int:
    """``hold``: keep the seat past the context mark, naming what would die if it went.
    A bare why is refused; the hold is a fact, so the whys can be read back later."""
    from .jack import _HEADER_LINE, _boundary_text, _set_state, _state
    from .ledger import append
    from .reincarnate import contexts
    from brr.daemon2.facts import Fact
    parser = Parser(verb="hold", prog="python -m brr.loom.runtime hold")
    parser.add_argument("--room")
    parser.add_argument("--why", required=True)
    args = parser.parse_args(argv)
    why = " ".join(args.why.split())
    if bare(why):
        return refuse("hold", "hold: name what would die, by name (a decision mid-way, a person's "
                              "conversation, a reasoning not yet written); a generic why is no hold. "
                              "If nothing would, molt --carry <file>.")
    try:
        room = _room(args.room)
        state = _state(room)
        path = state.get("transcript") or ""
        context = (contexts(json.dumps({"transcript_path": path}), 0)[1] if path else 0) \
            or int(state.get("context") or 0)
        header = _HEADER_LINE.search(_boundary_text(room))
        strand = strand_of_room(room)
        fact = Fact(kind="hold", by=f"strand:{strand}", id="hold:" + mint(12),
                    data={"strand": strand, "gen": int(header.group(2)) if header else None,
                          "why": why, "context": context})
        append(home_of_room(room), fact)
        # The mark's ask stays quiet until the context grows past this hold.
        _set_state(room, mark_at=context)
    except (PortError, SelfError, ValueError, OSError) as exc:
        return refuse("hold", exc)
    sys.stdout.write(fact.id + "\n")
    return 0


def _block(argv: list[str]) -> int:
    """``block``: a person's "no molt until this is resolved", set by a body from their
    letter. With no flags, the standing blocks. ``--lift`` is the operator's alone."""
    from .blocks import TELL, describe, how, lift_block, set_block, standing
    from .ledger import read_facts
    from .lifecycle import own_thread
    parser = Parser(verb="block", prog="brnrd runtime block")
    parser.add_argument("--room")
    parser.add_argument("--home")
    parser.add_argument("--cites", metavar="LETTER_ID", help="the person's letter that asks for the block")
    parser.add_argument("--until", metavar="ID", help="the ask or wish they must resolve first")
    parser.add_argument("--lift", metavar="BLOCK_ID", help="operator only, outside a room")
    args = parser.parse_args(argv)
    try:
        in_room = bool(args.room or os.environ.get("BRNRD_ROOM"))
        if in_room and args.home:
            raise PortError("block: --home is not allowed inside a strand room")
        room = _room(args.room) if in_room else None
        home = home_of_room(room) if in_room else Home(resolve_home(args.home)[0])
        if args.lift:
            if args.cites or args.until:
                raise PortError("block: --lift goes alone")
            if in_room:
                raise PortError(
                    "block: --lift is not a body's to run. It is the person's, at their own terminal; "
                    "`block` with no flags lists what else lifts each one.")
            ident = lift_block(home, args.lift).id
        elif args.cites or args.until:
            if not (args.cites and args.until):
                raise PortError("block: --cites and --until go together")
            if not in_room:
                raise PortError("block: --cites and --until are set from the thread's room")
            ident = set_block(home, strand=strand_of_room(room), thread=own_thread(room),
                              letter=args.cites, until=args.until).id
            block = next((b for b in standing(read_facts(home)) if b.id == ident), None)
            if block is not None:
                # The id alone is stdout; the words for the person go beside it.
                sys.stderr.write(f"{how(read_facts(home), block)}\n{TELL}\n")
        else:
            facts = read_facts(home)
            ident = "\n".join(f"{describe(facts, b)}\n  {how(facts, b)}"
                              for b in standing(facts)) or "no standing blocks"
    except (PortError, SelfError, ValueError, OSError) as exc:
        return refuse("block", exc)
    sys.stdout.write(ident + "\n")
    return 0


def _settle(argv: list[str]) -> int:
    from .lifecycle import settle
    parser = Parser(verb="settle", prog="python -m brr.loom.runtime settle")
    parser.add_argument("thread")
    parser.add_argument("--room")
    parser.add_argument("--why", required=True)
    parser.add_argument("--retire", action="store_true")
    parser.add_argument("--hand-to")
    parser.add_argument("--word", metavar="LETTER_ID")
    parser.add_argument("--cites", metavar="LETTER_ID", help="the letter on this thread it answers: its receipt")
    args = parser.parse_args(argv)
    try:
        room = _room(args.room)
        settle(room, args.thread, args.why, args.retire, args.hand_to, args.word, args.cites)
    except (PortError, SelfError, ValueError, OSError) as exc:
        return refuse("settle", exc)
    from .jack import declare
    declare(room, "settle")
    return 0


def _jack(argv: list[str]) -> int:
    parser = Parser(verb="jack", prog="python -m brr.loom.runtime jack")
    parser.add_argument("--event", required=True, choices=("start", "pre", "post", "stop", "subagent-stop"))
    parser.add_argument("--room", required=True)
    args = parser.parse_args(argv)
    stdin_text = "" if sys.stdin.isatty() else sys.stdin.read()
    _code, out = run_jack(args.event, Path(args.room), stdin_text)
    sys.stdout.write(out)
    return 0


def _paused(verb: str, act, argv: list[str]) -> int:
    """``resume``/``drop``: the body's answer to a ``paused:`` line (pausing.py)."""
    from brr.pause import describe_paused
    parser = Parser(verb=verb, prog=f"python -m brr.loom.runtime {verb}")
    parser.add_argument("--room")
    args = parser.parse_args(argv)
    done = act(_room(args.room) / "port")
    sys.stdout.write(f"{verb}: {describe_paused(done)}\n" if done else "nothing paused\n")
    return 0


def _resume(argv: list[str]) -> int:
    from brr.pause import resume_pids
    return _paused("resume", resume_pids, argv)


def _drop(argv: list[str]) -> int:
    from brr.pause import drop_pids
    return _paused("drop", drop_pids, argv)
