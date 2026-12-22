"""Green main is offered once; the real runtime verb merges/checks before the idle load.
CI gates, unchecked tips, rollback and load receipts run against real git repositories."""

import json
import os
import subprocess
from pathlib import Path
import shutil
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, update
from brr.loom.runtime.home import Home
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import PortError, parse_boundary, render_boundary
from brr.loom.runtime.since import since_gone

from _step import Loom, wait_until, write_thread

STRAND = "s-ab12-aaaaaa"
#: The real one: ``world`` puts a fake forge in its place.
FORGE_FOR = update.forge_for


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class Forge:
    def __init__(self, verdict):
        self.verdict_of, self.asked, self.unchecked = verdict, [], set()

    def description(self, url, number):
        return {"number": number, "title": f"Change {number}", "body": f"Description {number}"}

    def ran(self, url, sha):
        return sha not in self.unchecked

    def gates(self, url, pull):
        return None

    def judge(self, url, sha, gates):
        self.asked.append(sha)
        return self.verdict_of, "Backend tests" if self.verdict_of == "red" else ""


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A home, an origin whose main is one merge ahead, and the checkout the loom runs from."""
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    # Existing manual-take cases exercise the per-install opt-out.
    with (root / "loom/config.toml").open("a") as stream:
        stream.write('\nupdate_take = "off"\n')
    origin, source, upstream = tmp_path / "origin.git", tmp_path / "source", tmp_path / "upstream"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(upstream))
    # A tiny candidate program, with the production config parser. The check
    # really imports this candidate in a fresh process, never the pytest tree.
    package = upstream / "src/brr/loom/runtime"
    package.mkdir(parents=True)
    for name in ("src/brr/__init__.py", "src/brr/loom/__init__.py",
                 "src/brr/loom/runtime/__init__.py", "src/brr/loom/runtime/loom.py",
                 "src/brr/loom/runtime/__main__.py"):
        (upstream / name).write_text("")
    shutil.copyfile(Path(update.__file__).with_name("config.py"), package / "config.py")
    (upstream / "loom.py").write_text("v1\n")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "-qm", "v1")
    _git(upstream, "push", "-q", "origin", "HEAD:main")
    _git(tmp_path, "clone", "-q", str(origin), str(source))
    _git(upstream, "switch", "-qc", "loom/feature")
    (upstream / "feature.py").write_text("new\n")
    _git(upstream, "add", "-A")
    _git(upstream, "commit", "-qm", "feature")
    _git(upstream, "switch", "-q", "main")
    _git(upstream, "merge", "-q", "--no-ff", "-m", "Merge pull request #7 from o/loom/feature",
         "loom/feature")
    _git(upstream, "push", "-q", "origin", "main")
    monkeypatch.setenv("BRNRD_LOOM_SOURCE", str(source))
    monkeypatch.setattr(update, "EVERY", 0)
    monkeypatch.setattr(update, "LOOK_EVERY", 0)
    execs = []
    monkeypatch.setattr(os, "execv", lambda *args: execs.append(args))

    class World:
        pass

    w = World()
    w.root, w.source, w.upstream, w.execs = root, source, upstream, execs
    w.old, w.tip = _git(source, "rev-parse", "HEAD"), _git(upstream, "rev-parse", "HEAD")
    w.forge = Forge("green")
    monkeypatch.setattr(update, "forge_for", lambda config: w.forge)
    return w


def test_single_branch_install_can_fetch_apply_and_pull(world, tmp_path):
    source = tmp_path / "single"
    _git(tmp_path, "clone", "--single-branch", "--branch", "main",
         str(world.upstream), str(source))
    assert _git(source, "config", "remote.origin.fetch") == "+refs/heads/main:refs/remotes/origin/main"
    assert _git(source, "rev-parse", "--is-shallow-repository") == "false"
    assert _git(source, "rev-list", "--count", "HEAD") == _git(world.upstream, "rev-list", "--count", "HEAD")
    (world.upstream / "next.py").write_text("next\n")
    _git(world.upstream, "add", "next.py")
    _git(world.upstream, "commit", "-qm", "next")
    dev = update.DevSource(source, world.forge)
    offer = dev.poll()
    assert isinstance(offer, update.Offer)
    assert dev.apply(offer)
    assert _git(source, "rev-parse", "HEAD") == _git(world.upstream, "rev-parse", "HEAD")
    (world.upstream / "next.py").write_text("later\n")
    _git(world.upstream, "commit", "-qam", "later")
    _git(source, "pull", "--ff-only", "origin", "main")
    assert _git(source, "rev-parse", "HEAD") == _git(world.upstream, "rev-parse", "HEAD")


def _degraded(root):
    return [f for f in read_facts(Home(root)) if f.kind == "loom.degraded" and f.data["step"] == "update"]


def _run(root, until, timeout=10):
    looming = Loom(root, tick=0.01)
    looming.start()
    try:
        wait_until(until, timeout, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors


def _offered(world):
    return update.latest(read_facts(Home(world.root)), Home(world.root), world.source, "update.offered")


def _offer(world):
    _run(world.root, lambda: _offered(world))


def _take(world, action="take", why=""):
    from brr.loom.runtime.__main__ import main
    return main(["update", action, "--home", str(world.root), *(["--why", why] if why else [])])


def _load(world):
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: _offered(world), 10, looming.dump)
        assert _git(world.source, "rev-parse", "HEAD") == _offered(world).data["old"]
        assert not world.execs
        assert _take(world) == 0
        wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors


def test_a_move_names_squashed_pull_requests_and_not_a_branch_s_own_commits(world):
    # A squash lands as one parent titled "<title> (#N)"; a branch's commit with
    # a "(#N)" of its own is not a landing on main.
    _git(world.upstream, "switch", "-qc", "loom/other")
    (world.upstream / "other.py").write_text("x\n")
    _git(world.upstream, "add", "-A")
    _git(world.upstream, "commit", "-qm", "cherry-picked fix (#9)")
    _git(world.upstream, "switch", "-q", "main")
    _git(world.upstream, "merge", "-q", "--no-ff", "-m", "Merge pull request #10 from o/loom/other",
         "loom/other")
    (world.upstream / "loom.py").write_text("v2\n")
    _git(world.upstream, "commit", "-qam", "loom: drop the alias (#8)")
    # A revert names the reverted pull request inside its quotes: only its own (#N) lands.
    (world.upstream / "loom.py").write_text("v1\n")
    _git(world.upstream, "commit", "-qam", 'Revert "loom: drop the alias (#8)" (#11)')
    (world.upstream / "loom.py").write_text("v2\n")
    _git(world.upstream, "commit", "-qam", 'Revert "Revert "loom: drop the alias (#8)" (#11)"')
    _git(world.upstream, "push", "-q", "origin", "main")
    world.tip = _git(world.upstream, "rev-parse", "HEAD")
    _load(world)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    _run(world.root, lambda: [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"])
    [moved] = [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"]
    assert moved.data["merges"] == ["#7", "#10", "#8", "#11"]
    assert update.moved_text(moved) == f"loom moved {world.old[:8]} → {world.tip[:8]}, loaded #7, #10, #8, #11, fast-forward over 0 own commits"


def test_a_green_tip_fast_forwards_re_execs_and_the_next_start_says_what_loaded(world):
    _load(world)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    assert not _degraded(world.root)
    # The re-exec'd loom is the next start: it names the move and the merge it loaded.
    _run(world.root, lambda: [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"])
    [moved] = [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"]
    assert (moved.data["from"], moved.data["to"], moved.data["merges"]) == (world.old, world.tip, ["#7"])
    assert moved.id == f"loom.moved:{moved.data['started']}"
    assert update.moved_text(moved) == f"loom moved {world.old[:8]} → {world.tip[:8]}, loaded #7, fast-forward over 0 own commits"


def test_a_loom_the_shim_started_re_execs_through_the_shim(world, monkeypatch):
    # Python resolves a linked ``current`` into sys.executable: re-exec'ing that would keep the old code.
    import sys
    from brr.loom.runtime import entry
    entry.write_shim()
    monkeypatch.setattr(sys, "orig_argv", ["/old/bin/python", "-m", "brr", "runtime", "loom", "--home", "/h"])
    _load(world)
    assert world.execs[0] == (str(entry.shim()), [str(entry.shim()), "runtime", "loom", "--home", "/h"])


def _receipt(world, n=1):
    """Commits the receipt workflow pushes on main after a release: no check ever runs on them."""
    for i in range(n):
        (world.upstream / "README.md").write_text(f"receipt {i}\n")
        _git(world.upstream, "add", "-A")
        _git(world.upstream, "commit", "-qm", f"receipt: {i} commits on main")
        world.forge.unchecked.add(_git(world.upstream, "rev-parse", "HEAD"))
    _git(world.upstream, "push", "-q", "origin", "main")


def test_an_unchecked_tip_moves_the_loom_to_the_green_merge_below_it(world):
    _receipt(world, 2)
    _load(world)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    assert world.forge.asked[-1] == world.tip


def test_only_unchecked_commits_ahead_offer_no_move(world):
    _git(world.source, "pull", "-q", "--ff-only", "origin", "main")
    _receipt(world)
    source = update.DevSource(world.source, world.forge)
    assert source.poll() is None
    assert world.forge.asked == []


def test_a_red_tip_waits_without_a_fact(world):
    world.forge.verdict_of = "red"
    _run(world.root, lambda: len(world.forge.asked) >= 3)
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs and not _degraded(world.root)


def _github(monkeypatch, world, tip_runs):
    """GitHub as the real ``GitHubChecks`` reads it: pull #7's head ran CI and a skipped
    docs deploy; main's tip ran ``tip_runs``."""
    import io
    pr_runs = [{"name": "Backend tests", "status": "completed", "conclusion": "success"},
               {"name": "deploy", "status": "completed", "conclusion": "skipped"}]
    bodies = {"pulls/7": {"head": {"sha": "pr7head"}, "title": "Change 7", "body": "Description 7"},
              "commits/pr7head/check-runs?per_page=100": {"check_runs": pr_runs},
              f"commits/{world.tip}/check-runs?per_page=100": {"check_runs": tip_runs}}

    def urlopen(req, timeout):
        path = req.full_url.removeprefix("https://api.github.com/repos/o/r/")
        return io.BytesIO(json.dumps(bodies[path]).encode())

    monkeypatch.setattr(update, "slug", lambda url: "o/r")  # origin is a local bare repo
    monkeypatch.setattr(update.urllib.request, "urlopen", urlopen)
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    monkeypatch.setattr(update, "forge_for", lambda config: checks)


