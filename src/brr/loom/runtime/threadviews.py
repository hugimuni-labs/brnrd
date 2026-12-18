"""Checkpointed per-thread wake preferences and grant inputs.

The full wake/allocation functions remain the independent replay oracles.
A checkpoint is a hint: its canonical input-prefix digest must match before
restoration. A late fact, changed duplicate or resolved predecessor changes
that prefix and forces replay. This cut uses the shared logical LedgerView
at startup; it stores no unused disk cursor map.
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
VERSION = 1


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
            # Validate prefix identity, not merely its highest clock. This also
            # detects a missing cause resolved before the checkpoint's frontier.
            relevant = [f for f in rows if f.kind in KINDS]
            digest, prefixes = hashlib.sha256(), {0: hashlib.sha256().hexdigest()}
            candidates = {}
            for f in rows:
                if f.kind != 'view.checkpoint':
                    continue
                d = f.data
                if (f.by.startswith('loom:') and d.get('view') == 'thread-reads'
                        and d.get('version') == VERSION and isinstance(d.get('threads'), dict)
                        and isinstance(d.get('count'), int) and d['count'] >= 0
                        and isinstance(d.get('digest'), str) and len(d['digest']) == 64):
                    for thread, state in d['threads'].items():
                        if isinstance(thread, str):
                            candidates.setdefault(thread, []).append(dict(d, state=state))
            wanted = {d['count'] for ds in candidates.values() for d in ds
                      if isinstance(d.get('count'), int)}
            if candidates:
                for n, fact in enumerate(relevant, 1):
                    digest.update(encoded(fact))
                    if n in wanted:
                        prefixes[n] = digest.hexdigest()
                self.digest = digest
                prehashed = True
            for thread, choices in candidates.items():
                for d in reversed(choices):
                    if (isinstance(d.get('count'), int) and d['count'] <= len(relevant)
                            and prefixes.get(d['count']) == d.get('digest')
                            and valid_state(d.get('state'))):
                        self.states[thread] = deepcopy(d['state'])
                        self.restored += 1
                        break
            limits = {thread: next((d['count'] for d in reversed(choices)
                                   if isinstance(d.get('count'), int)
                                   and prefixes.get(d['count']) == d.get('digest')
                                   and valid_state(d.get('state'))), 0)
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

    @locked
    def checkpoint(self, home):
        # Dirty thread state shares one canonical prefix digest. No disk
        # cursor map is stored until a seek reader actually consumes it.
        return Fact(kind='view.checkpoint', by=f'loom:{home.install_id()}',
                    data={'view': 'thread-reads', 'version': VERSION,
                          'count': self.count, 'digest': self.digest.hexdigest(),
                          'threads':
                          {thread: deepcopy(self.states[thread]) for thread in sorted(self.dirty)}})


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
    """The writer publishes the same canonical view the loop and board read.

    Filtering before causal ordering is unsafe: a non-view predecessor can
    reorder a view input. Share the existing reader rather than retaining a
    second history-sized object graph or silently dropping those edges.
    """
    def __init__(self, home):
        from .ledger import shared_reader
        self.home = home
        self.reader = shared_reader(home)
        self.last = 0
        self.next_check = None
        self.auditing = None
        self.schedule_dirty = False

    def step(self, *, force=False):
        from .ledger import _append_batch
        # Publication may skip a round. A cold scan/reorder belongs to the
        # reader, never to the sole committer waiting to return a receipt.
        if not self.reader.lock.acquire(blocking=False):
            return
        try:
            facts = self.reader.ordered
            state = getattr(facts, 'thread_reads', None)
            if state is None:
                state = facts.__dict__.setdefault('thread_reads', ThreadViews())
            if not state.lock.acquire(blocking=False):
                return
            try:
                state.read(facts)
                if self.next_check is None:
                    saved = [f.data.get('next_check') for f in facts if f.kind == 'view.checkpoint'
                             and f.by == f'loom:{self.home.install_id()}'
                             and f.data.get('view') == 'thread-reads']
                    saved = [v for v in saved if isinstance(v, (int, float))]
                    self.next_check = saved[-1] if saved else time.time() + 86400
                if not (state.dirty or self.schedule_dirty) or not (force or state.count - self.last >= 200):
                    return
                checkpoint = state.checkpoint(self.home)
                checkpoint.data['next_check'] = self.next_check
            finally:
                state.lock.release()
        finally:
            self.reader.lock.release()
        _append_batch(self.home, [checkpoint])
        if state.lock.acquire(blocking=False):
            try:
                if state.count == checkpoint.data['count']:
                    state.dirty.clear()
            finally:
                state.lock.release()
        self.last = checkpoint.data['count']
        self.schedule_dirty = False

    def audit(self):
        # Replay gets its own process and memory/GIL budget. Its repair uses
        # the ordinary append/spool path; the committer only polls completion.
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
    """Check only the two migrated views; other views have no checkpoints yet."""
    from .ledger import LedgerReader, append
    from .loom import _uncached_wake_choice_full
    from .spend import _allocation
    from .project import sender_threads
    from .lifecycle import main_snapshot
    facts = LedgerReader().refresh(home)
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
    if errors and repair:
        # Repair uses the independent row-zero state, not the restored hint.
        replay.dirty.update(replay.states)
        (commit or (lambda fact: append(home, fact)))(replay.checkpoint(home))
    return {'views': ['wake-choice', 'allocation'], 'threads': len(replay.states),
            'mismatched_threads': errors, 'repaired': bool(errors and repair)}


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
    return 1 if result['mismatched_threads'] else 0
