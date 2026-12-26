"""Channel letters resolve self paths against the landed tree."""
import pytest

from brr.loom.runtime.port import parse_frontmatter
from brr.loom.runtime.selfrepo import git
from test_doors import person
from test_wake import cli, commit
from test_wishes import ledger

FORGE = "https://github.com/example/self"


@pytest.mark.parametrize("body,expected,warning,remote", [
    ("See threads/work/README.md and threads/work/.",
     f"See [threads/work/README.md]({FORGE}/blob/main/threads/work/README.md)"
     f" and [threads/work/]({FORGE}/tree/main/threads/work).", None, True),
    ("INDEX.md goals/plan.md topics/letters.md memory/stance.md",
     " ".join(f"[{path}]({FORGE}/blob/main/{path})" for path in
              ("INDEX.md", "goals/plan.md", "topics/letters.md", "memory/stance.md")), None, True),
    ("https://example.com/?path=threads/work/README.md [here](threads/work/README.md) src/brr/port.py:177",
     None, None, True),
    ("`threads/work/README.md`\n\n```text\nthreads/work/README.md\n```\n"
     "~~~\nthreads/work/README.md\n~~~", None, None, True),
    ("threads/work/local.md and threads/work/local.md", None, "threads/work/local.md", True),
    ("threads/work/README.md", None, None, False),
])
def test_send_self_links(person, body, expected, warning, remote):
    home, seat = person
    repo = home.root / "self"
    for path in ("INDEX.md", "goals/plan.md", "topics/letters.md", "memory/stance.md"):
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# Fixture\n")
    commit(repo, "land linked files")
    git(repo, "switch", "-c", "draft")
    (repo / "threads/work/local.md").write_text("# Draft\n")
    commit(repo, "unlanded file")
    if remote:
        git(repo, "remote", "add", "origin", FORGE + ".git")
    result = cli(["send", "--room", str(seat), "--to", "channel:mine/42", "--chatter", body])
    assert result.returncode == 0, result.stderr
    [out] = (seat / "port/out").glob("*.md")
    assert parse_frontmatter(out.read_text())["body"].rstrip("\n") == (expected or body)
    if warning:
        assert result.stderr.count(warning) == 1
    else:
        assert "missing on self main" not in result.stderr


@pytest.mark.parametrize("body", [
    "people/ada/channels.toml",
    "`people/ada/channels.toml`",
    "[private](https://github.com/example/self/blob/main/people/ada/channels.toml)",
])
def test_send_refuses_private_paths(person, body):
    _, seat = person
    result = cli(["send", "--room", str(seat), "--to", "channel:mine/42", "--chatter", body])
    assert result.returncode == 1
    assert "people/ada/channels.toml is private to the self" in result.stderr
    assert not list((seat / "port/out").glob("*.md"))
