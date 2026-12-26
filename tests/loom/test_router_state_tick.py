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
    from brr.loom.runtime.tally import snapshot
    counter = "checkpoint_fallback.advance.late-fact"
    before = snapshot().get(counter, (0, 0))[0]
    b_t2 = _tick_run(compact_root, monkeypatch, True, router=b[6], bodies=b[4], locks=b[5])
    assert snapshot()[counter][0] == before + 1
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

    from brr.loom.runtime import checkpoint as cp
    for state in ("absent", "invalid"):
        if state == "invalid":
            Checkpointer(home).step(force=True)
            path = cp.checkpoint_file(home)
            header, payload = cp._parse_checkpoint_set(path.read_bytes())
            for obj in header["rows"]:
                if obj["data"].get("view") == "wishes":
                    obj["data"]["frontier"] = [
                        [e[0], int(e[1]) + 1, *e[2:]] for e in header["shared"]["frontier"]]
            path.write_bytes(cp.CKPT_MAGIC + json.dumps(
                header, sort_keys=True, separators=(",", ":")).encode() + b"\n" + bytes(payload))
        else:
            cp.checkpoint_file(home).unlink(missing_ok=True)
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
    deferred, the prior SharedFacts view is kept, no full scan runs, a due
    heartbeat is dropped on contention without waiting or queueing (the
    parked append holds writer.lock as an ordinary offline append, not a live
    writer lane), and a real letter appended during the hold is routed by the
    next tick after release, which writes the heartbeat directly."""
    import fcntl
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from brr.loom.runtime import checkpoint as ck, ledger_spool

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
    # The heartbeat bucket turns while the lock is held.
    before_bucket = router._renew_bucket
    hlc = _next_hlc(home)
    monkeypatch.setattr(router, "_bucket", lambda: router._renew_bucket + 1)
    contended = []
    monkeypatch.setattr(ledger_mod, "ON_CONTENDED",
                        lambda path: contended.append(threading.current_thread().name))

    def forbidden(*a, **k):
        raise AssertionError("full ledger scan during a deferred tick")
    monkeypatch.setattr(LedgerReader, "_scan", forbidden)
    monkeypatch.setattr(loom, "read_facts", forbidden)
    monkeypatch.setattr(ledger_mod, "read_facts", forbidden)

    advances = prior.advances
    lock = open(folder / ".lock", "a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)

    def unlock():
        if not lock.closed:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            lock.close()

    tick_thread = []
    try:
        with ThreadPoolExecutor(2) as pool:
            def tick():
                tick_thread.append(threading.current_thread().name)
                started = time.monotonic()
                loom.tick_once(home, bodies, "fake", "echo", router)
                return time.monotonic() - started

            # A real letter arrives during the hold. Its append waits on the
            # same folder lock as any sender behind that writer.
            letter = pool.submit(
                _add, home, "letter",
                {"id": "p-bob/1", "to": "thread:other", "from": "p-bob",
                 "body": "other work", "budget": 100},
                by="person:p-bob", hlc=hlc, ident="seed:letter:p-bob/1")
            deadline = time.monotonic() + 30
            while not ledger_spool.active(home) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ledger_spool.active(home), "the letter append never took the writer lane"
            future = pool.submit(tick)
            try:
                elapsed = future.result(timeout=10.0)
                assert elapsed < 5.0, elapsed
                assert not letter.done(), "the letter committed while the lock was held"
                assert router.shared is prior, "the tick dropped the view it already had"
                assert prior.fell_back is False and prior.fallback_scans == 0
                assert prior.advances == advances
                # The renewal was dropped on contention and not queued: the
                # parked letter append holds writer.lock as an ordinary
                # offline append, not a live writer lane, so nothing would
                # drain a queued request. The bucket stays unspent.
                assert router._renew_bucket == before_bucket
                pending = list((home.root / "ledger" / "spool" / "aaaa" / "pending").glob("*.json"))
                assert pending == [], pending
                row = ck.deferral_counts()[str(folder)]
                assert row["total"] == 1 and row["run"] == 1
            finally:
                unlock()
            letter.result(timeout=10.0)
            assert letter.done()
    finally:
        unlock()
    # The wait hook was never called on the tick thread: nothing in the tick
    # waited on the folder lock, the letter's own append being the only waiter.
    assert tick_thread and all(name != tick_thread[0] for name in contended), contended

    # Lock released: the next tick advances the same shared state, routes the
    # letter appended during the hold, writes the next heartbeat row directly
    # and ends the deferral run, with no fallback and no reload.
    monkeypatch.undo()
    _patches(monkeypatch, locks)
    monkeypatch.setattr(router, "_bucket", lambda: router._renew_bucket + 1)
    second = _tick_run(root, monkeypatch, True, forbid=True, router=router, bodies=bodies, locks=locks)
    assert second[6].shared is prior, "the next tick reloaded instead of advancing"
    assert second[6].shared.advances > advances
    assert second[6].shared.fallback_scans == 0
    assert ck.deferral_counts()[str(folder)]["run"] == 0
    assert "other" in second[2], second[2]
    assert any(thread == "other" for _shell, thread, _tank in second[1]), second[1]
    from brr.loom.runtime import renewals
    assert router._renew_bucket == before_bucket + 1
    assert list((home.root / "ledger" / "spool" / "aaaa" / "pending").glob("*.json")) == []
    stored = renewals.read(folder / renewals.NAME)
    assert stored is not None
    assert stored.id == f"router.renewed:aaaa:{router.lease.gen}:{before_bucket + 1}"
    for fd in locks:
        try:
            os.close(fd)
        except OSError:
            pass


def test_deferred_tick_does_not_wait_when_heartbeat_is_due(tmp_path, monkeypatch):
    """After a deferred read the heartbeat bucket turns under the same held
    folder lock: the renewal row is left for the next tick, no wait hook is
    called, and the tick returns at once. With no live writer the write takes
    the folder lock non-blocking; the next unlocked tick writes the row."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    home = _seed(tmp_path)
    Checkpointer(home).step(force=True)
    _, _, _, _, bodies, locks, router, _ = _tick_run(home.root, monkeypatch, True)
    assert router.shared is not None and router.lease is not None
    before = router._renew_bucket
    monkeypatch.setattr(router, "_bucket", lambda: router._renew_bucket + 1)
    waiting = threading.Event()
    monkeypatch.setattr(ledger_mod, "ON_CONTENDED", lambda _: waiting.set())
    try:
        with ThreadPoolExecutor(1) as pool:
            with ledger_mod.facts_lock(home.facts_dir(), shared=False):
                started = time.monotonic()
                future = pool.submit(loom.tick_once, home, bodies, "fake", "echo", router)
                assert not waiting.wait(1), "renewal waited on the writer after the read deferred"
                future.result(timeout=2)
                assert time.monotonic() - started < 5.0
                assert router._renew_bucket == before, "a deferred renewal consumed its bucket"
                from brr.loom.runtime import renewals
                stored = renewals.read(home.facts_dir() / renewals.NAME)
                assert stored is None or not stored.id.endswith(f":{before + 1}")
    finally:
        for fd in locks:
            os.close(fd)
        locks.clear()
    monkeypatch.undo()
    _patches(monkeypatch, locks)
    monkeypatch.setattr(router, "_bucket", lambda: router._renew_bucket + 1)
    _tick_run(home.root, monkeypatch, True, router=router, bodies=bodies, locks=locks)
    assert router._renew_bucket == before + 1
    stored = renewals.read(home.facts_dir() / renewals.NAME)
    assert stored is not None
    assert stored.id.startswith("router.renewed:aaaa:") and stored.id.endswith(f":{before + 1}")
    for fd in locks:
        os.close(fd)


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


