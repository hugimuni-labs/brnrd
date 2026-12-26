"""A cold thread table is long: one read per thread, inside one boundary render.

2026-12-07 20:54Z: the first tick after a reload overran the 180 s lease there.
"""

from __future__ import annotations

from brr.daemon2.facts import Fact
from brr.loom.runtime import lifecycle, loom, threads, usage
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.selfrepo import git, init_self

from test_router_git_lease import _two

THREADS = 60
SECONDS_A_CALL = 5


def _readme(thread: str, status: str = "open", note: str = "") -> str:
    return (f"---\nid: {thread}\nstatus: {status}\ntense: plan\n"
            f"opened-by: thread:work\n---\n# {thread}\n{note}\n")


def _write(repo, thread, text):
    folder = repo / "threads" / thread
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(text)


def _commit(repo, day: int):
    git(repo, "add", "-A")
    env = {**__import__("os").environ, "GIT_AUTHOR_DATE": f"2026-01-{day:02d}T12:00:00Z",
           "GIT_COMMITTER_DATE": f"2026-01-{day:02d}T12:00:00Z"}
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"day {day}", env=env)


def _cold():
    for cache in (threads._MAIN, threads._ROWS, lifecycle._MAIN_TREES,
                  lifecycle._MAIN_SNAPSHOTS, lifecycle._READMES, loom._RENDERS):
        cache.clear()


def test_a_cold_thread_table_in_a_boundary_keeps_the_lease(tmp_path, monkeypatch):
    a_home, a, b_home, b = _two(tmp_path)
    init_self(a_home.root)
    repo = a_home.root / "self"
    _write(repo, "work", _readme("work").replace("opened-by: thread:work\n", ""))
    for n in range(THREADS):
        _write(repo, f"t{n:03d}", _readme(f"t{n:03d}", "settled"))
    _commit(repo, 2)
    strand = "s-aaaa-000001"
    for kind, data in (("lease", {"thread": "work", "install": "aaaa", "router_gen": 1,
                                  "shell": "fake", "core": "echo", "repos": []}),
                       ("body.started", {"pid": 123, "shell": "fake", "core": "echo",
                                         "readme": "", "lstart": "start"})):
        append(a_home, Fact(kind=kind, by="loom:aaaa", id=f"{kind}:{strand}:1",
                            data={"strand": strand, "gen": 1, **data}))
    (a_home.room(strand) / "port/in").mkdir(parents=True)
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    _cold()

    steps = []

    def spent():
        steps.append(1)
        a.gate.clock.now += SECONDS_A_CALL
        b.gate.clock.now += SECONDS_A_CALL
        b.begin_tick(read_facts(b_home))

    def slow(*args, **kwargs):
        """Every read of the self costs time, and the other install keeps watching."""
        if args[0] == repo:
            spent()
        return git(*args, **kwargs)

    real_progressed = lifecycle.progressed

    def progress():
        """A cold table's history is now two batched passes, not a call per thread:
        charge the time per thread/commit the pass gets past (each one is a progress
        point), so the long boundary still crosses the lease and the tick's own
        progress hook has to renew it as it goes."""
        spent()
        real_progressed()

    monkeypatch.setattr(threads, "git", slow)
    monkeypatch.setattr(lifecycle, "git", slow)
    monkeypatch.setattr(lifecycle, "progressed", progress)
    monkeypatch.setattr(threads, "progressed", progress)
    tables, real = [], threads.thread_table

    def table(home, facts, opened_by=None):
        tables.append((opened_by, real(home, facts, opened_by)))
        return tables[-1][1]

    monkeypatch.setattr(threads, "thread_table", table)
    loom.tick_once(a_home, {}, "fake", "echo", a)

    assert len(steps) * SECONDS_A_CALL > 180, "the tick was not longer than the lease"
    # The boundary of the seated body built the whole table, cold.
    assert tables[0][0] == "thread:work" and len(tables[0][1]) == THREADS
    assert b.gate_lease is None and not b.armed()
    assert a.armed() and a.gate_lease.gen == 1


