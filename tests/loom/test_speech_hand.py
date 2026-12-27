"""A send leaves the loop: the being keeps hearing while it speaks (speech.py)."""

import json
import threading
import time

import pytest

from brr.loom.runtime import router as router_module
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.loom import _ingest
from brr.loom.runtime.port import write_send
from brr.loom.runtime.router import Router
from brr.loom.runtime.speech import Speaker

from _step import wait_until
from test_wishes import ledger  # noqa: F401  (ledger is a fixture)

CHANNEL = "channel:mine/42"


@pytest.fixture
def home(ledger):
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    return home, seat


def _carried(home):
    path = home.root / "loom/channel-fake.jsonl"
    return [json.loads(line)["key"] for line in path.read_text().splitlines()] if path.exists() else []


def _spoken(home, key):
    return any(f.kind == "speech" and key in f.id for f in read_facts(home))


@pytest.fixture
def held(monkeypatch):
    """``speak`` waits for the test's word before it sends, as a slow connector would."""
    gate, calls, real = threading.Event(), [], router_module.speak

    def slow(*args, **kwargs):
        calls.append(args[2])
        assert gate.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(router_module, "speak", slow)
    return gate, calls


def test_the_loop_hands_the_send_over_and_records_it_on_a_later_pass(home, held):
    home, seat = home
    gate, calls = held
    key = write_send(seat, to=CHANNEL, sender=seat.name, body="first")
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    try:
        facts = router.begin_tick(read_facts(home))
        assert router.armed()
        began = time.monotonic()
        router.speak_out(facts)
        assert time.monotonic() - began < 2  # the loop did not wait on the connector
        wait_until(lambda: calls == [key], 5, "the hand did not take the send")
        router.speak_out(facts)  # in flight: not handed again
        assert calls == [key] and router.speaker.busy(key)
        gate.set()
        wait_until(lambda: _spoken(home, key), 10, "the send did not land")
        assert router.speaker.settle(5)
        router.speak_out(facts)
        assert not router.speaker.busy(key)
        assert any(f.kind == "speech" and key in f.id for f in facts)
        assert _carried(home) == [key]
        router.speak_out(router.begin_tick(read_facts(home)))
        assert calls == [key] and _carried(home) == [key]  # never sent twice
    finally:
        gate.set()
        router.speaker.close()


def test_two_letters_to_one_chat_go_in_the_order_they_were_handed(home, held):
    home, seat = home
    gate, calls = held
    first = write_send(seat, to=CHANNEL, sender=seat.name, body="first")
    second = write_send(seat, to=CHANNEL, sender=seat.name, body="second")
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    try:
        router.speak_out(router.begin_tick(read_facts(home)))
        gate.set()
        wait_until(lambda: _spoken(home, first) and _spoken(home, second), 10, "the sends did not land")
        # One thread sends: the connector carries them in the order the loop handed them.
        assert sorted(calls) == sorted([first, second]) and _carried(home) == calls
    finally:
        gate.set()
        router.speaker.close()


def test_a_refusal_in_the_hand_is_said_to_the_drafting_thread(home, monkeypatch):
    home, seat = home

    def broken(*args, **kwargs):
        raise RuntimeError("the connector is gone")

    monkeypatch.setattr(router_module, "speak", broken)
    key = write_send(seat, to=CHANNEL, sender=seat.name, body="first")
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    try:
        facts = router.begin_tick(read_facts(home))
        router.speak_out(facts)
        assert router.speaker.settle(5)
        router.speak_out(facts)
        [disposed] = [f for f in read_facts(home) if f.kind == "letter.disposed"]
        [row] = disposed.data["dispositions"]
        assert row["id"] == key and row["reason"] == "speech-refused"
        assert row["successor"]["to"] == "thread:work"
        assert (f"your message {key} to {CHANNEL} was refused: RuntimeError: the connector is gone"
                in row["successor"]["body"])
    finally:
        router.speaker.close()


