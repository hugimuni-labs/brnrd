"""Notes that open themselves: any note with a ``trigger:`` line is shown at the call that touches it.

One mechanism for all memory (threads/judged-acts, letter 11339): a scar, a
library page, a person's page and a service note are all notes. A note is a
markdown file on the self's main under ``memory/``, ``people/`` or
``library/``, or a product note in brnrd's ``limbs/``, with a ``trigger:``
line in its first ten lines: comma-separated phrases (a command, a host, a
path, a name). When a phrase names the call's act, the pre-tool hook shows the
note: its path, its first line, and what the loom saw happen. The act is the
verb and its object (:func:`act`): a plain word must be a command's program or
subcommand (``merge`` at ``gh pr merge``); a longer phrase, or one with a path,
flag or address in it, may stand anywhere in the call once its prose is out
(quoted text with a space, heredoc bodies, comments, a search's pattern, the
filter after a ``|``). A word in a message body names nothing (letter 12062:
``order`` in a send-self opened the Amazon page). Once per body per note, and
a scar a molted body already saw whole this wake shows as its line only: a
body remembering to open its scars is the reflex that fails, a scar shown at
every call is noise.

Two kinds of line, kept apart. The body writes what it thinks, in the note.
The loom writes what happened, in ``hands.json`` beside the journal: for each
program or host a marked call reached (mark.py), when it last worked and
when it last blocked, and why. A note with no success behind it for 30 days
is shown as unverified. When something blocked, a stop that already holds for
another reason adds one line asking for its note; the line never holds a stop
alone (a hook shows a fact or refuses, never demands). No upkeep pass:
everything here runs at a call or a stop.

Every note shows its line only: path, head and what the loom saw. The body
is one Read away; a scar's text is never pasted into the hook.

A phrase that ends in ``:`` or ``/`` is a prefix: ``telegram:`` opens at
``telegram:155783668``.

Scar displays and their outcomes go to the separate append-only scar log.
"""

from __future__ import annotations

import fcntl
import json
import re
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOTS = ("memory/", "people/", "library/")
PRODUCT = Path(__file__).resolve().parent / "hand_notes"
CACHE = "notes.json"
HANDS = "hands.json"
SCAR_PREFIX = "memory/scars/"
STALE = 30 * 86400
# At most this many notes at one call: the rest open at a later call that names them.
AT_ONCE = 5
MIN = 2
SCAR_LINES = 15
# A scar shown whole to one body of a room is shown as its line to the next for this long: one wake.
WAKE = 12 * 3600


@dataclass(frozen=True)
class Note:
    path: str
    head: str
    phrases: tuple[str, ...]


def _trigger(text: str) -> tuple[str, tuple[str, ...]]:
    """``(head, phrases)`` from a note's first ten lines; ``("", ())`` with no trigger line."""
    lines = text.splitlines()[:10]
    head = next((ln.lstrip("# ").strip() for ln in lines if ln.strip()), "")
    for ln in lines:
        if ln.lower().startswith("trigger:"):
            raw = ln.split(":", 1)[1]
            phrases = tuple(p.strip().strip("`").strip() for p in raw.split(","))
            return head, tuple(p for p in phrases if len(p) >= MIN)
    return head, ()


def _git(cwd: Path, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, input=stdin, capture_output=True, text=True, timeout=60)


def _from_self(self_repo: Path, tip: str) -> list[Note]:
    listing = _git(self_repo, "ls-tree", "-r", "--name-only", tip, *ROOTS)
    paths = [p for p in listing.stdout.splitlines() if p.endswith(".md") and not p.endswith("/index.md")]
    if not paths:
        return []
    batch = subprocess.run(["git", "cat-file", "--batch"], cwd=self_repo, capture_output=True, timeout=60,
                           input="".join(f"{tip}:{p}\n" for p in paths).encode())
    notes, out, i = [], batch.stdout, 0
    for path in paths:
        end = out.find(b"\n", i)
        if end < 0:
            break
        header = out[i:end].split()
        if len(header) < 3 or header[1] != b"blob":
            i = end + 1
            continue
        size = int(header[2])
        body = out[end + 1:end + 1 + size].decode("utf-8", "replace")
        i = end + 1 + size + 1
        head, phrases = _trigger(body)
        if phrases:
            notes.append(Note(path, head, phrases))
    return notes


