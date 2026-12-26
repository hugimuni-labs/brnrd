"""A self is a git repo. ``init`` seeds it once; a room is a clone, not a worktree.

The wake recipe lives in the self after the copy (``seed/core/loom/wake``).
The runtime adds the current thread's wish projection to the recipe's output.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import seed_config
from .home import is_git
from .tally import measured_run

# Pinned parent git must not retarget a self. 10-readme does the opposite
# on purpose: a bare-repo hook finds the repo through GIT_DIR.
_PINNED_GIT = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
)

STATUSES = ("open", "live", "dormant", "settled", "retired")
TENSES = ("plan", "reference")
STATUS_WHY = "open|live|dormant|settled|retired"
TENSE_WHY = "plan|reference"
_EXECUTABLES = (
    "core/loom/wake",
    "core/loom/index",
    "core/immune.d/10-readme",
    "core/immune.d/20-labels",
    "core/immune.d/30-index",
    "core/immune.d/40-guards",
    "core/immune.d/40-links",
    "core/immune.d/45-scars",
    "core/immune.d/55-floor",
)

AUTHOR_NAME = "brnrd-loom"
AUTHOR_EMAIL = "loom@localhost"


class ReadmeError(ValueError):
    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


class SelfError(RuntimeError):
    """A self operation refused. The message is the reason, already specific."""


def seed_root() -> Path:
    return Path(__file__).resolve().parent / "seed"


def identity_source() -> Path:
    """The product's character, seeded once as ``core/identity.md``.

    The daemon's inject stack reads the same file, so there is one copy.
    """
    return Path(__file__).resolve().parents[2] / "prompts" / "identity-core.md"


def identity_note(self_dir: Path) -> str:
    """What a newcomer is told once the self is seeded, in their words, not the loom's.

    A room clones the self's main, so an edit counts once it is committed there;
    every wake then reads ``core/identity.md`` whole, from that clone.
    """
    return (f"{self_dir / 'core' / 'identity.md'} says who brnrd is. Edit it or replace it, "
            f"then save it: brnrd keeps the history of {self_dir}, and reads it again each time it starts work.")


def _interpreter_bin() -> str:
    """This interpreter's own bin directory, unresolved so a venv keeps its ``bin/python3``."""
    return os.path.dirname(os.path.abspath(sys.executable))


def _python_on_path(env: dict[str, str]) -> dict[str, str]:
    """Put this interpreter's bin first on PATH, in place.

    Every script brnrd starts by its shebang (``#!/usr/bin/env python3``) — fuel
    probes, body and index recipes, connector doors, and the git hooks that run
    the self's ``core/immune`` and ``core/immune.d/*`` — then resolves ``python3``
    to the interpreter brnrd runs on, not to a system python that cannot import
    brr. A fresh macOS account has only ``/usr/bin/python3`` 3.9 on its login PATH.
    """
    env["PATH"] = _interpreter_bin() + os.pathsep + (env.get("PATH") or os.defpath)
    return env


def _env_without_pin() -> dict[str, str]:
    env = os.environ.copy()
    for key in _PINNED_GIT:
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Resolved rebases keep their message without waiting on an editor.
    env["GIT_EDITOR"] = "true"
    env["GIT_SEQUENCE_EDITOR"] = "true"
    return _python_on_path(env)


