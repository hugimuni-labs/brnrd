import base64
"""Seek checkpoint reads: tail harmony, late facts, fallbacks and resume."""
from dataclasses import asdict
import hashlib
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
    from brr.loom.runtime.checkpoint import checkpoint_file, load_checkpoint_set
    assert checkpoint_file(home).exists()
    assert not (home.facts_dir() / 'views.jsonl').exists()  # side store, not the fact log
    assert len(load_checkpoint_set(home)) == 5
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


def test_views_jsonl_non_checkpoint_row_is_folded_and_late_row_falls_back(tmp_path):
    """A foreign row written into views.jsonl must never be skipped.

    The first checkpoint records views.jsonl in its own frontier at the byte
    its batch starts (zero on a new file); a non-checkpoint row appended after
    it is folded (newer clock) or invalidates the checkpoint (late clock), as
    the full fold sees it. Checkpoint payloads themselves stay unparsed.
    """
    from brr.loom.runtime.checkpoint import (VIEW_PROJECTIONS, VIEW_THREADS,
                                             VIEW_WISHES, find_checkpoint)
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    views = home.facts_dir() / 'views.jsonl'
    for view in (VIEW_WISHES, VIEW_THREADS, VIEW_PROJECTIONS):
        found = find_checkpoint(home, (view,))
        own = [e for e in found['data']['frontier'] if e[0] == 'aaaa/views.jsonl']
        empty_sha = hashlib.sha256(b'').hexdigest()
        assert own == [['aaaa/views.jsonl', 0, 0, empty_sha, empty_sha, '']], (view, own)
    assert load_views(home)['checkpoint']['tail_facts'] == 0
    fresh = Fact(kind='wish.read', by='strand:s-work', id='wish.read:views',
                 hlc=(20, 0, 'aaaa'), at='2026-01-01T00:00:20+00:00',
                 data={'wish': 'w-work', 'reading': 'from views.jsonl', 'by': 'resident', 'gen': 2})
    with views.open('a') as handle:
        handle.write(json.dumps(fresh.row(), sort_keys=True, separators=(',', ':')) + '\n')
    loaded = load_views(home)
    same_wishes(loaded['wishes'].to_wishes(), full_views(home))
    assert loaded['wishes'].to_wishes()['w-work'].reads[-1]['reading'] == 'from views.jsonl'
    assert loaded['checkpoint']['tail_facts'] == 1
    # A second batch records the file's then-current end, not zero: resume the
    # verified set (which folds the views.jsonl tail row), then append a new
    # fact and force a checkpoint.
    publisher = Checkpointer(home)
    assert publisher.resume()
    end_second = views.stat().st_size
    trigger = Fact(kind='lease', by='loom:aaaa', id='lease:trig:1', hlc=(40, 0, 'aaaa'),
                   at='2026-01-01T00:00:40+00:00',
                   data={'thread': 'work', 'strand': 's-work', 'gen': 3, 'router_gen': 1})
    with (home.facts_dir() / 'trigger.jsonl').open('a') as handle:
        handle.write(json.dumps(trigger.row(), sort_keys=True, separators=(',', ':')) + '\n')
    publisher.step(force=True)
    found = find_checkpoint(home, (VIEW_WISHES,))
    own = [e for e in found['data']['frontier'] if e[0] == 'aaaa/views.jsonl']
    assert len(own) == 1 and own[0][1] == end_second and own[0][2] == min(256, end_second)
    # A late non-checkpoint row in views.jsonl (older than the checkpoint's
    # high-water clock) raises Fallback instead of being dropped.
    late = Fact(kind='wish.read', by='strand:s-work', id='wish.read:late-in-views',
                hlc=(1, 0, 'aaaa'), at='2026-01-01T00:00:01+00:00',
                data={'wish': 'w-work', 'reading': 'late in views', 'by': 'resident', 'gen': 1})
    with views.open('a') as handle:
        handle.write(json.dumps(late.row(), sort_keys=True, separators=(',', ':')) + '\n')
    with pytest.raises(Fallback):
        load_views(home)
    assert any(f.id == 'wish.read:late-in-views' for f in LedgerReader().refresh(home))


def test_views_jsonl_without_frontier_entry_is_read_not_skipped(tmp_path):
    """Legacy or hand-made checkpoints carry no views.jsonl frontier entry."""
    from brr.loom.runtime.checkpoint import find_checkpoint, VIEW_WISHES
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    from brr.loom.runtime import checkpoint as cp
    header, payload = cp._parse_checkpoint_set(cp.checkpoint_file(home).read_bytes())
    header['shared']['frontier'] = [e for e in header['shared']['frontier']
                                    if e[0] != 'aaaa/views.jsonl']
    cp.checkpoint_file(home).write_bytes(
        cp.CKPT_MAGIC + json.dumps(header, sort_keys=True, separators=(',', ':')).encode()
        + b'\n' + bytes(payload))
    views = home.facts_dir() / 'views.jsonl'
    found = find_checkpoint(home, (VIEW_WISHES,))
    assert all(e[0] != 'aaaa/views.jsonl' for e in found['data']['frontier'])
    fresh = Fact(kind='wish.read', by='strand:s-work', id='wish.read:unseen-views',
                 hlc=(20, 0, 'aaaa'), at='2026-01-01T00:00:20+00:00',
                 data={'wish': 'w-work', 'reading': 'unseen views', 'by': 'resident', 'gen': 2})
    with views.open('a') as handle:
        handle.write(json.dumps(fresh.row(), sort_keys=True, separators=(',', ':')) + '\n')
    loaded = load_views(home)
    same_wishes(loaded['wishes'].to_wishes(), full_views(home))
    assert loaded['wishes'].to_wishes()['w-work'].reads[-1]['reading'] == 'unseen views'


def test_startup_checkpoint_matches_health_and_record_start_facts(tmp_path):
    """The compact startup view equals the full reads Health and record_start make."""
    from brr.loom.runtime.checkpoint import load_startup
    from brr.loom.runtime.health import Health, _episodes, open_streaks
    from brr.loom.runtime.startupviews import StartupState
    from brr.loom.runtime.ledger import read_facts
    home = Home(tmp_path, install='aaaa')
    rows = initial_rows() + [
        row(7, 'loom.degraded', ident='loom.degraded:aaaa:tick:a',
            data={'install': 'aaaa', 'step': 'tick', 'since': '2026-01-01T00:00:07+00:00',
                  'error': 'E: one', 'episode': '2026-01-01T00:00:07+00:00', 'dips': 1}),
        row(8, 'loom.degraded', ident='loom.degraded:aaaa:tick:b',
            data={'install': 'aaaa', 'step': 'tick', 'since': '2026-01-01T00:01:08+00:00',
                  'error': 'E: two', 'episode': '2026-01-01T00:00:07+00:00', 'dips': 2}),
        row(9, 'loom.degraded', ident='loom.degraded:aaaa:other:c',
            data={'install': 'aaaa', 'step': 'other', 'since': '2026-01-01T00:00:08+00:00',
                  'error': 'F: x', 'episode': '2026-01-01T00:00:08+00:00', 'dips': 1}),
        row(10, 'loom.recovered', ident='loom.recovered:aaaa:other:c',
            data={'install': 'aaaa', 'step': 'other', 'since': '2026-01-01T00:00:08+00:00',
                  'told': 'F at x', 'grade': 2, 'up': '2026-01-01T00:00:10+00:00',
                  'episode': '2026-01-01T00:00:08+00:00'}),
        row(11, 'loom.degraded', ident='loom.degraded:bbbb:tick:z',
            data={'install': 'bbbb', 'step': 'tick', 'since': '2026-01-01T00:00:11+00:00',
                  'error': 'E: other install', 'episode': '2026-01-01T00:00:11+00:00', 'dips': 1}),
        row(12, 'pr.merged', ident='pr.merged:o/r#1',
            data={'thread': 'work', 'repo': 'o/r', 'number': 1, 'merge_commit': 'aaa',
                  'head': 'h1', 'url': 'https://x/1'}),
        row(13, 'pr.merged', ident='pr.merged:c0-o/r#1',
            data={'thread': 'work', 'repo': 'o/r', 'number': 1, 'merge_commit': 'aaa',
                  'head': 'h1', 'url': 'https://x/1'}),
        row(14, 'pr.opened', ident='pr.opened:o/r#2',
            data={'thread': 'work', 'repo': 'o/r', 'number': 2, 'head': 'h2'}),
        row(15, 'loom.started', ident='start:1',
            data={'install': 'aaaa', 'commit': 'c1', 'loaded': ['o/r#1'], 'merges': {}}),
        row(16, 'loom.started', ident='start:2',
            data={'install': 'aaaa', 'commit': 'c2', 'loaded': ['o/r#1'], 'merges': {}}),
        row(17, 'update.checked', ident='update.checked:1',
            data={'install': 'aaaa', 'root': str(tmp_path), 'ok': True, 'new': 'c2',
                  'base': 'c1', 'tip': 'c2', 'mode': 'ff', 'own': 0}),
        row(18, 'update.checked', ident='update.checked:2',
            data={'install': 'aaaa', 'root': str(tmp_path), 'ok': True, 'new': 'c2',
                  'base': 'c1', 'tip': 'c2', 'mode': 'ff', 'own': 0}),
    ]
    write_rows(home, rows)
    Checkpointer(home).step(force=True)
    state = load_startup(home)
    assert state is not None
    full = read_facts(home)
    facts_state = StartupState.from_facts(full)
    assert state.merged == facts_state.merged
    assert state.opened == facts_state.opened
    assert state.starts == facts_state.starts == {'aaaa': ['c1', 'c2']}
    assert len(state.updates) == 1 == len(facts_state.updates)
    assert state.latest_update('aaaa', str(tmp_path)) == facts_state.latest_update('aaaa', str(tmp_path))
    assert state.streaks('aaaa') == facts_state.streaks('aaaa') == [
        ('tick', '2026-01-01T00:00:07+00:00', 'E: one'),
        ('tick', '2026-01-01T00:01:08+00:00', 'E: two')]
    assert state.streaks('bbbb') == facts_state.streaks('bbbb')
    assert state.episodes('aaaa') == facts_state.episodes('aaaa')
    old = Health(home, full, lambda *a, **k: None)
    new = Health(home, None, lambda *a, **k: None, state=state)
    assert set(old.streaks) == set(new.streaks) and set(old.episodes) == set(new.episodes)
    for step in old.streaks:
        assert old.streaks[step].__dict__ == new.streaks[step].__dict__
    for step in old.episodes:
        assert old.episodes[step].__dict__ == new.episodes[step].__dict__
    assert open_streaks(full, 'aaaa') and _episodes(full, 'aaaa', 0)
    # A health fact appended after the checkpoint is folded from the tail.
    tail = Fact(kind='loom.degraded', by='loom:aaaa', id='loom.degraded:aaaa:late:q',
                hlc=(30, 0, 'aaaa'), at='2026-01-01T00:00:30+00:00',
                data={'install': 'aaaa', 'step': 'late', 'since': '2026-01-01T00:00:30+00:00',
                      'error': 'G', 'episode': '2026-01-01T00:00:30+00:00', 'dips': 1})
    path = home.facts_dir() / 'seed.jsonl'
    with path.open('a') as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(',', ':')) + '\n')
    again = load_startup(home)
    assert ('late', '2026-01-01T00:00:30+00:00', 'G') in again.streaks('aaaa')


