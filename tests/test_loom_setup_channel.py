"""A folder, including a passive fake, pairs through the one letter API."""
import getpass
import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from brr.loom.runtime import connector, setup_channel
from brr.loom.runtime.config import load_config, set_value
from brr.loom.runtime.home import Home
from brr.loom.runtime.port import _front


def code_in(line):
    found = re.search(r'send the code ([\w-]+)\.', line)
    return found and found.group(1)


@pytest.fixture(autouse=True)
def no_harness_on_path(monkeypatch):
    """The body step sees no claude or codex unless a test puts them there; this Mac's PATH would make it ask."""
    from brr.loom.runtime import service
    real = service._defaults
    monkeypatch.setattr(service, '_defaults', lambda: [])
    return real


@pytest.fixture(autouse=True)
def no_gh_login(monkeypatch):
    """Setup's GitHub offers see no gh login unless a test gives one; this Mac's gh would make it create repos."""
    monkeypatch.setattr(setup_channel, '_gh_login', lambda: (None, 'needs gh signed in'))
    # The cloud door's own sign-in: on unless a test signs gh out.
    monkeypatch.setattr(setup_channel, '_gh_signed_in', lambda: True)


@pytest.fixture(autouse=True)
def fake_service(monkeypatch):
    """Setup must never touch the machine's real login service."""
    from brr.loom.runtime import service
    calls = []
    monkeypatch.setattr(service, 'main', lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(service, '_installed_home', lambda *a: None)
    monkeypatch.setattr(service, '_lock_held', lambda *a: False)
    monkeypatch.setattr(service, '_brr_source', lambda: None)
    return calls


@pytest.mark.parametrize('wait', ['0', '600'])
@pytest.mark.parametrize('installed,running,changed,dev,verb', [
    ('other', True, True, False, None),
    (False, False, True, False, 'install'),
    (False, False, True, True, 'install'),
    (True, False, True, False, 'start'),
    (True, True, True, False, 'restart'),
    (True, True, 'cloud', False, 'restart'),
    (True, True, False, False, 'start'),
])
def test_setup_runs_service_before_say_hello(tmp_path, monkeypatch, fake_service,
                                            installed, running, changed, dev, verb, wait, capsys):
    from brr.loom.runtime import service
    installed_home = tmp_path / 'other' if installed == 'other' else tmp_path if installed else None
    monkeypatch.setattr(service, '_installed_home', lambda *a: installed_home)
    monkeypatch.setattr(service, '_lock_held', lambda *a: running)
    monkeypatch.setattr(service, '_brr_source', lambda: tmp_path if dev else None)
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    def pair(home, *a, **kw):
        if changed == 'cloud':
            gates = home.root / 'loom/gates'
            gates.mkdir(parents=True, exist_ok=True)
            (gates / 'cloud.json').write_text(json.dumps({'brnrd_url': 'https://example.test', 'token': 'fake'}))
        elif changed:
            from brr.loom.runtime.config import seed_config
            seed_config(home.root)
            set_value(home.root, 'board_port', '8765')
        return 'desk:42'
    monkeypatch.setattr(setup_channel, 'pair', pair)
    expected = [verb]
    if verb == 'install':
        expected += ['--home', str(tmp_path)] + (['--dev'] if dev else [])
    steps = []
    monkeypatch.setattr(setup_channel, '_step', lambda text: steps.append(text))
    def run(argv):
        assert not any(step.startswith('Say hello') for step in steps)
        fake_service.append(argv)
        return 0
    monkeypatch.setattr(service, 'main', run)
    def first(*a, **kw):
        assert fake_service == ([expected] if verb else [])
        assert steps[-1].startswith('Say hello')
    monkeypatch.setattr(setup_channel, 'first_letter', first)
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web', '--person', 'ada', '--wait', wait]) == 0
    assert fake_service == ([expected] if verb else [])
    if installed == 'other':
        out = capsys.readouterr().out
        assert f'brnrd already runs here for {installed_home}' in out
        assert f'brnrd loom install --home {tmp_path}' in out


@pytest.mark.parametrize('wait', ['0', '600'])
def test_setup_shows_the_local_page_once_after_service(tmp_path, monkeypatch, capfd, wait):
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    monkeypatch.setattr(setup_channel, 'first_letter', lambda *a, **kw: None)
    assert setup_channel.main(['channel', '--home', str(tmp_path), '--kind', 'web',
                               '--person', 'ada', '--wait', wait]) == 0
    out = capfd.readouterr().out
    url = f'http://127.0.0.1:{load_config(tmp_path).board_port}'
    assert 'brnrd loom install' not in out
    assert out.count(url) == 1
    assert out.index('brnrd is running') < out.index(url)


def test_setup_only_suggests_adding_doors_once(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    monkeypatch.setattr(setup_channel, 'offers', lambda *a: [])
    monkeypatch.setattr(setup_channel, '_choose_doors', lambda *a: ['relay', 'web'])
    pair = setup_channel.pair

    def connect(home, kind, *args, **kwargs):
        if kind == 'relay':
            raise ValueError('cloud unavailable')
        return pair(home, kind, *args, **kwargs)

    monkeypatch.setattr(setup_channel, 'pair', connect)
    assert setup_channel.main(['--home', str(tmp_path), '--person', 'ada', '--wait', '0']) == 0
    assert capsys.readouterr().out.count('brnrd setup channel') == 1


def test_setup_keeps_the_service_receipt_off_the_screen(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime import service
    home = home_at(tmp_path)
    before = setup_channel._loom_settings(home)
    code = 1

    def run(argv):
        print('pid: test service receipt')
        return code

    monkeypatch.setattr(service, 'main', run)
    with pytest.raises(ValueError, match='brnrd did not start'):
        setup_channel._run_loom(home, before)
    assert 'pid: test service receipt' not in capsys.readouterr().out
    code = 0
    setup_channel._run_loom(home, before)
    out = capsys.readouterr().out
    assert 'pid: test service receipt' not in out
    assert 'brnrd is running' in out


def home_at(tmp_path):
    (tmp_path / 'loom').mkdir()
    return Home(tmp_path, 'aaaa')


def test_setup_pairs_without_a_harness_and_skips_first_letter(
    tmp_path, monkeypatch, fake_service, capsys,
):
    from brr.loom.runtime import service

    hello = []
    monkeypatch.setattr(setup_channel, 'first_letter', lambda *a, **kw: hello.append(kw['timeout']))

    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web', '--person', 'ada']) == 0

    port = load_config(tmp_path).board_port
    assert port
    assert setup_channel.door_states(Home(tmp_path))['web'][1] is True
    assert hello == []
    assert fake_service == []
    output = capsys.readouterr().out
    assert 'Say hello' not in output
    assert (
        'It answers once an AI is signed in: brnrd setup ai '
        '(free: Antigravity with a Google account, or OpenCode with none).'
    ) in output

    monkeypatch.setattr(service, '_defaults', lambda: [('codex', '')])
    monkeypatch.setattr(shutil, 'which', lambda shell: '/bin/codex' if shell == 'codex' else None)
    monkeypatch.setattr(service, '_windows', lambda *_: [{'name': 'session', 'left_pct': 80}])
    monkeypatch.setattr(setup_channel, 'checklist', lambda *a, **kw: set())

    assert setup_channel.main(['channel', '--home', str(tmp_path), '--person', 'ada']) == 0

    assert service._body_choice(tmp_path) == 'codex'
    assert fake_service == [['install', '--home', str(tmp_path)]]
    assert load_config(tmp_path).board_port == port


def test_pair_sets_connectors_on_the_template_line_and_keeps_the_rest(tmp_path):
    from brr.loom.runtime.config import render_config, seed_config
    home = home_at(tmp_path)
    seed_config(tmp_path)
    before = render_config().splitlines()
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    def send_code(line):
        if code_in(line):
            (state / 'in' / 'code.md').write_text(_front(dict(kind='letter', id='code',
                                                   to='42', **{'from': '42'}), code_in(line)))
    assert setup_channel.pair(home, 'fake', 'desk', 'ada', out=send_code) == 'desk:42'
    after = (tmp_path / 'loom/config.toml').read_text().splitlines()
    at = before.index('# connectors = []')
    assert after[at] == 'connectors = ["desk=fake"]'
    assert after[:at] + after[at + 1:] == before[:at] + before[at + 1:]


def test_fake_live_pair_saves_named_identity_and_keeps_unrelated_letters(tmp_path):
    home = home_at(tmp_path)
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    def send_code(line):
        code = code_in(line)
        if not code:
            return
        drop = state / 'in'
        (drop / 'other.md').write_text(_front(dict(kind='letter', id='other',
                                      to='42', **{'from': '42'}), 'another letter'))
        (drop / 'code.md').write_text(_front(dict(kind='letter', id='code',
                                      to='42', **{'from': '42'}), code))
    assert setup_channel.pair(home, 'fake', 'desk', 'ada', out=send_code) == 'desk:42'
    assert load_config(tmp_path).connectors == ('desk=fake',)
    assert (tmp_path / 'self/people/ada/channels.toml').read_text() == 'channels = ["desk:42"]\n'
    sent = [json.loads(r) for r in (tmp_path / 'loom/channel-fake.jsonl').read_text().splitlines()]
    assert sent[0]['text'].startswith('Paired ✓')
    assert (state / 'in/other.md').exists() and not (state / 'in/code.md').exists()
    assert connector.person_dm(home, 'channel:desk/42') == 'person:ada'
    # The same kind may pair again (a door that went dark); another kind may not take the name.
    with pytest.raises(ValueError, match='already in use'):
        setup_channel.pair(home, 'telegram', 'desk', 'ada')


def test_timeout_never_enables_or_enrols_channel(tmp_path):
    home = home_at(tmp_path)
    with pytest.raises(TimeoutError):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=0, out=lambda _: None)
    assert load_config(tmp_path).connectors == ()
    assert not (tmp_path / 'self/people/ada/channels.toml').exists()


def test_group_or_spoofed_identity_never_pairs(tmp_path):
    home = home_at(tmp_path)
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    def send_code(line):
        if code_in(line):
            (state / 'in/code.md').write_text(_front(dict(kind='letter', id='code',
                        to='-42', **{'from': '42'}), code_in(line)))
    with pytest.raises(TimeoutError):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=.1, out=send_code)
    assert load_config(tmp_path).connectors == ()


def test_ctrl_c_while_the_approval_link_waits_skips_without_a_traceback(tmp_path):
    """Setup says 'Ctrl-C skips this one'; the cloud door's sign-in wait then ends quietly."""
    import http.server
    import signal
    import threading

    class Pending(http.server.BaseHTTPRequestHandler):
        def _send(self, doc):
            raw = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            self.rfile.read(int(self.headers.get('Content-Length') or 0))
            self._send({'pair_code': 'BR-T', 'pair_url': 'http://approve.example/BR-T', 'poll_secret': 's'})

        def do_GET(self):
            self._send({'status': 'pending'})

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Pending)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = home_at(tmp_path)
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'self')], check=True)
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL=f'http://127.0.0.1:{server.server_port}')
    child = subprocess.Popen([str(Path(setup_channel.__file__).parent / 'connectors/relay/setup')],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert 'Open http://approve.example/BR-T' in child.stdout.readline()
        child.send_signal(signal.SIGINT)
        _out, err = child.communicate(timeout=30)
    finally:
        child.kill()
        server.shutdown()
    assert child.returncode == 130
    assert 'Traceback' not in err and 'KeyboardInterrupt' not in err
    assert load_config(tmp_path).relay_state is None  # nothing saved


def test_relay_setup_signs_in_and_writes_the_gate_the_relay_reads(tmp_path):
    """The cloud choice is a sign-in, not a pointer to `brnrd account connect`."""
    import http.server
    import threading
    from brr.gates import cloud
    seen, polls = [], iter([{'status': 'pending'}])

    class Pairing(http.server.BaseHTTPRequestHandler):
        def _send(self, doc):
            raw = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            size = int(self.headers.get('Content-Length') or 0)
            seen.append(('POST', self.path, json.loads(self.rfile.read(size) or b'null'),
                         self.headers.get('Authorization')))
            self._send({'pair_code': 'BR-T', 'pair_url': 'http://approve.example/BR-T',
                        'poll_secret': 's'} if self.path == '/v1/accounts/pair' else {})

        def do_GET(self):
            seen.append(('GET', self.path.split('?')[0], None, None))
            self._send(next(polls, {'status': 'paired', 'account_id': 'acc_x', 'repo_id': 'repo_x',
                                    'daemon_token': 'bd_tok'}))

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Pairing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = home_at(tmp_path)
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'self')], check=True)
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL=f'http://127.0.0.1:{server.server_port}')
    try:
        done = subprocess.run([str(Path(setup_channel.__file__).parent / 'connectors/relay/setup')],
                              env=env, capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    assert done.returncode == 0, done.stderr
    assert 'Open http://approve.example/BR-T and sign in with GitHub to approve this computer.' in done.stdout
    assert 'Only approve a code you started yourself: the page shows BR-T for ' in done.stdout
    assert 'Signed in to brnrd.dev' in done.stdout
    # Bound to the home's self repo, which has no remote: the server makes a local repo for it.
    assert seen[0][:2] == ('POST', '/v1/accounts/pair') and seen[0][2]['forge'] == 'local'
    # The approve page names the computer that asked, beside the code.
    assert seen[0][2]['hostname'] == socket.gethostname() and seen[0][2]['os_user'] == getpass.getuser()
    assert 'board' not in seen[0][2]  # nobody ticked the board offer
    assert seen[-1][:2] == ('POST', '/v1/daemons/register') and seen[-1][3] == 'Bearer bd_tok'
    assert load_config(tmp_path).relay_state == str(tmp_path / 'loom')
    state = cloud._load_state_from_dir(tmp_path / 'loom')
    assert (state['token'], state['account_id'], state['repo_id']) == ('bd_tok', 'acc_x', 'repo_x')
    assert 'token' not in json.loads((tmp_path / 'loom/gates/cloud.json').read_text())
    # A home already signed in is left as it is.
    again = subprocess.run([str(Path(setup_channel.__file__).parent / 'connectors/relay/setup')],
                           env=env, capture_output=True, text=True, timeout=60)
    assert again.returncode == 0 and again.stdout == ''
    # So is a home whose gate was migrated into loom/gates with no relay_state line.
    config = tmp_path / 'loom' / 'config.toml'
    config.write_text('\n'.join(line for line in config.read_text().splitlines()
                                if not line.startswith('relay_state')) + '\n')
    assert load_config(tmp_path).relay_state is None
    migrated = subprocess.run([str(Path(setup_channel.__file__).parent / 'connectors/relay/setup')],
                              env=env, capture_output=True, text=True, timeout=60)
    assert migrated.returncode == 0 and migrated.stdout == ''
    # Sasha's home: relay_state still set, cloud.json gone. Not connected: it pairs afresh.
    set_value(tmp_path, 'relay_state', str(tmp_path / 'loom'))
    (tmp_path / 'loom/gates/cloud.json').unlink()
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Pairing)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env['BRNRD_URL'] = f'http://127.0.0.1:{server.server_port}'
    try:
        fresh = subprocess.run([str(Path(setup_channel.__file__).parent / 'connectors/relay/setup')],
                               env=env, capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    assert fresh.returncode == 0 and 'Traceback' not in fresh.stderr, fresh.stderr
    assert 'Signed in to brnrd.dev' in fresh.stdout
    # The approve page's board box starts unticked (Planet49): setup never asks it ticked.
    assert [s[2].get('board') for s in seen if s[1] == '/v1/accounts/pair'] == [None, None], seen
    assert cloud._load_state_from_dir(tmp_path / 'loom')['brnrd_url'] == env['BRNRD_URL']


def _stale_gate(tmp_path, url, account='acc_sasha'):
    """A loom gate whose key the server will refuse. The account id is the one the gate holds."""
    from brr.gates import cloud
    subprocess.run(['git', 'init', '-q', str(tmp_path / 'self')], check=True)
    cloud._save_state_to_dir(tmp_path / 'loom', {
        'brnrd_url': url, 'token': 'stale-key', 'account_id': account,
    })


def _refused_server():
    """whoami and chats answer 401; a later pair still approves."""
    import http.server
    import threading
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, doc, status=200):
            raw = json.dumps(doc).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            path = self.path.split('?')[0]
            seen.append(('GET', path))
            if path in ('/v1/daemons/whoami', '/v1/daemons/chats'):
                self._send({'detail': 'invalid token'}, 401)
                return
            self._send({'status': 'paired', 'account_id': 'acc_new', 'repo_id': 'repo_new',
                        'daemon_token': 'bd_new'})

        def do_POST(self):
            size = int(self.headers.get('Content-Length') or 0)
            seen.append(('POST', self.path))
            self.rfile.read(size)
            self._send({'pair_code': 'BR-T', 'pair_url': 'http://approve.example/BR-T',
                        'poll_secret': 's'} if self.path == '/v1/accounts/pair' else {})

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def test_a_refused_token_is_named_and_relinked_only_on_yes(tmp_path):
    """A 401 is plain words naming the account the gate holds. Yes clears the key and pairs again."""
    from brr.gates import cloud
    server, seen = _refused_server()
    url = f'http://127.0.0.1:{server.server_port}'
    home = home_at(tmp_path)
    _stale_gate(tmp_path, url)
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL=url)
    script = Path(setup_channel.__file__).parent / 'connectors/relay/setup'
    try:
        done = subprocess.run([str(script)], env=env, input='y\n', capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    text = done.stdout + done.stderr
    assert done.returncode == 0, text
    assert 'account acc_sasha' in text
    assert 'saved key was not accepted' in text
    assert 'Open http://approve.example/BR-T' in done.stdout
    assert 'account connect' not in text
    assert 'BrnrdAuthError' not in text
    assert '-> 401' not in text
    assert ('POST', '/v1/accounts/pair') in seen
    assert cloud._load_state_from_dir(tmp_path / 'loom')['token'] == 'bd_new'


def test_a_refused_token_is_relinked_when_the_person_presses_enter(tmp_path):
    """Plain Enter is the rerun: the refused key is not left in place."""
    from brr.gates import cloud
    server, seen = _refused_server()
    url = f'http://127.0.0.1:{server.server_port}'
    home = home_at(tmp_path)
    _stale_gate(tmp_path, url)
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL=url)
    script = Path(setup_channel.__file__).parent / 'connectors/relay/setup'
    try:
        done = subprocess.run([str(script)], env=env, input='\n', capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    text = done.stdout + done.stderr
    assert done.returncode == 0, text
    assert 'account acc_sasha' in text
    assert 'saved key was not accepted' in text
    assert 'left in place' not in text
    assert 'Open http://approve.example/BR-T' in done.stdout
    assert 'account connect' not in text
    assert ('POST', '/v1/accounts/pair') in seen
    assert cloud._load_state_from_dir(tmp_path / 'loom')['token'] == 'bd_new'


def test_a_refused_token_stays_when_the_person_says_no(tmp_path):
    """No leaves the key, does not pair, and does not point at the old connect command."""
    from brr.gates import cloud
    server, seen = _refused_server()
    url = f'http://127.0.0.1:{server.server_port}'
    home = home_at(tmp_path)
    _stale_gate(tmp_path, url)
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL=url)
    script = Path(setup_channel.__file__).parent / 'connectors/relay/setup'
    try:
        done = subprocess.run([str(script)], env=env, input='n\n', capture_output=True, text=True, timeout=60)
    finally:
        server.shutdown()
    text = done.stdout + done.stderr
    assert done.returncode != 0
    assert 'account acc_sasha' in text
    assert 'saved key was not accepted' in text
    assert 'left in place' in text
    assert 'account connect' not in text
    assert 'BrnrdAuthError' not in text
    assert not any(path == '/v1/accounts/pair' for _, path in seen)
    assert cloud._load_state_from_dir(tmp_path / 'loom')['token'] == 'stale-key'


