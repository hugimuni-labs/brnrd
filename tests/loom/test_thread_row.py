"""Dashboard truth is a read of existing facts, separate from rest/scheduling rules."""
from brr.loom.runtime.threadrow import work_row
from brr.loom.runtime.wishes import Wish


def wish(**fields):
    return Wish(id='w-work', thread='work', **fields)


def test_ended_without_steps_park_or_result_names_nobody_even_if_the_engine_is_holding():
    w = wish()
    t = {'id': 'work', 'plan': {'done': 0, 'total': 1},
         'strands': [{'state': 'holding', 'body': 'claude/sonnet'}]}
    assert {k: v for k, v in work_row(t, {w.id: w}).items() if k in {'owner', 'line', 'plan'}} == {
        'owner': 'nobody', 'line': 'NOBODY holds the next move', 'plan': 'no steps recorded'}
    # A stale README plan cannot cover up the absence of the current left list.
    t['steps'] = [{'text': 'old step', 'receipt': None}]
    assert work_row(t, {w.id: w})['plan'] == 'no steps recorded'


def test_steps_count_steps_not_wishes():
    w = wish(lefts=[{'steps': ['wire it', 'test it']}])
    t = {'id': 'work', 'steps': [{'receipt': 'abc1234', 'wishes': [w.id]},
                              {'receipt': 'old', 'wishes': ['w-unrelated']}, {'receipt': None}],
         'strands': [{'state': 'working', 'body': 'codex/core'}]}
    assert {k: v for k, v in work_row(t, {w.id: w}).items() if k in {'owner', 'line', 'plan'}} == {
        'owner': 'resident', 'line': 'codex/core is working', 'plan': 'steps 1/3'}
    t.pop('steps')
    assert work_row(t, {w.id: w})['plan'] == 'steps 0/2'


def test_person_thread_and_date_are_named():
    w = wish()
    t = {'id': 'work', 'board': {'calls': [
        {'kind': 'ask', 'line': 'pick the grammar', 'waits': 'ada'}]}}
    assert work_row(t, {w.id: w})['line'] == 'waits on ada: pick the grammar'
    t.pop('board')
    other = Wish(id='w-other', thread='renderer')
    row = work_row(t, {w.id: w, other.id: other}, [(w, {'wait': {'on': 'wish:w-other'}})])
    assert (row['owner'], row['line']) == ('thread', 'waits on thread:renderer: w-other')
    row = work_row(t, {w.id: w}, [(w, {'wait': {'on': 'at:2026-12-14T07:00:00Z'}})])
    from datetime import datetime
    assert row['owner'] == 'date'
    assert row['line'] == 'waits on ' + datetime.fromisoformat('2026-12-14T07:00:00+00:00').astimezone().strftime('%H:%M %Z')


def test_a_result_alone_is_not_a_handoff_and_a_working_body_is_not_nobody():
    w = wish(results=[{'at': '2026-12-13T20:00:00Z', 'delivered': False}])
    assert work_row({'id': 'work'}, {w.id: w})['line'] == (
        'result not delivered')
    assert work_row({'id': 'work', 'strands': [{'state': 'working'}]}, {w.id: w})['owner'] == 'resident'


def test_settled_or_empty_threads_do_not_claim_an_unowned_move():
    w = wish()
    assert work_row({'id': 'work', 'status': 'settled'}, {w.id: w})['owner'] == 'none'
    assert work_row({'id': 'work'}, {})['line'] == 'quiet'


def test_a_wish_reassigned_to_another_thread_names_that_owner_on_its_opening_thread():
    w = Wish(id="w-work", thread="renderer")
    row = work_row({"id": "work", "opened_for": [{"wish": w.id}]}, {w.id: w})
    assert row["owner"] == "thread"
    assert row["line"] == "waits on thread:renderer (w-work)"


def test_explicit_auth_or_quota_block_is_not_replaced_by_nobody():
    w = wish()
    row = work_row({"id": "work", "blocked_on": "Claude login"}, {w.id: w})
    assert row["line"] == "waits on Claude login"


def test_a_wait_on_another_threads_ask_names_the_person_it_reaches():
    w = wish()
    ask = Wish(id="w-ask", thread="renderer", sender="resident", parent=w.id)
    row = work_row({"id": "work"}, {w.id: w, ask.id: ask},
                   [(w, {"wait": {"on": "wish:w-ask"}})], ask_waits={ask.id: "person:ada"})
    assert row["owner"] == "person"
    assert row["line"] == "waits on person:ada: w-ask"


def test_failed_and_owed_rows_never_go_quiet_or_hide_the_failure_behind_a_park():
    row = work_row({'id': 'work', 'strands': [{'state': 'failed'}], 'owed': 1,
                    'board': {'state': 'mine', 'why': 'restart'}}, {})
    assert row['owner'] == 'resident' and row['red'] and 'failed' in row['line']
    assert row['kind'] == 'mine'


