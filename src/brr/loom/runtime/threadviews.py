"""Checkpointed per-thread wake preferences and grant inputs.

The full wake/allocation functions remain the independent replay oracles.
A checkpoint is a hint: its canonical input-prefix digest must match before
restoration, or a seek reader validates its file frontier. A late fact,
changed duplicate or resolved predecessor invalidates it and forces replay.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import subprocess
import sys
import threading
import time
from functools import wraps

from brr.daemon2.facts import Fact

KINDS = ('lease', 'letter', 'body.moved', 'reincarnate', 'letter.disposed')
VERSION = 2
WISHES_BATCH = 200


def empty():
    return {'lease': None, 'move': None, 'molt': None, 'manual': None,
            'first': None, 'grants': []}


def parse(body):
    from .adapters import parse_choice
    try:
        return list(parse_choice(body))
    except ValueError:
        return None


def locked(fn):
    @wraps(fn)
    def call(self, *args, **kwargs):
        with self.lock:
            return fn(self, *args, **kwargs)
    return call


class _Digest:
    """Stand-in after a seek restore: the prefix is not rehashed."""

    def __init__(self, text):
        self.text = str(text or "")

    def update(self, _data):
        pass

    def hexdigest(self):
        return self.text


class ThreadViews:
    def __init__(self):
        self.lock = threading.RLock()
        self.offset = 0
        self.count = 0
        self.digest = hashlib.sha256()
        self.states = {}
        self.bodies = {}
        self.dirty = set()
        self.restored = 0

    @locked
    def read(self, facts):
        if self.offset == len(facts):
            return self
        end = len(facts)
        rows = facts[self.offset:end]
        prehashed = False
        if not self.offset:
            from .checkpoint import CHECKPOINT_VIEW, CHECKPOINT_VERSION, COMPACT_VERSION, VIEW_THREADS
            relevant = [f for f in rows if f.kind in KINDS]
            digest, prefixes = hashlib.sha256(), {0: hashlib.sha256().hexdigest()}
            candidates = {}
            for f in rows:
                if f.kind != 'view.checkpoint':
                    continue
                d = f.data
                if (f.by.startswith('loom:')
                        and ((d.get('view') == CHECKPOINT_VIEW and d.get('version') == CHECKPOINT_VERSION)
                             or (d.get('view') == VIEW_THREADS and d.get('version') == COMPACT_VERSION))
                        and isinstance(d.get('views'), dict)):
                    state = d['views'].get('thread-reads')
                    threads = state.get('threads') if isinstance(state, dict) else None
                    count = (d.get('counts') or {}).get('thread-reads')
                    digest_text = (d.get('digests') or {}).get('thread-reads')
                    if (isinstance(threads, dict) and isinstance(count, int) and count >= 0
                            and isinstance(digest_text, str) and len(digest_text) == 64):
                        for thread, value in threads.items():
                            if isinstance(thread, str):
                                candidates.setdefault(thread, []).append(
                                    {'count': count, 'digest': digest_text, 'state': value})
            wanted = {c['count'] for choices in candidates.values() for c in choices}
            if candidates:
                for n, fact in enumerate(relevant, 1):
                    digest.update(encoded(fact))
                    if n in wanted:
                        prefixes[n] = digest.hexdigest()
                self.digest = digest
                prehashed = True
            for thread, choices in candidates.items():
                for choice in reversed(choices):
                    if (choice['count'] <= len(relevant)
                            and prefixes.get(choice['count']) == choice['digest']
                            and valid_state(choice['state'])):
                        self.states[thread] = deepcopy(choice['state'])
                        self.restored += 1
                        break
            limits = {thread: next((c['count'] for c in reversed(choices)
                                    if c['count'] <= len(relevant)
                                    and prefixes.get(c['count']) == c['digest']
                                    and valid_state(c['state'])), 0)
                      for thread, choices in candidates.items() if thread in self.states}
        else:
            limits = {}
        for fact in rows:
            if fact.kind not in KINDS:
                continue
            self.count += 1
            if not prehashed:
                self.digest.update(encoded(fact))
            self.apply(fact, limits)
        self.offset = end
        return self

    def ingest(self, rows):
        """Apply canonical tail rows after a seek restore (or build a state)."""
        self.lock.acquire()
        try:
            for fact in rows:
                if fact.kind not in KINDS:
                    continue
                self.count += 1
                if not isinstance(self.digest, _Digest):
                    self.digest.update(encoded(fact))
                self.apply(fact, {})
            return self
        finally:
            self.lock.release()

    @locked
    def apply(self, fact, limits):
        d, kind = fact.data, fact.kind
        if kind == 'lease':
            thread = str(d['thread'])
            self.bodies[(d.get('strand'), d.get('gen'))] = thread
        elif kind == 'letter':
            target = str(d.get('to') or '')
            if not target.startswith('thread:'):
                return
            thread = target[7:]
        elif kind == 'reincarnate':
            thread = self.bodies.get((d.get('strand'), d.get('gen')))
            if thread is None:
                return
        elif kind == 'letter.disposed':
            if not fact.by.startswith('loom:'):
                return
            for item in d.get('dispositions', ()):
                thread = item.get('thread')
                if thread and item.get('body') and self.count > limits.get(thread, 0):
                    choice = parse(item['body'])
                    if choice is not None:
                        self.states.setdefault(thread, empty())['manual'] = [self.count, choice,
                            'continue command' if item.get('continuation') else 'wake word']
                        self.dirty.add(thread)
            return
        else:
            thread = d.get('thread')
        if not thread or self.count <= limits.get(thread, 0):
            return
        state = self.states.setdefault(thread, empty())
        self.dirty.add(thread)
        if kind == 'lease':
            state.update(lease=[d.get('strand'), d.get('gen')], move=None, molt=None, manual=None)
        elif kind == 'letter':
            grant = [str(d.get('from')), d.get('budget'), bool(d.get('budget_sets'))]
            if state['first'] is None:
                state['first'] = grant
            elif isinstance(d.get('budget'), int) and d['budget'] > 0:
                state['grants'].append(grant)
        elif kind == 'body.moved':
            funding, reason = d.get('funding'), str(d.get('reason') or '').strip()
            source = ('API credits' if funding == 'api-credits' else
                      'back on the plan' if funding == 'plan' else 'quota recovery')
            if funding == 'plan' and reason:
                source = f'back on the plan: {reason}'
            state['move'] = [self.count, [d['to_shell'], d['to_core'], source, str(d.get('tank') or '')]]
        elif kind == 'reincarnate' and d.get('body'):
            if state['lease'] == [d.get('strand'), d.get('gen')]:
                choice = parse(d['body'])
                why = str(d.get('body_reason') or '').strip()
                state['molt'] = [self.count, None if choice is None else
                    [choice[0], choice[1], 'chosen by brnrd' + (f': {why}' if why else ''), choice[2]]]

    @locked
    def wake(self, thread):
        state = self.states.get(thread)
        if not state:
            return None
        if state['manual'] is not None:
            _, choice, source = state['manual']
            return choice[0], choice[1], source, choice[2]
        move, molt = state['move'], state['molt']
        if molt is not None and (move is None or molt[0] > move[0]) and molt[1] is not None:
            return tuple(molt[1])
        return tuple(move[1]) if move is not None else None

    @locked
    def allocation(self, thread, parents, writers, default):
        state = self.states.get(thread)
        if not state or state['first'] is None:
            return default
        first, *rest = [state['first'], *state['grants']]
        def eligible(grant):
            return writers.get(grant[0]) in parents and isinstance(grant[1], int) and grant[1] > 0
        total = first[1] if eligible(first) else default
        for grant in rest:
            if eligible(grant):
                total = grant[1] if grant[2] else total + grant[1]
        return total

    def to_data(self):
        with self.lock:
            return {
                'threads': {thread: deepcopy(state) for thread, state in sorted(self.states.items())},
                'bodies': [[str(strand), gen, str(thread)]
                           for (strand, gen), thread in sorted(self.bodies.items(), key=lambda item: (str(item[0]), str(item[1])))],
            }

    @classmethod
    def from_data(cls, data, *, count=0, digest=None, offset=0):
        if not isinstance(data, dict) or not isinstance(data.get('threads'), dict):
            raise ValueError("malformed thread-reads checkpoint")
        self = cls()
        self.offset = offset
        self.count = int(count)
        if digest is not None:
            self.digest = _Digest(digest)
        for thread, state in data['threads'].items():
            if isinstance(thread, str) and valid_state(state):
                self.states[thread] = deepcopy(state)
        for row in data.get('bodies') or ():
            if isinstance(row, list) and len(row) == 3:
                self.bodies[(row[0], row[1])] = row[2]
        self.restored = len(self.states)
        return self

    @locked
    def checkpoint(self, home):
        # Direct unit-test helper: a checkpoint carrying only this view plus an
        # empty wishes state (the Checkpointer builds the real combined one).
        from .checkpoint import CHECKPOINT_VIEW, CHECKPOINT_VERSION, empty_wishes_blob
        return Fact(kind='view.checkpoint', by=f'loom:{home.install_id()}',
                    data={'view': CHECKPOINT_VIEW, 'version': CHECKPOINT_VERSION,
                          'counts': {'thread-reads': self.count, 'wishes': 0},
                          'digests': {'thread-reads': self.digest.hexdigest(),
                                      'wishes': hashlib.sha256().hexdigest()},
                          'views': {'thread-reads': self.to_data()},
                          'wishes_zlib': empty_wishes_blob(),
                          'frontier': [], 'max_order': None, 'missing': []})


def valid_state(state):
    if not isinstance(state, dict) or state.keys() != empty().keys():
        return False
    def strings(value, n):
        return isinstance(value, list) and len(value) == n and all(isinstance(v, str) for v in value)
    if state['lease'] is not None and not (isinstance(state['lease'], list) and len(state['lease']) == 2):
        return False
    for name in ('move', 'molt'):
        item = state[name]
        if item is not None and not (isinstance(item, list) and len(item) == 2
                and isinstance(item[0], int) and (name == 'molt' and item[1] is None or strings(item[1], 4))):
            return False
    item = state['manual']
    if item is not None and not (isinstance(item, list) and len(item) == 3
            and isinstance(item[0], int) and strings(item[1], 3) and isinstance(item[2], str)):
        return False
    if not isinstance(state['grants'], list):
        return False
    return all(isinstance(g, list) and len(g) == 3 and isinstance(g[0], str)
               for g in state['grants'] + ([] if state['first'] is None else [state['first']]))


def encoded(fact):
    return (json.dumps(fact.row(), sort_keys=True, separators=(',', ':')) + '\n').encode()


def read(facts):
    state = getattr(facts, 'thread_reads', None)
    if state is None:
        state = facts.__dict__.setdefault('thread_reads', ThreadViews())
    return state.read(facts)


class Checkpointer:
    """The writer publishes both checkpointed views from a bounded replay.

    The initial state comes from a streaming canonical merge of the fact files
    (bounded memory; full union only as a correctness fallback when a file is
    not sorted by replay order). Later steps read only the files' tails after
    the last checkpoint frontier and fold those facts into the owned states.
    """

    def __init__(self, home, *, known_ids=None, stop=None):
        from .checkpoint import replay
        self.home = home
        self._replay = replay
        # Exact id oracle for a resumed writer (the lane's index keys); None
        # lets resume treat unknown predecessors as older ledger ids.
        self.known_ids = known_ids
        # Optional shutdown Event checked during long replay/resume scans.
        self.stop = stop
        self.ready = False
        self.threads = None
        self.wishes = None
        self.projections = None
        self.startup = None
        self.router = None
        self.frontier = None
        self.max_order = None
        self.missing = []
        self.ids = set()
        self.last = 0
        self.wishes_last = 0
        self.first_pending = False
        self.next_check = None
        self.auditing = None
        self.schedule_dirty = False

    def _install(self, rep):
        self.threads = rep.threads
        self.wishes = rep.wishes
        self.projections = rep.projections
        self.startup = rep.startup
        self.router = rep.router
        self.frontier = rep.frontier
        self.max_order = rep.max_order
        self.missing = rep.missing
        self.ids = rep.ids
        self.ready = True

    def _advance(self):
        """Fold facts added after this checkpointer's frontier; False to replay."""
        from brr.daemon2.facts import union
        from .checkpoint import Fallback as _Fallback, advance_scan, _order_tuple
        try:
            facts, frontier = advance_scan(self.home, self.frontier)
        except _Fallback:
            return False
        if not facts:
            self.frontier = frontier
            return True
        max_key = tuple(self.max_order) if self.max_order else None
        missing = set(self.missing)
        batch = []
        for fact in union(facts):
            if max_key is not None and _order_tuple(fact) <= max_key:
                if fact.kind == 'view.checkpoint':
                    continue
                return False
            if fact.kind != 'view.checkpoint' and fact.id in missing:
                return False
            if fact.id in self.ids:
                continue
            key = _order_tuple(fact)
            if max_key is None or key > max_key:
                max_key = key
            self.ids.add(fact.id)
            batch.append(fact)
        for fact in batch:
            missing.discard(fact.id)
        for fact in batch:
            for pred in fact.after:
                if pred not in self.ids:
                    missing.add(pred)
        self.missing = sorted(missing)
        if max_key is not None:
            self.max_order = [int(max_key[0]), int(max_key[1]), str(max_key[2]), str(max_key[3])]
        if batch:
            self.wishes.ingest(batch)
            self.threads.ingest(batch)
            self.projections.ingest(batch)
            if self.startup is not None:
                self.startup.ingest(batch)
            if self.router is not None:
                self.router.ingest(batch)
        self.frontier = frontier
        return True

    def resume(self) -> bool:
        """Install states from the newest verified v3 checkpoints plus tail.

        False when no complete verified set resumes (missing, legacy, stale or
        changed prefix), so the caller falls back to a row-zero replay.
        """
        from .checkpoint import Fallback as _Fallback, resume_replay
        if self.ready:
            return True
        try:
            rep = resume_replay(self.home, known_ids=self.known_ids, stop=self.stop)
        except _Fallback:
            return False
        self._install(rep)
        # Resuming covers the tail already: nothing awaits a forced rewrite.
        self.threads.dirty.clear()
        self.last = self.threads.count
        self.wishes_last = self.wishes.count
        return True

    def _saved_next_check(self):
        from .checkpoint import find_checkpoint, VIEW_THREADS
        found = find_checkpoint(self.home, (VIEW_THREADS,))
        if found is None:
            return None
        value = (found.get('data') or {}).get('next_check')
        return float(value) if isinstance(value, (int, float)) else None

    def step(self, *, force=False):
        from .checkpoint import build_checkpoint_facts
        from .ledger import _append_batch
        if not self.ready:
            if not self.resume():
                self._install(self._replay(self.home, stop=self.stop))
        else:
            from .wishviews import Fallback as WishFallback
            try:
                advanced = self._advance()
            except WishFallback:
                advanced = False
            if not advanced:
                self._install(self._replay(self.home, stop=self.stop))
        if self.next_check is None:
            saved = self._saved_next_check()
            self.next_check = saved if saved is not None else time.time() + 86400
        threads, wishes, projections = self.threads, self.wishes, self.projections
        router = self.router
        # A ledger holding only inputs that derive no state (e.g. a lone router
        # fact before any lease) publishes no empty checkpoint.
        has_state = bool(threads.dirty or threads.states or wishes.found or wishes.start)
        t_due = has_state and bool(threads.dirty) and (force or threads.count - self.last >= 200)
        w_due = (has_state and wishes.count > self.wishes_last
                 and ((force and self.wishes_last == 0)
                      or wishes.count - self.wishes_last >= WISHES_BATCH))
        # An explicit force publishes a checkpoint whenever there is state to
        # carry, including a resumed checkpoint whose tail was already folded.
        forced = force and has_state
        if not (t_due or w_due or forced or self.schedule_dirty):
            return
        facts = build_checkpoint_facts(
            self.home, threads, wishes, frontier=self.frontier,
            max_order_value=self.max_order, missing=self.missing,
            next_check=self.next_check, pstate=projections, sstate=self.startup,
            rstate=router)
        written = _append_batch(self.home, facts)
        self._note_written(written)
        self.last = threads.count
        self.wishes_last = wishes.count
        threads.dirty.clear()
        self.schedule_dirty = False

    def _note_written(self, written):
        """Fold the just-published checkpoint rows into the frontier and clocks."""
        from .checkpoint import BLOCK, TAIL, _entry, _order_tuple
        for fact in written or ():
            if not isinstance(fact, Fact):
                continue
            self.ids.add(fact.id)
            key = _order_tuple(fact)
            if self.max_order is None or key > tuple(self.max_order):
                self.max_order = [int(key[0]), int(key[1]), str(key[2]), str(key[3])]
        from .ledger import facts_lock, read_generation
        path = self.home.facts_dir() / 'views.jsonl'
        generation = ''
        try:
            with facts_lock(path.parent, shared=True):
                generation = read_generation(path)
                with path.open('rb') as handle:
                    handle.seek(0, 2)
                    end = handle.tell()
                    if end:
                        handle.seek(end - 1)
                        if handle.read(1) != b'\n':
                            return
                    tail_len = min(TAIL, end)
                    handle.seek(end - tail_len)
                    tail = handle.read(tail_len)
                    handle.seek(0)
                    head = handle.read(min(BLOCK, end))
                    if len(tail) != tail_len or len(head) != min(BLOCK, end):
                        return
        except OSError:
            return
        rel = f'{self.home.install_id()}/views.jsonl'
        entry = _entry(rel, end, tail, head, generation)
        frontier = [row for row in (self.frontier or []) if row[0] != rel]
        frontier.append(entry)
        frontier.sort(key=lambda row: row[0])
        self.frontier = frontier

    def audit(self):
        from .loom import _log
        path = self.home.root / 'loom' / 'ledger-check.log'
        if self.auditing is not None:
            code = self.auditing.poll()
            if code is None:
                return
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 8192))
                lines = stream.read().decode(errors='replace').splitlines()
            _log(self.home, f'ledger-check: exit {code}; ' + (lines[-1] if lines else '(no output)'))
            self.next_check = time.time() + (86400 if code == 0 else 3600)
            self.auditing = None
            self.schedule_dirty = True
            self.step(force=True)
        if self.next_check is None or time.time() < self.next_check:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('ab') as output:
            self.auditing = subprocess.Popen(
                [sys.executable, '-m', 'brr.loom.runtime', 'ledger', 'check', '--home', str(self.home.root)],
                stdout=output, stderr=subprocess.STDOUT, start_new_session=True)

    def close(self):
        if self.auditing is not None and self.auditing.poll() is None:
            self.auditing.terminate()
            try:
                self.auditing.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.auditing.kill()
                self.auditing.wait(timeout=1)


