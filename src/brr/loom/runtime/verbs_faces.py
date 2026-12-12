"""``python -m brr.loom.runtime face take|<face>|--off``: the body decides its thread's face."""

from __future__ import annotations

import sys

from .home import mint, strand_of_room
from .port import _front, write_port
from .refusals import Parser, refuse


def _proposed(room) -> str | None:
    """The face the last boundary proposed, if one stands."""
    path = room / "port" / "in" / "boundary.md"
    text = path.read_text() if path.is_file() else ""
    line = next((line for line in text.splitlines() if line.startswith("face? ")), "")
    if not line:
        return None
    # The boundary can lag a decision by a breath. Read pending output before
    # the ledger, as answered() does: ingest appends before unlinking, so a
    # concurrent drain cannot hide the decision between these two reads.
    from dataclasses import replace
    from datetime import datetime, timezone
    from .faces import propose, proposal_line
    from .home import home_of_room
    from .ledger import read_facts
    from .port import PortError, fact_from_port, parse_boundary, parse_frontmatter
    from .project import fold
    boundary = parse_boundary(text)
    pending = []
    for path in (room / "port" / "out").glob("*.md"):
        try:
            stamp = path.stat().st_mtime
            fields = parse_frontmatter(path.read_text())
            if fields.get("kind") not in {"face", "letter", "note"}:
                continue
            fact = fact_from_port(fields, boundary.strand, boundary.gen, room=room)
            pending.append(replace(fact, at=datetime.fromtimestamp(stamp, timezone.utc).isoformat()))
        except (OSError, PortError):
            continue
    facts = read_facts(home_of_room(room))
    thread = next((name for name, holder in fold(facts).holder.items()
                   if holder == (boundary.strand, boundary.gen)), None)
    if thread is None:
        return None
    current = propose([*facts, *pending], boundary.strand, boundary.gen, thread)
    # Only a proposal the body was actually shown may be taken.
    return current["face"] if proposal_line(current) == line else None


def _face(argv: list[str]) -> int:
    from .faces import face_of
    from .verbs_loom import _room
    parser = Parser(
        verb="face", prog="python -m brr.loom.runtime face",
        description="take the face the boundary proposed, wear another, or take yours off; "
                    "doing nothing lets a proposal lapse")
    parser.add_argument("face", nargs="?", help="take, or a face like b·w·d")
    parser.add_argument("--off", action="store_true", help="take the face off")
    parser.add_argument("--room")
    args = parser.parse_args(argv)
    if args.off == (args.face is not None):
        return refuse("face", "face: give take, a face, or --off", 2)
    room = _room(args.room)
    raw = _proposed(room) if args.face == "take" else args.face
    if args.face == "take" and raw is None:
        return refuse("face", "face: nothing is proposed; a proposal stands from the fact that "
                              "made it until your next letter")
    try:
        face = "" if args.off else face_of(raw)
    except ValueError as exc:
        return refuse("face", exc)
    stem = mint(5)
    write_port(room, stem, _front({"kind": "face", "id": f"{strand_of_room(room)}/{stem}", "face": face}))
    sys.stdout.write(f"face {face or 'off'}\n")
    return 0
