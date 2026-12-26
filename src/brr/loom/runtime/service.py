"""``brnrd loom install|start|stop|restart|status|uninstall|logs``.

The daemon's service with another label and another command. The home's
absolute path is frozen into the unit at install. ``body`` in
``loom/config.toml`` is the only place the login service learns which
shell and core to run: the unit's argv passes no ``--adapter``.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import plistlib
import re
import shlex
import shutil
import signal
import site
import subprocess
import sys
import sysconfig
import time
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon_install import linux, macos

from . import entry
from .config import config_path, fold_config, load_config, seed_config, set_value
from .home import found_homes, is_home, resolve_home
from .threads import _age


LABEL = "dev.brnrd.loom"
UNIT = "dev.brnrd.loom.service"
LOG_NAME = "brnrd-loom"
_NOT_RUNNING = "the service was not running after the poll interval"


def _platform(system: str | None) -> str:
    if system:
        return system
    if sys.platform == "darwin":
        return "Darwin"
    if sys.platform.startswith("linux"):
        return "Linux"
    raise SystemExit("[brnrd] loom install on this platform is not implemented yet")


def _interpreter() -> str:
    # Resolving a virtualenv symlink would select the base interpreter and
    # discard the environment that has brnrd installed. Freeze this Python.
    return os.path.abspath(sys.executable)


def _program(home: Path) -> list[str]:
    """The unit's arguments after the shim (entry.py), which it runs instead of this Python."""
    return ["runtime", "loom", "--home", str(home)]


def _path_env(previous: str = "") -> str:
    """Shim first, then old and shell entries, with venv bins read through current."""
    venv = {os.path.abspath(entry.prefix() / "bin"), os.path.dirname(_interpreter()),
            str(entry.current().resolve() / "bin")}
    kept = [str(entry.current() / "bin") if os.path.abspath(part) in venv else part
            for part in (previous + os.pathsep + os.environ.get("PATH", "")).split(os.pathsep) if part]
    return os.pathsep.join(dict.fromkeys([str(entry.shim().parent), *kept]))


def _kept_environment(system: str, unit_file: Path) -> tuple[dict[str, str], tuple[str, ...], list[str]]:
    """Read before replacing anything. Keep systemd values in their native syntax."""
    if not unit_file.exists():
        return {}, (), []
    try:
        if system == "Darwin":
            payload = plistlib.loads(unit_file.read_bytes())
            env = payload.get("EnvironmentVariables", {})
            if not isinstance(env, dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in env.items()
            ):
                raise ValueError("EnvironmentVariables must contain string values")
            names = sorted(set(env) - {"BRR_INSTALL_MANAGED"})
            env["PATH"] = _path_env(env.get("PATH", ""))
            return env, (), names
        lines = []
        names: set[str] = set()
        old_path = ""
        section = ""
        # A continuation is whitespace in systemd; retain the directive's
        # quoted values rather than decoding and re-encoding them as shell.
        text = unit_file.read_text().replace("\\\n", " ")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                section = stripped
            key, equals, value = stripped.partition("=")
            if section != "[Service]" or key.strip() != "Environment" or not equals:
                continue
            raw = value.strip()
            if not raw:
                lines.clear()
                names.clear()
                old_path = ""
                continue
            assignments = shlex.split(raw)
            for assignment in assignments:
                name, sep, _value = assignment.partition("=")
                if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
                    raise ValueError("invalid Environment assignment")
                names.add(name)
                if name == "PATH":
                    old_path = _value.replace("%%", "%")
            if len(assignments) != 1 or assignments[0].partition("=")[0] not in {"BRR_INSTALL_MANAGED", "PATH"}:
                lines.append(stripped)
        lines.append('Environment="PATH=' + linux._systemd_escape(_path_env(old_path)) + '"')
        return {}, tuple(lines), sorted(names - {"BRR_INSTALL_MANAGED"})
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise SystemExit(f"loom install: cannot preserve environment from {unit_file}; repair the unit before reinstalling ({type(exc).__name__})") from None


def _refuse_prefix() -> None:
    """Refuse an interpreter whose prefix has no ``bin/python`` for the shim to run,
    before anything is stopped or written."""
    target = entry.prefix()
    if not os.access(target / "bin" / "python", os.X_OK):
        raise SystemExit(f"loom install: {target} has no bin/python for {entry.shim()} to run; "
                         "install brnrd into a virtualenv (uv tool, pipx) and run it from there")


