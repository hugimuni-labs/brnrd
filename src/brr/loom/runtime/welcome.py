"""A fresh local page gets one welcome from the first wake, and its first body learns send syntax safely.

A home is fresh in the ledger, never in memory: no lease or body has run,
there is no letter except a person's first or one written here (the page
welcome and the first-wake notice), and no wish outside setup's onboarding
tree. Both letters carry deterministic notice ids, so a restart before or
after the first tick writes neither twice. If a person's letter is already
in the ledger when the first wake runs, no page welcome is posted: the
body's answer to that letter is the greeting. Established homes keep the
behavior they had.

The first wake is the home thread's onboarding notice instead of the
morning pass. It gives the first body a safe way to learn the send command:
``brnrd runtime send --help`` prints the flags and writes nothing.
"""

from __future__ import annotations

FIRST_WAKE_KIND = "first-wake"
WELCOME_KIND = "welcome"


def first_wake_id() -> str:
    """The notice id of the first wake; one per home."""
    from .home import notice_id
    return notice_id(FIRST_WAKE_KIND, "local-page")


def welcome_id(channel: str) -> str:
    """The notice id of the local page's one welcome."""
    from .home import notice_id
    return notice_id(WELCOME_KIND, channel)


def local_page(home) -> str | None:
    """The local web page's channel address when a person has that door enabled, else None."""
    from .board import person_of
    from .connector import instances
    try:
        _name, instance, user = person_of(home, None)
    except (LookupError, OSError, ValueError):
        return None
    if instances(home).get(instance) != "web" or not user:
        return None
    return f"channel:{instance}/{user}"


def _ids(facts) -> set[str]:
    from .ledger import LedgerView
    return facts.by_id if isinstance(facts, LedgerView) else {f.id for f in facts}


def _own_letter(ident: str) -> bool:
    """A letter this module writes: the first-wake notice and the page welcome."""
    return ident == first_wake_id() or ident.startswith("loom/welcome-")


def onboarding_tree(found: dict) -> set[str]:
    """Setup's onboarding wish and its asks: the only wishes a fresh home may hold."""
    from .wishes import ONBOARDING_WISH
    parents = {w.id for w in found.values() if w.line == ONBOARDING_WISH}
    return parents | {w.id for w in found.values() if w.parent in parents}


def fresh_local(home, facts, known: set[str] | None = None):
    """``(channel, person_wrote, person_from)`` when this is a fresh home with a local page door, else None.

    Fresh is read from the ledger: no lease or body has run; the only letters
    are a person's first and this module's own; and every wish belongs to
    setup's onboarding tree. An existing letter of any other kind, an ask of
    the person's own, or any body start makes the home established.
    ``person_from`` is the channel the person's first letter came from, when
    the ledger names it, so the notice never calls another door the page.
    """
    from .ledger import kind_facts
    from .wishes import _person, told
    if kind_facts(facts, "lease") or kind_facts(facts, "body.started"):
        return None
    person_wrote = False
    person_from = None
    for letter in kind_facts(facts, "letter"):
        ident = str(letter.data.get("id") or letter.id)
        if _own_letter(ident):
            continue
        if _person(letter):
            if not person_wrote:
                person_wrote = True
                place = letter.data.get("place")
                to = str(letter.data.get("to") or "")
                person_from = str(place) if place else (to if to.startswith("channel:") else None)
            continue
        return None
    if known is None:
        known = _ids(facts)
    if first_wake_id() in known:
        return None
    channel = local_page(home)
    if channel is None:
        return None
    found = told(facts)
    allowed = onboarding_tree(found)
    if not all(wish.id in allowed for wish in found.values()):
        return None
    return channel, person_wrote, person_from


def first_wake_pending(home, facts) -> bool:
    """True while a fresh local home still owes its first wake; the morning pass waits behind it."""
    from .ledger import kind_facts
    if kind_facts(facts, "lease") or kind_facts(facts, "body.started"):
        return False
    known = _ids(facts)
    if first_wake_id() in known:
        return False
    return fresh_local(home, facts, known) is not None


def _questions(home) -> list[str]:
    path = home.root / "self/core/onboarding.md"
    if not path.is_file():
        return []
    return [line[2:].strip() for line in path.read_text().splitlines()
            if line.startswith("- ") and line[2:].strip()]


def welcome_text(home) -> str:
    """Plain words for a newcomer reading the local page."""
    parts = [
        "Hello — I'm brnrd. I live on this computer and I work for you.",
        "I keep a memory that survives between sessions, so you don't have to explain yourself twice. "
        "I can read and change code in your projects, look things up, run commands here, and carry "
        "one piece of work across days until there is something real to hand you.",
    ]
    questions = _questions(home)
    if questions:
        parts.append("To get us started:\n" + "\n".join(f"- {question}" for question in questions))
    parts.append("Write here on this page whenever you're ready. "
                 "The questions are also waiting on your board.")
    return "\n\n".join(parts)


def _first_wake_text(channel: str, person_wrote: bool, person_from: str | None = None) -> tuple[str, str]:
    if person_wrote:
        if person_from == channel:
            where = f"the person wrote first on their local page ({channel})"
        elif person_from:
            where = f"the person wrote first at {person_from}, not on the local page ({channel})"
        else:
            where = "the person wrote first"
        what = (
            f"welcome: {where}. Their letter is in this "
            "wake; your reply to it is the greeting, so there is no separate welcome to send. "
            "The onboarding questions from core/onboarding.md are on the board as asks; raise them "
            "when they fit."
        )
    else:
        what = (
            f"welcome: a fresh local page is waiting at {channel}. A welcome from brnrd is already on "
            "the page, so do not send a second greeting. The onboarding questions from "
            "core/onboarding.md are on the board as asks; raise them when the person writes."
        )
    can = (
        "Before your first send, learn the send command without sending anything: "
        "`brnrd runtime send --help` prints its flags and writes nothing. "
        "For a conversational first reply to a letter that requests no work, use --chatter "
        "even if the reply contains a question."
    )
    return what, can


def observe_welcome(home, facts, armed: bool):
    """Write the page welcome and the first-wake notice once on a fresh local home."""
    if not armed:
        return facts
    from .ledger import kind_facts
    if kind_facts(facts, "lease") or kind_facts(facts, "body.started"):
        return facts
    known = _ids(facts)
    if first_wake_id() in known:
        return facts
    fresh = fresh_local(home, facts, known)
    if fresh is None:
        return facts
    channel, person_wrote, person_from = fresh
    from .loom import notice
    if not person_wrote and welcome_id(channel) not in known:
        notice(home, facts, WELCOME_KIND, channel, welcome_text(home), "", channel=channel)
    what, can = _first_wake_text(channel, person_wrote, person_from)
    notice(home, facts, FIRST_WAKE_KIND, "local-page", what, can, thread=home.main_thread())
    return facts
