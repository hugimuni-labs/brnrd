"""Notes that open themselves: any note with a ``trigger:`` line is shown at the call that touches it.

One mechanism for all memory (threads/judged-acts, letter 11339): a scar, a
library page, a person's page and a service note are all notes. A note is a
markdown file on the self's main under ``memory/``, ``people/`` or
``library/``, or a product note in brnrd's ``limbs/``, with a ``trigger:``
line in its first ten lines: comma-separated phrases (a command, a host, a
path, a name). When a phrase names the call's act, the pre-tool hook shows the
note: its path, its first line, and what the loom saw happen. In a shell call the
act is read from the command positions (shellact.py): a phrase starts at a program
or its subcommand (``merge`` at ``gh pr merge``) and may go on into that command's
flags and operands (``send --to channel:``). A word in an argument, a pattern, a
mark, an env prefix or a message names nothing, and a plain read (``grep``,
``gh pr view``) is named only by a phrase that spells it out. Once per body per
note: a body remembering to open its scars is the reflex that fails, a scar
shown at every call is noise.

Two kinds of line, kept apart. The body writes what it thinks, in the note.
The loom writes what happened, in ``hands.json`` beside the journal: for each
program or host a marked call reached (mark.py), when it last worked and
when it last blocked, with the line in which it said so itself (:func:`refusal`).
A note with no success behind it for 30 days is shown as unverified. When
something blocked, a stop that already holds for another reason adds one line
asking for its note; the line never holds a stop alone (a hook shows a fact or
refuses, never demands). No upkeep pass: everything here runs at a call or a stop.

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
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import shellact
from .shellact import Command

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
    """What a call does, as the matcher reads it. A shell call is its ``commands``
    (shellact.py); any other is its ``text`` (a file's path, a page's url, a letter's prose)
    and the ``verbs`` in it."""
    verbs: frozenset[str] = frozenset()
    text: str = ""
    paths: tuple[str, ...] = ()
    commands: tuple[Command, ...] = ()


_PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
# An ordinary word collides with prose, so outside a letter it names an act only as its verb.
_WORD = re.compile(r"[a-z][a-z-]*")


def shell_act(command: str) -> Act:
    return Act(commands=shellact.read(command))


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


def _phrase(phrase: str, case: bool = False) -> re.Pattern:
    # A phrase ending in ":" or "/" is a prefix: "telegram:" names "telegram:155783668".
    tail = "" if phrase[-1:] in (":", "/") else r"(?![\w-])"
    return re.compile(rf"(?<![\w-]){re.escape(phrase)}{tail}", 0 if case else re.I)


def _hit(phrase: str, done: Act, any_read: bool = False) -> bool:
    """In a shell call a phrase names the act from its command position (:func:`shellact.names`);
    an address (``telegram:``) names a send to a person that goes there. Elsewhere an ordinary
    word must be a verb, and any other phrase may stand anywhere in the text."""
    if done.commands:
        address = phrase.removeprefix("--to ")
        return any(shellact.names(phrase, c, any_read) for c in done.commands) or (
            bool(re.search(r"[:@]", address)) and " " not in address
            and any(_phrase(address).search(to) for to in map(shellact.person, done.commands) if to))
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
    if not done.text and not done.verbs and not done.commands:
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

# A file, a folder, a host or an address: what a phrase can name in a file tool, a page or a send.
_PLACE = re.compile(r"[\w.~$-]*/\S*|[\w-]+(?:\.[\w-]+)+|\w*_\w+|[\w.+-]*[:@][\w.:@+-]*")


def unreached(note: Note) -> bool:
    """Whether no call could open this note: every phrase is a sentence about a situation,
    or a bare read (``grep``), which names nothing."""
    from .__main__ import VERBS
    return not any(_PLACE.fullmatch(p.removeprefix("--to ")) or shellact.callable_phrase(p, VERBS)
                   for p in note.phrases)


def unreached_in(clone: Path, paths: Iterable[str]) -> list[str]:
    """One line for each of these files at ``HEAD`` that is a note no call could open."""
    wanted = set(paths)
    return [f"{note.path} landed, but no call opens it: no phrase in its trigger line is a command, a path, "
            "a host or an address. Put the command it warns about first, as in `trigger: git push --force`."
            for note in (_from_self(clone, "HEAD") if wanted else ()) if note.path in wanted and unreached(note)]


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


def _reached(notes: list[Note], done: Act) -> dict[str, set[str]]:
    """The phrases of each note that name what a call reached: its act, a read as well as a
    change, and the host of an address it was given. ``{path: phrases}``, no empty ones."""
    from .mark import host
    hosts = [h for c in done.commands for w in c.words if "://" in w and (h := host(w))]

    def reached(phrase: str) -> bool:
        return _hit(phrase, done, any_read=True) or any(
            phrase in h.split(".") if _WORD.fullmatch(phrase) else _phrase(phrase).search(h) for h in hosts)

    found = {n.path: {p.lower() for p in n.phrases if reached(p)} for n in notes}
    return {path: hits for path, hits in found.items() if hits}


def _own(notes: list[Note], done: Act) -> list[str]:
    """The notes a call is about: a note alone of its kind (limb or not), else each with a
    phrase no other touched note of its kind shares. An ``osascript`` call that names
    ``brnrd.dev`` is the Safari limb's, not the Amazon limb's that also lists ``osascript``;
    a call that names only what both share is neither's. A scar that shares a limb's phrase
    takes nothing from the limb."""
    hits = _reached(notes, done)

    def limb(path: str) -> bool:
        return path.startswith(LIMBS)

    out = []
    for path in hits:
        others = set().union(*(h for other, h in hits.items() if other != path and limb(other) == limb(path)))
        if hits[path] - others:
            out.append(path)
    return out


# --- why a hand blocked: its own error line, or nothing ---------------------

_ERROR = re.compile(
    r"\b(?:error|fatal|denied|refus(?:ed|es|al)|not permitted|unable|cannot|can.t|could ?n.t|could not|failed|failure"
    r"|timed? ?out|unauthori[sz]ed|forbidden|bad credentials|HTTP(?:/[\d.]+)? [45]\d\d|not found|no such|not accessible"
    r"|invalid|rejected|expired|unavailable|(?-i:E[A-Z]{5,}))\b", re.I)
# Lines no program writes to say it failed: an example, a usage text, the engine's own words, a table
# row, a commit, a printed list.
_NOT_AN_ERROR = re.compile(
    r"e\.g\.|usage:|<|exit code \d+$|command failed with no output|override:|[0-9a-f]{7,40}\s|[\[{(](?!eval\)|Errno )", re.I)
_SHELL_SAYS = re.compile(r"(?:\(eval\)|zsh|bash|sh|dash)(?::|\s)")
_NAMED = re.compile(r"([\w.+-]+): ")
_EXCEPTION = re.compile(r"[\w.]*(?:Error|Exception)\b")
# Programs that name themselves at the start of an error line, beside the reads.
_TOOLS = shellact.READS | {"cp", "mv", "rm", "mkdir", "touch", "chmod", "ln", "tar", "curl", "rsync", "ssh", "kill"}
_RUNS_PYTHON = re.compile(r"python[\d.]*|pytest|uv|node|brnrd|.*\.(?:py|mjs|js)")
# How a program opens an error line without naming itself.
_SIGNED = {"git": re.compile(r"(?:fatal|error|remote): |! \["),
           "gh": re.compile(r"GraphQL: |HTTP \d|error connecting|failed to |[X✗] Pull request \S+ is not mergeable: "), "brnrd": re.compile(r".*\. Fix: ")}


def refusal(key: str, done: Act, text: str) -> str:
    """The line in a failed call's output where the hand ``key`` says why it failed; ``""`` when
    it says nothing, or when the line may be another program's.

    A shell call fails with the status of its last command and prints what all of them said, so
    beside another command only a line the hand signs (:data:`_SIGNED`, or its name) is its own."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    lines = [ln for ln in lines if not _NOT_AN_ERROR.match(ln) and "\t" not in ln]
    if not done.commands:  # a page: one hand, one answer
        return lines[-1][:200] if lines else ""
    others = {name for c in done.commands if c.origin != key for name in (c.origin, c.chain[0])}
    alone = all(c.origin == key or c.piped or c.chain == ("cd",) for c in done.commands)
    signed = _SIGNED.get(key)
    for line in reversed(lines):
        if _SHELL_SAYS.match(line):
            if line.endswith(f"command not found: {key}") or f" {key}: command not found" in line:
                return line[:200]
            continue
        if line.startswith(f"{key}: ") or signed and signed.match(line):
            return line[:200]
        named = _NAMED.match(line)
        if not alone or named and (named[1] in _TOOLS or named[1] in others):
            continue
        raised = _EXCEPTION.match(line)
        if raised and not _RUNS_PYTHON.fullmatch(key):
            continue
        if raised or _ERROR.search(line):
            return line[:200]
    return ""


def _of_hand(key: str, done: Act, failed: bool) -> Act:
    """The part of a call its hand's stamp speaks for: never a command it only started, and for a
    failure only the hand's own command, when it ran one and not several that may each have failed."""
    if not done.commands:
        return done
    ran = tuple(c for c in done.commands if not c.launched)
    if failed:
        ran = tuple(c for c in ran if c.origin == key)
        if len({c.chain for c in ran if c.chain[0] == ran[0].chain[0]}) > 1:
            ran = ()
    return Act(commands=ran)


def saw(room: Path, payload: dict, failed: bool, error: str = "") -> str | None:
    """Record a marked hand's stamp, per program or host and per note the call was about,
    and the outcome of any scars shown for this call. ``error`` is what the failed call printed;
    a failure in which the hand itself says nothing (:func:`refusal`) is no block of that hand."""
    from .scar_log import record_outcome

    try:
        record_outcome(room, payload, failed, error.strip().splitlines()[-1] if error.strip() else "")
    except OSError:
        pass  # A missed scar outcome still leaves the hand stamp.

    key = _hand_key(payload)
    if not key:
        return None
    done = act(payload)
    why = refusal(key, done, error) if failed else ""
    if failed and not why:
        return None
    try:
        about = _of_hand(key, done, failed)
        own = _own(load(room), about) if about.commands or about.text else []
    except Exception:  # noqa: BLE001 - a note that cannot be read still leaves the key's stamp
        own = []
    try:
        with _edit_hands(_hands_path(room)) as record:
            record.pop("/scar-displays", None)  # Discard history from the earlier writer.
            now = time.time()
            per_note = record.setdefault(NOTES, {})
            for entry in [record.setdefault(key, {}), *(per_note.setdefault(p, {}) for p in own)]:
                if failed:
                    entry.pop("why", None)  # An earlier writer's sample: any last line, whoever wrote it.
                    entry.update(blocked=now, error=why, by=room.name)
                else:
                    entry["worked"] = now
    except OSError:
        return None
    return key


def _blocked(entry: dict) -> float:
    """When a hand last blocked, by its own error line. A stamp without one is an earlier
    writer's: it was made at any failed call, whichever program failed in it."""
    return entry.get("blocked", 0) if entry.get("error") else 0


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
    last = max((e for _, e in seen), key=_blocked, default={})
    if _blocked(last):
        parts.append(f"last blocked {_when(_blocked(last))} ({last['error']})")
    if seen and now - worked > STALE:
        parts.insert(0, "unverified: no act behind it worked in 30 days")
    return "; ".join(parts)


def _html_delivery(payload: dict, done: Act) -> bool:
    """Catch the creation of a page before the resident chooses how to send it."""
    def html(path: str) -> bool:
        return path.lower().endswith((".html", ".htm"))

    if payload.get("tool_name") in ("Write", "Edit", "MultiEdit") and any(map(html, done.paths)):
        return True
    for cmd in done.commands:
        if cmd.chain == ("brnrd", "runtime", "send") and "--page" not in cmd.words:
            if any(html(word) and (word.startswith("--attach=") or (i and cmd.words[i - 1] == "--attach"))
                   for i, word in enumerate(cmd.words)):
                return True
        if cmd.chain[0] in ("cp", "mv", "tee") and cmd.words and html(cmd.words[-1]):
            return True
        for i, word in enumerate(cmd.words):
            if word.startswith(">") and html(word):
                return True
            if word in (">", ">>") and i + 1 < len(cmd.words) and html(cmd.words[i + 1]):
                return True
    return False


def shown_at(room: Path, payload: dict, already: set[str]) -> tuple[str, list[str]]:
    """The notes this call touches, limiting scar repeats and volume: ``(context, paths shown)``.

    Every note shows its line only — path, head and what the loom saw; the body is one Read away."""
    all_notes = load(room)
    done = act(payload)
    matches = [(note, phrase) for note, phrase in touched(all_notes, done)
               if note.path not in already]
    pages, specific, plain, others = [], [], [], []
    for note, phrase in matches:
        if note.path.startswith("people/"):
            pages.append((note, phrase))  # who the call goes to is read before how to send
        elif not note.path.startswith(SCAR_PREFIX):
            others.append((note, phrase))
        elif _WORD.fullmatch(phrase):
            plain.append((note, phrase))
        else:
            specific.append((note, phrase))
    found = (pages + specific + plain[:1] + others)[:AT_ONCE]
    cue = "brnrd:html-delivery"
    advise = cue not in already and _html_delivery(payload, done)
    if not found and not advise:
        return "", []
    record = hands(room)
    shared = shared_keys(all_notes)
    lines = []
    for note, phrase in found:
        where = note.path if note.path.startswith("brnrd:") else f"self/{note.path}"
        said = stamp(note, record, shared=shared)
        lines.append(f"note ({phrase}): {where}: {note.head}" + (f" [{said}]" if said else ""))
    paths = [n.path for n, _ in found]
    if advise:
        lines.append("HTML on a phone: attachments only show a static preview. For interactive HTML, "
                     "if link sharing is authorized, use brnrd runtime page file.html, test the live URL "
                     "at phone width and send the link. Anyone with the link can open it. "
                     "Keep private or explicitly requested files as attachments.")
        paths.append(cue)
    return "\n".join(lines), paths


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
    return sorted((k, e["error"]) for k, e in hands(room).items()
                  if isinstance(e, dict) and e.get("by") == name and _blocked(e) and _blocked(e) >= since)


# --- hands: the limbs, by what the loom saw them do -------------------------

LIMBS = ("memory/limbs/", "brnrd:limbs/")
HANDS_TITLE = "## Hands (blocked in the last day)\n"
DAY = 86400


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
        last = max(seen, key=_blocked, default={})
        blocked = _blocked(last)
        worked, blocked = (worked if now - worked <= within else 0), (blocked if now - blocked <= within else 0)
        if worked or blocked:
            out.append((note, worked, blocked, str(last["error"]) if blocked else ""))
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
        short = short if len(short) <= 100 else short[:99] + "…"
        parts.append(f"blocked {_short(blocked)}" + (f" ({short})" if short else ""))
    return f"- {_label(note)}: " + " · ".join(parts)


def hands_section(room: Path, budget: int, now: float | None = None) -> str:
    """The limbs that blocked in the last day and have not worked since, each with its own error
    line, fitted to ``budget`` bytes; ``""`` when there is none. A hand that works needs no line:
    nothing follows from it, and its note opens at the call."""
    try:
        rows = [hand_line(*r) for r in limbs_seen(room, now, within=DAY) if r[2] > r[1]]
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
