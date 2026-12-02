"""Tests for the WhatsApp Cloud API webhook ingress + response forwarding.

Mirrors ``test_brnrd_telegram.py``'s shape where the platform shape actually
matches (secret verification, enqueue-with-reply_to, response forwarding);
diverges where WhatsApp itself diverges (bare-code pairing instead of
``/start``, no group-chat authz gate, the 24h-window failure surface) — see
``routers/webhooks.py``'s WhatsApp section docstring for why.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from brnrd import create_app, ids, inbox as inbox_service  # noqa: E402
from brnrd.config import Settings  # noqa: E402
from brnrd.models import ChannelRoute, Event, Repo, TgPairCode  # noqa: E402
from brnrd.platforms import whatsapp as wa  # noqa: E402
from _helpers import approve_pair, brnrd_account_headers, repo_telegram_pair  # noqa: E402

_APP_SECRET = "whatsapp-app-secret"
_VERIFY_TOKEN = "verify-me"


@pytest.fixture()
def env(monkeypatch):
    sends: list[dict] = []

    def fake_send(token, phone_number_id, to, text, *, api_base_url=None,
                  api_version=None, reply_to_message_id=None, timeout=30.0):
        sends.append(
            {
                "token": token,
                "phone_number_id": phone_number_id,
                "to": to,
                "text": text,
                "reply_to_message_id": reply_to_message_id,
            }
        )

    monkeypatch.setattr("brnrd.platforms.whatsapp.send_message", fake_send)
    settings = Settings(
        database_url="sqlite:///:memory:",
        whatsapp_access_token="wa-token",
        whatsapp_phone_number_id="phone-1",
        whatsapp_verify_token=_VERIFY_TOKEN,
        whatsapp_app_secret=_APP_SECRET,
        inbox_long_poll_max_s=0.2,
        inbox_poll_interval_s=0.02,
    )
    app = create_app(settings)
    return app, TestClient(app), sends


def _account(client):
    return brnrd_account_headers(
        client.app, github_id="123", login="octocat", email="a@b.com"
    )


def _repo(client, headers, name="demo"):
    return client.post(
        "/v1/accounts/repos",
        json={"repo_full_name": f"Gurio/{name}"},
        headers=headers,
    ).json()["repo_id"]


def _pair_code(client, headers, repo_id):
    """Mint a pair code through the existing (telegram-flavored, but
    platform-agnostic) endpoint — ``TgPairCode`` carries no platform column,
    so the same code a WhatsApp user texts in works here too (see
    routers/webhooks.py's WhatsApp section docstring)."""
    return repo_telegram_pair(client, repo_id, headers=headers).json()["pair_code"]


def _daemon_headers(client, acc, repo_id):
    pair = client.post("/v1/accounts/pair").json()
    approve_pair(client, pair['pair_code'], {"repo_id": repo_id, "approve_secret": pair["approve_secret"]}, headers=acc)
    token = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}",
        params={"poll_secret": pair["poll_secret"]},
    ).json()["daemon_token"]
    return {"Authorization": f"Bearer {token}"}


def _sig(body: bytes, secret: str = _APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _post(client, payload: dict, *, secret: str = _APP_SECRET):
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return client.post(
        "/v1/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": _sig(raw, secret)},
    )


def _message(wa_id: str, text: str, *, message_id="wamid.1", ts=None, name="Ada"):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "1", "phone_number_id": "phone-1"},
                            "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
                            "messages": [
                                {
                                    "from": wa_id,
                                    "id": message_id,
                                    "timestamp": str(ts if ts is not None else int(time.time())),
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def _image_message(
    wa_id: str,
    *,
    media_id="media-1",
    caption: str | None = None,
    mime_type="image/jpeg",
    filename: str | None = None,
    message_id="wamid.image",
):
    payload = _message(wa_id, "", message_id=message_id)
    msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
    msg.pop("text")
    msg["type"] = "image"
    image = {"id": media_id, "mime_type": mime_type}
    if caption is not None:
        image["caption"] = caption
    if filename is not None:
        image["filename"] = filename
    msg["image"] = image
    return payload


def _status_payload(wa_id: str):
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"display_phone_number": "1", "phone_number_id": "phone-1"},
                            "statuses": [
                                {"id": "wamid.1", "status": "delivered", "recipient_id": wa_id}
                            ],
                        },
                    }
                ],
            }
        ],
    }


