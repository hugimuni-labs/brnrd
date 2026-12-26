"""The compact router checkpoint view: fold parity, resume, tail and fallbacks."""
from __future__ import annotations

import json
import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.checkpoint import Fallback, load_router_state, replay, resume_replay
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerView, kind_facts, read_facts
from brr.loom.runtime.project import fold
from brr.loom.runtime.routerviews import FullRead, RouterState, load_shared
from brr.loom.runtime.threadviews import Checkpointer

FOLD_FIELDS = ("holder", "handled", "shown", "channel_replies", "writers",
               "activity", "boundary", "bodies", "ends", "routes", "origin_parents",
               "continuations", "merge_reminders")


def at(n):
    return f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}+00:00"


def row(n, kind, by="loom:aaaa", ident=None, data=None, install="aaaa"):
    return Fact(kind=kind, by=by, id=ident or f"event:{n}", data=data or {},
                hlc=(n, 0, install), at=at(n))


def rich_rows():
    """A small ledger exercising every router/fold rule once."""
    rows = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "lease", data={"thread": "other", "strand": "s-aaaa-2", "gen": 1, "router_gen": 1}),
        # A stale lease (older router gen) is ignored by the fold.
        row(4, "lease", data={"thread": "work", "strand": "s-stale-9", "gen": 1, "router_gen": 0}),
        row(5, "letter", by="person:p-ann", ident="p-ann/1", data={
            "id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "do the work",
            "budget": 500, "at": at(5)}),
        row(6, "letter", by="loom:aaaa", ident="src-1", data={
            "id": "src-1", "to": "channel:telegram/1", "from": "p-ann", "cites": "source:tg-1",
            "body": "from chat", "budget": 200}),
        row(7, "source", by="loom:aaaa", ident="src:tg-1", data={
            "channel": "channel:telegram/1", "message": "tg-1"}),
        row(8, "shown", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "ids": ["p-ann/1", "loom/notice-x"]}),
        row(9, "note", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "re": "p-ann/1", "triage": "silent try"}),
        row(10, "lease", data={"thread": "work", "strand": "s-aaaa-3", "gen": 2, "router_gen": 1}),
        row(11, "released", data={"thread": "work", "strand": "s-aaaa-3", "gen": 2}),
        row(12, "lease", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3, "router_gen": 1}),
        row(13, "body.started", by="strand:s-aaaa-4", data={
            "strand": "s-aaaa-4", "gen": 3, "pid": 7, "shell": "fake", "core": "echo"}),
        row(14, "letter", by="strand:s-aaaa-4", ident="s-aaaa-4/2", data={
            "id": "s-aaaa-4/2", "to": "channel:telegram/1", "from": "s-aaaa-4",
            "re": "src-1", "body": "an answer", "gen": 3}),
        row(15, "speech.part", by="loom:aaaa", data={
            "key": "s-aaaa-4/2", "channel": "channel:telegram/1", "receipt": {"message_id": 9}}),
        row(16, "speech", by="loom:aaaa", data={
            "key": "s-aaaa-4/2", "state": "sent", "channel": "channel:telegram/1"}),
        row(17, "attempt.ended", by="strand:s-aaaa-2", data={
            "strand": "s-aaaa-2", "gen": 1, "thread": "other", "cause": "failed",
            "dispositions": [{"id": "s-aaaa-2/in", "outcome": "done", "reason": "bounced"}]}),
        row(18, "letter", by="person:p-bob", ident="s-aaaa-2/in", data={
            "id": "s-aaaa-2/in", "to": "thread:other", "from": "p-bob", "body": "hello other"}),
        row(19, "letter", by="person:p-bob", ident="p-bob/2", data={
            "id": "p-bob/2", "to": "thread:work", "from": "p-bob", "body": "move me",
            "re": "p-bob/1"}),
        row(20, "letter.routed", by="strand:s-aaaa-4", data={
            "strand": "s-aaaa-4", "gen": 3, "letter": "p-bob/2", "to": "thread:other"}),
        row(21, "letter", by="strand:s-aaaa-4", ident="n-1", data={
            "id": "n-1", "to": "thread:work", "from": "s-aaaa-4", "re": "p-ann/1", "gen": 3,
            "body": "done"}),
        row(22, "released", data={"thread": "other", "strand": "s-aaaa-2", "gen": 1}),
        row(23, "letter", by="loom:aaaa", ident="loom/notice-x", data={
            "id": "loom/notice-x", "from": "loom", "to": "thread:work", "notice": True,
            "body": "a notice"}),
        row(24, "letter", by="loom:aaaa", ident="loom/notice-y", data={
            "id": "loom/notice-y", "from": "loom", "to": "thread:work", "notice": True,
            "stands": "loom/notice-x", "body": "paired notice"}),
        row(25, "letter.disposed", by="loom:aaaa", data={"dispositions": [{
            "id": "loom/notice-x", "outcome": "done", "successor": {
                "id": "loom/follow-x", "from": "loom", "to": "thread:work",
                "notice": True, "body": "a successor notice"}}]}),
        row(26, "port.drained", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "thread": "work"}),
        row(27, "attention", by="loom:aaaa", data={"letter": "p-bob/2", "why": "needs a look"}),
        row(28, "letter.due", by="loom:aaaa", data={"letter": "p-bob/2"}),
        row(29, "reincarnate", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "body": "claude/opus", "body_reason": "tired",
            "why": "carry on"}),
        row(30, "body.parked", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "until": 1234, "window": "5h", "left_pct": 0}),
        row(31, "machine.ignored", by="loom:aaaa", data={"install": "aaaa"}),
        row(32, "machines.pin", by="loom:aaaa", data={
            "thread": "deck", "install": "bbbb", "from": "aaaa"}),
        row(33, "thread.closed", by="loom:aaaa", data={
            "thread": "old", "status": "settled", "why": "done", "commit": "abc"}),
        row(34, "wish", by="person:p-ann", ident="w-work", data={
            "wish": "w-work", "says": [{"letter": "p-ann/1"}], "from": "person",
            "line": "do the thing", "thread": "work"}),
        row(35, "router", data={"install": "aaaa", "gen": 2}),
        # A pinned lease counts at any gen.
        row(36, "lease", data={"thread": "deck", "strand": "s-bbbb-9", "gen": 1,
                               "router_gen": 1, "pin": "bbbb", "install": "bbbb"}),
        # A channel letter answered by its holder strand.
        row(37, "letter", by="loom:aaaa", ident="src-2", data={
            "id": "src-2", "to": "channel:telegram/1", "from": "p-ann", "cites": "source:tg-1",
            "body": "second chat letter", "budget": 300}),
        row(38, "letter", by="strand:s-aaaa-4", ident="s-aaaa-4/3", data={
            "id": "s-aaaa-4/3", "to": "thread:channel", "from": "s-aaaa-4",
            "re": "src-2", "body": "reply", "gen": 3}),
        row(39, "note", by="person:p-ann", data={"re": "src-2", "note": "person note"}),
        row(40, "speech", by="loom:aaaa", data={
            "key": "src-2", "state": "sent", "channel": "channel:telegram/1"}),
    ]
    return rows


