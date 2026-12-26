"""Round-six blockers on #3261: each fails on 68a119526 and passes on the fix.

A1 checkpoint storage/size/retention; B1 compact health with an open disk
streak (the whole derived/dropped kind class); B2 reply context after a
checkpoint reload; C1 compact wishes per-thread rows after a restamp; A3 the
shared draining() probe.
"""
from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from dataclasses import replace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerReader, append, read_facts
from brr.loom.runtime.router import Router
from brr.loom.runtime.threadviews import Checkpointer


def _row(n, kind, by='loom:aaaa', ident=None, data=None, at=None):
    return Fact(kind=kind, by=by, id=ident or f'event:{n}', data=data or {},
                hlc=(n, 0, 'aaaa'),
                at=at or f'2026-01-01T00:{n // 60:02d}:{n % 60:02d}+00:00')


def _write(home, rows, filename='seed.jsonl'):
    path = home.facts_dir() / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        for fact in rows:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(',', ':')) + '\n')


# -- A1: one bounded side set replaces the fact-log append -----------------

def test_checkpoint_publish_is_one_bounded_side_set(tmp_path):
    home = Home(tmp_path, install='aaaa')
    rows = [_row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1})]
    rows += [_row(100 + i, 'wish', by='person:p', ident=f'w-{i:03d}',
                  data={'wish': f'w-{i:03d}', 'says': [], 'from': 'person',
                        'line': f'wish {i}', 'thread': 'work' if i % 2 else 'other'})
             for i in range(40)]
    _write(home, rows)
    publisher = Checkpointer(home)
    publisher.step(force=True)
    views = home.facts_dir() / 'views.jsonl'
    # 68a119526 appended the whole set into views.jsonl; here the fact log
    # receives no checkpoint row and the set lives beside it.
    assert not views.exists() or views.stat().st_size == 0
    side = [p for p in (home.root / 'ledger' / 'checkpoints').rglob('*') if p.is_file()]
    assert len(side) == 1, 'bytes kept are exactly one set'
    size_one = side[0].stat().st_size
    assert size_one > 0
    # A second forced step with no new facts writes nothing at all.
    stamp = (side[0].stat().st_size, side[0].stat().st_mtime_ns)
    publisher.step(force=True)
    assert (side[0].stat().st_size, side[0].stat().st_mtime_ns) == stamp
    assert [p for p in (home.root / 'ledger' / 'checkpoints').rglob('*') if p.is_file()] == side
    # New facts replace the one file atomically instead of growing a log.
    _write(home, [_row(200, 'note', by='loom:aaaa', ident='note:one',
                       data={'why': 'after'})], filename='tail.jsonl')
    publisher.step(force=True)
    side = [p for p in (home.root / 'ledger' / 'checkpoints').rglob('*') if p.is_file()]
    assert len(side) == 1
    assert side[0].stat().st_size > 0
    assert not views.exists() or views.stat().st_size == 0
    # The replaced set equals a fresh row-zero replay of the same ledger.
    other = Home(tmp_path / 'fresh', install='aaaa')
    _write(other, read_facts(home), filename='copy.jsonl')
    Checkpointer(other).step(force=True)
    from brr.loom.runtime.checkpoint import load_checkpoint_set
    a = {r['data']['view']: r['data']['counts'] for r in load_checkpoint_set(home)}
    b = {r['data']['view']: r['data']['counts'] for r in load_checkpoint_set(other)}
    assert a == b


# -- B1: compact state serves every kind, so an open disk streak renders ---

def test_compact_health_during_open_disk_streak_matches_full():
    from brr.loom.runtime import health
    from brr.loom.runtime.ledger import kind_facts
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.startupviews import StartupState

    rows = [
        Fact(kind='loom.degraded', by='loom:i1',
             id='loom.degraded:i1:disk:2026-12-20T10:00:00.000Z',
             at='2026-12-20T10:00:00+00:00',
             data={'install': 'i1', 'step': 'disk',
                   'error': 'DiskLow: 3 GB free: no new body', 'where': '',
                   'since': '2026-12-20T10:00:00.000Z'}),
        Fact(kind='room.reaped', by='loom:i1', id='room.reaped:1',
             at='2026-12-20T10:05:00+00:00', data={'path': 'rooms/s-x', 'bytes': 1024 ** 3}),
    ]
    shared = SharedFacts(RouterState().ingest(rows))
    shared.startup = StartupState().ingest(rows)
    assert health.body_line(shared, 'i1', now=1000.0) == health.body_line(rows, 'i1', now=1000.0)
    # The class: every derived/dropped kind is served, never a silent FullRead.
    kinds = ('room.reaped', 'loom.pruned', 'wake.sizes', 'guard.granted',
             'branch.published', 'molt', 'rest.why', 'draft', 'draft.read',
             'draft.sent', 'letter.presence', 'note', 'room.seeded',
             'place.touched', 'shown', 'wish', 'wish.read', 'wish.result',
             'wish.verdict', 'wish.left', 'wish.need', 'wish.top', 'wish.pick',
             'wish.goal', 'wish.judged', 'wish.reopened', 'wish.same',
             'ask.deferred', 'ask.presentation')
    for kind in kinds:
        assert shared.rows_of_kind(kind) == kind_facts(rows, kind), kind


