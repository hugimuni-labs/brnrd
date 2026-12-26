"""At a resting stop the body sees its next boot against the one it received, once, when it got worse."""
import json
from pathlib import Path

import pytest

from brr.loom.runtime import jack, loom, nextboot
from brr.loom.runtime.port import render_boundary
from brr.loom.runtime.reincarnate import molt_part
from brr.loom.runtime.selfrepo import core_bytes, default_loom_part, ensure_room, git
from brr.loom.runtime.wishes import insert_wishes
from _step import write_thread
from test_wake import commit

ROOT = Path(__file__).resolve().parents[2]
assert Path(nextboot.__file__).resolve().is_relative_to(ROOT)
STRAND = "s-ab12-aaaaaa"
#: A molt's handover: the carry's own headings name parts (Loom, Topics) and must stay in the Loom part.
GONE = "Molted at 01:00Z. Carried across:\n"
CARRY = "## The stake\n" + "the fix first, " * 12 + "\n## Topics\nnone yet\n## Loom\nmain is ahead\n"
LETTER = {"id": "s-ab12-person/k1", "from": "person:arseni", "body": "how is it going", "reply_to": "telegram"}
#: The real hold, saved before the body fixture stubs it out.
_REAL_POLL = jack._poll


def _row(day: int, size: int = 120) -> str:
    return f"- 2026-12-{day:02d} 10:00Z: entry {day} " + "x" * size + "\n"


def _readme(thread: str, rows: str, now: str = "- in flight\n") -> str:
    return (f"---\nid: {thread}\nstatus: open\ntense: plan\nopened-by: thread:opener\n---\n# {thread}\n\n"
            f"The spec.\n\n## Now\n{now}\n## Plan\n{rows}")


def _sync(room: Path) -> None:
    """The room's clone at self main: nothing left in the room."""
    git(room / "self", "fetch", "-q", "origin")
    git(room / "self", "reset", "-q", "--hard", "origin/main")


def _land(root: Path, room: Path, thread: str, rows: str, now: str = "- in flight\n") -> None:
    """The README on self main, and the room's clone at that main."""
    (root / "self" / "threads" / thread / "README.md").write_text(_readme(thread, rows, now))
    commit(root / "self", f"{thread}: rows")
    _sync(room)


def _stop(room: Path) -> str:
    out = jack.execute("stop", room, "{}")
    return json.loads(out).get("reason", "") if out else ""


def _boot(room: Path, thread: str, layout: str) -> None:
    """The port as the loom writes it at a start (loom._prepare): the recipe and run_wake
    build the wake, ``_wake_opening`` lays it out and ``write_wake`` writes it. Layouts:

    - ``mail``: a person's letter is owed. The whole wake is in wake.md, the letter first.
    - ``carry``: a molted body with only its handover. wake.md is the core, the
      carry, then the README and the rest.
    - ``quiet``: nothing owed and no carry (a timed wake).
    """
    port = room / "port"
    gone = GONE + CARRY if layout == "carry" else ""
    part = gone + default_loom_part(room / "self", thread)
    rows = [LETTER] if layout == "mail" else []
    (port / "loom.md").write_text(part)
    (port / "owed.json").write_text(json.dumps(rows))
    code, built, why = loom._run_recipe(room / "self", thread, port / "owed.json", port / "loom.md",
                                        None, port / "core.md")
    assert code == 0, why
    core = (port / "core.md").read_text()
    opened = loom._wake_opening(core, built, gone, CARRY if layout == "carry" else "", "",
                                owed=layout == "mail", hand=False,
                                live_letter=LETTER["id"] if layout == "mail" else "")
    loom.write_wake(room, core, built, *opened[1:])
    # The README is in the prompt in every layout, and the start hook does not say it: Claude
    # Code replaces a hook's output over about 10,000 characters with a 2 KB preview.
    readme = (room / "self" / "threads" / thread / "README.md").read_text()
    title = next(line for line in readme.splitlines() if line.startswith("# "))
    heading = f"## threads/{thread}/README.md"
    assert heading in (port / "wake.md").read_text() and title in (port / "wake.md").read_text()
    assert heading not in jack.execute("start", room, "{}")
    assert (port / "received.md").read_text() == core + built


@pytest.fixture(params=[("work", "mail"), ("work", "carry"), ("inbox", "quiet"), ("inbox", "carry")],
                ids=lambda p: "-".join(p))
