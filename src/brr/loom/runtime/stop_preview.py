"""Read-only boundary observations. Never invoke a stop hook for a preview."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Item:
    group: str
    text: str
    source: str
    consequence: str
    action: str


def letters(room, parsed, done=None):
    """Shared owed-letter observation; queued replies precede ledger reads."""
    from .port import answered
    done = answered(room) if done is None else done
    return tuple(letter for letter in parsed.letters if letter.id not in done)


def collect(room: Path):
    from .jack import _state
    from .port import parse_boundary
    path = room / 'port/in/boundary.md'
    items = []
    for attempt in range(2):
        try:
            text = path.read_text()
            parsed = parse_boundary(text)
            if not parsed.strand or not parsed.gen:
                raise ValueError('missing boundary generation')
            owed = letters(room, parsed)
            state = _state(room)
            changed = path.read_text() != text
            if changed and not attempt:
                continue
            break
        except (OSError, ValueError) as exc:
            return 'unknown', (Item('unknown', str(exc), str(path), 'snapshot incomplete', 'retry preview; stop rechecks'),)
    source = f'boundary generation {parsed.gen}'
    for letter in owed:
        items.append(Item('required', f'{letter.id} · reply {letter.reply}', source,
                          'reply remains owed', 'send reply or note'))
    prefixes = {'left? ': ('required', 'record disposition'),
                'left in room:': ('required', 'inspect room'),
                'asks: ': ('judgement', 'review possible answers'),
                'held next: ': ('judgement', 'choose next move'),
                'wakes at: ': ('waiting', 'inspect dependency')}
    for line in text.splitlines():
        for prefix, (group, action) in prefixes.items():
            if line.startswith(prefix):
                items.append(Item(group, line, source, 'stop rechecks current state', action))
    if state.get('readme_acts'):
        items.append(Item('judgement', ', '.join(state['readme_acts']), 'jack-state readme_acts',
                          'handover reminder remains eligible', 'update thread README'))
    items.append(Item('optional', f"context {state.get('context', 'unknown')}", 'jack-state',
                      'context may require handover', 'inspect hold or molt'))
    items.append(Item('unknown', 'live room, receipts, pauses, goals and handover checks not yet collected',
                      source, 'partial preview', 'real stop rechecks'))
    if changed:
        items.append(Item('unknown', 'boundary changed twice during collection', source,
                          'rows may be stale', 'retry preview'))
    return source, tuple(items)


def render(snapshot, *, expand=False):
    source, items = snapshot
    out = [f'STOP PREVIEW · read only · {source}']
    for group in ('required', 'judgement', 'waiting', 'optional', 'unknown'):
        rows = [item for item in items if item.group == group]
        out.append(f'{group.upper()} · {len(rows)}')
        limit = len(rows) if expand or group == 'required' else 8
        for item in rows[:limit]:
            out.append(f'  {item.text} · source: {item.source} · {item.consequence} · action: {item.action}')
        if len(rows) > limit:
            out.append(f'  {len(rows) - limit} more; preview --expand')
    return '\n'.join(out)


def main(argv):
    from .refusals import Parser
    from .verbs_loom import _room
    parser = Parser(verb='preview', prog='brnrd runtime preview')
    parser.add_argument('--room')
    parser.add_argument('--expand', action='store_true')
    args = parser.parse_args(argv)
    print(render(collect(_room(args.room)), expand=args.expand))
    return 0
