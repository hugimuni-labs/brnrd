"""Sensors at the three doors brnrd owns, through the entry points a body uses.

A passage is recorded with its sentence (BRNRD_SAY) or its absence; nothing is
refused or judged; a passage with no sentence tells the person once per window.
"""
import json
import subprocess
import sys
import time

import pytest

from brr.loom.runtime import audit
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.loom import _env

from test_body_gh import _fake_gh, _room as _gh_room
from test_wishes import command, ledger  # noqa: F401  (ledger is a fixture)


def _passages(home: Home) -> list[dict]:
    base = home.root / "audit" / home.install_id()
    rows = [json.loads(line) for p in sorted(base.glob("*/entries.jsonl")) for line in p.read_bytes().splitlines()]
    return [row["event"] for row in rows if row["kind"] == "door"]


def _notes(home: Home) -> list:
    return [f for f in read_facts(home) if f.kind == "letter" and "door-unsaid" in str(f.data.get("id", ""))]


@pytest.fixture
def person(ledger, monkeypatch):
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    monkeypatch.delenv(audit.SAY, raising=False)
    return home, seat


def test_send_to_a_person_is_a_passage_with_its_sentence_or_one_note(person, monkeypatch):
    home, seat = person
    # Sensors off: the send goes, nothing is recorded, nobody is told.
    command(home, seat, "send", "--to", "channel:mine/42", "before")
    writer = audit.Writer(home, doors=True)
    try:
        monkeypatch.setenv(audit.SAY, "telling ada the build is green, her letter asked (l-1)")
        command(home, seat, "send", "--to", "channel:mine/42", "said")
        monkeypatch.delenv(audit.SAY)
        command(home, seat, "send", "--to", "channel:mine/42", "unsaid one")
        command(home, seat, "send", "--to", "channel:mine/42", "unsaid two")
    finally:
        writer.close()
    passages = _passages(home)
    assert [(p["door"], p["act"], p["target"]) for p in passages] == [("send", "letter", "channel:mine/42")] * 3
    assert [p["sentence"] for p in passages] == [
        "telling ada the build is green, her letter asked (l-1)", None, None]
    notes = _notes(home)
    # A burst of two unsaid passages is one note, to the person's channel.
    assert len(notes) == 1 and notes[0].data["to"] == "channel:mine/42"
    counts = audit.doors(home.root / "audit" / home.install_id())
    assert counts["send"] == {"seen": 3, "declared": 1}
    assert counts["publish"] == counts["forge"] == {"seen": 0, "declared": 0}
    assert audit.verify(home.root / "audit" / home.install_id())["entries"] == 3


def test_trust_reads_mixed_door_rows_from_the_journal(person, monkeypatch, capsys):
    from brr.loom.runtime import trust
    from brr.loom.runtime.port import render_boundary

    home, seat = person
    (home.root / "loom/install-id").write_text(home.install_id() + "\n")
    (seat / "port/in").mkdir(parents=True, exist_ok=True)
    (seat / "port/in/boundary.md").write_text(render_boundary(seat.name, 7, "work", [], set(), {}))
    monkeypatch.setenv("CODEX_THREAD_ID", "codex-session")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    writer = audit.Writer(home, doors=True)
    try:
        writer.journal.append({"kind": "door", "event": {
            "id": "old-door", "at_ns": time.time_ns(), "door": "forge",
            "act": "pr merge", "sentence": None,
        }})
        command(home, seat, "send", "--to", "channel:mine/42", "unsaid")
        monkeypatch.delenv("CODEX_THREAD_ID")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "claude-session")
        command(home, seat, "send", "--to", "channel:mine/42", "also unsaid")
        old, codex, claude = _passages(home)
        assert "wake" not in old and "session" not in old
        assert (codex["wake"], codex["session"]) == (7, "codex-session")
        assert (claude["wake"], claude["session"]) == (7, "claude-session")
        assert trust.main(["--home", str(home.root)]) == 0
        line = capsys.readouterr().out
        assert "0 granted, 0 refused: ledger, unchained" in line
        assert "3 unsaid passages" in line
        assert "coverage unknown; audit-warning absent" in line
    finally:
        writer.close()
    assert audit.verify(writer.journal.base)["entries"] == 3
    assert trust.main(["--home", str(home.root)]) == 0
    assert "capture off" in capsys.readouterr().out


