"""Ids as the loom prints them, taken back wherever a verb asks for one (self threads/linking, step 1).

The loom shows a letter by its full id (``letter:cloud:loom:<who>:draft-<uuid>-<sha>``, 120
characters), by its last segment (``6looq``, a Telegram number), as ``<strand>/<stem>``, or as a
short draft prefix (``draft-06e43337``); a wish by its ``w-`` id. Every one of those forms names
the same thing here, and a form that names nothing, or more than one thing, is refused with the
closest candidates and their lines, ready to copy. Nothing is guessed: two matches are refused.
"""

from __future__ import annotations

import difflib
import re
from typing import Iterable, Mapping

#: A prefix shorter than this names too much to be anyone's intent.
PREFIX_MIN = 6
SHOWN = 3


def tail(ident: str) -> str:
    """The last segment of an id: what follows its last ``/`` or ``:``."""
    return re.split(r"[:/]", ident)[-1]


def matches(ids: Iterable[str], raw: str) -> list[str]:
    """Every id ``raw`` names, by the first rule that names any: the whole id, a whole last
    segment (or ``<strand>/<stem>`` ending), then a prefix of the last segment of at least
    :data:`PREFIX_MIN` characters (``draft-06e43337``, ``w-zp715l``). Never a prefix of the whole
    id: ``letter`` would name every board letter. The caller refuses anything but one."""
    raw = (raw or "").strip()
    ids = list(dict.fromkeys(ids))
    if not raw:
        return []
    if raw in ids:
        return [raw]
    ended = [i for i in ids if i.endswith(("/" + raw, ":" + raw))]
    if ended:
        return ended
    if len(raw) < PREFIX_MIN:
        return []
    return [i for i in ids if tail(i).startswith(raw)]


def closest(raw: str, pool: Mapping[str, str], n: int = SHOWN) -> list[str]:
    """Up to ``n`` ids of ``pool`` nearest ``raw``, by its last segment and by the whole id."""
    raw = (raw or "").strip().lower()

    def score(ident: str) -> float:
        low = ident.lower()
        if raw and (tail(low).startswith(raw) or low.startswith(raw)):
            return 2.0
        return max(difflib.SequenceMatcher(None, raw, tail(low)).ratio(),
                   difflib.SequenceMatcher(None, raw, low).ratio())

    return sorted(pool, key=lambda ident: -score(ident))[:n]


def _line(text: str, size: int = 80) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= size else flat[:size - 1] + "…"


def candidate_lines(ids: Iterable[str], pool: Mapping[str, str]) -> str:
    return "\n".join(f"  {ident} · {_line(pool.get(ident, ''))}" for ident in ids)


def refusal(what: str, raw: str, found: list[str], pool: Mapping[str, str]) -> str:
    """``no <what> <raw>`` or ``<raw> names N <what>s``, then the candidates, one per line."""
    if len(found) > 1:
        shown = found[:SHOWN]
        more = f" (and {len(found) - SHOWN} more)" if len(found) > SHOWN else ""
        return (f"{raw} names {len(found)} {what}s; use one of{more}:\n"
                + candidate_lines(shown, pool))
    near = closest(raw, pool)
    if not near:
        return f"no {what} {raw}"
    return f"no {what} {raw}; closest:\n" + candidate_lines(near, pool)


def resolve(pool: Mapping[str, str], raw: str, what: str) -> str:
    """The one id of ``pool`` that ``raw`` names, or ValueError with the candidates."""
    found = matches(pool, raw)
    if len(found) == 1:
        return found[0]
    raise ValueError(refusal(what, raw, found, pool))


def letter_pool(letters: Mapping[str, object]) -> dict[str, str]:
    """``{id: first line}`` of a letter index (dispositions.letter_index)."""
    out = {}
    for ident, fact in letters.items():
        data = getattr(fact, "data", {}) or {}
        sender = str(data.get("from") or "")
        body = str(data.get("body") or "").strip().split("\n", 1)[0]
        out[ident] = f"{sender} — {body}" if sender else body
    return out


class _LazyWishPool(Mapping):
    """``{w-id: line}`` over a lazily decoded wishes view; one row per shown id."""

    def __init__(self, view):
        self._view = view

    def __iter__(self):
        return iter(self._view)

    def __len__(self):
        return len(self._view)

    def __getitem__(self, key):
        if key not in self._view:
            raise KeyError(key)
        return self._view.line_of(key)


def wish_pool(found: Mapping[str, object]) -> Mapping[str, str]:
    """``{w-id: line}`` of a wish fold (wishes.wishes); a settled wish says so."""
    if hasattr(found, "line_of"):
        return _LazyWishPool(found)
    out = {}
    for ident, wish in found.items():
        line = str(getattr(wish, "line", "") or "")
        status = str(getattr(wish, "status", "") or "")
        out[ident] = f"{line} [{status}]" if status and status != "open" else line
    return out


def resolve_wish(found: Mapping[str, object], raw: str, what: str = "wish") -> str:
    """The wish ``raw`` names (its id, or a prefix of at least :data:`PREFIX_MIN` characters)."""
    if raw in found:
        return raw
    return resolve(wish_pool(found), raw, what)
