"""Exercise the native Apple routes with local signatures and fake providers."""

import base64
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("multipart")

import httpx
import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from brnrd import create_app, oauth, terms
from brnrd.config import Settings
from brnrd.models import Account, AccountIdentity, AppleCredential, AppleRevocation, AppleSignIn, TermsAcceptance
from brnrd.platforms import apple
from brnrd.routers import apple_signin
from brnrd.routers.accounts import account_for_github_identity
from brnrd.security import hash_token

BASE = "/v1/ios/apple"
BUNDLE = "fr.hugimuni.brnrd"
TERMS_VERSION = terms.current(terms.DOC_TOS).version


@pytest.fixture
def provider(tmp_path, monkeypatch):
    issuer_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    developer_key = ec.generate_private_key(ec.SECP256R1())
    private_pem = developer_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'apple.db'}",
        public_base_url="https://brnrd.example",
        github_oauth_client_id="local-github-id",
        github_oauth_client_secret="local-github-secret",
        apple_team_id="LOCALTEAM1",
        apple_key_id="LOCALKEY01",
        apple_client_id=BUNDLE,
        apple_private_key_b64=base64.b64encode(private_pem).decode(),
        apple_token_encryption_key=Fernet.generate_key().decode(),
    )
    app = create_app(settings)
    client = TestClient(app, base_url="https://brnrd.example", follow_redirects=False)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(issuer_key.public_key(), as_dict=True)
    jwk.update(kid="local-apple", alg="RS256", use="sig")
    monkeypatch.setattr(app.state.apple_client.keys, "fetch_data", lambda: {"keys": [jwk]})
    codes = {}
    revocations = []
    statuses = iter([503, 200])

    def apple_post(url, *, data, timeout):
        assert timeout > 0
        assert data["client_id"] == BUNDLE
        assert jwt.decode(
            data["client_secret"], developer_key.public_key(), algorithms=["ES256"], audience=apple.ISSUER,
        )["iss"] == settings.apple_team_id
        request = httpx.Request("POST", url)
        if url.endswith("/auth/token"):
            token = codes.pop(data["code"])
            return httpx.Response(200, json={"id_token": token, "refresh_token": "fixture-refresh"}, request=request)
        assert url.endswith("/auth/revoke")
        assert data["token_type_hint"] == "refresh_token"
        revocations.append(data["token"] == "fixture-refresh")
        return httpx.Response(next(statuses), request=request)

    monkeypatch.setattr(apple.httpx, "post", apple_post)

    def signed_payload(*, subject="apple-user", **overrides):
        challenge = client.post(BASE + "/begin").json()
        claims = {
            "iss": apple.ISSUER, "aud": BUNDLE, "sub": subject,
            "exp": int(time.time()) + 60, "nonce": challenge["nonce"],
            **overrides,
        }
        token = jwt.encode(claims, issuer_key, algorithm="RS256", headers={"kid": "local-apple"})
        code = f"local-code-{len(codes)}"
        codes[code] = token
        return {"secret": challenge["secret"], "token": token, "code": code}

    return client, signed_payload, revocations


def start_new(client, payload):
    verified = client.post(BASE + "/verify", json=payload)
    assert verified.status_code == 200
    assert verified.json() == {"status": "choose", "terms_version": TERMS_VERSION}
    finished = client.post(BASE + "/finish", json={"secret": payload["secret"], "choice": "new", "terms_version": TERMS_VERSION})
    assert finished.status_code == 200
    return {"Authorization": "Bearer " + finished.json()["app_token"]}


def test_good_token_replay_and_second_signin(provider):
    client, signed, _ = provider
    assert client.get(BASE + "/availability").json() == {"enabled": True}
    payload = signed()
    first = start_new(client, payload)
    assert client.post(BASE + "/verify", json=payload).status_code in (409, 410)
    assert client.post(BASE + "/finish", json={"secret": payload["secret"], "choice": "new", "terms_version": TERMS_VERSION}).status_code == 410

    second = client.post(BASE + "/verify", json=signed())
    assert second.status_code == 200
    assert second.json()["status"] == "paired"
    with client.app.state.SessionLocal() as db:
        assert len(db.scalars(select(Account)).all()) == 1
        assert len(db.scalars(select(AccountIdentity)).all()) == 1
        acceptance = db.scalar(select(TermsAcceptance))
        assert acceptance.version == TERMS_VERSION
        assert acceptance.sha256 == terms.current(terms.DOC_TOS).sha256
    assert client.get("/v1/ios/computer", headers=first).json() == {"connected": False, "apple_only": True, "apple_linked": True}


