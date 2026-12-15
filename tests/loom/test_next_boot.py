"""At a resting stop the body sees its next boot against the one it received, once, when it got worse."""
import json
from pathlib import Path

import pytest

from brr.loom.runtime import jack, nextboot
from brr.loom.runtime.port import render_boundary
from brr.loom.runtime.reincarnate import molt_part
from brr.loom.runtime.selfrepo import ensure_room, git
from _step import write_thread
from test_wake import commit

ROOT = Path(__file__).resolve().parents[2]
assert Path(nextboot.__file__).resolve().is_relative_to(ROOT)
STRAND = "s-ab12-aaaaaa"
#: A loom part the next boot is measured with as received.
HELD = "## Held\n- earning · next: the inbox merges on green\n"


def _row(day: int, size: int = 120) -> str:
    return f"- 2026-12-{day:02d} 10:00Z: entry {day} " + "x" * size + "\n"


def _readme(thread: str, rows: str) -> str:
    return (f"---\nid: {thread}\nstatus: open\ntense: plan\nopened-by: thread:opener\n---\n# {thread}\n\n"
            f"The spec.\n\n## Now\n- in flight\n\n## Plan\n{rows}")


def _sync(room: Path) -> None:
    """The room's clone at self main: nothing left in the room."""
    git(room / "self", "fetch", "-q", "origin")
    git(room / "self", "reset", "-q", "--hard", "origin/main")


def _land(root: Path, room: Path, thread: str, rows: str) -> None:
    """The README on self main, and the room's clone at that main."""
    (root / "self" / "threads" / thread / "README.md").write_text(_readme(thread, rows))
    commit(root / "self", f"{thread}: rows")
    _sync(room)


def _stop(room: Path) -> str:
    out = jack.execute("stop", room, "{}")
    return json.loads(out).get("reason", "") if out else ""


@pytest.fixture(params=["work", "inbox"])
def body(request, tmp_path, monkeypatch):
    """A worker and the home thread's body alike, each booted on a wake that just fits."""
    thread = request.param
    root = tmp_path / "home"
    rows = "".join(_row(day) for day in range(1, 6))
    write_thread(root, thread, _readme(thread, rows), thread)
    clone, _fact = ensure_room(root, STRAND, 1, thread)
    room = clone.parent
    _sync(room)
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 1, thread, [], set(), {}))
    monkeypatch.setenv("BRNRD_THREAD", thread)
    monkeypatch.delenv("BRNRD_BODY_SHELL", raising=False)
    monkeypatch.setattr(jack, "_poll", lambda room, stdin_text="": "")
    # The fixed parts with a little room for the tree: one more large entry does not fit whole.
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "100000")
    wide, why = nextboot.render(room, thread, 0)
    assert not why
    parts = nextboot.split(wide, thread)
    fixed = len(wide.encode()) - len(parts.get("Tree", "").encode())
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(fixed + 60 + len(HELD)))
    received, why = nextboot.render(room, thread, len(HELD))
    assert not why and nextboot.state(nextboot.split(received, thread)[f"threads/{thread}/README.md"]) == "whole"
    (room / "port" / "wake.md").write_text(HELD + received)
    return root, room, thread, rows


def test_a_body_that_changed_nothing_the_wake_carries_is_not_held(body):
    root, room, thread, rows = body
    assert "next boot" not in _stop(room)
    # A small entry that still fits: size drift in a part that stays whole passes silently.
    _land(root, room, thread, rows.replace("entry 5 ", "entry 5, said again "))
    assert "next boot" not in _stop(room)


def test_an_entry_that_pushes_the_plan_out_holds_the_stop_once_with_that_row(body):
    root, room, thread, rows = body
    _land(root, room, thread, rows + _row(6, 2000))
    reason = _stop(room)
    assert f"next boot of {thread} if you rest now" in reason
    readme = next(line for line in reason.splitlines() if line.startswith(f"- threads/{thread}/README.md:"))
    assert readme.split(":", 1)[1].strip().endswith("folded") and " whole → " in readme
    assert "  ## Plan: whole → folded, 5 → 0 of 6 entries" in reason
    assert "## Now" not in reason
    assert "- total without letters" in reason
    assert reason.splitlines()[-1] == "- held at their received sizes, not measured: Held"
    # The same body stopping again with nothing changed passes.
    assert "next boot" not in _stop(room)
    # A trim shows its own effect: back to whole is not worse, so it passes silently.
    _land(root, room, thread, rows)
    assert "next boot" not in _stop(room)


def test_a_next_boot_the_recipe_refuses_holds(body, monkeypatch):
    root, room, thread, rows = body
    monkeypatch.setattr(nextboot, "render", lambda *args: ("", "exit 3: over budget"))
    reason = _stop(room)
    assert "the recipe cannot build it (exit 3: over budget)" in reason


def test_a_body_with_no_received_wake_is_not_held(body):
    _root, room, _thread, _rows = body
    (room / "port" / "wake.md").unlink()
    assert "next boot" not in _stop(room)


def test_a_molt_sees_every_part_of_the_next_boot_with_its_carry(body):
    _root, room, thread, _rows = body
    handover = "Molted at 01:00Z. Carried across:\n"
    small = nextboot.full(room, thread, molt_part(room / "self", thread, None, handover + "next step\n"))
    lines = small.splitlines()
    assert lines[0] == f"Wake preview: the next boot of {thread} with this carry (bytes shown, state):"
    assert any(line.startswith("- core/identity.md: ") for line in lines)
    assert "  ## Plan: whole, 5 of 5 entries" in lines and "  ## Now: whole" in lines
    assert next(line for line in lines if line.startswith("- Loom: ")).endswith(" whole")
    assert lines[-2].startswith("- total without letters ") and lines[-1].endswith("not measured: Held")
    # A carry that takes the README's room shows where it went, before the body molts on it.
    big = nextboot.full(room, thread, molt_part(room / "self", thread, None, handover + "c" * 400 + "\n"))
    assert "  ## Plan: folded, 0 of 5 entries" in big.splitlines() and "  ## Now: whole" in big.splitlines()
    loom = [int(line.split()[2]) for text in (small, big) for line in text.splitlines() if line.startswith("- Loom: ")]
    assert loom[1] - loom[0] == 400 - len("next step")
    # One the recipe cannot fit at all says so: the next body would boot on the minimal wake.
    huge = nextboot.full(room, thread, molt_part(room / "self", thread, None, handover + "c" * 1500 + "\n"))
    assert huge.startswith("Wake preview: the recipe cannot build the next boot (exit 3: over budget")
    assert huge.endswith("it boots on the minimal wake.\n")
