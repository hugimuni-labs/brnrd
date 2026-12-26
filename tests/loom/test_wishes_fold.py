"""The generated Wishes give way to the thread's README before the recipe cuts it.

The inbox wake of 2026-12-25 fitted its budget, so nothing folded: 12202 bytes of
Wishes were printed whole over 97 bytes of a 77178-byte README, all of them the cut's receipt.
"""
import json
from io import StringIO

import pytest

from brr.loom.runtime import nextboot
from brr.loom.runtime import wishes as wishes_module
from brr.loom.runtime.selfrepo import core_bytes, run_wake, wishes_foldable
from test_wishes import heard, ledger  # noqa: F401  (fixture)

FOLD = "Whole in brnrd runtime wishes --thread work.]"
# That wake's port/sizes.json and received.md.
README, WISHES, GENERATED, HELD, BRIEFING, CORE, BUDGET = 77178, 12202, 14704, 7856, 7008, 13926, 16358


def readme(seat, size: int) -> str:
    text = "# work\n\nThe spec.\n\n## Now\n"
    row = "- a row the next body needs, in its own words\n"
    text += row * ((size - len(text)) // len(row))
    text += "x" * (size - len(text) - 1) + "\n"
    (seat / "self/threads/work/README.md").write_text(text)
    return text


def boot(seat, tmp_path, owed=None):
    """``(code, wake, sizes, README bytes shown)`` through run_wake."""
    out, err, sizes = StringIO(), StringIO(), tmp_path / "sizes.json"
    code = run_wake(seat, "work", owed, stdout=out, stderr=err, sizes=sizes)
    disk = (seat / "self/threads/work/README.md").read_text()
    shown = len(disk.encode()) - nextboot.shape(out.getvalue(), "work", disk).cut
    named = json.loads(sizes.read_text()) if sizes.is_file() else {}
    if code == 0:
        assert named["total"] == len(out.getvalue().encode()) == sum(named["parts"].values())
    return code, out.getvalue(), named, shown


def test_the_inbox_wake_of_2026_12_25_shows_its_readme(ledger, tmp_path, monkeypatch):
    _home, seat = ledger
    section = "## Wishes\n" + "w-aaaaaaaaaaaa: a wish\n" * 400
    section += "x" * (WISHES - len(section) - 1) + "\n"
    assert len(section.encode()) == WISHES
    monkeypatch.setattr(wishes_module, "wake_wishes", lambda *args, **kwargs: section)
    owed = tmp_path / "owed.json"

    def letter(size: int) -> None:
        owed.write_text(json.dumps([{"id": "s-1/a", "from": "person:test", "reply_to": "-", "body": "x" * size}]))

    # What this fixture's parts take around the README, so the pinned budget leaves it what that wake did.
    readme(seat, 200)
    letter(1)
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "1000000")
    _, _, whole, _ = boot(seat, tmp_path, owed)
    parts = whole["parts"]
    loom = parts["briefing"] + parts["generated"] + parts["held"]
    limit = BRIEFING + GENERATED + HELD + BUDGET - CORE
    recipe = limit + core_bytes(seat / "self") - loom
    fixed = sum(parts[name] for name in parts
                if name not in ("briefing", "generated", "held", "readme", "tree"))
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(limit))
    readme(seat, README)
    letter(1 + recipe - fixed - 97 - 60)

    with monkeypatch.context() as before:
        before.setattr("brr.loom.runtime.selfrepo._readme_hidden", lambda *args: 0)
        code, wake, sizes, shown = boot(seat, tmp_path, owed)
    assert code == 0 and section in wake and "folded" not in sizes
    assert shown < 100  # the defect: the list whole, the README a receipt

    code, wake, sizes, after = boot(seat, tmp_path, owed)
    assert code == 0 and sizes["folded"] == ["wishes"]
    assert FOLD in wake and f"[Folded {WISHES} bytes to fit." in wake
    assert after > WISHES - 300
    print(f"README bytes shown: {shown} -> {after} of {README}")


