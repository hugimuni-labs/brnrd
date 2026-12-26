"""A configured forge identity never falls back to the machine owner's credentials."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from brr.loom.runtime.loom import _env


def _room(tmp_path: Path, token: str | None, gh: str | None = None) -> Path:
    home = tmp_path / "home"
    (home / "loom").mkdir(parents=True)
    lines = ['name = "t"']
    if token is not None:
        token_file = tmp_path / "forge.token"
        token_file.write_text(token + "\n")
        lines.append(f'forge_token = "file: {token_file}"')
    if gh is not None:
        lines.append(f'gh = "{gh}"')
    (home / "loom" / "config.toml").write_text("\n".join(lines) + "\n")
    room = home / "rooms" / "s1"
    (room / "port").mkdir(parents=True)
    return room


def test_home_token_wins_over_the_machines(tmp_path, monkeypatch):
    _fake_gh(tmp_path, monkeypatch)
    monkeypatch.setenv("GH_TOKEN", "machine-token")
    monkeypatch.setenv("GITHUB_TOKEN", "machine-token-2")
    room = _room(tmp_path, "home-token")
    env = _env(room)
    assert env["GH_TOKEN"] == "home-token"
    assert _call_gh(env).stdout == "home-token\n"
    (tmp_path / "forge.token").write_text("refreshed-token\n")
    assert _call_gh(env).stdout == "refreshed-token\n"
    assert "GITHUB_TOKEN" not in env


def test_no_home_token_leaves_the_machines_gh(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "machine-token")
    monkeypatch.delenv("GH_CONFIG_DIR", raising=False)
    env = _env(_room(tmp_path, None))
    assert env["GH_TOKEN"] == "machine-token"
    assert "GH_CONFIG_DIR" not in env


def test_off_signs_gh_out_even_with_a_token(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "machine-token")
    room = _room(tmp_path, "home-token", gh="off")
    env = _env(room)
    assert "GH_TOKEN" not in env
    assert Path(env["GH_CONFIG_DIR"]).is_relative_to(room)


def test_an_unknown_gh_value_is_refused(tmp_path):
    with pytest.raises(ValueError):
        _env(_room(tmp_path, None, gh="person"))


def test_real_gh_is_signed_out_when_off(tmp_path, monkeypatch):
    gh = shutil.which("gh")
    if gh is None:
        pytest.skip("gh not installed")
    assert Path(gh).parent.parts[-2:] != ("port", "bin"), gh
    monkeypatch.delenv("GH_TOKEN", raising=False)
    env = _env(_room(tmp_path, None, gh="off"))
    assert shutil.which("gh", path=env["PATH"]) == gh
    proc = subprocess.run([gh, "auth", "status"], env=env, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "not logged" in (proc.stdout + proc.stderr).lower()


def _fake_gh(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text('#!/bin/sh\nprintf "%s\\n" "$GH_TOKEN"\n')
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + ":/usr/bin:/bin")
    return gh


def _call_gh(env):
    return subprocess.run(["gh"], env=env, capture_output=True, text=True, timeout=30)


def test_no_real_gh_logs_and_does_not_make_a_shim(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "missing"))
    monkeypatch.setenv("GH_TOKEN", "machine-token")
    room = _room(tmp_path, "home-token")
    env = _env(room)
    assert env["GH_TOKEN"] == "home-token"
    assert not (room / "port" / "bin" / "gh").exists()
    assert "gh not found" in (room.parent.parent / "loom" / "loom.log").read_text()


@pytest.mark.parametrize("source", ["file", "command"])
def test_failed_or_empty_source_never_calls_real_gh(tmp_path, monkeypatch, source):
    real = _fake_gh(tmp_path, monkeypatch)
    called = tmp_path / "called"
    real.write_text(f'#!/bin/sh\ntouch "{called}"\n')
    room = _room(tmp_path, "")
    if source == "command":
        (room.parent.parent / "loom" / "config.toml").write_text(
            'forge_token = "command: echo leaked-token >&2; exit 7"\n')
    proc = _call_gh(_env(room))
    assert proc.returncode == 1
    assert not called.exists()
    assert "forge_token source" in proc.stderr
    assert "leaked-token" not in proc.stderr + proc.stdout


def test_command_gh_source_uses_real_gh_without_recursion(tmp_path, monkeypatch):
    real = _fake_gh(tmp_path, monkeypatch)
    real.write_text('#!/bin/sh\nif [ "$1" = auth ]; then echo login-token; else echo "$GH_TOKEN"; fi\n')
    room = _room(tmp_path, None)
    (room.parent.parent / "loom" / "config.toml").write_text(
        'forge_token = "command: gh auth token"\n')
    assert _call_gh(_env(room)).stdout == "login-token\n"


@pytest.mark.parametrize("variable", ["GH_TOKEN", "CUSTOM_TOKEN"])
def test_env_source_is_available_to_shim(tmp_path, monkeypatch, variable):
    _fake_gh(tmp_path, monkeypatch)
    monkeypatch.setenv(variable, "source-token")
    room = _room(tmp_path, None)
    (room.parent.parent / "loom" / "config.toml").write_text(
        f'forge_token = "env: {variable}"\n')
    assert _call_gh(_env(room)).stdout == "source-token\n"


@pytest.mark.parametrize("mode,token,expected", [
    ("auto", "home-token", "home-token"),
    ("auto", "", ""),
    ("off", "home-token", ""),
])
def test_login_shell_bypassing_shim_keeps_room_credentials(
    tmp_path, monkeypatch, mode, token, expected,
):
    _fake_gh(tmp_path, monkeypatch)
    monkeypatch.setenv("GH_CONFIG_DIR", str(tmp_path / "owner-config"))
    for variable in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(variable, "owner-token")
    room = _room(tmp_path, token, gh=mode)
    if token == "":
        (tmp_path / "forge.token").unlink()
    env = _env(room)
    # Model a login profile putting another gh ahead of the shim. The probe
    # deliberately bypasses the refreshing shim, like /opt/homebrew/bin/gh.
    bypass = tmp_path / "profile-bin"
    bypass.mkdir()
    gh = bypass / "gh"
    gh.write_text('#!/bin/sh\nprintf "%s\\n" "$GH_CONFIG_DIR" "${GH_TOKEN-}" "${GITHUB_TOKEN-}" "${GH_ENTERPRISE_TOKEN-}" "${GITHUB_ENTERPRISE_TOKEN-}"\n')
    gh.chmod(0o755)
    shell = shutil.which("zsh")
    if shell is None:
        pytest.skip("zsh not installed")
    proc = subprocess.run(
        [shell, "-lc", 'export PATH="$PROBE_BIN:$PATH"; gh'],
        env={**env, "PROBE_BIN": str(bypass)}, capture_output=True, text=True,
        timeout=5,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [str(room / "port" / "gh"), expected, "", "", ""]
    assert list((room / "port" / "gh").iterdir()) == []


@pytest.mark.parametrize("args", [
    # The stand-in judges nothing since threads/judged-acts: the mark does, at the hook and the doors.
    ["repo", "delete", "o/r", "--yes"],
    ["api", "-X", "DELETE", "repos/o/r"],
    ["auth", "token"],
    ["api", "-X", "DELETE", "repos/o/r/git/refs/heads/x"],
    ["api", "-X", "DELETE", "repos/o/r/issues/comments/1"],
    ["api", "repos/o/r"],
    ["repo", "view", "o/r"],
])
def test_the_shim_passes_every_other_call(tmp_path, monkeypatch, args):
    _fake_gh(tmp_path, monkeypatch)
    proc = subprocess.run(["gh", *args], env=_env(_room(tmp_path, "home-token")),
                          capture_output=True, text=True, timeout=30)
    assert (proc.returncode, proc.stdout) == (0, "home-token\n")


def test_a_bodys_scratch_is_its_room(tmp_path):
    room = _room(tmp_path, None)
    env = _env(room)
    out = subprocess.run([sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"],
                         env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert Path(out).resolve() == (room / "tmp").resolve()


_OLD_STAND_IN = """#!/bin/sh
_brnrd_limb=$(python3 -I -c 'from brr.loom.runtime.limbs import main' 2>&1) || { echo "$_brnrd_limb" >&2; exit 1; }
"""


def _boot_on_old_code(tmp_path, monkeypatch, token):
    """A body booted before a re-exec: its env leads with port/bin, whose gh is the old shape."""
    _fake_gh(tmp_path, monkeypatch)
    room = _room(tmp_path, token)
    env = _env(room)
    shim = room / "port" / "bin" / "gh"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text(_OLD_STAND_IN)
    shim.chmod(0o700)
    env["PATH"] = str(shim.parent) + ":" + env["PATH"]
    assert "ModuleNotFoundError" in _call_gh(env).stderr
    return room, env


def test_loom_start_rewrites_a_stale_stand_in_for_a_running_body(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import Home, _refresh_stand_ins
    room, env = _boot_on_old_code(tmp_path, monkeypatch, "home-token")
    _refresh_stand_ins(Home(room.parent.parent))
    proc = _call_gh(env)
    assert (proc.returncode, proc.stdout) == (0, "home-token\n"), proc.stderr


def test_loom_start_removes_a_stand_in_this_code_would_not_write(tmp_path, monkeypatch):
    from brr.loom.runtime.loom import Home, _refresh_stand_ins
    room, env = _boot_on_old_code(tmp_path, monkeypatch, "home-token")
    (room.parent.parent / "loom" / "config.toml").write_text('name = "t"\n')
    monkeypatch.setenv("GH_TOKEN", "machine-token")
    env["GH_TOKEN"] = "machine-token"
    _refresh_stand_ins(Home(room.parent.parent))
    assert not (room / "port" / "bin" / "gh").exists()
    assert _call_gh(env).stdout == "machine-token\n"
