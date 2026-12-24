"""The next boot against the one this body received, before it rests.

At the stop where nothing else holds, the loom builds this thread's next wake as a
fresh wake would be built now (this self's recipe, no letters, a fresh loom part) and
compares it, part by part, with the wake the body received (``port/received.md``, in
the order it was built). Only
what changed is shown, before → now, with the total against the budget. The stop
holds once, and only when something got worse: a part went from whole to folded or
from folded to cut, a README section lost an entry its successor would have seen, the
total crossed the budget, or the recipe cannot build the next boot at all. Size drift
inside a part that stays whole passes silently. Facts only: no command, no advice.

The letters are left out (the next letter is not known at a stop), and so is the
tree, which the recipe cuts from the bottom by design. At a molt the same measure
runs with the carry as the loom part and prints every part, not only what changed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

#: The wake's parts by heading, in the order the recipe and the loom print them. The
#: thread's README (``README``) and notes (``notes``) stand for their path headings.
PARTS = ("core/identity.md", "memory/stance.md", "loom briefing", "Held", "Grants",
         "Hands (last worked)", "README", "notes", "Wishes", "Queues", "Topics close to this wake",
         "Tree", "People", "Topics", "Loom", "Letters")
#: What the next letter brings, and the fill cut from the bottom by design.
LEFT_OUT = ("Letters", "Tree")
STATES = ("whole", "folded", "cut")

_RECEIPT = re.compile(r"^\[([^\n]*)\]\s*$", re.MULTILINE)
_CUT = re.compile(r"\b(?:cut|Cut|Clipped|clipped|Minimal wake)\b")
_FOLD = re.compile(r"\b(?:fold|folded|Folded)\b")
_ENTRY = re.compile(r"^- (?:\*\*)?\d{4}-\d{2}-\d{2}", re.MULTILINE)


@dataclass
class Shape:
    """One wake, measured: each part's shown bytes and state, the README's sections."""
    parts: dict[str, tuple[int, str]] = field(default_factory=dict)
    # section -> (state, entries shown, entries on disk)
    readme: dict[str, tuple[str, int, int]] = field(default_factory=dict)
    total: int = 0
    refused: str = ""
    # README bytes on disk this wake does not show (cut_of), and the file's size.
    cut: int = 0
    disk: int = 0


def split(wake: str, thread: str, own: tuple[str, ...] = ()) -> dict[str, str]:
    """The wake's text by part. A part's heading starts it only after the parts before
    it in ``PARTS``, so a heading inside a part (a README's own ``## Plan``, a carry's
    ``## Topics``) stays in that part. ``own`` are the README's section titles on disk:
    while the README is open, one of them is the README's even when it names a part
    (``## People``). The loom's own parts are one block each and may be inserted into
    the README (``insert_wishes`` puts the Wishes after its Plan): a heading after one
    that names no part goes back to the part it interrupted. The letters start at a
    ``## Letters`` followed by a letter's own heading, or by nothing."""
    readme = f"threads/{thread}/README.md"
    notes = f"threads/{thread}/notes/"

    def rank(title: str) -> int:
        key = "README" if title == readme else "notes" if title.startswith(notes) else title
        return PARTS.index(key) if key in PARTS else -1

    lines = wake.splitlines(keepends=True)
    parts: dict[str, str] = {}
    name, host, reached = "", "", -1
    ahead = list(own)
    for i, line in enumerate(lines):
        if line.startswith("## "):
            title = line[3:].rstrip("\n")
            at = rank(title)
            if (readme in (name, host)) and title in ahead:
                del ahead[:ahead.index(title) + 1]
                name, host = readme, ""
            elif name in ADDED and host and at < 0:
                name, host = host, ""
            elif title not in parts and (at > reached or (at == reached and title.startswith(notes))) and (
                    title != "Letters" or i + 1 == len(lines) or lines[i + 1].startswith("### ")):
                if title in ADDED:
                    host = host or (name if name == readme or name.startswith(notes) else "")
                else:
                    host = ""
                name, reached = title, at
        parts[name] = parts.get(name, "") + line
    return parts


def state(text: str) -> str:
    """``cut`` if any receipt in ``text`` says a cut, ``folded`` if one says a fold, else ``whole``."""
    rank = 0
    for found in _RECEIPT.finditer(text):
        if _CUT.search(found.group(1)):
            return STATES[2]
        if _FOLD.search(found.group(1)):
            rank = 1
    return STATES[rank]


def sections(text: str) -> dict[str, str]:
    """``## `` sections of a README by title, each with its body."""
    out: dict[str, str] = {}
    name = None
    for line in text.splitlines(keepends=True):
        if line.startswith("## "):
            name = line[3:].rstrip("\n")
            out[name] = ""
        elif name is not None:
            out[name] += line
    return out


#: What the loom adds around the recipe's output, derived from the ledger at each wake.
#: A body's upkeep does not change them, so the next boot is measured with them as received.
ADDED = ("loom briefing", "Held", "Grants", "Hands (last worked)", "Wishes", "Queues",
         "Topics close to this wake")


def readme_rows(shown: str, disk: str) -> dict[str, tuple[str, int, int]]:
    """Each section on disk: its state in the wake, entries shown, entries on disk.

    A section the wake does not show at all was cut. The README's own heading line
    (``## threads/<id>/README.md``) is not one of its sections.
    """
    seen = sections(shown.partition("\n")[2])
    rows = {}
    for name, body in sections(disk).items():
        total = len(_ENTRY.findall(body))
        if name not in seen:
            rows[name] = ("cut", 0, total)
        else:
            rows[name] = (state(seen[name]), len(_ENTRY.findall(seen[name])), total)
    return rows


def shape(wake: str, thread: str, disk: str) -> Shape:
    parts = split(wake, thread, tuple(sections(disk)))
    out = Shape(total=len(wake.encode("utf-8")) - len(parts.get("Letters", "").encode("utf-8")))
    for name, text in parts.items():
        if not name or name in LEFT_OUT:
            continue
        out.parts[name] = (len(text.encode("utf-8")), state(text))
    readme = f"threads/{thread}/README.md"
    if readme in parts:
        out.readme = readme_rows(parts[readme], disk)
    if disk:
        out.disk = len(disk.encode("utf-8"))
        out.cut = cut_of(disk, parts.get(readme, ""))
    return out


def _cut(shape_: Shape) -> str:
    return f", {shape_.cut} of {shape_.disk} bytes on disk cut" if shape_.cut else ""


def recipe_limit(clone: Path, added: int) -> int:
    """The recipe's budget as ``run_wake`` gives it: the wake budget, plus the core's room
    when no budget is pinned, less ``added`` bytes of loom parts around the recipe.

    One derivation for the stop's table (:func:`render`), the unease line and the
    compaction (``idle.readme_cut``). ValueError when the pinned budget is not a number.
    """
    from .selfrepo import core_room, wake_budget
    return max(0, wake_budget() + core_room(clone) - added)


def cut_of(disk: str, shown: str) -> int:
    """README bytes on disk that a wake's README part (its heading line first) does not show.

    The wake's own fold and cut notes are not the file's bytes (``idle._bytes_removed``).
    An empty part shows nothing: the whole file is cut.
    """
    from .idle import _bytes_removed
    if not shown:
        return len(disk.encode("utf-8"))
    return _bytes_removed(disk, shown.partition("\n")[2])


@lru_cache(maxsize=4)
def _reviewed_recipe(source: bytes):
    """Keep arbitrary self recipes in the executable path."""
    from .selfrepo import seed_root

    # Active self recipe profiled against 5115ce1e, with handover squeezing.
    live = "f5e5c13b1877d26feb023c38dd4c75dcaeb6c97a9d13d3de5e6312a8c9a636b6"
    if (hashlib.sha256(source).hexdigest() != live
            and source != (seed_root() / "core/loom/wake").read_bytes()):
        return None
    recipe = {"__name__": "brnrd_fixed_wake"}
    exec(compile(source, "<reviewed wake recipe>", "exec"), recipe)
    return recipe


def _render_fixed(recipe, clone, thread, loom, repos, owed, limit):
    """Fit the parts that determine the cut, before tree enumeration and git log."""
    try:
        recipe["segment"](thread)
        extra = repos.read_text(encoding="utf-8") if repos is not None else ""
        title = f"threads/{thread}/README.md"
        fixed = recipe["fixed_parts"](clone, thread, loom + extra, owed)
        named = len(recipe["read_exact"](clone / title, title).encode("utf-8"))
        parts = recipe["fit_fixed"](fixed, limit, extra, readme_title=title, readme_named=named)
    except SystemExit as error:
        return "", f"exit {error.code}"
    head, tail = recipe["split"](parts)
    if len((head + tail).encode("utf-8")) > limit:
        return "", "exit 3: over budget"
    return head + tail, ""


def render(room: Path | None, thread: str, added: int, part: str | None = None, *,
           clone: Path | None = None, scratch: Path | None = None,
           fixed_only: bool = False) -> tuple[str, str]:
    """``(wake, "")``: the recipe's part of a fresh wake of ``thread`` now, core in front,
    or ``("", why)`` when the recipe refuses it.

    The recipe gets the budget ``run_wake`` would give it with ``added`` bytes of loom
    parts around it, ``part`` (a fresh loom part by default) and no letters. No ledger read and nothing
    written to the port: the recipe alone, so a stop pays seconds, not a ledger fold.
    The recipe is ``clone``'s, the room's clone by default: the self's own, never the
    packaged seed, so the stop's table and ``idle.readme_cut`` count one recipe. Without
    a room there are no repos. ``scratch`` is a directory for the part, the empty occasion
    and the core: a named temp in the loom process opens the process temp directory, and
    a boundary records that open (``idle.readme_cut``).
    """
    import os
    import subprocess

    from .selfrepo import _LEGACY_WAKE_RECEIPTS, _env_without_pin, default_loom_part, resolve_clone

    clone = Path(clone) if clone is not None else resolve_clone(Path(room))
    recipe = clone / "core" / "loom" / "wake"
    if not os.access(recipe, os.X_OK):
        return "", f"{recipe} is not executable"
    reviewed = _reviewed_recipe(recipe.read_bytes()) if fixed_only else None
    env = _env_without_pin()
    env.pop("LOOM_PREVIEW", None)
    env.pop("LOOM_SIZES", None)
    env["LOOM_BUDGET_BYTES"] = str(recipe_limit(clone, added))
    repos = Path(room) / "port" / "repos" if room is not None else None
    if repos is not None and repos.is_file():
        env["LOOM_REPOS"] = str(repos)
    else:
        env.pop("LOOM_REPOS", None)
    with contextlib.ExitStack() as stack:
        if scratch is None:
            tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="loom-next-")))
        else:
            tmp = Path(scratch)
            tmp.mkdir(parents=True, exist_ok=True)
            (tmp / "core.md").unlink(missing_ok=True)
        path, owed, core = tmp / "part.md", tmp / "owed.json", tmp / "core.md"
        loom = default_loom_part(clone, thread) if part is None else part
        if reviewed is None:
            path.write_text(loom, encoding="utf-8")
        owed.write_text("[]", encoding="utf-8")
        env["LOOM_PART"], env["LOOM_CORE"] = str(path), str(core)
        if reviewed is not None:
            output, refused = _render_fixed(reviewed, clone, thread, loom,
                                            repos if "LOOM_REPOS" in env else None, owed,
                                            int(env["LOOM_BUDGET_BYTES"]))
            if refused:
                return "", refused
            kept = ""
        else:
            proc = subprocess.run([str(recipe), thread, str(owed)], cwd=clone, env=env,
                                  capture_output=True, timeout=60)
            if proc.returncode != 0:
                lines = proc.stderr.decode("utf-8", "replace").strip().splitlines()
                return "", f"exit {proc.returncode}: {lines[0][:300]}" if lines else f"exit {proc.returncode}"
            kept = core.read_text(encoding="utf-8") if core.is_file() else ""
            output = proc.stdout.decode("utf-8")
    for pattern, wording in _LEGACY_WAKE_RECEIPTS:
        output = pattern.sub(wording, output)
    return kept + output, ""


