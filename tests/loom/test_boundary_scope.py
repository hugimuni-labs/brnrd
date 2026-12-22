"""A boundary keeps foreign receipt/run work, but mail and children remain live."""
from types import SimpleNamespace
import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, owners
from brr.loom.runtime.routerviews import RouterState, SharedFacts
from brr.loom.runtime.ledger import read_facts
from test_wishes import ledger  # noqa: F401


@pytest.mark.parametrize('kind,foreign,own', [
    ('shown', {'strand': 's-other', 'gen': 1, 'ids': []}, {'strand': 'OWN', 'gen': 1, 'ids': []}),
    ('run', {'thread': 'other'}, {'thread': 'work'}),
    ('run.ended', {'thread': 'other'}, {'thread': 'work'}),
])
def test_foreign_receipts_keep_but_own_inputs_redraw(ledger, monkeypatch, kind, foreign, own):
    home, room = ledger
    facts = SharedFacts(RouterState.from_facts(read_facts(home)))
    monkeypatch.setattr(loom, 'main_snapshot', lambda h: {'work': {}, 'child': {'opened-by': 'thread:work'}})
    monkeypatch.setattr(owners, 'mail_by_thread', lambda f, m: {})
    monkeypatch.setattr(loom, '_over_notice', lambda *a: None)
    calls = []
    class Text:
        def with_budget(self, **kw):
            return 'boundary'
    monkeypatch.setattr(loom, '_render_boundary', lambda *a, **k: (calls.append(True), Text())[1])
    loom._RENDERS.pop(room.name, None)
    context = SimpleNamespace(thread='work', fuel='', why='')
    def boundary():
        loom._boundary(home, facts, room.name, 1, context)
    boundary()
    facts.append(Fact(kind=kind, id='foreign:'+kind, by='loom:aaaa', data=foreign))
    boundary()
    assert len(calls) == 1
    own = {k: room.name if v == 'OWN' else v for k, v in own.items()}
    facts.append(Fact(kind=kind, id='own:'+kind, by='loom:aaaa', data=own))
    boundary()
    assert len(calls) == 2
    facts.append(Fact(kind='letter', id='mail', by='person:ada',
                      data={'from': 'person:ada', 'to': 'thread:work', 'body': 'next'}))
    boundary()
    assert len(calls) == 3
    facts.append(Fact(kind='run', id='child-run', by='loom:aaaa', data={'thread': 'child'}))
    boundary()
    assert len(calls) == 4
    facts.append(Fact(kind='run', id='unknown-run', by='loom:aaaa', data={}))
    boundary()
    assert len(calls) == 5


def test_foreign_shown_still_rechecks_passive_mail_debt(ledger, monkeypatch):
    home, room = ledger
    facts = SharedFacts(RouterState.from_facts(read_facts(home)))
    monkeypatch.setattr(loom, 'main_snapshot', lambda h: {'work': {}})
    mail = {'work': [Fact(kind='letter', id='passive', by='loom:aaaa', data={})]}
    monkeypatch.setattr(owners, 'mail_by_thread', lambda f, m: mail)
    before = loom._boundary_revision(home, facts, room.name, 'work')
    facts.append(Fact(kind='shown', id='receipt', by='loom:aaaa',
                      data={'strand': 's-other', 'ids': ['passive']}))
    mail.clear()
    assert loom._boundary_revision(home, facts, room.name, 'work') != before

