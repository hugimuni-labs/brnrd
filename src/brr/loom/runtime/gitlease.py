"""Leases held as refs on the self's remote, swapped by ``git push --force-with-lease``.

A lease is ``refs/leases/<what>``: a commit with an empty tree whose message is
one JSON line, ``{holder, gen, ttl, ledger, released, preferred?, priority?, request?}``. Acquire, renew and
release are one atomic push that names the sha this loom last saw, so of two
racing pushes exactly one lands. A renewal keeps ``gen`` and changes the sha;
a takeover bumps ``gen``. A release that names ``preferred`` is a handover:
every other install yields to it for ``ttl`` after it first saw the release.

``priority`` persists across all swaps. Its install, on returning, writes a
``request`` without changing the holder or generation. The holder fences its
local outward acts before releasing to it; no live lease is preempted.

No two machines compare clocks. The holder's lease runs ``ttl`` from the moment
it began the push that landed. A follower counts ``ttl + margin`` from the
moment it first saw the current sha. Both count on a clock that keeps running
while the machine sleeps (``boot_clock``), never on the wall clock.

A renew that fails for want of a network keeps the lease when nobody else is
contesting it: no peer's ``refs/ledger/*`` moved within ``contest_window`` of
the last good poll. A strict authority fences anyway. A refused write is not
a loss: the holder re-reads the ref and fences only when it shows another
holder at a higher gen, or ``released``. The design and its receipts:
brnrd-self threads/machines/design.md, sections 3.1 and 3.5.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, NamedTuple

from brr.daemon2.leases import Lease

# Bump when older lease-aware builds must remain followers.
LEASE_PROTOCOL = 1

LEASES = "refs/leases/"
LEDGERS = "refs/ledger/"
ALIVE = "refs/alive/"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def boot_clock() -> float:
    """Seconds on a clock that counts sleep: ``CLOCK_BOOTTIME`` on Linux,
    ``CLOCK_MONOTONIC`` on macOS (``time.monotonic`` there stops in sleep)."""
    if sys.platform.startswith("linux"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.clock_gettime(time.CLOCK_MONOTONIC)


class Predecessor(NamedTuple):
    holder: str
    gen: int
    released: bool


class Unreachable(RuntimeError):
    """The remote did not answer; nothing is known about the ref."""


Runner = Callable[[list[str]], subprocess.CompletedProcess]


@dataclass
class _Seen:
    sha: str
    at: float
    body: dict = field(default_factory=dict)


class GitLeaseAuthority:
    """The ``LeaseAuthority`` lease calls over git refs.

    ``git`` runs one git call that talks to the remote (``push``,
    ``ls-remote``, ``fetch``) in ``repo``, a local repository that holds the
    lease commits; ``remote`` is the name or URL those calls name.
    ``riders`` returns extra ``{ref: sha}`` pushed atomically with every
    lease push (an install's ``refs/ledger/<install>``); the rider on
    ``refs/ledger/<holder>`` is written into the lease as ``ledger``.
    """

    def __init__(self, repo: Path, remote: str, git: Runner, *,
                 clock: Callable[[], float] = boot_clock, margin: float = 10.0,
                 strict: bool = False, contest_window: float = 600.0,
                 riders: Callable[[], dict[str, str]] = dict):
        self.protocol = LEASE_PROTOCOL
        self.refusals: dict[str, int] = {}
        self.repo = Path(repo)
        self.remote = remote
        self.git = git
        self.clock = clock
        self.margin = margin
        self.strict = strict
        self.contest_window = contest_window
        self.riders = riders
        self.seen: dict[str, _Seen] = {}
        self.polled: float | None = None
        self.alive_pending: set[str] = set()
        self.held: dict[str, tuple[Lease, str, float]] = {}  # what -> (lease, sha, valid_until)
        self.graced: set[str] = set()
        self.before_yield: Callable[[], None] = lambda: None
        self.prior: dict[str, tuple[str, str]] = {}  # what -> (holder, ledger) we took over
        self.predecessor: dict[str, Predecessor | None] = {}

    # -- local plumbing -------------------------------------------------

    def _local(self, *args: str, stdin: str | None = None) -> str:
        proc = subprocess.run(["git", "-C", str(self.repo), *args], input=stdin,
                              capture_output=True, text=True, check=True)
        return proc.stdout.strip()

    def _commit(self, body: dict) -> str:
        # A nonce: two renewals in one second would otherwise be one sha,
        # and a follower would never see the second.
        line = json.dumps(dict(body, nonce=uuid.uuid4().hex[:12]),
                          sort_keys=True, separators=(",", ":"))
        return self._local("-c", "user.name=brnrd", "-c", "user.email=loom@brnrd.dev",
                           "commit-tree", EMPTY_TREE, "-m", line)

    # -- observing --------------------------------------------------------

    def poll(self) -> dict[str, str]:
        """``ls-remote`` the lease and ledger refs; note when each sha changed."""
        proc = self.git(["ls-remote", self.remote, LEASES + "*", LEDGERS + "*", ALIVE + "*"])
        if proc.returncode != 0:
            raise Unreachable(proc.stderr.strip() or f"ls-remote exited {proc.returncode}")
        now = self.clock()
        refs = {}
        for line in proc.stdout.splitlines():
            sha, _, ref = line.partition("\t")
            if sha and ref:
                refs[ref] = sha
        moved = [ref for ref, sha in refs.items()
                 if ref not in self.seen or self.seen[ref].sha != sha]
        self.alive_pending = {ref for ref in moved if ref.startswith(ALIVE)}
        for ref in list(self.seen):
            if ref not in refs:
                del self.seen[ref]
        for ref in moved:
            if not ref.startswith((LEASES, ALIVE)):
                self.seen[ref] = _Seen(refs[ref], now)
        wanted = [ref for ref in moved if ref.startswith(LEASES)]
        if wanted:
            fetch = self.git(["fetch", "--no-tags", "--quiet", self.remote,
                              *(f"+{ref}:refs/seen/{ref[5:]}" for ref in wanted)])
            if fetch.returncode != 0:
                raise Unreachable(fetch.stderr.strip() or "fetch failed")
            for ref in wanted:
                # The loop reads view() while this lane fetches. Keep the last
                # complete answer, with its original expiry, until the new
                # commit body is present; never publish an empty renewal.
                self.seen[ref] = _Seen(refs[ref], now, self._body(refs[ref]))
        self.polled = now
        # A shuttle poll can observe loss between renewals. Fence the local
        # hands at that observation, not at the next scheduled renew.
        for what, (lease, _sha, _until) in list(self.held.items()):
            current = self.view(what)
            if current and (current.get("released") or (
                    current.get("holder") != lease.holder
                    and int(current.get("gen", 0)) > lease.gen)):
                self.before_yield()
                self.held.pop(what, None)
                self.graced.discard(what)
        # Presence is advisory. Failure must not discard this poll's lease answer.
        alive = [ref for ref in moved if ref.startswith(ALIVE)]
        try:
            self._read_alive(alive, refs, now)
        except Exception:
            pass  # Advisory I/O must never escape or postpone fencing.
        return refs

    def _read_alive(self, alive, refs, now):
        if alive:
            fetch = self.git(["fetch", "--no-tags", "--quiet", self.remote,
                              *(f"+{ref}:refs/seen/{ref[5:]}" for ref in alive)])
            if fetch.returncode == 0:
                for ref in alive:
                    self.seen[ref] = _Seen(refs[ref], now, self._body(refs[ref]))
                    self.alive_pending.discard(ref)

    def _body(self, sha: str) -> dict:
        try:
            body = json.loads(self._local("log", "-1", "--format=%B", sha))
        except (subprocess.CalledProcessError, ValueError):
            return {}
        return body if isinstance(body, dict) else {}

    def view(self, what: str) -> dict | None:
        """The lease as last polled, with ``expired`` judged on this clock."""
        seen = self.seen.get(LEASES + what)
        if seen is None:
            return None
        ttl = float(seen.body.get("ttl", 0) or 0)
        expired = bool(seen.body.get("released")) or (
            self.clock() - seen.at > ttl + self.margin)
        return dict(seen.body, sha=seen.sha, expired=expired)

    def contested(self, holder: str) -> bool:
        """A peer's ledger ref moved within ``contest_window`` of the last good poll."""
        if self.polled is None:
            return False
        mine = LEDGERS + holder
        return any(ref.startswith(LEDGERS) and ref != mine
                   and self.polled - seen.at <= self.contest_window
                   for ref, seen in self.seen.items())

    # -- the swap ---------------------------------------------------------

    def _push(self, what: str, body: dict, expected: str) -> tuple[str, float]:
        """Push one lease commit; ``(sha, t_send)`` on success.

        Returns ``("", t_send)`` when the swap lost, raises ``Unreachable``
        when nothing is known.
        """
        prior = (self.view(what) or {}).get("protocol_floor", 0)
        body = dict(body, protocol_floor=max(prior, body.get("protocol_floor", 0)))
        riders = self.riders()
        ledger = riders.get(LEDGERS + body["holder"])
        if ledger:
            body = dict(body, ledger=ledger)
        sha = self._commit(body)
        ref = LEASES + what
        t_send = self.clock()
        proc = self.git(["push", "--atomic", "--porcelain",
                         f"--force-with-lease={ref}:{expected}", self.remote,
                         f"{sha}:{ref}", *(f"{v}:{k}" for k, v in riders.items())])
        if proc.returncode == 0:
            self.seen[ref] = _Seen(sha, t_send, body)
            return sha, t_send
        report = proc.stdout + proc.stderr
        if "[rejected]" in report or "[remote rejected]" in report or "stale info" in report:
            return "", t_send
        raise Unreachable(proc.stderr.strip() or f"push exited {proc.returncode}")

    def set_priority(self, what: str, install: str) -> bool:
        """Persist a preference with CAS; never change the holder or its gen.

        The preferred follower requests a release. It cannot seize a live
        lease: the current holder must fence itself first, or expire.
        """
        self.poll()
        current = self.view(what)
        if current is None:
            return False
        body = dict(self.seen[LEASES + what].body)
        body["priority"] = install
        body.pop("request", None)
        sha, _ = self._push(what, body, current["sha"])
        return bool(sha)

    def acquire(self, what: str, holder: str, ttl: float, *,
                capabilities: set[str] | None = None,
                required: set[str] | None = None, floor: int = 1) -> Lease | None:
        """Take the lease if it is free or expired; a takeover bumps ``gen``,
        never below ``floor`` (the gens a single-machine home already used)."""
        if not holder or ttl <= 0:
            raise ValueError("holder and positive ttl required")
        self.predecessor.pop(what, None)
        held = self.held.get(what)
        if held is not None and held[0].holder == holder:
            if held[0].gen >= floor:
                return self.renew(held[0], ttl)
            # The router already fenced this generation. A fresh acquisition
            # must consume the current ref and honor the new generation floor.
            self._drop(what)
        try:
            self.poll()
        except Unreachable:
            return None
        current = self.view(what)
        required_protocol = (current or {}).get("protocol_floor", 0)
        if self.protocol < required_protocol:
            self.refusals[what] = required_protocol
            return None
        self.refusals.pop(what, None)
        if current is not None and not current["expired"] and current.get("holder") != holder:
            if current.get("priority") == holder and current.get("request") != holder:
                body = dict(self.seen[LEASES + what].body, request=holder)
                try:
                    self._push(what, body, current["sha"])
                except Unreachable:
                    pass
            return None
        if current is not None and self._yields(what, current, holder):
            return None
        gen = max(int(current.get("gen", 0)) + 1 if current else 1, floor)
        expected = current["sha"] if current else ""
        try:
            sha, t_send = self._push(what, {"holder": holder, "gen": gen, "ttl": ttl,
                                            "released": False, "protocol_floor": self.protocol,
                                            "priority": current.get("priority", "") if current else ""}, expected)
        except Unreachable:
            return None
        if not sha:
            self.seen.pop(LEASES + what, None)  # re-read before believing anything
            return None
        # Whose ledger a new holder must have read before it grants.
        self.prior[what] = ((current.get("holder", ""), current.get("ledger", ""))
                            if current else ("", ""))
        self.predecessor[what] = self.predecessor_from(current)
        lease = Lease(what, holder, gen, t_send + ttl, tuple(sorted(capabilities or ())))
        self.held[what] = (lease, sha, t_send + ttl)
        self.graced.discard(what)
        return lease

    @staticmethod
    def predecessor_from(row: dict | None) -> Predecessor | None:
        if (row and row.get("holder") and isinstance(row.get("gen"), int)
                and isinstance(row.get("released"), bool)):
            return Predecessor(row["holder"], row["gen"], row["released"])
        return None

    def promise_restart(self, lease: Lease, ttl: float) -> bool:
        """Extend only the remote promise, never this process's authority."""
        held = self.held.get(lease.what)
        if held is None or held[0].gen != lease.gen:
            return False
        current = self.view(lease.what)
        if not current or current.get("released") or current.get("holder") != lease.holder:
            return False
        body = dict(self.seen[LEASES + lease.what].body, ttl=ttl)
        sha, _ = self._push(lease.what, body, held[1])
        if sha:
            self.held[lease.what] = (held[0], sha, held[2])
        return bool(sha)

    def renew(self, lease: Lease, ttl: float) -> Lease | None:
        held = self.held.get(lease.what)
        if held is None or held[0].gen != lease.gen or held[0].holder != lease.holder:
            return None
        _old, sha, until = held
        # Read metadata before writing, so a renewal never erases a preference.
        # A preferred follower requests a cooperative handback, never preempts.
        try:
            self.poll()
        except Unreachable:
            if self.strict or self.contested(lease.holder):
                return lease if self.authorize(lease) else None
            self.graced.add(lease.what)
            return lease
        current = self.view(lease.what)
        if current and (current.get("released") or (
                current.get("holder") != lease.holder and int(current.get("gen", 0)) > lease.gen)):
            self._drop(lease.what)
            return None
        priority = current.get("priority", "") if current else ""
        if self._handback(lease, ttl, current, held):
            return None
        if current and current.get("holder") == lease.holder and current.get("gen") == lease.gen:
            sha = current["sha"]
        body = {"holder": lease.holder, "gen": lease.gen, "ttl": ttl, "released": False, "priority": priority, "protocol_floor": self.protocol}
        try:
            new, t_send = self._push(lease.what, body, sha)
        except Unreachable:
            if self.strict or self.contested(lease.holder):
                return None if not self.authorize(lease) else lease
            self.graced.add(lease.what)
            return lease
        if new:
            return self._accepted(lease, new, t_send, ttl)
        # A refused write is not a loss. Fence only when the ref shows
        # another holder at a higher gen, or released (11-06, 13:57Z and
        # 17:24Z: the only machine fenced itself on a rejection).
        if self._loss(lease):
            self._drop(lease.what)
            return None
        ours = ""
        try:
            ours = self._ours(lease)
        except Unreachable:
            return lease
        if ours:
            current = self.view(lease.what)
            if self._handback(lease, ttl, current, held):
                return None
            body["priority"] = current.get("priority", "")
            try:
                new, t_send = self._push(lease.what, body, ours)
            except Unreachable:
                new = ""
            if new:
                return self._accepted(lease, new, t_send, ttl)
            if self._loss(lease):
                self._drop(lease.what)
                return None
            self.held[lease.what] = (held[0], ours, until)
        return lease

    def _handback(self, lease: Lease, ttl: float, current: dict | None, held: tuple) -> bool:
        priority = current.get("priority", "") if current else ""
        if (current and current.get("holder") == lease.holder and priority
                and priority != lease.holder and current.get("request") == priority):
            self.before_yield()
            self.held[lease.what] = (held[0], current["sha"], held[2])
            self.release(lease, preferred=priority, ttl=ttl)
            return True
        return False

    def _accepted(self, lease: Lease, sha: str, t_send: float, ttl: float) -> Lease:
        renewed = Lease(lease.what, lease.holder, lease.gen, t_send + ttl, lease.capabilities)
        self.held[lease.what] = (renewed, sha, t_send + ttl)
        self.graced.discard(lease.what)
        return renewed

    def _loss(self, lease: Lease) -> bool:
        """True only when the ref shows another holder at a higher gen, or released."""
        try:
            self.poll()
        except Unreachable:
            return False
        current = self.view(lease.what)
        if current is None:
            return False
        if current.get("released"):
            return True
        return (current.get("holder") != lease.holder
                and int(current.get("gen", 0) or 0) > lease.gen)

    def authorize(self, lease: Lease) -> bool:
        """Held at this gen, and inside ``valid_until - margin`` on this clock,
        or past it with the renew failing for want of a network and nobody
        contesting. No network call."""
        held = self.held.get(lease.what)
        if held is None or held[0].gen != lease.gen or held[0].holder != lease.holder:
            return False
        current = self.view(lease.what)
        if current and (current.get("released") or (
                current.get("holder") != lease.holder and int(current.get("gen", 0)) > lease.gen)):
            return False
        if self.clock() < held[2] - self.margin:
            return True
        return (lease.what in self.graced and not self.strict
                and not self.contested(lease.holder))

    def _yields(self, what: str, current: dict, holder: str) -> bool:
        """Released to another install, which has ``ttl`` from when this one
        first saw the release to take it; after that anyone may."""
        preferred = current.get("preferred")
        if not current.get("released") or not preferred or preferred == holder:
            return False
        ttl = float(current.get("ttl", 0) or 0)
        return self.clock() - self.seen[LEASES + what].at <= ttl + self.margin

    def release(self, lease: Lease, *, preferred: str = "", ttl: float = 0.0) -> bool:
        """Give the lease up. With ``preferred``, hand it to that install:
        the others, this one included, yield to it for ``ttl``."""
        held = self.held.get(lease.what)
        if held is None or held[0].gen != lease.gen:
            return False
        body = {"holder": lease.holder, "gen": lease.gen, "ttl": 0, "released": True,
                "priority": (self.view(lease.what) or {}).get("priority", "")}
        if preferred:
            body.update(preferred=preferred, ttl=ttl)
        try:
            sha, _t = self._push(lease.what, body, held[1])
        except Unreachable:
            sha = ""
        self._drop(lease.what)
        return bool(sha)

    def _ours(self, lease: Lease) -> str:
        """The remote's sha for ``lease`` when it still names this holder at
        this gen, unreleased; "" otherwise. Raises ``Unreachable``."""
        self.poll()
        current = self.view(lease.what)
        if (current is None or current.get("released") or current.get("holder") != lease.holder
                or int(current.get("gen", 0)) != lease.gen):
            return ""
        return current["sha"]

    def _drop(self, what: str) -> None:
        self.held.pop(what, None)
        self.graced.discard(what)
        self.seen.pop(LEASES + what, None)
