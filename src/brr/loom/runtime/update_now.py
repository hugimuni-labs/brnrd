"""``brnrd update``: move this install's checkout to its newest green target now, from a terminal.

It needs no running loom, no open offer and no cloud key. Every step is the loom's own updater
(update.py): its source (dev follows main, stable the newest release tag), its CI judgment, its merge,
its dependency reinstall, its tree check and its rollback. Two things are added for a person at a
terminal. CI is read with the first credential that answers: the home's forge token, this machine's
gh login, or none (the upstream repository is public; GitHub answers its check runs to anyone,
60 requests an hour). Once the checkout has moved, the installer refreshes the interpreter and the
loom service, as rerunning ``install.sh`` by hand does.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
from pathlib import Path

from . import update
from .update import Held, Refused

FOLLOWS = {"dev": "follows main", "stable": "follows releases"}


def version(root: Path) -> str:
    """``0.9.0 at 4f898418``: the version the checkout's own source declares, and its commit."""
    try:
        text = (root / "src" / "brr" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        text = ""
    found = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    head = update.git(root, "rev-parse", "HEAD").stdout.strip()
    return f"{found.group(1) if found else '?'} at {head[:8]}"


def ci_reader(config, refused: bool) -> tuple[update.GitHubChecks, str]:
    """The CI reader and the credential it uses: the home's forge token unless brnrd.dev refused
    its key, else this machine's gh login, else no token at all."""
    from .config import ConfigError, resolve_secret
    if config is not None and config.forge_token and not refused:
        try:
            return update.GitHubChecks(None, token=resolve_secret(config.forge_token)), "the home's forge token"
        except ConfigError as exc:
            print(f"the home's forge token failed ({exc}); reading CI another way", file=sys.stderr)
    if shutil.which("gh"):
        try:
            gh = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20,
                                stdin=subprocess.DEVNULL)
            if gh.returncode == 0 and gh.stdout.strip():
                return update.GitHubChecks(None, token=gh.stdout.strip()), "this machine's gh login"
        except (OSError, subprocess.SubprocessError):
            pass
    return update.GitHubChecks(None, token=""), "no token (GitHub's public API)"


def _home(flag):
    """The home and its config when there is one; ``brnrd update`` runs on a machine without."""
    from .config import load_config
    from .home import Home, is_home, resolve_home
    try:
        root, _ = resolve_home(flag)
    except SystemExit:
        return None, None
    if not is_home(root):
        if flag is not None:
            raise Refused(f"{root} is not a loom home")
        return None, None
    return Home(root), load_config(root)


def refresh(root: Path) -> None:
    """The installer's refresh, after the checkout moved: a new interpreter, ``current`` and the
    service moved onto it, the old environment kept. A checkout run from its own environment (a
    developer's) has no installer layout; its installed loom service is restarted instead."""
    from . import entry, service
    from .install_checkout import managed_source
    if managed_source(root):
        env = {**os.environ, "BRNRD_DEV_DIR": str(root), "BRNRD_ROOT": str(entry.root()),
               "BRNRD_INSTALL_THEN": "setup",
               # The login-shell probe reads rc files that can wait; brnrd doctor says the same.
               "BRNRD_SHELL_CHECK": "skip"}
        env.pop("PYTHONPATH", None)
        print("refreshing the interpreter and the loom service: docs/public/install.sh", flush=True)
        subprocess.run(["sh", str(root / "docs" / "public" / "install.sh")], env=env, check=True,
                       stdin=subprocess.DEVNULL, timeout=900)
        return
    if service._installed_home(None, None) is not None:
        print("restarting the loom service", flush=True)
        if service.main(["restart"]):
            raise RuntimeError("brnrd loom restart failed")
        return
    print("no loom service installed: a loom started by hand loads this at its next start")


def _restore(source, root: Path, before: str, changed: bool) -> None:
    from .launcher import reinstall
    source._git("reset", "--hard", before)
    if changed:
        reinstall(root, sys.executable)


