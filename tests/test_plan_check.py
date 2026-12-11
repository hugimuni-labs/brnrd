import json
import sys
import time

import pytest

from brr.cli import main


def _provider(directory, name, body):
    path = directory / name
    path.write_text(f"#!{sys.executable}\n" + body)
    path.chmod(0o700)


def _tree(root):
    return {path.relative_to(root): path.read_bytes() if path.is_file() else None
            for path in root.rglob("*")}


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


_RESIDENT_LINE = (
    "A brnrd resident spends quota that would lapse on work you have queued: https://brnrd.dev"
)


@pytest.fixture
def codex_reply(tmp_path, monkeypatch, _no_codex_app_server_probe):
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

    def reply(result):
        (tmp_path / "quota.json").write_text(json.dumps({"id": 2, "result": result}))

    return home, reply


@pytest.mark.parametrize(("used", "remaining_minutes", "length_minutes", "expected", "pitch"), [
    (20, 2 * 1440, 10080, "At this week's pace about 72% lapses unused.", True),
    (20, 0.98 * 10080, 10080, "80% could lapse if usage stops.", False),
    (90, 2 * 1440, 10080, "At this week's pace about 0% lapses unused.", False),
    (20, None, 10080, "80% could lapse if usage stops.", False),
    (20, 2 * 1440, None, "80% could lapse if usage stops.", False),
    (20, 30, 300, "At this session's pace about 78% lapses unused.", False),
])
def test_first_run_projection_and_pitch(codex_reply, capsys, used, remaining_minutes,
                                        length_minutes, expected, pitch):
    home, reply = codex_reply
    resets_at = None if remaining_minutes is None else time.time() + remaining_minutes * 60
    reply({"rateLimits": {"secondary": {
        "usedPercent": used, "windowDurationMins": length_minutes, "resetsAt": resets_at,
    }}})

    before = _tree(home)
    main(["plan-check"])
    output = capsys.readouterr().out
    assert "Claude Code: not installed." in output
    assert expected in output
    assert output.endswith(f"\n\n{_RESIDENT_LINE}\n") if pitch else _RESIDENT_LINE not in output
    assert _tree(home) == before


def test_null_app_server_result(codex_reply, capsys):
    _, reply = codex_reply
    reply(None)
    main(["plan-check"])
    assert "Codex: quota unavailable" in capsys.readouterr().out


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
