"""Free Claude initialize metadata, refreshed away from snapshot rendering."""
import json
import os
import shutil
import subprocess
import selectors
import time
import tempfile
import threading

_cache = {}
_lock = threading.Lock()
_started = False
_attempts = {}


def identity():
    binary = shutil.which('claude')
    if not binary:
        return None
    try:
        stat = os.stat(binary)
        return (os.path.realpath(binary), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        return None


def read():
    with _lock:
        return dict(_cache.get(identity(), {}))


def probe(binary, timeout=3):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('BRNRD_', 'CLAUDE_CODE')) and k != 'CLAUDECODE'}
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.Popen([binary, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose', '--setting-sources', '', '--strict-mcp-config', '--no-session-persistence'], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            request = json.dumps({'type': 'control_request', 'request_id': '1', 'request': {'subtype': 'initialize'}}) + '\n'
            proc.stdin.write(request)
            proc.stdin.flush()
            deadline = time.monotonic() + timeout
            buffer = b""
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while time.monotonic() < deadline:
                    if not selector.select(max(0, deadline - time.monotonic())):
                        break
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        row = json.loads(line)
                        if row.get('type') == 'control_response':
                            models = row.get('response', {}).get('response', {}).get('models', [])
                            return {m['value']: m['resolvedModel'] for m in models if m.get('resolvedModel') and m.get('value')}
            return {}
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def refresh():
    key = identity()
    if not key:
        return
    with _lock:
        if key in _cache or time.monotonic() - _attempts.get(key, float("-inf")) < 3600:
            return
        _attempts[key] = time.monotonic()
    try:
        models = probe(key[0])
    except Exception:
        return
    if models and identity() == key:
        with _lock:
            _cache.clear()
            _cache[key] = models


def start():
    global _started
    if _started:
        return
    _started = True
    def work():
        while True:
            refresh()
            threading.Event().wait(60)
    threading.Thread(target=work, name='model-catalog', daemon=True).start()
