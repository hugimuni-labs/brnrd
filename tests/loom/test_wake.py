"""A wake comes from the self's own recipe, at one commit, in a clone.

Real git, in tmp_path. The forge runs the rest of the suite.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import selfrepo
from brr.loom.runtime.home import Home
from brr.loom.runtime.selfrepo import ReadmeError, SelfError, check_readme_file, parse_readme

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "readmes"
CHECKER = selfrepo.seed_root() / "core" / "immune.d" / "10-readme"

assert Path(selfrepo.__file__).resolve().is_relative_to(ROOT)

NAMED_WHY = {
    "no-frontmatter.md": "frontmatter missing",
    "unclosed.md": "frontmatter unclosed",
    "bad-line.md": "frontmatter line not key: value: not a key",
    "bad-status.md": "status nope is not one of open|live|dormant|settled|retired",
    "missing-status.md": "status missing",
    "bad-tense.md": "tense past is not one of plan|reference",
    "missing-tense.md": "tense missing",
    "reference-open.md": "tense reference requires status settled",
    "no-heading.md": "heading missing",
    "h2.md": "heading must be a single '# ' line",
    "prose-first.md": "heading must be a single '# ' line",
    "missing-id.md": "id missing",
    "empty-id.md": "id missing",
    "dup-status.md": "duplicate key: status",
    "bad-list.md": "list unclosed: limbs",
    "malformed-list.md": "list malformed: limbs",
    "for-list.md": "for must be a string",
}


def _env(**extra: str) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    env.update(extra)
    return env


def _run(cmd: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env or _env(), capture_output=True, text=True)


def cli(args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged = _env(PYTHONPATH=str(SRC) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", *args],
        cwd=ROOT,
        env=merged,
        capture_output=True,
        text=True,
    )


def commit(repo: Path, message: str, date: str | None = None) -> None:
    extra = {}
    if date:
        extra["GIT_AUTHOR_DATE"] = date
        extra["GIT_COMMITTER_DATE"] = date
    env = _env(
        GIT_AUTHOR_NAME="brnrd-loom",
        GIT_AUTHOR_EMAIL="loom@localhost",
        GIT_COMMITTER_NAME="brnrd-loom",
        GIT_COMMITTER_EMAIL="loom@localhost",
        **extra,
    )
    added = _run(["git", "add", "-A"], repo, env=env)
    assert added.returncode == 0, added.stderr
    done = _run(["git", "-c", "commit.gpgsign=false", "commit", "-m", message], repo, env=env)
    assert done.returncode == 0, done.stderr


def wake(clone: Path, thread: str, owed: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    if "LOOM_PART" not in extra:
        part = clone / ".loom-part"
        if not part.exists():
            part.write_text("loom part goes here verbatim\n", encoding="utf-8")
        extra["LOOM_PART"] = str(part)
    return _run([str(clone / "core" / "loom" / "wake"), thread, str(owed)], clone, env=_env(**extra))


def write_thread(self_dir: Path, thread: str, headline: str, note: str | None = None) -> None:
    folder = self_dir / "threads" / thread
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(
        "---\n"
        f"id: {thread}\n"
        "status: open\n"
        "tense: plan\n"
        "---\n"
        f"# {headline}\n\n"
        "The page.\n",
        encoding="utf-8",
    )
    if note is not None:
        notes = folder / "notes"
        notes.mkdir()
        (notes / "from-inbox.md").write_text(note, encoding="utf-8")


def test_init_layout_noop_and_remote(tmp_path: Path) -> None:
    home = tmp_path / "home"
    bare = tmp_path / "bare.git"
    made = _run(["git", "init", "--bare", "-b", "main", str(bare)], tmp_path)
    assert made.returncode == 0, made.stderr

    first = cli(["init", "--home", str(home), "--person", "arseni", "--remote", str(bare)])
    assert first.returncode == 0, first.stderr
    assert first.stdout.startswith("initialized ")
    self_dir = home / "self"
    expected = [
        "core/identity.md",
        "core/loom/wake",
        "core/loom/README.md",
        "core/immune.d/10-readme",
        "memory/stance.md",
        "memory/scars/.gitkeep",
        "memory/itches/.gitkeep",
        "memory/moves/.gitkeep",
        "threads/inbox/README.md",
        "people/.gitkeep",
        "people/arseni/agreement.md",
    ]
    for rel in expected:
        assert (self_dir / rel).exists(), rel
    assert os.access(self_dir / "core" / "loom" / "wake", os.X_OK)
    log = _run(["git", "log", "--format=%an %ae", "HEAD"], self_dir)
    assert log.stdout.splitlines() == ["brnrd-loom loom@localhost"]
    count = _run(["git", "rev-list", "--count", "HEAD"], self_dir)
    assert count.stdout.strip() == "1"
    check_readme_file(self_dir / "threads" / "inbox" / "README.md")
    assert "arseni" in (self_dir / "people" / "arseni" / "agreement.md").read_text(encoding="utf-8")

    pushed = _run(["git", "rev-parse", "main"], bare)
    assert pushed.returncode == 0, pushed.stderr
    assert pushed.stdout.strip() == _run(["git", "rev-parse", "HEAD"], self_dir).stdout.strip()

    identity = self_dir / "core" / "identity.md"
    identity.write_text(identity.read_text(encoding="utf-8") + "kept\n", encoding="utf-8")
    head = _run(["git", "rev-parse", "HEAD"], self_dir).stdout
    again = cli(["init", "--home", str(home), "--person", "other"])
    assert again.returncode == 0, again.stderr
    assert again.stdout.strip() == f"self already exists: {self_dir}"
    assert "kept" in identity.read_text(encoding="utf-8")
    assert not (self_dir / "people" / "other").exists()
    assert _run(["git", "rev-parse", "HEAD"], self_dir).stdout == head

    with pytest.raises(SelfError, match="single path segment"):
        selfrepo.init_self(tmp_path / "escaped", person="../out")


def test_wake_carries_the_self_and_skips_hearth(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline", "unique-note-9c1 is the whole note\n")
    hearth = self_dir / "people" / "sam" / "hearth"
    hearth.mkdir(parents=True)
    (hearth / "secret.md").write_text("HEARTH-SECRET-should-not-appear\n", encoding="utf-8")
    (self_dir / "people" / "sam" / "agreement.md").write_text("sam agrees in public\n", encoding="utf-8")
    commit(self_dir, "add w-1")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([
        {"id": "p-arseni/ab12", "from": "person:arseni", "body": "owed-body-line-one\nowed-body-line-two\n"},
    ]), encoding="utf-8")
    result = wake(clone, "w-1", owed)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    identity = (clone / "core" / "identity.md").read_text(encoding="utf-8")
    stance = (clone / "memory" / "stance.md").read_text(encoding="utf-8")
    readme = (clone / "threads" / "w-1" / "README.md").read_text(encoding="utf-8")
    assert identity in out
    assert stance in out
    assert readme in out
    assert "unique-note-9c1 is the whole note" in out
    assert "owed-body-line-one\nowed-body-line-two" in out
    assert "p-arseni/ab12" in out
    assert "from person:arseni · reply -" in out
    assert "loom part goes here verbatim" in out
    # First line of the file, which for a README is the frontmatter marker.
    assert "threads/inbox/README.md · # Letters with no thread yet · " in out
    assert "people/sam/agreement.md · sam agrees in public · " in out
    assert "HEARTH-SECRET-should-not-appear" not in out
    assert "people/sam/hearth/" not in out
    assert "threads/w-1/notes/" not in out.split("## Tree\n", 1)[1]


def test_a_new_self_wakes_as_the_product_character_and_init_says_it_is_editable(tmp_path: Path) -> None:
    home = tmp_path / "home"
    made = cli(["init", "--home", str(home)])
    assert made.returncode == 0, made.stderr
    assert "core/identity.md says who brnrd is" in made.stdout and "Edit it or replace it" in made.stdout
    character = selfrepo.identity_source().read_text(encoding="utf-8")
    assert "the other seat in the cockpit" in character
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    commit(self_dir, "thread")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    core = tmp_path / "core.md"
    # The default budget, not an override: a fresh self's wake fits it.
    woke = wake(selfrepo.room(home, "seeded"), "w-1", owed, LOOM_BUDGET_BYTES="", LOOM_CORE=str(core))
    assert woke.returncode == 0, woke.stderr
    # The seed stance wakes whole, right after the identity.
    stance = (selfrepo.seed_root() / "memory" / "stance.md").read_text(encoding="utf-8")
    assert "status := claim" in stance
    assert core.read_text(encoding="utf-8").startswith(
        f"## core/identity.md\n{character}## memory/stance.md\n{stance}")
    assert "placeholder" not in core.read_text(encoding="utf-8")

    again = cli(["init", "--home", str(home)])
    assert again.stdout.startswith("self already exists") and "says who brnrd is" not in again.stdout


def test_the_loom_briefing_wakes_after_the_stance_within_the_budget(tmp_path: Path) -> None:
    from brr.loom.runtime.briefing import section as briefing
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    assert not (self_dir / "core" / "role.md").exists()
    write_thread(self_dir, "w-1", "Headline")
    commit(self_dir, "thread")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    clone = selfrepo.room(home, "seeded")
    stance = (clone / "memory" / "stance.md").read_text(encoding="utf-8")
    brief = briefing(Home(home))
    assert "brnrd runtime run -- <cmd>" in brief and "sleep or poll loop" in brief
    part = tmp_path / "part"
    part.write_text("loom part\n", encoding="utf-8")
    core = tmp_path / "core.md"
    core.write_text("a stale core from an older wake\n", encoding="utf-8")
    out = tmp_path / "out"
    with out.open("w", encoding="utf-8") as stdout:
        code = selfrepo.run_wake(clone, "w-1", owed, loom_part=part, core=core, stdout=stdout)
    assert code == 0
    text = core.read_text(encoding="utf-8")
    assert text.endswith(f"## memory/stance.md\n{stance}{brief}")
    assert "stale" not in text and brief not in out.read_text(encoding="utf-8")
    # The briefing's bytes come out of the budget, not on top of it.
    tight = len(text.encode("utf-8")) + len(out.read_text(encoding="utf-8").encode("utf-8"))
    env = {"LOOM_BUDGET_BYTES": str(tight - 1 - selfrepo.core_bytes(clone))}
    old = dict(os.environ)
    os.environ.update(env)
    try:
        with out.open("w", encoding="utf-8") as stdout:
            code = selfrepo.run_wake(clone, "w-1", owed, loom_part=part, core=core, stdout=stdout)
    finally:
        os.environ.clear()
        os.environ.update(old)
    total = len(core.read_text(encoding="utf-8").encode("utf-8")) + len(out.read_bytes())
    assert code == 0 and total <= tight - 1

    # A recipe that keeps the core in stdout gets the briefing there, after the stance.
    with out.open("w", encoding="utf-8") as stdout:
        assert selfrepo.run_wake(clone, "w-1", owed, loom_part=part, stdout=stdout) == 0
    inline = out.read_text(encoding="utf-8")
    assert f"## memory/stance.md\n{stance}{brief}## Held\nNo goals or queue rows recorded.\n## threads/w-1/README.md\n" in inline


def test_the_self_decides(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    commit(self_dir, "thread")
    first = selfrepo.room(home, "old")
    identity = self_dir / "core" / "identity.md"
    identity.write_text(identity.read_text(encoding="utf-8") + "UNIQUE-LINE-7f3a\n", encoding="utf-8")
    commit(self_dir, "rewrite identity")
    fresh = selfrepo.room(home, "fresh")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    new = wake(fresh, "w-1", owed)
    old = wake(first, "w-1", owed)
    assert new.returncode == 0, new.stderr
    assert "UNIQUE-LINE-7f3a" in new.stdout
    assert "UNIQUE-LINE-7f3a" not in old.stdout

    recipe = self_dir / "core" / "loom" / "wake"
    recipe.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    recipe.chmod(0o755)
    commit(self_dir, "replace the recipe")
    custom = selfrepo.room(home, "custom")
    via_cli = cli(["wake", "--room", str(custom), "--thread", "w-1", "--owed", str(owed)])
    assert via_cli.returncode == 0, via_cli.stderr
    # The self decides its recipe. The loom adds its briefing and the held work.
    from brr.loom.runtime.briefing import section as briefing
    assert via_cli.stdout == briefing(Home(home)) + "## Held\nNo goals or queue rows recorded.\ncustom\n"
    seed_line = "I am a placeholder."
    assert seed_line not in via_cli.stdout


def test_installed_wake_rewords_existing_recipe_receipts_without_changing_letters(tmp_path):
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    recipe = self_dir / "core" / "loom" / "wake"
    old = ("[the wake cut 1148 of this README's 2220 bytes from its end to fit the "
           "20033-byte budget; the file is whole on disk: trim it]")
    letter = f"## Letters\n{old}"
    recipe.write_text(f"#!/bin/sh\ncat <<'EOF'\n## threads/w-1/README.md\n{old}\n"
                      f"\n## Occasion\n{letter}\nEOF\n", encoding="utf-8")
    commit(self_dir, "use legacy receipt")
    clone = selfrepo.room(home, "legacy")
    result = cli(["wake", "--room", str(clone), "--thread", "w-1"])
    assert result.returncode == 0, result.stderr
    before, letters = result.stdout.split("## Letters\n", 1)
    assert "[Cut 1148 of 2220 README bytes (20033-byte budget). Whole on disk.]" in before
    assert old not in before and letters.strip() == letter


def test_the_default_budget_leaves_the_identity_and_the_stance_outside_itself(tmp_path: Path, monkeypatch) -> None:
    """A long identity must not starve the wake: inbox gen 624 woke minimal at 13.8 kB of core."""
    from io import StringIO

    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    identity = self_dir / "core" / "identity.md"
    identity.write_text(identity.read_text(encoding="utf-8") + "\n" + ("who wakes, at length. " * 1000) + "\n",
                        encoding="utf-8")
    readme = self_dir / "threads" / "w-1" / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\n## Now\n\nNOW-MARKER " + ("y" * 3000) + "\n",
                      encoding="utf-8")
    commit(self_dir, "a long identity and a README with a now")
    clone = selfrepo.room(home, "s-aaaa-long")
    core = selfrepo.core_bytes(clone)
    assert core > 22000
    monkeypatch.delenv("LOOM_BUDGET_BYTES", raising=False)
    assert selfrepo.core_room(clone) == core
    out = StringIO()
    assert selfrepo.run_wake(clone, "w-1", stdout=out) == 0
    assert "NOW-MARKER" in out.getvalue()
    # An explicit budget leaves the core outside too: the default's own number gives the
    # default's own wake, and a larger number never a smaller one (brnrd#3199).
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "24000")
    same = StringIO()
    assert selfrepo.run_wake(clone, "w-1", stdout=same) == 0
    assert same.getvalue() == out.getvalue()
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "32000")
    larger = StringIO()
    assert selfrepo.run_wake(clone, "w-1", stdout=larger) == 0
    assert "NOW-MARKER" in larger.getvalue()
    assert len(larger.getvalue()) >= len(out.getvalue())


def test_budget_cuts_the_tree_and_refuses_a_fat_identity(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    for index, token in enumerate(("OLDEST-AAAA", "MID-BBBB", "MID-CCCC", "MID-DDDD", "MID-EEEE", "NEWEST-FFFF")):
        scar = self_dir / "memory" / "scars" / f"f{index}.md"
        scar.write_text(token + " " + ("x" * 80) + "\n", encoding="utf-8")
        commit(self_dir, f"scar {index}", date=f"2026-12-01 00:0{index}:00 +0000")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    full = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="100000")
    assert full.returncode == 0, full.stderr
    tree = full.stdout.split("## Tree\n", 1)[1].split("## Loom\n", 1)[0]
    assert "omitted" not in tree
    lines = [line for line in tree.splitlines() if line.startswith("memory/scars/")]
    assert [line.split(" · ", 1)[0] for line in lines] == [
        "memory/scars/f5.md",
        "memory/scars/f4.md",
        "memory/scars/f3.md",
        "memory/scars/f2.md",
        "memory/scars/f1.md",
        "memory/scars/f0.md",
    ]
    all_lines = [line for line in tree.splitlines() if " · " in line]
    # The seeded inbox README is committed at the real clock, so it ranks above
    # or below the dated scars depending on the day the suite runs. Keep through
    # the second-newest scar wherever that falls.
    kept = all_lines.index(lines[1]) + 1
    head, _, _rest = full.stdout.partition("## Tree\n")
    keep = "".join(f"{line}\n" for line in all_lines[:kept])
    tail = "## Loom\n" + full.stdout.split("## Loom\n", 1)[1]
    limit = len((head + "## Tree\n" + keep + tail).encode("utf-8"))
    cut = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(limit))
    assert cut.returncode == 0, cut.stderr
    omitted = len(all_lines) - kept
    assert f"omitted {omitted} entries; each is one read away\n## Loom\n" in cut.stdout
    assert "NEWEST-FFFF" in cut.stdout
    assert "MID-EEEE" in cut.stdout
    assert "OLDEST-AAAA" not in cut.stdout
    assert head in cut.stdout

    refused = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="30")
    assert refused.returncode == 3
    assert refused.stdout == ""
    assert "over budget" in refused.stderr
    assert "core/identity.md" in refused.stderr
    assert "never cut" in refused.stderr

    broken = wake(clone, "w-1", owed, LOOM_PART="")
    # empty string is "unset" in the recipe only when the variable is missing;
    # a set-but-empty value is not a file.
    assert broken.returncode == 1
    assert "LOOM_PART" in broken.stderr


def _wake_module(clone: Path):
    import importlib.util
    from importlib.machinery import SourceFileLoader
    path = clone / "core" / "loom" / "wake"
    loader = SourceFileLoader("wake_geometry", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _prepared(tmp_path: Path, readme: str, topics: int):
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline")
    (self_dir / "threads" / "w-1" / "README.md").write_text(readme, encoding="utf-8")
    folder = self_dir / "topics"
    folder.mkdir()
    for i in range(topics):
        (folder / f"t{i}.md").write_text(
            f"# T\n\n### 2026-12-{i + 1:02d} · KEEP-TOPIC " + ("title " * 30) + "\n",
            encoding="utf-8",
        )
    commit(self_dir, "readme and topics")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    return clone, owed


def test_squeezes_that_cover_the_excess_keep_the_readme_whole(tmp_path: Path) -> None:
    readme = "---\nid: w-1\n---\n# Headline\n\nSPEC-MARKER\nEND-MARKER\n"
    clone, owed = _prepared(tmp_path, readme, topics=10)
    module = _wake_module(clone)
    part = clone / ".loom-part"
    part.write_text("loom part goes here verbatim\n", encoding="utf-8")
    raw = module.fixed_parts(clone, "w-1", part.read_text(encoding="utf-8"), owed)
    total = sum(len(text.encode("utf-8")) for text in raw.values())
    savings = module.squeeze_savings(raw, "")
    assert savings > 400
    limit = total - 400
    cut = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(limit))
    assert cut.returncode == 0, cut.stderr
    assert "SPEC-MARKER" in cut.stdout and "END-MARKER" in cut.stdout
    assert "topics/ is whole on disk" in cut.stdout
    assert "Cut " not in cut.stdout


def test_a_readme_past_the_squeezes_is_cut_first_and_names_the_file(tmp_path: Path) -> None:
    body = "SPEC-MARKER\n" + "".join("x" * 60 + "\n" for _ in range(80)) + "END-MARKER\n"
    readme = "---\nid: w-1\n---\n# Headline\n\n" + body
    clone, owed = _prepared(tmp_path, readme, topics=4)
    module = _wake_module(clone)
    part = clone / ".loom-part"
    part.write_text("loom part goes here verbatim\n", encoding="utf-8")
    raw = module.fixed_parts(clone, "w-1", part.read_text(encoding="utf-8"), owed)
    total = sum(len(text.encode("utf-8")) for text in raw.values())
    real = len(readme.encode("utf-8"))
    savings = module.squeeze_savings(raw, "")
    excess = savings + 500
    assert excess < real
    limit = total - excess
    cut = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(limit))
    assert cut.returncode == 0, cut.stderr
    assert "KEEP-TOPIC" in cut.stdout
    assert "topics/ is whole on disk" not in cut.stdout
    assert "END-MARKER" not in cut.stdout
    match = re.search(
        r"\[Cut (\d+) of (\d+) README bytes \((\d+)-byte budget\)\. Whole on disk\.\]",
        cut.stdout,
    )
    assert match
    assert int(match.group(2)) == real
    assert int(match.group(3)) == limit


def test_a_fat_thread_readme_is_cut_and_the_letter_still_wakes(tmp_path: Path) -> None:
    # 2026-10-16: a 7.3 KB inbox Plan made two of the owner's letters bounce.
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "Headline\n\n## Plan\n\n" + "".join(f"- [ ] row {i} " + "y" * 60 + "\n" for i in range(80)))
    commit(self_dir, "fat plan")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "letter:x", "from": "person:a", "body": "the ask"}]), encoding="utf-8")
    full = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="100000")
    assert full.returncode == 0, full.stderr
    limit = len(full.stdout.encode("utf-8")) - 3000
    cut = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(limit))
    assert cut.returncode == 0, cut.stderr
    assert len(cut.stdout.encode("utf-8")) <= limit
    # The Plan is a whole section: it folds to its title before anything is cut from the end.
    assert "## Plan\n[Folded " in cut.stdout and "row 0 " not in cut.stdout
    assert "# Headline" in cut.stdout and cut.stdout.rstrip().endswith("the ask")


def test_the_wake_folds_sections_last_first_and_never_now(tmp_path: Path) -> None:
    # 10-31, gen 241: the cut from the README's end took Now, the part a successor boots into.
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    rows = lambda tag: "".join(f"- {tag} {i} " + "y" * 60 + "\n" for i in range(30))
    write_thread(self_dir, "w-1", "Headline\n\n## Now\n\n" + rows("now") + "\n## Plan\n\n" + rows("plan")
                 + "\n## Decisions\n\n" + rows("decision"))
    commit(self_dir, "three sections")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "letter:x", "from": "person:a", "body": "the ask"}]), encoding="utf-8")
    full = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="100000")
    assert full.returncode == 0, full.stderr
    one = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(len(full.stdout.encode("utf-8")) - 1000))
    assert one.returncode == 0, one.stderr
    assert "now 29 " in one.stdout and "plan 29 " in one.stdout and "decision 0 " not in one.stdout
    assert "## Decisions\n[Folded " in one.stdout
    both = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(len(full.stdout.encode("utf-8")) - 3000))
    assert both.returncode == 0, both.stderr
    assert "now 29 " in both.stdout and "plan 0 " not in both.stdout and "decision 0 " not in both.stdout
    assert "[Cut " not in both.stdout and both.stdout.rstrip().endswith("the ask")


def test_room_is_a_clone_and_reused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    source_head = _run(["git", "rev-parse", "HEAD"], home / "self").stdout.strip()
    made = selfrepo.room(home, "s1")
    again = selfrepo.room(home, "s1")
    assert again == made
    branch = _run(["git", "branch", "--show-current"], made)
    assert branch.stdout.strip() == "strand/s1"
    common = _run(["git", "rev-parse", "--git-common-dir"], made).stdout.strip()
    common_path = Path(common)
    if not common_path.is_absolute():
        common_path = (made / common_path).resolve()
    assert common_path != (home / "self" / ".git").resolve()
    alternates = made / ".git" / "objects" / "info" / "alternates"
    assert alternates.is_file()
    assert str((home / "self" / ".git" / "objects").resolve()) in alternates.read_text(encoding="utf-8")
    marker = made / "core" / "identity.md"
    marker.write_text(marker.read_text(encoding="utf-8") + "LOCAL-ONLY\n", encoding="utf-8")
    assert selfrepo.room(home, "s1") == made
    assert "LOCAL-ONLY" in marker.read_text(encoding="utf-8")
    assert _run(["git", "rev-parse", "HEAD"], home / "self").stdout.strip() == source_head
    with pytest.raises(SelfError, match="single path segment"):
        selfrepo.room(home, "a/b")


def test_readme_fixtures_agree() -> None:
    # The check is Python since w-152; it must at least compile.
    compile(CHECKER.read_text(encoding="utf-8"), str(CHECKER), "exec")

    ok = sorted((FIXTURES / "ok").glob("*.md"))
    bad = sorted((FIXTURES / "bad").glob("*.md"))
    assert len(ok) >= 5
    assert len(bad) >= 10
    for path in ok:
        parsed = parse_readme(path.read_text(encoding="utf-8"))
        assert parsed["id"]
        assert parsed["headline"]
        checked = _run([str(CHECKER), "--file", str(path)], ROOT)
        assert checked.returncode == 0, f"{path.name}: {checked.stderr}"
        assert checked.stderr == ""
    for path in bad:
        with pytest.raises(ReadmeError) as caught:
            parse_readme(path.read_text(encoding="utf-8"))
        checked = _run([str(CHECKER), "--file", str(path)], ROOT)
        assert checked.returncode == 1, path.name
        assert checked.stderr == f"{path}: {caught.value.why}\n"
        if path.name in NAMED_WHY:
            assert caught.value.why == NAMED_WHY[path.name]

    full = parse_readme((FIXTURES / "ok" / "full.md").read_text(encoding="utf-8"))
    assert full["id"] == "w-130"
    assert full["status"] == "open"
    assert full["tense"] == "plan"
    assert full["limbs"] == []
    assert full["blocked-on"] == ""
    assert full["headline"] == "What this thread is for"
    quoted = parse_readme((FIXTURES / "ok" / "quoted-limbs.md").read_text(encoding="utf-8"))
    assert quoted["limbs"] == ["send", "recall"]
    assert quoted["status"] == "dormant"
    held = parse_readme((FIXTURES / "ok" / "for-name.md").read_text(encoding="utf-8"))
    assert held["for"] == "brnrd"
    assert "for" not in parse_readme((FIXTURES / "ok" / "minimal.md").read_text(encoding="utf-8"))


def test_range_check_and_folder_rule(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    self_dir = home / "self"
    zeros = "0" * 40
    boot = _run([str(CHECKER), zeros, "HEAD"], self_dir)
    assert boot.returncode == 0, boot.stderr

    bad = self_dir / "threads" / "w-bad"
    bad.mkdir(parents=True)
    (bad / "README.md").write_text(
        "---\nid: w-bad\nstatus: nope\ntense: plan\n---\n# Nope\n",
        encoding="utf-8",
    )
    commit(self_dir, "bad readme")
    refused = _run([str(CHECKER), "HEAD~1", "HEAD"], self_dir)
    assert refused.returncode == 1
    assert refused.stderr == (
        "threads/w-bad/README.md: status nope is not one of open|live|dormant|settled|retired\n"
    )
    with pytest.raises(ReadmeError, match="status nope"):
        check_readme_file(bad / "README.md")

    mismatch = self_dir / "threads" / "w-1"
    mismatch.mkdir()
    (mismatch / "README.md").write_text(
        "---\nid: other\nstatus: open\ntense: plan\n---\n# Mismatch\n",
        encoding="utf-8",
    )
    file_check = _run([str(CHECKER), "--file", str(mismatch / "README.md")], self_dir)
    assert file_check.returncode == 1
    assert file_check.stderr.strip().endswith("id other is not folder w-1")
    with pytest.raises(ReadmeError, match="id other is not folder w-1"):
        check_readme_file(mismatch / "README.md")
    # The text parser cannot see the folder, and does not pretend to.
    assert parse_readme((mismatch / "README.md").read_text(encoding="utf-8"))["id"] == "other"
    commit(self_dir, "id does not match the folder")

    scar = self_dir / "memory" / "scars" / "x.md"
    scar.write_text("a scar\n", encoding="utf-8")
    commit(self_dir, "unrelated")
    quiet = _run([str(CHECKER), "HEAD~1", "HEAD"], self_dir)
    assert quiet.returncode == 0, quiet.stderr
    everything = _run([str(CHECKER), zeros, "HEAD"], self_dir)
    assert everything.returncode == 1
    assert "threads/w-bad/README.md:" in everything.stderr
    assert "threads/w-1/README.md:" in everything.stderr


def test_missing_loom_part_and_bad_owed_are_loud(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text("[]", encoding="utf-8")
    recipe = clone / "core" / "loom" / "wake"
    missing = _run([str(recipe), "inbox", str(owed)], clone, env=_env())
    assert missing.returncode == 1
    assert "LOOM_PART is not set" in missing.stderr
    owed.write_text('{"id": "nope"}', encoding="utf-8")
    part = tmp_path / "part"
    part.write_text("part\n", encoding="utf-8")
    bad = _run([str(recipe), "inbox", str(owed)], clone, env=_env(LOOM_PART=str(part)))
    assert bad.returncode == 1
    assert "expected a list" in bad.stderr
    (tmp_path / "empty.json").write_text("[]", encoding="utf-8")
    missing_thread = _run(
        [str(recipe), "no-such", str(tmp_path / "empty.json")],
        clone,
        env=_env(LOOM_PART=str(part)),
    )
    assert missing_thread.returncode == 1
    assert "threads/no-such/README.md" in missing_thread.stderr
    bad_room = cli(["wake", "--room", str(tmp_path), "--thread", "inbox"])
    assert bad_room.returncode == 1
    assert "no self clone" in bad_room.stderr


PAGE = """# arseni