# ── signature + subscription verification ─────────────────────────────


def test_webhook_rejects_bad_signature(env):
    _, client, _ = env
    raw = json.dumps(_message("15551234567", "hi")).encode("utf-8")
    r = client.post(
        "/v1/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=nope"},
    )
    assert r.status_code == 403


def test_webhook_audit_names_rejection_without_sender_or_body(env, caplog):
    _, client, _ = env
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    sender = "15551234567"
    body = "private pairing attempt"
    raw = json.dumps(_message(sender, body)).encode("utf-8")
    r = client.post(
        "/v1/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=nope"},
    )
    assert r.status_code == 403
    audit = "\n".join(record.getMessage() for record in caplog.records)
    assert "stage=received" in audit
    assert "stage=rejected reason=bad_signature" in audit
    assert sender not in audit
    assert body not in audit
    assert len(set(re.findall(r"trace=([0-9a-f]{8})", audit))) == 1


def test_webhook_rejects_missing_signature(env):
    _, client, _ = env
    r = client.post("/v1/webhooks/whatsapp", json=_message("15551234567", "hi"))
    assert r.status_code == 403


def test_hub_challenge_echoed_on_valid_verify_token(env):
    _, client, _ = env
    r = client.get(
        "/v1/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": _VERIFY_TOKEN, "hub.challenge": "12345"},
    )
    assert r.status_code == 200
    assert r.text == "12345"


def test_hub_challenge_rejected_on_wrong_verify_token(env):
    _, client, _ = env
    r = client.get(
        "/v1/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "12345"},
    )
    assert r.status_code == 403


def test_hub_challenge_rejected_without_subscribe_mode(env):
    _, client, _ = env
    r = client.get(
        "/v1/webhooks/whatsapp",
        params={"hub.mode": "unsubscribe", "hub.verify_token": _VERIFY_TOKEN, "hub.challenge": "12345"},
    )
    assert r.status_code == 403


# ── pairing (bare code, no /start convention) ─────────────────────────


def test_pair_code_binds_chat_and_confirms(env):
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc, name="myrepo")
    code = _pair_code(client, acc, rid)

    r = _post(client, _message("15551234567", code))
    assert r.status_code == 200

    with app.state.SessionLocal() as db:
        route = db.execute(
            select(ChannelRoute).where(
                ChannelRoute.platform == "whatsapp", ChannelRoute.channel_id == "15551234567"
            )
        ).scalar_one()
        assert route.repo_id == rid
        assert route.paired_principal_id == "15551234567"

    # The live failure was not transport: this same route accepted work.
    # It was representation after a fresh page fetch. Exercise that reader,
    # not only the immediate pairing reply that already looked correct.
    client.cookies.set("brnrd_session", acc["Authorization"].removeprefix("Bearer "))
    dashboard = client.get("/v1/dashboard/repos").json()
    whatsapp = next(
        door for door in dashboard["messenger_doors"] if door["platform"] == "whatsapp"
    )
    assert whatsapp["paired"] is True
    assert whatsapp["paired_count"] == 1
    paired_chats = client.get("/v1/dashboard/paired-chats").json()["paired_chats"]
    assert [(chat["platform"], chat["principal_display"]) for chat in paired_chats] == [
        ("whatsapp", "Ada")
    ]
    assert len(sends) == 1
    assert sends[0]["to"] == "15551234567"
    assert "myrepo" in sends[0]["text"]


def test_legacy_tg_prefixed_code_still_pairs(env):
    """#1237 migration window: `ids.tg_pair_code` no longer mints the `TG-`
    shape (moved to `PK-`), but a code minted before the flip must still
    pair until it naturally expires — `_WA_PAIR_CODE_RE` accepts both.
    Inserted directly since the mint itself can't produce this shape
    anymore."""
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc, name="myrepo")
    with app.state.SessionLocal() as db:
        repo = db.get(Repo, rid)
        code = "TG-LEGA"
        db.add(
            TgPairCode(
                id=ids.tg_pair_code_id(),
                code=code,
                account_id=repo.account_id,
                repo_id=rid,
                expires_at=datetime.now(timezone.utc) + timedelta(seconds=600),
            )
        )
        db.commit()

    r = _post(client, _message("15551234567", code))
    assert r.status_code == 200

    with app.state.SessionLocal() as db:
        route = db.execute(
            select(ChannelRoute).where(
                ChannelRoute.platform == "whatsapp", ChannelRoute.channel_id == "15551234567"
            )
        ).scalar_one()
        assert route.repo_id == rid
    assert len(sends) == 1
    assert "myrepo" in sends[0]["text"]


