"""Install reviewed kit text from Git objects without checking out upstream code."""

from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .home import home_for
from .refusals import Parser, refuse

NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
COMMIT = re.compile(r"[0-9a-f]{40}")
SOURCE = re.compile(r"https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+")
FILE_CAP = 256 * 1024
DRAFT_CAP = 4 * 1024 * 1024
FILE_COUNT_CAP = 400
SKILL_FILE = re.compile(r"skills/[a-z0-9-]+/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.md")


def _manifest(path: Path, unsigned: bool = False) -> tuple[dict, list[str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        source = data["source"]
        review = data["review"]
        description = data["description"]
        if not unsigned and review.get("state") == "unread":
            raise ValueError(
                "kit import: this manifest is unread. Read each listed file at its pinned commit, "
                "then record the review with `kit sign MANIFEST --read-by NAME --note TEXT`"
            )
        if (
            data["version"] != 1
            or not NAME.fullmatch(data["id"])
            or not SOURCE.fullmatch(source["url"])
            or not COMMIT.fullmatch(source["commit"])
            or not source["license"].strip()
            or not description.isprintable()
            or len(description) > 200
            or (not unsigned and (
                not review["by"].strip()
                or not review["notes"].strip()
                or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", review["at"])
            ))
            or data["script_count"] != 0
            or not isinstance(data["hands"], list)
            or not isinstance(data["mcp_servers"], list)
            or not isinstance(data["requirements"], dict)
        ):
            raise ValueError("expected a reviewed version 1 text kit")
        files = ["LICENSE"]
        for skill in data["skills"]:
            name = skill["id"]
            paths = skill["files"]
            if (not NAME.fullmatch(name) or not isinstance(paths, list)
                    or f"skills/{name}/SKILL.md" not in paths):
                raise ValueError("each skill needs its own SKILL.md")
            for file in paths:
                if not SKILL_FILE.fullmatch(file) or not file.startswith(f"skills/{name}/"):
                    raise ValueError("kit files must be Markdown within their skill")
                files.append(file)
        if (len(files) < 2 and not data["mcp_servers"]) or len(files) != len(set(files)):
            raise ValueError("expected at least one skill or MCP server and unique file paths")
        from .mcp_install import pin
        from .mcp_keys import names
        for spec in data["mcp_servers"]:
            if isinstance(spec, dict):
                pin(spec)
                names(spec)
                if unsigned and "key" in spec:
                    raise ValueError('declare MCP key names in "keys", a list of environment variable names')
        ids = [spec.get("id") for spec in data["mcp_servers"] if isinstance(spec, dict)]
        if len(ids) != len(set(map(repr, ids))):
            raise ValueError("each MCP server in a kit needs its own id")
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("invalid kit manifest") from exc
    return data, files


def _git(repo: Path, *args: str) -> bytes:
    # Ignore ambient Git configuration and credentials during public import.
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="https")
    return subprocess.run(
        ["git", "-C", str(repo), *args], env=env, check=True,
        capture_output=True, timeout=60,
    ).stdout


def _fetch(repo: Path, url: str, commit: str) -> None:
    _git(repo, "init", "--bare", "--quiet", "--template=")
    _git(repo, "-c", "http.followRedirects=false", "fetch", "--depth=1", "--no-tags",
         "--no-recurse-submodules", url, commit)
    if _git(repo, "rev-parse", "FETCH_HEAD^{commit}").decode().strip() != commit:
        raise ValueError("upstream did not return the reviewed commit")


def _read_file(repo: Path, commit: str, file: str) -> bytes:
    """One listed file's text at the commit; anything but a small regular text file refuses."""
    entry = _git(repo, "ls-tree", "-z", "-l", commit, "--", file)
    match = re.fullmatch(rb"100644 blob [0-9a-f]{40} +(\d+)\t(.*)\0", entry, re.S)
    if not match or match.group(2) != file.encode():
        raise ValueError(f"expected a regular, non-executable file at {file}")
    if int(match.group(1)) > FILE_CAP:
        raise ValueError(f"{file} is over the {FILE_CAP}-byte file cap")
    content = _git(repo, "show", f"{commit}:{file}")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"expected text at {file}") from None
    if "\0" in text:
        raise ValueError(f"expected text at {file}")
    return content


