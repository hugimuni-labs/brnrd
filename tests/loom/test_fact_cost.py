"""One new fact must not walk the ledger's history again on the tick's compact view.

Since the checkpoint the tick runs on ``SharedFacts``, not ``LedgerView``. A reader that
knew only the latter's indexes fell through to a walk of every row, per live body, per fact.
"""
import pytest
from brr.daemon2.facts import Fact
from brr.loom.runtime import bodies, project, quiet, waits
from brr.loom.runtime.ledger import LedgerView, has_fact
from brr.loom.runtime.routerviews import RouterState, SharedFacts, _merge_parts, order_of

KINDS = ("body.started", "body.leaving", "body.exited", "attempt.ended", "shown", "body.parked")


def _fact(n, kind, strand="s-aaaa-one", gen=1, **data):
    by = f"strand:{strand}" if kind in ("letter", "note", "shown") else "loom:aaaa"
    return Fact(kind=kind, id=f"{kind}:{n}", by=by, hlc=(n, 0, "aaaa"),
                at=f"2026-12-26T05:{n // 60 % 60:02d}:{n % 60:02d}+00:00",
                data={"strand": strand, "gen": gen, **data})


def _history():
    rows, n = [Fact(kind="router", id="router:1", by="loom:aaaa", hlc=(1, 0, "aaaa"),
                    at="2026-12-26T05:00:01+00:00", data={"gen": 1, "install": "aaaa"})], 2
    for strand in ("s-aaaa-one", "s-aaaa-two", "s-aaaa-old"):
        thread = strand.rpartition("-")[2]
        rows.append(_fact(n, "lease", strand, thread=thread, router_gen=1, install="aaaa"))
        rows.append(_fact(n + 1, "body.started", strand, pid=n))
        rows.append(_fact(n + 2, "shown", strand, ids=[]))
        n += 3
    rows += [_fact(n, "body.exited", "s-aaaa-old", code=0), _fact(n + 1, "attempt.ended", "s-aaaa-old", cause="idle",
                                                                  thread="old", code=0)]
    return rows, n + 2


def _letter(n, sender, to):
    return _fact(n, "letter", sender, **{"id": f"letter:{n}", "from": sender, "to": f"thread:{to}", "body": "x"})


def _walks(facts):
    return facts.reads["iter"] + facts.reads["reversed"]


def test_a_body_reads_its_own_rows_when_another_body_writes():
    rows, n = _history()
    compact, full = SharedFacts(RouterState.from_facts(rows)), LedgerView(rows)

    def answers(facts):
        return [(bodies.state_of(facts, strand, 1, alive=alive),
                 [getattr(bodies.fact_for(facts, kind, strand, 1), "id", None) for kind in KINDS])
                for strand in ("s-aaaa-one", "s-aaaa-two", "s-aaaa-old", "s-aaaa-none") for alive in (False, True)]

    assert answers(compact) == answers(full)
    for fact in (_fact(n, "note", "s-aaaa-two", re="x"),
                 _fact(n + 1, "body.leaving", "s-aaaa-one", deadline=9),
                 _fact(n + 2, "body.exited", "s-aaaa-one", code=0)):
        compact.append(fact)
        full.append(fact)
        before = _walks(compact)
        assert answers(compact) == answers(full)
        assert _walks(compact) == before


def test_a_late_row_reaches_the_body_index():
    rows, n = _history()
    facts = SharedFacts(RouterState.from_facts(rows))
    facts.append(_fact(n + 5, "body.exited", "s-aaaa-one", code=0))
    assert bodies.state_of(facts, "s-aaaa-one", 1).name == "exited"
    facts.append(_fact(n, "body.stopped", "s-aaaa-one"))
    assert [f.kind for f in facts.body_rows("s-aaaa-one", 1)][-2:] == ["body.stopped", "body.exited"]
    assert bodies.state_of(facts, "s-aaaa-one", 1).stopped


@pytest.mark.parametrize("view", [lambda rows: SharedFacts(RouterState.from_facts(rows)), LedgerView])
def test_a_letter_does_not_replay_the_fold_for_the_rest_edges(view, monkeypatch):
    rows, n = _history()
    rows += [_letter(n, "s-aaaa-one", "two"), _letter(n + 1, "s-aaaa-two", "one")]
    facts = view(rows)
    assert quiet._edges(facts) == {("one", "two"): (0, f"letter:{n}"), ("two", "one"): (1, f"letter:{n + 1}")}
    replays = []
    real = project._fold
    monkeypatch.setattr(project, "_fold", lambda rows: replays.append(1) or real(rows))
    facts.append(_letter(n + 2, "s-aaaa-one", "two"))
    assert quiet._edges(facts)[("one", "two")] == (2, f"letter:{n + 2}")
    assert replays == []


def test_known_ids_come_from_the_index():
    rows, _n = _history()
    facts = SharedFacts(RouterState.from_facts(rows))
    before = _walks(facts)
    assert has_fact(facts)("router:1") and not has_fact(facts)("nope")
    assert waits.unresolved({}, facts) == []
    assert _walks(facts) == before
    assert has_fact(rows)("router:1")


def test_a_merge_of_kinds_sorts_only_what_was_added():
    keyed = []

    def key(fact):
        keyed.append(fact.id)
        return order_of(fact)

    letters, notes = [_letter(n, "s-aaaa-one", "two") for n in range(10, 60, 2)], [_fact(11, "note")]

    def check(kept, cost=None):
        keyed.clear()
        kept = _merge_parts(kept, [letters, notes], key)
        assert cost is None or len(keyed) <= cost
        assert kept[3] == sorted([*letters, *notes], key=order_of)
        return kept

    kept = check(None)
    held = kept[3]
    notes.append(_fact(70, "note"))
    kept = check(kept, cost=3)
    assert held is not kept[3] and len(held) == len(kept[3]) - 1
    assert check(kept, cost=0) is kept
    letters.insert(3, _letter(15, "s-aaaa-one", "two"))   # a late row inside a part
    kept = check(kept)
    notes.append(_fact(33, "note"))                       # new at its part's end, old among the others
    kept = check(kept)
    letters = letters[:4]                                 # a replaced, shorter part
    check(kept)
