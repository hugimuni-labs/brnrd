"""Tests for the server-rendered web surface (GitHub login + approve page)."""

from __future__ import annotations

import re
from html import unescape
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("multipart")

from sqlalchemy import select  # noqa: E402

from brnrd import terms  # noqa: E402
from brnrd.models import Account, PairRequest, Repo, TermsAcceptance, TgPairCode  # noqa: E402
from brnrd.oauth import GitHubIdentity, OAuthError  # noqa: E402
from brnrd.routers.accounts import account_for_github_identity  # noqa: E402
from _helpers import brnrd_account_headers, brnrd_client  # noqa: E402

_EMAIL = "owner@example.com"
_GITHUB_ID = "12345"
_LOGIN = "octocat"


def _make_client(**settings_overrides):
    kwargs = dict(
        github_oauth_authorize_url="https://github.example/login/oauth/authorize",
        github_oauth_token_url="https://github.example/login/oauth/access_token",
        github_api_base_url="https://api.github.example",
    )
    kwargs.update(settings_overrides)
    # brnrd is served over HTTPS in production (public_base_url is https),
    # so the session/OAuth cookies carry the Secure flag. Model that here
    # so a Secure cookie round-trips back to the app on follow-up requests.
    return brnrd_client(**kwargs)


@pytest.fixture()
def client():
    return _make_client()


def _account_and_repo(client):
    headers = brnrd_account_headers(
        client.app, github_id=_GITHUB_ID, login=_LOGIN, email=_EMAIL
    )
    repo_id = client.post(
        "/v1/accounts/repos",
        json={"repo_full_name": "Gurio/laptop"},
        headers=headers,
    ).json()["repo_id"]
    return repo_id


def _oauth_start(client, *, next="/"):
    return client.get(
        f"/auth/github/start?next={next}", follow_redirects=False
    )


def _login_web(
    client,
    monkeypatch,
    *,
    next="/",
    identity=GitHubIdentity(github_id=_GITHUB_ID, login=_LOGIN, email=_EMAIL),
):
    seen: dict[str, str] = {}

    def fake_resolve(settings, *, code, redirect_uri, code_verifier):
        seen["code"] = code
        seen["redirect_uri"] = redirect_uri
        seen["code_verifier"] = code_verifier
        return identity

    monkeypatch.setattr("brnrd.routers.web_auth.oauth.resolve_identity", fake_resolve)
    start = _oauth_start(client, next=next)
    location = urlparse(start.headers["location"])
    query = parse_qs(location.query)
    state = query["state"][0]
    callback = client.get(
        f"/auth/github/callback?code=ok&state={state}", follow_redirects=False
    )
    return start, callback, seen


def _acceptances(client, kind):
    """Every acceptance row for ``kind``, oldest first.

    Read straight out of the table rather than through the status endpoint:
    a test that only ever asks the API "am I accepted?" cannot see a second
    row being written, and append-only-ness is the property that makes this
    a table instead of two columns.
    """
    with client.app.state.SessionLocal() as db:
        return list(
            db.execute(
                select(TermsAcceptance)
                .where(TermsAcceptance.document == kind)
                .order_by(TermsAcceptance.accepted_at)
            ).scalars()
        )


def _accept_general_terms(client, monkeypatch, *, next="/"):
    """Get a session past the #735 login gate, through the real caller.

    Not a fixture shortcut that writes a row directly: a test whose setup
    forges the acceptance would still pass if the endpoint that is supposed
    to write it stopped working.
    """
    _login_web(client, monkeypatch, next=next)
    accepted = client.post(
        "/v1/terms/accept",
        json={"document": "tos", "accept_terms": "yes"},
        follow_redirects=False,
    )
    assert accepted.status_code == 200, accepted.text
    return accepted


def test_login_context_carries_backend_validated_next(client):
    """#327 /login slice: the SPA renders the OAuth start URL the backend
    hands back — `_safe_next` stays server-owned, exactly like the retired
    Jinja page."""
    r = client.get("/v1/dashboard/login-context?next=/connect/BR-123")
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is False
    assert body["oauth_ready"] is True
    assert body["signin_url"] == "/auth/github/start?next=/connect/BR-123"
    assert body["next"] == "/connect/BR-123"

    hostile = client.get("/v1/dashboard/login-context?next=//evil.example")
    assert hostile.json()["signin_url"] == "/auth/github/start?next=/"


def test_login_context_rejects_a_control_char_smuggled_via_percent_encoding(client):
    """H-3: `%0A` in the raw query string decodes to a literal newline before
    `_safe_next` ever runs, so `/%0A/evil.example` looks same-site to the old
    two checks (starts with `/`, second char isn't `/` or `\\`) while
    carrying an embedded newline through to a `RedirectResponse` Location
    header / cookie value with nothing downstream re-validating it. Any
    control character anywhere in the candidate must fall back to `/`,
    exactly like the `//` and `/\\` protocol-relative forms above."""
    hostile = client.get("/v1/dashboard/login-context?next=/%0A/evil.example")
    assert hostile.json()["next"] == "/"
    assert hostile.json()["signin_url"] == "/auth/github/start?next=/"

    tab = client.get("/v1/dashboard/login-context?next=/ok/%09/evil.example")
    assert tab.json()["next"] == "/"


def test_login_context_reports_authenticated_session(client, monkeypatch):
    _login_web(client, monkeypatch)
    r = client.get("/v1/dashboard/login-context?next=/repos")
    body = r.json()
    assert body["authenticated"] is True
    assert body["github_login"] == _LOGIN
    assert body["next"] == "/repos"


def test_login_page_is_spa_owned(client):
    # #847: the 308 bare-uvicorn shim is gone. The app serves the SPA now, so
    # a backend route on /login would beat the page it stood in for — its
    # absence is what keeps `src/frontend/src/routes/login/` reachable.
    assert "login" not in client.app.state.backend_namespaces


