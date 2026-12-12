"""A strand hands the loom what it waits on: senses, and waits made of several conditions."""

import os
import signal
import sys
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import senses, waits
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.registry import admit, UndeclaredFact

from _step import wait_until
from test_waits import told
from test_wishes import command, heard, ledger, view  # noqa: F401 (fixture)

NOW = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)


def canonical(text, scope="work"):
    return waits.canonical(text, NOW, repo=lambda number: "o/r", scope=scope)


def test_a_composite_is_stored_with_each_condition_canonical():
    assert canonical("then(ci:@abc1234, pr:#2419, at:+1h)") == (
        "then(ci:o/r@abc1234, pr:o/r#2419, at:2026-12-11T21:00:00Z)")
    assert canonical("any(sense:api~/^200$/,letter:l-1)") == "any(sense:work/api~/^200$/, letter:l-1)"
    assert waits.leaves("all(pr:o/r#1, wish:w-a)") == ["pr:o/r#1", "wish:w-a"]
    assert waits.leaves("pr:o/r#1") == ["pr:o/r#1"]


@pytest.mark.parametrize("text, why", [
    ("all(pr:#1)", "two or more"),
    ("then(pr:#1, all(pr:#2, pr:#3))", "cannot go inside"),
    ("any(cond:all, pr:#2)", "cannot go inside"),
    ("sense:api~/(/", "does not compile"),
])
def test_a_wait_the_loom_cannot_read_is_refused(text, why):
    with pytest.raises(ValueError, match=why):
        canonical(text)


def test_a_bare_sense_needs_a_thread():
    with pytest.raises(ValueError, match="name the thread"):
        canonical("sense:api", scope=None)
    assert canonical("sense:other/api", scope=None) == "sense:other/api"


class _Wish:
    id, born, thread, state = "w-x", "", "work", "granting"


def _read(on):
    return {"at": "2026-12-11T19:00:00Z", "wait": {"on": on}}


def _judge(on, forge):
    return waits.judge(on, _Wish, _read(on), [], {}, forge, NOW)


def test_then_counts_how_far_it_got_and_breaks_on_the_other_outcome():
    on = "then(ci:o/r@abc1234, pr:o/r#2419)"
    ci = waits.want_leaf("ci:o/r@abc1234", "2026-12-11T19:00:00Z")
    assert _judge(on, {}) is None
    assert waits.progress(on, _Wish, _read(on), [], {}, {}, NOW) == (0, 2, "")
    # A merge that came before the green is not counted until the green comes.
    assert _judge(on, {"pr:o/r#2419": {"state": "merged", "at": "t", "url": "u"}}) is None
    green = {ci: {"state": "green"}}
    assert waits.progress(on, _Wish, _read(on), [], {}, green, NOW) == (1, 2, "ci:o/r@abc1234 is green")
    said, hoped = _judge(on, {**green, "pr:o/r#2419": {"state": "merged", "at": "t", "url": "u"}})
    assert hoped and said.startswith("then(…) came true, 2/2")
    said, hoped = _judge(on, {ci: {"state": "red"}})
    assert not hoped and said.startswith("then(…) broke at 1/2, ci:o/r@abc1234")


def test_all_waits_for_every_one_and_any_for_the_first():
    pr = {"state": "merged", "at": "t", "url": "u"}
    assert _judge("all(pr:o/r#1, pr:o/r#2)", {"pr:o/r#1": pr}) is None
    assert _judge("all(pr:o/r#1, pr:o/r#2)", {"pr:o/r#1": pr, "pr:o/r#2": pr})[1]
    closed = {"state": "closed", "at": "t", "url": "u"}
    said, hoped = _judge("all(pr:o/r#1, pr:o/r#2)", {"pr:o/r#2": closed})
    assert not hoped and "broke at 2/2" in said
    said, hoped = _judge("any(pr:o/r#1, at:2026-12-11T19:30:00Z)", {})
    assert hoped and said.startswith("at:2026-12-11T19:30:00Z came first")


def test_the_registry_keeps_a_senses_shape():
    admit(Fact(kind="sense.said", by="loom:aaaa", data={"sense": "work/api", "run": "sense:x", "line": "200"}))
    with pytest.raises(UndeclaredFact):
        admit(Fact(kind="sense.said", by="strand:s-x", data={"sense": "work/api", "run": "sense:x", "line": "200"}))


def _run(home, ident):
    return next(f for f in read_facts(home) if f.kind == "sense" and f.data["sense"] == f"work/{ident}")