def fields(state: RouterState) -> dict:
    folded = state.fold_state()
    return {name: getattr(folded, name) for name in FOLD_FIELDS}


def oracle_fields(rows) -> dict:
    folded = fold(LedgerView(list(rows)))
    return {name: getattr(folded, name) for name in FOLD_FIELDS}


def oracle_accepted(rows):
    # The full Reducer's accepted list, unfiltered: filtering it through the
    # compact view's own kept kinds hid dropped accepted rows (shown, note,
    # wish.*) from parity.
    return [(f.id, f.kind, f.row()["data"])
            for f in fold(LedgerView(list(rows))).accepted]


def test_router_state_matches_full_fold_and_accepted_prefix():
    rows = rich_rows()
    state = RouterState.from_facts(rows)
    assert fields(state) == oracle_fields(rows)
    assert [(f.id, f.kind, f.row()["data"]) for f in state.accepted_list] == oracle_accepted(rows)
    view = LedgerView(rows)
    for kind in ("lease", "released", "letter", "attempt.ended", "speech",
                 "letter.disposed", "body.started", "machines.pin", "router"):
        assert [f.id for f in state.rows_of_kind(kind)] == [f.id for f in kind_facts(view, kind)], kind
    with pytest.raises(FullRead):
        state.rows_of_kind("shown")
    with pytest.raises(FullRead):
        state.rows_of_kind("wish")


def test_router_state_incremental_ingest_equals_one_shot():
    rows = rich_rows()
    one = RouterState.from_facts(rows)
    many = RouterState()
    for chunk in (rows[:5], rows[5:17], rows[17:29], rows[29:]):
        many.ingest(chunk)
    assert fields(many) == fields(one)
    assert [f.id for f in many.accepted_list] == [f.id for f in one.accepted_list]


def test_router_state_serialization_roundtrip_and_stripped_bodies():
    rows = rich_rows()
    state = RouterState.from_facts(rows)
    data = state.to_data()
    again = RouterState.from_data(data, count=state.count, digest=state.digest_text())
    assert again.to_data() == data
    assert fields(again) == fields(state)
    # The plain letter "hello other" was shown/answered? Its body stays until
    # it is handled; p-ann/1 was shown and answered by a strand note (handled).
    handled = state.handled
    assert "p-ann/1" in handled
    body_of = {f.id: f.data.get("body") for f in again.raw_by_kind["letter"]}
    assert body_of["p-ann/1"] is None
    assert body_of["p-bob/2"] == "move me"
    stripped = [f for f in again.raw_by_kind["letter"] if f.id == "p-ann/1"][0]
    kept = [f for f in again.raw_by_kind["letter"] if f.id == "p-bob/2"][0]
    assert not again.letter_body_ok(stripped)
    assert again.letter_body_ok(kept)


def test_checkpoint_resume_tail_and_late_fact(tmp_path):
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    loaded = load_router_state(home)
    assert loaded is not None
    assert fields(loaded) == oracle_fields(rows)
    rep = replay(home)
    assert fields(rep.router) == fields(loaded)
    resumed = resume_replay(home, known_ids={f.id for f in read_facts(home)})
    assert fields(resumed.router) == fields(loaded)

    # A tail fact after the checkpoint is folded by the loader and matches the
    # full ledger fold; it also changes routing state (releases the work thread).
    tail = row(50, "released", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3})
    with (home.facts_dir() / "seed.jsonl").open("a") as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(",", ":")) + "\n")
    all_rows = rows + [tail]
    loaded = load_router_state(home)
    assert fields(loaded) == oracle_fields(all_rows)
    assert "work" not in loaded.holder
    assert fields(resume_replay(home).router) == oracle_fields(all_rows)

    # A late peer fact older than the checkpoint frontier invalidates it.
    late = row(3, "lease", ident="event:late", install="bbbb", data={
        "thread": "work", "strand": "s-bbbb-3", "gen": 1, "router_gen": 1})
    peer = home.facts_dir().parent / "bbbb" / "peer.jsonl"
    peer.parent.mkdir(parents=True, exist_ok=True)
    peer.write_text(json.dumps(late.row(), sort_keys=True, separators=(",", ":")) + "\n")
    with pytest.raises(Fallback):
        load_router_state(home)
    assert fields(replay(home).router) == oracle_fields(all_rows + [late])


def test_resumed_writer_advances_router_state_with_tail(tmp_path):
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    tail = row(60, "letter", by="strand:s-aaaa-4", ident="s-aaaa-4/4", data={
        "id": "s-aaaa-4/4", "to": "thread:other", "from": "s-aaaa-4",
        "body": "another", "gen": 3})
    with (home.facts_dir() / "seed.jsonl").open("a") as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(",", ":")) + "\n")
    writer = Checkpointer(home, known_ids={f.id for f in read_facts(home)})
    assert writer.resume()
    writer.step(force=True)
    loaded = load_router_state(home)
    assert fields(loaded) == oracle_fields(rows + [tail])
    assert any(f.id == "s-aaaa-4/4" for f in loaded.rows_of_kind("letter"))


def test_load_shared_uses_one_checkpoint_tail_scan_and_refuses_mismatch(tmp_path, monkeypatch):
    from brr.loom.runtime import checkpoint as cp
    from brr.loom.runtime.routerviews import load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    calls = []
    real = cp._tail_scan

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(cp, "_tail_scan", counted)
    shared = load_shared(home)
    assert len(calls) == 1, "load_shared must read one checkpoint set and one tail scan"
    assert fields(shared.router) == oracle_fields(rows)
    assert shared.frontier is not None and shared.max_order is not None
    # A checkpoint row of one view carrying a different frontier is refused.
    path = cp.checkpoint_file(home)
    header, payload = cp._parse_checkpoint_set(path.read_bytes())
    for obj in header["rows"]:
        if obj["data"].get("view") == "projections":
            obj["id"] = "tamper:projections"
            frontier = [list(e) for e in header["shared"]["frontier"]]
            if frontier:
                frontier[0][1] = int(frontier[0][1]) + 1
            obj["data"]["frontier"] = frontier
    path.write_bytes(cp.CKPT_MAGIC + json.dumps(
        header, sort_keys=True, separators=(",", ":")).encode() + b"\n" + bytes(payload))
    with pytest.raises(Fallback):
        load_shared(home)