@pytest.mark.parametrize("claims", [{"aud": "another.app"}, {"exp": 1}, {"nonce": "wrong"}, {"iss": "https://example.test"}])
def test_bad_claims(provider, claims):
    client, signed, _ = provider
    assert client.post(BASE + "/verify", json=signed(**claims)).status_code == 401
    with client.app.state.SessionLocal() as db:
        assert db.scalar(select(Account)) is None


def test_wrong_signing_key(provider):
    client, signed, _ = provider
    payload = signed()
    claims = jwt.decode(payload["token"], options={"verify_signature": False})
    wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    re_signed = jwt.encode(claims, wrong_key, algorithm="RS256", headers={"kid": "local-apple"})
    assert client.post(BASE + "/verify", json={**payload, "token": re_signed}).status_code == 401


def test_replay_before_finish(provider):
    client, signed, _ = provider
    payload = signed()
    assert client.post(BASE + "/verify", json=payload).status_code == 200
    assert client.post(BASE + "/verify", json=payload).status_code == 409


def test_link_requires_fresh_github_proof_and_explicit_target(provider, monkeypatch):
    client, signed, _ = provider
    github = oauth.GitHubIdentity("119", "existing")
    with client.app.state.SessionLocal() as db:
        account = account_for_github_identity(db, github)
        account_id = account.id
    monkeypatch.setattr(oauth, "resolve_identity", lambda *args, **kwargs: github)

    started = apple_signin.now()
    monkeypatch.setattr(apple_signin, "now", lambda: started)
    payload = signed(email="same-address@example.test", email_verified=True)
    monkeypatch.setattr(apple_signin, "now", lambda: started + timedelta(minutes=4))
    assert client.post(BASE + "/verify", json=payload).json() == {"status": "choose", "terms_version": TERMS_VERSION}
    request = {"secret": payload["secret"], "choice": "link", "github_account_id": account_id, "terms_version": TERMS_VERSION}
    status_request = {"secret": payload["secret"]}
    not_ready = client.post(BASE + "/link-status", json=status_request).json()
    finish_not_ready = client.post(BASE + "/finish", json=request).json()
    assert not_ready == {"ready": False}
    assert finish_not_ready == {"status": "not_ready"}

    monkeypatch.setattr(apple_signin, "now", lambda: started + timedelta(minutes=12))
    link = client.post(BASE + "/link", json=status_request).json()["url"]
    browser = TestClient(client.app, base_url="https://brnrd.example", follow_redirects=False)
    start = browser.get(link)
    assert start.status_code == 303
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    callback = browser.get("/auth/github/callback", params={"state": state, "code": "local-github-proof"})
    location = urlparse(callback.headers["location"])
    assert (location.scheme, location.netloc, location.path) == ("brnrd", "apple-link", "/ready")
    proof = parse_qs(location.query)["proof"][0]

    assert client.post(BASE + "/link-status", json=status_request).json() == not_ready
    assert client.post(BASE + "/link-status", json={**status_request, "proof": "wrong"}).json() == not_ready
    assert client.post(BASE + "/finish", json=request).json() == finish_not_ready
    assert client.post(BASE + "/finish", json={**request, "proof": "wrong"}).json() == finish_not_ready
    with client.app.state.SessionLocal() as db:
        assert {row.provider for row in db.scalars(select(AccountIdentity))} == {"github"}
        pending = db.scalar(select(AppleSignIn))
        assert pending.link_proof_hash == hash_token(proof)
        assert pending.link_proof_hash != proof

    status = client.post(BASE + "/link-status", json={**status_request, "proof": proof}).json()
    assert status == {"ready": True, "account_id": account_id, "github_login": "existing"}
    assert client.post(BASE + "/finish", json={**request, "proof": proof, "github_account_id": "other"}).status_code == 409
    assert client.post(BASE + "/finish", json={**request, "proof": proof}).status_code == 200
    assert client.post(BASE + "/finish", json={**request, "proof": proof}).status_code == 410
    with client.app.state.SessionLocal() as db:
        assert {row.account_id for row in db.scalars(select(AccountIdentity))} == {account_id}
        assert len(db.scalars(select(Account)).all()) == 1


