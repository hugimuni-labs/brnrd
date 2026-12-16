"""Providers on the claude harness: hidden until keyed, gauged against a stub endpoint."""

import json
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
    model, env = providers.body_env(providers.PROVIDERS["anthropic-api"], {"key": "env: K"}, "claude-haiku-5-5")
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


def test_api_credits_are_counted_from_this_providers_own_transcripts(tmp_path, monkeypatch):
    home = keyed(tmp_path, 'anthropic-api.key = "env: K"', "anthropic-api.budget_usd = 10")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    room = tmp_path / "rooms/s-ae66-test"
    (room / "self").mkdir(parents=True)
    providers._note_room(home, "anthropic-api", room)
    folder = Path(providers._rooms_file(home, "anthropic-api").read_text().strip())
    folder.mkdir(parents=True)
    now = datetime(2027, 1, 15, tzinfo=timezone.utc)

    def row(ident, at, out):
        return json.dumps({"type": "assistant", "timestamp": at, "message": {
            "id": ident, "model": "claude-sonnet-5-5", "usage": {"input_tokens": 0, "output_tokens": out}}})

    (folder / "a.jsonl").write_text("\n".join([
        row("m1", "2027-01-02T00:00:00Z", 1),
        row("m1", "2027-01-02T00:00:01Z", 200_000),  # the same request, finished
        row("old", "2026-12-30T00:00:00Z", 900_000),  # last month's credits
    ]) + "\n")
    os.utime(folder / "a.jsonl", (now.timestamp(), now.timestamp()))
    [(window, left, reset)] = providers.readings(home, "anthropic-api", now=now.timestamp())
    assert (window, round(left)) == ("month", 80)
    assert datetime.fromtimestamp(reset, timezone.utc) == datetime(2027, 2, 1, tzinfo=timezone.utc)


def test_price_uses_the_long_prompt_haiku_rate_and_the_hour_cache_rate():
    short = providers.price("claude-haiku-5-5", {"input_tokens": 1000})
    long = providers.price("claude-haiku-5-5", {"input_tokens": 200_000})
    assert (short, long) == pytest.approx((0.0001, 0.1))
    hour = providers.price("claude-opus-5-5", {"cache_creation_input_tokens": 1_000_000,
                                               "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}})
    assert hour == pytest.approx(8)
