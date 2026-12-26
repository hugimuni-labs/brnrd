"""Append-only facts. One writer, the loom; a test may inject a letter."""

from __future__ import annotations

import fcntl
import hashlib
import io
import json
import marshal
import os
import re
import threading
import time
import weakref
from collections import defaultdict, OrderedDict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from brr.daemon2.facts import Fact, keep, union

from .home import Home, atomic_write, mint, thread_of
from .registry import admit, resource_of
from .tally import counted


class LedgerConflict(RuntimeError):
    """The same fact id already exists with different content."""


def _content(fact: Fact) -> str:
    return json.dumps(
        [fact.kind, fact.by, fact.data], sort_keys=True, separators=(",", ":"),
    )


def _freeze(data: dict) -> dict:
    """Return the same deep JSON representation a subsequent disk read sees.

    Repo declarations contain tuple pairs. A shallow copy leaves those tuples
    in a locally appended Fact while the ledger decodes them as arrays, which
    would make the carried view report a false duplicate-ID conflict.
    """
    return json.loads(json.dumps(data))


# The loom's own file, not a strand's. One writer: the router, except a
# strand's loom still records that strand's exit and a person asks for a machine.
_LOOM_KINDS = {
    "connector.declared", "loom.github-credential",
    "letter.presence", "lease", "released", "attention", "router", "router.renewed",
    "speech", "speech.part", "sense.said", "sense.exited", "run.ended", "thread.closed", "attempt.ended", "core.refilled", "port.drained", "letter.disposed", "letter.due",
    "loom.started", "home.migrated", "loom.degraded", "loom.recovered", "loom.moved", "loom.pruned", "loom.stopped", "lease.fenced", "lease.handed", "machines.prefer", "machines.pin", "machines.name", "self.healed",
    "update.offered", "update.decided", "update.checked",
    "library.problem", "library.cleared", "place.offered", "interview.offer", "interview.offered",
    "board.post", "draft", "draft.sent", "draft.dropped", "aside",
}


def strand_of(fact: Fact) -> str | None:
    """Explicit strand, strand writer, or a letter's strand sender."""
    strand = fact.data.get("strand")
    if isinstance(strand, str) and strand:
        return strand
    if fact.by.startswith("strand:"):
        return fact.by.split(":", 1)[1]
    sender = fact.data.get("from") if fact.kind == "letter" else None
    return sender if isinstance(sender, str) and sender.startswith("s-") else None


def fact_filename(fact: Fact) -> str:
    """loom.jsonl holds leases, releases, attention, and injected letters."""
    if fact.kind == "view.checkpoint":
        return "views.jsonl"
    if ((fact.kind in {"source", "blob", "note"} and fact.by.startswith("loom:"))
            or (fact.kind == "note" and fact.by.startswith("person:"))):
        return "loom.jsonl"
    if fact.kind == "block.lifted":
        return "loom.jsonl"
    if resource_of(fact.kind) == "wish" and fact.by.startswith(("person:", "loom:")):
        return "loom.jsonl"
    if fact.kind in _LOOM_KINDS:
        return "loom.jsonl"
    if fact.kind == "letter" and "gen" not in fact.data:
        return "loom.jsonl"
    strand = strand_of(fact)
    if not isinstance(strand, str) or not strand or "/" in strand:
        raise ValueError(f"no strand file for {fact.kind} {fact.id}")
    return f"{strand}.jsonl"


#: A ledger row written before a rename, in today's words (10052: molt became reincarnate).
FRESH_MOLT = "Fresh molt: start from main."
LEGACY_FRESH_MOLT = "Fresh reincarnation: start from main."


def _fact_row(body: bytes):
    """The JSON object on one ledger line, or None if the line is not an object.

    Invalid JSON still raises ValueError: a failed parse must stay visible.
    """
    row = json.loads(body)
    return row if isinstance(row, dict) else None


def attempt_fact_id(kind: str, thread: str, gen: int, strand: str) -> str:
    """A thread generation is only unique within one install's known history."""
    return f"{kind}:{thread}:{gen}:{strand}"


def renamed(row: dict) -> dict:
    """The one place an old name is read: kind ``molt``, a letter's ``molt`` marker, the
    ``molted`` ending map to the existing schema. Fresh control letters use molt wording."""
    kind, data = row.get("kind"), row.get("data")
    if kind == "molt":
        row = {**row, "kind": "reincarnate"}
    if isinstance(data, dict):
        if kind in {"lease", "released"}:
            thread, gen, strand = (data.get(key) for key in ("thread", "gen", "strand"))
            if strand and row.get("id") == f"{kind}:{thread}:{gen}":
                row = {**row, "id": attempt_fact_id(kind, thread, gen, strand)}
        if "molt" in data:
            data = {("reincarnate" if key == "molt" else key): value for key, value in data.items()}
        if kind == "attempt.ended" and data.get("cause") == "molted":
            data = {**data, "cause": "reincarnated"}
        if kind == "letter" and data.get("reincarnate") and data.get("body") == LEGACY_FRESH_MOLT:
            data = {**data, "body": FRESH_MOLT}
        if data is not row.get("data"):
            row = {**row, "data": data}
    return row


def read_file(path: Path, select=None) -> list[Fact]:
    """Parse one jsonl file, skipping a trailing line the process didn't finish."""
    raw = path.read_bytes()
    if not raw:
        return []
    if not raw.endswith(b"\n"):
        cut = raw.rfind(b"\n")
        raw = raw[:cut + 1] if cut >= 0 else b""
    return _parse_lines(raw, select)


def _parse_lines(raw: bytes, select=None) -> list[Fact]:
    facts = []
    # Iterate the buffer line by line: split/splitlines would copy the whole
    # ledger (and its decoded text) before one fact is parsed.
    for line in io.BytesIO(raw):
        body = line[:-1] if line.endswith(b"\n") else line
        if not body.strip():
            continue
        if select is not None and not select(body):
            continue
        row = _fact_row(body)
        if row is None:
            continue
        facts.append(Fact.from_row(renamed(row)))
    return facts


