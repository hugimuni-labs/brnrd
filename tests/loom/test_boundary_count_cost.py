"""A new receipt must not rescan or sort the whole receipt/run history."""
import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, owners
from brr.loom.runtime.ledger import LedgerView, read_facts
from brr.loom.runtime.routerviews import RouterState, SharedFacts
from test_wishes import ledger  # noqa: F401


@pytest.mark.parametrize('compact', [False, True])
def test_new_receipt_visits_only_new_counts(ledger, monkeypatch, compact):
    home, room = ledger
    raw = read_facts(home) + [Fact(kind='shown', id=f'shown:{i}', by='loom:aaaa',
                                 data={'strand': 's-other', 'ids': []}) for i in range(1000)]
    facts = SharedFacts(RouterState.from_facts(raw)) if compact else LedgerView(raw)
    monkeypatch.setattr(loom, 'main_snapshot', lambda h: {'work': {}})
    monkeypatch.setattr(owners, 'mail_by_thread', lambda f, m: {})
    visited = []
    original = loom._boundary_local_counts
    def counted(rows):
        rows = list(rows)
        visited.extend(rows)
        return original(rows)
    monkeypatch.setattr(loom, '_boundary_local_counts', counted)
    before = loom._boundary_revision(home, facts, room.name, 'work')
    visited.clear()
    facts.append(Fact(kind='shown', id='own-new', by='loom:aaaa', data={'strand': room.name, 'ids': []}))
    after = loom._boundary_revision(home, facts, room.name, 'work')
    assert before != after
    assert [f.id for f in visited] == ['own-new']
    visited.clear()
    assert loom._boundary_revision(home, facts, room.name, 'work') == after
    assert visited == []


def test_counts_survive_late_insert_replacement_and_unknown_routes(monkeypatch):
    rows = {kind: [] for kind in ('shown', 'run', 'run.ended')}
    monkeypatch.setattr(loom, 'kind_facts', lambda facts, kind: rows[kind])
    reader = loom._BoundaryCounts()
    def fact(kind, ident, target=None):
        return Fact(kind=kind, id=ident, by='loom:aaaa',
                    data={} if target is None else {('strand' if kind == 'shown' else 'thread'): target})
    def check():
        assert reader.read(None) == loom._boundary_local_counts(
            [row for part in rows.values() for row in part])
    rows['shown'].extend([fact('shown', 'a', 's-a'), fact('shown', 'b', 's-b')])
    rows['run'].append(fact('run', 'r', 'work'))
    check()
    rows['shown'].insert(0, fact('shown', 'late', 's-a'))
    rows['run.ended'].append(fact('run.ended', 'unknown'))
    check()
    rows['shown'] = [fact('shown', 'replacement', 's-c')]
    check()
    rows['run'].clear()
    check()
    rows['shown'].append(fact('shown', 'malformed', []))
    check()
