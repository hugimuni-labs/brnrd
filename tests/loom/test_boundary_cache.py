"""A boundary is rendered again only when something it read changed (loom-cpu).

Every production render is compared with a fresh one: a kept boundary is
byte-equal to the uncached render, and each input the render reads (the
ledger, main, a child's liveness and jack state, the gauge) re-renders it.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import time

from brr.daemon2.facts import Fact
from brr.loom.runtime import idle, ledger, loom, port
from brr.loom.runtime.home import Home
from brr.loom.runtime.loom import tick_once
from brr.loom.runtime.router import Router
from brr.loom.runtime.selfrepo import _commit, git

from _step import write_thread


import pytest


@pytest.fixture(autouse=True)
def _no_live_gauge_refresh(monkeypatch):
    """A stale or absent gauge starts ``usage._refresh`` on a thread, and that thread runs
    the real collector, reads the gauge file outside the tick's cache and rewrites it.
    Under a counted ``read_text`` or a watched render, its timing decided the result
    (main red at aff0baa9 and 4d6d3389). These tests write the gauge file themselves."""
    from brr.loom.runtime import usage

    def refreshed(path, *args):
        usage._REFRESHING.discard(path)
        usage._STARTED.pop(path, None)

    monkeypatch.setattr(usage, "_refresh", refreshed)

LABEL = "\n\nLoom-Label: taint=0; audience=self\n"
CHILD = "---\nid: c-1\nstatus: open\ntense: plan\nopened-by: thread:w-1\n---\n# child\n"


@pytest.mark.parametrize("compact", [False, True], ids=["ledger-view", "checkpointed"])
def test_kept_boundary_equals_a_fresh_render_and_every_input_re_renders(tmp_path, monkeypatch, compact):
    """``compact``: with a checkpoint on disk the tick runs on ``SharedFacts``, not a
    ``LedgerView``. Keyed on the type, the cache was skipped there and every live
    boundary re-rendered on every tick (2026-12-21, about 11 s of each minute)."""
    # Fake rooms lack self clones. Their cite errors append to the loom log.
    monkeypatch.setattr(loom, "_log", lambda *args: None)
    # The header clock is sampled on render and is independent of cache inputs.
    stamp = port.clock()
    now = [100.0]
    monkeypatch.setattr(loom, "_live_observation_time", lambda: now[0])
    monkeypatch.setattr(port, "clock", lambda: stamp)
    root = tmp_path / "home"
    write_thread(root, "w-1", "# parent\n", "quit-now", wait="0")
    write_thread(root, "c-1", CHILD, "quit-now", wait="0")
    home = Home(root)
    router = Router(home)
    tick_once(home, {}, "fake", "haiku", router)
    router.clock = lambda: router.lease.until - router.config.router_ttl
    install = home.install_id()
    parent, child = f"s-{install}-parent", f"s-{install}-child"
    for strand, thread in ((parent, "w-1"), (child, "c-1")):
        ledger.append(home, Fact(kind="lease", by=f"loom:{install}", data={
            "strand": strand, "thread": thread, "gen": 1,
            "router_gen": router.lease.gen, "install": install}))
        ledger.append(home, Fact(kind="body.started", by=f"loom:{install}", data={
            "strand": strand, "gen": 1, "shell": "fake", "core": "haiku",
            "pid": 0, "readme": "", "lstart": ""}))
        (home.room(strand) / "port/in").mkdir(parents=True)
        # Start with a settled unease receipt so the jack-state changes below
        # are the only inputs moving. Worker publication has its own test.
        idle.publish_unease(home.room(strand), "", "")
    if compact:
        from brr.loom.runtime.threadviews import Checkpointer
        Checkpointer(home).step(force=True)

    renders, real = [], loom._rendered
    parent_cpu = 0.0

    def checked(facts, key, render):
        nonlocal parent_cpu
        before = loom._RENDERS.get(key[0])
        started_cpu = time.thread_time()
        text = real(facts, key, render)
        if key[0] == parent:
            parent_cpu += time.thread_time() - started_cpu
        if loom._RENDERS.get(key[0]) is not before:
            renders.append(key[0])
        assert text.with_budget() == render().with_budget(), "a kept boundary differs from a fresh render"
        return text

    monkeypatch.setattr(loom, "_rendered", checked)
    # The test holds each body's lock itself: a body the loom started for a
    # dead lease would race the liveness this test sets, so a start runs a
    # process that takes no lock and writes no facts.
    started = []

    def spawn(room, *a):
        started.append(subprocess.Popen(["sleep", "600"]))
        return started[-1], open(os.devnull, "ab")

    monkeypatch.setattr(loom, "_spawn", spawn)

    def tick():
        renders.clear()
        tick_once(home, {}, "fake", "haiku", router)
        return parent in renders

    def boundary():
        return (home.room(parent) / "port/in/boundary.md").read_text()

    held = (home.room(child) / ".body").open("a")
    with (home.room(parent) / ".body").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert tick()
        assert "opened: c-1 holding" in boundary()
        if compact:
            from brr.loom.runtime.routerviews import SharedFacts
            assert isinstance(router.shared, SharedFacts), "the tick did not run on the checkpoint"
        assert not any(tick() for _ in range(3)), "an idle tick re-rendered"

        # A renewal is the one append no boundary reads.
        ledger.append(home, Fact(kind="router.renewed", by=f"loom:{install}", id="renewal:test",
                                 data={"gen": 0}, hlc=(10**15, 0, install)))
        assert not tick()

        jack_path = home.room(child) / "port/jack-state.json"

        def rewrite(**state):
            fresh = jack_path.with_suffix(".new")
            fresh.write_text(json.dumps(state))
            fresh.replace(jack_path)

        rewrite(stop_blocks=1)
        now[0] += 1
        assert tick()

        misses = 0
        parent_cpu = 0.0
        for i in range(12):
            rewrite(stop_blocks=1, said=[i], told=[i])
            now[0] += 1
            misses += tick()
        print(f"jack rewrites=12 parent misses={misses} render CPU ms={parent_cpu * 1000:.2f}")
        assert misses == 0

        rewrite(stop_blocks=2)
        now[0] += 1
        assert tick()
        rewrite(stop_blocks=2, held_at=1, rest_reason={"gen": 1, "why": "waiting"})
        now[0] += 1
        assert tick()
        rewrite(stop_blocks=2, held_at=1, rest_reason={"gen": 1, "why": "different"})
        now[0] += 1
        assert tick()
        rewrite(stop_blocks=2, held_at=2, rest_reason={"gen": 1, "why": "waiting"})
        now[0] += 1
        assert tick()

        # With an owed letter and no block, only wall time advances past 180 s.
        ledger.append(home, Fact(kind="letter", by="person:test", id="letter-to-child",
                                 data={"id": "letter-to-child", "from": "person:test",
                                       "to": "thread:c-1", "body": "a word for the child"}))
        rewrite()
        with monkeypatch.context() as clock:
            wall = jack_path.stat().st_mtime
            clock.setattr(time, "time", lambda: wall + 179)
            now[0] += 1
            assert tick()
            assert "opened: c-1 working" in boundary()
            wall += 2
            now[0] += 1
            assert tick()
            assert "opened: c-1 idle" in boundary()

        # The child's body ends: the parent sees it (the loom records the end in
        # the same tick, so the ledger revision alone re-renders it here).
        fcntl.flock(held, fcntl.LOCK_UN)
        now[0] += 1
        assert tick()
        assert "opened: c-1 holding" not in boundary()

        # Main moves: a new child landed on main appears in the parent's boundary.
        write_thread(root, "c-2", CHILD.replace("c-1", "c-2"), "quit-now", wait="0")
        now[0] += 1
        assert tick()
        assert "idle: 1 more opened here" in boundary()

        # A letter to the parent's thread is a ledger change: it shows at the very next tick, however long a
        # render is kept (busy-cpu), and the boundary is newer than every ledger file, as the jack's stop reads it.
        monkeypatch.setattr(loom, "RENDER_MAX_AGE", 3600.0)
        ledger.append(home, Fact(kind="letter", by="person:test", id="letter-to-parent",
                                 data={"id": "letter-to-parent", "from": "person:test", "to": "thread:w-1",
                                       "body": "a word for the parent"}))
        assert tick()
        assert "a word for the parent" in boundary()
        rendered = (home.room(parent) / "port/in/boundary.md").stat().st_mtime
        assert all(path.stat().st_mtime <= rendered for path in (root / "ledger/facts").glob("*/*.jsonl"))
        monkeypatch.setattr(loom, "RENDER_MAX_AGE", 30.0)

        # A config change is a file the render opened.
        config = root / "loom/config.toml"
        config.write_text(config.read_text() + "\n# touched\n")
        now[0] += 1
        assert tick()
        assert not tick()

        # The clock is the one input no stat sees: a render is retired after its age.
        monkeypatch.setattr(loom, "RENDER_MAX_AGE", 0.0)
        now[0] += 1
        assert tick()
    held.close()
    for proc in started:
        proc.kill()


def test_a_growing_transcript_keeps_the_render_and_a_watched_file_retires_it(tmp_path, monkeypatch):
    """busy-cpu: a body's transcript grows at every turn; a render that read it was re-rendered at the next tick.
    The spend read from it keeps its own TTL, so it is read but not watched."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    transcript = tmp_path / "claude/projects/-room-self/one.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    watched = tmp_path / "config.toml"
    watched.write_text("a = 1\n")
    facts, renders = object(), []

    def render():
        renders.append(1)
        return transcript.read_text() + watched.read_text()
    key = ("s-aaaa-render", 1)
    loom._rendered(facts, key, render)
    with transcript.open("a") as out:
        out.write("{}\n")
    loom._rendered(facts, key, render)
    assert len(renders) == 1
    watched.write_text("a = 2\n")
    loom._rendered(facts, key, render)
    assert len(renders) == 2


