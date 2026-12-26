"""The spool acknowledges committed facts and survives uncertain completion."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts, LedgerConflict
from brr.loom.runtime.ledger_spool import Writer, _root, active

EXPECTED_VIEWS = ["thread-reads", "wishes", "projections", "startup", "router"]


def _checkpoint_views(home):
    """The views of the side-store set (None before a publish)."""
    from brr.loom.runtime.checkpoint import COMPACT_VERSION, load_checkpoint_set
    rows = load_checkpoint_set(home)
    if not rows:
        return None
    return [row["data"]["view"] for row in rows
            if row.get("kind") == "view.checkpoint" and row["data"].get("version") == COMPACT_VERSION]


def _drop_checkpoint(home):
    from brr.loom.runtime.checkpoint import checkpoint_file
    checkpoint_file(home).unlink(missing_ok=True)


def test_spool_commit_conflict_and_read_your_write(tmp_path):
    home = Home(tmp_path, install="aaaa")
    writer = Writer(home).start()
    try:
        fact = Fact(kind="note", by="loom:aaaa", id="one", data={"body": "one"})
        stored = append(home, fact)
        assert stored.hlc is not None
        assert stored in read_facts(home)
        assert append(home, Fact(kind="note", by="loom:aaaa", id="one", data=fact.data)) == stored
        with pytest.raises(LedgerConflict):
            append(home, Fact(kind="note", by="loom:aaaa", id="one", data={"body": "two"}))
        assert read_facts(home) == [stored]
    finally:
        writer.close()
    assert not active(home)


def test_concurrent_clients_get_distinct_monotonic_clocks(tmp_path):
    home = Home(tmp_path, install="aaaa")
    writer = Writer(home).start()
    try:
        with ThreadPoolExecutor(max_workers=8) as clients:
            stored = list(clients.map(lambda n: append(home, Fact(
                kind="note", by="loom:aaaa", id=str(n))), range(32)))
        assert len({f.hlc for f in stored}) == 32
        assert {f.id for f in read_facts(home)} == {f.id for f in stored}
    finally:
        writer.close()


def test_recovery_replays_committed_request_without_receipt(tmp_path):
    home = Home(tmp_path, install="aaaa")
    fact = Fact(kind="note", by="loom:aaaa", id="uncertain")
    stored = append(home, fact)
    pending = _root(home) / "pending" / "replay.json"
    pending.parent.mkdir(parents=True)
    pending.write_text(json.dumps(fact.row()))
    writer = Writer(home).start()
    try:
        append(home, Fact(kind="note", by="loom:aaaa", id="barrier"))
    finally:
        writer.close()
    assert sum(f.id == stored.id for f in read_facts(home)) == 1
    receipt = _root(home) / "receipts" / "replay.json"
    assert Fact.from_row(json.loads(receipt.read_text())["fact"]) == stored


def test_clients_commit_only_on_writer_thread(tmp_path, monkeypatch):
    import threading
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    seen = []
    direct = ledger._append_batch

    def checked(home, facts):
        seen.append(threading.current_thread())
        return direct(home, facts)

    monkeypatch.setattr(ledger, "_append_batch", checked)
    writer = Writer(home).start()
    try:
        append(home, Fact(kind="note", by="loom:aaaa", id="client"))
        assert seen == [writer.thread]
    finally:
        writer.close()


def test_second_writer_cannot_start(tmp_path):
    home = Home(tmp_path, install="aaaa")
    writer = Writer(home).start()
    try:
        with pytest.raises(BlockingIOError):
            Writer(home).start()
    finally:
        writer.close()


def test_fresh_process_uses_service_without_loading_writer_index(tmp_path):
    import os
    import subprocess
    import sys
    home = Home(tmp_path, install="aaaa")
    home.install_id()
    writer = Writer(home).start()
    try:
        code = '''
import json, sys
from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime import ledger

def forbidden(*args):
    raise AssertionError("client loaded the writer index")
ledger._writer_index = forbidden
fact = ledger.append(Home(sys.argv[1], install="aaaa"), Fact(kind="note", by="loom:aaaa", id="process"))
print(json.dumps(fact.row()))
'''
        result = subprocess.run([sys.executable, "-c", code, str(home.root)],
                                env=os.environ.copy(), capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr
        stored = Fact.from_row(json.loads(result.stdout))
        assert stored in read_facts(home)
    finally:
        writer.close()


def test_killed_writer_after_fact_fsync_replays_the_same_committed_fact(tmp_path):
    import os
    import select
    import subprocess
    import sys
    home = Home(tmp_path, install="aaaa")
    home.install_id()
    code = '''
import sys, threading
from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime import ledger_spool
from brr.loom.runtime.ledger import append
real = ledger_spool.atomic_write

def pause_before_receipt(path, *args, **kwargs):
    if path.parent.name == "receipts":
        print("fact-synced", flush=True)
        threading.Event().wait()
    return real(path, *args, **kwargs)
ledger_spool.atomic_write = pause_before_receipt
home = Home(sys.argv[1], install="aaaa")
writer = ledger_spool.Writer(home).start()
append(home, Fact(kind="note", by="loom:aaaa", id="killed"))
'''
    proc = subprocess.Popen([sys.executable, "-c", code, str(home.root)],
                            env=os.environ.copy(), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 15)
        assert ready, "writer never reached the durable fact/receipt boundary"
        assert proc.stdout.readline().strip() == "fact-synced"
        committed = next(f for f in read_facts(home) if f.id == "killed")
        proc.kill()
        proc.wait(timeout=30)
        assert not active(home)
        assert append(home, Fact(kind="note", by="loom:aaaa", id="killed")) == committed
        writer = Writer(home).start()
        try:
            append(home, Fact(kind="note", by="loom:aaaa", id="after-restart"))
        finally:
            writer.close()
        assert writer.error is None
        assert sum(f.id == "killed" for f in read_facts(home)) == 1
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)
        proc.stdout.close()
        proc.stderr.close()


def test_batch_syncs_fact_file_once_and_keeps_per_request_conflicts(tmp_path, monkeypatch):
    import os
    import stat
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    syncs = []
    fsync = os.fsync

    def counted(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            syncs.append(fd)
        return fsync(fd)

    monkeypatch.setattr(ledger.os, "fsync", counted)
    facts = [Fact(kind="note", by="loom:aaaa", id=str(n)) for n in range(32)]
    results = ledger._append_batch(home, facts + [facts[0], Fact(
        kind="note", by="loom:aaaa", id="0", data={"conflict": True})])
    assert len(syncs) == 1
    assert results[-2] == results[0]
    assert isinstance(results[-1], LedgerConflict)
    assert len({f.hlc for f in results[:32]}) == 32
    assert read_facts(home) == results[:32]


def test_decode_occurs_outside_facts_lock_even_offline(tmp_path, monkeypatch):
    import fcntl
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    append(home, Fact(kind="note", by="loom:aaaa", id="before"))
    ledger._writer_indexes.clear()  # a fresh CLI
    real = ledger.Fact.from_row
    checked = []

    def outside(row):
        with (home.facts_dir() / ".lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            checked.append(row["id"])
        return real(row)

    monkeypatch.setattr(ledger.Fact, "from_row", outside)
    append(home, Fact(kind="note", by="loom:aaaa", id="after"))
    assert checked == ["before"]


def test_failed_fsync_leaves_no_receipt_and_offline_retry_reaffirms_durability(tmp_path, monkeypatch):
    import os
    import stat
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    root = _root(home)
    pending = root / "pending" / "io.json"
    pending.parent.mkdir(parents=True)
    fact = Fact(kind="note", by="loom:aaaa", id="io")
    pending.write_text(json.dumps(fact.row()))
    real, failed, synced = os.fsync, [], []

    def fault(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            if not failed:
                failed.append(True)
                raise OSError("injected fact fsync failure")
            synced.append(True)
        return real(fd)

    monkeypatch.setattr(ledger.os, "fsync", fault)
    writer = Writer(home).start()
    writer.thread.join(timeout=10)
    assert not writer.thread.is_alive()
    assert isinstance(writer.error, OSError)
    assert pending.exists()
    assert not (root / "receipts" / pending.name).exists()
    stored = append(home, fact)
    assert synced
    assert read_facts(home) == [stored]


@pytest.mark.parametrize("body", [
    "{broken", "[]",
    json.dumps(Fact(kind="sense.exited", by="loom:aaaa", id="invalid-sense").row()),
    json.dumps(Fact(kind="router.renewed", by="loom:aaaa", id="invalid-renewal").row()),
], ids=["broken-json", "not-object", "invalid-sense", "invalid-renewal"])
def test_malformed_request_does_not_poison_following_commits(tmp_path, body):
    home = Home(tmp_path, install="aaaa")
    bad = _root(home) / "pending" / "bad.json"
    bad.parent.mkdir(parents=True)
    bad.write_text(body)
    writer = Writer(home).start()
    try:
        stored = append(home, Fact(kind="note", by="loom:aaaa", id="good"))
    finally:
        writer.close()
    assert writer.error is None
    assert read_facts(home) == [stored]
    assert "error" in json.loads((_root(home) / "receipts" / bad.name).read_text())


def test_receipt_eviction_retries_through_canonical_log(tmp_path, monkeypatch):
    from brr.loom.runtime import ledger_spool
    home = Home(tmp_path, install="aaaa")
    writer = Writer(home).start()
    try:
        fact = Fact(kind="note", by="loom:aaaa", id="retry")
        stored = append(home, fact)
        monkeypatch.setattr(ledger_spool, "RECEIPT_LIMIT", 0)
        writer.last_cleanup = 0
        writer._cleanup(_root(home))
        assert list((_root(home) / "receipts").glob("*.json")) == []
        assert append(home, fact) == stored
        assert read_facts(home) == [stored]
    finally:
        writer.close()


def test_offline_commit_behind_a_transient_owner_holder_leaves_no_pending_request(tmp_path):
    """CI reproduction: an ordinary append meets a brief holder of writer.lock
    (a non-blocking try_commit probe, not a live Writer lane), falls back to
    the offline path once it clears, and must leave no request in pending for
    a Writer that does not exist to drain."""
    import fcntl
    import os
    import threading
    import time
    from brr.loom.runtime.ledger_spool import _owner
    home = Home(tmp_path, install="aaaa")
    fd = _owner(home)
    fcntl.flock(fd, fcntl.LOCK_EX)

    def release():
        time.sleep(0.2)
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    thread = threading.Thread(target=release)
    thread.start()
    try:
        stored = append(home, Fact(kind="note", by="loom:aaaa", id="transient"))
    finally:
        thread.join(5.0)
    assert stored in read_facts(home)
    assert list((_root(home) / "pending").glob("*.json")) == []


def test_start_can_wait_for_offline_owner_and_close_cancels_wait(tmp_path):
    import fcntl
    import os
    from brr.loom.runtime.ledger_spool import _owner
    home = Home(tmp_path, install="aaaa")
    fd = _owner(home)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        writer = Writer(home).start(wait=True)
        writer.close()
        assert not writer.thread.is_alive()
        assert writer.error is None
    finally:
        os.close(fd)


def test_start_holds_the_lane_before_the_thread_runs(tmp_path, monkeypatch):
    """Writer.start returns only once the lane flock is held, so draining()
    is true from the moment start returns even if the lane thread has not run
    a single instruction yet."""
    import os
    import threading
    from brr.loom.runtime import ledger_spool
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger_spool import Writer

    home = Home(tmp_path / "lane-ready", install="aaaa")
    release = threading.Event()

    def not_yet(self):
        release.wait(30)
        os.close(self.fd)
        self.fd = None
        if self.lane is not None:
            os.close(self.lane)
            self.lane = None

    monkeypatch.setattr(Writer, "run", not_yet)
    writer = Writer(home).start()
    try:
        assert ledger_spool.draining(home), \
            "Writer.start returned before the lane flock was held"
    finally:
        release.set()
        writer.close()


@pytest.mark.parametrize("mode,kind,serviced", [
    ("off", "note", False), ("senses", "note", False),
    ("senses", "sense.exited", True), ("all", "note", True),
])
def test_staged_writers_keep_the_committed_barrier(tmp_path, monkeypatch, mode, kind, serviced):
    import threading
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    config = home.root / "loom" / "config.toml"
    config.parent.mkdir(parents=True)
    config.write_text(f'ledger_spool = "{mode}"\n')
    real, seen = ledger._append_batch, []

    def capture(home, facts, **kwargs):
        seen.append(threading.current_thread())
        return real(home, facts, **kwargs)

    monkeypatch.setattr(ledger, "_append_batch", capture)
    writer = Writer(home).start()
    try:
        data = ({"sense": "thread/test", "run": "sense:run", "code": 0,
                 "last": "done", "why": "exited"} if kind == "sense.exited" else {})
        stored = append(home, Fact(kind=kind, by="loom:aaaa", id="stage", data=data))
        assert stored in read_facts(home)
        assert (seen[-1] is writer.thread) == serviced
    finally:
        writer.close()


def test_failed_thread_start_releases_service_ownership(tmp_path, monkeypatch):
    import threading
    home = Home(tmp_path, install="aaaa")

    def fail(self):
        raise RuntimeError("no thread resources")

    monkeypatch.setattr(threading.Thread, "start", fail)
    with pytest.raises(RuntimeError, match="no thread resources"):
        Writer(home).start()
    assert not active(home)
    assert append(home, Fact(kind="note", by="loom:aaaa", id="offline")) in read_facts(home)


def test_legacy_append_between_refresh_and_lock_retries_outside_lock(tmp_path, monkeypatch):
    import fcntl
    import os
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    first = append(home, Fact(kind="note", by="loom:aaaa", id="first"))
    real, raced = ledger._index_current, []
    other = Fact(kind="note", by="loom:aaaa", id="legacy", hlc=(first.hlc[0] + 1, 0, "aaaa"))

    def race(index, directory):
        if not raced:
            raced.append(True)
            # This is the legacy writer's complete row landing after refresh,
            # just before our metadata check. The next refresh must run unlocked.
            with (directory / "loom.jsonl").open("a") as stream:
                stream.write(json.dumps(other.row()) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        return real(index, directory)

    refresh = ledger.WriterIndex.refresh

    def unlocked(index, directory):
        with (directory / ".lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return refresh(index, directory)

    monkeypatch.setattr(ledger, "_index_current", race)
    monkeypatch.setattr(ledger.WriterIndex, "refresh", unlocked)
    result = append(home, Fact(kind="note", by="loom:aaaa", id="last"))
    assert result.hlc > other.hlc
    assert [f.id for f in read_facts(home)] == ["first", "legacy", "last"]


def test_retention_reaps_crashed_temp_writes_but_preserves_pending_requests(tmp_path):
    import os
    import time
    from brr.loom.runtime.ledger_spool import RECEIPT_TTL
    home = Home(tmp_path, install="aaaa")
    root = _root(home)
    folder = root / "pending"
    folder.mkdir(parents=True)
    stale = folder / "killed.123.456.tmp"
    fresh = folder / "live.789.012.tmp"
    pending = folder / "accepted.json"
    for path in (stale, fresh, pending):
        path.write_text("unfinished")
    old = time.time() - RECEIPT_TTL - 60
    os.utime(stale, (old, old))
    os.utime(pending, (old, old))
    Writer(home)._cleanup(root)
    assert not stale.exists()
    assert fresh.exists()
    assert pending.exists()


def test_direct_rollback_threads_share_one_index_and_distinct_clocks(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from brr.loom.runtime import ledger
    home = Home(tmp_path, install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom/config.toml").write_text('ledger_spool = "off"\n')
    ledger._writer_indexes.clear()
    monkeypatch.setattr(ledger.time, "time", lambda: 1000)
    from threading import Barrier
    from brr.loom.runtime.config import load_config
    assert load_config(home.root).ledger_spool == "off"
    barrier = Barrier(4)

    def write(n):
        if n < 4:
            barrier.wait(timeout=30)
        return ledger.append(home, Fact(kind="note", by="loom:aaaa", id=f"thread:{n}"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        facts = list(pool.map(write, range(16)))
    assert len(ledger._writer_indexes) == 1
    assert len({f.hlc for f in facts}) == 16
    assert {f.id for f in ledger.read_facts(home)} == {f.id for f in facts}


def test_checkpoint_failure_does_not_stop_fact_commit(tmp_path, monkeypatch):
    from brr.loom.runtime.threadviews import Checkpointer
    def fail(*args, **kwargs):
        raise ValueError('bad view hint')
    monkeypatch.setattr(Checkpointer, 'step', fail)
    home = Home(tmp_path, install='aaaa')
    writer = Writer(home).start()
    try:
        stored = append(home, Fact(kind='note', by='loom:aaaa', id='still-committed'))
        assert stored in read_facts(home)
        assert writer.error is None
        # The receipt is written before the checkpoint runs, so the failing
        # checkpoint logs asynchronously after the commit it cannot stop.
        log = home.root / 'loom/loom.log'
        expected = 'view-checkpoint: failed: ValueError: bad view hint'
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (log.is_file() and expected in log.read_text()):
            time.sleep(0.02)
        assert expected in log.read_text()
        second = append(home, Fact(kind='note', by='loom:aaaa', id='still-commits'))
        assert second in read_facts(home)
        assert writer.error is None
    finally:
        writer.close()


def test_held_shared_reader_lock_does_not_delay_a_fact_receipt(tmp_path):
    import time
    from brr.loom.runtime.ledger import shared_reader
    home = Home(tmp_path, install='aaaa')
    reader = shared_reader(home)
    with reader.lock:
        writer = Writer(home).start(wait=True)
        try:
            began = time.monotonic()
            stored = append(home, Fact(kind='note', by='loom:aaaa', id='reader-busy'))
            assert time.monotonic() - began < 1.0
            assert stored.hlc is not None
            assert writer.error is None
        finally:
            writer.close()
    assert stored in read_facts(home)


def _seed_checkpoint(home):
    """A small ledger with thread, letter and wish state, then one v3 checkpoint set."""
    from brr.loom.runtime.threadviews import Checkpointer
    rows = [
        Fact(kind="lease", by="loom:aaaa", id="lease:work:1", hlc=(1, 0, "aaaa"),
             at="2026-01-01T00:00:01+00:00",
             data={"thread": "work", "strand": "s-work", "gen": 1}),
        Fact(kind="letter", by="person:p", id="s-p/one", hlc=(2, 0, "aaaa"),
             at="2026-01-01T00:00:02+00:00",
             data={"id": "s-p/one", "to": "thread:work", "from": "p", "body": "hi"}),
        Fact(kind="wish", by="person:p", id="w-work", hlc=(3, 0, "aaaa"),
             at="2026-01-01T00:00:03+00:00",
             data={"wish": "w-work", "says": [{"letter": "s-p/one"}], "from": "person",
                   "line": "do", "thread": "work"}),
    ]
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(r.row(), sort_keys=True, separators=(",", ":")) + "\n" for r in rows))
    Checkpointer(home).step(force=True)
    return rows


def _start_request():
    return Fact(kind="loom.started", by="loom:aaaa", id="loom.started:queued",
                data={"install": "aaaa", "pid": 1, "loaded": []})


def _queue(home, name, fact):
    pending = _root(home) / "pending" / name
    pending.parent.mkdir(parents=True, exist_ok=True)
    pending.write_text(json.dumps(fact.row()))
    return pending, _root(home) / "receipts" / name


def _wait_for(path, timeout=15.0):
    import time
    deadline = time.monotonic() + timeout
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    return path.exists()


def _wait_gone(path, timeout=15.0):
    """The writer receipts a request, then unlinks it: the receipt appears
    a moment before the request is gone, so a check right after the
    receipt races the unlink."""
    import time
    deadline = time.monotonic() + timeout
    while path.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    return not path.exists()


def test_verified_checkpoint_services_queued_start_append_without_replay(tmp_path, monkeypatch):
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    calls = []
    real = cp.replay

    def counted(h, **kw):
        calls.append(h.root)
        return real(h, **kw)

    monkeypatch.setattr(cp, "replay", counted)
    request_fact = _start_request()
    pending, receipt = _queue(home, "start.json", request_fact)
    writer = Writer(home).start()
    try:
        assert _wait_for(receipt), "writer did not receipt the queued start append"
        assert _wait_gone(pending)
        # Conflict checking still runs on the resumed writer.
        stored = append(home, request_fact)
        assert stored.id == request_fact.id
        with pytest.raises(LedgerConflict):
            append(home, Fact(kind="loom.started", by="loom:aaaa", id=request_fact.id,
                              data={"install": "aaaa", "pid": 2, "loaded": ["x"]}))
    finally:
        writer.close()
    assert calls == []
    result = json.loads(receipt.read_text())
    assert result["fact"]["id"] == request_fact.id
    rows = [f for f in read_facts(home) if f.id == request_fact.id]
    assert len(rows) == 1 and rows[0] == stored


@pytest.mark.parametrize("stale", [True, False])
def test_stale_or_missing_checkpoint_services_queued_append_before_rebuild(tmp_path, monkeypatch, stale):
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    if stale:
        late = Fact(kind="note", by="loom:aaaa", id="late:note", hlc=(1, 0, "aaaa"),
                    at="2026-01-01T00:00:01+00:00", data={"body": "late"})
        with (home.facts_dir() / "seed.jsonl").open("a") as handle:
            handle.write(json.dumps(late.row(), sort_keys=True, separators=(",", ":")) + "\n")
    else:
        _drop_checkpoint(home)
    request_fact = _start_request()
    pending, receipt = _queue(home, "start.json", request_fact)
    seen = []
    real = cp.replay

    def watched(h, **kw):
        seen.append({"receipt": receipt.exists(), "pending": pending.exists()})
        return real(h, **kw)

    monkeypatch.setattr(cp, "replay", watched)
    writer = Writer(home).start()
    try:
        assert _wait_for(receipt)
        import time
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if seen and _checkpoint_views(home) == EXPECTED_VIEWS:
                break
            time.sleep(0.01)
    finally:
        writer.close()
    assert seen and seen[0] == {"receipt": True, "pending": False}
    assert _checkpoint_views(home) == EXPECTED_VIEWS
    ids = [f.id for f in read_facts(home)]
    assert ids.count(request_fact.id) == 1
    if stale:
        assert "late:note" in ids


def test_crash_retry_pending_after_commit_is_exactly_once_on_resumed_checkpoint(tmp_path, monkeypatch):
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    fact = Fact(kind="loom.started", by="loom:aaaa", id="loom.started:crashed",
                data={"install": "aaaa", "pid": 3, "loaded": []})
    stored = append(home, fact)  # committed offline, receipt lost in the crash
    pending, receipt = _queue(home, "crashed.json", fact)
    conflict = Fact(kind="loom.started", by="loom:aaaa", id="loom.started:crashed",
                    data={"install": "aaaa", "pid": 4, "loaded": ["x"]})
    bad_pending, bad_receipt = _queue(home, "conflict.json", conflict)
    calls = []
    real = cp.replay

    def counted(h, **kw):
        calls.append(h.root)
        return real(h, **kw)

    monkeypatch.setattr(cp, "replay", counted)
    writer = Writer(home).start()
    try:
        assert _wait_for(receipt) and _wait_for(bad_receipt)
    finally:
        writer.close()
    assert calls == []
    result = json.loads(receipt.read_text())
    assert Fact.from_row(result["fact"]) == stored
    assert "conflict" in json.loads(bad_receipt.read_text())
    rows = [f for f in read_facts(home) if f.id == fact.id]
    assert len(rows) == 1 and rows[0] == stored
    assert not pending.exists() and not bad_pending.exists()


def test_a_stop_while_wishes_decode_is_a_stop_and_not_a_bad_checkpoint(tmp_path, monkeypatch):
    """Read as a malformed checkpoint, a stop starts the full replay it should prevent."""
    import threading
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    stop = threading.Event()
    scan = cp._tail_scan

    def scanned_then_stopped(*args, **kw):
        found = scan(*args, **kw)
        stop.set()
        return found

    monkeypatch.setattr(cp, "_tail_scan", scanned_then_stopped)
    with pytest.raises(cp.ReplayStopped):
        cp.resume_replay(home, stop=stop)


@pytest.mark.parametrize("missing", [False, True])
def test_first_request_after_empty_initial_spool_poll(tmp_path, monkeypatch, missing):
    """A request arriving after the writer's first empty idle poll is serviced."""
    import threading
    from brr.loom.runtime import checkpoint as cp
    from brr.loom.runtime.wake import Wake
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    if missing:
        _drop_checkpoint(home)
    calls = []
    real = cp.replay

    def counted(h, **kw):
        calls.append(h.root)
        return real(h, **kw)

    monkeypatch.setattr(cp, "replay", counted)
    first_poll = threading.Event()
    real_wait = Wake.wait

    def wait(self, *args, **kwargs):
        first_poll.set()
        return real_wait(self, *args, **kwargs)

    monkeypatch.setattr(Wake, "wait", wait)
    writer = Writer(home).start()
    try:
        assert first_poll.wait(15), "writer never reached its empty initial poll"
        fact = Fact(kind="note", by="loom:aaaa", id="after-empty-poll", data={"body": "late"})
        stored = append(home, fact)
        assert stored.id == fact.id
        assert writer.error is None
        assert [f.id for f in read_facts(home) if f.id == fact.id] == [fact.id]
    finally:
        writer.close()
    assert calls == ([] if not missing else [home.root])


