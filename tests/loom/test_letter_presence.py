"""Receipts drive the shared clock and generic connector verbs."""
import json
import runpy
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime import letter_presence as presence
from brr.loom.runtime.adapters import resolve
from brr.loom.runtime.connector_presence import Presence
from test_wishes import ledger  # noqa: F401


def fact(kind, ident, when, by='loom:aaaa', **data):
    return Fact(kind=kind, id=ident, by=by,
                at=datetime.fromtimestamp(when, timezone.utc).isoformat(), data=data)


def incoming():
    return [fact('source', 'source:tg:42:1', 1000,
                 channel='channel:tg/42', chat='42', origin='tg:42:1'),
            fact('letter', 'letter:tg:42:1', 1000,
                 **{'from': 'person:ada', 'cites': 'source:tg:42:1', 'body': 'check'})]


def boot():
    return [fact('shown', 'shown', 1001, strand='s-test', gen=1, ids=['letter:tg:42:1']),
            fact('body.started', 'start', 1002, strand='s-test', gen=1)]


def read(when=1004):
    """The jack's receipt at the body's next call after the words were displayed."""
    return [fact('shown', 'read', when, by='strand:s-test', strand='s-test', gen=1,
                 ids=['letter:tg:42:1'], read=['letter:tg:42:1'])]


def test_each_step_and_first_word_clock(ledger):
    home, _ = ledger
    facts = incoming() + boot() + [fact('note', 'stamp', 1003, by='strand:s-test',
        re='letter:tg:42:1', triage='silent test')]
    facts += [fact('letter', 'reply', 1200, by='strand:s-test',
                   re='letter:tg:42:1', body='Checking', sent_at=1012)]
    rows = presence.steps(facts)
    assert [(r['step'], r['at']) for r in rows] == [
        ('admitted', 1000), ('booted', 1002), ('stamped', 1003), ('first-word', 1012)]
    assert all(r['native'] == '42:1' for r in rows)
    presence.observe(home, facts)
    count = len(facts)
    presence.observe(home, facts)
    assert len(facts) == count  # replay does not write duplicate progress
    assert presence.first_words(facts, {'letter:tg:42:1'}) == {'letter:tg:42:1': 12}


def test_unstarted_show_does_not_boot():
    facts = incoming() + boot()[:1]
    assert [r['step'] for r in presence.steps(facts)] == ['admitted']


def worker(home, monkeypatch):
    worker = Presence(home)
    worker.began = 0
    worker.thread = object()  # Drive the real flush synchronously; never sleep in tests.
    calls = []
    monkeypatch.setattr('brr.loom.runtime.connector_presence.instances', lambda h: {'tg': 'telegram'})
    monkeypatch.setattr('brr.loom.runtime.connector_presence.subprocess.run',
                        lambda args, **kw: calls.extend(json.loads(kw['input'])))
    return worker, calls


def test_admission_boot_first_word_and_transport_failure(ledger, monkeypatch):
    """Arseni's 12620: nothing at admission, eyes when shown to a body, typing once it read."""
    home, _ = ledger
    worker_, calls = worker(home, monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: 1010)
    facts = incoming()
    worker_.update(facts)
    worker_.flush()
    assert calls == []
    worker_.update(facts + boot())
    worker_.flush()
    assert [c['verb'] for c in calls] == ['seen']
    calls.clear()
    worker_.update(facts + boot() + read())
    worker_.flush()
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('working', True)] * 2
    calls.clear()
    worker_.update(facts + boot() + read() + [fact('letter', 'reply', 1010, by='strand:s-test',
                   re='letter:tg:42:1', body='Checking', sent_at=1005)])
    worker_.flush()
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('working', False)]
    monkeypatch.setattr('brr.loom.runtime.connector_presence.subprocess.run',
                        lambda *a, **kw: (_ for _ in ()).throw(OSError('offline')))
    worker_.update(incoming() + boot() + read())
    worker_.flush()  # Side-channel outage cannot fail the loom.


def test_body_end_stops_working(ledger, monkeypatch):
    home, _ = ledger
    worker_, calls = worker(home, monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: 1010)
    facts = incoming() + boot() + read()
    worker_.update(facts)
    worker_.flush()
    calls.clear()
    facts += [fact('body.exited', 'end', 1009, strand='s-test', gen=1)]
    worker_.update(facts)
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('working', False)]


