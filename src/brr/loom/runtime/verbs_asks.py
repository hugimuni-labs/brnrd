"""``asks`` and ``graph``: two read-only views, in the runtime and the operator CLI."""

from __future__ import annotations

import sys

from .person_names import names as person_names
from .refusals import Parser


def _home(args):
    from .home import home_for
    return home_for(args.home, args.room)


def _arguments(parser) -> None:
    parser.add_argument("--home")
    parser.add_argument("--room")


def checkpointed_asks(home, main, thread=None, everything=False):
    """The asks view from the newest checkpoints plus tails, else the full ledger.

    Returns None when either checkpoint (projections or wishes) is missing or
    cannot serve this ledger, so the caller folds from row zero.
    """
    from .asks import asks
    from .checkpoint import Fallback, load_asks_views
    try:
        loaded = load_asks_views(home)
        if loaded is None:
            return None
        projections, wishes_view = loaded
        return asks(None, main, thread, everything, install=home.install_id(),
                    person_names=person_names(home.root / "self"),
                    projections=projections, told=wishes_view.to_wishes())
    except Fallback:
        return None


def cmd_asks(args) -> int:
    from .asks import asks
    from .ledger import read_facts
    from .lifecycle import main_snapshot
    home = _home(args)
    if args.calibrate:
        from .trust import calibrate, table
        sys.stdout.write(table(calibrate(read_facts(home), args.days), args.days))
        return 0
    main = main_snapshot(home)
    served = checkpointed_asks(home, main, args.thread, args.all)
    if served is None:
        served = asks(read_facts(home), main, args.thread, args.all,
                      install=home.install_id(),
                      person_names=person_names(home.root / "self"))
    sys.stdout.write(served)
    return 0


def cmd_graph(args) -> int:
    from .asks import bead, graph, render_bead, render_graph
    from .ledger import read_facts
    if args.bead:
        from .lifecycle import main_snapshot
        home = _home(args)
        found = bead(read_facts(home), main_snapshot(home), args.bead)
        sys.stdout.write(render_bead(found))
        return 0 if found else 1
    sys.stdout.write(render_graph(graph(read_facts(_home(args))),
                                  "strand" if args.strands else "thread", args.only))
    return 0


def asks_arguments(parser) -> None:
    _arguments(parser)
    parser.add_argument("--thread")
    parser.add_argument("--all", action="store_true", help="list done rows instead of their count")
    parser.add_argument("--calibrate", action="store_true",
                        help="per ask kind: asks, answered, took-rec rate, lapsed rate, median age at answer")
    parser.add_argument("--days", type=float, default=30, help="the window --calibrate reads")


def graph_arguments(parser) -> None:
    _arguments(parser)
    parser.add_argument("only", nargs="?", help="one thread, or with --strands one strand")
    parser.add_argument("--strands", action="store_true", help="strand → threads instead of thread → strands")
    parser.add_argument("--bead", metavar="ID", help="one letter, wish, strand or thread:<name> and what it hangs from")


def add_graph_parser(subparsers) -> None:
    parser = subparsers.add_parser("graph")
    graph_arguments(parser)
    parser.set_defaults(func=cmd_graph)


def _asks(argv: list[str]) -> int:
    parser = Parser(verb="asks", prog="python -m brr.loom.runtime asks")
    asks_arguments(parser)
    return cmd_asks(parser.parse_args(argv))


def _graph(argv: list[str]) -> int:
    parser = Parser(verb="graph", prog="python -m brr.loom.runtime graph")
    graph_arguments(parser)
    return cmd_graph(parser.parse_args(argv))
