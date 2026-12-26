"""The loop waits for news: a ledger write or a connector drop pokes ``loom/wake``."""

import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, usage
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append
from brr.loom.runtime.wake import Wake, path_of, poke, poke_drop

from tests.loom._step import write_thread


def test_a_poke_with_no_loop_listening_is_dropped(tmp_path):
    poke(tmp_path)  # no pipe at all
    wake = Wake(tmp_path)
    wake.close()
    poke(tmp_path)  # a pipe nobody reads
    assert stat.S_ISFIFO(os.lstat(path_of(tmp_path)).st_mode)


def test_wait_returns_on_a_poke_and_runs_out_without_one(tmp_path):
    wake = Wake(tmp_path)
    try:
        began = time.monotonic()
        assert wake.wait(0.3) is False
        assert time.monotonic() - began >= 0.3
        poke(tmp_path)
        poke(tmp_path)
        began = time.monotonic()
        assert wake.wait(5) is True
        assert time.monotonic() - began < 1
        # Both pokes were read at once: the next wait has nothing.
        assert wake.wait(0.05) is False
    finally:
        wake.close()


def test_stop_ends_a_wait_within_a_slice(tmp_path):
    wake = Wake(tmp_path)
    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()
    began = time.monotonic()
    try:
        assert wake.wait(30, stop) is False
        assert time.monotonic() - began < 1
    finally:
        wake.close()


def test_a_file_where_the_pipe_belongs_is_replaced(tmp_path):
    path = path_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("left by something else")
    wake = Wake(tmp_path)
    try:
        assert stat.S_ISFIFO(os.lstat(path).st_mode)
    finally:
        wake.close()


def test_a_ledger_write_from_another_process_pokes(tmp_path):
    home = Home(tmp_path, install="aaaa")
    home.install_id()
    wake = Wake(tmp_path)
    try:
        src = Path(loom.__file__).parents[3]
        code = ("import sys; from brr.daemon2.facts import Fact; from brr.loom.runtime.home import Home; "
                "from brr.loom.runtime.ledger import append; "
                "append(Home(sys.argv[1], install='aaaa'), Fact(kind='note', by='strand:s-x', data={'text': 'hi'}))")
        subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True,
                       env={**os.environ, "PYTHONPATH": str(src)})
        assert wake.wait(30) is True
    finally:
        wake.close()


def test_a_connector_drop_pokes_its_home(tmp_path):
    drop = tmp_path / "loom" / "connectors" / "relay" / "state" / "in"
    drop.mkdir(parents=True)
    wake = Wake(tmp_path)
    try:
        poke_drop(drop)
        assert wake.wait(30) is True
        poke_drop(tmp_path / "elsewhere" / "in")  # not a connector's drop: nothing to poke
        assert wake.wait(0.05) is False
    finally:
        wake.close()


def test_the_loop_rests_a_breath_and_a_write_brings_the_next_pass(tmp_path, monkeypatch):
    write_thread(tmp_path, "brnrd", "Brnrd", "quit-now")
    monkeypatch.setattr(usage, "shells", lambda home: ())
    stop = threading.Event()
    passes: list[float] = []

    def tick(home, *args, **kwargs):
        passes.append(time.monotonic())
        if len(passes) == 3:
            stop.set()

    monkeypatch.setattr(loom, "tick_once", tick)
    runner = threading.Thread(target=loom.run, args=(tmp_path,),
                              kwargs={"stop": stop, "tick": 0.01, "breath": 60})
    runner.start()
    try:
        deadline = time.monotonic() + 30
        while len(passes) < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        # The start writes facts of its own; let those pokes settle into passes.
        settled = len(passes)
        time.sleep(0.5)
        quiet = len(passes)
        assert quiet <= settled + 2  # a quiet home does not tick every 10 ms
        home = Home(tmp_path)
        written = time.monotonic()
        append(home, Fact(kind="note", by="strand:s-x", data={"text": "news"}))
        while len(passes) <= quiet and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(passes) > quiet
        assert passes[quiet] - written < 2  # the write, not the 60 s breath, brought it
    finally:
        stop.set()
        runner.join(10)
    assert not runner.is_alive()


def test_a_finished_gauge_refresh_pokes_the_loop(tmp_path):
    # A start waits on the reading. With the cache shorter than a breath, a pass that
    # only came each breath found every reading stale and refreshed again, forever.
    script = tmp_path / "usage"
    script.write_text(f"#!{sys.executable}\nprint('{{\"windows\": []}}')\n")
    script.chmod(0o755)
    wake = Wake(tmp_path)
    try:
        usage._refresh(tmp_path / "loom/usage/claude.json", script)
        assert wake.wait(1.0, None)
    finally:
        wake.close()


def test_a_finished_forge_poll_pokes_the_loop(tmp_path):
    from brr.loom.runtime.waits import Watcher

    class Forge:
        def pull(self, repo, number):
            return {"state": "merged"}

    wake = Wake(tmp_path)
    try:
        watcher = Watcher(wake=path_of(tmp_path))
        watcher._poll(Forge(), {"pr:o/r#1"})
        assert watcher.states == {"pr:o/r#1": {"state": "merged"}}
        assert wake.wait(1.0, None)
    finally:
        wake.close()


def test_a_body_output_pokes_before_the_ledger_has_ingested_it(tmp_path):
    from brr.loom.runtime.port import write_port
    room = tmp_path / "rooms" / "s-aaaa-test"
    wake = Wake(tmp_path)
    try:
        write_port(room, "note", "---\nkind: note\nid: test\n---\n")
        assert wake.wait(0.1) is True
        assert (room / "port/out/note.md").is_file()
    finally:
        wake.close()
