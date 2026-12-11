"""``expect``: park the thread's wish on a condition, in one word.

``brnrd runtime expect <condition>`` is ``wish <w-id> --read "waiting: …" --wait
<condition>`` with the wish found for the body: the one open wish of its
thread, unless ``--wish`` names another. The condition is anything ``waits``
reads, ``sense:`` and the composites ``all``/``any``/``then`` included. Then
the body stops: the loom watches the condition and wakes the thread with what
came true, or with the deadline that passed.
"""

from __future__ import annotations

import argparse

from .ledger import read_facts
from .refusals import Parser, refuse
from .waits import GRAMMAR
from .wishes import wishes


def the_wish(found: dict, thread: str) -> str:
    """The one open wish this thread works, or a refusal that lists them."""
    mine = [wish for wish in found.values() if wish.thread == thread and wish.open]
    if len(mine) == 1:
        return mine[0].id
    if not mine:
        raise ValueError(f"no open wish on thread {thread}: name one with --wish")
    rows = "\n".join(f"  {wish.id} · {wish.state} · {wish.line[:80]}" for wish in mine[:12])
    raise ValueError(f"thread {thread} has {len(mine)} open wishes; name the one that waits with --wish:\n{rows}")


def main(argv: list[str]) -> int:
    parser = Parser(verb="expect", prog="brnrd runtime expect",
                    description="Park this thread's wish on a condition the loom watches, then stop.")
    parser.add_argument("--room", help=argparse.SUPPRESS)
    parser.add_argument("condition", help=GRAMMAR)
    parser.add_argument("--wish", help="the wish that waits (default: the thread's one open wish)")
    parser.add_argument("--until", help="when the thread hears that nothing came true (+45m, +2h, an instant)")
    parser.add_argument("--why", help="what you wait for, in words (default: the condition)")
    args = parser.parse_args(argv)
    try:
        from .verbs_wishes import _context, _wish
        args.home = None
        home, _by, thread = _context(args)
        if thread is None:
            raise ValueError("expect runs in a thread room; outside one, use wish <w-id> --read … --wait")
        ident = args.wish or the_wish(wishes(read_facts(home)), thread)
        forwarded = [ident, "--read", "waiting: " + (args.why or args.condition), "--wait", args.condition]
        if args.until:
            forwarded += ["--until", args.until]
        if args.room:
            forwarded += ["--room", args.room]
        return _wish(forwarded)
    except ValueError as exc:
        return refuse("expect", exc)