def test_a_module_first_imported_inside_a_render_does_not_retire_it(tmp_path, monkeypatch):
    """A render that imports a module for the first time opens its source and its bytecode.
    Another process importing the same module rewrites the .pyc, and the kept render was thrown away:
    the quiet-ticks test went red on a cold CI checkout under xdist. A data file read beside it still retires it."""
    import importlib
    import importlib.util
    import py_compile
    import sys

    package = tmp_path / "pkg"
    package.mkdir()
    source = package / "late_import_for_render.py"
    source.write_text("VALUE = 1\n")
    data = tmp_path / "order"
    data.write_text("one\n")
    monkeypatch.syspath_prepend(str(package))
    monkeypatch.delitem(sys.modules, "late_import_for_render", raising=False)
    importlib.invalidate_caches()
    facts, renders = object(), []

    def render():
        renders.append(1)
        return str(importlib.import_module("late_import_for_render").VALUE) + data.read_text()
    key = ("s-aaaa-late-import", 1)
    loom._rendered(facts, key, render)
    opened = [path for path in loom._RENDERS[key[0]][2] if "late_import_for_render" in path]
    assert opened == [], "the render watches the module it imported"
    # what a second process does on its own first import: write the bytecode again, a new inode
    compiled = importlib.util.cache_from_source(str(source))
    os.unlink(compiled)
    py_compile.compile(str(source), cfile=compiled)
    os.utime(source, ns=(1, 1))
    loom._rendered(facts, key, render)
    assert len(renders) == 1
    data.write_text("two\n")
    loom._rendered(facts, key, render)
    assert len(renders) == 2


