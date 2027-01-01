"""The board's data in the cloud: the loom's parts, read by a signed-in person.

The same contract the loom's loopback serves (``brr.loom.runtime.board.handler``),
so one SPA reads either: GET ``/v1/loom/{index,beads,topics,unthreaded,thread/<id>,view/<name>}`` with ETag,
GET ``/v1/loom/events`` (SSE of the index hash, and ``counts`` when a tab's badge moves), POST ``/v1/loom/letters``,
POST ``/v1/loom/seen`` (a tab opened), GET ``/v1/loom/file/<sha>`` (a chat picture, live from the loom). GET/POST ``/v1/loom/consent``
is the board prompt: whether the account's loom may send its board here, asked once on brnrd.dev.
The parts come from ``PUT /v1/daemons/loom/parts``; every read is scoped to the
session's account, and the account's loom is the daemon whose index moved last.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import time
from urllib.parse import quote
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from brnrd import publish_scope, schemas
from brnrd.auth import get_db, require_ios
from brnrd.looms import loom_repos as _loom_repos
from brnrd.models import Account, BoardConsent, LoomPart, Repo, ViewSeen

from .. import home_access
from ._session import _account_id, _json_body
from .dashboard import enqueue_loom_letter

router = APIRouter(prefix="/v1/loom", tags=["loom"])

#: The stream's poll of the index hash, and how long one stream lives before the
#: browser's EventSource reconnects (under the container's request timeout).
EVENTS_POLL_S = 1.0
EVENTS_LIFE_S = 240.0
EVENTS_KEEPALIVE_S = 15.0
#: Where a board letter lands, as the loopback's ``home.main_thread()``.
MAIN_THREAD = "inbox"


#: The iPhone app's own web view holds the phone's key as this cookie (apps/ios BoardWeb.swift), so the board's
#: pictures, files and event stream load there as they do in a browser. The app sets it in its own cookie store; the
#: server never sends it. Only these loom routes read it, only an iPhone key passes, and a browser session wins.
APP_COOKIE = "brnrd_app"


def _loom_account(request: Request, db: Session) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization is None:
        key = request.cookies.get(APP_COOKIE)
        if not key or request.cookies.get(request.app.state.settings.session_cookie):
            account = _account_id(request, db)
            _outbox_account(request, account)
            return account
        authorization = f"Bearer {key}"
    principal = require_ios(authorization, db)
    home_access.refuse_session(db, request.app.state.settings, principal.account_id)
    _outbox_account(request, principal.account_id)
    return principal.account_id


def _outbox_account(request: Request, account: str | None) -> None:
    expected = request.headers.get("x-outbox-account")
    if expected is not None and expected != account:
        raise HTTPException(409, "account changed; message held on its original account")


@router.get("/send-owner")
def send_owner(request: Request, db: Session = Depends(get_db)):
    _cookie_gate(request, db)
    account = _loom_account(request, db)
    if account is None:
        raise HTTPException(401, "sign in")
    return JSONResponse({"owner": account}, headers={"Cache-Control": "no-store"})


@router.post("/trace")
async def send_trace(request: Request, db: Session = Depends(get_db)):
    from brr.loom.runtime.send_trace import clean_trace, TRACE_CAP
    _cookie_gate(request, db)
    if _loom_account(request, db) is None:
        raise HTTPException(401, "sign in")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > TRACE_CAP:
            return Response(status_code=204)
        raw.extend(chunk)
    for record in clean_trace(bytes(raw)):
        print("[brnrd] board-send " + json.dumps(record, ensure_ascii=True), flush=True)
    return Response(status_code=204)


def _cookie_gate(request: Request, db: Session = Depends(get_db)) -> None:
    if "authorization" not in request.headers:
        home_access.session_gate(request, db)


def _loom_daemon(db: Session, account_id: str) -> str | None:
    return db.execute(
        select(LoomPart.daemon_id)
        .where(LoomPart.account_id == account_id, LoomPart.key == "index")
        .order_by(LoomPart.updated_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def _part(db: Session, account_id: str, key: str) -> LoomPart | None:
    daemon_id = _loom_daemon(db, account_id)
    if daemon_id is None:
        return None
    return db.execute(
        select(LoomPart).where(
            LoomPart.daemon_id == daemon_id, LoomPart.account_id == account_id, LoomPart.key == key
        )
    ).scalar_one_or_none()


def _not_modified(request: Request, etag: str) -> Response | None:
    if request.headers.get("if-none-match") == f'"{etag}"':
        return Response(status_code=304, headers={"ETag": f'"{etag}"'})
    return None


def _read(request: Request, db: Session, key: str, before: str | None = None, until: str | None = None) -> Response:
    account_id = _loom_account(request, db)
    if account_id is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    row = _part(db, account_id, key)
    if row is None:
        return JSONResponse({"error": f"no part {key}"}, status_code=404)
    headers = {"Cache-Control": "no-cache"}
    if not key.startswith("thread/"):
        if (held := _not_modified(request, row.hash)) is not None:
            return held
        headers["ETag"] = f'"{row.hash}"'
        if "gzip" in (request.headers.get("accept-encoding") or ""):
            return Response(row.body, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
        return Response(gzip.decompress(row.body), media_type="application/json", headers=headers)
    from brr.loom.runtime.board import digest, window

    part = json.loads(gzip.decompress(row.body))
    if before is not None or until is not None:
        return JSONResponse(window(part, before, until), headers=headers)
    cut = window(part)
    etag = digest(cut)
    if (held := _not_modified(request, etag)) is not None:
        return held
    return JSONResponse(cut, headers={**headers, "ETag": f'"{etag}"'})


@router.get("/file/{sha}", dependencies=[Depends(_cookie_gate)])
async def loom_file_bytes(sha: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """A picture a letter carried, fetched live from the account's loom (``file_proxy``); nothing is stored here.

    The browser caches it under its sha, which names the bytes for good. A loom offline or without the picture
    answers 404, uncached, and the board draws the picture's label."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        return Response(status_code=404)
    account_id = _loom_account(request, db)
    if account_id is None:
        return Response(status_code=401)
    db.rollback()
    from brnrd import file_proxy
    found = await request.app.state.file_proxy.fetch(account_id, sha, file_proxy.WAIT_S)
    if found is None:
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    mime, raw = found
    from urllib.parse import quote
    from ..file_proxy import IMAGE_TYPES
    download = {} if mime in IMAGE_TYPES else {
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(request.query_params.get("name") or "file", safe=""),
        "Content-Security-Policy": "sandbox",
    }
    return Response(raw, media_type=mime, headers={
        **download,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=31536000, immutable",
    })


