"""Exclusive live counters conserve CPU, calls, exceptions and thread ownership."""
import subprocess
import threading
from types import SimpleNamespace
import pytest
from brr.loom.runtime import tally
from brr.loom.runtime.cpugauge import Gauge


@pytest.fixture
def cpu(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(tally.time, 'thread_time', lambda: now[0])
    monkeypatch.setattr(tally, '_rows', {})
    return now


def test_nested_stage_cpu_is_disjoint_and_other_keeps_the_gaps(cpu):
    @tally.partitioned('live', ('observe', 'git'))
    def work():
        cpu[0] += 1
        with tally.stage('observe'):
            cpu[0] += 2
            with tally.stage('git'):
                cpu[0] += 3
            cpu[0] += 4
        cpu[0] += 5
        return 'same result'
    assert work() == 'same result'
    assert tally.snapshot() == {'live.other': (1, 6), 'live.observe': (1, 6), 'live.git': (1, 3)}
    assert sum(v[1] for v in tally.snapshot().values()) == 15


def test_recursive_category_counts_calls_once_each_without_counting_cpu_twice(cpu):
    @tally.stage_counted('observe')
    def child(n):
        cpu[0] += 1
        if n:
            child(n-1)
    tally.partitioned('live')(lambda: child(2))()
    assert tally.snapshot()['live.observe'] == (3, 3)


def test_raising_work_is_not_swallowed_and_the_scope_is_restored(cpu):
    @tally.partitioned('live')
    def work():
        with tally.stage('observe'):
            cpu[0] += 2
            raise ValueError('same failure')
    with pytest.raises(ValueError, match='same failure'):
        work()
    before = tally.snapshot()
    assert before['live.observe'] == (1, 2)
    assert getattr(tally._split, 'state', None) is None
    tally.stage_counted('outside')(lambda: None)()
    assert tally.snapshot() == before


def test_process_wrappers_keep_arguments_results_and_count_only_parent_cpu(cpu, monkeypatch):
    seen = []
    result = object()
    def run(*a, **k):
        seen.append((a, k));cpu[0] += 2
        return result
    proc = SimpleNamespace(wait=lambda **k: (seen.append(k), cpu.__setitem__(0, cpu[0]+4), 7)[2])
    def popen(*a, **k):
        seen.append((a,k));cpu[0] += 3
        return proc
    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setattr(subprocess, 'Popen', popen)
    @tally.partitioned('live')
    def work():
        assert tally.measured_run(['git', 'status'], check=True) is result
        assert tally.measured_run(['ps'], capture_output=True) is result
        assert tally.measured_popen(['body'], start_new_session=True) is proc
        assert tally.measured_wait(proc, timeout=1) == 7
    work()
    assert seen == [((['git','status'],), {'check': True}), ((['ps'],), {'capture_output': True}),
                    ((['body'],), {'start_new_session': True}), {'timeout': 1}]
    assert tally.snapshot()['live.git'] == (1, 2)
    assert tally.snapshot()['live.subprocess'] == (3, 9)


def test_a_child_thread_does_not_inherit_the_callers_partition():
    before = tally.snapshot()
    @tally.partitioned('isolation')
    def work():
        child = threading.Thread(target=tally.stage_counted('child')(lambda: None))
        child.start();child.join()
    work()
    assert 'isolation.child' not in tally.snapshot()
    assert tally.snapshot()['isolation.other'][0] == before.get('isolation.other', (0,0))[0] + 1


def test_active_partition_zero_cpu_and_zero_calls_are_visible_in_the_real_gauge():
    before = {'bodycpu.other': (1,1.0), 'bodycpu.git': (0,0.0)}
    after = {'bodycpu.other': (2,1.0), 'bodycpu.git': (0,0.0)}
    line = Gauge._steps(before, after)
    assert 'bodycpu.other 1/0ms' in line and 'bodycpu.git 0/0ms' in line
    assert Gauge._steps(after, after) == ''
