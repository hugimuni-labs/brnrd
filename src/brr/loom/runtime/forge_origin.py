"""Stamp body writes made through a room's authenticated gh stand-in."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from .home import home_of_room, strand_of_room

# The small subset of gh's flags whose values must be skipped when locating
# the body or endpoint. Boolean flags do not consume the next word.
_VALUE_FLAGS = {
    "--body", "-b", "--body-file", "-F", "--comment", "-c",
    "--title", "-t", "--base", "-B", "--head", "-H", "--repo", "-R",
    "--assignee", "-a", "--label", "-l", "--milestone", "-m",
    "--project", "-p", "--reviewer", "-r", "--template", "-T",
    "--add-assignee", "--add-label", "--add-project", "--add-reviewer",
    "--remove-assignee", "--remove-label", "--remove-project", "--remove-reviewer",
}
_API_FLAGS = {
    "--method", "-X", "--input", "--field", "-F", "--raw-field", "-f",
    "--header", "-H", "--hostname", "--cache", "--jq", "-q",
    "--template", "-t", "--preview", "-p",
}
_POST = re.compile(r"(?:issues|pulls|issues/\d+/comments|"
                   r"pulls/\d+/(?:reviews|comments(?:/\d+/replies)?|reviews/\d+/events))")
_PATCH = re.compile(r"(?:(?:issues|pulls)/\d+|(?:issues|pulls)/comments/\d+|pulls/\d+/reviews/\d+)")
_HANDLE = re.compile(r"^\s*handle\.*:\s*([^\r\n]+)", re.M)
_NAME = re.compile(r"^[ \t]*name:[ \t]*([^\r\n]+)", re.M)

#: Most a pull request body may be, counted as written before the attribution.
PR_BODY_LIMIT = 1500
#: The deliberate flag a caller adds to write a PR body over the limit; stripped before gh runs.
PR_BODY_OVERRIDE = "--pr-body-override"


class _Refused(Exception):
    def __init__(self, length: int):
        self.length = length


def _refusal(length: int) -> str:
    return (
        f"gh: refused: PR body is {length:,} characters; the limit is {PR_BODY_LIMIT:,}.\n"
        "\n"
        "Why: the PR body is the reviewer's summary, so it stays short and scannable — "
        "What changed, Files touched, Proof it works. Review history, pasted logs, "
        "probe tables and timing tables belong in the thread.\n"
        "\n"
        "Fix: trim the body to What, Files, Proof; the limit counts it as written, "
        "before the attribution footer is added.\n"
        "\n"
        f"Override: add {PR_BODY_OVERRIDE} to this command if you judge the longer "
        "body is truly needed; the stand-in strips it before gh runs."
    )


def _check_pr_body(length: int) -> None:
    if length > PR_BODY_LIMIT:
        raise _Refused(length)


def _check_pr_bytes(payload: bytes) -> None:
    try:
        text = payload.decode()
    except UnicodeError:
        return
    _check_pr_body(len(text))


def _take_override(args: list[str]) -> bool:
    """Remove this stand-in's override flag from a PR body command; True when given."""
    if not args or not (args[0] == "api" or (len(args) > 1 and args[0] == "pr"
                                             and args[1] in {"create", "edit"})):
        return False
    valued = _API_FLAGS if args[0] == "api" else _VALUE_FLAGS
    options = list(_options(args, 1 if args[0] == "api" else 2, valued))
    drop = [index for index, flag, _, _ in options if flag == PR_BODY_OVERRIDE]
    for index in reversed(drop):
        del args[index]
    return bool(drop)


