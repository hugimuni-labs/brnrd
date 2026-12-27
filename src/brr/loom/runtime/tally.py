"""Counts and thread CPU for the few acts the gauge line names, kept where nothing else imports.

``counted("scan")`` wraps a function: each call adds one to ``scan`` and its ``time.thread_time``
delta (the CPU of the thread that ran it, not wall time) to the same row. ``probe`` does the same
for a block. :func:`snapshot` copies the rows; the gauge prints the difference between two copies,
so a floor reads as ticks times ms per tick and a burst as recomputes times ms per recompute.
Nothing here raises into the act it wraps.
"""

from __future__ import annotations

import functools
import threading
import time

_lock = threading.Lock()
_rows: dict[str, list[float]] = {}
_wall_max: dict[str, float] = {}


def add(name: str, cpu: float) -> None:
    with _lock:
        row = _rows.setdefault(name, [0, 0.0])
        row[0] += 1
        row[1] += cpu


class probe:
    """``with probe("recompute"): ...`` counts the block once and adds its thread CPU."""

    def __init__(self, name: str, *, wall: bool = False):
        self.name, self.wall = name, wall

    def __enter__(self):
        self.wall_start = time.monotonic() if self.wall else None
        self.start = time.thread_time()
        return self

    def __exit__(self, *exc):
        add(self.name, time.thread_time() - self.start)
        if self.wall_start is not None:
            _slow_wall(self.name, self.wall_start, time.monotonic())
        return False


def _slow_wall(name: str, start: float, end: float) -> None:
    elapsed = end - start
    if elapsed >= 0.1:
        add(f"wall.{name}", elapsed)


class laps:
    """``lap = laps("tick")``; ``lap("ingest")`` adds the thread CPU since the last lap to ``tick.ingest``.

    One timer for a long body that cannot be re-indented into ``with`` blocks. Call it at the end of each stage.
    """

    def __init__(self, prefix: str, *, wall: bool = False):
        self.prefix, self.last = prefix, time.thread_time()
        self.wall = time.monotonic() if wall else None

    def __call__(self, name: str) -> None:
        now = time.thread_time()
        add(f"{self.prefix}.{name}", now - self.last)
        self.last = now
        if self.wall is not None:
            wall_now = time.monotonic()
            _slow_wall(f"{self.prefix}.{name}", self.wall, wall_now)
            self.wall = wall_now


def counted(name: str):
    def wrap(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            started = time.monotonic() if name == "tick" else None
            try:
                with probe(name):
                    return fn(*args, **kwargs)
            finally:
                if started is not None:
                    elapsed = time.monotonic() - started
                    with _lock:
                        _wall_max[name] = max(_wall_max.get(name, 0.0), elapsed)
        return run
    return wrap


def snapshot() -> dict[str, tuple[int, float]]:
    with _lock:
        return {name: (int(row[0]), row[1]) for name, row in _rows.items()}


def take_wall_max(name="tick") -> float:
    """Maximum completed call wall time since the gauge's previous read."""
    with _lock:
        return _wall_max.pop(name, 0.0)


def checkpoint_fallback(stage: str, reason: str) -> None:
    """Count checkpoint fallback causes without retaining paths or fact IDs."""
    for prefix, cause in (
        ("late fact", "late-fact"),
        ("predecessor resolved", "resolved-predecessor"),
        ("generation changed", "generation-changed"),
        ("prefix changed", "prefix-changed"),
        ("prefix replaced", "prefix-replaced"),
        ("file shrank", "file-shrank"),
        ("frontier file disappeared", "file-disappeared"),
        ("cannot read", "read-error"),
        ("malformed", "malformed-view"),
        ("incomplete", "incomplete-set"),
        ("legacy", "legacy-set"),
        ("checkpoint views do not share", "frontier-mismatch"),
    ):
        if reason.startswith(prefix):
            break
    else:
        cause = "other"
    add(f"checkpoint_fallback.{stage}.{cause}", 0)


# Exclusive categories for one live operation. A nested stage pauses its
# parent, so these rows can be summed (unlike the existing inclusive probes).
_split = threading.local()


class _Split:
    def __init__(self, prefix, names):
        self.prefix, self.current, self.stack = prefix, "other", []
        self.rows = {name: [0, 0.0] for name in names}
        self.rows["other"] = [1, 0.0]
        self.at = time.thread_time()

    def enter(self, name):
        now = time.thread_time()
        self.rows[self.current][1] += now - self.at
        self.stack.append(self.current)
        self.current, self.at = name, now
        self.rows.setdefault(name, [0, 0.0])[0] += 1

    def leave(self):
        now = time.thread_time()
        self.rows[self.current][1] += now - self.at
        self.current, self.at = self.stack.pop(), now

    def finish(self):
        self.rows[self.current][1] += time.thread_time() - self.at
        with _lock:
            for name, (calls, cpu) in self.rows.items():
                row = _rows.setdefault(f"{self.prefix}.{name}", [0, 0.0])
                row[0] += calls
                row[1] += cpu


def partitioned(prefix, names=()):
    """Publish disjoint stage CPU/counts, with all uncovered work in other."""
    def decorate(fn):
        @functools.wraps(fn)
        def run(*a, **k):
            previous = getattr(_split, "state", None)
            # Recursive calls remain in the outer partition; never double count.
            if previous is not None:
                return fn(*a, **k)
            state = _split.state = _Split(prefix, names)
            try:
                return fn(*a, **k)
            finally:
                try:
                    state.finish()
                finally:
                    _split.state = previous
        return run
    return decorate


class stage:
    """Count this call and its exclusive CPU only inside a partition."""
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.state = getattr(_split, "state", None)
        if self.state is not None:
            self.state.enter(self.name)
        return self

    def __exit__(self, *exc):
        if self.state is not None:
            self.state.leave()
        return False


def stage_counted(name):
    def decorate(fn):
        @functools.wraps(fn)
        def run(*a, **k):
            state = getattr(_split, "state", None)
            if state is None:
                return fn(*a, **k)
            state.enter(name)
            try:
                return fn(*a, **k)
            finally:
                state.leave()
        return run
    return decorate


def measured_run(*a, **k):
    """Same subprocess.run, classified only while a measured live step runs."""
    import subprocess
    from .start_deadline import remaining

    timeout = remaining(k.get("timeout"))
    if timeout is not None:
        k["timeout"] = timeout
    if getattr(_split, "state", None) is None:
        return subprocess.run(*a, **k)
    argv = a[0] if a else k.get("args")
    git = isinstance(argv, (list, tuple)) and argv and str(argv[0]).rsplit("/", 1)[-1] == "git"
    with stage("git" if git else "subprocess"):
        return subprocess.run(*a, **k)


def measured_popen(*a, **k):
    import subprocess
    with stage("subprocess"):
        return subprocess.Popen(*a, **k)


def measured_wait(proc, *a, **k):
    with stage("subprocess"):
        return proc.wait(*a, **k)
