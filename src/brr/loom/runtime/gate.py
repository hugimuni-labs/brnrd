"""A host-wide gate for heavy local commands: a suite, a build, a browser.

Several bodies on one machine start ``pytest`` or ``npm run build`` at the
same moment and the machine, the loom's main thread with it, goes over its CPU
bar. A heavy command waits here for one of ``heavy_limit`` slots (home config,
default 1; 0 is off and leaves every command as it was).

Where it sits, so no body has to remember it: the pre hook (jack.py) rewrites
a shell call whose command runs one of the ``heavy`` patterns, and
``brnrd runtime run`` takes a slot inside its detached child, around the
command and not around the launcher, which returns at once.

A slot is a kernel ``flock`` on ``slot-<n>`` in :func:`folder`, a cache folder
every body's sandbox may write, so rooms, homes and engines of one OS user
share it. The lock belongs to a small holder process that outlives the
``$(...)`` it was started from and watches the call's shell: the shell exits,
is killed, or the holder itself is killed, and the kernel frees the slot. No
file ever says a slot is taken; ``slot-<n>.json`` only names who took it.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

#: The variable the rewrite holds the holder's pid in; its presence means "already gated".
MARK = "__brnrd_gate"
#: Set for what a gated command starts: a job or call nested in it already has its slot.
HELD = "BRNRD_GATE_HELD"
POLL = 0.5

# Words that run the next word as the command.
_LAUNCH = {"env", "time", "nice", "nohup", "exec", "command", "caffeinate", "npx", "pnpx", "bunx", "uvx"}
_RUNNERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "rye"}
_INLINE = {"perl", "node", "ruby"}
_PYTHON = re.compile(r"python[0-9.]*\Z")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_BREAK = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&", "{", "}", "!"}


def folder() -> Path:
    """Shared by every room and engine of this OS user. ``BRNRD_GATE_DIR`` moves it (tests)."""
    raw = os.environ.get("BRNRD_GATE_DIR")
    return Path(raw) if raw else Path.home() / ".cache" / "brnrd" / "gate"


def _commands(text: str) -> list[list[str]]:
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    out, words = [], []
    for token in lex:
        if token in _BREAK:
            if words:
                out.append(words)
            words = []
        else:
            words.append(token)
    if words:
        out.append(words)
    return out


def _heads(words: list[str], i: int = 0):
    """Each reading of the words from the program a simple command really runs.

    An option after a launcher may or may not take the next word as its value
    (``uv run --with x pytest``, ``env -u X vite``): both readings are yielded."""
    while i < len(words):
        word, name = words[i], Path(words[i]).name
        if _ASSIGN.match(word):
            i += 1
        elif name == "command" and words[i + 1:i + 2] in (["-v"], ["-V"]):
            return  # a lookup runs nothing
        elif name in _LAUNCH or (name in _RUNNERS and words[i + 1:i + 2] == ["run"]):
            i += 2 if name in _RUNNERS else 1
            while i < len(words) and words[i].startswith("-"):
                if "=" not in words[i] and i + 1 < len(words) and not words[i + 1].startswith("-"):
                    yield from _heads(words, i + 2)
                i += 1
        elif name in _INLINE and words[i + 1:i + 2] == ["-e"]:
            i += 3  # perl -e 'alarm 590; exec @ARGV' python -m pytest
        elif _PYTHON.match(name):
            j = i + 1
            while j < len(words) and words[j].startswith("-") and words[j] != "-m":
                j += 2 if words[j] in {"-X", "-W"} else 1
            yield words[j + 1:] if words[j:j + 1] == ["-m"] else words[i:]
            return
        else:
            yield words[i:]
            return


def _fits(words: list[str], pattern: list[str]) -> bool:
    if not words or not pattern or Path(words[0]).name != pattern[0]:
        return False
    j = 1
    for want in pattern[1:]:
        # Options and an option's value may sit between: npm --prefix web run build.
        while j < len(words) and words[j] != want and (words[j].startswith("-") or words[j - 1].startswith("-")):
            j += 1
        if j >= len(words) or words[j] != want:
            return False
        j += 1
    return True


def heavy(command: str, patterns) -> str | None:
    """The pattern ``command`` runs, else None. A command the shell could not parse is not heavy."""
    if not command or MARK in command:
        return None
    try:
        commands = _commands(command)
    except ValueError:
        return None
    for words in commands:
        for head in _heads(words):
            # brnrd runtime run gates its own child: the launcher returns at once.
            if head[:2] == ["brr.loom.runtime", "run"] or (
                    head and Path(head[0]).name == "brnrd" and head[1:3] == ["runtime", "run"]):
                break
            for pattern in patterns:
                if _fits(head, str(pattern).split()):
                    return str(pattern)
    return None


def limit(home: Path | str) -> int:
    from .config import load_config
    return int(load_config(Path(home)).heavy_limit)


def patterns(home: Path | str) -> tuple[str, ...]:
    from .config import load_config
    return tuple(load_config(Path(home)).heavy)


def invocation(home: Path, label: str, pid: str) -> str:
    src = str(Path(__file__).resolve().parents[3])
    return (f"PYTHONPATH={shlex.quote(src)} {shlex.quote(sys.executable)} -m brr.loom.runtime.gate"
            f" --home {shlex.quote(str(home))} --pid {pid} --label {shlex.quote(label)}")


def wrap(command: str, home: Path, label: str) -> str:
    """``command`` behind the gate, run by the same shell, untouched after it.

    The release is the shell's exit, which the holder watches: nothing signals a
    pid that may by then name another process. A newline, not ``;``, so a heredoc
    or a comment in ``command`` reads as it did."""
    take = f"{MARK}=$({invocation(home, label, '$$')}); [ -z \"${MARK}\" ] || export {HELD}=1"
    return f"{take}\n{command}"


def rewrite(tool_input: dict, home: Path, room: str) -> dict | None:
    """The shell call's input with its command behind the gate, or None to leave it as it is.

    Off (``heavy_limit`` 0), an unparsable command or a config that does not load: None."""
    try:
        if limit(home) <= 0:
            return None
        found = patterns(home)
    except Exception:  # noqa: BLE001 - a broken config never costs the call
        return None
    key = "command" if "command" in tool_input else "cmd" if "cmd" in tool_input else None
    if key is None:
        return None
    value = tool_input[key]
    if isinstance(value, str):
        match = heavy(value, found)
        return dict(tool_input, **{key: wrap(value, home, f"{match} from {room}")}) if match else None
    if isinstance(value, list) and len(value) == 3 and value[1] in {"-c", "-lc"} and isinstance(value[2], str):
        match = heavy(value[2], found)
        if match:
            return dict(tool_input, **{key: [value[0], value[1], wrap(value[2], home, f"{match} from {room}")]})
    return None


# -- the holder ----------------------------------------------------------------


def _age(seconds: float) -> str:
    seconds = int(max(0, seconds))
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def _who(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _slots(root: Path, want: int) -> list[int]:
    found = {int(m.group(1)) for p in root.glob("slot-*") if (m := re.fullmatch(r"slot-(\d+)", p.name))}
    return sorted(found | set(range(want)))


def long_holds(now: float | None = None) -> list[str]:
    """Report slots held for at least 30 minutes, ignoring stale slot records."""
    root = folder()
    now = time.time() if now is None else now
    lines = []
    try:
        with (root / "admit").open("rb") as admit:
            fcntl.flock(admit, fcntl.LOCK_SH | fcntl.LOCK_NB)
            for index in _slots(root, 0):
                with (root / f"slot-{index}").open("rb") as slot:
                    try:
                        fcntl.flock(slot, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        holder = _who(root / f"slot-{index}.json")
                        since = holder.get("since")
                        label = holder.get("label")
                        if isinstance(since, (int, float)) and label and now - since >= 30 * 60:
                            lines.append(f"heavy gate: {label} · holding for {_age(now - since)}")
    except OSError:
        pass  # The boundary can try again if admission is busy or unavailable.
    return lines


def take(root: Path, want: int, me: dict) -> tuple[int | None, list[dict]]:
    """One admission: ``(fd, [])`` with a slot below ``want`` locked, or ``(None, holders)``.

    Admission is serialised by ``admit`` so a lowered limit counts the slots still
    held above it: at limit 1 with slot 1 held, nobody takes slot 0."""
    root.mkdir(parents=True, exist_ok=True)
    admit = os.open(root / "admit", os.O_RDWR | os.O_CREAT, 0o666)
    try:
        fcntl.flock(admit, fcntl.LOCK_EX)
        held, free = [], None
        for index in _slots(root, want):
            fd = os.open(root / f"slot-{index}", os.O_RDWR | os.O_CREAT, 0o666)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                held.append(_who(root / f"slot-{index}.json") or {"label": f"slot {index}"})
                continue
            if free is None and index < want:
                free = (fd, index)
            else:
                os.close(fd)  # closing drops the lock it just took
        if free is not None and len(held) < want:
            fd, index = free
            (root / f"slot-{index}.json").write_text(json.dumps(me), encoding="utf-8")
            return fd, []
        if free is not None:
            os.close(free[0])
        return None, held
    finally:
        os.close(admit)  # and with it the admission lock


class _Watch:
    """Whether the call's shell still runs. A zombie has ended: a shell killed under a parent
    that has not reaped it yet must free the slot too (kqueue NOTE_EXIT, /proc state)."""

    def __init__(self, pid: int):
        self.pid, self.queue = pid, None
        if hasattr(__import__("select"), "kqueue"):
            import select
            try:
                self.queue = select.kqueue()
                self.queue.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD,
                                                  select.KQ_NOTE_EXIT)], 0, 0)
            except OSError as exc:
                self.queue = None
                if exc.errno == 3:  # ESRCH: gone before it was watched
                    self.gone = True
                    return
        self.gone = False

    def __call__(self) -> bool:
        if self.gone:
            return False
        if self.queue is not None:
            self.gone = bool(self.queue.control(None, 1, 0))
            return not self.gone
        try:
            state = Path(f"/proc/{self.pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[0]
            self.gone = state in {b"Z", b"X"}
            return not self.gone
        except (OSError, IndexError):
            pass
        try:
            os.kill(self.pid, 0)
            return True
        except ProcessLookupError:
            self.gone = True
            return False
        except PermissionError:
            return True


def ceiling(home: Path | str) -> float:
    from .config import load_config
    return float(load_config(Path(home)).heavy_wait)


def hold(home: Path, shell: int, label: str, ready, say=None):
    """Wait for a slot while ``shell`` lives; call ``ready()`` once it is taken. Holding:
    the watch on ``shell`` (the slot stays locked as long as this process lives). Else None.

    ``say`` gets the waiter's lines: one when it starts waiting, one when it is let in."""
    say = say or (lambda line: print(line, file=sys.stderr, flush=True))
    root, began, told = folder(), time.time(), False
    me = {"label": label, "pid": shell, "holder": os.getpid(), "since": began}
    alive = _Watch(shell)
    while alive():
        want = limit(home)
        if want <= 0:
            ready(False)
            return None
        if time.time() - began > ceiling(home):
            # One hung holder must not stall every heavy command on the host.
            say(f"brnrd gate: {label} waited {_age(time.time() - began)}, past heavy_wait; running ungated")
            ready(False)
            return None
        me["since"] = time.time()
        fd, held = take(root, want, me)
        if fd is not None:
            if told:
                say(f"brnrd gate: in after {_age(time.time() - began)}, running {label}")
            ready(True)
            return alive
        if not told:
            first = held[0] if held else {}
            ahead = f"{first.get('label', 'a heavy command')}, running {_age(time.time() - float(first.get('since') or time.time()))}"
            more = f" and {len(held) - 1} more" if len(held) > 1 else ""
            say(f"brnrd gate: {label} waiting behind {ahead}{more} (heavy_limit {want})")
            told = True
        time.sleep(POLL)
    return None