def git(cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None,
        input: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        proc = measured_run(
            ["git", "-c", "commit.gpgsign=false", *args], cwd=cwd,
            env=_env_without_pin() if env is None else env,
            input=input, capture_output=True, text=True, timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise SelfError(f"git {' '.join(args)} timed out") from exc
    if check and proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise SelfError(f"git {' '.join(args)} ({cwd}) -> {proc.returncode}: {detail}")
    return proc


# A forge's browse path for a folder on main; an origin elsewhere has no link.
_FORGES = {"github.com": "tree/main", "gitlab.com": "-/tree/main", "codeberg.org": "src/branch/main"}
_ORIGIN = re.compile(r"(?:(?:https?|ssh)://)?(?:[^@/]+@)?([^/:@]+)(?::\d+)?[:/]([^/]+)/([^/]+?)(?:\.git)?/?")


def forge_threads(self_dir: Path) -> str | None:
    """The self's threads folder on the forge its origin names, credentials dropped."""
    if not is_git(self_dir):
        return None
    url = git(self_dir, "remote", "get-url", "origin", check=False).stdout.strip()
    m = _ORIGIN.fullmatch(url)
    if not m or m[1].lower() not in _FORGES:
        return None
    return f"https://{m[1].lower()}/{m[2]}/{m[3]}/{_FORGES[m[1].lower()]}/threads"

def _segment(value: str, what: str | None = None) -> str | None:
    if (
        not value
        or value in {".", ".."}
        or "/" in value
        or "\\" in value
        or "\x00" in value
    ):
        if what is not None:
            raise SelfError(f"{what} is not a single path segment: {value!r}")
        return None
    return value


def _key_ok(key: str) -> bool:
    if not key or not key[0].isalpha():
        return False
    return all(ch.isalnum() or ch in "-_" for ch in key)


def _unquote(value: str) -> str:
    if value.startswith('"') or value.endswith('"'):
        if len(value) < 2 or value[0] != '"' or value[-1] != '"' or '"' in value[1:-1]:
            raise ReadmeError(f"unclosed quote: {value}")
        return value[1:-1]
    return value


def _parse_list(value: str, key: str) -> list[str]:
    if not value.endswith("]"):
        raise ReadmeError(f"list unclosed: {key}")
    inner = value[1:-1].strip()
    if inner == "":
        return []
    items: list[str] = []
    for part in inner.split(","):
        piece = part.strip()
        if piece == "":
            raise ReadmeError(f"list malformed: {key}")
        items.append(_unquote(piece))
    return items


def _require(data: dict) -> None:
    ident = data.get("id")
    if not isinstance(ident, str) or ident == "":
        raise ReadmeError("id missing")
    status = data.get("status")
    if not isinstance(status, str) or status == "":
        raise ReadmeError("status missing")
    if status not in STATUSES:
        raise ReadmeError(f"status {status} is not one of {STATUS_WHY}")
    tense = data.get("tense")
    if not isinstance(tense, str) or tense == "":
        raise ReadmeError("tense missing")
    if tense not in TENSES:
        raise ReadmeError(f"tense {tense} is not one of {TENSE_WHY}")
    if tense == "reference" and status != "settled":
        raise ReadmeError("tense reference requires status settled")


def _headline(lines: list[str]) -> str:
    index = 0
    while index < len(lines) and lines[index].strip() == "":
        index += 1
    if index >= len(lines):
        raise ReadmeError("heading missing")
    line = lines[index]
    rest = line[2:] if line.startswith("# ") else ""
    if not line.startswith("# ") or rest[:1] == "#" or rest.strip() == "":
        raise ReadmeError("heading must be a single '# ' line")
    return rest.strip()


def parse_readme(text: str) -> dict:
    """Frontmatter plus ``headline``. Raises :class:`ReadmeError` with the why.

    ``id`` against the folder is not knowable from text. :func:`check_readme_file`
    adds it, and so does ``seed/core/immune.d/10-readme``.
    """
    data, body = parse_frontmatter(text)
    _require(data)
    data["headline"] = _headline(body)
    return data


def parse_frontmatter(text: str) -> tuple[dict, list[str]]:
    """Read a self file's frontmatter and remaining lines."""
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        raise ReadmeError("frontmatter missing")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise ReadmeError("frontmatter unclosed") from None
    data: dict = {}
    for line in lines[1:end]:
        if line.strip() == "":
            continue
        if line[:1] in " \t" or ":" not in line:
            raise ReadmeError(f"frontmatter line not key: value: {line}")
        key, _, raw = line.partition(":")
        key = key.strip()
        if not _key_ok(key):
            raise ReadmeError(f"frontmatter line not key: value: {line}")
        if key in data:
            raise ReadmeError(f"duplicate key: {key}")
        value = raw.strip()
        # `for` names one brnrd, or is empty. A list is a different fact.
        if key == "for" and value.startswith("["):
            raise ReadmeError("for must be a string")
        data[key] = _parse_list(value, key) if value.startswith("[") else _unquote(value)
    return data, lines[end + 1 :]


def check_readme_file(path: Path) -> dict:
    """``parse_readme`` plus ``id`` equals the folder when the file is ``README.md``."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ReadmeError(f"not utf-8: {exc}") from exc
    data = parse_readme(text)
    if Path(path).name == "README.md" and data["id"] != Path(path).parent.name:
        raise ReadmeError(f"id {data['id']} is not folder {Path(path).parent.name}")
    return data


def _copy_seed(dest: Path) -> None:
    root = seed_root()
    if not root.is_dir():
        raise SelfError(f"seed missing at {root}")
    for src in sorted(root.rglob("*")):
        rel = src.relative_to(root)
        target = dest / rel
        if src.is_symlink():
            raise SelfError(f"seed symlink refused: {rel.as_posix()}")
        if src.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    identity = identity_source()
    if not identity.is_file():
        raise SelfError(f"identity missing at {identity}")
    (dest / "core").mkdir(parents=True, exist_ok=True)
    shutil.copy2(identity, dest / "core" / "identity.md")
    for rel in _EXECUTABLES:
        path = dest / rel
        if not path.is_file():
            raise SelfError(f"seed is missing {rel}")
        path.chmod(path.stat().st_mode | 0o111)


def _agreement(person: str) -> str:
    return (
        f"# Agreement with {person}\n\n"
        f"This page is the agreement between {person} and the self.\n"
        "The person writes the clauses. The loom does not invent them.\n"
    )


def _commit(repo: Path, message: str, amend: bool = False) -> None:
    env = _env_without_pin()
    env["GIT_AUTHOR_NAME"] = AUTHOR_NAME
    env["GIT_AUTHOR_EMAIL"] = AUTHOR_EMAIL
    env["GIT_COMMITTER_NAME"] = AUTHOR_NAME
    env["GIT_COMMITTER_EMAIL"] = AUTHOR_EMAIL
    args = ("commit", "--amend", "--no-edit") if amend else ("commit", "-m", message)
    git(repo, *args, env=env)


def refresh_index(clone: Path) -> list[str]:
    """Run ``core/loom/index --write`` at ``HEAD`` and name what changed on disk.

    INDEX.md, CLAUDE.md and each ``memory/scars/<domain>/index.md`` are
    derived from the committed tree by the self's own recipe. A self without
    the recipe is left as it is. The caller commits the named paths; nothing
    else in the worktree is touched.
    """
    recipe = clone / "core" / "loom" / "index"
    if not recipe.is_file() or not os.access(recipe, os.X_OK):
        return []
    try:
        proc = measured_run([str(recipe), "--write"], cwd=clone, env=_env_without_pin(),
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SelfError(f"core/loom/index: {exc}") from exc
    if proc.returncode != 0:
        raise SelfError(f"core/loom/index --write -> {proc.returncode}: {proc.stderr.strip()}")
    status = git(clone, "status", "--porcelain", "-z", "--untracked-files=all", "--",
                 "INDEX.md", "CLAUDE.md", "memory/scars/*/index.md").stdout
    return [entry[3:] for entry in status.split("\0") if entry[3:]]


def _enroll_person_email(self_dir: Path) -> None:
    """List the person's git email in ``core/loom/people-commit``.

    Enrolled addresses may push without ``Loom-Label`` for hand commits.
    Body processes receive one identity from ``loom._env``: the home's
    ``author`` when set, otherwise the loom's. A home whose author email
    is enrolled does not start a body, so an unlabeled raw body push is
    refused by 20-labels. This is not a sandbox against a body deliberately
    overriding its identity or forging a label.
    """
    proc = git(self_dir, "config", "--global", "user.email", check=False)
    email = proc.stdout.strip()
    if proc.returncode != 0 or not email or email == AUTHOR_EMAIL:
        return
    path = self_dir / "core" / "loom" / "people-commit"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if email not in text.splitlines():
        path.write_text(text + email + "\n", encoding="utf-8")


def init_self(home: Path, person: str | None = None, remote: str | None = None) -> str:
    """Create ``home/self`` and return the one-line result.

    A finished self is a no-op. A failed attempt removes the directory it
    created, so the no-op cannot hide a push that never happened.
    """
    home = Path(home).resolve()
    self_dir = home / "self"
    if (self_dir / ".git").exists():
        seed_config(home)
        return f"self already exists: {self_dir}"
    if person is not None:
        _segment(person, "person")
    # A pairing that ran before any self left its files here: set them aside,
    # seed, and put back what the seed does not hold, uncommitted.
    aside = None
    if self_dir.exists():
        aside = Path(tempfile.mkdtemp(prefix="self-", dir=home))
        self_dir.rename(aside / "self")
    self_dir.mkdir(parents=True)
    try:
        _copy_seed(self_dir)
        if person:
            agreement = self_dir / "people" / person / "agreement.md"
            agreement.parent.mkdir(parents=True, exist_ok=True)
            agreement.write_text(_agreement(person), encoding="utf-8")
        _enroll_person_email(self_dir)
        git(self_dir, "init", "-b", "main")
        from .merge import install_pre_receive
        install_pre_receive(self_dir)
        git(self_dir, "add", "-A")
        _commit(
            self_dir,
            "Seed the self.\n\n"
            "The loom copies these files once; the self owns them after this commit.\n\n"
            # The seed is the self's first push; 20-labels fails closed on an
            # unlabeled commit, so the seed carries its own clean label.
            "Loom-Strand: seed\n"
            "Loom-Label: taint=0; audience=self\n",
        )
        # The index derives from the committed tree, so it is made after the
        # seed commit and folded into it: one commit, with its label.
        if refresh_index(self_dir):
            git(self_dir, "add", "-A")
            _commit(self_dir, "", amend=True)
        if remote:
            git(self_dir, "remote", "add", "origin", remote)
            git(self_dir, "push", "-u", "origin", "main")
    except Exception:
        shutil.rmtree(self_dir, ignore_errors=True)
        if aside is not None:
            (aside / "self").rename(self_dir)
            shutil.rmtree(aside, ignore_errors=True)
        raise
    if aside is not None:
        for src in sorted((aside / "self").rglob("*")):
            target = self_dir / src.relative_to(aside / "self")
            if src.is_file() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
        shutil.rmtree(aside, ignore_errors=True)
    seed_config(home)
    sha = git(self_dir, "rev-parse", "--short", "HEAD").stdout.strip()
    return f"initialized {self_dir} {sha}\n{identity_note(self_dir)}"


def restore_self(home: Path, remote: str) -> str:
    """Clone a self backed up by an earlier install into ``home/self``; return its short sha.

    The memory is the person's: a new install takes it back instead of
    seeding a self that the backup's history would then diverge from.
    The clone is a working repo like a seeded one, with the pre-receive
    shim installed. Raises ``SelfError`` when a self is already here or the
    clone fails; a failed clone leaves no ``home/self`` behind.
    """
    home = Path(home).resolve()
    self_dir = home / "self"
    if (self_dir / ".git").exists() or (self_dir.exists() and any(self_dir.iterdir())):
        raise SelfError(f"a self is already at {self_dir}; nothing was restored")
    cloned = measured_run(
        ["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
         "clone", "-q", "--branch", "main", remote, str(self_dir)],
        capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if cloned.returncode != 0:
        shutil.rmtree(self_dir, ignore_errors=True)
        why = (cloned.stderr.strip().splitlines() or [f"git clone exited {cloned.returncode}"])[-1]
        raise SelfError(f"could not restore brnrd's memory from {remote}: {why}")
    from .merge import install_pre_receive
    install_pre_receive(self_dir)
    seed_config(home)
    return git(self_dir, "rev-parse", "--short", "HEAD").stdout.strip()


def heal_home_thread(home: Path) -> str:
    """Put the seed's home thread README back on the self's ``main``; return the sha.

    The loom's own repair for a self whose home thread was deleted or never
    landed: letters with no other thread have nowhere to go. It lands through
    the self's pre-receive like any push, from a scratch clone, so a dirty
    ``home/self`` worktree is never touched. A home thread already on main is
    a no-op. Raises ``SelfError`` when there is no self or the push is refused.
    """
    from .home import HOME_THREAD

    self_dir = Path(home).resolve() / "self"
    if not is_git(self_dir):
        raise SelfError(f"no self at {self_dir}")
    path = f"threads/{HOME_THREAD}/README.md"
    if git(self_dir, "cat-file", "-e", f"main:{path}", check=False).returncode == 0:
        return git(self_dir, "rev-parse", "--short", "main").stdout.strip()
    return land_files(home, {path: (seed_root() / path).read_text(encoding="utf-8")},
                      f"Put {HOME_THREAD} back on main.\n\n"
                      "Letters with no thread had nowhere to land; the loom restores the seed's.\n\n")


def land_files(home: Path, files: dict[str, str], message: str) -> str:
    """Write ``files`` (path to text) on the self's ``main`` in one loom commit; return the sha.

    It lands through the self's pre-receive like any push, from a scratch
    clone, so a dirty ``home/self`` worktree is never touched. ``message``
    gets the loom's strand and clean label. Raises ``SelfError`` when there
    is no self or the push is refused.
    """
    from .merge import _push_lock

    self_dir = Path(home).resolve() / "self"
    if not is_git(self_dir):
        raise SelfError(f"no self at {self_dir}")
    scratch = Path(tempfile.mkdtemp(prefix="land-", dir=self_dir.parent))
    try:
        clone = scratch / "self"
        git(scratch, "clone", "-q", "--branch", "main", str(self_dir), str(clone))
        for path, text in files.items():
            target = clone / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(clone, "add", "--", *files)
        _commit(clone, message + "Loom-Strand: loom\nLoom-Label: taint=0; audience=self\n")
        changed = refresh_index(clone)
        if changed:
            git(clone, "add", "--", *changed)
            _commit(clone, "", amend=True)
        with _push_lock(clone):
            push = git(clone, "push", "-q", "origin", "HEAD:main", check=False)
        if push.returncode != 0:
            raise SelfError(f"push refused: {(push.stderr or push.stdout).strip()}")
        return git(clone, "rev-parse", "--short", "HEAD").stdout.strip()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def pin_clone(repo: Path) -> None:
    """Give the clone no credential helper.

    An empty ``credential.helper`` clears helpers inherited from the machine,
    including one scoped to a URL. Commit identity is the body's environment,
    which covers every clone it touches. A project checkout also refuses
    ``git push origin``; a local source never asks a helper, so that refusal
    is the checkout's push URL.
    """
    git(repo, "config", "credential.helper", "")


# A room checks out no media but its own thread's. Objects were already
# borrowed (``--shared``); on 2026-12-08 the checkout was 78 MB of a fresh
# room, 64 MB of it other threads' screenshots, at about 95 rooms a day.
SPARSE_MEDIA = ("png", "jpg", "jpeg", "gif", "webp", "mp4", "mov", "webm")


def sparse_patterns(paths: list[str], thread: str | None) -> list[str]:
    """The room's non-cone sparse-checkout: everything but the media ``paths`` name.

    Each left-out file is named, never a ``!*.png`` glob: a glob also covers a
    file the body writes later, and ``git add -A`` refuses a new path outside the
    definition (rc 1, the image stays untracked). Named, a new image anywhere is
    inside, and a plain add takes it. A left-out path stays in the index (git
    marks it skip-worktree), so a commit from the room never deletes it. Media
    that reaches the room later, by a rebase onto main, is checked out.
    """
    own = f"threads/{_segment(thread, 'thread')}/" if thread else None
    lines = ["/*"]
    for path in paths:
        if path.rsplit(".", 1)[-1].lower() in SPARSE_MEDIA and not (own and path.startswith(own)):
            lines.append("!/" + _SPARSE_SPECIAL.sub(r"\\\g<0>", path))
    return lines


# gitignore syntax: these match as patterns unless escaped; a trailing space is dropped.
_SPARSE_SPECIAL = re.compile(r"[*?\[\]\\]|^[#!]| $")


def room(home: Path, strand: str, gen: int | None = None, thread: str | None = None,
         parent: str | None = None) -> Path:
    """``home/rooms/<strand>/self``, a ``--shared`` clone on ``strand/<strand>``.

    A room that already exists keeps its commits and edits (a reincarnation keeps its
    commits), once ``heal_room`` has repaired what a crash left (see there).
    The clone has an empty credential helper. Commit identity is the body's
    environment. A new room is sparse (``sparse_patterns``): media only under
    ``threads/<thread>/``; ``git sparse-checkout disable`` brings in the rest.
    With a ``parent`` whose room can be handed on, the new room takes the
    parent's clones instead of cloning (``adopt_room``).
    """
    return ensure_room(home, strand, gen, thread, parent)[0]


def ensure_room(home: Path, strand: str, gen: int | None = None, thread: str | None = None,
                parent: str | None = None, facts=(), *, before_adopt=None):
    """``room`` and the ``room.repaired`` fact it wrote, or None for a sound room."""
    home = Path(home).resolve()
    strand = _segment(strand, "strand")
    source = home / "self"
    if not (source / ".git").exists():
        raise SelfError(f"no self at {source}; init first")
    dest = home / "rooms" / strand / "self"
    report = None
    if parent and not dest.exists():
        adopt_room(home, strand, parent, facts, before_move=before_adopt)
    if (dest / ".git").exists() or dest.exists():
        report = heal_room(home, strand)
    if not (dest / ".git").exists():
        _create_room(source, dest, strand, thread)
    if report is not None and report.get("aside"):
        _recover_branch(Path(report["aside"]), dest, strand, report)
    pin_clone(dest)
    fact = _record_repair(home, strand, gen, report) if report else None
    return dest, fact


# Written in an adopted self clone's .git: the parent whose room it was.
ADOPTED = "brnrd-adopted"


class RoomStartDeferred(Exception):
    """The successor lost authority while its room was being inspected."""


def bounced(facts, strand: str) -> bool:
    """True when an attempt in ``strand``'s room ended in a bounce notice.

    A bounce names the room's path and asks another thread to land what is
    left there, by that path, whenever it gets to it (often the thread's next
    body). Such a room is never handed on: it stays where the notice says.
    """
    from .ledger import kind_facts

    return any(d.get("reason") == "bounced"
               for f in kind_facts(facts, "attempt.ended") if (f.data or {}).get("strand") == strand
               for d in (f.data or {}).get("dispositions") or ())


# Seconds each busy probe may take on the start path; a timeout means a fresh clone.
ADOPT_PROBE = 5


def adopt_room(home: Path, strand: str, parent: str, facts=(), *, before_move=None) -> list[str]:
    """Move ``parent``'s clones into ``strand``'s room; return the names moved.

    A molt or restart used to cost a fresh checkout of every clone, about
    95 rooms a day for some 25 threads (2026-12-08). The successor now takes
    the clones whole, edits and unlanded commits included, and renames the
    self's ``strand/<parent>`` to ``strand/<strand>``. ``port/`` and ``tmp/``
    stay with the parent's room: a successor never trusts its predecessor's
    scratch. Nothing moves (and the caller clones fresh, seeding as before)
    unless every clone can: no body alive in the parent room, no linked
    worktree, no rebase or merge in progress, and no other clone borrowing
    its objects. Two proofs come first: ``reap.busy`` (one ``lsof`` and one
    ``ps``) finds no process with its cwd, an open file or its command line in
    the parent's room, so a body that outlived its loom keeps its room even
    when its flock is gone; no attempt in the room ended in a bounce
    (``bounced``), so a path another thread was told to land from is still
    there. A probe that fails means a fresh clone. A move is a rename on one filesystem, so a clone is at one
    path or the other, never lost.
    """
    home = Path(home).resolve()
    old = home / "rooms" / _segment(parent, "parent")
    new = home / "rooms" / _segment(strand, "strand")
    if old == new or not (old / "self" / ".git").is_dir():
        return []
    # The successor already holds its own start lock. Never block on the
    # predecessor's, and keep it through the process probes and rename.
    try:
        lock = (old / ".starting").open("a")
    except FileNotFoundError:
        return []
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return []
        return _adopt_locked(home, old, new, facts, before_move, lock.fileno())


def _adopt_locked(home, old, new, facts, before_move, own_lock_fd):
    from .home import Home
    from .loom import body_alive
    from .reap import borrowers, busy, clones

    parent, strand = old.name, new.name
    if not (old / "self" / ".git").is_dir() or body_alive(old):
        return []
    if bounced(facts, old.name):
        return []
    try:
        if old.name in busy(old.parent, timeout=ADOPT_PROBE, own_lock_fd=own_lock_fd):
            return []
    except (OSError, subprocess.SubprocessError):
        return []
    found = [old / "self", *clones(old)]
    # A scratch clone in the parent's tmp/ is outside the reaper's borrower scan.
    scratch = [*old.glob("tmp/*/.git/objects/info/alternates"),
               *old.glob("tmp/*/*/.git/objects/info/alternates")]
    for clone in found:
        if not (clone / ".git").is_dir() or (new / clone.name).exists():
            return []
        listed = git(clone, "worktree", "list", "--porcelain", check=False)
        if listed.returncode != 0 or listed.stdout.count("worktree ") != 1:
            return []
        if any((clone / ".git" / name).exists()
               for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD")):
            return []
        inside = clone.resolve()
        if borrowers(Home(home), clone) or any(
                (alt.parents[1] / line.strip()).resolve().is_relative_to(inside)
                for alt in scratch for line in alt.read_text().splitlines() if line.strip()):
            return []
    if before_move is not None:
        latest = before_move()
        if latest is None:
            raise RoomStartDeferred
        if bounced(latest, old.name) or body_alive(old):
            return []
    self_clone = old / "self"
    head = git(self_clone, "symbolic-ref", "-q", "--short", "HEAD", check=False).stdout.strip()
    if head == f"strand/{parent}":
        if git(self_clone, "branch", "-m", head, f"strand/{strand}", check=False).returncode:
            return []
    elif git(self_clone, "checkout", "-q", "-b", f"strand/{strand}", check=False).returncode:
        return []
    (self_clone / ".git" / ADOPTED).write_text(parent + "\n", encoding="utf-8")
    new.mkdir(parents=True, exist_ok=True)
    moved = []
    for clone in sorted(found, key=lambda c: c.name != "self"):
        os.rename(clone, new / clone.name)
        moved.append(clone.name)
    return moved


def _create_room(source: Path, dest: Path, strand: str, thread: str | None = None) -> None:
    """Clone beside ``dest`` and rename it in once it is whole.

    A crash before the rename leaves only a ``.self-clone-<pid>-*`` sibling,
    which the next creation removes once its pid is dead: ``dest`` is either
    absent or a finished clone on its strand branch.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    for stale in dest.parent.glob(".self-clone-*"):
        pid = stale.name.split("-")[2]
        if not (pid.isdigit() and _pid_alive(int(pid))):
            shutil.rmtree(stale, ignore_errors=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".self-clone-{os.getpid()}-", dir=dest.parent))
    try:
        git(dest.parent, "clone", "--shared", "--no-checkout", str(source), str(tmp))
        tree = git(tmp, "ls-tree", "-r", "-z", "--name-only", "HEAD").stdout.split("\0")
        patterns = sparse_patterns([p for p in tree if p], thread)
        git(tmp, "sparse-checkout", "set", "--no-cone", "--stdin", input="\n".join(patterns) + "\n")
        git(tmp, "checkout", "-q", "-b", f"strand/{strand}")
        # A non-quiet ``checkout -b`` from HEAD skips the work tree, and this
        # clone has none yet: the reset is what fills it.
        git(tmp, "reset", "-q", "--hard", "HEAD")
        # The README driver lives on the room that rebases, not on the bare self.
        from brr.loom.runtime.merge_driver import install_merge_driver
        install_merge_driver(tmp)
        pin_clone(tmp)
        os.rename(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# A loom git call times out at 60 s; a lock older than that with no body in the
# room has no holder left.
STALE_LOCK_SECONDS = 60


def heal_room(home: Path, strand: str) -> dict | None:
    """Repair what a crash left in an existing room, or move the room aside.

    Repairs are lossless by construction: a dead ``index.lock`` goes, an
    unreadable or empty index (while HEAD has a tree) is rebuilt from HEAD
    with the work tree untouched, and a tracked file that is missing, or empty
    where HEAD has content, is written back from HEAD. A file with content is
    never touched, nor is any ref. A room whose HEAD or tree cannot be read,
    or a ``dest`` with no ``.git``, is renamed to ``self.broken-<stamp>`` (kept,
    never deleted) for ``ensure_room`` to reclone. A live lock (a body in the
    room, or younger than any loom git call) leaves everything as it stands.
    Before the first change it reads the crash site (``_crash_site``): the
    strand branch's sha and what in the work tree differs from it.
    Returns None when nothing was repaired, else ``{"found": [...], "done": [...],
    "aside": path | None, "head": sha | None, "dirty": [...] | None, "dirty_count": n}``.
    """
    room_dir = Path(home) / "rooms" / strand
    dest = room_dir / "self"
    # A broken .git must fail, not send discovery up to some enclosing repo.
    env = dict(_env_without_pin(), GIT_DIR=str(dest / ".git"), GIT_WORK_TREE=str(dest))

    def hgit(*args, **kw):
        return git(dest, *args, check=False, env=env, **kw)

    found: list[str] = []
    done: list[str] = []
    crash: dict = {}

    def site() -> None:
        if not crash:
            crash.update(_crash_site(dest, strand))

    def report(**kw) -> dict:
        site()
        return {"found": found, "done": done, "aside": None, **crash, **kw}

    def aside(why: str) -> dict:
        site()
        found.append(why)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        target = room_dir / f"self.broken-{stamp}"
        n = 1
        while target.exists():
            n += 1
            target = room_dir / f"self.broken-{stamp}-{n}"
        os.rename(dest, target)
        done.append(f"moved the room aside to {target.name} and recloned from self")
        return report(aside=str(target))

    if not (dest / ".git").exists():
        return aside("the room has no .git (a clone that never finished)")
    lock = dest / ".git" / "index.lock"
    if lock.exists():
        from .loom import body_alive
        age = time.time() - lock.stat().st_mtime
        if body_alive(room_dir) or age < STALE_LOCK_SECONDS:
            return None  # Someone may still be writing: touch nothing.
        site()
        lock.unlink()
        found.append(f"a stale index.lock ({age:.0f}s old, no body in the room)")
        done.append("removed index.lock")
    head = hgit("rev-parse", "--verify", "-q", "HEAD^{tree}")
    if head.returncode != 0:
        return aside("HEAD has no readable commit")
    tree = hgit("ls-tree", "-r", "-z", "--long", "HEAD")
    if tree.returncode != 0:
        return aside(f"HEAD's tree is unreadable: {tree.stderr.strip()}")
    entries = []
    for row in tree.stdout.split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        mode, kind, _sha, size = meta.split()
        if kind == "blob":
            entries.append((path, mode, int(size) if size.isdigit() else 0))
    index = hgit("ls-files", "-z")
    if index.returncode != 0 or (entries and not index.stdout):
        found.append("an unreadable index" if index.returncode != 0
                     else f"an empty index while HEAD has {len(entries)} files")
        site()
        broken = dest / ".git" / "index"
        if broken.exists():
            os.replace(broken, dest / ".git" / "index.broken")
        if hgit("reset", "-q").returncode != 0:
            return aside("the index could not be rebuilt from HEAD")
        done.append("rebuilt the index from HEAD (work tree untouched)")
    # A sparse room leaves media out on purpose: skip-worktree is not damage.
    tags = hgit("ls-files", "-t", "-z")
    skipped = {row[2:] for row in tags.stdout.split("\0") if row.startswith("S ")} \
        if tags.returncode == 0 else set()
    missing, emptied = [], []
    for path, mode, size in entries:
        if path in skipped:
            continue
        target = dest / path
        if not os.path.lexists(target):
            missing.append(path)
        elif mode != "120000" and size > 0 and target.is_file() and target.stat().st_size == 0:
            emptied.append(path)
    if missing or emptied:
        if missing:
            found.append(f"{len(missing)} tracked files missing ({_some(missing)})")
        if emptied:
            found.append(f"{len(emptied)} tracked files empty where HEAD has content ({_some(emptied)})")
        paths = missing + emptied
        site()
        restore = hgit("restore", "--source=HEAD", "--worktree",
                       "--pathspec-from-file=-", "--pathspec-file-nul",
                       input="\0".join(paths) + "\0")
        if restore.returncode != 0:
            return aside(f"tracked files could not be restored: {restore.stderr.strip()}")
        done.append(f"restored {len(paths)} files from HEAD")
    branch = f"strand/{strand}"
    if hgit("rev-parse", "--verify", "-q", f"refs/heads/{branch}").returncode:
        found.append(f"no {branch} branch (a clone that stopped before it)")
        site()
        if hgit("checkout", "-q", "-b", branch).returncode:
            return aside(f"{branch} could not be created")
        from brr.loom.runtime.merge_driver import install_merge_driver
        install_merge_driver(dest)
        done.append(f"created {branch} at HEAD")
    if not found:
        return None
    return report()


# The fact keeps this many dirty paths; ``dirty_count`` counts them all.
DIRTY_KEPT = 200


def _crash_site(dest: Path, strand: str) -> dict:
    """The strand branch's sha and the work tree's differences from it, read only.

    Refs are read as files, so a broken ``HEAD`` doesn't hide them. ``dirty``
    is ``git status --porcelain`` of the work tree against that commit (or
    HEAD's, before the branch existed), taken through a stand-in git dir
    with its own index: the room's index may be what broke, and nothing in
    the room is written. None when there is no commit to compare with.
    """
    gitdir = dest / ".git"
    head = _read_ref(gitdir, f"refs/heads/strand/{strand}")
    base = head or _read_ref(gitdir, "HEAD")
    site = {"head": head, "dirty": None, "dirty_count": 0}
    if not base or not (gitdir / "objects").is_dir():
        return site
    with tempfile.TemporaryDirectory(prefix="loom-site-") as view:
        view = Path(view)
        for name in ("objects", "refs", "packed-refs", "info"):
            if (gitdir / name).exists():
                (view / name).symlink_to(gitdir / name)
        (view / "HEAD").write_text(base + "\n")
        (view / "config").write_text("[core]\n\tbare = false\n")
        env = dict(_env_without_pin(), GIT_DIR=str(view), GIT_WORK_TREE=str(dest),
                   GIT_INDEX_FILE=str(view / "index"))
        if git(dest, "read-tree", base, check=False, env=env).returncode:
            return site
        status = git(dest, "status", "--porcelain", "-z", "--no-renames",
                     "--untracked-files=all", check=False, env=env)
    if status.returncode:
        return site
    dirty = [row for row in status.stdout.split("\0") if row]
    site.update(dirty=dirty[:DIRTY_KEPT], dirty_count=len(dirty))
    return site


def _read_ref(gitdir: Path, name: str, depth: int = 3) -> str | None:
    """The sha ``name`` points to, read from loose and packed refs without git."""
    try:
        text = (gitdir / name).read_text().strip()
    except (OSError, UnicodeDecodeError):
        text = ""
    if text.startswith("ref: ") and depth:
        return _read_ref(gitdir, text[5:].strip(), depth - 1)
    if re.fullmatch(r"[0-9a-f]{40,64}", text):
        return text
    try:
        packed = (gitdir / "packed-refs").read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    for line in packed:
        sha, _, ref = line.partition(" ")
        if ref == name and re.fullmatch(r"[0-9a-f]{40,64}", sha):
            return sha
    return None


def _some(paths: list[str], n: int = 3) -> str:
    return ", ".join(paths[:n]) + (f", +{len(paths) - n} more" if len(paths) > n else "")


def _recover_branch(old: Path, dest: Path, strand: str, report: dict) -> None:
    """Carry the strand branch's commits from a room moved aside, if readable.

    The old room is read, never written. When its ``HEAD`` is what broke, git
    refuses it as a repository, so the fetch reads its refs and objects
    through a stand-in directory with a sound ``HEAD``.
    """
    branch = f"strand/{strand}"
    gitdir = old / ".git"
    with tempfile.TemporaryDirectory(prefix="loom-aside-") as view:
        source = gitdir
        if (gitdir / "objects").is_dir():
            source = Path(view)
            for name in ("objects", "refs", "packed-refs"):
                if (gitdir / name).exists():
                    (source / name).symlink_to(gitdir / name)
            (source / "HEAD").write_text("ref: refs/heads/main\n")
            (source / "config").write_text("[core]\n\tbare = true\n")
        fetched = git(dest, "fetch", "-q", "--no-tags", str(source), f"refs/heads/{branch}",
                      check=False)
    if fetched.returncode != 0:
        report["done"].append(f"found no readable {branch} in the old room; it starts at main")
        return
    git(dest, "reset", "-q", "--hard", "FETCH_HEAD")
    sha = git(dest, "rev-parse", "--short", "HEAD").stdout.strip()
    report["done"].append(f"kept {branch}'s commits ({sha})")


def _record_repair(home: Path, strand: str, gen: int | None, report: dict):
    from brr.daemon2.facts import Fact
    from .home import Home
    from .ledger import append
    loom = Home(home)
    return append(loom, Fact(kind="room.repaired", by=f"loom:{loom.install_id()}", data={
        "strand": strand, "gen": gen, "found": report["found"],
        "done": report["done"], "aside": report.get("aside"),
        "head": report.get("head"), "dirty": report.get("dirty"),
        "dirty_count": report.get("dirty_count", 0),
    }))


def repaired_line(fact) -> str:
    """The boundary's line for a ``room.repaired`` fact."""
    data = fact.data
    line = "repaired: room " + "; ".join(data["found"]) + " -> " + "; ".join(data["done"])
    site = []
    if data.get("aside"):
        site.append(f"the old room is at {data['aside']}")
    if data.get("head"):
        site.append(f"strand/{data['strand']} was at {data['head'][:12]}")
    if data.get("dirty") is not None:
        n = data.get("dirty_count", len(data["dirty"]))
        paths = [row[3:] for row in data["dirty"]]
        site.append(f"{n} dirty paths ({_some(paths)})" if n else "no dirty paths")
    if site:
        line += " · crash site: " + "; ".join(site)
    return line.replace("\n", "\\n")


def resolve_clone(room_dir: Path) -> Path:
    """The self clone at ``room_dir`` or at ``room_dir/self``."""
    room_dir = Path(room_dir).resolve()
    if (room_dir / "core" / "loom" / "wake").is_file():
        return room_dir
    nested = room_dir / "self"
    if (nested / "core" / "loom" / "wake").is_file():
        return nested
    raise SelfError(
        f"no self clone at {room_dir}: neither core/loom/wake nor self/core/loom/wake"
    )


def default_loom_part(clone: Path, thread: str) -> str:
    """Used only when the caller did not pass ``LOOM_PART``. Step 1 owns the real text."""
    lines: list[str] = []
    if clone.name == "self" and clone.parent.parent.name == "rooms":
        lines.append(f"strand: {clone.parent.name}")
    lines.append(f"thread: {thread}")
    lines.append(
        "Letters received at tool boundaries. "
        "Reply with `brnrd runtime send`. "
        "A person's letter first, then what you hold."
    )
    return "\n".join(lines) + "\n"


def insert_briefing(prompt: str, briefing: str) -> str:
    """After the core: before the thread README, else first."""
    start = prompt.find("## threads/")
    if start < 0:
        return briefing + prompt
    return prompt[:start] + briefing + prompt[start:]


def _wake_topics(clone: Path, thread: str, owed: Path | None) -> str:
    """The wake's ``## Topics close to this wake`` heads, or ``""``; a broken page never costs the wake."""
    from .recall import wake_query, wake_topics
    try:
        readme = (clone / "threads" / thread / "README.md").read_text(encoding="utf-8")
        return wake_topics(clone, readme, wake_query(readme, owed))
    except (OSError, UnicodeDecodeError, ValueError):
        return ""


def _fit_held_rows(rows: list[str], budget: int, receipt: str, limit: int | None = None) -> str:
    """Keep a prefix of complete rows and reserve space for any omitted count."""
    count = len(rows)
    shown = min(count, limit) if limit is not None else count
    lines = [f"{row}\n" for row in rows[:shown]]
    sizes = [len(line.encode("utf-8")) for line in lines]
    used = sum(sizes)
    for kept in range(shown, -1, -1):
        note = receipt.format(count - kept) + "\n" if kept < count else ""
        if used + len(note.encode("utf-8")) <= budget:
            return "".join(lines[:kept]) + note
        if kept:
            used -= sizes[kept - 1]
    return ""


#: The floor's room. A wake subtracts the floor before anything else is fitted, and never cuts it.
FLOOR_ROOM = 8192

#: Lines a goal row keeps when Held is cut. Yours, judged, the score and the unexpected count are not
#: among them: who an attempt waits on is on the attempt row.
_FLOOR_STARTS = (
    "goal ",
    "  mine · now:",
    "  mine · ready ",
    "  trying · ",
    "  overdue · ",
    "  no open attempt:",
)


def _floor_lines(row: str) -> list[str]:
    return [line for line in row.splitlines() if line.startswith(_FLOOR_STARTS)]


def _floor_block(goals: list[str]) -> str:
    """``## Held`` plus every floor line. Empty when no goal rendered one."""
    lines = [line for row in goals for line in _floor_lines(row)]
    if not lines:
        return ""
    return "## Held\n" + "\n".join(lines) + "\n"


_GOAL_CUT = "[Cut {} goal rows. Whole in goals/.]"
_QUEUE_CUT = "[Cut {} queue rows. Whole in brnrd runtime wishes.]"
_ASK_NOTE = "[{} more open asks. Whole in brnrd runtime asks.]"
_ASK_HELP = (
    "Keep or amend the same ask with wish --line or --parent. For status, cite the ask ID "
    "and attach the letter to the work wish. Attaching it to the ask records an answer.\n"
)


def _cut_receipts(goals: list[str], asks: list[str], queue: list[str]) -> str:
    """Counts for what a floor-only Held does not show. A few lines, and never cut.

    A goal row with no floor line (the pile) is a cut goal. Asks and queue rows
    are all unshown, so the count carries the command a body uses to read them.
    """
    parts: list[str] = []
    dropped = sum(1 for row in goals if not _floor_lines(row))
    if dropped:
        parts.append(_GOAL_CUT.format(dropped) + "\n")
    if asks:
        parts.append(_ASK_NOTE.format(len(asks)) + "\n")
        parts.append(_ASK_HELP)
    if queue:
        parts.append(_QUEUE_CUT.format(len(queue)) + "\n")
    return "".join(parts)


def _keep_floor(text: str, block: str, extra: str = "") -> str:
    """A fit that dropped a floor line is the floor, whole, even past the budget.

    ``extra`` is the cut receipts. They ride with the floor and are not cut either.
    """
    if not block:
        return text
    needed = [line for line in block.splitlines() if line != "## Held"]
    have = set(text.splitlines())
    if text and all(line in have for line in needed):
        return text
    return block + extra


def _fit_goal_rows(goals: list[str], budget: int, receipt: str) -> str:
    """Fit goal rows. A row with floor lines shrinks to them and stays; it is not a cut goal."""
    if not any(_floor_lines(row) for row in goals):
        return _fit_held_rows(goals, budget, receipt)
    full = [f"{row}\n" for row in goals]
    floors = ["\n".join(_floor_lines(row)) + "\n" if _floor_lines(row) else "" for row in goals]
    state = ["full"] * len(goals)

    def render() -> str:
        parts = []
        dropped = 0
        for i, st in enumerate(state):
            if st == "drop":
                dropped += 1
                continue
            parts.append(floors[i] if st == "floor" else full[i])
        note = (receipt.format(dropped) + "\n") if dropped else ""
        return "".join(parts) + note

    if len(render().encode("utf-8")) <= budget:
        return render()
    for i in range(len(goals) - 1, -1, -1):
        if floors[i]:
            if state[i] != "floor" and floors[i] != full[i]:
                state[i] = "floor"
                if len(render().encode("utf-8")) <= budget:
                    return render()
            state[i] = "floor"
            continue
        state[i] = "drop"
        if len(render().encode("utf-8")) <= budget:
            return render()
    body = "".join(part for part in floors if part)
    dropped = sum(1 for st in state if st == "drop")
    note = (receipt.format(dropped) + "\n") if dropped else ""
    text = body + note
    if len(text.encode("utf-8")) <= budget:
        return text
    return body


def attempt_counts(text: str) -> list[tuple[str, int]]:
    """``(goal id, open attempts)`` for every goal line in a floor, including a zero."""
    counts: list[tuple[str, int]] = []
    name: str | None = None
    found = 0
    for line in text.splitlines():
        if line.startswith("goal ") and ":" in line[5:]:
            if name is not None:
                counts.append((name, found))
            name = line[5:].split(":", 1)[0].strip()
            found = 0
        elif name is not None and line.startswith(("  trying · ", "  overdue · ")):
            found += 1
    if name is not None:
        counts.append((name, found))
    return counts


def floor_facts(text: str) -> str | None:
    """Three facts when ``text`` is past the room, else nothing. No advice."""
    size = len(text.encode("utf-8"))
    if size <= FLOOR_ROOM:
        return None
    per = ", ".join(f"{name} {n}" for name, n in attempt_counts(text)) or "none"
    return f"floor {size} bytes\nroom {FLOOR_ROOM} bytes\nopen attempts: {per}\n"


def fit_held(goals: list[str], asks: list[str], queue: list[str], budget: int, *,
             queue_limit: int | None = None) -> str:
    """Goals get first claim on Held. Standing asks use at most 960 bytes of its usual 4 KB.

    A cut queue names the person's waiting rows when that note fits in what the
    goals left. When it does not, the line is the count of cut rows. A goal
    narrows to leave room for the count, and a note that overflows no longer
    drops the goals with it. Floor lines are never cut: a goal shrinks to them,
    and a floor larger than the budget is returned whole, with the cut receipts.
    """
    heading = "## Held\n"
    block = _floor_block(goals)
    extra = _cut_receipts(goals, asks, queue)
    if block and len(block.encode("utf-8")) > budget:
        return block + extra
    if not (goals or asks or queue):
        empty = heading + "No goals or queue rows recorded.\n"
        return empty if len(empty.encode("utf-8")) <= budget else ""
    goal_cut = _GOAL_CUT
    queue_cut = _QUEUE_CUT
    ask_note = _ASK_NOTE
    ask_help = _ASK_HELP

    def nbytes(text: str) -> int:
        return len(text.encode("utf-8"))

    def fit_front(reserve: int) -> str:
        room = budget - reserve
        if room < nbytes(heading):
            return ""
        out = heading + _fit_goal_rows(goals, room - nbytes(heading), goal_cut)
        ask_budget = min(960, room - nbytes(out))
        if asks and ask_budget >= len(ask_help) + len(ask_note.format(len(asks))) + 1:
            out += _fit_held_rows(asks, ask_budget - len(ask_help), ask_note, limit=3) + ask_help
        else:
            out += _fit_held_rows(asks, max(0, ask_budget), ask_note, limit=3)
        return out

    def queue_accounted(text: str) -> bool:
        if not queue:
            return True
        if "queue rows. Whole in brnrd runtime wishes.]" in text:
            return True
        return all(row in text for row in queue)

    front = fit_front(0)
    # A held row with lines under it carries the person's waiting rows (queues.held_rows_for).
    # Those wishes are named when the note fits. Otherwise the count is the whole receipt.
    bearing = [row for row in queue if "\n" in row]
    worst = _rows_cut_note(bearing)
    room = budget - nbytes(front)
    if queue and room >= nbytes(worst):
        named = front + _fit_held_rows(
            queue, room - nbytes(worst), queue_cut, limit=queue_limit)
        named += _rows_cut_note([row for row in bearing if row not in named])
        if nbytes(named) <= budget and queue_accounted(named):
            return _keep_floor(named, block, extra)
    if not queue:
        return _keep_floor(front if nbytes(front) <= budget else "", block, extra)
    short = (queue_cut.format(len(queue)) + "\n") if queue else ""
    if short and room < nbytes(short):
        front = fit_front(nbytes(short))
        room = budget - nbytes(front)
    placed = front + _fit_held_rows(queue, max(0, room), queue_cut, limit=queue_limit)
    if nbytes(placed) <= budget and queue_accounted(placed):
        return _keep_floor(placed, block, extra)
    forced = fit_front(nbytes(short)) + _fit_held_rows(queue, nbytes(short), queue_cut, limit=0)
    return _keep_floor(forced if nbytes(forced) <= budget else "", block, extra)


def _rows_cut_note(rows: list[str]) -> str:
    """``[The person's waiting rows on cut wishes: w-a 2 · w-b 5. Read: wish --needs]``, or nothing."""
    if not rows:
        return ""
    named = " · ".join(f"{row.split()[1]} {sum(1 for line in row.splitlines()[1:] if '. [' in line) + _more(row)}"
                       for row in rows)
    return f"[The person's waiting rows on cut wishes: {named}. Read: brnrd runtime wish --needs]\n"


def _more(row: str) -> int:
    last = row.splitlines()[-1].strip()
    return int(last[1:].split()[0]) if last.startswith("+") and " more: " in last else 0


def insert_topics(prompt: str, section: str) -> str:
    """Before the tree: a head carries a decision, a tree line only names a file."""
    for mark in ("## Tree\n", "## Loom\n", "## Letters\n"):
        start = prompt.find(mark)
        if start >= 0 and (start == 0 or prompt[start - 1] == "\n"):
            return prompt[:start] + section + prompt[start:]
    return prompt + "\n" + section


def wake_sizes(recipe_sizes: Path, wake: str, *, briefing: str, generated: str,
               held: str = "", goals: str = "", legacy_letters: bool = False,
               receipt_edits: tuple[tuple[int, int, int], ...] = ()) -> dict:
    """Bytes per part of a delivered wake, and its ``total``, measured on ``wake``.

    The recipe names its own parts in ``recipe_sizes`` (``LOOM_SIZES``); one
    that does not, or names them wrong, leaves the rest as one ``recipe`` lump:
    an unknown is not a zero, and a recipe cannot shrink the total it reports.
    """
    def size(text: str) -> int:
        return len(text.encode("utf-8"))

    total = size(wake)
    parts = {"briefing": size(briefing), "generated": size(generated)}
    try:
        named = json.loads(recipe_sizes.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        named = None
    if held:
        parts["held"] = size(held)
    if goals:
        parts["goals"] = size(goals)
    rest = total - sum(parts.values())
    if isinstance(named, dict) and all(isinstance(v, int) and v >= 0 for v in named.values()) \
            and not any(key in parts for key in named):
        if receipt_edits:
            named = _account_for_receipt_edits(named, receipt_edits)
        if legacy_letters and "occasion" in named:
            named["occasion"] -= len("Occasion") - len("Letters")
        if named and all(value >= 0 for value in named.values()) and sum(named.values()) == rest:
            parts.update(named)
            return {"total": total, "parts": parts}
    parts["recipe"] = rest
    return {"total": total, "parts": parts}


def _account_for_receipt_edits(
    named: dict[str, int], edits: tuple[tuple[int, int, int], ...],
) -> dict[str, int]:
    # The legacy recipe reports tree last but prints it between notes and people.
    order = ("core", "readme", "notes", "tree", "people", "topics", "loom", "occasion")
    if named.keys() != set(order):
        return {}
    adjusted = named.copy()
    offset = 0
    for part in order:
        end = offset + named[part]
        for start, stop, delta in edits:
            if offset <= start < end:
                if stop > end:
                    return {}
                adjusted[part] += delta
        offset = end
    return adjusted


# Existing selves own their executable recipes. Keep their original budget
# calculation and render the older generated receipts in the current wording.
_LEGACY_WAKE_RECEIPTS = (
    (
        re.compile(r"^\[the wake cut (\d+) of this README's (\d+) bytes from its end to fit the "
                   r"(\d+)-byte budget; the file is whole on disk: trim it\]$", re.MULTILINE),
        r"[Cut \1 of \2 README bytes (\3-byte budget). Whole on disk.]",
    ),
    (
        re.compile(r"^\[the wake folded this section's (\d+) bytes to its title; it is whole on disk\]$",
                   re.MULTILINE),
        r"[Folded \1 bytes to the section title. Whole on disk.]",
    ),
    (
        re.compile(r"^\[the wake cut this (?:page|section)'s render at (\d+) of (\d+) bytes; "
                   r"([^\]\n]+) is whole on disk\]$", re.MULTILINE),
        r"[Clipped at \1 of \2 bytes. Whole on disk: \3.]",
    ),
)


# The hands list's share of the wake: 750 bytes of the usual 24,000.
HANDS_SHARE = 32


#: Held's share of the wake: a sixth, since goals carry their branches and the home thread its pile (linking step 5).
HELD_SHARE = 6


def wake_budget() -> int:
    return int(os.environ.get("LOOM_BUDGET_BYTES") or 24000)


#: The two files a wake never cuts, as the recipe prints them.
WAKE_CORE = ("core/identity.md", "memory/stance.md")


def core_bytes(clone: Path) -> int:
    """Bytes the identity and the stance take in a wake, under the recipe's own headings."""
    total = 0
    for rel in WAKE_CORE:
        try:
            text = (clone / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total += len(f"## {rel}\n{text}".encode("utf-8")) + (0 if text.endswith("\n") else 1)
    return total


def core_room(clone: Path) -> int:
    """What the wake budget leaves outside itself: the identity and the stance.

    Nothing can cut them, so counting them inside the 24,000 let a longer identity
    starve the wake: at 13.8 kB of core a 4.7 kB carry already left no room for the
    README, the wishes or the tree, and the body woke minimal (inbox gen 624,
    2026-12-06). The budget is for what a wake varies, whoever set it: while an
    explicit ``LOOM_BUDGET_BYTES`` still counted the core, 32,000 gave a smaller wake
    than the 24,000 default and a README of no bytes (brnrd#3199).
    """
    return core_bytes(clone)


def minimal_wake(clone: Path, thread: str, owed: Path, loom_part: Path, repos: Path | None,
                 why: str, home=None, floor: str = "", shell: str | None = None,
                 words: str | None = None) -> tuple[str, str]:
    """``(core, occasion)`` built by the loom alone, for a wake no recipe could build.

    A start is never refused for the home's sake (11737, 2026-11-23): the
    body that boots on this is who repairs the recipe. Core and letters whole,
    the loom part, and one line naming what was cut and why. No recipe runs.
    With ``floor``, that line names the floor's size and the budget, and the
    floor is kept whole. Held is not listed as cut.
    """
    def read(rel: str) -> str:
        try:
            text = (clone / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            text = f"[{rel} could not be read: {exc}]"
        return text if text.endswith("\n") or not text else text + "\n"

    from .briefing import lease_shell, section as briefing_section
    if shell is None and home is not None:
        try:
            from .ledger import read_facts
            shell = lease_shell(read_facts(home), thread)
        except Exception:  # noqa: BLE001 - a wake never fails on this hint
            shell = ""
    core = (f"## core/identity.md\n{read('core/identity.md')}"
            f"## memory/stance.md\n{read('memory/stance.md')}" + briefing_section(home, shell=shell or ""))
    if words is None and home is not None:
        try:
            from .grants import words_section
            from .ledger import read_facts
            words = words_section(read_facts(home), thread)
        except Exception:  # noqa: BLE001 - this wake is the one that must not fail
            words = ""
    try:
        letters = json.loads(Path(owed).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        letters = []
    chunks = ["## Letters\n"]
    for item in letters if isinstance(letters, list) else ():
        if not isinstance(item, dict):
            continue
        body = str(item.get("body", ""))
        chunks.append(f"### {item.get('id')} from {item.get('from')} · reply {item.get('reply_to', '-')}\n"
                      + (body if body.endswith("\n") else body + "\n"))
        chunks.extend(str(line) if str(line).endswith("\n") else f"{line}\n"
                      for line in item.get("attachments", ()))
        if item.get("reply_context"):
            context = str(item["reply_context"])
            chunks.append(context if context.endswith("\n") else context + "\n")
    loom = ""
    for path in (loom_part, repos):
        if path is not None and Path(path).is_file():
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            loom += text if text.endswith("\n") or not text else text + "\n"
    reason = " ".join(why.split())[:400]
    if floor:
        size = len(floor.encode("utf-8"))
        head = (f"[Minimal wake: the recipe could not build this one ({reason}). "
                f"Floor {size} bytes, budget {wake_budget()} bytes. "
                f"Cut: threads/{thread}/README.md, wishes, topics, people and the tree, "
                "all whole on disk. Repair core/loom/wake "
                "or what it reads and land it with send-self before other work.]\n"
                + (floor if floor.endswith("\n") else floor + "\n"))
    else:
        head = (f"[Minimal wake: the recipe could not build this one ({reason}). Cut: threads/{thread}/README.md, "
                "held, wishes, topics, people and the tree, all whole on disk. Repair core/loom/wake "
                "or what it reads and land it with send-self before other work.]\n")
    occasion = head + (words or "") + f"## Loom\n{loom}" + "".join(chunks)
    return core, occasion


def goal_rows_for(home, thread: str, told, waits, facts, *, expand=False, goals=True) -> list[str]:
    """Goal rows for Held, plus the home thread's pile. The pile is not part of the floor.

    Without ``goals``, the pile alone: the wake prints the goals whole elsewhere (review.py)."""
    from .idle import goal_lines, pile_lines
    from .ledger import kind_facts
    previous_tip = next((f.data.get("goals_tip", "") for f in reversed(kind_facts(facts, "wake.sizes"))
                         if f.data.get("thread") == thread), "")
    rows = goal_lines(home, told=told, waits=waits, facts=facts, previous_tip=previous_tip,
                      expand=expand) if goals else []
    if thread == home.main_thread():
        if pile := pile_lines(told):
            rows.append("\n".join(pile))
    return rows


def wake_floor(home, thread: str) -> str:
    """The floor a minimal wake keeps: goal line, now, open attempts, who each waits on."""
    if home is None:
        return ""
    from .ledger import read_facts
    from .lifecycle import main_snapshot
    from .wishes import waits_on, wishes as fold_wishes
    facts = read_facts(home)
    told = fold_wishes(facts)
    return _floor_block(goal_rows_for(home, thread, told, waits_on(told, main_snapshot(home)), facts))


def held_floor(home, facts=None, *, repo=None, tip: str | None = None, extra=None) -> str:
    """The floor of ``repo`` at ``tip`` (the home self's main when omitted), with ``extra`` folded in.

    A caller with no home has no self to measure, the same as a tree that is not git.
    """
    if home is None:
        return ""
    from .home import is_git
    from .idle import goal_lines
    from .ledger import read_facts
    from .lifecycle import main_snapshot
    from .wishes import waits_on, wishes as fold_wishes
    repo = Path(repo) if repo is not None else home.root / "self"
    if not is_git(repo):
        return ""
    if facts is None:
        facts = read_facts(home)
    if extra is not None:
        facts = [*facts, extra]
    told = fold_wishes(facts)
    try:
        main = main_snapshot(home)
    except Exception:
        main = {}
    return _floor_block(goal_lines(home, told=told, waits=waits_on(told, main), repo=repo, tip=tip, facts=facts))


def floor_refusal(home, facts=None, *, repo=None, tip: str | None = None, extra=None) -> str | None:
    """Three facts when this landing's floor is past the room, else nothing."""
    return floor_facts(held_floor(home, facts, repo=repo, tip=tip, extra=extra))


def wishes_fold(thread: str, section: str) -> str:
    """The one line the generated Wishes give way to."""
    return (f"## Wishes\n[Folded {len(section.encode('utf-8'))} bytes to fit. "
            f"Whole in brnrd runtime wishes --thread {thread}.]\n")


def wishes_foldable(thread: str, section: str) -> int:
    """Bytes a wake gets back by folding ``section``."""
    return max(0, len(section.encode("utf-8")) - len(wishes_fold(thread, section).encode("utf-8")))



def wake_reads(home, facts, thread: str, *, revision: str = "", names=None, fresh: bool = False,
               molted: bool = False):
    """Everything ``run_wake`` takes from the ledger, as plain text and rows.

    ``fresh``: a body's start, where the home thread reads its goals whole (review.py).
    ``molted``: it was handed a carry, and is asked for a pick.

    Apart from the recipe, so a start's worker can have it read on the tick's view.
    """
    from types import SimpleNamespace

    from .briefing import lease_shell
    from .grants import GRANTS_TITLE, WAKE_MAX, standing, words_section
    from .lifecycle import main_snapshot
    from .loom import _available_moves, _goal_blocker, _parked_decision
    from .moltcost import wake_line
    from .queues import held_rows_for, standing_ask_rows
    from .wishes import _short, waits_on, wake_wishes, wishes as fold_wishes

    if names is None:
        from .person_names import names as person_names
        names = person_names(home.root / "self")
    main = main_snapshot(home)
    told = fold_wishes(facts)
    decision = compact_decision = ""
    section = wake_wishes(facts, thread, main.get(thread, {}).get("plan_rows") or (), told=told)
    waits = waits_on(told, main)
    moves = _available_moves(told, waits, facts, thread)
    goal = _goal_blocker(home, told, waits, thread, facts=facts)
    if parked := _parked_decision(told, waits, facts, thread, goal):
        goal = parked
    revision_line = _short(revision.partition("; where its code lives")[0], 320)
    evidence = list(filter(None, (revision_line, goal)))
    if evidence:
        compact_decision = "## Current decision\n" + "\n".join(evidence) + "\n"
    current = [revision_line, parked, *(f"Ready {move}" for move in moves[:2]), "" if parked else goal]
    if len(moves) > 2:
        current.append(f"{len(moves) - 2} more movable · brnrd runtime wishes --thread {thread}")
    if any(current):
        decision = "## Current decision\n" + "\n".join(filter(None, current)) + "\n"
    # Standing grants may concern other threads or bodies. Keep the lookup in
    # reach without presenting an unrelated grant as authority for this work.
    grants = ""
    if rows := standing(facts):
        relevant = {"", thread, home.main_thread()}
        lines = [grant.line() for grant in rows if grant.thread in relevant]
        grants = GRANTS_TITLE + "".join(line + "\n" for line in lines[:WAKE_MAX])
        grants += "Check current scope with brnrd runtime grant --list.\n"
    goals = ""
    if fresh and thread == home.main_thread():
        from . import review
        from .idle import goal_lines
        goals = review.section(goal_lines(home, told=told, waits=waits, facts=facts, whole=True), molted=molted)
    return SimpleNamespace(
        shell=lease_shell(facts, thread), section=section, decision=decision, compact_decision=compact_decision,
        open_wishes=sorted(w.id for w in told.values() if w.thread == thread and w.open),
        goal_rows=goal_rows_for(home, thread, told, waits, facts, expand=True, goals=not goals),
        compact_goals=goal_rows_for(home, thread, told, waits, facts, goals=not goals),
        ask_rows=standing_ask_rows(told, waits, thread, names),
        queue_rows=held_rows_for(told, waits, thread, home.main_thread()),
        # Already written, at the previous wake's first act. Reserved so the recipe
        # leaves room for the line the body actually receives.
        cost=wake_line(facts, thread), grants=grants, words=words_section(facts, thread), goals=goals)


def _readme_hidden(clone: Path, thread: str, output: str) -> int:
    """README bytes on disk that the recipe's ``output`` does not show (``nextboot.shape``'s count)."""
    from .nextboot import shape
    try:
        disk = (clone / "threads" / thread / "README.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    return shape(output, thread, disk).cut


def run_wake(room_dir: Path, thread: str, owed: Path | None = None, *,
             loom_part: Path | None = None, repos: Path | None = None,
             core: Path | None = None, stdout=None, stderr=None,
             recipe: Path | None = None, sizes: Path | None = None,
             facts=None, revision: str = "", carry: str = "", reads=None) -> int:
    """Run the self recipe and add the loom briefing and thread wishes within the wake budget.

    With ``core``, a recipe that knows ``LOOM_CORE`` writes the core there and
    leaves it out of stdout; one that does not leaves the file unwritten.
    ``recipe`` runs another recipe (the packaged one) against the same clone.
    The whole ``carry`` is reserved before the recipe fits its foldable parts.
    With ``sizes``, a wake that ran writes there its bytes per part and its
    ``total``, measured on what it delivered (``wake_sizes``).
    ``reads`` is ``wake_reads``' answer, or the exception it raised; without it
    the ledger is read here.

    The generated Wishes give way to the README: when the recipe cuts any of it,
    the list folds to one line and the README gets the room.
    """
    _segment(thread, "thread")
    clone = resolve_clone(room_dir)
    if recipe is not None:
        argv = [sys.executable, str(recipe)]
    else:
        recipe = clone / "core" / "loom" / "wake"
        if not os.access(recipe, os.X_OK):
            raise SelfError(f"{recipe} is not executable")
        argv = [str(recipe)]
    env = _env_without_pin()
    from .person_names import names
    from .home import home_of_room
    try:
        names_repo = home_of_room(clone.parent).root / "self"
    except ValueError:
        names_repo = clone
    env_names = names(names_repo)
    env["LOOM_PERSON_NAMES"] = json.dumps(env_names)
    env.pop("LOOM_PREVIEW", None)
    if loom_part is not None:
        env["LOOM_PART"] = str(loom_part)
    if repos is not None:
        env["LOOM_REPOS"] = str(repos)
    if core is not None:
        env["LOOM_CORE"] = str(core)
    from .wishes import insert_wishes
    section = decision = compact_decision = cost = grants = words = goals = shell = ""
    goal_rows, compact_goals, ask_rows, queue_rows = [], [], [], []
    try:
        home = home_of_room(clone.parent)
    except ValueError:
        home = None  # A standalone self clone has no loom ledger.
    if home is not None:
        if isinstance(reads, Exception):
            raise reads
        if reads is None:
            if facts is None:
                from .ledger import read_facts
                facts = read_facts(home)
            reads = wake_reads(home, facts, thread, revision=revision, names=env_names)
        shell, section, cost, grants = reads.shell, reads.section, reads.cost, reads.grants
        words = reads.words  # A person's own words: reserved, and never folded or cut.
        goals = reads.goals  # Never cut either, and outside the budget, as the core is: the README keeps its room.
        decision, compact_decision = reads.decision, reads.compact_decision
        goal_rows, compact_goals = reads.goal_rows, reads.compact_goals
        ask_rows, queue_rows = reads.ask_rows, reads.queue_rows
        if owed is not None and Path(owed).parent.name == "port":
            # What put the body here, beside the letters it carried: a body's
            # place.touched reads both without folding the ledger (library.record).
            from .library import WISHES
            (Path(owed).parent / WISHES).write_text(json.dumps(reads.open_wishes) + "\n")
    from .briefing import section as briefing_section
    briefing = briefing_section(home, shell=shell)
    topics = _wake_topics(clone, thread, owed)
    # Reserve what the loom adds before the recipe fits its tree/README to the budget:
    # the tree is what gives way to the topic heads.
    limit = wake_budget()
    def held_part(rows, **cut) -> str:
        if goals and not (rows or ask_rows or queue_rows):
            return ""  # The goals are printed above: nothing is left to hold, and no line says there are none.
        return fit_held(rows, ask_rows, queue_rows, limit // HELD_SHARE, **cut)

    held = held_part(goal_rows)
    # The hands that blocked in the last day and have not worked since (notes.hands_section).
    hands = ""
    if home is not None:
        from .notes import hands_section
        hands = hands_section(clone.parent, limit // HANDS_SHARE)
    spare = core_room(clone)

    carry_bytes = len(carry.encode("utf-8"))

    def recipe_budget() -> str:
        return str(max(0, limit + spare - carry_bytes - len(
            (section + briefing + topics + decision + words + held + grants + hands + ((cost + "\n") if cost else "")).encode("utf-8"))))

    def run_recipe():
        env["LOOM_BUDGET_BYTES"] = recipe_budget()
        if sizes is not None:
            Path(sizes).unlink(missing_ok=True)
        return measured_run([*argv, thread, owed_arg], cwd=clone, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)

    folded: list[str] = []
    if core is not None:
        # Absent after the run means the recipe kept the core in stdout.
        Path(core).unlink(missing_ok=True)
    if sizes is not None:
        env["LOOM_SIZES"] = str(sizes)
    owed_file = None
    part_file = None
    try:
        if owed is None:
            handle = tempfile.NamedTemporaryFile("w", prefix="loom-owed-", delete=False)
            handle.write("[]")
            handle.close()
            owed_file = handle.name
            owed_arg = handle.name
        else:
            owed_arg = str(owed)
        if not env.get("LOOM_PART"):
            part = default_loom_part(clone, thread)
            handle = tempfile.NamedTemporaryFile("w", prefix="loom-part-", delete=False)
            handle.write(part)
            handle.close()
            part_file = handle.name
            env["LOOM_PART"] = handle.name
        proc = run_recipe()
        if proc.returncode == 3:
            # Over budget: the loom's own parts give way before the wake is refused.
            # Each is whole one command away; a refused wake costs the person a letter.
            hard = held_part(compact_goals, queue_limit=0)
            if hands:
                hands = ""
                folded.append("hands")
            if hard != held:
                held = hard
                folded.append("held")
            if section:
                section = wishes_fold(thread, section)
                folded.append("wishes")
            if folded or decision:
                # The decision summary also contains wish text from the folded sections.
                decision = compact_decision
                proc = run_recipe()
        elif proc.returncode == 0 and wishes_foldable(thread, section):
            # The wake fits, but only by cutting the README, which is the body's own words;
            # the list is one command away. Any cut counts. The fold stays only if the
            # README shows more for it: otherwise the first wake stands, list whole.
            hidden = _readme_hidden(clone, thread, proc.stdout.decode("utf-8"))
            if hidden:
                whole = section
                first_sizes = Path(sizes).read_bytes() if sizes is not None and Path(sizes).is_file() else None
                section = wishes_fold(thread, whole)
                try:
                    again = run_recipe()
                except subprocess.TimeoutExpired:
                    again = None
                if again is not None and again.returncode == 0 \
                        and _readme_hidden(clone, thread, again.stdout.decode("utf-8")) < hidden:
                    proc = again
                    folded.append("wishes")
                else:
                    section = whole
                    if sizes is not None:
                        Path(sizes).unlink(missing_ok=True)
                        if first_sizes is not None:
                            Path(sizes).write_bytes(first_sizes)
        if not isinstance(stderr, int):  # subprocess.DEVNULL discards it
            (stderr or sys.stderr).write(proc.stderr.decode("utf-8", "replace"))
        output = proc.stdout.decode("utf-8")
        if proc.returncode == 0:
            # Match either recipe heading in read order. A letter can quote
            # the newer heading while the pinned recipe still writes the old one.
            heading = re.search(r"^## (Letters|Occasion)\n", output, re.MULTILINE)
            legacy_letters = heading is not None and heading[1] == "Occasion"
            above = output[:heading.start()] if heading else output
            receipt_edits = []
            if sizes is not None:
                # The recipe counts the separate core file in its part offsets.
                core_bytes = Path(core).stat().st_size if core is not None and Path(core).is_file() else 0
                for pattern, wording in _LEGACY_WAKE_RECEIPTS:
                    for match in pattern.finditer(above):
                        start = core_bytes + len(above[:match.start()].encode("utf-8"))
                        original = len(match[0].encode("utf-8"))
                        rendered = len(match.expand(wording).encode("utf-8"))
                        receipt_edits.append((start, start + original, rendered - original))
            for pattern, wording in _LEGACY_WAKE_RECEIPTS:
                above = pattern.sub(wording, above)
            output = above + ("## Letters\n" + output[heading.end():] if heading else "")
            if core is not None and Path(core).is_file():
                with open(core, "a", encoding="utf-8") as handle:
                    handle.write(briefing)
                if decision or words or goals or held or grants or hands:
                    output = insert_briefing(output, decision + words + goals + held + grants + hands)
            else:
                output = insert_briefing(output, briefing + decision + words + goals + held + grants + hands)
        if proc.returncode == 0 and section:
            output = insert_wishes(output, section)
        if proc.returncode == 0 and topics:
            output = insert_topics(output, topics)
        if proc.returncode == 0 and cost:
            output = cost + "\n" + output
        if proc.returncode == 0 and sizes is not None:
            kept = Path(core).read_text(encoding="utf-8") if core is not None and Path(core).is_file() else ""
            generated = section + topics + decision + words + grants + hands + ((cost + "\n") if cost else "")
            measured = wake_sizes(
                Path(sizes), kept + output, briefing=briefing, generated=generated, held=held, goals=goals,
                legacy_letters=legacy_letters, receipt_edits=tuple(receipt_edits))
            if carry:
                measured["parts"]["carry"] = carry_bytes
                measured["total"] += carry_bytes
            if folded:
                measured["folded"] = folded
            # What the next wake gets back if its README is cut (nextboot.next_wake).
            if "wishes" not in folded and (foldable := wishes_foldable(thread, section)):
                measured["foldable"] = foldable
            Path(sizes).write_text(json.dumps(measured), encoding="utf-8")
        if proc.returncode == 0 and carry:
            # Keep the recorded wake in recipe order. The body-facing opening
            # moves the carry forward after the recipe has built the other parts.
            before_letters, letters, after = output.partition("\n## Letters\n")
            above, loom, below = before_letters.rpartition("\n## Loom\n")
            if loom:
                output = above + loom + carry + below + letters + after
            else:
                receipt = cost + "\n" if cost else ""
                output = receipt + carry + output.removeprefix(receipt)
        (stdout or sys.stdout).write(output)
        return proc.returncode
    finally:
        if owed_file:
            os.unlink(owed_file)
        if part_file:
            os.unlink(part_file)