def test_pairing_audit_joins_decisions_without_sender_or_code(env, caplog):
    _, client, _ = env
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    acc = _account(client)
    rid = _repo(client, acc)
    code = _pair_code(client, acc, rid)
    sender = "15551234567"

    r = _post(client, _message(sender, code))

    assert r.status_code == 200
    audit = "\n".join(record.getMessage() for record in caplog.records)
    for stage in ("received", "message_parsed", "pair_attempt", "paired"):
        assert f"stage={stage}" in audit
    assert sender not in audit
    assert code not in audit
    assert len(set(re.findall(r"trace=([0-9a-f]{8})", audit))) == 1


def test_pair_code_is_case_insensitive_and_whitespace_tolerant(env):
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc)
    code = _pair_code(client, acc, rid)

    r = _post(client, _message("15551234567", f"  {code.lower()}  "))
    assert r.status_code == 200
    with app.state.SessionLocal() as db:
        assert db.execute(select(ChannelRoute)).scalars().all()[0].repo_id == rid


def test_invalid_pair_code_shaped_text_is_not_treated_as_pairing(env):
    """Only the exact PK-XXXX (or legacy TG-XXXX, #1237 migration window)
    shape is a pairing attempt — an unpaired chat's ordinary message gets
    the unpaired-setup reply, not "invalid pair code" (which would leak
    that the format is being probed)."""
    app, client, sends = env
    r = _post(client, _message("15551234567", "hello there"))
    assert r.status_code == 200
    with app.state.SessionLocal() as db:
        assert db.execute(select(Event)).scalars().all() == []
    assert len(sends) == 1
    assert "not paired" in sends[0]["text"]


def test_pair_code_from_wrong_platform_family_is_not_consumed(env):
    """A BR- device-pair code (unrelated flow) never matches the WhatsApp
    pairing shape, so texting one behaves like any other unpaired message."""
    app, client, sends = env
    r = _post(client, _message("15551234567", "BR-AAAA"))
    assert r.status_code == 200
    with app.state.SessionLocal() as db:
        assert db.execute(select(ChannelRoute)).scalars().all() == []
    assert "not paired" in sends[0]["text"]


def test_unknown_shaped_code_reports_invalid(env):
    _, client, sends = env
    r = _post(client, _message("15551234567", "TG-ZZZZ"))
    assert r.status_code == 200
    assert sends and "Invalid or expired" in sends[0]["text"]


def test_expired_pair_code_names_the_retry_command(env):
    """#1282 — same fix as the Telegram `/start` path: a code that genuinely
    existed and expired (600s TTL) gets a specific, actionable message
    instead of the generic "Invalid or expired pair code." text."""
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc)
    code = _pair_code(client, acc, rid)
    with app.state.SessionLocal() as db:
        pc = db.execute(select(TgPairCode).where(TgPairCode.code == code)).scalar_one()
        pc.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    r = _post(client, _message("15551234567", code))
    assert r.status_code == 200
    assert sends
    assert "expired" in sends[0]["text"]
    assert "account connect" in sends[0]["text"]
    assert sends[0]["text"] != "Invalid or expired pair code."


# ── enqueue + response forwarding ──────────────────────────────────────


def _bound_wa_event(app, client, sends, *, message_id="wamid.42", text="do the thing"):
    acc = _account(client)
    rid = _repo(client, acc)
    code = _pair_code(client, acc, rid)
    _post(client, _message("15551234567", code))
    sends.clear()
    r = _post(client, _message("15551234567", text, message_id=message_id))
    assert r.status_code == 200
    return acc, rid