def test_native_telegram_verbs(monkeypatch):
    folder = Path(presence.__file__).parent / 'connectors/telegram'
    # Folder executables use their sibling common.py; isolate it from relay's module.
    import importlib.util
    spec = importlib.util.spec_from_file_location('common', folder / 'common.py')
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    monkeypatch.setitem(sys.modules, 'common', common)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    module = runpy.run_path(str(folder / 'presence'))
    calls = []
    letter = dict(chat='42:7', native='42:1')
    module['apply']([dict(verb='seen', letter=letter),
                     dict(verb='working', letter=letter, on=True),
                     dict(verb='working', letter=letter, on=False)],
                    lambda method, payload, **kw: calls.append((method, payload)))
    assert calls == [('setMessageReaction', dict(chat_id='42', message_id=1,
                    reaction=[dict(type='emoji', emoji='👀')])),
                    ('sendChatAction', dict(chat_id='42', message_thread_id=7, action='typing'))]


def test_relay_verbs_resolve_native_event(tmp_path, monkeypatch):
    import importlib.util
    folder = Path(presence.__file__).parent / 'connectors/relay'
    spec = importlib.util.spec_from_file_location('common', folder / 'common.py')
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    monkeypatch.setitem(sys.modules, 'common', common)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    module = runpy.run_path(str(folder / 'presence'))
    (tmp_path / 'messages.json').write_text(json.dumps({'telegram:42:1': 'ev-1'}))
    calls = []
    from types import SimpleNamespace
    module['apply']([dict(verb='seen', letter=dict(native='telegram:42:1')),
                     dict(verb='working', on=True, letter=dict(native='telegram:42:1')),
                     dict(verb='seen', letter=dict(native='missing'))],
                    tmp_path, SimpleNamespace(presence=calls.append))
    assert calls == [[dict(event_id='ev-1', verb='seen', on=False),
                      dict(event_id='ev-1', verb='working', on=True)]]


def test_relay_prints_what_did_not_reach_the_chat(tmp_path, monkeypatch, capsys):
    import importlib.util
    folder = Path(presence.__file__).parent / 'connectors/relay'
    spec = importlib.util.spec_from_file_location('common', folder / 'common.py')
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    monkeypatch.setitem(sys.modules, 'common', common)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    module = runpy.run_path(str(folder / 'presence'))
    (tmp_path / 'messages.json').write_text(json.dumps({'telegram:42:1': 'ev-1'}))
    from types import SimpleNamespace
    client = SimpleNamespace(presence=lambda ops: {'ok': False, 'failed': ['ev-1 seen: RuntimeError: offline']})
    module['apply']([dict(verb='seen', letter=dict(native='telegram:42:1')),
                     dict(verb='seen', letter=dict(native='missing'))], tmp_path, client)
    assert capsys.readouterr().err.splitlines() == [
        'missing: no cloud event for this letter', 'ev-1 seen: RuntimeError: offline']


def test_stamped_by_wish_says_and_clock_consumes_presence_rows():
    facts = incoming() + [fact('wish', 'wish', 1001,
                              says=[{'letter': 'letter:tg:42:1', 'start': 0, 'size': None}])]
    assert [r['step'] for r in presence.steps(facts)] == ['admitted', 'stamped']
    facts += [fact('letter.presence', 'word', 1020, letter='letter:tg:42:1',
                   step='first-word', at=1011)]
    assert presence.first_words(facts, {'letter:tg:42:1'}) == {'letter:tg:42:1': 11}


def test_worker_does_not_react_to_old_letters_or_type_for_peer(ledger, monkeypatch):
    home, _ = ledger
    worker_, calls = worker(home, monkeypatch)
    worker_.began = 1001
    starts = boot()
    starts[1] = fact('body.started', 'peer-start', 1002, by='loom:peer', strand='s-test', gen=1)
    worker_.update(incoming() + starts)
    worker_.flush()
    assert calls == []


def test_router_lease_loss_and_stale_snapshot_stop_typing(ledger, monkeypatch):
    home, _ = ledger
    worker_, calls = worker(home, monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: 1010)
    worker_.update(incoming() + boot() + read())
    worker_.flush()
    calls.clear()
    worker_.updated -= 11
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('working', False)]
    calls.clear()
    worker_.update(incoming() + boot(), armed=False)
    worker_.flush()
    assert calls == []


