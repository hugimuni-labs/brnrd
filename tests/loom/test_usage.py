"""Failed gauges do not impose a collector timeout on every start."""

import json
import os
import sys
from pathlib import Path

import pytest

from brr.loom.runtime import usage
from brr.loom.runtime.home import Home


def test_failed_gauge_is_cached_across_exits_until_its_ttl(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = tmp_path / "loom/usage/claude.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"at": 100, "windows": []}))
    monkeypatch.setattr(usage.time, "time", lambda: 200)
    calls = []

    class Refresh:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            calls.append(self.args)
            usage._REFRESHING.discard(self.args[0])

    monkeypatch.setattr(usage.threading, "Thread", Refresh)
    for exit_at in (110, 150, 199):
        assert usage.reading(home, "claude", after=exit_at) == {"at": 100, "windows": []}
    assert not calls
    monkeypatch.setattr(usage.time, "time", lambda: 401)
    assert usage.reading(home, "claude", after=199) is None
    assert len(calls) == 1


def test_known_fuel_still_refreshes_after_an_exit(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = tmp_path / "loom/usage/claude.json"
    path.parent.mkdir(parents=True)
    value = {"at": 100, "windows": [{"name": "session", "left_pct": 90}]}
    path.write_text(json.dumps(value))
    monkeypatch.setattr(usage.time, "time", lambda: 200)
    assert usage.reading(home, "claude", after=99) == value
    # Keep the asynchronous refresh pending so this test opens no real shell.
    usage._REFRESHING.add(path)
    try:
        assert usage.reading(home, "claude", after=110) is None
    finally:
        usage._REFRESHING.discard(path)


@pytest.mark.parametrize(("shell", "reading_file", "expected"), [
    ("codex", "codex_rate_limits_2026_10_12.json", "fuel codex session 33% week 58%"),
    ("grok", "grok_usage_screen_2026_10_12.txt", "fuel grok week 100%"),
])
def test_recorded_shell_reading_reaches_a_body_boundary(tmp_path, monkeypatch, shell, reading_file, expected):
    """Actual body-folder readers parse real captures on the live loom path."""
    from connector_support import install_fake
    from brr.loom.runtime.ledger import inject_letter
    from brr.loom.runtime.selfrepo import git
    from _step import Loom, wait_until, write_thread

    root = tmp_path / "home"
    write_thread(root, "gauge", "Gauge proof", "", wait="0")
    (root / "self/threads/gauge/seat").write_text(f"body: {shell}/proof\n")
    git(root / "self", "add", "threads")
    git(root / "self", "commit", "-m", "Choose the recorded gauge body.")
    folder = root / "loom/bodies" / shell
    folder.mkdir(parents=True)
    bundled = Path(usage.__file__).parent / "bodies" / shell / "usage"
    fixture = Path(__file__).parents[1] / "fixtures" / reading_file
    # Substitute only the account I/O. The bundled script, parser, async
    # collection, start gate, jack and rendered boundary all run unchanged.
    probe = (
        "from brr import codex_usage as reader\n"
        f"reader.probe_rate_limits = lambda **kw: reader.parse_rate_limits(json.loads(Path({str(fixture)!r}).read_text()))\n"
        if shell == "codex" else
        "from brr import grok_usage as reader\n"
        f"reader.capture_levels = lambda **kw: reader.parse_usage_text(Path({str(fixture)!r}).read_bytes())\n"
    )
    script = folder / "usage"
    script.write_text(f"#!{sys.executable}\nimport json, runpy\nfrom pathlib import Path\n" + probe
                      + f"runpy.run_path({str(bundled)!r}, run_name='__main__')\n")
    script.chmod(0o755)
    (folder / "jack").write_text("hand\n")
    run = folder / "run"
    run.write_text(f'''#!{sys.executable}
import sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
view = ctx.jack("start")
for letter in view.letters:
    ctx.send("channel:fake", view.raw, re=letter.id)
''')
    run.chmod(0o755)
    received = []
    install_fake(monkeypatch, lambda text: received.append(text))
    inject_letter(root, to="thread:gauge", body="Show your fuel.")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: received, 12, loom.dump)
        assert expected in received[0]
    finally:
        loom.halt()
    assert not loom.errors


def test_repeated_timed_out_probes_kill_the_whole_group(tmp_path, monkeypatch):
    import os
    import subprocess
    import time
    import threading

    home = Home(tmp_path)
    folder = tmp_path / 'loom/bodies/stuck'
    folder.mkdir(parents=True)
    (folder / 'run').touch()
    script = folder / 'usage'
    script.write_text(f'#!{sys.executable}\nimport time\ntime.sleep(60)\n')
    script.chmod(0o755)
    real_communicate = subprocess.Popen.communicate
    real_popen = subprocess.Popen
    processes = []
    def launch(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        processes.append(proc)
        return proc
    monkeypatch.setattr(subprocess, 'Popen', launch)
    timeouts = []
    def fast_timeout(proc, *args, **kwargs):
        timeouts.append(kwargs['timeout'])
        return real_communicate(proc, timeout=.1)
    monkeypatch.setattr(real_popen, 'communicate', fast_timeout)
    path = (tmp_path / 'loom/usage/stuck.json').resolve()
    for _ in range(3):
        assert usage.reading(home, 'stuck') is None
        deadline = time.monotonic() + 30
        while path in usage._REFRESHING and time.monotonic() < deadline:
            threading.Event().wait(.01)
        assert path not in usage._REFRESHING
        assert json.loads(path.read_text())['windows'] == []
        pid = processes[-1].pid
        assert processes[-1].returncode == -9
        with pytest.raises(ProcessLookupError):
            os.killpg(pid, 0)
        path.unlink()  # next clock cycle has an expired cache
        path.with_suffix(".lock").write_text("0")
    assert timeouts == [15, 15, 15]


def test_attention_prints_each_shell_with_fuel(tmp_path, capsys):
    import time
    from brr.loom.runtime.verbs_loom import _attention
    home = Home(tmp_path)
    for shell in usage.shells(home):
        path = tmp_path / 'loom/usage' / f'{shell}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'at': time.time(), 'windows': [
            {'name': 'week', 'left_pct': 42}]}))
    assert _attention(['--home', str(tmp_path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f'fuel {shell} week 42%' for shell in usage.shells(home)]


def test_a_reading_from_before_its_window_reset_is_not_fuel(tmp_path, monkeypatch):
    # 2026-10-16: at 20:50 the session window reset, the gauge still held the
    # 2% read at 20:48, and the loom parked the body for another 15 minutes.
    from datetime import datetime, timezone
    home = Home(tmp_path)
    path = tmp_path / "loom/usage/claude.json"
    path.parent.mkdir(parents=True)
    reset = datetime.fromtimestamp(150, timezone.utc).isoformat()
    path.write_text(json.dumps({"at": 100, "windows": [
        {"name": "session", "left_pct": 2, "resets_at": reset}]}))
    usage._REFRESHING.add(path)
    try:
        monkeypatch.setattr(usage.time, "time", lambda: 140)
        assert usage.reading(home, "claude")["windows"][0]["left_pct"] == 2
        monkeypatch.setattr(usage.time, "time", lambda: 160)
        assert usage.reading(home, "claude") is None
        assert usage.dry_until(home, "claude") is None
    finally:
        usage._REFRESHING.discard(path)


def test_run_refreshes_every_usage_script_even_without_a_seated_body(tmp_path, monkeypatch):
    """Drive the periodic caller, including shells used outside the loom."""
    import threading
    from brr.loom.runtime import loom
    from _step import write_thread

    root = tmp_path / "home"
    write_thread(root, "sweep", "Sweep", "", wait="0")
    home = Home(root)
    expected = set(usage.shells(home))
    assert {"claude", "codex", "grok", "vibe"} <= expected
    # No bodies need these shells. A custom shell with a script must be swept too.
    from brr.loom.runtime.adapters import resolve
    folder = root / "loom/bodies/extra"
    folder.mkdir(parents=True)
    (folder / "run").write_text("#!/bin/sh\nexit 0\n")
    (folder / "usage").write_text("#!/bin/sh\nexit 1\n")
    assert resolve(home, "extra") == folder
    expected.add("extra")
    seen = []
    stop = threading.Event()
    monkeypatch.setattr(usage, "reading", lambda home, shell: seen.append(shell))
    monkeypatch.setattr(loom, "tick_once", lambda *args: stop.set())
    loom.run(root, tick=.01, stop=stop)
    assert set(seen) == expected
    assert len(seen) == len(expected)


def test_grok_expired_error_survives_actual_collector_and_attempt_floor(tmp_path, monkeypatch):
    """The real usage script cannot start a PATH grok, even with expired auth."""
    import os
    from brr import grok_usage
    root = tmp_path / "home"
    home = Home(root)
    auth_home = tmp_path / "grok-home"
    auth_home.mkdir()
    auth = auth_home / "auth.json"
    auth.write_text(json.dumps({grok_usage.AUTH_SCOPE: {
        "key": "expired-test-key", "expires_at": "2000-01-01T00:00:00Z",
        "refresh_token": "must-not-refresh",
    }}))
    before = auth.read_bytes()
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    marker = tmp_path / "spawned-grok"
    binary = binary_dir / "grok"
    binary.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
    binary.chmod(0o755)
    monkeypatch.setenv("GROK_HOME", str(auth_home))
    monkeypatch.delenv("GROK_AUTH_PATH", raising=False)
    monkeypatch.setenv("PATH", str(binary_dir) + os.pathsep + os.environ["PATH"])
    path = root / "loom/usage/grok.json"
    script = Path(usage.__file__).parent / "bodies/grok/usage"
    usage._refresh(path, script)
    result = usage.reading(home, "grok")
    assert result["windows"] == [] and "expired" in result["error"]
    assert not marker.exists() and auth.read_bytes() == before
    cached = path.read_bytes()
    usage._refresh(path, script)
    assert path.read_bytes() == cached  # failed attempt still owns the 60s floor


@pytest.mark.parametrize("after_reset", [False, True])
def test_grok_exhausted_week_survives_local_expiry_until_reset(tmp_path, monkeypatch, after_reset):
    from datetime import datetime, timezone

    from brr import grok_usage

    now = usage.time.time()
    reset = datetime.fromtimestamp(now + 3 * usage.PROBE_INTERVAL, timezone.utc)
    auth = tmp_path / "auth.json"
    monkeypatch.setenv("GROK_AUTH_PATH", str(auth))

    def write_auth(expiry):
        auth.write_text(json.dumps({grok_usage.AUTH_SCOPE: {
            "key": "test-key", "expires_at": expiry,
        }}))

    # Replay the fields used from the live exhausted billing response. Only
    # the date moves so the same fixture can exercise the reset boundary.
    response = tmp_path / "billing.json"
    response.write_text(json.dumps({"config": {
        "creditUsagePercent": 100.0,
        "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": reset.isoformat()},
    }}))
    (tmp_path / "sitecustomize.py").write_text(f"""
from pathlib import Path
import urllib.error
import urllib.request

class Billing:
    def open(self, request, timeout):
        assert request.full_url == {grok_usage.BILLING_URL!r}
        response = Path({str(response)!r})
        if not response.exists():
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {{}}, None)
        return response.open("rb")

urllib.request.build_opener = lambda *handlers: Billing()
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    path = tmp_path / "loom/usage/grok.json"
    script = Path(usage.__file__).parent / "bodies/grok/usage"
    write_auth("2099-01-01T00:00:00Z")
    usage._refresh(path, script)
    expected = [{"name": "week", "left_pct": 0.0, "resets_at": reset.isoformat()}]
    assert usage.reading(Home(tmp_path), "grok")["windows"] == expected

    write_auth("2000-01-01T00:00:00Z")
    expiry_check = reset.timestamp() if after_reset else now + usage.PROBE_INTERVAL + 1
    monkeypatch.setattr(usage.time, "time", lambda: expiry_check)
    usage._refresh(path, script)
    result = usage.reading(Home(tmp_path), "grok")
    if after_reset:
        assert result["windows"] == [] and "expired" in result["error"]
    else:
        assert result["windows"] == expected and "error" not in result
        # A second local-expiry read also keeps the last confirmed window.
        monkeypatch.setattr(usage.time, "time", lambda: expiry_check + usage.PROBE_INTERVAL)
        usage._refresh(path, script)
        assert usage.reading(Home(tmp_path), "grok")["windows"] == expected

        write_auth("2099-01-01T00:00:00Z")
        response.unlink()
        usage._refresh(path, script, after=expiry_check + usage.PROBE_INTERVAL + 1)
        result = usage.reading(Home(tmp_path), "grok")
        # A failed probe keeps the last good windows, with their own `at`, and adds the error.
        assert result["windows"] == expected and "HTTP 401" in result["error"]


def test_boundary_lists_every_cached_shell_and_park_stays_seated(tmp_path, monkeypatch):
    """The status line is every usage file. Hold and park still read the seat."""
    import time
    from datetime import datetime, timezone

    from brr.daemon2.facts import Fact
    from brr.loom.runtime import loom
    from brr.loom.runtime.bodies import decide
    from _step import write_thread

    root = tmp_path / "home"
    write_thread(root, "work", "All fuels", "")
    config = root / "loom/config.toml"
    config.write_text(config.read_text() + "hold_floor_pct = 3\n")
    now = time.time()
    future = datetime.fromtimestamp(now + 7 * 86400, timezone.utc).isoformat()
    passed = datetime.fromtimestamp(now - 30, timezone.utc).isoformat()

    def write(shell, at, windows):
        path = root / "loom/usage" / f"{shell}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": at, "windows": windows}))

    write("grok", now, [{"name": "week", "left_pct": 45, "resets_at": future}])
    write("claude", now, [
        {"name": "session", "left_pct": 72, "resets_at": future},
        {"name": "week", "left_pct": 11, "resets_at": future},
    ])
    write("codex", now - 90, [
        {"name": "session", "left_pct": 100, "resets_at": passed},
        {"name": "week", "left_pct": 100, "resets_at": passed},
    ])
    write("blank", now, [])
    home = Home(root)
    strand = "s-ab12-aaaaaa"

    def fact(kind, **data):
        return Fact(by="loom:aaaa", kind=kind, data={"strand": strand, "gen": 1, **data})

    lease = fact("lease", shell="grok", core="echo", thread="work")
    started = fact("body.started", pid=1, shell="grok")
    from brr.loom.runtime import adapters
    from brr.loom.runtime.ledger import LedgerView

    def unexpected_install_lookup(home):
        pytest.fail("both shells already have readings")

    write("agy", now, [{"name": "week", "left_pct": 96}])
    (root / "loom/usage/copilot.json").write_text(json.dumps({
        "at": now, "windows": [], "state": "unmetered",
    }))
    agy = fact("lease", shell="agy", core="echo", thread="other",
               install=home.install_id(), strand="s-ab12-bbbbbb")
    reply = Fact(kind="letter", by="strand:s-ab12-bbbbbb",
                 data={"from": "s-ab12-bbbbbb", "gen": 1, "re": "inbound", "body": "Reply"})
    monkeypatch.setattr(loom, "body_alive", lambda room: True)
    facts = LedgerView([lease, started, agy, reply])
    with monkeypatch.context() as scoped:
        scoped.setattr(adapters, "installed_shells", unexpected_install_lookup)
        assert f"last answer {reply.at}" in usage.shell_fuels(home, facts)["agy"]
    loom._advance_body(home, strand, "work", 1, {}, facts)
    status = next(line for line in (home.room(strand) / "port/in/boundary.md").read_text().splitlines()
                  if line.startswith("status:"))
    grok = "fuel grok week 45% left · 7.0d to reset · pace 100% · 3.8d behind"
    claude = "claude session 72% week 11% left · 7.0d to reset · pace 100% · 6.2d behind"
    codex = "codex session 100% week 100%?"
    assert status.index(grok) < status.index(claude) < status.index(codex)
    assert f"agy week 96%; last answer {reply.at}" in status
    assert "copilot no usage readout; answer unverified; check quota in Copilot /usage" in status
    assert "vibe" not in status and "blank" not in status
    # threads.py strips this prefix. It must stay one shell.
    assert usage.fuel(home, "grok") == "fuel grok week 45%"
    assert usage.fuel(home, "grok").removeprefix("fuel grok ") == "week 45%"

    write("claude", now, [
        {"name": "session", "left_pct": 0, "resets_at": future},
        {"name": "week", "left_pct": 11, "resets_at": future},
    ])
    monkeypatch.setattr(loom, "body_alive", lambda room: False)
    wanted = [lease]
    observed, context = loom._observe_body(home, wanted, strand, "work", 1, {})
    assert observed.gauge == "ok" and context.empty is None
    assert "park" not in [command.name for command in decide(wanted, [observed])]
    assert usage.dry_until(home, "grok") is None
    assert usage.dry_until(home, "claude") is not None
    assert usage.fuel(home, "claude") == "fuel claude session 0% week 11%"

    write("grok", now, [{"name": "week", "left_pct": 1, "resets_at": future}])
    parked = loom._advance_body(home, strand, "work", 1, {}, wanted)
    park = next(item for item in parked if item.kind == "body.parked")
    assert park.data["shell"] == "grok" and park.data["window"] == "week"
    assert park.data["left_pct"] == 1
    assert usage.dry_until(home, "grok") is not None


def _today_line(home, shell):
    """The fuel line as fuels() built it before spend marks: seat, then names."""
    found = usage.shell_fuels(home)
    order = ([shell] if shell in found else []) + sorted(name for name in found if name != shell)
    return "fuel " + " · ".join(f"{name} {found[name]}" for name in order)


def _write_reading(root, shell, windows, *, error=None):
    import time
    path = root / "loom" / "usage" / f"{shell}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"at": time.time(), "windows": windows}
    if error is not None:
        payload["error"] = error
    path.write_text(json.dumps(payload))


def test_fuel_line_has_no_role_labels_regardless_of_installed_harnesses(tmp_path, monkeypatch):
    """Legacy preferences and installed harness count do not change the readings."""
    import time
    from datetime import datetime, timezone

    from brr.loom.runtime.briefing import BRIEFING, TITLE, section

    future = datetime.fromtimestamp(time.time() + 7 * 86400, timezone.utc).isoformat()
    _write_reading(tmp_path, "grok", [{"name": "week", "left_pct": 45, "resets_at": future}])
    _write_reading(tmp_path, "claude", [
        {"name": "session", "left_pct": 72, "resets_at": future},
        {"name": "week", "left_pct": 11, "resets_at": future},
    ])
    _write_reading(tmp_path, "codex", [
        {"name": "session", "left_pct": 92, "resets_at": future},
        {"name": "week", "left_pct": 98, "resets_at": future},
    ])
    _write_reading(tmp_path, "vibe", [], error="absent")
    (tmp_path / "loom/preferences.toml").write_text(
        'spend.burn = ["grok", "codex"]\nspend.keep = "claude"\n'
    )
    home = Home(tmp_path)
    monkeypatch.setattr("shutil.which", lambda name: "/bin/grok" if name == "grok" else None)
    today = _today_line(home, "grok")
    assert usage.fuels(home, "grok") == today
    assert " burn" not in today and " keep" not in today
    assert usage.fuel(home, "grok") == "fuel grok week 45%"
    brief = f"## {TITLE}\n{BRIEFING}"
    assert section(home) == brief and section() == brief
    monkeypatch.setattr("shutil.which", lambda name: f"/bin/{name}" if name in {"grok", "codex", "claude"} else None)
    assert usage.fuels(home, "grok") == today


def test_vibe_collector_reports_unmetered_without_inventing_fuel(tmp_path):
    """The real vibe script names a known gap. The line says no usage readout, never free."""
    home = Home(tmp_path)
    script = Path(usage.__file__).resolve().parent / "bodies/vibe/usage"
    assert 'state="unmetered"' in script.read_text()
    path = tmp_path / "loom/usage/vibe.json"
    usage._refresh(path, script)
    result = usage.reading(home, "vibe")
    assert result["windows"] == []
    assert result["state"] == "unmetered"
    assert "quota API" in result["reason"] and "browser session" in result["reason"]
    assert "error" not in result
    assert usage.shell_fuels(home)["vibe"] == "no usage readout"
    assert usage.fuels(home, "vibe") == "fuel vibe no usage readout"
    assert "free" not in usage.fuels(home, "vibe")


def test_opencode_probe_uses_brnrds_interpreter_with_a_stub_python3_on_path(tmp_path, monkeypatch):
    """The probe's shebang must not resolve to the login PATH's system python (3.9 cannot import brr)."""
    stub = tmp_path / "stub-bin"
    stub.mkdir()
    python3 = stub / "python3"
    python3.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    python3.chmod(0o755)
    monkeypatch.setenv("PATH", str(stub) + os.pathsep + os.environ.get("PATH", os.defpath))
    script = Path(usage.__file__).resolve().parent / "bodies/opencode/usage"
    path = tmp_path / "loom/usage/opencode.json"
    usage._refresh(path, script)
    payload = json.loads(path.read_text())
    assert "error" not in payload
    assert payload["state"] == "unmetered"
    assert payload["windows"] == []
    assert "free models" in payload["reason"]


def test_tick_fuel_view_follows_collector_install_and_removal(tmp_path, monkeypatch):
    from brr.loom.runtime.tick_inputs import tick_inputs

    home = Home(tmp_path)
    shell = "local-test"
    gauge = tmp_path / f"loom/usage/{shell}.json"
    gauge.parent.mkdir(parents=True)
    gauge.write_text(json.dumps({"at": 100, "windows": [{"name": "session", "left_pct": 73}]}))
    monkeypatch.setattr(usage.time, "time", lambda: 200)
    adapter = tmp_path / f"loom/bodies/{shell}"
    adapter.mkdir(parents=True)
    (adapter / "run").touch()
    collector = adapter / "usage"
    with tick_inputs():
        assert usage.fuel(home, shell) == ""
    collector.touch()
    with tick_inputs():
        assert usage.fuel(home, shell) == f"fuel {shell} session 73%"
        collector.unlink()
        assert usage.fuel(home, shell) == f"fuel {shell} session 73%"
    with tick_inputs():
        assert usage.fuel(home, shell) == ""


def test_resident_body_outcomes(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import adapters
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.verbs_loom import body_lines

    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["copilot", "agy"])
    monkeypatch.setattr(adapters, "menu_line", lambda *args, **kwargs: "")
    import time
    readings = tmp_path / "loom/usage"
    readings.mkdir(parents=True)
    for shell, window, left in [("claude", "session", 72), ("agy", "week", 96)]:
        (readings / f"{shell}.json").write_text(json.dumps({
            "at": time.time(), "windows": [{"name": window, "left_pct": left}],
        }))
    facts = LedgerView()

    def add(kind, seconds, *, strand="cop", gen=1, **data):
        by = f"strand:{strand}" if kind == "letter" else "loom:local"
        facts.append(Fact(kind, by, {"strand": strand, "gen": gen, **data},
                          at=f"2026-12-19T01:00:{seconds:02d}+00:00"))

    def reply(seconds, *, strand="cop", gen=1):
        add("letter", seconds, strand=strand, gen=gen,
            **{"from": strand, "re": "inbound", "body": "An answer."})

    def status():
        return next(line for line in body_lines(home, facts, None) if line.startswith("fuel "))

    add("lease", 1, shell="copilot", install=home.install_id())
    add("lease", 2, strand="agy", shell="agy", install=home.install_id())
    add("body.exited", 3, code=0)
    add("lease", 4, strand="remote", shell="agy", install="another-install")
    reply(5, strand="remote")
    assert "agy week 96%; answer unverified" in status()
    assert "copilot quota unavailable; answer unverified; check quota in Copilot /usage" in status()
    assert "claude session 72%" in status()

    reply(6)
    assert "last answer 2026-12-19T01:00:06" in status()
    add("attempt.ended", 7, cause="failed", evidence={"home_failure": True})
    assert "attempt failed" not in status()
    add("attempt.ended", 8, cause="failed", evidence={})
    assert "last attempt failed 2026-12-19T01:00:08" in status()
    assert "answered since" not in status()
    assert "agy week 96%; answer unverified" in status()

    add("lease", 9, gen=2, shell="copilot", install=home.install_id())
    reply(10, gen=2)
    reply(11, strand="agy")
    before = status()
    assert "agy week 96%; last answer 2026-12-19T01:00:11" in before
    assert "last answer 2026-12-19T01:00:10" in before
    assert "last attempt failed" not in before
    assert "answered since" not in before
    assert usage.fuels(home, "", facts) == before
    add("attempt.ended", 12, gen=2, cause="failed",
        evidence={"auth_block": {"retry_at": 1}, "tail": "private text"})
    assert "last sign-in blocked 2026-12-19T01:00:12" in status()
    assert "private text" not in status()
    add("attempt.ended", 13, strand="agy", cause="failed",
        evidence={"core_limit": {"until": 1}})
    assert "last quota blocked 2026-12-19T01:00:13" in status()
    before = status()
    facts = LedgerView(facts)
    assert status() == before


def test_resident_body_outcomes_compact_reader_keeps_evidence(tmp_path, monkeypatch):
    """The compact SharedFacts reader keeps the same first-answer/failure evidence as LedgerView."""
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import adapters
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.routerviews import load_shared
    from brr.loom.runtime.threadviews import Checkpointer

    home = Home(tmp_path)
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["copilot", "agy"])
    rows = [
        Fact("lease", "loom:local", {"thread": "cop", "strand": "cop", "gen": 1,
                                     "shell": "copilot", "install": home.install_id()},
             at="2026-12-19T01:00:01+00:00", id="lease:cop:1", hlc=(1, 0, "aaaa")),
        Fact("letter", "strand:cop", {"strand": "cop", "gen": 1, "from": "cop",
                                      "re": "inbound", "body": "An answer.", "to": "thread:cop"},
             at="2026-12-19T01:00:06+00:00", id="cop/reply:1", hlc=(2, 0, "aaaa")),
        Fact("attempt.ended", "loom:aaaa", {"thread": "cop", "strand": "cop", "gen": 1,
                                            "cause": "failed", "evidence": {"tail": "private text"}},
             at="2026-12-19T01:00:08+00:00", id="attempt.ended:cop:1", hlc=(3, 0, "aaaa")),
        Fact("lease", "loom:local", {"thread": "cop", "strand": "cop", "gen": 2,
                                     "shell": "copilot", "install": home.install_id()},
             at="2026-12-19T01:00:09+00:00", id="lease:cop:2", hlc=(4, 0, "aaaa")),
        Fact("attempt.ended", "loom:aaaa", {"thread": "cop", "strand": "cop", "gen": 2,
                                            "cause": "failed",
                                            "evidence": {"auth_block": {"retry_at": 1}}},
             at="2026-12-19T01:00:12+00:00", id="attempt.ended:cop:2", hlc=(5, 0, "aaaa")),
        Fact("lease", "loom:local", {"thread": "agy", "strand": "agy", "gen": 1,
                                     "shell": "agy", "install": home.install_id()},
             at="2026-12-19T01:00:02+00:00", id="lease:agy:1", hlc=(6, 0, "aaaa")),
        Fact("lease", "loom:another", {"thread": "remote", "strand": "remote", "gen": 1,
                                       "shell": "agy", "install": "another-install"},
             at="2026-12-19T01:00:04+00:00", id="lease:remote:1", hlc=(7, 0, "bbbb")),
        Fact("letter", "strand:remote", {"strand": "remote", "gen": 1, "from": "remote",
                                         "re": "inbound", "body": "An answer.", "to": "thread:remote"},
             at="2026-12-19T01:00:05+00:00", id="remote/reply:1", hlc=(8, 0, "bbbb")),
    ]
    (home.facts_dir() / "seed.jsonl").write_text("".join(
        json.dumps(r.row(), sort_keys=True, separators=(",", ":")) + "\n" for r in rows))
    Checkpointer(home).step(force=True)
    shared = load_shared(home)
    full = LedgerView(rows)
    assert shared.body_outcomes == full.body_outcomes
    assert usage.shell_fuels(home, shared) == usage.shell_fuels(home, full)
    assert "last answer 2026-12-19T01:00:06" in usage.shell_fuels(home, shared)["copilot"]


def test_failed_refresh_releases_start_and_exit_without_reviving_stale_fuel(tmp_path, monkeypatch):
    home = Home(tmp_path)
    path = tmp_path / "loom/usage/claude.json"
    path.parent.mkdir(parents=True)
    windows = [{"name": "week", "left_pct": 83}]
    path.write_text(json.dumps({"at": 100, "windows": windows}))
    script = tmp_path / "usage"
    script.write_text("#!/bin/sh\nexit 1\n")
    script.chmod(0o755)
    monkeypatch.setattr(usage.time, "time", lambda: 1000)
    usage._refresh(path, script)
    saved = json.loads(path.read_text())
    assert saved["at"] == 100 and saved["windows"] == windows
    for fresh in (False, True):
        gauge = usage.reading(home, "claude", after=999, fresh=fresh, cached_only=True)
        assert gauge is not None and gauge["windows"] == [] and usage.collector_failed(gauge)
    assert usage.reading(home, "claude", after=1001, fresh=True, cached_only=True) is None
    monkeypatch.setattr(usage.time, "time", lambda: 1000 + usage.CACHE_TTL)
    assert usage.reading(home, "claude", cached_only=True) is None
