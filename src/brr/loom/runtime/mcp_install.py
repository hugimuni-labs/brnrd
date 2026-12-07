"""Stage reviewed npm and PyPI MCP packages during kit import."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from . import mcp_pypi

NPM = re.compile(
    r"((?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*)"
    r"@(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)"
)
INTEGRITY = re.compile(r"sha512-[A-Za-z0-9+/]{86}==")
BIN = re.compile(r"[A-Za-z0-9@._/-]{1,214}")
FIELDS = {"id", "transport", "npm", "integrity", "bin", "args", "key", "keys"}
TIMEOUT = 600


def pin(spec: dict) -> tuple[str, str] | None:
    """(package, version) for a package entry, None for a local executable entry."""
    if "pypi" in spec:
        return mcp_pypi.pin(spec)
    if "npm" not in spec:
        return None
    if set(spec) - FIELDS:
        raise ValueError("an npm MCP entry takes id, npm, integrity, bin and args only")
    check_id(spec, "npm")
    match = NPM.fullmatch(spec["npm"]) if isinstance(spec["npm"], str) else None
    if not match:
        raise ValueError("an npm MCP entry needs \"npm\": \"package@exact.version\"")
    if not isinstance(spec.get("integrity"), str) or not INTEGRITY.fullmatch(spec["integrity"]):
        raise ValueError("an npm MCP entry needs the registry's sha512 integrity "
                         "(`npm view PACKAGE@VERSION dist.integrity`)")
    if "bin" in spec and not (isinstance(spec["bin"], str) and BIN.fullmatch(spec["bin"])):
        raise ValueError("an npm MCP entry's bin must name one of the package's bin entries")
    args = spec.get("args", [])
    if not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("an npm MCP entry's args must be literal strings")
    if spec.get("transport", "stdio") != "stdio":
        raise ValueError("only stdio MCP servers are available")
    return match.group(1), match.group(2)


def check_id(spec: dict, kind: str) -> None:
    from .kits import NAME
    if not isinstance(spec.get("id"), str) or not NAME.fullmatch(spec["id"]):
        raise ValueError(f'{kind} MCP entry needs an "id" of lowercase letters, digits and hyphens')


def install_dir(payload: Path, spec: dict) -> Path:
    base = payload / "mcp"
    target = base / spec["id"]
    if base.is_symlink() or target.resolve().parent != base.resolve():
        raise ValueError("kit import: an MCP server id must name one directory inside the kit")
    target.mkdir(parents=True)
    return target


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify(target: Path, spec: dict, name: str, version: str) -> str:
    lock = json.loads((target / "package-lock.json").read_text(encoding="utf-8"))
    packages = lock.get("packages") if isinstance(lock, dict) else None
    top = packages.get(f"node_modules/{name}") if isinstance(packages, dict) else None
    if not isinstance(top, dict) or top.get("version") != version:
        raise ValueError(f"kit import: npm did not install {name}@{version}")
    if top.get("integrity") != spec["integrity"]:
        raise ValueError(f"kit import: {name}@{version} from the registry does not match the reviewed "
                         "integrity; nothing was installed")
    for key, entry in packages.items():
        if not key or not isinstance(entry, dict) or entry.get("inBundle"):
            continue
        if entry.get("link") or not str(entry.get("integrity", "")).startswith("sha512-"):
            raise ValueError(f"kit import: {key} was installed without a registry integrity; "
                             "only registry packages are accepted")
    package = target / "node_modules" / name
    meta = json.loads((package / "package.json").read_text(encoding="utf-8"))
    bins = meta.get("bin")
    if isinstance(bins, str):
        bins = {name.rsplit("/", 1)[-1]: bins}
    if not isinstance(bins, dict) or not bins:
        raise ValueError(f"kit import: {name} names no bin to start")
    chosen = spec.get("bin")
    if chosen is None:
        if len(bins) != 1:
            raise ValueError(f"kit import: {name} has several bins ({', '.join(sorted(bins))}); "
                             "name one with \"bin\"")
        chosen = next(iter(bins))
    if not isinstance(bins.get(chosen), str):
        raise ValueError(f"kit import: {name} has no bin named {chosen}")
    root = package.resolve()
    entry = (package / bins[chosen]).resolve()
    if not entry.is_relative_to(root) or not entry.is_file():
        raise ValueError(f"kit import: {name}'s bin {chosen} is not a file inside the package")
    return str(entry.relative_to(target.resolve()))


def install(payload: Path, specs: list) -> None:
    """Install every package entry under ``payload/mcp/<id>``; a refusal leaves nothing behind."""
    entries = []
    for spec in specs:
        if isinstance(spec, dict) and (found := pin(spec)):
            if "pypi" in spec:
                mcp_pypi.install(install_dir(payload, spec), spec, *found)
            else:
                entries.append((spec, found))
    if not entries:
        return
    npm, node = shutil.which("npm"), shutil.which("node")
    if not npm or not node:
        raise ValueError("kit import: this kit installs an npm MCP server; install Node.js (node and npm) first")
    env = dict(os.environ, npm_config_ignore_scripts="true", npm_config_update_notifier="false",
               npm_config_fund="false", npm_config_audit="false")
    for spec, (name, version) in entries:
        target = install_dir(payload, spec)
        (target / "package.json").write_text('{"private": true}\n', encoding="utf-8")
        done = subprocess.run(
            [npm, "install", "--prefix", str(target), "--ignore-scripts", "--omit=dev",
             "--no-audit", "--no-fund", "--save-exact", f"{name}@{version}"],
            cwd=target, env=env, capture_output=True, timeout=TIMEOUT,
        )
        if done.returncode:
            tail = done.stderr.decode(errors="replace").strip().splitlines()[-3:]
            raise ValueError(f"kit import: npm could not install {name}@{version}: " + " ".join(tail))
        entry = _verify(target, spec, name, version)
        record = {"npm": f"{name}@{version}", "integrity": spec["integrity"], "node": node,
                  "entry": entry, "lock_sha256": _digest(target / "package-lock.json")}
        (target / "install.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def command(base: Path, spec: dict) -> list[str]:
    """The argv for an installed package entry, from local files only."""
    target = base / "mcp" / spec["id"]
    if "pypi" in spec:
        return mcp_pypi.command(target, spec)
    try:
        record = json.loads((target / "install.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("this npm MCP server is not installed; import the kit again") from None
    if (record.get("npm") != spec["npm"] or record.get("integrity") != spec["integrity"]
            or record.get("lock_sha256") != _digest(target / "package-lock.json")):
        raise ValueError("this npm MCP install no longer matches its reviewed pin; import the kit again")
    node, entry = record.get("node"), record.get("entry")
    if not isinstance(node, str) or not Path(node).is_absolute() or not isinstance(entry, str):
        raise ValueError("this npm MCP install record is damaged; import the kit again")
    path = (target / entry).resolve()
    if not path.is_relative_to(target.resolve()) or not path.is_file():
        raise ValueError("this npm MCP install record is damaged; import the kit again")
    return [node, str(path), *spec.get("args", [])]