def test_missing_checkpoint_rebuild_does_not_block_client_append(tmp_path, monkeypatch):
    """The optional row-zero replay must not hold up a client write or receipt."""
    import threading
    import time
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    _drop_checkpoint(home)
    entered = threading.Event()
    release = threading.Event()
    real = cp.replay

    def held(h, **kw):
        entered.set()
        if not release.wait(15):
            raise TimeoutError("test never released replay")
        return real(h, **kw)

    monkeypatch.setattr(cp, "replay", held)
    writer = Writer(home).start()
    client = None
    result = []
    try:
        assert entered.wait(15), "writer did not begin the missing-checkpoint replay"
        # A separate client enqueues while the replay is held at entry.
        def enqueue():
            try:
                result.append(append(home, Fact(kind="note", by="loom:aaaa",
                                                id="during-rebuild", data={"body": "x"})))
            except BaseException as exc:
                result.append(exc)

        client = threading.Thread(target=enqueue)
        client.start()
        client.join(30)
        assert not client.is_alive(), "client append blocked on the held replay"
        assert len(result) == 1 and isinstance(result[0], Fact)
        assert result[0].id == "during-rebuild"
        receipts = [json.loads(p.read_text()) for p in (_root(home) / "receipts").glob("*.json")]
        assert any((body.get("fact") or {}).get("id") == "during-rebuild" for body in receipts)
        assert [f.id for f in read_facts(home) if f.id == "during-rebuild"] == ["during-rebuild"]
    finally:
        release.set()
        if client is not None:
            client.join(10)
        deadline = time.time() + 15
        while time.time() < deadline:
            if _checkpoint_views(home) == EXPECTED_VIEWS:
                break
            time.sleep(0.01)
        writer.close()
    assert writer.error is None
    assert _checkpoint_views(home) == EXPECTED_VIEWS
    assert [f.id for f in read_facts(home) if f.id == "during-rebuild"] == ["during-rebuild"]


