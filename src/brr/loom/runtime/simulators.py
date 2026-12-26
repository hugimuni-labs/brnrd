"""iOS simulators a body booted, shut down once it is gone.

A simulator is no child of whoever booted it: launchd runs its ``launchd_sim``, so ending
a body's process group leaves it up. On 2026-12-25 one left by a stopped run
held an 8 GB Mac in swap for hours.

Its owner is worked out from records. ``launchd_sim`` carries the device's id in its
path and the kernel its start time; the bodies live at that time are in the ledger. Of
those, only one that lately ran a command able to boot a simulator counts: a call's
``sim`` mark (tooltrace.py), or a run (runs.py), which can also own one after its body
left. With no such owner the device is the person's and stays. It also stays while an
owner is live; that body's exit looks again. A script that boots one without saying so
on its command line is not seen; the memory floor still names CoreSimulator.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime

from .ledger import kind_facts
from .tooltrace import boots_simulator

_DEVICE = re.compile(r"launchd_sim\s.*/Devices/([0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})/")
SHUTDOWN_S = 60
#: Seconds after a call began in which a simulator that boots can still be its doing: a
#: background build boots its device minutes later.
CALL_S = 1800


def booted() -> dict[str, float]:
    """Each booted device's id and when it booted, from one process listing."""
    from brr.pause import list_all_processes
    return {found[1]: proc.started_at for proc in list_all_processes()
            if proc.started_at is not None and (found := _DEVICE.search(proc.command))}


def _shutdown(device: str) -> int:
    return subprocess.run(["xcrun", "simctl", "shutdown", device], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=SHUTDOWN_S, check=False).returncode


def _seconds(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _marked(room, since: float, until: float) -> bool:
    """A call of this room, begun in ``since``..``until``, could boot a simulator."""
    for name in ("tools.jsonl.1", "tools.jsonl"):
        try:
            lines = (room / "port" / name).read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"sim":1' not in line:
                continue
            try:
                if since <= float(json.loads(line)["at"]) <= until:
                    return True
            except (ValueError, KeyError, TypeError):
                continue
    return False


def _able_runs(home) -> list[tuple[str, float, float | None]]:
    """``(strand, started, ended or None)`` of each run whose command can boot a simulator."""
    from . import runs
    found = []
    for meta in runs.active(home):
        if boots_simulator(meta.get("command")):
            done = runs.result(home, meta)
            try:
                found.append((str(meta.get("strand")), _seconds(str(meta.get("started"))),
                              _seconds(done["at"]) if done else None))
            except ValueError:
                continue
    return found


def leftover(home, lives, devices: dict[str, float]) -> list[str]:
    """The devices a body or its run booted, once no owner is live.

    ``lives`` is ``(strand, started, ended or None)`` per body generation.
    """
    runs = _able_runs(home)
    live = {strand for strand, _started, ended in (*lives, *runs) if ended is None}
    found = []
    for device, at in devices.items():
        def covers(row):
            # Run times are cut to the second.
            return row[1] <= at and (row[2] is None or at <= row[2] + 1)
        owners = {row[0] for row in runs if covers(row)}
        owners |= {row[0] for row in lives if covers(row)
                   and _marked(home.room(row[0]), max(row[1], at - CALL_S), at)}
        if owners and not owners & live:
            found.append(device)
    return found


def _lives(facts, strand: str, gen: int, now: float) -> list[tuple]:
    ended = {(f.data.get("strand"), f.data.get("gen")): _seconds(f.at)
             for f in kind_facts(facts, "body.exited")}
    ended.setdefault((strand, gen), now)  # its ``body.exited`` is written after this
    # A generation that a later one of its strand followed has ended, whatever was written.
    latest: dict[str, int] = {}
    starts = kind_facts(facts, "body.started")
    for f in starts:
        latest[f.data["strand"]] = max(latest.get(f.data["strand"], 0), f.data["gen"])
    return [(f.data["strand"], _seconds(f.at), ended.get((f.data["strand"], f.data["gen"]),
             None if f.data["gen"] == latest[f.data["strand"]] else _seconds(f.at)))
            for f in starts]


def after_exit(home, facts, strand: str, gen: int, log) -> threading.Thread | None:
    """Look once, off the loop's thread, after ``strand``'s body has gone. Never raises."""
    if sys.platform != "darwin" or home is None:
        return None

    def look() -> None:
        try:
            devices = booted()
            if not devices:
                return
            for device in leftover(home, _lives(rows, strand, gen, time.time()), devices):
                code = _shutdown(device)
                log(home, f"simulator {device} left by a body that ended: shutdown exit {code}")
        except Exception as exc:  # noqa: BLE001 - a leftover beats a loop that stops
            log(home, f"simulators: {type(exc).__name__}: {exc}")

    try:
        rows = [f for kind in ("body.started", "body.exited") for f in kind_facts(facts, kind)]
        thread = threading.Thread(target=look, name="simulators", daemon=True)
        thread.start()
        return thread
    except Exception as exc:  # noqa: BLE001
        log(home, f"simulators: {type(exc).__name__}: {exc}")
        return None
