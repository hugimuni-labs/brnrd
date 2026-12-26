"""Puts this directory on the path so the suite can share ``_step``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


import os
import pytest


@pytest.fixture(autouse=True)
def subprocess_tree(monkeypatch):
    """Product CLI subprocesses must run this tree, including in a worktree."""
    src = str(Path(__file__).resolve().parents[2] / 'src')
    prior = os.environ.get('PYTHONPATH', '')
    monkeypatch.setenv('PYTHONPATH', src + (os.pathsep + prior if prior else ''))


@pytest.fixture(autouse=True)
def no_link_fetch(monkeypatch):
    """A url: delivery fetches its link (verify.reach); in-process, no test
    reaches the network. A test that wants an answer sets its own."""
    from brr.loom.runtime import verify
    monkeypatch.setattr(verify, "reach", lambda url: 200)


@pytest.fixture(autouse=True)
def isolate_gh_login(monkeypatch, tmp_path_factory):
    """No test loom sees this machine's gh login: a loom start sets an unset
    forge_token to ``gh auth token`` when gh answers (gates.converge). An
    empty GH_CONFIG_DIR is not enough on macOS, where gh reads the keychain,
    so a signed-out gh goes first on PATH. A test that wants a signed-in gh
    puts its own fake ahead of it."""
    bin_dir = tmp_path_factory.mktemp("gh-signed-out")
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/sh\necho 'gh: not logged in (test)' >&2\nexit 4\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', os.defpath)}")
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def reap_bodies(tmp_path):
    """A body outlives its loom by design, so a test's loom halting leaves it
    running. Kill every body still holding its room under this test's tmp_path;
    the room's flock proves the recorded pid is still that body."""
    yield
    import signal
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import read_facts
    from brr.loom.runtime.loom import body_alive
    for room in tmp_path.glob("**/rooms/*"):
        if not body_alive(room):
            continue
        try:
            facts = read_facts(Home(room.parent.parent))
        except Exception:
            continue
        pids = {f.data.get("pid") for f in facts
                if f.kind == "body.started" and f.data.get("strand") == room.name}
        # A test that holds the room's lock itself records pid 0; killpg(0)
        # is the runner's own group, and a failed assertion then left no report.
        for pid in (pid for pid in pids if isinstance(pid, int) and pid > 0):
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


@pytest.fixture(autouse=True)
def _private_jack_clock(monkeypatch):
    """jack gets its own copy of `time` for each test.

    Tests drive the stop hook's clock with `monkeypatch.setattr(jack.time,
    "sleep", ...)`. `jack.time` is the shared module, so that patched every
    thread's sleep: under xdist a thread a previous test left running ticked
    a fake clock to 138 s (ci-speed, 2026-10-28, run 40772067022).
    """
    import time
    import types

    from brr.loom.runtime import jack

    clock = types.ModuleType("time")
    clock.__dict__.update(time.__dict__)
    monkeypatch.setattr(jack, "time", clock)


@pytest.fixture(autouse=True)
def isolate_person_names():
    from brr.loom.runtime import person_names
    person_names._CACHE.clear()
    yield
    person_names._CACHE.clear()


@pytest.fixture(autouse=True)
def isolate_preferences_cache():
    from brr.loom.runtime.adapters import _checked_preferences
    _checked_preferences.cache_clear()
    yield
    _checked_preferences.cache_clear()


@pytest.fixture(autouse=True)
def isolate_connector_ownership_cache():
    from brr.loom.runtime.connector_ownership import _binding, _migration
    _binding.cache_clear()
    _migration.cache_clear()
    yield
    _binding.cache_clear()
    _migration.cache_clear()


@pytest.fixture(autouse=True)
def no_test_host_lookup(monkeypatch):
    """A ``*.test`` host is a stand-in's address, never a machine (RFC 2606): a lookup of one means a call went
    past its stand-in to the real network, where it fails or passes by the resolver's luck. The lookup raises
    at once, and the test that made it fails, even when the call was on a loom thread that swallowed the error."""
    import socket
    real, seen = socket.getaddrinfo, []

    def lookup(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name.rstrip(".").endswith(".test"):
            seen.append(name)
            raise socket.gaierror(socket.EAI_NONAME, f"{name}: a .test host reached the network (no stand-in)")
        return real(host, *args, **kwargs)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    yield
    assert not seen, f"looked up {sorted(set(seen))}: a call went past its stand-in to the network"
