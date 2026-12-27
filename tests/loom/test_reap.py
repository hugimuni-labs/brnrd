"""The loop reaps what nothing needs, with a fact each, and keeps every room with work only it holds."""

import json
from datetime import datetime, timedelta, timezone

from brr.daemon2.facts import Fact
from brr.loom.runtime import reap, scar_log
from brr.loom.runtime.claude_scratch import short_path
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.selfrepo import _commit, git, init_self, room as clone_room

from _step import Loom, wait_until, write_thread


def _ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _ended(home, thread, strand, days):
    """A strand whose one gen was leased, released ``days`` ago and drained."""
    write_thread(home.root, thread, f"---\nid: {thread}\nstatus: open\ntense: plan\n---\n# {thread}",
                 "quit-now", wait="0")
    append(home, Fact(kind="lease", by="router:0001", id=f"lease:{strand}",
                      data=dict(thread=thread, strand=strand, gen=1)))
    clone_room(home.root, strand)
    append(home, Fact(kind="released", by="loom:0001", id=f"released:{strand}:1", at=_ago(days),
                      data=dict(thread=thread, strand=strand, gen=1, why="done", install="0001")))
    append(home, Fact(kind="port.drained", by="loom:0001", id=f"port.drained:{strand}:1",
                      data=dict(thread=thread, strand=strand, gen=1)))
    return home.room(strand)


def _text(path):
    try:  # the pass may rotate it between two reads
        return path.read_text()
    except FileNotFoundError:
        return ""


def _reaped(home):
    return {f.data["path"]: f for f in read_facts(home) if f.kind == "room.reaped"}


def test_the_loop_reaps_only_what_is_held_elsewhere(tmp_path, monkeypatch):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    done = _ended(home, "done", "0001-done", 8)
    young = _ended(home, "young", "0001-young", 0)
    kept = _ended(home, "kept", "0001-kept", 8)
    (kept / "self" / "work.md").write_text("only here")
    git(kept / "self", "add", "work.md")
    _commit(kept / "self", "Work.\n\nLoom-Label: taint=0; audience=self\n")
    old, fresh = kept / "self.broken-20261001T000000Z", kept / "self.broken-20261022T000000Z"
    for aside, days in ((old, 15), (fresh, 1)):
        aside.mkdir()
        append(home, Fact(kind="room.repaired", by="loom:0001", at=_ago(days), data={
            "strand": "0001-kept", "gen": 1, "found": ["x"], "done": ["y"], "aside": str(aside)}))
    loose = _ended(home, "loose", "0001-loose", 8)
    (loose / "pr2-body.md").write_text("a draft only here")
    dead = kept / ".self-clone-999999-abc"
    dead.mkdir()
    head = git(done / "self", "rev-parse", "strand/0001-done").stdout.strip()
    log = home.root / "loom" / "loom.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("x" * 100)
    monkeypatch.setattr(reap, "LOG_MAX", 50)

    scratch = done / "tmp"
    scratch.mkdir(exist_ok=True)
    alias = short_path(scratch)
    looming = Loom(home.root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: "reap: " in _text(log), 20, looming.dump)
        assert not alias.is_symlink()
    finally:
        looming.halt()
        alias.unlink(missing_ok=True)
    assert not looming.errors

    found = _reaped(home)
    assert set(found) == {"rooms/0001-done", f"rooms/0001-kept/{old.name}", f"rooms/0001-kept/{dead.name}"}
    room = found["rooms/0001-done"]
    assert room.id == "room.reaped:rooms/0001-done"
    assert room.data["what"] == "room" and room.data["bytes"] > 0
    assert room.data["heads"]["self"]["strand/0001-done"] == head
    assert not done.exists() and not old.exists() and not dead.exists()
    # Work only this room holds, a loose file at a root, a young release and a young aside all stay.
    assert (kept / "self" / "work.md").exists() and fresh.exists() and young.exists()
    assert (loose / "pr2-body.md").exists()
    assert (home.root / "loom" / "loom.log.1").read_text().startswith("x" * 100)
    assert "reap: 1 rooms reaped; kept 1 (leftovers in self), 1 (loose files), 1 (released less than 1 day ago)" in log.read_text()


