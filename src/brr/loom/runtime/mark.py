"""The mark: what a call that reaches outside the room says about itself (threads/judged-acts).

What reaches outside is not read from a command's text: the engine's sandbox
(the wall) holds a shell call to the room, ``$TMPDIR`` and caches, with no
network, and whatever it refuses is outside. A call crosses only when the pre-tool
hook lifts the wall for it, and the hook lifts it for a mark:

    BRNRD_SAY="reach · what · for · back" <command>

reach is ``look``, ``change`` or ``final``; what is the thing touched; for is
the letter or standing sentence it serves; back is how it is put back. Only
reach is always typed: a look's what is the command and its back is nothing, and
for defaults to the letters the body owes at the call (recorded as inferred). A
change names its thing and its way back; a final act has none, which is what
makes it final. The same variable is the three doors' sentence (audit.passage),
so the door process reads the string the hook read.

The loom's own verbs cross without a mark: they write the home by design, and
the ones that leave (a send to a person, a publish) judge themselves at their
door (:func:`door_refusal`). The one rule (:func:`rule`): a mark that says
final runs only on a letter of the owner's that its for cites (grants.py). Reads are never acts. A file tool writing outside
the room is refused; web tools can only look and mark themselves; an MCP tool
takes a one-shot mark from ``brnrd runtime mark`` given just before it.

Nothing else here is enforced unless the body runs behind a wall
(``BRNRD_WALL``, set by a body's run script when it wrote the sandbox): an
engine with no wall cannot tell a crossing from staying in, so there a mark is
recorded when given and never required. The one exception is an MCP tool: it
reaches a service from every body, wall or none, so its one-shot mark is
required wherever the marks switch (``BRNRD_MARKS``) is on.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import asdict, dataclass, replace
from pathlib import Path

SAY = "BRNRD_SAY"
WALL = "BRNRD_WALL"
MARKS = "BRNRD_MARKS"
REACHES = ("look", "change", "final")
_FINAL = re.compile(r"cannot\s+be\s+undone|irreversib|undoable|can'?t\s+be\s+undone", re.I)
_SEP = re.compile(r"\s*[·|]\s*")
_NONE = {"", "-", "none", "no", "nothing", "n/a"}
FILE_WRITES = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
LOOKS = {"WebFetch": "url", "WebSearch": "query"}
ONE_SHOT = "mark.json"

LOOK_EXAMPLE = 'BRNRD_SAY="look · git fetch origin" git fetch origin'
CHANGE_EXAMPLE = 'BRNRD_SAY="change · the file · l-3 · restore it" <command>'
FINAL_EXAMPLE = 'BRNRD_SAY="final · the letter · l-12" <command>'


def _fix(why: str, fix: str, example: str) -> str:
    """One problem, one fix, one example line."""
    return f"{why}. Fix: {fix}\n  e.g. {example}"


@dataclass(frozen=True)
class Mark:
    reach: str
    what: str
    for_: str
    back: str
    inferred: tuple[str, ...] = ()

    def record(self, crossed: bool) -> dict:
        data = asdict(self)
        data["for"] = data.pop("for_")
        data["inferred"] = list(self.inferred)
        data["crossed"] = crossed
        return data


def parse(text: str | None, *, what: str = "", owed: tuple[str, ...] = ()) -> tuple[Mark | None, str]:
    """``(mark, "")``, or ``(None, why)`` for a sentence that is no mark. Never raises."""
    if text is None or not text.strip():
        return None, _fix("no mark", "put a mark before the command", LOOK_EXAMPLE)
    fields = _SEP.split(text.strip(), maxsplit=3)
    head = fields[0].strip()
    word = head.split()[0].lower() if head.split() else ""
    reach = word if word in REACHES else "final" if _FINAL.search(head) else ""
    if not reach:
        return None, _fix(f"a mark opens with its reach (look, change or final), not {head[:40]!r}",
                          "start the mark with look, change or final", LOOK_EXAMPLE)
    fields += [""] * (4 - len(fields))
    _, given_what, given_for, back = (f.strip() for f in fields)
    inferred = []
    if not given_what:
        if reach != "look":
            return None, _fix(f"a {reach} mark names the thing it touches",
                              f"name the thing after {reach}",
                              CHANGE_EXAMPLE if reach == "change" else FINAL_EXAMPLE)
        given_what, inferred = what, inferred + ["what"]
    if not given_for:
        if reach == "final":
            return None, _fix("a final mark names the letter or standing sentence it serves",
                              "cite the owner's letter id after the thing", FINAL_EXAMPLE)
        given_for, inferred = " ".join(owed), inferred + ["for"]
    if reach == "change" and back.lower() in _NONE:
        return None, _fix("a change says how it is put back; if it cannot be, it is final",
                          "add how it is put back as the last field", CHANGE_EXAMPLE)
    if reach == "final" and re.search(r"\bdraft:", given_for):
        return None, _fix("a draft cannot authorize a final act",
                          "cite the person's letter itself", FINAL_EXAMPLE)
    if reach == "final" and back.lower() not in _NONE:
        return None, _fix(f"a final act has no way back; if {back!r} puts it back, it is a change",
                          "mark it change and say how it is put back", CHANGE_EXAMPLE)
    if reach != "change":
        back = ""
    return Mark(reach, given_what, given_for, back, tuple(inferred)), ""


def program(command: str) -> str:
    """The first program a shell command runs, by name only: what an inferred look records.

    The journal holds digests, never a call's arguments (VALUES 5): a curl with a token in
    a header is a look, so its arguments stay out, and the row's digest ties it to the call."""
    try:
        words = shlex.split(command.split("<<", 1)[0], comments=True)
    except ValueError:
        words = command.split()
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if word == "cd":
            skip = True
            continue
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", word, re.S) or word in ("&&", ";", "env", "||"):
            continue
        return Path(word).name[:60]
    return ""