def test_stripped_letter_body_is_restored_lazily_and_missing_body_fails_closed(tmp_path):
    from brr.loom.runtime.routerviews import BodyMissing, SharedFacts, load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    letter = next(f for f in shared.rows_of_kind("letter") if f.id == "p-ann/1")
    assert letter.id in shared.router.stripped and not dict.__contains__(letter.data, "body"), \
        "a settled letter's body is omitted at checkpoint"
    assert shared.body_of(letter) == "do the work", "historical text is restored lazily from the ledger"
    assert letter.id not in shared.router.stripped and letter.data["body"] == "do the work"
    assert shared.router.letter_body_ok(letter)
    # No home to read the row from: fails closed with BodyMissing, never empty text.
    state = RouterState.from_facts(rows)
    again = RouterState.from_data(state.to_data(), count=state.count, digest=state.digest_text())
    fact = next(f for f in again.raw_by_kind["letter"] if f.id == "p-ann/1")
    assert not again.letter_body_ok(fact)
    with pytest.raises(BodyMissing):
        SharedFacts(again, home=None).body_of(fact)
    # A home whose ledger lacks the row also fails closed.
    empty = RouterState.from_data(state.to_data(), count=state.count, digest=state.digest_text())
    fact2 = next(f for f in empty.raw_by_kind["letter"] if f.id == "p-ann/1")
    with pytest.raises(BodyMissing):
        SharedFacts(empty, home=Home(tmp_path / "empty", install="aaaa")).hydrate(fact2)


def test_shared_advance_folds_tail_and_refuses_late_fact(tmp_path):
    from brr.loom.runtime.routerviews import CompactReader, SharedFacts, load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    reader = CompactReader(shared)
    tail = row(50, "released", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3})
    with (home.facts_dir() / "seed.jsonl").open("a") as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(",", ":")) + "\n")
    current = reader.refresh(home)
    assert current is shared and "work" not in shared.fold_state().holder
    assert shared.advances >= 1 and shared.fallback_scans == 0
    # A late fact (clock before the checkpoint high-water) cannot be appended in
    # order: refresh falls back to the full ledger for that check and still sees it.
    late = row(2, "lease", ident="event:late2", install="bbbb", data={
        "thread": "work", "strand": "s-bbbb-4", "gen": 4, "router_gen": 1})
    with (home.facts_dir() / "seed.jsonl").open("a") as handle:
        handle.write(json.dumps(late.row(), sort_keys=True, separators=(",", ":")) + "\n")
    current = reader.refresh(home)
    assert not isinstance(current, SharedFacts)
    assert shared.fallback_scans == 1
    assert any(f.id == "event:late2" for f in current), "the fallback read sees the late fact"


def test_serialization_trims_bulk_fields_and_serves_extra_kinds():
    from brr.loom.runtime.routerviews import SharedFacts
    rows = [
        row(1, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-2", "gen": 2}),
        row(3, "reincarnate", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "carry": "old carry text"}),
        row(4, "reincarnate", by="strand:s-aaaa-2", data={
            "strand": "s-aaaa-2", "gen": 2, "carry": "newest carry text"}),
        row(5, "shown", by="strand:s-aaaa-2", data={
            "strand": "s-aaaa-2", "gen": 2, "ids": ["p-ann/1"],
            "wait": {"thread": "work", "event": "wake", "boundary_at": 5.0,
                     "previous_gap": None, "letters": []}}),
        row(6, "note", by="person:p-ann", data={"re": "p-ann/1", "why": "kept"}),
        row(7, "attempt.ended", by="loom:aaaa", data={
            "thread": "work", "strand": "s-aaaa-1", "gen": 1, "cause": "failed",
            "ids": ["p-ann/0"], "evidence": {"tail": "old body tail",
                                             "self_revision": "old-rev", "fuel": ""}}),
        row(8, "wish", by="person:p-ann", ident="w-work", data={
            "wish": "w-work", "says": [{"letter": "p-ann/1"}], "from": "person",
            "line": "do", "thread": "work"}),
        row(9, "loom.started", by="loom:aaaa", data={
            "install": "aaaa", "commit": "abc12345", "loaded": ["brnrd#1"], "pid": 1}),
        row(10, "attempt.ended", by="loom:aaaa", data={
            "thread": "work", "strand": "s-aaaa-2", "gen": 2, "cause": "failed",
            "ids": ["p-ann/1"], "evidence": {"tail": "private body tail",
                                             "self_revision": "rev", "fuel": ""}}),
    ]
    state = RouterState.from_facts(rows)
    data = state.to_data()
    again = RouterState.from_data(data, count=state.count, digest=state.digest_text())
    assert again.to_data() == data
    ended = {f.data["gen"]: f.data for f in again.raw_by_kind["attempt.ended"]}
    assert "ids" not in ended[1] and "tail" not in ended[1]["evidence"]
    assert ended[1]["evidence"]["self_revision"] == "old-rev"
    # The newest attempt per thread stays whole: it is the fold's ``ends`` fact.
    assert ended[2]["ids"] == ["p-ann/1"]
    assert ended[2]["evidence"]["tail"] == "private body tail"
    molts = {f.data["gen"]: f.data for f in again.raw_by_kind["reincarnate"]}
    assert "carry" not in molts[1] and molts[2]["carry"] == "newest carry text"
    shown = again.extra_by_kind["shown"][0]
    # reply_times reads shown.wait; the compact state keeps it with the row.
    assert shown.data["wait"]["thread"] == "work" and shown.data["ids"] == ["p-ann/1"]
    assert again.extra_by_kind["loom.started"][0].data == {"install": "aaaa", "commit": "abc12345"}
    shared = SharedFacts(again)
    assert [f.id for f in shared.rows_of_kind("shown")] == [shown.id]
    assert [f.id for f in shared.rows_of_kind("note")] == [f.id for f in rows if f.kind == "note"]
    assert [f.id for f in shared.rows_of_kind("wish")] == ["w-work"]
    # Full rows iteration order includes the extra kinds by canonical clock.
    assert [f.kind for f in shared if f.kind in ("shown", "note", "wish")] == \
        ["shown", "note", "wish"]


def test_fold_shared_facts_reuses_incremental_state_without_replaying_reducer(monkeypatch):
    from brr.loom.runtime import project as project_mod
    from brr.loom.runtime.routerviews import SharedFacts

    rows = rich_rows()
    state = RouterState.from_facts(rows)
    shared = SharedFacts(state)
    view = LedgerView(list(rows))
    applied = []
    original = project_mod.Reducer.apply

    def counted(self, batch):
        batch = list(batch)
        applied.append(len(batch))
        return original(self, batch)

    monkeypatch.setattr(project_mod.Reducer, "apply", counted)
    fold(shared)
    fold(view)
    extra = row(90, "released", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3})
    shared.append(extra)
    view.append(extra)
    applied.clear()
    compact = fold(shared)
    compact_applied = sum(applied)
    applied.clear()
    oracle = fold(view)
    oracle_applied = sum(applied)
    assert compact_applied == 0, "fold(SharedFacts) replayed the Reducer instead of fold_state"
    assert oracle_applied == 1
    assert {name: getattr(compact, name) for name in FOLD_FIELDS} == \
        {name: getattr(oracle, name) for name in FOLD_FIELDS}


