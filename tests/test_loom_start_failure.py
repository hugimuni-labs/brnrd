"""When the loom cannot start, the cause is said once in words and `loom status` keeps it."""
import json
import subprocess

import pytest

from brr.daemon_install import macos
from brr.loom.runtime import service, setup_channel
from brr.loom.runtime.home import Home

REFUSED = 'Bootstrap failed: 125: Domain does not support specified action'


def launchctl(bootstrap_rc, *, running=False):
    """A launchctl that knows nothing of the service, then answers `bootstrap` with this status."""
    def run(argv, **_kw):
        verb = argv[1]
        if verb == 'bootstrap':
            return subprocess.CompletedProcess(argv, bootstrap_rc, '', REFUSED if bootstrap_rc else '')
        if verb == 'print':
            if running:
                return subprocess.CompletedProcess(argv, 0, 'state = running\npid = 4242\n', '')
            return subprocess.CompletedProcess(argv, 113, '', 'not found')
        return subprocess.CompletedProcess(argv, 0, '', '')
    return run


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A home with a plist in a fake ~/Library/LaunchAgents; nothing touches this machine's launchd."""
    home = tmp_path / 'brnrd'
    (home / 'loom').mkdir(parents=True)
    agents = tmp_path / 'user'
    plist = macos.plist_path(home=agents, label=service.LABEL)
    plist.parent.mkdir(parents=True)
    import plistlib
    plist.write_bytes(plistlib.dumps({'Label': service.LABEL, 'WorkingDirectory': str(home)}))
    monkeypatch.setenv('BRNRD_HOME', str(home))
    return home, agents


def loom(argv, mac, run, **kw):
    home, agents = mac
    return service.main(argv, run=run, agents_home=agents, sleep=lambda _s: None,
                        pid_alive=lambda _p: True, poll_timeout=0.0, system='Darwin', **kw)


def test_status_keeps_the_last_start_error_until_a_start_works(mac, capsys):
    assert loom(['start'], mac, launchctl(125)) == 1
    capsys.readouterr()
    assert loom(['status'], mac, launchctl(0)) == 0
    out = capsys.readouterr().out
    line = next(l for l in out.splitlines() if l.startswith('last start:'))
    assert line.startswith('last start: failed at ') and 'Z: ' in line
    assert line.endswith(REFUSED)
    assert json.loads((mac[0] / 'loom' / 'last-start.json').read_text())['reason'] == REFUSED
    # A start that finds the loom running clears it.
    assert loom(['start'], mac, launchctl(0, running=True)) == 0
    capsys.readouterr()
    loom(['status'], mac, launchctl(0))
    assert 'last start' not in capsys.readouterr().out


def test_install_failure_records_the_error_line_not_the_receipt(mac, capsys, monkeypatch):
    monkeypatch.setattr(service, '_replace', lambda *a, **k: 'nothing')
    monkeypatch.setattr(service, '_point_entry', lambda: 'x')
    monkeypatch.setattr(service, '_refuse_source', lambda dev: None)
    monkeypatch.setattr(service, '_refuse_prefix', lambda: None)
    monkeypatch.setattr(service, '_settle_body', lambda home, write: ('claude', 'test'))
    monkeypatch.setattr(service, '_settle_forge', lambda home, write: 'none')
    assert loom(['install', '--home', str(mac[0])], mac, launchctl(125)) == 1
    assert 'pid: -' in capsys.readouterr().out  # the receipt still prints for `brnrd loom install` itself
    assert service._last_start_line(mac[0]).endswith(REFUSED)


def test_setup_says_the_cause_in_words_for_a_remote_shell(mac, monkeypatch, capsys):
    home = Home(mac[0], 'aaaa')
    monkeypatch.setattr(service, 'main', lambda argv: print(REFUSED) or print('interpreter: x') or print('pid: -') or 1)
    with pytest.raises(ValueError) as caught:
        setup_channel._run_loom(home, setup_channel._loom_settings(home))
    words = str(caught.value)
    assert 'signed in at this Mac' in words
    assert f'brnrd runtime loom --home {mac[0]}' in words
    assert 'brnrd loom start' in words
    for receipt_line in ('interpreter:', 'pid:', 'forge:', 'entry:'):
        assert receipt_line not in words
    assert 'interpreter:' not in capsys.readouterr().out


def test_setup_names_any_other_failure_by_its_first_line(mac, monkeypatch, capsys):
    home = Home(mac[0], 'aaaa')
    monkeypatch.setattr(service, 'main', lambda argv: print('the plist is unreadable') or print('pid: -') or 1)
    with pytest.raises(ValueError) as caught:
        setup_channel._run_loom(home, setup_channel._loom_settings(home))
    assert str(caught.value).startswith('brnrd did not start: the plist is unreadable')
    assert 'last start' in str(caught.value)
    assert 'pid:' not in str(caught.value)


def test_status_hides_an_old_failure_while_the_loom_runs(mac, capsys):
    """RunAtLoad can start the loom at the next login without going through `loom start`."""
    assert loom(['start'], mac, launchctl(125)) == 1
    capsys.readouterr()
    assert loom(['status'], mac, launchctl(0, running=True)) == 0
    out = capsys.readouterr().out
    assert 'state: running' in out and 'last start' not in out
    assert (mac[0] / 'loom' / 'last-start.json').is_file()  # status stays read-only


@pytest.mark.parametrize('active,shown', [('active', False), ('failed', True)])
def test_linux_status_hides_an_old_failure_while_the_unit_is_active(tmp_path, monkeypatch, capsys, active, shown):
    from brr.daemon_install import linux
    home = tmp_path / 'brnrd'
    (home / 'loom').mkdir(parents=True)
    unit = tmp_path / 'brnrd-loom.service'
    unit.write_text(f'[Service]\nWorkingDirectory={home}\n', encoding='utf-8')
    monkeypatch.setattr(linux, 'unit_path', lambda _unit: unit)
    service._record_start(home, REFUSED)

    def run(argv, **_kw):
        out = f'ActiveState={active}\nMainPID=4242\n' if 'ActiveState' in argv else ''
        return subprocess.CompletedProcess(argv, 0, out, '')

    assert service.main(['status'], run=run, pid_alive=lambda _p: True, system='Linux') == 0
    out = capsys.readouterr().out
    assert f'state: {active}' in out
    assert ('last start: failed' in out) is shown
