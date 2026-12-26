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

from collections import OrderedDict, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import heapq
import json
import threading

from brr.daemon2.facts import Fact, union

from .factcodec import encoded
from .ledger import renamed, strand_of
from .project import Fold, _destination, failed_letter_notice, is_notice, lease_accepted

VERSION = 3
TAIL_ID_LIMIT = 65536

#: Wish kinds are carried by the compact wishes view, not repeated here.
WISH_KINDS = frozenset((
    "wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need",
    "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened", "wish.same",
    "ask.deferred", "ask.presentation",
))
#: Kinds folded into derived fields only: their raw rows are not stored.
DERIVED_ONLY = frozenset(("shown", "loom.started", "loom.degraded", "loom.recovered")) | WISH_KINDS
#: Rows kept beside ``raw`` without a fold of their own: outside the router
#: digest and count, but still served by ``SharedFacts.rows_of_kind`` and
#: iteration exactly as the full ledger serves them (the health kinds are
#: rebuilt from the startup view instead, so they are not stored twice).
DROPPED = frozenset((
    "letter.presence", "room.reaped", "room.seeded", "wake.sizes", "draft",
    "guard.granted", "branch.published", "place.touched",
    "molt", "rest.why", "note", "cue.shown",
))

#: Kinds the state keeps as raw rows (everything else is derived or dropped).
KEPT = None  # resolved dynamically: not DERIVED_ONLY, not DROPPED, not view.checkpoint

#: Every derived or dropped kind, health rows included: a compact reader
#: asking for any ledger kind is served its rows rather than losing them to
#: :class:`FullRead` (room.reaped made a disk streak break every boundary
#: render; the class was the real defect). Raw health rows are kept so a
#: `since` walk sees the ledger's episodes exactly; a legacy checkpoint
#: without them still synthesises from its startup view.
EXTRA_KINDS = frozenset(DERIVED_ONLY | DROPPED)

#: Kinds whose first answer/failure evidence the usage line reads (see
#: ``ledger.ANSWER_EVIDENCE_SHELLS`` and ``LedgerView._index_body_outcome``).
ANSWER_EVIDENCE_SHELLS = ("agy", "copilot")


def order_of(fact: Fact):
    from .ledger import fact_order
    return fact_order(fact)


class Fallback(Exception):
    """This checkpoint cannot be resumed exactly; replay from row zero."""


class FullRead(Exception):
    """A compact reader asked for rows the checkpoint does not carry."""


class BodyMissing(Exception):
    """An owed letter's body was omitted at serialization; read the full ledger."""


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


def _router_rows(data):
    """Read both legacy row lists and bounded batches from the binary set."""
    if isinstance(data, dict) and "chunks" in data:
        from .checkpoint import _unpack
        for chunk in data["chunks"]:
            rows = _unpack(chunk)
            if not isinstance(rows, list):
                raise Fallback("malformed router row batch")
            yield from rows
    else:
        yield from data