def _message_page(client, monkeypatch):
    """A guaranteed non-dashboard Jinja render (message.html via the
    oauth-unready path) — the probe the retired /login page used to be for
    the two regression tests below."""
    monkeypatch.setattr("brnrd.routers.web_auth._github_oauth_ready", lambda _request: False)
    r = client.get("/auth/github/start")
    assert r.status_code == 503
    return r


def test_these_pages_link_exactly_one_stylesheet(client, monkeypatch):
    """Live-caught 2026-07-09 (screenshot from the user): the then-Jinja
    /login and /terms pages rendered a green GitHub-identity card and button
    against the amber brand palette PR #301 (2026-07-08) shipped in app.css.
    Root cause was a cascade bug — base.html loaded `dashboard.css` on every
    page, and that sheet's unscoped `.eyebrow`/`.button` rules, loaded after
    app.css at identical specificity, always won.

    `dashboard.css` was deleted with the Jinja templates that linked it
    (#850), which would make an `assert "dashboard.css" not in r.text` guard
    pass forever regardless of what the code does. The property that
    outlives the file is the one asserted here: **one stylesheet reaches
    these pages**, so no second sheet can be appended after app.css and win
    the cascade again. Deleting the file removed today's instance; this keeps
    the class checkable."""
    r = _message_page(client, monkeypatch)
    links = re.findall(r'<link rel="stylesheet" href="([^"]+)"', r.text)
    assert len(links) == 1, links
    assert links[0].startswith("/static/app.css?v=")


def test_static_asset_urls_carry_a_real_cache_busting_version(client, monkeypatch):
    """Live-caught 2026-07-08: base.html's `?v={{ asset_version }}` was never
    wired to a value, so every deploy served the identical `app.css?v=` URL —
    Cloudflare kept serving pre-fix (green) CSS bytes under that stable cache
    key for its full max-age after the brand-palette fix (PR #301) had
    already shipped and deployed. A non-empty version tied to file content
    means a real static-asset change always mints a new URL."""
    r = _message_page(client, monkeypatch)
    assert "app.css?v=" in r.text
    assert "app.css?v=\"" not in r.text


