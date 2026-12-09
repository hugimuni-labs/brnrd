"""Loom-owned feedback worker: bounded snapshots, no platform I/O on a tick.

Each mark says one true thing (Arseni's 12620, 12628, 2026-12-06): 👀 once a
body has been shown the letter, typing once that body has read it, until its
first word, its end, or ``TYPING_CAP``. Admission alone shows nothing: the
cloud admitting a message says nothing about the resident.
"""
import json
import subprocess
import threading
import time

from .adapters import resolve
from .connector import environment, instances
from .dispositions import disposed
from .ledger import LedgerView, kind_facts
from .project import fold


# Every kind ``update`` and ``observe`` read. On a ledger view the snapshot is
# redone only when one of them grows: a renewal or a body's tool trace is not news.
# ``speech`` and ``port.drained`` are here because fold marks a letter handled when
# its channel reply is sent or a drain disposes it (project.py), not on a lease.
KINDS = ('letter', 'source', 'note', 'wish', 'shown', 'body.started', 'letter.presence',
         'body.exited', 'body.stopped', 'attempt.ended', 'letter.disposed',
         'speech', 'port.drained')

#: A body that reads and never answers stops showing typing after this long; 👀 stays.
TYPING_CAP = 300.0

#: Server retention window for events is 48 h; add 1 h slack to ensure the loom
#: posts dispositions for all events the server still holds.
RETENTION_WINDOW = 49 * 3600  # seconds


def _revision(facts):
    if isinstance(facts, LedgerView):
        return (id(facts), facts.rebuilds, tuple(len(facts.by_kind[kind]) for kind in KINDS))
    return (len(facts), facts[-1].id if facts else None)


def connector_name(row):
    return row['channel'].removeprefix('channel:').split('/', 1)[0]


class Presence:
    def __init__(self, home, authorize=None):
        self.home = home
        self.authorize = authorize
        self.snapshot = ({}, {}, {})
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.began = time.time()
        self.updated = time.monotonic()
        self.revision = None
        self.seen = set()
        self.acknowledged = set()
        self.working = {}
        self.said = {}

    def update(self, facts, *, armed=True):
        if not armed:
            with self.lock:
                self.snapshot = ({}, {}, {})
            self.revision = None
            return
        self.updated = time.monotonic()
        revision = _revision(facts)
        if self.revision == revision:
            return
        from .letter_presence import observe
        facts = observe(self.home, facts)
        self.revision = _revision(facts)
        rows = [f.data for f in kind_facts(facts, 'letter.presence')]
        local = {(f.data.get('strand'), f.data.get('gen')) for f in kind_facts(facts, 'body.started')
                 if f.by == f'loom:{self.home.install_id()}'}
        shown = {}
        for r in rows:
            if r['step'] == 'booted' and r.get('channel') and (r.get('strand'), r.get('gen')) in local:
                shown.setdefault(r['letter'], r)
        self.seen.update(ident for ident, row in shown.items() if row["at"] < self.began)
        answered = {r['letter'] for r in rows if r['step'] == 'first-word'}
        ended = {(f.data.get('strand'), f.data.get('gen'))
                 for f in kind_facts(facts, 'body.exited', 'body.stopped', 'attempt.ended')}
        working = {r['letter']: r for r in rows if r['step'] == 'read' and r.get('channel')
                   and r['letter'] not in answered and (r.get('strand'), r.get('gen')) not in ended
                   and (r.get('strand'), r.get('gen')) in local}
        state = fold(facts)
        handled = state.handled | disposed(state.accepted)
        relays = {name for name, kind in instances(self.home).items() if kind == 'relay'}
        now = time.time()
        settled = {r['letter']: r for r in reversed(rows)
                   if r['step'] == 'admitted' and r['letter'] in handled and r.get('channel')
                   and connector_name(r) in relays
                   and now - r['at'] <= RETENTION_WINDOW}
        with self.lock:
            self.snapshot = shown, working, settled
        if self.thread is None and (shown or settled):
            self.thread = threading.Thread(target=self.run, daemon=True, name='connector-presence')
            self.thread.start()

    def flush(self):
        with self.lock:
            shown, working, settled = self.snapshot
        if time.monotonic() - self.updated > 10:
            working = {}  # A stalled loom cannot keep claiming a body is working.
        now = time.time()
        working = {k: r for k, r in working.items() if now - r['at'] < TYPING_CAP}
        batches = {}
        def put(verb, row, **extra):
            instance = connector_name(row)
            batches.setdefault(instance, []).append(dict(verb=verb, letter=row, **extra))
        for ident in shown.keys() - self.seen:
            put('seen', shown[ident])
        for ident in self.working.keys() - working.keys():
            put('working', self.working[ident], on=False)
        for row in working.values():
            put('working', row, on=True)
        # Best effort: one attempt for seen, typing renewed on the next snapshot.
        self.seen.update(shown)
        self.working = working
        # Limits and retry are independent of best-effort platform calls.
        pending = {}
        for ident, row in settled.items():
            if ident not in self.acknowledged:
                batch = pending.setdefault(connector_name(row), [])
                if len(batch) < 100:
                    batch.append(dict(verb='disposed', letter=row))
        names = instances(self.home)
        for name, operations in pending.items():
            if names.get(name) == 'relay' and self.send(name, 'relay', operations):
                self.acknowledged.update(op['letter']['letter'] for op in operations)
        for name, operations in batches.items():
            if name in names:
                self.send(name, names[name], operations)

    def send(self, name, kind, operations):
        try:
            command = resolve(self.home, kind, 'connectors') / 'presence'
            from .connector_ownership import allowed
            if command.is_file() and allowed(self.home, name, self.authorize):
                done = subprocess.run([str(command)], input=json.dumps(operations), text=True,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                      env=environment(self.home, name), timeout=8, check=False)
                if done.returncode or (done.stderr or '').strip():
                    self.failed(name, f"exit {done.returncode}: {(done.stderr or '').strip()}")
                else:
                    return True
        except Exception as exc:
            self.failed(name, f"{type(exc).__name__}: {exc}")
        return False

    def failed(self, name, why):
        """One loom-log line per distinct failure: a mark nobody sees must not fail silently."""
        line = why.splitlines()[-1][:300] if why.strip() else why
        if self.said.get(name) == line:
            return
        self.said[name] = line
        try:
            from .loom import _log
            _log(self.home, f"presence: {name}: {line}")
        except Exception:
            pass

    def run(self):
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                self.flush()
            except Exception:
                pass
            self.stop.wait(max(0, 4 - (time.monotonic() - started)))

    def close(self):
        self.stop.set()
        with self.lock:
            self.snapshot = self.snapshot[0], {}, {}
        # Indicators expire at the platform. Shutdown never waits on transport.
