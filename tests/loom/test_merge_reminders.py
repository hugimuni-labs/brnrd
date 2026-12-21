import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.conditions import signal_unread
from brr.loom.runtime.home import notice_id
from brr.loom.runtime.ledger import LedgerView
from brr.loom.runtime.project import fold
from brr.loom.runtime.waits import _leaf, subject


@pytest.mark.parametrize("view", [list, LedgerView])
def test_merge_reminders_survive_replay_with_their_own_proof(view, tmp_path):
    rows = []
    repo = "hugimuni-labs/brnrd"
    ref = f"https://github.com/{repo}/pull/3258"
    pr = f"pr:{repo}#3258"
    merged = f"{pr} merged at 2026-12-19T11:00:00Z: {ref}"

    def add(kind, data, *, by="strand:worker", ident=None):
        at = f"2026-12-19T12:00:{len(rows):02d}+00:00"
        fact = Fact(kind=kind, id=ident or f"fact-{len(rows)}", by=by, at=at, data=data,
                    hlc=(len(rows) + 1, 0, "test"))
        rows.append(fact)
        return fact

    def park(wish, on=pr):
        return add("wish.read", {"wish": wish, "reading": f"waiting: {on}", "wait": {"on": on}})

    def deliver(wish, verified=True):
        data = {"wish": wish, "kind": "pr", "ref": ref, "line": "Fuel bar", "delivered": True}
        if verified:
            data["verified"] = f"{repo}#3258 merged at 7996575c"
        add("wish.result", data)

    def notice(read, outcome=merged):
        wish = read.data["wish"]
        ident = notice_id("wait", subject(SimpleNamespace(id=wish), {"at": read.at, "writer": read.by}))
        add("letter", {"id": ident, "to": "thread:inbox", "from": "loom",
                       "body": f"wait on {wish} resolved: {outcome}. Parked as: waiting"},
            by="loom:test", ident=ident)
        return ident

    for wish in ("fuel", "watch", "partial", "unchecked"):
        add("wish", {"wish": wish, "from": "person", "line": wish, "thread": "inbox"})
    fuel = park("fuel")
    duplicate = park("fuel")
    watch = park("watch", f"any({pr}, pr:{repo}#3259)")
    partial = park("partial")
    unchecked = park("unchecked")
    wrong_sha = park("fuel")
    legacy = park("fuel")
    add("wish.need", {"wish": "partial", "n": 1, "state": "open", "words": "Also check mobile"})
    deliver("fuel")
    deliver("partial")
    deliver("unchecked", verified=False)
    newer = park("fuel")

    resolved = _leaf(pr, None, {"wait": {"on": pr}}, [], {},
                     {pr: {"state": "merged", "merge_commit": "7996575c" + "0" * 32}},
                     datetime(2026, 12, 21, tzinfo=timezone.utc))
    assert resolved == (f"{pr} merged (7996575c)", True)
    retired = {notice(fuel, resolved[0]), notice(duplicate, resolved[0])}
    visible = {
        notice(watch, f"{pr} came first: {merged}"),
        notice(partial, resolved[0]), notice(unchecked, resolved[0]), notice(wrong_sha, f"{pr} merged (12345678)"),
        notice(newer, resolved[0]), notice(legacy),
    }

    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps([fact.row() for fact in rows]))
    restarted = view(Fact.from_row(row) for row in json.loads(ledger.read_text()))
    now = datetime(2026, 12, 21, tzinfo=timezone.utc)
    for replay in (view(rows), restarted):
        state = fold(replay)
        assert retired <= state.handled
        assert {item.key for item in signal_unread(replay, state, now)} == visible
        assert {fact.id for fact in state.accepted if fact.kind == "letter"} == visible | retired


