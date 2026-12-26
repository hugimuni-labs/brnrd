"""Processes still running for the body, listed at the stop gate.

A body's stop is held while processes it started still run. Each is listed
with its pid, age and trimmed command, then one paste-ready command ends them
all and one ends the first and starts the same command as a declared run
(``brnrd runtime run -- <command>``; a run lives in its own session and the
stop hook holds and reports its end). Runs and old senses run in their own
sessions, so they are left out by the pids and sessions the ledger records
for them.

A process is the body's when any of these holds:
- its parent chain reaches the live body pid recorded at ``body.started`` for
  this strand and generation (proven by its recorded ``lstart`` and the room's
  ``.body`` lock);
- its session is the body's session, or the session of a live direct child of
  the body that leads its own (a tool shell still running);
- it was orphaned to init (ppid 1) no earlier than the body started, and its
  environment carries ``BRNRD_ROOM=<room>`` or its working directory is inside
  the room. Claude runs every Bash call as ``zsh -c`` in its own session: when
  the call returns, a ``nohup sleep &`` it started is orphaned with a dead
  session leader, so only its environment or its cwd still names the body.

A gate holder is the process a slot record names (``holder`` in
``slot-<n>.json``), never a command line that happens to contain the word.
It is left out while the pid it watches is still alive, or that pid is a run
this body recorded: ending the holder frees a slot the command still uses.
A holder whose watched process is gone, and was not such a run, stays listed.
It is what keeps the slot, and nothing of this body is using it.

The hook's own process chain is skipped, and so is every other hook of this
body still running, such as a delegate's ``subagent-stop`` carrying its report:
the room's jack script records its pid as it starts (``hooks``). A failed read
shows nothing: a broken check never holds every stop. A body folder's ``helpers`` file names
its harness's own long-lived helpers (basenames or globs, e.g. codex's
``codex-code-mode-host``); those and their descendants are left out. So are
Claude Code's own per-call keep-awake timers: a ``caffeinate`` started by the
engine host process, or any ``caffeinate`` with ``-t`` of 300 seconds or less.
"""

from __future__ import annotations

import fnmatch
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from brr import pause

from .ended import COMMAND

# Under a room's ``port``: one empty file per hook, named by its pid (``loom._write_jack``).
HOOKS = "hooks"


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


def _body(facts, room, strand: str, gen: int | None) -> tuple[int, float | None, str] | None:
    """The live body's pid, start time and shell, or None when not proven."""
    from .home import home_of_room
    from .loom import _ps_field, body_alive

    if not strand or not body_alive(room):
        return None
    try:
        home_of_room(room)
    except ValueError:
        return None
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
    when = None
    try:
        when = datetime.fromisoformat(str(start.at)).timestamp()
    except (TypeError, ValueError):
        pass
    return pid, when, str(start.data.get("shell") or "")


def _zombie(pid: int) -> bool:
    from .loom import _ps_field

    state = _ps_field(pid, "stat")
    return bool(state) and state.upper().startswith("Z")


def _under(path: str, room: Path) -> bool:
    """True when ``path`` is the room or lies inside it (literal or resolved)."""
    try:
        got = Path(path)
    except (TypeError, ValueError):
        return False
    for base in (room, room.resolve()):
        try:
            got.relative_to(base)
            return True
        except ValueError:
            continue
    return False


def _room_tokens(room: Path) -> set[str]:
    return {str(room), str(room.resolve())}


def _env_pids(candidates: list[int], room: Path) -> set[int]:
    """Candidate pids whose environment carries ``BRNRD_ROOM`` for this room."""
    if not candidates:
        return set()
    wanted = {int(pid) for pid in candidates}
    tokens = _room_tokens(room)
    if not sys.platform.startswith("linux"):
        # One read: on macOS ps -E exposes the environment of same-user processes
        # that are not platform binaries (about 40-50 ms for 8 Claude bodies).
        try:
            out = subprocess.run(
                ["ps", "-axE", "-o", "pid=,command="], capture_output=True, text=True,
                timeout=5, check=False, env={**os.environ, "LC_ALL": "C"})
        except (OSError, subprocess.TimeoutExpired):
            return set()
        if out.returncode != 0:
            return set()
        found = set()
        for line in out.stdout.splitlines():
            pid_text, _, rest = line.lstrip().partition(" ")
            if not pid_text.isdigit():
                continue
            pid = int(pid_text)
            if pid in wanted and any(f"BRNRD_ROOM={token}" in rest for token in tokens):
                found.add(pid)
        return found
    found = set()
    for pid in wanted:
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError:
            continue
        if any(f"BRNRD_ROOM={token}".encode() in raw.split(b"\0") for token in tokens):
            found.add(pid)
    return found


