"""Under memory pressure a second worker body waits; the inbox and a first worker start (memory.py)."""

import json
import os
import signal
import time
from types import SimpleNamespace

import pytest

from brr.loom.runtime import loom as loom_module
from brr.loom.runtime import memory
from brr.loom.runtime.health import body_line
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import inject_letter, read_facts
from brr.loom.runtime.loom import MEMORY_WORD
from brr.loom.runtime.selfrepo import _commit, git

from _step import Loom, kill_bodies, wait_until, write_thread

MB = 1024 ** 2
GB = 1024 ** 3


@pytest.fixture
def kernel(monkeypatch):
    read = {"now": (memory.CRITICAL, (4 * GB, 1 * GB))}
    monkeypatch.setattr(memory, "reading", lambda: read["now"])
    monkeypatch.setattr(memory, "EVERY", 0.0)
    monkeypatch.setattr(memory, "footprints", lambda: [
        ("/L/CoreSimulator/Volumes/iOS/usr/libexec/backboardd", 1100 * MB),
        ("/L/CoreSimulator/Devices/A/data/SpringBoard", 1000 * MB),
        ("/Applications/Safari.app/Contents/MacOS/Safari", 600 * MB), ("/bin/zsh", 3 * MB)])
    memory._LAST.clear()
    return read


@pytest.mark.parametrize("level, total, used, holds", [
    (memory.NORMAL, 8, 8.0, False),
    # macOS grows the swap total on demand: 3.8 of 4 GB is the 11-01 iMac at work, not short.
    (memory.WARN, 4, 3.8, False),
    (memory.WARN, 8, 6.0, False),
    (memory.WARN, 8, 7.0, True),
    (memory.CRITICAL, 4, 0.0, True),
])
def test_the_floor_holds_at_critical_and_at_warn_past_an_absolute_swap(level, total, used, holds):
    assert (memory.judge((level, (total * GB, int(used * GB)))) is not None) is holds
    assert memory.judge(None) is None


def test_memory_swap_gb_moves_the_warn_bar(tmp_path, kernel):
    from brr.loom.runtime.config import load_config
    root = tmp_path / "home"
    write_thread(root, "work", "# work", "quit-now", wait="0")
    kernel["now"] = (memory.WARN, (8 * GB, 3 * GB))
    assert memory.pressed(root) is None
    with (root / "loom/config.toml").open("a") as cfg:
        cfg.write("memory_swap_gb = 2\n")
    assert load_config(root).memory_swap_gb == 2
    assert memory.pressed(root) is not None


def _starts(looming, *threads):
    """Body starts on ``threads``; the inbox may start again for a loom notice."""
    facts = looming.facts()
    on = {f.data["strand"] for f in facts if f.kind == "lease" and f.data.get("thread") in threads}
    return len([f for f in facts if f.kind == "body.started" and f.data.get("strand") in on])


def test_at_critical_the_inbox_and_a_first_worker_start_and_a_second_worker_waits(tmp_path, kernel):
    root = tmp_path / "home"
    write_thread(root, "inbox", "# inbox", "quit-now", wait="0")
    write_thread(root, "one", "# one", "hold", wait="0")
    write_thread(root, "two", "# two", "quit-now", wait="0")
    looming = Loom(root, tick=0.02)
    looming.start()
    try:
        inject_letter(root, to="thread:inbox", body="the inbox always starts")
        inject_letter(root, to="thread:one", body="the first worker starts")
        wait_until(lambda: _starts(looming, "inbox") >= 1 and _starts(looming, "one") == 1, 10, looming.dump)
        inject_letter(root, to="thread:two", body="a second worker waits")
        wait_until(lambda: any(f.kind == "body.pending" and f.data.get("why") for f in looming.facts()),
                   10, looming.dump)
        time.sleep(0.5)  # a few more ticks under the floor
        assert _starts(looming, "two") == 0
        [pending] = [f for f in looming.facts() if f.kind == "body.pending" and f.data.get("why")]
        assert pending.data["why"].startswith("memory pressure critical; swap 1024 of 4096 MB used")
        [line] = [body_line(looming.facts(), Home(root).install_id())]
        assert "swap 1024 of 4096 MB used; held by CoreSimulator 2100 MB (2), Safari 600 MB for" in line
        kernel["now"] = (memory.WARN, (4 * GB, 2 * GB))
        wait_until(lambda: _starts(looming, "two") == 1
                   and any(f.kind == "loom.recovered" for f in looming.facts()), 15, looming.dump)
    finally:
        looming.halt()
    assert not looming.errors