# A compact row written by ``append`` sorts keys, so "kind" and "v" end it.
_RENEWAL_TAIL = b',"kind":"router.renewed","v":1}'
_RENEWAL_GEN = re.compile(rb'"gen":(\d+)')
_RENEWAL_INSTALL = re.compile(rb'"install":"([^"]+)"')
_RENEWAL_HLC = re.compile(rb'"hlc":\[(\d+),(\d+),"([^"]+)"\]')
_RENEWAL_ID = re.compile(rb'"id":"([^"]+)"')


def _renewal_winner(line: bytes):
    """``(key, order)`` of a compact ``router.renewed`` row, without decoding it.

    Superseded renewals are cut by ``newest_renewals`` after decoding today;
    reading only the fields that choose the winner keeps every other renewal
    line out of JSON and Fact objects. Returns None when the row is not in the
    writer's compact shape, so the caller falls back to the ordinary decode.
    """
    if not line.endswith(_RENEWAL_TAIL):
        return None
    data = line.find(b'"data":{')
    end = line.find(b"}", data) if data >= 0 else -1
    if data < 0 or end < 0:
        return None
    block = line[data:end]
    gen = _RENEWAL_GEN.search(block)
    install = _RENEWAL_INSTALL.search(block)
    hlc = _RENEWAL_HLC.match(line, line.rfind(b'"hlc":['))
    ident = _RENEWAL_ID.match(line, line.rfind(b'"id":"'))
    if not (gen and install and hlc and ident):
        return None
    stamp = (int(hlc.group(1)), int(hlc.group(2)), hlc.group(3).decode())
    return ((install.group(1).decode(), int(gen.group(1))),
            (stamp, ident.group(1).decode()))


def read_facts(home: Home) -> list[Fact]:
    """Union every install's folder. Appending stays inside the caller's own.

    The process's one fold of this home, rescanned now and copied: a copy is
    a list of pointers, a refold was ~200 MB and ~5 s (2026-10-30: the loom
    held several at once, swapped them out, and gc paged them back in).
    """
    root = home.root / "ledger" / "facts"
    if not root.is_dir():
        return []
    return list(shared_reader(home).now(home))


# A compact row written by ``append`` sorts its keys, so "kind" ends the
# top-level object just before "v". Nested data's own "kind" never matches.
_KIND_TAIL = re.compile(rb'"kind":"([^"]+)","v":\d+\}\s*$')


def select_kinds(kinds):
    """A ``LedgerReader(select=...)`` that keeps only rows whose top-level kind is named."""
    wanted = {kind.encode() for kind in kinds}

    def select(line: bytes) -> bool:
        match = _KIND_TAIL.search(line)
        if match is not None:
            return match.group(1) in wanted
        try:
            row = json.loads(line)
        except ValueError:
            return True  # let the normal decode raise on a malformed row
        return isinstance(row, dict) and row.get("kind") in kinds

    return select


def read_kinds(home: Home, kinds) -> list[Fact]:
    """Read only the facts of ``kinds``: other rows are never json-decoded.

    A fresh process-local selected reader, for one-shot verbs and hooks that
    need a slice of the ledger instead of its whole hold.
    """
    root = home.root / "ledger" / "facts"
    if not root.is_dir():
        return []
    return list(LedgerReader(select=select_kinds(kinds)).now(home))


def fact_order(fact):
    return (fact.hlc or (int(datetime.fromisoformat(fact.at).timestamp() * 1000),
                         0, fact.by), fact.id)


def newest_renewals(facts) -> list:
    """``facts`` with each (install, gen)'s ``router.renewed`` cut to its newest.

    A renewal only says its lease was alive until ``until``; the router row
    for a generation is what grants (never a renewal), only a generation's
    newest deadline is ever read, and nothing names one in ``after``. On
    2026-10-30 they were 107k of the ledger's 155k facts. The
    files keep every one; only a built view drops the superseded.
    """
    facts = list(facts)
    newest = {(f.data.get("install"), f.data.get("gen")): f.id
              for f in facts if f.kind == "router.renewed"}
    if len(newest) == sum(1 for f in facts if f.kind == "router.renewed"):
        return facts
    return [f for f in facts if f.kind != "router.renewed"
            or newest[(f.data.get("install"), f.data.get("gen"))] == f.id]


ANSWER_EVIDENCE_SHELLS = ("agy", "copilot")