def _line(room: Path) -> tuple[str, str]:
    from .ledger import read_facts
    from .project import sender_threads
    from .publish import dashboard_base, wish_provenance, _link, _thread_url

    home = home_of_room(room)
    install = home.install_id()
    facts = read_facts(home)
    thread = sender_threads(facts).get(strand_of_room(room))
    _, people, _ = wish_provenance(facts, thread) if thread else ([], [], set())
    identity = next((path.read_text(encoding="utf-8") for path in
                     (room / "self/core/identity.md", room / "core/identity.md",
                      home.root / "self/core/identity.md") if path.is_file()), "")
    match = _HANDLE.search(identity) or _NAME.search(identity)
    resident = _plain(match[1]) if match else "brnrd"
    names = ", ".join(_plain(name) for name in people if "@" not in name)
    line = f"Attributed to {resident} for {names or 'no recorded person'} · install {install}"
    if thread:
        base = dashboard_base(home)
        line += f" · thread {_link(thread, _thread_url(base, thread)) if base else thread}"
    return line, install


def _plain(text: str) -> str:
    """Keep ledger display names on one line and inert in GitHub Markdown."""
    return re.sub(r"([\\`*_{}\[\]<>|])", r"\\\1", " ".join(text.split()))


def _options(args: list[str], start: int, valued: set[str]):
    """Yield (position, flag, value, width), keeping each value with its own flag."""
    index = start
    flags = True
    while index < len(args):
        arg = args[index]
        if flags and arg == "--":
            flags = False
        elif flags and arg.startswith("-") and arg != "-":
            flag, sep, value = arg.partition("=")
            if not sep and not arg.startswith("--") and arg[:2] in valued and len(arg) > 2:
                flag, sep, value = arg[:2], "=", arg[2:]
            if not sep and flag in valued and index + 1 < len(args):
                yield index, flag, args[index + 1], 2
                index += 2
                continue
            yield index, flag, value if sep else None, 1
        else:
            yield index, None, arg, 1
        index += 1


def _file(path: str) -> bytes:
    return sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()


def _body(args: list[str], stamp: Callable[[str], str], *, override: bool = False) -> tuple[bytes, int | None] | None:
    valued = _VALUE_FLAGS
    if args[1] == "review":
        valued = valued - {"--comment", "-c", "-a", "-r"}
    options = list(_options(args, 2, valued))
    if any(flag in {"--help", "-h", "--web", "-w", "--dry-run", "--delete-last"} for _, flag, _, _ in options):
        return None
    close = args[1] in {"close", "reopen"}
    pr_body = args[0] == "pr" and args[1] in {"create", "edit"} and not override
    inline = {"--comment", "-c"} if close else {"--body", "-b"}
    files = set() if close else {"--body-file", "-F"}
    bodies = [option for option in options if option[1] in inline | files]
    if len(bodies) != 1 or bodies[0][2] is None:
        return None  # gh owns editor, fill, template and invalid flag combinations.
    index, flag, value, width = bodies[0]
    if flag in files:
        payload = _file(value)
        if pr_body:
            _check_pr_bytes(payload)
        args[index:index + width] = ["--body-file", "-"]
        return _stamp_bytes(payload, stamp), index + 1 if value != "-" else None
    if pr_body:
        _check_pr_body(len(value))
    args[index:index + width] = [flag, stamp(value)]
    return None


