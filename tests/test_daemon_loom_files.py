"""Held chat bytes survive a browser reload within the activity grant."""
import hashlib
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
from brnrd import models  # noqa: E402
from test_brnrd_loom import _account, _relay_token, _repo, _signed_in
from test_brnrd_loom import client as _client  # noqa: E402

client = _client

PNG = b"\x89PNG\r\n\x1a\nheld picture"
SHA = hashlib.sha256(PNG).hexdigest()
PATH = f"/v1/daemons/loom/files/{SHA}"


def test_head_put_and_private_get(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert client.head(PATH, headers=relay).status_code == 404
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    assert client.head(PATH, headers=relay).status_code == 200
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    _signed_in(client, session)
    got = client.get(f"/v1/loom/file/{SHA}")
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert got.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert client.get("/v1/loom/file/" + SHA.upper()).status_code == 404
    _, other_session = _account(client, login="other")
    _signed_in(client, other_session)
    assert client.get(f"/v1/loom/file/{SHA}").status_code == 404


def test_file_body_checks(client):
    headers, _ = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert client.put(PATH, content=b"wrong", headers=relay).status_code == 422
    assert client.put(PATH, content=b"", headers=relay).status_code == 400
    client.app.state.settings = replace(client.app.state.settings, telegram_media_max_mb=1)
    assert client.put(PATH, content=b"x" * ((1 << 20) + 1), headers=relay).status_code == 413


@pytest.mark.parametrize("method", ["HEAD", "PUT", "PARTS"])
def test_withheld_lane_drops_files(client, method):
    headers, _ = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    with client.app.state.SessionLocal() as db:
        db.get(models.Repo, repo_id).publish_layers = "quota"
        db.commit()
    if method == "PARTS":
        got = client.put("/v1/daemons/loom/parts", json={}, headers=relay)
    else:
        got = client.request(method, PATH, content=PNG if method == "PUT" else None, headers=relay)
    assert got.status_code == 451
    with client.app.state.SessionLocal() as db:
        assert db.query(models.LoomFile).count() == 0


def test_scope_withdrawal_purges_files(client):
    from brnrd import publish_scope
    headers, _ = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    with client.app.state.SessionLocal() as db:
        publish_scope.purge_removed_scope(db, repo=db.get(models.Repo, repo_id), new_publish_layers="quota")
        db.commit()
        assert db.query(models.LoomFile).count() == 0


def test_account_deletion_drops_files(client, monkeypatch):
    from brnrd.account_deletion import delete_account
    from brnrd.config import Settings
    headers, _ = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    monkeypatch.setattr("brnrd.account_deletion.stripe_api.cancel_subscription_now", lambda *a, **k: None)
    with client.app.state.SessionLocal() as db:
        delete_account(db, Settings(stripe_api_key="sk_test"), db.query(models.Account).one())
    with client.app.state.SessionLocal() as db:
        assert db.query(models.LoomFile).count() == 0


def test_upload_keeps_newest_300_for_the_account(client):
    headers, _ = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    with client.app.state.SessionLocal() as db:
        account_id = db.get(models.Repo, repo_id).account_id
        start = datetime.now(timezone.utc) - timedelta(days=1)
        for n in range(301):
            db.add(models.LoomFile(account_id=account_id, repo_id=repo_id, sha=f"{n:064x}", mime="image/png",
                                   size=1, body=b"x", at=start + timedelta(seconds=n)))
        db.commit()
    assert client.put(PATH, content=PNG, headers=relay).status_code == 200
    with client.app.state.SessionLocal() as db:
        rows = db.query(models.LoomFile).all()
        assert len(rows) == 300
        assert {f"{n:064x}" for n in (0, 1)}.isdisjoint({r.sha for r in rows})
        assert SHA in {r.sha for r in rows}


def test_non_image_bytes_cannot_be_persisted(client):
    headers, _ = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    raw = b"<html>not a picture</html>"
    sha = hashlib.sha256(raw).hexdigest()
    path = f"/v1/daemons/loom/files/{sha}"
    assert client.put(path, content=raw, headers=relay).status_code == 415
    assert client.head(path, headers=relay).status_code == 404


def test_backfill_then_new_picture_evicts_the_oldest_conversation_picture(client, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from brr.gates import cloud
    from brr.loom.runtime.board import Pusher

    headers, _ = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    state = {"brnrd_url": "http://testserver", "token": relay["Authorization"].split(" ", 1)[1]}
    (tmp_path / "blobs").mkdir()
    rows, shas = [], []
    for n in range(301):
        raw = PNG + str(n).encode()
        sha = hashlib.sha256(raw).hexdigest()
        (tmp_path / "blobs" / sha).write_bytes(raw)
        shas.append(sha)
        rows.append({"at": f"{n:04d}", "blobs": [{"sha": sha, "mime": "image/png"}]})

    def send(method, url, **kwargs):
        return client.request(method, url.removeprefix("http://testserver"),
                              content=kwargs.get("data"), headers=kwargs["headers"])

    monkeypatch.setattr(cloud, "_send", send)
    pusher = Pusher(SimpleNamespace(home=SimpleNamespace(root=tmp_path)))
    for _ in range(15):
        pusher._sync_files(state, {"conversation/0": rows[:300]})
    assert pusher.files_sent == set(shas[:300])
    with client.app.state.SessionLocal() as db:
        oldest_upload = db.query(models.LoomFile).order_by(models.LoomFile.at).first().sha
    pusher._sync_files(state, {"conversation/0": rows})
    with client.app.state.SessionLocal() as db:
        retained = {row.sha for row in db.query(models.LoomFile).all()}
    assert set(shas[:300]) - retained == {shas[0]}
    assert oldest_upload == shas[0]
    assert retained == set(shas[1:])
