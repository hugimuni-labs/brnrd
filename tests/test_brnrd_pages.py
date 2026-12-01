"""Cloud pages: the capability URL, the cap, and the activity lane."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")

from fastapi.testclient import TestClient  # noqa: E402

from brnrd import create_app  # noqa: E402
from brnrd.config import Settings  # noqa: E402
from brnrd.inbox import CapturingForwarder  # noqa: E402
from brnrd.models import Account, LivePage  # noqa: E402
from brnrd.routers.pages import PAGE_ACCOUNT_CAP, declared_over_cap  # noqa: E402
from brr.loom.runtime.pages import PAGE_MAX, page_headers  # noqa: E402
from test_brnrd_loom import _account, _relay_token, _repo  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'brnrd-test.db'}",
        inbox_long_poll_max_s=0.5,
        inbox_poll_interval_s=0.02,
    )
    return TestClient(create_app(settings, forwarder=CapturingForwarder()))


def _put(client, relay, token, body, *, name="drawing", content_type="text/html; charset=utf-8", sha=None):
    raw = body if isinstance(body, bytes) else body
    digest = sha if sha is not None else hashlib.sha256(raw if isinstance(raw, bytes) else b"").hexdigest()
    headers = {**relay, "Content-Type": content_type, "X-Page-Name": name, "X-Page-Sha": digest}
    return client.put(f"/v1/daemons/pages/{token}", content=raw, headers=headers)


def _token():
    return secrets.token_urlsafe(32)


def test_declared_length_over_the_cap_is_refused():
    assert declared_over_cap(str(PAGE_MAX + 1))
    assert declared_over_cap("-1")
    assert declared_over_cap("nope")
    assert not declared_over_cap(str(PAGE_MAX))
    assert not declared_over_cap(None)


def test_get_sends_the_page_headers_and_a_miss_is_not_the_shell(client):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    body = b"<html><p>live</p></html>"
    put = _put(client, relay, token, body)
    assert put.status_code == 200, put.text
    got = client.get(f"/p/{token}")
    assert got.status_code == 200
    assert got.content == body
    for key, value in page_headers():
        assert got.headers[key.lower()] == value
    miss = client.get("/p/" + "a" * 43)
    assert miss.status_code == 404
    assert miss.content == b"not found"
    assert b"<html" not in miss.content


def test_republish_replaces_the_bytes_and_revoke_and_expiry_are_404(client):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    assert _put(client, relay, token, b"<html><p>one</p></html>").status_code == 200
    assert _put(client, relay, token, b"<html><p>two</p></html>").status_code == 200
    assert client.get(f"/p/{token}").content == b"<html><p>two</p></html>"
    gone = client.delete(f"/v1/daemons/pages/{token}", headers=relay)
    assert gone.status_code == 204
    assert client.get(f"/p/{token}").status_code == 404

    assert _put(client, relay, token, b"<html><p>back</p></html>").status_code == 200
    with client.app.state.SessionLocal() as db:
        row = db.get(LivePage, token)
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    assert client.get(f"/p/{token}").status_code == 404


def test_the_cloud_refuses_a_non_html_and_an_over_cap_body(client):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    plain = _put(client, relay, token, b"<html></html>", content_type="text/plain")
    assert plain.status_code == 415
    over = _put(client, relay, token, b"x" * (PAGE_MAX + 1))
    assert over.status_code == 413
    short = client.put(
        f"/v1/daemons/pages/{token}",
        content=iter([b"x" * PAGE_MAX, b"y"]),
        headers={**relay, "Content-Type": "text/html", "X-Page-Name": "drawing",
                 "X-Page-Sha": "ab" * 32},
    )
    assert short.status_code == 413
    assert client.get(f"/p/{token}").status_code == 404


def test_a_withheld_lane_drops_the_page_and_another_account_cannot_take_the_token(client):
    from brnrd import publish_scope
    from brnrd.models import Repo

    headers, _session = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    token = _token()
    assert _put(client, relay, token, b"<html><p>one</p></html>").status_code == 200
    other_headers, _s = _account(client, login="other")
    other = _relay_token(client, other_headers, _repo(client, other_headers, name="other"))
    stolen = _put(client, other, token, b"<html><p>no</p></html>")
    assert stolen.status_code == 404
    assert client.get(f"/p/{token}").content == b"<html><p>one</p></html>"

    with client.app.state.SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        publish_scope.purge_removed_scope(db, repo=repo, new_publish_layers="quota")
        repo.publish_layers = "quota"
        db.commit()
    withheld = _put(client, relay, token, b"<html><p>two</p></html>")
    assert withheld.status_code == 451
    assert client.get(f"/p/{token}").status_code == 404


def test_deleting_the_account_deletes_the_page(client, monkeypatch):
    from brnrd.account_deletion import delete_account

    _account(client)
    monkeypatch.setattr("brnrd.account_deletion.stripe_api.cancel_subscription_now", lambda *a, **k: None)
    with client.app.state.SessionLocal() as db:
        account = db.query(Account).one()
        db.add(LivePage(
            token="a" * 43, account_id=account.id, repo_id=None, name="drawing", sha="ab" * 32,
            body=b"<html></html>", expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
        db.commit()
        account = db.get(Account, account.id)
        delete_account(db, Settings(stripe_api_key="sk_test"), account)
    with client.app.state.SessionLocal() as db:
        assert db.query(LivePage).count() == 0


def test_an_account_holds_100_pages_and_an_expired_row_is_dropped(client):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    with client.app.state.SessionLocal() as db:
        account_id = db.query(Account).one().id
        for i in range(PAGE_ACCOUNT_CAP):
            db.add(LivePage(
                token=f"{i:043d}", account_id=account_id, repo_id=None, name="drawing",
                sha="ab" * 32, body=b"<html></html>",
                expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
        db.commit()
    extra = "z" * 43
    refused = _put(client, relay, extra, b"<html><p>no</p></html>")
    assert refused.status_code == 413
    assert refused.json()["detail"] == f"an account holds at most {PAGE_ACCOUNT_CAP} live pages"
    # Replacing a token this account holds is not a new page.
    assert _put(client, relay, f"{0:043d}", b"<html><p>same</p></html>").status_code == 200
    with client.app.state.SessionLocal() as db:
        row = db.get(LivePage, f"{1:043d}")
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    # The next PUT drops the expired row, then accepts the new token.
    assert _put(client, relay, extra, b"<html><p>yes</p></html>").status_code == 200
    with client.app.state.SessionLocal() as db:
        assert db.get(LivePage, f"{1:043d}") is None
        row = db.get(LivePage, extra)
        assert row is not None
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    assert client.get(f"/p/{extra}").status_code == 404
    with client.app.state.SessionLocal() as db:
        assert db.get(LivePage, extra) is None


def test_drop_expired_selects_the_token_and_the_date():
    """The expiry scan names token and expires_at. It does not load the body."""
    from sqlalchemy.dialects import sqlite

    from brnrd.routers.pages import drop_expired

    seen = []

    class _Rows:
        def all(self):
            return []

    class _Db:
        def execute(self, stmt):
            seen.append(stmt)
            return _Rows()

    drop_expired(_Db(), "acc_1")
    assert len(seen) == 1
    assert [column.name for column in seen[0].selected_columns] == ["token", "expires_at"]
    sql = str(seen[0].compile(dialect=sqlite.dialect()))
    assert "body" not in sql


def test_the_hourly_sweep_deletes_an_expired_page_nobody_opens(client):
    """An account that stopped publishing: nothing but the sweep reaches its rows."""
    from brnrd import inbox

    _account(client)
    now = datetime.now(timezone.utc)
    with client.app.state.SessionLocal() as db:
        account = db.query(Account).one()
        for token, days in (("d" * 43, -1), ("l" * 43, 1)):
            db.add(LivePage(
                token=token, account_id=account.id, repo_id=None, name="drawing", sha="ab" * 32,
                body=b"<html></html>", expires_at=now + timedelta(days=days)))
        db.commit()
        inbox.gc_events(db, now=now, force=True)
    with client.app.state.SessionLocal() as db:
        assert [row.token for row in db.query(LivePage).all()] == ["l" * 43]


# --- opening a link is bounded -------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture()
def bounded(tmp_path, monkeypatch):
    """A client with tight page bounds (3 per token, 10 across all) and a clock the test turns."""
    from brnrd import limits

    clock = _Clock()
    monkeypatch.setattr(limits, "CEILING", limits.Ceiling(clock=clock))
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'brnrd-bound.db'}",
        inbox_long_poll_max_s=0.5,
        inbox_poll_interval_s=0.02,
        limit_abuse_page_token_per_minute=3,
        limit_abuse_page_global_per_minute=10,
    )
    test_client = TestClient(create_app(settings, forwarder=CapturingForwarder()))
    test_client.clock = clock
    return test_client


def _publish(client, body=b"<html><p>live</p></html>"):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    assert _put(client, relay, token, body).status_code == 200
    return token, relay


class _Reads:
    """Counts the database reads a request makes through the session."""

    def __init__(self, monkeypatch) -> None:
        from sqlalchemy.orm import Session

        self.count = 0
        for name in ("get", "execute", "query", "delete"):
            real = getattr(Session, name)

            def wrapped(session, *args, _real=real, **kwargs):
                self.count += 1
                return _real(session, *args, **kwargs)

            monkeypatch.setattr(Session, name, wrapped)


def test_the_31st_open_in_a_window_is_429_with_retry_after_and_no_read(tmp_path, monkeypatch):
    from brnrd import limits

    monkeypatch.setattr(limits, "CEILING", limits.Ceiling(clock=_Clock()))
    client = TestClient(create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'thirty.db'}"), forwarder=CapturingForwarder()))
    token, _relay = _publish(client)
    for i in range(30):
        assert client.get(f"/p/{token}").status_code == 200, i
    reads = _Reads(monkeypatch)
    refused = client.get(f"/p/{token}")
    assert refused.status_code == 429
    assert refused.content == b"too many requests"
    assert refused.headers["content-type"].startswith("text/plain")
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert token.encode() not in refused.content
    assert reads.count == 0


def test_the_window_turns_and_the_page_opens_with_its_own_headers(bounded):
    token, _relay = _publish(bounded)
    for _ in range(3):
        assert bounded.get(f"/p/{token}").status_code == 200
    assert bounded.get(f"/p/{token}").status_code == 429
    bounded.clock.now += 61
    again = bounded.get(f"/p/{token}")
    assert again.status_code == 200
    assert again.content == b"<html><p>live</p></html>"
    for key, value in page_headers():
        assert again.headers[key.lower()] == value


def test_another_token_is_not_held_by_a_bound_on_this_one(bounded):
    first, relay = _publish(bounded)
    second = _token()
    assert _put(bounded, relay, second, b"<html><p>other</p></html>").status_code == 200
    for _ in range(4):
        bounded.get(f"/p/{first}")
    assert bounded.get(f"/p/{first}").status_code == 429
    other = bounded.get(f"/p/{second}")
    assert other.status_code == 200
    assert other.content == b"<html><p>other</p></html>"


def test_the_global_lane_refuses_at_its_number_over_distinct_tokens_and_reads_nothing(bounded, monkeypatch):
    for i in range(10):
        assert bounded.get("/p/" + f"{i:043d}").status_code == 404  # unknown tokens: one read each
    reads = _Reads(monkeypatch)
    refused = bounded.get("/p/" + "z" * 43)
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1
    assert reads.count == 0


def test_a_refused_hit_is_counted_in_no_lane(bounded):
    from brnrd import limits

    token, _relay = _publish(bounded)
    for _ in range(3):
        assert bounded.get(f"/p/{token}").status_code == 200
    windows = dict(limits.CEILING._windows)
    for _ in range(20):
        assert bounded.get(f"/p/{token}").status_code == 429
    assert limits.CEILING._windows == windows
    # The token's refusals did not eat the global lane: other tokens still open.
    other = _token()
    assert _put(bounded, _relay, other, b"<html></html>").status_code == 200
    assert bounded.get(f"/p/{other}").status_code == 200


def test_a_malformed_token_costs_neither_lane_nor_a_read(bounded, monkeypatch):
    from brnrd import limits

    token, _relay = _publish(bounded)
    reads = _Reads(monkeypatch)
    for _ in range(30):
        assert bounded.get("/p/not-a-token").status_code == 404
    assert reads.count == 0
    assert [k for k in limits.CEILING._windows if k[1].startswith("page_")] == []
    got = bounded.get(f"/p/{token}")
    assert got.status_code == 200
    assert got.content == b"<html><p>live</p></html>"


def test_an_expired_token_still_answers_404_and_is_dropped(bounded):
    token, _relay = _publish(bounded)
    with bounded.app.state.SessionLocal() as db:
        row = db.get(LivePage, token)
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    gone = bounded.get(f"/p/{token}")
    assert gone.status_code == 404
    assert gone.content == b"not found"
    with bounded.app.state.SessionLocal() as db:
        assert db.get(LivePage, token) is None
