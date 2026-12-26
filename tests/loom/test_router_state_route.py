"""Route outcomes from the checkpointed shared state equal full replay.

Each scenario seeds a homes, checkpoints it, copies it twice and runs the real
``Router.route`` once on the full ``LedgerView`` and once on ``SharedFacts``
(``load_shared(home)``). The ledger rows route writes, the lease facts it
grants and the starts it hands off must be identical. During the compact run
any full-ledger scan or ``read_facts`` call raises, so a silent fallback fails
the test instead of passing slowly.
"""
from __future__ import annotations

import json
import re
import shutil

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, lifecycle, loom, repos, router as routing
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerReader, append, read_facts
from brr.loom.runtime.router import Router
from brr.loom.runtime.routerviews import FullRead, SharedFacts, load_shared
from brr.loom.runtime.selfrepo import git
from brr.loom.runtime.threadviews import Checkpointer

from _step import write_thread

MINTED = re.compile(r"s-aaaa-[0-9a-z]{6}")


def _home(tmp_path, name):
    root = tmp_path / name
    home = Home(root, install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom" / "config.toml").write_text(
        'body = "fake/echo"\nlease_remote = ""\n')
    return home


def _at(n):
    return f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}+00:00"


def _add(home, kind, data, *, by="loom:aaaa", ident=None, at=None, hlc=None):
    from datetime import datetime, timezone
    fact = Fact(kind=kind, by=by, id=ident or f"seed:{kind}:{len(read_facts(home))}",
                data=data, at=at or datetime.now(timezone.utc).isoformat(), hlc=hlc)
    return append(home, fact)


