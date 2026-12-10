"""Device-flow connect handshake for local repo daemons and Telegram routes."""

from __future__ import annotations

import hmac
import json
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import home_access, home_trial, ids, schemas
from ..auth import get_db
from ..config import telegram_effective_bot_username
from ..models import PairRequest, Repo, TgPairCode, Token
from ..security import hash_token

router = APIRouter(prefix="/v1/accounts/pair", tags=["pairing"])


def pair_capabilities(pair: PairRequest) -> dict[str, str]:
    """Decode ``pair.capabilities_json`` — ``{}`` for any pair predating the
    column, sent with none, or holding unparseable JSON (never raise on a
    field that was always advisory)."""
    if not pair.capabilities_json:
        return {}
    try:
        data = json.loads(pair.capabilities_json)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def pair_suggested_repo_full_name(pair: PairRequest) -> str:
    """The repo name the connecting checkout reported, or ``""``.

    Only ``repo_full_name`` (already ``owner/name``, parsed locally from the
    git remote — see ``gates/cloud._repo_capabilities``) is trusted as a
    binding target; the other capability fields are context, not identity.
    """
    value = pair_capabilities(pair).get("repo_full_name", "")
    return value.strip() if isinstance(value, str) else ""


def pair_requester(pair: PairRequest) -> dict[str, str]:
    """``{hostname, os_user}`` the requesting computer reported, each ``""`` when absent.

    Display-only and self-reported: the approve page shows it beside the
    code so a person can tell their own computer from one in a link someone
    sent them (RFC 8628 §5.4), never as proof of who started the pairing.
    """
    caps = pair_capabilities(pair)
    return {k: caps[k].strip() if isinstance(caps.get(k), str) else "" for k in ("hostname", "os_user")}


def pair_kind(pair: PairRequest) -> str:
    """The purpose fixed at pair start. Unknown values use daemon pairing."""
    kind = pair_capabilities(pair).get("kind")
    return kind if kind in ("loom", "ios") else ""


def pair_board(pair: PairRequest) -> bool:
    """Whether the terminal of a loom pair asked to show the board on brnrd.dev.

    Only the box's starting tick: the yes is the signed-in person's approve
    click with the box still ticked, never this field.
    """
    return pair_kind(pair) == "loom" and pair_capabilities(pair).get("board") is True


def pair_suggested_forge(pair: PairRequest) -> str:
    """``"github"`` or ``"local"`` for the suggested repo above, or ``""``
    when there is no suggestion at all. Display-only — `_resolve_or_create_
    repo_for_pair` re-derives and validates its own copy rather than
    trusting this one back."""
    value = pair_capabilities(pair).get("forge", "")
    return value.strip() if isinstance(value, str) else ""


def initiator_proof_ok(pair: PairRequest, approve_secret: str) -> bool:
    """Does ``approve_secret`` prove this approve came from the initiator?

    The one comparison, so the two approve surfaces (the bearer route and
    the browser's ``POST /v1/connect/{code}``) cannot drift into disagreeing
    about what a valid proof is — and so the browser route can decline to
    *materialize a repo* for an approve it already knows will be refused.

    A row with no stored proof (``""``) answers ``False``: see
    ``models.PairRequest.approve_secret_hash`` for why that direction is the
    safe one.
    """
    expected = pair.approve_secret_hash or ""
    if not expected or not approve_secret:
        return False
    return hmac.compare_digest(hash_token(approve_secret), expected)


def _require_initiator_proof(pair: PairRequest, approve_secret: str) -> None:
    if not initiator_proof_ok(pair, approve_secret):
        raise HTTPException(
            status_code=403,
            detail=(
                "this approval link is incomplete or doesn't match this pair "
                "code — open the full link your terminal printed, or re-run "
                "`brnrd account connect` for a fresh one"
            ),
        )


def _get_pair(db: Session, code: str) -> PairRequest:
    pair = db.execute(select(PairRequest).where(PairRequest.pair_code == code)).scalar_one_or_none()
    if pair is None:
        raise HTTPException(status_code=404, detail="unknown pair code")
    expires = pair.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="pair code expired")
    return pair


