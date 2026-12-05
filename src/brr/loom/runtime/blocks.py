"""A person's block on the molt (w-f744phyn7l2q).

``block.set`` says: this thread does not molt until the ask or wish ``until``
is resolved by the person whose ``letter`` asked for that. Whether it still
stands is read from the ledger at each molt, never stored. It is resolved by
that person's accept or drop of the wish, or, for an ask, by their own letter
answering it, after the letter that set the block. Nothing a strand writes
counts: its result, its record of a verdict, or its stamp of a letter onto the
ask are all its own reading of the person, which the block is there to doubt.
The operator, at the home's CLI outside any room, may also lift it.
"""

from __future__ import annotations

from brr.daemon2.facts import Fact

from .home import is_channel, mint
from .ledger import read_facts
from .wishes import _person, wishes

OPERATOR = "operator"


def _name(who) -> str:
    return str(who or "").removeprefix("person:").removeprefix("p-")


def _letters(facts) -> dict[str, Fact]:
    return {str(f.data.get("id", f.id)): f for f in facts if f.kind == "letter"}


def _resolved(facts, letters, wish, setting: Fact) -> bool:
    """Whether the person who wrote ``setting`` has since resolved ``wish``."""
    them, since = _name(setting.data["from"]), setting.at
    # The raw facts, not the fold's verdict: a later stamp clears that one.
    if any(f.kind == "wish.verdict" and f.data.get("wish") == wish.id and f.at > since
           and f.by.startswith("person:") and _name(f.by) in {them, OPERATOR} for f in facts):
        return True
    if wish.sender != "resident":
        return False
    raising = {ident for ident, f in letters.items() if wish.id in (f.data.get("links") or ())}
    for letter in letters.values():
        if letter.at <= since or not _person(letter) or _name(letter.data["from"]) != them:
            continue
        re = str(letter.data.get("re") or "")
        # ``wish`` is the connector's: a board press or verdict on this ask.
        if (re == wish.id or re in raising or letter.data.get("wish") == wish.id
                or wish.id in (letter.data.get("links") or ())):
            return True
    return False


def standing(facts, thread: str | None = None) -> list[Fact]:
    """The ``block.set`` facts neither resolved nor lifted, of one thread or all."""
    facts = list(facts)
    lifted = {f.data["block"] for f in facts if f.kind == "block.lifted"}
    found = [f for f in facts if f.kind == "block.set" and f.id not in lifted
             and (thread is None or f.data["thread"] == thread)]
    if not found:
        return []
    letters, told = _letters(facts), wishes(facts)
    # A block whose letter or wish this ledger cannot read stays: absence resolves nothing.
    return [f for f in found
            if f.data["letter"] not in letters or f.data["until"] not in told
            or not _resolved(facts, letters, told[f.data["until"]], letters[f.data["letter"]])]


def describe(facts, block: Fact) -> str:
    facts = list(facts)
    letter = _letters(facts).get(block.data["letter"])
    wish = wishes(facts).get(block.data["until"])
    who = _name(letter.data.get("from")) if letter is not None else "a person"
    what = "ask" if wish is not None and wish.sender == "resident" else "wish"
    line = f' ("{wish.line}")' if wish is not None else ""
    return (f"{block.id}: no molt on thread {block.data['thread']} until {who} resolves "
            f"{what} {block.data['until']}{line}; set by their letter {block.data['letter']}")


def how(facts, block: Fact) -> str:
    """The exact acts that lift ``block``, in words a body can pass on to the person."""
    facts = list(facts)
    until = block.data["until"]
    wish = wishes(facts).get(until)
    terminal = f"run `brnrd runtime block --lift {block.id}` at their own terminal"
    if wish is None or wish.sender != "resident":
        return (f"It lifts when they accept {until} on the board (offered once it is delivered), "
                f"or {terminal}. No reply lifts it.")
    if any(until in (f.data.get("links") or ()) and is_channel(str(f.data.get("to", "")))
           for f in _letters(facts).values()):
        return (f"It lifts when they reply to the message that asked, accept on the board, or {terminal}. "
                "A message that is not a reply to it lifts nothing, even a plain yes.")
    return (f"No message to them carries {until}, so there is nothing to reply to: "
            f"it lifts when they accept on the board, or {terminal}.")


TELL = ("Tell them that in one line now, and again when a message of theirs that is not such a reply "
        "arrives while the block stands.")


def refusal(facts, thread: str) -> str | None:
    """What the molt verb says while a block stands on ``thread``, or nothing."""
    facts = list(facts)
    found = standing(facts, thread)
    if not found:
        return None
    return ("molt: blocked by a person:\n"
            + "\n".join(f"  {describe(facts, b)}\n    {how(facts, b)}" for b in found)
            + "\nYour own result, or your record of their yes, does not lift it. Keep this seat:"
              '\n  e.g. brnrd runtime hold --why "molt blocked until <id>; <what is mid-way>"')


def set_block(home, *, strand: str, thread: str | None, letter: str, until: str) -> Fact:
    """``block --cites <letter> --until <id>``: refused unless both are known."""
    from .cites import check_cite
    from .ledger import append
    from .port import PortError
    if thread is None:
        raise PortError("block: room has no thread")
    facts = read_facts(home)
    letters = _letters(facts)
    check_cite(facts, letter, thread)
    if not _person(letters[letter]):
        raise PortError(f"block: --cites {letter} is not a person's letter; only theirs sets a block")
    wish = wishes(facts).get(until)
    if wish is None:
        raise PortError(f"block: --until {until}: no such ask or wish")
    if _resolved(facts, letters, wish, letters[letter]):
        raise PortError(f"block: --until {until}: already resolved by them since {letter}; nothing to wait for")
    fact = Fact(kind="block.set", by=f"strand:{strand}", id="block:" + mint(12),
                data={"thread": thread, "strand": strand, "until": until, "letter": letter})
    append(home, fact)
    return fact


def lift_block(home, ident: str) -> Fact:
    """The operator's own lift. The verb refuses it inside a room."""
    from .ledger import append
    from .port import PortError
    if ident not in {f.id for f in standing(read_facts(home))}:
        raise PortError(f"block: --lift {ident}: no standing block by that id")
    fact = Fact(kind="block.lifted", by=f"person:{OPERATOR}", id="block.lifted:" + mint(12),
                data={"block": ident})
    append(home, fact)
    return fact
