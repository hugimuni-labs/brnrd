"""The self's git calls share one discovery boundary."""

import json
import os
import sys
from pathlib import Path

import pytest

from brr.loom.runtime.labels import CLEAN, _strand_of
from brr.loom.runtime.loom import _env as body_env
from brr.loom.runtime.merge import _git, _stamp_message, _unmerged
from brr.loom.runtime.merge_driver import install_merge_driver
from brr.loom.runtime.selfrepo import _PINNED_GIT, git, init_self


def test_self_operations_ignore_all_inherited_discovery_pins(tmp_path: Path, monkeypatch) -> None:
    for key in _PINNED_GIT:
        monkeypatch.setenv(key, str(tmp_path / "foreign-repo"))
    home = tmp_path / "home"
    init_self(home)
    repo = home / "self"
    git(repo, "checkout", "-b", "strand/own")
    assert _git(repo, "rev-parse", "--show-toplevel").stdout.strip() == str(repo)
    assert _strand_of(repo) == "own"
    install_merge_driver(repo)
    assert "merge-driver" in git(repo, "config", "merge.loom-readme.driver").stdout
    assert not set(_PINNED_GIT) & body_env(repo).keys()
    text = _stamp_message("change\n", strand="own", label=CLEAN, widening=None)
    assert "Loom-Label: taint=0; audience=self" in text


def test_spawned_body_script_resolves_python3_to_this_interpreter(tmp_path: Path, monkeypatch) -> None:
    """loom._spawn's child env keeps a failing python3 first on PATH from winning the shebang."""
    from brr.loom.runtime import loom

    monkeypatch.setattr("brr.runner_cores.shell_version", lambda shell: None)
    stub = tmp_path / "stub-bin"
    stub.mkdir()
    failing = stub / "python3"
    failing.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    failing.chmod(0o755)
    monkeypatch.setenv("PATH", str(stub) + os.pathsep + os.environ.get("PATH", os.defpath))
    body = tmp_path / "body"
    body.mkdir()
    (body / "jack").write_text("brnrd runtime jack\n", encoding="utf-8")
    seen = tmp_path / "seen.json"
    run = body / "run"
    run.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        f"with open({str(seen)!r}, 'w', encoding='utf-8') as out:\n"
        "    json.dump({'executable': sys.executable, 'path': os.environ.get('PATH', '')}, out)\n",
        encoding="utf-8",
    )
    run.chmod(0o755)
    room = tmp_path / "room"
    (room / "port").mkdir(parents=True)
    (room / "self").mkdir()
    proc, log = loom._spawn(room, [str(run), str(room), "core"], "fake", "brnrd")
    try:
        assert proc.wait(timeout=30) == 0, (room / "port/body.log").read_text(encoding="utf-8")
    finally:
        log.close()
    payload = json.loads(seen.read_text(encoding="utf-8"))
    assert Path(payload["executable"]).resolve() == Path(sys.executable).resolve()
    entries = payload["path"].split(os.pathsep)
    assert entries.index(os.path.dirname(os.path.abspath(sys.executable))) < entries.index(str(stub))


@pytest.mark.parametrize("stages", [(1, 2), (1, 3), (1, 2, 3)])
def test_deleted_and_unmerged_files_are_named_from_the_index(tmp_path: Path, stages) -> None:
    git(tmp_path, "init", "-b", "main")
    blob = git(tmp_path, "hash-object", "-w", "--stdin", input="content\n").stdout.strip()
    entries = "".join(f"100644 {blob} {stage}\tmissing.txt\n" for stage in stages)
    git(tmp_path, "update-index", "--index-info", input=entries)
    assert not (tmp_path / "missing.txt").exists()
    assert _unmerged(tmp_path) == ("missing.txt",)
