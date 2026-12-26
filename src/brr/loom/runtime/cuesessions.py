"""Cues shown before the jack wrote them down, read back from the engines' own session files.

Claude Code (and every provider that runs on it) keeps each hook's text as an attachment;
Codex keeps it as a developer message, or a ``<hook_prompt>`` at a stop. The other engines keep
neither, so their bodies are missing here. A rest leaves no row in either file: it is the end of
a turn that no held stop follows. Fuel at a past rest is the nearest reading any of these texts
quoted (``claude session 87% at …, week 98% at …``), so it is only as fresh as that line.
"""

from __future__ import annotations

import html
import json
import re
from bisect import bisect_right
from pathlib import Path

from .cuelog import HELD, NAMED, Showing, _epoch, asks, wake_asks

#: A letter that comes later than this after the turn ended is what ended a rest.
PROMPT = 30.0
#: A fuel reading older than this says nothing about a rest.
FRESH = 6 * 3600.0
_WEEK = re.compile(r"(?:^|· |: )([a-z][\w-]*) (?:[a-z]+ [\d.]+% at \S+ [\d:]+Z, )?week ([\d.]+)% at (\d{4}-\d\d-\d\d \d\d:\d\d)Z", re.M)
_CWD = re.compile(r"/rooms/(s-[0-9a-z]+-[0-9a-z]+)/self$")


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text", "") for part in content or () if isinstance(part, dict))


def claude_rows(lines):
    """``(at, what, text)``: ``wake``, ``start``, ``pre``, ``post``, ``stop``, and ``end`` for a finished turn."""
    woke = False
    for line in lines:
        if not ('"hook_' in line or '"end_turn"' in line or (not woke and '"type":"user"' in line)):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("isSidechain") or not row.get("timestamp"):
            continue
        at, message, note = _epoch(row["timestamp"]), row.get("message") or {}, row.get("attachment") or {}
        if row.get("type") == "user" and not woke:
            woke = True
            yield at, "wake", _text(message.get("content"))
        elif row.get("type") == "assistant" and message.get("stop_reason") == "end_turn":
            yield at, "end", ""
        elif note.get("type") == "hook_blocking_error" and note.get("hookEvent") == "Stop":
            yield at, "stop", str(note["blockingError"].get("blockingError") or "")
        elif note.get("type") == "hook_additional_context":
            content = note.get("content")
            what = {"PreToolUse": "pre", "SessionStart": "start"}.get(note.get("hookEvent"), "post")
            yield at, what, "\n".join(content) if isinstance(content, list) else str(content or "")


def codex_rows(lines):
    """The same rows from a Codex rollout, which does not say which hook a text came from."""
    started = False
    for line in lines:
        if '"type":"message"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        said = row.get("payload") or {}
        if said.get("type") != "message":
            continue
        at, text = _epoch(row["timestamp"]), _text(said.get("content"))
        if said.get("role") == "assistant":
            if said.get("phase") == "final_answer":
                yield at, "end", ""
        elif text.startswith("<hook_prompt"):
            yield at, "stop", html.unescape(re.sub(r"^<hook_prompt[^>]*>|</hook_prompt>$", "", text))
        elif "\n## Held\n" in text:
            yield at, "wake", text
        elif re.search(r"^<!-- port ", text, re.M):
            yield at, "post" if started else "start", text
            started = True
        elif text.startswith(("now: ", "note (")):
            yield at, "pre", text
        elif any(shape.search(text) for _name, shape in NAMED):
            yield at, "post", text


def fold(rows, strand: str, shell: str) -> tuple[list[Showing], list[tuple[float, str, float, float]]]:
    """One session's showings and rests, and every week reading its texts quoted."""
    shown: list[Showing] = []
    fuel = []
    ended = None

    def rest(at: float) -> None:
        shown.append(Showing(at, strand, "rest", shell=shell))

    for at, what, text in rows:
        fuel += [(at, engine, float(left), _epoch(reset.replace(" ", "T") + ":00+00:00"))
                 for engine, left, reset in _WEEK.findall(text)]
        if what == "end":
            ended = at
            continue
        found = wake_asks(text) if what == "wake" else asks(text, pre=what == "pre")
        if what == "stop":
            held = HELD.search(text)
            if ended is not None and not held and at - ended > PROMPT:
                rest(ended)
            shown.append(Showing(at, strand, "stop" if held else "woke", found))
            ended = None
        else:
            if ended is not None:
                rest(ended)
                ended = None
            if found:
                shown.append(Showing(at, strand, what, found))
    if ended is not None:
        rest(ended)
    return shown, fuel


