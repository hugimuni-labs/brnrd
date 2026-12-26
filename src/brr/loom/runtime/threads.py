"""One derived view of threads, shared by the CLI and opener boundaries."""

import subprocess
import tempfile
import time
from datetime import datetime

from .adapters import body_label
from .home import Home, is_git, thread_of
from .ledger import LedgerView
from .lifecycle import CLOSED, main_snapshot, main_tree, progressed
from .owners import active_owners, letter_owners, thread_axes, unanswered_by_thread
from .project import cached_projection, fold, sender_threads
from .selfrepo import SelfError, _env_without_pin, git
from .tally import measured_run
from .tick_inputs import read_json, read_json_value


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

    On the tick each commit is a progress point. A start's worker has a
    deadline and spools the output so git cannot hold it past that deadline.
    """
    argv = ['git', '-c', 'core.quotepath=off', 'log', f'--format=@{fmt}', '--name-only', *how,
            tip, '--', _READMES_SPEC]
    from .start_deadline import remaining

    found, value = {}, ''

    def read(lines):
        nonlocal value
        for line in lines:
            line = line.rstrip('\n')
            if line.startswith('@'):
                value = line[1:]
                progressed()
            elif line:
                found.setdefault(line, value)

    with tempfile.TemporaryFile('w+') as errors:
        timeout = remaining()
        if timeout is None:
            with subprocess.Popen(argv, cwd=repo, env=_env_without_pin(), stdout=subprocess.PIPE,
                                  stderr=errors, text=True) as proc:
                read(proc.stdout)
            code = proc.returncode
        else:
            with tempfile.TemporaryFile('w+') as output:
                proc = subprocess.run(argv, cwd=repo, env=_env_without_pin(), stdout=output,
                                      stderr=errors, text=True, timeout=timeout)
                output.seek(0)
                read(output)
            code = proc.returncode
        if code:
            errors.seek(0)
            raise SelfError(f"git log ({repo}) -> {code}: {errors.read().strip()}")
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


def _seats(repo, blobs: set[str]) -> dict[str, str]:
    """Each seat file's text, in one git call: a call each was 7 s for 640 threads (2026-12-26)."""
    from .guards import _git_batch
    found = _git_batch(repo, sorted(blobs), measured_run, _env_without_pin()) if blobs else {}
    if missing := blobs - found.keys():
        raise SelfError(f"git cat-file --batch ({repo}): no blob {min(missing)}")
    return found


def _table_inputs(facts, main):
    """Ledger/main-only inputs; physical liveness, gauges and time stay outside."""
    state = fold(facts)
    ownership = letter_owners(facts, main)
    unanswered = unanswered_by_thread(facts, main)
    axes = thread_axes(facts, main, ownership)
    owed = {}
    debts = active_owners(facts, main) if isinstance(facts, LedgerView) else ownership.values()
    for fate in debts:
        if not fate.done and fate.owner in {'body', 'loom', 'opener'}:
            owed.setdefault(fate.thread, []).append(fate.letter)
    # Every fold (full, ledger view, compact shared state) fills activity, boundary
    # (last shown per strand) and the latest body.* per strand; no second walk.
    return state, ownership, axes, owed, state.activity, state.boundary, state.bodies, unanswered


def _jack_row(path, boundary, count, gen):
    from .jack import rest_reason

    def project(jack, stamp):
        recent = boundary
        if isinstance(jack, dict) and stamp is not None:
            recent = max(recent, stamp[0] / 1e9)
        else:
            jack = {}
        blocks, held_at = jack.get('stop_blocks'), jack.get('held_at')
        holding = not count or bool(blocks)
        rest = rest_reason(jack, gen) if holding and held_at else ''
        working = not holding and time.time() - recent <= 180
        # The idle age is refreshed by the normal render TTL.
        return (blocks, held_at, rest, working), (holding, working, recent, rest)

    return read_json_value(path, project)