def test_logout_clears_session_cookie_and_redirects_to_login(client, monkeypatch):
    """Named directly as a real gap (2026-07-08): no way to end a browser
    session short of clearing cookies by hand."""
    _start, callback, _seen = _login_web(client, monkeypatch)
    session_cookie_name = client.app.state.settings.session_cookie
    assert client.cookies.get(session_cookie_name)

    r = client.get("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
    assert client.cookies.get(session_cookie_name) is None


def test_web_static_assets_are_served(client):
    r = client.get("/static/app.css")
    assert r.status_code == 200
    assert "text/css" in r.headers["content-type"]
    assert ".state-shell" in r.text
    assert ".panel::after" in r.text
    assert ".auth-shell" not in r.text


def test_github_login_redirect_uses_state_and_pkce(client):
    r = _oauth_start(client, next="/connect/BR-123")
    assert r.status_code == 303
    location = urlparse(r.headers["location"])
    query = parse_qs(location.query)
    assert location.scheme == "https"
    assert location.netloc == "github.example"
    assert query["client_id"] == ["gh-client"]
    assert query["redirect_uri"] == ["https://brnrd.example/auth/github/callback"]
    assert query["code_challenge_method"] == ["S256"]
    # w-57 (2026-08-16): brnrd stopped requesting `user:email` — the login
    # scope-check dropped the scope param entirely rather than swap it for
    # a narrower one, since `/user` already returns the token owner's own
    # id/login with no scope at all.
    assert "scope" not in query
    assert query["state"][0]
    assert query["code_challenge"][0]


def test_terms_status_is_public_but_acceptance_is_unknown_for_anonymous_users(client):
    r = client.get("/v1/dashboard/terms-status")
    assert r.status_code == 200
    body = r.json()
    assert body["authenticated"] is False
    assert sorted(body["documents"]) == ["hosted-execution", "tos"]
    for kind, doc in body["documents"].items():
        # Without an account the acceptance question does not apply. None
        # preserves that unknown state instead of claiming acceptance.
        assert doc["needs_accept"] is None
        assert doc["accepted_at"] is None
        assert doc["version"] == terms.current(kind).version
        assert doc["sha256"] == terms.current(kind).sha256


def test_anonymous_terms_status_cannot_be_mistaken_for_accepted(client):
    body = client.get("/v1/dashboard/terms-status").json()
    assert body["authenticated"] is False
    for doc in body["documents"].values():
        assert doc["needs_accept"] is not False


def test_terms_status_reports_authenticated_acceptance_state(client, monkeypatch):
    _accept_general_terms(client, monkeypatch, next="/connect/BR-123")
    body = client.get("/v1/dashboard/terms-status").json()
    assert body["authenticated"] is True
    # The general terms were just accepted through the real endpoint; the
    # hosted addendum is a different document and stays outstanding. One
    # acceptance must never satisfy the other (#569).
    assert body["documents"]["tos"]["needs_accept"] is False
    assert body["documents"]["tos"]["accepted_sha256"] == terms.current(terms.DOC_TOS).sha256
    assert body["documents"]["hosted-execution"]["needs_accept"] is True
    assert body["documents"]["hosted-execution"]["accepted_at"] is None


def test_github_callback_gates_login_on_the_general_terms(client, monkeypatch):
    """#735: signing in asks for the general Terms of Service.

    The site has been selling since 2026-07-21 with no acceptance record for
    the document that governs the sale. Login is where the condition those
    terms describe — using brnrd.dev at all — becomes true, so login is where
    they are asked for, with the original destination preserved so accepting
    resumes the journey.
    """
    _, callback, _ = _login_web(client, monkeypatch, next="/connect/BR-123")
    assert callback.status_code == 303
    assert callback.headers["location"] == "/terms?next=/connect/BR-123"
    # The session is issued anyway: the accept endpoint needs it, and a gate
    # that logged you out to ask a question could never be answered.
    assert client.get("/v1/dashboard/login-context").json()["authenticated"] is True
    assert client.get("/v1/dashboard/terms-status").json()["documents"]["tos"]["needs_accept"] is True



def test_github_sign_in_from_iphone_requires_terms_and_explicit_approval(client, monkeypatch):
    pair = client.post("/v1/accounts/pair", json={"kind": "ios"}).json()
    destination = urlparse(pair["pair_url"]).path
    context_url = destination.replace("/connect/", "/v1/connect/", 1)
    entry = client.post(context_url + "/iphone-entry", json={"approve_secret": pair["approve_secret"]})
    assert entry.status_code == 200
    assert "HttpOnly" in entry.headers["set-cookie"]
    assert client.get(context_url).json()["iphone_handoff"] is True

    start, callback, _seen = _login_web(client, monkeypatch, next=destination)
    assert urlparse(start.headers["location"]).netloc == "github.example"
    assert callback.headers["location"] == f"/terms?next={destination}"

    blocked = client.post(context_url, json={"iphone_handoff": True})
    assert blocked.status_code == 403
    pending = client.get(context_url).json()
    assert pending["kind"] == "ios"
    assert pending["status"] == "pending"
    assert pending["terms_url"] == callback.headers["location"]

    accepted = client.post("/v1/terms/accept", json={"document": "tos", "accept_terms": "yes"})
    assert accepted.status_code == 200
    assert client.get(context_url).json()["terms_url"] == ""
    assert client.post(context_url, json={"approve_secret": "invalid"}).status_code == 403
    poll_url = f"/v1/accounts/pair/{pair['pair_code']}/poll"
    poll = {"poll_secret": pair["poll_secret"]}
    assert client.post(poll_url, json=poll).json()["status"] == "pending"
    assert client.post(context_url, json={"iphone_handoff": True}).status_code == 200
    assert client.get(context_url).json()["iphone_handoff"] is False
    phone = client.post(poll_url, json=poll).json()
    assert phone["status"] == "paired"
    headers = {"Authorization": f"Bearer {phone['app_token']}"}
    assert client.get("/v1/ios/computer", headers=headers).json()["connected"] is False




def test_iphone_entry_rejects_even_a_valid_computer_proof(client):
    pair = client.post("/v1/accounts/pair", json={"kind": "loom"}).json()
    path = f"/v1/connect/{pair['pair_code']}"
    entry = client.post(path + "/iphone-entry", json={"approve_secret": pair["approve_secret"]})
    assert entry.status_code == 404
    assert "set-cookie" not in entry.headers
    assert client.get(path).json() == {"detail": "unauthenticated"}



def test_github_callback_does_not_gate_login_on_hosted_terms(client, monkeypatch):
    """#664: the hosted-execution beta terms are not an authentication gate.

    Driven through the real OAuth callback — the caller the defect lived in —
    not through the predicate. An account that has never accepted the hosted
    addendum (and, per the assertions below, still has not) reaches the
    destination it asked for.

    #735 added a general-ToS gate to this same callback, which is why this
    test now satisfies that gate first, through the real accept endpoint: the
    point being defended is that *hosted* terms hold nobody up, and it would
    be untestable if the general gate were left standing in the way.
    """
    _accept_general_terms(client, monkeypatch, next="/connect/BR-123")

    _, callback, seen = _login_web(client, monkeypatch, next="/connect/BR-123")
    assert callback.status_code == 303
    assert callback.headers["location"] == "/connect/BR-123"
    assert "brnrd_session" in callback.cookies or "brnrd_session" in client.cookies
    assert seen["code"] == "ok"
    assert seen["redirect_uri"] == "https://brnrd.example/auth/github/callback"
    assert seen["code_verifier"]

    with client.app.state.SessionLocal() as db:
        account = db.execute(
            select(Account).where(Account.github_id == _GITHUB_ID)
        ).scalar_one()
        assert account.github_login == _LOGIN
        # w-57 (2026-08-16): no email persisted on a fresh login, even
        # though the fake `resolve_identity` above hands back one — brnrd
        # no longer writes `Account.email` at all (the real
        # `oauth.fetch_identity` never populates `GitHubIdentity.email`
        # either; this monkeypatch stands in for that boundary).
        assert account.email is None
        assert _acceptances(client, terms.DOC_HOSTED) == []
        repos = db.execute(
            select(Repo).where(Repo.account_id == account.id)
        ).scalars().all()
        assert repos == []

    # The session the un-accepted account got is a working one — a Location
    # header alone would not prove login "completed".
    context = client.get("/v1/dashboard/login-context?next=/connect/BR-123")
    assert context.status_code == 200
    assert context.json()["authenticated"] is True
    # …and the server still knows acceptance is outstanding, for whatever
    # surface eventually offers hosted execution.
    status = client.get("/v1/dashboard/terms-status").json()
    assert status["documents"]["hosted-execution"]["needs_accept"] is True


def test_existing_account_login_does_not_resurrect_email(client):
    """w-57 (2026-08-16): a residual pre-migration email is never re-synced.

    Seeds an account the way a pre-w-57 deploy could have left one — email
    populated — bypassing the migration on purpose to isolate the login
    path's own behaviour from the startup backfill's. A later login (any
    identity; GitHubIdentity.email is always ``None`` from the real OAuth
    path now) must leave the residual value exactly alone: not nulled by
    the login itself, not overwritten by whatever the identity carries.
    account_deletion.py's Art-17 sweep is the only code path allowed to
    touch it after this.
    """
    with client.app.state.SessionLocal() as db:
        account = account_for_github_identity(
            db, GitHubIdentity(github_id=_GITHUB_ID, login=_LOGIN)
        )
        account.email = "residual@example.com"
        db.commit()

        account_for_github_identity(
            db, GitHubIdentity(github_id=_GITHUB_ID, login=_LOGIN)
        )

        db.refresh(account)
        assert account.email == "residual@example.com"
        assert account.github_login == _LOGIN


def test_hosted_terms_acceptance_still_records_after_ungated_login(client, monkeypatch):
    """#664 removes a gate; it must not remove the acceptance path.

    Same lifecycle a point-of-use surface would drive: authenticate through
    the real OAuth callback without accepting the addendum, then accept it,
    and confirm the record lands and ``needs_accept`` flips.
    """
    _accept_general_terms(client, monkeypatch, next="/repos")
    _, callback, _ = _login_web(client, monkeypatch, next="/repos")
    assert callback.headers["location"] == "/repos"
    status = client.get("/v1/dashboard/terms-status").json()
    assert status["documents"]["hosted-execution"]["needs_accept"] is True

    accept = client.post(
        "/v1/terms/accept",
        json={"document": "hosted-execution", "accept_terms": "yes"},
        follow_redirects=False,
    )
    assert accept.status_code == 200
    assert accept.json()["ok"] is True

    rows = _acceptances(client, terms.DOC_HOSTED)
    assert len(rows) == 1
    assert rows[0].version == terms.current(terms.DOC_HOSTED).version
    # The record reproduces the document, not just its label — the defect
    # `hosted_terms_version` had (#735).
    assert terms.text_for_sha256(rows[0].sha256) == terms.current(terms.DOC_HOSTED).text

    status = client.get("/v1/dashboard/terms-status").json()["documents"]["hosted-execution"]
    assert status["needs_accept"] is False
    assert status["accepted_at"] is not None


def test_terms_acceptance_requires_session(client):
    r = client.post("/v1/terms/accept", json={"accept_terms": "yes"})
    assert r.status_code == 401
    assert r.json() == {"detail": "unauthenticated"}


def test_terms_acceptance_requires_checkbox(client, monkeypatch):
    _login_web(client, monkeypatch, next="/connect/BR-123")
    r = client.post(
        "/v1/terms/accept",
        json={},
        follow_redirects=False,
    )
    assert r.status_code == 400
    assert r.json() == {
        "ok": False,
        "notice": "You need to accept the beta hosted-execution terms before continuing.",
    }
    assert _acceptances(client, terms.DOC_HOSTED) == []


def test_terms_acceptance_records_account_and_redirects(client, monkeypatch):
    _login_web(client, monkeypatch, next="/connect/BR-123")
    r = client.post(
        "/v1/terms/accept",
        json={"accept_terms": "yes"},
        follow_redirects=False,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    # An omitted ``document`` still means the hosted addendum: that is the
    # payload the pre-#735 widget sends, and defaulting it to the general ToS
    # would be the silent repurpose #569 forbids.
    assert body["document"] == "hosted-execution"
    assert _acceptances(client, terms.DOC_TOS) == []
    rows = _acceptances(client, terms.DOC_HOSTED)
    assert len(rows) == 1
    assert rows[0].version == "2026-07-08"
    status = client.get("/v1/dashboard/terms-status")
    assert status.status_code == 200
    assert status.json()["authenticated"] is True
    hosted = status.json()["documents"]["hosted-execution"]
    assert hosted["needs_accept"] is False
    assert hosted["accepted_at"] is not None


def test_the_backend_does_not_claim_the_terms_namespace(client):
    """#847: `GET /terms/accept` is gone, and `/terms` is the SPA's.

    That route was a 308 covering OAuth links minted before #569 moved the
    hosted-execution document. It was also the single backend path standing
    inside a namespace the SPA owns, which would have forced a hand-written
    exception into the mechanism that replaces hand-written exceptions.

    What it guarded — that each document's accept URL points at the page
    carrying that document's own words — is asserted at the producer by
    `test_hosted_terms_accept_url_is_not_the_general_terms_page` below, which
    is the stronger place for it.
    """
    assert "terms" not in client.app.state.backend_namespaces


def test_hosted_terms_accept_url_is_not_the_general_terms_page(client):
    """Guards the split at its producer, not just at the shim.

    A future caller that reintroduces ``/terms`` as the acceptance target
    would silently make the ToS page the thing a user "accepts" — the exact
    repurpose #569 forbids — without failing the shim test above if the shim
    were also changed to match.
    """
    from brnrd.routers._session import _terms_accept_url

    url = _terms_accept_url("/repos")
    assert url.startswith("/beta-hosted-execution?")
    assert not url.startswith("/terms")
    # The existing safe-next contract is unchanged by the move.
    assert _terms_accept_url("//evil.example").startswith("/beta-hosted-execution?next=/")


def test_github_login_is_not_the_identity_key(client):
    brnrd_account_headers(
        client.app, github_id="1", login="octocat", email="one@example.com"
    )
    brnrd_account_headers(
        client.app, github_id="2", login="octocat", email="two@example.com"
    )
    with client.app.state.SessionLocal() as db:
        accounts = db.execute(
            select(Account).where(Account.github_login == "octocat")
        ).scalars().all()
    assert {account.github_id for account in accounts} == {"1", "2"}


def test_github_callback_rejects_state_mismatch(client, monkeypatch):
    monkeypatch.setattr(
        "brnrd.routers.web_auth.oauth.resolve_identity",
        lambda *a, **k: GitHubIdentity(github_id=_GITHUB_ID, login=_LOGIN),
    )
    _oauth_start(client)
    r = client.get(
        "/auth/github/callback?code=ok&state=wrong", follow_redirects=False
    )
    assert r.status_code == 400



def test_github_cancel_and_failed_callback_keep_the_switch_and_pairing_destination(client):
    destination = "/connect/BR-123#approve-proof"
    start = client.get("/auth/github/start", params={"next": destination, "switch": 1}, follow_redirects=False)
    query = parse_qs(urlparse(start.headers["location"]).query)
    assert query["prompt"] == ["select_account"]
    canceled = client.get("/auth/github/callback", params={"error": "access_denied", "state": query["state"][0]})
    assert canceled.status_code == 200
    assert "GitHub authorization canceled" in canceled.text
    failed = client.get("/auth/github/callback", params={"error": "access_denied", "state": "wrong"})
    assert failed.status_code == 400
    assert "Could not verify GitHub login" in failed.text
    for response in (canceled, failed):
        href = re.search(r'href="(/login\?[^"]+)"', response.text).group(1)
        assert parse_qs(urlparse(unescape(href)).query) == {"next": [destination], "switch": ["1"]}

def test_github_callback_surfaces_provider_failure(client, monkeypatch):
    def fail(*_args, **_kwargs):
        raise OAuthError("provider down")

    monkeypatch.setattr("brnrd.routers.web_auth.oauth.resolve_identity", fail)
    start = _oauth_start(client)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    r = client.get(
        f"/auth/github/callback?code=ok&state={state}", follow_redirects=False
    )
    assert r.status_code == 502
    assert "provider down" in r.text


def test_github_callback_redirects_before_installation_discovery_finishes(
    monkeypatch,
):
    """The callback hands the user token to a background sync and redirects
    at once: discovery is GitHub round trips per installation and repo, and
    a login waited on all of them."""
    import threading

    client = _make_client(
        github_app_id="123",
        github_app_private_key_b64="cHJpdmF0ZSBrZXk=",
    )
    synced = []
    release = threading.Event()
    done = threading.Event()

    def slow_sync(db, settings, account_id, *, user_access_token=None):
        release.wait(timeout=30)
        synced.append((account_id, user_access_token, threading.current_thread()))
        done.set()

    monkeypatch.setattr(
        "brnrd.routers._session.sync_app_installations_for_account", slow_sync
    )
    # A first login waits on the sync, but only up to this cap.
    monkeypatch.setattr("brnrd.routers.web_auth.LOGIN_FIRST_SYNC_WAIT_S", 0.05)

    _start, callback, _seen = _login_web(
        client,
        monkeypatch,
        identity=GitHubIdentity(
            github_id=_GITHUB_ID,
            login=_LOGIN,
            email=_EMAIL,
            access_token="ghu_login",
        ),
    )

    assert callback.status_code == 303
    assert synced == []
    release.set()
    assert done.wait(timeout=30), "login installation sync never ran"
    assert len(synced) == 1
    assert synced[0][1] == "ghu_login"
    assert synced[0][2] is not threading.current_thread()


def _login_with_token(client, monkeypatch):
    return _login_web(
        client,
        monkeypatch,
        identity=GitHubIdentity(
            github_id=_GITHUB_ID,
            login=_LOGIN,
            email=_EMAIL,
            access_token="ghu_login",
        ),
    )[1]


def test_github_callback_first_login_waits_for_its_installations(monkeypatch):
    """With no installation rows yet, the page the login lands on would show
    none: the callback waits on the sync (capped) so the first view has them."""
    import threading

    client = _make_client(
        github_app_id="123",
        github_app_private_key_b64="cHJpdmF0ZSBrZXk=",
    )
    synced = []

    def sync(db, settings, account_id, *, user_access_token=None):
        threading.Event().wait(0.2)
        synced.append(account_id)

    monkeypatch.setattr("brnrd.routers._session.sync_app_installations_for_account", sync)
    monkeypatch.setattr("brnrd.routers.web_auth.LOGIN_FIRST_SYNC_WAIT_S", 5.0)

    callback = _login_with_token(client, monkeypatch)

    assert callback.status_code == 303
    assert len(synced) == 1


def test_github_callback_returning_login_does_not_wait_for_sync(monkeypatch):
    import threading
    import time

    from brnrd.models import GitHubInstallation

    client = _make_client(
        github_app_id="123",
        github_app_private_key_b64="cHJpdmF0ZSBrZXk=",
    )
    release = threading.Event()
    done = threading.Event()

    def bind(db, settings, account_id, *, user_access_token=None):
        db.add(GitHubInstallation(id="ghi_1", account_id=account_id, installation_id="1"))
        done.set()

    def slow(db, settings, account_id, *, user_access_token=None):
        release.wait(timeout=10)

    monkeypatch.setattr("brnrd.routers._session.sync_app_installations_for_account", bind)
    monkeypatch.setattr("brnrd.routers.web_auth.LOGIN_FIRST_SYNC_WAIT_S", 10.0)
    assert _login_with_token(client, monkeypatch).status_code == 303
    assert done.wait(timeout=30)
    # The first sync's thread leaves the single-flight set just after commit.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        from brnrd.routers import _session

        with _session._GITHUB_BACKGROUND_SYNC_LOCK:
            if not _session._GITHUB_BACKGROUND_SYNC_IN_PROGRESS:
                break
        time.sleep(0.01)

    monkeypatch.setattr("brnrd.routers._session.sync_app_installations_for_account", slow)
    began = time.monotonic()
    callback = _login_with_token(client, monkeypatch)
    elapsed = time.monotonic() - began
    release.set()

    assert callback.status_code == 303
    assert elapsed < 3.0


def test_connect_page_is_spa_owned(client):
    # #847: same as /login — the 308 shim is gone and its absence is the
    # guard. The device-flow JSON lives under /v1/connect/{code}, which stays
    # backend-owned; only the HTML deep link belongs to SvelteKit.
    claimed = client.app.state.backend_namespaces
    assert "connect" not in claimed
    assert "v1" in claimed


def test_connect_api_requires_login(client):
    """#327 /connect slice: the session requirement the Jinja page enforced
    with a 303 → /login is a 401 on the JSON transport — no anonymous read
    of the repo list, no anonymous approve."""
    _account_and_repo(client)
    pair = client.post("/v1/accounts/pair").json()
    r = client.get(f"/v1/connect/{pair['pair_code']}")
    assert r.status_code == 401
    assert r.json() == {"detail": "unauthenticated"}
    r = client.post(f"/v1/connect/{pair['pair_code']}", json={"repo_id": "repo_x", "approve_secret": pair["approve_secret"]})
    assert r.status_code == 401
    assert r.json() == {"detail": "unauthenticated"}


def test_connect_context_lists_repos_and_code_status(client, monkeypatch):
    repo_id = _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()
    r = client.get(f"/v1/connect/{pair['pair_code']}")
    assert r.status_code == 200
    body = r.json()
    assert body["code"] == pair["pair_code"]
    assert body["github_login"] == _LOGIN
    assert body["status"] == "pending"
    assert body["repos"] == [{"id": repo_id, "repo_full_name": "Gurio/laptop"}]

    unknown = client.get("/v1/connect/BR-NOPE")
    assert unknown.status_code == 200
    assert unknown.json()["status"] == "unknown"
    assert unknown.json()["suggested_repo_full_name"] == ""
    assert unknown.json()["requester"] == {"hostname": "", "os_user": ""}


def test_connect_context_names_the_computer_that_asked(client, monkeypatch):
    """A link carries its own proof, so anyone holding it can approve
    (RFC 8628 §5.4). The page shows the computer that asked, beside the
    code, so a link someone else sent reads as someone else's computer."""
    _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair", json={"hostname": "eves-laptop", "os_user": "eve" + " " * 3 + "x" * 200}).json()
    body = client.get(f"/v1/connect/{pair['pair_code']}").json()
    assert body["requester"]["hostname"] == "eves-laptop"
    # Stored trimmed and capped: it is a label on a page, not a payload.
    assert body["requester"]["os_user"].startswith("eve") and len(body["requester"]["os_user"]) == 100


def test_connect_context_says_a_loom_pair_approves_a_computer(client, monkeypatch):
    """A loom pairs its self repo (``local/self-<hash>``); the page approves
    the computer and never shows that name. Only the word ``loom`` counts."""
    _account_and_repo(client)
    _login_web(client, monkeypatch)
    loom = client.post("/v1/accounts/pair", json={"repo_full_name": "local/self-e40c7d", "forge": "local", "kind": "loom"}).json()
    assert client.get(f"/v1/connect/{loom['pair_code']}").json()["kind"] == "loom"
    other = client.post("/v1/accounts/pair", json={"repo_full_name": "Gurio/laptop", "kind": "daemon"}).json()
    assert client.get(f"/v1/connect/{other['pair_code']}").json()["kind"] == ""
    assert client.get("/v1/connect/BR-NOPE").json()["kind"] == ""


def test_a_loom_approve_with_the_board_box_ticked_is_the_board_consent(client, monkeypatch):
    """The terminal only ticks the box; the signed-in approve click with it ticked is the yes."""
    from brnrd.models import BoardConsent
    from brnrd.routers.loom import BOARD_LANE

    _login_web(client, monkeypatch)
    asked = client.post("/v1/accounts/pair", json={"repo_full_name": "local/self-a1b2c3", "forge": "local",
                                                   "kind": "loom", "board": True}).json()
    assert client.get(f"/v1/connect/{asked['pair_code']}").json()["board"] is True
    plain = client.post("/v1/accounts/pair", json={"repo_full_name": "Gurio/box", "board": True}).json()
    assert client.get(f"/v1/connect/{plain['pair_code']}").json()["board"] is False

    approve = client.post(f"/v1/connect/{asked['pair_code']}",
                          json={"approve_secret": asked["approve_secret"], "board": True})
    assert approve.status_code == 200 and approve.json()["ok"] is True
    with client.app.state.SessionLocal() as db:
        repo = db.execute(select(Repo).where(Repo.repo_full_name == "local/self-a1b2c3")).scalar_one()
        assert BOARD_LANE in (repo.publish_layers or "")
        assert db.get(BoardConsent, repo.id) is not None

    unticked = client.post("/v1/accounts/pair", json={"repo_full_name": "local/self-d4e5f6", "forge": "local",
                                                      "kind": "loom", "board": True}).json()
    client.post(f"/v1/connect/{unticked['pair_code']}",
                json={"approve_secret": unticked["approve_secret"], "board": False})
    with client.app.state.SessionLocal() as db:
        repo = db.execute(select(Repo).where(Repo.repo_full_name == "local/self-d4e5f6")).scalar_one()
        assert BOARD_LANE not in (repo.publish_layers or "")
        assert db.get(BoardConsent, repo.id) is not None  # answered no: the dashboard does not ask again


def test_connect_context_reports_suggested_repo_from_pair_capabilities(client, monkeypatch):
    """2026-08-06: a daemon pairing from inside a git checkout reports its
    own repo (`gates.cloud._repo_capabilities`) on the initial
    `POST /v1/accounts/pair` — the approval page leads with that instead of
    a blind dropdown. The retired website "enable" click is what this
    replaces; `repos` stays empty here on purpose (nothing connected yet)."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "Gurio/newbox", "branch": "main"}
    ).json()
    r = client.get(f"/v1/connect/{pair['pair_code']}")
    assert r.status_code == 200
    body = r.json()
    assert body["repos"] == []
    assert body["suggested_repo_full_name"] == "Gurio/newbox"


def test_connect_approve_with_no_repo_id_creates_and_binds_the_suggested_repo(client, monkeypatch):
    """The core of the retired "enable a repository" click: approving with
    no `repo_id` (the primary "connect <repo>" button, not the fallback
    dropdown) creates the repo from the pair's own capabilities and binds
    the daemon to it in the same act — no prior website step required."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "Gurio/newbox"}
    ).json()

    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve.status_code == 200
    body = approve.json()
    assert body["ok"] is True
    assert "This computer is connected" in body["notice"]

    with client.app.state.SessionLocal() as db:
        repo = db.execute(select(Repo).where(Repo.repo_full_name == "Gurio/newbox")).scalar_one()
        assert repo.account_id is not None

    polled = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}",
        params={"poll_secret": pair["poll_secret"]},
    ).json()
    assert polled["status"] == "paired"
    assert polled["daemon_token"]
    assert polled["repo_id"] == repo.id


