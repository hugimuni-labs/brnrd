"""Native Apple sign-in. A verified identity remains provisional until chosen."""

import hmac
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from brnrd import home_access, ids, terms
from brnrd.security import hash_token
from brnrd.auth import get_db
from brnrd.models import Account, AccountIdentity, AppleCredential, AppleSignIn, TermsAcceptance, Token
from brnrd.telegram_holds import lock_account
from .accounts import SESSION_TTL

router = APIRouter(prefix="/v1/ios/apple")


def client_for(request: Request):
    client = request.app.state.apple_client
    if client is None:
        raise HTTPException(404, "Apple sign-in unavailable")
    return client


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("/availability")
def availability(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"enabled": request.app.state.apple_client is not None}


@router.post("/begin")
def begin(request: Request, response: Response, db: Session = Depends(get_db)):
    client_for(request)
    response.headers["Cache-Control"] = "no-store"
    secret = ids.poll_secret()
    nonce = ids.poll_secret()
    current = now()
    db.execute(delete(AppleSignIn).where(AppleSignIn.expires_at <= current))
    db.add(AppleSignIn(id=hash_token(secret), nonce=nonce, expires_at=current + timedelta(minutes=5)))
    db.commit()
    return {"secret": secret, "nonce": nonce}


class Verify(BaseModel):
    secret: str = Field(max_length=128)
    token: str = Field(max_length=8192)
    code: str = Field(max_length=8192)


def flow(db: Session, secret: str) -> AppleSignIn:
    row = db.get(AppleSignIn, hash_token(secret))
    if row is None or row.expires_at <= now():
        raise HTTPException(410, "Apple sign-in expired")
    return row


def issue_ios(db: Session, request: Request, account: Account) -> dict:
    home_access.refuse_session(db, request.app.state.settings, account.id)
    raw = ids.ios_token()
    expires = datetime.now(timezone.utc) + SESSION_TTL
    db.add(Token(id=ids.token_id(), account_id=account.id, kind=Token.KIND_IOS,
                 token_hash=hash_token(raw), label="iPhone", expires_at=expires))
    return {"status": "paired", "app_token": raw, "expires_at": expires.isoformat()}


def identity_for(db: Session, subject: str) -> AccountIdentity | None:
    return db.scalar(select(AccountIdentity).where(
        AccountIdentity.provider == "apple", AccountIdentity.subject == subject,
    ))


@router.post("/verify")
def verify(payload: Verify, request: Request, response: Response, db: Session = Depends(get_db)):
    client = client_for(request)
    response.headers["Cache-Control"] = "no-store"
    row = flow(db, payload.secret)
    nonce = row.nonce
    if not nonce:
        raise HTTPException(409, "Apple sign-in already verified")
    try:
        claims = client.verify(payload.token, nonce)
    except (ValueError, jwt.PyJWTError):
        raise HTTPException(401, "Apple identity could not be verified") from None
    claimed = db.execute(update(AppleSignIn).where(
        AppleSignIn.id == row.id, AppleSignIn.nonce == nonce, AppleSignIn.expires_at > now(),
    ).values(nonce=None)).rowcount
    if claimed != 1:
        raise HTTPException(409, "Apple sign-in already used")
    db.commit()
    try:
        tokens = client.exchange(payload.code)
        exchanged = client.verify(tokens["id_token"], nonce)
        if exchanged["sub"] != claims["sub"] or not tokens["refresh_token"]:
            raise ValueError()
        encrypted = client.encryption.encrypt(tokens["refresh_token"].encode()).decode("ascii")
    except (AttributeError, KeyError, TypeError, ValueError, httpx.HTTPError, jwt.PyJWTError):
        raise HTTPException(401, "Apple authorization could not be verified") from None
    row = flow(db, payload.secret)
    identity = identity_for(db, claims["sub"])
    if identity is not None:
        account = db.get(Account, identity.account_id)
        if account is None or not lock_account(db, account.id):
            raise HTTPException(409, "Account no longer available")
        credential = db.get(AppleCredential, identity.id)
        if credential is None:
            db.add(AppleCredential(identity_id=identity.id, encrypted_token=encrypted))
        else:
            credential.encrypted_token = encrypted
        result = issue_ios(db, request, account)
        db.delete(row)
    else:
        row.subject = claims["sub"]
        row.encrypted_token = encrypted
        row.expires_at = now() + timedelta(minutes=15)
        result = {"status": "choose", "terms_version": terms.current(terms.DOC_TOS).version}
    db.commit()
    return result


class Finish(BaseModel):
    secret: str = Field(max_length=128)
    choice: str
    github_account_id: str | None = None
    proof: str = Field(default="", max_length=128)
    terms_version: str = Field(max_length=32)