# -- B2: reply context keeps earlier turn words across a reload ------------

def test_reply_context_after_checkpoint_reload_equals_full_ledger(tmp_path):
    from brr.loom.runtime.port import _letter_replies
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install='aaaa')

    def F(n, kind, by, fid, data, at):
        return Fact(kind=kind, by=by, id=fid, at=at, data=data, hlc=(n, 0, 'aaaa'))

    rows = [
        F(0, 'source', 'loom:aaaa', 'source:1', {'channel': 'channel:tg:1', 'native': 'n1'},
          '2026-12-20T10:00:00+00:00'),
        F(1, 'letter', 'loom:aaaa', 'L1', {'id': 'L1', 'to': 'thread:inbox', 'cites': 'source:1',
                                           'body': 'please ship the report today', 'from': 'p-arseni'},
          '2026-12-20T10:00:01+00:00'),
        F(2, 'note', 'loom:aaaa', 'note:1', {'re': 'L1', 'note': 'done'},
          '2026-12-20T10:01:00+00:00'),
        F(3, 'source', 'loom:aaaa', 'source:2', {'channel': 'channel:tg:1', 'native': 'n2'},
          '2026-12-20T11:00:00+00:00'),
        F(4, 'letter', 'loom:aaaa', 'L2', {'id': 'L2', 'to': 'thread:inbox', 'cites': 'source:2',
                                           'body': 'and one more thing', 'from': 'p-arseni'},
          '2026-12-20T11:00:01+00:00'),
    ]
    _write(home, rows[:3])
    Checkpointer(home).step(force=True)
    _write(home, rows[3:], filename='tail.jsonl')
    shared = load_shared(home)
    handled = next(f for f in shared.rows_of_kind('letter') if f.id == 'L1')
    assert handled.id in shared.router.stripped  # stripped at the checkpoint
    assert not dict.__contains__(handled.data, 'body')  # before any observation hydrates it
    full = list(LedgerReader().refresh(home))
    assert _letter_replies(shared) == _letter_replies(full)
    assert any('please ship the report today' in line
               for line in _letter_replies(shared).values())


# -- C1: a restamped wish lists under its new thread; counts follow --------

def test_compact_wishes_rows_and_counts_follow_a_thread_restamp(tmp_path):
    from brr.loom.runtime.checkpoint import load_wishes
    from brr.loom.runtime.wishes import wishes

    home = Home(tmp_path, install='aaaa')
    rows = [
        _row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        _row(2, 'lease', data={'thread': 'other', 'strand': 's-other', 'gen': 1}),
    ]
    for i in range(70):
        rows.append(_row(100 + i, 'wish', by='person:p', ident=f'w-{i:03d}', data={
            'wish': f'w-{i:03d}', 'says': [], 'from': 'person', 'line': f'wish {i}',
            'thread': 'work' if i % 2 else 'other'}))
    rows.append(_row(190, 'wish.verdict', by='person:p', ident='verdict:w-005',
                     data={'wish': 'w-005', 'as': 'accepted', 'evidence': 'word'}))
    _write(home, rows)
    Checkpointer(home).step(force=True)
    tail = [
        _row(400, 'wish', by='strand:s-work', ident='stamp:1', data={
            'wish': 'w-005', 'says': [], 'from': 'person', 'line': 'wish 5', 'thread': 'fresh'}),
        _row(401, 'wish', by='strand:s-work', ident='stamp:2', data={
            'wish': 'w-007', 'says': [], 'from': 'person', 'line': 'wish 7', 'thread': 'other'}),
    ]
    _write(home, tail, filename='tail.jsonl')
    view = load_wishes(home)
    oracle = wishes(list(LedgerReader().refresh(home)))
    for thread in ('fresh', 'other', 'work'):
        got = sorted(w.id for w in view.iter_rows(thread))
        want = sorted(w.id for w in oracle.values() if w.thread == thread)
        assert got == want, thread

    def accepted(thread):
        return sum(1 for w in oracle.values()
                   if w.verdict and w.verdict.get('as') == 'accepted' and w.thread == thread)

    for thread in ('fresh', 'other', 'work'):
        assert view.accepted_count(thread) == accepted(thread), thread
    assert view.accepted_count() == accepted(None)
    assert list(view) == list(oracle)