def test_resumed_checkpointer_folds_tail_facts_its_writer_index_already_holds(tmp_path):
    home = Home(tmp_path, install="aaaa")
    rows = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "lease", data={"thread": "other", "strand": "s-aaaa-2", "gen": 1, "router_gen": 1}),
    ]
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n"
                            for f in rows))
    Checkpointer(home).step(force=True)
    # A tail fact at resume leaves the resumed set unpublished, so the forced
    # step below publishes whatever the advance folded.
    tail = row(4, "attention", data={"letter": "p-ann/tail"})
    with path.open("a") as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(",", ":")) + "\n")
    index = {}  # writer index keys, refreshed by _append_batch_locked on every append
    writer = Checkpointer(home, known_ids=index)
    assert writer.resume()
    for fact in (
        row(10, "released", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1}),
        row(11, "released", data={"thread": "other", "strand": "s-aaaa-2", "gen": 1}),
    ):
        with path.open("a") as handle:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
        index[fact.id] = b"digest"
    writer.step(force=True)
    all_rows = read_facts(home)
    full = fold(LedgerView(all_rows))
    loaded = load_router_state(home)
    shared = load_shared(home)
    assert full.holder == {}
    assert loaded.fold_state().holder == full.holder
    assert shared.fold_state().holder == full.holder
    assert fields(loaded) == oracle_fields(all_rows)
    assert fields(shared.router) == oracle_fields(all_rows)


def test_compact_fold_matches_reducer_on_reopened_letter_continuations_and_reminders(tmp_path):
    rows = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "letter", by="person:p-ann", ident="p-ann/1", data={
            "id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "do the work"}),
        row(4, "shown", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "ids": ["p-ann/1"]}),
        row(5, "attempt.ended", by="loom:aaaa", data={
            "thread": "work", "dispositions": [{
                "id": "p-ann/1", "outcome": "done",
                "reason": "failure message owed to author", "reopen_on_lease": True}]}),
        row(6, "reincarnate", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "continuation": "codex/gpt"}),
        row(7, "letter", by="loom:aaaa", ident="loom/wait-abc", data={
            "id": "loom/wait-abc", "from": "loom", "to": "thread:work", "notice": True,
            "body": "wait on w-x resolved: pr:o/r#1. Parked as: ci:o/r@abc"}),
        row(8, "lease", data={"thread": "work", "strand": "s-aaaa-2", "gen": 2, "router_gen": 1}),
    ]
    full = fold(LedgerView(list(rows)))
    state = RouterState.from_facts(rows)
    folded = state.fold_state()
    assert fields(state) == oracle_fields(rows)
    assert full.handled == folded.handled == set()
    assert folded.continuations == full.continuations == {"work": "codex/gpt"}
    assert folded.merge_reminders == full.merge_reminders == {"loom/wait-abc"}
    assert [(f.id, f.kind, f.row()["data"]) for f in state.accepted_list] == \
        [(f.id, f.kind, f.row()["data"]) for f in full.accepted]

    # A letter.disposed continuation sets the same field by its thread.
    second = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "letter.disposed", by="loom:aaaa", data={"dispositions": [{
            "id": "p-ann/x", "outcome": "retry", "thread": "work",
            "continuation": "claude/opus"}]}),
    ]
    assert fold(LedgerView(list(second))).continuations == {"work": "claude/opus"}
    assert RouterState.from_facts(second).fold_state().continuations == {"work": "claude/opus"}
    assert fields(RouterState.from_facts(second)) == oracle_fields(second)

    # Checkpoint + load through the callers: the re-opened failed letter keeps
    # its body and the fold fields match the full Reducer.
    home = Home(tmp_path, install="aaaa")
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n"
                            for f in rows))
    Checkpointer(home).step(force=True)
    loaded = load_router_state(home)
    shared = load_shared(home)
    assert fields(loaded) == oracle_fields(rows)
    assert fields(shared.router) == oracle_fields(rows)
    assert loaded.fold_state().handled == set()
    reowed = next(f for f in loaded.raw_by_kind["letter"] if f.id == "p-ann/1")
    assert reowed.data.get("body") == "do the work"
    assert loaded.letter_body_ok(reowed)


def test_stripped_body_hydrates_on_plain_data_get_through_port_letter_lines(tmp_path):
    from brr.loom.runtime import port
    rows = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "letter", by="person:p-ann", ident="p-ann/1", data={
            "id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "do the work"}),
        row(4, "shown", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "ids": ["p-ann/1"]}),
        row(5, "note", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "re": "p-ann/1", "triage": "done"}),
    ]
    home = Home(tmp_path, install="aaaa")
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n"
                            for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    letter = next(f for f in shared.rows_of_kind("letter") if f.id == "p-ann/1")
    assert letter.id in shared.router.stripped
    lines = port._letter_lines(letter, "-", False)
    assert "do the work" in lines[0], lines
    assert port._letter_body(shared, letter) == "do the work"


