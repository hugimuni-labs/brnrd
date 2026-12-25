"""One owner for gate and shuttle I/O; progress on the loop submits work.

There is no renewal timer on this thread. One request may be outstanding;
results and yield acknowledgements cross queues. A blocked git call cannot
grant authority; completed answers carry the gate's existing outage grace.
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass

from brr.daemon2.leases import Lease

from .gitlease import Predecessor


@dataclass(frozen=True)
class Result:
    lease: Lease | None
    authorized: bool
    caught_up: bool
    graced: bool = False
    contested: bool = False
    error: Exception | None = None
    predecessor: Predecessor | None = None
    observed: Predecessor | None = None


class LeaseLane:
    def __init__(self, home, gate, shuttle):
        self.home, self.gate, self.shuttle = home, gate, shuttle
        self.jobs = queue.SimpleQueue()
        self.events = queue.SimpleQueue()
        self.inflight = False  # loop-owned
        self.closed = False
        self.yield_ack = None
        gate.before_yield = self._yield
        self.thread = threading.Thread(target=self._run, name="lease", daemon=True)
        self.thread.start()

    def _yield(self):
        # A remote release must follow the loop's local fence. If the loop
        # is hung, keep waiting; its local lease expires independently.
        ack = threading.Event()
        self.yield_ack = ack
        self.events.put(("yield", ack))
        self._poke()
        if not self.closed:
            ack.wait()
        self.yield_ack = None

    def _poke(self):
        from .wake import poke
        poke(self.home.root)

    def submit(self, lease, ttl, floor, *, operate=True, release_to=None):
        if self.closed or self.inflight:
            return False
        self.inflight = True
        self.jobs.put((lease, ttl, floor, operate, release_to))
        return True

    def take(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                return
            if kind == "done":
                self.inflight = False
            yield kind, value

    def finish(self, callback, *, before_yield=None):
        """Serialize a final job; fence before acknowledging a pending yield."""
        if before_yield is not None:
            self.gate.before_yield = before_yield
        self.closed = True
        if self.yield_ack is not None:
            if before_yield is not None:
                before_yield()
            self.yield_ack.set()
        self.jobs.put(callback)

    def _run(self):
        while (job := self.jobs.get()) is not None:
            if callable(job):
                job()
                continue
            lease, ttl, floor, operate, release_to = job
            acquiring = operate and lease is None and release_to is None
            try:
                if release_to is not None:
                    self.gate.release(lease, preferred=release_to, ttl=ttl)
                    lease = None
                elif operate:
                    lease = (self.gate.renew(lease, ttl) if lease is not None else
                             self.gate.acquire("inbox", self.home.install_id(), ttl, floor=floor))
                self.shuttle.sync(holding=lease is not None)
                prior = self.gate.prior.get("inbox", ("", ""))
                caught = self.shuttle.caught_up(*prior) if lease is not None else False
                result = Result(
                    lease, lease is not None and self.gate.authorize(lease), caught,
                    graced=lease is not None and lease.what in self.gate.graced,
                    contested=lease is not None and self.gate.contested(lease.holder),
                    predecessor=self.gate.predecessor.get(lease.what)
                    if acquiring and lease is not None else None,
                    observed=self.gate.predecessor_from(self.gate.view("inbox")),
                )
            except Exception as exc:
                result = Result(None, False, False, error=exc)
            self.events.put(("done", result))
            self._poke()

    def close(self):
        self.closed = True
        if self.yield_ack is not None:
            self.yield_ack.set()
        # Shutdown fences local authority before calling close. Unblock a
        # pending handback without waiting on git or joining this thread.
        for kind, value in self.take():
            if kind == "yield":
                value.set()
        self.jobs.put(None)
