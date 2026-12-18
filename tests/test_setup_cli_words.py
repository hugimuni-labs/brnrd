"""What `brnrd setup` tells a person who already has a home.

Sasha, on 0.8.0, ran `brnrd setup`, `brnrd setup help` and `brnrd setup -h`
trying to add Claude. Status hid the next command when a door was dark,
`help` pointed at `brnrd gate setup`, and `-h` listed flags with no words.
These go through `cli.main` with an argv, the way that transcript did.
"""
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from brr.loom.runtime.adapters import prefer, set_order
from brr.loom.runtime.config import seed_config, set_value
from brr.loom.runtime.home import Home


def _home(tmp_path, connectors=None, body=None, order=None):
    root = tmp_path / 'home'
    root.mkdir()
    seed_config(root)
    if connectors is not None:
        set_value(root, 'connectors', connectors)
    home = Home(root)
    if body:
        prefer(home, 'default', body)
    if order is not None:
        set_order(home, order)
    return root


def _run(argv):
    from brr import cli
    out, err = io.StringIO(), io.StringIO()
    code = 0
    try:
        with redirect_stdout(out), redirect_stderr(err):
            result = cli.main(list(argv))
        if isinstance(result, int):
            code = result
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def quiet_harness(monkeypatch):
    """No real harness CLI: a fuel check must not start Claude or Codex."""
    found = {}
    monkeypatch.setattr(
        'brr.loom.runtime.setup_channel.shutil.which',
        lambda name: found.get(name),
    )
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.agy_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.copilot_body.find_binary', lambda: None)
    monkeypatch.setattr(
        'brr.loom.runtime.service._windows',
        lambda home, shell: [
            {'name': 'session', 'left_pct': 80},
            {'name': 'week', 'left_pct': 70},
        ],
    )
    return found


def test_the_package_under_test_is_this_checkout():
    """The suite imports the tree that holds this file, not another install."""
    import brr
    src = Path(brr.__file__).resolve().parents[1]
    assert src == Path(__file__).resolve().parents[1] / 'src'


def test_a_dark_door_still_names_the_ai_and_the_channel(tmp_path, quiet_harness):
    root = _home(tmp_path, connectors=['cloud=not-a-connector'], body='codex')
    code, out, err = _run(['setup', '--home', str(root)])
    assert code == 0, err
    assert 'talks over cloud, but its connector is not installed' in out
    assert 'Change or add the AI: brnrd setup ai' in out
    assert 'Add or mend a channel: brnrd setup channel' in out
    assert 'gate setup' not in out and 'gate setup' not in err


def test_no_ai_yet_names_setup_ai(tmp_path, quiet_harness):
    root = _home(tmp_path, connectors=['desk=fake'])
    code, out, err = _run(['setup', '--home', str(root)])
    assert code == 0, err
    assert 'no AI chosen yet: run brnrd setup ai' in out


def test_a_bright_home_names_the_same_two_commands(tmp_path, quiet_harness):
    root = _home(tmp_path, connectors=['desk=fake'], body='codex')
    code, out, _err = _run(['setup', '--home', str(root)])
    assert code == 0
    assert 'thinks with codex' in out
    assert 'Change or add the AI: brnrd setup ai' in out
    assert 'Add or mend a channel: brnrd setup channel' in out


def test_setup_help_and_an_unknown_step_print_the_same_usage_as_h(quiet_harness):
    help_code, help_out, help_err = _run(['setup', 'help'])
    flag_code, flag_out, flag_err = _run(['setup', '-h'])
    bad_code, bad_out, bad_err = _run(['setup', 'nope'])
    assert help_code == 0 and flag_code == 0
    assert bad_code == 2
    assert help_out == flag_out == bad_out
    assert help_out.strip()
    for line in (
        'ai',
        'channel',
        'First setup: brnrd setup',
        'Add or change the AI: brnrd setup ai',
        'Reconnect a chat: brnrd setup channel',
        'Local board: brnrd setup channel --kind web --wait 0',
        '--home',
        '--kind',
        '--name',
        '--person',
        '--timeout',
        '--wait',
        'loom home',
        'one door',
        'new channel',
        'person folder',
        'door pairs',
        'first message',
    ):
        assert line in help_out, line
    assert 'gate setup' not in help_out + help_err + flag_err + bad_err


def _refuse(name):
    def _inner(*_args, **_kwargs):
        raise AssertionError(name)
    return _inner