def _check_oracle(home, main):
    """Independent row-zero replay from a canonical stream, bounded memory.

    Computes, in one forward pass over the canonical facts: the accepted lease
    writers (``fold.writers``), each thread's wake choice (the rule of
    ``loom._uncached_wake_choice_full``) and each thread's allocation (the rule
    of ``spend._allocation``). No accepted-fact list is kept.
    """
    from .adapters import parse_choice
    from .checkpoint import CanonicalStream
    from .project import lease_accepted
    writers, newest_router = {}, None
    windows: dict = {}
    live_lease: dict = {}
    letters_by_thread: dict = {}
    seq = 0

    def window(thread):
        return windows.setdefault(thread, {"lease": None, "manual": None, "move": None, "molt": None})

    for fact in CanonicalStream(home):
        seq += 1
        kind, data, by = fact.kind, fact.data, fact.by
        if kind == "router":
            try:
                gen = int(data["gen"])
            except (KeyError, TypeError, ValueError):
                continue
            if newest_router is None or gen > newest_router:
                newest_router = gen
        elif kind == "lease":
            strand, gen = data.get("strand"), data.get("gen")
            try:
                gen_i = int(gen)
            except (TypeError, ValueError):
                gen_i = gen
            if lease_accepted(newest_router, fact):
                key = str(data["strand"]) if data.get("strand") is not None else by.removeprefix("strand:")
                writers[key] = str(data["thread"])
            thread = data.get("thread")
            if isinstance(thread, str):
                windows[thread] = {"lease": (strand, gen), "manual": None, "move": None,
                                   "molt": None, "_raw": (strand, gen_i)}
                live_lease[(strand, gen)] = thread
        elif kind == "body.moved":
            thread = data.get("thread")
            if isinstance(thread, str):
                funding, reason = data.get("funding"), str(data.get("reason") or "").strip()
                source = ("API credits" if funding == "api-credits"
                          else "back on the plan" if funding == "plan" else "quota recovery")
                if funding == "plan" and reason:
                    source = f"back on the plan: {reason}"
                window(thread)["move"] = (seq, [data.get("to_shell"), data.get("to_core"),
                                                source, str(data.get("tank") or "")])
        elif kind == "reincarnate" and data.get("body"):
            key = (data.get("strand"), data.get("gen"))
            thread = live_lease.get(key)
            if thread is not None and windows[thread]["lease"] == key:
                try:
                    shell, core, tank = parse_choice(data["body"])
                    why = str(data.get("body_reason") or "").strip()
                    windows[thread]["molt"] = (seq, (shell, core, "chosen by brnrd" + (f": {why}" if why else ""), tank))
                except ValueError:
                    windows[thread]["molt"] = (seq, None)
        elif kind == "letter.disposed" and by.startswith("loom:"):
            for item in data.get("dispositions", ()) or ():
                if not isinstance(item, dict):
                    continue
                thread, body = item.get("thread"), item.get("body")
                if not isinstance(thread, str) or not body:
                    continue
                try:
                    shell, core, tank = parse_choice(body)
                except ValueError:
                    continue
                window(thread)["manual"] = (shell, core,
                                            "continue command" if item.get("continuation") else "wake word", tank)
        elif kind == "letter":
            to = data.get("to")
            if isinstance(to, str) and to.startswith("thread:"):
                letters_by_thread.setdefault(to[7:], []).append(
                    (data.get("budget"), data.get("from"), data.get("budget_sets")))
    wake: dict = {}
    for thread, st in windows.items():
        result = None
        if st["manual"] is not None:
            result = tuple(st["manual"])
        elif (st["lease"] is not None and st["molt"] is not None
              and (st["move"] is None or st["molt"][0] > st["move"][0])):
            choice = st["molt"][1]
            result = tuple(st["move"][1]) if choice is None and st["move"] is not None else choice
        elif st["move"] is not None:
            result = tuple(st["move"][1])
        wake[thread] = result
    allocation: dict = {}
    for thread in windows:
        opener = str(main.get(thread, {}).get("opened-by") or "thread:inbox")
        parents = {opener.removeprefix("thread:"), None}
        total, first = None, True
        for grant, src, sets in letters_by_thread.get(thread, ()):
            from_parent = writers.get(str(src)) in parents
            if first:
                first = False
                total = int(grant) if from_parent and isinstance(grant, int) and grant > 0 else 1000
            elif from_parent and isinstance(grant, int) and grant > 0:
                total = int(grant) if sets else total + grant
        allocation[thread] = 1000 if total is None else total
    return wake, allocation, writers


