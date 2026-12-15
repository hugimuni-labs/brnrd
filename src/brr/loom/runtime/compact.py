"""Compaction: a section's oldest dated entries move whole to an archive, one line takes their place.

The compacted log (``threads/inbox/compacted-log.md`` on the self): records are
only added; a compaction is one more record, standing for everything before it,
saying how many records it holds and where they are whole; the view is the last
compaction, then the records after it; a new compaction covers the old one, so
one such line is in view and its count only grows. One verb over any list the
loom appends to. The notes (a thread README's dated section) are the first.

The core takes a file and a section, never a thread: :func:`blocks` reads a
section, :func:`plan` picks what moves, :func:`apply` writes both files. A block
is a top-level paragraph or ``- `` item with its indented lines. An entry is a
block that starts with a date (``- 2026-…``, ``2026-…``, ``- **2026-…``) and is
dated by it. Undated blocks and the section's head never move (an entry written as
several paragraphs moves its first and leaves the later ones behind); entries with the
same date keep their order. The oldest entries go first, never the newest. The
line takes the place of the moved entry nearest the old end (the top of a
section written oldest first, the bottom of one written newest first). The
archive keeps the section's order: newest-first archives take the block after
their head, oldest-first ones at their end.

The room is not decided here. The caller passes the bytes to free (the README
cut at wake, :func:`brr.loom.runtime.idle.readme_cut`, plus :data:`SLACK`)
or a count to keep. Nothing is committed; the body lands both files.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: Bytes freed past the cut, so the next note or two does not bring the line back.
SLACK = 2048

_DATE = re.compile(r"^(?:- )?(?:\*\*)?(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?")
_LINE = re.compile(r"^(?P<lead>- )?Compacted: oldest (?P<n>\d+) entr(?:y|ies), (?P<kb>\d+) KB, "
                   r"whole in \[[^\]]*\]\((?P<file>[^)\s]+)\)\.")


@dataclass
class Block:
    lines: list[str]
    date: str = ""        # sortable stamp of an entry; "" for an undated block
    line: bool = False    # a compaction line

    @property
    def text(self) -> str:
        return "".join(self.lines)

    @property
    def size(self) -> int:
        return len(self.text.encode("utf-8"))


@dataclass
class Section:
    title: str
    before: list[str]     # the file up to and including the ``## `` heading
    head: list[str]       # lines before the first block that is an entry or a line
    blocks: list[Block]
    after: list[str]      # the next ``## `` heading and the rest of the file

    @property
    def entries(self) -> list[Block]:
        return [b for b in self.blocks if b.date]

    @property
    def newest_first(self) -> bool:
        dated = self.entries
        return len(dated) > 1 and dated[0].date > dated[-1].date

    @property
    def listed(self) -> bool:
        dated = self.entries
        return bool(dated) and dated[0].lines[0].startswith("- ")

    def compaction(self) -> tuple[int, Block | None]:
        for i, block in enumerate(self.blocks):
            if block.line:
                return i, block
        return -1, None


def _stamp(match: re.Match) -> str:
    day, hour, minute, second = match.groups()
    return f"{day}T{hour or '00'}:{minute or '00'}:{second or '00'}"


def _start(line: str) -> bool:
    """A line that can open a block: not indented, not blank."""
    return bool(line.strip()) and not line[0].isspace()


def sections(text: str) -> list[str]:
    return [line[3:].rstrip("\n") for line in text.splitlines() if line.startswith("## ")]


def read(text: str, title: str) -> Section:
    """The ``## title`` section of ``text`` as blocks. ValueError when it is not there."""
    lines = text.splitlines(keepends=True)
    try:
        at = next(i for i, line in enumerate(lines) if line.rstrip("\n") == f"## {title}")
    except StopIteration:
        raise ValueError(f"no section ## {title}") from None
    end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = lines[at + 1:end]
    blocks: list[Block] = []
    for line in body:
        # A block opens at an unindented line that is an item, a date, a compaction
        # line, or the first line after a blank one; every other line continues it.
        opens = _start(line) and (not blocks or line.startswith("- ") or bool(_DATE.match(line))
                                  or bool(_LINE.match(line)) or not blocks[-1].lines[-1].strip())
        if opens or not blocks:
            block = Block([line])
            match = _DATE.match(line)
            if _LINE.match(line):
                block.line = True
            elif match and _start(line):
                block.date = _stamp(match)
            blocks.append(block)
        else:
            blocks[-1].lines.append(line)
    first = next((i for i, b in enumerate(blocks) if b.date or b.line), len(blocks))
    head = [line for b in blocks[:first] for line in b.lines]
    return Section(title, lines[:at + 1], head, blocks[first:], lines[end:])


@dataclass
class Plan:
    section: Section
    moved: list[int] = field(default_factory=list)   # block indexes, in section order
    why: str = ""

    @property
    def freed(self) -> int:
        return sum(self.section.blocks[i].size for i in self.moved)


