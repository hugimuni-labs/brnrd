"""Processes still running in the body's own session, listed at the stop gate.

A body's stop is held while its session still runs processes it started. Each
is listed with its pid, age and trimmed command, then one paste-ready command
ends them all and one ends the first and starts the same command as a declared
job (``brnrd runtime job --wish <w-id> -- <command>``; a job runs in its own
session and parks the wish on its exit marker). Jobs and senses run in their
own sessions, so they are not in the body's and are left out.

The body's session is read from the ``body.started`` fact of this strand and
generation, verified live by its recorded ``lstart`` and the room's ``.body``
lock. A process is listed when its session is that body's session, or the
session of a direct child of the body that leads its own (a tool shell still
running). The hook's own process chain is skipped, and a failed check shows
nothing: a broken check never holds every stop.
"""

from __future__ import annotations

import os
import shlex
import time

from brr import pause

from .ended import COMMAND


def _age(started_at: float | None, now: float) -> str:
    """A process's age, short enough for one line."""
    if started_at is None:
        return "?"
    seconds = max(0, int(now - started_at))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _command_text(command: str) -> str:
    """The command trimmed to ``ended.py``'s command length, one line."""
    text = " ".join(command.split())
    return text if len(text) <= COMMAND else text[:COMMAND] + "…"


def body_pid(room, strand: str, gen: int | None, facts=None) -> int | None:
    """The live body's pid (its session id), or None when it is not proven."""
    from .home import home_of_room
    from .ledger import read_facts
    from .loom import _ps_field, body_alive

    if not strand or not body_alive(room):
        return None
    try:
        home = home_of_room(room)
    except ValueError:
        return None
    if facts is None:
        facts = read_facts(home)
    start = None
    for fact in reversed(facts):
        if fact.kind != "body.started" or fact.data.get("strand") != strand:
            continue
        if gen is not None and fact.data.get("gen") != gen:
            continue
        start = fact
        break
    if start is None:
        return None
    try:
        pid = int(start.data.get("pid"))
    except (TypeError, ValueError):
        return None
    if pid <= 1 or pause.process_gone(pid):
        return None
    recorded = str(start.data.get("lstart") or "")
    if recorded and _ps_field(pid, "lstart") != recorded:
        return None
    return pid


def _zombie(pid: int) -> bool:
    from .loom import _ps_field

    state = _ps_field(pid, "stat")
    return bool(state) and state.upper().startswith("Z")


def members(body: int, procs) -> list:
    """``procs`` still running in the body's session, its own hook chain left out."""
    by_pid = {p.pid: p for p in procs}
    try:
        own = os.getsid(body)
    except OSError:
        return []
    sessions = {own}
    for proc in procs:
        if proc.ppid != body or proc.pid <= 1:
            continue
        try:
            sid = os.getsid(proc.pid)
        except OSError:
            continue
        if sid == proc.pid and sid != own:
            sessions.add(sid)  # a shell the body spawned, still running in its own session
    # The hook's own chain: its ancestors up to the body, and its descendants below us.
    skip = {body}
    chain: set[int] = set()
    cur = os.getpid()
    while cur and cur != body and cur not in chain:
        chain.add(cur)
        parent = by_pid.get(cur)
        cur = parent.ppid if parent else 0
    skip |= chain
    grew = True
    while grew:
        grew = False
        for proc in procs:
            if proc.pid not in skip and proc.ppid in skip and proc.ppid != body:
                skip.add(proc.pid)
                grew = True
    found = []
    for proc in procs:
        if proc.pid <= 1 or proc.pid in skip:
            continue
        try:
            sid = os.getsid(proc.pid)
        except OSError:
            continue
        if sid in sessions:
            found.append(proc)
    found.sort(key=lambda p: (p.started_at is None, p.started_at or 0.0, p.pid))
    return found


def _open_wish(room, facts, hint: str = "") -> str:
    """An open wish of this room's thread to park a job on, or empty."""
    from .lifecycle import own_thread
    from .wishes import wishes

    try:
        thread = own_thread(room)
    except Exception:
        thread = hint
    if not thread:
        return ""
    for wish in wishes(facts).values():
        if wish.open and wish.thread == thread:
            return wish.id
    return ""


def _job_command(proc, wish_id: str) -> str:
    try:
        argv = shlex.split(proc.command)
    except ValueError:
        argv = proc.command.split()
    if not argv:
        argv = [proc.command]
    return shlex.join(["brnrd", "runtime", "job", "--wish", wish_id, "--", *argv])


def section(room, strand: str, gen: int | None, *, now: float | None = None) -> str:
    """The stop gate's section for the body's session, or empty when it is clean."""
    from .home import home_of_room
    from .ledger import read_facts

    try:
        home = home_of_room(room)
        facts = read_facts(home)
    except ValueError:
        return ""
    pid = body_pid(room, strand, gen, facts)
    if pid is None:
        return ""
    procs = pause.list_all_processes()
    found = [p for p in members(pid, procs)
             if not pause.process_gone(p.pid) and not _zombie(p.pid)]
    if not found:
        return ""
    stamp = time.time() if now is None else now
    lines = ["still running in this body's session (jobs and senses run in their own sessions, not listed):"]
    for proc in found:
        lines.append(f"- pid {proc.pid} · {_age(proc.started_at, stamp)} · {_command_text(proc.command)}")
    lines.append("end them all: `kill " + " ".join(str(p.pid) for p in found) + "`")
    first = found[0]
    wish = _open_wish(room, facts, os.environ.get("BRNRD_THREAD") or "")
    if wish:
        lines.append(f"keep one as a job (ends pid {first.pid} and starts its command in its own session):"
                     f" `kill {first.pid} && {_job_command(first, wish)}`")
    else:
        lines.append("keep one as a job: no open wish on this thread to park it on; the verb is"
                     f" `brnrd runtime job --wish <w-id> -- {_command_text(first.command)}`")
    return "\n".join(lines)