def test_trust_reports_a_broken_committed_chain(person, capsys):
    from brr.loom.runtime import trust
    from brr.loom.runtime.config import set_value

    home, seat = person
    (home.root / "loom/install-id").write_text(home.install_id() + "\n")
    set_value(home.root, "audit", "on")
    writer = audit.Writer(home, doors=True)
    try:
        command(home, seat, "send", "--to", "channel:mine/42", "unsaid")
    finally:
        writer.close()

    entries = writer.journal.epoch / "entries.jsonl"
    original = entries.read_bytes()
    tampered = original.replace(b"channel:mine/42", b"channel:mine/43", 1)
    assert tampered != original and len(tampered) == len(original)
    entries.write_bytes(tampered)
    assert trust.main(["--home", str(home.root)]) == 0
    line = capsys.readouterr().out
    assert "journal fails verification:" in line
    assert "broken chain at entry 1" in line
    assert "journal unavailable" not in line


def test_trust_reads_a_garbled_writer_reply_as_unavailable_not_broken(person, capsys):
    import socket
    import threading

    from brr.loom.runtime import trust
    from brr.loom.runtime.config import set_value

    home, _ = person
    (home.root / "loom/install-id").write_text(home.install_id() + "\n")
    set_value(home.root, "audit", "on")
    server = socket.create_server(("127.0.0.1", 0))

    def garble():
        conn, _ = server.accept()
        with conn:
            conn.recv(4096)
            conn.sendall(b"not json\n")

    thread = threading.Thread(target=garble, daemon=True)
    thread.start()
    try:
        audit._endpoint(home).write_text(json.dumps({"port": server.getsockname()[1], "token": "t"}))
        assert trust.main(["--home", str(home.root)]) == 0
    finally:
        thread.join(5)
        server.close()
    line = capsys.readouterr().out
    assert "journal unavailable" in line
    assert "fails verification" not in line


def test_audit_without_doors_records_no_passage(person):
    home, seat = person
    writer = audit.Writer(home)
    try:
        command(home, seat, "send", "--to", "channel:mine/42", "unsaid")
    finally:
        writer.close()
    assert _passages(home) == [] and _notes(home) == []


def test_the_count_reads_a_period(person, monkeypatch):
    home, seat = person
    writer = audit.Writer(home, doors=True)
    try:
        monkeypatch.setenv(audit.SAY, "why")
        command(home, seat, "send", "--to", "channel:mine/42", "one")
    finally:
        writer.close()
    base = home.root / "audit" / home.install_id()
    at = _passages(home)[0]["at_ns"]
    assert audit.doors(base, since_ns=at + 1)["send"] == {"seen": 0, "declared": 0}
    assert audit.doors(base, until_ns=at + 1)["send"] == {"seen": 1, "declared": 1}


def test_publish_records_the_push_after_it_went(tmp_path, monkeypatch):
    from test_publish import _kill, _note, _open, _tip, _verb
    monkeypatch.delenv(audit.SAY, raising=False)
    root, room, checkout, _bare = _open(tmp_path)
    home = Home(root)
    writer = audit.Writer(home, doors=True)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        commit = _tip(checkout, "HEAD")
        monkeypatch.setenv(audit.SAY, "pushing the fix for review, his letter asked (l-2)")
        proc = _verb(room, "widget")
        assert proc.returncode == 0, proc.stderr
    finally:
        writer.close()
        _kill(read_facts(home))
    [passage] = _passages(home)
    assert (passage["door"], passage["act"]) == ("publish", "push")
    assert passage["target"] == f"widget loom/work {commit}"
    assert passage["sentence"] == "pushing the fix for review, his letter asked (l-2)"


def _shim_home(tmp_path, monkeypatch):
    """The real gh shim, with a real ``brnrd`` at entry.shim() running this checkout's runtime."""
    from pathlib import Path
    from brr.loom.runtime import entry
    import brr
    shim = entry.shim()
    shim.parent.mkdir(parents=True, exist_ok=True)
    src = Path(brr.__file__).resolve().parent.parent
    shim.write_text(f'#!/bin/sh\n[ "$1" = runtime ] && shift\n'
                    f'PYTHONPATH={src} exec {sys.executable} -m brr.loom.runtime "$@"\n')
    shim.chmod(0o755)
    real = _fake_gh(tmp_path, monkeypatch)
    room = _gh_room(tmp_path, "home-token")
    (room / "port/in").mkdir(parents=True, exist_ok=True)
    return real, room, Home(room.parent.parent)


