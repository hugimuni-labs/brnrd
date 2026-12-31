"""One router on the home. Everyone else ingests and runs the strands they already hold.

The router lease is a ``LocalLeaseAuthority`` at ``<home>/ledger/leases/``.
Grants and sends carry ``router_gen`` and stop at ``until - max_skew - margin``
by this loom's clock, so a peer whose clock runs fast cannot acquire while
this one is still granting.
"""

from __future__ import annotations

import functools
import time
from datetime import datetime, timezone

from brr.daemon2.facts import Fact
from brr.daemon2.leases import Lease, LocalLeaseAuthority

from .adapters import body_label
from .config import LoomConfig, granting_window, load_config, loom_clock
from .home import HOME_THREAD, Home, is_channel, mint
from .ledger import LedgerConflict, attempt_fact_id, kind_facts, shared_reader
from .project import (
    fold, holder, is_notice, reply_channels, sender_threads,
)
from .owners import active_owners, letter_owners, letters_for, mail_by_thread
from .lifecycle import main_snapshot
from .speak import speak

REST_FACE = "b·_·d"
#: design §3.1 Times: ttl 180 s, renew every 60 s (ttl / 3), margin 10 s, poll every 40 s.
GATE_MIN_TTL = 180.0
GATE_MARGIN = 10.0
GATE_POLL = 40.0


def install_of(strand: str) -> str | None:
    parts = strand.split("-")
    if len(parts) == 3 and parts[0] == "s" and len(parts[1]) == 4:
        return parts[1]
    return None


def _when(fact: Fact) -> datetime:
    at = datetime.fromisoformat(fact.at)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at


def install_silent(facts: list[Fact], install: str, ttl: float) -> bool:
    """No fact from ``install`` for ``ttl`` wall seconds.

    Fact timestamps are wall time. The skewed lease clock is not used here;
    a peer that is merely ahead on the lease clock is not "silent".
    """
    if hasattr(facts, "is_install_silent"):
        return facts.is_install_silent(install, ttl)
    latest: datetime | None = None
    mark = f"loom:{install}"
    for fact in facts:
        owned = fact.by == mark or (fact.hlc is not None and fact.hlc[2] == install)
        if not owned:
            continue
        at = _when(fact)
        if latest is None or at > latest:
            latest = at
    if latest is None:
        return True
    return (datetime.now(timezone.utc) - latest).total_seconds() >= ttl


def readme_for(home: Home, thread: str) -> str | None:
    """``for:`` from a step-2 README. A step-1 plain README has none."""
    value = main_snapshot(home).get(thread, {}).get("for")
    return value.strip() if isinstance(value, str) and value.strip() else None



def pinned_to(facts: list[Fact], thread: str, home: Home | None = None) -> str | None:
    """A person's latest pin/unpin overrides the atomically landed opening pin.

    The README travels with the assignment: another install cannot see a new
    runnable thread before seeing where it belongs. Historical callers with
    no home retain the terminal-pin fold.
    """
    return computer_pins(facts, main_snapshot(home) if home else {}).get(thread)


def computer_pins(facts, inventory):
    """Opening assignments with the person's latest pin or unpin applied."""
    pins = {thread: row.get("opening-install") or None for thread, row in inventory.items()}
    for fact in kind_facts(facts, "machines.pin"):
        if fact.by.startswith("person:"):
            pins[fact.data.get("thread")] = fact.data.get("install") or None
    return pins


