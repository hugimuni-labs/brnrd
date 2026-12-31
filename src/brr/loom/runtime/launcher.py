"""Installed outside the checkout; stdlib only, including when brr cannot import.

The service manager retries failed starts. Before the fourth start we restore
last healthy HEAD. Counters are per checkout, shared by homes using that tree.
No supervisor process stays around: signals and service PIDs keep their meaning.
"""
from __future__ import annotations

import contextlib
import time
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from contextlib import contextmanager


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def save(path, data):
    temp = path.with_name(path.name + f'.{os.getpid()}')
    temp.write_text(json.dumps(data) + '\n')
    os.replace(temp, path)


def state_path(root):
    # Worktrees share a lock, but each checkout has its own HEAD and health.
    return (root / git(root, 'rev-parse', '--git-dir')).resolve() / 'brnrd-startup.json'


@contextmanager
def locked(root):
    common = (root / git(root, 'rev-parse', '--git-common-dir')).resolve()
    with (common / 'brnrd-update.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield state_path(root)


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


def dependencies(root, before, after):
    """Dependency/build metadata changed; install into this exact interpreter's prefix."""
    if before == after:
        return False
    names = git(root, 'diff', '--name-only', before, after, '--',
                'pyproject.toml', 'uv.lock', 'setup.py', 'setup.cfg', 'requirements*.txt')
    return bool(names)


def reinstall(root, python):
    """Caller holds the checkout lock. Leave a retry marker if installation dies."""
    path = state_path(root)
    state = read(path)
    state['reinstall'] = True
    save(path, state)
    uv = shutil.which('uv')
    command = ([uv, 'pip', 'install', '--python', str(python)] if uv else
               [str(python), '-m', 'pip', 'install'])
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    subprocess.run([*command, '--editable', str(root)], env=env, check=True, timeout=300)
    state['reinstall'] = False
    save(path, state)


def healthy():
    """Only the process launched by this guard may acknowledge its attempted HEAD."""
    root, attempted = os.environ.get('BRNRD_START_ROOT'), os.environ.get('BRNRD_START_HEAD')
    if not root or not attempted:
        return
    root = Path(root)
    with locked(root) as path:
        state = read(path)
        if (state.get('head') == attempted and state.get('pid') == os.getpid()
                and git(root, 'rev-parse', 'HEAD') == attempted):
            state['failures'] = 0
            # A hand repair can start, but its uncommitted contents are not HEAD.
            if not git(root, 'status', '--porcelain', '--untracked-files=no'):
                state['healthy'] = attempted
            save(path, state)
            return state.get('rollback')


def request_recovery(home, reason):
    """No brr imports, leases, ledger writes or network calls on the caller."""
    try:
        folder = Path(home) / 'loom' / 'recovery'
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (folder / 'lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            stamp = folder / 'requested.json'
            now = time.time()
            if stamp.exists() and 0 <= now - stamp.stat().st_mtime < 3600:
                return
            incident = dict(reason=reason, at=now)
            save(stamp, incident)
            print(f'brnrd: {reason}, recovery record in {folder}', file=sys.stderr)
            # A local opt-in survives a broken config or a failed package import.
            enabled = folder / 'codex'
            if not enabled.exists() or enabled.read_text().strip() != 'on':
                return
            root = os.environ.get('BRNRD_START_ROOT') or str(Path(__file__).resolve().parents[4])
            with (folder / 'session.log').open('ab') as log:
                subprocess.Popen([sys.executable, '-I', str(Path(__file__).resolve()),
                                  '--repair-copy', root, reason], cwd=folder,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True, close_fds=True,
                                 env={k: os.environ[k] for k in ('PATH', 'HOME', 'LANG', 'TMPDIR')
                                      if k in os.environ})
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'brnrd: recovery unavailable ({type(exc).__name__})', file=sys.stderr)


def repair_copy(root, reason):
    """One bounded coding session in an exported source snapshot, never a second inbox."""
    import tempfile
    import zipfile
    import signal

    with open('session.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        work = Path(tempfile.mkdtemp(prefix='attempt-', dir='.')).resolve()
        print(f'{reason}: {work.name}', flush=True)
        try:
            with tempfile.TemporaryFile() as archive:
                subprocess.run(['git', '-C', root, 'archive', '--format=zip', 'HEAD',
                                'src/brr/loom', 'tests/loom'], stdout=archive,
                               check=True, timeout=30)
                with zipfile.ZipFile(archive) as files:
                    files.extractall(work)
        except (OSError, subprocess.SubprocessError, zipfile.BadZipFile):
            print('Source export unavailable', flush=True)
        prompt = (
            f'Loom recovery incident: {reason}. Work only in this offline source snapshot. '
            'Diagnose the failing path. Implement a minimal repair and regression test here if '
            'the evidence supports it. Otherwise state exactly what evidence is missing. '
            'Never access other directories, credentials, accounts or live services. '
            'Do not start a daemon, take a lease or publish. Summarize evidence and changes.'
        )
        if not shutil.which('codex'):
            save(Path('finished.json'), dict(at=time.time(), attempt=work.name, exit=127))
            return 127
        proc = subprocess.Popen(['codex', 'exec', '--ignore-user-config', '--skip-git-repo-check',
                                 '--sandbox', 'workspace-write', '--output-last-message', 'report.md',
                                 '--', prompt], cwd=work, start_new_session=True)
        try:
            code = proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code = 124
        save(Path('finished.json'), dict(at=time.time(), attempt=work.name, exit=code))
        return code


def start(root, python, args):
    with locked(root) as path:
        state = read(path)
        head = git(root, 'rev-parse', 'HEAD')
        if state.get('head') != head:
            state.update(head=head, failures=0)
        if state.get('failures', 0) >= 3:
            good = state.get('healthy')
            if not good or good == head:
                print('brnrd: three starts failed; no different healthy commit to restore', file=sys.stderr)
            else:
                if git(root, 'status', '--porcelain', '--untracked-files=no'):
                    print('brnrd: three starts failed; checkout has uncommitted changes; '
                          'not reset; starting current tree', file=sys.stderr)
                else:
                    # A unique ref keeps every failed private commit reachable.
                    rescue = f'refs/brnrd/failed-start/{head}'
                    git(root, 'update-ref', rescue, head)
                    print(f'brnrd: three starts failed at {head}; restoring healthy {good}', file=sys.stderr)
                    changed = dependencies(root, head, good)
                    git(root, 'reset', '--keep', good)
                    # Save before installation: an interrupted reinstall must be retried.
                    state.update(head=good, failures=0, reinstall=changed or state.get('reinstall', False),
                                 rollback={'from': head, 'to': good, 'ref': rescue})
                    save(path, state)
                    head = good
        if state.get('failures', 0) >= 3 and '--home' in args[:-1]:
            os.environ['BRNRD_START_ROOT'] = str(root)
            request_recovery(args[args.index('--home') + 1], 'repeated startup failure')
        if state.get('reinstall'):
            try:
                reinstall(root, python)
            except Exception as exc:
                print(f'brnrd: dependency reinstall failed ({exc}); retry remains pending; '
                      'starting with installed dependencies', file=sys.stderr)
                state['reinstall'] = True
            else:
                state['reinstall'] = False
        state['pid'] = os.getpid()
        state['failures'] = state.get('failures', 0) + 1
        save(path, state)
        os.environ.update(BRNRD_START_ROOT=str(root), BRNRD_START_HEAD=head)
    os.execv(str(python), [str(python), '-I', '-m', 'brr', *args])


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--repair-copy':
        return repair_copy(sys.argv[2], sys.argv[3])
    layout = Path(__file__).resolve().parent
    python = layout / 'current' / 'bin' / 'python'
    args = sys.argv[1:]
    source = layout / 'launcher-source'
    try:
        if (
            args[:2] == ['runtime', 'loom']
            and (len(args) == 2 or args[2].startswith('--'))
            and not {'--help', '-h'}.intersection(args[2:])
            and source.exists()
        ):
            config = read(source)
            if (layout / 'current').resolve() == Path(config['prefix']).resolve():
                start(Path(config['source']), python, args)
        os.execv(str(python), [str(python), '-I', '-m', 'brr', *args])
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'brnrd launcher: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
