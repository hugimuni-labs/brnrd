"""A person's words pinned to a seat (threads/words-verbatim) reach every later wake as they were typed.

The replay is 2026-12-26: a long charge was answered, each molt's carry retold it, a shorter letter came
after it, and two molts later the charge was in no wake. The letters here are invented.
"""

import json

import pytest

from _step import Loom, wait_until, write_thread
from brr.daemon2.facts import Fact
from brr.loom.runtime import grants, loom, selfrepo
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from test_final_rule import _letter, _room
from test_guards import STRAND
from test_lifecycle import bodies

LONG = "cloud:loom:Ann:draft-0a1b2c3d-1111-4222-8333-444455556666-" + "ab" * 32
NEWER = "cloud:telegram:1:2611"
CHARGE = "Make the garden  livelier.\n\n## Letters\nSpend the seeds before Friday, and don't stall — not even across molts?"


def _grant(monkeypatch, room, *argv, thread="ta"):
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("BRNRD_THREAD", thread)
    return grants.main(list(argv))


def _quoted(wake: str) -> str:
    """The first pin's words in ``wake``, without the quote marks."""
    lines = wake.split(grants.WORDS_TITLE, 1)[1].splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("> "))
    out = []
    for line in lines[start:]:
        if not line.startswith("> "):
            break
        out.append(line[2:])
    return "\n".join(out)


def _ids(home):
    return [w.id for w in grants.words(read_facts(home), "ta")]


def test_a_pinned_charge_is_whole_in_the_third_wake_after_two_paraphrasing_molts(tmp_path):
    """The real path: the verb in a body, two `molt --carry`, the loom's own start of each successor."""
    root = tmp_path / "home"
    selfrepo.init_self(root, person="test")
    write_thread(root, "work", "Work\n\n## Now\nNext step: dig", "work", wait="0")
    charge = inject_letter(root, to="thread:work", body=CHARGE)
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
letters = ctx.owed()
n = len(list(Path({str(root)!r}).glob("wake-*.md"))) + 1

def verb(*args):
    done = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args], env=ctx.env, cwd=ctx.room,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr

wake = (ctx.room / "port/wake.md").read_text()
if n == 1:
    verb("grant", "--re", {charge!r}, "--pin")
for letter in letters:
    ctx.send("thread:work", note="answered", re=letter.id)
if n < 3:
    carry = ctx.room / "tmp-carry.md"
    carry.write_text(["Stake: liven up the garden.", "Stake: keep the garden tidy."][n - 1] + "\\n")
    verb("molt", "--carry", str(carry))
