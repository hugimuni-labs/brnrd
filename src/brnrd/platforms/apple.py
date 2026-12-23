"""Server-side Sign in with Apple credentials and protocol calls."""

import base64
import binascii
import logging
import re
import time
from dataclasses import dataclass, field

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.hazmat.primitives.asymmetric.ec import EllipticCurvePrivateKey, SECP256R1

ISSUER = "https://appleid.apple.com"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppleClient:
    team_id: str
    key_id: str
    client_id: str
    signing_key: EllipticCurvePrivateKey = field(repr=False)
    encryption: Fernet = field(repr=False)
    keys: jwt.PyJWKClient = field(repr=False)

    def verify(self, token: str, nonce: str) -> dict:
        if jwt.get_unverified_header(token).get("alg") != "RS256":
            raise jwt.InvalidAlgorithmError()
        key = self.keys.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"], issuer=ISSUER, audience=self.client_id,
            options={"require": ["iss", "aud", "exp", "sub", "nonce"], "strict_aud": True},
        )
        if claims["nonce"] != nonce or not isinstance(claims["sub"], str) or not 0 < len(claims["sub"]) <= 320:
            raise jwt.InvalidTokenError()
        return claims

    def _credentials(self) -> dict[str, str]:
        now = int(time.time())
        secret = jwt.encode(
            {"iss": self.team_id, "sub": self.client_id, "aud": ISSUER, "iat": now, "exp": now + 300},
            self.signing_key, algorithm="ES256", headers={"kid": self.key_id},
        )
        return {"client_id": self.client_id, "client_secret": secret}

    def exchange(self, code: str) -> dict:
        response = httpx.post(
            ISSUER + "/auth/token",
            data={**self._credentials(), "grant_type": "authorization_code", "code": code},
            timeout=8,
        )
        response.raise_for_status()
        return response.json()

    def revoke(self, encrypted_token: str) -> None:
        token = self.encryption.decrypt(encrypted_token.encode("ascii")).decode("utf-8")
        response = httpx.post(
            ISSUER + "/auth/revoke",
            data={**self._credentials(), "token": token, "token_type_hint": "refresh_token"},
            timeout=8,
        )
        response.raise_for_status()


def configured_client(settings) -> AppleClient | None:
    values = {
        "TEAM_ID": settings.apple_team_id,
        "KEY_ID": settings.apple_key_id,
        "CLIENT_ID": settings.apple_client_id,
        "PRIVATE_KEY_B64": settings.apple_private_key_b64,
        "TOKEN_ENCRYPTION_KEY": settings.apple_token_encryption_key,
    }
    if not any(values.values()):
        return None
    missing = [key for key, value in values.items() if not value]
    if missing:
        logger.warning("Apple sign-in disabled: missing %s", ", ".join("BRNRD_APPLE_" + key for key in missing))
        return None
    if not all(re.fullmatch(r"[A-Z0-9]{10}", values[key]) for key in ("TEAM_ID", "KEY_ID")):
        logger.warning("Apple sign-in disabled: invalid team ID or key ID")
        return None
    if not re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", settings.apple_client_id):
        logger.warning("Apple sign-in disabled: invalid client ID")
        return None
    try:
        private_key = load_pem_private_key(base64.b64decode(settings.apple_private_key_b64, validate=True), None)
        if not isinstance(private_key, EllipticCurvePrivateKey) or not isinstance(private_key.curve, SECP256R1):
            raise ValueError()
    except (ValueError, TypeError, binascii.Error, UnsupportedAlgorithm):
        logger.warning("Apple sign-in disabled: invalid signing key")
        return None
    try:
        encryption = Fernet(settings.apple_token_encryption_key)
    except (ValueError, TypeError, binascii.Error):
        logger.warning("Apple sign-in disabled: invalid token encryption key")
        return None
    return AppleClient(
        settings.apple_team_id, settings.apple_key_id, settings.apple_client_id,
        private_key, encryption, jwt.PyJWKClient(ISSUER + "/auth/keys", timeout=5),
    )


def queue_revocations(db, account_id: str) -> None:
    """Stage erasure and revocation in the same transaction, without I/O."""
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    from sqlalchemy import delete, select

    from brnrd.models import AccountIdentity, AppleCredential, AppleRevocation, AppleSignIn

    identities = select(AccountIdentity.id).where(AccountIdentity.account_id == account_id)
    credentials = db.scalars(select(AppleCredential).where(AppleCredential.identity_id.in_(identities)))
    expires = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=30)
    for credential in credentials:
        db.add(AppleRevocation(id=uuid4().hex, encrypted_token=credential.encrypted_token, expires_at=expires))
    db.execute(delete(AppleCredential).where(AppleCredential.identity_id.in_(identities)))
    db.execute(delete(AppleSignIn).where(AppleSignIn.github_account_id == account_id))


def retry_revocations(factory, client: AppleClient | None) -> None:
    from datetime import datetime, timezone

    from cryptography.fernet import InvalidToken
    from sqlalchemy import delete, func, select

    from brnrd.models import AppleRevocation, AppleSignIn

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with factory() as db:
        db.execute(delete(AppleRevocation).where(AppleRevocation.expires_at <= now))
        db.execute(delete(AppleSignIn).where(AppleSignIn.expires_at <= now))
        pending = []
        if client is not None:
            pending = list(db.execute(select(AppleRevocation.id, AppleRevocation.encrypted_token)
                                      .order_by(func.random()).limit(20)))
        db.commit()
    for queue_id, encrypted_token in pending:
        try:
            client.revoke(encrypted_token)
        except (httpx.HTTPError, InvalidToken):
            continue
        with factory() as db:
            db.execute(delete(AppleRevocation).where(AppleRevocation.id == queue_id))
            db.commit()