def compare(before: Shape, now: Shape, budget: int) -> tuple[list[str], bool]:
    """The rows that changed, before → now, and whether anything got worse."""
    rank = STATES.index
    rows: list[str] = []
    worse = False
    if now.refused and not before.refused:
        rows.append(f"- the recipe cannot build it ({now.refused}); the next body boots on the minimal wake")
        return rows, True
    readme = next((name for name in now.parts if name.endswith("/README.md")), "")
    for name in dict.fromkeys([*before.parts, *now.parts]):
        b_size, b_state = before.parts.get(name, (0, "whole"))
        n_size, n_state = now.parts.get(name, (0, "whole"))
        sub = []
        if name == readme:
            for title in dict.fromkeys([*before.readme, *now.readme]):
                bs, bn, _ = before.readme.get(title, ("whole", 0, 0))
                ns, nn, total = now.readme.get(title, ("whole", 0, 0))
                if (bs, bn) == (ns, nn):
                    continue
                entries = f", {bn} → {nn} of {total} entries" if total or bn else ""
                sub.append(f"  ## {title}: {bs} → {ns}{entries}")
                # An entry the successor no longer sees while the file still has it.
                worse |= rank(ns) > rank(bs) or (nn < bn and nn < total)
        if (b_size, b_state) == (n_size, n_state) and not sub:
            continue
        worse |= rank(n_state) > rank(b_state)
        rows.append(f"- {name}: {b_size} {b_state} → {n_size} {n_state}" + (_cut(now) if name == readme else ""))
        rows.extend(sub)
    if crossed(before, now, budget):
        worse = True
    return rows, worse


