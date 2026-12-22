"""Waits made of several conditions, and the kept ``sense:`` leaf.

The ``sense`` verb was removed with the old wait verbs (a command is now a
``brnrd runtime run``); a park already made on ``sense:<name>`` still judges
from the sense facts in the ledger.
"""

from datetime import datetime, timezone
import subprocess
import sys

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import senses, waits
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.registry import admit, UndeclaredFact

from test_waits import told
from test_wishes import command, heard, ledger  # noqa: F401 (fixture)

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


def test_an_existing_sense_park_still_judges_from_the_ledger(ledger):
    home, _seat = ledger
    append(home, Fact(kind="sense", by="strand:s-x", id="sense:old-1", at="2026-12-11T18:00:00Z", data={
        "sense": "work/api", "thread": "work", "command": "true", "every": 0, "for": 0,
        "lines": None, "pid": 0, "install": home.install_id(), "log": ""}))
    append(home, Fact(kind="sense.exited", by="loom:aaaa", id="sense.exited:sense:old-1",
                      at="2026-12-11T18:01:00Z", data={
                          "sense": "work/api", "run": "sense:old-1", "code": 0, "last": "200 ok", "why": "exited"}))
    facts = read_facts(home)
    said, hoped = senses.judge(facts, "sense:work/api", "2026-12-11T19:00:00Z", home)
    assert hoped and "exited 0: 200 ok" in said
    said, hoped = senses.judge(facts, "sense:work/api~/^200$/", "2026-12-11T19:00:00Z", home)
    assert not hoped and "no line matching /^200$/" in said


def test_an_existing_sense_regex_park_reads_the_said_line(ledger):
    home, _seat = ledger
    append(home, Fact(kind="sense", by="strand:s-x", id="sense:old-2", at="2026-12-11T18:00:00Z", data={
        "sense": "work/api", "thread": "work", "command": "true", "every": 0, "for": 0,
        "lines": r"^\d{3}$", "pid": 0, "install": home.install_id(), "log": ""}))
    append(home, Fact(kind="sense.said", by="loom:aaaa", id="sense.said:sense:old-2#1",
                      at="2026-12-11T18:01:00Z", data={
                          "sense": "work/api", "run": "sense:old-2", "line": "200", "code": 0}))
    said, hoped = senses.judge(read_facts(home), "sense:work/api~/^200$/", "2026-12-11T19:00:00Z", home)
    assert hoped and said == "sense api said: 200"


def test_a_sense_runner_that_died_without_an_exit_still_wakes_its_park(ledger):
    """The kept sense: leaf: a runner that died with no sense.exited still wakes its park."""
    home, seat = ledger
    wish = heard(home, seat, "Watch the logs")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    append(home, Fact(kind="sense", by="strand:s-aaaa-test", id="sense:died-1",
                      at="2026-12-11T18:00:00Z", data={
                          "sense": "work/tail", "thread": "work", "command": "true", "every": 0,
                          "for": 0, "lines": None, "pid": dead.pid, "install": home.install_id(), "log": ""}))
    command(home, seat, "wish", wish, "--read", "waiting: the tail", "--wait", "sense:work/tail")
    [letter] = told(home)
    assert "sense tail died without an exit" in letter.data["body"]
