"""The board's recompute pace (reap-cost, 2026-12-07): a fast ledger cannot take the core, and a
person's own letter does not wait for it. And the two shortcuts that must not change a byte."""

from datetime import datetime, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import board as board_module
from brr.loom.runtime.board import Parts
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.snapshot import _iso, assemble

from _step import write_thread

README = "---\nid: web\nstatus: open\ntense: plan\nopened-by: thread:inbox\n---\n# The web thread\n"


@pytest.fixture
def paced(tmp_path, monkeypatch):
    root = tmp_path / "home"
    write_thread(root, "web", README, "answer-fast", wait="0")
    computed, cpu, wall = [], [0.0], [100.0]
    real = board_module.compute

    def compute(*args, **kwargs):
        computed.append(1)
        cpu[0] += 2.0  # every compute costs two CPU seconds
        return real(*args, **kwargs)
    monkeypatch.setattr(board_module, "compute", compute)
    monkeypatch.setattr(board_module.time, "thread_time", lambda: cpu[0])
    parts = Parts(Home(root), lambda: load_config(root), pace=6.0, clock=lambda: wall[0])
    yield parts, computed, wall


def agent(parts, body):
    ident = f"loom/{body}"  # anything but a person: here the loom's own letter
    append(parts.home, Fact(kind="letter", by="loom:aaaa", id=ident,
                            data={"id": ident, "to": "thread:web", "body": body, "from": "loom"}))


def bodies(parts):
    return [row["body"] for row in parts.parts["thread/web"]["letters"]]


def test_a_change_inside_the_pace_waits_and_is_then_computed(paced):
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    agent(parts, "second")
    wall[0] += 11.0  # pace 6 x 2 s of CPU: not before 12 s
    parts.step()
    assert len(computed) == 1 and bodies(parts) == ["first"]
    wall[0] += 1.0
    parts.step()
    assert len(computed) == 2 and bodies(parts) == ["first", "second"]


def test_a_persons_letter_does_not_wait(paced):
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    inject_letter(parts.home.root, to="thread:web", body="from ada", sender="p-ada")
    parts.step()
    assert len(computed) == 2 and "from ada" in bodies(parts)
    # held in the parts now: the next change waits again
    agent(parts, "third")
    parts.step()
    assert len(computed) == 2


def test_a_reply_to_a_person_does_not_wait(paced):
    """A reply to the person's channel shows at once, as their own letter does (his 2026-12-10 20:54Z: replies
    appeared a minute late); a letter between threads still waits."""
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    ident = "s-test/reply"
    append(parts.home, Fact(kind="letter", by="strand:s-test", id=ident,
                            data={"id": ident, "to": "channel:chat/42", "body": "the reply", "from": "s-test"}))
    parts.step()
    assert len(computed) == 2
    agent(parts, "third")
    parts.step()
    assert len(computed) == 2


def test_no_pace_computes_every_change(paced):
    parts, computed, _ = paced
    parts.pace = 0.0
    for body in ("one", "two"):
        agent(parts, body)
        parts.step()
    assert len(computed) == 2


@pytest.mark.parametrize("value", [
    "2026-12-07T07:04:30.031021+00:00", "2026-12-07T07:04:30+00:00", "2026-12-07T09:04:30+02:00",
    "2026-12-07T07:04:30Z", 1796627070.9, "2026-12-07T07:04+00:00", "2026-12-07T07:04:30.5+00:00",
])
def test_a_shortcut_time_reads_as_the_parsed_one(value):
    when = (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, float)
            else datetime.fromisoformat(value.replace("Z", "+00:00")))
    assert _iso(value) == when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_a_skipped_section_is_the_only_difference(paced):
    parts, _, _ = paced
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    facts, config = read_facts(parts.home), load_config(root)
    whole = assemble(parts.home, facts, config)
    cut = assemble(parts.home, facts, config, skip=("log",))
    assert whole.pop("log") and "log" not in cut
    assert {k: v for k, v in whole.items() if k != "at"} == {k: v for k, v in cut.items() if k != "at"}
