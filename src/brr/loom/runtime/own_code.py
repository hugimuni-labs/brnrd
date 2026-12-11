"""``lib list``'s first lines: this install's own code, and how a change to it travels.

A resident asked where its code lives had to go looking (#3075). The facts sit on disk:
``~/.brnrd/launcher-source`` names the checkout the shim imports, its ``origin`` is the
upstream repo, and the loom's update poll leaves main's tip in it. The operator's fork is a
library repo with the upstream's name under another owner; it counts only when the brnrd App
covers it, which only the relay can say, so that one fact is a mint (cached as ``forge-token
--repo`` caches it). The wake keeps one line about main and points here; nothing here is
read at every wake.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from . import entry as launcher
from .library import Entry, _git, _home_short, repo_key, repo_url

PREFIX = "own code"


def source(root: Path | None = None) -> Path | None:
    """The checkout this install runs, as the installer recorded it; None for a wheel or npm install."""
    try:
        text = ((root or launcher.root()) / "launcher-source").read_text(encoding="utf-8")
        found = Path(json.loads(text)["source"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found if (found / ".git").exists() else None


def _read(folder: Path, *args: str) -> str:
    proc = _git(folder, *args)
    return proc.stdout.strip() if proc is not None and proc.returncode == 0 else ""


def main_tip(folder: Path) -> str:
    """Main's tip as this checkout last fetched it: ``origin/main`` (a release install's
    poll writes it), else the dev poll's ``FETCH_HEAD`` when it names main. Never fetches."""
    tip = _read(folder, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}")
    if tip:
        return tip
    try:
        fetched = folder / _read(folder, "rev-parse", "--git-path", "FETCH_HEAD")
        rows = fetched.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for text in rows:
        sha, _tab, rest = text.partition("\t")
        if "branch 'main' of" in rest:
            return sha.strip()
    return ""


def against_main(folder: Path, head: str, tip: str) -> str:
    if not tip:
        return "main not fetched yet (the loom's update poll fetches it)"
    if tip == head:
        return f"main {tip[:8]}, nothing behind"
    behind = _read(folder, "rev-list", "--count", f"{head}..{tip}") or "?"
    ahead = _read(folder, "rev-list", "--count", f"{tip}..{head}") or "?"
    parts = [f"main {tip[:8]}, nothing behind" if behind == "0"
             else f"main {tip[:8]} is {behind} commit{'s' * (behind != '1')} ahead, not loaded"]
    if ahead != "0":
        parts.append(f"{ahead} local commit{'s' * (ahead != '1')} not on main")
    return "; ".join(parts)


def _slug(url: str) -> str:
    """``owner/name`` of a repo URL as written (the key lowercases; the relay and a reader get the spelling)."""
    key = repo_key(url) or ""
    path = key.removeprefix("repo:").partition("/")[2]
    text = url.strip().removesuffix("/").removesuffix(".git")
    return text[len(text) - len(path):] if text.lower().endswith(path) and path else path


def forks(found: list[Entry], upstream: str) -> list[Entry]:
    """Library repos with the upstream's name under another owner on the same host."""
    up = repo_key(upstream)
    if up is None:
        return []
    host, _slash, path = up.removeprefix("repo:").partition("/")
    name = path.rpartition("/")[2]
    out = []
    for entry in found:
        key = repo_key(entry.source) if entry.source else None
        if key is None or key == up:
            continue
        e_host, _slash, e_path = key.removeprefix("repo:").partition("/")
        if e_host == host and e_path.rpartition("/")[2] == name:
            out.append(entry)
    return out


def app_check(home) -> Callable[[str], str]:
    """``slug -> ""`` when the brnrd App covers the repo, else why not, asked of the relay."""
    from .config import load_config
    from .gates import forge_token, state_dir

    def check(slug: str) -> str:
        try:
            state = state_dir(home.root, load_config(home.root))
        except Exception as exc:  # a broken config is a reason, not a crash of the listing
            return f"not known: {exc}"
        if state is None:
            return "not known: this install has no relay gate"
        try:
            forge_token(state, repo=slug)
        except Exception as exc:
            return str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        return ""
    return check


def lines(found: list[Entry], *, root: Path | None = None,
          covers: Callable[[str], str] | None = None) -> list[str]:
    """The own-code block, or one line saying there is no checkout to point at."""
    folder = source(root)
    if folder is None:
        return [f"{PREFIX}: no source checkout recorded (installed from a package); "
                "upstream is https://github.com/hugimuni-labs/brnrd"]
    shown = _home_short(str(folder))
    origin = _read(folder, "remote", "get-url", "origin")
    key = repo_key(origin) if origin else None
    upstream = repo_url(key) if key else (origin or "no origin remote")
    head = _read(folder, "rev-parse", "HEAD")
    branch = _read(folder, "branch", "--show-current") or "no branch"
    out = [f"{PREFIX}: {shown}, a clone of {upstream}",
           f"{PREFIX} loaded: {head[:8]} on {branch}; {against_main(folder, head, main_tip(folder))}"]
    covered, refused = [], []
    for fork in forks(found, origin) if origin else []:
        slug = _slug(fork.source)
        why = covers(slug) if covers is not None else "not checked"
        (refused if why else covered).append((fork, slug, why))
    for fork, slug, _why in covered:
        out.append(f"{PREFIX} fork: library repo {fork.name} ({upstream.rpartition('/')[0].rpartition('/')[0]}/{slug}); "
                   "the brnrd App covers it, so publish can push a branch there")
    for fork, slug, why in refused:
        out.append(f"{PREFIX} fork: library repo {fork.name} ({slug}) is not usable: {why}")
    out.append(f"{PREFIX} change here: commit on a branch in {shown}, then `brnrd update` loads it "
               "(and keeps merging main into it); the checkout must stay committed to move")
    if covered:
        fork, slug, _why = covered[0]
        target = _slug(origin)
        out.append(f"{PREFIX} change upstream: seat `repo: {fork.name}`, fetch {upstream} main and branch "
                   f"from it, `{launcher.VERB} publish {fork.name}`, then open a pull request from "
                   f"{slug.partition('/')[0]}:<branch> to {target} with a login that can act there "
                   "(the App's token covers only the fork)")
    else:
        out.append(f"{PREFIX} change upstream: needs a fork of {upstream} that the brnrd App covers; "
                   f"register it with `{launcher.VERB} lib add <name> <fork url> --kind known ...`")
    return out
