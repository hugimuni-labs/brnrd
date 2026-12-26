"""Checkpoint and incremental hot views must equal independent replay."""
import random
from dataclasses import replace

from brr.daemon2.facts import Fact, union
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerView, LedgerReader
from brr.loom.runtime.loom import _uncached_wake_choice_full, _wake_selection_full
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.spend import _allocation, allocation
from brr.loom.runtime.threadviews import read, Checkpointer


def event(n, kind, **data):
    return Fact(kind=kind, by='loom:aaaa', id=f'event:{n}',
                hlc=(n, 0, 'aaaa'), at='2026-01-01T00:00:00+00:00', data=data)


def assert_oracle(view):
    rows = list(view)
    writers = sender_threads(view)
    for thread in ('work', 'other'):
        assert _wake_selection_full(view, thread) == _uncached_wake_choice_full(rows, thread)
        for parent in ('parent', 'other', 'absent'):
            for default in (0, 1000):
                assert allocation(view, thread, f'thread:{parent}', writers, default) == _allocation(
                    rows, thread, {parent, None}, writers, default)


def stream():
    rng = random.Random(3251)
    for n in range(1, 150):
        thread = rng.choice(['work', 'other'])
        kind = rng.choice(['lease', 'letter', 'body.moved', 'reincarnate', 'letter.disposed'])
        if kind == 'lease':
            yield event(n, kind, thread=thread, strand='s-' + thread, gen=rng.randrange(3))
        elif kind == 'letter':
            yield event(n, kind, to='thread:' + thread, **{'from': 's-other'},
                        budget=rng.choice([None, 0, 100, 2000]), budget_sets=rng.choice([True, False]))
        elif kind == 'body.moved':
            yield event(n, kind, thread=thread, to_shell='codex', to_core='', funding='plan')
        elif kind == 'reincarnate':
            yield event(n, kind, strand='s-' + thread, gen=rng.randrange(3),
                        body=rng.choice(['claude/sonnet', 'invalid/body/x', '']))
        else:
            yield event(n, kind, dispositions=[{'thread': thread, 'body': 'claude/opus',
                                              'continuation': rng.choice([True, False])}])


def test_every_tail_matches_both_replay_oracles():
    view = LedgerView()
    for fact in stream():
        view.append(fact)
        assert_oracle(view)


def test_checkpoint_roundtrip_tail_and_late_import(tmp_path):
    home = Home(tmp_path, install='aaaa')
    rows = list(stream())
    first = LedgerView(rows[:90])
    state = read(first)
    checkpoint = state.checkpoint(home)
    restored = LedgerView(union(rows[:90], [checkpoint]))
    assert read(restored).restored == 2
    assert_oracle(restored)
    for fact in rows[90:]:
        restored.append(fact)
        assert_oracle(restored)
    # Imported peer fact sorts before the checkpoint's prefix: restore is refused.
    older = event(0, 'letter', to='thread:work', **{'from': 's-other'}, budget=500)
    restored.append(older)
    assert read(restored).restored == 0
    assert_oracle(restored)


def test_checkpoint_invalidated_by_resolved_cause_and_duplicate_winner(tmp_path):
    home = Home(tmp_path, install='aaaa')
    first = event(10, 'lease', thread='work', strand='s-work', gen=1)
    later = event(20, 'body.moved', thread='work', to_shell='codex', to_core='')
    later = replace(later, after=('missing',))
    view = LedgerView(union([first, later]))
    checkpoint = read(view).checkpoint(home)
    cause = Fact(kind='letter', by='loom:aaaa', id='missing', hlc=(30, 0, 'peer'),
                 data={'to': 'thread:work', 'from': 's-other', 'budget': 50})
    repaired = LedgerView(union([first, later, checkpoint, cause]))
    assert read(repaired).restored == 0
    assert_oracle(repaired)
    winner = replace(first, hlc=(5, 0, 'peer'))
    repaired = LedgerView(union([first, later, checkpoint, winner]))
    assert read(repaired).restored == 0
    assert_oracle(repaired)


def test_marked_budget_sets_unmarked_adds_after_checkpoint(tmp_path):
    home = Home(tmp_path, install='aaaa')
    rows = [event(1, 'lease', thread='parent', strand='s-other', gen=1),
            event(2, 'letter', to='thread:work', **{'from': 's-other'}, budget=1000)]
    view = LedgerView(rows)
    checkpoint = read(view).checkpoint(home)
    rows += [checkpoint, event(3, 'letter', to='thread:work', **{'from': 's-other'}, budget=2000),
             event(4, 'letter', to='thread:work', **{'from': 's-other'}, budget=500, budget_sets=True),
             event(5, 'letter', to='thread:work', **{'from': 's-other'}, budget=100)]
    view = LedgerView(union(rows))
    assert allocation(view, 'work', 'thread:parent', sender_threads(view), 1) == 600
    assert_oracle(view)


