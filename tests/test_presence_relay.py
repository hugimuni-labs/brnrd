"""Tests for presence, the relay half (design-the-continuous-seat.md §Presence):
the four chat commands, typing-out dispatch on `composing`, and WhatsApp
read-status recording."""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from brnrd import create_app  # noqa: E402
from brnrd.config import Settings  # noqa: E402
from brnrd.models import ChannelRoute, Event  # noqa: E402
from brnrd.routers import daemons as daemons_router  # noqa: E402
from _helpers import approve_pair, brnrd_account_headers, PUBLISH_EVERYTHING, repo_telegram_pair  # noqa: E402

_TG_SECRET = "webhook-secret"
_TG_HDR = {"X-Telegram-Bot-Api-Secret-Token": _TG_SECRET}
_WA_SECRET = "wa-app-secret"


def _make_client(monkeypatch, **overrides):
    tg_sends: list[dict] = []
    wa_sends: list[dict] = []

    def fake_tg_send(token, chat_id, text, *, topic_id=None, reply_to_message_id=None, timeout=30.0):
        tg_sends.append({"chat_id": chat_id, "text": text})

    def fake_wa_send(access_token, phone_number_id, to, text, **kw):
        wa_sends.append({"to": to, "text": text})
        return "wamid.fake"

    monkeypatch.setattr("brnrd.platforms.telegram.send_message", fake_tg_send)
    monkeypatch.setattr("brnrd.platforms.whatsapp.send_message", fake_wa_send)
    settings = Settings(
        database_url="sqlite:///:memory:",
        telegram_bot_token="bot:TOKEN",
        telegram_webhook_secret=_TG_SECRET,
        whatsapp_app_secret=_WA_SECRET,
        whatsapp_access_token="wa-token",
        whatsapp_phone_number_id="123456",
        inbox_long_poll_max_s=0.2,
        inbox_poll_interval_s=0.02,
        **overrides,
    )
    app = create_app(settings)
    return app, TestClient(app), tg_sends, wa_sends


@pytest.fixture()
def env(monkeypatch):
    return _make_client(monkeypatch)


def _account(client):
    return brnrd_account_headers(client.app, github_id="900", login="pika", email="p@b.com")


def _repo(client, headers, name="demo"):
    return client.post(
        "/v1/accounts/repos",
        json={"repo_full_name": f"Gurio/{name}", "publish_layers": PUBLISH_EVERYTHING},
        headers=headers,
    ).json()["repo_id"]


def _tg_pair_code(client, headers, repo_id):
    return repo_telegram_pair(client, repo_id, headers=headers).json()["pair_code"]


def _tg_message(chat_id, text, *, message_id=1, user_id=42, username="ada_l"):
    return {
        "update_id": message_id,
        "message": {
            "chat": {"id": chat_id},
            "from": {"id": user_id, "first_name": "Ada", "username": username},
            "message_id": message_id,
            "date": int(time.time()),
            "text": text,
        },
    }


def _pair_telegram(client, headers, repo_id, chat_id=555):
    code = _tg_pair_code(client, headers, repo_id)
    client.post("/v1/webhooks/telegram", json=_tg_message(chat_id, f"/start {code}"), headers=_TG_HDR)


# The presence *commands* (/afk /hush /urgent-only /back) were removed
# 2026-09-09 at his steer (evt-…-dfxc, -g6hj): tempo is words to the
# resident, never parsed by the relay. What stays: typing-out, read status.


