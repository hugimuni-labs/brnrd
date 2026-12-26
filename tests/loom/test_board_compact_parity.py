"""Board snapshot and thread-table parity: checkpointed SharedFacts equals the full ledger.

Each fixture is seeded, checkpointed and copied: the oracle binds ``LedgerView`` and
the compact run binds ``SharedFacts`` (``load_shared``, or retained and ``advance``d
over a tail). During the compact run ``LedgerReader._scan``, ``read_facts`` and the
loom's own reader raise :class:`FullRead`, so any silent full scan fails the test.
Covered: a rich fixture (bodies stripped on handled letters are hydrated lazily), a
live router heartbeat in the tail, an appended tail folded by ``advance``, owner
changes (lease, ``letter.routed``, hand note, release, failed attempt), a late fact
behind the checkpoint clock (fallback), log filtering before slicing, accepted
letter semantics (embedded disposition successor), and the publisher consuming the
compact state without rescanning on a heartbeat.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import ledger as ledger_mod
from brr.loom.runtime import lifecycle, loom, snapshot, threads as threads_mod
from brr.loom.runtime.checkpoint import Fallback
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerReader, append
from brr.loom.runtime.project import fold
from brr.loom.runtime.routerviews import FullRead, SharedFacts, load_shared
from brr.loom.runtime.threadviews import Checkpointer

from _step import write_thread


def _home(root, name="seed"):
    home = Home(root / name, install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom" / "config.toml").write_text('body = "fake/echo"\nlease_remote = ""\n')
    return home


def _add(home, kind, data, *, by="loom:aaaa", ident=None, at=None, hlc=None):
    fact = Fact(kind=kind, by=by, id=ident or f"seed:{kind}:{len(LedgerReader().now(home))}",
                data=data, at=at or datetime.now(timezone.utc).isoformat(), hlc=hlc)
    return append(home, fact)


def _next_hlc(home):
    top = max((int(f.hlc[0]) for f in LedgerReader().now(home) if f.hlc), default=0)
    return (max(top + 1, int(time.time() * 1000)), 0, "aaaa")


def _seed(tmp_path):
    home = _home(tmp_path)
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    base = int(time.time() * 1000) - 3_600_000

    def at(ms):
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()

    rows, n = [], 0

    def mk(kind, by, data, ident):
        nonlocal n
        n += 1
        ms = base + n * 1000
        rows.append(Fact(kind=kind, by=by, data=data, at=at(ms), id=ident, hlc=(ms, 0, "aaaa")))

    mk("router", "loom:aaaa", {"install": "aaaa", "gen": 1}, "router:1")
    mk("lease", "loom:aaaa", {"thread": "work", "strand": "s-aaaa-prev", "gen": 1,
                              "install": "aaaa", "router_gen": 1,
                              "shell": "fake", "core": "echo", "repos": []},
       "lease:work:1")
    mk("body.started", "loom:aaaa", {"strand": "s-aaaa-prev", "gen": 1, "pid": 1,
                                     "shell": "fake", "core": "echo", "readme": "", "lstart": "x"},
       "body.started:s-aaaa-prev:1")
    mk("letter", "person:p-ann", {"id": "p-ann/0", "to": "thread:work", "from": "p-ann",
                                  "body": "older", "budget": 50}, "p-ann/0")
    mk("shown", "strand:s-aaaa-prev", {"strand": "s-aaaa-prev", "gen": 1, "ids": ["p-ann/0"],
                                       "wait": {"thread": "work", "event": "wake"}}, "shown:work:prev")
    mk("letter", "person:p-ann", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                                  "body": "please do it", "budget": 100}, "p-ann/1")
    mk("letter", "person:p-dan", {"id": "p-dan/1", "to": "thread:work", "from": "p-dan",
                                  "body": "moved work", "budget": 100}, "p-dan/1")
    mk("letter", "person:p-bob", {"id": "p-bob/1", "to": "thread:other", "from": "p-bob",
                                  "body": "other thing", "budget": 100}, "p-bob/1")
    mk("note", "strand:s-aaaa-prev", {"strand": "s-aaaa-prev", "gen": 1, "re": "p-bob/1", "why": "done"},
       "note:strand:prev")
    # A disposition carries an embedded successor letter (accepted, never a ledger row).
    mk("attempt.ended", "loom:aaaa", {
        "thread": "work", "strand": "s-aaaa-prev", "gen": 1, "cause": "failed", "code": 1,
        "ids": ["p-ann/0"], "evidence": {"tail": "private tail words", "fuel": ""},
        "dispositions": [{"id": "p-ann/0", "outcome": "done", "reason": "bounced",
                          "successor": {"id": "loom/bounce-1", "to": "thread:work", "from": "loom",
                                        "notice": True, "body": "bounced body words",
                                        "stands": "p-ann/0"}}]}, "attempt.ended:s-aaaa-prev:1")
    mk("note", "person:p-ann", {"re": "loom/bounce-1", "why": "settled"}, "note:hand:bounce")
    mk("released", "loom:aaaa", {"thread": "work", "strand": "s-aaaa-prev", "gen": 1}, "released:work:1")
    mk("wish", "person:p-ann", {"wish": "w-work", "says": [{"letter": "p-ann/1"}], "from": "person",
                                "line": "do the thing", "thread": "work"}, "w-work")
    mk("wish", "person:p-ann", {"wish": "w-done", "says": [{"letter": "p-ann/0"}], "from": "person",
                                "line": "old thing", "thread": "work"}, "w-done")
    mk("wish.result", "strand:s-aaaa-prev", {"wish": "w-done", "kind": "pr", "ref": "brnrd#1",
                                              "line": "did it", "delivered": True, "strand": "s-aaaa-prev",
                                              "gen": 1}, "wish.result:done")
    mk("wish.verdict", "person:p-ann", {"wish": "w-done", "as": "accepted", "evidence": "word",
                                        "ref": "p-ann/0"}, "wish.verdict:done")
    mk("wish.read", "loom:aaaa", {"wish": "w-work", "reading": "waiting: on the test", "by": "resident",
                                  "thread": "work"}, "wish.read:test")
    mk("place.touched", "strand:s-aaaa-prev", {"place": "repo:github.com/x/y", "kind": "repo",
                                               "act": "published", "shown": "https://github.com/x/y",
                                               "strand": "s-aaaa-prev", "thread": "work",
                                               "letters": ["p-ann/0"], "wishes": ["w-work"]},
       "place.touched:prev")
    mk("letter.presence", "loom:aaaa", {"letter": "p-ann/1", "step": "admitted", "at": base / 1000,
                                        "channel": "channel:test/1"}, "letter.presence:test:1")
    mk("draft", "person:p-ann", {"id": "draft-1", "rev": 1, "body": "a draft body", "thread": "inbox",
                                 "from": "person:p-ann"}, "draft:draft-1:1")
    mk("loom.started", "loom:aaaa", {"install": "aaaa", "commit": "abc12345deadbeef",
                                     "loaded": ["brnrd#1"], "merges": {"brnrd#1": "abc12345"},
                                     "pid": 1}, "loom.started:aaaa:1")
    mk("loom.degraded", "loom:aaaa", {"install": "aaaa", "step": "publisher", "since": at(base),
                                      "error": "a test dip", "where": "test.py:1"},
       "loom.degraded:aaaa:publisher:1")
    mk("pr.opened", "strand:s-aaaa-prev", {"thread": "work", "repo": "brnrd", "number": 1,
                                           "url": "https://github.com/x/y/pull/1", "head": "abc",
                                           "strand": "s-aaaa-prev", "gen": 1}, "pr.opened:brnrd#1")
    mk("room.seeded", "loom:aaaa", {"strand": "s-aaaa-prev", "gen": 1, "parent": "s-aaaa-old",
                                    "source": "packaged", "room": "/x"}, "room.seeded:prev")
    with (home.facts_dir() / "rich.jsonl").open("w") as handle:
        for fact in sorted(rows, key=lambda f: f.hlc):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    return home


def _heartbeat(home, n=3):
    for i in range(n):
        _add(home, "router.renewed", {"install": "aaaa", "gen": 1, "until": time.time() + 60 + i},
             ident=f"router.renewed:aaaa:1:{i}", hlc=_next_hlc(home))


def _tail(home, *, owners=False):
    _add(home, "letter", {"id": "p-ann/2", "to": "thread:work", "from": "p-ann",
                          "body": "a tail letter body", "budget": 100}, by="person:p-ann",
         hlc=_next_hlc(home), ident="letter:p-ann/2")
    _add(home, "wish", {"wish": "w-tail", "says": [{"letter": "p-ann/2"}], "from": "person",
                        "line": "tail wish", "thread": "work"}, by="person:p-ann",
         hlc=_next_hlc(home), ident="wish:w-tail")
    _add(home, "wish.read", {"wish": "w-work", "reading": "waiting: on the tail", "by": "resident",
                             "thread": "work"}, hlc=_next_hlc(home), ident="wish.read:tail")
    _add(home, "pr.merged", {"thread": "work", "repo": "brnrd", "number": 1, "head": "abc",
                             "merge_commit": "deadbeef"}, by="strand:s-aaaa-prev",
         hlc=_next_hlc(home), ident="pr.merged:brnrd#1")
    if owners:
        # A lease takes "other", a routed letter changes destination, a person's hand note
        # settles a letter, then release and a failed attempt change every owner row again.
        _add(home, "lease", {"thread": "other", "strand": "s-aaaa-next", "gen": 1, "install": "aaaa",
                             "router_gen": 1, "shell": "fake", "core": "echo", "repos": []},
             hlc=_next_hlc(home), ident="lease:other:1")
        _add(home, "body.started", {"strand": "s-aaaa-next", "gen": 1, "pid": 2, "shell": "fake",
                                    "core": "echo", "readme": "", "lstart": "x"},
             hlc=_next_hlc(home), ident="body.started:s-aaaa-next:1")
        _add(home, "letter.routed", {"strand": "s-aaaa-next", "gen": 1, "letter": "p-dan/1",
                                     "to": "thread:other"}, by="strand:s-aaaa-next",
             hlc=_next_hlc(home), ident="letter.routed:p-dan/1")
        _add(home, "note", {"re": "p-bob/1", "why": "person closes"}, by="person:p-bob",
             hlc=_next_hlc(home), ident="note:person:p-bob:1")
        _add(home, "released", {"thread": "other", "strand": "s-aaaa-next", "gen": 1},
             hlc=_next_hlc(home), ident="released:other:1")
        _add(home, "attempt.ended", {"thread": "other", "strand": "s-aaaa-next", "gen": 1,
                                     "cause": "failed", "code": 1,
                                     "dispositions": [{"id": "p-dan/1", "outcome": "done",
                                                       "reason": "failed"}]},
             hlc=_next_hlc(home), ident="attempt.ended:s-aaaa-next:1")


def _clear_caches():
    for cache in (threads_mod._MAIN, threads_mod._ROWS):
        cache.clear()
    for name in ("_MAIN_TREES", "_MAIN_SNAPSHOTS", "_READMES"):
        cache = getattr(lifecycle, name, None)
        if hasattr(cache, "clear"):
            cache.clear()


def _forbid_full(monkeypatch):
    def boom(*a, **k):
        raise FullRead("full ledger scan on the compact path")
    monkeypatch.setattr(LedgerReader, "_scan", boom)
    for mod in (ledger_mod, loom):
        if hasattr(mod, "read_facts"):
            monkeypatch.setattr(mod, "read_facts", boom)


def _normalize_table(rows):
    return [dict(r, now=re.sub(r"^idle \S+$", "idle X", r.get("now", ""))) for r in rows]


def _parity(tmp_path, monkeypatch, *, after_checkpoint=None, before_checkpoint=None, advance=False):
    home = _seed(tmp_path)
    if before_checkpoint is not None:
        before_checkpoint(home)
    Checkpointer(home).step(force=True)
    shared = None
    if advance:
        shared = load_shared(home)
    if after_checkpoint is not None:
        after_checkpoint(home)
    if shared is not None:
        assert shared.advance(home)
    _clear_caches()
    full = LedgerReader().now(home)
    config = load_config(home.root)
    oracle_table = _normalize_table(threads_mod.thread_table(home, full))
    oracle_snap = snapshot.assemble(home, full, config)
    oracle_full = snapshot.assemble(home, full, config, full=True)
    _clear_caches()
    if shared is None:
        shared = load_shared(home)
    _forbid_full(monkeypatch)
    compact_table = _normalize_table(threads_mod.thread_table(home, shared))
    compact_snap = snapshot.assemble(home, shared, config)
    compact_full = snapshot.assemble(home, shared, config, full=True)
    for doc in (oracle_snap, compact_snap, oracle_full, compact_full):
        doc.pop("at", None)
    assert compact_snap == oracle_snap
    assert compact_full == oracle_full
    assert compact_table == oracle_table
    return home, full, shared


def test_rich_fixture_snapshot_and_table_parity_without_full_scan(tmp_path, monkeypatch):
    home, _full, shared = _parity(tmp_path, monkeypatch)
    # Handled letters lost their bodies in the checkpoint and were hydrated for display.
    snap = snapshot.assemble(home, shared, load_config(home.root))
    assert any(row.get("head") == "older" for row in snap["log"])
    assert any(s["head"] == "older" for w in snap["wishes"] for s in w["says"])


def test_live_heartbeat_tail_keeps_parity(tmp_path, monkeypatch):
    _parity(tmp_path, monkeypatch, after_checkpoint=lambda h: _heartbeat(h, 3))


def test_late_tail_with_owner_changes_advance_matches_full(tmp_path, monkeypatch):
    _parity(tmp_path, monkeypatch, advance=True, after_checkpoint=lambda h: _tail(h, owners=True))


def test_tail_with_owner_changes_after_checkpoint_matches_full(tmp_path, monkeypatch):
    _parity(tmp_path, monkeypatch, after_checkpoint=lambda h: _tail(h, owners=True))


def test_owner_changes_before_checkpoint_match_full(tmp_path, monkeypatch):
    _parity(tmp_path, monkeypatch, before_checkpoint=lambda h: _tail(h, owners=True))


def test_late_fact_behind_checkpoint_clock_forces_fallback(tmp_path, monkeypatch):
    home = _seed(tmp_path)
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    _add(home, "letter", {"id": "p-zoe/9", "to": "thread:other", "from": "p-zoe",
                          "body": "late arrival", "budget": 100}, by="person:p-zoe",
         hlc=(1, 0, "aaaa"), at="2026-01-01T00:00:01+00:00", ident="letter:p-zoe/9")
    assert shared.advance(home) is False
    with pytest.raises(Fallback):
        load_shared(home)


def _hydrate_calls(monkeypatch):
    calls = []
    real = SharedFacts.body_of

    def spy(self, fact):
        body = real(self, fact)
        calls.append(fact.id)
        return body

    monkeypatch.setattr(SharedFacts, "body_of", spy)
    return calls


def test_log_filters_letters_before_slicing_and_hydrates_only_shown(tmp_path, monkeypatch):
    home = _seed(tmp_path)
    # Trailing accepted non-letter facts after the last letter must not displace it.
    _add(home, "attention", {"letter": "p-ann/1", "why": "after the letters"},
         ident="attention:tail")
    _add(home, "wish.read", {"wish": "w-work", "reading": "waiting: on the tail", "by": "resident",
                             "thread": "work"}, hlc=_next_hlc(home), ident="wish.read:tail")
    Checkpointer(home).step(force=True)
    config = load_config(home.root)
    full = LedgerReader().now(home)
    monkeypatch.setattr(snapshot, "LOG", 2)
    calls = _hydrate_calls(monkeypatch)
    skip = ("presence", "fuel", "bodies", "threads", "wishes")
    oracle = snapshot.assemble(home, full, config, skip=skip)
    oracle.pop("at", None)
    assert len(oracle["log"]) == 2
    calls.clear()
    shared = load_shared(home)
    assert "p-ann/0" in shared.router.stripped  # a handled letter lost its body at the checkpoint
    with monkeypatch.context() as mp:
        _forbid_full(mp)
        compact = snapshot.assemble(home, shared, config, skip=skip)
    compact.pop("at", None)
    assert compact == oracle
    # The stripped letter sits outside this two-row page, so nothing was hydrated from the ledger.
    assert calls == []
    assert "p-ann/0" not in {row["id"] for row in compact["log"]}


def test_accepted_letter_semantics_match_full_including_embedded_successor(tmp_path, monkeypatch):
    home = _seed(tmp_path)
    Checkpointer(home).step(force=True)
    full = LedgerReader().now(home)
    full_letters = [(f.id, f.at) for f in fold(full).accepted if f.kind == "letter"]
    shared = load_shared(home)
    with monkeypatch.context() as mp:
        _forbid_full(mp)
        state = shared.fold_state()
        compact_letters = [(f.id, f.at) for f in state.accepted if f.kind == "letter"]
        assert compact_letters == full_letters
        assert "loom/bounce-1" in {ident for ident, _ in compact_letters}
        # The embedded successor has no ledger row: its body survived the checkpoint.
        successor = next(f for f in state.accepted if f.id == "loom/bounce-1")
        assert shared.body_of(successor) == "bounced body words"
        # A stripped handled letter is restored by its id from the ledger.
        handled = next(f for f in state.accepted if f.id == "p-ann/0")
        assert shared.body_of(handled) == "older"


def test_publisher_consumes_compact_state_and_skips_reassemble_on_heartbeat(tmp_path, monkeypatch):
    from brr.gates import cloud

    class Cloud:
        def __call__(self, *a, **k):
            return {}

    home = _seed(tmp_path)
    Checkpointer(home).step(force=True)
    (home.root / "loom" / "gates").mkdir(parents=True, exist_ok=True)
    (home.root / "loom" / "gates" / "cloud.json").write_text(
        json.dumps({"brnrd_url": "https://board.test", "token": "tok"}))
    monkeypatch.setattr(cloud, "_request", Cloud())
    now = [1000.0]
    monkeypatch.setattr(snapshot, "clock", lambda: now[0])
    seen, assembled = [], []
    real = snapshot.assemble

    def spy(h, facts, *a, **k):
        seen.append(facts)
        doc = real(h, facts, *a, **k)
        assembled.append(doc)
        return doc

    monkeypatch.setattr(snapshot, "assemble", spy)
    publisher = snapshot.Publisher(home, lambda *a: None)
    _clear_caches()
    with monkeypatch.context() as mp:
        _forbid_full(mp)
        publisher.step(load_config(home.root))
        publisher.builder.join(10)
        assert not publisher.builder.is_alive()
        publisher.step(load_config(home.root))
    assert isinstance(seen[-1], SharedFacts)
    assert len(assembled) == 1
    # A heartbeat appended after the checkpoint advances the tail but is not a reassemble.
    _add(home, "router.renewed", {"install": "aaaa", "gen": 1, "until": time.time() + 120},
         ident="router.renewed:aaaa:1:9", hlc=_next_hlc(home))
    now[0] += snapshot.ASSEMBLE_EVERY
    with monkeypatch.context() as mp:
        _forbid_full(mp)
        publisher.step(load_config(home.root))
        publisher.builder.join(10)
        assert not publisher.builder.is_alive()
        publisher.step(load_config(home.root))
    assert len(assembled) == 1
    assert isinstance(seen[-1], SharedFacts)
    # A letter moves the compact state's semantic revision and the snapshot reassembles.
    _add(home, "letter", {"id": "p-ann/9", "to": "thread:work", "from": "p-ann",
                          "body": "a new letter", "budget": 100}, by="person:p-ann",
         hlc=_next_hlc(home), ident="letter:p-ann/9")
    now[0] += snapshot.ASSEMBLE_EVERY
    with monkeypatch.context() as mp:
        _forbid_full(mp)
        publisher.step(load_config(home.root))
        publisher.builder.join(10)
        assert not publisher.builder.is_alive()
        publisher.step(load_config(home.root))
    assert len(assembled) == 2
    assert isinstance(seen[-1], SharedFacts)
    if publisher.worker is not None:
        publisher.worker.join(10)
