"""A body's stream: one line for each thing that touched its thread and wakes nobody.

The boundary page says what a body owes and holds; a notice letter wakes a thread
when something it waited on came true. Between the two there was nothing: a
``then(…)`` wait two steps along, a line a sense heard, a run that ended while a
park on it waits for the next pass. The body learned of them only when the whole
wait resolved, or by polling for them itself.

The loom appends such a line to ``port/in/stream`` in the room of the thread's
live holder, and the jack shows the lines a body has not seen at its next tool
boundary (``unread``), with the boundary's news::

    20:31Z  sense ci-3154   exited 1: Frontend tests ✗ 2 failed   · fyi
    21:20Z  wait w-gx52…    then(…) 2/3: ci:hugimuni-labs/brnrd@1a97b3c8 is green

A line never wakes a body and is never owed: with no live holder it is dropped,
and the next wake reads the ledger itself. Letters and notices keep their own way.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

#: A stream past this is cut to its newest half; a body that has not read for so long reads the tail.
CAP = 64 * 1024
#: The jack shows at most this many unread lines at one boundary; older ones are counted.
SHOWN = 12


def path_of(room: Path) -> Path:
    return Path(room) / "port" / "in" / "stream"


def line(source: str, what: str, relation: str = "", now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%H:%MZ")
    what = " ".join(str(what).split())
    return f"{stamp}  {source:<14}  {what}" + (f"   · {relation}" if relation else "")


def say(home, facts, thread: str, source: str, what: str, relation: str = "") -> bool:
    """Append a line to the stream of ``thread``'s live holder on this machine; False with none."""
    from .loom import body_alive
    from .project import fold
    held = fold(facts).holder.get(thread)
    if not held:
        return False
    room = home.room(held[0])
    if not body_alive(room):
        return False
    path = path_of(room)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line(source, what, relation) + "\n")
    if path.stat().st_size > CAP:
        _cut(path)
    return True


def _cut(path: Path) -> None:
    data = path.read_bytes()
    keep = data[len(data) // 2:]
    keep = keep[keep.find(b"\n") + 1:]
    tmp = path.with_suffix(".cut")
    tmp.write_bytes(keep)
    os.replace(tmp, path)


def unread(room: Path, seen: dict) -> tuple[list[str], dict]:
    """The lines past ``seen`` (the jack's mark: inode and offset), and the mark to keep."""
    path = path_of(room)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return [], seen
    offset = int(seen.get("offset") or 0) if seen.get("inode") == stat.st_ino else 0
    if stat.st_size < offset:
        offset = 0  # cut or replaced: read it from the top
    if stat.st_size == offset:
        return [], seen
    with open(path, "rb") as handle:
        handle.seek(offset)
        chunk = handle.read()
    end = chunk.rfind(b"\n") + 1
    lines = chunk[:end].decode("utf-8", "replace").splitlines()
    mark = {"inode": stat.st_ino, "offset": offset + end}
    if len(lines) > SHOWN:
        lines = [f"({len(lines) - SHOWN} earlier stream lines: {path})"] + lines[-SHOWN:]
    return lines, mark
