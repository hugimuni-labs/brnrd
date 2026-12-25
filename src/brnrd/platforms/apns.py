"""Best-effort APNs alerts for board calls and older loom chat letters."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import time
from functools import lru_cache

import httpx
import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .. import home_access
from ..auth import token_expired
from ..models import IOSAlert, IOSDevice, Token

log = logging.getLogger(__name__)
_HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}
# The alert says only what kind of letter waits. Its text never goes to Apple:
# the app fetches it over the authenticated API when opened.
_CATEGORIES = {
    "letter": ("brnrd.reply", "New message"),
    "question": ("brnrd.open", "brnrd has a question"),
    "yes_no": ("brnrd.yes-no", "brnrd has a question"),
    "delivery": ("brnrd.open", "Work is ready"),
}


def claim_board_alerts(db, account_id: str, index, held) -> list[tuple[str, str]]:
    """Claim only events whose thread part is held at the index's revision."""
    if not isinstance(index, dict):
        return []
    alerts, hashes = index.get("ios_alerts"), index.get("parts")
    if not isinstance(alerts, dict) or not isinstance(hashes, dict):
        return []
    events = []
    for ref, row in alerts.items():
        if not isinstance(row, dict) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", ref):
            continue
        kind = row.get("kind")
        if not (kind == "ask" and ref.startswith("w-")
                or kind == "delivery" and ref.startswith("wish.result:")):
            continue
        key = f"thread/{row.get('thread')}"
        if key in held and hashes.get(key) == held[key].hash:
            events.append((ref, kind))
    if not events:
        return []
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(IOSAlert).on_conflict_do_nothing().returning(IOSAlert.ref)
    claimed = set(db.scalars(statement, [{"account_id": account_id, "ref": ref} for ref, _ in events]))
    return [(ref, kind) for ref, kind in events if ref in claimed]


def send_board_alerts(factory, settings, account_id: str, events: list[tuple[str, str]]) -> None:
    for ref, kind in events:
        body = "brnrd has a question" if kind == "ask" else "Work is ready"
        send_payload(factory, settings, account_id, {
            "aps": {"alert": {"title": "brnrd", "body": body}, "sound": "default"},
            "kind": kind,
            "ref": ref,
        })


@lru_cache(maxsize=4)
def _provider_token(team_id: str, key_id: str, key_b64: str, period: int) -> str:
    return jwt.encode({"iss": team_id, "iat": period * 1800}, base64.b64decode(key_b64, validate=True),
                      algorithm="ES256", headers={"kid": key_id})


def send_letter(factory, settings, account_id: str, letter) -> None:
    category, body = _CATEGORIES[letter.kind]
    payload = {
        "aps": {"alert": {"title": "brnrd", "body": body}, "category": category, "sound": "default"},
        "letter_id": letter.letter_id,
        **({"ref": letter.ref} if letter.ref else {}),
    }
    send_payload(factory, settings, account_id, payload)


def send_payload(factory, settings, account_id: str, payload: dict) -> None:
    credentials = (settings.apns_team_id, settings.apns_key_id, settings.apns_private_key_b64)
    if not all((*credentials, settings.apns_topic)):
        return

    with factory() as db:
        if not home_access.decide(db, settings, account_id).allowed:
            return
        registrations = list(db.scalars(
            select(IOSDevice).join(Token, IOSDevice.session_id == Token.id)
            .where(Token.account_id == account_id, Token.kind == Token.KIND_IOS,
                   Token.revoked.is_(False))
        ))
    if not registrations:
        return

    try:
        provider = _provider_token(*credentials, int(time.time()) // 1800)
    except (ValueError, binascii.Error, jwt.PyJWTError, UnsupportedAlgorithm):
        log.warning("APNs credentials could not be loaded")
        return

    headers = {
        "authorization": f"bearer {provider}",
        "apns-topic": settings.apns_topic,
        "apns-push-type": "alert",
        "apns-expiration": str(int(time.time()) + 3600),
    }
    with httpx.Client(http2=True, timeout=5.0, trust_env=False) as client:
        for device in registrations:
            # Recheck after the snapshot in case sign-out or a re-registration
            # occurred while an earlier device was being notified.
            with factory() as db:
                current = db.get(IOSDevice, (device.device_token, device.environment))
                token = db.get(Token, device.session_id)
                if (current is None or current.registration_id != device.registration_id
                        or token is None or token.revoked or token_expired(token)):
                    continue
            try:
                response = client.post(
                    f"{_HOSTS[device.environment]}/3/device/{device.device_token}",
                    headers=headers, json=payload,
                )
            except httpx.HTTPError:
                log.warning("APNs request failed")
                continue
            if response.status_code == 410:
                # Match this specific registration so a newer registration
                # survives an APNs reply to an old request.
                with factory() as db:
                    db.execute(delete(IOSDevice).where(
                        IOSDevice.device_token == device.device_token,
                        IOSDevice.environment == device.environment,
                        IOSDevice.registration_id == device.registration_id,
                    ))
                    db.commit()
            elif response.status_code != 200:
                log.warning("APNs rejected notification (HTTP %s)", response.status_code)