@pytest.fixture
def busy(ledger, tmp_path, monkeypatch):
    """A thread with six wishes, and the budget at which its README just fits whole."""
    home, seat = ledger
    for index in range(6):
        heard(home, seat, f"Wish number {index} with a line long enough to weigh")
    readme(seat, 6000)
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "1000000")
    _, _, sizes, _ = boot(seat, tmp_path)
    return seat, sizes["total"] - sizes["parts"]["tree"] - core_bytes(seat / "self")


def test_a_readme_that_fits_leaves_the_wishes_whole(busy, tmp_path, monkeypatch):
    seat, fits = busy
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(fits + 200))
    code, wake, sizes, shown = boot(seat, tmp_path)
    assert code == 0 and shown == 6000
    assert all(f"Wish number {index}" in wake for index in range(6))
    assert "folded" not in sizes and FOLD not in wake
    # What a fold would give back, for the next boot's estimate: the section less its one line.
    section = "## Wishes\n" + wake.split("## Wishes\n")[1].split("\n## ")[0] + "\n"
    assert sizes["foldable"] == wishes_foldable("work", section) > 0


def test_any_cut_folds_the_wishes_and_only_them(busy, tmp_path, monkeypatch):
    seat, fits = busy
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(fits - 400))
    code, wake, sizes, shown = boot(seat, tmp_path)
    assert code == 0 and shown == 6000
    assert "Wish number" not in wake.split("## Wishes\n")[1].split("\n## ")[0]
    assert FOLD in wake and sizes["folded"] == ["wishes"] and "foldable" not in sizes


RECIPE = """\
import json, os, sys
budget = int(os.environ["LOOM_BUDGET_BYTES"])
with open(os.environ["RUNS"], "a") as log:
    log.write(f"{budget}\\n")
with open(os.environ["RUNS"]) as log:
    again = len(log.readlines()) > 1
if again and os.environ["AGAIN"] == "refused":
    print("over budget", file=sys.stderr)
    sys.exit(3)
out = "## threads/work/README.md\\n[Cut 6000 of 6000 README bytes (0-byte budget). Whole on disk.]\\n## Letters\\n"
with open(os.environ["LOOM_SIZES"], "w") as sizes:
    json.dump({"readme": len(out)}, sizes)
sys.stdout.write(out)
"""


@pytest.mark.parametrize("again", ["refused", "no gain"])
def test_a_fold_that_buys_no_readme_is_undone(busy, tmp_path, monkeypatch, again):
    """The first wake stands, list whole and sizes its own, when the second is refused or shows no more."""
    seat, _fits = busy
    recipe, runs, sizes = tmp_path / "recipe.py", tmp_path / "runs", tmp_path / "s.json"
    recipe.write_text(RECIPE)
    monkeypatch.setenv("RUNS", str(runs))
    monkeypatch.setenv("AGAIN", again)
    out, err = StringIO(), StringIO()
    assert run_wake(seat, "work", recipe=recipe, stdout=out, stderr=err, sizes=sizes) == 0
    assert len(runs.read_text().split()) == 2 and err.getvalue() == ""
    assert "Wish number 5" in out.getvalue() and FOLD not in out.getvalue()
    named = json.loads(sizes.read_text())
    assert "folded" not in named and "readme" in named["parts"]
    assert named["total"] == len(out.getvalue().encode())


def test_a_refused_wake_still_folds_the_looms_parts(busy, tmp_path, monkeypatch):
    seat, fits = busy
    owed = tmp_path / "owed.json"
    room_left = fits - 6000
    # A letter is never cut: this one is refused with the wishes whole and fits without them.
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(room_left + 1000))
    owed.write_text(json.dumps([{"id": "s-1/a", "from": "person:test", "reply_to": "-", "body": "x" * 1200}]))
    code, wake, sizes, _ = boot(seat, tmp_path, owed)
    assert code == 0 and "wishes" in sizes["folded"] and FOLD in wake
    owed.write_text(json.dumps([{"id": "s-1/a", "from": "person:test", "reply_to": "-", "body": "x" * 90000}]))
    assert boot(seat, tmp_path, owed)[0] == 3