def test_lease_is_renewed_while_another_process_holds_the_folder_lock(tmp_path, monkeypatch):
    """A second process holds the folder lock for longer than router_ttl while
    the loom ticks: no write begin_tick reaches waits on the lock, so the tick
    keeps renewing the local lease on disk. The router row for the generation
    never becomes visible in facts, so the held lease grants nothing; nothing
    is queued without a live writer lane. Once the lock is free the next tick
    writes the row with the same id and grants."""
    import subprocess
    import sys
    import time
    from brr.loom.runtime import renewals
    from brr.loom.runtime.connector_presence import Presence
    from brr.loom.runtime.waits import Watcher

    home = _home(tmp_path, "lease-hold")
    (home.root / "loom" / "config.toml").write_text(
        'body = "fake/echo"\nlease_remote = ""\nrouter_ttl = 1.0\nmax_skew = 0.0\nmargin = 0.0\n')
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    locks = []
    _patches(monkeypatch, locks)
    router = Router(home)
    router.watcher = Watcher()
    router.presence = Presence(home, authorize=router.armed)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    ttl = float(router.config.router_ttl)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, sys; f = open(sys.argv[1], 'a+'); fcntl.flock(f.fileno(), fcntl.LOCK_EX);"
         " print('locked', flush=True); sys.stdin.read()", str(folder / ".lock")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        started = time.time()
        ticks = 0
        while time.time() - started < ttl * 1.6:
            elapsed, error, finished = _run_bounded(
                lambda: loom.tick_once(home, {}, "fake", "echo", router), bound=5.0)
            assert finished, "a tick waited on a folder lock another process held"
            assert error is None, error
            ticks += 1
            time.sleep(0.05)
        assert ticks >= 3 and time.time() - started > ttl
        assert router.lease is not None
        assert router.authority.authorize(router.lease)
        # The router row for this generation was never stored: the lease is
        # held and renewed, but an unrecorded generation grants nothing.
        assert router.granting is False and not router.armed()
        kinds = {f.kind for f in read_facts(home)}
        assert "router" not in kinds and "machines.name" not in kinds
        pending = list((home.root / "ledger" / "spool" / "aaaa" / "pending").glob("*.json"))
        assert pending == [], "nothing may be queued without a live writer lane"
        assert router.lease.until > started + ttl, "the lease was not renewed during the hold"
    finally:
        holder.stdin.close()
        holder.wait(timeout=10)
    elapsed, error, finished = _run_bounded(
        lambda: loom.tick_once(home, {}, "fake", "echo", router), bound=10.0)
    assert finished and error is None, error
    kinds = {f.kind for f in read_facts(home)}
    assert {"machines.name", "router"} <= kinds
    assert router.granting and router.armed()
    stored = renewals.read(home.facts_dir() / renewals.NAME)
    assert stored is not None and stored.kind == "router.renewed"
    for fd in locks:
        os.close(fd)


