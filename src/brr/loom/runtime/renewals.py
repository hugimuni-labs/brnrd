"""Router heartbeats are replaceable state; authority transitions remain facts.

The state rides the existing ledger shuttle, but is deliberately outside the
JSONL history scanned by legacy folds. It never grants authority: local and
remote lease gates still decide that. The board may use it as last-seen data.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os

from brr.daemon2.facts import Fact
from .home import atomic_write

NAME = "router-renewal.json"


def read(path):
    try:
        fact = Fact.from_row(json.loads(path.read_text()))
    except FileNotFoundError:
        return None
    if fact.kind != "router.renewed":
        raise ValueError(f"not a router renewal: {path}")
    return fact


def snapshots(home):
    root = home.root / "ledger" / "facts"
    return [fact for path in sorted(root.glob("*/" + NAME))
            if (fact := read(path)) is not None]


def replaceable(fact):
    """Only complete lease heartbeats can replace historical rows.

    Older callers may record partial renewal facts; retain those verbatim in
    the log so their identity, clock and replacement semantics stay intact.
    """
    if fact.kind != "router.renewed":
        return False
    try:
        int(fact.data["gen"])
        until = float(fact.data["until"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(until)


def newer(fact, prior):
    return prior is None or (int(fact.data["gen"]), float(fact.data["until"])) >= (
        int(prior.data["gen"]), float(prior.data["until"]))


def compact(home):
    """Archive renewal rows, preserving all other bytes and transition history.

    Called by the sole writer under its ownership lock. Parsing and archival
    fsync happen outside facts/.lock; metadata validation, the small renewal
    state and prepared-file publication take that lock. A legacy appender
    racing preparation causes a retry. The
    durable archive precedes removal; interruption can leave an extra archive,
    never missing history. Settled threads stay hot until checkpoint readers
    can resolve their links, guards and ownership dependencies. Before the
    replacement is published the file gets a fresh generation token under the
    same exclusive lock, so checkpoint frontiers taken before it are stale.
    """
    import fcntl
    from .ledger import bump_generation, mark_changed
    directory = home.facts_dir()
    for path in sorted(directory.glob("*.jsonl")):
        while True:
            with path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                raw = stream.read()
            # Never rewrite away a torn append. The ordinary writer heals it.
            if raw and not raw.endswith(b"\n"):
                break
            # Most restarts have nothing left to compact. Match the kind
            # bytes before JSON decoding; accept both compact and spaced rows.
            if b'"router.renewed"' not in raw:
                break
            kept, removed, latest = io.BytesIO(), io.BytesIO(), None
            for line in io.BytesIO(raw):
                if not line.strip():
                    kept.write(line)
                    continue
                if b'"router.renewed"' not in line:
                    kept.write(line)
                    continue
                row = json.loads(line)
                # Non-object rows are no fact the ledger reads (readers skip
                # them); keep their bytes rather than treating them as renewals.
                fact = (Fact.from_row(row)
                        if isinstance(row, dict) and row.get("kind") == "router.renewed"
                        else None)
                if fact is not None and replaceable(fact):
                    if newer(fact, latest):
                        latest = fact
                    removed.write(line)
                else:
                    kept.write(line)
            history = removed.getvalue()
            if not history:
                break
            digest = hashlib.sha256(history).hexdigest()
            archive = home.root / "ledger" / "archive" / home.install_id() / (digest + ".jsonl")
            atomic_write(archive, history, sync_directory=True)
            # Prepare the replacement durably before taking the fact lock.
            replacement = path.with_suffix(".compact")
            atomic_write(replacement, kept.getvalue(), sync_directory=True)
            state = directory / NAME
            try:
                prior_stamp = state.stat()
            except FileNotFoundError:
                prior_stamp = None
            prior = read(state)
            with (directory / ".lock").open("a+") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    state_stamp = state.stat()
                except FileNotFoundError:
                    state_stamp = None
                if state_stamp != prior_stamp:
                    continue
                now = path.stat()
                if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                        now.st_ino, now.st_size, now.st_mtime_ns, now.st_ctime_ns):
                    replacement.unlink(missing_ok=True)
                    continue
                if newer(latest, prior):
                    atomic_write(directory / NAME, json.dumps(latest.row()) + "\n", sync_directory=True)
                # New generation inside the lock: every frontier taken before
                # this replacement mismatches it by construction.
                bump_generation(directory, path)
                os.replace(replacement, path)
                fd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            mark_changed(directory.parent, path)
            mark_changed(directory.parent, directory / NAME)
            break
