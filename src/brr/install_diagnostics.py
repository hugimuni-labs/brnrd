"""Read-only CLI diagnostics for competing executable installations."""

from __future__ import annotations

import os
from pathlib import Path
import sys


def _hands_off(resolved: Path) -> bool:
    """The npm launcher that ships install.sh: it runs this install, then hands every call to its shim.

    Not a second installation (install.sh draws the same line). An older launcher, one with no
    install.sh beside it, installs its own copy from PyPI and still counts.
    """
    package = resolved.parent.parent
    return (resolved.name == "brnrd.js" and package.name == "brnrd"
            and (package / "install.sh").is_file() and (package / "package.json").is_file())


def warn_multiple_installations() -> None:
    """Name PATH entries by resolved executable; never run or modify them.

    Best effort: a disappearing/inaccessible entry must not break recovery.
    Different launchers may import the same package, so report paths rather
    than guessing versions or claiming which other package they would load.
    """
    found: dict[Path, Path] = {}
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory or os.curdir) / "brnrd"
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                resolved = candidate.resolve()
                if not _hands_off(resolved):
                    found.setdefault(resolved, candidate.absolute())
        except (OSError, RuntimeError):
            continue
    if len(found) < 2:
        return
    import brr

    print("warning: multiple brnrd installations on PATH", file=sys.stderr)
    invoked = sys.argv[0]
    if Path(invoked).name == "__main__.py":
        invoked = os.environ.get("BRNRD_CLI_ENTRY") or f"{sys.executable} -m brr"
    print(f"  invoked entry: {invoked}", file=sys.stderr)
    print(f"  imported package: {brr.__file__}", file=sys.stderr)
    print("  PATH entries (in search order):", file=sys.stderr)
    for resolved, entry in found.items():
        suffix = f" -> {resolved}" if entry != resolved else ""
        print(f"    {entry}{suffix}", file=sys.stderr)