def test_resume_replay_equals_row_zero_replay_and_continues(tmp_path):
    """A resumed Checkpointer folds tail and writes the same checkpoint as row zero."""
    from brr.loom.runtime.checkpoint import replay, resume_replay, find_checkpoint
    from brr.loom.runtime.ledger import read_facts
    base = _projection_rows() + [
        row(17, 'wish', by='person:p-person', ident='w-work', data={
            'wish': 'w-work', 'says': [{'letter': 's-p/one'}], 'from': 'person',
            'line': 'do the thing', 'thread': 'work'}),
        row(18, 'wish.read', ident='wish.read:1', data={
            'wish': 'w-work', 'reading': 'waiting', 'by': 'resident',
            'wait': {'on': 'letter:s-p/one', 'until': '2026-02-01T00:00:00Z'}}),
    ]
    home = Home(tmp_path / 'resume', install='aaaa')
    write_rows(home, base)
    Checkpointer(home).step(force=True)
    fresh = replay(home)
    resumed = resume_replay(home, known_ids={f.id for f in read_facts(home)})
    assert resumed.threads.states == fresh.threads.states
    assert resumed.threads.bodies == fresh.threads.bodies
    assert {w: asdict(x) for w, x in resumed.wishes.to_wishes().items()} == \
           {w: asdict(x) for w, x in fresh.wishes.to_wishes().items()}
    assert resumed.projections.holder() == fresh.projections.holder()
    assert resumed.projections.unanswered_ids() == fresh.projections.unanswered_ids()
    assert resumed.projections.receipts('aaaa') == fresh.projections.receipts('aaaa')
    assert resumed.startup.to_data() == fresh.startup.to_data()
    assert resumed.frontier == fresh.frontier
    stored = find_checkpoint(home, ('wishes',))['data']
    assert resumed.max_order == stored['max_order']
    assert sorted(resumed.missing) == sorted(fresh.missing)
    # Same tail over a resumed writer and over a forced row-zero replay.
    other = Home(tmp_path / 'fresh', install='aaaa')
    write_rows(other, base)
    Checkpointer(other).step(force=True)
    from brr.loom.runtime.checkpoint import checkpoint_file, load_checkpoint_set
    checkpoint_file(other).unlink()  # start "other" from row zero, not a resume
    tail = [
        row(30, 'lease', ident='lease:work:2',
            data={'thread': 'work', 'strand': 's-work', 'gen': 2, 'router_gen': 1}),
        row(31, 'letter', by='person:p-person', ident='s-p/later', data={
            'id': 's-p/later', 'to': 'thread:work', 'from': 'p-person', 'body': 'later'}),
        row(32, 'wish.read', ident='wish.read:2', data={
            'wish': 'w-work', 'reading': 'working', 'by': 'resident', 'gen': 2}),
        row(33, 'loom.degraded', ident='loom.degraded:aaaa:tick:t',
            data={'install': 'aaaa', 'step': 'tick', 'since': '2026-01-01T00:00:33+00:00',
                  'error': 'E: tail', 'episode': '2026-01-01T00:00:33+00:00', 'dips': 1}),
        Fact(kind='note', by='strand:s-work', id='note:after-prefix', hlc=(34, 0, 'aaaa'),
             at='2026-01-01T00:00:34+00:00', data={'why': 'after old'}, after=('s-p/one',)),
    ]
    for h in (home, other):
        write_rows(h, tail, filename='tail.jsonl')
    ids = {f.id for f in read_facts(home)}
    for h in (home, other):
        writer = Checkpointer(h, known_ids=ids if h is home else None)
        writer.step(force=True)
    views_a = {r['data']['view']: r['data'] for r in load_checkpoint_set(home)}
    views_b = {r['data']['view']: r['data'] for r in load_checkpoint_set(other)}
    from brr.loom.runtime.checkpoint import _unpack
    blobs = {'wishes_index', 'wishes_state', 'wishes_small', 'projections_zlib', 'startup_zlib',
             'router_zlib'}

    def rows_of(data):
        text = data['wishes_rows']
        binary = isinstance(text, (bytes, bytearray, memoryview))
        text = text if binary else str(text).encode()
        sizes = _unpack(data['wishes_index'])['sizes']
        out, off = {}, 0
        for size in sizes:
            if binary:
                chunk = bytes(text[off:off + int(size)])
                off += int(size)
            else:
                chars = 4 * ((int(size) + 2) // 3)
                chunk = base64.b64decode(text[off:off + chars])
                off += chars
            import base64, zlib
            raw = zlib.decompress(chunk)
            for line in raw.splitlines():
                if line:
                    record = json.loads(line)
                    out[record['w']['id']] = (record['w'], record.get('u'))
        return out

    for view in ('thread-reads', 'wishes', 'projections', 'startup', 'router'):
        last_a, last_b = views_a[view], views_b[view]
        for key in set(last_a) | set(last_b):
            if key in ('digests', 'next_check', 'frontier', 'wishes_rows'):
                continue
            va, vb = last_a.get(key), last_b.get(key)
            if key in blobs:
                va, vb = _unpack(va), _unpack(vb)
            if key == 'wishes_state':
                # recent is a tail-letter lookup cache: the resumed writer folds
                # tail letters with capture off (cache populated), the first
                # row-zero snapshot folds them with capture on (cache empty). The
                # rows and every other global are identical.
                va, vb = dict(va), dict(vb)
                va.pop('recent', None)
                vb.pop('recent', None)
            assert va == vb, (view, key)
        assert last_a['counts'] == last_b['counts'], view
        if view == 'wishes':
            assert rows_of(last_a) == rows_of(last_b)
    assert load_views(home)['checkpoint']['tail_facts'] == 0
    assert load_views(other)['checkpoint']['tail_facts'] == 0
    assert load_views(home)['threads'].states == load_views(other)['threads'].states
    same_wishes(load_views(home)['wishes'].to_wishes(), load_views(other)['wishes'].to_wishes())
    assert find_checkpoint(home, ('startup',))['data']['counts'] == find_checkpoint(other, ('startup',))['data']['counts']


def test_resume_frontier_never_covers_rows_unfolded_by_a_racing_append(tmp_path, monkeypatch):
    """A peer append to an existing file and a new peer file created right
    after the tail bytes were read stay past the resumed frontier; the next
    advance folds them and its checkpoint equals a full row-zero replay."""
    import shutil
    from brr.loom.runtime import checkpoint as cp
    from brr.loom.runtime.ledger import read_facts
    home = Home(tmp_path / 'race', install='aaaa')
    write_rows(home, _projection_rows())
    Checkpointer(home).step(force=True)
    seed = home.facts_dir() / 'seed.jsonl'
    # A tail row newer than the checkpoint puts real bytes past the frontier so
    # the resume scan reaches the parse hook below (the side store keeps the
    # checkpoint itself out of views.jsonl).
    pre = Fact(kind='note', by='loom:aaaa', id='note:pre-tail', hlc=(49, 0, 'aaaa'),
               at='2026-01-01T00:00:49+00:00', data={'why': 'tail read trigger'})
    with seed.open('a') as handle:
        handle.write(json.dumps(pre.row(), sort_keys=True, separators=(',', ':')) + '\n')
    seed_bytes_before = seed.stat().st_size
    existing = Fact(kind='letter', by='person:p-person', id='s-p/inject1', hlc=(50, 0, 'aaaa'),
                    at='2026-01-01T00:00:50+00:00',
                    data={'id': 's-p/inject1', 'to': 'thread:work', 'from': 'p-person',
                          'body': 'injected existing file'})
    peer_rows = [
        Fact(kind='wish', by='person:p-person', id='w-inject', hlc=(51, 0, 'bbbb'),
             at='2026-01-01T00:00:51+00:00',
             data={'wish': 'w-inject', 'says': [{'letter': 's-p/inject1'}], 'from': 'person',
                   'line': 'injected new file', 'thread': 'work'}),
        Fact(kind='wish.read', by='loom:bbbb', id='wish.read:inject', hlc=(52, 0, 'bbbb'),
             at='2026-01-01T00:00:52+00:00',
             data={'wish': 'w-inject', 'reading': 'injected', 'by': 'resident'}),
    ]
    fired = []
    real_parse = cp._parse_complete_tail

    def parse_with_race(complete):
        if not fired:
            fired.append(True)
            # The peer writes right after this file's bytes were read: an append
            # to the existing file and a brand-new peer fact file.
            with seed.open('a') as handle:
                handle.write(json.dumps(existing.row(), sort_keys=True, separators=(',', ':')) + '\n')
            peer = home.facts_dir().parent / 'bbbb' / 'peer.jsonl'
            peer.parent.mkdir(parents=True, exist_ok=True)
            peer.write_text(''.join(
                json.dumps(r.row(), sort_keys=True, separators=(',', ':')) + '\n' for r in peer_rows))
        return real_parse(complete)

    monkeypatch.setattr(cp, '_parse_complete_tail', parse_with_race)
    known = {f.id for f in read_facts(home)}
    resumed = cp.resume_replay(home, known_ids=known)
    assert fired == [True]
    # The resumed frontier stops where the folded bytes ended, before both peers.
    seed_entry = next(e for e in resumed.frontier if e[0] == 'aaaa/seed.jsonl')
    assert seed_entry[1] == seed_bytes_before
    assert all(e[0] != 'bbbb/peer.jsonl' for e in resumed.frontier)
    assert resumed.max_order[0] < 50
    # The next advance reads exactly the racing rows that were not folded.
    delta, new_frontier = cp.advance_scan(home, resumed.frontier)
    assert {f.id for f in delta} == {'s-p/inject1', 'w-inject', 'wish.read:inject'}
    # Continue the resumed writer: its next checkpoint must equal a fresh
    # row-zero replay of the same ledger.
    writer = Checkpointer(home, known_ids=known)
    writer._install(resumed)
    writer.step(force=True)
    other = Home(tmp_path / 'fresh', install='aaaa')
    dest = other.root / 'ledger' / 'facts'
    shutil.copytree(home.root / 'ledger' / 'facts', dest)
    Checkpointer(other).step(force=True)
    from brr.loom.runtime.checkpoint import _unpack, load_checkpoint_set
    views_a = {r['data']['view']: r['data'] for r in load_checkpoint_set(home)}
    views_b = {r['data']['view']: r['data'] for r in load_checkpoint_set(other)}
    blobs = {'wishes_index', 'wishes_state', 'wishes_small', 'projections_zlib', 'startup_zlib',
             'router_zlib'}
    for view in ('thread-reads', 'wishes', 'projections', 'startup', 'router'):
        a, b = views_a[view], views_b[view]
        for key in set(a) | set(b):
            if key in ('digests', 'next_check', 'frontier', 'wishes_rows'):
                continue
            va, vb = a.get(key), b.get(key)
            if key in blobs:
                va, vb = _unpack(va), _unpack(vb)
            if key == 'wishes_state':
                va, vb = dict(va), dict(vb)
                va.pop('recent', None)
                vb.pop('recent', None)
            assert va == vb, (view, key)
        assert a['counts'] == b['counts'], view
    loaded = load_views(home)
    oracle = load_views(other)
    assert 'w-inject' in loaded['wishes'].to_wishes()
    same_wishes(loaded['wishes'].to_wishes(), oracle['wishes'].to_wishes())
    assert loaded['threads'].states == oracle['threads'].states
    assert loaded['checkpoint']['tail_facts'] == 0
    assert oracle['checkpoint']['tail_facts'] == 0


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

    def boom(_home):
        calls.append(1)
        raise AssertionError("read_facts called by the wishes CLI")

    monkeypatch.setattr(verbs_wishes, 'read_facts', boom)
    same_wishes(verbs_wishes.checkpointed_wishes(home), oracle)
    assert calls == []  # served from checkpoint plus tail, no full ledger read
    # With the checkpoint gone the CLI falls back to the narrow kinds read, not read_facts.
    from brr.loom.runtime.checkpoint import checkpoint_file
    checkpoint_file(home).unlink()
    same_wishes(verbs_wishes.checkpointed_wishes(home), oracle)
    assert calls == []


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


def test_compact_read_builds_each_stored_wish_once(tmp_path, monkeypatch):
    """A boundary render walks the mapping about ten times; each walk used to
    build every Wish again (about 10,000 builds a render on the live home)."""
    from brr.loom.runtime import wishviews
    from brr.loom.runtime.checkpoint import CompactWishes, load_wishes
    home = Home(tmp_path, install='aaaa')
    rows = [row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1})]
    for i in range(30):
        rows.append(row(100 + i, 'wish', by='person:p', ident=f'w-{i:03d}', data={
            'wish': f'w-{i:03d}', 'says': [], 'from': 'person',
            'line': f'wish {i}', 'thread': 'work' if i % 2 else 'other'}))
    _write(home, rows)
    Checkpointer(home).step(force=True)
    built = []
    real = wishviews.wish_from_row
    def counting(r):
        built.append(r.get('id'))
        return real(r)
    monkeypatch.setattr(wishviews, 'wish_from_row', counting)
    view = load_wishes(home)
    assert isinstance(view, CompactWishes)
    for _ in range(3):
        assert len(list(view.values())) == 30
    assert len(list(view.iter_rows('work'))) == 15
    assert view['w-004'] is view['w-004']
    assert len(built) == 30
    same_wishes(view.to_wishes(), full_views(home))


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


