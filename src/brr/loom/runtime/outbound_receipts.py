"""Read-only evidence for outbound channel letters, keyed by the send ID."""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from brr.daemon2.facts import Fact

from .home import home_of_room, is_channel
from .ledger import read_kinds
from .port import parse_frontmatter


@dataclass(frozen=True)
class OutboundReceipt:
    id: str
    state: str
    age_seconds: int
    age_basis: str
    transport_state: str | None = None
    platform_ids: tuple[str | int, ...] = ()
    disposition: str | None = None
    attachment_sent: bool | None = None
    visibility: str = "unknown"


def _epoch(value, fallback: float) -> float:
    try:
        stamp = float(value)
        return stamp if math.isfinite(stamp) else fallback
    except (TypeError, ValueError, OverflowError):
        return fallback


def project(facts: list[Fact], *, now: float) -> dict[str, OutboundReceipt]:
    """Project ledger evidence for board consumers with an existing fact snapshot."""
    letters, speech, parts, dispositions = {}, {}, {}, {}
    for fact in facts:
        data = fact.data
        if fact.kind == "letter" and fact.by.startswith("strand:") and is_channel(data.get("to")):
            letters[fact.id] = fact
        elif fact.kind == "speech":
            key = data.get("key")
            previous = speech.get(key)
            if previous is None or previous.get("state") != "sent":
                speech[key] = data
        elif fact.kind == "speech.part":
            part = data.get("receipt", {}).get("message_id")
            if isinstance(part, (str, int)) and not isinstance(part, bool) and part != "":
                parts.setdefault(data.get("key"), {})[fact.id] = part
        elif fact.kind == "letter.disposed":
            for disposition in data.get("dispositions", ()):
                dispositions[disposition["id"]] = disposition.get("reason")

    receipts = {}
    for key, letter in letters.items():
        routed_at = datetime.fromisoformat(letter.at.replace("Z", "+00:00")).timestamp()
        queued_at = _epoch(letter.data.get("queued_at", letter.data.get("sent_at")), routed_at)
        attempt = speech.get(key, {})
        state = attempt.get("state")
        ids = tuple(parts.get(key, {}).values())
        receipts[key] = OutboundReceipt(
            id=key,
            state="confirmed" if state == "sent" and ids else "routed",
            age_seconds=max(0, int(now - queued_at)),
            age_basis="routed" if queued_at == routed_at else "queued",
            transport_state=state,
            platform_ids=ids,
            disposition=dispositions.get(key),
            attachment_sent=attempt.get("attach", {}).get("sent"),
        )
    return receipts


def collect(room: Path, key: str, *, now: float | None = None) -> OutboundReceipt | None:
    """Read the spool before the ledger, as ingestion appends before unlinking."""
    now = time.time() if now is None else now
    queued = None
    strand, _, stem = key.partition("/")
    if strand == room.name and stem and "/" not in stem:
        for folder, state in (("out", "queued"), ("rejected", "rejected")):
            path = room / "port" / folder / f"{stem}.md"
            try:
                with path.open() as stream:
                    fields = parse_frontmatter(stream.read())
                    import os
                    mtime = os.fstat(stream.fileno()).st_mtime
            except FileNotFoundError:
                continue
            if fields.get("id") == key and fields.get("kind") == "letter" and is_channel(fields.get("to")):
                stamp = _epoch(fields.get("queued_at"), mtime)
                queued = OutboundReceipt(key, state, max(0, int(now - stamp)), "queued")
    facts = read_kinds(home_of_room(room), ("letter", "speech", "speech.part", "letter.disposed"))
    return project(facts, now=now).get(key, queued)


def main(argv: list[str]) -> int:
    from .refusals import Parser
    from .verbs_loom import _room

    parser = Parser(verb="receipt")
    parser.add_argument("id", help="message ID printed by runtime send")
    parser.add_argument("--room")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    receipt = collect(_room(args.room).resolve(), args.id)
    if receipt is None:
        print(json.dumps({"id": args.id, "state": "unknown"}) if args.json
              else f"{args.id} · no outbound receipt found")
        return 1
    if args.json:
        print(json.dumps(asdict(receipt)))
    else:
        details = [receipt.id, receipt.state,
                   f"{receipt.age_seconds}s since {receipt.age_basis}"]
        if receipt.transport_state:
            details.append(f"transport {receipt.transport_state}")
        if receipt.platform_ids:
            details.append("platform IDs " + json.dumps(receipt.platform_ids))
        if receipt.disposition:
            details.append(receipt.disposition)
        if receipt.attachment_sent is not None:
            details.append("attachment sent" if receipt.attachment_sent else "attachment refused")
        details.append("visibility unknown")
        print(" · ".join(details))
    return 0
