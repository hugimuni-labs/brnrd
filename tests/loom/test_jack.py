"""The jack speaks the hook protocol and fails open."""

import json
import threading
import time
from pathlib import Path

from brr.daemon2.facts import Fact

import os
import runpy
import sys
import pytest
from brr.loom.runtime.adapters import resolve
from brr.loom.runtime.home import Home
from brr.loom.runtime.jack import attend_letters, execute, run
from brr.loom.runtime.port import opened_lines, parse_boundary, render_boundary

STRAND = "s-ab12-aaaaaa"


def _room(tmp_path) -> Path:
    room = tmp_path / "rooms" / STRAND
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    return room


def _letter(body="ping-1\nmore"):
    return Fact(
        kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/abcde",
        data={"id": "p-test/abcde", "to": "thread:ta", "body": body, "from": "s-ab12-bbbbbb"},
    )


def _write(room: Path, letters, shown=None, *, gen=1) -> str:
    text = render_boundary(
        STRAND, gen, "ta", letters, shown or set(), {"s-ab12-bbbbbb": "tb"},
    )
    (room / "port" / "in" / "boundary.md").write_text(text)
    return text


def test_boundary_round_trip_compacts_what_was_shown():
    letter = _letter()
    full = render_boundary(STRAND, 1, "ta", [letter], set(), {"s-ab12-bbbbbb": "tb"})
    parsed = parse_boundary(full)
    assert parsed.ids == ["p-test/abcde"]
    assert parsed.gen == 1
    assert parsed.letters[0].body == "ping-1\nmore"
    assert parsed.letters[0].reply == "thread:tb"
    assert parsed.letters[0].compact is False
    compact = render_boundary(
        STRAND, 1, "ta", [letter], {"p-test/abcde"}, {"s-ab12-bbbbbb": "tb"},
    )
    again = parse_boundary(compact)
    assert again.letters[0].compact is True
    assert again.letters[0].body == "ping-1"
    assert again.ids == parsed.ids


def test_boundary_round_trip_puts_person_letters_first_in_arrival_order():
    worker = _letter()
    people = [
        Fact(kind="letter", by="person:test", id=ident,
             data={"id": ident, "from": "p-test", "to": "thread:ta", "body": ident})
        for ident in ("p-test/first", "p-test/second")
    ]
    text = render_boundary(STRAND, 1, "ta", [people[0], worker, people[1]], {worker.id}, {})
    parsed = parse_boundary(text)
    assert parsed.ids == [people[0].id, people[1].id, worker.id]
    assert [letter.compact for letter in parsed.letters] == [False, False, True]


def test_post_with_nothing_owed_prints_nothing(tmp_path):
    room = _room(tmp_path)
    assert execute("post", room, "{}") == ""


def test_a_delegates_post_leaves_the_bodys_letters_alone(tmp_path):
    # A delegate's tool call runs the same PostToolUse hook; its payload
    # carries agent_id. The owed letter stays unshown for the body, the held
    # stop stays held, and the delegate's web fetch still taints the strand.
    room = _room(tmp_path)
    _write(room, [_letter()])
    assert json.loads(execute("stop", room, "{}"))["decision"] == "block"
    _write(room, [_letter()])
    delegate = {"agent_id": "a92830476e38202a7", "agent_type": "general-purpose", "tool_name": "WebFetch"}
    assert execute("post", room, json.dumps(delegate)) == ""
    state = json.loads((room / "port" / "jack-state.json").read_text())
    assert state["stop_blocks"] == 1
    out = sorted(p.name for p in (room / "port" / "out").iterdir())
    assert len(out) == 2 and any(name.startswith("taint-") for name in out)
    posted = json.loads(execute("post", room, json.dumps({"tool_name": "Bash"})))
    assert "p-test/abcde" in posted["hookSpecificOutput"]["additionalContext"]


def test_opened_delivery_ignores_age_and_fuel_but_tracks_state_owed_and_removal(tmp_path):
    room = _room(tmp_path)
    row = {'thread': 'child', 'now': 'idle 7s', 'owed': 0,
           'opened-by': 'thread:ta', 'status': 'open'}

    def write(now, owed=0, opened=True):
        row.update(now=now, owed=owed)
        text = render_boundary(STRAND, 1, 'ta', [], set(), {}, opened=[row] if opened else [])
        (room / 'port/in/boundary.md').write_text(text)
        return text

    # An idle child owing nothing is folded into a count (wake-vision).
    assert 'opened: child' not in write('idle 7s')
    assert 'idle: 1 more opened here' in write('idle 7s')
    first = write('idle 7s', owed=1)
    assert 'opened: child idle 0m · owed 1' in first
    assert execute('start', room, '{}') == first
    assert execute('post', room, '{}') == ''
    assert write('idle 59s', owed=1) == first
    assert execute('post', room, '{}') == ''
    assert 'idle 1m' in write('idle 1m', owed=1)
    assert execute('post', room, '{}') == ''
    # A PR's push age ticking is not news; its CI turning is, said once and not as gone.
    row['prs'] = ['#7 draft pending 2h']
    assert 'owed 1 · #7 draft pending 2h' in write('idle 1m', owed=1)
    assert execute('post', room, '{}')
    row['prs'] = ['#7 draft pending 3h']
    write('idle 1m', owed=1)
    assert execute('post', room, '{}') == ''
    row['prs'] = ['#7 draft green 3h']
    write('idle 1m', owed=1)
    said = json.loads(execute('post', room, '{}'))['hookSpecificOutput']['additionalContext']
    assert '#7 draft green 3h' in said and 'gone:' not in said
    row['prs'] = []
    holding = write('holding 84%')
    assert 'opened: child holding · owed 0' in holding
    assert execute('post', room, '{}')
    assert write('holding 83%') == holding
    assert execute('post', room, '{}') == ''
    write('holding 83%', owed=1)
    assert execute('post', room, '{}')
    write('holding 83%', opened=False)
    assert execute('post', room, '{}')
    assert execute('post', room, '{}') == ''
    assert list((room / 'port/out').glob('*.md')) == []


def test_start_folds_old_children_with_prs_but_shows_recently_moved_children(tmp_path):
    room = _room(tmp_path)
    common = {"opened-by": "thread:ta", "status": "open", "owed": 0}
    opened = [
        dict(common, thread="old", now="idle 5d", activity_at=10, prs=["#7 draft green 5d"]),
        dict(common, thread="recent", now="idle 1m", activity_at=30),
        dict(common, thread="active", now="working", activity_at=10),
        dict(common, thread="parked", now="holding", activity_at=10),
        dict(common, thread="owed", now="idle 5d", activity_at=10, owed=1),
    ]
    startup = opened_lines("ta", opened, opened_since=20)
    (room / "port/in/start-opened.md").write_text("".join(line + "\n" for line in startup))
    # The loom can refresh the ordinary boundary before SessionStart reads it.
    _write(room, [_letter()])
    shown = execute("start", room, "{}")
    assert "ping-1" in shown
    assert "opened: old" not in shown
    assert "idle: 1 more opened here" in shown
    for thread in ("recent", "active", "parked", "owed"):
        assert f"opened: {thread}" in shown

    boundary = _write(room, [])
    (room / "port/in/boundary.md").write_text(boundary + "opened: current working · owed 0\n")
    shown = execute("start", room, "{}")
    assert "opened: current" in shown
    assert "opened: recent" not in shown


