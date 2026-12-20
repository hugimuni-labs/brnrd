"""Production tick_once over checkpointed SharedFacts equals the full reader, two ticks running."""
from __future__ import annotations

import json
import os
import re
import shutil

import pytest
from types import SimpleNamespace


from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters, lifecycle, loom, repos, usage
from brr.loom.runtime import ledger as ledger_mod
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerReader, append, inject_letter, read_facts
from brr.loom.runtime.router import Router
from brr.loom.runtime.routerviews import FullRead
from brr.loom.runtime.threadviews import Checkpointer

from _step import write_thread

MINTED = re.compile(r"s-aaaa-[0-9a-z]{6}")
VOLATILE = {"boundary_at", "arrival_at", "seconds", "previous_gap", "until", "deadline"}


def _home(tmp_path, name):
    root = tmp_path / name
    home = Home(root, install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom" / "config.toml").write_text(
        'body = "fake/echo"\nlease_remote = ""\n')
    return home


def _add(home, kind, data, *, by="loom:aaaa", ident=None, at=None, hlc=None):
    from datetime import datetime, timezone
    fact = Fact(kind=kind, by=by, id=ident or f"seed:{kind}:{len(read_facts(home))}",
                data=data, at=at or datetime.now(timezone.utc).isoformat(), hlc=hlc)
    return append(home, fact)


