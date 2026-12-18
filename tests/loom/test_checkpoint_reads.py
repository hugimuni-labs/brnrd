"""Seek checkpoint reads: tail harmony, late facts, fallbacks and resume."""
from dataclasses import asdict
import json
import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.checkpoint import Fallback, load_views
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerReader
from brr.loom.runtime.threadviews import Checkpointer
from brr.loom.runtime.wishes import wishes


def row(n, kind, by='loom:aaaa', ident=None, data=None, **extra):
    return Fact(kind=kind, by=by, id=ident or f'event:{n}', data=data or {},
                hlc=(n, 0, extra.pop('install', 'aaaa')), at=f'2026-01-01T00:{n // 60:02d}:{n % 60:02d}+00:00')


def initial_rows():
    return [
        row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        row(2, 'lease', data={'thread': 'other', 'strand': 's-other', 'gen': 1}),
        row(3, 'letter', by='person:p-person', ident='s-p/one', data={
            'id': 's-p/one', 'to': 'thread:work', 'from': 'p-person', 'body': 'please do it', 'budget': 100}),
        row(4, 'wish', by='person:p-person', ident='w-work', data={
            'wish': 'w-work', 'says': [{'letter': 's-p/one'}], 'from': 'person',
            'line': 'do the thing', 'thread': 'work'}),
        row(5, 'wish.read', ident='wish.read:1', data={
            'wish': 'w-work', 'reading': 'waiting: on the person', 'by': 'resident',
            'wait': {'on': 'letter:s-p/one', 'until': '2026-02-01T00:00:00Z'}}),
        row(6, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 2}),
    ]


def write_rows(home, rows, filename='seed.jsonl'):
    (home.facts_dir() / filename).write_text(''.join(
        json.dumps(row.row(), sort_keys=True, separators=(',', ':')) + '\n' for row in rows))


def same_wishes(a, b):
    assert set(a) == set(b), (sorted(set(a) - set(b)), sorted(set(b) - set(a)))
    for wid in sorted(a):
        assert asdict(a[wid]) == asdict(b[wid]), wid


def full_views(home):
    view = LedgerReader().refresh(home)
    return wishes(list(view))


def test_seek_checkpoint_matches_row_zero_and_tail_resume(tmp_path):
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.reader.refresh(home)
    publisher.step(force=True)
    assert (home.facts_dir() / 'views.jsonl').exists()
    oracle = full_views(home)
    loaded = load_views(home)
    same_wishes(loaded['wishes'].to_wishes(), oracle)
    # Thread-reads view comes back with the same allocation/wake answers.
    from brr.loom.runtime.project import sender_threads
    from brr.loom.runtime.loom import _uncached_wake_choice_full
    view = LedgerReader().refresh(home)
    writers = sender_threads(view)
    for thread in ('work', 'other'):
        assert loaded['threads'].wake(thread) == _uncached_wake_choice_full(list(view), thread)
        assert loaded['threads'].allocation(thread, {'p', None}, writers, 1000) == (
            100 if thread == 'work' else 1000)

    # A tail fact after the checkpoint is folded, not ignored.
    tail = Fact(kind='wish.read', by='strand:s-work', id='wish.read:tail',
                hlc=(20, 0, 'aaaa'), at='2026-01-01T00:00:20+00:00',
                data={'wish': 'w-work', 'reading': 'working on it', 'by': 'resident', 'gen': 2})
    path = home.facts_dir() / 'seed.jsonl'
    with path.open('a') as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(',', ':')) + '\n')
    loaded = load_views(home)
    oracle = full_views(home)
    same_wishes(loaded['wishes'].to_wishes(), oracle)
    assert loaded['wishes'].to_wishes()['w-work'].reads[-1]['reading'] == 'working on it'