class LedgerView(list):
    """Canonical process-local ledger, with an explicit revision and delta.

    Only append is mutable. Disk changes replace the view on repair. Ordinary
    extension is proven conservatively: every new priority exceeds every old
    priority and no new id resolves an old missing predecessor. Otherwise the
    authoritative union is replayed. Startup never restores a checkpoint.
    """
    def __init__(self, facts=()):
        super().__init__()
        self.revision = 0
        self.by_id = {}
        self.positions = {}
        self.by_kind = defaultdict(list)
        self.raw_letters = {}
        self.person_inputs = defaultdict(int)
        self.named_letters = {}
        self.letters_by_source = defaultdict(set)
        self.letters_by_reply = defaultdict(set)
        self.sources_by_blob = defaultdict(set)
        self.letter_projections = {}
        self.noncanonical_letters = False
        self.seat_history = defaultdict(list)
        self.by_body = defaultdict(list)
        self.by_strand = defaultdict(list)
        self.latest = {}
        self.latest_strand = {}
        self.latest_at = {}
        self.body_outcomes = {}
        self.timed = {}
        self.due_ids = set()
        self.missing = set()
        self.maximum = None
        self.cache = {}
        self.merged_kinds = {}
        self.semantic_revision = 0
        # Repairs so far: a key built from kind counts adds it, since a rebuild can shrink a kind.
        self.rebuilds = 0
        self.reducer = None
        self.delta = ()
        self.reset = True
        self.duplicates = []
        self.extend(facts)

    def _add(self, fact):
        if fact.kind != "router.renewed":
            self.semantic_revision += 1
        self.positions[fact.id] = len(self)
        super().append(fact)
        self.by_id[fact.id] = fact
        self.by_kind[fact.kind].append(fact)
        if fact.kind in {"lease", "attempt.ended"}:
            self.seat_history[fact.data.get("thread")].append(fact)
        if fact.kind in {"letter", "source"} and str(fact.data.get("from", "")).startswith(("person:", "p-")):
            target = str(fact.data.get("to", ""))
            self.person_inputs[target.removeprefix("thread:") if target.startswith("thread:") else "*"] += 1
        self.by_body[(fact.data.get('strand'), fact.data.get('gen'))].append(fact)
        strand = fact.data.get('strand')
        self.by_strand[strand].append(fact)
        self.latest[(fact.kind, strand, fact.data.get('gen'))] = fact
        self.latest_strand[(fact.kind, strand)] = fact
        stamp = datetime.fromisoformat(fact.at).timestamp()
        self.latest_at[(fact.kind, strand)] = max(self.latest_at.get((fact.kind, strand), 0), stamp)
        if fact.kind == 'letter':
            self.raw_letters[fact.id] = fact
            name = str(fact.data.get('id') or fact.id)
            self.noncanonical_letters |= name != fact.id
            self.named_letters[name] = fact
            self.letters_by_source[fact.data.get('cites')].add(fact.id)
            self.letters_by_reply[fact.data.get('re')].add(fact.id)
        elif fact.kind == 'source':
            for ref in fact.after:
                self.sources_by_blob[ref].add(fact.id)
        if fact.kind == 'letter' and fact.data.get('at'):
            self.timed[fact.id] = fact
        elif fact.kind == 'letter.due':
            self.due_ids.add(fact.id)
            self.timed.pop(fact.data.get('letter'), None)
        self._index_body_outcome(fact, stamp)
        self.missing.update(p for p in fact.after if p not in self.by_id)
        self.missing.discard(fact.id)
        key = fact_order(fact)
        self.maximum = max(self.maximum, key) if self.maximum is not None else key

    def _index_body_outcome(self, fact, stamp):
        data = fact.data
        body = data.get("body")
        if (fact.kind == "letter" and data.get("re") and isinstance(body, str) and body.strip()
                and data.get("from") and fact.by == f"strand:{data['from']}"
                and not (data.get("edit") or data.get("reincarnate"))):
            strand, outcome, reason = data["from"], "answer", ""
        elif (fact.kind == "attempt.ended" and data.get("cause") == "failed"
              and not data.get("evidence", {}).get("home_failure")):
            strand, outcome = data["strand"], "failure"
            evidence = data.get("evidence", {})
            reason = ("sign-in blocked" if evidence.get("auth_block") else
                      "quota blocked" if evidence.get("core_limit") else "attempt failed")
        else:
            return
        lease = self.latest.get(("lease", strand, data.get("gen")))
        if lease is None or lease.data.get("shell") not in ANSWER_EVIDENCE_SHELLS:
            return
        key = (lease.data.get("install"), lease.data["shell"], outcome)
        previous = self.body_outcomes.get(key)
        if previous is None or previous[0] <= stamp:
            self.body_outcomes[key] = (stamp, fact.at, reason)

    def incoming(self, facts) -> tuple[list, bool]:
        """The batch's new facts in canonical order, and whether they reorder this view.

        Records a displaced duplicate as it goes: call it once per batch.
        """
        added, displaced = [], False
        for fact in facts:
            old = self.by_id.get(fact.id)
            if old is not None:
                if old == fact:
                    continue
                # Another install's copy of an ingested source: the lower HLC
                # stays, and displacing a held copy replays the union.
                if keep(old, fact) is old:
                    self.duplicates.append(fact)
                    continue
                displaced = True
            added.append(fact)
        if not added:
            return [], False
        # union(delta) validates duplicates/cycles within the incoming batch.
        delta = union(added, duplicates=self.duplicates)
        return delta, (displaced or any(f.id in self.missing for f in delta)
                       or self.maximum is not None and any(fact_order(f) <= self.maximum for f in delta))

    def extend(self, facts):
        self.apply(*self.incoming(facts))

    def apply(self, delta, repair):
        """Add what ``incoming`` returned, rebuilding this view in place on a reorder."""
        if not delta:
            self.delta = ()
            return
        if not len(self):  # a first load builds the view: cut renewals as a rebuild does
            delta = newest_renewals(delta)
        if repair:
            duplicates = self.duplicates
            ordered = union(self, delta, duplicates=duplicates)
            fresh = LedgerView(ordered)
            fresh.duplicates = duplicates
            prior, rebuilds = self.revision, self.rebuilds
            self.__dict__.clear()
            self.__dict__.update(fresh.__dict__)
            super().clear()
            super().extend(fresh)
            self.revision = prior + 1
            self.rebuilds = rebuilds + 1
            self.delta = tuple(ordered)
            self.reset = True
        else:
            for fact in delta:
                self._add(fact)
            self.revision += 1
            self.delta = tuple(delta)
            self.reset = False

    def append(self, fact):
        self.extend((fact,))

    def project_letters(self, name, inputs, build):
        """Carry source projections; visit only new or newly resolvable letters."""
        if self.noncanonical_letters:
            return self.project(name, inputs, lambda rows: build(rows, None))
        kinds = ('letter', 'source', 'blob')
        counts = tuple(len(self.by_kind[kind]) for kind in kinds)
        prior = self.letter_projections.get(name)
        if prior is None or prior[0] != inputs:
            selected, result = set(self.raw_letters), {}
        else:
            _, cursors, result = prior
            if cursors == counts:
                return result
            selected = set()
            for kind, offset in zip(kinds, cursors):
                for fact in self.by_kind[kind][offset:]:
                    if kind == 'letter':
                        selected.add(fact.id)
                        selected.update(self.letters_by_reply.get(fact.id, ()))
                    elif kind == 'source':
                        selected.update(self.letters_by_source.get(fact.id, ()))
                    else:
                        for source in self.sources_by_blob.get(fact.id, ()):
                            selected.update(self.letters_by_source.get(source, ()))
        letters = [self.raw_letters[ident] for ident in sorted(selected, key=self.positions.__getitem__)]
        for ident in selected:
            result.pop(ident, None)
        result.update(build(self, letters))
        self.letter_projections[name] = (inputs, counts, result)
        return result

    def project(self, name, inputs, build, kinds=None):
        """``build(self)`` once per change to what it reads, else the last result.

        ``kinds`` declares what it reads: ``build`` then gets only those rows, in
        ledger order, and an append of any other kind (a renewal, a receipt)
        keeps the result. Without ``kinds`` a name falls back to the table below,
        then to ``semantic_revision``: any fact but a renewal rebuilds it.
        """
        if kinds is not None:
            kinds = tuple(kinds)
            revision = tuple(len(self.by_kind[kind]) for kind in kinds)
            key = (name, inputs)
            prior = self.cache.get(key)
            if prior is None or prior[0] != revision:
                self.cache[key] = (revision, build(kind_facts(self, *kinds)))
            return self.cache[key][1]

        dependencies = {
            'senders': ('lease',),
            'reply-channels': ('source', 'letter'),
            'attachments': ('source', 'blob', 'letter'),
            'reply-context': ('source', 'letter'),
            'letters-by-sender': ('letter',),
        }
        if name == 'body-state':
            revision = len(self.by_body[inputs[:2]])
        elif name in dependencies:
            revision = tuple(len(self.by_kind[kind]) for kind in dependencies[name])
        else:
            revision = self.semantic_revision
        key = (name, inputs)
        prior = self.cache.get(key)
        if prior is None or prior[0] != revision:
            self.cache[key] = (revision, build(self))
        return self.cache[key][1]