class _LetterBodies:
    """Ledger lookup shared by lazy letters, with no reference back to their router."""

    def __init__(self, lock):
        self.lock = lock
        self.stripped: set[str] = set()
        self._letter_index: dict[str, tuple[str, int]] | None = None

    def _letter_index_build(self, home) -> dict[str, tuple[str, int]]:
        """Locate every letter row once: {fact id: (file path, byte offset)}.

        A state that hydrates many settled letters (a board page, reply
        context over a channel, a wake) would otherwise scan the fact files
        line by line for each one; after this one pass each lookup is a seek
        to one line. Covers every install's folder.
        """
        index: dict[str, tuple[str, int]] = {}
        root = home.root / "ledger" / "facts"
        paths = []
        if root.is_dir():
            for install in sorted(root.iterdir()):
                if install.is_dir():
                    paths.extend(sorted(p for p in install.iterdir()
                                        if p.is_file() and p.name.endswith(".jsonl")))
            paths.extend(sorted(p for p in root.iterdir()
                                if p.is_file() and p.name.endswith(".jsonl")))
        for path in paths:
            try:
                with path.open("rb") as handle:
                    offset = 0
                    for line in handle:
                        if b'"kind":"letter"' in line or b'"kind": "letter"' in line:
                            try:
                                row = json.loads(line)
                            except ValueError:
                                row = None
                            if (isinstance(row, dict) and row.get("kind") == "letter"
                                    and isinstance(row.get("id"), str)):
                                index.setdefault(row["id"], (str(path), offset))
                        offset += len(line)
            except OSError:
                continue
        self._letter_index = index
        return index

    def hydrate_letter(self, fact: Fact, home):
        """Restore a stripped historical letter's body by reading its ledger row.

        Only settled letters lose their body in the checkpoint; a reader that
        still needs the words (a board page, a quoted notice) calls this. The
        first call indexes every letter row by file offset; each later call
        seeks to one line and puts its body/attachments back in place. If the
        row cannot be found, or no home was given, :class:`BodyMissing` is
        raised rather than serving a letter with no text.
        """
        with self.lock:
            if fact.kind != "letter" or "body" in (fact.data or {}):
                return fact
            if fact.id not in self.stripped:
                return fact
            if home is None:
                raise BodyMissing(
                    f"letter {fact.id} body was omitted at checkpoint and no home was given to read it")
            if self._letter_index is None:
                self._letter_index_build(home)
            located = self._letter_index.get(fact.id)
            if located is not None:
                path, offset = located
                try:
                    with open(path, "rb") as handle:
                        handle.seek(offset)
                        line = handle.readline()
                    row = json.loads(line) if line.endswith(b"\n") else None
                except (OSError, ValueError):
                    row = None
                if isinstance(row, dict) and row.get("id") == fact.id and row.get("kind") == "letter":
                    full = Fact.from_row(renamed(row))
                    if "body" in full.data:
                        fact.data["body"] = full.data["body"]
                    if "attachments" in full.data:
                        fact.data["attachments"] = full.data["attachments"]
                    self.stripped.discard(fact.id)
                    return fact
                # Files were replaced under the index: rebuild it once.
                self._letter_index_build(home)
            from .ledger import fact_filename
            try:
                name = fact_filename(fact)
            except ValueError:
                name = None
            # Every install's folder: a peer's letter can be handled locally,
            # and its body must hydrate from the peer's fact file too.
            folder = home.root / "ledger" / "facts"
            first = []
            if name:
                first = sorted(folder.glob("*/" + name))
                if not first and (folder / name).exists():
                    first = [folder / name]
            needle = fact.id.encode()

            def search(paths):
                for path in paths:
                    try:
                        with path.open("rb") as handle:
                            for line in handle:
                                if not line.endswith(b"\n") or needle not in line:
                                    continue
                                try:
                                    row = json.loads(line)
                                except ValueError:
                                    continue
                                if not isinstance(row, dict):
                                    continue
                                if row.get("id") != fact.id or row.get("kind") != "letter":
                                    continue
                                full = Fact.from_row(renamed(row))
                                if "body" in full.data:
                                    fact.data["body"] = full.data["body"]
                                if "attachments" in full.data:
                                    fact.data["attachments"] = full.data["attachments"]
                                self.stripped.discard(fact.id)
                                return True
                    except OSError:
                        continue
                return False

            if search(first):
                return fact
            # A fixture or legacy file may hold the row under another filename.
            seen = set(first)
            rest = sorted(list(folder.glob("*/*.jsonl")) + list(folder.glob("*.jsonl")))
            if search(path for path in rest if path not in seen):
                return fact
            raise BodyMissing(f"letter {fact.id} body was omitted at checkpoint and not found in the ledger")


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
        self.live_threads: dict[str, str] = {}
        self.failed_letters: dict[str, set[str]] = defaultdict(set)
        self.failure_thread: dict[str, str] = {}
        self.continuations: dict[str, str | None] = {}
        self.merge_reminders: set[str] = set()
        self.disposed: set[str] = set()
        self.explicit: set[str] = set()
        self.notice_edges: dict[str, list] = {}
        self.notice_pairs: list[tuple[str, str]] = []
        self.notice_count = 0
        self.available: dict[str, int] = {}
        self.pending_handled: set[str] = set()
        self.owner_handled_changes = None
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
        # Compact rows of EXTRA_KINDS, kept by kind in canonical order.
        self.extra: list[Fact] = []
        self.extra_by_kind: dict[str, list[Fact]] = defaultdict(list)
        self.extra_by_id: dict[str, Fact] = {}
        self.extra_pos: dict[str, int] = {}
        # First-answer / failure evidence for ANSWER_EVIDENCE_SHELLS, as LedgerView keeps it.
        self.body_outcomes: dict[tuple, tuple] = {}
        self.latest_lease: dict[tuple, Fact] = {}
        self.accepted_list: list[Fact] = []
        self.embedded: list[Fact] = []
        self.sent_keys: set[str] = set()
        # Latest fact time per install among every ingested fact (install_silent).
        self.latest_install: dict[str, float] = {}
        self._merged: dict[tuple, list[Fact]] = {}
        # Letter rows by the letter's own id, extended to the rows' end when asked.
        self._letters: dict[str, Fact] = {}
        self._letters_read = 0
        self._bodies = _LetterBodies(self.lock)

    @property
    def stripped(self) -> set[str]:
        return self._bodies.stripped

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
                if kind == "lease":
                    try:
                        self.latest_lease[(fact.data.get("strand"), fact.data.get("gen"))] = fact
                    except TypeError:
                        pass
                self._apply(fact)
                self._store_extra(fact)
                self._body_outcome(fact)
            self._finish()
            return self

    read = ingest

    def ingest_renewals(self, renewals) -> None:
        """Fold the stream's cut renewal winners for install silence only."""
        with self.lock:
            for fact in renewals:
                self._see_install(fact)

    def latest_install_at(self, install: str) -> float | None:
        with self.lock:
            return self.latest_install.get(install)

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

    def _store_extra(self, fact: Fact) -> None:
        kind = fact.kind
        if kind not in EXTRA_KINDS or fact.id in self.extra_by_id:
            return
        data = fact.data
        if kind == "loom.started":
            data = {"install": data.get("install"), "commit": data.get("commit")}
        if data is not fact.data:
            fact = Fact(kind=fact.kind, by=fact.by, data=data, at=fact.at,
                        id=fact.id, hlc=fact.hlc, after=fact.after)
        self.extra_pos[fact.id] = len(self.extra)
        self.extra.append(fact)
        self.extra_by_kind[kind].append(fact)
        self.extra_by_id[fact.id] = fact

    def _body_outcome(self, fact: Fact) -> None:
        """The same first-answer/failure evidence ``LedgerView._index_body_outcome`` keeps."""
        data = fact.data
        body = data.get("body")
        if (fact.kind == "letter" and data.get("re") and isinstance(body, str)
                and body.strip() and data.get("from") and fact.by == f"strand:{data['from']}"
                and not (data.get("edit") or data.get("reincarnate"))):
            strand, outcome, reason = data["from"], "answer", ""
        elif (fact.kind == "attempt.ended" and data.get("cause") == "failed"
              and not (data.get("evidence") or {}).get("home_failure")):
            strand, outcome = data["strand"], "failure"
            evidence = data.get("evidence") or {}
            reason = ("sign-in blocked" if evidence.get("auth_block") else
                      "quota blocked" if evidence.get("core_limit") else "attempt failed")
        else:
            return
        lease = self.latest_lease.get((strand, data.get("gen")))
        if lease is None or lease.data.get("shell") not in ANSWER_EVIDENCE_SHELLS:
            return
        key = (lease.data.get("install"), lease.data["shell"], outcome)
        stamp = self._stamp_of(fact)
        previous = self.body_outcomes.get(key)
        if previous is None or previous[0] <= stamp:
            self.body_outcomes[key] = (stamp, fact.at, reason)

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
            else:
                # Accepted fact of a derived-only or dropped kind (shown, note,
                # wish rows): kept in ``extra`` and listed in accepted order the
                # way the full Reducer keeps every accepted row.
                self.accepted_list.append(fact)
            # Accepted facts of derived-only or dropped kinds update the fold
            # fields below and are kept beside raw rows for their own views.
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
                self.activity[target] = max(self.activity.get(target, parts[token]), parts[token])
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
            if fact.id.startswith("loom/wait-"):
                first = str(data.get("body") or "").partition("\n")[0]
                if " resolved: pr:" in first:
                    self.merge_reminders.add(fact.id)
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
                        self._publish(ident)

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
                if (kind == "letter.disposed" and disposition.get("thread")
                        and "continuation" in disposition):
                    self.continuations[disposition["thread"]] = disposition["continuation"]
                if disposition.get("outcome") == "done":
                    ident = str(disposition["id"])
                    self.disposed.add(ident)
                    self._publish(ident)
                    if waiting := self.failure_thread.pop(ident, None):
                        self.failed_letters[waiting].discard(ident)
                    if failed_letter_notice(disposition) and data.get("thread"):
                        self.failed_letters[data["thread"]].add(ident)
                        self.failure_thread[ident] = data["thread"]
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
            for ident in self.failed_letters.pop(thread, ()):
                self.failure_thread.pop(ident, None)
                self.disposed.discard(ident)
                if ident not in self.explicit and ident not in self.available:
                    if self.owner_handled_changes is not None and ident in self.published:
                        self.owner_handled_changes.add(ident)
                    self.published.discard(ident)
            previous = self.holder.get(thread)
            if previous is not None and previous != (strand, gen):
                old_strand, old_gen = previous
                if self.live.get(old_strand) == old_gen:
                    self.live.pop(old_strand, None)
                    self.live_threads.pop(old_strand, None)
            self.holder[thread] = (strand, gen)
            self.live[strand] = gen
            self.live_threads[strand] = thread
            self._accept(newly + [fact])
            return
        if kind == "released":
            strand, gen = str(data["strand"]), int(data["gen"])
            thread = str(data["thread"])
            if self.holder.get(thread) == (strand, gen):
                self.holder.pop(thread, None)
                if self.live.get(strand) == gen:
                    self.live.pop(strand, None)
                self.live_threads.pop(strand, None)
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
        elif kind == "reincarnate" and data.get("continuation"):
            thread = self.live_threads.get(strand)
            if thread is not None:
                self.continuations[thread] = data["continuation"]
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

    def _publish(self, ident):
        if self.owner_handled_changes is not None and ident not in self.published:
            self.owner_handled_changes.add(ident)
        self.published.add(ident)

    def _finish(self) -> None:
        pending = []
        for ident in self.pending_handled:
            self.available[ident] = -1
            self._publish(ident)
            heapq.heappush(pending, (-1, ident))
        self.pending_handled.clear()
        while pending:
            available, ident = heapq.heappop(pending)
            if self.available[ident] != available:
                continue
            for edge, other in self.notice_edges.get(ident, ()):
                if edge > available and edge < self.available.get(other, float("inf")):
                    self.available[other] = edge
                    self._publish(other)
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
            state.continuations = dict(self.continuations)
            state.merge_reminders = set(self.merge_reminders)
            state.origin_parents = defaultdict(list, {k: list(v) for k, v in self.origin_parents.items()})
            return state

    def extra_of_kind(self, *kinds) -> list[Fact]:
        """Compact extra rows of ``kinds`` in canonical order."""
        with self.lock:
            if len(kinds) == 1:
                return self.extra_by_kind.get(kinds[0], [])
            return sorted((f for k in kinds for f in self.extra_by_kind.get(k, ())), key=order_of)

    def rows_of_kind(self, *kinds) -> list[Fact]:
        """Stored raw rows of ``kinds`` in canonical order (like ``kind_facts``)."""
        with self.lock:
            for kind in kinds:
                if kind in DERIVED_ONLY or kind in DROPPED or kind == "view.checkpoint":
                    raise FullRead(f"router state carries no rows of kind {kind!r}")
            if len(kinds) == 1:
                return self.raw_by_kind.get(kinds[0], [])
            key = tuple(kinds)
            merged = self._merged[key] = _merge_parts(
                self._merged.get(key), [self.raw_by_kind.get(k) or [] for k in kinds],
                lambda f: self.raw_pos.get(f.id, -1))
            return merged[3]

    def by_id(self, ident: str) -> Fact | None:
        with self.lock:
            return self.raw_by_id.get(ident)

    def has_id(self, ident: str) -> bool:
        with self.lock:
            return ident in self.raw_by_id

    def letter(self, cid: str) -> Fact | None:
        """The ledger's letter row with this letter id; None when no such letter is folded.

        Every letter row is kept, so None is an answer: the letter is not written yet.
        """
        with self.lock:
            rows = self.raw_by_kind.get("letter", ())
            for fact in rows[self._letters_read:]:
                self._letters[str(fact.data.get("id", fact.id))] = fact
            self._letters_read = len(rows)
            return self._letters.get(str(cid))

    def letter_body_ok(self, fact: Fact) -> bool:
        """False when this stored letter's body was omitted at serialization
        (the reader can restore it lazily with :meth:`hydrate_letter`)."""
        if fact.kind != "letter":
            return True
        if "body" in (fact.data or {}):
            return True
        return fact.id not in self.stripped

    def hydrate_letter(self, fact: Fact, home):
        return self._bodies.hydrate_letter(fact, home)

    # ------------------------------------------------------------- persistence
    def to_data(self, *, row_packer=None) -> dict:
        with self.lock:
            done = set(self.handled) | self.sent_keys
            # A failed letter still owed to the next lease must keep its body:
            # the real fold re-opens it when a new lease arrives.
            strip_done = done - set(self.failure_thread)

            stripped_ids: set[str] = set()

            # Only the newest reincarnate per thread can be a predecessor's carry.
            thread_of_lease = {}
            for lease in self.raw_by_kind.get("lease", ()):
                thread_of_lease[(lease.data.get("strand"), lease.data.get("gen"))] = \
                    lease.data.get("thread")
            newest_molt: dict[str, Fact] = {}
            for fact in self.raw_by_kind.get("reincarnate", ()):
                thread = thread_of_lease.get((fact.data.get("strand"), fact.data.get("gen")))
                if thread is None:
                    continue
                prior = newest_molt.get(thread)
                if prior is None or int(fact.data.get("gen") or 0) >= int(prior.data.get("gen") or 0):
                    newest_molt[thread] = fact
            keep_carry = {fact.id for fact in newest_molt.values()}
            full_ends = {fact.id for fact in self.ends.values()}
            # An embedded disposition successor letter has no row of its own in the
            # ledger, so stripping its body would leave nothing to hydrate from.
            embedded_ids = {fact.id for fact in self.embedded}

            def row_of(fact: Fact):
                row = fact.row()
                if fact.kind == "letter" and fact.id not in embedded_ids and (
                        fact.id in strip_done or str(fact.data.get("id")) in strip_done):
                    data = dict(row["data"])
                    had = "body" in data or "attachments" in data
                    data.pop("body", None)
                    data.pop("attachments", None)
                    row["data"] = data
                    if had or fact.id in self.stripped:
                        stripped_ids.add(fact.id)
                elif fact.kind == "attempt.ended" and fact.id not in full_ends:
                    data = dict(row["data"])
                    data.pop("ids", None)
                    evidence = data.get("evidence")
                    if isinstance(evidence, dict) and "tail" in evidence:
                        data["evidence"] = {k: v for k, v in evidence.items() if k != "tail"}
                    row["data"] = data
                elif fact.kind == "reincarnate" and fact.id not in keep_carry:
                    data = dict(row["data"])
                    if "carry" in data:
                        data.pop("carry", None)
                        row["data"] = data
                elif fact.kind in ("loom.started",):
                    data = dict(row["data"])
                    if set(data) - {"install", "commit"}:
                        data = {"install": data.get("install"), "commit": data.get("commit")}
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
                elif fact.id in self.extra_pos:
                    accepted_order.append(-1 - len(self.embedded) - self.extra_pos[fact.id])
            routes_out = [row_of(f) for f in self.routes.values()]
            ends_out = [row_of(f) for f in self.ends.values()]
            bodies_out = [row_of(f) for f in self.bodies.values()]
            def serialize_rows(facts):
                rows = map(row_of, facts)
                return list(rows) if row_packer is None else row_packer(rows)

            rows_out = serialize_rows(self.raw)
            extra_out = serialize_rows(self.extra)
            embedded_out = [row_of(f) for f in self.embedded]
            return {
                "version": VERSION,
                "newest": self.newest,
                "live": [[str(k), int(v)] for k, v in self.live.items()],
                "holder": [[str(t), str(s), int(g)] for t, (s, g) in self.holder.items()],
                "writers": dict(self.writers),
                "shown": {str(s): sorted(ids) for s, ids in self.shown.items()},
                "channel_replies": dict(self.channel_replies),
                "routes": routes_out,
                "ends": ends_out,
                "bodies": bodies_out,
                "activity": dict(self.activity),
                "boundary": dict(self.boundary),
                "origin_parents": {str(k): [[int(o), str(i)] for o, i in v]
                                   for k, v in self.origin_parents.items()},
                "dest": dict(self.dest),
                "pending_replies": dict(self.pending_replies),
                "live_threads": dict(self.live_threads),
                "failed_letters": {str(t): sorted(ids) for t, ids in self.failed_letters.items() if ids},
                "failure_thread": dict(self.failure_thread),
                "continuations": dict(self.continuations),
                "merge_reminders": sorted(self.merge_reminders),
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
                "stripped": sorted(stripped_ids),
                "latest_install": dict(self.latest_install),
                "body_outcomes": [[inst, shell, outcome, stamp, at, reason]
                                  for (inst, shell, outcome), (stamp, at, reason)
                                  in self.body_outcomes.items()],
                "extra": extra_out,
                "rows": rows_out,
                # Accepted order as indexes: >= 0 into rows, < 0 into embedded
                # (a disposition's embedded successor letter). Accepted facts of
                # derived-only kinds are rebuilt by their own view, not stored.
                "accepted": accepted_order,
                "embedded": embedded_out,
            }

    @classmethod
    def from_data(cls, data: dict, *, count: int = 0, digest: str | None = None,
                  pool=None) -> "RouterState":
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise Fallback("unknown router checkpoint version")
        required = ("newest", "live", "holder", "writers", "shown", "channel_replies",
                    "routes", "ends", "bodies", "activity", "boundary", "origin_parents",
                    "dest", "pending_replies", "disposed", "explicit", "notice_pairs",
                    "available", "pending_handled", "handovers", "strand_activity",
                    "activity_parts", "origin_order", "published", "sent_keys", "stripped",
                    "latest_install", "rows", "accepted", "embedded",
                    "body_outcomes", "extra")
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
                fact = Fact.from_row(renamed(row))
                return pool.share(fact) if pool else fact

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
            if "live_threads" in data:
                self.live_threads = {str(k): str(v) for k, v in data["live_threads"].items()}
            else:
                self.live_threads = {strand: thread
                                     for thread, (strand, gen) in self.holder.items()
                                     if self.live.get(strand) == gen}
            self.failed_letters = defaultdict(set, {
                str(t): {str(i) for i in ids}
                for t, ids in (data.get("failed_letters") or {}).items()})
            self.failure_thread = {str(k): str(v)
                                   for k, v in (data.get("failure_thread") or {}).items()}
            self.continuations = {str(k): v for k, v in (data.get("continuations") or {}).items()}
            self.merge_reminders = {str(x) for x in (data.get("merge_reminders") or [])}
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
            self.stripped.update(str(x) for x in data["stripped"])
            self.latest_install = {str(k): float(v)
                                   for k, v in data["latest_install"].items()}
            self.body_outcomes = {
                (str(inst), str(shell), str(outcome)): (float(stamp), str(at), str(reason))
                for inst, shell, outcome, stamp, at, reason in data["body_outcomes"]}
            for row in _router_rows(data["rows"]):
                fact = fact_of(row)
                self._store(fact)
                if fact.kind == "lease":
                    try:
                        self.latest_lease[(fact.data.get("strand"), fact.data.get("gen"))] = fact
                    except TypeError:
                        pass
            for row in _router_rows(data["extra"]):
                self._store_extra(fact_of(row))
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
                    if position < len(self.embedded):
                        fact = self.embedded[position]
                    else:
                        extra_index = position - len(self.embedded)
                        if extra_index >= len(self.extra):
                            raise Fallback("accepted embedded index out of range")
                        fact = self.extra[extra_index]
                self.accepted_list.append(fact)
        except Fallback:
            raise
        except Exception as exc:
            raise Fallback(f"malformed router checkpoint: {type(exc).__name__}: {exc}") from exc
        return self

    def digest_text(self) -> str:
        return self.digest.hexdigest()


