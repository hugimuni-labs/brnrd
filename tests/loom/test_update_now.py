"""`brnrd update` moves a checkout with no loom, offer or cloud key; a refused key is said as one.

Each test runs the CLI a person types, against real git repositories. Only GitHub's check runs are
stood in for: the origin here is a local bare repository, which no CI reads."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from brr import cli
from brr.loom.runtime.clock import person_time
from brr.loom.runtime import gates, update, update_now


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class Forge:
    def __init__(self, verdict="green"):
        self.verdict, self.tokens, self.described = verdict, [], []

    def description(self, url, number):
        self.described.append(number)
        return {"number": number, "title": f"Change {number}", "body": ""}

    def ran(self, url, sha):
        return True

    def gates(self, url, pull):
        return None

    def judge(self, url, sha, gates):
        return self.verdict, "Backend tests" if self.verdict == "red" else ""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A person's machine: no loom home, no service, no gate, and a checkout one merge behind origin."""
    for name, path in (("HOME", "home"), ("XDG_CONFIG_HOME", "home/.config"),
                       ("XDG_STATE_HOME", "home/.local/state"), ("XDG_DATA_HOME", "home/.local/share"),
                       ("XDG_CACHE_HOME", "home/.cache"), ("BRNRD_ROOT", "home/.brnrd")):
        (tmp_path / path).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(tmp_path / path))
    for name in ("BRNRD_HOME", "BRNRD_ROOM", "PYTHONPATH"):
        monkeypatch.delenv(name, raising=False)
    origin, source, upstream = tmp_path / "origin.git", tmp_path / "source", tmp_path / "upstream"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(upstream))
    for repo in (upstream,):
        _git(repo, "config", "user.email", "t@example.com")
        _git(repo, "config", "user.name", "t")
    package = upstream / "src/brr/loom/runtime"
    package.mkdir(parents=True)
    (upstream / "src/brr/__init__.py").write_text('__version__ = "0.1.0"\n')
    for name in ("src/brr/loom/__init__.py", "src/brr/loom/runtime/__init__.py",
                 "src/brr/loom/runtime/loom.py", "src/brr/loom/runtime/__main__.py"):
        (upstream / name).write_text("")
    shutil.copyfile(Path(update.__file__).with_name("config.py"), package / "config.py")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "-qm", "v1")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    _git(tmp_path, "clone", "-q", str(origin), str(source))
    _git(source, "config", "user.email", "t@example.com")
    _git(source, "config", "user.name", "t")
    _git(upstream, "switch", "-qc", "loom/feature")
    (upstream / "src/brr/__init__.py").write_text('__version__ = "0.2.0"\n')
    _git(upstream, "commit", "-qam", "release 0.2.0")
    _git(upstream, "switch", "-q", "main")
    _git(upstream, "merge", "-q", "--no-ff", "-m", "Merge pull request #7 from o/loom/feature", "loom/feature")
    _git(upstream, "push", "-q", "origin", "main")
    monkeypatch.setenv("BRNRD_LOOM_SOURCE", str(source))
    forge = Forge()
    monkeypatch.setattr(update, "GitHubChecks", lambda *args, **kwargs: forge)
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "gh" else _which(name, *a, **k))
    return dict(tmp=tmp_path, source=source, upstream=upstream, forge=forge,
                tip=_git(upstream, "rev-parse", "HEAD"), old=_git(source, "rev-parse", "HEAD"))


_which = shutil.which


def update_cli(*argv) -> int:
    try:
        cli.main(["update", *argv])
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def test_update_moves_a_checkout_with_no_loom_offer_or_key(machine, capsys):
    assert update_cli() == 0
    out = capsys.readouterr().out
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["tip"]
    assert f"brnrd 0.1.0 at {machine['old'][:8]} (follows main" in out
    assert f"main {machine['tip'][:8]} is green (CI read with no token" in out
    assert "no loom service installed" in out
    assert f"brnrd 0.1.0 at {machine['old'][:8]} → 0.2.0 at {machine['tip'][:8]}" in out
    # Run again: nothing to move.
    assert update_cli() == 0
    assert "up to date" in capsys.readouterr().out


def test_update_refuses_uncommitted_tracked_edits(machine, capsys):
    (machine["source"] / "src/brr/__init__.py").write_text('__version__ = "mine"\n')
    assert update_cli() == 1
    err = capsys.readouterr().err
    assert "uncommitted change" in err and "not touched" in err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["old"]


