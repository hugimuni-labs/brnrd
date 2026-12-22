"""Two homes, one remote: each install's ledger folder travels on
refs/ledger/<install>, and a router that takes the inbox lease over grants
nothing until it holds the previous holder's ledger at the sha its lease
carried."""

from __future__ import annotations

import shutil
import subprocess

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.router import GATE_MIN_TTL, Router
from brr.loom.runtime.shuttle import segments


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


def _remote(tmp_path):
    remote = tmp_path / "self.git"
    subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)
    return remote


def _note(home, n):
    return append(home, Fact(kind="note", by="loom:" + home.install_id(),
                             id=f"note:{home.install_id()}:{n}", data={"n": n}))


def test_a_sealed_segment_keeps_its_cut_when_the_file_grows():
    lines = b"".join(b"%05d\n" % n for n in range(100))
    before = segments(lines, 64)
    after = segments(lines + b"x" * 10 + b"\n", 64)
    assert b"".join(before) == lines
    assert after[:-1] == before[:-1] and all(len(s) >= 64 for s in before[:-1])


def test_a_peers_folder_arrives_and_then_grows_in_place(tmp_path):
    remote = _remote(tmp_path)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 100)
    _note(a_home, 1)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert "note:aaaa:1" in {f.id for f in read_facts(b_home)}

    folder = b_home.root / "ledger/facts/aaaa"
    inodes = {p.name: p.stat().st_ino for p in folder.glob("*.jsonl")}
    _note(a_home, 2)
    a.gate.clock.now += 60
    a.begin_tick(read_facts(a_home))
    b.gate.clock.now += 60
    b.begin_tick(read_facts(b_home))
    assert "note:aaaa:2" in {f.id for f in read_facts(b_home)}
    assert {p.name: p.stat().st_ino for p in folder.glob("*.jsonl")} == inodes
    # Nothing of b's travels into its own folder from the remote.
    assert not (a_home.root / "ledger/facts/aaaa/bbbb").exists()


def test_a_takeover_grants_only_with_the_previous_holders_ledger(tmp_path):
    remote = _remote(tmp_path)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 9_000)
    a.begin_tick(read_facts(a_home))
    b.begin_tick(read_facts(b_home))
    assert a.armed() and not b.armed()

    renew = GATE_MIN_TTL / 3 + 1
    a.gate.clock.now += renew
    a.begin_tick(read_facts(a_home))
    b.gate.clock.now += 60
    b.begin_tick(read_facts(b_home))
    # b has a's gen-1 router fact from that sync, the hour-old view
    # an earlier router fact let through. Now b stops fetching ledgers.
    assert "router:1" in {f.id for f in read_facts(b_home)}
    sync = b.shuttle.sync
    b.shuttle.sync = lambda **_: []

    # a writes, renews once more (its ledger rides the renewal), then dies.
    _note(a_home, 7)
    a.gate.clock.now += renew
    a.begin_tick(read_facts(a_home))
    b.gate.clock.now += renew
    b.begin_tick(read_facts(b_home))  # sees the renewal, counts from here
    b.gate.clock.now += GATE_MIN_TTL + 20

    # b takes the lease but does not grant.
    b.begin_tick(read_facts(b_home))
    assert b.gate_lease is not None and b.gate_lease.gen == 2
    assert not b.armed()

    b.shuttle.sync = sync
    b.gate.clock.now += GATE_MIN_TTL / 3 + 1
    b.begin_tick(read_facts(b_home))
    assert b.armed()
    assert "note:aaaa:7" in {f.id for f in read_facts(b_home)}


def test_a_wiped_gate_repo_still_renews(tmp_path):
    remote = _remote(tmp_path)
    home = _home(tmp_path, "aaaa", remote)
    a = _router(home, 100)
    _note(home, 1)
    a.begin_tick(read_facts(home))
    assert a.armed()

    shutil.rmtree(home.root / "ledger/git")
    a = _router(home, 100)
    _note(home, 2)
    a.begin_tick(read_facts(home))
    assert a.armed()
    a.gate.clock.now += GATE_MIN_TTL / 3 + 1
    a.begin_tick(read_facts(home))
    assert a.armed() and a.gate_lease is not None


