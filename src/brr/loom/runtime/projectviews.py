"""Resumable checkpoint state for the core projections reads share.

The full folds over the ledger stay the oracle: ``fold(facts).holder`` and
``fold(facts).writers``, ``owners.unanswered_letters`` and
``receipts.receipts``. This module keeps the small derived state those folds
produce (who holds each thread, who wrote to it, which person letters are
unanswered, the pull-request receipts) so a checkpoint can carry it and a
later reader folds only the tail past the checkpoint. Nothing here keeps the
fold's accepted-fact list: the state is what the readers use.

A tail shape that cannot be resumed exactly raises :class:`Fallback` and the
caller reads the full ledger.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import threading

from brr.daemon2.facts import Fact

from .ledger import strand_of
from .project import is_notice, lease_accepted
from .receipts import Receipt

VERSION = 1
RELEVANT = frozenset((
    "router", "lease", "released", "letter", "note", "speech.part", "speech",
    "source", "pr.opened", "pr.merged", "loom.started",
    "attempt.ended", "port.drained", "letter.disposed", "letter.due", "attention",
    "router.renewed", "wish", "wish.read", "wish.result", "wish.verdict", "wish.left",
    "wish.need", "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened",
    "wish.same", "ask.deferred", "ask.presentation", "body.moved", "body.parked",
    "body.pending", "body.started", "body.stopped", "body.exited", "body.leaving",
    "body.stayed", "body.credits", "body.unidentified", "reincarnate", "molt",
    "letter.routed", "thread.closed",
))
_DISPOSITION_KINDS = frozenset((
    "attempt.ended", "port.drained", "letter.disposed", "letter.due", "speech", "speech.part",
))


class Fallback(Exception):
    """This tail cannot be resumed exactly; replay the full fold."""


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


def _person(value):
    raw = str(value or "")
    if raw.startswith(("person:", "p-")):
        return "person:" + raw.removeprefix("person:").removeprefix("p-")
    return None


def _author(data: dict, by: str):
    return _person(data.get("from")) or _person(by)


class ProjectionState:
    """Incremental state behind the holders, unanswered letters and receipts reads."""

    def __init__(self):
        self.lock = threading.RLock()
        self.count = 0
        self.digest = hashlib.sha256()
        # The Reducer's lease/bookkeeping: the newest router gen, the live
        # (strand -> gen) set and each thread's holder (strand, gen).
        self.newest_router = None
        self.live: dict[str, int] = {}
        self.holders: dict[str, tuple[str, int]] = {}
        self.writers: dict[str, str] = {}
        # Unanswered person letters: the accepted ask letters by author, the
        # source channels, the accepted replies and their receipts, and the
        # hand notes / silent triages that answer a person without a reply.
        self.asks: dict[str, str] = {}
        self.sources: dict[str, str] = {}
        self.channels: dict[str, str] = {}
        self.replies: dict[str, list] = {}
        self.parts_ok: set[tuple[str, str]] = set()
        self.note_authors: dict[str, set[str]] = {}
        self.silent: set[str] = set()
        self.channels_dirty = False
        self._unanswered = None
        # Pull-request receipts: keys in first-claim order, their opened and
        # merged rows, and the latest loom.started per install.
        self.prs: dict[tuple, list] = {}
        self.starts: dict[str, dict] = {}

    # ------------------------------------------------------------------ inputs
    def ingest(self, rows):
        with self.lock:
            for fact in rows:
                if fact.kind not in RELEVANT:
                    continue
                self.count += 1
                if not isinstance(self.digest, _Digest):
                    self.digest.update(encoded(fact))
                self._apply(fact)
            return self

    read = ingest

    def _apply(self, fact: Fact) -> None:
        kind, by, data = fact.kind, fact.by, fact.data
        if kind == "router":
            try:
                gen = int(data["gen"])
            except (KeyError, TypeError, ValueError):
                return
            if self.newest_router is None or gen > self.newest_router:
                self.newest_router = gen
            return
        if kind == "lease":
            if not lease_accepted(self.newest_router, fact):
                return
            strand, gen = str(data["strand"]), int(data["gen"])
            thread = str(data["thread"])
            previous = self.holders.get(thread)
            if previous is not None and previous != (strand, gen):
                old_strand, old_gen = previous
                if self.live.get(old_strand) == old_gen:
                    self.live.pop(old_strand, None)
            self.holders[thread] = (strand, gen)
            self.live[strand] = gen
            self.writers[strand] = thread
            return
        if kind == "released":
            strand, gen = str(data["strand"]), int(data["gen"])
            thread = str(data["thread"])
            if self.holders.get(thread) == (strand, gen):
                self.holders.pop(thread, None)
                if self.live.get(strand) == gen:
                    self.live.pop(strand, None)
            return
        if kind == "source":
            channel = data.get("channel")
            if channel:
                self.sources[str(fact.id)] = str(channel)
                self.channels_dirty = True
                self._unanswered = None
            return
        if kind in ("pr.opened", "pr.merged"):
            key = (str(data.get("thread")), str(data.get("repo")), data.get("number"))
            row = self.prs.get(key)
            if row is None:
                row = self.prs[key] = [key, None, None]
            if kind == "pr.opened":
                row[1] = {k: data.get(k) for k in ("url", "head")}
            else:
                row[2] = {k: data.get(k) for k in ("url", "head", "merge_commit")}
            return
        if kind == "loom.started":
            install = data.get("install")
            if install is not None:
                self.starts[str(install)] = {
                    "commit": data.get("commit"),
                    "loaded": list(data.get("loaded") or ()),
                    "merges": dict(data.get("merges") or {}),
                }
            return
        if kind == "note":
            if by.startswith("person:"):
                person = _person(by)
                re_ = data.get("re")
                if person and isinstance(re_, str) and re_:
                    self.note_authors.setdefault(re_, set()).add(person)
                    self._unanswered = None
                return
            if by.startswith(("loom:", "person:")):
                return
            if by.startswith("strand:") and str(data.get("triage") or "").startswith("silent "):
                re_ = data.get("re")
                if isinstance(re_, str) and re_:
                    self.silent.add(re_)
                    self._unanswered = None
            return
        if kind in ("letter", "letter.disposed", "speech.part"):
            if kind == "letter":
                # reply_channels reads every letter row, accepted or not.
                ident = str(data.get("id") or fact.id)
                cites = data.get("cites")
                if cites is not None and str(cites) in self.sources:
                    channel = self.sources[str(cites)]
                    if self.channels.get(ident) != channel:
                        self.channels[ident] = channel
                        self._unanswered = None
                if by.startswith("strand:") and str(data.get("triage") or "").startswith("silent "):
                    re_ = data.get("re")
                    if isinstance(re_, str) and re_:
                        self.silent.add(re_)
                        self._unanswered = None
            accepted = self._accepted(fact)
            if not accepted:
                return
            if kind == "speech.part":
                key, channel, receipt = data.get("key"), data.get("channel"), data.get("receipt")
                if (key is not None and channel is not None and isinstance(receipt, dict)
                        and receipt.get("message_id") is not None
                        and str(key) in self.replies):
                    pair = (str(key), str(channel))
                    if pair not in self.parts_ok:
                        self.parts_ok.add(pair)
                        self._unanswered = None
                dispositions = data.get("dispositions")
            else:
                dispositions = data.get("dispositions")
            if kind == "letter":
                self._letter_ident(fact)
            for item in dispositions or ():
                successor = item.get("successor") if isinstance(item, dict) else None
                if isinstance(successor, dict):
                    self._letter_ident(Fact(kind="letter", by=by, id=str(successor.get("id")),
                                            data=successor, at=fact.at, hlc=fact.hlc, after=(fact.id,)))
            return
        if kind in _DISPOSITION_KINDS and by.startswith("loom:"):
            for item in data.get("dispositions") or ():
                successor = item.get("successor") if isinstance(item, dict) else None
                if isinstance(successor, dict):
                    self._letter_ident(Fact(kind="letter", by=by, id=str(successor.get("id")),
                                            data=successor, at=fact.at, hlc=fact.hlc, after=(fact.id,)))
        return

    def _accepted(self, fact: Fact) -> bool:
        kind, by, data = fact.kind, fact.by, fact.data
        if kind in _DISPOSITION_KINDS and by.startswith("loom:"):
            return True
        if kind == "attention":
            return True
        if kind == "letter" and "gen" not in data:
            sender = str(data.get("from") or "")
            ingress = by.startswith("loom:") and str(data.get("cites") or "").startswith("source:")
            return by.startswith("person:") or sender.startswith("p-") or ingress or is_notice(fact)
        strand = strand_of(fact)
        if strand is None or data.get("gen") is None:
            return False
        try:
            gen = int(data["gen"])
        except (TypeError, ValueError):
            return False
        return self.live.get(strand) == gen

    def _letter_ident(self, fact: Fact) -> None:
        data, by = fact.data, fact.by
        author = _author(data, by)
        if author is not None:
            fid = str(fact.id)
            if self.asks.get(fid) != author:
                self.asks[fid] = author
                self._unanswered = None
        re_ = data.get("re")
        if isinstance(re_, str) and re_ and not is_notice(fact):
            if re_ in self.asks and data.get("to") == self.channels.get(re_):
                rid = str(fact.id)
                wanted = [re_, data.get("to")]
                if self.replies.get(rid) != wanted:
                    self.replies[rid] = wanted
                    self._unanswered = None

    # ------------------------------------------------------------------ reads
    def holder(self) -> dict[str, tuple[str, int]]:
        with self.lock:
            return dict(self.holders)

    def unanswered_ids(self) -> set[str]:
        with self.lock:
            if self._unanswered is None:
                answered = set()
                for ident, author in self.asks.items():
                    if author in self.note_authors.get(ident, ()) or ident in self.silent:
                        answered.add(ident)
                for rid, (re_, to) in self.replies.items():
                    if (re_ in self.asks and re_ not in answered
                            and to == self.channels.get(re_) and (rid, to) in self.parts_ok):
                        answered.add(re_)
                self._unanswered = {ident: author for ident, author in self.asks.items()
                                    if ident not in answered}
            return set(self._unanswered)

    def receipts(self, install: str) -> dict[str, list[Receipt]]:
        with self.lock:
            start = self.starts.get(str(install))
            held = set(start.get("loaded") or ()) if start and start.get("commit") else None
            found_merges = (start.get("merges") or {}) if held is not None else {}
            found: dict[str, list[Receipt]] = {}
            for key, opened, merged in self.prs.values():
                thread, repo, number = key
                was, done = opened or {}, merged
                commit = (done or {}).get("merge_commit") or found_merges.get(f"{repo}#{number}")
                found.setdefault(thread, []).append(Receipt(
                    thread, repo, number, str((was or {}).get("url") or ""),
                    str((done or was or {}).get("head") or ""), commit,
                    None if held is None or not commit else f"{repo}#{number}" in held))
            return found

    # ------------------------------------------------------------- persistence
    def to_data(self) -> dict:
        with self.lock:
            self.unanswered_ids()
            values = sorted(set(self.sources.values()) | set(self.channels.values()))
            number = {value: i for i, value in enumerate(values)}
            return {
                "version": VERSION,
                "newest_router": self.newest_router,
                "live": {str(k): int(v) for k, v in self.live.items()},
                "holders": {str(k): [str(v[0]), int(v[1])] for k, v in self.holders.items()},
                "asks": dict(self.asks),
                "chan_values": values,
                "sources": {str(k): number[v] for k, v in self.sources.items()},
                "channels": {str(k): number[v] for k, v in self.channels.items()},
                "replies": {k: list(v) for k, v in self.replies.items()},
                "parts_ok": sorted([list(pair) for pair in self.parts_ok]),
                "note_authors": {k: sorted(v) for k, v in self.note_authors.items()},
                "silent": sorted(self.silent),
                "prs": [[row[0][0], row[0][1], row[0][2], row[1], row[2]]
                        for row in self.prs.values()],
                "starts": deepcopy(self.starts),
            }

    @classmethod
    def from_data(cls, data: dict, *, count: int = 0, digest: str | None = None) -> "ProjectionState":
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise Fallback("unknown projections checkpoint version")
        required = ("newest_router", "live", "holders", "asks", "chan_values", "sources",
                    "channels", "replies", "parts_ok", "note_authors", "silent", "prs", "starts")
        if any(key not in data for key in required):
            raise Fallback("incomplete projections checkpoint")
        self = cls()
        self.count = int(count)
        if digest is not None:
            self.digest = _Digest(digest)
        try:
            self.newest_router = None if data["newest_router"] is None else int(data["newest_router"])
            self.live = {str(k): int(v) for k, v in data["live"].items()}
            self.holders = {str(k): (str(v[0]), int(v[1])) for k, v in data["holders"].items()}
            self.asks = {str(k): str(v) for k, v in data["asks"].items()}
            values = [str(v) for v in data["chan_values"]]
            self.sources = {str(k): values[int(v)] for k, v in data["sources"].items()}
            self.channels = {str(k): values[int(v)] for k, v in data["channels"].items()}
            self.replies = {str(k): [str(v[0]), None if v[1] is None else str(v[1])]
                            for k, v in data["replies"].items()}
            self.parts_ok = {(str(a), str(b)) for a, b in data["parts_ok"]}
            self.note_authors = {str(k): {str(x) for x in v} for k, v in data["note_authors"].items()}
            self.silent = {str(x) for x in data["silent"]}
            self.prs = {}
            for thread, repo, number, opened, merged in data["prs"]:
                self.prs[(str(thread), str(repo), number)] = [
                    (str(thread), str(repo), number), opened, merged]
            self.starts = deepcopy(data["starts"])
        except Exception as exc:
            raise Fallback(f"malformed projections checkpoint: {type(exc).__name__}: {exc}") from exc
        return self

    def digest_text(self) -> str:
        return self.digest.hexdigest()
