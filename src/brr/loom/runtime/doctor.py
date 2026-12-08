"""``brnrd doctor``: every brnrd on this machine, which one a shell runs and which one the service runs.

It reads; it deletes nothing. ``--fix`` does the one thing the installer does for a shell: write the
PATH line for ``~/.brnrd/bin`` into the shell profile with ``uv tool update-shell``. A shadowing install
is named with the command that removes it, for a person to run.

``shadow_line`` is the start-time half (no subprocess, a stat per PATH entry and one small file read):
the CLI prints it once a day to a terminal when the shell's ``brnrd`` or the service's checkout is
another install than the one answering.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import entry

def _known() -> list[tuple[str, Path]]:
    """Places older installers and package managers left a brnrd, beside PATH entries."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    pipx = Path(os.environ.get("PIPX_HOME") or data / "pipx")
    return [("the old installer's venv", data / "brnrd" / "venv"),
            ("uv tool install", Path(os.environ.get("UV_TOOL_DIR") or data / "uv" / "tools") / "brnrd"),
            ("pipx", pipx / "venvs" / "brnrd"),
            ("pipx (old layout)", Path.home() / ".local" / "pipx" / "venvs" / "brnrd")]


def _venv_version(venv: Path) -> str:
    """The brnrd version a virtualenv holds, read from its metadata; never run."""
    for info in sorted(venv.glob("lib/python*/site-packages/brnrd-*.dist-info")):
        version = info.name.removeprefix("brnrd-").removesuffix(".dist-info")
        for pth in info.parent.glob("__editable__.brnrd-*.pth"):
            try:
                target = pth.read_text(encoding="utf-8").strip().splitlines()[0]
            except (OSError, IndexError):
                continue
            source = Path(target).parent
            return f"{_source_version(source)}, editable from {source}"
        return version
    return "?"


