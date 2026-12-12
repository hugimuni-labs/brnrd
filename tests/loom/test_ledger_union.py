"""Cold ledger ordering agrees with the least causal order, including tied clocks."""

import itertools
import random

import pytest

from brr.daemon2.facts import Fact, union


def row(ident, clock, after=()):
    return Fact(kind="note", by="loom:aaaa", id=ident, hlc=(clock, 0, "aaaa"), after=after)


@pytest.mark.parametrize("seed", range(12))
def test_union_keeps_the_least_causal_order_with_ties_and_missing_predecessors(seed):
    rng = random.Random(seed)
    ids = list("abcde")
    facts = [row(ident, rng.randrange(3), tuple(x for x in ids[:index] if rng.randrange(2)) + ("missing",))
             for index, ident in enumerate(ids)]
    by_id = {fact.id: fact for fact in facts}
    valid = [order for order in itertools.permutations(ids)
             if all(order.index(pred) < order.index(fact.id)
                    for fact in facts for pred in fact.after if pred in by_id)]
    expected = min(valid, key=lambda order: tuple((by_id[ident].hlc, ident) for ident in order))
    rng.shuffle(facts)
    assert tuple(fact.id for fact in union(facts)) == expected
    assert union(facts, reversed(facts)) == union(facts)


@pytest.mark.parametrize("facts", [
    [row("a", 0, ("a",))],
    [row("a", 0, ("b",)), row("b", 1, ("a",))],
])
def test_union_still_refuses_causal_cycles(facts):
    with pytest.raises(ValueError, match="causal fact cycle"):
        union(facts)


def test_union_keeps_cross_install_duplicate_selection_and_conflict_refusal():
    newer = row("a", 2)
    older = Fact(kind="note", by="loom:bbbb", id="a", hlc=(1, 0, "bbbb"))
    duplicates = []
    other = row("b", 3)
    assert union([newer, other], [older], duplicates=duplicates) == [older, other]
    assert duplicates == [newer]
    with pytest.raises(ValueError, match="conflicting fact id"):
        union([newer], [row("a", 3)])


def test_union_keeps_legacy_timestamp_order_and_id_tiebreak():
    rows = [Fact(kind="note", by="loom:aaaa", id=ident, at=stamp)
            for ident, stamp in [("b", "2026-12-12T00:00:00+00:00"),
                                 ("a", "2026-12-12T00:00:00+00:00"),
                                 ("c", "2026-12-11T23:59:59+00:00")]]
    assert [fact.id for fact in union(rows)] == ["c", "a", "b"]
