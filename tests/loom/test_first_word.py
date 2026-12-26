"""Exercise the boundary a body actually sees and the pre-tool refusal it receives."""
import json
from datetime import datetime, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import jack, port, tooltrace
from test_wishes import ledger  # noqa: F401


def setup_boundary(tmp_path, monkeypatch, age, body='do work'):
    room = tmp_path / 'rooms' / 's-ab12-aaaaaa'
    (room / 'port/in').mkdir(parents=True)
    (room / 'port/out').mkdir()
    letter = Fact(kind='letter', by='person:ada', id='p-ada/one',
                  at=datetime.fromtimestamp(1000, timezone.utc).isoformat(),
                  data={'id': 'p-ada/one', 'from': 'person:ada', 'to': 'thread:test', 'body': body})
    text = port.render_boundary(room.name, 1, 'test', [letter], set(), {},
                                channels={letter.id: 'channel:cloud/telegram:42'})
    (room / 'port/in/boundary.md').write_text(text)
    monkeypatch.setattr(jack.time, 'time', lambda: 1000 + age)
    monkeypatch.setattr(jack, '_guard_warnings', lambda *a: ('', False))
    monkeypatch.setattr(tooltrace, 'note', lambda *a: None)
    return room, letter


def pre(room, command='rg work'):
    return json.loads(jack.execute('pre', room, json.dumps({
        'tool_name': 'Bash', 'tool_input': {'command': command}})) or '{}').get('hookSpecificOutput', {})


@pytest.mark.parametrize('age,warning,deny', [(59, False, False), (61, False, False), (121, True, True)])
def test_live_age_and_once(tmp_path, monkeypatch, age, warning, deny):
    room, letter = setup_boundary(tmp_path, monkeypatch, age)
    from brr.loom.runtime import grants
    records = []
    monkeypatch.setattr(grants, 'refused', lambda *a: records.append(a))
    out = pre(room)
    assert ('no word back for' in str(out)) == warning
    assert (out.get('permissionDecision') == 'deny') == deny
    assert len(records) == int(deny)
    again = pre(room)
    assert again.get('permissionDecision') != 'deny'
    assert len(records) == int(deny)
    # A pre speaks only the refusal: the clock alone is not said again at every call.
    assert 'no word back for' not in str(again)


def test_send_allowed_and_pending_reply_clears_clock(tmp_path, monkeypatch):
    room, letter = setup_boundary(tmp_path, monkeypatch, 121)
    assert pre(room, 'brnrd runtime send --re p-ada/one --to thread:test "Doing it"').get('permissionDecision') != 'deny'
    port.write_port(room, 'reply', port._front({'kind': 'letter', 'id': 'reply', 're': letter.id}, 'Doing it'))
    assert pre(room) == {}
    assert jack._first_word(room) == ('', False)


def test_post_speaks_a_letter_once(tmp_path, monkeypatch):
    room, _ = setup_boundary(tmp_path, monkeypatch, 61)
    monkeypatch.setattr(jack, '_left', lambda *a: '')
    monkeypatch.setattr(jack, '_people', lambda *a: '')
    monkeypatch.setattr(jack, '_touch', lambda *a: None)
    monkeypatch.setattr(jack, '_note_tool', lambda *a: None)
    monkeypatch.setattr(jack, '_lib_changes', lambda *a: '')
    result = json.loads(jack.execute('post', room, '{}'))
    assert 'no word back for 61 s' in result['hookSpecificOutput']['additionalContext']
    # Neither the next call's pre nor its post says the letter again.
    assert pre(room) == {}
    assert 'Ada' not in jack.execute('post', room, '{}')
    assert jack._first_word(room) == ('', False)


def test_a_letter_that_waits_is_reminded_once_past_ten_minutes(tmp_path, monkeypatch):
    room, _ = setup_boundary(tmp_path, monkeypatch, 5)
    said = post(room, monkeypatch)
    assert said.startswith('Ada on telegram, just now')
    monkeypatch.setattr(jack.time, 'time', lambda: 1000 + 121)
    refused = pre(room)
    assert refused['permissionDecision'] == 'deny' and '\u201cdo work\u201d' in refused['permissionDecisionReason']
    monkeypatch.setattr(jack.time, 'time', lambda: 1000 + 599)
    assert pre(room) == {}
    monkeypatch.setattr(jack.time, 'time', lambda: 1000 + 661)
    # The send that may be the answer is not reminded; the next call is, in one line.
    assert pre(room, 'brnrd runtime send --to thread:test "A note"') == {}
    out = pre(room)
    assert out.get('permissionDecision') != 'deny'
    assert out['additionalContext'].split('\n', 1)[1] == (
        'Ada still waiting 11 min: brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "…"')
    # The call that was reminded hears nothing at its post, and no later call is reminded.
    assert 'Ada' not in jack.execute('post', room, '{}')
    monkeypatch.setattr(jack.time, 'time', lambda: 1000 + 3000)
    assert pre(room) == {}
    assert 'Ada' not in jack.execute('post', room, '{}')