Who he is.

## who

- Owner [1]

## just do

- Merge on green [9903]

## ask first

- Act as him [p6o5]

## never

- Delete loom-home [inbox]

## between us

- 11-03: newest-line-77 [10176]
- 11-02: older-line-55 [10158]
"""


def test_the_people_in_hand_wake_with_their_lists_and_latest_line(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    (self_dir / "people" / "arseni" / "page.md").write_text(PAGE, encoding="utf-8")
    commit(self_dir, "page")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "person:arseni", "body": "hi\n"}]),
                    encoding="utf-8")
    out = wake(clone, "w-1", owed).stdout
    people = out.split("## People\n", 1)[1].split("## Loom\n", 1)[0]
    assert "### arseni\n" in people
    assert "just do:\n- Merge on green [9903]\n" in people
    assert "ask first:\n- Act as him [p6o5]\n" in people
    assert "never:\n- Delete loom-home [inbox]\n" in people
    assert "between us, latest: 11-03: newest-line-77 [10176]" in people
    assert "older-line-55" not in people
    assert "whole page: people/arseni/page.md" in people
    assert out.index("## People\n") < out.index("## Loom\n") < out.index("## Letters\n")

    # A strand's letter: nobody in hand, so every page gives its latest line and nothing more.
    owed.write_text(json.dumps([{"id": "s-1/x", "from": "s-1", "body": "go\n"}]), encoding="utf-8")
    out = wake(clone, "w-1", owed).stdout
    people = out.split("## People\n", 1)[1].split("## Loom\n", 1)[0]
    assert people == "arseni: 11-03: newest-line-77 [10176]\n"


def test_a_fat_page_is_capped_with_a_receipt_and_the_letter_still_wakes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    fat = PAGE.replace("## never\n", "## never\n" + "".join(f"- never-{i:03} " + "x" * 60 + "\n" for i in range(80)))
    (self_dir / "people" / "arseni" / "page.md").write_text(fat, encoding="utf-8")
    commit(self_dir, "fat page")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "p-arseni", "body": "letter-body-42\n"}]),
                    encoding="utf-8")
    result = wake(clone, "w-1", owed)
    assert result.returncode == 0, result.stderr
    people = result.stdout.split("## People\n", 1)[1].split("## Loom\n", 1)[0]
    assert len(people.encode("utf-8")) <= 2400
    assert people.endswith("Whole on disk: people/arseni/page.md.]\n")
    assert "letter-body-42" in result.stdout


def test_no_page_no_people_section(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    write_thread(home / "self", "w-1", "The w-1 headline")
    commit(home / "self", "w-1")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "person:arseni", "body": "hi\n"}]),
                    encoding="utf-8")
    result = wake(clone, "w-1", owed)
    assert result.returncode == 0, result.stderr
    assert "## People\n" not in result.stdout


def _topics_wake(tmp_path: Path, pages: dict[str, str]) -> str:
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    folder = self_dir / "topics"
    folder.mkdir(exist_ok=True)
    for name, text in pages.items():
        (folder / name).write_text(text, encoding="utf-8")
    commit(self_dir, "topics")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "s-1/x", "from": "s-1", "body": "go\n"}]), encoding="utf-8")
    result = wake(clone, "w-1", owed)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _topics(out: str) -> str:
    return out.split("## Topics\n", 1)[1].split("## Loom\n", 1)[0]


def test_the_wake_shows_each_topic_pages_newest_entry_newest_first(tmp_path: Path) -> None:
    out = _topics_wake(tmp_path, {
        "README.md": "# Topics\n\n### 2026-12-01 · not-a-topic-31\n",
        "alpha.md": ("# alpha\n\n### 2026-10-28 · older-alpha-12 · [t](../threads/t/README.md)\n\n"
                     "### 2026-11-02 · newest-alpha-34 · [t](../threads/t/README.md) · [u](../threads/u/README.md)\n"),
        "beta.md": "# beta\n\n### 2026-11-02 · beta-tie-56\n",
        "gamma.md": "# gamma\n\n### 2026-11-03 · gamma-" + "y" * 120 + "\n",
        "empty.md": "# empty\n\nNo dated entry, only prose.\n### not a date · undated-78\n",
    })
    topics = _topics(out)
    assert topics.splitlines() == [
        "topics/gamma.md · 2026-11-03 · gamma-" + "y" * 73 + "…",
        "topics/alpha.md · 2026-11-02 · newest-alpha-34",
        "topics/beta.md · 2026-11-02 · beta-tie-56",
    ]
    assert "older-alpha-12" not in out and "not-a-topic-31" not in out and "undated-78" not in out
    assert out.index("## Topics\n") < out.index("## Loom\n") < out.index("## Letters\n")


def test_eleven_topic_pages_show_ten(tmp_path: Path) -> None:
    pages = {f"t{i:02}.md": f"# t{i:02}\n\n### 2026-10-{i + 1:02} · entry-{i:02}\n" for i in range(11)}
    topics = _topics(_topics_wake(tmp_path, pages)).splitlines()
    assert topics == [f"topics/t{i:02}.md · 2026-10-{i + 1:02} · entry-{i:02}" for i in range(10, 0, -1)]


def test_fat_topics_are_capped_with_a_receipt(tmp_path: Path) -> None:
    pages = {f"a-long-topic-page-name-{i:02}.md": f"# t\n\n### 2026-10-{i + 1:02} · entry-{i:02}-" + "z" * 90 + "\n"
             for i in range(10)}
    topics = _topics(_topics_wake(tmp_path, pages))
    assert len(topics.encode("utf-8")) <= 1200
    assert topics.startswith("topics/a-long-topic-page-name-09.md · 2026-10-10 · entry-09-")
    assert topics.endswith("bytes. Whole on disk: topics/.]\n")


def test_no_dated_topic_no_topics_section(tmp_path: Path) -> None:
    out = _topics_wake(tmp_path, {"plain.md": "# plain\n\nNothing dated.\n"})
    assert "## Topics\n" not in out


def _fixture_home_wake(tmp_path: Path) -> str:
    """A fixture home with a wished thread, a person's page, a topic and a person's letter."""
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    folder = self_dir / "threads" / "w-2"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(
        "---\nid: w-2\nstatus: open\ntense: plan\nopened-for: [w-abc123]\n"
        'wish-w-abc123: "A new home wakes like a live one"\n---\n# The w-2 spec head\n\nThe page.\n',
        encoding="utf-8",
    )
    (self_dir / "people" / "arseni" / "page.md").write_text(PAGE, encoding="utf-8")
    (self_dir / "topics").mkdir(exist_ok=True)
    (self_dir / "topics" / "wake.md").write_text("# wake\n\n### 2026-11-02 · the-wake-entry-61\n", encoding="utf-8")
    commit(self_dir, "fixture home")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "person:arseni", "body": "letter-body-42\n"}]),
                    encoding="utf-8")
    result = wake(clone, "w-1", owed)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_the_seed_wakes_a_fixture_home_with_the_live_selfs_tail(tmp_path: Path) -> None:
    # A live self's core/loom/wake renders this tail for this home; the seed follows it.
    out = _fixture_home_wake(tmp_path)
    tail = out[out.index("## People\n"):]
    assert tail == (
        "## People\n"
        "### arseni\n"
        "just do:\n- Merge on green [9903]\n"
        "ask first:\n- Act as him [p6o5]\n"
        "never:\n- Delete loom-home [inbox]\n"
        "between us, latest: 11-03: newest-line-77 [10176]\n"
        "whole page: people/arseni/page.md\n"
        "## Topics\n"
        "topics/wake.md · 2026-11-02 · the-wake-entry-61\n"
        "## Loom\n"
        "loom part goes here verbatim\n"
        "## Letters\n"
        "### p-arseni/ab12 from person:arseni · reply -\n"
        "letter-body-42\n"
    )


def test_the_tree_names_a_thread_by_its_wish(tmp_path: Path) -> None:
    tree = _fixture_home_wake(tmp_path).split("## Tree\n", 1)[1]
    assert "threads/w-2/README.md · w-abc123 A new home wakes like a live one · " in tree
    # A README without a wish still shows its first line.
    assert "threads/inbox/README.md · # Letters with no thread yet · " in tree


def test_runtime_wake_labels_from_main_even_when_room_has_another_name(tmp_path):
    import io
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    repo = home / "self"
    write_thread(repo, "w-1", "Work")
    (repo / "people/arseni/page.md").write_text(PAGE)
    (repo / "people/arseni/README.md").write_text("# Arseni Human Name\n")
    commit(repo, "name")
    clone = selfrepo.room(home, "s1")
    (clone / "people/arseni/README.md").write_text("# Room lie\n")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "letter-1", "from": "person:arseni", "body": "literal person:arseni",
                                "reply_to": "person:arseni"}]))
    out = io.StringIO()
    assert selfrepo.run_wake(clone, "w-1", owed, stdout=out) == 0
    text = out.getvalue()
    assert "### Arseni Human Name\n" in text
    assert "from person:arseni · reply person:arseni" in text
    assert "literal person:arseni" in text
    assert "whole page: people/arseni/page.md" in text
    owed.write_text("[]")
    out = io.StringIO()
    assert selfrepo.run_wake(clone, "w-1", owed, stdout=out) == 0
    assert "Arseni Human Name: 11-03: newest-line-77" in out.getvalue()


def test_wake_opens_with_held_goals_and_queue(tmp_path):
    from io import StringIO

    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append

    assert cli(["init", "--home", str(tmp_path)]).returncode == 0
    home = Home(tmp_path)
    repo = tmp_path / "self"
    thread = home.main_thread()
    write_thread(repo, thread, "The inbox")
    goals = repo / "goals"
    goals.mkdir()
    (goals / "launch.md").write_text(
        '---\nstatus: active\nstands: First draft\nnext: Get a read\n'
        'now: Send to the team\nstake: Ship this week\n---\n# Launch\n')
    commit(repo, "goal")
    append(home, Fact(kind="letter", id="p-test/abcde", by="person:test",
                      data={"id": "p-test/abcde", "from": "p-test", "to": f"thread:{thread}"}))
    append(home, Fact(kind="wish", id="w-held", by="person:test",
                      data={"wish": "w-held", "from": "person", "thread": thread,
                            "line": "Send the draft", "says": [{"letter": "p-test/abcde"}]}))
    clone = selfrepo.room(tmp_path, "seeded")
    sizes = tmp_path / "wake.sizes"
    out = StringIO()
    assert selfrepo.run_wake(clone, thread, stdout=out, sizes=sizes) == 0
    wake = out.getvalue()
    beginning, held = wake.split("## Held\n", 1)
    assert "## memory/stance.md" in beginning
    assert held.index("goal launch: next: Get a read · stake: Ship this week") < held.index('held w-held')
    assert wake.index("## Held\n") < wake.index(f"## threads/{thread}/README.md") < wake.index("## Letters\n")
    assert json.loads(sizes.read_text())["parts"]["held"] > 0


def test_crowded_inbox_wake_keeps_goals_and_only_the_newest_asks(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from io import StringIO

    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append

    monkeypatch.setenv("LOOM_BUDGET_BYTES", "24000")
    assert cli(["init", "--home", str(tmp_path)]).returncode == 0
    home = Home(tmp_path)
    thread = home.main_thread()
    repo = tmp_path / "self"
    goals = repo / "goals"
    goals.mkdir()
    (goals / "launch.md").write_text(
        '---\nstatus: active\nstands: First draft\nnext: Get a read\n'
        'now: Send to the team\nstake: Ship this week\n---\n# Launch\n')
    commit(repo, "launch goal")
    append(home, Fact(kind="letter", id="p-test/pilot", by="person:test",
                      data={"id": "p-test/pilot", "from": "p-test", "to": f"thread:{thread}"}))
    append(home, Fact(kind="wish", id="w-parent", by="person:test",
                      data={"wish": "w-parent", "from": "person", "thread": thread,
                            "line": "Review the pilot", "says": [{"letter": "p-test/pilot"}]}))
    start = datetime.now(timezone.utc) - timedelta(minutes=1)
    for n in range(16):
        ident = f"w-ask-{n:02}"
        append(home, Fact(kind="wish", id=ident, by="strand:s-aaaa-first", at=(start + timedelta(seconds=n)).isoformat(),
                          data={"wish": ident, "from": "resident", "thread": thread,
                                "line": f"Question {n:02}? " + "x" * 300, "says": [],
                                "parent": "w-parent"}))
    clone = selfrepo.room(tmp_path, "s-aaaa-successor", gen=2)
    out = StringIO()
    assert selfrepo.run_wake(clone, thread, stdout=out) == 0
    held = out.getvalue().split("## Held\n", 1)[1].split("\n## ", 1)[0]
    rows = held.splitlines()
    assert rows[0].startswith("goal launch: next: Get a read · stake: Ship this week")
    assert rows[1] == "  mine · now: Send to the team", "the goal's branch, under it (linking step 5)"
    assert rows[2].startswith("  no open attempt: wish --goal"), "a goal with no attempt asks for one"
    rows = rows[2:]
    assert [row.split()[3] for row in rows[1:4]] == ["w-ask-15", "w-ask-14", "w-ask-13"]
    assert all(len(row.split(" · ")[2]) == 120 for row in rows[1:4])
    assert rows[4] == "[13 more open asks. Whole in brnrd runtime asks.]"
    assert "Attaching it to the ask records an answer." in rows[5]
    assert len("\n".join(rows[1:6]).encode("utf-8")) + 1 <= 960



def test_the_seed_recipe_folds_topics_before_refusing_and_keeps_the_page_in_hand(tmp_path: Path) -> None:
    # A new self gets the fold the inbox's own recipe landed after 2026-11-23 17:41Z.
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    (self_dir / "people" / "arseni" / "page.md").write_text(PAGE, encoding="utf-8")
    (self_dir / "topics").mkdir(exist_ok=True)
    for i in range(10):
        (self_dir / "topics" / f"topic-{i:02}.md").write_text(
            f"# t\n\n### 2026-10-{i + 1:02} · entry-{i:02}-" + "z" * 60 + "\n", encoding="utf-8")
    commit(self_dir, "page and topics")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "person:arseni", "body": "hi\n"}]),
                    encoding="utf-8")
    sizes = tmp_path / "sizes.json"
    full = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="100000", LOOM_SIZES=str(sizes))
    assert full.returncode == 0, full.stderr
    parts = json.loads(sizes.read_text())
    fixed = sum(size for name, size in parts.items() if name != "tree")
    receipt = len("## Topics\n[the wake folded this section to fit; topics/ is whole on disk]\n")
    assert parts["topics"] > parts["readme"] + receipt + 100
    limit = fixed - parts["topics"] + receipt + 5
    folded = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(limit))
    assert folded.returncode == 0, folded.stderr
    assert "## Topics\n[the wake folded this section to fit; topics/ is whole on disk]\n" in folded.stdout
    assert "entry-09" not in folded.stdout
    assert "### arseni\n" in folded.stdout and "hi\n" in folded.stdout
    # The tree's omitted receipt is outside the budget by design (fit_tree).
    receiptless = re.sub(r"^omitted \d+ entries; each is one read away\n", "", folded.stdout, flags=re.M)
    assert len(receiptless.encode("utf-8")) <= limit


def test_the_seed_recipe_folds_the_parks_then_the_repos_before_refusing(tmp_path: Path) -> None:
    # The inbox woke minimal at 2026-12-02 15:58Z: its uncut parts ran 558B over, and the
    # thirteen waiting lines alone would have covered it.
    home = tmp_path / "home"
    assert cli(["init", "--home", str(home), "--person", "arseni"]).returncode == 0
    self_dir = home / "self"
    write_thread(self_dir, "w-1", "The w-1 headline")
    commit(self_dir, "thread")
    clone = selfrepo.room(home, "s1")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": "p-arseni/ab12", "from": "person:arseni", "body": "hi\n"}]),
                    encoding="utf-8")
    part = tmp_path / "part"
    part.write_text("strand s1 · thread w-1\n" + "".join(
        f"waiting: pr:o/r#{i} · park number {i} " + "w" * 60 + "\n" for i in range(13)), encoding="utf-8")
    repos = tmp_path / "repos"
    repos.write_text("".join(f"repo r{i}; for: " + "r" * 120 + "\n" for i in range(15)), encoding="utf-8")
    env = {"LOOM_PART": str(part), "LOOM_REPOS": str(repos)}
    sizes = tmp_path / "sizes.json"
    full = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES="100000", LOOM_SIZES=str(sizes), **env)
    assert full.returncode == 0, full.stderr
    assert full.stdout.count("waiting: ") == 13 and "repo r14;" in full.stdout
    parts = json.loads(sizes.read_text())
    fixed = sum(size for name, size in parts.items() if name != "tree")
    assert parts["readme"] < 300

    # Over by less than the parks give: the parks fold to one receipt, the repos stay.
    folded = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(fixed - 600), **env)
    assert folded.returncode == 0, folded.stderr
    assert "[the wake folded 13 waiting lines," in folded.stdout
    assert "waiting: " not in folded.stdout
    assert "repo r14;" in folded.stdout and "hi\n" in folded.stdout

    # Over by more than the parks give: the repos fold after them.
    both = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(fixed - 2000), **env)
    assert both.returncode == 0, both.stderr
    assert "[the wake folded 13 waiting lines," in both.stdout
    assert "[the wake folded the repos and kits to fit;" in both.stdout
    assert "repo r" not in both.stdout and "hi\n" in both.stdout

    # Over by more than every fold gives: the refusal stays.
    refused = wake(clone, "w-1", owed, LOOM_BUDGET_BYTES=str(fixed - 4500), **env)
    assert refused.returncode == 3, refused.stdout
    assert "over budget" in refused.stderr