def test_a_signed_out_gh_with_no_forge_token_reads_ci_anonymously(world, monkeypatch, tmp_path):
    """A stranger never ran ``gh auth login``: the loop reads the public repo's CI with no
    token, as ``update now`` does, and the step never raises (stranger-walk, snag 2)."""
    import io
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/sh\necho 'You are not logged into any GitHub hosts.' >&2\nexit 1\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
    runs = [{"name": "Backend tests", "status": "completed", "conclusion": "success"}]
    bodies = {"pulls/7": {"head": {"sha": "pr7head"}, "title": "Change 7", "body": "Description 7"},
              "commits/pr7head/check-runs?per_page=100": {"check_runs": runs},
              f"commits/{world.tip}/check-runs?per_page=100": {"check_runs": runs}}
    sent = []

    def urlopen(req, timeout):
        sent.append(req.get_header("Authorization"))
        return io.BytesIO(json.dumps(bodies[req.full_url.removeprefix("https://api.github.com/repos/o/r/")]).encode())

    monkeypatch.setattr(update, "slug", lambda url: "o/r")
    monkeypatch.setattr(update.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(update, "forge_for", FORGE_FOR)
    _run(world.root, lambda: _offered(world))
    assert sent and set(sent) == {None}


def test_a_tip_whose_only_failure_is_a_deploy_fast_forwards(world, monkeypatch):
    # 29f304c9 on 2026-11-01: the Scaleway registry push 500'd, every code check green, ~2 h held.
    _github(monkeypatch, world, [
        {"name": "Backend tests", "status": "completed", "conclusion": "success"},
        {"name": "Build and publish image", "status": "completed", "conclusion": "failure"},
        {"name": "Deploy the mirrored image", "status": "completed", "conclusion": "skipped"},
        {"name": "deploy", "status": "completed", "conclusion": "failure"}])
    _load(world)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip


def test_a_tip_red_on_a_gate_stays_and_says_so_once(world, monkeypatch):
    _github(monkeypatch, world, [
        {"name": "Backend tests", "status": "completed", "conclusion": "failure"},
        {"name": "Build and publish image", "status": "completed", "conclusion": "success"}])
    line = f"update: {world.tip[:8]} is red on Backend tests; staying on {world.old[:8]}"
    log = world.root / "loom/loom.log"
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: log.exists() and line in log.read_text(), 10, looming.dump)
        seen = update.SEEN["at"]
        wait_until(lambda: update.SEEN["at"] != seen, 10, looming.dump)  # a later poll, still red
    finally:
        looming.halt()
    assert not looming.errors
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs and not _degraded(world.root)
    assert log.read_text().count(line) == 1


def test_a_dirty_checkout_gets_an_offer_but_take_refuses_and_leaves_it_as_it_was(world, capsys):
    (world.source / "loom.py").write_text("my edit\n")
    _offer(world)
    assert _take(world) == 1
    error = capsys.readouterr().err
    assert "1 uncommitted change" in error and "loom.py" in error
    assert "commit tracked changes first" in error and "not touched" in error
    assert _offered(world).data["dirty"]
    assert not _degraded(world.root)
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert (world.source / "loom.py").read_text() == "my edit\n"
    assert not world.execs


def test_a_diverged_checkout_on_its_own_branch_merges_and_loads(world):
    _git(world.source, "switch", "-qc", "my-code")
    (world.source / "mine.py").write_text("local\n")
    _git(world.source, "add", "-A")
    _git(world.source, "commit", "-qm", "local only")
    mine = _git(world.source, "rev-parse", "HEAD")
    _load(world)
    result = _git(world.source, "rev-parse", "HEAD")
    assert _git(world.source, "rev-parse", "HEAD^1") == mine
    assert _git(world.source, "rev-parse", "HEAD^2") == world.tip
    assert (world.source / "mine.py").read_text() == "local\n"
    assert _git(world.source, "branch", "--show-current") == "my-code"
    assert not _degraded(world.root)
    _run(world.root, lambda: any(f.kind == "loom.moved" for f in read_facts(Home(world.root))))
    moved = [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"][-1]
    assert moved.data["to"] == result
    starts = [f for f in read_facts(Home(world.root)) if f.kind == "loom.started"]
    assert "origin#7" in starts[-1].data["loaded"]
    from brr.loom.runtime.receipts import record_start
    restart = record_start(Home(world.root), read_facts(Home(world.root)), root=world.source)
    assert "origin#7" in restart.data["loaded"]
    from brr.loom.runtime.receipts import held_merge
    assert held_merge({"kind": "pr", "ref": "7"}, restart.data, root=world.source) == world.tip
    assert held_merge({"kind": "pr", "ref": "9"}, restart.data, root=world.source) is None
    # Rolling back before the take removes both the loaded claim and its proof.
    _git(world.source, "reset", "--hard", mine)
    rollback = record_start(Home(world.root), read_facts(Home(world.root)), root=world.source)
    assert "origin#7" not in rollback.data["loaded"]
    assert held_merge({"kind": "pr", "ref": "7"}, rollback.data, root=world.source) is None
    assert (moved.data["mode"], moved.data["own"], moved.data["merges"]) == ("merge", 1, ["#7"])


def test_the_move_and_the_re_exec_wait_for_an_idle_tick(world, monkeypatch):
    busy = [True]
    monkeypatch.setattr(loom, "_idle", lambda home, young=None: not busy[0])
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: _offered(world), 10, looming.dump)
        assert _take(world) == 0
        wait_until(lambda: any("waiting for an idle tick" in line for line in
                              (world.root / "loom/loom.log").read_text().splitlines()), 10, looming.dump)
        assert _git(world.source, "rev-parse", "HEAD") == world.tip and not world.execs
        busy[0] = False
        wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        looming.halt()
    assert _git(world.source, "rev-parse", "HEAD") == world.tip


def test_an_open_tool_call_of_a_live_body_is_not_idle(tmp_path, monkeypatch):
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    home = Home(root)
    strand = f"s-{home.install_id()}-aaaaaa"
    room = home.room(strand)
    (room / "port").mkdir(parents=True)

    class Folded:
        holder = {"brnrd": (strand, 1)}

    monkeypatch.setattr(loom, "fold", lambda facts: Folded)
    monkeypatch.setattr(loom, "body_alive", lambda r: True)
    assert loom._idle(home)
    from brr.loom.runtime import tooltrace
    call = '{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "ls"}}'
    tooltrace.note(room, call, "pre")
    assert not loom._idle(home)
    tooltrace.note(room, call, "post")
    assert loom._idle(home)


def test_the_idle_look_folds_the_ledger_once_not_at_every_look(tmp_path, monkeypatch):
    """A checked move looks for an idle tick every few seconds; each look resumes one fold."""
    from brr.loom.runtime import project
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    home = Home(root)
    append(home, Fact(kind="loom.started", by=f"loom:{home.install_id()}", data={"install": home.install_id(), "pid": 1, "loaded": "0" * 40}))
    whole = []
    real = project._fold
    monkeypatch.setattr(project, "_fold", lambda facts: whole.append(1) or real(facts))
    assert loom._idle(home)
    assert loom._idle(home)
    append(home, Fact(kind="loom.started", by=f"loom:{home.install_id()}", data={"install": home.install_id(), "pid": 1, "loaded": "0" * 40}))
    assert loom._idle(home)
    assert whole == []
    assert len(loom.fold(loom.read_facts(home)).holder) == 0 and whole == [1]  # the copied list is what folds whole


def test_a_checked_move_reloads_at_the_ceiling_even_when_idle_always_refuses(world, monkeypatch):
    monkeypatch.setattr(update, "MAX_WAIT", 0.3)
    # The ceiling is a tick boundary, even when the next ordinary idle look is far away.
    monkeypatch.setattr(update, "LOOK_EVERY", 3600)
    asked = []
    def idle(home, young=None):
        asked.append(young)
        return False
    monkeypatch.setattr(loom, "_idle", idle)
    _load(world)
    assert all(young is None for young in asked)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    log = (world.root / "loom/loom.log").read_text()
    assert f"update: {world.tip[:8]} checked; waiting for an idle tick" in log
    assert "(0.3s wait ceiling reached)" in log


def test_an_open_call_older_than_the_limit_does_not_hold_the_move(tmp_path, monkeypatch):
    import time
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    home = Home(root)
    strand = f"s-{home.install_id()}-aaaaaa"
    room = home.room(strand)
    (room / "port").mkdir(parents=True)

    class Folded:
        holder = {"brnrd": (strand, 1)}

    monkeypatch.setattr(loom, "fold", lambda facts: Folded)
    monkeypatch.setattr(loom, "body_alive", lambda r: True)
    from brr.loom.runtime import tooltrace
    tooltrace.note(room, '{"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "gh pr checks --watch"}}', "pre")
    later = time.time() + 120
    monkeypatch.setattr(time, "time", lambda: later)
    assert not loom._idle(home)
    assert not loom._idle(home, 300)
    assert loom._idle(home, 60)


