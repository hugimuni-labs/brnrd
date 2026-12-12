"""A sense: a source the loom keeps for a thread, so no body waits in a sleep loop.

A strand that waits on something the loom has no word for writes a loop:
``until grep -q '^exit' …; do sleep 5; done``, ``until curl -sf …``. Each one
holds a body, and so a slot, for as long as it runs (1,138 such calls held a
body 60 s or more, 56.8 body-hours, in the room traces of 2026-12-11).

``brnrd runtime sense <name> -- <command>`` hands the loop to the loom instead.
A runner, detached in its own session as a job is, runs the command and writes
what it heard to the ledger, where a park can wait on it:

- once (the default): each line goes to the run's log; a line that matches
  ``--lines`` is also a ``sense.said`` fact; the run's end is ``sense.exited``
  with its code and last line.
- ``--every 30s``: the command runs again each period, and its output is a
  ``sense.said`` when it differs from the last run's. ``--for`` ends it
  (default two hours).

``sense:<name>`` is then a wait condition (``waits``): the run ended, with its
code; ``sense:<name>~/<regex>/`` the first said line that matches. The sense
belongs to the thread that started it: ``<thread>/<name>`` in the ledger.

The runner appends as the loom, since the loom keeps it, and outlives the body
that started it. It ends when its command does, at ``--for``, or at
``sense <name> --stop``.
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from brr.daemon2.facts import Fact
from .home import Home, atomic_write, mint
from .ledger import append, kind_facts

_NAME = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SPAN = re.compile(r"^(\d+(?:\.\d+)?)(s|m|h|d)?$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, None: 1}
#: An ``--every`` sense runs this long unless ``--for`` says otherwise.
EVERY_FOR = 2 * 3600
#: The shortest period: a sense is a breath, not a busy loop.
EVERY_MIN = 5
#: A said line keeps its tail; the run's log keeps everything.
LINE = 500
#: At most this many said facts per run.
SAID_MAX = 200


def seconds(text: str, flag: str) -> float:
    match = _SPAN.fullmatch(text.strip())
    if match is None or float(match[1]) <= 0:
        raise ValueError(f"{flag}: expected a span such as 30s, 5m, 2h or 1d, not {text!r}")
    return float(match[1]) * _UNITS[match[2]]


def folder_of(root: Path | str, key: str, run: str) -> Path:
    return Path(root) / "loom" / "senses" / key.replace("/", "__") / run.replace(":", "-")


def runs(facts, key: str) -> list[Fact]:
    """The runs of the sense ``<thread>/<name>``, oldest first."""
    return [fact for fact in kind_facts(facts, "sense") if fact.data.get("sense") == key]


def parse(on: str) -> tuple[str, str | None]:
    """``sense:<thread>/<name>[~/<regex>/]`` as (key, regex or None)."""
    body = on.removeprefix("sense:")
    key, tilde, rest = body.partition("~/")
    return key, (rest[:-1] if tilde else None)


def _clip(text: str, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _ended(fact: Fact) -> str:
    code, why, last = fact.data.get("code"), fact.data.get("why") or "exited", fact.data.get("last") or ""
    head = f"exited {code}" if why == "exited" else f"{why} (code {code})"
    return head + (f": {_clip(last)}" if last else "")


def judge(facts, on: str, at: str, home: Home | None) -> tuple[str, bool] | None:
    """A ``sense:`` condition for a park made at ``at``: ``(words, as hoped)`` or None.

    The run it waits on is the newest started at or before the park, else the first
    after it: a strand starts the sense, then parks on it, and a fast command can end
    between the two."""
    key, pattern = parse(on)
    started = runs(facts, key)
    if not started:
        return None
    before = [fact for fact in started if str(fact.at) <= at]
    run = before[-1] if before else started[0]
    name = key.rpartition("/")[2]
    exited = next((f for f in kind_facts(facts, "sense.exited") if f.data.get("run") == run.id), None)
    if pattern is not None:
        rx = re.compile(pattern)
        for said in kind_facts(facts, "sense.said"):
            if said.data.get("run") == run.id and rx.search(str(said.data.get("line") or "")):
                return f"sense {name} said: {_clip(said.data.get('line'))}", True
        if exited is not None:
            return f"sense {name} {_ended(exited)}, with no line matching /{pattern}/", False
    elif exited is not None:
        return f"sense {name} {_ended(exited)}", exited.data.get("code") == 0
    if exited is None and home is not None and run.data.get("install") == home.install_id():
        from .jobs import alive
        pid = int(run.data.get("pid") or 0)
        # The runner leaves ``ended`` only after its exit fact is on disk: then the
        # fact is on its way to this view, and the runner did not die.
        ended = folder_of(home.root, key, run.id) / "ended"
        if pid and not alive(pid) and not ended.exists():
            return f"sense {name} died without an exit (pid {pid})", False
    return None


#: How many said and exited facts each home's stream has been told of (``observe``).
_HEARD: dict[str, tuple[int, int]] = {}


def observe(home: Home, facts) -> None:
    """Stream what a sense heard to its thread's live body: a line per said or exited
    fact since the last pass. A park on the sense still gets its notice; this is the
    body that is present seeing it as it happens. The first pass only takes the count."""
    said, exited = kind_facts(facts, "sense.said"), kind_facts(facts, "sense.exited")
    seen = _HEARD.get(str(home.root))
    _HEARD[str(home.root)] = (len(said), len(exited))
    if seen is None:
        return
    fresh = [*said[seen[0]:], *exited[seen[1]:]]
    if not fresh:
        return
    from .stream import say
    started = {fact.id: fact for fact in kind_facts(facts, "sense")}
    for fact in fresh:
        run = started.get(str(fact.data.get("run")))
        if run is None:
            continue
        name = str(fact.data.get("sense", "")).rpartition("/")[2]
        what = _clip(fact.data.get("line"), 240) if fact.kind == "sense.said" else _ended(fact)
        say(home, facts, str(run.data.get("thread")), f"sense {name}", what, "fyi")


def main(argv: list[str]) -> int:
    from .refusals import Parser, refuse
    parser = Parser(verb="sense", prog="brnrd runtime sense",
                    description="Hand the loom a command to keep, then park on it: expect sense:<name>.")
    parser.add_argument("--room", help=argparse.SUPPRESS)
    parser.add_argument("name", nargs="?", help="a word for this sense, unique on the thread")
    parser.add_argument("--every", metavar="SPAN", help="run the command each SPAN; its output is news when it changes")
    parser.add_argument("--for", dest="span", metavar="SPAN",
                        help=f"end the sense after SPAN (default for --every: {EVERY_FOR // 3600}h)")
    parser.add_argument("--lines", metavar="REGEX",
                        help="output lines that match go to the ledger, for expect sense:<name>~/<regex>/")
    parser.add_argument("--stop", action="store_true", help="end the sense's newest run")
    parser.add_argument("--list", action="store_true", help="this thread's senses")
    # Everything after the first ``--`` is the command, whatever its flags look like.
    cut = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:cut])
    args.command = argv[cut:]
    try:
        from .ledger import read_facts
        from .verbs_wishes import _context
        args.home = None
        home, by, thread = _context(args)
        if thread is None or not home.routable(thread):
            raise ValueError("start a sense from a thread room")
        facts = read_facts(home)
        if args.list:
            return _list(home, facts, thread)
        if args.name is None or not _NAME.fullmatch(args.name):
            raise ValueError("name the sense: letters, digits, '.', '_' or '-', up to 64")
        key = f"{thread}/{args.name}"
        if args.stop:
            return _stop(home, facts, key)
        if len(args.command) < 2 or args.command[0] != "--":
            raise ValueError("use -- followed by a command and its arguments")
        every = seconds(args.every, "--every") if args.every else 0.0
        if every and every < EVERY_MIN:
            raise ValueError(f"--every: at least {EVERY_MIN}s")
        span = seconds(args.span, "--for") if args.span else (EVERY_FOR if every else 0.0)
        if args.lines is not None:
            re.compile(args.lines)
        return _start(home, by, thread, key, args.command[1:], every, span, args.lines)
    except re.error as exc:
        return refuse("sense", f"--lines: the pattern does not compile: {exc}")
    except (OSError, ValueError, RuntimeError) as exc:
        return refuse("sense", exc)


def _start(home: Home, by: str, thread: str, key: str, command: list[str], every: float,
           span: float, lines: str | None) -> int:
    from . import gate
    run = "sense:" + mint(12)
    folder = folder_of(home.root, key, run)
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "output.log"
    # The runner imports this very tree, wherever it is installed or checked out.
    source = str(Path(__file__).resolve().parents[3])
    env = {k: v for k, v in os.environ.items() if k != gate.HELD}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH"))))
    runner = [sys.executable, "-m", "brr.loom.runtime.senses", "--run", str(home.root), run, key,
              str(every), str(span), lines if lines is not None else "", "--", *command]
    with (folder / "runner.log").open("ab") as stream:
        proc = subprocess.Popen(runner, stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
                                start_new_session=True, bufsize=0, env=env, cwd=os.getcwd())
    with proc.stdin:
        append(home, Fact(kind="sense", by=by, id=run, data={
            "sense": key, "thread": thread, "command": shlex.join(command), "every": every,
            "for": span, "lines": lines, "pid": proc.pid, "install": home.install_id(), "log": str(log),
        }))
        try:
            proc.stdin.write(b"start\n")
        except BrokenPipeError:
            pass  # the run is recorded; the park hears of its death
    name = key.rpartition("/")[2]
    print(f"sense {name} · run {run} · pid {proc.pid}\nlog: {log}\n"
          f"park on it: brnrd runtime expect sense:{name}"
          + (f"~/<regex>/" if every or lines else "") + " --until <when>")
    return 0


def _stop(home: Home, facts, key: str) -> int:
    started = runs(facts, key)
    if not started:
        raise ValueError(f"no sense {key.rpartition('/')[2]} on this thread")
    run = started[-1]
    atomic_write(folder_of(home.root, key, run.id) / "stop", "stop\n")
    print(f"stopping {run.id}")
    return 0


def _list(home: Home, facts, thread: str) -> int:
    exits = {f.data.get("run"): f for f in kind_facts(facts, "sense.exited")}
    rows = [f for f in kind_facts(facts, "sense") if f.data.get("thread") == thread]
    for run in rows[-20:]:
        ended = exits.get(run.id)
        state = _ended(ended) if ended is not None else "running"
        print(f"{run.data['sense'].rpartition('/')[2]} · {run.id} · {state} · {run.data.get('command')}")
    if not rows:
        print("no senses on this thread")
    return 0


class _Runner:
    """The detached side: runs the command, writes what it heard, then its end."""

    def __init__(self, root: str, run: str, key: str, every: float, span: float, lines: str | None):
        self.home = Home(root)
        self.by = f"loom:{self.home.install_id()}"
        self.run, self.key, self.every = run, key, every
        self.folder = folder_of(root, key, run)
        self.deadline = time.monotonic() + span if span else None
        self.pattern = re.compile(lines) if lines else None
        self.said = 0
        # What the command printed, whole; the ledger gets only what a park can use.
        self.log = (self.folder / "output.log").open("a", buffering=1, errors="replace")

    def due(self) -> str | None:
        if (self.folder / "stop").exists():
            return "stopped"
        if self.deadline is not None and time.monotonic() >= self.deadline:
            return "ran its time"
        return None

    def say(self, line: str, code: int | None = None) -> None:
        if self.said >= SAID_MAX:
            return
        self.said += 1
        data = {"sense": self.key, "run": self.run, "line": line[-LINE:]}
        if code is not None:
            data["code"] = code
        append(self.home, Fact(kind="sense.said", by=self.by, id=f"sense.said:{self.run}#{self.said}", data=data))

    def end(self, code: int, last: str, why: str) -> None:
        append(self.home, Fact(kind="sense.exited", by=self.by, id=f"sense.exited:{self.run}", data={
            "sense": self.key, "run": self.run, "code": code, "last": last[-LINE:], "why": why}))
        atomic_write(self.folder / "ended", f"{code}\n")

    def once(self, command: list[str]) -> None:
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            self.end(127, str(exc), "exited")
            return
        lines: queue.Queue = queue.Queue()

        def read():
            for raw in proc.stdout:
                lines.put(raw.decode("utf-8", "replace").rstrip("\n"))
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        last, why = "", None
        while True:
            try:
                line = lines.get(timeout=1)
            except queue.Empty:
                line = ""
            if line is None:
                break
            if line:
                self.log.write(line + "\n")
                if line.strip():
                    last = line
                if self.pattern is not None and self.pattern.search(line):
                    self.say(line)
            why = why or self.due()
            if why and proc.poll() is None:
                _kill(proc)
        self.end(proc.wait(), last, why or "exited")

    def periodic(self, command: list[str]) -> None:
        previous, last, code = None, "", 0
        while True:
            why = self.due()
            if why:
                break
            began = time.monotonic()
            try:
                done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, timeout=max(self.every, 60),
                                      start_new_session=True)
                text, code = done.stdout.decode("utf-8", "replace").strip(), done.returncode
            except subprocess.TimeoutExpired:
                text, code = "timed out", 124
            except OSError as exc:
                text, code = str(exc), 127
            self.log.write(f"--- {time.strftime('%H:%M:%S')} code {code}\n{text}\n")
            last = text.splitlines()[-1] if text else ""
            reading = (text[-LINE:], code)
            if reading != previous:
                previous = reading
                if self.pattern is None or self.pattern.search(text):
                    self.say(text, code)
            while time.monotonic() < began + self.every and not self.due():
                time.sleep(1)
        self.end(code, last, why)


def _kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _run(argv: list[str]) -> int:
    root, run, key, every, span, lines, dash, *command = argv
    if dash != "--" or not command:
        return 2
    # The launcher writes this line once the run's fact is committed.
    if not sys.stdin.readline():
        return 125
    runner = _Runner(root, run, key, float(every), float(span), lines or None)
    if runner.every:
        runner.periodic(command)
    else:
        runner.once(command)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--run"]:
        sys.exit(_run(sys.argv[2:]))
    sys.exit(main(sys.argv[1:]))
