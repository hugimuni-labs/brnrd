"""A note comes up when the command is the act it warns about, and a block is the hand's own word.

The calls of inbox gen 1185 (2026-12-26 04:43Z to 04:48Z, letter bouq4), replayed through the
real hook on a room seeded with the notes they raised, triggers as they stood that day.
"""
from __future__ import annotations

import json
import time

import pytest

from brr.loom.runtime import notes, shellact
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import read_facts

from test_notes import _body, _call, _context
from test_project_repos import _kill

MARK = "BRNRD" + "_SAY"


def _scar(title: str, trigger: str) -> str:
    return f"# {title}\ntrigger: {trigger}\ndate: 2026-11-01\n\nRule.\n"


SEED = {
    "memory/scars/git/grepped-checks.md": _scar("A merge gated on grepped check output",
                                                "gh pr checks, merge, CI green, gate, pending, grep, awk, self-merge"),
    "memory/scars/git/stacked.md": _scar("A stacked PR", "gh pr merge, PUT /pulls/<n>/merge, 403"),
    "memory/scars/git/publish-branch.md": _scar("publish pushes the thread branch", "publish, git checkout -B"),
    "memory/scars/shell/grep-head.md": _scar("A grep cut by head", "grep, head, absence"),
    "memory/scars/shell/str-replace.md": _scar("A no-op replace", "str.replace, sed, patch, heredoc"),
    "memory/scars/shell/late-mark.md": _scar("A mark after a command", f"{MARK}, gh pr create, send-self"),
    "memory/scars/loom/delivery.md": _scar("A deliver posts its line", f"--deliver, wish --result, {MARK}"),
    "memory/scars/loom/no-repo.md": _scar("A thread without a repo", "--repo, threads/<id>/seat"),
    "memory/scars/tests/fakebody.md": _scar("A fake loom body that ignores its stop letters",
                                            "fakebody, thread:inbox, snapshot"),
    "memory/scars/public/plain-words.md": _scar("A Telegram reply is plain words", "telegram:, take, recording"),
    "memory/scars/public/probe.md": _scar("A probe send is delivered", "brnrd runtime send --to channel:"),
    "memory/moves/workers.md": _scar("Workers go first", "--body, --spend, handoff"),
    "memory/limbs/gh.md": _scar("Limb: GitHub, through the gh shim", "gh pr view, no checks reported"),
    "memory/limbs/external.md": _scar("Limb: an external volume", "ls, ffprobe"),
    "memory/limbs/wish.md": _scar("Limb: brnrd runtime wish", "brnrd runtime wish, wish --left"),
    "memory/limbs/python.md": _scar("Limb: Python in a room", "python, python3"),
    "memory/limbs/scw.md": _scar("Limb: scw", "scw, scaleway"),
}

# The letter's calls that were not the act of any note they raised.
QUIET = [
    "date -u +%H:%MZ",
    "grep -n merge threads/inbox/README.md",
    "sed -n 1,40p threads/inbox/README.md",
    "grep -rn trigger memory | head -20",
    "ls -la memory",
    "brnrd runtime send --re s-1/a --to thread:inbox 'merged, take it to telegram:1'",
    "brnrd runtime update take",
    "brnrd runtime send --help | grep -E -- '--repo|--body|--spend'",
    f"{MARK}=look gh pr list -R o/r",
    "gh pr merge --help",
]

# The acts that cannot be taken back, as a shell may spell them, and the scar each must raise.
ACTS = [
    (f'{MARK}="final · merge · l-1" gh pr merge 12 --merge', "git/stacked"),
    (f'{MARK}="final · merge · l-1" gh pr merge 12 --merge', "git/grepped-checks"),
    ("cd ../brnrd && gh pr -R o/r merge 12", "git/stacked"),
    ("echo y | gh pr merge 12", "git/stacked"),
    ("timeout 60 gh pr merge 12", "git/stacked"),
    ("bash -lc 'gh pr merge 12 --squash'", "git/stacked"),
    ('out="$(gh pr merge 12 --squash)"', "git/stacked"),
    ("for p in 1 2; do gh pr merge $p; done", "git/stacked"),
    ("brnrd runtime run -- gh pr merge 12", "git/stacked"),
    ("brnrd runtime publish brnrd --pr 12", "git/publish-branch"),
    ("python3 -m brr.loom.runtime publish brnrd", "git/publish-branch"),
    ("brnrd runtime send --re l/1 --to telegram:155 'hi'", "public/plain-words"),
    ('brnrd runtime send --re "$(cat id)" --to=channel:cloud/telegram:1 "$(cat "$TMPDIR/x")"', "public/plain-words"),
    ("brnrd runtime send --to channel:mine 'hi'", "public/probe"),
    ("gh pr checks 12 --watch", "git/grepped-checks"),
]