def test_renewal_state_and_compacted_segments_replace_the_peers_old_tree(tmp_path):
    import json
    from brr.loom.runtime.renewals import NAME, compact, snapshots
    remote = _remote(tmp_path)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 100)
    # A legacy ledger with enough renewals to have several sealed segments.
    legacy = [Fact(kind="router.renewed", by="loom:aaaa", id=f"legacy:{n}",
                   data={"install": "aaaa", "gen": 1, "until": 100 + n}) for n in range(50)]
    path = a_home.facts_dir() / "loom.jsonl"
    path.write_text("".join(json.dumps(f.row()) + "\n" for f in legacy))
    _note(a_home, 1)
    a.shuttle.size = 1024
    before = a.shuttle.pack()
    b.shuttle.gate.repo.mkdir(parents=True, exist_ok=True)
    # Materialize through real git transport so all peer bytes belong to that tree.
    a.shuttle.gate.git(["push", "--quiet", str(remote), f"{before}:{a.shuttle.ref}"])
    b.shuttle.gate.git(["fetch", "--quiet", str(remote), f"{a.shuttle.ref}:{a.shuttle.ref}"])
    b.shuttle._write("aaaa", before)
    folder = b_home.root / "ledger/facts/aaaa"
    assert len(list(folder.glob("loom.*.jsonl"))) > 1
    compact(a_home)
    after = a.shuttle.pack()
    assert after != before
    a.shuttle.gate.git(["push", "--quiet", str(remote), f"{after}:{a.shuttle.ref}"])
    b.shuttle.gate.git(["fetch", "--quiet", str(remote), f"{a.shuttle.ref}:{a.shuttle.ref}"])
    b.shuttle._write("aaaa", after)
    assert len(list(folder.glob("loom.*.jsonl"))) == 1
    assert (folder / NAME).exists()
    assert snapshots(b_home) == [legacy[-1]]
    assert not any(f.kind == "router.renewed" for f in read_facts(b_home))
    assert "note:aaaa:1" in {f.id for f in read_facts(b_home)}


def test_peer_file_replacement_invalidates_checkpoint(tmp_path):
    import json
    import pytest
    from brr.loom.runtime.checkpoint import Fallback, load_views
    from brr.loom.runtime.threadviews import Checkpointer
    remote = _remote(tmp_path)
    a_home, b_home = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    a, b = _router(a_home, 100), _router(b_home, 100)
    fact = Fact(kind="letter", by="strand:s-aaaa-x", id="s-x/1",
                hlc=(5, 0, "aaaa"), at="2026-01-01T00:00:05+00:00",
                data={"id": "s-x/1", "to": "thread:work", "from": "s-aaaa-x",
                      "body": "A" * 600})
    path = a_home.facts_dir() / "work.jsonl"
    line = json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n"
    path.write_text(line)
    before_sha = a.shuttle.pack()
    a.shuttle.gate.git(["push", "--quiet", str(remote), f"{before_sha}:{a.shuttle.ref}"])
    b.shuttle.gate.repo.mkdir(parents=True, exist_ok=True)
    b.shuttle.gate.git(["fetch", "--quiet", str(remote), f"{a.shuttle.ref}:{a.shuttle.ref}"])
    b.shuttle._write("aaaa", before_sha)
    peer = b_home.root / "ledger" / "facts" / "aaaa" / "work.jsonl"
    own = Fact(kind="lease", by="loom:bbbb", id="lease:work:1", hlc=(1, 0, "bbbb"),
               at="2026-01-01T00:00:01+00:00",
               data={"thread": "work", "strand": "s-work", "gen": 1})
    (b_home.facts_dir() / "seed.jsonl").write_text(
        json.dumps(own.row(), sort_keys=True, separators=(",", ":")) + "\n")
    Checkpointer(b_home).step(force=True)
    load_views(b_home)
    raw = path.read_bytes()
    changed = raw.replace(b'"body":"AAAA', b'"body":"BBBB', 1)
    assert len(changed) == len(raw) and changed != raw and changed[-256:] == raw[-256:]
    path.write_bytes(changed)
    after_sha = a.shuttle.pack()
    assert after_sha != before_sha
    a.shuttle.gate.git(["push", "--quiet", str(remote), f"{after_sha}:{a.shuttle.ref}"])
    b.shuttle.gate.git(["fetch", "--quiet", str(remote), f"{a.shuttle.ref}:{a.shuttle.ref}"])
    inode = peer.stat().st_ino
    b.shuttle._write("aaaa", after_sha)
    assert peer.stat().st_ino != inode
    with pytest.raises(Fallback, match="generation changed"):
        load_views(b_home)


