"""Install a verified PyPI wheel and its binary dependencies during kit import."""

import hashlib
from importlib.metadata import Distribution
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen

from packaging.tags import sys_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

REQUIREMENT = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9._-]*)==([0-9][a-zA-Z0-9.!+_-]*)")
SHA256 = re.compile(r"[0-9a-f]{64}")
ENTRY = re.compile(r"[\w.]+:[\w.]+")
FIELDS = {"id", "transport", "pypi", "sha256", "bin", "args", "key", "keys"}
INDEX = "https://pypi.org"

BOOTSTRAP = """
import sys
from importlib.metadata import EntryPoint
sys.path.append(sys.argv.pop(1))
entry = sys.argv.pop(1)
sys.argv[0] = sys.argv.pop(1)
sys.exit(EntryPoint(sys.argv[0], entry, 'console_scripts').load()())
"""


def pin(spec: dict) -> tuple[str, str]:
    from .mcp_install import check_id
    check_id(spec, "PyPI")
    if set(spec) - FIELDS:
        raise ValueError("a PyPI MCP entry takes id, pypi, sha256, bin and args")
    match = REQUIREMENT.fullmatch(spec["pypi"]) if isinstance(spec["pypi"], str) else None
    if not match:
        raise ValueError('a PyPI MCP entry needs "pypi": "name==exact.version"')
    name, version = match.groups()
    version = Version(version)
    hashes = spec.get("sha256")
    if isinstance(hashes, str):
        hashes = [hashes]
    if not isinstance(hashes, list) or not hashes or any(
        not isinstance(digest, str) or not SHA256.fullmatch(digest) for digest in hashes
    ):
        raise ValueError("a PyPI MCP entry needs a wheel sha256 or a list of wheel hashes")
    if "bin" in spec and not (isinstance(spec["bin"], str) and re.fullmatch(r"[\w.-]+", spec["bin"])):
        raise ValueError("a PyPI MCP entry's bin must name a console script")
    args = spec.get("args", [])
    if not isinstance(args, list) or any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("a PyPI MCP entry's args must be literal strings")
    if spec.get("transport", "stdio") != "stdio":
        raise ValueError("only stdio MCP servers are available")
    return canonicalize_name(name), str(version)


def approved(spec: dict) -> list[str]:
    value = spec["sha256"]
    return [value] if isinstance(value, str) else value


def wheel_for(spec: dict, name: str, version: str) -> tuple[str, str, str]:
    with urlopen(f"{INDEX}/pypi/{name}/{version}/json", timeout=60) as response:
        files = json.load(response)["urls"]
    ranks = {tag: index for index, tag in enumerate(sys_tags())}
    candidates = []
    for item in files:
        filename = item["filename"]
        digest = item["digests"]["sha256"]
        if item["packagetype"] != "bdist_wheel" or digest not in approved(spec):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.!+-]+\.whl", filename):
            continue
        wheel_name, wheel_version, _, tags = parse_wheel_filename(filename)
        rank = min((ranks[tag] for tag in tags if tag in ranks), default=len(ranks))
        if (wheel_name, str(wheel_version)) == (name, version) and rank < len(ranks):
            candidates.append((rank, filename, digest, item["url"]))
    if not candidates:
        raise ValueError(f"kit import: {name}=={version} has no approved compatible wheel; "
                         "source distributions are refused")
    _, filename, digest, url = min(candidates)
    if (urlsplit(url).scheme, urlsplit(url).netloc) != ("https", "files.pythonhosted.org"):
        raise ValueError("kit import: expected a PyPI wheel URL")
    return filename, digest, url


def install(target: Path, spec: dict, name: str, version: str) -> None:
    uv = shutil.which("uv")
    if uv is None:
        raise ValueError("kit import: install uv to import a PyPI MCP server")
    filename, digest, url = wheel_for(spec, name, version)
    site = target / "site"
    python = str(Path(sys.executable).resolve())
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "SSL_CERT_FILE", "SSL_CERT_DIR")
           if key in os.environ}
    with TemporaryDirectory(prefix=".wheel-", dir=target) as scratch:
        wheel = Path(scratch) / filename
        actual = hashlib.sha256()
        with urlopen(url, timeout=60) as response, wheel.open("wb") as stream:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                actual.update(chunk)
                stream.write(chunk)
        if actual.hexdigest() != digest:
            raise ValueError("kit import: downloaded wheel does not match the reviewed sha256")
        done = subprocess.run(
            [uv, "pip", "install", "--no-config", "--no-cache", "--no-build",
             "--no-python-downloads", "--default-index", f"{INDEX}/simple",
             "--python", python, "--target", str(site), str(wheel)],
            cwd=scratch, env=env, capture_output=True, timeout=600,
        )
        if done.returncode:
            raise ValueError(f"kit import: uv could not install {name}=={version} with wheels only: "
                             + done.stderr.decode(errors="replace").strip())
    distributions = list(Distribution.discover(name=name, path=[str(site)]))
    if len(distributions) != 1 or Version(distributions[0].version) != Version(version):
        raise ValueError("kit import: the installed distribution does not match the reviewed version")
    scripts = {entry.name: entry.value for entry in distributions[0].entry_points
               if entry.group == "console_scripts"}
    chosen = spec.get("bin")
    if chosen is None and len(scripts) == 1:
        chosen = next(iter(scripts))
    entry = scripts.get(chosen)
    if not isinstance(entry, str) or not ENTRY.fullmatch(entry):
        raise ValueError("kit import: PyPI MCP server needs one console script; select it with bin")
    record = {"pypi": spec["pypi"], "sha256": digest, "python": python, "entry": entry, "bin": chosen}
    (target / "install.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def command(target: Path, spec: dict) -> list[str]:
    try:
        record = json.loads((target / "install.json").read_text(encoding="utf-8"))
        python, entry, script = record["python"], record["entry"], record["bin"]
        site = target / "site"
        if (record["pypi"] != spec["pypi"] or record["sha256"] not in approved(spec)
                or not isinstance(script, str) or ("bin" in spec and script != spec["bin"])
                or not isinstance(python, str) or not Path(python).is_absolute()
                or not isinstance(entry, str) or not ENTRY.fullmatch(entry)
                or site.is_symlink() or not site.is_dir()):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("this PyPI MCP install does not match its reviewed pin; import the kit again") from None
    return [python, "-I", "-S", "-c", BOOTSTRAP, str(site), entry, script, *spec.get("args", [])]
