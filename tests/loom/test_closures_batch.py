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


def _repo(tmp_path):
    root = tmp_path / "home"
    repo = root / "self"
    repo.mkdir(parents=True)
    _git(repo, "init", "-b", "main")
    return root, repo


def _commit_status(repo, thread, status, message, extra="note", subject_writer=True):
    _write(repo, thread, status, extra)
    _git(repo, "add", "-A")
    body = message + (f"\n\nLoom-Strand: {subject_writer}" if isinstance(subject_writer, str) else "")
    _git(repo, "commit", "-m", body)
    return _git(repo, "rev-parse", "HEAD")


def _clear():
    L._closing.clear()
    L._closing_main.clear()


def test_byte_identical_reclose_after_warmed_cache_updates_commit_reason_writer(tmp_path):
    root, repo = _repo(tmp_path)
    _write(repo, "one", "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed thread one.")
    _clear()
    close1 = _commit_status(repo, "one", "closed", "Close first: first reason", "note", "s-first")
    home = Home(root, install="aaaa")
    warmed = L.closing_commits(home, ["one"])
    assert warmed["one"] == (close1, "first reason", "s-first")
    assert L.closing_commit(home, "one") == warmed["one"]
    # Reopen, then reclose to the exact same README bytes: no lookup in between.
    _commit_status(repo, "one", "open", "Reopen one: wish back", "note", None)
    close2 = _commit_status(repo, "one", "closed", "Close second: second reason", "note", "s-second")
    from brr.loom.runtime.lifecycle import main_tree
    tip, _blobs = main_tree(repo)
    assert L._closing_commit(home, "threads/one/README.md", tip) == (close2, "second reason", "s-second")
    second = L.closing_commits(home, ["one"])
    assert second["one"] == (close2, "second reason", "s-second")
    assert L.closing_commit(home, "one") == second["one"]
    assert L.closing_commits(home, ["one"]) == second


def test_status_change_then_revert_invalidates_even_identical_blob(tmp_path):
    root, repo = _repo(tmp_path)
    _write(repo, "one", "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed thread one.")
    _clear()
    first = _commit_status(repo, "one", "closed", "Close: first pass", "note", "s-one")
    home = Home(root, install="aaaa")
    assert L.closing_commits(home, ["one"])["one"] == (first, "first pass", "s-one")
    _commit_status(repo, "one", "open", "Reopen: back in hand", "note", None)
    reverted = _commit_status(repo, "one", "closed", "Revert status: second pass", "note", "s-two")
    # Final README is byte-identical to the warm-cached closed tree.
    got = L.closing_commits(home, ["one"])
    assert got["one"] == (reverted, "second pass", "s-two")
    got2 = L.closing_commits(home, ["one"])
    assert got2 == got


def test_unrelated_updates_keep_warmed_answers_and_batching(tmp_path, monkeypatch):
    root, repo = _repo(tmp_path)
    _write(repo, "one", "open")
    _write(repo, "two", "open")
    _write(repo, "three", "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed threads.")
    _clear()
    close1 = _commit_status(repo, "one", "closed", "Close one: done one", "note", "s-one")
    close2 = _commit_status(repo, "two", "closed", "Close two: done two", "note", "s-two")
    home = Home(root, install="aaaa")
    warm = L.closing_commits(home, ["one", "two"])
    assert warm == {"one": (close1, "done one", "s-one"), "two": (close2, "done two", "s-two")}
    # Body-only edit to two (status untouched), plus closing an unrelated thread.
    _write(repo, "two", "closed", "note changed body")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Edit two body only.")
    close3 = _commit_status(repo, "three", "closed", "Close three: done three", "note", "s-three")
    calls = {"per": [], "batch": []}
    real_per = L._closing_commit
    real_batch = L._closing_commits

    def per(home_, path, revision="main"):
        calls["per"].append(path)
        return real_per(home_, path, revision)

    def batch(home_, paths, revision="main"):
        calls["batch"].append(sorted(paths))
        return real_batch(home_, paths, revision)

    monkeypatch.setattr(L, "_closing_commit", per)
    monkeypatch.setattr(L, "_closing_commits", batch)
    got = L.closing_commits(home, ["one", "two", "three"])
    assert got["one"] == (close1, "done one", "s-one")
    assert got["two"] == (close2, "done two", "s-two")
    assert got["three"] == (close3, "done three", "s-three")
    assert calls["per"] == []
    assert calls["batch"] == [["threads/three/README.md"]]