def test_whatsapp_read_status_records_read_at(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    code = repo_telegram_pair(client, rid, headers=acc).json()["pair_code"]
    monkeypatch.setattr(
        "brnrd.routers.webhooks._hub_signature_ok", lambda secret, body, sig: True,
    )
    pair_body = {"entry": [{"changes": [{"value": {
        "contacts": [{"profile": {"name": "Bo"}}],
        "messages": [{"from": "15559998888", "id": "wamid.p1", "type": "text",
                      "timestamp": str(int(time.time())), "text": {"body": code}}],
    }}]}]}
    client.post("/v1/webhooks/whatsapp", json=pair_body, headers={"X-Hub-Signature-256": "sha256=x"})

    status_body = {"entry": [{"changes": [{"value": {"statuses": [
        {"id": "wamid.OUT1", "status": "read", "timestamp": str(int(time.time())),
         "recipient_id": "15559998888"},
    ]}}]}]}
    r = client.post("/v1/webhooks/whatsapp", json=status_body, headers={"X-Hub-Signature-256": "sha256=x"})
    assert r.status_code == 200

    with app.state.SessionLocal() as db:
        route = db.execute(
            select(ChannelRoute).where(ChannelRoute.platform == "whatsapp", ChannelRoute.channel_id == "15559998888")
        ).scalar_one()
        assert route.last_read_message_id == "wamid.OUT1"
        assert route.last_read_at is not None


# ── typing-out dispatch ─────────────────────────────────────────────


def _daemon_headers(client, acc, repo_id):
    pair = client.post("/v1/accounts/pair").json()
    approve_pair(client, pair['pair_code'], {"repo_id": repo_id, "approve_secret": pair["approve_secret"]}, headers=acc)
    token = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}", params={"poll_secret": pair["poll_secret"]},
    ).json()["daemon_token"]
    headers = {"Authorization": f"Bearer {token}"}
    client.post("/v1/daemons/register", json={"daemon_name": "laptop"}, headers=headers)
    return headers


