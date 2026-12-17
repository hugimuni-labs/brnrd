"""Every process the loom ends, written down: one ``process.ended`` fact each.

The cleanup ends a body's group at its exit (``_collect_exit``, ``_end_group``),
a dead room's processes at the reap (``_end_members``) and a job's session
(``_end_room_jobs``). Each process taken gets its own fact: pid, the first 120
characters of the command, its age in seconds when known, the path that ended
it (exit, timeout, reap, job), its strand, and whether it was in state T when
the loom signalled it. At most ``CAP`` facts are written a pass, so a mass
kill cannot flood the ledger.
"""

from __future__ import annotations

from brr.daemon2.facts import Fact

#: Most ``process.ended`` facts one pass writes; the rest of that kill is not named.
CAP = 50
#: The command is cut here, so one long argv cannot bloat the ledger.
COMMAND = 120
#: The four ways the loom ends a process: a body's own exit, a timeout or
#: stop-grace signal, the room reap, or a job session reaped with its room.
PATHS = ("exit", "timeout", "reap", "job")


def rows(snapshot, pids, *, path: str, strand: str, stopped: set[int], now: float) -> list[dict]:
    """One fact's data per pid, in pid order; a pid with no snapshot row gets no fact.

    ``snapshot`` is the ``brr.pause.list_all_processes`` read taken before the
    kill, so command and start time are what the process was when it was ended.
    """
    by_pid = {proc.pid: proc for proc in snapshot}
    found = []
    for pid in sorted(set(pids)):
        proc = by_pid.get(pid)
        if proc is None:
            continue
        data = {"pid": pid, "command": proc.command[:COMMAND], "path": path,
                "strand": strand, "stopped": pid in stopped}
        if proc.started_at is not None:
            data["age"] = max(0, int(now - proc.started_at))
        found.append(data)
    return found


def write(home, found: list[dict], budget: int = CAP) -> int:
    """Append up to ``budget`` facts, one per process; return how many were written."""
    if home is None or budget <= 0:
        return 0
    from .ledger import append
    by = f"loom:{home.install_id()}"
    written = 0
    for data in found:
        if written >= budget:
            break
        append(home, Fact(kind="process.ended", by=by, data=data))
        written += 1
    return written