def test_stream_bounds_descriptors_and_fails_closed_under_low_rlimit(tmp_path):
    """80 one-line files with distinct ids survive RLIMIT_NOFILE=24: no drops."""
    import os
    import subprocess
    import sys
    home = Home(tmp_path / 'lowfd', install='aaaa')
    files = home.root / 'ledger' / 'facts' / 'aaaa'
    files.mkdir(parents=True)
    for n in range(80):
        fact = row(n + 1, 'note', ident=f'note:{n:03d}', by='loom:aaaa', data={'body': 'x'})
        (files / f'{n:03d}.jsonl').write_text(
            json.dumps(fact.row(), sort_keys=True, separators=(',', ':')) + '\n')
    src = str(__import__('pathlib').Path(__file__).resolve().parents[2] / 'src')
    script = (
        "import json, os, resource, sys\n"
        f"sys.path.insert(0, {src!r})\n"
        "from brr.loom.runtime.home import Home\n"
        "from brr.loom.runtime.checkpoint import CanonicalStream\n"
        "home = Home(sys.argv[1])\n"
        "soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)\n"
        "limit = 24 if hard in (resource.RLIM_INFINITY, -1) or hard >= 24 else hard\n"
        "resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))\n"
        "facts = list(CanonicalStream(home))\n"
        "stream = CanonicalStream(home); list(stream)\n"
        "print(json.dumps({'facts': len(facts), 'frontier': len(stream.frontier),"
        " 'ids': len({f.id for f in facts}), 'limit': limit, 'rows': stream.rows_total}))\n"
    )
    env = dict(os.environ)
    env['PYTHONPATH'] = src + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    proc = subprocess.run([sys.executable, '-c', script, str(home.root)],
                          capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got == {'facts': 80, 'frontier': 80, 'ids': 80, 'limit': 24, 'rows': 80}
    # An unreadable stream is refused, never skipped.
    from brr.loom.runtime import checkpoint as cp
    bad = files / '000.jsonl'
    real_open = __import__('pathlib').Path.open
    def guarded(self, *a, **k):
        if self == bad:
            raise PermissionError('denied')
        return real_open(self, *a, **k)
    mp = pytest.MonkeyPatch()
    mp.setattr(__import__('pathlib').Path, 'open', guarded)
    try:
        with pytest.raises(cp.FileChanged):
            list(cp.CanonicalStream(home))
    finally:
        mp.undo()


def test_stream_detects_replacement_truncation_rewrite_and_sees_append(tmp_path, monkeypatch):
    import os
    from brr.loom.runtime import checkpoint as cp
    from brr.loom.runtime.checkpoint import CanonicalStream, FileChanged, _FileStream

    def write(path, rows):
        path.write_text(''.join(
            json.dumps(r.row(), sort_keys=True, separators=(',', ':')) + '\n' for r in rows))

    def one_file_case(name):
        home = Home(tmp_path / name, install='aaaa')
        files = home.root / 'ledger' / 'facts' / 'aaaa'
        files.mkdir(parents=True)
        rows = [row(n + 1, 'note', ident=f'note:{n}', by='loom:aaaa',
                    data={'body': 'x' * 200}) for n in range(2)]
        target = files / '000.jsonl'
        write(target, rows)
        return home, target, rows

    monkeypatch.setattr(_FileStream, 'CHUNK', 64)
    real_fill = _FileStream._fill
    for mode in ('replace', 'truncate', 'rewrite'):
        home, target, rows = one_file_case(mode)
        seen = []
        def fill(self):
            ok = real_fill(self)
            if self.rel == 'aaaa/000.jsonl' and not seen:
                seen.append(True)
                if mode == 'replace':
                    replacement = target.with_suffix('.new')
                    write(replacement, [rows[1]])
                    os.replace(replacement, target)
                elif mode == 'truncate':
                    target.write_bytes(b'')
                else:
                    target.write_bytes(b' ' * target.stat().st_size)
            return ok
        monkeypatch.setattr(_FileStream, '_fill', fill)
        with pytest.raises(FileChanged):
            list(CanonicalStream(home))
        monkeypatch.setattr(_FileStream, '_fill', real_fill)
    # A normal append between fills is read by this replay.
    home, target, rows = one_file_case('append')
    added = []
    def append_fill(self):
        ok = real_fill(self)
        if self.rel == 'aaaa/000.jsonl' and not added:
            added.append(True)
            extra = row(9, 'note', ident='note:late', by='loom:aaaa', data={'body': 'y' * 200})
            with target.open('a') as handle:
                handle.write(json.dumps(extra.row(), sort_keys=True, separators=(',', ':')) + '\n')
        return ok
    monkeypatch.setattr(_FileStream, 'CHUNK', 16)
    monkeypatch.setattr(_FileStream, '_fill', append_fill)
    facts = list(CanonicalStream(home))
    monkeypatch.setattr(_FileStream, '_fill', real_fill)
    assert [f.id for f in facts] == ['note:0', 'note:1', 'note:late']
    # An append after EOF is visible on the next replay / advance_scan from the frontier.
    home2, target2, rows2 = one_file_case('after_eof')
    first = cp.replay(home2)
    extra = row(9, 'note', ident='note:later', by='loom:aaaa', data={'body': 'z'})
    with target2.open('a') as handle:
        handle.write(json.dumps(extra.row(), sort_keys=True, separators=(',', ':')) + '\n')
    additions, frontier = cp.advance_scan(home2, first.frontier)
    assert [f.id for f in additions] == ['note:later']
    assert cp.replay(home2).max_order[3] == 'note:later' or cp.replay(home2).max_order != first.max_order
    # A checkpoint is never published from a stream that saw a replaced file.
    home3, target3, rows3 = one_file_case('publish')
    from brr.loom.runtime.threadviews import Checkpointer
    trigger = []
    def replace_fill(self):
        ok = real_fill(self)
        if self.rel == 'aaaa/000.jsonl' and not trigger:
            trigger.append(True)
            replacement = target3.with_suffix('.new')
            write(replacement, [rows3[1]])
            os.replace(replacement, target3)
        return ok
    monkeypatch.setattr(_FileStream, '_fill', replace_fill)
    with pytest.raises(FileChanged):
        Checkpointer(home3).step(force=True)
    monkeypatch.setattr(_FileStream, '_fill', real_fill)
    assert not (home3.facts_dir() / 'views.jsonl').exists()


def test_writer_tail_wish_names_letter_from_prefix(tmp_path):
    """A live writer's post-checkpoint wish may cite an older prefix letter."""
    from brr.loom.runtime.checkpoint import load_views
    home = Home(tmp_path, install='aaaa')
    rows = [
        row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        row(2, 'letter', by='person:p-person', ident='s-p/old', data={
            'id': 's-p/old', 'to': 'thread:work', 'from': 'p-person', 'body': 'an old letter'}),
    ]
    _write(home, rows)
    publisher = Checkpointer(home)
    publisher.step(force=True)
    (home.facts_dir() / 'views.jsonl').exists()
    new = row(30, 'wish', by='strand:s-work', ident='w-new', data={
        'wish': 'w-new', 'says': [{'letter': 's-p/old'}], 'from': 'resident',
        'parent': 'w-new', 'line': 'later wish', 'thread': 'work'})
    _write(home, [new])
    publisher.step(force=True)
    oracle = full_views(home)
    from brr.loom.runtime.verbs_wishes import checkpointed_wishes
    same_wishes(checkpointed_wishes(home), oracle)
    # The reader may refuse an old prefix letter it never saw referenced and
    # fall back to the full fold; the CLI covers that, the writer must not.
    try:
        loaded = load_views(home)
    except Fallback:
        loaded = None
    if loaded is not None:
        same_wishes(loaded['wishes'].to_wishes(), oracle)


def test_stream_rejects_same_size_rewrite_after_first_fact_with_default_chunk(tmp_path):
    """Default CHUNK=8192: overwriting a 3x5000-byte file in place after one fact
    must not continue with the old buffered prefix mixed into the new version."""
    from brr.loom.runtime.checkpoint import CanonicalStream, FileChanged

    def version(letter):
        return [row(i + 1, 'note', by='loom:aaaa', ident=f'note:{i}',
                    data={'body': letter + 'x' * 5000}) for i in range(3)]

    def blob(facts):
        return ''.join(json.dumps(f.row(), sort_keys=True, separators=(',', ':')) + '\n'
                       for f in facts).encode()

    home = Home(tmp_path, install='aaaa')
    files = home.root / 'ledger' / 'facts' / 'aaaa'
    files.mkdir(parents=True)
    target = files / '000.jsonl'
    a_bytes, b_bytes = blob(version('A')), blob(version('B'))
    assert len(a_bytes) == len(b_bytes)
    target.write_bytes(a_bytes)
    stream = CanonicalStream(home)
    it = iter(stream)
    first = next(it)
    assert first.id == 'note:0' and first.data['body'].startswith('A')
    with target.open('r+b') as handle:
        handle.seek(0)
        handle.write(b_bytes)
        handle.truncate()
    with pytest.raises(FileChanged):
        list(it)
    fresh = list(CanonicalStream(home))
    assert [f.id for f in fresh] == ['note:0', 'note:1', 'note:2']
    assert all(f.data['body'].startswith('B') for f in fresh)


def _projection_rows():
    return [
        row(1, 'router', ident='router:1', data={'gen': 1}),
        row(2, 'lease', ident='lease:work:1',
            data={'thread': 'work', 'strand': 's-work', 'gen': 1, 'router_gen': 1}),
        row(3, 'source', ident='source:1',
            data={'channel': 'channel:telegram/42', 'body': 'chat'}),
        row(4, 'letter', by='loom:aaaa', ident='s-p/one', data={
            'id': 's-p/one', 'to': 'thread:work', 'from': 'p-person',
            'cites': 'source:1', 'body': 'please do it'}),
        row(5, 'letter', by='person:p-person', ident='s-p/two', data={
            'id': 's-p/two', 'to': 'thread:work', 'from': 'p-person', 'body': 'and this'}),
        row(6, 'letter', by='person:p-person', ident='s-p/three', data={
            'id': 's-p/three', 'to': 'thread:work', 'from': 'p-person', 'body': 'third'}),
        row(7, 'letter', by='person:p-person', ident='s-p/four', data={
            'id': 's-p/four', 'to': 'thread:work', 'from': 'p-person', 'body': 'fourth'}),
        row(8, 'note', by='person:p-person', ident='note:1', data={'re': 's-p/two', 'why': 'thanks'}),
        row(9, 'letter', by='strand:s-work', ident='s-work/silent', data={
            'id': 's-work/silent', 're': 's-p/three', 'triage': 'silent joke', 'gen': 1, 'body': 'ha'}),
        row(10, 'letter', by='strand:s-work', ident='s-work/reply', data={
            'id': 's-work/reply', 're': 's-p/one', 'to': 'channel:telegram/42', 'gen': 1, 'body': 'done'}),
        row(11, 'speech', ident='speech:1', data={'key': 's-work/reply', 'state': 'sent'}),
        row(12, 'speech.part', ident='speech.part:1', data={
            'key': 's-work/reply', 'channel': 'channel:telegram/42', 'receipt': {'message_id': 7}}),
        row(13, 'pr.opened', ident='pr:1', data={
            'thread': 'work', 'repo': 'o/r', 'number': 11, 'url': 'https://x/11', 'head': 'aaa'}),
        row(14, 'pr.merged', ident='pr:2', data={
            'thread': 'work', 'repo': 'o/r', 'number': 11, 'merge_commit': 'bbb', 'head': 'bbb'}),
        row(15, 'loom.started', ident='start:1', data={
            'install': 'aaaa', 'commit': 'bbb', 'loaded': ['o/r#11'], 'merges': {}}),
        row(16, 'pr.opened', ident='pr:3', data={
            'thread': 'other', 'repo': 'o/r', 'number': 12, 'url': 'https://x/12', 'head': 'ccc'}),
    ]


def _projection_oracles(home):
    from brr.loom.runtime.owners import unanswered_letters
    from brr.loom.runtime.project import fold
    from brr.loom.runtime.receipts import receipts
    facts = list(LedgerReader().refresh(home))
    return fold(facts).holder, set(unanswered_letters(facts)), receipts(facts, 'aaaa')


def _assert_projections_match(home):
    from brr.loom.runtime.checkpoint import load_projections
    holder, unanswered, shipped = _projection_oracles(home)
    state = load_projections(home)
    assert state is not None
    assert state.holder() == holder
    assert state.unanswered_ids() == unanswered
    assert state.receipts('aaaa') == shipped


def test_projections_checkpoint_matches_full_folds_and_resumes_tail(tmp_path):
    home = Home(tmp_path, install='aaaa')
    write_rows(home, _projection_rows())
    Checkpointer(home).step(force=True)
    assert _projection_oracles(home) == (
        {'work': ('s-work', 1)}, {'s-p/four'},
        _projection_oracles(home)[2])
    _assert_projections_match(home)
    tail = [
        row(20, 'lease', ident='lease:work:2',
            data={'thread': 'work', 'strand': 's-work', 'gen': 2, 'router_gen': 1}),
        row(21, 'letter', by='person:p-person', ident='s-p/five', data={
            'id': 's-p/five', 'to': 'thread:work', 'from': 'p-person', 'body': 'fifth'}),
        row(22, 'note', by='person:p-person', ident='note:2', data={'re': 's-p/four', 'why': 'ok'}),
        row(23, 'pr.merged', ident='pr:4', data={
            'thread': 'other', 'repo': 'o/r', 'number': 12, 'merge_commit': 'ddd', 'head': 'ddd'}),
        row(24, 'loom.started', ident='start:2', data={
            'install': 'aaaa', 'commit': 'ddd', 'loaded': ['o/r#11', 'o/r#12'], 'merges': {}}),
    ]
    path = home.facts_dir() / 'seed.jsonl'
    with path.open('a') as handle:
        for fact in tail:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(',', ':')) + '\n')
    _assert_projections_match(home)
    state_holder, state_unanswered, state_shipped = _projection_oracles(home)
    assert state_holder == {'work': ('s-work', 2)}
    assert state_unanswered == {'s-p/five'}
    assert [(r.number, r.loaded) for r in state_shipped['other']] == [(12, True)]


