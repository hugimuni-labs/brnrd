"""Unsent writing and notes, outside the letter and wish projections."""

import re

from brr.daemon2.facts import Fact

from .ledger import append


ID = r"[A-Za-z0-9_-]{1,64}"
MAX_REV = 2**53 - 1
KINDS = {"draft", "draft.dropped"}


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
    if not home.routable(thread):
        thread = home.main_thread()
    return append(home, Fact(kind=kind, by=sender, id=f"draft:{ident}:{rev}",
                             data={"id": ident, "rev": rev, "body": fm["body"], "thread": thread, "from": sender}))


def open_drafts(facts):
    latest, closed = {}, set()
    for fact in facts:
        if fact.kind == "draft":
            ident = fact.data["id"]
            if ident not in latest or fact.data["rev"] > latest[ident].data["rev"]:
                latest[ident] = fact
        elif fact.kind in {"draft.sent", "draft.dropped"}:
            closed.add(fact.data["id"])
    return sorted((fact for ident, fact in latest.items() if ident not in closed),
                  key=lambda f: (f.at, f.id))


def notes(facts):
    found = {}
    for fact in facts:
        ref = fact.data.get("re") if fact.kind == "note" else None
        if isinstance(ref, str) and ref.startswith("draft:") and "rev" in fact.data:
            found.setdefault(ref.removeprefix("draft:"), []).append(
                {"id": fact.id, "body": fact.data["body"], "at": fact.at})
    return found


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
