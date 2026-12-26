"""A body's tool calls, a line at each end, for a person watching a strand work.

The jack appends a start line at the pre hook and an end line at the post
hook to ``port/tools.jsonl``; the two share the call's ``id``
(``tool_use_id``). A start carries ``cmd``, a Bash command's first line with
its secrets masked, and ``say``, the body's last sentence when it changed.
``arg`` is the one safe word: a Bash call's description, a file's basename,
a search pattern. A start whose file sits in the room's self also carries
``path``, relative to the self (``threads/wiki/design.md``), so the reads of
one page can be counted across rooms. The append is one write and never raises: a lost line
costs nothing, a slowed or failed hook costs the body. The file rotates to
``tools.jsonl.1`` past ``CAP`` bytes, so a room holds at most twice that.

A start carries ``w`` when the call produces (an edit, a commit, a letter) and
``sim`` when its command, read whole, can boot an iOS simulator;
an end carries ``out``, the bytes the call brought back. ``reads`` folds the
two into the gauge's reads before a body's first line.

``read`` pairs the lines into calls and ``live`` says what is open now. A
codex body runs no tool hooks; all three read its rollout log instead.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from brr.pause import read_paused_record
from brr.redact import redact_detail

CAP = 1_000_000
ARG_MAX = 80
CMD_MAX = 120
SAY_MAX = 160
TAIL = 64_000

_PATH_KEYS = ("file_path", "notebook_path", "path")
_PATTERN_KEYS = ("pattern", "query")
# The shape of cloud_publisher's heredoc pattern; that module is too heavy
# to import on every call.
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_USERINFO_RE = re.compile(r"://[^/\s@]+@")
_LONG_RE = re.compile(r"[A-Za-z0-9_\-+=]{32,}")
# user:pass after -u or --user (curl, wget): keep the user, mask the rest.
_USERPASS_RE = re.compile(r"(?<!\S)((?:-u|--user)(?:=|\s*)(?:'[^':]*:|\"[^\":]*:|[^\s:'\"]*:))(?:[^']*(?=')|[^\"]*(?=\")|[^\s'\"]+)")
# A value after -p, glued (mysql -pSECRET) or spaced (sshpass -p SECRET),
# unless it reads as a port (or a port map), a path, a variable or a pytest
# plugin. A quoted value is masked whole, quotes kept.
_SHORT_P_RE = re.compile(r"(?<!\S)(-p\s*)(?:(['\"])(?:(?!\2).)*\2|(?![\d:]+(?:\s|$)|[-/.~$]|no:)[^\s/'\"]+(?=\s|$))")
_SENTENCE_RE = re.compile(r"(?<=[.!?:])\s")
_PRODUCE_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit", "apply_patch"})
#: The tool names a body's shell call arrives under. Claude and Codex 0.172 send Bash,
#: Grok 1.0 run_terminal_command; the rest are older Codex names.
SHELL_TOOLS = frozenset({"Bash", "exec", "exec_command", "shell", "run_terminal_command"})
_VERBS = r"(?:send-self|send|publish|wish|ask|settle)\b"
_PRODUCE_RE = re.compile(
    r"(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*(?:git(?:\s+-C\s+\S+)?\s+commit\b"
    rf"|(?:\S*/)?brnrd\s+runtime\s+{_VERBS}|python3?\s+-m\s+brr\.loom\.runtime\s+{_VERBS})")


def _path(room: Path) -> Path:
    return Path(room) / "port" / "tools.jsonl"


def _cap(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1] + "…"


def arg_of(tool: str, given: object) -> str:
    """The one safe word for a call. Bash says only its description."""
    if not isinstance(given, dict):
        return ""
    if tool == "apply_patch":
        from .patch import paths

        try:
            text = ", ".join(Path(path).name for path in paths(given))
        except ValueError:
            text = ""
    elif tool == "Bash":
        text = given.get("description")
    elif tool in {"Agent", "Task"}:
        text = given.get("description")
    elif tool == "WebFetch":
        # A URL's path and query can carry a token; its host cannot.
        text = urlsplit(str(given.get("url") or "")).hostname
    else:
        text = next((given[key] for key in _PATTERN_KEYS if given.get(key)), None)
        if text is None:
            text = next((Path(str(given[key])).name for key in _PATH_KEYS if given.get(key)), None)
    if not isinstance(text, str):
        return ""
    return _cap(text, ARG_MAX)


def self_path(room: Path, given: object, cwd: object = None) -> str:
    """A file call's path relative to the room's self, or ``""`` outside it."""
    if not isinstance(given, dict):
        return ""
    raw = next((given[key] for key in _PATH_KEYS if isinstance(given.get(key), str) and given[key]), None)
    if raw is None:
        return ""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(cwd if isinstance(cwd, str) and cwd else room) / path
    path = Path(os.path.normpath(path))
    room = Path(room)
    for base in (room / "self", room):
        if not (base / "core" / "loom").is_dir():
            continue
        for root in {base, base.resolve()}:
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            return _cap(rel, 200)
    return ""


_SHA_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


def blobs_named(room: Path, given: object) -> list[str]:
    """The home's stored blobs a call's whole input names, by sha.

    ``cmd`` masks a 64-hex name as a secret and cuts at ``CMD_MAX``, so a file
    opened by shell would read as never opened (attachment.unopened). Only a
    sha that is a blob of this home is kept: it is a name here, not a secret."""
    try:
        text = given if isinstance(given, str) else json.dumps(given)
    except (TypeError, ValueError):
        return []
    found = dict.fromkeys(_SHA_RE.findall(text))
    if not found:
        return []
    store = Path(room).parent.parent / "blobs"
    return [sha for sha in list(found)[:16] if (store / sha).is_file()]


def _masked(text: str) -> str:
    text = _USERINFO_RE.sub("://<redacted>@", redact_detail(text))
    text = _USERPASS_RE.sub(r"\1<redacted>", text)
    text = _SHORT_P_RE.sub(lambda m: m[1] + (m[2] or "") + "<redacted>" + (m[2] or ""), text)
    return _LONG_RE.sub(lambda m: "<redacted>" if re.search(r"[A-Za-z]", m[0]) and re.search(r"\d", m[0])
                        else m[0], text)


_SIM_RE = re.compile(r"\bsimctl\s+boot(?:status)?\b|\bxcodebuild\b.*\btest(?:-without-building)?\b"
                     r"|\bflutter\s+(?:run|drive|emulators)\b|\bopen\b.*\bSimulator\b", re.S)


def boots_simulator(command: object) -> bool:
    """Whether a shell command, read whole, can leave an iOS simulator booted."""
    return isinstance(command, str) and _SIM_RE.search(command) is not None


def cmd_of(command: object) -> str:
    """A command's first line, a heredoc's body cut, secrets masked."""
    if not isinstance(command, str) or not command.strip():
        return ""
    lines = command.strip().splitlines()
    head = lines[0]
    heredoc = _HEREDOC_RE.search(head)
    if heredoc:
        head = head[: heredoc.end()] + " …"
    elif len(lines) > 1:
        head += " …"
    return _cap(_masked(head), CMD_MAX)


def _segments(command: str) -> list[str] | None:
    """The command's parts between ``;``, ``&``, ``|`` and newlines outside quotes, so a
    commit message's ``;`` is no separator. ``None`` for a command substitution outside
    single quotes: what it runs is not a landing verb, whatever the part starts with."""
    parts, part, quote, i = [], [], "", 0
    while i < len(command):
        char = command[i]
        if quote != "'" and (char == "`" or command.startswith("$(", i)):
            return None
        if char == "\\" and quote != "'" and i + 1 < len(command):
            part.append(command[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char == "&" and (command[i - 1:i] in "<>" and i or command[i + 1:i + 2] == ">"):
            pass  # a redirect (``2>&1``, ``&>``), not a separator
        elif char in ";&|\n":
            parts.append("".join(part))
            part = []
            i += 1
            continue
        part.append(char)
        i += 1
    parts.append("".join(part))
    return parts


def produces(tool: str, given: object) -> bool:
    """A call that leaves a line: a file written, a commit, a letter or a wish moved.

    The whole command is read, not ``cmd``: a room's commands open with a long
    ``cd`` and a commit past the cut would read as a read.
    """
    if tool in _PRODUCE_TOOLS:
        return True
    command = given.get("command") if isinstance(given, dict) else None
    if tool not in SHELL_TOOLS or not isinstance(command, (str, list)):
        return False
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    parts = _segments(command) or [command]
    return any(_PRODUCE_RE.match(part.strip()) for part in parts)


def _size(value: object) -> int:
    if value is None:
        return 0
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return len(text.encode("utf-8", errors="replace"))


def _sentence(text: str) -> str:
    text = " ".join(text.split())
    return _cap(_masked(_SENTENCE_RE.split(text, 1)[0]), SAY_MAX) if text else ""


def _said(transcript: object) -> str:
    """The first sentence of the body's newest narration in its transcript."""
    if not isinstance(transcript, str) or not transcript:
        return ""
    with open(transcript, "rb") as handle:
        handle.seek(max(0, os.fstat(handle.fileno()).st_size - TAIL))
        raw = handle.read().decode(errors="replace")
    for line in reversed(raw.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        content = (entry.get("message") or {}).get("content")
        texts = [b.get("text") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
        if texts and isinstance(texts[-1], str) and texts[-1].strip():
            return _sentence(texts[-1])
    return ""


def note(room: Path, stdin_text: str, phase: str = "post") -> None:
    """Append this call's start (``pre``) or end (``post``, ``refused``) line. Swallows every error."""
    try:
        payload = json.loads(stdin_text)
        tool = payload.get("tool_name") if isinstance(payload, dict) else None
        if not isinstance(tool, str) or not tool:
            return
        given = payload.get("tool_input")
        row: dict = {"at": round(time.time(), 3), "end": 0 if phase == "pre" else 1,
                     "tool": tool[:40], "arg": arg_of(tool, given)}
        if isinstance(payload.get("tool_use_id"), str):
            row["id"] = payload["tool_use_id"][:80]
        path = _path(room)
        if phase == "pre":
            if tool == "Bash" and isinstance(given, dict):
                row["cmd"] = cmd_of(given.get("command"))
            if tool in SHELL_TOOLS and isinstance(given, dict) and boots_simulator(given.get("command")):
                row["sim"] = 1  # ``cmd`` is cut; a body's end reads this (simulators.py)
            named = blobs_named(room, given)
            if named:
                row["blobs"] = named
            where = self_path(room, given, payload.get("cwd"))
            if where:
                row["path"] = where
            if isinstance(payload.get("agent_id"), str):
                row["by"] = payload["agent_id"][:40]
            if produces(tool, given):
                row["w"] = 1
            try:
                said = _said(payload.get("transcript_path"))
                last = path.with_suffix(".say")
                if said and said != (last.read_text() if last.exists() else ""):
                    last.write_text(said)
                    row["say"] = said
            except OSError:
                pass
        else:
            if isinstance(payload.get("duration_ms"), (int, float)):
                row["ms"] = int(payload["duration_ms"])
            if "tool_response" in payload:
                row["out"] = _size(payload["tool_response"])
            if phase == "refused" or payload.get("hook_event_name") == "PostToolUseFailure":
                row["failed"] = 1
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
        try:
            if path.stat().st_size > CAP:
                os.replace(path, path.with_name(path.name + ".1"))
        except OSError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 - the trace must never cost the hook
        return


def _call(at: float, row: dict) -> dict:
    return {"at": at, "end": None, "ms": None, "tool": str(row.get("tool", "")), "arg": str(row.get("arg", "")),
            "cmd": str(row.get("cmd", "")), "say": str(row.get("say", "")), "by": str(row.get("by", "")),
            "failed": False, "w": bool(row.get("w")), "out": None, "path": str(row.get("path", "")),
            "blobs": [str(sha) for sha in row.get("blobs") or () if isinstance(sha, str)]}


def _close(call: dict, at: float, row: dict) -> None:
    ms = row.get("ms")
    call.update(end=at, ms=int(ms) if isinstance(ms, (int, float)) else round((at - call["at"]) * 1000),
                failed=bool(row.get("failed")))
    if isinstance(row.get("out"), int):
        call["out"] = row["out"]


def _hooked(room: Path, tail: int = 0) -> list[dict]:
    """The hook lines paired into calls, oldest first by start."""
    calls: list[dict] = []
    by_id: dict[str, dict] = {}
    anonymous: list[dict] = []
    path = _path(room)
    for part in (() if tail else (path.with_name(path.name + ".1"),)) + (path,):
        try:
            with open(part, "rb") as handle:
                if tail:
                    handle.seek(max(0, os.fstat(handle.fileno()).st_size - tail))
                text = handle.read().decode(errors="replace")
        except OSError:
            continue
        for raw in text.splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(row, dict) or not isinstance(row.get("at"), (int, float)):
                continue
            at, ident = float(row["at"]), row.get("id")
            if "end" not in row:  # a line from before starts were written
                call = _call(at, row)
                _close(call, at, {})
                calls.append(call)
            elif not row["end"]:
                call = _call(at, row)
                calls.append(call)
                if isinstance(ident, str):
                    by_id[ident] = call
                else:
                    anonymous.append(call)
            else:
                if isinstance(ident, str):
                    call = by_id.pop(ident, None)
                else:
                    call = next((c for c in anonymous if c["tool"] == row.get("tool")), None)
                    if call is not None:
                        anonymous.remove(call)
                if call is None:  # an end whose start was lost is still a whole call
                    ms = row.get("ms")
                    call = _call(at - (ms / 1000 if isinstance(ms, (int, float)) else 0), row)
                    calls.append(call)
                _close(call, at, row)
    calls.sort(key=lambda c: c["at"])
    return calls


# --- codex: no tool hooks, so its rollout log is the trace -----------------

_CMD_RE = re.compile(r"""\bcmd["']?\s*:\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")""")
_CELL_RE = re.compile(r"Script running with cell ID (\w+)")
_rollouts: dict[str, Path] = {}
_parsed: dict[Path, tuple[int, dict]] = {}


def _thread_id(room: Path) -> str:
    """The codex thread this room's body runs, from its last ``thread.started``."""
    found = ""
    try:
        with open(Path(room) / "port" / "body.log", errors="replace") as handle:
            for line in handle:
                if '"thread.started"' in line:
                    try:
                        found = json.loads(line).get("thread_id") or found
                    except (ValueError, AttributeError):
                        pass
    except OSError:
        pass
    return found if isinstance(found, str) else ""


def _rollout(room: Path) -> Path | None:
    thread = _thread_id(room)
    if not thread or not re.fullmatch(r"[\w-]+", thread):
        return None
    if thread not in _rollouts:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        found = sorted(home.glob(f"sessions/*/*/*/rollout-*-{thread}.jsonl"))
        if not found:
            return None
        _rollouts[thread] = found[-1]
    return _rollouts[thread]


def _stamp(text: object) -> float | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _codex_command(name: str, given: object) -> str:
    """The whole command a codex call ran, unmasked: for ``produces``, never stored."""
    if isinstance(given, str) and name == "exec":
        found = _CMD_RE.search(given)
        if not found:
            return ""
        quoted = found[1] if found[1] is not None else found[2]
        return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), quoted)
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            return ""
    if isinstance(given, dict):
        command = given.get("cmd") or given.get("command")
        if isinstance(command, list):
            command = " ".join(map(str, command))
        return command if isinstance(command, str) else ""
    return ""