def check(home, *, repair=True, commit=None):
    """Check checkpointed views against a bounded row-zero replay."""
    from dataclasses import asdict
    from .checkpoint import (Fallback, load_projections, load_router_state, load_views,
                             replay as replay_home)
    from .lifecycle import main_snapshot
    main = main_snapshot(home)
    fresh = replay_home(home)
    oracle_wake, oracle_alloc, writers = _check_oracle(home, main)
    errors, wishes_errors, proj_errors, router_errors = [], [], [], []
    loaded = None
    try:
        loaded = load_views(home)
    except Fallback as exc:
        errors = [f"checkpoint fallback: {exc}"]
    if loaded is not None:
        current = loaded["threads"]
        for thread in sorted(current.states.keys() | fresh.threads.states.keys()):
            opener = str(main.get(thread, {}).get("opened-by") or "thread:inbox")
            parents = {opener.removeprefix("thread:"), None}
            if (current.states.get(thread) != fresh.threads.states.get(thread)
                    or current.wake(thread) != oracle_wake.get(thread)
                    or current.allocation(thread, parents, writers, 1000) != oracle_alloc.get(thread, 1000)):
                errors.append(thread)
        oracle = fresh.wishes.to_wishes()
        view = loaded["wishes"]
        try:
            restored = ({w.id: w for w in view.iter_rows()} if hasattr(view, "iter_rows")
                        else view.to_wishes())
        except Fallback as exc:
            restored = {}
            wishes_errors = [f"checkpoint fallback: {exc}"]
        if not wishes_errors:
            for wid in sorted(set(oracle) | set(restored)):
                a = asdict(oracle[wid]) if wid in oracle else None
                b = asdict(restored[wid]) if wid in restored else None
                if a != b:
                    wishes_errors.append(wid)
        try:
            proj = load_projections(home)
        except Fallback as exc:
            proj = None
            proj_errors = [f"checkpoint fallback: {exc}"]
        if proj is not None:
            if proj.holder() != fresh.projections.holder():
                proj_errors.append("holders")
            if proj.unanswered_ids() != fresh.projections.unanswered_ids():
                proj_errors.append("unanswered")
            if proj.receipts(home.install_id()) != fresh.projections.receipts(home.install_id()):
                proj_errors.append("receipts")
        elif not proj_errors:
            proj_errors.append("projections checkpoint missing")
        try:
            rstate = load_router_state(home)
        except Fallback as exc:
            rstate = None
            router_errors = [f"checkpoint fallback: {exc}"]
        if rstate is not None:
            from .routerviews import RouterState
            fields = ("holder", "handled", "shown", "channel_replies", "writers",
                      "activity", "boundary", "bodies", "ends", "routes", "origin_parents")
            a, b = rstate.fold_state(), fresh.router.fold_state()
            for name in fields:
                if getattr(a, name) != getattr(b, name):
                    router_errors.append(name)
            try:
                back = RouterState.from_data(rstate.to_data(), count=rstate.count,
                                             digest=rstate.digest_text())
                if back.to_data() != rstate.to_data():
                    router_errors.append("roundtrip")
            except Exception as exc:
                router_errors.append(f"roundtrip: {type(exc).__name__}")
        elif not router_errors:
            router_errors.append("router checkpoint missing")
    if (errors or wishes_errors or proj_errors or router_errors) and repair:
        # Repair writes the independent row-zero states with the frontier this
        # replay just read. No stale checkpoint is folded forward.
        from .checkpoint import build_checkpoint_facts
        clean = build_checkpoint_facts(
            home, fresh.threads, fresh.wishes,
            frontier=fresh.frontier or [],
            max_order_value=fresh.max_order,
            missing=fresh.missing,
            next_check=time.time() + 86400,
            pstate=fresh.projections, sstate=fresh.startup, rstate=fresh.router)
        from .ledger import append
        emit = commit or (lambda row: append(home, row))
        for fact in clean:
            emit(fact)
    return {"views": ["thread-reads", "wishes", "projections", "router"],
            "threads": len(fresh.threads.states),
            "mismatched_threads": errors, "mismatched_wishes": wishes_errors,
            "mismatched_projections": proj_errors, "mismatched_router": router_errors,
            "repaired": bool((errors or wishes_errors or proj_errors or router_errors) and repair)}


def main(argv):
    from .home import home_for
    from .refusals import Parser
    parser = Parser(verb='ledger')
    parser.add_argument('verb', choices=['check'])
    parser.add_argument('--home')
    parser.add_argument('--room')
    args = parser.parse_args(argv)
    result = check(home_for(args.home, args.room))
    print(json.dumps(result, sort_keys=True))
    return 1 if (result['mismatched_threads'] or result['mismatched_wishes']
                 or result['mismatched_router']) else 0
