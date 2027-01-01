"""Browser-session auth and HTML-flow routes for the brnrd dashboard.

These pages render inline HTML from ``_message_response`` below — there is
no Jinja dependency and no template directory. The last Jinja content page,
``config_approve.html``, became the SvelteKit ``/config-approve/[request_id]``
route (#327), following the earlier ``/connect/[code]`` port.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from brnrd import home_access, ids, oauth, terms
from brnrd.auth import get_db
from brnrd.models import Account, ConfigChangeRequest, GitHubInstallation, PairRequest, Repo, TermsAcceptance
from brnrd.routers.accounts import SESSION_TTL, account_for_github_identity, issue_session_token
from brnrd.routers.config_approval import decide_core as decide_config_change
from brnrd.routers.pairing import (
    approve_core,
    approve_ios,
    initiator_proof_ok,
    pair_board,
    pair_kind,
    pair_requester,
    pair_suggested_forge,
    pair_suggested_repo_full_name,
)

from ._session import (
    _account_id,
    _accepted_terms,
    _clear_oauth_cookies,
    _cookie_secure,
    _general_terms_accept_url,
    _github_oauth_ready,
    _needs_terms,
    _oauth_redirect_uri,
    _repos,
    _resolve_or_create_repo_for_pair,
    _safe_next,
    _start_login_installation_sync,
    _terms_status,
)

router = APIRouter(tags=["web"])

# Static files live at src/brnrd/static/ (one package level up from routers/).
_STATIC_DIR = Path(__file__).parent.parent / "static"

_PAIR_FAILURE_WINDOW_S = 60.0
_PAIR_FAILURE_LIMIT = 8
_pair_failures: dict[str, deque[float]] = defaultdict(deque)
_pair_failures_lock = threading.Lock()


def _pair_attempt_key(request: Request, account_id: str) -> str:
    host = request.client.host if request.client is not None else "unknown"
    return f"{account_id}:{host}"


def _pair_attempt_allowed(key: str) -> bool:
    now = time.monotonic()
    with _pair_failures_lock:
        failures = _pair_failures[key]
        while failures and now - failures[0] > _PAIR_FAILURE_WINDOW_S:
            failures.popleft()
        return len(failures) < _PAIR_FAILURE_LIMIT


def _record_pair_failure(key: str) -> None:
    with _pair_failures_lock:
        _pair_failures[key].append(time.monotonic())


def _compute_asset_version() -> str:
    """Content hash for cache-busting the one stylesheet these pages link.

    A real content change mints a new URL/cache key; an empty ``v=`` would let
    Cloudflare keep serving stale bytes across deployments.

    The hash covers exactly the files the URL it stamps can serve — one, today.
    It used to also fold in ``dashboard.css``, a Jinja-era sheet no page had
    linked since the templates were removed, so editing a file nobody loaded
    invalidated the cache key of the file everyone did (#850). If a second
    stylesheet is ever linked from here, add it to both places at once.
    """
    h = hashlib.sha256()
    try:
        h.update((_STATIC_DIR / "app.css").read_bytes())
    except OSError:
        pass
    return h.hexdigest()[:12]


_ASSET_VERSION = _compute_asset_version()


def _esc(value: str) -> str:
    """Minimal HTML-escape for inline rendering."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _message_response(
    *,
    title: str,
    heading: str,
    message: str,
    severity: str = "neutral",
    eyebrow: str = "",
    action_url: str = "",
    action_label: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    """Inline HTML response replacing ``message.html`` Jinja renders.

    Preserves: status codes and CSS cache-busting. These pages link exactly
    one stylesheet — the cascade bug ``test_non_dashboard_pages`` guarded
    against needed a second sheet to leak onto them, and there is no longer a
    second sheet to leak (#850).
    """
    css_url = f"/static/app.css?v={_ASSET_VERSION}"
    eyebrow_html = f'<p class="eyebrow">{_esc(eyebrow)}</p>' if eyebrow else ""
    action_html = ""
    if action_url and action_label:
        action_html = f'<a class="button button-secondary" href="{_esc(action_url)}">{_esc(action_label)}</a>'
    flow_lockup = (
        '<header class="flow-lockup" aria-label="brnrd">'
        '<a class="flow-wordmark" href="/">brnrd</a>'
        '<span class="flow-context">local daemon / cloud account</span>'
        "</header>"
    )
    body = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "  <head>\n"
        '    <meta charset="utf-8">\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"    <title>{_esc(title)}</title>\n"
        f'    <link rel="stylesheet" href="{css_url}">\n'
        "  </head>\n"
        '  <body class="app-page">\n'
        '    <main class="state-shell" aria-labelledby="state-title">\n'
        f"      {flow_lockup}\n"
        f'      <section class="panel state-panel state-{_esc(severity)}">\n'
        f"        {eyebrow_html}\n"
        f'        <h1 id="state-title">{_esc(heading)}</h1>\n'
        f'        <p class="panel-copy">{_esc(message)}</p>\n'
        f"        {action_html}\n"
        "      </section>\n"
        "    </main>\n"
        "  </body>\n"
        "</html>"
    )
    return HTMLResponse(content=body, status_code=status_code)


