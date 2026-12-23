"""``publish``: the one door a project checkout's commits leave the machine through.

The strand's label is read here, at push time, because a body can become
tainted after it starts. The push goes to the source the seat declares on
main, never to the checkout's own ``origin``: a body can rewrite its
checkout's remotes, and the home's token would follow them.

A tainted strand cannot push, so its opener does it in two calls. ``--from
<thread>`` copies the worker's branch into the opener's own checkout, under
the worker's branch name, and pushes nothing. ``--from <thread> --commit
<sha>`` pushes that copy if it is still at the commit the opener named. The
push never reads the worker's checkout, so a commit the worker adds after
the opener read the diff does not ride along.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from .config import ConfigError, load_config, resolve_secret
from .home import check_thread_id, home_of_room, strand_of_room
from .ledger import Fact, append, read_facts
from .selfrepo import SelfError, _env_without_pin, _segment, git, resolve_clone
from .refusals import Parser, refuse

_PUSH_TIMEOUT = 600
_SHA = re.compile(r"[0-9a-f]{7,64}")
_TOKEN_ENV = "BRNRD_FORGE_TOKEN"
# git runs a helper that starts with ``!`` through sh. The value comes only
# from the push environment, never argv, config or a file written by us.
_TOKEN_HELPER = (
    '!f() { test "$1" = get || exit 0; echo username=x-access-token; '
    f'printf "password=%s\\n" "${_TOKEN_ENV}"; }}; f'
)
_GIT_CONFIG_ENV = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
                   "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")


class PublishError(RuntimeError):
    """``publish`` did not push. The text is what the body reads."""


@dataclass(frozen=True)
class Published:
    thread: str
    repo: str
    branch: str
    commit: str
    #: How the push was authorized: ``token``, ``local``, or ``machine``.
    lane: str
    #: One line for stderr when the lane needs saying. Empty otherwise.
    note: str = ""


def _plain_env() -> dict[str, str]:
    """The body's environment without the git config a strand's command line pins."""
    env = _env_without_pin()
    for key in list(env):
        if key in _GIT_CONFIG_ENV or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            del env[key]
    return env


def _is_local(source: str) -> bool:
    return source.startswith("/") or source.startswith("file://")


def push_command(source: str, branch: str, forge_token: str | None,
                 ) -> tuple[list[str], dict[str, str], str, str]:
    """``(git arguments, environment, lane, note)`` for one push of ``branch``."""
    refspec = f"refs/heads/{branch}:refs/heads/{branch}"
    return remote_command(source, ["push", "--", source, refspec], forge_token)


def remote_command(source: str, tail: list[str], forge_token: str | None, *,
                   token_key: str = "forge_token",
                   ) -> tuple[list[str], dict[str, str], str, str]:
    """``(git arguments, environment, lane, note)`` for one git call that
    talks to ``source``; ``tail`` is the call itself (``push``, ``ls-remote``,
    ``fetch``), so every read of the source goes out the push's lane.

    With a token, git reads no machine or user config: a ``url.*.insteadOf``
    there would turn the https push into an ssh push under the machine
    owner's key, and a helper there would answer before the token's. The
    token's helper is scoped to the source's host, so a redirect to another
    host is handed nothing.
    """
    env = _plain_env()
    if _is_local(source):
        return list(tail), env, "local", ""
    if forge_token:
        parts = urlsplit(source)
        if parts.scheme != "https" or not parts.hostname:
            raise PublishError(
                f"publish: the home's token is only sent over https, and this repo's "
                f"source is {source}. Pushing it would go out under this machine's own "
                f"keys. Declare the https URL in the seat's repo: line."
            )
        try:
            token = resolve_secret(forge_token)
        except ConfigError as exc:
            raise PublishError(f"publish: {token_key} {forge_token}: {exc}") from None
        host = parts.hostname + (f":{parts.port}" if parts.port else "")
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env[_TOKEN_ENV] = token
        args = [
            "-c", "credential.helper=",
            "-c", f"credential.https://{host}.helper=",
            "-c", f"credential.https://{host}.helper={_TOKEN_HELPER}",
            *tail,
        ]
        return args, env, "token", ""
    # No token: the machine's own setup, said out loud. The checkout's empty
    # ``credential.helper`` clears the machine's helpers, so they are named
    # again on the command line, after it.
    args: list[str] = []
    for scope in ("--system", "--global"):
        proc = git(Path.cwd(), "config", scope, "--null", "--get-regexp",
                   r"^credential\.(.*\.)?helper$", check=False, env=env)
        if proc.returncode != 0:
            continue
        for entry in proc.stdout.split("\x00"):
            key, newline, value = entry.partition("\n")
            if key and newline and value:
                args += ["-c", f"{key}={value}"]
    who = git(Path.cwd(), "config", "--global", "user.email", check=False, env=env).stdout.strip()
    note = ("publish: no forge_token in loom/config.toml; used this machine's "
            f"own git setup (git user {who or 'unset'})")
    return [*args, *tail], env, "machine", note


def read_command(root: Path, source: str, tail: list[str],
                 ) -> tuple[list[str], dict[str, str] | None]:
    """``(git arguments, environment)`` for a loom read of ``source``.

    An https source goes out the push's token lane when the home has a
    token, so a private repo the bot can push is one the loom can read. Any
    other source, or no token, reads as before: ``env`` is ``None``.
    """
    token = load_config(root).forge_token
    if not token or urlsplit(source).scheme != "https":
        return list(tail), None
    try:
        args, env, _lane, _note = remote_command(source, tail, token)
    except PublishError as exc:
        raise SelfError(str(exc)) from None
    return args, env


def _declared(home, thread: str, name: str) -> str:
    """The source ``name`` pushes to: the seat's ``repo:`` line, else its library page.

    The library is the grant for repos; a seat line only wins where it names one.
    """
    from .adapters import repos, seat_text
    from .library import sources
    for found, source in repos(seat_text(home, thread), home=home):
        if found == name:
            return source
    shelf = sources(home)
    if name in shelf:
        return shelf[name]
    raise PublishError(
        f"publish: thread {thread}'s seat on main declares no repo named {name}, "
        f"and the library has no library/{name}.md with a source; add it with "
        f"`lib add {name} <url> --kind known --whose <person> --for <why>` and land it"
    )


def _other_authors(checkout: Path, branch: str, email: str) -> list[str]:
    """Commits on ``branch`` no ``origin`` ref holds whose author is not ``email``."""
    proc = git(checkout, "log", "--format=%h %ae", f"refs/heads/{branch}",
               "--not", "--remotes=origin")
    return [line for line in proc.stdout.splitlines()
            if line.strip() and line.split(" ", 1)[1] != email]


def _uncovered(checkout: Path, revisions: list[str], covered: list[str]) -> list[tuple[str, str]]:
    """The one reachability comparison: commits not held by any covered ref."""
    text = git(checkout, "log", "--format=%H%x09%s", *revisions, "--not", *covered).stdout
    return [tuple(line.split("\t", 1)) for line in text.splitlines() if "\t" in line]


def _ahead(checkout: Path, revisions: list[str], covered: list[str]) -> int:
    """The count the bounce and the send guard have always used: a comparison
    git cannot make (a missing branch) counts as nothing ahead, as before."""
    try:
        return len(_uncovered(checkout, revisions, covered))
    except SelfError:
        return 0


def unpublished(facts, thread: str, name: str, checkout: Path) -> tuple[str, int] | None:
    """``(tip, commits)`` when ``loom/<thread>`` in ``checkout`` holds commits
    that no ``branch.published`` fact and no ``origin`` ref covers. Else none.
    """
    if not (checkout / ".git").exists():
        return None
    tip = _tip(checkout, f"refs/heads/loom/{thread}")
    if tip is None:
        return None
    known = [str((fact.data or {}).get("commit")) for fact in facts
             if fact.kind == "branch.published" and (fact.data or {}).get("thread") == thread
             and (fact.data or {}).get("repo") == name]
    if tip in known:
        return None
    # A published commit this checkout never fetched is not a name git knows.
    held = [commit for commit in known if _tip(checkout, commit)]
    ahead = _ahead(checkout, [tip], [*held, "--remotes=origin"])
    return (tip, ahead) if ahead else None


def unlanded(home, facts, strand: str, thread: str) -> list[str]:
    """What a room holds that has not left it, one line per repo. Read for a
    dead body's bounce; the room is kept, so each line names where to look."""
    from .adapters import repos, seat_text
    room = home.room(strand).resolve()
    lines: list[str] = []
    try:
        clone = room / "self"
        if (clone / ".git").exists():
            ahead = _ahead(clone, [f"refs/heads/strand/{strand}"], ["--remotes=origin"])
            if ahead:
                lines.append(f"self: {ahead} commit(s) on strand/{strand} not on main, in {clone}")
        for name, _source in repos(seat_text(home, thread), home=home):
            left = unpublished(facts, thread, name, room / name)
            if left:
                lines.append(
                    f"repo {name}: {left[1]} commit(s) on loom/{thread} not published, "
                    f"tip {left[0][:12]}, in {room / name}; its opener publishes them "
                    f"with `publish {name} --from {thread}`"
                )
    except (SelfError, OSError, ValueError) as exc:
        lines.append(f"unpublished commits not read: {exc}")
    return lines


