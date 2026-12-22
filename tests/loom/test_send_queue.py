"""A letter to a person survives a lapse of the inbox lease (courier PR 1).

Live, 2026-12-08 16:19Z: a tick stalled in cost accounting for 27 minutes,
the router row expired under it, and every ``send`` to Arseni was refused with
"this machine lost the inbox lease". Now the send is queued in ``port/out``
under the router gen it was drafted under. The same install sends it once it
holds every gen since; another install's gen in between holds it for review
and nothing reaches the platform.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _ingest
from brr.loom.runtime.port import PortError, parse_frontmatter, write_send
from brr.loom.runtime.router import GATE_MARGIN, GATE_MIN_TTL, Router

from _step import write_thread
from test_router_git_lease import Clock

CHANNEL = "channel:mine/42"
STRAND = "s-aaaa-first"
PAST = GATE_MIN_TTL + GATE_MARGIN + 1


def _home(tmp_path, install, remote):
    home = Home(tmp_path / install, install=install)
    write_thread(home.root, "first", "First", "quit-now")
    # A body's own process finds its home from the room, by this file.
    (home.root / "loom/install-id").write_text(install + "\n")
    (home.root / "loom/config.toml").write_text(
        f'lease_remote = "{remote}"\nrouter_ttl = 90\nconnectors = ["mine=fake"]\n')
    person = home.root / "self/people/ada"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text('channels = ["mine:42"]\n')
    return home


def _router(home, now):
    router = Router(home)
    router.gate.clock = Clock(now)
    return router


def _sent(home):
    path = home.root / "loom/channel-fake.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _lapsed_send(a_home, a, monkeypatch, capsys):
    """The tick is stuck: the local router row's deadline passes, and the body sends."""
    from brr.daemon2.leases import LocalLeaseAuthority
    from brr.loom.runtime import config
    from brr.loom.runtime.loom import _fenced
    authority = LocalLeaseAuthority(a_home.root / "ledger/leases", clock=config.loom_clock)
    until = authority._read(authority._paths("router")[0])["until"]
    real = config.loom_clock
    monkeypatch.setattr(config, "loom_clock", lambda: until + 1)
    assert _fenced(a_home, read_facts(a_home))
    key = write_send(a_home.room(STRAND), to=CHANNEL, sender=STRAND, body="Answer")
    monkeypatch.setattr(config, "loom_clock", real)
    assert "Queued for delivery" in capsys.readouterr().err
    port = a_home.room(STRAND) / "port/out" / f"{key.split('/')[1]}.md"
    assert parse_frontmatter(port.read_text())["router_gen"] == str(a.lease.gen)
    return key


@pytest.fixture
def pair(tmp_path, monkeypatch):
    # The fake connector declares no machine scope; under lease_remote a shared
    # connector needs one. Ownership is not what this replay tests: the lease is.
    from brr.loom.runtime import connector_ownership
    monkeypatch.setattr(connector_ownership, "allowed", lambda home, name, armed: armed())
    monkeypatch.setattr(connector_ownership, "require", lambda home, name, armed: None)
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a = _router(a_home, 100)
    a.begin_tick(read_facts(a_home))
    assert a.armed() and a.lease.gen == 1
    append(a_home, Fact(kind="lease", by="loom:aaaa", id="lease:first:1", data={
        "thread": "first", "strand": STRAND, "gen": 1, "install": "aaaa", "router_gen": 1}))
    return a_home, b_home, a


def test_a_send_during_a_lapse_is_queued_and_goes_once_when_the_same_install_holds_again(
        pair, monkeypatch, capsys):
    a_home, _b_home, a = pair
    key = _lapsed_send(a_home, a, monkeypatch, capsys)
    # The loom comes back: the same install takes the lease again, then ingests and speaks.
    a.gate.clock.now += PAST
    facts = a.begin_tick(read_facts(a_home))
    assert a.armed()
    facts = _ingest(a_home, facts)
    letter = next(f for f in facts if f.id == key)
    assert letter.data["router_gen"] == 1
    facts = a.speak_out(facts)
    a.speak_out(read_facts(a_home))
    assert [item["key"] for item in _sent(a_home)] == [key]
    assert any(f.kind == "speech" and f.data.get("key") == key and f.data["state"] == "sent"
               for f in read_facts(a_home))


