"""max_held: past the limit, the body held longest leaves at its stop hook; work is never cut."""
import json
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from brr.loom.runtime import jack, loom, runs, usage
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import inject_letter
from brr.loom.runtime.port import render_boundary
from test_never_quit import worker  # noqa: F401  (fixture)


def _state(room):
    return json.loads((room / "port/jack-state.json").read_text())


def test_a_held_body_marks_when_it_parked_and_leaves_once_displaced(worker, monkeypatch):
    room, now = worker
    monkeypatch.setattr(usage, "dry_until", lambda *args: None)
    sleep = jack.time.sleep

    def displace_later(seconds):
        sleep(seconds)
        if now[0] >= 600:
            (room / "port" / jack.DISPLACED).write_text("6 live bodies, max_held 5\n")

    monkeypatch.setattr(jack.time, "sleep", displace_later)
    assert jack.execute("stop", room, "{}") == ""
    assert now[0] == pytest.approx(600, abs=1)
    assert _state(room)["held_at"]


def test_a_keepalive_turn_keeps_the_held_mark_and_real_work_clears_it(worker, monkeypatch):
    room, _now = worker
    monkeypatch.setattr(usage, "dry_until", lambda *args: None)
    json.loads(jack.execute("stop", room, "{}"))  # keepalive block at the wait
    first = _state(room)["held_at"]
    json.loads(jack.execute("stop", room, "{}"))
    assert _state(room)["held_at"] == first
    jack.execute("post", room, json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
    assert not _state(room).get("held_at")


def test_a_displaced_body_with_a_letter_owed_takes_the_letter(worker, monkeypatch):
    room, _now = worker
    monkeypatch.setattr(usage, "dry_until", lambda *args: None)
    (room / "port" / jack.DISPLACED).write_text("x\n")
    root = room.parent.parent
    letter = inject_letter(root, to="thread:work", body="One more thing")
    from brr.loom.runtime.ledger import read_facts
    fact = next(f for f in read_facts(Home(root)) if f.id == letter)
    (room / "port/in/boundary.md").write_text(
        render_boundary("s-ab12-aaaaaa", 1, "work", [fact], set(), {}))
    result = json.loads(jack.execute("stop", room, "{}"))
    assert result["decision"] == "block"
    assert "One more thing" in result["reason"]
    assert not (room / "port" / jack.DISPLACED).exists()
    assert not _state(room).get("held_at")


@pytest.fixture
def held(tmp_path, monkeypatch):
    """Six live non-inbox bodies plus the inbox's; which are held is set per test."""
    root = tmp_path / "home"
    (root / "loom").mkdir(parents=True)
    (root / "loom/install-id").write_text("ab12\n")
    (root / "self/threads/inbox").mkdir(parents=True)
    home = Home(root)
    holder = {"inbox": ("s-ab12-inbox0", 9)}
    holder.update({f"t{i}": (f"s-ab12-body0{i}", 1) for i in range(6)})
    for strand, _gen in holder.values():
        (home.room(strand) / "port").mkdir(parents=True)
    monkeypatch.setattr(loom, "fold", lambda facts: SimpleNamespace(holder=holder))
    monkeypatch.setattr(loom, "body_alive", lambda room: True)

    def hold(strand, at):
        (home.room(strand) / "port/jack-state.json").write_text(json.dumps({"held_at": at}))

    def limit(n):
        (root / "loom/config.toml").write_text(f"max_held = {n}\n")

    return home, hold, limit


def _displaced(home):
    return sorted(p.parent.parent.name for p in home.root.glob("rooms/*/port/displaced"))


def test_unset_max_held_displaces_nothing(held):
    home, hold, _limit = held
    for i in range(6):
        hold(f"s-ab12-body0{i}", 100 + i)
    loom._displace(home, [])
    assert _displaced(home) == []


def test_over_the_limit_the_longest_held_leaves_and_the_inbox_is_not_counted(held):
    home, hold, limit = held
    limit(4)
    hold("s-ab12-inbox0", 1)  # held longest of all, never displaced
    hold("s-ab12-body03", 50)
    hold("s-ab12-body01", 10)
    hold("s-ab12-body05", 30)
    loom._displace(home, [])
    # 6 live past the inbox, limit 4: the two held longest go.
    assert _displaced(home) == ["s-ab12-body01", "s-ab12-body05"]
    # A second tick before they leave marks no one else.
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body01", "s-ab12-body05"]


def test_working_bodies_are_never_displaced(held):
    home, hold, limit = held
    limit(2)
    hold("s-ab12-body02", 10)  # the only parked body
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body02"]


@pytest.fixture
def start_run(held):
    """A run of a thread still going, as the run verb records it, with a real detached process."""
    home, _hold, _limit = held
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], start_new_session=True)

    def start(thread, rid):
        folder = home.root / "loom/jobs" / rid
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({
            "id": rid, "thread": thread, "strand": "", "name": "ci", "started": "2026-12-26T08:32:36Z",
            "exit": str(folder / "exit"), "log": str(folder / "output.log"), "pid": proc.pid}))
        assert rid in [meta["id"] for meta in runs.in_flight(home, thread)]
        return folder / "exit"

    yield start
    proc.kill()
    proc.wait()


def test_a_body_that_only_just_parked_is_not_displaced(held):
    home, hold, limit = held
    limit(5)
    now = time.time()
    hold("s-ab12-body01", now - 2)
    loom._displace(home, [])
    assert _displaced(home) == []
    hold("s-ab12-body01", now - loom.YIELD_AFTER - 1)
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body01"]


