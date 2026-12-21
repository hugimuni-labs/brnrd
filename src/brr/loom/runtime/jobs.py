"""Start a command in its own session and park on its exit marker."""

import argparse
import errno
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


_DARWIN_PROC = None


def _darwin_identity(pid: int) -> str:
    """The process start time from libproc, with no subprocess: ps is blocked in a sandbox."""
    import ctypes
    import ctypes.util
    global _DARWIN_PROC
    if _DARWIN_PROC is None:
        class _BsdInfo(ctypes.Structure):
            _fields_ = [
                ("pbi_flags", ctypes.c_uint32), ("pbi_status", ctypes.c_uint32),
                ("pbi_xstatus", ctypes.c_uint32), ("pbi_pid", ctypes.c_uint32),
                ("pbi_ppid", ctypes.c_uint32), ("pbi_uid", ctypes.c_uint32),
                ("pbi_gid", ctypes.c_uint32), ("pbi_ruid", ctypes.c_uint32),
                ("pbi_rgid", ctypes.c_uint32), ("pbi_svuid", ctypes.c_uint32),
                ("pbi_svgid", ctypes.c_uint32), ("rfu_1", ctypes.c_uint32),
                ("pbi_comm", ctypes.c_char * 16), ("pbi_name", ctypes.c_char * 32),
                ("pbi_nfiles", ctypes.c_uint32), ("pbi_pgid", ctypes.c_uint32),
                ("pbi_pjobc", ctypes.c_uint32), ("e_tdev", ctypes.c_uint32),
                ("e_tpgid", ctypes.c_uint32), ("pbi_nice", ctypes.c_int32),
                ("pbi_start_tvsec", ctypes.c_uint64), ("pbi_start_tvusec", ctypes.c_uint64),
            ]
        try:
            # use_errno keeps the call's errno: ESRCH is gone, EPERM is a sandbox (or another
            # user's process) refusing to show it.
            lib = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib",
                              use_errno=True)
            lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
                                         ctypes.c_void_p, ctypes.c_int]
            lib.proc_pidinfo.restype = ctypes.c_int
        except (OSError, AttributeError):
            lib = None
        _DARWIN_PROC = (lib, _BsdInfo)
    lib, info_type = _DARWIN_PROC
    if lib is None:
        return ""
    info = info_type()
    ctypes.set_errno(0)
    got = lib.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info))
    if got != ctypes.sizeof(info):
        if ctypes.get_errno() in {errno.EPERM, errno.EACCES}:
            raise PermissionError(errno.EPERM, "proc_pidinfo cannot see this process")
        return ""
    return f"darwin:{info.pbi_start_tvsec}:{info.pbi_start_tvusec}"


def identity(pid: int) -> str:
    """A start identity for ``pid`` that changes when the kernel reuses the number.

    Empty when the process is gone (or no answer). Raises PermissionError when the OS
    refuses the lookup — a body's sandbox shows only the processes it started itself, and
    another user's process answers the same: that is cannot-see, never gone."""
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
            return "linux:" + fields[19].decode()
        except PermissionError:
            raise
        except (OSError, IndexError, ValueError):
            return ""
    if sys.platform == "darwin":
        return _darwin_identity(pid)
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


def _ps_epoch(text: str) -> int | None:
    """The epoch second named by a ``ps -o lstart=`` timestamp in local time."""
    import time
    parts = " ".join(str(text).split())
    for fmt in ("%a %b %d %H:%M:%S %Y",):
        try:
            return int(time.mktime(time.strptime(parts, fmt)))
        except (ValueError, OverflowError):
            return None
    return None


def _darwin_parts(ident: str) -> tuple[int, int | None] | None:
    if ident.startswith("darwin:"):
        parts = ident.split(":")
        try:
            return int(parts[1]), int(parts[2])
        except (IndexError, ValueError):
            return None
    if ident.startswith("ps:"):
        epoch = _ps_epoch(ident[3:])
        return (epoch, None) if epoch is not None else None
    return None


def identities_equal(a: str, b: str) -> bool:
    """Whether two recorded identities name the same process start.

    An empty identity never matches anything. On Darwin a ``ps:`` start text left
    by an earlier head names the same start as ``darwin:sec:usec`` at second
    resolution, so a live run survives the format change."""
    if not a or not b:
        return False
    if a == b:
        return True
    left, right = _darwin_parts(a), _darwin_parts(b)
    if left is None or right is None:
        return False
    (sec_a, usec_a), (sec_b, usec_b) = left, right
    if usec_a is not None and usec_b is not None:
        return sec_a == sec_b and usec_a == usec_b
    return sec_a == sec_b


def liveness(pid: int, ident: str) -> bool | None:
    """Is ``pid`` this recorded process: True alive, False gone, None cannot see.

    None when the identity lookup is refused (PermissionError): a body's sandbox
    answers EPERM for a process another command started, and a reused pid owned
    by someone else answers the same. Unknown is neither alive nor dead, so a
    caller that cannot see never calls a live run ended and never writes a
    death marker; only a caller that can read the identity records a death."""
    try:
        current = identity(pid)
    except PermissionError:
        return None
    if not current or not identities_equal(ident, current):
        return False
    return group_alive(pid)


def group_alive(pid: int) -> bool:
    """Whether the process group ``pid`` exists. A refused signal is proof it exists."""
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


def alive(pid: int, ident: str | None = None) -> bool:
    """Is the process group ``pid`` alive, and — given ``ident`` — still the same process?

    With an identity (a string, even empty), only a verified same process is alive: an
    empty identity matches nothing and a refused lookup (cannot see) is not alive
    either. Callers that decide a death use :func:`liveness` instead, which keeps
    cannot-see apart from gone. ``None`` keeps the one-argument group check for jobs
    and senses."""
    if ident is not None:
        return liveness(pid, ident) is True
    return group_alive(pid)


def mark_death(path: Path) -> None:
    atomic_write(path, "125 job died without an exit code\n")
