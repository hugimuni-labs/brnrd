"""Drive the actual connector executables against a local fake Bot API."""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from brr.channels.telegram import utf16_len
from brr.loom.runtime import connector
from brr.loom.runtime.adapters import resolve
from brr.loom.runtime.home import Home
from brr.loom.runtime.port import _front, parse_frontmatter


@pytest.fixture
def bot(tmp_path, monkeypatch):
    class Bot:
        updates = []
        sent = []
        commands = []
        offsets = []
        failure = None
        downloads = 0
        refuse = set()
    bot = Bot()

    class API(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, value, status=200):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(value).encode())

        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            multipart = self.headers['Content-Type'].startswith('multipart/form-data')
            data = dict(multipart=raw) if multipart else json.loads(raw)
            method = self.path.rsplit('/', 1)[-1]
            if method == 'getUpdates':
                bot.offsets.append(data['offset'])
                updates = [u for u in bot.updates if u['update_id'] >= data['offset']]
                if not updates:
                    time.sleep(.01)
                self.reply(dict(ok=True, result=updates))
            elif method == 'getMe' and bot.failure == 'getMe':
                self.reply(dict(ok=False, error_code=401), 401)
            elif method == 'getMe':
                self.reply(dict(ok=True, result=dict(id=1, is_bot=True, username='ada_bot')))
            elif method == 'getFile':
                self.reply(dict(ok=True, result=dict(file_path='photo.jpg')))
            elif method == 'setMyCommands':
                # A command menu is not a message: Telegram answers True and
                # assigns no message_id, so it must not shift bot.sent numbering.
                bot.commands.append(data)
                self.reply(dict(ok=True, result=True))
            elif method in bot.refuse:
                self.reply(dict(ok=False, error_code=400, description='PHOTO_INVALID_DIMENSIONS'), 400)
            else:
                if bot.failure is not None and len(bot.sent) >= bot.failure:
                    self.reply(dict(ok=False, error_code=403), 403)
                else:
                    bot.sent.append((method, data))
                    self.reply(dict(ok=True, result=dict(message_id=100 + len(bot.sent))))

        def do_GET(self):
            bot.downloads += 1
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'PHOTO')

    server = ThreadingHTTPServer(('127.0.0.1', 0), API)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv('BRNRD_TELEGRAM_API', f'http://127.0.0.1:{server.server_port}')
    home = Home(tmp_path, 'aaaa')
    (tmp_path / 'loom').mkdir()
    (tmp_path / 'loom/config.toml').write_text('connectors = ["home-tg=telegram"]')
    bot.home = home
    bot.env = connector.environment(home, 'home-tg')
    bot.state = Path(bot.env['BRNRD_STATE'])
    (bot.state / 'token').write_text('test-token')
    bot.folder = resolve(home, 'telegram', 'connectors')
    yield bot
    server.shutdown()
    server.server_close()
    thread.join(timeout=30)


def message(ident=7, **extra):
    return dict(update_id=ident, message=dict(message_id=ident, chat=dict(id=42, type='private'),
                **{'from': dict(id=42, first_name='not-an-identity')}, text='hello', **extra))


def wait_for(predicate):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.01)
    pytest.fail('connector did not reach expected state')


def run_out(bot, tmp_path, body='hello', **fields):
    path = tmp_path / 'out.md'
    path.write_text(_front(dict(kind='letter', id='draft', to='42', **fields), body))
    return subprocess.run([str(bot.folder / 'out'), str(path)], env=bot.env,
                          capture_output=True, text=True, timeout=30)


def test_in_photo_reply_authenticated_sender_and_persistent_cursor(bot, tmp_path):
    bot.updates = [message(photo=[dict(file_id='p')], reply_to_message=dict(message_id=101))]
    drop = tmp_path / 'drop'
    child = subprocess.Popen([str(bot.folder / 'in'), str(drop)], env=bot.env)
    try:
        path = drop / '42:7.md'
        wait_for(path.exists)
        fm = parse_frontmatter(path.read_text())
        assert fm['from'] == '42'
        assert fm['to'] == '42'
        assert fm['id'] == '42:7' and fm['re'] == '42:101'
        assert (drop / '42:7.d/0.jpg').read_bytes() == b'PHOTO'
        wait_for(lambda: (bot.state / 'cursor').exists())
        assert (bot.state / 'cursor').read_text() == '8'
    finally:
        child.terminate()
        child.wait(timeout=30)
    path.unlink()
    bot.offsets.clear()
    child = subprocess.Popen([str(bot.folder / 'in'), str(drop)], env=bot.env)
    try:
        wait_for(lambda: bot.offsets)
        assert bot.offsets[0] == 8
        assert not path.exists()
    finally:
        child.terminate()
        child.wait(timeout=30)


