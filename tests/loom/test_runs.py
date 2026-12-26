"""The run rail: brnrd runtime run starts detached and stop is the wait.

Covers the durable record, the four-run default, batched post reports, the
Stop hold on a run ending, the loom's wake for a dead body, and dropped
responses never consuming a completion.
"""

import errno
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from brr.loom.runtime import jack, jobs, runs
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.port import render_boundary

from _step import wait_until
from test_jack import _hook_rows, _letter, _pre, _ran, _reply, _thought, _write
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


def _holding(seat, stopper, limit=60):
    """True once the stop running in ``stopper`` holds, False when it returned instead.

    The stop writes ``held_at`` as it starts to hold, after it has asked whether a run is in
    flight. A run released sooner has ended before that look, and the stop holds on nothing."""
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if jack._state(Path(seat)).get("held_at"):
            return True
        if not stopper.is_alive():
            return False
        time.sleep(0.02)
    raise AssertionError("the stop neither held nor returned")


def _parse(out):
    return dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)


def _stop_feedback(transcript: Path, reason: str) -> None:
    _hook_rows(transcript, {"type": "attachment", "attachment": {
        "type": "hook_blocking_error", "hookName": "Stop", "toolUseID": "stop-1",
        "hookEvent": "Stop", "blockingError": {"blockingError": reason}}})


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
        assert _holding(seat, thread), "the stop returned while the run was still in flight"
        release.touch()
        thread.join(60)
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