def run(flag=None) -> int:
    from .gates import REFUSED, key_refused
    from .launcher import dependencies, reinstall
    from .receipts import source_root
    root = source_root()
    if not (root / ".git").exists():
        raise Refused(f"this brnrd runs from {root}, which is not a git checkout; the curl installer "
                      "replaces it with one that updates: curl -fsSL https://brnrd.dev/install | sh")
    home, config = _home(flag)
    mode = config.update if config is not None and config.update in update.SOURCES else update.checkout_mode(root)
    if mode not in update.SOURCES:
        raise Refused(f"{root} has no update source")
    refused = home is not None and key_refused(home.root, config)
    if refused:
        print(f"warning: {REFUSED}. brnrd update reads CI without it.", file=sys.stderr)
    forge, how = ci_reader(config, refused)
    source = update.SOURCES[mode](root, forge)
    source.describe = False
    if why := source.refusal():
        raise Refused(why)
    before = version(root)
    print(f"brnrd {before} ({FOLLOWS[mode]}, {root})", flush=True)
    with update.checkout_lock(root):
        found = source.poll()
        name, tip = update.SEEN.get("name") or "main", str(update.SEEN.get("tip") or "")
        head = source._git("rev-parse", "HEAD")
        if isinstance(found, Held):
            raise Refused(f"{name} {found.tip[:8]} is red on {found.check}; staying on {found.head[:8]}")
        if found is None:
            if not tip or source._ancestor(tip, head):
                print(f"up to date: {name} {tip[:8]} is already in this checkout")
                return 0
            raise Refused(f"{name} {tip[:8]} has not passed CI yet (read with {how}); nothing moved. "
                          "Run brnrd update again once it is green.")
        print(f"{name} {found.new[:8]} is green (CI read with {how}); merging", flush=True)
        old, how_merged, own = source.apply(found)
        changed = dependencies(root, old, source._git("rev-parse", "HEAD"))
        try:
            if changed:
                reinstall(root, sys.executable)
            update.check_tree(root, home)
        except BaseException:
            _restore(source, root, old, changed)
            raise
    # Outside the lock: the service's launcher takes the same lock at start.
    try:
        refresh(root)
    except (Exception, SystemExit) as exc:
        with update.checkout_lock(root):
            _restore(source, root, old, changed)
        from .install_checkout import managed_source
        down = "" if managed_source(root) else "; the loom service may be stopped: brnrd loom start"
        raise Refused(f"refresh failed ({exc}); checkout restored to {old[:8]}{down}") from exc
    print(f"brnrd {before} → {version(root)} ({how_merged} over {own} own commits)")
    return 0


def rate_limited(exc: urllib.error.HTTPError) -> str:
    """GitHub's rate limit in plain words, or ``""`` when this refusal is something else."""
    headers = exc.headers or {}
    if not (exc.code == 429 or (exc.code == 403 and (headers.get("X-RateLimit-Remaining") == "0"
                                                     or headers.get("Retry-After")))):
        return ""
    when = "in an hour"
    try:
        if headers.get("X-RateLimit-Reset"):
            when = "after " + time.strftime("%H:%MZ", time.gmtime(int(headers["X-RateLimit-Reset"])))
        elif headers.get("Retry-After"):
            when = f"in {int(headers['Retry-After'])} seconds"
    except ValueError:
        pass
    return (f"GitHub rate-limited the CI read (HTTP {exc.code}); nothing moved. Sign in with "
            f"`gh auth login` (5000 requests an hour), or run brnrd update again {when}.")


def main(argv=None) -> int:
    from .config import ConfigError
    parser = argparse.ArgumentParser(
        prog="brnrd update",
        description="Move this install to its newest green main (or release, with update = stable), "
                    "then refresh the interpreter and the loom service. Needs no running loom and no cloud key.")
    parser.add_argument("--home", help="the loom home whose config and forge token to use")
    args = parser.parse_args(argv)
    try:
        return run(args.home)
    except urllib.error.HTTPError as exc:
        print(f"brnrd update: {rate_limited(exc) or exc}", file=sys.stderr)
        return 1
    except (Refused, subprocess.SubprocessError, OSError, ConfigError, RuntimeError) as exc:
        print(f"brnrd update: {exc}", file=sys.stderr)
        return 1