def test_a_dropped_key_tells_the_person_to_run_setup_channel(tmp_path, capsys):
    """Relay in, relay out, and both gate lines: a key that was here and is gone names setup."""
    from brr.loom.runtime import gates
    home = home_at(tmp_path)
    gate = tmp_path / 'loom' / 'gates'
    gate.mkdir()
    (gate / 'cloud.json').write_text(json.dumps({'brnrd_url': 'https://brnrd.dev', 'account_id': 'acc_sasha'}))
    token = gate / 'cloud.token'
    token.write_text('stale-key\n')
    token.unlink()
    (tmp_path / 'loom' / 'config.toml').write_text('name = "brnrd"\n')
    assert gates.connected(tmp_path / 'loom') is False

    with pytest.raises(RuntimeError, match='run brnrd setup channel') as raised:
        gates.forge_token(tmp_path / 'loom')
    assert 'account connect' not in str(raised.value)
    assert str(gate) in str(raised.value)

    assert gates.main(['--home', str(tmp_path)]) == 1
    verb = capsys.readouterr().err
    assert 'forge-token:' in verb
    assert 'run brnrd setup channel' in verb
    assert 'account connect' not in verb
    assert str(gate) in verb

    folder = Path(setup_channel.__file__).parent / 'connectors/relay'
    env = connector.environment(home, 'relay')
    letter = tmp_path / 'letter.md'
    letter.write_text('hello\n')
    for name in ('in', 'out'):
        done = subprocess.run([str(folder / name), str(letter)], env=env,
                              capture_output=True, text=True, timeout=30)
        text = done.stdout + done.stderr
        assert done.returncode != 0, text
        assert 'Traceback' not in text
        assert 'run brnrd setup channel' in text
        assert 'account connect' not in text
        assert 'loom/gates' in text


def test_a_failed_relay_on_a_live_page_ends_with_the_page_link(tmp_path, monkeypatch, capsys):
    """The page already reaches the person. A relay that fails names that page, and setup ends."""
    import io
    monkeypatch.setenv('BRNRD_URL', 'http://127.0.0.1:1')
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web', '--person', 'ada', '--wait', '0']) == 0
    port = load_config(tmp_path).board_port
    url = f'http://127.0.0.1:{port}'
    assert setup_channel.door_states(Home(tmp_path))['web'] == ('web', True, f'at {url}')
    set_value(tmp_path, 'connectors', [*load_config(tmp_path).connectors, 'relay=relay'])
    monkeypatch.setattr('sys.stdin', io.StringIO('\n\n\n'))
    capsys.readouterr()
    try:
        code = setup_channel.main(['channel', '--home', str(tmp_path), '--person', 'ada', '--wait', '0'])
    except SystemExit as exc:
        pytest.fail(f'setup ended with {exc}: {capsys.readouterr().out}')
    out = capsys.readouterr().out
    assert code == 0
    assert 'cannot reach you yet' not in out
    assert url in out
    assert 'on the page for now' in out