def test_bound_chat_message_enqueues_with_reply_to(env):
    app, client, sends = env
    acc, rid = _bound_wa_event(app, client, sends, message_id="wamid.42")

    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.source == "whatsapp")).scalar_one()
        assert event.repo_id == rid
        assert event.body == "do the thing"
        assert inbox_service.reply_to_of(event) == {
            "platform": "whatsapp",
            "chat_id": "15551234567",
            "message_id": "wamid.42",
        }


def test_unbound_chat_gets_setup_error(env):
    _, client, sends = env
    r = _post(client, _message("15559998888", "help me out"))
    assert r.status_code == 200
    assert len(sends) == 1
    assert sends[0]["to"] == "15559998888"
    assert "not paired" in sends[0]["text"]


def test_status_receipt_is_never_a_trigger(env):
    """A delivery/read status update for our own outbound send carries no
    ``messages`` array — never enqueued, never replied to."""
    app, client, sends = env
    r = _post(client, _status_payload("15551234567"))
    assert r.status_code == 200
    with app.state.SessionLocal() as db:
        assert db.execute(select(Event)).scalars().all() == []
    assert sends == []


def test_parse_image_builds_safe_pointer_and_caption():
    parsed = wa.parse_update(
        _image_message(
            "15551234567",
            caption="look here",
            mime_type="image/png",
            filename="../../unsafe holiday.png",
        )
    )
    assert parsed is not None
    assert parsed.text == "look here"
    assert parsed.attachments == [
        {
            "platform": "whatsapp",
            "media_id": "media-1",
            "filename": "unsafe_holiday.png",
            "mime_type": "image/png",
            "kind": "image",
        }
    ]


def test_captionless_image_enqueues_attachment_pointer(env):
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc)
    code = _pair_code(client, acc, rid)
    _post(client, _message("15551234567", code))
    sends.clear()

    r = _post(client, _image_message("15551234567", message_id="wamid.9"))
    assert r.status_code == 200
    assert sends == []
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.source == "whatsapp")).scalar_one()
        assert event.body == ""
        assert inbox_service.attachments_of(event)[0]["media_id"] == "media-1"


def test_captioned_image_enqueues_body_and_attachment(env):
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc)
    _post(client, _message("15551234567", _pair_code(client, acc, rid)))
    sends.clear()
    _post(client, _image_message("15551234567", caption="inspect this"))
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.source == "whatsapp")).scalar_one()
        assert event.body == "inspect this"
        assert len(inbox_service.attachments_of(event)) == 1


def test_image_attachment_count_participates_in_admission_limit(env):
    app, client, sends = env
    app.state.settings = replace(app.state.settings, limit_max_event_attachments=0)
    acc = _account(client)
    rid = _repo(client, acc)
    _post(client, _message("15551234567", _pair_code(client, acc, rid)))
    sends.clear()
    _post(client, _image_message("15551234567"))
    assert sends and "Too many attachments" in sends[0]["text"]
    with app.state.SessionLocal() as db:
        assert db.execute(select(Event)).scalars().all() == []


def test_unsupported_media_keeps_not_ingested_annotation(env):
    app, client, sends = env
    acc = _account(client)
    rid = _repo(client, acc)
    _post(client, _message("15551234567", _pair_code(client, acc, rid)))
    sends.clear()
    payload = _message("15551234567", "")
    msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
    msg["type"] = "video"
    msg["video"] = {"id": "video-1", "caption": "describe it"}
    msg.pop("text")
    _post(client, payload)
    assert sends == []
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.source == "whatsapp")).scalar_one()
        assert event.body == (
            "describe it\n\n"
            "[attached media not ingested — brnrd received the text only]"
        )


def test_response_is_forwarded_back_to_whatsapp(env):
    app, client, sends = env
    acc, rid = _bound_wa_event(app, client, sends, message_id="wamid.77")
    with app.state.SessionLocal() as db:
        event_id = db.execute(
            select(Event).where(Event.source == "whatsapp")
        ).scalar_one().event_id

    dmn = _daemon_headers(client, acc, rid)
    resp = client.post(
        "/v1/daemons/responses",
        json={"event_id": event_id, "body_markdown": "here is your answer", "status": "done"},
        headers=dmn,
    )
    assert resp.status_code == 200

    assert len(sends) == 1
    assert sends[0]["to"] == "15551234567"
    assert sends[0]["text"] == "here is your answer"
    assert sends[0]["reply_to_message_id"] == "wamid.77"