@router.post("", response_model=schemas.PairStarted)
def start_pair(
    request: Request,
    response: Response,
    payload: schemas.PairStartRequest | None = Body(None),
    db: Session = Depends(get_db),
):
    settings = request.app.state.settings
    response.headers["Cache-Control"] = "no-store"
    for _ in range(8):
        code = ids.pair_code()
        if not db.execute(select(PairRequest).where(PairRequest.pair_code == code)).scalar_one_or_none():
            break
    else:
        raise HTTPException(status_code=503, detail="could not allocate pair code")

    secret = ids.poll_secret()
    # Keep manual code entry for the CLI. iPhone approvals use the separate
    # proof in the link opened by the app.
    ios = payload is not None and payload.kind.strip() == "ios"
    approve_secret = ids.pair_approve_secret() if ios else code
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=settings.pair_ttl_s)
    # No auth yet at this point in the handshake (that's what pairing mints)
    # — capabilities ride in unauthenticated, exactly like the pair code
    # itself, and are trusted no further than "a repo name to suggest on the
    # approval page", never as a binding claim on their own (the approving
    # human's own account is still what `approve_core` scopes the lookup
    # to).
    capabilities_json = None
    if payload is not None:
        caps = {
            k: v.strip()[:100]
            for k, v in payload.model_dump().items()
            if isinstance(v, str) and v.strip()
        }
        if payload.board:
            caps["board"] = True
        if caps:
            capabilities_json = json.dumps(caps)
    db.add(
        PairRequest(
            id=ids.pair_request_id(),
            pair_code=code,
            poll_secret_hash=hash_token(secret),
            approve_secret_hash=hash_token(approve_secret),
            status=PairRequest.STATUS_PENDING,
            expires_at=expires_at,
            capabilities_json=capabilities_json,
        )
    )
    db.commit()
    # The path identifies the request. The fragment carries its approval proof.
    pair_url = f"{settings.public_base_url.rstrip('/')}/connect/{code}#{approve_secret}"
    return schemas.PairStarted(pair_code=code, pair_url=pair_url, poll_secret=secret, approve_secret=approve_secret, expires_at=expires_at)


def approve_core(db: Session, account_id: str, code: str, repo_id: str, approve_secret: str) -> str:
    """Bind a pairing to ``account_id`` and mint its daemon token.

    Two rules decide this, in order, and both used to be missing:

    1. **The approver must prove it is the initiator.** A pair code is not a
       bearer capability for approval. Before this check existed, any
       authenticated account that knew a live code could approve it into
       *itself*, and the victim's daemon then polled back a token scoped to
       the attacker — agent-authority code execution on the victim's host.
       The check runs before the repo lookup so a failed approve has no
       side effects at all, and before the status read so a caller with no
       proof learns nothing about the code beyond what `_get_pair` already
       says.
    2. **A pair code is approved exactly once**, claimed with a conditional
       `UPDATE ... WHERE status='pending'`. Refusing only `consumed` (the
       old shape) left an already-approved pair re-bindable — and left
       check-then-use between the status read and the write, so two
       concurrent approves could both mint a token and the last writer
       decided who the daemon belonged to. The daemon token is minted only
       after the row is claimed.
    """
    pair = _get_pair(db, code)
    _require_initiator_proof(pair, approve_secret)
    if pair.status != PairRequest.STATUS_PENDING:
        raise HTTPException(status_code=409, detail="pair code already used")
    if pair_kind(pair) == "ios":
        raise HTTPException(status_code=409, detail="approve iPhone pairing in the browser")
    repo = db.execute(select(Repo).where(Repo.id == repo_id, Repo.account_id == account_id)).scalar_one_or_none()
    if repo is None:
        raise HTTPException(status_code=404, detail="repo not found")
    raw = ids.daemon_token()
    claimed = db.execute(
        update(PairRequest)
        .where(PairRequest.id == pair.id, PairRequest.status == PairRequest.STATUS_PENDING)
        .values(
            status=PairRequest.STATUS_APPROVED,
            account_id=account_id,
            repo_id=repo.id,
            minted_token=raw,
        )
        .execution_options(synchronize_session=False)
    ).rowcount
    if claimed != 1:
        # Lost the race. Nothing was written and no token exists yet — the
        # session is discarded by `get_db`'s teardown, so there is nothing
        # to unwind either.
        raise HTTPException(status_code=409, detail="pair code already used")
    # repo_id remains the initial/default routing repo for compatibility with
    # the one-repo connect UI. The token principal itself is account-scoped.
    db.add(Token(id=ids.token_id(), account_id=account_id, repo_id=repo.id, kind=Token.KIND_DAEMON, token_hash=hash_token(raw), label="daemon (paired)"))
    db.commit()
    return repo.id


