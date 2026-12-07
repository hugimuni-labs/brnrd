"""The runtime installs reviewed files and presents only their summary at wake."""

import json
import subprocess
from datetime import datetime, timezone

import pytest

from brr.loom.runtime import kits
from brr.loom.runtime.__main__ import main as cli
from brr.loom.runtime.home import Home
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import git

from test_project_repos import _home, _log, _room, _seat, _started, _tick

SKILL = "skills/prospecting/SKILL.md"
BODY = "Read this only when the skill is needed."


@pytest.fixture
def reviewed_source(tmp_path, monkeypatch):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q")
    git(upstream, "config", "user.name", "Test")
    git(upstream, "config", "user.email", "kit@example.org")
    (upstream / SKILL).parent.mkdir(parents=True)
    (upstream / SKILL).write_text(BODY)
    (upstream / "LICENSE").write_text("Licence notice")
    (upstream / "not-selected.sh").write_text("exit 99")
    (upstream / "skills/prospecting/link.md").symlink_to("SKILL.md")
    git(upstream, "add", ".")
    git(upstream, "commit", "-qm", "Initial content")
    commit = git(upstream, "rev-parse", "HEAD").stdout.strip()

    def fetch(repo, url, pin):
        assert url == "https://github.com/example/growth.git"
        assert pin == commit
        git(repo, "init", "--bare", "-q")
        git(repo, "fetch", str(upstream), pin)

    monkeypatch.setattr(kits, "_fetch", fetch)
    return {
        "version": 1,
        "id": "growth",
        "description": "Find real projects",
        "source": {"url": "https://github.com/example/growth.git", "commit": commit, "license": "MIT"},
        "skills": [{"id": "prospecting", "files": [SKILL]}],
        "hands": [],
        "mcp_servers": [{"id": "example", "command": "/unavailable/server"}],
        "requirements": {},
        "script_count": 0,
        "review": {"by": "Ada", "at": "2026-11-27T19:33:00Z", "notes": "Read the entry"},
    }


def test_import_lists_selected_files_and_wake_shows_only_summary(tmp_path, reviewed_source, capsys):
    root = _home(tmp_path)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(reviewed_source))
    command = ["kit", "import", str(manifest), "--home", str(root)]
    assert cli(command) == 0
    target = root / "kits" / "growth" / reviewed_source["source"]["commit"]
    assert sorted(str(path.relative_to(target)) for path in target.rglob("*") if path.is_file()) == [
        "LICENSE", "manifest.json", SKILL,
    ]
    assert (target / SKILL).read_text() == BODY
    assert json.loads((target / "manifest.json").read_text()) == reviewed_source
    assert cli(command) == 0
    capsys.readouterr()
    assert cli(["kit", "list", "--home", str(root)]) == 0
    assert str(target / SKILL) in capsys.readouterr().out

    _seat(root, "work", [])
    home = Home(root)
    _tick(home, {}, Router(home))
    assert _started(root), _log(root)
    wake = (_room(root) / "port/wake.md").read_text()
    assert "kit growth @" in wake
    assert "Find real projects" in wake
    assert BODY not in wake
    assert not (root / "self/kits").exists()


@pytest.mark.parametrize("file", ["../outside.md", "skills/prospecting/link.md"])
def test_import_rejects_unsafe_files_without_exposing_a_kit(tmp_path, reviewed_source, file):
    root = tmp_path / "home"
    reviewed_source["skills"][0]["files"].append(file)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(reviewed_source))
    assert cli(["kit", "import", str(manifest), "--home", str(root)]) == 1
    assert cli(["kit", "list", "--home", str(root)]) == 0
    assert not list(root.glob("kits/*/*/manifest.json"))


# --- kit draft and kit sign -------------------------------------------------

URL = "https://github.com/example/market-kit.git"
MIT = "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy"


