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
        if row["state"] == "hold":
            os.kill(row["pid"], 0)
        return row
    except ProcessLookupError:
        return dict(row, state="end")
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def clear(room):
    hold_path(room).unlink(missing_ok=True)
