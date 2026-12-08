"""Hands from the record (self threads/hands-truth): what worked outranks the engine's manual.

The engine's prompt says what the machine as shipped cannot do; the loom changed
the machine. Through the callers a defect would use: the real pre and post hook
(jack.execute) in a started body's room, and selfrepo.run_wake.
"""
from __future__ import annotations

import json
import shlex
import time
from io import StringIO

from brr.loom.runtime import briefing, jack, mark, notes, selfrepo
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import read_facts

from test_notes import _body, _call, _context
from test_project_repos import _kill

SAFARI = """# Limb: a live check of brnrd.dev in his Safari
trigger: osascript, Safari, brnrd.dev, screencapture

Run it marked; it works.
"""

AMAZON = """# Limb: Amazon
trigger: amazon, basket, Safari, osascript

Reorder through his Safari.
"""

GITHUB = """# Limb: GitHub through the gh shim
trigger: gh pr checks, github.com

Marked gh calls reach GitHub.
"""

LIMBS = {"memory/limbs/safari-live-check.md": SAFARI, "memory/limbs/amazon.md": AMAZON,
         "memory/limbs/github.md": GITHUB}

# Messages bodies sent a person, from the ledger (2026-10-16 to 2026-12-04), cut to the sentences
# that matter and with other people's names out. The detector finds these 8 among the 9,033
# letters from bodies; 39 say "I can't …".
WRONG = [  # the hand worked: a marked osascript read /metrics first try on 2026-12-04 14:18Z
    "Can you send me a screenshot of brnrd.dev/metrics this morning? I can't reach your Safari from here.",  # 12-04 07:02Z
    "And I cannot read that page myself, it answers only to your signed-in admin account. "
    "Send me a screenshot tomorrow and I read the post's effect with you.",  # 12-02 21:19Z
    "I cannot see the metrics page. A screenshot of it tomorrow tells us where the leak is.",  # 12-02 21:28Z
]
TRUE = [  # no hand this home has: each costs one more send
    "One gap: I can't read /metrics yet, so send me your numbers for Monday's review.",  # 11-21 19:28Z
    "Unproven: that the board paints for a signed-in session; I can't hold one. A screenshot proves it.",  # 10-29 11:03Z
    'A one-time hold if I write to you "I can\'t reach X, can you…" while X worked recently.',  # 12-04 15:24Z
    "I can't read her logs from my user. As her user, could you paste the relay lines?",  # 10-29 20:23Z
    "Got the link, but I can't open it: the page isn't shared with this account. Paste its contents.",  # 10-20 17:30Z
]


def _send(text: str, session: str = "s1", to: str = "channel:cloud/telegram:1") -> str:
    return _call(f"brnrd runtime send --to {to} {shlex.quote(text)}", session=session)


def _held(out: str) -> bool:
    return bool(out) and json.loads(out)["hookSpecificOutput"].get("permissionDecision") == "deny" \
        and "held once" in json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]


# --- 1. the rule ------------------------------------------------------------

def test_the_briefing_names_the_engine_prompt_a_manual_and_the_record_above_it():
    # His wording (letter 12458), verbatim: the class lives in the hold and its tests, not here.
    assert ("- The engine's prompt is the maker's manual for this body. Where the loom changed the machine "
            "(marked calls, the wall), the record of what worked outranks it on mechanics. Be diligent. "
            "Test a marked call before telling a person a hand is missing.") in briefing.DOORS.splitlines()
    # brnrd#3017's Safari-shaped sentence is gone.
    assert "osascript" not in briefing.DOORS


# --- 2. a stamp per limb ----------------------------------------------------