def test_projections_checkpoint_falls_back_on_late_peer_fact(tmp_path):
    from brr.loom.runtime.checkpoint import load_projections
    home = Home(tmp_path, install='aaaa')
    write_rows(home, _projection_rows())
    Checkpointer(home).step(force=True)
    late = Fact(kind='letter', by='person:p-person', id='s-p/late', hlc=(3, 0, 'bbbb'),
                at='2026-01-01T00:00:03+00:00',
                data={'id': 's-p/late', 'to': 'thread:work', 'from': 'p-person', 'body': 'late'})
    peer = home.facts_dir().parent / 'bbbb' / 'peer.jsonl'
    peer.parent.mkdir(parents=True, exist_ok=True)
    peer.write_text(json.dumps(late.row(), sort_keys=True, separators=(',', ':')) + '\n')
    with pytest.raises(Fallback):
        load_projections(home)


def test_checkpointed_asks_serves_from_checkpoint_and_falls_back(tmp_path, monkeypatch):
    from brr.loom.runtime import verbs_asks
    from brr.loom.runtime.ledger import read_facts
    import brr.loom.runtime.asks as asks_mod
    home = Home(tmp_path, install='aaaa')
    write_rows(home, _projection_rows())
    Checkpointer(home).step(force=True)
    main = {'work': {'status': 'open', 'opened-by': 'person:p-person',
                     'plan_rows': [(True, 'work · re: s-p/one, s-p/two, s-p/three, s-p/four')]}}
    names = verbs_asks.person_names(home.root / 'self')
    from brr.loom.runtime.asks import asks as asks_fn
    full = asks_fn(list(read_facts(home)), main, None, True, install='aaaa',
                   person_names=names)
    assert 'work · s-p/four' in full and 'o/r#11 merged, loaded https://x/11' in full
    assert 's-p/one' not in full and 's-p/two' not in full and 's-p/three' not in full
    def no_fold(*_a, **_k):
        raise AssertionError('full fold used for a checkpointed asks read')
    monkeypatch.setattr(asks_mod, 'fold', no_fold)
    served = verbs_asks.checkpointed_asks(home, main, None, True)
    assert served == full
    from brr.loom.runtime.checkpoint import checkpoint_file
    checkpoint_file(home).unlink()
    assert verbs_asks.checkpointed_asks(home, main, None, True) is None


