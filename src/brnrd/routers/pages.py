"""Capability URLs for a resident's HTML page.

``GET /p/<token>`` serves the bytes a loom stored with ``PUT /v1/daemons/pages/<token>``.
No session: the link is the key, the same shape as ``/r/{token}``, because the
page is opened from a chat whose browser holds no brnrd.dev session. The
response headers come from :func:`brr.loom.runtime.pages.page_headers`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from brr.loom.runtime.pages import PAGE_DAYS, PAGE_MAX, SHA_RE, name_ok, page_headers, token_ok

# One account's live pages. Past this the next new token is a 413; a republish is not.
PAGE_ACCOUNT_CAP = 100

from .. import limits
from ..auth import get_db
from ..models import LivePage

router = APIRouter(tags=["pages"])

def _not_found() -> Response:
    return Response(content=b"not found", status_code=404, media_type="text/plain")


def declared_over_cap(header: str | None) -> bool:
    """True when Content-Length says the body is over 2 MB, or is not a length.

    Missing means chunked: the reader still stops past the cap.
    """
    if header is None or header == "":
        return False
    try:
        size = int(header)
    except (TypeError, ValueError):
        return True
    return size < 0 or size > PAGE_MAX


def drop_pages(db: Session, account_id: str, repo_id: str | None) -> None:
    """Delete this account's pages for one repo. The caller commits."""
    stmt = delete(LivePage).where(LivePage.account_id == account_id)
    if repo_id is not None:
        stmt = stmt.where(LivePage.repo_id == repo_id)
    db.execute(stmt)


def _as_utc(when: datetime) -> datetime:
    """The same instant as an aware UTC datetime. A naive value is already UTC."""
    if when.tzinfo is None:
        return when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def _expired_at(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return True
    return _as_utc(expires_at) <= now


def page_expired(row: LivePage, *, now: datetime | None = None) -> bool:
    return _expired_at(row.expires_at, now or datetime.now(timezone.utc))


def drop_expired(db: Session, account_id: str, *, now: datetime | None = None) -> None:
    """Delete this account's expired rows by token. The caller commits.

    The select names token and expires_at. It does not load the body: a publish
    must not pull up to 100 pages of 2 MB into the process to compare a date.
    """
    when = now or datetime.now(timezone.utc)
    rows = db.execute(
        select(LivePage.token, LivePage.expires_at).where(LivePage.account_id == account_id)
    ).all()
    dead = [token for token, expires_at in rows if _expired_at(expires_at, when)]
    if dead:
        db.execute(delete(LivePage).where(LivePage.token.in_(dead)))


async def read_capped(request: Request) -> bytes:
    """The body, stopping past 2 MB so a small Content-Length cannot sneak a larger one."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > PAGE_MAX:
            raise HTTPException(status_code=413, detail="a page is at most 2 MB")
        chunks.append(chunk)
    return b"".join(chunks)


def store_page(db: Session, *, token: str, account_id: str, repo_id: str | None,
               name: str, sha: str, body: bytes) -> None:
    """Insert or replace one token. A token another account already holds is a 404.

    Expired rows for this account go first, so they do not consume the cap.
    The next new token past the cap is a 413; replacing one this account holds is not.
    """
    drop_expired(db, account_id)
    db.flush()  # sessions run autoflush=False; the cap must not count a row just deleted
    row = db.get(LivePage, token)
    if row is not None and row.account_id != account_id:
        db.commit()
        raise HTTPException(status_code=404, detail="not found")
    if row is None:
        held = db.query(LivePage).filter(LivePage.account_id == account_id).count()
        if held >= PAGE_ACCOUNT_CAP:
            db.commit()
            raise HTTPException(
                status_code=413,
                detail=f"an account holds at most {PAGE_ACCOUNT_CAP} live pages")
        row = LivePage(token=token, account_id=account_id)
        db.add(row)
    row.account_id = account_id
    row.repo_id = repo_id
    row.name = name
    row.sha = sha
    row.body = body
    row.expires_at = datetime.now(timezone.utc) + timedelta(days=PAGE_DAYS)
    db.commit()


def _too_many(retry_after: int | None) -> Response:
    """429 with the seconds until the window turns. Plain text, and no token in it."""
    return Response(content=b"too many requests", status_code=429, media_type="text/plain",
                    headers={"Retry-After": str(retry_after or 1)})


def _admit_open(settings, token: str) -> Response | None:
    """The refusal for this open, or None. The global lane first, then the token's; a refusal counts in neither."""
    decision = limits.CEILING.admit_all(settings, (("global", "page_global"), (token, "page_token")))
    return None if decision.allowed else _too_many(decision.retry_after)


@router.get("/p/{token}")
def get_page(token: str, request: Request, db: Session = Depends(get_db)):
    if not token_ok(token):
        return _not_found()
    refused = _admit_open(request.app.state.settings, token)
    if refused is not None:
        return refused
    row = db.get(LivePage, token)
    if row is None or page_expired(row):
        if row is not None:
            db.delete(row)
            db.commit()
        return _not_found()
    return Response(content=row.body, media_type=None, headers=dict(page_headers()))


def page_put_checks(token: str, content_type: str | None, content_length: str | None,
                    name: str | None, sha: str | None) -> None:
    """Refuse a bad token, a non-html type, an over-cap length, or a missing name or sha.

    The body is read only after this, and read again against the cap.
    """
    if not token_ok(token):
        raise HTTPException(status_code=404, detail="not found")
    media = (content_type or "").split(";", 1)[0].strip().lower()
    if media != "text/html":
        raise HTTPException(status_code=415, detail="a page is text/html")
    if declared_over_cap(content_length):
        raise HTTPException(status_code=413, detail="a page is at most 2 MB")
    if not name_ok(name or "") or SHA_RE.fullmatch(sha or "") is None:
        raise HTTPException(status_code=422, detail="X-Page-Name and X-Page-Sha are required")