def _gen(facts, strand: str) -> int | None:
    found = None
    for fact in facts:
        if fact.kind == "lease" and (fact.data or {}).get("strand") == strand:
            found = (fact.data or {}).get("gen")
    return found if isinstance(found, int) else None


@dataclass(frozen=True)
class Fetched:
    """A worker's branch, copied into the opener's checkout and not pushed."""
    thread: str
    repo: str
    branch: str
    commit: str
    #: Commits on the branch that no ``origin`` ref holds.
    ahead: int
    checkout: Path


@dataclass(frozen=True)
class _Caller:
    home: object
    facts: list
    room: Path
    strand: str
    thread: str
    name: str
    checkout: Path


def _caller(room: Path | str, name: str) -> _Caller:
    from .project import sender_threads

    room = Path(room).resolve()
    if _segment(name) is None or name == "self":
        raise PublishError(f"publish: {name!r} is not a project repo in this room")
    try:
        home = home_of_room(room)
    except ValueError as exc:
        raise PublishError(f"publish: {exc}") from exc
    strand = strand_of_room(room)
    checkout = room / name
    if not (checkout / ".git").exists():
        raise PublishError(f"publish: no checkout at {checkout}")
    facts = read_facts(home)
    thread = sender_threads(facts).get(strand)
    if thread is None:
        raise PublishError(f"publish: room {strand} has no thread")
    return _Caller(home, facts, room, strand, thread, name, checkout)


