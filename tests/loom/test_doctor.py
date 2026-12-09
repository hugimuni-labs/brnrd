"""`brnrd doctor` names every brnrd and the one a new terminal runs; the start check says it once a day.

Each test builds a person's machine under tmp: the installer's shim, an old uv tool install that
shadows it, and a login shell that answers ``command -v brnrd`` as zsh would from ``.zshrc``."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from brr import cli
from brr.loom.runtime import doctor, service


def _exe(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root, data = home / ".brnrd", home / ".local" / "share"
    for name, value in (("HOME", home), ("BRNRD_ROOT", root), ("XDG_DATA_HOME", data)):
        monkeypatch.setenv(name, str(value))
    for name in ("PIPX_HOME", "UV_TOOL_DIR"):
        monkeypatch.delenv(name, raising=False)
    shim = _exe(root / "bin" / "brnrd", "#!/bin/sh\n")
    (root / "launcher-source").write_text(json.dumps({"source": str(doctor._this_source())}))
    tool = data / "uv" / "tools" / "brnrd"
    (tool / "pyvenv.cfg").parent.mkdir(parents=True)
    (tool / "pyvenv.cfg").write_text("")
    (tool / "lib" / "python3.12" / "site-packages" / "brnrd-0.8.0.dist-info").mkdir(parents=True)
    old = _exe(tool / "bin" / "brnrd", "#!/bin/sh\n")
    shell = _exe(tmp_path / "zsh", f"#!/bin/sh\necho 'welcome'\necho {old}\n")
    monkeypatch.setenv("SHELL", str(shell))
    monkeypatch.setenv("PATH", os.pathsep.join([str(old.parent), str(shim.parent), "/usr/bin", "/bin"]))
    monkeypatch.setattr(service, "_installed_home", lambda *a: None)
    return dict(home=home, shim=shim, tool=tool, old=old, shell=shell)


def run(*argv) -> int:
    try:
        cli.main(["doctor", *argv])
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def test_doctor_names_the_install_a_new_terminal_runs(machine, capsys):
    assert run() == 1
    out = capsys.readouterr().out
    assert f"a new login shell runs: {machine['old']}" in out
    assert f"uv tool install: {machine['tool']} (0.8.0)" in out
    assert f"a shell runs {machine['old']}, not {machine['shim']}" in out
    assert "to remove it: uv tool uninstall brnrd" in out
    assert "no shell profile adds" in out
    assert machine["tool"].is_dir()  # named, never deleted


def test_a_clean_machine_reads_ok(machine, monkeypatch, capsys):
    import shutil
    shutil.rmtree(machine["tool"])
    machine["shell"].write_text(f"#!/bin/sh\necho {machine['shim']}\n")
    monkeypatch.setenv("PATH", os.pathsep.join([str(machine["shim"].parent), "/usr/bin", "/bin"]))
    (machine["home"] / ".zshrc").write_text('export PATH="$HOME/.brnrd/bin:$PATH"\n')
    assert run() == 0
    assert "ok: one brnrd" in capsys.readouterr().out


def test_fix_writes_the_path_line_with_uv_and_deletes_nothing(machine, monkeypatch, tmp_path, capsys):
    record = tmp_path / "uv-called"
    uv = _exe(tmp_path / "bin" / "uv", f'#!/bin/sh\necho "$@ $UV_TOOL_BIN_DIR" > {record}\n')
    monkeypatch.setenv("PATH", os.pathsep.join([str(uv.parent), os.environ["PATH"]]))
    assert run("--fix") == 0
    assert record.read_text().strip() == f"tool update-shell {machine['shim'].parent}"
    assert machine["tool"].is_dir()


def test_the_start_check_says_it_once_a_day(machine, monkeypatch, capsys):
    monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)
    line = doctor.shadow_line()
    assert f"brnrd on your PATH is {machine['old']}" in line and "brnrd doctor" in line
    doctor.warn_shadow(now=1000.0)
    assert capsys.readouterr().err.strip() == line
    doctor.warn_shadow(now=1000.0 + 3600)
    assert capsys.readouterr().err == ""
    doctor.warn_shadow(now=1000.0 + 90000)
    assert capsys.readouterr().err.strip() == line


def test_the_start_check_names_a_service_on_another_checkout(machine, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", os.pathsep.join([str(machine["shim"].parent), "/usr/bin", "/bin"]))
    (machine["home"] / ".brnrd" / "launcher-source").write_text(json.dumps({"source": str(tmp_path / "other")}))
    assert f"the loom service runs {tmp_path / 'other'}" in doctor.shadow_line()


def test_the_start_check_is_silent_off_a_terminal(machine, capsys):
    doctor.warn_shadow()  # pytest's stderr is no terminal
    assert capsys.readouterr().err == ""
