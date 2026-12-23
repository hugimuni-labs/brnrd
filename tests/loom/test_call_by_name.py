"""Opening pins are part of the landed assignment, not a later ledger race."""
import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import write_send, PortError
from brr.loom.runtime.router import pinned_to, _header
from brr.loom.runtime.project import fold
from brr.loom.runtime.__main__ import main
from test_wishes import ledger  # noqa: F401


def test_opening_pin_is_visible_without_the_openers_ledger_and_retry_is_exact(ledger):
    home, seat = ledger
    append(home, Fact(kind="machines.name", by="loom:aaaa", id="name",
                      data={"install": "aaaa", "name": "Desk"}))
    kwargs = dict(to="thread:named", sender="s-aaaa-test", body="Named work", on="dEsK",
                  repo_sources=["none"], wish="new:Named work")
    ident = write_send(seat, **kwargs)
    assert pinned_to([], "named", home) == "aaaa"
    assert write_send(seat, **kwargs) == ident
    with pytest.raises(PortError, match="only for opening"):
        write_send(seat, to="thread:named", sender="s-aaaa-test", body="Move", on="Desk")
    assert main(["machines", "--home", str(home.root), "unpin", "named"]) == 0
    assert pinned_to(read_facts(home), "named", home) is None


def test_unknown_name_writes_nothing_and_body_cannot_later_pin(ledger, monkeypatch):
    home, seat = ledger
    before = read_facts(home)
    with pytest.raises(ValueError, match="unknown computer"):
        write_send(seat, to="thread:typo", sender="s-aaaa-test", body="Work", on="Nobody")
    assert read_facts(home) == before
    assert not home.routable("typo")
    assert main(["send", "--room", str(seat), "--to", "thread:work", "--on", "Desk",
                 "--forward", "--re", "missing"]) != 0
    assert main(["send", "--room", str(seat), "--to", "thread:work", "--on", "Desk",
                 "--reopen", "again"]) != 0
    monkeypatch.setenv("BRNRD_ROOM", str(seat))
    assert main(["machines", "--home", str(home.root), "pin", "work", "aaaa"]) != 0
    assert main(["machines", "--home", str(home.root), "unpin", "work"]) != 0
    assert not [f for f in read_facts(home) if f.kind == "machines.pin"]


def test_origin_header_survives_pin_changes(ledger):
    home, seat = ledger
    facts = read_facts(home)
    facts += [Fact(kind="machines.name", by="loom:aaaa", data={"install": "aaaa", "name": "Desk"}),
              Fact(kind="machines.name", by="loom:bbbb", data={"install": "bbbb", "name": "Laptop"}),
              Fact(kind="lease", by="loom:bbbb", data={"thread": "work", "strand": "s-bbbb-writer", "gen": 1, "install": "bbbb"}),
              Fact(kind="machines.pin", by="person:operator", data={"thread": "work", "install": "aaaa"})]
    facts.append(Fact(kind="lease", by="loom:aaaa", data={"thread": "work", "strand": "s-bbbb-writer", "gen": 2, "install": "aaaa"}))
    letter = Fact(kind="letter", by="strand:s-bbbb-writer", data={"gen": 1})
    from types import SimpleNamespace
    assert "Laptop · sent through Desk" in _header(SimpleNamespace(accepted=facts), letter, facts, home=home)


