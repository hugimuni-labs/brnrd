"""Dashboard wording only; ownership and waits come from the existing projections."""
import re
import copy
import json
from collections import OrderedDict
import time
from pathlib import PurePosixPath
from datetime import datetime
from .lifecycle import CLOSED

LIMIT = 88


def work_row(thread, found, parks=(), *, now=None, person=None, ask_waits=None, reported=False, letter_threads=None):
    now = time.time() if now is None else now
    board = thread.get('board') or {}
    strands = thread.get('strands') or []
    last = strands[-1].get('state') if strands else None
    own = [w for w in found.values() if w.thread == thread['id']]
    active = [w for w in own if w.open and w.state != 'delivered']
    remaining = [s for w in active for s in (w.left or {}).get('steps', [])]
    completed = sum(bool(s.get('receipt')) for s in thread.get('steps') or []
                    if {w.id for w in active}.intersection(s.get('wishes') or []))
    plan = f'steps {completed}/{completed + len(remaining)}' if remaining else 'no steps recorded' if active else ''
    failed = last == 'failed'

    def clean(text):
        text = re.sub(r'\bthe operator\b', 'you', text)
        if person:
            text = re.sub(r'\bperson:' + re.escape(person) + r'\b', 'you', text)
        text = re.sub(r'file:([^\s;,)]+)', lambda m: 'file:' + PurePosixPath(m[1]).name, text)
        text = re.sub(r'https://github.com/[^/]+/([^/]+)/pull/(\d+)', r'PR \1#\2', text)
        text = re.sub(r'pr:(?:[^/\s]+/)?([^/#\s]+)#(\d+)', r'PR \1#\2', text)
        return re.sub(r'ci:(?:[^/\s]+/)?([^@\s]+)@[0-9a-f]+', r'CI on \1', text)

    def row(owner, text, kind='', extra=0):
        full = clean(' '.join(text.split()))
        tail = f' +{extra}' if extra else ''
        line = full[:LIMIT - len(tail) - 1].rstrip() + '…' if len(full) + len(tail) > LIMIT else full
        line += tail
        if extra:
            full += f' (+{extra} more)'
        return {'owner': owner, 'line': line, 'title': full, 'plan': plan,
                'kind': kind or ('mine' if owner == 'nobody' or failed else
                                 'due' if owner == 'person' else ''),
                'red': bool(owner == 'nobody' or failed or board.get('red'))}

    def waiting(items):
        unique = list(dict.fromkeys((owner, clean(words)) for owner, words in items))
        owner, words = unique[0]
        got = row(owner, 'waits on ' + words, extra=len(unique) - 1)
        got['title'] = '; '.join('waits on ' + text for _, text in unique)
        return got

    if thread.get('status') in CLOSED:
        return row('none', 'settled')
    # A running body owns its reply; an unanswered envelope is not a stalled body.
    working = next((s for s in reversed(strands) if s.get('state') == 'working'), None)
    if working:
        got = row('resident', f"{working.get('body') or 'resident'} is working", 'work')
        if thread.get('owed'):
            got['title'] += f" · {thread['owed']} {'reply' if thread['owed'] == 1 else 'replies'} owed"
        return got
    # Failure/owed work must remain visible even with no open wishes or a park.
    if failed or thread.get('owed'):
        why = board.get('why') or thread.get('blocked_on') or ('strand ended' if failed else 'reply owed')
        return row('resident', ('failed: ' if failed and not why.lower().startswith('failed') else '') + why, 'mine')
    if board.get('ready'):
        if board.get('open') or board.get('waits'):
            return row('person', 'waits for you: to settle', 'due')
        return row('resident', 'to settle', 'mine')
    calls = [c for c in board.get('calls', []) if not c.get('closed') and not c.get('stale')]
    if calls:
        def call_words(c):
            if c['kind'] != 'ask':
                return 'you: verdict on ' + c['line']
            words = c['line'].removeprefix('waiting:').strip()
            holder = c.get('waits') or 'you'
            holder = 'you' if holder == 'operator' else holder
            return words if words.lower().startswith(holder.lower() + ' ') else holder + ': ' + words
        return waiting([('person', call_words(c)) for c in calls])
    if thread.get('blocked_on'):
        return row('external', 'waits on ' + thread['blocked_on'])
    # A thread never names itself as what it waits on: its own move is the resident's.
    self_head = 'thread:' + str(thread.get('id'))
    heads = thread.get('waits_on') or []
    if heads:
        return waiting([('resident', 'the resident') if h == self_head
                        else ('thread' if h.startswith('thread:') else 'person', h) for h in heads])
    moved = [found[o['wish']] for o in thread.get('opened_for', []) if o.get('wish') in found
             and found[o['wish']].thread and found[o['wish']].thread != thread['id']
             and found[o['wish']].open and found[o['wish']].state != 'delivered']
    if moved:
        return waiting([('thread', f'thread:{w.thread} ({w.line or w.id})') for w in moved])
    pending = []
    for wish, read in parks:
        on = (read.get('wait') or {}).get('on') or ''
        words = read.get('reading', '').removeprefix('waiting:').strip()
        target = found.get(on.removeprefix('wish:')) if on.startswith('wish:') else None
        holder = (ask_waits or {}).get(target.id) if target else None
        if holder == self_head or (target and target.thread == thread.get('id') and not holder):
            pending.append(('resident', f'the resident: {target.line or target.id}'))
        elif holder:
            pending.append(('thread' if holder.startswith('thread:') else 'person', holder + ': ' + (target.line or target.id)))
        elif target:
            pending.append(('thread' if target.thread else 'resident',
                            f'thread:{target.thread}: {target.line or target.id}' if target.thread else target.line or words))
        elif person and re.search(rf'\b{re.escape(person)}\b', words, re.I):
            pending.append(('person', words))
        elif on.startswith('letter:'):
            source = (letter_threads or {}).get(on[7:])
            pending.append(('thread' if source else 'external',
                            'a reply from ' + source if source else 'a reply to a letter not on record'))
        elif on.startswith('at:'):
            try:
                words = datetime.fromisoformat(on[3:].replace('Z', '+00:00')).astimezone().strftime('%H:%M %Z')
            except ValueError:
                words = on[3:]
            pending.append(('date', words))
        elif on.startswith('file:'):
            pending.append(('external', words or 'file:' + PurePosixPath(on[5:]).name))
        else:
            pending.append(('external', on or words or 'recorded wait'))
    if pending:
        return waiting(pending)
    results = [r for w in active for r in w.results]
    prs = [r for r in thread.get('receipts') or [] if r.get('state') == 'opened']
    if prs:
        return waiting([('external', f"PR {r.get('repo', '').split('/')[-1]}#{r['number']} (review or merge)") for r in prs])
    # A PR result not yet in the receipts projection is still a recorded dependency, not an alarm.
    refs = [r.get('ref', '') for r in results if re.search(r'https://github.com/[^/]+/[^/]+/pull/\d+', r.get('ref', ''))]
    if refs:
        return waiting([('external', ref) for ref in refs])
    if results:
        return row('resident', 'result not delivered', 'hold')
    deferred = [w.deferral_line() for w in active if w.deferred(now)]
    if deferred:
        return waiting([('date', text) for text in deferred])
    if active and not remaining and not reported and strands and last in {'idle', 'stopped', 'holding', 'molted'}:
        return row('nobody', 'NOBODY holds the next move', 'mine')
    if board.get('state') == 'mine' or active or reported:
        why = 'report sent' if reported else board.get('why') or 'record the next move'
        if board.get('stall') and not why.lower().startswith('no body'):
            why += ', no body'
        return row('resident', why, 'mine')
    if last == 'holding':
        return row('resident', 'holding, no wait recorded', 'hold')
    return row('none', 'quiet')


