"""Replay the same histories through the CLI and the real stop hook."""
import json
import shutil
from pathlib import Path

import pytest

from brr.loom.runtime import jack, port, stop_preview
from brr.loom.runtime.__main__ import main
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from test_jack import STRAND, _letter, _reply, _room, _write
from test_goal_confirm import _attempt, _setup, command, WHY
from test_never_quit import worker  # noqa: F401

assert Path(stop_preview.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[2])


def _tree(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


def _preview(room, capsys, *args):
    capsys.readouterr()
    assert main(["preview", "--room", str(room), *args]) == 0
    return capsys.readouterr().out


def _twice(room, capsys):
    before = _tree(room.parent.parent)
    first = _preview(room, capsys)
    assert _tree(room.parent.parent) == before
    assert _preview(room, capsys) == first
    assert _tree(room.parent.parent) == before
    return first


def _without_preview(reason):
    before, marker, rest = reason.partition("\n\nSTOP PREVIEW")
    if not marker:
        return reason
    _, separator, after = rest.partition("\n\n")
    return before + separator + after


def _stop(room):
    result = json.loads(jack.execute("stop", room, "{}"))
    state = jack._state(room)
    return (result["decision"], result["reason"].partition("\n")[2],
            {k: state.get(k) for k in ("stop_said", "stop_blocks", "stops", "shown", "receipted",
                                       "readme_acts", "mark_at", "boot_said", "scroll")})


@pytest.mark.parametrize("history", ["late_letter", "quiet", "read_failure", "reminders", "drain"])
def test_replay(tmp_path, monkeypatch, capsys, history):
    monkeypatch.setattr(port, "clock", lambda: "2026-12-19 00:00Z")
    monkeypatch.setattr(jack, "clock", port.clock)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    monkeypatch.setenv("BRNRD_THREAD", "ta")

    def replay(preview):
        root = tmp_path / ("preview" if preview else "control")
        room = _room(root)
        _write(room, [_letter()] if history in ("read_failure", "drain") else [])
        if history == "reminders":
            jack._set_state(room, readme_acts=["published"], context=300000, stops=0, shown=["old"])
        if history == "drain":
            _reply(room, "p-test/abcde")

            def drain():
                path = room / "port/out/zzzzz.md"
                fact = port.fact_from_port(port.parse_frontmatter(path.read_text()), STRAND, 1, room=room)
                append(Home(root), fact)
                path.unlink()

            if preview:
                read = port._ledger_answered

                def during_read(*args, **kwargs):
                    drain()
                    return read(*args, **kwargs)

                with monkeypatch.context() as patch:
                    patch.setattr(port, "_ledger_answered", during_read)
                    output = _preview(room, capsys)
                    assert "p-test/abcde" not in output and "stale" in output
            else:
                drain()
        if preview:
            with monkeypatch.context() as patch:
                if history == "read_failure":
                    original = Path.read_text

                    def fail(path, *args, **kwargs):
                        if path.name == "broken.md":
                            raise PermissionError("test outbox")
                        return original(path, *args, **kwargs)

                    (room / "port/out/broken.md").write_text("---\nkind: note\n---\n")
                    patch.setattr(Path, "read_text", fail)
                output = _twice(room, capsys)
            if history == "read_failure":
                assert "test outbox" in output and "reply unverified" in output
                (room / "port/out/broken.md").unlink()
            elif history == "reminders":
                assert "published" in output and "context mark reached" in output and "due" not in output
            else:
                assert "REQUIRED · 0" in output
        if history == "late_letter":
            _write(room, [_letter()])
        result = _stop(room)
        if history in ("late_letter", "read_failure"):
            assert "send --re p-test/abcde" in result[1]
            assert result[1].count("STOP PREVIEW") == int(preview)
            assert "next boot" not in result[1]
            jack.execute("post", room, "{}")
            assert "STOP PREVIEW" not in _stop(room)[1]
        elif history == "reminders":
            assert "Before resting" in result[1] and result[2]["mark_at"] == 300000
        else:
            assert "Rest held" not in result[1]
        return result

    with monkeypatch.context() as patch:
        patch.setattr(jack, "_first_preview", lambda *args: "")
        control = replay(False)
    actual = replay(True)
    assert actual[0] == control[0] and actual[2] == control[2]
    assert _without_preview(actual[1]) == control[1]


def test_parked_goal(worker, monkeypatch, capsys):  # noqa: F811
    from brr.loom.runtime import waits
    from brr.loom.runtime.ledger import read_facts

    room, home = _setup(worker, monkeypatch)
    _attempt(home, "w-aaaa", "growth", 5)
    dependency = f"file:{home.root / 'proposal'}"
    command(home, room, "wish", "w-aaaa", "--read", "waiting: proposal", "--wait", dependency)
    command(home, room, "goal", "growth", "--confirm", "--why", WHY)
    (room / "port/in/boundary.md").write_text(port.render_boundary(
        room.name, 1, "inbox", [], set(), {}, waits=waits.thread_lines(home, read_facts(home), "inbox")))
    control = home.root.with_name("control")
    shutil.copytree(home.root, control)
    with monkeypatch.context() as patch:
        patch.setattr(jack, "_first_preview", lambda *args: "")
        expected = _stop(control / "rooms" / room.name)
    output = _twice(room, capsys)
    assert f"w-aaaa on {dependency}" in output and "- growth" not in output and "- earning" in output
    actual = _stop(room)
    assert (actual[0], _without_preview(actual[1]), actual[2]) == expected
    reason = actual[1]
    assert "- growth" not in reason and "- earning" in reason


def test_unfold_letters_and_expand_waits(tmp_path, capsys):
    room = _room(tmp_path)
    letters = [_letter() for _ in range(12)]
    for i, letter in enumerate(letters):
        letter.data["id"] = f"p-test/id{i}"
    (room / "port/in/boundary.md").write_text(port.render_boundary(
        STRAND, 1, "ta", letters, set(), {}, waits=[f"waiting: w-{i}" for i in range(10)]))
    output = _twice(room, capsys)
    assert all(letter.data["id"] in output for letter in letters)
    assert "2 more" in output and "waiting: w-9" not in output
    assert "waiting: w-9" in _preview(room, capsys, "--expand")


def test_receipt_pause_and_loose_file_survive_preview(tmp_path, capsys, monkeypatch):
    from brr.pause import write_paused_record

    monkeypatch.setenv("BRNRD_THREAD", "ta")
    room = _room(tmp_path)
    _write(room, [_letter()])
    (room / "draft.txt").write_text("work")
    (room / "port/out/a.md").write_text(
        "---\nkind: letter\nid: L1\nto: channel:cloud/telegram:1\n---\nhi\n")
    write_paused_record(room / "port", [{
        "pid": 4242, "argv": "python check.py", "started_at": 1.0,
        "stopped_at": 1.0, "resumes_at": 601.0,
    }])
    output = _twice(room, capsys)
    for name in ("draft.txt", "python check.py", "send:channel:cloud/telegram:1@L1", "1 queued writes"):
        assert name in output


def test_bad_boundary_is_unknown(tmp_path, capsys):
    room = _room(tmp_path)
    (room / "port/in/boundary.md").write_text("truncated")
    assert "boundary has no port header" in _twice(room, capsys)


def test_wake_and_stop_lead_with_active_relay(worker, monkeypatch, capsys):  # noqa: F811
    from io import StringIO

    from brr.daemon2.facts import Fact
    from brr.loom.runtime import grants, loom, selfrepo, waits
    from brr.loom.runtime.ledger import read_facts
    from test_goal_confirm import _goal
    from test_wake import commit

    room, home = _setup(worker, monkeypatch)
    _goal(home, "earning", "Old contest submission", "one paid invoice")
    commit(home.root / "self", "stale earning summary")
    _attempt(home, "w-aaaa", "earning", 20, judged=10)
    _attempt(home, "w-bbbb", "earning", 5)
    dependency = "sense:agentic-entry/relay-live~/^400$/"
    command(home, room, "wish", "w-bbbb", "--read", "waiting: relay", "--wait", dependency)

    person = {
        "id": "p-test/current", "from": "person:test", "to": "thread:inbox",
        "reply_to": "channel:test", "body": "Please check the relay.",
    }
    append(home, Fact(kind="letter", id=person["id"], by="person:test", data=person))
    for ident, thread, hand in (("retired", "inbox", "retired-hand"),
                                ("other", "work", "safari"),
                                ("relay", "inbox", "relay-client")):
        append(home, Fact(kind=grants.STANDING, by="strand:s-ab12-other", data={
            "grant": ident, "letter": person["id"], "quote": "check the relay",
            "person": "person:test", "hand": hand, "label": "Relay checks",
            "thread": thread, "strand": "s-ab12-other",
        }))
    append(home, Fact(kind=grants.DROPPED, by="strand:s-ab12-other", data={
        "grant": "retired", "thread": "work", "strand": "s-ab12-other",
    }))
    clone = selfrepo.room(home.root, room.name)
    owed = room / "port/owed.json"
    owed.write_text(json.dumps([person]))
    core = room / "port/core.md"
    out = StringIO()
    assert selfrepo.run_wake(clone, "inbox", owed, core=core, stdout=out,
                             revision="loom: runs 12345678; last move loaded #123") == 0
    core_text, wake = loom._wake_opening(core.read_text(), out.getvalue(), "", "", "",
                                        owed=True, hand=False, live_letter=person["id"])
    assert wake.startswith("## Letters\n")
    current = wake.split("## Current decision\n", 1)[1].split("\n## Held", 1)[0]
    assert "#123" in current and f"w-bbbb waits on {dependency}" in current
    assert "Old contest submission" not in current and "Old contest submission" in wake
    assert "grant:retired" not in wake and "grant:other" not in wake
    assert "grant:relay · relay-client · Relay checks" in wake
    assert "safari" not in wake
    assert "brnrd runtime grant --list" in wake
    assert len((core_text + wake).encode("utf-8")) <= selfrepo.wake_budget() + selfrepo.core_room(clone)

    facts = read_facts(home)
    (room / "port/in/boundary.md").write_text(port.render_boundary(
        room.name, 1, "inbox", [next(f for f in facts if f.id == person["id"])],
        set(), {}, moved="moved: loaded #123", **loom._held_boundary(home, facts, loom.main_snapshot(home), "inbox"),
        waits=waits.thread_lines(home, facts, "inbox")))
    preview = _twice(room, capsys)
    assert preview.index(person["id"]) < preview.index("CURRENT") < preview.index("JUDGMENT")
    assert "#123" in preview and dependency in preview
    assert "Old contest submission" not in preview and "grant:" not in preview

    command(home, room, "wish", "w-bbbb", "--clear-wait")
    facts = read_facts(home)
    assert dependency not in loom._held_boundary(home, facts, loom.main_snapshot(home), "inbox")["held_next"]