def test_checker_detects_projection_mismatch_and_repairs(tmp_path):
    from brr.loom.runtime.threadviews import check
    from brr.loom.runtime.checkpoint import load_projections
    import base64
    import zlib
    home = Home(tmp_path, install='aaaa')
    write_rows(home, _projection_rows())
    Checkpointer(home).step(force=True)
    from brr.loom.runtime.checkpoint import (_pack, _unpack, load_checkpoint_set,
                                             write_checkpoint_facts)
    from brr.daemon2.facts import Fact
    rebuilt = []
    for row in load_checkpoint_set(home):
        data = row['data']
        if data.get('view') == 'projections':
            state = _unpack(data['projections_zlib'])
            state['holders'] = {}
            data['projections_zlib'] = _pack(state)
        rebuilt.append(Fact(kind=row['kind'], by=row['by'], id=row['id'], at=row['at'],
                            data=data, hlc=tuple(row['hlc']) if row.get('hlc') else None))
    write_checkpoint_facts(home, rebuilt)
    result = check(home)
    assert result['mismatched_projections'] == ['holders']
    assert result['mismatched_threads'] == [] and result['mismatched_wishes'] == []
    assert result['repaired']
    again = check(home, repair=False)
    assert again['mismatched_projections'] == [] and again['mismatched_threads'] == []
    assert again['mismatched_wishes'] == []
    assert load_projections(home).holder() == {'work': ('s-work', 1)}


def test_ask_stub_renders_wish_line_like_the_full_wish():
    from dataclasses import asdict
    from brr.loom.runtime.checkpoint import _ask_stub, _AskStub
    from brr.loom.runtime.wishes import Wish, wish_line
    cases = [
        Wish('w-1', sender='resident', line='do a thing', thread='work', parent='w-p',
             origin='said', at='2026-05-01T00:00:00+00:00', reads=[], results=[]),
        Wish('w-2', sender='resident', line='delivered thing', thread='work', parent='w-p',
             origin='derived', at='2026-10-01T00:00:00+00:00', heard_at='',
             results=[{'at': '2026-12-18T00:00:00+00:00', 'ref': 'pr:1', 'delivered': True}]),
        Wish('w-3', sender='resident', line='expired thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00', heard_at='',
             results=[{'at': '2026-12-01T00:00:00+00:00', 'ref': 'pr:2', 'delivered': True}]),
        Wish('w-4', sender='resident', line='verdict thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00', verdict={'as': 'accepted'}, results=[]),
        Wish('w-5', sender='resident', line='read thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00',
             reads=[{'by': 'person', 'at': '2026-10-02T00:00:00+00:00'}]),
        Wish('w-6', sender='resident', line='deferred thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00', deferred_until=4102444800.0),
        Wish('w-7', sender='resident', line='granting thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00', heard_at='2026-12-18T00:00:00+00:00',
             results=[{'at': '2026-12-18T00:00:00+00:00', 'ref': 'pr:3', 'delivered': True}],
             needs={1: {'n': 1, 'words': 'more', 'state': 'open', 'at': '2026-12-18T12:00:00+00:00'}}),
        Wish('w-8', sender='resident', line='answered thing', thread='work', parent='w-p',
             origin='said', at='2026-10-01T00:00:00+00:00', answer='letter:x', results=[]),
        Wish('w-9', sender='resident', line='granting only', thread='work', parent='w-p',
             origin='said', at='2026-12-18T00:00:00+00:00',
             results=[{'at': '', 'ref': 'pr:4', 'delivered': False}]),
    ]
    now = 1797570000.315
    for wish in cases:
        stub = _AskStub(_ask_stub(wish.id, asdict(wish)))
        clone = stub.wish()
        assert clone is not None
        assert wish_line(clone, now=now) == wish_line(wish, now=now), (wish.id, wish_line(wish, now=now), wish_line(clone, now=now))


@pytest.mark.parametrize('payload', ['null', '[1]', '"x"', '5'])
def test_non_mapping_tail_row_is_skipped_and_checkpoint_stays_usable(tmp_path, payload):
    from brr.loom.runtime.checkpoint import VIEW_WISHES, find_checkpoint
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    oracle = full_views(home)
    views = home.facts_dir() / 'views.jsonl'
    with views.open('a') as handle:
        handle.write(payload + '\n')
    found = find_checkpoint(home, (VIEW_WISHES,))
    assert found is not None and found['data']['view'] == VIEW_WISHES
    loaded = load_views(home)
    same_wishes(loaded['wishes'].to_wishes(), oracle)
    # With the side checkpoint gone and only the corrupt line in views.jsonl,
    # no readable checkpoint row is left.
    from brr.loom.runtime.checkpoint import checkpoint_file
    views.write_text(payload + '\n')
    checkpoint_file(home).unlink()
    assert find_checkpoint(home, (VIEW_WISHES,)) is None


def test_rewritten_first_block_invalidates_checkpoint(tmp_path):
    home = Home(tmp_path, install='aaaa')
    rows = initial_rows() + [
        row(100 + i, 'note', by='loom:aaaa', ident=f'note:{i}', data={'body': 'x' * 200})
        for i in range(30)]
    write_rows(home, rows)
    Checkpointer(home).step(force=True)
    path = home.facts_dir() / 'seed.jsonl'
    raw = path.read_bytes()
    assert len(raw) > 4096 + 256
    # Same-length rewrite in the first block, far outside the 256-byte
    # continuity tail that ends at the frontier offset.
    changed = raw.replace(b'"at":"2026-', b'"at":"2027-', 1)
    assert len(changed) == len(raw) and changed != raw
    assert changed[-256:] == raw[-256:]
    path.write_bytes(changed)
    with pytest.raises(Fallback, match='prefix replaced'):
        load_views(home)


def test_renewal_compaction_invalidates_checkpoint(tmp_path):
    from brr.loom.runtime.renewals import compact
    from brr.loom.runtime.ledger import read_facts
    home = Home(tmp_path, install='aaaa')
    rows = initial_rows() + [
        row(300 + i, 'router.renewed', by='loom:aaaa', ident=f'renew:{i}',
            data={'install': 'aaaa', 'gen': 1, 'until': 100 + i}) for i in range(5)]
    write_rows(home, rows, filename='loom.jsonl')
    Checkpointer(home).step(force=True)
    hot = home.facts_dir() / 'loom.jsonl'
    before = hot.stat().st_ino
    compact(home)
    assert hot.stat().st_ino != before
    assert not any(f.kind == 'router.renewed' for f in read_facts(home))
    with pytest.raises(Fallback):
        load_views(home)
    Checkpointer(home).step(force=True)
    same_wishes(load_views(home)['wishes'].to_wishes(), full_views(home))


def test_non_mapping_row_with_renewal_marker_does_not_break_compact(tmp_path):
    from brr.loom.runtime.renewals import compact
    from brr.loom.runtime.ledger import read_facts
    home = Home(tmp_path, install='aaaa')
    rows = initial_rows() + [
        row(300 + i, 'router.renewed', by='loom:aaaa', ident=f'renew:{i}',
            data={'install': 'aaaa', 'gen': 1, 'until': 100 + i}) for i in range(3)]
    write_rows(home, rows, filename='loom.jsonl')
    path = home.facts_dir() / 'loom.jsonl'
    with path.open('ab') as handle:
        handle.write(b'["router.renewed"]\n')
    expected = {f.id for f in rows if f.kind != 'router.renewed'} | {'renew:2'}
    assert {f.id for f in LedgerReader().refresh(home)} == expected
    compact(home)
    assert b'["router.renewed"]\n' in path.read_bytes()
    assert not any(f.kind == 'router.renewed' for f in read_facts(home))
    assert {f.id for f in read_facts(home)} == expected - {'renew:2'}


def test_renewal_compaction_returning_to_the_saved_size_falls_back(tmp_path):
    """Compaction plus an equal-length append restores size, head and tail;
    the generation token still makes the old frontier stale."""
    from brr.loom.runtime import renewals
    home = Home(tmp_path, install='aaaa')
    path = home.facts_dir() / 'loom.jsonl'

    def line(fact):
        obj = fact.row()
        payload = obj.pop('data')
        obj['data'] = payload
        return (json.dumps(obj, separators=(',', ':')) + '\n').encode()

    head = line(row(0, 'note', ident='head', data={'body': 'H' * 4300}))
    middle = b''.join(line(fact) for fact in initial_rows())
    renewal = line(row(7, 'router.renewed', data={'gen': 1, 'until': 10, 'padding': 'R' * 600}))
    tail = line(row(8, 'note', data={'body': 'T' * 400}))
    raw = head + middle + renewal + tail
    path.write_bytes(raw)
    Checkpointer(home).step(force=True)
    data = {'body': ''}
    data['body'] = 'T' * (len(renewal) - len(line(row(9, 'note', data=data))))
    append = line(row(9, 'note', data=data))
    assert len(append) == len(renewal)
    with path.open('ab') as handle:
        handle.write(append)
    renewals.compact(home)
    changed = path.read_bytes()
    assert changed == head + middle + tail + append
    assert changed != raw and len(changed) == len(raw)
    assert changed[:4096] == raw[:4096] and changed[-256:] == raw[-256:]
    with pytest.raises(Fallback, match='generation changed'):
        load_views(home)
    Checkpointer(home).step(force=True)
    same_wishes(load_views(home)['wishes'].to_wishes(), full_views(home))


