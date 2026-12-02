import json
import sys
import time

from brr.cli import main


def _provider(directory, name, body):
    path = directory / name
    path.write_text(f"#!{sys.executable}\n" + body)
    path.chmod(0o700)


def _tree(root):
    return {path.relative_to(root): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*")
            if path.relative_to(root).parts[0] != "cache"}


def _isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "cache"))
    monkeypatch.setenv("PATH", str(binaries))
    for key in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    return home, binaries


def test_empty_home_skips_onboarding(tmp_path, monkeypatch, capsys):
    home, binaries = _isolated(tmp_path, monkeypatch)
    onboarding = "from pathlib import Path\n(Path.home() / '.claude.json').touch()\n"
    _provider(binaries, "claude", onboarding)
    _provider(binaries, "codex", "from pathlib import Path\n(Path.home() / '.codex').mkdir()\n")
    main(["plan-check"])
    assert capsys.readouterr().out.splitlines() == [
        f"Claude Code: no saved sign-in found in {home / '.claude'}. "
        "Run claude once and sign in, then try again.",
        f"Codex: no saved sign-in found in {home / '.codex'}. "
        "Run codex once and sign in, then try again.",
    ]
    assert list(home.iterdir()) == []


def test_codex_api_key_has_no_plan_quota(tmp_path, monkeypatch, capsys):
    home, binaries = _isolated(tmp_path, monkeypatch)
    config = home / "custom-codex"
    config.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(config))
    (config / "auth.json").write_text('{"OPENAI_API_KEY":"fake"}')
    _provider(binaries, "codex", "from pathlib import Path\nPath('invoked').touch()\n")

    main(["plan-check"])

    assert "Codex: API key sign-in has no plan quota to read." in capsys.readouterr().out
    assert not (tmp_path / "invoked").exists()


def _codex_sign_in(home):
    auth = home / ".codex" / "auth.json"
    auth.parent.mkdir()
    auth.write_text('{"tokens":{"access_token":"fake","refresh_token":"fake"}}')


def test_cache_only_and_estimate_from_same_window(
    tmp_path, monkeypatch, capsys, _no_codex_app_server_probe,
):
    from brr import codex_usage

    monkeypatch.setattr(codex_usage, "probe_rate_limits", _no_codex_app_server_probe)
    home, binaries = _isolated(tmp_path, monkeypatch)
    _codex_sign_in(home)
    _provider(binaries, "codex", """
import sys
import json
assert sys.argv[1:] == ["app-server"]
for expected in ("initialize", "initialized", "account/rateLimits/read"):
    assert json.loads(sys.stdin.readline())["method"] == expected
print(open("quota.json").read(), flush=True)
sys.stdin.read()
""")
    at = int(time.time())
    reset = at + 7200

    def quota(used, resets_at=reset):
        (tmp_path / "quota.json").write_text(json.dumps({
            "id": 2, "result": {"rateLimits": {"secondary": {
                "usedPercent": used, "windowDurationMins": 10080, "resetsAt": resets_at,
            }}},
        }))

    before = _tree(home)
    quota(20)
    main(["plan-check"])
    first = capsys.readouterr().out
    assert "Claude Code: not installed." in first
    assert "80% left" in first
    assert "80% could lapse if usage stops" in first
    cache = home / "cache"
    sample, = cache.rglob("*.json")
    previous = json.loads(sample.read_text())
    previous["at"] = previous["windows"][0]["at"] = at - 3600
    sample.write_text(json.dumps(previous))

    quota(30, reset + 1)
    main(["plan-check"])
    assert "about 50% could lapse at the measured pace" in capsys.readouterr().out

    quota(2, reset + 7 * 86400)
    main(["plan-check"])
    rolled_over = capsys.readouterr().out
    assert "98% could lapse if usage stops" in rolled_over
    assert "measured pace" not in rolled_over
    assert _tree(home) == before


def test_silent_app_server_times_out(
    tmp_path, monkeypatch, capsys, _no_codex_app_server_probe,
):
    home, binaries = _isolated(tmp_path, monkeypatch)
    _codex_sign_in(home)
    _provider(binaries, "codex", """
import sys
import time
from pathlib import Path
assert sys.argv[1:] == ["app-server"]
Path("app-server-started").touch()
time.sleep(20)
""")
    from brr import codex_usage

    monkeypatch.setattr(codex_usage, "probe_rate_limits",
                        lambda **kw: _no_codex_app_server_probe(timeout_seconds=0.1, **kw))
    started = time.monotonic()
    main(["plan-check"])
    assert (tmp_path / "app-server-started").exists()
    assert time.monotonic() - started < 5
    assert "Codex: quota unavailable" in capsys.readouterr().out
