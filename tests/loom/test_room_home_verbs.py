"""Body-facing verbs use their room even without an environment home."""
from types import SimpleNamespace

import pytest

from brr.loom.runtime import check, library, own_code, verbs_self


@pytest.mark.parametrize('verb', ['init', 'lib-list', 'lib-commit', 'check'])
def test_verbs_find_room_home_without_default(tmp_path, monkeypatch, verb):
    home = tmp_path / 'actual-home'
    room = home / 'rooms' / 's-test'
    room.mkdir(parents=True)
    empty = tmp_path / 'empty-user'
    empty.mkdir()
    monkeypatch.setenv('HOME', str(empty))
    monkeypatch.setenv('BRNRD_ROOM', str(room))
    monkeypatch.delenv('BRNRD_HOME', raising=False)
    seen = []

    def entries(found):
        seen.append(found.root)
        return [SimpleNamespace(name='kept', kind='kept', here=lambda machine: True,
                                path=str(tmp_path / 'kept'))], []

    monkeypatch.setattr(library, 'entries', entries)
    monkeypatch.setattr(library, 'line', lambda *args: 'kept')
    monkeypatch.setattr(library, 'commit', lambda *args: 'a' * 40)
    monkeypatch.setattr(library, 'own_head', lambda *args: None)
    monkeypatch.setattr(own_code, 'lines', lambda *args, **kwargs: [])
    monkeypatch.setattr(own_code, 'app_check', lambda *args: None)

    def init(found, **kwargs):
        seen.append(found)
        return 'initialized'

    monkeypatch.setattr(verbs_self, 'init_self', init)
    monkeypatch.setattr(check, 'read_facts', lambda found: (seen.append(found.root), [])[1])
    from brr.loom.runtime import lifecycle
    monkeypatch.setattr(lifecycle, 'main_snapshot', lambda found: {})
    if verb == 'init':
        result = verbs_self.cmd_init([])
    elif verb == 'lib-list':
        result = verbs_self.cmd_lib(['list'])
    elif verb == 'lib-commit':
        result = verbs_self.cmd_lib(['commit', 'kept', 'file', '-m', 'test'])
    else:
        result = check.run([])
    assert result == 0
    assert seen == [home]