def _cwd_pids(candidates: list[int], room: Path) -> set[int]:
    """Candidate pids whose working directory lies inside the room."""
    if not candidates:
        return set()
    wanted = [int(pid) for pid in candidates]
    if sys.platform.startswith("linux"):
        found = set()
        for pid in wanted:
            try:
                path = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                continue
            if _under(path, room):
                found.add(pid)
        return found
    # One lsof over the candidates (about 50 ms for sixty pids).
    try:
        out = subprocess.run(
            ["lsof", "-a", "-d", "cwd", "-p", ",".join(str(pid) for pid in wanted), "-Fn"],
            capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    found = set()
    current = None
    for line in out.stdout.splitlines():
        if line.startswith("p"):
            current = int(line[1:]) if line[1:].isdigit() else None
        elif line.startswith("n") and current is not None and _under(line[1:], room):
            found.add(current)
    return found


def _recorded_outsiders(home, strand: str, facts) -> set[int]:
    """Pids of jobs, senses and declared runs this room started: their own sessions are left out."""
    pids: set[int] = set()
    try:
        install = home.install_id()
    except Exception:
        install = None
    for fact in facts:
        if fact.kind == "wish.read" and fact.by == f"strand:{strand}":
            job = (fact.data.get("wait") or {}).get("job")
            if isinstance(job, dict) and job.get("install") == install:
                try:
                    pid = int(job.get("pid"))
                except (TypeError, ValueError):
                    pid = 0
                if pid > 1:
                    pids.add(pid)
        elif fact.kind in {"sense", "run"}:
            data = fact.data
            if data.get("install") not in (None, install):
                continue
            try:
                pid = int(data.get("pid"))
            except (TypeError, ValueError):
                pid = 0
            if pid > 1:
                pids.add(pid)
    return pids


def _basename(command: str) -> str:
    text = command.strip()
    if not text:
        return ""
    return os.path.basename(text.split(None, 1)[0].strip("\"'"))


def _short_timer(command: str) -> bool:
    """True for a caffeinate call whose own ``-t`` timeout is 300 seconds or less."""
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = command.split()
    for index, word in enumerate(argv[1:], 1):
        value = None
        if word == "-t" and index + 1 < len(argv):
            value = argv[index + 1]
        elif word.startswith("-t") and len(word) > 2:
            value = word[2:]
        if value is not None:
            try:
                return int(value) <= 300
            except ValueError:
                return False
    return False


def _host_timers(procs, body: int) -> set[int]:
    """Claude Code's own keep-awake timers: a caffeinate its host starts per tool call
    (parent is the engine host process, the body pid), or any caffeinate with ``-t`` <= 300 s."""
    found = set()
    for proc in procs:
        if proc.pid <= 1 or _basename(proc.command) != "caffeinate":
            continue
        if proc.ppid == body or _short_timer(proc.command):
            found.add(proc.pid)
    return found


def _descendants(procs, roots: set[int], allow=None) -> set[int]:
    """Pids of ``procs`` descended from ``roots``, ``roots`` included."""
    found = set(roots)
    grew = True
    while grew:
        grew = False
        for proc in procs:
            if proc.pid <= 1 or proc.pid in found or proc.ppid not in found:
                continue
            if allow is not None and not allow(proc):
                continue
            found.add(proc.pid)
            grew = True
    return found


def _sid(pid: int, outsiders: set[int]) -> int | None:
    """``pid``'s session id, or None when unreadable or in an outsider's session or group."""
    try:
        sid = os.getsid(pid)
        pgid = os.getpgid(pid)
    except OSError:
        return None
    if sid in outsiders or pgid in outsiders:
        return None
    return sid


def _helper_tree(procs, patterns) -> set[int]:
    """Pids of declared harness helpers and everything descended from them."""
    if not patterns:
        return set()
    found = {p.pid for p in procs if p.pid > 1
             and any(fnmatch.fnmatchcase(_basename(p.command), pat) for pat in patterns)}
    return _descendants(procs, found)


def _descends(proc, body: int, by_pid, skip: set[int]) -> bool:
    """True when the parent chain reaches ``body`` without passing the hook's own chain."""
    ancestor, depth = proc.ppid, 0
    while ancestor and ancestor != 1 and depth < 64:
        if ancestor == body:
            return True
        if ancestor in skip:
            return False
        parent = by_pid.get(ancestor)
        ancestor = parent.ppid if parent else 0
        depth += 1
    return False


def hooks(room, procs) -> set[int]:
    """Pids of the hooks the loom's jack script started for this room and that still run.

    A mark whose process is gone is removed. A process begun after its mark was written took
    a reused pid, so it is no hook."""
    by_pid = {p.pid: p for p in procs}
    found: set[int] = set()
    try:
        marks = list((Path(room) / "port" / HOOKS).iterdir())
    except OSError:
        return found
    for mark in marks:
        if not mark.name.isdigit():
            continue
        proc = by_pid.get(int(mark.name))
        try:
            if proc is None:
                # Not in the snapshot: gone, or started since it was taken.
                if pause.process_gone(int(mark.name)):
                    mark.unlink(missing_ok=True)
            # The kernel's start time is read to a clock tick, the mark's to a nanosecond.
            elif proc.started_at is None or proc.started_at <= mark.stat().st_mtime + 0.05:
                found.add(proc.pid)
            else:
                mark.unlink(missing_ok=True)
        except OSError:
            continue
    return found


def _run_pids(home, strand: str, facts) -> set[int]:
    """Pids of runs this body recorded. A holder watching one is not a stray."""
    try:
        install = home.install_id()
    except Exception:
        install = None
    pids: set[int] = set()
    for fact in facts:
        if fact.kind != "run":
            continue
        data = fact.data
        if data.get("strand") != strand or data.get("install") not in (None, install):
            continue
        try:
            pid = int(data.get("pid"))
        except (TypeError, ValueError):
            continue
        if pid > 1:
            pids.add(pid)
    return pids


def _spared_holders(found, run_pids: set[int]) -> set[int]:
    """Holders the section must not offer to kill.

    The slot record names the holder and the pid it watches. A reused pid,
    started after ``since``, is not that holder. A holder stays out while the
    watched pid is alive, or is one of ``run_pids``. A lingerer of anything
    else stays in the list: the slot it keeps has nobody behind it."""
    from .gate import _who, folder

    by_pid = {proc.pid: proc for proc in found}
    if not by_pid:
        return set()
    try:
        records = list(folder().glob("slot-*.json"))
    except OSError:
        return set()
    spared: set[int] = set()
    for path in records:
        data = _who(path)
        try:
            holder = int(data.get("holder"))
            watched = int(data.get("pid"))
            since = float(data.get("since"))
        except (TypeError, ValueError):
            continue
        proc = by_pid.get(holder)
        if proc is None or watched <= 1:
            continue
        if proc.started_at is not None and proc.started_at > since + 1.0:
            continue
        if pause.process_gone(watched) and watched not in run_pids:
            continue
        spared.add(holder)
    return spared


def members(body: int, procs, *, room=None, excluded=(), body_start: float | None = None,
            helper_patterns=(), hooks=(), run_pids=()) -> list:
    """``procs`` still running for the body, its hook chains and jobs/senses left out."""
    by_pid = {p.pid: p for p in procs}
    try:
        own = os.getsid(body)
    except OSError:
        return []
    # Each hook's chain, ours first: its ancestors up to the body (an engine's translator
    # may start the jack), and its descendants.
    chain: set[int] = set()
    for hook in (os.getpid(), *hooks):
        cur = hook
        while cur and cur != body and cur not in chain:
            chain.add(cur)
            parent = by_pid.get(cur)
            cur = parent.ppid if parent else 0
    skip = {body} | _descendants(procs, chain)
    outsiders = {int(pid) for pid in excluded if str(pid).isdigit() and int(pid) > 1}
    outsiders |= _helper_tree(procs, helper_patterns or ())
    timers = _host_timers(procs, body)
    blocked = skip | outsiders | timers | _descendants(procs, timers)
    sessions = {own}
    for proc in procs:
        if proc.ppid != body or proc.pid <= 1 or proc.pid in blocked:
            continue
        try:
            sid = os.getsid(proc.pid)
        except OSError:
            continue
        if sid == proc.pid and sid != own:
            sessions.add(sid)  # a shell the body spawned, still running in its own session
    found: dict[int, object] = {}
    for proc in procs:
        if proc.pid <= 1 or proc.pid in blocked:
            continue
        sid = _sid(proc.pid, outsiders)
        if sid is not None and (sid in sessions or _descends(proc, body, by_pid, skip)):
            found[proc.pid] = proc
    if room is not None:
        # Orphans: a tool shell ran a command in its own session and exited, leaving
        # the command reparented to init. Its environment or its cwd still names the room.
        candidates = []
        for proc in procs:
            if proc.pid <= 1 or proc.pid in found or proc.pid in blocked or proc.ppid != 1:
                continue
            if proc.started_at is None or (body_start is not None and proc.started_at < body_start - 1.0):
                continue
            if _sid(proc.pid, outsiders) is None:
                continue
            candidates.append(proc)
        if candidates:
            pids = [p.pid for p in candidates]
            owned = _env_pids(pids, Path(room))
            rest = [pid for pid in pids if pid not in owned]
            if rest:
                owned |= _cwd_pids(rest, Path(room))
            for proc in candidates:
                if proc.pid in owned:
                    found[proc.pid] = proc
        # Children of anything found (for example of an orphan) are the body's too.
        grown = _descendants(procs, set(found),
                             allow=lambda p: p.pid not in blocked and _sid(p.pid, outsiders) is not None)
        found = {pid: by_pid[pid] for pid in grown}
    out = list(found.values())
    out.sort(key=lambda p: (p.started_at is None, p.started_at or 0.0, p.pid))
    pids: set[int] = set()
    for pid in run_pids:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            continue
        if pid > 1:
            pids.add(pid)
    spared = _spared_holders(out, pids)
    if spared:
        out = [proc for proc in out if proc.pid not in spared]
    return out


def _run_command(proc) -> str:
    try:
        argv = shlex.split(proc.command)
    except ValueError:
        argv = proc.command.split()
    if not argv:
        argv = [proc.command]
    return shlex.join(["brnrd", "runtime", "run", "--", *argv])


def section(room, strand: str, gen: int | None, *, now: float | None = None) -> str:
    """The stop gate's section for the body's session, or empty when it is clean."""
    from .home import home_of_room
    from .ledger import read_kinds

    try:
        home = home_of_room(room)
        facts = read_kinds(home, ("body.started", "wish.read", "sense", "run"))
    except ValueError:
        return ""
    info = _body(facts, room, strand, gen)
    if info is None:
        return ""
    pid, body_start, shell = info
    excluded = _recorded_outsiders(home, strand, facts)
    from .adapters import helpers
    patterns = helpers(home, shell) if shell else ()
    procs = pause.list_all_processes()
    found = [p for p in members(pid, procs, room=room, excluded=excluded, body_start=body_start,
                                helper_patterns=patterns, hooks=hooks(room, procs),
                                run_pids=_run_pids(home, strand, facts))
             if not pause.process_gone(p.pid) and not _zombie(p.pid)]
    if not found:
        return ""
    stamp = time.time() if now is None else now
    lines = ["still running in this body's session (runs run in their own sessions, not listed):"]
    for proc in found:
        lines.append(f"- pid {proc.pid} · {_age(proc.started_at, stamp)} · {_command_text(proc.command)}")
    lines.append("end them all: `kill " + " ".join(str(p.pid) for p in found) + "`")
    first = found[0]
    lines.append(f"keep one as a run (ends pid {first.pid} and starts its command in its own session):"
                 f" `kill {first.pid} && {_run_command(first)}`")
    return "\n".join(lines)