def test_composing_row_sends_one_chat_action_per_window(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    headers = _daemon_headers(client, acc, rid)

    daemons_router._last_typing_sent.clear()
    calls: list[tuple] = []
    monkeypatch.setattr(
        "brnrd.platforms.telegram.send_chat_action",
        lambda token, chat_id, topic_id=None: calls.append((chat_id, topic_id)),
    )
    row = {
        "id": "run-a",
        "repo_label": "Gurio/demo",
        "stream": "cloud:telegram:555:",
        "composing": True,
    }
    r1 = client.put("/v1/daemons/live-runs", json={"runs": [row]}, headers=headers)
    assert r1.status_code == 200
    r2 = client.put("/v1/daemons/live-runs", json={"runs": [row]}, headers=headers)
    assert r2.status_code == 200

    assert calls == [("555", None)]


def test_composing_false_sends_nothing(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    headers = _daemon_headers(client, acc, rid)
    daemons_router._last_typing_sent.clear()
    calls: list[tuple] = []
    monkeypatch.setattr(
        "brnrd.platforms.telegram.send_chat_action",
        lambda token, chat_id, topic_id=None: calls.append((chat_id, topic_id)),
    )
    row = {"id": "run-a", "repo_label": "Gurio/demo", "stream": "cloud:telegram:555:", "composing": False}
    client.put("/v1/daemons/live-runs", json={"runs": [row]}, headers=headers)
    assert calls == []


def test_cloud_chat_target_parses_and_rejects():
    assert daemons_router._cloud_chat_target("cloud:telegram:555:") == ("telegram", "555", None)
    assert daemons_router._cloud_chat_target("cloud:telegram:555:9") == ("telegram", "555", 9)
    assert daemons_router._cloud_chat_target("telegram:555:") is None
    assert daemons_router._cloud_chat_target("spawn:default") is None
    assert daemons_router._cloud_chat_target("") is None


def test_admission_marks_nothing_in_the_chat(env, monkeypatch):
    """The cloud holding a message says nothing about the resident (Arseni's 12620, 12628)."""
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    actions = []
    monkeypatch.setattr('brnrd.platforms.telegram.mark_seen', lambda *a, **kw: actions.append(('seen', a[1:])))
    monkeypatch.setattr('brnrd.platforms.telegram.send_chat_action', lambda *a, **kw: actions.append(('typing', a[1:])))
    response = client.post('/v1/webhooks/telegram', json=_tg_message(555, 'check it', message_id=100), headers=_TG_HDR)
    assert response.status_code == 200
    assert actions == []
    with app.state.SessionLocal() as db:
        assert db.execute(select(Event).where(Event.body == 'check it')).scalar_one()


def test_typing_endpoint_authorizes_paired_chat(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    actions = []
    monkeypatch.setattr('brnrd.platforms.telegram.send_chat_action', lambda *a, **kw: actions.append(a[1]))
    monkeypatch.setattr(daemons_router, '_last_typing_sent', {})
    response = client.post('/v1/daemons/loom/typing', json=['cloud:telegram:555', 'cloud:telegram:999'], headers=headers)
    assert response.status_code == 200
    assert actions == ['555']
    client.post('/v1/daemons/loom/typing', json=['cloud:telegram:555'], headers=headers)
    assert actions == ['555']
    assert client.post('/v1/daemons/loom/typing', json=['cloud:telegram:555']).status_code == 401


def test_seen_uses_telegram_reaction_primitive(monkeypatch):
    from brnrd.platforms import telegram
    calls = []
    monkeypatch.setattr(telegram, '_post_json', lambda *a: calls.append(a))
    telegram.mark_seen('token', '555', '123')
    assert calls == [('token', 'setMessageReaction',
                      {'chat_id': '555', 'message_id': 123,
                       'reaction': [{'type': 'emoji', 'emoji': '👀'}]}, 2.0)]


def test_letter_presence_authorizes_event_and_preserves_origin(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    headers = _daemon_headers(client, acc, rid)
    other = brnrd_account_headers(app, github_id='901', login='other', email='o@b.com')
    other_repo = _repo(client, other, 'other')
    with app.state.SessionLocal() as db:
        db.add_all([
            Event(event_id='mine', repo_id=rid, reply_to='{"platform":"telegram","chat_id":"555","message_id":"12"}'),
            Event(event_id='theirs', repo_id=other_repo, reply_to='{"platform":"telegram","chat_id":"999","message_id":"13"}')])
        db.commit()
    calls = []
    monkeypatch.setattr('brnrd.platforms.telegram.mark_seen', lambda *a, **kw: calls.append(('seen', a[1:])))
    monkeypatch.setattr('brnrd.platforms.telegram.send_chat_action', lambda *a, **kw: calls.append(('working', a[1:])))
    monkeypatch.setattr(daemons_router, '_last_typing_sent', {})
    operations = [dict(event_id=e, verb='seen') for e in ('mine', 'theirs', 'missing')]
    operations += [dict(event_id='mine', verb='working', on=True), dict(event_id='mine', verb='working', on=False)]
    answer = client.post('/v1/daemons/loom/presence', json=operations, headers=headers)
    assert answer.status_code == 200
    assert calls == [('seen', ('555', '12')), ('working', ('555',))]
    # Another account's event and a missing one read the same: unknown, never whose.
    assert answer.json() == {'ok': False, 'failed': ['theirs seen: unknown event', 'missing seen: unknown event']}
    assert client.post('/v1/daemons/loom/presence', json=operations).status_code == 401
    assert client.post('/v1/daemons/loom/presence', json=operations * 21, headers=headers).status_code == 422
    assert client.post('/v1/daemons/loom/presence', json=[dict(event_id='mine', verb='send')], headers=headers).status_code == 422


def test_letter_presence_native_whatsapp_and_github(env, monkeypatch):
    app, _, _, _ = env
    from dataclasses import replace
    settings = replace(app.state.settings, github_bot_token='gh-test')
    calls = []
    monkeypatch.setattr('brnrd.platforms.whatsapp.presence', lambda *a, **kw: calls.append(('wa', a, kw)))
    monkeypatch.setattr('brnrd.platforms.github.add_reaction', lambda *a, **kw: calls.append(('gh', a, kw)))
    monkeypatch.setattr(daemons_router, '_last_typing_sent', {})
    wa = dict(platform='whatsapp', chat_id='555', message_id='wamid.1')
    gh = dict(platform='github', repo='owner/repo', comment_id=42, kind='pr-review-comment')
    for origin in (wa, gh):
        for verb, on in [('seen', False), ('working', True), ('working', False)]:
            daemons_router._letter_presence(settings, origin, verb, on)
    assert [c[0] for c in calls] == ['wa', 'wa', 'gh']
    assert [c[2]['working'] for c in calls[:2]] == [False, True]
    assert calls[2][2]['target'] == 'review_comment'
    assert calls[2][2]['target_id'] == 42


def test_whatsapp_presence_wire_payload(monkeypatch):
    from brnrd.platforms import whatsapp
    from types import SimpleNamespace
    calls = []
    def post(url, **kw):
        calls.append(kw['json'])
        return SimpleNamespace(status_code=200, json=lambda: {'success': True})
    monkeypatch.setattr(whatsapp.httpx, 'post', post)
    whatsapp.presence('token', 'phone', '555', 'wamid.1')
    whatsapp.presence('token', 'phone', '555', 'wamid.1', working=True)
    assert calls == [dict(messaging_product='whatsapp', to='555', type='reaction',
                          reaction=dict(message_id='wamid.1', emoji='👀')),
                     dict(messaging_product='whatsapp', status='read', message_id='wamid.1',
                          typing_indicator=dict(type='text'))]


def test_presence_transport_failure_is_best_effort(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    headers = _daemon_headers(client, acc, rid)
    with app.state.SessionLocal() as db:
        db.add(Event(event_id='fail', repo_id=rid, reply_to='{"platform":"telegram","chat_id":"555","message_id":"12"}'))
        db.commit()
    monkeypatch.setattr('brnrd.platforms.telegram.mark_seen', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('offline')))
    answer = client.post('/v1/daemons/loom/presence', headers=headers, json=[dict(event_id='fail', verb='seen')])
    assert answer.status_code == 200
    assert answer.json() == {'ok': False, 'failed': ['fail seen: RuntimeError: offline']}


def test_presence_failure_text_leaves_the_cloud_redacted(env, monkeypatch):
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    headers = _daemon_headers(client, acc, rid)
    with app.state.SessionLocal() as db:
        db.add(Event(event_id='leak', repo_id=rid, reply_to='{"platform":"telegram","chat_id":"555","message_id":"12"}'))
        db.commit()
    bot = '123456789:' + 'A' * 35
    gh = 'ghs_' + 'b' * 36
    why = f'POST https://api.telegram.org/bot{bot}/setMessageReaction failed; Authorization: Bearer EAAG{"c" * 40}; {gh}'
    monkeypatch.setattr('brnrd.platforms.telegram.mark_seen', lambda *a, **kw: (_ for _ in ()).throw(RuntimeError(why)))
    answer = client.post('/v1/daemons/loom/presence', headers=headers, json=[dict(event_id='leak', verb='seen')])
    [line] = answer.json()['failed']
    assert line.startswith('leak seen: RuntimeError: POST https://api.telegram.org/bot<redacted>')
    for secret in (bot, gh, 'EAAG'):
        assert secret not in line


def test_a_message_expired_unread_tells_its_sender(env, monkeypatch):
    """Nothing expires at the horizon without the person being told (the inbox's 4lrn1)."""
    from datetime import datetime, timedelta, timezone
    from brnrd import inbox
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    assert client.post('/v1/webhooks/telegram', json=_tg_message(555, 'kept too long', message_id=100),
                       headers=_TG_HDR).status_code == 200
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.body == 'kept too long')).scalar_one()
        event.created_at = datetime.now(timezone.utc) - timedelta(hours=49)
        db.commit()
    sent = []
    monkeypatch.setattr('brnrd.platforms.telegram.send_message',
                        lambda token, chat, text, **kw: sent.append((chat, text, kw.get('reply_to_message_id'))))
    inbox.reset_gc_throttle()
    assert client.put('/v1/daemons/activity', json={'records': []}, headers=headers).status_code == 200
    assert [(chat, reply) for chat, _, reply in sent] == [('555', 100)]
    assert 'was not delivered' in sent[0][1] and 'two days' in sent[0][1]
    inbox.reset_gc_throttle()
    sent.clear()
    client.put('/v1/daemons/activity', json={'records': []}, headers=headers)
    assert sent == []  # told once: the row is closed


@pytest.mark.parametrize('closed_after_hours, told', [(1, False), (-1, True), (49, True)])
def test_no_expiry_notice_when_the_computer_closed_a_message_while_this_one_waited(
        env, monkeypatch, closed_after_hours, told):
    """The notice says the computer never came back: a reply it sent inside the wait proves it did (his 12938).

    A reply from before the message arrived, or from after its two days, proves nothing about the wait.
    """
    from datetime import datetime, timedelta, timezone
    from brnrd import inbox
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    for n, text in enumerate(('taken, never answered', 'answered')):
        assert client.post('/v1/webhooks/telegram', json=_tg_message(555, text, message_id=300 + n),
                           headers=_TG_HDR).status_code == 200
    arrived = datetime.now(timezone.utc) - timedelta(hours=49)
    with app.state.SessionLocal() as db:
        waiting = db.execute(select(Event).where(Event.body == 'taken, never answered')).scalar_one()
        waiting.created_at = arrived
        answered = db.execute(select(Event).where(Event.body == 'answered')).scalar_one()
        answered.status, answered.response_status = Event.STATUS_RESPONDED, 'done'
        answered.responded_at = arrived + timedelta(hours=closed_after_hours)
        waiting_id = waiting.event_id
        db.commit()
    sent = []
    monkeypatch.setattr('brnrd.platforms.telegram.send_message',
                        lambda token, chat, text, **kw: sent.append(kw.get('reply_to_message_id')))
    inbox.reset_gc_throttle()
    assert client.put('/v1/daemons/activity', json={'records': []}, headers=headers).status_code == 200
    assert sent == ([300] if told else [])
    with app.state.SessionLocal() as db:
        waiting = db.execute(select(Event).where(Event.event_id == waiting_id)).scalar_one()
        assert (waiting.status, waiting.response_status) == (Event.STATUS_RESPONDED, 'expired')


def test_an_expiry_notice_that_fails_keeps_the_words_for_the_next_sweep(env, monkeypatch):
    """The sender is told before the body goes; a failed send drops nothing (the inbox's 5jsv1)."""
    from datetime import datetime, timedelta, timezone
    from brnrd import inbox
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    assert client.post('/v1/webhooks/telegram', json=_tg_message(555, 'still mine', message_id=101),
                       headers=_TG_HDR).status_code == 200
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.body == 'still mine')).scalar_one()
        event.created_at = datetime.now(timezone.utc) - timedelta(hours=49)
        db.commit()
    def down(*a, **kw):
        raise RuntimeError('telegram down')
    monkeypatch.setattr('brnrd.platforms.telegram.send_message', down)
    inbox.reset_gc_throttle()
    assert client.put('/v1/daemons/activity', json={'records': []}, headers=headers).status_code == 200
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.event_id == event.event_id)).scalar_one()
        assert (event.status, event.body) == (Event.STATUS_QUEUED, 'still mine')
    sent = []
    monkeypatch.setattr('brnrd.platforms.telegram.send_message',
                        lambda token, chat, text, **kw: sent.append(chat))
    inbox.reset_gc_throttle()
    client.put('/v1/daemons/activity', json={'records': []}, headers=headers)
    assert sent == ['555']
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.event_id == event.event_id)).scalar_one()
        assert event.status == Event.STATUS_RESPONDED and event.body is None