@pytest.mark.parametrize("moment", ["opening", "later", "old-build", "reserved"])
def test_two_installs_open_route_and_send_once_through_leader(ledger, tmp_path, moment, monkeypatch):
    """Real send -> landed main -> shuttle -> route -> send -> speak_out."""
    import json
    import subprocess
    import time
    from brr.loom.runtime.config import set_value
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.loom import _ingest
    from brr.loom.runtime.selfrepo import git
    from brr.loom.runtime.router import Router
    from test_lifecycle import bodies

    a_home, seat = ledger
    person = a_home.root / "self/people/test"
    person.mkdir(parents=True, exist_ok=True)
    (person / "channels.toml").write_text('channels = ["fake:42"]\n')
    git(a_home.root / "self", "add", "people/test/channels.toml")
    git(a_home.root / "self", "commit", "-m", "test: known direct chat")
    remote = tmp_path / "shared.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    from _step import home_with_install
    b_home = home_with_install(tmp_path / "peer", "bbbb")
    b_home.root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", str(a_home.root / "self"), str(b_home.root / "self")], check=True)
    for home, name in ((a_home, "Desk"), (b_home, "Laptop")):
        set_value(home.root, "lease_remote", str(remote))
        set_value(home.root, "name", name)
        set_value(home.root, "connectors", ["fake"])
        import shutil
        from brr.loom.runtime.adapters import resolve
        bundled = resolve(home, "fake", "connectors")
        local = home.root / "loom/connectors/fake"
        shutil.copytree(bundled, local)
        (local / "scope").write_text("global\n")
        from brr.loom.runtime.connector_ownership import migrate
        migrate(home)
    append(a_home, Fact(kind="router", by="loom:aaaa", id="full-router", data={"gen": 1, "install": "aaaa"}))
    a, b = Router(a_home), Router(b_home)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    # Genuine transport, without waiting a minute between deliberate steps.
    def carry():
        a.gate_lease = a.gate.renew(a.gate_lease, a.gate_ttl)
        assert a.gate_lease is not None
        for router in (b, a, b):
            router.shuttle._beat = None
            router.shuttle.sync(holding=router.armed())
    carry()
    from test_project_repos import _source, _note
    project_remote, _ = _source(tmp_path)
    assert main(["send", "--room", str(seat), "--to", "thread:named", "--on", "lApToP",
                 "--repo", str(project_remote), "--wish", "new:Named work", "Named work"]) == 0
    # Fake's real adapter requires a policy; the custom body stays alive for
    # the test to act as its hand through the normal send entry point.
    repo = a_home.root / "self"
    (repo / "threads/named/policy").write_text("quit-now\n")
    git(repo, "add", "threads/named/policy")
    git(repo, "commit", "-m", "test: choose policy")
    git(repo, "push", str(remote), "main:main")
    git(b_home.root / "self", "fetch", str(remote), "main")
    git(b_home.root / "self", "merge", "--ff-only", "FETCH_HEAD")
    assert pinned_to([], "named", b_home) == "bbbb"
    _ingest(a_home)
    carry()
    from brr.loom.runtime.gitlease import ALIVE
    from brr.loom.runtime.home import notice_id
    notice_key = notice_id("computer-waiting", "named")
    if moment == "later":
        a.route(read_facts(a_home), {}, ("fake", "haiku"))
        assert not any(f.id == notice_key for f in read_facts(a_home))
    if moment == "reserved":
        append(a_home, Fact(kind="lease", by="loom:bbbb", data={
            "thread": "named", "strand": "s-bbbb-reserved", "gen": 1, "install": "bbbb",
            "pin": "bbbb", "router_gen": 1, "shell": "fake", "core": "haiku", "repos": []}))
    from brr.loom.runtime import presence
    monkeypatch.setattr(presence, "wall_clock", lambda: time.time() + 401)
    at = time.time() - 400
    sha = b.gate._commit({"at": at})
    update = f":{ALIVE}bbbb" if moment == "old-build" else f"{sha}:{ALIVE}bbbb"
    assert b.gate.git(["push", "--force", str(remote), update]).returncode == 0
    a.gate.poll()
    for _ in range(2):
        a.route(read_facts(a_home), {}, ("fake", "haiku"))
    notices = [f for f in read_facts(a_home) if f.id == notice_key]
    assert len(notices) == 1
    assert notices[0].data["to"] == "thread:work"
    wording = notices[0].data["body"]
    assert ("last heard from at" if moment == "old-build" else "is asleep; last seen at") in wording
    if moment != "old-build":
        from brr.loom.runtime.presence import stamp
        assert stamp(max(at, presence.last_fact(read_facts(a_home), "bbbb"))) in wording
    assert not [f for f in read_facts(a_home) if f.kind == "lease" and f.data.get("thread") == "named"
                and f.data.get("install") == "aaaa"]
    if moment == "reserved":
        return  # A reservation is not the start of work.
    bodies(b_home.root, 'import time\ntime.sleep(30)\n')
    running = {}
    try:
        b.route(read_facts(b_home), running, ("fake", "haiku"))
        grants = [f for f in read_facts(b_home) if f.kind == "lease" and f.data.get("thread") == "named"]
        assert len(grants) == 1, [(f.kind, f.data) for f in read_facts(b_home) if f.kind == "letter"]
        lease = grants[0]
        assert lease.data["install"] == lease.data["pin"] == "bbbb"
        assert any(f.kind == "body.started" and f.data.get("strand") == lease.data["strand"] for f in read_facts(b_home))
        # Scripted hand of the sleeping fake body, through the real publish
        # caller and real remote ownership read, with no patched fence.
        from brr.loom.runtime.loom import _fenced
        from brr.loom.runtime.publish import publish
        room = b_home.room(lease.data["strand"])
        checkout = room / "widget"
        assert _fenced(b_home, read_facts(b_home))
        _note(checkout, room, "proof.txt", "Laptop did this work\n")
        published = publish(room, "widget")
        assert git(project_remote, "rev-parse", "refs/heads/loom/named").stdout.strip() == published.commit
        receipts = [f for f in read_facts(b_home) if f.kind == "branch.published"]
        assert len(receipts) == 1
        assert not [f for f in read_facts(a_home) if f.kind == "branch.published"]
        assert not any((a_home.root / "rooms").glob("*/widget"))
        reply = write_send(b_home.room(lease.data["strand"]), to="channel:fake/42",
                           sender=lease.data["strand"], body="The Laptop answer")
        _ingest(b_home)
        carry()
        for _ in range(2):
            a.speak_out(read_facts(a_home))
        sent = [json.loads(line) for line in (a_home.root / "loom/channel-fake.jsonl").read_text().splitlines()]
        assert len([row for row in sent if row["key"] == reply]) == 1
        assert "Laptop · sent through Desk" in sent[0]["text"]
        assert "The Laptop answer" in sent[0]["text"]
    finally:
        for body in running.values():
            body.proc.terminate()
            body.proc.wait(timeout=10)
            body.close_log()