def body(request, tmp_path, monkeypatch):
    """A worker and the home thread's body alike, each booted on a wake that just fits,
    in the port layout the loom writes for its occasion (``_boot``)."""
    thread, layout = request.param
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
    _boot(room, thread, layout)
    wide = (room / "port" / "received.md").read_text()
    parts = nextboot.split(wide, thread)
    fixed = len(wide.encode()) - sum(len(parts.get(name, "").encode()) for name in ("Tree", "Letters"))
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(fixed - core_bytes(room / "self") + 60 + len(LETTER["body"]) * 4))
    _boot(room, thread, layout)
    received = nextboot.split((room / "port" / "received.md").read_text(), thread)
    assert nextboot.state(received[f"threads/{thread}/README.md"]) == "whole"
    # The carry's own Topics and Loom headings stay in the Loom part (recipe order).
    assert "none yet\n## Loom\nmain is ahead" in received["Loom"] if layout == "carry" else "Topics" not in received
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
    assert " whole → " in readme and readme.split(" whole → ", 1)[1].split(",")[0].endswith("folded")
    assert readme.endswith(" bytes on disk cut")
    assert "  ## Plan: whole → folded, 5 → 0 of 6 entries" in reason
    assert "## Now" not in reason
    assert "- total without letters" in reason
    assert reason.splitlines()[-1] == "- held at their received sizes, not measured: loom briefing, Held"
    # The same body stopping again with nothing changed passes, and so does one more
    # README line that changes no state: the key is the next boot's states, not its sizes.
    assert "next boot" not in _stop(room)
    _land(root, room, thread, rows + _row(6, 2000), now="- in flight\n- one more line\n")
    assert "next boot" not in _stop(room)
    # A trim shows its own effect: back to whole is not worse, so it passes silently.
    _land(root, room, thread, rows)
    assert "next boot" not in _stop(room)


def test_a_next_boot_notice_does_not_spend_the_first_stop_of_a_run_in_flight(body, tmp_path, monkeypatch):
    """A run in flight owns the stop: a one-shot next-boot notice waits, the hold
    returns the run's end, and the notice comes at the next stop with no run going.
    (Ledger: the gen 2 grok proof, 2026-12-21 — the size notice blocked stop #1 before _poll.)"""
    import os
    import signal
    import sys
    import threading
    import time
    import types

    from test_wishes import command

    from brr.daemon2.facts import Fact
    from brr.loom.runtime.home import home_of_room
    from brr.loom.runtime.ledger import append

    root, room, thread, rows = body
    # The stop has asked whether a run is in flight, and passed over the notice, once it
    # holds. A release before that is a stop with no run going, which rightly shows it.
    holding = threading.Event()

    def poll(*args, **kwargs):
        holding.set()
        return _REAL_POLL(*args, **kwargs)

    monkeypatch.setattr(jack, "_poll", poll)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    append(home_of_room(room), Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": STRAND, "gen": 1, "install": "aaaa",
        "shell": "grok", "core": "", "repos": []}))
    _land(root, room, thread, rows + _row(6, 2000))
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('working', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print('done line', flush=True)\n"
              "sys.exit(3)\n")
    out = command(types.SimpleNamespace(root=root), room, "run", "--name", "held", "--",
                  sys.executable, "-c", script, str(release))
    info = dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)
    rid, pid = info["run"].strip(), int(info["pid"])
    box = {}
    try:
        stopper = threading.Thread(target=lambda: box.setdefault("out", jack.execute("stop", room, "{}")))
        stopper.start()
        deadline = time.monotonic() + 60
        while stopper.is_alive() and not holding.wait(0.02) and time.monotonic() < deadline:
            pass
        assert holding.is_set(), "the next-boot notice spent the first stop of the run in flight"
        release.touch()
        stopper.join(60)
        assert not stopper.is_alive()
        payload = json.loads(box["out"])
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 3" in payload["reason"]
        assert "done line" in payload["reason"]
        assert "next boot of" not in payload["reason"]
        # The notice was not spent: with no run going, the next stop shows it once.
        assert f"next boot of {thread} if you rest now" in _stop(room)
    finally:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, TypeError, ValueError):
            pass


def test_the_stop_table_and_the_unease_line_count_the_same_cut(body, monkeypatch):
    """The room is one fact with one derivation: the stop's table and the unease line (and
    the compaction, which reads the unease's count) give the same cut for the same README,
    through the same budget (nextboot.recipe_limit) and the same count (nextboot.cut_of)."""
    from brr.loom.runtime import idle
    from brr.loom.runtime.home import Home
    root, room, thread, rows = body
    _land(root, room, thread, rows + _row(6, 2000))
    before, now, _budget, _kept, _tree = nextboot._measure(room, thread)
    assert now.cut > 0 and now.disk == len((room / "self" / "threads" / thread / "README.md").read_bytes())
    # Nothing patched: the loom's parts around the recipe are what this room received.
    assert idle.readme_cut(Home(root), [], thread, room / "self", room / "port", room)[:2] == (now.cut, now.disk)
    assert f", {now.cut} of {now.disk} bytes on disk cut" in _stop(room)


