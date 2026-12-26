"""Loom-home setup shared by the step-1 suite."""

from __future__ import annotations

import threading
import time
import traceback
from pathlib import Path

from brr.loom.runtime.home import Home
from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _ingest, run
from brr.loom.runtime.project import fold, is_notice
from brr.loom.runtime.selfrepo import _commit, git, init_self


def home_with_install(root: Path, install: str) -> Home:
    """Pin the install before any writer opens the test home."""
    path = root / "loom" / "install-id"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        stream.write(install + "\n")
    return Home(root)


def write_thread(root: Path, thread: str, readme: str, policy: str,
                 wait: str = "20") -> None:
    init_self(root)
    cfg = root / 'loom/config.toml'
    if 'connectors =' not in '\n'.join(l for l in cfg.read_text().splitlines() if not l.startswith('#')):
        with cfg.open('a') as stream:
            stream.write('connectors = ["fake"]\n')
    directory = Home(root).thread_dir(thread)
    directory.mkdir(parents=True, exist_ok=True)
    text = readme if readme.endswith("\n") else readme + "\n"
    if not text.startswith("---\n"):
        headline = text.removeprefix("# ")
        text = (f"---\nid: {thread}\nstatus: open\ntense: plan\n---\n# " + headline)
    (directory / "README.md").write_text(text)
    (directory / "policy").write_text(policy.strip() + "\n")
    (directory / "wait").write_text(str(wait).strip() + "\n")
    git(root / "self", "add", "threads")
    _commit(root / "self", f"Seed thread {thread}.\n\nLoom-Label: taint=0; audience=self\n")


def mail(root, facts, thread):
    from brr.loom.runtime.owners import letters_for
    from brr.loom.runtime.lifecycle import main_snapshot
    return letters_for(facts, main_snapshot(Home(root)), thread)


def notices(facts) -> list:
    """What a dashboard shows: the loom's notices no body has settled yet."""
    state = fold(facts)
    return [fact for fact in state.accepted
            if is_notice(fact) and fact.data["id"] not in state.handled]


def hand_note(root: Path, letter_id: str) -> None:
    """The hand tool, exactly as core/loom/README.md gives it to a person."""
    home = Home(root)
    line = ('{"v":1,"id":"hand-' + str(time.time_ns()) + '","kind":"note",'
            '"by":"person:test","at":"2026-10-10T12:00:00+00:00",'
            '"data":{"re":"' + letter_id + '","why":"settled by hand"}}')
    with (home.facts_dir() / "hand.jsonl").open("a") as handle:
        handle.write(line + "\n")


class Loom:
    """A loom loop on a background thread. ``halt`` stops it and drains port/out."""

    def __init__(self, root: Path, tick: float = 0.05):
        self.root = Path(root)
        self.home = Home(self.root)
        self.stop = threading.Event()
        self.errors: list[str] = []
        self.thread = threading.Thread(target=self._run, name="loom-step-1")
        self.tick = tick

    def _run(self) -> None:
        try:
            run(self.root, adapter="fake", tick=self.tick, stop=self.stop)
        except Exception:
            self.errors.append(traceback.format_exc())

    def start(self) -> None:
        self.thread.start()

    def facts(self):
        return read_facts(self.home)

    def halt(self) -> None:
        self.stop.set()
        self.thread.join(timeout=5)
        self.drain()

    def drain(self) -> None:
        for _ in range(50):
            _ingest(self.home)
            if not self.out_files():
                return
            time.sleep(0.02)

    def out_files(self) -> list[Path]:
        rooms = self.root / "rooms"
        if not rooms.is_dir():
            return []
        found = []
        for room in rooms.iterdir():
            out = room / "port" / "out"
            if out.is_dir():
                found.extend(path for path in out.iterdir() if not path.name.startswith("."))
        return found

    def dump(self) -> str:
        lines = ["errors:"]
        lines.extend(self.errors or ["(none)"])
        try:
            facts = self.facts()
        except Exception as exc:
            lines.append(f"facts unreadable: {exc}")
            facts = []
        lines.append("facts:")
        for fact in facts:
            lines.append(f"  {fact.kind} {fact.id} {fact.data}")
        rooms = self.root / "rooms"
        if rooms.is_dir():
            for room in sorted(rooms.iterdir()):
                lines.append(f"room {room.name}")
                for name in ("wake.md", "trace.jsonl", "body.log", "wake-seen"):
                    path = room / "port" / name
                    if path.is_file():
                        text = path.read_text(errors="replace")
                        if name == "body.log" and len(text) > 2000:
                            text = text[-2000:]
                        lines.append(f"--- {name}\n{text}")
                out = room / "port" / "out"
                if out.is_dir():
                    lines.append("out: " + ", ".join(path.name for path in out.iterdir()))
        log = self.root / "loom" / "loom.log"
        if log.is_file():
            lines.append("--- loom.log\n" + log.read_text(errors="replace")[-2000:])
        return "\n".join(lines)


# The shortest a wait may run out. A CI shard with four workers starts a body and gets its
# letter back many times slower than a laptop. It stays under the 20 s a held stop waits by
# default, so a letter that arrives only because the hold ended is still a failure.
FLOOR = 18.0


def wait_until(predicate, timeout: float, dump, *, exact: bool = False) -> None:
    """Return when ``predicate`` holds; fail after ``timeout``, never sooner than ``FLOOR``.

    ``exact`` keeps a shorter limit: for a limit that is itself the claim, or a wait
    that is expected to run out."""
    deadline = time.monotonic() + (timeout if exact else max(timeout, FLOOR))
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    text = dump() if callable(dump) else dump
    raise AssertionError(text)


def kill_bodies(loom):
    """Test teardown, after halt: production halt intentionally leaves bodies."""
    import os
    import signal
    for fact in loom.facts():
        if fact.kind == 'body.started':
            pid = fact.data['pid']
            from brr.loom.runtime.loom import body_alive
            try:
                if body_alive(loom.home.room(fact.data['strand'])):
                    os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
