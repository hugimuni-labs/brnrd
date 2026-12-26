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


def test_bodies_of_one_tick_share_a_whole_home_answer_until_a_fact_arrives():
    from brr.loom.runtime.tick_inputs import once_per_view, tick_inputs
    rows, n = _history()
    facts, main, asked = SharedFacts(RouterState.from_facts(rows)), {"work": {}}, []

    def ask(name="heads", on=main):
        return once_per_view(name, facts, lambda: asked.append(name) or len(asked), on)

    with tick_inputs():
        assert [ask(), ask(), ask()] == [1, 1, 1]
        assert ask("goals") == 2
        assert ask(on={"work": {}}) == 3          # another main is another answer
        facts.append(_fact(n, "note", re="x"))
        assert [ask(), ask()] == [4, 4]
    with tick_inputs():
        assert ask() == 5                          # nothing outlives its tick
    assert [ask(), ask()] == [6, 7]                # and outside one nothing is kept


def test_five_boundaries_read_the_goals_and_waits_once(monkeypatch):
    from brr.loom.runtime import board, idle, loom, wishes
    from brr.loom.runtime.tick_inputs import tick_inputs
    rows, _n = _history()
    facts, main, counts = SharedFacts(RouterState.from_facts(rows)), {}, {"goals": 0, "heads": 0}
    monkeypatch.setattr(idle, "active_goals", lambda home: [{"id": "growth", "now": "one step"}])

    def counted(name, real):
        def run(*args, **kwargs):
            counts[name] += 1
            return real(*args, **kwargs)
        return run
    monkeypatch.setattr(board, "goal_progress", counted("goals", board.goal_progress))
    monkeypatch.setattr(wishes, "waits_on", counted("heads", wishes.waits_on))
    home = type("Home", (), {"main_thread": lambda self: "inbox"})()
    found = {}
    with tick_inputs():
        said = [loom._goal_blocker(home, found, loom._heads(found, main, facts), "inbox", facts=facts)
                for _body in range(5)]
    assert said == ["goal growth · recorded now: one step"] * 5
    assert counts == {"goals": 1, "heads": 1}


def test_reply_context_names_the_thread_on_both_views_without_a_replay(monkeypatch):
    from brr.loom.runtime.port import letter_replies
    rows, n = _history()
    source = Fact(kind="source", id="source:1", by="loom:aaaa", hlc=(n, 0, "aaaa"), at="2026-12-26T05:20:00+00:00",
                  data={"channel": "channel:mine:1", "from": "person:a"})
    ours = _fact(n + 1, "letter", "s-aaaa-one", id=f"letter:{n + 1}", **{"from": "s-aaaa-one"},
                 to="channel:mine:1", body="done")
    theirs = Fact(kind="letter", id="ask", by="loom:aaaa", hlc=(n + 2, 0, "aaaa"), at="2026-12-26T05:40:00+00:00",
                  data={"id": "ask", "from": "person:a", "to": "thread:one", "cites": "source:1", "body": "and?"})
    rows += [source, ours]
    compact, full = SharedFacts(RouterState.from_facts(rows)), LedgerView(rows)
    letter_replies(compact), letter_replies(full)
    replays, real = [], project._fold
    monkeypatch.setattr(project, "_fold", lambda facts: replays.append(1) or real(facts))
    compact.append(theirs)
    full.append(theirs)
    assert letter_replies(compact)["ask"] == letter_replies(full)["ask"]
    assert " · one · " in letter_replies(compact)["ask"]
    assert replays == []


def test_a_core_refusal_is_read_again_only_after_a_kind_it_reads():
    from brr.loom.runtime import body_limits
    rows, n = _history()
    refused = _fact(n, "attempt.ended", "s-aaaa-one", thread="one", cause="failed", evidence={
        "core_limit": {"shell": "codex", "core": "sol", "until": 9e12}})
    for facts in (SharedFacts(RouterState.from_facts([*rows, refused])), LedgerView([*rows, refused])):
        assert body_limits.dry_core(facts, "codex", "sol")["refusal"] == refused.id
        kept = facts.cache[("core-limit", ("codex", "sol"))]
        facts.append(_fact(n + 1, "note", re="x"))
        assert body_limits.dry_core(facts, "codex", "sol")
        assert facts.cache[("core-limit", ("codex", "sol"))] is kept
        facts.append(Fact(
            kind="core.refilled", id=f"core.refilled:{refused.id}", by="loom:aaaa", hlc=(n + 2, 0, "aaaa"),
            at="2026-12-26T05:50:00+00:00", data={}))
        assert body_limits.dry_core(facts, "codex", "sol") is None