def test_a_run_with_a_conclusion_is_done_though_its_status_says_in_progress(monkeypatch):
    # 1a35ba71 on 2026-10-26: "Repo hygiene" stayed in_progress with conclusion success.
    import io
    runs = [{"status": "completed", "conclusion": "success"},
            {"status": "in_progress", "conclusion": "success"}]
    monkeypatch.setattr(update.urllib.request, "urlopen",
                        lambda req, timeout: io.BytesIO(json.dumps({"check_runs": runs}).encode()))
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    url = "https://github.com/o/r.git"
    assert checks.verdict(url, "abc") == "green"
    runs.append({"status": "in_progress", "conclusion": None})
    assert checks.verdict(url, "abc") == "pending"
    runs.append({"status": "in_progress", "conclusion": "failure"})
    assert checks.verdict(url, "abc") == "red"


def test_a_failure_older_than_a_live_run_is_a_rerun_and_reads_pending(monkeypatch):
    # #2506 on 2026-10-29: attempt 1's "Backend tests" failed at 01:42, the shard reran from 01:44.
    import io
    runs = [{"name": "Backend tests", "status": "completed", "conclusion": "failure",
             "started_at": "2026-10-29T01:42:00Z", "completed_at": "2026-10-29T01:42:03Z"},
            {"name": "Backend shard 3/3", "status": "in_progress", "conclusion": None,
             "started_at": "2026-10-29T01:44:05Z", "completed_at": None}]
    monkeypatch.setattr(update.urllib.request, "urlopen",
                        lambda req, timeout: io.BytesIO(json.dumps({"check_runs": runs}).encode()))
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    url = "https://github.com/o/r.git"
    assert checks.verdict(url, "abc") == "pending"
    runs[1]["started_at"] = "2026-10-29T01:40:00Z"  # still running from before the failure: fail fast
    assert checks.verdict(url, "abc") == "red"
    runs[1]["started_at"] = None  # queued, not started: newer than any failure
    assert checks.verdict(url, "abc") == "pending"


def _at(minutes):
    return (datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc)
            + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def test_a_seated_body_hears_the_move_once_and_a_new_body_reads_it_in_its_wake(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    home = Home(root)
    install = home.install_id()
    append(home, Fact(kind="body.started", by=f"loom:{install}", at=_at(0), data={
        "strand": STRAND, "gen": 1, "pid": 1, "shell": "fake", "core": "x", "readme": "", "lstart": ""}))
    append(home, Fact(kind="loom.moved", by=f"loom:{install}", at=_at(5), id="loom.moved:x", data={
        "install": install, "from": "a" * 40, "to": "b" * 40, "merges": ["#7"], "started": "x"}))
    line = update.moved_line(read_facts(home), STRAND, 1, install)
    assert line == "moved: loom moved aaaaaaaa → bbbbbbbb, loaded #7"
    # A body started after the move has no boundary line: its wake carries it.
    assert update.moved_line(read_facts(home), STRAND, 2, install) == ""
    room = tmp_path / "rooms" / STRAND
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    text = render_boundary(STRAND, 1, "brnrd", [], set(), {}, moved=line)
    parse_boundary(text)
    (room / "port/in/boundary.md").write_text(render_boundary(STRAND, 1, "brnrd", [], set(), {}))
    execute("start", room, "{}")
    (room / "port/in/boundary.md").write_text(text)
    assert line in json.loads(execute("post", room, "{}"))["hookSpecificOutput"]["additionalContext"]
    assert execute("post", room, "{}") == ""
    # The wake's since-section names it for a body whose predecessor's cut precedes it.
    rows = [Fact(kind="lease", by="loom", at=_at(-10), data={"thread": "brnrd", "strand": STRAND, "gen": 1}),
            Fact(kind="attempt.ended", by="loom", at=_at(-5), data={
                "thread": "brnrd", "strand": STRAND, "gen": 1, "cause": "settled", "code": 0}),
            *[f for f in read_facts(home) if f.kind == "loom.moved"],
            Fact(kind="lease", by="loom", at=_at(10), data={"thread": "brnrd", "strand": STRAND, "gen": 2})]
    gone = since_gone(rows, STRAND, 2, "brnrd", {}, install)
    assert "loom moved aaaaaaaa → bbbbbbbb, loaded #7 (loom.moved:x)" in gone


def test_no_test_loom_follows_the_checkout_under_test():
    from brr.loom.runtime.receipts import source_root
    assert not (source_root() / ".git").exists(), source_root()


POINTER = "; where its code lives and how a change reaches it: `brnrd runtime lib list`\n"


def test_a_wake_says_what_the_loom_runs_against_main_and_what_it_loaded(world, monkeypatch):
    from brr.loom.runtime.receipts import record_start
    monkeypatch.setattr(update, "SEEN", {})
    home = Home(world.root)
    record_start(home, read_facts(home), root=world.source)
    assert loom._loom_line(home, read_facts(home)) == (
        f"loom: runs {world.old[:8]}; main not fetched by this loom (update off, or not polled yet)" + POINTER)
    assert isinstance(update.DevSource(world.source, Forge("red")).poll(), update.Held)
    assert loom._loom_line(home, read_facts(home)) == (
        f"loom: runs {world.old[:8]}; main {world.tip[:8]} is 2 commits ahead, not loaded: #7" + POINTER)
    _git(world.source, "merge", "-q", "--ff-only", world.tip)
    record_start(home, read_facts(home), root=world.source)
    assert loom._loom_line(home, read_facts(home)) == (
        f"loom: runs {world.tip[:8]}; main {world.tip[:8]}, nothing behind; "
        f"last loom moved {world.old[:8]} → {world.tip[:8]}, loaded #7" + POINTER)


def test_a_jack_skips_a_boundary_line_kind_it_does_not_know(tmp_path):
    """A held jack keeps the code it imported; after a move the loom writes kinds that
    code never listed (moved: at a0552d77 raised and dropped the boundary)."""
    room = tmp_path / "rooms" / STRAND
    (room / "port" / "in").mkdir(parents=True)
    (room / "port" / "out").mkdir()
    (room / "port/in/boundary.md").write_text(render_boundary(STRAND, 1, "brnrd", [], set(), {}))
    execute("start", room, "{}")
    letter = "- s-ab12-bbbbbb/x1 · from s-ab12-bbbbbb · reply thread:other — the defect"
    text = (f"<!-- port {STRAND} gen 1 · owed s-ab12-bbbbbb/x1 -->\n"
            "status: strand · gen 1\nweather? a kind from a later loom\n"
            f"moved: loom moved aaaaaaaa → bbbbbbbb, loaded #7\nowed:\n{letter}\n")
    assert [view.id for view in parse_boundary(text).letters] == ["s-ab12-bbbbbb/x1"]
    (room / "port/in/boundary.md").write_text(text)
    shown = json.loads(execute("post", room, "{}"))["hookSpecificOutput"]["additionalContext"]
    assert "s-ab12-bbbbbb/x1" in shown
    assert not (room / "port" / "jack-errors.log").exists()
    # A "- " line is still a letter or corrupt.
    with pytest.raises(PortError):
        parse_boundary(text.replace(letter, "- not a letter"))


def _next_tip(world, name="another.py", text="next\n", message="Another change (#8)"):
    (world.upstream / name).write_text(text)
    _git(world.upstream, "add", "-A")
    _git(world.upstream, "commit", "-qm", message)
    _git(world.upstream, "push", "-q", "origin", "main")
    world.tip = _git(world.upstream, "rev-parse", "HEAD")


def _update_letters(world):
    return [f for f in read_facts(Home(world.root))
            if f.kind == "letter" and f.id.startswith("loom/update-")]


def test_an_untouched_checkout_gets_one_letter_and_never_moves_until_take(world):
    _run(world.root, lambda: len(world.forge.asked) >= 3 and _update_letters(world))
    [letter] = _update_letters(world)
    assert "#7 · Change 7\nDescription 7" in letter.data["body"]
    assert "0 own commits" in letter.data["body"]
    assert "checkout files are committed" in letter.data["body"]
    assert letter.data["to"] == f"thread:{Home(world.root).main_thread()}"
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs
    # Restarting the loom preserves the offer's identity.
    prior = len(world.forge.asked)
    _run(world.root, lambda: len(world.forge.asked) >= prior + 2)
    assert len(_update_letters(world)) == 1
    assert not world.execs


def test_a_conflict_aborts_without_changing_head_index_or_files_then_manual_merge_can_be_taken(world, capsys):
    _next_tip(world, "loom.py", "upstream\n")
    (world.source / "loom.py").write_text("my code\n")
    _git(world.source, "commit", "-qam", "my code")
    (world.source / "untracked.txt").write_bytes(b"keep\x00me")
    before = _git(world.source, "rev-parse", "HEAD")
    status = _git(world.source, "status", "--porcelain")
    _offer(world)
    assert _take(world) == 1
    assert "Conflicting files: loom.py" in capsys.readouterr().err
    assert _git(world.source, "rev-parse", "HEAD") == before
    assert _git(world.source, "status", "--porcelain") == status
    assert (world.source / "loom.py").read_text() == "my code\n"
    assert (world.source / "untracked.txt").read_bytes() == b"keep\x00me"
    assert not (world.source / ".git/MERGE_HEAD").exists()
    assert not world.execs
    # Keep the running loop on the pre-merge commit while reconciling by hand.
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: len([f for f in read_facts(Home(world.root)) if f.kind == "loom.started"]) >= 2,
                   10, looming.dump)
        result = subprocess.run(["git", "merge", "--no-edit", world.tip], cwd=world.source, capture_output=True)
        assert result.returncode != 0
        (world.source / "loom.py").write_text("both codes\n")
        _git(world.source, "add", "loom.py")
        _git(world.source, "commit", "-qm", "reconcile by hand")
        reconciled = _git(world.source, "rev-parse", "HEAD")
        assert _take(world) == 0
        wait_until(lambda: world.execs, 10, looming.dump)
        assert _git(world.source, "rev-parse", "HEAD") == reconciled
        assert update.open_offer(read_facts(Home(world.root)), Home(world.root), world.source) is None
    finally:
        looming.halt()
    assert not looming.errors