def test_stop_blocks_while_letters_are_owed(tmp_path):
    room = _room(tmp_path)
    text = _write(room, [_letter()])
    payload = json.loads(execute("stop", room, "{}"))
    assert payload["decision"] == "block"
    assert payload["reason"].endswith(text)
    assert '- p-test/abcde: brnrd runtime send --re p-test/abcde --to thread:tb "<answer>"' in payload["reason"]
    state = json.loads((room / "port" / "jack-state.json").read_text())
    assert state["stop_blocks"] == 1
    assert list((room / "port" / "out").glob("*.md"))


def test_stop_holds_while_a_paused_call_is_undecided(tmp_path, monkeypatch):
    """A paused record holds the stop with the same text as the post line.

    The second stop, with nothing done, is let through: the other sections
    release on a repeat, and a body is never trapped. The stop does not
    clear the record.
    """
    from brr.pause import read_paused_record, write_paused_record

    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    write_paused_record(room / "port", [{
        "pid": 4242, "argv": "python check.py",
        "started_at": 1.0, "stopped_at": 1.0, "resumes_at": 601.0,
    }])
    payload = json.loads(execute("stop", room, "{}"))
    assert payload["decision"] == "block"
    assert "paused: python check.py" in payload["reason"]
    assert "`brnrd runtime resume`" in payload["reason"]
    assert "`brnrd runtime drop`" in payload["reason"]
    assert read_paused_record(room / "port")
    assert "Rest held" not in execute("stop", room, "{}")


def test_stop_keeps_a_poll_loops_own_paused_text(tmp_path, monkeypatch):
    from brr.pause import write_paused_record

    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    write_paused_record(room / "port", [{
        "pid": 4242, "argv": "sleep 30",
        "started_at": 1.0, "stopped_at": 1.0, "resumes_at": 601.0,
    }])
    reason = json.loads(execute("stop", room, "{}"))["reason"]
    assert "paused: sleep 30" in reason
    assert "`brnrd runtime drop`" in reason
    assert "`brnrd runtime resume`" not in reason
    assert "`brnrd runtime run -- <cmd>`" in reason and "`brnrd runtime wish <w-id> --read " in reason


def test_a_stop_repeats_only_what_was_not_said(tmp_path):
    # A blocked stop used to re-send the whole boundary the body had just read.
    room = _room(tmp_path)
    _write(room, [_letter()])
    assert "ping-1" in execute("start", room, "{}")
    reason = json.loads(execute("stop", room, "{}"))["reason"]
    assert "ping-1" not in reason
    assert "owed: p-test/abcde (shown before)" in reason
    newer = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                 data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2", "from": "s-ab12-bbbbbb"})
    _write(room, [_letter(), newer])
    execute("post", room, "{}")
    _write(room, [_letter(), newer])
    reason = json.loads(execute("stop", room, "{}"))["reason"]
    assert "pong-2" not in reason and "p-test/fghij" in reason


def test_three_blocks_then_the_stop_is_allowed(tmp_path, monkeypatch):
    # The hand jack retains the old bounded behavior; hooks hold instead.
    monkeypatch.setenv("BRNRD_BODY_JACK", "hand")
    room = _room(tmp_path)
    _write(room, [_letter()])
    for _ in range(3):
        assert json.loads(execute("stop", room, "{}"))["decision"] == "block"
    assert execute("stop", room, "{}") == ""
    assert json.loads((room / "port" / "jack-state.json").read_text())["stop_blocks"] == 3
    posted = json.loads(execute("post", room, "{}"))
    assert posted["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert json.loads(execute("stop", room, "{}"))["decision"] == "block"


def test_stop_polls_until_a_letter_appears(tmp_path):
    room = _room(tmp_path)
    (room / "port" / "wait").write_text("2\n")

    def arrive():
        time.sleep(0.3)
        _write(room, [_letter("ping-1")])

    threading.Thread(target=arrive).start()
    started = time.monotonic()
    payload = json.loads(execute("stop", room, "{}"))
    elapsed = time.monotonic() - started
    assert payload["decision"] == "block"
    assert elapsed < 2


def test_molted_body_can_stop_while_letters_are_owed(tmp_path):
    room = _room(tmp_path)
    _write(room, [_letter()])
    (room / "port" / "jack-state.json").write_text('{"reincarnated": true}\n')
    assert execute("stop", room, "{}") == ""
    assert list((room / "port" / "out").glob("*.md")) == []


def test_molted_body_receipts_no_letter_on_a_later_call(tmp_path):
    """The carry letter is the successor's wake: shown to its author, nothing starts the next body."""
    room = _room(tmp_path)
    _write(room, [_letter()])
    (room / "port" / "jack-state.json").write_text('{"reincarnated": true}\n')
    assert execute("post", room, "{}") == ""
    assert attend_letters(room) == ""
    assert list((room / "port" / "out").glob("*.md")) == []


def test_corrupt_boundary_fails_open(tmp_path):
    room = _room(tmp_path)
    (room / "port" / "in" / "boundary.md").write_text("{{{\n")
    code, out = run("stop", room, "")
    assert (code, out) == (0, "")
    assert "Traceback" in (room / "port" / "jack-errors.log").read_text()


def test_claude_adapter_pins_its_hooks(tmp_path, monkeypatch):
    room = tmp_path / "rooms" / STRAND
    (room / "port").mkdir(parents=True)
    (room / "port" / "wake.md").write_text("wake\n")
    captured = []
    monkeypatch.setattr(sys, "argv", ["run", str(room), "haiku"])
    monkeypatch.setenv("BRNRD_JACK", "python -m brr.loom.runtime jack --room " + str(room))
    monkeypatch.setenv("BRNRD_WAIT", "10")
    monkeypatch.setenv("BRNRD_WAKE", str(room / "port/wake.md"))
    monkeypatch.setattr(os, "execvp", lambda _cmd, argv: captured.extend(argv))
    runpy.run_path(str(resolve(Home(tmp_path), "claude") / "run"))
    argv = captured
    assert argv[:4] == ["claude", "-p", "--model", "haiku"]
    assert "--dangerously-skip-permissions" in argv
    assert argv[-1] == "wake\n"
    settings = json.loads((room / ".claude" / "settings.json").read_text())
    hooks = settings["hooks"]
    assert hooks["PostToolUse"][0]["matcher"] == ".*"
    assert hooks["PreToolUse"][0]["matcher"] == ".*"
    assert hooks["Stop"][0]["hooks"][0]["timeout"] == 70
    # The same adapter caller also accepts the timeout exported by the loom.
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "21660")
    runpy.run_path(str(resolve(Home(tmp_path), "claude") / "run"))
    settings = json.loads((room / ".claude" / "settings.json").read_text())
    assert settings["hooks"]["Stop"][0]["hooks"][0]["timeout"] == 21660
    for event in ("pre", "post", "stop", "start", "subagent-stop"):
        blob = json.dumps(hooks)
        assert f"--event {event}" in blob


def test_stop_shows_owed_letters_before_reading_wait(tmp_path):
    room = _room(tmp_path)
    text = _write(room, [_letter()])
    (room / "port" / "wait").write_text("broken wait")
    payload = json.loads(execute("stop", room, "{}"))
    assert payload["decision"] == "block" and payload["reason"].endswith(text)
    assert list((room / "port" / "out").glob("*.md"))