def plan(section: Section, *, free: int | None = None, keep: int | None = None) -> Plan:
    """The oldest entries to move: enough to free ``free`` bytes, or all but the newest ``keep``.

    Never the newest entry. ``why`` says why nothing moves when nothing does.
    """
    dated = [i for i, b in enumerate(section.blocks) if b.date]
    if len(dated) < 2:
        return Plan(section, why=f"## {section.title} has {len(dated)} dated entr{'y' if len(dated) == 1 else 'ies'}; "
                                 "the newest never moves")
    # Oldest first by date; ties keep their order from the old end.
    old_end = dated if not section.newest_first else list(reversed(dated))
    order = sorted(old_end, key=lambda i: section.blocks[i].date)
    movable = order[:-1]
    if keep is not None:
        take = movable[:max(0, len(dated) - max(1, keep))]
    else:
        take, got = [], 0
        for i in movable:
            if got >= (free or 0):
                break
            take.append(i)
            got += section.blocks[i].size
    out = Plan(section, sorted(take))
    if not take:
        out.why = "nothing to free" if keep is None else f"## {section.title} already keeps {len(dated)} entries"
    elif keep is None and out.freed < (free or 0):
        out.why = (f"all but the newest entry free {out.freed} of the {free} bytes asked; "
                   "the rest of the README is over without them")
    return out


