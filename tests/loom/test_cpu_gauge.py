"""The CPU gauge: one ``gauge:`` line a minute, by thread name, from the kernel's per-thread clock."""
import threading
import time

from brr.loom.runtime.cpugauge import Gauge, shares, thread_cpu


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
    assert line.startswith("gauge: cpu 30% of a core over 60s; MainThread 20% board 6%; unread 4%; bodies 4; read ")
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