def test_under_pressure_queued_workers_start_one_after_another_oldest_first(tmp_path, kernel):
    """No reading changes here: each start follows only the end of the worker before it."""
    root = tmp_path / "home"
    names = ["one", "two", "three", "four"]
    for name in names:
        write_thread(root, name, f"# {name}", "hold", wait="0")
    looming = Loom(root, tick=0.02)
    looming.start()

    def pid(thread):
        facts = looming.facts()
        on = {f.data["strand"] for f in facts if f.kind == "lease" and f.data.get("thread") == thread}
        return next(f.data["pid"] for f in facts if f.kind == "body.started" and f.data["strand"] in on)

    def leased(thread):
        return any(f.kind == "lease" and f.data.get("thread") == thread for f in looming.facts())
    try:
        for name in names:
            inject_letter(root, to=f"thread:{name}", body="work")
            wait_until(lambda: leased(name), 10, looming.dump)
        wait_until(lambda: _starts(looming, "one") == 1, 10, looming.dump)
        for ended, starts in zip(names, names[1:]):
            time.sleep(0.3)  # several ticks: the queue holds while the worker lives
            assert _starts(looming, starts) == 0
            # Settled first, so the ended thread does not queue again behind the others.
            readme = root / "self/threads" / ended / "README.md"
            readme.write_text(readme.read_text().replace("status: open", "status: settled"))
            git(root / "self", "add", "threads")
            _commit(root / "self", f"Settle {ended}.\n\nLoom-Label: taint=0; audience=self\n")
            os.killpg(pid(ended), signal.SIGKILL)
            wait_until(lambda: _starts(looming, starts) == 1, 15, looming.dump)
        assert not any(f.kind == "loom.recovered" and f.data.get("step") == "memory" for f in looming.facts())
    finally:
        looming.halt()
    assert not looming.errors


def test_through_the_loop_a_resting_worker_leaves_and_the_waiting_one_starts(tmp_path, kernel, monkeypatch):
    """A real body in its real stop hook: nothing here ends it but the loom's marker."""
    monkeypatch.setattr(loom_module, "YIELD_AFTER", 0.5)
    root = tmp_path / "home"
    write_thread(root, "one", "# one", "answer-fast", wait="60")
    write_thread(root, "two", "# two", "hold", wait="0")
    looming = Loom(root, tick=0.02)
    looming.start()
    try:
        inject_letter(root, to="thread:one", body="answer, then rest")
        wait_until(lambda: _starts(looming, "one") == 1, 10, looming.dump)
        inject_letter(root, to="thread:two", body="waits its turn")
        wait_until(lambda: _starts(looming, "two") == 1, 30, looming.dump)
        facts = looming.facts()
        assert any(f.kind == "body.pending" and f.data.get("why") for f in facts)  # it did wait
        [first] = [f.data["strand"] for f in facts if f.kind == "lease" and f.data.get("thread") == "one"]
        [ended] = [f for f in facts if f.kind == "body.exited" and f.data["strand"] == first]
        [second] = [f for f in facts if f.kind == "body.started" and f.data["strand"] != first]
        assert ended.at <= second.at
        assert f"yield {first} thread one" in (root / "loom/loom.log").read_text()
        assert not any(f.kind == "loom.recovered" and f.data.get("step") == "memory" for f in facts)
    finally:
        looming.halt()
        kill_bodies(looming)
    assert not looming.errors