def test_stop_with_a_letter_owed_and_a_run_in_flight_names_the_run_then_holds_after_the_reply(
        ledger, tmp_path, monkeypatch):
    """A stop that blocks on an owed letter returns at once and names the run it
    leaves going; once the letter is answered, the same run holds the stop and
    its end is reported (the nothing-owed case above, through a reply)."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    _write(seat, [_letter()])
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('working', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print('done line', flush=True)\n"
              "sys.exit(3)\n")
    out = command(home, seat, "run", "--name", "held", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        first = json.loads(jack.execute("stop", seat, "{}"))
        assert first["decision"] == "block"
        reason = first["reason"]
        assert "send --re p-test/abcde" in reason
        assert "runs in flight:" in reason
        assert f"run {rid} · held · started " in reason
        assert "Answer the letter first; the run's end will be delivered when it finishes." in reason
        meta = runs.read_meta(home, rid)
        assert runs.result(home, meta) is None, "the block waited on the run instead of returning at once"
        assert not runs.delivered(home, meta), "naming an in-flight run never claims its end"
        _reply(seat, "p-test/abcde")
        box = {}
        thread = threading.Thread(target=lambda: box.setdefault("out", jack.execute("stop", seat, "{}")))
        thread.start()
        assert _holding(seat, thread), "the stop returned while the run was still in flight"
        release.touch()
        thread.join(60)
        assert not thread.is_alive()
        held = json.loads(box["out"])
        assert held["decision"] == "block"
        assert f"run {rid} ended: exit 3" in held["reason"]
        assert "done line" in held["reason"]
        assert "runs in flight:" not in held["reason"], "an ended run is reported, not named in flight"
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
            assert runs.claim_hook(home, meta, seat.name, 1) == "error"
            assert runs.claim_notice(home, meta) == "error"
        assert not claim_path.exists(), "a failed create leaves no claim behind"
        assert runs.claim_hook(home, meta, seat.name, 1) == "new", "a failed write can be retried"
        claim_path.unlink()
        stale = json.dumps({"by": "hook", "strand": "s-dead", "gen": 1, "at": 0}) + "\n"
        claim_path.write_text(stale)
        with monkeypatch.context() as patch:
            def broken_replace(*args, **kwargs):
                raise OSError("read-only")

            patch.setattr(runs, "_replace_claim", broken_replace)
            assert runs.claim_notice(home, meta) == "error"
            assert runs.claim_hook(home, meta, seat.name, 1) == "error"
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
            thread.join(30)
        assert not threads[0].is_alive(), "a stop hook waited on a held claim lock"
        assert not threads[1].is_alive(), "the loom tick waited on a held claim lock"
        assert box["hook"] == "busy"
        assert not runs.delivered(home, meta)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
        for thread in threads:
            thread.join(30)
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
        decoy.wait(30)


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
        _stop_feedback(transcript, second["reason"])
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
        third = jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript),
                                                       "stop_hook_active": True}))
        assert third == ""
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_a_missing_transcript_after_rotation_never_confirms_the_stop_block(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "rotated", "--",
                          sys.executable, "-c", "print('rotated', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    try:
        _wait_result(home, rid)
        first = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert first["decision"] == "block" and f"run {rid} ended: exit 0" in first["reason"]
        assert not runs.delivered(home, meta)
        transcript.rename(tmp_path / "moved.jsonl")
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.1")
        second = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert second.get("decision") == "block"
        assert f"run {rid} ended: exit 0" in second["reason"], "a missing transcript confirmed the block"
        assert not runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_a_replaced_transcript_at_the_same_path_never_confirms_the_stop_block(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "replaced", "--",
                          sys.executable, "-c", "print('replaced', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("earlier scroll content\n")
    try:
        _wait_result(home, rid)
        first = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert first["decision"] == "block" and f"run {rid} ended: exit 0" in first["reason"]
        assert not runs.delivered(home, meta)
        old_inode = transcript.stat().st_ino
        replacement = tmp_path / "replacement.jsonl"
        replacement.write_text("earlier scroll content\n")
        _stop_feedback(replacement, first["reason"])
        os.replace(replacement, transcript)
        assert transcript.stat().st_ino != old_inode
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.1")
        second = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in second["reason"], (
            "a replacement transcript at the same path confirmed the block")
        assert not runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_pre_and_post_require_transcript_evidence_for_a_stop_block(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "evidence", "--",
                          sys.executable, "-c", "print('evidence', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    try:
        _wait_result(home, rid)
        first = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert first["decision"] == "block" and f"run {rid} ended: exit 0" in first["reason"]
        _hook_rows(transcript, {"type": "system", "subtype": "unrelated", "note": "no block here"})
        call = {"tool_name": "Bash", "tool_use_id": "u1", "transcript_path": str(transcript),
                "tool_input": {"command": "ls"}}
        jack.execute("pre", seat, json.dumps(call))
        assert not runs.delivered(home, meta), (
            "a pre hook confirmed a stop block that is not in the scroll")
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.1")
        second = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in second["reason"]
        _stop_feedback(transcript, second["reason"])
        jack.execute("pre", seat, json.dumps(dict(call, tool_use_id="u2")))
        assert runs.delivered(home, meta), "a pre hook with the block in the scroll did not confirm"
    finally:
        _kill(pid)


def test_a_stale_generations_stop_block_never_confirms_a_successors_run(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    (seat / "port" / "in" / "boundary.md").write_text(
        render_boundary(seat.name, 1, "work", [], set(), {}))
    info = _parse(command(home, seat, "run", "--name", "staleblock", "--",
                          sys.executable, "-c", "print('stale block', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    transcript = tmp_path / "scroll.jsonl"
    transcript.write_text("")
    try:
        _wait_result(home, rid)
        first = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in first["reason"]
        _stop_feedback(transcript, first["reason"])
        (seat / "port" / "in" / "boundary.md").write_text(
            render_boundary(seat.name, 2, "work", [], set(), {}))
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.1")
        second = json.loads(jack.execute("stop", seat, json.dumps({"transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in second["reason"], (
            "a stale generation's stop block confirmed the successor's run")
        assert not runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_undelivered_does_not_erase_a_concurrent_pending_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    old_scroll = tmp_path / "old.jsonl"
    _hook_rows(old_scroll, _pre("oldtool"), _ran("oldtool"), _thought())
    state = seat / "port" / "jack-state.json"
    state.write_text(json.dumps({"pending": [
        {"tool": "oldtool", "transcript": str(old_scroll), "letters": ["p-test/old"]}]}) + "\n")
    real_arrived = jack._arrived
    entered, release = threading.Event(), threading.Event()

    def paused(lines, tool):
        if tool == "oldtool":
            entered.set()
            assert release.wait(30)
        return real_arrived(lines, tool)

    monkeypatch.setattr(jack, "_arrived", paused)
    box = {}
    first_hook = threading.Thread(target=lambda: box.setdefault(
        "one", jack.execute("post", seat, json.dumps(
            {"tool_name": "Bash", "tool_use_id": "cur1", "transcript_path": str(old_scroll)}))))
    first_hook.start()
    try:
        assert entered.wait(30), "the first post never reached the scroll check"
        new_scroll = tmp_path / "new.jsonl"
        new_scroll.write_text("")
        second_hook = threading.Thread(target=lambda: jack._pending(
            seat, json.dumps({"tool_use_id": "cur2", "transcript_path": str(new_scroll)}),
            [], ["r-pending1"]))
        second_hook.start()
        time.sleep(0.3)
        release.set()
        first_hook.join(10)
        second_hook.join(10)
        assert not first_hook.is_alive() and not second_hook.is_alive()
        pending = jack._state(seat).get("pending") or []
        assert any("r-pending1" in (entry.get("runs") or []) for entry in pending), (
            "a concurrent pending run row was erased", pending)
        assert not any(entry.get("tool") == "oldtool" for entry in pending)
    finally:
        release.set()
        first_hook.join(30)


def test_state_updates_from_two_writers_keep_both_fields(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    (seat / "port" / "jack-state.json").write_text("{}\n")
    real_atomic = jack.atomic_write
    entered, release, lock = threading.Event(), threading.Event(), threading.Lock()
    calls = []

    def slow(path, text):
        if Path(path).name == "jack-state.json":
            with lock:
                calls.append(1)
                first = len(calls) == 1
            if first:
                entered.set()
                assert release.wait(30)
        return real_atomic(path, text)

    monkeypatch.setattr(jack, "atomic_write", slow)
    one = threading.Thread(target=lambda: jack._set_state(seat, a=1))
    one.start()
    try:
        assert entered.wait(30)
        two = threading.Thread(target=lambda: jack._set_state(seat, b=2))
        two.start()
        time.sleep(1.3)
        release.set()
        one.join(10)
        two.join(10)
        state = jack._state(seat)
        assert state.get("a") == 1 and state.get("b") == 2, state
    finally:
        release.set()
        one.join(30)


def test_read_only_preview_creates_no_jack_state_lock(ledger, tmp_path, monkeypatch):
    from brr.loom.runtime import stop_preview
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    (seat / "port" / "in" / "boundary.md").write_text(
        render_boundary(seat.name, 1, "work", [], set(), {}))
    lock = seat / "port" / "jack-state.lock"
    assert not lock.exists()
    stop_preview.collect(seat)
    assert not lock.exists(), "read-only preview created port/jack-state.lock"


def test_a_suspended_claim_holder_does_not_silence_the_report_forever(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "suspended", "--",
                          sys.executable, "-c", "print('suspended', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    lock_path = runs.folder(home, rid) / "claim.lock"
    handle = lock_path.open("a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    try:
        first = jack.execute("post", seat, "{}")
        assert f"run {rid} ended" not in first and not runs.delivered(home, meta)
        old = time.time() - (runs.CLAIM_STALE + 5)
        os.utime(lock_path, (old, old))
        second = jack.execute("post", seat, "{}")
        assert f"run {rid} ended: exit 0" in second, "a suspended claim holder silenced the report"
        assert runs.delivered(home, meta)
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
        _kill(pid)


def test_a_stale_claim_lock_lets_the_observer_deliver(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "staleobserve", "--",
                          sys.executable, "-c", "print('stale observe', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    monkeypatch.setattr(runs, "_live_body", lambda *args: False)
    lock_path = runs.folder(home, rid) / "claim.lock"
    handle = lock_path.open("a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    try:
        runs.observe(home, read_facts(home), True)
        assert not runs.delivered(home, meta)
        old = time.time() - (runs.CLAIM_STALE + 5)
        os.utime(lock_path, (old, old))
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and rid in f.data.get("body", "")]
        assert len(notices) == 1, "a suspended claim holder silenced the observer"
        assert runs.delivered(home, meta)
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
        _kill(pid)


def test_a_busy_claim_lock_does_not_make_stop_return_an_empty_block(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    info = _parse(command(home, seat, "run", "--name", "busystop", "--",
                          sys.executable, "-c", "print('busy stop', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    _wait_result(home, rid)
    lock_path = runs.folder(home, rid) / "claim.lock"
    handle = lock_path.open("a")
    fcntl.flock(handle, fcntl.LOCK_EX)
    try:
        monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.05")
        out = jack.execute("stop", seat, "{}")
        assert out == "", f"stop returned a block without the run result: {out!r}"
        assert not runs.delivered(home, meta)
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
        _kill(pid)


def test_a_claim_io_error_still_reports_and_notices(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(runs, "_write_claim", broken)
    first = _parse(command(home, seat, "run", "--name", "ioerrorpost", "--",
                           sys.executable, "-c", "print('io error post', flush=True)\n"))
    first_id, first_pid = first["run"].strip(), int(first["pid"])
    second_pid = None
    try:
        _wait_result(home, first_id)
        out = jack.execute("post", seat, "{}")
        assert f"run {first_id} ended: exit 0" in out, "a claim write error silenced the post report"
        second = _parse(command(home, seat, "run", "--name", "ioerrorobserve", "--",
                                sys.executable, "-c", "print('io error observe', flush=True)\n"))
        second_id, second_pid = second["run"].strip(), int(second["pid"])
        _wait_result(home, second_id)
        monkeypatch.setattr(runs, "_live_body", lambda *args: False)
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter"
                   and f.data.get("from") == "loom" and second_id in f.data.get("body", "")]
        assert len(notices) == 1, "a claim write error silenced the observer notice"
    finally:
        _kill(first_pid)
        if second_pid is not None:
            _kill(second_pid)


def test_an_explicit_newer_generation_takes_a_stale_boundarys_claim(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    (seat / "port" / "in" / "boundary.md").write_text(
        render_boundary(seat.name, 1, "work", [], set(), {}))
    info = _parse(command(home, seat, "run", "--name", "explicit", "--",
                          sys.executable, "-c", "print('explicit', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        assert runs.claim_hook(home, meta, seat.name, 1) == "new"
        body = os.open(seat / ".body", os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(body, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            assert runs.claim_hook(home, meta, seat.name, 2) == "new", (
                "an explicit newer generation got busy against the old claim")
            assert runs.claim_hook(home, meta, seat.name, 1) == "busy", (
                "an older generation took a newer generation's claim")
        finally:
            os.close(body)
    finally:
        _kill(pid)


def test_a_missing_boundary_lets_the_hook_take_an_old_claim(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    assert not (seat / "port" / "in" / "boundary.md").exists()
    info = _parse(command(home, seat, "run", "--name", "noboundary", "--",
                          sys.executable, "-c", "print('no boundary', flush=True)\n"))
    rid, pid = info["run"].strip(), int(info["pid"])
    meta = runs.read_meta(home, rid)
    try:
        _wait_result(home, rid)
        assert runs.claim_hook(home, meta, seat.name, 1) == "new"
        body = os.open(seat / ".body", os.O_CREAT | os.O_RDWR, 0o644)
        fcntl.flock(body, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            out = jack.execute("post", seat, "{}")
            assert f"run {rid} ended: exit 0" in out, (
                "a missing boundary left the old claim blocking the hook")
        finally:
            os.close(body)
    finally:
        _kill(pid)


def test_a_legacy_ps_identity_still_matches_a_live_run(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    try:
        current = jobs.identity(decoy.pid)
        assert current
        if current.startswith("darwin:"):
            sec = int(current.split(":")[1])
            legacy = "ps:" + time.strftime("%a %b %d %H:%M:%S %Y", time.localtime(sec))
            assert jobs.alive(decoy.pid, legacy), "a ps: identity read a live process as dead"
            folder = home.root / "loom" / "jobs" / "r-legacy0001"
            folder.mkdir(parents=True)
            meta = {"id": "r-legacy0001", "pid": decoy.pid, "identity": legacy,
                    "exit": str(folder / "exit"), "log": str(folder / "output.log")}
            assert runs.result(home, meta) is None, (
                "a live run with a previous head's ps: identity read as ended")
    finally:
        try:
            os.killpg(decoy.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        decoy.wait(30)


def test_an_empty_or_unreadable_identity_never_matches_or_signals(
        ledger, tmp_path, monkeypatch, capsys):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    try:
        assert not jobs.alive(decoy.pid, ""), "an empty identity matched a live process"
        assert not runs._same_process(decoy.pid, "")
        folder = home.root / "loom" / "jobs" / "r-empty00001"
        folder.mkdir(parents=True)
        meta = {"id": "r-empty00001", "name": "empty", "command": "sleep 60", "thread": "work",
                "strand": seat.name, "by": f"strand:{seat.name}", "install": home.install_id(),
                "log": str(folder / "output.log"), "exit": str(folder / "exit"),
                "started": runs._now(), "pid": decoy.pid, "identity": ""}
        res = runs.result(home, meta)
        assert res is not None and res["code"] == 125, "an empty identity read a live process as alive"
        second = home.root / "loom" / "jobs" / "r-unread001"
        second.mkdir(parents=True)
        (second / "run.json").write_text(json.dumps(
            dict(meta, id="r-unread001", identity="darwin:1:2",
                 log=str(second / "output.log"), exit=str(second / "exit")), sort_keys=True) + "\n")
        monkeypatch.setattr(jobs, "identity", lambda pid: "")
        assert not jobs.alive(decoy.pid, "darwin:1:2"), "an unreadable identity matched"
        assert not runs._same_process(decoy.pid, "darwin:1:2")
        assert runs.main(["--room", str(seat), "--stop", "r-unread001"]) in {0, 1}
        assert "not signalled" in capsys.readouterr().out or decoy.poll() is None
        assert decoy.poll() is None, "stop signalled a process without a readable identity"
    finally:
        try:
            os.killpg(decoy.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        decoy.wait(30)


def test_a_blind_identity_probe_reads_unknown_not_dead_and_stop_asks_the_loom(
        ledger, tmp_path, monkeypatch, capsys):
    """A body's sandbox shows only the processes it started itself: proc_pidinfo on a live run
    answers EPERM. That is cannot-see, not gone: no result, no death marker, no 'already ended:
    exit 125', and run --stop leaves a request for the loom instead of signalling nothing."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    real_identity = jobs.identity
    try:
        ident = real_identity(decoy.pid)
        assert ident
        folder = home.root / "loom" / "jobs" / "r-blind0001"
        folder.mkdir(parents=True)
        (folder / "output.log").write_text("")
        meta = {"id": "r-blind0001", "name": "blind", "command": "sleep 60", "thread": "work",
                "strand": seat.name, "by": f"strand:{seat.name}", "install": home.install_id(),
                "log": str(folder / "output.log"), "exit": str(folder / "exit"),
                "started": runs._now(), "pid": decoy.pid, "identity": ident}
        (folder / "run.json").write_text(json.dumps(meta, sort_keys=True) + "\n")

        def forbidden(pid):
            raise PermissionError(errno.EPERM, "Operation not permitted")

        monkeypatch.setattr(jobs, "identity", forbidden)
        assert jobs.liveness(decoy.pid, ident) is None, "a refused probe was read as gone or alive"
        assert not jobs.alive(decoy.pid, ident), "alive() stays strict: unknown is not verified"
        assert runs.result(home, meta) is None, "a blind probe read a live run as ended"
        assert not (folder / "exit").exists(), "a blind probe wrote a death marker"
        monkeypatch.setattr(runs, "STOP_REQUEST_WAIT", 0.3)
        assert runs.main(["--room", str(seat), "--stop", "r-blind0001"]) == 0
        out = capsys.readouterr().out
        assert "already ended" not in out and "125" not in out, out
        assert decoy.poll() is None, "a blind stop signalled the process"
        request = seat / "port" / "out" / "stop-r-blind0001.json"
        assert request.is_file(), "a blind stop left no request for the loom"
        assert json.loads(request.read_text())["rid"] == "r-blind0001"
    finally:
        monkeypatch.setattr(jobs, "identity", real_identity)
        try:
            os.killpg(decoy.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        decoy.wait(30)


def test_a_darwin_eperm_probe_is_cannot_see_not_gone(
        ledger, tmp_path, monkeypatch, capsys):
    """The probe a body's sandbox hits: proc_pidinfo on a run another command started answers
    EPERM (libproc with use_errno). The real _darwin_identity raises PermissionError, so
    liveness is None — cannot-see, never False: the run is not called ended, no synthetic exit
    125 is written, and run --stop leaves a stop request instead of 'already ended'."""
    import ctypes
    import types

    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)

    class _BsdInfo(ctypes.Structure):
        _fields_ = [("pbi_start_tvsec", ctypes.c_uint64), ("pbi_start_tvusec", ctypes.c_uint64)]

    class _RefusingProc:
        def proc_pidinfo(self, pid, info_type, addr, buf, size):
            # What libproc does inside the wall: no answer, errno EPERM.
            ctypes.set_errno(errno.EPERM)
            return 0

    try:
        ident = jobs.identity(decoy.pid)
        assert ident
        folder = home.root / "loom" / "jobs" / "r-eperm0001"
        folder.mkdir(parents=True)
        (folder / "output.log").write_text("")
        meta = {"id": "r-eperm0001", "name": "walled", "command": "sleep 60", "thread": "work",
                "strand": seat.name, "by": f"strand:{seat.name}", "install": home.install_id(),
                "log": str(folder / "output.log"), "exit": str(folder / "exit"),
                "started": runs._now(), "pid": decoy.pid, "identity": ident}
        (folder / "run.json").write_text(json.dumps(meta, sort_keys=True) + "\n")
        monkeypatch.setattr(jobs, "_DARWIN_PROC", (_RefusingProc(), _BsdInfo))
        monkeypatch.setattr(jobs, "sys", types.SimpleNamespace(platform="darwin"))
        with pytest.raises(PermissionError):
            jobs.identity(decoy.pid)
        assert jobs.liveness(decoy.pid, ident) is None, "cannot-see was read as gone or alive"
        assert not jobs.alive(decoy.pid, ident), "alive() stays strict: unknown is not verified"
        assert runs.result(home, meta) is None, "a blind probe read a live run as ended"
        assert not (folder / "exit").exists(), "a blind probe wrote a synthetic exit 125"
        monkeypatch.setattr(runs, "STOP_REQUEST_WAIT", 0.3)
        assert runs.main(["--room", str(seat), "--stop", "r-eperm0001"]) == 0
        out = capsys.readouterr().out
        assert "already ended" not in out and "125" not in out, out
        assert decoy.poll() is None, "a blind stop signalled the process"
        request = seat / "port" / "out" / "stop-r-eperm0001.json"
        assert request.is_file(), "a blind stop left no request for the loom"
        assert json.loads(request.read_text())["rid"] == "r-eperm0001"
    finally:
        _kill(decoy.pid)
        decoy.wait(30)