@router.get("/v1/dashboard/login-context")
def login_context_api(request: Request, next: str = "/", switch: bool = False, db: Session = Depends(get_db)) -> JSONResponse:
    """Context for the SPA /login page (#327 Jinja-removal, /login slice)."""
    safe_next = _safe_next(next)
    account_id = _account_id(request, db)
    account = db.get(Account, account_id) if account_id else None
    return JSONResponse(
        {
            "authenticated": account is not None,
            "github_login": account.github_login if account else None,
            "switch_account": switch,
            "oauth_ready": _github_oauth_ready(request),
            "signin_url": f"/auth/github/start?next={quote(safe_next, safe='/')}" + ("&switch=1" if switch else ""),
            "next": safe_next,
        }
    )


# `/login` used to 308 to "/" here (bare-uvicorn shim, dead in production
# where the then-PaaS router owned the path). Removed with #847 — the app
# serves the SPA now, and `src/frontend/src/routes/login/` is the real page.


@router.get("/logout")
def logout(request: Request):
    """Clear the session cookie and redirect to ``/login``."""
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(request.app.state.settings.session_cookie, samesite="lax", secure=_cookie_secure(request))
    return resp


@router.get("/v1/dashboard/terms-status")
def terms_status_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    account_id = _account_id(request, db)
    account = db.get(Account, account_id) if account_id is not None else None
    return JSONResponse(_terms_status(db, account))


_ACCEPT_NOTICE = {
    terms.DOC_TOS: "You need to accept the Terms of Service before continuing.",
    terms.DOC_HOSTED: "You need to accept the beta hosted-execution terms before continuing.",
}