_WISH_ROW_KINDS = frozenset((
    "wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need",
    "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened", "wish.same",
    "ask.deferred", "ask.presentation",
))


# While their strand's lease stands, these rows only contribute activity maxima
# and ordered indexes. They do not change another fact's interpretation.
_LATE_RAW_KINDS = frozenset((
    "guard.refused", "letter.read", "seat.model", "run", "run.ended",
    "molt.cost", "branch.published", "cue.shown", "guard.granted",
    "process.ended",
))


def _merge_parts(prior, parts, key):
    """``(parts, lengths, last rows, merged)``: ``parts`` merged by ``key``, extending ``prior``.

    A part that only grew at its end adds its new rows; a replaced part, a shrunk one or
    a late row placed inside one sorts again. The merged list is never changed in place:
    a caller may still hold it.
    """
    lengths = tuple(map(len, parts))
    lasts = tuple(part[-1] if part else None for part in parts)
    if prior is not None:
        old_parts, old_lengths, old_lasts, merged = prior
        if all(not size or (part is old and len(part) >= size and part[size - 1] is last)
               for part, old, size, last in zip(parts, old_parts, old_lengths, old_lasts)):
            if lengths == old_lengths:
                return prior
            added = sorted((fact for part, size in zip(parts, old_lengths) for fact in part[size:]), key=key)
            if not merged or key(added[0]) > key(merged[-1]):
                return parts, lengths, lasts, merged + added
    return parts, lengths, lasts, sorted((fact for part in parts for fact in part), key=key)


