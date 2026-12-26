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
    ("`cat threads/work/README.md`\n\n```text\nthreads/work/README.md\n```\n"
     "~~~\nthreads/work/README.md\n~~~", None, None, True),
    ("threads/work/local.md and threads/work/local.md", None, "threads/work/local.md", True),
    ("`threads/work/README.md` and ``INDEX.md``",
     f"[threads/work/README.md]({FORGE}/blob/main/threads/work/README.md)"
     f" and [INDEX.md]({FORGE}/blob/main/INDEX.md)", None, True),
    ("threads/work/README.md", None, None, False),
    ("See https://www.linkedin.com/people/xyz", None, None, True),
    ("Support young people/families", None, None, True),
])
def test_send_self_links(person, body, expected, warning, remote):
    home, seat = person
    (home.root / "loom/config.toml").write_text('connectors = ["mine=web"]\n')
    repo = home.root / "self"
    for path in ("INDEX.md", "goals/plan.md", "topics/letters.md", "memory/stance.md", "people/xyz"):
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
    "[private](people/ada/channels.toml)",
])
def test_send_refuses_private_paths(person, body):
    home, seat = person
    commit(home.root / "self", "land private fixture")
    result = cli(["send", "--room", str(seat), "--to", "channel:mine/42", "--chatter", body])
    assert result.returncode == 1
    assert "people/ada/channels.toml is private to the self" in result.stderr
    assert not list((seat / "port/out").glob("*.md"))


@pytest.mark.parametrize("kind,chat,markdown", [
    ("relay", "loom:ada", True),
    ("relay", "github:42", True),
    ("relay", "telegram:42", False),
    ("relay", "whatsapp:42", False),
    ("telegram", "42", False),
    ("fake", "42", False),
])
def test_send_uses_the_recipient_carriers_link_format(person, kind, chat, markdown):
    home, seat = person
    (home.root / "loom/config.toml").write_text(f'connectors = ["mine={kind}"]\n')
    git(home.root / "self", "remote", "add", "origin", FORGE + ".git")
    path = "threads/work/README.md"
    result = cli(["send", "--room", str(seat), "--to", f"channel:mine/{chat}", "--chatter", f"`{path}`"])
    assert result.returncode == 0, result.stderr
    [out] = (seat / "port/out").glob("*.md")
    url = f"{FORGE}/blob/main/{path}"
    assert parse_frontmatter(out.read_text())["body"].strip() == (
        f"[{path}]({url})" if markdown else url
    )
