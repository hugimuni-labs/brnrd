"""A body that tells a person it cannot reach something, and hands them the job (threads/hands-truth).

The engine's prompt is the maker's manual for the body: it says what the machine
as shipped cannot do. The loom changed the machine (a marked call lifts the
wall), and its record of what worked (notes.py, ``hands.json``) outranks the
manual on mechanics. A body that believes the manual never makes the call, so the
record is never consulted, and the person is asked for a screenshot of a page the
body could have read (2026-12-04 07:02Z, 2026-12-02 21:19Z and 21:28Z).

So the pre-tool hook holds such a message once. The message is a send to a
person or an ask (:func:`to_person`) whose text says the body cannot
(:data:`CANT`: "I can't reach / see / open / read / access …") or names a wall
(:data:`WALL`: "refuses", "blocked", "no access"). No hand-over clause is
needed: "Reddit refuses me" handed nothing over and was still wrong, because
the person had granted the act (threads/kept-word, 2026-12-07). The hold
prints the standing grants (grants.py), names the limbs the text names, with
the date each last worked, or else the hands that worked this week, and asks
for one marked try first.

No word to type to get past it: the second send of this wake goes through, and
so does the first when a marked call of this room blocked since the body woke.
A body that tried and failed is telling the truth.
"""

from __future__ import annotations

import re
import shlex
import time
from pathlib import Path

CANT = re.compile(
    r"\b(?:I|we)\s+(?:can'?t|can’t|cannot|can not|couldn'?t|couldn’t|am unable to|have no way to)\s+"
    r"(?:\w+\s+){0,2}?(?:reach|see|open|read|access|check|get (?:to|at|into)|log in|view|load|hold)\b",
    re.I)
WALL = re.compile(r"\b(?:refuses|refused|is blocked|was blocked|blocked me|no access)\b", re.I)
HAND = re.compile(r"\b(?:screenshots?|can you|could you|would you|send me|paste)\b", re.I)
WEEK = 7 * 86400
_SUB = re.compile(r"\$\(\s*(?:cat\s+|<\s*)([^\s()|;&<>]+)\s*\)")


def says_cant(text: str) -> bool:
    """The body says it cannot, or that a wall refused it. A hand-over (:data:`HAND`) is not needed."""
    return bool(CANT.search(text) or WALL.search(text))


def grants_lines(room: Path) -> list[str]:
    """The standing grants, as the wake prints them, or that there is none."""
    from .grants import grants_section
    from .home import home_of_room
    from .ledger import read_facts
    try:
        section = grants_section(read_facts(home_of_room(room)))
    except Exception:  # noqa: BLE001 - the list is a bonus; the hold never fails on it
        return []
    if not section:
        return ["No standing grant: a final act needs the person's letter cited."]
    return ["Standing grants (a final mark may cite one as grant:<id>):"] + section.splitlines()[1:]


def to_person(command: str) -> bool:
    """A ``runtime ask``, or a ``runtime send`` whose ``--to`` is not a thread."""
    try:
        words = shlex.split(command.split("<<", 1)[0], comments=False)
    except ValueError:
        words = command.split()
    for i, word in enumerate(words):
        if word != "runtime" and not word.endswith("brr.loom.runtime"):
            continue
        verb = words[i + 1] if i + 1 < len(words) else ""
        if verb == "ask":
            return True
        if verb == "send":
            rest = words[i + 2:]
            to = next((rest[j + 1] for j, w in enumerate(rest[:-1]) if w == "--to"), None)
            to = to or next((w.split("=", 1)[1] for w in rest if w.startswith("--to=")), None)
            if "--note" in rest:
                return False
            return to is not None and not to.startswith("thread:")
    return False


def message_text(command: str, cwd: str | Path | None = None) -> str:
    """What the call would send: the command whole (quoted words and heredoc bodies kept),
    plus any file a ``$(cat <path>)`` reads, read from ``cwd``."""
    try:  # the words as the shell hands them over: 'I can'"'"'t' is "I can't"
        text = " ".join(shlex.split(command.split("<<", 1)[0])) + "\n" + command
    except ValueError:
        text = command
    for path in _SUB.findall(command):
        file = Path(path.strip("'\"")).expanduser()
        if not file.is_absolute() and cwd:
            file = Path(cwd) / file
        try:
            text += "\n" + file.read_text(encoding="utf-8")[:20000]
        except (OSError, UnicodeDecodeError):
            continue
    return text


def named_limbs(room: Path, text: str) -> list:
    """Limb notes whose trigger phrases the message text names, as ``limbs_seen`` rows."""
    from . import notes
    rows = notes.limbs_seen(room, within=float("inf"))
    found = []
    for row in rows:
        note = row[0]
        if any(notes._phrase(p).search(text) for p in note.phrases if len(p) >= 3):
            found.append(row)
    seen = {r[0].path for r in rows}
    # A limb the record never saw still says the hand exists: the note is the body's own word.
    for note in notes.load(room):
        if note.path.startswith(notes.LIMBS) and note.path not in seen and \
                any(notes._phrase(p).search(text) for p in note.phrases if len(p) >= 3):
            found.append((note, 0.0, 0.0, ""))
    return found


def hold(room: Path, payload: dict, state: dict, now: float | None = None) -> str:
    """The hold's words for this call, or ``""`` when it goes through. Writes nothing: the
    caller records the hold (``cant_held``) so a second send of this wake passes."""
    from . import notes
    now = time.time() if now is None else now
    if payload.get("tool_name") != "Bash":
        return ""
    command = str((payload.get("tool_input") or {}).get("command") or "")
    if not to_person(command):
        return ""
    booted = float(state.get("booted_at") or 0)
    held_at = float(state.get("cant_held") or 0)
    if held_at and held_at >= booted:
        return ""  # held once this wake: the second send is the body's word against the record
    text = message_text(command, payload.get("cwd"))
    if not says_cant(text):
        return ""
    if notes.blocked_since(room, booted):
        return ""
    lines = ["held once: this message tells the person you cannot reach something. "
             "The engine's text is the maker's manual; the loom's record of what worked here, "
             "and what the person granted, outrank it."]
    lines.extend(grants_lines(room))
    named = named_limbs(room, text)
    if named:
        for note, worked, blocked, why in named:
            where = note.path if note.path.startswith("brnrd:") else f"self/{note.path}"
            said = notes.hand_line(note, worked, blocked, why).split(": ", 1)[-1] if (worked or blocked) else "no marked call recorded"
            lines.append(f"- {where}: {said}")
    else:
        week = [r for r in notes.limbs_seen(room, now, within=WEEK) if r[1]]
        lines.append("Hands that worked this week:" if week else "No hand of this home worked this week.")
        lines.extend(notes.hand_line(*r) for r in week[:8])
    lines.append('Try it once with a mark (BRNRD_SAY=look <command>, or "change · what · for · back"). '
                 "If it blocks, or you already know it cannot, send again: the second send goes through.")
    return "\n".join(lines)