# Content keys describe the pure renderer's inputs; no time-to-live or file cache.
# Retain one row per home/thread, bounded across homes used by a process.
_WORK_ROWS = OrderedDict()


def rendered_work_row(scope, thread, found, own, parks=(), *, now=None, person=None,
                      ask_waits=None, reported=False, letter_threads=None):
    now = time.time() if now is None else now
    selected = {w.id: w for w in own}
    ids = {o['wish'] for o in thread.get('opened_for', []) if o.get('wish')}
    ids.update(on[5:] for _, read in parks
               if (on := (read.get('wait') or {}).get('on') or '').startswith('wish:'))
    selected.update((ident, found[ident]) for ident in ids if ident in found)
    wishes = [(w.id, w.thread, w.line, w.state, w.left, w.results,
               w.deferred(now), w.deferral_line() if w.deferred(now) else None)
              for w in selected.values()]
    signature = json.dumps(({k: v for k, v in thread.items() if k != 'work'}, wishes,
                            [(w.id, read) for w, read in parks], person,
                            {ident: (ask_waits or {}).get(ident) for ident in selected},
                            reported, letter_threads), sort_keys=True)
    key = (str(scope), thread['id'])
    prior = _WORK_ROWS.get(key)
    if prior is not None and prior[0] == signature:
        _WORK_ROWS.move_to_end(key)
        return copy.deepcopy(prior[1])
    row = work_row(thread, selected, parks, now=now, person=person, ask_waits=ask_waits,
                   reported=reported, letter_threads=letter_threads)
    _WORK_ROWS[key] = (signature, copy.deepcopy(row))
    _WORK_ROWS.move_to_end(key)
    if len(_WORK_ROWS) > 4096:
        _WORK_ROWS.popitem(last=False)
    return row