def kind_facts(facts, *kinds):
    """Indexed raw rows in canonical order, or the ordinary iterable fallback."""
    if isinstance(facts, LedgerView):
        if len(kinds) == 1:
            return facts.by_kind[kinds[0]]
        # Bodies ask for the same merge every tick; re-sort only after one of its kinds grew.
        counts = tuple(len(facts.by_kind[kind]) for kind in kinds)
        prior = facts.merged_kinds.get(kinds)
        if prior is None or prior[0] != counts:
            prior = facts.merged_kinds[kinds] = (counts, sorted(
                (f for kind in kinds for f in facts.by_kind[kind]), key=lambda f: facts.positions[f.id]))
        return prior[1]
    if hasattr(facts, "rows_of_kind"):
        return facts.rows_of_kind(*kinds)
    return [f for f in facts if f.kind in kinds]


def has_fact(facts):
    """``ident -> bool`` over the view's own id index; only a plain list is walked."""
    if isinstance(facts, LedgerView):
        return facts.by_id.__contains__
    if hasattr(facts, "has_id"):
        return facts.has_id
    return {f.id for f in facts}.__contains__


# Every write into ledger/facts touches this after its bytes are down, so a
# reader that sees it unchanged skips stat-ing every stream. A writer running
# code from before the marker does not touch it: FULL_EVERY bounds that.
MARKER = ".changed"
FULL_EVERY = 2.0
#: Bytes before a stream's cursor kept to tell an append from a longer rewrite.
TAIL = 256


