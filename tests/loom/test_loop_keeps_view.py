"""The loop's reads stay on the incremental ledger view (loom-cpu).

Two ways a read fell off the view and replayed the whole ledger each time,
measured against a 155k-fact home:

- ``_prepare`` carried the facts it wrote as ``[*facts, *new]``; every read
  after that (attachments, reply context, owners, handover) folded the list
  from scratch: about 6 s per body start, against 0.13 s on the view.
- ``wishes(view)`` unioned and walked the whole ledger on each call (2.5 s)
  where ``told(view)`` keeps the same result until one of its kinds grows.

A burst of body starts then outran the router lease, and the inbox poll that
tells the cloud the machine is alive waited behind the tick.
"""

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import loom
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import LedgerView, append, inject_letter, read_facts
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.wishes import told, wishes

from _step import write_thread

STRAND = "s-aaaa-keepview"


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "inbox", "Brnrd", "quit-now")
    home = Home(root, install="aaaa")
    append(home, Fact(kind="lease", by="loom:aaaa", id="lease:inbox:1", data={
        "thread": "inbox", "strand": STRAND, "gen": 1}))
    return home


def test_a_body_start_reads_the_view_and_the_facts_it_wrote(home, monkeypatch):
    view = LedgerView(read_facts(home))
    before = set(view.by_id)

    seen = []
    real = loom.letter_attachments

    def spy(root, facts):
        seen.append(facts)
        return real(root, facts)

    monkeypatch.setattr(loom, "letter_attachments", spy)
    loom._prepare(home, STRAND, "inbox", 1, [], sender_threads(view), view, "hand")

    assert seen and all(facts is view for facts in seen)
    # What the start wrote before its reads (the room's seeding) is on the view,
    # exactly as on disk: the reads see it, and no copy disagrees with the ledger.
    written = {f.id: f for f in read_facts(home) if f.id not in before}
    carried = set(view.by_id) - before
    assert carried and carried <= written.keys()
    assert all(view.by_id[ident] == written[ident] for ident in carried)
    assert not view.duplicates


def _wish(home, ident):
    letter = inject_letter(home.root, to="thread:inbox", body=ident)
    return Fact(kind="wish", by="person:ada", id=ident, data={
        "wish": ident, "says": [[letter, 0, None]], "from": "person", "line": ident, "thread": "inbox"})


def test_wishes_on_the_view_is_the_kept_fold_and_moves_with_its_kinds(home):
    append(home, _wish(home, "w-one"))
    view = LedgerView(read_facts(home))

    kept = wishes(view)
    assert kept is told(view)
    assert kept == wishes(list(view))  # the fresh fold of the same facts
    assert wishes(view) is kept  # nothing of its kinds grew: no walk

    view.append(append(home, Fact(kind="router.renewed", by="loom:aaaa", data={})))
    assert wishes(view) is kept

    append(home, _wish(home, "w-two"))
    view.extend([f for f in read_facts(home) if f.id not in view.by_id])  # the wish and its letter
    grown = wishes(view)
    assert grown is not kept and set(grown) == {"w-one", "w-two"}
    assert grown == wishes(list(view))