@pytest.mark.parametrize("args, act, target", [
    (["pr", "comment", "12", "--body", "x"], "pr comment", "12"),
    (["pr", "close", "12"], "pr close", "12"),
    (["issue", "comment", "7", "-b", "y"], "issue comment", "7"),
])
def test_the_gh_shim_records_forge_acts_and_still_runs_them(tmp_path, monkeypatch, args, act, target):
    real, room, home = _shim_home(tmp_path, monkeypatch)
    writer = audit.Writer(home, doors=True)
    try:
        env = _env(room)
        env.pop(audit.SAY, None)
        env[audit.SAY] = "closing the duplicate, ada said so (l-3)"
        proc = subprocess.run(["gh", *args], env=env, capture_output=True, text=True, timeout=60)
        assert (proc.returncode, proc.stdout) == (0, "home-token\n"), proc.stderr
        proc = subprocess.run(["gh", "repo", "view", "o/r"], env=env, capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0
    finally:
        writer.close()
    [passage] = _passages(home)
    assert (passage["door"], passage["act"], passage["target"]) == ("forge", act, target)
    assert passage["sentence"] == "closing the duplicate, ada said so (l-3)"


def test_the_gh_shim_with_capture_off_runs_no_sensor(tmp_path, monkeypatch):
    _real, room, home = _shim_home(tmp_path, monkeypatch)
    proc = subprocess.run(["gh", "pr", "comment", "1"], env=_env(room), capture_output=True, text=True, timeout=60)
    assert (proc.returncode, proc.stdout) == (0, "home-token\n")
    assert not (home.root / "audit").exists()


def test_a_door_entry_that_is_malformed_is_dropped_and_the_writer_keeps_serving(tmp_path, capsys):
    import socket
    home = Home(tmp_path)
    writer = audit.Writer(home, doors=True)
    try:
        endpoint = json.loads((home.root / "loom/audit-endpoint.json").read_bytes())
        for bad in ({"id": "x", "door": "room-edge", "act": "rm", "at_ns": 1},
                    {"id": "x", "door": "send", "act": "", "at_ns": 1},
                    {"id": "x", "door": "send", "act": "letter", "at_ns": 1, "sentence": 3}):
            with socket.create_connection(("127.0.0.1", endpoint["port"]), timeout=1) as conn:
                conn.sendall(audit.canonical({"token": endpoint["token"], "door": bad}) + b"\n")
                assert conn.recv(3) == b""
        room = tmp_path / "rooms" / "s-abcd-aaaaaa"
        room.mkdir(parents=True)
        audit.passage(room, "forge", "pr merge", "9")
    finally:
        writer.close()
    assert [p["act"] for p in _passages(home)] == ["pr merge"]
    assert writer.error is None
    capsys.readouterr()
    assert audit.main(["doors", "--home", str(home.root)]) == 0
    assert json.loads(capsys.readouterr().out)["forge"] == {"seen": 1, "declared": 0}
    assert audit.main(["verify", "--home", str(home.root)]) == 0


@pytest.fixture
def recording_gh(tmp_path, monkeypatch):
    """Run the generated port/bin/gh; replace only the downstream executable."""
    from brr.loom.runtime.ledger import Fact, append

    real, room, home = _shim_home(tmp_path, monkeypatch)
    room = room.rename(room.with_name("s-aaaa-origin"))
    real.write_text(f"""#!{sys.executable}
import json
import sys
from pathlib import Path

args = sys.argv[1:]
body = None
for flag in ('--body', '-b', '--comment', '-c', '--body-file', '--input', '--raw-field', '--field'):
    if flag not in args or args.index(flag) + 1 == len(args):
        continue
    value = args[args.index(flag) + 1]
    if flag in ('--body-file', '--input'):
        body = sys.stdin.read() if value == '-' else Path(value).read_text()
    elif flag == '--raw-field' and value.startswith('body='):
        body = value.partition('=')[2]
    elif flag == '--field' and value == 'body=@-':
        body = sys.stdin.read()
    elif flag not in ('--raw-field', '--field') and not value.startswith('-'):
        body = value
print(json.dumps(dict(args=args, body=body)))
""")
    identity = room / "self/core/identity.md"
    identity.parent.mkdir(parents=True)
    identity.write_text(" handle....: Finch\n")
    (home.root / "loom/install-id").write_text("aaaa\n")
    with (home.root / "loom/config.toml").open("a") as config:
        config.write('board_port = "8765"\n')
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": room.name, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))

    def cite_person(thread="work", sender="person:Ada"):
        ident = "l-origin-" + thread
        append(home, Fact(kind="letter", by="loom:aaaa", id=ident, data={
            "id": ident, "from": sender, "to": f"thread:{thread}", "body": "private request",
        }))
        wish = "w-origin-" + thread
        append(home, Fact(kind="wish", by=f"strand:{room.name}", id=wish, data={
            "wish": wish, "says": [{"letter": ident}], "from": "person", "line": "private request", "thread": thread,
        }))

    env = _env(room)

    def call(args, *, stdin=None, cwd=None):
        proc = subprocess.run(["gh", *args], env=env, input=stdin, capture_output=True,
                              text=True, timeout=30, cwd=cwd)
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr == ""
        return json.loads(proc.stdout)

    def raw(args, *, stdin=None, cwd=None):
        return subprocess.run(["gh", *args], env=env, input=stdin, capture_output=True,
                              text=True, timeout=30, cwd=cwd)

    call.raw = raw
    return call, cite_person


_ORIGIN = "Attributed to Finch for Ada · install aaaa · thread [work](http://127.0.0.1:8765/dashboard/thread/work)"


@pytest.mark.parametrize("args", [
    ["pr", "create", "--title", "A patch", "--body"],
    ["pr", "comment", "7", "--body"],
    ["pr", "review", "7", "-a", "-b"],
    ["pr", "review", "7", "-r", "-b"],
    ["issue", "create", "--title", "An issue", "-b"],
    ["issue", "comment", "7", "--body"],
    ["issue", "close", "7", "--comment"],
    ["api", "repos/{owner}/{repo}/issues/7/comments", "-f", "body="],
    ["api", "repos/org/repo/pulls/7/comments/5/replies", "-f", "body="],
    ["api", "repos/org/repo/pulls/7/reviews", "-X", "POST", "-F", "body="],
])
def test_the_gh_shim_attributes_posts_and_intake_ignores_them(recording_gh, args):
    from brr.loom.runtime.comments import _row

    gh, cite_person = recording_gh
    cite_person()
    cite_person("other", "person:Eve")
    if args[-1] == "body=":
        args = [*args[:-1], "body=Hello"]
    else:
        args = [*args, "Hello"]
    body = gh(args)["body"]
    assert body == f"Hello\n\n{_ORIGIN}\n\n<!-- brnrd:aaaa -->"
    assert _row("org/repo", 7, "comment", {"body": body, "user": {"type": "User"}})["bot"]


def test_the_gh_shim_preserves_legacy_and_new_footers_on_edits(recording_gh):
    gh, cite_person = recording_gh
    cite_person()
    legacy = "Text\n\nOpened by resident brnrd for Ada · install aaaa · thread work\n\n<!-- brnrd -->"
    assert gh(["pr", "create", "--body", legacy])["body"] == legacy
    current = gh(["issue", "create", "-b", "Text\n\n<!-- brnrd -->"])["body"]
    assert current.endswith(f"{_ORIGIN}\n\n<!-- brnrd -->")
    edited = current.replace("Text", "Edited")
    assert gh(["issue", "edit", "7", "-b", edited])["body"] == edited
    appended = edited + "\n\nMore text"
    assert gh(["issue", "edit", "7", "-b", appended])["body"] == appended
    assert gh(["pr", "edit", "7", "-b", "Replacement"])["body"].count(_ORIGIN) == 1


def test_the_gh_shim_signs_file_stdin_and_json_bodies(recording_gh, tmp_path):
    gh, cite_person = recording_gh
    cite_person()
    source = tmp_path / "description"
    source.write_text("From file")
    got = gh(["pr", "create", "--body-file", str(source)])["body"]
    assert got.startswith(f"From file\n\n{_ORIGIN}")
    assert source.read_text() == "From file"
    got = gh(["pr", "comment", "7", "-F-"], stdin="From stdin")["body"]
    assert got.startswith(f"From stdin\n\n{_ORIGIN}")
    got = gh(["api", "repos/org/repo/issues/comments/7", "-X", "PATCH",
              "--input", "-", "-f", "body=query"], stdin='{"body":"From JSON","other":7}')
    assert "body=query" in got["args"]
    assert json.loads(got["body"]) == {
        "body": f"From JSON\n\n{_ORIGIN}\n\n<!-- brnrd:aaaa -->", "other": 7,
    }


def test_the_gh_shim_names_the_absence_of_a_person_and_preserves_nonwrites(recording_gh):
    gh, _ = recording_gh
    assert "Finch for no recorded person · install aaaa" in gh(["pr", "comment", "1", "-b", "Hello"])["body"]
    assert gh(["pr", "review", "7", "--approve"]) == {
        "args": ["pr", "review", "7", "--approve"], "body": None,
    }
    for args in (["api", "repos/org/repo/issues/7/comments", "-X", "GET", "--raw-field", "body=query"],
                 ["api", "repos/org/repo/dispatches", "--raw-field", "body=other request"],
                 ["pr", "create", "--fill"]):
        assert gh(args)["args"] == args


def test_a_pr_body_over_1500_characters_is_refused(recording_gh):
    gh, _ = recording_gh
    proc = gh.raw(["pr", "create", "--title", "A patch", "--body", "x" * 1501])
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "1,501 characters" in proc.stderr
    assert "limit is 1,500" in proc.stderr
    assert "Why:" in proc.stderr
    assert "What, Files, Proof" in proc.stderr
    assert "belong in the thread" in proc.stderr
    assert "Fix:" in proc.stderr
    assert "Override:" in proc.stderr and "--pr-body-override" in proc.stderr


@pytest.mark.parametrize("args, body_arg", [
    (["pr", "create", "--title", "A patch", "--body"], None),
    (["pr", "edit", "7", "--body"], None),
    (["api", "repos/org/repo/pulls", "-X", "POST", "--raw-field", "body="], "prefix"),
])
def test_the_pr_body_override_is_stripped_and_allows_the_long_body(recording_gh, args, body_arg):
    gh, _ = recording_gh
    long_body = "z" * 1501
    if body_arg is None:
        call = [*args, long_body, "--pr-body-override"]
    else:
        call = [*args[:-1], args[-1] + long_body, "--pr-body-override"]
    proc = gh.raw(call)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert long_body in got["body"]
    assert "--pr-body-override" not in got["args"]


def test_a_pr_body_of_1500_characters_passes(recording_gh):
    gh, cite_person = recording_gh
    cite_person()
    proc = gh.raw(["pr", "create", "--title", "A patch", "--body", "x" * 1500])
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["body"] == f"{'x' * 1500}\n\n{_ORIGIN}\n\n<!-- brnrd:aaaa -->"


def test_a_long_issue_comment_is_not_limited(recording_gh):
    gh, cite_person = recording_gh
    cite_person()
    got = gh(["issue", "comment", "7", "--body", "y" * 5000])
    assert got["body"] == f"{'y' * 5000}\n\n{_ORIGIN}\n\n<!-- brnrd:aaaa -->"


@pytest.mark.parametrize("args", [
    ["pr", "edit", "7", "--body"],
    ["api", "repos/org/repo/pulls", "-X", "POST", "-f", "body="],
    ["api", "repos/org/repo/pulls/7", "-X", "PATCH", "--raw-field", "body="],
])
def test_every_pr_body_write_path_refuses_over_the_limit(recording_gh, args):
    gh, _ = recording_gh
    long_body = "z" * 1501
    call = [*args[:-1], args[-1] + long_body] if args[-1].endswith("=") else [*args, long_body]
    proc = gh.raw(call)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "1,501 characters" in proc.stderr


def test_a_long_pr_comment_via_the_api_is_not_limited(recording_gh):
    gh, _ = recording_gh
    got = gh(["api", "repos/org/repo/pulls/7/comments", "-X", "POST", "-f", "body=" + "w" * 5000])
    assert "w" * 5000 in got["body"]


def _lib_page(home, name, source, merge_method=None):
    self_dir = home.root / "self"
    (self_dir / "library").mkdir(parents=True, exist_ok=True)
    if not (self_dir / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main", str(self_dir)], check=True,
                       capture_output=True)
    keys = ["---", "kind: known", f"source: {source}", "whose: Ada", "for: test repo"]
    if merge_method:
        keys.append(f"merge_method: {merge_method}")
    keys += ["---", f"# {name}", ""]
    (self_dir / "library" / f"{name}.md").write_text("\n".join(keys))
    subprocess.run(["git", "-C", str(self_dir), "add", f"library/{name}.md"], check=True)
    subprocess.run(["git", "-C", str(self_dir), "-c", "user.name=t", "-c", "user.email=t@t",
                    "commit", "-q", "-m", f"library: {name}"], check=True)


@pytest.mark.parametrize("args, given", [
    (["pr", "merge", "12", "--repo", "hugimuni-labs/brnrd"], None),
    (["pr", "merge", "12", "--squash", "--repo", "hugimuni-labs/brnrd"], "--squash"),
    (["pr", "merge", "12", "-s", "--repo=hugimuni-labs/brnrd"], "--squash"),
    (["pr", "merge", "12", "--rebase", "-R", "hugimuni-labs/brnrd"], "--rebase"),
])
def test_pr_merge_refuses_a_method_the_library_page_disallows(tmp_path, recording_gh, args, given):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    proc = gh.raw(args)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "gh: refused:" in proc.stderr
    assert "--merge" in proc.stderr
    assert "library/brnrd.md" in proc.stderr
    if given:
        assert given in proc.stderr


@pytest.mark.parametrize("args", [
    ["pr", "merge", "12", "--merge", "--repo", "hugimuni-labs/brnrd"],
    ["pr", "merge", "12", "-m", "--repo=hugimuni-labs/brnrd"],
])
def test_pr_merge_with_the_pages_method_passes(tmp_path, recording_gh, args):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    assert gh(args)["args"] == args


def test_pr_merge_on_a_repo_with_no_method_set_is_left_alone(tmp_path, recording_gh):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "other", "https://github.com/acme/other")
    args = ["pr", "merge", "4", "--squash", "--repo", "acme/other"]
    assert gh(args)["args"] == args