def test_incomplete_source_keeps_progress_and_first_word(ledger):
    home, _ = ledger
    for metadata in ({}, {'channel': 'channel:fake'},
                     {'channel': 'channel:tg/42', 'origin': 'tg:1'},
                     {'channel': 'channel:tg/42', 'origin': 'invalid', 'chat': '42'}):
        facts = incoming()
        facts[0] = fact('source', facts[0].id, 1000, **metadata)
        facts += [fact('letter', 'reply', 1012, by='strand:s-test',
                       re='letter:tg:42:1', body='Checking')]
        rows = presence.steps(facts)
        assert [(r['step'], r['at']) for r in rows] == [
            ('admitted', 1000), ('first-word', 1012)]
        assert presence.first_words(facts, {'letter:tg:42:1'}) == {'letter:tg:42:1': 12}
        worker_ = Presence(home)
        worker_.thread = object()
        worker_.update(facts)
        assert worker_.snapshot == ({}, {}, {})


def test_read_step_follows_the_receipt_and_typing_stops_at_the_cap(ledger, monkeypatch):
    home, _ = ledger
    facts = incoming() + boot() + read()
    assert [r['step'] for r in presence.steps(facts)] == ['admitted', 'booted', 'read']
    worker_, calls = worker(home, monkeypatch)
    clock = [1004 + 299]
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: clock[0])
    worker_.update(facts)
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('seen', None), ('working', True)]
    calls.clear()
    clock[0] = 1004 + 301  # A body that read and never answered: typing ends, the eyes stay.
    worker_.flush()
    assert [(c['verb'], c.get('on')) for c in calls] == [('working', False)]


def test_a_failed_mark_is_logged_once(ledger, monkeypatch):
    home, _ = ledger
    worker_, _ = worker(home, monkeypatch)
    from types import SimpleNamespace
    monkeypatch.setattr('brr.loom.runtime.connector_presence.subprocess.run',
                        lambda *a, **kw: SimpleNamespace(returncode=0, stderr='ev-1 seen: TelegramError: 400\n'))
    for _ in range(2):
        worker_.seen.clear()
        worker_.update(incoming() + boot())
        worker_.flush()
    log = (home.root / 'loom/loom.log').read_text()
    assert log.count('presence: tg: exit 0: ev-1 seen: TelegramError: 400') == 1


def test_the_jack_receipts_a_read_at_the_call_after_the_words(ledger, monkeypatch):
    """Shown at a wake, read at the body's next call: the loom derives booted, then read."""
    from types import SimpleNamespace

    from brr.loom.runtime import jack
    from brr.loom.runtime.home import atomic_write
    from brr.loom.runtime.ledger import append, inject_letter, read_facts
    from brr.loom.runtime.loom import _ingest, _render_boundary

    def _boundary(home, room):
        context = SimpleNamespace(thread="work", fuel="", why=None, shell="fake")
        text = _render_boundary(home, read_facts(home), room.name, 1, context)
        atomic_write(room / "port/in/boundary.md", text)

    home, room = ledger
    monkeypatch.setenv('BRNRD_ROOM', str(room))
    monkeypatch.setenv('BRNRD_THREAD', 'work')
    ident = inject_letter(home.root, to='thread:work', body='are you there?')
    append(home, fact('body.started', 'body.started:s-aaaa-test:1', 1, strand='s-aaaa-test', gen=1,
                      pid=1, shell='fake', core='fake', readme='', lstart=''))
    _boundary(home, room)
    jack.execute('start', room, '{}')
    _ingest(home)
    steps = [r['step'] for r in presence.steps(read_facts(home)) if r['letter'] == ident]
    assert 'booted' in steps and 'read' not in steps
    jack.execute('pre', room, json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}))
    jack.execute('pre', room, json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}}))
    _ingest(home)
    rows = [r for r in presence.steps(read_facts(home)) if r['letter'] == ident]
    assert [r['step'] for r in rows].count('read') == 1


def relay_worker(home, monkeypatch):
    """A worker whose connector ``tg`` is a relay that acknowledges every post."""
    worker_, calls = worker(home, monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.connector_presence.instances', lambda h: {'tg': 'relay'})
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: 1020)

    def run(args, **kw):
        calls.extend(json.loads(kw['input']))
        return subprocess.CompletedProcess(args, 0, stdout=None, stderr='')
    monkeypatch.setattr('brr.loom.runtime.connector_presence.subprocess.run', run)
    assert (resolve(home, 'relay', 'connectors') / 'presence').is_file()
    return worker_, calls


