"""Compaction: the oldest dated entries of a section move whole to an archive; one line, whose count grows, stays."""
from pathlib import Path

import pytest

from brr.loom.runtime import compact
from brr.loom.runtime.selfrepo import core_bytes
from _step import write_thread

ROOT = Path(__file__).resolve().parents[2]
assert Path(compact.__file__).resolve().is_relative_to(ROOT)


def _para(day: int, size: int = 200) -> str:
    return f"2026-12-{day:02d} 10:00Z (gen {day}). **Entry {day}.** " + "n" * size + "\n\n"


def _row(day: int, size: int = 120, hour: str = "10:00") -> str:
    return f"- 2026-12-{day:02d} {hour}Z: row {day} " + "r" * size + "\n"


def _notes(days, after: str = "## Later\n\nstays\n") -> str:
    """A README whose ## Now is written newest first, in paragraphs, like the inbox's."""
    body = "".join(_para(d) for d in sorted(days, reverse=True))
    return f"# t\n\nThe spec.\n\n## Now\n\n{body}{after}"


def _plan(rows: str) -> str:
    """A README whose ## Plan is written oldest first, in items, like a worker's."""
    return f"# t\n\nThe spec.\n\n## Decisions\n\n- one\n\n## Plan\n\n- Rows before this are in log.md.\n{rows}"


def _run(tmp_path: Path, text: str, title: str, say: str = "", **how) -> compact.Result:
    path = tmp_path / "README.md"
    path.write_text(text)
    chosen = compact.plan(compact.read(text, title), **how)
    result = compact.apply(text, title, path, chosen, say)
    path.write_text(result.readme)
    (tmp_path / result.archive_name).write_text(result.archive)
    return result


def test_newest_first_notes_move_their_oldest_whole_and_keep_one_line_at_the_bottom(tmp_path):
    text = _notes(range(1, 9))
    result = _run(tmp_path, text, "Now", say="Steps 1 to 3 landed.", keep=3)
    assert (result.moved, result.total) == (5, 8)
    now = compact.read(result.readme, "Now")
    assert [b.date[:10] for b in now.entries] == ["2026-12-08", "2026-12-07", "2026-12-06"]
    assert now.blocks[-1].line and now.blocks[-1].lines[0] == (
        "Compacted: oldest 5 entries, 1 KB, whole in [now-archive.md](now-archive.md). Steps 1 to 3 landed.\n")
    assert result.readme.endswith("\n\n## Later\n\nstays\n")
    archive = (tmp_path / "now-archive.md").read_text()
    # Bytes unchanged, in the section's own order: newest of the moved first.
    assert "".join(_para(d) for d in (5, 4, 3, 2, 1)) in archive
    assert archive.startswith("# Now: entries moved out of README.md\n")
    # Nothing lost: what left the README is in the archive.
    for day in range(1, 6):
        assert _para(day) not in result.readme and _para(day) in archive


def test_a_second_compaction_covers_the_first_and_its_count_grows(tmp_path):
    first = _run(tmp_path, _notes(range(1, 9)), "Now", keep=6)
    grown = first.readme.replace("## Now\n\n", "## Now\n\n" + _para(10) + _para(9), 1)
    second = _run(tmp_path, grown, "Now", keep=5)
    lines = [b for b in compact.read(second.readme, "Now").blocks if b.line]
    assert len(lines) == 1 and lines[0].lines[0].startswith("Compacted: oldest 5 entries, ")
    assert second.archive_name == "now-archive.md"
    archive = (tmp_path / "now-archive.md").read_text()
    # The newer block goes above the older one; the first line is covered by the second and
    # leaves the README without entering the archive, which holds only entries.
    assert archive.index(_para(5)) < archive.index(_para(2))
    assert "Compacted:" not in archive
    assert [b.date[:10] for b in compact.read(archive.replace("# ", "## ", 1), archive.splitlines()[0][2:]).blocks
            if b.date] == [f"2026-12-{d:02d}" for d in (5, 4, 3, 2, 1)]


def test_oldest_first_rows_keep_their_head_and_undated_blocks_and_take_the_line_at_the_top(tmp_path):
    rows = _row(1) + _row(2) + "- Merged: an undated step that never moves.\n" + _row(3) + _row(4)
    result = _run(tmp_path, _plan(rows), "Plan", keep=1)
    plan = compact.read(result.readme, "Plan")
    assert plan.head == ["\n", "- Rows before this are in log.md.\n"]
    assert [b.lines[0][:30] for b in plan.blocks] == [
        "- Compacted: oldest 3 entries,", "- Merged: an undated step that", _row(4)[:30]]
    archive = (tmp_path / "plan-archive.md").read_text()
    assert archive.endswith(_row(1) + _row(2) + _row(3))
    assert "Merged" not in archive