def test_one_failed_expiry_notice_stops_the_sweep_calling_telegram(env, monkeypatch):
    """With Telegram down, a sweep makes one call, not one per row, and every row keeps its words (srm70)."""
    from datetime import datetime, timedelta, timezone
    from brnrd import inbox
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    for n, text in enumerate(('first kept', 'second kept')):
        assert client.post('/v1/webhooks/telegram', json=_tg_message(555, text, message_id=201 + n),
                           headers=_TG_HDR).status_code == 200
    with app.state.SessionLocal() as db:
        for event in db.execute(select(Event).where(Event.body.in_(['first kept', 'second kept']))).scalars():
            event.created_at = datetime.now(timezone.utc) - timedelta(hours=49)
        db.commit()
    calls = []

    def down(*a, **kw):
        calls.append(a)
        raise RuntimeError('telegram down')
    monkeypatch.setattr('brnrd.platforms.telegram.send_message', down)
    inbox.reset_gc_throttle()
    assert client.put('/v1/daemons/activity', json={'records': []}, headers=headers).status_code == 200
    assert len(calls) == 1
    with app.state.SessionLocal() as db:
        kept = db.execute(select(Event).where(Event.body.in_(['first kept', 'second kept']))).scalars().all()
        assert sorted(e.body for e in kept) == ['first kept', 'second kept']
        assert all(e.status == Event.STATUS_QUEUED for e in kept)