def test_first_word_is_per_person_letter_and_send_timestamp():
    def letter(ident, by, at, **data):
        return Fact(kind='letter', id=ident, by=by, at=datetime.fromtimestamp(at, timezone.utc).isoformat(), data=data)
    facts = [letter('a', 'person:ada', 1000, **{'from': 'person:ada', 'id': 'a'}),
             letter('b', 'person:ada', 1005, **{'from': 'person:ada', 'id': 'b'}),
             letter('c', 'strand:other', 1000, **{'from': 'other', 'id': 'c'}),
             letter('reply', 'strand:body', 1200, re='a', body='I will check', sent_at=1061),
             letter('reply2', 'strand:body', 1300, re='a', body='Done', sent_at=1100)]
    assert tooltrace.first_words(facts, {'a', 'b', 'c'}) == {'a': 61, 'b': None}


def test_refusal_is_in_ledger_and_survives_new_call(tmp_path, monkeypatch):
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import read_facts
    room, letter = setup_boundary(tmp_path, monkeypatch, 121)
    assert pre(room)['permissionDecision'] == 'deny'
    facts = read_facts(Home(tmp_path))
    refused = [f for f in facts if f.kind == 'guard.refused']
    assert len(refused) == 1
    assert refused[0].data['class'] == 'first-word'
    assert refused[0].data['target'] == letter.id
    assert pre(room).get('permissionDecision') != 'deny'


def test_send_timestamp_survives_port_and_attempt_evidence(ledger, monkeypatch):
    from brr.loom.runtime.ledger import inject_letter, read_facts
    from brr.loom.runtime.loom import _ingest, _end_attempt
    home, room = ledger
    ident = inject_letter(home.root, to='thread:work', body='please check')
    incoming = next(f for f in read_facts(home) if f.data.get('id') == ident)
    sent_at = datetime.fromisoformat(incoming.at).timestamp() + 12
    monkeypatch.setattr(port.time, 'time', lambda: sent_at)
    sent = port.write_send(room, to='thread:other', sender=room.name, re=ident,
                           body='I will check; about a minute', chatter=[])
    fm = port.parse_frontmatter(next((room / 'port/out').glob(sent.split('/')[-1] + '.md')).read_text())
    assert float(fm['sent_at']) == sent_at
    _ingest(home)
    facts = read_facts(home)
    assert tooltrace.first_words(facts, {ident}) == {ident: 12}
    facts = _end_attempt(home, facts, room.name, 'work', 1, 0, [incoming], 'done')
    ended = next(f for f in facts if f.kind == 'attempt.ended')
    assert ended.data['evidence']['first_word_s'] == {ident: 12}


def post(room, monkeypatch):
    for name in ('_left', '_people', '_lib_changes'):
        monkeypatch.setattr(jack, name, lambda *a: '')
    for name in ('_touch', '_note_tool'):
        monkeypatch.setattr(jack, name, lambda *a: None)
    said = json.loads(jack.execute('post', room, '{}'))['hookSpecificOutput']['additionalContext']
    # The clock line leads every hook output; the person comes right after it.
    assert said.startswith('now: ')
    return said.split('\n', 1)[1]


def test_a_new_letter_arrives_as_the_person_speaking(tmp_path, monkeypatch):
    """His 12620: the words, who said them and where, ahead of any clock, with the send ready."""
    room, letter = setup_boundary(tmp_path, monkeypatch, 5, body='is the pricing page\nready yet?')
    said = post(room, monkeypatch)
    head = said.splitlines()[0]
    assert head == 'Ada on telegram, just now: \u201cis the pricing page ready yet?\u201d'
    assert 'live chat, Ada is waiting for you: brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "…"' in said
    assert 'no word back' not in said