def _seatbelt_wall():
    import shutil
    return sys.platform == "darwin" and shutil.which("sandbox-exec") is not None


@pytest.mark.skipif(not _seatbelt_wall(), reason="a seatbelt wall around a call exists only on macOS")
def test_a_walled_seat_cannot_see_the_runs_process_and_stop_leaves_a_request(
        ledger, tmp_path, monkeypatch):
    """No fake: a child inside a seatbelt that denies process-info* probes a decoy another
    command started and libproc answers EPERM. liveness is None; run --stop prints the stop
    request, not 'already ended: exit 125', and no synthetic exit file is written."""
    bare = subprocess.run(
        ["sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
        capture_output=True, text=True, timeout=60)
    if bare.returncode != 0:
        pytest.skip("a seatbelt cannot be applied from inside one")
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    src = str(Path(jobs.__file__).resolve().parents[3])
    env = dict(os.environ, PYTHONPATH=src)
    wall = ["sandbox-exec", "-p", "(version 1)(allow default)(deny process-info*)", sys.executable, "-c"]
    try:
        ident = jobs.identity(decoy.pid)
        assert ident.startswith("darwin:")
        folder = home.root / "loom" / "jobs" / "r-wall00001"
        folder.mkdir(parents=True)
        (folder / "output.log").write_text("")
        meta = {"id": "r-wall00001", "name": "walled", "command": "sleep 60", "thread": "work",
                "strand": seat.name, "by": f"strand:{seat.name}", "install": home.install_id(),
                "log": str(folder / "output.log"), "exit": str(folder / "exit"),
                "started": runs._now(), "pid": decoy.pid, "identity": ident}
        (folder / "run.json").write_text(json.dumps(meta, sort_keys=True) + "\n")
        probe = subprocess.run(
            wall + ["import sys; from brr.loom.runtime import jobs; "
                    "print(jobs.liveness(int(sys.argv[1]), sys.argv[2]))", str(decoy.pid), ident],
            capture_output=True, text=True, env=env, timeout=60)
        assert probe.returncode == 0, probe.stderr
        assert probe.stdout.strip() == "None", f"walled liveness: {probe.stdout!r} {probe.stderr!r}"
        stop = subprocess.run(
            wall + ["from pathlib import Path; from brr.loom.runtime import runs; "
                    "from brr.loom.runtime.home import home_of_room; import sys; "
                    "room = Path(sys.argv[1]); runs.STOP_REQUEST_WAIT = 0.3; "
                    "sys.exit(runs._stop(home_of_room(room), 'work', 'r-wall00001', room=room))",
                    str(seat)],
            capture_output=True, text=True, env=env, timeout=60)
        assert stop.returncode == 0, stop.stderr + stop.stdout
        assert "already ended" not in stop.stdout and "125" not in stop.stdout, stop.stdout
        assert "stop requested for r-wall00001" in stop.stdout, stop.stdout
        assert decoy.poll() is None, "a walled stop signalled the process"
        assert not (folder / "exit").exists(), "a walled stop wrote a synthetic exit 125"
        request = seat / "port" / "out" / "stop-r-wall00001.json"
        assert request.is_file(), "a walled stop left no request for the loom"
        assert json.loads(request.read_text())["rid"] == "r-wall00001"
    finally:
        _kill(decoy.pid)
        decoy.wait(30)


def test_the_loom_serves_a_blind_stop_request_where_processes_are_visible(
        ledger, tmp_path, monkeypatch, capsys):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('started', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n")
    out = command(home, seat, "run", "--name", "long", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    real_identity = jobs.identity
    try:
        wait_until(lambda: "started" in Path(info["log"]).read_text(), 10, "run did not start")

        def main_is_blind(probe_pid):
            # The main thread plays the body's sandboxed call; the loom thread sees processes.
            if probe_pid == pid and threading.current_thread() is threading.main_thread():
                raise PermissionError(errno.EPERM, "Operation not permitted")
            return real_identity(probe_pid)

        monkeypatch.setattr(jobs, "identity", main_is_blind)
        monkeypatch.setattr(runs, "STOP_REQUEST_WAIT", 10.0)
        from brr.loom.runtime import loom as runtime
        served = {}

        def loom():
            request = seat / "port" / "out" / f"stop-{rid}.json"
            wait_until(lambda: request.is_file(), 5, "the blind stop left no request")
            runtime._ingest(home)
            served["left"] = request.exists()

        thread = threading.Thread(target=loom)
        thread.start()
        assert runs.main(["--room", str(seat), "--stop", rid]) == 0
        thread.join(10)
        assert capsys.readouterr().out.strip() == f"stopped {rid}: exit 143"
        assert served == {"left": False}, served
        meta = runs.read_meta(home, rid)
        res = runs.result(home, meta)
        assert res is not None and res["code"] == 143
    finally:
        monkeypatch.setattr(jobs, "identity", real_identity)
        release.touch()
        _kill(pid)


def test_a_stop_request_present_at_drain_is_served_and_nothing_is_rejected(
        ledger, tmp_path, monkeypatch):
    """A request that outlives the caller's wait must not be rejected at drain: _ingest
    serves stop-*.json where processes are visible and port/rejected stays empty."""
    from brr.loom.runtime import loom as runtime
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "print('started', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n")
    out = command(home, seat, "run", "--name", "long", "--", sys.executable, "-c", script, str(release))
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    try:
        wait_until(lambda: "started" in Path(info["log"]).read_text(), 10, "run did not start")
        outbox = seat / "port" / "out"
        outbox.mkdir(parents=True, exist_ok=True)
        request = outbox / f"stop-{rid}.json"
        request.write_text(json.dumps({"rid": rid}) + "\n")
        runtime._drain_strand(home, read_facts(home), seat.name)
        meta = runs.read_meta(home, rid)
        res = runs.result(home, meta)
        assert res is not None and res["code"] == 143, "the stop request was not served at drain"
        assert not request.exists()
        rejected = seat / "port" / "rejected"
        assert not rejected.exists() or not any(rejected.iterdir()), (
            "the stop request was rejected instead of served")
    finally:
        release.touch()
        _kill(pid)


def test_a_stop_request_from_another_thread_is_dropped_without_signal(
        ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             start_new_session=True)
    try:
        ident = jobs.identity(decoy.pid)
        folder = home.root / "loom" / "jobs" / "r-other0001"
        folder.mkdir(parents=True)
        (folder / "output.log").write_text("")
        meta = {"id": "r-other0001", "name": "other", "command": "sleep 60", "thread": "other",
                "strand": "s-aaaa-elsewhere", "by": "strand:s-aaaa-elsewhere",
                "install": home.install_id(), "log": str(folder / "output.log"),
                "exit": str(folder / "exit"), "started": runs._now(),
                "pid": decoy.pid, "identity": ident}
        (folder / "run.json").write_text(json.dumps(meta, sort_keys=True) + "\n")
        out = seat / "port" / "out"
        out.mkdir(parents=True, exist_ok=True)
        request = out / "stop-r-other0001.json"
        request.write_text(json.dumps({"rid": "r-other0001", "thread": "work"}) + "\n")
        from brr.loom.runtime import loom as runtime
        runtime._ingest(home)
        assert decoy.poll() is None, "a stop request for another thread's run signalled it"
        assert not request.exists(), "the refused request was left behind"
    finally:
        try:
            os.killpg(decoy.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        decoy.wait(30)


def test_identity_lookup_launches_no_subprocess(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("identity lookup launched a subprocess")

    monkeypatch.setattr(jobs.subprocess, "run", forbidden)
    assert jobs.identity(os.getpid()), "identity lookup returned empty on this platform"


# --- Codex rows, run facts at the stop gate, and the stop poll's cost ---


def _codex_row(transcript: Path, reason: str) -> None:
    """Codex records a Stop block as a response_item user message wrapped in <hook_prompt>."""
    _hook_rows(transcript,
        {"timestamp": "2026-12-20T02:45:29.137Z", "type": "response_item", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text",
                "text": '<hook_prompt hook_run_id="stop:3">' + reason + "</hook_prompt>"}]}},
        {"type": "response_item", "payload": {
            "type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": "Noted."}]}})