def _source_version(source: Path) -> str:
    try:
        text = (source / "src" / "brr" / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return "?"
    found = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    return found.group(1) if found else "?"


def _version_of(executable: Path) -> str:
    """Best effort from files: a venv script's metadata, an npm package.json; ``?`` otherwise."""
    resolved = executable.resolve()
    if resolved == entry.shim().resolve():
        source = _service_source()
        return _source_version(source) if source else "?"
    if resolved.name == "brnrd.js":
        try:
            return json.loads((resolved.parent.parent / "package.json").read_text())["version"] + " (npm)"
        except (OSError, ValueError, KeyError):
            return "? (npm)"
    venv = resolved.parent.parent
    return _venv_version(venv) if (venv / "pyvenv.cfg").is_file() else "?"


def _service_source() -> Path | None:
    """The checkout ``~/.brnrd/current`` imports, as the installer recorded it."""
    try:
        return Path(json.loads((entry.root() / "launcher-source").read_text(encoding="utf-8"))["source"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _this_source() -> Path:
    import brr
    return Path(brr.__file__).resolve().parents[2]


def _hands_off(resolved: Path) -> bool:
    from ...install_diagnostics import _hands_off as hands_off
    return hands_off(resolved)


def _ours(resolved: Path) -> bool:
    """The shim, the interpreter it runs (the service's PATH carries current/bin), or the npm hand-off."""
    return (resolved == entry.shim().resolve() or resolved.parent == entry.current().resolve() / "bin"
            or _hands_off(resolved))


def path_entries() -> list[tuple[Path, Path]]:
    """Each ``brnrd`` on PATH in search order, as (entry, resolved)."""
    found: dict[Path, Path] = {}
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        candidate = Path(directory or os.curdir) / "brnrd"
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                found.setdefault(candidate.resolve(), candidate.absolute())
        except (OSError, RuntimeError):
            continue
    return [(entry_, resolved) for resolved, entry_ in found.items()]


def shadow_line() -> str:
    """One line when the shell's first ``brnrd`` or the service's checkout is another install; else ``""``."""
    if not entry.shim().is_file():
        return ""
    first = path_entries()[:1]
    if first and not _ours(first[0][1]):
        return (f"warning: brnrd on your PATH is {first[0][0]}, not {entry.shim()}; "
                "the loom runs the newer one. brnrd doctor says how to fix it.")
    service = _service_source()
    if service is not None and service.resolve() != _this_source():
        return (f"warning: this brnrd runs {_this_source()}, the loom service runs {service}. "
                "brnrd doctor says which is which.")
    return ""


def warn_shadow(now: float | None = None) -> None:
    """Print ``shadow_line`` to a terminal at most once a day per distinct line; never raise."""
    try:
        if not sys.stderr.isatty():
            return
        line = shadow_line()
        if not line:
            return
        stamp = entry.root() / "shadow-warned.json"
        now = time.time() if now is None else now
        try:
            seen = json.loads(stamp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = {}
        if seen.get("line") == line and now - float(seen.get("at") or 0) < 86400:
            return
        print(line, file=sys.stderr)
        stamp.write_text(json.dumps({"line": line, "at": now}), encoding="utf-8")
    except Exception:  # a diagnostic never stops the command it rides on
        return


def _login_brnrd() -> str:
    """What a new terminal runs for ``brnrd``: an interactive login shell, so zsh reads ``.zshrc``
    (a ``-lc`` shell skips it, and with it the PATH line most Macs keep there)."""
    shell = os.environ.get("SHELL") or "/bin/sh"
    env = {k: v for k in ("HOME", "USER", "LOGNAME") if (v := os.environ.get(k)) is not None}
    try:
        out = subprocess.run([shell, "-ilc", "command -v brnrd"], env={**env, "SHELL": shell},
                             capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    paths = [line.strip() for line in out.splitlines() if line.strip().startswith("/")]
    return paths[-1] if paths else ""


def _profiles() -> list[Path]:
    home = Path.home()
    names = (".zshenv", ".zprofile", ".zshrc", ".bash_profile", ".bashrc", ".profile",
             ".config/fish/config.fish", ".config/fish/conf.d/uv-env.fish")
    return [home / name for name in names if (home / name).is_file()]


def _profile_line() -> Path | None:
    """The first profile that puts ``~/.brnrd/bin`` on PATH (literal or with ``$HOME``)."""
    bin_dir = str(entry.shim().parent)
    spellings = {bin_dir, bin_dir.replace(str(Path.home()), "$HOME", 1),
                 bin_dir.replace(str(Path.home()), "~", 1)}
    for profile in _profiles():
        try:
            text = profile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(s in text for s in spellings):
            return profile
    return None


def _removal(label: str, where: Path) -> str:
    if label == "uv tool install":
        return "uv tool uninstall brnrd"
    if label.startswith("pipx"):
        return "pipx uninstall brnrd"
    if label == "npm":
        return "npm uninstall -g brnrd"
    return f"rm -rf {where}"


def _npm_global() -> Path | None:
    npm = shutil.which("npm")
    if not npm:
        return None
    try:
        out = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    package = Path(out) / "brnrd" if out else None
    return package if package is not None and package.is_dir() else None


def report() -> tuple[list[str], list[str]]:
    """(lines to print, problems with their fixes)."""
    lines, problems = [], []
    shim, service = entry.shim(), _service_source()
    this = _this_source()
    lines.append(f"this brnrd: {_source_version(this)} from {this}")
    if shim.is_file():
        lines.append(f"installed: {shim} runs {service or '?'} ({_version_of(shim)})")
        if service is not None and service.resolve() != this:
            problems.append(f"this command runs {this}, the installed brnrd runs {service}: "
                            f"type {shim} or fix PATH (below)")
    else:
        lines.append(f"installed: no {shim}; install with: curl -fsSL https://brnrd.dev/install | sh")
    from .service import _installed_home
    home = _installed_home(None, None)
    lines.append(f"loom service: {'runs ' + str(shim) + ' for ' + str(home) if home else 'not installed'}")

    entries = path_entries()
    lines.append("brnrd on PATH, in search order:" if entries else "brnrd on PATH: none")
    for n, (found, resolved) in enumerate(entries):
        mark = "  ← a shell runs this one" if n == 0 else ""
        arrow = f" -> {resolved}" if resolved != found else ""
        lines.append(f"  {found}{arrow} ({_version_of(found)}){mark}")
    login = _login_brnrd()
    if login:
        lines.append(f"a new login shell runs: {login}")
    shadow = Path(login) if login else (entries[0][0] if entries else None)
    if shim.is_file() and shadow is not None and not _ours(shadow.resolve()):
        problems.append(f"a shell runs {shadow}, not {shim}: remove that install (below) "
                        f"or put {shim.parent} first on PATH")

    known = [(label, where) for label, where in _known() if where.is_dir()]
    if (npm := _npm_global()) is not None and not (npm / "install.sh").is_file():
        known.append(("npm", npm))  # a launcher with install.sh beside it hands off to the shim
    lines.append("other installs:" if known else "other installs: none found")
    for label, where in known:
        lines.append(f"  {label}: {where} ({_venv_version(where) if label != 'npm' else _version_of(where / 'bin' / 'brnrd.js')})")
        problems.append(f"{label} at {where} is another brnrd; to remove it: {_removal(label, where)}")

    profile = _profile_line()
    lines.append(f"PATH line: {profile} puts {shim.parent} on PATH" if profile
                 else f"PATH line: no shell profile puts {shim.parent} on PATH")
    if profile is None and shim.is_file():
        problems.append(f"no shell profile adds {shim.parent}: brnrd doctor --fix writes it")
    return lines, problems


def fix() -> int:
    """Write the PATH line the installer writes; delete nothing."""
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    if not Path(uv).is_file():
        print(f'uv not found; add this line to your shell profile: export PATH="{entry.shim().parent}:$PATH"')
        return 1
    print(f"writing the PATH line for {entry.shim().parent}: uv tool update-shell")
    result = subprocess.run([uv, "tool", "update-shell"], env={**os.environ, "UV_TOOL_BIN_DIR": str(entry.shim().parent)},
                            stdin=subprocess.DEVNULL, timeout=60)
    if result.returncode:
        print(f'uv tool update-shell failed; add this line to your shell profile: export PATH="{entry.shim().parent}:$PATH"')
        return 1
    print("open a new terminal for it to take effect")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="brnrd doctor",
        description="List every brnrd on this machine and which one a shell and the loom service run. "
                    "Deletes nothing; --fix writes the PATH line for ~/.brnrd/bin to your shell profile.")
    parser.add_argument("--fix", action="store_true", help="write the PATH line, as the installer does")
    args = parser.parse_args(argv)
    lines, problems = report()
    print("\n".join(lines))
    if problems:
        print(f"\n{len(problems)} to fix:")
        print("\n".join(f"  - {p}" for p in problems))
    else:
        print("\nok: one brnrd, and the shell and the service both run it")
    if args.fix:
        if _profile_line() is not None:
            print(f"\n--fix: the PATH line is already in {_profile_line()}; nothing written")
            return 0
        return fix()
    return 1 if problems else 0