def test_full_replay_rejects_replacement_after_the_reader_scan(tmp_path, monkeypatch):
    """A replacement between LedgerReader.now and frontier capture must not
    yield a frontier with the new file's head and the old file's offset."""
    from brr.loom.runtime import checkpoint as cp
    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows() + [row(7, 'note', data={'body': 'T' * 500})])
    path = home.facts_dir() / 'seed.jsonl'
    real_now = LedgerReader.now

    def swap(self, target):
        view = real_now(self, target)
        raw = path.read_bytes()
        tmp = path.with_suffix('.tmp')
        tmp.write_bytes(raw.replace(b'"kind":"wish"', b'"kind":"note"'))
        tmp.replace(path)
        return view

    monkeypatch.setattr(LedgerReader, 'now', swap)
    with pytest.raises(Fallback, match='file replaced during replay'):
        cp._full_replay(home)
    monkeypatch.undo()
    rep = cp._full_replay(home)
    facts, _frontier = cp.advance_scan(home, rep.frontier)
    assert not facts and 'w-work' not in rep.wishes.to_wishes()


def test_copied_home_keeps_generation_frontier_valid(tmp_path):
    import shutil
    from brr.loom.runtime.renewals import compact
    home = Home(tmp_path / 'home', install='aaaa')
    rows = initial_rows() + [
        row(300 + i, 'router.renewed', by='loom:aaaa', ident=f'renew:{i}',
            data={'install': 'aaaa', 'gen': 1, 'until': 100 + i}) for i in range(3)]
    write_rows(home, rows, filename='loom.jsonl')
    Checkpointer(home).step(force=True)
    compact(home)
    Checkpointer(home).step(force=True)
    tokens = [p for p in home.facts_dir().iterdir() if p.name.endswith('.jsonl.gen')]
    assert tokens, 'a product replacement records a generation token'
    copy_root = tmp_path / 'backup'
    shutil.copytree(home.root, copy_root)
    backup = Home(copy_root, install='aaaa')
    loaded = load_views(backup)
    assert loaded['checkpoint']['tail_facts'] == 0
    same_wishes(loaded['wishes'].to_wishes(), full_views(backup))


def _held_folder_lock(home):
    import fcntl
    handle = open(home.facts_dir() / ".lock", "a+")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def test_nonblocking_checkpoint_read_defers_counts_and_surfaces_a_run(tmp_path):
    """A held folder lock never waits a non-blocking reader: it raises
    LockContended, leaves the frontier untouched, counts deferrals per folder
    and surfaces a run of them in loom.log. Blocking callers still wait."""
    from brr.loom.runtime import checkpoint as ck
    from brr.loom.runtime.checkpoint import LockContended, advance_scan
    from brr.loom.runtime.routerviews import CompactReader, load_shared

    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    frontier = shared.frontier
    folder = home.facts_dir()

    lock = _held_folder_lock(home)
    try:
        with pytest.raises(LockContended) as caught:
            advance_scan(home, frontier, blocking=False)
        assert caught.value.folder == folder
        with pytest.raises(LockContended):
            load_shared(home, blocking=False)
        # The compact reader defers, keeps its view and is not marked dead.
        reader = CompactReader(shared, router=None)
        assert reader.refresh(home) is shared
        assert shared.fell_back is False and shared.fallback_scans == 0
        row = ck.deferral_counts()[str(folder)]
        assert row["total"] == 3 and row["run"] == 3

        # Keep deferring without succeeding: the run is surfaced once it is long.
        while ck.deferral_counts()[str(folder)]["total"] < ck.DEFER_SURFACE:
            with pytest.raises(LockContended):
                advance_scan(home, frontier, blocking=False)
        row = ck.deferral_counts()[str(folder)]
        assert row["run"] == ck.DEFER_SURFACE and row["told"] >= 1
        log = (home.root / "loom" / "loom.log").read_text()
        assert "deferred: ledger read left for the next tick" in log
        assert str(folder) in log
        assert f"{ck.DEFER_SURFACE} in a row" in log

        # An exclusive non-blocking writer lock is contended too and also
        # raises instead of waiting; its run is counted against the same folder.
        from brr.loom.runtime.ledger import facts_lock
        with pytest.raises(LockContended):
            with facts_lock(folder, shared=False, blocking=False):
                pass
    finally:
        import fcntl
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()

    # Lock released: the read succeeds, the run ends, the total stays, and
    # the shared state advances in place.
    facts, new_frontier = advance_scan(home, frontier, blocking=False)
    assert facts == [] and new_frontier == frontier
    row = ck.deferral_counts()[str(folder)]
    assert row["run"] == 0 and row["total"] >= ck.DEFER_SURFACE
    assert shared.advance(home, blocking=False) is True
    assert shared.fell_back is False


def test_blocking_checkpoint_read_still_waits_for_the_folder_lock(tmp_path):
    """Off-tick callers keep the blocking lock: advance_scan with the default
    blocking=True waits until the exclusive holder releases it."""
    import fcntl
    import threading
    import time
    from brr.loom.runtime.checkpoint import advance_scan
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    frontier = load_shared(home).frontier
    lock = _held_folder_lock(home)
    done = {}

    def reader():
        started = time.monotonic()
        try:
            advance_scan(home, frontier)
            done['ok'] = True
        finally:
            done['elapsed'] = time.monotonic() - started

    worker = threading.Thread(target=reader, daemon=True)
    worker.start()
    worker.join(0.3)
    assert worker.is_alive(), "a blocking reader returned while the exclusive lock was held"
    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    lock.close()
    worker.join(5.0)
    assert not worker.is_alive() and done.get('ok') is True
    assert done['elapsed'] >= 0.3


def test_folder_run_resets_even_when_later_folder_defers(tmp_path):
    """A folder read successfully in a scan ends its deferral run even when a
    later folder in the same scan defers: its misses were not consecutive."""
    from brr.loom.runtime import checkpoint, ledger

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows())
    first = home.facts_dir()
    later = first.parent / "zzzz"
    later.mkdir()
    (later / "facts.jsonl").touch()
    with ledger.facts_lock(first, shared=False):
        with pytest.raises(ledger.LockContended):
            checkpoint.advance_scan(home, [], blocking=False)
    assert checkpoint.deferral_counts()[str(first)]["run"] == 1
    with ledger.facts_lock(later, shared=False):
        with pytest.raises(ledger.LockContended) as caught:
            checkpoint.advance_scan(home, [], blocking=False)
    assert caught.value.folder == later
    assert checkpoint.deferral_counts()[str(first)]["run"] == 0
    assert checkpoint.deferral_counts()[str(later)]["run"] == 1


def test_one_deferral_is_counted_per_folder_per_tick(tmp_path):
    """Several reads of one held folder inside one tick scope (the tick's own
    advance, a reload, a compact refresh) are one miss: the run grows per
    tick, not per attempt, and a read of that folder ends it."""
    from brr.loom.runtime import checkpoint as ck
    from brr.loom.runtime.checkpoint import LockContended, advance_scan
    from brr.loom.runtime.routerviews import CompactReader, load_shared
    from brr.loom.runtime.tick_inputs import tick_inputs

    home = Home(tmp_path, install='aaaa')
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    frontier = shared.frontier
    folder = home.facts_dir()
    reader = CompactReader(shared, router=None)
    lock = _held_folder_lock(home)
    try:
        with tick_inputs():
            for attempt in (lambda: advance_scan(home, frontier, blocking=False),
                            lambda: load_shared(home, blocking=False)):
                with pytest.raises(LockContended):
                    attempt()
            assert reader.refresh(home) is shared
            assert shared.fell_back is False and shared.fallback_scans == 0
        row = ck.deferral_counts()[str(folder)]
        assert row["total"] == 1 and row["run"] == 1
        with tick_inputs():
            with pytest.raises(LockContended):
                advance_scan(home, frontier, blocking=False)
        assert ck.deferral_counts()[str(folder)]["run"] == 2
    finally:
        import fcntl
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    advance_scan(home, frontier, blocking=False)
    assert ck.deferral_counts()[str(folder)]["run"] == 0


def test_cached_advance_revalidates_a_generation_change(tmp_path, monkeypatch):
    from brr.loom.runtime import checkpoint, ledger
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    assert shared.advance(home)
    path = next(home.facts_dir().glob("*.jsonl"))
    calls = []
    read_generation = checkpoint.read_generation

    def track(file):
        calls.append(file)
        return read_generation(file)

    monkeypatch.setattr(checkpoint, "read_generation", track)
    assert shared.advance(home)
    assert calls == []
    with ledger.facts_lock(path.parent, shared=False):
        ledger.bump_generation(path.parent, path)
    assert not shared.advance(home)
    assert calls == [path]


def test_trimmed_wish_letter_history_replays_before_answering_an_old_reference(tmp_path, monkeypatch):
    from brr.loom.runtime import wishviews
    from brr.loom.runtime.checkpoint import Fallback, load_views
    from brr.loom.runtime.verbs_wishes import checkpointed_wishes

    monkeypatch.setattr(wishviews, "SEEN_LIMIT", 1)
    home = Home(tmp_path, install="aaaa")
    _write(home, [
        row(1, "lease", data={"thread": "work", "strand": "s-work", "gen": 1}),
        row(2, "letter", by="person:p-person", ident="s-p/old", data={
            "id": "s-p/old", "to": "thread:work", "from": "p-person", "body": "old"}),
        row(3, "letter", by="person:p-person", ident="s-p/new", data={
            "id": "s-p/new", "to": "thread:work", "from": "p-person", "body": "new"}),
    ])
    publisher = Checkpointer(home)
    publisher.step(force=True)
    assert list(publisher.wishes._seen) == ["s-p/new"]
    _write(home, [row(30, "wish", by="strand:s-work", ident="w-new", data={
        "wish": "w-new", "says": [{"letter": "s-p/old"}], "from": "person",
        "line": "later wish", "thread": "work"})])
    with pytest.raises(Fallback, match="outside the checkpoint"):
        load_views(home)
    same_wishes(checkpointed_wishes(home), full_views(home))
    publisher.step(force=True)
    same_wishes(load_views(home)["wishes"].to_wishes(), full_views(home))


