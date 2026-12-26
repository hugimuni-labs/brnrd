"""A start beside the tick writes the same bytes as one that reads the ledger itself."""

import difflib
import os
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import ledger, loom, routerviews, selfrepo, threads
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from brr.loom.runtime.router import Router
from brr.loom.runtime.threadviews import Checkpointer

from _step import write_thread
from test_router_state_tick import _home, _patches

NEXT, PREV = "s-aaaa-next", "s-aaaa-prev"
WRITTEN = ("wake.md", "core.md", "loom.md", "owed.json", "sizes.json", "repos", "wishes.json",
           "in/boundary.md", "in/start-opened.md")


def _seed(root: Path, case: str) -> Home:
    home = _home(root.parent, root.name)
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    write_thread(home.root, "child", "---\nid: child\nstatus: open\ntense: plan\nopened-by: thread:work\n---\n# child",
                 "quit-now", wait="0")
    began = datetime.now(timezone.utc) - timedelta(days=2)
    count = [0]

    def add(kind, data, by="loom:aaaa", ident=None):
        count[0] += 1
        append(home, Fact(kind=kind, by=by, id=ident or f"{kind}:{count[0]}", data=data,
                          at=(began + timedelta(minutes=count[0])).isoformat()))

    def wish(ident, thread, line):
        add("wish", {"wish": ident, "says": [{"letter": "p-ann/0"}], "from": "person", "line": line,
                     "thread": thread}, "person:p-ann", ident)

    add("letter", {"id": "p-ann/0", "to": "thread:other", "from": "p-ann", "body": "ship them"},
        "person:p-ann", "p-ann/0")
    wish("w-other", "other", "The other thing is shipped")
    if case == "molt":
        selfrepo.ensure_room(home.root, PREV, 1, "work")
        add("lease", {"thread": "work", "strand": PREV, "gen": 1, "shell": "fake", "core": "echo"})
        add("letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "please do it"},
            "person:p-ann", "p-ann/1")
        add("body.started", {"strand": PREV, "gen": 1, "pid": 1, "shell": "fake",
                             "core": "echo", "readme": "", "lstart": ""})
        add("shown", {"strand": PREV, "gen": 1, "ids": ["p-ann/1"]})
        add("letter", {"id": f"{PREV}/1", "to": "thread:other", "from": PREV, "body": "half is done"},
            f"strand:{PREV}", f"{PREV}/1")
        add("reincarnate", {"strand": PREV, "gen": 1, "carry": "# Carry\nThe next move is the test.\n",
                            "why": "spent"}, f"strand:{PREV}", f"{PREV}/molt")
        add("body.exited", {"strand": PREV, "gen": 1, "code": 0})
        add("attempt.ended", {"thread": "work", "strand": PREV, "gen": 1, "ids": [], "cause": "reincarnated",
                              "code": 0, "dispositions": [], "evidence": {}})
        add("released", {"thread": "work", "strand": PREV, "gen": 1})
    if case == "owed-and-wait":
        wish("w-work", "work", "The work is done")
        wish("w-next", "work", "The work after it is done")
        for n, body in enumerate(("first ask\nwith a second line", "and one more"), 1):
            add("letter", {"id": f"p-ann/{n}", "to": "thread:work", "from": "p-ann", "body": body},
                "person:p-ann", f"p-ann/{n}")
        add("letter", {"id": "s-aaaa-kin/1", "to": "thread:work", "from": "s-aaaa-kin", "body": "it is green"},
            "strand:s-aaaa-kin", "s-aaaa-kin/1")
        add("wish.read", {"wish": "w-work", "reading": "waiting: the other thread's result", "by": "resident",
                          "wait": {"on": "wish:w-other"}}, "strand:s-aaaa-old")
        add("wish.left", {"wish": "w-next", "steps": ["write it", "send it"], "gen": 1}, "strand:s-aaaa-old")
    gen = 2 if case == "molt" else 1
    add("lease", {"thread": "work", "strand": NEXT, "gen": gen, "shell": "fake", "core": "echo", "repos": [],
                  **({"parent": PREV} if case == "molt" else {})})
    return home