def test_shutdown_stops_rebuild_promptly_and_successor_takes_over(tmp_path, monkeypatch):
    """close() ends a long replay promptly, releases the lane lock, publishes
    no stale checkpoint, leaves pending requests, and a successor takes over."""
    import threading
    import time
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    _drop_checkpoint(home)
    real_next = cp._FileStream.next_fact
    entered = threading.Event()

    def slow_next(self):
        entered.set()
        time.sleep(1.5)
        return real_next(self)

    monkeypatch.setattr(cp._FileStream, "next_fact", slow_next)
    writer = Writer(home).start()
    try:
        assert entered.wait(15), "writer did not begin the missing-checkpoint replay"
        began = time.monotonic()
        writer.close()
        elapsed = time.monotonic() - began
        assert elapsed < 2.2, f"shutdown waited {elapsed:.2f}s on the replay"
        assert not active(home)
        assert writer.error is None
        assert _checkpoint_views(home) is None, "stopped replay published a checkpoint"
    finally:
        if writer.thread is not None and writer.thread.is_alive():
            writer.close()
    # A request queued while the lane was down is still there for a successor,
    # which acquires the lane lock, receipts it and rebuilds the checkpoint.
    fact = Fact(kind="note", by="loom:aaaa", id="after-shutdown", data={"body": "kept"})
    pending, receipt = _queue(home, "kept.json", fact)
    monkeypatch.setattr(cp._FileStream, "next_fact", real_next)
    successor = Writer(home).start()
    try:
        assert _wait_for(receipt), "successor did not service the queued request"
        assert _wait_gone(pending)
        deadline = time.time() + 15
        while time.time() < deadline:
            if _checkpoint_views(home) == EXPECTED_VIEWS:
                break
            time.sleep(0.01)
    finally:
        successor.close()
    assert [f.id for f in read_facts(home) if f.id == fact.id] == [fact.id]
    assert _checkpoint_views(home) == EXPECTED_VIEWS
    body = json.loads(receipt.read_text())
    assert (body.get("fact") or {}).get("id") == fact.id