@pytest.fixture
def crew(tmp_path, monkeypatch, kernel):
    """Threads with a jack state each; ``live`` says which hold a body, the rest wait."""
    root = tmp_path / "home"
    (root / "loom").mkdir(parents=True)
    (root / "loom/install-id").write_text("ab12\n")
    (root / "loom/config.toml").write_text("")
    (root / "self/threads/inbox").mkdir(parents=True)
    home = Home(root)
    holder = {name: (f"s-ab12-{name}00", 1) for name in ("inbox", "one", "two", "three")}
    live = {"inbox", "one", "two"}
    for strand, _gen in holder.values():
        (home.room(strand) / "port").mkdir(parents=True)
    monkeypatch.setattr(loom_module, "fold", lambda facts: SimpleNamespace(holder=holder))
    monkeypatch.setattr(loom_module, "body_alive", lambda room: room.name[7:-2] in live)

    def jack(name, **state):
        (home.room(holder[name][0]) / "port/jack-state.json").write_text(json.dumps(state))

    def left():
        loom_module._yield_turn(home, [])
        return sorted(p.parent.parent.name[7:-2] for p in root.glob("rooms/*/port/displaced"))
    return jack, left, live


def test_resting_workers_leave_for_one_that_waits_and_the_inbox_stays(crew):
    jack, left, _live = crew
    old = time.time() - 600
    for name in ("inbox", "one", "two"):
        jack(name, held_at=old, turn_open=False)
    assert left() == ["one", "two"]


@pytest.mark.parametrize("state", [
    {"turn_open": True}, {"held_at": 1.0, "turn_open": True}, {"held_at": "now", "turn_open": False}])
def test_nobody_leaves_while_a_worker_works_or_has_only_just_stopped(crew, state):
    jack, left, _live = crew
    jack("one", held_at=time.time() - 600, turn_open=False)
    jack("two", **{**state, **({"held_at": time.time()} if state.get("held_at") == "now" else {})})
    assert left() == []


def test_nobody_leaves_with_no_one_waiting_or_no_pressure(crew, kernel):
    jack, left, live = crew
    for name in ("one", "two"):
        jack(name, held_at=time.time() - 600, turn_open=False)
    live.add("three")
    jack("three", held_at=time.time() - 600, turn_open=False)
    assert left() == []
    live.discard("three")
    kernel["now"] = (memory.NORMAL, (4 * GB, 1 * GB))
    assert left() == []


def test_a_person_held_by_the_floor_hears_one_word_per_episode(tmp_path, monkeypatch, kernel):
    """The person's DM is faked; the hold, its episode and the notice are the loop's own."""
    from brr.loom.runtime import loom as loom_module
    root = tmp_path / "home"
    write_thread(root, "one", "# one", "hold", wait="0")
    write_thread(root, "two", "# two", "quit-now", wait="0")
    letters = []
    monkeypatch.setattr(loom_module, "_person_dms", lambda home, facts, thread: [
        (f, "fake") for f in facts if thread == "two" and f.kind == "letter" and f.data.get("id") in letters])
    looming = Loom(root, tick=0.02)
    looming.start()
    words = lambda: [f for f in looming.facts() if f.kind == "letter" and f.id.startswith("loom/memory-") and f.data.get("notice")]
    try:
        inject_letter(root, to="thread:one", body="busy")
        wait_until(lambda: _starts(looming, "one") == 1, 10, looming.dump)
        letters.append(inject_letter(root, to="thread:two", body="are you there?"))
        wait_until(lambda: len(words()) == 1, 10, looming.dump)
        letters.append(inject_letter(root, to="thread:two", body="hello?"))
        time.sleep(0.5)  # more ticks under the floor, a second letter in the same episode
        [word] = words()
        assert word.data["to"] == "fake" and MEMORY_WORD in word.data["body"]
        [held] = [f for f in looming.facts() if f.kind == "letter" and f.id.startswith("loom/memory-held-")]
        assert held.data["to"] == "thread:inbox"
        assert "Thread two starts when the live worker ends or memory pressure clears (memory pressure critical" in held.data["body"]
        assert "brnrd runtime threads --force two" in held.data["body"]
        assert _starts(looming, "two") == 0
    finally:
        looming.halt()
    assert not looming.errors


