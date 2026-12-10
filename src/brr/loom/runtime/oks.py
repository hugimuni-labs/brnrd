"""A bare ok, placed (threads/linking, step 3): what a person's yes means when it names nothing.

The candidates are what an ok can say yes to: a delivery waiting on the person's verdict, or an
ask waiting on them. A reply binds the candidates to what the letter it answers links. A letter
that answers nothing reads only those raised since the person last wrote: an ok is for what is new.

- One candidate: the ok takes it. A delivery is accepted on the person's word; an ask is answered.
- Several, none an ask of an irreversible kind: the newest takes it, and the loom says which on the
  same channel ("took your ok as: …"), so the person can correct it. Their word (7dvi2): an
  ambiguous ok is theirs to correct, since each letter arrives with the one it replies to.
- Several, and one would act and cannot be undone: no guess. The loom opens a "which?" ask with one
  choice per candidate. A press on the board, or a reply to its message with the number or the id,
  is placed like an ok on that one candidate.

A reply to a letter that delivered exactly one wish has one candidate: exact, as it always was.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .wishes import Wish, told, waits_on

AGREE = frozenset({'ok', 'okay', 'yes', 'y', 'accept', 'accepted', 'agree', 'lgtm', 'good', 'done', '+1', '👍', '✅'})
# The ask kinds (trust.ASK_KINDS) whose act cannot be taken back: an ok never guesses into one.
IRREVERSIBLE = frozenset({'merge', 'publish', 'delete', 'spend', 'send-outside'})
WHICH = 'Which one did your ok mean?'
_ID = re.compile(r'\bw-[0-9a-z]{12}\b')


def bare(body: str) -> bool:
    return body.strip().strip('.!').lower() in AGREE


@dataclass(frozen=True)
class Candidate:
    wish: Wish
    kind: str  # 'delivery' or 'ask'
    at: str

    @property
    def irreversible(self) -> bool:
        return self.kind == 'ask' and self.wish.kind in IRREVERSIBLE


def _delivered_at(wish: Wish) -> str:
    return max((r['at'] for r in wish.results if r['delivered']), default='')


def _last_said(facts, sender: str) -> str:
    return max((f.at for f in facts if f.kind == 'letter' and f.data.get('from') == sender), default='')


def candidates(home, facts, sender: str, letter=None) -> list[Candidate]:
    """What ``sender``'s bare ok can mean, oldest first."""
    found = told(facts)
    if letter is not None:
        pool = [found[i] for i in dict.fromkeys(letter.data.get('links') or ()) if i in found]
        since, judged = '', {'delivered', 'expired'}
    else:
        # Expired means nobody looked: an ok typed now is not for it.
        pool, since, judged = list(found.values()), _last_said(facts, sender), {'delivered'}
    heads, out = None, []
    for wish in pool:
        if wish.sender == 'person' and wish.state in judged:
            out.append(Candidate(wish, 'delivery', _delivered_at(wish)))
        elif (wish.sender == 'resident' and wish.open and not wish.answer and not wish.same_as
              and wish.line != WHICH):
            if heads is None:
                from .lifecycle import main_snapshot
                heads = waits_on(found, main_snapshot(home))
            if _head(home, heads.get(wish.id)) == sender:
                out.append(Candidate(wish, 'ask', wish.born))
    return sorted((c for c in out if c.at > since), key=lambda c: (c.at, c.wish.id))


def _head(home, head: str | None) -> str | None:
    if head != 'operator':
        return head
    from .board import person_of
    try:
        return 'person:' + person_of(home, None)[0]
    except LookupError:
        return None


def take(candidate: Candidate) -> dict:
    """The letter's fields that make an ok mean ``candidate``."""
    if candidate.kind == 'delivery':
        return {'verdict': 'agree', 'wish': candidate.wish.id}
    return {'answers': candidate.wish.id}


