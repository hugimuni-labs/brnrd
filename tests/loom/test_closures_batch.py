"""Batched closing-commit lookup matches the per-thread walk."""
import subprocess

from brr.loom.runtime.home import Home
from brr.loom.runtime import lifecycle as L


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false",
                           "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _write(repo, thread, status, extra=""):
    path = repo / "threads" / thread / "README.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nid: {thread}\nstatus: {status}\n---\n# {thread}\n{extra}\n")


def test_closing_commits_matches_per_thread_for_reopen_reclose_and_writer(tmp_path):
    root = tmp_path / "home"
    repo = root / "self"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    _write(repo, "one", "open")
    _write(repo, "two", "open")
    _write(repo, "stays", "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed threads.")
    # Close one (with a writing strand trailer) and two together, then a body edit.
    _write(repo, "one", "closed", "notes")
    _write(repo, "two", "closed")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Close threads: settled\n\nLoom-Strand: s-close")
    _write(repo, "one", "open", "notes")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Reopen thread one: wish back")
    _write(repo, "one", "closed", "notes")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Reclose thread one: done\n\nLoom-Strand: s-reclose")
    # A later body-only edit must not become the closing commit for one.
    _write(repo, "one", "closed", "notes changed")
    _write(repo, "stays", "open", "edited body")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Edit bodies only.")
    home = Home(root, install="aaaa")
    threads = ["one", "two", "stays", "missing"]
    L._closing.clear()
    per = {t: L.closing_commit(home, t) for t in threads}
    L._closing.clear()
    batch = L.closing_commits(home, threads)
    assert batch == per
    assert per["one"][1] == "done"
    assert per["one"][2] == "s-reclose"
    assert per["two"][1] == "settled"
    assert per["two"][2] == "s-close"
    assert per["stays"][1] == "Seed threads."
    assert per["missing"] == ("", "", "")
    # Warm cache answers identically without another history walk.
    assert L.closing_commits(home, threads) == batch