def test_loom_presence_with_disposed_closes_noted_event(env, monkeypatch):
    """`/loom/presence` with `verb=disposed` closes a held noted event and treats an unknown event as a no-op."""
    app, client, _, _ = env
    acc = _account(client)
    rid = _repo(client, acc)
    _pair_telegram(client, acc, rid)
    headers = _daemon_headers(client, acc, rid)
    # Create an event
    assert client.post('/v1/webhooks/telegram', json=_tg_message(555, 'test'),
                       headers=_TG_HDR).status_code == 200
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.body == 'test')).scalar_one()
        assert event.status == Event.STATUS_QUEUED
    # Post disposed for this event
    operations = [dict(event_id=event.event_id, verb='disposed')]
    answer = client.post('/v1/daemons/loom/presence', json=operations, headers=headers)
    assert answer.status_code == 200
    assert answer.json() == {'ok': True, 'failed': []}
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.event_id == event.event_id)).scalar_one()
        assert event.status == Event.STATUS_RESPONDED
        assert event.response_status == 'noted'
    # Post disposed again for the same event - should be a no-op
    operations = [dict(event_id=event.event_id, verb='disposed')]
    answer = client.post('/v1/daemons/loom/presence', json=operations, headers=headers)
    assert answer.status_code == 200
    assert answer.json() == {'ok': True, 'failed': []}
    # Post disposed for an unknown event - should be a no-op
    operations = [dict(event_id='unknown-event-id', verb='disposed')]
    answer = client.post('/v1/daemons/loom/presence', json=operations, headers=headers)
    assert answer.status_code == 200
    assert answer.json() == {'ok': True, 'failed': []}