def _place_late_rows(rows, start, late_ids):
    """Put late additions back into order without reordering the prefix."""
    additions = rows[start:]
    del rows[start:]
    for fact in additions:
        index = len(rows)
        if fact.id in late_ids:
            order = order_of(fact)
            while index and order_of(rows[index - 1]) > order:
                index -= 1
        rows.insert(index, fact)


def _fact_keys(fact: Fact) -> frozenset:
    """Keys whose incremental folds can depend on two facts' arrival order.

    A local append and a foreign tail fact that share none of these keys fold
    independently in either order (different threads, strands, wishes,
    leases and letters do not interact); sharing one may not, and ``advance``
    keeps its fallback for that pair exactly as for a fact behind the clock.
    """
    data = fact.data or {}
    kind = fact.kind
    keys = set()
    thread = data.get("thread")
    if isinstance(thread, str) and thread:
        keys.add(("thread", thread))
    if kind == "letter":
        to = data.get("to")
        if isinstance(to, str) and to.startswith("thread:"):
            keys.add(("thread", to[len("thread:"):]))
    gen = data.get("gen")
    strand = data.get("strand")
    if not (isinstance(strand, str) and strand) and (
            gen is not None or kind in ("lease", "released", "shown", "body.started",
                                        "body.exited", "body.parked", "body.moved",
                                        "body.pending", "reincarnate", "attempt.ended",
                                        "port.drained", "letter.routed")):
        # Only strand-keyed folds (those carrying a gen/lease, or body and
        # shown rows) get a strand key; a wish row written by a strand is
        # keyed by its wish, never by the strand it came from.
        strand = strand_of(fact)
    if isinstance(strand, str) and strand:
        keys.add(("strand", strand))
        if gen is not None:
            keys.add(("lease", strand, str(gen)))
    wish = data.get("wish")
    if isinstance(wish, str) and wish:
        keys.add(("wish", wish))
    elif kind == "wish" and isinstance(fact.id, str):
        keys.add(("wish", fact.id))
    if kind in _WISH_ROW_KINDS and not keys:
        keys.add(("wishes",))
    if kind == "letter":
        ident = data.get("id")
        if isinstance(ident, str) and ident:
            keys.add(("letter", ident))
        keys.add(("letter", fact.id))
        re = data.get("re")
        if isinstance(re, str) and re:
            keys.add(("letter", re))
    if kind.startswith("speech") and isinstance(data.get("key"), str):
        keys.add(("letter", data["key"]))
    if kind == "note" and isinstance(data.get("re"), str):
        keys.add(("letter", data["re"]))
    if kind == "letter.routed" and isinstance(data.get("letter"), str):
        keys.add(("letter", data["letter"]))
    if is_notice(fact):
        keys.add(("notice",))
    return frozenset(keys) or frozenset((("id", fact.id),))


_SHARED_STATES: dict[str, "SharedFacts"] = {}


def remember_shared(home, shared: "SharedFacts") -> None:
    if shared is None:
        _SHARED_STATES.pop(str(home.root), None)
    else:
        _SHARED_STATES[str(home.root)] = shared


def forget_shared(home) -> None:
    _SHARED_STATES.pop(str(home.root), None)


def held_shared(home, own=None) -> "SharedFacts | None":
    """The state a tick may advance: the retained one, else its ``own``; never a dead one.

    A reader between ticks (the gauge, ``_idle``) that met a late fact has already
    loaded a fresh state. The tick takes that one; advancing its own old object
    would meet the same fact and load a second time (2026-12-26).
    """
    for state in (_SHARED_STATES.get(str(home.root)), own):
        if isinstance(state, SharedFacts) and not state.fell_back:
            return state
    return None


def retained_shared(home, *, strict=False) -> "SharedFacts | None":
    """The retained compact state advanced to the ledger tail, else a fresh load.

    None means no usable checkpoint: the caller must read the full ledger.
    A retained state that cannot extend exactly is dropped, never reused.
    Never waits on a folder lock: a writer holding it leaves the retained
    view as it is (returned unchanged, to be advanced next time), and with no
    usable retained view raises :class:`~brr.loom.runtime.ledger.LockContended`
    so the caller can defer instead of doing a cold full read.
    With ``strict=True`` a held folder lock raises :class:`LockContended` even
    when a retained view exists, for a caller deciding on its holders.
    """
    from .checkpoint import Fallback as CkFallback
    from .ledger import LockContended
    key = str(home.root)
    shared = held_shared(home)
    if shared is not None:
        try:
            if shared.advance(home, blocking=False):
                return shared
        except LockContended:
            if strict:
                raise
            return shared
    try:
        fresh = load_shared(home, blocking=False)
    except CkFallback:
        if shared is not None:
            shared.fell_back = True
        _SHARED_STATES.pop(key, None)
        return None
    except LockContended:
        if strict or shared is None:
            raise
        return shared
    if shared is not None:
        # Its other holders (the tick, the publisher) must not go on with it.
        shared.fell_back = True
    _SHARED_STATES[key] = fresh
    return fresh


_BODY_KEYS = frozenset(("body", "attachments"))