def _upstream(tmp_path, monkeypatch, extra=None, license_text=MIT):
    """A local repo standing in for the upstream; the fetch is replaced as the tests above do."""
    upstream = tmp_path / "up"
    upstream.mkdir()
    git(upstream, "init", "-q")
    git(upstream, "config", "user.name", "Test")
    git(upstream, "config", "user.email", "kit@example.org")
    files = {
        "skills/outreach/SKILL.md": "---\nname: outreach\nrequires: [node]\n---\nRun scripts/send.sh then read references/a.md\n",
        "skills/outreach/references/a.md": "Reference A\n",
        "skills/outreach/scripts/send.sh": "echo hi\n",
        "skills/outreach/scripts/tool.js": "1\n",
        "skills/outreach/assets/logo.png": "\x89PNG\0\0",
        "skills/research/SKILL.md": "Research text\n",
        ".mcp.json": json.dumps({"mcpServers": {"crm": {"command": "npx", "args": ["crm-mcp"]}}}),
        "tools/build.py": "print(1)\n",
    }
    if license_text is not None:
        files["LICENSE"] = license_text
    files.update(extra or {})
    for name, content in files.items():
        path = upstream / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(upstream, "add", ".")
    git(upstream, "commit", "-qm", "kit")
    commit = git(upstream, "rev-parse", "HEAD").stdout.strip()

    def fetch(repo, url, pin):
        assert url == URL and pin == commit
        git(repo, "init", "--bare", "-q")
        git(repo, "fetch", str(upstream), pin)

    monkeypatch.setattr(kits, "_fetch", fetch)
    monkeypatch.setattr(kits, "_head", lambda repo, url: commit)
    return upstream, commit


def _draft(tmp_path, root, *extra):
    out = tmp_path / "draft.json"
    code = cli(["kit", "draft", URL, "--out", str(out), "--home", str(root), *extra])
    return code, out


def test_draft_lists_skill_files_counts_left_out_and_is_unread(tmp_path, monkeypatch):
    _, commit = _upstream(tmp_path, monkeypatch)
    code, out = _draft(tmp_path, tmp_path / "home")
    assert code == 0
    draft = json.loads(out.read_text())
    assert draft["id"] == "market-kit"
    assert draft["review"] == {"state": "unread"}
    assert draft["source"] == {"url": URL, "commit": commit, "license": "MIT"}
    assert len(commit) == 40
    assert draft["skills"] == [
        {"id": "outreach", "files": ["skills/outreach/SKILL.md", "skills/outreach/references/a.md"]},
        {"id": "research", "files": ["skills/research/SKILL.md"]},
    ]
    left = draft["left_out"]
    assert left["count"] == 3
    assert left["by_extension"] == {".js": 1, ".png": 1, ".sh": 1}
    assert left["scope"].startswith("files inside the 2 listed skill folders")
    assert left["outside_scope"] == {"scripts": 1}
    assert draft["script_count"] == 0
    assert draft["mcp_servers"] == []
    assert draft["mcp_declarations"] == [
        {"path": ".mcp.json", "servers": {"crm": {"command": "npx", "args": ["crm-mcp"]}}}
    ]
    assert draft["requirements"]["suggested"] == {"outreach": {"requires": ["node"]}}
    assert any("names the script scripts/send.sh" in w for w in draft["warnings"])
    assert any("import ignores them and nothing is started" in w for w in draft["warnings"])
    assert list(tmp_path.glob("home/kits/*")) == []
    assert not (tmp_path / "home/kits/market-kit").exists()


def test_draft_without_commit_pins_the_resolved_head(tmp_path, monkeypatch):
    _, commit = _upstream(tmp_path, monkeypatch)
    _, out = _draft(tmp_path, tmp_path / "home")
    assert json.loads(out.read_text())["source"]["commit"] == commit


