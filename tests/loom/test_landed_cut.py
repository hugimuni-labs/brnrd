"""send-self says so when a README it lands is past what a wake shows of it.

The inbox README grew to 132 KB over fifty landings and its next body woke with
the frontmatter alone; none of the fifty said a word (2026-12-26).
"""

import json
import re

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, nextboot, verbs_merge
from brr.loom.runtime.ledger import append
from brr.loom.runtime.selfrepo import HELD_SHARE, git, init_self, wake_budget
from test_note_reaches import home_with_install, room
from test_wake import commit, write_thread

STRAND = "s-aaaa-work01"
PARTS = {"briefing": 3000, "generated": 1000, "held": 200}
BIG = "- 2026-12-26 02:22Z one more entry in Now\n" * 3000


@pytest.fixture
def seat(tmp_path, monkeypatch):
    monkeypatch.delenv("LOOM_BUDGET_BYTES", raising=False)
    root = tmp_path / "home"
    init_self(root, person="test")
    for name in ("inbox", "work"):
        write_thread(root / "self", name, name.title())
    commit(root / "self", "threads")
    home = home_with_install(root, "aaaa")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": STRAND, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": []}))
    append(home, Fact(kind="wake.sizes", by="loom:aaaa", id=f"wake.sizes:{STRAND}:1", data={
        "thread": "work", "strand": STRAND, "gen": 1, "budget": 24000,
        "total": sum(PARTS.values()), "parts": PARTS}))
    clone = room(home.root, STRAND)
    (clone.parent / "port").mkdir(exist_ok=True)
    return home, clone


def grow(clone, thread, text):
    path = clone / "threads" / thread / "README.md"
    path.write_text(path.read_text() + "\n## Now\n" + text)
    git(clone, "add", "-A")
    git(clone, "commit", "-m", f"grow {thread}")
    return path


def land(home, clone, capfd):
    """The verb as a body runs it: its printed lines, after checking the commit is on main."""
    capfd.readouterr()
    assert verbs_merge.main(["--room", str(clone)]) == 0
    out, err = capfd.readouterr()
    assert not err
    sha, *rest = out.splitlines()
    assert sha == git(home.root / "self", "rev-parse", "main").stdout.strip()
    return rest


def test_a_readme_past_the_budget_lands_and_says_what_the_wake_would(seat, capfd, tmp_path):
    home, clone = seat
    path = grow(clone, "work", BIG)
    (line,) = land(home, clone, capfd)
    around = PARTS["briefing"] + PARTS["generated"] + wake_budget() // HELD_SHARE
    wake, why = nextboot.render(clone.parent, "work", around, clone=clone, scratch=tmp_path / "wake")
    assert not why
    cut, size, budget = re.search(r"\[Cut (\d+) of (\d+) README bytes \((\d+)-byte budget\)", wake).groups()
    assert int(size) == path.stat().st_size
    assert line.startswith(f"threads/work/README.md is {size} bytes and a wake would cut {cut} of them "
                           f"({budget}-byte budget")
    assert "archive file" in line and "link it" in line


def test_a_readme_under_the_budget_lands_and_says_nothing(seat, capfd):
    home, clone = seat
    grow(clone, "work", "- 2026-12-26 a short entry\n")
    assert land(home, clone, capfd) == []


def test_a_landing_that_leaves_a_large_readme_alone_says_nothing(seat, capfd):
    home, clone = seat
    grow(clone, "work", BIG)
    assert len(land(home, clone, capfd)) == 1
    (clone / "threads" / "work" / "notes.md").write_text("# Notes\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-m", "notes")
    assert land(home, clone, capfd) == []


def test_a_thread_that_never_woke_is_measured_too(seat, capfd):
    home, clone = seat
    grow(clone, "inbox", BIG)
    (line,) = land(home, clone, capfd)
    assert line.startswith("threads/inbox/README.md is ")