def test_open_pr_results_and_reported_work_are_owned():
    w = wish(results=[{'at': '2026-12-13T20:00:00Z', 'delivered': False,
                      'ref': 'https://github.com/hugimuni-labs/brnrd/pull/3182'}])
    assert work_row({'id': 'work'}, {w.id: w})['owner'] == 'external'
    w.results = []
    row = work_row({'id': 'work', 'strands': [{'state': 'idle'}]}, {w.id: w}, reported=True)
    assert row['owner'] == 'resident' and 'report sent' in row['line']


def test_row_text_is_bounded_deduplicated_and_keeps_its_full_title():
    t = {'id': 'work', 'board': {'calls': [
        {'kind': 'ask', 'waits': 'operator', 'line': 'x' * 300},
        {'kind': 'ask', 'waits': 'operator', 'line': 'x' * 300},
        {'kind': 'ask', 'waits': 'operator', 'line': 'second'}]}}
    row = work_row(t, {})
    assert len(row['line']) <= 88 and row['line'].endswith('+1')
    assert 'operator' not in row['title'] and 'second' in row['title']
    w = wish()
    row = work_row({'id': 'work'}, {w.id: w}, [(w, {'wait': {'on': 'file:/Users/private/job/exit'}})] * 2)
    assert row['line'] == 'waits on file:exit' and '/Users/' not in row['title']


def test_ready_state_survives_work_projection():
    row = work_row({'id': 'work', 'board': {'ready': True, 'open': 1}}, {})
    assert row['line'] == 'waits for you: to settle' and row['kind'] == 'due'


def test_a_working_body_with_an_owed_letter_reaches_board_threads(tmp_path, monkeypatch):
    import json
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import board, loom
    from brr.loom.runtime.config import load_config
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import append, inject_letter, read_facts
    from _step import write_thread

    home = Home(tmp_path / 'home')
    write_thread(home.root, 'work', '# Work', 'answer-fast', wait='0')
    append(home, Fact(kind='router', by='loom:aaaa', data={'gen': 1}))
    append(home, Fact(kind='lease', by='loom:aaaa', data={
        'thread': 'work', 'strand': 's-aaaa-worker', 'gen': 1, 'install': 'aaaa',
        'router_gen': 1, 'shell': 'codex', 'core': 'gpt-6.1-sol', 'repos': []}))
    inject_letter(home.root, to='thread:work', body='Please finish the row')
    port = home.room('s-aaaa-worker') / 'port'
    port.mkdir(parents=True)
    (port / 'jack-state.json').write_text(json.dumps({'stop_blocks': 0}))
    monkeypatch.setattr(loom, 'body_alive', lambda room: True)
    snapshot, *_ = board.board_threads(home, read_facts(home), load_config(home.root))
    thread = next(t for t in snapshot['threads'] if t['id'] == 'work')
    assert thread['owed'] == 1
    assert thread['strands'][-1]['state'] == 'working'
    assert thread['work']['line'] == 'codex/gpt-6.1-sol is working'
    assert '1 reply owed' in thread['work']['title']


def test_wait_labels_and_holder_cleanup_preserve_a_wishs_words():
    w = wish()
    t = {'id': 'work', 'board': {'calls': [
        {'kind': 'ask', 'waits': 'operator', 'line': 'operator manual review'}]}}
    assert work_row(t, {})['line'] == 'waits on you: operator manual review'
    for condition, expected in [
        ('ci:hugimuni-labs/brnrd@' + 'a' * 40, 'CI on brnrd'),
        ('pr:hugimuni-labs/animations#5', 'PR animations#5'),
        ('letter:s-aaaa-other/one', 'a reply from design'),
    ]:
        row = work_row({'id': 'work'}, {w.id: w}, [(w, {'wait': {'on': condition}})],
                       letter_threads={'s-aaaa-other/one': 'design'})
        assert row['line'] == 'waits on ' + expected
    assert work_row({'id': 'work', 'strands': [{'state': 'failed'}],
                     'board': {'why': 'failed: restart'}}, {})['line'] == 'failed: restart'
    assert work_row({'id': 'work', 'board': {'state': 'mine', 'stall': True,
                     'why': 'no body, 4 open wishes'}}, {})['line'] == 'no body, 4 open wishes'