def test_two_boundaries_share_file_reads_and_both_see_replacement(tmp_path, monkeypatch):
    from collections import Counter
    from pathlib import Path
    from types import SimpleNamespace

    from brr.loom.runtime.tick_inputs import tick_inputs

    root = tmp_path / "home"
    for name in ("a", "b"):
        write_thread(root, name, f"# parent {name}\n", "quit-now", wait="0")
        child = CHILD.replace("c-1", f"c-{name}").replace("w-1", name)
        write_thread(root, f"c-{name}", child, "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    opened = [Fact(kind="pr.opened", by=f"loom:{install}", data={
        "thread": f"c-{name}", "repo": "acme/tool", "number": 7, "head": "abc"})
        for name in ("a", "b")]
    facts = ledger.LedgerView(opened)
    cards = root / "loom/prs.json"
    gauges = root / "loom/usage"
    gauges.mkdir()
    sample = gauges / "claude.json"
    reads = Counter()
    original = Path.read_text

    def counted(path, *args, **kwargs):
        if path in (cards, sample):
            reads[path] += 1
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    monkeypatch.setattr(loom, "RENDER_MAX_AGE", 3600)

    def boundaries():
        with tick_inputs():
            result = []
            for name in ("a", "b"):
                strand = f"s-{install}-{name}"
                path = home.room(strand) / "port/in"
                path.mkdir(parents=True, exist_ok=True)
                context = SimpleNamespace(thread=name, fuel="", why="", shell="claude")
                loom._boundary(home, facts, strand, 1, context)
                result.append((path / "boundary.md").read_text())
            return result

    # Both renders register absence, including the render that hit the cache.
    assert all("#7" in text and "session pace:" not in text for text in boundaries())
    for state, left in (("pending", 31), ("green", 52)):
        for path, payload in (
            (cards, {"acme/tool#7": {"state": "open", "ci": state}}),
            (sample, {"at": 100, "windows": [
                {"name": "session", "left_pct": left, "resets_at": "2099-01-01T00:00:00Z"}]}),
        ):
            fresh = path.with_suffix(".new")
            fresh.write_text(json.dumps(payload))
            fresh.replace(path)
        reads.clear()
        rendered = boundaries()
        assert all(f"#7 ready {state}" in text and f"session {left}%" in text for text in rendered)
        assert reads == {cards: 1, sample: 1}
    cards.unlink()
    sample.unlink()
    assert all("#7 ready" not in text and "session pace:" not in text for text in boundaries())


