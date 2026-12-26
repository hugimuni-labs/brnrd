"""Compact startup state for Health and record_start.

The oracles stay the full reads: ``health.open_streaks`` / ``health._episodes``
over ``loom.degraded``/``loom.recovered``, and ``receipts.record_start`` over
``pr.merged``/``pr.opened``/``loom.started``/``update.checked``. This module
keeps only the small derived state those readers use so a cold start can fold
the newest checkpoint plus its tail instead of decoding the whole ledger.

Sizes: on the live ledger the six kinds are ~1,700 rows outside the ~7 MB of
``loom.started`` loaded lists; the state itself is a few dozen KB compressed.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import threading

from brr.daemon2.facts import Fact

from .factcodec import encoded

VERSION = 1
THIN_VERSION = 2
RELEVANT = frozenset((
    "loom.degraded", "loom.recovered", "pr.merged", "pr.opened", "loom.started",
    "update.checked",
))


class Fallback(Exception):
    """This tail cannot be resumed exactly; read the full ledger."""


class _Digest:
    def __init__(self, text: str):
        self.text = str(text)

    def update(self, _data):
        pass

    def hexdigest(self):
        return self.text


class StartupState:
    """Incremental state behind Health's streaks/episodes and record_start."""

    def __init__(self):
        self.lock = threading.RLock()
        self.count = 0
        self.digest = hashlib.sha256()
        # Health: open degraded rows in canonical order, closed degraded ids,
        # recovered facts keyed (install, degraded id), latest degraded per
        # (install, step).
        self.open: list[list] = []
        self.closed: set[str] = set()
        self.thin_recovered = False
        self.recovered: dict[tuple[str, str], tuple[str, int, float]] = {}
        self.latest: dict[tuple[str, str], list] = {}
        # record_start: deduped rows in canonical order.
        self.merged: list[list] = []   # [repo, number, merge_commit]
        self.opened: list[list] = []   # [repo, number, head]
        self.starts: dict[str, list] = {}   # install -> [first_commit, last_commit]
        # Every distinct check, oldest first: record_start walks each checked
        # take's upstream range. 8 KB on the canonical ledger, flat at 10x.
        self.updates: list[list] = []  # [install, root, ok, new, base, tip, mode, own]
        self._seen: set = set()

    # ------------------------------------------------------------------ inputs
    def ingest(self, rows):
        with self.lock:
            for fact in rows:
                if fact.kind not in RELEVANT:
                    continue
                self.count += 1
                if not isinstance(self.digest, _Digest):
                    self.digest.update(encoded(fact))
                self._apply(fact)
            return self

    read = ingest

    @classmethod
    def from_facts(cls, facts) -> "StartupState":
        """Build from a full ledger list (used by the facts-reading callers)."""
        from .ledger import kind_facts
        state = cls()
        return state.ingest(kind_facts(facts, *RELEVANT))

    def _apply(self, fact: Fact) -> None:
        kind, data = fact.kind, fact.data or {}
        if kind == "loom.degraded":
            install = data.get("install")
            step = str(data.get("step"))
            since = data.get("since")
            ident = str(fact.id)
            if ident not in self.closed:
                self.open.append([install, ident, step, str(since), str(data.get("error", "")),
                                  str(data.get("where") or ""),
                                  str(data.get("episode") or since),
                                  int(data.get("dips") or 1)])
            key = (install, step)
            prior = self.latest.get(key)
            if prior is None or str(since) >= str(prior[1]):
                self.latest[key] = [ident, since, str(data.get("episode") or since),
                                    int(data.get("dips") or 1)]
            return
        if kind == "loom.recovered":
            install = data.get("install")
            closed_id = fact.id.replace("loom.recovered:", "loom.degraded:", 1)
            self.closed.add(closed_id)
            if closed_id in {row[1] for row in self.open}:
                self.open = [row for row in self.open if row[1] != closed_id]
            from .health import _seconds
            up = _seconds(str(data.get("up") or fact.at))
            self.recovered[(install, closed_id)] = (
                str(data.get("told") or ""), int(data.get("grade") or 0), up,
                int(data.get("count") or 0), str(data.get("last") or ""),
                str(data.get("since") or data.get("episode") or ""),
                str(data.get("episode") or data.get("since") or ""))
            return
        if kind == "pr.merged":
            row = [data.get("repo"), data.get("number"), data.get("merge_commit")]
            if ("m",) + tuple(map(repr, row)) not in self._seen:
                self._seen.add(("m",) + tuple(map(repr, row)))
                self.merged.append(row)
            return
        if kind == "pr.opened":
            row = [data.get("repo"), data.get("number"), data.get("head")]
            if ("o",) + tuple(map(repr, row)) not in self._seen:
                self._seen.add(("o",) + tuple(map(repr, row)))
                self.opened.append(row)
            return
        if kind == "loom.started":
            install = data.get("install")
            if install is not None:
                commit = data.get("commit")
                entry = self.starts.setdefault(str(install), [None, None])
                if commit:
                    if entry[0] is None:
                        entry[0] = str(commit)
                    entry[1] = str(commit)
            return
        if kind == "update.checked":
            row = [data.get("install"), data.get("root"), bool(data.get("ok")),
                   data.get("new"), data.get("base"), data.get("tip"),
                   data.get("mode"), data.get("own")]
            key = ("u",) + tuple(map(repr, row))
            if key not in self._seen:
                self._seen.add(key)
                self.updates.append(row)
            elif row in self.updates:
                # An A, B, A sequence: the last row is the latest check, so the
                # duplicate moves to the end instead of keeping its first slot.
                self.updates = [existing for existing in self.updates if existing != row]
                self.updates.append(row)
            return

    # ------------------------------------------------------------------ reads
    def streaks(self, install) -> list[tuple[str, str, str]]:
        """Open streaks for ``install`` as ``(step, since, error)`` in order."""
        with self.lock:
            return [(row[2], row[3], row[4]) for row in self.open
                    if row[0] == install]

    def episodes(self, install) -> dict[str, tuple[str, int, tuple[str, int, float] | None]]:
        """Per step: ``(episode, dips, recovered (told, grade, up) | None)``.

        The caller applies Health's standing rule (``now - up < CLEAR_AFTER``)
        so the time window stays where the ledger reading keeps it.
        """
        with self.lock:
            out = {}
            for (inst, step), (_ident, since, episode, dips) in self.latest.items():
                if inst != install:
                    continue
                back = self.recovered.get((inst, _ident))
                out[step] = (episode, dips, back[:3] if back is not None else None)
            return out

    def first_commit(self, install: str) -> str | None:
        with self.lock:
            entry = self.starts.get(str(install))
            return entry[0] if entry else None

    def last_commits(self) -> dict[str, str | None]:
        with self.lock:
            return {install: entry[1] for install, entry in self.starts.items()}

    def latest_update(self, install: str, root: str) -> dict | None:
        """The last ``update.checked`` row for this install and root, as data."""
        with self.lock:
            found = None
            for row in self.updates:
                if row[0] == install and row[1] == root:
                    found = row
            if found is None:
                return None
            return {"install": found[0], "root": found[1], "ok": found[2], "new": found[3],
                    "base": found[4], "tip": found[5], "mode": found[6], "own": found[7]}

    # ------------------------------------------------------------- persistence
    def to_data(self, *, thin_recovered=False) -> dict:
        with self.lock:
            thin = self.thin_recovered or thin_recovered
            if thin:
                # The router already stores the full history. Startup's episode
                # query only reads the recovery for the latest ID in each step.
                recovered = {(install, latest[0]): self.recovered[(install, latest[0])]
                             for (install, _), latest in self.latest.items()
                             if (install, latest[0]) in self.recovered}
            else:
                recovered = self.recovered
            omitted = len(recovered) < len(self.recovered)
            return {
                "version": THIN_VERSION if self.thin_recovered or omitted else VERSION,
                "open": [list(row) for row in self.open],
                "closed": sorted(self.closed),
                "recovered": [[inst, ident, *row]
                              for (inst, ident), row in recovered.items()],
                "latest": [[inst, step, ident, since, episode, dips]
                           for (inst, step), (ident, since, episode, dips)
                           in self.latest.items()],
                "merged": deepcopy(self.merged),
                "opened": deepcopy(self.opened),
                "starts": {install: list(entry) for install, entry in self.starts.items()},
                "updates": deepcopy(self.updates),
            }

    @classmethod
    def from_data(cls, data: dict, *, count: int = 0, digest: str | None = None) -> "StartupState":
        if not isinstance(data, dict) or data.get("version") not in (VERSION, THIN_VERSION):
            raise Fallback("unknown startup checkpoint version")
        required = ("open", "closed", "recovered", "latest", "merged", "opened", "starts", "updates")
        if any(key not in data for key in required):
            raise Fallback("incomplete startup checkpoint")
        self = cls()
        self.count = int(count)
        if digest is not None:
            self.digest = _Digest(digest)
        try:
            self.open = [list(row) for row in data["open"]]
            self.open = [row + [""] * (8 - len(row)) for row in self.open]
            self.closed = {str(x) for x in data["closed"]}
            self.thin_recovered = data["version"] == THIN_VERSION
            self.recovered = {
                (row[0], str(row[1])): (
                    str(row[2]), int(row[3]), float(row[4]),
                    *(list(row[5:9]) + [0, "", "", ""])[:4])
                for row in data["recovered"]}
            self.latest = {(row[0], str(row[1])): [str(row[2]), row[3], str(row[4]), int(row[5])]
                           for row in data["latest"]}
            self.merged = [list(row) for row in data["merged"]]
            self.opened = [list(row) for row in data["opened"]]
            self.starts = {str(k): [v[0], v[1]] for k, v in data["starts"].items()}
            self.updates = [list(row) for row in data["updates"]]
            self._seen = set()
            for tag, rows in (("m", self.merged), ("o", self.opened), ("u", self.updates)):
                for row in rows:
                    self._seen.add((tag,) + tuple(map(repr, row)))
        except Fallback:
            raise
        except Exception as exc:
            raise Fallback(f"malformed startup checkpoint: {type(exc).__name__}: {exc}") from exc
        return self

    def digest_text(self) -> str:
        return self.digest.hexdigest()