def _raised(room, command: str, session: str) -> list[str]:
    """The notes the hook shows at a call, one that it goes on to refuse for its mark included."""
    out = execute("pre", room, _call(command, session=session))
    said = _context(out) or (json.loads(out)["hookSpecificOutput"].get("permissionDecisionReason", "") if out else "")
    return [ln for ln in said.splitlines() if ln.startswith("note (")]


def _fail(room, command: str, printed: str) -> None:
    execute("post", room, _call(f"{MARK}=look {command}", event="PostToolUseFailure",
                                error="Exit code 1\n" + printed))


def test_the_inbox_calls_raise_no_note_and_every_irreversible_act_still_does(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, SEED)
    try:
        raised = {c: _raised(room, c, f"q{i}") for i, c in enumerate(QUIET)}
        assert {c: r for c, r in raised.items() if r} == {}
        missing = [(c, scar) for i, (c, scar) in enumerate(ACTS)
                   if not any(scar in ln for ln in _raised(room, c, f"a{i}"))]
        assert missing == []
        # A read a note spells out still raises that note, and only that one.
        assert [ln.split(": ")[1] for ln in _raised(room, f"{MARK}=look gh pr view 12 --json state", "v")] == [
            "self/memory/limbs/gh.md"]
    finally:
        _kill(read_facts(home))


def test_a_send_to_a_person_opens_their_page_before_the_scars_of_the_send(tmp_path, monkeypatch):
    scars = {f"memory/scars/public/s{i}.md": _scar(f"scar {i}", "send --to channel:") for i in range(notes.AT_ONCE + 1)}
    page = {"people/bea/page.md": "# bea\ntrigger: telegram:155\n\n## who\n"}
    home, room = _body(tmp_path, monkeypatch, {**scars, **page})
    try:
        raised = _raised(room, "brnrd runtime send --re l/1 --to channel:cloud/telegram:155 'hi'", "s")
        assert len(raised) == notes.AT_ONCE and "self/people/bea/page.md" in raised[0]
    finally:
        _kill(read_facts(home))


def test_a_phrase_goes_on_from_its_command_and_a_read_is_named_only_when_spelled_out():
    def hit(phrase, command):
        return bool(notes.touched([notes.Note("memory/scars/x.md", "x", (phrase,))], command))

    assert hit("send --to", "brnrd runtime send --re a --to thread:x hi")
    assert hit("pytest -n", "python3 -m pytest -q -n 4 tests") and hit("pytest tests/loom", "uv run pytest tests/loom/test_x.py")
    assert hit("gate.py", "python3 scripts/gate.py") and hit("python3 - <<", "python3 - <<'EOF'\nx\nEOF")
    assert not hit("send --re --re", "brnrd runtime send --re a --to thread:x hi")
    assert hit("send --re --re", "brnrd runtime send --re a --re b --to thread:x hi")
    assert not hit("gh 401", "gh pr merge 401")  # an operand is reached only past the last subcommand
    assert not hit("cat food", "cat food") and not hit("grep readers", "grep -rn readers src")
    assert hit("ps -o command", "ps -ax -o command") and hit("date -u", "date -u")
    assert hit("sed", "sed -i '' s/a/b/ f") and not hit("sed", "sed -n 3p f")
    assert hit("gh", "gh api -X DELETE repos/o/r") and not hit("gh", "gh api repos/o/r")
    assert not any(hit("brnrd", f"brnrd runtime {read}") for read in ("lib list", "kit list", "mcp list", "run --list"))
    assert hit("brnrd", "brnrd runtime lib add x y") and hit("brnrd", "brnrd runtime run -- ls --list")
    assert hit("lib list", "brnrd runtime lib list") and hit("lib", "brnrd runtime lib add x y")
    assert hit("find", "find . -name '*.pyc' -delete") and not hit("find", "find . -name x")
    # Letter text is never the call, whatever it holds.
    assert not hit("gh pr merge", "brnrd runtime send --to thread:x 'run gh pr merge 12 --help'")
    assert not hit("gh pr merge", "cat > f <<'EOF'\ngh pr merge 12\nEOF")