def test_a_dry_body_does_not_take_a_turn_for_an_owed_letter(tmp_path, monkeypatch):
    # A turn without fuel fails; the stop hook sleeps instead of blocking.
    from brr.loom.runtime import jack, usage
    room = _room(tmp_path)
    _write(room, [_letter()])
    monkeypatch.setenv("BRNRD_BODY_SHELL", "claude")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91.5")
    dry = iter([True] * 3 + [False] * 1000)
    monkeypatch.setattr(usage, "dry_until", lambda home, shell: 9e9 if next(dry) else None)
    monkeypatch.setattr(usage, "reading", lambda home, shell, after=0: {"windows": []})
    monkeypatch.setattr(jack.time, "sleep", lambda s: None)
    assert jack.execute("stop", room, "{}") == ""
    dry = iter([True] * 3 + [False] * 1000)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", str(6 * 3600 + 60))
    monkeypatch.setattr(usage, "dry_until", lambda home, shell: usage.time.time() + 60 if next(dry) else None)
    assert json.loads(jack.execute("stop", room, "{}"))["decision"] == "block"


@pytest.mark.parametrize('shell,cache,override,creation,expected', [
    ('claude', None, None, {'ephemeral_1h_input_tokens': 5000}, 3300),
    ('claude', None, None, {'ephemeral_5m_input_tokens': 5000}, 7110),
    ('claude', None, None, {}, 3300),
    ('codex', None, None, {}, 7110),
    ('custom', '1200', None, {}, 900),
    ('custom', 'garbage', None, {}, 7110),
    ('custom', 'Infinity', None, {}, 7110),
    ('custom', '300', None, {}, 7110),
    ('claude', None, '42', {}, 42),
    ('codex', None, '42', {}, 42),
])
def test_stop_holds_for_the_shells_cache_or_the_hook_ceiling(
        tmp_path, monkeypatch, shell, cache, override, creation, expected):
    from brr.loom.runtime import jack, usage
    room = _room(tmp_path)
    _write(room, [])
    if shell == 'custom':
        folder = tmp_path / 'loom/bodies/custom'
        folder.mkdir(parents=True)
        (folder / 'run').touch()
        (folder / 'cache').write_text(cache)
    if override is not None:
        (room / 'port/wait').write_text(override)
    transcript = tmp_path / 'transcript.jsonl'
    transcript.write_text(json.dumps({'message': {'usage': {'cache_creation': creation}}}) + '\n')
    monkeypatch.setenv('BRNRD_BODY_SHELL', shell)
    monkeypatch.setenv('BRNRD_BODY_JACK', 'hooks')
    monkeypatch.setenv('BRNRD_STOP_TIMEOUT', '7200')
    monkeypatch.delenv('BRNRD_THREAD', raising=False)
    monkeypatch.setattr(usage, 'dry_until', lambda *args: None)
    now = [0.]
    monkeypatch.setattr(jack.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(jack.time, 'sleep', lambda seconds: now.__setitem__(0, now[0] + seconds))
    result = json.loads(jack.execute('stop', room, json.dumps({'transcript_path': str(transcript)})))
    assert result['decision'] == 'block'
    assert result['reason'].split('\n', 1)[1].startswith('wakes at: the next letter')
    assert now[0] == pytest.approx(expected)


def test_post_traces_the_call_with_its_command_masked(tmp_path):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    secret = "curl -H 'Authorization: Bearer sk-live-SECRET' https://u:SECRET@x.test/a?token=SECRET"
    calls = [
        {"tool_name": "Bash", "tool_input": {"command": secret, "description": "Fetch the thing"}},
        {"tool_name": "Bash", "tool_input": {"command": "cat > f <<'EOF'\nSECRET body\nEOF"}},
        {"tool_name": "Bash", "tool_input": {"command": "echo ghx_0123456789abcdefghij0123456789abcdef"}},
        {"tool_name": "Read", "tool_input": {"file_path": "/Users/x/private/SECRET-dir/notes.md"}},
        {"tool_name": "Grep", "tool_input": {"pattern": "def execute", "path": "/a/SECRET"}},
        {"tool_name": "WebFetch", "tool_input": {"url": "https://x.test/a?token=SECRET", "prompt": "p"}},
        {"tool_name": "Bash", "tool_input": {"command": "mysql -pSECRETpw db"}},
        {"tool_name": "Bash", "tool_input": {"command": "sshpass -p SECRET2 ssh h"}},
        {"tool_name": "Bash", "tool_input": {"command": "curl -u bob:SECRET https://x"}},
        {"tool_name": "Bash", "tool_input": {"command": "sshpass -p 'SECRET 2' ssh h"}},
        {"tool_name": "Bash", "tool_input": {"command": "mysql -p'SECRET' db"}},
        {"tool_name": "Bash", "tool_input": {"command": "curl -u 'bob:SECRET x' https://x"}},
        {"tool_name": "Bash", "tool_input": {"command": "ssh -p 22 h && mkdir -p a/b && pytest -p no:randomly"}},
    ]
    for n, call in enumerate(calls):
        execute("pre", room, json.dumps(dict(call, tool_use_id=f"t{n}")))
        execute("post", room, json.dumps(dict(call, tool_use_id=f"t{n}", duration_ms=5)))
    text = (room / "port" / "tools.jsonl").read_text()
    assert "SECRET" not in text and "0123456789abcdef" not in text
    rows = tooltrace.read(room)
    assert [(r["tool"], r["arg"]) for r in rows] == [
        ("Bash", "Fetch the thing"), ("Bash", ""), ("Bash", ""), ("Read", "notes.md"),
        ("Grep", "def execute"), ("WebFetch", "x.test"),
        *[("Bash", "")] * 7,
    ]
    assert rows[0]["cmd"].startswith("curl -H 'Authorization: <redacted>")
    assert "://<redacted>@x.test" in rows[0]["cmd"]
    assert rows[1]["cmd"] == "cat > f <<'EOF' …"
    assert rows[2]["cmd"] == "echo <redacted>"
    assert [r["cmd"] for r in rows[6:]] == [
        "mysql -p<redacted> db", "sshpass -p <redacted> ssh h", "curl -u bob:<redacted> https://x",
        "sshpass -p '<redacted>' ssh h", "mysql -p'<redacted>' db", "curl -u 'bob:<redacted>' https://x",
        "ssh -p 22 h && mkdir -p a/b && pytest -p no:randomly",
    ]
    assert all(r["end"] is not None and r["ms"] == 5 for r in rows)


def test_an_open_call_is_live_with_its_line_until_its_post(tmp_path, monkeypatch):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("".join(json.dumps(e) + "\n" for e in [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Old line."}]}},
        {"type": "user", "message": {"content": "x"}},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Running the suite now. It takes a while."}, {"type": "tool_use"}]}},
    ]))
    sleep = {"tool_name": "Bash", "tool_use_id": "s1", "transcript_path": str(transcript),
             "tool_input": {"command": "sleep 90", "description": "Wait"}}
    execute("pre", room, json.dumps(sleep))
    execute("pre", room, json.dumps(dict(sleep, tool_use_id="s2", tool_input={"command": "ls"})))
    execute("post", room, json.dumps(dict(sleep, tool_use_id="s2", tool_input={"command": "ls"})))
    now = tooltrace.live(room)
    assert [(c["cmd"], c["end"]) for c in now["open"]] == [("sleep 90", None)]
    assert now["say"] == "Running the suite now." and now["last_end"] and now["paused"] is None
    lines = (room / "port" / "tools.jsonl").read_text().splitlines()
    assert sum('"say"' in line for line in lines) == 1  # written when it changes, not per call
    execute("post", room, json.dumps(dict(sleep, hook_event_name="PostToolUseFailure")))
    assert tooltrace.live(room)["open"] == []
    assert tooltrace.read(room)[0]["failed"] is True


def test_a_refused_call_is_written_ended(tmp_path, monkeypatch):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    from brr.loom.runtime import jack
    monkeypatch.setattr(jack, "_guard_warnings", lambda *a: ("guard x", True))
    out = json.loads(execute("pre", room, json.dumps(
        {"tool_name": "Bash", "tool_use_id": "r1", "tool_input": {"command": "rm -rf x"}})))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    [row] = tooltrace.read(room)
    assert row["cmd"] == "rm -rf x" and row["end"] is not None and row["failed"] is True
    assert tooltrace.live(room)["open"] == []


def test_lines_without_ids_or_starts_still_read_as_calls(tmp_path):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    (room / "port" / "tools.jsonl").write_text("".join(json.dumps(r) + "\n" for r in [
        {"at": 10.0, "tool": "Read", "arg": "old.md"},  # before starts were written
        {"at": 11.0, "end": 0, "tool": "Bash", "arg": "a"},  # grok/vibe: no id
        {"at": 12.0, "end": 0, "tool": "Bash", "arg": "b"},
        {"at": 13.0, "end": 1, "tool": "Bash", "arg": "a"},
        {"at": 20.0, "end": 1, "id": "lost", "tool": "Grep", "arg": "p", "ms": 4000},
    ]))
    rows = tooltrace.read(room)
    assert [(r["arg"], r["at"], r["end"]) for r in rows] == [
        ("old.md", 10.0, 10.0), ("a", 11.0, 13.0), ("b", 12.0, None), ("p", 16.0, 20.0)]
    assert [c["arg"] for c in tooltrace.live(room)["open"]] == ["b"]


def test_a_codex_room_reads_its_rollout(tmp_path, monkeypatch):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    thread = "01a1-codex-thread"
    (room / "port" / "body.log").write_text(
        "noise\n" + json.dumps({"type": "thread.started", "thread_id": thread}) + "\n")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    rollout = tmp_path / "codex/sessions/2026/10/23" / f"rollout-2026-10-23T00-00-00-{thread}.jsonl"
    rollout.parent.mkdir(parents=True)

    def item(ts, payload):
        return json.dumps({"timestamp": f"2026-10-23T00:00:{ts:02d}.000Z", "type": "response_item",
                           "payload": payload}) + "\n"
    exec_input = "text(await tools.exec_command({cmd:'pytest -q tests/x --token=SECRET',max_output_tokens:9}));"
    rollout.write_text(
        item(0, {"type": "message", "role": "assistant", "phase": "commentary",
                 "content": [{"type": "output_text", "text": "Running the tests. Then publish."}]})
        + item(1, {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": exec_input})
        + item(31, {"type": "custom_tool_call_output", "call_id": "c1",
                    "output": [{"type": "input_text", "text": "Script running with cell ID 7\nWall time 30"}]})
        + item(33, {"type": "function_call", "call_id": "c2", "name": "wait", "arguments": '{"cell_id":"7"}'}))
    now = tooltrace.live(room)
    [running] = now["open"]
    assert running["cmd"] == "pytest -q tests/x --token=<redacted>" and now["say"] == "Running the tests."
    assert running["at"] == tooltrace._stamp("2026-10-23T00:00:01.000Z")
    with rollout.open("a") as handle:  # read on from where the last read stopped
        handle.write(item(50, {"type": "function_call_output", "call_id": "c2", "output": "Script completed"}))
    assert tooltrace.live(room)["open"] == []
    [done] = tooltrace.read(room)
    assert done["end"] - done["at"] == 49


def test_tool_trace_never_fails_the_hook_and_rotates(tmp_path, monkeypatch):
    from brr.loom.runtime import tooltrace
    room = _room(tmp_path)
    (room / "port" / "tools.jsonl").mkdir()  # an append that cannot happen
    assert execute("post", room, json.dumps({"tool_name": "Read", "tool_input": {"file_path": "a"}})) == ""
    (room / "port" / "tools.jsonl").rmdir()
    monkeypatch.setattr(tooltrace, "CAP", 200)
    for n in range(20):
        tooltrace.note(room, json.dumps({"tool_name": "Bash", "tool_input": {"description": f"step {n}"}}))
    assert (room / "port" / "tools.jsonl").stat().st_size <= 200 + 100
    assert (room / "port" / "tools.jsonl.1").is_file()
    args = [r["arg"] for r in tooltrace.read(room)]
    assert args[-1] == "step 19" and args == sorted(args, key=lambda a: int(a.split()[1]))
    assert len(tooltrace.read(room, limit=3)) == 3


def test_a_post_says_only_what_changed_since_the_last_boundary(tmp_path):
    """wake-vision: a live post re-sent ~7 KB (every row, every owed letter) on every call."""
    room = _room(tmp_path)
    first = _letter("ping-1\nmore")
    _write(room, [first])
    assert "ping-1\n  more" in execute("start", room, "{}")
    _write(room, [first], shown={"p-test/abcde"})
    # Owed, shown at the wake, nothing new: the post is silent, the stop still holds on it.
    assert execute("post", room, json.dumps({"tool_name": "Bash"})) == ""
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    said = json.loads(execute("post", room, json.dumps({"tool_name": "Bash"})))["hookSpecificOutput"]["additionalContext"]
    assert "pong-2\n  whole" in said
    assert "ping-1" not in said and "status:" not in said
    assert "owed: p-test/abcde (shown before)" in said
    assert [letter.id for letter in parse_boundary(said).letters] == ["p-test/fghij"]
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    assert execute("post", room, json.dumps({"tool_name": "Bash"})) == ""


def test_a_status_line_shows_only_when_its_text_changed(tmp_path):
    """wakes at, held next, fuel and body are said once when they change, never repeated."""
    room = _room(tmp_path)

    def write(body="body: cpu 39% of a core for 10 min", pace="5h claude: 97% left · reset in 104m",
              wakes="07:00Z", held="w-held · do the work"):
        text = render_boundary(STRAND, 1, "ta", [], set(), {}, pace=pace, body=body,
                               next_wake=wakes, held_next=held)
        (room / "port" / "in" / "boundary.md").write_text(text)
        return text

    write()
    wake = execute("start", room, "{}")
    for line in ("body: cpu 39% of a core for 10 min", "5h claude: 97% left · reset in 104m",
                 "wakes at: 07:00Z", "held next: w-held · do the work"):
        assert line in wake
    call = json.dumps({"tool_name": "Bash"})
    assert execute("post", room, call) == ""
    # A minute passing is not news.
    write(body="body: cpu 39% of a core for 11 min")
    assert execute("post", room, call) == ""
    # One status line changed: it is shown alone, not the three unchanged ones with it.
    write(body="body: cpu 41% of a core for 11 min")
    said = json.loads(execute("post", room, call))["hookSpecificOutput"]["additionalContext"]
    assert "body: cpu 41% of a core for 11 min" in said
    assert "5h claude" not in said and "wakes at" not in said and "held next" not in said
    assert execute("post", room, call) == ""
    # A foot line that changes is shown once, and the unchanged ones stay quiet.
    write(body="body: cpu 41% of a core for 11 min", pace="5h claude: 97% left · reset in 103m",
          wakes="08:30Z")
    said = json.loads(execute("post", room, call))["hookSpecificOutput"]["additionalContext"]
    assert "5h claude: 97% left · reset in 103m" in said and "wakes at: 08:30Z" in said
    assert "held next" not in said and "body:" not in said
    assert execute("post", room, call) == ""


def test_a_body_line_is_news_when_its_state_changes_not_when_a_counter_ticks(tmp_path):
    """Minutes, the dip count and the swap figures move every tick; only the kind of trouble is news."""
    room = _room(tmp_path)

    def post(body):
        (room / "port" / "in" / "boundary.md").write_text(render_boundary(STRAND, 1, "ta", [], set(), {}, body=body))
        out = execute("post", room, json.dumps({"tool_name": "Bash"}))
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""

    post("")
    execute("start", room, "{}")
    first = "body: cpu 35% of a core for 12 min (dip 9 since 16:07Z); memory pressure warn; swap 7634 of 9216 MB used for 3 min"
    assert first in post(first)
    assert post("body: cpu 35% of a core for 2h 1 min (long) (dip 11 since 16:07Z); "
                "memory pressure warn; swap 7701 of 10240 MB used for 1h") == ""
    assert post("body: github credential refused since 16:07Z (for 12 min)") \
        .count("body:") == 1
    assert post("body: github credential refused since 16:07Z (for 2h 5 min, long)") == ""
    # A different kind of trouble is said, in place; leaving it is said as gone.
    changed = "body: cpu 35% of a core for 14 min; memory pressure critical; swap 7701 of 10240 MB used for <1 min"
    said = post(changed)
    assert changed in said and "gone:" not in said
    assert "gone: body: cpu 35% of a core; memory pressure critical; swap used" in post("")
    # A long row that leaves is named, not said again whole.
    goal = "goal earning: " + "no outside income reported; " * 40
    assert goal.strip() in post(goal)
    left = post("")
    assert "gone: goal earning: no outside income" in left and "…" in left
    assert len(left) < len(goal) / 2


def test_the_memory_holders_are_news_by_name_never_by_size():
    from brr.loom.runtime.jack import _steady

    def line(held, tail="for 3 min"):
        return (f"body: memory pressure warn; swap 7634 of 9216 MB used; held by {held} {tail}"
                "; cpu 53% of a core for 12 min")

    first = _steady(line("WebKit pages 6289 MB (41), Python 2161 MB"))
    assert first == ("body: memory pressure warn; swap used; held by Python, WebKit pages"
                     "; cpu 53% of a core")
    assert _steady(line("WebKit pages 5904 MB (38), Python 2300 MB (2)",
                             "for 2h 1 min (long) (dip 3 since 16:07Z)")) == first
    assert _steady(line("Python 6400 MB (9), WebKit pages 6289 MB (41)")) == first
    assert _steady(line("WebKit pages 6289 MB (41), CoreSimulator 2100 MB (190), Python 2161 MB")) != first
    assert _steady(line("WebKit pages 6289 MB (41), Safari 2161 MB")) != first


def test_the_asks_under_a_letter_are_listed_once_until_they_change(tmp_path):
    """A second letter under the same open asks names where they were shown; a changed set is listed."""
    room = _room(tmp_path)
    carried = "unsettled asks carried by the letter this person replied to:\n  w-one · {age} · \"Merge it?\""
    recent = ("recent open asks raised to this person (last 7 days):\n"
              "  w-two · thread:work · raised {age} ago · \"Ship it?\"")
    letters = []

    def post(ident, *blocks, age="4d"):
        # From a strand, so no speech line quotes the letter beside its block.
        letters.append(Fact(kind="letter", by="strand:s-ab12-bbbbbb", id=ident,
                            data={"id": ident, "to": "thread:ta", "body": "word", "from": "s-ab12-bbbbbb"}))
        context = {ident: "\n".join(blocks).format(age=age)}
        (room / "port" / "in" / "boundary.md").write_text(
            render_boundary(STRAND, 1, "ta", letters, set(), {}, reply_context=context))
        return json.loads(execute("post", room, json.dumps({"tool_name": "Bash"})))["hookSpecificOutput"]["additionalContext"]

    first = post("p-ada/one", carried, recent)
    assert "    w-one · 4d · " in first and "    w-two · thread:work · raised 4d ago" in first
    assert "unchanged" not in first
    # Only the ages moved: both blocks are the one line, said once.
    second = post("p-ada/two", carried, recent, age="5d")
    assert second.count("  open asks: unchanged since p-ada/one") == 1
    assert "w-one" not in second and "w-two" not in second and "asks carried" not in second
    assert [letter.id for letter in parse_boundary(second).letters] == ["p-ada/two"]
    # A changed set is listed whole; the block that did not change stays one line.
    third = post("p-ada/three", carried, recent + "\n  w-three · thread:work · raised 1m ago · \"New?\"")
    assert "    w-three · thread:work" in third and "    w-two · thread:work" in third
    assert "  open asks: unchanged since p-ada/one" in third and "w-one" not in third
    assert post("p-ada/four", carried, recent + "\n  w-three · thread:work · raised 9m ago · \"New?\"") \
        .count("unchanged since") == 2


def test_the_asks_a_wake_showed_are_not_listed_again_by_the_next_letter(tmp_path):
    room = _room(tmp_path)
    block = "unsettled asks carried by the letter this person replied to:\n  w-one · 4d · \"Merge it?\""

    def letter(ident):
        return Fact(kind="letter", by="strand:s-ab12-bbbbbb", id=ident,
                    data={"id": ident, "to": "thread:ta", "body": "word", "from": "s-ab12-bbbbbb"})

    one, two = letter("p-ada/one"), letter("p-ada/two")
    (room / "port" / "in" / "boundary.md").write_text(
        render_boundary(STRAND, 1, "ta", [one], set(), {}, reply_context={one.id: block}))
    assert "    w-one · 4d · " in execute("start", room, "{}")
    (room / "port" / "in" / "boundary.md").write_text(
        render_boundary(STRAND, 1, "ta", [one, two], set(), {}, reply_context={one.id: block, two.id: block}))
    said = json.loads(execute("post", room, json.dumps({"tool_name": "Bash"})))["hookSpecificOutput"]["additionalContext"]
    assert "  open asks: unchanged since p-ada/one" in said and "w-one" not in said


def _reply(room: Path, re: str) -> None:
    (room / "port" / "out" / "zzzzz.md").write_text(
        f"---\nkind: letter\nid: {STRAND}/zzzzz\nto: thread:tb\nfrom: {STRAND}\nre: {re}\n---\nanswered\n")


def test_a_reply_waiting_in_port_out_counts_as_answered_at_the_stop(tmp_path, monkeypatch):
    # The loom drains port/out on its tick; a slow loom kept re-showing answered letters.
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")  # ceiling 1s: the hold returns at once
    room = _room(tmp_path)
    _write(room, [_letter()])
    _reply(room, "p-test/abcde")
    held = json.loads(execute("stop", room, "{}"))
    assert held["reason"].split("\n", 1)[1].startswith("wakes at: the next letter")
    assert "send --re p-test/abcde" not in held["reason"]


@pytest.mark.parametrize("kind", ["letter", "note"])
def test_a_reply_the_loom_drained_still_counts_while_the_boundary_lags(tmp_path, monkeypatch, kind):
    # stop-answered: once the loom drained a reply from port/out it left
    # 'answered', and the boundary listed the letter until the loom rendered again.
    from brr.loom.runtime.ledger import append
    from brr.loom.runtime.port import fact_from_port, parse_frontmatter
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    _write(room, [_letter()])
    _reply(room, "p-test/abcde")
    if kind == "note":
        (room / "port" / "out" / "zzzzz.md").write_text(
            f"---\nkind: note\nid: {STRAND}/zzzzz\nre: p-test/abcde\nnote: an ack, nothing asked\n---\n")
    for path in (room / "port" / "out").glob("*.md"):
        append(Home(tmp_path), fact_from_port(parse_frontmatter(path.read_text()), STRAND, 1, room=room))
        path.unlink()
    held = json.loads(execute("stop", room, "{}"))
    assert held["reason"].split("\n", 1)[1].startswith("wakes at: the next letter")
    assert "send --re p-test/abcde" not in held["reason"]


def test_a_reply_the_loom_drains_between_the_two_reads_is_still_answered(tmp_path, monkeypatch):
    # The loom's tick does not wait for the reader: a drain that landed after the
    # ledger read and before the port/out read was seen by neither, and a
    # reincarnation right after an ack was refused (CI run 44084583249).
    from brr.loom.runtime import port
    from brr.loom.runtime.ledger import append
    room = _room(tmp_path)
    _write(room, [_letter()])
    _reply(room, "p-test/abcde")
    read = port._ledger_answered

    def drain_after_reading(room_):
        before = read(room_)
        for path in (room / "port" / "out").glob("*.md"):
            append(Home(tmp_path), port.fact_from_port(port.parse_frontmatter(path.read_text()), STRAND, 1, room=room))
            path.unlink()
        return before

    monkeypatch.setattr(port, "_ledger_answered", drain_after_reading)
    assert "p-test/abcde" in port.answered(room)


def test_the_stop_repeats_its_whole_list_after_work_and_lets_an_idle_repeat_through(tmp_path, monkeypatch):
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    _write(room, [_letter()])
    first = json.loads(execute("stop", room, "{}"))["reason"]
    assert first.split("\n", 1)[1].startswith("Rest held on 1 thing")
    execute("post", room, "{}")
    again = json.loads(execute("stop", room, "{}"))["reason"]
    assert "send --re p-test/abcde --to thread:tb" in again
    # Nothing done since the same list: the body read it, and is not trapped.
    assert "Rest held" not in execute("stop", room, "{}")


def test_a_patched_jack_clock_stays_out_of_the_shared_time_module(monkeypatch):
    """Other threads keep the real sleep (tests/loom/conftest.py `_private_jack_clock`)."""
    import time as shared

    from brr.loom.runtime import jack

    real = shared.sleep
    monkeypatch.setattr(jack.time, "sleep", lambda s: None)
    assert shared.sleep is real


def test_boundary_without_clock_still_parses():
    text = "<!-- port s-old gen 7 · owed p-test/abcde -->\n" \
        "owed:\n- p-test/abcde · from sender · reply thread:ta — ping\n"
    parsed = parse_boundary(text)
    assert (parsed.strand, parsed.gen, parsed.ids) == ("s-old", 7, ["p-test/abcde"])
    from brr.loom.runtime.jack import _news
    news, _, _, _ = _news(text, {}, True)
    assert parse_boundary(news).ids == parsed.ids


def test_stop_and_post_open_with_current_clock(tmp_path, monkeypatch):
    from brr.loom.runtime import port
    # Write the boundary before the jack runs: its timestamp must not go stale.
    monkeypatch.setattr(port.time, "gmtime", lambda now=None: time.struct_time(
        (2026, 11, 6, 19, 58 if now is None else 0, 0, 4, 310, 0)))
    room = _room(tmp_path)
    _write(room, [_letter()])
    monkeypatch.setattr(port.time, "gmtime", lambda now=None: time.struct_time(
        (2026, 11, 6, 20, 1, 0, 4, 310, 0)))
    stopped = json.loads(execute("stop", room, "{}"))["reason"]
    assert stopped.startswith(("now: 2026-11-06 20:01Z\n",
                               f"<!-- port {STRAND} gen 1 · 2026-11-06 20:01Z ·"))
    post_room = _room(tmp_path / "post")
    _write(post_room, [_letter()])
    context = json.loads(execute("post", post_room, "{}"))["hookSpecificOutput"]["additionalContext"]
    assert context.startswith(f"<!-- port {STRAND} gen 1 · 2026-11-06 20:01Z ·")


def test_jack_clocks_messages_without_headers(monkeypatch):
    from brr.loom.runtime import jack
    monkeypatch.setattr(jack, "clock", lambda: "2026-11-06 20:01Z")
    for payload in ({"reason": "the stop holds on work"},
                    {"hookSpecificOutput": {"additionalContext": "left in room: work"}}):
        result = json.loads(jack._json(payload))
        text = result.get("reason") or result["hookSpecificOutput"]["additionalContext"]
        assert text.startswith("now: 2026-11-06 20:01Z\n")


@pytest.fixture
def rest_room(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    room = _room(tmp_path)
    _write(room, [])
    monkeypatch.setenv("BRNRD_THREAD", "ta")
    monkeypatch.setenv("BRNRD_BODY_JACK", "hand")
    monkeypatch.delenv("BRNRD_BODY_SHELL", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    (room / "port" / "wait").write_text("0")
    from brr.loom.runtime.home import home_of_room
    from brr.loom.runtime.ledger import append

    append(home_of_room(room), Fact(kind="letter", by="person:test", id="p-test/abcde",
                                    data={"id": "p-test/abcde", "to": "thread:ta",
                                          "from": "p-test", "body": "Build it"}))
    append(home_of_room(room), Fact(kind="letter", by=f"strand:{STRAND}", id=f"{STRAND}/idle1",
                                    data={"id": f"{STRAND}/idle1", "to": "thread:ta",
                                          "from": STRAND, "body": "Consider this someday"}))
    usage = tmp_path / "loom" / "usage"
    usage.mkdir(parents=True)
    (usage.parent / "preferences.toml").write_text('spend.burn = ["codex"]\nspend.keep = "claude"\n')
    now = datetime.now(timezone.utc)
    for shell, left in (("codex", 35), ("claude", 99)):
        (usage / f"{shell}.json").write_text(json.dumps({
            "at": now.timestamp(),
            "windows": [{"name": "week", "left_pct": left,
                         "resets_at": (now + timedelta(days=1)).isoformat()}],
        }))
    return room


def _rest_wish(home, ident="w-free", *, thread="ta", parent=None, ranked=True):
    from brr.loom.runtime.ledger import append

    letter = "p-test/abcde" if ranked else f"{STRAND}/idle1"
    return append(home, Fact(kind="wish", id=ident, by="strand:" + STRAND if parent else "person:test",
                             data={"wish": ident, "says": [] if parent else [{"letter": letter}],
                                   "from": "resident" if parent else "person", "line": "Build it",
                                   "thread": thread, **({"parent": parent} if parent else {})}))


def test_stop_holds_until_rest_why_and_records_passed_wishes(rest_room, capsys):
    from brr.loom.runtime.__main__ import main
    from brr.loom.runtime.home import home_of_room
    from brr.loom.runtime.ledger import read_facts

    home = home_of_room(rest_room)
    _rest_wish(home)
    _rest_wish(home, "w-top")
    _rest_wish(home, "w-away", thread="tb")
    _rest_wish(home, "w-idle", ranked=False)
    code, out = run("stop", rest_room, "{}")
    assert code == 0 and json.loads(out)["decision"] == "block"
    assert "w-top can move and codex has 35% left" in out
    assert main(["rest", "--room", str(rest_room), "--why", "x"]) == 1
    assert main(["rest", "--room", str(rest_room), "--why", "Waiting for a clearer brief"]) == 0
    assert "resting because Waiting for a clearer brief" in capsys.readouterr().out
    execute("post", rest_room, "{}")
    assert run("stop", rest_room, "{}") == (0, "")
    fact, = [f for f in read_facts(home) if f.kind == "rest.why"]
    assert fact.data == {"strand": STRAND, "gen": 1, "why": "Waiting for a clearer brief",
                         "wishes": ["w-top", "w-free"]}


def test_stop_holds_once_per_gen_and_top_wish(rest_room):
    from brr.loom.runtime.home import home_of_room
    from brr.loom.runtime.ledger import append, read_facts

    home = home_of_room(rest_room)
    _rest_wish(home)
    _rest_wish(home, "w-top")
    assert "w-top can move" in execute("stop", rest_room, "{}")
    assert run("stop", rest_room, "{}") == (0, "")
    assert run("stop", rest_room, "{}") == (0, "")
    fact, = [f for f in read_facts(home) if f.kind == "rest.why"]
    assert fact.data == {"strand": STRAND, "gen": 1, "why": "no reason given",
                         "wishes": ["w-top", "w-free"]}

    append(home, Fact(kind="wish.top", by="person:test", data={"wish": "w-free", "ref": "p-test/abcde"}))
    assert "w-free can move" in execute("stop", rest_room, "{}")
    append(home, Fact(kind="wish.top", by="person:test", data={"wish": "w-top", "ref": "p-test/abcde"}))
    assert run("stop", rest_room, "{}") == (0, "")

    _write(rest_room, [], gen=2)
    assert "w-top can move" in execute("stop", rest_room, "{}")


@pytest.mark.parametrize("which", ["park", "ask", "empty fuel", "no burn", "empty queue", "other thread", "idle"])
def test_stop_passes_without_runnable_work_and_burn_fuel(rest_room, which):
    from brr.loom.runtime.home import home_of_room
    from brr.loom.runtime.ledger import append

    home = home_of_room(rest_room)
    if which != "empty queue":
        _rest_wish(home, thread="tb" if which == "other thread" else "ta", ranked=which != "idle")
    if which == "park":
        append(home, Fact(kind="wish.read", id="wish.read:park", by=f"strand:{STRAND}",
                          data={"wish": "w-free", "reading": "waiting: CI", "by": "resident",
                                "wait": {"on": "ci:owner/repo@abcd"}}))
    if which == "ask":
        _rest_wish(home, "w-ask", parent="w-free")
    if which == "empty fuel":
        path = home.root / "loom" / "usage" / "codex.json"
        payload = json.loads(path.read_text())
        payload["windows"][0]["left_pct"] = 0
        path.write_text(json.dumps(payload))
    if which == "no burn":
        (home.root / "loom" / "preferences.toml").write_text('spend.keep = "claude"\n')
    assert execute("stop", rest_room, "{}") == ""
def test_boundary_ends_on_the_held_move():
    text = render_boundary(
        STRAND, 1, "ta", [_letter()], set(), {},
        next_wake="the timed letter at 2026-11-23 18:00Z",
        held_next="w-held · Send the draft",
    )
    assert text.splitlines()[-2:] == [
        "wakes at: the timed letter at 2026-11-23 18:00Z",
        "held next: w-held · Send the draft",
    ]


@pytest.mark.parametrize("plan", ["", "plan 0/1"])
def test_inbox_stop_carries_the_held_move(tmp_path, monkeypatch, plan):
    room = _room(tmp_path)
    monkeypatch.setenv("BRNRD_THREAD", "inbox")
    monkeypatch.setattr("brr.loom.runtime.jack._poll", lambda *args: '{"decision":"block","reason":"Holding"}')
    (room / "port" / "in" / "boundary.md").write_text(render_boundary(
        STRAND, 1, "inbox", [], set(), {}, plan=plan,
        held_next="w-held · Send the draft", rest_price="codex week 35% at 2026-11-24 18:00Z · 1 movable row",
    ))
    result = json.loads(execute("stop", room, "{}"))
    reason = result["reason"]
    assert "runtime settle inbox" not in reason
    assert reason.splitlines()[-1] == ("keep going on what you and the person need most now, not on what is next"
                                      " · top held: w-held · Send the draft")
    assert ("rest price: codex week 35%" in reason) == (not plan)


def _hook_rows(transcript: Path, *rows: dict) -> None:
    with transcript.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def _ran(tool: str) -> dict:
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tool}]}}


def _pre(tool: str) -> dict:
    # The pre hook always says the clock, so every call has a PreToolUse context row.
    return {"type": "attachment", "attachment": {"type": "hook_additional_context", "toolUseID": tool,
                                                 "hookEvent": "PreToolUse", "content": ["now: …"]}}


def _thought() -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": "next"}]}}


@pytest.mark.parametrize("delivered", [True, False])
def test_a_letter_whose_post_was_cancelled_is_shown_whole_again(tmp_path, delivered):
    """seen-marks item 3: a cancelled PostToolUse dropped pong-2, and the next post said `owed … (shown before)`."""
    room = _room(tmp_path)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, json.dumps({"transcript_path": str(transcript)}))
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    call = {"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}
    said = json.loads(execute("post", room, json.dumps(call)))["hookSpecificOutput"]["additionalContext"]
    assert "pong-2\n  whole" in said
    attachment = ({"type": "hook_additional_context", "toolUseID": "t1", "hookEvent": "PostToolUse",
                   "content": [said]} if delivered else
                  {"type": "hook_cancelled", "toolUseID": "t1", "hookEvent": "PostToolUseFailure"})
    _hook_rows(transcript, _pre("t1"), _ran("t1"), {"type": "attachment", "attachment": attachment}, _pre("t2"), _ran("t2"))
    # The loom has the shown receipt by now, so the boundary carries pong-2 compact.
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    after = execute("post", room, json.dumps(dict(call, tool_use_id="t2")))
    if delivered:
        assert after == ""
    else:
        again = json.loads(after)["hookSpecificOutput"]["additionalContext"]
        assert "pong-2\n  whole" in again
        # Said once: the post after that is quiet again.
        _hook_rows(transcript, {"type": "attachment", "attachment": {
            "type": "hook_additional_context", "toolUseID": "t2", "hookEvent": "PostToolUse",
            "content": [again]}}, _ran("t3"))
        assert execute("post", room, json.dumps(dict(call, tool_use_id="t3"))) == ""


def test_a_post_with_no_scroll_to_read_confirms_as_before(tmp_path):
    """Codex gives no transcript: what a post showed counts as seen."""
    room = _room(tmp_path)
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, "{}")
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    assert "pong-2" in execute("post", room, json.dumps({"tool_name": "Bash", "tool_use_id": "t1"}))
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    assert execute("post", room, json.dumps({"tool_name": "Bash", "tool_use_id": "t2"})) == ""