def test_entries_with_the_same_date_keep_their_order(tmp_path):
    rows = _row(1, hour="09:00") + _row(2) + _row(2).replace("row 2", "row 2b") + _row(3)
    result = _run(tmp_path, _plan(rows), "Plan", keep=2)
    assert (tmp_path / "plan-archive.md").read_text().endswith(_row(1, hour="09:00") + _row(2))
    assert "row 2b" in result.readme


def test_bytes_to_free_take_the_fewest_oldest_entries_and_never_the_newest(tmp_path):
    section = compact.read(_notes(range(1, 6)), "Now")
    size = section.entries[0].size
    assert [section.blocks[i].date[:10] for i in compact.plan(section, free=size + 1).moved] == [
        "2026-12-02", "2026-12-01"]
    everything = compact.plan(section, free=10 ** 6)
    assert len(everything.moved) == 4 and "of the 1000000 bytes asked" in everything.why


def test_one_dated_entry_larger_than_the_room_moves_nothing_and_says_so():
    section = compact.read(_notes([1]).replace("n" * 200, "n" * 50000), "Now")
    chosen = compact.plan(section, free=40000)
    assert chosen.moved == [] and "has 1 dated entry; the newest never moves" in chosen.why
    assert compact.hint(_notes([1]), 40000, "t") == ""


def test_the_archive_is_the_first_free_name_and_links_the_last_taken(tmp_path):
    (tmp_path / "now-archive.md").write_text("old\n")
    (tmp_path / "now-archive-2.md").write_text("older\n")
    result = _run(tmp_path, _notes(range(1, 4)), "Now", keep=1)
    assert result.archive_name == "now-archive-3.md"
    assert "Older entries are in [now-archive-2.md](now-archive-2.md)." in result.archive
    assert (tmp_path / "now-archive.md").read_text() == "old\n"


def test_the_biggest_dated_section_is_the_default_and_the_hint_names_the_command():
    text = _plan(_row(1) + _row(2)) + "\n## Now\n\n" + "".join(_para(d) for d in (9, 8, 7))
    assert compact.biggest(text) == "Now"
    freed = len((_para(7) + _para(8)).encode())
    assert compact.hint(text, 100, "work") == (
        f"compacting ## Now, oldest 2 of 3 entries, frees {freed} bytes: brnrd runtime compact work")


def test_a_dry_run_prints_what_would_move_and_writes_nothing(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "threads" / "work"
    folder.mkdir(parents=True)
    text = _notes(range(1, 6))
    (folder / "README.md").write_text(text)
    monkeypatch.setattr(compact, "_where", lambda args: (folder, "work", 300))
    assert compact.main(["work", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("would move oldest 4 of 5 entries of ## Now (")
    assert "to " + str(folder / "now-archive.md") in out and "cut at wake 300 bytes" in out
    assert (folder / "README.md").read_text() == text and not (folder / "now-archive.md").exists()
    assert compact.main(["work"]) == 0
    assert (folder / "now-archive.md").is_file() and "written, not committed" in capsys.readouterr().out


def test_a_readme_that_shows_whole_is_left_alone(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "threads" / "work"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(_notes(range(1, 6)))
    monkeypatch.setattr(compact, "_where", lambda args: (folder, "work", 0))
    assert compact.main(["work"]) == 0
    assert "shows whole at wake" in capsys.readouterr().out
    assert sorted(p.name for p in folder.iterdir()) == ["README.md"]


def test_a_compaction_line_naming_a_file_elsewhere_is_refused(tmp_path):
    text = _notes(range(1, 4)).replace("## Later", "Compacted: oldest 2 entries, 1 KB, whole in [x](../x.md).\n\n## Later")
    with pytest.raises(ValueError, match="beside the file"):
        _run(tmp_path, text, "Now", keep=1)


def test_the_verb_measures_the_cut_through_the_home_and_a_small_budget_moves_entries(tmp_path, monkeypatch, capsys):
    """Through the real caller: the home, the ledger, idle.readme_cut, nothing patched but the budget."""
    root = tmp_path / "home"
    write_thread(root, "work", _notes(range(1, 30)), "work")
    disk = (root / "self" / "threads" / "work" / "README.md").read_text()
    monkeypatch.delenv("BRNRD_ROOM", raising=False)
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "1000000")
    assert compact.main(["work", "--home", str(root), "--dry-run"]) == 0
    assert "shows whole at wake" in capsys.readouterr().out
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(22000 - core_bytes(root / "self")))
    assert compact.main(["work", "--home", str(root), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("would move oldest ") and "of 29 entries of ## Now" in out and "cut at wake " in out
    folder = root / "self" / "threads" / "work"
    assert not list(folder.glob("*archive*")) and (folder / "README.md").read_text() == disk
    # Outside a room the write would leave the home's self checkout dirty: refused, nothing written.
    assert compact.main(["work", "--home", str(root)]) != 0
    assert "uncommitted change in the home's self checkout" in capsys.readouterr().err
    assert not list(folder.glob("*archive*")) and (folder / "README.md").read_text() == disk
