"""The board's recompute pace (reap-cost, 2026-12-07): a fast ledger cannot take the core, and a
person's own letter does not wait for it. And the two shortcuts that must not change a byte."""

from datetime import datetime, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import board as board_module
from brr.loom.runtime.board import Parts
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.snapshot import _iso, assemble

from _step import write_thread

README = "---\nid: web\nstatus: open\ntense: plan\nopened-by: thread:inbox\n---\n# The web thread\n"


@pytest.fixture
def paced(tmp_path, monkeypatch):
    root = tmp_path / "home"
    write_thread(root, "web", README, "answer-fast", wait="0")
    computed, cpu, wall = [], [0.0], [100.0]
    real = board_module.compute

    def compute(*args, **kwargs):
        computed.append(1)
        cpu[0] += 2.0  # every compute costs two CPU seconds
        return real(*args, **kwargs)
    monkeypatch.setattr(board_module, "compute", compute)
    monkeypatch.setattr(board_module.time, "thread_time", lambda: cpu[0])
    parts = Parts(Home(root), lambda: load_config(root), pace=6.0, clock=lambda: wall[0])
    yield parts, computed, wall


def agent(parts, body):
    ident = f"loom/{body}"  # anything but a person: here the loom's own letter
    append(parts.home, Fact(kind="letter", by="loom:aaaa", id=ident,
                            data={"id": ident, "to": "thread:web", "body": body, "from": "loom"}))


def bodies(parts):
    return [row["body"] for row in parts.parts["thread/web"]["letters"]]


def test_a_change_inside_the_pace_waits_and_is_then_computed(paced):
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    agent(parts, "second")
    wall[0] += 11.0  # pace 6 x 2 s of CPU: not before 12 s
    parts.step()
    assert len(computed) == 1 and bodies(parts) == ["first"]
    wall[0] += 1.0
    parts.step()
    assert len(computed) == 2 and bodies(parts) == ["first", "second"]


def test_a_persons_letter_does_not_wait(paced):
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    inject_letter(parts.home.root, to="thread:web", body="from ada", sender="p-ada")
    parts.step()
    assert len(computed) == 2 and "from ada" in bodies(parts)
    # held in the parts now: the next change waits again
    agent(parts, "third")
    parts.step()
    assert len(computed) == 2


def test_a_reply_to_a_person_does_not_wait(paced):
    """A reply to the person's channel shows at once, as their own letter does (2026-12-10 20:54Z: replies
    appeared a minute late); a letter between threads still waits."""
    parts, computed, wall = paced
    agent(parts, "first")
    parts.step()
    ident = "s-test/reply"
    append(parts.home, Fact(kind="letter", by="strand:s-test", id=ident,
                            data={"id": ident, "to": "channel:chat/42", "body": "the reply", "from": "s-test"}))
    parts.step()
    assert len(computed) == 2
    agent(parts, "third")
    parts.step()
    assert len(computed) == 2


def test_no_pace_computes_every_change(paced):
    parts, computed, _ = paced
    parts.pace = 0.0
    for body in ("one", "two"):
        agent(parts, body)
        parts.step()
    assert len(computed) == 2


@pytest.mark.parametrize("value", [
    "2026-12-07T07:04:30.031021+00:00", "2026-12-07T07:04:30+00:00", "2026-12-07T09:04:30+02:00",
    "2026-12-07T07:04:30Z", 1796627070.9, "2026-12-07T07:04+00:00", "2026-12-07T07:04:30.5+00:00",
])
def test_a_shortcut_time_reads_as_the_parsed_one(value):
    when = (datetime.fromtimestamp(value, timezone.utc) if isinstance(value, float)
            else datetime.fromisoformat(value.replace("Z", "+00:00")))
    assert _iso(value) == when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_a_skipped_section_is_the_only_difference(paced):
    parts, _, _ = paced
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    facts, config = read_facts(parts.home), load_config(root)
    whole = assemble(parts.home, facts, config)
    cut = assemble(parts.home, facts, config, skip=("log",))
    assert whole.pop("log") and "log" not in cut
    assert {k: v for k, v in whole.items() if k != "at"} == {k: v for k, v in cut.items() if k != "at"}


def test_board_recompute_uses_indexes_and_matches_a_fresh_board(paced, monkeypatch):
    import json

    from brr.loom.runtime.ledger import LedgerView

    parts, computed, _ = paced
    parts.pace = 0
    parts.step()
    wish = {"wish": "w-work", "thread": "web"}
    work = dict(wish, line="Do the work", says=[{"letter": "p-ada/board"}], **{"from": "person"})
    seat = {"strand": "s-aaaa-web", "gen": 1, "thread": "web"}
    changes = [
        ("letter", {"id": "p-ada/board", "to": "thread:web", "from": "p-ada", "body": "Board letter"}),
        ("wish", work),
        ("wish", dict(work, thread="inbox")),
        ("wish.read", dict(wish, reading="waiting: until tomorrow", by="resident",
                           wait={"on": "at:2099-01-01T00:00:00Z"})),
        ("lease", dict(seat, install="aaaa", shell="fake", core="echo")),
        ("body.started", {"strand": seat["strand"], "gen": 1, "pid": 1,
                          "shell": "fake", "core": "echo", "readme": "", "lstart": "x"}),
        ("attempt.ended", dict(seat, cause="stopped")),
        ("wish", {"wish": "w-ask", "thread": "web", "line": "Which one?",
                  "from": "resident", "parent": "w-work", "says": []}),
        ("wish.result", {"wish": "w-work", "kind": "pr", "line": "Finished", "ref": "pr:example/repo#1", "delivered": True}),
        ("future.input", seat),
    ]

    def whole_ledger(_):
        pytest.fail("the board recompute walked the whole ledger")

    for offset, (kind, data) in enumerate(changes, 1):
        by = ("strand:s-aaaa-web" if kind == "future.input" else
              "person:p-ada" if offset in (1, 2, 3) else "loom:aaaa")
        ident = {1: "p-ada/board", 2: "w-work", 3: "wish:move", 8: "w-ask"}.get(offset, f"board:{offset}")
        append(parts.home, Fact(kind=kind, by=by, id=ident, data=data))
        expected_computes = len(computed) + 1
        with monkeypatch.context() as guarded:
            guarded.setattr(LedgerView, "__iter__", whole_ledger)
            parts.step()
        assert len(computed) == expected_computes, kind
        fresh = LedgerView(read_facts(parts.home))
        expected = board_module.compute(parts.home, fresh, parts.config_of(),
                                        parts.tape.tools, parts.tape.live, parts.person,
                                        parts.typed, parts.computers)
        actual = dict(parts.parts)
        actual["index"] = {key: value for key, value in actual["index"].items()
                           if key not in {"beads_delta", "beads_deltas"}}
        assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), kind


def test_recompute_retries_the_same_inputs_after_a_torn_read(paced, monkeypatch):
    parts, _, _ = paced
    parts.pace = 0
    parts.step()
    agent(parts, "after the first render")
    with monkeypatch.context() as broken:
        def torn(*args, **kwargs):
            raise OSError("the README moved while reading")

        broken.setattr(board_module, "compute", torn)
        with pytest.raises(OSError, match="README moved"):
            parts.step()
    assert "after the first render" not in bodies(parts)
    assert parts.step()
    assert "after the first render" in bodies(parts)