def crossed(before: Shape, now: Shape, budget: int) -> bool:
    return before.total <= budget < now.total


def held(before: Shape | None, kept: list[str], reserved_: int | None = None) -> list[str]:
    """The line that says which parts were carried over at their received sizes, not
    measured, so a body does not read them as fresh. Without a received wake, the loom's
    parts are the ``port/sizes.json`` figure :func:`_measure` reserved, or nothing."""
    if before is None:
        if reserved_:
            return [f"- no received wake: the loom's own parts counted at {reserved_} bytes, from port/sizes.json"]
        return ["- no received wake: the loom's own parts are not counted"]
    return ["- held at their received sizes, not measured: " + ", ".join(kept)] if kept else []


def received(room: Path) -> Path:
    """The whole wake this body received, as the loom wrote it at the start (loom.write_wake)."""
    from .port import RECEIVED
    return Path(room) / "port" / RECEIVED


def reserved(room: Path | None) -> int | None:
    """The bytes of loom parts ``run_wake`` took off the recipe's budget at this room's last wake.

    ``port/sizes.json`` names them (briefing, generated, held, the cost line included).
    None without one. The stop's table, the unease line and the compaction read this one
    figure (``idle.readme_cut``), so they agree on the room the README has.
    """
    if room is None:
        return None
    try:
        parts = json.loads((Path(room) / "port" / "sizes.json").read_text(encoding="utf-8"))["parts"]
        if "briefing" in parts:
            return sum(int(parts.get(name, 0)) for name in ("briefing", "generated", "held"))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def added(room: Path, before: Shape | None) -> int:
    """The bytes of loom parts the recipe's budget was cut by at this body's wake
    (:func:`reserved`); a port without ``sizes.json`` counts them as received."""
    found = reserved(room)
    if found is not None:
        return found
    return sum(before.parts[name][0] for name in ADDED if name in before.parts) if before else 0