@router.get("/index", dependencies=[Depends(_cookie_gate)])
def loom_index(request: Request, db: Session = Depends(get_db)) -> Response:
    return _read(request, db, "index")


@router.get("/beads", dependencies=[Depends(_cookie_gate)])
def loom_beads(request: Request, since: str | None = None, db: Session = Depends(get_db)) -> Response:
    """The beads part, or the delta from ``since`` when the index still carries that patch."""
    if since:
        account_id = _loom_account(request, db)
        if account_id is None:
            return JSONResponse({"error": "unauthenticated"}, status_code=401)
        row = _part(db, account_id, "index")
        if row is not None:
            index = json.loads(gzip.decompress(row.body))
            current = (index.get("parts") or {}).get("beads")
            deltas = dict(index.get("beads_deltas") or {})
            last = index.get("beads_delta")
            if isinstance(last, dict) and last.get("since"):
                deltas[last["since"]] = last
            from brr.loom.runtime.board import compose_deltas
            composed = compose_deltas(deltas, since, current)
            if composed is not None:
                etag = composed["hash"]
                headers = {"Cache-Control": "no-cache"}
                if etag:
                    if (held := _not_modified(request, etag)) is not None:
                        return held
                    headers["ETag"] = f'"{etag}"'
                return JSONResponse(composed, headers=headers)
    return _read(request, db, "beads")


@router.get("/topics", dependencies=[Depends(_cookie_gate)])
def loom_topics(request: Request, db: Session = Depends(get_db)) -> Response:
    return _read(request, db, "topics")


@router.get("/unthreaded", dependencies=[Depends(_cookie_gate)])
def loom_unthreaded(request: Request, db: Session = Depends(get_db)) -> Response:
    return _read(request, db, "unthreaded")


@router.get("/conversation/{number}", dependencies=[Depends(_cookie_gate)])
def loom_conversation(number: int, request: Request, db: Session = Depends(get_db)) -> Response:
    return _read(request, db, f"conversation/{number}")


