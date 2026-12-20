"""Retire redundant single-PR wake letters from replayable delivery evidence."""

import re

from .home import notice_id

# The legacy wait writer included either the recorded merge SHA or the forge URL.
_MERGED = re.compile(
    r"(?P<pr>pr:[\w.-]+/[\w.-]+#\d+) merged "
    r"(?:\((?P<sha>[0-9a-f]{8,40})\)|at \S+: https://github\.com/\S+)"
)


def covered(wish, read, outcome, facts):
    """Require the same wish, park, PR and checked delivery after the park."""
    from .needs import live
    from .verify import pull_of

    match = _MERGED.fullmatch(outcome)
    if not match or (read.get("wait") or {}).get("on") != match["pr"]:
        return False
    if wish.reopened_at > read["at"] or any(line["at"] > read["at"] for line in wish.lines):
        return False
    rows = live(wish)
    if any(row["at"] > read["at"] or row["state"] != "met" or not row.get("verified") for row in rows):
        return False
    repo, _, number = match["pr"][3:].partition("#")
    for result in wish.results:
        if result["at"] <= read["at"] or not result["delivered"] or result.get("not_yet"):
            continue
        if result["kind"] != "pr" or pull_of(result["ref"], "pr", facts) != (repo, int(number)):
            continue
        if any(pull_of(row.get("ref", ""), "pr", facts) != (repo, int(number)) for row in rows):
            continue
        sha = result.get("held") or ""
        if not sha:
            verified = re.fullmatch(rf"{re.escape(repo)}#{number} merged at ([0-9a-f]{{8}})(?:, .* as CI says)?",
                                    result.get("verified") or "")
            sha = verified[1] if verified else ""
        if sha and (not match["sha"] or sha[:8] == match["sha"][:8]):
            return True
    return False


def retired(facts):
    """Leave the letters in the ledger. Only remove them from the owed view."""
    from .ledger import kind_facts
    from .project import cached_projection, is_notice
    from .waits import subject
    from .wishes import WISH_KINDS, told

    def build(rows):
        notices = {fact.id: fact for fact in kind_facts(rows, "letter")
                   if fact.id.startswith("loom/wait-") and is_notice(fact)}
        if not notices:
            return frozenset()
        done = set()
        for wish in told(facts).values():
            if not any(result["delivered"] for result in wish.results):
                continue
            for read in wish.reads:
                if not str((read.get("wait") or {}).get("on") or "").startswith("pr:"):
                    continue
                ident = notice_id("wait", subject(wish, read))
                notice = notices.get(ident)
                if notice is None:
                    continue
                prefix = f"wait on {wish.id} resolved: "
                first = str(notice.data.get("body") or "").partition("\n")[0]
                if not first.startswith(prefix):
                    continue
                outcome, sep, _ = first[len(prefix):].partition(". Parked as: ")
                if sep and covered(wish, read, outcome, rows):
                    done.add(ident)
        return frozenset(done)

    return cached_projection(facts, "retired-merge-reminders", (), build,
                             kinds=(*WISH_KINDS, "pr.opened"))
