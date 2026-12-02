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
    # A proxy told not to transform leaves an address in the text alone (brnrd#2955).
    assert "no-transform" in got.headers["cache-control"].replace(" ", "").split(",")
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
    # the newest bytes stand first; the strip listing the earlier version follows them
    assert client.get(f"/p/{token}").content.startswith(b"<html><p>two</p></html>")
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


def _bounded_client(tmp_path, monkeypatch, name, **limits_):
    from brnrd import limits

    clock = _Clock()
    monkeypatch.setattr(limits, "CEILING", limits.Ceiling(clock=clock))
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / name}",
        inbox_long_poll_max_s=0.5,
        inbox_poll_interval_s=0.02,
        **limits_,
    )
    test_client = TestClient(create_app(settings, forwarder=CapturingForwarder()))
    test_client.clock = clock
    return test_client


@pytest.fixture()
def bounded(tmp_path, monkeypatch):
    """3 per token, 4 per account, 10 across all, and a clock the test turns."""
    return _bounded_client(
        tmp_path, monkeypatch, "bound.db",
        limit_abuse_page_token_per_minute=3,
        limit_abuse_page_account_per_minute=4,
        limit_abuse_page_global_per_minute=10,
    )


def _publish(client, body=b"<html><p>live</p></html>", login="arseni"):
    headers, _session = _account(client, login=login)
    relay = _relay_token(client, headers, _repo(client, headers, name=login))
    token = _token()
    assert _put(client, relay, token, body).status_code == 200
    return token, relay


class _Reads:
    """Counts the statements a request sends, and the ones that name the body column."""

    def __init__(self) -> None:
        from sqlalchemy import event
        from sqlalchemy.engine import Engine

        self.statements: list[str] = []
        self._event, self._engine = event, Engine
        event.listen(Engine, "before_cursor_execute", self._on)

    def _on(self, _conn, _cursor, statement, *_rest):
        self.statements.append(statement)

    def close(self) -> None:
        self._event.remove(self._engine, "before_cursor_execute", self._on)

    @property
    def count(self) -> int:
        return len(self.statements)

    @property
    def body_reads(self) -> int:
        return sum(1 for q in self.statements if "live_pages.body" in q)


@pytest.fixture()
def reads():
    spy = _Reads()
    yield spy
    spy.close()


def test_the_31st_open_in_a_window_is_429_with_retry_after_and_no_read(tmp_path, monkeypatch):
    client = _bounded_client(tmp_path, monkeypatch, "thirty.db")
    token, _relay = _publish(client)
    for i in range(30):
        assert client.get(f"/p/{token}").status_code == 200, i
    spy = _Reads()
    try:
        refused = client.get(f"/p/{token}")
    finally:
        spy.close()
    assert refused.status_code == 429
    assert refused.content == b"too many requests"
    assert refused.headers["content-type"].startswith("text/plain")
    assert 1 <= int(refused.headers["retry-after"]) <= 60
    assert token.encode() not in refused.content
    assert spy.count == 0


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


def test_junk_links_cannot_switch_a_real_page_off(tmp_path, monkeypatch):
    """600 distinct unknown tokens, at the real default bounds, leave a real page opening."""
    client = _bounded_client(tmp_path, monkeypatch, "junk.db")
    token, _relay = _publish(client)
    for i in range(600):
        assert client.get("/p/" + f"{i:043d}").status_code == 404
    got = client.get(f"/p/{token}")
    assert got.status_code == 200
    assert got.content == b"<html><p>live</p></html>"


def test_one_accounts_pages_at_their_bound_leave_another_accounts_page_opening(bounded):
    a_first, relay_a = _publish(bounded, login="alice")
    a_second = _token()
    assert _put(bounded, relay_a, a_second, b"<html><p>a2</p></html>").status_code == 200
    b_token, _relay_b = _publish(bounded, login="bob")
    for i in range(4):  # the account bound: 4, spread over two tokens
        assert bounded.get(f"/p/{(a_first, a_second)[i % 2]}").status_code == 200
    refused = bounded.get(f"/p/{a_first}")
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1
    other = bounded.get(f"/p/{b_token}")
    assert other.status_code == 200
    assert other.content == b"<html><p>live</p></html>"


def test_the_global_lane_refuses_at_its_number_over_pages_that_exist(bounded, reads):
    tokens = []
    for i in range(3):  # three accounts, so no account bound is reached first
        token, relay = _publish(bounded, login=f"user{i}")
        tokens.append(token)
        for j in range(3):
            extra = _token()
            assert _put(bounded, relay, extra, b"<html></html>").status_code == 200
            tokens.append(extra)
    opened = [bounded.get(f"/p/{t}").status_code for t in tokens]
    assert opened[:10] == [200] * 10
    assert opened[10] == 429
    assert "retry-after" in bounded.get(f"/p/{tokens[11]}").headers