def test_parks_name_the_other_party_and_never_the_thread_itself(tmp_path):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import board
    from brr.loom.runtime.config import load_config
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import append, read_facts
    from _step import write_thread

    home = Home(tmp_path / 'home')
    for name in ('inbox', 'own-wish', 'sent', 'received', 'noted', 'design'):
        write_thread(home.root, name, '# ' + name, 'answer-fast', wait='0')
    append(home, Fact(kind='router', by='loom:aaaa', data={'gen': 1}))
    for thread in ('own-wish', 'sent', 'received', 'noted', 'design'):
        append(home, Fact(kind='lease', by='loom:aaaa', data={
            'thread': thread, 'strand': f's-aaaa-{thread}', 'gen': 1, 'install': 'aaaa',
            'router_gen': 1, 'shell': 'codex', 'core': 'gpt-6.1-sol', 'repos': []}))

    def letter(ident, sender, to):
        append(home, Fact(kind='letter', by=f'strand:{sender}', id=ident,
                          data={'id': ident, 'from': sender, 'to': to, 'body': 'x'}))

    letter('s-aaaa-sent/one', 's-aaaa-sent', 'thread:inbox')
    letter('s-aaaa-design/two', 's-aaaa-design', 'thread:received')
    letter('s-aaaa-design/three', 's-aaaa-design', 'thread:noted')
    append(home, Fact(kind='note', by='strand:s-aaaa-noted', id='s-aaaa-noted/held',
                      data={'gen': '1', 're': 's-aaaa-design/three', 'why': 'holding'}))

    def park(thread, on):
        wish_id = f'w-{thread}'
        append(home, Fact(kind='wish', by=f'strand:s-aaaa-{thread}', id=wish_id, data={
            'wish': wish_id, 'says': [], 'from': 'person', 'line': f'{thread} wish', 'thread': thread, 'parent': 'w-root'}))
        append(home, Fact(kind='wish.read', by=f'strand:s-aaaa-{thread}', id=f'wish.read:{thread}', data={
            'wish': wish_id, 'by': 'resident', 'reading': 'waiting: later',
            'wait': {'thread': thread, 'on': on}}))

    park('own-wish', 'wish:w-own-wish')
    park('sent', 'letter:s-aaaa-sent/one')
    park('received', 'letter:s-aaaa-design/two')
    park('noted', 'letter:s-aaaa-noted/held')

    snapshot, *_ = board.board_threads(home, read_facts(home), load_config(home.root))
    lines = {t['id']: t['work']['line'] for t in snapshot['threads']}
    assert lines['own-wish'] == 'waits on the resident: own-wish wish'
    assert lines['sent'] == 'waits on a reply from inbox'
    assert lines['received'] == 'waits on a reply from design'
    assert lines['noted'] == 'waits on a reply from design'


def test_rendered_rows_skip_unchanged_columns_and_keep_target_changes(monkeypatch):
    from brr.loom.runtime import threadrow
    from brr.loom.runtime.wishes import Wish
    own = Wish('w-own', thread='one', line='own')
    target = Wish('w-target', thread='two', line='target')
    found = {w.id: w for w in (own, target)}
    thread = {'id': 'one'}
    parks = [(own, {'wait': {'on': 'wish:w-target'}})]
    calls = []
    original = threadrow.work_row
    monkeypatch.setattr(threadrow, 'work_row', lambda *a, **k: (calls.append(True), original(*a, **k))[1])
    def render():
        renderer = getattr(threadrow, 'rendered_work_row',
                           lambda scope, t, f, own, *a, **k: threadrow.work_row(t, f, *a, **k))
        return renderer('test-reuse', thread, found, [own], parks, now=1000)
    assert render() == original(thread, found, parks, now=1000)
    calls.clear()
    assert render() == original(thread, found, parks, now=1000)
    assert calls == []
    found['unrelated'] = Wish('unrelated', thread='elsewhere')
    render()
    assert calls == []
    target.line = 'new target'
    assert render() == original(thread, found, parks, now=1000)
    assert calls == [True]
    # Returned dictionaries cannot contaminate the retained row.
    render()['line'] = 'corrupted'
    assert render() == original(thread, found, parks, now=1000)


def test_rendered_rows_keep_clock_deferral_boundary():
    from brr.loom.runtime.threadrow import rendered_work_row, work_row
    from brr.loom.runtime.wishes import Wish
    wish = Wish('w-defer', thread='work', deferred_until=1001)
    thread, found = {'id': 'work'}, {wish.id: wish}
    for now in (1000, 1001, 999):
        assert rendered_work_row('test-clock', thread, found, [wish], now=now) == work_row(thread, found, now=now)


def test_thread_marks_visit_wish_relation_once():
    from brr.loom.runtime.board import thread_marks
    from brr.loom.runtime.wishes import Wish
    class Counted(dict):
        calls = 0
        def values(self):
            self.calls += 1
            return super().values()
    found = Counted({str(i): Wish(str(i), thread=str(i), verdict={'as': 'accepted'}) for i in range(3)})
    assert thread_marks([{'id': str(i)} for i in range(3)], found, {}) == {
        str(i): {'ready': True} for i in range(3)}
    assert found.calls == 1


def test_board_letter_join_reused_and_live_typing_stays_fresh(monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import board
    from brr.loom.runtime.ledger import LedgerView
    row = Fact(kind='letter', id='letter:one', by='person:ada',
               data={'from': 'person:ada', 'to': 'thread:one', 'body': 'hello'})
    facts = LedgerView([row])
    calls, original = [], board._iso
    monkeypatch.setattr(board, '_iso', lambda value: (calls.append(True), original(value))[1])
    first = board.letters_of(facts)
    calls.clear()
    second = board.letters_of(facts, {'letter:one': 'codex'})
    assert calls == []
    assert second[0][0]['typed_by'] == 'codex'
    assert board.letters_of(facts) == first
    facts.append(Fact(kind='letter', id='letter:two', by='person:ada',
                      data={'from': 'person:ada', 'to': 'thread:two', 'body': 'new'}))
    assert len(board.letters_of(facts)[0]) == 2
