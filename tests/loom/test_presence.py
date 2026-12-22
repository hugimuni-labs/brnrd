"""Presence travels independently of the unchanged ledger and of authority."""
import subprocess

from brr.daemon2.facts import Fact
from brr.loom.runtime.gitlease import ALIVE, LEDGERS
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from brr.loom.runtime.presence import status, resolve
from brr.loom.runtime.shuttle import Shuttle
from test_git_lease import _authority, _bare, Clock


def test_idle_follower_beats_without_contesting_then_sleeps(tmp_path, monkeypatch):
    remote = _bare(tmp_path / "remote.git")
    clock = Clock(1000)
    a = _authority(tmp_path, "a", remote, clock)
    b = _authority(tmp_path, "b", remote, clock)
    home = Home(tmp_path / "home", install="bbbb")
    append(home, Fact(kind="note", by="loom:bbbb", id="idle", data={}))
    shuttle = Shuttle(home, b)
    monkeypatch.setattr("brr.loom.runtime.shuttle.time.time", clock)
    shuttle.sync(holding=False)
    ledger = b._local("rev-parse", LEDGERS + "bbbb")
    a.poll()
    first = b.seen[ALIVE + "bbbb"].sha
    assert b._local("rev-list", "--count", first) == "1"
    assert b._local("rev-parse", first + "^{tree}") == "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    clock.now += 60
    shuttle.sync(holding=False)
    assert b.seen[ALIVE + "bbbb"].sha == first
    clock.now += 541
    # Let the initial genuine ledger publication age out of contest_window.
    for _ in range(6):
        shuttle.sync(holding=False)
        a.poll()
        assert status(a, [], "bbbb", now=clock.now)[0] == "awake"
        assert not a.contested("aaaa")
        assert b._local("rev-parse", LEDGERS + "bbbb") == ledger
        clock.now += 120
    last = a.seen[ALIVE + "bbbb"].body["at"]
    clock.now += 301
    a.poll()  # The observer is awake and online; only the follower stopped.
    assert status(a, [], "bbbb", now=clock.now) == ("asleep", last)
    # The same beat on a ledger ref would falsely signal contention.
    sha = b._commit({"at": clock.now})
    assert b.git(["push", "--force", str(remote), f"{sha}:{LEDGERS}bbbb"]).returncode == 0
    a.poll()
    assert a.contested("aaaa")


def test_alive_failures_leave_lease_and_ledger_working(tmp_path, monkeypatch):
    remote = _bare(tmp_path / "remote.git")
    clock = Clock(1000)
    a = _authority(tmp_path, "a", remote, clock)
    b = _authority(tmp_path, "b", remote, clock)
    lease = a.acquire("inbox", "aaaa", 90)
    home = Home(tmp_path / "home", install="bbbb")
    append(home, Fact(kind="note", by="loom:bbbb", id="initial", data={}))
    shuttle = Shuttle(home, b)
    shuttle.sync(holding=False)
    original_a, original_b = a.git, b.git
    def fail_alive(original):
        def git(args):
            if args[0] in {"fetch", "push"} and any(ALIVE in arg for arg in args):
                return subprocess.CompletedProcess(args, 128, "", "presence offline")
            return original(args)
        return git
    a.git, b.git = fail_alive(original_a), fail_alive(original_b)
    before_ledger = b._local("rev-parse", LEDGERS + "bbbb")
    clock.now += 121
    append(home, Fact(kind="note", by="loom:bbbb", id="later", data={}))
    shuttle.sync(holding=False)
    assert b._local("rev-parse", LEDGERS + "bbbb") != before_ledger
    refs = a.poll()
    assert LEDGERS + "bbbb" in refs
    assert a.renew(lease, 90) is not None
    assert a.view("inbox")["holder"] == "aaaa"
    # Failed alive fetch remains retryable and never inserts an empty body.
    assert ALIVE + "bbbb" not in a.seen
    assert status(a, [], "bbbb")[0] == "unobserved"
    a.git = original_a
    a.poll()
    assert "at" in a.seen[ALIVE + "bbbb"].body


def test_old_peer_uses_fact_time_and_case_insensitive_names(tmp_path):
    import pytest
    from types import SimpleNamespace
    facts = [Fact(kind="machines.name", by="loom:bbbb", id="name",
                  at="2026-12-22T20:00:00+00:00", data={"install": "bbbb", "name": "Laptop"})]
    gate = SimpleNamespace(seen={LEDGERS + "bbbb": None}, view=lambda _: None, polled=0, clock=lambda: 0)
    assert status(gate, facts, "bbbb")[0] == "unknown"
    assert resolve("LAPTOP", facts, gate, "aaaa") == "bbbb"
    gate.seen = {}
    with pytest.raises(ValueError, match="last seen 2026-12-22 20:00:00Z"):
        resolve("laptop", facts, gate, "aaaa")