@pytest.mark.parametrize("shell,record", [("claude", _stop_feedback), ("codex", _codex_row)])
def test_an_accepted_stop_block_reports_a_run_once(shell, record, ledger, tmp_path, monkeypatch):
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", shell)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("")
    out = command(home, seat, "run", "--name", "once", "--", sys.executable, "-c", "print('ok')")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    _wait_result(home, rid)
    meta = runs.read_meta(home, rid)
    blocks = 0
    try:
        for n in range(6):  # the body answers each block in words and stops again
            out = jack.execute("stop", seat, json.dumps({
                "transcript_path": str(transcript), "stop_hook_active": n > 0}))
            if not out:
                break
            reason = json.loads(out)["reason"]
            assert f"run {rid} ended: exit 0" in reason
            blocks += 1
            record(transcript, reason)
        assert blocks == 1, f"{blocks} stop blocks in 6 stops for one ended run"
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)


def test_a_codex_run_result_left_undecided_is_reported_once_at_the_stop(ledger, tmp_path, monkeypatch):
    """A post whose Codex scroll stays undecided is not re-reported at the next post;
    the turn-end stop resolves it as dropped and reports the run result once."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", "codex")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("")
    out = command(home, seat, "run", "--name", "undecided", "--", sys.executable, "-c", "print('ok')")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    _wait_result(home, rid)
    meta = runs.read_meta(home, rid)
    try:
        post = jack.execute("post", seat, json.dumps({
            "tool_name": "Bash", "tool_use_id": "call_1", "transcript_path": str(transcript)}))
        assert f"run {rid} ended: exit 0" in json.loads(post)["hookSpecificOutput"]["additionalContext"]
        # Codex rows: call_1's result followed by an assistant message, no jack-marked
        # developer row after the result: the pending entry stays undecided.
        _hook_rows(transcript,
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call_1", "output": "x"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": "Noted."}]}})
        second = jack.execute("post", seat, json.dumps({
            "tool_name": "Bash", "tool_use_id": "call_2", "transcript_path": str(transcript)}))
        assert f"run {rid} ended" not in (second or "")
        assert not runs.delivered(home, meta)
        # The first stop stamps the undecided entry; it must be still undecided at
        # one more stop before it resolves as dropped.
        first = jack.execute("stop", seat, json.dumps({
            "transcript_path": str(transcript), "stop_hook_active": False}))
        assert f"run {rid} ended" not in (first or "")
        assert not runs.delivered(home, meta)
        # The next stop resolves it as dropped: the result is reported once in the
        # stop block, and confirmed delivered once the body has the <hook_prompt> row.
        blocks = 0
        for n in range(1, 6):
            out = jack.execute("stop", seat, json.dumps({
                "transcript_path": str(transcript), "stop_hook_active": True}))
            if not out:
                continue
            reason = json.loads(out)["reason"]
            if f"run {rid} ended: exit 0" in reason:
                blocks += 1
            _codex_row(transcript, reason)
            if runs.delivered(home, meta):
                break
        assert blocks == 1, f"{blocks} stop blocks for one run left undecided"
        assert runs.delivered(home, meta)
    finally:
        _kill(pid)


@pytest.mark.parametrize("shell", ["claude", "codex"])
def test_a_run_a_post_showed_does_not_wake_a_second_body(shell, ledger, tmp_path, monkeypatch):
    """The body read the result at a post, worked on and ended: the thread is owed nothing."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", shell)
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text("")
    out = command(home, seat, "run", "--name", "seen", "--", sys.executable, "-c", "print('ok')")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    _wait_result(home, rid)

    def row(tool, text):
        rows = [{"type": "response_item", "payload": {"type": "function_call_output", "call_id": tool, "output": "x"}}]
        if shell == "claude":
            rows = [{"type": "attachment", "attachment": {"type": "hook_additional_context", "toolUseID": tool,
                                                          "hookEvent": "PostToolUse", "content": [text]}}]
        elif text:
            rows.append({"type": "response_item", "payload": {"type": "message", "role": "developer",
                                                              "content": [{"type": "input_text", "text": text}]}})
        _hook_rows(transcript, *rows)

    try:
        shown = 0
        for n in range(5):
            out = jack.execute("post", seat, json.dumps({
                "tool_name": "Bash", "tool_use_id": f"call_{n}", "transcript_path": str(transcript)}))
            text = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""
            shown += f"run {rid} ended" in text
            row(f"call_{n}", text)
        assert shown == 1
        # The body is gone (no .body lock in this fixture): the loom's next tick.
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter" and rid in str(f.data.get("body"))]
        assert notices == [], "a run the body already read wakes a fresh body"
    finally:
        _kill(pid)


