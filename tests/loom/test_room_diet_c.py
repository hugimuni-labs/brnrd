"""Room-diet C: scratch goes when the attempt ends, a finished room goes after a day, the board shows the reap pass's count and size."""

import json
import shutil
import subprocess
import sys

from brr.loom.runtime import reap
from brr.loom.runtime.board import Parts
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import inject_letter, read_facts
from brr.loom.runtime.loom import _end_attempt
from brr.loom.runtime.selfrepo import init_self

from test_reap import _ended


def test_ending_the_attempt_empties_scratch_and_leaves_what_is_open_or_a_checkout(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = home.room("0001-end")
    (room / "tmp" / "sub").mkdir(parents=True)
    (room / "tmp" / "gone.txt").write_text("scratch")
    (room / "tmp" / "sub" / "a.txt").write_text("more")
    (room / "self").mkdir()
    (room / "self" / "keep.txt").write_text("checkout")
    (room / "tmp" / "link").symlink_to(room / "self" / "keep.txt")
    held = room / "tmp" / "open.txt"
    held.write_text("still open")
    # cwd tmp/work holds that directory. The file it has not opened stays.
    # A symlink inside it stays as a node; resolve() would follow it out.
    work = room / "tmp" / "work"
    work.mkdir()
    (work / "input.txt").write_text("unread")
    (work / "out").symlink_to(room / "self" / "keep.txt")
    proc = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time\nf = open(sys.argv[1], 'rb')\n"
         "sys.stdout.write('open\\n'); sys.stdout.flush()\ntime.sleep(120)\n",
         str(held)],
        stdout=subprocess.PIPE, text=True)
    cwd = subprocess.Popen(
        [sys.executable, "-c",
         "import os, sys, time\nos.chdir(sys.argv[1])\n"
         "sys.stdout.write('open\\n'); sys.stdout.flush()\ntime.sleep(120)\n",
         str(work)],
        stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline() == "open\n"
        assert cwd.stdout.readline() == "open\n"
        facts = _end_attempt(home, read_facts(home), "0001-end", "work", 1, 0, [], "done")
    finally:
        proc.kill()
        proc.wait(timeout=5)
        cwd.kill()
        cwd.wait(timeout=5)
    assert any(f.kind == "attempt.ended" for f in facts)
    assert not (room / "tmp" / "gone.txt").exists()
    assert (work / "input.txt").read_text() == "unread"
    assert (work / "out").is_symlink()
    assert not (room / "tmp" / "sub").exists()
    assert not (room / "tmp" / "link").exists()
    assert (room / "tmp").is_dir() and held.read_text() == "still open"
    assert (room / "self" / "keep.txt").read_text() == "checkout"


def test_a_room_with_no_checkout_goes_after_a_day_and_a_keep_reason_still_keeps_it(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    # A checkout keeps the week: two days is inside it, and on main the bare room is inside it too.
    clean = _ended(home, "clean", "0001-clean", 2)
    bare = _ended(home, "bare", "0001-bare", 2)
    shutil.rmtree(bare / "self")
    (bare / "port").mkdir()
    (bare / "tmp").mkdir()
    (bare / "tmp" / "scratch").write_text("left when the checkout was adopted away")
    held = _ended(home, "held", "0001-held", 0)
    shutil.rmtree(held / "self")
    (held / "port").mkdir()
    (held / "tmp").mkdir()
    young = _ended(home, "young", "0001-young", 0)
    # The age is asked first. Eight days is past the week, so these two reach the keep they name.
    loose = _ended(home, "loose", "0001-loose", 8)
    (loose / "note.md").write_text("only here")
    dirty = _ended(home, "dirty", "0001-dirty", 8)
    (dirty / "self" / "work.md").write_text("not committed")
    lines = []
    reap.Reaper(home, lambda _home, line: lines.append(line)).reap()
    assert not bare.exists() and clean.exists() and held.exists() and young.exists()
    assert (loose / "note.md").exists() and (dirty / "self" / "work.md").exists()
    facts = read_facts(home)
    clean_at = next(f.at for f in facts if f.kind == "released" and f.data.get("strand") == "0001-clean")
    held_at = next(f.at for f in facts if f.kind == "released" and f.data.get("strand") == "0001-held")
    assert reap.room_kept(home, facts, "0001-clean", reap._seconds(clean_at) + reap.ROOM_AGE - 1
                          ) == "released less than 7 days ago"
    assert reap.room_kept(home, facts, "0001-held", reap._seconds(held_at) + reap.FINISHED_AGE - 1
                          ) == "released less than 1 day ago"
    assert reap.room_kept(home, read_facts(home), "0001-loose", reap.time.time()).startswith("loose files")
    assert "leftovers" in reap.room_kept(home, read_facts(home), "0001-dirty", reap.time.time())
    assert any(line.startswith("reap: 1 rooms reaped") for line in lines)
    assert not (home.root / "rooms" / "0001-bare").exists()


def test_the_board_shows_the_count_and_size_the_reap_pass_cached(tmp_path, monkeypatch):
    root = tmp_path / "home"
    from _step import write_thread
    write_thread(root, "web", "---\nid: web\nstatus: open\ntense: plan\n---\n# web\n", "quit-now", wait="0")
    home = Home(root)
    for name in ("0001-a", "0001-b"):
        folder = home.room(name) / "tmp"
        folder.mkdir(parents=True)
        (folder / "f").write_text(name * 80)
    assert reap.rooms_cached(home) is None
    reap.Reaper(home, lambda *_: None).reap()
    cached = reap.rooms_cached(home)
    assert cached == {"count": 2, "bytes": reap.size(home.root / "rooms")}
    assert cached["bytes"] > 0
    walks = []
    real = reap.size
    monkeypatch.setattr(reap, "size", lambda path: walks.append(path) or real(path))
    board = Parts(home, lambda: load_config(root))
    try:
        assert board.step()
        assert board.parts["index"]["rooms"] == cached
        poisoned = {"count": cached["count"], "bytes": cached["bytes"] + 1}
        (home.root / reap.ROOMS_MEASURED).write_text(json.dumps(poisoned) + "\n")
        inject_letter(root, to="thread:web", body="again")
        assert board.step()
        assert board.parts["index"]["rooms"] == poisoned
        assert walks == []
    finally:
        board.stop.set()