def test_pr_merge_reads_the_method_from_the_checkouts_origin(tmp_path, recording_gh):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "init", "-q", str(checkout)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(checkout), "remote", "add", "origin",
                    "https://github.com/hugimuni-labs/brnrd.git"], check=True)
    proc = gh.raw(["pr", "merge", "12", "--squash"], cwd=checkout)
    assert proc.returncode != 0 and "--merge" in proc.stderr
    assert gh(["pr", "merge", "12", "--merge"], cwd=checkout)["args"] == ["pr", "merge", "12", "--merge"]


@pytest.mark.parametrize("args, wants", [
    (["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge",
      "-f", "merge_method=squash"], "merge_method=merge"),
    (["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge"], "-f merge_method=merge"),
    (["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge-async",
      "--raw-field", "merge_method=rebase"], "merge_method=merge"),
    (["api", "repos/hugimuni-labs/brnrd/pulls/12/merge", "-X", "PUT"], "-f merge_method=merge"),
])
def test_api_merge_refuses_another_or_missing_method(tmp_path, recording_gh, args, wants):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    proc = gh.raw(args)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "gh: refused:" in proc.stderr and "merge_method=merge" in proc.stderr
    assert wants in proc.stderr


@pytest.mark.parametrize("args", [
    ["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge", "-f", "merge_method=merge"],
    ["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge-async",
     "-f", "merge_method=merge", "-f", "merge_action=direct_merge"],
    ["api", "repos/hugimuni-labs/brnrd/pulls/12/merge", "-X", "PUT",
     "--raw-field", "merge_method=merge"],
])
def test_api_merge_with_the_pages_method_passes(tmp_path, recording_gh, args):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    assert gh(args)["args"] == args