def _archive_name(folder: Path, title: str) -> tuple[str, str]:
    """``(name, previous)``: the first free ``<slug>-archive[-N].md`` and the last taken one."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "notes"
    previous = ""
    n = 1
    while True:
        name = f"{slug}-archive.md" if n == 1 else f"{slug}-archive-{n}.md"
        if not (folder / name).exists():
            return name, previous
        previous, n = name, n + 1


def _kb(size: int) -> int:
    return max(1, round(size / 1024))


def _para(lines: list[str]) -> list[str]:
    """A paragraph block ends in a blank line, so the next block stays a block."""
    return lines if not lines or lines[-1].strip() == "" else [*lines, "\n"]


@dataclass
class Result:
    readme: str = ""
    archive: str = ""
    archive_name: str = ""
    line: str = ""
    moved: int = 0
    total: int = 0
    freed: int = 0


def apply(text: str, title: str, path: Path, chosen: Plan, say: str = "") -> Result:
    """The new text of the file at ``path`` and its archive's, ``chosen.moved`` out and one line in their place.

    The archive sits beside the file and is read from there. Writes nothing.
    """
    folder = Path(path).parent
    section = chosen.section
    at, old = section.compaction()
    count, kb, name, previous = 0, 0, "", ""
    if old is not None:
        match = _LINE.match(old.lines[0])
        count, kb, name = int(match["n"]), int(match["kb"]), match["file"]
        if "/" in name or name.startswith("."):
            raise ValueError(f"the compaction line names {name}; the archive must sit beside the file")
    if not name:
        name, previous = _archive_name(folder, section.title)
    out_idx = sorted([*chosen.moved, *([at] if old is not None else [])])
    paragraph = not section.listed
    # The old line leaves the README but never enters the archive: the new line covers it.
    moving = [section.blocks[i] for i in sorted(chosen.moved)]
    block_lines: list[str] = []
    for b in moving:
        block_lines += _para(b.lines) if paragraph else b.lines
    moved_bytes = sum(section.blocks[i].size for i in chosen.moved)
    count += len(chosen.moved)
    kb = _kb(kb * 1024 + moved_bytes)
    total = count + len(section.entries) - len(chosen.moved)
    lead = "- " if section.listed else ""
    line = (f"{lead}Compacted: oldest {count} entr{'y' if count == 1 else 'ies'}, {kb} KB, "
            f"whole in [{name}]({name})." + (f" {say.strip()}" if say.strip() else "") + "\n")
    line_block = Block(_para([line]) if paragraph else [line], line=True)
    kept = [b for i, b in enumerate(section.blocks) if i not in out_idx]
    # The line takes the place of the moved block nearest the old end.
    if section.newest_first:
        place = max(out_idx) - (len(out_idx) - 1)
    else:
        place = min(out_idx)
    kept.insert(place, line_block)
    body = [*section.head, *[ln for b in kept for ln in b.lines]]
    if section.after and body and body[-1].strip():
        body.append("\n")
    readme = "".join([*section.before, *body, *section.after])

    kept_at = folder / name
    archive = kept_at.read_text(encoding="utf-8") if kept_at.is_file() else ""
    if not archive:
        order = "newest first" if section.newest_first else "oldest first"
        older = f" Older entries are in [{previous}]({previous})." if previous else ""
        source = Path(path).name
        archive = (f"# {section.title}: entries moved out of {source}\n\n"
                   f"The `## {section.title}` entries of [{source}]({source}), moved whole by `brnrd runtime compact`, {order}. "
                   f"Nothing is reworded. Not loaded at wake.{older}\n\n")
    if not archive.endswith("\n"):
        archive += "\n"
    lines = archive.splitlines(keepends=True)
    if section.newest_first:
        first = next((i for i, ln in enumerate(lines) if _DATE.match(ln) or _LINE.match(ln)), len(lines))
        if first == len(lines) and lines and lines[-1].strip():
            lines.append("\n")
        lines[first:first] = block_lines
    else:
        if paragraph and lines and lines[-1].strip():
            lines.append("\n")
        lines += block_lines
    return Result(readme, "".join(lines), name, line.strip(), len(chosen.moved), total, moved_bytes)


def biggest(text: str) -> str:
    """The section with the most bytes in dated entries: where a compaction frees most."""
    best, size = "", 0
    for title in dict.fromkeys(sections(text)):
        got = sum(b.size for b in read(text, title).entries)
        if got > size:
            best, size = title, got
    return best


def hint(text: str, cut: int, thread: str) -> str:
    """What a compaction of ``text`` would free against ``cut``, for the unease line; "" if nothing."""
    try:
        title = biggest(text)
        if not title:
            return ""
        section = read(text, title)
        chosen = plan(section, free=cut + SLACK)
    except ValueError:
        return ""
    if not chosen.moved:
        return ""
    return (f"compacting ## {title}, oldest {len(chosen.moved)} of {len(section.entries)} entries, "
            f"frees {chosen.freed} bytes: brnrd runtime compact {thread}")


def main(argv: list[str]) -> int:
    """``compact <thread> [--section T] [--keep N] [--say S] [--dry-run]``."""
    from .refusals import Parser, refuse
    parser = Parser(verb="compact", prog="python -m brr.loom.runtime compact")
    parser.add_argument("thread", nargs="?", help="the thread whose README is compacted; default this room's")
    parser.add_argument("--section", help="the ## section; default the one with the most dated bytes")
    parser.add_argument("--keep", type=int, help="keep the newest N entries, whatever the cut")
    parser.add_argument("--say", default="", help="one sentence the line carries")
    parser.add_argument("--dry-run", action="store_true", help="print what would move and where; write nothing")
    parser.add_argument("--room")
    parser.add_argument("--home")
    args = parser.parse_args(argv)
    try:
        folder, thread, cut = _where(args)
        path = folder / "README.md"
        text = path.read_text(encoding="utf-8")
        title = args.section or biggest(text)
        if not title:
            raise ValueError(f"{path} has no section with dated entries")
        section = read(text, title)
        if args.keep is None:
            if cut is None:
                raise ValueError("the cut at wake could not be measured; pass --keep N")
            if cut <= 0:
                print(f"nothing to compact: {thread}'s README shows whole at wake")
                return 0
            chosen = plan(section, free=cut + SLACK)
        else:
            chosen = plan(section, keep=args.keep)
        if not chosen.moved:
            print(f"nothing moves: {chosen.why}")
            return 0
        result = apply(text, title, path, chosen, args.say)
    except (OSError, ValueError) as exc:
        return refuse("compact", exc)
    size = len(text.encode("utf-8"))
    after = len(result.readme.encode("utf-8"))
    cut_words = "" if cut is None else f"; cut at wake {cut} bytes"
    head = "would move" if args.dry_run else "moved"
    print(f"{head} oldest {result.moved} of {len(section.entries)} entries of ## {title} "
          f"({result.freed} bytes) to {path.parent / result.archive_name}{cut_words}")
    print(f"README {size} → {after} bytes; the line: {result.line}")
    if chosen.why:
        print(chosen.why)
    if args.dry_run:
        return 0
    from .home import atomic_write
    atomic_write(folder / result.archive_name, result.archive)
    atomic_write(path, result.readme)
    print("written, not committed: land both files with send-self")
    return 0


def _where(args) -> tuple[Path, str, int | None]:
    """``(thread folder, thread, cut)``: the room's self clone when in a room, else the home's self."""
    import os
    from .home import Home, home_of_room, resolve_home
    from .lifecycle import own_thread
    from .ledger import read_facts
    from .idle import readme_cut
    if args.room or os.environ.get("BRNRD_ROOM"):
        if args.home:
            raise ValueError("--home is not allowed inside a strand room")
        from .selfrepo import resolve_clone
        room = Path(args.room or os.environ["BRNRD_ROOM"])
        home = home_of_room(room)
        thread = args.thread or own_thread(room)
        root = resolve_clone(room)
        scratch = room / "port"
        port_room = room
    else:
        home = Home(resolve_home(args.home)[0])
        if not args.thread:
            raise ValueError("outside a room, name the thread")
        if not args.dry_run:
            raise ValueError("outside a room the write would leave an uncommitted change in the home's self "
                             "checkout, which blocks every strand's send-self; run it in the thread's room, "
                             "or pass --dry-run")
        thread, root, scratch, port_room = args.thread, home.root / "self", None, None
    folder = root / "threads" / thread
    if not (folder / "README.md").is_file():
        raise ValueError(f"no README for thread {thread} at {folder}")
    cut = None
    if args.keep is None:
        found = readme_cut(home, read_facts(home), thread, root, scratch, port_room)
        cut = None if found is None else found[0]
    return folder, thread, cut


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
