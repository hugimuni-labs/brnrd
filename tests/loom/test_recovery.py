"""Drive the lease-independent monitor and an actual child with a stub CLI."""
import json
import os
from types import SimpleNamespace

import pytest

from brr.loom.runtime import launcher, recovery
from _step import wait_until


@pytest.mark.parametrize('armed,peer,errors,expected', [
    (True, None, {}, None),
    (False, ('bbbb', 2), {}, None),
    (False, None, {}, 'inbox lease unavailable'),
    (True, None, {'inputs': 1}, 'connector inputs failed'),
    (False, None, {'tick_once': 1}, 'tick failed'),
])
def test_watch(tmp_path, monkeypatch, armed, peer, errors, expected):
    calls = []
    monkeypatch.setattr(recovery, 'request_recovery', lambda home, why: calls.append(why))
    watch = recovery.RecoveryWatch(SimpleNamespace(root=tmp_path))
    router = SimpleNamespace(following=lambda: peer)
    watch.sample = (0, 'startup stalled')
    watch.observe(router, armed, errors)
    watch.check(119)
    watch.check(120)
    watch.check(121)
    if expected:
        assert len(calls) == 1 and calls[0].startswith(expected)
    else:
        assert not calls


def test_stalled_start_without_opt_in(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('must not launch an agent')
    monkeypatch.setattr(launcher.subprocess, 'Popen', forbidden)
    watch = recovery.RecoveryWatch(SimpleNamespace(root=tmp_path))
    watch.check(watch.sample[0] + 121)
    record = tmp_path / 'loom/recovery/requested.json'
    assert json.loads(record.read_text())['reason'].startswith('startup stalled')
    launcher.request_recovery(tmp_path, 'second failure')
    assert json.loads(record.read_text())['reason'].startswith('startup stalled')


def test_lease_failure_starts_isolated_session(tmp_path, monkeypatch):
    folder = tmp_path / 'loom/recovery'
    folder.mkdir(parents=True)
    (folder / 'codex').write_text('on')
    stub = tmp_path / 'codex'
    stub.write_text("""#!/bin/sh
set -eu
test -z "${TEST_SECRET:-}"
test -f src/brr/loom/runtime/router.py
test ! -e .git
test ! -e loom/config.toml
printf '%s' "$*" > report.md
""")
    stub.chmod(0o700)
    monkeypatch.setenv('TEST_SECRET', 'not for child')
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.delenv('BRNRD_START_ROOT', raising=False)
    watch = recovery.RecoveryWatch(SimpleNamespace(root=tmp_path))
    watch.observe(SimpleNamespace(following=lambda: None), False, {})
    watch.check(watch.sample[0] + 121)
    def report():
        return next(folder.glob('attempt-*/report.md'), None)
    wait_until(lambda: report() and report().stat().st_size, 15, lambda: (folder / 'session.log').read_text())
    text = report().read_text()
    assert '--sandbox workspace-write' in text and 'inbox lease unavailable' in text
    assert len(list(folder.glob('attempt-*'))) == 1


def test_recovered_inbox_receives_incident_once_across_restart(tmp_path):
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import read_facts

    home = Home(tmp_path, install='aaaa')
    launcher.request_recovery(tmp_path, 'tick failed')
    router = SimpleNamespace(following=lambda: ('bbbb', 1))
    watch = recovery.RecoveryWatch(home)
    watch.observe(router, False, {})
    assert not [f for f in read_facts(home) if f.kind == 'letter']
    watch.observe(router, True, {})
    recovery.RecoveryWatch(home).observe(router, True, {})
    letters = [f for f in read_facts(home) if f.kind == 'letter']
    assert len(letters) == 1
    assert 'requested.json' in letters[0].data['body']