def test_a_body_holding_on_its_own_run_is_the_last_to_be_displaced(held, start_run):
    home, hold, limit = held
    limit(5)
    now = time.time()
    start_run("t1", "r-aaaaaaaaaa")
    hold("s-ab12-body01", now - loom.RUN_HOLD - 60)  # held longest, on its own run
    hold("s-ab12-body02", now - 120)
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body02"]


def test_a_run_protects_its_holder_for_run_hold_and_no_longer(held, start_run):
    home, hold, limit = held
    limit(5)
    now = time.time()
    start_run("t1", "r-aaaaaaaaaa")
    hold("s-ab12-body01", now - loom.RUN_HOLD + 60)
    loom._displace(home, [])
    assert _displaced(home) == []  # the only parked body: the loom stays one over
    hold("s-ab12-body01", now - loom.RUN_HOLD - 1)
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body01"]


def test_once_its_run_has_ended_a_held_body_is_displaced_as_any_other(held, start_run):
    home, hold, limit = held
    limit(5)
    marker = start_run("t1", "r-aaaaaaaaaa")
    hold("s-ab12-body01", time.time() - 120)
    loom._displace(home, [])
    assert _displaced(home) == []
    marker.write_text("0\n")
    loom._displace(home, [])
    assert _displaced(home) == ["s-ab12-body01"]


def test_the_board_cost_churn_of_december_26_displaces_nobody(held, start_run, monkeypatch):
    """loom.log 08:33Z to 08:43Z: max_held 2, three live, two at work, board-cost parking on its
    run. Four displacements then, each one to two seconds after a park, and four cold boots."""
    home, hold, limit = held
    limit(5)  # six live: one over, the other five at work
    clock = [0.0]
    monkeypatch.setattr(loom.time, "time", lambda: clock[0])
    base = 1798273980.0  # 08:33:00Z
    # park, the run's end, both in seconds after 08:33:00Z, from the rooms' jack states and exit files
    parks = [(18.0, None),      # a stop that reported older ended runs at :21, clearing the marker
             (28.5, 44.0),      # r-j5lb565tlr
             (194.7, 202.4),    # r-gqlavy4uzt
             (595.2, 1507.3)]   # r-hn510hzww9, a CI watch; followed here to 08:43:40Z
    for n, (park, end) in enumerate(parks):
        marker = start_run("t1", f"r-{n:010d}") if end else None
        hold("s-ab12-body01", base + park)
        until = min(end or 21.0, 640.0)
        while park <= until:
            clock[0] = base + park + 1.0
            loom._displace(home, [])
            assert _displaced(home) == [], f"displaced {park:.0f} s after 08:33:00Z"
            park += 2.0
        if end and end < 640.0:
            marker.write_text("0\n")
        hold("s-ab12-body01", None)  # the run's end, or its report, is work: the mark goes


def test_a_stop_that_reports_an_ended_run_clears_the_marker_and_parks_anew(worker, monkeypatch):
    """Why 08:33:20Z and 08:33:30Z both logged the same strand: the stop answers an ended run
    before it reads the marker, so the body went back to work and its next park was a new hold."""
    room, _now = worker
    monkeypatch.setattr(usage, "dry_until", lambda *args: None)
    monkeypatch.setattr(jack, "_runs_pending", lambda room: (1, 0))
    monkeypatch.setattr(jack, "_attach_runs", lambda room, out, *args: out)
    (room / "port" / jack.DISPLACED).write_text("3 live bodies, max_held 2\n")
    assert json.loads(jack.execute("stop", room, "{}"))["decision"] == "block"
    assert not (room / "port" / jack.DISPLACED).exists()
    assert not _state(room).get("held_at")


def test_a_parked_body_warm_past_the_limit_leaves_and_live_ones_stay(held):
    home, hold, _limit = held
    now = time.time()
    (home.root / "loom/config.toml").write_text("warm_body_seconds = 1800\n")
    hold("s-ab12-inbox0", now - 7200)  # the home thread is never released
    hold("s-ab12-body01", now - 3600)  # parked past the limit: leaves
    hold("s-ab12-body02", now - 60)  # parked just now: stays
    # In a live chat turn, even a warm body stays.
    (home.room("s-ab12-body03") / "port/jack-state.json").write_text(
        json.dumps({"held_at": now - 3600, "turn_open": True}))
    loom._release_warm(home, [])
    assert _displaced(home) == ["s-ab12-body01"]
    loom._release_warm(home, [])
    assert _displaced(home) == ["s-ab12-body01"]


def test_a_working_body_is_never_released_though_it_has_no_held_at(held):
    home, hold, _limit = held
    now = time.time()
    (home.root / "loom/config.toml").write_text("warm_body_seconds = 1800\n")
    hold("s-ab12-body01", now - 3600)
    (home.room("s-ab12-body02") / "port/jack-state.json").write_text(
        json.dumps({"held_at": None, "turn_open": True}))
    loom._release_warm(home, [])
    assert _displaced(home) == ["s-ab12-body01"]


def test_warm_body_seconds_zero_releases_nothing(held):
    home, hold, _limit = held
    (home.root / "loom/config.toml").write_text("warm_body_seconds = 0\n")
    hold("s-ab12-body01", 1)
    loom._release_warm(home, [])
    assert _displaced(home) == []


def test_the_default_warm_limit_is_thirty_minutes(held):
    home, hold, _limit = held
    now = time.time()
    hold("s-ab12-body01", now - 3600)
    hold("s-ab12-body02", now - 60)
    loom._release_warm(home, [])
    assert _displaced(home) == ["s-ab12-body01"]