def test_setup_ai_chooses_a_body_and_does_not_walk_a_door(tmp_path, monkeypatch, quiet_harness):
    seen = []
    quiet_harness['codex'] = '/bin/codex'
    monkeypatch.setattr(
        'brr.loom.runtime.setup_channel._choose_doors',
        lambda *a, **k: seen.append('doors'),
    )
    monkeypatch.setattr('brr.loom.runtime.setup_channel.pair', _refuse('paired'))
    code, out, err = _run(['setup', 'ai', '--home', str(tmp_path)])
    assert code == 0, err
    assert seen == []
    assert 'brnrd setup ai' in out
    assert 'How should brnrd reach you' not in out


def test_setup_ai_with_no_harness_names_setup_ai_and_never_installs_when_piped(
        tmp_path, quiet_harness, monkeypatch):
    """A piped `brnrd setup ai` with no harness changes nothing and names the next step."""
    installed = []
    monkeypatch.setattr('brr.loom.runtime.setup_channel._run_installer',
                        lambda *a, **k: installed.append(a))
    code, out, err = _run(['setup', 'ai', '--home', str(tmp_path)])
    assert code == 0, err
    assert installed == []
    assert ('It answers once an AI is signed in: brnrd setup ai '
            '(free: Antigravity with a Google account, or OpenCode with none).') in out


def test_setup_channel_still_walks_the_doors(tmp_path, monkeypatch, quiet_harness):
    seen = []
    monkeypatch.setattr(
        'brr.loom.runtime.setup_channel._choose_body',
        lambda home: seen.append('body') or True,
    )
    monkeypatch.setattr(
        'brr.loom.runtime.setup_channel._choose_doors',
        lambda home, kinds: seen.append('doors') or [],
    )
    monkeypatch.setattr(
        'brr.loom.runtime.setup_channel._run_loom',
        lambda *a, **k: seen.append('loom'),
    )
    monkeypatch.setattr('brr.loom.runtime.setup_channel.pair', _refuse('paired'))
    code, out, err = _run(['setup', 'channel', '--home', str(tmp_path), '--wait', '0'])
    assert code == 0, err
    assert seen[:2] == ['body', 'doors']
    assert 'paired' not in seen
    assert 'nothing to connect' in out


def test_an_installed_harness_left_out_of_the_order_names_setup_ai(tmp_path, quiet_harness):
    quiet_harness['claude'] = '/bin/claude'
    quiet_harness['codex'] = '/bin/codex'
    root = _home(tmp_path, connectors=['desk=fake'], body='codex', order=['codex'])
    code, out, err = _run(['setup', '--home', str(root)])
    assert code == 0, err
    assert 'claude is installed and not in the order: brnrd setup ai' in out
    assert 'codex is installed and not in the order' not in out


def test_a_harness_that_is_not_signed_in_names_the_login(tmp_path, monkeypatch, quiet_harness):
    quiet_harness['claude'] = '/bin/claude'
    monkeypatch.setattr(
        'brr.loom.runtime.service._windows',
        lambda home, shell: None,
    )
    root = _home(tmp_path, connectors=['desk=fake'], body='codex', order=['codex', 'claude'])
    usage = root / 'loom' / 'usage'
    usage.mkdir(parents=True)
    (usage / 'claude.json').write_text(json.dumps({'error': 'Not logged in'}))
    code, out, err = _run(['setup', '--home', str(root)])
    assert code == 0, err
    assert 'claude is not signed in: run claude, then /login' in out
    assert 'claude is installed and not in the order' not in out


def test_a_fuel_check_that_failed_for_another_reason_is_not_called_signed_out(
        tmp_path, monkeypatch, quiet_harness):
    quiet_harness['claude'] = '/bin/claude'
    monkeypatch.setattr(
        'brr.loom.runtime.service._windows',
        lambda home, shell: None,
    )
    root = _home(tmp_path, connectors=['desk=fake'], body='claude', order=['claude'])
    code, out, err = _run(['setup', '--home', str(root)])
    assert code == 0, err
    assert 'not signed in' not in out


def test_the_front_door_and_the_loom_name_setup_ai():
    code, out, _err = _run(['-h'])
    assert code == 0
    assert 'brnrd setup ai' in out
    assert 'brnrd setup channel' in out
    loom_code, loom_out, _loom_err = _run(['loom', '-h'])
    assert loom_code == 0
    assert 'brnrd setup ai' in loom_out
    assert 'brnrd setup channel' in loom_out
    gate_code, gate_out, _gate_err = _run(['gate', '-h'])
    assert gate_code == 0
    assert 'brnrd setup channel' in gate_out
    assert 'brnrd setup ai' in gate_out


