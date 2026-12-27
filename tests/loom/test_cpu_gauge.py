"""The CPU gauge: one ``gauge:`` line a minute, by thread name, from the kernel's per-thread clock."""
import threading
import time

from brr.loom.runtime.cpugauge import Gauge, shares, thread_cpu
from brr.loom.runtime import tally


def test_the_real_read_ranks_a_burning_thread_over_a_sleeping_one():
    stop = threading.Event()

    def burn():
        while not stop.is_set():
            sum(range(2000))

    burner = threading.Thread(target=burn, name="gauge-burner")
    sleeper = threading.Thread(target=stop.wait, name="gauge-sleeper")
    burner.start(), sleeper.start()
    try:
        before = thread_cpu()
        time.sleep(0.4)
        after = thread_cpu()
    finally:
        stop.set(), burner.join(), sleeper.join()
    assert before is not None and after is not None, "this platform has no per-thread read"
    by = shares(before, after, 0.4)
    assert by["gauge-burner"] > by["gauge-sleeper"]
    assert by["gauge-burner"] > by["MainThread"]


def test_shares_drop_a_thread_that_ended_and_count_one_born_in_the_window():
    before = {1: ("old", 1.0), 2: ("gone", 5.0)}
    after = {1: ("old", 1.5), 3: ("new", 0.25)}
    assert shares(before, after, 1.0) == {"old": 0.5, "new": 0.25}


def test_a_reused_ident_under_another_name_counts_as_a_new_thread():
    assert shares({1: ("a", 9.0)}, {1: ("b", 0.5)}, 1.0) == {"b": 0.5}


def test_no_read_gives_no_thread_numbers_and_never_raises():
    assert thread_cpu(reader=lambda ident: 1 / 0) is None

    def refuse():
        raise OSError("no read here")

    lines, now, cpu = [], [0.0], [0.0]
    gauge = Gauge(lines.append, lambda: 3, clock=lambda: now[0], usage=lambda: cpu[0], threads=lambda: None)
    for _ in range(3):
        gauge.step()
        now[0] += 60
        cpu[0] += 12.0
    assert len(lines) == 2 and lines[0].startswith("gauge: cpu 20% of a core over 60s; threads unread; bodies 3")
    broken = Gauge(lines.append, lambda: 1, clock=lambda: now[0], usage=refuse)
    broken.step()
    now[0] += 60
    broken.step()  # a failed read says nothing and does not raise
    assert len(lines) == 2


def test_the_line_names_threads_over_the_floor_and_what_no_thread_accounts_for():
    lines, now, cpu = [], [0.0], [0.0]
    reads = iter([{1: ("MainThread", 0.0), 2: ("board", 0.0), 3: ("tiny", 0.0)},
                  {1: ("MainThread", 12.0), 2: ("board", 3.6), 3: ("tiny", 0.1)}])
    gauge = Gauge(lines.append, lambda: 4, clock=lambda: now[0], usage=lambda: cpu[0], threads=lambda: next(reads))
    gauge.step()
    now[0], cpu[0] = 60.0, 18.0  # 30% of a core, 15.7 seconds of it read
    gauge.step()
    (line,) = lines
    assert line.startswith("gauge: cpu 30% of a core over 60s; MainThread 20% board 6%; unread 4%; bodies 4; "
                           "tick 0/0ms board 0/0ms recompute 0/0ms scan 0/0ms append 0/0ms; read ")
    assert "tiny" not in line


def test_steps_inside_the_minute_do_nothing():
    lines, now, cpu = [], [0.0], [0.0]
    gauge = Gauge(lines.append, lambda: 0, clock=lambda: now[0], usage=lambda: cpu[0], threads=lambda: None)
    gauge.step()
    for _ in range(50):
        now[0] += 1.0
        gauge.step()
    assert len(lines) == 0