def _from_product() -> list[Note]:
    notes = []
    for page in sorted(PRODUCT.glob("*.md")) if PRODUCT.is_dir() else []:
        head, phrases = _trigger(page.read_text(encoding="utf-8"))
        if phrases:
            notes.append(Note(f"brnrd:limbs/{page.name}", head, phrases))
    return notes


def _product_stamp() -> float:
    """The product notes' newest change: a loom update that edits one is seen at once."""
    try:
        return max((p.stat().st_mtime for p in PRODUCT.glob("*.md")), default=0.0)
    except OSError:
        return 0.0


def load(room: Path) -> list[Note]:
    """Every note, cached in the room's port by the self's main tip."""
    from .home import home_of_room
    from .lifecycle import main_tip
    self_repo = home_of_room(Path(room)).root / "self"
    try:
        tip = main_tip(self_repo)
    except Exception:  # noqa: BLE001 - no self, no self notes; the product's still show
        tip = ""
    cache = Path(room) / "port" / CACHE
    try:
        kept = json.loads(cache.read_text())
        if kept.get("tip") == tip and kept.get("product") == _product_stamp():
            return [Note(n["path"], n["head"], tuple(n["phrases"])) for n in kept["notes"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    notes = (_from_self(self_repo, tip) if tip else []) + _from_product()
    try:
        cache.write_text(json.dumps({"tip": tip, "product": _product_stamp(), "notes": [n.__dict__ | {"phrases": list(n.phrases)}
                                                           for n in notes]}) + "\n")
    except OSError:
        pass
    return notes


@dataclass(frozen=True)
class Act:
    """What a call does, as the matcher reads it: ``verbs`` (each command's program and its
    subcommands, ``gh pr view``) and ``text`` (the call with its prose taken out: quoted
    strings with a space in them, heredoc bodies, comments, a search's pattern)."""
    verbs: frozenset[str]
    text: str
    paths: tuple[str, ...] = ()


_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1")
_PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
# An ordinary word collides with prose, so it names the act only as its verb. A phrase with an
# underscore, a digit or a capital is an identifier (``GH_TOKEN``, ``node_modules``, ``CI``):
# it is never a program, and it names the act wherever it stands in the call's text.
_WORD = re.compile(r"[a-z][a-z-]*")
# Flags a program takes before its subcommand, each with its argument: ``git -C dir commit``.
_LEADING = {"git": {"-C", "-c", "--git-dir", "--work-tree"}, "gh": {"-R", "--repo"}}
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# A word that runs the next one: the act is the command after it.
_WRAPPERS = {"sudo", "env", "nohup", "time", "command", "exec", "nice", "caffeinate", "xargs"}
_OPS = ("&&", "||", "|", ";", "&", "\n", "$(", "(", ")", "`")


def _unheredoc(command: str) -> str:
    """The command without its heredoc bodies: what a heredoc feeds a program is its input, not the act."""
    out, lines, i = [], command.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        ends = [m.group(2) for m in _HEREDOC.finditer(line)]
        i += 1
        for end in ends:
            while i < len(lines) and lines[i].strip() != end:
                i += 1
            i += 1
    return "\n".join(out)


def _words(command: str) -> list[tuple[str, bool]]:
    """Shell words and operators: ``(word, is_operator)``. A quoted part with a space in it is
    prose (a message, a commit body, a pattern) and is dropped from its word; a quoted part
    without one (``"$f"``, ``'gh'``) is kept as written. Comments are dropped."""
    out: list[tuple[str, bool]] = []
    word, has, i, n = [], False, 0, len(command)

    def flush():
        nonlocal word, has
        if has:
            out.append(("".join(word), False))
        word, has = [], False

    while i < n:
        c = command[i]
        if c in "'\"":
            j, buf = i + 1, []
            while j < n and command[j] != c:
                if c == '"' and command[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(command[j])
                j += 1
            quoted = "".join(buf)
            if not any(ch.isspace() for ch in quoted):
                word.append(quoted)
            has = True
            i = j + 1
            continue
        if c == "\\" and i + 1 < n:
            word.append(command[i + 1] if command[i + 1] != "\n" else "")
            has = True
            i += 2
            continue
        if c in "<>" and command.startswith("&", i + 1):
            # ``2>&1``, ``<&3``: a redirect to a descriptor is one word, not an operator.
            word.append(command[i:i + 2])
            has = True
            i += 2
            continue
        if c == "#" and not has:
            while i < n and command[i] != "\n":
                i += 1
            continue
        op = next((o for o in _OPS if command.startswith(o, i)), None)
        if op:
            flush()
            out.append((op, True))
            i += len(op)
            continue
        if c.isspace():
            flush()
            i += 1
            continue
        word.append(c)
        has = True
        i += 1
    flush()
    return out


def _commands(command: str) -> tuple[list[list[str]], str]:
    """The simple commands that lead a pipeline, each as its words, and the call's text with
    the prose out and the operators kept (``| tail`` stays a phrase). A command after a ``|``
    filters another's output: its words stay in the text, but it is not a verb of the call."""
    commands, current, text, piped = [], [], [], False
    for word, is_op in _words(_unheredoc(command)):
        text.append(word)
        if is_op:
            if current and not piped:
                commands.append(current)
            current, piped = [], word == "|"
        elif word:
            current.append(word)
    if current and not piped:
        commands.append(current)
    return commands, " ".join(text)


# Shell grammar, not programs: a keyword opens or closes a block around the command that acts.
_OPENS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time"}
_CLOSES = {"done", "fi", "esac", "}", "for", "case", "select", "in", "function"}


def _verbs(words: list[str]) -> list[str]:
    """A command's program and its subcommands: ``gh pr view 12`` gives ``gh``, ``pr``, ``view``.

    Subcommands are the plain words straight after the program, before any flag, path or
    number: an argument after a flag (``grep -rn trigger``) is the act's object, not its verb.
    ``python -m mod`` runs ``mod``; ``cd`` has no subcommand, its word is a place."""
    i = 0
    while i < len(words) and (_ASSIGNMENT.match(words[i]) or words[i] in _WRAPPERS | _OPENS):
        i += 1
    if i >= len(words) or words[i] in _CLOSES:
        return []
    program = Path(words[i]).name
    rest = words[i + 1:]
    if program == "cd":
        return [program]
    if re.fullmatch(r"python[\d.]*", program) and rest[:1] == ["-m"] and len(rest) > 1:
        program, rest = rest[1], rest[2:]
    lead = _LEADING.get(program, set())
    while rest and (rest[0] in lead or rest[0].split("=")[0] in lead and "=" in rest[0]):
        rest = rest[1:] if "=" in rest[0] else rest[2:]
    verbs = [program]
    for word in rest[:3]:
        if not _PLAIN.fullmatch(word):
            break
        verbs.append(word)
    return verbs


def shell_act(command: str) -> Act:
    """A shell command's act: each command's verbs, alone and as a run from the program
    (``gh``, ``pr``, ``gh pr``, ``gh pr view``), and its words with the prose out."""
    commands, text = _commands(command)
    verbs: set[str] = set()
    for chain in map(_verbs, commands):
        low = [v.lower() for v in chain]
        verbs |= set(low) | {" ".join(low[:k]) for k in range(2, len(low) + 1)}
    return Act(frozenset(verbs), text)


def prose_act(text: str) -> Act:
    """A letter or a wish line as the matcher reads it: every word counts as named, since
    prose has no program to be the verb."""
    return Act(frozenset(w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]*", text)), text)


def act(payload: dict) -> Act:
    """What a call does: its command's verbs and objects, a file's path, a page's host; never
    its result, a message it carries or a pattern it searches for."""
    tool = str(payload.get("tool_name") or "")
    args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}

    def arg(key: str) -> str:
        value = args.get(key)
        return value if isinstance(value, str) else ""

    if arg("command") or arg("cmd"):
        return shell_act(arg("command") or arg("cmd"))
    paths = tuple(p for p in (arg("file_path"), arg("notebook_path"), arg("path")) if p)
    url, to = arg("url"), arg("to")
    verbs: set[str] = set()
    if url:
        from .mark import host
        verbs |= {label.lower() for label in host(url).split(".") if label}
    return Act(frozenset(verbs), "\n".join(x for x in (*paths, url, to) if x), paths)


def call_text(payload: dict) -> str:
    """What a call names, prose out (see :func:`act`)."""
    return act(payload).text


def _phrase(phrase: str, case: bool = False) -> re.Pattern:
    # A phrase ending in ":" or "/" is a prefix: "telegram:" names "telegram:155783668".
    tail = "" if phrase[-1:] in (":", "/") else r"(?![\w-])"
    return re.compile(rf"(?<![\w-]){re.escape(phrase)}{tail}", 0 if case else re.I)


def _hit(phrase: str, done: Act) -> bool:
    """An ordinary word names the act only as its verb (``merge`` at ``gh pr merge``, never at
    ``grep merge``); a phrase of several words, an identifier, or one with a path, flag or
    address in it (``gh pr checks``, ``GH_TOKEN``, ``board.py``, ``telegram:``) names it
    anywhere in what the call does."""
    if _WORD.fullmatch(phrase):
        return phrase in done.verbs
    if " " in phrase and phrase.lower() in done.verbs:
        return True
    if _PLAIN.fullmatch(phrase) and phrase != phrase.lower():
        # A capital is part of an identifier's spelling: ``PATH`` is not ``--path``.
        return phrase in done.text and bool(_phrase(phrase, case=True).search(done.text))
    return phrase.lower() in done.text.lower() and bool(_phrase(phrase).search(done.text))


def touched(notes: list[Note], done: "Act | str") -> list[tuple[Note, str]]:
    """Each note a phrase of which names the act, with that phrase; the most specific
    (longest phrase) first. A note is not shown at a call that opens the note itself."""
    if isinstance(done, str):
        done = shell_act(done)
    if not done.text and not done.verbs:
        return []
    out = []
    for note in notes:
        if any(p.endswith(note.path) for p in done.paths):
            continue
        hits = [p for p in note.phrases if _hit(p, done)]
        if hits:
            out.append((note, max(hits, key=len)))
    return sorted(out, key=lambda np: -len(np[1]))


# --- what happened: the loom's line, from marked calls ----------------------

def _hands_path(room: Path) -> Path:
    from .home import home_of_room
    return home_of_room(Path(room)).root / "loom" / HANDS


def _read_hands(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def hands(room: Path) -> dict:
    return _read_hands(_hands_path(room))


@contextmanager
def _edit_hands(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = _read_hands(path)
        yield record
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, sort_keys=True) + "\n")
        tmp.replace(path)


def _hand_key(payload: dict) -> str | None:
    from . import mark
    if payload.get("tool_name") == "Bash":
        command = str((payload.get("tool_input") or {}).get("command") or "")
        if mark.shell_mark(command) is None:
            return None
        found = mark._ASSIGN.search(command.split("<<", 1)[0])
        return mark.program(command[found.end():] if found else command)
    if payload.get("tool_name") == "WebFetch":
        return mark.host(str((payload.get("tool_input") or {}).get("url") or ""))
    return None


# Per-note stamps, beside the program and host keys: ``{path: {worked, blocked, why, by}}``.
NOTES = "/notes"


def _own(found: list[tuple[Note, str]], done: Act) -> list[Note]:
    """The notes a call is about: a note alone of its kind (limb or not), else each with a
    phrase no other touched note of its kind shares. An ``osascript`` call that names
    ``brnrd.dev`` is the Safari limb's, not the Amazon limb's that also lists ``osascript``;
    a call that names only what both share is neither's. A scar that shares a limb's phrase
    takes nothing from the limb."""
    hits = {n.path: {p.lower() for p in n.phrases if _hit(p, done)} for n, _ in found}

    def limb(path: str) -> bool:
        return path.startswith(LIMBS)

    out = []
    for note, _ in found:
        others = set().union(*(h for path, h in hits.items()
                               if path != note.path and limb(path) == limb(note.path)))
        if hits[note.path] - others:
            out.append(note)
    return out


def saw(room: Path, payload: dict, failed: bool, why: str = "") -> str | None:
    """Record a marked hand's stamp, per program or host and per note the call was about,
    and the outcome of any scars shown for this call."""
    from .scar_log import record_outcome

    try:
        record_outcome(room, payload, failed, why)
    except OSError:
        pass  # A missed scar outcome still leaves the hand stamp.

    key = _hand_key(payload)
    if not key:
        return None
    try:
        done = act(payload)
        own = [n.path for n in _own(touched(load(room), done), done)]
    except Exception:  # noqa: BLE001 - a note that cannot be read still leaves the key's stamp
        own = []
    try:
        with _edit_hands(_hands_path(room)) as record:
            record.pop("/scar-displays", None)  # Discard history from the earlier writer.
            now = time.time()
            per_note = record.setdefault(NOTES, {})
            for entry in [record.setdefault(key, {}), *(per_note.setdefault(p, {}) for p in own)]:
                if failed:
                    entry.update(blocked=now, why=why[:200], by=room.name)
                else:
                    entry["worked"] = now
    except OSError:
        return None
    return key


def _when(seconds: float) -> str:
    return time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(seconds))


def _keys(note: Note) -> set[str]:
    # A program or host stands for itself and for the phrases it opens ("gh" for "gh pr checks").
    return {p for p in note.phrases} | {p.split()[0] for p in note.phrases if p.split()}


def shared_keys(notes: list[Note]) -> frozenset[str]:
    """Programs and hosts two or more notes name: a stamp on one is no note's own."""
    count: dict[str, int] = {}
    for note in notes:
        for k in _keys(note):
            count[k] = count.get(k, 0) + 1
    return frozenset(k for k, c in count.items() if c > 1)


def _seen(note: Note, record: dict, shared: frozenset[str] = frozenset()) -> list[tuple[str, dict]]:
    """What the loom saw for a note: its own stamp, else the keys it names that no other note does."""
    own = (record.get(NOTES) or {}).get(note.path)
    if isinstance(own, dict) and own:
        return [(note.path, own)]
    return [(k, record[k]) for k in sorted(_keys(note) - shared)
            if k != NOTES and isinstance(record.get(k), dict)]


def stamp(note: Note, record: dict, now: float | None = None, shared: frozenset[str] = frozenset()) -> str:
    """What the loom saw for a note (:func:`_seen`); unverified past 30 days."""
    now = time.time() if now is None else now
    seen = _seen(note, record, shared)
    worked = max((e.get("worked", 0) for _, e in seen), default=0)
    parts = []
    if worked:
        parts.append(f"last worked {_when(worked)}")
    blocked = max(seen, key=lambda pe: pe[1].get("blocked", 0), default=None)
    if blocked and blocked[1].get("blocked"):
        why = blocked[1].get("why") or ""
        parts.append(f"last blocked {_when(blocked[1]['blocked'])}" + (f" ({why})" if why else ""))
    if seen and now - worked > STALE:
        parts.insert(0, "unverified: no act behind it worked in 30 days")
    return "; ".join(parts)


def shown_at(room: Path, payload: dict, already: set[str]) -> tuple[str, list[str]]:
    """The notes this call touches, limiting scar repeats and volume: ``(context, paths shown)``.

    Every note shows its line only — path, head and what the loom saw; the body is one Read away."""
    all_notes = load(room)
    matches = [(note, phrase) for note, phrase in touched(all_notes, act(payload))
               if note.path not in already]
    specific, plain, others = [], [], []
    for note, phrase in matches:
        if not note.path.startswith(SCAR_PREFIX):
            others.append((note, phrase))
        elif _WORD.fullmatch(phrase):
            plain.append((note, phrase))
        else:
            specific.append((note, phrase))
    found = (specific + plain[:1] + others)[:AT_ONCE]
    if not found:
        return "", []
    record = hands(room)
    shared = shared_keys(all_notes)
    lines = []
    for note, phrase in found:
        where = note.path if note.path.startswith("brnrd:") else f"self/{note.path}"
        said = stamp(note, record, shared=shared)
        lines.append(f"note ({phrase}): {where}: {note.head}" + (f" [{said}]" if said else ""))
    return "\n".join(lines), [n.path for n, _ in found]


def scar_text(room: Path, path: str) -> list[str]:
    """A scar's rule, read from the self's tip now: the lines after its title, trigger and date."""
    from .home import home_of_room
    from .lifecycle import main_tip
    self_repo = home_of_room(Path(room)).root / "self"
    try:
        shown = _git(self_repo, "show", f"{main_tip(self_repo)}:{path}")
    except Exception:  # noqa: BLE001 - the head was shown; the text is a bonus
        return []
    if shown.returncode != 0:
        return []
    lines = shown.stdout.splitlines()
    start = 0
    for i, ln in enumerate(lines[:10]):
        if ln.startswith("#") or re.match(r"(?i)(trigger|date):", ln):
            start = i + 1
    body = [ln for ln in lines[start:] if ln.strip()][:SCAR_LINES]
    return body


def blocked_since(room: Path, since: float) -> list[tuple[str, str]]:
    """Programs or hosts this room's marked calls blocked at since ``since``: ``(key, why)``."""
    name = Path(room).name
    return sorted((k, e.get("why", "")) for k, e in hands(room).items()
                  if isinstance(e, dict) and e.get("by") == name and e.get("blocked", 0) >= since)


# --- hands: the limbs, by what the loom saw them do -------------------------

LIMBS = ("memory/limbs/", "brnrd:limbs/")
HANDS_TITLE = "## Hands (last worked)\n"


def _short(seconds: float) -> str:
    return time.strftime("%m-%d", time.gmtime(seconds))


def limbs_seen(room: Path, now: float | None = None, within: float = STALE) -> list[tuple[Note, float, float, str]]:
    """Each limb note that worked or blocked within ``within``: ``(note, worked, blocked, why)``,
    the most recent first. A limb is a note under ``memory/limbs/`` or a product hand note."""
    now = time.time() if now is None else now
    loaded = load(room)
    record, shared = hands(room), shared_keys(loaded)
    out = []
    for note in loaded:
        if not note.path.startswith(LIMBS):
            continue
        seen = [e for _, e in _seen(note, record, shared)]
        worked = max((e.get("worked", 0) for e in seen), default=0)
        last = max(seen, key=lambda e: e.get("blocked", 0), default={})
        blocked = last.get("blocked", 0)
        worked, blocked = (worked if now - worked <= within else 0), (blocked if now - blocked <= within else 0)
        if worked or blocked:
            out.append((note, worked, blocked, str(last.get("why") or "") if blocked else ""))
    return sorted(out, key=lambda r: -max(r[1], r[2]))


def _label(note: Note) -> str:
    head = re.sub(r"(?i)^limb:\s*", "", note.head).strip()
    if not re.search(r"[A-Za-z]", head):  # a frontmatter fence, not a title
        head = note.path.rsplit("/", 1)[-1].removesuffix(".md")
    return head if len(head) <= 48 else head[:47] + "…"


def hand_line(note: Note, worked: float, blocked: float, why: str) -> str:
    parts = [_short(worked)] if worked else []
    if blocked:
        short = " ".join(why.split())
        short = short if len(short) <= 40 else short[:39] + "…"
        parts.append(f"blocked {_short(blocked)}" + (f" ({short})" if short else ""))
    return f"- {_label(note)}: " + " · ".join(parts)


def hands_section(room: Path, budget: int, now: float | None = None) -> str:
    """``## Hands (last worked)``: what each limb did in the last 30 days, fitted to ``budget``
    bytes; ``""`` when nothing worked or blocked, or nothing fits. A never-read record costs
    the wake nothing."""
    try:
        rows = [hand_line(*r) for r in limbs_seen(room, now)]
    except Exception:  # noqa: BLE001 - the list is a bonus; the wake never pays for it
        return ""
    if not rows:
        return ""
    text, kept = HANDS_TITLE, 0
    for i, row in enumerate(rows):
        more = len(rows) - i - 1
        tail = f"[{more} more in memory/limbs/]\n" if more else ""
        if len((text + row + "\n" + tail).encode("utf-8")) > budget:
            break
        text += row + "\n"
        kept += 1
    if kept == 0:
        return ""
    if kept < len(rows):
        text += f"[{len(rows) - kept} more in memory/limbs/]\n"
    return text