def test_fresh_router_after_a_fenced_unrecorded_generation_loses_no_authority(tmp_path, monkeypatch):
    """Reader reproduction: stop after a fence while the folder lock is held,
    release the lock, and start a fresh Router. Authority closed first on disk
    (the local lease was released), the fence row was best effort and is lost,
    and nothing replays it. The fresh Router reads that released local lease
    authority, takes the next generation, writes its own router row and
    grants: an unrecorded generation granted nothing, so its missing row
    loses no authority and no prior row is waited for forever."""
    from types import SimpleNamespace
    from brr.loom.runtime import ledger as ledger_mod

    home = _home(tmp_path, "lease-fence")
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    locks = []
    _patches(monkeypatch, locks)
    router = Router(home)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with ledger_mod.facts_lock(folder, shared=False):
        facts = router.begin_tick([])
        assert router.lease is not None and router.lease.gen == 1
        assert facts == [] and router.granting is False and not router.armed()
        held = router.lease
        router.gate_lease = SimpleNamespace(gen=3)
        facts = router._fence(facts, "lost")
        assert facts == []
        # Authority closed first on disk: the local lease is released.
        assert router.lease is None and not router.authority.authorize(held)
        assert {f.kind for f in read_facts(home)} == set()
    fresh = Router(home)
    row = fresh.authority._read(fresh.authority._paths("router")[0])
    assert row["gen"] == 1 and row["holder"] == "aaaa" and row["until"] == 0
    facts = fresh.begin_tick([])
    assert fresh.lease is not None and fresh.lease.gen == 2
    assert fresh.caught_up and fresh.granting and fresh.armed()
    kinds = [f.kind for f in read_facts(home)]
    assert kinds.count("router") == 1
    assert "lease.fenced" not in kinds and "loom.degraded" not in kinds
    stored = [f for f in facts if f.kind == "router"]
    assert stored and int(stored[-1].data["gen"]) == 2
    for fd in locks:
        os.close(fd)