def test_a_refusal_counts_where_it_should(bounded):
    from brnrd import limits

    token, relay = _publish(bounded)
    for _ in range(3):
        assert bounded.get(f"/p/{token}").status_code == 200
    windows = dict(limits.CEILING._windows)
    for _ in range(20):  # refused at the token lane: counted nowhere
        assert bounded.get(f"/p/{token}").status_code == 429
    assert limits.CEILING._windows == windows
    # Refused at the account lane: the token lane already counted, account and global did not.
    other = _token()
    assert _put(bounded, relay, other, b"<html></html>").status_code == 200
    assert bounded.get(f"/p/{other}").status_code == 200  # the account's 4th
    third = _token()
    assert _put(bounded, relay, third, b"<html></html>").status_code == 200
    before = {k: v for k, v in limits.CEILING._windows.items() if k[1] in ("page_account", "page_global")}
    assert bounded.get(f"/p/{third}").status_code == 429
    after = {k: v for k, v in limits.CEILING._windows.items() if k[1] in ("page_account", "page_global")}
    assert before == after
    assert limits.CEILING._windows[(third, "page_token", 60)][1] == 1


def test_a_malformed_token_costs_neither_lane_nor_a_read(bounded, reads):
    from brnrd import limits

    token, _relay = _publish(bounded)
    reads.statements.clear()
    for _ in range(30):
        assert bounded.get("/p/not-a-token").status_code == 404
    assert reads.count == 0
    assert [k for k in limits.CEILING._windows if k[1].startswith("page_")] == []
    got = bounded.get(f"/p/{token}")
    assert got.status_code == 200
    assert got.content == b"<html><p>live</p></html>"


def test_the_body_is_not_loaded_on_a_404_or_a_429(bounded, reads):
    token, _relay = _publish(bounded)
    reads.statements.clear()
    assert bounded.get("/p/" + "q" * 43).status_code == 404  # unknown
    assert reads.count == 1 and reads.body_reads == 0
    for _ in range(3):
        assert bounded.get(f"/p/{token}").status_code == 200
    reads.statements.clear()
    assert bounded.get(f"/p/{token}").status_code == 429  # token lane
    assert reads.count == 0
    with bounded.app.state.SessionLocal() as db:
        row = db.get(LivePage, token)
        row.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    bounded.clock.now += 61
    reads.statements.clear()
    assert bounded.get(f"/p/{token}").status_code == 404  # expired
    assert reads.body_reads == 0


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


# --- earlier versions under the one link ---------------------------------------


def _versions(client, token):
    from brnrd.models import LivePageVersion
    with client.app.state.SessionLocal() as db:
        return sorted(n for (n,) in db.query(LivePageVersion.n).filter(LivePageVersion.token == token))


def test_a_republish_keeps_the_earlier_versions_under_the_one_link(client):
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    bodies = [f"<html><body><p>round {i}</p></body></html>".encode() for i in (1, 2, 3)]
    for body in bodies:
        assert _put(client, relay, token, body).status_code == 200
    # the loom pushes the same bytes again on a later tick: no new version
    assert _put(client, relay, token, bodies[-1]).status_code == 200
    assert _versions(client, token) == [1, 2]

    newest = client.get(f"/p/{token}")
    assert newest.status_code == 200
    # the page's own bytes stand whole; the strip comes after them, nothing is spliced in
    assert newest.content.startswith(bodies[2])
    strip = newest.content[len(bodies[2]):].decode()
    assert "data-brnrd-versions" in strip and "3 versions" in strip
    assert f'href="{token}?v=2"' in strip and f'href="{token}?v=1"' in strip
    assert "v3 · " in strip and "· newest" in strip
    for key, value in page_headers():
        assert newest.headers[key.lower()] == value

    first = client.get(f"/p/{token}", params={"v": "1"})
    assert first.status_code == 200
    assert first.content.startswith(bodies[0])
    back = first.content[len(bodies[0]):].decode()
    assert "version 1 of 3" in back and f'href="{token}"' in back
    for key, value in page_headers():
        assert first.headers[key.lower()] == value
    assert client.get(f"/p/{token}", params={"v": "3"}).content == newest.content

    for bad in ("4", "0", "01", "x", "-1", "²", "1" * 12):
        miss = client.get(f"/p/{token}", params={"v": bad})
        assert miss.status_code == 404 and miss.content == b"not found"