def test_update_stays_on_a_red_or_pending_tip(machine, capsys):
    machine["forge"].verdict = "red"
    assert update_cli() == 1
    assert "is red on Backend tests" in capsys.readouterr().err
    machine["forge"].verdict = "pending"
    assert update_cli() == 1
    assert "has not passed CI yet" in capsys.readouterr().err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["old"]


def test_update_rolls_back_a_tree_that_does_not_import(machine, capsys):
    upstream = machine["upstream"]
    (upstream / "src/brr/loom/runtime/loom.py").write_text("raise ImportError('broken')\n")
    _git(upstream, "commit", "-qam", "Broken (#8)")
    _git(upstream, "push", "-q", "origin", "main")
    assert update_cli() == 1
    assert "merged tree check failed" in capsys.readouterr().err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["old"]


def _land(upstream, number):
    _git(upstream, "switch", "-qc", f"loom/change-{number}")
    (upstream / f"change-{number}.txt").write_text(f"{number}\n")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "-qm", f"change {number}")
    _git(upstream, "switch", "-q", "main")
    _git(upstream, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{number} from o/loom/change-{number}",
         f"loom/change-{number}")
    _git(upstream, "push", "-q", "origin", "main")


def test_update_reads_no_pull_request_description(machine, capsys):
    # yellowcat was 197 merges behind: one description request each spent the anonymous hour's 60.
    for number in (8, 9):
        _land(machine["upstream"], number)
    assert update_cli() == 0
    assert machine["forge"].described == []
    assert _git(machine["source"], "rev-parse", "HEAD") == _git(machine["upstream"], "rev-parse", "HEAD")


def test_a_rate_limit_is_said_in_plain_words(machine, capsys):
    import email.message
    import urllib.error
    headers = email.message.Message()
    headers["X-RateLimit-Remaining"] = "0"
    headers["X-RateLimit-Reset"] = "1765155600"  # 2025-12-08 01:00Z

    def limited(url, sha, gates):
        raise urllib.error.HTTPError(url, 403, "rate limit exceeded", headers, None)

    machine["forge"].judge = limited
    assert update_cli() == 1
    err = capsys.readouterr().err
    assert "GitHub rate-limited the CI read (HTTP 403); nothing moved" in err
    assert "gh auth login" in err and f"after {person_time(1765155600)}" in err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["old"]


@pytest.mark.parametrize("failure", [RuntimeError("brnrd loom restart failed"), SystemExit(3)])
def test_a_failed_refresh_restores_the_checkout(machine, monkeypatch, capsys, failure):
    def refresh(root):
        raise failure

    monkeypatch.setattr(update_now, "refresh", refresh)
    assert update_cli() == 1
    err = capsys.readouterr().err
    assert f"refresh failed ({failure}); checkout restored to {machine['old'][:8]}" in err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["old"]


class Refusing:
    """A brnrd.dev that answers every key with 401, as yellowcat's did from 2026-11-24."""

    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"detail":"invalid token"}')

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def refused_home(machine):
    brnrd = Refusing()
    home = machine["tmp"] / "home" / "brnrd"
    gate = home / "loom" / "gates"
    gate.mkdir(parents=True)
    (gate / "cloud.json").write_text(json.dumps({"brnrd_url": brnrd.url}))
    (gate / "cloud.token").write_text("acct\n")
    (home / "loom" / "config.toml").write_text(f'forge_token = "command: false"\n')
    yield home
    brnrd.server.shutdown()


def test_a_refused_key_says_it_stopped_updates(machine, refused_home, capsys):
    # The loom's own verb, which said only "no open update offer".
    from brr.loom.runtime.__main__ import main as runtime
    assert runtime(["update", "--home", str(refused_home)]) == 1
    err = capsys.readouterr().err
    assert "no open update offer: brnrd.dev refused this home's cloud key" in err
    assert "brnrd setup channel" in err
    # brnrd update says the same, and still moves: CI is read without the key.
    assert update_cli() == 0
    captured = capsys.readouterr()
    assert gates.REFUSED in captured.err
    assert _git(machine["source"], "rev-parse", "HEAD") == machine["tip"]


def test_the_loom_says_a_401_as_setup_channel(refused_home):
    from brr.gates import cloud
    with pytest.raises(cloud.BrnrdAuthError) as raised:
        gates.forge_token(refused_home / "loom")
    assert "401" in str(raised.value)
    assert "brnrd setup channel" in str(raised.value)
    assert "account connect" not in str(raised.value)