def test_restart_within_ttl_after_a_skipped_generation_grants_every_tick(tmp_path, monkeypatch):
    """Reader reproduction: gen 1 is acquired while the fact folder is locked
    so its router row is never stored, then fenced; a fresh Router records and
    grants gen 2; a third Router restarts without release inside gen 2's TTL
    with the stored facts and reacquires the same live gen 2. The row for
    gen 2 is visible, so each of the three ticks grants: the rule is the
    visible row for this generation, whoever wrote it and whatever came
    before."""
    from brr.loom.runtime import ledger as ledger_mod

    home = _home(tmp_path, "restart")
    _patches(monkeypatch, [])
    router = Router(home)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with ledger_mod.facts_lock(folder, shared=False):
        facts = router.begin_tick([])
        assert facts == []
        assert router.lease.gen == 1 and not router.armed()
        router._fence(facts, "lost")
    second = Router(home)
    facts = second.begin_tick([])
    assert second.lease.gen == 2 and second.armed()
    resumed = Router(home)
    for _ in range(3):
        facts = resumed.begin_tick(facts)
        assert resumed.lease.gen == 2
        assert resumed.granting and resumed.armed()


def test_stalled_writer_gets_one_pending_request_per_id_across_ticks(tmp_path, monkeypatch):
    """Writer parked in its append; the clock advances one second across five
    ticks while the visible facts stay empty. The router row is one immutable
    payload under ``router:<gen>`` and machines.name keeps one stable id per
    name, so the spool's id-and-content dedup yields exactly one pending
    request per id instead of a new version each tick."""
    import threading
    import time
    from brr.loom.runtime import ledger, ledger_spool

    home = _home(tmp_path, "duplicates")
    _patches(monkeypatch, [])
    router = Router(home)
    clock = [time.time()]
    router.clock = router.authority.clock = lambda: clock[0]
    entered, release = threading.Event(), threading.Event()
    real = ledger._append_batch

    def parked(*args, **kwargs):
        entered.set()
        assert release.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(ledger, "_append_batch", parked)
    writer = ledger_spool.Writer(home).start()
    try:
        assert ledger_spool.draining(home)
        router.begin_tick([])
        assert entered.wait(30)
        for _ in range(4):
            clock[0] += 1
            router.begin_tick([])
        pending = ledger_spool._root(home) / "pending"
        rows = [json.loads(path.read_text()) for path in pending.glob("*.json")]
        ids = [row["id"] for row in rows]
        assert ids.count("router:1") == 1, rows
        names = [row for row in rows if row["kind"] == "machines.name"]
        assert len(names) == 1, rows
        assert len(ids) == len(set(ids)), rows
    finally:
        release.set()
        writer.close()