def test_the_room_is_the_smallest_held_can_leave(seat, capfd):
    """A README the last wake had room for is named when Held at its ceiling would cut it."""
    home, clone = seat
    path = grow(clone, "work", "")
    spare = 0
    for size in range(1000, 40000, 500):
        path.write_text(path.read_text() + "x" * 499 + "\n")
        wake, why = nextboot.render(clone.parent, "work", sum(PARTS.values()), clone=clone)
        assert not why
        if nextboot.shape(wake, "work", path.read_text()).cut:
            spare = size
            break
    assert spare
    text = path.read_text()
    path.write_text(text[:-1000])
    wake, _ = nextboot.render(clone.parent, "work", sum(PARTS.values()), clone=clone)
    assert not nextboot.shape(wake, "work", path.read_text()).cut
    git(clone, "commit", "-am", "fits the last wake")
    assert len(land(home, clone, capfd)) == 1


def test_a_measure_that_fails_leaves_the_landing_a_success(seat, capfd, monkeypatch):
    home, clone = seat
    grow(clone, "work", BIG)

    def broken(*_args, **_kwargs):
        raise OSError("no recipe")

    monkeypatch.setattr("brr.loom.runtime.idle.readme_cut", broken)
    capfd.readouterr()
    assert verbs_merge.main(["--room", str(clone)]) == 0
    out, err = capfd.readouterr()
    assert out.strip() == git(home.root / "self", "rev-parse", "main").stdout.strip()
    assert "landed; its cut at wake was not measured (OSError: no recipe)" in err


def test_another_threads_readme_is_measured_against_that_threads_last_wake(seat, capfd):
    home, clone = seat
    append(home, Fact(kind="wake.sizes", by="loom:aaaa", id="wake.sizes:s-aaaa-inbox:1", data={
        "thread": "inbox", "strand": "s-aaaa-inbox", "gen": 1, "budget": 24000,
        "total": 9000, "parts": {"briefing": 3000, "generated": 1000, "held": 5000}}))
    grow(clone, "inbox", BIG)
    (line,) = land(home, clone, capfd)
    limit = nextboot.recipe_limit(clone, 9000)
    assert line.startswith("threads/inbox/README.md is ") and f"({limit}-byte budget" in line


def woke(home, clone, foldable):
    """The thread's last wake, recorded as the loom does from the room's port/sizes.json."""
    parts = {"briefing": 3000, "generated": 13000, "held": wake_budget() // HELD_SHARE}
    sizes = {"total": sum(parts.values()), "parts": parts, **({"foldable": foldable} if foldable else {})}
    (clone.parent / "port" / "sizes.json").write_text(json.dumps(sizes))
    loom._record_sizes(home, clone.parent, STRAND, 2, "work", "x" * sizes["total"])
    return sizes["total"]


@pytest.mark.parametrize("foldable", [0, 12000])
def test_a_readme_the_next_wake_fits_by_folding_the_wishes_is_not_named(seat, capfd, foldable):
    """The wake folds its Wishes before it cuts the README, so a cut it avoids is not one."""
    home, clone = seat
    around = woke(home, clone, foldable)
    path = grow(clone, "work", "")
    limit = nextboot.recipe_limit(clone, around - 12000)
    wake, why = nextboot.render(clone.parent, "work", around - 12000, clone=clone)
    assert not why
    # Up to 500 bytes short of the room the folded list leaves.
    room_left = limit - len(wake.partition("## Tree\n")[0].encode()) - 500
    row = "- 2026-12-26 one more entry in Now\n"
    text = path.read_text() + row * (room_left // len(row))
    path.write_text(text)
    wake, _ = nextboot.render(clone.parent, "work", around - 12000, clone=clone)
    assert not nextboot.shape(wake, "work", text).cut
    wake, _ = nextboot.render(clone.parent, "work", around, clone=clone)
    assert nextboot.shape(wake, "work", text).cut > 5000  # cut with the list whole
    git(clone, "commit", "-am", "grow work")
    lines = land(home, clone, capfd)
    assert len(lines) == (0 if foldable else 1)
    # The stop's table reads the same rule.
    now = nextboot._measure(clone.parent, "work")[1]
    assert bool(now.cut) is not bool(foldable)


def test_a_cut_past_the_fold_names_the_folded_wakes_budget(seat, capfd):
    home, clone = seat
    around = woke(home, clone, 12000)
    grow(clone, "work", BIG)
    (line,) = land(home, clone, capfd)
    assert f"({nextboot.recipe_limit(clone, around - 12000)}-byte budget" in line