def _tainted(who: _Caller) -> bool:
    from .port import _current_label
    return bool(_current_label(resolve_clone(who.room), who.strand).taint)


def _tip(checkout: Path, ref: str) -> str | None:
    proc = git(checkout, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def _opener(home, thread: str) -> str | None:
    from .lifecycle import read_thread
    opener = str(read_thread(home, thread).get("opened-by", ""))
    return opener.removeprefix("thread:") if opener.startswith("thread:") else None


def _opened(home, own: str, worker: str) -> bool:
    """``own`` opened ``worker``, or opened the thread that did, and so on up."""
    seen: set[str] = set()
    current: str | None = worker
    while current and current not in seen:
        seen.add(current)
        current = _opener(home, current)
        if current == own:
            return True
    return False


def _worker_checkout(who: _Caller, worker: str) -> Path | None:
    """The newest room of ``worker`` that has this repo. A reincarnation's successor
    starts from its predecessor's branch, so the newest holds the most."""
    from .project import fold
    strands = [str(fact.data["strand"]) for fact in fold(who.facts).accepted
               if fact.kind == "lease" and str(fact.data.get("thread")) == worker]
    rooms = [who.home.room(strand).resolve() / who.name for strand in reversed(strands)]
    rooms = [path for path in rooms if (path / ".git").exists()]
    # A body that died is followed by a fresh room that never saw its commits.
    for path in rooms:
        if unpublished(who.facts, worker, who.name, path):
            return path
    return rooms[0] if rooms else None


def _for_worker(who: _Caller, worker: str) -> tuple[str, str]:
    """``(branch, source)`` once this caller may publish ``worker``'s branch."""
    try:
        check_thread_id(worker)
    except ValueError as exc:
        raise PublishError(f"publish: {exc}") from exc
    if worker == who.thread:
        raise PublishError(f"publish: {worker} is this room's own thread; leave out --from")
    if _tainted(who):
        raise PublishError(
            "publish: this strand has read untrusted text, so it cannot push, "
            "for itself or for a worker."
        )
    if not _opened(who.home, who.thread, worker):
        raise PublishError(
            f"publish: thread {who.thread} did not open {worker}; a worker's branch "
            f"is published by the thread that opened it"
        )
    source = _declared(who.home, worker, who.name)
    try:
        own = _declared(who.home, who.thread, who.name)
    except PublishError:
        own = None
    if own != source:
        raise PublishError(
            f"publish: {who.checkout} is not a checkout of {worker}'s {who.name} "
            f"({source}); this thread's seat declares {own or 'no repo of that name'}"
        )
    return f"loom/{worker}", source


def fetch_from(room: Path | str, name: str, worker: str) -> Fetched:
    """Copy ``loom/<worker>`` from the worker's room into this room's checkout.

    Nothing is pushed. The copy keeps the worker's branch name: one thread,
    one branch, and the worker's next clean body starts from it once it is
    on the source.
    """
    who = _caller(room, name)
    branch, _source = _for_worker(who, worker)
    theirs = _worker_checkout(who, worker)
    if theirs is None or _tip(theirs, f"refs/heads/{branch}") is None:
        raise PublishError(f"publish: no room of thread {worker} has {name} on {branch}")
    git(who.checkout, "fetch", "--no-tags", "--", str(theirs),
        f"+refs/heads/{branch}:refs/heads/{branch}")
    commit = _tip(who.checkout, f"refs/heads/{branch}")
    assert commit is not None
    ahead = git(who.checkout, "rev-list", "--count", f"refs/heads/{branch}",
                "--not", "--remotes=origin").stdout.strip()
    return Fetched(worker, name, branch, commit, int(ahead or 0), who.checkout)


def _remote_caught_up(gate, shuttle, *, clock=time.monotonic, sleep=time.sleep,
                      timeout=None) -> bool:
    from .gitlease import LEDGERS
    from .shuttle import HEARTBEAT
    deadline = clock() + (2 * HEARTBEAT if timeout is None else timeout)
    while True:
        refs = gate.poll()
        if all(shuttle.caught_up(ref[len(LEDGERS):], sha)
               for ref, sha in refs.items() if ref.startswith(LEDGERS)):
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            return False
        sleep(min(1.0, remaining))


def _own_pinned_writer(who: _Caller, *, fresh: bool = False) -> bool:
    """Use the follower's pin and body fence; fresh reads must fail closed."""
    from .project import fold
    from .router import pinned_to, gate_for
    from .ledger import shared_reader

    facts = who.facts
    if fresh:
        from .shuttle import Shuttle
        try:
            gate = gate_for(who.home, load_config(who.home.root))
            if gate is None:
                return False
            shuttle = Shuttle(who.home, gate)
            if not _remote_caught_up(gate, shuttle):
                return False
            facts = shared_reader(who.home).now(who.home)
        except Exception as exc:
            raise PublishError("publish: cannot confirm this thread is still here") from exc
    state = fold(facts)
    lease = next((f for f in reversed(state.accepted) if f.kind == "lease"
                  and f.data.get("strand") == who.strand), None)
    return bool(lease and lease.data.get("thread") == who.thread
                and lease.data.get("gen") == _gen(who.facts, who.strand)
                and lease.data.get("pin") == who.home.install_id()
                and lease.data.get("install") == who.home.install_id()
                and state.holder.get(who.thread) == (who.strand, lease.data["gen"])
                and pinned_to(facts, who.thread, who.home) == who.home.install_id())


def publish(room: Path | str, name: str, *, worker: str | None = None,
            commit: str | None = None) -> Published:
    """Push ``loom/<thread>`` of ``<room>/<name>`` to its declared source.

    Refuses a tainted strand, a branch carrying another author, and a repo
    the thread's seat does not declare. Records ``branch.published`` after
    the push, never before. With ``worker``, the branch is that thread's as
    ``fetch_from`` left it here, and ``commit`` must name its tip.
    """
    from .loom import _commit_identity

    who = _caller(room, name)
    from .loom import _fenced
    fenced = _fenced(who.home, who.facts)
    if fenced and (worker is not None or not _own_pinned_writer(who)):
        raise PublishError(
            "publish: this machine lost the inbox lease; a push would go out "
            "from here. Land locally."
        )
    checkout, strand = who.checkout, who.strand
    if worker is not None:
        branch, source = _for_worker(who, worker)
        thread = worker
        tip = _tip(checkout, f"refs/heads/{branch}")
        if tip is None or not commit or not _SHA.fullmatch(commit):
            raise PublishError(
                f"publish: fetch {branch} and read it before pushing it:\n"
                f"  publish {name} --from {worker}"
            )
        if _tip(checkout, commit) != tip:
            raise PublishError(
                f"publish: {branch} in this room is at {tip}, not {commit}. "
                f"Push the commit you read, or fetch again with: publish {name} --from {worker}"
            )
        commit = tip
    else:
        thread, branch = who.thread, f"loom/{who.thread}"
        if commit:
            raise PublishError("publish: --commit goes with --from")
        commit = _tip(checkout, f"refs/heads/{branch}")
        if commit is None:
            raise PublishError(f"publish: {checkout} has no branch {branch}")
        if _tainted(who):
            opener = _opener(who.home, thread)
            raise PublishError(
                f"publish: this strand has read untrusted text, so it cannot push. "
                f"Commit your work, then send your opener a clean letter that names "
                f"this checkout:\n"
                f"  send --to {'thread:' + opener if opener else '<opener>'} "
                f"--clean --kind done --ref {name}\n"
                f"The opener reads the diff and publishes it with "
                f"`publish {name} --from {thread}`. The branch "
                f"is {branch} at {commit} in {checkout}."
            )
        source = _declared(who.home, thread, name)

    from .guards import for_room, violations
    broken = violations(for_room(who.room, thread)[0], who.room, repo=name, commit=commit)
    if broken:
        raise PublishError(f"publish: a path guard refuses {branch} at {commit}:\n" + "\n".join(broken))

    email = _commit_identity(who.room)[1]
    others = _other_authors(checkout, branch, email)
    if others:
        raise PublishError(
            f"publish: {branch} carries commits whose author is not {email}:\n"
            + "".join(f"  {line}\n" for line in others)
            + "Rewrite them under this home's author, or leave them out."
        )

    from .mark import door_refusal
    refusal = door_refusal(who.room)
    if refusal:
        raise PublishError("publish: " + refusal)
    if fenced and not _own_pinned_writer(who, fresh=True):
        raise PublishError("publish: cannot confirm this thread is still here")
    args, env, lane, note = push_command(source, branch,
                                         load_config(who.home.root).forge_token)
    try:
        proc = subprocess.run(
            ["git", *args], cwd=checkout, env=env, capture_output=True, text=True,
            timeout=_PUSH_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise PublishError(f"publish: the push did not finish in {_PUSH_TIMEOUT}s") from exc
    if proc.returncode != 0:
        # git's own words, unchanged: a paraphrase turns a refusal into a guess.
        raise PublishError((proc.stderr or proc.stdout).rstrip() or "publish: push failed")
    # The push went to a URL, so git moved no remote-tracking ref.
    git(checkout, "update-ref", f"refs/remotes/origin/{branch}", commit)
    data = {"thread": thread, "repo": name, "branch": branch, "commit": commit,
            "strand": strand}
    gen = _gen(who.facts, strand)
    if gen is not None:
        data["gen"] = gen
    append(who.home, Fact(kind="branch.published", by=f"strand:{strand}", data=data,
                          id=f"published:{thread}:{name}:{commit}"))
    # The publish door, after the push it records, with its mark (refused before the push without one).
    from .audit import passage
    passage(who.room, "publish", "push", f"{name} {branch} {commit}")
    # Work landed in a place: the library page's record reads this (library.record).
    from .library import record_repo
    record_repo(who.room, "published", source, thread=thread)
    return Published(thread, name, branch, commit, lane, note)


def _remote(who: _Caller, source: str, tail: list[str]) -> tuple[str, str]:
    """``(stdout, note)`` of one git call to ``source`` over the push's lane."""
    args, env, _lane, note = remote_command(source, tail,
                                            load_config(who.home.root).forge_token)
    try:
        proc = subprocess.run(["git", *args], cwd=who.checkout, env=env,
                              capture_output=True, text=True, timeout=_PUSH_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise PublishError(f"publish: git {tail[0]} did not finish in {_PUSH_TIMEOUT}s") from exc
    if proc.returncode != 0:
        raise PublishError((proc.stderr or proc.stdout).rstrip() or f"publish: git {tail[0]} failed")
    return proc.stdout, note


def pr_url(source: str, number: int) -> str:
    """The pull request's page when the source is an https URL; else empty."""
    if urlsplit(source).scheme != "https":
        return ""
    return source.rstrip("/").removesuffix(".git") + f"/pull/{number}"


class _NoPull(PublishError):
    """The source has no ``refs/pull/N/head``."""


def _pr_head(who: _Caller, source: str, number: int) -> tuple[str, str]:
    """``(head, note)``: the source's ``refs/pull/N/head``, once it is a
    commit publish pushed for this thread's repo."""
    out, note = _remote(who, source, ["ls-remote", "--", source, f"refs/pull/{number}/head"])
    head = out.split("\t", 1)[0].strip() if out.strip() else ""
    if not head:
        raise _NoPull(f"publish: {source} has no pull request {number} "
                      f"(no refs/pull/{number}/head)")
    pushed = {str((fact.data or {}).get("commit")) for fact in who.facts
              if fact.kind == "branch.published" and (fact.data or {}).get("thread") == who.thread
              and (fact.data or {}).get("repo") == who.name}
    if head not in pushed:
        raise PublishError(
            f"publish: pull request {number}'s head is {head[:12]}, which publish never "
            f"pushed for thread {who.thread}'s {who.name}; a receipt names this thread's "
            f"own published work"
        )
    return head, note


def _merge_of(who: _Caller, source: str, head: str, number: int) -> str:
    """The merge commit on the source's default branch whose second parent is ``head``."""
    _remote(who, source, ["fetch", "--no-tags", "--", source, "HEAD"])
    main = _tip(who.checkout, "FETCH_HEAD")
    if main is None:
        raise PublishError(f"publish: fetching {source} left no FETCH_HEAD")
    text = git(who.checkout, "log", "--merges", "--format=%H %P%x09%s", main, f"^{head}").stdout
    for line in text.splitlines():
        hashes, _tab, subject = line.partition("\t")
        commits = hashes.split()
        if len(commits) >= 3 and commits[2] == head:
            if not re.search(rf"#{number}\b", subject):
                raise PublishError(
                    f"publish: {commits[0][:12]} merges {head[:12]}, but its subject does not "
                    f"name #{number}: {subject}"
                )
            return commits[0]
    raise PublishError(
        f"publish: no merge commit with second parent = head {head[:12]} on {source}'s "
        f"default branch. A squash or rebase merge leaves none; merge pull request "
        f"{number} with a merge commit, or record nothing."
    )


@dataclass(frozen=True)
class Claimed:
    """A pull request receipt the source has shown, now a fact."""
    fact: Fact
    note: str = ""


#: The line a pull request's body carries once ``publish --pr`` recorded it.
#: A linked footer still starts here, so ``sign`` and ``verify.with_line`` keep matching old and new bodies.
_FOOTER = re.compile(r"^(?:Opened by resident brnrd\b|Attributed to .+ · install [0-9a-f]{4}\b)", re.M)
#: Wish ids a footer names before it counts the rest.
_WISHES = 3
#: The cloud dashboard. A configured gate means this install's board is there.
_CLOUD_DASHBOARD = "https://brnrd.dev"


class _Forge:
    """One pull request's body on GitHub, read and rewritten with the home's token."""

    def __init__(self, token, repo: str):
        self.token, self.repo = token, repo

    def _call(self, number: int, method: str = "GET", body: dict | None = None) -> dict:
        import json
        import urllib.request
        req = urllib.request.Request(
            f"https://api.github.com/repos/{self.repo}/pulls/{number}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token()}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)

    def body(self, number: int) -> str:
        return str(self._call(number).get("body") or "")

    def set_body(self, number: int, text: str) -> None:
        self._call(number, "PATCH", {"body": text})


def _upstream(home, source: str) -> str | None:
    """The https URL of the repository ``source`` is a fork of; none when it is
    no GitHub fork or GitHub can't say. A pull request from a fork lives here."""
    import json
    import urllib.request
    from .update import GitHubChecks, slug
    repo = slug(source)
    if repo is None:
        return None
    try:
        token = GitHubChecks(load_config(home.root).forge_token)._token()
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}",
            headers={"Accept": "application/vnd.github+json",
                     **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=20) as resp:
            parent = (json.load(resp).get("parent") or {}).get("full_name")
    except Exception:  # noqa: BLE001 - no answer is no upstream; the missing PR is said instead
        return None
    return f"https://github.com/{parent}" if parent else None


def _pull_source(who: _Caller, source: str, number: int) -> tuple[str, str, str]:
    """``(where, head, note)``: the repository pull request ``number`` lives on.

    The declared source first; when it has no such pull request and is a fork,
    its upstream, where a pull request opened from the fork lives. The head
    must still be a commit this thread published, so a number on the upstream
    can't claim someone else's pull request."""
    try:
        return (source, *_pr_head(who, source, number))
    except _NoPull as missing:
        upstream = _upstream(who.home, source)
        if not upstream:
            raise
        try:
            head, note = _pr_head(who, upstream, number)
        except _NoPull:
            raise missing from None
        return upstream, head, note


def _forge_for(home, source: str) -> _Forge | None:
    """The forge a source's pull requests live on; none for a source off GitHub."""
    from .update import GitHubChecks, slug
    repo = slug(source)
    if repo is None:
        return None
    return _Forge(GitHubChecks(load_config(home.root).forge_token)._token, repo)


def dashboard_base(home) -> str | None:
    """Where a footer link opens the thread page.

    The cloud dashboard when this install has a cloud gate, else the local
    board on ``board_port``, else nowhere and the footer stays plain text.
    """
    try:
        config = load_config(home.root)
    except (ConfigError, OSError):
        return None
    from .gates import state_dir
    if state_dir(home.root, config) is not None:
        return _CLOUD_DASHBOARD
    port = str(config.board_port or "").strip()
    if port.isdigit() and int(port) > 0:
        return f"http://127.0.0.1:{int(port)}"
    return None


def _person_letter(letters, say) -> bool:
    letter = letters.get(say.letter)
    sender = str((letter.data if letter else {}).get("from") or "")
    return sender.startswith("person:")


def _verified_ids(wishes, letters) -> set[str]:
    """Wishes whose says resolve to a person's letter. A missing letter is not provenance."""
    return {w.id for w in wishes if any(_person_letter(letters, say) for say in w.says)}


def _thread_url(base: str, thread: str, wish: str | None = None) -> str:
    url = f"{base}/dashboard/thread/{quote(thread, safe='')}"
    if wish is None:
        return url
    return url + "?wish=" + quote(wish, safe="")


def _link(label: str, url: str) -> str:
    return f"[{label}]({url})"


def wish_provenance(facts, thread: str) -> tuple[list, list[str], set[str]]:
    """The thread’s person wishes, their public names and verified wish IDs."""
    from .wishes import told
    found = [w for w in told(facts).values() if w.thread == thread and w.sender == "person"]
    found.sort(key=lambda w: w.born)
    letters = {str(f.data.get("id", f.id)): f for f in facts if f.kind == "letter"}
    people: list[str] = []
    for wish in found:
        for say in wish.says:
            if not _person_letter(letters, say):
                continue
            name = str(letters[say.letter].data.get("from") or "").removeprefix("person:")
            if name not in people:
                people.append(name)
    return found, people, _verified_ids(found, letters)


def footer(who: _Caller) -> str:
    """Whose the pull request is: the resident, the person its wishes came from,
    the install, the thread and its wishes, read from the ledger.

    The thread name and each verified wish id are links when a dashboard base
    exists. The request text stays off the line. No verified wish: plain text,
    the same as no base.
    """
    found, people, verified = wish_provenance(who.facts, who.thread)
    base = dashboard_base(who.home) if verified else None
    thread = _link(who.thread, _thread_url(base, who.thread)) if base else who.thread
    parts = ["Opened by resident brnrd" + (f" for {', '.join(people)}" if people else ""),
             f"install {who.home.install_id()}", f"thread {thread}"]
    # A long thread has said many wishes: the open ones name the work, a few at most.
    named = [w.id for w in found if w.open] or [w.id for w in found]
    if named:
        bits = [_link(wid, _thread_url(base, who.thread, wid)) if base and wid in verified else wid
                for wid in named[:_WISHES]]
        more = len(named) - _WISHES
        parts.append("wish " + ", ".join(bits) + (f" +{more}" if more > 0 else ""))
    return " · ".join(parts)


def cost_lines(who: _Caller) -> str:
    """With ``cost_on_pr = "on"``: each open wish's cost so far, a paragraph above the footer.
    Off by default, and empty on any failure to count: the footer never waits on a meter."""
    try:
        if load_config(who.home.root).cost_on_pr != "on":
            return ""
        from .cost import line, wish_cost
        found, _people, _verified = wish_provenance(who.facts, who.thread)
        named = [w.id for w in found if w.open] or [w.id for w in found]
        rows = []
        for ident in named[:_WISHES]:
            counted = wish_cost(who.home, who.facts, ident)
            if counted is not None:
                rows.append(f"{ident} so far: {line(counted)}")
        return "\n".join(rows) + "\n\n" if rows else ""
    except Exception:  # noqa: BLE001 - a meter never costs the footer
        return ""


def sign(body: str, line: str, who: str) -> str:
    """``body`` with ``line`` above its brnrd marker, once: a body that carries
    a footer already is left as it is. No marker: the line and one, at the end."""
    from .comments import MARK, _MARKED
    content = body.rstrip()
    marker = MARK.format(who=who)
    for match in _MARKED.finditer(content):
        before = content[:match.start()].rstrip()
        if _FOOTER.match(before.rsplit("\n", 1)[-1]):
            return body  # Also keep a signed body with text appended below its marker.
        if match.end() == len(content):
            content, marker = before, body[match.start():]
    if _FOOTER.match(content.rsplit("\n", 1)[-1]):
        return body
    return content + ("\n\n" if content else "") + line + "\n\n" + marker


def _sign_pr(who: _Caller, source: str, number: int) -> str:
    """Put the footer on pull request ``number``; a note when that could not be done.

    The receipt is already a fact: a forge that refuses the edit costs the
    footer, never the record."""
    try:
        forge = _forge_for(who.home, source)
        if forge is None:
            return ""
        old = forge.body(number)
        new = sign(old, cost_lines(who) + footer(who), who.home.install_id())
        if new != old:
            forge.set_body(number, new)
    except Exception as exc:  # noqa: BLE001 - any forge failure is said, not raised
        return f"publish: recorded, but pull request {number}'s body was not signed: {exc}"
    return ""


def claim_pr(room: Path | str, name: str, number: int, *, merged: bool = False) -> Claimed:
    """``pr.opened`` (or with ``merged``, ``pr.merged``) for this room's own thread.

    An opened pull request on GitHub is signed after its fact lands: one
    footer line above the body's brnrd marker saying whose it is (``footer``).

    git on the declared source is the evidence: the pull request's head ref
    must be a commit this thread published, and a merge needs a merge commit
    on the source's default branch with that head as its second parent.
    """
    who = _caller(room, name)
    if number <= 0:
        raise PublishError(f"publish: {number} is not a pull request number")
    source, head, note = _pull_source(who, _declared(who.home, who.thread, name), number)
    data = {"thread": who.thread, "repo": name, "number": number, "head": head}
    if merged:
        data["merge_commit"] = _merge_of(who, source, head, number)
        fact = Fact(kind="pr.merged", by=f"strand:{who.strand}", data=data,
                    id=f"pr.merged:{who.thread}:{name}:{number}")
    else:
        data["url"] = pr_url(source, number)
        fact = Fact(kind="pr.opened", by=f"strand:{who.strand}", data=data,
                    id=f"pr.opened:{who.thread}:{name}:{number}:{head}")
    fact = append(who.home, fact)
    if not merged:
        note = "\n".join(filter(None, [note, _sign_pr(who, source, number), _weakened(who, source, number)]))
    return Claimed(fact, note)


def _weakened(who: _Caller, source: str, number: int) -> str:
    """The reviewer's fact, on the pull request as it opens: the asserts its tests lose
    beside a code change (``verify.weakened``), said back to the body too."""
    from .update import slug
    from .verify import mark
    repo = slug(source)
    return mark(who.home, repo, number) if repo else ""


def _arguments(parser) -> None:
    parser.add_argument("name", help="the repo's directory name in the room")
    parser.add_argument("--room")
    parser.add_argument("--from", dest="worker", metavar="THREAD",
                        help="a thread this one opened: copy its branch here, push nothing")
    parser.add_argument("--commit", help="with --from: push the copy, if it is at this commit")
    parser.add_argument("--pr", type=int, metavar="N",
                        help="record pull request N of this thread's pushed branch as opened")
    parser.add_argument("--merged", type=int, metavar="N",
                        help="record pull request N as merged, by its merge commit on the source")


def cmd_publish(args) -> int:
    from .verbs_loom import _room
    try:
        if args.pr is not None or args.merged is not None:
            if args.worker or args.commit or (args.pr is not None and args.merged is not None):
                raise PublishError("publish: --pr and --merged each go alone, for this thread")
            got = claim_pr(_room(args.room), args.name,
                           args.pr if args.merged is None else args.merged,
                           merged=args.merged is not None)
            if got.note:
                sys.stderr.write(got.note + "\n")
            data = got.fact.data
            sys.stdout.write(f"{got.fact.kind} {data['repo']}#{data['number']} "
                             f"{data.get('merge_commit') or data['head']}"
                             + (f" {data['url']}" if data.get("url") else "") + "\n")
            return 0
        if args.worker and not args.commit:
            got = fetch_from(_room(args.room), args.name, args.worker)
            sys.stdout.write(
                f"{got.branch} {got.commit} fetched, not pushed: {got.ahead} commit(s) "
                f"the source does not have.\n"
                f"Read them: git -C {got.checkout} log -p {got.branch} --not --remotes=origin\n"
                f"Then: publish {got.repo} --from {got.thread} --commit {got.commit}\n"
            )
            return 0
        done = publish(_room(args.room), args.name, worker=args.worker, commit=args.commit)
    except (PublishError, SelfError, ValueError, OSError) as exc:
        return refuse("publish", exc)
    if done.note:
        sys.stderr.write(done.note + "\n")
    sys.stdout.write(f"{done.branch} {done.commit}\n")
    return 0


def add_publish_parser(subparsers) -> None:
    parser = subparsers.add_parser("publish")
    _arguments(parser)
    parser.set_defaults(func=cmd_publish)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(verb="publish", prog="python -m brr.loom.runtime publish")
    _arguments(parser)
    return cmd_publish(parser.parse_args(argv))
