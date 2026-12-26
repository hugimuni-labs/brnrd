"""The memory floor: under memory pressure worker bodies take turns, one at a time.

On 2026-10-31 an 8 GB iMac hung with 8.7 GB of swap and was hard-rebooted;
every new body is another few hundred MB on a machine already paging. On
darwin, :func:`reading` asks the kernel for ``kern.memorystatus_vm_pressure_level``
(1 normal, 2 warn, 4 critical) and ``vm.swapusage`` through ``sysctlbyname``,
no fork. The floor holds at critical, and at warn once more than
``memory_swap_gb`` of swap is used. Not a share of swap: macOS grows
``vm.swapusage``'s total on demand, so used over total sat past 75% all day on
the 8 GB iMac (2026-11-01) and held every start at 3.3-3.8 GB of a 4 GB total;
the 10-31 hang came at 8.7 GB. :func:`pressed` is what a start reads, and only while another
worker body is live (the inbox and a first worker always start): a wanted body records
``body.pending`` and starts, oldest lease first, once no other worker is live, whether
or not the pressure cleared; a live one that only rests in its stop hook leaves for
it (loom.py, ``_yield_turn``); a parked one stays parked, and an operator's
``--force`` still starts (bodies.py). :func:`holders` names what holds the memory.
:class:`MemoryFloor`'s step raises :class:`MemoryPressure` for the loop's guard, which writes
``loom.degraded`` for ``memory`` and, past its delay, one notice; clear pressure
recovers it. ``memory_floor = "off"`` turns it off; elsewhere it reads nothing.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import sys
import time
from pathlib import Path

NORMAL, WARN, CRITICAL = 1, 2, 4
#: GB of swap used past which warn holds; config ``memory_swap_gb`` sets it.
SWAP_GB = 6.0
#: Seconds between kernel reads; a start inside that reads the last one.
EVERY = 5.0
#: How many holders a reading names, and the least MB worth naming.
TOP, LEAST_MB = 5, 100


class MemoryPressure(Exception):
    """The kernel's pressure past the floor; ``grade`` is 1 at critical."""

    def __init__(self, level: int, swap: tuple[int, int] | None, top: str = ""):
        name = {WARN: "warn", CRITICAL: "critical"}.get(level, str(level))
        held = (f"; swap {swap[1] >> 20} of {swap[0] >> 20} MB used" if swap and swap[0] else "")
        super().__init__(f"memory pressure {name}{held}{f'; held by {top}' if top else ''}"
                         ": workers start one at a time until it clears")
        self.level, self.swap, self.grade = level, swap, int(level >= CRITICAL)
        swapped = f", swap {swap[1] / (1 << 30):.1f} GB" if swap else ""
        #: What ``brnrd loom status`` and setup's finale say while the floor holds.
        self.held = f"memory pressure {name}{swapped}, workers start one at a time" + (f"; held by {top}" if top else "")


class _XswUsage(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("avail", ctypes.c_uint64), ("used", ctypes.c_uint64),
                ("pagesize", ctypes.c_uint32), ("encrypted", ctypes.c_int)]


_LIBC = None


def _sysctl(name: str, out) -> bool:
    global _LIBC
    if _LIBC is None:
        _LIBC = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        _LIBC.sysctlbyname.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                                       ctypes.c_void_p, ctypes.c_size_t]
    size = ctypes.c_size_t(ctypes.sizeof(out))
    return _LIBC.sysctlbyname(name.encode(), ctypes.byref(out), ctypes.byref(size), None, 0) == 0


def reading() -> tuple[int, tuple[int, int] | None] | None:
    """``(level, (swap total, swap used))`` in bytes; None off darwin or when the kernel says nothing."""
    if sys.platform != "darwin":
        return None
    try:
        level, swap = ctypes.c_int(), _XswUsage()
        if not _sysctl("kern.memorystatus_vm_pressure_level", level):
            return None
        return level.value, ((swap.total, swap.used) if _sysctl("vm.swapusage", swap) else None)
    except (OSError, AttributeError, TypeError):
        return None