def _point_entry() -> str:
    """Write the shim and point ``current`` at this interpreter's prefix: installing is choosing this brnrd."""
    target = entry.prefix()
    entry.write_shim()
    was = entry.point(target)
    return f"{entry.current()} -> {entry.prefix()}" + (f" (was {was})" if was else "")


def _brr_source() -> Path | None:
    """The checkout ``brr`` is imported from, or None when it is installed.

    uv tool, pipx and pip all put brr under one of this interpreter's
    site-packages. Anywhere else (an editable install, ``PYTHONPATH=src``)
    is a source tree the service would go on running after the shell that
    installed it has moved on.
    """
    import brr

    package = Path(brr.__file__).resolve().parent
    roots = {sysconfig.get_paths()[k] for k in ("purelib", "platlib")}
    roots.update(site.getsitepackages() if hasattr(site, "getsitepackages") else [])
    roots.add(site.getusersitepackages())
    if any(package.is_relative_to(Path(root).resolve()) for root in roots if root):
        return None
    return package


def _refuse_source(dev: bool) -> None:
    source = _brr_source()
    if source is None or dev:
        return
    from .install_checkout import managed_source
    if managed_source(source.parent.parent):
        return
    raise SystemExit(
        f"loom install: {_interpreter()} imports brr from {source}, a source checkout, "
        "and the service would keep running it. Run `deactivate; hash -r` and "
        "`brnrd loom install` again for the installed brnrd, or pass --dev to mean it."
    )


def _installed_home(agents_home: Path | None, system: str | None) -> Path | None:
    try:
        system = _platform(system)
    except SystemExit:
        return None
    if system == "Linux":
        return _linux_home(UNIT)
    return macos.installed_workdir(home=_agents(agents_home), label=LABEL)


def _service_home(flag, *, agents_home=None, system=None) -> tuple[Path, str]:
    """``--home``, BRNRD_HOME, the installed service's home, the one home found, or ~/brnrd."""
    if flag is not None or os.environ.get("BRNRD_HOME"):
        return resolve_home(flag)
    installed = _installed_home(agents_home, system)
    if installed is not None and is_home(installed):
        return installed.resolve(), "the installed service's"
    found = found_homes()
    default = (Path.home() / "brnrd").resolve()
    if len(found) == 1:
        return found[0], "default" if found[0] == default else "the only one found"
    if found:
        raise SystemExit(
            "several loom homes; pass --home with one of:\n"
            + "\n".join(f"  {path}" for path in found)
        )
    return default, "new"


def _body_choice(home: Path) -> str | None:
    """The home's default body: ``model.default`` in ``loom/preferences.toml``, else config ``body``.

    None when neither is set; refused when not a body folder's shell or shell/core.
    """
    from .adapters import default_body, parse_body, resolve
    from .home import Home
    choice = default_body(Home(home))
    if not choice:
        return None
    try:
        resolve(Home(home), parse_body(choice)[0])
    except ValueError:
        raise SystemExit(
            f"loom install: body must be shell or shell/core, got {choice!r}"
        ) from None
    return choice.strip()


def _preferred_default(home: Path) -> bool:
    from .adapters import _preferences
    from .home import Home
    return bool(_preferences(Home(home))[1].get("model.default"))


def _defaults() -> list[tuple[str, str]]:
    """The bodies install may pick, in ``bodies/order``'s order; an empty core is the harness's own pick.

    codex's body reads the person's codex model at each run, else runs codex's
    own default, so codex needs no model named here to be offered.
    """
    from .adapters import default_order
    return [(shell, "") for shell in default_order()]


def _body_binary(shell: str) -> str | None:
    if shell == "opencode":
        from brr.opencode_body import find_binary
        return find_binary()
    if shell == "agy":
        from brr.agy_body import find_binary
        return find_binary()
    if shell == "copilot":
        from brr.copilot_body import find_binary
        return find_binary()
    return shutil.which("kiro-cli" if shell == "kiro" else shell)