@router.post("/v1/terms/accept")
def terms_accept_api(
    request: Request,
    payload: dict[str, object] | None = Body(None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Record that this account accepted one named document (#735).

    The row carries the sha256 of the text as pinned right now, not a version
    string alone — the acceptance has to be able to reproduce what was
    accepted, and ``hosted_terms_version`` could not. ``document`` defaults to
    the hosted addendum so the existing widget's payload keeps working; a
    caller that omits it is, by construction, the page that predates the ToS
    gate.

    Re-accepting the same version is idempotent rather than an error: the
    first row is the evidence and a second click must not disturb its
    timestamp.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    body = payload or {}
    # Omitted means the addendum — that payload is the pre-#735 widget, which
    # predates the field. *Present but malformed* is not the same thing and
    # must not silently become a consent record for a document the caller
    # never named (#569).
    #
    # The discriminator is key presence, not the value: `.get()` cannot tell
    # `{}` from `{"document": null}`, and `or` would additionally fold "", 0
    # and false into the default. Anything present falls through to the
    # whitelist below and is refused there.
    kind = terms.DOC_HOSTED if "document" not in body else str(body["document"])
    if kind not in terms.kinds():
        return JSONResponse({"ok": False, "notice": f"Unknown document: {kind}."}, status_code=400)
    if body.get("accept_terms") != "yes":
        return JSONResponse({"ok": False, "notice": _ACCEPT_NOTICE[kind]}, status_code=400)

    doc = terms.current(kind)
    existing = _accepted_terms(db, account_id, kind)
    if existing is None:
        db.add(
            TermsAcceptance(
                id=ids.terms_acceptance_id(),
                account_id=account_id,
                document=kind,
                version=doc.version,
                sha256=doc.sha256,
                accepted_at=datetime.now(timezone.utc),
            )
        )
        try:
            db.commit()
        except IntegrityError:
            # Read-then-insert is not atomic, and `uq_terms_acceptance` is the
            # thing that actually enforces one row per (account, document,
            # version). Two tabs racing means the constraint fires on the
            # loser — but the acceptance it was trying to record is on disk,
            # written by the winner. Reporting 500 for a click that succeeded
            # would be a lie about the record's state, so the loser reports
            # what is true: accepted. This is what makes the endpoint
            # idempotent under concurrency and not just under sequence.
            db.rollback()
    return JSONResponse({"ok": True, "document": kind, "version": doc.version, "sha256": doc.sha256})


# `GET /terms/accept` used to 308 to the hosted-execution page here, covering
# OAuth links minted before #569 moved that document. Removed with #847: those
# links expired weeks ago, and it was the one backend route standing inside a
# namespace the SPA owns (`/terms`), which would have forced a hand-written
# exception into the very mechanism that replaces hand-written exceptions.
# `_terms_accept_url` (routers/_session.py) still mints the live URL.


@router.get("/auth/github/start")
def github_login_start(request: Request, next: str = "/", switch: bool = False):
    if not _github_oauth_ready(request):
        return _message_response(
            title="Login unavailable",
            eyebrow="Configuration required",
            heading="GitHub login is not configured",
            message="Set the brnrd GitHub OAuth client id and secret.",
            action_url="/login",
            action_label="Back to login",
            severity="warning",
            status_code=503,
        )
    state = oauth.new_state()
    verifier, challenge = oauth.new_pkce_pair()
    s = request.app.state.settings
    resp = RedirectResponse(oauth.authorize_url(s, state=state, redirect_uri=_oauth_redirect_uri(request), code_challenge=challenge, select_account=switch), status_code=303)
    secure = _cookie_secure(request)
    resp.set_cookie(s.oauth_state_cookie, state, httponly=True, samesite="lax", secure=secure, max_age=s.oauth_state_ttl_s)
    resp.set_cookie(s.oauth_pkce_cookie, verifier, httponly=True, samesite="lax", secure=secure, max_age=s.oauth_state_ttl_s)
    resp.set_cookie(s.oauth_next_cookie, _safe_next(next), httponly=True, samesite="lax", secure=secure, max_age=s.oauth_state_ttl_s)
    if switch:
        resp.set_cookie(s.oauth_switch_cookie, "1", httponly=True, samesite="lax", secure=secure, max_age=s.oauth_state_ttl_s)
    else:
        resp.delete_cookie(s.oauth_switch_cookie, samesite="lax", secure=secure)
    return resp


# A first login has no installation rows, and the page it lands on would show
# none: the callback waits on the sync that long, and no longer.
LOGIN_FIRST_SYNC_WAIT_S = 2.0


@router.get("/auth/github/callback")
def github_login_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None, db: Session = Depends(get_db)):
    s = request.app.state.settings
    t0 = time.monotonic()
    expected_state = request.cookies.get(s.oauth_state_cookie)
    verifier = request.cookies.get(s.oauth_pkce_cookie)
    next_url = _safe_next(request.cookies.get(s.oauth_next_cookie, "/"))
    retry = {"next": next_url}
    if request.cookies.get(s.oauth_switch_cookie) == "1":
        retry["switch"] = "1"
    retry_url = "/login?" + urlencode(retry)
    verified = bool(state and expected_state and verifier and hmac.compare_digest(state, expected_state))
    if error == "access_denied" and verified:
        return _message_response(
            title="Sign-in canceled",
            heading="GitHub authorization canceled",
            message="You can try again whenever you’re ready.",
            action_url=retry_url,
            action_label="Try again",
        )
    if not code or not verified or error:
        return _message_response(
            title="Login failed",
            eyebrow="GitHub verification",
            heading="Could not verify GitHub login",
            message="The browser session did not match the OAuth callback.",
            action_url=retry_url,
            action_label="Try again",
            severity="error",
            status_code=400,
        )
    try:
        identity = oauth.resolve_identity(s, code=code, redirect_uri=_oauth_redirect_uri(request), code_verifier=verifier)
    except oauth.OAuthError as exc:
        return _message_response(
            title="Login failed",
            eyebrow="GitHub provider",
            heading="GitHub login failed",
            message=str(exc),
            action_url=retry_url,
            action_label="Try again",
            severity="error",
            status_code=502,
        )
    from . import apple_signin

    if next_url.startswith(apple_signin.LINK_PREFIX):
        proof = request.app.state.apple_client is not None and apple_signin.accept_github_proof(
            db, next_url.removeprefix(apple_signin.LINK_PREFIX), identity.github_id,
        )
        destination = "brnrd://apple-link/failed"
        if proof:
            destination = "brnrd://apple-link/ready?" + urlencode({"proof": proof})
        result = RedirectResponse(destination, status_code=303, headers={"Cache-Control": "no-store"})
        for cookie in (s.oauth_state_cookie, s.oauth_pkce_cookie, s.oauth_next_cookie, s.oauth_switch_cookie):
            result.delete_cookie(cookie, samesite="lax", secure=_cookie_secure(request))
        return result
    t_oauth = time.monotonic()
    account = account_for_github_identity(db, identity)
    t_account = time.monotonic()
    if identity.access_token and s.github_app_id and s.github_app_private_key_b64:
        # Installation discovery is a convenience of login, not an
        # authentication prerequisite, so the redirect does not wait on it,
        # except briefly on a first login (LOGIN_FIRST_SYNC_WAIT_S).
        first = db.query(GitHubInstallation.id).filter(GitHubInstallation.account_id == account.id).first() is None
        sync = _start_login_installation_sync(request, account.id, identity.access_token)
        if first and sync is not None:
            sync.join(timeout=LOGIN_FIRST_SYNC_WAIT_S)
    t_sync = time.monotonic()
    raw = issue_session_token(db, account)
    # Authentication does not gate on the hosted-execution beta terms (#664).
    # Those terms apply "when HugiMuni SAS operates brnrd-hosted compute for
    # your account" — a condition login cannot evaluate and, for a
    # local-execution account, never satisfies. Acceptance belongs at the
    # surface that offers hosted execution; the `hosted-execution` entry of
    # `_terms_status()` is what that surface reads when it exists.
    #
    # The *general* Terms of Service are the opposite case, and #735 is where
    # the distinction earns its keep: they govern using brnrd.dev at all, so
    # login is precisely the moment the condition is satisfiable, and until
    # now nothing asked. A user who owes acceptance is routed to /terms with
    # their original destination carried in `next=`, so accepting resumes the
    # journey rather than ending it. The session cookie is still set — the
    # accept endpoint needs it, and a gate that logged you out to ask you a
    # question could never be answered.
    if _needs_terms(db, account, terms.DOC_TOS):
        next_url = _general_terms_accept_url(next_url)
    resp = RedirectResponse(url=next_url, status_code=303)
    resp.set_cookie(s.session_cookie, raw, httponly=True, samesite="lax", secure=_cookie_secure(request), max_age=int(SESSION_TTL.total_seconds()))
    _clear_oauth_cookies(resp, request)
    t_end = time.monotonic()
    print(
        f"[brnrd] github login callback account={account.id} ms"
        f" oauth={(t_oauth - t0) * 1000:.0f} account={(t_account - t_oauth) * 1000:.0f}"
        f" sync_wait={(t_sync - t_account) * 1000:.0f} session={(t_end - t_sync) * 1000:.0f}"
        f" total={(t_end - t0) * 1000:.0f}"
    )
    return resp


def _get_pair_row(db: Session, code: str) -> PairRequest | None:
    from sqlalchemy import select

    return db.execute(select(PairRequest).where(PairRequest.pair_code == code)).scalar_one_or_none()


def _pair_code_status(db: Session, code: str, pair: PairRequest | None = None) -> str:
    """Classify a pair code the way ``pairing._get_pair`` + ``approve_core`` would.

    Mirrors the exact check order of the POST path (unknown → expired →
    consumed → live status) so the GET context and a subsequent approve
    can never disagree about the same code. ``pair`` lets a caller that
    already fetched the row (the GET context handler, to also read its
    capabilities) pass it straight through instead of a second query.
    """
    if pair is None:
        pair = _get_pair_row(db, code)
    if pair is None:
        return "unknown"
    expires = pair.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        return "expired"
    return pair.status


_IPHONE_PROOF_COOKIE = "brnrd_iphone_approval"
_PAIR_NO_STORE = {"Cache-Control": "no-store"}


@router.post("/v1/connect/{code}/iphone-entry")
def iphone_entry(
    code: str, request: Request, payload: dict[str, object] = Body(...), db: Session = Depends(get_db),
) -> JSONResponse:
    """Hold verified iPhone proof across browser sign-in without a return fragment."""
    attempt_key = _pair_attempt_key(request, "iphone-entry")
    if not _pair_attempt_allowed(attempt_key):
        return JSONResponse({}, status_code=429, headers=_PAIR_NO_STORE)
    proof = str(payload.get("approve_secret") or "")
    pair = _get_pair_row(db, code)
    if pair is None or pair_kind(pair) != "ios" or not initiator_proof_ok(pair, proof):
        _record_pair_failure(attempt_key)
        return JSONResponse({}, status_code=404, headers=_PAIR_NO_STORE)
    status = _pair_code_status(db, code, pair)
    if status != "pending":
        return JSONResponse({}, status_code=410 if status == "expired" else 409, headers=_PAIR_NO_STORE)
    response = JSONResponse({"ok": True}, headers=_PAIR_NO_STORE)
    response.set_cookie(
        _IPHONE_PROOF_COOKIE, proof, path=f"/v1/connect/{quote(code, safe='')}",
        httponly=True, secure=_cookie_secure(request), samesite="strict",
        max_age=request.app.state.settings.pair_ttl_s,
    )
    return response


@router.get("/v1/connect/{code}")
def connect_context_api(code: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Context for the SPA /connect/[code] page (#327 Jinja-removal, /connect slice).

    Session-authenticated exactly like the retired Jinja ``connect_page``:
    no session → 401 (the SPA renders the sign-in link with
    ``next=/connect/{code}``, replacing the old 303 redirect). The code
    status only reveals distinctions the POST path already exposed to any
    signed-in browser (404 unknown / 410 expired / 409 used).
    """
    account_id = _account_id(request, db)
    if account_id is None:
        body: dict[str, object] = {"detail": "unauthenticated"}
        if request.cookies.get(_IPHONE_PROOF_COOKIE):
            body["iphone_handoff"] = True
        return JSONResponse(body, status_code=401, headers=_PAIR_NO_STORE)
    attempt_key = _pair_attempt_key(request, account_id)
    if not _pair_attempt_allowed(attempt_key):
        return JSONResponse({"detail": "too many pairing attempts — wait a minute"}, status_code=429)
    pair = _get_pair_row(db, code)
    if pair is None:
        _record_pair_failure(attempt_key)
    account = db.get(Account, account_id)
    repos = _repos(db, account_id)
    # The repo the connecting checkout already named (#the-enable-button-that-
    # never-enabled-anything): a daemon paired from inside a git checkout
    # reports its own remote, and the approval page leads with "connect
    # *this* repo" instead of a blind dropdown. `""` when the pair predates
    # capabilities, ran with none detected, or the code is already dead —
    # the frontend falls back to picking from `repos` in every such case,
    # unchanged from before this existed.
    suggested = pair_suggested_repo_full_name(pair) if pair is not None else ""
    suggested_forge = pair_suggested_forge(pair) if pair is not None else ""
    kind = pair_kind(pair) if pair is not None else ""
    terms_url = (
        _general_terms_accept_url(f"/connect/{quote(code, safe='')}")
        if kind == "ios" and account and _needs_terms(db, account, terms.DOC_TOS)
        else ""
    )
    return JSONResponse(
        {
            "code": code,
            "github_login": account.github_login if account else None,
            "status": _pair_code_status(db, code, pair),
            "repos": [{"id": repo.id, "repo_full_name": repo.repo_full_name} for repo in repos],
            "suggested_repo_full_name": suggested,
            "suggested_forge": suggested_forge,
            "kind": kind,
            "terms_url": terms_url,
            "iphone_handoff": (
                kind == "ios" and initiator_proof_ok(pair, request.cookies.get(_IPHONE_PROOF_COOKIE, ""))
            ),
            "board": pair_board(pair) if pair is not None else False,
            "requester": pair_requester(pair) if pair is not None else {"hostname": "", "os_user": ""},
        },
        headers=_PAIR_NO_STORE,
    )


@router.post("/v1/connect/{code}", dependencies=[Depends(home_access.session_gate)])
def connect_approve_api(
    code: str,
    request: Request,
    payload: dict[str, object] | None = Body(None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Approve a daemon pair code (#327 Jinja-removal, /connect slice).

    JSON transport for the retired Jinja ``connect_submit`` — the auth and
    approval semantics are ``approve_core``'s: session required, initiator
    proof required (403), code expiry (410), single approval (409), and the
    repo lookup scoped to the session's own account (404 on any other
    account's repo).

    ``approve_secret`` is the proof the pairing daemon minted and the
    approval page read out of its URL fragment. A signed-in session is *not*
    sufficient here and never was meant to be — it says who you are, not
    that you are the one who asked to pair.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    return approve_computer(request, db, account_id, code, payload)


def approve_computer(
    request: Request, db: Session, account_id: str, code: str,
    payload: dict[str, object] | None, *, phone: bool = False,
) -> JSONResponse:
    attempt_key = _pair_attempt_key(request, account_id)
    if not _pair_attempt_allowed(attempt_key):
        return JSONResponse({"ok": False, "notice": "too many pairing attempts — wait a minute"}, status_code=429)
    repo_id = str((payload or {}).get("repo_id") or "")
    approve_secret = str((payload or {}).get("approve_secret") or "")
    pair_for_attempt = _get_pair_row(db, code)
    is_iphone = pair_for_attempt is not None and pair_kind(pair_for_attempt) == "ios"
    use_handoff = is_iphone and not phone and (payload or {}).get("iphone_handoff") is True
    if use_handoff and not approve_secret:
        approve_secret = request.cookies.get(_IPHONE_PROOF_COOKIE, "")
    if pair_for_attempt is None or not initiator_proof_ok(pair_for_attempt, approve_secret):
        _record_pair_failure(attempt_key)
    from fastapi import HTTPException

    if is_iphone:
        if phone:
            return JSONResponse({"ok": False, "notice": "Enter a computer’s pairing code."}, status_code=404)
        if use_handoff and _needs_terms(db, db.get(Account, account_id), terms.DOC_TOS):
            return JSONResponse({"ok": False, "notice": _ACCEPT_NOTICE[terms.DOC_TOS]}, status_code=403)
        try:
            approve_ios(db, account_id, code, approve_secret)
        except HTTPException as exc:
            return JSONResponse({"ok": False, "notice": str(exc.detail)}, status_code=exc.status_code)
        response = JSONResponse({"ok": True, "notice": "Your iPhone is connected. Return to the app."})
        if use_handoff:
            response.delete_cookie(
                _IPHONE_PROOF_COOKIE, path=f"/v1/connect/{quote(code, safe='')}",
                httponly=True, secure=_cookie_secure(request), samesite="strict",
            )
        return response

    if not repo_id:
        # No explicit pick — the reader clicked the primary "connect <repo>"
        # button rather than choosing from the fallback dropdown. Bind (and,
        # first time, create) the repo the pairing daemon itself reported;
        # this is the one place a website click used to be required before
        # any of this could happen ("enable a repository"). Only attempted
        # on a *live* code: an expired/consumed/unknown one must not have
        # the side effect of materializing a repo (and spending the repo
        # cap) for an approve that is about to fail anyway — falling
        # through with `repo_id` still empty lets `approve_core` below give
        # its own accurate 410/409/404 for those, unchanged from before
        # this existed.
        #
        # Two narrowings since: `approved` is no longer approvable at all
        # (single approval, `approve_core`), and an approve carrying no
        # valid initiator proof is going to be a 403 — so neither may spend
        # the repo cap on the way to its own refusal. The same
        # `initiator_proof_ok` the approve itself uses decides it, so the
        # two can't drift apart.
        account = db.get(Account, account_id)
        pair = _get_pair_row(db, code)
        live = (
            pair is not None
            and _pair_code_status(db, code, pair) == PairRequest.STATUS_PENDING
            and initiator_proof_ok(pair, approve_secret)
        )
        if live:
            repo = _resolve_or_create_repo_for_pair(request, db, account, pair) if account is not None else None
            if repo is None:
                return JSONResponse(
                    {
                        "ok": False,
                        "notice": (
                            "Couldn't tell which repo this is — this pairing code carries no "
                            "repo name (an older CLI, or `brnrd account connect` run outside a "
                            "git checkout). Pick one below, or connect a repo manually first."
                        ),
                    },
                    status_code=422,
                )
            repo_id = repo.id
    try:
        repo_id = approve_core(db, account_id, code, repo_id, approve_secret)
    except HTTPException as exc:
        return JSONResponse({"ok": False, "notice": str(exc.detail)}, status_code=exc.status_code)
    board = (payload or {}).get("board")
    approved_pair = _get_pair_row(db, code)
    if isinstance(board, bool) and approved_pair is not None and pair_kind(approved_pair) == "loom":
        # The board box on a loom's approve page: the signed-in person's answer, same as /v1/loom/consent.
        from .loom import answer_board

        repo = db.get(Repo, repo_id)
        if repo is not None:
            answer_board(db, repo, board)
            db.commit()
    return JSONResponse(
        {
            "ok": True,
            "notice": "This computer is connected. You can return to your terminal.",
            # Door pairing is owned by the shared connector panel. Minting a
            # Telegram code here created an invisible duplicate code whenever
            # the user did not choose Telegram immediately.
            "telegram": None,
        }
    )


# `/connect/{code}` used to 308 to "/" here — same bare-uvicorn shim as
# `/login`, removed with #847. `src/frontend/src/routes/connect/[code]/` is
# the page, and the app now serves it.


def _config_change_request_view(db: Session, request_id: str) -> ConfigChangeRequest | None:
    return db.get(ConfigChangeRequest, request_id)


def _config_change_response(row: ConfigChangeRequest, repo: Repo | None) -> dict[str, object]:
    """The shared SPA view of an account-owned config-change request."""
    return {
        "id": row.id,
        "repo_label": repo.repo_full_name if repo else row.repo_id,
        "config_key": row.config_key,
        "current_value": row.current_value,
        "requested_value": row.requested_value,
        "reason": row.reason,
        "status": row.status,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


def _config_change_notice(row: ConfigChangeRequest, repo: Repo | None) -> str:
    repo_label = repo.repo_full_name if repo else row.repo_id
    if row.status == ConfigChangeRequest.STATUS_EXPIRED:
        return f"This request to change `{row.config_key}` on {repo_label} expired before a decision was made. No change applied."
    if row.status == ConfigChangeRequest.STATUS_APPROVED:
        return f"Approved. Your daemon will set `{row.config_key}` to `{row.requested_value}` on {repo_label} the next time it checks in."
    return f"Rejected. `{row.config_key}` on {repo_label} stays at `{row.current_value}`."


@router.get("/v1/config-approve/{request_id}")
def config_approve_context_api(request_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Session-scoped context for the SPA config-approval page.

    The 404 deliberately covers both absent and cross-account rows, as the
    Jinja flow did, so a signed-in account cannot learn another account's
    request details. The SPA supplies the safe ``next=`` path on a 401.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    row = _config_change_request_view(db, request_id)
    if row is None or row.account_id != account_id:
        return JSONResponse({"detail": "unknown config-change request"}, status_code=404)
    repo = db.get(Repo, row.repo_id)
    return JSONResponse(_config_change_response(row, repo))


@router.post("/v1/config-approve/{request_id}")
def config_approve_decide_api(
    request_id: str,
    request: Request,
    payload: dict[str, object] | None = Body(None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """JSON transport for the SPA; ``decide_core`` retains all decisions."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    approve = str((payload or {}).get("decision") or "").strip().lower() == "approve"
    from fastapi import HTTPException

    try:
        row = decide_config_change(db, account_id, request_id, approve=approve)
    except HTTPException as exc:
        return JSONResponse({"ok": False, "notice": str(exc.detail)}, status_code=exc.status_code)
    repo = db.get(Repo, row.repo_id)
    return JSONResponse({"ok": True, "notice": _config_change_notice(row, repo), "request": _config_change_response(row, repo)})


# `/config-approve/{request_id}` used to 308 to "/" here — the last of the
# bare-uvicorn shims, removed with #847.
# `src/frontend/src/routes/config-approve/[request_id]/` is the page.