def _telegram_pair_response(settings: Any, repo: Repo | None, code: str, expires_at: datetime) -> schemas.TelegramPairStarted:
    # #1463 — token-derived (getMe) when available, env as fallback. #1242 —
    # an invalid-shape username (e.g. the hyphenated GitHub login spelling)
    # resolves to no Telegram entity at all; a deep link built on it is
    # worse than no link, so an unusable value mints none and the `else`
    # branch below leads with the manual `/start <code>` path instead.
    username = telegram_effective_bot_username(settings)
    deep_link = f"https://t.me/{username}?start={code}" if username else None
    # #1457 — repo is None for an account-level code: the chat binds to the
    # account itself; which project answers is resolved per message.
    target = f"repo '{repo.repo_full_name}'" if repo is not None else "your account"
    if deep_link:
        instructions = (
            f"Open {deep_link}, then press Start if Telegram prompts. "
            f"If Telegram only opens the chat, send `/start {code}` to "
            f"bind this chat to {target}."
        )
    else:
        instructions = (
            f"Send `/start {code}` to your brnrd Telegram bot to bind this "
            f"chat to {target}."
        )
    instructions += (
        f" For WhatsApp, text `{code}` by itself — no `/start` and no other "
        "words — to your brnrd WhatsApp number."
    )
    return schemas.TelegramPairStarted(
        pair_code=code,
        instructions=instructions,
        deep_link=deep_link,
        expires_at=expires_at,
    )


def _active_telegram_pair(db: Session, account_id: str, repo_id: str) -> TgPairCode | None:
    now = datetime.now(timezone.utc)
    rows = db.execute(
        select(TgPairCode)
        .where(
            TgPairCode.account_id == account_id,
            TgPairCode.repo_id == repo_id,
            TgPairCode.consumed.is_(False),
        )
        .order_by(TgPairCode.expires_at.desc())
    ).scalars()
    for row in rows:
        expires = row.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires >= now:
            return row
    return None


def telegram_pair_core(db: Session, settings: Any, account_id: str, repo_id: str | None, relay_text: str | None = None) -> schemas.TelegramPairStarted:
    """Mint a pair code. ``repo_id=None`` mints an account-level code
    (#1457): consuming it binds the chat to the account with no repo pin,
    so it works for an account that has no repos yet — the mobile
    cold-start deep link's whole reason to exist."""
    repo = None
    if repo_id is not None:
        repo = db.execute(select(Repo).where(Repo.id == repo_id, Repo.account_id == account_id)).scalar_one_or_none()
        if repo is None:
            raise HTTPException(status_code=404, detail="repo not found")
    for _ in range(8):
        code = ids.tg_pair_code()
        if not db.execute(select(TgPairCode).where(TgPairCode.code == code)).scalar_one_or_none():
            break
    else:
        raise HTTPException(status_code=503, detail="could not allocate pair code")
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=settings.messenger_pair_ttl_s)
    db.add(TgPairCode(id=ids.tg_pair_code_id(), code=code, account_id=account_id, repo_id=repo.id if repo is not None else None, expires_at=expires_at, relay_text=relay_text))
    db.commit()
    return _telegram_pair_response(settings, repo, code, expires_at)


def telegram_pair_for_connect(
    db: Session, settings: Any, account_id: str, repo_id: str
) -> schemas.TelegramPairStarted:
    repo = db.execute(select(Repo).where(Repo.id == repo_id, Repo.account_id == account_id)).scalar_one_or_none()
    if repo is None:
        raise HTTPException(status_code=404, detail="repo not found")
    existing = _active_telegram_pair(db, account_id, repo_id)
    if existing is not None:
        expires = existing.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return _telegram_pair_response(settings, repo, existing.code, expires)
    return telegram_pair_core(db, settings, account_id, repo_id)


# One per-process limit shared by both poll transports. Bound the cache even
# when callers rotate addresses and only track codes that exist.
_poll_lock = threading.Lock()
_poll_windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()


def _limit_poll(request: Request, code: str) -> None:
    key = (request.client.host if request.client else "", code)
    with _poll_lock:
        now = time.monotonic()
        started, count = _poll_windows.get(key, (now, 0))
        if now - started >= 60:
            started, count = now, 0
        if count >= 30:
            raise HTTPException(
                status_code=429, detail="pairing polling limit",
                headers={"Retry-After": str(60 - int(now - started))},
            )
        _poll_windows[key] = (started, count + 1)
        _poll_windows.move_to_end(key)
        if len(_poll_windows) > 4096:
            _poll_windows.popitem(last=False)