def test_a_send_that_stepped_down_does_not_drop_the_next_ones_outcome(home, monkeypatch):
    home, seat = home
    calls = []

    def first_steps_down(*args, **kwargs):
        calls.append(args[2])
        if len(calls) == 1:
            return "stepped-down", None, []
        raise RuntimeError("the connector is gone")

    monkeypatch.setattr(router_module, "speak", first_steps_down)
    write_send(seat, to=CHANNEL, sender=seat.name, body="first")
    write_send(seat, to=CHANNEL, sender=seat.name, body="second")
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    try:
        facts = router.begin_tick(read_facts(home))
        router.speak_out(facts)
        assert router.speaker.settle(5) and len(calls) == 2
        # Both results come back in one batch; the step-down must not swallow the refusal after it.
        router.speak_out(facts)
        assert not router.granting
        disposed = [row for f in read_facts(home) if f.kind == "letter.disposed"
                    for row in f.data["dispositions"]]
        assert [row["id"] for row in disposed] == [calls[1]]
        assert disposed[0]["reason"] == "speech-refused"
    finally:
        router.speaker.close()


def test_reexec_waits_for_active_and_queued_sends_before_closing_inputs(home, held, monkeypatch):
    from brr.loom.runtime import loom
    from types import SimpleNamespace

    home, seat = home
    gate, calls = held
    first = write_send(seat, to=CHANNEL, sender=seat.name, body="first")
    second = write_send(seat, to=CHANNEL, sender=seat.name, body="second")
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    closed, execs = [], []
    inputs = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(loom.os, "execv", lambda *args: execs.append(args))
    try:
        router.speak_out(router.begin_tick(read_facts(home)))
        wait_until(lambda: len(calls) == 1, 5, "first send did not enter the hand")
        assert router.speaker.jobs.unfinished_tasks == 2  # one active, one queued
        assert loom._reexec({}, inputs, router.speaker) is False
        assert not closed and not execs and not _carried(home)
        gate.set()
        assert router.speaker.settle(5)
        assert loom._reexec({}, inputs, router.speaker) is True
        assert closed == [True] and len(execs) == 1
        assert sorted(_carried(home)) == sorted([first, second])
        # A successor reads durable receipts, without the old speaker's in-memory results.
        successor = Router(home)
        successor.speak_out(successor.begin_tick(read_facts(home)))
        assert sorted(_carried(home)) == sorted([first, second])
        assert len(calls) == 2
    finally:
        gate.set()
        router.speaker.settle(5)
        router.speaker.close()


def test_tick_stays_responsive_during_an_attachment_transport(home, tmp_path, monkeypatch):
    from pathlib import Path
    import subprocess

    from brr.loom.runtime import speak as transport
    from brr.loom.runtime.loom import tick_once
    from brr.loom.runtime.verbs_wishes import store_host_file

    home, seat = home
    file = tmp_path / "photo.png"
    file.write_bytes(b"fake image")
    stored = store_host_file(home, str(file))
    key = write_send(seat, to=CHANNEL, sender=seat.name, body="photo",
                     attach=f"{stored['sha256']} {stored['name']}")
    entered, release = threading.Event(), threading.Event()
    real_carries = transport.carries
    real_run = subprocess.run

    def carries(home):
        name, folder, flags = real_carries(home)["mine"]
        return {"mine": (name, folder, {*flags, "attach"})}

    def run(argv, *args, **kwargs):
        if Path(argv[0]).name != "out":
            return real_run(argv, *args, **kwargs)
        assert threading.current_thread().name == "speech"
        assert "attach-name: photo.png" in Path(argv[1]).read_text()
        entered.set()
        assert release.wait(30)
        return subprocess.CompletedProcess(argv, 0, '{"ids": [1], "attach": {"sent": true}}', "")

    monkeypatch.setattr(transport, "carries", carries)
    monkeypatch.setattr(subprocess, "run", run)
    _ingest(home)
    router = Router(home)
    router.speaker = Speaker(home)
    try:
        router.speak_out(router.begin_tick(read_facts(home)))
        assert entered.wait(5)
        began = time.monotonic()
        tick_once(home, {}, "fake", "fake", router)
        assert time.monotonic() - began < 1
        assert router.speaker.busy(key)
        assert not _spoken(home, key)
        release.set()
        assert router.speaker.settle(5)
        router.speak_out(router.begin_tick(read_facts(home)))
        assert _spoken(home, key)
    finally:
        release.set()
        router.speaker.close()
        router.speaker.thread.join(5)