def test_stripped_letter_data_hydrates_for_dict_json_and_equality_on_fresh_views(tmp_path):
    """A stripped letter's data is one dict to every access, not only get/[]:
    dict(), JSON round-trip, equality and the other observable dict operations
    all hydrate first, each on its own fresh load_shared view. Fails on
    5b55533a8, where _LazyBody answered get/[] only."""
    import copy
    import pickle
    rows = [
        row(1, "router", data={"install": "aaaa", "gen": 1}),
        row(2, "lease", data={"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
        row(3, "letter", by="person:p-ann", ident="p-ann/1", data={
            "id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "do the work"}),
        row(4, "shown", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "ids": ["p-ann/1"]}),
        row(5, "note", by="strand:s-aaaa-1", data={
            "strand": "s-aaaa-1", "gen": 1, "re": "p-ann/1", "triage": "done"}),
    ]
    full = {"id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "do the work"}
    home = Home(tmp_path, install="aaaa")
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n"
                            for f in rows))
    Checkpointer(home).step(force=True)

    def fresh():
        shared = load_shared(home)
        letter = next(f for f in shared.rows_of_kind("letter") if f.id == "p-ann/1")
        assert letter.id in shared.router.stripped
        assert isinstance(letter.data, dict)
        return letter.data

    data = fresh()
    assert bool(data) is True and dict.__len__(data) > 0, "a wrapped stripped dict keeps its other keys"
    assert not dict.__contains__(data, "body"), "truthiness is answered without restoring"
    assert dict(fresh())["body"] == "do the work"
    assert json.loads(json.dumps(fresh()))["body"] == "do the work"
    assert fresh() == full
    assert full == fresh()
    checks = {
        "contains": lambda d: "body" in d and "body" in d.keys(),
        "iter": lambda d: "body" in list(d) and dict(d.items())["body"] == "do the work",
        "values": lambda d: "do the work" in list(d.values()),
        "len": lambda d: len(d) == len(full),
        "reversed": lambda d: set(reversed(d)) == set(full) and "body" in list(reversed(d)),
        "copy": lambda d: d.copy() == full,
        "copy module": lambda d: copy.copy(d)["body"] == "do the work",
        "pickle": lambda d: pickle.loads(pickle.dumps(d))["body"] == "do the work",
        "or": lambda d: (d | {"x": 1})["body"] == "do the work"
                        and ({"x": 1} | d)["body"] == "do the work",
        "repr": lambda d: "'body'" in repr(d) and "do the work" in repr(d),
        "reduce": lambda d: d.__reduce__()[1][0]["body"] == "do the work",
        "setdefault": lambda d: d.setdefault("body", "new") == "do the work",
        "pop": lambda d: d.pop("body") == "do the work" and "body" not in d,
    }
    for label, operation in checks.items():
        assert operation(fresh()), label


def test_wake_render_over_stripped_letters_it_does_not_show_restores_none(tmp_path):
    """A wake render over stripped letters whose bodies it does not show leaves
    them stripped: truthiness on fact.data answers from the keys a stripped
    letter always keeps, without restoring. Fails on 0bbfd4e55, where
    since_gone's `f.data or {}` hydrated every stripped letter after the cut."""
    from unittest.mock import patch
    from brr.loom.runtime import converge, loom
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.selfrepo import init_self
    from test_wake import commit, write_thread

    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root / "self", "work", "Wake work")
    commit(root / "self", "threads")
    (root / "loom").mkdir(parents=True, exist_ok=True)
    (root / "loom/install-id").write_text("aaaa\n")
    home = Home(root)
    rows = [
        Fact(kind="router", by="loom:aaaa", id="router:1", data={"install": "aaaa", "gen": 1}),
        Fact(kind="lease", by="loom:aaaa", id="lease:work:1", data={
            "thread": "work", "strand": "s-aaaa-test", "gen": 1, "router_gen": 1}),
        Fact(kind="shown", by="strand:s-aaaa-test", id="shown:work:1", data={
            "strand": "s-aaaa-test", "gen": 1, "ids": ["p-ann/1"]}),
        Fact(kind="letter", by="person:p-ann", id="p-ann/1", data={
            "id": "p-ann/1", "to": "thread:work", "from": "p-ann", "body": "hidden first turn"}),
        Fact(kind="note", by="strand:s-aaaa-test", id="note:1", data={
            "strand": "s-aaaa-test", "gen": 1, "re": "p-ann/1", "triage": "done"}),
        Fact(kind="source", by="loom:aaaa", id="source:2", data={
            "channel": "channel:tg:2", "native": "n2"}),
        Fact(kind="letter", by="person:p-ann", id="p-ann/2", data={
            "id": "p-ann/2", "to": "thread:work", "from": "p-ann", "cites": "source:2",
            "body": "visible letter"}),
    ]
    lines = []
    for index, fact in enumerate(rows, 1):
        row = fact.row()
        row["at"] = f"2026-01-01T00:{index:02d}:00+00:00"
        row["hlc"] = [index, 0, "aaaa"]
        lines.append(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    assert "p-ann/1" in shared.router.stripped
    letters = loom.letters_for(shared, main_snapshot(home), "work")
    with patch.object(converge, "converge", return_value=[]), \
         patch.object(loom, "_record_sizes"), patch.object(loom, "_log"):
        room = loom._prepare(home, "s-merge-gate", "work", 1, letters,
                             loom.sender_threads(shared), shared, "hand", repos=[])
    wake = (room / "port" / "wake.md").read_text()
    assert "visible letter" in wake
    assert "hidden first turn" not in wake
    assert "p-ann/1" in shared.router.stripped
    hidden = next(f for f in shared.rows_of_kind("letter") if f.id == "p-ann/1")
    assert not dict.__contains__(hidden.data, "body")


def test_lazy_body_waits_for_in_flight_restore_before_reading_body():
    """Thread 2's body access waits on the lock while thread 1 is inside
    restore; completion (_restore None) and reentrancy (_busy) are held apart,
    so the fast path never returns on a half-restored dict. Fails on 1af640353,
    where _restore was cleared before restore() ran and the fast path skipped
    the lock, letting thread 2 read None."""
    import threading
    from brr.loom.runtime.routerviews import _LazyBody
    lock = threading.RLock()
    entered, release, started, done = (threading.Event() for _ in range(4))
    holder = {}

    def restore(target):
        entered.set()
        assert release.wait(30)
        target["body"] = "BODY"

    data = _LazyBody({"id": "x"}, restore, lock)
    holder["data"] = data
    first = threading.Thread(target=lambda: data.get("body"), daemon=True)
    first.start()
    try:
        assert entered.wait(30)
        second = threading.Thread(target=lambda: (
            started.set(), holder.__setitem__("value", data.get("body")), done.set()),
            daemon=True)
        second.start()
        assert started.wait(30)
        assert not done.wait(0.2), "thread 2 read body while restore was in flight"
        release.set()
        first.join(30)
        second.join(30)
        assert not second.is_alive()
        assert holder["value"] == "BODY"
    finally:
        release.set()


def test_attach_lazy_bodies_walks_accepted_list_once_for_many_stripped_letters():
    """Wrapping N stripped letters walks accepted_list once, not once per
    letter. Fails on 5486632c8, where _attach_lazy_bodies rebuilt
    router.accepted_list inside the loop: four stripped letters walked the
    accepted list four times (165 s for 19845 letters over 140037 accepted
    rows on a copy of the live ledger)."""
    from brr.loom.runtime.routerviews import SharedFacts, _LazyBody

    walks = []

    class CountingList(list):
        def __iter__(self):
            walks.append(1)
            return list.__iter__(self)

    class Router(RouterState):
        @property
        def accepted_list(self):
            return self._accepted

        @accepted_list.setter
        def accepted_list(self, value):
            # 5486632c8 assigned a fresh plain list inside its loop; wrapping
            # every assigned value keeps each per-letter walk counted.
            self._accepted = CountingList(value)

    router = Router()
    letters = [Fact(kind="letter", by="strand:s", id=f"letter:{i}",
                    data={"id": f"letter:{i}", "to": "thread:x"},
                    at="2026-12-21T00:00:00+00:00") for i in range(4)]
    others = [Fact(kind="said", by="strand:s", id=f"said:{i}", data={"n": i},
                   at="2026-12-21T00:00:00+00:00") for i in range(6)]
    rows = [*others, *letters]
    router.raw = list(rows)
    router.raw_pos = {fact.id: i for i, fact in enumerate(rows)}
    router.raw_by_id = {fact.id: fact for fact in rows}
    router.raw_by_kind = {"letter": letters, "said": others}
    router.stripped.update(fact.id for fact in letters)
    router.accepted_list = list(rows)

    SharedFacts(router, home=object())

    assert len(walks) <= 1, (
        f"accepted_list walked {len(walks)} times for {len(letters)} stripped letters")
    wrapped = {fact.id: router.raw_by_id[fact.id] for fact in letters}
    for ident, fact in wrapped.items():
        assert isinstance(fact.data, _LazyBody)
        assert router.raw[router.raw_pos[ident]] is fact
    assert [fact.id for fact in router.accepted_list] == [fact.id for fact in rows]
    for index, fact in enumerate(rows):
        assert router.accepted_list[index] is wrapped.get(fact.id, fact)


def test_shared_owners_updates_from_tail_and_main_without_rebuilding():
    from brr.loom.runtime.owners import _letter_owners, letter_owners
    from brr.loom.runtime.routerviews import RouterState, SharedFacts

    shared = SharedFacts(RouterState())
    main = {"inbox": {"status": "open"}}
    original = letter_owners(shared, main)
    shared.append(Fact(kind="letter", by="person:p-test", id="p-test/one",
                       data={"id": "p-test/one", "from": "p-test", "to": "thread:inbox"}))
    assert letter_owners(shared, main) is original
    assert original == _letter_owners(shared, main)
    main["inbox"]["status"] = "settled"
    assert letter_owners(shared, main) == _letter_owners(shared, main)
    shared.append(Fact(kind="router.renewed", by="loom:aaaa", id="renewal",
                       data={"install": "aaaa", "gen": 1, "until": 123}))
    assert letter_owners(shared, main) is original
    shared.append(Fact(kind="note", by="loom:aaaa", id="note", data={"re": "p-test/one"}))
    assert letter_owners(shared, main) == _letter_owners(shared, main)
    assert original["p-test/one"].done


def test_published_router_batches_restore_the_same_rows():
    from brr.loom.runtime import checkpoint
    from brr.loom.runtime.routerviews import RouterState

    rows = [Fact(kind="note", by="loom:aaaa", id=f"note:{n}", data={"body": str(n)})
            for n in range(5000)]
    source = RouterState.from_facts(rows)
    packed = source.to_data(row_packer=checkpoint._pack_router_rows)
    assert len(packed["extra"]["chunks"]) == 3
    restored = RouterState.from_data(checkpoint._unpack(checkpoint._pack(packed)),
                                     count=source.count, digest=source.digest_text())
    assert restored.to_data() == source.to_data()


def test_shared_tail_id_limit_keeps_most_recent_local_facts(monkeypatch):
    from brr.loom.runtime import routerviews

    monkeypatch.setattr(routerviews, "TAIL_ID_LIMIT", 2)
    shared = routerviews.SharedFacts(routerviews.RouterState())
    for i in range(3):
        shared.append(Fact(kind="note", by="loom:aaaa", id=f"note:{i}"))
    assert list(shared.tail_ids) == ["note:1", "note:2"]
    shared.append(Fact(kind="note", by="loom:aaaa", id="note:0"))
    assert len(shared.rows_of_kind("note")) == 3


def test_shared_project_caches_by_declared_kinds_across_renewal_advances(tmp_path):
    from brr.loom.runtime.routerviews import load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    seed = home.facts_dir() / "seed.jsonl"
    seed.write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    builds = {"kinds": 0, "named": 0, "semantic": 0}

    def build_rows(rows):
        builds["kinds"] += 1
        return len(rows)

    def build_named(facts):
        builds["named"] += 1
        return len(facts)

    def build_sem(facts):
        builds["semantic"] += 1
        return facts.revision

    def ask():
        shared.project("opened-results", ("work",), build_rows,
                       kinds=("wish", "pr.opened"))
        shared.project("letters-by-sender", None, build_named)
        shared.project("owners", "main", build_sem)

    def append(fact):
        with seed.open("a") as handle:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
        assert shared.advance(home, blocking=False) is True

    ask()
    assert builds == {"kinds": 1, "named": 1, "semantic": 1}
    # N renewal advances move revision, not the declared kind counts or
    # semantic_revision: no cached projection may rebuild.
    for i in range(5):
        append(row(40 + i, "router.renewed", data={
            "install": "aaaa", "gen": 1, "until": 1000 + i}))
        ask()
    assert builds == {"kinds": 1, "named": 1, "semantic": 1}, \
        "renewal advances rebuilt a cached projection"
    # A shown row and a receipt-like speech row do not touch wish/pr.opened or
    # letter kinds: the kinds-scoped and named caches stay; the semantic
    # fallback rebuilds.
    append(row(46, "shown", by="strand:s-aaaa-1", data={
        "strand": "s-aaaa-1", "gen": 1, "ids": ["p-ann/1"]}))
    append(row(47, "speech", by="loom:aaaa", data={
        "key": "k/1", "state": "sent", "channel": "channel:fake"}))
    ask()
    assert builds == {"kinds": 1, "named": 1, "semantic": 2}
    # One new wish row rebuilds the wish-scoped projection and the semantic
    # fallback, not the letter-scoped named projection.
    append(row(60, "wish", by="person:p-ann", ident="w-new", data={
        "wish": "w-new", "says": [], "from": "person", "line": "next", "thread": "work"}))
    ask()
    assert builds == {"kinds": 2, "named": 1, "semantic": 3}


def test_local_append_does_not_make_an_earlier_tail_fact_read_as_late(tmp_path):
    from brr.loom.runtime.routerviews import load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    seed = home.facts_dir() / "seed.jsonl"
    seed.write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    log = home.root / "loom" / "loom.log"
    before = len(log.read_text()) if log.exists() else 0
    # Another process commits a fact after this tick's read; the tick then
    # records and folds its own local fact with a later clock.
    other = row(50, "router.renewed", data={"install": "aaaa", "gen": 1, "until": 500})
    local = row(51, "router.renewed", data={"install": "aaaa", "gen": 1, "until": 501})
    with seed.open("a") as handle:
        for fact in (other, local):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared.append(local)
    assert shared.advance(home, blocking=False) is True, \
        "a local append raised the late-fact high-water and rejected an earlier tail fact"
    assert shared.has_id(other.id) and shared.has_id(local.id)
    added = log.read_text()[before:] if log.exists() else ""
    assert "advance returned False" not in added


def test_advance_returning_false_logs_one_line_with_its_reason(tmp_path):
    from brr.loom.runtime.routerviews import load_shared
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    seed = home.facts_dir() / "seed.jsonl"
    seed.write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    log = home.root / "loom" / "loom.log"
    before = len(log.read_text()) if log.exists() else 0
    late = row(2, "lease", ident="event:late2", install="bbbb", data={
        "thread": "work", "strand": "s-bbbb-4", "gen": 4, "router_gen": 1})
    with seed.open("a") as handle:
        handle.write(json.dumps(late.row(), sort_keys=True, separators=(",", ":")) + "\n")
    assert shared.advance(home, blocking=False) is False
    added = log.read_text()[before:]
    lines = [l for l in added.splitlines() if "advance returned False" in l]
    assert len(lines) == 1, added
    assert "late fact event:late2" in lines[0] and "kind lease" in lines[0]
    shared.frontier = None
    assert shared.advance(home, blocking=False) is False
    lines = [l for l in log.read_text()[before:].splitlines() if "advance returned False" in l]
    assert len(lines) == 2 and "no frontier" in lines[1]


def _seed_home(path):
    home = Home(path, install="aaaa")
    seed = home.facts_dir() / "seed.jsonl"
    seed.write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rich_rows()))
    Checkpointer(home).step(force=True)
    return home, seed


