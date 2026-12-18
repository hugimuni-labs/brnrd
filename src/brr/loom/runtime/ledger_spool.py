"""Durable append requests; clients wait for commit outside the ledger lock.

The spool is transport, never another fact store. Replaying a request after a
writer crash uses append's existing identity/content check. A receipt contains
the stored fact, including the writer's clock, rather than a promise to write.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading

from brr.daemon2.facts import Fact
from .home import atomic_write


def _root(home):
    return home.root / "ledger" / "spool" / home.install_id()


def _owner(home):
    path = _root(home) / "writer.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_CREAT | os.O_RDWR, 0o600)


def active(home):
    """OS ownership, not a PID/marker that can survive its process."""
    fd = _owner(home)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(fd)


def commit(home, fact):
    """Use a live writer, or hold its ownership lock throughout offline append."""
    from .ledger import _append_direct
    fd = _owner(home)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return submit(home, fact)
        return _append_direct(home, fact)
    finally:
        os.close(fd)


def submit(home, fact):
    """Return the committed fact, recovering offline if the writer dies.

    Never time out into a second writer while the owner is alive. If it dies,
    the caller may use the ordinary offline path with this same fact identity.
    The surviving request is safe to replay at the next start.
    """
    from .ledger import LedgerConflict, _content
    key = hashlib.sha256((fact.id + "\n" + _content(fact)).encode()).hexdigest()
    root = _root(home)
    request, receipt = root / "pending" / (key + ".json"), root / "receipts" / (key + ".json")
    if not receipt.exists():
        atomic_write(request, json.dumps(fact.row()), sync_directory=True)
    from .wake import poke_path
    poke_path(root / "wake")
    pause = threading.Event()
    while True:
        try:
            result = json.loads(receipt.read_text())
        except FileNotFoundError:
            if not active(home):
                return commit(home, fact)
            pause.wait(0.02)
            continue
        if "conflict" in result:
            raise LedgerConflict(result["conflict"])
        return Fact.from_row(result["fact"])


class Writer:
    """One home/install spool drainer, independently of loop progress."""
    def __init__(self, home):
        self.home = home
        self.stop = threading.Event()
        self.thread = None
        self.fd = None
        self.ear = None

    def start(self):
        self.fd = _owner(self.home)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise
        # No foreground writer can append while we hold ownership. Warm the
        # ID/HLC index here, outside facts/.lock and before advertising service.
        from .ledger import _writer_index
        from .wake import Wake
        try:
            _writer_index(self.home.facts_dir())
            self.ear = Wake(self.home.root, path=_root(self.home) / "wake")
            self.thread = threading.Thread(target=self.run, name="ledger-writer", daemon=True)
            self.thread.start()
        except BaseException:
            if self.ear is not None:
                self.ear.close()
            os.close(self.fd)
            self.fd = None
            raise
        return self

    def run(self):
        from .ledger import _append_direct, LedgerConflict
        root = _root(self.home)
        try:
            while not self.stop.is_set():
                for request in sorted((root / "pending").glob("*.json")):
                    fact = Fact.from_row(json.loads(request.read_text()))
                    try:
                        stored = _append_direct(self.home, fact)
                        result = {"fact": stored.row()}
                    except LedgerConflict as exc:
                        result = {"conflict": str(exc)}
                    # Do not acknowledge I/O errors or malformed data as success.
                    # On failure ownership is released and the request survives.
                    atomic_write(root / "receipts" / request.name,
                                 json.dumps(result), sync_directory=True)
                    request.unlink(missing_ok=True)
                self.ear.wait(1.0, self.stop)
        finally:
            self.ear.close()
            os.close(self.fd)
            self.fd = None

    def close(self):
        self.stop.set()
        from .wake import poke_path
        poke_path(_root(self.home) / "wake")
        if self.thread is not None:
            self.thread.join()