def gate_for(home: Home, config: LoomConfig):
    """The git inbox lease on ``lease_remote``, or None when it is unset."""
    remote = config.lease_remote
    if not remote:
        return None
    import subprocess

    from .gitlease import GitLeaseAuthority
    from .publish import PublishError, remote_command

    repo = home.root / "ledger" / "git"
    if not (repo / "HEAD").exists():
        repo.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-q", str(repo)], check=True)

    token_source = config.lease_token or config.forge_token

    def git(tail):
        try:
            args, env, _lane, _note = remote_command(
                remote, tail, token_source,
                token_key="lease_token" if config.lease_token else "forge_token",
            )
        except PublishError as exc:
            return subprocess.CompletedProcess(tail, 128, "", str(exc))
        try:
            return subprocess.run(["git", "-C", str(repo), *args], env=env,
                                  capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(tail, 128, "", "git timed out")

    return GitLeaseAuthority(repo, remote, git, margin=GATE_MARGIN,
                             strict=config.lease_mode == "strict")



def heir_of(home: Home, facts, letters, thread: str, gen: int) -> str | None:
    """The strand whose room the next body of ``thread`` starts from, or None for main.

    A reincarnation hands its room on unless it was fresh. Any other end hands it on
    too (handover): a displaced or crashed body's unlanded work sat in a room
    the next fresh clone never saw. Only the thread's own last body hands on,
    only if it ran (a wake that failed, e.g. a home over budget, left nothing
    worth keeping and a room the repair never reached), and only while its
    room is on this disk.
    """
    reincarnates = {f.id: f for f in fold(facts).accepted if f.kind == "reincarnate"}
    for letter in reversed(letters):
        reincarnate = reincarnates.get(letter.data.get("reincarnate"))
        # A reincarnation marker on a letter to another thread would graft a foreign room.
        if (reincarnate is not None and reincarnate.data.get("strand") == letter.data.get("from")
                and reincarnate.data.get("gen") == letter.data.get("gen")
                and sender_threads(facts).get(letter.data.get("from")) == thread):
            return None if reincarnate.data.get("fresh", False) else letter.data["from"]
    last = next((f for f in reversed(facts) if f.kind == "lease"
                 and str(f.data.get("thread")) == thread
                 and int(f.data.get("gen") or 0) == gen - 1), None)
    strand = str(last.data.get("strand") or "") if last is not None else ""
    ran = strand and any(f.kind == "body.started" and f.data.get("strand") == strand
                         and int(f.data.get("gen") or 0) == gen - 1 for f in facts)
    return strand if ran and (home.room(strand) / "self" / ".git").exists() else None

class Router:
    def __init__(self, home: Home, config: LoomConfig | None = None):
        self.home = home
        self.reader = shared_reader(home)
        #: SharedFacts kept between ticks when a checkpointed compact tick runs.
        self.shared = None
        self.projections = {}
        self.projection_revision = -1
        self.live_observations: dict[str, tuple] = {}
        self.config = config if config is not None else load_config(home.root)
        self.clock = loom_clock
        self.authority = LocalLeaseAuthority(
            home.root / "ledger" / "leases", clock=self.clock,
        )
        self.lease: Lease | None = None
        self.granting = False
        self.caught_up = False
        self._renew_bucket: int | None = None
        #: The speech hand (speech.py), set by the loop; without one a send runs inline.
        self.speaker = None
        # With lease_remote set, the git inbox lease decides who routes; the
        # local lease above follows it at its gen and stays the fence speak
        # authorizes against.
        self.gate = gate_for(home, self.config)
        # Each install's ledger folder rides its lease pushes and is fetched
        # into ledger/facts/<peer>/ by the others (P2).
        self.shuttle = None
        if self.gate is not None:
            from .shuttle import Shuttle
            self.shuttle = Shuttle(home, self.gate)
            self.gate.riders = self.shuttle.riders
            self.gate.before_yield = self._fence_local
        self.gate_lease: Lease | None = None
        self._gate_at: float | None = None
        self._protocol_refusal: tuple[int, str] | None = None
        # A git renew is a network round trip that may stall for tens of
        # seconds; the local 30 s default would fence on one slow push.
        self.gate_ttl = max(float(self.config.router_ttl), GATE_MIN_TTL)
        self.lease_lane = None
        self._lane_authorized = False
        self._lane_graced = False
        self._lane_contested = False
        self._lane_caught_up = False
        self._lane_release = None
        self._lane_sync_at = None
        self._lane_discard = False
        self._tick_facts = []
        self._outage_gen = None
        self._outage_rooms = {}
        self._outage_successor = None

    def promise_restart(self, ttl=600.0, timeout=20.0) -> None:
        """Serialize the last promise with lease I/O; bound the wait for exec."""
        # Observed restart tails: 403 s first tick, 284 s re-exec to router.
        import threading
        from .loom import _log
        self._finish_outage(resume=False)
        started = time.monotonic()
        lease = self.gate_lease
        lane = self.lease_lane
        if self.gate is None or lease is None:
            _log(self.home, "restart lease: refused (0.000s; no lease)")
            return
        done = threading.Event()
        outcome = ["refused"]

        def promise():
            try:
                outcome[0] = "landed" if self.gate.promise_restart(lease, ttl) else "refused"
            except Exception:
                outcome[0] = "unreachable"
            finally:
                done.set()

        if lane is not None:
            lane.finish(promise, before_yield=self._fence_local)
        else:
            threading.Thread(target=promise, daemon=True, name="restart-lease").start()
        finished = done.wait(timeout)
        result = outcome[0] if finished else "timed out"
        _log(self.home, f"restart lease: {result} ({time.monotonic() - started:.3f}s)")

    def start_lease_lane(self) -> None:
        """The running loom hands the gate and shuttle to their sole I/O owner.

        Standalone routers retain the synchronous driver (CLI and local
        lease probes); run() installs the lane before its first pass.
        """
        if self.gate is not None and self.lease_lane is None:
            from .leaselane import LeaseLane
            self._lane_authorized = (self.gate_lease is not None and
                                     self.gate.authorize(self.gate_lease))
            self._lane_caught_up = self.caught_up
            self._lane_graced = (self.gate_lease is not None and
                                 self.gate_lease.what in self.gate.graced)
            self._lane_contested = (self.gate_lease is not None and
                                    self.gate.contested(self.gate_lease.holder))
            self.lease_lane = LeaseLane(self.home, self.gate, self.shuttle)

    def _lane_has_grace(self) -> bool:
        return not self.gate.strict and self._lane_graced and not self._lane_contested

    def _gate_authorized(self) -> bool:
        if self.gate_lease is None:
            return False
        if self.lease_lane is None:
            return self.gate.authorize(self.gate_lease)
        return (self._lane_authorized and
                (self.gate.clock() < self.gate_lease.until - self.gate.margin or
                 self._lane_has_grace()))

    def _lane_tick(self, facts: list[Fact]) -> list[Fact]:
        lane = self.lease_lane
        expired = self.gate_lease is not None and not self._gate_authorized()
        for kind, result in lane.take():
            if kind == "yield":
                self._lane_authorized = False
                self._finish_outage(resume=False)
                self._fence_local()
                result.set()
                continue
            # A completed outage-grace answer preserves authorize()'s old
            # meaning even past the remote deadline. A late successful push
            # does not: with no grace answer, expiry still fences the loop.
            if expired and not (result.authorized and result.graced and
                                not result.contested and not self.gate.strict):
                facts = self._fence(facts, "expired")
                self._lane_discard = True
                expired = False
            if self._lane_discard or self._lane_release is not None:
                self._lane_discard = False
                continue
            old = self.gate_lease
            if self._outage_gen is not None:
                predecessor = result.predecessor
                if old is None and result.lease is not None and result.authorized:
                    if (predecessor is not None and predecessor.holder == self.home.install_id()
                            and predecessor.gen == self._outage_gen and not predecessor.released):
                        self._outage_successor = result.lease.gen
                    else:
                        self._finish_outage(resume=False)
                elif result.observed is not None and (
                        result.observed.gen > (self._outage_successor or self._outage_gen)
                        or result.observed.gen == self._outage_gen and result.observed.released):
                    self._finish_outage(resume=False)
            self._lane_authorized = result.authorized
            self._lane_graced = result.graced
            self._lane_contested = result.contested
            self._lane_caught_up = result.caught_up
            self.gate_lease = result.lease
            if old is not None and not self._gate_authorized():
                facts = self._fence(facts, "lost" if result.lease is None else "expired")
            elif self._gate_authorized():
                facts = self._recovered(facts)
            self.recovery_reason = 'inbox lease unavailable'
            if result.error is not None:
                from .health import where
                if isinstance(result.error, RuntimeError) and 'missing published facts' in str(result.error):
                    self.recovery_reason = 'ledger snapshot missing published facts'
                else:
                    self.recovery_reason = f'lease lane {type(result.error).__name__} {where(result.error)}'
                from .loom import _log
                _log(self.home, f"lease lane: {type(result.error).__name__}: {result.error}")
        if self.gate_lease is not None and not self._gate_authorized():
            self._lane_discard = lane.inflight
            facts = self._fence(facts, "expired")
        # A handover fences on the loop, then queues the release. It must
        # never be replaced by an acquisition while another job is in flight.
        if self._lane_release is not None:
            lease, to = self._lane_release
            if lane.submit(lease, self.gate_ttl, 1, release_to=to):
                self._lane_release = None
            return facts
        now = self.gate.clock()
        interval = self.gate_ttl / 3 if self.gate_lease is not None else GATE_POLL
        due = self._gate_at is None or now - self._gate_at >= interval
        sync_due = self._lane_sync_at is None or now - self._lane_sync_at >= GATE_POLL
        if not lane.inflight and (due or sync_due):
            # Reading the local generation is not git; gate.acquire's floor
            # still preserves generations established before leases were enabled.
            row = self.authority._read(self.authority._paths("router")[0])
            if lane.submit(self.gate_lease, self.gate_ttl, int(row["gen"]) + 1, operate=due):
                self._lane_sync_at = now
                if due:
                    self._gate_at = now
        return facts

    def _window(self) -> bool:
        if self.lease is None:
            return False
        return granting_window(
            self.clock(), self.lease.until,
            self.config.max_skew, self.config.margin,
        )

    def following(self) -> tuple[str, int] | None:
        """The other install's live inbox lease, as last observed by the lease lane.

        Never infer leadership from a run receipt: a follower has those too.
        This reads the cached lease only; the updater must not perform lease I/O.
        """
        if self.gate is None:
            return None
        current = self.gate.view("inbox")
        if (not current or current.get("expired") or current.get("released")
                or not current.get("holder") or current["holder"] == self.home.install_id()):
            return None
        return current["holder"], int(current["gen"])

    def armed(self) -> bool:
        """Authorize, then refuse the skew window. A false steps down now."""
        if self.lease is None or not self.granting or not self.caught_up:
            return False
        if self.gate is not None and not self._gate_authorized():
            self.granting = False
            return False
        if not self.authority.authorize(self.lease):
            self.lease = None
            self.granting = False
            self.caught_up = False
            return False
        if not self._window():
            self.granting = False
            return False
        return True

    def _keep(self, facts: list[Fact], kind: str, data: dict, fact_id: str) -> list[Fact]:
        from .loom import _record
        try:
            facts.append(_record(self.home, kind, data, fact_id))
        except LedgerConflict:
            pass
        return facts

    def _keep_nowait(self, facts: list[Fact], kind: str, data: dict, fact_id: str) -> list[Fact]:
        """Record a state-changing fact without waiting on the folder lock.

        Authority closes before this is called and the row is best effort:
        ``machines.name``, ``lease.fenced``, ``loom.degraded``,
        ``loom.recovered`` and ``lease.handed`` are re-derived on the next
        tick from state that survives a restart (the released local lease,
        the missing name, the open degraded streak, the unhanded prefer). A
        tick that waits on the lock never comes back to renew at the next
        stage (the 2026-12-07 failure by another door). Stored now: folded
        into ``facts``. Handed to a live writer lane: the spool carries it;
        not folded here. Folder lock held with no live writer: dropped and
        retried next tick. A conflicting id is ignored, as ``_keep`` does.
        """
        from .ledger import QUEUED, LockContended
        from .loom import _try_record
        try:
            recorded = _try_record(self.home, kind, data, fact_id)
        except LedgerConflict:
            return facts
        except LockContended:
            return facts
        if recorded is not QUEUED and facts is not None:
            facts.append(recorded)
        return facts

    def _router_row_visible(self, facts: list[Fact], gen: int) -> bool:
        """The ``router`` row for this generation is stored and visible in facts."""
        for fact in kind_facts(facts, "router"):
            if fact.kind != "router":
                continue
            try:
                if int(fact.data.get("gen", -1)) == gen:
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def _write_router_row(self, facts: list[Fact], lease) -> list[Fact]:
        """Record the lease generation's ``router`` row without waiting.

        The payload is the generation's identity only (install and gen), never
        a deadline: the deadline belongs to ``router.renewed``. One immutable
        payload and the stable id ``router:<gen>`` mean a retry after
        LockContended or a stalled writer is the same request the spool
        already holds, so the id-and-content dedup skips it instead of
        queueing another version. Until the row is visible in ``facts`` this
        generation grants nothing and stamps nothing. Stored now: folded into
        ``facts``. Handed to a live writer lane: queued, not folded here.
        Folder lock held with no live writer: dropped until the next tick.
        """
        from .ledger import QUEUED, LockContended
        from .loom import _try_record
        try:
            recorded = _try_record(self.home, "router", {
                "install": self.home.install_id(),
                "gen": lease.gen,
            }, f"router:{lease.gen}")
        except LedgerConflict:
            return facts
        except LockContended:
            return facts
        if recorded is not QUEUED and facts is not None:
            facts.append(recorded)
        return facts

    def _caught_up(self, facts: list[Fact], gen: int) -> bool:
        """Whether this generation may proceed.

        Locally the rule is only that the ``router`` row for ``gen`` is
        visible in facts, whoever wrote it and whatever came before: the
        visible row is what makes the local lease authority's generation
        real. Under the git lease, the previous holder's ledger, at the sha
        its lease carried, is in this install's folder for it (the lane's
        last answer with the lane, the shuttle fetch without)."""
        if self.gate is None:
            return self._router_row_visible(facts, gen)
        if self.lease_lane is not None:
            return self._lane_caught_up
        holder, sha = self.gate.prior.get("inbox", ("", ""))
        if self.shuttle.caught_up(holder, sha):
            return True
        self.shuttle._beat = None  # fetch now rather than at the next beat
        self.shuttle.sync(holding=True)
        return self.shuttle.caught_up(holder, sha)

    def _held_since(self, facts: list[Fact], gen: int) -> bool:
        """Every router gen from ``gen`` to the current one is this install's.

        A gen with no visible ``router`` fact may have been another
        install's, so it breaks the run.
        """
        mine = self.home.install_id()
        held: set[int] = set()
        for fact in kind_facts(facts, "router"):
            if fact.kind != "router" or fact.data.get("install") != mine:
                continue
            try:
                held.add(int(fact.data["gen"]))
            except (KeyError, TypeError, ValueError):
                continue
        return all(g in held for g in range(gen, self.lease.gen + 1))

    def _gate_tick(self, facts: list[Fact]) -> list[Fact]:
        """Renew or take the git inbox lease.

        A holder renews at most every ``gate_ttl / 3`` (60 s at the floor).
        A follower polls at most every ``GATE_POLL``. Losing the lease
        releases the local one at once, so ``speak`` steps down before the
        next send, and records ``lease.fenced`` and a ``loom.degraded``
        streak at step ``lease`` that taking it back closes.
        """
        if self.lease_lane is not None:
            facts = self._lane_tick(facts)
            return self._handover(facts) if self._gate_authorized() else facts
        ttl = self.gate_ttl
        now = self.gate.clock()
        interval = ttl / 3 if self.gate_lease is not None else GATE_POLL
        if self._gate_at is not None and now - self._gate_at < interval:
            if self.gate_lease is not None and not self.gate.authorize(self.gate_lease):
                return self._fence(facts, "expired")
            return facts
        self._gate_at = now
        if self.gate_lease is not None:
            renewed = self.gate.renew(self.gate_lease, ttl)
            if renewed is None or not self.gate.authorize(renewed):
                return self._fence(facts, "lost" if renewed is None else "expired")
            self.gate_lease = renewed
            return self._handover(facts)
        row = self.authority._read(self.authority._paths("router")[0])
        self.gate_lease = self.gate.acquire("inbox", self.home.install_id(), ttl,
                                            floor=int(row["gen"]) + 1)
        if self.gate_lease is not None:
            facts = self._recovered(facts)
        return facts

    def _lease_streak(self, facts: list[Fact]) -> Fact | None:
        from .health import open_streaks
        return next((f for f in open_streaks(facts, self.home.install_id())
                     if f.data.get("step") == "lease"), None)

    def _recovered(self, facts: list[Fact]) -> list[Fact]:
        streak = self._lease_streak(facts)
        if streak is None:
            return facts
        install = self.home.install_id()
        return self._keep_nowait(facts, "loom.recovered", {
            "install": install, "step": "lease", "since": streak.data["since"],
            "count": 1, "last": streak.data.get("error", ""),
        }, streak.id.replace("loom.degraded:", "loom.recovered:", 1))

    def _handover(self, facts: list[Fact]) -> list[Fact]:
        """The newest ``machines.prefer`` names another install and this one
        has not handed for it: step down, then release inbox to that install.

        ``lease.handed`` is written before the release so its ledger rides
        the push; it is what ``_fenced`` reads, so the seated bodies leave
        without a degraded streak.
        """
        prefers = kind_facts(facts, "machines.prefer")
        if not prefers:
            return facts
        prefer = prefers[-1]
        to, install = prefer.data.get("install"), self.home.install_id()
        handed = f"lease.handed:{prefer.id}"
        if not to or to == install or any(f.id == handed for f in kind_facts(facts, "lease.handed")):
            return facts
        lease = self.gate_lease
        self._finish_outage(resume=False)
        self._step_down()
        facts = self._keep_nowait(facts, "lease.handed", {
            "install": install, "gen": lease.gen, "prefer": prefer.id, "to": to,
        }, handed)
        if self.lease_lane is not None:
            self._lane_release = (lease, to)
        else:
            self.gate.release(lease, preferred=to, ttl=self.gate_ttl)
        return facts

    def _step_down(self) -> None:
        self.gate_lease = None
        self._gate_at = None
        self._lane_authorized = False
        self._fence_local()

    def _fence_local(self) -> None:
        """Close outward authorization before publishing a shared release."""
        if self.lease is not None:
            self.authority.release(self.lease)
        self.lease = None
        self.granting = False
        self.caught_up = False

    def _begin_outage(self, facts: list[Fact], gen: int) -> None:
        from . import outage_hold
        from .bodies import fact_for, state_of

        self._outage_gen = gen
        install = self.home.install_id()
        pins = computer_pins(facts, main_snapshot(self.home))
        for thread, (strand, body_gen) in fold(facts).holder.items():
            if install_of(strand) != install or pins.get(thread) is not None:
                continue
            start = fact_for(facts, "body.started", strand, body_gen)
            if (start is None or start.data.get("shell") not in outage_hold.SHELLS
                    or state_of(facts, strand, body_gen).name != "running"):
                continue
            room = self.home.room(strand)
            if not (room / "port").is_dir():
                continue
            existing = outage_hold.read(room)
            if existing.get("gen") == body_gen and existing.get("state") == "end":
                continue
            outage_hold.record(room, body_gen, "hold")
            self._outage_rooms[room] = body_gen

    def _finish_outage(self, *, resume: bool) -> None:
        from . import outage_hold

        for room, gen in self._outage_rooms.items():
            current = outage_hold.read(room)
            if current.get("gen") != gen or current.get("state") != "hold":
                continue
            if resume:
                outage_hold.clear(room)
            else:
                outage_hold.record(room, gen, "end")
        self._outage_rooms.clear()
        self._outage_gen = self._outage_successor = None

    def _fence(self, facts: list[Fact], why: str) -> list[Fact]:
        gen = self.gate_lease.gen if self.gate_lease else 0
        self._step_down()
        if self._outage_gen is not None:
            self._finish_outage(resume=False)
        elif why == "expired" and gen and self.lease_lane is not None:
            self._begin_outage(facts, gen)
        install = self.home.install_id()
        facts = self._keep_nowait(facts, "lease.fenced", {
            "install": install, "gen": gen, "why": why,
        }, f"lease.fenced:{install}:{gen}:{why}")
        if self._lease_streak(facts) is None:
            from .health import _iso
            since = _iso(time.time())
            facts = self._keep_nowait(facts, "loom.degraded", {
                "install": install, "step": "lease", "error": f"fenced: inbox gen {gen} {why}",
                "where": "", "since": since,
            }, f"loom.degraded:{install}:lease:{since}")
        return facts

    def begin_tick(self, facts: list[Fact]) -> list[Fact]:
        self._tick_facts = facts
        from .installs import display_name
        name = display_name(self.config)
        names = [f for f in kind_facts(facts, "machines.name")
                 if f.data.get("install") == self.home.install_id()]
        if not names or names[-1].data.get("name") != name:
            facts = self._keep_nowait(facts, "machines.name", {
                "install": self.home.install_id(), "name": name,
            }, f"machines.name:{self.home.install_id()}:{len(names)}:{name}")
        if self.gate is not None:
            facts = self._gate_tick(facts)
            if self.lease_lane is None:
                self.shuttle.sync(holding=self.gate_lease is not None)
            from .health import open_streaks
            required = self.gate.refusals.get("inbox")
            if required is None:
                self._protocol_refusal = None
                for streak in open_streaks(facts, self.home.install_id()):
                    if (streak.data.get("step") == "lease-protocol"
                            and self.gate.protocol >= int(streak.id.rsplit(":", 1)[1])):
                        facts = self._keep_nowait(facts, "loom.recovered", {
                            "install": self.home.install_id(), "step": "lease-protocol",
                            "since": streak.data["since"], "count": 1,
                            "last": streak.data.get("error", ""),
                        }, streak.id.replace("loom.degraded:", "loom.recovered:", 1))
            if self.gate_lease is None:
                required = self.gate.refusals.get("inbox")
                if required is not None:
                    install = self.home.install_id()
                    if self._protocol_refusal is None or self._protocol_refusal[0] != required:
                        self._protocol_refusal = (required, datetime.now(timezone.utc).isoformat())
                    if not any(f.data.get("step") == "lease-protocol"
                               for f in open_streaks(facts, install)):
                        facts = self._keep_nowait(facts, "loom.degraded", {
                            "install": install, "step": "lease-protocol",
                            "since": self._protocol_refusal[1], "where": "runtime/router.py:begin_tick",
                            "error": f"This computer needs a brnrd update: shared lease requires protocol {required}; this build supports {self.gate.protocol}. It will stay a follower, even if no leader remains.",
                        }, f"loom.degraded:{install}:lease-protocol:{required}")
                    from .loom import notice
                    notice(self.home, facts, "degraded", f"lease-protocol:{install}:{required}",
                           f"Computer {install} needs a brnrd update: shared lease requires protocol {required}; this build supports {self.gate.protocol}.",
                           "Update this computer. It stays a follower even if no leader remains.",
                           thread=self.home.main_thread())
                return facts
            if self._gate_authorized():
                # A recovered row dropped under contention is re-derived every
                # tick the gate lease is authorized while the streak is open.
                facts = self._recovered(facts)
            if self.lease is None or self.lease.gen != self.gate_lease.gen:
                return self._acquire(facts, gen=self.gate_lease.gen)
            if not self.caught_up:
                self.caught_up = self._caught_up(facts, self.lease.gen)
        if self.lease is None:
            return self._acquire(facts)
        ttl = self._local_ttl()
        if ttl <= 0:
            return self._fence(facts, "expired")
        renewed = self.authority.renew(self.lease, ttl)
        if renewed is None:
            self.lease = None
            self.granting = False
            self.caught_up = False
            # The git lease owns the generation, including recovery from a
            # local expiry. Bumping locally makes every later git-gen acquire
            # fail until the remote generation catches up.
            return self._acquire(facts, gen=self.gate_lease.gen if self.gate_lease else None)
        self.lease = renewed
        if not self._router_row_visible(facts, self.lease.gen):
            facts = self._write_router_row(facts, self.lease)
        if self.gate is None:
            # The local grant rule, evaluated every tick: the visible row for
            # this generation, whoever wrote it and whatever came before.
            self.caught_up = self._router_row_visible(facts, self.lease.gen)
        facts = self._mark_renewed(facts)
        self.granting = (self._router_row_visible(facts, self.lease.gen)
                         and self.caught_up and self._window())
        if self.granting and self._outage_successor == self.lease.gen:
            self._finish_outage(resume=True)
        return facts

    def keep(self) -> None:
        """Renew a lease already held, from a point the loop has just got past.

        ``begin_tick`` renews once a tick, and a tick on a swapping machine ran
        nine minutes (2026-12-07): the lease lapsed under a live loom and every
        send to a person was refused. Called between stages, bodies, threads and
        loop steps, never from a timer, so a loom that hangs inside one of them
        stops renewing and expires as a dead one does. With the lease lane,
        this drains completed I/O and records its outcome against the current
        pass's facts; it never waits for the worker. Without the lane a loss
        closes local authority and the next ``begin_tick`` records the fence.
        """
        if self.lease_lane is not None:
            self._gate_tick(self._tick_facts)
        if self.lease is None:
            return
        if self.gate is None:
            if self.lease.until - self.clock() > float(self.config.router_ttl) * 2 / 3:
                return
        else:
            if self.lease_lane is not None:
                if self.lease.until - self.clock() > float(self.config.router_ttl) * 2 / 3:
                    return
                ttl = self._local_ttl()
                if ttl > 0 and self._gate_authorized():
                    self.lease = self.authority.renew(self.lease, ttl) or self.lease
                return
            if (self.gate_lease is None or self._gate_at is None
                    or self.gate.clock() - self._gate_at < self.gate_ttl / 3):
                return
            self._gate_at = self.gate.clock()
            renewed = self.gate.renew(self.gate_lease, self.gate_ttl)
            if renewed is None or not self.gate.authorize(renewed):
                self._gate_at = None  # the next begin_tick asks again, and fences
                self.granting = False
                if self.lease is not None:
                    self.authority.release(self.lease)
                return
            self.gate_lease = renewed
        # A cooperative handback inside the renew has already dropped the local lease.
        if self.lease is None:
            return
        ttl = self._local_ttl()
        if ttl > 0:
            self.lease = self.authority.renew(self.lease, ttl) or self.lease

    def _local_ttl(self) -> float:
        ttl = float(self.config.router_ttl)
        if (self.gate is not None and (self.gate.strict or
                (self.lease_lane is not None and not self._lane_has_grace()))
                and self.gate_lease is not None):
            ttl = min(ttl, self.gate_lease.until - self.gate.margin - self.gate.clock())
        return ttl

    def _acquire(self, facts: list[Fact], gen: int | None = None) -> list[Fact]:
        ttl = self._local_ttl()
        if ttl <= 0:
            return self._fence(facts, "expired")
        acquired = self.authority.acquire(
            "router", self.home.install_id(), ttl, gen=gen,
        )
        if acquired is None:
            self.lease = None
            self.granting = False
            self.caught_up = False
            return facts
        self.lease = acquired
        self._renew_bucket = self._bucket()
        if not self._router_row_visible(facts, acquired.gen):
            facts = self._write_router_row(facts, acquired)
        self.caught_up = self._caught_up(facts, acquired.gen)
        # An unrecorded generation grants nothing and stamps nothing: the
        # lease is held and renewed, but granting waits until its router row
        # is stored and visible in facts.
        self.granting = (self._router_row_visible(facts, acquired.gen)
                         and self.caught_up and self._window())
        if self.granting and self._outage_successor == acquired.gen:
            self._finish_outage(resume=True)
        return facts

    def _bucket(self) -> int:
        width = self.config.router_ttl / 3
        if width <= 0:
            width = self.config.router_ttl or 1
        return int(self.clock() // width)

    def _mark_renewed(self, facts: list[Fact]) -> list[Fact]:
        if self.lease is None:
            return facts
        bucket = self._bucket()
        if bucket == self._renew_bucket:
            return facts
        if not self._router_row_visible(facts, self.lease.gen):
            # Never a heartbeat for a generation whose router row is not in
            # facts: the live lane drains by content hash, so a renewal could
            # be stored ahead of the authority row it renews.
            return facts
        from .ledger import QUEUED, LockContended
        from .loom import _try_record
        try:
            recorded = _try_record(self.home, "router.renewed", {
                "install": self.home.install_id(),
                "gen": self.lease.gen,
                "until": self.lease.until,
            }, f"router.renewed:{self.home.install_id()}:{self.lease.gen}:{bucket}")
        except LedgerConflict:
            self._renew_bucket = bucket
            return facts
        except LockContended:
            # Dropped for this tick, not waited on: the bucket stays unspent,
            # so the next tick tries the same id again. It grants nothing:
            # renewals.py keeps this row outside authority, and the local
            # lease was renewed above through authority.renew.
            return facts
        self._renew_bucket = bucket
        if recorded is not QUEUED and facts is not None:
            facts.append(recorded)
        return facts

    def route(self, facts: list[Fact], bodies: dict, default: tuple[str, str]) -> list[Fact]:
        """The inbox holder grants every thread not pinned to another install.

        An install that does not hold inbox grants only the threads pinned to
        it (``machines.pin``), whoever leads: a pinned thread waits for its
        machine and never fails over.
        """
        holding = self.armed()
        if not holding and self.gate is None:
            return facts
        from .loom import _closures, _policy, _start, body_alive, notice

        home = self.home
        install = home.install_id()
        ours = (None, install) if holding else (install,)
        inventory = main_snapshot(home)
        pins = computer_pins(facts, inventory)
        if holding:
            from .presence import notify_waiting
            notify_waiting(home, facts, self.gate, inventory, pins, install)
        threads = [t for t in _routable(home, facts) if pins.get(t) in ours]
        if not threads and not holding:
            return facts
        armed = self.armed if holding else (lambda: True)
        from .loom import CONTINUE_REFRESHING, _commands
        refreshing = {thread for thread in threads
                      if CONTINUE_REFRESHING in _commands(home, facts, thread, default, authorize=armed)}
        facts = _closures(home, facts, threads)
        from .lifecycle import CLOSED, landed_reader
        pending = []
        state = fold(facts)
        read_thread = landed_reader(home)
        # main and the mail are read once for the pass, the mail again only after an append.
        main, mail, mailed = None, {}, None
        for thread in threads:
            if holding:
                self.keep()
                if self.lease is None:
                    break
            if thread in refreshing or read_thread(thread).get("status") in CLOSED:
                continue
            # armed() takes the lease's lock: asked before each write, not for every thread a tick passes over.
            if thread in state.holder:
                if holding:
                    if not armed():
                        break
                    facts = self._release_abandoned(facts, thread, body_alive)
                state = fold(facts)
                if thread in state.holder:
                    continue
            if mailed != len(facts):
                main = main if main is not None else main_snapshot(home)
                mailed, mail = len(facts), mail_by_thread(facts, main)
            letters = [f for f in mail.get(thread, ()) if not f.data.get("notice")]
            from .loom import _auth_block, _wake_choice
            auth = _auth_block(facts, thread, install)
            if not letters and not _wake_choice(facts, thread) and not (auth and auth.get("command")):
                continue
            if not armed():
                break
            if self._home_retry_waiting(facts, thread):
                continue
            target = readme_for(home, thread)
            if target and target != self.config.name:
                self._refused(facts, thread, letters, "for-other", "for: other brnrd",
                              f"thread {thread} says `for: {target}`, and this loom is "
                              f"{self.config.name or '(unnamed)'}: it never runs here",
                              "words for a person go to the reply address on their letter; "
                              "to run the thread here, empty its `for:`")
                continue
            from .adapters import RepoSeatError, fall_down, repos as seat_repos, seat_text
            from .repos import AuthorError, require_body_author
            try:
                text = seat_text(home, thread)
                from .adapters import PIN_FALLBACK, SEAT_PIN, resolve_seat, seat_body
                shell, core, source, tank = resolve_seat(home, facts, thread, default, text)
                fallback = source.startswith(PIN_FALLBACK)
                explicit = fallback or source in {"wake word", "continue command"} or source.startswith("chosen by brnrd")
                if auth and (shell == "claude" or (auth["command"] and not explicit)):
                    if not fallback and source != "wake word" and time.time() < auth["retry_at"]:
                        continue
                    # A retry of the same pin belongs to its startup streak.
                    retry_pin = source == SEAT_PIN and core == auth["core"] and not auth["command"]
                    if not explicit and not retry_pin:
                        shell, core, source, tank = "claude", auth["core"], "login recovery", ""
                choice = (shell, core)
                if (not fallback and tank not in {"key", "native"}
                        and source not in {"wake word", "continue command", "quota recovery", "API credits", "login recovery", SEAT_PIN}
                        and not source.startswith("back on the plan")):
                    # An unpinned body: another body's plan first, its own key tank
                    # only when no plan in the person's order can run.
                    from .adapters import next_for_dry_plan
                    if not _can_run(home, choice[0]):
                        def other_plan(choice=choice):
                            fallen = fall_down(home, choice, lambda name: _can_run(home, name))
                            return fallen if fallen != choice else None
                        found = next_for_dry_plan(home, choice[0], choice[1], pinned=False, other=other_plan)
                        if found:
                            choice = (found[0], found[1])
                            source = ("API credits" if found[2] == "api-credits"
                                      else f"body order after {source}")
                declared = seat_repos(text, home)
                require_body_author(home)
            except (ValueError, OSError) as exc:
                told = thread
                if isinstance(exc, RepoSeatError):
                    hint = (f"correct the repo lines in threads/{thread}/seat "
                            "(a URL, a path from /, or a library name) and land it")
                    # No body runs in a thread its seat refuses: the opener hears it.
                    opener = str(main_snapshot(home).get(thread, {}).get("opened-by") or "")
                    if opener.startswith("thread:") and home.routable(opener[len("thread:"):]):
                        told = opener[len("thread:"):]
                elif isinstance(exc, AuthorError) and exc.enrolled:
                    hint = "choose an author that is not an enrolled person"
                elif isinstance(exc, AuthorError):
                    hint = "set author in loom/config.toml to Name <email>"
                else:
                    hint = "correct its body: shell or shell/core choice, optionally @plan, @native or @key"
                notice(home, facts, "body", thread, f"thread {thread}: {exc}",
                       hint, thread=told)
                continue
            if choice[0] == "fake" and _policy(home, thread) is None:
                self._refused(facts, thread, letters, "no-policy", "fake adapter has no policy",
                              f"thread {thread} runs the fake adapter, which has no policy here",
                              "give the thread a policy or another body")
                continue
            if not armed():
                break
            from .loom import _next_gen, _record
            strand = f"s-{home.install_id()}-{mint(6)}"
            gen = _next_gen(facts, thread)
            data = {
                "thread": thread, "strand": strand, "gen": gen,
                "install": install, "router_gen": self.lease.gen if holding else _newest_router(facts),
                "shell": choice[0], "core": choice[1], "repos": declared, "body_source": source,
                **({"tank": tank} if tank else {}),
            }
            if source in {"wake word", "continue command"}:
                for fact in reversed(kind_facts(facts, "lease", "letter.disposed")):
                    if fact.kind == "lease" and fact.data.get("thread") == thread:
                        break
                    command = next((d for d in fact.data.get("dispositions", ())
                                    if d.get("thread") == thread and d.get("body") == body_label(*choice, tank)), None)
                    if command:
                        data["wake_letter"] = command["id"].removesuffix("#wake")
                        if command.get("remember_body"):
                            data["remember_body"] = True
                        if command.get("probe_core"):
                            data["probe_core"] = True
                        break
            if thread == home.main_thread():
                data["configured_pin"] = seat_body(text)
                if (fallback or source in {SEAT_PIN, "quota recovery"}) and tank in {"", "plan"}:
                    data["remember_body"] = True
            if pins.get(thread) == install:
                # Counts whatever router leads: only the pinned install grants it.
                data["pin"] = install
            parent = heir_of(home, facts, letters, thread, gen)
            if parent:
                data["parent"] = parent
            try:
                stored = _record(home, "lease", data, attempt_fact_id("lease", thread, gen, strand))
            except LedgerConflict:
                continue
            facts.append(stored)
            pending.append((strand, thread, gen, choice, declared))
        # Clone/start is slow under load; doing it inside the grant loop burned
        # the skew window so later threads never got a lease this generation.
        for strand, thread, gen, choice, declared in pending:
            if holding:
                self.keep()
            facts = _start(home, strand, thread, gen, bodies, facts, choice,
                           repos=declared, reader=_compact_reader(facts, self) or self.reader,
                           lane=getattr(self, "start_lane", None))
        if not holding or not self.armed():
            return facts
        facts = self._unrouted(facts, set(threads))
        return facts

    def _home_retry_waiting(self, facts, thread) -> bool:
        """Retry a refused home when self changes, or after ten minutes.

        Persist the failed revision in the attempt, so restarts and router
        handoffs obey the same bound. The fallback covers repairs outside self.
        """
        for fact in reversed(kind_facts(facts, "attempt.ended")):
            if fact.kind != "attempt.ended" or fact.data.get("thread") != thread:
                continue
            dispositions = fact.data.get("dispositions", ())
            blocked = {d["id"] for d in dispositions
                       if d.get("reason") == "home-caused failure"}
            if not blocked:
                return False
            revision = fact.data.get("evidence", {}).get("self_revision")
            if not revision or (datetime.now(timezone.utc) - _when(fact)).total_seconds() >= 600:
                return False
            from .selfrepo import SelfError
            from .lifecycle import main_tip
            try:
                current = main_tip(self.home.root / "self")
            except (SelfError, OSError):
                return True
            return current == revision
        return False

    def _release_abandoned(self, facts, thread: str, body_alive) -> list[Fact]:
        held = holder(facts, thread)
        if held is None or self.lease is None:
            return facts
        strand, gen = held
        if body_alive(self.home.room(strand)):
            return facts
        owner = install_of(strand)
        own = owner == self.home.install_id()
        if not (owner and not own and install_silent(facts, owner, self.config.router_ttl)):
            return facts
        from .loom import _ingest, _end_attempt, _drained
        from .lifecycle import read_thread, CLOSED
        facts = _ingest(self.home, facts, self.config.router_ttl)
        state = fold(facts)
        shown = state.shown.get(strand, set())
        letters = [f for f in letters_for(facts, main_snapshot(self.home), thread) if f.id in shown]
        reincarnated = any(f.kind == 'reincarnate' and f.data.get('strand') == strand and f.data.get('gen') == gen
                     for f in state.accepted)
        cause = ('reincarnated' if reincarnated else 'settled' if read_thread(self.home, thread).get('status') in CLOSED
                 else 'failed' if letters else 'idle')
        facts = _end_attempt(self.home, facts, strand, thread, gen, None, letters, cause,
                             "holding install went silent", failure_origin="home", repair_thread=thread,
                             await_repair=False)
        facts = _drained(self.home, facts, strand, thread, gen)
        return self._keep(facts, "released", {
            "thread": thread, "strand": strand, "gen": gen,
            "why": "holder gone", "install": self.home.install_id(),
            "router_gen": self.lease.gen,
        }, attempt_fact_id("released", thread, gen, strand))

    def _refused(self, facts: list[Fact], thread: str, letters: list[Fact], kind: str,
                 reason: str, what: str, can: str) -> None:
        """Letters this loom will not run: each writer is told, never left believing it landed."""
        from .loom import notice
        writers = sender_threads(facts)
        dispositions = []
        for letter in letters:
            data = {"id": letter.id, "outcome": "operator", "reason": reason}
            target = writers.get(str(letter.data.get("from", ""))) or self.home.main_thread()
            if target != thread and self.home.routable(target):
                successor = notice(self.home, facts, kind, letter.id,
                                   f"your letter {letter.id} was not delivered: {what}", can,
                                   thread=target, about=letter, stands=True, draft_only=True)
                if isinstance(successor, Fact):
                    data.update(outcome="done", successor=successor.data)
            dispositions.append(data)
        self._keep(facts, "letter.disposed", {"dispositions": dispositions},
                   f"{kind}:{thread}:{letters[-1].id}")

    def _heal_home(self, facts: list[Fact], known: set[str]) -> bool:
        """Put the home thread back on main when an unroutable letter needs it.

        True when main now holds it. A failure is retried at most once a
        minute and logged for the operator, who fixes it with ``brnrd setup``.
        """
        from .loom import _log
        from .selfrepo import SelfError, heal_home_thread
        if HOME_THREAD in known:
            return True
        if not any(f.action == "unroutable" for f in active_owners(facts, main_snapshot(self.home))):
            return False
        now = self.clock()
        if now - getattr(self, "_healed_at", float("-inf")) < 60:
            return False
        self._healed_at = now
        try:
            sha = heal_home_thread(self.home.root)
        except (SelfError, OSError) as exc:
            _log(self.home, f"home thread missing from main and not restored ({exc}); "
                            "letters are held: run `brnrd setup` again")
            return False
        self._keep(facts, "self.healed", {"thread": HOME_THREAD, "commit": sha},
                   f"self.healed:{sha}")
        _log(self.home, f"home thread {HOME_THREAD} was missing from main; restored at {sha}")
        known.add(HOME_THREAD)
        return True

    def _unrouted(self, facts: list[Fact], known: set[str]) -> list[Fact]:
        """Materialize the table's climb/invalid-address decision atomically."""
        from .loom import notice
        homed = self._heal_home(facts, known)
        for fate in active_owners(facts, main_snapshot(self.home)):
            if fate.action not in {"climb", "unroutable"}:
                continue
            letter = fate.letter
            if fate.action == "climb":
                kind, target = "climbed", fate.thread
                what = f"letter {letter.id} to closed thread {letter.data.get('to', '').removeprefix('thread:')} climbed here"
            else:
                kind, target = "unroutable", HOME_THREAD
                target = target if target in known else None
                what = f"letter {letter.id} addressed to {letter.data.get('to')!r}, which is not a thread on main"
            if not target and not homed:
                # No thread on main can hold it and the loom could not put
                # one back: the letter waits for the home thread, and its chat
                # hears so once, with nothing asked of whoever is writing.
                channel = reply_channels(facts, self.home).get(letter.id)
                if channel:
                    notice(self.home, facts, "held", channel, "Got it.",
                           "I'm still being set up, so I'll hold on to this "
                           "and answer as soon as I'm ready.",
                           about=letter, channel=channel)
                continue
            data = {"id": letter.id, "outcome": "operator", "reason": fate.reason}
            successor = None
            if target:
                successor = notice(self.home, facts, kind, letter.id, what,
                                   str(letter.data.get('body') or ''),
                                   thread=target, about=letter, stands=True, draft_only=True)
            if isinstance(successor, Fact):
                data.update(outcome="done", successor=successor.data)
            self._keep(facts, "letter.disposed", {"dispositions": [data]},
                       f"letter.disposed:{letter.id}")
        return facts

    def speak_out(self, facts: list[Fact]) -> list[Fact]:
        speaker = getattr(self, "speaker", None)
        if speaker is not None:
            # What the speech hand finished since the last pass, said to the drafting thread.
            stepped = False
            for (fact, key, to, interview, person, thread), result in speaker.done():
                # done() hands each result once: record them all, then stop if one stepped down.
                stepped = self._spoken(facts, fact, key, to, interview, person, thread, result) or stepped
            if stepped:
                return facts
        if not self.armed() or self.lease is None:
            return facts
        from .loom import notice
        state = fold(facts)
        threads = sender_threads(facts)
        table = letter_owners(facts, main_snapshot(self.home))
        for fate in active_owners(facts, main_snapshot(self.home)):
            if fate.owner != "channel":
                continue
            fact = fate.letter
            to = fact.data.get("to")
            if fact.kind != "letter" or not is_channel(to):
                continue
            key = str(fact.data.get("id") or "")
            if not key or key not in table or table[key].owner != "channel":
                continue
            if speaker is not None and speaker.busy(key):
                continue
            # Recheck authority immediately before a pending send, not for
            # every historical fact (including already delivered letters).
            if not self.armed() or self.lease is None:
                return facts
            thread = threads.get(fact.by.removeprefix("strand:"))
            from .connector_ownership import allowed, problem
            instance = str(to).removeprefix('channel:').split('/', 1)[0]
            if not allowed(self.home, instance, self.armed):
                notice(self.home, facts, 'connector-unavailable', key,
                       f'your draft {key} to {to} is waiting: ' +
                       (problem(self.home, instance) or 'current lease authority is unavailable'),
                       'restore connector ownership and lease authority; the draft remains pending',
                       thread=thread, passive=True)
                continue
            raw = fact.data.get("router_gen")
            try:
                grant = int(raw)
            except (TypeError, ValueError):
                continue
            if grant < self.lease.gen and self._held_since(facts, grant):
                # Every router since the draft was this install: the same
                # speaker, so the draft is sent under the current gen.
                grant = self.lease.gen
            if grant != self.lease.gen:
                if grant < self.lease.gen:
                    self._tell(facts, fact, key, to, thread, "stale-speech", "was not sent: it was drafted under router "
                               f"gen {grant} and a new router (gen {self.lease.gen}) took over", FRESH)
                continue
            interview = person = None
            try:
                body = str(fact.data.get("body") or "")
                context = {k: str(fact.data[k]) for k in ("from", "clean", "edit", "attach") if k in fact.data}
                if fact.data.get("refs"):
                    context["refs"] = " ".join(fact.data["refs"])
                from .home import channel_parts
                _instance, native = channel_parts(str(to), self.home)
                if native is not None:
                    from .connector import person_dm
                    if person_dm(self.home, str(to)) is None:
                        self._tell(facts, fact, key, to, thread, "speech-refused",
                                   "was refused: that is not a known person's direct chat", FRESH)
                        continue
                    body = f"{_header(state, fact, facts, home=self.home)}\n\n{body}"
                    from .firstword import pending
                    person = person_dm(self.home, str(to)).removeprefix("person:")
                    interview = pending(facts, person)
                    if interview:  # once, on the first message after setup saw the person's first word
                        body = f"{body}\n\n{interview}"
                    event_id = _answers_event(state, fact)
                    from .project import reply_channels
                    if event_id and reply_channels(facts).get(fact.data.get("re")) == to:
                        context["re"] = event_id
                # The chat reads words; the ledger letter keeps its ids and links,
                # and a reply binds by the platform receipt and those links.
                from .plain import for_person
                body = for_person(body)
                lease = self.lease
                # Inline, the send steps the router down itself, as it always has; on the
                # hand's thread it only checks, and the loop's next armed() steps down.
                authorize = self.armed if speaker is None else functools.partial(self._may_speak, lease)
                call = functools.partial(speak, self.home, lease, key, body, channel=str(to), context=context,
                                         authorize=authorize)
                if speaker is not None:
                    # The send leaves the loop; its outcome is recorded on a later pass.
                    speaker.submit(key, call, (fact, key, to, interview, person, thread))
                    continue
                result = call()
            except Exception as exc:
                result = exc
            if self._spoken(facts, fact, key, to, interview, person, thread, result):
                return facts
        return facts

    def _may_speak(self, lease: Lease) -> bool:
        """``armed`` for a send in flight, without its stepping down, which the loop's next
        pass does: the speech hand reads the router from its own thread and writes nothing."""
        if self.lease is None or self.lease.gen != lease.gen or not self.granting or not self.caught_up:
            return False
        if self.gate is not None and not self._gate_authorized():
            return False
        return self.authority.authorize(lease) and self._window()

    def _tell(self, facts, fact: Fact, key: str, to, thread, kind: str, what: str, can: str) -> None:
        """A send that did not go, said to the thread that drafted it; the draft is never resent."""
        from .loom import notice
        # A loom-authored failure has no replying body to repair its send.
        if is_notice(fact) and key.startswith("loom/failed-message-"):
            self._keep(facts, "letter.disposed", {"dispositions": [{
                "id": key, "outcome": "operator", "reason": f"{kind}: {what}",
            }]}, f"letter.disposed:{key}")
            return
        successor = notice(self.home, facts, kind, key,
               f"your message {key} to {to} {what}", can,
               thread=thread, about=fact, stands=True, draft_only=True)
        if isinstance(successor, Fact):
            self._keep(facts, "letter.disposed", {"dispositions": [{
                "id": key, "outcome": "done", "reason": kind,
                "successor": successor.data,
            }]}, f"letter.disposed:{key}")

    def _spoken(self, facts, fact: Fact, key: str, to, interview, person, thread, result) -> bool:
        """Record one send's outcome; True when the router stepped down and speaking ends."""
        from .loom import _log, notice
        if isinstance(result, BaseException):
            why = f"was refused: {type(result).__name__}: {result}"
            self._tell(facts, fact, key, to, thread, "speech-refused", why, FRESH)
            _log(self.home, f"speech {key} {why}")
            return False
        status, speech, unsure = result
        if status == "sent" and interview:
            from .firstword import offered
            facts.append(offered(self.home, person, key))
        if status == "not-sent":
            self._tell(facts, fact, key, to, thread, "speech-refused", f"was not sent: {speech.data['reason']}", FRESH)
        carried = speech.data.get("attach") if speech is not None else None
        if status == "sent" and carried and not carried["sent"]:
            # The text reached the person; the file did not. Only the
            # drafting thread can send it again or link it instead.
            notice(self.home, facts, "file-refused", key,
                   f"your message {key} to {to} went, but its file {carried['name']} "
                   f"did not: {carried['why']}",
                   "send the file again if it still matters, or link it; the text is not resent",
                   thread=thread, about=fact, passive=True)
        if unsure:
            self._tell(facts, fact, key, to, thread, "maybe-sent", "may or may not have arrived: letter "
                       f"{', '.join(unsure)} was attempted and no receipt came back", FRESH)
        if speech is not None:
            facts.append(speech)
        if status == "stepped-down":
            self.granting = False
            return True
        return False


FRESH = "send a fresh message if it still matters; this one is never sent again"


LOOM_HEADER = "⌁ loom: an automatic notice, not the resident"


def _header(state, letter: Fact, facts: list[Fact] | None = None, *, home: Home | None = None) -> str:
    """The face the body decided, its thread, and the fact the loom last proposed on.

    No decided face is the resting one; strand ids stay in the ledger. Faces
    and proposals read the raw ``facts``: a ``pr.merged`` is never folded in.
    """
    from .faces import faces, voice
    if letter.data.get("from") == "loom":
        # A notice is the loom's own words, never the resident's (w-nw1m5avc70qm).
        return LOOM_HEADER
    strand = letter.by.removeprefix("strand:")
    lease = next((f for f in reversed(state.accepted)
                  if f.kind == "lease" and f.data["strand"] == strand
                  and (letter.data.get("gen") is None or f.data["gen"] == letter.data["gen"])), None)
    if lease is None:
        return f"{REST_FACE} ⌁"
    thread, gen = lease.data["thread"], lease.data["gen"]
    facts = state.accepted if facts is None else facts
    decided = faces(facts).get(thread, {})
    face = decided["face"] if decided.get("strand") == strand else REST_FACE
    said = voice(facts, strand, gen, thread)
    machine = ""
    if home is not None:
        here = home.install_id()
        known = {here} | {str(f.data["install"]) for f in facts
                          if f.kind in {"router", "router.renewed", "loom.started", "machines.name", "lease"}
                          and f.data.get("install")}
        folder = home.root / "ledger" / "facts"
        if folder.is_dir():
            known.update(p.name for p in folder.iterdir() if p.is_dir())
        if len(known) > 1:
            from .installs import display_name
            from .presence import names
            known_names = names(facts)
            origin = lease.data.get("install") or (lease.by.removeprefix("loom:") if lease.by.startswith("loom:") else None)
            sender_name = known_names.get(here, display_name(load_config(home.root)))
            origin_name = known_names.get(origin, str(origin or sender_name))
            machine = f" · {origin_name}"
            if origin and origin != here:
                machine += f" · sent through {sender_name}"

    return f"{face} ⌁ [ {thread}{machine} ]" + (f" · {said}" if said else "")


def _answers_event(state, letter: Fact) -> str | None:
    """The transport id of the inbound letter this letter answers."""
    re_id = letter.data.get("re")
    for fact in state.accepted:
        if fact.kind == "letter" and fact.data.get("id") == re_id:
            cites = str(fact.data.get("cites") or "")
            if cites.startswith("source:"):
                return cites.split(":", 2)[2]
    return None


def _newest_router(facts: list[Fact]) -> int | None:
    gens = [int(f.data.get("gen") or 0) for f in kind_facts(facts, "router")]
    return gens[-1] if gens else None


def _routable(home: Home, facts: list[Fact]) -> list[str]:
    return sorted(main_snapshot(home))


def _can_run(home, shell: str) -> bool:
    """Is ``shell`` installed here, with fuel above the floor (or none read yet)?

    Plan fuel only: a dry body whose key tank could pay is chosen by
    ``adapters.next_for_dry_plan`` after every body's plan in the order is tried."""
    from .providers import installed
    from .usage import dry_until
    return installed(home, shell) and dry_until(home, shell) is None


def _compact_reader(facts, router=None):
    """The reader a compact route passes into ``_start``: refresh returns the
    shared facts already current, never a full ledger read."""
    from .routerviews import CompactReader, SharedFacts
    return CompactReader(facts, router=router) if isinstance(facts, SharedFacts) else None