def test_a_gate_the_server_does_not_answer_is_left_alone(tmp_path):
    """Unreachable is not a refusal: the key stays and setup says nothing new."""
    from brr.gates import cloud
    home = home_at(tmp_path)
    _stale_gate(tmp_path, 'http://127.0.0.1:1')
    env = dict(connector.environment(home, 'cloud'), BRNRD_URL='http://127.0.0.1:1')
    script = Path(setup_channel.__file__).parent / 'connectors/relay/setup'
    done = subprocess.run([str(script)], env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ''
    assert 'account connect' not in done.stderr
    assert cloud._load_state_from_dir(tmp_path / 'loom')['token'] == 'stale-key'


def test_bound_says_a_refused_key_in_plain_words(tmp_path):
    """The line setup shows for a dark cloud door is the refusal, not the exception class."""
    server, _seen = _refused_server()
    url = f'http://127.0.0.1:{server.server_port}'
    home = home_at(tmp_path)
    _stale_gate(tmp_path, url)
    env = connector.environment(home, 'cloud')
    folder = Path(setup_channel.__file__).parent / 'connectors/relay'
    try:
        done = subprocess.run([str(folder / 'bound')], env=env, capture_output=True, text=True, timeout=30)
        with pytest.raises(ValueError) as raised:
            setup_channel._bound(folder, env)
    finally:
        server.shutdown()
    text = done.stdout + done.stderr + str(raised.value)
    assert done.returncode != 0
    assert 'account acc_sasha' in text
    assert 'saved key was not accepted' in text
    assert 'account connect' not in text
    assert 'BrnrdAuthError' not in text
    assert '-> 401' not in text


def test_setup_offers_to_remove_an_old_daemon_and_the_page_still_connects(tmp_path, monkeypatch, capsys):
    """A found old service is removed only on yes. The local page is still offered either way."""
    from brr import daemon_install
    removed = []
    monkeypatch.setattr(setup_channel, 'old_daemon_installed', lambda: 'dev.brnrd.brr')
    monkeypatch.setattr(daemon_install, 'uninstall', lambda **kw: removed.append(kw) or 0)
    answers = iter(['n', 'yes'])
    monkeypatch.setattr('builtins.input', lambda prompt='': next(answers))

    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web', '--person', 'ada', '--wait', '0']) == 0
    out = capsys.readouterr().out
    assert 'dev.brnrd.brr' in out
    assert 'Left the old service in place' in out
    assert removed == []
    assert 'account connect' not in out
    assert load_config(tmp_path).board_port

    other = tmp_path / 'other'
    other.mkdir()
    assert setup_channel.main(['--home', str(other), '--kind', 'web', '--person', 'ada', '--wait', '0']) == 0
    out = capsys.readouterr().out
    assert 'removed the old service' in out
    assert removed and removed[0].get('prompt_linger') is False
    assert 'account connect' not in out
    assert load_config(other).board_port


def test_a_door_with_no_gate_says_so_and_setup_shows_the_plain_code(tmp_path):
    """relay_state set and no cloud.json: the door exits with a line, not a KeyError."""
    home = home_at(tmp_path)
    set_value(tmp_path, 'relay_state', str(tmp_path / 'loom'))
    folder = Path(setup_channel.__file__).parent / 'connectors/relay'
    env = connector.environment(home, 'cloud')
    done = subprocess.run([str(folder / 'door'), 'BR-1'], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and 'Traceback' not in done.stderr, done.stderr
    assert setup_channel._door(folder, env, 'BR-1') is None


def test_the_body_step_reads_every_fuel_at_once_and_names_a_slow_one(tmp_path):
    """Two readers taking 0.4 s each finish in about 0.4 s; one that hangs is SLOW."""
    import threading
    hang = threading.Event()

    def read(root, shell):
        if shell == 'stuck':
            hang.wait(5)
        time.sleep(0.4)
        return [{'name': 'session', 'left_pct': 50}]
    began = time.monotonic()
    got = setup_channel._read_fuel(tmp_path, ['claude', 'codex', 'stuck'], read, timeout=1.0)
    took = time.monotonic() - began
    hang.set()
    assert got['claude'] == got['codex'] == [{'name': 'session', 'left_pct': 50}]
    assert got['stuck'] is setup_channel.SLOW
    assert took < 1.5


def test_first_setup_can_create_the_default_home(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    roots = []
    monkeypatch.setattr(setup_channel, 'pair', lambda home, *_a, **_kw: roots.append(home.root))
    assert setup_channel.main(['--kind', 'fake', '--name', 'desk', '--person', 'ada']) == 0
    assert roots == [tmp_path / 'brnrd']


@pytest.mark.parametrize('receipt', ['[]', '{"ids": [null]}'])
def test_bad_out_receipt_never_enrols_person(tmp_path, receipt):
    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/fake'
    folder.mkdir(parents=True)
    (folder / 'carries').write_text('')
    program = folder / 'out'
    program.write_text('#!/usr/bin/env python3\nprint(' + repr(receipt) + ')\n')
    program.chmod(0o755)
    def send_code(line):
        if code_in(line):
            drop = Path(connector.environment(home, 'desk')['BRNRD_STATE']) / 'in'
            (drop / 'code.md').write_text(_front(dict(kind='letter', id='code',
                        to='42', **{'from': '42'}), code_in(line)))
    with pytest.raises(ValueError, match='ids receipt'):
        setup_channel.pair(home, 'fake', 'desk', 'ada', out=send_code)
    assert load_config(tmp_path).connectors == ()
    assert not (tmp_path / 'self/people/ada/channels.toml').exists()


@pytest.mark.parametrize('code, says', [(3, 'was not sent'), (1, 'may or may not have been sent')])
def test_a_heard_code_pairs_even_when_the_answer_fails_and_says_why(tmp_path, code, says):
    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/fake'
    folder.mkdir(parents=True)
    (folder / 'carries').write_text('')
    program = folder / 'out'
    program.write_text('#!/usr/bin/env python3\nimport sys\n'
                       "print('relay: event not found for this account', file=sys.stderr)\n"
                       f'sys.exit({code})\n')
    program.chmod(0o755)
    said = []
    def send_code(line):
        said.append(line)
        if code_in(line):
            drop = Path(connector.environment(home, 'desk')['BRNRD_STATE']) / 'in'
            (drop / 'code.md').write_text(_front(dict(kind='letter', id='code',
                        to='42', **{'from': '42'}), '/start ' + code_in(line)))
    assert setup_channel.pair(home, 'fake', 'desk', 'ada', out=send_code) == 'desk:42'
    warning = next(line for line in said if line.startswith('Your code arrived'))
    assert says in warning and 'event not found for this account' in warning
    assert load_config(tmp_path).connectors == ('desk=fake',)
    assert (tmp_path / 'self/people/ada/channels.toml').read_text() == 'channels = ["desk:42"]\n'


def test_home_folder_pairs_ingests_and_sends_native_ids(tmp_path):
    from brr.daemon2.leases import LocalLeaseAuthority
    from brr.loom.runtime import speak
    from brr.loom.runtime.ledger import read_facts

    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/postbox'
    folder.mkdir(parents=True)
    (folder / 'carries').write_text('')
    (folder / 'in').mkdir()  # A passive input, just like the bundled file transport.
    outgoing = folder / 'out'
    outgoing.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
from brr.loom.runtime.port import parse_frontmatter
letter = parse_frontmatter(Path(sys.argv[1]).read_text())
assert letter['to'] == 'native:42'
with (Path(os.environ['BRNRD_STATE']) / 'sent').open('a') as stream:
    stream.write(json.dumps(letter) + '\\n')
print('{"ids": ["native-receipt"]}')
''')
    outgoing.chmod(0o755)
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    def wire(ident, text):
        (state / 'in' / f'{ident}.md').write_text(_front(dict(kind='letter', id=ident,
                                   to='native:42', **{'from': 'native:42'}), text))
    def send_code(line):
        if code_in(line):
            wire('pair', code_in(line))
    assert setup_channel.pair(home, 'postbox', 'desk', 'ada', out=send_code) == 'desk:native:42'
    assert (tmp_path / 'self/people/ada/channels.toml').read_text() == 'channels = ["desk:native:42"]\n'
    wire('message', 'hello')
    connector.drain(home, 'desk', state / 'in')
    source, = [f for f in read_facts(home) if f.kind == 'source']
    assert source.id == 'source:desk:message'
    assert source.data['channel'] == 'channel:desk/native:42'
    assert source.data['from'] == 'person:ada'
    lease = LocalLeaseAuthority(tmp_path / 'ledger/leases').acquire('router', 'test', 120)
    assert speak.speak(home, lease, 'draft', 'answer', channel='channel:desk/native:42')[0] == 'sent'
    sent = [json.loads(row) for row in (state / 'sent').read_text().splitlines()]
    assert [row['to'] for row in sent] == ['native:42', 'native:42']
    assert sent[-1]['body'] == 'answer'


def test_setup_seeds_a_self_so_a_letter_has_a_thread_to_land_on(tmp_path, monkeypatch):
    # The shape a pairing left before setup seeded anything: a bare people file.
    channels = tmp_path / 'self/people/ada/channels.toml'
    channels.parent.mkdir(parents=True)
    channels.write_text('channels = ["desk:42"]\n')
    monkeypatch.setattr(setup_channel, 'pair', lambda *a, **kw: None)
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'fake',
                               '--name', 'desk', '--person', 'ada']) == 0
    home = Home(tmp_path, 'aaaa')
    assert home.main_thread() == 'inbox' and home.routable('inbox')
    tracked = subprocess.run(['git', '-C', str(tmp_path / 'self'), 'ls-tree', '-r', '--name-only', 'main'],
                             capture_output=True, text=True, check=True).stdout.split()
    assert 'threads/inbox/README.md' in tracked and 'people/ada/agreement.md' in tracked
    assert 'core/onboarding.md' in tracked
    # The pairing's file survives the seed, outside the commit.
    assert channels.read_text() == 'channels = ["desk:42"]\n'
    assert 'people/ada/channels.toml' not in tracked
    assert connector._sender(home, 'desk', '42') == 'person:ada'
    # A second run finds the self and leaves it be.
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'fake',
                               '--name', 'desk', '--person', 'ada']) == 0


def test_setup_turns_the_onboarding_list_into_asks_the_first_wake_shows(tmp_path, monkeypatch):
    from brr.loom.runtime.ledger import read_facts
    from brr.loom.runtime.wishes import ONBOARDING_WISH, waits_on, wake_wishes, wishes
    from brr.loom.runtime.lifecycle import main_snapshot
    monkeypatch.setattr(setup_channel, 'pair', lambda *a, **kw: None)
    argv = ['--home', str(tmp_path), '--kind', 'fake', '--name', 'desk', '--person', 'ada']
    assert setup_channel.main(argv) == 0
    home = Home(tmp_path)
    found = wishes(read_facts(home))
    # The resident's own wish, written by the loom: the person said nothing yet.
    [own] = [w for w in found.values() if w.line == ONBOARDING_WISH]
    assert own.sender == 'resident' and not own.says and not own.parent
    asks = [w for w in found.values() if w.parent == own.id]
    assert [w.line for w in sorted(asks, key=lambda w: w.born)][0] == 'What should I call you?'
    # gh is not signed in here, so the backup offer was left off: brnrd asks it later.
    assert [w.line for w in asks][2:] == [setup_channel.LATER['repo']]
    assert len(asks) == 3 and {w.sender for w in asks} == {'resident'}
    assert not [f for f in read_facts(home) if f.kind == 'wish' and not f.by.startswith('loom:')]
    # They wait on the person, and the home thread's next body wakes with them.
    heads = waits_on(found, main_snapshot(home))
    assert heads == {w.id: 'operator' for w in asks}
    wake = wake_wishes(read_facts(home), home.main_thread())
    assert 'What should I call you?' in wake and 'What do you want help with first?' in wake
    # The list is the self's: a line added later is asked, none twice.
    listed = tmp_path / 'self/core/onboarding.md'
    listed.write_text(listed.read_text() + '- Which language do you write in?\n')
    assert setup_channel.main(argv) == 0
    lines = [w.line for w in wishes(read_facts(home)).values() if w.parent == own.id]
    assert len(lines) == 4 and lines.count('What should I call you?') == 1


def test_pairing_prompt_says_the_person_writes_first(tmp_path):
    lines = []
    with pytest.raises(TimeoutError):
        setup_channel.pair(home_at(tmp_path), 'fake', 'desk', 'ada', timeout=0, out=lines.append)
    assert code_in(lines[0]) and 'does not write first' in lines[0]


@pytest.mark.parametrize('door, linked', [
    ('print(json.dumps(dict(name="@ada_bot", link="https://t.me/ada_bot?start=" + sys.argv[1])))', True),
    ('sys.exit(1)', False),
    ('print("not json")', False),
])
def test_a_door_puts_its_link_in_the_prompt_and_a_broken_one_falls_back(tmp_path, door, linked):
    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/fake'
    shutil.copytree(Path(setup_channel.__file__).parent / 'connectors/fake', folder)
    (folder / 'door').write_text('#!/usr/bin/env python3\nimport json, sys\n' + door + '\n')
    (folder / 'door').chmod(0o755)
    lines = []
    with pytest.raises(TimeoutError):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=0, out=lines.append)
    code = code_in(lines[0])
    assert code and 'does not write first' in lines[0]
    assert (f'https://t.me/ada_bot?start={code}' in lines[0]) == linked


def test_a_door_link_is_also_a_qr_code_a_phone_can_scan(tmp_path):
    segno = pytest.importorskip('segno')
    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/fake'
    shutil.copytree(Path(setup_channel.__file__).parent / 'connectors/fake', folder)
    (folder / 'door').write_text('#!/usr/bin/env python3\nimport json, sys\n'
                                 'print(json.dumps(dict(name="@ada_bot", link="https://t.me/ada_bot?start=" + sys.argv[1])))\n')
    (folder / 'door').chmod(0o755)
    lines = []
    with pytest.raises(TimeoutError):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=0, out=lines.append, qr=True)
    code = code_in(lines[0])
    assert 'scan the code below' in lines[0] and len(lines) == 2
    # Every module is painted explicitly, black or white, and they spell the link.
    painted = [[cell == '40' for cell in re.findall(r'\x1b\[(4[07])m  ', row)] for row in lines[1].splitlines()]
    want = [[bool(dark) for dark in row]
            for row in segno.make(f'https://t.me/ada_bot?start={code}', error='l').matrix_iter(border=2)]
    assert painted == want

    lines = []
    with pytest.raises(TimeoutError):
        setup_channel.pair(Home(tmp_path, 'aaaa'), 'fake', 'desk2', 'ada', timeout=0, out=lines.append, qr=False)
    assert len(lines) == 1 and 'scan' not in lines[0] and 'https://t.me/ada_bot?start=' in lines[0]


def test_guided_setup_asks_in_plain_words_and_derives_the_channel_name(tmp_path, monkeypatch, capsys):
    import io
    calls = []
    monkeypatch.setattr(setup_channel, 'pair', lambda *a, **kw: calls.append(a))
    monkeypatch.setattr('getpass.getuser', lambda: 'Sasha.Petrova')
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: f'/bin/{name}')
    monkeypatch.setattr('brr.loom.runtime.service._windows',
                        lambda home, shell: [{'name': 'session', 'left_pct': 80}])
    monkeypatch.setattr('brr.loom.runtime.service._defaults', lambda: [('claude', ''), ('codex', '')])
    # Piped answers: codex, then switch brnrd cloud off and the own bot on (the page stays on); nothing asks a name.
    monkeypatch.setattr('sys.stdin', io.StringIO('2\n1 2\n'))
    assert setup_channel.main(['--home', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    for asked in ('Which AI should brnrd think with?', 'How should brnrd reach you?'):
        assert asked in out
    # The name is the resident's first question, not a form field.
    for gone in ('Channel kind', 'Name this channel', 'Your person name', 'fake', 'call you', 'Your name'):
        assert gone not in out
    assert [a[1:] for a in calls] == [('telegram', 'telegram', 'sasha.petrova'), ('web', 'web', 'sasha.petrova')]
    assert (tmp_path / 'loom' / 'preferences.toml').read_text().startswith('model.default = "codex"')
    assert load_config(tmp_path).body is None


def test_a_door_connected_again_keeps_its_name_and_a_taken_name_is_numbered(tmp_path):
    home = home_at(tmp_path)
    (tmp_path / 'loom').mkdir(exist_ok=True)
    (tmp_path / 'loom/config.toml').write_text('connectors = ["telegram=telegram"]\n')
    assert setup_channel._channel_name(Home(tmp_path), 'telegram') == 'telegram'
    (tmp_path / 'loom/config.toml').write_text('connectors = ["telegram=fake"]\n')
    assert setup_channel._channel_name(Home(tmp_path), 'telegram') == 'telegram-2'
    assert setup_channel._person_id('  Ada Lovelace! ') == 'ada-lovelace'


def test_a_running_loom_hears_a_channel_paired_after_it_started(tmp_path):
    from brr.loom.runtime.ledger import read_facts
    home = home_at(tmp_path)
    inbox = home.thread_dir('inbox')
    inbox.mkdir(parents=True)
    (inbox / 'README.md').write_text('---\nid: inbox\nstatus: open\ntense: plan\n---\n# Inbox\n')
    inputs = connector.Inputs(home)  # the loom, started before any channel exists
    try:
        inputs.step()
        state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
        def send_code(line):
            code = code_in(line)
            if not code:
                return
            drop = state / 'in'
            # The start link and the typed code: the same code arrives twice.
            for ident in ('code', 'again'):
                (drop / f'{ident}.md').write_text(_front(dict(kind='letter', id=ident,
                                                  to='42', **{'from': '42'}), code))
        assert setup_channel.pair(home, 'fake', 'desk', 'ada', out=send_code) == 'desk:42'
        assert not list((state / 'in').glob('*.md'))
        (state / 'in/hello.md').write_text(_front(dict(kind='letter', id='hello',
                                           to='42', **{'from': '42'}), 'hello brnrd'))
        inputs.step()
        letter, = [f for f in read_facts(home) if f.kind == 'letter']
        assert letter.data['body'] == 'hello brnrd'
        assert letter.data['to'] == 'thread:inbox'
        assert letter.data['from'] == 'person:ada'
    finally:
        inputs.close()


def test_setup_is_done_when_the_first_reply_is_delivered(tmp_path):
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.port import fact_from_port
    from brr.loom.runtime.router import Router
    home = home_at(tmp_path)
    inbox = home.thread_dir('inbox')
    inbox.mkdir(parents=True)
    (inbox / 'README.md').write_text('---\nid: inbox\nstatus: open\ntense: plan\n---\n# Inbox\n')
    (tmp_path / 'self/people/ada').mkdir(parents=True)
    (tmp_path / 'self/people/ada/channels.toml').write_text('channels = ["desk:42"]\n')
    set_value(tmp_path, 'connectors', ['desk=fake'])
    said, phases = [], iter(range(3))
    inputs = connector.Inputs(home)
    def advance(_):
        phase = next(phases)  # A premature return skips the final delivery.
        if phase == 0:
            state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
            (state / 'in/hello.md').write_text(_front(dict(kind='letter', id='hello',
                                                   to='42', **{'from': '42'}), 'hi'))
            inputs.step()
        elif phase == 1:
            letter, = [f for f in read_facts(home) if f.kind == 'letter']
            append(home, fact_from_port(dict(kind='shown', id='s-1/shown', strand='s-1',
                                             gen='1', ids=letter.data['id']), 's-1', 1))
            _deliver_setup_reply(home, letter.data['id'], deliver=False)
        else:
            assert not any('answered in that chat' in line for line in said)
            router = Router(home)
            router.speak_out(router.begin_tick(read_facts(home)))
    try:
        inputs.step()
        assert setup_channel.first_letter(home, 'ada', timeout=10, out=said.append,
                                          running=lambda: True, sleep=advance) == 's-1'
    finally:
        inputs.close()
    assert list(phases) == []
    words = '\n'.join(said)
    assert 'brnrd got your message' in words and 'brnrd answered in that chat (s-1)' in words


def _seed_early_setup_reply(home):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append

    append(home, Fact(kind='letter', by='person:ada', id='hello',
                      data={'from': 'person:ada', 'body': 'ok'}))
    append(home, Fact(kind='shown', by='s-1', id='shown',
                      data={'strand': 's-1', 'gen': 1, 'ids': ['hello']}))
    append(home, Fact(kind='letter', by='s-1', id='s-1/answer',
                      data={'from': 's-1', 're': 'hello', 'to': 'channel:page/ada'}))
    append(home, Fact(kind='speech', by='loom', id='sent',
                      data={'key': 's-1/answer', 'state': 'sent'}))


def test_setup_counts_first_letter_landed_before_wait(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    monkeypatch.setattr(setup_channel, '_fuel_step', lambda *a: None)
    step = setup_channel._step

    def show_step(label):
        step(label)
        if label.startswith('Say hello'):
            _seed_early_setup_reply(Home(tmp_path))

    monkeypatch.setattr(setup_channel, '_step', show_step)
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web',
                               '--person', 'ada', '--wait', '1']) == 0
    out = capsys.readouterr().out
    assert 'brnrd got your message' in out
    assert 'brnrd answered in that chat (s-1)' in out


def test_setup_counts_first_letter_landed_during_loom_start(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    monkeypatch.setattr(setup_channel, '_fuel_step', lambda *a: None)
    monkeypatch.setattr(setup_channel, '_run_loom',
                        lambda home, before: _seed_early_setup_reply(home))

    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web',
                               '--person', 'ada', '--wait', '1']) == 0
    out = capsys.readouterr().out
    assert 'brnrd got your message' in out
    assert 'brnrd answered in that chat (s-1)' in out


def test_setup_says_when_nothing_is_running_to_hear_the_first_letter(tmp_path):
    home = home_at(tmp_path)
    said = []
    with pytest.raises(TimeoutError, match='No message from you reached brnrd'):
        setup_channel.first_letter(home, 'ada', timeout=.2, out=said.append, running=lambda: False,
                                   sleep=lambda s: None)
    assert said == [said[0]] and '`brnrd loom install`' in said[0]


def test_brnrd_setup_passes_wait_through(monkeypatch):
    """`brnrd setup --wait 15` was refused by the outer parser before the guided setup saw it."""
    from brr import cli
    seen = []
    monkeypatch.setattr(setup_channel, 'main', lambda argv: seen.append(argv) or 0)
    cli.main(['setup', '--kind', 'fake', '--wait', '15'])
    assert seen == [['--kind', 'fake', '--timeout', '180', '--wait', '15.0']]


def test_the_body_step_shows_every_harness_with_its_fuel_and_keeps_a_set_one_on_enter(tmp_path, monkeypatch, capsys,
                                                                                       no_harness_on_path):
    """Sasha's install: claude was already set, codex (no model in its config) was neither offered nor shown."""
    import io
    from brr.loom.runtime.adapters import default_body, prefer
    home = home_at(tmp_path)
    prefer(home, 'default', 'claude')
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: f'/bin/{name}')
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'no-codex-config'))
    fuel = {'claude': [{'name': 'session', 'left_pct': 71}, {'name': 'week', 'left_pct': 50}],
            'codex': [{'name': 'session', 'left_pct': 100}]}
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: fuel[shell])
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr('sys.stdin', io.StringIO('\n'))
    setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert '1. claude: session 71% · week 50% left' in out
    assert '2. codex: session 100% left' in out
    assert 'claude (kept)' in out and default_body(home) == 'claude'
    monkeypatch.setattr('sys.stdin', io.StringIO('2\n'))
    setup_channel._choose_body(home)
    assert default_body(home) == 'codex'


def test_the_ai_screen_ticks_opencode_free_with_a_stub_python3_first_on_path(tmp_path, monkeypatch, capsys,
                                                                             no_harness_on_path):
    """The live setup-screen defect: a login PATH whose python3 exits 1 still reads OpenCode unmetered."""
    home = home_at(tmp_path)
    stub = tmp_path / 'stub-bin'
    stub.mkdir()
    python3 = stub / 'python3'
    python3.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
    python3.chmod(0o755)
    monkeypatch.setenv('PATH', str(stub) + os.pathsep + os.environ.get('PATH', os.defpath))
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr(setup_channel, '_has_binary', lambda shell: shell == 'opencode')
    found = tmp_path / 'opencode'
    found.write_text('#!/bin/sh\n', encoding='utf-8')
    found.chmod(0o755)
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(found))
    choice = setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert choice
    assert '1. opencode: unmetered (free models: no account, a daily request limit)' in out
    assert 'probe exited 1' not in out
    assert 'No AI here is signed in with use left yet' not in out


def test_a_plain_start_pairs_nothing_and_the_chat_asks_for_the_code(tmp_path):
    home = home_at(tmp_path)
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    drop = state / 'in'
    lines = []
    def press_start_then_send(line):
        lines.append(line)
        if code_in(line):
            (drop / 'start.md').write_text(_front(dict(kind='letter', id='start',
                                           to='42', **{'from': '42'}), '/start'))
        elif line.startswith('Start was pressed'):
            (drop / 'code.md').write_text(_front(dict(kind='letter', id='code',
                                          to='42', **{'from': '42'}), code_in(lines[0])))
    assert setup_channel.pair(home, 'fake', 'desk', 'ada', out=press_start_then_send) == 'desk:42'
    sent = [json.loads(r)['text'] for r in (tmp_path / 'loom/channel-fake.jsonl').read_text().splitlines()]
    assert sent[0] == 'Send me the code your terminal shows, and this chat is paired.'
    assert sent[1].startswith('Paired ✓')
    assert code_in(lines[0]) in lines[1] and not (drop / 'start.md').exists()


def test_a_shared_bot_is_given_its_own_code_and_no_qr(tmp_path):
    home = home_at(tmp_path)
    folder = tmp_path / 'loom/connectors/fake'
    shutil.copytree(Path(setup_channel.__file__).parent / 'connectors/fake', folder)
    (folder / 'door').write_text('#!/usr/bin/env python3\nimport json, sys\n'
                                 'print(json.dumps(dict(name="@brnrd_bot", link="https://t.me/brnrd_bot?start=PK-AB12",'
                                 ' code="PK-AB12", qr=False)))\n')
    (folder / 'door').chmod(0o755)
    lines = []
    with pytest.raises(TimeoutError):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=0, out=lines.append, qr=True)
    assert len(lines) == 1 and 'scan' not in lines[0]
    assert 'open @brnrd_bot yourself and send the code PK-AB12.' in lines[0]


def test_setup_run_again_shows_the_home_and_asks_nothing(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.config import seed_config
    seed_config(tmp_path)
    set_value(tmp_path, 'connectors', ['telegram=telegram'])
    def asked(*_a, **_kw):
        raise AssertionError('a set-up home was asked something')
    monkeypatch.setattr('builtins.input', asked)
    monkeypatch.setattr(setup_channel, 'pair', asked)
    monkeypatch.setattr(setup_channel, '_choose_body', asked)
    assert setup_channel.main(['--home', str(tmp_path)]) == 0
    shown = capsys.readouterr().out
    assert 'brnrd is set up here' in shown and 'talks over telegram' in shown
    assert 'brnrd setup channel' in shown


def test_the_code_is_typed_by_a_person_never_hex():
    for _ in range(200):
        code = setup_channel.pairing_code()
        assert re.fullmatch(r'[A-HJKMNP-Z2-9]{3}-[A-HJKMNP-Z2-9]{3}', code)
    assert setup_channel._says_code(' k7q m9x ', 'K7Q-M9X')
    assert setup_channel._says_code('/start K7Q-M9X', 'K7Q-M9X')
    assert not setup_channel._says_code('/start', 'K7Q-M9X')


def test_the_offers_start_on_and_enter_keeps_them(capsys):
    rows = [('repo', 'Back up', ''), ('app', 'App', ''), ('board', 'Board', '')]
    assert setup_channel.checklist(rows, keys=iter(['\r'])) == {'repo', 'app', 'board'}
    # Down once, space: the App goes off; up past the top wraps to the board.
    assert setup_channel.checklist(rows, keys=iter(['\x1b[B', ' ', '\r'])) == {'repo', 'board'}
    assert setup_channel.checklist(rows, keys=iter(['\x1b[A', ' ', '\n'])) == {'repo', 'app'}
    assert 'Enter confirms' in capsys.readouterr().out


def _screen(out, width):
    """The lines a terminal ``width`` wide shows after ``out``: wraps, cursor up, clear down."""
    lines, row, col = [[]], 0, 0
    i = 0
    while i < len(out):
        esc = re.match(r'\x1b\[([0-9;?]*)([A-Za-z])', out[i:])
        if esc:
            arg, op = esc.groups()
            if op == 'A':
                row = max(0, row - int(arg or 1))
            elif op == 'J':
                del lines[row + 1:]
                lines[row] = lines[row][:col]
            elif op == 'K' and arg == '2':
                lines[row] = []
            i += esc.end()
            continue
        ch = out[i]
        i += 1
        if ch == '\r':
            col = 0
        elif ch == '\n':
            row, col = row + 1, 0
            while len(lines) <= row:
                lines.append([])
        else:
            if col == width:
                row, col = row + 1, 0
                while len(lines) <= row:
                    lines.append([])
            line = lines[row]
            line[col:col + 1] = [ch]
            col += 1
    return [''.join(line) for line in lines if line]


def test_a_narrow_window_redraws_the_picker_in_place(capsys, monkeypatch):
    # Letter 11752: rows wider than the window wrapped, and each arrow left copies.
    monkeypatch.setattr(setup_channel.shutil, 'get_terminal_size', lambda *a: shutil.os.terminal_size((24, 20)))
    rows = [('cloud', 'brnrd cloud: chat on brnrd.dev from any browser', ''),
            ('web', 'The page on this computer · connected', ''), ('tg', 'Telegram', '')]
    setup_channel.checklist(rows, keys=iter(['\x1b[B', '\x1b[B', ' ', '\x1b[A', '\r']))
    shown = ''.join(_screen(capsys.readouterr().out, 24))
    assert shown.count('Telegram') == 1 and shown.count('brnrd cloud') == 1
    assert shown.count('[') == 3


def test_an_offer_that_cannot_be_had_shows_off_with_its_reason_and_cannot_be_switched_on(capsys):
    rows = [('repo', 'Back up', 'needs gh signed in'), ('app', 'App', '')]
    assert setup_channel.checklist(rows, keys=iter([' ', '\r'])) == {'app'}
    assert setup_channel.checklist(rows[:1], keys=iter([])) == set()
    out = capsys.readouterr().out
    assert 'needs gh signed in' in out and out.count('Enter confirms') == 1  # the lone dead row asks nothing


def test_piped_setup_keeps_the_offers_on_enter_and_numbers_leave_them_out(monkeypatch):
    import io
    rows = [('repo', 'Back up', ''), ('app', 'App', ''), ('board', 'Board', '')]
    monkeypatch.setattr('sys.stdin', io.StringIO('\n'))
    assert setup_channel.checklist(rows) == {'repo', 'app', 'board'}
    monkeypatch.setattr('sys.stdin', io.StringIO('1, 3\n'))
    assert setup_channel.checklist(rows) == {'app'}


def test_cloud_setup_offers_backup_and_app_and_brnrd_asks_what_was_left_off(tmp_path, monkeypatch):
    import io
    from brr.loom.runtime.ledger import read_facts
    from brr.loom.runtime.wishes import wishes
    paired, made = [], []
    monkeypatch.setattr(setup_channel, '_gh_login', lambda: ('ada', ''))
    monkeypatch.setattr(setup_channel, 'backup_repo', lambda home, login: setup_channel.SELF_REPO)
    monkeypatch.setattr(setup_channel, 'back_up_self', lambda home, login, repo: made.append(login) or ('u', True, False))
    monkeypatch.setattr(setup_channel, 'pair', lambda *a, **kw: paired.append(a[1]))
    # Piped: Enter for the body, then leave the App (2) out.
    monkeypatch.setattr('sys.stdin', io.StringIO('2\n'))
    argv = ['--home', str(tmp_path), '--kind', 'relay', '--name', 'cloud', '--person', 'ada']
    assert setup_channel.main(argv) == 0
    assert made == ['ada'] and paired == ['relay']
    lines = {w.line for w in wishes(read_facts(Home(tmp_path))).values()}
    assert setup_channel.LATER['app'] in lines
    assert setup_channel.LATER['repo'] not in lines and 'board' not in setup_channel.LATER


@pytest.mark.parametrize('outcome', ['skipped', 'failed', 'paired'])
def test_cloud_app_offer_follows_pairing(tmp_path, monkeypatch, capsys, outcome):
    import io
    from brr.loom.runtime.ledger import read_facts
    from brr.loom.runtime.wishes import wishes

    events = []

    def pair(home, kind, name, person, **kwargs):
        if kind == 'relay':
            if outcome == 'skipped':
                raise KeyboardInterrupt
            if outcome == 'failed':
                raise TimeoutError('cloud did not pair')
        events.append(('paired', kind))
        return f'{kind}:local'

    monkeypatch.setattr(setup_channel, 'pair', pair)
    monkeypatch.setattr('webbrowser.open', lambda url: events.append(('open', url)))
    monkeypatch.setattr('sys.stdout.isatty', lambda: True)
    monkeypatch.setattr('sys.stdin', io.StringIO('\n\n\n'))
    assert setup_channel.main(['--home', str(tmp_path), '--person', 'ada', '--wait', '0']) == 0

    expected = [('paired', 'web')]
    if outcome == 'paired':
        expected = [('paired', 'relay'), *expected, ('open', setup_channel.APP_URL)]
    assert events == expected
    out = capsys.readouterr().out
    app_lines = [line for line in out.splitlines() if setup_channel.APP_URL in line]
    if outcome == 'paired':
        assert len(app_lines) == 1 and 'Next,' in app_lines[0] and '✓' not in app_lines[0]
    else:
        assert not app_lines
    lines = {wish.line for wish in wishes(read_facts(Home(tmp_path))).values()}
    assert (setup_channel.LATER['app'] in lines) == (outcome != 'paired')


@pytest.mark.parametrize('signed_in', [False, True])
def test_the_cloud_door_and_the_app_start_off_when_gh_is_signed_out(tmp_path, monkeypatch, capsys, signed_in):
    import io
    paired = []
    monkeypatch.setattr(setup_channel, '_gh_signed_in', lambda: signed_in)
    monkeypatch.setattr(setup_channel, '_choose_body', lambda home: False)
    monkeypatch.setattr(setup_channel, 'pair', lambda home, kind, *a, **kw: paired.append(kind) or f'{kind}:local')
    monkeypatch.setattr('sys.stdin', io.StringIO('\n\n\n'))
    assert setup_channel.main(['--home', str(tmp_path), '--person', 'ada', '--wait', '0']) == 0
    out = capsys.readouterr().out
    assert ('relay' in paired) == signed_in
    assert 'web' in paired
    assert ('need no account' in out) == (not signed_in)


def test_an_own_bot_setup_offers_only_the_backup(tmp_path):
    from brr.loom.runtime.selfrepo import init_self
    home = home_at(tmp_path)
    init_self(tmp_path, person='ada')
    assert [k for k, _, _ in setup_channel.offers(home, 'telegram', 'ada')] == ['repo']
    assert [k for k, _, _ in setup_channel.offers(home, 'relay', 'ada')] == ['repo', 'app']
    subprocess.run(['git', '-C', str(tmp_path / 'self'), 'remote', 'add', 'origin', 'https://x/y.git'], check=True)
    assert setup_channel.offers(home, 'telegram', 'ada') == []


def test_the_backup_adopts_only_a_private_repo(tmp_path, monkeypatch):
    from brr import home_link
    from brr.loom.runtime.selfrepo import init_self
    home = home_at(tmp_path)
    init_self(tmp_path, person='ada')
    created = []
    monkeypatch.setattr(home_link, '_repo_view', lambda owner, name: {'visibility': 'PUBLIC'})
    with pytest.raises(ValueError, match='not private'):
        setup_channel.back_up_self(home, 'ada')
    monkeypatch.setattr(home_link, '_repo_view', lambda owner, name: None)
    monkeypatch.setattr(home_link, '_repo_create', lambda owner, name: created.append(f'{owner}/{name}'))
    url, _pushed, already = setup_channel.back_up_self(home, 'ada')
    assert already is False
    assert created == ['ada/brnrd-self'] and url == 'https://github.com/ada/brnrd-self.git'
    got = subprocess.run(['git', '-C', str(tmp_path / 'self'), 'remote', 'get-url', 'origin'],
                         capture_output=True, text=True).stdout.strip()
    assert got == url


def _backed_up_self(tmp_path, monkeypatch):
    """An earlier install's self, pushed to a private ``ada/brnrd-self`` (a bare repo here)."""
    from brr import home_link
    from brr.loom.runtime.selfrepo import init_self
    init_self(tmp_path / 'before', person='ada')
    # A commit the later seed does not have. Two fresh seeds in the same
    # second share a hash, and a shared hash is not this install's backup.
    earlier = tmp_path / 'before' / 'self'
    (earlier / 'earlier-install.txt').write_text('from another computer\n')
    subprocess.run(
        ['git', '-C', str(earlier), '-c', 'user.email=ada@example.com', '-c', 'user.name=Ada',
         '-c', 'commit.gpgsign=false', 'add', 'earlier-install.txt'], check=True)
    subprocess.run(
        ['git', '-C', str(earlier), '-c', 'user.email=ada@example.com', '-c', 'user.name=Ada',
         '-c', 'commit.gpgsign=false', 'commit', '-m', 'an earlier install'], check=True)
    remote = tmp_path / 'remote' / 'brnrd-self.git'
    subprocess.run(['git', 'clone', '-q', '--bare', str(tmp_path / 'before/self'), str(remote)], check=True)
    monkeypatch.setattr(home_link, '_repo_view',
                        lambda owner, name: {'visibility': 'PRIVATE'} if name == 'brnrd-self' else None)
    monkeypatch.setattr(setup_channel, '_repo_url', lambda login, name: str(tmp_path / 'remote' / f'{name}.git'))
    return subprocess.run(['git', '-C', str(remote), 'rev-parse', 'main'],
                          capture_output=True, text=True, check=True).stdout.strip()


def test_a_new_install_restores_the_memory_its_backup_holds(tmp_path, monkeypatch):
    """Item 7 (Sasha's reinstall): setup looks at the backup first and takes the memory back, never seeding over it."""
    (tmp_path / 'home').mkdir()
    home = home_at(tmp_path / 'home')
    sha = _backed_up_self(tmp_path, monkeypatch)
    assert setup_channel.backup_repo(home, 'ada', ask=lambda question, default: default) == 'brnrd-self'
    self_dir = tmp_path / 'home/self'
    assert subprocess.run(['git', '-C', str(self_dir), 'rev-parse', 'main'],
                          capture_output=True, text=True).stdout.strip() == sha
    assert (self_dir / '.git/hooks/pre-receive').is_file()
    # The restored self has its origin, so the backup offer is gone.
    assert setup_channel.offers(home, 'telegram', 'ada') == []


def test_a_second_run_whose_origin_is_the_backup_changes_nothing(tmp_path, monkeypatch, capsys):
    """A repeated setup finds this install's own backup and leaves it there."""
    from brr import home_link
    from brr.loom.runtime.selfrepo import init_self
    home = home_at(tmp_path)
    init_self(tmp_path, person='ada')
    remote = tmp_path / 'remote.git'
    self_dir = tmp_path / 'self'
    subprocess.run(['git', 'clone', '-q', '--bare', str(self_dir), str(remote)], check=True)
    subprocess.run(['git', '-C', str(self_dir), 'remote', 'add', 'origin', str(remote)], check=True)
    tip = subprocess.run(['git', '-C', str(remote), 'rev-parse', 'main'],
                         capture_output=True, text=True, check=True).stdout
    monkeypatch.setattr(home_link, '_repo_view', lambda owner, name: {'visibility': 'PRIVATE'})
    monkeypatch.setattr(setup_channel, '_repo_url', lambda login, name: str(remote))
    url, pushed, already = setup_channel.back_up_self(home, 'ada')
    assert already is True and pushed is True and url == str(remote)
    assert subprocess.run(['git', '-C', str(remote), 'rev-parse', 'main'],
                          capture_output=True, text=True, check=True).stdout == tip
    assert subprocess.run(['git', '-C', str(self_dir), 'remote', 'get-url', 'origin'],
                          capture_output=True, text=True, check=True).stdout.strip() == str(remote)
    setup_channel._take_offers(home, {'repo'}, [('repo', 'backup', 'why')], 'ada')
    said = capsys.readouterr().out
    assert 'already backed up to' in said and 'backup not set up' not in said

    other = tmp_path / 'other'
    other.mkdir()
    init_self(other, person='ada')
    bare = tmp_path / 'ancestor.git'
    subprocess.run(['git', 'clone', '-q', '--bare', str(other / 'self'), str(bare)], check=True)
    monkeypatch.setattr(setup_channel, '_repo_url', lambda login, name: str(bare))
    _url, _pushed, ancestor = setup_channel.back_up_self(Home(other, 'aaaa'), 'ada')
    assert ancestor is True
    assert subprocess.run(['git', '-C', str(other / 'self'), 'remote'],
                          capture_output=True, text=True).stdout.strip() == ''


def test_a_chat_reply_with_no_message_id_is_not_called_answered(tmp_path):
    """A speech marked sent, with no chat receipt, is not a reply the person saw."""
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    home = home_at(tmp_path)
    (tmp_path / 'self/people/ada').mkdir(parents=True)
    said = []

    def plant(_wait):
        if said:
            time.sleep(2)
            return
        append(home, Fact(kind='letter', by='person:ada', id='hello', data={
            'id': 'hello', 'from': 'person:ada', 'body': 'hey'}))
        append(home, Fact(kind='shown', by='loom:aaaa', id='s-1/shown', data={
            'strand': 's-1', 'gen': '1', 'ids': ['hello']}))
        append(home, Fact(kind='letter', by='strand:s-1', id='s-1/answer', data={
            'id': 's-1/answer', 'from': 's-1', 're': 'hello',
            'to': 'channel:relay/telegram:555', 'body': 'hello'}))
        append(home, Fact(kind='speech', by='loom:aaaa', id='speech:sent:s-1/answer', data={
            'key': 's-1/answer', 'state': 'sent'}))

    with pytest.raises(TimeoutError, match='no reply was delivered'):
        setup_channel.first_letter(home, 'ada', timeout=3, out=said.append,
                                   running=lambda: True, sleep=plant)
    assert not any('answered in that chat' in line for line in said)


def test_a_pairing_refusal_stops_setup_with_those_words(tmp_path):
    home = home_at(tmp_path)
    state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
    words = ("This chat is already paired to o…t's account. "
             "On that account's board, open Telegram and WhatsApp and revoke this chat. "
             "This setup did not move it.")

    def drop(_line):
        (state / 'in').mkdir(parents=True, exist_ok=True)
        (state / 'in' / 'nope.md').write_text(_front(
            dict(kind='letter', id='nope', to='42', **{'from': '42'}), words))

    with pytest.raises(ValueError, match='revoke this chat'):
        setup_channel.pair(home, 'fake', 'desk', 'ada', timeout=2, out=drop)
    assert not (tmp_path / 'self/people/ada/channels.toml').exists()
    assert not (state / 'in' / 'nope.md').exists()


def test_a_declined_restore_backs_up_to_a_new_name_and_never_pushes_over_the_old(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.selfrepo import init_self
    (tmp_path / 'home').mkdir()
    home = home_at(tmp_path / 'home')
    sha = _backed_up_self(tmp_path, monkeypatch)
    assert setup_channel.backup_repo(home, 'ada', ask=lambda question, default: 'no') == 'brnrd-self-2'
    assert not (tmp_path / 'home/self').exists()
    init_self(tmp_path / 'home', person='ada')
    with pytest.raises(ValueError, match="holds brnrd's memory"):
        setup_channel.back_up_self(home, 'ada', 'brnrd-self')
    setup_channel._take_offers(home, {'repo'}, [('repo', 'backup', 'why')], 'ada', 'brnrd-self')
    said = capsys.readouterr().out
    assert 'backup not set up' not in said
    assert "ada/brnrd-self holds brnrd's memory from another computer or an earlier install" in said
    assert 'This install did not push, and its memory stays on this computer.' in said
    assert 'https://github.com/ada/brnrd-self' in said
    tipped = subprocess.run(
        ['git', '-C', str(tmp_path / 'remote' / 'brnrd-self.git'), 'rev-parse', 'main'],
        capture_output=True, text=True, check=True).stdout.strip()
    assert tipped == sha


def test_a_refused_pairing_answer_says_what_the_person_does():
    """Item 6: Telegram's own reason is carried through, and the message says what to do."""
    told = setup_channel._what_to_do('Telegram refused sendMessage (HTTP 403: Forbidden: bot was blocked by the user)',
                                     '@ada_bot')
    assert 'Restart' in told
    assert '@ada_bot' in setup_channel._what_to_do('Telegram refused sendMessage (HTTP 403)', '@ada_bot')
    assert setup_channel._what_to_do('relay: event not found for this account', None) == ''


def test_telegram_errors_carry_telegrams_reason_and_never_the_token(tmp_path, monkeypatch):
    import importlib.util
    import io
    from urllib.error import HTTPError
    path = Path(setup_channel.__file__).parent / 'connectors/telegram/common.py'
    spec = importlib.util.spec_from_file_location('telegram_common_test', path)
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    (tmp_path / 'token').write_text('123:SECRET\n')
    monkeypatch.setenv('BRNRD_STATE', str(tmp_path))

    def refuse(code, text):
        def urlopen(request, timeout):
            raise HTTPError(request.full_url, code, 'x', {},
                            io.BytesIO(json.dumps({'ok': False, 'description': text}).encode()))
        return urlopen
    monkeypatch.setattr(common, 'urlopen', refuse(403, 'Forbidden: bot was blocked by the user'))
    with pytest.raises(common.Refused) as refused:
        common.call('sendMessage', {})
    assert 'blocked by the user' in str(refused.value) and 'SECRET' not in str(refused.value)
    monkeypatch.setattr(common, 'urlopen', refuse(409, 'Conflict: terminated by other getUpdates request'))
    with pytest.raises(RuntimeError, match='another program is reading this bot'):
        common.call('getUpdates', {})


def test_setup_refuses_zero_doors_and_connects_every_door_picked(tmp_path, monkeypatch, capsys):
    """Item 2: cloud and own bot are one list, not either-or, and brnrd needs at least one."""
    import io
    calls = []
    monkeypatch.setattr(setup_channel, 'pair', lambda home, kind, name, person, **kw: calls.append((kind, name)))
    monkeypatch.setattr(setup_channel, '_take_offers', lambda home, picked, rows, login, repo: [])
    # A first setup starts on brnrd cloud and the page. Switch both off (nothing left: refused), then from the
    # start again add the own bot: all three doors are offered and each one ticked is walked in turn.
    monkeypatch.setattr('sys.stdin', io.StringIO('1 3\n2\n\n'))
    assert setup_channel.main(['--home', str(tmp_path), '--person', 'ada']) == 0
    out = capsys.readouterr().out
    assert 'at least one way to reach you' in out
    assert all(label in out for label in setup_channel.CHOICES.values())
    assert calls == [('relay', 'relay'), ('telegram', 'telegram'), ('web', 'web')]


def test_the_web_door_needs_no_code_and_its_page_is_the_link_and_the_board_writes_through_it(tmp_path):
    """The page on this computer as a door: setup gives it a loopback port, the board's letters come from it."""
    from brr.loom.runtime import board
    from brr.loom.runtime.selfrepo import init_self
    home = home_at(tmp_path)
    init_self(tmp_path, person='ada')
    setup_channel._enroll(home, 'fake', 'desk', 'ada', ['desk:42'])
    links, output = [], []
    assert setup_channel.pair(home, 'web', 'web', 'ada', links=links, out=output.append) == 'web:local'
    assert all('saved' not in line for line in output)
    port = load_config(tmp_path).board_port
    assert port and port.isdigit()
    assert links == [('In your browser', f'http://127.0.0.1:{port}')]
    assert setup_channel.door_states(home)['web'] == ('web', True, f'at http://127.0.0.1:{port}')
    # Run again: the port stays, so the page keeps its address.
    setup_channel.pair(home, 'web', 'web', 'ada')
    assert load_config(tmp_path).board_port == port
    # The page comes first though the chat was enrolled first: a letter typed there is answered there.
    assert board.person_of(home, None) == ('ada', 'web', 'local')
    board.Parts(home, lambda: load_config(tmp_path), None).send('hello')
    connector.drain(home, 'web', tmp_path / 'loom/connectors/web/state/in', {})
    from brr.loom.runtime.ledger import read_facts
    letter = next(f for f in read_facts(home) if f.kind == 'letter')
    assert letter.data['from'] == 'person:ada'


def test_the_web_door_goes_dark_when_its_port_is_unset_and_setup_mends_it(tmp_path):
    home = home_at(tmp_path)
    setup_channel.pair(home, 'web', 'web', 'ada')
    set_value(tmp_path, 'board_port', '')
    assert setup_channel.door_states(home)['web'][1] is False
    setup_channel.pair(home, 'web', 'web', 'ada')
    assert setup_channel.door_states(home)['web'][1] is True


def _walk(monkeypatch, tmp_path, answers, outcomes):
    """``_walk_doors`` with piped answers; ``outcomes[kind]`` is a list of what each try at that door does."""
    import io
    monkeypatch.setattr('sys.stdin', io.StringIO(answers))
    tried = []

    def connect(kind):
        tried.append(kind)
        what = outcomes[kind].pop(0)
        if isinstance(what, BaseException):
            raise what
        return what
    kinds = ['fake', 'relay', 'telegram', 'web']
    return tried, lambda doors: setup_channel._walk_doors(home_at(tmp_path), doors, kinds, connect)


def test_a_door_skipped_with_ctrl_c_goes_on_and_the_page_still_connects(tmp_path, monkeypatch, capsys):
    """9989: every door step can be skipped; with nothing else connected, the page is the door."""
    tried, walk = _walk(monkeypatch, tmp_path, '\n', {'relay': [KeyboardInterrupt()], 'web': ['web:local']})
    assert walk(['web', 'relay']) == (['web:local'], ['relay'])
    assert tried == ['relay', 'web']  # the page last: it needs nothing, the others may
    out = capsys.readouterr().out
    assert 'Ctrl-C skips this one' in out and 'on the page for now; add more: brnrd setup channel' in out


def test_back_goes_to_the_list_and_q_stops(tmp_path, monkeypatch):
    # b: the list again (piped: switch the own bot on), and the walk goes on from the new picks, relay again included.
    tried, walk = _walk(monkeypatch, tmp_path, 'b\n2\n', {'relay': [KeyboardInterrupt(), 'relay:1'],
                                                         'telegram': ['telegram:1'], 'web': ['web:local']})
    assert walk(['relay', 'web']) == (['relay:1', 'telegram:1', 'web:local'], [])
    assert tried == ['relay', 'relay', 'telegram', 'web']
    (tmp_path / 'q').mkdir()
    tried, walk = _walk(monkeypatch, tmp_path / 'q', 'q\n', {'relay': [KeyboardInterrupt()]})
    with pytest.raises(KeyboardInterrupt):
        walk(['relay'])


def test_with_the_page_switched_off_a_dead_end_brings_the_list_back_once(tmp_path, monkeypatch, capsys):
    # Relay fails; the list comes back once (piped: Enter keeps its picks, relay again), it fails again: setup stops.
    tried, walk = _walk(monkeypatch, tmp_path, '3\n', {'relay': [ValueError('no'), ValueError('no')]})
    with pytest.raises(ValueError, match='No door was connected'):
        walk(['relay'])
    assert capsys.readouterr().out.count('No door connected yet; pick again') == 1
    assert tried == ['relay', 'relay']


def test_the_first_word_lands_the_house_rules_and_the_first_reply_offers_the_interview_once(tmp_path):
    import threading
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import grants, guards, labels
    from brr.loom.runtime.firstword import INTERVIEW
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.router import Router
    from brr.loom.runtime.selfrepo import init_self
    home = home_at(tmp_path)
    init_self(tmp_path, person='ada')
    self_dir = tmp_path / 'self'
    (self_dir / 'people/ada/channels.toml').write_text('channels = ["desk:42"]\n')
    set_value(tmp_path, 'connectors', ['desk=fake'])
    assert guards.load(self_dir) == ([], [])  # a fresh self: nothing to refuse with
    said, result = [], {}

    ready = threading.Event()
    def pause(_):
        ready.set()
        time.sleep(.02)

    def wait():
        try:
            result['strand'] = setup_channel.first_letter(home, 'ada', timeout=30, out=said.append,
                                                          running=lambda: True, sleep=pause)
        except Exception as exc:
            result['error'] = exc
    inputs = connector.Inputs(home)
    waiter = threading.Thread(target=wait)
    waiter.start()
    assert ready.wait(10)
    try:
        inputs.step()
        state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
        (state / 'in/hello.md').write_text(_front(dict(kind='letter', id='hello', to='42', **{'from': '42'}), 'hi'))
        inputs.step()
        letter, = [f for f in read_facts(home) if f.kind == 'letter']
        deadline = time.monotonic() + 30
        while not any('house rules' in line for line in said) and time.monotonic() < deadline:
            time.sleep(.05)
        from brr.loom.runtime.port import fact_from_port
        append(home, fact_from_port(dict(kind='shown', id='s-1/shown', strand='s-1',
                                         gen='1', ids=letter.data['id']), 's-1', 1))
        assert waiter.is_alive()
        _deliver_setup_reply(home, letter.data['id'])
        waiter.join(30)
    finally:
        inputs.close()
    assert result == {'strand': 's-1'}, said
    cited = f"letter:{letter.data['id']}"
    # The owner can grant and is no stranger; no guard is landed (threads/judged-acts: the floor is the mark's rule).
    assert grants.owners(self_dir) == {'person:ada'}
    assert labels.is_stranger('person:ada', self_dir) is False
    found, errors = guards.load(self_dir)
    assert errors == [] and found == []
    main = lambda path: subprocess.run(['git', '-C', str(self_dir), 'show', f'main:{path}'],
                                       capture_output=True, text=True, check=True).stdout
    assert f"[{letter.data['id']}]" in main('people/ada/agreement.md')
    assert '## between us' in main('people/ada/page.md')
    # 11201: the seeded page tells its writer to rewrite the line a new one replaces, and to date what is still to come.
    head = ' '.join(main('people/ada/page.md').split('## who')[0].split())
    assert 'find the line it replaces and rewrite that one' in head and '· due <date>' in head
    # A second sight of a first word changes nothing on main.
    tip = subprocess.run(['git', '-C', str(self_dir), 'rev-parse', 'main'], capture_output=True, text=True).stdout
    from brr.loom.runtime.firstword import first_word
    assert first_word(home, 'ada', 'other') == []
    assert subprocess.run(['git', '-C', str(self_dir), 'rev-parse', 'main'],
                          capture_output=True, text=True).stdout == tip
    # The first reply carries the interview line; the next one does not.
    append(home, Fact(kind='router', by='loom:aaaa', id='router:1', data={'gen': 1}))
    router = Router(home)
    for n in (1, 2):
        key = f's-aaaa-inbox/answer-{n}'
        append(home, Fact(kind='lease', by='loom:aaaa', id=f'lease:inbox:{n}', data={
            'strand': 's-aaaa-inbox', 'thread': 'inbox', 'gen': n, 'router_gen': 1}))
        append(home, Fact(kind='letter', by='strand:s-aaaa-inbox', id=key, data={
            'id': key, 'from': 's-aaaa-inbox', 'to': 'channel:desk/42', 'gen': n, 'router_gen': 1,
            'body': f'answer {n}'}))
        facts = router.begin_tick(read_facts(home))
        router.speak_out(facts)
    sent = [json.loads(row)['text'] for row in (tmp_path / 'loom/channel-fake.jsonl').read_text().splitlines()]
    assert len(sent) == 3, sent
    assert sent[0].count(INTERVIEW) == 1
    assert all(INTERVIEW not in text for text in sent[1:])


def _deliver_setup_reply(home, re, strand='s-1', ident='answer', deliver=True):
    """Use the port parser and real router/connector speech writer."""
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.port import fact_from_port
    from brr.loom.runtime.router import Router
    append(home, Fact(kind='router', by='loom:aaaa', id='router:setup', data={'gen': 1}))
    append(home, Fact(kind='lease', by='loom:aaaa', id=f'lease:{strand}:1', data={
        'strand': strand, 'thread': 'inbox', 'gen': 1, 'router_gen': 1}))
    from brr.loom.runtime.loom import _stamp_router
    reply = fact_from_port(dict(kind='letter', id=f'{strand}/{ident}',
                                to='channel:desk/42', re=re, body='hello'), strand, 1)
    _stamp_router(reply, read_facts(home))
    append(home, reply)
    if deliver:
        router = Router(home)
        router.speak_out(router.begin_tick(read_facts(home)))


@pytest.mark.parametrize('answering', [True, False])
@pytest.mark.parametrize('collector_error', [None, 'credentials missing'])
def test_failed_fuel_read_explains_sign_in_and_cannot_keep_the_default(
        tmp_path, monkeypatch, capsys, no_harness_on_path, answering, collector_error):
    import io
    from brr.loom.runtime.adapters import default_body, prefer
    from brr.loom.runtime import usage
    home = home_at(tmp_path)
    prefer(home, 'default', 'claude')
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: f'/bin/{name}')
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    def refresh(path, script, after=0):
        # Collector protocol: failed reads are empty windows plus an error.
        shell = path.stem
        payload = ({'windows': [{'name': 'session', 'left_pct': 80}]} if answering and shell == 'codex'
                   else {'windows': [], **({'error': collector_error} if collector_error else {})})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload))
    monkeypatch.setattr(usage, '_refresh', refresh)
    monkeypatch.setattr('sys.stdin', io.StringIO('\n'))
    monkeypatch.setattr(setup_channel, '_choose_doors', lambda *_: [])
    assert setup_channel.main(['channel', '--home', str(tmp_path), '--wait', '0']) == 0
    words = capsys.readouterr().out
    reason = collector_error or "couldn't check that it is signed in and has use left"
    assert f"claude: {reason}; if it isn't signed in: run claude, then /login" in words
    assert 'installed, not signed in:' not in words
    assert ':  left' not in words
    assert default_body(home) == ('codex' if answering else 'claude')
    if not answering:
        assert f'codex: {reason}' in words


def test_first_letter_reports_the_real_failed_attempt_tail(tmp_path):
    from types import SimpleNamespace
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.port import fact_from_port
    from brr.loom.runtime.loom import _hand_record, _end_attempt
    from brr.daemon2.facts import Fact
    home = home_at(tmp_path)
    (tmp_path / 'loom/usage').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'loom/usage/claude.json').write_text(json.dumps(
        {'at': time.time(), 'windows': [{'name': 'session', 'left_pct': 0}]}))
    append(home, Fact(kind='body.started', by='loom:aaaa', id='body.started:s-1:1',
                      data={'strand': 's-1', 'gen': 1, 'shell': 'claude', 'pid': 1,
                            'core': 'haiku', 'readme': 'x', 'lstart': ''}))
    inbox = home.thread_dir('inbox')
    inbox.mkdir(parents=True)
    (inbox / 'README.md').write_text('---\nid: inbox\nstatus: open\ntense: plan\n---\n# Inbox\n')
    (tmp_path / 'self/people/ada').mkdir(parents=True)
    (tmp_path / 'self/people/ada/channels.toml').write_text('channels = ["desk:42"]\n')
    set_value(tmp_path, 'connectors', ['desk=fake'])
    said, phases = [], iter(range(4))
    inputs = connector.Inputs(home)
    def advance(_):
        phase = next(phases)
        if phase == 0:
            state = Path(connector.environment(home, 'desk')['BRNRD_STATE'])
            (state / 'in/hello.md').write_text(_front(dict(kind='letter', id='hello',
                                                   to='42', **{'from': '42'}), 'hi'))
            inputs.step()
        elif phase == 1:
            letter, = [f for f in read_facts(home) if f.kind == 'letter']
            append(home, fact_from_port(dict(kind='shown', id='s-1/shown', strand='s-1',
                                             gen='1', ids=letter.data['id']), 's-1', 1))
            # A delivered reply from another strand is not this body's answer.
            _deliver_setup_reply(home, letter.data['id'], strand='s-other')
        elif phase == 2:
            x = SimpleNamespace(home=home, facts=read_facts(home), o=SimpleNamespace(strand='s-1', gen=1),
                                c=SimpleNamespace(why='', failure='exit 1', pid=1, thread='inbox'),
                                values=dict(strand='s-1', gen=1, code=1))
            _hand_record(x, SimpleNamespace(deadline=None), SimpleNamespace(records='body.exited'))
        else:
            port = home.room('s-1') / 'port'
            port.mkdir(parents=True)
            (port / 'body.log').write_text('Not logged in · Please run /login')
            _end_attempt(home, read_facts(home), 's-1', 'inbox', 1, 1, [], 'failed')
    try:
        inputs.step()
        with pytest.raises(TimeoutError, match='exited 1.*Not logged in.*Please run /login') as exc:
            setup_channel.first_letter(home, 'ada', timeout=10, out=said.append,
                                       running=lambda: True, sleep=advance)
    finally:
        inputs.close()
    assert 'run brnrd setup ai and pick the fuel you use' in str(exc.value)
    assert 'fuel claude session 0%' in str(exc.value)
    assert 'run claude, then /login' not in str(exc.value)
    assert not any('answered in that chat' in line for line in said)


def test_setup_defaults_to_installed_service_home(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime import service
    installed = tmp_path / 'installed'
    (installed / 'loom').mkdir(parents=True)
    (installed / 'loom/config.toml').write_text('')
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    monkeypatch.setattr(service, '_installed_home', lambda *a: installed)
    seen = []
    monkeypatch.setattr(setup_channel, '_status', lambda home: seen.append(home.root) or {})
    assert setup_channel.main([]) == 0
    assert seen == [installed.resolve()]
    assert str(installed) in capsys.readouterr().out


def test_relay_binding_accepts_the_verified_browser_chat_alone(tmp_path, monkeypatch):
    home = home_at(tmp_path)
    setup_channel.init_self(tmp_path, person='ada')
    monkeypatch.setattr(setup_channel, '_door', lambda *_: None)
    links = []
    chat = {'platform': 'loom', 'from': 'loom:ada', 'link': 'https://brnrd.dev'}
    assert setup_channel._bind(
        home, 'relay', 'relay', 'ada', tmp_path, {}, [chat],
        timeout=0, out=lambda _: None, qr=False, links=links,
    ) == 'relay:loom:ada'
    assert setup_channel.instances(home)['relay'] == 'relay'
    assert links == [('brnrd.dev', 'https://brnrd.dev')]


def test_a_first_setup_names_the_identity_file_in_plain_words_and_the_edit_it_asks_for_is_read(
        tmp_path, monkeypatch, capsys):
    """F-G of the stranger walk: the third screen said 'now this self's' and 'the next wake says the new thing'."""
    import subprocess
    from brr.loom.runtime.selfrepo import ensure_room
    monkeypatch.setattr(setup_channel, '_choose_body', lambda *a: True)
    monkeypatch.setattr(setup_channel, 'offers', lambda *a: [])
    monkeypatch.setattr(setup_channel, '_choose_doors', lambda *a: ['web'])
    assert setup_channel.main(['--home', str(tmp_path), '--person', 'ada', '--wait', '0']) == 0
    identity = tmp_path.resolve() / 'self' / 'core' / 'identity.md'
    lines = [line for line in capsys.readouterr().out.splitlines() if 'identity.md' in line]
    assert len(lines) == 1 and str(identity) in lines[0], lines
    for word in ('wake', "self's", 'loom'):
        assert word not in lines[0].replace(str(tmp_path.resolve()), ''), lines[0]
    # The line says: edit, commit there, and brnrd reads it when it next starts work. Do exactly that.
    identity.write_text('# a resident of my own\n')
    subprocess.run(['git', '-C', str(identity.parents[1]), '-c', 'user.name=t', '-c', 'user.email=t@t',
                    'commit', '-qam', 'mine'], check=True)
    room, _ = ensure_room(tmp_path, 'first')
    assert (room / 'core' / 'identity.md').read_text() == '# a resident of my own\n'


def _tty(text=''):
    """A stdin that looks like a terminal to setup's prompts."""
    import io

    class Tty(io.StringIO):
        def isatty(self):
            return True

    return Tty(text)


def _no_harness(monkeypatch):
    """Every harness missing: nothing on PATH, no OpenCode, agy or Copilot install, no fuel."""
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: None)
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.agy_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.copilot_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: None)


def _agy_stub(tmp_path, signed=False):
    """A fake agy CLI: --version says 1.5.32; login touches the signed-in marker; login --status reads it."""
    exe = tmp_path / 'agy'
    marker = tmp_path / 'agy-signed-in'
    if signed:
        marker.write_text('')
    exe.write_text(f"""#!/bin/sh
case "$1" in
  --version) echo 1.5.32 ;;
  login)
    if [ "$2" = "--status" ]; then [ -f "{marker}" ] || exit 1; exit 0; fi
    touch "{marker}" ;;
esac
""")
    exe.chmod(0o755)
    return exe


def _opencode_stub(tmp_path, version='2.5.1'):
    stub = tmp_path / 'opencode'
    stub.write_text(f'#!/bin/sh\necho {version}\n')
    stub.chmod(0o755)
    return stub


def _unmetered_agy_gauge(tmp_path, monkeypatch):
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [])
    (tmp_path / 'loom/usage').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'loom/usage/agy.json').write_text(json.dumps(
        {'at': time.time(), 'windows': [], 'state': 'unmetered'}))


def _unmetered_copilot_gauge(tmp_path, monkeypatch):
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [])
    (tmp_path / 'loom/usage').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'loom/usage/copilot.json').write_text(json.dumps(
        {'at': time.time(), 'windows': [], 'state': 'unmetered'}))


def _copilot_stub(tmp_path):
    """A fake copilot CLI: --version prints the real first line."""
    exe = tmp_path / 'copilot'
    exe.write_text('#!/bin/sh\necho "GitHub Copilot CLI 1.0.127."\n')
    exe.chmod(0o755)
    return exe


def test_screen_a_enter_installs_antigravity_signs_in_and_goes_on(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Screen A default: install agy, run its Google sign-in, check it again, put agy first."""
    from brr.loom.runtime.adapters import body_order, default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _agy_stub(tmp_path)
    ran = []

    def installer(command=setup_channel.AGY_INSTALL, timeout=300):
        ran.append(command)
        monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(exe))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    _unmetered_agy_gauge(tmp_path, monkeypatch)
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert 'No AI is installed on this computer yet. brnrd can start free on Google Antigravity:' in out
    assert '1. Install Antigravity and sign in with Google to start free   (default)' in out
    assert '2. Install OpenCode and start free (no account, no card)' in out
    assert '3. I have GitHub Copilot: install its CLI and sign in with GitHub' in out
    assert 'Copilot works on any plan; Copilot Free has a small monthly allowance GitHub does not publish.' in out
    assert '4. I have Claude, ChatGPT or another AI to connect' in out
    assert '5. Skip AI for now' in out
    assert ran == [setup_channel.AGY_INSTALL]
    assert ('agy is not installed yet. Installing it now '
            '(antigravity.google/docs/getting-started, read 2026-12-17):') in out
    assert setup_channel.AGY_INSTALL in out
    assert '✓ Antigravity 1.5.32 installed' in out
    assert 'Sign in with your Google account: a browser tab opens; finish there and come back.' in out
    assert '✓ Antigravity is signed in with Google' in out
    assert '✓ Antigravity: unmetered (free with a Google account: a weekly limit)' in out
    assert '✓ brnrd will think with Antigravity' in out
    assert default_body(home) == 'agy'
    assert body_order(home) == ['agy', 'claude', 'codex', 'grok', 'vibe', 'copilot', 'opencode']


def test_screen_a_option_two_installs_opencode_free_and_goes_on(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Screen A choice 2: the OpenCode free start (no account, no card) still works."""
    from brr.loom.runtime.adapters import body_order, default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    stub = _opencode_stub(tmp_path)
    ran = []

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        ran.append(command)
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert ran == [setup_channel.OPENCODE_INSTALL]
    assert '--version 2.5.1' in ran[0]
    assert 'opencode is not installed yet. Installing it now (opencode.ai/docs, read 2026-12-17):' in out
    assert setup_channel.OPENCODE_INSTALL in out
    assert '✓ OpenCode 2.5.1 installed' in out
    assert "✓ brnrd will think with OpenCode's free models (no account, no card)" in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'
    assert body_order(home) == ['opencode', 'claude', 'codex', 'grok', 'vibe', 'agy', 'copilot']


def test_screen_a_agy_install_failure_offers_and_takes_the_opencode_fallback(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """When Antigravity will not install, Screen A comes back and choice 2 starts OpenCode free."""
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    stub = _opencode_stub(tmp_path)
    ran = []

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        ran.append(command)
        if command == setup_channel.AGY_INSTALL:
            return subprocess.CompletedProcess(command, 1, '', 'network down')
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('1\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert ran == [setup_channel.AGY_INSTALL, setup_channel.OPENCODE_INSTALL]
    assert '✗ Antigravity could not be installed (network down).' in out
    assert "Pick 2 to start on OpenCode's free models instead, or 5 to skip." in out
    assert '✓ OpenCode 2.5.1 installed' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_agy_sign_in_failure_offers_and_takes_the_opencode_fallback(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """When Google sign-in does not finish, Screen A comes back and choice 2 starts OpenCode free."""
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _agy_stub(tmp_path)  # --status always exits 1: never signed in
    stub = _opencode_stub(tmp_path)
    logins = []

    def login(exe, *, no_browser=False):
        logins.append(no_browser)

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        if command == setup_channel.AGY_INSTALL:
            monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(exe))
            return subprocess.CompletedProcess(command, 0, '', '')
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_agy_login', login)
    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('1\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert logins == [False, True]
    assert 'If no browser opened, sign in with a link instead: one is printed here, open it' in out
    assert "✗ Antigravity is not signed in yet. Pick 2 to start on OpenCode's free models instead" in out
    assert "Pick 2 to start on OpenCode's free models instead, or 5 to skip." in out
    assert '✓ OpenCode 2.5.1 installed' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_agy_unreadable_sign_in_state_says_could_not_check_and_falls_back(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """When agy login --status cannot be read (None), Screen A says it could not check and offers OpenCode free."""
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _agy_stub(tmp_path)
    stub = _opencode_stub(tmp_path)
    logins = []

    def login(exe, *, no_browser=False):
        logins.append(no_browser)

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        if command == setup_channel.AGY_INSTALL:
            monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(exe))
            return subprocess.CompletedProcess(command, 0, '', '')
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr('brr.agy_body.signed_in', lambda exe: None)
    monkeypatch.setattr(setup_channel, '_run_agy_login', login)
    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('1\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert logins == [False, True]
    assert '✗ Could not check whether Antigravity is signed in' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_choice_three_installs_copilot_signs_in_and_goes_on(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Screen A choice 3: install Copilot CLI, run its GitHub sign-in, check it again, put copilot first."""
    from brr.loom.runtime.adapters import body_order, default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _copilot_stub(tmp_path)
    ran, logins, states = [], [], [False, True]

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        ran.append(command)
        monkeypatch.setattr('brr.copilot_body.find_binary', lambda: str(exe))
        return subprocess.CompletedProcess(command, 0, '', '')

    def login(path):
        logins.append(path)

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr(setup_channel, '_run_copilot_login', login)
    monkeypatch.setattr('brr.copilot_body.signed_in', lambda: states.pop(0))
    _unmetered_copilot_gauge(tmp_path, monkeypatch)
    monkeypatch.setattr('sys.stdin', _tty('3\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert ran == [setup_channel.COPILOT_INSTALL]
    assert ('copilot is not installed yet. Installing it now '
            '(github.com/github/copilot-cli, read 2026-12-17):') in out
    assert setup_channel.COPILOT_INSTALL in out
    assert '✓ GitHub Copilot 1.0.127 installed' in out
    assert logins == [str(exe)]
    assert '✓ GitHub Copilot is signed in' in out
    assert '✓ GitHub Copilot: unmetered (Copilot Free has a small monthly allowance GitHub does not publish)' in out
    assert '✓ brnrd will think with GitHub Copilot' in out
    assert default_body(home) == 'copilot'
    assert body_order(home) == ['copilot', 'claude', 'codex', 'grok', 'vibe', 'agy', 'opencode']


def test_screen_a_copilot_install_failure_falls_back_to_opencode(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    stub = _opencode_stub(tmp_path)
    ran = []

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        ran.append(command)
        if command == setup_channel.COPILOT_INSTALL:
            return subprocess.CompletedProcess(command, 1, '', 'network down')
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('3\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert ran == [setup_channel.COPILOT_INSTALL, setup_channel.OPENCODE_INSTALL]
    assert '✗ GitHub Copilot could not be installed (network down).' in out
    assert "Pick 2 to start on OpenCode's free models instead, or 5 to skip." in out
    assert '✓ OpenCode 2.5.1 installed' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_copilot_sign_in_failure_falls_back_to_opencode(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _copilot_stub(tmp_path)
    stub = _opencode_stub(tmp_path)
    logins = []

    def login(path):
        logins.append(path)

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        if command == setup_channel.COPILOT_INSTALL:
            monkeypatch.setattr('brr.copilot_body.find_binary', lambda: str(exe))
        else:
            monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr('brr.copilot_body.signed_in', lambda: False)
    monkeypatch.setattr(setup_channel, '_run_copilot_login', login)
    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('3\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert logins == [str(exe)]
    assert ("✗ GitHub Copilot is not signed in yet. Pick 2 to start on OpenCode's free models "
            "instead, or run `copilot login` and then `brnrd setup ai`.") in out
    assert "Pick 2 to start on OpenCode's free models instead, or 5 to skip." in out
    assert '✓ OpenCode 2.5.1 installed' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_copilot_unreadable_sign_in_state_says_could_not_check(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _copilot_stub(tmp_path)
    stub = _opencode_stub(tmp_path)
    logins = []

    def login(path):
        logins.append(path)

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        if command == setup_channel.COPILOT_INSTALL:
            monkeypatch.setattr('brr.copilot_body.find_binary', lambda: str(exe))
        else:
            monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr('brr.copilot_body.signed_in', lambda: None)
    monkeypatch.setattr(setup_channel, '_run_copilot_login', login)
    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('3\n2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert logins == [str(exe)]
    assert '✗ Could not check whether GitHub Copilot is signed in' in out
    assert default_body(home) == 'opencode/opencode/deepseek-v4.1-flash-free'


def test_screen_a_refuses_an_opencode_series_other_than_2_5(tmp_path, monkeypatch, capsys, no_harness_on_path):
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    stub = _opencode_stub(tmp_path, '2.6.0')

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('2\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert 'OpenCode could not be installed' in out
    assert 'OpenCode 2.5.x is needed (verified on 2.5.1); found 2.6.0' in out
    assert 'run the command above by hand, or pick 4 to use an AI you have.' in out


def test_opencode_install_line_pins_the_verified_version():
    """The install line pins the verified 2.5.1: upstream's plain line now installs 2.6.x, which setup refuses."""
    from brr import opencode_body
    assert opencode_body.PINNED in setup_channel.OPENCODE_INSTALL
    assert setup_channel.OPENCODE_INSTALL.endswith(f'bash -s -- --version {opencode_body.PINNED}')
    assert setup_channel.OPENCODE_INSTALL.startswith('curl -fsSL https://opencode.ai/v2/install | ')


def test_screen_a_refuses_opencode_2_6_1(tmp_path, monkeypatch, capsys, no_harness_on_path):
    """An installer that still lands 2.6.1 is refused with the version it found."""
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    stub = _opencode_stub(tmp_path, '2.6.1')
    seen = []

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        seen.append(command)
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('2\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert seen == [setup_channel.OPENCODE_INSTALL]
    assert 'OpenCode 2.5.x is needed (verified on 2.5.1); found 2.6.1' in out


def test_one_found_but_unusable_harness_gives_screen_a_not_the_doors(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """An installed agy that is not signed in is never ticked as the AI; Screen A comes back."""
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _agy_stub(tmp_path)  # installed, never signed in, no usage file
    monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(exe))
    monkeypatch.setattr('sys.stdin', _tty('5\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert "1. agy: couldn't check that it is signed in and has use left" in out
    assert '✓' not in out
    assert 'No AI here is signed in with use left yet. brnrd can start free on Google Antigravity:' in out
    assert '2. Install OpenCode and start free (no account, no card)' in out
    assert '4. I have Claude, ChatGPT or another AI to connect' in out
    assert '5. Skip AI for now' in out
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_a_slow_fuel_read_keeps_claude_listed_and_ticked(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Claude's usage probe can outlast FUEL_TIMEOUT on first setup: SLOW is the benefit of the doubt, not
    'not signed in', so claude is listed and ticked and Screen A is not shown."""
    from brr.loom.runtime.adapters import default_body, parse_body
    home = home_at(tmp_path)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr(setup_channel, '_read_fuel',
                        lambda root, shells, read, timeout=setup_channel.FUEL_TIMEOUT:
                        {shell: setup_channel.SLOW for shell in shells})
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert "1. claude: found, couldn't check that it is signed in and has use left" in out
    assert 'No AI here is signed in with use left yet' not in out
    assert '1. Install Antigravity and sign in with Google to start free   (default)' not in out
    assert '✓ claude' in out
    assert parse_body(default_body(home))[0] == 'claude'


def test_screen_a_comes_back_when_no_harness_is_usable(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Every found harness unusable: Screen A replaces the order menu, no tick is printed."""
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(_agy_stub(tmp_path)))
    monkeypatch.setattr('brr.copilot_body.find_binary', lambda: str(_copilot_stub(tmp_path)))
    monkeypatch.setattr('sys.stdin', _tty('5\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert "1. agy: couldn't check that it is signed in and has use left" in out
    assert "2. copilot: couldn't check that it is signed in and has use left" in out
    assert '✓' not in out
    assert '5. Skip AI for now' in out
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_ctrl_c_at_agy_sign_in_prints_pick_2_hint_and_returns_to_screen_a(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Ctrl-C during the Google sign-in is a failed start: Screen A loops, the hint prints, nothing is written."""
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    exe = _agy_stub(tmp_path)

    def installer(command=setup_channel.AGY_INSTALL, timeout=300):
        monkeypatch.setattr('brr.agy_body.find_binary', lambda: str(exe))
        return subprocess.CompletedProcess(command, 0, '', '')

    def login(exe, *, no_browser=False):
        raise KeyboardInterrupt

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr(setup_channel, '_run_agy_login', login)
    monkeypatch.setattr('sys.stdin', _tty('1\n5\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert '✓ Antigravity 1.5.32 installed' in out
    assert '✗ Antigravity sign-in was cancelled.' in out
    assert "Pick 2 to start on OpenCode's free models instead, or 5 to skip." in out
    assert out.count('1. Install Antigravity and sign in with Google to start free   (default)') == 2
    assert 'Traceback' not in out
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_ctrl_c_during_opencode_install_returns_without_traceback(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        raise KeyboardInterrupt

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('2\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert '✗ OpenCode install was cancelled.' in out
    assert 'Traceback' not in out
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_an_ai_out_of_quota_is_usable_ticked_with_refill_time_and_free_start_beside(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Signed in at 0% is usable, not unusable: ticked, body choice written, refill time shown when
    known, and the free start offered beside it; Enter keeps the ticked AI (not Skip)."""
    from datetime import datetime, timezone
    from brr.loom.runtime.adapters import default_body, parse_body
    from brr.loom.runtime.clock import person_time
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', lambda: [('claude', '')])
    reset = datetime(2026, 12, 18, 1, 32, tzinfo=timezone.utc)
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [
        {'name': 'session', 'left_pct': 0, 'resets_at': reset.isoformat()},
        {'name': 'week', 'left_pct': 50, 'resets_at': None}])
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    choice = setup_channel._choose_body(home)
    assert choice
    out = capsys.readouterr().out
    when = person_time(reset, '%a %H:%M')
    assert f'1. claude: session 0% · week 50% left (low: it waits until this refills, {when})' in out
    assert '✓ claude' in out
    assert parse_body(default_body(home))[0] == 'claude'
    assert f'claude is out of quota right now (it waits until {when}).' in out
    assert '5. Keep claude and wait for it to refill   (default)' in out
    assert '2. Install OpenCode and start free (no account, no card)' in out
    assert 'No AI here is signed in with use left yet' not in out


def test_an_ai_with_use_left_goes_first_over_one_at_the_floor(tmp_path, monkeypatch, capsys):
    """claude at 0% and codex at 80%: codex goes first as the default, claude stays on the list."""
    from brr.loom.runtime.adapters import body_order, default_body, parse_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: f'/bin/{name}' if name in ('claude', 'codex') else None)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', lambda: [('claude', ''), ('codex', '')])
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: (
        [{'name': 'session', 'left_pct': 0}] if shell == 'claude' else [{'name': 'session', 'left_pct': 80}]))
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert '1. codex: session 80% left' in out
    assert '2. claude: session 0% left (low: it waits until this refills)' in out
    assert parse_body(default_body(home))[0] == 'codex'
    assert body_order(home)[0] == 'codex'


def test_beside_free_start_can_choose_opencode_free_over_the_ticked_ai(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """From the Screen A offer beside an out-of-quota AI, choosing 2 installs and picks OpenCode free."""
    from brr.loom.runtime.adapters import default_body, parse_body
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', lambda: [('claude', '')])
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [{'name': 'session', 'left_pct': 0}])
    stub = _opencode_stub(tmp_path)
    ran = []

    def installer(command=setup_channel.OPENCODE_INSTALL, timeout=300):
        ran.append(command)
        monkeypatch.setattr('brr.opencode_body.find_binary', lambda: str(stub))
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(setup_channel, '_run_installer', installer)
    monkeypatch.setattr('sys.stdin', _tty('2\n'))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert ran == [setup_channel.OPENCODE_INSTALL]
    assert '✓ OpenCode 2.5.1 installed' in out
    assert parse_body(default_body(home))[0] == 'opencode'


def test_main_ticks_an_ai_at_zero_percent_and_starts_the_loom(
        tmp_path, monkeypatch, capsys, fake_service, no_harness_on_path):
    """The only AI is signed in at 0%: setup ticks it, writes the body choice, offers the free
    start beside it (Enter keeps it), and starts the loom so a refill is seen."""
    from brr.loom.runtime import service
    home_at(tmp_path)
    hello = []
    monkeypatch.setattr(setup_channel, 'first_letter', lambda *a, **kw: hello.append(kw['timeout']))
    monkeypatch.setattr(service, '_defaults', lambda: [('claude', '')])
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr(service, '_windows', lambda home, shell: [
        {'name': 'session', 'left_pct': 0, 'resets_at': '2026-12-18T01:32:00+00:00'}])
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    assert setup_channel.main(['--home', str(tmp_path), '--kind', 'web', '--person', 'ada', '--wait', '0']) == 0
    out = capsys.readouterr().out
    assert '1. claude: session 0% left (low: it waits until this refills,' in out
    assert '✓ claude' in out
    assert 'Keep claude and wait for it to refill' in out
    assert service._body_choice(tmp_path) == 'claude'
    assert fake_service == [['install', '--home', str(tmp_path)]]
    assert 'It answers once an AI is signed in' not in out


def test_screen_a_skip_changes_nothing(tmp_path, monkeypatch, capsys, no_harness_on_path):
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    ran = []
    monkeypatch.setattr(setup_channel, '_run_installer', lambda *a, **k: ran.append(a))
    monkeypatch.setattr('sys.stdin', _tty('5\n'))
    assert not setup_channel._choose_body(home)
    assert ran == []
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_screen_b_lists_paid_fuel_with_url_and_read_date_and_enter_keeps(tmp_path, monkeypatch, capsys):
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('sys.stdin', _tty('\n'))
    setup_channel._fuel_step(home)
    out = capsys.readouterr().out
    assert '→ Fuel: what keeps brnrd thinking' in out
    assert 'Now: OpenCode free models — $0, no account, no card, a daily request limit.' in out
    assert 'Paid fuel is optional and can be added any time.' in out
    for row in setup_channel.FUEL_ROWS:
        assert row.url and row.read_date == setup_channel.FUEL_READ_DATE
        assert row.url in out and row.price_line in out and row.connect in out
    assert "Prices read 2026-12-16 from the providers' own pages; they change." in out
    assert not (home.root / 'loom' / 'preferences.toml').exists()


def test_screen_a_choice_four_opens_the_fuel_list_and_returns_without_a_harness(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    home = home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr('sys.stdin', _tty('4\n\n'))
    assert not setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert 'claude: not installed' in out
    assert '→ Fuel: what keeps brnrd thinking' in out


def test_screen_b_claude_sign_in_moves_claude_to_the_head_and_keeps_opencode(
        tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.adapters import body_order, default_body
    home = home_at(tmp_path)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: None)
    monkeypatch.setattr('brr.loom.runtime.service._windows',
                        lambda home, shell: [{'name': 'session', 'left_pct': 95}, {'name': 'week', 'left_pct': 90}])
    monkeypatch.setattr('sys.stdin', _tty('1\n\n'))
    setup_channel._fuel_step(home)
    out = capsys.readouterr().out
    assert '✓ Claude (Pro · Max · Ultra): session 95% · week 90% left' in out
    assert default_body(home) == 'claude'
    order = body_order(home)
    assert order[0] == 'claude' and order.count('opencode') == 1 and 'opencode' in order


def test_screen_b_opencode_go_paste_writes_a_private_key_and_providers_toml(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.adapters import body_order, default_body
    from brr.loom.runtime.providers import configured
    home = home_at(tmp_path)
    monkeypatch.setenv('HOME', str(tmp_path / 'person'))
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: '/bin/opencode')
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [
        {'name': 'session', 'left_pct': 95}, {'name': 'week', 'left_pct': 90}, {'name': 'month', 'left_pct': 95}])
    monkeypatch.setattr(setup_channel, '_paste_key', lambda prompt: 'sk-go-secret')
    monkeypatch.setattr('sys.stdin', _tty('3\n'))
    setup_channel._fuel_step(home)
    out = capsys.readouterr().out
    key = tmp_path / 'person/.config/brnrd/opencode-go-key'
    assert key.read_text() == 'sk-go-secret\n'
    assert key.stat().st_mode & 0o777 == 0o600
    providers_text = (home.root / 'loom' / 'providers.toml').read_text()
    assert 'opencode-go.key = "file: ~/.config/brnrd/opencode-go-key"' in providers_text
    assert configured(home, 'opencode-go')
    assert 'sk-go-secret' not in out
    assert '✓ OpenCode Go: session 95% · week 90% · month 95% left' in out
    assert default_body(home) == 'opencode/opencode-go/deepseek-v4.1-flash'
    order = body_order(home)
    assert order[0] == 'opencode' and order.count('opencode') == 1


def test_screen_b_anthropic_key_paste_saves_the_default_key_file(tmp_path, monkeypatch, capsys):
    home = home_at(tmp_path)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: '/bin/claude' if name == 'claude' else None)
    monkeypatch.setattr(setup_channel, '_paste_key', lambda prompt: 'sk-ant-secret')
    monkeypatch.setattr('sys.stdin', _tty('4\n'))
    setup_channel._fuel_step(home)
    out = capsys.readouterr().out
    path = tmp_path / 'xdg/brnrd/anthropic-api-key-default'
    assert path.read_text() == 'sk-ant-secret\n' and path.stat().st_mode & 0o777 == 0o600
    assert ('✓ Anthropic API key saved (no balance endpoint; brnrd prices its own requests, '
            'floor $5, cap $10/day)') in out
    assert 'sk-ant-secret' not in out


def test_opencode_free_shows_unmetered_not_an_error(tmp_path, monkeypatch, capsys, no_harness_on_path):
    from brr.loom.runtime.adapters import default_body
    home = home_at(tmp_path)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr(setup_channel.shutil, 'which', lambda name: None)
    monkeypatch.setattr('brr.opencode_body.find_binary', lambda: '/bin/opencode')
    monkeypatch.setattr('brr.loom.runtime.service._windows', lambda home, shell: [])
    (tmp_path / 'loom/usage').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'loom/usage/opencode.json').write_text(json.dumps(
        {'at': time.time(), 'windows': [], 'state': 'unmetered', 'credits': {'available': None}}))
    assert setup_channel._choose_body(home)
    out = capsys.readouterr().out
    assert '1. opencode: unmetered (free models: no account, a daily request limit)' in out
    assert default_body(home) == 'opencode'


def test_setup_says_on_credits_when_a_dry_plan_is_covered(tmp_path, monkeypatch, capsys):
    home = home_at(tmp_path)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    key = tmp_path / 'xdg/brnrd/anthropic-api-key-default'
    key.parent.mkdir(parents=True)
    key.write_text('sk-ant-secret\n')
    (tmp_path / 'loom/usage').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'loom/usage/claude.json').write_text(json.dumps({
        'at': time.time(), 'windows': [{'name': 'session', 'left_pct': 1}],
        'credits': {'available': True, 'balance': 100.0}}))
    monkeypatch.setattr('brr.loom.runtime.service._windows',
                        lambda home, shell: [{'name': 'session', 'left_pct': 1}])
    assert setup_channel._check_fuel(home, 'claude', label='Claude', prefer=False) is True
    assert '✓ Claude: session 1% left (on credits)' in capsys.readouterr().out


def test_screen_b_row_one_without_claude_prints_the_install_line_before_the_sign_in_line(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """A Mac with no claude CLI gets Claude Code's install line before the sign-in step."""
    home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    monkeypatch.setattr('sys.stdin', _tty('4\n1\n\n'))
    assert setup_channel.main(['ai', '--home', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    install = 'curl -fsSL https://claude.ai/install.sh | bash'
    sign_in = 'sign in: run `claude`, then /login; come back and press Enter.'
    assert install in out and sign_in in out
    assert out.index(install) < out.index(sign_in)
    assert 'read 2026-12-17' in out


def test_main_shows_screen_b_once_after_option_four_checks_a_harness(
        tmp_path, monkeypatch, capsys, no_harness_on_path):
    """Screen A option 4 shows the fuel list once; main does not show it a second time."""
    home_at(tmp_path)
    _no_harness(monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.service._defaults', no_harness_on_path)
    state = {'installed': False}
    monkeypatch.setattr(setup_channel.shutil, 'which',
                        lambda name: '/bin/claude' if state['installed'] and name == 'claude' else None)

    def windows(root, shell):
        if shell == 'claude':
            state['installed'] = True
            return [{'name': 'session', 'left_pct': 95}, {'name': 'week', 'left_pct': 90}]
        return None

    monkeypatch.setattr('brr.loom.runtime.service._windows', windows)
    monkeypatch.setattr('sys.stdin', _tty('4\n1\n\n'))
    assert setup_channel.main(['ai', '--home', str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.count('→ Fuel: what keeps brnrd thinking') == 1
    assert '✓ Claude (Pro · Max · Ultra): session 95% · week 90% left' in out
