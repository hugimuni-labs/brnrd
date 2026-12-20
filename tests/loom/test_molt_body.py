"""A body chooses its successor's body, with a reason, and the board says so (issue 3074, item 3)."""

import subprocess
import sys

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import inject_letter
from brr.loom.runtime.loom import _uncached_wake_choice
from brr.loom.runtime.seatmodel import chosen
from brr.loom.runtime.selfrepo import init_self

from _step import Loom, mail, wait_until, write_thread


def _lease(thread, strand, gen=1):
    return Fact(kind="lease", by="loom:a", id=f"lease:{thread}:{strand}:{gen}",
                data={"thread": thread, "strand": strand, "gen": gen, "shell": "claude", "core": ""})


def _molt(strand, body, reason="smaller task", gen=1):
    return Fact(kind="reincarnate", by=f"strand:{strand}", id=f"{strand}/m{gen}",
                data={"strand": strand, "gen": gen, "why": "Carried across the molt.",
                      "body": body, "body_reason": reason})


def _moved(thread, shell):
    return Fact(kind="body.moved", by="loom:a", id=f"moved:{thread}:{shell}",
                data={"thread": thread, "to_shell": shell, "to_core": ""})


def test_a_molt_naming_a_body_chooses_the_next_lease_with_its_reason():
    facts = [_lease("work", "s-x"), _molt("s-x", "claude/sonnet", "a review, not a build")]
    assert _uncached_wake_choice(facts, "work") == ("claude", "sonnet", "chosen by brnrd: a review, not a build")
    assert chosen("chosen by brnrd: a review, not a build", "sonnet") == "chosen by brnrd: a review, not a build"


def test_it_holds_for_one_lease_and_only_on_its_own_thread():
    facts = [_lease("work", "s-x"), _lease("other", "s-y"), _molt("s-y", "codex")]
    assert _uncached_wake_choice(facts, "work") is None
    assert _uncached_wake_choice(facts, "other")[:2] == ("codex", "")
    # The successor keeps the strand at the next gen; its own lease ends the choice.
    assert _uncached_wake_choice(facts + [_lease("other", "s-y", gen=2)], "other") is None


def test_the_newer_of_a_molt_choice_and_a_fuel_move_wins():
    before = [_lease("work", "s-x"), _moved("work", "codex"), _molt("s-x", "claude/sonnet")]
    assert _uncached_wake_choice(before, "work")[2].startswith("chosen by brnrd")
    after = [_lease("work", "s-x"), _molt("s-x", "claude/sonnet"), _moved("work", "codex")]
    assert _uncached_wake_choice(after, "work") == ("codex", "", "quota recovery")


def test_molt_refuses_a_body_without_a_reason_and_a_reason_without_a_body(tmp_path):
    for flags, said in ((["--body", "claude/sonnet"], "--reason"), (["--reason", "why"], "--body")):
        proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "molt", "--room", str(tmp_path),
                               "--why", "x", *flags], capture_output=True, text=True)
        assert proc.returncode != 0
        assert said in proc.stderr


@pytest.mark.parametrize("stay", [False, True])
def test_a_molt_with_a_body_wakes_its_successor_there_and_runtime_body_lists_choices(tmp_path, stay):
    from test_lifecycle import bodies
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "work", "Work\n\n## Now", "work", wait="0")
    bodies(root, f'''import subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
ctx.owed()
shown = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "body", "--room", str(ctx.room)],
                       capture_output=True, text=True, env=ctx.env, cwd=ctx.room)
(ctx.room.parent / "body.out").write_text(shown.stdout + shown.stderr)
# Only the first session requests a molt; returning to the pin answers.
if (ctx.room.parent / "molt.out").exists():
    for letter in ctx.owed():
        ctx.send("thread:work", note="answered on the pin", re=letter.id)
else:
    molt = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "molt", "--room", str(ctx.room),
         "--why", "hand over", "--body", "other/small", "--reason", "a short reply needs no large model",
         *{(["--stay"] if stay else [])!r}],
        capture_output=True, text=True, env=ctx.env, cwd=ctx.room, check=True)
    (ctx.room.parent / "molt.out").write_text(molt.stderr)
''')
    folder = root / "loom/bodies/other"
    folder.mkdir(parents=True)
    (folder / "jack").write_text("hand\n")
    script = folder / "run"
    script.write_text('''#!/usr/bin/env python3
import sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
for letter in ctx.owed():
    ctx.send("thread:work", note="answered by " + sys.argv[2], re=letter.id)
''')
    script.chmod(0o755)
    inject_letter(root, to="thread:work", body="hand this to a smaller body")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: not mail(root, loom.facts(), "work"), 20, loom.dump)
        leases = [f for f in loom.facts() if f.kind == "lease" and f.data.get("thread") == "work"]
        assert [(f.data["shell"], f.data["core"]) for f in leases][-1] == ("other", "small")
        assert leases[-1].data["body_source"] == "chosen by brnrd: a short reply needs no large model"
        molt = next(f for f in loom.facts() if f.kind == "reincarnate")
        assert molt.data["body"] == "other/small"
        assert molt.data.get("continuation") == ("other/small" if stay else None)
        notice = (root / "rooms/molt.out").read_text()
        assert ("The seat pin and standing continuation still apply" in notice) is not stay
        from brr.loom.runtime.project import fold
        wait_until(lambda: "work" not in fold(loom.facts()).holder, 15, loom.dump)
        inject_letter(root, to="thread:work", body="a later wake after rest")
        wait_until(lambda: len([f for f in loom.facts() if f.kind == "lease" and f.data["thread"] == "work"]) == 3,
                   15, loom.dump)
        latest = next(f for f in reversed(loom.facts()) if f.kind == "lease" and f.data["thread"] == "work")
        assert latest.data["shell"] == ("other" if stay else "fake")
    finally:
        loom.halt()
    assert not loom.errors
    shown = next(root.rglob("body.out")).read_text()
    assert "now: fake" in shown
    assert "to switch: brnrd runtime molt" in shown


@pytest.mark.parametrize("fenced", [False, True])
def test_a_stale_molt_cannot_change_the_standing_continuation(fenced):
    from dataclasses import replace

    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.project import fold

    first = _lease("work", "s-old")
    valid = _molt("s-old", "claude/fable")
    valid.data["continuation"] = "claude/fable"
    stale = _molt("s-old", "claude/opus")
    stale.data["continuation"] = "claude/opus"
    stale = replace(stale, id="s-old/stale")
    boundary = (_lease("work", "s-new", gen=2) if fenced else
                Fact(kind="released", by="loom:a", id="released:old", data=first.data))
    first, valid, boundary, stale = [
        replace(fact, at=f"2026-12-19T22:00:0{index}+00:00")
        for index, fact in enumerate((first, valid, boundary, stale))
    ]
    view = LedgerView([first, valid])
    assert fold(view).continuations["work"] == "claude/fable"
    view.extend([boundary, stale])
    assert fold(view).continuations["work"] == "claude/fable"
    assert stale.id not in {fact.id for fact in fold(view).accepted}
