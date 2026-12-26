"""The goal floor is reserved and never cut, and a landing past 8192 bytes is refused.

The floor is the Held lines a body must see: the goal, its now, each open attempt
and who that attempt waits on. Yours, judged rows and the score stay cuttable.
"""

from __future__ import annotations

import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import selfrepo, verbs_wishes
from brr.loom.runtime.home import Home
from brr.loom.runtime.idle import goal_tree
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.merge import SendError, send_to_self
from brr.loom.runtime.selfrepo import fit_held, floor_facts, held_floor, minimal_wake

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
SCRIPT = selfrepo.seed_root() / "core" / "immune.d" / "55-floor"
_DISCOVERY = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE",
}

assert Path(selfrepo.__file__).resolve().is_relative_to(ROOT)
assert SCRIPT.is_file() and SCRIPT.stat().st_mode & 0o111


def test_the_empty_held_line_is_41_bytes():
    text = fit_held([], [], [], 8192)
    assert text == "## Held\nNo goals or queue rows recorded.\n"
    assert len(text.encode("utf-8")) == 41


def test_a_goal_link_with_no_home_is_not_a_floor():
    assert held_floor(None) == ""
    assert selfrepo.floor_refusal(None, facts=[], extra=Fact(kind="wish.goal", by="t", id="x", data={})) is None


def test_an_attempt_row_names_who_it_waits_on_and_the_now_line_does_not():
    row = {
        "id": "earning", "stands": "s", "next": "n", "now": "the route", "stake": "k",
        "asks": [{"wish": "w-ask", "line": "a key", "blocks": "w-try", "waits": "operator",
                  "at": "2026-12-14T16:12:00Z"}],
        "trying": [{"wish": "w-try", "line": "the entry", "expect": "a submission",
                    "by": "2027-01-08T16:00:00Z", "cost": "a day", "overdue": False, "moved": 0,
                    "park": "ci:hugimuni-labs/brnrd@abc"}],
        "judged": [], "score": {},
    }
    tree = "\n".join(goal_tree(row))
    assert "  trying · w-try:" in tree
    assert "waits on operator: w-ask · ci:hugimuni-labs/brnrd@abc" in tree
    now = next(line for line in tree.splitlines() if line.startswith("  mine · now:"))
    assert "waits on" not in now
    assert "  yours · w-ask:" in tree
    floor = [line for line in tree.splitlines() if line.startswith(selfrepo._FLOOR_STARTS)]
    assert all(not line.startswith("  yours ·") for line in floor)
    assert any(line.startswith("  trying ·") for line in floor)


def test_a_floor_past_the_budget_names_the_cuts():
    now = "N" * 400
    goal = (
        f"goal earning: next: two · stake: three\n  mine · now: {now}\n"
        "  trying · w-try: by 2027-01-08"
        " · waits on operator: w-ask\n"
        "  yours · w-ask: a key · since 2026-12-14\n"
    )
    pile = "pile: 12 open wishes · untouched >30d 4\n  w-loose 40d somewhere"
    held = fit_held([goal, pile], ["ask w-1 · a key"], ["held w-q · work\n  1. [open] a row\n"], 80)
    for line in (now, "goal earning:", "  mine · now:", "  trying · w-try: by 2027-01-08 · waits on operator: w-ask"):
        assert line in held
    assert "yours ·" not in held
    assert "pile:" not in held
    assert "w-loose" not in held
    assert "[Cut 1 goal rows. Whole in goals/.]" in held
    assert "[1 more open asks. Whole in brnrd runtime asks.]" in held
    assert "wish --line or --parent" in held
    assert "[Cut 1 queue rows. Whole in brnrd runtime wishes.]" in held
    assert len(held.encode("utf-8")) > 80
    wide = fit_held([goal], [], [], 8192)
    assert "  yours · w-ask:" in wide
    assert "waits on operator: w-ask" in wide
    short = "goal earning: one · next: two · stake: three\n  mine · now: here\n  no open attempt: ask"
    block = selfrepo._floor_block([short, pile])
    held = fit_held([short, pile], ["ask w-1 · a key"], ["held w-q · work"], len(block.encode("utf-8")) + 1)
    assert "goal earning:" in held and "mine · now: here" in held
    assert "[Cut 1 goal rows. Whole in goals/.]" in held
    assert "[1 more open asks. Whole in brnrd runtime asks.]" in held
    assert "[Cut 1 queue rows. Whole in brnrd runtime wishes.]" in held


