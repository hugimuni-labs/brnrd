"""Unsent writing and notes, outside the letter and wish projections."""

import hashlib
import json
import re

from brr.daemon2.facts import Fact

from .ledger import append, kind_facts


ID = r"[A-Za-z0-9_-]{1,64}"
MAX_REV = 2**53 - 1
KINDS = {"draft", "draft.dropped"}


def desk_fields(value):
    """The Desk route is inert context. Only an explicit verdict can answer an ask."""
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - {"about", "answering", "armed", "delivery_id", "replying"}:
        raise ValueError("invalid desk context")
    for key in ("answering", "armed", "delivery_id"):
        if key in value and (not isinstance(value[key], str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,160}", value[key])):
            raise ValueError("invalid draft intent")
    for key, keys in (("about", {"kind", "id", "thread", "label"}), ("replying", {"id", "line"})):
        if key not in value:
            continue
        row = value[key]
        if (not isinstance(row, dict) or set(row) != keys
                or any(not isinstance(v, str) or len(v) > 512 for v in row.values()) or not row["id"]):
            raise ValueError("invalid draft reference")
        if key == "about" and (row["kind"] not in {"thread", "wish", "ask", "result", "review", "letter"}
                               or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", row["thread"])):
            raise ValueError("invalid discussion reference")
    return {"desk": json.dumps(value, separators=(",", ":"))}


def desk_context(fm):
    if "desk" not in fm:
        return {}
    value = json.loads(fm["desk"])
    return {"desk": value} if desk_fields(value) else {}


def send_id(ident: str, body: str) -> str:
    """Retries of the same text share a letter id on both board routes."""
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return f"draft-{ident}-{digest}"


def fields(kind, ident, rev, body):
    """Validate a board operation before writing its connector envelope."""
    if not isinstance(ident, str) or not re.fullmatch(ID, ident):
        raise ValueError("invalid draft id")
    if kind == "draft.dropped":
        return {"draft_id": ident}
    if kind != "draft" or type(rev) is not int or not 1 <= rev <= MAX_REV:
        raise ValueError("invalid draft revision")
    if not isinstance(body, str) or not body.strip() or len(body) > 20_000:
        raise ValueError("draft needs 1 to 20000 characters of text")
    return {"draft_id": ident, "rev": str(rev)}


def ingest(home, fm, sender, facts):
    """A connector save ends here. It never enters source or letter intake."""
    if not sender.startswith("person:"):
        raise ValueError("drafts require an enrolled person")
    kind, ident = fm["kind"], fm.get("draft_id")
    rev = int(fm.get("rev", "0"))
    fields(kind, ident, rev, fm["body"])
    if any(f.kind == "draft" and f.data["id"] == ident and f.by != sender for f in facts):
        raise ValueError("draft belongs to another person")
    if kind == "draft.dropped":
        return append(home, Fact(kind=kind, by=sender, id=f"draft.dropped:{ident}", data={"id": ident}))
    thread = fm.get("thread") or home.main_thread()
    if "desk" not in fm and not home.routable(thread):
        thread = home.main_thread()
    return append(home, Fact(kind=kind, by=sender, id=f"draft:{ident}:{rev}",
                             data={"id": ident, "rev": rev, "body": fm["body"], "thread": thread, "from": sender,
                                   **desk_context(fm)}))


def _project(facts, by=None):
    latest, closed, comments = {}, {}, {}
    for fact in facts:
        kind = fact.kind
        if kind == "note" and by is not None:
            ref = fact.data.get("re")
            if isinstance(ref, str) and ref.startswith("draft:") and "rev" in fact.data:
                comments.setdefault(ref.removeprefix("draft:"), []).append(
                    {"id": fact.id, "body": fact.data["body"], "at": fact.at})
        elif by is None or fact.by == by:
            if kind == "draft":
                ident = fact.data["id"]
                if ident not in latest or fact.data["rev"] > latest[ident].data["rev"]:
                    latest[ident] = fact
            elif kind in {"draft.sent", "draft.dropped"}:
                ident = fact.data["id"]
                if kind == "draft.sent" or ident not in closed:
                    closed[ident] = fact.data.get("letter")
    active = sorted((fact for ident, fact in latest.items() if ident not in closed),
                    key=lambda fact: (fact.at, fact.id))
    return active, closed, comments


def open_drafts(facts):
    return _project(facts)[0]


def board_drafts(facts, person, letters):
    rows = kind_facts(facts, "draft", "draft.sent", "draft.dropped", "note")
    active, closed, comments = _project(rows, f"person:{person}")
    by_letter = {letter: comments[ident] for ident, letter in closed.items() if letter and ident in comments}
    for i, row in enumerate(letters):
        if attached := by_letter.get(row["id"]):
            letters[i] = dict(row, draft_comments=attached)
    return {
        "drafts": [dict(fact.data, at=fact.at, comments=comments.get(fact.data["id"], [])) for fact in active],
        "closed_drafts": list(closed),
    }


def summary(facts, strand):
    active = open_drafts(facts)
    if not active:
        return ""
    from .project import sender_threads

    writers = sender_threads(facts)
    thread = writers.get(strand)
    read = {f.data["draft"] for f in facts if f.kind == "draft.read"
            and (f.by == f"strand:{strand}" or (thread and writers.get(f.by.removeprefix("strand:")) == thread))}
    return f"drafts: {len(active)} · {sum(f.id not in read for f in active)} changed since your last read"


def comment(home, strand, ref, body):
    if not body.strip():
        raise ValueError("a draft comment needs text")
    from .ledger import LedgerConflict, read_facts

    ident = ref.removeprefix("draft:")
    draft = next((f for f in open_drafts(read_facts(home)) if f.data["id"] == ident), None)
    if draft is None:
        raise ValueError(f"no open draft {ident}")
    rev = draft.data["rev"]
    try:
        return append(home, Fact(kind="note", by=f"strand:{strand}", id=f"note:draft:{ident}:{rev}",
                                 data={"re": ref, "rev": rev, "body": body})).id
    except LedgerConflict as exc:
        raise ValueError("this revision already has a comment") from exc
