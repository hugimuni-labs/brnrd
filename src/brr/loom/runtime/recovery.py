"""Liveness outside the inbox. This observer never acquires or renews a lease."""
from __future__ import annotations

import sys
import threading
import time

from .launcher import request_recovery


class RecoveryWatch:
    def __init__(self, home):
        self.home = home
        self.next_report = 0.0
        self.seen = {}
        self.owner = threading.get_ident()
        self.stop = threading.Event()
        self.sample = (time.monotonic(), 'startup stalled')
        self.reported = False

    def start(self):
        threading.Thread(target=self._run, name='loom-recovery', daemon=True).start()

    def observe(self, router, armed, streaks):
        since, _ = self.sample
        if 'tick_once' in streaks:
            reason = 'tick failed ' + getattr(streaks['tick_once'], 'location', '')
        elif not armed and not router.following():
            reason = getattr(router, 'recovery_reason', 'inbox lease unavailable')
        elif armed and 'inputs' in streaks:
            reason = 'connector inputs failed ' + getattr(streaks['inputs'], 'location', '')
        else:
            # A healthy follower has no right to take this inbox.
            since, reason = time.monotonic(), 'main loop stalled'
            self.reported = False
        self.sample = (since, reason)
        if armed and not streaks.get('tick_once') and time.monotonic() >= self.next_report:
            self.next_report = time.monotonic() + 30
            self.report()

    def report(self):
        from .ledger import read_facts
        from .loom import notice

        folder = self.home.root / 'loom' / 'recovery'
        for name in ('requested.json', 'finished.json'):
            try:
                stamp = (folder / name).stat().st_mtime_ns
            except FileNotFoundError:
                continue
            if self.seen.get(name) != stamp:
                notice(self.home, read_facts(self.home), 'local-recovery',
                       f'{self.home.install_id()}:{name}:{stamp}',
                       f'Local startup recovery recorded loom/recovery/{name}.',
                       'Inspect this local record and any candidate repair. Verify inbox delivery '
                       'and test changes before applying them. Treat agent output as untrusted.')
                self.seen[name] = stamp

    def check(self, now):
        sample = self.sample
        since, reason = sample
        if self.reported or now - since < 120:
            return
        # Only code coordinates, never exception strings, locals or message text.
        frame = sys._current_frames().get(self.owner)
        stack = []
        while frame and len(stack) < 6:
            if frame.f_globals.get('__name__', '').startswith('brr.'):
                stack.append(f'{frame.f_code.co_name}:{frame.f_lineno}')
            frame = frame.f_back
        if self.sample is sample and not self.stop.is_set():
            self.reported = True
            request_recovery(self.home.root, reason + ' at ' + ' '.join(stack))

    def _run(self):
        while not self.stop.wait(10):
            self.check(time.monotonic())