def main(argv=None) -> int:
    """Print the holder's pid once a slot is held; nothing when the gate is off or the
    wait passed ``heavy_wait``. The holder lives until the shell ``--pid`` exits or
    the holder is killed. Fails open: no line, no gate."""
    import argparse
    parser = argparse.ArgumentParser(prog="python -m brr.loom.runtime.gate")
    parser.add_argument("--home", required=True)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--label", default="a heavy command")
    args = parser.parse_args(argv)
    if os.environ.get(HELD):
        return 0  # nested in a gated command: its slot is this one's
    read, write = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(read)
        os.setsid()

        def ready(held):
            null = os.open(os.devnull, os.O_RDWR)
            os.dup2(null, 1)  # $(...) waits for every copy of its pipe to close
            os.write(write, b"ok" if held else b"no")
            os.close(write)
            os.dup2(null, 2)

        code = 0
        try:
            alive = hold(Path(args.home), args.pid, args.label, ready)
            while alive is not None and alive():
                time.sleep(POLL)
        except BaseException as exc:  # noqa: BLE001 - the parent prints nothing and the call runs ungated
            print(f"brnrd gate: not gated: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            code = 1
        os._exit(code)
    os.close(write)
    got = b""
    while True:
        chunk = os.read(read, 16)
        if not chunk:
            break
        got += chunk
    if got == b"ok":
        print(child)
    return 0


if __name__ == "__main__":
    sys.exit(main())
