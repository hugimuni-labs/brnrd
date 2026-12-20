"""The run rail: brnrd runtime run starts detached and stop is the wait.

Covers the durable record, the four-run default, batched post reports, the
Stop hold on a run ending, the loom's wake for a dead body, and dropped
responses never consuming a completion.
"""

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from brr.loom.runtime import jack, jobs, runs
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.port import render_boundary

from _step import wait_until
from test_jack import _hook_rows, _pre, _ran
from test_wishes import command, ledger  # noqa: F401 (fixture)


def _kill(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, TypeError, ValueError):
        pass


def _seat(home, seat, monkeypatch):
    monkeypatch.setenv("BRNRD_THREAD", "work")
    monkeypatch.delenv("BRNRD_BODY_SHELL", raising=False)
    monkeypatch.delenv("BRNRD_BODY_JACK", raising=False)
    (Path(seat) / "port" / "in").mkdir(parents=True, exist_ok=True)
    return Path(seat)


def _parse(out):
    return dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)


def _wait_result(home, rid, timeout=10):
    meta = runs.read_meta(home, rid)
    wait_until(lambda: runs.result(home, meta) is not None, timeout, f"run {rid} did not end")
    return meta, runs.result(home, meta)


def test_run_starts_detached_records_the_run_and_reports_its_exit(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('hello run', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "sys.exit(5)\n")
    out = command(home, seat, "run", "--name", "demo", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    assert rid.startswith("r-")
    assert info["log"] == str(Path(info["log"])) and Path(info["log"]).is_file()
    assert info["exit"] == str(Path(info["exit"]))
    [fact] = [f for f in read_facts(home) if f.kind == "run"]
    assert fact.id == f"run:{rid}" and fact.by == f"strand:{seat.name}"
    assert fact.data["thread"] == "work" and fact.data["pid"] == pid
    assert fact.data["name"] == "demo"
    assert fact.data.get("identity") and runs.read_meta(home, rid).get("identity") == fact.data["identity"]
    assert os.getsid(pid) == pid, "the run is not in its own session"
    try:
        wait_until(lambda: "hello run" in Path(info["log"]).read_text(), 10, "no output")
        meta = runs.read_meta(home, rid)
        assert runs.result(home, meta) is None, "a running run has no result"
        release.touch()
        meta, res = _wait_result(home, rid)
        assert res["code"] == 5 and res["tail"][-1] == "hello run"
        assert res["log"] == info["log"]
    finally:
        _kill(pid)


def test_four_runs_are_the_default_and_a_fifth_is_refused(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.05)\n")
    pids = []
    try:
        for n in range(4):
            out = command(home, seat, "run", "--name", f"r{n}", "--",
                          sys.executable, "-c", script, str(release))
            pids.append(int(_parse(out)["pid"]))
        err = command(home, seat, "run", "--", sys.executable, "-c", script, str(release), ok=False)
        assert "at most 4 runs in flight" in err and "run_limit" in err
        listed = command(home, seat, "run", "--list")
        assert listed.count("running") == 4
    finally:
        release.touch()
        for pid in pids:
            _kill(pid)


def test_post_reports_ended_runs_batched_once_with_five_tail_lines(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = ("import sys\n"
              "print('\\n'.join(f'line {i}' for i in range(8)), flush=True)\n"
              "sys.exit(2)\n")
    ids = []
    pids = []
    try:
        for name in ("first", "second"):
            out = command(home, seat, "run", "--name", name, "--", sys.executable, "-c", script)
            info = _parse(out)
            ids.append(info["run"].strip())
            pids.append(int(info["pid"]))
        for rid in ids:
            _wait_result(home, rid)
        said = json.loads(jack.execute("post", seat, "{}"))["hookSpecificOutput"]["additionalContext"]
        assert "runs ended:" in said
        assert said.count("ended: exit 2") == 2, "both ends arrive in one batched report"
        for rid in ids:
            assert f"run {rid} ended: exit 2 at " in said
        assert "line 3" in said and "line 7" in said
        assert "line 0" not in said, "only the last five lines are reported"
        assert str(home.root / "loom" / "jobs") in said
        for rid in ids:
            assert runs.delivered(home, runs.read_meta(home, rid)), "a shown post with no scroll counts delivered"
        assert jack.execute("post", seat, "{}") == ""
    finally:
        for pid in pids:
            _kill(pid)


def test_stop_with_a_run_in_flight_holds_and_returns_when_it_ends(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('working', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print('done line', flush=True)\n"
              "sys.exit(3)\n")
    out = command(home, seat, "run", "--name", "held", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    box = {}
    try:
        thread = threading.Thread(target=lambda: box.setdefault("out", jack.execute("stop", seat, "{}")))
        thread.start()
        time.sleep(0.4)
        assert thread.is_alive(), "the stop returned while the run was still in flight"
        release.touch()
        thread.join(10)
        assert not thread.is_alive()
        payload = json.loads(box["out"])
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 3" in payload["reason"]
        assert "done line" in payload["reason"]
        meta = runs.read_meta(home, rid)
        assert not runs.delivered(home, meta), "a stop block waits for its turn to be accepted"
        # A following tool call is proof the model read the block: delivered, not repeated.
        jack.execute("pre", seat, "{}")
        assert runs.delivered(home, meta)
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
        assert jack.execute("stop", seat, json.dumps({"stop_hook_active": True})) == ""
    finally:
        _kill(pid)


def test_a_dead_body_is_woken_once_by_the_observer_for_an_ended_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('observer tail', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "sys.exit(4)\n")
    out = command(home, seat, "run", "--name", "seen", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        # While the body is alive, a live hook reports; the observer records the end only.
        monkeypatch.setattr(runs, "_live_body", lambda *args: True)
        release.touch()
        _wait_result(home, rid)
        runs.observe(home, read_facts(home), True)
        facts = read_facts(home)
        assert any(f.kind == "run.ended" and f.data["run"] == rid and f.data["code"] == 4 for f in facts)
        assert not runs.delivered(home, meta)
        assert not [f for f in facts if f.kind == "letter" and "run " + rid in f.data.get("body", "")]
        # The body is gone: one notice to the thread carries the result and marks it delivered.
        monkeypatch.setattr(runs, "_live_body", lambda *args: False)
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(notices) == 1
        assert f"run {rid} ended: exit 4" in notices[0].data["body"]
        assert "observer tail" in notices[0].data["body"]
        assert notices[0].data["to"] == "thread:work"
        assert runs.delivered(home, meta)
        runs.observe(home, read_facts(home), True)
        again = [f for f in read_facts(home) if f.kind == "letter"
                 and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(again) == 1, "the notice id derives from the run: one letter per completion"
    finally:
        _kill(pid)


def test_deadline_ends_the_turn_and_a_later_end_still_wakes(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.15")
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print('after deadline', flush=True)\n"
              "sys.exit(6)\n")
    out = command(home, seat, "run", "--name", "late", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        held = jack.execute("stop", seat, "{}")
        assert held == "", "the hook deadline ends the turn instead of blocking"
        release.touch()
        _wait_result(home, rid)
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(notices) == 1
        assert "run " + rid + " ended: exit 6" in notices[0].data["body"]
        assert runs.delivered(home, runs.read_meta(home, rid))
    finally:
        _kill(pid)


def test_a_completion_racing_the_transition_to_rest_is_never_lost(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.06")
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)\n"
              "print('raced', flush=True)\n"
              "sys.exit(7)\n")
    out = command(home, seat, "run", "--name", "racer", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    box = {}
    try:
        thread = threading.Thread(target=lambda: box.setdefault("out", jack.execute("stop", seat, "{}")))
        thread.start()
        time.sleep(0.02)
        release.touch()
        thread.join(10)
        # Either the hook caught the end in its block, or its deadline ended the turn first.
        if box.get("out"):
            assert json.loads(box["out"])["decision"] == "block"
            assert f"run {rid} ended: exit 7" in json.loads(box["out"])["reason"]
        _wait_result(home, rid)
        # No confirmation came back from the session: the observer takes the completion and wakes.
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(notices) == 1 and "raced" in notices[0].data["body"]
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_a_dropped_post_does_not_consume_the_result(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = "print('dropped line', flush=True)\nsys.exit(1)\n"
    out = command(home, seat, "run", "--name", "dropped", "--", sys.executable, "-c", script)
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    call = {"tool_name": "Bash", "tool_use_id": "t1", "transcript_path": str(transcript)}
    try:
        _wait_result(home, rid)
        first = json.loads(jack.execute("post", seat, json.dumps(call)))["hookSpecificOutput"]["additionalContext"]
        assert f"run {rid} ended: exit 1" in first
        assert not runs.delivered(home, meta), "an unconfirmed post does not consume the result"
        _hook_rows(transcript, _pre("t1"), _ran("t1"), {"type": "attachment", "attachment": {
            "type": "hook_cancelled", "toolUseID": "t1", "hookEvent": "PostToolUseFailure"}})
        second = json.loads(jack.execute("post", seat, json.dumps(dict(call, tool_use_id="t2"))))
        again = second["hookSpecificOutput"]["additionalContext"]
        assert f"run {rid} ended: exit 1" in again, "a dropped post is reported again"
        assert not runs.delivered(home, meta)
        _hook_rows(transcript, {"type": "attachment", "attachment": {
            "type": "hook_additional_context", "toolUseID": "t2", "hookEvent": "PostToolUse",
            "content": [again]}})
        assert jack.execute("post", seat, json.dumps(dict(call, tool_use_id="t3"))) == ""
        assert runs.delivered(home, meta), "a confirmed post delivers once"
    finally:
        _kill(pid)


def test_a_dropped_stop_block_leaves_the_result_for_the_observer(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = "import sys\nprint('stop dropped', flush=True)\nsys.exit(8)\n"
    out = command(home, seat, "run", "--name", "drop-stop", "--", sys.executable, "-c", script)
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        payload = json.loads(jack.execute("stop", seat, "{}"))
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 8" in payload["reason"]
        assert not runs.delivered(home, meta), "returning a block does not consume the result"
        # The engine dropped that block and the body died: the observer wakes with the result.
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(notices) == 1 and "stop dropped" in notices[0].data["body"]
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_the_boundary_lists_runs_in_flight_and_a_post_does_not_repeat_the_line(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.05)\n")
    out = command(home, seat, "run", "--name", "boundary-run", "--",
                  sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        lines = runs.in_flight_lines(home, read_facts(home), "work")
        assert any(rid in row and "boundary-run" in row for row in lines)
        boundary = render_boundary(seat.name, 1, "work", [], set(), {}, runs=lines)
        assert "runs: " in boundary and rid in boundary
        (seat / "port" / "in" / "boundary.md").write_text(boundary)
        wake = jack.execute("start", seat, "{}")
        assert "runs: " in wake and rid in wake
        assert jack.execute("post", seat, "{}") == "", "the runs line is not news"
    finally:
        release.touch()
        _kill(pid)


def test_two_clients_racing_for_one_run_slot_start_only_one(ledger, tmp_path, monkeypatch):
    from brr.loom.runtime.config import load_config
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    config = home.root / "loom" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    with config.open("a") as handle:
        handle.write("\nrun_limit = 1\n")
    assert load_config(home.root).run_limit == 1
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('started', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n")
    root = Path(__file__).resolve().parents[2]
    args = [sys.executable, "-m", "brr.loom.runtime", "run", "--room", str(seat), "--name", "race",
            "--", sys.executable, "-c", script, str(release)]
    barrier = threading.Barrier(2)
    results = [None, None]

    def go(index):
        barrier.wait()
        results[index] = subprocess.run(args, capture_output=True, text=True,
                                        env=os.environ.copy(), cwd=str(root))

    threads = [threading.Thread(target=go, args=(index,)) for index in range(2)]
    pid = None
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        wins = [r for r in results if r is not None and r.returncode == 0]
        losses = [r for r in results if r is not None and r.returncode != 0]
        assert len(wins) == 1, [(r.returncode, r.stdout, r.stderr) for r in results]
        assert len(losses) == 1
        assert "at most 1 runs in flight" in losses[0].stderr + losses[0].stdout
        info = _parse(wins[0].stdout)
        rid, pid = info["run"].strip(), int(info["pid"])
        wait_until(lambda: "started" in Path(info["log"]).read_text(), 10, "winner did not run")
        facts = [f for f in read_facts(home) if f.kind == "run"]
        assert len(facts) == 1 and facts[0].data["id"] == rid
    finally:
        release.touch()
        if pid is not None:
            _kill(pid)


def test_one_winner_across_observer_and_hook_on_a_stale_claim(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "stale", "--",
                  sys.executable, "-c", "print('done', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    claim_path = runs.folder(home, rid) / "claim"
    delivered = runs.folder(home, rid) / "delivered"
    monkeypatch.setattr(runs, "claim_body_alive", lambda home_, claim: claim.get("strand") == "s-live")
    try:
        for _ in range(5):
            claim_path.write_text(json.dumps({"by": "hook", "strand": "s-dead", "gen": 1, "at": 0}) + "\n")
            delivered.unlink(missing_ok=True)
            barrier = threading.Barrier(2)
            got = {}

            def hook():
                barrier.wait()
                got["hook"] = runs.claim_hook(home, meta, "s-live", 7)

            def notice():
                barrier.wait()
                got["notice"] = runs.claim_notice(home, meta)

            threads = [threading.Thread(target=hook), threading.Thread(target=notice)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
            winners = [who for who, verdict in got.items() if verdict == "new"]
            assert len(winners) == 1, got
            assert all(verdict in {"new", "same", "notice", "busy", "done"} for verdict in got.values())
    finally:
        _kill(pid)


def test_a_failed_claim_write_never_reports_ownership(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "failwrite", "--",
                  sys.executable, "-c", "print('x', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        claim_path = runs.folder(home, rid) / "claim"
        with monkeypatch.context() as patch:
            def broken(*args, **kwargs):
                raise OSError("disk full")

            patch.setattr(runs, "_write_claim", broken)
            assert runs.claim_hook(home, meta, seat.name, 1) == "busy"
            assert runs.claim_notice(home, meta) == "busy"
        assert not claim_path.exists(), "a failed create leaves no claim behind"
        assert runs.claim_hook(home, meta, seat.name, 1) == "new", "a failed write can be retried"
        claim_path.unlink()
        stale = json.dumps({"by": "hook", "strand": "s-dead", "gen": 1, "at": 0}) + "\n"
        claim_path.write_text(stale)
        with monkeypatch.context() as patch:
            def broken_replace(*args, **kwargs):
                raise OSError("read-only")

            patch.setattr(runs, "_replace_claim", broken_replace)
            assert runs.claim_notice(home, meta) == "busy"
            assert runs.claim_hook(home, meta, seat.name, 1) == "busy"
        assert claim_path.read_text() == stale, "a failed takeover leaves the stale claim"
    finally:
        _kill(pid)


def test_a_precreated_run_folder_is_not_deleted(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    folder = home.root / "loom" / "jobs" / "r-abcdef1234"
    folder.mkdir(parents=True)
    (folder / "output.log").write_text("prior content\n")
    monkeypatch.setattr(runs, "mint", lambda n: "abcdef1234")
    code = runs.main(["--room", str(seat), "--", sys.executable, "-c", "pass"])
    assert code == 1
    assert (folder / "output.log").read_text() == "prior content\n", "an existing folder was removed"
    assert not [f for f in read_facts(home) if f.kind == "run"]


def test_cleanup_keeps_a_folder_whose_run_fact_was_already_durable(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    real_append = runs.append

    def append_then_fail(home_, fact):
        real_append(home_, fact)
        raise OSError("failed after the durable append")

    monkeypatch.setattr(runs, "mint", lambda n: "fedcba9876")
    monkeypatch.setattr(runs, "append", append_then_fail)
    code = runs.main(["--room", str(seat), "--", sys.executable, "-c", "pass"])
    assert code == 1
    facts = [f for f in read_facts(home) if f.kind == "run" and f.data["id"] == "r-fedcba9876"]
    assert len(facts) == 1
    folder = home.root / "loom" / "jobs" / "r-fedcba9876"
    assert folder.is_dir() and (folder / "run.json").is_file(), "a durable record's folder was removed"


def test_an_unreadable_claim_is_busy_and_is_never_replaced(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "unreadable", "--",
                  sys.executable, "-c", "print('x', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        assert runs.claim_hook(home, meta, "first", 1) == "new"
        claim_path = runs.folder(home, rid) / "claim"
        before = claim_path.read_bytes()
        real_read_text = Path.read_text

        def guarded(path, *args, **kwargs):
            if Path(path) == claim_path:
                raise OSError("unreadable claim")
            return real_read_text(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_text", guarded)
            assert runs.claim_notice(home, meta) == "busy"
            assert runs.claim_hook(home, meta, "second", 2) == "busy"
        assert claim_path.read_bytes() == before, "an unreadable claim was replaced"
        claim_path.write_text("{")
        assert runs.claim_notice(home, meta) == "busy"
        assert claim_path.read_text() == "{", "a malformed claim was replaced"
    finally:
        _kill(pid)


def test_a_held_claim_lock_never_blocks_a_hook_or_the_loom_tick(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "locked", "--",
                  sys.executable, "-c", "print('locked', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    monkeypatch.setattr(runs, "_live_body", lambda *args: False)
    facts = read_facts(home)
    lock = (runs.folder(home, rid) / "claim.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX)
    box = {}
    threads = [
        threading.Thread(target=lambda: box.setdefault("hook", runs.claim_hook(home, meta, seat.name, 1))),
        threading.Thread(target=lambda: box.setdefault("tick", runs.observe(home, facts, True))),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2)
        assert not threads[0].is_alive(), "a stop hook waited on a held claim lock"
        assert not threads[1].is_alive(), "the loom tick waited on a held claim lock"
        assert box["hook"] == "busy"
        assert not runs.delivered(home, meta)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
        for thread in threads:
            thread.join(5)
    _kill(pid)


def test_observe_skips_opening_files_of_a_delivered_ended_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "delivered", "--",
                  sys.executable, "-c", "print('done', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        monkeypatch.setattr(runs, "_live_body", lambda *args: False)
        runs.observe(home, read_facts(home), True)
        assert runs.delivered(home, meta)
        calls = []
        real_meta, real_result = runs.read_meta, runs.result

        def watched_meta(*args):
            calls.append("meta")
            return real_meta(*args)

        def watched_result(*args):
            calls.append("result")
            return real_result(*args)

        monkeypatch.setattr(runs, "read_meta", watched_meta)
        monkeypatch.setattr(runs, "result", watched_result)
        runs.observe(home, read_facts(home), True)
        assert calls == [], "a delivered ended run still opened its metadata, marker or log"
    finally:
        _kill(pid)


def test_tail_read_is_bounded_to_the_measured_size(tmp_path, monkeypatch):
    log = tmp_path / "output.log"
    before = b"before growth\n"
    size = runs.TAIL_BYTES + 4096
    first = b"c" * (size - len(before) - 1) + b"\n" + before
    log.write_bytes(first + b"grown after measure\n")
    real_stat = Path.stat

    class Measured:
        st_size = size

    def stat(path, *args, **kwargs):
        if path == log:
            return Measured()
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    lines = runs.tail_lines(log, 5)
    assert lines[-1] == "before growth"
    assert "grown after measure" not in lines


def test_a_failed_death_marker_reads_as_125_and_does_not_escape(ledger, monkeypatch):
    home, seat = ledger
    folder = home.root / "loom" / "jobs" / "r-deadbeef"
    folder.mkdir(parents=True)
    dead = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    dead.wait(10)
    meta = {"id": "r-deadbeef", "pid": dead.pid, "exit": str(folder / "exit"),
            "log": str(folder / "output.log")}

    def broken(path):
        raise OSError("read-only")

    monkeypatch.setattr(jobs, "mark_death", broken)
    res = runs.result(home, meta)
    assert res is not None and res["code"] == 125


def test_one_runs_error_does_not_stop_the_observers_other_runs(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = "print('ended', flush=True)\n"
    ids, pids = [], []
    try:
        for name in ("broken", "healthy"):
            info = _parse(command(home, seat, "run", "--name", name, "--", sys.executable, "-c", script))
            ids.append(info["run"].strip())
            pids.append(int(info["pid"]))
        for rid in ids:
            _wait_result(home, rid)
        broken_id, healthy_id = ids
        broken_meta = runs.read_meta(home, broken_id)
        healthy_meta = runs.read_meta(home, healthy_id)
        real_result = runs.result

        def flaky(home_, meta):
            if meta.get("id") == broken_id:
                raise OSError("boom")
            return real_result(home_, meta)

        monkeypatch.setattr(runs, "result", flaky)
        monkeypatch.setattr(runs, "_live_body", lambda *args: False)
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and healthy_id in f.data.get("body", "")]
        assert len(notices) == 1, "one run's I/O error skipped the runs after it"
        assert runs.delivered(home, healthy_meta)
        assert not runs.delivered(home, broken_meta)
    finally:
        for pid in pids:
            _kill(pid)


def test_a_run_report_error_at_post_does_not_raise_or_lose_other_runs(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = "print('reported', flush=True)\n"
    ids, pids = [], []
    try:
        for name in ("first", "second"):
            info = _parse(command(home, seat, "run", "--name", name, "--", sys.executable, "-c", script))
            ids.append(info["run"].strip())
            pids.append(int(info["pid"]))
        for rid in ids:
            _wait_result(home, rid)
        bad_id, good_id = ids
        real_claim = runs.claim_hook

        def flaky(home_, meta, strand, gen):
            if meta.get("id") == bad_id:
                raise OSError("boom")
            return real_claim(home_, meta, strand, gen)

        monkeypatch.setattr(runs, "claim_hook", flaky)
        out = jack.execute("post", seat, "{}")
        assert f"run {good_id} ended" in out, "one run's claim error lost the rest of the post report"

        monkeypatch.setattr(runs, "claim_hook", real_claim)

        def broken_ready(*args, **kwargs):
            raise OSError("whole report unreadable")

        monkeypatch.setattr(runs, "ready", broken_ready)
        assert isinstance(jack.execute("post", seat, "{}"), str), "a report error escaped the post hook"
    finally:
        for pid in pids:
            _kill(pid)


def test_a_successor_generation_takes_a_previous_generations_claim(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    boundary = render_boundary(seat.name, 2, "work", [], set(), {})
    (seat / "port" / "in" / "boundary.md").write_text(boundary)
    out = command(home, seat, "run", "--name", "succession", "--",
                  sys.executable, "-c", "print('ok', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    assert runs.claim_hook(home, meta, seat.name, 1) == "new"
    body = os.open(seat / ".body", os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(body, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert not runs.claim_body_alive(home, runs.read_claim(home, meta)), (
            "a claim from generation 1 read as live while generation 2 holds the room")
        reported = jack.execute("post", seat, "{}")
        assert f"run {rid} ended: exit 0" in reported, "the successor generation could not take the result"
        claim = runs.read_claim(home, meta)
        assert claim.get("strand") == seat.name and claim.get("gen") == 2
        assert runs.claim_body_alive(home, claim), "the live generation's own claim should read as alive"
    finally:
        os.close(body)
        _kill(pid)


def test_two_same_generation_hooks_do_not_both_report_one_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "once", "--",
                  sys.executable, "-c", "print('once', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        _wait_result(home, rid)
        real_claim = runs.claim_hook
        calls = []

        def slow_claim(*args):
            calls.append(args[1]["id"])
            time.sleep(0.1)
            return real_claim(*args)

        monkeypatch.setattr(runs, "claim_hook", slow_claim)
        barrier = threading.Barrier(2)
        outputs = [None, None]

        def go(index):
            barrier.wait()
            outputs[index] = jack.execute("post", seat, "{}")

        threads = [threading.Thread(target=go, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        assert len(calls) == 1, calls
        assert sum(f"run {rid} ended" in (out or "") for out in outputs) == 1, outputs
    finally:
        _kill(pid)


def test_a_reused_pgid_never_reads_as_running_and_stop_never_signals_a_stranger(
        ledger, tmp_path, monkeypatch, capsys):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    try:
        real_ident = jobs.identity(decoy.pid)
        assert real_ident, "the start identity must be readable without a subprocess"
        assert jobs.alive(decoy.pid, real_ident)
        # Give the pid the identity a reused number would carry now.
        monkeypatch.setattr(jobs, "identity",
                            lambda pid: "now-other-run" if pid == decoy.pid else "", raising=False)
        assert jobs.alive(decoy.pid, "now-other-run")
        assert not jobs.alive(decoy.pid, "when-this-run-started")
        folder = home.root / "loom" / "jobs" / "r-reeeeeee"
        folder.mkdir(parents=True)
        (folder / "output.log").write_text("")
        meta = {"id": "r-reeeeeee", "name": "reused", "command": "sleep 60", "thread": "work",
                "strand": seat.name, "by": f"strand:{seat.name}", "install": home.install_id(),
                "log": str(folder / "output.log"), "exit": str(folder / "exit"),
                "started": runs._now(), "pid": decoy.pid, "identity": "when-this-run-started"}
        (folder / "run.json").write_text(json.dumps(meta, sort_keys=True) + "\n")
        res = runs.result(home, meta)
        assert res is not None and res["code"] == 125, "a reused pid read as the run still running"
        assert runs.main(["--room", str(seat), "--stop", "r-reeeeeee"]) == 0
        assert "already ended" in capsys.readouterr().out
        assert decoy.poll() is None, "stop signalled a process this run did not start"
    finally:
        try:
            os.killpg(decoy.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        decoy.wait(5)


def test_stop_observes_exit_and_kills_a_term_ignoring_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    script = ("import signal, time\n"
              "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
              "print('ignoring term', flush=True)\n"
              "time.sleep(60)\n")
    out = command(home, seat, "run", "--name", "stubborn", "--", sys.executable, "-c", script)
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        wait_until(lambda: "ignoring term" in Path(info["log"]).read_text(), 10, "run did not start")
        started = time.monotonic()
        stopped = command(home, seat, "run", "--stop", rid)
        elapsed = time.monotonic() - started
        assert stopped == f"stopped {rid}: exit 125", stopped
        assert elapsed >= 1.5, "stop did not wait before forcing the term-ignoring run"
        meta = runs.read_meta(home, rid)
        res = runs.result(home, meta)
        assert res is not None and res["code"] == 125
        assert not jobs.alive(pid, meta.get("identity"))
    finally:
        _kill(pid)


def test_unrelated_transcript_growth_does_not_consume_a_stop_blocks_run(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    out = command(home, seat, "run", "--name", "scroll", "--",
                  sys.executable, "-c", "print('scroll result', flush=True)\n")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    try:
        _wait_result(home, rid)
        transcript.write_text(json.dumps({"type": "user", "message": {"content": [
            {"type": "text", "text": f"an earlier mention of run {rid}"}]}}) + "\n")
        first = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert first["decision"] == "block"
        assert f"run {rid} ended: exit 0" in first["reason"]
        assert not runs.delivered(home, meta)
        # An unrelated row grows the scroll without carrying the block: not acceptance.
        _hook_rows(transcript, {"type": "system", "subtype": "unrelated", "note": "no run here"})
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.1")
        second = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in second["reason"], (
            "unrelated transcript growth consumed the only run result")
        assert not runs.delivered(home, meta)
        # The row that carries the block reason is proof the model read it.
        _hook_rows(transcript, {"type": "user", "message": {"content": [
            {"type": "text", "text": second["reason"]}]}})
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
        third = jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript),
                                                       "stop_hook_active": True}))
        assert third == ""
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)
