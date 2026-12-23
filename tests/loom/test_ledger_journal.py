"""Named notifications retain full-sweep and legacy compatibility."""
import multiprocessing
import os

from brr.loom.runtime import ledger
from brr.loom.runtime.home import Home
from test_ledger_reader import row


def notify(root, path):
    for _ in range(100):
        ledger.mark_changed(root, path)


def test_quiet_stream_and_legacy_touch(tmp_path):
    home = Home(tmp_path)
    path = home.facts_dir() / 'old.jsonl'
    path.write_bytes(row('first'))
    reader = ledger.LedgerReader()
    reader.read(home)
    with path.open('ab') as handle:
        handle.write(row('second'))
    ledger.mark_changed(path.parent.parent, path)
    assert {f.id for f in reader.read(home)} == {'first', 'second'}
    with path.open('ab') as handle:
        handle.write(row('third'))
    ledger.mark_changed(path.parent.parent)
    assert {f.id for f in reader.read(home)} == {'first', 'second', 'third'}


def test_rotation_and_concurrent_names(tmp_path):
    home = Home(tmp_path)
    path = home.facts_dir() / 'old.jsonl'
    path.write_bytes(row('first'))
    root = path.parent.parent
    ledger.mark_changed(root, path)
    reader = ledger.LedgerReader()
    reader.read(home)
    (root / ledger.MARKER).write_bytes((b'aaaa/old.jsonl\n') * 6000)
    with path.open('ab') as handle:
        handle.write(row('second'))
    ledger.mark_changed(root, path)
    assert {f.id for f in reader.read(home)} == {'first', 'second'}
    processes = [multiprocessing.get_context('spawn').Process(target=notify, args=(root, path))
                 for _ in range(2)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(20)
        assert process.exitcode == 0
    lines = (root / ledger.MARKER).read_text().splitlines()
    assert len(lines) == 201
    assert set(lines) == {path.relative_to(root).as_posix()}


def test_delete_and_hand_edit_full_sweep(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = home.facts_dir() / 'old.jsonl'
    path.write_bytes(row('first'))
    ledger.mark_changed(path.parent.parent, path)
    reader = ledger.LedgerReader()
    reader.read(home)
    path.write_bytes(row('other'))
    reader.journal.full_at -= 31
    assert [f.id for f in reader.read(home)] == ['other']
    path.unlink()
    reader.journal.full_at -= 31
    assert reader.read(home) == []


def test_partial_name_is_not_consumed(tmp_path):
    marker = tmp_path / ledger.MARKER
    marker.write_bytes(b'aaaa/one.jsonl\naaaa/two')
    journal = ledger.ChangeJournal()
    assert journal.read(tmp_path) is None
    assert journal.offset == len(b'aaaa/one.jsonl\n')
    with marker.open('ab') as handle:
        handle.write(b'.jsonl\n')
    assert journal.read(tmp_path) == {'aaaa/two.jsonl'}


def test_locked_validation_detects_all_changes(tmp_path):
    path = tmp_path / 'one.jsonl'
    path.write_bytes(row('first'))
    index = ledger.WriterIndex()
    index.refresh(tmp_path)
    assert ledger._index_current(index, tmp_path)
    path.write_bytes(row('other'))
    assert not ledger._index_current(index, tmp_path)
    index.refresh(tmp_path)
    other = tmp_path / 'two.jsonl'
    other.write_bytes(row('second'))
    assert not ledger._index_current(index, tmp_path)
    other.unlink()
    path.unlink()
    assert not ledger._index_current(index, tmp_path)


def test_3000_cold_streams_stat_only_the_changed_stream(tmp_path, monkeypatch):
    home = Home(tmp_path)
    directory = home.facts_dir()
    for number in range(3000):
        (directory / f'{number}.jsonl').write_bytes(row(f'cold-{number}'))
    path = directory / '0.jsonl'
    root = directory.parent
    ledger.mark_changed(root, path)
    reader = ledger.LedgerReader()
    reader.read(home)
    index = ledger.WriterIndex()
    index.refresh(directory)
    with path.open('ab') as handle:
        handle.write(row('new'))
    ledger.mark_changed(root, path)
    real, calls = os.stat, []

    def counted(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(os, 'stat', counted)
    assert 'new' in {fact.id for fact in reader.read(home)}
    assert len(calls) == 2  # marker plus the named stream
    calls.clear()
    index.refresh(directory)
    assert 'new' in index.existing
    assert len(calls) == 1
    calls.clear()
    assert ledger._index_current(index, directory)
    assert len(calls) == 3000  # full legacy validation remains mandatory


def test_named_journal_repairs_unmarked_writes_at_30_seconds(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = home.facts_dir() / 'old.jsonl'
    path.write_bytes(row('first'))
    ledger.mark_changed(path.parent.parent, path)
    clock = [100.0]
    monkeypatch.setattr(ledger.time, 'monotonic', lambda: clock[0])
    reader = ledger.LedgerReader()
    reader.read(home)
    with path.open('ab') as handle:
        handle.write(row('unmarked'))
    clock[0] += 2
    assert [f.id for f in reader.read(home)] == ['first']
    clock[0] += 28
    assert {f.id for f in reader.read(home)} == {'first', 'unmarked'}
