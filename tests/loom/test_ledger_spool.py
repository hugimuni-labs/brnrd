"""The spool acknowledges committed facts and survives uncertain completion."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts, LedgerConflict
from brr.loom.runtime.ledger_spool import Writer, _root, active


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
    direct = ledger._append_direct

    def checked(home, fact):
        seen.append(threading.current_thread())
        return direct(home, fact)

    monkeypatch.setattr(ledger, "_append_direct", checked)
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