def _launch(root: Path, monkeypatch, beside: bool) -> dict[str, str]:
    """The files the start wrote for its body, as the tick or its worker prepared them."""
    home, locks, bodies = Home(root, install="aaaa"), [], {}
    _patches(monkeypatch, locks)
    written, spawn = {}, loom._spawn

    def spawned(room, *args, **kwargs):
        # What the body finds. A live body's next tick renders its boundary again.
        port = room / "port"
        written.update({name: (port / name).read_text() for name in WRITTEN if (port / name).is_file()})
        return spawn(room, *args, **kwargs)

    monkeypatch.setattr(loom, "_spawn", spawned)
    monkeypatch.setattr(Router, "route", lambda self, facts, *args, **kwargs: facts)
    # A pass that falls due between the booking and the read is news, not drift.
    monkeypatch.setattr(loom, "observe_conditions", lambda home, facts, armed: facts)
    router = Router(home)
    if beside:
        router.start_lane = loom._StartLane(home)
    try:
        deadline = time.monotonic() + 40
        while NEXT not in bodies:
            assert time.monotonic() < deadline, (root / "loom/loom.log").read_text()
            loom.tick_once(home, bodies, "fake", "echo", router)
            time.sleep(0.01)
    finally:
        if beside:
            router.start_lane.close(bodies)
        for fd in locks:
            os.close(fd)
        for body in bodies.values():
            body.close_log()
    return written


@pytest.mark.parametrize("compact", [False, True], ids=["ledger", "checkpoint"])
@pytest.mark.parametrize("case, says", [
    ("first", "# work"), ("molt", "The next move is the test."), ("owed-and-wait", "wish:w-other")])
def test_the_wake_is_the_same_bytes_beside_the_tick(tmp_path, monkeypatch, case, says, compact):
    root, seed = tmp_path / "home", tmp_path / "seed"
    home = _seed(root, case)
    if compact:
        Checkpointer(home).step(force=True)
    shutil.copytree(root, seed, symlinks=True)

    def both():
        wakes = []
        for beside in (False, True):
            # One path for both: a wake names its room. Moved, not deleted: a
            # helper thread of the last run may still be writing there.
            root.rename(tmp_path / f"used-{time.monotonic_ns()}")
            shutil.copytree(seed, root, symlinks=True, dirs_exist_ok=True)
            wakes.append(_launch(root, monkeypatch, beside))
        return wakes

    for _ in range(3):
        minute = time.time() // 60
        alone, beside = both()
        if time.time() // 60 == minute:  # a wake says ages in minutes
            break
    assert says in alone["wake.md"] + alone["loom.md"], alone["wake.md"]
    assert {"wake.md", "owed.json", "in/boundary.md", "in/start-opened.md"} <= alone.keys()
    assert alone.keys() == beside.keys()
    for name in alone:
        assert beside[name] == alone[name], "\n".join(difflib.unified_diff(
            alone[name].splitlines(), beside[name].splitlines(), "alone/" + name, "beside/" + name, lineterm=""))


def test_a_worker_opens_no_ledger_view_and_a_slow_answer_is_named(tmp_path, monkeypatch):
    root = tmp_path / "home"
    home = _seed(root, "owed-and-wait")
    Checkpointer(home).step(force=True)
    opened = []

    def watched(module, name):
        real = getattr(module, name)

        def run(*args, **kwargs):
            if threading.current_thread().name.startswith("loom-start"):
                opened.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, run)

    for module, name in ((ledger, "read_facts"), (loom, "read_facts"), (ledger, "shared_reader"),
                         (routerviews, "load_shared"), (routerviews, "retained_shared")):
        watched(module, name)
    monkeypatch.setattr(loom, "ANSWER_CAP", 0)

    assert _launch(root, monkeypatch, beside=True)["wake.md"]

    assert opened == []
    log = (root / "loom/loom.log").read_text()
    line = next(line for line in log.splitlines() if "its wake read held the tick" in line)
    assert f"start {NEXT}:" in line and "over the 0s cap: " in line and line.endswith("s")


def test_the_worker_reads_mains_history_before_it_asks(tmp_path, monkeypatch):
    """Cold, this was 10 s of git on the tick for a start of the inbox (2026-12-26)."""
    root = tmp_path / "home"
    _seed(root, "first")
    readers, real = [], threads._history

    def history(repo, tip, paths):
        readers.extend((path, threading.current_thread().name) for path in paths)
        return real(repo, tip, paths)

    monkeypatch.setattr(threads, "_history", history)

    assert _launch(root, monkeypatch, beside=True)["wake.md"]

    assert [path for path, _ in readers] == ["threads/child/README.md"]
    assert readers[0][1].startswith("loom-start")
