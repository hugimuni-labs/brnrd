"""The aside: a person's message that skips the inbox and opens a small thread of its own.

A board letter flagged ``aside`` (local POST ``/v1/loom/letters`` or the cloud relay's ``reply_to.aside``)
reaches the intake (``connector.ingest``) like any other. There, instead of routing to the home thread, the
loom opens a thread named from the message's first words, seated on the first engine in spend order above
the fuel floor (``adapters.spend_choice`` without the initiative pace), opened by the person so its body
answers and delivers to them, with the letter as its opening letter. The inbox gets one passive line and owes nothing.

No engine with fuel is a refusal, never a silent fall into the inbox: the local board refuses the POST and
the text stays in the box; a cloud letter already on its way lands in the inbox with a line saying why.
"""

from __future__ import annotations

import re
import unicodedata

#: Every aside's allocation in weighted tokens. Fixed: an aside is small by design, and its overrun is
#: news to the inbox (``loom._over``), the way a child thread's is to its opener.
ASIDE_BUDGET = 2_000_000
#: The name: this many first words of the message, lowercase ascii, hyphenated.
SLUG_WORDS = 4
SLUG_CHARS = 48
#: The inbox line quotes this much of the message.
LINE_CHARS = 80

REFUSED = "no engine has fuel for an aside now; send it to the inbox, or try the aside again later"


class AsideRefused(ValueError):
    """No engine can carry an aside now; the message is the sentence the composer shows."""


def engine(home) -> str | None:
    """The engine an aside runs on: the first in spend order above the fuel floor; None when only one is installed.

    An aside is a person's letter, so the initiative pace that ``send --spend`` also asks for does not apply,
    and ``spend.keep`` stays reserved. Raises ``AsideRefused`` when no engine in spend order is above the floor.
    """
    from .adapters import spend_choice
    try:
        return spend_choice(home, paced=False)
    except ValueError as exc:
        raise AsideRefused(REFUSED) from exc


def slug(text: str, taken) -> str:
    """A thread id from the message's first words, unique against ``taken``."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    base = "-".join(re.findall(r"[a-z0-9]+", folded)[:SLUG_WORDS])[:SLUG_CHARS].strip("-") or "aside"
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


def _taken(home, facts) -> set[str]:
    from .ledger import kind_facts
    from .lifecycle import main_snapshot
    names = set(main_snapshot(home))
    threads = home.root / "self" / "threads"
    if threads.is_dir():
        names.update(p.name for p in threads.iterdir())
    names.update(str(f.data.get("thread")) for f in kind_facts(facts, "aside") if f.kind == "aside")
    names.add(home.main_thread())
    return names


def readme(thread: str, person: str, text: str, letter: str) -> str:
    from .lifecycle import frontmatter_text
    first = frontmatter_text(text.strip().split("\n", 1)[0])[:100].rstrip() or thread
    return (f"---\nid: {thread}\nstatus: open\ntense: plan\nopened-by: {person}\n---\n# {first}\n\n"
            f"An aside: {person} sent {letter} past the inbox. This thread answers it, "
            f"within {ASIDE_BUDGET // 1_000_000}M weighted tokens.\n")


def open_aside(home, facts, source_id: str, person: str, text: str) -> str:
    """Open (or find, on a retried intake) the thread for one aside letter; return its id.

    The ``aside`` fact is written before the landing, so a retry after a crash lands the same name
    instead of minting a second thread.
    """
    from brr.daemon2.facts import Fact
    from .ledger import append
    ident = f"aside:{source_id}"
    had = next((f for f in facts if f.kind == "aside" and f.id == ident), None)
    if had is not None:
        thread, shell = str(had.data["thread"]), had.data.get("body")
    else:
        shell = engine(home)
        thread = slug(text, _taken(home, facts))
        append(home, Fact(kind="aside", by=f"loom:{home.install_id()}", id=ident,
                          data={"thread": thread, "person": person, "source": source_id,
                                "budget": ASIDE_BUDGET, **({"body": shell} if shell else {})}))
    if not home.routable(thread):
        letter = source_id.replace("source:", "letter:", 1)
        files = {f"threads/{thread}/README.md": readme(thread, person, text, letter)}
        if shell:
            files[f"threads/{thread}/seat"] = f"body: {shell}\n"
        _land(home, thread, files, letter)
    return thread


def _land(home, thread: str, files: dict[str, str], letter: str) -> None:
    if (home.root / "self/.git").exists():
        from .selfrepo import land_files
        land_files(home.root, files, f"open {thread}: an aside from {letter}\n\n")
        return
    # A step-1 home (no git self): the file on disk is the whole check (Home.on_main).
    for path, body in files.items():
        target = home.root / "self" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)


def budget(facts, thread: str) -> int | None:
    """The fixed allocation of an aside thread, None for any other thread."""
    from .ledger import kind_facts
    for fact in kind_facts(facts, "aside"):
        if fact.kind == "aside" and fact.data.get("thread") == thread:
            return int(fact.data.get("budget") or ASIDE_BUDGET)
    return None


def line(thread: str, person: str, text: str) -> str:
    """The inbox's one line about it."""
    said = " ".join(text.split())
    return f"aside {thread} opened by {person}: {said[:LINE_CHARS]}"
