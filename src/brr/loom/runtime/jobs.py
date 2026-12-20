"""Start a command in its own session and park on its exit marker."""

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from brr.daemon2.facts import Fact
from . import gate
from .home import atomic_write, mint
from .ledger import append, read_facts
from .refusals import Parser, refuse
from .verbs_wishes import _context, _declare, _wait
from .waits import SETTLED
from .wishes import wishes

# The pipe keeps the command behind its ledger write. EOF without a line means
# the launcher failed before committing the park.
_RUN = r"""
read -r start || exit 125
exit_path=$1
shift
("$@") </dev/null
printf '%s\n' "$?" > "$exit_path.pending" && mv -- "$exit_path.pending" "$exit_path"
"""

# A heavy command (gate.py) waits for a slot after the ledger park, in the
# detached child: the launcher returns at once and must not hold one.
_GATED = r"""
read -r start || exit 125
exit_path=$1
take=$2
shift 2
__brnrd_gate=$(eval "$take")
("$@") </dev/null
printf '%s\n' "$?" > "$exit_path.pending" && mv -- "$exit_path.pending" "$exit_path"
"""


def main(argv):
    parser = Parser(verb="job", prog="brnrd runtime job")
    parser.add_argument("--room", help=argparse.SUPPRESS)
    parser.add_argument("--wish", required=True)
    parser.add_argument("--name", help="label for the wait")
    parser.add_argument("command", nargs=argparse.REMAINDER, metavar="-- COMMAND [ARG ...]")
    args = parser.parse_args(argv)
    try:
        if len(args.command) < 2 or args.command[0] != "--":
            raise ValueError("use -- followed by a command and its arguments")
        args.home = None
        home, by, thread = _context(args)
        if thread is None or not home.routable(thread):
            raise ValueError("start the job from a thread room")
        facts = read_facts(home)
        wish = wishes(facts).get(args.wish)
        if wish is None or wish.state in SETTLED:
            raise ValueError(f"no open wish {args.wish}")
        name = " ".join((args.name or Path(args.command[1]).name).split())
        root = home.root / "loom" / "jobs"
        root.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=root))
        log, exit_path = folder / "output.log", folder / "exit"
        wait = _wait(home, facts, wish.id, f"file:{exit_path}", None, thread=thread, writer=by)
        script = ["/bin/sh", "-c", _RUN, "brnrd job", str(exit_path)]
        heavy = gate.heavy(shlex.join(args.command[1:]), gate.patterns(home.root)) if gate.limit(home.root) > 0 else None
        if heavy:
            take = gate.invocation(home.root, f"{heavy} from {by.removeprefix('strand:')}", "$$")
            script = ["/bin/sh", "-c", _GATED, "brnrd job", str(exit_path), take]
        # A job outlives the call that started it, so a slot that call holds is not its own.
        env = {k: v for k, v in os.environ.items() if k != gate.HELD}
        with log.open("wb") as stream:
            proc = subprocess.Popen(
                [*script, *args.command[1:]],
                stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
                start_new_session=True, bufsize=0, env=env,
            )
        with proc.stdin:
            wait["job"] = {"pid": proc.pid, "install": home.install_id()}
            append(home, Fact(kind="wish.read", by=by, id="wish.read:" + mint(12), data={
                "wish": wish.id, "reading": f"waiting: job {name}", "by": "resident",
                "thread": thread, "wait": wait,
            }))
            try:
                proc.stdin.write(b"start\n")
            except BrokenPipeError:
                # The park is already committed. The observer reports the death.
                pass
        _declare(args, "park")
        print(f"pid: {proc.pid}\nlog: {log}\nexit: {exit_path}")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        return refuse("job", exc)


def identity(pid: int) -> str:
    """A start identity for ``pid`` that changes when the kernel reuses the number.

    Empty when it cannot be read (the process is gone, or no answer)."""
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
            return "linux:" + fields[19].decode()
        except (OSError, IndexError, ValueError):
            return ""
    try:
        out = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "lstart="],
            capture_output=True, text=True, timeout=2, check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = out.stdout.strip()
    return "ps:" + text if out.returncode == 0 and text else ""


def alive(pid: int, ident: str | None = None) -> bool:
    if ident:
        current = identity(pid)
        if current and current != ident:
            # The number belongs to another process now: never read it as this one.
            return False
    if sys.platform.startswith("linux"):
        # A detached process can be a zombie under a non-reaping PID 1.
        # A worker can also outlive the session leader that started it.
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:
                fields = stat.read_bytes().rsplit(b")", 1)[1].split()
                if fields[0] not in {b"Z", b"X"} and int(fields[3]) == pid:
                    return True
            except PermissionError:
                try:
                    if os.getsid(int(stat.parent.name)) == pid:
                        return True
                except ProcessLookupError:
                    pass
            except (FileNotFoundError, ProcessLookupError):
                pass
        return False
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def mark_death(path: Path) -> None:
    atomic_write(path, "125 job died without an exit code\n")
