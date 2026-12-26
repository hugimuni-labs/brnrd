"""Pause — SIGSTOP a live run's tool-call children, never the run itself.

The daemon reaches a resident only at a tool boundary (see
``prompts/daemon-substrate.md`` §"boundary tempo"). A long call — a test
suite, a ``daemon logs`` tail, a sleep loop — is a stretch no correspondent
message can land in; killing the call to deliver the message wastes the
call entirely (#959, #1187 measured exactly that cost for ``brnrd await``).
This module is the alternative: **pause, don't kill**. When a message
arrives for a live claude-Shell run, the daemon stops that run's live tool
children (never the Shell process itself, never an MCP server, never a
``brnrd`` helper process) so the resident can read the message at the very
next boundary its Shell's own per-call cap yields, and decide — resume or
drop — instead of losing the call's work.

Shared by the daemon (which detects the message and calls
:func:`pause_run_children`, and sweeps stale pauses via
:func:`overdue_records` / :func:`release_all`) and the CLI verbs
``brnrd resume`` / ``brnrd drop`` (:func:`resume_pids` / :func:`drop_pids`),
which act on the same on-disk record directly — no daemon round-trip
needed, because the record already names the real OS pid and any process
on this host with permission can signal it.

**POSIX only.** ``SIGSTOP``/``SIGCONT`` do not exist on Windows; every
entry point here degrades to a silent no-op (``[]`` / ``False``) when
``signal.SIGSTOP`` is unavailable, matching the "unassertable stays
silent" doctrine the rest of the hooks/portal machinery already follows
rather than raising into a caller that can't do anything about it either.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .loom.runtime.tally import measured_run

#: The daemon-owned control file recording which pids this run's own
#: pause put to sleep. Lives beside `.card` / `.mood` / `.room` in the run's
#: outbox dir — same drawer, same "read fresh, never cached" doctrine.
PAUSED_CONTROL_NAME = ".paused.json"

#: Paused calls this room resumed, kept so a body's exit can spare them. A
#: resumed call is detached from `.paused.json` but still a member of the
#: body's process group; the loom reads this before ending that group.
RESUMED_CONTROL_NAME = ".resumed.json"

#: Most resumed records kept per room; the oldest ones whose processes are
#: gone are dropped first.
RESUMED_KEEP = 32

#: A process whose argv contains this token is never a pause candidate: a
#: `brnrd hook …` child serves the very boundary a pause would block, and a
#: `brnrd await` child already resolves on the message with no help from
#: this module — stopping either deadlocks or wastes a pause for nothing.
_NEVER_PAUSE_MARKER = "brnrd"

#: POSIX signals this module needs. Absent on Windows; every public
#: function checks this once and no-ops rather than raising, per the module
#: docstring's degrade rule.
_POSIX_CAPABLE = hasattr(signal, "SIGSTOP") and hasattr(signal, "SIGCONT")

#: How long `drop_pids` waits after SIGTERM before escalating to SIGKILL —
#: matches the spec's stated grace period, not configurable: a drop is
#: already the operator's "give up on this" word, and a longer grace only
#: delays that.
_DROP_GRACE_SECONDS = 5.0


@dataclass(frozen=True)
class ProcInfo:
    """One live process, as read from a single `ps` snapshot."""

    pid: int
    ppid: int
    started_at: float | None  # epoch seconds; None when `ps`'s lstart didn't parse
    command: str


@dataclass(frozen=True)
class Stopped:
    """One process in state T. ``command`` is the kernel's short name, not argv."""

    pid: int
    pgid: int
    sid: int
    age: int
    command: str


