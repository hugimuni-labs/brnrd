"""A slow takeover leaves the production tick free to do other work."""

import os
import threading
import time

import pytest

from brr.loom.runtime import loom, reap, selfrepo
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.router import Router

from test_router_state_tick import _add, _patches, _seed


@pytest.mark.parametrize("release_during_probe", [False, True])
def test_tick_observes_other_work_while_a_successor_takes_over(tmp_path, monkeypatch, release_during_probe):
    home = _seed(tmp_path)
    strand, parent = "s-aaaa-next", "s-aaaa-parent"
    selfrepo.ensure_room(home.root, parent, 1, "work")
    _add(home, "lease", {"thread": "work", "strand": strand, "gen": 1,
                         "parent": parent, "shell": "fake", "core": "echo"})

    locks = []
    _patches(monkeypatch, locks)
    entered, finish_probe = threading.Event(), threading.Event()

    probing = threading.Event()

    def slow_probe(*args, **kwargs):
        probing.set()
        entered.set()
        try:
            finish_probe.wait(20)
            return set()
        finally:
            probing.clear()

    monkeypatch.setattr(reap, "busy", slow_probe)
    observed = threading.Event()
    real_observe_due = loom.observe_due

    def observe_due(*args, **kwargs):
        if probing.is_set():
            observed.set()
        return real_observe_due(*args, **kwargs)

    monkeypatch.setattr(loom, "observe_due", observe_due)
    router, bodies = Router(home), {}
    # On a synchronous loom the observer cannot run while the probe is held.
    lane_type = getattr(loom, "_StartLane", None)
    if lane_type:
        router.start_lane = lane_type(home)

    def tick():
        loom.tick_once(home, bodies, "fake", "echo", router)

    try:
        tick()
        assert entered.wait(15), "the successor never reached room takeover"
        tick()
        assert observed.is_set(), "the slow takeover held up the tick's observers"
        if release_during_probe:
            _add(home, "released", {"thread": "work", "strand": strand, "gen": 1})
        finish_probe.set()
        if release_during_probe:
            router.start_lane.job.result(timeout=30)
            router.start_lane.collect(bodies)
            assert strand not in bodies
            assert (home.room(parent) / "self/.git").is_dir()
            assert not any(f.kind == "body.started" and f.data.get("strand") == strand
                           for f in read_facts(home))
            return
        deadline = time.monotonic() + 30
        while strand not in bodies and time.monotonic() < deadline:
            tick()
            time.sleep(0.01)
        assert strand in bodies
        assert (home.room(strand) / "self/.git" / selfrepo.ADOPTED).read_text().strip() == parent
        assert any(f.kind == "body.started" and f.data.get("strand") == strand
                   for f in read_facts(home))
    finally:
        finish_probe.set()
        if lane_type:
            router.start_lane.close(bodies)
        for fd in locks:
            os.close(fd)
        for body in bodies.values():
            body.close_log()