def test_a_platform_without_the_read_gives_none_on_any_host(monkeypatch, tmp_path):
    import sys

    from brr.loom.runtime import cpugauge

    monkeypatch.setattr(sys, "platform", "sunos5")  # no reader for it, whatever this host is
    assert cpugauge._reader() is None
    assert thread_cpu() is None
    monkeypatch.setattr(sys, "platform", "linux")  # Linux with no task tree: the tasks argument, not this host's /proc
    assert cpugauge._linux(str(tmp_path / "absent")) is None
    real = cpugauge._linux  # bound first: the patch below replaces the name it would look up
    monkeypatch.setattr(cpugauge, "_linux", lambda: real(str(tmp_path / "absent")))
    assert cpugauge._reader() is None
    assert thread_cpu() is None
    _task(tmp_path, 1, schedstat="1000000000 0 0\n")  # the same patch on a tree that exists reads
    monkeypatch.setattr(cpugauge, "_linux", lambda: real(str(tmp_path)))
    assert cpugauge._reader() is not None


def _task(root, tid, schedstat=None, stat=None):
    (root / str(tid)).mkdir()
    if schedstat is not None:
        (root / str(tid) / "schedstat").write_text(schedstat)
    if stat is not None:
        (root / str(tid) / "stat").write_text(stat)


def test_linux_reads_a_task_tree_by_tid(tmp_path, monkeypatch):
    """Parsed against a fake /proc/self/task, since this machine cannot run the real one."""
    from types import SimpleNamespace as Thread

    import pytest

    from brr.loom.runtime import cpugauge

    monkeypatch.setattr(cpugauge.os, "sysconf", lambda name: 100)
    _task(tmp_path, 11, schedstat="2500000000 1200 7\n")
    fields = ["S"] + ["0"] * 10 + ["300", "50"] + ["0"] * 30  # utime 300, stime 50 ticks at 100 Hz
    _task(tmp_path, 12, stat="12 (loom parts) " + " ".join(fields) + "\n")
    read = cpugauge._linux(str(tmp_path))
    assert read(Thread(native_id=11)) == 2.5
    assert read(Thread(native_id=12)) == 3.5
    with pytest.raises(FileNotFoundError):  # a thread that ended is a missing directory
        read(Thread(native_id=99))
    assert cpugauge._linux(str(tmp_path / "absent")) is None


def test_the_line_prints_the_difference_of_the_counts_and_a_zero_as_a_zero():
    lines, now = [], [0.0]
    reads = iter([{"tick": (10, 1.0), "scan": (5, 0.5)}, {"tick": (22, 1.41), "scan": (12, 0.535), "append": (30, 0.06)}])
    gauge = Gauge(lines.append, lambda: 2, clock=lambda: now[0], usage=lambda: 0.0, threads=lambda: None,
                  tallies=lambda: next(reads))
    gauge.step()
    now[0] = 60.0
    gauge.step()
    (line,) = lines
    assert "tick 12/410ms board 0/0ms recompute 0/0ms scan 7/35ms append 30/60ms" in line


def test_a_counted_act_moves_its_row_by_one_and_a_probe_adds_the_threads_cpu():
    before = tally.snapshot()

    @tally.counted("scan")
    def work():
        sum(range(200000))
        return 7

    assert work() == 7
    with tally.probe("recompute"):
        pass
    after = tally.snapshot()
    assert after["scan"][0] - before.get("scan", (0, 0.0))[0] == 1
    assert after["scan"][1] > before.get("scan", (0, 0.0))[1]
    assert after["recompute"][0] - before.get("recompute", (0, 0.0))[0] == 1


def test_the_acts_the_line_names_are_counted_where_they_happen(tmp_path):
    """One append and one forced scan through the real callers move ``append`` and ``scan`` by one each."""
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import LedgerReader, inject_letter

    home = Home(tmp_path)
    home.facts_dir().mkdir(parents=True, exist_ok=True)
    before = tally.snapshot()
    inbox = tmp_path / "self" / "threads" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "README.md").write_text("# inbox\n")
    inject_letter(tmp_path, to="thread:inbox", body="one")
    LedgerReader().now(home)
    after = tally.snapshot()
    for name in ("append", "scan"):
        assert after[name][0] - before.get(name, (0, 0.0))[0] == 1, name