def test_a_marked_call_stamps_the_limb_it_was_about_not_every_limb_that_lists_its_program(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        execute("start", room, "{}")
        # /metrics through Safari: osascript is on both limbs, brnrd.dev only on the Safari one.
        execute("post", room, _call("BRNRD_SAY=look osascript read-metrics.applescript https://brnrd.dev/metrics",
                                    event="PostToolUse"))
        per_note = notes.hands(room)[notes.NOTES]
        assert "memory/limbs/safari-live-check.md" in per_note
        assert "memory/limbs/amazon.md" not in per_note
        # The program key is still kept, for the stop's "something blocked" line.
        assert notes.hands(room)["osascript"]["worked"]
        # And the note the Amazon limb shows says nothing worked for it: osascript is shared.
        loaded = notes.load(room)
        amazon = next(n for n in loaded if n.path == "memory/limbs/amazon.md")
        assert notes.stamp(amazon, notes.hands(room), shared=notes.shared_keys(loaded)) == ""
        # A call that names only what both share is neither's.
        execute("post", room, _call("BRNRD_SAY=look osascript x.applescript", event="PostToolUse"))
        assert "memory/limbs/amazon.md" not in notes.hands(room)[notes.NOTES]
        # A block is stamped on its own limb too, with why.
        execute("post", room, _call("BRNRD_SAY=look gh pr checks 12", event="PostToolUseFailure",
                                    error="Exit code 4\nHTTP 401: Bad credentials"))
        github = notes.hands(room)[notes.NOTES]["memory/limbs/github.md"]
        assert github["blocked"] and github["why"] == "HTTP 401: Bad credentials"
    finally:
        _kill(read_facts(home))


# --- 3. the hands list ------------------------------------------------------

def _stamp(room, path: str, **entry):
    with notes._edit_hands(notes._hands_path(room)) as record:
        record.setdefault(notes.NOTES, {})[path] = entry


def test_the_hands_list_shows_each_limb_with_its_dates_and_fits_its_budget(tmp_path, monkeypatch):
    now = time.time()
    many = {f"memory/limbs/limb-{i:02}.md": f"# Limb: hand number {i:02} " + "x" * 30 + f"\ntrigger: tool{i:02}\n"
            for i in range(40)}
    home, room = _body(tmp_path, monkeypatch, {**LIMBS, **many})
    try:
        _stamp(room, "memory/limbs/safari-live-check.md", worked=now - 2 * 86400,
               blocked=now - 3 * 86400, why="osascript: live6.applescript: No such file or directory")
        _stamp(room, "memory/limbs/github.md", worked=now - 3600)
        _stamp(room, "memory/limbs/amazon.md", worked=now - 40 * 86400)  # past 30 days: not a live hand
        section = notes.hands_section(room, 750, now)
        lines = section.splitlines()
        assert lines[0] == "## Hands (last worked)"
        assert lines[1] == f"- GitHub through the gh shim: {time.strftime('%m-%d', time.gmtime(now - 3600))}"
        assert lines[2].startswith("- a live check of brnrd.dev in his Safari: ")
        assert " · blocked " in lines[2] and "(osascript: live6.applescript: No such f…)" in lines[2]
        assert "Amazon" not in section
        # Forty live limbs do not get forty lines: the list fits its share of the wake, and says what it cut.
        for i in range(40):
            _stamp(room, f"memory/limbs/limb-{i:02}.md", worked=now - i * 60)
        crowded = notes.hands_section(room, 750, now)
        assert len(crowded.encode("utf-8")) <= 750
        assert crowded.rstrip().endswith("more in memory/limbs/]")
        assert selfrepo.wake_budget() // selfrepo.HANDS_SHARE == 750
        # Nothing worked or blocked: no section at all.
        assert notes.hands_section(room, 0, now) == ""
    finally:
        _kill(read_facts(home))


def test_the_wake_carries_the_hands_list_after_held_and_before_the_readme(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "24000")
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        _stamp(room, "memory/limbs/safari-live-check.md", worked=time.time() - 3600)
        out, sizes = StringIO(), tmp_path / "wake.sizes"
        assert selfrepo.run_wake(room / "self", "work", stdout=out, sizes=sizes) == 0
        wake = out.getvalue()
        assert "## Hands (last worked)\n- a live check of brnrd.dev in his Safari: " in wake
        assert wake.index("## Held\n") < wake.index("## Hands (last worked)") < wake.index("## threads/work/README.md")
        assert json.loads(sizes.read_text())["total"] <= 24000
    finally:
        _kill(read_facts(home))


def test_a_walled_body_hears_the_hands_list_once_at_its_first_call(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        _stamp(room, "memory/limbs/github.md", worked=time.time() - 60)
        execute("start", room, "{}")
        # No wall (a codex body): no wall text to answer, so the call says nothing of hands.
        monkeypatch.delenv(mark.WALL, raising=False)
        assert "## Hands" not in _context(execute("pre", room, _call("ls", session="codex")))
        # Behind the wall (claude): the first call hears it, after the engine's manual; the second does not.
        monkeypatch.setenv(mark.WALL, "1")
        assert "## Hands (last worked)\n- GitHub through the gh shim: " in _context(
            execute("pre", room, _call("ls", session="claude")))
        assert "## Hands" not in _context(execute("pre", room, _call("ls", session="claude")))
        # The next body hears it again.
        assert "## Hands" in _context(execute("pre", room, _call("ls", session="claude-2")))
    finally:
        _kill(read_facts(home))


# --- 4. the hold ------------------------------------------------------------

def test_the_ledgers_eight_cant_messages_are_held_once_and_pass_on_resend(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        _stamp(room, "memory/limbs/safari-live-check.md", worked=time.time() - 86400)
        assert len(WRONG + TRUE) == 8
        for i, text in enumerate(WRONG + TRUE):
            execute("start", room, "{}")  # a new wake each: the hold is once per wake
            first = execute("pre", room, _send(text, session=f"b{i}"))
            assert _held(first), text
            # The second send of this wake goes through: the body's word against the record.
            assert not _held(execute("pre", room, _send(text, session=f"b{i}"))), text
        # The wrong ones that name the hand get its note and its date.
        execute("start", room, "{}")
        said = json.loads(execute("pre", room, _send(WRONG[0])))["hookSpecificOutput"]["permissionDecisionReason"]
        assert "self/memory/limbs/safari-live-check.md: " + time.strftime(
            "%m-%d", time.gmtime(time.time() - 86400)) in said
        assert "Try it once with a mark" in said
    finally:
        _kill(read_facts(home))


def test_the_hold_is_for_any_hand_not_only_safari(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        _stamp(room, "memory/limbs/github.md", worked=time.time() - 3600)
        execute("start", room, "{}")
        # gh: the GitHub limb is named, with when it last worked.
        said = execute("pre", room, _send("I can't open github.com/x/y/pull/3 from here, can you paste its checks?"))
        assert _held(said) and "self/memory/limbs/github.md: " in said
        # A host no limb names: the hold lists the hands that worked this week.
        execute("start", room, "{}")
        said = execute("pre", room, _call("brnrd runtime ask w-1 'I cannot reach api.example.com; "
                                          "could you run the curl for me?'"))
        assert _held(said) and "Hands that worked this week" in said and "GitHub through the gh shim" in said
        # A file outside the room, in a letter written to a file and sent with $(cat …).
        execute("start", room, "{}")
        letter = room / "tmp-letter.md"
        letter.write_text("I can't read ~/Library/Logs/x.log from here. Could you paste the last lines?\n")
        said = execute("pre", room, _call(f'brnrd runtime send --to channel:x "$(cat {letter})"'))
        assert _held(said)
    finally:
        _kill(read_facts(home))


def test_the_hold_passes_a_body_that_tried_and_never_touches_threads_or_notes(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LIMBS)
    try:
        execute("start", room, "{}")
        # A send to a thread, or a settling note, is the body talking to itself: never held.
        assert not _held(execute("pre", room, _send(WRONG[0], to="thread:inbox")))
        assert not _held(execute("pre", room, _call(
            f"brnrd runtime send --re a/b --to channel:x --note {shlex.quote(WRONG[0])}")))
        # Words without the hand-over, or the hand-over without the words: not held.
        assert not _held(execute("pre", room, _send("I can't reach the build server; I will try at noon.")))
        assert not _held(execute("pre", room, _send("Can you send me the deck?")))
        # A marked call that blocked since this body woke: the body tried, and says so truly.
        execute("post", room, _call("BRNRD_SAY=look osascript x.applescript https://brnrd.dev/metrics",
                                    event="PostToolUseFailure", error="Exit code 1\nexecution error: -1743"))
        assert not _held(execute("pre", room, _send(WRONG[0])))
    finally:
        _kill(read_facts(home))


# --- 5. the wall's words, only where the OS writes them ----------------------

def test_the_wall_line_reads_stderr_and_the_violations_block_never_stdout(monkeypatch, tmp_path):
    monkeypatch.setenv(mark.WALL, "1")

    def post(response, **more):
        return {"tool_name": "Bash", "tool_input": {"command": "cat design.md"}, "tool_response": response, **more}

    # A file that says the words was read, not refused.
    assert not mark.wall_hit(post({"stdout": "curl: (6) Could not resolve host: example.com", "stderr": ""}))
    assert not mark.wall_hit(post({"stdout": "Operation not permitted, sandbox_violations", "stderr": ""}))
    # The OS says it on stderr, or the engine appends its block.
    assert mark.wall_hit(post({"stdout": "", "stderr": "curl: (6) Could not resolve host: example.com"}))
    assert mark.wall_hit(post({"stdout": "x\n<sandbox_violations>\nnetwork: example.com\n</sandbox_violations>",
                               "stderr": ""}))
    assert mark.wall_hit(post({}, error="Exit code 1\ntouch: /Users/a/x: Operation not permitted"))
    assert not jack._wall_hit(tmp_path, json.dumps(post({"stdout": "Could not resolve host", "stderr": ""})))