def mark_changed(facts_root, stream=None) -> None:
    """Publish a stream name; serialize rotation with all journal appends."""
    root = Path(facts_root)
    with open(root / ".changed.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = root / MARKER
        if stream is None:
            path.touch()
        else:
            name = Path(stream).relative_to(root).as_posix()
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                if os.fstat(fd).st_size > 65536:
                    replacement = root / ".changed.next"
                    replacement.write_bytes(b"")
                    os.replace(replacement, path)
                    os.close(fd)
                    fd = os.open(path, os.O_WRONLY | os.O_APPEND)
                os.write(fd, (name + "\n").encode())
            finally:
                os.close(fd)
    from .wake import poke
    poke(root.parent.parent)


class ChangeJournal:
    """A cursor advances only over complete names, never over a partial line."""
    def __init__(self):
        self.key = None
        self.offset = 0
        self.stamp = None
        self.full_at = 0.0
        self.named = False

    def read(self, root):
        now = time.monotonic()
        try:
            with open(Path(root) / MARKER, "rb") as handle:
                stat = os.fstat(handle.fileno())
                key = (str(root), stat.st_ino)
                stamp = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
                reset = key != self.key or stat.st_size < self.offset
                handle.seek(0 if reset else self.offset)
                raw = handle.read()
        except FileNotFoundError:
            return None
        complete = raw[:raw.rfind(b"\n") + 1]
        try:
            names = complete.decode().splitlines()
        except UnicodeDecodeError:
            names = []
            reset = True
        if any(len(name.split("/")) != 2 or name.startswith(".") or
               any(part in ("", ".", "..") for part in name.split("/")) for name in names):
            reset = True
            names = []
        if stamp != self.stamp:
            self.named = bool(complete and names)
        full = (reset or (stamp != self.stamp and not complete) or
                now - self.full_at >= (30.0 if self.named else FULL_EVERY))
        self.key, self.stamp = key, stamp
        self.offset = (0 if reset else self.offset) + len(complete)
        if full:
            self.full_at = now
            return None
        return set(names)


def _directory_stamps(directory):
    """List and stat relative names without allocating a Path for each call."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        result = {}
        for name in os.listdir(fd):
            if name.endswith(".jsonl"):
                stat = os.stat(name, dir_fd=fd)
                result[name] = (stat.st_dev, stat.st_ino, stat.st_size,
                                stat.st_mtime_ns, stat.st_ctime_ns)
        return result
    finally:
        os.close(fd)


def _marker(root: str):
    try:
        st = os.stat(os.path.join(root, MARKER))
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns


def _names(directory, *, dirs=False):
    try:
        with os.scandir(directory) as entries:
            return [e.name for e in entries
                    if not e.name.startswith(".") and (e.is_dir() if dirs else e.is_file())]
    except (FileNotFoundError, NotADirectoryError):
        return []


class ScanStopped(Exception):
    """A stop Event set during a ledger scan (shutdown); the view is not used."""


class FactPool:
    """Share historical rows without extending their lifetime.

    The writer resumes a router checkpoint, the tick loads it independently,
    and the board decodes the ledger. Only reuse after each reader has done
    its own validation. Letters can gain a body in place during hydration.
    """

    def __init__(self):
        self.rows = weakref.WeakValueDictionary()
        self.lock = threading.Lock()

    def share(self, fact):
        if fact.kind == "letter" or not isinstance(fact.id, str):
            return fact
        with self.lock:
            prior = self.rows.get(fact.id)
            if prior is None:
                self.rows[fact.id] = fact
                return fact
        # Plain decoded rows only. Equality alone conflates True, 1 and
        # 1.0, signed zero, and dictionaries with different insertion order.
        # Marshal v2 preserves these distinctions without reference tags
        # depending on which strings a decoder happened to intern.
        if prior == fact and marshal.dumps(prior.row(), 2) == marshal.dumps(fact.row(), 2):
            return prior
        return fact


class LedgerReader:
    """Process-local incremental view; the files remain authoritative.

    Only complete lines advance the offset. Replacement, truncation, and
    same-size edits invalidate a stream; removed files leave the union.
    ``read`` returns a fresh list because a tick appends its own observations.
    A view ``refresh`` returned only ever grows at its tail: a reorder builds a
    new view, so a walker on another thread never sees one half-rebuilt.
    """

    def __init__(self, *, select=None, stop=None, pool=None):
        self.pool = pool
        # A read-only projection can discard unrelated JSONL rows before decoding.
        self.select = select
        # Optional threading.Event checked during a scan (shutdown).
        self.stop = stop
        self.streams = {}
        self.listing = (None, [])
        self.ordered = LedgerView()
        self.revision = 0
        self.seen = (None, None, 0.0)
        self.journal = ChangeJournal()
        # One scan at a time: the loop, the board and every read_facts share a reader.
        self.lock = threading.Lock()

    def read(self, home: Home) -> list[Fact]:
        return list(self.refresh(home))

    def refresh(self, home: Home) -> LedgerView:
        root = str(home.root / "ledger" / "facts")
        from .start_deadline import locked

        with locked(self.lock):
            marker, now = _marker(root), time.monotonic()
            names = self.journal.read(root)
            if names == set():
                return self.ordered
            try:
                view = self._scan(root, names)
            except BaseException:
                self.journal.key = None
                raise
            self.seen = (root, marker, now)
            return view

    def now(self, home: Home) -> LedgerView:
        """``refresh`` without the marker's grace: every stream is stat'ed now."""
        root = str(home.root / "ledger" / "facts")
        from .start_deadline import locked

        with locked(self.lock):
            marker, now = _marker(root), time.monotonic()
            view = self._scan(root)
            self.seen = (root, marker, now)
            return view

    @counted("scan")
    def _scan(self, root: str, selected=None) -> LedgerView:
        # Path.glob plus a Path sort costs more than the stats below; keep the parts order.
        if selected is None:
            names = sorted((directory, name) for directory in _names(root, dirs=True)
                           for name in _names(f"{root}/{directory}") if name.endswith(".jsonl"))
            if self.listing[0] != (root, names):
                self.listing = ((root, names), [Path(root, *parts) for parts in names])
            paths = self.listing[1]
            streams = {}
            changed = set(paths) != set(self.streams)
            repair = bool(set(self.streams) - set(paths))
        else:
            paths = [Path(root, name) for name in sorted(selected) if name.endswith(".jsonl")]
            streams = dict(self.streams)
            changed = repair = False
        additions = []
        renewals = {}
        for path in paths:
            if self.stop is not None and self.stop.is_set():
                raise ScanStopped()
            prior = self.streams.get(path)
            if prior is not None:
                # An unchanged stream costs one stat, not an open: hundreds of streams, every body, every tick.
                try:
                    stat = os.stat(prior[2])
                except FileNotFoundError:
                    stat = None
                if stat is None:
                    repair = changed = True
                    streams.pop(path, None)
                    continue
                if prior[0] == (stat.st_dev, stat.st_ino, stat.st_size,
                                                     stat.st_mtime_ns, stat.st_ctime_ns):
                    streams[path] = prior
                    continue
            try:
                handle = path.open("rb")
            except FileNotFoundError:
                repair = changed = True
                streams.pop(path, None)
                continue
            with handle:
                stat = os.fstat(handle.fileno())
                stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                         stat.st_ctime_ns)
                prior = self.streams.get(path)
                if prior is not None and prior[0] == stamp:
                    streams[path] = prior
                    continue
                changed = True
                if prior is None:
                    # A cold read streams complete lines: the file is never held
                    # whole (nor split into a list of every line). Superseded
                    # renewals are compared by their fields and only the winners
                    # are decoded into Fact objects.
                    offset, tail = 0, b""
                    while True:
                        if self.stop is not None and self.stop.is_set():
                            raise ScanStopped()
                        line = handle.readline()
                        if not line.endswith(b"\n"):
                            break
                        offset += len(line)
                        tail = (tail + line)[-TAIL:]
                        body = line[:-1]
                        if not body.strip():
                            continue
                        if self.select is not None and not self.select(body):
                            continue
                        renewal = _renewal_winner(body)
                        if renewal is not None:
                            key, order = renewal
                            old = renewals.get(key)
                            if old is None or order > old[0]:
                                renewals[key] = (order, body)
                            continue
                        row = _fact_row(body)
                        if row is None:
                            continue
                        fact = Fact.from_row(renamed(row))
                        additions.append(self.pool.share(fact) if self.pool else fact)
                    streams[path] = (stamp, offset, str(path), tail)
                    continue
                raw = None
                if (prior is not None and prior[0][:2] == stamp[:2]
                        and stat.st_size > prior[0][2]):
                    # Grown in place is an append only if the bytes before the cursor
                    # are still the ones read: a hand edit rewrites hand.jsonl longer.
                    offset, tail = prior[1], prior[3]
                    handle.seek(offset - len(tail))
                    raw = handle.read()
                    if raw.startswith(tail):
                        raw = raw[len(tail):]
                    else:
                        raw = None
                if raw is None:
                    offset = 0
                    repair = repair or prior is not None
                    handle.seek(0)
                    raw = handle.read()
                if self.stop is not None and self.stop.is_set():
                    raise ScanStopped()
                complete = raw if raw.endswith(b"\n") else raw[:raw.rfind(b"\n") + 1]
                added = _parse_lines(complete, self.select)
                tail = ((prior[3] if prior is not None and offset else b"") + complete)[-TAIL:]
                streams[path] = (stamp, offset + len(complete), str(path), tail)
                additions.extend(added)
        for _key, (_order, body) in renewals.items():
            row = _fact_row(body)
            if row is not None:
                additions.append(Fact.from_row(renamed(row)))
        if changed:
            if repair:
                duplicates = []
                self.ordered = LedgerView(union(*(read_file(path, self.select) for path in sorted(streams)),
                                                duplicates=duplicates))
                self.ordered.duplicates = duplicates
            else:
                delta, reorder = self.ordered.incoming(additions)
                if reorder:
                    duplicates = list(self.ordered.duplicates)
                    self.ordered = LedgerView(union(self.ordered, delta, duplicates=duplicates))
                    self.ordered.duplicates = duplicates
                else:
                    self.ordered.apply(delta, reorder)
            self.revision += 1
        self.streams = streams
        return self.ordered


_SHARED: dict[str, LedgerReader] = {}
_SHARED_LOCK = threading.Lock()


def shared_reader(home: Home) -> LedgerReader:
    """The process's one reader of a home's ledger."""
    with _SHARED_LOCK:
        return _SHARED.setdefault(str(home.root / "ledger" / "facts"),
                                  LedgerReader(pool=getattr(home, "fact_pool", None)))


def _content_key(fact: Fact) -> bytes:
    """A compact fingerprint of a fact's content (id-independent, as _content is)."""
    return hashlib.blake2b(_content(fact).encode(), digest_size=16).digest()


def release_reader(home: Home) -> None:
    """Drop this process's full-ledger view when the caller no longer needs it."""
    import gc
    with _SHARED_LOCK:
        _SHARED.pop(str(home.root / "ledger" / "facts"), None)
    gc.collect()


class WriterIndex:
    """Process-shared ID/content and HLC cache, prepared outside the fact lock.

    ``existing`` maps each row id to a content digest and a packed file position in place of the
    decoded Fact, so the writer's cold index stays a small fraction of the
    ledger in memory; a duplicate append reads its stored row back from the
    file only when one actually recurs.
    """
    def __init__(self):
        self.stamps = {}
        self.existing = {}
        self.clocks = {}
        self.files = []
        self.file_numbers = {}
        self.names = {}
        self.journal = ChangeJournal()

    def refresh(self, directory):
        selected = self.journal.read(directory.parent)
        full = selected is None
        metadata = _directory_stamps(directory) if full else {}
        if full:
            paths = [self.names.get(name) or directory / name for name in sorted(metadata)]
        else:
            paths = [self.names.get(name.split("/")[1]) or directory / name.split("/")[1]
                     for name in sorted(selected) if name.split("/")[0] == directory.name
                     and name.endswith(".jsonl")]
        stamps = {} if full else dict(self.stamps)
        changed = []
        repair = full and bool(set(self.stamps) - set(paths))
        for path in paths:
            prior = self.stamps.get(path)
            try:
                if full:
                    stamp = metadata[path.name]
                else:
                    stat = path.stat()
                    stamp = (stat.st_dev, stat.st_ino, stat.st_size,
                             stat.st_mtime_ns, stat.st_ctime_ns)
            except OSError:
                repair = True
                continue
            if prior and prior[0] == stamp:
                stamps[path] = prior
                continue
            grows = bool(prior and prior[0][:2] == stamp[:2] and stamp[2] > prior[0][2])
            if prior and not grows:
                repair = True
            changed.append((path, stamp, prior[1] if grows else 0))
        if repair and not full:
            self.journal.key = None
            return self.refresh(directory)
        if repair:
            existing, clocks = {}, {}
            files, file_numbers = [], {}
        else:
            existing, clocks = self.existing, self.clocks
            files, file_numbers = self.files, self.file_numbers
        streams = changed
        if repair:
            # Rebuild every file from row zero using its fresh metadata.
            streams = []
            for path in paths:
                try:
                    stat = path.stat()
                    stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                             stat.st_ctime_ns)
                except OSError:
                    continue
                streams.append((path, stamp, 0))
            stamps = {}
        for path, stamp, offset in streams:
            try:
                with path.open('rb') as handle:
                    handle.seek(offset)
                    raw = handle.read()
            except OSError:
                continue
            complete = raw[:raw.rfind(b'\n') + 1]
            if path not in file_numbers:
                file_numbers[path] = len(files)
                files.append(path)
            file_number = file_numbers[path]
            stream = io.BytesIO(complete)
            while line := stream.readline():
                body = line[:-1] if line.endswith(b'\n') else line
                if not body.strip():
                    continue
                row = _fact_row(body)
                if row is None:
                    continue
                fact = Fact.from_row(renamed(row))
                key = _content_key(fact)
                old = existing.get(fact.id)
                if old is not None and old[:16] != key:
                    raise LedgerConflict(f'conflicting fact id: {fact.id}')
                if fact.hlc:
                    install = fact.hlc[2]
                    clocks[install] = max(clocks.get(install, (-1, -1)), fact.hlc[:2])
                position = offset + stream.tell() - len(line)
                if old is not None:
                    old_path = files[int.from_bytes(old[16:20], "little")]
                    try:
                        preferred = directory / fact_filename(fact)
                    except ValueError:
                        preferred = None
                    if old_path == preferred or (path != preferred and old_path <= path):
                        continue
                existing[fact.id] = (key + file_number.to_bytes(4, "little")
                                     + position.to_bytes(8, "little"))
            stamps[path] = (stamp, offset + len(complete))
        self.existing, self.clocks, self.stamps = existing, clocks, stamps
        self.files, self.file_numbers = files, file_numbers
        self.names = {path.name: path for path in stamps}

    def next_hlc(self, install):
        ms = int(time.time() * 1000)
        best_ms, counter = self.clocks.get(install, (-1, -1))
        return (ms, 0, install) if ms > best_ms else (best_ms, counter + 1, install)