def test_a_second_line_names_every_other_row_biggest_first_and_leaves_the_work_rows_out():
    lines, now = [], [0.0]
    reads = iter([{"tick": (1, 0.0), "step.parts": (0, 0.0)},
                  {"tick": (5, 0.5), "step.parts": (4, 0.3), "tick.route": (5, 0.12), "rc.beads": (2, 0.0004)}])
    gauge = Gauge(lines.append, lambda: 0, clock=lambda: now[0], usage=lambda: 0.0, threads=lambda: None,
                  tallies=lambda: next(reads))
    gauge.step()
    now[0] = 60.0
    gauge.step()
    assert lines[1] == "gauge: steps step.parts 4/300ms tick.route 5/120ms"


def test_laps_add_the_cpu_between_marks_to_prefixed_rows_and_a_guarded_step_is_counted():
    from brr.loom.runtime.health import Health
    before = tally.snapshot()
    lap = tally.laps("tick")
    sum(range(100000))
    lap("one")
    lap("two")
    health = Health.__new__(Health)
    health.streaks, health.episodes = {}, {}
    health.guard("lapstep", lambda: None, backoff=False)
    after = tally.snapshot()
    for name in ("tick.one", "tick.two", "step.lapstep"):
        assert after[name][0] - before.get(name, (0, 0.0))[0] == 1, name
    assert after["tick.one"][1] > after["tick.two"][1]


def test_a_real_tick_counts_its_stages(tmp_path):
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.loom import tick_once
    from brr.loom.runtime.router import Router
    from _step import write_thread
    root = tmp_path / "home"
    write_thread(root, "w-1", "# parent\n", "quit-now", wait="0")
    home = Home(root)
    router = Router(home)
    before = tally.snapshot()
    tick_once(home, {}, "fake", "haiku", router)
    after = tally.snapshot()
    for name in ("tick", "tick.read", "tick.ingest.begin", "tick.ingest.ports", "tick.ingest.landed",
                 "tick.ingest.opened", "tick.bodies", "tick.observe", "tick.route", "tick.speak"):
        assert after[name][0] - before.get(name, (0, 0.0))[0] == 1, name


def test_tick_wall_max_is_separate_from_window_cpu_and_resets(monkeypatch):
    from brr.loom.runtime import tally
    tally.take_wall_max()
    clock = iter([1.0, 1.4, 2.0, 2.1])
    monkeypatch.setattr(tally.time, 'monotonic', lambda: next(clock))
    @tally.counted('tick')
    def tick():
        pass
    tick()
    tick()
    assert abs(tally.take_wall_max() - 0.4) < 1e-9
    assert tally.take_wall_max() == 0


def test_gauge_prints_completed_tick_wall_max_distinct_from_cpu():
    lines, now = [], [0.0]
    peaks = iter([99.0, 0.125])
    gauge = Gauge(lines.append, lambda: 0, clock=lambda: now[0], usage=lambda: 0.0,
                  threads=lambda: None, wall_max=lambda: next(peaks))
    gauge.step()
    now[0] = 60.0
    gauge.step()
    assert 'tick 0/0ms' in lines[0]
    assert 'tick_wall_max 125.0ms' in lines[0]


def test_checkpoint_fallback_counts_are_reported_each_window():
    lines, now = [], [0.0]
    counter = "checkpoint_fallback.advance.late-fact"
    tallies = iter([{counter: (4, 0)}, {counter: (7, 0)}, {counter: (7, 0)}])
    gauge = Gauge(lines.append, lambda: 0, clock=lambda: now[0], usage=lambda: 0.0,
                  threads=lambda: None, tallies=lambda: next(tallies))
    for instant in (0, 60, 120):
        now[0] = instant
        gauge.step()
    assert len(lines) == 2
    assert lines[0].endswith("checkpoint_fallback advance.late-fact=3")
    assert lines[1].endswith("checkpoint_fallback 0")


def test_steps_name_wall_delay_even_when_no_cpu_is_used(monkeypatch):
    before = tally.snapshot()
    monkeypatch.setattr(tally.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(tally.time, "thread_time", lambda: 2.0)
    lap = tally.laps("observe", wall=True)
    monkeypatch.setattr(tally.time, "monotonic", lambda: 78.0)
    lap("displace")
    steps = Gauge._steps(before, tally.snapshot())
    assert "wall.observe.displace 1/68000ms" in steps