class _LazyBody(dict):
    """A stripped letter's data dict that restores ``body`` from the ledger.

    Readers across the runtime (wakes, the board, grants, raises, router,
    threads) read ``fact.data`` directly; a stripped settled letter must never
    hand them a half-dict whose missing body one access path sees and another
    does not. Every access that can observe whether ``body``/``attachments``
    are present hydrates first under the router lock
    (reads of those keys, iteration, keys/items/values, reversed, len, copy,
    equality, repr, reduce/pickle/copy, setdefault, pop, popitem, delitem,
    clear, update and the ``|`` operators); reads of any other key stay plain
    dict work because only those two keys are stripped. After hydration the
    object is an ordinary complete data dict. The restore closure is local,
    so reduce hydrates and returns a plain dict for pickle/copy.
    """

    __slots__ = ("_restore", "_lock", "_busy")

    def __init__(self, data=(), restore=None, lock=None):
        super().__init__(data)
        self._restore = restore
        self._lock = lock
        self._busy = False

    def _handoff(self):
        # Runs under the lock (or unlocked when lock is None). Completion and
        # reentrancy are separate facts: _restore stays set until restore()
        # has returned, and _busy marks the restoring thread's own reentrant
        # access. So another thread waits on the lock for the restored body,
        # while the restoring thread re-enters without recursing. A failed
        # restore leaves _restore set, so the next access retries it.
        if self._busy or self._restore is None:
            return
        self._busy = True
        try:
            self._restore(self)
            self._restore = None
        finally:
            self._busy = False

    def _ensure(self):
        if self._restore is None:
            return
        lock = self._lock
        if lock is None:
            self._handoff()
            return
        with lock:
            if self._restore is None or self._busy:
                return
            self._handoff()

    def _plain(self):
        self._ensure()
        return dict.copy(self)

    # -- reads that can observe a missing body/attachments -----------------
    def get(self, key, default=None):
        if key in _BODY_KEYS and not dict.__contains__(self, key):
            self._ensure()
        return dict.get(self, key, default)

    def __getitem__(self, key):
        if key in _BODY_KEYS and not dict.__contains__(self, key):
            self._ensure()
        return dict.__getitem__(self, key)

    def __contains__(self, key):
        if key in _BODY_KEYS and not dict.__contains__(self, key):
            self._ensure()
        return dict.__contains__(self, key)

    def __iter__(self):
        self._ensure()
        return dict.__iter__(self)

    def __reversed__(self):
        self._ensure()
        return dict.__reversed__(self)

    def keys(self):
        self._ensure()
        return dict.keys(self)

    def items(self):
        self._ensure()
        return dict.items(self)

    def values(self):
        self._ensure()
        return dict.values(self)

    def __bool__(self):
        # A stripped letter's data always keeps its other keys (a row that
        # would be empty is not wrapped: _attach_lazy_bodies restores it
        # eagerly), so truthiness cannot change with hydration. Answer from
        # the underlying dict without restoring; len() still hydrates because
        # it observes whether the stripped keys are present.
        return dict.__len__(self) > 0

    def __len__(self):
        self._ensure()
        return dict.__len__(self)

    def copy(self):
        self._ensure()
        return dict.copy(self)

    def __copy__(self):
        return self._plain()

    def __eq__(self, other):
        self._ensure()
        if isinstance(other, _LazyBody):
            other._ensure()
        return dict.__eq__(self, other)

    def __ne__(self, other):
        self._ensure()
        if isinstance(other, _LazyBody):
            other._ensure()
        return dict.__ne__(self, other)

    def __repr__(self):
        self._ensure()
        return dict.__repr__(self)

    def __or__(self, other):
        self._ensure()
        if isinstance(other, _LazyBody):
            other._ensure()
        return dict.__or__(self, other)

    def __ror__(self, other):
        self._ensure()
        if isinstance(other, _LazyBody):
            other._ensure()
        return dict.__ror__(self, other)

    def __ior__(self, other):
        self._ensure()
        if isinstance(other, _LazyBody):
            other._ensure()
        return dict.__ior__(self, other)

    # -- mutators: hydrate before touching the complete object --------------
    def setdefault(self, key, default=None):
        self._ensure()
        return dict.setdefault(self, key, default)

    def pop(self, *args):
        self._ensure()
        return dict.pop(self, *args)

    def popitem(self):
        self._ensure()
        return dict.popitem(self)

    def __delitem__(self, key):
        self._ensure()
        return dict.__delitem__(self, key)

    def clear(self):
        self._ensure()
        return dict.clear(self)

    def update(self, *args, **kwargs):
        self._ensure()
        return dict.update(self, *args, **kwargs)

    # -- pickling / copying: a restored object reduces to a plain dict ------
    def __reduce__(self):
        return (dict, (self._plain(),))

    def __reduce_ex__(self, protocol):
        return (dict, (self._plain(),))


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

    def __init__(self, router: RouterState, *, threads=None, wishes=None, projections=None,
                 home=None):
        self.router = router
        self.threads = threads
        self.wishes = wishes
        self.projections = projections
        self.home = home
        self.cache: dict = {}
        self._merged: dict = {}
        self.ownership = None
        self._owner_rows = []
        self._fold = None
        self.revision = 0
        self.reads = {"iter": 0, "reversed": 0, "kind": 0}
        # Resume position shared by every view (one checkpoint set + one tail sca).
        self.frontier = None
        self.max_order = None
        self.missing: set[str] = set()
        self.tail_ids: OrderedDict[str, None] = OrderedDict()
        self.advances = 0
        # New rows folded per kind since load (advance and local append); the
        # cache key unit for kinds-scoped projections, the compact twin of
        # LedgerView.by_kind's lengths.
        self.kind_changes: dict[str, int] = {}
        # Person letters and sources per addressed thread ("*" for any other
        # address) since load: the compact twin of LedgerView.person_inputs, the
        # key loom._commands uses to skip a thread whose direct chat has not moved.
        self.person_inputs: dict[str, int] = {}
        # Latest order of a local append per _fact_keys key: a tail fact
        # older than a local append on the same key falls back as late.
        self._local_latest: dict[tuple, tuple] = {}
        self._late_raw_kinds: set[str] = set()
        # Latest order of a local lease or release per strand whose standing it moved.
        self._local_leases: dict[str, tuple] = {}
        # LedgerView's revision without the router's own heartbeat: a renewal arrives
        # in the tail but the board's inputs do not move, so it does not reassemble.
        self.semantic_revision = 0
        self.fallback_scans = 0
        self.fell_back = False
        self.startup = None
        self._ordered_cache: list[Fact] | None = None
        self._pos_cache: dict[str, int] | None = None
        # (strand, gen) -> that generation's rows of _ordered_cache, kept beside it.
        self._by_body: dict[tuple, list[Fact]] | None = None
        self._lazy_bodies = False
        if self.home is not None:
            self._attach_lazy_bodies()

    def _attach_lazy_bodies(self) -> None:
        """Make plain ``fact.data`` reads hydrate stripped letters on use."""
        if self._lazy_bodies:
            return
        self._lazy_bodies = True
        router, home = self.router, self.home
        bodies = router._bodies
        letters = router.raw_by_kind.get("letter", ())
        replaced: dict[str, Fact] = {}
        for index, fact in enumerate(letters):
            if fact.id not in router.stripped or "body" in fact.data:
                continue
            if not dict.__len__(fact.data):
                # Truthiness cannot change with hydration; a stripped row with
                # no other keys is restored now rather than wrapped empty.
                router.hydrate_letter(fact, home)
                continue
            # Keep neither the router nor a cycle through the wrapped fact.
            # A detached data dict still has the metadata to locate its row.
            def restore(data, ident=fact.id, by=fact.by, at=fact.at):
                letter = Fact(kind="letter", by=by, id=ident, at=at, data=data)
                bodies.hydrate_letter(letter, home)

            data = _LazyBody(fact.data, restore, router.lock)
            wrapped = replace(fact, data=data)
            letters[index] = wrapped
            router.raw[router.raw_pos[fact.id]] = wrapped
            router.raw_by_id[fact.id] = wrapped
            replaced[fact.id] = wrapped
        if replaced:
            # Rebuild accepted_list once for every stripped letter: relisting
            # it inside the loop walked it once per letter (O(stripped x
            # accepted), 165 s on a live ledger copy, inside load_shared on a tick).
            router.accepted_list = [replaced.get(f.id, f) for f in router.accepted_list]

    # ------------------------------------------------------------- list-like
    def _ordered(self) -> list[Fact]:
        if self._ordered_cache is None:
            rows = list(self.router.raw)
            rows.extend(self.router.extra)
            # Raw health rows ride in extra; only a legacy set without them
            # falls back to the startup view's synthetic rows.
            if self.startup is not None:
                for kind in ("loom.degraded", "loom.recovered"):
                    if not self.router.extra_by_kind.get(kind):
                        rows.extend(self._health_rows(kind))
            rows.sort(key=order_of)
            self._ordered_cache = rows
            self._pos_cache = None
            self._by_body = None
        return self._ordered_cache

    def body_rows(self, strand, gen) -> list[Fact]:
        """One generation's rows in canonical order: the twin of ``LedgerView.by_body``.

        Without it every ``state_of`` and every ``fact_for`` miss walked all the
        rows, several times per live body per fact (2026-12-26).
        """
        rows = self._ordered()
        if self._by_body is None:
            index: dict[tuple, list[Fact]] = {}
            for fact in rows:
                index.setdefault((fact.data.get("strand"), fact.data.get("gen")), []).append(fact)
            self._by_body = index
        return self._by_body.get((strand, gen), [])

    def _append_ordered(self, fact: Fact) -> None:
        cache = self._ordered_cache
        if cache is None:
            return
        if cache and order_of(fact) < order_of(cache[-1]):
            self._ordered_cache = None
            return
        cache.append(fact)
        if self._by_body is not None:
            self._by_body.setdefault((fact.data.get("strand"), fact.data.get("gen")), []).append(fact)

    def __iter__(self):
        self.reads["iter"] += 1
        return iter(self._ordered())

    def __reversed__(self):
        self.reads["reversed"] += 1
        return reversed(self._ordered())

    def __len__(self) -> int:
        return len(self._ordered())

    def __getitem__(self, item):
        return self._ordered()[item]

    def index(self, fact: Fact) -> int:
        rows = self._ordered()
        if self._pos_cache is None or len(self._pos_cache) != len(rows):
            self._pos_cache = {f.id: i for i, f in enumerate(rows)}
        position = self._pos_cache.get(fact.id)
        if position is None:
            raise ValueError(f"{fact.id} is not in the compact ledger")
        return position

    def extend(self, facts) -> None:
        for fact in facts:
            self.append(fact)

    def _ingest_views(self, rows, *, wishes_done: bool = False) -> None:
        rows = list(rows)
        if not rows:
            return
        for fact in rows:
            if fact.kind in ("letter", "source") and str((fact.data or {}).get("from", "")).startswith(("person:", "p-")):
                target = str(fact.data.get("to", ""))
                key = target.removeprefix("thread:") if target.startswith("thread:") else "*"
                self.person_inputs[key] = self.person_inputs.get(key, 0) + 1
        if self.threads is not None and hasattr(self.threads, "ingest"):
            self.threads.ingest(rows)
        if self.projections is not None and hasattr(self.projections, "ingest"):
            self.projections.ingest(rows)
        if not wishes_done and self.wishes is not None and hasattr(self.wishes, "ingest"):
            from .wishviews import RELEVANT as WISH_KINDS
            wish_rows = [f for f in rows if f.kind in WISH_KINDS]
            if wish_rows:
                self.wishes.ingest(wish_rows)
                if hasattr(self.wishes, "validate"):
                    self.wishes.validate()
        if self.startup is not None and hasattr(self.startup, "ingest"):
            self.startup.ingest(rows)

    def _remember_tail_id(self, ident):
        self.tail_ids[ident] = None
        if len(self.tail_ids) > TAIL_ID_LIMIT:
            self.tail_ids.popitem(last=False)

    def append(self, fact: Fact) -> None:
        if (fact.id in self.tail_ids or fact.id in self.router.raw_by_id
                or fact.id in self.router.extra_by_id):
            return
        from .checkpoint import _order_tuple
        # A lease moves two strands: its own, and the holder it takes the thread from.
        displaced = (self.router.holder.get(str(fact.data.get("thread")))
                     if fact.kind == "lease" else None)
        self.router.ingest([fact])
        self._ingest_views([fact])
        if self.ownership is not None and fact.kind != "router.renewed":
            self._owner_rows.append(fact)
        self.kind_changes[fact.kind] = self.kind_changes.get(fact.kind, 0) + 1
        # Do NOT raise max_order here. It is the late-fact high-water of facts
        # folded from the ledger tail; a local append is already committed by
        # the writer with a later clock, so raising it made every fact another
        # process committed between this tick's read and this local record
        # read as late on the next advance (every live tick fell back to
        # load_shared). Instead remember the local append's order per key:
        # advance checks for a foreign fact older than a local append
        # that touches the same thread/strand/wish/lease/letter. The local id
        # is in raw_by_id/_local and is filtered out by id when its row later
        # arrives in the tail.
        order = _order_tuple(fact)
        if fact.kind in ("lease", "released"):
            for strand in {str(fact.data.get("strand")), *(displaced or ())[:1]}:
                self._local_leases[strand] = max(self._local_leases.get(strand, order), order)
        for key in _fact_keys(fact):
            prior = self._local_latest.get(key)
            if prior is None or order > prior:
                self._local_latest[key] = order
        self._remember_tail_id(fact.id)
        self.missing.discard(fact.id)
        self.revision += 1
        if fact.kind != "router.renewed":
            self.semantic_revision += 1
        if fact.kind in ("loom.degraded", "loom.recovered"):
            self._ordered_cache = None
        else:
            self._append_ordered(fact)

    # ------------------------------------------------------------- dispatch
    def _health_rows(self, kind: str) -> list[Fact]:
        """Synthetic loom.degraded/loom.recovered rows from the startup view,
        so Health's open_streaks/_episodes read the same facts unchanged."""
        state = self.startup
        if state is None:
            raise FullRead("no startup view attached to this shared state")
        from datetime import datetime, timezone as _tz
        if kind == "loom.recovered":
            if state.thin_recovered and state.closed:
                raise FullRead("historical recoveries require router rows")
            out = []
            for (install, closed_id), row in state.recovered.items():
                told, grade, up = row[:3]
                rest = row[3:] if len(row) > 3 else ()
                count = rest[0] if len(rest) > 0 else None
                last = rest[1] if len(rest) > 1 else ""
                since = rest[2] if len(rest) > 2 else closed_id.split(":")[-1]
                episode = rest[3] if len(rest) > 3 else since
                ident = closed_id.replace("loom.degraded:", "loom.recovered:", 1)
                try:
                    at = datetime.fromtimestamp(float(up), _tz.utc).isoformat()
                except (TypeError, ValueError, OverflowError, OSError):
                    at = str(up)
                data = {"install": install, "step": ident.split(":")[2] if ":" in ident else "",
                        "since": since, "told": told, "grade": grade, "up": at,
                        "episode": episode}
                if count is not None:
                    data["count"] = count
                if last != "":
                    data["last"] = last
                out.append(Fact(kind="loom.recovered", by=f"loom:{install}", id=ident,
                                at=at, data=data))
            out.sort(key=lambda f: f.id)
            return out
        seen: dict[str, Fact] = {}
        for row in state.open:
            install, ident, step, since, error = row[:5]
            extra = row[5:]
            where = extra[0] if len(extra) > 0 else ""
            episode = extra[1] if len(extra) > 1 else since
            dips = extra[2] if len(extra) > 2 else 1
            data = {"install": install, "step": step, "since": since, "error": error}
            if where:
                data["where"] = where
            if episode:
                data["episode"] = episode
            if dips:
                data["dips"] = dips
            seen[ident] = Fact(kind="loom.degraded", by=f"loom:{install}", id=ident,
                               at=since, data=data)
        for (install, step), (ident, since, episode, dips) in state.latest.items():
            if ident not in seen:
                seen[ident] = Fact(kind="loom.degraded", by=f"loom:{install}", id=ident,
                                   at=str(since),
                                   data={"install": install, "step": step, "since": since,
                                         "episode": episode, "dips": dips})
        return sorted(seen.values(), key=lambda f: f.id)

    def _raw_kind(self, kind: str) -> bool:
        return kind not in DERIVED_ONLY and kind not in DROPPED and kind != "view.checkpoint"

    def _rows_one(self, kind: str) -> list[Fact]:
        if kind in ("loom.degraded", "loom.recovered"):
            rows = self.router.extra_by_kind.get(kind)
            if rows:
                return rows
            return self._health_rows(kind)
        if kind in EXTRA_KINDS:
            return self.router.extra_by_kind.get(kind, [])
        if self._raw_kind(kind):
            return self.router.rows_of_kind(kind)
        raise FullRead(f"shared state carries no rows of kind {kind!r}")

    def rows_of_kind(self, *kinds):
        self.reads["kind"] += 1
        if len(kinds) == 1:
            return self._rows_one(kinds[0])
        if all(self._raw_kind(kind) for kind in kinds) and self._late_raw_kinds.isdisjoint(kinds):
            return self.router.rows_of_kind(*kinds)
        # A mix of raw and kept extra rows is merged here. ("face", "letter",
        # "note") sorted 30,822 rows on every boundary render, 23 ms each
        # (2026-12-21): keep the merge, and extend it when a part grows at its end.
        merged = self._merged[kinds] = _merge_parts(
            self._merged.get(kinds), [self._rows_one(kind) for kind in kinds], order_of)
        return merged[3]

    def fold_state(self):
        # One copy per revision. route asks once per thread (_auth_block), and
        # each RouterState.fold_state() copies every map: 19 of 108 route
        # samples on 2026-12-21. A LedgerView hands out its reducer's state
        # without a copy, so callers already treat a fold as read-only.
        cached = self._fold
        if cached is not None and cached[0] == self.revision:
            return cached[1]
        state = self.router.fold_state()
        self._fold = (self.revision, state)
        return state

    def has_id(self, ident: str) -> bool:
        return self.router.has_id(ident) or ident in self.router.extra_by_id

    @property
    def body_outcomes(self):
        return self.router.body_outcomes

    def latest_install_at(self, install: str) -> float | None:
        return self.router.latest_install_at(install)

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

    def hydrate(self, fact: Fact) -> Fact:
        """Restore a stripped historical letter's body from the ledger lazily."""
        return self.router.hydrate_letter(fact, self.home)

    def body_of(self, fact: Fact) -> str | None:
        """The letter's text, restoring a stripped body from the ledger if needed."""
        self.hydrate(fact)
        return (fact.data or {}).get("body")

    def advance(self, home, *, blocking=True) -> bool:
        """Fold ledger additions after this state's frontier into every view.

        Reads only complete lines appended past the frontier (``advance_scan``)
        and verifies the bytes before it. Returns False when the checkpoint can
        no longer be extended exactly: a changed, shrunk or vanished prefix; a
        fact that sorts at or before the high-water clock (a late fact); a
        predecessor that was missing at the checkpoint; or a causal edge whose
        ordering needs the full id oracle. The caller must then read the full
        ledger for its check instead of trusting this stale snapshot. With
        ``blocking=False`` a folder lock held by a writer raises
        :class:`~brr.loom.runtime.ledger.LockContended` with this state left
        exactly as it was; the caller keeps this view and retries later.
        """
        from .checkpoint import Fallback as CkFallback, _order_tuple, advance_scan
        from .tally import add, checkpoint_fallback

        def fell_back(reason: str, cause: str | None) -> bool:
            # One log line per False, with its reason, so the loaded hours show
            # how often a tick falls to a full load_shared instead of advancing;
            # the cause also lands on the tally gauge without ids or paths.
            from .loom import _log
            _log(home, f"view-checkpoint: advance returned False: {reason}")
            if cause is not None:
                add(f"checkpoint_fallback.advance.{cause}", 0)
            return False

        if self.frontier is None:
            return fell_back("no frontier", "no-frontier")
        try:
            facts, frontier = advance_scan(home, self.frontier, blocking=blocking)
        except CkFallback as exc:
            checkpoint_fallback("advance", str(exc))
            return fell_back(f"scan: {exc}", None)
        if not facts:
            self.frontier = frontier
            self.advances += 1
            return True
        try:
            fresh = union(facts)
        except Exception as exc:
            return fell_back(f"union: {type(exc).__name__}: {exc}", "union")
        # Rows this state already folded as local appends reappear in the tail;
        # skip them (LedgerView.incoming does the same by id).
        fresh = [f for f in fresh if f.id not in self.router.raw_by_id
                 and f.id not in self.router.extra_by_id and f.id not in self.tail_ids]
        if not fresh:
            self.frontier = frontier
            self.advances += 1
            return True
        best = self.max_order
        fresh_ids = {f.id for f in fresh}
        # Kinds this state does not keep at all (wake.sizes, notes the tick logged
        # on its own, ...) may land in the tail behind a local append; folding
        # them would move nothing, so they do not make the snapshot late.
        unread = DROPPED - EXTRA_KINDS
        ordered = []
        late_unread = []
        late_raw = set()
        late_ids = set()
        late_left = set()
        for fact in fresh:
            order = _order_tuple(fact)
            behind_tail = best is not None and order <= best
            if behind_tail and fact.kind in unread:
                late_unread.append(fact)
                continue
            conflict = None
            if self._local_latest:
                conflict = next((key for key in _fact_keys(fact)
                                 if self._local_latest.get(key, order) > order), None)
            if behind_tail:
                return fell_back(f"late fact {fact.id} (kind {fact.kind})", "late-fact")
            if conflict is not None:
                # The router admits a generation-bearing row while its strand holds
                # that generation, and its activity maxima commute only within that
                # lease. Another strand's lease or release decides nothing for it.
                lease_crossed = (fact.data.get("gen") is not None
                                 and self._local_leases.get(str(strand_of(fact)), order) > order)
                if not fact.after and not lease_crossed and fact.kind in _LATE_RAW_KINDS:
                    late_raw.add(fact.kind)
                elif (not fact.after and not lease_crossed and fact.kind == "wish.left"
                      and hasattr(self.wishes, "ingest_late_lefts")
                      and isinstance(fact.data.get("wish"), str)):
                    late_left.add(fact.id)
                else:
                    return fell_back(
                        f"late fact {fact.id} (kind {fact.kind}) older than a local "
                        f"append on {conflict[0]} {conflict[1]}", "late-local")
                late_ids.add(fact.id)
            if fact.id in self.missing:
                return fell_back(f"predecessor still missing: {fact.id}",
                                 "resolved-predecessor")
            for pred in getattr(fact, "after", ()) or ():
                if pred not in self.tail_ids and pred not in fresh_ids:
                    return fell_back(f"causal predecessor {pred} absent for {fact.id}",
                                     "prefix-predecessor")
            ordered.append(fact)
        fresh = ordered
        if not fresh:
            self.frontier = frontier
            self.max_order = best
            self.advances += 1
            if late_unread:
                self.revision += 1
                self.semantic_revision += 1
            return True
        for fact in fresh:
            key = _order_tuple(fact)
            if best is None or key > best:
                best = key
            self._remember_tail_id(fact.id)
            self.missing.discard(fact.id)
        from .checkpoint import Fallback as CkFallback
        from .wishviews import Fallback as WishFallback, RELEVANT as WISH_KINDS
        wish_rows = [f for f in fresh if f.kind in WISH_KINDS]
        if wish_rows and self.wishes is not None and hasattr(self.wishes, "ingest"):
            try:
                if late_left:
                    self.wishes.ingest_late_lefts(wish_rows, late_left)
                else:
                    self.wishes.ingest(wish_rows)
                if hasattr(self.wishes, "validate"):
                    self.wishes.validate()
            except (WishFallback, CkFallback) as exc:
                # The ids above are remembered and the wishes half folded: another
                # advance would skip these rows as known and report success.
                self.fell_back = True
                return fell_back(f"wishes: {type(exc).__name__}: {exc}", "wishes")
        for fact in fresh:
            self.kind_changes[fact.kind] = self.kind_changes.get(fact.kind, 0) + 1
        indexes = []
        if late_ids:
            indexes.append(self.router.accepted_list)
            for kind in late_raw | ({"wish.left"} if late_left else set()):
                by_kind = (self.router.extra_by_kind if kind in EXTRA_KINDS
                           else self.router.raw_by_kind)
                indexes.append(by_kind[kind])
        starts = [len(rows) for rows in indexes]
        self.router.ingest(fresh)
        for rows, start in zip(indexes, starts):
            _place_late_rows(rows, start, late_ids)
        self._late_raw_kinds.update(late_raw)
        self._ingest_views(fresh, wishes_done=bool(wish_rows))
        if self.ownership is not None:
            self._owner_rows.extend(f for f in fresh if f.kind != "router.renewed")
        for fact in fresh:
            if fact.kind in ("loom.degraded", "loom.recovered"):
                self._ordered_cache = None
            else:
                self._append_ordered(fact)
        self.frontier = frontier
        self.max_order = best
        self.revision += 1
        if any(f.kind != "router.renewed" for f in fresh):
            self.semantic_revision += 1
        self.advances += 1
        return True

    def read_letter_owners(self, main):
        from .owners import OwnerProjection
        from .project import _with_retired_reminders

        router = self.router
        with router.lock:
            if self.ownership is None:
                self.ownership = OwnerProjection()
                self._owner_rows = list(self.rows_of_kind("speech"))
                router.owner_handled_changes = set()
            elif not self._owner_rows and self.ownership.main == main:
                return self.ownership.result
            state = Fold()
            state.accepted = router.accepted_list
            state.holder = router.holder
            state.handled = router.handled
            state.shown = router.shown
            state.channel_replies = router.channel_replies
            state.routes = router.routes
            state.merge_reminders = router.merge_reminders
            state = _with_retired_reminders(self, state)
            result = self.ownership.read(self, main, raw=self._owner_rows, state=state,
                                         handled_changes=router.owner_handled_changes)
            self._owner_rows = []
            router.owner_handled_changes.clear()
            return result

    def project(self, name, inputs, build, kinds=None):
        """``build(self)`` once per change to what it reads, else the last result.

        Same contract as ``LedgerView.project``: with ``kinds`` the cache key
        is the per-kind change counts of exactly those kinds, so an append of
        any other kind (a renewal, a receipt, a shown row) keeps the result;
        the named dependency table mirrors ``LedgerView``, and every other
        name falls back to ``semantic_revision``, which renewals do not move.
        Keying on ``revision`` rebuilt every kinds-scoped projection
        (opened-results, owners, reply-channels) on every advance.
        """
        key = (name, inputs)
        prior = self.cache.get(key)
        if name == "body-state":
            # Only this generation's own rows can move its state.
            revision = ("body", len(self.body_rows(*inputs[:2])))
            if prior is None or prior[0] != revision:
                prior = self.cache[key] = (revision, build(self))
            return prior[1]
        if name == "wishes":
            revision = ("wishes", self.semantic_revision)
            if prior is not None and prior[0] == revision:
                return prior[1]
            result = self.told_wishes()
            self.cache[key] = (revision, result)
            return result
        dependencies = {
            "senders": ("lease",),
            "reply-channels": ("source", "letter"),
            "attachments": ("source", "blob", "letter"),
            "reply-context": ("source", "letter"),
            "letters-by-sender": ("letter",),
        }
        declared = tuple(kinds) if kinds is not None else dependencies.get(name)
        if declared is not None:
            revision = ("kinds", declared,
                        tuple(self.kind_changes.get(kind, 0) for kind in declared))
            if prior is not None and prior[0] == revision:
                return prior[1]
            try:
                rows = self.rows_of_kind(*declared)
            except FullRead:
                # A declared kind the compact rows cannot serve (wish kinds
                # live in the compact wishes view): build over the whole
                # state, still keyed by the declared kinds' changes.
                result = build(self)
            else:
                result = build(rows)
            self.cache[key] = (revision, result)
            return result
        revision = ("semantic", self.semantic_revision)
        if prior is not None and prior[0] == revision:
            return prior[1]
        result = build(self)
        self.cache[key] = (revision, result)
        return result