def test_foreign_fact_older_than_local_append_on_same_key_falls_back_to_canonical(tmp_path):
    from dataclasses import asdict
    from brr.loom.runtime.ledger import LedgerReader
    from brr.loom.runtime.wishes import wishes
    # lease/thread key: local release L on thread work, then a foreign lease X
    # with an earlier order on the same thread
    home, seed = _seed_home(tmp_path / "lease")
    shared = load_shared(home)
    log = home.root / "loom" / "loom.log"
    before = len(log.read_text()) if log.exists() else 0
    local = row(53, "released", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3})
    foreign = row(51, "lease", data={
        "thread": "work", "strand": "s-aaaa-10", "gen": 6, "router_gen": 2})
    with seed.open("a") as handle:
        for fact in (foreign, local):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared.append(local)
    assert shared.advance(home, blocking=False) is False
    added = log.read_text()[before:]
    assert "older than a local append on thread work" in added, added
    fresh = load_shared(home)
    full_rows = list(LedgerReader().refresh(home))
    assert fields(fresh.router) == oracle_fields(full_rows)
    # wish key: local wish.result L on w-work, then an earlier foreign X on it
    home2, seed2 = _seed_home(tmp_path / "wish")
    shared2 = load_shared(home2)
    local2 = row(53, "wish.result", by="strand:s-aaaa-4", ident="wish.result:local-53",
                 data={"wish": "w-work", "kind": "url", "ref": "https://example.invalid/1",
                       "line": "done", "delivered": False})
    foreign2 = row(51, "wish.result", by="strand:s-aaaa-4", ident="wish.result:foreign-51",
                   data={"wish": "w-work", "kind": "url", "ref": "https://example.invalid/2",
                         "line": "done", "delivered": False})
    with seed2.open("a") as handle:
        for fact in (foreign2, local2):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared2.append(local2)
    assert shared2.advance(home2, blocking=False) is False
    log2 = home2.root / "loom" / "loom.log"
    assert "older than a local append on wish w-work" in log2.read_text()
    fresh2 = load_shared(home2)
    full2 = list(LedgerReader().refresh(home2))
    assert asdict(fresh2.wishes["w-work"]) == asdict(wishes(full2)["w-work"])
    assert fields(fresh2.router) == oracle_fields(full2)


