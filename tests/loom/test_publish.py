"""``publish`` is the one way a project checkout's commits leave. Local bare repos only."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _env
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.publish import PublishError, fetch_from, publish, push_command
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import git

from _step import write_thread
from test_project_repos import (
    LABEL, _credential_home, _home, _kill, _note, _room, _seat, _source, _started, _tick,
)


def _open(tmp_path: Path, *, config: str = "") -> tuple[Path, Path, Path, Path]:
    """A started body with a ``widget`` checkout: ``(root, room, checkout, bare)``."""
    root = _home(tmp_path)
    if config:
        path = root / "loom" / "config.toml"
        path.write_text(path.read_text() + config)
    bare, _work = _source(tmp_path)
    _seat(root, "work", [str(bare)])
    home = Home(root)
    _tick(home, {}, Router(home))
    assert _started(root)
    room = _room(root)
    return root, room, room / "widget", bare


def _tip(repo: Path, ref: str) -> str | None:
    proc = git(repo, "rev-parse", "--verify", "--quiet", ref, check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _published(root: Path) -> list:
    return [fact for fact in read_facts(Home(root)) if fact.kind == "branch.published"]


def _verb(room: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The verb as a body runs it: the body's environment, no ``--room``."""
    return subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "publish", *args],
        env=_env(room), cwd=room / "self", capture_output=True, text=True, timeout=120,
    )


