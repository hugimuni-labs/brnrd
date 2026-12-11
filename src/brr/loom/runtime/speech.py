"""The speech hand: the loop decides what to say, one thread of its own says it.

A send runs the connector's ``out`` for up to 60 s, 600 s with a file
(``speak``). On the loop thread that was 60 s, or ten minutes, in which the being
heard nothing: no letter was ingested, no body observed, no lease renewed. Now
``Router.speak_out`` decides on the loop as before (who, under which lease, with
which header) and hands the call to this thread, which sends in the order it was
handed and pokes the loop when a send is done. The loop's next pass records the
outcome (``Router._spoken``), the same words as before.

One thread, not a pool: two letters to one chat must arrive in the order they
were written. A letter in flight is not handed again (``busy``); ``speak`` keeps
its own receipts, so a send cut short by a re-exec is a ``maybe-sent``, never two.
"""

from __future__ import annotations

import queue
import threading
import time


class Speaker:
    def __init__(self, home):
        self.home = home
        self.jobs: queue.Queue = queue.Queue()
        self.finished: queue.Queue = queue.Queue()
        #: The letters handed and not yet recorded, by key. Touched only by the loop thread.
        self.inflight: dict[str, tuple] = {}
        self.thread = threading.Thread(target=self._run, name="speech", daemon=True)
        self.thread.start()

    def busy(self, key: str) -> bool:
        return key in self.inflight

    def submit(self, key: str, call, record: tuple) -> None:
        self.inflight[key] = record
        self.jobs.put((key, call))

    def done(self) -> list[tuple[tuple, object]]:
        """Each finished send as ``(record, result)``; ``result`` is ``speak``'s triple or the
        exception it raised. Clears them from ``inflight``."""
        out = []
        while True:
            try:
                key, result = self.finished.get_nowait()
            except queue.Empty:
                return out
            record = self.inflight.pop(key, None)
            if record is not None:
                out.append((record, result))

    def settle(self, timeout: float) -> bool:
        """Wait for the handed sends to finish, up to ``timeout`` seconds; True when none is left."""
        deadline = time.monotonic() + timeout
        while self.jobs.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.05)
        return not self.jobs.unfinished_tasks

    def _run(self) -> None:
        from .wake import poke
        while True:
            key, call = self.jobs.get()
            try:
                if key is None:
                    return
                try:
                    result = call()
                except Exception as exc:  # noqa: BLE001 - the loop words every refusal
                    result = exc
                self.finished.put((key, result))
                poke(self.home.root)
            finally:
                self.jobs.task_done()

    def close(self) -> None:
        self.jobs.put((None, None))