def test_foreign_fact_older_than_local_append_on_another_key_folds_in_either_order(tmp_path):
    from brr.loom.runtime.ledger import LedgerReader
    home, seed = _seed_home(tmp_path)
    shared = load_shared(home)
    local = row(53, "released", data={"thread": "work", "strand": "s-aaaa-4", "gen": 3})
    foreign = row(51, "lease", data={
        "thread": "other", "strand": "s-aaaa-11", "gen": 7, "router_gen": 2})
    with seed.open("a") as handle:
        for fact in (foreign, local):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared.append(local)
    assert shared.advance(home, blocking=False) is True
    assert shared.has_id(foreign.id)
    fresh = load_shared(home)
    full_rows = list(LedgerReader().refresh(home))
    assert fields(shared.router) == oracle_fields(full_rows)
    assert fields(shared.router) == fields(fresh.router)


def test_opened_results_scans_the_wishes_once_not_once_per_opened():
    from brr.loom.runtime.wishes import opened_results

    class W:
        def __init__(self, ident, thread):
            self.id, self.thread, self.open, self.sender = ident, thread, True, "person"
            self.born, self.results = "", []

    class Found(dict):
        def __init__(self, items):
            super().__init__(items)
            self.value_scans = 0

        def values(self):
            self.value_scans += 1
            return super().values()

    found = Found({f"w{i}": W(f"w{i}", f"thread{i}") for i in range(100)})
    opened = [Fact(kind="pr.opened", by="loom:aaaa", id=f"pr.opened:{i}",
                   data={"thread": f"thread{i}", "url": f"https://example.invalid/{i}",
                         "number": i}) for i in range(100)]
    out = opened_results(found, opened, "loom:aaaa")
    assert len(out) == 100
    assert found.value_scans == 1, \
        f"wishes scanned {found.value_scans} times for {len(opened)} opened results"


def test_quiet_compact_ticks_do_not_rescan_a_threads_person_letters(tmp_path, monkeypatch):
    """The compact twin of test_quiet_running_ticks_do_not_walk_person_letters_or_wake_history.

    After #3261 the router hands _commands the shared state, which had no
    person-input key, so every routed thread ran _person_dms (main's tree and
    its owed letters) on every tick. One scan per change to its direct chat,
    by local append or by a tail advance."""
    from brr.loom.runtime import loom as runtime
    home, seed = _seed_home(tmp_path)
    shared = load_shared(home)
    scans = []
    monkeypatch.setattr(runtime, "_person_dms", lambda *args, **kwargs: scans.append(1) or [])
    for _ in range(100):
        assert runtime._commands(None, shared, "work", ("claude", "fable")) == []
    assert len(scans) == 1
    shared.append(row(60, "letter", ident="body-output", data={"from": "s-worker", "to": "thread:work"}))
    assert runtime._commands(None, shared, "work", ("claude", "fable")) == []
    assert len(scans) == 1
    shared.append(row(61, "letter", by="person:ada", ident="person-input",
                      data={"from": "person:ada", "to": "thread:work"}))
    assert runtime._commands(None, shared, "work", ("claude", "fable")) == []
    assert len(scans) == 2
    assert runtime._commands(None, shared, "work", ("claude", "fable"), parked=True) == []
    assert len(scans) == 3
    tail = row(62, "letter", by="person:ada", ident="person-tail",
               data={"from": "person:ada", "to": "thread:work"})
    with seed.open("a") as handle:
        handle.write(json.dumps(tail.row(), sort_keys=True, separators=(",", ":")) + "\n")
    assert shared.advance(home, blocking=False) is True
    assert runtime._commands(None, shared, "work", ("claude", "fable"), parked=True) == []
    assert len(scans) == 4
    for _ in range(20):
        runtime._commands(None, shared, "work", ("claude", "fable"), parked=True)
    assert len(scans) == 4


