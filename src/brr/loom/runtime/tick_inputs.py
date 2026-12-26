"""Share observations during one loom tick (or one standalone snapshot)."""

import json
import os
from dataclasses import dataclass
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

_INPUTS = ContextVar("loom_tick_inputs", default=None)
_WATCH = ContextVar("loom_input_watch", default=None)


@contextmanager
def tick_inputs():
    if _INPUTS.get() is not None:
        yield
        return
    token = _INPUTS.set({})
    try:
        yield
    finally:
        _INPUTS.reset(token)


def once(kind, key, read):
    cache = _INPUTS.get()
    if cache is None:
        return read()
    slot = (kind, key)
    if slot not in cache:
        cache[slot] = read()
    return cache[slot]


def once_per_view(name, facts, read, *inputs):
    """One answer per tick for every body that asks it of the same facts and ``inputs``.

    For a whole-home answer a boundary only picks from: five live bodies asked each
    of these again on every fact. An append moves ``revision`` and asks again; the
    tick's end drops it, so a clock inside it is at most one tick old. ``inputs``
    are compared by identity and held here, so an id cannot be reused meanwhile.
    ``read`` opens no file: a kept render watches what it opened itself, and would
    miss a path that only the first body's render read.
    """
    revision = getattr(facts, "revision", None)
    if revision is None:
        return read()
    return once("view", (name, revision, id(facts), *map(id, inputs)), lambda: (read(), facts, inputs))[0]


def once_in_tick(kind, key):
    """True the first time ``(kind, key)`` is marked in this tick's scope.

    Used to count one event per tick however many attempts one pass makes.
    Outside a tick scope (a bare call in a test) every call is its own tick.
    """
    cache = _INPUTS.get()
    if cache is None:
        return True
    slot = (kind, key)
    if slot in cache:
        return False
    cache[slot] = None
    return True


@contextmanager
def watch_inputs():
    watched = {}
    token = _WATCH.set(watched)
    try:
        yield watched
    finally:
        _WATCH.reset(token)


def stat(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ino


def input_stat(path):
    """A cache hit still registers the path with each render that used it."""
    path = os.fsdecode(path)
    stamp = once("stat", path, lambda: stat(path))
    watch_stamp(path, stamp)
    return stamp


def watch_stamp(path, stamp):
    watched = _WATCH.get()
    if watched is not None:
        watched[os.fsdecode(path)] = stamp


def read_json(path):
    # Capture the stamp before reading. A rewrite during render must retire
    # that render on the next tick, even if its open saw the old inode.
    input_stat(path)

    return _json(path)


def _json(path):
    def read():
        try:
            return True, json.loads(path.read_text())
        except (OSError, ValueError):
            return False, None

    return once("json", path, read)

@dataclass(frozen=True)
class ValueStamp:
    value: object
    current: Callable[[], object]


def read_json_value(path, project):
    """Observe JSON by its rendered values. Project returns (stamp, render data)."""
    name = os.fsdecode(path)

    def observe():
        stamp = once("stat", name, lambda: stat(name))
        valid, payload = _json(path)
        return project(payload if valid else None, stamp)

    return read_value(path, observe)


def read_value(path, observe):
    """Observe (stamp, data), registering each projection of the path."""
    value, data = observe()
    watched = _WATCH.get()
    if watched is not None:
        name = os.fsdecode(path)

        def current():
            return observe()[0]

        if name not in watched:
            watched[name] = ValueStamp(value, current)
        elif isinstance(prior := watched[name], ValueStamp):
            watched[name] = ValueStamp((prior.value, value),
                                       lambda: (prior.current(), current()))
        # An explicit exact-stat reader takes precedence in either order.
    return data