def _seed(home):
    for name in ("work", "other", "deck", "retry", "blocked", "auth", "inbox", "old"):
        write_thread(home.root, name, name, "answer-fast", wait="0")
    tip = git(home.root / "self", "rev-parse", "HEAD").stdout.strip()

    # Thread "other": a finished generation 1, already released and run, so the
    # next grant inherits its room (heir_of) while the thread is free to route.
    _add(home, "lease", {"thread": "other", "strand": "s-aaaa-prev", "gen": 1,
                         "install": "aaaa", "shell": "fake", "core": "echo", "repos": []})
    _add(home, "body.started", {"strand": "s-aaaa-prev", "gen": 1, "pid": 1,
                                "shell": "fake", "core": "echo", "readme": "", "lstart": "x"})
    _add(home, "released", {"thread": "other", "strand": "s-aaaa-prev", "gen": 1})
    (home.room("s-aaaa-prev") / "self" / ".git").mkdir(parents=True, exist_ok=True)

    # Thread "deck": pinned to install bbbb, held by a live pinned lease; its
    # person letter is shown and answered by that holder's strand note (a
    # reply across threads that settles the letter).
    _add(home, "machines.pin", {"thread": "deck", "install": "bbbb", "from": "aaaa"},
         by="person:operator", ident="machines.pin:deck")
    _add(home, "lease", {"thread": "deck", "strand": "s-bbbb-1", "gen": 1, "pin": "bbbb",
                         "install": "bbbb", "shell": "fake", "core": "echo", "repos": []})
    _add(home, "letter", {"id": "p-bob/3", "to": "thread:deck", "from": "p-bob",
                          "body": "deck work", "budget": 100}, by="person:p-bob")
    _add(home, "shown", {"strand": "s-bbbb-1", "gen": 1, "ids": ["p-bob/3"]},
         by="strand:s-bbbb-1")
    _add(home, "note", {"strand": "s-bbbb-1", "gen": 1, "re": "p-bob/3", "note": "done"},
         by="strand:s-bbbb-1")

    # Thread "work": new mail plus a standing wake word (continue command) from
    # an earlier disposition; a letter moved to "other" by letter.routed.
    _add(home, "letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                          "body": "please do it", "budget": 100}, by="person:p-ann")
    _add(home, "letter.disposed", {"dispositions": [
        {"id": "loom/wake-old", "outcome": "done", "thread": "work",
         "body": "fake/echo", "reason": "wake: on fake/echo"}]})
    _add(home, "letter", {"id": "p-dan/1", "to": "thread:work", "from": "p-dan",
                          "body": "moved work", "budget": 100}, by="person:p-dan")
    _add(home, "letter.routed", {"strand": "s-bbbb-1", "gen": 1, "letter": "p-dan/1",
                                 "to": "thread:other"}, by="strand:s-bbbb-1")

    # Thread "retry": a home-caused failure pinned to an old self revision, so
    # it may run again.
    _add(home, "letter", {"id": "p-eve/1", "to": "thread:retry", "from": "p-eve",
                          "body": "try again", "budget": 100}, by="person:p-eve")
    _add(home, "attempt.ended", {"thread": "retry", "strand": "s-aaaa-old", "gen": 1,
                                 "cause": "failed", "evidence": {"self_revision": "old-rev"},
                                 "dispositions": [{"id": "p-eve/1", "outcome": "done",
                                                   "reason": "home-caused failure"}]})

    # Thread "blocked": the same failure on the current self revision waits.
    _add(home, "letter", {"id": "p-cat/1", "to": "thread:blocked", "from": "p-cat",
                          "body": "still blocked", "budget": 100}, by="person:p-cat")
    _add(home, "attempt.ended", {"thread": "blocked", "strand": "s-aaaa-old", "gen": 1,
                                 "cause": "failed", "evidence": {"self_revision": tip},
                                 "dispositions": [{"id": "p-cat/1", "outcome": "done",
                                                   "reason": "home-caused failure"}]})

    # Thread "auth": a login recovery block until an hour from now.
    _add(home, "letter", {"id": "p-fay/1", "to": "thread:auth", "from": "p-fay",
                          "body": "needs login", "budget": 100}, by="person:p-fay")
    _add(home, "attempt.ended", {"thread": "auth", "strand": "s-aaaa-old", "gen": 1,
                                 "cause": "failed",
                                 "evidence": {"auth_block": {"core": "opus",
                                                             "command": "claude auth login",
                                                             "retry_at": 4102444800.0}},
                                 "dispositions": [{"id": "p-fay/1", "outcome": "done",
                                                   "reason": "login recovery"}]})

    # Thread "old": held by a peer install that has been silent for years (a
    # release): route abandons the holder, ends its attempt and drains it.
    _add(home, "lease", {"thread": "old", "strand": "s-bbbb-9", "gen": 1,
                         "install": "bbbb", "shell": "fake", "core": "echo", "repos": []},
         by="loom:bbbb", at="2020-01-01T00:00:00+00:00", hlc=(1, 0, "bbbb"))

    # A letter addressed to a thread absent from main: unroutable disposition.
    _add(home, "letter", {"id": "p-gus/1", "to": "thread:ghost", "from": "p-gus",
                          "body": "nowhere", "budget": 100}, by="person:p-gus")
    return tip


def _tail(home, tip):
    _add(home, "letter", {"id": "p-hal/1", "to": "thread:other", "from": "p-hal",
                          "body": "tail mail", "budget": 100}, by="person:p-hal")
    _add(home, "attempt.ended", {"thread": "retry", "strand": "s-aaaa-old", "gen": 2,
                                 "cause": "failed", "evidence": {"self_revision": tip},
                                 "dispositions": [{"id": "p-eve/1", "outcome": "done",
                                                   "reason": "home-caused failure"}]})
    _add(home, "released", {"thread": "deck", "strand": "s-bbbb-1", "gen": 1})
    _add(home, "note", {"re": "p-dan/1", "note": "person closes it"},
         by="person:p-dan")


def _patches(monkeypatch, started):
    monkeypatch.setattr(routing, "_routable", lambda home, facts: ["work", "other", "deck", "retry", "blocked", "auth", "inbox", "old"])
    monkeypatch.setattr(adapters, "seat_text", lambda home, thread: "")
    monkeypatch.setattr(adapters, "at_birth", lambda home, thread, default, text=None: ("fake", "echo"))
    monkeypatch.setattr(adapters, "repos", lambda text, home=None: [])
    monkeypatch.setattr(repos, "require_body_author", lambda home: None)
    monkeypatch.setattr(loom, "_policy", lambda home, thread: {})

    def start(home, strand, thread, gen, bodies, facts, choice, **kw):
        started.append((home.install_id(), strand, thread, gen, tuple(choice),
                        tuple(kw.get("repos") or ()), type(kw.get("reader")).__name__))
        return facts

    monkeypatch.setattr(loom, "_start", start)


def _normalize(value):
    text = json.dumps(value, sort_keys=True, default=str)
    return MINTED.sub("s-aaaa-MINTED", text)


def _rows_after(home, before):
    rows = []
    for fact in read_facts(home):
        if fact.id in before or fact.kind in ("router.renewed", "machines.name"):
            continue
        ident = MINTED.sub("s-aaaa-MINTED", fact.id)
        rows.append((fact.kind, ident, _normalize(fact.data)))
    rows.sort()
    return rows


def _run(root, monkeypatch, compact, started, before_holder):
    from brr.loom.runtime import threads
    for cache in (threads._MAIN, threads._ROWS, lifecycle._MAIN_TREES,
                  lifecycle._MAIN_SNAPSHOTS, lifecycle._READMES, loom._RENDERS):
        cache.clear()
    home = Home(root, install="aaaa")
    _patches(monkeypatch, started)
    router = Router(home)
    if compact:
        shared = load_shared(home)
        facts = router.begin_tick(shared)
        before = {f.id for f in LedgerReader().now(home)}
        # Any full-ledger read during the compact route raises.
        from brr.loom.runtime import ledger as ledger_mod
        real_scan = LedgerReader._scan
        real_reads = [(mod, mod.read_facts) for mod in (loom, ledger_mod)]

        def forbidden_scan(*a, **k):
            raise FullRead("full ledger scan during compact route")

        monkeypatch.setattr(LedgerReader, "_scan", forbidden_scan)
        for mod, _real in real_reads:
            monkeypatch.setattr(mod, "read_facts", forbidden_scan)
        try:
            out = router.route(facts, {}, ("fake", "echo"))
        finally:
            monkeypatch.setattr(LedgerReader, "_scan", real_scan)
            for mod, real in real_reads:
                monkeypatch.setattr(mod, "read_facts", real)
        assert isinstance(out, SharedFacts)
        state = out.router.fold_state()
    else:
        facts = router.reader.refresh(home)
        facts = router.begin_tick(facts)
        before = {f.id for f in LedgerReader().now(home)}
        out = router.route(facts, {}, ("fake", "echo"))
        state = out.reducer.state
    holder = {k: (MINTED.sub("s-aaaa-MINTED", v[0]), int(v[1])) for k, v in state.holder.items()}
    return _rows_after(home, before), started, holder


def _compare(tmp_path, monkeypatch, tail=False):
    seed = _home(tmp_path, "seed")
    tip = _seed(seed)
    Checkpointer(seed).step(force=True)
    if tail:
        _tail(seed, tip)
    oracle_root, compact_root = tmp_path / "oracle", tmp_path / "compact"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)
    a_started, b_started = [], []
    a_rows, a_calls, a_holder = _run(oracle_root, monkeypatch, False, a_started, None)
    b_rows, b_calls, b_holder = _run(compact_root, monkeypatch, True, b_started, None)
    assert b_rows == a_rows
    assert [(c[0], c[2], c[3], c[4], c[5]) for c in b_calls] == [
        (c[0], c[2], c[3], c[4], c[5]) for c in a_calls]
    assert b_holder == a_holder
    return a_rows, a_calls


