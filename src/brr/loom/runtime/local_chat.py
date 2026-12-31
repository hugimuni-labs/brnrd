"""Direct conversation on this machine. Installed beside the launcher, stdlib only.

No router, board, ledger, outbox, lease or imports from the installed package.
A turn belongs exclusively to this foreground process. Never replay it on reconnect.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

LIMIT = 16000
SYSTEM = (
    "You are brnrd in local conversation mode. Answer directly. You have only this "
    "conversation. You cannot see the shared inbox, send messages, queue work or act "
    "on files. Do not claim to have done so. The person may need help restoring the "
    "service. Separate observations from hypotheses. Never ask for secrets."
)


class Conversation:
    def __init__(self, engine):
        self.engine = engine
        self.history = []

    def answer(self, message):
        if not isinstance(message, str) or not message.strip() or len(message) > LIMIT:
            raise ValueError(f'Enter between 1 and {LIMIT} characters.')
        prompt = json.dumps(dict(previous=self.history, message=message), ensure_ascii=False)
        with tempfile.TemporaryDirectory(prefix='brnrd-local-') as folder:
            target = Path(folder) / 'answer'
            if self.engine == 'claude':
                args = ['claude', '-p', '--tools', '', '--strict-mcp-config', '--disable-slash-commands',
                        '--setting-sources', '', '--no-session-persistence', '--system-prompt', SYSTEM]
            else:
                args = ['codex', 'exec', '--ignore-user-config', '--ephemeral', '--sandbox', 'read-only',
                        '--skip-git-repo-check', '--disable', 'shell_tool', '--disable', 'unified_exec',
                        '--disable', 'apps', '--disable', 'plugins', '--disable', 'multi_agent',
                        '-c', 'web_search="disabled"', '--output-last-message', str(target), '-']
                prompt = SYSTEM + '\n' + prompt
            env = {k: os.environ[k] for k in ('HOME', 'PATH', 'LANG', 'TMPDIR', 'USER')
                   if k in os.environ}
            with subprocess.Popen(args, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, start_new_session=True) as proc:
                try:
                    output, _ = proc.communicate(prompt.encode(), timeout=120)
                except (KeyboardInterrupt, subprocess.TimeoutExpired):
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    raise
            if proc.returncode:
                raise ValueError(f'{self.engine} failed. Check sign-in and connectivity. Nothing queued.')
            if self.engine == 'codex':
                output = target.read_bytes()
            # Do not let terminal control sequences escape a model response.
            answer = ''.join(c for c in output.decode('utf-8', 'replace')
                             if c.isprintable() or c in '\n\t').strip()
            if not answer:
                raise ValueError('No answer returned. Nothing queued.')
        self.history.append(dict(question=message, answer=answer))
        while self.history and sum(len(turn['question']) + len(turn['answer'])
                                   for turn in self.history) > 32000:
            self.history.pop(0)
        return answer


class LocalChat:
    """One foreground turn per home. History is submitted explicitly by the tab."""
    def __init__(self):
        self.lock = threading.Lock()

    def reply(self, data):
        if not isinstance(data, dict) or data.get('engine') not in ('claude', 'codex'):
            raise ValueError('Choose Claude or Codex.')
        history = data.get('history', [])
        if not isinstance(history, list) or len(history) > 20 or any(
                not isinstance(turn, dict) or set(turn) != {'question', 'answer'}
                or not all(isinstance(s, str) for s in turn.values()) for turn in history):
            raise ValueError('Invalid conversation.')
        if not self.lock.acquire(blocking=False):
            raise ValueError('Another local turn is running. Nothing queued.')
        try:
            chat = Conversation(data['engine'])
            chat.history = history
            return {'answer': chat.answer(data.get('message'))}
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('Model unavailable or timed out. Nothing queued.') from None
        finally:
            self.lock.release()


def main(argv=None):
    parser = argparse.ArgumentParser(prog='brnrd local', description=__doc__)
    parser.add_argument('--engine', choices=['codex', 'claude'])
    args = parser.parse_args(argv)
    engines = [e for e in ('codex', 'claude') if shutil.which(e)]
    if not engines or args.engine and args.engine not in engines:
        parser.error('Install and sign in to Codex or Claude Code on this computer.')
    if not args.engine and len(engines) > 1:
        if not sys.stdin.isatty():
            parser.error('Choose --engine codex or --engine claude.')
        args.engine = input('Use codex or claude? ').strip()
        if args.engine not in engines:
            parser.error('Choose codex or claude.')
    chat = Conversation(args.engine or engines[0])
    print(f'brnrd · local chat via {chat.engine}. Uses your provider login and quota.\n'
          'No shared history or actions. Nothing queued. /exit to close.', file=sys.stderr)
    try:
        if not sys.stdin.isatty():
            print(chat.answer(sys.stdin.read(LIMIT + 1)))
            return 0
        while True:
            message = input('you › ')
            if message.strip() == '/exit':
                return 0
            if message.strip():
                print(chat.answer(message))
    except (KeyboardInterrupt, EOFError):
        return 0
    except (OSError, subprocess.TimeoutExpired):
        print('Local model command unavailable or timed out. Nothing queued.', file=sys.stderr)
        return 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