def test_api_merge_input_json_checks_merge_method(tmp_path, recording_gh):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    call = ["api", "-X", "PUT", "repos/hugimuni-labs/brnrd/pulls/12/merge", "--input", "-"]
    for payload in ('{"merge_method": "squash"}', "{}"):
        proc = gh.raw(call, stdin=payload)
        assert proc.returncode != 0 and "merge_method=merge" in proc.stderr
    good = gh.raw(call, stdin='{"merge_method": "merge", "sha": "abc"}')
    assert good.returncode == 0, good.stderr
    assert json.loads(good.stdout)["args"] == call


def test_api_merge_resolves_braces_from_the_checkout_and_leaves_unset_repos(tmp_path, recording_gh):
    gh, _ = recording_gh
    _lib_page(Home(tmp_path / "home"), "brnrd", "https://github.com/hugimuni-labs/brnrd", "merge")
    _lib_page(Home(tmp_path / "home"), "other", "https://github.com/acme/other")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "init", "-q", str(checkout)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(checkout), "remote", "add", "origin",
                    "https://github.com/hugimuni-labs/brnrd.git"], check=True)
    args = ["api", "-X", "PUT", "repos/{owner}/{repo}/pulls/12/merge", "-f", "merge_method=squash"]
    proc = gh.raw(args, cwd=checkout)
    assert proc.returncode != 0 and "--merge" not in proc.stderr and "merge_method=merge" in proc.stderr
    free = ["api", "-X", "PUT", "repos/acme/other/pulls/1/merge", "-f", "merge_method=squash"]
    assert gh(free)["args"] == free