def test_shutdown_cancels_during_file_enumeration(tmp_path, monkeypatch):
    """close() interrupts a replay held during fact-file enumeration promptly."""
    import threading
    import time
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    _drop_checkpoint(home)
    entered = threading.Event()
    real_files = cp.CanonicalStream._files

    def slow_files(self):
        entered.set()
        time.sleep(1.5)
        return real_files(self)

    monkeypatch.setattr(cp.CanonicalStream, "_files", slow_files)
    writer = Writer(home).start()
    try:
        assert entered.wait(15), "writer did not reach file enumeration"
        began = time.monotonic()
        writer.close()
        elapsed = time.monotonic() - began
        assert elapsed < 2.2, f"shutdown waited {elapsed:.2f}s on enumeration"
        assert not active(home)
        assert writer.error is None
        assert _checkpoint_views(home) is None
    finally:
        if writer.thread is not None and writer.thread.is_alive():
            writer.close()


def test_shutdown_cancels_unsorted_full_fallback(tmp_path, monkeypatch):
    """An unsorted ledger replays via the full fallback; close() still ends it promptly."""
    import threading
    import time
    from brr.daemon2.facts import Fact as FactCls
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    rows = []
    order = [20, 10] + list(range(30, 40))
    for i, n in enumerate(order):
        rows.append(Fact(kind="note", by="loom:aaaa", id=f"u:{i}", hlc=(n, 0, "aaaa"),
                         at="2026-01-01T00:00:00+00:00", data={"body": f"row {i}"}))
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(r.row(), sort_keys=True, separators=(",", ":")) + "\n" for r in rows))
    entered = threading.Event()
    real_full = cp._full_replay

    def slow_full(h, stop=None):
        entered.set()
        return real_full(h, stop=stop)

    real_from_row = FactCls.from_row

    class SlowFact(FactCls):
        @classmethod
        def from_row(cls, row):
            time.sleep(0.2)
            return real_from_row(row)

    monkeypatch.setattr(cp, "_full_replay", slow_full)
    import brr.loom.runtime.ledger as ledger_mod
    monkeypatch.setattr(ledger_mod, "Fact", SlowFact)
    monkeypatch.setattr(cp, "Fact", SlowFact)
    writer = Writer(home).start()
    try:
        assert entered.wait(15), "writer did not fall back to the full replay"
        began = time.monotonic()
        writer.close()
        elapsed = time.monotonic() - began
        assert elapsed < 1.2, f"shutdown waited {elapsed:.2f}s on the unsorted fallback"
        assert not active(home)
        assert writer.error is None
        assert _checkpoint_views(home) is None
    finally:
        if writer.thread is not None and writer.thread.is_alive():
            writer.close()


