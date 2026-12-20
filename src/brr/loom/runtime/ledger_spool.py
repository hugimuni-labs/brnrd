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
import time

from brr.daemon2.facts import Fact
from .home import atomic_write, durable_mkdir

BATCH_SIZE = 64
RECEIPT_LIMIT = 2048
RECEIPT_TTL = 3600


def _root(home):
    return home.root / "ledger" / "spool" / home.install_id()


def _owner(home):
    path = _root(home) / "writer.lock"
    durable_mkdir(path.parent)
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


def _lane(home):
    path = _root(home) / "writer.lane"
    durable_mkdir(path.parent)
    return os.open(path, os.O_CREAT | os.O_RDWR, 0o600)


def draining(home):
    """A live Writer lane owns the spool: it holds ``writer.lane`` while alive.

    The owner lock alone says nothing: an ordinary offline ``commit`` holds
    it briefly while it appends. Only the Writer holds the lane flock for its
    whole life, and the OS releases it if the process dies, so no marker can
    outlive its owner.
    """
    fd = _lane(home)
    try:
        try:
            # A shared probe: only a Writer's exclusive lane lock says live.
            # An exclusive probe reported a rival probe as a live Writer and
            # refused a Writer starting beside it.
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def commit(home, fact):
    """Use a live writer, or hold its ownership lock throughout offline append."""
    from .ledger import _append_direct
    from .config import ConfigError, load_config
    try:
        mode = load_config(home.root).ledger_spool
    except ConfigError:
        # Transport must still carry the loop's bad-config notice. Authority
        # and verb validation keep their existing last-good-config policy.
        mode = "all"
    if mode == "off" or (mode == "senses" and fact.kind not in
                            {"sense", "sense.said", "sense.exited"}):
        return _append_direct(home, fact)
    fd = _owner(home)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return submit(home, fact)
        return _append_direct(home, fact)
    finally:
        os.close(fd)


def _request_key(fact):
    from .ledger import _content
    return hashlib.sha256((fact.id + "\n" + _content(fact)).encode()).hexdigest()


def _enqueue(home, fact):
    """Leave a request for the live writer lane without waiting for a receipt."""
    root = _root(home)
    name = _request_key(fact) + ".json"
    request, receipt = root / "pending" / name, root / "receipts" / name
    if request.exists() or receipt.exists():
        return
    atomic_write(request, json.dumps(fact.row()), sync_directory=True)
    from .wake import poke_path
    poke_path(root / "wake")


def try_commit(home, fact):
    """Commit without waiting: now if free, queued if a writer owns the lane.

    Returns the stored fact when the folder lock was free and no live writer
    owned the lane; the ledger's ``QUEUED`` sentinel when a live writer took
    the request durably (it commits it when the lock frees); raises
    :class:`~brr.loom.runtime.ledger.LockContended` when the folder lock is
    held and nothing was written. No receipt is waited for and
    ``ON_CONTENDED`` is not called. A request is queued only for a live
    Writer (``draining``): an ordinary offline append holding the owner lock
    would not drain it, so that contention raises ``LockContended`` instead
    of counting the row as stored.
    """
    from .ledger import QUEUED, LockContended, _append_direct
    from .config import ConfigError, load_config
    try:
        mode = load_config(home.root).ledger_spool
    except ConfigError:
        mode = "all"
    if mode == "off" or (mode == "senses" and fact.kind not in
                            {"sense", "sense.said", "sense.exited"}):
        return _append_direct(home, fact, blocking=False)
    fd = _owner(home)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not draining(home):
                raise LockContended(home.facts_dir()) from None
            _enqueue(home, fact)
            return QUEUED
        return _append_direct(home, fact, blocking=False)
    finally:
        os.close(fd)