def test_connector_config_snapshot_retires_boundary_when_config_is_replaced(tmp_path):
    from brr.loom.runtime.config import load_config, tick_config
    from brr.loom.runtime.connector import instances
    from brr.loom.runtime.tick_inputs import stat, tick_inputs

    home = Home(tmp_path)
    config = tmp_path / "loom/config.toml"
    config.parent.mkdir()
    alias = tmp_path.parent / (tmp_path.name + "-alias")
    alias.symlink_to(tmp_path, target_is_directory=True)
    facts = object()

    def render():
        return ", ".join(instances(Home(alias)))

    for name in ("first", "second"):
        fresh = config.with_suffix(".new")
        fresh.write_text(f'connectors = ["{name}"]\n')
        fresh.replace(config)
        with tick_config(home.root, load_config(home.root), stat(config)), tick_inputs():
            assert loom._rendered(facts, ("connector-config",), render) == name


def test_quiet_ticks_render_once_and_do_not_glob_the_session_again(tmp_path, monkeypatch):
    """N boundaries, one live strand, nothing moved: one render and one session glob.

    The spend cache is open (TTL 0), which is when main globs again. A new fact
    renders once. A grown session moves the total the budget line prints, and
    the next quiet reads still do not glob. The 5h percent is the gauge file,
    watched by the render, and is not this cache.
    """
    import json
    import re
    import time
    from pathlib import Path
    from types import SimpleNamespace

    from brr.loom.runtime import spend

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    spend._FILES.clear()
    if hasattr(spend, "_SESSIONS"):
        spend._SESSIONS.clear()
    monkeypatch.setattr(spend, "TTL", 0.0)
    monkeypatch.setattr(loom, "RENDER_MAX_AGE", 3600.0)
    now = [time.monotonic()]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    root = tmp_path / "home"
    write_thread(root, "w-1", "# parent\n", "quit-now", wait="0")
    home = Home(root)
    install = home.install_id()
    strand = f"s-{install}-held"
    (home.room(strand) / "port/in").mkdir(parents=True)
    folder = spend.claude_projects() / re.sub(
        r"[^A-Za-z0-9]", "-", str((home.room(strand) / "self").resolve()))
    folder.mkdir(parents=True)

    def row(ident, output):
        usage = {"input_tokens": 0, "cache_read_input_tokens": 0,
                 "cache_creation_input_tokens": 0, "output_tokens": output}
        return json.dumps({"type": "assistant", "message": {"id": ident, "usage": usage}}) + "\n"

    session = folder / "s1.jsonl"
    session.write_text(row("m1", 1000))
    facts = ledger.LedgerView([Fact(kind="lease", by=f"loom:{install}", id="lease-1", data={
        "strand": strand, "thread": "w-1", "gen": 1, "shell": "claude",
        "router_gen": 1, "install": install})])
    context = SimpleNamespace(thread="w-1", fuel="", why="", shell="claude")
    globs, renders = [], []
    real_glob, real_rendered = Path.glob, loom._rendered

    def counted_glob(self, pattern):
        if self == folder and pattern in ("*.jsonl", "*/subagents/*.jsonl"):
            globs.append(pattern)
        return real_glob(self, pattern)

    def counted_rendered(facts, key, render):
        before = loom._RENDERS.get(key[0])
        text = real_rendered(facts, key, render)
        if loom._RENDERS.get(key[0]) is not before:
            renders.append(key[0])
        return text

    monkeypatch.setattr(Path, "glob", counted_glob)
    monkeypatch.setattr(loom, "_rendered", counted_rendered)

    def boundary():
        renders.clear()
        globs.clear()
        loom._boundary(home, facts, strand, 1, context)
        return (home.room(strand) / "port/in/boundary.md").read_text()

    text = boundary()
    assert renders == [strand]
    assert globs, "the first read never globbed the session"
    assert "spent 5k" in text
    for _ in range(4):
        assert boundary() == text
        assert renders == []
        assert globs == []
    facts.append(Fact(kind="note", by="person:test", id="one-fact", data={"re": "x", "why": "done"}))
    boundary()
    assert renders == [strand]
    globs.clear()
    with session.open("a") as handle:
        handle.write(row("m2", 200))
    assert spend.claude_spent(home.room(strand)) == 6_000
    assert globs == []
    # One second past the hold. (x + 60.0) - x reads as under 60.0 for about one start in fifty
    # on a runner whose monotonic clock is small, and the exact edge then holds one more read.
    now[0] += getattr(spend, "HOLD", 60.0) + 1.0
    boundary()
    assert globs, "the hold backstop never restated the session"


