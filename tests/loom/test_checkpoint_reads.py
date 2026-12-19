"""Seek checkpoint reads: tail harmony, late facts, fallbacks and resume."""
from dataclasses import asdict
import json
import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.checkpoint import Fallback, load_views, load_wishes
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
    pub2.step(force=True)
    same_wishes(load_views(fresh)['wishes'].to_wishes(), oracle)


def test_changed_prefix_or_missing_file_invalidates_checkpoint(tmp_path):
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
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
    publisher.step(force=True)
    oracle = full_views(home)
    same_wishes(load_views(home)['wishes'].to_wishes(), oracle)


def test_checkpointed_wishes_prefers_checkpoint_and_falls_back(tmp_path, monkeypatch):
    from brr.loom.runtime import verbs_wishes
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    publisher = Checkpointer(home)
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


def _write(home, rows, directory='aaaa', filename='seed.jsonl'):
    path = home.root / 'ledger' / 'facts' / directory / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        for fact in rows:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(',', ':')) + '\n')


def _state_dict(view):
    return {wid: asdict(view[wid]) for wid in view}


def test_streaming_replay_matches_canonical_union_and_falls_back_on_unsorted_file(tmp_path):
    from brr.loom.runtime.checkpoint import CanonicalStream, StreamFallback, replay
    from brr.loom.runtime.threadviews import ThreadViews
    home = Home(tmp_path / 'sorted', install='aaaa')
    rows = [
        Fact(kind='lease', by='loom:aaaa', id='lease:a1', hlc=(1, 0, 'aaaa'),
             at='2026-01-01T00:00:01+00:00', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        Fact(kind='letter', by='person:p', id='s-p/one', hlc=(2, 0, 'aaaa'),
             at='2026-01-01T00:00:02+00:00',
             data={'id': 's-p/one', 'to': 'thread:work', 'from': 'p-person', 'body': 'do it'}),
        Fact(kind='wish', by='person:p', id='w-one', hlc=(3, 0, 'aaaa'),
             at='2026-01-01T00:00:03+00:00',
             data={'wish': 'w-one', 'says': [{'letter': 's-p/one'}], 'from': 'person',
                   'line': 'do it', 'thread': 'work'}),
        Fact(kind='wish.read', by='strand:s-work', id='wish.read:c1', hlc=(4, 0, 'aaaa'),
             at='2026-01-01T00:00:04+00:00',
             data={'wish': 'w-one', 'reading': 'working', 'by': 'resident', 'gen': 1},
             after=('w-one',)),
        # Two renewals for one (install, gen): only the newest is canonical.
        Fact(kind='router.renewed', by='loom:aaaa', id='renew:1', hlc=(5, 0, 'aaaa'),
             at='2026-01-01T00:00:05+00:00', data={'install': 'aaaa', 'gen': 1, 'until': 100}),
        Fact(kind='router.renewed', by='loom:aaaa', id='renew:2', hlc=(6, 0, 'aaaa'),
             at='2026-01-01T00:00:06+00:00', data={'install': 'aaaa', 'gen': 1, 'until': 200}),
        # The same source id copied by two installs: the lower HLC is kept.
        Fact(kind='letter', by='loom:aaaa', id='shared:1', hlc=(7, 0, 'aaaa'),
             at='2026-01-01T00:00:07+00:00',
             data={'id': 'shared:1', 'to': 'thread:work', 'from': 'p-person', 'body': 'shared'}),
    ]
    peer = Fact(kind='letter', by='loom:bbbb', id='shared:1', hlc=(7, 0, 'bbbb'),
                at='2026-01-01T00:00:07+00:00',
                data={'id': 'shared:1', 'to': 'thread:work', 'from': 'p-person', 'body': 'shared'})
    other = Fact(kind='lease', by='loom:bbbb', id='lease:b1', hlc=(8, 0, 'bbbb'),
                 at='2026-01-01T00:00:08+00:00', data={'thread': 'side', 'strand': 's-side', 'gen': 1})
    _write(home, rows)
    _write(home, [peer], directory='bbbb', filename='peer.jsonl')
    _write(home, [other], directory='bbbb', filename='peer2.jsonl')
    view = LedgerReader().refresh(home)
    oracle = wishes(list(view))
    rep = replay(home)
    assert rep.max_order == __import__('brr.loom.runtime.checkpoint', fromlist=['max_order']).max_order(list(view))
    assert rep.missing == sorted(view.missing)
    assert _state_dict(rep.wishes.to_wishes()) == {k: asdict(v) for k, v in oracle.items()}
    full_threads = ThreadViews().ingest(list(view))
    assert rep.threads.states == full_threads.states
    assert len(rep.frontier) == 3
    # An unsorted file (an older fact appended after a newer one) raises
    # StreamFallback in the streaming merge, and replay falls back to the
    # canonical full fold with the same result.
    late = Fact(kind='wish.read', by='strand:s-work', id='wish.read:old', hlc=(2, 5, 'aaaa'),
                at='2026-01-01T00:00:02+00:00',
                data={'wish': 'w-one', 'reading': 'an older fact appended late', 'by': 'resident', 'gen': 1})
    _write(home, [late], filename='seed.jsonl')
    with pytest.raises(StreamFallback):
        list(CanonicalStream(home))
    rep2 = replay(home)
    oracle2 = wishes(list(LedgerReader().refresh(home)))
    assert _state_dict(rep2.wishes.to_wishes()) == {k: asdict(v) for k, v in oracle2.items()}
    other_home = Home(tmp_path / 'cause', install='aaaa')
    _write(other_home, rows)
    # A causal edge whose predecessor sorts later also falls back.
    bad = Fact(kind='wish.read', by='strand:s-work', id='wish.read:cause', hlc=(2, 9, 'aaaa'),
               at='2026-01-01T00:00:02+00:00',
               data={'wish': 'w-one', 'reading': 'before my cause', 'by': 'resident', 'gen': 1},
               after=('lease:late',))
    _write(other_home, [bad])
    _write(other_home, [Fact(kind='lease', by='loom:aaaa', id='lease:late', hlc=(9, 0, 'aaaa'),
                             at='2026-01-01T00:00:09+00:00',
                             data={'thread': 'work', 'strand': 's-work', 'gen': 2})])
    with pytest.raises(StreamFallback):
        list(CanonicalStream(other_home))
    rep3 = replay(other_home)
    oracle3 = wishes(list(LedgerReader().refresh(other_home)))
    assert _state_dict(rep3.wishes.to_wishes()) == {k: asdict(v) for k, v in oracle3.items()}


def test_checkpointer_restart_advance_and_late_fact_fallback(tmp_path):
    from brr.loom.runtime.threadviews import check
    home = Home(tmp_path, install='aaaa')
    _write(home, initial_rows())
    publisher = Checkpointer(home)
    publisher.step(force=True)
    oracle = full_views(home)
    same_wishes(load_wishes(home).to_wishes(), oracle)
    # A restarted checkpointer folds the new tail from the frontier without a
    # second row-zero replay.
    tail = Fact(kind='wish.verdict', by='person:p', id='wish.verdict:tail', hlc=(22, 0, 'aaaa'),
                at='2026-01-01T00:00:22+00:00',
                data={'wish': 'w-work', 'as': 'accepted', 'evidence': 'word', 'ref': 's-p/one'})
    _write(home, [tail])
    restarted = Checkpointer(home)
    restarted.step(force=True)
    assert restarted.last == restarted.threads.count
    oracle = full_views(home)
    same_wishes(load_views(home)['wishes'].to_wishes(), oracle)
    assert load_views(home)['wishes']['w-work'].verdict['as'] == 'accepted'
    # A late peer fact older than the new checkpoint forces a fresh replay on
    # the checkpointer's next step, and the view stays equal to row zero.
    late = Fact(kind='wish', by='person:p', id='w-late', hlc=(3, 0, 'bbbb'),
                at='2026-01-01T00:00:03+00:00',
                data={'wish': 'w-late', 'says': [], 'from': 'person', 'line': 'late wish', 'thread': 'work'})
    _write(home, [late], directory='bbbb', filename='peer.jsonl')
    with pytest.raises(Fallback):
        load_views(home)
    restarted.step(force=True)
    oracle = full_views(home)
    same_wishes(load_views(home)['wishes'].to_wishes(), oracle)
    assert check(home, repair=False)['mismatched_wishes'] == []


def test_compact_read_decodes_only_needed_chunks(tmp_path, monkeypatch):
    from brr.loom.runtime.checkpoint import CompactWishes, load_wishes
    home = Home(tmp_path, install='aaaa')
    rows = [row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
            row(2, 'lease', data={'thread': 'other', 'strand': 's-other', 'gen': 1})]
    n = 10
    for i in range(70):
        thread = 'work' if i % 2 else 'other'
        rows.append(row(100 + i, 'wish', by='person:p', ident=f'w-{i:03d}', data={
            'wish': f'w-{i:03d}', 'says': [], 'from': 'person',
            'line': f'wish {i}', 'thread': thread}))
    _write(home, rows)
    Checkpointer(home).step(force=True)
    calls = []
    real = CompactWishes._decode_chunk
    def counting(self, ci):
        calls.append(ci)
        return real(self, ci)
    monkeypatch.setattr(CompactWishes, '_decode_chunk', counting)
    view = load_wishes(home)
    assert isinstance(view, CompactWishes)
    assert calls == []
    assert view['w-005'].line == 'wish 5'
    assert len(set(calls)) == 1
    calls.clear()
    assert view.line_of('w-004') == 'wish 4'
    assert len(set(calls)) == 1
    calls.clear()
    work = list(view.iter_rows('work'))
    assert len(work) == 35
    assert len(set(calls)) <= 3
    oracle = full_views(home)
    same_wishes(view.to_wishes(), oracle)


def test_compact_tail_parity_letter_lease_need_hold_and_new_wish(tmp_path, monkeypatch):
    from brr.loom.runtime import receipts
    from brr.loom.runtime.checkpoint import load_views
    from brr.loom.runtime.threadviews import check
    home = Home(tmp_path, install='aaaa')
    rows = [
        row(1, 'lease', data={'thread': 'other', 'strand': 's-x', 'gen': 1}),
        row(2, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        row(3, 'letter', by='person:p-person', ident='s-p/one', data={
            'id': 's-p/one', 'to': 'thread:work', 'from': 'p-person', 'body': 'please', 'budget': 100}),
        row(4, 'wish', by='person:p-person', ident='w-parent', data={
            'wish': 'w-parent', 'says': [{'letter': 's-p/one'}], 'from': 'person',
            'line': 'parent wish', 'thread': 'work'}),
        # Resident ask waiting on a person's reply; probe its answer via a tail letter.
        row(5, 'wish', by='strand:s-work', ident='w-ask1', data={
            'wish': 'w-ask1', 'says': [], 'from': 'resident', 'parent': 'w-parent',
            'line': 'may I?', 'thread': 'work'}),
        # Resident ask whose answer depends on writers via a strand letter candidate.
        row(6, 'wish', by='strand:s-work', ident='w-ask2', data={
            'wish': 'w-ask2', 'says': [], 'from': 'resident', 'parent': 'w-parent',
            'line': 'will you?', 'thread': 'work'}),
        row(7, 'letter', by='strand:s-x', ident='s-x/reply', data={
            'id': 's-x/reply', 'to': 'thread:work', 'from': 's-x', 'body': 'yes', 're': 'w-ask2'}),
        # A wish with an undelivered result for the loom.started auto-hold tail.
        row(8, 'wish', by='person:p-person', ident='w-hold', data={
            'wish': 'w-hold', 'says': [{'letter': 's-p/one'}], 'from': 'person',
            'line': 'merge it', 'thread': 'work'}),
        row(9, 'wish.result', by='strand:s-work', ident='wish.result:r1', data={
            'wish': 'w-hold', 'kind': 'pr', 'ref': '7', 'line': 'opened', 'delivered': False}),
        # A needed row on the parent, open, for the cross mark tail.
        row(10, 'wish.need', by='person:p-person', ident='wish.need:n1', data={
            'wish': 'w-parent', 'n': 1, 'state': 'open', 'words': 'must be green'}),
    ]
    _write(home, rows)
    Checkpointer(home).step(force=True)
    monkeypatch.setattr(receipts, 'held_merge', lambda result, start: 'deadbeef')
    tail = [
        # Person reply answering w-ask1.
        row(30, 'letter', by='person:p-person', ident='s-p/two', data={
            'id': 's-p/two', 'to': 'thread:work', 'from': 'p-person', 'body': 'yes go',
            're': 'w-ask1'}),
        # The strand lease moves to thread work: w-ask2's writer becomes the ask's thread.
        row(31, 'lease', data={'thread': 'work', 'strand': 's-x', 'gen': 2}),
        # A child wish meets a need carried from the parent's row 1.
        row(32, 'wish', by='strand:s-work', ident='w-child', data={
            'wish': 'w-child', 'says': [], 'from': 'resident', 'parent': 'w-parent',
            'line': 'child ask', 'thread': 'work'}),
        row(33, 'wish.need', by='person:p-person', ident='wish.need:child', data={
            'wish': 'w-child', 'n': 1, 'state': 'met', 'words': 'done',
            'of': {'wish': 'w-parent', 'n': 1}}),
        # Loom start with a commit: the undelivered PR result is auto-held.
        row(34, 'loom.started', data={'commit': 'cafe1234', 'merges': {}}),
        # A brand-new person wish created by the tail.
        row(35, 'wish', by='person:p-person', ident='w-new', data={
            'wish': 'w-new', 'says': [], 'from': 'person', 'line': 'new in tail', 'thread': 'work'}),
    ]
    _write(home, tail)
    oracle = full_views(home)
    loaded = load_views(home)
    got = _state_dict(loaded['wishes'])
    assert got == {k: asdict(v) for k, v in oracle.items()}
    assert loaded['wishes']['w-ask1'].answer == 's-p/two'
    assert loaded['wishes']['w-ask2'].answer == ''
    assert loaded['wishes']['w-hold'].results[0]['delivered'] is True
    assert loaded['wishes']['w-hold'].results[0]['held'] == 'deadbeef'
    assert loaded['wishes']['w-parent'].needs[1]['state'] == 'met'
    assert 'w-new' in got
    assert check(home, repair=False)['mismatched_wishes'] == []