def test_a_floor_larger_than_its_budget_is_returned_whole():
    now = "N" * 500
    goal = (f"goal earning: one · next: two · stake: three\n  yours · w-ask: a key · since 2026-12-14\n"
            f"  mine · now: {now}\n  no open attempt: ask\n  judged 1 · came true 0")
    held = fit_held([goal], [], ["held w-1 · work"], 80)
    assert held.startswith("## Held\n")
    assert now in held
    assert "yours ·" not in held
    assert "judged 1" not in held
    assert "held w-1" not in held
    assert len(held.encode("utf-8")) > 80


def test_a_goal_shrinks_to_its_floor_and_the_queue_count_stays():
    floor = "goal earning: one · next: two · stake: three\n  mine · now: here\n  no open attempt: ask"
    row = floor + "\n  yours · w-ask: a key · since 2026-12-14\n  stop · verdict " + "y" * 200
    heading = len("## Held\n".encode())
    floor_bytes = len((floor + "\n").encode())
    short = len("[Cut 1 queue rows. Whole in brnrd runtime wishes.]\n".encode())
    budget = heading + floor_bytes + short
    queue = ["held w-1 · work\n  1. [open] " + "z" * 80 + "\n"]
    held = fit_held([row], [], queue, budget)
    assert "mine · now: here" in held
    assert "yours ·" not in held and "stop ·" not in held
    assert "[Cut 1 queue rows. Whole in brnrd runtime wishes.]" in held
    assert len(held.encode("utf-8")) <= budget


def _env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _DISCOVERY}
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def init_home(path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "init", "--home", str(path)],
        cwd=ROOT, env=_env(), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr + proc.stdout


def goal_file(now: str, name: str = "earning") -> str:
    return (f"---\nstatus: active\nstands: one\nnext: two\nnow: {now}\nstake: three\n---\n# {name}\n")


def commit_goal(repo: Path, now: str, name: str = "earning") -> None:
    path = repo / "goals" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(goal_file(now, name), encoding="utf-8")
    selfrepo.git(repo, "add", "--", f"goals/{name}.md")
    selfrepo.git(repo, "commit", "-m", f"goal {name} {len(now)}")


def floor_of(repo: Path) -> str:
    return held_floor(Home(repo.parent), [], repo=repo, tip="HEAD")


def land_exact(repo: Path, target: int, name: str = "earning") -> str:
    """Commit a goal whose no-attempt floor is ``target`` bytes. Returns the text."""
    commit_goal(repo, "N", name)
    size = len(floor_of(repo).encode("utf-8"))
    gap = target - size
    assert gap >= 0, size
    commit_goal(repo, "N" * (1 + gap), name)
    text = floor_of(repo)
    assert len(text.encode("utf-8")) == target, len(text.encode("utf-8"))
    return text


def script_text(repo: Path) -> str:
    proc = subprocess.run([sys.executable, str(SCRIPT), "--print", str(repo), "HEAD"],
                          capture_output=True, env=_env())
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.decode("utf-8")


def test_the_gate_measures_the_same_floor_as_the_wake(tmp_path: Path):
    init_home(tmp_path)
    repo = tmp_path / "self"
    text = land_exact(repo, 900)
    assert script_text(repo) == text
    assert "  mine · now: " in text and "  no open attempt:" in text
    assert "…" in text


def test_the_exit_3_retry_holds_the_floor(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "600")
    init_home(tmp_path)
    home = Home(tmp_path)
    repo = tmp_path / "self"
    now = "N" * 180
    commit_goal(repo, now)
    thread = home.main_thread()
    append(home, Fact(kind="letter", id="p-test/one", by="person:test",
                      data={"id": "p-test/one", "from": "p-test", "to": f"thread:{thread}"}))
    append(home, Fact(kind="wish", id="w-held", by="person:test",
                      data={"wish": "w-held", "from": "person", "thread": thread,
                            "line": "keep the goal", "says": [{"letter": "p-test/one"}]}))
    append(home, Fact(kind="wish.goal", id="try-held", by="strand:s-aaaa-floor",
                      data={"wish": "w-held", "goal": "earning", "by": "2027-01-08T16:00:00Z",
                            "expect": "a submission", "because": "the goal", "cost": "a day"}))
    clone = selfrepo.room(tmp_path, "s-aaaa-floor")
    seen: list = []
    real_fit = selfrepo.fit_held

    def spy(*args, **kwargs):
        text = real_fit(*args, **kwargs)
        seen.append((kwargs.get("queue_limit"), text))
        return text

    real_run = selfrepo.subprocess.run
    calls = {"n": 0}

    def fake(argv, *args, **kwargs):
        if any(str(part).endswith("core/loom/wake") for part in argv):
            calls["n"] += 1
            code = 3 if calls["n"] == 1 else 0
            return subprocess.CompletedProcess(argv, code, stdout=b"", stderr=b"")
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(selfrepo, "fit_held", spy)
    monkeypatch.setattr(selfrepo.subprocess, "run", fake)
    out = StringIO()
    assert selfrepo.run_wake(clone, thread, stdout=out) == 0
    assert [limit for limit, _ in seen] == [None, 0]
    assert now in seen[1][1] and "goal earning:" in seen[1][1]
    wake = out.getvalue()
    assert "  trying · w-held: by 2027-01-08" in wake
    assert now in wake and "goal earning:" in wake and "  mine · now:" in wake


