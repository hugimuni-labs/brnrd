"""Receipt changes reuse unanswered debt and visit only active axes."""
from brr.daemon2.facts import Fact
from brr.loom.runtime import owners
from brr.loom.runtime.routerviews import RouterState, SharedFacts


def test_receipt_does_not_rebuild_unanswered_projection(monkeypatch):
    row = Fact(kind='letter', id='ask', by='person:ada',
               data={'from': 'person:ada', 'to': 'thread:work', 'body': 'hello'})
    facts = SharedFacts(RouterState.from_facts([row]))
    calls, original = [], owners._unanswered_letters
    monkeypatch.setattr(owners, '_unanswered_letters', lambda f: (calls.append(True), original(f))[1])
    assert owners.unanswered_letters(facts) == {'ask': row}
    facts.append(Fact(kind='shown', id='seen', by='loom:aaaa', data={'strand': 's-other', 'ids': ['ask']}))
    assert owners.unanswered_letters(facts) == {'ask': row}
    assert len(calls) == 1
    facts.append(Fact(kind='note', id='hand-note', by='person:ada', data={'re': 'ask'}))
    assert owners.unanswered_letters(facts) == original(facts) == {}


def test_compact_axes_visit_active_letters_only(monkeypatch):
    rows = [Fact(kind='letter', id=f'ask:{i}', by='person:ada',
                 data={'from': 'person:ada', 'to': 'thread:work', 'body': 'hello'}) for i in range(100)]
    rows.append(Fact(kind='letter.disposed', id='disposed', by='loom:aaaa',
                     data={'dispositions': [{'id': f'ask:{i}', 'outcome': 'done'} for i in range(100)]}))
    facts = SharedFacts(RouterState.from_facts(rows))
    main = {'work': {'status': 'open'}}
    owners.letter_owners(facts, main)
    calls, original = [], owners._current_thread
    monkeypatch.setattr(owners, '_current_thread', lambda *a: (calls.append(True), original(*a))[1])
    actual = owners.thread_axes(facts, main)
    assert calls == []
    assert actual == owners.thread_axes(rows, main)
