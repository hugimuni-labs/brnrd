"""Files a person attaches on the board, held in RAM until their loom pulls them.

A Telegram picture reaches the loom as a pointer the server resolves on every
fetch (``GET /v1/daemons/events/{id}/attachments/{n}``); nothing is kept here.
A file picked on brnrd.dev has no platform behind it, so the bytes wait in this
process, behind an unguessable token scoped to the account, until the loom's
relay fetches them through the same route, then age out. Never written to the
database or to disk, the same stance as ``pack_relay``: a restart drops them,
and the letter then says the attachment could not be fetched.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass

#: The relay may be offline for a while (a laptop shut); a day covers a night.
TTL_S = 24 * 3600
#: The whole store's ceiling, oldest first out: a bound on RAM, not a quota anyone sees.
TOTAL_BYTES = 256 * 1024 * 1024
_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


@dataclass
class WebFile:
    account_id: str
    name: str
    mime: str
    content: bytes
    expires_at: float


def clean_name(raw: str | None) -> str:
    """A filename safe to carry in a pointer: no path, no control bytes, 100 chars at most."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = _NAME.sub("_", name).strip(" .")[:100]
    return name or "file"


class WebFileStore:
    """Token → file, per-entry expiry and a total ceiling. Thread-safe, RAM-only."""

    def __init__(self, *, ttl_s: int = TTL_S, total_bytes: int = TOTAL_BYTES) -> None:
        self._ttl_s = ttl_s
        self._total = total_bytes
        self._entries: dict[str, WebFile] = {}
        self._lock = threading.Lock()

    def put(self, account_id: str, name: str, mime: str, content: bytes) -> str:
        token = secrets.token_urlsafe(24)
        entry = WebFile(account_id, clean_name(name), mime, content, time.time() + self._ttl_s)
        with self._lock:
            self._sweep_locked()
            used = sum(len(e.content) for e in self._entries.values())
            for old in list(self._entries):  # insertion order: oldest first
                if used + len(content) <= self._total:
                    break
                used -= len(self._entries.pop(old).content)
            self._entries[token] = entry
        return token

    def get(self, token: str, account_id: str) -> WebFile | None:
        """The live file behind *token*, only for the account that put it."""
        with self._lock:
            entry = self._entries.get(token)
            if entry is None or entry.account_id != account_id:
                return None
            if entry.expires_at <= time.time():
                self._entries.pop(token, None)
                return None
            return entry

    def _sweep_locked(self) -> None:
        now = time.time()
        for token in [t for t, e in self._entries.items() if e.expires_at <= now]:
            self._entries.pop(token, None)
