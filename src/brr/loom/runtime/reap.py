"""``Reaper``: rooms and loom files nothing needs any more, removed with a fact each.

A room goes only when the ledger and git both show its work is held
elsewhere: its last gen released and drained at least ``FINISHED_AGE`` (a day)
ago, no
body holding ``room/.body``, nothing in ``port/out``, no live lease naming it
``parent``, nothing at its root but plumbing and checkouts, and ``leftovers`` empty (self commits on home self's main, repo
commits on their declared source, no dirty paths). A room failing any check
is kept, and the reason is logged. ``self.broken-*`` asides go ``BROKEN_AGE``
after the ``room.repaired`` that made them, ``.self-clone-*`` once their pid is
dead. Each removal writes ``room.reaped`` first, with the bytes and branch
heads it held; a path still on disk under such a fact is finished next pass.
Before any removal, a clone elsewhere under ``rooms/`` that borrows objects
from the path through ``objects/info/alternates`` (a ``git clone --shared``)
is repacked to hold its own and its line dropped (``unlend``); a borrower
that cannot be keeps the path.
A kept room still loses each code clone (a checkout other than self) once
``clone_kept`` finds no reason: one ``clone:<strand>/<name>`` converge want
each, ``CLONE_AGE`` after release; self and port stay until the room goes.
A strand whose thread is settled (closed on main, no open wish) skips both
ages and the latest-strand keep: its room goes once released and drained, and
a wish that reopens the thread wakes it into a fresh room.
``loom.log`` rotates at ``LOG_MAX`` to three generations. Scar receipts are
compacted to their rolling window at most daily. Free space counts
what macOS purges on demand (``important``); below the disk floor
``disk`` raises, so the guard opens a degradation, and the pass runs at once;
a pass that ends still under the floor prunes the package caches (``PRUNE``)
and writes ``loom.pruned`` with the bytes it freed, which the gauge shows.
The same pass kills a stopped process whose body is gone. Ownership is the
process group or session recorded when the call was paused, or the session
of a ``body.started`` pid that died inside ``STARTED_AGE``. A member of that
session is taken only when it is no older than the fact. A live body's stopped
call, and any process the loom did not record, is left alone. Each kill
writes ``loom.stopped`` with the pid, its age and its command name.
The pass runs off the loop: ``leftovers`` fetches into every room it reads.
A tree is removed in a niced child, so the walk is not this process's CPU and
does not hold its GIL; a child that cannot be spawned raises, which the pass
already logs, and errors inside the walk stay ignored. One pass reads the
ledger once, and ``leftovers`` reuses that list and its fold. A checkout the
room and a clone both judge is read twice: a file written between the two
looks is work the second look has to see.

Loose files and leftovers are work a body left: ``left`` lists them for the
jack, which shows them at every boundary and blocks the stop on them. A room
kept for them anyway goes to inbox in one notice per new room, and its thread
reads the reason at wake (``KEPT``). ``reap <strand> --force --why`` clears one
a body has settled; every other reason still keeps it.
"""

from __future__ import annotations

import fcntl

import argparse
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

EVERY = 3600
ROOM_AGE = 7 * 86400
# A finished room goes after a day, checkout or none (decision 3, 2026-12-07).
# ``ROOM_AGE`` stays the window for a stopped-process fact, which must outlive the
# room.
FINISHED_AGE = 86400
# A body.started fact older than this does not name a session the sweep may
# kill. A room is removed on the pass after its age from release, and this pass
# is hourly, so a fact older than STARTED_AGE has outlived every room that could
# still hold the body's pause file. The ledger keeps the pid for months, and
# macOS reuses pids under 100000 inside that longer life.
STARTED_AGE = ROOM_AGE + EVERY
CLONE_AGE = 2 * 86400
BROKEN_AGE = 14 * 86400
LOG_MAX = 20 * 1024 * 1024
LOG_KEEP = 3
# Profiler dumps (loom/samples/*.collapsed|heap) are debugging history nothing reads;
# 831 of them reached 87 MB. The newest N stay, the rest go with a pass.
SAMPLES_KEEP = 50
FLOOR_BYTES = 5 * 1024 ** 3
# What the loom and the harness put at a room's root; checkouts are read by leftovers.
# lib/ holds links into a person's own folders; nothing here follows a link.
#: ``.agents`` is agy's room hook folder, as ``.claude`` is Claude's, and ``.vibe``
#: is Vibe's: plumbing, never a loose leftover at the room's root (it would hold
#: every agy or vibe stop).
PLUMBING = {"self", "port", ".body", ".starting", ".claude", ".agents", ".vibe", ".pytest-tmp", "delegates", "lib", "tmp"}
# Scratch dirs a body leaves at the root that nobody settles: loose, but never a reason to keep.
DISPOSABLE = {"shots", "runs", "cache-probes", "scratch"}
# Reasons only a body can settle; the rest are the loom's or time's.
BODY_REASONS = ("loose files", "leftovers in", "a stash in")
KEPT = "loom/reap-kept.json"
# The last reap pass's room count and the bytes ``size`` measured for ``rooms/``.
# The board reads this. It does not walk ``rooms/`` on a render.
ROOMS_MEASURED = "loom/rooms.json"
# Scratch an attempt's end moved out of its room, until ``rm`` has deleted it.
SCRATCH_ASIDE = "loom/scratch"
# A move aside takes moments; what is still there after this lost its ``rm``.
SCRATCH_AGE = 3600
# Bounds the scratch probe the way the adoption probe bounds ``busy``.
SCRATCH_PROBE = 5
# Caches a tool rebuilds on its next install; each runs only where its binary is on PATH.
PRUNE = (("uv", "cache", "prune"), ("npm", "cache", "verify"), ("pip", "cache", "purge"))
PRUNE_TIMEOUT = 600
REPACK_TIMEOUT = 900
# Runs in the child after exec. ``preexec_fn`` is unsafe in a process that has
# other threads, and this one does: the loop, the board, the sampler.
_DELETE_TREE = (
    "import os, shutil, sys\n"
    "try:\n"
    "    os.nice(19)\n"
    "except OSError:\n"
    "    pass\n"
    "shutil.rmtree(sys.argv[1], ignore_errors=True)\n"
)


class DiskFloor(Exception):
    """Free space under the floor; ``grade`` counts the halvings of the floor it is below."""

    def __init__(self, free: int, least: int, plain: int | None = None, swap: str = ""):
        held = f" ({plain >> 20} MB before macOS purges)" if plain is not None and plain != free else ""
        super().__init__(f"{free >> 20} MB free on the home's volume{held}, under the floor of {least >> 20} MB{swap}")
        self.grade, mark = 0, least // 2
        while free < mark and self.grade < 8:
            self.grade, mark = self.grade + 1, mark // 2


def _seconds(at: str) -> float:
    return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()


_UNREAD = object()


def _port_mtime(room: Path) -> float | None:
    """The room's port mtime: a body's recorded end when the ledger has no body.exited fact."""
    try:
        return (room / "port").stat().st_mtime
    except OSError:
        return None


def size(path: Path) -> int:
    total = 0
    for root, dirs, files in os.walk(path):
        for name in files + dirs:
            try:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
            except OSError:
                pass
    return total