def test_import_refuses_unread_then_installs_after_sign(tmp_path, monkeypatch, capsys):
    upstream, commit = _upstream(tmp_path, monkeypatch)
    root = tmp_path / "home"
    _, out = _draft(tmp_path, root)
    capsys.readouterr()
    assert cli(["kit", "import", str(out), "--home", str(root)]) == 1
    err = capsys.readouterr().err
    assert "unread" in err and "kit sign" in err and "e.g. brnrd runtime kit sign" in err
    assert not (root / "kits/market-kit").exists()

    # sign refuses while the description is the draft's placeholder
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--note", "read all", "--home", str(root)]) == 1
    draft = json.loads(out.read_text())
    draft["description"] = "Outreach and research"
    out.write_text(json.dumps(draft))
    before = datetime.now(timezone.utc).replace(microsecond=0)
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--note", "read all", "--home", str(root)]) == 0
    signed = json.loads(out.read_text())
    assert signed["review"]["state"] == "read" and signed["review"]["by"] == "Ada"
    assert signed["review"]["commit"] == commit
    assert datetime.strptime(signed["review"]["at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc) >= before
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--note", "again", "--home", str(root)]) == 1

    assert cli(["kit", "import", str(out), "--home", str(root)]) == 0
    target = root / "kits/market-kit" / commit
    installed = sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file())
    assert installed == [
        "LICENSE", "manifest.json", "skills/outreach/SKILL.md",
        "skills/outreach/references/a.md", "skills/research/SKILL.md",
    ]
    for name in installed[:1] + installed[2:]:
        assert (target / name).read_bytes() == (upstream / name).read_bytes()


def test_sign_refuses_a_left_out_path_unless_the_note_names_it(tmp_path, monkeypatch):
    _, _ = _upstream(tmp_path, monkeypatch)
    root = tmp_path / "home"
    _, out = _draft(tmp_path, root)
    draft = json.loads(out.read_text())
    draft["description"] = "Outreach"
    draft["left_out"]["paths"].append("skills/outreach/references/a.md")
    out.write_text(json.dumps(draft))
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--note", "ok", "--home", str(root)]) == 1
    assert json.loads(out.read_text())["review"] == {"state": "unread"}
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--home", str(root),
                "--note", "skills/outreach/references/a.md was marked out by mistake; plain text"]) == 0
    assert json.loads(out.read_text())["review"]["state"] == "read"


def test_sign_refuses_a_listed_file_missing_at_the_commit(tmp_path, monkeypatch):
    _upstream(tmp_path, monkeypatch)
    root = tmp_path / "home"
    _, out = _draft(tmp_path, root)
    draft = json.loads(out.read_text())
    draft["description"] = "Outreach"
    draft["skills"][1]["files"].append("skills/research/references/gone.md")
    out.write_text(json.dumps(draft))
    assert cli(["kit", "sign", str(out), "--read-by", "Ada", "--note", "ok", "--home", str(root)]) == 1
    assert json.loads(out.read_text())["review"] == {"state": "unread"}


def test_draft_leaves_symlinks_out_and_never_follows_them(tmp_path, monkeypatch):
    upstream, _ = _upstream(tmp_path, monkeypatch)
    (upstream / "skills/research/alias.md").symlink_to("SKILL.md")
    (upstream / "skills/research/escape.md").symlink_to("../../../etc/passwd")
    git(upstream, "add", ".")
    git(upstream, "commit", "-qm", "links")
    commit = git(upstream, "rev-parse", "HEAD").stdout.strip()
    monkeypatch.setattr(kits, "_head", lambda repo, url: commit)
    monkeypatch.setattr(kits, "_fetch", lambda repo, url, pin: (
        git(repo, "init", "--bare", "-q"), git(repo, "fetch", str(upstream), pin)))
    _, out = _draft(tmp_path, tmp_path / "home")
    draft = json.loads(out.read_text())
    assert draft["skills"][1]["files"] == ["skills/research/SKILL.md"]
    assert draft["left_out"]["reasons"]["symlink"] == 2
    assert "skills/research/alias.md" in draft["left_out"]["paths"]