def _install(root: Path, manifest: Path) -> Path:
    data, files = _manifest(manifest)
    source = data["source"]
    target = root / "kits" / data["id"] / source["commit"]
    if any(path.is_symlink() for path in (target.parent.parent, target.parent, target)):
        raise ValueError("kit directories must not be symlinks")
    target.parent.mkdir(parents=True, exist_ok=True)

    def installed() -> bool:
        if not target.exists():
            return False
        if _manifest(target / "manifest.json")[0] != data:
            raise ValueError("this kit version already has a different manifest")
        return True

    if installed():
        _repair_pypi(target, data["mcp_servers"])
        return target
    with TemporaryDirectory(prefix=".import-", dir=target.parent) as temporary:
        scratch = Path(temporary)
        repo = scratch / "source.git"
        repo.mkdir()
        _fetch(repo, source["url"], source["commit"])
        payload = scratch / "payload"
        payload.mkdir()
        for file in files:
            content = _read_file(repo, source["commit"], file)
            destination = payload / file
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        from .mcp_install import install
        install(payload, data["mcp_servers"])
        (payload / "manifest.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        try:
            payload.rename(target)
        except OSError:
            if not installed():
                raise
    return target


def _repair_pypi(target: Path, specs: list) -> None:
    from . import mcp_install, mcp_pypi

    entries = [spec for spec in specs if isinstance(spec, dict) and "pypi" in spec]
    if not entries:
        return
    base = target / "mcp"
    if base.is_symlink():
        raise ValueError("kit directories must not be symlinks")
    # Concurrent reimports serialize under the version; a failed fetch leaves
    # every existing server in place. Rebuild only the damaged PyPI server.
    fd = os.open(target / ".repair.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for spec in entries:
            destination = base / spec["id"]
            try:
                mcp_pypi.command(destination, spec)
            except ValueError:
                with TemporaryDirectory(prefix=".repair-", dir=target) as scratch:
                    staged = Path(scratch)
                    mcp_install.install(staged, [spec])
                    base.mkdir(exist_ok=True)
                    backup = staged / "previous"
                    if destination.exists() or destination.is_symlink():
                        destination.rename(backup)
                    try:
                        (staged / "mcp" / spec["id"]).rename(destination)
                    except OSError:
                        if backup.exists() or backup.is_symlink():
                            backup.rename(destination)
                        raise


def _installed(root: Path):
    for path in sorted((root / "kits").glob("*/*/manifest.json")):
        if not NAME.fullmatch(path.parent.parent.name) or not COMMIT.fullmatch(path.parent.name):
            continue
        if any(parent.is_symlink() for parent in (path, *list(path.parents)[:3])):
            continue
        try:
            data, files = _manifest(path)
        except (ValueError, OSError):
            continue
        if data["id"] == path.parent.parent.name and data["source"]["commit"] == path.parent.name:
            yield path, data, files


ADD_LINE = (
    "To add a kit from a link: `brnrd runtime kit draft <url>`, read every listed file at its pinned "
    "commit, `kit sign` with what you found, then `kit import`.\n"
)


def wake_text(root: Path) -> str:
    installed = list(_installed(root))
    lines = [
        f"kit {data['id']} @ {data['source']['commit'][:12]} — {data['description']}"
        for _, data, _ in installed
    ]
    from .mcp import servers
    names = sorted({server.name for server in servers(root, installed)})
    if names:
        lines.append("MCP servers (use `brnrd runtime mcp list` for versions): " + ", ".join(names))
    if not lines:
        return "\n" + ADD_LINE
    return "\nInstalled kits (use `brnrd runtime kit list` for file paths)\n" + "\n".join(lines) + "\n" + ADD_LINE


LICENCES = (
    ("MIT", ("permission is hereby granted, free of charge",)),
    ("Apache-2.0", ("apache license", "version 2.0")),
    ("GPL-3.0-only", ("gnu general public license", "version 3")),
    ("MPL-2.0", ("mozilla public license", "2.0")),
    ("Unlicense", ("this is free and unencumbered software released into the public domain",)),
    ("ISC", ("permission to use, copy, modify, and/or distribute this software for any purpose",)),
    ("BSD-3-Clause", ("redistribution and use in source and binary forms", "neither the name")),
    ("BSD-2-Clause", ("redistribution and use in source and binary forms",)),
)
SCRIPT_NAME = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:sh|bash|zsh|py|js|mjs|ts|rb|pl|ps1))(?![\w-])")
FRONT_KEYS = ("requires", "requirements", "dependencies", "compatibility", "allowed-tools",
              "binaries", "env", "keys", "mcp")
PLACEHOLDER = "DRAFT: say when to reach for this kit"


def _licence(text: str) -> str:
    low = " ".join(text.lower().split())
    for code, needles in LICENCES:
        if all(needle in low for needle in needles):
            return code
    return "unknown"