_writer_indexes = OrderedDict()
# Serialize cache refresh through commit, including direct rollback callers.
# Reentrant because startup also uses _writer_index independently.
_writer_lock = threading.RLock()


def _writer_index(directory):
    with _writer_lock:
        key = directory.resolve()
        index = _writer_indexes.pop(key, None) or WriterIndex()
        _writer_indexes[key] = index
        while len(_writer_indexes) > 32:
            _writer_indexes.popitem(last=False)
        try:
            index.refresh(directory)
        except BaseException:
            _writer_indexes.pop(key, None)
            raise
        return index


def _heal_tail(path: Path) -> None:
    """Repair only an unfinished tail; ordinary appends read one byte."""
    try:
        handle = path.open('r+b')
    except FileNotFoundError:
        return
    with handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if not size:
            return
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) == b'\n':
            return
        end = size
        while end:
            start = max(0, end - 8192)
            handle.seek(start)
            block = handle.read(end - start)
            cut = block.rfind(b'\n')
            if cut >= 0:
                end = start + cut + 1
                break
            end = start
        handle.truncate(end)
        handle.flush()
        os.fsync(handle.fileno())


# Called with the lock's path when ``append`` finds it held, before it waits:
# the loom sets it to resume a call it paused that holds the lock (pausing.py).
ON_CONTENDED = None