class _Rusage(ctypes.Structure):  # struct rusage_info_v0
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        "user", "system", "idle_wakeups", "interrupt_wakeups", "pageins", "wired", "resident",
        "footprint", "started", "exited")]


def footprints() -> list[tuple[str, int]]:
    """``(executable path, bytes)`` for each process this user may read; [] off darwin.

    The physical footprint counts compressed and swapped pages. The resident size does
    not: on 2026-12-26 a Safari page holding 2,403 MB was 12 MB resident. The kernel is
    asked for the path alone, never the arguments, which can carry a body's prompt.
    """
    if sys.platform != "darwin":
        return []
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    pids = (ctypes.c_int * (lib.proc_listallpids(None, 0) + 64))()
    count = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    found, usage, path = [], _Rusage(), ctypes.create_string_buffer(4096)
    for pid in pids[:max(count, 0)]:
        if lib.proc_pid_rusage(pid, 0, ctypes.byref(usage)) == 0:  # another user's process refuses
            size = lib.proc_pidpath(pid, path, len(path))
            found.append((path.raw[:max(size, 0)].decode(errors="replace"), usage.footprint))
    return found


def _name(path: str) -> str:
    """One name for a program and its helpers: a simulator, WebKit's pages, an app, or the file."""
    if "CoreSimulator" in path or ".simruntime/" in path:
        return "CoreSimulator"
    if "com.apple.WebKit" in path:
        return "WebKit pages"
    app = re.search(r"/([^/]+)\.app/", path)
    name = app[1] if app else path.rpartition("/")[2]
    return re.sub(r"[^\w .+-]", "", name)[:24].strip()


def holders() -> str:
    """The most memory held, by program: ``CoreSimulator 2100 MB (190), Safari 614 MB``; never raises."""
    try:
        total: dict[str, list[int]] = {}
        for path, size in footprints():
            if name := _name(path):
                row = total.setdefault(name, [0, 0])
                row[0], row[1] = row[0] + size, row[1] + 1
    except Exception:  # a name for the reader, never what stops a start
        return ""
    top = sorted(total.items(), key=lambda item: -item[1][0])[:TOP]
    return ", ".join(f"{name} {size >> 20} MB" + (f" ({count})" if count > 1 else "")
                     for name, (size, count) in top if size >> 20 >= LEAST_MB)


def judge(read, swap_gb: float = SWAP_GB) -> MemoryPressure | None:
    """The floor's verdict on one reading: critical holds, warn holds with more than ``swap_gb`` swapped."""
    if read is None:
        return None
    level, swap = read
    full = bool(swap and swap[1] > swap_gb * (1 << 30))
    return MemoryPressure(level, swap, holders()) if level >= CRITICAL or level >= WARN and full else None


_LAST: dict[str, tuple[float, MemoryPressure | None]] = {}


def pressed(root: Path, config=None) -> MemoryPressure | None:
    """The floor's standing verdict for the home at ``root``, read at most every ``EVERY`` seconds."""
    if config is None:
        from .config import load_config
        config = load_config(root)
    if config.memory_floor == "off":
        return None
    key, now = str(root), time.monotonic()
    last = _LAST.get(key)
    if last is None or EVERY <= 0 or now - last[0] >= EVERY:
        last = _LAST[key] = (now, judge(reading(), config.memory_swap_gb))
    return last[1]


def held(root: Path | None) -> str:
    """The floor's hold for the home at ``root`` in words, or "" when nothing is held."""
    try:
        found = pressed(root) if root is not None else None
    except Exception:
        return ""
    return found.held if found is not None else ""


class MemoryFloor:
    """The loop's ``memory`` step: raises while the floor holds, so the guard degrades and recovers."""

    def __init__(self, home):
        self.home = home

    def step(self) -> None:
        found = pressed(self.home.root)
        if found is not None:
            raise found