def test_a_sense_runs_detached_and_its_end_resolves_the_park(ledger, tmp_path):
    home, seat = ledger
    wish = heard(home, seat, "Ship the deploy")
    release = tmp_path / "release"
    script = ("import pathlib, sys, time\nprint('waiting for the deploy', flush=True)\n"
              "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.05)\n"
              "print('Frontend tests: 2 failed', flush=True)\nsys.exit(1)\n")
    out = command(home, seat, "sense", "deploy", "--", sys.executable, "-c", script, str(release))
    assert "park on it: brnrd runtime expect sense:deploy" in out
    run = _run(home, "deploy")
    assert run.by == "strand:" + seat.name and run.data["thread"] == "work"
    try:
        command(home, seat, "expect", "sense:deploy", "--until", "+45m")
        read = view(home, wish).reads[-1]
        assert read["wait"]["on"] == "sense:work/deploy"
        assert read["reading"] == "waiting: sense:deploy"
        assert told(home) == []
        release.touch()
        wait_until(lambda: any(f.kind == "sense.exited" for f in read_facts(home)), 10, "the run did not end")
        [ended] = [f for f in read_facts(home) if f.kind == "sense.exited"]
        assert ended.by == "loom:aaaa" and ended.data["code"] == 1
        assert ended.data["last"] == "Frontend tests: 2 failed"
        [letter] = told(home)
        assert letter.data["to"] == "thread:work"
        assert "sense deploy exited 1: Frontend tests: 2 failed" in letter.data["body"]
        log = senses.folder_of(home.root, "work/deploy", run.id) / "output.log"
        assert "waiting for the deploy" in log.read_text()
    finally:
        _end(run)


def test_a_matching_line_resolves_a_sense_regex_and_stop_ends_the_run(ledger):
    home, seat = ledger
    wish = heard(home, seat, "Bring the api up")
    script = ("import time\nfor code in ('000', '502', '200'):\n"
              "    print(code, flush=True); time.sleep(0.1)\ntime.sleep(60)\n")
    command(home, seat, "sense", "api", "--lines", r"^\d{3}$", "--", sys.executable, "-c", script)
    run = _run(home, "api")
    try:
        command(home, seat, "wish", wish, "--read", "waiting: the api", "--wait", "sense:api~/^200$/")
        wait_until(lambda: sum(f.kind == "sense.said" for f in read_facts(home)) == 3, 10, "lines not heard")
        [letter] = told(home)
        assert "sense api said: 200" in letter.data["body"]
        command(home, seat, "sense", "api", "--stop")
        wait_until(lambda: any(f.kind == "sense.exited" for f in read_facts(home)), 10, "stop did not end it")
        [ended] = [f for f in read_facts(home) if f.kind == "sense.exited"]
        assert ended.data["why"] == "stopped"
    finally:
        _end(run)


def test_a_periodic_sense_says_only_what_changed(ledger, tmp_path):
    home, seat = ledger
    state = tmp_path / "state"
    state.write_text("502")
    command(home, seat, "sense", "health", "--every", "5s", "--for", "1m", "--",
            sys.executable, "-c", f"print(open({str(state)!r}).read())")
    run = _run(home, "health")
    try:
        wait_until(lambda: any(f.kind == "sense.said" for f in read_facts(home)), 10, "first reading")
        state.write_text("200")
        wait_until(lambda: sum(f.kind == "sense.said" for f in read_facts(home)) == 2, 15, "the change")
        said = [f.data["line"] for f in read_facts(home) if f.kind == "sense.said"]
        assert said == ["502", "200"]
    finally:
        _end(run)


def test_a_runner_that_died_is_an_outcome(ledger):
    home, seat = ledger
    wish = heard(home, seat, "Watch the logs")
    command(home, seat, "sense", "tail", "--", sys.executable, "-c", "import time; time.sleep(20)")
    run = _run(home, "tail")
    command(home, seat, "expect", "sense:tail", "--wish", wish)
    os.killpg(run.data["pid"], signal.SIGKILL)
    letters = []
    wait_until(lambda: letters.extend(told(home)) or letters, 10, "no notice for a dead runner")
    assert "sense tail died without an exit" in letters[0].data["body"]


def test_expect_finds_the_one_open_wish_or_names_them(ledger):
    home, seat = ledger
    first = heard(home, seat, "One")
    out = command(home, seat, "expect", "at:+1h")
    assert out == first
    assert view(home, first).reads[-1]["wait"]["on"].startswith("at:")
    heard(home, seat, "Two")
    refusal = command(home, seat, "expect", "at:+1h", ok=False)
    assert "2 open wishes" in refusal and first in refusal


def _end(run):
    try:
        os.killpg(run.data["pid"], signal.SIGKILL)
    except ProcessLookupError:
        pass
