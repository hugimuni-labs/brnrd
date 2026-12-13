"""Dashboard truth is a read of existing facts, separate from rest/scheduling rules."""
from brr.loom.runtime.threadrow import work_row
from brr.loom.runtime.wishes import Wish


def wish(**fields):
    return Wish(id='w-work', thread='work', **fields)


def test_ended_without_steps_park_or_result_names_nobody_even_if_the_engine_is_holding():
    w = wish()
    t = {'id': 'work', 'plan': {'done': 0, 'total': 1},
         'strands': [{'state': 'holding', 'body': 'claude/sonnet'}]}
    assert work_row(t, {w.id: w}) == {
        'owner': 'nobody', 'line': 'NOBODY holds the next move', 'plan': 'no steps recorded'}
    # A stale README plan cannot cover up the absence of the current left list.
    t['steps'] = [{'text': 'old step', 'receipt': None}]
    assert work_row(t, {w.id: w})['plan'] == 'no steps recorded'


def test_steps_count_steps_not_wishes():
    w = wish(lefts=[{'steps': ['wire it', 'test it']}])
    t = {'id': 'work', 'steps': [{'receipt': 'abc1234', 'wishes': [w.id]},
                              {'receipt': 'old', 'wishes': ['w-unrelated']}, {'receipt': None}],
         'strands': [{'state': 'working', 'body': 'codex/core'}]}
    assert work_row(t, {w.id: w}) == {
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
    assert (row['owner'], row['line']) == ('thread', 'waits on thread:renderer (wish:w-other)')
    row = work_row(t, {w.id: w}, [(w, {'wait': {'on': 'at:2026-12-14T07:00:00Z'}})])
    assert (row['owner'], row['line']) == ('date', 'waits on 2026-12-14T07:00:00Z')


def test_a_result_alone_is_not_a_handoff_and_a_working_body_is_not_nobody():
    w = wish(results=[{'at': '2026-12-13T20:00:00Z', 'delivered': False}])
    assert work_row({'id': 'work'}, {w.id: w})['line'] == (
        'NOBODY holds the next move · result recorded, no handoff')
    assert work_row({'id': 'work', 'strands': [{'state': 'working'}]}, {w.id: w})['owner'] == 'resident'


def test_settled_or_empty_threads_do_not_claim_an_unowned_move():
    w = wish()
    assert work_row({'id': 'work', 'status': 'settled'}, {w.id: w})['owner'] == 'none'
    assert work_row({'id': 'work'}, {})['line'] == 'quiet'


def test_a_wish_reassigned_to_another_thread_names_that_owner_on_its_opening_thread():
    w = Wish(id="w-work", thread="renderer")
    row = work_row({"id": "work", "opened_for": [{"wish": w.id}]}, {w.id: w})
    assert row["owner"] == "thread"
    assert row["line"] == "waits on thread:renderer (wish:w-work)"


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
    assert row["line"] == "waits on person:ada (wish:w-ask)"