def _main_rows(home: Home, tip, blobs, main, opened_by: str | None = None) -> list[tuple]:
    """``(thread, data, body choice, created, settled date)`` off main alone, kept per README and seat."""
    repo, versioned = home.root / 'self', tip is not None
    cached_main = _MAIN.get(repo) if versioned else None
    if cached_main is None or cached_main[0] != tip:
        candidates = ((thread, data) for thread, data in main.items()
                      if opened_by is None or (data.get('opened-by') or '—') == opened_by)
        snapshot = []
        if versioned:
            known = _ROWS.setdefault(repo, {})
            keys = [(thread, data, blobs[f'threads/{thread}/README.md'],
                     blobs.get(f'threads/{thread}/seat')) for thread, data in candidates]
            unread = [f'threads/{thread}/README.md' for thread, _, readme, seat in keys
                      if thread not in known or known[thread][0] != (readme, seat)]
            stamp_of, date_of = _history(repo, tip, unread)
            seats = _seats(repo, {seat for thread, _, readme, seat in keys
                                  if seat and (thread not in known or known[thread][0] != (readme, seat))})
            for thread, data, readme, seat in keys:
                progressed()
                key = (readme, seat)
                cached = known.get(thread)
                if cached is None or cached[0] != key:
                    path = f'threads/{thread}/README.md'
                    text = seats[seat] if seat else ''
                    created = float(stamp_of(path) or time.time())
                    date = (date_of(path) or '') if data['status'] in CLOSED else ''
                    cached = known[thread] = (key, (data, _body_choice(text), created, date))
                snapshot.append((thread, *cached[1]))
        else:
            for thread, data in candidates:
                progressed()
                seat_path = home.thread_dir(thread) / 'seat'
                text = seat_path.read_text() if seat_path.is_file() else ''
                path = home.thread_dir(thread) / 'README.md'
                snapshot.append((thread, data, _body_choice(text), path.stat().st_mtime, ''))
        if versioned and opened_by is None:
            _MAIN[repo] = (tip, snapshot)
            _ROWS[repo] = {thread: known[thread] for thread in main}
    else:
        snapshot = cached_main[1]
    return snapshot


def warm_main_rows(home: Home, opened_by: str | None = None) -> None:
    """Read main's history for the rows ``thread_table`` will want.

    It needs no ledger, and cold (after a reload) it is seconds of git for the
    inbox's children: the start worker does it, so the tick does not.
    """
    repo = home.root / 'self'
    if is_git(repo):
        tip, blobs = main_tree(repo)
        _main_rows(home, tip, blobs, main_snapshot(home, (tip, blobs)), opened_by)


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
    versioned = is_git(repo)
    # One read of main feeds both the axes and the rows: a thread opened
    # between two reads would have a row and no axes.
    tip, blobs = main_tree(repo) if versioned else (None, {})
    main = main_snapshot(home, (tip, blobs) if versioned else None)
    state, ownership, axes, owed, activity, boundary, pending, unanswered = cached_projection(
        facts, "thread-table", repr(main), lambda rows: _table_inputs(rows, main))
    snapshot = _main_rows(home, tip, blobs, main, opened_by)
    now, rows = time.time(), []
    from .wishes import told as fold_wishes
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
    for thread, data, choice, created, date in snapshot:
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
            holding, working, recent, rest = _jack_row(
                path, boundary.get(strand, 0), count, state.holder[thread][1])
            if holding:
                value = 'holding'
                from .usage import fuel
                if shell not in tanks:
                    tanks[shell] = fuel(home, shell) if shell else ''
                tank = tanks[shell]
                if tank:
                    value += ' ' + tank.removeprefix(f'fuel {shell} ')
            elif working:
                value = 'working'
            else:
                value = 'idle ' + _age(now - max(last, recent))
        else:
            count = len(axes[thread]['letters'])
            cause = axes[thread]['cause']
            value = 'idle ' + _age(now - last) if cause == 'idle' else cause
        plan = progress(told, thread)
        rows.append({'thread': thread, 'seat': seat, 'now': value, 'activity_at': max(last, created), 'owed': count, 'unanswered': len(unanswered.get(thread, ())),
                     'opened-by': data.get('opened-by') or '—', 'opened-for': why,
                     'plan': f"{plan['done']}/{plan['total']}" if plan else '—',
                     'status': data['status'], 'rest': rest, **{k: axes[thread][k] for k in ('owed-by', 'restart', 'control')},
                     'receipts': '; '.join(r.line() for r in shipped.get(thread, ())) or '—',
                     'prs': [card for r in shipped.get(thread, ()) if not r.merge_commit
                             and (card := pr_word(r.number, cards.get(f'{r.repo}#{r.number}'), now))],
                     'waits': parked.get(thread, ''),
                     'headline': _short((plan or {}).get('next') or '', 60)})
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