def test_cleanup_tolerates_client_publishing_pending_request(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from threading import Event

    home = Home(tmp_path, install="aaaa")
    pending = _root(home) / "pending"
    temp_ready, temp_seen, published = Event(), Event(), Event()
    replace = os.replace
    stat = Path.stat
    cleanup = Writer._cleanup

    def hold_publication(source, destination):
        if Path(destination).parent != pending:
            return replace(source, destination)
        temp_ready.set()
        assert temp_seen.wait(10)
        replace(source, destination)
        published.set()

    def hold_cleanup_stat(path, *args, **kwargs):
        if path.parent == pending and path.suffix == ".tmp":
            temp_seen.set()
            assert published.wait(10)
        return stat(path, *args, **kwargs)

    def wait_for_client(self, root):
        # The writer now starts its startup checkpoint off the lane, so its
        # first cleanup can run before the client has a temp file. Hold that
        # cleanup until the client is at publication, not the checkpoint step.
        assert temp_ready.wait(10)
        return cleanup(self, root)

    monkeypatch.setattr(os, "replace", hold_publication)
    monkeypatch.setattr(Path, "stat", hold_cleanup_stat)
    monkeypatch.setattr(Writer, "_cleanup", wait_for_client)

    writer = Writer(home).start()
    try:
        fact = Fact(kind="note", by="loom:aaaa", id="published-during-cleanup")
        stored = append(home, fact)
        assert temp_seen.is_set()
        assert stored in read_facts(home)
    finally:
        writer.close()
    assert writer.error is None


def test_try_commit_queues_only_for_a_live_writer_lane(tmp_path, monkeypatch):
    """An ordinary offline append holds writer.lock while it commits; that is
    not a live Writer lane. try_append raises LockContended and queues nothing
    (no Writer would drain it), and only a live Writer queues a request that
    it then commits."""
    import threading
    from brr.loom.runtime import ledger, ledger_spool
    from brr.loom.runtime.ledger import LockContended, QUEUED, try_append
    draining = getattr(ledger_spool, "draining", None)
    home = Home(tmp_path, install="aaaa")
    entered, release = threading.Event(), threading.Event()
    real = ledger._append_batch_locked

    def parked(home_, facts, *, blocking=True):
        if blocking:
            entered.set()
            assert release.wait(5.0)
        return real(home_, facts, blocking=blocking)

    monkeypatch.setattr(ledger, "_append_batch_locked", parked)
    fact = Fact(kind="note", by="loom:aaaa", id="offline", data={"body": "offline"})
    thread = threading.Thread(target=lambda: append(home, fact), name="offline-append")
    thread.start()
    try:
        assert entered.wait(5.0), "the ordinary append never reached its offline commit"
        assert active(home), "the offline append should hold the owner lock"
        if draining is not None:
            assert not draining(home), "an offline append is not a live Writer lane"
        with pytest.raises(LockContended):
            # Not counted as stored: no live Writer would drain a queue here.
            try_append(home, Fact(kind="note", by="loom:aaaa", id="tick-row", data={"body": "tick"}))
        assert list((_root(home) / "pending").glob("*.json")) == []
    finally:
        release.set()
        thread.join(10.0)
        monkeypatch.undo()
    assert not thread.is_alive()
    assert [f.id for f in read_facts(home)] == ["offline"]
    writer = Writer(home).start()
    try:
        if draining is not None:
            assert draining(home)
        result = try_append(home, Fact(kind="note", by="loom:aaaa", id="live-row",
                                       data={"body": "live"}))
        assert result is QUEUED
        deadline = time.time() + 10
        while time.time() < deadline and not any(f.id == "live-row" for f in read_facts(home)):
            time.sleep(0.02)
        assert any(f.id == "live-row" for f in read_facts(home)), \
            "the live writer did not commit the queued row"
    finally:
        writer.close()
    if draining is not None:
        assert not draining(home)


def test_owner_open_failure_releases_the_lane(tmp_path, monkeypatch):
    import os

    from brr.loom.runtime import ledger_spool

    home = Home(tmp_path, install="aaaa")
    writer = Writer(home)

    def fail(_):
        raise OSError("owner open failed")

    monkeypatch.setattr(ledger_spool, "_owner", fail)
    try:
        with pytest.raises(OSError):
            writer.start()
        assert not ledger_spool.draining(home)
    finally:
        if writer.lane is not None:
            os.close(writer.lane)


def _client_returns_while_checkpoint_work_is_held(pool, entered, home):
    """A client append must receipt while one checkpoint step is held."""
    from concurrent.futures import TimeoutError as FutureTimeout
    assert entered.wait(10), "the held checkpoint work never began"
    client = pool.submit(append, home, Fact(kind="note", by="loom:aaaa",
                                            id="during-checkpoint", data={"body": "x"}))
    try:
        stored = client.result(timeout=2.0)
    except FutureTimeout:
        raise AssertionError("client receipt waited on checkpoint work on the committer lane")
    return stored


def test_checkpoint_publish_does_not_block_client_receipts(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    entered, release = threading.Event(), threading.Event()
    real = cp.write_checkpoint_facts

    def held(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return real(*args, **kwargs)

    monkeypatch.setattr(cp, "write_checkpoint_facts", held)
    writer = Writer(home).start()
    pool = ThreadPoolExecutor(2)
    try:
        trigger = pool.submit(append, home, Fact(
            kind="thread.closed", by="loom:aaaa", id="thread.closed:work",
            data={"thread": "work", "status": "settled", "why": "done"}))
        stored = _client_returns_while_checkpoint_work_is_held(pool, entered, home)
        assert stored.id == "during-checkpoint"
        assert trigger.result(timeout=10).id == "thread.closed:work"
    finally:
        release.set()
        pool.shutdown(wait=True)
        writer.close()


def test_checkpoint_replay_does_not_block_client_receipts(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from brr.loom.runtime import checkpoint as cp
    from brr.loom.runtime.threadviews import Checkpointer
    home = Home(tmp_path, install="aaaa")
    _seed_checkpoint(home)
    resumed = threading.Event()
    real_resume = Checkpointer.resume

    def marked(self):
        try:
            return real_resume(self)
        finally:
            resumed.set()

    monkeypatch.setattr(Checkpointer, "resume", marked)
    entered, release = threading.Event(), threading.Event()
    real_replay = cp.replay

    def held(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return real_replay(*args, **kwargs)

    monkeypatch.setattr(cp, "replay", held)
    writer = Writer(home).start()
    pool = ThreadPoolExecutor(2)
    try:
        assert resumed.wait(10), "the writer never resumed its checkpoint"
        # A late fact appended behind the checkpoint clock invalidates the next
        # advance, taking the row-zero replay path.
        late = Fact(kind="attention", by="loom:aaaa", id="late:behind-clock",
                    data={"letter": "p-ann/late"}, hlc=(0, 0, "aaaa"),
                    at="2025-12-31T23:59:59+00:00")
        with (home.facts_dir() / "seed.jsonl").open("a") as handle:
            handle.write(json.dumps(late.row(), sort_keys=True, separators=(",", ":")) + "\n")
        trigger = pool.submit(append, home, Fact(kind="note", by="loom:aaaa",
                                                 id="triggers-replay", data={"body": "y"}))
        stored = _client_returns_while_checkpoint_work_is_held(pool, entered, home)
        assert stored.id == "during-checkpoint"
        assert trigger.result(timeout=10).id == "triggers-replay"
    finally:
        release.set()
        pool.shutdown(wait=True)
        writer.close()


def test_queued_append_with_failed_receipt_raises_instead_of_queued(tmp_path):
    import os
    import threading
    from brr.loom.runtime import ledger_spool
    from brr.loom.runtime.ledger import LedgerConflict, try_append
    home = Home(tmp_path, install="aaaa")
    writer = Writer(home).start()
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            fd = ledger_spool._owner(home)
            try:
                try:
                    __import__("fcntl").flock(fd, __import__("fcntl").LOCK_EX | __import__("fcntl").LOCK_NB)
                    __import__("fcntl").flock(fd, __import__("fcntl").LOCK_UN)
                except BlockingIOError:
                    break
            finally:
                os.close(fd)
            time.sleep(0.01)
        receipts = ledger_spool._root(home) / "receipts"
        receipts.mkdir(parents=True, exist_ok=True)
        fact = Fact(kind="note", by="loom:aaaa", id="failed-request", data={"body": "x"})
        key = ledger_spool._request_key(fact)
        (receipts / (key + ".json")).write_text(json.dumps({"error": "admit refused"}))
        with pytest.raises(ValueError, match="admit refused"):
            try_append(home, fact)
        conflict = Fact(kind="note", by="loom:aaaa", id="conflict-request", data={"body": "y"})
        (receipts / (ledger_spool._request_key(conflict) + ".json")).write_text(
            json.dumps({"conflict": "same id, other body"}))
        with pytest.raises(LedgerConflict, match="other body"):
            try_append(home, conflict)
    finally:
        writer.close()


def test_try_commit_with_unusable_receipt_queues_for_the_live_writer(tmp_path, monkeypatch):
    """A receipt that is not a stored fact, error or conflict (torn JSON, a
    list, an empty object) is not a result: try_commit leaves the request
    pending for the live writer instead of answering a bare QUEUED with
    nothing queued. Fails on 5b55533a8, where the second receipt.exists()
    returned early."""
    import os
    import threading
    from brr.loom.runtime import ledger_spool
    from brr.loom.runtime.ledger import QUEUED
    from brr.loom.runtime.ledger_spool import try_commit
    home = Home(tmp_path / "unusable-receipts", install="aaaa")
    release = threading.Event()

    def hold_lane(self):
        release.wait(30)
        os.close(self.fd)
        self.fd = None
        if self.lane is not None:
            os.close(self.lane)
            self.lane = None

    monkeypatch.setattr(Writer, "run", hold_lane)
    writer = Writer(home).start()
    try:
        assert ledger_spool.draining(home)
        receipts = ledger_spool._root(home) / "receipts"
        pending = ledger_spool._root(home) / "pending"
        receipts.mkdir(parents=True, exist_ok=True)
        for index, raw in enumerate(("{", "[]", "{}")):
            fact = Fact(kind="note", by="loom:aaaa", id=f"unusable-receipt-{index}",
                        data={"body": "x"})
            key = ledger_spool._request_key(fact)
            (receipts / (key + ".json")).write_text(raw)
            assert try_commit(home, fact) is QUEUED
            assert (pending / (key + ".json")).exists(), \
                f"receipt {raw!r} left no pending request for the live writer"
        stored = Fact(kind="note", by="loom:aaaa", id="stored-receipt", data={"body": "y"})
        key = ledger_spool._request_key(stored)
        (receipts / (key + ".json")).write_text(json.dumps({"fact": stored.row()}))
        assert try_commit(home, stored) is QUEUED
        assert not (pending / (key + ".json")).exists(), \
            "a stored-fact receipt is already the result and must not requeue"
    finally:
        release.set()
        writer.close()


def test_warm_duplicate_append_decodes_only_its_indexed_row(tmp_path, monkeypatch):
    from brr.loom.runtime import ledger

    home = Home(tmp_path, install="aaaa")
    first = Fact(kind="note", by="loom:aaaa", id="before")
    duplicate = Fact(kind="note", by="loom:aaaa", id="duplicate")
    last = Fact(kind="note", by="loom:aaaa", id="after")
    append(home, first)
    stored = append(home, duplicate)
    append(home, last)
    ledger._writer_index(home.facts_dir())
    parsed = []
    decode = ledger._fact_row

    def track(body):
        row = decode(body)
        parsed.append(row["id"])
        return row

    monkeypatch.setattr(ledger, "_fact_row", track)
    assert append(home, duplicate) == stored
    assert parsed == [duplicate.id]


def test_warm_append_does_not_open_unrelated_fact_streams(tmp_path, monkeypatch):
    from pathlib import Path

    home = Home(tmp_path, install="aaaa")
    cold = home.facts_dir() / "cold.jsonl"
    cold.write_text("\n")
    append(home, Fact(kind="note", by="loom:aaaa", id="warmup"))
    original = Path.open
    opened = []

    def track(path, *args, **kwargs):
        if path == cold:
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    stored = append(home, Fact(kind="note", by="loom:aaaa", id="next"))
    assert stored.id == "next"
    assert opened == []