def test_codex_arrived_needs_the_hooks_own_output_not_any_developer_row():
    """Rows copied from real rollouts: a hook's additionalContext in a Codex
    developer message is clocked by the jack (now: or <!-- port ... -->); Codex's
    own developer messages (<command_sessions>...) prove nothing and leave the
    post undecided."""
    # rollout-2026-11-25T04-56-13-01a210d8-…: the tool result and a hook's clocked
    # developer row after it.
    output = {"timestamp": "2026-11-25T04:07:42.436Z", "ordinal": 523, "type": "response_item", "payload": {
        "type": "custom_tool_call_output", "id": "ctco_01a210e3-5064-7443-ab20-36e688e6f192",
        "call_id": "call_12996a4d48874b9183d0f187a2396e5d",
        "output": "Script running with cell ID 46\nWall time 0.0 seconds\nOutput:\n"}}
    hook = {"timestamp": "2026-11-25T04:07:42.528Z", "ordinal": 525, "type": "response_item", "payload": {
        "type": "message", "id": "msg_01a210e3-50bf-7022-a664-9263bb4336ef", "role": "developer",
        "content": [{"type": "input_text",
                     "text": "now: 2026-11-25 04:07Z\n"
                             "note (npx): brnrd:limbs/npm.md: npm [last worked 2026-11-25 00:55Z]"}]}}
    assert jack._arrived([json.dumps(r) for r in (output, hook)],
                         "call_12996a4d48874b9183d0f187a2396e5d") is True
    # rollout-2026-12-19T23-31-52-01a2906e-…: an unrelated developer message
    # (<command_sessions>) after the result is not proof; the verdict is undecided.
    output2 = {"timestamp": "2026-12-19T22:39:42.379Z", "ordinal": 375, "type": "response_item", "payload": {
        "type": "custom_tool_call_output", "id": "ctco_01a29076-012a-7530-a00f-39350fde36cc",
        "call_id": "call_ff95c58723114e729c447e1d304d2619",
        "output": "Script completed\nWall time 10.7 seconds\nOutput:\n"}}
    unrelated = {"timestamp": "2026-12-19T22:39:42.728Z", "ordinal": 381, "type": "response_item", "payload": {
        "type": "message", "id": "msg_01a29076-0288-7931-9b1c-281df19acc03", "role": "developer",
        "content": [{"type": "input_text", "text":
                     "<command_sessions>running 26665 52391 66322 | exited; poll to collect 5351 17581"
                     "</command_sessions>"}]}}
    assert jack._arrived([json.dumps(r) for r in (output2, unrelated)],
                         "call_ff95c58723114e729c447e1d304d2619") is None
    # A boundary header or a truncated hook message is still the hook's output.
    assert jack._hook_output("<!-- port s-ae66-qvpfxb gen 1 · 2026-12-20 02:31Z · owed  -->\n"
                             "5h opencode-go: 99% left · reset in 260m\n")
    assert jack._hook_output("Warning: truncated output (original token count: 3588)\n"
                             "Total output lines: 64\n\nnow: 2026-12-19 15:11Z\nArseni on loom, just now: …")
    assert not jack._hook_output("<command_sessions>running 26665</command_sessions>")


