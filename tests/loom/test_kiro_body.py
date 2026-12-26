"""Exercise the Kiro subprocess boundary with fixtures based on the CLI docs."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from brr.loom.runtime import adapters
from brr.loom.runtime.home import Home
from brr.loom.runtime.loom import _wake_body


RUN = Path(adapters.__file__).parent / "bodies" / "kiro" / "run"


def executable(path, script):
    path.write_text(f"#!{sys.executable}\n" + script)
    path.chmod(0o755)
    return path


# ``execute_bash`` is the name Kiro 3.14 sent in a live run on 2026-12-26; ``run_command`` is its documented id.
@pytest.mark.parametrize("native", ["execute_bash", "run_command"])
def test_kiro_pre_hook_turns_jack_denial_into_exit_two(tmp_path, native):
    jack = executable(tmp_path / "jack", """
import json
import sys

assert sys.argv[1:] == ["--event", "pre"]
event = json.load(sys.stdin)
assert event["tool_name"] == "Bash"
assert event["tool_input"] == {"command": "git push"}
print(json.dumps({"hookSpecificOutput": {
    "permissionDecision": "deny", "permissionDecisionReason": "guarded"
}}))
""")
    call = {"tool_name": native, "tool_input": {"command": "git push"}}
    result = subprocess.run(
        [sys.executable, RUN, "hook", "pre"], input=json.dumps(call),
        text=True, capture_output=True, env=dict(os.environ, BRNRD_JACK=str(jack)),
        check=False,
    )
    assert result.returncode == 2
    assert result.stderr.strip() == "guarded"


def test_kiro_wrapper_resumes_same_session_until_jack_allows_stop(tmp_path):
    (tmp_path / "tmp").mkdir()
    config = tmp_path / ".kiro/hooks/brnrd.json"
    config.parent.mkdir(parents=True)
    config.write_text("stale config from a killed wrapper")
    wake = tmp_path / "wake"
    wake.write_text("first wake")
    executable(tmp_path / "kiro-cli", """
import json
from pathlib import Path
import subprocess
import sys

resuming = "--resume-id" in sys.argv
assert sys.argv[sys.argv.index("--model") + 1] == "model-id"
assert sys.stdin.read() == ("next wake" if resuming else "first wake")
if resuming:
    assert sys.argv[sys.argv.index("--resume-id") + 1] == "same-session"
hooks = json.loads(Path(".kiro/hooks/brnrd.json").read_text())["hooks"]
stop = next(h for h in hooks if h["trigger"] == "Stop")
subprocess.run(stop["action"]["command"], shell=True, check=True,
               input=json.dumps({"session_id": "same-session"}), text=True)
if not resuming:
    print("Kiro CLI banner")
print(json.dumps({"type": "fixture"}))
""")
    jack = executable(tmp_path / "jack", """
import json
from pathlib import Path
import sys

assert sys.argv[1:] == ["--event", "stop"]
assert json.load(sys.stdin)["session_id"] == "same-session"
marker = Path(__file__).with_name("seen")
print(json.dumps({} if marker.exists() else {"decision": "block", "reason": "next wake"}))
marker.touch()
""")
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
               BRNRD_JACK=str(jack), BRNRD_WAKE=str(wake), BRNRD_CORE="")
    result = subprocess.run([sys.executable, RUN, tmp_path, "model-id"],
                            env=env, text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "Kiro CLI banner", '{"type": "fixture"}', '{"type": "fixture"}',
    ]
    assert not config.exists()

def test_draft_kiro_is_in_wake_refusals_only_when_its_cli_is_installed(tmp_path, monkeypatch):
    home = Home(tmp_path, "aaaa")
    assert "kiro" not in adapters.body_order(home)
    assert adapters.resolve(home, "kiro") == RUN.parent
    leased = ("claude", "opus")
    monkeypatch.setenv("PATH", str(tmp_path))
    refusal = ("wake", "missing", "")
    assert "kiro (any core it takes)" not in _wake_body(home, [], "inbox", leased, refusal)

    executable(tmp_path / "kiro-cli", "")
    assert "kiro (any core it takes)" in _wake_body(home, [], "inbox", leased, refusal)
    assert _wake_body(home, [], "inbox", leased, ("wake", "kiro", "")) == ("kiro", "", "")
    assert _wake_body(home, [], "inbox", leased, ("wake", "kiro", "model-id")) == (
        "kiro", "model-id", "",
    )
