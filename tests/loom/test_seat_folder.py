"""A stranger's first repo is a folder: ``lib add`` makes a path entry, and a seat names it.

Through the real callers: ``lib add`` writes the page, ``send --repo`` opens
the thread, the router's tick starts it. A seat the router would refuse is
refused by ``send`` in the opener's turn, and one that still reaches the
router is told to the thread that opened it, where a body runs.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from brr.loom.runtime import library
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import git

from test_library import _add
from test_places import _body
from test_project_repos import _home, _kill, _log, _room, _seat, _source, _started, _tick


@pytest.fixture(autouse=True)
def _temp_is_a_place(monkeypatch):
    monkeypatch.setattr(library, "EPHEMERAL", ())


def _folder(root: Path, tmp_path: Path, name: str = "site") -> Path:
    """A person's working copy, added the way the inbox body adds it: a path, no source."""
    _bare, work = _source(tmp_path, name)
    assert _add(root, name, str(work), "--kind", "known", "--whose", "Ada", "--for", "her site") == 0
    page = library.parse(name, (root / "self" / "library" / f"{name}.md").read_text())
    assert page.path == str(work.resolve()) and not page.source
    return work


def test_a_seat_names_a_folder_entry_and_the_body_starts_on_a_clone_of_it(tmp_path: Path) -> None:
    root = _home(tmp_path)
    work = _folder(root, tmp_path)
    _seat(root, "job", ["site"])
    home = Home(root)
    try:
        _tick(home, {}, Router(home))
        assert _started(root), _log(root)
        checkout = _room(root) / "site"
        assert git(checkout, "branch", "--show-current").stdout.strip() == "loom/job"
        assert git(checkout, "remote", "get-url", "origin").stdout.strip() == str(work.resolve())
        # The person's own copy is left on its branch.
        assert git(work, "branch", "--show-current").stdout.strip() == "main"
        wake = (_room(root) / "port" / "wake.md").read_text()
        assert f"cut from origin/main; the folder {work.resolve()} is on main\n" in wake
    finally:
        _kill(read_facts(home))


def test_a_folder_on_a_branch_with_edits_is_said_on_the_wake_line(tmp_path: Path) -> None:
    """After a first job the walk's folder sat on the job's branch with edits left: the
    checkout holds the folder's commits only, and the body is told what it lacks."""
    root = _home(tmp_path)
    work = _folder(root, tmp_path)
    git(work, "switch", "-q", "-c", "loom/first")
    (work / "README.md").write_text("edited, not committed\n")
    _seat(root, "job", ["site"])
    home = Home(root)
    try:
        _tick(home, {}, Router(home))
        assert _started(root), _log(root)
        checkout = _room(root) / "site"
        assert (checkout / "README.md").read_text() == "site\n"
        wake = (_room(root) / "port" / "wake.md").read_text()
        assert (f"cut from origin/loom/first; the folder {work.resolve()} is on loom/first "
                "with 1 uncommitted path(s) this checkout does not hold") in wake, wake
    finally:
        _kill(read_facts(home))


def test_send_refuses_a_seat_the_router_would_refuse_in_the_openers_turn(
        tmp_path: Path, monkeypatch, capsys) -> None:
    root = _home(tmp_path)
    work = _folder(root, tmp_path)
    home, room = _body(root, monkeypatch)
    try:
        shutil.rmtree(work / ".git")
        for name, why in (("nosuch", "no library/nosuch.md"), ("site", "not a git repo")):
            assert cli(["send", "--room", str(room), "--to", f"thread:{name}-job", "--wish", "new:Job",
                        "--repo", name, "Job\nDetails"]) == 1
            assert why in capsys.readouterr().err
            tree = git(root / "self", "ls-tree", "-r", "--name-only", "main").stdout
            assert f"threads/{name}-job/" not in tree
    finally:
        _kill(read_facts(home))


def test_a_seat_refused_at_start_is_told_to_the_thread_that_opened_it(
        tmp_path: Path, monkeypatch) -> None:
    root = _home(tmp_path)
    work = _folder(root, tmp_path)
    home, room = _body(root, monkeypatch)
    try:
        assert cli(["send", "--room", str(room), "--to", "thread:job", "--wish", "new:Job",
                    "--repo", "site", "Job\nDetails"]) == 0
        # Between the open and the start, the folder stops being a repo.
        shutil.rmtree(work / ".git")
        _tick(home, {}, Router(home))
        told = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "loom"
                and "thread job" in str(f.data.get("body", ""))]
        assert told, _log(root)
        assert {f.data["to"] for f in told} == {"thread:work"}
        assert "not a git repo" in told[0].data["body"]
    finally:
        _kill(read_facts(home))
