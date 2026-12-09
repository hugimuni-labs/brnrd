"""The board's one mark table: every kind of thing and each of its states becomes a glyph, a colour and a word here,
and nowhere else.

The spec is threads/board-focus/marks.html in the resident's self (Arseni's picks, letters 12027, 12031, 12034,
12044, 12048): eight kinds; glyph set F for a terminal, with set B as its plain-ASCII twin; colour set 1, whose turn
it is; the words of part 6. One rule holds for every mark: shape says what kind of thing it is, fill how far along it
is, colour whose turn it is.

The web board draws each mark as a small shape from ``SHAPES`` rather than as a character, because ✉ and the
half-filled triangle are not in the board's font. ``python -m brr.marks`` writes the same table to
``src/frontend/src/lib/marks.gen.ts``; ``tests/test_mark_table.py`` fails when that file differs, and when a glyph of a
kind is written in a board surface outside this table.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import NamedTuple

# Colour set 1: whose turn it is. "none" is open with nobody's turn: no colour, the mark in the ink around it.
COLOURS: dict[str, str] = {
    "you": "#d33",  # waits for you
    "res": "#c07a00",  # I am working on it
    "none": "currentColor",  # open, nobody's turn
    "closed": "#9a9a9a",  # closed
    "yours": "#1a5fd0",  # your own words, and links
}


class Mark(NamedTuple):
    glyph: str  # set F, for a terminal
    ascii: str  # set B, the plain-ASCII twin
    shape: str  # a key of SHAPES, for the web
    colour: str  # a key of COLOURS
    word: str  # the state, in one word or a few


# The kinds in the order of marks.html part 2, each with its word, plural and states.
KINDS: dict[str, dict] = {
    "letter": {
        "word": "letter",
        "plural": "letters",
        "states": {
            "draft": Mark("…", "..", "envelope-open", "none", "draft"),
            "sent": Mark("✉", '"', "envelope-filled", "yours", "sent, not processed yet"),
            "processed": Mark("✉", '"', "envelope-filled", "yours", "processed"),
            "res": Mark("✉", '"', "envelope-filled", "none", "mine"),
            "loom": Mark("·", ".", "dot", "none", "system notice"),
        },
    },
    "wish": {
        "word": "wish",
        "plural": "wishes",
        "states": {
            "open": Mark("○", "( )", "circle", "none", "not started"),
            "work": Mark("◐", "(-)", "circle-half", "res", "in work"),
            "done": Mark("●", "(*)", "circle-filled", "closed", "closed"),
        },
    },
    "ask": {
        "word": "ask",
        "plural": "asks",
        "states": {
            "open": Mark("?○", "(?)", "question", "you", "waits for you"),
            "done": Mark("?●", "[?]", "question-filled", "closed", "answered"),
        },
    },
    "delivery": {
        "word": "delivery",
        "plural": "deliveries",
        "states": {
            "open": Mark("⊞", "[ ]", "parcel", "you", "to judge"),
            "done": Mark("■", "[*]", "box-filled", "closed", "judged"),
        },
    },
    "verdict": {
        "word": "verdict",
        "plural": "verdicts",
        "states": {
            "agree": Mark("✓", "+", "check", "closed", "agreed"),
            "correct": Mark("↺", "~", "again", "closed", "corrected"),
            "drop": Mark("✗", "x", "cross", "closed", "dropped"),
        },
    },
    "goal": {
        "word": "goal",
        "plural": "goals",
        "states": {"one": Mark("★", "@", "star", "none", "goal")},
    },
    "thread": {
        "word": "thread",
        "plural": "threads",
        "states": {"one": Mark("≡", "#", "lines", "none", "thread")},
    },
    "move": {
        "word": "my move",
        "plural": "my moves",
        "states": {
            "open": Mark("▽", "/ \\", "triangle", "none", "not started"),
            "work": Mark("⧨", "/-\\", "triangle-half", "res", "in work"),
            "done": Mark("▼", "/*\\", "triangle-filled", "closed", "closed"),
        },
    },
}

PLACES: dict[str, Mark] = {
    "yours": Mark("⊙", "(.)", "circle-dot", "you", "Yours"),
    "work": KINDS["thread"]["states"]["one"]._replace(word="Work"),
    "made": KINDS["delivery"]["states"]["done"]._replace(colour="none", word="Made"),
}

# Each web shape is drawn in a 16 by 16 box, as paths: "line" strokes in the mark's colour, "fill" fills and strokes
# it, "knock" strokes in the paper's colour over a fill (the flap of a filled envelope).
SHAPES: dict[str, list[tuple[str, str]]] = {
    "envelope-open": [("M2 6.5V14H14V6.5L8 2L2 6.5L8 10.5L14 6.5", "line")],
    "envelope-filled": [("M2 4.5H14V13.5H2Z", "fill"), ("M2.5 5L8 9.5L13.5 5", "knock")],
    "dot": [("M8 6.4A1.6 1.6 0 1 1 8 9.6A1.6 1.6 0 1 1 8 6.4Z", "fill")],
    "circle": [("M8 2.5A5.5 5.5 0 1 1 8 13.5A5.5 5.5 0 1 1 8 2.5Z", "line")],
    "circle-half": [
        ("M8 2.5A5.5 5.5 0 1 1 8 13.5A5.5 5.5 0 1 1 8 2.5Z", "line"),
        ("M8 2.5A5.5 5.5 0 0 0 8 13.5Z", "fill"),
    ],
    "circle-filled": [("M8 2.5A5.5 5.5 0 1 1 8 13.5A5.5 5.5 0 1 1 8 2.5Z", "fill")],
    "circle-dot": [
        ("M8 2.5A5.5 5.5 0 1 1 8 13.5A5.5 5.5 0 1 1 8 2.5Z", "line"),
        ("M8 7A1 1 0 1 1 8 9A1 1 0 1 1 8 7Z", "fill"),
    ],
    "question": [
        ("M8 1.5A6.5 6.5 0 1 1 8 14.5A6.5 6.5 0 1 1 8 1.5Z", "line"),
        ("M6 6.1A2 2 0 1 1 9.1 7.7Q8 8.3 8 9.2M8 11.4h.01", "line"),
    ],
    "question-filled": [
        ("M8 1.5A6.5 6.5 0 1 1 8 14.5A6.5 6.5 0 1 1 8 1.5Z", "fill"),
        ("M6 6.1A2 2 0 1 1 9.1 7.7Q8 8.3 8 9.2M8 11.4h.01", "knock"),
    ],
    "parcel": [("M2.5 2.5H13.5V13.5H2.5Z", "line"), ("M8 2.5V13.5M2.5 8H13.5", "line")],
    "box-filled": [("M2.5 2.5H13.5V13.5H2.5Z", "fill")],
    "check": [("M3 8.5L6.5 12L13 4.5", "line")],
    "again": [("M12.5 8A4.5 4.5 0 1 1 8 3.5H10", "line"), ("M8.5 1.5L10.5 3.5L8.5 5.5", "line")],
    "cross": [("M4 4L12 12M12 4L4 12", "line")],
    "star": [("M8 1.8L9.8 6H14.2L10.7 8.7L12 13L8 10.4L4 13L5.3 8.7L1.8 6H6.2Z", "fill")],
    "lines": [("M3 4.5H13M3 8H13M3 11.5H13", "line")],
    "triangle": [("M2.5 3.5H13.5L8 13Z", "line")],
    "triangle-half": [("M2.5 3.5H13.5L8 13Z", "line"), ("M2.5 3.5H8V13Z", "fill")],
    "triangle-filled": [("M2.5 3.5H13.5L8 13Z", "fill")],
}

# Words from marks.html part 6 that name no single kind and state.
WORDS: dict[str, str] = {
    "waits": "waits for you",
    "judge": "judge",
    "inbox": "conversation",
}


def mark(kind: str, state: str = "one") -> Mark:
    """The mark of one kind in one state; a KeyError names a pair the table does not have."""
    return KINDS[kind]["states"][state]


def glyph(kind: str, state: str = "one", *, ascii: bool = False) -> str:
    """The character a terminal shows: set F, or set B when *ascii*."""
    m = mark(kind, state)
    return m.ascii if ascii else m.glyph


def word(kind: str, state: str = "one") -> str:
    return mark(kind, state).word


def kind_word(kind: str, n: int = 1) -> str:
    k = KINDS[kind]
    return k["word"] if n == 1 else k["plural"]


# A warp item's type and state as a kind and state of the table: a decision or a preparation is returned to the person,
# an ask; an action, or an item with no type, is the resident's own step toward a goal, a move.
def item_mark(item_type: str | None, item_state: str) -> tuple[str, str]:
    if item_type == "goal":
        return "goal", "one"
    kind = "ask" if item_type in ("decision", "preparation") else "move"
    return kind, ("open" if item_state == "open" else "done")


TS_PATH = Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "marks.gen.ts"


def render_ts() -> str:
    """The table as TypeScript, the web board's copy. Written by ``python -m brr.marks``; never edit it by hand."""
    kinds = {
        k: {
            "word": v["word"],
            "plural": v["plural"],
            "states": {s: m._asdict() for s, m in v["states"].items()},
        }
        for k, v in KINDS.items()
    }
    shapes = {k: [{"d": d, "paint": p} for d, p in v] for k, v in SHAPES.items()}

    def dump(x) -> str:
        return json.dumps(x, ensure_ascii=False, indent="\t")

    return (
        "// Generated by `python -m brr.marks` from src/brr/marks.py, the board's one mark table. Do not edit.\n"
        f"export const COLOURS = {dump(COLOURS)} as const;\n"
        f"export const KINDS = {dump(kinds)} as const;\n"
        f"export const PLACES = {dump({k: m._asdict() for k, m in PLACES.items()})} as const;\n"
        f"export const SHAPES = {dump(shapes)} as const;\n"
        f"export const WORDS = {dump(WORDS)} as const;\n"
    )


if __name__ == "__main__":
    TS_PATH.write_text(render_ts(), encoding="utf-8")
    sys.stdout.write(f"wrote {TS_PATH}\n")
