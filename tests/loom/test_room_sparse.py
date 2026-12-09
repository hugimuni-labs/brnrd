"""A room checks out no media but its own thread's, and no landing from it loses one.

The self's objects were already borrowed (``clone --shared``); what every
room paid was the checkout, 78 MB on 2026-12-08, 64 MB of it other threads'
screenshots. The room is now a sparse checkout (``selfrepo.sparse_patterns``).
"""

import os
import subprocess
from pathlib import Path

import pytest

from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.loom import _prepare
from brr.loom.runtime.merge import SendError, send_to_self
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.selfrepo import _commit, git

from _step import write_thread

STRAND = "s-aaaa-sparse"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "quit-now")
    self_dir = root / "self"
    for rel in ("threads/brnrd/shots/own.png", "threads/other/shots/a.png",
                "threads/other/clip.mp4", "memory/pic.jpg"):
        (self_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (self_dir / rel).write_bytes(PNG)
    (self_dir / "threads/other/README.md").write_text("# other\n")
    git(self_dir, "add", "-A")
    _commit(self_dir, "Pictures.\n\nLoom-Label: taint=0; audience=self\n")
    return root


def prepare(root: Path) -> Path:
    facts = read_facts(Home(root))
    return _prepare(Home(root), STRAND, "brnrd", 1, [], sender_threads(facts), facts, "hand") / "self"


def skipped(clone: Path) -> set[str]:
    rows = git(clone, "ls-files", "-t").stdout.splitlines()
    return {row[2:] for row in rows if row.startswith("S ")}


def test_a_new_room_checks_out_only_its_own_threads_media(home):
    clone = prepare(home)

    assert (clone / "threads/brnrd/shots/own.png").read_bytes() == PNG
    assert (clone / "threads/other/README.md").is_file()
    for rel in ("threads/other/shots/a.png", "threads/other/clip.mp4", "memory/pic.jpg"):
        assert not (clone / rel).exists(), rel
    assert skipped(clone) == {"threads/other/shots/a.png", "threads/other/clip.mp4", "memory/pic.jpg"}
    assert git(clone, "status", "--porcelain").stdout == ""


def test_reopening_a_sparse_room_repairs_nothing(home):
    prepare(home)
    clone = prepare(home)

    assert not (clone / "threads/other/shots/a.png").exists()
    assert [f for f in read_facts(Home(home)) if f.kind == "room.repaired"] == []


def test_a_landing_from_a_sparse_room_deletes_no_media_on_main(home):
    clone = prepare(home)
    (clone / "threads/brnrd/shots/new.png").write_bytes(PNG)
    (clone / "threads/brnrd/notes.md").write_text("work\n")
    add = git(clone, "add", "-A", check=False)
    assert add.returncode == 0, add.stderr
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "work")

    outcome = send_to_self(clone)

    assert outcome.status == "merged", outcome
    main = set(git(home / "self", "ls-tree", "-r", "--name-only", "main").stdout.split())
    assert {"threads/brnrd/shots/own.png", "threads/brnrd/shots/new.png", "threads/other/shots/a.png",
            "threads/other/clip.mp4", "memory/pic.jpg", "threads/brnrd/notes.md"} <= main


@pytest.mark.parametrize("rel", ["memory/new.png", "threads/another/c.png", "threads/other/shots/b.jpg"])
def test_new_media_outside_the_thread_lands_through_a_plain_add(home, rel):
    # The inbox writes images outside its own thread; a body opening a thread
    # folder does too. The add the loom and every habit run is a plain one.
    clone = prepare(home)
    (clone / rel).parent.mkdir(parents=True, exist_ok=True)
    (clone / rel).write_bytes(PNG)
    add = git(clone, "add", "-A", check=False)
    assert add.returncode == 0, add.stderr
    git(clone, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "media")
    assert git(clone, "status", "--porcelain").stdout == ""

    outcome = send_to_self(clone)

    assert outcome.status == "merged", outcome
    main = set(git(home / "self", "ls-tree", "-r", "--name-only", "main").stdout.split())
    assert {rel, "threads/other/shots/a.png", "memory/pic.jpg"} <= main


def test_the_recipe_send_self_prints_lands_an_overwritten_left_out_file(home):
    # Rewriting a screenshot the room left out: a plain add skips it and
    # commit -am refuses it, so the line send-self prints adds --sparse.
    clone = prepare(home)
    (clone / "memory/pic.jpg").write_bytes(PNG + b"v2")
    with pytest.raises(SendError) as refused:
        send_to_self(clone)
    [recipe] = [line.strip() for line in str(refused.value).splitlines() if "commit" in line and "git -C" in line]
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    ran = subprocess.run(recipe.replace("<what changed>", "v2"), shell=True, env=env,
                         capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr

    assert send_to_self(clone).status == "merged"
    landed = subprocess.run(["git", "show", "main:memory/pic.jpg"], cwd=home / "self", capture_output=True)
    assert landed.stdout == PNG + b"v2"