# ── inbound image read-through proxy ─────────────────────────────────


def _bound_wa_image_event(app, client, sends):
    acc = _account(client)
    rid = _repo(client, acc)
    _post(client, _message("15551234567", _pair_code(client, acc, rid)))
    sends.clear()
    _post(client, _image_message("15551234567", mime_type="image/png"))
    dmn = _daemon_headers(client, acc, rid)
    event = client.get(
        "/v1/daemons/inbox", params={"since": 0, "wait": 0}, headers=dmn
    ).json()["events"][0]
    return acc, rid, dmn, event


def test_whatsapp_attachment_proxy_fetches_with_meta_token(env, monkeypatch):
    app, client, sends = env
    calls: list[tuple] = []

    def resolve(token, media_id, **kwargs):
        calls.append(("resolve", token, media_id, kwargs["api_version"]))
        return {
            "url": "https://lookaside.facebook.test/media",
            "mime_type": "image/png",
            "file_size": 4,
        }

    def fetch(token, url, *, max_bytes, timeout=60.0):
        calls.append(("fetch", token, url, max_bytes))
        return b"PNG!"

    monkeypatch.setattr(wa, "resolve_media", resolve)
    monkeypatch.setattr(wa, "fetch_media_bytes", fetch)
    _, _, dmn, event = _bound_wa_image_event(app, client, sends)
    url = f"/v1/daemons/events/{event['event_id']}/attachments/0"
    r = client.get(url, headers=dmn)
    assert r.status_code == 200
    assert r.content == b"PNG!"
    assert r.headers["content-type"].startswith("image/png")
    assert calls == [
        ("resolve", "wa-token", "media-1", "v22.0"),
        ("fetch", "wa-token", "https://lookaside.facebook.test/media", 10 * 1024 * 1024),
    ]
    assert client.get(url).status_code == 401


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (wa.MediaNotFound("gone"), 404),
        (wa.MediaTooLarge("large"), 413),
        (RuntimeError("token=must-not-leak"), 502),
    ],
)
def test_whatsapp_attachment_proxy_maps_fetch_failures(env, monkeypatch, failure, expected):
    app, client, sends = env
    monkeypatch.setattr(
        wa,
        "resolve_media",
        lambda *a, **k: {"url": "https://lookaside.facebook.test/media"},
    )

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(wa, "fetch_media_bytes", fail)
    _, _, dmn, event = _bound_wa_image_event(app, client, sends)
    r = client.get(
        f"/v1/daemons/events/{event['event_id']}/attachments/0", headers=dmn
    )
    assert r.status_code == expected
    assert "must-not-leak" not in r.text


def test_whatsapp_attachment_proxy_rejects_declared_size_before_fetch(env, monkeypatch):
    app, client, sends = env
    fetched: list[bool] = []
    monkeypatch.setattr(
        wa,
        "resolve_media",
        lambda *a, **k: {
            "url": "https://lookaside.facebook.test/media",
            "file_size": 11 * 1024 * 1024,
        },
    )
    monkeypatch.setattr(wa, "fetch_media_bytes", lambda *a, **k: fetched.append(True))
    _, _, dmn, event = _bound_wa_image_event(app, client, sends)
    r = client.get(
        f"/v1/daemons/events/{event['event_id']}/attachments/0", headers=dmn
    )
    assert r.status_code == 413
    assert fetched == []


def test_whatsapp_attachment_proxy_is_503_without_configuration(env, monkeypatch):
    app, client, sends = env
    _, _, dmn, event = _bound_wa_image_event(app, client, sends)
    app.state.settings = replace(app.state.settings, whatsapp_access_token="")
    r = client.get(
        f"/v1/daemons/events/{event['event_id']}/attachments/0", headers=dmn
    )
    assert r.status_code == 503


# ── card relay ────────────────────────────────────────────────────────


