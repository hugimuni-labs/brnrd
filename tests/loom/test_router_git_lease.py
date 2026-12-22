"""Two homes, one remote: the git inbox lease decides which router is armed,
and the loser of it releases its local lease so speak steps down."""

from __future__ import annotations

import subprocess

from brr.daemon2.facts import Fact
from brr.daemon2.leases import LocalLeaseAuthority
from brr.loom.runtime.config import loom_clock
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.router import GATE_MARGIN, GATE_MIN_TTL, GATE_POLL, Router


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


def _home(tmp_path, install, remote):
    home = Home(tmp_path / install, install=install)
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom/config.toml").write_text(f'lease_remote = "{remote}"\nrouter_ttl = 90\n')
    return home


def _router(home, now):
    router = Router(home)
    router.gate.clock = Clock(now)
    return router


def test_one_router_is_armed_and_the_other_takes_over_after_expiry(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)

    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert a.armed() and not b.armed()
    assert a.gate_lease.gen == 1 and b.lease is None

    # a's machine stops renewing (asleep, unplugged); b counts on its own clock.
    past = GATE_MIN_TTL + GATE_MARGIN + 1
    a.gate.clock.now += past
    b.gate.clock.now += past
    assert not a.armed()
    # The gen-1 router fact would reach b by the ledger transport (P2).
    append(b_home, Fact(kind="router", by="loom:aaaa", id="router:1",
                        data={"install": "aaaa", "gen": 1}))
    b.begin_tick(read_facts(b_home))
    assert b.armed() and b.gate_lease.gen == 2

    facts = a.begin_tick(read_facts(a_home))
    fenced = [f for f in facts if f.kind == "lease.fenced"]
    assert fenced and fenced[0].data["gen"] == 1
    assert a.lease is None and not a.armed()
    # speak authorizes the router lease it was handed: a's old one is dead.
    stale = LocalLeaseAuthority(a_home.root / "ledger/leases", clock=loom_clock)
    row = stale._read(stale._paths("router")[0])
    assert row["until"] == 0