def _windows(home: Path, shell: str) -> list[dict] | None:
    """The shell's quota windows, ``[{name, left_pct}]``; None when its CLI does not answer."""
    if _body_binary(shell) is None:
        return None
    from . import usage
    from .adapters import resolve
    from .home import Home

    reading = home / "loom" / "usage" / f"{shell}.json"
    try:
        usage._refresh(reading.resolve(), resolve(Home(home), shell) / "usage")
        return json.loads(reading.read_text())["windows"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _fuel(home: Path, shell: str) -> str | None:
    """``session 91% week 76%`` when the shell's CLI answers with fuel above the floor.

    A reading whose collector named ``unmetered`` (the free OpenCode models, say)
    is a reading, not a failure: it returns ``unmetered``.
    """
    windows = _windows(home, shell)
    floor = load_config(home).hold_floor_pct
    if not windows:
        try:
            payload = json.loads((home / "loom" / "usage" / f"{shell}.json").read_text())
        except (OSError, ValueError, TypeError):
            return None
        if payload.get("state") == "unmetered" and not payload.get("error"):
            return "unmetered"
        return None
    if any(w["left_pct"] <= floor for w in windows):
        return None
    return " ".join(f"{w['name']} {w['left_pct']:g}%" for w in windows)


def _write_body(home: Path, choice: str) -> None:
    """Set the default body, ``model.default`` in ``loom/preferences.toml``."""
    from .adapters import prefer
    from .home import Home
    prefer(Home(home), "default", choice)


def _require_body(home: Path) -> str:
    """Refuse a login service whose home has no body."""
    choice = _body_choice(home)
    if choice is None:
        raise SystemExit(
            f"loom install: body is unset in {config_path(home)}; set body to a shell, e.g. claude"
        )
    return choice


def _settle_body(home: Path, *, write: bool = True) -> tuple[str, str]:
    """The body install's service will run, and where it came from.

    Unset: the first default body whose CLI answers with fuel, written as
    ``model.default`` so setup, the board and the service agree on it.
    """
    if write:
        fold_config(home)
    choice = _body_choice(home)
    if choice is not None:
        return choice, "from preferences" if _preferred_default(home) else "from config"
    tried = []
    for shell, core in _defaults():
        fuel = _fuel(home, shell)
        if fuel is None:
            tried.append(shell)
            continue
        from .adapters import body_label
        choice = body_label(shell, core)
        if write:
            _write_body(home, choice)
        where = f"written to {home / 'loom' / 'preferences.toml'}" if write else "not written: dry run"
        return choice, f"picked: {shell} has fuel, {fuel}; {where}"
    raise SystemExit(
        f"loom install: body is unset in {config_path(home)} and no CLI answered with fuel "
        f"({', '.join(tried)}); set body (claude, or shell/core) with `brnrd loom config edit`"
    )


def _settle_forge(home: Path, *, write: bool = True) -> str:
    """Give the install one GitHub identity (threads/forge-auth) and say which."""
    from . import gates
    if write:
        seed_config(home)
    changed = gates.converge(home, write=write) if config_path(home).is_file() else {}
    token = changed.get("forge_token") if changed else load_config(home).forge_token
    if token is None:
        return "none: gh is not signed in here; publish uses this machine's git setup"
    who = ("the brnrd-dev App (cloud)" if token == gates.verb(home)
           else "your own gh login" if token == gates.GH else "your own setting")
    return f"{token} ({who}{', set now' if changed else ''})"


def _lock_held(home: Path) -> bool:
    path = home / "loom" / "loop.lock"
    if not path.is_file():
        return False
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


def _holders(run, home: Path) -> list[int] | None:
    """Pids with the home's loop lock open, or None when lsof cannot say."""
    try:
        result = _run(run)(
            ["lsof", "-t", str(home / "loom" / "loop.lock")],
            check=False, capture_output=True, text=True,
        )
    except OSError:
        return None
    pids = [int(raw) for raw in (result.stdout or "").split() if raw.isdigit()]
    return [pid for pid in pids if pid != os.getpid()] or None


def _service_pid(run, system: str, alive) -> int | None:
    if system == "Linux":
        if _unit_text(UNIT) is None:
            return None
        state, pid = _linux_show(run, UNIT)
        return pid if state == "active" and pid is not None and alive(pid) else None
    result = _run(run)(
        ["launchctl", "print", macos._gui_service(LABEL)],
        check=False, capture_output=True, text=True,
    )
    pid = _parse_pid(_fields(result.stdout or "").get("pid"))
    return pid if result.returncode == 0 and pid is not None and alive(pid) else None


def _replace(home: Path, *, run, system: str, alive, dry_run: bool) -> str:
    """Make way for the new service; the receipt's ``replaced:`` line.

    The service's own loom is left to the install, which boots it out
    before it loads the new one. A loom running outside the service (a
    shell, an old install) holds the home's loop lock and would keep the
    new one waiting: it gets SIGTERM, which ends only its loop. Bodies
    are never signalled: they keep their sessions, and the new loom finds
    them in the ledger.
    """
    service = _service_pid(run, system, alive)
    others = []
    if _lock_held(home):
        holders = _holders(run, home)
        if holders is None:
            raise SystemExit(
                f"loom install: a loom outside the service holds {home / 'loom' / 'loop.lock'} "
                "and lsof could not name it; stop it, then run install again"
            )
        others = [pid for pid in holders if pid != service]
    parts = [f"pid {service}, the service's loom"] if service else []
    parts += [f"pid {pid}, a loom outside the service" for pid in others]
    if not parts:
        return "none"
    if dry_run:
        return "would stop " + "; ".join(parts) + " · bodies keep running"
    for pid in others:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 10
    while others and _lock_held(home):
        if time.monotonic() > deadline:
            raise SystemExit(
                f"loom install: sent SIGTERM to {', '.join(map(str, others))}; "
                f"{home / 'loom' / 'loop.lock'} is still held after 10s"
            )
        time.sleep(0.1)
    return "; ".join(parts) + " · bodies keep running"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _fields(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.strip().partition("=")
        found.setdefault(key.strip(), value.strip())
    return found


def _parse_pid(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        number = int(raw)
    except ValueError:
        return None
    return number if number > 0 else None


def _confirm_macos(*, run, sleep, timeout, label, alive) -> int | None:
    """Sleep the installer's poll interval, then trust a live pid only."""
    sleep(timeout)
    result = run(
        ["launchctl", "print", macos._gui_service(label)],
        check=False,
        capture_output=True,
        text=True,
    )
    fields = _fields(result.stdout or "")
    pid = _parse_pid(fields.get("pid"))
    if result.returncode != 0 or fields.get("state") != "running" or pid is None or not alive(pid):
        return None
    return pid


def _linux_show(run, unit: str) -> tuple[str, int | None]:
    result = _run(run)(
        ["systemctl", "--user", "show", unit, "-p", "ActiveState", "-p", "MainPID"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return "query-failed", None
    fields = _fields(result.stdout or "")
    return fields.get("ActiveState") or "unknown", _parse_pid(fields.get("MainPID"))


def _unescape(value: str) -> str:
    return value.replace("\\\\", "\\").replace('\\"', '"').replace("%%", "%")


def _unit_text(unit: str) -> str | None:
    path = linux.unit_path(unit)
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _linux_home(unit: str) -> Path | None:
    text = _unit_text(unit)
    if text is None:
        return None
    for line in text.splitlines():
        if line.startswith("WorkingDirectory="):
            raw = _unescape(line.split("=", 1)[1].strip())
            return Path(raw) if raw else None
    return None


def _linux_log_dir() -> Path:
    return linux.xdg_state_home() / LOG_NAME


def _log_line(home: Path | None) -> str:
    if home is None:
        return "log: -"
    path = home / "loom" / "loom.log"
    if not path.is_file():
        return "log: -"
    try:
        lines = [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
    except OSError:
        return "log: -"
    if not lines:
        return "log: -"
    last = lines[-1]
    stamp, _, _rest = last.partition(" ")
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return f"log: {last}"
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    age = _age((datetime.now(timezone.utc) - when).total_seconds())
    return f"log: {last} ({age})"


def _body_line(home: Path | None) -> str:
    if home is None:
        return "body: -"
    from .adapters import default_body
    from .home import Home
    from .config import ConfigError, load_config_report, tick_config
    try:
        config, _ = load_config_report(
            home, unknown=lambda message: print(f"warning: {message}; ignored for status", file=sys.stderr),
        )
        with tick_config(home, config):
            choice = default_body(Home(home))
    except ConfigError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        return "body: unavailable (invalid config)"
    return f"body: {choice}" if choice else "body: unset"


def _board_line(home: Path | None) -> str:
    """The local board's URL, or how to turn it on; a configured port that does not answer says so."""
    if home is None:
        return "board: -"
    from .config import ConfigError
    from .connectors.web.common import link
    try:
        port = load_config(home).board_port
    except ConfigError:
        return "board: unavailable (invalid config)"
    if not port or not str(port).isdigit():
        return f"board: off (turn on: {WEB_SETUP})"
    import socket
    url = link(int(port))
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=0.5).close()
    except OSError:
        return f"board: {url} (not answering)"
    return f"board: {url}"


_START_FAILURE = "last-start.json"
_RECEIPT_KEYS = ("interpreter", "brnrd", "home", "body", "forge", "service", "entry",
                 "kept environment", "replaced", "current", "pid")


def first_error(text: str) -> str:
    """The first line of a start's output that is not one of the install receipt's rows."""
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(tuple(f"{key}:" for key in _RECEIPT_KEYS)):
            return line
    return ""


def _record_start(home: Path, reason: str | None) -> None:
    """Keep why the last start failed, where `status` reads; a start that worked clears it."""
    path = home / "loom" / _START_FAILURE
    try:
        if reason is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ")
        path.write_text(json.dumps({"at": stamp, "reason": reason}), encoding="utf-8")
    except OSError:
        pass


def _last_start_line(home: Path | None) -> str:
    if home is None:
        return ""
    try:
        data = json.loads((home / "loom" / _START_FAILURE).read_text(encoding="utf-8"))
        return f"last start: failed at {data['at']}: {data['reason']}"
    except (OSError, ValueError, KeyError, TypeError):
        return ""


class _Tee:
    def __init__(self, out, copy):
        self.out, self.copy = out, copy

    def write(self, text):
        self.copy.write(text)
        return self.out.write(text)

    def flush(self):
        self.out.flush()

    def __getattr__(self, name):
        return getattr(self.out, name)


def _tracked_start(verb: str, rest: list[str], call, *, agents_home, system) -> int:
    """Run an install/start/restart and record its first error, or clear the record on success."""
    import io
    from contextlib import redirect_stdout
    seen = io.StringIO()
    with redirect_stdout(_Tee(sys.stdout, seen)):
        code = call()
    try:
        if "--no-start" in rest:
            return code
        flag = argparse.ArgumentParser(add_help=False)
        flag.add_argument("--home")
        home, _ = _service_home(flag.parse_known_args(rest)[0].home,
                                agents_home=agents_home, system=system)
    except (SystemExit, OSError):
        return code
    _record_start(home, None if code == 0 else (first_error(seen.getvalue()) or _NOT_RUNNING))
    return code


def _print_status(*, state: str, pid: int | None, home: Path | None) -> None:
    print(f"state: {state}")
    print(f"pid: {pid if pid else '-'}")
    print(f"home: {home if home else '-'}")
    print(_body_line(home))
    print(_board_line(home))
    failed = _last_start_line(home) if state not in {"running", "active"} else ""
    if failed:
        print(failed)
    from .memory import held
    hold = held(home)
    if hold:
        print(f"held: {hold}")
    print(_log_line(home))


def _run(run):
    return run or subprocess.run


def _sleep(sleep):
    return sleep or time.sleep


def _alive(pid_alive):
    return pid_alive or _pid_alive


def _poll(poll_timeout: float | None, system: str) -> float:
    if poll_timeout is not None:
        return poll_timeout
    return 2.0 if system == "Linux" else macos.DEFAULT_POLL_TIMEOUT


def _agents(agents_home: Path | None) -> Path:
    return agents_home if agents_home is not None else Path.home()


def _receipt(rows: list[tuple[str, object]]) -> None:
    for key, value in rows:
        print(f"{key}: {value}")


def _install(argv: list[str], *, run, agents_home, sleep, pid_alive, poll_timeout, system) -> int:
    parser = argparse.ArgumentParser(prog="brnrd loom install")
    parser.add_argument("--home")
    parser.add_argument("--no-start", action="store_true")
    parser.add_argument("--dev", action="store_true",
                        help="install even though brr is imported from a source checkout")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the receipt install would print; write and start nothing")
    args = parser.parse_args(argv)
    from brr import __version__

    _refuse_source(args.dev)
    _refuse_prefix()
    system = _platform(system)
    home, source = _service_home(args.home, agents_home=agents_home, system=system)
    body, picked = _settle_body(home, write=not args.dry_run)
    forge = _settle_forge(home, write=not args.dry_run)
    alive = _alive(pid_alive)
    if system not in {"Linux", "Darwin"}:
        raise SystemExit("[brnrd] loom install on this platform is not implemented yet")
    unit_file = (linux.unit_path(UNIT) if system == "Linux"
                 else macos.plist_path(home=_agents(agents_home), label=LABEL))
    environment, environment_lines, kept = _kept_environment(system, unit_file)
    receipt = [
        ("interpreter", _interpreter()),
        ("brnrd", __version__ + (" (source checkout)" if _brr_source() else "")),
        ("home", f"{home} ({source})"),
        ("body", f"{body} ({picked})"),
        ("forge", forge),
        ("service", unit_file),
        ("entry", entry.shim()),
    ]
    if kept:
        receipt.append(("kept environment", ", ".join(kept)))
    if args.dry_run:
        receipt.append(("current", f"{entry.current()} -> {entry.prefix()} (dry run: not linked)"))
        replaced = "not checked (--no-start)" if args.no_start else _replace(
            home, run=run, system=system, alive=alive, dry_run=True)
        _receipt(receipt + [("replaced", replaced), ("pid", "- (dry run: nothing written or started)")])
        return 0
    replaced = "nothing (--no-start)" if args.no_start else _replace(
        home, run=run, system=system, alive=alive, dry_run=False)
    receipt.append(("replaced", replaced))
    receipt.append(("current", _point_entry()))
    poll = _poll(poll_timeout, system)
    if system == "Linux":
        code = linux.install(
            no_start=args.no_start,
            prompt_linger=False,
            unit=UNIT,
            program_args=_program(home),
            log_directory=_linux_log_dir(),
            kill_mode="process",
            executable=str(entry.shim()),
            successor="loom",
            run=run,
            sleep=_sleep(sleep),
            workdir=home,
            delay=poll,
            restart=True,
            path_env=_path_env(),
            environment_lines=environment_lines,
        )
        if args.no_start:
            _receipt(receipt + [("pid", "- (not started: --no-start)")])
            return 0
        if code != 0:
            _receipt(receipt + [("pid", "-")])
            return code
        state, pid = _linux_show(run, UNIT)
        if state == "active" and pid is not None and alive(pid):
            _receipt(receipt + [("pid", pid)])
            return 0
        print(_NOT_RUNNING)
        _receipt(receipt + [("pid", "-")])
        return 1

    def confirm(*, run, sleep, timeout, label, alive=alive):
        return _confirm_macos(run=run, sleep=sleep, timeout=timeout, label=label, alive=alive)

    result = macos.install(
        no_start=args.no_start,
        brr_path=entry.shim(),
        home=_agents(agents_home),
        workdir=home,
        run=_run(run),
        poll_timeout=poll,
        sleep=_sleep(sleep),
        label=LABEL,
        program_args=_program(home),
        log_directory=_agents(agents_home) / "Library" / "Logs" / LOG_NAME,
        abandon_process_group=True,
        confirm=confirm,
        retry_command="`brnrd loom install`",
        path_env=environment.get("PATH", _path_env()),
        environment=environment,
    )
    if args.no_start:
        _receipt(receipt + [("pid", "- (not started: --no-start; it loads at next login)")])
        return 0
    if result.alive and result.pid:
        _receipt(receipt + [("pid", result.pid)])
        return 0
    print(result.error or _NOT_RUNNING)
    _receipt(receipt + [("pid", "-")])
    return 1


def _start(*, run, agents_home, sleep, pid_alive, poll_timeout, system) -> int:
    system = _platform(system)
    poll = _poll(poll_timeout, system)
    if system == "Linux":
        code = linux.start_service(
            unit=UNIT, successor="loom", run=run, sleep=_sleep(sleep), delay=poll,
        )
        if code != 0:
            return code
        state, pid = _linux_show(run, UNIT)
        if state == "active" and pid is not None and _alive(pid_alive)(pid):
            print(f"pid: {pid}")
            return 0
        print(_NOT_RUNNING)
        return 1
    path = macos.plist_path(home=_agents(agents_home), label=LABEL)
    if not path.is_file():
        print("loom service is not installed; run `brnrd loom install`")
        return 1
    result = _mac_query(run)
    if result.returncode == 0:
        fields = _fields(result.stdout or "")
        pid = _parse_pid(fields.get("pid"))
        if fields.get("state") == "running" and pid and _alive(pid_alive)(pid):
            print(f"pid: {pid}")
            return 0
    elif result.returncode != 113:  # launchd's service-not-found status
        return _mac_error(result)
    # Clear a loaded but stopped job, and wait out launchd's teardown
    # before bootstrap. Never bootstrap over a job that is still loaded.
    code = _stop(run=run, agents_home=agents_home, system=system, sleep=sleep)
    if code:
        return code
    error = macos._bootstrap_after_bootout(
        path, run=_run(run), sleep=_sleep(sleep), retry_command="`brnrd loom start`",
    )
    if error:
        print(error)
        return 1
    result = _run(run)(["launchctl", "kickstart", macos._gui_service(LABEL)],
                       check=False, capture_output=True, text=True)
    if result.returncode:
        return _mac_error(result)
    pid = _confirm_macos(run=_run(run), sleep=_sleep(sleep), timeout=poll,
                         label=LABEL, alive=_alive(pid_alive))
    if pid:
        print(f"pid: {pid}")
        return 0
    print(_NOT_RUNNING)
    return 1


def _mac_query(run):
    return _run(run)(["launchctl", "print", macos._gui_service(LABEL)],
                     check=False, capture_output=True, text=True)


def _mac_error(result) -> int:
    print((result.stderr or result.stdout or "launchctl failed").strip())
    return result.returncode


def _stop(*, run, agents_home, system, sleep=None) -> int:
    system = _platform(system)
    if system == "Linux":
        return linux.stop_service(unit=UNIT, run=run)
    result = _mac_query(run)
    if result.returncode == 113:
        return 0
    if result.returncode:
        return _mac_error(result)
    result = macos.stop_loaded_service(run=_run(run), label=LABEL)
    if result.returncode and result.returncode != 113:
        return _mac_error(result)
    elapsed = 0.0
    while True:
        result = _mac_query(run)
        if result.returncode == 113:
            return 0
        if result.returncode:
            return _mac_error(result)
        if elapsed >= macos.BOOTOUT_SETTLE_TIMEOUT:
            print("loom service is still loaded after bootout; try `brnrd loom stop` again")
            return 1
        _sleep(sleep)(0.2)
        elapsed += 0.2


def _launcher_warning(program: str) -> None:
    if program and program != str(entry.shim()):
        print(f"warning: loaded service starts {program}, bypassing {entry.shim()}; "
              "automatic startup rollback is unavailable. Run `brnrd loom install` "
              "from your login shell to migrate the service.", file=sys.stderr)


def _status(*, run, agents_home, system, pid_alive) -> int:
    system = _platform(system)
    alive = _alive(pid_alive)
    if system == "Linux":
        if _unit_text(UNIT) is None:
            _print_status(state="not-installed", pid=None, home=None)
            return 1
        state, pid = _linux_show(run, UNIT)
        loaded = _run(run)(["systemctl", "--user", "show", UNIT, "-p", "ExecStart"],
                           check=False, capture_output=True, text=True)
        match = re.search(r"path=([^;]+)", loaded.stdout or "")
        if loaded.returncode == 0 and match:
            _launcher_warning(match.group(1).strip())
        home = _linux_home(UNIT)
        if pid is not None and not alive(pid):
            pid = None
        _print_status(state=state, pid=pid, home=home)
        return 0
    path = macos.plist_path(home=_agents(agents_home), label=LABEL)
    if not path.is_file():
        _print_status(state="not-installed", pid=None, home=None)
        return 1
    result = _run(run)(
        ["launchctl", "print", macos._gui_service(LABEL)],
        check=False,
        capture_output=True,
        text=True,
    )
    fields = _fields(result.stdout or "")
    if result.returncode == 0:
        _launcher_warning(fields.get("program", ""))
    pid = _parse_pid(fields.get("pid"))
    state = fields.get("state") or "not-running"
    if result.returncode != 0:
        state = "not-running"
        pid = None
    elif pid is not None and not alive(pid):
        pid = None
    home = macos.installed_workdir(home=_agents(agents_home), label=LABEL)
    _print_status(state=state, pid=pid, home=home)
    return 0


def cmd_where(argv: list[str]) -> int:
    """Print today's home layout without creating paths or an install id."""
    parser = argparse.ArgumentParser(prog="brnrd loom where")
    parser.add_argument("--home")
    args = parser.parse_args(argv)
    home, source = _service_home(args.home)
    print(f"home: {home}")
    print(f"source: {source}")
    for name, path in (
        ("config", config_path(home)), ("self", home / "self"),
        ("ledger", home / "ledger"), ("rooms", home / "rooms"),
        ("logs", home / "loom" / "loom.log"),
        ("body logs", home / "rooms" / "<strand>" / "port" / "body.log"),
    ):
        print(f"{name}: {path}")
    return 0


def cmd_config(argv: list[str]) -> int:
    return _config(argv)


def _config(argv: list[str]) -> int:
    """``brnrd runtime config [--home H]``: every key, or ``set KEY VALUE``, or ``edit``."""
    from .config import ConfigError, _literal, _render_value, describe_config, set_value

    parser = argparse.ArgumentParser(prog="brnrd runtime config")
    parser.add_argument("--home", default=None)
    parser.add_argument("action", nargs="?", choices=("edit", "set"),
                        help="edit the file, or set one key")
    parser.add_argument("key", nargs="?")
    parser.add_argument("value", nargs="?")
    # A negative share is a value, not a flag: ``set initiative_share -1``.
    args, extra = parser.parse_known_args(argv)
    if extra and args.action == "set" and args.value is None and len(extra) == 1:
        args.value = extra[0]
        extra = []
    if extra:
        parser.error("unrecognized arguments: " + " ".join(extra))
    home, _ = _service_home(args.home)
    if args.action == "edit":
        from .config_edit import edit_config
        return edit_config(home)
    if args.action == "set":
        if args.key is None or args.value is None:
            parser.error("set needs a key and a value")
        try:
            set_value(home, args.key, _literal(args.value))
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(f"{args.key} = {_render_value(_literal(args.value))}")
        return 0
    try:
        rows = describe_config(home)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"file: {config_path(home)}" + ("" if config_path(home).is_file() else " (absent: all defaults)"))
    width = max(len(name) for name, *_ in rows)
    for name, value, source, help_ in rows:
        shown = "-" if value is None else (_render_value(value) if isinstance(value, (str, tuple)) else f"{value:g}")
        print(f"{name:<{width}} = {shown} · {source} · {help_}")
    return 0


def _logs(argv: list[str], *, run, agents_home, system) -> int:
    parser = argparse.ArgumentParser(prog="brnrd loom logs")
    parser.add_argument("-n", "--lines", type=int, default=80)
    parser.add_argument("--no-follow", action="store_true")
    args = parser.parse_args(argv)
    follow = not args.no_follow
    system = _platform(system)
    if system == "Linux":
        directory = _linux_log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        paths = [directory / "out.log", directory / "err.log"]
        for path in paths:
            path.touch(exist_ok=True)
        command = ["tail", "-n", str(args.lines)]
        if follow:
            command.append("-F")
        command.extend(str(path) for path in paths)
        _run(run)(command, check=False)
        return 0
    macos.logs(
        follow=follow,
        lines=args.lines,
        home=_agents(agents_home),
        run=_run(run),
        log_directory=_agents(agents_home) / "Library" / "Logs" / LOG_NAME,
    )
    return 0


def _uninstall(*, run, agents_home, system) -> int:
    system = _platform(system)
    if system == "Linux":
        linux.uninstall(
            prompt_linger=False,
            unit=UNIT,
            successor="loom",
            run=run,
        )
        return 0
    macos.uninstall(home=_agents(agents_home), run=_run(run), label=LABEL)
    return 0


WEB_SETUP = "brnrd setup channel --kind web --wait 0"

LOOM_USAGE = (
    "usage: brnrd loom install [--home PATH] [--no-start] [--dry-run] [--dev] | uninstall | start | stop | restart | status | logs | where | config [edit | set KEY VALUE] | check\n"
    "\n"
    "Add or change the AI: brnrd setup ai\n"
    "Add or mend a channel: brnrd setup channel\n"
    f"Local board: {WEB_SETUP}\n"
    "Enables the loopback page, prints its URL and starts the loom.\n\n"
    "The loom is the service brnrd's resident runs on. A body's own verbs\n"
    "(send, wish, ask, settle, send-self, ...) are `brnrd runtime --help`."
)


def main(
    argv: list[str] | None = None,
    *,
    run=None,
    agents_home: Path | None = None,
    sleep=None,
    pid_alive=None,
    poll_timeout: float | None = None,
    system: str | None = None,
) -> int:
    """The ``brnrd loom <verb>`` argv, with ``loom`` already stripped."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "loom":
        argv = argv[1:]
    verb = argv[0] if argv else ""
    rest = argv[1:]
    shared = dict(
        run=run,
        agents_home=agents_home,
        sleep=sleep,
        pid_alive=pid_alive,
        poll_timeout=poll_timeout,
        system=system,
    )
    if verb in {"start", "stop", "restart", "status", "uninstall"}:
        argparse.ArgumentParser(prog=f"brnrd loom {verb}").parse_args(rest)
    if verb == "config":
        return _config(rest)
    if verb == "where":
        return cmd_where(rest)
    if verb == "install":
        return _tracked_start(verb, rest, lambda: _install(rest, **shared),
                              agents_home=agents_home, system=system)
    if verb == "start":
        return _tracked_start(verb, rest, lambda: _start(**shared),
                              agents_home=agents_home, system=system)
    if verb == "restart":
        def again():
            code = _stop(run=run, agents_home=agents_home, system=system, sleep=sleep)
            return code if code else _start(**shared)
        return _tracked_start(verb, rest, again, agents_home=agents_home, system=system)
    if verb == "stop":
        return _stop(run=run, agents_home=agents_home, system=system, sleep=sleep)
    if verb == "status":
        return _status(run=run, agents_home=agents_home, system=system, pid_alive=pid_alive)
    if verb == "logs":
        return _logs(rest, run=run, agents_home=agents_home, system=system)
    if verb == "uninstall":
        return _uninstall(run=run, agents_home=agents_home, system=system)
    if verb in {"-h", "--help", "help"}:
        print(LOOM_USAGE)
        return 0
    raise SystemExit(LOOM_USAGE)
