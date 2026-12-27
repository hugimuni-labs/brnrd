"""What the loom's own CPU is spent on, by thread, one line a minute in ``loom.log``.

The sampler's profiles are wall-clock: a thread waiting on the GIL or blocked in a ``stat`` looks as
busy as one running, so they rank threads against each other and cannot say what share of a core any
of them used (2026-12-01: the non-idle threads of one profile added to 0.4-1.0 against a process
that used 0.36). The kernel keeps a CPU clock per thread. :func:`thread_cpu` reads it: Mach
``thread_info`` on macOS, ``/proc/self/task/<tid>/schedstat`` on Linux. Any other platform, or any failed
read, gives ``None`` and the line carries the process share and the live bodies without a thread split.

One line a minute, prefix ``gauge:``::

    gauge: cpu 31% of a core over 60s; MainThread 18% board 6% loom-parts 2%; unread 5%; bodies 4; tick 12/410ms board 12/20ms recompute 3/80ms scan 7/35ms append 30/60ms; read 0.8ms

``tick``, ``board`` (a whole board step), ``recompute`` (the board's compute inside it), ``scan`` (every
``LedgerReader._scan``, any thread) and ``append`` (ledger writes by this process) are ``count/ms`` over the
window, the ms being the CPU of the thread that ran each (:mod:`.tally`). A zero is printed as a zero.
``tick_wall_max`` separately measures the maximum completed tick wall time
since the previous gauge read, including time blocked or descheduled. It is
not the CPU total. An unfinished tick cannot report until it returns.
A second line, ``gauge: steps ...``, names the rest in the same form, biggest first, those at 1ms or more:
``step.<name>`` is one guarded step of the loop, ``tick.<stage>`` a stage of ``tick_once`` (stage ms add to
``tick``), ``rc.<stage>`` a stage of the board's ``compute`` (they add to ``recompute``).
Rows prefixed with ``wall.`` count only laps taking at least 100 ms and report
elapsed time, including blocked or descheduled time. Observe laps are nested
inside the tick observe lap.

The shares are per core. Threads are keyed by name (``threading`` name, as the profiles use) and
summed when several share one. A thread that began inside the window counts from its birth; one that
ended inside it can no longer be read, so it is dropped, never guessed, and what it used stays in the
process share and shows as ``unread``. ``read`` is the CPU one gauge step cost the loom, so the gauge
states its own price on the line it prints. The alarm and its bar live in :mod:`.cpu`, untouched.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import defaultdict

from .cpu import used
from .tally import snapshot

EVERY = 60.0
#: A thread under this share of a core is left off the line (it still counts in the process share).
FLOOR = 0.005
#: The acts the line counts, in print order (the rows :mod:`.tally` keeps).
WORK = ("tick", "board", "recompute", "scan", "append")


def _mach():
    """A reader of one thread's CPU seconds on macOS, or None when libSystem cannot give it."""
    import ctypes

    class Basic(ctypes.Structure):  # struct thread_basic_info: ten 32-bit words
        _fields_ = [(name, ctypes.c_int) for name in (
            "user_s", "user_us", "system_s", "system_us", "cpu_usage",
            "policy", "run_state", "flags", "suspend_count", "sleep_time")]

    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    port = libc.pthread_mach_thread_np
    port.restype, port.argtypes = ctypes.c_uint, [ctypes.c_void_p]
    info = libc.thread_info
    info.restype = ctypes.c_int
    info.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.POINTER(Basic), ctypes.POINTER(ctypes.c_uint)]
    THREAD_BASIC_INFO = 3

    def read(thread: threading.Thread) -> float:
        ident = thread.ident
        basic, count = Basic(), ctypes.c_uint(ctypes.sizeof(Basic) // 4)
        if info(port(ident), THREAD_BASIC_INFO, ctypes.byref(basic), ctypes.byref(count)) != 0:
            raise OSError("thread_info refused")
        return basic.user_s + basic.user_us / 1e6 + basic.system_s + basic.system_us / 1e6

    return read


def _linux(tasks: str = "/proc/self/task"):
    """The same from the kernel by thread id: ``<tasks>/<tid>/schedstat``, else ``stat``.

    ``pthread_getcpuclockid`` on a thread that has ended is undefined in Python's own docs (a
    segfault no ``except`` catches), so Linux is read by tid: a thread that ended is a missing
    file, an ordinary error. None when this kernel offers neither file.
    """
    from pathlib import Path

    root = Path(tasks)
    if not root.is_dir():
        return None

    def read(thread: threading.Thread) -> float:
        base = root / str(thread.native_id)
        try:
            return int((base / "schedstat").read_text().split()[0]) / 1e9
        except (FileNotFoundError, IndexError, ValueError):
            if not base.is_dir():
                raise
        # no schedstat: utime + stime, fields 14 and 15 after the ``(comm)`` that may hold spaces
        fields = (base / "stat").read_text().rpartition(")")[2].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")

    return read


def _reader():
    try:
        return _mach() if sys.platform == "darwin" else _linux() if sys.platform.startswith("linux") else None
    except Exception:  # noqa: BLE001 - no read is a platform fact, not a fault of the loop
        return None


def thread_cpu(reader=None) -> dict[int, tuple[str, float]] | None:
    """``{ident: (name, cpu seconds)}`` for every live thread that can be read; None when none can.

    A thread that ends between the listing and its read is left out. Never raises.
    """
    try:
        read = _reader() if reader is None else reader
        if read is None:
            return None
        out = {}
        for thread in threading.enumerate():
            try:
                out[thread.ident] = (thread.name, float(read(thread)))
            except Exception:  # noqa: BLE001 - ended, or refused: this thread has no number
                continue
        return out or None
    except Exception:  # noqa: BLE001
        return None


def shares(before: dict, after: dict, seconds: float) -> dict[str, float]:
    """CPU per thread name as a share of one core over ``seconds``.

    A thread present in both reads contributes its difference; one only in ``after`` began in the
    window and contributes what it has; one only in ``before`` ended in it and is dropped.
    """
    used_by: dict[str, float] = defaultdict(float)
    for ident, (name, cpu) in after.items():
        prior = before.get(ident)
        used_by[name] += cpu - prior[1] if prior and prior[0] == name else cpu
    return {name: max(0.0, spent) / seconds for name, spent in used_by.items()}


class Gauge:
    """One ``gauge:`` line a minute; call :meth:`step` from the loop, cheap between lines."""

    def __init__(self, log, bodies, clock=time.monotonic, usage=used, threads=thread_cpu, every: float = EVERY,
                 cost=time.thread_time, tallies=snapshot, wall_max=None):
        self.log, self.bodies, self.clock, self.usage, self.threads = log, bodies, clock, usage, threads
        self.every, self.cost, self.tallies = every, cost, tallies
        from .tally import take_wall_max
        self.wall_max = wall_max or take_wall_max
        self.last: tuple[float, float, dict | None, dict, float] | None = None

    def step(self) -> None:
        now = self.clock()
        if self.last is not None and now - self.last[0] < self.every:
            return
        try:
            started = self.cost()
            reading = (now, self.usage(), self.threads(), self.tallies(), self.wall_max())
            spent = self.cost() - started
            if self.last is not None:
                self._say(self.last, reading, spent)
            self.last = reading
        except Exception:  # noqa: BLE001 - a gauge that fails says nothing and never reaches the tick
            self.last = None

    def _say(self, before, after, spent: float) -> None:
        seconds = after[0] - before[0]
        if seconds <= 0:
            return
        share = (after[1] - before[1]) / seconds
        line = f"gauge: cpu {share:.0%} of a core over {seconds:.0f}s"
        if before[2] and after[2]:
            by_thread = shares(before[2], after[2], seconds)
            named = sorted(((s, n) for n, s in by_thread.items() if s >= FLOOR), reverse=True)
            unread = max(0.0, share - sum(by_thread.values()))
            line += "; " + (" ".join(f"{name} {s:.0%}" for s, name in named) or "no thread over 0.5%")
            line += f"; unread {unread:.0%}"
        else:
            line += "; threads unread"
        try:
            line += f"; bodies {self.bodies()}"
        except Exception:  # noqa: BLE001
            pass
        line += "; " + " ".join(self._work(before[3], after[3]))
        line += f"; read {spent * 1000:.1f}ms"
        if len(after) > 4:
            line += f"; tick_wall_max {after[4] * 1000:.1f}ms"
        fallbacks = []
        prefix = "checkpoint_fallback."
        for name, (count, _) in sorted(after[3].items()):
            if name.startswith(prefix):
                delta = count - before[3].get(name, (0, 0.0))[0]
                if delta > 0:
                    fallbacks.append(f"{name.removeprefix(prefix)}={delta}")
        line += "; checkpoint_fallback " + (" ".join(fallbacks) or "0")
        self.log(line)
        if steps := self._steps(before[3], after[3]):
            self.log(f"gauge: steps {steps}")

    @staticmethod
    def _steps(before: dict, after: dict) -> str:
        """Every other row the tally keeps (a loop step, a ``tick`` stage, a board ``rc`` stage), CPU or explicitly labeled wall ms, biggest first."""
        spent = []
        partitions = {name.split(".", 1)[0] for name, (n, _) in after.items()
                      if name.startswith(("bodycpu.", "pubcpu.")) and n > before.get(name, (0, 0.0))[0]}
        for name, (n1, c1) in after.items():
            if name in WORK:
                continue
            n0, c0 = before.get(name, (0, 0.0))
            ms = max(0.0, c1 - c0) * 1000
            if (ms >= 1 or (name == "duplicate_read" and n1 > n0)
                    or name.split(".", 1)[0] in partitions):
                spent.append((ms, name, n1 - n0))
        return " ".join(f"{name} {n}/{ms:.0f}ms" for ms, name, n in sorted(spent, reverse=True))

    @staticmethod
    def _work(before: dict, after: dict) -> list[str]:
        out = []
        for name in WORK:
            n1, c1 = after.get(name, (0, 0.0))
            n0, c0 = before.get(name, (0, 0.0))
            out.append(f"{name} {n1 - n0}/{max(0.0, c1 - c0) * 1000:.0f}ms")
        return out
