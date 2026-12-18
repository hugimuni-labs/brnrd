"""Renewal state stays small; authority transitions and old links stay visible."""
import json

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts, read_file
from brr.loom.runtime.ledger_spool import Writer
from brr.loom.runtime.renewals import NAME, compact, snapshots


def renewal(n, gen=1):
    return Fact(kind="router.renewed", by="loom:aaaa", id=f"renew:{gen}:{n}",
                data={"install": "aaaa", "gen": gen, "until": 100 + n})


def test_renewals_overwrite_state_and_never_grow_the_log(tmp_path):
    home = Home(tmp_path, install="aaaa")
    acquired = append(home, Fact(kind="router", by="loom:aaaa", id="router:1",
                                 data={"install": "aaaa", "gen": 1, "until": 100}))
    path = home.facts_dir() / "loom.jsonl"
    before = path.read_bytes()
    writer = Writer(home).start()
    try:
        for n in range(50):
            last = append(home, renewal(n))
        # A stale request whose receipt expired cannot roll state back.
        from brr.loom.runtime.ledger_spool import _root
        for receipt in (_root(home) / "receipts").glob("*.json"):
            receipt.unlink()
        assert append(home, renewal(0)) == last
    finally:
        writer.close()
    assert writer.error is None
    assert path.read_bytes() == before
    assert read_facts(home) == [acquired]
    assert snapshots(home) == [last]
    assert (home.facts_dir() / NAME).stat().st_size < 1024
    from brr.loom.runtime.board import machines_of
    assert machines_of(home, read_facts(home))[0]["seen"] == last.at[:19] + "Z"


def test_compaction_preserves_history_and_is_restart_safe(tmp_path):
    home = Home(tmp_path, install="aaaa")
    kinds = ["router", "lease.handed", "lease.fenced", "released", "letter", "note"]
    kept = [Fact(kind=kind, by="loom:aaaa", id=kind,
                 data={"install": "aaaa", "gen": 1}) for kind in kinds]
    old = [renewal(n) for n in range(20)]
    path = home.facts_dir() / "loom.jsonl"
    raw = b"".join((json.dumps(f.row()) + "\n").encode() for f in [kept[0], *old, *kept[1:]])
    path.write_bytes(raw)
    compact(home)
    assert read_file(path) == kept
    assert snapshots(home) == [old[-1]]
    archives = list((home.root / "ledger" / "archive" / "aaaa").glob("*.jsonl"))
    assert len(archives) == 1
    assert read_file(archives[0]) == old
    compact(home)
    assert list((home.root / "ledger" / "archive" / "aaaa").glob("*.jsonl")) == archives
    assert read_file(path) == kept
    # The archival copy plus the hot file reconstruct every original row.
    assert {f.id for f in [*read_file(path), *read_file(archives[0])]} == {
        f.id for f in [*kept, *old]}


def test_compaction_retries_when_a_legacy_writer_appends_during_preparation(tmp_path, monkeypatch):
    from brr.loom.runtime import renewals
    home = Home(tmp_path, install="aaaa")
    path = home.facts_dir() / "loom.jsonl"
    original = renewal(1)
    path.write_text(json.dumps(original.row()) + "\n")
    real, raced = renewals.atomic_write, []
    letter = Fact(kind="letter", by="loom:aaaa", id="late", data={"body": "retain"})

    def concurrent(path_arg, *args, **kwargs):
        result = real(path_arg, *args, **kwargs)
        if path_arg.suffix == ".compact" and not raced:
            raced.append(True)
            append(home, letter)
        return result

    monkeypatch.setattr(renewals, "atomic_write", concurrent)
    compact(home)
    assert raced
    assert [f.id for f in read_facts(home)] == [letter.id]
    assert snapshots(home) == [original]


def test_archive_failure_never_removes_live_history(tmp_path, monkeypatch):
    import pytest
    from brr.loom.runtime import renewals
    home = Home(tmp_path, install="aaaa")
    path = home.facts_dir() / "loom.jsonl"
    before = json.dumps(renewal(1).row()) + "\n"
    path.write_text(before)

    def failed(*args, **kwargs):
        raise OSError("archive unavailable")

    monkeypatch.setattr(renewals, "atomic_write", failed)
    with pytest.raises(OSError, match="archive unavailable"):
        compact(home)
    assert path.read_text() == before


def test_restart_clock_is_later_than_replaced_renewal_state(tmp_path):
    home = Home(tmp_path, install="aaaa")
    future = renewal(1)
    from dataclasses import replace
    future = append(home, replace(future, hlc=(9999999999999, 8, "aaaa")))
    from brr.loom.runtime import ledger
    ledger._writer_indexes.clear()
    stored = append(home, Fact(kind="note", by="loom:aaaa", id="later"))
    assert stored.hlc > future.hlc


def test_compaction_retains_partial_legacy_renewals(tmp_path):
    home = Home(tmp_path, install="aaaa")
    partial = Fact(kind="router.renewed", by="loom:aaaa", id="legacy", data={"gen": 1})
    path = home.facts_dir() / "loom.jsonl"
    path.write_text("".join(json.dumps(f.row()) + "\n" for f in [partial, renewal(1)]))
    compact(home)
    assert read_facts(home) == [partial]
    assert [f.id for f in snapshots(home)] == [renewal(1).id]