def test_out_splits_utf16_fences_without_truncation_and_returns_ids(bot, tmp_path):
    result = run_out(bot, tmp_path, '```python\n' + '🙂\n' * 5000 + '```', re='42:7')
    assert result.returncode == 0, result.stderr
    ids = json.loads(result.stdout)['ids']
    assert len(ids) == len(bot.sent) > 2
    assert ids[0] == '42:101'
    assert all(utf16_len(data['text']) <= 4000 for _, data in bot.sent)
    assert all(data['reply_parameters'] == dict(message_id=7) for _, data in bot.sent)
    assert sum(data['text'].count('🙂') for _, data in bot.sent) == 5000


def test_refused_before_send_and_partial_send_are_distinct(bot, tmp_path):
    bot.failure = 0
    assert run_out(bot, tmp_path).returncode == 3
    assert bot.sent == []
    bot.failure = 1
    assert run_out(bot, tmp_path, 'a' * 5000).returncode == 1
    assert len(bot.sent) == 1


def test_edit_and_wrong_chat_reply_validation(bot, tmp_path):
    assert run_out(bot, tmp_path, edit='42:101').returncode == 0
    assert bot.sent == [('editMessageText', dict(chat_id='42', text='hello', message_id=101))]
    assert run_out(bot, tmp_path, re='43:7').returncode == 3
    assert run_out(bot, tmp_path, re='43:board-x').returncode == 3
    assert run_out(bot, tmp_path, edit='42:board-x').returncode == 3
    assert run_out(bot, tmp_path, 'x' * 5000, edit='42:101').returncode == 3
    assert len(bot.sent) == 1


def test_reply_to_a_letter_telegram_never_sent_goes_out_unquoted(bot, tmp_path):
    result = run_out(bot, tmp_path, re='42:board-teky2up5r4')
    assert result.returncode == 0, result.stderr
    assert bot.sent == [('sendMessage', dict(chat_id='42', text='hello'))]


def test_command_secret_resolved_at_each_use(bot, tmp_path):
    (bot.state / 'token').write_text('command: printf test-token')
    assert run_out(bot, tmp_path).returncode == 0
    assert bot.sent


def run_setup(bot, monkeypatch, *visible):
    import runpy
    answers = iter(visible)

    def visible_input(_prompt):
        for answer in answers:
            return answer
        raise EOFError
    monkeypatch.setenv('BRNRD_STATE', str(bot.state))
    monkeypatch.setattr('builtins.input', visible_input)
    runpy.run_path(str(bot.folder / 'setup'), run_name='__main__')


def test_telegram_setup_stores_only_private_instance_secret(bot, monkeypatch):
    run_setup(bot, monkeypatch, 'command: printf test-token')
    assert (bot.state / 'token').stat().st_mode & 0o777 == 0o600
    assert (bot.state / 'token').read_text().strip() == 'command: printf test-token'


def test_telegram_setup_names_the_bot_the_token_belongs_to(bot, monkeypatch, capsys):
    run_setup(bot, monkeypatch, '123:ABC-def_9')
    assert 'This is @ada_bot' in capsys.readouterr().out
    assert (bot.state / 'token').read_text() == '123:ABC-def_9\n'


def test_telegram_setup_asks_again_when_telegram_refuses_the_token(bot, monkeypatch, capsys):
    before = (bot.state / 'token').read_text()
    bot.failure = 'getMe'
    with pytest.raises(SystemExit, match='No token after 3 tries'):
        run_setup(bot, monkeypatch, '1:bad', '2:bad', '3:bad')
    assert capsys.readouterr().err.count('Telegram does not know this token') == 3
    assert (bot.state / 'token').read_text() == before


def test_telegram_setup_reprompts_after_an_empty_paste(bot, monkeypatch, capsys):
    run_setup(bot, monkeypatch, '', '123:ABC-def_9')
    assert capsys.readouterr().err.count('Received 0 characters.') == 1
    assert (bot.state / 'token').read_text() == '123:ABC-def_9\n'