def test_trimmed_wish_history_folds_a_forward_reference_within_the_tail(tmp_path, monkeypatch):
    # A wish fact commonly cites a letter committed a second later; on a
    # trimmed checkpoint that letter is absent until it folds in the same
    # tail, so the miss must wait for the batch instead of forcing a replay.
    from brr.loom.runtime import wishviews
    from brr.loom.runtime.checkpoint import load_views
    from brr.loom.runtime.routerviews import load_shared

    monkeypatch.setattr(wishviews, "SEEN_LIMIT", 2)
    home = Home(tmp_path, install="aaaa")
    _write(home, [row(1, "lease", data={"thread": "work", "strand": "s-work", "gen": 1})] + [
        row(2 + i, "letter", by="person:p-person", ident=f"s-p/{i}", data={
            "id": f"s-p/{i}", "to": "thread:work", "from": "p-person", "body": str(i)})
        for i in range(3)])
    publisher = Checkpointer(home)
    publisher.step(force=True)
    assert publisher.wishes._seen_trimmed
    _write(home, [
        row(50, "wish", by="strand:s-work", ident="w-fwd", data={
            "wish": "w-fwd", "says": [{"letter": "s-p/fwd"}], "from": "person",
            "line": "forward wish", "thread": "work"}),
        row(51, "letter", by="person:p-person", ident="s-p/fwd", data={
            "id": "s-p/fwd", "to": "thread:work", "from": "p-person", "body": "fwd"}),
    ])
    same_wishes(load_views(home)["wishes"].to_wishes(), full_views(home))
    assert load_shared(home).wishes is not None


def _trimmed_home(tmp_path, monkeypatch):
    """A home whose checkpoint's letter index holds two of its three letters; no replay is allowed after it."""
    from brr.loom.runtime import wishviews

    monkeypatch.setattr(wishviews, "SEEN_LIMIT", 2)
    home = Home(tmp_path, install="aaaa")
    _write(home, [row(1, "lease", data={"thread": "work", "strand": "s-work", "gen": 1})] + [
        row(2 + i, "letter", by="person:p-person", ident=f"s-p/{i}", data={
            "id": f"s-p/{i}", "to": "thread:work", "from": "p-person", "body": str(i)})
        for i in range(3)] + [
        row(8, "wish", by="strand:s-work", ident="w-ask", data={
            "wish": "w-ask", "says": [], "from": "resident", "line": "may I?", "thread": "work",
            "answered_by": "reply"})])
    publisher = Checkpointer(home)
    publisher.step(force=True)
    assert publisher.wishes._seen_trimmed and "s-p/0" not in publisher.wishes._seen

    def replay(*_a, **_k):
        raise AssertionError("the checkpoint writer replayed the ledger from row zero")

    monkeypatch.setattr(publisher, "_replay", replay)
    return home, publisher


def _citing(kind, ref):
    if kind == "wish":
        return row(50, "wish", by="strand:s-work", ident="w-cites", data={
            "wish": "w-cites", "says": [{"letter": ref}], "from": "person",
            "line": "cites a letter", "thread": "work"})
    return row(50, "wish.verdict", by="strand:s-work", ident="wish.verdict:1", data={
        "wish": "w-ask", "as": "answered", "ref": ref})


@pytest.mark.parametrize("kind", ["wish", "wish.verdict"])
def test_a_citation_read_before_its_letter_lands_forces_no_load_and_no_replay(tmp_path, monkeypatch, kind):
    """Opening a thread appends the wish, then the letter it cites. 2026-12-26: 17 of 17 refusals
    "wish cites a letter outside the checkpoint" were a read between the two appends."""
    from brr.loom.runtime.routerviews import load_shared

    home, publisher = _trimmed_home(tmp_path, monkeypatch)
    live = load_shared(home)
    _write(home, [_citing(kind, "s-p/next")])
    assert live.advance(home), "a read between a wish and its letter was refused"
    same_wishes(live.told_wishes(), full_views(home))
    same_wishes(load_shared(home).told_wishes(), full_views(home))
    publisher.step(force=True)  # publishes while the letter is still to come
    between = load_shared(home)
    same_wishes(between.told_wishes(), full_views(home))

    _write(home, [row(51, "letter", by="person:p-person", ident="s-p/next", data={
        "id": "s-p/next", "to": "thread:work", "from": "p-person", "body": "here"})])
    full = full_views(home)
    assert (full["w-cites"].said_at if kind == "wish" else full["w-ask"].answer), \
        "the letter moves nothing in the oracle: this test proves nothing"
    for view in (live, between):
        assert view.advance(home)
        same_wishes(view.told_wishes(), full)
    same_wishes(load_shared(home).told_wishes(), full)
    publisher.step(force=True)
    same_wishes(load_shared(home).told_wishes(), full)
    resumed = Checkpointer(home)
    assert resumed.resume()


@pytest.mark.parametrize("kind", ["wish", "wish.verdict"])
def test_a_citation_of_a_letter_older_than_the_index_reads_it_from_the_router(tmp_path, monkeypatch, kind):
    from brr.loom.runtime.routerviews import load_shared

    home, publisher = _trimmed_home(tmp_path, monkeypatch)
    live = load_shared(home)
    _write(home, [_citing(kind, "s-p/0")])
    full = full_views(home)
    assert live.advance(home)
    same_wishes(live.told_wishes(), full)
    same_wishes(load_shared(home).told_wishes(), full)
    assert Checkpointer(home).resume(), "a restarted writer replayed the ledger from row zero"
    publisher.step(force=True)
    same_wishes(load_shared(home).told_wishes(), full)


def test_bulk_scan_reads_only_appended_shard(tmp_path, monkeypatch):
    from brr.loom.runtime import checkpoint, ledger
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows(), filename="seed.jsonl")
    write_rows(home, [row(20, "note")], filename="other.jsonl")
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    assert shared.advance(home)
    assert shared.advance(home)  # let the first folder metadata read settle
    if not shared.frontier.batches:
        pytest.skip("directory bulk metadata unavailable")

    opened = []
    real = checkpoint._advance_file

    def track(path, *args):
        opened.append(path.name)
        return real(path, *args)

    monkeypatch.setattr(checkpoint, "_advance_file", track)
    with ledger.facts_lock(home.facts_dir(), shared=False):
        _write(home, [row(30, "attention", data={"letter": "s-p/one", "why": "tail"})])
    assert shared.advance(home)
    assert opened == ["seed.jsonl"]
    assert [f.data["why"] for f in shared.rows_of_kind("attention")] == ["tail"]


def test_checkpoint_retains_latest_health_paths_with_raw_history(tmp_path):
    from brr.loom.runtime.checkpoint import load_startup
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows() + [
        row(20, "loom.degraded", ident="loom.degraded:aaaa:tick:old", data={
            "install": "aaaa", "step": "tick", "since": "2026-01-01T00:00:20Z",
            "error": "old"}),
        row(21, "loom.recovered", ident="loom.recovered:aaaa:tick:old", data={
            "install": "aaaa", "up": "2026-01-01T00:00:21Z", "grade": 1}),
        row(22, "loom.degraded", ident="loom.degraded:aaaa:tick:new", data={
            "install": "aaaa", "step": "tick", "since": "2026-01-01T00:00:22Z",
            "error": "new"}),
        row(23, "loom.recovered", ident="loom.recovered:aaaa:tick:new", data={
            "install": "aaaa", "up": "2026-01-01T00:00:23Z", "grade": 2}),
    ])
    Checkpointer(home).step(force=True)
    startup = load_startup(home)
    assert list(startup.recovered) == [("aaaa", "loom.degraded:aaaa:tick:new")]
    assert startup.episodes("aaaa")["tick"][2][1] == 2
    shared = load_shared(home)
    assert [f.id for f in shared.rows_of_kind("loom.recovered")] == [
        "loom.recovered:aaaa:tick:old", "loom.recovered:aaaa:tick:new",
    ]


def test_a_mixed_kind_read_sorts_once_until_one_of_its_kinds_grows(tmp_path, monkeypatch):
    # ("face", "letter", "note") mixes stored raw rows with kept extra rows:
    # sorted again on every boundary render, 30,822 rows and 23 ms each on
    # the live ledger (2026-12-21).
    from brr.loom.runtime import ledger, routerviews
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows() + [row(20, "note", data={"re": "s-p/one", "why": "done"})])
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    sorts = []
    real = routerviews.order_of

    def counted(fact):
        sorts.append(fact.id)
        return real(fact)

    monkeypatch.setattr(routerviews, "order_of", counted)
    first = [f.id for f in shared.rows_of_kind("lease", "note")]
    assert first == ["event:1", "event:2", "event:6", "event:20"]
    sorts.clear()
    assert [f.id for f in shared.rows_of_kind("lease", "note")] == first
    assert sorts == []

    with ledger.facts_lock(home.facts_dir(), shared=False):
        _write(home, [row(30, "note", data={"re": "s-p/one", "why": "again"})])
    assert shared.advance(home)
    assert [f.id for f in shared.rows_of_kind("lease", "note")] == first + ["event:30"]


