"""The ``send-self`` command parser and its outcome rendering."""

from __future__ import annotations

from pathlib import Path

from brr.loom.runtime.merge import SendError, send_to_self
from .refusals import Parser, refuse


def main(argv: list[str] | None = None) -> int:
    parser = Parser(verb="send-self", prog="python -m brr.loom.runtime send-self")
    parser.add_argument("--room", required=True)
    parser.add_argument("--widening", default=None)
    ns = parser.parse_args(argv)
    try:
        outcome = send_to_self(ns.room, widening=ns.widening)
    except SendError as exc:
        return refuse("send-self", exc)
    code = _emit(outcome)
    for thread in outcome.threads:
        _say_cut(Path(ns.room).resolve(), thread)
    _say_unreached(Path(ns.room).resolve(), outcome.notes)
    return code


def _say_unreached(clone: Path, paths: tuple[str, ...]) -> None:
    """One line per note just landed that no call could open. The landing stands."""
    import sys
    from .notes import unreached_in
    try:
        lines = unreached_in(clone, paths)
    except Exception as exc:  # noqa: BLE001 - the commit is on main; a failed check must not read as a failed landing
        print(f"the landed notes' triggers were not checked ({type(exc).__name__}: {exc})", file=sys.stderr)
        return
    for line in lines:
        print(line)


def _say_cut(clone: Path, thread: str) -> None:
    """One line when the README just landed is past what a wake shows of it. The landing stands."""
    import sys
    from .idle import landed_cut
    try:
        line = landed_cut(clone, thread)
    except Exception as exc:  # noqa: BLE001 - the commit is on main; a failed measure must not read as a failed landing
        print(f"threads/{thread}/README.md landed; its cut at wake was not measured "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return
    if line:
        print(line)


def _emit(outcome) -> int:
    if outcome.status == "merged":
        print(outcome.sha)
        return 0
    if outcome.status == "stopped":
        print("stopped")
        for path in outcome.files:
            print(path)
        return 2
    if outcome.status == "failed":
        print(f"failed tries={outcome.tries}")
        for path in outcome.files:
            print(path)
        return 3
    # send_to_self's remaining outcome is refused; no external status enters.
    return refuse("send-self", outcome.stderr)
