"""Clock refresh and recovery run through the process loop."""
import gc
import os
import sys
import threading
import time
import subprocess

import pytest

from brr.loom.runtime import config, loom, usage
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts
from _step import write_thread


@pytest.mark.parametrize(("initial", "during"), [(2000, 7000), (0, 0), (9000, 9000)])
def test_loom_cli_ticks_with_a_larger_gc_budget(tmp_path, monkeypatch, initial, during):
    from brr.loom.runtime import verbs_loom

    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    seen = []
    deadline = time.monotonic() + 30

    def after_tick(*args):
        seen.append(gc.get_threshold())
        # The router row never waits on a busy ledger lock: it may land on a later tick.
        if any(f.kind == "router" for f in read_facts(Home(tmp_path))) or time.monotonic() > deadline:
            return True
        time.sleep(.01)
        return False

    monkeypatch.setattr(loom, '_pause', after_tick)
    thresholds = gc.get_threshold()
    gc.set_threshold(initial, 11, 12)
    try:
        assert verbs_loom._loom(['--home', str(tmp_path), '--adapter', 'fake']) == 0
        assert set(seen) == {(during, 11, 12)}
        assert any(f.kind == "router" for f in read_facts(Home(tmp_path)))
        assert gc.get_threshold() == (initial, 11, 12)
    finally:
        gc.set_threshold(*thresholds)


def test_bad_config_keeps_inputs_and_ticks_on_last_good_snapshot(tmp_path, monkeypatch):
    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    path = tmp_path / 'loom/config.toml'
    good = path.read_text()
    stop = threading.Event()
    seen = []
    real_step = loom.tick_once
    monkeypatch.setattr(usage, 'shells', lambda home: ())

    def step(home, bodies, adapter, core, router):
        # Exercise actual input/route/output callers with the invalid file.
        real_step(home, bodies, adapter, core, router)
        seen.append(config.load_config(home.root))
        if len(seen) == 1:
            path.write_text(good + '\nunknown_key = "future"\n')
        elif len(seen) == 3:
            path.write_text(good + '\nname = "recovered"\n')
        elif len(seen) == 4:
            stop.set()
    monkeypatch.setattr(loom, 'tick_once', step)
    loom.run(tmp_path, stop=stop, tick=.001)
    assert [c.name for c in seen] == [None, None, None, 'recovered']
    notices = [f for f in read_facts(Home(tmp_path)) if f.id.startswith('loom/config-error-')]
    assert len(notices) == 1
    assert 'unknown_key' in notices[0].data['body']


def test_runtime_touch_requests_same_argv_exec_without_stopping_bodies(tmp_path, monkeypatch):
    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    source = tmp_path / 'runtime'
    source.mkdir()
    module = source / 'loom.py'
    module.write_text('# runtime\n')
    monkeypatch.setattr(loom, '__file__', str(module))
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    calls = []
    monkeypatch.setattr(loom.os, 'execv', lambda *args: calls.append(args))
    monkeypatch.setattr(loom, '_end_group', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('body stopped')))
    body = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                            start_new_session=True)
    def step(home, bodies, *args):
        bodies['survivor'] = loom.Body('survivor', 'brnrd', 1, body)
        stat = module.stat()
        os.utime(module, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1))
    monkeypatch.setattr(loom, 'tick_once', step)
    try:
        loom.run(tmp_path, stop=threading.Event())
        assert calls == [(sys.executable, [sys.executable, *sys.orig_argv[1:]])]
        assert body.poll() is None
    finally:
        body.kill()
        body.wait(timeout=30)


def test_loop_refreshes_all_resolved_usage_shells_every_ten_minutes(tmp_path, monkeypatch):
    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    for name in ('local', 'no-gauge'):
        folder = tmp_path / 'loom/bodies' / name
        folder.mkdir(parents=True)
        (folder / 'run').touch()
        if name == 'local':
            (folder / 'usage').touch()
    expected = set(usage.shells(Home(tmp_path)))
    assert 'local' in expected and 'no-gauge' not in expected
    stop = threading.Event()
    now = [100.]
    monkeypatch.setattr(loom.time, 'monotonic', lambda: now[0])
    calls = []
    monkeypatch.setattr(usage, 'reading', lambda home, shell: calls.append((now[0], shell)))
    monkeypatch.setattr(loom, 'tick_once', lambda *args: None)
    def pause(*args):
        now[0] += 300
        if now[0] > 1300:
            stop.set()
        return stop.is_set()
    monkeypatch.setattr(loom, '_pause', pause)
    loom.run(tmp_path, stop=stop)
    assert calls == [(at, shell) for at in (100., 700., 1300.) for shell in sorted(expected)]