def approve_ios(db: Session, account_id: str, code: str, proof: str) -> None:
    pair = _get_pair(db, code)
    _require_initiator_proof(pair, proof)
    if pair_kind(pair) != "ios":
        raise HTTPException(status_code=404, detail="unknown iPhone pair code")
    claimed = db.execute(
        update(PairRequest)
        .where(PairRequest.id == pair.id, PairRequest.status == PairRequest.STATUS_PENDING)
        .values(status=PairRequest.STATUS_APPROVED, account_id=account_id)
    ).rowcount
    if claimed != 1:
        raise HTTPException(status_code=409, detail="pair code already used")
    db.commit()


class IOSPollRequest(BaseModel):
    poll_secret: str = Field(max_length=128)


@router.post("/{code}/poll")
def poll_ios(code: str, payload: IOSPollRequest, request: Request,
             db: Session = Depends(get_db)):
    pair = _get_pair(db, code)
    _limit_poll(request, code)
    if pair_kind(pair) != "ios":
        raise HTTPException(status_code=404, detail="unknown iPhone pair code")
    if not hmac.compare_digest(hash_token(payload.poll_secret), pair.poll_secret_hash):
        raise HTTPException(status_code=401, detail="bad poll secret")
    if pair.status == PairRequest.STATUS_PENDING:
        return JSONResponse({"status": "pending"}, headers={"Cache-Control": "no-store"})
    if pair.status != PairRequest.STATUS_APPROVED:
        raise HTTPException(status_code=409, detail="pair code already redeemed")

    from .accounts import SESSION_TTL

    account_id = pair.account_id
    pair_id = pair.id
    label = pair_capabilities(pair).get("device_label") or "iPhone"
    home_access.refuse_session(db, request.app.state.settings, account_id)
    # End the read transaction before competing for the write on SQLite.
    db.rollback()
    claimed = db.execute(
        update(PairRequest)
        .where(
            PairRequest.id == pair_id,
            PairRequest.status == PairRequest.STATUS_APPROVED,
            PairRequest.expires_at > datetime.now(timezone.utc),
        )
        .values(status=PairRequest.STATUS_CONSUMED)
        .execution_options(synchronize_session=False)
    ).rowcount
    if claimed != 1:
        raise HTTPException(status_code=409, detail="pair code already redeemed or expired")
    raw = ids.ios_token()
    expires = datetime.now(timezone.utc) + SESSION_TTL
    db.add(Token(id=ids.token_id(), account_id=account_id, kind=Token.KIND_IOS,
                 token_hash=hash_token(raw), label=label, expires_at=expires))
    db.commit()
    return JSONResponse({"status": "paired", "app_token": raw, "expires_at": expires.isoformat()},
                        headers={"Cache-Control": "no-store"})


@router.get("/{code}", response_model=schemas.PairStatus)
def poll_pair(code: str, request: Request, poll_secret: str = Query(...), db: Session = Depends(get_db)):
    pair = _get_pair(db, code)
    _limit_poll(request, code)
    if pair_kind(pair) == "ios":
        raise HTTPException(status_code=404, detail="unknown daemon pair code")
    if not hmac.compare_digest(hash_token(poll_secret), pair.poll_secret_hash):
        raise HTTPException(status_code=401, detail="bad poll secret")
    if pair.status == PairRequest.STATUS_PENDING:
        return schemas.PairStatus(status="pending")
    if pair.status == PairRequest.STATUS_APPROVED:
        home_access.refuse_session(db, request.app.state.settings, pair.account_id)
        token = pair.minted_token
        pair.status = PairRequest.STATUS_CONSUMED
        pair.minted_token = None
        home_trial.start_once(db, pair.account_id)
        db.commit()
        return schemas.PairStatus(
            status="paired",
            account_id=pair.account_id,
            repo_id=pair.repo_id,
            daemon_token=token,
            # Messenger setup belongs to the shared connector panel. The
            # daemon handshake must not mint a second, invisible door code.
            telegram_pair=None,
        )
    return schemas.PairStatus(status="paired", account_id=pair.account_id, repo_id=pair.repo_id)
