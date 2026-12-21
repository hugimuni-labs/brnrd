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

    def __init__(self, name: str):
        self.name = name

    def __enter__(self):
        self.start = time.thread_time()
        return self

    def __exit__(self, *exc):
        add(self.name, time.thread_time() - self.start)
        return False


class laps:
    """``lap = laps("tick")``; ``lap("ingest")`` adds the thread CPU since the last lap to ``tick.ingest``.

    One timer for a long body that cannot be re-indented into ``with`` blocks. Call it at the end of each stage.
    """

    def __init__(self, prefix: str):
        self.prefix, self.last = prefix, time.thread_time()

    def __call__(self, name: str) -> None:
        now = time.thread_time()
        add(f"{self.prefix}.{name}", now - self.last)
        self.last = now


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