def submit(home, fact):
    """Return the committed fact, recovering offline if the writer dies.

    Never time out into a second writer while the owner is alive. If it dies,
    the caller may use the ordinary offline path with this same fact identity.
    A request is published only while a live Writer lane owns the spool: a
    transient holder of the owner lock (a non-blocking ``try_commit`` probe)
    would never drain it, and the offline fallback would leave it orphaned.
    The surviving request is safe to replay at the next start.
    """
    from .ledger import LedgerConflict, _content
    key = hashlib.sha256((fact.id + "\n" + _content(fact)).encode()).hexdigest()
    root = _root(home)
    request, receipt = root / "pending" / (key + ".json"), root / "receipts" / (key + ".json")

    def publish():
        if receipt.exists() or not draining(home):
            return
        from .wake import poke_path
        atomic_write(request, json.dumps(fact.row()), sync_directory=True)
        poke_path(root / "wake")

    if not receipt.exists():
        publish()
    pause = threading.Event()
    while True:
        try:
            result = json.loads(receipt.read_text())
        except FileNotFoundError:
            if not active(home):
                return commit(home, fact)
            if not request.exists():
                publish()
            pause.wait(0.02)
            continue
        if "error" in result:
            raise ValueError(result["error"])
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
        self.lane = None
        self.ear = None
        self.error = None
        self.last_cleanup = 0.0

    def start(self, *, wait=False):
        """Start without warming the ledger on the caller's thread.

        The loop uses wait=True: an offline writer finishing at startup must
        not crash the loop. Waiting for ownership remains in this lane, and
        close cancels that wait. Tests/standalone services may fail fast.

        The lane flock is taken here, before the thread starts, and held until
        close: ``draining(home)`` is true from the moment start returns even
        while the lane thread still waits for an offline owner, so
        ``try_commit`` never races startup to learn that a live Writer owns
        the spool. The OS releases the lock if the process dies.
        """
        self.lane = _lane(self.home)
        try:
            # A shared draining() probe holds the lane for an instant; retry
            # briefly so a probe can never refuse a start. A real Writer holds
            # the exclusive lane for good and still raises after the grace.
            deadline = time.monotonic() + 0.25
            while True:
                try:
                    fcntl.flock(self.lane, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.005)
            self.fd = _owner(self.home)
            if not wait:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.thread = threading.Thread(target=self.run, name="ledger-writer", daemon=True)
            self.thread.start()
        except BaseException:
            # One cleanup path for every step after the lane opens: a failed
            # start must leave neither the owner lock nor the lane held.
            self.thread = None
            for attr in ("fd", "lane"):
                fd = getattr(self, attr)
                if fd is not None:
                    os.close(fd)
                    setattr(self, attr, None)
            raise
        return self

    def _cleanup(self, root):
        """Receipts are retry accelerators, not an unbounded second ledger.

        Eviction is safe even for a slow client: its stable request is replayed
        and the canonical log supplies the same stored fact. Pending requests
        keep their receipt until the request is removed.
        """
        now = time.time()
        if now - self.last_cleanup < 60:
            return
        self.last_cleanup = now
        # A client killed before rename never accepted its request. Its temp
        # file is transport debris, unlike a pending request, which must replay.
        for folder in (root / "pending", root / "receipts"):
            for path in folder.glob("*.tmp"):
                try:
                    modified = path.stat().st_mtime
                except FileNotFoundError:
                    # A client can publish by renaming the temp after globbing.
                    continue
                if now - modified > RECEIPT_TTL:
                    path.unlink(missing_ok=True)

        def stamp(path):
            try:
                return path.stat().st_mtime
            except FileNotFoundError:
                return 0.0

        receipts = sorted((root / "receipts").glob("*.json"), key=stamp, reverse=True)
        for n, path in enumerate(receipts):
            try:
                expired = now - path.stat().st_mtime > RECEIPT_TTL
            except FileNotFoundError:
                continue
            if n >= RECEIPT_LIMIT or expired:
                if not (root / "pending" / path.name).exists():
                    path.unlink(missing_ok=True)

    def run(self):
        from .ledger import _append_batch, LedgerConflict
        from .registry import admit
        root = _root(self.home)
        checkpoints = None
        rebuild = None
        try:
            while not self.stop.is_set():
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    from . import ledger
                    if ledger.ON_CONTENDED is not None:
                        ledger.ON_CONTENDED(root / "writer.lock")
                    self.stop.wait(0.1)
            if self.stop.is_set():
                return
            # The lane lock tells try_commit a live Writer owns the spool; an
            # offline append holds only the owner lock and drains nothing.
            # start() takes it before the thread begins, so it is already ours.
            if self.lane is None:
                self.lane = _lane(self.home)
                fcntl.flock(self.lane, fcntl.LOCK_EX)
            from .renewals import compact
            from .ledger import _writer_index
            from .wake import Wake
            compact(self.home)
            # Conflict checking and HLC clocks come from the index; its keys
            # are also the exact id oracle a resumed checkpoint set needs.
            index = _writer_index(self.home.facts_dir())
            from .threadviews import Checkpointer
            checkpoints = Checkpointer(self.home, known_ids=index.existing, stop=self.stop)
            def checkpoint(*, force=False):
                # Read accelerators must not stop committing facts if a view
                # fails to replay. Legacy/full readers remain authoritative.
                from .checkpoint import ReplayStopped
                try:
                    checkpoints.step(force=force)
                    checkpoints.audit()
                except ReplayStopped:
                    return
                except Exception as exc:
                    from .loom import _log
                    _log(self.home, f"view-checkpoint: failed: {type(exc).__name__}: {exc}")

            def start_rebuild():
                """Build the checkpoint state off the lane thread, writing nothing.

                The lane keeps committing and receipting spool requests while
                the row-zero replay runs; the state is installed when it ends
                and the lane itself then advances and writes any due checkpoint.
                """
                box = {'thread': None, 'error': None}

                def build():
                    from .checkpoint import ReplayStopped
                    try:
                        if not checkpoints.resume():
                            checkpoints._install(checkpoints._replay(self.home, stop=self.stop))
                    except ReplayStopped:
                        pass
                    except BaseException as exc:
                        box['error'] = exc
                    finally:
                        from .wake import poke_path
                        poke_path(root / "wake")

                box['thread'] = threading.Thread(target=build, name="checkpoint-rebuild", daemon=True)
                box['thread'].start()
                return box

            def collect_rebuild():
                nonlocal rebuild
                if rebuild is None or rebuild['thread'].is_alive():
                    return False
                rebuild['thread'].join()
                error = rebuild.get('error')
                rebuild = None
                if error is not None:
                    from .loom import _log
                    _log(self.home, f"view-checkpoint: failed: {type(error).__name__}: {error}")
                return True

            self.ear = Wake(self.home.root, path=root / "wake")
            first = True
            while not self.stop.is_set():
                if collect_rebuild():
                    # The background state is installed: the lane's own step
                    # advances past rows appended meanwhile and writes any due
                    # checkpoint (single writer).
                    if checkpoints.ready:
                        checkpoint(force=True)
                requests = sorted((root / "pending").glob("*.json"))[:BATCH_SIZE]
                valid, facts = [], []
                for request in requests:
                    try:
                        fact = Fact.from_row(json.loads(request.read_text()))
                        admit(fact)
                        # Validate the target before the batch can touch disk.
                        from .ledger import fact_filename
                        fact_filename(fact)
                        if fact.kind == "router.renewed":
                            from .renewals import newer
                            newer(fact, fact)  # validate both generation and deadline
                    except (ValueError, KeyError, TypeError, AttributeError) as exc:
                        atomic_write(root / "receipts" / request.name,
                                     json.dumps({"error": str(exc)}), sync_directory=True)
                        request.unlink(missing_ok=True)
                        continue
                    valid.append(request)
                    facts.append(fact)
                if facts:
                    results = _append_batch(self.home, facts)
                    for request, stored in zip(valid, results):
                        result = ({"conflict": str(stored)} if isinstance(stored, LedgerConflict)
                                  else {"fact": stored.row()})
                        atomic_write(root / "receipts" / request.name,
                                     json.dumps(result), sync_directory=True)
                        request.unlink(missing_ok=True)
                if rebuild is None:
                    if first:
                        first = False
                        # Startup checkpoint work runs only after any queued
                        # appends above were committed and receipted. A verified
                        # v3 set resumes here with no rewrite; a missing or stale
                        # one is rebuilt in a background thread so the lane keeps
                        # servicing writes and receipts while it replays.
                        if not checkpoints.ready and not checkpoints.resume():
                            rebuild = start_rebuild()
                    if rebuild is None:
                        if facts:
                            checkpoint(force=any(f.kind == "thread.closed" for f in facts))
                        elif checkpoints.first_pending:
                            checkpoint(force=True)
                        elif (checkpoints.auditing is not None or
                              checkpoints.next_check is not None and time.time() >= checkpoints.next_check):
                            checkpoint()
                else:
                    first = False
                self._cleanup(root)
                if not requests:
                    self.ear.wait(1.0, self.stop)
        except Exception as exc:
            # Leave requests intact after uncertain commits. Clients recover via
            # offline ownership; the loop can report this lane's actual error.
            self.error = exc
            from .loom import _log
            _log(self.home, f"ledger-writer: stopped; direct recovery available: {type(exc).__name__}: {exc}")
        finally:
            if rebuild is not None and rebuild['thread'].is_alive():
                rebuild['thread'].join()
            if checkpoints is not None:
                checkpoints.close()
            if self.ear is not None:
                self.ear.close()
            if self.lane is not None:
                os.close(self.lane)
                self.lane = None
            os.close(self.fd)
            self.fd = None

    def close(self):
        self.stop.set()
        from .wake import poke_path
        poke_path(_root(self.home) / "wake")
        if self.thread is not None:
            self.thread.join()