def test_the_first_git_gen_starts_above_the_homes_local_gens(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = Home(tmp_path / "aaaa", install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    local = LocalLeaseAuthority(home.root / "ledger/leases", clock=loom_clock)
    for _ in range(7):
        lease = local.acquire("router", "aaaa", 30)
        local.release(lease)
    append(home, Fact(kind="router", by="loom:aaaa", id="router:7", data={"install": "aaaa", "gen": 7}))
    (home.root / "loom/config.toml").write_text(f'lease_remote = "{remote}"\n')
    router = _router(home, 5)
    router.begin_tick(read_facts(home))
    assert router.gate_lease.gen == 8 and router.lease.gen == 8
    assert router.armed()


def test_without_lease_remote_there_is_no_gate(tmp_path):
    home = Home(tmp_path / "aaaa", install="aaaa")
    assert Router(home).gate is None


def test_the_git_lease_lasts_at_least_180_seconds_under_the_default_router_ttl(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = Home(tmp_path / "aaaa", install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom/config.toml").write_text(f'lease_remote = "{remote}"\n')
    router = _router(home, 100)
    assert router.config.router_ttl == 30
    assert router.gate_ttl == GATE_MIN_TTL == 180
    assert router.gate.margin == GATE_MARGIN == 10
    assert GATE_POLL == 40
    router.begin_tick(read_facts(home))
    assert router.gate.view("inbox")["ttl"] == 180
    # Past the local 30 s and one 60 s renew, inside the git 180 s: still armed.
    router.gate.clock.now += 120
    facts = router.begin_tick(read_facts(home))
    assert router.armed()
    assert not [f for f in facts if f.kind == "lease.fenced"]


def test_a_fence_opens_a_lease_streak_and_taking_the_lease_back_closes_it(tmp_path):
    from brr.loom.runtime.health import body_line, open_streaks
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))

    past = GATE_MIN_TTL + GATE_MARGIN + 1
    a.gate.clock.now += past
    b.gate.clock.now += past
    b.begin_tick(read_facts(b_home))
    a.begin_tick(read_facts(a_home))
    [streak] = open_streaks(read_facts(a_home), "aaaa")
    assert streak.data["step"] == "lease"
    assert body_line(read_facts(a_home), "aaaa").startswith("body: lease ")
    # A second fenced tick does not open a second streak.
    a.begin_tick(read_facts(a_home))
    assert len(open_streaks(read_facts(a_home), "aaaa")) == 1

    # b goes silent in turn; a takes inbox back and the streak closes.
    b.gate.clock.now += 200
    a.gate.clock.now += 200
    a.begin_tick(read_facts(a_home))
    assert a.gate_lease is not None and a.gate_lease.gen == 3
    assert open_streaks(read_facts(a_home), "aaaa") == []


def test_a_fenced_install_s_seated_body_keeps_running(tmp_path, monkeypatch):
    """On a real loss the running body is not killed; it finishes and lands.

    11-06: lease.fenced:ae66:1690:lost and :1691:lost each ended every
    running body. The fence now refuses publish and a letter to a person.
    """
    from brr.loom.runtime import lifecycle, loom
    from brr.loom.runtime.bodies import decide
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    strand = "s-aaaa-000001"
    for kind, data in (("lease", {"thread": "work", "install": "aaaa", "router_gen": 1,
                                  "shell": "fake", "core": "echo", "repos": []}),
                       ("body.started", {"pid": 123, "shell": "fake", "core": "echo",
                                         "readme": "", "lstart": "start"})):
        append(a_home, Fact(kind=kind, by="loom:aaaa", id=f"{kind}:{strand}:1",
                            data={"strand": strand, "gen": 1, **data}))

    def observe():
        return loom._observe_body(a_home, read_facts(a_home), strand, "work", 1, {}, force=True)

    o, c = observe()
    assert decide(read_facts(a_home), [o]) == []

    past = GATE_MIN_TTL + GATE_MARGIN + 1
    a.gate.clock.now += past
    b.gate.clock.now += past
    b.begin_tick(read_facts(b_home))
    a.begin_tick(read_facts(a_home))
    o, c = observe()
    assert decide(read_facts(a_home), [o]) == []
    assert o.fenced and not o.handed and not o.closed
    assert "lost the inbox lease" in c.why

    b.gate.clock.now += 200
    a.gate.clock.now += 200
    a.begin_tick(read_facts(a_home))
    o, c = observe()
    assert decide(read_facts(a_home), [o]) == []
    assert not o.fenced


def test_a_prefer_hands_inbox_to_that_install_and_the_old_holder_s_bodies_leave(tmp_path, monkeypatch):
    """``machines prefer bbbb`` written on b reaches a on the ledger; a steps
    down and releases inbox to b, b takes it at once, and a does not take it
    back. a's seated body leaves with no degraded streak."""
    from brr.loom.runtime import lifecycle, loom
    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.bodies import decide
    from brr.loom.runtime.health import open_streaks
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert a.armed() and not b.armed()
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    strand = "s-aaaa-000001"
    for kind, data in (("lease", {"thread": "work", "install": "aaaa", "router_gen": 1,
                                  "shell": "fake", "core": "echo", "repos": []}),
                       ("body.started", {"pid": 123, "shell": "fake", "core": "echo",
                                         "readme": "", "lstart": "start"})):
        append(a_home, Fact(kind=kind, by="loom:aaaa", id=f"{kind}:{strand}:1",
                            data={"strand": strand, "gen": 1, **data}))

    def observe():
        o, _c = loom._observe_body(a_home, read_facts(a_home), strand, "work", 1, {}, force=True)
        return [x.name for x in decide(read_facts(a_home), [o])]

    assert observe() == []

    assert main(["machines", "--home", str(b_home.root), "--install", "bbbb", "prefer", "bbbb"]) == 0
    # The shuttle carries b's folder to a within a heartbeat.
    b.shuttle._beat = None
    b.shuttle.sync(holding=False)
    a.shuttle._beat = None
    a.shuttle.sync(holding=True)
    a._gate_at = None
    facts = a.begin_tick(read_facts(a_home))
    [handed] = [f for f in facts if f.kind == "lease.handed"]
    assert handed.data["to"] == "bbbb" and handed.data["gen"] == 1
    assert a.gate_lease is None and not a.armed()
    assert open_streaks(read_facts(a_home), "aaaa") == []
    assert observe() == ["leaving"]

    # No clock moved: b, the preferred install, takes it at once.
    b._gate_at = None
    b.begin_tick(read_facts(b_home))
    assert b.gate_lease is not None and b.gate_lease.gen == 2

    a._gate_at = None
    a.begin_tick(read_facts(a_home))
    assert a.gate_lease is None
    # A second tick does not hand again or fence.
    facts = read_facts(a_home)
    assert len([f for f in facts if f.kind == "lease.handed"]) == 1
    assert not [f for f in facts if f.kind == "lease.fenced"]


def test_prefer_refuses_an_install_whose_ledger_this_home_has_never_seen(tmp_path):
    """A typo would hand inbox to nobody, so the verb writes nothing for an
    install with no ``ledger/facts/<install>/`` here, and accepts it once the
    shuttle has brought that folder."""
    from brr.loom.runtime.__main__ import main
    a_home = _home(tmp_path, "aaaa", tmp_path / "self.git")
    argv = ["machines", "--home", str(a_home.root), "--install", "aaaa", "prefer", "bbbb"]
    assert main(argv) == 2
    assert not [f for f in read_facts(a_home) if f.kind == "machines.prefer"]
    (a_home.root / "ledger" / "facts" / "bbbb").mkdir(parents=True)
    assert main(argv) == 0
    assert [f.data for f in read_facts(a_home) if f.kind == "machines.prefer"] == [
        {"install": "bbbb", "from": "aaaa"}]


def _routing(monkeypatch, threads):
    """Route's slow edges (main snapshot, seat, clone/start) cut out; the
    grant decision and the lease fact it writes are the real ones."""
    from brr.loom.runtime import adapters, lifecycle, loom, repos, router as router_mod
    started = []
    monkeypatch.setattr(router_mod, "_routable", lambda home, facts: list(threads))
    monkeypatch.setattr(router_mod, "main_snapshot", lambda home: {})
    monkeypatch.setattr(router_mod, "mail_by_thread", lambda facts, snap: {thread: [
        Fact(kind="letter", by="person:operator", id=f"letter:{thread}", data={"to": f"thread:{thread}"})]
        for thread in threads})
    monkeypatch.setattr(router_mod, "readme_for", lambda home, thread: None)
    monkeypatch.setattr(router_mod, "heir_of", lambda *a: None)
    monkeypatch.setattr(router_mod.Router, "_unrouted", lambda self, facts, known: facts)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    monkeypatch.setattr(loom, "_closures", lambda home, facts, threads: facts)
    monkeypatch.setattr(loom, "_person_dms", lambda *a: [])
    monkeypatch.setattr(loom, "_wake_choice", lambda *a: None)
    monkeypatch.setattr(adapters, "seat_text", lambda home, thread: "")
    monkeypatch.setattr(adapters, "at_birth", lambda home, thread, default, text: ("fake", "echo"))
    monkeypatch.setattr(adapters, "repos", lambda text, home=None: [])
    monkeypatch.setattr(repos, "require_body_author", lambda home: None)
    monkeypatch.setattr(loom, "_policy", lambda home, thread: {})

    def start(home, strand, thread, gen, bodies, facts, choice, **kw):
        started.append((home.install_id(), thread))
        return facts
    monkeypatch.setattr(loom, "_start", start)
    return started


def _carry(*routers):
    """One shuttle round: each pushes its folder (the holder's rides a renew),
    then each fetches the others'."""
    for r in routers + routers:
        if r.gate_lease is not None:
            r._gate_at = None
            r.begin_tick(read_facts(r.home))
        r.shuttle._beat = None
        r.shuttle.sync(holding=r.gate_lease is not None)


def test_a_pinned_thread_is_granted_only_by_its_install_whoever_holds_inbox(tmp_path, monkeypatch):
    """``machines pin deck bbbb`` written on a reaches b on the ledger. a, the
    inbox holder, grants ``work`` and never ``deck``; b, which holds no
    lease, grants ``deck``, and that grant holds the thread in both ledgers."""
    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.project import fold
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.gate.protocol = 2
    b.gate.protocol = 1
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert a.armed() and not b.armed()
    assert b.gate.refusals["inbox"] == 2
    for _ in range(2):
        b.begin_tick(read_facts(b_home))
    notices = [f for f in read_facts(b_home)
               if f.kind == "loom.degraded" and f.data.get("step") == "lease-protocol"]
    assert len(notices) == 1
    assert "update" in notices[0].data["error"]
    from brr.loom.runtime.health import Health, open_streaks
    health = Health(b_home, read_facts(b_home), lambda *args: None)
    assert "lease-protocol" in health.streaks
    from brr.loom.runtime.home import notice_id
    notice_key = notice_id("degraded", "lease-protocol:bbbb:2")
    _carry(a, b)
    letters = [f for f in read_facts(a_home) if f.id == notice_key]
    assert len(letters) == 1
    assert letters[0].data["to"] == "thread:" + b_home.main_thread()

    _carry(a, b)
    started = _routing(monkeypatch, ["deck", "work"])
    (a_home.root / "ledger" / "facts" / "bbbb").mkdir(parents=True, exist_ok=True)

    assert main(["machines", "--home", str(a_home.root), "--install", "aaaa", "pin", "deck", "bbbb"]) == 0
    _carry(a, b)
    a.begin_tick(read_facts(a_home))
    a.route(read_facts(a_home), {}, ("fake", "echo"))
    # A router gen b has not seen yet: b's grant is behind it in the union,
    # and still holds the thread, because its own install wrote it.
    append(a_home, Fact(kind="router", by="loom:aaaa", id="router:7",
                        data={"install": "aaaa", "gen": 7, "until": 0}))
    b.route(read_facts(b_home), {}, ("fake", "echo"))
    assert sorted(started) == [("aaaa", "work"), ("bbbb", "deck")]

    _carry(a, b)
    for home in (a_home, b_home):
        state = fold(read_facts(home))
        assert state.holder["deck"][0].startswith("s-bbbb-")
        assert state.holder["work"][0].startswith("s-aaaa-")

    # Unpinned, deck follows inbox again: b grants nothing more.
    assert main(["machines", "--home", str(b_home.root), "--install", "bbbb", "unpin", "deck"]) == 0
    started.clear()
    b.route(read_facts(b_home), {}, ("fake", "echo"))
    assert started == []

    b.gate.protocol = 2
    b._gate_at = None  # the updated process polls the shared lease again
    b.begin_tick(read_facts(b_home))
    b.begin_tick(read_facts(b_home))
    assert not [f for f in open_streaks(read_facts(b_home), "bbbb")
                if f.data["step"] == "lease-protocol"]
    assert len([f for f in read_facts(b_home) if f.kind == "loom.recovered"
                and f.data.get("step") == "lease-protocol"]) == 1


def test_a_body_seated_away_from_its_pinned_install_leaves_and_a_park_there_ends(tmp_path, monkeypatch):
    """Pinning a thread to another machine moves it: the body running here
    leaves, a parked one ends ``moved``, and a body on a thread pinned here
    does not leave when this install is fenced."""
    from brr.loom.runtime import lifecycle, loom
    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.bodies import TABLE, decide, row_for
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    _carry(a, b)
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    strand = "s-aaaa-000001"
    for kind, data in (("lease", {"thread": "deck", "install": "aaaa", "router_gen": 1,
                                  "shell": "fake", "core": "echo", "repos": []}),
                       ("body.started", {"pid": 123, "shell": "fake", "core": "echo",
                                         "readme": "", "lstart": "start"})):
        append(a_home, Fact(kind=kind, by="loom:aaaa", id=f"{kind}:{strand}:1",
                            data={"strand": strand, "gen": 1, **data}))

    def observe():
        o, c = loom._observe_body(a_home, read_facts(a_home), strand, "deck", 1, {}, force=True)
        return o, c, [x.name for x in decide(read_facts(a_home), [o])]

    assert observe()[2] == []
    assert main(["machines", "--home", str(b_home.root), "--install", "bbbb", "pin", "deck", "bbbb"]) == 0
    _carry(a, b)
    o, c, names = observe()
    assert names == ["leaving"] and "pinned to install bbbb" in c.why

    monkeypatch.setattr(loom, "body_alive", lambda room: False)
    append(a_home, Fact(kind="body.parked", by="loom:aaaa", id=f"body.parked:{strand}:1",
                        data={"strand": strand, "gen": 1, "shell": "fake", "core": "echo",
                              "window": "w", "left_pct": 0, "until": 0}))
    o, c, names = observe()
    assert TABLE[row_for(read_facts(a_home), o)].observed == "pinned away"

    # Pinned back here, the body stays through a fence.
    assert main(["machines", "--home", str(a_home.root), "--install", "aaaa", "pin", "deck", "aaaa"]) == 0
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(loom, "_fenced", lambda home, facts: True)
    o, c, names = observe()
    assert not o.fenced and not o.away


def test_pin_refuses_inbox_and_an_unseen_install(tmp_path):
    from brr.loom.runtime.__main__ import main
    a_home = _home(tmp_path, "aaaa", tmp_path / "self.git")
    base = ["machines", "--home", str(a_home.root), "--install", "aaaa"]
    assert main(base + ["pin", "inbox", "aaaa"]) == 2
    assert main(base + ["pin", "deck", "bbbb"]) == 2
    assert not [f for f in read_facts(a_home) if f.kind == "machines.pin"]
    assert main(base + ["pin", "deck", "aaaa"]) == 0
    assert main(base + ["unpin", "deck"]) == 0
    assert [f.data for f in read_facts(a_home) if f.kind == "machines.pin"] == [
        {"thread": "deck", "install": "aaaa", "from": "aaaa"},
        {"thread": "deck", "install": None, "from": "aaaa"}]


def test_a_tick_over_quiet_threads_takes_the_lease_lock_only_before_a_write(tmp_path, monkeypatch):
    """busy-cpu: armed() locks and reads the lease file; a tick asked it for every routable thread (9% of a busy
    loom's samples). It is asked before each grant, so a home of quiet threads costs the one ask route opens with."""
    from brr.loom.runtime import router as router_mod
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = _home(tmp_path, "aaaa", remote)
    a = _router(home, 100)
    a.begin_tick(read_facts(home))
    quiet = [f"quiet{n}" for n in range(30)]
    started = _routing(monkeypatch, [*quiet, "work"])
    monkeypatch.setattr(router_mod, "mail_by_thread", lambda facts, snap: {"work": [
        Fact(kind="letter", by="person:operator", id="letter:work", data={"to": "thread:work"})]})
    asked = []
    real = a.authority.authorize
    monkeypatch.setattr(a.authority, "authorize", lambda lease: asked.append(1) or real(lease))
    a.route(read_facts(home), {}, ("fake", "echo"))
    assert started == [("aaaa", "work")]
    assert len(asked) <= 4  # route's own ask, the grant's two, the closing one: never one per quiet thread


def test_expired_local_lease_keeps_the_git_generation(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = _home(tmp_path, "aaaa", remote)
    router = _router(home, 100)
    local_clock = Clock(1000)
    router.clock = local_clock
    router.authority.clock = local_clock
    facts = router.begin_tick(read_facts(home))
    gen = router.gate_lease.gen
    # Local expiry during a slow tick, while the 180 s git lease is live.
    local_clock.now += router.config.router_ttl + 1
    facts = router.begin_tick(facts)
    assert router.lease.gen == gen
    assert router.armed()
    # Re-enter the branch that compares the local and remote generations.
    router.begin_tick(facts)
    assert router.lease is not None and router.lease.gen == gen
    assert router.armed()


def test_priority_handback_fences_local_speech_before_remote_release(tmp_path):
    from brr.loom.runtime.verbs_machines import _machines
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    ah, bh = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(ah, 100), _router(bh, 9000)
    a.begin_tick(read_facts(ah))
    b.begin_tick(read_facts(bh))
    assert a.armed() and not b.armed()
    stale = a.lease
    # CLI writes the shared ref; no ledger preference replay is needed.
    assert _machines(["--home", str(bh.root), "--install", "bbbb", "priority", "bbbb"]) == 0
    b.gate.clock.now += GATE_POLL
    b.begin_tick(read_facts(bh))
    assert not b.armed() and a.armed()
    release = a.gate.release
    checked = []

    def releasing(lease, **kw):
        assert not a.authority.authorize(stale)
        assert not a.armed()
        checked.append(True)
        return release(lease, **kw)

    a.gate.release = releasing
    a.gate.clock.now += GATE_MIN_TTL / 3
    a.begin_tick(read_facts(ah))
    assert checked and not a.armed()
    b.gate.clock.now += GATE_POLL
    b.begin_tick(read_facts(bh))
    assert b.armed() and not a.armed()
    assert b.gate_lease.gen == 2


def test_shuttle_observation_of_new_generation_closes_local_outward_fence(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    ah, bh = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(ah, 100), _router(bh, 9000)
    a.begin_tick(read_facts(ah))
    local, old = a.lease, a.gate.held["inbox"]
    # Simulate both processes believing they hold: stale RAM, newer remote.
    a.gate.release(a.gate_lease)
    b.begin_tick(read_facts(bh))
    assert b.armed()
    a.gate.held["inbox"] = old
    assert a.authority.authorize(local)
    a.gate.poll()  # the shuttle also polls; no renewal is required to fence
    assert not a.authority.authorize(local)
    assert not a.armed()


def test_strict_local_deadline_never_outlives_git_even_without_another_tick(tmp_path, monkeypatch):
    from brr.loom.runtime import config, loom
    from brr.loom.runtime.installs import enable_leases
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = _home(tmp_path, "aaaa", remote)
    enable_leases(home.root, str(remote))
    router = _router(home, 100)
    local_clock = Clock(5000)
    router.clock = router.authority.clock = local_clock
    monkeypatch.setattr(config, "loom_clock", local_clock)
    router.begin_tick(read_facts(home))
    assert not loom._fenced(home, read_facts(home))
    # Renew locally just before the Git renew beat, then stall the loom.
    router.gate.clock.now += GATE_MIN_TTL / 3 - 1
    local_clock.now += GATE_MIN_TTL / 3 - 1
    router.begin_tick(read_facts(home))
    assert router.lease.until <= 5000 + GATE_MIN_TTL - GATE_MARGIN
    router.gate.clock.now += GATE_MIN_TTL
    local_clock.now += GATE_MIN_TTL
    assert not router.authority.authorize(router.lease)
    # This is the actual guard called by person send and publish, without
    # any new tick or lease.fenced fact being available to their process.
    assert loom._fenced(home, read_facts(home))


def _two(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    return a_home, a, b_home, b


def test_a_tick_longer_than_the_lease_keeps_it_while_its_stages_end(tmp_path, monkeypatch):
    from brr.loom.runtime import loom
    a_home, a, b_home, b = _two(tmp_path)

    def slow(name):
        real = getattr(loom, name)

        def stage(*args, **kwargs):
            a.gate.clock.now += 70
            b.gate.clock.now += 70
            b.begin_tick(read_facts(b_home))
            return real(*args, **kwargs)
        monkeypatch.setattr(loom, name, stage)

    for name in ("_ingest", "_grant_landed", "_grant_opened", "observe_due"):
        slow(name)
    loom.tick_once(a_home, {}, "fake", "haiku", a)  # 280 s, past the 180 s lease

    assert b.gate_lease is None and not b.armed()
    assert a.armed() and a.gate_lease.gen == 1
    assert not [f for f in read_facts(a_home) if f.kind == "lease.fenced"]


def test_a_loom_that_stops_getting_past_anything_is_replaced_as_before(tmp_path):
    a_home, a, b_home, b = _two(tmp_path)
    for step in (70, 70):  # alive: each progress point moves the ref b watches
        a.gate.clock.now += step
        b.gate.clock.now += step
        a.keep()
        b.begin_tick(read_facts(b_home))
    assert b.gate_lease is None

    past = GATE_MIN_TTL + GATE_MARGIN + 1  # hung or dead: nothing calls keep
    a.gate.clock.now += past
    b.gate.clock.now += past
    b.begin_tick(read_facts(b_home))
    assert b.gate_lease is not None and b.gate_lease.gen == 2

    # a comes back mid-tick: keep takes nothing back and closes its own authority.
    a.keep()
    assert not a.armed()
    row = a.authority._read(a.authority._paths("router")[0])
    assert row["until"] == 0
    facts = a.begin_tick(read_facts(a_home))
    assert [f for f in facts if f.kind == "lease.fenced"] and a.lease is None


def test_protocol_refusal_queues_one_payload_while_writer_is_stalled(tmp_path, monkeypatch):
    import json
    import os
    import threading
    from brr.loom.runtime import ledger_spool

    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    home = _home(tmp_path, "bbbb", remote)
    router = _router(home, 100)
    router.gate.refusals["inbox"] = 2
    monkeypatch.setattr(router, "_gate_tick", lambda facts: facts)
    monkeypatch.setattr(router.shuttle, "sync", lambda **kwargs: None)
    release = threading.Event()

    def hold_lane(self):
        release.wait(10)
        os.close(self.fd)
        self.fd = None
        if self.lane is not None:
            os.close(self.lane)
            self.lane = None

    monkeypatch.setattr(ledger_spool.Writer, "run", hold_lane)
    writer = ledger_spool.Writer(home).start()
    try:
        assert ledger_spool.draining(home)
        for _ in range(10):
            router.begin_tick([])
        rows = [json.loads(p.read_text()) for p in
                (ledger_spool._root(home) / "pending").glob("*.json")]
        refusals = [r for r in rows if r["kind"] == "loom.degraded"
                    and r["data"].get("step") == "lease-protocol"]
        assert len(refusals) == 1, refusals
    finally:
        release.set()
        writer.close()


def test_reexec_promises_followers_time_without_extending_local_authority(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from brr.loom.runtime import loom

    remote = tmp_path / 'self.git'
    subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
    ah, bh = _home(tmp_path, 'aaaa', remote), _home(tmp_path, 'bbbb', remote)
    a, b = _router(ah, 100), _router(bh, 9000)
    a.begin_tick(read_facts(ah))
    b.begin_tick(read_facts(bh))
    deadline = a.gate.held['inbox'][2]
    monkeypatch.setattr(loom.os, 'execv', lambda *args: None)
    monkeypatch.setattr(loom, '_shutdown', lambda bodies: None)
    assert loom._reexec({}, SimpleNamespace(close=lambda: None), router=a)
    assert a.gate.held['inbox'][2] == deadline
    from brr.loom.runtime import config
    monkeypatch.setattr(config, 'loom_clock', lambda: a.gate.clock.now)
    assert not loom._fenced(ah, read_facts(ah))
    b.gate.poll()
    b.gate.clock.now += 191
    b.begin_tick(read_facts(bh))
    assert not b.armed()
    b.gate.clock.now += 420
    b.begin_tick(read_facts(bh))
    assert b.armed()


def test_source_change_caller_preserves_shared_lease_across_reexec(tmp_path, monkeypatch):
    import threading
    from brr.loom.runtime import loom, router as routers, usage
    from _step import write_thread

    remote = tmp_path / 'self.git'
    subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
    ah, bh = _home(tmp_path, 'aaaa', remote), _home(tmp_path, 'bbbb', remote)
    write_thread(ah.root, 'restart', 'Restart', 'quit-now')
    a, b = _router(ah, 100), _router(bh, 9000)
    a.begin_tick(read_facts(ah))
    b.begin_tick(read_facts(bh))
    monkeypatch.setattr(routers, 'Router', lambda *args: a)
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    monkeypatch.setattr(loom, 'SOURCE_EVERY', 0)
    fingerprints = iter(['before', 'after'])
    monkeypatch.setattr(loom, '_source_fingerprint', lambda: next(fingerprints))
    monkeypatch.setattr(loom, 'tick_once', lambda *args: None)
    executions = []
    monkeypatch.setattr(loom.os, 'execv', lambda *args: executions.append(args))
    loom.run(ah.root, install='aaaa', stop=threading.Event())
    assert len(executions) == 1
    b.gate.poll()  # observe the final sha at restart, on its own clock
    b.gate.clock.now += 191
    b.begin_tick(read_facts(bh))
    assert not b.armed()
    b.gate.clock.now += 420
    b.begin_tick(read_facts(bh))
    assert b.armed()


def test_failed_restart_promise_does_not_prevent_exec(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from brr.loom.runtime import loom
    remote = tmp_path / 'self.git'
    subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
    ah = _home(tmp_path, 'aaaa', remote)
    a = _router(ah, 100)
    a.begin_tick(read_facts(ah))
    def fail(*args):
        raise OSError('offline')
    monkeypatch.setattr(a.gate, 'promise_restart', fail)
    execs = []
    monkeypatch.setattr(loom.os, 'execv', lambda *args: execs.append(args))
    assert loom._reexec({}, SimpleNamespace(close=lambda: None), router=a)
    assert len(execs) == 1
    assert a.armed()


def test_following_identifies_only_the_current_other_lease_holder(tmp_path):
    remote = tmp_path / 'self.git'
    subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
    a_home, b_home = _home(tmp_path, 'aaaa', remote), _home(tmp_path, 'bbbb', remote)
    a, b = _router(a_home, 100), _router(b_home, 9000)
    assert a.following() is None and b.following() is None
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert a.armed() and not b.armed()
    assert a.following() is None
    assert b.following() == ('aaaa', a.gate_lease.gen)
    # Run facts from another follower cannot make the leader follow it.
    append(a_home, Fact(kind='loom.started', by='loom:bbbb',
                        data={'install': 'bbbb', 'commit': 'f' * 40, 'pid': 1, 'loaded': []}))
    assert a.following() is None
    b.gate.clock.now += GATE_MIN_TTL + GATE_MARGIN + 1
    assert b.following() is None
    a.gate.release(a.gate_lease)
    b.gate.poll()
    assert b.following() is None
    assert Router(Home(tmp_path / 'local', install='cccc')).following() is None


def test_following_keeps_complete_lease_during_fetch_but_not_past_its_expiry(tmp_path, monkeypatch):
    import threading
    remote = tmp_path / 'self.git'
    subprocess.run(['git', 'init', '--bare', '-q', str(remote)], check=True)
    a_home, b_home = _home(tmp_path, 'aaaa', remote), _home(tmp_path, 'bbbb', remote)
    a, b = _router(a_home, 100), _router(b_home, 9000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    expected = b.following()
    assert expected == ('aaaa', a.gate_lease.gen)
    a.gate.clock.now += 60
    assert a.gate.renew(a.gate_lease, a.gate_ttl)
    entered, finish = threading.Event(), threading.Event()
    original = b.gate.git
    errors = []
    def git(args):
        if args[0] == 'fetch':
            entered.set()
            assert finish.wait(10)
        return original(args)
    monkeypatch.setattr(b.gate, 'git', git)
    def poll():
        try:
            b.gate.poll()
        except BaseException as exc:
            errors.append(exc)
    worker = threading.Thread(target=poll)
    worker.start()
    try:
        assert entered.wait(10)
        assert b.following() == expected
        b.gate.clock.now += GATE_MIN_TTL + GATE_MARGIN + 1
        assert b.following() is None
    finally:
        finish.set()
        worker.join(10)
    assert not worker.is_alive() and not errors
