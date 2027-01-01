"""Two homes, one remote: each install's ledger folder travels on
refs/ledger/<install>, and a router that takes the inbox lease over grants
nothing until it holds the previous holder's ledger at the sha its lease
carried."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.gitlease import GitLeaseAuthority
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.router import GATE_MIN_TTL, Router
from brr.loom.runtime.shuttle import Shuttle, segments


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


def _offline(home):
    """A shuttle as a loom that just started has it: no cache, no remote."""
    gate = GitLeaseAuthority(home.root / "ledger/git", "none",
                             lambda args: subprocess.CompletedProcess(args, 128, "", ""))
    if not gate.repo.exists():
        subprocess.run(["git", "init", "--bare", "-q", str(gate.repo)], check=True)
    return Shuttle(home, gate, size=64)


def _one_by_one(folder, repo, size):
    """The tree built with one ``hash-object`` per blob, as every loom did
    before 2026-12-26: what the peers' folders are made of."""
    def git(*args, stdin=None):
        return subprocess.run(["git", "-C", str(repo), *args], input=stdin,
                              capture_output=True, check=True).stdout.decode().strip()
    subprocess.run(["git", "init", "--bare", "-q", str(repo)], check=True)
    pieces = {}
    for path in folder.iterdir():
        raw = path.read_bytes()
        raw = raw[:raw.rfind(b"\n") + 1]
        if path.name == "loom.jsonl":
            pieces.update({f"loom.{n:04d}.jsonl": s for n, s in enumerate(segments(raw, size))})
        elif path.suffix == ".jsonl":
            pieces[path.name] = raw
    return git("mktree", stdin="".join(
        f"100644 blob {git('hash-object', '-w', '--stdin', stdin=raw)}\t{name}\n"
        for name, raw in sorted(pieces.items())).encode())


def _tree_of(shuttle, sha):
    # Listing with sizes opens every blob, so a tree naming an absent one fails.
    shuttle._git("ls-tree", "-l", sha)
    shuttle._git("fsck", "--strict", "--no-dangling")
    return shuttle._git("rev-parse", sha + "^{tree}")


def test_a_pack_builds_the_tree_one_hash_per_file_built(tmp_path, monkeypatch):
    home = Home(tmp_path / "home", install="aaaa")
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "loom.jsonl").write_bytes(b"".join(b'{"n":%d}\n' % n for n in range(60)) + b'{"cut')
    (folder / "whole.jsonl").write_bytes(b'{"a":1}\n')
    (folder / "same.jsonl").write_bytes(b'{"a":1}\n')
    (folder / "crlf.jsonl").write_bytes(b'{"a":"\xc3\xa9"}\r\n\x00\n')
    (folder / "partial.jsonl").write_bytes(b'{"a":1}\n{"b":')
    (folder / "only-partial.jsonl").write_bytes(b'{"b":')
    grows = folder / "grows.jsonl"
    grows.write_bytes(b'{"g":1}\n')

    # A cold repo, every blob new; a file grows after its read, before git has it.
    before = _one_by_one(folder, tmp_path / "before.git", 64)
    run = subprocess.run

    def growing(args, *a, **kw):
        if b'{"g":1}' in (kw.get("input") or b""):
            with grows.open("ab") as handle:
                handle.write(b'{"late":1}\n')
        return run(args, *a, **kw)

    shuttle = _offline(home)
    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", growing)
        first = shuttle.pack()
    assert grows.read_bytes() == b'{"g":1}\n{"late":1}\n'
    assert _tree_of(shuttle, first) == before

    # The same loom sees the growth, and one that just started agrees.
    after = _one_by_one(folder, tmp_path / "after.git", 64)
    assert after != before
    second = shuttle.pack()
    assert _tree_of(shuttle, second) == after
    assert _offline(home).pack() == second

    # Several files and the loom's open segment move between two starts.
    for name in ("whole", "partial", "loom"):
        with (folder / f"{name}.jsonl").open("ab") as handle:
            handle.write(b'1}\n{"half')
    shuttle = _offline(home)
    assert _tree_of(shuttle, shuttle.pack()) == _one_by_one(folder, tmp_path / "moved.git", 64)


def test_the_first_pack_calls_git_as_often_for_a_thousand_files_as_for_ten(tmp_path, monkeypatch):
    """Each start of the loom hashed 3,652 files in 3,652 processes (2026-12-26)."""
    calls = []
    popen = subprocess.Popen.__init__
    monkeypatch.setattr(subprocess.Popen, "__init__",
                        lambda self, args, *a, **kw: calls.append(args) or popen(self, args, *a, **kw))
    cost = {}
    for count in (10, 1000):
        home = Home(tmp_path / str(count), install="aaaa")
        home.facts_dir().mkdir(parents=True, exist_ok=True)
        for n in range(count):
            (home.facts_dir() / f"s-{n}.jsonl").write_text(f'{{"n":{n}}}\n')
        (home.facts_dir() / "loom.jsonl").write_text('{"n":1}\n' * count)
        for start in ("new repo", "restart"):
            shuttle = _offline(home)
            calls.clear()
            assert shuttle.pack()
            # The ledger's repo only: the computer's name is one more call, once.
            cost[start, count] = sum(str(shuttle.gate.repo) in args for args in calls)
    assert cost["new repo", 1000] == cost["new repo", 10] <= 8, cost
    assert cost["restart", 1000] == cost["restart", 10] <= 5, cost


