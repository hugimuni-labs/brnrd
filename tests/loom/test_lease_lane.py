"""Exercise the loop's caller while the gate is blocked, not just its queue."""

import subprocess
import threading
import time

import pytest

from brr.loom.runtime.home import Home
from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.router import Router


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def router(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = Home(tmp_path / "home", install="aaaa")
    (home.root / "loom").mkdir(parents=True)
    (home.root / "loom/config.toml").write_text(f'lease_remote = "{remote}"\n')
    r = Router(home)
    r.gate.clock = Clock()
    r.begin_tick(read_facts(home))
    assert r.armed()
    yield r
    r._fence_local()
    if r.lease_lane is not None:
        r.lease_lane.close()
        r.lease_lane.thread.join(10)
        assert not r.lease_lane.thread.is_alive()


def completion(r):
    """Wait in the test only; the production caller never does this."""
    event = r.lease_lane.events.get(timeout=10)
    assert event[0] == "done"
    r.lease_lane.events.put(event)


def test_blocked_git_does_not_block_keep_or_tick_and_requests_coalesce(router, monkeypatch):
    r = router
    entered, unblock = threading.Event(), threading.Event()
    original = r.gate.git
    calls = []
    local_renewals = []
    renew = r.authority.renew

    def local_renew(*args):
        local_renewals.append(True)
        return renew(*args)

    monkeypatch.setattr(r.authority, "renew", local_renew)

    def git(args):
        calls.append(threading.current_thread().name)
        entered.set()
        assert unblock.wait(10)
        return original(args)

    r.gate.git = git
    r.start_lease_lane()
    r.gate.clock.now += 60
    try:
        start = time.monotonic()
        r.keep()
        assert entered.wait(30)
        for _ in range(10):
            r.keep()
            r.begin_tick(read_facts(r.home))
        elapsed = time.monotonic() - start
        assert elapsed < 2
        assert calls == ["lease"]
        assert r.armed()
        # begin_tick renews once per pass; keep must not add hot-loop writes.
        assert len(local_renewals) == 10
        print(f"blocked git: 11 keep + 10 begin_tick calls {elapsed:.6f}s")
    finally:
        unblock.set()
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert r.armed() and r.gate_lease.until == 340
    # No busy wake/request loop while neither renewal nor shuttle is due.
    assert not r.lease_lane.inflight


def test_deadline_fences_without_waiting_for_blocked_renewal(router):
    r = router
    entered, unblock = threading.Event(), threading.Event()
    original = r.gate.renew

    def renew(*args):
        entered.set()
        assert unblock.wait(10)
        return original(*args)

    r.gate.renew = renew
    r.start_lease_lane()
    r.gate.clock.now = 160
    old = r.lease
    try:
        r.keep()
        assert entered.wait(30)
        r.gate.clock.now = 271  # accepted deadline was 280 - 10
        r.keep()
        assert r.lease is None and not r.armed()
        assert not r.authority.authorize(old)
    finally:
        unblock.set()
    completion(r)
    # A late success must not resurrect outward authority.
    r.begin_tick(read_facts(r.home))
    assert not r.armed()


def test_priority_yield_waits_for_loop_fence_before_release(router):
    r = router
    old = r.lease
    released = threading.Event()
    r.start_lease_lane()
    original = r.gate.renew

    def renew(lease, ttl):
        r.gate.before_yield()
        assert not r.authority.authorize(old)
        released.set()
        return None

    r.gate.renew = renew
    r.gate.clock.now += 60
    r.keep()
    event = r.lease_lane.events.get(timeout=5)
    assert event[0] == "yield" and not released.is_set()
    r.lease_lane.events.put(event)
    r.keep()
    assert released.wait(30)
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert not r.armed()
    r.gate.renew = original


def test_worker_failure_is_reported_and_fences(router):
    r = router

    def broken(*args):
        raise RuntimeError("git failed")

    r.gate.renew = broken
    r.start_lease_lane()
    r.gate.clock.now += 60
    r.keep()
    completion(r)
    facts = r.begin_tick(read_facts(r.home))
    assert not r.armed()
    assert any(f.kind == "lease.fenced" for f in facts)


def test_cold_acquire_and_catchup_git_run_only_on_lane(router):
    r = router
    r.gate.release(r.gate_lease)
    r._step_down()
    original = r.gate.git
    threads = []

    def git(args):
        threads.append(threading.current_thread().name)
        assert threading.current_thread().name == "lease"
        return original(args)

    r.gate.git = git
    r.start_lease_lane()
    r.begin_tick(read_facts(r.home))
    assert not r.armed()
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert r.armed() and r.gate_lease.gen == 2
    assert threads


def test_shuttle_wait_does_not_block_loop(router):
    r = router
    entered, unblock = threading.Event(), threading.Event()
    original = r.shuttle.sync

    def sync(**kwargs):
        assert threading.current_thread().name == "lease"
        entered.set()
        assert unblock.wait(10)
        return original(**kwargs)

    r.shuttle.sync = sync
    r.start_lease_lane()
    try:
        r.begin_tick(read_facts(r.home))
        assert entered.wait(30)
        r.keep()
        r.begin_tick(read_facts(r.home))
        assert r.armed()
    finally:
        unblock.set()
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert r.armed()


def test_same_slow_renewal_before_and_after_lane(router):
    r = router
    original = r.gate.renew

    def slow(lease, ttl):
        time.sleep(0.3)
        return lease

    r.gate.renew = slow
    r.gate.clock.now += 60
    start = time.monotonic()
    r.keep()
    before = time.monotonic() - start
    r.gate.clock.now += 60
    r.start_lease_lane()
    start = time.monotonic()
    r.keep()
    after = time.monotonic() - start
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert before >= 0.3 and after < before / 2
    print(f"keep with 300ms renewal: inline {before:.6f}s; lane {after:.6f}s")
    r.gate.renew = original


def test_prefer_queued_during_sync_fences_before_release(router):
    r = router
    stale = r.lease
    original = r.gate.release
    released = []

    def release(lease, **kwargs):
        assert threading.current_thread().name == "lease"
        assert not r.authority.authorize(stale)
        released.append(kwargs["preferred"])
        return original(lease, **kwargs)

    r.gate.release = release
    append(r.home, Fact(kind="machines.prefer", by="person:operator", id="prefer:bbbb",
                        data={"install": "bbbb", "from": "aaaa"}))
    r.start_lease_lane()
    r.begin_tick(read_facts(r.home))
    assert not r.armed() and r._lane_release is not None
    completion(r)  # the sync submitted before handover was noticed
    r.begin_tick(read_facts(r.home))
    assert not r.armed()  # its result must not restore the fenced lease
    completion(r)  # remote release, submitted after sync finished
    assert released == ["bbbb"]
    facts = r.begin_tick(read_facts(r.home))
    assert not r.armed()
    assert len([f for f in facts if f.kind == "lease.handed"]) == 1
    assert not [f for f in facts if f.kind == "lease.fenced"]


@pytest.mark.parametrize("strict,contested", [(False, False), (True, False), (False, True)])
def test_outage_grace_matches_git_authority_across_renewals(router, strict, contested):
    from brr.loom.runtime.gitlease import LEDGERS, _Seen

    r = router
    r.gate.strict = strict
    original = r.gate.git
    polls = []

    def offline(args):
        if args[0] == "ls-remote":
            assert threading.current_thread().name == "lease"
            polls.append(r.gate.clock())
            return subprocess.CompletedProcess(args, 128, "", "remote offline")
        return original(args)

    r.gate.git = offline
    local_clock = Clock()
    local_clock.now = r.clock()
    r.clock = r.authority.clock = local_clock
    local_start = local_clock.now
    r.start_lease_lane()
    for now in (160, 220):
        if contested and now == 220:
            # Grace already exists. A newly observed peer must prevent that
            # old grace from surviving past the deadline on the loop.
            r.gate.seen[LEDGERS + "bbbb"] = _Seen("peer", 160)
            r.gate.polled = 160
        r.gate.clock.now = now
        local_clock.now = local_start + now - 100
        r.keep()
        completion(r)
        r.begin_tick(read_facts(r.home))
        assert r.armed()

    if strict or contested:
        if contested:
            assert r._lane_graced and r._lane_contested
        # Literal deadline: initial until 280, margin 10. No later loop
        # progress or completed worker answer may extend outward authority.
        r.gate.clock.now = 270
        local_clock.now = local_start + 170
        stale = r.lease
        r.keep()
        assert not r.armed() and r.lease is None
        assert not r.authority.authorize(stale)
    else:
        # Three completed renewals after the original remote TTL, all with
        # ls-remote failing, preserve the pre-lane uncontested outage grace.
        for now in (281, 341, 401):
            r.gate.clock.now = now
            local_clock.now = local_start + now - 100
            r.keep()
            completion(r)
            r.begin_tick(read_facts(r.home))
            assert r.armed() and r._lane_graced and not r._lane_contested
            assert r.gate_lease.until == 280
            assert r._local_ttl() == 30
            assert r.authority.authorize(r.lease)
        assert len(polls) >= 5


def test_restart_promise_waits_behind_lane_and_bounds_the_wait(router, monkeypatch):
    r = router
    entered, unblock, promised = threading.Event(), threading.Event(), threading.Event()
    original = r.gate.renew

    def blocked(*args):
        entered.set()
        assert unblock.wait(10)
        return original(*args)

    monkeypatch.setattr(r.gate, 'renew', blocked)
    original_promise = r.gate.promise_restart

    def promise(*args):
        assert unblock.is_set()
        try:
            return original_promise(*args)
        finally:
            promised.set()

    monkeypatch.setattr(r.gate, 'promise_restart', promise)
    r.start_lease_lane()
    assert r.lease_lane.submit(r.gate_lease, r.gate_ttl, 1)
    assert entered.wait(10)
    started = time.monotonic()
    r.promise_restart(timeout=0.02)
    assert time.monotonic() - started < 1
    assert r.armed()
    assert not promised.is_set()
    unblock.set()
    assert promised.wait(10)
    assert r.gate.view('inbox')['ttl'] == 600


def test_restart_fences_only_pending_yield(router, monkeypatch):
    r = router
    r.start_lease_lane()
    r.lease_lane.yield_ack = threading.Event()
    local = r.lease
    ack = r.lease_lane.yield_ack
    r.promise_restart()
    assert ack.is_set()
    assert not r.authority.authorize(local)
    assert not r.armed()
    from brr.loom.runtime import loom, config
    monkeypatch.setattr(config, 'loom_clock', lambda: r.gate.clock.now)
    assert loom._fenced(r.home, read_facts(r.home))


@pytest.mark.parametrize('outcome', ['landed', 'refused', 'unreachable'])
def test_restart_logs_outcome(router, monkeypatch, outcome):
    from brr.loom.runtime import loom
    lines = []
    monkeypatch.setattr(loom, '_log', lambda home, line: lines.append(line))
    def promise(*args):
        if outcome == 'unreachable':
            raise OSError('offline')
        return outcome == 'landed'
    monkeypatch.setattr(router.gate, 'promise_restart', promise)
    router.promise_restart()
    assert len(lines) == 1
    assert lines[0].startswith(f'restart lease: {outcome} (')
    assert lines[0].endswith('s)')


@pytest.mark.parametrize("predecessor", ["same", "same-exit", "released", "peer"])
def test_strict_outage_holds_until_cas_predecessor_is_known(router, tmp_path, monkeypatch, request, predecessor):
    import sys
    from brr.loom.runtime import outage_hold, usage
    from brr.loom.runtime.bodies import Observation
    from brr.loom.runtime.loom import Body, _advance_body, _execute_body

    r = router
    r.gate.strict = True
    install = r.home.install_id()
    strand = f"s-{install}-work"
    room = r.home.room(strand)
    (room / "port").mkdir(parents=True)
    data = {"thread": "work", "strand": strand, "gen": 1, "shell": "codex"}
    append(r.home, Fact(kind="lease", by=f"loom:{install}",
                        data={**data, "router_gen": r.lease.gen, "install": install}))
    proc = None
    if predecessor == "same-exit":
        proc = subprocess.Popen([sys.executable, "-c", "input(); raise SystemExit(7)"],
                                stdin=subprocess.PIPE, start_new_session=True)

        def finish_child():
            proc.stdin.close()
            proc.wait(timeout=30)

        request.addfinalizer(finish_child)
        readme = r.home.root / "self/threads/work/README.md"
        readme.parent.mkdir(parents=True)
        readme.write_text("---\nid: work\nstatus: open\ntense: plan\n---\n# Work\n")
        letter = Fact(kind="letter", by="person:operator", id="p-operator/outage-test",
                      data={"id": "p-operator/outage-test", "from": "p-operator",
                            "to": "thread:work", "body": "Run the check."})
        append(r.home, letter)
    append(r.home, Fact(kind="body.started", by=f"loom:{install}",
                        data={"strand": strand, "gen": 1, "shell": "codex", "core": "",
                              "pid": proc.pid if proc else 42, "readme": "", "lstart": ""}))
    if proc:
        append(r.home, Fact(kind="shown", by=f"loom:{install}",
                            data={"strand": strand, "gen": 1, "ids": [letter.id]}))
    original_git = r.gate.git
    offline = True

    def git(args):
        if offline and args[0] == "ls-remote":
            return subprocess.CompletedProcess(args, 128, "", "Could not resolve host: github.com")
        return original_git(args)

    r.gate.git = git
    old = r.gate_lease
    r.start_lease_lane()
    for now in (160, 220):
        r.gate.clock.now = now
        r.keep()
        completion(r)
        r.begin_tick(read_facts(r.home))
        assert not r._lane_graced and r.armed()

    if predecessor == "released":
        assert r.gate.release(old)
    local = r.lease
    r.gate.clock.now = 270
    r.begin_tick(read_facts(r.home))
    assert not r.armed() and not r.authority.authorize(local)
    assert outage_hold.read(room)["state"] == "hold"
    if proc:
        proc.communicate(b"exit\n", timeout=30)
        assert proc.returncode == 7
    facts = read_facts(r.home)
    exited = Observation(strand, 1, False, False, "ok", now=270, fenced=True)
    assert _execute_body(r.home, {}, facts, exited, None) is facts
    assert not [f for f in read_facts(r.home) if f.kind == "attempt.ended"]

    completion(r)
    r.begin_tick(read_facts(r.home))

    offline = False
    if predecessor == "peer":
        peer_home = Home(tmp_path / "peer", install="bbbb")
        (peer_home.root / "loom").mkdir(parents=True)
        (peer_home.root / "loom/config.toml").write_text(
            f'lease_remote = "{tmp_path / "remote.git"}"\nlease_mode = "strict"\n'
        )
        peer = Router(peer_home)
        peer.gate.clock = Clock()
        assert peer.gate.acquire("inbox", "bbbb", 180) is None
        peer.gate.clock.now = 291
        intervening = peer.gate.acquire("inbox", "bbbb", 180)
        assert intervening is not None
        assert peer.gate.release(intervening)

    r.gate.clock.now = 311
    r.begin_tick(read_facts(r.home))
    completion(r)
    r.begin_tick(read_facts(r.home))
    assert r.armed()
    assert r.gate_lease.gen > old.gen
    assert outage_hold.read(room).get("state") == (None if predecessor.startswith("same") else "end")
    assert r.lease.gen == r.gate_lease.gen

    if proc:
        monkeypatch.setattr(usage, "reading", lambda *args, **kwargs: {"windows": []})
        bodies = {strand: Body(strand, "work", 1, proc)}
        _advance_body(r.home, strand, "work", 1, bodies, read_facts(r.home))
        facts = read_facts(r.home)
        ended = next(f for f in facts if f.kind == "attempt.ended")
        assert ended.data["code"] == 7
        assert ended.data["cause"] == "failed"
        assert ended.data["dispositions"] == [
            {"id": letter.id, "outcome": "retry", "reason": "first failed attempt"}
        ]
        assert not bodies