def test_minimal_wake_with_a_floor_names_both_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "400")
    init_home(tmp_path)
    clone = tmp_path / "self"
    floor = "## Held\n" + "N" * 800 + "\n"
    owed = tmp_path / "owed.json"
    owed.write_text("[]")
    part = tmp_path / "part"
    part.write_text("loom part\n")
    _core, occasion = minimal_wake(clone, "inbox", owed, part, None, "wake exited 3: over", floor=floor)
    assert f"Floor {len(floor.encode())} bytes, budget 400 bytes." in occasion
    assert "N" * 800 in occasion
    assert "Cut: threads/inbox/README.md, wishes, topics, people and the tree" in occasion
    assert "held," not in occasion.split("## Loom", 1)[0]


def test_an_over_size_floor_still_boots(tmp_path, monkeypatch):
    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import letter_owners
    from _step import Loom, kill_bodies, wait_until, write_thread

    root = tmp_path / "home"
    write_thread(root, "work", "The ask", "answer-fast", wait="0")
    now = "N" * 800
    commit_goal(root / "self", now)
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "400")
    ident = inject_letter(root, to="thread:work", body="begin")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: letter_owners(loom.facts(), main_snapshot(loom.home))[ident].done, 20, loom.dump)
        facts = loom.facts()
        assert any(f.kind == "wake.fallback" and f.data.get("want") == "minimal" for f in facts)
        assert not any(f.kind == "attempt.ended" and f.data["evidence"].get("home_failure") for f in facts)
        wake = next((loom.home.room(f.data["strand"]) / "port/wake.md").read_text()
                    for f in facts if f.kind == "wake.fallback" and f.data.get("want") == "minimal")
        assert now in wake
        assert "Floor " in wake and "budget 400 bytes." in wake
        assert "Cut: threads/work/README.md, wishes, topics, people and the tree" in wake
        assert "README.md, held," not in wake
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_one_byte_over_the_room_refuses_at_send_self_and_at_the_gate(tmp_path: Path):
    from test_merge import commit, git, published, room, write

    bare = published(tmp_path)
    home = tmp_path / "home"
    guarded = room(bare, home / "rooms" / "strand" / "self", "strand/floor")
    outside = room(bare, tmp_path / "outside", "strand/hook")
    text = land_exact(guarded, 8192)
    assert script_text(guarded) == text
    assert floor_facts(text) is None
    before = git(bare, "rev-parse", "main").stdout
    assert send_to_self(guarded).status == "merged"
    # The gate accepted 8192. One more byte of the same now is the refusal.
    landed = git(bare, "rev-parse", "main").stdout
    assert landed != before
    write(guarded, "goals/earning.md", goal_file("N" * (text.split("mine · now: ", 1)[1].split("\n", 1)[0].count("N") + 1)))
    commit(guarded, "one byte over")
    over = floor_of(guarded)
    assert len(over.encode("utf-8")) == 8193
    message = floor_facts(over)
    assert message == "floor 8193 bytes\nroom 8192 bytes\nopen attempts: earning 0\n"
    with pytest.raises(SendError) as raised:
        send_to_self(guarded)
    assert str(raised.value) == message
    assert git(bare, "rev-parse", "main").stdout == landed
    # The path guard does not run outside rooms/<strand>/self. The gate does.
    # outside was cloned before the goal landed, so an add of the same path
    # conflicts on rebase and never reaches the hook. Start from that main.
    git(outside, "fetch", "origin", "main")
    git(outside, "reset", "--hard", "origin/main")
    write(outside, "goals/earning.md", (guarded / "goals" / "earning.md").read_text(encoding="utf-8"))
    commit(outside, "one byte over, pushed raw")
    refused = send_to_self(outside)
    assert refused.status == "refused"
    assert "55-floor: floor 8193 bytes" in refused.stderr
    assert "55-floor: room 8192 bytes" in refused.stderr
    assert "55-floor: open attempts: earning 0" in refused.stderr
    assert "trim" not in refused.stderr.lower() and "should" not in refused.stderr.lower()
    assert git(bare, "rev-parse", "main").stdout == landed