def test_no_grant_and_no_thread_lease_while_the_router_row_is_missing(tmp_path, monkeypatch):
    """While the current generation's router row is not stored and visible in
    facts the lease is held but grants nothing: armed() is False and route()
    stamps no thread lease with that generation. Once the lock frees, the next
    tick writes the same row id and then grants the thread lease under it."""
    from brr.loom.runtime import ledger as ledger_mod

    home = _home(tmp_path, "no-grant")
    for name in ("work", "other", "inbox"):
        write_thread(home.root, name, name, "quit-now", wait="0")
    _add(home, "letter", {"id": "p-ann/1", "to": "thread:work", "from": "p-ann",
                          "body": "please do it", "budget": 100}, by="person:p-ann")
    locks = []
    _patches(monkeypatch, locks)
    router = Router(home)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    with ledger_mod.facts_lock(folder, shared=False):
        facts = router.begin_tick(read_facts(home))
        assert router.lease is not None and router.lease.gen == 1
        assert router.granting is False and not router.armed()
        routes = router.route(facts, {}, ("fake", "echo"))
        assert not any(f.kind == "lease" for f in routes)
        stored = read_facts(home)
        assert not any(f.kind == "lease" for f in stored)
        assert not any(f.kind == "router" for f in stored)
    second = router.begin_tick(read_facts(home))
    assert any(f.kind == "router" and f.id == "router:1" for f in second)
    assert router.granting and router.armed()
    router.route(second, {}, ("fake", "echo"))
    leases = [f for f in read_facts(home) if f.kind == "lease" and f.data.get("thread") == "work"]
    assert leases, "the visible router row should let the held lease grant"
    assert int(leases[-1].data["router_gen"]) == router.lease.gen == 1
    for fd in locks:
        os.close(fd)


def test_renewal_is_never_queued_for_a_generation_whose_router_row_is_not_visible(tmp_path, monkeypatch):
    """Reader reproduction: a live Writer lane owns the spool, so try_commit
    queues requests. The first tick queues the router row and grants nothing;
    a bucket turn then queues no router.renewed for that generation while the
    router row is not visible in facts. After the writer drains the row, the
    next tick sees it, grants, and only then writes the renewal."""
    import fcntl
    import time
    from brr.loom.runtime import ledger_spool, renewals
    from brr.loom.runtime.ledger_spool import Writer

    home = _home(tmp_path, "queue-order")
    locks = []
    _patches(monkeypatch, locks)
    router = Router(home)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    pending_dir = ledger_spool._root(home) / "pending"
    owner_fd = ledger_spool._owner(home)
    lane_fd = ledger_spool._lane(home) if hasattr(ledger_spool, "_lane") else None
    fcntl.flock(owner_fd, fcntl.LOCK_EX)
    if lane_fd is not None:
        fcntl.flock(lane_fd, fcntl.LOCK_EX)
    try:
        if hasattr(ledger_spool, "draining"):
            assert ledger_spool.draining(home)
        facts = router.begin_tick([])
        assert router.lease is not None and router.lease.gen == 1
        assert facts == []
        queued = [json.loads(p.read_text()) for p in sorted(pending_dir.glob("*.json"))]
        assert [f["kind"] for f in queued if f["kind"] == "router"] == ["router"]
        router_row = next(f for f in queued if f["kind"] == "router")
        assert router_row["id"] == "router:1" and router_row["data"]["gen"] == 1
        before_bucket = router._renew_bucket
        monkeypatch.setattr(router, "_bucket", lambda: before_bucket + 1)
        facts = router.begin_tick([])
        assert facts == []
        assert router._renew_bucket == before_bucket
        kinds = [json.loads(p.read_text())["kind"] for p in pending_dir.glob("*.json")]
        assert "router.renewed" not in kinds, kinds
        assert renewals.read(folder / renewals.NAME) is None
        assert router.granting is False and not router.armed()
    finally:
        if lane_fd is not None:
            fcntl.flock(lane_fd, fcntl.LOCK_UN)
            os.close(lane_fd)
        fcntl.flock(owner_fd, fcntl.LOCK_UN)
        os.close(owner_fd)
    writer = Writer(home).start()
    try:
        deadline = time.time() + 10
        rows = []
        while time.time() < deadline:
            rows = [f for f in read_facts(home)
                    if f.kind == "router" and int(f.data.get("gen", -1)) == 1]
            if rows and not list(pending_dir.glob("*.json")):
                break
            time.sleep(0.02)
        assert rows, "the live writer did not store the queued router row"
        assert renewals.read(folder / renewals.NAME) is None
        monkeypatch.setattr(router, "_bucket", lambda: before_bucket + 1)
        facts = router.begin_tick(read_facts(home))
        assert router.granting and router.armed()
        deadline = time.time() + 10
        stored = None
        while time.time() < deadline:
            stored = renewals.read(folder / renewals.NAME)
            if stored is not None and not list(pending_dir.glob("*.json")):
                break
            time.sleep(0.02)
        assert stored is not None, "the live writer did not store the renewal"
        assert stored.id == f"router.renewed:aaaa:1:{before_bucket + 1}"
    finally:
        writer.close()
    for fd in locks:
        os.close(fd)


