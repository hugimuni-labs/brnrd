"""What one boundary render costs on the tick's compact wishes, and why a kept render was not reused."""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path

from brr.loom.runtime import loom, tally
from brr.loom.runtime.wishes import Wish, owed_lefts


class BuiltPerRead(Mapping):
    """Like CompactWishes: every value read builds the wish again, and is counted."""

    def __init__(self, wishes):
        self.rows = {w.id: w for w in wishes}
        self.built = 0

    def __getitem__(self, wid):
        self.built += 1
        return self.rows[wid]

    def __iter__(self):
        return iter(self.rows)

    def __len__(self):
        return len(self.rows)


def _found():
    wishes = [Wish(id=f"w-open{i}", sender="person", thread="inbox", born=f"2026-12-21T10:0{i}:00+00:00",
                   line=f"open {i}") for i in range(4)]
    wishes += [Wish(id=f"w-other{i}", sender="person", thread=f"t{i}", born="2026-12-20T00:00:00+00:00")
               for i in range(40)]
    # An ask under w-open1, born after it: that wish has said what is left.
    wishes.append(Wish(id="w-ask", sender="resident", parent="w-open1", thread="inbox",
                       born="2026-12-21T11:00:00+00:00", line="an ask"))
    return wishes


def test_owed_lefts_reads_every_wish_once_however_many_rows_are_open():
    found = BuiltPerRead(_found())
    owed = owed_lefts(found, [], "inbox", "s-x")
    assert found.built <= len(found)
    # Same answer as a plain dict: the asked wish is not owed, the others are new.
    assert owed == owed_lefts({w.id: w for w in _found()}, [], "inbox", "s-x")
    assert [ident for ident, _ in owed] == ["w-open0", "w-open2", "w-open3"]


def _prior(facts, key, paths=None, age=0.0):
    return (key, time.monotonic() - age, paths or {}, {}, "text", facts)


def test_a_render_miss_names_the_first_keep_condition_that_failed(tmp_path: Path):
    facts = object()
    key = ("s-x", 3, 10, "inbox", "fuel a", "")
    stat = loom._stat
    assert loom._render_miss(None, key, facts, stat) == "first"
    assert loom._render_miss(_prior(object(), key), key, facts, stat) == "facts"
    moved = ("s-x", 3, 10, "inbox", "fuel b", "")
    assert loom._render_miss(_prior(facts, key), moved, facts, stat) == "key.fuel"
    assert loom._render_miss(_prior(facts, key, age=loom.RENDER_MAX_AGE + 1), key, facts, stat) == "age"
    port = tmp_path / "rooms" / "s-x" / "port" / "in" / "jack.json"
    port.parent.mkdir(parents=True)
    port.write_text("a")
    kept = _prior(facts, key, {str(port): ("was",)})
    assert loom._render_miss(kept, key, facts, stat) == "read.room.port/in"
    assert loom._render_miss(_prior(facts, key, {str(port): stat(str(port))}), key, facts, stat) is None


def test_each_render_adds_its_reason_to_the_gauge(monkeypatch):
    monkeypatch.setattr(loom, "_RENDERS", {})
    facts = object()
    key = ("s-gauge", 1, 1, "inbox", "", "")
    before = tally.snapshot()
    assert loom._rendered(facts, key, lambda: "one") == "one"
    assert loom._rendered(facts, key, lambda: "two") == "one"
    assert loom._rendered(facts, ("s-gauge", 1, 2, "inbox", "", ""), lambda: "three") == "three"
    after = tally.snapshot()

    def moved(name):
        return after.get(name, (0, 0.0))[0] - before.get(name, (0, 0.0))[0]

    assert (moved("render.first"), moved("render.kept"), moved("render.key.revision")) == (1, 1, 1)


def test_an_ask_flavour_on_the_tick_view_goes_through_its_projection_cache():
    """SharedFacts caches projections like a LedgerView; keyed on LedgerView
    alone, every render walked every letter once per open ask."""
    from datetime import datetime, timezone
    from brr.loom.runtime.pull import MOVES, flavour

    class Projecting(list):
        def __init__(self):
            super().__init__()
            self.asked = []

        def project(self, name, inputs, build, kinds=None):
            self.asked.append((name, kinds))
            return "a letter of theirs"

    facts = Projecting()
    ask = Wish(id="w-ask", sender="resident", thread="inbox", born="2026-12-21T10:00:00+00:00", line="an ask")
    since = {"w-ask": datetime(2026, 12, 21, 11, tzinfo=timezone.utc)}
    assert flavour(facts, ask, {}, None, raised=since) == ("moved", "a letter of theirs")
    assert facts.asked == [("ask-move", MOVES)]


# --- thread_axes: one pass over the owner table, the fold's ends and edges ---

from brr.daemon2.facts import Fact
from brr.loom.runtime import owners
from brr.loom.runtime.owners import Ownership, thread_axes
from brr.loom.runtime.project import Fold

_DONE_READS = []


class _CountedOwnership(Ownership):
    """An owner row that counts each ``done`` read."""

    @property
    def done(self):
        _DONE_READS.append(self.letter.id)
        return self.owner is None


class _NoRewalk(list):
    def __iter__(self):
        raise AssertionError("thread_axes walked every accepted row again")


def _letter(ident, thread):
    return Fact(kind="letter", by="person:test", id=ident, data={"to": f"thread:{thread}", "body": "x"})


def _axes_fold(letters):
    state = Fold()
    state.accepted = _NoRewalk(letters)
    return state


def test_thread_axes_reads_each_owner_once_however_many_threads(monkeypatch):
    # The live table holds every letter ever owned (20,675 on 2026-12-21) and
    # main every thread (486); reading the table per thread cost ~0.5 s a render.
    letters = [_letter(f"l-{i}", f"t{i % 40}") for i in range(200)]
    table = {f.id: _CountedOwnership(f, "body" if i < 3 else None, "test", thread=f"t{i % 40}")
             for i, f in enumerate(letters)}
    main = {f"t{i}": {"status": "open"} for i in range(40)}
    state = _axes_fold(letters)
    monkeypatch.setattr(owners, "fold", lambda facts: state)
    _DONE_READS.clear()

    rows = thread_axes([], main, table)

    assert len(_DONE_READS) <= len(table)
    assert rows["t0"]["letters"] == ("l-0",) and rows["t0"]["owed-by"] == "body:t0"
    assert rows["t3"]["letters"] == () and rows["t3"]["owed-by"] == "nobody"


def test_thread_axes_takes_ends_and_successors_from_the_fold(monkeypatch):
    old, new = _letter("l-old", "t7"), _letter("l-new", "t9")
    table = {"l-old": Ownership(old, None, "answered", thread="t7"),
             "l-new": Ownership(new, "body", "owed", thread="t9")}
    state = _axes_fold([old, new])
    # l-old was disposed into l-new: the debt is still t7's too.
    state.origin_parents["l-new"].append((0, "l-old"))
    state.ends["t5"] = Fact(kind="attempt.ended", by="loom:test", id="end-t5",
                            data={"thread": "t5", "strand": "s-x", "gen": 1, "cause": "failed"})
    main = {t: {"status": "open"} for t in ("t5", "t7", "t9")}
    monkeypatch.setattr(owners, "fold", lambda facts: state)

    rows = thread_axes([], main, table)

    assert rows["t7"]["letters"] == ("l-new",)
    assert rows["t9"]["letters"] == ("l-new",)
    assert rows["t5"]["cause"] == "failed"