def test_peer_replacement_with_same_sampled_bytes_falls_back(tmp_path):
    """Same size, first 4096 bytes and last 256 bytes as the checkpointed peer
    file: Shuttle._write's replace branch still invalidates the frontier."""
    import pytest
    from brr.loom.runtime.checkpoint import Fallback, load_views
    from brr.loom.runtime.threadviews import Checkpointer
    from test_checkpoint_reads import initial_rows, row, write_rows
    remote = _remote(tmp_path)
    a_home, b_home = _home(tmp_path, 'aaaa', remote), _home(tmp_path, 'bbbb', remote)
    a, b = _router(a_home, 100), _router(b_home, 100)
    write_rows(a_home, [row(0, 'note', ident='head', data={'body': 'H' * 4300}),
                        *initial_rows(), row(7, 'note', data={'body': 'T' * 400})], 'work.jsonl')
    write_rows(b_home, [row(1, 'note', ident='own', data={'body': 'own'}, install='bbbb')])
    path = a_home.facts_dir() / 'work.jsonl'

    def sync():
        sha = a.shuttle.pack()
        a.shuttle.gate.git(['push', '--quiet', str(remote), f'{sha}:{a.shuttle.ref}'])
        b.shuttle.gate.repo.mkdir(parents=True, exist_ok=True)
        b.shuttle.gate.git(['fetch', '--quiet', str(remote), f'{a.shuttle.ref}:{a.shuttle.ref}'])
        b.shuttle._write('aaaa', sha)

    sync()
    Checkpointer(b_home).step(force=True)
    assert 'w-work' in load_views(b_home)['wishes'].to_wishes()
    raw = path.read_bytes()
    lines = raw.splitlines(keepends=True)
    i = next(i for i, line in enumerate(lines) if b'"kind":"wish"' in line)
    lines[i] = lines[i].replace(b'"kind":"wish"', b'"kind":"note"')
    changed = b''.join(lines)
    assert changed != raw and len(changed) == len(raw)
    assert changed[:4096] == raw[:4096] and changed[-256:] == raw[-256:]
    path.write_bytes(changed)
    sync()
    peer = b_home.root / 'ledger' / 'facts' / 'aaaa' / 'work.jsonl'
    assert peer.read_bytes() == changed
    with pytest.raises(Fallback, match='generation changed'):
        load_views(b_home)


def test_late_install_history_preserves_the_original_inbox_reply(tmp_path):
    import json

    import pytest

    from brr.loom.runtime.checkpoint import Fallback
    from brr.loom.runtime.ledger import LedgerReader
    from brr.loom.runtime.owners import mail_by_thread
    from brr.loom.runtime.routerviews import load_shared
    from brr.loom.runtime.threadviews import Checkpointer

    remote = _remote(tmp_path)
    home, peer = _home(tmp_path, "aaaa", remote), _home(tmp_path, "bbbb", remote)
    local = home.facts_dir()
    a, b = _router(home, 100), _router(peer, 100)

    def fact(kind, ident, clock, install, data, by=None):
        return json.dumps(Fact(kind=kind, id=ident, by=by or f"loom:{install}",
                               hlc=(clock, 0, install), data=data).row()) + "\n"

    def attempt(install, strand):
        return dict(install=install, strand=strand, gen=624, thread="inbox")

    original = attempt(local.name, "s-local")
    visiting = attempt("bbbb", "s-other")
    (local / "loom.jsonl").write_text(
        fact("router", "router:2033", 30, local.name, {"gen": 2033})
        + fact("lease", "lease:inbox:624", 40, local.name, dict(original, router_gen=2033))
        + fact("letter", "ask", 50, local.name, {"id": "ask", "to": "thread:inbox"}, "person:test")
        + fact("speech", "receipt", 70, local.name, {"state": "sent", "key": "reply"})
        + fact("released", "released:inbox:624", 80, local.name, original)
        + fact("lease", "lease:inbox:625", 90, local.name,
               dict(original, strand="s-next", gen=625, router_gen=2033))
    )
    (local / "s-local.jsonl").write_text(
        fact("letter", "reply", 60, local.name,
             {"gen": 624, "re": "ask", "to": "channel:test", "id": "reply"}, "strand:s-local")
    )
    reader = LedgerReader()
    main = {"inbox": {"status": "open"}}
    assert not mail_by_thread(reader.now(home), main).get("inbox")

    (peer.facts_dir() / "loom.jsonl").write_text(
        fact("router", "router:2032", 10, "bbbb", {"gen": 2032})
        + fact("lease", "lease:inbox:624", 20, "bbbb", dict(visiting, router_gen=2032))
        + fact("released", "released:inbox:624", 25, "bbbb", visiting)
    )
    checkpointer = Checkpointer(home)
    checkpointer.step(force=True)
    assert not mail_by_thread(load_shared(home), main).get("inbox")
    sha = b.shuttle.pack()
    b.gate.git(["push", "--quiet", str(remote), f"{sha}:{b.shuttle.ref}"])
    assert a.shuttle.sync(holding=True) == ["bbbb"]
    assert not mail_by_thread(reader.now(home), main).get("inbox")
    with pytest.raises(Fallback, match="late fact"):
        load_shared(home)
    checkpointer.step(force=True)
    assert not mail_by_thread(load_shared(home), main).get("inbox")