def test_future_presence_is_fresh_and_holder_needs_no_alive_ref(tmp_path):
    remote = _bare(tmp_path / "remote.git")
    clock = Clock(1000)
    a = _authority(tmp_path, "a", remote, clock)
    assert a.acquire("inbox", "aaaa", 90)
    assert status(a, [], "aaaa", now=999999)[0] == "awake"
    home = Home(tmp_path / "home", install="aaaa")
    Shuttle(home, a).sync(holding=True)
    assert ALIVE + "aaaa" not in a.poll()
    sha = a._commit({"at": 999999})
    assert a.git(["push", "--force", str(remote), f"{sha}:{ALIVE}bbbb"]).returncode == 0
    a.poll()
    assert status(a, [], "bbbb", now=1000)[0] == "awake"


def test_duplicate_names_refuse_and_latest_name_wins():
    import pytest
    from types import SimpleNamespace
    facts = [Fact(kind="machines.name", by="loom:aaaa", data={"install": "aaaa", "name": "Old"}),
             Fact(kind="machines.name", by="loom:aaaa", data={"install": "aaaa", "name": "Desk"}),
             Fact(kind="machines.name", by="loom:bbbb", data={"install": "bbbb", "name": "dESK"})]
    gate = SimpleNamespace(seen={LEDGERS + "bbbb": None})
    with pytest.raises(ValueError, match="ambiguous computer"):
        resolve("desk", facts, gate, "aaaa")
    with pytest.raises(ValueError, match="unknown computer"):
        resolve("Old", facts, gate, "aaaa")


def test_stale_poll_or_restart_emits_no_notice_and_never_walks_leases():
    from types import SimpleNamespace
    from brr.loom.runtime.presence import notify_waiting
    class Counted:
        def __init__(self):
            self.walks = []
        def has_id(self, ident):
            return False
        def rows_of_kind(self, *kinds):
            self.walks.extend(kinds)
            return []
    facts = Counted()
    inventory = {"work": {"status": "open", "opened-by": "thread:inbox"}}
    for polled in (None, 0):
        gate = SimpleNamespace(polled=polled, clock=lambda: 1000)
        notify_waiting(None, facts, gate, inventory, {"work": "bbbb"}, "aaaa")
        assert facts.walks == []
    notify_waiting(None, facts, None, inventory, {"work": None}, "aaaa")
    assert facts.walks == []
    facts.has_id = lambda ident: True
    notify_waiting(None, facts, None, inventory, {"work": "bbbb"}, "aaaa")
    assert facts.walks == []


def test_compact_install_index_overrides_an_old_alive_ref_without_full_walk():
    from types import SimpleNamespace
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    class Indexed(SharedFacts):
        def __iter__(self):
            raise AssertionError("full ledger walk")
    fact = Fact(kind="note", by="loom:bbbb", at="2026-12-22T21:00:00+00:00", data={})
    state = RouterState().ingest([fact])
    facts = Indexed(state)
    now = state.latest_install["bbbb"] + 60
    gate = SimpleNamespace(polled=0, clock=lambda: 0, view=lambda _: None,
                           seen={ALIVE + "bbbb": SimpleNamespace(body={"at": now - 86400})})
    assert status(gate, facts, "bbbb", now=now) == ("awake", now - 60)


def test_lost_lease_fences_before_alive_fetch_even_when_it_raises(tmp_path):
    remote = _bare(tmp_path / "remote.git")
    clock = Clock(1000)
    a = _authority(tmp_path, "a", remote, clock)
    b = _authority(tmp_path, "b", remote, clock)
    assert a.acquire("inbox", "aaaa", 90)
    clock.now += 100
    b.poll()
    clock.now += 100
    assert b.acquire("inbox", "bbbb", 90)
    sha = b._commit({"at": clock.now})
    assert b.git(["push", "--force", str(remote), f"{sha}:{ALIVE}bbbb"]).returncode == 0
    fenced = []
    a.before_yield = lambda: fenced.append(True)
    original = a.git
    def git(args):
        if args[0] == "fetch" and any(ALIVE in arg for arg in args):
            assert fenced == [True]
            assert "inbox" not in a.held
            raise OSError("alive fetch suspended/failed after fence")
        return original(args)
    a.git = git
    a.poll()
    assert fenced == [True]
    assert a.view("inbox")["holder"] == "bbbb"
