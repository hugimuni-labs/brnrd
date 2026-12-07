"""Capability URLs for a resident's HTML page.

``GET /p/<token>`` serves the bytes a loom stored with ``PUT /v1/daemons/pages/<token>``.
A republish with new bytes keeps the old body as an earlier version, reachable at
``/p/<token>?v=<n>``; once a page has more than one version, every response of it
carries a small strip, appended after the page's own HTML, that lists them with their times.
No session: the link is the key, the same shape as ``/r/{token}``, because the
page is opened from a chat whose browser holds no brnrd.dev session. The
response headers come from :func:`brr.loom.runtime.pages.page_headers`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import re
from html import escape

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from brr.loom.runtime.pages import PAGE_DAYS, PAGE_MAX, SHA_RE, name_ok, page_headers, token_ok

# One account's live pages. Past this the next new token is a 413; a republish is not.
PAGE_ACCOUNT_CAP = 100
# Earlier versions kept per page: at most this many, and at most PAGE_MAX bytes together,
# so a page holds at most twice the cap however often it is republished.
PAGE_VERSIONS_KEPT = 4
# ?v=<n>: ASCII digits only (str.isdigit takes '²', which int() refuses).
VERSION_RE = re.compile(r"[1-9][0-9]{0,8}")

from .. import limits
from ..auth import get_db
from ..models import LivePage, LivePageVersion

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
    for model in (LivePage, LivePageVersion):
        stmt = delete(model).where(model.account_id == account_id)
        if repo_id is not None:
            stmt = stmt.where(model.repo_id == repo_id)
        db.execute(stmt)


def drop_versions(db: Session, tokens: list[str]) -> None:
    """Delete every earlier version of these pages. The caller commits."""
    if tokens:
        db.execute(delete(LivePageVersion).where(LivePageVersion.token.in_(tokens)))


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
        drop_versions(db, dead)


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
               name: str, sha: str, body: bytes, keep: bool = True) -> None:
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
    # The same bytes again (the loom re-pushes every live page after a restart) change nothing:
    # the page's time, and so its expiry and its version's time, is when its bytes first arrived.
    fresh = row is None or row.sha != sha
    if row is None:
        held = db.query(LivePage).filter(LivePage.account_id == account_id).count()
        if held >= PAGE_ACCOUNT_CAP:
            db.commit()
            raise HTTPException(
                status_code=413,
                detail=f"an account holds at most {PAGE_ACCOUNT_CAP} live pages")
        row = LivePage(token=token, account_id=account_id)
        db.add(row)
    elif not keep:
        # a take-back: the link shows only the new body; every kept version goes, whatever the sha
        drop_versions(db, [token])
    elif row.sha != sha and row.body is not None:
        _keep_version(db, row)
    row.account_id = account_id
    row.repo_id = repo_id
    row.name = name
    row.sha = sha
    row.body = body
    if fresh:
        row.expires_at = datetime.now(timezone.utc) + timedelta(days=PAGE_DAYS)
    db.commit()


def _made_at(row_expires_at: datetime) -> datetime:
    """When the live body was stored: its expiry is set to that moment plus PAGE_DAYS."""
    return _as_utc(row_expires_at) - timedelta(days=PAGE_DAYS)


def _keep_version(db: Session, row: LivePage) -> None:
    """Keep the body a republish is about to replace, then drop what is past the kept bounds."""
    newest = db.execute(
        select(func.max(LivePageVersion.n)).where(LivePageVersion.token == row.token)
    ).scalar_one_or_none() or 0
    db.add(LivePageVersion(token=row.token, n=newest + 1, account_id=row.account_id,
                           repo_id=row.repo_id, sha=row.sha, body=row.body,
                           made_at=_made_at(row.expires_at)))
    db.flush()
    sizes = db.execute(
        select(LivePageVersion.n, func.length(LivePageVersion.body))
        .where(LivePageVersion.token == row.token).order_by(LivePageVersion.n.desc())
    ).all()
    total, gone = 0, []
    for index, (n, size) in enumerate(sizes):
        total += size or 0
        if index >= PAGE_VERSIONS_KEPT or total > PAGE_MAX:
            gone.append(n)
    if gone:
        db.execute(delete(LivePageVersion).where(
            LivePageVersion.token == row.token, LivePageVersion.n.in_(gone)))


def _stamp(when: datetime) -> str:
    return _as_utc(when).strftime("%Y-%m-%d %H:%MZ")


def version_strip(token: str, versions: list[tuple[int, datetime]], shown: int) -> bytes:
    """The small fixed strip listing a page's versions, newest first, the shown one marked.

    It is appended after the page's own bytes, never spliced into them: an HTML parser puts
    content after ``</html>`` into the body, so the page's markup, scripts and styles stand
    as published. Every style is inline (the policy allows inline styles and nothing else),
    ``all: initial`` keeps the page's own CSS off it, and the links are plain relative
    navigations, so it works with scripts off.
    """
    newest = versions[0][0]
    rows = []
    for n, when in versions:
        href = token if n == newest else f"{token}?v={n}"
        label = f"v{n} · {_stamp(when)}" + (" · newest" if n == newest else "")
        if n == shown:
            rows.append(f'<div style="all:initial;display:block;font:inherit;color:inherit;'
                        f'font-weight:700;padding:2px 0">{escape(label)}</div>')
        else:
            rows.append(f'<a href="{escape(href)}" style="all:initial;display:block;font:inherit;'
                        f'color:#1a4fa0;text-decoration:underline;cursor:pointer;padding:2px 0">'
                        f'{escape(label)}</a>')
    summary = f"version {shown} of {newest}" if shown != newest else f"{len(versions)} versions"
    strip = (
        '\n<div data-brnrd-versions="" style="all:initial;position:fixed;right:8px;bottom:8px;'
        'z-index:2147483647;max-width:calc(100vw - 16px);box-sizing:border-box;background:#fff;'
        'color:#1a1a1a;border:1px solid #888;padding:4px 8px;'
        'font:12px/1.4 -apple-system,BlinkMacSystemFont,Segoe UI,sans-serif">'
        '<details style="all:initial;display:block;font:inherit;color:inherit">'
        '<summary style="all:initial;display:list-item;font:inherit;color:inherit;cursor:pointer">'
        f'{escape(summary)}</summary>{"".join(rows)}</details></div>\n'
    )
    return strip.encode("utf-8")


def _too_many(retry_after: int | None) -> Response:
    """429 with the seconds until the window turns. Plain text, and no token in it."""
    return Response(content=b"too many requests", status_code=429, media_type="text/plain",
                    headers={"Retry-After": str(retry_after or 1)})


@router.get("/p/{token}")
def get_page(token: str, request: Request, v: str | None = None, db: Session = Depends(get_db)):
    """Open a page. Each step costs more than the one before, and is bounded before it runs.

    1. A malformed token is a 404, counted nowhere and read nowhere.
    2. The token lane, before any read.
    3. A narrow read of account_id and expires_at, never the body. Unknown or expired is a 404
       and counts in no other lane: a stranger's junk links must not be a switch for everyone.
    4. The account lane and the global lane, together: a refusal counts in neither. A hit refused
       here has already counted in the token lane, which is fine: it is the same page, hit again.
    5. Only then the body is loaded and served: the newest, or the earlier version ``?v=<n>``
       names. A page with earlier versions carries the strip that lists them.
    """
    if not token_ok(token):
        return _not_found()
    if v is not None and VERSION_RE.fullmatch(v) is None:
        return _not_found()
    settings = request.app.state.settings
    decision = limits.CEILING.admit(settings, token, "page_token")
    if not decision.allowed:
        return _too_many(decision.retry_after)
    head = db.execute(
        select(LivePage.account_id, LivePage.expires_at).where(LivePage.token == token)
    ).first()
    if head is None:
        return _not_found()
    account_id, expires_at = head
    if _expired_at(expires_at, datetime.now(timezone.utc)):
        db.execute(delete(LivePage).where(LivePage.token == token))
        drop_versions(db, [token])
        db.commit()
        return _not_found()
    decision = limits.CEILING.admit_all(
        settings, ((account_id, "page_account"), ("global", "page_global")))
    if not decision.allowed:
        return _too_many(decision.retry_after)
    earlier = db.execute(
        select(LivePageVersion.n, LivePageVersion.made_at)
        .where(LivePageVersion.token == token).order_by(LivePageVersion.n.desc())
    ).all()
    newest = (earlier[0][0] + 1) if earlier else 1
    shown = int(v) if v is not None else newest
    if shown == newest:
        body = db.execute(select(LivePage.body).where(LivePage.token == token)).scalar_one_or_none()
    elif any(n == shown for n, _when in earlier):
        body = db.execute(select(LivePageVersion.body).where(
            LivePageVersion.token == token, LivePageVersion.n == shown)).scalar_one_or_none()
    else:
        return _not_found()
    if body is None:  # deleted between the two reads
        return _not_found()
    if earlier:
        versions = [(newest, _made_at(expires_at)), *((n, when) for n, when in earlier)]
        body = body + version_strip(token, versions, shown)
    return Response(content=body, media_type=None, headers=dict(page_headers()))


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