def test_a_page_keeps_at_most_four_earlier_versions_and_two_megabytes_of_them(client):
    from brnrd.routers.pages import PAGE_VERSIONS_KEPT
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    for i in range(1, 8):
        assert _put(client, relay, token, f"<p>{i}</p>".encode()).status_code == 200
    assert PAGE_VERSIONS_KEPT == 4
    assert _versions(client, token) == [3, 4, 5, 6]
    assert client.get(f"/p/{token}", params={"v": "2"}).status_code == 404
    assert client.get(f"/p/{token}").content.startswith(b"<p>7</p>")

    big = _token()
    pad = b"x" * (PAGE_MAX // 2 + 1000)
    for i in range(1, 4):
        assert _put(client, relay, big, f"<p>{i}</p>".encode() + pad).status_code == 200
    # two earlier bodies of just over 1 MB each are past 2 MB together: only the newer stays
    assert _versions(client, big) == [2]


def test_revoke_expiry_the_sweep_and_account_deletion_take_every_version(client, monkeypatch):
    from brnrd import inbox
    from brnrd.account_deletion import delete_account
    from brnrd.models import LivePageVersion

    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))

    revoked = _token()
    for i in (1, 2):
        _put(client, relay, revoked, f"<p>{i}</p>".encode())
    assert _versions(client, revoked) == [1]
    assert client.delete(f"/v1/daemons/pages/{revoked}", headers=relay).status_code == 204
    assert _versions(client, revoked) == []
    assert client.get(f"/p/{revoked}", params={"v": "1"}).status_code == 404

    expired = _token()
    for i in (1, 2):
        _put(client, relay, expired, f"<p>{i}</p>".encode())
    with client.app.state.SessionLocal() as db:
        db.get(LivePage, expired).expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
    assert client.get(f"/p/{expired}", params={"v": "1"}).status_code == 404
    assert _versions(client, expired) == []

    swept = _token()
    for i in (1, 2):
        _put(client, relay, swept, f"<p>{i}</p>".encode())
    with client.app.state.SessionLocal() as db:
        db.get(LivePage, swept).expires_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
        inbox.gc_events(db, now=datetime.now(timezone.utc), force=True)
    assert _versions(client, swept) == []

    kept = _token()
    for i in (1, 2):
        _put(client, relay, kept, f"<p>{i}</p>".encode())
    monkeypatch.setattr("brnrd.account_deletion.stripe_api.cancel_subscription_now", lambda *a, **k: None)
    with client.app.state.SessionLocal() as db:
        account = db.query(Account).one()
        delete_account(db, Settings(stripe_api_key="sk_test"), account)
    with client.app.state.SessionLocal() as db:
        assert db.query(LivePageVersion).count() == 0


def test_a_withheld_lane_drops_the_earlier_versions_too():
    from brnrd.models import LivePageVersion
    from brnrd.publish_scope import _purge_targets
    assert ("activity", "repo", LivePageVersion, None) in _purge_targets()


def test_a_version_keeps_the_time_its_bytes_first_arrived_whatever_the_loom_re_pushes(client):
    """The loom's sent map lives in memory: after a restart it pushes every live page again."""
    from brnrd.models import LivePageVersion
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    assert _put(client, relay, token, b"<p>a</p>").status_code == 200
    first = datetime.now(timezone.utc) - timedelta(hours=5)
    with client.app.state.SessionLocal() as db:
        db.get(LivePage, token).expires_at = first + timedelta(days=30)
        db.commit()
    # a restart re-pushes the same bytes: the page's time stays the first arrival's
    assert _put(client, relay, token, b"<p>a</p>").status_code == 200
    with client.app.state.SessionLocal() as db:
        kept = db.get(LivePage, token).expires_at
    assert abs((kept.replace(tzinfo=timezone.utc) - (first + timedelta(days=30))).total_seconds()) < 1
    assert _put(client, relay, token, b"<p>b</p>").status_code == 200
    with client.app.state.SessionLocal() as db:
        [version] = db.query(LivePageVersion).filter(LivePageVersion.token == token).all()
        made = version.made_at.replace(tzinfo=timezone.utc)
    assert abs((made - first).total_seconds()) < 1
    assert first.strftime("%Y-%m-%d %H:%MZ") in client.get(f"/p/{token}").text


def test_a_replace_leaves_nothing_but_the_new_body_under_the_link(client):
    from brr.loom.runtime.pages import REPLACE_HEADER
    headers, _session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = _token()
    for body in (b"<p>one</p>", b"<p>a mistake</p>"):
        assert _put(client, relay, token, body).status_code == 200
    fixed = b"<p>fixed</p>"
    put = client.put(f"/v1/daemons/pages/{token}", content=fixed, headers={
        **relay, "Content-Type": "text/html", "X-Page-Name": "drawing",
        "X-Page-Sha": hashlib.sha256(fixed).hexdigest(), REPLACE_HEADER: "none"})
    assert put.status_code == 200, put.text
    # a take-back: no version is kept, the link shows only the fixed page, and it is v1
    assert _versions(client, token) == []
    page = client.get(f"/p/{token}")
    assert page.content == fixed
    # numbered as a first body: ?v=1 is the fixed page itself, and nothing earlier is reachable
    assert client.get(f"/p/{token}", params={"v": "1"}).content == fixed
    assert client.get(f"/p/{token}", params={"v": "2"}).status_code == 404
    assert b"one" not in page.content and b"mistake" not in page.content
    # the loom re-pushes after a restart: still the one body, nothing to delete
    again = client.put(f"/v1/daemons/pages/{token}", content=fixed, headers={
        **relay, "Content-Type": "text/html", "X-Page-Name": "drawing",
        "X-Page-Sha": hashlib.sha256(fixed).hexdigest(), REPLACE_HEADER: "none"})
    assert again.status_code == 200 and _versions(client, token) == []
    # a plain republish after it keeps "fixed" as a version again
    assert _put(client, relay, token, b"<p>next</p>").status_code == 200
    assert _versions(client, token) == [1]
    assert client.get(f"/p/{token}", params={"v": "1"}).content.startswith(fixed)