class CompactReader:
    """The router's ``reader`` surface for a compact tick.

    ``refresh`` advances the shared state from the ledger's tail before handing
    it back, so a holder or lease committed after route selection but before
    the ``_start`` lock is seen exactly as a full reader would see it. A
    frontier that cannot be extended exactly (rewritten prefix, late fact,
    unresolved predecessor) marks the shared state dead, never reused. If the
    checkpoint cannot be loaded either, the tick switches to the full ledger and
    later ``refresh`` calls read it through one incremental reader. ``facts.fallback_scans`` counts
    those fallbacks. When the checkpoint still loads, that one load is the whole
    cost: the fresh state replaces the dead one here and for the next tick. A folder lock held by a writer is not a fallback: the
    advance is deferred (non-blocking), the view this reader already has is
    returned unchanged, and the next attempt is the next tick.
    """

    compact = True

    def __init__(self, facts: SharedFacts, *, router=None):
        self.facts = facts
        self.router = router
        self.revision = 0
        self.full = None

    def _full(self, home):
        if self.full is None:
            from .ledger import shared_reader
            self.full = shared_reader(home)
        return self.full.refresh(home)

    def recheck(self, home):
        """Refresh for a decision under a lock: contention propagates.

        Unlike :meth:`refresh`, a folder lock held by a writer raises
        :class:`~brr.loom.runtime.ledger.LockContended` instead of returning
        this un-advanced view, so a decision (a body start) never reads stale
        holders. A view that can no longer be extended still falls back.
        """
        if self.facts.fell_back:
            return self._full(home)
        if self.facts.advance(home, blocking=False):
            return self.facts
        from .checkpoint import Fallback as CkFallback
        try:
            fresh = load_shared(home, blocking=False)
        except CkFallback:
            fresh = None
        self.facts.fallback_scans += 1
        self.facts.fell_back = True
        if fresh is not None:
            self.facts = fresh
            remember_shared(home, fresh)
            if self.router is not None:
                self.router.shared = self.router._tick_facts = fresh
                self.router.projection_revision = -1  # the count restarts with a new state
            return fresh
        forget_shared(home)
        if self.router is not None:
            self.router.shared = None
        full = self._full(home)
        if self.router is not None:
            self.router._tick_facts = full
        return full

    def refresh(self, home):
        from .ledger import LockContended
        try:
            return self.recheck(home)
        except LockContended:
            return self.facts

    def now(self, home):
        return self.refresh(home)


