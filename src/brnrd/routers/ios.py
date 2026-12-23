"""Manage app sessions and APNs registrations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .. import home_access
from ..auth import Principal, account_id_from_session_cookie, get_db, release_read, require_ios, token_expired
from ..models import IOSDevice, Token
from ..platforms import apns
from .daemons import admit_ios_alert

router = APIRouter(tags=["ios"])


class DeviceRegistration(BaseModel):
    device_token: str = Field(min_length=2, max_length=512, pattern=r"^(?:[0-9a-fA-F]{2})+$")
    environment: Literal["production", "sandbox"]


def _browser_account(request: Request, db: Session = Depends(get_db)) -> str:
    account_id = account_id_from_session_cookie(request, db)
    if account_id is None:
        raise HTTPException(status_code=401, detail="browser sign-in required")
    return account_id


def _revoke(db: Session, account_id: str, session_id: str) -> Response:
    updated = db.execute(
        update(Token)
        .where(Token.id == session_id, Token.kind == Token.KIND_IOS, Token.account_id == account_id)
        .values(revoked=True)
    ).rowcount
    if not updated:
        raise HTTPException(status_code=404, detail="iPhone session not found")
    db.execute(delete(IOSDevice).where(IOSDevice.session_id == session_id))
    db.commit()
    return Response(status_code=204)


@router.get("/v1/accounts/ios-sessions")
def list_sessions(response: Response, account_id: str = Depends(_browser_account),
                  db: Session = Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    tokens = db.scalars(
        select(Token)
        .where(Token.account_id == account_id, Token.kind == Token.KIND_IOS, Token.revoked.is_(False))
        .order_by(Token.created_at.desc())
    )
    return [{"id": token.id, "label": token.label, "created_at": token.created_at.isoformat()}
            for token in tokens if not token_expired(token)]


@router.delete("/v1/accounts/ios-sessions/{session_id}", status_code=204)
def revoke_session(session_id: str, account_id: str = Depends(_browser_account),
                   db: Session = Depends(get_db)):
    return _revoke(db, account_id, session_id)


@router.delete("/v1/loom/ios-session", status_code=204)
def sign_out(principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    return _revoke(db, principal.account_id, principal.token.id)


@router.put("/v1/loom/ios-device", status_code=204)
def register_device(payload: DeviceRegistration, request: Request,
                    principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    session_id = principal.token.id
    home_access.refuse_session(db, request.app.state.settings, principal.account_id)
    db.rollback()
    # Serialize registration with revocation, including a revoke that landed
    # after the authentication read. A sign-out either wins here or deletes
    # the registration after this transaction commits.
    active = db.execute(
        update(Token)
        .where(Token.id == session_id, Token.revoked.is_(False),
               Token.expires_at > datetime.now(timezone.utc))
        .values(revoked=False)
        .execution_options(synchronize_session=False)
    ).rowcount
    if not active:
        raise HTTPException(status_code=401, detail="inactive iPhone session")
    db.execute(delete(IOSDevice).where(IOSDevice.session_id == session_id))
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    values = {"session_id": session_id, "registration_id": uuid4().hex}
    statement = insert(IOSDevice).values(
        device_token=payload.device_token.lower(), environment=payload.environment, **values
    )
    # A device token already held by another account's live session stays
    # theirs: take the row over only from this account or a dead session.
    takeable = IOSDevice.session_id.in_(select(Token.id).where(or_(
        Token.account_id == principal.account_id, Token.revoked.is_(True),
        Token.expires_at <= datetime.now(timezone.utc),
    )))
    written = db.execute(statement.on_conflict_do_update(
        index_elements=[IOSDevice.device_token, IOSDevice.environment], set_=values, where=takeable,
    )).rowcount
    if not written:
        db.rollback()
        raise HTTPException(status_code=409, detail="device is registered to another session")
    db.commit()
    return Response(status_code=204)


@router.delete("/v1/loom/ios-device", status_code=204)
def unregister_device(principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    db.execute(delete(IOSDevice).where(IOSDevice.session_id == principal.token.id))
    db.commit()
    return Response(status_code=204)


class OutboundLetter(BaseModel):
    """Which letter waits, never its text: the alert is generic and the app fetches the letter."""

    letter_id: str = Field(min_length=1, max_length=128)
    kind: Literal["letter", "question", "yes_no", "delivery"] = "letter"
    ref: str | None = Field(default=None, max_length=128)


def _session_live():
    """Still able to take an alert. NULL ``expires_at`` is non-expiring, as ``token_expired``.

    A set expiry uses the same SQL bound ``register_device`` already writes.
    """
    return or_(Token.expires_at.is_(None), Token.expires_at > datetime.now(timezone.utc))


@router.post("/v1/daemons/loom/ios-notifications", status_code=202)
def notify_ios(letter: OutboundLetter, request: Request, background: BackgroundTasks,
               principal: Principal = Depends(admit_ios_alert), db: Session = Depends(get_db)):
    """Queue an alert; ``devices`` tells the relay whether to keep calling for this account."""
    account_id = principal.account_id
    devices = db.scalar(
        select(func.count()).select_from(IOSDevice).join(Token, IOSDevice.session_id == Token.id)
        .where(Token.account_id == account_id, Token.kind == Token.KIND_IOS, Token.revoked.is_(False),
               _session_live())
    ) or 0
    release_read(db, principal)
    db.rollback()
    if devices:
        background.add_task(apns.send_letter, request.app.state.SessionLocal,
                            request.app.state.settings, account_id, letter)
    return JSONResponse({"devices": devices}, status_code=202, background=background)


class ComputerPair(BaseModel):
    code: str = Field(min_length=1, max_length=16)


@router.post("/v1/ios/computer")
def pair_computer(payload: ComputerPair, request: Request,
                  principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    from .web_auth import approve_computer

    if request.app.state.apple_client is None:
        raise HTTPException(404, "Computer pairing unavailable")
    home_access.refuse_session(db, request.app.state.settings, principal.account_id)
    code = payload.code.strip().upper()
    return approve_computer(request, db, principal.account_id, code, {"approve_secret": code}, phone=True)


class DeleteFromPhone(BaseModel):
    confirmation: str = Field(max_length=32)


@router.post("/v1/ios/account/delete", status_code=204)
def delete_from_phone(payload: DeleteFromPhone, request: Request,
                      principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    from brnrd import account_deletion
    from brnrd.models import Account
    from brnrd import stripe_api

    account = db.get(Account, principal.account_id)
    if account is None or account.deleted_at is not None:
        raise HTTPException(404, "Account not found")
    if payload.confirmation != "DELETE":
        raise HTTPException(400, "Type DELETE to confirm")
    try:
        account_deletion.delete_account(db, request.app.state.settings, account)
    except stripe_api.StripeError as exc:
        raise HTTPException(exc.status_code, exc.detail) from None
    return Response(status_code=204)


@router.get("/v1/ios/computer")
def computer_status(principal: Principal = Depends(require_ios), db: Session = Depends(get_db)):
    from brnrd.models import Account, AccountIdentity, Daemon

    account = db.get(Account, principal.account_id)
    if account is None or account.deleted_at is not None:
        raise HTTPException(404, "Account not found")
    connected = db.scalar(select(Daemon.id).where(Daemon.account_id == account.id).limit(1)) is not None
    apple_linked = db.scalar(select(AccountIdentity.id).where(
        AccountIdentity.account_id == account.id, AccountIdentity.provider == "apple",
    )) is not None
    return {"connected": connected, "apple_only": not bool(account.github_id), "apple_linked": apple_linked}
