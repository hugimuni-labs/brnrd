"""copilot (GitHub Copilot CLI) as a brnrd body: where its binary is and whether it is signed in.

The CLI installer puts the binary in ``~/.local/bin/copilot`` when run with
``PREFIX="$HOME/.local"``; it signs in with a personal GitHub account
(``copilot login``, browser/loopback or device code in headless) or the
``COPILOT_GITHUB_TOKEN`` environment variable. Headless runs use the cached
credentials from that sign-in. See https://github.com/github/copilot-cli and
``copilot --help`` (read 2026-12-17).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Mapping

#: The CLI install line, its page and the day it was read (github.com/github/copilot-cli README, 2026-12-17 11:46Z).
INSTALL = 'curl -fsSL https://gh.io/copilot-install | PREFIX="$HOME/.local" bash'
INSTALL_PAGE = "github.com/github/copilot-cli"
INSTALL_READ_DATE = "2026-12-17"


def find_binary() -> str | None:
    """The copilot CLI: ``BRNRD_COPILOT_BIN``, then ``~/.local/bin/copilot``, then PATH."""
    chosen = os.environ.get("BRNRD_COPILOT_BIN")
    if chosen:
        return chosen
    installed = Path.home() / ".local" / "bin" / "copilot"
    if installed.is_file():
        return str(installed)
    return shutil.which("copilot")


def binary() -> str:
    """The copilot CLI, or SystemExit when it is not installed."""
    found = find_binary()
    if not found:
        raise SystemExit("copilot binary not found (~/.local/bin/copilot)")
    return found


def probe_version(exe: str, env: dict | None = None) -> str:
    """What ``<exe> --version`` says (its first line), or the reason it could not be read."""
    try:
        probe = subprocess.run([exe, "--version"], capture_output=True, text=True, env=env, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc) or "unreadable version"
    lines = [line.strip() for line in (probe.stdout or probe.stderr or "").splitlines() if line.strip()]
    return lines[0] if lines else "no version"


def version_of(reported: str) -> str:
    """The numeric version in ``probe_version``'s output (``1.0.127``), or ``""``."""
    match = re.search(r"\d+\.\d+(?:\.\d+)?", reported or "")
    return match.group(0) if match else ""


def _config_path(env: Mapping[str, str]) -> Path:
    home = env.get("COPILOT_HOME") or "~/.copilot"
    return Path(home).expanduser() / "config.json"


def signed_in(path: Path | str | None = None, env: Mapping[str, str] | None = None) -> bool | None:
    """Whether Copilot has a GitHub sign-in to run on: True, False, or None when it cannot be read.

    ``COPILOT_GITHUB_TOKEN`` counts as signed in; ``GH_TOKEN`` and ``GITHUB_TOKEN``
    do not, because the copilot body strips them from its child environment (the
    forge bot token shadows a stored login and is refused by GitHub policy).
    A missing config file or an empty ``loggedInUsers`` list is a sign-out; a file
    that cannot be parsed is unknown, never a sign-out.
    """
    environment = os.environ if env is None else env
    if environment.get("COPILOT_GITHUB_TOKEN"):
        return True
    config = Path(path).expanduser() if path is not None else _config_path(environment)
    if not config.is_file():
        return False
    try:
        text = config.read_text(encoding="utf-8")
        # The stored config may carry leading // comment lines.
        cleaned = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
        data = json.loads(cleaned)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    users = data.get("loggedInUsers")
    if users is None:
        return False
    if not isinstance(users, list):
        return None
    return bool(users)