def test_memory_floor_off_starts_under_pressure(tmp_path, kernel):
    root = tmp_path / "home"
    write_thread(root, "work", "# work", "quit-now", wait="0")
    with (root / "loom/config.toml").open("a") as cfg:
        cfg.write('memory_floor = "off"\n')
    inject_letter(root, to="thread:work", body="go anyway")
    looming = Loom(root, tick=0.02)
    looming.start()
    try:
        wait_until(lambda: any(f.kind == "body.started" for f in looming.facts()), 10, looming.dump)
    finally:
        looming.halt()
    facts = read_facts(Home(root))
    assert not any(f.kind == "loom.degraded" and f.data.get("step") == "memory" for f in facts)
    assert not any(f.kind == "body.pending" and f.data.get("why") for f in facts)


@pytest.mark.skipif(memory.sys.platform != "darwin", reason="the kernel read is darwin's")
def test_the_kernel_read_is_one_of_its_levels():
    memory._LAST.clear()
    level, swap = memory.reading()
    assert level in {memory.NORMAL, memory.WARN, memory.CRITICAL}
    assert swap is None or swap[1] <= swap[0]


def test_status_names_the_hold(tmp_path, kernel, capsys):
    from brr.loom.runtime import service
    root = tmp_path / "home"
    write_thread(root, "work", "# work", "quit-now", wait="0")
    kernel["now"] = (memory.WARN, (8 * GB, 7 * GB))
    service._print_status(state="running", pid=1, home=root)
    assert "held: memory pressure warn, swap 7.0 GB, workers start one at a time; held by CoreSimulator 2100 MB (2), Safari 600 MB" in capsys.readouterr().out
    kernel["now"] = (memory.WARN, (4 * GB, int(3.8 * GB)))
    service._print_status(state="running", pid=1, home=root)
    assert "held:" not in capsys.readouterr().out


@pytest.mark.skipif(memory.sys.platform != "darwin", reason="libproc is darwin's")
def test_footprints_reads_this_process_and_no_arguments():
    memory._LAST.clear()
    found = memory.footprints()
    assert any(size > 5 * MB for _path, size in found)
    assert all(path == "" or path.startswith("/") for path, _size in found)


def test_holders_groups_helpers_drops_small_ones_and_never_raises(monkeypatch):
    monkeypatch.setattr(memory, "footprints", lambda: [
        ("/S/WebKit.framework/XPCServices/com.apple.WebKit.WebContent.xpc/x", 2400 * MB),
        ("/S/WebKit.framework/XPCServices/com.apple.WebKit.GPU.xpc/x", 100 * MB),
        ("/Applications/Chrome.app/C/Frameworks/Chrome Helper.app/C/MacOS/Chrome Helper", 300 * MB),
        ("/Applications/Chrome.app/C/MacOS/Chrome", 200 * MB), ("", 900 * MB), ("/bin/zsh", 5 * MB)])
    assert memory.holders() == "WebKit pages 2500 MB (2), Chrome 500 MB (2)"
    monkeypatch.setattr(memory, "footprints", lambda: 1 / 0)
    assert memory.holders() == ""


def test_worker_exit_between_admissions_does_not_skip_the_oldest(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.tick_inputs import tick_inputs

    home = Home(tmp_path, install="aaaa")
    first = "s-aaaa-first"
    facts = [Fact(kind="lease", by="loom:aaaa",
                  data={"thread": "one", "strand": first, "gen": 1})]
    live = set()
    monkeypatch.setattr(loom_module, "body_alive", lambda room: room.name in live)

    with tick_inputs():
        assert not loom_module._worker_live(home, facts, "s-aaaa-second")
        live.add(first)
        assert loom_module._worker_live(home, facts, "s-aaaa-second")
        live.remove(first)
        assert loom_module._worker_live(home, facts, "s-aaaa-third")
    with tick_inputs():
        assert not loom_module._worker_live(home, facts, "s-aaaa-second")
