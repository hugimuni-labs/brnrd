"""A letter mid-call pauses the body's tool call, so the body decides now (4538).

A stopped child does not end the call: Claude Code waits on the wrapper
shell it spawned for each Bash call, so a SIGSTOP alone holds the call to
its own timeout (probed on 2.1.303). Killing that wrapper ends the call at
once, as an error, which the PostToolUseFailure hook turns into a boundary.
So the pause is: stop the work, keep its output (the shell unlinks the task
file when the call ends), kill the wrapper. Resume continues the work, now
detached, into the kept file; drop ends it. The exit status is lost.

A body folder opts in with a ``pause`` file: one regex matching the shell's
wrapper among the body's children. Without it nothing here runs.

A stopped process that holds the ledger lock freezes every writer, the loom
included (pause-deadlock, 2026-10-26). So a call whose work runs brnrd is
never paused, and ``free_lock`` resumes any paused call found holding it.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from brr import pause

# Unanswered, a pause resumes itself: a stopped process is a leak past this.
CAP = 600.0
# A call this young reaches its own boundary soon enough; pausing it costs
# the call's exit status for nothing.
MIN_AGE = 5.0
# Work that waits by spinning: a sleep, a watch, a shell loop. No letter lands
# inside one, which is what the loom's typed park is for.
POLL = re.compile(r"\bsleep\b|\bwatch\b|--watch\b|\b(?:while|until)\b.*\bdo\b", re.S)


def wrapper(folder: Path) -> re.Pattern | None:
    path = folder / "pause"
    return re.compile(path.read_text().strip()) if path.is_file() else None


def _stdout(pid: int) -> Path | None:
    if sys.platform.startswith("linux"):
        try:
            return Path(os.readlink(f"/proc/{pid}/fd/1"))
        except OSError:
            return None
    proc = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "1", "-Fn"],
                          capture_output=True, text=True, check=False)
    names = [line[1:] for line in proc.stdout.splitlines() if line.startswith("n")]
    return Path(names[0]) if names else None


def _keep(port: Path, pid: int) -> str:
    """A second name for the work's output file, in the room if the disk allows."""
    out = _stdout(pid)
    if out is None or not out.is_file():
        return ""
    for kept in (port / "paused" / f"{pid}.out", out.with_name(f"{out.name}.paused-{pid}")):
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.unlink(missing_ok=True)
            os.link(out, kept)
            return str(kept)
        except OSError:
            continue
    return ""


def pause_call(port: Path, body_pid: int, pattern: re.Pattern, since: float) -> list[dict]:
    """Pause each foreground call of the body begun after its last boundary.

    A call begun before it (a background task) already returned and is left
    running. Returns the records written; none when a pause is in effect.
    """
    if not hasattr(signal, "SIGSTOP") or pause.read_paused_record(port):
        return []
    procs, now = pause.list_all_processes(), time.time()
    records = []
    for shell in procs:
        if (shell.ppid != body_pid or not pattern.search(shell.command) or shell.started_at is None
                or shell.started_at <= since or now - shell.started_at < MIN_AGE):
            continue
        work = [p for p in procs if p.ppid == shell.pid]
        # A brnrd verb takes the ledger lock: stopped, it would hold every writer.
        if not work or any(pause._looks_like_brnrd(p.command) for p in pause.descendants(shell.pid, procs)):
            continue
        stopped: dict[int, list[int]] = {}
        for child in work:
            stopped[child.pid] = []
            for proc in pause._subtree_deepest_first(child, pause.descendants(child.pid, procs)):
                try:
                    os.kill(proc.pid, signal.SIGSTOP)
                except (ProcessLookupError, PermissionError):
                    pass
                else:
                    stopped[child.pid].append(proc.pid)
        kept = _keep(port, work[0].pid)
        try:
            os.kill(shell.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # The call ended on its own meanwhile: let its work go on.
            for child in work:
                pause._signal_with_subtree(child.pid, signal.SIGCONT, procs)
            continue
        records += [{"pid": child.pid, "argv": child.command, "started_at": child.started_at,
                     "stopped_at": now, "resumes_at": now + CAP, "output": kept,
                     "stopped": pause._stopped_members(stopped[child.pid], procs),
                     **pause.stopped_identity(child.pid, stopped[child.pid])} for child in work]
    if records:
        pause.write_paused_record(port, records)
    return records


def _openers(path: Path, pids: set[int]) -> set[int]:
    """Which of ``pids`` have ``path`` open; all of them when that cannot be read."""
    if sys.platform.startswith("linux"):
        target, found = os.path.realpath(path), set()
        for pid in pids:
            try:
                fds = os.listdir(f"/proc/{pid}/fd")
            except OSError:
                continue
            for fd in fds:
                try:
                    if os.readlink(f"/proc/{pid}/fd/{fd}") == target:
                        found.add(pid)
                        break
                except OSError:
                    continue
        return found
    try:
        proc = subprocess.run(["lsof", "-t", str(path)], capture_output=True, text=True,
                              check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return pids
    return pids & {int(token) for token in proc.stdout.split() if token.isdigit()}


def free_lock(ports, lock: Path) -> dict[Path, list[dict]]:
    """Resume each paused call whose work has ``lock`` open, by port.

    Holding or waiting, a stopped opener keeps the lock from whoever waits
    next; an early resume costs the body only its chance to drop the call.
    """
    trees = {(port, int(record.get("pid", -1))): None for port in ports
             for record in pause.read_paused_record(port)}
    if not trees:
        return {}
    procs = pause.list_all_processes()
    for port, pid in trees:
        trees[port, pid] = {pid, *(p.pid for p in pause.descendants(pid, procs))}
    openers = _openers(lock, set().union(*trees.values()))
    resumed: dict[Path, list[dict]] = {}
    for (port, pid), tree in trees.items():
        if tree & openers:
            resumed.setdefault(port, []).extend(pause.resume_pids(port, only_pid=pid))
    return resumed


def describe(records: list[dict]) -> str:
    """The jack's ``paused:`` line, or nothing."""
    if not records:
        return ""
    outputs = sorted({r["output"] for r in records if r.get("output")})
    where = f"; its output goes on into {', '.join(outputs)}" if outputs else ""
    head = (f"paused: {pause.describe_paused(records)} · a letter arrived, so your call returned early "
            f"with its work stopped, not lost{where}. ")
    if any(POLL.search(str(r.get("argv", ""))) for r in records):
        from .waits import GRAMMAR
        return head + ("It is a sleep or poll loop, and no letter lands inside one: `brnrd runtime drop` "
                       "it, answer the letter, then hand the wait to the loom: `expect <" + GRAMMAR + ">`, "
                       "or for a command you were polling `sense <name> -- <cmd>` and `expect sense:<name>`; "
                       "then stop, and the loom's letter wakes you when it comes true. "
                       f"Unanswered, it resumes in {CAP / 60:.0f} min.")
    return head + ("`brnrd runtime resume` lets it finish in the background (its exit status is gone); "
                   f"`brnrd runtime drop` ends it. Unanswered, it resumes in {CAP / 60:.0f} min.")
