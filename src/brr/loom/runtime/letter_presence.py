"""A letter's progress, derived from receipts; platform feedback is never evidence."""
import hashlib
from datetime import datetime, timezone

from brr.daemon2.facts import Fact
from .dispositions import is_person
from .ledger import append, kind_facts
from .project import is_notice
from .wishes import read_says


def timestamp(fact):
    return datetime.fromisoformat(fact.at).timestamp()


def _steps(facts):
    """Stable rows with event time, including letters injected without a connector."""
    # Read by kind: on a ledger view these are its indexes, never a walk of every fact.
    letters = {str(f.data.get('id', f.id)): f for f in kind_facts(facts, 'letter')
               if is_person(f) or f.data.get('cites', '').startswith('source:')}
    sources = {f.id: f for f in kind_facts(facts, 'source')}
    starts = {(f.data.get('strand'), f.data.get('gen')): f for f in kind_facts(facts, 'body.started')}
    rows = {}

    def add(ident, step, fact, **extra):
        if ident not in letters:
            return
        at = extra.pop('at', timestamp(fact))
        key = (ident, step, extra.get('strand'), extra.get('gen'))
        row = dict(letter=ident, step=step, at=at, **extra)
        if key not in rows or at < rows[key]['at']:
            rows[key] = row

    for ident, letter in letters.items():
        add(ident, 'admitted', letter)
    for fact in kind_facts(facts, 'wish', 'letter', 'note', 'shown'):
        d = fact.data
        if fact.kind == 'wish':
            for say in read_says(d.get('says')):
                add(say.letter, 'stamped', fact)
        elif fact.kind in {'letter', 'note'}:
            for ident in d.get('chatter') or ():
                add(ident, 'stamped', fact)
            if d.get('triage') and d.get('re'):
                add(d['re'], 'stamped', fact)
            if (fact.kind == 'letter' and fact.by.startswith('strand:') and not is_notice(fact)
                    and d.get('body', '').strip() and d.get('re')):
                add(d['re'], 'first-word', fact, at=float(d.get('sent_at', timestamp(fact))))
        elif fact.kind == 'shown':
            start = starts.get((d.get('strand'), d.get('gen')))
            if start:
                for ident in d.get('ids') or ():
                    add(ident, 'booted', fact, at=max(timestamp(start), timestamp(fact)),
                        strand=d['strand'], gen=d['gen'])
                # The body's next call after the words were displayed: it has read them.
                for ident in d.get('read') or ():
                    add(ident, 'read', fact, at=max(timestamp(start), timestamp(fact)),
                        strand=d['strand'], gen=d['gen'])
    for row in rows.values():
        letter = letters[row['letter']]
        source = sources.get(letter.data.get('cites'))
        if source:
            d = source.data
            origin = d.get('origin') or ''
            _, separator, native = origin.partition(':')
            # Historical and injected sources need not have a platform address.
            # Keep their timing, but only dispatch feedback with a complete route.
            if d.get('channel') and d.get('chat') and separator and native:
                row.update(channel=d['channel'], native=native, chat=d['chat'])
    return sorted(rows.values(), key=lambda r: (r['at'], r['letter'], r['step']))


class _Steps:
    """Resume the join by letter, retaining unresolved edges for late inputs."""
    kinds = ('letter', 'source', 'body.started', 'wish', 'note', 'shown')

    def __init__(self):
        self.inputs = {}
        self.letters = {}
        self.sources = {}
        self.starts = {}
        self.events = {}
        self.citations = {}
        self.shown = {}
        self.rows = {}
        self.result = []

    def advance(self, facts):
        streams = {kind: list(kind_facts(facts, kind)) for kind in self.kinds}
        # A rebuilt or reordered view is a new join, never an append to stale edges.
        if any(len(streams[k]) < len(old) or
               any(a.id != b.id for a, b in zip(old, streams[k]))
               for k, old in self.inputs.items()):
            self.__init__()
        selected = set()
        for kind, stream in streams.items():
            for fact in stream[len(self.inputs.get(kind, ())) :]:
                d = fact.data
                if kind == 'source':
                    self.sources[fact.id] = fact
                    selected.update(self.citations.get(fact.id, ()))
                    continue
                if kind == 'body.started':
                    pair = (d.get('strand'), d.get('gen'))
                    self.starts[pair] = fact
                    selected.update(self.shown.get(pair, ()))
                    continue
                if kind == 'letter' and (is_person(fact) or d.get('cites', '').startswith('source:')):
                    ident = str(d.get('id', fact.id))
                    self.letters[ident] = fact
                    self.citations.setdefault(d.get('cites'), set()).add(ident)
                    selected.add(ident)
                ids = set(d.get('chatter') or ()) if kind in {'letter', 'note'} else set()
                if kind in {'letter', 'note'} and d.get('re'):
                    ids.add(d['re'])
                if kind == 'wish':
                    ids.update(say.letter for say in read_says(d.get('says')))
                if kind == 'shown':
                    ids.update(d.get('ids') or ())
                    ids.update(d.get('read') or ())
                    self.shown.setdefault((d.get('strand'), d.get('gen')), set()).update(ids)
                for ident in ids:
                    self.events.setdefault(ident, {})[fact.id] = fact
                selected.update(ids)
        changed = bool(selected)
        for ident in selected:
            letter = self.letters.get(ident)
            if letter is None:
                continue
            events = list(self.events.get(ident, {}).values())
            rows = [letter, *events]
            source = self.sources.get(letter.data.get('cites'))
            if source is not None:
                rows.append(source)
            pairs = {(f.data.get('strand'), f.data.get('gen')) for f in events if f.kind == 'shown'}
            rows.extend(self.starts[pair] for pair in pairs if pair in self.starts)
            self.rows[ident] = [row for row in _steps(rows) if row['letter'] == ident]
        self.inputs = streams
        if changed:
            self.result = sorted((row for rows in self.rows.values() for row in rows),
                                 key=lambda r: (r['at'], r['letter'], r['step']))
        return self.result


def steps(facts):
    cache = getattr(facts, 'cache', None)
    if cache is None:
        return _steps(facts)
    state = cache.setdefault(('letter-presence-steps',), _Steps())
    return state.advance(facts)


def observe(home, facts):
    known = {f.id for f in kind_facts(facts, 'letter.presence')}
    for row in steps(facts):
        key = [row['letter'], row['step'], row.get('strand'), row.get('gen')]
        ident = 'letter.presence:' + hashlib.sha256(repr(key).encode()).hexdigest()[:32]
        if ident not in known:
            facts.append(append(home, Fact(kind='letter.presence', by=f'loom:{home.install_id()}',
                id=ident, at=datetime.fromtimestamp(row['at'], timezone.utc).isoformat(), data=row)))
            known.add(ident)
    return facts


def first_words(facts, ids):
    letters = {str(f.data.get('id', f.id)): f for f in facts if is_person(f)
               and str(f.data.get('id', f.id)) in ids}
    result = dict.fromkeys(letters)
    if not letters:
        return result
    # The same derivation works before the observer's next tick, e.g. at body end.
    rows = [f.data for f in facts if f.kind == 'letter.presence']
    recorded = {(r['letter'], r['step']) for r in rows}
    rows += [r for r in steps(facts) if (r['letter'], r['step']) not in recorded]
    for row in rows:
        ident = row['letter']
        if row['step'] == 'first-word' and ident in letters:
            result[ident] = max(0, round(row['at'] - timestamp(letters[ident])))
    return result