def _api(args: list[str], stamp: Callable[[str], str], *, override: bool = False) -> tuple[bytes, int | None] | None:
    options = list(_options(args, 1, _API_FLAGS))
    if any(flag in {"--help", "-h", "--paginate", "--slurp"} for _, flag, _, _ in options):
        return None
    endpoint = next((value for _, flag, value, _ in options if flag is None), "")
    path = endpoint.partition("?")[0].lstrip("/")
    parts = path.split("/", 3)
    if len(parts) != 4 or parts[0] != "repos" or not all(parts[1:3]):
        return None
    resource = parts[3]
    method = next((value for _, flag, value, _ in reversed(options) if flag in {"--method", "-X"}), None)
    fields = [option for option in options if option[1] in {"--field", "-F", "--raw-field", "-f"}]
    # gh defaults to POST when it receives fields. An input stream alone can
    # still be a GET, so require an explicit write method in that case.
    method = (method or ("POST" if fields else "GET")).upper()
    route = {"POST": _POST, "PATCH": _PATCH}.get(method)
    if route is None or not route.fullmatch(resource):
        return None
    pr_body = (not override and ((method == "POST" and resource == "pulls")
                                 or (method == "PATCH" and re.fullmatch(r"pulls/\d+", resource) is not None)))
    inputs = [option for option in options if option[1] == "--input"]
    if inputs:
        if len(inputs) != 1 or inputs[0][2] is None:
            return None
        index, _, value, width = inputs[0]
        if value == "-" and any((other or "").endswith("=@-") for _, _, other, _ in fields):
            return None
        payload = _file(value)
        target = index + 1 if value != "-" else None
        args[index:index + width] = ["--input", "-"]
        try:
            data = json.loads(payload)
        except (ValueError, UnicodeError):
            return payload, target
        if not isinstance(data, dict):
            return payload, target
        if pr_body and isinstance(data.get("body"), str):
            _check_pr_body(len(data["body"]))
        rows = [data]
        if re.fullmatch(r"pulls/\d+/reviews", resource) and isinstance(data.get("comments"), list):
            rows.extend(comment for comment in data["comments"] if isinstance(comment, dict))
        changed = False
        for row in rows:
            if isinstance(row.get("body"), str):
                new = stamp(row["body"])
                changed |= new != row["body"]
                row["body"] = new
        return (json.dumps(data).encode() if changed else payload), target

    bodies = [option for option in fields if (option[2] or "").startswith("body=")]
    if not bodies:
        return None
    index, flag, value, width = bodies[-1]  # gh uses the final scalar value.
    body = value.partition("=")[2]
    if flag in {"--field", "-F"}:
        if (body in {"true", "false", "null"} or re.fullmatch(r"[+-]?[0-9]+", body)
                or any(placeholder in body for placeholder in ("{owner}", "{repo}", "{branch}"))):
            return None  # gh owns typed conversion and repository substitutions.
    if flag in {"--field", "-F"} and body.startswith("@"):
        path = body[1:]
        if path == "-" and any((other or "").endswith("=@-") for pos, _, other, _ in fields if pos != index):
            return None
        payload = _file(path)
        if pr_body:
            _check_pr_bytes(payload)
        args[index:index + width] = ["--field", "body=@-"]
        return _stamp_bytes(payload, stamp), index + 1 if path != "-" else None
    if pr_body:
        _check_pr_body(len(body))
    args[index:index + width] = ["--raw-field", "body=" + stamp(body)]
    return None


def _stamp_bytes(payload: bytes, stamp: Callable[[str], str]) -> bytes:
    try:
        return stamp(payload.decode()).encode()
    except UnicodeError:
        return payload


def main(argv: list[str]) -> int:
    from .publish import sign

    room, gh, *args = argv

    @lru_cache(maxsize=1)
    def origin():
        return _line(Path(room))

    def stamp(body: str) -> str:
        # Keep a consumed stdin replayable even if provenance cannot be read.
        try:
            return sign(body, *origin())
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"gh: could not read resident attribution ({type(exc).__name__})", file=sys.stderr)
            return body

    override = _take_override(args)
    try:
        payload = (_api(args, stamp, override=override) if args[0] == "api"
                   else _body(args, stamp, override=override))
    except _Refused as exc:
        print(_refusal(exc.length), file=sys.stderr)
        return 1
    except (OSError, UnicodeError):
        payload = None  # Let gh report an unreadable body file in its usual way.
    if payload is None:
        os.execv(gh, [gh, *args])
    data, target = payload
    if target is None:
        result = subprocess.run([gh, *args], input=data)
    else:
        # Keep gh's stdin and terminal intact when the caller supplied a file.
        with NamedTemporaryFile() as body_file:
            body_file.write(data)
            body_file.flush()
            args[target] = args[target].removesuffix("-") + body_file.name
            result = subprocess.run([gh, *args])
    return result.returncode if result.returncode >= 0 else 128 - result.returncode