def test_progress_on_compact_wishes_reads_one_thread_and_equals_the_full_fold(tmp_path, monkeypatch):
    """A boundary computes progress per thread row; on the compact view each value
    access decodes a stored row, so walking values() decoded the whole home per
    thread (most of a live tick after #3261). It reads the thread's rows only."""
    from brr.loom.runtime import wishviews
    from brr.loom.runtime.checkpoint import load_wishes
    from brr.loom.runtime.wishes import progress, wishes

    home = Home(tmp_path, install='aaaa')
    threads = ('alpha', 'beta', 'gamma', 'delta')
    rows = [_row(1, 'lease', data={'thread': 'alpha', 'strand': 's-a', 'gen': 1})]
    for i in range(200):
        rows.append(_row(100 + i, 'wish', by='person:p', ident=f'w-{i:03d}', data={
            'wish': f'w-{i:03d}', 'says': [], 'from': 'person', 'line': f'wish {i}',
            'thread': threads[i % 4]}))
    rows.append(_row(400, 'wish.verdict', by='person:p', ident='verdict:w-004',
                     data={'wish': 'w-004', 'as': 'accepted', 'evidence': 'word'}))
    rows.append(_row(401, 'wish.verdict', by='person:p', ident='verdict:w-008',
                     data={'wish': 'w-008', 'as': 'dropped', 'evidence': 'word'}))
    _write(home, rows)
    Checkpointer(home).step(force=True)
    # A tail restamp moves a stored wish to another thread.
    _write(home, [_row(500, 'wish', by='strand:s-a', ident='stamp:1', data={
        'wish': 'w-012', 'says': [], 'from': 'person', 'line': 'wish 12', 'thread': 'beta'})],
        filename='tail.jsonl')
    view = load_wishes(home)
    assert view is not None and hasattr(view, 'iter_rows')
    oracle = wishes(list(LedgerReader().refresh(home)))

    for thread in (*threads, 'none'):
        assert progress(view, thread) == progress(oracle, thread), thread

    # A cold view: a view keeps each wish it has built, and the loop above built them all.
    view = load_wishes(home)
    decoded = []
    real = wishviews.wish_from_row
    monkeypatch.setattr(wishviews, 'wish_from_row', lambda row: decoded.append(row) or real(row))
    assert progress(view, 'gamma') == progress(oracle, 'gamma')
    assert 0 < len(decoded) < len(oracle) // 2, len(decoded)


# -- N1: a tail wish citing a letter older than the tail resumes the set ---

def test_wish_tail_citing_an_old_letter_resumes_the_checkpoint(tmp_path):
    from dataclasses import asdict

    from brr.loom.runtime.checkpoint import load_wishes
    from brr.loom.runtime.wishes import wishes

    home = Home(tmp_path, install='aaaa')
    rows = [
        _row(1, 'lease', data={'thread': 'work', 'strand': 's-work', 'gen': 1}),
        _row(2, 'letter', by='person:p-old', ident='p-old/one',
             data={'id': 'p-old/one', 'from': 'p-old', 'to': 'thread:work', 'body': 'old words'}),
    ]
    # Enough later letters push the cited one out of the bounded recent cache.
    for i in range(520):
        rows.append(_row(10 + i, 'letter', by='person:p', ident=f'p/recent-{i}',
                         data={'id': f'p/recent-{i}', 'from': 'p', 'to': 'thread:work',
                               'body': f'recent {i}'}))
    _write(home, rows)
    Checkpointer(home).step(force=True)
    tail = [
        _row(700, 'wish', by='person:p-late', ident='w-old-ref',
             data={'wish': 'w-old-ref', 'says': [{'letter': 'p-old/one'}], 'from': 'person',
                   'line': 'about the old letter', 'thread': 'work'}),
        _row(701, 'wish.verdict', by='person:p-late', ident='verdict:old-ref',
             data={'wish': 'w-old-ref', 'as': 'answered', 'ref': 'p-old/one'}),
        # A forward reference: the wish sorts before the letter it cites.
        _row(702, 'wish', by='person:p-late', ident='w-fwd',
             data={'wish': 'w-fwd', 'says': [{'letter': 'p-fwd/one'}], 'from': 'person',
                   'line': 'about a later letter', 'thread': 'work'}),
        _row(703, 'letter', by='person:p-fwd', ident='p-fwd/one',
             data={'id': 'p-fwd/one', 'from': 'p-fwd', 'to': 'thread:work', 'body': 'later letter'}),
    ]
    _write(home, tail, filename='tail.jsonl')
    view = load_wishes(home)
    assert view is not None and hasattr(view, 'iter_rows')
    oracle = wishes(list(LedgerReader().refresh(home)))
    assert set(view) == set(oracle)
    for wid in sorted(oracle):
        assert asdict(view[wid]) == asdict(oracle[wid]), wid


