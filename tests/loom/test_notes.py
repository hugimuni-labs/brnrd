"""Notes that open themselves (threads/judged-acts, his 11339): a note with a trigger is shown at the call.

Through a started body's room and the real hook: pre shows the note once per
body, post records what worked or blocked, the stop asks one line when
something blocked.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from brr.loom.runtime import notes
from brr.loom.runtime.__main__ import main as runtime_main
from brr.loom.runtime.home import Home
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import land_files

from test_project_repos import _home, _kill, _log, _room, _seat, _started, _tick

SCAR = """# A merge gated on grepped check output merged red
trigger: gh pr checks, gh pr merge, concluded
date: 2026-11-01

Read the exit code of `gh pr checks`, never its text.
"""

PAGE = """# ada
trigger: ada, ada@example.com

## who
"""


def _call(command: str, session: str = "s1", event: str = "PreToolUse", ident: str = "t", **more) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/w",
                       "tool_use_id": ident, "session_id": session, "hook_event_name": event, **more})


def _context(out: str) -> str:
    return json.loads(out)["hookSpecificOutput"].get("additionalContext", "") if out else ""


def _body(tmp_path, monkeypatch, extra_notes=None):
    root = _home(tmp_path)
    land_files(root, {"memory/scars/git/a-merge-gated.md": SCAR, "people/ada/page.md": PAGE, **(extra_notes or {})}, "notes\n\n")
    _seat(root, "work", [])
    home = Home(root)
    _tick(home, {}, Router(home))
    assert _started(root), _log(root)
    monkeypatch.setenv("BRNRD_THREAD", "work")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "91")
    return home, _room(root)


def test_a_note_opens_at_the_call_that_names_its_trigger_once_per_body(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        said = _context(execute("pre", room, _call("gh pr checks 12 --watch")))
        assert "note (gh pr checks): self/memory/scars/git/a-merge-gated.md: A merge gated on grepped" in said
        # A scar shows its title line and path only; the body is one Read away.
        assert "Read the exit code of `gh pr checks`, never its text." not in said
        assert "trigger:" not in said and "date:" not in said
        # Once per body: the same body does not hear it again.
        assert "a-merge-gated" not in _context(execute("pre", room, _call("gh pr merge 12")))
        # A word, not a substring: "gh pr checksum" names nothing.
        assert "a-merge-gated" not in _context(execute("pre", room, _call("gh pr checksum", session="s2")))
        # The next body hears it again.
        assert "a-merge-gated" in _context(execute("pre", room, _call("gh pr merge 12", session="s3")))
        # A person's page is a note like a scar: a send to their address opens it, their name in a text does not.
        assert "people/ada" not in _context(execute("pre", room, _call("echo hi ada", session="s4")))
        assert "people/ada" in _context(execute("pre", room, _call(
            "brnrd runtime send --to ada@example.com hi", session="s4")))
        # A product note opens the same way.
        assert "brnrd:limbs/npm.md" in _context(execute("pre", room, _call("npm install")))
    finally:
        _kill(read_facts(home))


LOOSE = {
    # Each trigger word below drew its note at a call that was not its act (letter 12062).
    "memory/scars/screens/a-gradient.md": "# An SVG gradient needs its own id\ntrigger: mark, gradient\ndate: 2026-08-18\n\nGive each its id.\n",
    "memory/scars/shell/a-quota-reset.md": "# A quota reset is a rare grant\ntrigger: park, quota\ndate: 2026-09-05\n\nSpend it.\n",
    "memory/limbs/amazon.md": "# Limb: Amazon\ntrigger: amazon, order, basket\n",
}


def test_a_note_opens_at_its_act_never_at_a_word_in_an_argument_or_a_body(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, LOOSE)
    try:
        def said(command, session):
            return _context(execute("pre", room, _call(command, session=session)))

        # The calls of the inbox wake of 2026-11-30, through the real hook: none opens its loose note.
        assert "a-gradient" not in said('gh pr view 2909 --json body --jq ".body | test(\\"mark\\")"', "a")
        assert "quota" not in said('brnrd runtime wish w-1 --read "waiting: park until ci" --wait ci:o/r@abc', "b")
        assert "amazon" not in said('brnrd runtime send-self --room . -m "order the rows by age"', "c")
        # A heredoc's body is what a program reads, not what the call does.
        assert "a-merge-gated" not in said("python3 - <<'EOF'\nprint('gh pr checks 12')\nEOF", "d")
        # A command that filters another's output is not the act: ``| grep merge`` merges nothing.
        assert "a-merge-gated" not in said("git log --oneline | grep 'gh pr merge'", "e")
        # The same words as the act open them.
        assert "a-merge-gated" in said("cd /w && BRNRD_SAY=look gh pr checks 12 --watch", "f")
        assert "screens/a-gradient" in said("brnrd runtime mark w-1", "g")
        assert "shell/a-quota-reset" in said("brnrd runtime park w-1", "g2")
        assert "limbs/amazon" in _context(execute("pre", room, json.dumps({
            "tool_name": "WebFetch", "tool_input": {"url": "https://www.amazon.fr/gp/cart"}, "session_id": "i",
            "tool_use_id": "w", "hook_event_name": "PreToolUse"})))
        # Reading a note's own file does not open the note.
        assert "limbs/amazon" not in _context(execute("pre", room, json.dumps({
            "tool_name": "Read", "tool_input": {"file_path": "/x/self/memory/limbs/amazon.md"}, "session_id": "j",
            "tool_use_id": "r", "hook_event_name": "PreToolUse"})))
    finally:
        _kill(read_facts(home))


def test_a_scar_shows_its_line_and_path_only_once_per_body(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        first = _context(execute("pre", room, _call("gh pr checks 12", session="gen1")))
        assert "note (gh pr checks): self/memory/scars/git/a-merge-gated.md" in first
        assert "Read the exit code" not in first
        # The same body does not hear it again.
        assert "a-merge-gated" not in _context(execute("pre", room, _call("gh pr checks 13", session="gen1")))
        # A successor body hears the line again, never the body of the scar.
        second = _context(execute("pre", room, _call("gh pr checks 12", session="gen2")))
        assert "note (gh pr checks): self/memory/scars/git/a-merge-gated.md" in second
        assert "Read the exit code" not in second
    finally:
        _kill(read_facts(home))


def test_the_loom_writes_what_worked_and_what_blocked_and_the_stop_asks_one_line(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        execute("start", room, "{}")
        # An unmarked call is no record: only a marked crossing says what it reached.
        execute("post", room, _call("gh pr view 1", event="PostToolUse"))
        assert notes.hands(room) == {}
        execute("post", room, _call("BRNRD_SAY=look gh pr checks 12", event="PostToolUse"))
        execute("post", room, _call("BRNRD_SAY=look gh pr checks 13", event="PostToolUseFailure",
                                    error="Exit code 4\nHTTP 401: Bad credentials"))
        record = notes.hands(room)["gh"]
        assert record["worked"] and record["blocked"] and record["error"] == "HTTP 401: Bad credentials"
        said = _context(execute("pre", room, _call("gh pr checks 14", session="s9")))
        assert "last worked " in said and "last blocked " in said and "(HTTP 401: Bad credentials)" in said
        # The line rides a stop that already holds (here: the owed letter), once per body.
        first = json.loads(execute("stop", room, "{}"))
        assert "something blocked you this wake" in first["reason"] and "- gh: HTTP 401" in first["reason"]
        assert "something blocked" not in execute("stop", room, "{}")
        # Alone, a blocked call never holds a stop: the line is a fact, never a demand.
        from brr.loom.runtime import jack
        for name in ("_letter_miss", "_left", "_end_miss", "_guard_miss", "_kept_miss", "_receipt_miss",
                     "_readme_miss", "_mark_miss", "_known_miss"):  # nothing else holds this stop
            monkeypatch.setattr(jack, name, lambda *a, **k: "")
        execute("post", room, _call("BRNRD_SAY=look npm view brnrd", event="PostToolUseFailure", error="Exit code 1"))
        assert "something blocked" not in execute("stop", room, "{}")
    finally:
        _kill(read_facts(home))


def test_a_note_with_no_success_behind_it_for_30_days_is_unverified():
    note = notes.Note("memory/limbs/amazon.md", "Limb: Amazon", ("amazon.fr", "osascript"))
    now = time.time()
    old = {"osascript": {"worked": now - 31 * 86400}}
    assert notes.stamp(note, old, now).startswith("unverified")
    fresh = {"osascript": {"worked": now - 86400}}
    assert not notes.stamp(note, fresh, now).startswith("unverified")
    # Nothing ever reached: nothing to say, it is not claimed either way.
    assert notes.stamp(note, {}, now) == ""


def test_the_product_notes_ship_with_their_triggers():
    found = {n.path: n for n in notes._from_product()}
    assert {"brnrd:limbs/github.md", "brnrd:limbs/npm.md"} <= set(found)
    assert "npm" in found["brnrd:limbs/npm.md"].phrases and "gh" in found["brnrd:limbs/github.md"].phrases
    assert Path(notes.PRODUCT, "npm.md").is_file()


def test_a_phrase_ending_in_a_colon_or_slash_is_a_prefix():
    note = notes.Note("memory/scars/x.md", "x", ("telegram:", "rooms/"))
    assert notes.touched([note], "brnrd runtime send --to telegram:155783668 hi")
    assert notes.touched([notes.Note("m.md", "m", ("rm rooms/",))], "rm -r rooms/s-ab")
    assert not notes.touched([note], "rm -r rooms/s-ab")  # an argument alone names nothing
    assert not notes.touched([notes.Note("m.md", "m", ("telegram",))], "telegramx")


def test_a_mark_an_env_word_and_an_argument_name_nothing_and_a_leading_flag_hides_no_verb():
    """``git -C dir commit`` once read as the verb ``git`` alone (letter b868y); a mark, an env
    prefix and an argument once named a note wherever they stood (letter bouq4)."""
    def hit(phrase, command):
        return bool(notes.touched([notes.Note("memory/scars/x.md", "x", (phrase,))], command))

    mark = "BRNRD" + "_SAY"
    assert not hit(mark, f'{mark}="change · self · land · revert" brnrd runtime send-self --room .')
    assert hit("send-self", f'{mark}="change · self · land · revert" brnrd runtime send-self --room .')
    assert not hit("GH_TOKEN", "GH_TOKEN=x gh api user")
    assert not hit("node_modules", "rm -rf src/frontend/node_modules")
    assert not hit("PATH", "ls --path x")
    assert hit("commit", "git -C ../brnrd commit -qam msg")
    assert hit("git commit", "git -C ../brnrd commit -qam msg")
    assert hit("git commit", "git -c user.name=x commit -m msg")
    assert hit("pr view", "gh -R o/r pr view 12")
    assert hit("pr view", "gh --repo=o/r pr view 12")
    # Still no word from a message or from an argument after a flag.
    assert not hit("order", 'git -C ../brnrd commit -qam "order the rows by age"')
    assert not hit("order", 'brnrd runtime send-self --room . -m "order the rows"')
    assert not hit("tests", "git -C ../brnrd diff --stat tests")
    # A redirect to a descriptor is a word, not an operator that opens a command.
    assert [c.chain for c in notes.shell_act("make 2>&1 | tail -3").commands] == [("make",), ("tail",)]


def test_scar_report_counts_displays_and_only_their_own_failures(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime import scar_log

    failing = "memory/scars/git/a-merge-gated.md"
    working = "memory/scars/git/a-fetch.md"
    home, room = _body(tmp_path, monkeypatch, {
        working: "# Fetch first\ntrigger: git fetch\ndate: 2026-11-01\n",
    })
    now = time.time()
    try:
        monkeypatch.setattr(notes.time, "time", lambda: now)

        def call(command, ident, session, error=None):
            execute("pre", room, _call(command, session=session, ident=ident))
            event = "PostToolUseFailure" if error else "PostToolUse"
            execute("post", room, _call(command, session=session, ident=ident, event=event, error=error))

        now -= scar_log.WINDOW + 1
        call("gh pr checks 12", "old", "old-body", "outside the window")
        now += scar_log.WINDOW + 1
        # The later failure in the same body does not show the scar again.
        call("gh pr checks 12", "first", "s1", "Exit code 1\nfirst failure")
        call("gh pr checks 13", "repeat", "s1", "no scar shown")
        now += 1
        call("gh pr checks 14", "second", "s2", "Exit code 1\nlatest failure")
        now += 1
        call("gh pr checks 15", "third", "s3")
        call("git fetch", "fetch", "s3")
        call("echo ada", "page", "s3", "not a scar")

        record = home.root / "loom" / notes.HANDS
        assert not record.exists()
        assert runtime_main(["scars", "--home", str(home.root)]) == 0
        text = capsys.readouterr().out
        failures, noise = text.split("Most-fired scars (up to 20)")
        assert f"{failing}: 3 fired, 2 failed" in failures
        assert "latest failure" in failures
        assert "first failure" not in text and "outside the window" not in text
        assert "no scar shown" not in text and "people/ada" not in text
        assert working not in failures
        assert f"{failing}: 3 fired" in noise
        assert f"{working}: 1 fired" in noise
        assert not record.exists()
    finally:
        _kill(read_facts(home))


def test_hook_caps_plain_scar_matches_and_shows_all_unseen_specific_matches(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, {
        "memory/scars/git/a-loose.md": "# Loose trigger\ntrigger: rsync\ndate: 2026-11-01\n",
        "memory/scars/git/b-loose.md": "# Another trigger\ntrigger: rsync\ndate: 2026-11-01\n",
        "memory/scars/git/a-fetch.md": "# Fetch first\ntrigger: git fetch\ndate: 2026-11-01\n",
    })
    try:
        for index in range(2):
            context = _context(execute("pre", room, _call("rsync a b", ident=str(index))))
            assert context.count("self/memory/scars/") == 1
        context = _context(execute("pre", room, _call("rsync a b", ident="third")))
        assert "self/memory/scars/" not in context

        command = "gh pr checks 12 && git fetch"
        first = _context(execute("pre", room, _call(command, ident="specific-first")))
        assert "self/memory/scars/git/a-merge-gated.md" in first
        assert "self/memory/scars/git/a-fetch.md" in first
        second = _context(execute("pre", room, _call(command, ident="specific-repeat")))
        assert "self/memory/scars/" not in second
    finally:
        _kill(read_facts(home))


def test_scars_cli_lists_retirement_candidates(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.scar_log import LOG

    home, room = _body(tmp_path, monkeypatch)
    try:
        path = home.root / "loom" / LOG
        candidate = "memory/scars/git/a-merge-gated.md"
        failing = "memory/scars/git/other.md"
        now = time.time()
        rows = [{"at": now, "call": str(i), "paths": [failing] if i == 0 else [candidate, failing]}
                for i in range(201)]
        rows.append({"at": now, "call": "0", "failure": "Exit code 1"})
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        assert runtime_main(["scars", "--home", str(home.root)]) == 0
        retirement = capsys.readouterr().out.split("Retirement candidates")[1]
        assert candidate in retirement
        assert failing not in retirement
    finally:
        _kill(read_facts(home))


def test_scars_cli_reads_without_opening_a_lock(tmp_path, monkeypatch, capsys):
    from brr.loom.runtime.scar_log import LOG

    home, room = _body(tmp_path, monkeypatch)
    try:
        log = home.root / "loom" / LOG
        log.with_suffix(".lock").mkdir()
        execute("pre", room, _call("gh pr checks 12"))
        assert runtime_main(["scars", "--home", str(home.root)]) == 0
        assert "memory/scars/git/a-merge-gated.md: 1 fired" in capsys.readouterr().out
    finally:
        _kill(read_facts(home))


def test_html_advice_at_creation_once_and_on_attachment_in_a_new_session(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        def hint(cmd, session="one"):
            return "brnrd runtime page" in _context(execute("pre", room, _call(cmd, session=session)))

        assert not hint("cat report.html")
        assert not hint("echo 'send this as a report.html'")
        assert hint("cat > report.HTML <<EOF\n<p>hello</p>\nEOF")
        send = "brnrd runtime send --to channel:cloud/loom:ada --attach report.html hello"
        assert not hint(send)
        assert not hint(send.replace("report.html", "image.png"), "two")
        assert hint(send, "two")
        assert hint(send.replace("--attach ", "--attach="), "equals")
        write = json.dumps({"tool_name": "Write", "tool_input": {"file_path": "/tmp/demo.html"},
                            "session_id": "three", "hook_event_name": "PreToolUse"})
        assert "static preview" in _context(execute("pre", room, write))
    finally:
        _kill(read_facts(home))