def test_draft_leaves_out_a_path_with_dotdot(tmp_path, monkeypatch):
    upstream, _ = _upstream(tmp_path, monkeypatch)

    def run(*args, data=None):
        return subprocess.run(["git", "-C", str(upstream), *args], input=data,
                              capture_output=True, check=True).stdout.decode().strip()

    blob = run("hash-object", "-w", "--stdin", data=b"escaped\n")
    research = run("ls-tree", "HEAD:skills/research") + f"\n100644 blob {blob}\t..\n"
    research_tree = run("mktree", data=research.encode())
    skills = run("ls-tree", "HEAD:skills").replace(
        run("rev-parse", "HEAD:skills/research"), research_tree)
    skills_tree = run("mktree", data=(skills + "\n").encode())
    root = run("ls-tree", "HEAD").replace(run("rev-parse", "HEAD:skills"), skills_tree)
    root_tree = run("mktree", data=(root + "\n").encode())
    commit = run("commit-tree", root_tree, "-p", "HEAD", "-m", "dotdot")
    monkeypatch.setattr(kits, "_head", lambda repo, url: commit)
    monkeypatch.setattr(kits, "_fetch", lambda repo, url, pin: (
        git(repo, "init", "--bare", "-q"), git(repo, "fetch", str(upstream), pin)))
    # the object only exists loose in the repo; make it reachable for fetch
    git(upstream, "update-ref", "refs/heads/dotdot", commit)
    code, out = _draft(tmp_path, tmp_path / "home")
    assert code == 0
    draft = json.loads(out.read_text())
    assert draft["skills"][1]["files"] == ["skills/research/SKILL.md"]
    assert draft["left_out"]["reasons"]["unsafe_path"] == 1
    assert "skills/research/.." in draft["left_out"]["paths"]


def test_draft_refuses_a_file_over_the_cap_from_the_listing(tmp_path, monkeypatch):
    big = "x" * (kits.FILE_CAP + 1)
    _upstream(tmp_path, monkeypatch, extra={"skills/research/references/big.md": big})
    _, out = _draft(tmp_path, tmp_path / "home")
    draft = json.loads(out.read_text())
    assert "skills/research/references/big.md" not in draft["skills"][1]["files"]
    assert draft["left_out"]["reasons"]["too_large"] == 1
    # listing it by hand is refused at sign and at import
    draft["description"] = "x"
    draft["skills"][1]["files"].append("skills/research/references/big.md")
    out.write_text(json.dumps(draft))
    assert cli(["kit", "sign", str(out), "--read-by", "A", "--home", str(tmp_path / "home"),
                "--note", "skills/research/references/big.md too"]) == 1


def test_draft_whole_cap_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(kits, "FILE_COUNT_CAP", 2)
    _upstream(tmp_path, monkeypatch)
    code, out = _draft(tmp_path, tmp_path / "home")
    assert code == 1 and not out.exists()


def test_draft_names_a_script_the_skill_mentions_and_installs_none(tmp_path, monkeypatch, capsys):
    _upstream(tmp_path, monkeypatch)
    _, out = _draft(tmp_path, tmp_path / "home")
    draft = json.loads(out.read_text())
    assert draft["left_out"]["named_in_text"] == [
        {"file": "skills/outreach/SKILL.md", "script": "scripts/send.sh", "in_tree": False},
    ]
    assert "skills/outreach/scripts/send.sh" in draft["left_out"]["paths"]


def test_draft_without_a_licence_file_says_unknown(tmp_path, monkeypatch):
    _upstream(tmp_path, monkeypatch, license_text=None)
    _, out = _draft(tmp_path, tmp_path / "home")
    draft = json.loads(out.read_text())
    assert draft["source"]["license"] == "unknown"
    assert any("no regular LICENSE" in w for w in draft["warnings"])


def test_draft_refuses_other_sources_and_an_existing_out(tmp_path, monkeypatch, capsys):
    _upstream(tmp_path, monkeypatch)
    assert cli(["kit", "draft", "http://github.com/a/b.git", "--home", str(tmp_path / "h"),
                "--out", str(tmp_path / "d.json")]) == 1
    assert "e.g. brnrd runtime kit draft" in capsys.readouterr().err
    code, out = _draft(tmp_path, tmp_path / "home")
    assert code == 0
    assert _draft(tmp_path, tmp_path / "home")[0] == 1


def test_wake_names_the_add_route_with_or_without_an_installed_kit(tmp_path):
    root = tmp_path / "home"
    root.mkdir()
    bare = kits.wake_text(root)
    assert "kit draft <url>" in bare and "`kit sign`" in bare and "`kit import`" in bare
    assert "Installed kits" not in bare
    assert len(kits.ADD_LINE.encode()) == 155  # the bytes this line adds to every wake
