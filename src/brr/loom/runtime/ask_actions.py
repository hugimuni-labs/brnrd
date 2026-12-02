"""Apply a person's board action to an ask in the loom's ledger."""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone

from brr.daemon2.facts import Fact

from .ledger import append, read_facts
from .wishes import ASK_DEFERRAL, wishes


ACTIONS = ("your-call", "later", "reopen")


def resident_close(wish) -> dict | None:
    verdict = (wish.verdict or {}) if wish else {}
    if (verdict.get("as") == "accepted" and verdict.get("evidence") == "implied"
            and str(verdict.get("writer", "")).startswith("strand:")):
        return verdict
    return None


def check_action(wish, action, *, verdict=None, aside=False, from_draft=None, delivery_id=None) -> None:
    if action not in ACTIONS or not isinstance(wish, str) or not re.fullmatch(r"w-[A-Za-z0-9]{1,32}", wish):
        raise ValueError("ask action needs a wish and your-call, later or reopen")
    if verdict or aside or from_draft or delivery_id:
        raise ValueError("ask action cannot carry a verdict, aside, delivery or draft")


def action_message_id(wish, action, request, **fields) -> str | None:
    """Validate the board action and give retries the same native message ID."""
    if action is None and request is None:
        return None
    check_action(wish, action, **fields)
    if not isinstance(request, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request):
        raise ValueError("ask action needs a request id")
    key = json.dumps([wish, action, request], separators=(",", ":"))
    return "ask-" + hashlib.sha256(key.encode()).hexdigest()[:32]


def apply_ask_action(home, wish: str, action: str, *, request_id: str, now: float | None = None, close: str | None = None) -> None:
    """Apply a validated person's action. Retries reuse the same request id.

    The caller authenticates the person and checks they may act on the ask.
    A handback is one owed letter, which also closes the ask. A deferral
    starts at its fact's timestamp and expires by clock without a second write.
    """
    if action not in ACTIONS:
        raise ValueError(f"unknown ask action {action!r}")
    if not request_id:
        raise ValueError("ask action needs a request id")

    facts = read_facts(home)
    ask = wishes(facts).get(wish)
    if action == "reopen":
        from .lifecycle import reopen_from_board
        from .loom import notice

        if not close or ask is None:
            return
        ident = "wish.reopened:" + hashlib.sha256(close.encode()).hexdigest()
        existing = next((f for f in facts if f.id == ident), None)
        verdict = resident_close(ask)
        if existing is None:
            if not verdict or verdict["id"] != close:
                return
            reopen_from_board(home, ask.thread, wish)
            append(home, Fact(kind="wish.reopened", id=ident, by=f"loom:{home.install_id()}",
                              after=(close,), data={"wish": wish, "close": close}))
        notice(home, facts, "wish-reopened", close,
               f"The person reopened {wish}: {ask.line}", "Take this wish back in hand.",
               thread=ask.thread, links=(wish,))
        return
    if ask is None or ask.sender != "resident":
        raise ValueError(f"no resident ask {wish}")
    if not ask.open:
        return

    if action == "your-call":
        from .loom import notice
        notice(home, facts, "ask-handed-back", wish, f"The person handed back your ask {wish}.",
               f"The decision is yours: {ask.line}", thread=ask.thread, links=(wish,), closes_ask=wish)
        return

    now = time.time() if now is None else now
    key = json.dumps([wish, request_id], separators=(",", ":"))
    ident = "ask.deferred:" + hashlib.sha256(key.encode()).hexdigest()
    # The ledger keeps the first timestamp even if the request is replayed after expiry.
    append(home, Fact(kind="ask.deferred", id=ident, by=f"loom:{home.install_id()}",
                      at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
                      data={"wish": wish, "seconds": ASK_DEFERRAL}))
