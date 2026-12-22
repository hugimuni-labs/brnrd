import sys
import time
from brr.loom.runtime import modelcatalog


def binary(tmp_path, text):
    path = tmp_path / 'claude'
    path.write_text(f'#!{sys.executable}\n' + text)
    path.chmod(0o755)
    return str(path)


def test_initialize_without_prompt(tmp_path):
    path = binary(tmp_path, '''import json,sys,os
request=json.loads(sys.stdin.readline())
assert request['request']['subtype']=='initialize'
assert not any(k.startswith('BRNRD_') for k in os.environ)
print(json.dumps({'type':'control_response','response':{'response':{'models':[{'value':'opus','resolvedModel':'claude-opus-5-6'}]}}}),flush=True)
import time;time.sleep(30)
''')
    assert modelcatalog.probe(path) == {'opus':'claude-opus-5-6'}


def test_hung_initialize_is_bounded(tmp_path):
    path = binary(tmp_path, 'import time;time.sleep(30)\n')
    before = time.monotonic()
    assert modelcatalog.probe(path, timeout=.1) == {}
    assert time.monotonic() - before < 2


def test_failed_refresh_backs_off_until_binary_changes(monkeypatch):
    modelcatalog._cache.clear()
    modelcatalog._attempts.clear()
    key = ['first']
    calls = []
    monkeypatch.setattr(modelcatalog, 'identity', lambda: tuple(key))
    def fail(binary):
        calls.append(binary)
        raise AttributeError('odd metadata')
    monkeypatch.setattr(modelcatalog, 'probe', fail)
    modelcatalog.refresh()
    modelcatalog.refresh()
    assert calls == ['first']
    key[:] = ['second']
    modelcatalog.refresh()
    assert calls == ['first', 'second']
    modelcatalog._attempts[('second',)] -= 3601
    modelcatalog.refresh()
    assert calls == ['first', 'second', 'second']


def test_catalog_reads_only_matching_binary_and_reuses_success(monkeypatch):
    modelcatalog._cache.clear()
    modelcatalog._attempts.clear()
    key = ['first']
    calls = []
    monkeypatch.setattr(modelcatalog, 'identity', lambda: tuple(key))
    def answer(binary):
        calls.append(binary)
        return {'opus': binary}
    monkeypatch.setattr(modelcatalog, 'probe', answer)
    modelcatalog.refresh()
    modelcatalog.refresh()
    assert modelcatalog.read() == {'opus': 'first'}
    assert calls == ['first']
    key[:] = ['second']
    assert modelcatalog.read() == {}
    modelcatalog.refresh()
    assert modelcatalog.read() == {'opus': 'second'}
