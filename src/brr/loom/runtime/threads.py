"""One derived view of threads, shared by the CLI and opener boundaries."""

import subprocess
import tempfile
import time
from datetime import datetime

from .adapters import body_label
from .home import Home, thread_of
from .ledger import LedgerView
from .lifecycle import CLOSED, read_thread, main_snapshot, main_tree, progressed, readme_at
from .owners import active_owners, letter_owners, thread_axes, unanswered_by_thread
from .project import cached_projection, fold, sender_threads
from .selfrepo import SelfError, _env_without_pin, git
from .tick_inputs import input_stat, read_json


# Main changes on a landed commit, not on every router tick. Cache only its
# derived rows; liveness, owed mail, and age are always read afresh.
_MAIN = {}
_ROWS = {}

# Above this many unread rows one pass over main's history is cheaper than a
# ``git log`` or two for each: a pass was 3 s where a call was 0.45 s (2026-12-07).
BULK_ROWS = 8
_READMES_SPEC = ':(glob)threads/*/README.md'


def _at(fact) -> float:
    return datetime.fromisoformat(fact.at).timestamp()


def _age(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds >= 86400:
        return f"{seconds // 86400}d"
    if seconds >= 3600:
        return f"{seconds // 3600}h"
    if seconds >= 60:
        return f"{seconds // 60}m"
    return f"{seconds}s"


def _body_choice(seat: str) -> str:
    choice = ''
    for line in seat.splitlines():
        key, colon, value = line.partition(':')
        if colon and key.strip() == 'body':
            choice = value.strip().strip('"')
    return choice


def _newest(repo, tip: str, fmt: str, *how: str) -> dict[str, str]:
    """For each thread README, ``fmt`` of the newest commit ``how`` lists it under.

    Read as git writes it, one commit at a time: the pass grows with history, so
    each commit is a progress point and no timeout ends a pass still moving.
    """
    argv = ['git', '-c', 'core.quotepath=off', 'log', f'--format=@{fmt}', '--name-only', *how,
            tip, '--', _READMES_SPEC]
    found, value = {}, ''
    with tempfile.TemporaryFile('w+') as errors:
        with subprocess.Popen(argv, cwd=repo, env=_env_without_pin(), stdout=subprocess.PIPE,
                              stderr=errors, text=True) as proc:
            for line in proc.stdout:
                line = line.rstrip('\n')
                if line.startswith('@'):
                    value = line[1:]
                    progressed()
                elif line:
                    found.setdefault(line, value)
        if proc.returncode:
            errors.seek(0)
            raise SelfError(f"git log ({repo}) -> {proc.returncode}: {errors.read().strip()}")
    return found


def _history(repo, tip: str, paths: list[str]):
    """``(stamps, dates)`` for rows being built: each README's last commit time, and
    the day of the last commit whose own change to it touched a ``status:`` line.

    ``--no-renames`` keeps a moved README an added file, as a one-path log sees it.
    ``-c`` lists a merge under a README that differs from every parent.
    """
    if len(paths) > BULK_ROWS:
        stamps = _newest(repo, tip, '%ct', '--no-renames', '-c')
        dates = _newest(repo, tip, '%cs', '--no-renames', '-G', '^status:')
        return stamps.get, dates.get

    def one(path, *how):
        return git(repo, 'log', '-1', *how, tip, '--', path).stdout.strip()
    return (lambda path: one(path, '--format=%ct'),
            lambda path: one(path, '-G', '^status:', '--format=%cs'))


def _table_inputs(facts, main):
    """Ledger/main-only inputs; physical liveness, gauges and time stay outside."""
    from .loom import pending_bodies
    state, writers = fold(facts), sender_threads(facts)
    ownership = letter_owners(facts, main)
    unanswered = unanswered_by_thread(facts, main)
    axes = thread_axes(facts, main, ownership)
    owed, activity, boundary = {}, {}, {}
    debts = active_owners(facts, main) if isinstance(facts, LedgerView) else ownership.values()
    for fate in debts:
        if not fate.done and fate.owner in {'body', 'loom', 'opener'}:
            owed.setdefault(fate.thread, []).append(fate.letter)
    if isinstance(facts, LedgerView):
        return state, ownership, axes, owed, state.activity, state.boundary, state.bodies, unanswered
    for f in state.accepted:
        strand = f.data.get('strand') or f.by.removeprefix('strand:')
        thread = writers.get(strand)
        if f.kind == 'letter':
            try:
                thread = thread_of(f.data.get('to'))
            except ValueError:
                pass
        if thread:
            activity[thread] = max(activity.get(thread, 0), _at(f))
        if f.kind == 'shown':
            boundary[strand] = max(boundary.get(strand, 0), _at(f))
    return state, ownership, axes, owed, activity, boundary, pending_bodies(state.accepted), unanswered


def thread_table(home: Home, facts: list, opened_by: str | None = None) -> list[dict]:
    """Read main and the ledger; never ask a body to declare its state.

    A recent boundary is a shown fact or the jack's existing state-file mtime.
    There is no explicit 'waiting' fact: a live body with nothing owed, or a
    stop block, is the nearest derivable holding value.

    ``opened_by`` keeps only the rows whose ``opened-by`` is that value: a
    boundary prints its thread's children, and reads no other room.
    """
    from .loom import body_alive
    repo = home.root / 'self'
    versioned = (repo / '.git').exists()
    # One read of main feeds both the axes and the rows: a thread opened
    # between two reads would have a row and no axes.
    tip, blobs = main_tree(repo) if versioned else (None, {})
    main = main_snapshot(home, (tip, blobs) if versioned else None)
    state, ownership, axes, owed, activity, boundary, pending, unanswered = cached_projection(
        facts, "thread-table", repr(main), lambda rows: _table_inputs(rows, main))
    if not versioned or _MAIN.get(repo, (None, None))[0] != tip:
        names = (list(blobs) if versioned
                 else [p.relative_to(repo).as_posix() for p in (repo / 'threads').glob('*/README.md')])
        snapshot, kept = [], {}
        if versioned:
            known = _ROWS.get(repo, {})
            unread = [p for p in names if p.count('/') == 2 and p.endswith('/README.md')
                      and (p.split('/')[1], blobs[p], blobs.get(f"threads/{p.split('/')[1]}/seat")) not in known]
            stamp_of, date_of = _history(repo, tip, unread)
        for path in names:
            progressed()
            parts = path.split('/')
            if len(parts) != 3 or parts[2] != 'README.md':
                continue
            thread = parts[1]
            if versioned:
                # A row depends on its README and seat alone, so a commit that
                # touched neither costs this thread no git call.
                seat_blob = blobs.get(f'threads/{thread}/seat')
                key = (thread, blobs[path], seat_blob)
                row = _ROWS.get(repo, {}).get(key)
                if row is None:
                    data = readme_at(home, thread, blobs[path], tip)
                    if not data:
                        continue
                    text = git(repo, 'cat-file', 'blob', seat_blob).stdout if seat_blob else ''
                    created = float(stamp_of(path) or time.time())
                    date = (date_of(path) or '') if data['status'] in CLOSED else ''
                    row = (data, _body_choice(text), created, date)
                kept[key] = row
                snapshot.append((thread, *row))
                continue
            data = read_thread(home, thread, ref="main")
            if not data:
                continue
            seat_path = home.thread_dir(thread) / 'seat'
            text = seat_path.read_text() if seat_path.is_file() else ''
            snapshot.append((thread, data, _body_choice(text), (repo / path).stat().st_mtime, ''))
        _MAIN[repo] = (tip, snapshot)
        _ROWS[repo] = kept
    now, rows = time.time(), []
    from .wishes import plan_word, told as fold_wishes
    told = fold_wishes(facts)
    # A gauge depends on its shell alone: read it once per table, not per row.
    tanks = {}
    from .receipts import receipts
    shipped = receipts(facts, home.install_id())
    cards = pr_cards(home)
    from .waits import parker, unresolved
    from .wishes import _short, progress
    parked = {parker(home, facts, wish, read): _short(read['reading'].removeprefix('waiting:').strip(), 60)
              for wish, read in sorted(unresolved(told, facts), key=lambda row: row[1]['at'])}
    for thread, data, choice, created, date in _MAIN[repo][1]:
        if opened_by is not None and (data.get('opened-by') or '—') != opened_by:
            continue
        why = '—'
        if opened_for(data):
            why = '; '.join(opened_for_line(ident, told.get(ident)) for ident in opened_for(data))
        count = len(owed.get(thread, ()))
        strand = state.holder.get(thread, ('', 0))[0]
        latest = pending.get(strand)
        shell = choice.partition('/')[0]
        seat = choice or '—'
        if latest and latest.data.get('shell'):
            shell = latest.data['shell']
            seat = body_label(shell, latest.data.get('core', ''))
        last = activity.get(thread, created)
        rest = ''
        if data['status'] in CLOSED:
            count = len(axes[thread]['letters'])
            if axes[thread]['cause'] == 'stopped':
                value = 'stopped'
            elif latest and latest.kind == 'body.unidentified':
                value = f"unidentified {latest.data.get('pid')}"
            else:
                value = 'settled' + (f' {date}' if date else '')
        elif latest and latest.kind in {'body.parked', 'body.pending'}:
            value = axes[thread]['cause']
        elif strand and body_alive(home.room(strand)):
            path = home.room(strand) / 'port/jack-state.json'
            valid, jack = read_json(path)
            stamp = input_stat(path)
            recent = boundary.get(strand, 0)
            if valid and stamp is not None:
                recent = max(recent, stamp[0] / 1e9)
            else:
                jack = {}
            if not count or jack.get('stop_blocks'):
                value = 'holding'
                if jack.get('held_at'):
                    from .jack import rest_reason
                    rest = rest_reason(jack, state.holder[thread][1])
                from .usage import fuel
                if shell not in tanks:
                    tanks[shell] = fuel(home, shell) if shell else ''
                tank = tanks[shell]
                if tank:
                    value += ' ' + tank.removeprefix(f'fuel {shell} ')
            elif now - recent <= 180:
                value = 'working'
            else:
                value = 'idle ' + _age(now - max(last, recent))
        else:
            count = len(axes[thread]['letters'])
            cause = axes[thread]['cause']
            value = 'idle ' + _age(now - last) if cause == 'idle' else cause
        rows.append({'thread': thread, 'seat': seat, 'now': value, 'owed': count, 'unanswered': len(unanswered.get(thread, ())),
                     'opened-by': data.get('opened-by') or '—', 'opened-for': why, 'plan': plan_word(told, thread),
                     'status': data['status'], 'rest': rest, **{k: axes[thread][k] for k in ('owed-by', 'restart', 'control')},
                     'receipts': '; '.join(r.line() for r in shipped.get(thread, ())) or '—',
                     'prs': [card for r in shipped.get(thread, ()) if not r.merge_commit
                             and (card := pr_word(r.number, cards.get(f'{r.repo}#{r.number}'), now))],
                     'waits': parked.get(thread, ''),
                     'headline': _short((progress(told, thread) or {}).get('next') or '', 60)})
    for ident, fate in ownership.items():
        if fate.owner == 'operator' and (opened_by is None or (fate.thread or '—') == opened_by):
            rows.append({'thread': 'operator', 'seat': '—', 'now': ident + ': ' + fate.reason,
                         'owed': 1, 'unanswered': 0, 'opened-by': fate.thread or '—', 'opened-for': '—',
                         'plan': '—',
                         'status': 'open',
                         'owed-by': 'operator', 'restart': 'operator note',
                         'control': 'operator: attention --note ' + ident + ' --why <reason>'})
    return rows


def pr_cards(home: Home) -> dict[str, dict]:
    """``loom/prs.json``: what the waits watcher last read of each open pull request."""
    valid, cards = read_json(home.root / 'loom' / 'prs.json')
    return cards if valid else {}


def pr_word(number: int, card: dict | None, now: float) -> str:
    """``#2449 draft green 14h``; ``#2449`` alone before the first read, nothing once closed."""
    if not card:
        return f'#{number}'
    if card.get('state') != 'open':
        return ''
    word = f"#{number} {'draft' if card.get('draft') else 'ready'} {card.get('ci') or 'pending'}"
    try:
        pushed = datetime.fromisoformat(str(card['pushed']).replace('Z', '+00:00')).timestamp()
    except (KeyError, ValueError):
        return word
    return f'{word} {_age(now - pushed)}'


def opened_for(data: dict) -> list[str]:
    """``opened-for`` as a list, also when a hand edit wrote one bare id."""
    value = data.get('opened-for') or []
    return [value] if isinstance(value, str) else list(value)


def opened_for_line(ident: str, wish) -> str:
    """A wish a thread was opened for: its id, state and line, or that it is gone."""
    if wish is None:
        return f'{ident} (no such wish)'
    line = ' '.join(wish.line.split()).replace(' · ', ' / ')
    return f"{ident} {wish.state}: {line if len(line) <= 60 else line[:59] + '…'}"


def render_table(rows: list[dict]) -> str:
    columns = ('thread', 'seat', 'now', 'owed', 'unanswered', 'opened-by', 'opened-for', 'plan', 'owed-by', 'restart', 'control')
    if any(row.get('receipts', '—') != '—' for row in rows):
        columns += ('receipts',)
        rows = [dict(row, receipts=row.get('receipts') or '—') for row in rows]
    if any(row.get('left') for row in rows):
        columns += ('left',)
        rows = [dict(row, left=row.get('left') or '—') for row in rows]
    return '\n'.join(' · '.join(str(row[c]) for c in columns)
                     for row in [dict(zip(columns, columns)), *rows]) + '\n'


def left_by_thread(home: Home, facts: list, thread: str | None = None) -> dict:
    """Explicit CLI inventory; shared thread_table and body boundaries stay cheap."""
    from .leftovers import leftovers
    found = {}
    for strand, owner in sender_threads(facts).items():
        if thread is None or thread == owner:
            left = leftovers(home, strand)
            if left:
                found.setdefault(owner, []).extend(left)
    return found


def render_left(thread: str, items: list) -> str:
    lines = [f'Left in {thread}:']
    for item in items:
        lines.append(str(item.path))
        lines.extend(f'  {sha} {subject}' for sha, subject in item.commits)
        lines.extend(f'  edit {path!r}' for path in item.edits)
        if item.error:
            lines.append(f'  inspection failed: {item.error}')
    return '\n'.join(lines) + '\n' if items else ''


def due_table(home: Home, facts: list) -> str:
    """Waiting mail, including its sender thread after that sender has ended."""
    writers = sender_threads(facts)
    waiting = [f.letter for f in letter_owners(facts, main_snapshot(home)).values()
               if f.owner == "clock" and f.action == "wait"]
    lines = ["at · id · to · from · text"]
    for letter in sorted(waiting, key=lambda f: (f.data["at"], f.id)):
        sender = writers.get(letter.by.removeprefix("strand:"), letter.data.get("from", ""))
        first = str(letter.data.get("body") or "").split("\n", 1)[0]
        lines.append(f"{letter.data['at']} · {letter.id} · {thread_of(letter.data['to'])} · {sender} · {first}")
    return "\n".join(lines) + "\n"
