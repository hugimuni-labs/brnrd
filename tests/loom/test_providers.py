"""Providers on the claude harness: hidden until keyed, gauged against a stub endpoint."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from brr.loom.runtime import adapters, providers, router, usage
from brr.loom.runtime.config import ConfigError
from brr.loom.runtime.home import Home

ANSWERS = {
    "/go": {"usage": {
        "rolling": {"status": "ok", "percent": 40, "resetsAt": "2027-01-01T05:00:00Z"},
        "weekly": {"status": "ok", "percent": 25, "resetsAt": "2027-01-04T00:00:00Z"},
        "monthly": {"status": "ok", "percent": 10, "resetsAt": "2027-02-01T00:00:00Z"}}},
    "/router": {"data": {"limit": 10, "limit_remaining": 4, "usage_monthly": 6}},
    "/deep": {"is_available": True, "balance_infos": [{"currency": "USD", "total_balance": "5.00"}]},
}


@pytest.fixture
def stub():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers["Authorization"])
            body = json.dumps(ANSWERS.get(self.path, {})).encode()
            self.send_response(200 if self.path in ANSWERS else 404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()


def keyed(tmp_path, *lines):
    home = Home(tmp_path)
    path = tmp_path / "loom/providers.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines))
    return home


def test_a_provider_is_a_shell_only_once_its_key_is_named(tmp_path, monkeypatch):
    home = Home(tmp_path)
    assert not set(providers.PROVIDERS) & set(usage.shells(home))
    keyed(tmp_path, 'opencode-go.key = "env: GO_KEY"')
    monkeypatch.setattr("shutil.which", lambda name: "/bin/claude" if name == "claude" else None)
    assert set(providers.PROVIDERS) & set(usage.shells(home)) == {"opencode-go"}
    assert "opencode-go" in adapters.installed_shells(home)
    assert providers.harness("opencode-go") == "claude" and providers.harness("codex") == "codex"


def test_a_ranked_provider_without_a_key_is_not_installed(tmp_path, monkeypatch):
    home = Home(tmp_path)
    adapters.set_order(home, ["claude", "deepseek"])
    monkeypatch.setattr("shutil.which", lambda name: "/bin/claude" if name == "claude" else None)
    assert adapters.installed_shells(home) == ["claude"]
    assert not router._can_run(home, "deepseek")
    keyed(tmp_path, 'deepseek.key = "env: K"')
    assert adapters.installed_shells(home) == ["claude", "deepseek"]
    assert router._can_run(home, "deepseek")


def test_an_unknown_provider_key_is_refused(tmp_path):
    home = keyed(tmp_path, 'opencode-go.kye = "env: GO_KEY"')
    with pytest.raises(ConfigError, match="unknown key"):
        providers.settings(home, "opencode-go")


@pytest.mark.parametrize(("name", "path", "extra", "expected"), [
    ("opencode-go", "/go", [], [("session", 60), ("week", 75), ("month", 90)]),
    ("openrouter", "/router", [], [("budget", 40)]),
    ("deepseek", "/deep", ["deepseek.budget_usd = 20"], [("balance", 25)]),
])
def test_the_body_folder_reads_its_gauge_from_the_endpoint(tmp_path, monkeypatch, stub, name, path, extra, expected):
    url, seen = stub
    monkeypatch.setenv("STUB_KEY", "sk-stub")
    home = keyed(tmp_path, f'{name}.key = "env: STUB_KEY"', f'{name}.usage_url = "{url}{path}"',
                 *extra)
    target = tmp_path / "loom/usage" / f"{name}.json"
    usage._refresh(target, adapters.resolve(home, name) / "usage")
    reading = json.loads(target.read_text())
    assert [(w["name"], round(w["left_pct"])) for w in reading["windows"]] == expected, reading
    assert seen == ["Bearer sk-stub"]


def test_a_refused_reading_is_an_error_not_an_empty_tank(tmp_path, monkeypatch, stub):
    url, _ = stub
    monkeypatch.setenv("STUB_KEY", "sk-stub")
    home = keyed(tmp_path, 'opencode-go.key = "env: STUB_KEY"', f'opencode-go.usage_url = "{url}/absent"')
    target = tmp_path / "loom/usage/opencode-go.json"
    usage._refresh(target, adapters.resolve(home, "opencode-go") / "usage")
    reading = json.loads(target.read_text())
    assert reading["windows"] == [] and "404" in reading["error"]
    assert "sk-stub" not in target.read_text()


def test_a_subscription_token_never_reaches_another_endpoint(monkeypatch):
    monkeypatch.setenv("K", "sk-stub")
    model, env = providers.body_env(providers.PROVIDERS["opencode-go"], {"key": "env: K"}, "")
    assert model == "deepseek-v4.1-flash"
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "" and env["ANTHROPIC_API_KEY"] == ""
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-stub"
    assert env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == model
    direct = providers.Provider("direct", "claude-haiku-5-5")
    model, env = providers.body_env(direct, {"key": "env: K"}, "claude-haiku-5-5")
    assert (model, env["ANTHROPIC_API_KEY"], env["ANTHROPIC_BASE_URL"]) == ("claude-haiku-5-5", "sk-stub", "")


def test_launch_runs_the_claude_body_with_the_provider_environment(tmp_path, monkeypatch):
    keyed(tmp_path, 'openrouter.key = "env: K"')
    room = tmp_path / "rooms/s-ae66-test"
    (room / "self").mkdir(parents=True)
    monkeypatch.setenv("K", "sk-stub")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "subscription")
    for name in list(os.environ):
        if name.startswith("ANTHROPIC_"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(providers.sys, "argv", ["run", str(room), ""])
    ran = []
    monkeypatch.setattr(providers.os, "execv", lambda path, argv: ran.append((path, argv, dict(os.environ))))
    before = dict(os.environ)
    try:
        providers.launch("openrouter")
    finally:
        os.environ.clear()
        os.environ.update(before)
    [(path, argv, env)] = ran
    assert path.endswith("bodies/claude/run") and argv[1:] == [str(room), "z-ai/glm-5.3:free"]
    assert env["ANTHROPIC_BASE_URL"] == "https://openrouter.ai/api"
    assert env["ANTHROPIC_API_KEY"] == "" and "CLAUDE_CODE_OAUTH_TOKEN" not in env


def test_price_uses_the_long_prompt_haiku_rate_and_the_hour_cache_rate():
    short = providers.price("claude-haiku-5-5", {"input_tokens": 1000})
    long = providers.price("claude-haiku-5-5", {"input_tokens": 200_000})
    assert (short, long) == pytest.approx((0.0001, 0.1))
    hour = providers.price("claude-opus-5-5", {"cache_creation_input_tokens": 1_000_000,
                                               "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}})
    assert hour == pytest.approx(8)


WORD = "opencode-go (deepseek-v4.1-flash, Claude Code on OpenCode Go)"


def _menu_home(tmp_path, *lines):
    """A home with a default body, its preferences written, and the given providers.toml lines."""
    from brr.loom.runtime.adapters import prefer
    (tmp_path / "loom").mkdir(parents=True, exist_ok=True)
    home = Home(tmp_path)
    prefer(home, "default", "claude/opus")
    if lines:
        (tmp_path / "loom/providers.toml").write_text("".join(line + "\n" for line in lines))
    return home


def test_a_keyed_provider_is_in_every_body_menu_without_its_key(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from brr.loom.runtime import verbs_loom
    from brr.loom.runtime.loom import _wake_catalog, _wake_lines
    from brr.loom.runtime.snapshot import bodies

    from brr import runner_cores
    monkeypatch.setattr(runner_cores, "all_cores", lambda: {})
    monkeypatch.setattr(runner_cores, "probe_shell_models", lambda shell, **kwargs: ())
    monkeypatch.setenv("GO_SOURCE", "sk-secret-never-printed")
    home = _menu_home(tmp_path, 'opencode-go.key = "env: GO_SOURCE"')
    cores = {"claude": ["opus", "sonnet"]}
    found = adapters.home_body_menu(home, cores)
    # Every installed bundled body in bodies/order is listed, with its default core.
    assert found["choices"] == ["claude/opus", "agy", "claude/sonnet", "codex", "copilot", "grok",
                                "opencode", "opencode-go", "vibe"]
    assert found["words"]["opencode-go"] == WORD
    # The snapshot the board and ``runtime body`` read carries the same choice.
    doc = bodies(SimpleNamespace(home=home, cores=cores, config=SimpleNamespace(body="")))
    assert doc["choices"] == found["choices"] and doc["words"]["opencode-go"] == WORD
    line = adapters.menu_line(home, cores=cores)
    assert line == f"can run: claude/opus (default), agy, claude/sonnet, codex, copilot, grok, opencode, {WORD}, vibe"
    assert f"can run: claude/opus (default), agy, codex, copilot, grok, opencode, {WORD}, vibe" in \
        verbs_loom.body_lines(home, [], None)
    assert WORD in _wake_catalog(home, [], "work", ("claude", ""))
    assert any(f"wake opencode-go: {WORD}" in text
               for text in _wake_lines(home, [], "work", ("claude", ""), None))
    for written in (line, *verbs_loom.body_lines(home, [], None)):
        assert "GO_SOURCE" not in written and "sk-secret-never-printed" not in written
        assert "env:" not in written


def test_a_provider_without_a_key_is_not_in_any_body_menu(tmp_path):
    from brr.loom.runtime.loom import _wake_catalog, _wake_lines

    # A model alone does not make a provider runnable: its key must be named.
    home = _menu_home(tmp_path, 'opencode-go.model = "deepseek-v4.1-flash"')
    found = adapters.home_body_menu(home, {"claude": ["opus"]})
    assert "opencode-go" not in found["choices"] and "words" not in found
    assert "opencode-go" not in adapters.menu_line(home, cores={"claude": ["opus"]})
    assert "opencode-go" not in _wake_catalog(home, [], "work", ("claude", ""))
    assert not any("opencode-go" in text for text in _wake_lines(home, [], "work", ("claude", ""), None))


def test_send_and_molt_help_list_the_same_body_menu(tmp_path, capsys):
    from brr.loom.runtime import port, verbs_loom

    home = _menu_home(tmp_path, 'opencode-go.key = "env: GO_SOURCE"')
    room = home.root / "rooms/s-ae66-test"
    room.mkdir(parents=True)
    for verb in (verbs_loom._send, verbs_loom._molt):
        with pytest.raises(SystemExit) as stopped:
            verb(["--room", str(room), "--help"])
        assert stopped.value.code == 0
        assert WORD in " ".join(capsys.readouterr().out.split())
    with pytest.raises(port.PortError, match="shell or shell/core") as refused:
        port.write_reincarnate(room, "x", body="bad/")
    assert WORD in str(refused.value)


def test_send_without_help_does_not_read_the_body_menu(tmp_path, monkeypatch):
    from brr.loom.runtime import adapters, verbs_loom

    home = _menu_home(tmp_path, 'opencode-go.key = "env: GO_SOURCE"')
    room = home.root / "rooms/s-ae66-test"
    room.mkdir(parents=True)

    calls = []

    def boom(*args, **kwargs):
        # _menu_hint swallows exceptions, so record the call instead of raising.
        calls.append(args)

    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setattr(adapters, "menu_line", boom)
    # Both build the whole parser first; a send then stops on the missing --to.
    assert verbs_loom._send(["--room", str(room), "--body", "claude/opus"]) == 1
    with pytest.raises(SystemExit) as stopped:
        verbs_loom._molt(["--room", str(room), "--body", "claude/opus"])
    assert stopped.value.code == 2
    assert calls == []


def test_settings_read_providers_toml_once_per_tick(tmp_path, monkeypatch):
    """Every boundary asks each shell's settings; one tick reads the file once."""
    from brr.loom.runtime import config
    from brr.loom.runtime.tick_inputs import tick_inputs
    home = Home(tmp_path)
    path = home.root / "loom" / "providers.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    name = sorted(providers.PROVIDERS)[0]
    path.write_text(f'{name}.key = "k-1"\n')
    reads = []
    real = config.read_values
    monkeypatch.setattr(config, "read_values", lambda p: reads.append(p) or real(p))
    with tick_inputs():
        for _ in range(50):
            assert providers.settings(home, name) == {"key": "k-1"}
    assert len(reads) == 1
    path.write_text(f'{name}.key = "k-2"\n')
    with tick_inputs():
        assert providers.settings(home, name) == {"key": "k-2"}
    assert providers.settings(home, name) == {"key": "k-2"}
    assert len(reads) == 3
