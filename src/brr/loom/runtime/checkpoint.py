"""Seek readers, bounded replay and compact indexed checkpoints.

A checkpoint fact carries the folded state of a view plus a frontier of every
fact file it read: byte offset, the hash of the bytes just before it, a hash
of the file's first block as a cheap content identity, and the file's
replacement generation token. A reader opens each file under the folder's
shared lock, verifies the generation, reads the first-block identity and the
continuity bytes, and folds only the complete lines after the offset.

Every product path that replaces a fact file (``renewals.compact`` and the
replace branch of ``Shuttle._write``) gives the file a fresh generation token
stored beside it, in the same exclusive lock section as ``os.replace``. Every
frontier taken before that replacement therefore mismatches the file's
generation and raises :class:`Fallback`; a copied home carries token and file
together, so it stays valid. Replacements or edits outside those paths are
caught only when the file shrank or vanished, or the sampled bytes changed:
the first ``min(4096, offset)`` bytes or the 256 bytes ending at the frontier
offset. A rewrite confined to the middle of a file, past the first block and
before the continuity tail, is not detected; nor is a sidecar restored to the
exact token a stale frontier expects over a file whose first block and
continuity tail bytes still match. Any fact in the tail that sorts
at or before the checkpoint's highest clock, or resolves a predecessor the
checkpoint was missing, also invalidates the checkpoint; the caller then
folds from row zero with the ordinary reader.

Two checkpoint shapes exist:

- ``view == 'views'``, version 2 (legacy): one fact carrying both views and a
  zlib JSON blob of the wishes resume state.
- Version 3: one fact per view, both sharing the same frontier. The
  ``thread-reads`` fact carries the wake/allocation state as before. The
  ``wishes`` fact carries the finalized wish rows in independently compressed
  chunks, grouped by thread and indexed by wish id, plus the globals a tail
  fact needs; a read materializes only the rows it asks for. A tail over the
  compact store restores only the wishes the tail can change and finalizes
  them against the same globals, so the result equals a row-zero fold.

Production checkpoints no longer require a process-resident full ledger: a
:class:`CanonicalStream` merges the fact files in replay order with one open
row per file, bounded memory and explicit fallback when any file is not sorted
by canonical order or a causal edge sorts out of order.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import heapq
import io
import json
import marshal
import os
import re
import threading
import zlib
from collections import deque
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon2.facts import Fact, union

from .tally import counted
from .ledger import LockContended, fact_order, facts_lock, read_generation, renamed
from .threadviews import KINDS as THREAD_KINDS

CHECKPOINT_VIEW = "views"
CHECKPOINT_VERSION = 3
COMPACT_VERSION = 4
VIEW_WISHES = "wishes"
VIEW_THREADS = "thread-reads"
VIEW_PROJECTIONS = "projections"
VIEW_STARTUP = "startup"
VIEW_ROUTER = "router"
TAIL = 256
BLOCK = 4096
CHUNK = 32


class Fallback(Exception):
    """The checkpoint cannot be used for this ledger; fold from row zero."""


class ReplayStopped(Exception):
    """The caller asked a replay or resume scan to stop (shutdown); nothing was installed."""


class StreamFallback(Fallback):
    """The files cannot be merged as sorted streams; use canonical full replay."""


class FileChanged(Fallback):
    """A fact file changed under the streaming reader (replaced, shrunk or rewritten).

    This is never masked as a sorted-input fallback: a checkpoint built from a
    mix of two file versions must not be published. The caller retries later.
    """


#: Consecutive deferred tick reads of one folder after which the loom says so,
#: so a writer that starves the reader is visible instead of silently delaying it.
DEFER_SURFACE = 8
_DEFERRALS: dict[str, dict[str, int]] = {}


def deferral_counts() -> dict[str, dict[str, int]]:
    """Per-folder tick-read deferrals: total, current consecutive run, surfaced."""
    return {folder: dict(row) for folder, row in _DEFERRALS.items()}


def _note_deferred(home, folder: Path) -> None:
    from . import tick_inputs
    if not tick_inputs.once_in_tick("deferral", str(folder)):
        # One deferral per folder per tick: retries inside one loop pass
        # (refresh, retained_shared) are the same miss, not a longer run.
        return
    row = _DEFERRALS.setdefault(str(folder), {"total": 0, "run": 0, "told": 0})
    row["total"] += 1
    row["run"] += 1
    if row["run"] >= DEFER_SURFACE and row["run"] % DEFER_SURFACE == 0:
        row["told"] += 1
        try:
            from .loom import _log
            _log(home, f"deferred: ledger read left for the next tick; {folder}/.lock is held by"
                       f" another holder; {row['run']} in a row, {row['total']} total")
        except Exception:  # noqa: BLE001 - surfacing must not break the deferral
            pass


def _note_read_ok(paths) -> None:
    """A folder was read: its run of consecutive deferrals ends.

    Called for each file as soon as that file's folder lock was acquired and
    its bytes read, so a later folder deferring in the same scan never keeps
    an earlier folder's run alive.
    """
    for path in paths:
        row = _DEFERRALS.get(str(Path(path).parent))
        if row is not None:
            row["run"] = 0


def _entry(rel, offset, tail, head, generation):
    """Frontier entry ``[rel, offset, tail_len, tail_sha, head_sha, generation]``.

    ``head`` holds the first ``min(BLOCK, offset)`` bytes of the file. Its
    digest is a cheap content identity: it survives a copied home and catches
    a head-rewritten file that the 256-byte continuity tail misses.
    ``generation`` is the file's replacement token read under the same lock as
    ``head`` and the bytes it names; a product replacement always changes it.
    """
    length = min(BLOCK, offset)
    if len(head) < length:
        raise Fallback(f"short prefix for {rel}")
    return [rel, offset, len(tail), hashlib.sha256(tail).hexdigest(),
            hashlib.sha256(head[:length]).hexdigest(), generation]


def _frontier_entry(entry):
    """Parse a stored frontier entry; anything not six valid fields is Fallback."""
    if not isinstance(entry, (list, tuple)) or len(entry) != 6:
        raise Fallback("bad frontier entry")
    rel, offset, tail_len, sha, identity, generation = entry
    if not isinstance(rel, str) or ".." in Path(rel).parts:
        raise Fallback("unsafe frontier path")
    if not isinstance(sha, str) or not isinstance(identity, str) or not isinstance(generation, str):
        raise Fallback("bad frontier entry")
    try:
        offset, tail_len = int(offset), int(tail_len)
    except (TypeError, ValueError) as exc:
        raise Fallback("bad frontier entry") from exc
    if offset < 0 or tail_len < 0 or tail_len > offset:
        raise Fallback("bad frontier entry")
    return rel, offset, tail_len, sha, identity, generation


def _verify_identity(handle, rel, offset, identity):
    """Confirm the file's first block matches the checkpoint's recorded digest."""
    length = min(BLOCK, offset)
    head = b""
    if length:
        handle.seek(0)
        head = handle.read(length)
        if len(head) != length:
            raise Fallback(f"file shrank while reading {rel}")
    if hashlib.sha256(head).hexdigest() != identity:
        raise Fallback(f"prefix replaced in {rel}")


def _read_identity(handle, rel, end):
    """Read the first ``min(BLOCK, end)`` bytes for a new frontier entry."""
    length = min(BLOCK, end)
    if not length:
        return b""
    handle.seek(0)
    head = handle.read(length)
    if len(head) != length:
        raise Fallback(f"file shrank while reading {rel}")
    return head


def frontier_from_streams(streams, facts_root: Path):
    """Frontier entries for streams read by a full ``LedgerReader`` scan.

    The identity is taken from the same file the streaming read produced: the
    reopened file must still carry the stream's stat stamp (device, inode,
    size, mtime and ctime), the generation token read with it, and the tail
    bytes the stream recorded at its offset. A replacement or change between
    the scan and this capture raises :class:`FileChanged` rather than building
    a frontier whose head and bytes come from two file versions.
    """
    if streams is None:
        return None
    try:
        root = facts_root.resolve()
    except OSError:
        return None
    entries = []
    for path, stream in streams.items():
        try:
            rel = Path(path).resolve().relative_to(root).as_posix()
        except (ValueError, OSError):
            return None
        if not isinstance(stream, (tuple, list)) or len(stream) < 4:
            return None
        stamp, raw_offset, tail = stream[0], stream[1], bytes(stream[3] or b"")
        offset = int(raw_offset)
        if offset < 0 or len(tail) > offset or not isinstance(stamp, tuple) or len(stamp) < 5:
            return None
        expected = tuple(stamp[:5])
        length = min(BLOCK, offset)
        try:
            folder = Path(path).parent
            with facts_lock(folder, shared=True):
                with open(path, "rb") as handle:
                    sig = os.fstat(handle.fileno())
                    if (sig.st_dev, sig.st_ino, sig.st_size,
                            sig.st_mtime_ns, sig.st_ctime_ns) != expected:
                        raise FileChanged(f"file replaced during replay: {rel}")
                    generation = read_generation(Path(path))
                    head = handle.read(length) if length else b""
                    if len(head) != length:
                        raise FileChanged(f"file shrank during replay: {rel}")
                    if tail:
                        handle.seek(offset - len(tail))
                        if handle.read(len(tail)) != tail:
                            raise FileChanged(f"file changed during replay: {rel}")
                    after = os.fstat(handle.fileno())
                    if (after.st_dev, after.st_ino, after.st_size,
                            after.st_mtime_ns, after.st_ctime_ns) != expected:
                        raise FileChanged(f"file changed during replay: {rel}")
        except OSError as exc:
            raise FileChanged(f"cannot read {rel}: {exc}") from exc
        entries.append([rel, offset, len(tail), hashlib.sha256(tail).hexdigest(),
                        hashlib.sha256(head).hexdigest(), generation])
    entries.sort(key=lambda row: row[0])
    return entries


def max_order(facts):
    """The greatest ``fact_order`` in ``facts``, as [ms, counter, install, id]."""
    best = None
    for fact in facts:
        key = fact_order(fact)
        if best is None or key > best:
            best = key
    return _max_order_value(best)


def _max_order_value(best):
    if best is None:
        return None
    clock, ident = best
    return [int(clock[0]), int(clock[1]), str(clock[2]), str(ident)]


def _order_tuple(fact: Fact):
    clock, ident = fact_order(fact)
    return (int(clock[0]), int(clock[1]), str(clock[2]), str(ident))


def _reverse_lines(path: Path, limit: int | None = None):
    """Yield complete lines of ``path`` from last to first, bounded memory.

    Scans 1 MiB blocks backwards to find newline boundaries and reads each
    line once (a single large checkpoint line costs only its own bytes).
    """
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        if end == 0:
            return
        handle.seek(end - 1)
        if handle.read(1) != b"\n":
            pos, stop = end, None
            while pos > 0:
                step = min(1 << 20, pos)
                pos -= step
                handle.seek(pos)
                block = handle.read(step)
                cut = block.rfind(b"\n")
                if cut >= 0:
                    stop = pos + cut + 1
                    break
            if stop is None:
                return
        else:
            stop = end
        right = stop - 1  # end-exclusive of the last line's content
        count = 0
        pos = stop
        while pos > 0:
            step = min(1 << 20, pos)
            pos -= step
            handle.seek(pos)
            block = handle.read(step)
            idx = block.rfind(b"\n")
            while idx >= 0:
                q = pos + idx
                if q < right:
                    if right - (q + 1) > 0:
                        handle.seek(q + 1)
                        line = handle.read(right - (q + 1))
                        if line.strip():
                            yield line
                            count += 1
                            if limit is not None and count >= limit:
                                return
                    right = q
                idx = block.rfind(b"\n", 0, idx)
        if right > 0:
            handle.seek(0)
            line = handle.read(right)
            if line.strip():
                yield line


_CHECKPOINT_SUFFIX = b'"kind":"view.checkpoint","v":1}'
_CHECKPOINT_KEY = re.compile(
    rb'"hlc":\[(\d+),(\d+),"([^"]+)"\],"id":"((?:[^"\\]|\\.)*)","kind":"view\.checkpoint"'
)


def _parse_tail(raw: bytes, skip_checkpoints: bool = False):
    complete = raw if raw.endswith(b"\n") else raw[:raw.rfind(b"\n") + 1]
    if not complete:
        return []
    facts = []
    for line in complete.splitlines():
        if not line.strip():
            continue
        if skip_checkpoints and line.rstrip().endswith(_CHECKPOINT_SUFFIX):
            # Sorted-keys checkpoint rows carry only the high-water clock the
            # caller needs; their payloads are never parsed here.
            found = _CHECKPOINT_KEY.search(line)
            if found is not None:
                ms, ctr, install, ident = found.groups()
                facts.append(Fact(
                    kind="view.checkpoint", by="loom:checkpoint",
                    id=ident.decode(), data={},
                    at="1970-01-01T00:00:00+00:00",
                    hlc=(int(ms), int(ctr), install.decode())))
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            continue
        facts.append(Fact.from_row(renamed(row)))
    return facts


def _tail_from_handle(handle, skip_checkpoints=True):
    """Read complete lines from an open binary handle, streaming one at a time.

    With ``skip_checkpoints`` a ``view.checkpoint`` row is recognized and
    dropped without parsing its payload blobs, so reading the checkpoint rows
    a frontier points at costs only their bytes; any other row, including one
    written into ``views.jsonl`` after the checkpoint by another writer, is
    parsed and returned. A trailing line without its newline is incomplete
    and ignored.
    """
    facts = []
    for raw in handle:
        if not raw.endswith(b"\n"):
            break
        if not raw.strip():
            continue
        if skip_checkpoints and raw.rstrip(b"\n").rstrip().endswith(_CHECKPOINT_SUFFIX):
            parsed = _parse_checkpoint_line(raw[:-1])
            if parsed is not None and parsed[0].get("kind") == "view.checkpoint":
                continue
        row = json.loads(raw)
        if not isinstance(row, dict):
            continue
        facts.append(Fact.from_row(renamed(row)))
    return facts


_BLOB_FIELDS = ("wishes_rows", "wishes_state", "wishes_index", "wishes_small", "wishes_zlib",
                 "projections_zlib", "startup_zlib", "router_zlib")


def _parse_checkpoint_line(line: bytes):
    """Parse a checkpoint row, keeping base64 payloads out of the JSON parse.

    Returns ``(row, blobs)`` where ``blobs`` maps each payload field to its
    raw bytes, or None when the line is not one of our sorted-keys rows.
    """
    ranges = []
    blobs = {}
    for key in _BLOB_FIELDS:
        marker = b'"' + key.encode() + b'":"'
        idx = line.find(marker)
        if idx < 0:
            continue
        vstart = idx + len(marker)
        vend = line.find(b'"', vstart)
        if vend < 0:
            return None
        if line.find(b"\\", vstart, vend) >= 0:
            return None
        blobs[key] = memoryview(line)[vstart:vend]
        ranges.append((vstart, vend))
    if not ranges:
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            return None
        if not isinstance(row, dict):
            return None
        return row, blobs
    ranges.sort()
    pieces, prev = [], 0
    for a, b in ranges:
        pieces.append(line[prev:a])
        prev = b
    pieces.append(line[prev:])
    try:
        row = json.loads(b"".join(pieces))
    except (ValueError, TypeError):
        return None
    if not isinstance(row, dict):
        return None
    data = row.get("data")
    if isinstance(data, dict):
        for key, value in blobs.items():
            if key in data and data[key] == "":
                data[key] = value
    return row, blobs


def find_checkpoint(home, wanted=(VIEW_WISHES,)):
    """Newest valid checkpoint of a wanted view, or None.

    ``wanted`` holds the v3 view names (``wishes``, ``thread-reads``); the
    legacy combined fact (``view == 'views'``, version 2) satisfies either.
    The side set (``ledger/checkpoints/<install>/set.bin``) is authoritative;
    the views.jsonl scan is the pre-side-store path for old homes.
    """
    wanted = set(wanted)
    rows = load_checkpoint_set(home)
    if rows:
        for row in rows:
            if row.get("kind") != "view.checkpoint":
                continue
            if row.get("by") != f"loom:{home.install_id()}":
                continue
            data = row.get("data")
            if not isinstance(data, dict):
                continue
            if (data.get("view") in wanted and data.get("version") == COMPACT_VERSION
                    and isinstance(data.get("frontier"), list)):
                return {"id": str(row.get("id")), "data": data, "legacy": False}
    path = home.facts_dir() / "views.jsonl"
    try:
        lines = _reverse_lines(path)
        for line in lines:
            parsed = _parse_checkpoint_line(line)
            if parsed is None:
                continue
            row, _blobs = parsed
            if row.get("kind") != "view.checkpoint":
                continue
            data = row.get("data")
            if not isinstance(data, dict):
                continue
            if row.get("by") != f"loom:{home.install_id()}":
                continue
            view, version = data.get("view"), data.get("version")
            if view == CHECKPOINT_VIEW and version == CHECKPOINT_VERSION:
                # Legacy combined fact satisfies either reader.
                if not isinstance(data.get("frontier"), list) or not isinstance(data.get("views"), dict):
                    continue
                return {"id": str(row.get("id")), "data": data, "legacy": True}
            if view in wanted and version == COMPACT_VERSION:
                if not isinstance(data.get("frontier"), list):
                    continue
                return {"id": str(row.get("id")), "data": data, "legacy": False}
    except OSError:
        return None
    return None


def _parse_complete_tail(complete):
    """Facts in complete (newline-terminated) tail bytes, checkpoint rows dropped."""
    return _tail_from_handle(io.BytesIO(complete))


def _tail_scan(home, data, stop=None, *, blocking=True):
    """Read every fact after the checkpoint frontier and report that same read's frontier.

    Returns ``(tail_facts, frontier_entries)``. Each file is opened once: the
    first-block identity and the continuity bytes before its offset are
    verified, the bytes from the offset to the end are read, and the frontier
    entry (the last complete-line offset, the 256 bytes ending there, and the
    first block) is taken from that same handle and read.
    The frontier therefore never advances past rows folded here: a row
    appended to the file after this read, or a new file created after the
    directory listing, lies beyond the recorded offset and is found by the
    next :func:`advance_scan`. Raises :class:`Fallback` on a changed prefix,
    a late fact or a predecessor resolved after the checkpoint. With
    ``blocking=False`` a folder lock held by a writer raises
    :class:`~brr.loom.runtime.ledger.LockContended` instead of waiting, and
    the deferral is counted for that folder.
    """
    facts_root = home.root / "ledger" / "facts"
    max_clock = data.get("max_order")
    if max_clock is None:
        max_key = None
    else:
        if not isinstance(max_clock, list) or len(max_clock) != 4:
            raise Fallback("bad max_order")
        max_key = (int(max_clock[0]), int(max_clock[1]), str(max_clock[2]), str(max_clock[3]))
    missing = set(str(x) for x in data.get("missing") or ())
    frontier = {}
    stored = data.get("frontier")
    if not isinstance(stored, list):
        raise Fallback("bad frontier")
    for entry in stored:
        rel, offset, tail_len, sha, identity, generation = _frontier_entry(entry)
        frontier[rel] = (offset, tail_len, sha, identity, generation)
    root = facts_root
    seen_paths = set()
    tail_facts = []
    entries = []
    names = []
    if root.is_dir():
        for directory in sorted(root.iterdir()):
            if not directory.is_dir():
                continue
            for item in sorted(directory.iterdir()):
                if item.is_file() and item.name.endswith(".jsonl"):
                    names.append(item)
    for path in names:
        if stop is not None and stop.is_set():
            raise ReplayStopped()
        rel = path.relative_to(root).as_posix()
        seen_paths.add(rel)
        entry = frontier.get(rel)
        offset = entry[0] if entry else 0
        try:
            with facts_lock(path.parent, shared=True, blocking=blocking):
                generation = read_generation(path)
                if entry is not None and generation != entry[4]:
                    raise Fallback(f"generation changed in {rel}")
                with path.open("rb") as handle:
                    if entry is not None:
                        _offset, tail_len, sha, identity, _gen = entry
                        _verify_identity(handle, rel, offset, identity)
                        if tail_len:
                            handle.seek(offset - tail_len)
                            got = handle.read(tail_len)
                            if len(got) != tail_len or hashlib.sha256(got).hexdigest() != sha:
                                raise Fallback(f"prefix changed in {rel}")
                        elif offset:
                            # No bytes recorded as continuity: a non-empty prefix
                            # without its tail hash was not written by our reader.
                            raise Fallback(f"no continuity hash for {rel}")
                    handle.seek(offset)
                    raw = handle.read()
                    cut = raw.rfind(b"\n")
                    complete = raw[:cut + 1] if cut >= 0 else b""
                    end = offset + len(complete)
                    tail_len = min(TAIL, end)
                    tail = b""
                    if tail_len:
                        handle.seek(end - tail_len)
                        tail = handle.read(tail_len)
                        if len(tail) != tail_len:
                            raise Fallback(f"file shrank while reading {rel}")
                    head = _read_identity(handle, rel, end)
        except LockContended as exc:
            _note_deferred(home, exc.folder)
            raise
        except OSError as exc:
            raise Fallback(f"cannot read {rel}: {exc}") from exc
        _note_read_ok([path])
        entries.append(_entry(rel, end, tail, head, generation))
        if complete:
            # No file is skipped for having no frontier entry: an unseen
            # views.jsonl may hold a non-checkpoint row a foreign writer
            # appended after the checkpoint. Checkpoint rows themselves are
            # dropped while parsing, payloads never parsed.
            tail_facts.extend(_parse_complete_tail(complete))
    for rel, (offset, _tail_len, _sha, _identity, _gen) in frontier.items():
        if offset > 0 and rel not in seen_paths:
            raise Fallback(f"frontier file disappeared: {rel}")
    for fact in tail_facts:
        if max_key is not None and _order_tuple(fact) <= max_key:
            raise Fallback(f"late fact {fact.id}")
        if fact.id in missing:
            raise Fallback(f"predecessor resolved after checkpoint: {fact.id}")
    entries.sort(key=lambda row: row[0])
    return tail_facts, entries


def read_tail(home, data):
    """Read every fact after the checkpoint frontier; raise Fallback if stale."""
    return _tail_scan(home, data)[0]


class _ScannedFrontier(list):
    """Continuous offsets plus process-local metadata verified under the ledger lock."""

    def __init__(self):
        super().__init__()
        self.stamps = {}
        self.batches = {}
        self.checked_rows = []
        self.positions = {}


def _scan_stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _advance_file(path, rel, entry, facts):
    offset = entry[0] if entry else 0
    tail = b""
    generation = read_generation(path)
    if entry is not None and generation != entry[4]:
        raise Fallback(f"generation changed in {rel}")
    with path.open("rb") as handle:
        if entry is not None:
            _offset, tail_len, sha, identity, _gen = entry
            _verify_identity(handle, rel, offset, identity)
            if tail_len:
                handle.seek(offset - tail_len)
                tail = handle.read(tail_len)
                if len(tail) != tail_len or hashlib.sha256(tail).hexdigest() != sha:
                    raise Fallback(f"prefix changed in {rel}")
            elif offset:
                raise Fallback(f"no continuity hash for {rel}")
            handle.seek(offset)
        raw = handle.read()
        complete = raw[:raw.rfind(b"\n") + 1]
        end = offset + len(complete)
        head = _read_identity(handle, rel, end)
    if complete:
        facts.extend(_parse_tail(complete, skip_checkpoints=True))
    return _entry(rel, end, (tail + complete)[-TAIL:], head, generation)


def _bulk_advance(home, folders, frontier, *, blocking):
    """Advance only files with changed metadata in a stable directory listing."""
    from .dirstamps import bulk_stamps

    previous = getattr(frontier, "batches", {})
    if not previous or previous.keys() != {folder.name for folder in folders}:
        return None
    if frontier != frontier.checked_rows:
        return None
    facts, batches, updates = [], {}, {}
    for folder in folders:
        try:
            with facts_lock(folder, shared=True, blocking=blocking):
                before = previous[folder.name]
                after = bulk_stamps(folder, before)
                if after is None or len(before) != len(after):
                    return None
                batches[folder.name] = after
                if after is not before:
                    changed = set()
                    for old, new in zip(before, after):
                        if old is new:
                            continue
                        prior, current = old[1], new[1]
                        if prior.keys() != current.keys():
                            return None
                        changed.update(name for name, stamp in current.items()
                                       if stamp != prior[name])

                    def stamp_of(name):
                        return next((page[name] for _, page, _, _ in after if name in page), None)

                    names = {name[1:-4] if name.startswith(".") and name.endswith(".gen") else name
                             for name in changed}
                    for name in sorted(name for name in names if name.endswith(".jsonl")):
                        rel = f"{folder.name}/{name}"
                        prior = frontier.stamps.get(rel)
                        stamp = (stamp_of(name), stamp_of(f".{name}.gen"))
                        if prior is None or stamp[0] is None:
                            return None
                        if stamp != prior[1]:
                            updated = _advance_file(folder / name, rel, prior[0], facts)
                            updates[rel] = (updated, stamp)
                _note_read_ok([folder / ".lock"])
        except LockContended as exc:
            _note_deferred(home, exc.folder)
            raise
        except OSError:
            return None
    if not updates and all(batches[name] is previous[name] for name in batches):
        return facts, frontier
    result = _ScannedFrontier()
    result.extend(frontier)
    result.positions = frontier.positions
    result.checked_rows = frontier.checked_rows.copy()
    result.stamps = frontier.stamps.copy()
    result.batches = batches
    for rel, (row, stamp) in updates.items():
        index = result.positions[rel]
        result[index] = row
        result.checked_rows[index] = list(row)
        result.stamps[rel] = (tuple(row[1:]), stamp)
    return facts, result


@counted("checkpoint_scan")
def advance_scan(home, frontier_entries, *, blocking=True):
    """Read complete-line additions after a frontier, verifying continuity.

    Returns ``(facts, new_frontier)``; a frontier file that shrank, vanished
    or changed before its offset raises :class:`Fallback`. With
    ``blocking=False`` a folder lock held by a writer raises
    :class:`~brr.loom.runtime.ledger.LockContended` instead of waiting (the
    frontier is left untouched), and the deferral is counted for that folder.
    """
    from .dirstamps import bulk_stamps

    root = home.root / "ledger" / "facts"
    folders = sorted(folder for folder in root.iterdir() if folder.is_dir()) if root.is_dir() else []
    bulk = _bulk_advance(home, folders, frontier_entries, blocking=blocking)
    if bulk is not None:
        return bulk
    frontier = {}
    prior_stamps = getattr(frontier_entries, "stamps", {})
    for row in frontier_entries or ():
        prior = (prior_stamps.get(row[0]) if isinstance(row, (list, tuple))
                 and row and isinstance(row[0], str) else None)
        if prior is not None and prior[0] == tuple(row[1:]):
            frontier[row[0]] = prior[0]
        else:
            rel, *entry = _frontier_entry(row)
            frontier[rel] = tuple(entry)
    facts = []
    entries = _ScannedFrontier()
    previous_batches = getattr(frontier_entries, "batches", {})
    seen = set()
    for folder in folders:
        try:
            with facts_lock(folder, shared=True, blocking=blocking):
                batches = bulk_stamps(folder, previous_batches.get(folder.name, ()))
                if batches is None:
                    with os.scandir(folder) as listing:
                        files = {item.name: item for item in listing}
                    metadata = ((name, _scan_stamp(item.stat()),
                                 _scan_stamp(files[f".{name}.gen"].stat())
                                 if f".{name}.gen" in files else None)
                                for name, item in sorted(files.items())
                                if name.endswith(".jsonl") and item.is_file())
                else:
                    entries.batches[folder.name] = batches
                    stamps = {name: stamp for _, page, _, _ in batches for name, stamp in page.items()}
                    metadata = ((name, stamps[name], stamps.get(f".{name}.gen"))
                                for name in sorted(stamps) if name.endswith(".jsonl"))
                for name, file_stamp, generation_stamp in metadata:
                    rel = f"{folder.name}/{name}"
                    seen.add(rel)
                    entry = frontier.get(rel)
                    stamp = (file_stamp, generation_stamp)
                    prior = prior_stamps.get(rel)
                    if prior is not None and prior == (entry, stamp):
                        entries.append([rel, *entry])
                        entries.stamps[rel] = prior
                    else:
                        updated = _advance_file(folder / name, rel, entry, facts)
                        entries.append(updated)
                        entries.stamps[rel] = (tuple(updated[1:]), stamp)
                _note_read_ok([folder / ".lock"])
        except LockContended as exc:
            _note_deferred(home, exc.folder)
            raise
        except OSError as exc:
            raise Fallback(f"cannot read {folder.name}: {exc}") from exc
    for rel, (offset, _tail_len, _sha, _identity, _gen) in frontier.items():
        if offset > 0 and rel not in seen:
            raise Fallback(f"frontier file disappeared: {rel}")
    entries.checked_rows = [list(row) for row in entries]
    entries.positions = {row[0]: index for index, row in enumerate(entries)}
    return facts, entries


# --------------------------------------------------------------- bounded replay
class _FileStream:
    """One fact file read in fixed-size chunks, opened only while filling.

    The merge keeps at most one descriptor open at a time (no per-file fd
    pool), so a low RLIMIT_NOFILE cannot drop streams. Every reopen holds the
    folder's shared lock, reads the file's replacement generation token and
    verifies both the token and the file identity are unchanged, and that the
    size did not shrink below the bytes already read. When the file's metadata
    changed since the previous fill (an append
    or a rewrite - including a same-size rewrite in place), the whole prefix
    already read is re-hashed and compared with the digest accumulated while
    reading; any mismatch raises :class:`FileChanged` instead of mixing two
    versions. A normal append changes only bytes beyond the read offset, so
    the prefix still matches and the appended rows are read by this replay.
    """

    CHUNK = 8192

    def __init__(self, rel, path):
        self.rel = rel
        self.path = path
        self.consumed = 0       # bytes of complete lines consumed
        self.tail = b""         # last TAIL bytes of consumed complete lines
        self.head = b""         # first BLOCK bytes read from disk
        self.buf = b""
        self.cursor = 0
        self.end = 0            # absolute offset read from disk so far
        self.digest = hashlib.sha256()   # over every byte read from disk
        self.last_sig = None    # (dev, ino, size, mtime_ns, ctime_ns) at last fill's stat
        self.identity = None
        self.gen = None         # replacement generation token at the first fill
        self.done = False
        self.last_key = None
        self.rows = 0

    def _fill(self):
        try:
            with facts_lock(self.path.parent, shared=True):
                generation = read_generation(self.path)
                with self.path.open("rb") as handle:
                    stat = os.fstat(handle.fileno())
                    sig = (stat.st_dev, stat.st_ino, stat.st_size,
                           stat.st_mtime_ns, stat.st_ctime_ns)
                    if self.identity is None:
                        self.identity = sig[:2]
                        self.gen = generation
                    elif sig[:2] != self.identity or generation != self.gen:
                        raise FileChanged(f"file replaced during replay: {self.rel}")
                    if stat.st_size < self.end:
                        raise FileChanged(f"file shrank during replay: {self.rel}")
                    if self.last_sig is not None and sig != self.last_sig and self.end:
                        # Metadata changed: verify the consumed prefix is unchanged
                        # before trusting the buffer or reading further.
                        check = hashlib.sha256()
                        left = self.end
                        handle.seek(0)
                        while left > 0:
                            block = handle.read(min(1 << 20, left))
                            if not block:
                                raise FileChanged(f"file shrank during replay: {self.rel}")
                            check.update(block)
                            left -= len(block)
                        if check.digest() != self.digest.digest():
                            raise FileChanged(f"file rewritten during replay: {self.rel}")
                    handle.seek(self.end)
                    # Large shards amortize the reopen and flock without
                    # allocating a large buffer for every small stream.
                    sizing = min(32 * self.CHUNK, stat.st_size // 64)
                    chunk = handle.read(max(self.CHUNK, sizing))
                    # Record the stat taken before the read: any later change of
                    # metadata triggers prefix verification on the next fill.
                    self.last_sig = sig
        except OSError as exc:
            raise FileChanged(f"cannot read {self.rel}: {exc}") from exc
        if not chunk:
            self.done = True
            return False
        self.digest.update(chunk)
        self.end += len(chunk)
        self.buf = self.buf[self.cursor:] + chunk
        self.cursor = 0
        if len(self.head) < BLOCK:
            self.head += chunk[:BLOCK - len(self.head)]
        return True

    def next_fact(self):
        while True:
            cut = self.buf.find(b"\n", self.cursor)
            if cut >= 0:
                line = self.buf[self.cursor:cut + 1]
                self.cursor = cut + 1
                self.consumed += len(line)
                self.tail = (self.tail + line)[-TAIL:]
                body = line[:-1]
                if not body.strip():
                    continue
                row = json.loads(body)
                if not isinstance(row, dict):
                    continue
                fact = Fact.from_row(renamed(row))
                key = fact_order(fact)
                if self.last_key is not None and key < self.last_key:
                    raise StreamFallback(f"file not sorted by canonical order: {self.rel}")
                self.last_key = key
                self.rows += 1
                return fact
            if self.done:
                return None
            if not self._fill():
                return None

    def frontier_entry(self):
        return _entry(self.rel, self.consumed, self.tail, self.head, self.gen or "")


class CanonicalStream:
    """Every canonical fact file merged in replay order with bounded memory.

    Each file is read once in bounded chunks through at most one open
    descriptor at a time. A decreasing order key per file or a causal
    predecessor that appears after its dependent raises :class:`StreamFallback`;
    a file whose identity, size or consumed prefix changes between buffer
    fills raises :class:`FileChanged`. ``router.renewed`` rows are reduced to
    the newest per (install, gen) in ``.renewals`` (not yielded), matching
    ``LedgerView``'s ``newest_renewals`` cut.
    """

    def __init__(self, home, *, facts_root=None, stop=None):
        self.home = home
        self.stop = stop
        self.root = Path(facts_root) if facts_root is not None else home.root / "ledger" / "facts"
        self.frontier = []
        self.renewals = {}
        self.renewal_ids = set()
        self.canonical_ids = set()
        self.missing_refs = set()
        self.waiting = set()
        self.max_key = None
        self.facts_count = 0
        self.rows_total = 0
        self.duplicates = 0
        self.renewal_rows = 0
        self.missing = []

    def _files(self):
        out = []
        if self.stop is not None and self.stop.is_set():
            raise ReplayStopped()
        if not self.root.is_dir():
            return out
        try:
            for directory in sorted(self.root.iterdir()):
                if self.stop is not None and self.stop.is_set():
                    raise ReplayStopped()
                if not directory.is_dir():
                    continue
                for item in sorted(directory.iterdir()):
                    if self.stop is not None and self.stop.is_set():
                        raise ReplayStopped()
                    if item.is_file() and item.name.endswith(".jsonl"):
                        out.append((directory.name + "/" + item.name, item))
        except OSError as exc:
            raise FileChanged(f"cannot list fact files: {exc}") from exc
        return out

    def _see(self, key):
        if self.max_key is None or key > self.max_key:
            self.max_key = key

    def __iter__(self):
        if self.stop is not None and self.stop.is_set():
            raise ReplayStopped()
        files = self._files()
        if self.stop is not None and self.stop.is_set():
            raise ReplayStopped()
        streams = [_FileStream(rel, path) for rel, path in files]
        heap = []
        for idx, stream in enumerate(streams):
            if self.stop is not None and self.stop.is_set():
                raise ReplayStopped()
            fact = stream.next_fact()
            if fact is not None:
                heapq.heappush(heap, (fact_order(fact), idx, fact))
        while heap:
            key, idx, fact = heapq.heappop(heap)
            if fact.id not in self.canonical_ids and fact.id not in self.renewal_ids:
                if fact.kind == "router.renewed":
                    self.renewal_ids.add(fact.id)
                    self.renewal_rows += 1
                    k = (fact.data.get("install"), fact.data.get("gen"))
                    old = self.renewals.get(k)
                    if old is None or key > fact_order(old):
                        self.renewals[k] = fact
                else:
                    if fact.id in self.waiting:
                        raise StreamFallback(
                            f"causal predecessor sorted after its dependent: {fact.id}")
                    self._see(key)
                    self.canonical_ids.add(fact.id)
                    for pred in fact.after:
                        if pred not in self.canonical_ids:
                            self.waiting.add(pred)
                            self.missing_refs.add(pred)
                    self.facts_count += 1
                    yield fact
            else:
                self.duplicates += 1
            nxt = streams[idx].next_fact()
            if nxt is not None:
                heapq.heappush(heap, (fact_order(nxt), idx, nxt))
        # Renewals are canonical only after the whole merge: keep the newest
        # per (install, gen) and validate its causal edges then.
        for fact in self.renewals.values():
            self.canonical_ids.add(fact.id)
            self._see(fact_order(fact))
            if fact.id in self.waiting:
                raise StreamFallback(f"causal predecessor sorted after its dependent: {fact.id}")
            for pred in fact.after:
                if pred not in self.canonical_ids:
                    self.waiting.add(pred)
                    self.missing_refs.add(pred)
        for pred in self.waiting:
            if pred in self.canonical_ids:
                raise StreamFallback(f"causal predecessor sorted after its dependent: {pred}")
        self.rows_total = sum(stream.rows for stream in streams)
        self.frontier = [stream.frontier_entry() for stream in streams]
        self.missing = sorted(p for p in self.missing_refs if p not in self.canonical_ids)


class Replay:
    """Result of a bounded row-zero replay: states plus their file frontier."""

    __slots__ = ("threads", "wishes", "projections", "startup", "router", "frontier", "max_order",
                 "missing", "facts", "ids", "stats")

    def __init__(self, threads, wishes, frontier, max_order_value, missing, facts, ids,
                 stats=None, projections=None, startup=None, router=None):
        self.threads = threads
        self.wishes = wishes
        self.projections = projections
        self.startup = startup
        self.router = router
        self.frontier = frontier
        self.max_order = max_order_value
        self.missing = missing
        self.facts = facts
        self.ids = ids
        self.stats = stats or {}


def _stream_replay(home, *, facts_root=None, batch=5000, stop=None):
    from .factcodec import encode_batch
    from .projectviews import ProjectionState
    from .routerviews import RouterState
    from .startupviews import StartupState
    from .threadviews import ThreadViews
    from .wishviews import WishState
    tstate = ThreadViews()
    wstate = WishState()
    pstate = ProjectionState()
    sstate = StartupState()
    rstate = RouterState()
    stream = CanonicalStream(home, facts_root=facts_root, stop=stop)
    chunk = []

    def flush():
        if chunk:
            with encode_batch():
                wstate.ingest(chunk)
                tstate.ingest(chunk)
                pstate.ingest(chunk)
                sstate.ingest(chunk)
                rstate.ingest(chunk)
            chunk.clear()

    for fact in stream:
        if stop is not None and stop.is_set():
            raise ReplayStopped()
        chunk.append(fact)
        if len(chunk) >= batch:
            flush()
    flush()
    rstate.ingest_renewals(stream.renewals.values())
    return Replay(tstate, wstate, stream.frontier, _max_order_value(stream.max_key),
                  stream.missing, stream.facts_count, stream.canonical_ids,
                  {"rows": stream.rows_total, "duplicates": stream.duplicates,
                   "renewal_rows": stream.renewal_rows,
                   "renewal_winners": len(stream.renewals),
                   "facts": stream.facts_count}, pstate, sstate, rstate)


def _full_replay(home, stop=None):
    """Canonical row-zero replay through the ordinary full reader (safe fallback).

    ``stop`` is honoured per file and per line of the reader's cold scan; a
    stop during this fallback raises :class:`ReplayStopped` and installs nothing.
    """
    from .ledger import LedgerReader, ScanStopped
    from .projectviews import ProjectionState
    from .routerviews import RouterState
    from .startupviews import StartupState
    from .threadviews import ThreadViews
    from .wishviews import WishState
    viewer = LedgerReader(stop=stop)
    try:
        view = viewer.now(home)
    except ScanStopped:
        raise ReplayStopped()
    facts = list(view)
    tstate = ThreadViews()
    tstate.ingest(facts)
    wstate = WishState()
    wstate.ingest(facts)
    pstate = ProjectionState()
    pstate.ingest(facts)
    sstate = StartupState()
    sstate.ingest(facts)
    rstate = RouterState()
    rstate.ingest(facts)
    frontier = frontier_from_streams(viewer.streams, home.root / "ledger" / "facts")
    if frontier is None:
        # An unverifiable frontier must never be published: a checkpoint with
        # missing entries would be rejected as stale and force another replay.
        raise Fallback("cannot identify fact files for the replay frontier")
    return Replay(tstate, wstate, frontier,
                  max_order(facts), sorted(view.missing), len(facts),
                  {f.id for f in facts}, {"fallback": "full"}, pstate, sstate, rstate)


def replay(home, *, facts_root=None, stop=None):
    """Bounded row-zero replay; falls back to the canonical full fold when the
    files are not sorted by replay order or carry an out-of-order causal edge.

    ``stop`` (a ``threading.Event``) is checked every fact so a shutdown can
    end a long replay promptly with :class:`ReplayStopped`.
    """
    try:
        return _stream_replay(home, facts_root=facts_root, stop=stop)
    except StreamFallback:
        if stop is not None and stop.is_set():
            raise ReplayStopped()
        return _full_replay(home, stop=stop)


class ResumedIds:
    """Prefix id membership for a resumed Checkpointer without the stored id set.

    Every prefix id existed at the checkpoint except the ids in ``missing``.
    ``base`` is an exact oracle (the writer lane's index keys: every id on
    disk); a tail fact may also name an id in the tail. Without an oracle an
    unknown id not listed missing is treated as an older ledger id.
    """
    __slots__ = ("base", "prefix_missing", "tail")

    def __init__(self, base, prefix_missing, tail_ids):
        self.base = base
        self.prefix_missing = set(prefix_missing)
        self.tail = set(tail_ids)

    def __contains__(self, ident):
        if ident in self.tail:
            return True
        if ident in self.prefix_missing:
            return False
        if self.base is not None:
            return ident in self.base
        return True

    def add(self, ident):
        self.tail.add(ident)

    def folded(self, ident):
        """True only for an id this checkpointer has already folded as tail.

        ``base`` is the live writer index (every id on disk at resume time and
        any appended since): it answers prefix membership for predecessor
        checks, never whether a fact past the frontier is already folded.
        """
        return ident in self.tail


def resume_replay(home, *, known_ids=None, stop=None):
    """Restore the Checkpointer states from verified v3 checkpoints plus their tail.

    The four v3 view facts (thread-reads, wishes, projections, startup) must
    all exist, not be legacy, and share one frontier, high-water clock and
    missing list, as one ``build_checkpoint_facts`` writes them. ``read_tail``
    verifies every file's continuity, rejects late facts and resolved
    predecessors, and returns only the rows past that frontier. Any failure
    raises :class:`Fallback` so the caller replays from row zero.
    """
    from .projectviews import Fallback as ProjFallback, ProjectionState
    from .routerviews import Fallback as RouterFallback, RouterState
    from .startupviews import Fallback as StartFallback, StartupState
    from .threadviews import ThreadViews
    from .wishviews import Fallback as WishFallback, WishState, _Digest, wish_from_row
    founds = [find_checkpoint(home, (view,)) for view in
              (VIEW_WISHES, VIEW_THREADS, VIEW_PROJECTIONS, VIEW_STARTUP, VIEW_ROUTER)]
    if any(found is None for found in founds):
        raise Fallback("no complete v3 checkpoint set")
    if any(found.get("legacy") for found in founds):
        raise Fallback("legacy checkpoint cannot be resumed")
    base = founds[0]["data"]
    frontier_entries = base.get("frontier")
    if not isinstance(frontier_entries, list):
        raise Fallback("checkpoint frontier missing")
    for found in founds[1:]:
        data = found["data"]
        if (data.get("frontier") != frontier_entries
                or data.get("max_order") != base.get("max_order")
                or (data.get("missing") or []) != (base.get("missing") or [])):
            raise Fallback("checkpoint views do not share one frontier")
    tail, scanned_frontier = _tail_scan(home, base, stop=stop)
    found_w, found_t, found_p, found_s, found_r = founds
    # thread-reads
    tdata = found_t["data"]
    views = tdata.get("views")
    if not isinstance(views, dict) or not isinstance(views.get("thread-reads"), dict):
        raise Fallback("checkpoint views missing")
    tcounts = tdata.get("counts") or {}
    tdigests = tdata.get("digests") or {}
    try:
        tstate = ThreadViews.from_data(
            views["thread-reads"], count=tcounts.get("thread-reads", 0),
            digest=tdigests.get("thread-reads"))
    except Exception as exc:
        raise Fallback(f"malformed thread-reads checkpoint: {type(exc).__name__}: {exc}") from exc
    ordered_tail = union(tail) if tail else []
    if ordered_tail:
        tstate.ingest(ordered_tail)
    # wishes: rows decode in chunks; _reverse_undo restores the raw rows a
    # live state holds before finalize, so later ingest + snapshot re-finalizes
    # them the way the live writer would.
    wdata = found_w["data"]
    wcounts = wdata.get("counts") or {}
    wdigests = wdata.get("digests") or {}
    packed_state, packed_index = wdata.get("wishes_state"), wdata.get("wishes_index")
    rows_text = wdata.get("wishes_rows")
    if not all(isinstance(x, (str, bytes, bytearray, memoryview))
               for x in (packed_state, packed_index, rows_text)):
        raise Fallback("wishes checkpoint missing")
    try:
        globals_ = _unpack(packed_state)
        index = _unpack(packed_index)
        wstate = WishState.restore_globals(globals_)
        wstate.count = int(wcounts.get("wishes", 0))
        if wdigests.get("wishes") is not None:
            wstate.digest = _Digest(wdigests.get("wishes"))
        wstate.order = {str(k): int(v) for k, v in (globals_.get("order") or {}).items()}
        binary = isinstance(rows_text, (bytes, bytearray, memoryview))
        text = rows_text if binary else str(rows_text).encode()
        sizes = index["sizes"]
        off = 0
        for size in sizes:
            if stop is not None and stop.is_set():
                raise ReplayStopped()
            if binary:
                chunk = bytes(text[off:off + int(size)])
                off += int(size)
            else:
                chars = 4 * ((int(size) + 2) // 3)
                chunk = base64.b64decode(text[off:off + chars])
                off += chars
            raw = zlib.decompress(chunk)
            for line in raw.splitlines():
                if not line:
                    continue
                record = json.loads(line)
                row = _reverse_undo(record["w"], record.get("u"))
                wstate.found[row["id"]] = wish_from_row(row)
    except (Fallback, ReplayStopped):
        raise
    except WishFallback as exc:
        raise Fallback(str(exc)) from exc
    except Exception as exc:
        raise Fallback(f"malformed wishes checkpoint: {type(exc).__name__}: {exc}") from exc
    # projections and startup
    pdata = found_p["data"]
    packed_p = pdata.get("projections_zlib")
    if not isinstance(packed_p, (str, bytes, bytearray, memoryview)):
        raise Fallback("projections checkpoint missing")
    pcounts = pdata.get("counts") or {}
    pdigests = pdata.get("digests") or {}
    try:
        pstate = ProjectionState.from_data(
            _unpack(packed_p), count=pcounts.get("projections", 0),
            digest=pdigests.get("projections"))
        if ordered_tail:
            pstate.ingest(ordered_tail)
    except Fallback:
        raise
    except ProjFallback as exc:
        raise Fallback(str(exc)) from exc
    except Exception as exc:
        raise Fallback(f"malformed projections checkpoint: {type(exc).__name__}: {exc}") from exc
    sdata = found_s["data"]
    packed_s = sdata.get("startup_zlib")
    if not isinstance(packed_s, (str, bytes, bytearray, memoryview)):
        raise Fallback("startup checkpoint missing")
    scounts = sdata.get("counts") or {}
    sdigests = sdata.get("digests") or {}
    try:
        sstate = StartupState.from_data(
            _unpack(packed_s), count=scounts.get("startup", 0),
            digest=sdigests.get("startup"))
        if ordered_tail:
            sstate.ingest(ordered_tail)
    except Fallback:
        raise
    except StartFallback as exc:
        raise Fallback(str(exc)) from exc
    except Exception as exc:
        raise Fallback(f"malformed startup checkpoint: {type(exc).__name__}: {exc}") from exc
    # router: the compact fold/route state, restored with the tail in canonical order.
    rdata = found_r["data"]
    packed_r = rdata.get("router_zlib")
    if not isinstance(packed_r, (str, bytes, bytearray, memoryview)):
        raise Fallback("router checkpoint missing")
    rcounts = rdata.get("counts") or {}
    rdigests = rdata.get("digests") or {}
    try:
        rstate = RouterState.from_data(
            _unpack(packed_r), count=rcounts.get("router", 0),
            digest=rdigests.get("router"), pool=getattr(home, "fact_pool", None))
        if tail:
            rstate.ingest(union(tail))
    except Fallback:
        raise
    except RouterFallback as exc:
        raise Fallback(str(exc)) from exc
    except Exception as exc:
        raise Fallback(f"malformed router checkpoint: {type(exc).__name__}: {exc}") from exc
    # The wishes' tail folds last: the router's letters settle a citation that
    # the bounded letter index does not hold.
    wstate.letters = rstate.letter
    if ordered_tail:
        try:
            wstate.ingest(ordered_tail)
        except WishFallback as exc:
            raise Fallback(str(exc)) from exc
        except Exception as exc:
            raise Fallback(f"malformed wishes checkpoint: {type(exc).__name__}: {exc}") from exc
    # Clocks, missing predecessors and the id oracle for later advances.
    clock = base.get("max_order")
    best = None if clock is None else (int(clock[0]), int(clock[1]), str(clock[2]), str(clock[3]))
    for fact in tail:
        key = _order_tuple(fact)
        if best is None or key > best:
            best = key
    prefix_missing = set(str(x) for x in (base.get("missing") or ()))
    tail_ids = {fact.id for fact in tail}
    resolved = ResumedIds(known_ids, prefix_missing, tail_ids)
    missing = set(prefix_missing)
    for fact in tail:
        missing.discard(fact.id)
    for fact in tail:
        for pred in fact.after:
            if pred not in resolved:
                missing.add(pred)
    max_order_value = None if best is None else [best[0], best[1], best[2], best[3]]
    return Replay(tstate, wstate, scanned_frontier,
                  max_order_value, sorted(missing), len(tail), resolved,
                  {"resumed": True, "tail_facts": len(tail)}, pstate, sstate, rstate)


# ------------------------------------------------------------ checkpoint facts
# Checkpoints live beside the fact log, not in it: one file per install,
# replaced atomically on each publish (ledger/checkpoints/<install>/set.bin).
# The append-only views.jsonl of earlier revisions appended a full set per
# publish and nothing pruned it. Here the file is always exactly one set: the
# previous set disappears in the same os.replace, the fact log receives no
# checkpoint rows, and full readers, shuttle and renewals never scan it.
CKPT_MAGIC = b"BRNRD-CKPT-1\n"
_CKPT_CACHE: dict = {}
_CKPT_LOCK = threading.Lock()


def checkpoint_file(home) -> Path:
    return home.root / "ledger" / "checkpoints" / home.install_id() / "set.bin"


def checkpoint_exists(home) -> bool:
    return checkpoint_file(home).is_file() or (home.facts_dir() / "views.jsonl").is_file()


def _pack(obj) -> bytes:
    # marshal is compact and exact for the JSON-shaped state these views
    # serialize; zlib 6 balances bytes per publish against lane hold time.
    return zlib.compress(marshal.dumps(obj), 6)


def _pack_router_rows(rows):
    from itertools import islice

    batch = list(islice(rows, 2048))
    if len(batch) < 2048:
        return batch
    chunks = [zlib.compress(marshal.dumps(batch), 1)]
    while batch := list(islice(rows, 2048)):
        chunks.append(zlib.compress(marshal.dumps(batch), 1))
    return {"chunks": chunks}


def _unpack(packed):
    if isinstance(packed, (bytes, bytearray, memoryview)):
        raw = zlib.decompress(packed)
        try:
            return marshal.loads(raw)
        except (ValueError, EOFError, TypeError):
            return json.loads(raw)
    # Legacy rows stored base64(zlib(json)) text.
    return json.loads(zlib.decompress(base64.b64decode(packed)))


def _atomic_write_bytes(path: Path, parts) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as handle:
        handle.writelines(parts)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_checkpoint_facts(home, facts) -> int:
    """Publish one complete checkpoint set to the side store; its byte size.

    Blob fields move out of the JSON header as raw compressed bytes (no
    base64), and the frontier/high-water/missing triple shared by every view
    is written once. Returns the bytes written, so callers and tests can bound
    a publish; the replaced file leaves exactly one set on disk.
    """
    rows, blobs, payload, shared = [], [], [], {}
    for fact in facts:
        row = fact.row()
        original = row.get("data")
        if not isinstance(original, dict):
            raise ValueError("checkpoint fact data must be a mapping")
        data = dict(original)  # Fact.row shares the data dict: never mutate it
        row["data"] = data
        for key in ("frontier", "max_order", "missing"):
            if key in data:
                value = data.pop(key)
                shared.setdefault(key, value)
        view = data.get("view")
        for field in _BLOB_FIELDS:
            value = data.get(field)
            if isinstance(value, (bytes, bytearray, memoryview)):
                raw = bytes(value)
                data[field] = ""
                blobs.append([view, field, len(raw)])
                payload.append(raw)
        rows.append(row)
    header = {"rows": rows, "blobs": blobs, "shared": shared}
    head = json.dumps(header, sort_keys=True, separators=(",", ":")).encode()
    parts = (CKPT_MAGIC, head, b"\n", *payload)
    target = checkpoint_file(home)
    # A crash between temp creation and replace leaves .set.bin.<pid>.tmp
    # beside the set; the next publish (sole writer, or the audit repair) clears
    # any temp that is not this process's own.
    try:
        own = f".{target.name}.{os.getpid()}.tmp"
        for stale in target.parent.glob(f".{target.name}.*.tmp"):
            if stale.name != own:
                stale.unlink(missing_ok=True)
    except OSError:
        pass
    _atomic_write_bytes(target, parts)
    with _CKPT_LOCK:
        _CKPT_CACHE.pop(str(target), None)
    return sum(map(len, parts))


def _parse_checkpoint_set(data: bytes):
    """(header, payload memoryview) of a side-store file, or None."""
    if not data.startswith(CKPT_MAGIC):
        return None
    start = len(CKPT_MAGIC)
    cut = data.find(b"\n", start)
    if cut < 0:
        return None
    try:
        header = json.loads(data[start:cut])
    except ValueError:
        return None
    if (not isinstance(header, dict) or not isinstance(header.get("rows"), list)
            or not isinstance(header.get("blobs"), list)
            or not isinstance(header.get("shared"), dict)):
        return None
    return header, memoryview(data)[cut + 1:]


def load_checkpoint_set(home):
    """The side set's view rows as fresh dicts (None when absent or unreadable).

    The parsed header and the payload bytes are cached by the file's stat
    stamp; each call builds fresh small row/data dicts whose blob fields are
    memoryview slices of the payload, so a caller that pops or mutates a field
    cannot disturb another reader.
    """
    target = checkpoint_file(home)
    key = str(target)
    try:
        with open(target, "rb") as handle:
            st = os.fstat(handle.fileno())
            stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            with _CKPT_LOCK:
                cached = _CKPT_CACHE.get(key)
            if cached is not None and cached[0] == stamp:
                header, payload = cached[1], cached[2]
            else:
                parsed = _parse_checkpoint_set(handle.read())
                if parsed is None:
                    return None
                header, payload = parsed
                with _CKPT_LOCK:
                    _CKPT_CACHE[key] = (stamp, header, payload)
    except OSError:
        return None
    shared = header["shared"]
    entries = []
    for row in header["rows"]:
        if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
            return None
        data = dict(row["data"])
        for name, value in shared.items():
            data.setdefault(name, value)
        entries.append((dict(row), data))
    by_view = {str(data.get("view")): (row, data) for row, data in entries}
    offset = 0
    for item in header["blobs"]:
        if not isinstance(item, list) or len(item) != 3:
            return None
        view, field, length = item
        target_entry = by_view.get(str(view))
        if target_entry is None or not isinstance(length, int) or length < 0:
            return None
        if offset + length > len(payload):
            return None
        target_entry[1][field] = payload[offset:offset + length]
        offset += length
    return [dict(row, data=data) for row, data in entries]


def _ask_stub(wid: str, row: dict):
    from .needs import WAITING
    from .wishes import ONBOARDING_WISH
    verdict = row.get("verdict")
    verdict_state = str(verdict.get("as") or "") if isinstance(verdict, dict) else ""
    results = row.get("results") or []
    delivered_at = max((r.get("at") or "" for r in results if r.get("delivered")), default="")
    heard_at = row.get("heard_at") or ""
    needs_after = bool(delivered_at) and any(
        isinstance(n, dict) and n.get("state") in WAITING and (n.get("at") or "") > delivered_at
        for n in (row.get("needs") or {}).values())
    reads = row.get("reads") or []
    onboarding = (not row.get("parent")) and row.get("line") == ONBOARDING_WISH
    return [wid, row.get("thread") or "", row.get("parent") or "", 1 if onboarding else 0,
            float(row.get("deferred_until") or 0), verdict_state,
            1 if row.get("answer") else 0, delivered_at, heard_at, 1 if needs_after else 0,
            str(row.get("line") or ""), 1 if row.get("origin") == "derived" else 0,
            str(row.get("at") or ""),
            str((results[-1] or {}).get("ref") or "") if results else "",
            1 if results else 0,
            1 if any(isinstance(r, dict) and r.get("by") == "person" for r in reads) else 0,
            1 if reads else 0]


def _checkpoint_frontier(home, frontier, install):
    """The frontier a checkpoint fact carries, including its own fact file.

    ``views.jsonl`` gets its exact end just before this batch is appended, so
    even the very first checkpoint records where its own rows begin. A reader
    then verifies the bytes before that offset, streams past the checkpoint
    rows (payloads never parsed) and folds any other row in the file, whether
    written before or after the checkpoint. Without the entry an unseen
    ``views.jsonl`` could hide a non-checkpoint row appended later.
    """
    rel = f"{install}/views.jsonl"
    path = home.facts_dir() / "views.jsonl"
    end, tail, head, generation = 0, b"", b"", ""
    try:
        with facts_lock(path.parent, shared=True):
            generation = read_generation(path)
            with path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                end = handle.tell()
                if end:
                    tail_len = min(TAIL, end)
                    handle.seek(end - tail_len)
                    tail = handle.read(tail_len)
                    if len(tail) != tail_len:
                        end, tail = 0, b""
                    else:
                        handle.seek(0)
                        head = handle.read(min(BLOCK, end))
                        if len(head) != min(BLOCK, end):
                            end, tail, head = 0, b"", b""
    except OSError:
        end, tail, head, generation = 0, b"", b"", ""
    own = _entry(rel, end, tail, head, generation)
    entries = [list(entry) for entry in (frontier or [])
               if not (isinstance(entry, list) and entry and entry[0] == rel)]
    entries.append(own)
    entries.sort(key=lambda row: row[0] if row and isinstance(row[0], str) else "")
    return entries


def build_checkpoint_facts(home, tstate, wstate, *, frontier, max_order_value,
                           missing, next_check=None, pstate=None, sstate=None, rstate=None):
    """Serialize the two v3 checkpoint facts from the current view states.

    Returns ``[threads_fact, wishes_fact]``; the wishes fact is aimed to sit
    last so a wishes reader parses one line. The states are left usable for
    further incremental ingest (``snapshot`` restores before mutating).
    """
    rows, globals_ = wstate.snapshot()
    items = sorted((str(row.get("thread") or ""), wid) for wid, (row, _undo) in rows.items())
    chunks = []
    sizes = []
    segments = []
    for start in range(0, len(items), CHUNK):
        part = items[start:start + CHUNK]
        threads = sorted({thread for thread, _wid in part})
        lines = []
        for _thread, wid in part:
            row, undo = rows[wid]
            record = {"w": row}
            if undo:
                record["u"] = undo
            lines.append(json.dumps(record, separators=(",", ":")).encode())
        compressed = zlib.compress(b"\n".join(lines), 6)
        sizes.append(len(compressed))
        # Each chunk is compressed on its own, so a reader can slice one
        # chunk's bytes without decoding the whole store (legacy rows hold
        # the same chunks base64-encoded as text).
        segments.append(compressed)
        chunks.append([threads, [wid for _thread, wid in part]])
    asks = []
    for wid, (row, _undo) in rows.items():
        if row.get("sender") == "resident":
            asks.append(_ask_stub(wid, row))
    order_map = globals_.get("order") or {}
    accepted_ids = sorted(str(x) for x in (globals_.get("accepted") or ()))
    accepted_set = set(accepted_ids)
    orders, accepted_counts = [], {}
    for thread, wid in items:
        orders.append(int(order_map.get(wid, 0)))
        if wid in accepted_set:
            accepted_counts[thread] = accepted_counts.get(thread, 0) + 1
    index = {"chunks": chunks, "sizes": sizes, "asks": asks, "orders": orders,
             "accepted": accepted_counts, "accepted_ids": accepted_ids}
    small = {
        "senders": globals_["senders"], "gens": globals_["gens"],
        "writers": globals_["writers"], "newest_router": globals_["newest_router"],
        "place": globals_["place"],
    }
    install = home.install_id()
    common = {
        "version": COMPACT_VERSION,
        "frontier": _checkpoint_frontier(home, frontier, install),
        "max_order": max_order_value,
        "missing": list(missing or ()),
    }
    threads = Fact(kind="view.checkpoint", by=f"loom:{install}", data={
        **common,
        "view": VIEW_THREADS,
        "counts": {"thread-reads": tstate.count},
        "digests": {"thread-reads": tstate.digest.hexdigest()},
        "views": {"thread-reads": tstate.to_data()},
        "next_check": next_check,
    })
    wishes = Fact(kind="view.checkpoint", by=f"loom:{install}", data={
        **common,
        "view": VIEW_WISHES,
        "counts": {"wishes": wstate.count},
        "digests": {"wishes": wstate.digest.hexdigest()},
        "wishes_index": _pack(index),
        "wishes_rows": b"".join(segments),
        "wishes_state": _pack(globals_),
        "wishes_small": _pack(small),
    })
    out = [threads, wishes]
    if pstate is not None:
        out.append(Fact(kind="view.checkpoint", by=f"loom:{install}", data={
            **common,
            "view": VIEW_PROJECTIONS,
            "counts": {"projections": pstate.count},
            "digests": {"projections": pstate.digest_text()},
            "projections_zlib": _pack(pstate.to_data()),
        }))
    if sstate is not None:
        out.append(Fact(kind="view.checkpoint", by=f"loom:{install}", data={
            **common,
            "view": VIEW_STARTUP,
            "counts": {"startup": sstate.count},
            "digests": {"startup": sstate.digest_text()},
            "startup_zlib": _pack(sstate.to_data(thin_recovered=(
                rstate is not None and
                len(rstate.extra_of_kind("loom.recovered")) >= len(sstate.recovered)
            ))),
        }))
    if rstate is not None:
        out.append(Fact(kind="view.checkpoint", by=f"loom:{install}", data={
            **common,
            "view": VIEW_ROUTER,
            "counts": {"router": rstate.count},
            "digests": {"router": rstate.digest_text()},
            "router_zlib": _pack(rstate.to_data(row_packer=_pack_router_rows)),
        }))
    return out


# ------------------------------------------------------------ compact read view
class _AskStub:
    """A resident ask row from the compact index; ``open`` matches Wish.state.

    A rich stub (17 fields) also renders ``wish_line`` exactly without
    decoding its chunk: ``wish()`` builds the same Wish-shaped view.
    """

    __slots__ = ("id", "thread", "parent", "line", "deferred_until", "sender",
                 "_verdict_state", "_answered", "_delivered_at", "_heard_at", "_needs_after",
                 "_rich", "_derived", "_at", "_ref", "_has_results", "_read_person", "_has_reads")

    def __init__(self, row):
        from .wishes import ONBOARDING_WISH
        (self.id, self.thread, self.parent, onboarding, self.deferred_until,
         self._verdict_state, answered, self._delivered_at, self._heard_at,
         needs_after) = row[:10]
        self.line = ONBOARDING_WISH if onboarding else ""
        self.sender = "resident"
        self._answered = bool(answered)
        self._needs_after = bool(needs_after)
        self._rich = len(row) >= 17
        if self._rich:
            self.line = str(row[10] or "")
            self._derived = bool(row[11])
            self._at = str(row[12] or "")
            self._ref = str(row[13] or "")
            self._has_results = bool(row[14])
            self._read_person = bool(row[15])
            self._has_reads = bool(row[16])

    def wish(self):
        """A Wish carrying what ``wish_line`` reads, or None for a short stub."""
        if not self._rich:
            return None
        from .wishes import Wish
        results = ([{"ref": self._ref, "at": self._delivered_at or "",
                     "delivered": bool(self._delivered_at)}] if self._has_results else [])
        reads = ([{"by": "person"}] if self._read_person else
                 [{"by": "other"}] if self._has_reads else [])
        return Wish(
            self.id, sender="resident", line=self.line, thread=self.thread,
            parent=self.parent, origin=("derived" if self._derived else "said"),
            at=self._at, reads=reads, results=results,
            verdict={"as": self._verdict_state} if self._verdict_state else None,
            answer=("x" if self._answered else ""), heard_at=self._heard_at,
            deferred_until=self.deferred_until,
            needs=({0: {"at": "9999", "state": "open"}} if self._needs_after else {}))

    @property
    def open(self) -> bool:
        from .wishes import EXPIRES, SHUT
        if self._verdict_state in SHUT or self._answered:
            return False
        if self._delivered_at and not self._needs_after:
            if (self._heard_at <= self._delivered_at
                    and datetime.now(timezone.utc) - datetime.fromisoformat(self._delivered_at) > EXPIRES):
                return False
        return True

    def deferred(self, now: float) -> bool:
        return now < self.deferred_until


def _reverse_undo(row: dict, undo):
    """Undo finalize's derived mutations on one stored row, as raw state."""
    if not undo:
        return row
    if "scoped" in undo:
        row["verdict"] = undo["scoped"]
    if "cross" in undo:
        needs = row.get("needs") or {}
        for n, raw in undo["cross"].items():
            needs[int(n)] = raw
        row["needs"] = needs
    auto = set(undo.get("auto") or ())
    if auto:
        for result in row.get("results") or []:
            if result.get("delivery_id") in auto:
                result["delivered"] = False
                result.pop("held", None)
    return row