def test_a_stop_after_a_cancelled_post_shows_its_letters(tmp_path, monkeypatch):
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, json.dumps({"transcript_path": str(transcript)}))
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    execute("post", room, json.dumps({"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}))
    _hook_rows(transcript, _pre("t1"), _ran("t1"), {"type": "attachment", "attachment": {
        "type": "hook_cancelled", "toolUseID": "t1", "hookEvent": "PostToolUseFailure"}})
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    reason = json.loads(execute("stop", room, json.dumps({"transcript_path": str(transcript)})))["reason"]
    assert "pong-2\n  whole" in reason


def test_a_post_with_no_row_yet_waits_and_a_turn_past_it_decides(tmp_path):
    """Calls in one turn: t2's post can run before t1's post row is written. Undecided is not dropped."""
    room = _room(tmp_path)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, json.dumps({"transcript_path": str(transcript)}))
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    call = {"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}
    assert "pong-2" in execute("post", room, json.dumps(call))
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    # t1's result is on disk, its post row is not yet: t2 says nothing about it.
    _hook_rows(transcript, _pre("t1"), _ran("t1"), _pre("t2"), _ran("t2"))
    assert execute("post", room, json.dumps(dict(call, tool_use_id="t2"))) == ""
    # A turn went by after t1's result with no post row for it: the engine dropped it.
    _hook_rows(transcript, _thought(), _pre("t3"), _ran("t3"))
    again = json.loads(execute("post", room, json.dumps(dict(call, tool_use_id="t3"))))
    assert "pong-2\n  whole" in again["hookSpecificOutput"]["additionalContext"]


def test_a_codex_post_the_scroll_leaves_undecided_resolves_as_dropped_at_the_stop(tmp_path, monkeypatch):
    """Codex rows: an assistant message after the result is not a drop, so the entry
    stays undecided at later posts; the turn-end stop resolves it as dropped and shows
    the letter once."""
    monkeypatch.setenv("BRNRD_BODY_SHELL", "codex")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("")
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, json.dumps({"transcript_path": str(transcript)}))
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    call = {"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}
    assert "pong-2" in execute("post", room, json.dumps(call))
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    # Codex rows: t1's result followed by an assistant message and no jack-marked
    # developer row after the result: undecided, neither arrived nor dropped.
    _hook_rows(transcript,
        {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "t1", "output": "x"}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": "Noted."}]}})
    assert execute("post", room, json.dumps(dict(call, tool_use_id="t2"))) == ""
    # The first stop stamps the undecided entry and shows nothing: it must be
    # still undecided one stop later before it resolves as dropped.
    stop = {"transcript_path": str(transcript)}
    first = execute("stop", room, json.dumps(stop))
    assert "not delivered" not in (json.loads(first)["reason"] if first else "")
    state = json.loads((room / "port" / "jack-state.json").read_text())
    assert any(entry.get("tool") == "t1" for entry in (state.get("pending") or []))
    # The next stop still sees no hook output after the result: dropped, shown once.
    reason = json.loads(execute("stop", room, json.dumps(stop)))["reason"]
    assert "not delivered" in reason and "pong-2\n  whole" in reason
    # Shown once: a third stop does not repeat it.
    again = execute("stop", room, json.dumps(stop))
    assert "not delivered" not in (json.loads(again)["reason"] if again else "")


def test_a_codex_post_row_landing_between_two_stops_is_not_a_false_not_delivered(tmp_path, monkeypatch):
    """The late-row shape from real rollouts: the post's developer row lands after the
    assistant message. The first stop stamps the undecided entry; the row arrives
    before the next stop, which resolves it as arrived, never as not delivered."""
    monkeypatch.setenv("BRNRD_BODY_SHELL", "codex")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    room = _room(tmp_path)
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("")
    first = _letter("ping-1\nmore")
    _write(room, [first])
    execute("start", room, json.dumps({"transcript_path": str(transcript)}))
    second = Fact(kind="letter", by="strand:s-ab12-bbbbbb", id="p-test/fghij",
                  data={"id": "p-test/fghij", "to": "thread:ta", "body": "pong-2\nwhole", "from": "s-ab12-bbbbbb"})
    _write(room, [first, second], shown={"p-test/abcde"})
    call = {"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}
    assert "pong-2" in execute("post", room, json.dumps(call))
    _write(room, [first, second], shown={"p-test/abcde", "p-test/fghij"})
    _hook_rows(transcript,
        {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "t1", "output": "x"}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": "Noted."}]}})
    assert execute("post", room, json.dumps(dict(call, tool_use_id="t2"))) == ""
    stop = {"transcript_path": str(transcript)}
    first_stop = execute("stop", room, json.dumps(stop))
    assert "not delivered" not in (json.loads(first_stop)["reason"] if first_stop else "")
    _hook_rows(transcript,
        {"type": "response_item", "payload": {"type": "message", "role": "developer",
            "content": [{"type": "input_text",
                         "text": "now: 2026-12-17 21:12Z\nleft in room: only this room holds these"}]}})
    again = execute("stop", room, json.dumps(stop))
    assert "not delivered" not in (json.loads(again)["reason"] if again else "")
    state = json.loads((room / "port" / "jack-state.json").read_text())
    assert not any(entry.get("tool") == "t1" for entry in (state.get("pending") or []))


@pytest.mark.parametrize("event", ["post", "stop"])
def test_outage_waits_at_hook_until_recovery(tmp_path, monkeypatch, event):
    from brr.loom.runtime import jack, outage_hold

    room = _room(tmp_path)
    monkeypatch.setenv("BRNRD_BODY_SHELL", "claude")
    _write(room, [])
    outage_hold.record(room, 1, "hold")

    def denied_probe(pid, sig):
        raise PermissionError("sandbox denied process probe")

    monkeypatch.setattr(outage_hold.os, "kill", denied_probe)
    blocked = []

    def recover(seconds):
        assert outage_hold.read(room)["state"] == "hold"
        blocked.append(seconds)
        outage_hold.clear(room)

    monkeypatch.setattr(jack.time, "sleep", recover)
    monkeypatch.setattr(jack, "_poll", lambda *args, **kwargs: "")
    assert execute(event, room, "{}") == ""
    assert len(blocked) == 1


def test_outage_end_refuses_pre_tool_use(tmp_path, monkeypatch):
    from brr.loom.runtime import outage_hold

    room = _room(tmp_path)
    _write(room, [])
    monkeypatch.setenv("BRNRD_BODY_SHELL", "codex")
    outage_hold.record(room, 1, "end")
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "true"}})
    decision = json.loads(execute("pre", room, payload))["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "End this attempt" in decision["permissionDecisionReason"]


def test_outage_post_ceiling_returns_control_without_retiring_attempt(tmp_path, monkeypatch):
    from brr.loom.runtime import jack, outage_hold

    room = _room(tmp_path)
    _write(room, [])
    monkeypatch.setenv("BRNRD_BODY_SHELL", "codex")
    monkeypatch.setattr(jack, "_stop_timeout", lambda: jack.MARGIN)
    outage_hold.record(room, 1, "hold")
    assert execute("post", room, "{}") == ""
    assert outage_hold.read(room)["state"] == "hold"
