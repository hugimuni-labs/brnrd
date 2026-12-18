"""Checkpointed per-thread wake preferences and grant inputs.

The full wake/allocation functions remain the independent replay oracles.
A checkpoint is a hint: its canonical input-prefix digest must match before
restoration, or a seek reader validates its file frontier. A late fact,
changed duplicate or resolved predecessor invalidates it and forces replay.
"""
from __future__ import annotations

from copy import deepcopy
import base64
import hashlib
import json
import subprocess
import sys
import threading
import time
import zlib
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
            from .checkpoint import CHECKPOINT_VIEW, CHECKPOINT_VERSION
            relevant = [f for f in rows if f.kind in KINDS]
            digest, prefixes = hashlib.sha256(), {0: hashlib.sha256().hexdigest()}
            candidates = {}
            for f in rows:
                if f.kind != 'view.checkpoint':
                    continue
                d = f.data
                if (f.by.startswith('loom:') and d.get('view') == CHECKPOINT_VIEW
                        and d.get('version') == CHECKPOINT_VERSION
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


def checkpoint_fact(home, reader, tstate, wstate, next_check):
    """Build the combined checkpoint fact for the reader's current prefix."""
    from .checkpoint import CHECKPOINT_VIEW, CHECKPOINT_VERSION, frontier_from_streams, max_order
    facts = reader.ordered
    frontier = frontier_from_streams(getattr(reader, 'streams', None), home.root / 'ledger' / 'facts')
    if frontier is None and facts:
        return None
    digest = wstate.digest.hexdigest()
    wishes_blob = base64.b64encode(zlib.compress(
        json.dumps(wstate.to_data(), separators=(',', ':')).encode(), 1)).decode()
    return Fact(kind='view.checkpoint', by=f'loom:{home.install_id()}', data={
        'view': CHECKPOINT_VIEW, 'version': CHECKPOINT_VERSION,
        'counts': {'thread-reads': tstate.count, 'wishes': wstate.count},
        'digests': {'thread-reads': tstate.digest.hexdigest(), 'wishes': digest},
        'frontier': frontier or [],
        'max_order': max_order(facts),
        'missing': sorted(getattr(facts, 'missing', ()) or ()),
        'views': {'thread-reads': tstate.to_data()},
        'wishes_zlib': wishes_blob,
        'next_check': next_check,
    })


class Checkpointer:
    """The writer publishes the shared canonical views and their file frontier."""
    def __init__(self, home):
        from .ledger import shared_reader
        self.home = home
        self.reader = shared_reader(home)
        self.last = 0
        self.wishes_last = 0
        self.first_pending = False
        self.next_check = None
        self.auditing = None
        self.schedule_dirty = False

    def step(self, *, force=False):
        from .checkpoint import CHECKPOINT_VIEW
        from .ledger import _append_batch
        from .wishviews import WishState
        if not self.reader.lock.acquire(blocking=False):
            return
        try:
            facts = self.reader.ordered
            seen = getattr(self.reader, 'seen', None)
            if seen is not None and seen[0] is None and not len(facts):
                # The shared reader has not scanned the ledger yet; an empty
                # checkpoint would claim a prefix it never read.
                self.first_pending = True
                return
            tstate = facts.__dict__.setdefault('thread_reads', ThreadViews())
            wstate = facts.__dict__.setdefault('wish_views', WishState())
            if not tstate.lock.acquire(blocking=False):
                return
            if not wstate.lock.acquire(blocking=False):
                tstate.lock.release()
                return
            try:
                tstate.read(facts)
                start = getattr(wstate, 'offset', 0)
                if start != len(facts):
                    try:
                        wstate.ingest(facts[start:])
                    except Exception:
                        # A tail the state cannot resume exactly drops the hint;
                        # the next publish rebuilds it from row zero.
                        facts.__dict__.pop('wish_views', None)
                        raise
                    wstate.offset = len(facts)
                if self.next_check is None:
                    saved = [f.data.get('next_check') for f in facts if f.kind == 'view.checkpoint'
                             and f.by == f'loom:{self.home.install_id()}'
                             and f.data.get('view') in {CHECKPOINT_VIEW, 'thread-reads'}]
                    saved = [v for v in saved if isinstance(v, (int, float))]
                    self.next_check = saved[-1] if saved else time.time() + 86400
                t_due = bool(tstate.dirty) and (force or tstate.count - self.last >= 200)
                w_due = (wstate.count > self.wishes_last
                         and ((force and self.wishes_last == 0)
                              or wstate.count - self.wishes_last >= WISHES_BATCH))
                if not (t_due or w_due or self.schedule_dirty):
                    self.first_pending = False
                    return
                checkpoint = checkpoint_fact(self.home, self.reader, tstate, wstate, self.next_check)
                if checkpoint is None:
                    return
                tcount, wcount = tstate.count, wstate.count
            finally:
                wstate.lock.release()
                tstate.lock.release()
        finally:
            self.reader.lock.release()
        _append_batch(self.home, [checkpoint])
        self.last = tcount
        self.wishes_last = wcount
        self.first_pending = False
        if tstate.lock.acquire(blocking=False):
            try:
                if tstate.count == tcount:
                    tstate.dirty.clear()
            finally:
                tstate.lock.release()
        self.schedule_dirty = False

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


def check(home, *, repair=True, commit=None):
    """Check checkpointed views against a full row-zero replay."""
    from dataclasses import asdict
    from brr.daemon2.facts import union
    from .ledger import LedgerReader, append
    from .loom import _uncached_wake_choice_full
    from .spend import _allocation
    from .project import sender_threads
    from .lifecycle import main_snapshot
    from .wishes import wishes
    from .wishviews import WishState, RELEVANT
    from .checkpoint import Fallback, load_views
    reader = LedgerReader()
    facts = reader.refresh(home)
    current = read(facts)
    rows = [f for f in facts if f.kind != 'view.checkpoint']
    replay = ThreadViews().read(rows)
    writers, main = sender_threads(facts), main_snapshot(home)
    errors = []
    for thread in sorted(current.states.keys() | replay.states.keys()):
        opener = str(main.get(thread, {}).get('opened-by') or 'thread:inbox')
        parents = {opener.removeprefix('thread:'), None}
        if (current.states.get(thread) != replay.states.get(thread)
                or current.wake(thread) != _uncached_wake_choice_full(rows, thread)
                or current.allocation(thread, parents, writers, 1000)
                   != _allocation(rows, thread, parents, writers, 1000)):
            errors.append(thread)
    oracle = wishes(list(facts))
    fresh = WishState().ingest(union([f for f in rows if f.kind in RELEVANT]))
    wishes_errors = []
    try:
        loaded = load_views(home)
    except Fallback as exc:
        loaded = None
        wishes_errors = [f'checkpoint fallback: {exc}']
    restored = loaded['wishes'].to_wishes() if loaded is not None else fresh.to_wishes()
    if loaded is not None:
        for wid in sorted(set(oracle) | set(restored)):
            a = asdict(oracle[wid]) if wid in oracle else None
            b = asdict(restored[wid]) if wid in restored else None
            if a != b:
                wishes_errors.append(wid)
    if (errors or wishes_errors) and repair:
        # Repair writes the independent row-zero states with the frontier this
        # reader just scanned. No stale checkpoint is folded forward.
        # ``replay`` already holds the row-zero thread states; copy them and
        # rebuild digest/count over the full canonical relevant prefix.
        fresh_replay = ThreadViews()
        fresh_replay.digest = hashlib.sha256()
        fresh_replay.count = 0
        fresh_replay.states = deepcopy(replay.states)
        fresh_replay.bodies = deepcopy(replay.bodies)
        fresh_replay.offset = len(facts)
        fresh_replay.dirty = set(replay.states)
        # Recompute count/digest as the Checkpointer path does.
        relevant = [f for f in facts if f.kind in KINDS]
        for fact in relevant:
            fresh_replay.count += 1
            fresh_replay.digest.update(encoded(fact))
        fact = checkpoint_fact(home, reader, fresh_replay, fresh, time.time() + 86400)
        if fact is None:
            fact = replay.checkpoint(home)
        (commit or (lambda row: append(home, row)))(fact)
    return {'views': ['thread-reads', 'wishes'], 'threads': len(replay.states),
            'mismatched_threads': errors, 'mismatched_wishes': wishes_errors,
            'repaired': bool((errors or wishes_errors) and repair)}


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
    return 1 if result['mismatched_threads'] or result['mismatched_wishes'] else 0