def test_codex_arrived_reads_a_post_row_after_the_assistant_message_not_a_drop():
    """Rows copied from real rollouts: Codex also records a post's developer row
    after the assistant message, so an assistant row after the result is not a
    drop; the call stays undecided until the hook's own output is there."""
    # rollout-2026-12-17T21-59-45-01a285cd-…: the wait call's result, the assistant
    # message after it, then the hook's clocked developer row.
    result = {"timestamp": "2026-12-17T21:12:08.456Z", "ordinal": 326, "type": "response_item", "payload": {
        "type": "custom_tool_call_output", "id": "ctco_01a285d9-1dfe-7982-b8ae-ae498f0233a7",
        "call_id": "call_52067cea147043eea1d70de6f31e41c4",
        "output": [{"type": "input_text", "text": "Script completed\nWall time 6.6 seconds\nOutput:\n"}]}}
    assistant = {"timestamp": "2026-12-17T21:12:12.162Z", "ordinal": 333, "type": "response_item", "payload": {
        "type": "message", "status": "completed", "id": "msg_012fcaaf5a41be02016b24502ac6dc87d2adf0ca5c85189846",
        "role": "assistant",
        "content": [{"type": "output_text",
                     "text": "Publication was refused because this machine lost the inbox lease. …\n"}]}}
    hook = {"timestamp": "2026-12-17T21:12:13.772Z", "ordinal": 334, "type": "response_item", "payload": {
        "type": "message", "id": "msg_01a285d9-32cc-75f3-8976-0b3238f3f21d", "role": "developer",
        "content": [{"type": "input_text",
                     "text": "now: 2026-12-17 21:12Z\n"
                             "left in room: only this room holds these; the stop waits until each is cleared"}]}}
    unrelated = {"timestamp": "2026-12-17T21:12:13.000Z", "ordinal": 333.5, "type": "response_item", "payload": {
        "type": "message", "id": "msg_unrelated", "role": "developer",
        "content": [{"type": "input_text", "text": "<command_sessions>running 4998</command_sessions>"}]}}
    cid = "call_52067cea147043eea1d70de6f31e41c4"
    # Before the hook's row is on disk the call is undecided, never dropped.
    assert jack._arrived([json.dumps(r) for r in (result, assistant)], cid) is None
    # The hook's own developer row after the assistant message is the arrival.
    assert jack._arrived([json.dumps(r) for r in (result, assistant, hook)], cid) is True
    # An unrelated developer message there leaves the call undecided, not dropped.
    assert jack._arrived([json.dumps(r) for r in (result, assistant, unrelated)], cid) is None