def relay_letter(n):
    ident = f'letter:tg:42:{n}'
    return [
        fact('source', f'source:tg:42:{n}', 1000 + n, channel='channel:tg/42', chat='42', origin=f'tg:42:{n}'),
        fact('letter', ident, 1000 + n, **{'from': 'person:ada', 'cites': f'source:tg:42:{n}', 'body': f'check{n}'}),
    ]


def lease():
    """The thread the replying strand holds: fold accepts a strand's words only at its live gen."""
    return [fact('lease', 'lease:inbox:1', 1005, strand='s-test', gen=1, thread='inbox')]


def test_disposed_letter_on_relay_posts_once(ledger, monkeypatch):
    """A letter a note triages posts verb=disposed once; an acknowledged post is not repeated."""
    home, _ = ledger
    facts = relay_letter(1) + lease() + [
        fact('note', 'note1', 1010, by='strand:s-test', gen=1, re='letter:tg:42:1', triage='done')]
    worker_, calls = relay_worker(home, monkeypatch)
    worker_.update(facts)
    worker_.flush()
    assert [(c['verb'], c['letter']['letter']) for c in calls] == [('disposed', 'letter:tg:42:1')]
    calls.clear()
    worker_.update(facts)
    worker_.flush()
    assert calls == []


def test_one_reply_covering_many_letters_posts_for_each(ledger, monkeypatch):
    """One reply whose chatter covers several letters posts verb=disposed for each of them."""
    home, _ = ledger
    facts = relay_letter(1) + relay_letter(2) + lease() + [
        fact('letter', 'reply', 1010, by='strand:s-test', gen=1, re='letter:tg:42:1', body='reply to both',
             chatter=['letter:tg:42:1', 'letter:tg:42:2']),
    ]
    worker_, calls = relay_worker(home, monkeypatch)
    worker_.update(facts)
    worker_.flush()
    assert sorted(c['letter']['letter'] for c in calls if c['verb'] == 'disposed') == [
        'letter:tg:42:1', 'letter:tg:42:2']


def test_a_letter_past_the_retention_window_is_not_posted(ledger, monkeypatch):
    """The server keeps events 48 h; a disposition older than the window is not sent."""
    home, _ = ledger
    facts = relay_letter(1) + lease() + [
        fact('note', 'note1', 1010, by='strand:s-test', gen=1, re='letter:tg:42:1', triage='done')]
    worker_, calls = relay_worker(home, monkeypatch)
    monkeypatch.setattr('brr.loom.runtime.connector_presence.time.time', lambda: 1001 + 49 * 3600 + 1)
    worker_.update(facts)
    worker_.flush()
    assert calls == []


def test_incremental_steps_late_edges_and_first_words(monkeypatch):
    from brr.loom.runtime.ledger import LedgerView
    raw = [incoming()[1], *boot()[:1]]
    view = LedgerView(raw)
    assert presence.steps(view) == presence.steps(list(view))
    for batch in [boot()[1:], incoming()[:1], read(),
                  [fact('letter', 'reply-later', 1200, by='strand:s-test',
                        re='letter:tg:42:1', body='Checking', sent_at=1012)],
                  [fact('letter', 'reply-earlier', 1100, by='strand:s-test',
                        re='letter:tg:42:1', body='Checking', sent_at=1009)]]:
        view.extend(batch)
        assert presence.steps(view) == presence.steps(list(view))
        assert presence.first_words(view, {'letter:tg:42:1'}) == presence.first_words(
            list(view), {'letter:tg:42:1'})
    assert presence.first_words(view, {'letter:tg:42:1'}) == {'letter:tg:42:1': 9}


def test_incremental_steps_does_not_rederive_old_letters(monkeypatch):
    from brr.loom.runtime.ledger import LedgerView
    view = LedgerView(incoming() + boot())
    calls = []
    original = presence.timestamp
    monkeypatch.setattr(presence, 'timestamp', lambda f: (calls.append(f.id), original(f))[1])
    presence.steps(view)
    calls.clear()
    presence.steps(view)
    assert calls == []
    view.append(fact('note', 'unrelated', 2000, body='nothing about a letter'))
    presence.steps(view)
    assert calls == []
    view.extend(read())
    assert presence.steps(view) == presence.steps(list(view))