def test_writer_publishes_compact_state_and_only_tail_is_applied(tmp_path):
    home = Home(tmp_path, install='aaaa')
    # Historical fixtures include the legacy minimal shape; read compatibility
    # is intentionally wider than today's new-fact admission schema.
    import json
    (home.facts_dir() / 'historical.jsonl').write_text(''.join(
        json.dumps(f.row()) + '\n' for f in list(stream())[:50]))
    publisher = Checkpointer(home)
    publisher.step(force=True)
    view = LedgerReader().refresh(home)
    state = read(view)
    # The side-store set is not in the fact stream: in-stream restore sees none.
    assert state.restored == 0
    assert_oracle(view)
    from brr.loom.runtime.checkpoint import load_checkpoint_set
    checkpoints = load_checkpoint_set(home)
    assert len(checkpoints) == 5
    assert view.by_kind['view.checkpoint'] == []
    by_view = {c['data']['view']: c['data'] for c in checkpoints}
    assert set(by_view) == {'thread-reads', 'wishes', 'projections', 'startup', 'router'}
    assert isinstance(by_view['thread-reads']['frontier'], list)
    assert set(by_view['thread-reads']['views']['thread-reads']['threads']) == {'work', 'other'}
    assert {'wishes_index', 'wishes_rows', 'wishes_state', 'wishes_small'} <= set(by_view['wishes'])
    assert 'projections_zlib' in by_view['projections']
    assert 'startup_zlib' in by_view['startup'] and 'router_zlib' in by_view['router']
    old_count = state.count
    view.append(event(500, 'letter', to='thread:work', **{'from': 's-other'}, budget=12))
    assert read(view).count == old_count + 1
    assert_oracle(view)


def test_checker_detects_and_repairs_valid_shape_wrong_state(tmp_path):
    import json
    from brr.loom.runtime.threadviews import check
    home = Home(tmp_path, install='aaaa')
    rows = list(stream())[:50]
    (home.facts_dir() / 'historical.jsonl').write_text(''.join(json.dumps(f.row()) + '\n' for f in rows))
    view = LedgerView(union(rows))
    checkpoint = read(view).checkpoint(home)
    checkpoint.data['views']['thread-reads']['threads']['work']['manual'] = [999, ['codex', '', ''], 'wake word']
    from brr.loom.runtime.ledger import append
    append(home, checkpoint)
    result = check(home)
    assert result['repaired'] and result['mismatched_threads'] == ['work']
    assert check(home)['mismatched_threads'] == []


def test_malformed_checkpoint_is_ignored_and_shared_read_is_thread_safe(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    home = Home(tmp_path, install='aaaa')
    view = LedgerView(list(stream()))
    checkpoint = read(view).checkpoint(home)
    checkpoint.data['views']['thread-reads']['threads']['work']['move'] = [1]
    restored = LedgerView(union(list(view), [checkpoint]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(lambda _: read(restored).wake('work'), range(20)))
    assert all(a == _uncached_wake_choice_full(list(view), 'work') for a in answers)
    assert read(restored).restored == 1  # the uncorrupted other thread may restore


def test_nightly_due_survives_restart_and_audit_publishes_next_due(tmp_path, monkeypatch):
    import json
    from brr.loom.runtime import threadviews
    home = Home(tmp_path, install='aaaa')
    (home.root / 'loom').mkdir(parents=True, exist_ok=True)
    (home.root / 'loom' / 'install-id').write_text('aaaa\n')
    (home.facts_dir() / 'historical.jsonl').write_text(''.join(
        json.dumps(f.row()) + '\n' for f in list(stream())[:50]))
    publisher = Checkpointer(home)
    publisher.step(force=True)
    due = publisher.next_check
    restarted = Checkpointer(home)
    restarted.step()
    assert restarted.next_check == due
    monkeypatch.setattr(threadviews.time, 'time', lambda: due + 1)
    restarted.audit()
    assert restarted.auditing.pid != __import__('os').getpid()
    assert restarted.auditing.wait(timeout=10) == 0
    restarted.audit()  # poll the child result; repairs use the spool
    assert restarted.next_check == due + 1 + 86400
    assert 'ledger-check:' in (home.root / 'loom/loom.log').read_text()
    again = Checkpointer(home)
    again.step()
    assert again.next_check == restarted.next_check


def test_checkpoint_frontier_covers_every_stream_and_stores_states_only(tmp_path):
    import json
    home = Home(tmp_path, install='aaaa')
    rows = [event(n + 1, 'lease', thread=f'work-{n}', strand=f's-{n}', gen=1) for n in range(5)]
    (home.facts_dir() / 'seed.jsonl').write_text(''.join(json.dumps(r.row()) + '\n' for r in rows))
    for n in range(3000):
        (home.facts_dir() / f'{n}.jsonl').touch()
    publisher = Checkpointer(home)
    publisher.step(force=True)
    from brr.loom.runtime.checkpoint import load_checkpoint_set
    assert not (home.facts_dir() / 'views.jsonl').exists()  # side store, not the fact log
    lines = load_checkpoint_set(home)
    assert len(lines) == 5
    for checkpoint in lines:
        data = checkpoint['data']
        assert len(data['frontier']) == 3002  # 3000 empty files + seed + empty views.jsonl entry
        assert {'counts', 'digests', 'max_order', 'missing'} <= set(data)
    threads = [c['data'] for c in lines if c['data']['view'] == 'thread-reads'][0]
    assert set(threads['views']['thread-reads']['threads']) == {f'work-{n}' for n in range(5)}
