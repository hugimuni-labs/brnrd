"""An installed kit's skill is named at the moment its work matches (the boot line is read once).

The matcher is the notes' one (:func:`notes.touched`): each skill becomes a note
whose phrases come from what its ``SKILL.md`` already declares. A call is read as
its act; a letter or a wish line as prose (:func:`notes.prose_act`). What is shown
is one line in the loom's words, with the kit's reviewed boot description and the
path to open: never any text from the skill file. Once per skill per body gen.

Phrases: the skill's name (hyphens also as spaces), a ``trigger``/``triggers``
field if it has one, and from its description the list after the first colon
("...: cold emails, follow-ups, deliverability, ..."), keeping only items that are
specific on their own: two to four words, a hyphenated compound, or an acronym.
A lone ordinary word there ("product", "reviews") would match half of all letters.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import notes
from .home import atomic_write, home_of_room

SHOWN = "kits-shown.json"
CACHE = "kit-notes.json"
AT_ONCE = 3
HEAD_CAP = 8 * 1024
_FIELD = re.compile(r"([A-Za-z][\w-]*):\s*(.*)")


def _front(text: str) -> dict[str, str]:
    """``SKILL.md`` front matter as flat strings; a list or folded value is joined with commas or spaces."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    found: dict[str, str] = {}
    key = ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = _FIELD.fullmatch(line.rstrip())
        if match:
            key = match.group(1).lower()
            found[key] = match.group(2).strip().strip(">|").strip()
        elif key and line[:1].isspace():
            item = line.strip()
            joiner = ", " if item.startswith("- ") else " "
            found[key] = (found[key] + joiner + item.removeprefix("- ")) if found[key] else item.removeprefix("- ")
    return {k: v.strip().strip("[]").strip("\"'") for k, v in found.items()}


def phrases(name: str, front: dict[str, str]) -> tuple[str, ...]:
    out = [name, name.replace("-", " ")]
    for key in ("trigger", "triggers"):
        out += [p.strip().strip("\"'`") for p in front.get(key, "").split(",")]
    _, colon, listed = front.get("description", "").partition(": ")
    if colon:
        listed = re.split(r"\.(?:\s|$)", listed, maxsplit=1)[0]
        for item in re.split(r"[,;]", re.sub(r"\([^)]*\)", "", listed)):
            item = re.sub(r"^(?:or|and)\s+", "", item.strip())
            words = item.split()
            if 2 <= len(words) <= 4 or len(words) == 1 and ("-" in item or re.fullmatch(r"[A-Z]{3,}", item)):
                out.append(item)
    return tuple(dict.fromkeys(p for p in out if len(p) >= 3))


def skill_notes(root: Path) -> dict[str, notes.Note]:
    """``{kit/skill: note}``; the note's path is the file to open and its head the kit's boot line.

    Of two installed versions of a kit the most recently reviewed one speaks."""
    from .kits import _installed
    installed = sorted(_installed(root), key=lambda row: str(row[1]["review"].get("at", "")), reverse=True)
    seen_kits: set[str] = set()
    out: dict[str, notes.Note] = {}
    for manifest, data, _ in installed:
        if data["id"] in seen_kits:
            continue
        seen_kits.add(data["id"])
        for skill in data["skills"]:
            path = manifest.parent / "skills" / skill["id"] / "SKILL.md"
            try:
                if path.is_symlink():
                    continue
                with path.open(encoding="utf-8") as handle:
                    front = _front(handle.read(HEAD_CAP))
            except (OSError, UnicodeDecodeError):
                continue
            out[f"{data['id']}/{skill['id']}"] = notes.Note(
                str(path), data["description"], phrases(skill["id"], front))
    return out


def _cached(room: Path, root: Path) -> dict[str, notes.Note]:
    """:func:`skill_notes`, kept in the room's port until a manifest changes: this runs at
    every tool call, and reading the kits afresh cost 45-110 ms of each."""
    stamp = []
    for path in sorted((root / "kits").glob("*/*/manifest.json")):
        try:
            stamp.append([str(path), path.stat().st_mtime_ns])
        except OSError:
            continue
    if not stamp:
        return {}
    cache = Path(room) / "port" / CACHE
    try:
        kept = json.loads(cache.read_text())
        if kept["stamp"] == stamp:
            return {k: notes.Note(p, h, tuple(w)) for k, (p, h, w) in kept["skills"].items()}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    skills = skill_notes(root)
    try:
        atomic_write(cache, json.dumps({"stamp": stamp, "skills": {
            k: [n.path, n.head, list(n.phrases)] for k, n in skills.items()}}) + "\n")
    except OSError:
        pass
    return skills


def shown(room: Path, gen: int, acts: list[notes.Act]) -> str:
    """The lines for skills these acts name that this body gen has not heard, recorded as heard."""
    skills = _cached(room, home_of_room(Path(room)).root)
    if not skills:
        return ""
    record = Path(room) / "port" / SHOWN
    try:
        kept = json.loads(record.read_text())
        heard = set(kept["shown"]) if kept["gen"] == gen else set()
    except (OSError, ValueError, KeyError, TypeError):
        heard = set()
    by_path = {note.path: key for key, note in skills.items()}
    fresh = [note for key, note in skills.items() if key not in heard]
    found: dict[str, notes.Note] = {}
    for done in acts:
        for note, _ in notes.touched(fresh, done):
            found.setdefault(by_path[note.path], note)
    picked = list(found.items())[:AT_ONCE]
    if not picked:
        return ""
    atomic_write(record, json.dumps({"gen": gen, "shown": sorted(heard | {k for k, _ in picked})}) + "\n")
    lines = []
    for key, note in picked:
        kit, skill = key.split("/", 1)
        lines.append(f"kit {kit} has a skill for this: {skill} (kit: {note.head}) · open {note.path}")
    return "\n".join(lines)
