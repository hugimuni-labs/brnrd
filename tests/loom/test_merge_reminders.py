import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.conditions import signal_unread
from brr.loom.runtime.home import notice_id
from brr.loom.runtime.ledger import LedgerView
from brr.loom.runtime.project import fold
from brr.loom.runtime.waits import subject


@pytest.mark.parametrize("view", [list, LedgerView])
def test_merge_reminders_survive_replay_with_their_own_proof(view, tmp_path):
    rows = []
    repo = "hugimuni-labs/brnrd"
    ref = f"https://github.com/{repo}/pull/3258"
    pr = f"pr:{repo}#3258"
    merged = f"{pr} merged at 2026-12-19T11:00:00Z: {ref}"

    def add(kind, data, *, by="strand:worker", ident=None):
        at = f"2026-12-19T12:00:{len(rows):02d}+00:00"
        fact = Fact(kind=kind, id=ident or f"fact-{len(rows)}", by=by, at=at, data=data,
                    hlc=(len(rows) + 1, 0, "test"))
        rows.append(fact)
        return fact

    def park(wish, on=pr):
        return add("wish.read", {"wish": wish, "reading": f"waiting: {on}", "wait": {"on": on}})

    def deliver(wish, verified=True):
        data = {"wish": wish, "kind": "pr", "ref": ref, "line": "Fuel bar", "delivered": True}
        if verified:
            data["verified"] = f"{repo}#3258 merged at 7996575c"
        add("wish.result", data)

    def notice(read, outcome=merged):
        wish = read.data["wish"]
        ident = notice_id("wait", subject(SimpleNamespace(id=wish), {"at": read.at, "writer": read.by}))
        add("letter", {"id": ident, "to": "thread:inbox", "from": "loom",
                       "body": f"wait on {wish} resolved: {outcome}. Parked as: waiting"},
            by="loom:test", ident=ident)
        return ident

    for wish in ("fuel", "watch", "partial", "unchecked"):
        add("wish", {"wish": wish, "from": "person", "line": wish, "thread": "inbox"})
    fuel = park("fuel")
    duplicate = park("fuel")
    watch = park("watch", f"any({pr}, pr:{repo}#3259)")
    partial = park("partial")
    unchecked = park("unchecked")
    wrong_sha = park("fuel")
    add("wish.need", {"wish": "partial", "n": 1, "state": "open", "words": "Also check mobile"})
    deliver("fuel")
    deliver("partial")
    deliver("unchecked", verified=False)
    newer = park("fuel")

    retired = {notice(fuel), notice(duplicate, f"{pr} merged (7996575c)")}
    visible = {
        notice(watch, f"{pr} came first: {merged}"),
        notice(partial), notice(unchecked), notice(wrong_sha, f"{pr} merged (12345678)"),
        notice(newer),
    }

    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps([fact.row() for fact in rows]))
    restarted = view(Fact.from_row(row) for row in json.loads(ledger.read_text()))
    now = datetime(2026, 12, 21, tzinfo=timezone.utc)
    for replay in (view(rows), restarted):
        state = fold(replay)
        assert retired <= state.handled
        assert {item.key for item in signal_unread(replay, state, now)} == visible
        assert {fact.id for fact in state.accepted if fact.kind == "letter"} == visible | retired
