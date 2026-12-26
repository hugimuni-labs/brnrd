"""What an idle tick costs. The loop runs five times a second, so a git
process per thread per tick is the whole loom standing still."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from brr.loom.runtime.home import Home
from brr.loom.runtime.lifecycle import main_snapshot, main_tip
from brr.loom.runtime.loom import tick_once
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import _commit, git, init_self
from brr.loom.runtime.threads import thread_table
from brr.loom.runtime.ledger import read_facts

from _step import write_thread

THREADS = 12
LABEL = "\n\nLoom-Label: taint=0; audience=self\n"


def _home(tmp_path: Path) -> Path:
    root = tmp_path / "home"
    init_self(root, person="test")
    for n in range(THREADS):
        write_thread(root, f"w-{n + 1}", f"# thread {n + 1}\n", "quit-now", wait="0")
    return root


def _git_calls(monkeypatch) -> list:
    seen: list = []
    real = subprocess.run

    def counted(argv, *args, **kwargs):
        if argv and argv[0] == "git":
            seen.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", counted)
    return seen


def test_an_idle_tick_starts_no_git_process(tmp_path: Path, monkeypatch) -> None:
    root = _home(tmp_path)
    home, router, bodies = Home(root), Router(Home(root)), {}
    tick_once(home, bodies, "fake", "haiku", router)
    seen = _git_calls(monkeypatch)
    for _ in range(3):
        tick_once(home, bodies, "fake", "haiku", router)
    assert seen == []
    assert len(thread_table(home, read_facts(home))) >= THREADS


def test_a_commit_rereads_only_the_thread_it_touched(tmp_path: Path, monkeypatch) -> None:
    root = _home(tmp_path)
    repo = root / "self"
    home, router, bodies = Home(root), Router(Home(root)), {}
    tick_once(home, bodies, "fake", "haiku", router)
    readme = repo / "threads/w-3/README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled"))
    git(repo, "add", "threads")
    _commit(repo, "settle: done" + LABEL)
    seen = _git_calls(monkeypatch)
    tick_once(home, bodies, "fake", "haiku", router)
    touched = [argv for argv in seen if any("w-3" in part for part in argv)]
    others = [argv for argv in seen
              if any("threads/w-" in part and "w-3" not in part for part in argv)]
    assert others == []
    assert touched
    assert main_snapshot(home)["w-3"]["status"] == "settled"
    row = next(r for r in thread_table(home, read_facts(home)) if r["thread"] == "w-3")
    assert row["status"] == "settled" and row["now"].startswith("settled")


def test_main_tip_agrees_with_git_loose_and_packed(tmp_path: Path) -> None:
    root = _home(tmp_path)
    repo = root / "self"
    asked = git(repo, "rev-parse", "main").stdout.strip()
    assert main_tip(repo) == asked
    git(repo, "pack-refs", "--all")
    assert not (repo / ".git/refs/heads/main").exists()
    assert main_tip(repo) == asked
    (repo / "memory/stance.md").open("a").write("\nmore\n")
    git(repo, "add", "-A")
    _commit(repo, "Touch." + LABEL)
    moved = git(repo, "rev-parse", "main").stdout.strip()
    assert moved != asked and main_tip(repo) == moved


def test_idle_ticks_do_not_reparse_an_8k_ledger(tmp_path, monkeypatch):
    """Zero decoded rows per warm idle tick, independent of CPU/CI speed."""
    import json
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import ledger, project

    root = _home(tmp_path)
    home = Home(root)
    path = home.facts_dir() / 'loom.jsonl'
    path.write_text(''.join(json.dumps(Fact(
        kind='router.renewed', by='loom:abcd', id=f'renew-{n}',
        data={'install': 'abcd', 'gen': 1, 'until': n},
        hlc=(n, 0, 'abcd'),
    ).row()) + '\n' for n in range(8000)))
    router, bodies = Router(home), {}
    tick_once(home, bodies, 'fake', 'haiku', router)
    # Load the router acquisition written by the first tick.
    router.clock = lambda fixed=router.lease.until - router.config.router_ttl: fixed
    tick_once(home, bodies, 'fake', 'haiku', router)
    parsed, sorted_streams = [], []
    real = ledger.json.loads
    real_union = project.union

    def counted(raw, *args, **kwargs):
        result = real(raw, *args, **kwargs)
        if isinstance(result, dict) and 'kind' in result and 'hlc' in result:
            parsed.append(result)
        return result

    def counted_union(*streams):
        sorted_streams.append(True)
        return real_union(*streams)

    monkeypatch.setattr(ledger.json, 'loads', counted)
    monkeypatch.setattr(project, 'union', counted_union)
    # Lease time stays fixed: this checks idle work rather than timed appends.
    for _ in range(5):
        tick_once(home, bodies, 'fake', 'haiku', router)
    assert parsed == []
    assert sorted_streams == []


def test_closed_thread_idle_tick_starts_no_git_process(tmp_path, monkeypatch):
    root = _home(tmp_path)
    repo = root / 'self'
    path = repo / 'threads/w-3/README.md'
    path.write_text(path.read_text().replace('status: open', 'status: settled'))
    git(repo, 'add', 'threads')
    _commit(repo, 'settle: done' + LABEL)
    home = Home(root)
    router = Router(home)
    tick_once(home, {}, 'fake', 'haiku', router)
    seen = _git_calls(monkeypatch)
    for _ in range(3):
        tick_once(home, {}, 'fake', 'haiku', router)
    assert seen == []
    assert any(f.kind == 'thread.closed' and f.data['thread'] == 'w-3'
               for f in read_facts(home))


def test_ownership_cache_tracks_main_edits_and_appended_facts(monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import owners
    from brr.loom.runtime.owners import letter_owners
    from brr.loom.runtime.project import projection_cache

    letter = Fact(kind='letter', by='person:test', id='question',
                  data={'id': 'question', 'to': 'thread:work', 'body': 'Do it'})
    facts = [letter]
    main = {'work': {'status': 'open', 'plan_rows': [(False, 'Do it')]}}
    calls = []
    compute = owners._letter_owners
    def counted(facts, main):
        calls.append(True)
        return compute(facts, main)
    monkeypatch.setattr(owners, '_letter_owners', counted)
    with projection_cache():
        assert letter_owners(facts, main)['question'].plan_rows == ()
        for _ in range(5):
            assert letter_owners(list(facts), main)['question'].owner == 'loom'
        assert len(calls) == 1
        main['work']['plan_rows'] = [(False, 'Do it · re: question')]
        assert letter_owners(facts, main)['question'].plan_rows == (1,)
        main['work']['status'] = 'settled'
        assert letter_owners(facts, main)['question'].owner == 'operator'
        facts.append(Fact(kind='note', by='person:test', id='settled',
                          data={'re': 'question', 'why': 'done'}))
        assert letter_owners(facts, main)['question'].done
        assert len(calls) == 4


def test_held_body_ticks_reuse_ledger_rows(tmp_path, monkeypatch):
    """Exercise the real locked _start path excluded by the idle benchmark."""
    import json
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import ledger, loom

    home = Home(_home(tmp_path))
    router = Router(home)
    tick_once(home, {}, 'fake', 'haiku', router)
    router.clock = lambda: router.lease.until - router.config.router_ttl
    # One renewal bucket for the whole test: past a third of the ttl the tick writes a
    # router.renewed row, and that append reads the ledger's tail.
    bucket = router._bucket()
    monkeypatch.setattr(router, '_bucket', lambda: bucket)
    strand = f's-{home.install_id()}-held'
    ledger.append(home, Fact(kind='lease', by=f'loom:{home.install_id()}',
        data={'strand': strand, 'thread': 'w-1', 'gen': 1,
              'router_gen': router.lease.gen, 'install': home.install_id()}))
    advanced = []
    def no_advance(home, strand, thread, gen, bodies, facts, **kwargs):
        advanced.append(strand)
        return facts
    monkeypatch.setattr(loom, '_advance_body', no_advance)
    tick_once(home, {}, 'fake', 'haiku', router)
    parsed = []
    real = json.loads
    def counted(raw, *args, **kwargs):
        value = real(raw, *args, **kwargs)
        if isinstance(value, dict) and 'hlc' in value:
            parsed.append(value)
        return value
    monkeypatch.setattr(ledger.json, 'loads', counted)
    advanced.clear()
    for _ in range(3):
        tick_once(home, {}, 'fake', 'haiku', router)
    assert advanced == [strand] * 3
    assert parsed == []


def test_cached_start_refreshes_lease_before_advancing(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import ledger, loom

    home = Home(_home(tmp_path))
    strand = f's-{home.install_id()}-old'
    def lease(who, gen):
        return Fact(kind='lease', by=f'loom:{home.install_id()}',
                    data={'strand': who, 'thread': 'w-1', 'gen': gen})
    ledger.append(home, lease(strand, 1))
    reader = ledger.LedgerReader()
    stale = reader.read(home)
    ledger.append(home, lease(f's-{home.install_id()}-new', 2))
    advanced = []
    monkeypatch.setattr(loom, '_advance_body', lambda *a, **k: advanced.append(True))
    current = loom._start(home, strand, 'w-1', 1, {}, stale, reader=reader)
    assert advanced == []
    assert len(current) == 2


def test_real_held_ticks_reuse_boundary_inputs_and_refresh_on_append(tmp_path, monkeypatch):
    """Warm N production ticks rebuild no projections; one disk append rebuilds once."""
    import fcntl
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import ledger, loom, threads, usage

    home = Home(_home(tmp_path))
    router = Router(home)
    tick_once(home, {}, 'fake', 'haiku', router)
    router.clock = lambda: router.lease.until - router.config.router_ttl
    strand = f's-{home.install_id()}-held'
    ledger.append(home, Fact(kind='lease', by=f'loom:{home.install_id()}',
        data={'strand': strand, 'thread': 'w-1', 'gen': 1,
              'router_gen': router.lease.gen, 'install': home.install_id()}))
    room = home.room(strand)
    (room / 'port/in').mkdir(parents=True)
    monkeypatch.setattr(usage, 'reading', lambda *a, **k: {'windows': []})
    rebuilt = []
    real = threads.thread_axes
    def counted(*args):
        rebuilt.append(True)
        return real(*args)
    monkeypatch.setattr(threads, 'thread_axes', counted)
    with (room / '.body').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tick_once(home, {}, 'fake', 'haiku', router)
        rebuilt.clear()
        for _ in range(4):
            tick_once(home, {}, 'fake', 'haiku', router)
        assert rebuilt == []
        ledger.append(home, Fact(kind='note', by='person:test', id='new-observation',
                                 data={'re': 'unknown', 'why': 'done'}))
        tick_once(home, {}, 'fake', 'haiku', router)
        for _ in range(3):
            tick_once(home, {}, 'fake', 'haiku', router)
        assert rebuilt == [True]
        assert (room / 'port/in/boundary.md').is_file()


def test_reply_channel_projection_reuses_rows_and_tracks_enabled_config(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import home as home_module
    from brr.loom.runtime.project import projection_cache, reply_channels

    home = Home(tmp_path)
    config = tmp_path / 'loom/config.toml'
    config.parent.mkdir()
    config.write_text('connectors = ["chat=directory"]\n')
    facts = [Fact(kind='source', by='loom:test', id='source:chat:a', data={'channel': 'channel:chat/a'}),
             Fact(kind='letter', by='loom:test', id='a', data={'id': 'a', 'cites': 'source:chat:a'})]
    calls = []
    real = home_module.channel_parts
    def counted(*args, **kwargs):
        calls.append(True)
        return real(*args, **kwargs)
    monkeypatch.setattr(home_module, 'channel_parts', counted)
    cache = {}
    with projection_cache(cache):
        assert reply_channels(facts, home) == {'a': 'channel:chat/a'}
    calls.clear()
    for _ in range(4):
        with projection_cache(cache):
            assert reply_channels(list(facts), home) == {'a': 'channel:chat/a'}
    assert calls == []
    with projection_cache(cache):
        facts.append(Fact(kind='note', by='person:test', id='new', data={'re': 'a'}))
        assert reply_channels(facts, home) == {'a': 'channel:chat/a'}
        assert calls == [True]
        config.write_text('connectors = []\n')
        assert reply_channels(facts, home) == {}
        assert reply_channels(facts) == {'a': 'channel:chat/a'}


def test_thread_input_reuse_keeps_gauge_liveness_time_and_main_fresh(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import loom, threads, usage
    from brr.loom.runtime.project import projection_cache

    home = Home(_home(tmp_path))
    facts = [Fact(kind='lease', by='loom:test', id='lease',
                  data={'strand': 's-test-one', 'thread': 'w-1', 'gen': 1}),
             Fact(kind='body.started', by='loom:test', id='started',
                  data={'strand': 's-test-one', 'gen': 1, 'shell': 'fake', 'core': 'haiku'})]
    alive, left, now = [True], [95], [2000000000]
    monkeypatch.setattr(loom, 'body_alive', lambda room: alive[0])
    monkeypatch.setattr(usage, 'fuel', lambda *a: f'fuel fake session {left[0]}%')
    monkeypatch.setattr(threads.time, 'time', lambda: now[0])
    def row(thread='w-1'):
        return next(r for r in thread_table(home, facts) if r['thread'] == thread)
    with projection_cache():
        assert row()['now'] == 'holding session 95%'
        left[0] = 80
        assert row()['now'] == 'holding session 80%'
        alive[0] = False
        assert row()['now'] == 'body'
        first = row('w-2')['now']
        assert first.startswith('idle ')
        now[0] += 86400
        assert row('w-2')['now'] != first
        readme = home.root / 'self/threads/w-1/README.md'
        readme.write_text(readme.read_text().replace('status: open', 'status: settled'))
        git(home.root / 'self', 'add', 'threads')
        _commit(home.root / 'self', 'settle: cached input invalidation' + LABEL)
        assert row()['now'].startswith('settled')


def test_main_tip_rereads_the_ref_only_when_main_moves(tmp_path: Path, monkeypatch) -> None:
    import brr.loom.runtime.lifecycle as lifecycle
    root = _home(tmp_path)
    repo = root / "self"
    home, router, bodies = Home(root), Router(Home(root)), {}
    tick_once(home, bodies, "fake", "haiku", router)
    reads: list = []
    real = lifecycle._read_tip
    monkeypatch.setattr(lifecycle, "_read_tip", lambda r: reads.append(r) or real(r))
    before = main_tip(repo)
    for _ in range(3):
        tick_once(home, bodies, "fake", "haiku", router)
    assert reads == []
    (repo / "threads/w-3/README.md").write_text("# thread 3, moved\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "move" + LABEL)
    after = main_tip(repo)
    assert after != before
    assert after == git(repo, "rev-parse", "main").stdout.strip()
    assert len(reads) == 1


def _held_bodies(tmp_path, locks):
    import fcntl

    from brr.daemon2.facts import Fact
    from brr.loom.runtime import idle, ledger, loom

    home = Home(_home(tmp_path))
    router = Router(home)
    bodies = {}
    tick_once(home, bodies, "fake", "haiku", router)
    router.clock = lambda: router.lease.until - router.config.router_ttl
    install = home.install_id()
    held = {}
    for i in range(1, 6):
        strand = f"s-{install}-held{i}"
        room = home.room(strand)
        (room / "port/in").mkdir(parents=True)
        lock = locks.enter_context((room / ".body").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held[strand] = lock
        ledger.append(home, Fact(kind="lease", by=f"loom:{install}", data={
            "strand": strand, "thread": f"w-{i}", "gen": 1,
            "router_gen": router.lease.gen, "install": install}))
        ledger.append(home, Fact(kind="body.started", by=f"loom:{install}", data={
            "strand": strand, "gen": 1, "shell": "fake", "core": "haiku",
            "pid": 0, "readme": "", "lstart": ""}))
        loom.ensure_room(home.root, strand)
        # Start with a completed measurement. The real worker can publish an
        # empty receipt between ticks, invalidating this room's cached render.
        idle.publish_unease(room, "", "")

    tick_once(home, bodies, "fake", "haiku", router)
    assert all((home.room(strand) / "port/in/boundary.md").is_file() for strand in held)
    return home, router, bodies, held


def test_live_bodies_share_boundary_stats_and_skip_start_locks(tmp_path, monkeypatch):
    from collections import Counter
    from contextlib import ExitStack

    from brr.loom.runtime import loom

    now = [100.]
    monkeypatch.setattr(loom, "_live_observation_time", lambda: now[0])
    with ExitStack() as locks:
        home, router, bodies, held = _held_bodies(tmp_path, locks)
        rooms = {home.room(strand) for strand in held}
        stats, mkdirs = Counter(), []
        stat, mkdir = loom._stat, Path.mkdir

        def counted_stat(path):
            stats[path] += 1
            return stat(path)

        def counted_mkdir(path, *args, **kwargs):
            if path in rooms:
                mkdirs.append(path)
            return mkdir(path, *args, **kwargs)

        renders = []
        render = loom._render_boundary

        def counted_render(home, facts, strand, *args, **kwargs):
            renders.append(strand)
            return render(home, facts, strand, *args, **kwargs)

        monkeypatch.setattr(loom, "_stat", counted_stat)
        monkeypatch.setattr(Path, "mkdir", counted_mkdir)
        monkeypatch.setattr(loom, "_render_boundary", counted_render)
        # Other processes write the shared temp dir between ticks (CI runs 4 workers
        # on one /tmp). A render's own scratch file there must not make that dir
        # its input. File times are coarse: write until the dir's stamp moves.
        scratch = Path(tempfile.gettempdir())
        before = scratch.stat().st_mtime_ns
        while scratch.stat().st_mtime_ns == before:
            with tempfile.NamedTemporaryFile():
                pass
        now[0] += 1
        tick_once(home, bodies, "fake", "haiku", router)
        config_checks = stats[str(home.root / "loom/config.toml")]
        assert (config_checks, len(mkdirs), renders) == (1, 0, [])


def test_held_body_cost_fixture_has_no_unease_work_in_flight(tmp_path, monkeypatch):
    from contextlib import ExitStack

    from brr.loom.runtime import idle

    queued = []

    def queue_measurement(home, facts, thread, room):
        queued.append(thread)
        return True

    monkeypatch.setattr(idle, "queue_unease", queue_measurement)
    with ExitStack() as locks:
        _held_bodies(tmp_path, locks)
        assert queued == []


def test_steady_live_bodies_only_do_full_work_after_the_observation_window(tmp_path, monkeypatch):
    from contextlib import ExitStack

    from brr.loom.runtime import loom

    now = [100.]
    monkeypatch.setattr(loom, "_live_observation_time", lambda: now[0], raising=False)
    with ExitStack() as locks:
        home, router, bodies, held = _held_bodies(tmp_path, locks)
        observed, executed = [], []
        observe, execute = loom._observe_body, loom._execute_body

        def count_observe(home, facts, strand, *args, **kwargs):
            observed.append(strand)
            return observe(home, facts, strand, *args, **kwargs)

        def count_execute(home, bodies, facts, observation, context):
            executed.append(observation.strand)
            return execute(home, bodies, facts, observation, context)

        monkeypatch.setattr(loom, "_observe_body", count_observe)
        monkeypatch.setattr(loom, "_execute_body", count_execute)
        for offset in (.2, .4, .6):
            now[0] = 100. + offset
            tick_once(home, bodies, "fake", "haiku", router)
        assert observed == executed == []
        now[0] = 101.
        tick_once(home, bodies, "fake", "haiku", router)
        assert sorted(observed) == sorted(executed) == sorted(held)


def test_live_observation_window_never_delays_a_letter(tmp_path, monkeypatch):
    from contextlib import ExitStack

    from brr.loom.runtime import ledger, loom

    monkeypatch.setattr(loom, "_live_observation_time", lambda: 100.)
    with ExitStack() as locks:
        home, router, bodies, held = _held_bodies(tmp_path, locks)
        strand = next(iter(held))
        boundary = home.room(strand) / "port/in/boundary.md"
        ledger.inject_letter(home.root, to="thread:w-1", body="A new word for this body.")
        tick_once(home, bodies, "fake", "haiku", router)
        assert "A new word for this body." in boundary.read_text()


def test_live_observation_window_never_delays_an_exit(tmp_path, monkeypatch):
    import fcntl
    from contextlib import ExitStack

    from brr.loom.runtime import loom

    monkeypatch.setattr(loom, "_live_observation_time", lambda: 100.)
    with ExitStack() as locks:
        home, router, bodies, held = _held_bodies(tmp_path, locks)
        strand, lock = next(iter(held.items()))
        tick_once(home, bodies, "fake", "haiku", router)
        fcntl.flock(lock, fcntl.LOCK_UN)
        tick_once(home, bodies, "fake", "haiku", router)
        events = {fact.kind for fact in read_facts(home) if fact.data.get("strand") == strand}
        assert {"body.exited", "port.drained", "released"} <= events


def test_a_tick_walks_the_mail_once_however_many_threads(tmp_path: Path, monkeypatch) -> None:
    """reap-cost 2026-12-07: route walked every open letter once per thread, 300 times a tick."""
    from brr.loom.runtime import router as router_module
    root = _home(tmp_path)
    home, router, bodies = Home(root), Router(Home(root)), {}
    tick_once(home, bodies, "fake", "haiku", router)
    walks = []
    real = router_module.mail_by_thread
    monkeypatch.setattr(router_module, "mail_by_thread", lambda *a: walks.append(1) or real(*a))
    tick_once(home, bodies, "fake", "haiku", router)
    assert walks == [1]


def test_the_gauge_counts_inherited_bodies(tmp_path: Path, monkeypatch) -> None:
    """After a re-exec the loop holds no ``Body`` for the bodies it inherited; they still run."""
    from types import SimpleNamespace

    from brr.loom.runtime import loom
    home = Home(_home(tmp_path))
    holder = {"w-1": (f"s-{home.install_id()}-one", 1), "w-2": (f"s-{home.install_id()}-two", 1),
              "w-3": ("s-zzzz-away", 1)}
    monkeypatch.setattr(loom, "fold", lambda facts: SimpleNamespace(holder=holder))
    monkeypatch.setattr(loom, "body_alive", lambda room: not room.name.endswith("two"))
    assert loom._live_bodies(home) == 1


def test_a_merge_between_two_ticks_reaches_the_watcher(tmp_path: Path) -> None:
    """The claimed receipts are kept across ticks; a ``pr.merged`` must still rebuild them."""
    from brr.loom.runtime.ledger import Fact, append
    from brr.loom.runtime.waits import Watcher
    root = _home(tmp_path)
    home, router, bodies = Home(root), Router(Home(root)), {}
    router.watcher = Watcher()
    claim = {"thread": "w-1", "repo": "brnrd", "number": 7, "head": "a" * 40}
    append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test",
                      data={**claim, "url": "https://github.com/o/r/pull/7"}))
    tick_once(home, bodies, "fake", "haiku", router)
    assert router.watcher.prs == {"o/r#7"}
    append(home, Fact(kind="pr.merged", by="strand:s-aaaa-test", data={**claim, "merge_commit": "b" * 40}))
    tick_once(home, bodies, "fake", "haiku", router)
    assert router.watcher.prs == set()
    assert router.watcher.owners == {"o/r#7": "w-1"}
