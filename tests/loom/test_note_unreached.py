"""send-self says so when a note it lands could never open at a call.

A trigger line that tells the situation ("a budget raised in words") reads well and
matches nothing: 101 of 313 notes were in that state on 2026-12-26, and no landing had said a word.
"""

import pytest

from brr.loom.runtime import notes, verbs_merge
from brr.loom.runtime.selfrepo import git
from test_landed_cut import land, seat  # noqa: F401 - the fixture


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    """The same programs on every machine: these, beside the ones the matcher knows."""
    monkeypatch.setattr("brr.loom.runtime.shellact.shutil.which",
                        lambda name: f"/bin/{name}" if name in {"ffmpeg", "drop", "loom", "osascript"} else None)


def unreached(*phrases):
    return notes.unreached(notes.Note("memory/scars/shell/x.md", "x", phrases))


@pytest.mark.parametrize(("phrase", "call"), [
    ("gh pr merge", "gh pr merge 12 --squash"),
    ("merge", "gh pr merge 12"),
    ("push", "git push origin main"),
    ("commit --amend", "git commit --amend"),
    ("gh pr checks", "gh pr checks 12 --watch"),
    ("send --to channel:", "brnrd runtime send --to channel:abc hi"),
    ("send --re --to thread:", "brnrd runtime send --re a/b --to thread:inbox hi"),
    ("update take", "brnrd runtime update take"),
    ("python -m brr.loom.runtime molt", "brnrd runtime molt --carry x.md"),
    ("osascript", "osascript -e 1"),
    ("playwright test", "npx playwright test"),
    ("pytest tests/loom", "pytest tests/loom -q"),
    ("telegram:", "brnrd runtime send --to telegram:155 hi"),
])
def test_a_phrase_a_call_can_name_is_not_flagged(phrase, call):
    """Each phrase is let through, and a real call does open it: the check and the matcher agree."""
    note = notes.Note("memory/scars/shell/x.md", "x", (phrase,))
    assert notes.touched([note], call)
    assert not notes.unreached(note)


@pytest.mark.parametrize(("phrase", "payload"), [
    ("src/brr/loom/runtime/", {"file_path": "/r/brnrd/src/brr/loom/runtime/notes.py"}),
    ("ledger.py", {"file_path": "/r/ledger.py"}),
    ("reddit.com", {"url": "https://www.reddit.com/r/x"}),
])
def test_a_place_a_file_tool_or_a_page_can_name_is_not_flagged(phrase, payload):
    note = notes.Note("memory/scars/shell/x.md", "x", (phrase,))
    assert notes.touched([note], notes.act({"tool_name": "Read", "tool_input": payload}))
    assert not notes.unreached(note)


@pytest.mark.parametrize("phrase", [
    "a budget raised in words", "daemon stall", "refresh token", "wish expired",
    "drop what I was doing", "loom suite stalls", "ffmpeg filter graph read from a file",  # a program, then prose
    "grep", "ls", "env -u",  # a bare read names nothing, and a wrapper is stepped over
])
def test_a_phrase_no_call_can_name_is_flagged(phrase):
    assert unreached(phrase)


def test_one_reachable_phrase_is_enough():
    assert not unreached("daemon stall", "gh pr merge")


def write(clone, path, trigger):
    file = clone / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"# A lesson\ntrigger: {trigger}\n\n2026-12-26: what happened.\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-m", path)


def test_a_landing_names_the_note_no_call_opens_once(seat, capfd):  # noqa: F811
    home, clone = seat
    write(clone, "memory/scars/shell/told.md", "a stall nobody saw, waiting too long")
    write(clone, "memory/limbs/git-push.md", "git push")
    (line,) = land(home, clone, capfd)
    assert line.startswith("memory/scars/shell/told.md landed, but no call opens it")
    write(clone, "memory/limbs/other.md", "gh pr merge")
    assert land(home, clone, capfd) == []  # a landing that leaves the note alone does not repeat it
    write(clone, "memory/scars/shell/told.md", "a stall nobody saw, git rebase")
    assert land(home, clone, capfd) == []


def test_a_note_with_no_trigger_line_is_not_judged(seat, capfd):  # noqa: F811
    home, clone = seat
    (clone / "memory" / "plain.md").write_text("# A page\n\nNo trigger here.\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-m", "plain")
    assert land(home, clone, capfd) == []


def test_a_check_that_fails_leaves_the_landing_a_success(seat, capfd, monkeypatch):  # noqa: F811
    home, clone = seat
    write(clone, "memory/scars/shell/told.md", "a stall nobody saw")

    def broken(*_args):
        raise OSError("no git")

    monkeypatch.setattr(notes, "unreached_in", broken)
    capfd.readouterr()
    assert verbs_merge.main(["--room", str(clone)]) == 0
    out, err = capfd.readouterr()
    assert out.strip() == git(home.root / "self", "rev-parse", "main").stdout.strip()
    assert "triggers were not checked (OSError: no git)" in err