def test_the_verb_pushes_the_thread_branch_and_records_it(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        commit = _tip(checkout, "HEAD")
        proc = _verb(room, "widget")
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout == f"loom/work {commit}\n"
        assert _tip(bare, "refs/heads/loom/work") == commit
        assert _tip(bare, "refs/heads/main") != commit
        assert _tip(checkout, "refs/remotes/origin/loom/work") == commit
        facts = _published(root)
        assert len(facts) == 1
        data = facts[0].data
        assert (data["thread"], data["repo"], data["branch"], data["commit"]) == (
            "work", "widget", "loom/work", commit)
        assert facts[0].by == f"strand:{room.name}"
        # The same tip again is the same fact.
        assert _verb(room, "widget").returncode == 0
        assert len(_published(root)) == 1
    finally:
        _kill(read_facts(Home(root)))


def test_publish_is_refused_when_this_machine_lost_the_inbox_lease(tmp_path, monkeypatch):
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        monkeypatch.setattr("brr.loom.runtime.loom._fenced", lambda *a, **k: True)
        with pytest.raises(PublishError, match="lost the inbox lease"):
            publish(room, "widget")
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def test_a_tainted_strand_is_refused_and_told_what_to_send(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        strand = room.name
        append(Home(root), Fact(
            kind="label.tainted", by=f"strand:{strand}", id="taint-1",
            data={"strand": strand, "tool": "WebFetch"},
        ))
        proc = _verb(room, "widget")
        assert proc.returncode == 1
        assert "read untrusted text" in proc.stderr
        assert "--clean --kind done --ref widget" in proc.stderr
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def test_a_pending_web_receipt_refuses_before_the_loom_has_read_it(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        out = room / "port" / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "taint-abc.json").write_text('{"tool": "WebFetch"}')
        with pytest.raises(PublishError, match="untrusted"):
            publish(room, "widget")
        assert _tip(bare, "refs/heads/loom/work") is None
    finally:
        _kill(read_facts(Home(root)))


def test_another_author_on_the_branch_is_refused_by_commit(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "mine.txt", "mine\n")
        env = _env(room)
        env["GIT_AUTHOR_EMAIL"] = "mallory@example.com"
        (checkout / "theirs.txt").write_text("theirs\n")
        git(checkout, "add", "theirs.txt", env=env)
        git(checkout, "commit", "-m", "theirs", env=env)
        short = git(checkout, "rev-parse", "--short", "HEAD").stdout.strip()
        with pytest.raises(PublishError) as caught:
            publish(room, "widget")
        text = str(caught.value)
        assert f"{short} mallory@example.com" in text
        assert "ada@example.com" in text
        assert text.count("@example.com") == 2, text
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def test_a_commit_that_breaks_a_path_guard_is_refused_and_records_nothing(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        guards = root / "self" / "core" / "guards"
        guards.mkdir(parents=True)
        (guards / "secrets.toml").write_text(
            'says = "Leave secrets/ alone."\nset-by = "letter:4726"\n'
            '[[paths]]\nrepo = "widget"\nuntouched = ["secrets/"]\n')
        git(root / "self", "add", "core/guards")
        git(root / "self", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "guard")
        (checkout / "secrets").mkdir()
        _note(checkout, room, "secrets/key.txt", "k\n")
        with pytest.raises(PublishError, match="guard secrets \\(letter:4726\\)"):
            publish(room, "widget")
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def test_the_push_goes_to_the_seat_source_not_the_checkout_remote(tmp_path: Path) -> None:
    """A body that rewrites its checkout's origin does not redirect the push."""
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        commit = _tip(checkout, "HEAD")
        elsewhere = tmp_path / "elsewhere.git"
        git(None, "init", "--bare", str(elsewhere))
        git(checkout, "remote", "set-url", "origin", str(elsewhere))
        git(checkout, "remote", "set-url", "--push", "origin", str(elsewhere))
        publish(room, "widget")
        assert _tip(bare, "refs/heads/loom/work") == commit
        assert _tip(elsewhere, "refs/heads/loom/work") is None
    finally:
        _kill(read_facts(Home(root)))


def test_a_repo_the_seat_does_not_declare_is_refused_unless_the_library_has_it(tmp_path: Path) -> None:
    from test_library import _add

    root, room, _checkout, _bare = _open(tmp_path)
    try:
        sneak = room / "sneak"
        git(None, "clone", "-q", "-b", "main", str(_source(tmp_path / "other", "sneak")[0]), str(sneak))
        git(sneak, "checkout", "-q", "-b", "loom/work")
        git(sneak, "remote", "set-url", "origin", str(tmp_path / "elsewhere.git"))
        _note(sneak, room, "a.txt", "a\n")
        with pytest.raises(PublishError, match="declares no repo named sneak.*lib add sneak"):
            publish(room, "sneak")
        with pytest.raises(PublishError, match="not a project repo"):
            publish(room, "self")
        # A folder page is no grant to push: only a page with a source is.
        folder = tmp_path / "sneak-folder"
        folder.mkdir()
        assert _add(root, "sneak", str(folder), "--kind", "known", "--whose", "Ada", "--for", "a folder") == 0
        with pytest.raises(PublishError, match="lib add sneak"):
            publish(room, "sneak")
        git(root / "self", "rm", "-q", "library/sneak.md")
        git(root / "self", "commit", "-q", "-m", "drop" + LABEL)
        # The library grants it: the push goes to the page's source, not the checkout's origin.
        bare = tmp_path / "other" / "sources" / "sneak.git"
        assert _add(root, "sneak", f"file://{bare}", "--kind", "known", "--whose", "Ada", "--for", "her sneak") == 0
        published = publish(room, "sneak")
        assert _tip(bare, "refs/heads/loom/work") == _tip(sneak, "HEAD") == published.commit
        assert not (tmp_path / "elsewhere.git").exists()
    finally:
        _kill(read_facts(Home(root)))


def test_a_refused_push_keeps_gits_words_and_records_nothing(tmp_path: Path) -> None:
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        hook = bare / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'branch protection says no' >&2\nexit 1\n")
        hook.chmod(0o755)
        with pytest.raises(PublishError, match="branch protection says no"):
            publish(room, "widget")
        assert _published(root) == []
        assert _tip(checkout, "refs/remotes/origin/loom/work") is None
    finally:
        _kill(read_facts(Home(root)))


def test_the_token_answers_only_its_host_and_never_enters_argv(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("ghs_secret\n")
    args, env, lane, _note_ = push_command(
        "https://example.com/acme/widget.git", "loom/work", f"file: {token}")
    assert lane == "token"
    assert "ghs_secret" not in " ".join(args)
    assert env["BRNRD_FORGE_TOKEN"] == "ghs_secret"
    assert all("ghs_secret" not in value for key, value in env.items()
               if key != "BRNRD_FORGE_TOKEN")
    config = args[:args.index("push")]
    # A machine gitconfig with its own helper and an ssh rewrite: neither is read.
    machine = _credential_home(tmp_path)
    with (machine / ".gitconfig").open("a") as handle:
        handle.write('[url "git@example.com:"]\n\tinsteadOf = https://example.com/\n')
    env["HOME"] = str(machine)

    def fill(host: str) -> str:
        ask = f"protocol=https\nhost={host}\npath=acme/widget.git\n\n"
        return subprocess.run(
            ["git", *config, "credential", "fill"], cwd=tmp_path, env=env, input=ask,
            capture_output=True, text=True, timeout=30,
        ).stdout

    assert "password=ghs_secret" in fill("example.com")
    assert "username=x-access-token" in fill("example.com")
    assert "password=" not in fill("evil.example.net")
    rewritten = subprocess.run(
        ["git", *config, "ls-remote", "--get-url", "https://example.com/acme/widget.git"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    ).stdout.strip()
    assert rewritten == "https://example.com/acme/widget.git"


@pytest.mark.parametrize("source", [
    "git@github.com:acme/widget.git", "ssh://git@github.com/acme/widget.git",
    "http://example.com/acme/widget.git",
])
def test_a_token_is_not_traded_for_the_machines_keys(tmp_path: Path, source: str) -> None:
    token = tmp_path / "token"
    token.write_text("ghs_secret\n")
    with pytest.raises(PublishError, match="only sent over https"):
        push_command(source, "loom/work", f"file: {token}")


def test_no_token_pushes_as_the_machine_and_says_so(tmp_path: Path) -> None:
    args, _env_, lane, note = push_command(
        "https://example.com/acme/widget.git", "loom/work", None)
    assert lane == "machine"
    assert "no forge_token" in note and "this machine's own git setup" in note
    assert args[-3:] == ["--", "https://example.com/acme/widget.git",
                         "refs/heads/loom/work:refs/heads/loom/work"]


def _pair(tmp_path: Path, *, opener: str = "top") -> tuple[Path, Path, Path, Path]:
    """``top`` and the ``work`` thread it opened, both started on one ``widget``
    source: ``(root, top's room, work's room, bare)``."""
    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime.selfrepo import _commit

    root = _home(tmp_path)
    bare, _work = _source(tmp_path)
    _seat(root, "top", [str(bare)])
    write_thread(root, "work", "---\nid: work\nstatus: open\ntense: plan\n"
                 f"opened-by: thread:{opener}\n---\n# Work\n", "quit-now", wait="0")
    (root / "self" / "threads" / "work" / "seat").write_text(f"repo: {bare}\n")
    git(root / "self", "add", "threads")
    _commit(root / "self", f"Seat work.{LABEL}")
    inject_letter(root, to="thread:work", body="open work")
    home = Home(root)
    router = Router(home)
    for _ in range(5):
        _tick(home, {}, router)
        if len(_started(root)) == 2:
            break
    rooms = {thread: root / "rooms" / strand
             for strand, thread in sender_threads(read_facts(home)).items()}
    assert set(rooms) == {"top", "work"}, rooms
    return root, rooms["top"], rooms["work"], bare


def _taint(root: Path, room: Path) -> None:
    append(Home(root), Fact(
        kind="label.tainted", by=f"strand:{room.name}", id=f"taint-{room.name}",
        data={"strand": room.name, "tool": "WebFetch"},
    ))


def test_the_opener_publishes_a_tainted_workers_commit(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        commit = _tip(work / "widget", "HEAD")
        _taint(root, work)
        refused = _verb(work, "widget")
        assert refused.returncode == 1
        assert "send --to thread:top --clean --kind done --ref widget" in refused.stderr
        assert "publish widget --from work" in refused.stderr

        fetched = _verb(top, "widget", "--from", "work")
        assert fetched.returncode == 0, fetched.stderr
        assert fetched.stdout.startswith(f"loom/work {commit} fetched, not pushed: 1 commit(s)")
        assert f"publish widget --from work --commit {commit}" in fetched.stdout
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
        # The opener's own branch is where it was.
        assert _tip(top / "widget", "refs/heads/loom/top") != commit

        pushed = _verb(top, "widget", "--from", "work", "--commit", commit)
        assert pushed.returncode == 0, pushed.stderr
        assert pushed.stdout == f"loom/work {commit}\n"
        assert _tip(bare, "refs/heads/loom/work") == commit
        assert _tip(bare, "refs/heads/loom/top") is None
        (fact,) = _published(root)
        assert (fact.data["thread"], fact.data["repo"], fact.data["branch"],
                fact.data["commit"], fact.data["strand"]) == (
            "work", "widget", "loom/work", commit, top.name)
        assert fact.by == f"strand:{top.name}"
    finally:
        _kill(read_facts(Home(root)))


def test_a_commit_the_worker_adds_after_the_fetch_is_not_pushed(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        read = fetch_from(top, "widget", "work").commit
        _note(work / "widget", work, "late.txt", "unread\n")
        late = _tip(work / "widget", "HEAD")
        with pytest.raises(PublishError, match="not " + late):
            publish(top, "widget", worker="work", commit=late)
        assert _tip(bare, "refs/heads/loom/work") is None
        assert publish(top, "widget", worker="work", commit=read).commit == read
        assert _tip(bare, "refs/heads/loom/work") == read
    finally:
        _kill(read_facts(Home(root)))


def test_a_workers_branch_is_not_pushed_unread(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        commit = _tip(work / "widget", "HEAD")
        with pytest.raises(PublishError, match="fetch loom/work and read it"):
            publish(top, "widget", worker="work", commit=commit)
        assert _tip(bare, "refs/heads/loom/work") is None
    finally:
        _kill(read_facts(Home(root)))


def test_a_tainted_opener_cannot_publish_for_its_worker(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        read = fetch_from(top, "widget", "work").commit
        _taint(root, top)
        with pytest.raises(PublishError, match="untrusted"):
            fetch_from(top, "widget", "work")
        with pytest.raises(PublishError, match="untrusted"):
            publish(top, "widget", worker="work", commit=read)
        assert _tip(bare, "refs/heads/loom/work") is None
    finally:
        _kill(read_facts(Home(root)))


def test_only_the_thread_that_opened_a_worker_publishes_for_it(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path, opener="elsewhere")
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        with pytest.raises(PublishError, match="top did not open work"):
            fetch_from(top, "widget", "work")
        # And never the other way: a worker does not publish its opener's branch.
        with pytest.raises(PublishError, match="work did not open top"):
            fetch_from(work, "widget", "top")
    finally:
        _kill(read_facts(Home(root)))


def test_a_workers_commit_under_another_author_is_refused_at_the_opener(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        env = _env(work)
        env["GIT_AUTHOR_EMAIL"] = "mallory@example.com"
        (work / "widget" / "theirs.txt").write_text("theirs\n")
        git(work / "widget", "add", "theirs.txt", env=env)
        git(work / "widget", "commit", "-m", "theirs", env=env)
        read = fetch_from(top, "widget", "work").commit
        with pytest.raises(PublishError, match="mallory@example.com"):
            publish(top, "widget", worker="work", commit=read)
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def _done(room: Path, ref: str, kind: str = "done", cwd: Path | None = None):
    """The send verb as a body runs it."""
    return subprocess.run(
        [sys.executable, "-m", "brr.loom.runtime", "send", "--room", str(cwd or room),
         "--to", "thread:top", "--clean", "--kind", kind, "--ref", ref],
        env=_env(room), cwd=room / "self", capture_output=True, text=True, timeout=120,
    )


def test_a_clean_done_names_published_work(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        # Nothing committed: there is nothing to publish, and done is true.
        assert _done(work, "widget").returncode == 0
        _note(work / "widget", work, "fix.txt", "fixed\n")
        refused = _done(work, "widget")
        assert refused.returncode != 0
        assert "widget has 1 commit(s) on loom/work that are not published" in refused.stderr
        assert "publish widget" in refused.stderr
        assert _done(work, "widget/fix.txt", cwd=work / "self").returncode != 0
        # Another kind makes no claim about the source.
        assert _done(work, "widget", kind="found").returncode == 0
        publish(work, "widget")
        assert _done(work, "widget").returncode == 0
    finally:
        _kill(read_facts(Home(root)))


def test_a_tainted_done_is_the_handoff(tmp_path: Path) -> None:
    root, top, work, bare = _pair(tmp_path)
    try:
        _note(work / "widget", work, "fix.txt", "fixed\n")
        _taint(root, work)
        sent = _done(work, "widget")
        assert sent.returncode == 0, sent.stderr
    finally:
        _kill(read_facts(Home(root)))


def test_a_dead_workers_bounce_names_its_commits_and_the_opener_lands_them(tmp_path: Path) -> None:
    import json

    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime.selfrepo import _commit
    from _step import Loom, wait_until
    from test_lifecycle import bodies

    root = _home(tmp_path)
    bare, _work = _source(tmp_path)
    for thread, head in (("top", ""), ("work", "opened-by: thread:top\n")):
        write_thread(root, thread, f"---\nid: {thread}\nstatus: open\ntense: plan\n{head}"
                     f"---\n# {thread}\n", thread, wait="0")
        (root / "self" / "threads" / thread / "seat").write_text(f"repo: {bare}\n")
    git(root / "self", "add", "threads")
    _commit(root / "self", f"Seats.{LABEL}")
    landed = root / "landed.json"
    bodies(root, f'''import json, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
room = Path(sys.argv[1])
ctx = Ctx(room)
own = ctx.thread
def verb(*args):
    return subprocess.run([sys.executable, "-m", "brr.loom.runtime", "publish", *args,
                           "--room", str(room)], capture_output=True, text=True, env=ctx.env)
if own == "work":
    for name in ("one", "two"):
        (room / "widget" / name).write_text(name)
        subprocess.run(["git", "add", name], cwd=room / "widget", check=True, env=ctx.env)
        subprocess.run(["git", "commit", "-qm", name], cwd=room / "widget", check=True, env=ctx.env)
    sys.exit(7)
for letter in ctx.owed():
    ctx.send("thread:top", note="opener", re=letter.id)
ctx.send("thread:work", "two commits please", cite=letter.id)
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    for letter in ctx.jack("post").letters:
        if "body exited 7" not in letter.body:
            continue
        fetched = verb("widget", "--from", "work")
        commit = fetched.stdout.split()[1] if fetched.returncode == 0 else ""
        pushed = verb("widget", "--from", "work", "--commit", commit)
        ctx.handoff({str(landed)!r}, json.dumps({{
            "bounce": letter.body, "fetched": fetched.stdout + fetched.stderr,
            "pushed": pushed.stdout + pushed.stderr, "code": pushed.returncode}}))
        ctx.send("thread:top", note="landed", re=letter.id)
        sys.exit(0)
    time.sleep(0.03)
raise SystemExit("no bounce")
''')
    inject_letter(root, to="thread:top", body="begin")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(landed.exists, 30, loom.dump)
        got = json.loads(landed.read_text())
        (line,) = [text for text in got["bounce"].splitlines() if text.startswith("repo widget:")]
        assert "2 commit(s) on loom/work not published" in line
        assert "publish widget --from work" in line
        dead = line.split(", in ", 1)[1].split(";", 1)[0]
        tip = _tip(Path(dead), "refs/heads/loom/work")
        assert f"tip {tip[:12]}" in line
        assert got["code"] == 0, got
        assert "2 commit(s) the source does not have" in got["fetched"]
        assert _tip(bare, "refs/heads/loom/work") == tip
        ended = [f for f in loom.facts() if f.kind == "attempt.ended" and f.data["cause"] == "failed"]
        assert ended[0].data["evidence"]["unpublished"] == [line]
    finally:
        loom.halt()
        _kill(read_facts(Home(root)))


def test_command_token_is_resolved_once_for_each_push(tmp_path):
    token = tmp_path / "token"
    token.write_text("first-token\n")
    calls = tmp_path / "calls"
    spec = f"command: echo call >> '{calls}'; cat '{token}'"
    for value in ("first-token", "next-token"):
        token.write_text(value + "\n")
        args, env, lane, note = push_command("https://example.com/widget.git", "loom/work", spec)
        assert env["BRNRD_FORGE_TOKEN"] == value
        assert value not in " ".join(args) + note
        config = args[:args.index("push")]
        for _ in range(2):
            proc = subprocess.run(["git", *config, "credential", "fill"], cwd=tmp_path, env=env,
                                  input="protocol=https\nhost=example.com\n\n",
                                  capture_output=True, text=True, timeout=30)
            assert proc.returncode == 0
            assert f"password={value}\n" in proc.stdout
    assert calls.read_text().splitlines() == ["call", "call"]


def test_resolver_failure_becomes_publish_error_without_secret_value(tmp_path):
    token = tmp_path / "token"
    token.write_text("do-not-log-this-token\n")
    source = f"command: cat '{token}' >&2; exit 7"
    with pytest.raises(PublishError) as err:
        push_command("https://example.com/widget.git", "loom/work", source)
    assert source in str(err.value)
    assert "exited 7" in str(err.value)
    assert "do-not-log-this-token" not in str(err.value)


@pytest.mark.parametrize("remote", ["moved", "unreachable", "lagging"])
def test_pinned_publish_rechecks_remote_before_any_push(tmp_path, monkeypatch, remote):
    from brr.loom.runtime import publish as module
    from brr.loom.runtime.gitlease import Unreachable
    root, room, checkout, bare = _open(tmp_path)
    try:
        _note(checkout, room, "fix.txt", "fixed\n")
        monkeypatch.setattr("brr.loom.runtime.loom._fenced", lambda *a: True)
        from dataclasses import replace
        home = Home(root)
        facts = read_facts(home)
        lease = next(f for f in reversed(facts) if f.kind == "lease" and f.data.get("strand") == room.name)
        pinned = replace(lease, data=dict(lease.data, pin=home.install_id(), install=home.install_id()))
        facts = [pinned if f.id == lease.id else f for f in facts]
        pin = Fact(id="test-pin", kind="machines.pin", by="person:test",
                   data={"thread": "work", "install": home.install_id()})
        facts.append(pin)
        caller = module._caller(room, "widget")
        caller = replace(caller, facts=facts)
        monkeypatch.setattr(module, "_caller", lambda *a: caller)
        assert module._own_pinned_writer(caller)
        moved = [*facts, replace(pin, id="test-moved", data={"thread": "work", "install": "elsewhere"})]
        class Reader:
            def now(self, home):
                return moved
        monkeypatch.setattr("brr.loom.runtime.ledger.shared_reader", lambda *a: Reader())
        class Gate:
            def poll(self):
                if remote == "unreachable":
                    raise Unreachable("offline")
                return {"refs/ledger/peer": "abc"} if remote == "lagging" else {}
        original_wait = module._remote_caught_up
        monkeypatch.setattr(module, "_remote_caught_up", lambda gate, shuttle: original_wait(gate, shuttle, timeout=0))
        monkeypatch.setattr("brr.loom.runtime.shuttle.Shuttle.caught_up", lambda *a: False)
        monkeypatch.setattr("brr.loom.runtime.router.gate_for", lambda *a: Gate())
        monkeypatch.setattr("brr.loom.runtime.shuttle.Shuttle.__init__", lambda *a: None)
        monkeypatch.setattr("brr.loom.runtime.shuttle.Shuttle.sync", lambda *a, **k: pytest.fail("publish must not sync"))
        # The local ownership predicate was true before the fresh read. The
        # fetched ledger now carries no valid pin for this install.
        pushes = []
        monkeypatch.setattr(module, "push_command", lambda *a, **k: pushes.append(a))
        with pytest.raises(PublishError, match="cannot confirm this thread"):
            publish(room, "widget")
        assert pushes == []
        assert _tip(bare, "refs/heads/loom/work") is None
        assert _published(root) == []
    finally:
        _kill(read_facts(Home(root)))


def test_remote_catchup_wait_is_bounded_and_read_only():
    from brr.loom.runtime.publish import _remote_caught_up
    class Gate:
        def poll(self):
            return {"refs/ledger/peer": "abc"}
    class Shuttle:
        def caught_up(self, *args):
            return False
    ticks = [0.0]
    def sleep(seconds):
        ticks[0] += seconds
    assert not _remote_caught_up(Gate(), Shuttle(), clock=lambda: ticks[0], sleep=sleep, timeout=2)
    assert ticks == [2.0]


def test_real_follower_lease_permits_one_publish(tmp_path, monkeypatch):
    from brr.loom.runtime import publish as module
    root = _home(tmp_path)
    bare, _ = _source(tmp_path)
    _seat(root, "work", [str(bare)])
    home = Home(root)
    append(home, Fact(kind="machines.pin", by="person:test", data={"thread": "work", "install": home.install_id(), "from": "test"}))
    router = Router(home)
    router.gate = object()
    monkeypatch.setattr(router, "armed", lambda: False)
    running = {}
    try:
        router.route(read_facts(home), running, ("fake", "haiku"))
        room = _room(root)
        lease = next(f for f in reversed(read_facts(home)) if f.kind == "lease" and f.data.get("thread") == "work")
        assert lease.data["pin"] == lease.data["install"] == home.install_id()
        checkout = room / "widget"
        _note(checkout, room, "fix.txt", "fixed\n")
        monkeypatch.setattr("brr.loom.runtime.loom._fenced", lambda *a: True)
        class Gate:
            def poll(self):
                return {"refs/ledger/peer": "abc"}
        monkeypatch.setattr("brr.loom.runtime.router.gate_for", lambda *a: Gate())
        monkeypatch.setattr("brr.loom.runtime.shuttle.Shuttle.caught_up", lambda *a: True)
        monkeypatch.setattr("brr.loom.runtime.shuttle.Shuttle.sync", lambda *a, **k: pytest.fail("must not sync"))
        original = module.push_command
        pushes = []
        def push(*a, **k):
            pushes.append(a)
            return original(*a, **k)
        monkeypatch.setattr(module, "push_command", push)
        publish(room, "widget")
        assert len(pushes) == 1
        assert _tip(bare, "refs/heads/loom/work") == _tip(checkout, "HEAD")
        assert len(_published(root)) == 1
    finally:
        _kill(read_facts(home))