def test_an_engine_whose_transcript_rows_are_unread_takes_the_no_scroll_path(
        ledger, tmp_path, monkeypatch):
    """agy/copilot/grok/vibe write their own transcript format: a shown post counts as
    delivered and a stop block confirms at the next hook, never blocking every stop."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_BODY_SHELL", "agy")
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "90.2")
    transcript = tmp_path / "transcript.json"
    transcript.write_text("")
    out = command(home, seat, "run", "--name", "own", "--", sys.executable, "-c", "print('ok')")
    info = _parse(out)
    rid, pid = info["run"].strip(), int(info["pid"])
    _wait_result(home, rid)
    meta = runs.read_meta(home, rid)
    try:
        # Two runs' worth of reporting: the post reports and counts as delivered.
        showed = json.loads(jack.execute("post", seat, json.dumps({
            "tool_name": "Bash", "tool_use_id": "c1", "transcript_path": str(transcript)})))
        assert f"run {rid} ended: exit 0" in showed["hookSpecificOutput"]["additionalContext"]
        assert runs.delivered(home, meta)
        _hook_rows(transcript, {"tool": "c1", "result": "ok", "format": "the engine's own"})
        runs.observe(home, read_facts(home), True)
        notices = [f for f in read_facts(home) if f.kind == "letter" and rid in str(f.data.get("body"))]
        assert notices == []
        # A stop block is accepted at the next stop, not repeated for every stop.
        out = command(home, seat, "run", "--name", "block", "--", sys.executable, "-c", "print('ok')")
        info = _parse(out)
        rid2, pid2 = info["run"].strip(), int(info["pid"])
        _wait_result(home, rid2)
        blocks = 0
        for n in range(4):
            answer = jack.execute("stop", seat, json.dumps({
                "transcript_path": str(transcript), "stop_hook_active": n > 0}))
            if not answer:
                break
            assert f"run {rid2} ended: exit 0" in json.loads(answer)["reason"]
            blocks += 1
            _hook_rows(transcript, {"note": f"stop {n}", "own": "format"})
        assert blocks == 1
        _kill(pid2)
    finally:
        _kill(pid)


def test_the_stop_poll_reads_run_metadata_once_not_on_every_tick(ledger, tmp_path, monkeypatch):
    """F1: a held body's 5 Hz stop poll must not re-read every run folder of every thread."""
    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    root = home.root / "loom" / "jobs"
    root.mkdir(parents=True, exist_ok=True)
    for n in range(200):
        rid = f"r-{n:010d}"
        (root / rid).mkdir()
        (root / rid / "run.json").write_text(json.dumps({
            "id": rid, "thread": f"t{n % 20}", "started": "2026-12-01T00:00:00Z",
            "exit": str(root / rid / "exit"), "log": str(root / rid / "output.log"),
            "pid": 1, "identity": "x"}) + "\n")
        (root / rid / "exit").write_text("0\n")
        (root / rid / "delivered").write_text("{}\n")
    jack._runs_pending(seat)
    calls = []
    real = runs.read_meta
    monkeypatch.setattr(runs, "read_meta", lambda h, rid: calls.append(rid) or real(h, rid))
    for _ in range(5):
        assert jack._runs_pending(seat) == (0, 0)
    assert calls == [], "the stop poll re-read every run folder on each tick"
    # A run started now is still seen at once: a new folder invalidates the cache.
    monkeypatch.setattr(runs, "read_meta", real)
    out = command(home, seat, "run", "--", sys.executable, "-c", "print('fresh')")
    rid = _parse(out)["run"].strip()
    pid = int(_parse(out)["pid"])
    try:
        _wait_result(home, rid)
        assert jack._runs_pending(seat) == (1, 0)
    finally:
        _kill(pid)


