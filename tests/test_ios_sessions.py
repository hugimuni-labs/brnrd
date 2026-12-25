"""Exercise the iPhone handshake and push registration at their HTTP entry points."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("multipart")

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select

from _helpers import approve_pair, brnrd_account_headers, brnrd_repo_and_daemon
from brnrd import create_app
from brnrd.config import Settings
from brnrd.models import IOSDevice, Token
from brnrd.platforms import apns
from brnrd.security import hash_token


def _client(tmp_path, **overrides):
    return TestClient(create_app(Settings(
        database_url=f"sqlite:///{tmp_path / 'ios.db'}",
        public_base_url="https://brnrd.example",
        apns_key_id="test-key",
        apns_team_id="test-team",
        apns_private_key_b64="test-private-key",
        apns_topic="dev.brnrd.ios",
        **overrides,
    )))


@pytest.fixture
def client(tmp_path):
    return _client(tmp_path)


def _record_apns(monkeypatch):
    calls = []
    real_client = httpx.Client

    def fake_client(**kwargs):
        assert kwargs["http2"]
        return real_client(transport=httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200)))

    monkeypatch.setattr(apns.httpx, "Client", fake_client)
    monkeypatch.setattr(apns, "_provider_token", lambda *_: "test-provider-token")
    return calls


def _browser(client, account):
    return {"Cookie": f"{client.app.state.settings.session_cookie}={account['Authorization'][7:]}"}


def _approve(client, account):
    started = client.post("/v1/accounts/pair", json={"kind": "ios", "device_label": "Travel phone"})
    assert started.status_code == 200, started.text
    pair = started.json()
    code = pair["pair_code"]
    assert client.get(f"/v1/connect/{code}", headers=_browser(client, account)).json()["kind"] == "ios"
    approved = approve_pair(client, code, {"approve_secret": pair["approve_secret"]}, headers=account)
    assert approved.status_code == 200, approved.text
    return pair


def _poll(client, pair):
    return client.post(f"/v1/accounts/pair/{pair['pair_code']}/poll",
                       json={"poll_secret": pair["poll_secret"]})


def _signed_in(client, account):
    response = _poll(client, _approve(client, account))
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['app_token']}"}


def test_only_one_concurrent_poll_receives_the_token(client):
    pair = _approve(client, brnrd_account_headers(client.app))
    barrier = Barrier(2, timeout=5)

    def poll():
        with TestClient(client.app) as caller:
            barrier.wait()
            return _poll(caller, pair)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(poll) for _ in range(2)]
        responses = sorted((future.result(timeout=15) for future in futures), key=lambda r: r.status_code)
    issued, refused = responses
    assert (issued.status_code, refused.status_code) == (200, 409)
    raw = issued.json()["app_token"]
    assert "app_token" not in refused.json()
    with client.app.state.SessionLocal() as db:
        stored = db.scalars(select(Token).where(Token.kind == Token.KIND_IOS)).one()
        assert stored.token_hash == hash_token(raw)
        assert stored.label == "Travel phone"


@pytest.mark.parametrize("invalidate", ["revoke", "expire"])
def test_invalid_session_cannot_read_board_or_send_chat(client, invalidate):
    account = brnrd_account_headers(client.app)
    app = _signed_in(client, account)
    assert client.get("/v1/loom/index", headers=app).status_code == 404  # board absent
    if invalidate == "revoke":
        browser = _browser(client, account)
        device, = client.get("/v1/accounts/ios-sessions", headers=browser).json()
        assert device["label"] == "Travel phone"
        assert client.delete(f"/v1/accounts/ios-sessions/{device['id']}", headers=browser).status_code == 204
    else:
        with client.app.state.SessionLocal() as db:
            db.scalars(select(Token).where(Token.kind == Token.KIND_IOS)).one().expires_at = (
                datetime.now(timezone.utc) - timedelta(seconds=1)
            )
            db.commit()
    assert client.get("/v1/loom/index", headers=app).status_code == 401
    assert client.post("/v1/loom/letters", headers=app, json={"body": "Hello"}).status_code == 401


def test_the_app_web_view_reads_the_board_with_the_key_as_a_cookie(client):
    """The app's web view sends the phone's key as `brnrd_app` (BoardWeb.swift): pictures and the event stream carry
    no Authorization header. It passes where the bearer passes, and nowhere an iPhone key would not."""
    account = brnrd_account_headers(client.app)
    app = _signed_in(client, account)
    cookie = {"Cookie": f"brnrd_app={app['Authorization'][7:]}"}
    assert client.get("/v1/loom/index", headers=cookie).status_code == 404  # board absent, as with the bearer
    assert client.post("/v1/loom/letters", headers=cookie, json={}).status_code != 401
    account_key = {"Cookie": f"brnrd_app={account['Authorization'][7:]}"}
    assert client.get("/v1/loom/index", headers=account_key).status_code == 403  # an account key is not a phone
    assert client.get("/v1/accounts/ios-sessions", headers=cookie).status_code in (401, 403)  # loom routes only
    browser = _browser(client, account)
    device, = client.get("/v1/accounts/ios-sessions", headers=browser).json()
    assert client.delete(f"/v1/accounts/ios-sessions/{device['id']}", headers=browser).status_code == 204
    assert client.get("/v1/loom/index", headers=cookie).status_code == 401


def test_ios_session_is_refused_by_account_and_daemon_routes(client):
    app = _signed_in(client, brnrd_account_headers(client.app))
    assert client.post("/v1/accounts/repos", headers=app, json={"repo_full_name": "me/repo"}).status_code == 403
    assert client.get("/v1/daemons/inbox?wait=0", headers=app).status_code == 403


def test_revoked_registration_receives_no_push(client, monkeypatch):
    account, daemon, _ = brnrd_repo_and_daemon(client)
    first, second = _signed_in(client, account), _signed_in(client, account)
    for headers, token in [(first, "aa"), (second, "bb")]:
        registration = client.put("/v1/loom/ios-device", headers=headers,
                                  json={"device_token": token, "environment": "sandbox"})
        assert registration.status_code == 204, registration.text

    calls = _record_apns(monkeypatch)
    assert client.delete("/v1/loom/ios-session", headers=first).status_code == 204

    # An older relay still sends the letter's text; the server never forwards it.
    queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon,
                         json={"letter_id": "strand/letter", "body": "secret path /home/x cost 4.20",
                               "kind": "yes_no", "ref": "w-question"})
    assert queued.status_code == 202, queued.text
    assert queued.json() == {"devices": 1}
    sent, = calls
    assert str(sent.url) == "https://api.sandbox.push.apple.com/3/device/bb"
    assert b'"brnrd.yes-no"' in sent.content
    assert b"brnrd has a question" in sent.content
    assert b"secret" not in sent.content and b"4.20" not in sent.content
    with client.app.state.SessionLocal() as db:
        assert db.scalars(select(IOSDevice.device_token)).all() == ["bb"]


def test_pair_proof_and_shared_polling_limit(client):
    pending = client.post("/v1/accounts/pair", json={"kind": "ios"}).json()
    path = f"/v1/accounts/pair/{pending['pair_code']}"
    proof = pending["poll_secret"]
    assert client.post(f"{path}/poll", json={"poll_secret": "wrong"}).status_code == 401
    assert _poll(client, pending).json() == {"status": "pending"}
    for _ in range(28):
        assert client.get(path, params={"poll_secret": proof}).status_code == 404
    limited = _poll(client, pending)
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["Retry-After"]) <= 60


def test_an_expired_session_is_not_a_device(client, monkeypatch):
    account, daemon, _ = brnrd_repo_and_daemon(client)
    app = _signed_in(client, account)
    assert client.put("/v1/loom/ios-device", headers=app,
                      json={"device_token": "aa", "environment": "sandbox"}).status_code == 204
    with client.app.state.SessionLocal() as db:
        db.scalars(select(Token).where(Token.kind == Token.KIND_IOS)).one().expires_at = (
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )
        db.commit()
        # Expiry leaves the registration. The count has to ignore it anyway.
        assert db.scalars(select(IOSDevice.device_token)).all() == ["aa"]
    calls = _record_apns(monkeypatch)
    queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon,
                         json={"letter_id": "strand/letter"})
    assert (queued.status_code, queued.json()) == (202, {"devices": 0})
    assert calls == []


def test_no_iphone_means_no_push_and_says_so(client, monkeypatch):
    _, daemon, _ = brnrd_repo_and_daemon(client)
    calls = _record_apns(monkeypatch)
    queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon,
                         json={"letter_id": "strand/letter"})
    assert (queued.status_code, queued.json()) == (202, {"devices": 0})
    assert calls == []


def test_alerts_do_not_spend_the_chat_send_ceiling(tmp_path, monkeypatch):
    client = _client(tmp_path, limit_abuse_sends_per_minute=0)
    account, daemon, _ = brnrd_repo_and_daemon(client)
    app = _signed_in(client, account)
    assert client.put("/v1/loom/ios-device", headers=app,
                      json={"device_token": "aa", "environment": "sandbox"}).status_code == 204
    calls = _record_apns(monkeypatch)
    for n in range(3):
        queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon,
                             json={"letter_id": f"strand/{n}"})
        assert queued.status_code == 202, queued.text
    assert len(calls) == 3


def test_a_bad_apns_key_is_logged_not_raised(client, monkeypatch):
    from cryptography.exceptions import UnsupportedAlgorithm

    account, daemon, _ = brnrd_repo_and_daemon(client)
    app = _signed_in(client, account)
    assert client.put("/v1/loom/ios-device", headers=app,
                      json={"device_token": "aa", "environment": "sandbox"}).status_code == 204
    calls = _record_apns(monkeypatch)

    def unsupported(*_):
        raise UnsupportedAlgorithm("curve")

    monkeypatch.setattr(apns, "_provider_token", unsupported)
    queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon, json={"letter_id": "strand/1"})
    assert queued.status_code == 202, queued.text
    assert calls == []


def test_a_device_held_by_another_accounts_live_session_is_refused(client):
    ours, theirs = brnrd_account_headers(client.app), brnrd_account_headers(
        client.app, github_id="77", login="mallory", email="m@example.com")
    owner, ours_again = _signed_in(client, ours), _signed_in(client, ours)
    other = _signed_in(client, theirs)
    body = {"device_token": "cafe", "environment": "production"}
    assert client.put("/v1/loom/ios-device", headers=owner, json=body).status_code == 204
    assert client.put("/v1/loom/ios-device", headers=other, json=body).status_code == 409
    # The same account may move the device to its newer session.
    assert client.put("/v1/loom/ios-device", headers=ours_again, json=body).status_code == 204
    assert client.put("/v1/loom/ios-device", headers=other, json=body).status_code == 409
    # Revocation deletes the row; a session that merely expired leaves it, and frees it.
    with client.app.state.SessionLocal() as db:
        held = db.scalars(select(IOSDevice)).one()
        db.get(Token, held.session_id).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.put("/v1/loom/ios-device", headers=other, json=body).status_code == 204


def test_committed_board_alerts_are_deduplicated_and_account_scoped(client, monkeypatch):
    account, daemon, _ = brnrd_repo_and_daemon(client)
    other_account = brnrd_account_headers(client.app, github_id="308", email="other@example.com")
    phone, other_phone = _signed_in(client, account), _signed_in(client, other_account)
    for headers, token in [(phone, "aa"), (other_phone, "bb")]:
        result = client.put("/v1/loom/ios-device", headers=headers,
                            json={"device_token": token, "environment": "sandbox"})
        assert result.status_code == 204, result.text
    calls = _record_apns(monkeypatch)

    def publish(revision, refs):
        index = {"v": 1, "ios_alerts": {
            ref: {"kind": kind, "wish": "w-question", "thread": "inbox", "line": "private text"}
            for ref, kind in refs
        }}
        index["parts"] = {"thread/inbox": "ready"}
        payload = {
            "keys": ["index", "thread/inbox"],
            "parts": {
                "index": {"hash": revision, "part": index},
                "thread/inbox": {"hash": "ready", "part": {"id": "inbox"}},
            },
        }
        result = client.put("/v1/daemons/loom/parts", headers=daemon, json=payload)
        assert result.status_code == 200, result.text

    refs = [("w-question", "ask"), ("wish.result:delivered", "delivery")]
    publish("one", refs)
    publish("retry", refs)
    assert [str(call.url).rsplit("/", 1)[-1] for call in calls] == ["aa", "aa"]
    for request, (ref, kind) in zip(calls, refs):
        payload = json.loads(request.content)
        assert set(payload) == {"aps", "ref", "kind"}
        assert (payload["ref"], payload["kind"]) == (ref, kind)
        assert b"private text" not in request.content

    assert client.delete("/v1/loom/ios-device", headers=phone).status_code == 204
    publish("withdrawn", [("w-withdrawn", "ask")])
    assert len(calls) == 2

    assert client.put("/v1/loom/ios-device", headers=phone,
                      json={"device_token": "aa", "environment": "sandbox"}).status_code == 204
    assert client.delete("/v1/loom/ios-session", headers=phone).status_code == 204
    publish("signed-out", [("w-signed-out", "ask")])
    assert len(calls) == 2
