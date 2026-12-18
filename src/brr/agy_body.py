"""agy (Google Antigravity CLI) as a brnrd body: where its binary is and whether it is signed in.

The CLI installer puts the binary in ``~/.local/bin/agy``; it signs in with a
personal Google account (``agy login``, or ``agy login --no-browser`` to paste
the code). Headless runs use the cached credentials from that sign-in.
See https://antigravity.google/docs/cli/install and /docs/cli/headless (read 2026-12-17).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

#: The CLI install line, its page and the day it was read (antigravity.google/docs/getting-started, 2026-12-17 10:34Z).
INSTALL = "curl -fsSL https://antigravity.google/cli/install.sh | bash"
INSTALL_PAGE = "antigravity.google/docs/getting-started"
INSTALL_READ_DATE = "2026-12-17"


def find_binary() -> str | None:
    """The agy CLI: ``BRNRD_AGY_BIN``, then ``~/.local/bin/agy``, then PATH."""
    chosen = os.environ.get("BRNRD_AGY_BIN")
    if chosen:
        return chosen
    installed = Path.home() / ".local" / "bin" / "agy"
    if installed.is_file():
        return str(installed)
    return shutil.which("agy")


def binary() -> str:
    """The agy CLI, or SystemExit when it is not installed."""
    found = find_binary()
    if not found:
        raise SystemExit("agy binary not found (~/.local/bin/agy)")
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
    """The numeric version in ``probe_version``'s output (``1.5.32``), or ``""``."""
    match = re.search(r"\d+\.\d+(?:\.\d+)?", reported or "")
    return match.group(0) if match else ""


#: Seconds to wait for ``agy login --status`` before the sign-in state is unknown.
LOGIN_STATUS_TIMEOUT = 8


def signed_in(exe: str, timeout: float | None = None) -> bool | None:
    """``agy login --status`` exits 0 when signed in; None when the check itself could not finish."""
    try:
        done = subprocess.run([exe, "login", "--status"], capture_output=True, text=True,
                              timeout=LOGIN_STATUS_TIMEOUT if timeout is None else timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode == 0
