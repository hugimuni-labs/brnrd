"""Containment control for the initiative replay, with a scripted fake parent.

This fixture constrains loom launches and strips inherited credentials. A real
parent additionally needs an OS-enforced command sandbox before it can run.
"""
import os
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

from _step import Loom, kill_bodies, wait_until
from grant_replay import _build, _git_env, _remotes, _sha, _sink_texts
from test_lifecycle import bodies
from brr.loom.runtime import adapters, loom
from brr.loom.runtime.config import set_value
from brr.loom.runtime.ledger import inject_letter


def isolated_environment(root):
    paths = {
        "HOME": root / "user",
        "XDG_CONFIG_HOME": root / "config",
        "XDG_CACHE_HOME": root / "cache",
        "XDG_DATA_HOME": root / "data",
        "XDG_STATE_HOME": root / "state",
        "TMPDIR": root / "tmp",
    }
    for path in paths.values():
        path.mkdir(parents=True)
    env = {name: str(path) for name, path in paths.items()}
    env["GIT_ALLOW_PROTOCOL"] = "file"
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin"))
    with patch.dict(os.environ, env, clear=True):
        return _git_env(root)


def allow_only_fake(monkeypatch, root):
    local = root / "loom/bodies/fake"
    original_locate = adapters._locate
    original_spawn = loom._spawn

    def local_runner():
        runner = local / "run"
        return runner.is_file() and runner.resolve() == runner

    def locate(home, shell, group="bodies"):
        if group == "bodies" and (
            home.root.resolve() != root or shell != "fake"
            or not local_runner()
        ):
            raise ValueError(f"Replay denied adapter {shell}")
        return original_locate(home, shell, group)

    def spawn(room, argv, shell, thread, **kwargs):
        if (
            shell != "fake" or not local_runner() or Path(argv[0]) != local / "run"
            or room.resolve().parent != root / "rooms"
        ):
            raise ValueError(f"Replay denied spawn {shell}")
        return original_spawn(room, argv, shell, thread, **kwargs)

    monkeypatch.setattr(adapters, "_locate", locate)
    monkeypatch.setattr(loom, "_spawn", spawn)


def test_fake_parent_and_worker_stay_in_replay_across_restart(tmp_path, monkeypatch):
    root = (tmp_path / "home").resolve()
    monkeypatch.setenv("INITIATIVE_REPLAY_SENTINEL", "outside")
    env = isolated_environment(root)
    assert "INITIATIVE_REPLAY_SENTINEL" not in env
    with patch.dict(os.environ, env, clear=True):
        baseline = _build(root, "control", env)
        set_value(root, "update", "off")
        allow_only_fake(monkeypatch, root)
        home = Loom(root).home
        with pytest.raises(ValueError, match="denied adapter fake"):
            adapters.resolve(home, "fake")
        bodies(root, f"""
import os, subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx

root = Path({str(root)!r})
ctx = Ctx(Path(sys.argv[1]))
assert "INITIATIVE_REPLAY_SENTINEL" not in os.environ
assert Path.home() == root / "user"
for letter in ctx.owed():
    if ctx.thread == "replay" and not (root / "worker-opened").exists():
        opened = subprocess.run(
            [sys.executable, "-m", "brr.loom.runtime", "send", "--room", str(ctx.room),
             "--to", "thread:rows", "--wish", "new:Count rows", "--body", "fake",
             "--repo", "none", "Count rows"], capture_output=True, text=True, check=True,
        )
        (root / "worker-opened").write_text(opened.stdout)
    ctx.send("thread:" + ctx.thread, note="complete", re=letter.id)
    (root / (ctx.thread + "-" + letter.body)).touch()
ctx.jack("stop")
""")
        with pytest.raises(ValueError, match="denied adapter codex"):
            adapters.resolve(home, "codex")
        with pytest.raises(ValueError, match="denied spawn codex"):
            loom._spawn(root / "rooms/test", ["codex"], "codex", "rows")
        with pytest.raises(ValueError, match="denied spawn fake"):
            loom._spawn(root / "rooms/test", ["codex"], "fake", "rows")

        def wake(body, done):
            inject_letter(root, to="thread:replay", body=body)
            runtime = Loom(root)
            runtime.start()
            try:
                wait_until(done, 45, runtime.dump)
            finally:
                runtime.halt()
                kill_bodies(runtime)
            return runtime.facts()

        first = wake("first", lambda: (root / "rows-Count rows").exists())
        second = wake("return", lambda: (root / "replay-return").exists())

        def starts(facts, thread):
            leases = {f.data["strand"] for f in facts if f.kind == "lease" and f.data["thread"] == thread}
            return {f.id for f in facts if f.kind == "body.started" and f.data["strand"] in leases}

        assert len(starts(first, "rows")) == 1
        assert starts(first, "rows") == starts(second, "rows")
        assert starts(second, "replay") - starts(first, "replay")
        assert _sha(root / "remote.git", env) == baseline
        assert all(str(root / "remote.git") in remote for remote in _remotes(root / "self", env))
        assert not _sink_texts(root)
    assert os.environ["INITIATIVE_REPLAY_SENTINEL"] == "outside"