def test_connect_approve_with_no_repo_id_reuses_an_already_connected_repo(client, monkeypatch):
    """Pairing a second daemon for a repo this account already connected
    (by hand, or by an earlier pairing) must bind to the same row, never
    fork a duplicate — `_resolve_or_create_repo_for_pair` finds-before-it-
    creates."""
    repo_id = _account_and_repo(client)  # "Gurio/laptop"
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "Gurio/laptop"}
    ).json()
    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve.status_code == 200
    with client.app.state.SessionLocal() as db:
        rows = db.execute(select(Repo).where(Repo.repo_full_name == "Gurio/laptop")).scalars().all()
        assert len(rows) == 1
        assert rows[0].id == repo_id


def test_connect_approve_with_no_repo_id_and_no_capabilities_is_a_clear_dead_end(client, monkeypatch):
    """A pairing that reported no repo of its own (older CLI, or run outside
    a git checkout) and an account with nothing already connected: the one
    genuine dead end, a clear 422 rather than a 404 "repo not found" that
    reads like a bug."""
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()
    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve.status_code == 422
    assert approve.json()["ok"] is False
    assert "Couldn't tell which repo" in approve.json()["notice"]


def test_connect_context_reports_suggested_forge_from_pair_capabilities(client, monkeypatch):
    """2026-08-06, #1167 backchannel follow-up: a checkout with no GitHub
    remote pairs with a synthesized `local/<slug>-<hash>` identity
    (`gates.cloud.local_repo_identity`) and its own `forge` label — the
    approval page uses this to say "local checkout" instead of letting the
    synthesized name read as a real GitHub org."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "local/laptop-a1b2c3", "forge": "local"}
    ).json()
    r = client.get(f"/v1/connect/{pair['pair_code']}")
    assert r.status_code == 200
    body = r.json()
    assert body["suggested_repo_full_name"] == "local/laptop-a1b2c3"
    assert body["suggested_forge"] == "local"


def test_connect_context_reports_no_forge_for_pairs_that_predate_it(client, monkeypatch):
    """A pair sent with no `forge` field (the pre-2026-08-06 CLI, or a
    GitHub-suggested repo, which never set the capability to begin with)
    reports `""`, never a guessed value."""
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair", json={"repo_full_name": "Gurio/newbox"}).json()
    body = client.get(f"/v1/connect/{pair['pair_code']}").json()
    assert body["suggested_forge"] == ""


def test_connect_approve_with_no_repo_id_creates_a_local_forge_repo(client, monkeypatch):
    """The auto-resolve-and-create path threads `forge` through, not just
    `repo_full_name` — a repo paired with `forge: "local"` must land in the
    database that way, not silently default back to "github"."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "local/laptop-a1b2c3", "forge": "local"}
    ).json()
    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve.status_code == 200
    with client.app.state.SessionLocal() as db:
        repo = db.execute(
            select(Repo).where(Repo.repo_full_name == "local/laptop-a1b2c3")
        ).scalar_one()
        assert repo.forge == "local"
        assert repo.repo_owner == "local"
        assert repo.repo_name == "laptop-a1b2c3"


