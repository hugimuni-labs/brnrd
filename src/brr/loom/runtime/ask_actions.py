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


ANSWERS = {"your-call": "choice", "done": "action", "decline": "action"}
ACTIONS = (*ANSWERS, "later", "reopen")


def answer_matches(ask, action: str, native: str) -> bool:
    if action not in ANSWERS:
        return True
    # Older installed boards may still show Your call on an untyped ask.
    if action == "your-call" and ask and not ask.ask_type:
        return True
    if not ask or ask.ask_type != ANSWERS[action] or not ask.presentation:
        return False
    token = ask.presentation.rsplit(":", 1)[-1]
    return native == action_message_id(ask.id, action, token)


def resident_close(wish) -> dict | None:
    """A close the resident made on the person's behalf, which the person may undo from the board:
    an implied acceptance, or an ask answered in the person's own letter (``--met letter:``)."""
    verdict = (wish.verdict or {}) if wish else {}
    shape = (verdict.get("as"), verdict.get("evidence"))
    if (shape in {("accepted", "implied"), ("answered", "letter")}
            and str(verdict.get("writer", "")).startswith("strand:")):
        return verdict
    return None


def check_action(wish, action, *, verdict=None, aside=False, from_draft=None, delivery_id=None) -> None:
    if action not in ACTIONS or not isinstance(wish, str) or not re.fullmatch(r"w-[A-Za-z0-9]{1,32}", wish):
        raise ValueError("ask action needs a wish and a recognized action")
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


def apply_ask_action(home, wish: str, action: str, *, request_id: str, now: float | None = None, close: str | None = None, source: Fact | None = None) -> None:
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
        closed = next((f for f in facts if f.id == close), None)
        if closed is not None and closed.data.get("as") == "answered":
            # An undo of "answered in your message": that letter did not settle the ask.
            notice(home, facts, "wish-reopened", close,
                   f"The person undid your close of ask {wish} on {closed.data.get('ref')}: {ask.line}",
                   "Their letter did not answer it; the ask is open again.",
                   thread=ask.thread, links=(wish,))
            return
        notice(home, facts, "wish-reopened", close,
               f"The person reopened {wish}: {ask.line}", "Take this wish back in hand.",
               thread=ask.thread, links=(wish,))
        return
    if ask is None or ask.sender != "resident":
        raise ValueError(f"no resident ask {wish}")
    if not ask.open:
        return

    if action in ANSWERS and (ask.ask_type or action != "your-call"):
        if (ask.ask_type == ANSWERS[action] and source is not None
                and ask.presentation == source.data.get("presentation")):
            _person_answer(home, ask, action, source)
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


def _person_answer(home, ask, action: str, source: Fact) -> None:
    """Land one linked person letter through the usual answer and wake projection."""
    data = source.data
    letter_id = source.id.replace("source:", "letter:", 1)
    body = {
        "done": "Done.",
        "decline": "I'm not doing it.",
        "your-call": f"Go with your recommendation: {ask.rec}",
    }[action]
    closes = action == "decline" or ask.answered_by == "press"
    append(home, Fact(kind="letter", by=f"loom:{home.install_id()}", id=letter_id, after=(source.id,),
                      data={"id": letter_id, "from": data["from"], "to": data["to"], "body": body,
                            "cites": source.id, "label": data["label"], "place": data["channel"],
                            "wish": ask.id, "links": [ask.id],
                            **({"closes_ask": ask.id} if closes else {})}))