def _codex_cmd(name: str, given: object) -> str:
    command = _codex_command(name, given)
    return cmd_of(command) if command else ""


def _codex_step(state: dict, record: dict) -> None:
    payload = record.get("payload")
    at = _stamp(record.get("timestamp"))
    if not isinstance(payload, dict) or at is None:
        return
    kind = payload.get("type")
    if kind == "message" and payload.get("role") == "assistant" and payload.get("phase") == "commentary":
        text = " ".join(b.get("text", "") for b in payload.get("content") or [] if isinstance(b, dict))
        if text.strip():
            state["say"] = _sentence(text)
            state["said"] = True
        return
    ident = payload.get("call_id")
    if not isinstance(ident, str):
        return
    if kind in ("custom_tool_call", "function_call"):
        name = str(payload.get("name") or "")
        given = payload.get("input") if kind == "custom_tool_call" else payload.get("arguments")
        if name == "wait":
            try:
                cell = str(json.loads(given).get("cell_id"))
            except (ValueError, TypeError, AttributeError):
                cell = ""
            running = state["cells"].get(cell)
            if running is not None:  # still the exec's own call: one command, one timer
                running.update(end=None, ms=None)
                state["open"][ident] = running
                return
        command = _codex_command(name, given)
        call = _call(at, {"tool": name, "cmd": cmd_of(command) if command else "",
                          "w": produces(name, {"command": command}) if command else name in _PRODUCE_TOOLS,
                          "blobs": blobs_named(state["room"], given) if "room" in state else []})
        if state.pop("said", False):
            call["say"] = state["say"]
        state["calls"].append(call)
        state["open"][ident] = call
    elif isinstance(kind, str) and kind.endswith("_output"):
        call = state["open"].pop(ident, None)
        if call is None:
            return
        _close(call, at, {"out": (call["out"] or 0) + _size(payload.get("output"))})
        cell = _CELL_RE.search(json.dumps(payload.get("output"))[:2000])
        if cell:
            state["cells"][cell[1]] = call
            call.update(end=None, ms=None)


