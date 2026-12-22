"""Menu aliases require evidence from the installed CLI version."""
from brr.daemon2.facts import Fact
from brr.loom.runtime import adapters
from brr.loom.runtime.home import Home


import pytest

@pytest.fixture(autouse=True)
def no_live_catalog(monkeypatch):
    monkeypatch.setattr('brr.loom.runtime.modelcatalog.read', lambda: {})


def test_menu_does_not_reuse_alias_evidence_after_cli_upgrade(tmp_path, monkeypatch):
    from brr import runner_cores
    monkeypatch.setattr(runner_cores, 'shell_version', lambda shell: '2.1.355')
    facts = [Fact(kind='seat.model', by='test', id='model', data={
        'shell': 'claude', 'core': 'opus', 'model': 'claude-opus-5-5',
        'cli_version': '2.1.353'})]
    menu = adapters.home_body_menu(Home(tmp_path), {'claude': ['opus']}, facts=facts)
    assert menu.get('models', {}).get('claude/opus') is None


def test_menu_uses_version_matched_evidence_and_keeps_selection(tmp_path, monkeypatch):
    from brr import runner_cores
    monkeypatch.setattr(runner_cores, 'shell_version', lambda shell: '2.1.355')
    facts = [Fact(kind='seat.model', by='test', id='model', data={
        'shell': 'claude', 'core': 'opus', 'model': 'claude-opus-5-6',
        'cli_version': '2.1.355'})]
    menu = adapters.home_body_menu(Home(tmp_path), {'claude': ['opus']}, facts=facts)
    assert menu['models']['claude/opus'] == 'claude-opus-5-6'
    assert 'claude/opus' in menu['choices']


def test_menu_unknown_alias_has_no_invented_version(tmp_path):
    menu = adapters.home_body_menu(Home(tmp_path), {'claude': ['opus']}, facts=[])
    assert menu.get('models', {}).get('claude/opus') is None


def test_menu_detects_cli_replaced_at_same_path(tmp_path, monkeypatch):
    from brr import runner_cores
    binary = tmp_path / 'claude'
    binary.write_text('#!/bin/sh\necho 2.1.353\n')
    binary.chmod(0o755)
    monkeypatch.setattr(runner_cores.shutil, 'which', lambda _: str(binary))
    runner_cores.shell_version.cache_clear()
    facts = [Fact(kind='seat.model', by='test', id='model', data={
        'shell': 'claude', 'core': 'opus', 'model': 'claude-opus-5-5',
        'cli_version': '2.1.353'})]
    home = Home(tmp_path / 'home')
    assert adapters.home_body_menu(home, {'claude': ['opus']}, facts=facts)['models']['claude/opus'] == 'claude-opus-5-5'
    binary.write_text('#!/bin/sh\necho 2.1.355\n# upgraded\n')
    assert adapters.home_body_menu(home, {'claude': ['opus']}, facts=facts).get('models', {}).get('claude/opus') is None


def test_single_number_model_ids_are_exact(tmp_path):
    for shell, core in [('codex', 'gpt-6-sol'), ('codex', 'gpt-6-luna'), ('codex', 'gpt-6-astra'), ('codex', 'kimi-k3'), ('codex', 'deepseek-v4'), ('codex', 'gemini-3-pro')]:
        menu = adapters.home_body_menu(Home(tmp_path), {shell: [core]}, facts=[])
        assert menu['models'][f'{shell}/{core}'] == core


def test_board_unavailable_inventory_does_not_expand_runnable_choices(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters, 'resolve', lambda *args: '/bin/sh')
    monkeypatch.setattr(adapters, 'unproven_cores', lambda facts: {('claude', 'failed-model')})
    monkeypatch.setattr(adapters, 'core_refusal', lambda shell, core: 'not signed in' if core == 'refused-model' else '')
    home = Home(tmp_path)
    cores = {'claude': ['failed-model', 'refused-model']}
    board = adapters.home_body_menu(home, cores, facts=[], include_unavailable=True)
    assert 'claude/failed-model' not in board.get('choices', [])
    assert 'claude/refused-model' not in board.get('choices', [])
    assert board['unavailable']['claude/failed-model'] == 'failed when last tried'
    assert board['unavailable']['claude/refused-model'] == 'not available on this login'
    cli = adapters.home_body_menu(home, cores, facts=[])
    assert 'unavailable' not in cli
    assert 'claude/failed-model' not in cli.get('choices', [])
    assert 'claude/refused-model' not in cli.get('choices', [])


def test_board_short_reasons_through_real_refusal_and_resolve(tmp_path, monkeypatch):
    monkeypatch.setattr(adapters, 'codex_login', lambda: 'chatgpt')
    menu = adapters.home_body_menu(Home(tmp_path), {'codex': ['core'], 'missing-harness-test': ['model']}, facts=[], include_unavailable=True)
    assert menu['unavailable']['codex/core'] == 'not available on this login'
    assert menu['unavailable']['missing-harness-test/model'] == 'not set up on this computer'
    assert 'refuses the model' in adapters.core_refusal('codex', 'core')
