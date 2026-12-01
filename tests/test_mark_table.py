"""The board's one mark table (src/brr/marks.py): its web copy is current, every kind and state has a glyph, a shape, a
colour and a word, and no board surface writes a kind's glyph outside the table."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

from brr import marks

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
FRONT = SRC / "frontend" / "src"

# Every surface that draws the board's kinds: the web board, the dashboard's goal and warp pages, and the terminal
# lists of asks, goals and items. Found by what they draw, not by name: each shows letters, wishes, asks, deliveries,
# verdicts, goals, threads or moves to a person.
WEB = [
    FRONT / "lib" / "board",
    FRONT / "routes" / "dashboard",
    FRONT / "lib" / "WarpGraphView.svelte",
    FRONT / "lib" / "CommandDeck.svelte",
]
PY = [
    SRC / "brr" / "items.py",
    SRC / "brr" / "asks.py",
    SRC / "brr" / "operator_console",
    SRC / "brr" / "loom" / "runtime" / "board.py",
]
# In cli.py only the verbs that list items and letters draw kinds; the rest of it prints checks, not things.
PY_FUNCTIONS = {SRC / "brr" / "cli.py": {"cmd_item_list", "_queue_item_line"}}

# The table's own glyphs, less the two that are also punctuation (… and ·), and the marks of the old legend, so none
# comes back: □ letter, ◎ goal, ◆ ◇ item types, ▫ untyped, ← ask, ↓ move, ✕ retired, ▮ his letter in the stream.
TABLE = {m.glyph for k in marks.KINDS.values() for m in k["states"].values() if len(m.glyph) == 1} | {m.glyph for m in marks.PLACES.values()}
GUARDED = (TABLE - {"…", "·", "?", "!"}) | set("□◎◆◇▫←↓✕▮✎")


def _files(roots, suffixes):
    for root in roots:
        paths = [root] if root.is_file() else sorted(root.rglob("*"))
        for p in paths:
            if p.suffix in suffixes and ".test." not in p.name and p.name != "marks.gen.ts":
                yield p


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name


_WEB_COMMENT = re.compile(r"/\*.*?\*/|<!--.*?-->|(?<![:'\"\w])//[^\n]*", re.S)


def _web_text(p: Path) -> str:
    return _WEB_COMMENT.sub("", p.read_text(encoding="utf-8"))


def _py_strings(p: Path, only: set[str] | None = None):
    """Every string literal a Python file can print, docstrings left out; in *only* functions when given."""
    tree = ast.parse(p.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docs.add(id(body[0].value))
    scopes = [tree]
    if only is not None:
        scopes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in only]
        assert {n.name for n in scopes} == only, f"{p.name}: guarded functions moved: {only}"
    for scope in scopes:
        for node in ast.walk(scope):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
                yield node.lineno, node.value


def _offenders() -> list[str]:
    out = []
    for p in _files(WEB, {".ts", ".svelte", ".css"}):
        for i, line in enumerate(_web_text(p).splitlines(), 1):
            hit = sorted(set(line) & GUARDED)
            if hit:
                out.append(f"{_rel(p)}: {''.join(hit)} in {line.strip()[:90]!r}")
    py = [(p, None) for p in _files(PY, {".py"})] + list(PY_FUNCTIONS.items())
    for p, only in py:
        for lineno, text in _py_strings(p, only):
            hit = sorted(set(text) & GUARDED)
            if hit:
                out.append(f"{_rel(p)}:{lineno}: {''.join(hit)} in {text[:90]!r}")
    return out


def test_no_board_surface_writes_a_kind_glyph_outside_the_table():
    assert _offenders() == []


def test_the_guard_sees_a_glyph_written_outside_the_table(tmp_path, monkeypatch):
    # The guard is only a guard if it can fail: a goal's star in a board file, in code, is caught; in a comment it is not.
    board = tmp_path / "board"
    board.mkdir()
    (board / "x.ts").write_text("// the ★ is the goal\nexport const g = '★';\n", encoding="utf-8")
    (board / "y.svelte").write_text("<!-- ◎ old -->\n<span>ok</span>\n", encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "WEB", [board])
    monkeypatch.setattr(sys.modules[__name__], "PY", [])
    monkeypatch.setattr(sys.modules[__name__], "PY_FUNCTIONS", {})
    found = _offenders()
    assert len(found) == 1 and "★" in found[0] and "x.ts" in found[0]


def test_the_web_copy_is_the_table():
    assert marks.TS_PATH.read_text(encoding="utf-8") == marks.render_ts(), "run: python -m brr.marks"


def test_every_kind_and_state_has_a_glyph_an_ascii_twin_a_shape_a_colour_and_a_word():
    assert list(marks.KINDS) == ["letter", "wish", "ask", "delivery", "verdict", "goal", "thread", "move"]
    for kind, k in marks.KINDS.items():
        for state, m in k["states"].items():
            assert m.glyph and m.word, (kind, state)
            assert m.ascii.isascii(), (kind, state, m.ascii)
            assert m.shape in marks.SHAPES, (kind, state)
            assert m.colour in marks.COLOURS, (kind, state)


def test_shape_is_the_kind_fill_how_far_colour_whose_turn():
    # Shape families distinguish kinds. Letter authors share the envelope and differ by colour.
    family = lambda shape: shape.split("-")[0]  # noqa: E731
    seen: dict[str, str] = {}
    for kind, k in marks.KINDS.items():
        shapes = [m.shape for m in k["states"].values()]
        if kind != "letter":
            assert len(set(shapes)) == len(shapes), kind
        for s in shapes:
            assert seen.setdefault(family(s), kind) == kind, (s, kind, seen[family(s)])
    # colour set 1: waits for you is red, in work is amber, closed is grey, open with nobody's turn has no colour
    assert marks.mark("ask", "open").colour == "you"
    assert marks.mark("delivery", "open").colour == "you"
    assert marks.mark("letter", "sent").shape == marks.mark("letter", "processed").shape == marks.mark("letter", "res").shape
    assert marks.mark("letter", "sent").colour == marks.mark("letter", "processed").colour == "yours"
    assert marks.mark("letter", "res").colour == "none"
    assert marks.mark("wish", "work").colour == "res"
    assert marks.mark("wish", "open").colour == "none"
    assert marks.COLOURS["none"] == "currentColor"
    assert all(m.colour == "closed" for k in ("wish", "ask", "delivery", "move") for m in [marks.mark(k, "done")])


def test_set_f_in_a_terminal_and_set_b_its_ascii_twin():
    assert marks.glyph("goal") == "★" and marks.glyph("goal", ascii=True) == "@"
    assert marks.glyph("letter", "sent") == "✉" and marks.glyph("letter", "draft") == "…"
    assert marks.glyph("ask", "open") == "?○" and marks.glyph("ask", "done") == "?●"
    assert marks.glyph("ask", "open", ascii=True) == "(?)"
    assert marks.glyph("ask", "done", ascii=True) == "[?]"
    with pytest.raises(KeyError):
        marks.mark("verdict", "wait")
    assert marks.glyph("move", "work") == "⧨" and marks.glyph("move", "work", ascii=True) == "/-\\"
    with pytest.raises(KeyError):
        marks.mark("wish", "agreed")


@pytest.mark.parametrize(
    "item_type, state, want",
    [
        ("goal", "open", ("goal", "one")),
        ("decision", "open", ("ask", "open")),
        ("preparation", "done", ("ask", "done")),
        ("action", "open", ("move", "open")),
        (None, "retired", ("move", "done")),
    ],
)
def test_a_warp_item_is_a_kind_of_the_table(item_type, state, want):
    assert marks.item_mark(item_type, state) == want