@pytest.mark.parametrize("failure", ["import", "config"])
@pytest.mark.parametrize("own", [False, True])
def test_a_failing_check_undoes_the_merge_and_keeps_the_offer(world, capsys, failure, own):
    path = "src/brr/loom/runtime/" + ("loom.py" if failure == "import" else "config.py")
    code = "raise RuntimeError('candidate failed import')\n" if failure == "import" else (
        (world.upstream / path).read_text() + "\ndef load_config(root):\n    raise ValueError('candidate failed config')\n")
    _next_tip(world, path, code)
    if own:
        (world.source / "mine.py").write_text("mine\n")
        _git(world.source, "add", "-A")
        _git(world.source, "commit", "-qm", "my addition")
    before = _git(world.source, "rev-parse", "HEAD")
    tree = _git(world.source, "rev-parse", "HEAD^{tree}")
    _offer(world)
    assert _take(world) == 1
    assert "merged tree check failed" in capsys.readouterr().err
    assert _git(world.source, "rev-parse", "HEAD") == before
    assert _git(world.source, "write-tree") == tree
    assert _git(world.source, "status", "--porcelain") == ""
    if own:
        assert (world.source / "mine.py").read_text() == "mine\n"
    assert update.open_offer(read_facts(Home(world.root)), Home(world.root), world.source)
    assert not world.execs


def test_hold_records_why_settles_the_letter_and_the_next_tip_offers_again(world):
    _offer(world)
    letter = _update_letters(world)[0]
    assert _take(world, "hold", "need to reconcile my scheduler") == 0
    facts = read_facts(Home(world.root))
    held = update.latest(facts, Home(world.root), world.source, "update.decided")
    assert held.data["why"] == "need to reconcile my scheduler"
    assert held.data["action"] == "hold"
    from brr.loom.runtime.project import fold
    assert letter.id in fold(facts).handled
    prior = len(world.forge.asked)
    _run(world.root, lambda: len(world.forge.asked) >= prior + 2)
    assert len(_update_letters(world)) == 1
    _next_tip(world)
    _run(world.root, lambda: _offered(world).data["new"] == world.tip)
    assert len(_update_letters(world)) == 2
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs


def test_a_held_update_can_be_taken_on_the_same_tip(world):
    _offer(world)
    home = Home(world.root)
    why = "finish the CPU measurement"
    update.decide(home, world.source, "hold", why)
    held = update.latest(read_facts(home), home, world.source, "update.decided")

    update.decide(home, world.source, "take")

    facts = read_facts(home)
    taken = update.latest(facts, home, world.source, "update.decided")
    assert taken.data["action"] == "take"
    assert taken.data["tip"] == world.tip
    assert taken.data["offer"] == held.data["offer"]
    assert any(f.id == held.id and f.data["why"] == why for f in facts)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip


def test_show_displays_a_held_offer_and_its_reason(world, capsys):
    from brr.loom.runtime.__main__ import main

    _offer(world)
    why = "finish the CPU measurement"
    update.decide(Home(world.root), world.source, "hold", why)

    capsys.readouterr()
    assert main(["update", "--home", str(world.root)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["new"] == world.tip
    assert shown["held"]["why"] == why


def test_a_new_tip_updates_the_open_offer_without_a_second_letter_and_take_uses_it(world, capsys):
    _offer(world)
    letter = _update_letters(world)[0]
    _next_tip(world)
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: _offered(world).data["new"] == world.tip, 10, looming.dump)
        assert len(_update_letters(world)) == 1
        assert _offered(world).data["offer"] == letter.id
        assert [p["number"] for p in _offered(world).data["pulls"]] == [7, 8]
        from brr.loom.runtime.__main__ import main
        assert main(["update", "--home", str(world.root)]) == 0
        assert world.tip in capsys.readouterr().out
        assert _take(world) == 0
        wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        looming.halt()
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    assert len(_update_letters(world)) == 1


def test_update_off_does_not_offer_or_take(world):
    with (world.root / "loom/config.toml").open("a") as file:
        file.write('\nupdate = "off"\n')
    from brr.loom.runtime.config import load_config
    updater = update.Updater(Home(world.root), lambda *args: None, world.source)
    updater.step(load_config(world.root), lambda young: True)
    assert updater.worker is None
    assert _take(world) == 1
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not _update_letters(world)


def test_the_check_can_import_the_actual_product_and_parse_a_home(world):
    root = Path(update.__file__).resolve().parents[4]
    update.check_tree(root, Home(world.root))


@pytest.mark.parametrize("fails", [False, True])
def test_the_source_observer_cannot_reload_during_validation_or_after_rollback(world, monkeypatch, fails):
    import threading
    # Observe the fixture checkout, as a production loop observes its own tree.
    def fingerprint():
        return repr([(str(p), p.stat().st_mtime_ns) for p in sorted(world.source.rglob("*.py"))])
    monkeypatch.setattr(loom, "_source_fingerprint", fingerprint)
    monkeypatch.setattr(loom, "SOURCE_EVERY", 0)
    entered, release, blocked = threading.Event(), threading.Event(), threading.Event()
    from contextlib import contextmanager
    original_lock = loom.checkout_lock
    @contextmanager
    def observing_lock(root, **kwargs):
        with original_lock(root, **kwargs) as available:
            if not available:
                blocked.set()
            yield available
    monkeypatch.setattr(loom, "checkout_lock", observing_lock)
    original = update.check_tree
    def check(root, home):
        entered.set()
        assert release.wait(10)
        original(root, home)
        if fails:
            raise update.Refused("test validation failed")
    monkeypatch.setattr(update, "check_tree", check)
    looming = Loom(world.root, tick=0.01)
    looming.start()
    results = []
    taking = threading.Thread(target=lambda: results.append(_take(world)))
    try:
        wait_until(lambda: _offered(world), 10, looming.dump)
        # Hold a real take after merge, before validation completes.
        taking.start()
        assert entered.wait(10)
        assert _git(world.source, "rev-parse", "HEAD") == world.tip
        # The loop can continue ticking, but its observer cannot get the lock.
        with update.checkout_lock(world.source, blocking=False) as acquired:
            assert not acquired
        assert blocked.wait(10)
        assert not world.execs
        release.set()
        taking.join(10)
        assert not taking.is_alive()
        if fails:
            assert results == [1]
            assert _git(world.source, "rev-parse", "HEAD") == world.old
            asked = len(world.forge.asked)
            wait_until(lambda: len(world.forge.asked) > asked + 1, 10, looming.dump)
            assert not world.execs
        else:
            assert results == [0]
            wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        release.set()
        taking.join(10)
        looming.halt()
    assert not looming.errors


def test_an_own_commit_after_a_take_still_loads_and_polling_goes_on(world):
    _load(world)
    _run(world.root, lambda: any(f.kind == "loom.moved" for f in read_facts(Home(world.root))))
    (world.source / "mine.py").write_text("mine\n")
    _git(world.source, "add", "-A")
    _git(world.source, "commit", "-qm", "my own code after the take")
    prior = update.SEEN["at"]
    _run(world.root, lambda: _degraded(world.root) or update.SEEN["at"] != prior)
    assert not _degraded(world.root), _degraded(world.root)[0].data

    _next_tip(world)
    _run(world.root, lambda: _offered(world).data["new"] == world.tip)
    assert _take(world) == 0
    assert _git(world.source, "rev-parse", "HEAD^2") == world.tip
    assert (world.source / "mine.py").read_text() == "mine\n"
    assert not _degraded(world.root)


@pytest.mark.parametrize("error", [TimeoutError("forge timeout"), RuntimeError("404")])
def test_description_failure_falls_back_and_is_not_refetched(world, monkeypatch, error):
    calls = []
    def description(url, number):
        calls.append(number)
        raise error
    monkeypatch.setattr(world.forge, "description", description)
    _run(world.root, lambda: len(world.forge.asked) >= 3 and _offered(world))
    assert calls == [7]
    [pull] = _offered(world).data["pulls"]
    assert pull["number"] == 7
    assert pull["title"] == "Merge pull request #7 from o/loom/feature"
    assert pull["url"].endswith("#pull/7")
    assert not _degraded(world.root)
    assert _take(world) == 0


def test_an_open_offer_keeps_descriptions_when_the_target_advances(world, monkeypatch):
    calls = []
    original = world.forge.description
    def description(url, number):
        calls.append(number)
        return original(url, number)
    monkeypatch.setattr(world.forge, "description", description)
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: len(world.forge.asked) >= 3 and _offered(world), 10, looming.dump)
        assert calls == [7]
        _next_tip(world)
        wait_until(lambda: _offered(world).data["new"] == world.tip, 10, looming.dump)
        assert calls == [7, 8]
    finally:
        looming.halt()
    assert not looming.errors