def test_a_long_letter_speaks_its_head_beside_the_whole_letter(tmp_path, monkeypatch):
    room, _ = setup_boundary(tmp_path, monkeypatch, 5, body='word ' * 200)
    said = post(room, monkeypatch)
    head = said.splitlines()[0]
    assert head.endswith('\u2026\u201d (whole: brnrd runtime letter p-ada/one)') and len(head) < 160
    assert '- p-ada/one · from person:ada' in said  # the letter block still carries every word


def test_a_refusal_speaks_the_words_whole_once(tmp_path, monkeypatch):
    room, _ = setup_boundary(tmp_path, monkeypatch, 121, body='tick ' * 60)
    reason = pre(room)['permissionDecisionReason']
    assert reason.count('tick') == 60
    assert 'tick' not in str(pre(room))


def test_an_overdue_refusal_carries_the_words_and_the_send(tmp_path, monkeypatch):
    room, _ = setup_boundary(tmp_path, monkeypatch, 121, body='look at this photo')
    out = pre(room)
    assert out['permissionDecision'] == 'deny'
    reason = out['permissionDecisionReason']
    assert '\u201clook at this photo\u201d' in reason
    assert 'brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "…"' in reason


@pytest.mark.parametrize('tool,args', [('Read', {'file_path': '/room/port/in/photo.jpg'}),
                                       ('Bash', {'command': 'brnrd runtime letter p-ada/one'})])
def test_reading_the_owed_letter_is_never_refused(tmp_path, monkeypatch, tool, args):
    room, _ = setup_boundary(tmp_path, monkeypatch, 121)
    out = json.loads(jack.execute('pre', room, json.dumps({'tool_name': tool, 'tool_input': args})) or '{}')
    out = out.get('hookSpecificOutput', {})
    assert out.get('permissionDecision') != 'deny'
    # The read is not held and not spoken at; the next call that is not a read still is.
    assert 'no word back' not in out.get('additionalContext', '')
    assert pre(room)['permissionDecision'] == 'deny'


def test_a_body_woken_by_a_person_hears_them_first(tmp_path, monkeypatch):
    """The boot says plainly that a person is talking over a chat, before the queue."""
    room, _ = setup_boundary(tmp_path, monkeypatch, 5, body='are you there?')
    for name in ('_left', '_people'):
        monkeypatch.setattr(jack, name, lambda *a: '')
    wake = jack.execute('start', room, '{}')
    lines = wake.splitlines()
    assert lines[0].startswith('now: ')
    assert lines[1] == 'Ada on telegram, just now: “are you there?”'
    assert lines[2].startswith('  live chat, Ada is waiting for you: brnrd runtime send --re p-ada/one')


@pytest.mark.parametrize('command', [
    'BRNRD_SAY="final · reply to Ada · p-ada/one" brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "On it"',
    'brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "line one\nline two"',
    'brnrd runtime send --re p-ada/one --to channel:cloud/telegram:42 "' + 'word ' * 60 + '"',
])
def test_an_overdue_letter_never_holds_its_own_reply(tmp_path, monkeypatch, command):
    """A marked send, a send with a line break, a long send: each is the reply, never held by the clock."""
    room, _ = setup_boundary(tmp_path, monkeypatch, 121)
    stdin = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}})
    assert jack._first_word(room, stdin, refuse=True)[1] is False


def test_the_refusal_at_two_minutes_carries_the_marked_send(tmp_path, monkeypatch):
    room, letter = setup_boundary(tmp_path, monkeypatch, 121)
    from brr.loom.runtime import verbs_loom
    monkeypatch.setattr(verbs_loom, 'ready_mark', lambda room, ident: f'BRNRD_SAY="final · reply on {ident} · {ident}"')
    from brr.loom.runtime import grants
    monkeypatch.setattr(grants, 'refused', lambda *a: None)
    out = pre(room)
    assert out['permissionDecision'] == 'deny'
    assert ('BRNRD_SAY="final · reply on p-ada/one · p-ada/one" brnrd runtime send --re p-ada/one '
            '--to channel:cloud/telegram:42 "…"') in out['permissionDecisionReason']
    # Below two minutes nothing is refused, so nothing asks the ledger for a mark.
    monkeypatch.setattr(verbs_loom, 'ready_mark', lambda *a: pytest.fail('asked below the refusal'))
    room2, _ = setup_boundary(tmp_path / 'b', monkeypatch, 61)
    assert 'BRNRD_SAY' not in str(pre(room2))