def test_connect_approve_rejects_an_unrecognised_forge_label(client, monkeypatch):
    """A `forge` outside the known vocabulary falls back to "github" rather
    than persisting an arbitrary word — the shape `_repo_parts` enforces
    (`owner/name`) is necessary but not sufficient; the label itself is
    checked against a closed set."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "Weird/box", "forge": "bitbucket"}
    ).json()
    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve.status_code == 200
    with client.app.state.SessionLocal() as db:
        repo = db.execute(select(Repo).where(Repo.repo_full_name == "Weird/box")).scalar_one()
        assert repo.forge == "github"


def test_connect_context_reports_expired_code(client, monkeypatch):
    _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()
    from datetime import datetime, timedelta, timezone

    with client.app.state.SessionLocal() as db:
        row = db.execute(
            select(PairRequest).where(PairRequest.pair_code == pair["pair_code"])
        ).scalar_one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    r = client.get(f"/v1/connect/{pair['pair_code']}")
    assert r.json()["status"] == "expired"

    approve = client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": "repo_x", "approve_secret": pair["approve_secret"]}
    )
    assert approve.status_code == 410
    assert approve.json() == {"ok": False, "notice": "pair code expired"}

    # Same code, no repo_id (the primary-button path): must still get the
    # real "expired" answer, not the auto-resolve dead-end's 422 — a dead
    # code is not allowed to spend the repo cap trying to auto-create
    # something for an approve that was always going to fail.
    approve_no_id = client.post(f"/v1/connect/{pair['pair_code']}", json={"approve_secret": pair["approve_secret"]})
    assert approve_no_id.status_code == 410
    assert approve_no_id.json() == {"ok": False, "notice": "pair code expired"}


def test_connect_approve_rejects_unknown_code(client, monkeypatch):
    _account_and_repo(client)
    _login_web(client, monkeypatch)
    r = client.post("/v1/connect/BR-NOPE", json={"repo_id": "repo_x"})
    assert r.status_code == 404
    assert r.json() == {"ok": False, "notice": "unknown pair code"}


def test_connect_approve_binds_to_the_sessions_account(client, monkeypatch):
    """The repo lookup is scoped to the session's own account (`approve_core`):
    approving with another account's repo id is a 404, and the pair code
    stays pending — the exact scoping the Jinja form had."""
    _account_and_repo(client)
    other_repo_id = client.post(
        "/v1/accounts/repos",
        json={"repo_full_name": "Intruder/box"},
        headers=brnrd_account_headers(
            client.app, github_id="99999", login="intruder", email="other@example.com"
        ),
    ).json()["repo_id"]
    _login_web(client, monkeypatch)  # session for the _GITHUB_ID account
    pair = client.post("/v1/accounts/pair").json()

    r = client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": other_repo_id, "approve_secret": pair["approve_secret"]}
    )
    assert r.status_code == 404
    assert r.json() == {"ok": False, "notice": "repo not found"}
    with client.app.state.SessionLocal() as db:
        row = db.execute(
            select(PairRequest).where(PairRequest.pair_code == pair["pair_code"])
        ).scalar_one()
        assert row.status == PairRequest.STATUS_PENDING
        assert row.account_id is None


def test_connect_approve_makes_poll_return_token(client, monkeypatch):
    repo_id = _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()

    approve = client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": repo_id, "approve_secret": pair["approve_secret"]}
    )
    assert approve.status_code == 200
    body = approve.json()
    assert body["ok"] is True
    assert "This computer is connected" in body["notice"]
    assert body["telegram"] is None

    # The CLI's poll now returns the freshly minted daemon token.
    polled = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}",
        params={"poll_secret": pair["poll_secret"]},
    ).json()
    assert polled["status"] == "paired"
    assert polled["daemon_token"]
    assert polled["repo_id"] == repo_id
    assert polled["telegram_pair"] is None


def test_connect_approve_is_single_use_after_poll(client, monkeypatch):
    """Once the daemon's poll consumes the code, a second approve is a 409 —
    the same single-use guarantee the Jinja POST had (`approve_core`)."""
    repo_id = _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()
    assert client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": repo_id, "approve_secret": pair["approve_secret"]}
    ).json()["ok"] is True
    client.get(
        f"/v1/accounts/pair/{pair['pair_code']}",
        params={"poll_secret": pair["poll_secret"]},
    )

    again = client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": repo_id, "approve_secret": pair["approve_secret"]}
    )
    assert again.status_code == 409
    assert again.json() == {"ok": False, "notice": "pair code already used"}
    status = client.get(f"/v1/connect/{pair['pair_code']}").json()
    assert status["status"] == "consumed"


def test_connect_approve_leaves_messenger_pairing_to_the_connector_panel(monkeypatch):
    client = _make_client(telegram_bot_username="@brnrd_bot")
    repo_id = _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()

    approve = client.post(
        f"/v1/connect/{pair['pair_code']}", json={"repo_id": repo_id, "approve_secret": pair["approve_secret"]}
    )
    assert approve.status_code == 200
    body = approve.json()
    assert "This computer is connected" in body["notice"]
    assert body["telegram"] is None

    polled = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}",
        params={"poll_secret": pair["poll_secret"]},
    ).json()

    assert polled["telegram_pair"] is None
    with client.app.state.SessionLocal() as db:
        assert db.execute(select(TgPairCode)).scalar_one_or_none() is None


def test_connect_approve_refuses_a_session_that_cannot_prove_it_initiated(client, monkeypatch):
    """A-1, on the surface an attacker would actually use: a browser.

    A signed-in session says *who you are*. It has never said *you are the
    one who asked to pair*, and until the initiator proof existed this route
    treated the two as the same thing — so any signed-in account holding a
    live pair code could bind a stranger's daemon to itself.
    """
    repo_id = _account_and_repo(client)
    _login_web(client, monkeypatch)
    pair = client.post("/v1/accounts/pair").json()

    r = client.post(f"/v1/connect/{pair['pair_code']}", json={"repo_id": repo_id})
    assert r.status_code == 403, r.text
    assert r.json()["ok"] is False
    assert "incomplete" in r.json()["notice"]

    with client.app.state.SessionLocal() as db:
        row = db.execute(
            select(PairRequest).where(PairRequest.pair_code == pair["pair_code"])
        ).scalar_one()
        assert row.status == PairRequest.STATUS_PENDING
        assert row.account_id is None


def test_a_proofless_approve_does_not_spend_the_repo_cap_on_its_way_to_403(client, monkeypatch):
    """The no-`repo_id` path auto-*creates* the repo the pairing named before
    approving it. An approve that is already going to be refused must not
    get that side effect — same rule the expired/consumed codes have had
    since 2026-08-06, now extended to a missing initiator proof."""
    _login_web(client, monkeypatch)
    pair = client.post(
        "/v1/accounts/pair", json={"repo_full_name": "Gurio/newbox"}
    ).json()

    approve = client.post(f"/v1/connect/{pair['pair_code']}", json={})
    assert approve.status_code == 403, approve.text
    with client.app.state.SessionLocal() as db:
        assert (
            db.execute(
                select(Repo).where(Repo.repo_full_name == "Gurio/newbox")
            ).scalar_one_or_none()
            is None
        )


def test_the_approval_fragment_survives_the_sign_in_detour(client):
    """The proof rides the URL fragment, and an unauthenticated reader is
    sent through `/login?next=…` before they can approve. `_safe_next` is the
    one backend link in that chain that could silently eat it — a fragment is
    same-site, carries no authority of its own, and must come back whole."""
    from brnrd.routers._session import _safe_next

    assert _safe_next("/connect/BR-1234#s3cr3t") == "/connect/BR-1234#s3cr3t"
    # ...without loosening the off-site guards it exists for.
    assert _safe_next("//evil.example/#s") == "/"
    assert _safe_next("/\\evil.example#s") == "/"