def test_card_relay_sends_one_threaded_notice_then_keeps_its_receipt(env, monkeypatch):
    """WhatsApp cannot edit sent messages: create once, then acknowledge
    later card lifecycle calls without adding another chat message."""
    app, client, sends = env
    acc, rid = _bound_wa_event(app, client, sends, message_id="wamid.source")
    with app.state.SessionLocal() as db:
        event_id = db.execute(
            select(Event).where(Event.source == "whatsapp")
        ).scalar_one().event_id

    original_send = wa.send_message

    def send_with_receipt(*args, **kwargs):
        original_send(*args, **kwargs)
        return "wamid.card"

    monkeypatch.setattr("brnrd.platforms.whatsapp.send_message", send_with_receipt)
    dmn = _daemon_headers(client, acc, rid)

    created = client.post(
        "/v1/daemons/card",
        json={"event_id": event_id, "text": "⏳ working"},
        headers=dmn,
    )
    assert created.status_code == 200, created.text
    assert created.json()["message_id"] == "wamid.card"
    assert sends == [{
        "token": "wa-token",
        "phone_number_id": "phone-1",
        "to": "15551234567",
        "text": "⏳ working",
        "reply_to_message_id": "wamid.source",
    }]

    later = client.post(
        "/v1/daemons/card",
        json={
            "event_id": event_id,
            "text": "done",
            "message_id": "wamid.card",
        },
        headers=dmn,
    )
    assert later.status_code == 200
    assert later.json()["message_id"] == "wamid.card"
    assert len(sends) == 1


@pytest.mark.parametrize(
    ("failure", "detail"),
    [
        (wa.WindowClosed("outside 24h window — template messages not yet supported"), "outside 24h window"),
        (RuntimeError("token secret-value rejected"), "whatsapp card relay failed"),
    ],
)
def test_card_relay_failure_is_honest_and_does_not_close_event(env, monkeypatch, failure, detail):
    app, client, sends = env
    acc, rid = _bound_wa_event(app, client, sends)
    with app.state.SessionLocal() as db:
        event_id = db.execute(
            select(Event).where(Event.source == "whatsapp")
        ).scalar_one().event_id

    monkeypatch.setattr(
        "brnrd.platforms.whatsapp.send_message",
        lambda *a, **k: (_ for _ in ()).throw(failure),
    )
    response = client.post(
        "/v1/daemons/card",
        json={"event_id": event_id, "text": "working"},
        headers=_daemon_headers(client, acc, rid),
    )
    assert response.status_code == 502
    assert detail in response.json()["detail"]
    assert "secret-value" not in response.json()["detail"]
    with app.state.SessionLocal() as db:
        event = db.execute(select(Event).where(Event.event_id == event_id)).scalar_one()
        assert event.status == Event.STATUS_QUEUED


def test_send_message_returns_meta_message_id(monkeypatch):
    class _Resp:
        status_code = 200
        content = b"1"

        def json(self):
            return {"messages": [{"id": "wamid.stable"}]}

    monkeypatch.setattr(wa.httpx, "post", lambda *a, **k: _Resp())
    assert wa.send_message("tok", "phone-1", "1555", "hi") == "wamid.stable"


# ── the 24h customer-service window ────────────────────────────────────


def test_send_message_raises_window_closed_on_error_code_131047(monkeypatch):
    class _Resp:
        status_code = 470

        def __init__(self):
            self.content = b"1"

        def json(self):
            return {"error": {"code": 131047, "message": "Re-engagement message"}}

    monkeypatch.setattr(wa.httpx, "post", lambda *a, **k: _Resp())
    with pytest.raises(wa.WindowClosed, match="outside 24h window"):
        wa.send_message("tok", "phone-1", "1555", "hi")


def test_send_message_raises_plain_runtime_error_for_other_failures(monkeypatch):
    class _Resp:
        status_code = 400

        def __init__(self):
            self.content = b"1"

        def json(self):
            return {"error": {"code": 100, "message": "Invalid parameter"}}

    monkeypatch.setattr(wa.httpx, "post", lambda *a, **k: _Resp())
    with pytest.raises(RuntimeError) as exc_info:
        wa.send_message("tok", "phone-1", "1555", "hi")
    assert not isinstance(exc_info.value, wa.WindowClosed)