@pytest.mark.parametrize("setting", [
    'lease_remote = "https://example.invalid/self.git"',
    'lease_mode = "strict"',
    'router_ttl = 180',
    'forge_token = "command: gh auth token"',
])
def test_lease_config_change_fences_before_next_input_or_route(tmp_path, monkeypatch, setting):
    from brr.loom.runtime.connector import Inputs
    from brr.daemon2.leases import LocalLeaseAuthority
    from brr.loom.runtime.config import loom_clock

    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    path = tmp_path / 'loom/config.toml'
    good = path.read_text()
    stop = threading.Event()
    real_step = loom.tick_once
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    polls, routes, execs = [], [], []
    monkeypatch.setattr(Inputs, 'step', lambda self: polls.append(path.read_text()))

    changed, changed_at = [], []

    def step(home, bodies, adapter, core, router):
        armed_before = router.armed()
        real_step(home, bodies, adapter, core, router)
        routes.append(router.lease)
        if armed_before and not changed:
            # On the first iteration armed at the top (whose inputs.step
            # already polled the good config), change a lease setting: the
            # next iteration must fence and re-exec before any further poll.
            changed.append(True)
            changed_at.append(len(routes))
            path.write_text(good + '\n' + setting + '\n')
        if len(routes) >= 50:
            stop.set()

    def execute(*args):
        authority = LocalLeaseAuthority(tmp_path / 'ledger/leases', clock=loom_clock)
        assert not authority.authorize(routes[-1])
        execs.append(args)

    monkeypatch.setattr(loom, 'tick_once', step)
    monkeypatch.setattr(loom.os, 'execv', execute)
    loom.run(tmp_path, stop=stop, tick=.001)
    assert changed and changed_at[0] >= 2
    assert len(routes) == changed_at[0], "a route call ran after the config change"
    assert polls == [good]
    assert execs == [(sys.executable, [sys.executable, *sys.orig_argv[1:]])]


def test_taken_board_port_reaches_the_boundary_without_stopping_the_loop(tmp_path, monkeypatch):
    import socket
    from brr.loom.runtime.board import Parts
    from brr.loom.runtime.health import body_line

    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    stop = threading.Event()
    ticks = []
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    monkeypatch.setattr(Parts, 'run', lambda self: None)
    monkeypatch.setenv('BRNRD_FRONTEND_DIR', str(tmp_path / 'no-build'))

    def step(*args):
        ticks.append(True)
        stop.set()

    monkeypatch.setattr(loom, 'tick_once', step)
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', 0))
        taken.listen()
        port = taken.getsockname()[1]
        path = tmp_path / 'loom/config.toml'
        path.write_text(path.read_text() + f'\nboard_port = "{port}"\n')
        loom.run(tmp_path, stop=stop, tick=.001)
    home = Home(tmp_path)
    line = body_line(read_facts(home), home.install_id())
    assert ticks == [True]
    assert 'body: board ' in line and f'board port {port}:' in line
    assert 'Address already in use' in line


def test_started_board_logs_its_url_and_status_shows_it(tmp_path, monkeypatch):
    import socket
    from brr.loom.runtime import service
    from brr.loom.runtime.board import Parts

    write_thread(tmp_path, 'brnrd', 'Brnrd', 'quit-now')
    stop = threading.Event()
    seen = []
    monkeypatch.setattr(usage, 'shells', lambda home: ())
    monkeypatch.setattr(Parts, 'run', lambda self: None)
    monkeypatch.setenv('BRNRD_FRONTEND_DIR', str(tmp_path / 'no-build'))

    def step(*args):
        seen.append(service._board_line(tmp_path))
        stop.set()

    monkeypatch.setattr(loom, 'tick_once', step)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    path = tmp_path / 'loom/config.toml'
    path.write_text(path.read_text() + f'\nboard_port = "{port}"\n')
    loom.run(tmp_path, stop=stop, tick=.001)
    url = f'http://127.0.0.1:{port}'
    assert seen == [f'board: {url}']
    assert f'board: serving {url}' in (tmp_path / 'loom/loom.log').read_text()