def test_route_outcomes_from_shared_state_equal_full_replay(tmp_path, monkeypatch):
    rows, calls = _compare(tmp_path, monkeypatch)
    kinds = {kind for kind, _id, _data in rows}
    ids = {ident for _kind, ident, _data in rows}
    assert "lease:work:1:s-aaaa-MINTED" in ids and "lease:other:2:s-aaaa-MINTED" in ids
    assert "lease:retry:1:s-aaaa-MINTED" in ids
    # The silent peer's holder on "old" was released, its attempt ended and drained.
    assert {"released:old:1:s-bbbb-9", "attempt.ended:s-bbbb-9:1", "port.drained:s-bbbb-9:1"} <= ids
    # The standing wake word put the chosen body on work's lease.
    work = [json.loads(data) for kind, ident, data in rows if ident == "lease:work:1:s-aaaa-MINTED"][0]
    assert work["body_source"] == "wake word" and work.get("wake_letter") == "loom/wake-old"
    assert not any(ident.startswith("lease:blocked:") or ident.startswith("lease:auth:")
                   for ident in ids)
    assert any(kind == "lease" for kind in kinds)
    assert any(kind == "letter.disposed" for kind in kinds)  # unroutable ghost
    assert any(kind == "lease" for kind, ident, data in rows if ident == "lease:other:2:s-aaaa-MINTED")