def generation_path(path: Path) -> Path:
    """Sidecar file holding a fact file's replacement generation token."""
    return path.with_name(f".{path.name}.gen")


def read_generation(path: Path) -> str:
    """A fact file's replacement generation; empty until a product path replaces it.

    The sidecar sits beside the fact file, so a copied home carries the token
    with the bytes it names.
    """
    try:
        return generation_path(path).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return ""


def bump_generation(folder: Path, path: Path) -> str:
    """Give a fact file a fresh token. Caller holds ``folder/.lock`` exclusive.

    The token is durable before the caller's ``os.replace``: a crash in between
    leaves the old bytes under a new token, which invalidates old frontiers
    instead of letting them match the replacement.
    """
    token = os.urandom(16).hex()
    atomic_write(generation_path(path), token + "\n", sync_directory=True)
    return token


class LockContended(Exception):
    """``facts_lock`` was asked not to wait and another holder had the lock."""

    def __init__(self, folder: Path):
        super().__init__(f"{folder}/.lock")
        self.folder = folder


@contextmanager
def facts_lock(folder: Path, *, shared: bool, blocking: bool = True):
    """``folder/.lock``: held exclusive by appends, compaction and peer writes.

    Product paths replacing a fact file hold it exclusive across bumping the
    generation token and ``os.replace``. Checkpoint readers hold it shared
    while they read a file's token and the bytes they pair with it, so the two
    never disagree. With ``blocking=False`` a held lock raises
    :class:`LockContended` instead of waiting, so a tick-thread reader can
    defer its read to the next tick behind a writer.
    """
    from .start_deadline import flock

    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / ".lock", "a+") as handle:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(handle.fileno(), mode | fcntl.LOCK_NB)
        except BlockingIOError:
            if not blocking:
                # Deferred, not waited on: the caller keeps its prior view and
                # tries again later. ON_CONTENDED is the wait hook, not called.
                raise LockContended(folder) from None
            if ON_CONTENDED is not None:
                ON_CONTENDED(folder / ".lock")
            flock(handle.fileno(), mode)
        try:
            yield handle
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@counted("append")
def append(home: Home, fact: Fact) -> Fact:
    """Append ``fact``. Same id + same content is a no-op; different content raises.

    The one write path: a fact of a closed resource the registry does not
    declare is refused here, before anything touches the folder. Router
    renewals are replaceable state: an obsolete renewal returns the current
    persisted heartbeat rather than inventing a historical commit.
    """
    admit(fact)
    from .ledger_spool import commit
    return commit(home, fact)


#: ``try_append`` result: a live writer lane durably took the request and
#: commits it when the folder lock frees; the row is not stored yet.
QUEUED = object()


def try_append(home: Home, fact: Fact):
    """Append without waiting on another holder.

    Returns the stored :class:`Fact` when committed now; :data:`QUEUED` when a
    live writer lane durably took the request; raises :class:`LockContended`
    when the folder lock is held and nothing was written, for the caller to
    retry on a later pass. Never waits and never calls ``ON_CONTENDED``.
    """
    admit(fact)
    from .ledger_spool import try_commit
    return try_commit(home, fact)


def _append_direct(home: Home, fact: Fact, *, blocking: bool = True) -> Fact:
    """Offline and single-writer commit; never decode while holding facts/.lock.

    With ``blocking=False`` a held folder lock raises :class:`LockContended`
    without touching anything."""
    result = _append_batch(home, [fact], blocking=blocking)[0]
    if isinstance(result, LedgerConflict):
        raise result
    return result


def _index_current(index, directory):
    """Metadata-only validation against a legacy writer that bypasses the spool."""
    try:
        stamps = _directory_stamps(directory)
    except OSError:
        return False
    return (stamps.keys() == index.names.keys() and
            all(index.stamps[index.names[name]][0] == stamp
                for name, stamp in stamps.items()))


def _append_batch(home: Home, facts: list[Fact], *, blocking: bool = True) -> list[Fact | LedgerConflict]:
    """Commit a bounded batch, syncing each touched fact file once.

    Refresh before locking, then validate file metadata under the lock. A
    legacy append racing that refresh causes a retry outside the lock. No
    receipt may be published until every file has reached durable storage.
    After an I/O failure the index is discarded; replay deduplicates any
    complete rows that reached disk before the failure. With
    ``blocking=False`` neither the process-local writer mutex nor a held
    folder lock is waited on: either raises :class:`LockContended` before
    any write, leaving the batch for the caller to retry.
    """
    from .start_deadline import locked

    if blocking:
        with locked(_writer_lock):
            return _append_batch_locked(home, facts, blocking=True)
    if not _writer_lock.acquire(blocking=False):
        # A same-process append is waiting on the folder lock while holding
        # the mutex; do not wait behind it.
        raise LockContended(home.facts_dir())
    try:
        return _append_batch_locked(home, facts, blocking=blocking)
    finally:
        _writer_lock.release()


