"""An overrun records where the step was, and every step the loop gets past is progress."""

from __future__ import annotations

import time

from brr.loom.runtime.health import Health
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts


def _health(tmp_path, lines):
    home = Home(tmp_path / "aaaa", install="aaaa")
    home.root.mkdir(parents=True, exist_ok=True)
    return home, Health(home, [], lambda _home, line: lines.append(line))


def test_an_overrun_names_the_frame_the_step_was_in(tmp_path):
    lines: list[str] = []
    home, health = _health(tmp_path, lines)

    def stuck_here():
        deadline = time.monotonic() + 10
        while not any(f.kind == "loom.degraded" for f in read_facts(home)):
            assert time.monotonic() < deadline
            time.sleep(0.01)

    health.guard("tick_once", stuck_here, overrun=0.05)

    [fact] = [f for f in read_facts(home) if f.kind == "loom.degraded"]
    assert any(frame.endswith(":stuck_here") for frame in fact.data["stack"])
    assert any(line.startswith("overrun: tick_once at ") and "stuck_here" in line for line in lines)


def test_progress_is_called_after_a_step_passes_or_fails(tmp_path):
    _home_, health = _health(tmp_path, [])
    calls: list[int] = []
    health.progress = lambda: calls.append(1)

    health.guard("one", lambda: None)
    health.guard("two", lambda: 1 / 0, backoff=False)

    assert len(calls) == 2
