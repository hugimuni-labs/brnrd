"""Desk project membership, read only. No routing, permissions or ownership here.

Optional projects/<id>.md on self main carries frontmatter such as

    ---
    aim: Publish the handbook
    threads: [copy, diagrams]
    goals: [readership]
    resources: [library-manual]
    ---

Only these fields are shared. Resource handles are labels, never opened.
A goal is a scope of its own until explicitly grouped under a project.
"""
from functools import lru_cache
from pathlib import Path

from .home import is_git
from .lifecycle import main_tip
from .selfrepo import ReadmeError, git, parse_frontmatter


@lru_cache(maxsize=16)
def _pages(repo: Path, tip: str) -> dict:
    pages = {}
    for entry in git(repo, "ls-tree", "-z", tip, "projects/").stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        if not path.endswith(".md") or not meta.startswith(("100644 blob ", "100755 blob ")):
            continue
        try:
            page, _ = parse_frontmatter(git(repo, "show", f"{tip}:{path}").stdout)
        except (ReadmeError, UnicodeDecodeError):
            continue
        if not isinstance(page.get("threads"), list):
            continue
        pages[Path(path).stem] = page
    return pages


def projects(home, threads, wishes, goals) -> list[dict]:
    repo = home.root / "self"
    pages = _pages(repo, main_tip(repo)) if is_git(repo) else {}
    known = {t["id"] for t in threads}
    out = []
    grouped = set()
    for ident, page in pages.items():
        row = {"id": ident, "threads": sorted(known.intersection(page["threads"])), "goals": []}
        if isinstance(page.get("aim"), str):
            row["aim"] = page["aim"]
        for field in ("resources", "goals"):
            if isinstance(page.get(field), list):
                row[field] = list(dict.fromkeys(page[field]))
        grouped.update(row["goals"])
        out.append(row)

    # Compatibility for existing boards. Expose actual goal assignments only.
    assignments = {}
    for t in threads:
        for link in t.get("opened_for") or ():
            assignments.setdefault(link["wish"], set()).add(t["id"])
    children = {}
    members = {}
    for wish in wishes.values():
        if wish.parent:
            children.setdefault(wish.parent, []).append(wish.id)
        if wish.goal:
            members.setdefault(wish.goal, []).append(wish.id)
    for goal in goals:
        ident = goal["id"]
        if ident not in grouped and ident not in pages:
            out.append({"id": ident, "threads": [], "goals": [ident], "aim": goal["next"]})

    for project in out:
        if not project["goals"]:
            continue
        # A goal locates individual wishes in a thread. Only explicit page
        # membership includes the whole thread, including unlinked letters.
        project["whole_threads"] = project["threads"]
        places = set(project["threads"])
        pending = [wid for goal in project["goals"] for wid in members.get(goal, ())]
        selected = set()
        while pending:
            wid = pending.pop()
            if wid in selected:
                continue
            selected.add(wid)
            pending.extend(children.get(wid, ()))
            places.update(assignments.get(wid, ()))
            thread = wishes[wid].thread or "inbox"
            if thread in known or thread == "inbox":
                places.add(thread)
        project["wishes"] = sorted(selected)
        project["threads"] = sorted(places)
    return out


def chat_context(letter) -> str:
    """On the wake and each boundary, alongside the unmodified source words."""
    import json

    desk = letter.data.get("desk")
    if not isinstance(desk, dict):
        return ""
    lines = [
        "Desk chat · Judge each outcome. Link or create resumable work with --wish, "
        "including --need or --no-need on follow-ups. Use --chatter for conversation."
    ]
    about = desk.get("about")
    if isinstance(about, dict):
        locator = {key: about.get(key) for key in ("thread", "kind", "id", "label")}
        lines.append("About (unverified context only, no grant) " + json.dumps(locator))
        if about.get("kind") == "review":
            lines.append("An early check keeps the promised review date unless explicitly changed.")
    if delivery := letter.data.get("delivery_id"):
        lines.append("Delivery " + json.dumps(delivery))
        if not letter.data.get("verdict"):
            lines.append("This decision arrived stale. Never apply it to a newer delivery. "
                         "Show what changed and ask before acting.")
    if letter.data.get("verdict") == "correct":
        lines.append("Stamp corrections as requirements on the same wish. For a revised delivery "
                     "name --replaces <delivery-id> and say what changed.")
    return "\n".join(lines)