def test_peer_boot_preserves_the_active_routers_wish_delivery(tmp_path, monkeypatch):
    from brr.loom.runtime import receipts
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install='aaaa')
    (tmp_path / '.git').mkdir()
    monkeypatch.setattr(receipts, 'source_root', lambda: tmp_path)
    monkeypatch.setattr(receipts, '_merge_log', lambda root, commit:
                        [('merged', 'head', 7)] if commit == 'loaded' else [])
    result = 'wish.result:work'
    write_rows(home, [
        row(1, 'router', data={'gen': 10, 'install': 'aaaa'}),
        row(2, 'wish', by='person:p-person', ident='w-work', data={
            'wish': 'w-work', 'says': [], 'from': 'person',
            'line': 'ship the change', 'thread': 'inbox'}),
        row(3, 'wish.result', ident=result, data={
            'wish': 'w-work', 'kind': 'pr', 'ref': '7', 'line': 'merged', 'delivered': False}),
        row(4, 'loom.started', data={'install': 'aaaa', 'commit': 'loaded'}),
        row(5, 'wish.verdict', by='person:p-person', data={
            'wish': 'w-work', 'as': 'accepted', 'delivery_id': result}),
    ])
    checkpointer = Checkpointer(home)
    checkpointer.step(force=True)
    view = load_shared(home)
    assert wishes(view)['w-work'].state == 'accepted'

    peer = Home(home.root, install='bbbb')
    write_rows(peer, [row(6, 'loom.started', by='loom:bbbb', install='bbbb',
                          data={'install': 'bbbb', 'commit': 'old'})])
    assert view.advance(home)
    assert wishes(view)['w-work'].state == 'accepted'
    assert full_views(home)['w-work'].state == 'accepted'
    checkpointer.step(force=True)
    assert wishes(load_shared(home))['w-work'].state == 'accepted'

    # A peer's stored boot becomes authoritative when it takes the router lease.
    _write(home, [row(7, 'router', by='loom:bbbb', install='bbbb',
                      data={'gen': 11, 'install': 'bbbb'})], directory='bbbb')
    assert wishes(load_shared(home))['w-work'].state == 'granting'
    _write(home, [row(8, 'router', data={'gen': 12, 'install': 'aaaa'})])
    assert wishes(load_shared(home))['w-work'].state == 'accepted'

    # A rollback by the active router still changes which merge is loaded.
    _write(home, [row(9, 'loom.started', data={'install': 'aaaa', 'commit': 'old'})])
    assert wishes(load_shared(home))['w-work'].state == 'granting'


def test_late_body_rows_keep_the_checkpoint_equal_to_replay(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters
    from brr.loom.runtime.owners import letter_owners
    from brr.loom.runtime.project import fold
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    prefix = initial_rows()
    prefix[-1].data.update(shell="claude", body_source="API credits")
    write_rows(home, prefix)
    Checkpointer(home).step(force=True)
    view = load_shared(home)

    earlier = [
        row(10, "guard.refused", data={"thread": "work", "strand": "s-work", "gen": 2}),
        row(11, "letter.read", data={"letter": "s-p/one", "strand": "s-work"}),
        row(12, "seat.model", data={
            "thread": "work", "strand": "s-work", "gen": 2, "model": "sonnet"}),
        row(13, "run.ended", data={"thread": "work", "run": "r-work"}),
        row(14, "wish.left", data={"wish": "w-work", "steps": ["publish"], "gen": 2}),
    ]
    local = [
        row(21, "seat.model", data={
            "thread": "work", "strand": "s-work", "gen": 2, "model": "opus"}),
        row(22, "wish.left", data={"wish": "w-work", "same": True, "gen": 2}),
    ]
    write_rows(home, local, "local.jsonl")
    view.extend(local)
    assert view.told_wishes()["w-work"].left["steps"] == []
    assert "s-p/one" in view.read_letter_owners({})
    new_letter = row(23, "letter", by="person:p-person", ident="s-p/two", data={
        "id": "s-p/two", "from": "p-person", "to": "thread:work", "body": "also this"})
    write_rows(home, earlier + [new_letter], "body.jsonl")

    assert view.advance(home)
    full = LedgerReader().refresh(home)
    kinds = tuple(dict.fromkeys(f.kind for f in earlier + local))
    for kind in kinds:
        assert view.rows_of_kind(kind) == [f for f in full if f.kind == kind]
    assert view.rows_of_kind(*kinds) == [f for f in full if f.kind in kinds]
    monkeypatch.setattr(adapters, "seat_text", lambda *_: "")
    monkeypatch.setattr(adapters, "plan_return_choice", lambda home, shell, core: (shell, core))
    assert adapters._api_credit_return(home, view, "work") == ("claude", "opus", "back on the plan")
    assert view.read_letter_owners({}) == letter_owners(full, {})
    assert "s-p/two" in view.read_letter_owners({})
    assert fold(view) == fold(full)
    same_wishes(view.told_wishes(), wishes(list(full)))
    assert view.told_wishes()["w-work"].left["steps"] == ["publish"]



@pytest.mark.parametrize("kind", ["cue.shown", "guard.granted", "seat.model"])
@pytest.mark.parametrize("elsewhere", ["none", "lease", "released"])
def test_a_late_body_row_equals_replay_whatever_another_thread_did(tmp_path, kind, elsewhere):
    """2026-12-26: a late cue.shown or guard.granted forced a load, and so did a late seat.model
    whenever another thread's lease or release was the newer local append."""
    from brr.loom.runtime.owners import letter_owners
    from brr.loom.runtime.project import fold
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows() + [
        row(9, "lease", data={"thread": "else", "strand": "s-else", "gen": 1})])
    Checkpointer(home).step(force=True)
    view = load_shared(home)
    body = {"thread": "work", "strand": "s-work", "gen": 2}
    data = {"cue.shown": {"strand": "s-work", "gen": 2, "event": "Stop", "asks": ["left"]},
            "guard.granted": {**body, "class": "outward"},
            "seat.model": {**body, "model": "opus"}}[kind]
    late = [row(11, kind, by="strand:s-work", ident=f"{kind}:late-1", data=data),
            row(12, kind, by="strand:s-work", ident=f"{kind}:late-2", data=data)]
    local = [row(20, kind, by="strand:s-work", ident=f"{kind}:local", data=data),
             row(21, "letter", by="strand:s-work", ident="s-work/9", data={
                 "id": "s-work/9", "from": "s-work", "to": "thread:else", "gen": 2, "body": "hi"})]
    if elsewhere == "lease":
        local.append(row(22, "lease", data={"thread": "else", "strand": "s-next", "gen": 2}))
    elif elsewhere == "released":
        local.append(row(22, "released", data={"thread": "else", "strand": "s-else", "gen": 1}))
    write_rows(home, local, "local.jsonl")
    view.extend(local)
    view.read_letter_owners({})
    write_rows(home, late, "body.jsonl")

    assert view.advance(home), "a late row that changes no fold forced a load"
    full = LedgerReader().refresh(home)
    assert view.rows_of_kind(kind) == [f for f in full if f.kind == kind]
    assert view.rows_of_kind(kind, "lease") == [f for f in full if f.kind in (kind, "lease")]
    assert fold(view) == fold(full)
    assert view.read_letter_owners({}) == letter_owners(full, {})


@pytest.mark.parametrize("kind", ["cue.shown", "guard.granted", "seat.model"])
@pytest.mark.parametrize("local", ["lease", "released"])
def test_a_late_body_row_behind_the_end_of_its_own_lease_falls_back(tmp_path, kind, local):
    """The row counted when it was written; the state after the local append would refuse it."""
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    view = load_shared(home)
    # Another strand takes the thread, or the holder lets it go.
    data = ({"thread": "work", "strand": "s-taker", "gen": 3} if local == "lease"
            else {"thread": "work", "strand": "s-work", "gen": 2})
    newer = row(22, local, data=data)
    seen = row(23, "letter.read", data={"letter": "s-p/one", "strand": "s-work"})
    write_rows(home, [newer, seen], "local.jsonl")
    view.extend([newer, seen])
    late = row(21, kind, by="strand:s-work", ident=f"{kind}:late", data={
        "thread": "work", "strand": "s-work", "gen": 2})
    write_rows(home, [late], "body.jsonl")
    assert not view.advance(home)
    assert not view.has_id(late.id)


@pytest.mark.parametrize("local", ["letter.read", "released", "moved"])
def test_a_late_process_ended_equals_replay_even_past_its_strands_lease(tmp_path, local):
    """2026-12-26T23:45:06Z: one late process.ended forced a load, in a minute whose slowest tick
    was 13.5 s. The loom writes it, without a generation, often as the strand it names is ending."""
    from brr.loom.runtime.owners import letter_owners
    from brr.loom.runtime.project import fold
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    view = load_shared(home)
    data = {"pid": 7, "command": "sleep", "path": "tmp/x", "stopped": True,
            "strand": "s-work"}
    newer = [row(20, "process.ended", ident="ended:local", data=data)]
    if local == "letter.read":
        newer.append(row(22, local, data={"letter": "s-p/one", "strand": "s-work"}))
    elif local == "released":
        newer.append(row(22, local, data={"thread": "work", "strand": "s-work", "gen": 2}))
    else:
        newer.append(row(22, "lease", data={"thread": "else", "strand": "s-work", "gen": 3}))
    write_rows(home, newer, "local.jsonl")
    view.extend(newer)
    view.read_letter_owners({})
    write_rows(home, [row(12, "process.ended", ident="ended:late", data=data)], "reaper.jsonl")

    assert view.advance(home), "a late row that changes no fold forced a load"
    full = LedgerReader().refresh(home)
    kinds = ("process.ended", "lease")
    assert view.rows_of_kind("process.ended") == [f for f in full if f.kind == "process.ended"]
    assert view.rows_of_kind(*kinds) == [f for f in full if f.kind in kinds]
    assert fold(view) == fold(full)
    assert view.read_letter_owners({}) == letter_owners(full, {})


def test_late_generation_row_crossing_local_lease_falls_back(tmp_path):
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install="aaaa")
    write_rows(home, initial_rows())
    Checkpointer(home).step(force=True)
    view = load_shared(home)

    local = row(22, "lease", data={"thread": "work", "strand": "s-work", "gen": 3})
    write_rows(home, [local], "local.jsonl")
    view.append(local)
    late = row(21, "seat.model", data={
        "thread": "work", "strand": "s-work", "gen": 2, "model": "opus"})
    write_rows(home, [late], "body.jsonl")

    assert not view.advance(home)
    assert not view.has_id(late.id)