def test_fifteen_large_pr_bodies_reach_a_real_wake_under_budget(world, monkeypatch, tmp_path, capsys):
    from test_wake import cli, commit, write_thread as wake_thread
    from brr.loom.runtime import selfrepo
    for number in range(8, 22):
        _next_tip(world, name=f"change-{number}.py", message=f"Change {number} (#{number})")
    monkeypatch.setattr(world.forge, "description",
                        lambda url, number: {"number": number, "title": f"Change {number}",
                                             "body": "é" * 1500})
    _offer(world)
    [letter] = _update_letters(world)
    offered = _offered(world).data
    assert offered["omitted"] > 0
    assert len(json.dumps(offered).encode()) < 10000
    assert len(letter.data["body"].encode()) < 6000
    assert "and " in letter.data["body"] and "more: brnrd runtime update" in letter.data["body"]
    assert "excerpt: first 300 characters" in letter.data["body"]
    assert all(len(p["body"]) < 350 and p["url"] for p in offered["pulls"])
    from brr.loom.runtime.__main__ import main
    assert main(["update", "--home", str(world.root)]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert len(shown["landings"]) == 15

    # Exercise the installed wake recipe, with the real offer letter as occasion.
    home = tmp_path / "wake-home"
    assert cli(["init", "--home", str(home)]).returncode == 0
    wake_thread(home / "self", "w-1", "Review the update")
    commit(home / "self", "thread")
    clone = selfrepo.room(home, "update-wake")
    owed = tmp_path / "owed.json"
    owed.write_text(json.dumps([{"id": letter.id, "from": "loom", "body": letter.data["body"]}]))
    import io
    out = io.StringIO()
    assert selfrepo.run_wake(clone, "w-1", owed, stdout=out) == 0
    text = out.getvalue()
    assert len(text.encode()) <= 24000
    occasion = text.split("## Letters\n", 1)[1]
    assert letter.data["body"].strip() in occasion
    print(f"offer={len(json.dumps(offered).encode())} bytes; "
          f"letter={len(letter.data['body'].encode())} bytes; "
          f"wake={len(text.encode())}/24000 bytes")


def test_source_observer_reloads_an_own_edit_after_a_taken_update_loaded(world, monkeypatch):
    _load(world)
    _run(world.root, lambda: any(f.kind == "loom.moved" for f in read_facts(Home(world.root))))
    world.execs.clear()
    monkeypatch.setattr(loom, "SOURCE_EVERY", 0)
    observed = []
    def fingerprint():
        observed.append(True)
        return (world.source / "src/brr/loom/runtime/loom.py").read_text()
    monkeypatch.setattr(loom, "_source_fingerprint", fingerprint)
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: len(observed) >= 3, 10, looming.dump)
        path = world.source / "src/brr/loom/runtime/loom.py"
        path.write_text("# my own runtime change\n")
        _git(world.source, "add", "-A")
        _git(world.source, "commit", "-qm", "own runtime edit")
        wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors
    assert not _degraded(world.root)
    _next_tip(world)
    _run(world.root, lambda: _offered(world).data["new"] == world.tip)
    world.execs.clear()
    looming = Loom(world.root, tick=0.01)
    looming.start()
    try:
        assert _take(world) == 0
        wait_until(lambda: world.execs, 10, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors
    assert (world.source / "src/brr/loom/runtime/loom.py").read_text() == "# my own runtime change\n"
    assert not _degraded(world.root)


@pytest.mark.parametrize('fails', [False, True])
def test_dependency_install_precedes_validation_and_restores_on_failure(world, monkeypatch, fails):
    from brr.loom.runtime import launcher
    _next_tip(world, 'pyproject.toml', '[project]\nname = "test"\n')
    _offer(world)
    events = []
    def install(root, python):
        events.append(('install', _git(root, 'rev-parse', 'HEAD'), python))
    original = update.check_tree
    def check(root, home):
        events.append(('check', _git(root, 'rev-parse', 'HEAD')))
        original(root, home)
        if fails:
            raise update.Refused('candidate validation failed')
    monkeypatch.setattr(launcher, 'reinstall', install)
    monkeypatch.setattr(update, 'check_tree', check)
    assert _take(world) == int(fails)
    assert [event[0] for event in events] == (['install', 'check', 'install'] if fails else ['install', 'check'])
    assert events[0][1] == world.tip
    if fails:
        assert events[-1][1] == world.old
    assert _git(world.source, 'rev-parse', 'HEAD') == (world.old if fails else world.tip)


def test_failed_dependency_install_refuses_take_and_restores_old_tree(world, monkeypatch):
    from brr.loom.runtime import launcher
    _next_tip(world, 'pyproject.toml', '[project]\nname = "test"\n')
    _offer(world)
    installed = []
    def install(root, python):
        installed.append(_git(root, 'rev-parse', 'HEAD'))
        if len(installed) == 1:
            raise subprocess.CalledProcessError(1, ['installer'])
    monkeypatch.setattr(launcher, 'reinstall', install)
    assert _take(world) == 1
    assert installed == [world.tip, world.old]
    assert _git(world.source, 'rev-parse', 'HEAD') == world.old
    assert not world.execs
    checked = update.latest(read_facts(Home(world.root)), Home(world.root), world.source, 'update.checked')
    assert not checked.data['ok']
    assert _offered(world)


def test_the_newest_release_is_by_number_peeled_and_never_a_pre_release():
    listing = "\n".join([
        "a1\trefs/tags/v0.9.9", "b1\trefs/tags/v0.10.0", "b2\trefs/tags/v0.10.0^{}",
        "c1\trefs/tags/v0.11.0rc1", "d1\trefs/tags/board-builds", "e1\trefs/tags/v0.10.0-fix"])
    assert update.newest_release(listing) == ("v0.10.0", "b2")
    assert update.newest_release("d1\trefs/tags/board-builds") is None


def _stable(world, tag="v0.7.2", at=None, home="stable"):
    """``update = <home>`` (None: unset, so auto); ``tag`` (annotated) on ``at``, by default the green merge,
    then main moves past it."""
    if home:
        with (world.root / "loom/config.toml").open("a") as file:
            file.write(f'\nupdate = "{home}"\n')
    _git(world.upstream, "-c", "user.name=t", "-c", "user.email=t@t", "tag", "-a", "-m", tag, tag, at or world.tip)
    _git(world.upstream, "push", "-q", "origin", tag)
    release = _git(world.upstream, "rev-parse", f"{tag}^{{commit}}")
    _next_tip(world, message="After the release (#9)")
    return release


def test_stable_offers_the_newest_release_tag_not_main_and_take_lands_on_it(world, capsys):
    release = _stable(world)
    _run(world.root, lambda: _update_letters(world))
    offered = _offered(world).data
    assert (offered["new"], offered["ref"]) == (release, "v0.7.2") and release != world.tip
    [letter] = _update_letters(world)
    assert letter.data["body"].startswith(f"Release v0.7.2 is out and green, {release[:8]}")
    assert "#7 · Change 7" in letter.data["body"] and "#9" not in letter.data["body"]
    assert world.forge.asked == [release] * len(world.forge.asked)  # main's tip is never judged
    assert _take(world) == 0
    assert "Taking offered v0.7.2" in capsys.readouterr().out
    assert _git(world.source, "rev-parse", "HEAD") == release
    # The next start runs the release and says what it loaded, as a dev move does.
    _run(world.root, lambda: [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"])
    [moved] = [f for f in read_facts(Home(world.root)) if f.kind == "loom.moved"]
    assert (moved.data["to"], moved.data["merges"]) == (release, ["#7"])


def test_auto_follows_releases_when_the_checkout_says_stable_and_an_explicit_home_dev_wins(world):
    # What the npm launcher's install leaves: a checkout with brnrd.update = stable and no home setting.
    release = _stable(world, home=None)
    _git(world.source, "config", "brnrd.update", "stable")
    _run(world.root, lambda: _update_letters(world))
    assert (_offered(world).data["new"], _offered(world).data["ref"]) == (release, "v0.7.2")
    # The home's explicit word beats the checkout's: dev offers main's green tip instead.
    with (world.root / "loom/config.toml").open("a") as file:
        file.write('\nupdate = "dev"\n')
    from brr.loom.runtime.config import load_config
    updater = update.Updater(Home(world.root), lambda *args: None, world.source)
    assert updater._source(load_config(world.root)).__class__ is update.SOURCES["dev"]


def test_auto_without_a_checkout_setting_follows_main(world):
    updater = update.Updater(Home(world.root), lambda *args: None, world.source)
    from brr.loom.runtime.config import load_config
    assert updater._source(load_config(world.root)).__class__ is update.SOURCES["dev"]
    _git(world.source, "config", "brnrd.update", "stable")
    assert updater._source(load_config(world.root)).__class__ is update.SOURCES["stable"]  # read again on change
    _git(world.source, "config", "brnrd.update", "nonsense")
    assert updater._source(load_config(world.root)).__class__ is update.SOURCES["dev"]


def test_stable_leaves_a_checkout_ahead_of_every_release_where_it_is(world):
    _stable(world, "v0.7.1", at=world.old)  # the release is the commit this checkout already runs
    _run(world.root, lambda: update.SEEN.get("name") == "v0.7.1")
    assert not _offered(world) and not world.forge.asked
    assert _git(world.source, "rev-parse", "HEAD") == world.old


def test_stable_holds_a_red_release_and_says_so(world):
    _stable(world)
    world.forge.verdict_of = "red"
    lines = []
    updater = update.Updater(Home(world.root), lambda home, text: lines.append(text), world.source)
    from brr.loom.runtime.config import load_config
    config = load_config(world.root)
    updater.step(config, lambda young: True)
    updater.worker.join(10)
    updater.step(config, lambda young: True)
    assert not _offered(world)
    assert any("is red on Backend tests" in line for line in lines), lines


def test_a_release_take_moves_origin_main_so_the_board_takes_the_new_release_as_upstream(tmp_path, monkeypatch):
    """A tag clone (install.sh with BRNRD_REF) fetches only its tag; spabuild takes upstream as the merge base
    with refs/remotes/origin/main. Taking the next release must move that ref too, or the frontend change
    between the releases reads as the resident's own and the board is built locally (or stays old)."""
    from brr.loom.runtime.spabuild import SpaBuild
    origin, up, source = tmp_path / "origin.git", tmp_path / "up", tmp_path / "source"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(up))
    (up / "src/frontend").mkdir(parents=True)
    (up / "src/frontend/app.txt").write_text("one\n")
    _git(up, "add", "-A")
    _git(up, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "Merge pull request #1 from o/a")
    _git(up, "tag", "v0.7.1")
    _git(up, "push", "-q", "origin", "main", "v0.7.1")
    # As install.sh leaves a release install: the tag on branch stable, origin/main fetched once.
    _git(tmp_path, "clone", "-q", "--single-branch", "--branch", "v0.7.1", str(origin), str(source))
    _git(source, "checkout", "-qb", "stable")
    _git(source, "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main")
    (up / "src/frontend/app.txt").write_text("two\n")
    _git(up, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "Merge pull request #2 from o/b")
    _git(up, "tag", "v0.7.2")
    _git(up, "push", "-q", "origin", "main", "v0.7.2")
    release = _git(up, "rev-parse", "HEAD")

    src = update.ReleaseSource(source, Forge("green"))
    offer = src.poll()
    assert offer is not None and offer.new == release
    src.apply(offer)
    assert _git(source, "rev-parse", "HEAD") == release

    real = SpaBuild._git
    monkeypatch.setattr(SpaBuild, "_git", lambda self, *a: "https://github.com/hugimuni-labs/brnrd"
                        if a == ("remote", "get-url", "origin") else real(self, *a))
    spa = SpaBuild(source / "src/frontend", print)
    assert spa.wanted() and spa.upstream and spa.upstream[0] == release
    assert spa.changed is False  # the release's own board, not a local build


def test_a_step_with_no_ledger_write_between_steps_does_not_scan_each_time(world, monkeypatch):
    """reap-cost 2026-12-01: the loop steps the updater 2.5 times a second; each step scanned the whole ledger."""
    from brr.loom.runtime import ledger
    from brr.loom.runtime.config import load_config
    home = Home(world.root)
    ledger.mark_changed(home.facts_dir().parent)  # a live home has the marker every writer touches
    updater = update.Updater(home, lambda *args: None, world.source)
    config = load_config(world.root)
    updater.step(config, lambda young: False)
    scans, real = [], ledger.LedgerReader._scan
    import traceback

    def spy(self, root):
        scans.append([f"{f.name}:{f.lineno}" for f in traceback.extract_stack()[-4:-1]])
        return real(self, root)
    monkeypatch.setattr(ledger.LedgerReader, "_scan", spy)
    for _ in range(20):
        updater.step(config, lambda young: False)
    assert len(scans) <= 2, f"{len(scans)} scans in 20 steps with no write between them, last from {scans[-1:]}"


def _automatic(world):
    cfg = world.root / "loom/config.toml"
    text = cfg.read_text()
    assert text.count('update_take = "off"') == 1
    cfg.write_text(text.replace('update_take = "off"', ''))


def test_clean_green_offer_is_automatically_taken_through_real_tick(world):
    _automatic(world)
    _run(world.root, lambda: world.execs, timeout=30)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    home = Home(world.root)
    facts = read_facts(home)
    assert update.open_offer(facts, home, world.source) is None
    checked = update.latest(facts, home, world.source, "update.checked")
    assert checked.data["ok"] and checked.data["own"] == 0
    letters = [f for f in facts if f.kind == "letter" and "Automatically took loom update" in f.data.get("body", "")]
    assert len(letters) == 1
    assert letters[0].data["notice"] is True
    assert world.old in letters[0].data["body"] and world.tip in letters[0].data["body"]
    assert "#7" in letters[0].data["body"]
    _run(world.root, lambda: any(f.kind == "loom.moved" for f in read_facts(home)))
    assert len([f for f in read_facts(home) if f.kind == "letter" and "Automatically took loom update" in f.data.get("body", "")]) == 1


@pytest.mark.parametrize("local", ["own", "dirty", "untracked"])
def test_automatic_take_keeps_local_changes_as_an_offer(world, local):
    _automatic(world)
    (world.source / ("untracked.py" if local == "untracked" else "loom.py")).write_text("mine\n")
    if local == "own":
        _git(world.source, "commit", "-qam", "own change")
    before = _git(world.source, "rev-parse", "HEAD")
    _run(world.root, lambda: len(world.forge.asked) >= 3 and _offered(world))
    assert _git(world.source, "rev-parse", "HEAD") == before
    assert update.open_offer(read_facts(Home(world.root)), Home(world.root), world.source)
    assert not world.execs


def test_automatic_take_waits_for_idle_before_changing_checkout(world, monkeypatch):
    _automatic(world)
    monkeypatch.setattr(loom, "_idle", lambda *a: False)
    _run(world.root, lambda: len(world.forge.asked) >= 3 and _offered(world))
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs
    monkeypatch.setattr(loom, "_idle", lambda *a: True)
    _run(world.root, lambda: world.execs, timeout=30)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip


@pytest.mark.parametrize("state", ["red", "pending"])
def test_automatic_take_rechecks_every_check_on_exact_offered_sha(world, monkeypatch, state):
    _automatic(world)
    asked = []
    def judge(url, sha, gates):
        asked.append((sha, gates))
        return (state if gates is None else "green"), "deploy"
    monkeypatch.setattr(world.forge, "gates", lambda *a: {"Backend tests"})
    monkeypatch.setattr(world.forge, "judge", judge)
    _run(world.root, lambda: any(gates is None for sha, gates in asked))
    assert all(sha == world.tip for sha, gates in asked)
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs


def test_offer_age_survives_new_tip_and_repeats_on_port_until_closed(world, monkeypatch):
    _offer(world)
    home = Home(world.root)
    offered = _offered(world)
    now = datetime.now(timezone.utc)
    facts = read_facts(home)
    # Age the real durable offer rather than mocking the formatting helper.
    aged = Fact(kind=offered.kind, by=offered.by, at=(now - timedelta(hours=9)).isoformat(),
                data=offered.data)
    facts = [aged if f.id == offered.id else f for f in facts]
    status = update.offer_status(facts, home.install_id(), world.source, now)
    assert "offer open 9h" in status["line"]
    newer = Fact(kind="update.offered", by=offered.by, at=now.isoformat(),
                 data={**offered.data, "new": "abcdef123456"})
    facts.append(newer)
    assert "offer open 9h" in update.offer_line(facts, home.install_id(), world.source, now)
    assert "abcdef12" in update.offer_line(facts, home.install_id(), world.source, now)
    assert update.offer_line(facts, "another-install", world.source, now) == ""
    from brr.loom.runtime.board import compute
    monkeypatch.setattr(update, "_moment", lambda stamp: now - timedelta(hours=9))
    from brr.loom.runtime.config import load_config
    parts = compute(home, facts, load_config(world.root), {}, {})
    assert "offer open 9h" in parts["index"]["update_offer"]["line"]
    facts.append(Fact(kind="update.decided", by=offered.by, data={
        "install": home.install_id(), "root": str(world.source.resolve()),
        "offer": offered.data["offer"], "tip": newer.data["new"], "action": "hold", "why": "testing"}))
    assert update.offer_line(facts, home.install_id(), world.source, now) == ""
    assert update.offer_status(facts, home.install_id(), world.source, now) is None


def test_automatic_take_rolls_back_bad_candidate_once_and_keeps_offer(world):
    _automatic(world)
    _next_tip(world, "src/brr/loom/runtime/loom.py", "raise RuntimeError('broken candidate')\n")
    home = Home(world.root)
    def checked():
        return update.latest(read_facts(home), home, world.source, "update.checked")
    _run(world.root, lambda: checked(), timeout=30)
    assert checked().data["ok"] is False
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert update.open_offer(read_facts(home), home, world.source)
    prior = len(world.forge.asked)
    _run(world.root, lambda: len(world.forge.asked) >= prior + 3)
    assert len([f for f in read_facts(home) if f.kind == "update.checked"]) == 1
    assert not world.execs


def test_automatic_take_checks_idle_again_after_ci_read(world, monkeypatch):
    _automatic(world)
    idle = [True]
    monkeypatch.setattr(loom, "_idle", lambda *a: idle[0])
    original = world.forge.judge
    def judge(url, sha, gates):
        if gates is None:
            idle[0] = False
        return original(url, sha, gates)
    monkeypatch.setattr(world.forge, "judge", judge)
    _run(world.root, lambda: _offered(world) and not idle[0])
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs


def test_every_check_page_is_read_before_green(monkeypatch):
    forge = update.GitHubChecks(None, token="")
    calls = []
    def get(repo, path):
        calls.append(path)
        if "page=2" in path:
            return {"check_runs": [{"name": "last shard", "status": "completed", "conclusion": "failure"}]}
        return {"total_count": 101, "check_runs": [
            {"name": f"check {i}", "status": "completed", "conclusion": "success"} for i in range(100)]}
    monkeypatch.setattr(forge, "_get", get)
    assert forge.judge("https://github.com/o/r", "offered")[0] == "red"
    assert len(calls) == 2


def test_forced_reload_inherits_a_body_with_an_open_call_and_it_finishes_once(world, monkeypatch):
    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime import tooltrace
    from test_lifecycle import bodies
    ready, resume, finished = (world.root / name for name in ("ready", "resume", "finished"))
    bodies(world.root, f'''import json, os, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime import tooltrace
ctx = Ctx(Path(sys.argv[1]))
ctx.owed()
call = json.dumps({{"tool_name": "Bash", "tool_use_id": "held", "tool_input": {{"command": "attend"}}}})
tooltrace.note(ctx.room, call, "pre")
ctx.handoff({str(ready)!r}, json.dumps({{"pid": os.getpid(), "room": str(ctx.room)}}))
deadline = time.monotonic() + 60
while not Path({str(resume)!r}).exists():
    assert time.monotonic() < deadline
    time.sleep(0.03)
tooltrace.note(ctx.room, call, "post")
for letter in ctx.owed():
    ctx.send("channel:fake", json.dumps({{"answer": letter.body, "pid": os.getpid()}}), re=letter.id)
ctx.handoff({str(finished)!r}, str(os.getpid()))
''')
    inject_letter(world.root, to="thread:brnrd", body="finish across forced update")
    first, second = Loom(world.root, tick=0.01), Loom(world.root, tick=0.01)
    first.start()
    try:
        wait_until(lambda: ready.exists() and _offered(world), 30, first.dump)
        live = json.loads(ready.read_text())
        room = Path(live["room"])
        assert tooltrace.live(room)["open"] and not loom._idle(Home(world.root))
        assert _take(world) == 0
        wait_until(lambda: "waiting for an idle tick" in (world.root / "loom/loom.log").read_text(), 30, first.dump)
        assert not world.execs
        monkeypatch.setattr(update, "MAX_WAIT", 0)
        wait_until(lambda: world.execs, 30, first.dump)
        first.halt()
        assert loom.body_alive(room) and tooltrace.live(room)["open"]
        second.start()
        wait_until(lambda: any(f.kind == "loom.moved" for f in second.facts()), 30, second.dump)
        assert loom.body_alive(room)
        resume.touch()
        sent = world.root / "loom/channel-fake.jsonl"
        wait_until(lambda: finished.exists() and sent.exists()
                   and any(f.kind == "body.exited" for f in second.facts()), 30, second.dump)
        assert int(finished.read_text()) == live["pid"]
        answers = [json.loads(row) for row in sent.read_text().splitlines()]
        messages = [json.loads(row["text"]) for row in answers]
        own = [row for row in messages if row.get("answer") == "finish across forced update"]
        assert own == [{"answer": "finish across forced update", "pid": live["pid"]}]
        exits = [f for f in second.facts() if f.kind == "body.exited"]
        # The mocked exec lets Popen's destructor reap before the new loop;
        # inherited exit status may then be unknown. The body wrote completion.
        assert len(exits) == 1
        assert len([f for f in second.facts() if f.kind == "body.started"]) == 1
        assert len(world.execs) == 1
    finally:
        resume.touch()
        first.halt()
        if second.thread.ident is not None:
            second.halt()
    assert not first.errors and not second.errors


def test_the_ceiling_counts_since_the_check_not_the_first_idle_look(world, monkeypatch):
    # The current image is still running when the checked take is already old.
    # A new image starting from the taken checkout would already have loaded it.
    monkeypatch.setattr(update, "_moment", lambda stamp: datetime.now(timezone.utc) - timedelta(hours=1))
    monkeypatch.setattr(loom, "_idle", lambda *a: False)
    _load(world)
    assert _git(world.source, "rev-parse", "HEAD") == world.tip
    assert "(300s wait ceiling reached)" in (world.root / "loom/loom.log").read_text()


def test_a_pending_all_check_gate_does_not_spend_ci_quota_on_every_idle_look(world, monkeypatch):
    _automatic(world)
    asked = []
    monkeypatch.setattr(world.forge, "gates", lambda *a: {"Backend tests"})
    def judge(url, sha, gates):
        asked.append(gates)
        return ("pending" if gates is None else "green"), ""
    monkeypatch.setattr(world.forge, "judge", judge)
    _run(world.root, lambda: asked.count(None) >= 1 and len(asked) >= 8)
    assert asked.count(None) == 1
    assert _git(world.source, "rev-parse", "HEAD") == world.old
    assert not world.execs


def test_take_finishes_behind_an_old_protocol_writer_with_no_lane(world):
    """A take's own records must not hang behind a lane-less writer.

    An older-protocol Writer holds writer.lock and drains pending/ on its own
    loop without holding writer.lane. submit() publishes the request after a
    bounded grace (LANE_GRACE) so that Writer can drain it, instead of
    spinning forever on active ∧ ¬draining, and the take finishes.
    """
    import fcntl
    import threading
    import time
    from brr.loom.runtime import ledger, ledger_spool
    from brr.loom.runtime.home import atomic_write

    home = Home(world.root)
    root = ledger_spool._root(home)
    (root / "pending").mkdir(parents=True, exist_ok=True)
    (root / "receipts").mkdir(parents=True, exist_ok=True)
    owner = ledger_spool._owner(home)
    fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stop = threading.Event()

    def old_writer():
        # Old protocol: holds the owner lock only, drains pending/ itself.
        while not stop.is_set():
            for request in sorted((root / "pending").glob("*.json")):
                try:
                    row = json.loads(request.read_text())
                    stored = ledger._append_direct(home, Fact.from_row(row))
                    atomic_write(root / "receipts" / request.name,
                                 json.dumps({"fact": stored.row()}), sync_directory=True)
                    request.unlink(missing_ok=True)
                except FileNotFoundError:
                    continue
            stop.wait(0.02)

    drainer = threading.Thread(target=old_writer, name="old-writer", daemon=True)
    drainer.start()
    taker = None
    try:
        _offer(world)
        done = []
        started = time.monotonic()
        taker = threading.Thread(target=lambda: done.append(_take(world)), name="take")
        taker.start()
        taker.join(15)
        elapsed = time.monotonic() - started
        finished = not taker.is_alive()
    finally:
        stop.set()
        drainer.join(5)
        fcntl.flock(owner, fcntl.LOCK_UN)
        os.close(owner)
        if taker is not None and taker.is_alive():
            taker.join(10)
    assert finished, "the take hung on an owner with no writer lane"
    assert done == [0], f"take failed: {done}"
    assert elapsed < 12, f"take took {elapsed:.1f}s behind a lane-less writer"
    checked = update.latest(read_facts(home), home, world.source, "update.checked")
    assert checked is not None and checked.data["ok"] is True



def test_take_loads_no_new_brr_module_after_apply(world, tmp_path):
    """The take process records with the code it already speaks: between
    source.apply() and the take's return no brr module may be first imported.

    Runs the real manual take in a fresh interpreter so nothing is masked by
    modules pytest already loaded. A subprocess such as check_tree's own
    script is exempt (it never loads into this process).
    """
    import sys
    _offer(world)
    src = Path(update.__file__).resolve().parents[3]
    code = """
import sys
from pathlib import Path
from brr.loom.runtime import update
from brr.loom.runtime.home import Home
home = Home(Path(sys.argv[1]))
root = Path(sys.argv[2])
def brr():
    return {n for n in sys.modules if n == "brr" or n.startswith("brr.")}
seen = {}
real = update.DevSource.apply
def spy(self, offer, **kw):
    seen["at_apply"] = brr()
    return real(self, offer, **kw)
update.DevSource.apply = spy
why = update.decide(home, root, "take")
added = sorted(brr() - seen["at_apply"])
print("ADDED", repr(added))
"""
    proc = subprocess.run([sys.executable, "-c", code, str(world.root), str(world.source)],
                          cwd=str(src.parent), capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONPATH": str(src)})
    assert proc.returncode == 0, proc.stderr[-2000:]
    line = next((l for l in proc.stdout.splitlines() if l.startswith("ADDED ")), "")
    assert line, proc.stdout[-2000:] + proc.stderr[-2000:]
    added = eval(line[len("ADDED "):])
    assert added == [], f"brr modules first imported after source.apply(): {added}"
    checked = update.latest(read_facts(Home(world.root)), Home(world.root), world.source,
                            "update.checked")
    assert checked is not None and checked.data["ok"] is True


def test_offer_status_resolves_the_root_once_however_many_offers(tmp_path):
    """Every boundary render asks; the ledger keeps every offer, so one realpath per offer was per render."""
    resolved = str(tmp_path.resolve())
    calls = []

    class Root:
        def resolve(self):
            calls.append(1)
            return tmp_path.resolve()

    now = datetime.now(timezone.utc)
    facts = [Fact(kind="update.offered", by="loom:i", at=(now - timedelta(hours=7)).isoformat(),
                  data={"install": "i", "root": resolved, "offer": f"o{n}", "new": f"{n:012d}",
                        "own": 0, "dirty": False})
             for n in range(50)]
    status = update.offer_status(facts, "i", Root(), now)
    assert status["new"] == f"{49:012d}"
    assert len(calls) == 1


def test_follower_loop_takes_only_the_leaders_running_commit(world, tmp_path, monkeypatch):
    """Two installs and a real origin: the follower must not take main past its holder."""
    from brr.loom.runtime.router import Router
    follower = tmp_path / 'follower'
    write_thread(follower, 'brnrd', 'Brnrd', 'brnrd')
    checkout = tmp_path / 'follower-source'
    _git(tmp_path, 'clone', '-q', str(world.source), str(checkout))
    _git(checkout, 'remote', 'set-url', 'origin', str(world.upstream.parent / 'origin.git'))
    _automatic(world)
    _run(world.root, lambda: world.execs, timeout=30)
    _run(world.root, lambda: any(f.kind == 'loom.moved' for f in read_facts(Home(world.root))))
    leader = Home(world.root).install_id()
    for fact in read_facts(Home(world.root)):
        if fact.kind in ('loom.started', 'loom.moved'):
            append(Home(follower), fact)
    (world.upstream / 'later.py').write_text('newer main\n')
    _git(world.upstream, 'add', '-A')
    _git(world.upstream, 'commit', '-qm', 'newer than leader')
    _git(world.upstream, 'push', '-q', 'origin', 'main')
    newest = _git(world.upstream, 'rev-parse', 'HEAD')
    monkeypatch.setenv('BRNRD_LOOM_SOURCE', str(checkout))
    monkeypatch.setattr(Router, 'armed', lambda self: False)
    monkeypatch.setattr(Router, 'following', lambda self: (leader, 7), raising=False)
    world.execs.clear()
    _run(follower, lambda: world.execs, timeout=10)
    assert _git(checkout, 'rev-parse', 'HEAD') == world.tip
    assert world.tip != newest
    checked = update.latest(read_facts(Home(follower)), Home(follower), checkout, 'update.checked')
    assert checked.data['ok'] and checked.data['own'] == 0


def _follower(world):
    from brr.loom.runtime.config import load_config
    _automatic(world)
    home = Home(world.root)
    append(home, Fact(kind='loom.started', by='loom:leader',
                      data={'install': 'leader', 'commit': world.tip, 'pid': 1, 'loaded': []}))
    lines = []
    updater = update.Updater(home, lambda home, text: lines.append(text), world.source)
    following = lambda: ('leader', 7)
    target = ('leader', 7, world.tip)
    source = updater._source(load_config(world.root))
    return updater, source, following, target, lines


@pytest.mark.parametrize('local', ['own', 'dirty', 'untracked', 'missing', 'private', 'diverged'])
def test_follower_refuses_unsafe_checkout_once(world, local):
    updater, source, following, target, lines = _follower(world)
    if local == 'own':
        _git(world.source, 'fetch', '-q', 'origin', 'main')
        _git(world.source, 'merge', '-q', '--ff-only', world.tip)
    if local in ('own', 'dirty', 'untracked', 'diverged'):
        (world.source / ('untracked.py' if local == 'untracked' else 'loom.py')).write_text('mine\n')
        if local in ('own', 'diverged'):
            _git(world.source, 'commit', '-qam', 'own work')
    else:
        # Even when the private object is present locally, origin/main does not contain it.
        _git(world.upstream, 'checkout', '-qb', 'private')
        (world.upstream / 'private.py').write_text('private\n')
        _git(world.upstream, 'add', '-A')
        _git(world.upstream, 'commit', '-qm', 'private leader work')
        private = _git(world.upstream, 'rev-parse', 'HEAD')
        if local == 'private':
            _git(world.source, 'fetch', '-q', str(world.upstream), 'private')
        append(Home(world.root), Fact(kind='loom.moved', by='loom:leader',
                                      data={'install': 'leader', 'from': world.tip, 'to': private,
                                            'merges': [], 'started': 'private-start'}))
        target = ('leader', 7, private)
    before = _git(world.source, 'rev-parse', 'HEAD')
    status = _git(world.source, 'status', '--porcelain')
    for _ in range(2):
        updater._follow(source, target, following, lambda young: True)
    assert _git(world.source, 'rev-parse', 'HEAD') == before
    assert _git(world.source, 'status', '--porcelain') == status
    assert len(lines) == 1 and 'staying put' in lines[0]
    assert not _offered(world) and not world.forge.asked


@pytest.mark.parametrize('setting', ['update', 'update_take'])
def test_follower_respects_automatic_updates_off_even_after_queued(world, setting):
    from brr.loom.runtime.config import load_config
    updater, source, following, target, lines = _follower(world)
    with (world.root / 'loom/config.toml').open('a') as file:
        file.write(f'\n{setting} = "off"\n')
    updater.step(load_config(world.root), lambda young: True, following=following)
    assert updater.taker is None and updater.worker is None
    updater._follow(source, target, following, lambda young: True)
    assert _git(world.source, 'rev-parse', 'HEAD') == world.old
    assert not _offered(world)


@pytest.mark.parametrize('change', ['holder', 'generation', 'receipt', 'idle', 'config', 'invalid'])
def test_follower_rolls_back_if_authority_or_idle_changes_during_validation(world, monkeypatch, change):
    updater, source, following, target, lines = _follower(world)
    lease, idle = [('leader', 7)], [True]
    real_check = update.check_tree
    def check(root, home):
        assert _git(root, 'rev-parse', 'HEAD') == world.tip
        real_check(root, home)
        if change == 'holder':
            lease[0] = ('other', 8)
        elif change == 'generation':
            lease[0] = ('leader', 8)
        elif change == 'receipt':
            append(home, Fact(kind='loom.started', by='loom:leader',
                              data={'install': 'leader', 'commit': world.old, 'pid': 1, 'loaded': []}))
        elif change == 'idle':
            idle[0] = False
        elif change == 'config':
            with (world.root / 'loom/config.toml').open('a') as file:
                file.write('\nupdate_take = "off"\n')
        else:
            raise update.Refused('bad candidate')
    monkeypatch.setattr(update, 'check_tree', check)
    updater._follow(source, target, lambda: lease[0], lambda young: idle[0])
    assert _git(world.source, 'rev-parse', 'HEAD') == world.old
    checked = update.latest(read_facts(Home(world.root)), Home(world.root), world.source, 'update.checked')
    assert checked.data['ok'] is False
    assert not update.latest(read_facts(Home(world.root)), Home(world.root), world.source, 'update.decided')
    assert len(lines) == 1


def test_follower_waits_for_idle_and_never_uses_the_reload_ceiling(world, monkeypatch):
    from brr.loom.runtime.config import load_config
    from brr.loom.runtime import tooltrace
    updater, source, following, target, lines = _follower(world)
    config = load_config(world.root)
    home = Home(world.root)
    strand = f's-{home.install_id()}-aaaaaa'
    room = home.room(strand)
    (room / 'port').mkdir(parents=True)
    append(home, Fact(kind='machines.pin', by='person:test',
                      data={'thread': 'brnrd', 'install': home.install_id(), 'from': 'test'}))
    monkeypatch.setattr(loom, '_holders', lambda *args, **kwargs: {'brnrd': (strand, 1)})
    monkeypatch.setattr(loom, 'body_alive', lambda room: True)
    call = '{"tool_name": "Bash", "tool_use_id": "pinned", "tool_input": {"command": "git status"}}'
    tooltrace.note(room, call, 'pre')
    idle = lambda young: loom._idle(home, young)
    assert not idle(None)
    updater.step(config, idle, following=following)
    assert updater.taker is None
    updater._follow(source, target, following, idle)
    assert _git(world.source, 'rev-parse', 'HEAD') == world.old
    tooltrace.note(room, call, 'post')
    updater._follow(source, target, following, idle)
    tooltrace.note(room, call, 'pre')
    monkeypatch.setattr(update, 'MAX_WAIT', -1)
    updater.step(config, idle, following=following)
    assert updater.loading and updater.moved is None
    tooltrace.note(room, call, 'post')
    updater.step(config, idle, following=following)
    assert updater.moved.new == world.tip


def test_follower_ignores_nonholders_receipts_and_never_rolls_back_ahead(world):
    updater, source, following, target, lines = _follower(world)
    home = Home(world.root)
    append(home, Fact(kind='loom.started', by='loom:follower',
                      data={'install': 'follower', 'commit': world.old, 'pid': 1, 'loaded': []}))
    assert updater._following_target(following, read_facts(home)) == target
    assert updater._following_target(lambda: (home.install_id(), 8), read_facts(home)) is None
    assert updater._following_target(lambda: None, read_facts(home)) is None
    assert updater._following_target(lambda: ('unknown', 8), read_facts(home)) is None
    _git(world.source, 'fetch', '-q', 'origin', 'main')
    _git(world.source, 'merge', '-q', '--ff-only', world.tip)
    append(home, Fact(kind='loom.started', by='loom:leader',
                      data={'install': 'leader', 'commit': world.old, 'pid': 1, 'loaded': []}))
    updater._follow(source, ('leader', 7, world.old), following, lambda young: True)
    assert _git(world.source, 'rev-parse', 'HEAD') == world.tip
    assert not _offered(world)


def test_follower_at_holders_version_starts_no_thread_and_never_asks_idle(world):
    from brr.loom.runtime.config import load_config
    updater, source, following, target, lines = _follower(world)
    _git(world.source, 'fetch', '-q', 'origin', 'main')
    _git(world.source, 'merge', '-q', '--ff-only', world.tip)
    home = Home(world.root)
    append(home, Fact(kind='loom.started', by=f'loom:{home.install_id()}',
                      data={'install': home.install_id(), 'commit': world.tip, 'pid': 1, 'loaded': []}))
    def idle(young):
        pytest.fail('an up-to-date follower must not ask idle')
    for _ in range(10):
        updater.step(load_config(world.root), idle, following=following)
    assert updater.taker is None and updater.worker is None


@pytest.mark.parametrize('released', [False, True])
def test_stable_follower_never_takes_unreleased_main(world, released):
    from brr.loom.runtime.config import load_config
    updater, source, following, target, lines = _follower(world)
    _git(world.upstream, 'tag', 'v0.9.0', world.tip if released else world.old)
    _git(world.upstream, 'push', '-q', 'origin', 'v0.9.0')
    with (world.root / 'loom/config.toml').open('a') as file:
        file.write('\nupdate = "stable"\n')
    source = updater._source(load_config(world.root))
    updater._follow(source, target, following, lambda young: True)
    assert _git(world.source, 'rev-parse', 'HEAD') == (world.tip if released else world.old)
    if not released:
        assert len(lines) == 1 and 'stable' in lines[0]