@router.get("/view/{name}", dependencies=[Depends(_cookie_gate)])
def loom_view(name: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """A view the loom computed (``brr.loom.runtime.views``): ``yours``, ``work`` or ``made``."""
    from brr.loom.runtime.views import VIEWS

    if name not in VIEWS:
        return JSONResponse({"error": f"no view {name}"}, status_code=404)
    return _read(request, db, f"view/{name}")


def _counts(db: Session, account_id: str) -> dict[str, int]:
    """The badge per held view (``views.counts``), from the stored view parts and the person's last-seen rows."""
    from brr.loom.runtime.views import SEEN_BY, VIEWS, counts

    views = {}
    for name in VIEWS:
        if (row := _part(db, account_id, f"view/{name}")) is not None:
            views[name] = json.loads(gzip.decompress(row.body))
    seen = {
        r.view: r.seen_at.replace(tzinfo=timezone.utc)
        for r in db.execute(
            select(ViewSeen).where(ViewSeen.account_id == account_id, ViewSeen.client == SEEN_BY)
        ).scalars()
    }
    return counts(views, seen)


def _seen_mark(db: Session, account_id: str) -> datetime | None:
    """The newest last-seen of the person: the stream recounts when another screen opens a tab."""
    from sqlalchemy import func

    return db.execute(select(func.max(ViewSeen.seen_at)).where(ViewSeen.account_id == account_id)).scalar_one_or_none()


@router.post("/seen", dependencies=[Depends(_cookie_gate)])
async def loom_seen(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """A tab was opened: ``{view}``. Its badge goes to zero for every screen of the person; answers the counts."""
    from brr.loom.runtime.views import SEEN_BY, VIEWS

    account_id = _loom_account(request, db)
    if account_id is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    data = await _json_body(request)
    view = data.get("view") if isinstance(data, dict) else None
    if view not in VIEWS:
        return JSONResponse({"error": f"no view {view!r}"}, status_code=400)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    row = db.get(ViewSeen, (account_id, SEEN_BY, view))
    if row is None:
        db.add(ViewSeen(account_id=account_id, client=SEEN_BY, view=view, seen_at=now))
    else:
        row.seen_at = now
    db.commit()
    return JSONResponse({"counts": _counts(db, account_id)})


@router.get("/thread/{thread_id}", dependencies=[Depends(_cookie_gate)])
def loom_thread(
    thread_id: str, request: Request, before: str | None = None, until: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    return _read(request, db, f"thread/{thread_id}", before, until)


@router.get("/events")
async def loom_events(request: Request) -> Response:
    """The index hash whenever it moves, polled from the store each second.

    No request-scoped session: one would hold a pooled connection for the
    stream's whole life. Each poll opens and closes its own.
    """
    factory = request.app.state.SessionLocal
    with factory() as db:
        account_id = _loom_account(request, db)
        _cookie_gate(request, db)
    if account_id is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)

    def current() -> tuple[str | None, datetime | None]:
        with factory() as fresh:
            if "authorization" in request.headers:
                _loom_account(request, fresh)
            row = _part(fresh, account_id, "index")
            return (row.hash if row is not None else None), _seen_mark(fresh, account_id)

    def recount() -> dict[str, int]:
        with factory() as fresh:
            return _counts(fresh, account_id)

    async def stream():
        yield b": " + b" " * 2048 + b"\n\n"  # past a proxy's first buffer
        seen, mark, told, quiet, began = None, None, None, time.monotonic(), time.monotonic()
        while time.monotonic() - began < EVENTS_LIFE_S:
            if await request.is_disconnected():
                return
            try:
                now, opened = await asyncio.to_thread(current)
            except HTTPException:
                return
            moved = bool(now) and now != seen
            if moved:
                seen, quiet = now, time.monotonic()
                yield f"event: index\ndata: {now}\n\n".encode()
            # After the index: a badge moves when the views move (the index hash covers them) or a screen opens a tab.
            if moved or opened != mark or told is None:
                mark = opened
                if (fresh := await asyncio.to_thread(recount)) != told:
                    told, quiet, moved = fresh, time.monotonic(), True
                    yield f"event: counts\ndata: {json.dumps(fresh, separators=(',', ':'))}\n\n".encode()
            if not moved and time.monotonic() - quiet >= EVENTS_KEEPALIVE_S:
                quiet = time.monotonic()
                yield b": keepalive\n\n"
            await asyncio.sleep(EVENTS_POLL_S)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/drafts", dependencies=[Depends(_cookie_gate)])
@router.post("/letters", dependencies=[Depends(_cookie_gate)])
async def loom_letter(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """The board's composer, as the loopback's: ``{body, wish?, verdict?}`` into a loom thread via the relay."""
    account_id = _loom_account(request, db)
    account = db.get(Account, account_id) if account_id else None
    if account is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    data = await _json_body(request)
    if not isinstance(data, dict):
        return JSONResponse({"error": "a JSON object"}, status_code=400)
    draft = None
    try:
        saving = request.url.path.endswith("/drafts")
        dropping = saving and data.get("drop") is True
        if saving:
            from brr.loom.runtime.drafts import fields
            kind = "draft.dropped" if dropping else "draft"
            draft = dict(fields(kind, data.get("id"), data.get("rev"), data.get("body")), kind=kind)
        payload = schemas.LoomLetterPost(
            thread=data.get("thread") or MAIN_THREAD,
            desk=data.get("desk"),
            text="drop draft" if dropping else str(data.get("body") or ""),
            wish=None if saving else data.get("wish") or None,
            verdict=None if saving else data.get("verdict") or None,
            delivery_id=None if saving else data.get("delivery_id") or None,
            from_draft=None if saving else data.get("from_draft") or None,
            pressed_at=None if saving else request.headers.get("x-pressed-at") or data.get("pressed_at") or None,
            aside=not saving and data.get("aside") is True,
            files=[] if saving else data.get("files") or [],
            ask_action=None if saving else data.get("ask_action"),
            ask_request=None if saving else data.get("ask_request"),
            re=None if saving else data.get("re") or None,
        )
    except ValidationError as exc:
        error = exc.errors(include_url=False, include_context=False)[0]
        link_error = "this message could not be linked. Reload the page and send it again."
        if error["loc"] in {("wish",), ("verdict",), ("delivery_id",), ("aside",), ("re",)}:
            message = link_error
        else:
            message = {
                "Value error, text must not be blank": "write a message or attach a file",
                "Value error, an answer to an ask carries no file":
                    "this answer carries no file. Remove the attachment and try again.",
                "Value error, wish and verdict come together": link_error,
                "Value error, an aside is a new letter, not a verdict": link_error,
                "Value error, a delivery id needs a verdict": link_error,
            }.get(error["msg"], "brnrd could not accept this message. Review it and try again.")
        return JSONResponse({"error": message}, status_code=400)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    # Desk sends name an explicit recipient. Refuse an unavailable one before taking files or
    # acknowledging a queued send. The connector checks again in case the index was stale.
    if payload.desk is not None and not saving and payload.thread != MAIN_THREAD:
        row = _part(db, account_id, "index")
        threads = json.loads(gzip.decompress(row.body)).get("threads", []) if row else []
        if not any(t.get("id") == payload.thread for t in threads):
            return JSONResponse({"error": "thread unavailable. Keep this draft or choose another recipient."},
                                status_code=409)
    # The admission reads and the commit off the event loop, as the parts push is (10099).
    queued = await asyncio.to_thread(enqueue_loom_letter, request, db, account, payload, draft=draft)
    if isinstance(queued, JSONResponse):
        return JSONResponse({"error": json.loads(queued.body)["detail"]}, status_code=queued.status_code)
    if draft:
        return JSONResponse({"id": draft["draft_id"], "thread": payload.thread})
    # The id the loom's ledger letter ends with (relay `message_id`: platform:login:message_id), so the
    # board's pending echo resolves into it wherever routing lands it, not only on the thread it was sent to.
    origin = json.loads(queued.reply_to or "{}")
    native = ":".join(quote(str(origin.get(k) or ""), safe="") for k in ("platform", "user_id", "message_id"))
    # Whether the machine is there to take it: the board says so plainly when it is not (Arseni's 12610).
    from .webhooks import _account_daemon_status
    online, last_seen_at = _account_daemon_status(db, account_id)
    machine = {"online": online, "last_seen_at": last_seen_at.isoformat() if last_seen_at else None}
    # An aside's thread is named by the loom when it takes the letter; the board finds it on the next index.
    return JSONResponse({"id": native, "thread": payload.thread, "machine": machine,
                         **({"aside": True} if payload.aside else {})})


@router.post("/files", dependencies=[Depends(_cookie_gate)])
async def loom_file(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """One file for a letter: the raw bytes, typed by ``Content-Type``, named by ``?name=``.

    Answers ``{file, name, mime, size}``; the letter then names ``file`` in its ``files``. The bytes wait in RAM
    (``web_files``) until the loom's relay fetches them through the event's attachment route. The cap is the one
    that route already enforces for a Telegram picture, so a file accepted here is one the loom can fetch.
    """
    account_id = _loom_account(request, db)
    if account_id is None or db.get(Account, account_id) is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    cap_mb = max(1, int(request.app.state.settings.telegram_media_max_mb))
    cap = cap_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdecimal() and int(declared) > cap:
        return JSONResponse({"error": f"a file is at most {cap_mb} MB"}, status_code=413)
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > cap:
            return JSONResponse({"error": f"a file is at most {cap_mb} MB"}, status_code=413)
    if not content:
        return JSONResponse({"error": "an empty file"}, status_code=400)
    from brnrd.web_files import clean_name
    from brr.loom.runtime.attachment import sniff
    declared_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    mime = sniff(bytes(content[:64])) or (declared_type if re.fullmatch(r"[a-z]+/[a-z0-9.+-]+", declared_type)
                                          else "application/octet-stream")
    name = clean_name(request.query_params.get("name"))
    token = request.app.state.web_files.put(account_id, name, mime, bytes(content))
    return JSONResponse({"file": token, "name": name, "mime": mime, "size": len(content)})


#: The one publish lane a loom's board rides (`PUT /v1/daemons/loom{,/parts}`).
BOARD_LANE = "activity"


def _iso(at: datetime | None) -> str | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).isoformat().replace("+00:00", "Z")


@router.get("/consent")
def loom_consent(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """``{state}``: ``none`` (no loom), ``ask`` (never answered), ``declined``, or ``granted``.

    Granted is read from the scope itself, so a repo whose person ticked the lane
    before this prompt existed is not asked again.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    looms = _loom_repos(db, account_id)
    if not looms:
        return JSONResponse({"state": "none"})
    repo, daemon = looms[0]
    if publish_scope.lane_permitted(db, repo_id=repo.id, lane=BOARD_LANE):
        state = "granted"
    elif db.get(BoardConsent, repo.id) is None:
        state = "ask"
    else:
        state = "declined"
    return JSONResponse({"state": state, "repo": repo.repo_full_name, "last_seen_at": _iso(daemon.last_seen_at)})


@router.post("/consent")
async def loom_consent_answer(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """``{send: bool}`` for every loom repo of the account: add or drop the board lane, stamp the answer.

    A no also deletes the copy held here, through the same purge a settings
    withdrawal runs, in the same commit as the scope.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"error": "unauthenticated"}, status_code=401)
    data = await _json_body(request)
    send = data.get("send")
    if not isinstance(send, bool):
        return JSONResponse({"error": "send: true or false"}, status_code=400)
    if send:
        home_access.refuse_session(db, request.app.state.settings, account_id)
    looms = _loom_repos(db, account_id)
    if not looms:
        return JSONResponse({"error": "no loom on this account"}, status_code=404)
    for repo in {repo.id: repo for repo, _ in looms}.values():
        answer_board(db, repo, send)
    db.commit()
    return JSONResponse({"state": "granted" if send else "declined"})


def answer_board(db: Session, repo: Repo, send: bool) -> None:
    """Add or drop the board lane on ``repo`` and stamp the answer; the caller commits.

    A signed-in person's answer only: the consent prompt here, and the box on
    the approve page a loom pair opens (``connect_approve_api``).
    """
    now = datetime.now(timezone.utc)
    lanes, slices = publish_scope._repo_scopes(repo.publish_layers)
    lanes = set(lanes) | {BOARD_LANE} if send else set(lanes) - {BOARD_LANE}
    # The slices stand for the corpus lane; a bare "corpus" token would widen a partial consent to every slice.
    tokens = sorted(lanes - {"corpus"}) + sorted(slices)
    layers = publish_scope.normalize_publish_layers(",".join(tokens) or None)
    publish_scope.purge_removed_scope(db, repo=repo, new_publish_layers=layers)
    repo.publish_layers, repo.updated_at = layers, now
    db.merge(BoardConsent(repo_id=repo.id, answered_at=now))