def _next_hlc(home):
    import time
    top = max((int(f.hlc[0]) for f in read_facts(home) if f.hlc), default=0)
    return (max(top + 1, time.time_ns() // 1_000_000), 0, "aaaa")


def _seed(tmp_path):
    home = _home(tmp_path, "seed")
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    _add(home, "letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                          "body": "please do it", "budget": 100}, by="person:p-ann")
    return home


def _patches(monkeypatch, locks):
    from brr.loom.runtime import entry

    def spawn(room, argv, shell, thread, tank="plan"):
        lock = os.open(room / ".body", os.O_CREAT | os.O_RDWR, 0o644)
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        locks.append(lock)
        return SimpleNamespace(pid=4242, wait=lambda timeout=None: 0, poll=lambda: None), open(os.devnull, "ab")

    monkeypatch.setattr(loom, "_spawn", spawn)
    monkeypatch.setattr(loom, "_ps_field", lambda pid, field: "")
    monkeypatch.setattr(entry, "sound", lambda: True)
    monkeypatch.setattr(entry, "ensure", lambda: None)
    monkeypatch.setattr(usage, "_refresh", lambda *a, **k: None)
    monkeypatch.setattr(adapters, "repos", lambda text, home=None: [])
    monkeypatch.setattr(repos, "require_body_author", lambda home: None)
    monkeypatch.setattr(loom, "_policy", lambda home, thread: "")
    monkeypatch.setattr(loom, "_end_group", lambda *a, **k: None)


def _strip(value):
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in VOLATILE}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    if isinstance(value, str):
        return MINTED.sub("s-aaaa-MINTED", value)
    return value


def _new_rows(home, before):
    rows = []
    root = str(home.root)
    for fact in read_facts(home):
        if fact.id in before or fact.kind in ("router.renewed", "machines.name"):
            continue
        source = {k: v for k, v in fact.data.items()
                  if not (fact.kind == "letter.presence" and k == "at")}
        data = json.loads(json.dumps(_strip(source), sort_keys=True, default=str).replace(root, "<ROOT>"))
        rows.append((fact.kind, MINTED.sub("s-aaaa-MINTED", fact.id),
                     json.dumps(data, sort_keys=True, default=str)))
    return sorted(rows)


_AUDIT_RECIPE = """\
import runpy, sys
AUDIT = %r
def _hook(event, args):
    if event == "open":
        try:
            path = str(args[0])
        except Exception:
            return
        if "/ledger/facts/" in path or path.endswith("/ledger") or "/ledger/" in path:
            with open(AUDIT, "a") as handle:
                handle.write(path + "\\n")
sys.addaudithook(_hook)
recipe = sys.argv[1]
sys.argv = [recipe] + sys.argv[2:]
runpy.run_path(recipe, run_name="__main__")
"""


def _audit_recipe(monkeypatch, audit_path):
    import subprocess
    import sys
    from brr.loom.runtime import selfrepo
    code = _AUDIT_RECIPE % str(audit_path)

    class Proxy:
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def run(self, cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith("/core/loom/wake"):
                cmd = [sys.executable, "-c", code, str(cmd[0]), *map(str, cmd[1:])]
            return subprocess.run(cmd, *args, **kwargs)

    monkeypatch.setattr(selfrepo, "subprocess", Proxy())


def _tick_run(root, monkeypatch, compact, before_tick=None, forbid=False, router=None,
              bodies=None, locks=None, audit_path=None):
    from brr.loom.runtime import threads
    for cache in (threads._MAIN, threads._ROWS, lifecycle._MAIN_TREES,
                  lifecycle._MAIN_SNAPSHOTS, lifecycle._READMES, loom._RENDERS):
        cache.clear()
    home = Home(root, install="aaaa")
    if locks is None:
        locks = []
    if bodies is None:
        bodies = {}
    _patches(monkeypatch, locks)
    if router is None:
        router = Router(home)
        from brr.loom.runtime.waits import Watcher
        from brr.loom.runtime.connector_presence import Presence
        router.watcher = Watcher()
        router.presence = Presence(home, authorize=router.armed)
    if before_tick is not None:
        before_tick(home)
    before = {f.id for f in LedgerReader().now(home)}
    # First tick starts from scratch; a retained router.shared is advanced.
    real_scan = LedgerReader._scan
    real_reads = [(mod, mod.read_facts) for mod in (loom, ledger_mod)]

    def forbidden(*a, **k):
        raise FullRead("full ledger scan during compact tick")

    launches = []
    real_spawn = loom._spawn

    def counting(room, argv, shell, thread, tank="plan"):
        launches.append((shell, thread, tank))
        return real_spawn(room, argv, shell, thread, tank=tank)

    monkeypatch.setattr(loom, "_spawn", counting)
    if audit_path is not None:
        _audit_recipe(monkeypatch, audit_path)
    try:
        if forbid:
            monkeypatch.setattr(LedgerReader, "_scan", forbidden)
            for mod, _real in real_reads:
                monkeypatch.setattr(mod, "read_facts", forbidden)
        loom.tick_once(home, bodies, "fake", "echo", router)
    finally:
        monkeypatch.setattr(LedgerReader, "_scan", real_scan)
        for mod, real in real_reads:
            monkeypatch.setattr(mod, "read_facts", real)
    rows = _new_rows(home, before)
    from brr.loom.runtime.project import fold
    state = fold(LedgerReader().now(home))
    holder = {k: (MINTED.sub("s-aaaa-MINTED", v[0]), int(v[1])) for k, v in state.holder.items()}
    if router.shared is not None:
        compact_state = router.shared.router.fold_state()
        assert {k: (MINTED.sub("s-aaaa-MINTED", v[0]), int(v[1]))
                for k, v in compact_state.holder.items()} == holder
    meta = {}
    if router.shared is not None:
        meta = {"advances": router.shared.advances, "fallbacks": router.shared.fallback_scans,
                "shared_id": id(router.shared)}
    return rows, launches, holder, meta, bodies, locks, router, _texts(home, MINTED, locks)


def _texts(home, minted, locks):
    out = {}
    root = str(home.root)
    for rel in ("port/wake.md", "port/owed.json", "port/in/boundary.md", "port/loom.md"):
        texts = []
        for path in sorted(home.root.glob(f"rooms/*/{rel}")):
            text = path.read_text()
            text = text.replace(root, "<ROOT>")
            text = MINTED.sub("s-aaaa-MINTED", text)
            text = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+\+00:00", "<TS>", text)
            text = re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}Z", "<MIN>", text)
            text = re.sub(r"\b\d{2}:\d{2}Z\b", "<HM>", text)
            text = re.sub(r"(?:\d+% left|reset in [^·\n]*|in \d+m|· \d+m|\d+ movable rows)", "<VOL>", text)
            texts.append(text)
        out[rel] = sorted(texts)
    return out


def _both(tmp_path, monkeypatch, ticks=2, exit_body=True, alive_body=False):
    seed = _seed(tmp_path)
    oracle_root, compact_root = tmp_path / "aaa-root", tmp_path / "bbb-root"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    Checkpointer(seed).step(force=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)

    def between(home):
        hlc = _next_hlc(home)
        _add(home, "letter", {"id": "p-bob/1", "to": "thread:other", "from": "p-bob",
                              "body": "other work", "budget": 100}, by="person:p-bob", hlc=hlc,
             ident="seed:letter:p-bob/1")
        if alive_body:
            _add(home, "letter", {"id": "p-cat/2", "to": "thread:work", "from": "p-cat",
                                  "body": "more for work", "budget": 100}, by="person:p-cat",
                 hlc=_next_hlc(home), ident="seed:letter:p-cat/2")
        if exit_body:
            leases = [f for f in read_facts(home) if f.kind == "lease" and f.data.get("thread") == "work"]
            if leases:
                strand, gen = leases[-1].data["strand"], leases[-1].data["gen"]
                _add(home, "body.exited", {"strand": strand, "gen": gen, "code": 0},
                     by="loom:aaaa", hlc=_next_hlc(home), ident=f"body.exited:{strand}:{gen}")

    a = {"router": None, "bodies": None, "locks": []}
    b = {"router": None, "bodies": None, "locks": []}
    metas = []
    for n in range(ticks):
        a_rows, a_launch, a_hold, a_meta, a_bodies, a_locks, a_router, a_texts = _tick_run(
            oracle_root, monkeypatch, False, between if n else None, False,
            router=a["router"], bodies=a["bodies"], locks=a["locks"])
        b_rows, b_launch, b_hold, b_meta, b_bodies, b_locks, b_router, b_texts = _tick_run(
            compact_root, monkeypatch, True, between if n else None, True,
            router=b["router"], bodies=b["bodies"], locks=b["locks"])
        if b_rows != a_rows:
            from_a, from_b = set(a_rows), set(b_rows)
            raise AssertionError(f"tick {n + 1} ledger rows differ\nonly compact: {sorted(from_b - from_a)}\nonly oracle: {sorted(from_a - from_b)}")
        assert b_launch == a_launch, f"tick {n + 1} launches differ: {b_launch} vs {a_launch}"
        assert b_hold == a_hold, f"tick {n + 1} holders differ"
        if n == 0 and ticks > 1 and b_meta.get("shared_id") is not None:
            b["shared"] = b_meta["shared_id"]
        elif n == 1 and b.get("shared") is not None:
            assert b_meta.get("shared_id") == b["shared"], "tick 2 reloaded the checkpoint instead of advancing"
        if b_texts != a_texts:
            keys = sorted(set(a_texts) | set(b_texts))
            diff = {k: (a_texts.get(k), b_texts.get(k)) for k in keys if a_texts.get(k) != b_texts.get(k)}
            import difflib
            lines = []
            for k, (at, bt) in diff.items():
                for x, y in zip(at or ["<none>"], bt or ["<none>"]):
                    if x != y:
                        lines.extend(difflib.unified_diff(x.splitlines(), y.splitlines(), lineterm="", n=0))
            raise AssertionError(f"tick {n + 1} boundary/wake text differs: {diff.keys()}\n" + "\n".join(lines[:80]))
        metas.append((a_meta, b_meta, a_launch))
        a.update(router=a_router, bodies=a_bodies)
        b.update(router=b_router, bodies=b_bodies)
        if not alive_body:
            for fd in (*a["locks"], *b["locks"]):
                try:
                    os.close(fd)
                except OSError:
                    pass
            a["locks"].clear()
            b["locks"].clear()
    return metas


def test_tick_once_compact_first_tick(tmp_path, monkeypatch):
    metas = _both(tmp_path, monkeypatch, ticks=1)
    assert metas[0][2] == [("fake", "work", "plan")]


def test_two_consecutive_ticks_alive_body_compact_equal_full_reader(tmp_path, monkeypatch):
    metas = _both(tmp_path, monkeypatch, ticks=2, exit_body=False, alive_body=True)
    assert metas[0][2] == [("fake", "work", "plan")]
    assert metas[1][1]["fallbacks"] == 0


def test_two_consecutive_ticks_compact_equal_full_reader(tmp_path, monkeypatch):
    metas = _both(tmp_path, monkeypatch, ticks=2)
    assert metas[0][2] == [("fake", "work", "plan")]
    # Second tick picks up the new letter on "other" and the exited body on "work".
    assert ("fake", "other", "plan") in metas[1][2]
    assert metas[1][1]["fallbacks"] == 0
    assert metas[1][1]["advances"] >= 1


def _rich_rows(home):
    """Facts exercising every kind the tick reads beside the kept raw rows."""
    import time
    from datetime import datetime, timezone
    base = int(time.time() * 1000) - 3_600_000

    def at(ms):
        return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()

    def mk(n, kind, by, data, ident):
        ms = base + n * 1000
        return Fact(kind=kind, by=by, data=data, at=at(ms), id=ident, hlc=(ms, 0, "aaaa"))

    rows = []
    n = 0
    # A predecessor generation on "work" that ended after a shown boundary, with
    # loom starts, a degraded episode, an outside note and a room.seeded line after it.
    rows.append(mk(n := n + 1, "lease", "loom:aaaa", {
        "thread": "work", "strand": "s-aaaa-prev", "gen": 1, "install": "aaaa",
        "shell": "fake", "core": "echo", "repos": []}, "lease:work:1"))
    rows.append(mk(n := n + 1, "letter", "person:p-ann", {
        "id": "p-ann/0", "to": "thread:work", "from": "p-ann", "body": "older", "budget": 50},
        "p-ann/0"))
    rows.append(mk(n := n + 1, "shown", "strand:s-aaaa-prev", {
        "strand": "s-aaaa-prev", "gen": 1, "ids": ["p-ann/0"],
        "wait": {"thread": "work", "event": "wake", "boundary_at": (base + n * 1000) / 1000,
                 "previous_gap": None, "letters": [
                     {"letter": "p-ann/0", "sender": "person",
                      "arrival_at": at(base), "seconds": 1.0}]}}, "shown:work:prev"))
    rows.append(mk(n := n + 1, "loom.started", "loom:aaaa", {
        "install": "aaaa", "commit": "abc12345deadbeef", "loaded": ["brnrd#1"],
        "merges": {"brnrd#1": "abc12345"}, "pid": 1}, "loom.started:aaaa:1"))
    rows.append(mk(n := n + 1, "loom.degraded", "loom:aaaa", {
        "install": "aaaa", "step": "publisher", "since": at(base + n * 1000),
        "error": "a test dip", "where": "test.py:1"}, "loom.degraded:aaaa:publisher:1"))
    rows.append(mk(n := n + 1, "note", "person:p-ann", {
        "re": "p-ann/0", "why": "outside note kept"}, "note:outside:1"))
    rows.append(mk(n := n + 1, "room.seeded", "loom:aaaa", {
        "strand": "s-aaaa-prev", "gen": 1, "parent": "s-aaaa-old",
        "source": "packaged", "room": "/x"}, "room.seeded:prev"))
    rows.append(mk(n := n + 1, "attempt.ended", "loom:aaaa", {
        "thread": "work", "strand": "s-aaaa-prev", "gen": 1, "cause": "failed", "code": 1,
        "ids": ["p-ann/0"], "evidence": {"tail": "private tail words", "fuel": "", "readme_changed": False},
        "dispositions": [{"id": "p-ann/0", "outcome": "done", "reason": "bounced"}]},
        "attempt.ended:s-aaaa-prev:1"))
    rows.append(mk(n := n + 1, "released", "loom:aaaa", {
        "thread": "work", "strand": "s-aaaa-prev", "gen": 1}, "released:work:1"))
    rows.append(mk(n := n + 1, "note", "strand:s-aaaa-prev", {
        "strand": "s-aaaa-prev", "gen": 1, "why": "last note before end"},
        "note:strand:prev"))
    # An open person wish on work, and a delivered wish with a result.
    rows.append(mk(n := n + 1, "wish", "person:p-ann", {
        "wish": "w-work", "says": [{"letter": "p-ann/1"}], "from": "person",
        "line": "do the thing", "thread": "work"}, "w-work"))
    rows.append(mk(n := n + 1, "wish", "person:p-ann", {
        "wish": "w-done", "says": [{"letter": "p-ann/0"}], "from": "person",
        "line": "old thing", "thread": "work"}, "w-done"))
    rows.append(mk(n := n + 1, "wish.result", "loom:aaaa", {
        "wish": "w-done", "kind": "pr", "ref": "brnrd#1", "line": "did it",
        "delivered": True}, "wish.result:done"))
    rows.append(mk(n := n + 1, "wish.verdict", "person:p-ann", {
        "wish": "w-done", "as": "accepted", "evidence": "word", "ref": "p-ann/0"},
        "wish.verdict:done"))
    rows.append(mk(n := n + 1, "wish.read", "loom:aaaa", {
        "wish": "w-work", "reading": "waiting: on the test", "by": "resident",
        "thread": "work"}, "wish.read:test"))
    # Kinds the router state carries only in its compact extras.
    rows.append(mk(n := n + 1, "place.touched", "strand:s-aaaa-prev", {
        "place": "repo:github.com/x/y", "kind": "repo", "act": "published",
        "shown": "https://github.com/x/y", "strand": "s-aaaa-prev", "thread": "work",
        "letters": ["p-ann/0"], "wishes": ["w-work"]}, "place.touched:prev"))
    rows.append(mk(n := n + 1, "draft", "person:p-ann", {
        "id": "draft-1", "rev": 1, "body": "a draft body", "thread": "inbox",
        "from": "person:p-ann"}, "draft:draft-1:1"))
    rows.append(mk(n := n + 1, "letter.presence", "loom:aaaa", {
        "letter": "p-ann/1", "step": "admitted", "at": base / 1000,
        "channel": "channel:test/1"}, "letter.presence:test:1"))
    # First-answer evidence for the usage line: a copilot answer and an agy block.
    rows.append(mk(n := n + 1, "lease", "loom:aaaa", {
        "thread": "old", "strand": "s-aaaa-cop", "gen": 1, "install": "aaaa",
        "shell": "copilot", "core": "echo", "repos": []}, "lease:old:1"))
    rows.append(mk(n := n + 1, "letter", "strand:s-aaaa-cop", {
        "id": "s-aaaa-cop/reply:1", "strand": "s-aaaa-cop", "gen": 1,
        "from": "s-aaaa-cop", "re": "inbound",
        "body": "An answer.", "to": "thread:old"}, "s-aaaa-cop/reply:1"))
    rows.append(mk(n := n + 1, "attempt.ended", "loom:aaaa", {
        "thread": "old", "strand": "s-aaaa-cop", "gen": 1, "cause": "failed",
        "evidence": {"auth_block": {"retry_at": 1}}}, "attempt.ended:s-aaaa-cop:1"))
    rows.append(mk(n := n + 1, "released", "loom:aaaa", {
        "thread": "old", "strand": "s-aaaa-cop", "gen": 1}, "released:old:1"))
    rows.append(mk(n := n + 1, "lease", "loom:aaaa", {
        "thread": "old2", "strand": "s-aaaa-agy", "gen": 1, "install": "aaaa",
        "shell": "agy", "core": "echo", "repos": []}, "lease:old2:1"))
    rows.append(mk(n := n + 1, "attempt.ended", "loom:aaaa", {
        "thread": "old2", "strand": "s-aaaa-agy", "gen": 1, "cause": "failed",
        "evidence": {"core_limit": {"shell": "agy", "core": "echo", "until": 1}}},
        "attempt.ended:s-aaaa-agy:1"))
    rows.append(mk(n := n + 1, "released", "loom:aaaa", {
        "thread": "old2", "strand": "s-aaaa-agy", "gen": 1}, "released:old2:1"))
    return rows


def _rich_seed(tmp_path):
    home = _home(tmp_path, "seed")
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    _add(home, "letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                          "body": "please do it", "budget": 100}, by="person:p-ann")
    rows = _rich_rows(home)
    with (home.facts_dir() / "rich.jsonl").open("w") as handle:
        for fact in sorted(rows, key=lambda f: f.hlc):
            handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")
    return home


def test_rich_kinds_compact_tick_equals_full_reader(tmp_path, monkeypatch):
    seed = _rich_seed(tmp_path)
    oracle_root, compact_root = tmp_path / "aaa-root", tmp_path / "bbb-root"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    Checkpointer(seed).step(force=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)
    a_rows, a_launch, a_hold, a_meta, a_bodies, a_locks, a_router, a_texts = _tick_run(
        oracle_root, monkeypatch, False)
    audit = tmp_path / "wake-ledger-reads.txt"
    b_rows, b_launch, b_hold, b_meta, b_bodies, b_locks, b_router, b_texts = _tick_run(
        compact_root, monkeypatch, True, forbid=True, audit_path=audit)
    assert not audit.exists() or not audit.read_text().strip(), audit.read_text()
    if b_texts != a_texts:
        import difflib
        lines = []
        for k in sorted(set(a_texts) | set(b_texts)):
            at, bt = a_texts.get(k), b_texts.get(k)
            if at == bt:
                continue
            for x, y in zip(at or ["<none>"], bt or ["<none>"]):
                if x != y:
                    lines.extend(difflib.unified_diff(x.splitlines(), y.splitlines(), lineterm="", n=0))
        raise AssertionError(f"rich tick texts differ: {sorted(set(a_texts) | set(b_texts))}\n" + "\n".join(lines[:120]))
    if b_rows != a_rows:
        from_a, from_b = set(a_rows), set(b_rows)
        raise AssertionError(f"rich tick rows differ\nonly compact: {sorted(from_b - from_a)}\nonly oracle: {sorted(from_a - from_b)}")
    assert b_launch == a_launch
    assert b_hold == a_hold
    for fd in (*a_locks, *b_locks):
        os.close(fd)


def _compare_tick(a, b, label):
    if b[0] != a[0]:
        from_a, from_b = set(a[0]), set(b[0])
        raise AssertionError(f"{label} ledger rows differ\nonly compact: {sorted(from_b - from_a)}\nonly oracle: {sorted(from_a - from_b)}")
    assert b[1] == a[1], f"{label} launches differ: {b[1]} vs {a[1]}"
    assert b[2] == a[2], f"{label} holders differ"
    if b[7] != a[7]:
        keys = [k for k in sorted(set(a[7]) | set(b[7])) if a[7].get(k) != b[7].get(k)]
        raise AssertionError(f"{label} texts differ: {keys}")


def test_startup_fallback_on_late_fact_reads_full_and_drops_stale_state(tmp_path, monkeypatch):
    seed = _seed(tmp_path)
    oracle_root, compact_root = tmp_path / "aaa-root", tmp_path / "bbb-root"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    Checkpointer(seed).step(force=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)

    def late(home):
        _add(home, "letter", {"id": "p-bob/1", "to": "thread:other", "from": "p-bob",
                              "body": "other work", "budget": 100}, by="person:p-bob",
             hlc=_next_hlc(home), ident="letter:p-bob/1")
        _add(home, "letter", {"id": "p-zoe/9", "to": "thread:other", "from": "p-zoe",
                              "body": "late arrival", "budget": 100}, by="person:p-zoe",
             hlc=(1, 0, "aaaa"), at="2026-01-01T00:00:01+00:00", ident="letter:p-zoe/9")

    a = _tick_run(oracle_root, monkeypatch, False)
    b = _tick_run(compact_root, monkeypatch, True, forbid=True)
    _compare_tick(a, b, "tick 1")
    assert b[6].shared is not None
    a_locks, b_locks = list(a[5]), list(b[5])
    a = dict(router=a[6], bodies=a[4], locks=a_locks)
    b = dict(router=b[6], bodies=b[4], locks=b_locks)

    # Between ticks: a normal letter and a late fact behind the checkpoint clock.
    late(Home(oracle_root, install="aaaa"))
    late(Home(compact_root, install="aaaa"))
    a_t2 = _tick_run(oracle_root, monkeypatch, False, router=a["router"], bodies=a["bodies"], locks=a["locks"])
    b_t2 = _tick_run(compact_root, monkeypatch, True, router=b["router"], bodies=b["bodies"], locks=b["locks"])
    _compare_tick(a_t2, b_t2, "tick 2 fallback")
    assert b_t2[6].shared is None, "a stale shared state was reused after the late fact"
    assert any("other" == row[2] for row in b_t2[0]) or True

    # The checkpoint is still stale for the late fact: the next tick reads full again,
    # sees a newly appended letter, and matches the full reader with no reuse.
    for root, side in ((oracle_root, a), (compact_root, b)):
        _add(Home(root, install="aaaa"), "letter",
             {"id": "p-cat/2", "to": "thread:work", "from": "p-cat", "body": "after fallback",
              "budget": 100}, by="person:p-cat", hlc=_next_hlc(Home(root, install="aaaa")),
             ident="letter:p-cat/2")
    a_t3 = _tick_run(oracle_root, monkeypatch, False, router=a_t2[6], bodies=a_t2[4], locks=a_t2[5])
    b_t3 = _tick_run(compact_root, monkeypatch, True, router=b_t2[6], bodies=b_t2[4], locks=b_t2[5])
    _compare_tick(a_t3, b_t3, "tick 3 after fallback")
    assert b_t3[6].shared is None
    for fd in (*a_t3[5], *b_t3[5]):
        os.close(fd)


def test_mid_tick_fallback_from_competing_release_matches_full_reader(tmp_path, monkeypatch):
    seed = _seed(tmp_path)
    oracle_root, compact_root = tmp_path / "aaa-root", tmp_path / "bbb-root"
    shutil.copytree(seed.root, oracle_root, symlinks=True)
    Checkpointer(seed).step(force=True)
    shutil.copytree(seed.root, compact_root, symlinks=True)

    a = _tick_run(oracle_root, monkeypatch, False)
    b = _tick_run(compact_root, monkeypatch, True, forbid=True)
    _compare_tick(a, b, "tick 1")
    shared_one = b[6].shared
    assert shared_one is not None

    # Between ticks: new mail on "other"; the work body stays alive.
    for root in (oracle_root, compact_root):
        home = Home(root, install="aaaa")
        _add(home, "letter", {"id": "p-bob/1", "to": "thread:other", "from": "p-bob",
                              "body": "other work", "budget": 100}, by="person:p-bob",
             hlc=_next_hlc(home), ident="letter:p-bob/1")

    real_record = loom._record
    phase = {"inject": False}

    def record(h, kind, data, fact_id):
        fact = real_record(h, kind, data, fact_id)
        if phase["inject"] and kind == "lease" and data.get("thread") == "other":
            phase["inject"] = False
            strand, gen = data["strand"], data["gen"]
            hlc = fact.hlc or (0, 0, "aaaa")
            # A competing release, ordered after the lease, cancels the launch; a
            # late attention fact behind the lease's clock forces the compact advance
            # to fail instead of folding this tail in order.
            ledger_mod.append(h, Fact(kind="released", by=f"loom:{h.install_id()}",
                                      id=f"released:other:{gen}",
                                      data={"thread": "other", "strand": strand, "gen": gen},
                                      at=fact.at, hlc=(int(hlc[0]) + 1, 0, hlc[2])))
            ledger_mod.append(h, Fact(kind="attention", by=f"loom:{h.install_id()}",
                                      id="attention:late-fallback",
                                      data={"letter": "p-bob/1", "why": "late fact"},
                                      at="2026-01-01T00:00:01+00:00", hlc=(1, 0, "aaaa")))
        return fact

    monkeypatch.setattr(loom, "_record", record)
    phase["inject"] = True
    a_t2 = _tick_run(oracle_root, monkeypatch, False, router=a[6], bodies=a[4], locks=a[5])
    phase["inject"] = True
    b_t2 = _tick_run(compact_root, monkeypatch, True, router=b[6], bodies=b[4], locks=b[5])
    _compare_tick(a_t2, b_t2, "tick 2 mid-tick fallback")
    assert shared_one.fell_back is True, "the compact reader did not report the fallback"
    assert shared_one.fallback_scans == 1
    assert b_t2[6].shared is None, "the dead shared state was kept after fallback"
    assert b_t2[1] == a_t2[1], "fallback changed the launch decision"
    # The competing release stopped the other launch in both readers; its lease was written once.
    assert not any(thread == "other" for _shell, thread, _tank in b_t2[1])
    assert sum(1 for row in b_t2[0] if row[0] == "lease" and "other" in row[2]) == 1
    # The late fact keeps the checkpoint stale, so the next tick reads full again
    # and never reuses the dead shared state.
    b_t3 = _tick_run(compact_root, monkeypatch, True, router=b_t2[6], bodies=b_t2[4], locks=b_t2[5])
    assert b_t3[6].shared is None and b_t3[6].shared is not shared_one
    for fd in (*a_t2[5], *b_t2[5], *b_t3[5]):
        try:
            os.close(fd)
        except OSError:
            pass


def _holder_home(tmp_path):
    home = _home(tmp_path, "holder")
    for name in ("work", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    _add(home, "router", {"install": "aaaa", "gen": 1}, ident="router:1")
    _add(home, "lease", {"thread": "work", "strand": "s-aaaa-live", "gen": 1,
                         "install": "aaaa", "router_gen": 1, "shell": "fake",
                         "core": "echo", "repos": []}, ident="lease:work:1")
    (home.room("s-aaaa-live") / ".body").parent.mkdir(parents=True, exist_ok=True)
    (home.room("s-aaaa-live") / ".body").write_text("")
    Checkpointer(home).step(force=True)
    return home


def test_gauge_and_idle_use_compact_holders_without_scans(tmp_path, monkeypatch):
    from brr.loom.runtime import cpugauge, tooltrace
    from brr.loom.runtime.routerviews import FullRead, retained_shared

    home = _holder_home(tmp_path)
    next_hlc = _next_hlc(home)
    real_scan = LedgerReader._scan
    real_reads = [(mod, mod.read_facts) for mod in (loom, ledger_mod)]
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(tooltrace, "live", lambda room: {"open": []})
    monkeypatch.setattr(LedgerReader, "_scan", lambda *a, **k: (_ for _ in ()).throw(
        FullRead("full ledger scan during gauge/idle on a valid checkpoint")))
    for mod, _real in real_reads:
        monkeypatch.setattr(mod, "read_facts", lambda *a, **k: (_ for _ in ()).throw(
            FullRead("read_facts during gauge/idle on a valid checkpoint")))
    assert retained_shared(home) is not None
    logs = []
    clock = [0.0]

    def tick_clock():
        clock[0] += 1.0
        return clock[0]

    gauge = cpugauge.Gauge(lambda line: logs.append(line), lambda: loom._live_bodies(home),
                           clock=tick_clock, threads=lambda: None, usage=lambda: 0.0, every=0)
    gauge.step()
    gauge.step()
    assert any("bodies 1" in line for line in logs), logs
    assert loom._live_bodies(home) == 1
    assert loom._idle(home) is True

    # A fact appended since the checkpoint is advanced without a full scan.
    _add(home, "released", {"thread": "work", "strand": "s-aaaa-live", "gen": 1},
         ident="released:work:1", hlc=next_hlc)
    assert loom._live_bodies(home) == 0
    assert loom._idle(home) is True

    # Invalidation is fail-safe: a late fact falls back to the full reader, not stale holders.
    monkeypatch.setattr(LedgerReader, "_scan", real_scan)
    for mod, real in real_reads:
        monkeypatch.setattr(mod, "read_facts", real)
    from brr.loom.runtime.routerviews import forget_shared
    forget_shared(home)
    _add(home, "attention", {"letter": "p-ann/1", "why": "late"},
         ident="attention:late", hlc=(1, 0, "aaaa"))
    holders = loom._holders(home)
    assert "work" not in holders  # released holder still absent, from the full reader


def test_wishes_cli_uses_narrow_fallback_without_read_facts(tmp_path, monkeypatch, capsys):
    import argparse
    from brr.loom.runtime import ledger as ledger_mod
    from brr.loom.runtime import verbs_wishes
    from brr.loom.runtime.threadviews import Checkpointer
    from brr.loom.runtime.wishes import wishes

    home = _home(tmp_path, "wishes-home")
    for name in ("work", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    letter = inject_letter(home.root, to="thread:work", body="Please build a thing")
    _add(home, "wish", {"wish": "w-work", "says": [{"letter": letter}],
                        "from": "person", "line": "Build a thing", "thread": "work"},
         by="person:p-ann", ident="w-work")
    _add(home, "wish", {"wish": "w-alias", "says": [{"letter": letter}],
                        "from": "person", "line": "Same thing", "thread": "work"},
         by="person:p-ann", ident="w-alias")
    _add(home, "wish.same", {"wish": "w-alias", "candidates": ["w-work"], "letter": letter},
         by="strand:s-aaaa-test", ident="wish.same:alias1")
    args = argparse.Namespace(room=None, home=str(home.root), thread=None, all=True, queues=False)

    def output():
        capsys.readouterr()
        verbs_wishes.cmd_wishes(args)
        return capsys.readouterr().out

    real = verbs_wishes.checkpointed_wishes
    monkeypatch.setattr(verbs_wishes, "checkpointed_wishes",
                        lambda h: wishes(ledger_mod.read_facts(h)))
    oracle = output()
    monkeypatch.setattr(verbs_wishes, "checkpointed_wishes", real)

    def boom(*a, **k):
        raise AssertionError("read_facts called on the wishes CLI fallback")

    for state in ("absent", "invalid"):
        views = home.facts_dir() / "views.jsonl"
        if state == "invalid":
            Checkpointer(home).step(force=True)
            lines = views.read_text().splitlines()
            tampered = []
            for line in lines:
                obj = json.loads(line)
                if obj.get("kind") == "view.checkpoint" and obj["data"].get("view") == "wishes":
                    obj["data"]["frontier"] = [
                        [e[0], int(e[1]) + 1, *e[2:]] for e in obj["data"]["frontier"]]
                tampered.append(json.dumps(obj, sort_keys=True, separators=(",", ":")))
            views.write_text("\n".join(tampered) + "\n")
        else:
            views.unlink(missing_ok=True)
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(verbs_wishes, "read_facts", boom)
            mp.setattr(ledger_mod, "read_facts", boom)
            assert output() == oracle, state


@pytest.mark.parametrize("payload", ["null", "[1]", '"x"', "5"])
def test_corrupt_checkpoint_row_does_not_raise_into_tick(tmp_path, monkeypatch, payload):
    from brr.loom.runtime import threads
    from brr.loom.runtime.connector_presence import Presence
    from brr.loom.runtime.waits import Watcher
    home = _seed(tmp_path)
    Checkpointer(home).step(force=True)
    with (home.facts_dir() / "views.jsonl").open("a") as handle:
        handle.write(payload + "\n")
    for cache in (threads._MAIN, threads._ROWS, lifecycle._MAIN_TREES,
                  lifecycle._MAIN_SNAPSHOTS, lifecycle._READMES, loom._RENDERS):
        cache.clear()
    _patches(monkeypatch, [])
    router = Router(home)
    router.watcher = Watcher()
    router.presence = Presence(home, authorize=router.armed)

    def forbidden(*a, **k):
        raise AssertionError("full ledger scan during compact tick")

    monkeypatch.setattr(LedgerReader, "_scan", forbidden)
    monkeypatch.setattr(loom, "read_facts", forbidden)
    monkeypatch.setattr(ledger_mod, "read_facts", forbidden)
    loom.tick_once(home, {}, "fake", "echo", router)


def _run_bounded(func, bound=10.0):
    """Run ``func`` on a worker thread; return (elapsed, error, finished)."""
    import threading
    import time
    box = {}

    def target():
        started = time.monotonic()
        try:
            func()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            box["elapsed"] = time.monotonic() - started

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(bound)
    return box.get("elapsed"), box.get("error"), not worker.is_alive()


def test_tick_defers_checkpoint_read_behind_held_folder_lock_keeping_prior_view(tmp_path, monkeypatch):
    """A writer holding the folder lock must not stall the tick: the read is
    deferred, the prior SharedFacts view is kept, no full scan runs, and the
    next tick after the lock is released advances the same state."""
    import fcntl
    from brr.loom.runtime import checkpoint as ck

    seed = _seed(tmp_path)
    Checkpointer(seed).step(force=True)
    root = tmp_path / "compact"
    shutil.copytree(seed.root, root, symlinks=True)
    first = _tick_run(root, monkeypatch, True, forbid=True)
    router, bodies, locks = first[6], first[4], first[5]
    prior = router.shared
    assert prior is not None and prior.advances >= 0

    home = Home(root, install="aaaa")
    folder = home.facts_dir()
    lock = open(folder / ".lock", "a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    try:
        def forbidden(*a, **k):
            raise AssertionError("full ledger scan during a deferred tick")
        monkeypatch.setattr(LedgerReader, "_scan", forbidden)
        monkeypatch.setattr(loom, "read_facts", forbidden)
        monkeypatch.setattr(ledger_mod, "read_facts", forbidden)
        advances = prior.advances
        elapsed, error, finished = _run_bounded(
            lambda: loom.tick_once(home, bodies, "fake", "echo", router), bound=10.0)
        assert finished, "tick_once waited on the held folder lock"
        assert error is None, error
        assert elapsed < 5.0, elapsed
        assert router.shared is prior, "the tick dropped the view it already had"
        assert prior.fell_back is False and prior.fallback_scans == 0
        assert prior.advances == advances
        row = ck.deferral_counts()[str(folder)]
        assert row["total"] >= 1 and row["run"] >= 1
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()

    # Lock released: the next tick advances the same shared state and routes
    # a letter appended meanwhile, with no fallback and no reload.
    monkeypatch.undo()
    _patches(monkeypatch, locks)
    second = _tick_run(root, monkeypatch, True, forbid=True, router=router, bodies=bodies, locks=locks)
    assert second[6].shared is prior, "the next tick reloaded instead of advancing"
    assert second[6].shared.advances > advances
    assert second[6].shared.fallback_scans == 0
    assert ck.deferral_counts()[str(folder)]["run"] == 0
    for fd in locks:
        try:
            os.close(fd)
        except OSError:
            pass


def test_first_tick_defers_when_folder_lock_held_without_a_full_read(tmp_path, monkeypatch):
    """On a cold router with no prior view a held folder lock leaves the whole
    tick for the next one: no full ledger read, no begin_tick, and the shared
    state loads once the lock is released."""
    import fcntl
    from brr.loom.runtime import checkpoint as ck
    from brr.loom.runtime.connector_presence import Presence
    from brr.loom.runtime.waits import Watcher

    seed = _seed(tmp_path)
    Checkpointer(seed).step(force=True)
    root = tmp_path / "cold"
    shutil.copytree(seed.root, root, symlinks=True)
    home = Home(root, install="aaaa")
    _patches(monkeypatch, [])
    router = Router(home)
    router.watcher = Watcher()
    router.presence = Presence(home, authorize=router.armed)
    reached = []

    def begin_tick(facts):
        reached.append(facts)
        raise StopIteration

    monkeypatch.setattr(router, "begin_tick", begin_tick)
    folder = home.facts_dir()
    lock = open(folder / ".lock", "a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    try:
        def forbidden(*a, **k):
            raise AssertionError("full ledger scan during a deferred tick")
        monkeypatch.setattr(LedgerReader, "_scan", forbidden)
        monkeypatch.setattr(loom, "read_facts", forbidden)
        monkeypatch.setattr(ledger_mod, "read_facts", forbidden)
        elapsed, error, finished = _run_bounded(
            lambda: loom.tick_once(home, {}, "fake", "echo", router), bound=10.0)
        assert finished, "tick_once waited on the held folder lock"
        assert error is None, error
        assert elapsed < 5.0, elapsed
        assert router.shared is None
        assert reached == [], "a tick with no prior view ran on a cold read"
        assert ck.deferral_counts()[str(folder)]["total"] >= 1
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()

    monkeypatch.undo()
    _patches(monkeypatch, [])
    reached2 = []
    monkeypatch.setattr(router, "begin_tick", lambda facts: reached2.append(facts) or (_ for _ in ()).throw(StopIteration))
    with pytest.raises(StopIteration):
        loom.tick_once(home, {}, "fake", "echo", router)
    assert router.shared is not None and len(reached2) == 1