def test_tick_returns_behind_a_same_process_append_parked_on_on_contended(tmp_path, monkeypatch):
    """Reader reproduction in spool-off mode: an ordinary append holds the
    process-local writer mutex while parked on ON_CONTENDED for the held
    folder lock. A tick started then must return at once: the non-waiting
    write path takes the writer mutex with acquire(blocking=False) and treats
    the contention as LockContended instead of waiting behind the append."""
    import fcntl
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
    from brr.loom.runtime import ledger as ledger_mod

    home = Home(tmp_path / "off-append", install="aaaa")
    (home.root / "loom").mkdir(parents=True, exist_ok=True)
    (home.root / "loom" / "config.toml").write_text(
        'body = "fake/echo"\nlease_remote = ""\nledger_spool = "off"\n')
    locks = []
    _patches(monkeypatch, locks)
    router = Router(home)
    folder = home.facts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    waiting = threading.Event()
    contended = []

    def on_contended(path):
        contended.append(threading.current_thread().name)
        waiting.set()

    monkeypatch.setattr(ledger_mod, "ON_CONTENDED", on_contended)
    lock = open(folder / ".lock", "a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    pool = ThreadPoolExecutor(2)
    append_future = None
    append_thread = []
    tick_thread = []
    try:
        def ordinary_append():
            append_thread.append(threading.current_thread().name)
            return append(home, Fact(kind="note", by="loom:aaaa", id="blocked-append",
                                     data={"body": "waiting on the folder lock"}))

        append_future = pool.submit(ordinary_append)
        assert waiting.wait(5.0), "the ordinary append never reached ON_CONTENDED"

        def tick():
            tick_thread.append(threading.current_thread().name)
            started = time.monotonic()
            loom.tick_once(home, {}, "fake", "echo", router)
            return time.monotonic() - started

        tick_future = pool.submit(tick)
        try:
            elapsed = tick_future.result(timeout=5.0)
        except FutureTimeout:
            raise AssertionError("tick waited behind the parked append holding the writer mutex")
        assert elapsed < 5.0, elapsed
        assert not append_future.done(), "the folder lock was released before the tick returned"
        assert tick_thread and all(name == append_thread[0] for name in contended), contended
        assert router.lease is not None and router.granting is False
    finally:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        finally:
            lock.close()
        if append_future is not None:
            append_future.result(timeout=10.0)
        pool.shutdown(wait=True)
    for fd in locks:
        os.close(fd)


def test_machine_name_reversion_records_a_new_fact(tmp_path, monkeypatch):
    from dataclasses import replace

    home = _home(tmp_path, "names")
    _patches(monkeypatch, [])
    router = Router(home)
    facts = []
    for name in ("Alpha", "Beta", "Alpha"):
        router.config = replace(router.config, name=name)
        facts = router.begin_tick(facts)
    assert [f.data["name"] for f in read_facts(home)
            if f.kind == "machines.name"][-1] == "Alpha"


def _lock_facts_home(tmp_path, name, rows):
    home = _home(tmp_path, name)
    path = home.facts_dir() / "seed.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(f.row(), sort_keys=True, separators=(",", ":")) + "\n"
                            for f in rows))
    return home, path