def test_relay_presence_script_exits_nonzero_for_disposed_with_no_cloud_link(tmp_path):
    """A disposed op with no cloud gate exits nonzero and says the link is unavailable.

    The home is real and unpaired, so ``settings()`` succeeds and the gate is None:
    the exit is the missing link, not missing configuration.
    """
    import subprocess
    import json
    import os
    import sys
    from pathlib import Path
    home = tmp_path / 'home'
    state = tmp_path / 'state'
    (home / 'connectors' / 'relay').mkdir(parents=True)
    state.mkdir()
    script = Path(__file__).parent.parent / 'src' / 'brr' / 'loom' / 'runtime' / 'connectors' / 'relay' / 'presence'
    env = {k: v for k, v in os.environ.items() if not k.startswith('BRNRD_')}
    env.update(BRNRD_CONFIG=str(home / 'connectors' / 'relay' / 'config.json'), BRNRD_STATE=str(state))
    operations = [{'verb': 'disposed', 'letter': {'letter': 'letter:tg:42:1', 'native': 'tg:42:1'}}]
    result = subprocess.run([sys.executable, str(script)], input=json.dumps(operations),
                            text=True, capture_output=True, env=env)
    assert result.returncode == 1
    assert result.stderr == 'relay: cloud link unavailable for disposition acknowledgement\n'
    assert result.stdout == ''


def test_relay_presence_apply_with_cloud_link():
    """The relay `presence` apply function handles disposed ops successfully when a cloud link is available."""
    from brr.loom.runtime.connectors.relay.presence import apply
    from unittest.mock import MagicMock
    import tempfile
    import json
    
    # Create a temporary state directory with a config
    with tempfile.TemporaryDirectory() as tmpdir:
        state_dir = Path(tmpdir)
        config_file = state_dir / 'config.json'
        config_file.write_text(json.dumps({'gate': 'https://fake-gate.example.com', 'token': 'fake-token'}))
        mapping_file = state_dir / 'messages.json'
        # Create a mapping for the letter
        mapping = {'tg:42:1': 'event-123'}
        mapping_file.write_text(json.dumps(mapping))
        
        client = MagicMock()
        client.presence = MagicMock(return_value={'ok': True})
        
        operations = [{'verb': 'disposed', 'letter': {'letter': 'letter:tg:42:1', 'native': 'tg:42:1'}}]
        result = apply(operations, state_dir, client)
        # Should not raise an exception, should return empty list on success
        assert isinstance(result, list)
        # Verify presence was called with the disposed operation
        assert client.presence.called
        call_args = client.presence.call_args[0][0]
        assert len(call_args) == 1
        assert call_args[0]['verb'] == 'disposed'
        assert call_args[0]['event_id'] == 'event-123'