def _retired_reminder_rows():
    wish = "fuel"
    pr = "pr:hugimuni-labs/brnrd#3258"
    ref = "https://github.com/hugimuni-labs/brnrd/pull/3258"
    rows = []

    def add(kind, data, *, ident=None, by="strand:worker"):
        n = len(rows)
        fact = Fact(kind=kind, id=ident or f"fact-{n}", by=by, data=data,
                    at=f"2026-12-19T12:00:{n:02d}+00:00", hlc=(n + 1, 0, "test"))
        rows.append(fact)
        return fact

    add("wish", {"wish": wish, "from": "person", "line": "Fuel bar", "thread": "inbox"})
    park = add("wish.read", {"wish": wish, "reading": "waiting", "wait": {"on": pr}})
    reminder = notice_id("wait", subject(SimpleNamespace(id=wish), {"at": park.at, "writer": park.by}))
    add("letter", {"id": reminder, "to": "thread:inbox", "from": "loom",
                   "body": f"wait on {wish} resolved: {pr} merged (7996575c). Parked as: waiting"},
        by="loom:test", ident=reminder)
    add("wish.result", {"wish": wish, "kind": "pr", "ref": ref, "line": "Fuel bar",
                        "delivered": True, "verified": "hugimuni-labs/brnrd#3258 merged at 7996575c"})
    return rows, reminder, add


def _checkpointed_facts(tmp_path, rows):
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.routerviews import load_shared
    from brr.loom.runtime.threadviews import Checkpointer

    home = Home(tmp_path, install="aaaa")
    (home.facts_dir() / "seed.jsonl").write_text(
        "".join(json.dumps(fact.row()) + "\n" for fact in rows))
    Checkpointer(home).step(force=True)
    return load_shared(home)


@pytest.mark.parametrize("compact", [False, True], ids=["ledger-view", "checkpointed"])
def test_retired_merge_reminder_copies_the_fold_once_per_revision(tmp_path, monkeypatch, compact):
    import dataclasses

    from brr.loom.runtime.project import Fold, _explicit_fold

    rows, reminder, add = _retired_reminder_rows()
    facts = _checkpointed_facts(tmp_path, rows) if compact else LedgerView(rows)

    replacements = []
    replace = dataclasses.replace

    def counted(obj, **changes):
        if isinstance(obj, Fold):
            replacements.append(obj)
        return replace(obj, **changes)

    monkeypatch.setattr(dataclasses, "replace", counted)

    def verify():
        explicit = _explicit_fold(facts)
        assert reminder in explicit.merge_reminders
        assert reminder not in explicit.handled
        expected = replace(explicit, handled=explicit.handled | {reminder})
        lookups = [fold(facts) for _ in range(12)]
        assert all(vars(state) == vars(expected) for state in lookups)
        assert len(replacements) == 1
        assert all(state is lookups[0] for state in lookups)
        assert reminder not in explicit.handled
        replacements.clear()
        return lookups[0]

    before = verify()
    facts.append(add("note", {"body": "another revision"}))
    assert verify() is not before


def test_owner_read_cannot_cache_a_partial_fold(tmp_path):
    from dataclasses import replace

    from brr.loom.runtime.project import _explicit_fold

    rows, reminder, add = _retired_reminder_rows()
    add("letter.disposed", {"dispositions": [
        {"id": "different-letter", "thread": "work", "continuation": "codex/gpt", "outcome": "done"},
    ]}, by="loom:aaaa")
    strand = "s-aaaa-worker"
    add("lease", {"strand": strand, "thread": "work", "gen": 1}, by="loom:aaaa")
    body = add("body.started", {"strand": strand, "thread": "work", "gen": 1}, by=f"strand:{strand}")
    facts = _checkpointed_facts(tmp_path, rows)
    explicit = _explicit_fold(facts)
    assert explicit.continuations == {"work": "codex/gpt"}
    assert explicit.bodies == {strand: body}
    expected = replace(explicit, handled=explicit.handled | {reminder})

    facts.read_letter_owners({})
    actual = fold(facts)

    assert actual.continuations == expected.continuations
    assert actual.bodies == expected.bodies
    assert vars(actual) == vars(expected)