def test_telegram_setup_refuses_a_value_that_is_not_a_token(bot, monkeypatch, capsys, tmp_path):
    (tmp_path / 'tg').write_text('123:ABC\n')
    run_setup(bot, monkeypatch, 'ABC-def', f'file: {tmp_path}/missing', f'file: {tmp_path}/tg')
    err = capsys.readouterr().err
    assert 'Received 7 characters, which is not a BotFather token' in err
    assert 'missing' in err
    assert (bot.state / 'token').read_text() == f'file: {tmp_path}/tg\n'


def test_telegram_setup_gives_up_after_three_tries_and_keeps_the_old_token(bot, monkeypatch, capsys):
    before = (bot.state / 'token').read_text()
    with pytest.raises(SystemExit, match='No token after 3 tries'):
        run_setup(bot, monkeypatch, '', '', ' ')
    assert capsys.readouterr().err.count('Received 0 characters.') == 3
    assert (bot.state / 'token').read_text() == before


def test_telegram_setup_stops_when_input_closes(bot, monkeypatch):
    before = (bot.state / 'token').read_text()
    with pytest.raises(SystemExit, match='input closed'):
        run_setup(bot, monkeypatch)
    assert (bot.state / 'token').read_text() == before


def test_photo_answer_and_reply_bind_same_thread_through_named_instance(bot):
    from brr.daemon2.leases import LocalLeaseAuthority
    from brr.loom.runtime import speak
    from brr.loom.runtime.ledger import read_facts
    from test_loom_relay import speak as drafted

    home = bot.home
    for thread in ('brnrd', 'first'):
        directory = home.thread_dir(thread)
        directory.mkdir(parents=True)
        (directory / 'README.md').write_text(
            f'---\nid: {thread}\nstatus: open\ntense: plan\n---\n# {thread}\n')
    person = home.root / 'self/people/ada'
    person.mkdir(parents=True)
    (person / 'channels.toml').write_text('channels = ["home-tg:42"]\n')
    bot.updates = [message(photo=[dict(file_id='p')])]
    inputs = connector.Inputs(home)
    def received(ident):
        inputs.step()
        return next((f for f in read_facts(home) if f.id == ident), None)
    try:
        first = wait_for(lambda: received('letter:home-tg:42:7'))
        assert first.data['from'] == 'person:ada' and not first.data['label']['taint']
        key = drafted(home, 's-a', 'first', chat='home-tg/42', receipt=False)
        lease = LocalLeaseAuthority(home.root / 'ledger/leases').acquire('router', 'test', 120)
        assert speak.speak(home, lease, key, 'answer', channel='channel:home-tg/42',
                           context=dict(re='42:7'))[0] == 'sent'
        bot.updates.append(message(8, reply_to_message=dict(message_id=101)))
        reply = wait_for(lambda: received('letter:home-tg:42:8'))
        assert reply.data['to'] == 'thread:first'
    finally:
        inputs.close()


def test_door_names_the_bot_and_links_the_code(bot):
    result = subprocess.run([str(bot.folder / 'door'), 'c0de'], env=bot.env,
                            capture_output=True, text=True, timeout=30)
    assert json.loads(result.stdout) == dict(name='@ada_bot', link='https://t.me/ada_bot?start=c0de')