def test_route_outcomes_after_restart_with_tail_equal_full_replay(tmp_path, monkeypatch):
    rows, calls = _compare(tmp_path, monkeypatch, tail=True)
    ids = {ident for _kind, ident, _data in rows}
    assert "lease:other:2:s-aaaa-MINTED" in ids
    assert not any(ident.startswith("lease:retry:") for ident in ids)
    retired = [data for kind, ident, data in rows if ident == "lease:other:2:s-aaaa-MINTED"]
    assert retired and "s-aaaa-prev" in json.loads(retired[0]).get("parent", "")


# ------------------------------------------------------------ real start safety

def _start_home(tmp_path):
    home = _home(tmp_path, "seed")
    for name in ("work", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    _add(home, "letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                          "body": "please do it", "budget": 100}, by="person:p-ann")
    Checkpointer(home).step(force=True)
    return home


def _start_run(root, monkeypatch, compact, compete):
    from types import SimpleNamespace
    import os
    from brr.loom.runtime import ledger as ledger_mod
    from brr.loom.runtime import threads, usage
    for cache in (threads._MAIN, threads._ROWS, lifecycle._MAIN_TREES,
                  lifecycle._MAIN_SNAPSHOTS, lifecycle._READMES, loom._RENDERS):
        cache.clear()
    home = Home(root, install="aaaa")
    launches, injected = [], []

    def spawn(room, argv, shell, thread, tank="plan"):
        launches.append((shell, thread, tank))
        return SimpleNamespace(pid=4242), open(os.devnull, "ab")

    monkeypatch.setattr(loom, "_spawn", spawn)
    monkeypatch.setattr(loom, "_ps_field", lambda pid, field: "")
    from brr.loom.runtime import entry
    monkeypatch.setattr(entry, "sound", lambda: True)
    monkeypatch.setattr(entry, "ensure", lambda: None)
    monkeypatch.setattr(usage, "_refresh", lambda *a, **k: None)
    monkeypatch.setattr(adapters, "repos", lambda text, home=None: [])
    monkeypatch.setattr(repos, "require_body_author", lambda home: None)
    monkeypatch.setattr(loom, "_policy", lambda home, thread: "")
    real_record = loom._record

    def record(h, kind, data, fact_id):
        fact = real_record(h, kind, data, fact_id)
        if kind == "lease" and data.get("thread") == "work" and not injected and compete:
            injected.append(True)
            strand, gen = data["strand"], data["gen"]
            ledger_mod.append(h, Fact(kind="released", by=f"loom:{h.install_id()}",
                                      id=f"released:work:{gen}",
                                      data={"thread": "work", "strand": strand, "gen": gen}))
            if compete == "replacement":
                ledger_mod.append(h, Fact(kind="lease", by=f"loom:{h.install_id()}",
                    id=f"lease:work:{gen + 1}",
                    data={"thread": "work", "strand": "s-bbbb-repl", "gen": gen + 1,
                          "router_gen": data.get("router_gen"), "install": "bbbb",
                          "shell": "fake", "core": "echo", "repos": []}))
        return fact

    monkeypatch.setattr(loom, "_record", record)
    router = Router(home)
    bodies = {}
    if compact:
        shared = load_shared(home)
        facts = router.begin_tick(shared)
        before = {f.id for f in ledger_mod.read_facts(home)}
        real_scan = LedgerReader._scan
        real_reads = [(mod, mod.read_facts) for mod in (loom, ledger_mod)]

        def forbidden(*a, **k):
            raise FullRead("full ledger read during compact route")

        monkeypatch.setattr(LedgerReader, "_scan", forbidden)
        for mod, _real in real_reads:
            monkeypatch.setattr(mod, "read_facts", forbidden)
        try:
            out = router.route(facts, bodies, ("fake", "echo"))
        finally:
            monkeypatch.setattr(LedgerReader, "_scan", real_scan)
            for mod, real in real_reads:
                monkeypatch.setattr(mod, "read_facts", real)
        state = out.router.fold_state()
        meta = {"advances": out.advances, "fallbacks": out.fallback_scans}
    else:
        facts = router.reader.refresh(home)
        facts = router.begin_tick(facts)
        before = {f.id for f in ledger_mod.read_facts(home)}
        out = router.route(facts, bodies, ("fake", "echo"))
        state = out.reducer.state
        meta = {}
    holder = {k: (MINTED.sub("s-aaaa-MINTED", v[0]), int(v[1])) for k, v in state.holder.items()}
    volatile = {"boundary_at", "arrival_at", "seconds", "previous_gap"}

    def strip(value):
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if k not in volatile}
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    rows = _rows_after(home, before)
    # _rows_after normalizes data; also drop wall-clock fields the waits record.
    rows = sorted((kind, MINTED.sub("s-aaaa-MINTED", ident),
                   json.dumps(strip(json.loads(data)), sort_keys=True))
                  for kind, ident, data in rows)
    return rows, launches, holder, meta, len(bodies)


def _check_start(tmp_path, monkeypatch, compete):
    seed = _start_home(tmp_path)
    oracle_root, compact_root = tmp_path / "oracle", tmp_path / "compact"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)
    a = _start_run(oracle_root, monkeypatch, False, compete)
    b = _start_run(compact_root, monkeypatch, True, compete)
    assert b[0] == a[0], "ledger rows written by route+start differ"
    assert b[1] == a[1], "spawned bodies differ"
    assert b[2] == a[2], "final holders differ"
    return a, b


