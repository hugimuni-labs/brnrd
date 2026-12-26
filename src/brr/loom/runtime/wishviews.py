"""Resumable checkpoint state for the wishes projection.

A full ``wishes()`` fold over the whole ledger is the oracle. This module keeps
the state that fold carries in a form a checkpoint can write and a later
reader can resume from by folding only the facts after the checkpoint. The
checkpoint is still a hint: any fact shape that cannot be resumed exactly
raises :class:`Fallback`, and the caller replays from row zero.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, fields
import hashlib
import threading
from datetime import datetime

from brr.daemon2.facts import Fact

from .factcodec import encoded
from .wishes import RELAYS, Say, Wish, _person, boot_install, delivery_id, fold_ask, read_says

VERSION = 3
TRIMMED_VERSION = 4
SEEN_LIMIT = 16384
RELEVANT = frozenset((
    "wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need",
    "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened", "wish.same",
    "ask.deferred", "ask.presentation", "letter", "lease", "router", "loom.started",
))
_HANDLED = frozenset((
    "wish", "wish.read", "wish.result", "wish.verdict", "wish.left", "wish.need",
    "wish.top", "wish.pick", "wish.goal", "wish.judged", "wish.reopened", "wish.same",
    "ask.deferred", "ask.presentation",
))


class Fallback(Exception):
    """This tail cannot be resumed exactly; replay the full fold."""


class _Digest:
    """Stand-in digest after a seek restore: prefix bytes are not rehashed."""

    def __init__(self, text: str):
        self.text = str(text)

    def update(self, _data):
        pass

    def hexdigest(self):
        return self.text


def _letter_meta(fact: Fact):
    """(exists, at, person, strand-name-or-empty)"""
    strand = fact.by[7:] if fact.by.startswith("strand:") else ""
    return [True, fact.at, _person(fact), strand]


class WishState:
    """Incremental state behind ``wishes()``; see module docstring."""

    def __init__(self):
        self.lock = threading.RLock()
        self.offset = 0
        self.count = 0
        self.digest = hashlib.sha256()
        self.found: dict[str, Wish] = {}
        self.writers: dict[str, str] = {}
        self.newest_router = None
        self.router_install: str | None = None
        self.senders: dict[str, str] = {}
        self.gens: dict[str, int] = {}
        self.start: dict | None = None
        self.starts: dict[str, dict] = {}
        self.named: dict[str, str] = {}
        self.closed: dict[str, str] = {}
        # Per ask: [[place, canonical_letter_id], ...] sorted by place.
        self.cands: dict[str, list[list]] = {}
        # canonical_letter_id -> [at, person, strand-name, re]
        self.cand_meta: dict[str, list] = {}
        # Every letter's links (small set: links are rare) and its reverse.
        self.letter_links: dict[str, list[str]] = {}
        self.link_to_letters: dict[str, list[str]] = {}
        # Temporary full indexes for the first pass over history.
        self.capture = True
        self._seen: dict[str, list] = {}
        self._seen_trimmed = False
        # Letters a wish cited on a trimmed checkpoint before they folded:
        # resolved when the letter folds later in the same batch.
        self._pending_refs: set[str] = set()
        # Every letter this ledger holds, by its id: ``letters(cid)`` is the fact or None
        # (``RouterState.letter``). With it a miss in the bounded index is settled at once.
        self.letters = None
        self._seen_re: dict[str, str] = {}
        self._places: dict[str, int] = {}
        self.replies_to: dict[str, list[str]] = {}
        self._add_to: list[str] = []
        self.place_counter = 0
        # Metadata of letters referenced by wish says/stamps, plus recent tail
        # letters so a stamp written just after a checkpoint still resolves.
        self.speak: dict[str, list] = {}
        self.recent: dict[str, list] = {}
        self.review: set[str] = set()
        self.verdict_refs: set[str] = set()
        self.valid_refs: set[str] = set()
        # Creation order of wishes (the running relevant-fact count of each
        # first ``wish`` fact): the fold's insertion order, carried in a v3
        # checkpoint's index so compact readers reproduce the oracle's order.
        self.order: dict[str, int] = {}
        # Derived-state undo bookkeeping.
        self._scoped: dict[str, dict] = {}
        self._cross_backups: dict[tuple[str, int], dict] = {}
        self._auto: set[str] = set()

    # ---------------------------------------------------------------- inputs
    def ingest(self, rows):
        """Fold ``rows`` in canonical order into the state."""
        with self.lock:
            self._prepare_raw()
            self._pending_refs.clear()
            for fact in rows:
                if fact.kind not in RELEVANT:
                    continue
                self.count += 1
                self.digest.update(encoded(fact))
                self._apply(fact)
            if self._pending_refs:
                # A cited letter that did not fold in this batch may be
                # historical, outside the bounded checkpoint: replay decides.
                self._pending_refs.clear()
                raise Fallback("wish cites a letter outside the checkpoint")
            return self

    def _apply(self, fact: Fact):
        d, kind = fact.data, fact.kind
        if kind == "letter":
            self._letter(fact)
            return
        if kind == "lease":
            strand, thread = str(d["strand"]), str(d["thread"])
            self.writers[strand] = thread
            try:
                gen = int(d["gen"])
                if gen > self.gens.get(strand, 0):
                    self.gens[strand] = gen
            except (KeyError, TypeError, ValueError):
                pass
            from .project import lease_accepted
            if lease_accepted(self.newest_router, fact):
                self.senders[strand] = thread
            return
        if kind == "router":
            try:
                gen = int(d["gen"])
            except (KeyError, TypeError, ValueError):
                return
            if self.newest_router is None or gen > self.newest_router:
                self.newest_router = gen
                self.router_install = boot_install(fact)
            return
        if kind == "loom.started":
            self.start = deepcopy(d)
            if install := boot_install(fact):
                self.starts[install] = self.start
            return
        if kind not in _HANDLED:
            raise Fallback(f"unhandled wish input: {kind}")
        ident = d["wish"]
        if kind == "wish":
            self._wish(fact)
            return
        if ident not in self.found:
            return
        wish = self.found[ident]
        if kind == "ask.presentation":
            wish.ask_type = d["ask_type"]
            wish.steps = d["steps"]
            wish.rec = d["rec"]
            wish.presentation = fact.id
            return
        if kind == "wish.same":
            wish.same = [str(w) for w in d.get("candidates") or () if w != ident]
            return
        if kind == "wish.need":
            from .needs import fold
            fold(wish, fact)
            return
        if kind == "ask.deferred":
            at = datetime.fromisoformat(fact.at).timestamp()
            if not wish.deferred(at):
                wish.deferred_until = at + d["seconds"]
            return
        if kind == "wish.reopened":
            if (wish.verdict or {}).get("id") != d["close"]:
                return
            wish.verdict = None
            wish.reopened_at = fact.at
            wish.at = fact.at
            return
        if kind == "wish.read":
            wish.reading = d["reading"]
            wish.reads.append(dict(d, at=fact.at, writer=fact.by))
            wish.at = fact.at
            return
        if kind == "wish.result":
            wish.results.append(dict(d, at=fact.at, writer=fact.by, delivery_id=fact.id))
            wish.at = fact.at
            return
        if kind == "wish.top":
            wish.tops.append({"at": fact.at, "ref": d.get("ref"), "by": fact.by})
            return
        if kind == "wish.pick":
            wish.pick = {"at": fact.at, "why": d.get("why", ""), "by": fact.by}
            return
        if kind == "wish.goal":
            wish.goal = str(d.get("goal") or "")
            if d.get("expect") and wish.goal:
                wish.attempts.append({"id": fact.id, "goal": wish.goal, "at": fact.at, "writer": fact.by,
                                      **{k: str(d.get(k) or "") for k in ("because", "expect", "by", "cost")},
                                      "judged": None})
            return
        if kind == "wish.judged":
            for attempt in wish.attempts:
                if attempt["id"] == d.get("of"):
                    attempt["judged"] = dict(d, at=fact.at, writer=fact.by)
            return
        if kind == "wish.left":
            steps = wish.left["steps"] if d.get("same") and wish.left else list(d.get("steps") or ())
            wish.lefts.append({"steps": steps, "at": fact.at, "by": fact.by, "gen": d.get("gen")})
            return
        if kind == "wish.verdict":
            wish.verdict = dict(d, at=fact.at, writer=fact.by, id=fact.id)
            if d.get("as") == "answered" and isinstance(d.get("ref"), str) and d["ref"]:
                self._note_ref(d["ref"])
            wish.at = fact.at
            return
        raise Fallback(f"unhandled wish fact: {kind}")

    def _note_ref(self, ref: str):
        if ref not in self.verdict_refs:
            self.verdict_refs.add(ref)
        if self._known_letter(ref):
            self.valid_refs.add(ref)
        # An unseen ref is a letter still ahead in the tail (or absent from the
        # ledger altogether, as capture folds it): the later letter fact adds it.

    def _known_letter(self, cid: str) -> bool:
        if cid in self._seen:
            return True
        if cid in self.recent or cid in self.cand_meta or cid in self.letter_links:
            return True
        if cid in self.closed.values():
            return True
        if cid in self.speak and self.speak[cid][0]:
            return True
        if cid in self.valid_refs:
            return True
        if self._seen_trimmed:
            if self.letters is not None:
                return self.letters(cid) is not None
            raise Fallback("wish verdict requires a letter outside the checkpoint")
        return False

    def _wish(self, fact: Fact):
        d = fact.data
        ident = d["wish"]
        known = ident in self.found
        if not known:
            self.order[ident] = self.count
        wish = self.found.setdefault(ident, Wish(ident, born=fact.at))
        says = read_says(d.get("says"))
        if fact.id != ident:
            wish.stamps.append({"at": fact.at, "by": fact.by,
                                "letters": [say.letter for say in says]})
        for say in says:
            if say not in wish.says:
                wish.says.append(say)
        if not wish.lines or wish.lines[-1]["line"] != d["line"]:
            wish.lines.append({"at": fact.at, "line": d["line"],
                               "letters": [say.letter for say in says]})
        old_sender = wish.sender
        wish.sender, wish.line, wish.thread = d["from"], d["line"], d["thread"]
        wish.parent = d.get("parent") or wish.parent
        wish.rec = d.get("rec") or wish.rec
        if d.get("ask_type"):
            wish.ask_type = d["ask_type"]
            wish.steps = d["steps"]
            wish.presentation = fact.id
        kind = d.get("kind")
        wish.kind = ("molt" if kind == "reincarnate" else kind) or wish.kind
        wish.answered_by = d.get("answered_by") or wish.answered_by
        if d.get("choices"):
            wish.choices = [str(c) for c in d["choices"]]
        fold_ask(wish, d)
        wish.verdict = None
        for say in says:
            self._reference_letter(say.letter)
        if wish.sender == "resident" and ident not in self.cands:
            if known and old_sender != "resident" and not self.capture:
                raise Fallback("wish became resident after the checkpoint")
            self._new_ask(ident)
        wish.at = fact.at

    def _reference_letter(self, cid: str):
        if self.capture:
            meta = self._seen.get(cid)
            self.speak.setdefault(cid, list(meta) if meta is not None else [False, "", False, ""])
            return
        if cid in self.speak:
            return
        meta = self.recent.get(cid)
        if meta is None:
            meta = self._seen.get(cid)
        # A miss in a bounded checkpoint is either a historical letter or a
        # forward reference (a wish is often written a moment before its letter,
        # and a read can land between the two). The whole ledger's letters tell
        # which: a letter in none of them is not written yet, the state a full
        # replay has here too, and ``_letter`` fills it in when it folds. Without
        # them, hold it as pending: ingest falls back unless this batch has it.
        if meta is None and self._seen_trimmed:
            if self.letters is None:
                self._pending_refs.add(cid)
            elif (letter := self.letters(cid)) is not None:
                meta = _letter_meta(letter)
        self.speak[cid] = list(meta) if meta is not None else [False, "", False, ""]

    def _candidate_meta(self, cid: str):
        cached = self.cand_meta.get(cid)
        if cached is not None:
            return cached
        meta = self._seen.get(cid)
        if meta is None or not (meta[2] or meta[3]):
            return None
        value = [meta[1], meta[2], meta[3], self._seen_re.get(cid, "")]
        self.cand_meta[cid] = value
        return value

    def _new_ask(self, ident: str):
        entries = []
        if self.capture:
            cids = list(self.replies_to.get(ident, ()))
            linkers = list(self.link_to_letters.get(ident, ()))
            cids.extend(linkers)
            for lcid in linkers:
                cids.extend(self.replies_to.get(lcid, ()))
            for cid in cids:
                if self._candidate_meta(cid) is None:
                    continue
                entries.append([self._places.get(cid, 0), cid])
            entries = self._dedupe(entries)
        self.cands[ident] = entries

    @staticmethod
    def _dedupe(entries):
        seen, out = set(), []
        for place, cid in sorted(entries, key=lambda row: row[0]):
            if cid not in seen:
                seen.add(cid)
                out.append([place, cid])
        return out

    def _letter(self, fact: Fact):
        d = fact.data
        cid = str(d.get("id", fact.id))
        if cid not in self._places:
            self._places[cid] = self.place_counter
            self.place_counter += 1
        place = self._places[cid]
        meta = _letter_meta(fact)
        re_ = str(d.get("re") or "")
        links = [str(link) for link in d.get("links") or ()]
        if self.capture:
            self._seen[cid] = meta
            self._seen_re[cid] = re_
        else:
            self._seen[cid] = list(meta)
            if len(self._seen) > SEEN_LIMIT:
                self._seen.pop(next(iter(self._seen)))
                self._seen_trimmed = True
        if cid in self.speak:
            self.speak[cid] = list(meta)
        self._pending_refs.discard(cid)
        if not self.capture:
            self.recent[cid] = list(meta)
            if len(self.recent) > 500:
                first = next(iter(self.recent))
                if first != cid:
                    self.recent.pop(first, None)
        if d.get("review_asks"):
            self.review.add(cid)
        if links:
            self.letter_links[cid] = links
            for link in links:
                self.link_to_letters.setdefault(link, []).append(cid)
        if self.capture and re_:
            self.replies_to.setdefault(re_, []).append(cid)
        if d.get("closes_ask") and fact.by.startswith("loom:"):
            self.closed[str(d["closes_ask"])] = cid
        if _person(fact) and d.get("wish"):
            wid = str(d["wish"])
            self.named[wid] = max(self.named.get(wid, ""), fact.at)
        if cid in self.verdict_refs:
            self.valid_refs.add(cid)
        self._letter_candidates(cid, place, meta, re_, links)

    def _letter_candidates(self, cid, place, meta, re_, links):
        if not (meta[2] or meta[3]):
            return
        asks = set()
        if re_ in self.cands:
            asks.add(re_)
        for link in links:
            if link in self.cands:
                asks.add(link)
        if re_ in self.letter_links:
            for link in self.letter_links[re_]:
                if link in self.cands:
                    asks.add(link)
        if not asks:
            return
        if cid not in self.cand_meta:
            self.cand_meta[cid] = [meta[1], meta[2], meta[3], re_]
        for ask in asks:
            current = self.cands[ask]
            if any(row[1] == cid for row in current):
                continue
            current.append([place, cid])
            current.sort(key=lambda row: row[0])

    # ------------------------------------------------------------ finalizing
    def _restore_scoped(self):
        for wid, raw in self._scoped.items():
            wish = self.found.get(wid)
            if wish is not None:
                wish.verdict = deepcopy(raw)
        self._scoped.clear()

    def _undo_cross(self):
        for (wid, n), raw in self._cross_backups.items():
            wish = self.found.get(wid)
            if wish is None:
                continue
            row = wish.needs.get(n)
            if row is not None:
                row.clear()
                row.update(deepcopy(raw))
        self._cross_backups.clear()

    def _undo_auto(self):
        if not self._auto:
            return
        for wish in self.found.values():
            for result in wish.results:
                if result.get("delivery_id") in self._auto:
                    result["delivered"] = False
                    result.pop("held", None)
        self._auto.clear()

    def _prepare_raw(self):
        self._restore_scoped()
        self._undo_cross()
        self._undo_auto()

    def _cross_with_backup(self):
        for wish in self.found.values():
            for row in wish.needs.values():
                of = row.get("of")
                if row["state"] != "met" or not of:
                    continue
                parent = self.found.get(of["wish"])
                target = parent.needs.get(int(of["n"])) if parent else None
                if target is not None and target["state"] in {"open", "proposed"}:
                    key = (parent.id, int(of["n"]))
                    if key not in self._cross_backups:
                        self._cross_backups[key] = deepcopy(target)
                    target.update(state="met", ref=row.get("ref"), via=wish.id,
                                  settled_at=row.get("settled_at"),
                                  **{k: row[k] for k in ("verified", "word") if row.get(k)})

    def _answers(self):
        for wish in self.found.values():
            if wish.sender != "resident":
                continue
            verdict = wish.verdict or {}
            if verdict.get("as") == "answered" and verdict.get("ref") in self.valid_refs:
                wish.answer = verdict["ref"]
                continue
            if wish.id in self.closed or wish.answered_by != "reply":
                wish.answer = self.closed.get(wish.id, "")
                continue
            stamped = []
            for stamp in wish.stamps:
                for ident in stamp["letters"]:
                    meta = self.speak.get(ident)
                    if meta and meta[0] and meta[2]:
                        stamped.append(ident)
                        break
            if stamped:
                wish.answer = stamped[0]
                continue
            answer = ""
            for _place, cid in self.cands.get(wish.id, ()):
                if self._answers_letter(wish, cid):
                    answer = cid
                    break
            wish.answer = answer

    def _answers_letter(self, ask: Wish, cid: str) -> bool:
        meta = self.cand_meta.get(cid)
        if meta is None:
            return False
        at, person, strand, re_ = meta[0], meta[1], meta[2], meta[3]
        if at < ask.born:
            return False
        raised = self.letter_links.get(re_, ())
        replies = re_ == ask.id or ask.id in raised
        if person:
            if ask.id in raised and re_ in self.review:
                return False
            return replies or ask.id in self.letter_links.get(cid, ())
        writer = self.writers.get(strand) if strand else None
        return bool(strand and replies and writer != ask.thread and writer not in RELAYS)

    def _auto_hold(self):
        start = self.starts.get(self.router_install) if self.router_install is not None else self.start
        if not start or not start.get("commit"):
            return
        from .receipts import held_merge
        for wish in self.found.values():
            for result in wish.results:
                if not result.get("delivered"):
                    if (merge := held_merge(result, start)):
                        result.update(delivered=True, held=merge)
                        self._auto.add(result.get("delivery_id"))

    def finalize(self) -> dict[str, Wish]:
        with self.lock:
            self._prepare_raw()
            self._cross_with_backup()
            self._auto_hold()
            self._answers()
            named = self.named
            for wish in self.found.values():
                scope = (wish.verdict or {}).get("delivery_id")
                if scope and scope != delivery_id(wish):
                    self._scoped[wish.id] = deepcopy(wish.verdict)
                    wish.verdict = None
                heard = [named.get(wish.id, ""), wish.reopened_at]
                for stamp in wish.stamps:
                    for ident in stamp["letters"]:
                        meta = self.speak.get(ident)
                        if meta and meta[0] and meta[2]:
                            heard.append(stamp["at"])
                            break
                wish.heard_at = max(heard)
                if wish.sender == "person":
                    wish.said_at = min((self.speak[s.letter][1] for s in wish.says
                                        if s.letter in self.speak and self.speak[s.letter][0]
                                        and self.speak[s.letter][2]), default="")
                def own_say(say):
                    meta = self.speak.get(say.letter)
                    if not meta or not meta[0]:
                        return False
                    return meta[2] if wish.sender == "person" else bool(meta[3])
                asked = wish.sender == "resident" and not wish.says
                wish.origin = ("own" if wish.sender == "self" else
                               "said" if asked or (wish.says and all(map(own_say, wish.says))) else "derived")
            return self.found

    def to_wishes(self) -> dict[str, Wish]:
        return self.finalize()

    # -------------------------------------------------------------- persistence
    def _finish_capture_locked(self):
        """Retire the capture-only indexes exactly once (to_data/snapshot share it).

        Retain a bounded recent letter index. A resumed wish that cites an
        unknown older letter replays the ledger to recover its metadata.
        """
        if self.capture:
            for wish in self.found.values():
                if wish.sender == "resident":
                    self.cands.setdefault(wish.id, [])
            for ref in self.verdict_refs:
                if ref in self._seen:
                    self.valid_refs.add(ref)
            self.capture = False
            self._seen_re = {}
            self._places = {}
            self.replies_to = {}
            self._add_to = []

        if len(self._seen) > SEEN_LIMIT:
            from itertools import islice
            recent = list(islice(reversed(self._seen), SEEN_LIMIT))
            self._seen = {cid: self._seen[cid] for cid in reversed(recent)}
            self._seen_trimmed = True

    def _globals_locked(self) -> dict:
        return {
            'version': TRIMMED_VERSION if self._seen_trimmed else VERSION,
            'writers': dict(self.writers),
            'newest_router': self.newest_router,
            'router_install': self.router_install,
            'starts': deepcopy(self.starts),
            'senders': dict(self.senders),
            'gens': dict(self.gens),
            'start': deepcopy(self.start),
            'named': dict(self.named),
            'closed': dict(self.closed),
            'cands': {wid: [list(row) for row in rows] for wid, rows in self.cands.items()},
            'cand_meta': {cid: list(meta) for cid, meta in self.cand_meta.items()},
            'letter_links': {cid: list(links) for cid, links in self.letter_links.items()},
            'speak': {cid: list(meta) for cid, meta in self.speak.items()},
            'recent': {cid: list(meta) for cid, meta in self.recent.items()},
            'seen': {cid: list(meta) for cid, meta in self._seen.items()},
            'review': sorted(self.review),
            'verdict_refs': sorted(self.verdict_refs),
            'valid_refs': sorted(self.valid_refs),
            'place': self.place_counter,
        }

    def to_data(self) -> dict:
        with self.lock:
            self._prepare_raw()
            self._finish_capture_locked()
            wishes = {wid: asdict(wish) for wid, wish in self.found.items()}
            data = self._globals_locked()
            data['wishes'] = wishes
            return data

    def snapshot(self):
        """The finalized wishes view as indexable state (v3 checkpoints).

        Returns ``(rows, globals)``: ``rows`` maps each wish id to ``(final
        row, undo)`` where ``undo`` (or None) holds the pre-finalize fields
        needed to resume a tail fact over just that wish; ``globals`` is the
        resume state plus the small reverse indexes a tail uses to find the
        wishes it can change. The state itself is left finalized: the next
        ingest, to_data or finalize restores the raw fields first.
        """
        with self.lock:
            self._finish_capture_locked()
            self.finalize()
            names = {f.name for f in fields(Wish)}
            rows = {}
            letter_wishes: dict[str, list[str]] = {}
            cross_met: dict[str, list[str]] = {}
            undelivered: list[str] = []
            for wid, wish in self.found.items():
                row = asdict(wish)
                undo = {}
                if wid in self._scoped:
                    undo['scoped'] = deepcopy(self._scoped[wid])
                cross = {str(n): deepcopy(raw) for (w, n), raw in self._cross_backups.items() if w == wid}
                if cross:
                    undo['cross'] = cross
                auto = [r.get('delivery_id') for r in wish.results if r.get('delivery_id') in self._auto]
                if auto:
                    undo['auto'] = auto
                rows[wid] = (row, undo or None)
                raw_verdict = undo.get('scoped', row.get('verdict'))
                refs = set()
                for stamp in row.get('stamps') or []:
                    refs.update(i for i in stamp.get('letters') or [] if i)
                for say in row.get('says') or []:
                    if say.get('letter'):
                        refs.add(say['letter'])
                if isinstance(raw_verdict, dict) and raw_verdict.get('as') == 'answered' and raw_verdict.get('ref'):
                    refs.add(str(raw_verdict['ref']))
                for ref in refs:
                    letter_wishes.setdefault(ref, []).append(wid)
                auto_ids = set(undo.get('auto') or ())
                for result in row.get('results') or []:
                    if not result.get('delivered') or result.get('delivery_id') in auto_ids:
                        undelivered.append(wid)
                        break
                raw_needs = row.get('needs') or {}
                for n, raw in (undo.get('cross') or {}).items():
                    raw_needs = dict(raw_needs)
                    raw_needs[int(n)] = raw
                for need in raw_needs.values():
                    of = need.get('of') if isinstance(need, dict) else None
                    if isinstance(of, dict) and of.get('wish') and need.get('state') == 'met':
                        cross_met.setdefault(str(of['wish']), []).append(wid)
            writer_sensitive = []
            for wid, (row, _undo) in rows.items():
                if row.get('sender') != 'resident':
                    continue
                for _place, cid in self.cands.get(wid, ()):
                    meta = self.cand_meta.get(cid)
                    if meta and not meta[1] and meta[2]:
                        writer_sensitive.append(wid)
                        break
            data = self._globals_locked()
            data['letter_wishes'] = letter_wishes
            data['cross_met'] = cross_met
            data['undelivered'] = undelivered
            data['writer_sensitive'] = writer_sensitive
            data['order'] = {wid: int(self.order.get(wid, 0)) for wid in rows}
            data['accepted'] = sorted(
                wid for wid, (row, _undo) in rows.items()
                if isinstance(row.get('verdict'), dict) and row['verdict'].get('as') == 'accepted')
            return rows, data

    @classmethod
    def restore_globals(cls, data: dict) -> "WishState":
        """A wishless state carrying the saved globals, to ingest a tail over a subset."""
        if not isinstance(data, dict) or data.get('version') not in (VERSION, TRIMMED_VERSION):
            raise Fallback("unknown wishes checkpoint version")
        required = ('writers', 'newest_router', 'router_install', 'starts', 'senders', 'gens',
                    'named', 'closed', 'cands', 'cand_meta',
                    'letter_links', 'speak', 'recent', 'review', 'verdict_refs',
                    'valid_refs', 'place')
        if any(key not in data for key in required):
            raise Fallback("incomplete wishes checkpoint")
        self = cls()
        self.capture = False
        try:
            self.writers = {str(k): str(v) for k, v in data['writers'].items()}
            self.newest_router = data['newest_router']
            self.router_install = data['router_install']
            self.starts = deepcopy(data['starts'])
            self.senders = {str(k): str(v) for k, v in data['senders'].items()}
            self.gens = {str(k): int(v) for k, v in data['gens'].items()}
            self.start = deepcopy(data['start'])
            self.named = {str(k): str(v) for k, v in data['named'].items()}
            self.closed = {str(k): str(v) for k, v in data['closed'].items()}
            self.cands = {str(k): [[int(e[0]), str(e[1])] for e in v] for k, v in data['cands'].items()}
            self.cand_meta = {str(k): list(v) for k, v in data['cand_meta'].items()}
            self.replies_to = {}
            for cid, meta in self.cand_meta.items():
                if len(meta) > 3 and meta[3]:
                    self.replies_to.setdefault(str(meta[3]), []).append(cid)
            self.letter_links = {str(k): [str(x) for x in v] for k, v in data['letter_links'].items()}
            self.link_to_letters = {}
            for cid, links in self.letter_links.items():
                for link in links:
                    self.link_to_letters.setdefault(link, []).append(cid)
            self.speak = {str(k): list(v) for k, v in data['speak'].items()}
            self.recent = {str(k): list(v) for k, v in data['recent'].items()}
            # Older globals lack it: those still fall back on unseen old letters.
            self._seen = {str(k): list(v) for k, v in (data.get('seen') or {}).items()}
            self._seen_trimmed = data['version'] == TRIMMED_VERSION
            self.review = {str(x) for x in data['review']}
            self.verdict_refs = {str(x) for x in data['verdict_refs']}
            self.valid_refs = {str(x) for x in data['valid_refs']}
            self.place_counter = int(data['place'])
        except Exception as exc:
            raise Fallback(f"malformed wishes checkpoint globals: {type(exc).__name__}: {exc}") from exc
        return self

    @classmethod
    def from_data(cls, data: dict, *, count: int = 0, digest: str | None = None,
                  offset: int = 0) -> "WishState":
        if not isinstance(data, dict) or data.get('version') not in (VERSION, TRIMMED_VERSION):
            raise Fallback("unknown wishes checkpoint version")
        required = ('wishes', 'writers', 'newest_router', 'router_install', 'starts', 'senders', 'gens',
                    'named', 'closed', 'cands', 'cand_meta',
                    'letter_links', 'speak', 'recent', 'review', 'verdict_refs',
                    'valid_refs', 'place')
        if any(key not in data for key in required):
            raise Fallback("incomplete wishes checkpoint")
        self = cls()
        self.capture = False
        self.offset = offset
        self.count = int(count)
        if digest is not None:
            self.digest = _Digest(digest)
        try:
            names = {f.name for f in fields(Wish)}
            rows = data.pop('wishes')
            while rows:
                wid, row = rows.popitem()
                if not isinstance(row, dict) or set(row) != names:
                    raise Fallback(f"wishes checkpoint wish shape: {wid}")
                self.found[wid] = wish_from_row(row)
            self.writers = {str(k): str(v) for k, v in data.pop('writers').items()}
            self.newest_router = data.pop('newest_router')
            self.router_install = data.pop('router_install')
            self.starts = deepcopy(data.pop('starts'))
            self.senders = {str(k): str(v) for k, v in data.pop('senders').items()}
            self.gens = {str(k): int(v) for k, v in data.pop('gens').items()}
            self.start = deepcopy(data.pop('start'))
            self.named = {str(k): str(v) for k, v in data.pop('named').items()}
            self.closed = {str(k): str(v) for k, v in data.pop('closed').items()}
            self.cands = {str(k): [[int(e[0]), str(e[1])] for e in v] for k, v in data.pop('cands').items()}
            self.cand_meta = {str(k): list(v) for k, v in data.pop('cand_meta').items()}
            self.replies_to = {}
            for cid, meta in self.cand_meta.items():
                if len(meta) > 3 and meta[3]:
                    self.replies_to.setdefault(str(meta[3]), []).append(cid)
            self.letter_links = {str(k): [str(x) for x in v] for k, v in data.pop('letter_links').items()}
            self.link_to_letters = {}
            for cid, links in self.letter_links.items():
                for link in links:
                    self.link_to_letters.setdefault(link, []).append(cid)
            self.speak = {str(k): list(v) for k, v in data.pop('speak').items()}
            self.recent = {str(k): list(v) for k, v in data.pop('recent').items()}
            self.review = {str(x) for x in data.pop('review')}
            self.verdict_refs = {str(x) for x in data.pop('verdict_refs')}
            self.valid_refs = {str(x) for x in data.pop('valid_refs')}
            self.place_counter = int(data.pop('place'))
        except Fallback:
            raise
        except Exception as exc:
            raise Fallback(f"malformed wishes checkpoint: {type(exc).__name__}: {exc}") from exc
        return self


def wish_from_row(row: dict) -> Wish:
    """A Wish from an asdict-shaped row (JSON strings become Say and int need keys again)."""
    row = dict(row)
    row['says'] = [Say.read(s) for s in row.get('says') or ()]
    needs = row.get('needs')
    if isinstance(needs, dict):
        row['needs'] = {int(k): v for k, v in needs.items()}
    return Wish(**row)