def test_prune_removes_only_old_finished_delivered_runs_and_observe_skips_them(
        ledger, tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append

    home, seat = ledger
    root = home.root / "loom" / "jobs"
    root.mkdir(parents=True, exist_ok=True)
    for n in range(6):
        rid = f"r-{n:010d}"
        here = root / rid
        here.mkdir()
        (here / "run.json").write_text(json.dumps({
            "id": rid, "thread": "work", "started": f"2026-12-01T00:00:0{n}Z",
            "exit": str(here / "exit"), "log": str(here / "output.log"),
            "pid": 1, "identity": "x"}) + "\n")
        (here / "output.log").write_text("out\n")
        (here / "exit").write_text("0\n")
        (here / "delivered").write_text("{}\n")
        os.utime(here / "exit", (1000.0 + n, 1000.0 + n))
        append(home, Fact(kind="run", by="strand:s-aaaa-test", id=f"run:{rid}", data={
            "id": rid, "thread": "work", "strand": "s-aaaa-test", "install": home.install_id(),
            "name": "old", "command": "true", "pid": 1, "identity": "x",
            "exit": str(here / "exit"), "log": str(here / "output.log"),
            "started": f"2026-12-01T00:00:0{n}Z"}))
        append(home, Fact(kind="run.ended", by="loom:aaaa", id=f"run.ended:{rid}",
                          data={"run": rid, "thread": "work", "code": 0, "at": "2026-12-01 00:00:01Z",
                                "tail": [], "log": str(here / "output.log")}))
    # A running run and an ended, undelivered one are never pruned.
    for rid, delivered in (("r-run0000001", False), ("r-undel00001", False)):
        here = root / rid
        here.mkdir()
        (here / "run.json").write_text(json.dumps({
            "id": rid, "thread": "work", "started": "2026-12-19T00:00:00Z",
            "exit": str(here / "exit"), "log": str(here / "output.log"),
            "pid": 1, "identity": "x"}) + "\n")
        if rid.startswith("r-undel"):
            (here / "exit").write_text("0\n")
    assert runs.prune(home, keep=2) == 4
    kept = sorted(p.name for p in root.iterdir() if p.is_dir())
    assert kept == ["r-0000000004", "r-0000000005", "r-run0000001", "r-undel00001"], kept
    # The loom tick does not resurrect a pruned folder whose end it already recorded.
    runs.observe(home, read_facts(home), True)
    assert not (root / "r-0000000000").exists()
    notices = [f for f in read_facts(home) if f.kind == "letter" and "r-0000000000" in str(f.data.get("body"))]
    assert notices == []


def test_a_rest_price_notice_does_not_spend_the_first_stop_of_a_run_in_flight(
        ledger, tmp_path, monkeypatch):
    """A run in flight owns the stop: the rest-price notice waits, the hold returns
    the run's end, and the notice comes at the next stop with no run going.
    (Ledger: the gen 2 grok proof, 2026-12-21 — a notice blocked stop #1 before _poll.)"""
    from datetime import datetime, timedelta, timezone

    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    from test_jack import _rest_wish

    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    monkeypatch.setenv("BRNRD_STOP_TIMEOUT", "95")
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}")
    (seat / "port" / "in" / "boundary.md").write_text(
        render_boundary(seat.name, 1, "work", [], set(), {}))
    append(home, Fact(kind="letter", by="person:test", id="p-test/abcde",
                      data={"id": "p-test/abcde", "to": "thread:work", "from": "p-test",
                            "body": "Build it"}))
    usage = home.root / "loom" / "usage"
    usage.mkdir(parents=True, exist_ok=True)
    (usage.parent / "preferences.toml").write_text('spend.burn = ["codex"]\nspend.keep = "claude"\n')
    now = datetime.now(timezone.utc)
    (usage / "codex.json").write_text(json.dumps({
        "at": now.timestamp(),
        "windows": [{"name": "week", "left_pct": 35,
                     "resets_at": (now + timedelta(days=1)).isoformat()}],
    }))
    _rest_wish(home, thread="work")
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
        assert _holding(seat, thread), "the rest-price notice spent the first stop of the run in flight"
        release.touch()
        thread.join(60)
        assert not thread.is_alive()
        payload = json.loads(box["out"])
        assert payload["decision"] == "block"
        assert f"run {rid} ended: exit 3" in payload["reason"]
        assert "done line" in payload["reason"]
        assert "can move and codex has 35% left" not in payload["reason"]
        # The notice was not spent: with no run going, the next stop asks for rest --why.
        jack.execute("pre", seat, "{}")
        second = json.loads(jack.execute("stop", seat, "{}"))
        assert second["decision"] == "block"
        assert "w-free can move and codex has 35% left" in second["reason"]
    finally:
        _kill(pid)


@pytest.mark.parametrize("cause", ["idle", "reincarnated"])
def test_attempt_end_preserves_unopened_scratch_for_a_detached_run(ledger, tmp_path, monkeypatch, cause):
    from brr.loom.runtime import reap
    from brr.loom.runtime.loom import _end_attempt

    home, seat = ledger
    seat = _seat(home, seat, monkeypatch)
    scratch = seat / "tmp" / "input"
    scratch.parent.mkdir(exist_ok=True)
    scratch.write_text("still here")
    # Simulate the open-file probe when no scratch path is open or in argv.
    monkeypatch.setattr(reap, "held_under", lambda _: set())
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.02)\n"
              "print((pathlib.Path(sys.argv[2]) / 'tmp' / 'input').read_text())\n")
    info = _parse(command(home, seat, "run", "--", sys.executable, "-c", script,
                          str(release), str(seat)))
    try:
        _end_attempt(home, read_facts(home), seat.name, "work", 1, 0, [], cause)
        release.touch()
        _, result = _wait_result(home, info["run"])
        assert result["code"] == 0, result["tail"]
        assert result["tail"] == ["still here"]
        _end_attempt(home, read_facts(home), seat.name, "work", 2, 0, [], "idle")
        assert not scratch.exists()
    finally:
        _kill(int(info["pid"]))
