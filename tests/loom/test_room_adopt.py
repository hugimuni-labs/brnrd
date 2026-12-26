"""A successor takes its parent's room instead of cloning a fresh one.

On 2026-12-08 every lease minted a strand and every strand a room: 61 rooms in
a day for 25 threads, each a full checkout of the self and of its repos. The
heir of a thread's last body now moves that body's clones into its own room.
"""

import subprocess
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _prepare
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.selfrepo import git

from _step import write_thread

PARENT, STRAND = "s-aaaa-parent", "s-aaaa-heir"


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "quit-now")
    return root


def start(root: Path, strand: str, gen: int, parent: str | None = None) -> Path:
    loom = Home(root, install="aaaa")
    data = {"thread": "brnrd", "strand": strand, "gen": gen, **({"parent": parent} if parent else {})}
    append(loom, Fact(kind="lease", by="loom:aaaa", id=f"lease:brnrd:{gen}", data=data))
    facts = read_facts(loom)
    return _prepare(loom, strand, "brnrd", gen, [], sender_threads(facts), facts, "hand")


def parent_room(root: Path) -> Path:
    room = start(root, PARENT, 1)
    clone = room / "self"
    (clone / "memory").mkdir(exist_ok=True)
    (clone / "memory/landed-not.md").write_text("unlanded\n")
    git(clone, "add", "memory")
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "parent work")
    (clone / "memory/dirty.md").write_text("never committed\n")
    git(room, "init", "-q", "proj")  # a repo clone beside the self
    (room / "tmp").mkdir(exist_ok=True)
    (room / "tmp/scratch.txt").write_text("parent scratch\n")
    return room


def test_the_heir_takes_its_parents_clones_with_their_work(home):
    old = parent_room(home)
    work = git(old / "self", "rev-parse", "HEAD").stdout.strip()
    inode = (old / "self" / ".git").stat().st_ino

    new = start(home, STRAND, 2, PARENT)

    clone = new / "self"
    assert (clone / ".git").stat().st_ino == inode  # moved, not cloned
    assert git(clone, "branch", "--show-current").stdout.strip() == f"strand/{STRAND}"
    assert git(clone, "rev-parse", "HEAD").stdout.strip() == work
    assert (clone / "memory/dirty.md").read_text() == "never committed\n"
    assert (new / "proj" / ".git").is_dir()
    assert not (old / "self").exists() and not (old / "proj").exists()
    assert (old / "port").is_dir() and (old / "tmp/scratch.txt").is_file()  # scratch stays behind
    assert not (new / "tmp/scratch.txt").exists()
    [seeded] = [f for f in read_facts(Home(home)) if f.kind == "room.seeded"]
    assert seeded.data["source"] == "adopted" and seeded.data["sha"] == work


def test_a_parent_with_a_linked_worktree_keeps_its_room(home):
    old = parent_room(home)
    git(old / "self", "worktree", "add", "-q", str(old / "tmp" / "wt"), "-b", "side")
    work = git(old / "self", "rev-parse", "HEAD").stdout.strip()

    new = start(home, STRAND, 2, PARENT)

    assert (old / "self" / "memory/dirty.md").is_file()
    assert git(old / "self", "branch", "--show-current").stdout.strip() == f"strand/{PARENT}"
    assert (new / "self" / ".git").stat().st_ino != (old / "self" / ".git").stat().st_ino
    assert git(new / "self", "rev-parse", "HEAD").stdout.strip() == work  # seeded as before
    assert not (new / "self" / "memory/dirty.md").exists()


def test_a_live_process_in_the_parent_room_keeps_it(home):
    # A body that outlived its loom holds no flock the new loom can see; the
    # proof is the reaper's own probe (reap.busy): a process whose cwd is in
    # the room keeps it there, and the heir clones fresh.
    old = parent_room(home)
    work = git(old / "self", "rev-parse", "HEAD").stdout.strip()
    orphan = subprocess.Popen(["sleep", "120"], cwd=old / "proj")
    try:
        new = start(home, STRAND, 2, PARENT)
    finally:
        orphan.kill()
        orphan.wait()

    assert (old / "self" / "memory/dirty.md").is_file()
    assert (old / "proj" / ".git").is_dir()
    assert (new / "self" / ".git").stat().st_ino != (old / "self" / ".git").stat().st_ino
    assert git(new / "self", "rev-parse", "HEAD").stdout.strip() == work  # seeded as before
    [seeded] = [f for f in read_facts(Home(home)) if f.kind == "room.seeded"]
    assert seeded.data["source"] != "adopted"


def test_a_bounced_parent_keeps_its_room(home):
    # A bounce names the room's path for another thread to land from; the room
    # stays at that path.
    old = parent_room(home)
    append(Home(home, install="aaaa"), Fact(kind="attempt.ended", by="loom:aaaa", id=f"attempt.ended:{PARENT}:1", data={
        "thread": "brnrd", "strand": PARENT, "gen": 1, "ids": ["p-x/1"], "cause": "failed", "code": -9,
        "dispositions": [{"id": "p-x/1", "outcome": "done", "reason": "bounced",
                          "successor": {"id": "loom/bounce-1"}}]}))

    new = start(home, STRAND, 2, PARENT)

    assert (old / "self" / "memory/dirty.md").is_file()
    assert (new / "self" / ".git").stat().st_ino != (old / "self" / ".git").stat().st_ino


def test_a_probe_that_times_out_keeps_the_parent_room(home, monkeypatch):
    # A hung lsof on the start path holds the tick; the probe is bounded, and
    # a timeout reads as "maybe busy": the heir clones fresh.
    from brr.loom.runtime import reap
    from brr.loom.runtime.selfrepo import ADOPT_PROBE
    old = parent_room(home)
    asked = []

    def hung(rooms, timeout=300, *, own_lock_fd=None):
        asked.append(timeout)
        raise subprocess.TimeoutExpired(["lsof"], timeout)

    monkeypatch.setattr(reap, "busy", hung)
    new = start(home, STRAND, 2, PARENT)

    assert asked == [ADOPT_PROBE] and ADOPT_PROBE <= 5
    assert (old / "self" / "memory/dirty.md").is_file()
    assert (old / "proj" / ".git").is_dir()
    assert (new / "self" / ".git").stat().st_ino != (old / "self" / ".git").stat().st_ino
    [seeded] = [f for f in read_facts(Home(home)) if f.kind == "room.seeded"]
    assert seeded.data["source"] != "adopted"