def heads(path: Path) -> dict[str, dict[str, str]]:
    """Every checkout's branch tips under ``path``, so the fact says what was there."""
    from .selfrepo import git
    found = {}
    for checkout in [path, *sorted(p for p in path.iterdir() if p.is_dir() and not p.is_symlink())]:
        if not (checkout / ".git").exists():
            continue
        out = git(checkout, "for-each-ref", "--format=%(refname:short) %(objectname)",
                  "refs/heads", check=False).stdout
        found[str(checkout.relative_to(path)) or "."] = dict(
            line.split(" ", 1) for line in out.splitlines() if " " in line)
    return found


def important(path: Path) -> int | None:
    """Bytes macOS frees for an important write at ``path``, purgeable space (local snapshots, caches) counted; None off macOS."""
    if sys.platform != "darwin":
        return None
    try:
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
        cf.CFURLCreateFromFileSystemRepresentation.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
        cf.CFURLCopyResourcePropertyForKey.restype = ctypes.c_bool
        cf.CFURLCopyResourcePropertyForKey.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        key = ctypes.c_void_p.in_dll(cf, "kCFURLVolumeAvailableCapacityForImportantUsageKey")
        raw = os.fsencode(path)
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), True)
        if not url:
            return None
        try:
            value, out = ctypes.c_void_p(), ctypes.c_int64()
            if not cf.CFURLCopyResourcePropertyForKey(url, key, ctypes.byref(value), None) or not value.value:
                return None
            try:
                return out.value if cf.CFNumberGetValue(value, 4, ctypes.byref(out)) and out.value > 0 else None  # 4: kCFNumberSInt64Type
            finally:
                cf.CFRelease(value)
        finally:
            cf.CFRelease(url)
    except (OSError, AttributeError, ValueError):
        return None


def space(path: Path) -> tuple[int, int, int]:
    """``(free, plain, total)``: ``free`` counts what macOS purges on demand, ``plain`` is statvfs's free."""
    usage = shutil.disk_usage(path)
    return max(usage.free, important(path) or 0), usage.free, usage.total


SWAP_SHARE = 0.25
#: Seconds between free-space reads by the loop's ``disk`` step.
DISK_EVERY = 10.0