def place(home, facts, sender: str, letter, body: str) -> dict:
    """``{verdict, wish}``, ``{answers}``, either with ``took``, or ``{which: [ids]}``; ``{}``: plain prose."""
    if not bare(body):
        return {}
    found = candidates(home, facts, sender, letter)
    if not found:
        return {}
    if len(found) > 1 and any(c.irreversible for c in found):
        return {'which': [c.wish.id for c in found]}
    return {**take(found[-1]), **({'took': found[-1].wish.id} if len(found) > 1 else {})}


def ok_of(home, facts, sender: str, letter, fm: dict) -> dict:
    """A person's letter at ingest: a pick on a "which?" ask, else a bare ok placed; ``{}`` leaves it as written.

    ``letter`` is the one it replies to, if any. A board press carries the ask as ``wish``; a reply to
    the ask's message binds to that message, which links the ask."""
    links = (letter.data.get('links') or ()) if letter is not None else ()
    if not (fm.get('wish') or links or bare(fm['body'])):
        return {}
    found = told(facts)
    ask = which_ask(found, fm.get('wish')) or next(
(w for i in links if (w := which_ask(found, i))), None)
    if ask is not None:
        return resolve(home, facts, sender, ask, fm['body'])
    if fm.get('verdict'):
        return {}
    return place(home, facts, sender, letter, fm['body'])


def which_ask(found: dict, ident: str | None) -> Wish | None:
    """The loom's "which?" ask ``ident`` names, open; None for any other wish."""
    wish = found.get(ident) if ident else None
    if wish is None or wish.line != WHICH or wish.sender != 'resident' or not wish.open:
        return None
    return wish


def resolve(home, facts, sender: str, ask: Wish, body: str) -> dict:
    """A press or a reply on a "which?" ask: the candidate it names, placed as a single ok."""
    ids = [m.group() for c in ask.choices for m in [_ID.search(c)] if m]
    named = [i for i in _ID.findall(body) if i in ids]
    number = re.fullmatch(r'\s*(\d+)[.)]?\s*', body)
    pick = (named[0] if len(set(named)) == 1 else
            ids[int(number.group(1)) - 1] if number and 0 < int(number.group(1)) <= len(ids) else None)
    if pick is None:
        return {}
    live = {c.wish.id: c for c in candidates(home, facts, sender,
                                             _Links(ids))}
    return take(live[pick]) if pick in live else {}


@dataclass(frozen=True)
class _Links:
    """A stand-in letter linking ``ids``: the which-ask's candidates are bound like a reply's."""
    ids: list

    @property
    def data(self) -> dict:
        return {'links': self.ids}


def open_which(home, facts, ids: list[str], letter, channel: str | None):
    """File the "which?" ask on the home thread and mail it on the ok's own channel."""
    from brr.daemon2.facts import Fact

    from .home import mint
    from .ledger import append
    from .loom import notice
    found = told(facts)
    ident, thread = 'w-' + mint(12), home.main_thread()
    choices = [f'{_short(found[i].line)} · {i}' for i in ids]
    append(home, Fact(kind='wish', by=f'loom:{home.install_id()}', id=ident, data={
        'wish': ident, 'says': [], 'from': 'resident', 'line': WHICH, 'thread': thread,
        'kind': 'other', 'choices': choices, 'answered_by': 'reply'}))
    numbered = '\n'.join(f'{n}. {c}' for n, c in enumerate(choices, 1))
    notice(home, facts, 'which', ident, f'{WHICH} One of these would act and cannot be undone:\n{numbered}',
           f'Reply to this message with its number, or press it on the board, to answer &{ident}.',
           about=letter, channel=channel, links=[ident])
    return ident


def tell_took(home, facts, wish_id: str, letter, channel: str | None) -> None:
    """Say which one an ok was taken as, on the channel it came by, so the person can correct it."""
    from .loom import notice
    line = told(facts)[wish_id].line
    notice(home, facts, 'ok-took', letter.id, f'Took your ok as: {line} (&{wish_id}).',
           'If you meant another, reply to this with its id.', about=letter, channel=channel, passive=True)


def _short(line: str, size: int = 60) -> str:
    return line if len(line) <= size else line[:size - 1].rstrip() + '…'