def test_a_blob_the_repo_lost_is_stored_again(tmp_path):
    home = Home(tmp_path / "home", install="aaaa")
    home.facts_dir().mkdir(parents=True, exist_ok=True)
    for n in range(3):
        (home.facts_dir() / f"s-{n}.jsonl").write_text(f'{{"n":{n}}}\n')
    shuttle = _offline(home)
    sha = shuttle.pack()
    blob = shuttle._git("rev-parse", sha + ":s-1.jsonl")
    (shuttle.gate.repo / "objects" / blob[:2] / blob[2:]).unlink()
    shuttle = _offline(home)
    assert shuttle.pack() == sha
    _tree_of(shuttle, sha)


@pytest.mark.parametrize("lost_facts", [False, True])
def test_restart_after_local_ledger_ref_rollback(tmp_path, lost_facts):
    remote = _remote(tmp_path)
    home = _home(tmp_path, "aaaa", remote)
    first = _router(home, 100)
    _note(home, 1)
    first.begin_tick(read_facts(home))
    shuttle = first.shuttle
    before_push = shuttle._local_sha(shuttle.ref)
    _note(home, 2)
    assert first.gate.renew(first.gate_lease, GATE_MIN_TTL)
    published = shuttle._local_sha(shuttle.ref)
    assert before_push != published

    # GitHub has the commit, but a reboot rolled the local ref back. The
    # restarted process can already have an unpublished commit of its own.
    shuttle._git("update-ref", shuttle.ref, before_push, published)
    _note(home, 3)
    restarted = _router(home, 1000)
    local = restarted.shuttle.pack()
    assert not shuttle._is_ancestor(published, local)
    if lost_facts:
        # Keep the published commit intact while simulating a missing local row.
        facts_file = home.facts_dir() / "loom.jsonl"
        lines = facts_file.read_bytes().splitlines(keepends=True)
        facts_file.write_bytes(b"".join(line for line in lines if b'"id":"note:aaaa:2"' not in line))
        restarted = _router(home, 1000)
        with pytest.raises(RuntimeError, match="missing published facts"):
            restarted.begin_tick(read_facts(home))
        assert not restarted.armed()
        assert shuttle._local_sha(shuttle.ref) == local
        return

    restarted.begin_tick(read_facts(home))
    recovered = shuttle._local_sha(shuttle.ref)
    assert restarted.armed()
    assert shuttle._is_ancestor(published, recovered)
    assert shuttle._is_ancestor(local, recovered)
    assert subprocess.check_output(["git", "-C", str(remote), "rev-parse", shuttle.ref], text=True).strip() == recovered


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
    a = _router(a_home, 1000)
    a.shuttle.size = 1024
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


@pytest.mark.parametrize("wiped", [False, True])
def test_restart_truncated_current_tip(tmp_path, wiped):
    remote = _remote(tmp_path)
    home = _home(tmp_path, "aaaa", remote)
    first = _router(home, 100)
    _note(home, 1)
    first.begin_tick(read_facts(home))
    _note(home, 2)
    assert first.gate.renew(first.gate_lease, GATE_MIN_TTL)
    published = subprocess.check_output(["git", "-C", str(remote), "rev-parse", first.shuttle.ref])
    if wiped:
        shutil.rmtree(home.root / "ledger/git")
    facts_file = home.facts_dir() / "loom.jsonl"
    lines = facts_file.read_bytes().splitlines(keepends=True)
    facts_file.write_bytes(b"".join(line for line in lines if b'"id":"note:aaaa:2"' not in line))
    restarted = _router(home, 1000)
    with pytest.raises(RuntimeError, match="missing published facts"):
        restarted.begin_tick(read_facts(home))
    assert not restarted.armed()
    assert subprocess.check_output(["git", "-C", str(remote), "rev-parse", first.shuttle.ref]) == published


def test_restart_empty_snapshot_cannot_claim_current_history(tmp_path):
    home = _home(tmp_path, "aaaa", _remote(tmp_path))
    router = _router(home, 100)
    _note(home, 1)
    router.begin_tick(read_facts(home))
    folder = home.facts_dir()
    folder.rename(tmp_path / 'saved')
    folder.mkdir()
    with pytest.raises(RuntimeError, match="empty folder"):
        _router(home, 1000).shuttle.pack()