def _run(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def swap(path: Path) -> str:
    """On darwin, the disk the swapfiles hold, and when that is a quarter of what is in use, the
    process with the largest footprint. Only named: a person's process is theirs to stop.

    ``vm.swapusage``'s total is the swapfiles' bytes; the VM volume's statvfs reads the whole
    APFS container, so it cannot say."""
    if sys.platform != "darwin":
        return ""
    found = re.search(r"total = ([\d.]+)M", _run("sysctl", "-n", "vm.swapusage"))
    if not found:
        return ""
    held = int(float(found.group(1)) * 2 ** 20)
    note = f"; swap holds {held >> 20} MB"
    usage = shutil.disk_usage(path)
    if held <= SWAP_SHARE * (usage.total - usage.free):
        return note
    rows = [line.split() for line in _run("top", "-l", "1", "-o", "mem", "-n", "1",
                                          "-stats", "pid,command,mem").splitlines() if line.strip()]
    if not rows or len(rows[-1]) < 3 or not rows[-1][0].isdigit():
        return note
    pid, *command, mem = rows[-1]
    return note + f", the largest footprint is pid {pid} {' '.join(command)} at {mem}"


def floor(path: Path) -> tuple[int, int]:
    """``(free, floor)`` in bytes for the volume holding the home at ``path``; the share is ``disk_floor_pct``.

    Free counts purgeable space: a local snapshot pins deleted blocks that statvfs reports as used,
    and macOS hands them back the moment a write needs them."""
    from .config import load_config
    free, _plain, total = space(path)
    return free, max(FLOOR_BYTES, int(total * load_config(path).disk_floor_pct / 100))


def loose(room: Path) -> list[str]:
    """Root entries that are neither plumbing nor a checkout: leftovers reads checkouts only."""
    return sorted(p.name for p in room.iterdir() if p.name not in PLUMBING
                  and not p.name.startswith(("self.broken-", ".self-clone-"))
                  and not (p.name in DISPOSABLE and p.is_dir() and not p.is_symlink())
                  and not (p / ".git").exists())


def left(home, strand: str) -> list[str]:
    """What only ``rooms/<strand>`` holds, one item a line, each with the command that clears it."""
    from .leftovers import leftovers
    room = home.room(strand)
    if not room.is_dir():
        return []
    run = "python -m brr.loom.runtime"
    lines = [f"{name}: a loose file at the room's root; move it into the self, or discard it:"
             f" `{run} reap --discard '{name}' --why \"<why>\"`" for name in loose(room)]
    for item in leftovers(home, strand):
        where, at = item.path.name, item.path
        # A checkout leftovers could not inspect has no command that clears it, so it
        # would hold the stop for good; room_kept still keeps the room for it.
        if item.commits:
            shown = ", ".join(f"{sha[:8]} {subject!r}" for sha, subject in item.commits[:3])
            more = ", ..." if len(item.commits) > 3 else ""
            land = (f"cd '{at}' && {run} send-self --room ." if where == "self"
                    else f"{run} publish {where} --room '{room}'")
            whose = "main" if where == "self" else "its source"
            lines.append(f"{where}: {len(item.commits)} commits on no branch of {whose} ({shown}{more});"
                         f" land them: `{land}`")
        if item.edits:
            shown = ", ".join(item.edits[:3]) + (", ..." if len(item.edits) > 3 else "")
            lines.append(f"{where}: {len(item.edits)} paths not committed ({shown}); commit them:"
                         f" `git -C '{at}' add --sparse -A && git -C '{at}' commit -m \"<what>\"`, or discard them:"
                         f" `git -C '{at}' stash push -u -m \"<why>\"`")
    return lines


def settled_threads(home, facts) -> set[str]:
    """Threads closed on main that hold no open wish: no wake is owed to their rooms."""
    from .lifecycle import CLOSED, main_snapshot
    from .wishes import wishes
    held = {w.thread for w in wishes(facts).values() if w.open}
    return {thread for thread, data in main_snapshot(home).items()
            if data.get("status") in CLOSED and thread not in held}


def _thread(facts, strand: str) -> str:
    return next((str(f.data.get("thread")) for f in reversed(facts)
                 if f.kind == "lease" and f.data.get("strand") == strand), "")


def holders(facts) -> set[str]:
    """Strands that hold a thread: one fold of the ledger, shared by a pass's rooms."""
    from .project import fold
    return {strand for strand, _ in fold(facts).holder.values()}


def _inspected(cache, home, facts, strand: str, only: str | None):
    """``leftovers`` on the pass's facts, so the fold is not replayed per room.

    ``cache`` is None for a single question (the ``reap`` verb). A pass passes
    the dict and the facts it already read. The same ``(strand, only)`` is
    not inspected twice. A room's full look is not reused for one clone: a
    file written between them is work only the second look would see.
    """
    from .leftovers import leftovers
    if cache is None:
        return leftovers(home, strand, only=only)
    key = (strand, only)
    if key not in cache:
        cache[key] = leftovers(home, strand, only=only, facts=facts)
    return cache[key]


def room_kept(home, facts, strand: str, now: float, force: bool = False,
              settled: set[str] = frozenset(), holding: set[str] | None = None,
              seen: dict | None = None) -> str:
    """Why ``rooms/<strand>`` stays, or empty when it may go. Cheapest checks first.

    ``force`` is a body's word that the room's work is settled: age, loose
    files and leftovers no longer keep it. ``holding`` is ``holders(facts)``,
    passed in by a pass over every room: the fold reads the whole ledger.
    """
    from .loom import body_alive
    from .openings import unfinished
    room = home.room(strand)
    leases = [f for f in facts if f.kind == "lease" and f.data.get("strand") == strand]
    if not leases:
        return "no lease names it"
    gen = max(int(f.data.get("gen") or 0) for f in leases)
    if strand in (holders(facts) if holding is None else holding):
        return "it holds its thread"
    released = next((f for f in facts if f.kind == "released" and f.data.get("strand") == strand
                     and int(f.data.get("gen") or 0) == gen), None)
    if released is None:
        return f"gen {gen} is not released"
    if not any(f.kind == "port.drained" and f.data.get("strand") == strand
               and int(f.data.get("gen") or 0) == gen for f in facts):
        return f"gen {gen}'s port is not drained"
    if not force and _thread(facts, strand) not in settled and now - _seconds(released.at) < FINISHED_AGE:
        return "released less than 1 day ago"
    from .runs import room_has_in_flight_run
    if room_has_in_flight_run(home, strand):
        return "a detached run holds it"
    if body_alive(room):
        return "a body holds it"
    out = room / "port" / "out"
    if out.is_dir() and any(out.iterdir()):
        return "port/out is not empty"
    if unfinished(room):
        return "a thread opening is interrupted"
    done = {(str(f.data.get("strand")), int(f.data.get("gen") or 0))
            for f in facts if f.kind == "released"}
    for lease in facts:
        if lease.kind != "lease" or lease.data.get("parent") != strand:
            continue
        child = str(lease.data.get("strand"))
        last = max(int(f.data.get("gen") or 0) for f in facts
                   if f.kind == "lease" and f.data.get("strand") == child)
        if (child, last) not in done:
            return f"{child} is its live child"
    if force:
        return ""
    found = loose(room)
    if found:
        return "loose files: " + ", ".join(found[:5]) + (", ..." if len(found) > 5 else "")
    left = _inspected(seen, home, facts, strand, None)
    if left:
        item = left[0]
        why = item.error or f"{len(item.commits)} commits, {len(item.edits)} edits"
        return f"leftovers in {item.path.name}: {why}"
    return ""


def rooms_cached(home) -> dict | None:
    """The last reap pass's ``{count, bytes}`` for ``rooms/``, or None before any pass."""
    try:
        data = json.loads((home.root / ROOMS_MEASURED).read_text())
        return {"count": int(data["count"]), "bytes": int(data["bytes"])}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def prune_samples(home) -> int:
    """Keep the newest ``SAMPLES_KEEP`` profiler dumps; remove older ones. Returns files removed."""
    folder = home.root / "loom" / "samples"
    try:
        files = sorted((p for p in folder.iterdir() if p.is_file() and not p.is_symlink()),
                       key=lambda p: p.name, reverse=True)
    except OSError:
        return 0
    removed = 0
    for path in files[SAMPLES_KEEP:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def measure_rooms(home) -> dict:
    """Count the rooms and measure ``rooms/`` once, for the board to read back.

    ``size`` is the walk. A render that called it would repeat the walk on every
    letter, so the pass writes the two numbers and nothing else reads the tree.
    """
    from .home import atomic_write
    rooms = home.root / "rooms"
    if rooms.is_dir():
        count = sum(1 for p in rooms.iterdir() if p.is_dir() and not p.name.startswith("."))
        held = size(rooms)
    else:
        count, held = 0, 0
    found = {"count": count, "bytes": held}
    atomic_write(home.root / ROOMS_MEASURED, json.dumps(found) + "\n")
    return found


def held_under(root: Path, timeout: float = SCRATCH_PROBE) -> set[Path] | None:
    """Resolved paths under ``root`` a live process has open or names.

    The same probe as ``busy`` (``lsof -Fn``, then command lines), scoped to
    ``root`` so a process in a checkout does not count and a hung machine-wide
    ``lsof`` cannot hold the attempt's end. ``lsof +D`` walks every file under
    ``root`` and timed out on a large scratch tree (197k files took 19 s, so the
    probe answered None and the scratch stayed forever); the machine-wide open
    list is O(open files) and answered in milliseconds. None when the probe
    cannot be read: an unread directory is not treated as idle. ``lsof`` exits
    1 when nothing under ``root`` is open, and that is an answer.
    """
    try:
        listed = subprocess.run(
            ["lsof", "-n", "-w", "-Fn"],
            capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if listed.returncode not in (0, 1):
        return None
    root_resolved = root.resolve()
    bases = tuple(dict.fromkeys((os.fsdecode(root).rstrip("/"), str(root_resolved))))
    names = []
    for line in listed.stdout.splitlines():
        if line.startswith("n"):
            path = line[1:]
            if any(path == base or path.startswith(base + "/") for base in bases):
                names.append(path)
    try:
        commands = subprocess.run(
            ["ps", "-axww", "-o", "command="], capture_output=True, text=True,
            check=True, timeout=min(timeout, 60))
    except (OSError, subprocess.SubprocessError):
        commands = None
    if commands is not None:
        for base in {str(root), str(root_resolved)}:
            names.extend(re.findall(re.escape(base) + r"(?:/[^/\s]+)*", commands.stdout))
    held: set[Path] = set()
    for name in names:
        try:
            resolved = Path(name).resolve()
        except OSError:
            continue
        if resolved == root_resolved or root_resolved in resolved.parents:
            held.add(resolved)
        # A link a command line names stays with its target: the name must still open.
        for base in bases:
            if name.startswith(base + "/"):
                named = Path(os.path.normpath(root_resolved / name[len(base) + 1:]))
                if named.is_symlink() and root_resolved in named.parents:
                    held.add(named)
    return held


def clear_scratch(room: Path) -> None:
    """Empty ``room/tmp`` when the attempt ends.

    This runs on the loom's tick, so its cost must not follow the number of
    files: a room held about 190k on 2026-12-26 and resolving each one stopped
    the tick for 31 s. What nothing holds is renamed, whole trees at a time, to
    ``loom/scratch``, and an ``rm`` of its own deletes it there. The room is
    empty when this returns, so a successor or a restart meets no deletion.

    A path ``held_under`` still finds open stays, and so does each directory
    above it. A held path that is a directory keeps its whole subtree, so a
    job whose cwd is ``tmp/work`` keeps the files it has not opened. Holding
    ``tmp`` itself then keeps everything, which is intended. ``tmp`` itself
    stays: it is plumbing. A symlink is moved as itself, never followed, so a
    link at a checkout does not become a delete of the checkout. Nothing outside
    ``tmp`` is touched. A probe that cannot be read leaves the scratch in place.
    """
    tmp = room / "tmp"
    if tmp.is_symlink() or not tmp.is_dir():
        return
    try:
        if next(tmp.iterdir(), None) is None:
            return  # nothing to clear, and no machine-wide probe to pay for
    except OSError:
        return
    held = held_under(tmp)
    if held is None:
        return
    top = tmp.resolve()
    if top in held:
        return
    above = {parent for path in held for parent in path.parents}
    root = room.parent.parent / SCRATCH_ASIDE
    root.mkdir(parents=True, exist_ok=True)
    aside = Path(tempfile.mkdtemp(prefix=f"{room.name}-", dir=root))
    moved = 0
    folders = [top]
    while folders:
        with os.scandir(folders.pop()) as entries:
            found = [Path(entry.path) for entry in entries]
        for path in found:
            if path in held:
                continue
            if path in above and not path.is_symlink():
                folders.append(path)
                continue
            try:
                os.rename(path, aside / str(moved))
                moved += 1
            except OSError:
                pass  # stays until the room is reaped
    if not moved:
        aside.rmdir()
        return
    try:
        # Its own session: a loom that restarts does not take the delete with it.
        subprocess.Popen(["rm", "-rf", "--", str(aside)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass  # sweep_scratch finishes it


def sweep_scratch(home) -> None:
    """Delete what an ``rm`` left in ``loom/scratch``: killed, or stopped by a read-only folder."""
    now = time.time()
    for aside in (home.root / SCRATCH_ASIDE).glob("*"):
        try:
            if now - aside.lstat().st_mtime < SCRATCH_AGE:
                continue
        except FileNotFoundError:
            continue
        # -R follows no link inside the tree.
        subprocess.run(["chmod", "-R", "u+rwx", str(aside)], capture_output=True, check=False)
        subprocess.run(["rm", "-rf", "--", str(aside)], capture_output=True, check=False)


def busy(rooms: Path, timeout: float = 300, *, own_lock_fd: int | None = None) -> set[str]:
    """Rooms some process works in: its cwd, an open file or its command line under the room.

    One ``lsof`` and one ``ps`` for the whole pass. A failed probe raises: an
    unread machine is never read as idle. ``timeout`` bounds each probe; a
    caller on the start path passes a few seconds, since a hung ``lsof``
    (a dead mount, swap) would hold the tick.
    """
    from .start_deadline import remaining

    prefix = str(rooms.resolve()) + os.sep
    plain = str(rooms) + os.sep
    fields = "-Fn" if own_lock_fd is None else "-Ffn"
    out = subprocess.run(["lsof", "-n", "-w", fields], capture_output=True, text=True, timeout=remaining(timeout)).stdout
    if not out:
        raise OSError("lsof printed nothing")
    if own_lock_fd is not None:
        # The takeover itself holds one predecessor lock. Other descriptors of
        # this process, and even the same descriptor number in others, count.
        process = fd = ""
        names = []
        for line in out.splitlines():
            if line.startswith("p"):
                process, fd = line[1:], ""
            elif line.startswith("f"):
                fd = line[1:]
            elif line.startswith("n") and (process, fd) != (str(os.getpid()), str(own_lock_fd)):
                names.append(line)
        out = "\n".join(names)
    out += subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True,
                          check=True, timeout=remaining(min(timeout, 60))).stdout
    return {match for base in {prefix, plain}
            for match in re.findall(re.escape(base) + r"([^/\s]+)", out)}


def latest_strands(facts) -> set[str]:
    """Each thread's latest leased strand: its next wake lands in that room."""
    latest = {}
    for fact in facts:
        if fact.kind == "lease" and fact.data.get("thread"):
            latest[str(fact.data["thread"])] = str(fact.data.get("strand"))
    return set(latest.values())


def clone_kept(home, facts, strand: str, name: str, now: float, working: set[str],
               latest: set[str], settled: set[str] = frozenset(), seen: dict | None = None) -> str:
    """Why ``rooms/<strand>/<name>`` stays, or empty when the clone may go. Cheapest first."""
    from .loom import body_alive
    room = home.room(strand)
    checkout = room / name
    if strand in working:
        return "a process works in the room"
    if body_alive(room):
        return "a body holds it"
    done = _thread(facts, strand) in settled
    if strand in latest and not done:
        return "it is its thread's latest strand"
    leases = [f for f in facts if f.kind == "lease" and f.data.get("strand") == strand]
    if not leases:
        return "no lease names it"
    gen = max(int(f.data.get("gen") or 0) for f in leases)
    released = next((f for f in facts if f.kind == "released" and f.data.get("strand") == strand
                     and int(f.data.get("gen") or 0) == gen), None)
    if released is None:
        return f"gen {gen} is not released"
    if not done and now - _seconds(released.at) < CLONE_AGE:
        return "released less than 48 h ago"
    if (checkout / ".git").is_file():
        return "a linked worktree"
    from .selfrepo import git
    listed = git(checkout, "worktree", "list", "--porcelain").stdout
    linked = [line[len("worktree "):] for line in listed.splitlines() if line.startswith("worktree ")][1:]
    if any(Path(path).exists() for path in linked):
        return "linked worktrees: " + ", ".join(linked[:3])
    if git(checkout, "stash", "list").stdout.strip():
        return f"a stash in {name}"
    left = _inspected(seen, home, facts, strand, name)
    if left:
        item = left[0]
        return f"leftovers in {name}: " + (item.error or f"{len(item.commits)} commits, {len(item.edits)} edits")
    return ""


def borrowers(home, path: Path) -> list[tuple[Path, list[str]]]:
    """Clones under ``rooms/`` outside ``path`` whose alternates name an object store inside it.

    Each with the alternates lines that do. A line may be relative to the
    borrower's ``objects`` dir; a ``.brr/worktrees`` run clone counts too.
    """
    inside = path.resolve()
    found = []
    rooms = home.root / "rooms"
    for alternates in sorted([*rooms.glob("*/*/.git/objects/info/alternates"),
                              *rooms.glob("*/*/.brr/worktrees/*/.git/objects/info/alternates")]):
        repo = alternates.parents[3]
        if repo.resolve().is_relative_to(inside):
            continue
        try:
            lines = alternates.read_text().splitlines()
        except OSError:
            continue
        lent = [line for line in lines if line.strip() and not line.startswith("#")
                and (alternates.parents[1] / line.strip()).resolve().is_relative_to(inside)]
        if lent:
            found.append((repo, lent))
    return found


def unlend(home, path: Path) -> list[Path]:
    """Make every borrower of ``path`` hold its own objects, so removing ``path`` breaks none.

    ``git repack -a -d`` without ``-l`` copies what the borrower reaches
    through its alternates into its own pack; the lent lines go only after
    the borrower's every ref still resolves without them. Idempotent: a crash
    between the two steps repacks again next pass. Raises when one cannot.
    """
    done = []
    for repo, lent in borrowers(home, path):
        alternates = repo / ".git" / "objects" / "info" / "alternates"
        repack = subprocess.run(["git", "repack", "-a", "-d", "-q"], cwd=repo, capture_output=True,
                                text=True, timeout=REPACK_TIMEOUT)
        if repack.returncode != 0:
            raise RuntimeError(f"repack of borrower {repo} failed: {repack.stderr.strip()}")
        before = alternates.read_text()
        kept = [line for line in before.splitlines() if line not in lent]
        if kept:
            alternates.write_text("\n".join(kept) + "\n")
        else:
            alternates.unlink()
        check = subprocess.run(["git", "rev-list", "--objects", "--all", "--quiet"], cwd=repo,
                               capture_output=True, text=True, timeout=REPACK_TIMEOUT)
        if check.returncode != 0:
            alternates.write_text(before)
            raise RuntimeError(f"borrower {repo} still needs {path}: {check.stderr.strip()[:200]}")
        done.append(repo)
    return done


def clones(room: Path) -> list[Path]:
    return sorted(p for p in room.iterdir() if p.name not in PLUMBING and not p.is_symlink()
                  and (p / ".git").exists())


class Reaper:
    def __init__(self, home, log):
        self.home = home
        self.log = log
        self.next = 0.0
        self.scar_due = 0.0
        self.below = False
        self.disk_due, self.floor_error = 0.0, None
        self.worker: threading.Thread | None = None
        self.failing: tuple[Exception, object] | None = None
        self.ended_facts = 0  # this pass's process.ended facts, capped in ended.CAP

    def disk(self) -> None:
        # The free-space query (CoreFoundation, config, statvfs) at every 0.2 s tick was a share of the idle loom.
        if DISK_EVERY <= 0 or time.monotonic() >= self.disk_due:
            self.disk_due = time.monotonic() + DISK_EVERY if DISK_EVERY > 0 else 0.0
            free, least = floor(self.home.root)
            if free < least and not self.below:
                self.next = 0.0  # Once per streak: the pass is not a tick-rate loop.
            self.below = free < least
            self.floor_error = (DiskFloor(free, least, space(self.home.root)[1], swap(self.home.root))
                                if self.below else None)
        if self.floor_error is not None:
            raise self.floor_error

    def step(self) -> None:
        """Until a pass succeeds again, raise the last pass's failure for the loop's guard."""
        if not (self.worker and self.worker.is_alive()) and time.monotonic() >= self.next:
            self.next = time.monotonic() + EVERY
            self.worker = threading.Thread(target=self._pass, name="loom-reap", daemon=True)
            self.worker.start()
        if self.failing is not None:
            raise self.failing[0].with_traceback(self.failing[1])

    def _pass(self) -> None:
        try:
            self.rotate()
            sweep_scratch(self.home)
            self.reap()
            free, least = floor(self.home.root)
            if free < least:   # measured after the reap: a reap that cleared the floor prunes nothing
                self.prune()
            self.failing = None
        except Exception as exc:
            self.failing = (exc, exc.__traceback__)

    def rotate(self) -> None:
        log = self.home.root / "loom" / "loom.log"
        try:
            if log.stat().st_size < LOG_MAX:
                return
        except FileNotFoundError:
            return
        for n in range(LOG_KEEP - 1, 0, -1):
            older = log.with_name(f"loom.log.{n}")
            if older.exists():
                os.replace(older, log.with_name(f"loom.log.{n + 1}"))
        os.replace(log, log.with_name("loom.log.1"))

    def prune(self) -> None:
        """Still under the floor after the reap: prune the package caches, one fact for what freed."""
        ran, before = [], floor(self.home.root)[0]
        for command in PRUNE:
            if not shutil.which(command[0]):
                continue
            try:
                subprocess.run(command, capture_output=True, timeout=PRUNE_TIMEOUT, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.log(self.home, f"prune: {' '.join(command)} failed: {exc}")
                continue
            ran.append(" ".join(command))
        if not ran:
            return
        from brr.daemon2.facts import Fact
        from .ledger import append
        freed = max(0, floor(self.home.root)[0] - before)
        install = self.home.install_id()
        append(self.home, Fact(kind="loom.pruned", by=f"loom:{install}",
                               at=datetime.fromtimestamp(time.time(), timezone.utc).isoformat(),
                               data={"install": install, "ran": ran, "bytes": freed}))
        self.log(self.home, f"prune: {', '.join(ran)} freed {freed / 1024 ** 3:.2f} GB")

    def _sweep_stopped(self, facts) -> None:
        """Kill state-T processes whose owning body is gone.

        One ``ps`` of stopped rows, not a tick. A room whose body still holds
        ``.body``, and a ``body.started`` pid that is still that process, put
        their groups and sessions on the live side. Live wins over dead when
        a number is in both. A dead body's session comes from ``body.started``
        only while the fact is inside ``STARTED_AGE``, and a stopped member of
        it only when the member is no older than the fact. The ledger keeps
        every body pid, and a reused pid must not kill a process that started
        before that body, or one named by a fact that has outlived the room.
        The pause file of a dead room is cleared only once none of its groups
        or sessions still has a stopped member.
        """
        from brr import pause
        from brr.daemon2.facts import Fact
        from .ledger import append
        from .loom import _ps_field, body_alive
        rooms = self.home.root / "rooms"
        if not rooms.is_dir():
            return
        live_pgid: set[int] = set()
        live_sid: set[int] = set()
        dead_groups: set[int] = set()
        dead_sessions: set[int] = set()
        dead_ports: list[tuple[Path, set[int], set[int]]] = []
        for room in sorted(rooms.iterdir()):
            if not room.is_dir() or room.name.startswith("."):
                continue
            records = pause.read_paused_record(room / "port")
            groups, sessions = pause.recorded_ownership(records)
            if body_alive(room):
                live_pgid |= groups
                live_sid |= sessions
                continue
            if not records:
                continue
            owned_groups, owned_sessions = pause.owned_stopped(records, groups, sessions)
            dead_groups |= owned_groups
            dead_sessions |= owned_sessions
            dead_ports.append((room / "port", owned_groups, owned_sessions))
        now = time.time()
        # sid -> age of the youngest dead body.started still inside STARTED_AGE.
        # The pid is the sid: a body is its own session (start_new_session).
        started_ages: dict[int, float] = {}
        for fact in facts:
            if fact.kind != "body.started":
                continue
            try:
                pid = int(fact.data.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid <= 1:
                continue
            if not pause.process_gone(pid):
                if _ps_field(pid, "lstart") != fact.data.get("lstart"):
                    continue
                try:
                    live_sid.add(os.getsid(pid))
                    live_pgid.add(os.getpgid(pid))
                except OSError:
                    live_sid.add(pid)
                continue
            try:
                fact_age = now - _seconds(fact.at)
            except (TypeError, ValueError):
                continue
            if fact_age < 0 or fact_age > STARTED_AGE:
                continue
            held = started_ages.get(pid)
            if held is None or fact_age < held:
                started_ages[pid] = fact_age
        dead_groups -= live_pgid
        dead_sessions -= live_sid
        if not dead_groups and not dead_sessions and not started_ages:
            return
        rows = pause.stopped_processes()
        if rows is None:
            return
        victims = [row for row in rows if row.pgid not in live_pgid and row.sid not in live_sid
                   and (row.pgid in dead_groups or row.sid in dead_sessions
                        or (row.sid in started_ages and row.age <= started_ages[row.sid]))]
        pause.cont_kill({row.pid for row in victims})
        left = pause.stopped_processes()
        if left is None:
            return
        gone = {row.pid for row in victims} - {row.pid for row in left}
        install = self.home.install_id()
        for row in victims:
            if row.pid not in gone:
                continue
            append(self.home, Fact(
                kind="loom.stopped", by=f"loom:{install}",
                data={"install": install, "pid": row.pid, "age": row.age, "command": row.command}))
        for port, groups, sessions in dead_ports:
            if any(row.pgid in groups or row.sid in sessions for row in left):
                continue
            pause.clear_paused_record(port)

    def reap(self) -> None:
        from .project import projection_cache
        # One replay of this pass's facts, shared by every room and clone it judges.
        with projection_cache():
            self._reap()

    def _reap(self) -> None:
        from . import scar_log
        from .ledger import read_facts
        from .selfrepo import _pid_alive
        home = self.home
        now = time.time()
        self.ended_facts = 0
        if time.monotonic() >= self.scar_due:
            scar_log.history(home.root / "loom" / scar_log.LOG, now)
            self.scar_due = time.monotonic() + scar_log.DAY
        prune_samples(home)
        rooms = home.root / "rooms"
        if not rooms.is_dir():
            measure_rooms(home)
            return
        facts = read_facts(home)
        self._sweep_stopped(facts)
        # A room.reaped fact finishes its path only until the strand is leased again:
        # a reopened thread wakes its latest strand into a fresh room at that path.
        leased = {str(f.data.get("strand")): i for i, f in enumerate(facts) if f.kind == "lease"}
        reaped = {str(f.data.get("path")) for i, f in enumerate(facts) if f.kind == "room.reaped"
                  and i > leased.get(str(f.data.get("strand")), -1)}
        asides = {Path(str(f.data["aside"])).resolve(): f.at for f in facts
                  if f.kind == "room.repaired" and f.data.get("aside")}
        key = self._key
        working = busy(rooms)
        latest = latest_strands(facts)
        settled = settled_threads(home, facts)
        holding = holders(facts)
        seen: dict = {}
        gone, kept, settle = 0, {}, {}
        cloned, freed, held = 0, 0, {}
        live = None  # computed once per pass, only when a room is removed
        for room in sorted(rooms.iterdir()):
            if room.name.startswith(".") or not room.is_dir():
                continue
            try:
                lock = (room / ".starting").open("a")
            except FileNotFoundError:
                continue
            with lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    if key(room) in reaped:
                        if live is None:
                            live = self._live_ownership(facts)
                        self._remove(room, "room", room.name, done=True, facts=facts, live=live)
                        continue
                    why = room_kept(home, facts, room.name, now, settled=settled, holding=holding, seen=seen)
                    if not why:
                        if live is None:
                            live = self._live_ownership(facts)
                        self._remove(room, "room", room.name, facts=facts, live=live)
                        gone += 1
                        continue
                except Exception as exc:
                    why = f"inspection failed: {type(exc).__name__}: {exc}"
                kept[why.split(":")[0]] = kept.get(why.split(":")[0], 0) + 1
                if why.startswith(BODY_REASONS):
                    settle[room.name] = why
                for name, done, bytes_, reason in self.clones(
                        room, facts, reaped, now, working, latest, settled, seen):
                    if done:
                        cloned += 1
                        freed += bytes_
                        continue
                    if not reason:
                        continue
                    held[reason.split(":")[0]] = held.get(reason.split(":")[0], 0) + 1
                    if reason.startswith(BODY_REASONS) and room.name not in settle:
                        settle[room.name] = reason
                for aside in sorted(room.glob("self.broken-*")):
                    at = asides.get(aside.resolve())
                    if key(aside) in reaped or (at and now - _seconds(at) >= BROKEN_AGE):
                        self._remove(aside, "self.broken", room.name, done=key(aside) in reaped)
                for clone in sorted(room.glob(".self-clone-*")):
                    pid = clone.name.split("-")[2]
                    if not (pid.isdigit() and _pid_alive(int(pid))):
                        self._remove(clone, "self-clone", room.name, done=key(clone) in reaped)
        self.log(home, f"reap: {gone} rooms reaped; kept " + (
            ", ".join(f"{n} ({why})" for why, n in sorted(kept.items())) or "none"))
        self.log(home, f"reap: {cloned} clones reaped ({freed / 1024 ** 3:.2f} GB); kept " + (
            ", ".join(f"{n} ({why})" for why, n in sorted(held.items())) or "none"))
        measure_rooms(home)
        self.tell(settle)

    def clones(self, room: Path, facts, reaped: set[str], now: float, working: set[str],
               latest: set[str], settled: set[str] = frozenset(), seen: dict | None = None):
        """Converge ``clone:<strand>/<name>`` for each code clone of a kept room.

        Holds when the clone is gone or ``clone_kept`` names a reason. ``make``
        writes ``room.reaped {what: clone}`` and then deletes, so a path still on
        disk under that fact is finished by the next pass's ``make``.
        Yields ``(name, removed, bytes, reason)``.
        """
        from .converge import Want, converge
        strand = room.name
        for checkout in clones(room):
            name, reason, removed = checkout.name, [""], [0]
            finishing = self._key(checkout) in reaped

            def holds(checkout=checkout, name=name, reason=reason, finishing=finishing):
                if not checkout.exists():
                    return True
                if finishing:
                    return False
                try:
                    reason[0] = clone_kept(self.home, facts, strand, name, now, working, latest, settled, seen)
                except Exception as exc:
                    reason[0] = f"inspection failed: {type(exc).__name__}: {exc}"
                return bool(reason[0])

            def make(checkout=checkout, removed=removed, finishing=finishing):
                removed[0] = 0 if finishing else size(checkout)
                self._remove(checkout, "clone", strand, done=finishing)
                return None

            gen = max((int(f.data.get("gen") or 0) for f in facts
                       if f.kind == "lease" and f.data.get("strand") == strand), default=0)
            try:
                converge(self.home, strand, gen, [Want(f"clone:{strand}/{name}", holds, make)])
            except Exception as exc:
                reason[0] = f"removal failed: {type(exc).__name__}: {exc}"
            yield name, not checkout.exists(), removed[0], reason[0]

    def tell(self, settle: dict[str, str]) -> None:
        """One inbox notice naming every room a body must settle, when one is new to it."""
        from .home import atomic_write
        from .ledger import read_facts
        from .loom import notice
        from .project import sender_threads
        path = self.home.root / KEPT
        try:
            told = set(json.loads(path.read_text()).get("told") or ())
        except (OSError, ValueError, AttributeError):
            told = set()
        new = set(settle) - told

        def covers(old) -> bool:
            # An earlier notice is restated only if each room it names is listed again or gone.
            named = re.findall(r"^- (\S+) \(thread ", str(old.data.get("body", "")), re.M)
            return all(name in settle or not self.home.room(name).exists() for name in named)
        if new:
            facts = read_facts(self.home)
            threads = sender_threads(facts)
            notice(self.home, facts, "rooms-kept", ",".join(sorted(settle)),
                   f"{len(settle)} rooms are kept for work a body left in them ({len(new)} new). For each,"
                   " land what it holds, move it into the self, or discard it with a reason:\n" + "\n".join(
                       f"- {strand} (thread {threads.get(strand, '?')}): {why}"
                       for strand, why in sorted(settle.items())),
                   "then clear the room with `python -m brr.loom.runtime reap <strand> --force"
                   " --why \"<what you did with it>\"`", supersedes=covers)
        # Told rooms stay told while kept; a room that leaves and comes back is new again.
        atomic_write(path, json.dumps({"kept": settle, "told": sorted(set(settle) & (told | new))},
                                      sort_keys=True) + "\n")

    def _key(self, path: Path) -> str:
        return str(path.resolve().relative_to(self.home.root.resolve()))

    def _live_ownership(self, facts) -> tuple[set[int], set[int]]:
        """Groups and sessions that still belong to a live room or a live body.

        A room whose body holds ``.body`` blames its pause record. A recorded
        ``body.started`` pid that is alive (``pause.process_gone``, no ``ps``)
        names its real group and session, unless a readable lstart proves it is
        another process. A recorded lstart empty (ps failed at start) or an
        unreadable one now counts as live: fail closed. This reaper's own group
        and session are always live.
        """
        from brr import pause
        from .loom import _ps_field, body_alive
        live_pgid: set[int] = set()
        live_sid: set[int] = set()
        try:
            live_pgid.add(os.getpgid(0))
            live_sid.add(os.getsid(0))
        except OSError:
            pass
        rooms = self.home.root / "rooms"
        if rooms.is_dir():
            for room in sorted(rooms.iterdir()):
                if not room.is_dir() or room.name.startswith("."):
                    continue
                records = pause.read_paused_record(room / "port")
                if not body_alive(room):
                    continue
                groups, sessions = pause.recorded_ownership(records)
                live_pgid |= groups
                live_sid |= sessions
        for fact in facts:
            if fact.kind != "body.started":
                continue
            try:
                pid = int(fact.data.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid <= 1 or pause.process_gone(pid):
                continue
            recorded = str(fact.data.get("lstart") or "")
            if recorded:
                current = _ps_field(pid, "lstart")
                if current is not None and current != recorded:
                    continue  # the pid was reused by another process
            try:
                live_pgid.add(os.getpgid(pid))
                live_sid.add(os.getsid(pid))
            except OSError:
                live_pgid.add(pid)
                live_sid.add(pid)
        return live_pgid, live_sid

    def _end_members(self, victims: list[int], groups: set[int], what: str, *,
                     snapshot=None, path: str = "reap", strand: str = "") -> None:
        """Continue, then terminate the given pids and groups, SIGKILL survivors.

        ``groups`` holds only groups safe to signal whole: a leader proven
        alive, or a caller's owned pause group. A reused group's members come
        in ``victims`` alone and are signalled one by one. Every process taken
        is written as a ``process.ended`` fact, up to 50 a reap pass.
        """
        from brr import pause
        from . import ended
        snapshot = pause.list_all_processes() if snapshot is None else snapshot
        stopped = {row.pid for row in (pause.stopped_processes() or [])}
        now = time.time()
        for sig in (signal.SIGCONT, signal.SIGTERM):
            for group in groups:
                try:
                    os.killpg(group, sig)
                except OSError:
                    pass
            for pid in victims:
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
        deadline = time.monotonic() + 0.4
        while time.monotonic() < deadline:
            if all(pause.process_gone(pid) for pid in victims):
                break
            time.sleep(0.05)
        for group in groups:
            try:
                os.killpg(group, signal.SIGKILL)
            except OSError:
                pass
        for pid in victims:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.log(self.home, f"reap: ended {what}: " + ", ".join(str(pid) for pid in sorted(victims)))
        rows = ended.rows(snapshot, victims, path=path, strand=strand, stopped=stopped, now=now)
        self.ended_facts += ended.write(self.home, rows, ended.CAP - self.ended_facts)

    def _end_room_processes(self, room: Path, facts, live=None) -> None:
        """End the running and stopped members of a dead room's body groups and sessions.

        Recorded ownership comes from the room's pause record and from each
        ``body.started`` fact of the strand, whose body is its own session and
        group. Whether a recorded pid is still alive is decided by
        ``pause.process_gone`` (kill 0, no ps): an alive pid with a recorded
        lstart empty, an unreadable one, or another one is skipped, never
        treated as gone. A gone pid's group may have been reused: a member of
        it is taken only when it started no later than the body's recorded end
        (its ``body.exited`` fact, else the room's port mtime), never when its
        start is unreadable, and the group is not signalled as a group. The
        same holds for a pause-record group or session whose leader is gone:
        it is bounded by the room's latest recorded body end (the latest
        ``body.exited`` fact of the strand, else the port mtime, else nothing
        is taken). A pause record whose leader is alive and still the recorded
        process keeps the whole-group signal. Groups and sessions of a live
        room or live body are subtracted from the live sets of the whole home,
        the same exclusions ``_sweep_stopped`` keeps.
        """
        from brr import pause
        from .loom import _ps_field
        snapshot = pause.list_all_processes()
        records = pause.read_paused_record(room / "port")
        groups, sessions = pause.recorded_ownership(records)
        owned_groups, owned_sessions = pause.owned_stopped(records, groups, sessions, snapshot)
        ends: dict[tuple[str, int], float] = {}
        room_end: float | None = None
        for fact in facts:
            if fact.kind != "body.exited":
                continue
            try:
                when = _seconds(fact.at)
            except (TypeError, ValueError):
                continue
            if fact.data.get("strand") == room.name and (room_end is None or when > room_end):
                room_end = when
            try:
                gen = int(fact.data.get("gen"))
            except (TypeError, ValueError):
                continue
            ends[(str(fact.data.get("strand")), gen)] = when
        port_mtime: float | None | object = _UNREAD
        pause_end: float | None | object = _UNREAD
        gone: dict[int, float | None] = {}

        def add_gone(pid: int, end: float | None) -> None:
            if pid in gone:
                # One number, two recorded owners: the earlier end is the only
                # end both facts prove, and no end proves none.
                old = gone[pid]
                gone[pid] = None if old is None or end is None else min(old, end)
            else:
                gone[pid] = end

        def gone_leader_end() -> float | None:
            nonlocal pause_end
            if pause_end is _UNREAD:
                pause_end = room_end if room_end is not None else _port_mtime(room)
            return pause_end

        dead_groups: set[int] = set()
        dead_sessions: set[int] = set()
        for group in owned_groups:
            if pause.process_gone(group):
                add_gone(group, gone_leader_end())
            else:
                dead_groups.add(group)  # the recorded process still leads it
        for session in owned_sessions:
            if pause.process_gone(session):
                add_gone(session, gone_leader_end())
            else:
                dead_sessions.add(session)
        for fact in facts:
            if fact.kind != "body.started" or fact.data.get("strand") != room.name:
                continue
            try:
                pid = int(fact.data.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid <= 1:
                continue
            if pause.process_gone(pid):
                try:
                    gen: int | None = int(fact.data.get("gen"))
                except (TypeError, ValueError):
                    gen = None
                end = ends.get((room.name, gen)) if gen is not None else None
                if end is None:
                    if port_mtime is _UNREAD:
                        port_mtime = _port_mtime(room)
                    end = port_mtime
                add_gone(pid, end)
                continue
            recorded = str(fact.data.get("lstart") or "")
            current = _ps_field(pid, "lstart") if recorded else None
            if not recorded or current is None or current != recorded:
                continue  # alive and not provably this body's recorded process
            dead_groups.add(pid)
            dead_sessions.add(pid)
        live_pgid, live_sid = self._live_ownership(facts) if live is None else live
        dead_groups -= live_pgid
        dead_sessions -= live_sid
        gone = {pid: end for pid, end in gone.items() if pid not in live_pgid and pid not in live_sid}
        # A gone body pid's group or session is bounded by its recorded end,
        # whichever other record (a pause file, say) also named that number.
        dead_groups -= set(gone)
        dead_sessions -= set(gone)
        if not dead_groups and not dead_sessions and not gone:
            return
        victims: list[int] = []
        for proc in snapshot:
            if proc.pid <= 1 or proc.pid == os.getpid():
                continue
            try:
                pgid, sid = os.getpgid(proc.pid), os.getsid(proc.pid)
            except OSError:
                continue
            if pgid in live_pgid or sid in live_sid:
                continue
            if pgid in dead_groups or sid in dead_sessions:
                victims.append(proc.pid)
                continue
            bound = gone[pgid] if pgid in gone else gone.get(sid)
            if bound is not None and proc.started_at is not None and proc.started_at <= bound:
                victims.append(proc.pid)
        if victims:
            self._end_members(victims, dead_groups - set(gone), f"room {room.name} bodies",
                              snapshot=snapshot, path="reap", strand=room.name)

    def _end_room_jobs(self, room: Path, facts) -> None:
        """End job sessions started from this room that no open wait still names.

        A job's wait is open while its wish's park is live and unresolved
        (settled, cleared or expired parks are not in ``waits.live`` or have an
        outcome). The leader's command must still name the job's exit path, so
        a reused pid is never signalled. When the leader is gone the session is
        not signalled as a group: a member is taken only when it started no
        later than the job's exit file mtime, and never when its start is
        unreadable; with no readable exit file nothing is taken.
        """
        from brr import pause
        from . import waits
        from .wishes import wishes
        writer = f"strand:{room.name}"
        jobs: list[tuple[int, str]] = []
        for fact in facts:
            if fact.kind != "wish.read" or fact.by != writer:
                continue
            wait = fact.data.get("wait") or {}
            job = wait.get("job")
            if not isinstance(job, dict) or job.get("install") != self.home.install_id():
                continue
            try:
                pid = int(job.get("pid"))
            except (TypeError, ValueError):
                continue
            if pid > 1:
                jobs.append((pid, str(wait.get("on") or "").removeprefix("file:")))
        jobs = list(dict.fromkeys(jobs))
        if not jobs:
            return
        found = wishes(facts)
        now = datetime.now(timezone.utc)
        open_pids: set[int] = set()
        for wish, read in waits.live(found):
            job = (read.get("wait") or {}).get("job")
            if not isinstance(job, dict) or job.get("install") != self.home.install_id():
                continue
            try:
                pid = int(job.get("pid"))
            except (TypeError, ValueError):
                continue
            if waits.outcome(wish, read, facts, found, {}, now, home=self.home) is None:
                open_pids.add(pid)
        snapshot = pause.list_all_processes()
        by_pid = {proc.pid: proc for proc in snapshot}
        for pid, exit_path in jobs:
            if not exit_path or pid in open_pids:
                continue
            proc = by_pid.get(pid)
            if proc is not None and exit_path not in proc.command:
                continue  # the pid was reused by another process
            bound: float | None = None
            safe_groups = {pid}
            if proc is None:
                try:
                    bound = Path(exit_path).stat().st_mtime
                except OSError:
                    continue  # leader gone and no recorded end: fail closed
                safe_groups = set()
            members: list[int] = []
            for other in snapshot:
                if other.pid <= 1 or other.pid == os.getpid():
                    continue
                if bound is not None and (other.started_at is None or other.started_at > bound):
                    continue
                try:
                    if os.getsid(other.pid) == pid:
                        members.append(other.pid)
                except OSError:
                    continue
            if proc is not None and proc.pid not in members:
                try:
                    if os.getpgid(proc.pid) == pid:
                        members.append(proc.pid)
                except OSError:
                    pass
            if members:
                self._end_members(members, safe_groups, f"job {pid} from room {room.name}",
                                  snapshot=snapshot, path="job", strand=room.name)

    def _remove(self, path: Path, what: str, strand: str, done: bool = False, why: str = "",
                facts=None, live=None) -> None:
        if what == "room":
            from .ledger import read_facts
            known = read_facts(self.home) if facts is None else facts
            self._end_room_processes(path, known, live)
            self._end_room_jobs(path, known)
        for repo in unlend(self.home, path):  # before the fact: a borrower that cannot be raises and keeps the path
            self.log(self.home, f"unlent {path}: {repo} now holds its own objects")
        if not done:
            from brr.daemon2.facts import Fact
            from .ledger import append
            install = self.home.install_id()
            data = {"what": what, "strand": strand, "path": self._key(path),
                    "bytes": size(path), "heads": heads(path)}
            if why:
                data["forced"] = why
            # The fact first: a crash mid-delete leaves a path the next pass finishes.
            append(self.home, Fact(kind="room.reaped", by=f"loom:{install}", id=f"room.reaped:{self._key(path)}",
                                   data=data))
            self.log(self.home, f"reaped {what} {path}")
        if what == "room":
            from .claude_scratch import remove_alias
            remove_alias(path / "tmp")
        _delete_tree(path)


def _delete_tree(path: Path) -> None:
    """Remove ``path`` in a niced child.

    The gauge reads this process only (``RUSAGE_SELF``). An in-process
    ``rmtree`` holds the GIL for the whole walk, and that walk is what the
    hourly pass added to the ten-minute mean. Spawn failure raises, so the
    pass logs it as it logs any removal that did not start; a walk that hits
    a busy file stays ignored, as ``rmtree(..., ignore_errors=True)`` did.
    """
    subprocess.run([sys.executable, "-c", _DELETE_TREE, os.fsdecode(path)],
                   check=False, capture_output=True)


def kept_line(home, thread: str, threads: dict[str, str]) -> str:
    """At wake: this thread's rooms the last pass kept for work a body left."""
    try:
        kept = json.loads((home.root / KEPT).read_text()).get("kept") or {}
    except (OSError, ValueError, AttributeError):
        return ""
    mine = sorted((s, why) for s, why in kept.items() if threads.get(s) == thread)
    if not mine:
        return ""
    return ("Rooms kept for unlanded work on this thread. Land the work, move it into the self, or"
            " discard it, then `python -m brr.loom.runtime reap <strand> --force --why \"…\"`:\n"
            + "".join(f"- {strand}: {why}\n" for strand, why in mine))


def main(argv: list[str]) -> int:
    """``reap <strand>`` says why a room is kept; ``--force --why`` clears one a body
    settled; ``--discard <name> --why`` removes a loose file from the caller's room."""
    from brr.daemon2.facts import Fact
    from .home import Home, home_of_room, mint
    from .ledger import append, read_facts
    parser = argparse.ArgumentParser(prog="python -m brr.loom.runtime reap")
    parser.add_argument("strand", nargs="?")
    parser.add_argument("--home")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--discard", metavar="NAME")
    parser.add_argument("--why", default="")
    args = parser.parse_args(argv)
    if (args.force or args.discard) and not args.why.strip():
        parser.error("--force and --discard need --why: what was done with the work")
    own = Path(os.environ["BRNRD_ROOM"]) if os.environ.get("BRNRD_ROOM") else None
    if args.home:
        home = Home(Path(args.home))
    elif own is not None:
        home = home_of_room(own)
    else:
        parser.error("no --home and BRNRD_ROOM is unset")
    if args.discard:
        if own is None:
            parser.error("--discard works in the caller's own room: BRNRD_ROOM is unset")
        if args.discard not in loose(own):
            sys.stderr.write(f"{args.discard} is not a loose file at {own}\n")
            return 1
        path = own / args.discard
        append(home, Fact(kind="room.discarded", by=f"strand:{own.name}", id=f"room.discarded:{own.name}/{mint(5)}",
                          data={"strand": own.name, "path": args.discard, "bytes": size(path),
                                "why": args.why.strip()}))
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        sys.stdout.write(f"discarded {path}\n")
        return 0
    if not args.strand:
        parser.error("name a strand, or --discard a loose file")
    room = home.room(args.strand)
    if not room.is_dir():
        sys.stderr.write(f"no room {room}\n")
        return 1
    why = room_kept(home, read_facts(home), args.strand, time.time(), force=args.force)
    if why:
        sys.stdout.write(f"kept: {why}\n")
        return 1 if args.force else 0
    if not args.force:
        sys.stdout.write("reapable: the next pass removes it\n")
        return 0
    from .loom import _log
    Reaper(home, _log)._remove(room, "room", args.strand, why=args.why.strip())
    sys.stdout.write(f"reaped {room}\n")
    return 0