def host(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


_ASSIGN = re.compile(r"(?:^|[;&|(\n]|\s)" + SAY + r"""=("(?:[^"\\]|\\.)*"|'[^']*'|[^\s;&|]*)""")


def shell_mark(command: str) -> str | None:
    """The BRNRD_SAY assignment a shell command carries, before any heredoc body; None when none."""
    head = command.split("<<", 1)[0]
    found = _ASSIGN.search(head)
    if not found:
        return None
    raw = found.group(1)
    try:
        words = shlex.split(raw)
    except ValueError:
        return raw
    return words[0] if words else ""


_PIPE_TAIL = re.compile(r"\A(?:tail|head)(?:\s+-n)?(?:\s+-?\d+)?\Z")
_QUIET = (">&1", ">/dev/null")


def _stages(command: str) -> list[tuple[str, bool]] | None:
    """The simple commands a shell line runs, as the shell splits them: ``(text, piped)`` each.

    Read by quotes, not by raw text: a ``;``, ``>``, ``<`` or backtick inside single quotes
    is a letter's words, and so are ``;``, ``>`` and ``<`` inside double quotes. None when
    the shell would run code of its own: a substitution (backtick or ``$(``) outside single
    quotes, ANSI-C or locale quoting (``$'…'``, ``$"…"``), a heredoc or other redirection
    than ``2>&1`` and ``>/dev/null``, a background ``&``, or a quote left open."""
    stages: list[tuple[str, bool]] = []
    cur: list[str] = []
    piped, quote, i, n = False, None, 0, len(command)

    def cut(next_piped: bool) -> None:
        nonlocal cur, piped
        stages.append(("".join(cur).strip(), piped))
        cur, piped = [], next_piped

    while i < n:
        c = command[i]
        if quote == "'":
            cur.append(c)
            quote = None if c == "'" else quote
            i += 1
            continue
        if c == "\\":
            cur.append(command[i:i + 2])
            i += 2
            continue
        if c == "`" or command.startswith("$(", i):
            return None
        if quote == '"':
            cur.append(c)
            quote = None if c == '"' else quote
            i += 1
            continue
        if c == "$" and command.startswith(("$'", '$"'), i):
            # ANSI-C and locale quoting read escapes this reader does not: never guess at them.
            return None
        if c in "'\"":
            quote = c
            cur.append(c)
            i += 1
            continue
        if command.startswith(("<(", ">("), i) or c == "<":
            return None
        if c == ">":
            if cur and cur[-1] == "2" and command.startswith(">&1", i):
                cur.pop()
                i += 3
                continue
            if command.startswith(">/dev/null", i):
                if cur and cur[-1] == "2":
                    cur.pop()
                i += len(">/dev/null")
                continue
            return None
        if command.startswith(("&&", "||"), i):
            cut(False)
            i += 2
            continue
        if c in ";\n":
            cut(False)
            i += 1
            continue
        if c == "|":
            cut(True)
            i += 1
            continue
        if c == "&":
            return None
        cur.append(c)
        i += 1
    if quote:
        return None
    cut(False)
    return stages


def loom_verbs_only(command: str) -> bool:
    """True when every command the shell would run is ``cd <dir>`` or one of the loom's own verbs,
    with the loom's env words, ``2>&1`` and a trailing ``| tail``/``| head`` allowed, and nothing
    that runs code of its own (:func:`_stages`). A letter's text in quotes is never read as shell."""
    stages = _stages(command) if command.strip() else None
    if stages is None:
        return False
    verbs = 0
    for n, (stage, piped) in enumerate(stages):
        if not stage:
            if piped or (n + 1 < len(stages) and stages[n + 1][1]):
                return False
            continue
        if piped:
            if not _PIPE_TAIL.match(stage):
                return False
            continue
        try:
            words = shlex.split(stage)
        except ValueError:
            return False
        # Only the loom's own env words: a PATH= or PYTHONPATH= could make "brnrd" another program.
        while words and re.fullmatch(r"BRNRD_[A-Z0-9_]*=.*", words[0], re.S):
            words = words[1:]
        if not words:
            continue
        if words[0] == "cd" and len(words) <= 2:
            continue
        if words[0] in _verb_paths() and words[1:2] == ["runtime"]:
            if _wraps(words[2:]):
                return False
            verbs += 1
            continue
        if re.fullmatch(r"python3?", words[0]) and words[1:3] == ["-m", "brr.loom.runtime"]:
            if _wraps(words[3:]):
                return False
            verbs += 1
            continue
        return False
    return verbs > 0


#: Verbs that run the command after ``--`` themselves, detached and outside the wall.
WRAPPERS = frozenset({"run"})


def _wraps(verb: list[str]) -> bool:
    """``run`` with a command after ``--``: that command is the call's reach,
    so it needs the mark it would need alone; the loom verb around it is not a way out of the wall."""
    return bool(verb) and verb[0] in WRAPPERS and "--" in verb[1:]


def _verb_paths() -> set[str]:
    """``brnrd`` as PATH finds it (the shim leads a body's PATH), or the shim by its full path."""
    paths = {"brnrd"}
    try:
        from . import entry
        paths.add(str(entry.shim()))
    except Exception:  # noqa: BLE001 - an install with no shim still has the bare word
        pass
    return paths


def _inside(path: str, room: Path) -> bool:
    if not path:
        return True
    target = Path(os.path.expanduser(path))
    if not target.is_absolute():
        return True  # relative to the room's own working tree
    target = Path(os.path.normpath(target))
    roots = [room]
    if os.environ.get("TMPDIR"):
        roots.append(Path(os.environ["TMPDIR"]))
    for root in roots:
        for form in {root, root.resolve()}:
            if target == form or form in target.parents:
                return True
    try:
        real = target.resolve()
    except OSError:
        return False
    return any(real == root.resolve() or root.resolve() in real.parents for root in roots)


@dataclass(frozen=True)
class Decision:
    """``pass`` (runs as asked), ``lift`` (runs with the wall lifted) or ``refuse``."""
    verdict: str
    mark: Mark | None = None
    why: str = ""
    judged: object = None  # grants.Judged, for a final mark: written by the hook once the call's verdict stands

    def record(self) -> dict | None:
        return self.mark.record(self.verdict == "lift") if self.mark else None


def _one_shot(room: Path) -> str | None:
    path = room / "port" / ONE_SHOT
    try:
        text = json.loads(path.read_text()).get("mark")
    except (OSError, ValueError, AttributeError):
        return None
    path.unlink(missing_ok=True)
    return text if isinstance(text, str) else None


def judge(payload: dict, room: Path, owed: tuple[str, ...] = (), walled: bool | None = None) -> Decision:
    """The pre-tool verdict for one call. ``walled`` defaults to the body's env (``BRNRD_WALL``)."""
    walled = os.environ.get(WALL) == "1" if walled is None else walled
    tool = str(payload.get("tool_name") or "")
    args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    if tool == "Bash":
        command = str(args.get("command") or "")
        said = shell_mark(command)
        if said is not None:
            found = _ASSIGN.search(command.split("<<", 1)[0])
            mark, why = parse(said, what=program(command[found.end():] if found else command), owed=owed)
            if mark is None:
                return Decision("refuse" if walled else "pass", None, why)
            return Decision("lift" if walled else "pass", mark)
        if loom_verbs_only(command):
            return Decision("lift" if walled else "pass")
        if walled and args.get("dangerouslyDisableSandbox"):
            return Decision("refuse", None, _fix(
                "this call asks to leave the wall without a mark",
                "drop dangerouslyDisableSandbox or mark the call", LOOK_EXAMPLE))
        # The sandbox block cannot shut the board's port and leave the audit socket: allowLocalBinding
        # is the whole of localhost, and both are ports on 127.0.0.1. A call that names the board is
        # outside, read from the command, and a mark is what lets it run.
        if walled and _addresses_board(command, room):
            return Decision("refuse", None, HIT)
        return Decision("pass")
    if tool.startswith("mcp__") and (walled or os.environ.get(MARKS) == "1"):
        # An MCP tool reaches a service on every body, wall or none: the
        # one-shot mark holds wherever the marks switch is on, so a person's
        # own MCP servers pass under the same rule Claude's body has.
        said = _one_shot(room)
        mark, why = parse(said, what=tool, owed=owed)
        if mark is None:
            problem = "no mark" if said is None else why.splitlines()[0].partition(". Fix:")[0]
            return Decision("refuse", None, _fix(
                f"{tool} reaches a service and has no place for a mark ({problem})",
                "store one for this call with brnrd runtime mark",
                'brnrd runtime mark "look · the Docs page"'))
        return Decision("pass", mark)
    if tool == "apply_patch":
        from .patch import paths

        try:
            files = paths(args)
        except ValueError as exc:
            return Decision("refuse", None, f"Could not parse apply_patch: {exc}")
        cwd = payload.get("cwd")
        base = room / cwd if isinstance(cwd, str) and cwd else room
        for path in files:
            try:
                target = (base / path).resolve()
            except (OSError, RuntimeError, ValueError):
                return Decision("refuse", None, f"Could not resolve apply_patch path ({path})")
            if not _inside(str(target), room):
                return _outside_write(tool, path)
        return Decision("pass")
    if not walled:
        return Decision("pass")
    if tool in FILE_WRITES:
        path = str(args.get("file_path") or args.get("notebook_path") or "")
        return Decision("pass") if _inside(path, room) else _outside_write(tool, path)
    if tool in LOOKS:
        # The host for a fetch, nothing for a search: the query is the call's argument.
        what = host(str(args.get("url") or "")) if tool == "WebFetch" else ""
        return Decision("pass", Mark("look", what, " ".join(owed), "", ("what", "for")))
    return Decision("pass")


def _outside_write(tool: str, path: str) -> Decision:
    return Decision("refuse", None, _fix(
        f"{tool} writes outside the room ({path})",
        "write it through a marked shell command",
        f'BRNRD_SAY="change · {path} · l-3 · restore it" <command>'))


def rule(decision: Decision, room: Path) -> Decision:
    """The one rule: a call marked final runs only on a letter of the owner's its mark cites (grants.final).

    Wherever a mark is given, walled or not: honouring it costs a call nothing it was not going to pay.
    Nothing is written here: the hook writes the verdict once the call's own verdict stands (jack.execute)."""
    if decision.mark is None or decision.mark.reach != "final" or decision.verdict == "refuse":
        return decision
    from .grants import judge as judge_final
    judged = judge_final(room, decision.mark.what, decision.mark.for_)
    if judged.granted:
        return replace(decision, why=judged.line, judged=judged)
    return Decision("refuse", decision.mark, judged.line, judged)


_WALL_WORDS = re.compile(r"sandbox_violations|Operation not permitted|CONNECT tunnel failed|"
                         r"Could not resolve host|host is not on the allow list")


def wall_hit(payload: dict) -> bool:
    """A walled shell call that the wall stopped, by the OS's own words where the OS writes them:
    the call's stderr, its error, or the engine's ``<sandbox_violations>`` block. Never its
    stdout: a file that says "Could not resolve host" was read, not refused."""
    if payload.get("tool_name") != "Bash" or os.environ.get(WALL) != "1":
        return False
    args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    if args.get("dangerouslyDisableSandbox"):
        return False
    response = payload.get("tool_response")
    if isinstance(response, dict):
        out, err = str(response.get("stdout") or ""), str(response.get("stderr") or "")
    else:
        out, err = str(response or ""), ""
    text = err + "\n" + str(payload.get("error") or "")
    return bool(_WALL_WORDS.search(text) or "<sandbox_violations>" in out)


HIT = _fix("the wall held this call: it reaches outside the room",
           "run it again prefixed with BRNRD_SAY", LOOK_EXAMPLE)


def door_refusal(room: Path | str | None = None, look: bool = False) -> str | None:
    """At a door that leaves (a send to a person, a publish, a gh act): why it does not go, or None.

    Only behind the marks switch (``BRNRD_MARKS``, set at launch from ``doors = on``)."""
    if os.environ.get(MARKS) != "1":
        return None
    mark, why = parse(os.environ.get(SAY))
    if mark is not None and mark.reach == "look" and not look:
        return _fix("refused at the door: this act is never a look",
                    "mark it change or final", FINAL_EXAMPLE)
    if mark is not None:
        if mark.reach != "final":
            return None
        room = room or os.environ.get("BRNRD_ROOM")
        if not room:
            return _fix("refused at the door: a final act needs its room to find the person's letter (BRNRD_ROOM is unset)",
                        "run it from the room", FINAL_EXAMPLE)
        from .grants import final
        granted, line = final(Path(room), mark.what, mark.for_)
        return None if granted else "refused at the door: " + line.removeprefix("refused: ")
    problem = "no mark" if why.startswith("no mark") else why.splitlines()[0].partition(". Fix:")[0]
    return _fix(f"refused at the door: {problem}", "prefix the command with a mark", FINAL_EXAMPLE)


def give(room: Path, text: str) -> str:
    """``brnrd runtime mark "…"``: a one-shot mark for the next MCP call. Returns what was kept."""
    mark, why = parse(text)
    if mark is None:
        raise ValueError(why)
    path = room / "port" / ONE_SHOT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mark": text}) + "\n")
    return f"kept for the next MCP call: {mark.reach} · {mark.what}"


def wall_available() -> bool:
    """Whether the engine's sandbox can run here: Seatbelt on macOS, bubblewrap and socat on Linux."""
    import shutil
    import sys
    if sys.platform == "darwin":
        return Path("/usr/bin/sandbox-exec").exists()
    if sys.platform.startswith("linux"):
        return bool(shutil.which("bwrap") and shutil.which("socat"))
    return False


_LOOPBACK_PORT = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]):(\d+)\b")
# A write, not a mention: curl -d/--data/--json, or a method name beside the route.
_LOOM_WRITE = re.compile(
    r"\b(?:POST|PUT|PATCH|DELETE)\b|(?:^|[\s\"'])(?:-d|--data(?:-raw|-binary|-urlencode)?|--json|-F|--form)(?:\s|=|$)")