def test_telegram_setup_interrupted_during_the_check_keeps_the_old_token(bot, monkeypatch):
    import urllib.request
    before = (bot.state / 'token').read_text()

    def interrupted(*_args, **_kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(urllib.request, 'urlopen', interrupted)
    with pytest.raises(SystemExit) as stopped:
        run_setup(bot, monkeypatch, '123:ABC-def_9')
    assert stopped.value.code == 130  # skipped quietly; setup asks what next
    assert (bot.state / 'token').read_text() == before


def test_ctrl_c_at_the_token_prompt_skips_the_door_without_a_traceback(bot):
    # A stranger who has no BotFather token yet presses Ctrl-C at the prompt, as setup says.
    import signal
    child = subprocess.Popen([str(bot.folder / 'setup')], env=bot.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert 'BotFather' in child.stdout.readline()
        time.sleep(0.5)  # the prompt line has no newline; give input() time to block
        child.send_signal(signal.SIGINT)
        out, err = child.communicate(timeout=30)
    finally:
        child.kill()
    assert child.returncode == 130
    assert 'Traceback' not in err and 'KeyboardInterrupt' not in err


def test_out_sends_an_attached_file_as_a_document_under_the_text(bot, tmp_path):
    blob = tmp_path / 'blob'
    blob.write_bytes(b'%PDF the report')
    result = run_out(bot, tmp_path, 'delivered', attach=str(blob), **{'attach-name': 'report.pdf'})
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == dict(ids=['42:101', '42:102'], attach=dict(sent=True))
    (method, text), (document, form) = bot.sent
    assert (method, text['text'], document) == ('sendMessage', 'delivered', 'sendDocument')
    body = form['multipart']
    assert b'filename="report.pdf"' in body and b'%PDF the report' in body
    assert b'"message_id": 101' in body  # a reply to the text it belongs to


def test_out_sends_an_attached_picture_as_a_photo(bot, tmp_path):
    blob = tmp_path / 'blob'
    blob.write_bytes(b'\x89PNG picture')
    result = run_out(bot, tmp_path, 'the board', attach=str(blob), **{'attach-name': 'board.png'})
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == dict(ids=['42:101', '42:102'], attach=dict(sent=True))
    assert [m for m, _ in bot.sent] == ['sendMessage', 'sendPhoto']
    body = bot.sent[1][1]['multipart']
    assert b'name="photo"; filename="board.png"' in body and b'\x89PNG picture' in body


def test_a_picture_telegram_refuses_as_a_photo_goes_as_a_document(bot, tmp_path):
    bot.refuse = {'sendPhoto'}
    blob = tmp_path / 'blob'
    blob.write_bytes(b'\x89PNG a long strip')
    result = run_out(bot, tmp_path, 'strip', attach=str(blob), **{'attach-name': 'strip.png'})
    assert result.returncode == 0, result.stderr
    assert [m for m, _ in bot.sent] == ['sendMessage', 'sendDocument']
    assert b'name="document"; filename="strip.png"' in bot.sent[1][1]['multipart']


def test_out_past_the_bot_limit_says_the_file_stays_on_the_host(bot, tmp_path):
    blob = tmp_path / 'blob'
    with blob.open('wb') as f:
        f.truncate(50 * 2**20 + 1)
    result = run_out(bot, tmp_path, 'delivered', attach=str(blob), **{'attach-name': 'big.bin'})
    assert result.returncode == 0, result.stderr
    assert [m for m, _ in bot.sent] == ['sendMessage', 'sendMessage']
    assert bot.sent[1][1]['text'].startswith('big.bin is 50 MB, past the 50 MB')
    assert json.loads(result.stdout)['attach'] == dict(
        sent=False, why='it is past the 50 MB a Telegram bot may send')


def test_a_channel_that_does_not_carry_files_never_sees_the_field(tmp_path, monkeypatch):
    from brr.loom.runtime import speak as speak_mod
    seen = {}

    def fake_carries(home):
        return {'plain': ('plain', tmp_path, frozenset()), 'files': ('files', tmp_path, frozenset({'attach'}))}
    monkeypatch.setattr(speak_mod, 'carries', fake_carries)
    home = Home(tmp_path, 'aaaa')
    (tmp_path / 'blobs').mkdir()
    sha = '0' * 64
    (tmp_path / 'blobs' / sha).write_bytes(b'x')
    out = tmp_path / 'out'
    out.write_text('#!/bin/sh\ncp "$1" "$(dirname "$0")/seen-$$.md"; echo \'{"ids": [1]}\'\n')
    out.chmod(0o755)

    class Lease:
        gen = 1
    monkeypatch.setattr(speak_mod.LocalLeaseAuthority, 'authorize', lambda self, lease: True)
    monkeypatch.setattr(speak_mod.LocalLeaseAuthority, 'effect_once',
                        lambda self, lease, safe, run: run(safe, 1))
    monkeypatch.setattr(speak_mod, 'append', lambda home, fact: fact)
    monkeypatch.setattr(speak_mod, 'channel_parts', lambda channel, home: (channel.split(':')[1], '42'))
    for name in ('plain', 'files'):
        speak_mod.speak(home, Lease(), f'k-{name}', 'hi', channel=f'channel:{name}',
                        context=dict(attach=f'{sha} x.txt'))
        seen[name] = parse_frontmatter(next(tmp_path.glob('seen-*.md')).read_text())
        for p in tmp_path.glob('seen-*.md'):
            p.unlink()
    assert 'attach' not in seen['plain']
    assert seen['files']['attach'] == str(tmp_path / 'blobs' / sha)
    assert seen['files']['attach-name'] == 'x.txt'
