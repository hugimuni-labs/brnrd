"""Measure README checks through the boundary that shows their receipts."""

import logging
import os
import subprocess
import time
from queue import SimpleQueue
from threading import Event, Thread
from types import SimpleNamespace

from brr.loom.runtime import idle, loom, nextboot
from brr.loom.runtime.faces import PROPOSED
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.selfrepo import core_bytes
from test_compact import _notes
from test_wishes import ledger  # noqa: F401


def test_boundary_does_not_wait_for_readme_recipe(ledger, monkeypatch):
    home, room = ledger
    root = home.root / "self"
    readme = root / "threads/work/README.md"
    readme.write_text(_notes(range(1, 30)), encoding="utf-8")
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "1000000")
    monkeypatch.setattr(nextboot, "reserved", lambda room: 0)
    wake, why = nextboot.render(room, "work", 0, clone=root)
    assert not why
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(len(wake.encode()) - core_bytes(root) - 1000))
    monkeypatch.setattr(loom, "propose", lambda *args: {
        "face": PROPOSED["quiet"], "token": "quiet", "fact": "quiet:test",
    })
    facts = read_facts(home)
    context = SimpleNamespace(thread="work", fuel="", why=None, shell="fake")
    _, expected = idle.unease(home, facts, "work", room)
    assert expected.startswith("unease: cut ")
    idle._CUT.clear()

    entered, release, timed_out, published = (Event() for _ in range(4))
    calls = []
    run = subprocess.run
    publish = idle.publish_unease

    def blocking_recipe(args, *positional, **kwargs):
        if str(args[0]).endswith("/core/loom/wake"):
            calls.append(args[0])
            entered.set()
            if not release.wait(30):
                timed_out.set()
        return run(args, *positional, **kwargs)

    def publish_receipt(*args):
        publish(*args)
        published.set()

    monkeypatch.setattr(subprocess, "run", blocking_recipe)
    monkeypatch.setattr(idle, "publish_unease", publish_receipt)

    def render():
        return loom._render_boundary(home, facts, room.name, 1, context)

    try:
        first = render()
        assert entered.wait(30)
        assert not timed_out.is_set(), "boundary waited for the wake recipe"
        assert expected not in first
        assert expected not in render()
        assert len(calls) == 1
        release.set()
        assert published.wait(30)
        assert [line for line in render().splitlines() if line.startswith("unease: ")] == [expected]

        published.clear()
        readme.write_text(_notes(range(1, 4)), encoding="utf-8")
        assert expected in render()
        assert published.wait(30), "README edit did not bypass the receipt throttle"
        assert not [line for line in render().splitlines() if line.startswith("unease: ")]
        assert len(calls) == 2
    finally:
        release.set()


def test_boundary_throttles_failed_recipe_without_clearing_receipt(ledger, monkeypatch, caplog):
    home, room = ledger
    line = "unease: cut 10 of 20 README bytes at wake. Whole on disk."
    idle.publish_unease(room, "readme:work", line)
    receipt = room / "port/in/unease.md"
    stale = time.time() - idle.EVERY - 1
    os.utime(receipt, (stale, stale))
    original = receipt.read_bytes()
    stamp = receipt.stat().st_mtime_ns

    monkeypatch.setattr(loom, "propose", lambda *args: {
        "face": PROPOSED["quiet"], "token": "quiet", "fact": "quiet:test",
    })
    monkeypatch.setattr(nextboot, "reserved", lambda room: 0)
    # Give the scheduler an exited worker reference, exercising restart too.
    exited = Thread()
    exited.start()
    exited.join()
    monkeypatch.setattr(idle, "_UNEASE_WORKER", exited)
    # Use a private queue so a worker left by another test cannot take this job.
    monkeypatch.setattr(idle, "_UNEASE_JOBS", SimpleQueue())
    failed = Event()
    calls = []
    run = subprocess.run

    def broken_recipe(args, *positional, **kwargs):
        if str(args[0]).endswith("/core/loom/wake"):
            calls.append(args[0])
            raise RuntimeError("recipe fixture failed")
        return run(args, *positional, **kwargs)

    class FailureLogged(logging.Handler):
        def emit(self, record):
            if record.name == idle.__name__ and "recipe fixture failed" in record.getMessage():
                failed.set()

    monkeypatch.setattr(subprocess, "run", broken_recipe)
    facts = read_facts(home)
    context = SimpleNamespace(thread="work", fuel="", why=None, shell="fake")
    logger = logging.getLogger()
    handler = FailureLogged()
    logger.addHandler(handler)
    try:
        assert line in loom._render_boundary(home, facts, room.name, 1, context)
        assert failed.wait(30)
        assert not idle.unease_pending(home, "work")
        for _ in range(4):
            assert line in loom._render_boundary(home, facts, room.name, 1, context)
            assert not idle.unease_pending(home, "work")
    finally:
        logger.removeHandler(handler)
    assert len(calls) == 1
    assert caplog.text.count("recipe fixture failed") == 1
    assert receipt.read_bytes() == original
    assert receipt.stat().st_mtime_ns == stamp