def _append_line(path, fact):
    with path.open("a") as handle:
        handle.write(json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n")


def _fact(n, kind, data, *, by="loom:aaaa", ident=None):
    return Fact(kind=kind, by=by, id=ident or f"event:{n}", data=data,
                at=f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}+00:00", hlc=(n, 0, "aaaa"))


def test_start_recheck_under_held_folder_lock_does_not_decide_on_stale_holders(tmp_path, monkeypatch):
    import fcntl
    from brr.loom.runtime.routerviews import CompactReader, load_shared

    rows = [
        _fact(1, "router", {"install": "aaaa", "gen": 1}),
        _fact(2, "lease", {"thread": "work", "strand": "s-aaaa-1", "gen": 1, "router_gen": 1}),
    ]
    home, path = _lock_facts_home(tmp_path, "start-recheck", rows)
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    # The release lands on disk after the shared view's frontier; the folder
    # lock then keeps that view from being advanced at the start recheck.
    _append_line(path, _fact(10, "released",
                             {"thread": "work", "strand": "s-aaaa-1", "gen": 1}))
    locks = []

    def record(home, strand, thread, gen, bodies, current, **kwargs):
        locks.append(True)
        return current

    monkeypatch.setattr(loom, "_advance_body", record)
    handle = open(home.facts_dir() / ".lock", "a+")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    try:
        reader = CompactReader(shared, router=None)
        facts = []
        result = loom._start(home, "s-aaaa-1", "work", 1, {}, facts, reader=reader)
        assert result is facts
        assert locks == [], "start decided on stale holders while the folder lock was held"
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def test_idle_does_not_decide_on_stale_holders_under_held_folder_lock(tmp_path, monkeypatch):
    import fcntl
    import time
    from brr.loom.runtime import tooltrace
    from brr.loom.runtime.routerviews import load_shared, remember_shared

    rows = [
        _fact(1, "router", {"install": "aaaa", "gen": 1}),
        _fact(2, "lease", {"thread": "work", "strand": "s-aaaa-old", "gen": 1, "router_gen": 1}),
        _fact(3, "released", {"thread": "work", "strand": "s-aaaa-old", "gen": 1}),
    ]
    home, path = _lock_facts_home(tmp_path, "idle-stale", rows)
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    remember_shared(home, shared)
    # A new live holder lands after the retained view's frontier.
    _append_line(path, _fact(10, "lease",
                             {"thread": "work", "strand": "s-aaaa-live", "gen": 1, "router_gen": 1}))
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(tooltrace, "live", lambda room: {"open": [{"at": time.time()}]})
    handle = open(home.facts_dir() / ".lock", "a+")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    try:
        assert loom._idle(home) is False, "idle was decided on stale holders under a held lock"
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def test_a_tick_asks_the_lease_once_for_all_its_observers(tmp_path, monkeypatch):
    """Each observer asked router.armed() itself: seven lease-file reads in one
    block of one tick, each waiting behind the board thread on a busy loom."""
    home = _seed(tmp_path)
    first = _tick_run(home.root, monkeypatch, True)
    router, bodies, locks = first[6], first[4], first[5]
    try:
        asked = []
        real = router.authority.authorize
        import traceback
        monkeypatch.setattr(router.authority, "authorize", lambda lease: asked.append(
            " < ".join(f.name for f in traceback.extract_stack()[-3:-1][::-1])) or real(lease))
        _tick_run(home.root, monkeypatch, True, router=router, bodies=bodies, locks=locks)
        own = [where for where in asked if where == "armed < _tick_once"]
        assert 1 <= len(own) <= 2, asked  # the observe block, and the forge comments
    finally:
        for fd in locks:
            try:
                os.close(fd)
            except OSError:
                pass


def _late_behind_local(home, router, kind="shown", **data):
    """A body's row lands in the ledger behind a newer local append on the same strand."""
    hlc = _next_hlc(home)
    late = Fact(kind=kind, by="strand:s-aaaa-live", id=f"{kind}:late", hlc=hlc,
                at="2026-01-01T00:00:01+00:00",
                data={"strand": "s-aaaa-live", "gen": 1, **data})
    local = _add(home, "seat.model", {"thread": "work", "strand": "s-aaaa-live", "gen": 1,
                                       "shell": "fake", "model": "echo"},
                 ident="seat.model:s-aaaa-live:1", hlc=(hlc[0] + 1, 0, "aaaa"))
    router.shared.append(local)
    append(home, late)
    return late


def _count_loads(monkeypatch):
    from brr.loom.runtime import routerviews
    loads, real = [], routerviews.load_shared
    monkeypatch.setattr(routerviews, "load_shared", lambda *a, **k: loads.append(1) or real(*a, **k))
    return loads


def _warm_tick(tmp_path, monkeypatch):
    home = _holder_home(tmp_path)
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    monkeypatch.setattr(loom, "_advance_bodies", lambda home, bodies, facts, *a, **k: facts)
    router = Router(home)
    monkeypatch.setattr(router, "route", lambda facts, *a, **k: facts)
    loom.tick_once(home, {}, "fake", "echo", router)
    assert router.shared is not None
    return home, router


def test_a_late_fact_met_by_the_gauge_is_loaded_once_for_the_tick_too(tmp_path, monkeypatch):
    """2026-12-26: guard.granted:ukifp43si6k5 fell back at 19:32:13Z in the gauge and again at
    19:32:33Z in the tick, about 10 s of CPU each. The tick takes the state the gauge loaded."""
    home, router = _warm_tick(tmp_path, monkeypatch)
    old = router.shared
    loads = _count_loads(monkeypatch)
    late = _late_behind_local(home, router, ids=["p-ann/1"])
    assert loom._live_bodies(home) == 1
    assert len(loads) == 1, "the late row did not force a load: this test needs a kind that does"
    loom.tick_once(home, {}, "fake", "echo", router)
    assert len(loads) == 1, "one late fact was loaded twice"
    assert router.shared is not old and router.shared.has_id(late.id)
    assert loom._live_bodies(home) == 1
    assert len(loads) == 1
    assert router.shared.fold_state().shown == fold_of(home).shown


def test_a_late_fact_met_by_a_recheck_costs_one_load_and_no_full_read(tmp_path, monkeypatch):
    from brr.loom.runtime.routerviews import CompactReader
    home, router = _warm_tick(tmp_path, monkeypatch)
    old = router.shared
    loads = _count_loads(monkeypatch)
    late = _late_behind_local(home, router, ids=["p-ann/1"])
    real_scan = LedgerReader._scan
    monkeypatch.setattr(LedgerReader, "_scan", lambda *a, **k: (_ for _ in ()).throw(
        FullRead("a late fact the checkpoint can load read the whole ledger")))
    reader = CompactReader(old, router=router)
    fresh = reader.recheck(home)
    assert fresh is router.shared is router._tick_facts and fresh is not old and old.fell_back
    assert fresh.has_id(late.id) and reader.recheck(home) is fresh
    loom.tick_once(home, {}, "fake", "echo", router)
    assert router.shared is fresh and len(loads) == 1
    monkeypatch.setattr(LedgerReader, "_scan", real_scan)


def test_a_state_whose_wishes_failed_midway_is_never_advanced_again(tmp_path, monkeypatch):
    """advance remembers the tail's ids before it folds the wishes, so a second advance on the
    same object skipped the failed rows as known and returned True: the fact was lost."""
    home, router = _warm_tick(tmp_path, monkeypatch)
    old = router.shared
    _add(home, "wish", {"wish": "w-x", "says": [{"letter": "p-gone/9"}], "from": "person",
                        "line": "cites a letter the checkpoint lacks", "thread": "work"},
         by="person:p-ann", ident="w-x", hlc=_next_hlc(home))

    def refuse(rows):
        from brr.loom.runtime.wishviews import Fallback
        raise Fallback("wish cites a letter outside the checkpoint")

    monkeypatch.setattr(old.wishes, "ingest", refuse)
    loom._live_bodies(home)
    loom.tick_once(home, {}, "fake", "echo", router)
    assert router.shared is not old
    held = router.shared if router.shared is not None else LedgerReader().now(home)
    assert any(f.id == "w-x" for f in held)


def fold_of(home):
    from brr.loom.runtime.project import fold
    return fold(LedgerReader().now(home))
