"""Apply a person's board action to an ask in the loom's ledger."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone

from brr.daemon2.facts import Fact

from .ledger import append, read_facts
from .wishes import ASK_DEFERRAL, wishes


def apply_ask_action(home, wish: str, action: str, *, request_id: str, now: float | None = None) -> None:
    """Apply a validated person's action. Retries reuse the same request id.

    The caller authenticates the person and checks they may act on the ask.
    A handback is one owed letter, which also closes the ask. A deferral
    starts at its fact's timestamp and expires by clock without a second write.
    """
    if action not in {"your-call", "later"}:
        raise ValueError(f"unknown ask action {action!r}")
    if not request_id:
        raise ValueError("ask action needs a request id")

    facts = read_facts(home)
    ask = wishes(facts).get(wish)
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