def test_reap_expires_scar_receipts_without_a_report(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    path = home.root / "loom" / scar_log.LOG
    path.parent.mkdir(parents=True)
    expired = {"at": datetime.fromisoformat(_ago(8)).timestamp(), "call": "old", "paths": ["old"]}
    recent = {"at": datetime.fromisoformat(_ago(1)).timestamp(), "call": "new", "paths": ["new"]}
    path.write_text("".join(json.dumps(row) + "\n" for row in (expired, recent)))

    reap.Reaper(home, lambda *_: None).reap()

    assert not path.exists()
    assert not path.with_suffix(".pending.jsonl").exists()
    header, *receipts = map(json.loads, path.with_suffix(".archive.jsonl").read_text().splitlines())
    assert header["since"] == expired["at"]
    assert receipts == [recent]


def test_a_pass_keeps_the_newest_profiles_and_prunes_older_ones(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    folder = home.root / "loom" / "samples"
    folder.mkdir(parents=True)
    names = [f"20260101T0000{i:02d}Z.collapsed" for i in range(reap.SAMPLES_KEEP + 3)]
    for name in names:
        (folder / name).write_text("stack 1\n")
    reap.Reaper(home, lambda *_: None).reap()
    assert sorted(p.name for p in folder.iterdir()) == names[-reap.SAMPLES_KEEP:]


def test_a_fact_left_by_a_crash_mid_delete_is_finished(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _ended(home, "young", "0001-young", 1)
    append(home, Fact(kind="room.reaped", by="loom:0001", id="room.reaped:rooms/0001-young", data={
        "what": "room", "strand": "0001-young", "path": "rooms/0001-young", "bytes": 1, "heads": {}}))
    reap.Reaper(home, lambda *_: None).reap()
    assert not room.exists()
    assert len(_reaped(home)) == 1


def test_under_the_disk_floor_the_loop_degrades_and_recovers(tmp_path, monkeypatch):
    root = tmp_path / "home"
    write_thread(root, "brnrd", "Brnrd", "brnrd")
    free = [1]
    monkeypatch.setattr(reap, "floor", lambda path: (free[0], 2))
    monkeypatch.setattr(reap, "DISK_EVERY", 0.0)
    looming = Loom(root, tick=0.01)
    looming.start()
    try:
        wait_until(lambda: [f for f in read_facts(Home(root)) if f.kind == "loom.degraded"], 10, looming.dump)
        free[0] = 3
        wait_until(lambda: [f for f in read_facts(Home(root)) if f.kind == "loom.recovered"], 10, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors
    [down] = [f for f in read_facts(Home(root)) if f.kind == "loom.degraded"]
    assert down.data["step"] == "disk"
    assert down.data["error"].startswith("DiskFloor: 0 MB free")


def _jack(room, event, thread):
    import json, os, re, subprocess, sys
    env = dict(os.environ, BRNRD_THREAD=thread, BRNRD_ROOM=str(room))
    for name in ("BRNRD_BODY_JACK", "BRNRD_BODY_SHELL"):
        env.pop(name, None)
    out = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "jack", "--event", event, "--room", str(room)],
                         input="{}", text=True, capture_output=True, env=env, timeout=60).stdout
    return json.loads(out) if out.strip() else {}


def test_a_stop_with_work_only_its_room_holds_is_blocked_and_says_how_to_clear_it(tmp_path):
    import os, re, subprocess
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    write_thread(home.root, "live", "# live", "quit-now", wait="0")
    append(home, Fact(kind="lease", by="router:0001", id="lease:0001-live",
                      data=dict(thread="live", strand="0001-live", gen=1)))
    room = clone_room(home.root, "0001-live").parent
    for sub in ("in", "out"):
        (room / "port" / sub).mkdir(parents=True, exist_ok=True)
    (room / "port" / "wait").write_text("0\n")
    from brr.loom.runtime.port import render_boundary
    (room / "port" / "in" / "boundary.md").write_text(render_boundary("0001-live", 1, "live", [], set(), {}))
    clean = _jack(room, "stop", "live")
    assert "left in room" not in clean.get("reason", "")

    (room / "pr2-body.md").write_text("a draft only here")
    (room / "self" / "work.md").write_text("not committed")
    _jack(room, "post", "live")
    held = _jack(room, "stop", "live")
    assert held["decision"] == "block"
    reason = held["reason"]
    assert reason.partition(chr(10))[2].startswith("Rest held on 1 thing") and "\n\nleft in room: " in reason
    assert "pr2-body.md: a loose file" in reason and "self: 1 paths not committed (work.md)" in reason
    # Each item names the one command that clears it; run them as printed.
    for command in re.findall(r"or discard (?:it|them): `([^`]+)`", reason):
        ran = subprocess.run(command, shell=True, cwd=room, text=True, capture_output=True,
                             env=dict(os.environ, BRNRD_ROOM=str(room), BRNRD_THREAD="live"))
        assert ran.returncode == 0, ran.stderr
    assert not (room / "pr2-body.md").exists() and not (room / "self" / "work.md").exists()
    _jack(room, "post", "live")
    assert "left in room" not in _jack(room, "stop", "live").get("reason", "")
    [gone] = [f for f in read_facts(home) if f.kind == "room.discarded"]
    assert gone.data["path"] == "pr2-body.md" and gone.data["why"] == "<why>"


def test_rooms_kept_for_a_body_reach_inbox_once_their_thread_at_wake_and_force_clears_one(tmp_path):
    import json, os, subprocess, sys
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    write_thread(home.root, "brnrd", "Brnrd", "quit-now", wait="0")
    loose = _ended(home, "loose", "0001-loose", 8)
    (loose / "pr2-body.md").write_text("a draft only here")
    _ended(home, "young", "0001-young", 1)
    reaper = reap.Reaper(home, lambda *_: None)
    reaper.reap()
    reaper.reap()
    notices = [f for f in read_facts(home) if f.kind == "letter" and f.id.startswith("loom/rooms-kept-")]
    assert len(notices) == 1
    assert notices[0].data["to"] == f"thread:{home.main_thread()}"
    assert "- 0001-loose (thread loose): loose files: pr2-body.md" in notices[0].data["body"]
    assert "reap <strand> --force" in notices[0].data["body"]
    assert "loose files" in reap.kept_line(home, "loose", {"0001-loose": "loose"})
    assert reap.kept_line(home, "young", {"0001-young": "young"}) == ""

    def verb(*args):
        return subprocess.run([sys.executable, "-m", "brr.loom.runtime", "reap", *args, "--home", str(home.root)],
                              text=True, capture_output=True, timeout=60)
    assert verb("0001-loose").stdout.startswith("kept: loose files")
    assert verb("0001-loose", "--force").returncode == 2  # no --why
    done = verb("0001-loose", "--force", "--why", "the draft is in the PR body")
    assert done.returncode == 0, done.stderr
    assert not loose.exists()
    assert _reaped(home)["rooms/0001-loose"].data["forced"] == "the draft is in the PR body"
    reaper.reap()
    assert json.loads((home.root / reap.KEPT).read_text()) == {"kept": {}, "told": []}


def test_a_new_rooms_kept_notice_settles_the_one_it_restates(tmp_path):
    # 10-31, gen 241: four rooms-kept notices, each repeating the last list, all owed at wake.
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import letters_for
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    write_thread(home.root, "brnrd", "Brnrd", "quit-now", wait="0")
    (_ended(home, "one", "0001-one", 8) / "a.md").write_text("draft a")
    reaper = reap.Reaper(home, lambda *_: None)
    reaper.reap()
    # An older notice naming a room that is still on disk but no longer listed is not restated.
    home.room("0001-ghost").mkdir(parents=True)
    append(home, Fact(kind="letter", by="loom:0001", id="loom/rooms-kept-0000000000", data={
        "id": "loom/rooms-kept-0000000000", "from": "loom", "to": f"thread:{home.main_thread()}",
        "body": "1 rooms are kept\n- 0001-ghost (thread ghost): loose files: c.md"}))
    (_ended(home, "two", "0001-two", 8) / "b.md").write_text("draft b")
    reaper.reap()
    facts = read_facts(home)
    assert not any(f.id == "letter.disposed:loom/rooms-kept-0000000000" for f in facts)
    notices = [f for f in facts if f.kind == "letter" and f.id.startswith("loom/rooms-kept-")
               and f.id != "loom/rooms-kept-0000000000"]
    assert len(notices) == 2
    first, latest = sorted(notices, key=lambda f: "0001-two" in f.data["body"])
    assert "0001-one" in latest.data["body"] and "0001-two" in latest.data["body"]
    [gone] = [f for f in facts if f.id == f"letter.disposed:{first.id}"]
    assert gone.data["dispositions"][0]["reason"] == f"superseded by {latest.id}"
    owed = [f.id for f in letters_for(facts, main_snapshot(home), home.main_thread())]
    assert latest.id in owed and first.id not in owed


def _project(tmp_path, home, strands, held=()):
    """Strands of one thread whose seat declares ``widget``; each released ``days`` ago, oldest lease first.

    ``held`` rooms have an undrained port/out file, keeping the room past the day
    so a clone's own keep rules are what a pass judges."""
    from brr.loom.runtime.repos import prepare_repos
    from test_project_repos import _source
    source, _ = _source(tmp_path)
    write_thread(home.root, "w", "---\nid: w\nstatus: open\ntense: plan\n---\n# w", "quit-now", wait="0")
    (home.thread_dir("w") / "seat").write_text(f"repo: {source}\n")
    git(home.root / "self", "add", "threads")
    _commit(home.root / "self", "Seat.\n\nLoom-Label: taint=0; audience=self\n")
    for strand, days in strands:
        append(home, Fact(kind="lease", by="router:0001", id=f"lease:{strand}",
                          data=dict(thread="w", strand=strand, gen=1)))
        clone_room(home.root, strand)
        prepare_repos(home, strand, "w", [("widget", str(source))], None)
        (home.room(strand) / "port" / "in").mkdir(parents=True)
        if strand in held:
            (home.room(strand) / "port" / "out").mkdir(parents=True, exist_ok=True)
            (home.room(strand) / "port" / "out" / "held").write_text("not drained")
        if days is not None:
            append(home, Fact(kind="released", by="loom:0001", id=f"released:{strand}:1", at=_ago(days),
                              data=dict(thread="w", strand=strand, gen=1, why="done", install="0001")))
            append(home, Fact(kind="port.drained", by="loom:0001", id=f"port.drained:{strand}:1",
                              data=dict(thread="w", strand=strand, gen=1)))
    return source


def test_a_dead_strands_clean_clone_goes_and_self_and_port_stay(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-old", 3), ("0001-dirty", 3), ("0001-young", 1),
                              ("0001-open", None), ("0001-latest", 3)],
             held=("0001-old", "0001-young", "0001-open", "0001-latest"))
    (home.room("0001-dirty") / "widget" / "draft.md").write_text("untracked, only here")
    lines = []
    reaper = reap.Reaper(home, lambda _home, line: lines.append(line))
    reaper.reap()

    old = home.room("0001-old")
    assert not (old / "widget").exists()
    assert (old / "self" / ".git").exists() and (old / "port").is_dir()
    [fact] = [f for f in read_facts(home) if f.kind == "room.reaped"]
    assert fact.id == "room.reaped:rooms/0001-old/widget"
    assert fact.data["what"] == "clone" and fact.data["strand"] == "0001-old" and fact.data["bytes"] > 0
    assert "main" in fact.data["heads"]["."]
    for kept in ("0001-dirty", "0001-young", "0001-open", "0001-latest"):
        assert (home.room(kept) / "widget" / ".git").exists(), kept
    [summary] = [line for line in lines if "clones reaped" in line]
    assert summary.endswith("kept 1 (gen 1 is not released), 1 (it is its thread's latest strand),"
                            " 1 (leftovers in widget), 1 (released less than 48 h ago)")
    # Untracked work is work: the room goes to inbox as one notice, under the same rooms-kept key.
    [notice] = [f for f in read_facts(home) if f.kind == "letter" and "rooms are kept" in str(f.data)]
    assert "0001-dirty" in str(notice.data) and "draft.md" not in str(notice.data)

    # A second pass converges: nothing more goes, nothing is told twice.
    reaper.reap()
    assert len([f for f in read_facts(home) if f.kind == "room.reaped"]) == 1


def test_a_link_into_a_persons_folder_is_never_a_clone_or_loose(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-old", 3), ("0001-latest", 3)], held=("0001-old", "0001-latest"))
    kb = tmp_path / "kb"
    kb.mkdir()
    git(kb, "init", "-q")
    (kb / "notes.md").write_text("his, untracked, nowhere else")
    room = home.room("0001-old")
    (room / "lib").mkdir()
    (room / "lib" / "kb").symlink_to(kb)
    (room / "kb").symlink_to(kb)
    assert reap.clones(room) == [room / "widget"]
    assert reap.loose(room) == []
    assert set(reap.heads(room)) == {"self", "widget"}

    lines = []
    reap.Reaper(home, lambda _home, line: lines.append(line)).reap()
    assert not (room / "widget").exists()
    assert list(_reaped(home)) == ["rooms/0001-old/widget"]
    assert (kb / ".git").is_dir() and (kb / "notes.md").read_text() == "his, untracked, nowhere else"
    assert (room / "lib" / "kb").is_symlink() and (room / "kb").is_symlink()
    assert not [f for f in read_facts(home) if f.kind == "letter" and "rooms are kept" in str(f.data)]


def test_a_clone_fact_left_by_a_crash_mid_delete_is_finished(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-young", 1)], held=("0001-young",))
    clone = home.room("0001-young") / "widget"
    (clone / "only-here.md").write_text("the fact came first; the delete was cut short")
    append(home, Fact(kind="room.reaped", by="loom:0001", id="room.reaped:rooms/0001-young/widget", data={
        "what": "clone", "strand": "0001-young", "path": "rooms/0001-young/widget", "bytes": 1, "heads": {}}))
    reap.Reaper(home, lambda *_: None).reap()
    assert not clone.exists() and (home.room("0001-young") / "self" / ".git").exists()
    assert len(_reaped(home)) == 1


def test_a_process_in_the_room_keeps_its_clone(tmp_path, monkeypatch):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-old", 3), ("0001-latest", 3)], held=("0001-old", "0001-latest"))
    monkeypatch.setattr(reap, "busy", lambda rooms: {"0001-old"})
    reap.Reaper(home, lambda *_: None).reap()
    assert (home.room("0001-old") / "widget" / ".git").exists()
    assert not _reaped(home)


def test_a_settled_threads_room_goes_at_release_and_a_reopen_wakes_it_into_a_fresh_one(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    done = _ended(home, "done", "0001-done", 0)
    young = _ended(home, "young", "0001-young", 0)
    readme = home.thread_dir("done") / "README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled"))
    git(home.root / "self", "add", "threads")
    _commit(home.root / "self", "Settle.\n\nLoom-Label: taint=0; audience=self\n")
    reaper = reap.Reaper(home, lambda *_: None)
    reaper.reap()
    # Settled: no age, and its latest strand is no reason. Open: the day still holds.
    assert not done.exists() and young.exists()

    # A wish reopens it; the next wake leases the same strand into a fresh room at that path.
    append(home, Fact(kind="lease", by="router:0001", id="lease:0001-done:2",
                      data=dict(thread="done", strand="0001-done", gen=2)))
    clone_room(home.root, "0001-done")
    reaper.reap()
    assert (done / "self" / ".git").exists()


def test_a_pass_folds_the_ledger_once_however_many_rooms_it_reads(tmp_path, monkeypatch):
    """A fold per room made the hourly pass take minutes on a big home, and the tick beside it lost its lease."""
    import time
    from brr.loom.runtime import project
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strands = [f"0001-old{i}" for i in range(6)]
    for i, strand in enumerate(strands):
        _ended(home, f"old{i}", strand, 0)
    write_thread(home.root, "live", "---\nid: live\nstatus: open\ntense: plan\n---\n# live", "quit-now", wait="0")
    append(home, Fact(kind="lease", by="router:0001", id="lease:0001-live",
                      data=dict(thread="live", strand="0001-live", gen=1)))
    clone_room(home.root, "0001-live")

    facts, now = read_facts(home), time.time()
    alone = {s: reap.room_kept(home, facts, s, now) for s in [*strands, "0001-live"]}
    assert alone["0001-live"] == "it holds its thread"
    assert set(alone[s] for s in strands) == {"released less than 1 day ago"}

    folds = []
    real = project._fold
    monkeypatch.setattr(project, "_fold", lambda facts: folds.append(1) or real(facts))
    seen = {}
    real_kept = reap.room_kept
    monkeypatch.setattr(reap, "room_kept", lambda home, facts, strand, now, **kw:
                        seen.setdefault(strand, real_kept(home, facts, strand, now, **kw)))
    reap.Reaper(home, lambda *_: None).reap()
    assert seen == alone
    assert len(folds) == 1


def test_loose_scratch_dirs_never_keep_a_room_but_a_loose_file_by_their_name_does(tmp_path):
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _ended(home, "shots", "0001-shots", 8)
    for name in ("shots", "runs", "cache-probes", "scratch", "tmp"):
        (room / name).mkdir()
        (room / name / "a.png").write_text("a run's leftovers")
    assert reap.loose(room) == []
    assert reap.room_kept(home, read_facts(home), "0001-shots", reap.time.time()) == ""
    (room / "notes").write_text("only here")
    assert reap.loose(room) == ["notes"]
    (room / "notes").unlink()
    (room / "runs" / "a.png").unlink()
    (room / "runs").rmdir()
    (room / "runs").write_text("a file, not scratch")
    assert reap.loose(room) == ["runs"]


def test_the_agy_hook_folder_at_the_room_root_is_plumbing_not_a_loose_leftover(tmp_path):
    """A real agy turn on the loaded run rail (s-ae66-egbym0, 08:45Z): agy's launcher writes
    .agents/hooks.json at the room root. Flagged loose it sat in every stop list, and the stop
    never reached the hold for the run in flight."""
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _ended(home, "proof", "0001-agyproof", 8)
    (room / ".agents").mkdir()
    (room / ".agents" / "hooks.json").write_text("{}\n")
    (room / ".claude").mkdir()
    (room / ".claude" / "settings.json").write_text("{}\n")
    assert reap.loose(room) == []
    (room / "stray").write_text("x")
    assert reap.loose(room) == ["stray"]


def test_the_vibe_hook_folder_at_the_room_root_is_plumbing_not_a_loose_leftover(tmp_path):
    """Vibe proof gen 1 (s-ae66-qsdjfr, 15:29Z): the adapter writes .vibe/hooks.toml at the
    room root. Flagged loose it blocked the first two stops (left in room: .vibe) before the
    bare stop reached the hold for the run in flight."""
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _ended(home, "proof", "0001-vibeproof", 8)
    (room / ".vibe").mkdir()
    (room / ".vibe" / "hooks.toml").write_text("\n")
    assert reap.loose(room) == []
    assert reap.left(home, "0001-vibeproof") == []
    (room / "stray").write_text("x")
    assert reap.loose(room) == ["stray"]


def test_a_clone_another_room_borrows_objects_from_goes_only_once_the_borrower_holds_its_own(tmp_path):
    # 2026-10-30: s-ae66-k7xzbz/brnrd was a `git clone --shared` of s-ae66-fko75x/brnrd;
    # reaping fko75x (clean, nothing unpushed) left k7xzbz with bad objects.
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-old", 3), ("0001-latest", 3)], held=("0001-old", "0001-latest"))
    lender = home.room("0001-old") / "widget"
    borrower = home.room("0001-latest") / "borrow"
    git(home.root, "clone", "-q", "--shared", str(lender), str(borrower))
    alternates = borrower / ".git" / "objects" / "info" / "alternates"
    assert str(lender) in alternates.read_text()
    assert reap.borrowers(home, home.room("0001-old")) == [(borrower, [str(lender / ".git" / "objects")])]
    assert reap.borrowers(home, borrower) == []

    lines = []
    reap.Reaper(home, lambda _home, line: lines.append(line)).reap()
    assert not lender.exists()
    assert list(_reaped(home)) == ["rooms/0001-old/widget"]
    assert git(borrower, "fsck", "--connectivity-only", check=False).returncode == 0
    assert not alternates.exists() or str(lender) not in alternates.read_text()
    assert git(borrower, "log", "--oneline", "-1").stdout.strip()
    assert any(line.startswith(f"unlent {lender}") for line in lines)


def test_a_large_tree_is_unlinked_outside_the_loom_process(tmp_path, monkeypatch):
    """In-process rmtree unlinks every file here. The pass's process unlinks none.

    The literal is an empty list, not a fraction of the file count. A child does
    the walk, so this process's CPU (what the gauge reads) does not include it.
    """
    import os
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    room = _ended(home, "fat", "0001-fat", 8)
    bulk = room / "bulk"
    files = 0
    for i in range(8):
        directory = bulk / str(i)
        directory.mkdir(parents=True)
        for j in range(40):
            (directory / str(j)).write_text("x")
            files += 1
    assert files == 320
    unlinks = []
    real = os.unlink

    def counted(path, *args, dir_fd=None, **kwargs):
        # rmtree's fd walk passes the bare name with dir_fd; a path walk passes the full path.
        if dir_fd is not None or os.fsdecode(path).startswith(str(bulk)):
            unlinks.append(os.fsdecode(path))
        return real(path, *args, dir_fd=dir_fd, **kwargs)

    monkeypatch.setattr(os, "unlink", counted)
    lines = []
    reap.Reaper(home, lambda _home, line: lines.append(line))._remove(bulk, "clone", room.name)
    assert not bulk.exists()
    assert unlinks == []
    assert any(line.startswith("reaped clone ") for line in lines)
    assert _reaped(home)["rooms/0001-fat/bulk"].data["bytes"] > 0


def test_judging_clones_folds_the_pass_ledger_once(tmp_path, monkeypatch):
    """A clone's leftovers used to read the ledger and fold it again.

    The literals are 2 folds (the pass, then the rooms-kept notice, which
    re-reads after room.reaped facts were appended) and no read of the ledger
    from leftovers itself. On the in-process pass this fixture folds 12 times.
    """
    from brr.loom.runtime import leftovers as leftovers_mod
    from brr.loom.runtime import project
    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    _project(tmp_path, home, [("0001-a", 3), ("0001-b", 3), ("0001-c", 3),
                              ("0001-dirty", 8), ("0001-latest", 3)],
             held=("0001-a", "0001-b", "0001-c", "0001-latest"))
    dirty = home.room("0001-dirty") / "widget"
    (dirty / "draft.md").write_text("only here")
    folds, reads = [], []
    real_fold, real_read = project._fold, leftovers_mod.read_kinds

    def counted_fold(facts):
        folds.append(1)
        return real_fold(facts)

    def counted_read(asked, *args, **kwargs):
        reads.append(1)
        return real_read(asked, *args, **kwargs)

    monkeypatch.setattr(project, "_fold", counted_fold)
    monkeypatch.setattr(leftovers_mod, "read_kinds", counted_read)
    reap.Reaper(home, lambda *_: None).reap()
    assert len(folds) == 2
    assert reads == []
    assert (dirty / "draft.md").read_text() == "only here"
    for strand in ("0001-a", "0001-b", "0001-c"):
        assert not (home.room(strand) / "widget").exists(), strand
    assert (home.room("0001-latest") / "widget" / ".git").exists()


def test_detached_run_keeps_released_room(tmp_path):
    import subprocess
    import sys

    home = Home(tmp_path / "home", install="0001")
    init_self(home.root, person="test")
    strand = "0001-detached"
    _ended(home, "detached", strand, days=2)
    facts = read_facts(home)
    now = reap.time.time()
    assert reap.room_kept(home, facts, strand, now, force=True) == ""

    rid = "r-abcdefghij"
    job = home.root / "loom" / "jobs" / rid
    job.mkdir(parents=True)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                            start_new_session=True)
    try:
        (job / "run.json").write_text(json.dumps({
            "id": rid, "strand": strand, "pid": proc.pid, "exit": str(job / "exit"),
        }))
        assert reap.room_kept(home, facts, strand, now, force=True) == "a detached run holds it"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    (job / "exit").write_text("0\n")
    assert reap.room_kept(home, facts, strand, now, force=True) == ""
