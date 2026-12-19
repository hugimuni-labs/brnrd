"""Compact resumable router state: the shared fold, mail and route reads.

The oracles stay the full folds over the ledger: ``project.fold`` (the
Reducer/Fold pair), ``owners.mail_by_thread`` and the router helpers. This
module keeps the small derived state those readers use so a checkpoint can
carry it and a later reader folds only the tail past the checkpoint.

What it carries:

- the fold's derived fields (holder, handled, shown, channel_replies,
  writers, activity, boundary, bodies, ends, routes, origin_parents) and the
  reducer's hidden bookkeeping, updated with the same rules as
  ``project.Reducer``;
- the raw rows of the kinds the router, its helpers and the board read as
  rows (leases, releases, letters, body.*, attempt.ended, machines.*, ...),
  kept once each in canonical order, minus the bulk kinds that other views
  already checkpoint (``shown`` and the health rows are derived above; the
  wish kinds live in ``CompactWishes``; ``loom.started``/``loom.degraded``/
  ``loom.recovered`` live in the startup view);
- the letter bodies for letters that can still be owed: a letter once in
  ``handled`` (or sent) is permanently settled by ``owners._letter_owners``
  and its body is omitted when serialized. A reader that needs a stripped
  body gets ``BodyMissing`` rather than an empty letter.

The digest/count follow the v3 checkpoint shape. A tail shape that cannot be
resumed exactly raises :class:`Fallback` and the caller replays from row zero.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import heapq
import json
import threading

from brr.daemon2.facts import Fact

from .ledger import renamed, strand_of
from .project import Fold, _destination, is_notice, lease_accepted

VERSION = 1

#: Wish kinds are carried by the compact wishes view, not repeated here.
WISH_KINDS = frozenset((
    "wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need",
    "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened", "wish.same",
    "ask.deferred", "ask.presentation",
))
#: Kinds folded into derived fields only: their raw rows are not stored.
DERIVED_ONLY = frozenset(("shown", "loom.started", "loom.degraded", "loom.recovered")) | WISH_KINDS
#: Heavy rows no router, tick or body-table read touches. A reader asking for
#: one gets :class:`FullRead` so an unexpected read is named, never silent.
DROPPED = frozenset((
    "letter.presence", "room.reaped", "room.seeded", "wake.sizes", "draft",
    "guard.granted", "branch.published", "place.touched",
    "molt", "rest.why", "note",
))

#: Kinds the state keeps as raw rows (everything else is derived or dropped).
KEPT = None  # resolved dynamically: not DERIVED_ONLY, not DROPPED, not view.checkpoint


class Fallback(Exception):
    """This checkpoint cannot be resumed exactly; replay from row zero."""


class FullRead(Exception):
    """A compact reader asked for rows the checkpoint does not carry."""


class BodyMissing(Exception):
    """An owed letter's body was omitted at serialization; read the full ledger."""