NOT_A_BLOCK = [
    # The samples of 2026-12-26, each with a call that leaves it.
    ("gh pr checks 12", "Link liveness (full sweep)\tskipping\t0\thttps://github.com/o/r/actions/runs/1/job/2"),
    ("gh pr view 12; ls /x/*.toml", "(eval):1: no matches found: /x/*.toml"),
    ("scw container container get x | python3 -c 'import sys; print(sys.argv)'", "['BRNRD_APPLE_CLIENT_ID', 'BRNRD_APPLE_KEY_ID']"),
    ("brnrd runtime wish w-1", '  e.g. brnrd runtime wish <w-id> --left "next step"'),
    ("brnrd runtime publish brnrd", "<bash output unavailable: output file /private/tmp/x could not be read>"),
    ("git fetch origin && git log --oneline -1", "045c11e14 Merge pull request #3396 from o/failed-error"),
    ("python3 x.py; cat tmp/none.log", "cat: tmp/none.log: No such file or directory"),
    ("sh loop.sh", "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)"),
    # Another command ran beside the hand and the line is not signed: whose it is, nobody can say.
    ("gh pr view 12 && ./deploy", "connection refused"),
]


def test_a_line_that_is_not_the_hands_own_refusal_is_no_block(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, SEED)
    try:
        execute("start", room, "{}")
        for i, (command, printed) in enumerate(NOT_A_BLOCK):
            _fail(room, command, printed)
            assert "blocked" not in str(notes.hands(room)), command
            assert "last blocked" not in _context(execute("pre", room, _call(command, session=f"next{i}")))
        assert notes.blocked_since(room, 0) == []
    finally:
        _kill(read_facts(home))


A_BLOCK = [
    ("gh pr view 12", "HTTP 401: Bad credentials (https://api.github.com/graphql)\nTry gh auth login", "gh",
     "HTTP 401: Bad credentials (https://api.github.com/graphql)"),
    ("gh pr view 12 && ./deploy", "GraphQL: Resource not accessible by integration", "gh",
     "GraphQL: Resource not accessible by integration"),
    ("gh pr merge 12 --merge", "X Pull request #12 is not mergeable: the base branch policy prohibits the merge.\n"
     "To have the pull request merged after all the requirements have been met, add the `--auto` flag.", "gh",
     "X Pull request #12 is not mergeable: the base branch policy prohibits the merge."),
    ("git fetch origin", "From github.com:o/r\nfatal: couldn't find remote ref x", "git",
     "fatal: couldn't find remote ref x"),
    ("brnrd runtime wish w-1", 'no such wish w-1. Fix: name an open one\n  e.g. brnrd runtime wish <w-id>', "brnrd",
     "no such wish w-1. Fix: name an open one"),
    ("scw container container get x", "(eval):1: command not found: scw", "scw", "(eval):1: command not found: scw"),
    ("python3 x.py | tail -3", "Traceback (most recent call last):\nValueError: bad", "python3", "ValueError: bad"),
    ("brnrd runtime run -- x", "[Errno 1] Operation not permitted: '/h/.limit.lock'\n  e.g. brnrd runtime run -- <command>",
     "brnrd", "[Errno 1] Operation not permitted: '/h/.limit.lock'"),
]


def test_a_block_keeps_the_hands_own_error_line(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, SEED)
    try:
        for command, printed, key, line in A_BLOCK:
            _fail(room, command, printed)
            assert notes.hands(room)[key]["error"] == line
    finally:
        _kill(read_facts(home))


def test_a_stamp_from_before_this_rule_shows_no_sample():
    """``why`` was the last line of any failed call; the next block of the hand replaces it."""
    note, now = notes.Note("memory/limbs/gh.md", "gh", ("gh pr view",)), time.time()
    old = {notes.NOTES: {note.path: {"worked": now - 60, "blocked": now - 30, "why": "Link liveness skipping 0"}}}
    assert notes.stamp(note, old, now).startswith("last worked ") and "blocked" not in notes.stamp(note, old, now)


def test_a_run_the_call_only_launched_stamps_no_hand_as_worked(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch, SEED)
    try:
        execute("post", room, _call(f"{MARK}=look brnrd runtime run -- gh pr view 12 --watch", event="PostToolUse"))
        assert "memory/limbs/gh.md" not in notes.hands(room).get(notes.NOTES, {})
    finally:
        _kill(read_facts(home))


@pytest.mark.parametrize("command, chains", [
    ("X=1 sudo -u me env -u Y git -C d push", [("git", "push")]),
    ("ls | xargs -n 1 gh pr close", [("ls",), ("gh", "pr", "close")]),
    ("command -v gh", [("which",)]),
    ("echo 'a; gh pr merge 1'", [("echo",)]),
    ('git commit -m "$(date -u) done"', [("date",), ("git", "commit")]),
    ("if ! gh pr merge 1; then echo no; fi", [("gh", "pr", "merge"), ("echo",)]),
    ("echo $(( 1 + 2", [("echo",), ("1",)]),
    ("'", []), ("", []),
])
def test_every_command_a_line_runs_is_read(command, chains):
    assert [c.chain for c in shellact.read(command)] == chains