def test_face_triggers_on_compact_state_read_only_the_strands_rows(tmp_path, monkeypatch):
    """faces._met on the shared state took every letter and shown row per boundary;
    it takes the strand's own from cached projections, with the same triggers."""
    from datetime import datetime, timezone
    from brr.loom.runtime import faces
    from brr.loom.runtime.ledger import LedgerReader
    home, seed = _seed_home(tmp_path)
    extra = [row(70, "body.started", data={"strand": "s-face", "gen": 1, "thread": "work"})]
    for i in range(40):
        extra.append(row(71 + i, "letter", ident=f"other-{i}",
                         data={"from": f"s-other-{i % 3}", "to": "thread:else", "body": "x"}))
        extra.append(row(120 + i, "shown", ident=f"shown-other-{i}",
                         data={"strand": f"s-other-{i % 3}", "gen": 1, "ids": []}))
    extra.append(row(170, "letter", ident="mine-1", data={"from": "s-face", "to": "thread:work", "body": "y"}))
    extra.append(row(171, "shown", ident="shown-mine", data={"strand": "s-face", "gen": 1, "ids": []}))
    with seed.open("a") as handle:
        for fact in extra:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared = load_shared(home)
    full = LedgerView(LedgerReader().refresh(home))
    now = datetime(2030, 1, 1, tzinfo=timezone.utc)
    met = faces._met(shared, "s-face")
    assert [f.id for f in met if f.kind in ("letter", "shown")] == ["mine-1", "shown-mine"]
    assert faces.triggers(shared, "s-face", 1, "work", now) == faces.triggers(full, "s-face", 1, "work", now)



def test_face_met_on_compact_state_keeps_the_old_compact_order_across_an_after_edge(tmp_path):
    """A letter whose ``after`` predecessor sorts later by fact order (clock skew).

    The compact four-kind merge (``rows_of_kind``) sorts by ``order_of`` because
    shown and wish.result are not raw rows, so it already differs from
    LedgerView's canonical order here (pre-existing since #3261, never seen on the
    live ledger). The strand-only path must give exactly that merge's order.
    """
    from brr.loom.runtime import faces
    home, seed = _seed_home(tmp_path)
    extra = [
        row(60, "lease", data={"thread": "work", "strand": "s-face", "gen": 1, "router_gen": 1}),
        Fact(kind="body.started", by="loom:aaaa", id="event:61", hlc=(61, 0, "aaaa"),
             at="2026-01-01T09:40:00+00:00", data={"strand": "s-face", "gen": 1, "thread": "work"}),
        Fact(kind="letter", by="loom:aaaa", id="P", hlc=(200, 0, "aaaa"),
             at="2026-01-01T10:20:00+00:00", data={"from": "s-face", "to": "thread:work", "body": "p"}),
        Fact(kind="letter", by="loom:aaaa", id="D", hlc=(150, 0, "aaaa"),
             at="2026-01-01T10:00:00+00:00", after=("P",),
             data={"from": "s-face", "to": "thread:work", "body": "d"}),
        Fact(kind="shown", by="loom:aaaa", id="S", hlc=(175, 0, "aaaa"),
             at="2026-01-01T10:10:00+00:00", data={"strand": "s-face", "gen": 1, "ids": []}),
    ]
    with seed.open("a") as handle:
        for fact in extra:
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    shared = load_shared(home)
    old = [f.id for f in shared.rows_of_kind("shown", "pr.merged", "wish.result", "letter")
           if f.kind not in ("shown", "letter") or f.id in ("P", "D", "S")]
    assert [f.id for f in faces._met(shared, "s-face")] == old
    assert [i for i in old if i in ("P", "D", "S")] == ["D", "S", "P"]


def test_shared_fold_is_one_copy_per_revision_and_a_new_row_makes_a_new_one(tmp_path):
    """route asks fold() once per thread; on SharedFacts each call copied every map of
    the router state (2026-12-21: 19 of 108 route samples). One copy per revision."""
    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    first = shared.fold_state()
    assert shared.fold_state() is first, "an unchanged view copied its fold again"
    assert first.holder == fold(rows).holder
    lease = row(3000, "lease", data={"thread": "fresh", "strand": "s-aaaa-9", "gen": 1,
                                       "router_gen": 1})
    shared.append(lease)
    after = shared.fold_state()
    assert after is not first
    assert after.holder == fold([*rows, lease]).holder
    assert "fresh" not in first.holder, "the kept copy changed under its reader"


@pytest.mark.parametrize("board_first", [False, True])
def test_checkpoint_and_board_share_only_identical_history(tmp_path, board_first):
    from brr.loom.runtime.board import Parts
    from brr.loom.runtime.config import load_config
    from brr.loom.runtime.ledger import FactPool

    home = Home(tmp_path, install="aaaa")
    rows = rich_rows()
    path = home.facts_dir() / "seed.jsonl"
    path.write_text("".join(json.dumps(f.row(), sort_keys=True) + "\n" for f in rows))
    Checkpointer(home).step(force=True)
    home.fact_pool = FactPool()
    board = Parts(home, lambda: load_config(tmp_path))
    if board_first:
        board.step()
    writer = Checkpointer(home)
    assert writer.resume()
    shared = load_shared(home)
    if not board_first:
        board.step()
    full = board.reader.ordered.by_id
    lease = full["event:2"]
    assert writer.router.raw_by_id[lease.id] is lease
    assert shared.router.raw_by_id[lease.id] is lease
    assert fields(shared.router) == oracle_fields(rows)
    letter = shared.router.raw_by_id["p-ann/1"]
    assert letter is not writer.router.raw_by_id[letter.id]
    assert letter is not full[letter.id]
    assert letter.data["body"] == full[letter.id].data["body"]

    # A rewritten file wins over any earlier decode, even for values
    # comparing equal in Python. The checkpoint remains unchanged.
    path.write_text(path.read_text().replace('"router_gen": 1', '"router_gen": true'))
    assert next(f for f in read_facts(home) if f.id == lease.id).data["router_gen"] is True
    assert type(lease.data["router_gen"]) is int


def test_pool_does_not_keep_dropped_history_alive():
    import gc
    import weakref
    from brr.loom.runtime.ledger import FactPool

    pool = FactPool()
    fact = pool.share(row(1, "router"))
    ref = weakref.ref(fact)
    del fact
    gc.collect()
    assert ref() is None


def test_replaced_router_releases_history_before_cyclic_collection(tmp_path):
    import gc
    import weakref
    from brr.loom.runtime.ledger import FactPool
    from brr.loom.runtime.routerviews import forget_shared, retained_shared

    home, _ = _seed_home(tmp_path)
    home.fact_pool = FactPool()
    writer = Checkpointer(home)
    assert writer.resume()
    shared = retained_shared(home)
    enabled = gc.isenabled()
    gc.disable()
    try:
        for i in range(3):
            if i == 1:
                data = shared.router.raw_by_id["p-ann/1"].data
                assert not dict.__contains__(data, "body")
            previous = weakref.ref(shared.router)
            shared.frontier = None  # force a checkpoint reload on the next read
            shared = retained_shared(home)
            assert shared is not None
            assert previous() is None
        # A caller holding only the old dict can still read the letter.
        assert data["body"] == "do the work"
    finally:
        if enabled:
            gc.enable()
        forget_shared(home)