def _measure(room: Path, thread: str, part: str | None = None):
    """``(before, now, budget, held names, tree)``: the received wake and the next boot,
    measured alike, and the next boot's tree as shown.

    ``before`` is None without a received wake. The loom's parts are then what
    ``port/sizes.json`` names (:func:`reserved`), as ``idle.readme_cut`` counts them, or nothing.
    """
    from .selfrepo import core_room, resolve_clone, wake_budget

    room = Path(room)
    clone = resolve_clone(room)
    path = clone / "threads" / thread / "README.md"
    disk = path.read_text(encoding="utf-8") if path.is_file() else ""
    whole = received(room)
    text = whole.read_text(encoding="utf-8") if whole.is_file() else ""
    before = shape(text, thread, disk) if text else None
    size = added(room, before)
    if before is not None and _minimal(room):
        before.refused = "minimal wake"
    wake, refused = render(room, thread, size, part)
    now = Shape(refused=refused) if refused else shape(wake, thread, disk)
    kept = [name for name in ADDED if before is not None and name in before.parts]
    if not refused:
        now.parts.update({name: before.parts[name] for name in kept})
        now.total += size
    return before, now, wake_budget() + core_room(clone), kept, split(wake, thread, tuple(sections(disk))).get("Tree", "")


def _minimal(room: Path) -> bool:
    """Whether this body booted on the loom's minimal wake (``sizes.json`` names it)."""
    try:
        return "minimal" in json.loads((Path(room) / "port" / "sizes.json").read_text(encoding="utf-8"))["parts"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


def miss(room: Path, thread: str, body: str, said: str | None) -> tuple[str, str]:
    """``(text, key)`` for the stop: the table when something got worse and this body
    has not seen this boot yet, else ``("", key)``. ``key`` is per body and per the
    next boot's states (each part's, each README section's with its entries shown, a
    refusal, a crossing of the budget), never its sizes: a line that changes no state
    does not show the same table again, and a trim shows its own effect."""
    if not thread or not received(room).is_file():
        return "", ""
    before, now, budget, kept, _tree = _measure(room, thread)
    rows, worse = compare(before, now, budget)
    states = [{name: state_ for name, (_size, state_) in now.parts.items()},
              {title: [state_, seen] for title, (state_, seen, _total) in now.readme.items()},
              now.refused, crossed(before, now, budget)]
    digest = hashlib.sha1(json.dumps(states, sort_keys=True).encode()).hexdigest()
    key = f"{body}:{digest[:16]}"
    if not worse or key == said:
        return "", key
    head = f"next boot of {thread} if you rest now, against the one this body received (bytes shown, before → now):"
    tail = [] if now.refused else [f"- total without letters {before.total} → {now.total} bytes, budget {budget}",
                                   *held(before, kept)]
    return "\n".join([head, *rows, *tail]), key


def full(room: Path, thread: str, part: str) -> str:
    """The molt's table: every part of the next boot with ``part`` as its loom part.

    A molt is rare and its carry is new, so every part is shown, not only a change.
    """
    before, now, budget, kept, tree = _measure(room, thread, part)
    if now.refused:
        return f"Wake preview: the recipe cannot build the next boot ({now.refused}); it boots on the minimal wake.\n"
    readme = f"threads/{thread}/README.md"
    lines = [f"Wake preview: the next boot of {thread} with this carry (bytes shown, state):"]
    for name, (size, state_) in now.parts.items():
        lines.append(f"- {name}: {size} {state_}" + (_cut(now) if name == readme else ""))
        if name == readme:
            for title, (section, seen, total) in now.readme.items():
                lines.append(f"  ## {title}: {section}" + (f", {seen} of {total} entries" if total else ""))
    if tree:
        lines.append(f"- Tree: {len(tree.encode('utf-8'))} {state(tree)} (fills what the rest leaves)")
    lines += [f"- total without letters {now.total} bytes, budget {budget}", *held(before, kept, reserved(room))]
    return "\n".join(lines) + "\n"