def test_real_start_launches_once_in_control_without_full_scan(tmp_path, monkeypatch):
    (a_rows, a_launch, a_holder, _a_meta, a_bodies), (b_rows, b_launch, b_holder, b_meta, b_bodies) = (
        _check_start(tmp_path, monkeypatch, None))
    assert a_launch == [("fake", "work", "plan")] and b_launch == a_launch
    assert a_bodies == 1 and b_bodies == 1
    kinds = {kind for kind, _id, _data in b_rows}
    assert {"lease", "body.started", "shown"} <= kinds
    # The compact start advanced from the ledger tail; it never read the whole ledger.
    assert b_meta["advances"] >= 1 and b_meta["fallbacks"] == 0


@pytest.mark.parametrize("compete", ["release", "replacement"])
def test_real_start_rechecks_holder_under_lock_and_does_not_launch_stale(tmp_path, monkeypatch, compete):
    (a_rows, a_launch, a_holder, _a_meta, a_bodies), (b_rows, b_launch, b_holder, b_meta, b_bodies) = (
        _check_start(tmp_path, monkeypatch, compete))
    # A release or replacement lease committed after route selection is seen before
    # the launch: neither build starts a body, and the competitor wins the holder.
    assert a_launch == [] and b_launch == []
    assert a_bodies == 0 and b_bodies == 0
    assert not any(kind.startswith("body.") for kind, _id, _data in b_rows)
    assert b_holder == a_holder
    if compete == "release":
        assert "work" not in b_holder
    else:
        assert b_holder.get("work") == ("s-bbbb-repl", 2)
    assert b_meta["advances"] >= 1 and b_meta["fallbacks"] == 0