@counted("duplicate_read")
def _stored_fact(index, fact: Fact, entry: bytes) -> Fact:
    """Read the indexed row while the writer holds the validated folder lock."""
    path = index.files[int.from_bytes(entry[16:20], "little")]
    offset = int.from_bytes(entry[20:], "little")
    with path.open("rb") as handle:
        handle.seek(offset)
        line = handle.readline()
        row = _fact_row(line[:-1]) if line.endswith(b"\n") else None
    if row is not None:
        row = renamed(row)
    if row is None or row.get("id") != fact.id:
        raise LedgerConflict(f"stored fact not found for duplicate id: {fact.id}")
    return Fact.from_row(row)


def _append_batch_locked(home, facts, *, blocking=True):
    from .start_deadline import flock, remaining

    facts = [Fact.from_row(renamed(fact.row())) if fact.kind in {"lease", "released"} else fact
             for fact in facts]
    for fact in facts:
        admit(fact)
    directory = home.facts_dir()
    while True:
        remaining()
        index = _writer_index(directory)
        from . import renewals
        renewal_path = directory / renewals.NAME
        try:
            renewal_stamp = renewal_path.stat()
        except FileNotFoundError:
            renewal_stamp = None
        renewal = renewals.read(renewal_path)
        with open(directory / ".lock", "a+") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if not blocking:
                    # Deferred, not waited on: nothing was admitted, no wait
                    # hook is called, and the caller retries on its next pass.
                    raise LockContended(directory) from None
                if ON_CONTENDED is not None:
                    ON_CONTENDED(directory / ".lock")
                flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                try:
                    current_renewal_stamp = renewal_path.stat()
                except FileNotFoundError:
                    current_renewal_stamp = None
                if (not _index_current(index, directory) or
                        current_renewal_stamp != renewal_stamp):
                    # A legacy writer may bypass the journal entirely. Retry
                    # with a whole refresh, outside the exclusive lock.
                    index.journal.key = None
                    continue
                results, rows, staged = [], defaultdict(list), {}
                if renewal is not None:
                    staged[renewal.id] = renewal
                clocks = dict(index.clocks)
                if renewal is not None and renewal.hlc:
                    clocks[renewal.hlc[2]] = max(clocks.get(renewal.hlc[2], (-1, -1)),
                                                  renewal.hlc[:2])
                next_renewal = renewal
                sync_renewal = False
                for fact in facts:
                    old = staged.get(fact.id, index.existing.get(fact.id))
                    if old is not None:
                        if isinstance(old, Fact):
                            same = _content(old) == _content(fact)
                            existing_fact = old
                        else:
                            same = old[:16] == _content_key(fact)
                            existing_fact = _stored_fact(index, fact, old) if same else None
                        results.append(existing_fact if same else LedgerConflict(
                            f"conflicting fact id: {fact.id}"))
                        if same and renewal is not None and existing_fact.id == renewal.id:
                            sync_renewal = True
                        if same and existing_fact.id not in staged:
                            # Recovery after a failed fsync must reaffirm the
                            # complete row's durability before acknowledging it.
                            rows[directory / fact_filename(existing_fact)]
                        continue
                    install = home.install_id()
                    ms = int(time.time() * 1000)
                    best_ms, counter = clocks.get(install, (-1, -1))
                    hlc = fact.hlc or ((ms, 0, install) if ms > best_ms else
                                       (best_ms, counter + 1, install))
                    stored = Fact(kind=fact.kind, by=fact.by, data=_freeze(fact.data),
                                  at=fact.at, id=fact.id, v=fact.v, hlc=hlc, after=fact.after)
                    if renewals.replaceable(stored):
                        if renewals.newer(stored, next_renewal):
                            next_renewal = stored
                        else:
                            results.append(next_renewal)
                            continue
                    else:
                        path = directory / fact_filename(stored)
                        rows[path].append(json.dumps(stored.row(), sort_keys=True,
                                                     separators=(",", ":")) + "\n")
                    clocks[hlc[2]] = max(clocks.get(hlc[2], (-1, -1)), hlc[:2])
                    staged[stored.id] = stored
                    results.append(stored)
                try:
                    if next_renewal != renewal or sync_renewal:
                        from .home import atomic_write
                        atomic_write(renewal_path, json.dumps(next_renewal.row()) + "\n",
                                     sync_directory=True)
                        mark_changed(directory.parent, renewal_path)
                    for path, lines in rows.items():
                        _heal_tail(path)
                        with path.open("a") as handle:
                            handle.writelines(lines)
                            handle.flush()
                            os.fsync(handle.fileno())
                    if rows:
                        # A first append must also persist its directory entry.
                        fd = os.open(directory, os.O_RDONLY)
                        try:
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                        for path in rows:
                            mark_changed(directory.parent, path)
                except BaseException:
                    _writer_indexes.pop(directory.resolve(), None)
                    raise
                return results
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def inject_letter(root: Path | str, *, to: str, body: str,
                  sender: str = "p-test", re: str | None = None) -> str:
    """A test or a person writes one letter. The sender is ``p-<name>``."""
    if not sender.startswith("p-"):
        raise ValueError(f"injected sender must be p-<name>, got {sender!r}")
    home = Home(root)
    thread = thread_of(to)
    if not home.thread_exists(thread):
        raise FileNotFoundError(
            f"no thread {thread} ({home.thread_dir(thread) / 'README.md'})")
    letter_id = f"{sender}/{mint(5)}"
    data: dict = {"id": letter_id, "to": to, "body": body, "from": sender}
    if re:
        data["re"] = re
    append(home, Fact(kind="letter", by=f"person:{sender}", data=data, id=letter_id))
    return letter_id