def encoded(fact: Fact) -> bytes:
    return (json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n").encode()


class _Digest:
    """Stand-in digest after a seek restore: prefix bytes are not rehashed."""

    def __init__(self, text: str):
        self.text = str(text)

    def update(self, _data):
        pass

    def hexdigest(self):
        return self.text


def kept_kind(kind: str) -> bool:
    return kind != "view.checkpoint" and kind not in DERIVED_ONLY and kind not in DROPPED


def _letter_lacks_body(fact: Fact) -> bool:
    return fact.kind == "letter" and "body" not in (fact.data or {})


class RouterState:
    """Incremental state behind the router's fold/mail/wake reads."""

    def __init__(self):
        self.lock = threading.RLock()
        self.count = 0
        self.digest = hashlib.sha256()
        # Fold-derived state, updated as project.Reducer does.
        self.newest = None
        self.live: dict[str, int] = {}
        self.holder: dict[str, tuple[str, int]] = {}
        self.writers: dict[str, str] = {}
        self.shown: dict[str, set[str]] = {}
        self.channel_replies: dict[str, str] = {}
        self.routes: dict[str, Fact] = {}
        self.ends: dict[str, Fact] = {}
        self.bodies: dict[str, Fact] = {}
        self.activity: dict[str, float] = {}
        self.boundary: dict[str, float] = {}
        self.origin_parents: dict[str, list] = {}
        # Reducer hidden bookkeeping, ported so a tail resumes identically.
        self.dest: dict[str, str] = {}
        self.pending_replies: dict[str, str] = {}
        self.disposed: set[str] = set()
        self.explicit: set[str] = set()
        self.notice_edges: dict[str, list] = {}
        self.notice_pairs: list[tuple[str, str]] = []
        self.notice_count = 0
        self.available: dict[str, int] = {}
        self.pending_handled: set[str] = set()
        self.handovers: set[str] = set()
        self.strand_activity: dict[str, float] = {}
        self.activity_parts: dict[str, dict] = {}
        self.origin_order = 0
        self.published: set[str] = set()
        self.handled: set[str] = self.published
        # Stored raw rows (kept kinds) in canonical ingest order.
        self.raw: list[Fact] = []
        self.raw_by_kind: dict[str, list[Fact]] = defaultdict(list)
        self.raw_pos: dict[str, int] = {}
        self.raw_by_id: dict[str, Fact] = {}
        self.accepted_list: list[Fact] = []
        self.embedded: list[Fact] = []
        self.sent_keys: set[str] = set()
        self.stripped: set[str] = set()
        # Latest fact time per install among every ingested fact (install_silent).
        self.latest_install: dict[str, float] = {}
        self._merged: dict[tuple, list[Fact]] = {}

    # ------------------------------------------------------------------ inputs
    @staticmethod
    def _stamp_of(fact: Fact) -> float:
        at = datetime.fromisoformat(fact.at)
        return at.timestamp()

    def _see_install(self, fact: Fact) -> None:
        owners = []
        by = fact.by or ""
        if by.startswith("loom:"):
            owners.append(by[5:])
        if fact.hlc is not None and len(fact.hlc) > 2:
            owners.append(str(fact.hlc[2]))
        if not owners:
            return
        stamp = self._stamp_of(fact)
        for install in owners:
            if self.latest_install.get(install) is None or stamp > self.latest_install[install]:
                self.latest_install[install] = stamp

    def ingest(self, rows):
        with self.lock:
            for fact in rows:
                kind = fact.kind
                if kind == "view.checkpoint":
                    continue
                self._see_install(fact)
                if kind not in DROPPED:
                    self.count += 1
                    if not isinstance(self.digest, _Digest):
                        self.digest.update(encoded(fact))
                self._apply(fact)
            self._finish()
            return self

    read = ingest

    def ingest_renewals(self, renewals) -> None:
        """Fold the stream's cut renewal winners for install silence only."""
        with self.lock:
            for fact in renewals:
                self._see_install(fact)

    def is_install_silent(self, install: str, ttl: float, now: float | None = None) -> bool:
        with self.lock:
            latest = self.latest_install.get(install)
        if latest is None:
            return True
        now = datetime.now(timezone.utc).timestamp() if now is None else now
        return now - latest >= ttl

    @classmethod
    def from_facts(cls, facts) -> "RouterState":
        return cls().ingest(facts)

    def _store(self, fact: Fact) -> None:
        if fact.id in self.raw_pos or fact.id in self.raw_by_id:
            return
        self.raw_pos[fact.id] = len(self.raw)
        self.raw.append(fact)
        self.raw_by_kind[fact.kind].append(fact)
        self.raw_by_id[fact.id] = fact

    def _accept(self, facts, synthetic=()) -> None:
        for fact in facts:
            data = fact.data
            if kept_kind(fact.kind) and fact.id not in self.raw_pos:
                # A disposition's embedded successor letter: accepted as a fact
                # of the fold, not a ledger row.
                if fact.id not in self.raw_by_id:
                    self.embedded.append(fact)
                    self.raw_by_id[fact.id] = fact
                self.accepted_list.append(fact)
            elif fact.id in self.raw_pos:
                self.accepted_list.append(fact)
            # Accepted facts of derived-only or dropped kinds update the fold
            # fields below and are then let go: their source kinds carry them.
            strand = data.get("strand") or fact.by.removeprefix("strand:")
            stamp = datetime.fromisoformat(fact.at).timestamp()
            original_stamp = stamp
            kind = fact.kind
            if kind == "lease":
                previous = self.writers.get(strand)
                target = str(data["thread"])
                self.writers[strand] = target
                if previous and previous != target:
                    parts = self.activity_parts.get(previous)
                    if parts is not None:
                        parts.pop(("strand", strand), None)
                        if parts:
                            self.activity[previous] = max(parts.values())
                        else:
                            self.activity.pop(previous, None)
            target = _destination(data) if kind == "letter" else None
            if target is not None:
                token = ("letter", target)
            else:
                value = max(self.strand_activity.get(strand, 0), stamp)
                self.strand_activity[strand] = value
                stamp = value
                target = self.writers.get(strand)
                token = ("strand", strand)
            if target:
                parts = self.activity_parts.setdefault(target, {})
                parts[token] = max(parts.get(token, 0), stamp)
                self.activity[target] = max(parts.values())
            if kind == "shown":
                self.boundary[strand] = max(self.boundary.get(strand, 0), original_stamp)
            elif kind == "attempt.ended":
                self.ends[str(data.get("thread"))] = fact
            if kind.startswith("body.") and data.get("strand"):
                self.bodies[data["strand"]] = fact
            for disposition in data.get("dispositions", ()):
                successor = disposition.get("successor", {}).get("id")
                if successor:
                    self.origin_parents.setdefault(successor, []).append(
                        (self.origin_order, disposition["id"]))
                    self.origin_order += 1
            if not is_notice(fact):
                continue
            pair = (fact.data.get("id"), fact.data.get("stands"))
            if None in pair:
                continue
            left, right = pair
            index = self.notice_count
            self.notice_count += 1
            self.notice_pairs.append((left, right))
            self.notice_edges.setdefault(left, []).append((index, right))
            self.notice_edges.setdefault(right, []).append((index, left))
            if left in self.available or right in self.available:
                for ident in pair:
                    if ident not in self.available:
                        self.available[ident] = index
                        self.published.add(ident)

    def _apply(self, fact: Fact) -> None:
        kind, by, data = fact.kind, fact.by, fact.data
        if kept_kind(kind):
            self._store(fact)
        newly: list[Fact] = []

        def mark(ident):
            if ident not in self.explicit:
                self.explicit.add(ident)
                self.pending_handled.add(ident)

        def consider(writer, gen, re):
            if not isinstance(re, str) or not re:
                return
            thread = self.dest.get(re)
            if thread is not None and self.holder.get(thread) == (writer, gen):
                mark(re)

        synthetic: set[str] = set()
        if kind in {"attempt.ended", "port.drained", "letter.disposed", "letter.due",
                    "speech", "speech.part"} and by.startswith("loom:"):
            newly.append(fact)
            if kind == "speech" and data.get("state") == "sent":
                key = str(data.get("key"))
                self.sent_keys.add(key)
                mark(key)
                if key in self.pending_replies:
                    mark(self.pending_replies[key])
            for disposition in data.get("dispositions", ()):
                if disposition.get("outcome") == "done":
                    self.disposed.add(str(disposition["id"]))
                    self.published.add(str(disposition["id"]))
                successor = disposition.get("successor")
                if successor:
                    letter = Fact(kind="letter", by=fact.by, id=successor["id"],
                                  data=successor, at=fact.at, hlc=fact.hlc,
                                  after=(fact.id,))
                    newly.append(letter)
                    synthetic.add(letter.id)
                    target = _destination(successor)
                    if target is not None:
                        self.dest[letter.id] = target
            self._accept(newly, synthetic)
            return
        if kind == "router":
            try:
                gen = int(data["gen"])
            except (KeyError, TypeError, ValueError):
                return
            if self.newest is None or gen > self.newest:
                self.newest = gen
            return
        if kind == "note" and by.startswith(("person:", "loom:")):
            mark(str(data.get("re")))
            return
        if kind == "lease":
            if not lease_accepted(self.newest, fact):
                return
            strand, gen = str(data["strand"]), int(data["gen"])
            thread = str(data["thread"])
            previous = self.holder.get(thread)
            if previous is not None and previous != (strand, gen):
                old_strand, old_gen = previous
                if self.live.get(old_strand) == old_gen:
                    self.live.pop(old_strand, None)
            self.holder[thread] = (strand, gen)
            self.live[strand] = gen
            self._accept(newly + [fact])
            return
        if kind == "released":
            strand, gen = str(data["strand"]), int(data["gen"])
            thread = str(data["thread"])
            if self.holder.get(thread) == (strand, gen):
                self.holder.pop(thread, None)
                if self.live.get(strand) == gen:
                    self.live.pop(strand, None)
                self._accept([fact])
            return
        if kind == "attention":
            self._accept([fact])
            return
        if kind == "letter" and "gen" not in data:
            sender = str(data.get("from") or "")
            ingress = (by.startswith("loom:")
                       and str(data.get("cites") or "").startswith("source:"))
            if (by.startswith("person:") or sender.startswith("p-") or ingress
                    or is_notice(fact)):
                self._accept([fact])
                thread = _destination(data)
                if thread is not None and data.get("id"):
                    self.dest[str(data["id"])] = thread
            return
        strand = strand_of(fact)
        if strand is None or data.get("gen") is None:
            return
        try:
            gen = int(data["gen"])
        except (TypeError, ValueError):
            return
        if self.live.get(strand) != gen:
            return
        newly.append(fact)
        if kind == "letter":
            thread = _destination(data)
            if thread is not None and data.get("id"):
                self.dest[str(data["id"])] = thread
            if data.get("reincarnate"):
                self.handovers.add(fact.id)
            re = data.get("re")
            if str(data.get("to", "")).startswith("channel:"):
                if isinstance(re, str) and self.holder.get(self.dest.get(re)) == (strand, gen):
                    self.pending_replies[fact.id] = re
                    self.channel_replies[re] = fact.id
            else:
                consider(strand, gen, re)
        elif kind == "note":
            consider(strand, gen, data.get("re"))
        elif kind == "letter.routed":
            moved = str(data.get("letter") or "")
            if moved:
                self.routes[moved] = fact
                target = _destination(data)
                if target is not None:
                    self.dest[moved] = target
        elif kind == "shown":
            ids = [str(item) for item in data.get("ids") or ()]
            self.shown.setdefault(strand, set()).update(ids)
            if fact.by == f"strand:{strand}":
                for ident in ids:
                    if ident in self.handovers:
                        consider(strand, gen, ident)
        self._accept(newly)

    def _finish(self) -> None:
        pending = []
        for ident in self.pending_handled:
            self.available[ident] = -1
            self.published.add(ident)
            heapq.heappush(pending, (-1, ident))
        self.pending_handled.clear()
        while pending:
            available, ident = heapq.heappop(pending)
            if self.available[ident] != available:
                continue
            for edge, other in self.notice_edges.get(ident, ()):
                if edge > available and edge < self.available.get(other, float("inf")):
                    self.available[other] = edge
                    self.published.add(other)
                    heapq.heappush(pending, (edge, other))
        self.handled = self.published

    # ------------------------------------------------------------------ reads
    def fold_state(self) -> Fold:
        with self.lock:
            state = Fold()
            state.accepted = self.accepted_list
            state.holder = dict(self.holder)
            state.handled = self.handled
            state.shown = {k: set(v) for k, v in self.shown.items()}
            state.channel_replies = dict(self.channel_replies)
            state.writers = dict(self.writers)
            state.activity = dict(self.activity)
            state.boundary = dict(self.boundary)
            state.bodies = dict(self.bodies)
            state.ends = dict(self.ends)
            state.routes = dict(self.routes)
            state.origin_parents = defaultdict(list, {k: list(v) for k, v in self.origin_parents.items()})
            return state

    def rows_of_kind(self, *kinds) -> list[Fact]:
        """Stored raw rows of ``kinds`` in canonical order (like ``kind_facts``)."""
        with self.lock:
            for kind in kinds:
                if kind in DERIVED_ONLY or kind in DROPPED or kind == "view.checkpoint":
                    raise FullRead(f"router state carries no rows of kind {kind!r}")
            if len(kinds) == 1:
                return self.raw_by_kind.get(kinds[0], [])
            key = tuple(kinds)
            prior = self._merged.get(key)
            counts = tuple(len(self.raw_by_kind.get(k, ())) for k in kinds)
            if prior is None or prior[0] != counts:
                merged = sorted((f for k in kinds for f in self.raw_by_kind.get(k, ())),
                                key=lambda f: self.raw_pos.get(f.id, -1))
                prior = self._merged[key] = (counts, merged)
            return prior[1]

    def by_id(self, ident: str) -> Fact | None:
        with self.lock:
            return self.raw_by_id.get(ident)

    def has_id(self, ident: str) -> bool:
        with self.lock:
            return ident in self.raw_by_id

    def letter_body_ok(self, fact: Fact) -> bool:
        """False when a serialized-and-reloaded letter lost its body."""
        if fact.kind != "letter" or not _letter_lacks_body(fact):
            return True
        return fact.id not in self.stripped and str(fact.data.get("id")) not in self.stripped

    # ------------------------------------------------------------- persistence
    def to_data(self) -> dict:
        with self.lock:
            done = set(self.handled) | self.sent_keys

            def row_of(fact: Fact):
                row = fact.row()
                if fact.kind == "letter" and (
                        fact.id in done or str(fact.data.get("id")) in done):
                    data = dict(row["data"])
                    data.pop("body", None)
                    data.pop("attachments", None)
                    row["data"] = data
                return row

            embedded_pos = {f.id: i for i, f in enumerate(self.embedded)}
            accepted_order = []
            for fact in self.accepted_list:
                index = self.raw_pos.get(fact.id)
                if index is not None:
                    accepted_order.append(index)
                elif fact.id in embedded_pos:
                    accepted_order.append(-1 - embedded_pos[fact.id])
            return {
                "version": VERSION,
                "newest": self.newest,
                "live": [[str(k), int(v)] for k, v in self.live.items()],
                "holder": [[str(t), str(s), int(g)] for t, (s, g) in self.holder.items()],
                "writers": dict(self.writers),
                "shown": {str(s): sorted(ids) for s, ids in self.shown.items()},
                "channel_replies": dict(self.channel_replies),
                "routes": [row_of(f) for f in self.routes.values()],
                "ends": [row_of(f) for f in self.ends.values()],
                "bodies": [row_of(f) for f in self.bodies.values()],
                "activity": dict(self.activity),
                "boundary": dict(self.boundary),
                "origin_parents": {str(k): [[int(o), str(i)] for o, i in v]
                                   for k, v in self.origin_parents.items()},
                "dest": dict(self.dest),
                "pending_replies": dict(self.pending_replies),
                "disposed": sorted(self.disposed),
                "explicit": sorted(self.explicit),
                "notice_pairs": [[a, b] for a, b in self.notice_pairs],
                "available": dict(self.available),
                "pending_handled": sorted(self.pending_handled),
                "handovers": sorted(self.handovers),
                "strand_activity": dict(self.strand_activity),
                "activity_parts": {str(t): [[kind, ident, stamp] for (kind, ident), stamp in parts.items()]
                                   for t, parts in self.activity_parts.items()},
                "origin_order": self.origin_order,
                "published": sorted(self.published),
                "sent_keys": sorted(self.sent_keys),
                "stripped": sorted(i for i in done),
                "latest_install": dict(self.latest_install),
                "rows": [row_of(f) for f in self.raw],
                # Accepted order as indexes: >= 0 into rows, < 0 into embedded
                # (a disposition's embedded successor letter). Accepted facts of
                # derived-only kinds are rebuilt by their own view, not stored.
                "accepted": accepted_order,
                "embedded": [row_of(f) for f in self.embedded],
            }

    @classmethod
    def from_data(cls, data: dict, *, count: int = 0, digest: str | None = None) -> "RouterState":
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise Fallback("unknown router checkpoint version")
        required = ("newest", "live", "holder", "writers", "shown", "channel_replies",
                    "routes", "ends", "bodies", "activity", "boundary", "origin_parents",
                    "dest", "pending_replies", "disposed", "explicit", "notice_pairs",
                    "available", "pending_handled", "handovers", "strand_activity",
                    "activity_parts", "origin_order", "published", "sent_keys", "stripped",
                    "latest_install", "rows", "accepted", "embedded")
        if any(key not in data for key in required):
            raise Fallback("incomplete router checkpoint")
        self = cls()
        self.count = int(count)
        if digest is not None:
            self.digest = _Digest(digest)
        try:
            self.newest = None if data["newest"] is None else int(data["newest"])
            self.live = {str(k): int(v) for k, v in data["live"]}
            self.holder = {str(t): (str(s), int(g)) for t, s, g in data["holder"]}
            self.writers = {str(k): str(v) for k, v in data["writers"].items()}
            self.shown = {str(s): {str(i) for i in ids} for s, ids in data["shown"].items()}
            self.channel_replies = {str(k): str(v) for k, v in data["channel_replies"].items()}

            def fact_of(row):
                if not isinstance(row, dict):
                    raise Fallback("malformed router row")
                return Fact.from_row(renamed(row))

            self.routes = {str(f.data.get("letter") or ""): f
                           for f in (fact_of(r) for r in data["routes"])}
            self.ends = {str(f.data.get("thread")): f for f in (fact_of(r) for r in data["ends"])}
            self.bodies = {str(f.data.get("strand")): f for f in (fact_of(r) for r in data["bodies"])}
            self.activity = {str(k): float(v) for k, v in data["activity"].items()}
            self.boundary = {str(k): float(v) for k, v in data["boundary"].items()}
            self.origin_parents = {str(k): [(int(o), str(i)) for o, i in v]
                                   for k, v in data["origin_parents"].items()}
            self.dest = {str(k): str(v) for k, v in data["dest"].items()}
            self.pending_replies = {str(k): str(v) for k, v in data["pending_replies"].items()}
            self.disposed = {str(x) for x in data["disposed"]}
            self.explicit = {str(x) for x in data["explicit"]}
            self.notice_pairs = [(str(a), str(b)) for a, b in data["notice_pairs"]]
            self.notice_count = len(self.notice_pairs)
            for index, (left, right) in enumerate(self.notice_pairs):
                self.notice_edges.setdefault(left, []).append((index, right))
                self.notice_edges.setdefault(right, []).append((index, left))
            self.available = {str(k): int(v) for k, v in data["available"].items()}
            self.pending_handled = {str(x) for x in data["pending_handled"]}
            self.handovers = {str(x) for x in data["handovers"]}
            self.strand_activity = {str(k): float(v) for k, v in data["strand_activity"].items()}
            self.activity_parts = {
                str(t): {(str(kind), str(ident)): float(stamp)
                         for kind, ident, stamp in parts}
                for t, parts in data["activity_parts"].items()}
            self.origin_order = int(data["origin_order"])
            self.published = {str(x) for x in data["published"]}
            self.handled = self.published
            self.sent_keys = {str(x) for x in data["sent_keys"]}
            self.stripped = {str(x) for x in data["stripped"]}
            self.latest_install = {str(k): float(v)
                                   for k, v in data["latest_install"].items()}
            for row in data["rows"]:
                fact = fact_of(row)
                self._store(fact)
            for row in data["embedded"]:
                fact = fact_of(row)
                self.embedded.append(fact)
                self.raw_by_id.setdefault(fact.id, fact)
            for code in data["accepted"]:
                index = int(code)
                if index >= 0:
                    if index >= len(self.raw):
                        raise Fallback("accepted index out of range")
                    fact = self.raw[index]
                else:
                    position = -1 - index
                    if position >= len(self.embedded):
                        raise Fallback("accepted embedded index out of range")
                    fact = self.embedded[position]
                self.accepted_list.append(fact)
        except Fallback:
            raise
        except Exception as exc:
            raise Fallback(f"malformed router checkpoint: {type(exc).__name__}: {exc}") from exc
        return self

    def digest_text(self) -> str:
        return self.digest.hexdigest()


class SharedFacts:
    """The router and tick readers over checkpointed views, not the full ledger.

    It presents the part of the ``LedgerView`` surface the helpers use: rows
    by kind (stored raw rows), the fold state, the thread-reads wake choice,
    the compact wishes mapping, the projections' receipts, and local appends
    folded into the state as the tick writes. Iterating it walks the stored
    compact rows, never a re-read of the ledger; a read it cannot answer from
    the checkpointed views raises :class:`FullRead` so a fallback is named,
    never silent.
    """

    def __init__(self, router: RouterState, *, threads=None, wishes=None, projections=None):
        self.router = router
        self.threads = threads
        self.wishes = wishes
        self.projections = projections
        self.cache: dict = {}
        self.revision = 0
        self._local: set[str] = set()
        self.reads = {"iter": 0, "reversed": 0, "kind": 0}

    # ------------------------------------------------------------- list-like
    def __iter__(self):
        self.reads["iter"] += 1
        return iter(self.router.raw)

    def __reversed__(self):
        self.reads["reversed"] += 1
        return reversed(self.router.raw)

    def __len__(self) -> int:
        return len(self.router.raw)

    def index(self, fact: Fact) -> int:
        position = self.router.raw_pos.get(fact.id)
        if position is None:
            raise ValueError(f"{fact.id} is not in the compact ledger")
        return position

    def append(self, fact: Fact) -> None:
        if fact.id in self._local or fact.id in self.router.raw_by_id:
            return
        self._local.add(fact.id)
        self.router.ingest([fact])
        self.revision += 1

    # ------------------------------------------------------------- dispatch
    def rows_of_kind(self, *kinds):
        self.reads["kind"] += 1
        return self.router.rows_of_kind(*kinds)

    def fold_state(self):
        return self.router.fold_state()

    def has_id(self, ident: str) -> bool:
        return self.router.has_id(ident)

    def is_install_silent(self, install: str, ttl: float) -> bool:
        return self.router.is_install_silent(install, ttl)

    def wake_choice(self, thread: str):
        if self.threads is None:
            raise FullRead("no thread-reads view attached to this shared state")
        return self.threads.wake(thread)

    def told_wishes(self):
        if self.wishes is None:
            raise FullRead("no compact wishes view attached to this shared state")
        return self.wishes

    def receipts_for(self, install: str):
        if self.projections is None:
            raise FullRead("no projections view attached to this shared state")
        return self.projections.receipts(str(install))

    def project(self, name, inputs, build, kinds=None):
        key = (name, inputs)
        prior = self.cache.get(key)
        if prior is not None and prior[0] == self.revision:
            return prior[1]
        if name == "wishes":
            result = self.told_wishes()
        elif kinds is not None:
            try:
                rows = self.router.rows_of_kind(*kinds)
            except FullRead:
                result = build(self)
            else:
                result = build(rows)
        else:
            result = build(self)
        self.cache[key] = (self.revision, result)
        return result


class CompactReader:
    """The router's ``reader`` surface for a compact tick: refresh returns the
    shared facts themselves, because the checkpointed state is already current."""

    def __init__(self, facts: SharedFacts):
        self.facts = facts
        self.revision = 0

    def refresh(self, _home):
        return self.facts

    def now(self, _home):
        return self.facts


def load_shared(home) -> SharedFacts:
    """Compose the checkpointed views into one reader for the router and tick.

    Missing, legacy or stale views raise :class:`checkpoint.Fallback`, so the
    caller reads the full ledger instead of silently mixing checkpoint and
    tail state.
    """
    from .checkpoint import (Fallback as CkFallback, load_projections,
                             load_router_state, load_threads, load_wishes)
    router = load_router_state(home)
    if router is None:
        raise CkFallback("no router checkpoint")
    threads = load_threads(home)
    wishes = load_wishes(home)
    projections = load_projections(home)
    if threads is None or wishes is None or projections is None:
        raise CkFallback("incomplete checkpoint views for shared state")
    return SharedFacts(router, threads=threads, wishes=wishes, projections=projections)