@router.post("/finish")
def finish(payload: Finish, request: Request, response: Response, db: Session = Depends(get_db)):
    client_for(request)
    response.headers["Cache-Control"] = "no-store"
    doc = terms.current(terms.DOC_TOS)
    if payload.terms_version != doc.version:
        raise HTTPException(409, "Terms have changed. Start sign-in again to continue.")
    row = flow(db, payload.secret)
    if not row.subject or not row.encrypted_token:
        raise HTTPException(409, "Apple sign-in needs verification")
    if payload.choice == "link":
        if not proof_matches(row, payload.proof):
            return {"status": "not_ready"}
        account = db.get(Account, row.github_account_id) if row.github_account_id else None
        if account is None or account.deleted_at is not None or not account.github_id or account.id != payload.github_account_id:
            raise HTTPException(409, "Sign in with GitHub first")
        if not lock_account(db, account.id):
            raise HTTPException(409, "Account no longer available")
        if db.scalar(select(AccountIdentity.id).where(
            AccountIdentity.account_id == account.id, AccountIdentity.provider == "apple",
        )) is not None:
            raise HTTPException(409, "This brnrd account already has an Apple sign-in")
    elif payload.choice == "new":
        account = Account(id=ids.account_id())
        db.add(account)
    else:
        raise HTTPException(422, "Choose link or new")
    subject, encrypted = row.subject, row.encrypted_token
    claim = delete(AppleSignIn).where(
        AppleSignIn.id == row.id, AppleSignIn.subject == subject, AppleSignIn.expires_at > now(),
    )
    if payload.choice == "link":
        claim = claim.where(AppleSignIn.github_account_id == account.id,
                            AppleSignIn.link_proof_hash == hash_token(payload.proof))
    used = db.execute(claim).rowcount
    if used != 1:
        raise HTTPException(409, "Apple sign-in already used")
    identity = AccountIdentity(account_id=account.id, provider="apple", subject=subject)
    db.add(identity)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Apple identity already linked") from None
    db.add(AppleCredential(identity_id=identity.id, encrypted_token=encrypted))
    accepted = db.scalar(select(TermsAcceptance.id).where(
        TermsAcceptance.account_id == account.id, TermsAcceptance.document == doc.kind,
        TermsAcceptance.version == doc.version,
    ))
    if accepted is None:
        db.add(TermsAcceptance(
            id=ids.terms_acceptance_id(), account_id=account.id, document=doc.kind,
            version=doc.version, sha256=doc.sha256,
        ))
    result = issue_ios(db, request, account)
    db.commit()
    return result


class Link(BaseModel):
    secret: str = Field(max_length=128)


LINK_PREFIX = "/ios-apple-link/"


@router.post("/link")
def link(payload: Link, request: Request, response: Response, db: Session = Depends(get_db)):
    client_for(request)
    response.headers["Cache-Control"] = "no-store"
    row = flow(db, payload.secret)
    if not row.subject:
        raise HTTPException(409, "Apple sign-in needs verification")
    row.link_id = uuid4().hex
    row.github_account_id = None
    row.link_proof_hash = None
    url = "/auth/github/start?" + urlencode({"next": LINK_PREFIX + row.link_id, "switch": "1"})
    db.commit()
    return {"url": url}


class LinkStatus(Link):
    proof: str = Field(default="", max_length=128)


def proof_matches(row: AppleSignIn, proof: str) -> bool:
    return bool(proof and row.link_proof_hash and hmac.compare_digest(row.link_proof_hash, hash_token(proof)))


@router.post("/link-status")
def link_status(payload: LinkStatus, request: Request, response: Response, db: Session = Depends(get_db)):
    client_for(request)
    response.headers["Cache-Control"] = "no-store"
    row = flow(db, payload.secret)
    if not proof_matches(row, payload.proof):
        return {"ready": False}
    account = db.get(Account, row.github_account_id) if row.github_account_id else None
    if account is None or account.deleted_at is not None:
        return {"ready": False}
    return {"ready": True, "account_id": account.id, "github_login": account.github_login}


def accept_github_proof(db: Session, link_id: str, github_id: str) -> str | None:
    account = db.scalar(select(Account).where(
        Account.github_id == github_id, Account.deleted_at.is_(None),
    ))
    if account is None:
        return None
    proof = ids.poll_secret()
    claimed = db.execute(update(AppleSignIn).where(
        AppleSignIn.link_id == link_id, AppleSignIn.subject.is_not(None),
        AppleSignIn.github_account_id.is_(None), AppleSignIn.expires_at > now(),
    ).values(link_id=None, github_account_id=account.id, link_proof_hash=hash_token(proof))).rowcount
    db.commit()
    return proof if claimed == 1 else None