def test_choice_has_a_new_window_after_verification(provider, monkeypatch):
    client, signed, _ = provider
    started = apple_signin.now()
    monkeypatch.setattr(apple_signin, "now", lambda: started)
    payload = signed()
    monkeypatch.setattr(apple_signin, "now", lambda: started + timedelta(minutes=4))
    verified = client.post(BASE + "/verify", json=payload)
    assert verified.json() == {"status": "choose", "terms_version": TERMS_VERSION}
    with client.app.state.SessionLocal() as db:
        assert db.scalar(select(AppleSignIn)).expires_at == started + timedelta(minutes=19)

    monkeypatch.setattr(apple_signin, "now", lambda: started + timedelta(minutes=12))
    finished = client.post(BASE + "/finish", json={
        "secret": payload["secret"], "choice": "new", "terms_version": TERMS_VERSION,
    })
    assert finished.status_code == 200
    assert finished.json()["status"] == "paired"


def test_delete_queues_revocation_and_retry_without_account_data(provider):
    client, signed, revocations = provider
    headers = start_new(client, signed())
    assert client.post("/v1/ios/account/delete", json={"confirmation": "DELETE"}, headers=headers).status_code == 204
    assert revocations == []
    assert client.get("/v1/ios/computer", headers=headers).status_code == 401
    app = client.app
    with app.state.SessionLocal() as db:
        assert db.scalar(select(Account)).deleted_at is not None
        assert db.scalar(select(AccountIdentity)) is None
        assert db.scalar(select(AppleCredential)) is None
        queued = db.scalar(select(AppleRevocation))
        assert queued is not None
        assert "fixture-refresh" not in queued.encrypted_token
    apple.retry_revocations(app.state.SessionLocal, app.state.apple_client)
    with app.state.SessionLocal() as db:
        assert db.scalar(select(AppleRevocation)) is not None
    apple.retry_revocations(app.state.SessionLocal, app.state.apple_client)
    with app.state.SessionLocal() as db:
        assert db.scalar(select(AppleRevocation)) is None
    assert revocations == [True, True]


def test_revocation_expires_even_when_apple_configuration_is_missing(provider):
    client, signed, revocations = provider
    headers = start_new(client, signed())
    assert client.post("/v1/ios/account/delete", json={"confirmation": "DELETE"}, headers=headers).status_code == 204
    factory = client.app.state.SessionLocal
    with factory() as db:
        queued = db.scalar(select(AppleRevocation))
        expected_expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=30)
        assert abs(queued.expires_at - expected_expiry) < timedelta(seconds=5)
        queued.expires_at = expected_expiry - timedelta(days=31)
        db.commit()
    apple.retry_revocations(factory, None)
    with factory() as db:
        assert db.scalar(select(AppleRevocation)) is None
    assert revocations == []


def test_apple_only_computer_pairing(provider):
    client, signed, _ = provider
    headers = start_new(client, signed())
    started = client.post("/v1/accounts/pair", json={
        "repo_full_name": "local/work", "forge": "local", "hostname": "computer",
    }).json()
    code = started["pair_code"]
    assert client.post("/v1/ios/computer", json={"code": code}).status_code == 401
    approved = client.post("/v1/ios/computer", json={"code": code}, headers=headers)
    assert approved.status_code == 200, approved.text
    polled = client.get(f"/v1/accounts/pair/{code}", params={"poll_secret": started["poll_secret"]})
    assert polled.status_code == 200
    assert polled.json()["status"] == "paired"
    assert client.post("/v1/ios/computer", json={"code": code}, headers=headers).status_code == 409


def test_partial_configuration_is_hidden_and_does_not_log_values(tmp_path, caplog):
    client = TestClient(create_app(Settings(
        database_url=f"sqlite:///{tmp_path / 'disabled.db'}", apple_key_id="unique-test-value",
    )))
    assert client.get(BASE + "/availability").json() == {"enabled": False}
    assert client.post(BASE + "/begin").status_code == 404
    assert "BRNRD_APPLE_PRIVATE_KEY_B64" in caplog.text
    assert "unique-test-value" not in caplog.text