def _files(home, facts, since: float):
    """``(path, strand, shell, rows)`` for each session file of this home written since ``since``."""
    from .burn import _munged
    from .providers import harness
    from .spend import claude_projects, codex_home
    # A strand moved to another engine keeps its room: its Claude sessions are still its own.
    shells = {str(f.data.get("strand")): str(f.data.get("shell")) for f in facts
              if f.kind == "lease" and harness(str(f.data.get("shell") or "")) == "claude"}
    for strand, shell in shells.items():
        try:
            folder = claude_projects() / _munged(home.room(strand))
        except ValueError:
            continue
        for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else ():
            if path.stat().st_mtime >= since:
                yield path, strand, shell, claude_rows
    rooms = str(home.root.resolve() / "rooms")
    for path in sorted((codex_home() / "sessions").glob("*/*/*/rollout-*.jsonl")):
        if path.stat().st_mtime < since:
            continue
        with path.open(encoding="utf-8", errors="replace") as handle:
            try:
                cwd = str((json.loads(handle.readline()).get("payload") or {}).get("cwd") or "")
            except ValueError:
                continue
        found = _CWD.search(cwd)
        if found and str(Path(cwd).parent.parent).startswith(rooms):
            yield path, found.group(1), "codex", codex_rows


def _ahead(at: float, fuel: dict, home) -> list[str] | None:
    """The engines ahead of pace at ``at`` by the last reading before it, or None with no reading."""
    from datetime import datetime, timezone

    from .idle import ahead, share_for
    out, known = [], False
    for engine, rows in fuel.items():
        slot = bisect_right(rows, (at, float("inf"), 0.0)) - 1
        # A reading from before the reset says nothing after it: take the first one that follows, if it is near.
        for index in (slot, slot + 1):
            if 0 <= index < len(rows) and abs(at - rows[index][0]) <= FRESH and rows[index][2] > at > rows[index][2] - 7 * 86400:
                break
        else:
            continue
        known = True
        _, left, reset = rows[index]
        week = {"name": "week", "left_pct": left, "resets_at": datetime.fromtimestamp(reset, timezone.utc).isoformat()}
        if ahead({"windows": [week]}, at, share=share_for(home, engine)):
            out.append(engine)
    return out if known else None


def _in_flight(facts) -> dict[str, list[tuple[float, float]]]:
    ended = {str(f.data.get("run")): _epoch(f.at) for f in facts if f.kind == "run.ended"}
    out: dict[str, list[tuple[float, float]]] = {}
    for fact in facts:
        if fact.kind == "run" and fact.by.startswith("strand:"):
            stop = ended.get(str(fact.data.get("id")), float("inf"))
            out.setdefault(str(fact.data.get("thread")), []).append((_epoch(fact.at), stop))
    return out


def showings(home, facts, since: float, until: float) -> tuple[list[Showing], int]:
    """Every showing and rest in ``[since, until)`` the session files hold, and how many files were read."""
    shown: list[Showing] = []
    fuel: dict[str, list[tuple[float, float, float]]] = {}
    files = 0
    for path, strand, shell, reader in _files(home, facts, since):
        files += 1
        with path.open(encoding="utf-8", errors="replace") as handle:
            got, readings = fold(reader(handle), strand, shell)
        shown += [s for s in got if since <= s.at < until]
        for at, engine, left, reset in readings:
            fuel.setdefault(engine, []).append((at, left, reset))
    for rows in fuel.values():
        rows.sort()
    threads = {str(f.data.get("strand")): str(f.data.get("thread")) for f in facts if f.kind == "lease"}
    running = _in_flight(facts)
    for row in shown:
        if row.event == "rest":
            row.ahead = _ahead(row.at, fuel, home)
            row.runs = sum(a < row.at < b for a, b in running.get(threads.get(row.strand, ""), ()))
    return shown, files