class CompactWishes(Mapping):
    """The wishes projection from a v3 compact checkpoint plus its tail.

    Rows are decoded one chunk at a time and only for the ids a caller asks
    for. When the tail is non-empty, only the wishes the tail can change are
    restored raw, ingested and finalized; every other stored row is already
    final and is served as is.
    """

    def __init__(self, home, found, tail_facts, *, letters=None):
        self.home = home
        self.id = found["id"]
        self.data = found["data"]
        self._letters = letters  # see WishState.letters
        self.tail = list(tail_facts)
        self._index = None
        self._payload = None
        self._offsets = None
        self._sizes = None
        self._chunks = None
        self._asks = None
        self._id_chunk = None
        self._thread_chunks = None
        # Decoded chunks, kept for the view's life: a caller that walks the
        # mapping once per thread (runtime threads, the board) would otherwise
        # re-inflate every chunk on each pass.
        self._chunk_cache: dict = {}
        # Each stored wish is built once for the view's life. A boundary render
        # walks the whole mapping about ten times (queues, waits, the goal rows),
        # and a Wish built per value read was about 10,000 builds a render
        # (2026-12-21). Readers never change a Wish; a LedgerView has always
        # handed every reader the same objects. The tail is checked first, so
        # a wish the tail moved is never served from here.
        self._built: dict = {}
        self._raw_rows: dict[str, bytes] = {}
        self._small = None
        self._tail_checked = False
        self._tail_wishes = {}
        self._tail_state = None
        if self.tail:
            # Fold the tail at load time so an un-resumable tail raises Fallback
            # here, where readers catch it and fold from row zero.
            from .wishviews import Fallback as WishFallback
            self._tail_checked = True
            try:
                self._build_tail()
            except Fallback:
                raise
            except WishFallback as exc:
                raise Fallback(str(exc)) from exc
            except Exception as exc:
                raise Fallback(f"malformed wishes checkpoint tail: {type(exc).__name__}: {exc}") from exc
        # Validate the index at load time: a damaged zlib/marshal/newer-Python
        # index blob raises Fallback here, where callers fall back to the full
        # wishes fold, instead of escaping later as zlib.error or KeyError.
        try:
            self._load_index()
        except Fallback:
            raise
        except Exception as exc:
            raise Fallback(f"malformed wishes checkpoint: {type(exc).__name__}: {exc}") from exc

    # -- index and chunks
    def _load_index(self):
        if self._index is not None:
            return
        try:
            index = _unpack(self.data["wishes_index"])
        except Exception as exc:
            raise Fallback(f"malformed wishes index: {type(exc).__name__}: {exc}") from exc
        self._chunks = index["chunks"]
        self._sizes = index["sizes"]
        self._asks = index["asks"]
        rows_text = self.data.pop("wishes_rows")
        self._row_binary = isinstance(rows_text, (bytes, bytearray, memoryview))
        self._row_text = (rows_text if self._row_binary else rows_text.encode())
        # Chunk offsets: compressed byte lengths in the side store, or legacy
        # base64 character offsets (each chunk padded to a 4-char group).
        self._char_offsets = []
        self._byte_offsets = []
        total = 0
        for size in self._sizes:
            self._char_offsets.append(total)
            self._byte_offsets.append(total)
            total += int(size) if self._row_binary else 4 * ((int(size) + 2) // 3)
        self._id_chunk = {}
        self._thread_chunks = {}
        flat = []
        for ci, (threads, ids) in enumerate(self._chunks):
            for thread in threads:
                self._thread_chunks.setdefault(thread, []).append(ci)
            for wid in ids:
                self._id_chunk[wid] = ci
                flat.append(wid)
        orders = index.get("orders") or []
        self._order = {wid: int(orders[i]) for i, wid in enumerate(flat) if i < len(orders)}
        self._order_base = max(self._order.values(), default=0) + 1
        self._accepted_counts = {str(k): int(v) for k, v in (index.get("accepted") or {}).items()}
        self._accepted_ids = {str(x) for x in (index.get("accepted_ids") or ())}
        self._index = index

    def _decode_chunk(self, ci):
        cached = self._chunk_cache.get(ci)
        if cached is not None:
            return cached
        try:
            if self._row_binary:
                start = self._byte_offsets[ci]
                raw = zlib.decompress(self._row_text[start:start + int(self._sizes[ci])])
            else:
                start = self._char_offsets[ci]
                chars = 4 * ((int(self._sizes[ci]) + 2) // 3)
                raw = zlib.decompress(base64.b64decode(self._row_text[start:start + chars]))
            out = {}
            for line in raw.splitlines():
                if not line:
                    continue
                record = json.loads(line)
                row = record["w"]
                out[row["id"]] = (row, record.get("u"))
        except Exception as exc:
            raise Fallback(f"malformed wishes chunk: {type(exc).__name__}: {exc}") from exc
        self._chunk_cache[ci] = out
        return out

    def _stored_row(self, wid):
        self._load_index()
        ci = self._id_chunk.get(wid)
        if ci is None:
            return None
        return self._decode_chunk(ci).get(wid)

    def _stored_wish(self, wid, row):
        """The stored row's Wish, built on its first read."""
        wish = self._built.get(wid)
        if wish is None:
            from .wishviews import wish_from_row
            wish = self._built[wid] = wish_from_row(row)
        return wish

    def ingest(self, rows):
        """Extend the tail with later ledger rows; changed wishes re-finalize on
        the next read (or the next read raises Fallback if the tail cannot be
        folded)."""
        rows = list(rows)
        if not rows:
            return self
        self.tail.extend(rows)
        self._tail_checked = False
        self._tail_wishes = {}
        self._tail_state = None
        return self

    def ingest_late_lefts(self, rows, late_ids):
        """Place late left rows before newer inputs for their wish only.

        These rows are newer than the scanned frontier. Only the live tail can
        contain a newer wish creation or a newer left that inherits its steps.
        """
        for fact in rows:
            if fact.id not in late_ids:
                self.tail.append(fact)
                continue
            order = _order_tuple(fact)
            wish = fact.data["wish"]
            for index, later in enumerate(self.tail):
                if (later.kind in ("wish", "wish.left") and later.data.get("wish") == wish
                        and _order_tuple(later) > order):
                    self.tail.insert(index, fact)
                    break
            else:
                self.tail.append(fact)
        self._tail_checked = False
        self._tail_wishes = {}
        self._tail_state = None

    # -- tail
    def _build_tail(self):
        from .wishviews import WishState, _letter_meta, wish_from_row
        globals_ = _unpack(self.data["wishes_state"])
        state = WishState.restore_globals(globals_)
        state.letters = self._letters
        letter_wishes = globals_.get("letter_wishes") or {}
        cross_met = globals_.get("cross_met") or {}
        writer_sensitive = globals_.get("writer_sensitive") or []
        undelivered = globals_.get("undelivered") or []
        cands, cand_meta, letter_links = state.cands, state.cand_meta, state.letter_links
        seeds = set()
        for fact in self.tail:
            kind, data = fact.kind, fact.data
            if kind == "letter":
                cid = str(data.get("id", fact.id))
                seeds.update(letter_wishes.get(cid, ()))
                meta = _letter_meta(fact)
                re_ = str(data.get("re") or "")
                links = [str(x) for x in data.get("links") or ()]
                if meta[2] or meta[3]:
                    if re_ in cands:
                        seeds.add(re_)
                    for link in links:
                        if link in cands:
                            seeds.add(link)
                    for link in letter_links.get(re_, ()):
                        if link in cands:
                            seeds.add(link)
                if data.get("review_asks") or links:
                    for ask, entries in cands.items():
                        if ask in seeds:
                            continue
                        for _place, cand in entries:
                            m = cand_meta.get(cand)
                            if not m:
                                continue
                            if m[3] == cid and (data.get("review_asks") or ask in links):
                                seeds.add(ask)
                                break
                if data.get("closes_ask"):
                    seeds.add(str(data["closes_ask"]))
                if meta[2] and data.get("wish"):
                    seeds.add(str(data["wish"]))
                for link in links:
                    if link in cands:
                        seeds.add(link)
            elif kind == "lease":
                seeds.update(writer_sensitive)
            elif kind in {"loom.started", "router"}:
                seeds.update(undelivered)
            else:
                wid = data.get("wish")
                if wid is not None:
                    seeds.add(str(wid))
                if kind == "wish.need" and isinstance(data.get("of"), dict) and data["of"].get("wish"):
                    seeds.add(str(data["of"]["wish"]))
                if kind == "wish.verdict" and data.get("as") == "answered" and isinstance(data.get("ref"), str):
                    seeds.update(letter_wishes.get(data["ref"], ()))
        loaded = {}
        queue = deque(sorted(seeds))
        while queue:
            wid = queue.popleft()
            if wid in loaded:
                continue
            stored = self._stored_row(wid)
            if stored is None:
                continue
            # Rebuilding the tail must restart from the checkpoint even when a
            # prior read mutated lists or nested needs in its working copy. Every
            # wish fact rebuilds it, so the copy is taken from bytes: a deepcopy of
            # each touched row was most of the fold.
            frozen = self._raw_rows.get(wid)
            if frozen is None:
                row, undo = stored
                frozen = self._raw_rows[wid] = marshal.dumps(_reverse_undo(deepcopy(row), deepcopy(undo)))
            raw = loaded[wid] = marshal.loads(frozen)
            for need in (raw.get("needs") or {}).values():
                of = need.get("of") if isinstance(need, dict) else None
                if isinstance(of, dict) and of.get("wish"):
                    parent = str(of["wish"])
                    if parent not in loaded:
                        queue.append(parent)
            for source in cross_met.get(wid, ()):
                if source not in loaded:
                    queue.append(source)
        for wid, raw in loaded.items():
            state.found[wid] = wish_from_row(raw)
        state.ingest(self.tail)
        state.finalize()
        for wid in state.found:
            if wid not in self._order:
                self._order[wid] = self._order_base + int(getattr(state, "order", {}).get(wid, 0))
        self._tail_wishes = state.found
        self._tail_state = state

    def _ensure_tail(self):
        if self._tail_checked:
            return
        if self.tail:
            self._build_tail()
        self._tail_checked = True

    def validate(self):
        """Fold the tail now so an un-resumable tail raises ``Fallback`` here."""
        self._ensure_tail()
        return self

    def _small_state(self):
        if self._small is None:
            self._small = _unpack(self.data["wishes_small"])
        return self._small

    @property
    def senders(self):
        self._ensure_tail()
        if self._tail_checked and self._tail_state is not None:
            return self._tail_state.senders
        return self._small_state()["senders"]

    @property
    def gens(self):
        self._ensure_tail()
        if self._tail_checked and self._tail_state is not None:
            return self._tail_state.gens
        return self._small_state()["gens"]

    @property
    def writers(self):
        self._ensure_tail()
        if self._tail_checked and self._tail_state is not None:
            return self._tail_state.writers
        return self._small_state()["writers"]

    # -- Mapping
    def __len__(self):
        self._load_index()
        count = len(self._id_chunk)
        if self.tail:
            self._ensure_tail()
            count += sum(1 for wid in self._tail_wishes if wid not in self._id_chunk)
        return count

    def __iter__(self):
        self._load_index()
        self._ensure_tail()
        # Creation order, as the oracle folds them (stored chunks are indexed
        # by thread then id; the order map carries creation order).
        for wid in sorted(self._id_chunk, key=lambda w: self._order.get(w, self._order_base + 10 ** 12)):
            yield wid
        if self.tail:
            fresh = [wid for wid in self._tail_wishes if wid not in self._id_chunk]
            for wid in sorted(fresh, key=lambda w: self._order.get(w, self._order_base + 10 ** 12)):
                yield wid

    def __contains__(self, wid):
        self._load_index()
        if wid in self._id_chunk:
            return True
        if self.tail:
            self._ensure_tail()
            return wid in self._tail_wishes
        return False

    def __getitem__(self, wid):
        self._ensure_tail()
        if self.tail and wid in self._tail_wishes:
            return self._tail_wishes[wid]
        stored = self._stored_row(wid)
        if stored is None:
            raise KeyError(wid)
        return self._stored_wish(wid, stored[0])

    def get(self, wid, default=None):
        try:
            return self[wid]
        except KeyError:
            return default

    def line_of(self, wid):
        self._ensure_tail()
        if self.tail and wid in self._tail_wishes:
            return self._tail_wishes[wid].line
        stored = self._stored_row(wid)
        return "" if stored is None else str(stored[0].get("line") or "")

    def order_of(self, wid):
        """The wish's creation order in the fold (insertion order of the oracle)."""
        self._load_index()
        self._ensure_tail()
        return self._order.get(wid, self._order_base + 10 ** 12)

    def accepted_count(self, thread=None):
        """How many finalized wishes have verdict accepted, for the thread or all."""
        self._load_index()
        self._ensure_tail()
        if thread is None:
            total = sum(self._accepted_counts.values())
            if self.tail:
                for wid, wish in self._tail_wishes.items():
                    now = bool(wish.verdict and wish.verdict.get("as") == "accepted")
                    if (wid in self._accepted_ids) != now:
                        total += 1 if now else -1
            return total
        total = int(self._accepted_counts.get(thread, 0))
        if self.tail:
            for wid, wish in self._tail_wishes.items():
                # The stored count filed an accepted wish under its checkpoint
                # thread; subtract that even when the wish stayed accepted and
                # only moved to another thread.
                stored = self._stored_row(wid) if wid in self._id_chunk else None
                was = (wid in self._accepted_ids and stored is not None
                       and str(stored[0].get("thread") or "") == thread)
                now = (bool(wish.verdict and wish.verdict.get("as") == "accepted")
                       and wish.thread == thread)
                if was != now:
                    total += 1 if now else -1
        return total

    def iter_rows(self, thread=None):
        """Every wish (decoded one chunk at a time), optionally one thread's."""
        self._load_index()
        self._ensure_tail()
        rows = []
        if thread is not None:
            chunk_ids = self._thread_chunks.get(thread, [])
        else:
            chunk_ids = range(len(self._chunks))
        for ci in chunk_ids:
            decoded = self._decode_chunk(ci)
            for wid, (row, _undo) in decoded.items():
                if wid in self._tail_wishes:
                    continue  # served below with its current thread and state
                wish = self._stored_wish(wid, row)
                if thread is None or wish.thread == thread:
                    rows.append(wish)
        if self.tail:
            for _wid, wish in self._tail_wishes.items():
                if thread is None or wish.thread == thread:
                    rows.append(wish)
        rows.sort(key=lambda w: self.order_of(w.id))
        return iter(rows)

    def iter_chunk_rows(self):
        """Each stored row exactly once (internal/measurement helper)."""
        self._load_index()
        from .wishviews import wish_from_row
        self._ensure_tail()
        for wid in self._id_chunk:
            if self.tail and wid in self._tail_wishes:
                continue
            stored = self._stored_row(wid)
            yield wish_from_row(stored[0])

    def ask_rows(self):
        self._load_index()
        self._ensure_tail()
        seen = set()
        if self.tail:
            for wid, wish in self._tail_wishes.items():
                seen.add(wid)
                if wish.sender == "resident":
                    yield wish
        for stub in self._asks:
            if stub[0] in seen:
                continue
            yield _AskStub(stub)

    def to_wishes(self):
        return self

    def digest(self):
        return (self.data.get("digests") or {}).get("wishes")


class _LazyWishPool(Mapping):
    """``{w-id: line}`` without decoding rows until a candidate line is shown."""

    def __init__(self, view):
        self._view = view
        self._keys = None

    def __iter__(self):
        if self._keys is None:
            self._keys = list(self._view)
        return iter(self._keys)

    def __len__(self):
        return len(self._view)

    def __getitem__(self, key):
        if key not in self._view:
            raise KeyError(key)
        return self._view.line_of(key)


# ------------------------------------------------------------------- loading
def _legacy_relevant(rows, kinds, count, digest):
    """Relevant facts after a legacy checkpoint's embedded prefix.

    A legacy checkpoint written by hand or by a reader helper may carry no
    frontier, so ``read_tail`` returns the whole ledger; when its stored count
    and digest match the first ``count`` relevant facts of ``rows``, those are
    the embedded prefix and are left out. A checkpoint with a real frontier
    starts after its prefix, so its rows never match that digest and are kept.
    """
    relevant = [f for f in rows if f.kind in kinds]
    if isinstance(count, int) and count > 0 and isinstance(digest, str) and len(relevant) >= count:
        check = hashlib.sha256()
        for fact in relevant[:count]:
            check.update((json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n").encode())
        if check.hexdigest() == digest:
            return relevant[count:]
    return relevant


def _legacy_state(home, found, tail):
    """Decode a v2 combined checkpoint's wishes state (full materialize)."""
    from .wishviews import Fallback as WishFallback, RELEVANT as WISH_KINDS, WishState
    data = found["data"]
    if not isinstance(data.get("views"), dict) or "thread-reads" not in data["views"]:
        raise Fallback("checkpoint views missing")
    blob = data.get("wishes_zlib")
    if not isinstance(blob, (str, bytes, bytearray, memoryview)):
        raise Fallback("checkpoint wishes state missing")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    try:
        wishes_data = json.loads(zlib.decompress(base64.b64decode(blob)))
        wishes_state = WishState.from_data(wishes_data, count=counts.get("wishes", 0),
                                           digest=digests.get("wishes"))
        wish_tail = union(_legacy_relevant(tail, WISH_KINDS, counts.get("wishes"),
                                            digests.get("wishes")))
        if wish_tail:
            wishes_state.ingest(wish_tail)
    except WishFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    return wishes_state


def load_wishes(home):
    """The wishes view from the newest checkpoint plus its tail; None if none."""
    found = find_checkpoint(home, (VIEW_WISHES,))
    if found is None:
        return None
    from .wishviews import RELEVANT as WISH_KINDS
    tail = read_tail(home, found["data"])
    if found.get("legacy"):
        return _legacy_state(home, found, tail)
    wish_tail = union([f for f in tail if f.kind in WISH_KINDS]) \
        if any(f.kind in WISH_KINDS for f in tail) else []
    return CompactWishes(home, found, wish_tail)


def _build_threads(home, found, tail):
    from .threadviews import ThreadViews
    data = found["data"]
    views = data.get("views")
    if not isinstance(views, dict) or not isinstance(views.get("thread-reads"), dict):
        raise Fallback("checkpoint views missing")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    try:
        threads_state = ThreadViews.from_data(
            views["thread-reads"], count=counts.get("thread-reads", 0),
            digest=digests.get("thread-reads"))
        thread_tail = union(_legacy_relevant(tail, THREAD_KINDS, counts.get("thread-reads"),
                                              digests.get("thread-reads")))
        if thread_tail:
            threads_state.ingest(thread_tail)
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    return threads_state


def load_threads(home):
    """The thread-reads view from the newest checkpoint plus its tail."""
    found = find_checkpoint(home, (VIEW_THREADS,))
    if found is None:
        return None
    tail = read_tail(home, found["data"])
    return _build_threads(home, found, tail)


def load_projections(home):
    """The holders/unanswered/receipts view from the newest checkpoint plus its tail."""
    from .projectviews import Fallback as ProjFallback, ProjectionState
    found = find_checkpoint(home, (VIEW_PROJECTIONS,))
    if found is None:
        return None
    if found.get("legacy"):
        raise Fallback("legacy checkpoint carries no projections view")
    data = found["data"]
    tail = read_tail(home, data)
    packed = data.get("projections_zlib")
    if not isinstance(packed, (str, bytes, bytearray, memoryview)):
        raise Fallback("projections checkpoint missing")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    try:
        state = ProjectionState.from_data(
            _unpack(packed), count=counts.get("projections", 0),
            digest=digests.get("projections"))
    except ProjFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    if tail:
        state.ingest(union(tail))
    return state


def load_startup(home):
    """The trimmed startup state (Health, record_start) from the newest
    checkpoint plus its tail; None if none. Legacy checkpoints carry none."""
    from .startupviews import Fallback as StartFallback, StartupState
    found = find_checkpoint(home, (VIEW_STARTUP,))
    if found is None:
        return None
    if found.get("legacy"):
        raise Fallback("legacy checkpoint carries no startup view")
    data = found["data"]
    tail = read_tail(home, data)
    packed = data.get("startup_zlib")
    if not isinstance(packed, (str, bytes, bytearray, memoryview)):
        raise Fallback("startup checkpoint missing")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    try:
        state = StartupState.from_data(
            _unpack(packed), count=counts.get("startup", 0),
            digest=digests.get("startup"))
    except StartFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    if tail:
        state.ingest(union(tail))
    return state


def load_router_state(home):
    """The compact router state (fold/mail/wake reads) from the newest
    checkpoint plus its tail; None if none. Legacy checkpoints carry none."""
    from .routerviews import Fallback as RouterFallback, RouterState
    found = find_checkpoint(home, (VIEW_ROUTER,))
    if found is None:
        return None
    if found.get("legacy"):
        raise Fallback("legacy checkpoint carries no router view")
    data = found["data"]
    tail = read_tail(home, data)
    packed = data.get("router_zlib")
    if not isinstance(packed, (str, bytes, bytearray, memoryview)):
        raise Fallback("router checkpoint missing")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    try:
        state = RouterState.from_data(
            _unpack(packed), count=counts.get("router", 0),
            digest=digests.get("router"))
    except RouterFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    if tail:
        state.ingest(union(tail))
    return state


def load_asks_views(home):
    """``(projections, CompactWishes)`` for the asks read: both checkpoints,
    one tail scan when their frontiers agree. None when either is missing;
    Fallback when either cannot serve this ledger."""
    from .projectviews import Fallback as ProjFallback, ProjectionState
    from .wishviews import RELEVANT as WISH_KINDS
    found_p = find_checkpoint(home, (VIEW_PROJECTIONS,))
    if found_p is None:
        return None
    found_w = find_checkpoint(home, (VIEW_WISHES,))
    if found_w is None:
        return None
    if found_p.get("legacy") or found_w.get("legacy"):
        raise Fallback("legacy checkpoint carries no projections view")
    pdata = found_p["data"].get("projections_zlib")
    if not isinstance(pdata, (str, bytes, bytearray, memoryview)):
        raise Fallback("projections checkpoint missing")
    tail_p = read_tail(home, found_p["data"])
    same = found_w["data"].get("frontier") == found_p["data"].get("frontier")
    tail_w = tail_p if same else read_tail(home, found_w["data"])
    counts = found_p["data"].get("counts") or {}
    digests = found_p["data"].get("digests") or {}
    try:
        state = ProjectionState.from_data(
            _unpack(pdata), count=counts.get("projections", 0),
            digest=digests.get("projections"))
    except ProjFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    if tail_p:
        state.ingest(union(tail_p))
    wish_tail = union([f for f in tail_w if f.kind in WISH_KINDS]) \
        if any(f.kind in WISH_KINDS for f in tail_w) else []
    return state, CompactWishes(home, found_w, wish_tail)


def load_views(home):
    """Restore both checkpointed views and fold the tail; None if no checkpoint."""
    found_w = find_checkpoint(home, (VIEW_WISHES,))
    if found_w is None:
        return None
    from .wishviews import RELEVANT as WISH_KINDS
    tail = read_tail(home, found_w["data"])
    if found_w.get("legacy"):
        counts = found_w["data"].get("counts") or {}
        wishes_state = _legacy_state(home, found_w, tail)
        threads_state = _build_threads(home, found_w, tail)
    else:
        counts = found_w["data"].get("counts") or {}
        wish_tail = union([f for f in tail if f.kind in WISH_KINDS]) \
            if any(f.kind in WISH_KINDS for f in tail) else []
        wishes_state = CompactWishes(home, found_w, wish_tail)
        found_t = find_checkpoint(home, (VIEW_THREADS,))
        if found_t is None or found_t.get("legacy"):
            raise Fallback("thread-reads checkpoint missing beside wishes checkpoint")
        t_tail = read_tail(home, found_t["data"])
        threads_state = _build_threads(home, found_t, t_tail)
    return {
        "checkpoint": {"id": found_w["id"], "counts": dict(counts), "tail_facts": len(tail)},
        "threads": threads_state,
        "wishes": wishes_state,
    }


def empty_wishes_blob() -> str:
    """Compressed state of an empty wishes view (unit-test checkpoint helper)."""
    from .wishviews import WishState
    state = WishState()
    state.capture = False
    return base64.b64encode(zlib.compress(
        json.dumps(state.to_data(), separators=(",", ":")).encode(), 1)).decode()
