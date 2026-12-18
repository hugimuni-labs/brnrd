"""Codex on a ChatGPT login refuses the model named core: not offered, refused at send."""

import json

import pytest

from test_wake import cli


def _codex_home(tmp_path, monkeypatch, mode):
    folder = tmp_path / "codex"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"auth_mode": mode}
    if mode == "chatgpt":
        data.update({"OPENAI_API_KEY": None, "tokens": {"id_token": "i", "access_token": "a",
                                                        "refresh_token": "r", "account_id": "x"}})
    else:
        data["OPENAI_API_KEY"] = "sk-test"
    (folder / "auth.json").write_text(json.dumps(data))
    monkeypatch.setenv("CODEX_HOME", str(folder))
    return folder


def test_on_a_chatgpt_login_codex_core_is_not_offered_and_other_choices_stay(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters
    from brr.loom.runtime.home import Home
    _codex_home(tmp_path, monkeypatch, "chatgpt")
    home = Home(tmp_path / "home")
    found = adapters.home_body_menu(home, {"codex": ["core", "gpt-6.1-sol"], "claude": ["opus"]})
    assert "codex/core" not in found["choices"]
    assert "codex/gpt-6.1-sol" in found["choices"] and "claude/opus" in found["choices"]
    assert "ChatGPT login" in adapters.core_refusal("codex", "core")
    assert adapters.core_refusal("codex", "gpt-6.1-sol") == ""
    assert adapters.core_refusal("claude", "core") == ""


def test_on_an_api_key_login_codex_core_is_kept(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters
    from brr.loom.runtime.home import Home
    _codex_home(tmp_path, monkeypatch, "apikey")
    home = Home(tmp_path / "home")
    found = adapters.home_body_menu(home, {"codex": ["core"]})
    assert "codex/core" in found["choices"]
    assert adapters.core_refusal("codex", "core") == ""


def test_send_refuses_codex_core_on_a_chatgpt_login_and_opens_another_codex_choice(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append
    from brr.loom.runtime.selfrepo import init_self, room
    from _step import home_with_install, write_thread

    codex = _codex_home(tmp_path, monkeypatch, "chatgpt")
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "opener", "Opener", "opener", wait="0")
    home = home_with_install(root, "aaaa")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "opener", "strand": "s-aaaa-test", "gen": 1, "install": "aaaa",
        "router_gen": 1, "shell": "fake", "core": "fake", "repos": []}))
    seat = room(root, "s-aaaa-test").parent
    env = {"CODEX_HOME": str(codex)}
    refused = cli(["send", "--room", str(seat), "--to", "thread:new-work", "--wish", "new:New work",
                   "--repo", "none", "--body", "codex/core", "New work"], env=env)
    assert refused.returncode == 1
    assert "Codex on a ChatGPT login refuses the model 'core'" in refused.stderr
    assert not (root / "self/threads/new-work/README.md").exists()
    other = cli(["send", "--room", str(seat), "--to", "thread:other-work", "--wish", "new:Other work",
                 "--repo", "none", "--body", "codex/gpt-6.1-sol", "Other work"], env=env)
    assert other.returncode == 0, other.stderr
    assert (root / "self/threads/other-work/seat").read_text() == "body: codex/gpt-6.1-sol\nrepo: none\n"


def test_a_seat_already_on_codex_core_is_refused_at_seat_read_on_a_chatgpt_login(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters
    from brr.loom.runtime.home import Home
    _codex_home(tmp_path, monkeypatch, "chatgpt")
    home = Home(tmp_path / "home")
    seat = "body: codex/core\nrepo: none\n"
    with pytest.raises(ValueError, match=r"seat body 'codex/core'.*threads/work/seat"):
        adapters.resolve_seat(home, [], "work", default=("fake", "haiku"), text=seat)


def test_a_seat_on_another_codex_core_resolves_and_an_api_key_login_keeps_codex_core(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters
    from brr.loom.runtime.home import Home
    _codex_home(tmp_path, monkeypatch, "chatgpt")
    home = Home(tmp_path / "home")
    got = adapters.resolve_seat(home, [], "work", default=("fake", "haiku"),
                                text="body: codex/gpt-6.1-sol\nrepo: none\n")
    assert got[:2] == ("codex", "gpt-6.1-sol")
    _codex_home(tmp_path, monkeypatch, "apikey")
    got = adapters.resolve_seat(home, [], "work", default=("fake", "haiku"),
                                text="body: codex/core\nrepo: none\n")
    assert got[:2] == ("codex", "core")
