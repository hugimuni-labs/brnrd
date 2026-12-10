"""Exercise the iPhone handshake and push registration at their HTTP entry points."""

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


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(Settings(
        database_url=f"sqlite:///{tmp_path / 'ios.db'}",
        public_base_url="https://brnrd.example",
        apns_key_id="test-key",
        apns_team_id="test-team",
        apns_private_key_b64="test-private-key",
        apns_topic="dev.brnrd.ios",
    )))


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

    calls = []

    def fake_client(**kwargs):
        assert kwargs["http2"]
        return real_client(transport=httpx.MockTransport(record))

    def record(request):
        calls.append(request)
        return httpx.Response(200)

    real_client = httpx.Client
    monkeypatch.setattr(apns.httpx, "Client", fake_client)
    monkeypatch.setattr(apns, "_provider_token", lambda *_: "test-provider-token")
    assert client.delete("/v1/loom/ios-session", headers=first).status_code == 204

    queued = client.post("/v1/daemons/loom/ios-notifications", headers=daemon,
                         json={"letter_id": "strand/letter", "body": "One question",
                               "kind": "yes_no", "ref": "w-question"})
    assert queued.status_code == 202, queued.text
    sent, = calls
    assert str(sent.url) == "https://api.sandbox.push.apple.com/3/device/bb"
    assert b'"brnrd.yes-no"' in sent.content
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
