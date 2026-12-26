"""Cooperative body holds. The router lease still controls outward authority."""

import json
import os

from .home import atomic_write

SHELLS = {"claude", "codex"}


def hold_path(room):
    return room / "port" / "outage-hold.json"


def record(room, gen, state):
    atomic_write(hold_path(room), json.dumps({"gen": gen, "state": state, "pid": os.getpid()}))


def read(room):
    try:
        row = json.loads(hold_path(room).read_text())
        state, pid = row["state"], row["pid"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(pid, int) or pid <= 0:
        return {}
    if state == "hold":
        try:
            os.kill(pid, 0)
        except PermissionError:
            # A sandbox can forbid the probe even though the loom is alive.
            pass
        except ProcessLookupError:
            return dict(row, state="end")
    return row


def clear(room):
    hold_path(room).unlink(missing_ok=True)