def _board_ports(room: Path) -> set[str]:
    """The configured loopback ports the board answers on (``board_port``, and ``reach_port`` behind its
    sign-in), empty when both are off or the home cannot be read."""
    try:
        from .config import load_config
        from .home import home_of_room
        config = load_config(home_of_room(Path(room)).root)
    except Exception:  # noqa: BLE001 - a port we cannot read is not a port we refuse on
        return set()
    return {str(port) for port in (config.board_port, config.reach_port) if port}


def _addresses_board(command: str, room: Path) -> bool:
    """A call at the board: the configured port on loopback, or a write that names ``/v1/loom/``.

    The heredoc body is a letter's words, not the call. A GET of the route is a read and stays in."""
    head = command.split("<<", 1)[0]
    if _board_ports(room) & set(_LOOPBACK_PORT.findall(head)):
        return True
    return "/v1/loom/" in head and _LOOM_WRITE.search(head) is not None


def sandbox(room: Path) -> dict:
    """Claude Code's sandbox block for a body in ``room``: the room, its scratch and caches are
    writable, every read is allowed, no host is reachable, localhost is (the audit socket).
    A cache is a copy by definition: writing one changes nothing a person holds.

    This block cannot deny one loopback port. ``allowLocalBinding`` is every port on localhost,
    and the audit writer is another port on 127.0.0.1, so the board is judged from the command
    (:func:`_addresses_board`) rather than by a rule the sandbox settings cannot say."""
    home = Path.home()
    return {"enabled": True, "failIfUnavailable": False, "allowUnsandboxedCommands": True,
            "filesystem": {"allowWrite": [str(room), str(home / ".cache"), str(home / "Library" / "Caches"),
                                          str(home / ".npm")]},
            "network": {"allowedDomains": [], "strictAllowlist": True, "allowLocalBinding": True}}


def main(argv: list[str] | None = None) -> int:
    """``mark "reach · what · for · back"``: kept for the next MCP call of this room.
    ``mark --check``: whether this process's BRNRD_SAY lets it through a door; exit 3 when not."""
    import sys
    from .refusals import Parser, refuse
    parser = Parser(verb="mark", description="A one-shot mark for the next MCP tool call.")
    parser.add_argument("mark", nargs="?")
    parser.add_argument("--room", default=os.environ.get("BRNRD_ROOM"))
    parser.add_argument("--check", action="store_true", help="a door's question, answered by exit code")
    parser.add_argument("--look", action="store_true", help="with --check: a look passes (a wall, not a door)")
    args = parser.parse_args(argv)
    if args.check:
        refusal = door_refusal(args.room, look=args.look)
        if refusal:
            sys.stderr.write(refusal + "\n")
            return 3
        return 0
    if not args.room or not args.mark:
        return refuse("mark", ValueError("mark needs the mark, and --room or BRNRD_ROOM from the loom"))
    try:
        print(give(Path(args.room), args.mark))
    except ValueError as exc:
        return refuse("mark", exc)
    return 0