# -- N2: a stripped peer letter hydrates from the peer's fact folder -------

def test_stripped_letter_from_a_peer_install_hydrates(tmp_path):
    from brr.loom.runtime.routerviews import load_shared

    home = Home(tmp_path, install='aaaa')
    peer = home.root / 'ledger' / 'facts' / 'bbbb'
    peer.mkdir(parents=True, exist_ok=True)
    letter = Fact(kind='letter', by='loom:bbbb', id='p-peer/one', hlc=(2, 0, 'bbbb'),
                  at='2026-01-01T00:00:02+00:00',
                  data={'id': 'p-peer/one', 'from': 'p-peer', 'to': 'thread:work',
                        'body': 'peer words'})
    (peer / 'peer.jsonl').write_text(
        json.dumps(letter.row(), sort_keys=True, separators=(',', ':')) + '\n')
    local = Fact(kind='note', by='loom:aaaa', id='note:peer', hlc=(3, 0, 'aaaa'),
                 at='2026-01-01T00:00:03+00:00', data={'re': 'p-peer/one', 'note': 'done'})
    _write(home, [local])
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    row = next(f for f in shared.rows_of_kind('letter') if f.id == 'p-peer/one')
    assert row.id in shared.router.stripped
    assert not dict.__contains__(row.data, 'body')
    assert shared.body_of(row) == 'peer words'


# -- A3: the draining probe is shared, so it neither fools nor blocks start

def test_draining_shared_probe_neither_fools_nor_blocks_writer_start(tmp_path):
    from brr.loom.runtime import ledger_spool

    home = Home(tmp_path, install='aaaa')
    lane = ledger_spool._lane(home)
    fcntl.flock(lane, fcntl.LOCK_SH | fcntl.LOCK_NB)
    try:
        assert ledger_spool.draining(home) is False
        box = {}

        def start():
            try:
                box['writer'] = ledger_spool.Writer(home).start()
            except BaseException as exc:  # pragma: no cover - reported below
                box['error'] = exc

        thread = threading.Thread(target=start)
        thread.start()
        time.sleep(0.03)
        fcntl.flock(lane, fcntl.LOCK_UN)
    finally:
        os.close(lane)
    thread.join(30)
    assert 'error' not in box, box.get('error')
    assert 'writer' in box
    box['writer'].close()
    assert not ledger_spool.draining(home)


def test_writer_start_cleanup_covers_thread_start_failure(tmp_path, monkeypatch):
    from brr.loom.runtime import ledger_spool

    home = Home(tmp_path, install='aaaa')

    def fail(_):
        raise RuntimeError('thread start failed')

    monkeypatch.setattr(threading.Thread, 'start', fail)
    with pytest.raises(RuntimeError):
        ledger_spool.Writer(home).start()
    assert not ledger_spool.draining(home)
    assert not ledger_spool.active(home)


def test_machine_name_reversion_and_owner_failure_are_fixed(tmp_path, monkeypatch):
    """The two earlier probes, kept beside these: fail on 68a119526."""
    from brr.loom.runtime import ledger as ledger_mod
    from brr.loom.runtime import ledger_spool
    from test_router_state_tick import _home, _patches

    home = _home(tmp_path, 'names')
    _patches(monkeypatch, [])
    router = Router(home)
    facts = []
    for name in ('Alpha', 'Beta', 'Alpha'):
        router.config = replace(router.config, name=name)
        facts = router.begin_tick(facts)
    assert [f.data['name'] for f in ledger_mod.read_facts(home)
            if f.kind == 'machines.name'][-1] == 'Alpha'
    owner = Home(tmp_path, install='aaaa')
    writer = ledger_spool.Writer(owner)

    def fail(_):
        raise OSError('owner open failed')

    monkeypatch.setattr(ledger_spool, '_owner', fail)
    try:
        with pytest.raises(OSError):
            writer.start()
        assert not ledger_spool.draining(owner)
    finally:
        if writer.lane is not None:
            os.close(writer.lane)