def _run_ps(args: list[str]) -> str:
    try:
        completed = measured_run(
            args, capture_output=True, text=True, timeout=10, check=False,
            # `_parse_lstart` reads the C layout; en_AU puts the day first
            # ("Mon 19 Oct"), which parsed to None and made every pause inert.
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout


def _parse_lstart(tokens: list[str]) -> float | None:
    """Parse `ps`'s fixed 5-token ctime-style `lstart` (``Wed Sep 9 17:58:38 2026``).

    Both darwin and linux `ps` render the same `ctime(3)`-derived shape for
    `lstart`; day-of-month is space-padded to two characters on darwin,
    which `str.split()` collapses away before this ever sees it (see
    `_parse_ps_snapshot`'s tokenisation) — so one parse covers both.
    """
    if len(tokens) != 5:
        return None
    try:
        return time.mktime(time.strptime(" ".join(tokens), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def _parse_ps_snapshot(raw: str) -> list[ProcInfo]:
    """Parse `ps -A -o pid=,ppid=,lstart=,command=` output.

    Column order matters: `lstart` (5 whitespace-separated tokens: weekday,
    month, day, time, year) sits *between* `ppid` and `command`, and
    `command` itself may contain arbitrary internal whitespace (a Bash tool
    call's full argv, quoted paths, …). Fixed-count `split(None, 7)` handles
    both: the first two tokens are pid/ppid, the next five are `lstart`, and
    whatever remains — however much whitespace it holds — is one `command`
    field, never re-split.
    """
    procs: list[ProcInfo] = []
    for line in raw.splitlines():
        parts = line.split(None, 7)
        if len(parts) < 8:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
        except ValueError:
            continue
        started_at = _parse_lstart(parts[2:7])
        procs.append(ProcInfo(pid=pid, ppid=ppid, started_at=started_at, command=parts[7]))
    return procs


def list_all_processes() -> list[ProcInfo]:
    """One `ps` snapshot of every process on the host, parsed to `ProcInfo`.

    `-A` ("every process") is the portable spelling: darwin's BSD `ps`
    reserves `-e` for "show environment", not "every process" (the opposite
    of Linux's procps, where `-e`/`-A` are aliases) — `-A` is the one flag
    both accept with the same meaning. `-o pid=,ppid=,lstart=,command=`
    drops the header row (each `=` suppresses its own column heading) so
    every line is data. `-ww` keeps `command` whole: with no terminal and no
    COLUMNS, procps cuts each line at 80 columns, and a pause then read a
    call's argv as `/opt/hostedtoolcache/Python/3.12.15/x64` (ci-speed,
    2026-10-28, under xdist).
    """
    procs = _parse_ps_snapshot(_run_ps(["ps", "-A", "-ww", "-o", "pid=,ppid=,lstart=,command="]))
    reader = _linux_reader if sys.platform.startswith("linux") else _darwin_reader if sys.platform == "darwin" else None
    try:
        exact = reader() if reader else None
    except OSError:
        exact = None
    return _sharpen_starts(procs, exact) if exact else procs


def _sharpen_starts(procs: list[ProcInfo], exact) -> list[ProcInfo]:
    """Replace `ps`'s `lstart` with the kernel's start time, below a second.

    `lstart` is cut to the second. Every "begun after this boundary" test
    then skipped a call started within the cut, for the call's whole life:
    the pause never came (letter-pause-flake). On Linux the cut is worse:
    procps adds a boot time cut to the second, then cuts the sum again, and
    on a GitHub runner `lstart` read 0.75-1.71 s before the `time.time()`
    taken just ahead of the spawn. On darwin a call begun up to 1 s after a
    boundary read as begun before it.

    A pid can be reused between the snapshot and this read; the new start
    is taken only when the kernel's parent agrees with the snapshot's, so a
    stranger's start time is not pinned to the old command line.
    """
    sharp = []
    for proc in procs:
        try:
            ppid, started = exact(proc.pid)
            if ppid == proc.ppid:
                proc = replace(proc, started_at=started)
        except (OSError, ValueError, IndexError):
            pass  # gone since the snapshot, or not ours to read: keep `ps`'s second
        sharp.append(proc)
    return sharp


def _linux_reader():
    """`/proc/uptime` counts on the same boot clock as `/proc/<pid>/stat`."""
    hertz = os.sysconf("SC_CLK_TCK")
    try:
        boot = time.time() - float(Path("/proc/uptime").read_text().split()[0])
    except (ValueError, IndexError) as exc:
        raise OSError(f"/proc/uptime: {exc}") from exc

    def start(pid: int) -> tuple[int, float]:
        # Fields 4 and 22, counted after the parenthesised command, which may hold spaces.
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
        return int(fields[1]), boot + int(fields[19]) / hertz
    return start


_LIBPROC = None


class _BsdInfo(ctypes.Structure):
    """`struct proc_bsdinfo` from <sys/proc_info.h>, 136 bytes."""
    _fields_ = [("flags", ctypes.c_uint32), ("status", ctypes.c_uint32), ("xstatus", ctypes.c_uint32),
                ("pid", ctypes.c_uint32), ("ppid", ctypes.c_uint32), ("ids", ctypes.c_uint32 * 7),
                ("comm", ctypes.c_char * 16), ("name", ctypes.c_char * 32), ("rest", ctypes.c_uint32 * 6),
                ("start_tvsec", ctypes.c_uint64), ("start_tvusec", ctypes.c_uint64)]


def _darwin_reader():
    """libproc's `proc_pidinfo(PROC_PIDTBSDINFO)`: the start to a microsecond."""
    global _LIBPROC
    if _LIBPROC is None:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        # int proc_pidinfo(int pid, int flavor, uint64_t arg, void *buffer, int buffersize)
        lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        lib.proc_pidinfo.restype = ctypes.c_int
        _LIBPROC = lib

    def start(pid: int) -> tuple[int, float]:
        info = _BsdInfo()
        got = _LIBPROC.proc_pidinfo(pid, 3, 0, ctypes.byref(info), ctypes.sizeof(info))
        if got != ctypes.sizeof(info) or info.pid != pid:
            raise OSError(ctypes.get_errno(), f"proc_pidinfo({pid}) returned {got}")
        return info.ppid, info.start_tvsec + info.start_tvusec / 1e6
    return start


def _looks_like_brnrd(command: str) -> bool:
    """Whether *command* is a brnrd helper invocation, not merely a path.

    This repository itself is named ``brnrd``. Substring matching therefore
    classified ordinary tool calls whose shell command mentioned the checkout
    path as daemon helpers and made pause-on-message silently inert. Match an
    executable followed by a subcommand (or ``python -m brr``, or a module of it
    such as ``brr.loom.runtime.gate``, whose waiter a stop would leave holding
    the host's heavy gate) instead.
    """
    lowered = command.lower()
    return bool(
        re.search(r"(?:^|\s)(?:\S*/)?brnrd\s+[a-z][\w-]*", lowered)
        or re.search(r"(?:^|\s)(?:\S*/)?python(?:3(?:\.\d+)?)?\s+-m\s+brr(?:\.[\w.]+)?(?:\s|$)", lowered)
    )


def descendants(root_pid: int, snapshot: list[ProcInfo] | None = None) -> list[ProcInfo]:
    """Every live descendant of *root_pid* (root excluded), any depth.

    A single `ps` snapshot may be passed in (the daemon's cap sweep walks
    several runs off one snapshot); a fresh one is taken otherwise.
    """
    procs = snapshot if snapshot is not None else list_all_processes()
    by_parent: dict[int, list[ProcInfo]] = {}
    for proc in procs:
        by_parent.setdefault(proc.ppid, []).append(proc)
    found: list[ProcInfo] = []
    frontier = [root_pid]
    seen: set[int] = set()
    while frontier:
        parent = frontier.pop()
        for child in by_parent.get(parent, []):
            if child.pid in seen or child.pid == root_pid:
                continue
            seen.add(child.pid)
            found.append(child)
            frontier.append(child.pid)
    return found


def pausable_children(
    runner_pid: int,
    since_ts: float,
    *,
    snapshot: list[ProcInfo] | None = None,
) -> list[ProcInfo]:
    """Descendants of *runner_pid* eligible for a pause right now.

    Two gates, both from the spec: (a) started strictly after *since_ts*
    (the run's last recorded boundary) — anything older predates the
    boundary and is machinery the boundary already accounted for (an MCP
    server, the Shell's own long-lived helpers), not a call made *since*;
    (b) argv does not name `brnrd` — a `brnrd hook` child serves the
    boundary itself (stopping it deadlocks the very thing being waited on)
    and a `brnrd await` child already resolves on the message with no help
    here. A process whose start time didn't parse is treated as "not
    provably after the boundary" and skipped — the pausable set is a
    positive claim, not a default.
    """
    procs = snapshot if snapshot is not None else list_all_processes()
    roots = [proc for proc in procs if proc.ppid == runner_pid]
    result: list[ProcInfo] = []
    for root in roots:
        subtree = _subtree_deepest_first(root, descendants(root.pid, procs))
        # The root is the unit we can later resume safely. If any ancestor
        # predates the boundary, the subtree may belong to a long-lived MCP
        # server; if any descendant is a brnrd helper, stopping its wrapper
        # still deadlocks the boundary. Both claims therefore gate the whole
        # root instead of filtering individual descendants out of it.
        if all(
            proc.started_at is not None
            and proc.started_at > since_ts
            and not _looks_like_brnrd(proc.command)
            for proc in subtree
        ):
            result.append(root)
    return result


def _subtree_deepest_first(root: ProcInfo, all_descendants: list[ProcInfo]) -> list[ProcInfo]:
    """*root* plus everything under it, ordered children-before-parent.

    SIGSTOP order matters here (spec step 2): a parent stopped while its own
    child is still running can leave that child to fork further or exit
    mid-signal; stopping depth-first means every descendant is already
    frozen before its parent is.
    """
    by_parent: dict[int, list[ProcInfo]] = {}
    for proc in all_descendants:
        by_parent.setdefault(proc.ppid, []).append(proc)
    ordered: list[ProcInfo] = []

    def _visit(node: ProcInfo) -> None:
        for child in by_parent.get(node.pid, []):
            _visit(child)
        ordered.append(node)

    _visit(root)
    return ordered


def pause_run_children(
    *,
    runner_pid: int,
    since_ts: float,
    outbox_dir: Path,
    cap_seconds: float,
    snapshot: list[ProcInfo] | None = None,
) -> list[dict[str, Any]] | None:
    """Stop *runner_pid*'s qualifying children and record the pause.

    Idempotent: a non-empty existing record means a pause is already in
    effect for this run, so this is a no-op (returns ``None``) rather than
    re-stopping an already-stopped tree or overwriting the first pause's
    ``resumes_at``. Returns the list of records written, or ``None`` when
    there was nothing to pause (no qualifying child) or the platform can't
    do this (Windows) or a pause was already active.
    """
    if not _POSIX_CAPABLE:
        return None
    if read_paused_record(outbox_dir):
        return None
    all_procs = snapshot if snapshot is not None else list_all_processes()
    candidates = pausable_children(runner_pid, since_ts, snapshot=all_procs)
    if not candidates:
        return None
    now = time.time()
    records: list[dict[str, Any]] = []
    stopped_pids: set[int] = set()
    for child in candidates:
        if child.pid in stopped_pids:
            continue
        members: list[int] = []
        for proc in _subtree_deepest_first(child, all_procs):
            if proc.pid in stopped_pids:
                continue
            try:
                os.kill(proc.pid, signal.SIGSTOP)
            except ProcessLookupError:
                continue
            except PermissionError:
                continue
            stopped_pids.add(proc.pid)
            members.append(proc.pid)
        records.append(
            {
                "pid": child.pid,
                "argv": child.command,
                "started_at": child.started_at,
                "stopped_at": now,
                "resumes_at": now + cap_seconds,
                "stopped": _stopped_members(members, all_procs),
                **stopped_identity(child.pid, members),
            }
        )
    if not records:
        return None
    write_paused_record(outbox_dir, records)
    return records


def read_paused_record(outbox_dir: Path) -> list[dict[str, Any]]:
    path = outbox_dir / PAUSED_CONTROL_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return payload if isinstance(payload, list) else []


def write_paused_record(outbox_dir: Path, records: list[dict[str, Any]]) -> None:
    """Atomic write — stage `.tmp`, rename — same idiom as every other
    outbox control file (`daemon-substrate.md`'s outbox rule)."""
    path = outbox_dir / PAUSED_CONTROL_NAME
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(records), encoding="utf-8")
    tmp.replace(path)


def clear_paused_record(outbox_dir: Path) -> None:
    try:
        (outbox_dir / PAUSED_CONTROL_NAME).unlink()
    except FileNotFoundError:
        pass


def read_resumed_record(outbox_dir: Path) -> list[dict[str, Any]]:
    """The paused calls this room resumed, each with its ``resumed_at``."""
    path = outbox_dir / RESUMED_CONTROL_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return payload if isinstance(payload, list) else []


def write_resumed_record(outbox_dir: Path, records: list[dict[str, Any]]) -> None:
    path = outbox_dir / RESUMED_CONTROL_NAME
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(records), encoding="utf-8")
    tmp.replace(path)


def resumed_targets(outbox_dir: Path, snapshot: list[ProcInfo]) -> set[int]:
    """Pids of resumed paused calls still alive, with what runs under them.

    A record whose pid is gone, or now belongs to another process (start time
    outside the record's window), spares nothing.
    """
    found: set[int] = set()
    for record in read_resumed_record(outbox_dir):
        if isinstance(record, dict):
            found.update(_paused_targets(record, snapshot))
    return found


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return pid_permission_error(pid)
    return True


def pid_permission_error(pid: int) -> bool:
    """A `PermissionError` from a signal-0 probe means the pid exists but
    isn't ours — still "alive" for our purposes (a later signal will just
    as reliably fail loud, not silently skip a live process)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _record_process(
    record: dict[str, Any], snapshot: list[ProcInfo],
) -> ProcInfo | None:
    """Resolve a pause record to the same process, refusing PID reuse."""
    try:
        pid = int(record.get("pid", -1))
        started_at = float(record["started_at"])
    except (KeyError, TypeError, ValueError):
        return None
    for proc in snapshot:
        if proc.pid != pid or proc.started_at is None:
            continue
        if abs(proc.started_at - started_at) <= 1.0:
            return proc
    return None


def _signal_with_subtree(pid: int, sig: int, snapshot: list[ProcInfo]) -> None:
    """Signal *pid* and every process currently under it.

    `pause_run_children` stops a whole subtree under each recorded pid
    (spec step 2) but records only the top-level pid — walking the subtree
    again here, fresh, is what makes resume/drop symmetric with the stop:
    without it a grandchild stopped alongside its parent would never be
    named anywhere on disk and would sit frozen forever once its parent
    pid is the only one anybody signals.
    """
    targets = [pid] + [proc.pid for proc in descendants(pid, snapshot)]
    for target in targets:
        try:
            os.kill(target, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _stopped_members(pids: list[int], snapshot: list[ProcInfo]) -> list[dict[str, Any]]:
    """Pid and start time of every process this pause just stopped.

    Resume walks parents. A child whose stopped parent has since died is
    reparented and drops out of that walk, still in state T. This list is
    how resume still names it. A reused pid fails the start-time match.
    """
    by_pid = {proc.pid: proc for proc in snapshot}
    members = []
    for pid in pids:
        proc = by_pid.get(pid)
        if proc is None or proc.started_at is None or pid <= 1:
            continue
        members.append({"pid": pid, "started_at": proc.started_at})
    return members


def _paused_targets(record: dict[str, Any], snapshot: list[ProcInfo]) -> list[int]:
    """The recorded process, what is under it now, and members still ours."""
    found: list[int] = []
    proc = _record_process(record, snapshot)
    if proc is not None:
        found.append(proc.pid)
        found.extend(item.pid for item in descendants(proc.pid, snapshot))
    for member in record.get("stopped") or []:
        if isinstance(member, dict) and (same := _record_process(member, snapshot)) is not None:
            found.append(same.pid)
    seen: set[int] = set()
    targets: list[int] = []
    for pid in found:
        if pid > 1 and pid not in seen:
            seen.add(pid)
            targets.append(pid)
    return targets


def resume_pids(
    outbox_dir: Path, *, only_pid: int | None = None,
) -> list[dict[str, Any]]:
    """SIGCONT every recorded pid (or just *only_pid*), its subtree, and any
    stopped member that is still that process. Clear what's resumed.

    Each resumed record is written to `.resumed.json` before its SIGCONT, so
    a body that exits the moment it hears the resume still finds its resumed
    call spared by the end of its process group. A failed write does not stop
    the SIGCONT: bookkeeping never sits between the request and the act.
    Entries whose processes are gone are dropped as newer resumes are written.

    Returns the records actually resumed. A pid no longer alive, with no
    member still matching, is dropped from the record without a signal —
    it exited or was reaped while stopped, which is not this call's problem
    to report. A child reparented after that death is still named by the
    member list and is continued. When *only_pid* is given and matches
    nothing recorded, nothing happens and `[]` returns; the record is left
    exactly as it was (no phantom clear).
    """
    if not _POSIX_CAPABLE:
        return []
    records = read_paused_record(outbox_dir)
    if not records:
        return []
    resumed: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    targets_by_record: list[tuple[dict[str, Any], list[int]]] = []
    snapshot = list_all_processes()
    for record in records:
        pid = int(record.get("pid", -1))
        if only_pid is not None and pid != only_pid:
            remaining.append(record)
            continue
        targets = _paused_targets(record, snapshot)
        if not targets:
            continue
        targets_by_record.append((record, targets))
        resumed.append(record)
    if resumed:
        now = time.time()
        kept = [item for item in read_resumed_record(outbox_dir)
                if isinstance(item, dict) and _paused_targets(item, snapshot)]
        added = [{**record, "resumed_at": now} for record, _targets in targets_by_record]
        try:
            write_resumed_record(outbox_dir, (kept + added)[-RESUMED_KEEP:])
        except OSError:
            # Bookkeeping never sits between the request and the act: an
            # unwritable port must still continue the paused call. Without
            # the record the body's exit may end the call, as it did before
            # this sparing existed.
            pass
    for _record, targets in targets_by_record:
        for target in targets:
            try:
                os.kill(target, signal.SIGCONT)
            except (ProcessLookupError, PermissionError):
                pass
    if remaining:
        write_paused_record(outbox_dir, remaining)
    else:
        clear_paused_record(outbox_dir)
    return resumed


def drop_pids(
    outbox_dir: Path, *, only_pid: int | None = None,
    grace_seconds: float = _DROP_GRACE_SECONDS,
) -> list[dict[str, Any]]:
    """SIGCONT, then SIGTERM, then (after *grace_seconds*) SIGKILL any
    survivor — for each recorded pid, its subtree, and a stopped member
    that is still that process. The "give up on this call" verb. Same
    record semantics as `resume_pids`: only the matched records are
    dropped and cleared.
    """
    if not _POSIX_CAPABLE:
        return []
    records = read_paused_record(outbox_dir)
    if not records:
        return []
    dropped: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []
    targets: set[int] = set()
    snapshot = list_all_processes()
    for record in records:
        pid = int(record.get("pid", -1))
        if only_pid is not None and pid != only_pid:
            remaining.append(record)
            continue
        owned = _paused_targets(record, snapshot)
        if not owned:
            continue
        dropped.append(record)
        targets.update(owned)
    for pid in targets:
        for sig in (signal.SIGCONT, signal.SIGTERM):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
    deadline = time.monotonic() + grace_seconds
    survivors = set(targets)
    while survivors and time.monotonic() < deadline:
        survivors = {pid for pid in survivors if _is_alive(pid)}
        if survivors:
            time.sleep(0.1)
    for pid in survivors:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    if remaining:
        write_paused_record(outbox_dir, remaining)
    else:
        clear_paused_record(outbox_dir)
    return dropped


def stopped_identity(root: int, members: list[int]) -> dict[str, Any]:
    """The group and session of ``root``, and of every process just stopped under it.

    Stored on the pause record. A child whose parent has died is reparented
    to init and is no longer found by walking parents, but it keeps this
    group and session, which is how a later end still names it.
    """
    groups: set[int] = set()
    sessions: set[int] = set()
    root_pgid = root_sid = None
    for pid in dict.fromkeys([root, *members]):
        try:
            pgid, sid = os.getpgid(pid), os.getsid(pid)
        except OSError:
            continue
        groups.add(pgid)
        sessions.add(sid)
        if pid == root:
            root_pgid, root_sid = pgid, sid
    found: dict[str, Any] = {"groups": sorted(groups), "sessions": sorted(sessions)}
    if root_pgid is not None:
        found["pgid"] = root_pgid
    if root_sid is not None:
        found["sid"] = root_sid
    return found


def _integers(values) -> set[int]:
    found = set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if value > 1:
            found.add(value)
    return found


def recorded_ownership(records: list[dict[str, Any]]) -> tuple[set[int], set[int]]:
    """Process groups and sessions named by pause records."""
    groups: set[int] = set()
    sessions: set[int] = set()
    for record in records:
        groups |= _integers([record.get("pgid"), *(record.get("groups") or ())])
        sessions |= _integers([record.get("sid"), *(record.get("sessions") or ())])
    return groups, sessions


def process_gone(pid: int) -> bool:
    """True when ``pid`` is not a live process. A permission error means it is."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _etime_seconds(text: str) -> int:
    try:
        days, clock = text.split("-", 1) if "-" in text else ("0", text)
        parts = [int(piece) for piece in clock.split(":")]
    except ValueError:
        return 0
    if len(parts) == 3:
        seconds = parts[0] * 3600 + parts[1] * 60 + parts[2]
    elif len(parts) == 2:
        seconds = parts[0] * 60 + parts[1]
    elif len(parts) == 1:
        seconds = parts[0]
    else:
        return 0
    return int(days) * 86400 + seconds


def stopped_processes() -> list[Stopped] | None:
    """Every process in state T. None when the snapshot could not be read.

    One ``ps``, and ``getsid`` only for the stopped rows: macOS ``ps`` prints
    the session column as 0. The command column is ``ucomm``, never argv.
    """
    if not _POSIX_CAPABLE:
        return []
    try:
        out = measured_run(
            ["ps", "-ax", "-o", "pid=,pgid=,stat=,etime=,ucomm="],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    found: list[Stopped] = []
    for line in out.stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) < 5 or not parts[2].startswith("T"):
            continue
        try:
            pid, pgid = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        if pid <= 1:
            continue
        try:
            sid = os.getsid(pid)
        except OSError:
            continue
        # maxsplit keeps the padding ps puts on ucomm; the fact wants the name.
        found.append(Stopped(pid, pgid, sid, _etime_seconds(parts[3]), parts[4].strip()[:32]))
    return found


def owned_stopped(
    records: list[dict[str, Any]], groups: set[int], sessions: set[int],
    snapshot: list[ProcInfo] | None = None,
) -> tuple[set[int], set[int]]:
    """Groups and sessions this pause may reap.

    A leader that is dead has not been reused. A leader that is alive is
    ours only when it is still the recorded process. Anything else shares
    the group with a runner, and killing the group would take the runner.
    """
    snapshot = list_all_processes() if snapshot is None else snapshot
    matched = {proc.pid for record in records if (proc := _record_process(record, snapshot)) is not None}
    return ({group for group in groups if process_gone(group) or group in matched},
            {session for session in sessions if process_gone(session) or session in matched})


def cont_kill(pids: set[int]) -> None:
    """SIGCONT, then SIGKILL. A stopped process keeps other signals pending."""
    for pid in pids:
        if pid <= 1:
            continue
        for sig in (signal.SIGCONT, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                break


def terminate_paused(records: list[dict[str, Any]]) -> None:
    """Continue, then kill, the recorded pids, their children, and stopped
    members of the groups and sessions this pause owns.

    Parent-pid walks miss a child that was reparented to init after its
    stopped parent died. The group stored at the stop still names it.
    Only state T is taken from a group, so a running leader that shares
    the group is not signalled.
    """
    if not records or not _POSIX_CAPABLE:
        return
    snapshot = list_all_processes()
    targets: set[int] = set()
    groups, sessions = recorded_ownership(records)
    for record in records:
        proc = _record_process(record, snapshot)
        if proc is None:
            continue
        targets.add(proc.pid)
        targets.update(item.pid for item in descendants(proc.pid, snapshot))
    owned_groups, owned_sessions = owned_stopped(records, groups, sessions, snapshot)
    if owned_groups or owned_sessions:
        rows = stopped_processes()
        if rows:
            targets.update(row.pid for row in rows if row.pgid in owned_groups or row.sid in owned_sessions)
    cont_kill(targets)


def release_all(outbox_dir: Path) -> list[dict[str, Any]]:
    """Continue, then terminate, what this pause stopped, and clear the record.

    A run ending while a pause record is still on disk has nobody left to
    resume it (spec step 5). SIGCONT alone leaves the work running, and a
    recorded pid that has already died leaves its stopped children in
    state T under init. This is the one call every terminal path makes,
    however the run ended.
    """
    if not _POSIX_CAPABLE:
        return []
    records = read_paused_record(outbox_dir)
    if not records:
        return []
    terminate_paused(records)
    clear_paused_record(outbox_dir)
    return records


def overdue_records(
    outbox_dir: Path, *, now: float | None = None,
) -> list[dict[str, Any]]:
    """Records whose `resumes_at` cap has passed — the heartbeat sweep's read.

    A stopped process past its cap is a leak, not a pause (spec step 5):
    the correspondent it was frozen for may have been answered ages ago by
    a resident that never got back to this particular call. Returns the
    overdue records only; does not itself resume or clear anything (the
    caller CONTs them and records the advisory, then calls `resume_pids`).
    """
    now = time.time() if now is None else now
    return [
        record for record in read_paused_record(outbox_dir)
        if float(record.get("resumes_at", 0)) < now
    ]


def describe_paused(records: list[dict[str, Any]]) -> str:
    """The boundary-line fragment's payload: `basename argv[0..1]`, joined.

    `argv[0..1]` per the spec — the command name plus its first argument,
    not the full line (a Bash tool call's command can be arbitrarily long
    and multi-line; the boundary line is one row on a chip bar).
    """
    names: list[str] = []
    for record in records:
        argv = str(record.get("argv", "")).strip()
        tokens = argv.split(None, 2)[:2]
        if not tokens:
            continue
        first = tokens[0].rsplit("/", 1)[-1]
        names.append(" ".join([first, *tokens[1:]]))
    return ", ".join(names)