def test_the_stop_table_and_the_unease_line_read_the_selfs_recipe_not_the_seed(body):
    """The self's ``core/loom/wake`` is the source; the packaged seed only follows it. A
    self whose recipe fits the README tighter than the seed's is counted by its own recipe
    in both places, so the line and the compaction never name a cut the next boot will not have."""
    from brr.loom.runtime import idle
    from brr.loom.runtime.home import Home
    root, room, thread, rows = body
    _land(root, room, thread, rows + _row(6, 2000))
    _, seed, *_ = nextboot._measure(room, thread)
    recipe = room / "self" / "core" / "loom" / "wake"
    text = recipe.read_text(encoding="utf-8")
    guard = 'if __name__ == "__main__":'
    assert text.count(guard) == 1
    recipe.write_text(text.replace(guard, (
        "_seed_fit = fit_fixed\n\n\n"
        "def fit_fixed(parts, limit, extra, **named):\n"
        "    return _seed_fit(parts, limit - 1500, extra, **named)\n\n\n" + guard)), encoding="utf-8")
    getattr(idle, "_CUT", {}).clear()  # the cache is new; the old readme_cut must fail on the cut itself
    _, now, *_ = nextboot._measure(room, thread)
    assert now.cut > seed.cut
    assert idle.readme_cut(Home(root), [], thread, room / "self", room / "port", room)[:2] == (now.cut, now.disk)


def test_a_molt_preview_with_no_received_wake_names_the_sizes_it_reserved(body):
    """A port from before the received wake still has port/sizes.json: the preview reserves
    its loom parts, as idle.readme_cut does, and its last line says so instead of "not counted"."""
    _root, room, thread, _rows = body
    nextboot.received(room).unlink()
    (room / "port" / "sizes.json").write_text(json.dumps(
        {"parts": {"briefing": 3000, "generated": 1500, "held": 700}}), encoding="utf-8")
    table = nextboot.full(room, thread, "next step").splitlines()
    assert table[-1] == "- no received wake: the loom's own parts counted at 5200 bytes, from port/sizes.json"
    (room / "port" / "sizes.json").unlink()
    table = nextboot.full(room, thread, "next step").splitlines()
    assert table[-1] == "- no received wake: the loom's own parts are not counted"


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
    assert lines[-2].startswith("- total without letters ") and lines[-1].endswith("not measured: loom briefing, Held")
    # A carry that takes the README's room shows where it went, before the body molts on it.
    big = nextboot.full(room, thread, molt_part(room / "self", thread, None, handover + "c" * 400 + "\n"))
    assert "  ## Plan: folded, 0 of 5 entries" in big.splitlines() and "  ## Now: whole" in big.splitlines()
    loom = [int(line.split()[2]) for text in (small, big) for line in text.splitlines() if line.startswith("- Loom: ")]
    assert loom[1] - loom[0] == 400 - len("next step")
    # One the recipe cannot fit at all says so: the next body would boot on the minimal wake.
    huge = nextboot.full(room, thread, molt_part(room / "self", thread, None, handover + "c" * 1500 + "\n"))
    assert huge.startswith("Wake preview: the recipe cannot build the next boot (exit 3: over budget")
    assert huge.endswith("it boots on the minimal wake.\n")


def test_a_readme_section_named_like_a_part_stays_in_the_readme(body):
    """A README's own ``## People`` is the README's, with the loom's Wishes inserted after
    its Plan (insert_wishes) and before it; the People part after the tree is the part."""
    root, room, thread, rows = body
    _land(root, room, thread, rows + "\n## People\n- Ana reviews the fix\n")
    _boot(room, thread, "quiet")
    text = insert_wishes((room / "port" / "received.md").read_text(), "## Wishes\nw-1 · open\n")
    text = text.replace("## Loom\n", "## People\n### Ana\n## Loom\n", 1)
    readme = f"threads/{thread}/README.md"
    own = tuple(nextboot.sections((room / "self" / "threads" / thread / "README.md").read_text()))
    parts = nextboot.split(text, thread, own)
    assert "## Plan\n" in parts[readme] and "## People\n- Ana reviews the fix\n" in parts[readme]
    assert parts["Wishes"] == "## Wishes\nw-1 · open\n"
    assert parts["People"] == "## People\n### Ana\n"
    assert "next boot" not in _stop(room)
