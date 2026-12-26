"""A wall-clock limit for the explicit waits of a loom start."""

from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import time

START_TIMEOUT = 120.0
_deadline = ContextVar("loom_start_deadline", default=None)


class StartTimeout(TimeoutError):
    """The start ran out of time before it could finish."""


@contextmanager
def start_deadline():
    token = _deadline.set(time.monotonic() + START_TIMEOUT)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining(limit=None):
    deadline = _deadline.get()
    if deadline is None:
        return limit
    left = deadline - time.monotonic()
    if left <= 0:
        raise StartTimeout(f"body start exceeded its {START_TIMEOUT:g} s deadline")
    return left if limit is None else min(left, limit)


def flock(fd, mode):
    if _deadline.get() is None:
        fcntl.flock(fd, mode)
        return
    while True:
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            time.sleep(remaining(0.02))


@contextmanager
def locked(lock):
    wait = remaining()
    if wait is None:
        lock.acquire()
    elif not lock.acquire(timeout=wait):
        raise StartTimeout("body start timed out waiting for a ledger lock")
    try:
        yield
    finally:
        lock.release()