def _codex(room: Path) -> tuple[list[dict], str]:
    """A codex room's calls and its last narration, read on from where the last read stopped."""
    path = _rollout(room)
    if path is None:
        return [], ""
    offset, state = _parsed.get(path, (0, None))
    if state is None:
        state = {"calls": [], "open": {}, "cells": {}, "say": "", "room": Path(room)}
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            chunk = handle.read()
    except OSError:
        return [], ""
    whole = chunk[: chunk.rfind(b"\n") + 1]
    for line in whole.decode(errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            _codex_step(state, record)
    _parsed[path] = (offset + len(whole), state)
    return state["calls"], state["say"]


def _calls(room: Path, tail: int = 0) -> tuple[list[dict], str]:
    calls = _hooked(room, tail)
    if calls:
        return calls, ""
    return _codex(room)


def read(room: Path, since: float = 0.0, limit: int = 500) -> list[dict]:
    """The room's last ``limit`` calls still running or ended after ``since``, oldest first.

    Each is ``{at, end, ms, tool, arg, cmd, say, by, failed, w, out, path}``: ``at``
    is its start, ``end`` is None while it runs.
    """
    rows = [dict(c) for c in _calls(room)[0] if c["end"] is None or c["end"] > since]
    return rows[-limit:] if limit else rows


def reads(room: Path, since: float) -> dict | None:
    """What a body read before its first line, from the calls started at or after ``since``.

    ``before`` counts the calls before the first that produces, and
    ``before_bytes`` what they brought back; ``first_s`` is the seconds from
    ``since`` to that call, None when the body made none. Bytes are None when
    no call carried them (a trace from before ``out``). None: no calls traced.
    """
    calls = [c for c in _calls(room)[0] if c["at"] >= since]
    if not calls:
        return None
    first = next((i for i, c in enumerate(calls) if c["w"] and c["end"] is not None and not c["failed"]), None)
    before = calls if first is None else calls[:first]
    sized = any(c["out"] is not None for c in calls)
    return {"calls": len(calls), "before": len(before),
            "before_bytes": sum(c["out"] or 0 for c in before) if sized else None,
            "bytes": sum(c["out"] or 0 for c in calls) if sized else None,
            "first_s": None if first is None else round(calls[first]["at"] - since),
            "first_at": None if first is None else calls[first]["at"],
            "first_end": None if first is None else calls[first]["end"]}


def live(room: Path) -> dict:
    """What the body is on now: its open calls, its last line, when it last ended a call, and its pause."""
    calls, said = _calls(room, tail=TAIL * 4)
    if not said:
        try:
            said = _path(room).with_suffix(".say").read_text()
        except OSError:
            said = ""
    ended = [c["end"] for c in calls if c["end"] is not None]
    paused = read_paused_record(Path(room) / "port") or None
    return {"open": [dict(c) for c in calls if c["end"] is None], "say": said,
            "last_end": max(ended) if ended else None, "paused": paused}


def first_words(facts, ids) -> dict:
    """The letter presence clock, shared with the board and connector lifecycle."""
    from .letter_presence import first_words as clock
    return clock(facts, ids)


def tokens_through(room: Path, shell: str, since: float, first: float, end: float) -> int | None:
    """Raw reported tokens for requests up to the first producing tool call."""
    if shell == "codex":
        path = _rollout(room)
    elif shell == "claude":
        from .jack import _state
        transcript = _state(room).get("transcript")
        path = Path(transcript) if transcript else None
    else:
        return None
    if path is None:
        return None
    usages = {}
    try:
        with path.open() as rows:
            for raw in rows:
                if '"usage"' not in raw and '"token_count"' not in raw:
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                at = _stamp(row.get("timestamp"))
                if at is None or at < since:
                    continue
                if shell == "codex" and at <= end:
                    payload = row.get("payload") or {}
                    info = payload.get("info") or {}
                    if payload.get("type") == "token_count" and (usage := info.get("last_token_usage")):
                        usages[at] = int(usage.get("total_tokens") or 0)
                elif shell == "claude" and at <= first and row.get("type") == "assistant":
                    message = row.get("message") or {}
                    if usage := message.get("usage"):
                        usages[message.get("id") or at] = sum(int(usage.get(key) or 0) for key in (
                            "input_tokens", "output_tokens", "cache_read_input_tokens",
                            "cache_creation_input_tokens"))
    except OSError:
        return None
    return sum(usages.values()) if usages else None