def test_a_send_queued_before_another_install_took_over_is_held_not_sent(
        pair, monkeypatch, capsys):
    a_home, b_home, a = pair
    key = _lapsed_send(a_home, a, monkeypatch, capsys)
    # b takes inbox at gen 2; its router fact reaches a before a's loom ingests
    # the outbox. An ingest-time stamp would have carried gen 2 and let b speak.
    b = _router(b_home, 9_000)
    b.begin_tick(read_facts(b_home))
    assert not b.armed()
    for fact in read_facts(a_home):
        if fact.kind in ("router", "lease"):
            append(b_home, fact)
    b.gate.clock.now += PAST
    a.gate.clock.now += PAST
    b.begin_tick(read_facts(b_home))
    assert b.armed() and b.lease.gen == 2
    for fact in read_facts(b_home):
        if fact.kind == "router" and fact.data.get("install") == "bbbb":
            append(a_home, fact)
    facts = _ingest(a_home, read_facts(a_home))
    letter = next(f for f in facts if f.id == key)
    assert letter.data["router_gen"] == 1
    append(b_home, letter)
    b.speak_out(read_facts(b_home))
    a.speak_out(a.begin_tick(read_facts(a_home)))
    assert not a.armed()
    assert _sent(a_home) == [] and _sent(b_home) == []
    # Held for review: the drafting thread is told, the words stay in the ledger, never re-sent.
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import letter_owners
    assert letter_owners(read_facts(b_home), main_snapshot(b_home))[key].reason == "stale-speech"
    disposed = [d for f in read_facts(b_home) if f.kind == "letter.disposed"
                for d in f.data["dispositions"] if d["id"] == key]
    assert [d["reason"] for d in disposed] == ["stale-speech"]


def test_a_handed_lease_still_refuses_a_letter_to_a_person(pair, monkeypatch):
    a_home, _b_home, a = pair
    append(a_home, Fact(kind="lease.handed", by="loom:aaaa", id="lease.handed:1", data={
        "install": "aaaa", "gen": a.lease.gen, "prefer": "bbbb", "to": "bbbb"}))
    with pytest.raises(PortError, match="handed the inbox lease"):
        write_send(a_home.room(STRAND), to=CHANNEL, sender=STRAND, body="Answer")
    assert not list((a_home.room(STRAND) / "port/out").glob("*.md"))


def test_a_send_after_another_install_took_over_is_refused_and_nobody_sends_it(
        pair, monkeypatch, capsys):
    """The inbox's review of #3101: capture AFTER takeover. b holds gen 2 and its
    router fact is in a's ledger; a body still alive on a sends. A gen stamped now
    would be b's, and b would send a's words at once."""
    from brr.loom.runtime.loom import _fenced
    a_home, b_home, a = pair
    b = _router(b_home, 9_000)
    b.begin_tick(read_facts(b_home))
    for fact in read_facts(a_home):
        if fact.kind in ("router", "lease"):
            append(b_home, fact)
    b.gate.clock.now += PAST
    a.gate.clock.now += PAST
    b.begin_tick(read_facts(b_home))
    assert b.armed() and b.lease.gen == 2
    for fact in read_facts(b_home):
        if fact.kind == "router" and fact.data.get("install") == "bbbb":
            append(a_home, fact)
    a.begin_tick(read_facts(a_home))
    assert not a.armed() and _fenced(a_home, read_facts(a_home))
    with pytest.raises(PortError, match="does not hold the inbox lease .router gen 2 is bbbb's"):
        write_send(a_home.room(STRAND), to=CHANNEL, sender=STRAND, body="Answer")
    assert not list((a_home.room(STRAND) / "port/out").glob("*.md"))
    for fact in _ingest(a_home, read_facts(a_home)):
        if fact.kind == "letter" and fact.by == f"strand:{STRAND}":
            append(b_home, fact)
    b.speak_out(read_facts(b_home))
    a.speak_out(read_facts(a_home))
    assert _sent(a_home) == [] and _sent(b_home) == []


