"""Bearer-token authentication dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Token
from .security import hash_token


@dataclass
class Principal:
    token: Token

    @property
    def account_id(self) -> str:
        return self.token.account_id

    @property
    def repo_id(self) -> str | None:
        return self.token.repo_id


def release_read(db: Session, principal: Principal) -> None:
    """End the request session's transaction before the request waits.

    ``get_db`` is a yield dependency: its session stays open until the
    response is sent, and the ``Token`` read in ``_resolve`` keeps a lock on
    ``tokens`` for as long as its transaction lives. Through a 25 s inbox
    long-poll that lock starved every deploy whose startup migration had a
    real change to make (deploy-gap, 2026-12-08). The token is detached
    first so its already-loaded columns stay readable; it has no
    relationships to lazy-load, and nothing after a wait writes to it.
    """
    if principal.token in db:
        db.expunge(principal.token)
    db.rollback()


def get_db(request: Request) -> Session:
    session_factory = request.app.state.SessionLocal
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def _bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return authorization[7:].strip()


def token_expired(token: Token) -> bool:
    """Has this token passed its ``expires_at``?

    One implementation, because there were three copies of "resolve a caller
    from a credential" and only two of them checked expiry: the bearer path
    here and the cookie path in ``routers/_session.py`` did,
    ``routers/github_app.py`` did not, so an expired session cookie still
    authenticated against the GitHub App sync surface indefinitely. The
    predicate now lives at the layer both callers already import (#764
    follow-up) rather than being re-derived per router.

    ``expires_at`` is naive-UTC on SQLite and aware on Postgres, so it is
    normalized before comparison; a ``None`` expiry means non-expiring.
    """
    expires_at = token.expires_at
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at < datetime.now(timezone.utc)


def account_id_from_session_cookie(request: Request, db: Session) -> str | None:
    """Account behind this request's session cookie, or ``None``.

    The cookie twin of ``_resolve``: same three questions (does the token
    exist, is it revoked, has it expired), answered once. Returns ``None``
    rather than raising because both callers turn an absent session into a
    redirect to ``/login``, not a JSON 401.
    """
    cookie = request.cookies.get(request.app.state.settings.session_cookie)
    if not cookie:
        return None
    token = db.execute(select(Token).where(Token.token_hash == hash_token(cookie), Token.kind == Token.KIND_SESSION)).scalar_one_or_none()
    if token is None or token.revoked or token_expired(token):
        return None
    return token.account_id


def _resolve(db: Session, raw: str) -> Token:
    token = db.execute(select(Token).where(Token.token_hash == hash_token(raw))).scalar_one_or_none()
    if token is None or token.revoked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid token")
    if token_expired(token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="expired token")
    return token


def require_account(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    token = _resolve(db, _bearer(authorization))
    if token.kind not in Token.ACCOUNT_KINDS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account credential required")
    return Principal(token=token)


def require_account_or_session(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    """`require_account`, extended to the browser session cookie.

    Bearer wins when present (API clients keep their exact contract). With no
    Authorization header, the ``brnrd_session`` cookie — the same ``Token`` row
    ``routers/_session.py`` resolves for the dashboard — yields the account
    principal, so the SPA can call the billing surface through the seam it
    already authenticates with.

    CSRF posture, deliberate: the session cookie is issued ``HttpOnly`` +
    ``SameSite=Lax`` (routers/web_auth.py) and the app registers no CORS
    middleware, so a cross-site page can neither read responses nor attach the
    cookie to a POST. Only session-kind tokens ride this path — an API-key
    token in a cookie is refused rather than silently honored.
    """
    if authorization is None:
        cookie = request.cookies.get(request.app.state.settings.session_cookie)
        if cookie:
            token = _resolve(db, cookie)
            if token.kind != Token.KIND_SESSION:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="session credential required")
            return Principal(token=token)
    return require_account(authorization=authorization, db=db)


def require_ios(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    token = _resolve(db, _bearer(authorization))
    if token.kind != Token.KIND_IOS:
        raise HTTPException(status_code=403, detail="iPhone session required")
    return Principal(token=token)


def require_daemon(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Principal:
    token = _resolve(db, _bearer(authorization))
    if token.kind != Token.KIND_DAEMON:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="daemon token required")
    return Principal(token=token)