def test_boundary_keeps_an_atomic_usage_rewrite_with_the_same_fuel(tmp_path):
    from types import SimpleNamespace

    root = tmp_path / "home"
    write_thread(root, "usage", "# usage\n", "quit-now", wait="0")
    home = Home(root)
    strand = f"s-{home.install_id()}-usage"
    (home.room(strand) / "port/in").mkdir(parents=True)
    usage = root / "loom/usage"
    usage.mkdir()
    sample = usage / "claude.json"
    context = SimpleNamespace(thread="usage", fuel="", why="", shell="")
    facts = ledger.LedgerView([])

    def render():
        loom._boundary(home, facts, strand, 1, context)
        return loom._RENDERS[strand]

    def update(percent, metadata, session=80):
        fresh = usage / "claude.new"
        fresh.write_text(json.dumps({"at": 100, "metadata": metadata, "windows": [
            {"name": "week", "left_pct": percent, "resets_at": "2099-01-01T00:00:00Z"},
            {"name": "session", "left_pct": session, "resets_at": "1970-01-01T00:05:00Z"},
        ]}))
        fresh.replace(sample)
        return render()

    first = update(52, "before")
    assert "claude week 52%" in first[4].with_budget()
    assert "5h claude: 80% left" in first[4].with_budget()
    assert update(52, "new collector metadata") is first

    changed_week = update(51, "new collector metadata")
    assert changed_week is not first
    assert "claude week 51%" in changed_week[4].with_budget()

    # The expired session is omitted from lapsing fuel, but burn still shows it.
    changed_session = update(51, "new collector metadata", session=79)
    assert changed_session is not changed_week
    assert "5h claude: 79% left" in changed_session[4].with_budget()

    sample.unlink()
    removed = render()
    assert removed is not changed_session
    assert "5h claude:" not in removed[4].with_budget()