def test_one_pass_over_history_answers_as_a_log_per_thread_did(tmp_path, monkeypatch):
    """One commit closes several threads and edits others; one README moves."""
    init_self(tmp_path)
    repo = tmp_path / "self"
    names = [f"t{n:02d}" for n in range(12)]
    for name in names:
        _write(repo, name, _readme(name))
    _commit(repo, 2)
    for name in names[:4]:
        _write(repo, name, _readme(name, "settled"))
    for name in names[4:8]:
        _write(repo, name, _readme(name, note="body only"))
    _commit(repo, 3)
    for name in names[:2]:
        _write(repo, name, _readme(name, "settled", note="after closing"))
    _commit(repo, 4)
    (repo / "threads" / names[11]).rename(repo / "threads" / "moved")
    _commit(repo, 5)
    # A side branch and the main line each touch a README, then merge.
    git(repo, "branch", "-q", "side", "HEAD")
    _write(repo, names[8], _readme(names[8], note="main line"))
    _commit(repo, 6)
    git(repo, "checkout", "-q", "side")
    _write(repo, names[9], _readme(names[9], "retired"))
    _commit(repo, 7)
    git(repo, "checkout", "-q", "main")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "side", "-m", "merge")

    paths = [f"threads/{name}/README.md" for name in [*names[:11], "moved"]]
    bulk_stamp, bulk_date = threads._history(repo, "main", paths)
    monkeypatch.setattr(threads, "BULK_ROWS", len(paths))
    one_stamp, one_date = threads._history(repo, "main", paths)

    for path in paths:
        assert (bulk_stamp(path), bulk_date(path)) == (one_stamp(path), one_date(path)), path
    assert bulk_date("threads/t00/README.md") == "2026-01-03"  # closed there, edited later
    assert bulk_date("threads/t04/README.md") == "2026-01-02"  # same commit, body only
    assert bulk_date("threads/moved/README.md") == "2026-01-05"


def test_cold_opener_loads_history_only_for_its_children(tmp_path, monkeypatch):
    init_self(tmp_path)
    home = Home(tmp_path)
    repo = home.root / "self"
    for n in range(THREADS):
        _write(repo, f"t{n:03d}", _readme(f"t{n:03d}").replace("thread:work", "thread:elsewhere"))
    _write(repo, "child", _readme("child"))
    _commit(repo, 2)
    _cold()
    seen = []
    real_history = threads._history

    def history(repo, tip, paths):
        seen.extend(paths)
        return real_history(repo, tip, paths)

    monkeypatch.setattr(threads, "_history", history)
    filtered = threads.thread_table(home, [], "thread:work")
    assert [row["thread"] for row in filtered] == ["child"]
    assert seen == ["threads/child/README.md"]
    all_rows = threads.thread_table(home, [])
    children = [row for row in all_rows if row["opened-by"] == "thread:work"]
    assert [{k: v for k, v in row.items() if k != "now"} for row in children] == [
        {k: v for k, v in row.items() if k != "now"} for row in filtered
    ]


def _seated(tmp_path, count):
    init_self(tmp_path)
    repo = tmp_path / "self"
    for n in range(count):
        _write(repo, f"t{n:03d}", _readme(f"t{n:03d}"))
        # Two bytes a letter: the batch is cut by bytes, not by characters.
        (repo / f"threads/t{n:03d}/seat").write_text(f"note: é{n}\nbody: claude/core{n}\n", encoding="utf-8")
    _commit(repo, 2)
    _cold()
    return Home(tmp_path)


def _processes(monkeypatch):
    import subprocess
    started, real = [], subprocess.Popen.__init__

    def init(self, argv, *args, **kwargs):
        started.append(argv)
        real(self, argv, *args, **kwargs)

    monkeypatch.setattr(subprocess.Popen, "__init__", init)
    return started


def test_a_cold_table_starts_no_process_per_child(tmp_path, monkeypatch):
    """640 children cost one ``git cat-file`` each: 7 s of the first boundary after a reload."""
    home = _seated(tmp_path, THREADS)
    started = _processes(monkeypatch)
    rows = {row["thread"]: row for row in threads.thread_table(home, [], "thread:work")}
    assert len(rows) == THREADS and len(started) < 15, started
    kept = threads._ROWS[home.root / "self"]
    assert [kept[f"t{n:03d}"][1][1] for n in range(THREADS)] == [f"claude/core{n}" for n in range(THREADS)]


def test_the_loom_reads_mains_history_ahead_of_the_first_boundary(tmp_path, monkeypatch):
    import threading
    home, readers, real = _seated(tmp_path, THREADS), [], threads._history

    def history(*args):
        readers.append(threading.current_thread())
        return real(*args)

    monkeypatch.setattr(threads, "_history", history)
    monkeypatch.setattr(loom._StartLane, "warm", lambda lane, warm=loom._StartLane.warm: (warm(lane), lanes.append(lane)))
    lanes, stop = [], threading.Event()

    def ticked(*args, **kwargs):
        lanes[0].executor.submit(int).result(30)  # the worker is past the read
        assert len(threads.thread_table(home, [], "thread:work")) == THREADS
        stop.set()

    monkeypatch.setattr(loom, "tick_once", ticked)
    monkeypatch.setattr(usage, "reading", lambda *args, **kwargs: None)  # no provider is asked
    loom.run(home.root, stop=stop, tick=0.01)
    assert stop.is_set() and [t is threading.main_thread() for t in readers] == [False]


def test_a_history_that_cannot_be_read_ahead_leaves_the_loom_running(tmp_path, monkeypatch):
    home = _seated(tmp_path, 1)
    monkeypatch.setattr(threads, "warm_main_rows", lambda home: 1 / 0)
    lane = loom._StartLane(home)
    lane.warm()
    assert lane.executor.submit(int).result(30) == 0
    lane.close({})
    assert "main's history was not read ahead" in (home.root / "loom/loom.log").read_text()
