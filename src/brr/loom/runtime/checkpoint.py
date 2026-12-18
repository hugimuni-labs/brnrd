"""Seek readers over checkpoint facts: newest checkpoint plus the tail only.

A checkpoint fact carries the folded state of the checkpointed views plus a
frontier of every fact file it read (byte offset and the hash of the bytes just
before it). A reader opens each file at its frontier offset, verifies the
continuity bytes, and folds only the complete lines after them. Any fact in
that tail that sorts at or before the checkpoint's highest clock, resolves a
predecessor the checkpoint was missing, or any file that shrank or changed
invalidates the checkpoint and raises :class:`Fallback`; the caller then folds
from row zero with the ordinary reader.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import zlib
from pathlib import Path

from brr.daemon2.facts import Fact, union

from .ledger import fact_order, renamed
from .threadviews import KINDS as THREAD_KINDS

CHECKPOINT_VIEW = "views"
CHECKPOINT_VERSION = 2
TAIL = 256


class Fallback(Exception):
    """The checkpoint cannot be used for this ledger; fold from row zero."""


def frontier_from_streams(streams, facts_root: Path):
    """[[relpath, offset, tail_len, sha256], ...] for every stream read."""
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
        offset = int(stream[1])
        tail = bytes(stream[3] or b"")
        if offset < 0 or len(tail) > offset:
            return None
        entries.append([rel, offset, len(tail), hashlib.sha256(tail).hexdigest()])
    entries.sort(key=lambda row: row[0])
    return entries


def max_order(facts):
    """The greatest ``fact_order`` in ``facts``, as [ms, counter, install, id]."""
    best = None
    for fact in facts:
        key = fact_order(fact)
        if best is None or key > best:
            best = key
    if best is None:
        return None
    clock, ident = best
    return [int(clock[0]), int(clock[1]), str(clock[2]), str(ident)]


def _order_tuple(fact: Fact):
    clock, ident = fact_order(fact)
    return (int(clock[0]), int(clock[1]), str(clock[2]), str(ident))


def _reverse_lines(path: Path, limit: int | None = None):
    """Yield complete lines of ``path`` from last to first, without holding the file."""
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        pos = handle.tell()
        buffer = b""
        count = 0
        while pos > 0:
            step = min(65536, pos)
            pos -= step
            handle.seek(pos)
            buffer = handle.read(step) + buffer
            while True:
                cut = buffer.rfind(b"\n")
                if cut < 0:
                    break
                line, buffer = buffer[cut + 1:], buffer[:cut]
                if not line.strip():
                    continue
                yield line
                count += 1
                if limit is not None and count >= limit:
                    return
        if buffer.strip():
            yield buffer


def _parse_tail(raw: bytes):
    complete = raw if raw.endswith(b"\n") else raw[:raw.rfind(b"\n") + 1]
    if not complete:
        return []
    facts = []
    for line in complete.splitlines():
        if not line.strip():
            continue
        facts.append(Fact.from_row(renamed(json.loads(line))))
    return facts


def find_checkpoint(home):
    """Newest valid checkpoint fact written by this install, or None."""
    facts_root = home.root / "ledger" / "facts"
    path = home.facts_dir() / "views.jsonl"
    try:
        lines = _reverse_lines(path)
        for line in lines:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if not isinstance(row, dict) or row.get("kind") != "view.checkpoint":
                continue
            data = row.get("data")
            if not isinstance(data, dict) or data.get("view") != CHECKPOINT_VIEW:
                continue
            if data.get("version") != CHECKPOINT_VERSION:
                continue
            if row.get("by") != f"loom:{home.install_id()}":
                continue
            if not isinstance(data.get("frontier"), list) or not isinstance(data.get("views"), dict):
                continue
            return {"id": str(row.get("id")), "data": data}
    except OSError:
        return None
    return None


def read_tail(home, data):
    """Read every fact after the checkpoint frontier; raise Fallback if stale."""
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
    for entry in data["frontier"]:
        if not isinstance(entry, list) or len(entry) != 4:
            raise Fallback("bad frontier entry")
        rel, offset, tail_len, sha = entry
        if not isinstance(rel, str) or ".." in Path(rel).parts:
            raise Fallback("unsafe frontier path")
        frontier[rel] = (int(offset), int(tail_len), str(sha))
    root = facts_root
    seen_paths = set()
    tail_facts = []
    names = []
    if root.is_dir():
        for directory in sorted(root.iterdir()):
            if not directory.is_dir():
                continue
            for item in sorted(directory.iterdir()):
                if item.is_file() and item.name.endswith(".jsonl"):
                    names.append(item)
    for path in names:
        rel = path.relative_to(root).as_posix()
        seen_paths.add(rel)
        entry = frontier.get(rel)
        offset = entry[0] if entry else 0
        try:
            with path.open("rb") as handle:
                if entry is not None:
                    tail_len, sha = entry[1], entry[2]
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
        except OSError as exc:
            raise Fallback(f"cannot read {rel}: {exc}") from exc
        tail_facts.extend(_parse_tail(raw))
    for rel, (offset, _tail_len, _sha) in frontier.items():
        if offset > 0 and rel not in seen_paths:
            raise Fallback(f"frontier file disappeared: {rel}")
    for fact in tail_facts:
        if fact.kind == "view.checkpoint":
            continue
        if max_key is not None and _order_tuple(fact) <= max_key:
            raise Fallback(f"late fact {fact.id}")
        if fact.id in missing:
            raise Fallback(f"predecessor resolved after checkpoint: {fact.id}")
    return tail_facts


def load_views(home):
    """Restore the checkpointed views and fold the tail; returns states or None."""
    from .wishviews import Fallback as WishFallback, RELEVANT as WISH_KINDS, WishState
    from .threadviews import ThreadViews
    found = find_checkpoint(home)
    if found is None:
        return None
    cid, data = found["id"], found["data"]
    views = data.get("views")
    counts = data.get("counts") or {}
    digests = data.get("digests") or {}
    if not isinstance(views, dict) or "thread-reads" not in views:
        raise Fallback("checkpoint views missing")
    blob = data.get("wishes_zlib")
    if not isinstance(blob, str):
        raise Fallback("checkpoint wishes state missing")
    try:
        tail = read_tail(home, data)
        threads_state = ThreadViews.from_data(
            views["thread-reads"], count=counts.get("thread-reads", 0),
            digest=digests.get("thread-reads"))
        thread_tail = union([f for f in tail if f.kind in THREAD_KINDS]) \
            if any(f.kind in THREAD_KINDS for f in tail) else []
        if thread_tail:
            threads_state.ingest(thread_tail)
        wishes_data = json.loads(zlib.decompress(base64.b64decode(blob)))
        wishes_state = WishState.from_data(
            wishes_data, count=counts.get("wishes", 0),
            digest=digests.get("wishes"))
        wish_tail = union([f for f in tail if f.kind in WISH_KINDS]) \
            if any(f.kind in WISH_KINDS for f in tail) else []
        if wish_tail:
            wishes_state.ingest(wish_tail)
    except WishFallback as exc:
        raise Fallback(str(exc)) from exc
    except Fallback:
        raise
    except Exception as exc:
        raise Fallback(f"malformed checkpoint: {type(exc).__name__}: {exc}") from exc
    return {
        "checkpoint": {"id": cid, "counts": dict(counts), "tail_facts": len(tail)},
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
