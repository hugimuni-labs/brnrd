"""A short name for Claude Code's room-local scratch."""

import hashlib
import os
import stat
from pathlib import Path


def _alias(scratch: Path) -> Path:
    digest = hashlib.sha256(os.fsencode(scratch)).hexdigest()[:24]
    return Path("/tmp") / f"brnrd-{os.getuid()}-{digest}"


def _ours(alias: Path, scratch: Path) -> bool:
    try:
        info = alias.lstat()
        return (stat.S_ISLNK(info.st_mode) and info.st_uid == os.getuid()
                and alias.readlink() == scratch)
    except FileNotFoundError:
        return False


def short_path(scratch: Path) -> Path:
    """Claude Code falls back to shared scratch when its override is too long."""
    scratch = scratch.parent.resolve() / scratch.name
    if scratch.is_symlink():
        raise ValueError(f"Claude scratch must be a room directory: {scratch}")
    alias = _alias(scratch)
    try:
        alias.symlink_to(scratch, target_is_directory=True)
    except FileExistsError:
        if not _ours(alias, scratch):
            raise ValueError(f"Claude scratch alias is occupied: {alias}") from None
    return alias


def remove_alias(scratch: Path) -> None:
    # Only remove the link, after the room's processes and jobs have ended.
    scratch = scratch.parent.resolve() / scratch.name
    alias = _alias(scratch)
    if _ours(alias, scratch):
        alias.unlink(missing_ok=True)