def load_shared(home, *, blocking=True) -> SharedFacts:
    """Compose the five checkpointed views from ONE checkpoint set and ONE tail scan.

    Every v3 view must exist, be non-legacy and share the same frontier,
    high-water clock and missing list; ``_tail_scan`` then verifies every file's
    continuity once and yields the tail facts, which are folded into each view
    in canonical order. The scanned frontier is kept on the shared state so
    ``advance`` can later extend it from the ledger's tail without a full scan.
    Any missing, legacy, stale or mismatched set raises ``checkpoint.Fallback``.
    With ``blocking=False`` a folder lock held by a writer raises
    :class:`~brr.loom.runtime.ledger.LockContended` before anything is built.
    """
    from .checkpoint import (Fallback as CkFallback, VIEW_PROJECTIONS, VIEW_ROUTER,
                             VIEW_STARTUP, VIEW_THREADS, VIEW_WISHES, _build_threads,
                             _order_tuple, _tail_scan, _unpack, find_checkpoint)
    from .projectviews import Fallback as ProjFallback, ProjectionState
    from .wishviews import RELEVANT as WISH_KINDS
    founds = [find_checkpoint(home, (view,)) for view in
              (VIEW_WISHES, VIEW_THREADS, VIEW_PROJECTIONS, VIEW_STARTUP, VIEW_ROUTER)]
    if any(found is None for found in founds):
        raise CkFallback("incomplete checkpoint views for shared state")
    if any(found.get("legacy") for found in founds):
        raise CkFallback("legacy checkpoint cannot back shared state")
    base = founds[0]["data"]
    frontier_entries = base.get("frontier")
    if not isinstance(frontier_entries, list):
        raise CkFallback("checkpoint frontier missing")
    for found in founds[1:]:
        data = found["data"]
        if (data.get("frontier") != frontier_entries
                or data.get("max_order") != base.get("max_order")
                or (data.get("missing") or []) != (base.get("missing") or [])):
            raise CkFallback("checkpoint views do not share one frontier")
    tail, scanned = _tail_scan(home, base, blocking=blocking)
    tail_sorted = union(tail) if tail else []
    found_w, found_t, found_p, found_s, found_r = founds
    # thread-reads
    threads = _build_threads(home, found_t, tail_sorted)
    # projections
    pdata = found_p["data"].get("projections_zlib")
    if not isinstance(pdata, (str, bytes, bytearray, memoryview)):
        raise CkFallback("projections checkpoint missing")
    pcounts = found_p["data"].get("counts") or {}
    pdigests = found_p["data"].get("digests") or {}
    try:
        projections = ProjectionState.from_data(
            _unpack(pdata), count=pcounts.get("projections", 0),
            digest=pdigests.get("projections"))
        if tail_sorted:
            projections.ingest(tail_sorted)
    except CkFallback:
        raise
    except ProjFallback as exc:
        raise CkFallback(str(exc)) from exc
    except Exception as exc:
        raise CkFallback(f"malformed projections checkpoint: {type(exc).__name__}: {exc}") from exc
    # startup: validated so a broken startup blob is not hidden; not needed to route
    from .startupviews import Fallback as StartFallback, StartupState
    sdata = found_s["data"].get("startup_zlib")
    if not isinstance(sdata, (str, bytes, bytearray, memoryview)):
        raise CkFallback("startup checkpoint missing")
    scounts = found_s["data"].get("counts") or {}
    sdigests = found_s["data"].get("digests") or {}
    try:
        startup = StartupState.from_data(
            _unpack(sdata), count=scounts.get("startup", 0), digest=sdigests.get("startup"))
        if tail_sorted:
            startup.ingest(tail_sorted)
    except CkFallback:
        raise
    except StartFallback as exc:
        raise CkFallback(str(exc)) from exc
    except Exception as exc:
        raise CkFallback(f"malformed startup checkpoint: {type(exc).__name__}: {exc}") from exc
    # router
    rdata = found_r["data"].get("router_zlib")
    if not isinstance(rdata, (str, bytes, bytearray, memoryview)):
        raise CkFallback("router checkpoint missing")
    rcounts = found_r["data"].get("counts") or {}
    rdigests = found_r["data"].get("digests") or {}
    try:
        router = RouterState.from_data(
            _unpack(rdata), count=rcounts.get("router", 0),
            digest=rdigests.get("router"), pool=getattr(home, "fact_pool", None))
        if tail_sorted:
            router.ingest(tail_sorted)
    except CkFallback:
        raise
    except Fallback as exc:
        raise CkFallback(str(exc)) from exc
    except Exception as exc:
        raise CkFallback(f"malformed router checkpoint: {type(exc).__name__}: {exc}") from exc
    # wishes: lazy chunks plus the tail's wish-relevant rows, with the router's
    # letters to settle a citation the bounded letter index does not hold.
    from .checkpoint import CompactWishes
    wish_tail = [f for f in tail_sorted if f.kind in WISH_KINDS]
    wishes = CompactWishes(home, found_w, union(wish_tail) if wish_tail else [], letters=router.letter)
    shared = SharedFacts(router, threads=threads, wishes=wishes,
                         projections=projections, home=home)
    clock = base.get("max_order")
    best = None if clock is None else (int(clock[0]), int(clock[1]), str(clock[2]), str(clock[3]))
    for fact in tail_sorted:
        key = _order_tuple(fact)
        if best is None or key > best:
            best = key
    prefix_missing = {str(x) for x in (base.get("missing") or ())}
    tail_ids = {fact.id for fact in tail_sorted}
    shared.frontier = scanned
    shared.max_order = best
    shared.missing = {ident for ident in prefix_missing if ident not in tail_ids}
    for fact in tail_sorted:
        shared._remember_tail_id(fact.id)
    shared.startup = startup
    return shared
