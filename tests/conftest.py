"""Shared pytest fixtures.

Kept deliberately small: most tests build their own tmp repos via
``_helpers``. The one cross-cutting concern is keeping the daemon's
account-scoped store out of the developer's real home.
"""

import os
from pathlib import Path

import pytest

from brr import gitops


@pytest.fixture(autouse=True)
def _hermetic_config_dir(tmp_path_factory, monkeypatch):
    """Keep XDG config lookups (the key tank's default key file) out of the developer's home."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.getbasetemp() / "xdg-config"))


@pytest.fixture(autouse=True)
def _hermetic_git_env(tmp_path_factory, monkeypatch):
    """Pin git's ambient environment — machine-independence *and* containment.

    Three jobs, and reading this fixture as only the first is what let #746
    happen, or #1264 after it.

    **Machine-independence.** CI runners have no git identity at all (``git
    commit`` fails, which surfaces downstream as a misleading "src refspec
    HEAD does not match any" push error in code that commits, e.g.
    ``home_link``), while a developer's global config can carry commit
    signing, ``core.hooksPath``, or a non-``main`` ``init.defaultBranch`` —
    any of which changes test behavior invisibly. Point
    ``GIT_CONFIG_GLOBAL`` at a known minimal config and drop the system
    config entirely. Repo-local config written by ``_helpers.init_git_repo``
    still wins where tests set it.

    **Containment.** ``GIT_DIR``/``GIT_WORK_TREE`` outrank *every* cwd-based
    discovery mechanism — ``cwd=``, ``-C <path>``, an absolute pathspec — so
    a process that inherits them addresses the pinned tree no matter which
    repository it names. #703 pins both into a worker run's environment on
    purpose (``daemon._child_git_pin``), and a worker that runs this suite
    inherits them: the ~319 ``["git", …]`` call sites under ``tests/`` then
    ``git init`` and ``git config`` into the *shared* host checkout rather
    than into their own tmpdir. That is #746 — a test's
    ``[user] Test/test@example.com`` and a stray ``init`` commit landed in
    the maintainer's live repository, and separately a ``core.worktree``
    write repointed it for fifteen minutes while every command exited 0.

    **Identity.** ``GIT_AUTHOR_*``/``GIT_COMMITTER_*`` resolve *before* any
    ``-c user.name=``/``-c user.email=`` a call site passes, exactly the way
    ``GIT_DIR``/``GIT_WORK_TREE`` outrank ``cwd=``/``-C`` above — same
    precedence shape, different axis (who committed, not which tree).
    ``daemon.py``'s worker env pins these four unconditionally for *every*
    strand and resident run (#1135/#1251, so a run's own commits land
    authored as the bot), and a strand running this very suite inherits them
    the same way it inherits the discovery pair. Unscrubbed, that silently
    breaks any fixture asserting on committer identity — a strand-run
    ``test_derive_auto_squash_merge_requires_github_committer`` reds out
    because its ``-c user.email=noreply@github.com`` loses to the inherited
    bot email — for reasons that have nothing to do with the code under
    test (#1264).

    So this fixture is a boundary, not a convenience: the suite's git may
    only ever touch trees the suite itself built, authored as whatever
    identity the test itself set up. Dropped here rather than at each call
    site because the fixture is the one place it can be said once. Names
    come from :data:`gitops.DISCOVERY_OVERRIDE_VARS` (read by
    ``gitops.explicit_repo_env`` and ``cli._drop_inherited_git_pin``) and
    :data:`gitops.IDENTITY_OVERRIDE_VARS` (the same four names
    ``gitops.bot_identity_env`` sets), so there is one list of each concern
    in the project and not a third copy typed out here.
    """
    for var in (*gitops.DISCOVERY_OVERRIDE_VARS, *gitops.IDENTITY_OVERRIDE_VARS):
        monkeypatch.delenv(var, raising=False)
    cfg = tmp_path_factory.getbasetemp() / "gitconfig-hermetic"
    if not cfg.exists():
        cfg.write_text(
            "[user]\n"
            "\tname = brr tests\n"
            "\temail = tests@brr.invalid\n"
            "[init]\n"
            "\tdefaultBranch = main\n"
            "[commit]\n"
            "\tgpgsign = false\n",
            encoding="utf-8",
        )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    yield


# Set by the suite itself, before or after the strip below: the repo-root
# conftest.py at import, ``_isolate_account_state`` per test.
SUITE_OWN_ENV = ("BRNRD_LIMIT_FREE_REPOS", "BRNRD_LOOM_PASS", "BRNRD_LOOM_SOURCE", "BRNRD_ROOT")


def hosting_env(name: str) -> bool:
    """A variable the host of this pytest set: a body, a loom, a daemon run."""
    return (name.startswith(("BRNRD_", "BRR_", "LOOM_"))
            and name not in SUITE_OWN_ENV)


@pytest.fixture(autouse=True)
def _isolate_hosting_body(tmp_path_factory, monkeypatch):
    """A test starts as an operator on an empty machine, never as the body
    that runs pytest.

    A body runs this suite inside its room: ``BRNRD_ROOM`` names the room and
    so the real loom home (``<home>/rooms/<strand>``), ``BRNRD_HOME`` or the
    installed service name it outright, ``~/brnrd`` and the launchd/systemd
    unit under ``HOME`` name it without any variable, and the room's
    ``port/bin`` on PATH carries a gh shim that injects the room's forge
    credentials. Unstripped, a test that resolves "the home" resolves that
    one, and a disconnect-shaped call deletes its relay token: Sasha's
    resident ran the suite and lost ``loom/gates/cloud.json`` (2026-10-29,
    test-isolation). ``LOOM_*`` are the wake recipe's inputs: a body's
    ``LOOM_BUDGET_BYTES=32000`` let a 30 kB letter fit.

    Stripped by prefix, not by a list of names: the next home-resolving
    variable is one nobody listed. ``HOME`` goes to an empty per-test dir.
    Tests that need a body, a home or a user dir set them explicitly.
    """
    def room_bin(entry):
        path = Path(entry).resolve()
        return (path.name == "bin" and path.parent.name == "port"
                and path.parent.parent.parent.name == "rooms")

    path = os.environ.get("PATH", os.defpath)
    monkeypatch.setenv("PATH", os.pathsep.join(
        entry for entry in path.split(os.pathsep) if not room_bin(entry)))
    for name in tuple(os.environ):
        if hosting_env(name):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    yield


@pytest.fixture(autouse=True)
def _no_morning_pass(_isolate_hosting_body, monkeypatch):
    """A live test loop does not wake the home thread after the local hour.

    The morning pass defaults to 08:00 local. Without this, any test that
    ticks a loom past that hour starts an inbox body, and the failure moves
    with the clock. Tests that drive the pass delete ``BRNRD_LOOM_PASS``.
    Production leaves the variable unset; ``pass_hour`` is the switch there.
    """
    monkeypatch.setenv("BRNRD_LOOM_PASS", "off")


@pytest.fixture(autouse=True)
def _isolate_account_state(_isolate_hosting_body, tmp_path_factory, monkeypatch):
    """Redirect ``XDG_STATE_HOME`` at a per-test temp dir.

    The account context auto-creates a local-first store under
    ``XDG_STATE_HOME/brnrd`` (``~/.local/state/brnrd`` by default) whenever the
    daemon is started from a git worktree. Without isolation, full-daemon tests
    write into the developer's real home *and*, worse, read a stale registry
    left by a previous run — so one test's repo (e.g. this checkout as
    ``default_repo``) leaks into an unrelated test and event routing silently
    no-ops. Pointing ``XDG_STATE_HOME`` at a fresh temp dir per test makes the
    default account location pristine and disposable. Tests that set
    ``home.path`` explicitly are unaffected.
    """
    state_home = tmp_path_factory.mktemp("xdg-state")
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    # No test loom follows this checkout's main: its source is a folder, not a repo.
    monkeypatch.setenv("BRNRD_LOOM_SOURCE", str(state_home / "loom-source"))
    # The loom's entry shim and ``current`` link (loom/runtime/entry.py) the same way.
    monkeypatch.setenv("BRNRD_ROOT", str(tmp_path_factory.mktemp("brnrd-root")))
    yield


@pytest.fixture(autouse=True)
def _isolate_codex_home(tmp_path_factory, monkeypatch):
    """Point ``CODEX_HOME`` at an empty per-test dir.

    ``runner_cores._models_from_disk`` reads ``$CODEX_HOME/models_cache.json``
    as the codex model-discovery source. Without isolation, a developer's real
    ``~/.codex`` cache leaks host models into catalog/probe tests. Tests that
    exercise the disk probe clear ``probe_shell_models``'s ``lru_cache``
    themselves; clearing it here would force re-probing inside tests that fake
    ``subprocess.Popen`` and rely on the primed cache.
    """
    codex_home = tmp_path_factory.mktemp("codex-home")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    yield


@pytest.fixture(autouse=True)
def _no_codex_app_server_probe(monkeypatch):
    """Never spawn ``codex app-server`` from the unit suite (#315).

    ``codex_usage.probe_rate_limits`` shells out to a real Codex and makes a
    real backend call — correct in production (it is how an idle Codex reports
    quota at all), fatal in tests: it would make the suite depend on a
    logged-in Codex, add a second of latency per collector call, and give
    different answers on CI than on a maintainer's box. Patched to
    "unavailable", which is also the honest default for a machine with no
    Codex: collectors then degrade to the cached snapshot or the passive
    rollout read. Tests that mean to exercise the probe patch it back.
    """
    from brr import codex_usage

    real_probe = codex_usage.probe_rate_limits
    monkeypatch.setattr(codex_usage, "probe_rate_limits", lambda **kwargs: None)
    # Yielded so a test that *means* to exercise the real probe (its
    # never-raises contract) can reach past the patch for it.
    yield real_probe


@pytest.fixture(autouse=True)
def _no_claude_usage_pty_scrape(monkeypatch):
    """Never spawn a real ``claude /usage`` PTY scrape from the unit suite (#1552).

    ``claude_usage.capture_usage_raw`` shells out to a real Claude and drives
    its interactive TUI — correct in production, but fatal in tests on a
    maintainer's logged-in machine: every fresh test outbox can pay another
    multi-second scrape, while CI without Claude never exposes the cost.
    Patched to an empty screen so collectors take their normal unavailable
    path. Tests keep the parser, cache, and refresh machinery real and can
    patch this finer-grained seam when they mean to exercise probe behaviour.
    """
    from brr import claude_usage

    real_capture = claude_usage.capture_usage_raw
    monkeypatch.setattr(claude_usage, "capture_usage_raw", lambda **kwargs: b"")
    yield real_capture


@pytest.fixture(autouse=True)
def _no_grok_usage_pty_scrape(monkeypatch):
    """Unit tests must not make authenticated Grok billing requests."""
    from brr import grok_usage

    real_capture = grok_usage.capture_usage_raw
    monkeypatch.setattr(grok_usage, "capture_usage_raw", lambda **kwargs: b"")
    yield real_capture


@pytest.fixture(autouse=True)
def _no_real_power_assertion(monkeypatch):
    """Never spawn a real ``caffeinate``/``systemd-inhibit`` from the unit
    suite (#1485).

    ``invoke_runner`` starts a companion power-assertion process alongside
    every runner subprocess it launches, found via ``shutil.which``. On a
    real macOS (or systemd-inhibit-equipped Linux) dev/CI box that binary is
    often genuinely present, so an unpatched suite would spawn a real
    companion process per ``invoke_runner`` call -- and worse, land a
    *second* ``subprocess.Popen`` call through whatever fake a test
    installed, silently clobbering a ``captured["cmd"] = cmd``-shaped dict
    that assumed exactly one call. Delegates to the real ``shutil.which``
    for every other name, so real shell detection (``claude``, ``codex``,
    ...) is untouched. Tests exercising the power assertion itself
    (``TestPowerAssertion``) patch this back locally.
    """
    from brr import runner as runner_mod

    real_which = runner_mod.shutil.which

    def _which(name, *args, **kwargs):
        if name in ("caffeinate", "systemd-inhibit"):
            return None
        return real_which(name, *args, **kwargs)

    monkeypatch.setattr(runner_mod.shutil, "which", _which)
    yield


@pytest.fixture(autouse=True)
def _reset_dev_reload_image_fingerprint(monkeypatch):
    """Undo ``dev_reload.capture_image_fingerprint()``'s process-global write.

    ``daemon.start()`` calls ``reload_mod.capture_image_fingerprint()``
    unconditionally (not gated on ``dev_reload=True``), which sets the
    module globals ``dev_reload._IMAGE_FINGERPRINT`` /
    ``_IMAGE_CAPTURED_AT`` for the rest of the *process* — there is no
    per-test daemon instance to scope it to. Any test that calls
    ``daemon.start()`` in-process (``test_daemon.py``'s
    ``test_dev_reload_does_not_stall_concurrent_spawn_dispatch`` and
    ``test_dev_reload_does_not_hold_the_resident_seat_for_active_spawns``
    are the two that do today) leaves a real fingerprint behind, and
    ``test_boot_replay.py``'s snapshot tests embed
    ``dev_reload.image_fingerprint_digest()`` in the rendered prompt they
    diff against a golden file — so whichever test runs next flips the
    kernel's "daemon image: not tracked" line to "current · fp …" and
    fails on a snapshot mismatch that has nothing to do with its own
    behaviour (brnrd#1574). Reproduced with a fixed order/seed:
    ``pytest tests/test_daemon.py::test_dev_reload_does_not_stall_concurrent_spawn_dispatch
    tests/test_boot_replay.py::TestBootReplay::test_claude_snapshot -p no:randomly``
    (100% before this fixture; both pass after).

    ``monkeypatch.setattr`` records the pre-test value (``None``, unless a
    prior fixture already primed it) and restores exactly that value at
    teardown regardless of what the test under it writes in between — the
    same mechanism ``test_dev_reload.py``'s own tests use by hand
    (``dev_reload._IMAGE_FINGERPRINT = None``), applied once here so every
    test gets it, not only the ones that thought to ask.
    """
    from brr import dev_reload

    monkeypatch.setattr(dev_reload, "_IMAGE_FINGERPRINT", dev_reload._IMAGE_FINGERPRINT)
    monkeypatch.setattr(dev_reload, "_IMAGE_CAPTURED_AT", dev_reload._IMAGE_CAPTURED_AT)
    yield



@pytest.fixture(autouse=True)
def _reset_cloud_publishing_state_dir(monkeypatch):
    """Undo ``cloud.run_loop()``'s process-global ``_publishing_state_dir``.

    ``gates/cloud.py``'s ``run_loop`` sets ``global _publishing_state_dir``
    for the rest of the *process*; ``cloud_credentials._context()`` then
    resolves the GitHub credential pointer dir through it. Two
    ``test_cloud_gate.py`` tests in sequence — one that runs the loop
    (leaves the global at its tmp ``.brr``), then
    ``test_managed_publishing_credential_stays_in_memory`` (writes a real
    ``token``/``hosts.yml`` under whatever the global points at) — make every
    later no-arg ``runner.clean_runner_environ()`` take the pointer branch,
    so ``test_runner.py``'s ``…managed_app_token_without_leaking_marker``
    fails with ``KeyError: 'GH_TOKEN'`` only inside a full run
    (pytest-randomly shuffles the order; measured 2026-09-06 as the second
    red on an otherwise green gate). Reproduced with a fixed order:
    ``pytest tests/test_cloud_gate.py::test_run_loop_starts_dashboard_publish_thread
    tests/test_cloud_gate.py::test_managed_publishing_credential_stays_in_memory
    tests/test_runner.py::test_clean_runner_environ_uses_managed_app_token_without_leaking_marker
    -p no:randomly`` (fails before this fixture; passes after).

    Same mechanism as ``_reset_dev_reload_image_fingerprint`` above: record
    the pre-test value, restore it at teardown whatever the test wrote. The
    companion leak — ``cloud_credentials`` writing
    ``os.environ["BRNRD_MANAGED_GITHUB_TOKEN"]`` directly, which a
    ``monkeypatch.delenv(raising=False)`` on an absent var never records an
    undo for — is restored the same way.
    """
    from brr.gates import cloud

    monkeypatch.setattr(cloud, "_publishing_state_dir", cloud._publishing_state_dir)
    if "BRNRD_MANAGED_GITHUB_TOKEN" in os.environ:
        monkeypatch.setenv("BRNRD_MANAGED_GITHUB_TOKEN", os.environ["BRNRD_MANAGED_GITHUB_TOKEN"])
    else:
        monkeypatch.delenv("BRNRD_MANAGED_GITHUB_TOKEN", raising=False)
        # delenv on an absent var records no undo — snapshot by hand.
        yield
        os.environ.pop("BRNRD_MANAGED_GITHUB_TOKEN", None)
        return
    yield


@pytest.fixture(autouse=True)
def _reset_frame_tick():
    """Forget the frame tick ``tick.advance`` holds in process memory.

    ``brr.tick`` serves the loop's latest tick from a module global so the
    boundary path pays no I/O, and ``Run.transition`` stamps it with no home
    to read from. A test that advances (or runs the daemon loop) would
    otherwise leak its beat into every later ledger row under
    pytest-randomly's shuffle — the ``_publishing_state_dir`` class above.
    """
    from brr import tick

    tick._reset_for_tests()
    yield
    tick._reset_for_tests()
