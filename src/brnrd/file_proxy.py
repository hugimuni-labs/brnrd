"""A chat picture fetched live from the person's own loom, never stored here.

The board's letters name their pictures by sha (``board.letter_files``); the bytes stay in the loom's
``blobs/``. When a browser on brnrd.dev asks ``GET /v1/loom/file/<sha>``, this process records the want and
waits. The account's loom holds a long-poll on ``GET /v1/daemons/loom/files/wanted``, reads the want, and
answers with ``PUT /v1/daemons/loom/files/<sha>`` (the bytes) or ``DELETE`` (it does not hold that picture).
The waiting request then answers the browser, which caches the picture under its sha.

Nothing is written to the database or to disk, the stance of ``web_files`` and ``pack_relay``. The bytes stay
in RAM only while a request waits, and for ``KEEP_S`` after, so a second tab or a reload does not cost the
loom a second upload; ``TOTAL_BYTES`` bounds that, oldest out first. A loom that is offline answers nothing:
the browser gets a 404 after ``WAIT_S`` and draws the picture's label instead.

One process holds the store, as it holds ``web_files``: the service runs one uvicorn worker. Every method
runs on the event loop, so no lock is needed.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict

#: How long a browser's request waits for the loom: a long-poll in flight answers within a second or two.
WAIT_S = 15.0
#: Bytes kept after an answer, for a reload or a second tab, and their ceiling across accounts.
KEEP_S = 10 * 60
TOTAL_BYTES = 64 * 1024 * 1024
#: A want nobody collected is dropped after this long (the browser has stopped waiting).
WANT_TTL_S = 60.0
#: The picture types served: raster images only. An SVG can carry script, so it never comes through here.
IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/heic"})


class FileProxy:
    def __init__(self, *, keep_s: float = KEEP_S, total_bytes: int = TOTAL_BYTES) -> None:
        self._keep_s = keep_s
        self._total = total_bytes
        #: (account, sha) -> (mime, bytes, expires_at): recent answers, oldest first.
        self._kept: OrderedDict[tuple[str, str], tuple[str, bytes, float]] = OrderedDict()
        #: account -> sha -> (the future the browsers await, monotonic time it was wanted).
        self._wants: dict[str, dict[str, tuple[asyncio.Future, float]]] = {}
        #: account -> an event set when a want is added, cleared when the loom collects.
        self._signals: dict[str, asyncio.Event] = {}

    def _sweep(self) -> None:
        now = time.monotonic()
        for key in [k for k, (_m, _b, until) in self._kept.items() if until <= now]:
            del self._kept[key]
        for account, wants in list(self._wants.items()):
            for sha in [s for s, (future, at) in wants.items() if now - at > WANT_TTL_S]:
                future, _at = wants.pop(sha)
                if not future.done():
                    future.set_result(None)
            if not wants:
                del self._wants[account]

    def _signal(self, account: str) -> asyncio.Event:
        return self._signals.setdefault(account, asyncio.Event())

    async def fetch(self, account: str, sha: str, wait_s: float = WAIT_S) -> tuple[str, bytes] | None:
        """The picture's type and bytes from the account's loom, or None when no loom answered with it."""
        self._sweep()
        if (kept := self._kept.get((account, sha))) is not None:
            self._kept.move_to_end((account, sha))
            return kept[0], kept[1]
        wants = self._wants.setdefault(account, {})
        if sha not in wants:
            wants[sha] = (asyncio.get_running_loop().create_future(), time.monotonic())
            self._signal(account).set()
        try:
            return await asyncio.wait_for(asyncio.shield(wants[sha][0]), wait_s)
        except asyncio.TimeoutError:
            return None

    async def wanted(self, account: str, wait_s: float) -> list[str]:
        """The shas browsers wait on for this account; when none, wait up to ``wait_s`` for one."""
        self._sweep()
        signal = self._signal(account)
        if not self._wants.get(account):
            signal.clear()
            try:
                await asyncio.wait_for(signal.wait(), wait_s)
            except asyncio.TimeoutError:
                return []
        signal.clear()
        return [sha for sha, (future, _at) in self._wants.get(account, {}).items() if not future.done()]

    def answer(self, account: str, sha: str, found: tuple[str, bytes] | None) -> bool:
        """The loom's answer: bytes it holds, or None. True when a browser was waiting on it."""
        wants = self._wants.get(account) or {}
        entry = wants.pop(sha, None)
        if not wants:
            self._wants.pop(account, None)
        if found is not None:
            self._keep(account, sha, found)
        if entry is None or entry[0].done():
            return False
        entry[0].set_result(found)
        return True

    def _keep(self, account: str, sha: str, found: tuple[str, bytes]) -> None:
        mime, raw = found
        if len(raw) > self._total:
            return
        self._kept.pop((account, sha), None)
        used = sum(len(b) for _m, b, _u in self._kept.values())
        while self._kept and used + len(raw) > self._total:
            _key, (_m, old, _u) = self._kept.popitem(last=False)
            used -= len(old)
        self._kept[(account, sha)] = (mime, raw, time.monotonic() + self._keep_s)