def test_an_attempt_link_past_the_room_is_refused(tmp_path, monkeypatch, capsys):
    init_home(tmp_path)
    repo = tmp_path / "self"
    land_exact(repo, 8192)
    home = Home(tmp_path)
    append(home, Fact(kind="letter", id="p-test/one", by="person:test",
                      data={"id": "p-test/one", "from": "p-test", "to": "thread:inbox"}))
    append(home, Fact(kind="wish", id="w-try", by="person:test",
                      data={"wish": "w-try", "from": "person", "thread": "inbox",
                            "line": "y" * 50, "says": [{"letter": "p-test/one"}]}))
    monkeypatch.setattr(verbs_wishes, "_context", lambda args: (home, "strand:s-aaaa-work", "inbox"))
    code = verbs_wishes._wish([
        "w-try", "--goal", "earning",
        "--because", "it should move",
        "--expect", "x" * 70,
        "--by", "2026-12-20T00:00:00Z",
        "--cost", "z" * 40,
    ])
    err = capsys.readouterr().err
    assert code == 1
    assert err.startswith("floor ")
    assert "room 8192 bytes\n" in err
    assert "open attempts: earning 1\n" in err
    assert "trim" not in err.lower() and "reduce" not in err.lower()
    assert not any(fact.kind == "wish.goal" for fact in read_facts(home))



def test_seeded_wake_folds_only_a_now_this_seat_already_saw(tmp_path):
    from brr.loom.runtime import loom
    from brr.loom.runtime.lifecycle import main_tip
    from brr.loom.runtime.ledger import inject_letter

    init_home(tmp_path)
    home = Home(tmp_path)
    repo = tmp_path / "self"
    thread = home.main_thread()
    strand = "s-aaaa-floor"
    note = "2026-12-26. " + "The new direction stays whole on its first wake. " * 8
    commit_goal(repo, note)
    picks = {}
    for ident, line in (("w-pick", "Write the plan"), ("w-park", "Wait for the result")):
        letter = inject_letter(tmp_path, to=f"thread:{thread}", body=line)
        append(home, Fact(kind="wish", id=ident, by="person:test", data={
            "wish": ident, "from": "person", "thread": thread, "line": line,
            "says": [{"letter": letter}]}))
        picks[ident] = append(home, Fact(kind="wish.pick", by=f"strand:{strand}",
                                  data={"wish": ident, "why": line}))
    condition = "at:2099-01-08T16:00:00Z"
    append(home, Fact(kind="wish.read", by=f"strand:{strand}", data={
        "wish": "w-park", "reading": "waiting: the result", "by": f"strand:{strand}",
        "wait": {"on": condition}, "thread": thread}))
    append(home, Fact(kind="wish.goal", by=f"strand:{strand}", data={
        "wish": "w-park", "goal": "earning", "by": "2099-01-08T16:00:00Z",
        "expect": "a completed report", "because": "the goal", "cost": "a day"}))
    clone = selfrepo.room(tmp_path, strand)
    port = clone.parent / "port"
    port.mkdir(exist_ok=True)

    def wake():
        out = StringIO()
        assert selfrepo.run_wake(clone, thread, stdout=out, sizes=port / "sizes.json") == 0
        text = out.getvalue()
        held = text.split("## Held\n", 1)[1].split("\n## ", 1)[0]
        print(f"Held: {len(('## Held\n' + held).encode())} bytes")
        return text, held

    first, held = wake()
    assert note.strip() in held
    assert f"trying · w-park: by 2099-01-08 · waits on {condition}" in held
    assert "a completed report" not in held
    pick_day = picks["w-pick"].at[5:10]
    decision = f"picked {pick_day} w-pick: Write the plan · parked: w-park waits on {condition}"
    assert f"## Current decision\n{decision}" in first
    assert loom._held_boundary(home, read_facts(home), loom.main_snapshot(home), thread)["held_next"].startswith(decision)
    loom._record_sizes(home, clone.parent, strand, 1, thread, first, goals_tip=main_tip(repo))

    _, repeat = wake()
    assert "2026-12-26 · unchanged, whole in goals/" in repeat
    assert note.strip() not in repeat
    assert len(repeat.encode()) < len(held.encode())

    changed = "2026-12-27. The route has changed."
    commit_goal(repo, changed)
    _, revised = wake()
    assert changed in revised
    assert "unchanged, whole in goals/" not in revised
