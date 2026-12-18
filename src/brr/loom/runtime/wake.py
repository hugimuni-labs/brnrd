"""The loop's ear: a named pipe any process on this home pokes when it has news.

The loop used to look at the whole world every 0.2 s, whether or not anything
had changed: 178 passes a minute and a quarter of a core on a quiet home
(gauge, 2026-12-11). Now it waits on ``loom/wake`` and runs a pass when a
writer pokes it, or when its breath runs out.

The writers that poke are the ones whose news the loop would otherwise only
find by looking: every ledger write (``ledger.mark_changed``, so any process,
any verb, and a shuttled fact from another machine) and the in-tree connectors'
drops. Everything else, a body that died, a third-party connector, a clock, is
seen on the next breath, so a missed poke costs latency and never a lost event:
every pass still decides from the state it reads, not from the poke.

A FIFO rather than a socket: a socket path past about 104 bytes cannot bind on
macOS, and a home's path is close to that. A poke opens the pipe without
blocking and writes one byte. With no loop reading, the open fails and the poke
is dropped, which is the right outcome: the next loop to start reads everything.
"""

from __future__ import annotations

import errno
import os
import select
import stat
import time
from pathlib import Path

NAME = "wake"
#: How long the loop waits between stop checks while it listens.
SLICE = 0.25


def path_of(root: Path | str) -> Path:
    """The pipe of the home at ``root``."""
    return Path(root) / "loom" / NAME


def poke(root: Path | str) -> None:
    """Tell the loop of the home at ``root`` that something changed. Never raises."""
    poke_path(path_of(root))


def poke_path(path: Path | str) -> None:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        # ENXIO: no loop is reading. ENOENT: none ever made the pipe. Both mean nobody to tell.
        return
    try:
        os.write(fd, b"!")
    except OSError:
        # EAGAIN: the pipe is full, so the loop has pokes it has not read yet. That is enough.
        pass
    finally:
        os.close(fd)


def poke_drop(drop: Path | str) -> None:
    """A connector wrote into ``<home>/loom/connectors/<name>/state/in``: poke that home."""
    drop = Path(drop)
    if len(drop.parents) > 3 and drop.parents[2].name == "connectors":
        poke_path(drop.parents[3] / NAME)


class Wake:
    """The reading end, held by the one loop on a home (``loop.lock`` serializes loops)."""

    def __init__(self, root: Path | str, *, path: Path | None = None):
        self.path = path_of(root) if path is None else Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            mode = os.lstat(self.path).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not stat.S_ISFIFO(mode):
            self.path.unlink()
            mode = None
        if mode is None:
            try:
                os.mkfifo(self.path, 0o600)
            except FileExistsError:
                pass
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)
        # A writer of our own keeps the pipe open between pokes: without one, the
        # read end sees end-of-file after each poker closes and select spins.
        self._keep = os.open(self.path, os.O_WRONLY | os.O_NONBLOCK)
        self.pokes = 0

    def wait(self, seconds: float, stop=None) -> bool:
        """Wait up to ``seconds`` for a poke; True if one came. Returns at once when
        ``stop`` is set (checked every ``SLICE``: a signal does not interrupt select)."""
        deadline = time.monotonic() + max(seconds, 0.0)
        while True:
            if stop is not None and stop.is_set():
                return False
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                ready, _, _ = select.select([self.fd], [], [], min(left, SLICE))
            except InterruptedError:
                continue
            if ready and self._drain():
                return True

    def _drain(self) -> bool:
        got = False
        while True:
            try:
                chunk = os.read(self.fd, 4096)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return got
                raise
            if not chunk:
                return got
            self.pokes += len(chunk)
            got = True

    def close(self) -> None:
        for fd in (self.fd, self._keep):
            try:
                os.close(fd)
            except OSError:
                pass