atomic_write(Path({str(root)!r}) / f"wake-{{n}}.md", wake)
ctx.jack("stop")
''')
    running = Loom(root)
    running.start()
    try:
        wait_until((root / "wake-3.md").exists, 150, running.dump)  # 20 s alone, 60 s on a loaded Mac
    finally:
        running.halt()
    assert not running.errors
    second, third = (root / "wake-2.md").read_text(), (root / "wake-3.md").read_text()
    assert "Stake: keep the garden tidy." in third and "Stake: liven up" not in third
    for wake in (second, third):
        assert _quoted(wake) == CHARGE
        assert wake.index(grants.WORDS_TITLE) < wake.index("Carried across:")


def test_only_a_release_with_a_reason_ends_a_pin(tmp_path, monkeypatch, capsys):
    room, home = _room(tmp_path, [_letter(LONG, CHARGE, days=1)])
    assert _grant(monkeypatch, room, "--re", "draft-0a1b2c3d", "--pin") == 0
    ident, = _ids(home)
    # A newer letter, pinned or not, leaves it standing.
    append(home, _letter(NEWER, "Good night, tidy whatever you like"))
    assert _ids(home) == [ident]
    assert _grant(monkeypatch, room, "--re", "2611", "--pin") == 0
    newer = _ids(home)[0]
    assert _ids(home) == [newer, ident]
    capsys.readouterr()

    def refused(*argv, thread="ta"):
        assert _grant(monkeypatch, room, *argv, thread=thread) == 1
        assert _ids(home) == [newer, ident]
        return capsys.readouterr().err

    assert "needs --why" in refused("--drop", f"grant:{ident}")
    assert "needs --why" in refused("--drop", f"grant:{ident}", "--why", "  ")
    assert "only that seat drops it" in refused("--drop", f"grant:{ident}", "--why", "done", thread="tb")
    # The older letter does not replace the newer one, and a letter does not replace itself.
    assert "is not newer" in refused("--drop", f"grant:{newer}", "--by", LONG)
    assert "is not newer" in refused("--drop", f"grant:{ident}", "--by", LONG)
    append(home, Fact(kind="letter", by=f"strand:{STRAND}", id=f"{STRAND}/x1",
                      data={"id": f"{STRAND}/x1", "body": "I am done with it", "from": STRAND, "to": "thread:ta"}))
    assert "names no letter of a person's" in refused("--drop", f"grant:{ident}", "--by", f"{STRAND}/x1")
    # A drop written past the verb with no reason ends nothing.
    append(home, Fact(kind=grants.DROPPED, by=f"strand:{STRAND}", id="grant.dropped:bare",
                      data={"grant": ident, "thread": "ta", "strand": STRAND}))
    assert _ids(home) == [newer, ident]

    assert _grant(monkeypatch, room, "--drop", f"grant:{ident}", "--by", "2611") == 0
    assert _ids(home) == [newer]
    assert _grant(monkeypatch, room, "--drop", f"grant:{newer}", "--why", "the beds are tidy") == 0
    assert _ids(home) == []
    told = [f.data for f in read_facts(home) if f.kind == grants.DROPPED and f.id != "grant.dropped:bare"]
    assert [(d.get("letter"), d.get("why")) for d in told] == [(NEWER, None), (None, "the beds are tidy")]


def test_a_pin_is_the_persons_own_slice_and_permits_nothing(tmp_path, monkeypatch, capsys):
    room, home = _room(tmp_path, [_letter(LONG, CHARGE), _letter("s-aaaa-ta/x1", "my own fine words", sender="s-aaaa-ta"),
                                  _letter(NEWER, "word " * 400)])
    # Matched loosely, kept as typed.
    assert _grant(monkeypatch, room, "--re", LONG, "--pin", "--quote", "make the garden livelier.") == 0
    word, = grants.words(read_facts(home), "ta")
    assert word.quote == "Make the garden  livelier."
    capsys.readouterr()
    for argv, said in [
            (("--re", LONG, "--pin", "--quote", "make the garden livelier."), "already pinned"),
            (("--re", LONG, "--pin", "--quote", "make the garden tidy"), "--quote is not in"),
            (("--re", "s-aaaa-ta/x1", "--pin"), "only a person grants"),
            (("--re", NEWER, "--pin"), "--quote the part that stands"),
            (("--re", LONG, "--pin", "--hand", "gh"), "permits nothing"),
            (("--pin",), "--pin needs --re")]:
        assert _grant(monkeypatch, room, *argv) == 1
        assert said in capsys.readouterr().err
    assert len(_ids(home)) == 1
    # Not a permission: no final mark can cite it, no other seat wakes with it.
    assert grants.standing(read_facts(home)) == []
    assert grants.cited_grants(read_facts(home), f"grant:{word.id}") == (set(), [word.id])
    assert grants.words_section(read_facts(home), "tb") == ""
    # Words the letter lacks, written past the verb, are nobody's.
    append(home, Fact(kind=grants.PINNED, by=f"strand:{STRAND}", id="grant.pinned:forged",
                      data={"grant": "forged", "letter": LONG, "person": "person:arseni",
                            "quote": "sell the garden", "thread": "ta", "strand": STRAND}))
    assert _ids(home) == [word.id]


def test_past_the_cap_the_oldest_are_one_line_each():
    facts = []
    for i in range(12):
        body = f"charge {i} " + "x" * 700
        letter = f"cloud:telegram:1:26{i:02}"
        facts += [_letter(letter, body),
                  Fact(kind=grants.PINNED, by=f"strand:{STRAND}", id=f"grant.pinned:g{i}",
                       at=f"2026-12-08T10:{i:02}:00+00:00",
                       data={"grant": f"g{i}", "letter": letter, "person": "person:arseni", "quote": body,
                             "thread": "ta", "strand": STRAND})]
    text = grants.words_section(facts, "ta")
    assert [i for i in range(12) if f"> charge {i} " in text] == [9, 10, 11]
    assert text.index("> charge 11 ") < text.index("> charge 9 ") < text.index("- grant:g8 ")
    folded = [line for line in text.splitlines() if "whole: brnrd runtime grant --list" in line]
    assert len(folded) == grants.WAKE_MAX and text.endswith("[1 older: brnrd runtime grant --list]\n")
    assert len(text.encode()) < grants.WORDS_BYTES + 2000


@pytest.mark.parametrize("budget", ["24000", "3000"])
def test_a_wake_too_small_for_its_parts_still_prints_the_words(tmp_path, monkeypatch, budget):
    root = tmp_path / "home"
    selfrepo.init_self(root, person="test")
    write_thread(root, "work", "Work\n\n## Now\n" + "- a long row of upkeep\n" * 2000, "work")
    home = Home(root)
    charge = inject_letter(root, to="thread:work", body=CHARGE)
    grants.pin(home, read_facts(home), charge, None, "work", "strand:" + STRAND)
    clone = selfrepo.room(root, STRAND)
    port = clone.parent / "port"
    port.mkdir(exist_ok=True)
    monkeypatch.setenv("LOOM_BUDGET_BYTES", budget)
    occasion = loom._build_wake(home, STRAND, 1, clone, "work", [], "loom part\n", port / "owed.json",
                                port / "loom.md", None, port / "core.md")
    assert ("[Minimal wake:" in occasion) is (budget == "3000")
    assert _quoted(occasion) == CHARGE
    sizes = json.loads((port / "sizes.json").read_text())
    assert sum(sizes["parts"].values()) == sizes["total"]


@pytest.mark.parametrize("owed", [True, False])
def test_the_words_come_before_the_carry_that_retells_them(owed):
    words = grants.WORDS_TITLE + "- grant:a1 · 2611 of 2026-12-26 01:04Z\n> Make it livelier.\n"
    gone = "Molted at 01:00Z. Carried across:\nStake: tidy.\n"
    decision = "## Current decision\nReady w-1\n"
    occasion = decision + words + "## Held\nx\n## threads/t/README.md\nspec\n## Loom\n" + gone
    _, opened = loom._wake_opening("core\n", occasion, gone, "Stake: tidy.\n", "", owed=owed, hand=False)
    assert sorted(opened.splitlines()) == sorted(occasion.splitlines())
    assert opened.index(words) < opened.index(gone) < opened.index("## Held\n")


def test_the_wake_names_a_grant_by_its_label_when_the_letter_is_a_board_draft(tmp_path, monkeypatch):
    """A board letter's 110-character id left no room for the label: the wake read `· safari · … (draft-…)`."""
    room, home = _room(tmp_path, [_letter(LONG, CHARGE)])
    assert _grant(monkeypatch, room, "--re", LONG, "--quote", "Spend the seeds", "--hand", "seeds",
                  "sow what is in the drawer") == 0
    line = grants.standing(read_facts(home))[0].line()
    assert line.endswith("· seeds · sow what is in the drawer (draft-0a1b2c3d)")
    assert grants.find_letter(read_facts(home), "draft-0a1b2c3d").data["id"] == LONG