def test_window_closed_delivery_failure_surfaces_a_clear_message_and_keeps_event_queued(env, monkeypatch):
    """The 24h-window failure rides the same delivery-health channel every
    forwarder failure does (``DeliveryError`` -> 502): the daemon sees an
    honest, distinct message instead of a generic transport error, and the
    event stays queued/retriable exactly like any other forward failure
    (see test_brnrd_inbox.test_delivery_failure_keeps_event_queued_then_recovers)."""
    app, client, sends = env
    acc, rid = _bound_wa_event(app, client, sends, message_id="wamid.5")
    with app.state.SessionLocal() as db:
        event_id = db.execute(
            select(Event).where(Event.source == "whatsapp")
        ).scalar_one().event_id

    def blow_up(*a, **k):
        raise wa.WindowClosed("outside 24h window — template messages not yet supported")

    monkeypatch.setattr("brnrd.platforms.whatsapp.send_message", blow_up)
    dmn = _daemon_headers(client, acc, rid)
    resp = client.post(
        "/v1/daemons/responses",
        json={"event_id": event_id, "body_markdown": "answer", "status": "done"},
        headers=dmn,
    )
    assert resp.status_code == 502
    assert "outside 24h window" in resp.json()["detail"]

    with app.state.SessionLocal() as db:
        row = db.execute(select(Event).where(Event.event_id == event_id)).scalar_one()
        assert row.status == Event.STATUS_QUEUED
        assert row.body == "do the thing"  # the original task body, untouched


# ── parse_update shape ────────────────────────────────────────────────


def test_parse_update_ignores_status_only_payload():
    assert wa.parse_update(_status_payload("155")) is None


def test_parse_update_normalizes_text_message():
    parsed = wa.parse_update(_message("15551234567", "hello", message_id="wamid.9", name="Bob"))
    assert parsed is not None
    assert parsed.chat_id == "15551234567"
    assert parsed.user_id == "15551234567"
    assert parsed.text == "hello"
    assert parsed.message_id == "wamid.9"
    assert parsed.user == "Bob"
    assert parsed.has_media is False


def test_parse_update_flags_media_types_without_text():
    payload = _message("15551234567", "", message_id="wamid.9")
    msg = payload["entry"][0]["changes"][0]["value"]["messages"][0]
    del msg["text"]
    msg["type"] = "image"
    msg["image"] = {"id": "media-1"}
    parsed = wa.parse_update(payload)
    assert parsed is not None
    assert parsed.has_media is True
    assert parsed.text == ""


# ── #1457: account-level codes on the WhatsApp lane ───────────────────


def _account_session(client, headers):
    token = headers["Authorization"].removeprefix("Bearer ")
    client.cookies.set("brnrd_session", token)


def test_account_code_pairs_without_a_repo_and_resolves_later(env):
    """The account-level branch, WhatsApp shape: a repo-less code binds the
    chat to the account (route.repo_id NULL); once a repo exists, a message
    resolves to it at message time."""
    app, client, sends = env
    headers = _account(client)
    _account_session(client, headers)
    code = client.post("/v1/dashboard/telegram-pair").json()["pair_code"]

    _post(client, _message("15550001111", code))
    with app.state.SessionLocal() as db:
        route = db.execute(
            select(ChannelRoute).where(ChannelRoute.platform == "whatsapp")
        ).scalar_one()
        assert route.repo_id is None
    # #1464 — names the bound GitHub login too, same rule as Telegram.
    assert "Paired with octocat's brnrd account" in sends[-1]["text"]

    # No repos yet: the drop is spoken, not silent — and nothing queues.
    _post(client, _message("15550001111", "do the thing", message_id="wamid.t2"))
    with app.state.SessionLocal() as db:
        assert list(db.execute(select(Event)).scalars()) == []
    assert sends[-1]["text"].startswith("brnrd · automatic notice\n")
    assert "This message was not queued." in sends[-1]["text"]

    # A repo appears; the same route now resolves without re-pairing.
    repo_id = _repo(client, headers, "late")
    _post(client, _message("15550001111", "now do it", message_id="wamid.t3"))
    with app.state.SessionLocal() as db:
        events = list(db.execute(select(Event)).scalars())
        assert [e.repo_id for e in events] == [repo_id]