def test_late_peer_fact_older_than_checkpoint_frontier_forces_replay(tmp_path):
    """Gate 1: a peer fact whose HLC is older than the checkpoint's prefix."""
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.reader.refresh(home)
    publisher.step(force=True)
    late = Fact(kind='wish', by='person:p', id='w-late', hlc=(3, 0, 'bbbb'),
                at='2026-01-01T00:00:03+00:00',
                data={'wish': 'w-late', 'says': [], 'from': 'person',
                      'line': 'a fact that sorts before the checkpoint', 'thread': 'work'})
    peer = home.facts_dir().parent / 'bbbb' / 'peer.jsonl'
    peer.parent.mkdir(parents=True, exist_ok=True)
    peer.write_text(json.dumps(late.row(), sort_keys=True, separators=(',', ':')) + '\n')
    with pytest.raises(Fallback):
        load_views(home)
    # Row zero includes the imported fact; nothing was folded into the wrong place.
    oracle = full_views(home)
    assert 'w-late' in oracle
    # A checkpoint built from the same full row-zero replay agrees with the fold.
    fresh = Home(tmp_path / 'fresh', install='aaaa')
    (fresh.facts_dir()).mkdir(parents=True, exist_ok=True)
    write_rows(fresh, list(LedgerReader().refresh(home)))
    pub2 = Checkpointer(fresh)
    pub2.reader.refresh(fresh)
    pub2.step(force=True)
    same_wishes(load_views(fresh)['wishes'].to_wishes(), oracle)


def test_changed_prefix_or_missing_file_invalidates_checkpoint(tmp_path):
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.reader.refresh(home)
    publisher.step(force=True)
    path = home.facts_dir() / 'seed.jsonl'
    original = path.read_bytes()
    path.write_bytes(original[:len(original) // 2])
    with pytest.raises(Fallback):
        load_views(home)
    path.write_bytes(original)
    path.unlink()
    with pytest.raises(Fallback):
        load_views(home)


def test_checkpointer_incremental_after_compaction_matches_oracle(tmp_path):
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.reader.refresh(home)
    publisher.step(force=True)
    tail = [
        Fact(kind='letter', by='person:p', id='s-p/two', hlc=(20, 0, 'aaaa'),
             at='2026-01-01T00:00:20+00:00',
             data={'id': 's-p/two', 'to': 'thread:work', 'from': 'p-person', 'body': 'more'}),
        Fact(kind='wish.result', by='strand:s-work', id='wish.result:tail', hlc=(21, 0, 'aaaa'),
             at='2026-01-01T00:00:21+00:00',
             data={'wish': 'w-work', 'kind': 'pr', 'ref': '#1', 'line': 'done', 'delivered': True}),
        Fact(kind='wish.verdict', by='person:p', id='wish.verdict:tail', hlc=(22, 0, 'aaaa'),
             at='2026-01-01T00:00:22+00:00',
             data={'wish': 'w-work', 'as': 'accepted', 'evidence': 'word', 'ref': 's-p/two'}),
    ]
    path = home.facts_dir() / 'seed.jsonl'
    with path.open('a') as handle:
        for row in tail:
            handle.write(json.dumps(row.row(), sort_keys=True, separators=(',', ':')) + '\n')
        handle.write(json.dumps(Fact(kind='lease', by='loom:aaaa', id='lease:work:3',
                                     hlc=(23, 0, 'aaaa'), at='2026-01-01T00:00:23+00:00',
                                     data={'thread': 'work', 'strand': 's-work', 'gen': 3}).row(),
                           sort_keys=True, separators=(',', ':')) + '\n')
    publisher.reader.now(home)
    publisher.step(force=True)
    oracle = full_views(home)
    same_wishes(load_views(home)['wishes'].to_wishes(), oracle)


def test_checkpointed_wishes_prefers_checkpoint_and_falls_back(tmp_path, monkeypatch):
    from brr.loom.runtime import verbs_wishes
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.reader.refresh(home)
    publisher.step(force=True)
    oracle = full_views(home)
    calls = []
    real = verbs_wishes.read_facts
    monkeypatch.setattr(verbs_wishes, 'read_facts', lambda _home: calls.append(1) or real(_home))
    same_wishes(verbs_wishes.checkpointed_wishes(home), oracle)
    assert calls == []  # served from checkpoint plus tail, no full ledger read
    # With the checkpoint gone the CLI falls back to the full fold.
    (home.facts_dir() / 'views.jsonl').unlink()
    same_wishes(verbs_wishes.checkpointed_wishes(home), oracle)
    assert calls == [1]