def test_the_old_install_refuses_beside_a_loom_home(tmp_path, monkeypatch):
    """`brnrd daemon install` stops before the old service when a loom home is here."""
    root = _home(tmp_path)
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    monkeypatch.setattr('brr.loom.runtime.home.found_homes', lambda: [root.resolve()])
    called = []
    monkeypatch.setattr('brr.daemon_install.install', lambda **kw: called.append(kw) or 0)
    code, out, err = _run(['daemon', 'install'])
    text = out + err
    assert called == []
    assert code != 0
    assert 'nothing was installed' in text
    assert 'brnrd setup channel' in text
    assert str(root.resolve()) in text
    assert 'account connect' not in text


def test_the_old_connect_refuses_beside_a_loom_home_without_a_checkout(tmp_path, monkeypatch):
    """`brnrd account connect` stops before asking for a git folder."""
    root = _home(tmp_path)
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    monkeypatch.setattr('brr.loom.runtime.home.found_homes', lambda: [root.resolve()])
    monkeypatch.chdir(tmp_path)
    code, out, err = _run(['account', 'connect'])
    text = out + err
    assert code != 0
    assert 'nothing was installed' in text
    assert 'brnrd setup channel' in text
    assert 'not a git' not in text.lower()
    assert 'account connect' not in text


def test_the_old_install_still_runs_when_no_loom_home_is_present(tmp_path, monkeypatch):
    """No loom home: the verb still installs the old service."""
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    monkeypatch.setattr('brr.loom.runtime.home.found_homes', lambda: [])
    called = []
    monkeypatch.setattr('brr.daemon_install.install', lambda **kw: called.append(True) or 0)
    code, out, err = _run(['daemon', 'install'])
    assert called == [True]
    assert code == 0
    assert 'brnrd setup channel' not in out + err


def _page_connected(monkeypatch, seen):
    sc = 'brr.loom.runtime.setup_channel.'
    monkeypatch.setattr(sc + 'door_states', lambda home: {'web': ('web', True, 'at http://127.0.0.1:8123/p')})
    monkeypatch.setattr(sc + '_choose_doors', lambda home, kinds: [])
    monkeypatch.setattr(sc + '_run_loom', lambda *a, **k: seen.append('loom'))
    monkeypatch.setattr(sc + 'first_letter', lambda home, person, timeout=0, **k: seen.append(f'hello {timeout}'))


def test_nothing_new_to_connect_still_says_where_to_talk_and_says_hello(tmp_path, monkeypatch, quiet_harness):
    seen = []
    _page_connected(monkeypatch, seen)
    monkeypatch.setattr('brr.loom.runtime.setup_channel._choose_body', lambda home: True)
    code, out, err = _run(['setup', 'channel', '--home', str(tmp_path), '--wait', '5'])
    assert code == 0, err
    assert 'nothing to connect' in out
    assert 'http://127.0.0.1:8123/p' in out
    assert 'Say hello' in out
    assert seen == ['loom', 'hello 5.0']


def test_no_ai_still_prints_the_page_address(tmp_path, monkeypatch, quiet_harness):
    seen = []
    _page_connected(monkeypatch, seen)
    monkeypatch.setattr('brr.loom.runtime.setup_channel._choose_body', lambda home: False)
    code, out, err = _run(['setup', 'channel', '--home', str(tmp_path)])
    assert code == 0, err
    assert 'http://127.0.0.1:8123/p' in out
    assert 'answers once an AI is signed in' in out
    assert seen == []


def test_a_person_who_already_wrote_is_not_made_to_wait_for_hello(tmp_path, monkeypatch, quiet_harness):
    seen = []
    _page_connected(monkeypatch, seen)
    monkeypatch.setattr('brr.loom.runtime.setup_channel._choose_body', lambda home: True)
    from types import SimpleNamespace
    monkeypatch.setattr('brr.loom.runtime.ledger.read_facts',
                        lambda home: [SimpleNamespace(kind='letter', data={'from': 'person:ada'}, id='l1')])
    code, out, err = _run(['setup', 'channel', '--home', str(tmp_path), '--person', 'ada'])
    assert code == 0, err
    assert 'http://127.0.0.1:8123/p' in out
    assert 'Say hello' not in out
    assert seen == ['loom']