def test_history_replacement_drops_cache_and_lookup_pins_to_tree_revision(tmp_path):
    root, repo = _repo(tmp_path)
    _write(repo, "one", "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed thread one.")
    _clear()
    first = _commit_status(repo, "one", "closed", "Close old: old reason", "note", "s-old")
    from brr.loom.runtime.lifecycle import main_tree
    old_tree = main_tree(repo)
    home = Home(root, install="aaaa")
    assert L.closing_commits(home, ["one"])["one"] == (first, "old reason", "s-old")
    second = _commit_status(repo, "one", "open", "Reopen: more work", "note", None)
    second = _commit_status(repo, "one", "closed", "Close new: new reason", "note", "s-new")
    # A tree tuple pins the lookup to its revision: the older tree still answers
    # with the commit that closed it at that revision, not main's newer one.
    assert L.closing_commits(home, ["one"], tree=old_tree)["one"] == (first, "old reason", "s-old")
    assert L.closing_commits(home, ["one"])["one"] == (second, "new reason", "s-new")
    # Rewriting main (history replacement) cannot reuse the cached revision.
    _git(repo, "checkout", "--orphan", "rewritten")
    _git(repo, "rm", "-rf", "--cached", ".")
    _write(repo, "one", "closed", "fresh body")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Rewrite: rewritten reason\n\nLoom-Strand: s-rewrite")
    rewritten = _git(repo, "rev-parse", "HEAD")
    _git(repo, "branch", "-M", "rewritten", "main")
    got = L.closing_commits(home, ["one"])
    assert got["one"] == (rewritten, "rewritten reason", "s-rewrite")


def test_a_walk_over_every_readme_answers_as_a_log_per_thread_does(tmp_path, monkeypatch):
    """A long list is not named path by path; a moved README and a merge keep their answers."""
    root, repo = _repo(tmp_path)
    names = [f"t{n:02d}" for n in range(12)]
    for name in names:
        _write(repo, name, "open")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Seed: opened")
    for name in names[:9]:
        _commit_status(repo, name, "settled", f"Close {name}: done {name}", subject_writer=f"s-{name}")
    (repo / "threads/t00").rename(repo / "threads/moved")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Move: renamed")
    _git(repo, "checkout", "-qb", "side", "HEAD~3")
    _commit_status(repo, "t10", "retired", "Retire: on the side", subject_writer="s-side")
    _git(repo, "checkout", "-q", "main")
    _commit_status(repo, "t11", "settled", "Close t11: on main", subject_writer="s-main")
    _git(repo, "merge", "--no-ff", "-qm", "merge", "side")
    home, asked, real = Home(root, install="aaaa"), [*names[1:], "moved"], L.git

    def closing(clear=(L._closing, L._closing_main)):
        for cache in clear:
            cache.clear()

    closing()
    per = {name: L.closing_commit(home, name) for name in asked}
    closing()
    calls = []
    monkeypatch.setattr(L, "git", lambda repo, *args, **kw: calls.append(args) or real(repo, *args, **kw))
    assert L.closing_commits(home, asked) == per
    assert per["moved"][1] == "renamed" and per["t10"][1:] == ("on the side", "s-side")
    walks = [args for args in calls if args[0] == "log"]
    assert len(walks) == 1 and walks[0][walks[0].index("--") + 1:] == (":(glob)threads/*/README.md",)