def test_a_body_on_an_install_that_never_held_the_lease_is_refused(pair):
    a_home, b_home, _a = pair
    for fact in read_facts(a_home):
        if fact.kind == "router":
            append(b_home, fact)
    append(b_home, Fact(kind="lease", by="loom:bbbb", id="lease:first:1", data={
        "thread": "first", "strand": "s-bbbb-first", "gen": 1, "install": "bbbb", "router_gen": 1,
        "pin": "bbbb"}))
    with pytest.raises(PortError, match="router gen 1 is aaaa's"):
        write_send(b_home.room("s-bbbb-first"), to=CHANNEL, sender="s-bbbb-first", body="Answer")
    with pytest.raises(PortError, match="no router gen is known"):
        write_send(_home(b_home.root.parent, "cccc", "unused").room("s-cccc-first"),
                   to=CHANNEL, sender="s-cccc-first", body="Answer")


def test_receipt_survives_delayed_route_and_replays_committed_transport(
        pair, monkeypatch, capsys):
    import time
    from types import SimpleNamespace

    from brr.loom.runtime import speak as transport
    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.outbound_receipts import collect

    home, _, router = pair
    room = home.room(STRAND)
    key = _lapsed_send(home, router, monkeypatch, capsys)
    now = time.time() + 120
    queued = collect(room, key, now=now)
    assert (queued.id, queued.state, queued.visibility) == (key, "queued", "unknown")
    assert _sent(home) == []

    router.gate.clock.now += PAST
    _ingest(home, router.begin_tick(read_facts(home)))
    routed = collect(room, key, now=now)
    assert (routed.state, routed.age_seconds, routed.platform_ids) == (
        "routed", queued.age_seconds, ())
    assert _sent(home) == []

    # The connector has sent and persisted its effect receipt, but the
    # process loses power before recording any platform IDs in the ledger.
    def interrupted(*args, **kwargs):
        raise SystemExit("lose process before ledger receipt")

    def connector_with_platform_id(*args, **kwargs):
        result = subprocess.run(*args, **kwargs)
        assert result.returncode == 0
        result.stdout = json.dumps({"ids": ["platform-1"]})
        return result

    with monkeypatch.context() as patch:
        patch.setattr(transport, "subprocess", SimpleNamespace(run=connector_with_platform_id))
        patch.setattr(transport, "append", interrupted)
        with pytest.raises(SystemExit, match="before ledger receipt"):
            transport.speak(home, router.lease, key, "Answer", channel=CHANNEL,
                            authorize=router.armed)
    assert [row["key"] for row in _sent(home)] == [key]
    assert collect(room, key, now=now).state == "routed"

    restarted = _router(home, router.gate.clock.now + PAST)
    facts = restarted.begin_tick(read_facts(home))
    assert restarted.armed()
    restarted.speak_out(facts)
    restarted.speak_out(read_facts(home))
    assert [row["key"] for row in _sent(home)] == [key]

    assert main(["receipt", key, "--room", str(room), "--json"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["id"] == key
    assert receipt["state"] == "confirmed"
    assert receipt["transport_state"] == "sent"
    assert receipt["platform_ids"] == ["platform-1"]
    assert receipt["visibility"] == "unknown"


def test_queued_send_survives_restart_promise_and_same_install_gen_bump(pair, monkeypatch, capsys):
    a_home, _b_home, a = pair
    key = _lapsed_send(a_home, a, monkeypatch, capsys)
    old_gen = a.gate_lease.gen
    a.promise_restart()
    recovered = _router(a_home, 100)
    facts = recovered.begin_tick(read_facts(a_home))
    assert recovered.armed() and recovered.gate_lease.gen == old_gen + 1
    assert recovered.gate.view('inbox')['ttl'] == recovered.gate_ttl
    facts = _ingest(a_home, facts)
    recovered.speak_out(facts)
    recovered.speak_out(read_facts(a_home))
    assert [item['key'] for item in _sent(a_home)] == [key]