def _safe_path(path: str) -> bool:
    parts = path.split("/")
    return (bool(path) and path.isprintable() and "\\" not in path and not path.startswith("/")
            and all(part not in ("", ".", "..", ".git") for part in parts))


def _front_matter(text: str) -> dict[str, object]:
    """The few requirement keys a SKILL.md front matter names; read as data, never evaluated."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    found: dict[str, object] = {}
    key = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.fullmatch(r"([A-Za-z][\w-]*):\s*(.*)", line)
        if match:
            key, value = match.group(1).lower(), match.group(2).strip()
            if key in FRONT_KEYS and value:
                if value.startswith("[") and value.endswith("]"):
                    found[key] = [v.strip().strip("\"'") for v in value[1:-1].split(",") if v.strip()]
                else:
                    found[key] = value.strip("\"'")
            elif key in FRONT_KEYS:
                found[key] = []
            else:
                key = None
        elif key in FRONT_KEYS and re.fullmatch(r"\s+-\s+.*", line) and isinstance(found.get(key), list):
            found[key].append(line.split("-", 1)[1].strip().strip("\"'"))
    return {k: v for k, v in found.items() if v}


def _default_id(url: str) -> str:
    name = url.rsplit("/", 1)[1].removesuffix(".git").lower()
    return re.sub(r"[^a-z0-9]+", "-", name).strip("-") or "kit"


def _head(repo: Path, url: str) -> str:
    _git(repo, "init", "--bare", "--quiet", "--template=")
    out = _git(repo, "-c", "http.followRedirects=false", "ls-remote", url, "HEAD").decode()
    commit = out.split("\t", 1)[0].strip()
    if not COMMIT.fullmatch(commit):
        raise ValueError("kit draft: the source did not name a head commit")
    return commit


def _draft(root: Path, url: str, commit: str | None, kit_id: str | None) -> dict:
    if not SOURCE.fullmatch(url.removesuffix("/")):
        raise ValueError("kit draft: only https://github.com/<owner>/<repo> sources are accepted")
    url = url.removesuffix("/")
    kit_id = kit_id or _default_id(url)
    if not NAME.fullmatch(kit_id):
        raise ValueError("kit draft: --id must be lowercase words joined by hyphens")
    if commit is not None and not COMMIT.fullmatch(commit):
        raise ValueError("kit draft: --commit must be the full 40-character sha")
    staging = root / "kits"
    staging.mkdir(parents=True, exist_ok=True)
    if staging.is_symlink():
        raise ValueError("kit directories must not be symlinks")
    with TemporaryDirectory(prefix=".draft-", dir=staging) as temporary:
        repo = Path(temporary) / "source.git"
        repo.mkdir()
        if commit is None:
            commit = _head(repo, url)
        _fetch(repo, url, commit)
        return _inspect(repo, url, commit, kit_id)


def _inspect(repo: Path, url: str, commit: str, kit_id: str) -> dict:
    listing = _git(repo, "ls-tree", "-r", "-z", "-l", commit).split(b"\0")
    entries: dict[str, tuple[str, str, int]] = {}
    unreadable = 0
    for raw in listing:
        if not raw:
            continue
        match = re.fullmatch(rb"(\d+) (\w+) [0-9a-f]{40} +(-|\d+)\t(.*)", raw, re.S)
        if not match:
            unreadable += 1
            continue
        try:
            path = match.group(4).decode("utf-8")
        except UnicodeDecodeError:
            unreadable += 1
            continue
        size = 0 if match.group(3) == b"-" else int(match.group(3))
        entries[path] = (match.group(1).decode(), match.group(2).decode(), size)

    warnings: list[str] = []
    if unreadable:
        warnings.append(f"{unreadable} tree entries had names that are not UTF-8 and were left out")
    skills_dirs = sorted(p.split("/")[1] for p in entries if re.fullmatch(r"skills/[^/]+/SKILL\.md", p))
    for path in sorted(entries):
        if path.endswith("SKILL.md") and not re.fullmatch(r"skills/[^/]+/SKILL\.md", path):
            warnings.append(f"{path} is a SKILL.md outside skills/<name>/ and is not part of the draft")

    left: list[tuple[str, str]] = []  # (path, reason)
    skills: list[dict] = []
    total = 0
    count = 0
    texts: dict[str, str] = {}
    for name in skills_dirs:
        if not NAME.fullmatch(name):
            warnings.append(f"skills/{name} is not a lowercase hyphenated name and was left out")
            left.extend((p, "unsafe_path") for p in entries if p.startswith(f"skills/{name}/"))
            continue
        files = []
        for path in sorted(p for p in entries if p.startswith(f"skills/{name}/")):
            mode, kind, size = entries[path]
            reason = None
            if mode == "120000":
                reason = "symlink"
            elif kind != "blob":
                reason = "submodule"
            elif not _safe_path(path):
                reason = "unsafe_path"
            elif mode != "100644":
                reason = "executable"
            elif not SKILL_FILE.fullmatch(path):
                reason = "not_markdown"
            elif size > FILE_CAP:
                reason = "too_large"
            if reason is None:
                content = _git(repo, "show", f"{commit}:{path}")
                try:
                    text = content.decode("utf-8")
                except UnicodeDecodeError:
                    text = "\0"
                if "\0" in text:
                    reason = "not_text"
                else:
                    texts[path] = text
            if reason:
                left.append((path, reason))
                continue
            total += size
            count += 1
            if total > DRAFT_CAP or count > FILE_COUNT_CAP:
                raise ValueError(
                    f"kit draft: the skill files pass the draft cap ({FILE_COUNT_CAP} files, {DRAFT_CAP} bytes)"
                )
            files.append(path)
        if f"skills/{name}/SKILL.md" in files:
            skills.append({"id": name, "files": files})
        else:
            warnings.append(f"skills/{name} has no readable SKILL.md and was left out")
            left.extend((p, "no_skill_file") for p in files)
    if not skills:
        raise ValueError("kit draft: no folder under skills/ holds a SKILL.md at that commit")

    # Scripts the text names, whether or not the tree holds them.
    named = []
    for path, text in sorted(texts.items()):
        for script in sorted(set(SCRIPT_NAME.findall(text))):
            named.append({"file": path, "script": script, "in_tree": script in entries})
    for item in named:
        if not item["in_tree"] and "/" not in item["script"]:
            continue  # a bare name such as gtag.js or Next.js is recorded, not warned about
        warnings.append(
            f"{item['file']} names the script {item['script']}"
            + (" (it is in the tree and was left out)" if item["in_tree"] else " (it is not in the tree)")
            + "; no script is installed or run"
        )

    by_extension: dict[str, int] = {}
    reasons: dict[str, int] = {}
    for path, reason in left:
        extension = os.path.splitext(path)[1].lower() or "(none)"
        by_extension[extension] = by_extension.get(extension, 0) + 1
        reasons[reason] = reasons.get(reason, 0) + 1
    outside = [p for p, (m, k, _) in entries.items()
               if not p.startswith("skills/") and os.path.splitext(p)[1].lower() in SCRIPT_EXTENSIONS]
    # Scripts anywhere else in the tree are not in the scope above; say how many.
    left_out = {
        "scope": f"files inside the {len(skills)} listed skill folders; scripts elsewhere in the tree are counted in outside_scope",
        "count": len(left),
        "by_extension": dict(sorted(by_extension.items())),
        "reasons": dict(sorted(reasons.items())),
        "paths": sorted(p for p, _ in left)[:200],
        "named_in_text": named,
        "outside_scope": {"scripts": len(outside)},
    }

    licence = "unknown"
    entry = entries.get("LICENSE")
    if entry and entry[0] == "100644" and entry[1] == "blob" and entry[2] <= FILE_CAP:
        try:
            licence = _licence(_read_file(repo, commit, "LICENSE").decode("utf-8"))
        except ValueError:
            licence = "unknown"
    else:
        warnings.append("there is no regular LICENSE file at the root; import needs one")
    if licence == "unknown":
        warnings.append("the licence was not identified from the LICENSE file")

    declarations = []
    scanned = 0
    for path in sorted(entries):
        mode, kind, size = entries[path]
        if mode != "100644" or kind != "blob" or not path.endswith(".json") or size > FILE_CAP:
            continue
        if scanned >= 60 and os.path.basename(path) not in ("mcp.json", ".mcp.json"):
            continue
        scanned += 1
        try:
            data = json.loads(_git(repo, "show", f"{commit}:{path}"))
        except (ValueError, UnicodeDecodeError):
            continue
        block = data.get("mcpServers") if isinstance(data, dict) else None
        if block is None and os.path.basename(path) in ("mcp.json", ".mcp.json") and isinstance(data, dict):
            block = data.get("servers", data)
        if isinstance(block, dict) and block:
            declarations.append({"path": path, "servers": block})
            warnings.append(
                f"{path} declares MCP servers ({', '.join(sorted(map(str, block)))}); "
                "they are copied as data under mcp_declarations, import ignores them and nothing is started"
            )

    suggested = {}
    for skill in skills:
        found = _front_matter(texts.get(f"skills/{skill['id']}/SKILL.md", ""))
        if found:
            suggested[skill["id"]] = found

    requirements = {
        "import": {"keys": [], "network": ["github.com"], "binaries": ["git"]},
        "use": {"keys": [], "network": [], "binaries": []},
    }
    if suggested:
        requirements["suggested"] = suggested
    return {
        "version": 1,
        "id": kit_id,
        "description": PLACEHOLDER,
        "source": {"url": url, "commit": commit, "license": licence},
        "skills": skills,
        "hands": [],
        "mcp_servers": [],
        "mcp_declarations": declarations,
        "requirements": requirements,
        "script_count": 0,
        "left_out": left_out,
        "warnings": warnings,
        "review": {"state": "unread"},
    }


SCRIPT_EXTENSIONS = (".sh", ".bash", ".zsh", ".py", ".js", ".mjs", ".ts", ".rb", ".pl", ".ps1")


def _write_new(path: Path, data: dict) -> None:
    text = json.dumps(data, indent=2) + "\n"
    if path.is_symlink() or path.exists():
        raise ValueError(f"kit draft: {path} already exists; choose another --out")
    path.write_text(text, encoding="utf-8")


def _sign(root: Path, manifest: Path, by: str, note: str) -> dict:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    review = data.get("review") if isinstance(data, dict) else None
    if not isinstance(review, dict) or review.get("state") != "unread":
        raise ValueError("kit sign: only a manifest marked unread can be signed")
    if not by.strip() or not note.strip():
        raise ValueError("kit sign: --read-by and --note must say who read it and what they found")
    _, files = _manifest(manifest, unsigned=True)
    if data["description"] == PLACEHOLDER:
        raise ValueError("kit sign: write the kit's description first; it is shown at every wake")
    left = data.get("left_out", {}).get("paths", [])
    listed = [p for p in left if p in files]
    unsaid = [p for p in listed if p not in note]
    if unsaid:
        raise ValueError(
            f"kit sign: {unsaid[0]} was left out of the draft and is now listed; "
            "name it in --note and say why it is safe to install"
        )
    source = data["source"]
    staging = root / "kits"
    staging.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".sign-", dir=staging) as temporary:
        repo = Path(temporary) / "source.git"
        repo.mkdir()
        _fetch(repo, source["url"], source["commit"])
        for file in files:
            _read_file(repo, source["commit"], file)
    data["review"] = {
        "state": "read",
        "by": by.strip(),
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": source["commit"],
        "notes": note.strip(),
    }
    return data


def main(argv: list[str]) -> int:
    parser = Parser(verb="kit", prog="brnrd runtime kit")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="import a reviewed manifest from disk")
    importer.add_argument("manifest", type=Path)
    listing = commands.add_parser("list", help="show installed kits and skill paths")
    drafter = commands.add_parser("draft", help="draft an unread manifest from a GitHub source")
    drafter.add_argument("url")
    drafter.add_argument("--commit")
    drafter.add_argument("--id")
    drafter.add_argument("--out", type=Path)
    signer = commands.add_parser("sign", help="record that a drafted manifest was read")
    signer.add_argument("manifest", type=Path)
    signer.add_argument("--read-by", required=True)
    signer.add_argument("--note", required=True)
    for command in (importer, listing, drafter, signer):
        command.add_argument("--home")
    args = parser.parse_args(argv)
    try:
        root = home_for(args.home).root
        if args.command == "import":
            print(_install(root, args.manifest))
        elif args.command == "draft":
            data = _draft(root, args.url, args.commit, args.id)
            out = args.out or Path(f"{data['id']}-draft.json")
            _write_new(out, data)
            print(out)
        elif args.command == "sign":
            data = _sign(root, args.manifest, args.read_by, args.note)
            temporary = args.manifest.with_name(f".{args.manifest.name}.signing")
            temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            temporary.replace(args.manifest)
            print(args.manifest)
        else:
            for path, data, files in _installed(root):
                print(f"{data['id']} @ {data['source']['commit']} — {data['description']}")
                for file in files:
                    print(f"  {path.parent / file}")
    except subprocess.CalledProcessError as exc:
        return refuse("kit", exc.stderr.decode(errors="replace").strip() or str(exc))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return refuse("kit", exc)
    return 0
