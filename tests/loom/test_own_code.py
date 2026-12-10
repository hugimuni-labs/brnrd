"""``lib list`` opens with this install's own code and the two routes a change takes (#3075 item 1)."""

from __future__ import annotations

import json
from pathlib import Path

from brr.loom.runtime import own_code
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.library import Entry
from brr.loom.runtime.selfrepo import git

from test_library import _add
from test_project_repos import _home

UPSTREAM = "https://github.com/hugimuni-labs/brnrd"
FORK = Entry(name="brnrd-fork", kind="known", whose="Ada", purpose="her fork",
             source="https://github.com/StrayUnicorn/brnrd.git")
OTHER = Entry(name="widget", kind="known", whose="Ada", purpose="a project",
              source="https://github.com/StrayUnicorn/widget")


def _commit(folder: Path, text: str) -> str:
    (folder / "f.txt").write_text(text)
    git(folder, "add", "f.txt")
    git(folder, "commit", "-q", "-m", text)
    return git(folder, "rev-parse", "HEAD").stdout.strip()


def _install(tmp_path: Path) -> tuple[Path, Path, list[str]]:
    """A launcher root whose launcher-source names a checkout of upstream, three commits deep."""
    src = tmp_path / "src"
    git(None, "init", "-q", "-b", "main", str(src))
    shas = [_commit(src, f"c{i}") for i in range(3)]
    git(src, "remote", "add", "origin", UPSTREAM)
    root = tmp_path / "launcher"
    root.mkdir()
    (root / "launcher-source").write_text(json.dumps({"source": str(src), "prefix": "/x"}))
    return root, src, shas


def test_a_checkout_behind_main_names_its_place_its_gap_and_both_routes(tmp_path: Path) -> None:
    root, src, shas = _install(tmp_path)
    git(src, "update-ref", "refs/remotes/origin/main", shas[2])
    git(src, "reset", "-q", "--hard", shas[0])
    asked = []
    out = own_code.lines([OTHER, FORK], root=root, covers=lambda slug: asked.append(slug) or "")
    assert asked == ["StrayUnicorn/brnrd"]
    assert out[0] == f"own code: {src}, a clone of {UPSTREAM}"
    assert out[1] == f"own code loaded: {shas[0][:8]} on main; main {shas[2][:8]} is 2 commits ahead, not loaded"
    assert "library repo brnrd-fork (https://github.com/StrayUnicorn/brnrd); the brnrd App covers it" in out[2]
    assert out[3].startswith(f"own code change here: commit on a branch in {src}, then `brnrd update` loads it")
    assert "seat `repo: brnrd-fork`" in out[4] and "`brnrd runtime publish brnrd-fork`" in out[4]
    assert "from StrayUnicorn:<branch> to hugimuni-labs/brnrd" in out[4]
    assert len(out) == 5


def test_main_from_the_dev_poll_fetch_head_and_local_commits_are_said(tmp_path: Path) -> None:
    root, src, shas = _install(tmp_path)
    (src / ".git" / "FETCH_HEAD").write_text(f"{shas[1]}\t\tbranch 'main' of {UPSTREAM}\n")
    out = own_code.lines([], root=root, covers=lambda slug: "")
    assert out[1] == (f"own code loaded: {shas[2][:8]} on main; main {shas[1][:8]}, nothing behind; "
                      "1 local commit not on main")


def test_a_fork_the_app_does_not_cover_is_named_with_why_and_gives_no_route(tmp_path: Path) -> None:
    root, src, shas = _install(tmp_path)
    why = "no GitHub App installation on this account covers StrayUnicorn/brnrd"
    out = own_code.lines([FORK], root=root, covers=lambda slug: why)
    assert out[1].endswith("main not fetched yet (the loom's update poll fetches it)")
    assert out[2] == f"own code fork: library repo brnrd-fork (StrayUnicorn/brnrd) is not usable: {why}"
    assert out[-1].startswith(f"own code change upstream: needs a fork of {UPSTREAM} that the brnrd App covers")


def test_a_package_install_says_so(tmp_path: Path) -> None:
    out = own_code.lines([FORK], root=tmp_path, covers=lambda slug: "")
    assert out == ["own code: no source checkout recorded (installed from a package); "
                   f"upstream is {UPSTREAM}"]


def test_lib_list_opens_with_own_code_then_the_library(tmp_path: Path, capsys, monkeypatch) -> None:
    root, src, shas = _install(tmp_path)
    monkeypatch.setenv("BRNRD_ROOT", str(root))
    home = _home(tmp_path)
    assert _add(home, "brnrd-fork", "https://github.com/StrayUnicorn/brnrd", "--kind", "known",
                "--whose", "Ada", "--for", "her fork") == 0
    capsys.readouterr()
    # No relay gate in a test home: the fork is listed, and why it cannot be used is said.
    assert cli(["lib", "list", "--home", str(home)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == f"own code: {src}, a clone of {UPSTREAM}"
    assert printed[2] == ("own code fork: library repo brnrd-fork (StrayUnicorn/brnrd) is not usable: "
                          "not known: this install has no relay gate")
    assert printed[-1].startswith("known brnrd-fork: Ada's https://github.com/StrayUnicorn/brnrd")
