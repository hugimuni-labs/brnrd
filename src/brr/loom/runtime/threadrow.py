"""Dashboard row wording. Presentation only: never changes scheduling or rest eligibility."""


def work_row(thread, found, parks=(), *, now=None, person=None, ask_waits=None):
    """Use recorded steps, live parks and calls; a holding engine alone owns no next move.

    ``parks`` are already filtered by waits.unresolved and attributed by waits.parker.
    README steps are legacy recorded steps; wish.left is the current remaining list.
    Wish progress (delivered wishes / person wishes) is deliberately not a step count.
    """
    import re
    import time
    from .lifecycle import CLOSED

    now = time.time() if now is None else now
    own = [w for w in found.values() if w.thread == thread['id']]
    active = [w for w in own if w.open and w.state != 'delivered']
    remaining = [step for w in active for step in (w.left or {}).get('steps', [])]
    active_ids = {w.id for w in active}
    completed = sum(bool(s.get('receipt')) for s in thread.get('steps') or []
                    if active_ids.intersection(s.get('wishes') or []))
    # Only receipts tied to these wishes count as complete. Removing a left step is not a receipt.
    plan = (f"steps {completed}/{completed + len(remaining)}" if remaining
            else 'no steps recorded' if active else '')

    def row(owner, line):
        return {'owner': owner, 'line': line, 'plan': plan}

    if thread.get('status') in CLOSED:
        return row('none', 'settled')
    calls = [c for c in (thread.get('board') or {}).get('calls', [])
             if not c.get('closed') and not c.get('stale')]
    if calls:
        return row('person', 'waits on ' + '; '.join(
            f"{c.get('waits') or 'you'}: {c['line']}" if c['kind'] == 'ask'
            else 'you: verdict on ' + c['line'] for c in calls))
    if thread.get('blocked_on'):
        return row('external', 'waits on ' + thread['blocked_on'])
    heads = thread.get('waits_on') or []
    if heads:
        return row('thread' if all(h.startswith('thread:') for h in heads) else 'person',
                   'waits on ' + ', '.join(heads))
    moved = [found[o['wish']] for o in thread.get('opened_for', [])
             if o.get('wish') in found and found[o['wish']].thread and found[o['wish']].thread != thread['id']
             and found[o['wish']].open and found[o['wish']].state != 'delivered']
    if moved:
        return row('thread', 'waits on ' + '; '.join(f'thread:{w.thread} (wish:{w.id})' for w in moved))
    pending = []
    for wish, read in parks:
        on = (read.get('wait') or {}).get('on') or ''
        words = read.get('reading', '').removeprefix('waiting:').strip()
        target = found.get(on.removeprefix('wish:')) if on.startswith('wish:') else None
        holder = (ask_waits or {}).get(target.id) if target else None
        if holder:
            pending.append(('thread' if holder.startswith('thread:') else 'person', holder + f' ({on})'))
        elif person and re.search(rf'\b{re.escape(person)}\b', words, re.I):
            pending.append(('person', words))
        elif target and target.thread and target.thread != thread['id']:
            pending.append(('thread', f"thread:{target.thread} ({on})"))
        elif on.startswith('at:'):
            pending.append(('date', on[3:]))
        else:
            pending.append(('external', on or words or 'recorded wait'))
    if pending:
        return row(pending[0][0], 'waits on ' + '; '.join(words for _, words in pending))
    deferred = [w.deferral_line() for w in active if w.deferred(now)]
    if deferred:
        return row('date', '; '.join(deferred))
    working = next((s for s in reversed(thread.get('strands') or []) if s.get('state') == 'working'), None)
    if working:
        return row('resident', f"{working.get('body') or 'resident'} is working")
    if active:
        # A report sent by letter, a stopped/holding engine or steps alone is no handoff.
        return row('nobody', 'NOBODY holds the next move' +
                   (' · result recorded, no handoff' if any(w.results for w in active) else ''))
    return row('none', 'quiet')
