"""Thread decisions are README commits, landed through the self's existing door."""

import os
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

from .home import Home, atomic_write, home_of_room, strand_of_room, check_thread_id, is_git, pinned
from .ledger import read_facts
from .merge import _continue, _rebase, _rebasing, _send_locked, room_git_lock
from .port import PortError
from .project import sender_threads
from .selfrepo import ReadmeError, _env_without_pin, git, parse_readme, resolve_clone
from .tally import measured_run

CLOSED = {"settled", "retired"}

# What a long read calls as it gets past each thread: the tick's lease renewal.
# A context variable, so the board's threads never renew for a loop that hangs.
_PROGRESS: ContextVar[Callable[[], None] | None] = ContextVar("progress", default=None)


@contextmanager
def keeping(hook: Callable[[], None]):
    token = _PROGRESS.set(hook)
    try:
        yield
    finally:
        _PROGRESS.reset(token)


def progressed() -> None:
    hook = _PROGRESS.get()
    if hook is not None:
        hook()
DONE_KINDS = ("pr", "issue", "doc", "research", "file", "answer", "post", "action")


def parse_plan(text: str) -> list[tuple[bool | None, str]] | None:
    """``- step`` rows under Plan, a ``[ ]``/``[x]`` tick kept but counted by no one
    (None when the row has no box); None means there is no Plan section."""
    plan = None
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line == "## Plan"
            if inside and plan is None:
                plan = []
        elif inside:
            row = re.match(r"^\s*- (?:\[([ xX])\] )?(.+)$", line)
            if row:
                box = row.group(1)
                plan.append((None if box is None else box.lower() == "x", row.group(2)))
    return plan


def parse_done(text: str) -> list[tuple[str, str, str]]:
    """``- <kind> <ref> — <line>`` under Done; any other line there is prose."""
    done, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line == "## Done"
        elif inside:
            row = re.match(rf"^- ({'|'.join(DONE_KINDS)}) (\S+) — (.+)$", line)
            if row:
                done.append(row.groups())
    return done


def landed_reader(home: Home):
    """``read_thread`` at main for a loop over many threads: main is pinned once
    for the whole loop, not stat'ed again for each thread."""
    if not (home.root / "self/.git").exists():
        return lambda thread: read_thread(home, thread)
    snapshot = main_snapshot(home)
    return lambda thread: dict(snapshot.get(thread, {}))


def read_thread(home: Home, thread: str, ref: str = "main") -> dict:
    """Read a landed README, never a room's unlanded status."""
    path = home.thread_dir(thread) / "README.md"
    if ref == "main" and (home.root / "self/.git").exists():
        # The tick asks this per thread; the pinned snapshot already holds it.
        return dict(main_snapshot(home).get(thread, {}))
    try:
        if is_git(home.root / "self"):
            proc = git(home.root / "self", "show", f"{ref}:threads/{thread}/README.md", check=False)
            if proc.returncode:
                return {}
            text = proc.stdout
        else:
            text = path.read_text()
        data = parse_readme(text)
        plan = parse_plan(text)
        data["plan_rows"] = plan
        data["done"] = parse_done(text)
        return data
    except (OSError, ReadmeError):
        return {}


def own_thread(room: Path) -> str:
    home = home_of_room(room)
    strand = strand_of_room(room)
    from .checkpoint import Fallback, load_wishes
    try:
        loaded = load_wishes(home)
        if loaded is not None:
            thread = loaded.senders.get(strand)
            if thread is not None:
                return thread
    except Fallback:
        pass
    thread = sender_threads(read_facts(home)).get(strand)
    if thread is None:
        raise PortError("room has no thread")
    return thread


def _push_lock_write(clone: Path) -> str | None:
    """Why this room cannot take the self's push lock, or None when it can.

    A body's shell wall refuses the write outside the room unless the call
    carries a change mark that lifts it. Probing here, before the edit, keeps
    a refused landing from leaving a committed README and seat in the room.
    """
    from .merge import push_lock_target
    git_dir = push_lock_target(clone)
    if git_dir is None:
        return None
    try:
        with open(git_dir / "loom-push.lock", "a"):
            pass
    except OSError as exc:
        return (f"the self push lock {git_dir / 'loom-push.lock'} is not writable here "
                f"({exc.strerror or exc}): a walled body's shell reaches it only with a mark; "
                'prefix the command with BRNRD_SAY="change · what · for · back"')
    return None


def land(room: Path, message: str, edit: Callable[[Path], dict[str, str]]) -> None:
    """Rebase, make one scoped edit, and land it through the existing door."""
    clone = resolve_clone(room)
    blocked = _push_lock_write(clone)
    if blocked:
        raise PortError(f"landing refused before anything was written: {blocked}")
    with room_git_lock(clone):
        _land_locked(clone, message, edit)


def _land_locked(clone: Path, message: str, edit: Callable[[Path], dict[str, str]]) -> None:
    stopped = _continue(clone) if _rebasing(clone) else _rebase(clone)
    if stopped is not None:
        raise PortError(f"landing {stopped.status}: {', '.join(stopped.files)}")
    _commit_files(clone, message, edit(clone))
    _finish_landing(clone)


def _commit_files(clone: Path, message: str, files: dict[str, str]) -> None:
    for path, text in files.items():
        target = clone / path
        atomic_write(target, text)
    paths = list(files)
    git(clone, "add", "--", *paths)
    if git(clone, "diff", "--cached", "HEAD", "--quiet", "--", *paths, check=False).returncode:
        git(clone, "commit", "--only", "-m", message, "--", *paths)


def _finish_landing(clone: Path) -> None:
    outcome = _send_locked(clone)
    if outcome.status != "merged":
        raise PortError(outcome.stderr or f"landing {outcome.status}: {', '.join(outcome.files)}")


def _with_status(text: str, status: str) -> str:
    parse_readme(text)
    lines = text.splitlines(keepends=True)
    for i in range(1, lines.index("---\n", 1)):
        if lines[i].split(":", 1)[0].strip() == "status":
            lines[i] = f"status: {status}\n"
            break
    changed = "".join(lines)
    parse_readme(changed)
    return changed


def land_status(room: Path, thread: str, status: str, message: str) -> None:
    check_thread_id(thread)

    def edit(clone):
        path = f"threads/{thread}/README.md"
        return {path: _with_status((clone / path).read_text(), status)}

    land(room, message, edit)


def reopen_from_board(home: Home, thread: str, wish: str) -> None:
    """An explicit reopen also brings a closed thread back so it can wake."""
    reopen_from_person(home, thread, f"wish {wish}", statuses=CLOSED)


def reopen_from_person(home: Home, thread: str, reason: str, *,
                       statuses=frozenset({"settled"})) -> None:
    from .selfrepo import land_files

    if read_thread(home, thread).get("status") not in statuses:
        return
    check_thread_id(thread)
    path = f"threads/{thread}/README.md"
    clone = home.root / "self"
    text = git(clone, "show", f"main:{path}").stdout
    land_files(home.root, {path: _with_status(text, "open")},
               f"Reopen {thread} at the person's request on {reason}.\n\n")


def frontmatter_text(value: str) -> str:
    """One line the README grammar can hold: whitespace folded, double quotes made single."""
    return " ".join(str(value).split()).replace('"', "'")


def open_thread(room: Path, thread: str, sender: str, text: str,
                body_choice: str | None = None, repo_sources: tuple[str, ...] | list[str] = (),
                opened_for: tuple[str, ...] | list[str] = (),
                wish_lines: dict[str, str] | None = None, *, letter: str,
                opening_install: str | None = None,
                prepare: Callable[[str, dict[str, str]], None]) -> None:
    from .port import _current_label
    check_thread_id(thread)
    if opening_install is not None:
        from .home import check_install
        check_install(opening_install)
    home = home_of_room(room)
    own = sender_threads(read_facts(home)).get(sender)
    if own is None:
        raise PortError("send: opening a thread requires a sender with a thread")
    if _current_label(resolve_clone(room), sender).taint:
        raise PortError("send: a tainted strand cannot open a thread on main; "
                        f"send a clean letter to {home_of_room(room).main_thread()} instead")
    if body_choice is not None:
        from .adapters import body_label, core_refusal, menu_line, parse_choice, tank_refusal
        try:
            shell, core, tank = parse_choice(body_choice)
        except ValueError as exc:
            hint = menu_line(home)
            raise PortError(f"send: --body {exc}" + (f"; {hint}" if hint else ""))
        reason = core_refusal(shell, core) or tank_refusal(home, shell, tank)
        if reason:
            raise PortError(f"send: --body {body_choice!r}: {reason}")
        body_choice = body_label(shell, core, tank)
    from .adapters import RepoSeatError, repos
    if any("\n" in source or "\r" in source for source in repo_sources):
        raise PortError("send: --repo must be one seat line")
    seat = (f"body: {body_choice}\n" if body_choice is not None else "")
    seat += "".join(f"repo: {source}\n" for source in repo_sources)
    # Resolved as the router will at start, so a seat it would refuse is
    # refused here, while the opener is still in its turn to correct it.
    try:
        repos(seat, home)
    except RepoSeatError as exc:
        raise PortError(f"send: {exc}") from None
    first = text.split("\n", 1)[0]
    # The wish's line is copied beside its id: INDEX.md is built in the room,
    # which has no ledger. A copy of an immutable fact, like a letter id.
    lines = "".join(f'wish-{ident}: "{frontmatter_text((wish_lines or {}).get(ident, ""))}"\n'
                    for ident in opened_for if (wish_lines or {}).get(ident, "").strip())
    readme = (f"---\nid: {thread}\nstatus: open\ntense: plan\n"
              f"opened-by: thread:{own}\nopening-letter: {letter}\n"
              + (f"opened-for: [{', '.join(opened_for)}]\n" if opened_for else "")
              + lines
              + (f"opening-install: {opening_install}\n" if opening_install else "")
              + f"---\n# {first}\n")
    parse_readme(readme)

    def edit(clone):
        path = f"threads/{thread}/README.md"
        if git(clone, "cat-file", "-e", f"origin/main:{path}", check=False).returncode == 0:
            raise PortError(f"send: thread {thread} was opened meanwhile; send to the existing thread")
        files = {path: readme}
        if seat:
            files[f"threads/{thread}/seat"] = seat
        for name in files:
            if (clone / name).exists():
                raise PortError(f"send: opening would overwrite {name}")
        prepare(message, files)
        return files

    message = f"open {thread} from thread:{own}"
    land(room, message, edit)


def resume_opening(room: Path, message: str, files: dict[str, str], letter: str) -> None:
    """Finish the exact scoped commit prepared before the first Git write."""
    clone = resolve_clone(room)
    blocked = _push_lock_write(clone)
    if blocked:
        raise PortError(f"landing refused before anything was written: {blocked}")
    readme = next(iter(files))
    with room_git_lock(clone):
        git(clone, "fetch", "origin", "main")
        landed = git(clone, "show", f"origin/main:{readme}", check=False)
        if landed.returncode == 0:
            if parse_readme(landed.stdout).get("opening-letter") == letter:
                return
            raise PortError(f"send: another opening landed {readme}")
        local = git(clone, "show", f"HEAD:{readme}", check=False)
        if local.returncode != 0 or parse_readme(local.stdout).get("opening-letter") != letter:
            if _rebasing(clone):
                stopped = _continue(clone)
                if stopped is not None:
                    raise PortError(f"landing {stopped.status}: {', '.join(stopped.files)}")
                local = git(clone, "show", f"HEAD:{readme}", check=False)
                if local.returncode == 0 and parse_readme(local.stdout).get("opening-letter") == letter:
                    _finish_landing(clone)
                    return
            for name, expected in files.items():
                target = clone / name
                staged = git(clone, "show", f":{name}", check=False)
                if ((target.exists() and target.read_text() != expected)
                        or (staged.returncode == 0 and staged.stdout != expected)):
                    raise PortError(f"send: opening retry would overwrite changes in {name}")
            _commit_files(clone, message, files)
        _finish_landing(clone)


def settle(room: Path, thread: str, why: str, retire: bool = False,
           hand_to: str | None = None, word: str | None = None, cites: str | None = None) -> None:
    if not why.strip():
        raise PortError("settle: --why is empty")
    home = home_of_room(room)
    data = read_thread(home, thread)
    if not data:
        raise PortError(f"settle: no thread {thread} on main")
    own = own_thread(room)
    opener = data.get("opened-by", "")
    # The opener settles; when the opener is a thread no body runs here (its `for:` names another
    # loom or a person's conversation), the home thread hears for it, as it hears its breaches.
    from .spend import door
    hears = door(home, opener) if str(opener).startswith("thread:") else None
    if hears != own and not (
        own == thread and (not opener or str(opener).startswith("person:"))
    ):
        may = f"thread:{hears}" if hears else (opener or "its own body on a person’s word")
        raise PortError(f"settle: only {may} may settle {thread}")
    from .ledger import append
    from .project import _destination, fold
    from .verbs_wishes import wish_fact
    from .wishes import wishes

    facts = read_facts(home)
    if cites:
        from .cites import check_cite
        check_cite(facts, cites, thread)
    mine = [w for w in wishes(facts).values() if w.thread == thread]
    in_hand = sorted(w.id for w in mine if w.state in {"heard", "read", "granting"})
    if opener != f"thread:{own}" and in_hand:
        # A person's thread with work in hand settles on their word, never on
        # silence: the body judges the reply and cites it; the loom checks who
        # wrote it. With nothing in hand there is nothing to hear: a delivered
        # wish keeps its state and still waits on their verdict.
        said = next((f for f in fold(facts).accepted if f.kind == "letter" and f.id == word), None)
        if said is None or not str(said.data.get("from", "")).startswith(("p-", "person:")) \
                or _destination(said.data) != thread:
            raise PortError(f"settle: {thread} settles on its person's word: "
                            f"--word <their letter to {thread}>")
    from .guards import for_room, violations
    # The settled thread's own rooms too: an opener settling a child would
    # otherwise judge only the room it settles from.
    rooms = {Path(room).resolve(): own}
    for strand, served in sender_threads(facts).items():
        if served == thread and home.room(strand).is_dir():
            rooms.setdefault(home.room(strand).resolve(), thread)
    broken = []
    for where, serving in rooms.items():
        lines = violations(for_room(where, serving)[0], where)
        broken += [f"{where.name}: {line}" for line in lines]
    if broken:
        raise PortError("settle: a path guard is broken in this thread's rooms:\n" + "\n".join(broken))
    # Silence archives a thread, never accepts a wish: a delivered wish stays
    # delivered on the settled thread, and a later verdict that puts it back
    # to work reopens the thread (reopen_for). --hand-to moves them instead.
    pending = sorted(w.id for w in mine if w.state == "delivered")
    if hand_to is not None:
        check_thread_id(hand_to)
        if hand_to == thread or not home.routable(hand_to):
            raise PortError("settle: --hand-to must name another thread on main")
    handed = [wish_fact(facts, by="strand:" + strand_of_room(room), ident=ident, thread=hand_to)
              for ident in pending] if hand_to is not None else []
    for fact in reopen_for(room, handed):
        append(home, fact)
    for stamp in handed:
        append(home, stamp)
    land_status(room, thread, "retired" if retire else "settled", f"settle {thread}: {why}" + (f" (cites {cites})" if cites else ""))


IN_HAND = frozenset({"heard", "read", "scoped", "granting"})


def reopen_for(room: Path, stamps) -> list:
    """Work placed on a closed thread opens it again, whatever placed it.

    A stamp is work when the wish is in hand after it: new, or moved back from
    a verdict to heard, read or granting. A letter cited on a delivered wish
    leaves it delivered, waiting on the person, so the thread stays settled
    and no body wakes for it (w-fu0i49mzlfa3). The status line on main stays
    the one store: it flips to ``open`` here, before the stamp lands. The
    returned ``thread.reopened`` facts are the event the next wake reads,
    never a state.
    """
    from brr.daemon2.facts import Fact
    from .home import mint
    from .ledger import read_facts
    from .registry import admit
    from .wishes import wishes
    home = home_of_room(room)
    out, seen = [], set()
    facts = None
    for stamp in stamps:
        thread = stamp.data.get("thread")
        if not thread or thread in seen:
            continue
        status = read_thread(home, thread).get("status")
        if status not in CLOSED:
            continue
        facts = read_facts(home) if facts is None else facts
        after = wishes([*facts, stamp]).get(stamp.data["wish"])
        if after is None or after.state not in IN_HAND:
            continue
        seen.add(thread)
        sha, why, _ = closing_commit(home, thread)
        land_status(room, thread, "open", f"reopen {thread}: {stamp.data['wish']} placed on it")
        fact = Fact(kind="thread.reopened", by=stamp.by, id="thread.reopened:" + mint(12),
                    data={"thread": thread, "wish": stamp.data["wish"], "was": status,
                          "closed": sha, "why": why})
        admit(fact)
        out.append(fact)
    return out


def effects(home: Home, stamps, reopened) -> list[str]:
    """What placing ``stamps`` did beyond the ledger, one line each, for the verb's
    output: a thread reopened, or a stamp on a closed thread that wakes nobody."""
    out = [f"reopened {f.data['thread']} (was {f.data['was']}): {f.data['wish']} is work there; a body wakes on it"
           for f in reopened]
    done = {f.data["thread"] for f in reopened}
    for stamp in stamps:
        thread = stamp.data.get("thread")
        if not thread or thread in done:
            continue
        status = read_thread(home, thread).get("status")
        if status in CLOSED:
            done.add(thread)
            out.append(f"recorded on {thread} ({status}); nobody wakes: {stamp.data['wish']} is not back in hand")
    return out


_closing: dict[tuple[str, str, str], tuple[str, str, str]] = {}
#: The main revision each root's cached closing answers were computed for.
_closing_main: dict[str, str] = {}


def _drop_closing_root(root: str) -> None:
    for key in [k for k in _closing if k[0] == root]:
        _closing.pop(key, None)
    _closing_main.pop(root, None)


def _cached_closing(root: str, thread: str):
    for (cached_root, cached_thread, _blob), value in _closing.items():
        if cached_root == root and cached_thread == thread:
            return value
    return None


def _changed_closing_paths(home: Home, prior: str, revision: str):
    """Threads whose status-line history changed between two main revisions.

    Returns a set of thread ids, or None when the history cannot be compared
    safely (replaced/rewritten history, unknown commit, not a repository):
    callers then drop every cached answer for the root, the safe fallback.
    """
    repo = home.root / "self"
    proc = git(repo, "merge-base", "--is-ancestor", prior, revision, check=False)
    if proc.returncode != 0:
        return None
    root = str(home.root)
    paths = sorted({f"threads/{k[1]}/README.md" for k in _closing if k[0] == root})
    if not paths:
        return set()
    # -G walks commits: a status change and its revert are both seen even when
    # the final tree (and README blob) is byte-identical to the cached one.
    text = git(repo, "log", "-p", "--unified=0", "-G", "^status:", "--format=",
               f"{prior}..{revision}", "--", *paths, check=False).stdout
    changed = set()
    current = None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            match = re.match(r"diff --git a/(.*) b/(.*)$", line)
            current = match.group(2) if match else None
        elif current in paths and (line.startswith("+status:") or line.startswith("-status:")):
            changed.add(current.split("/")[1])
    return changed


def _sync_closing(home: Home, revision: str) -> None:
    """Bring cached closing answers to ``revision``, invalidating touched paths."""
    root = str(home.root)
    prior = _closing_main.get(root)
    if prior == revision:
        return
    if prior is not None:
        changed = _changed_closing_paths(home, prior, revision)
        if changed is None:
            _drop_closing_root(root)
        else:
            for key in [k for k in _closing if k[0] == root and k[1] in changed]:
                _closing.pop(key, None)
    _closing_main[root] = revision


def closing_commit(home: Home, thread: str, tree: tuple[str, dict[str, str]] | None = None) -> tuple[str, str, str]:
    """The commit that last changed the status line: (sha, why, writing strand).

    The answer is kept per README blob on main and revalidated as main moves:
    a path whose status history changed since the cached revision, including a
    change reverted to the same bytes, is dropped; history replacement drops
    the root's cache; a body-only change carries the same answer to the new
    blob. The history lookup is pinned to the tree revision it was read at.
    """
    ref, blobs = tree if tree is not None else main_tree(home.root / "self")
    revision = ref or "main"
    _sync_closing(home, revision)
    path = f"threads/{thread}/README.md"
    blob = blobs.get(path, "")
    key = (str(home.root), thread, blob)
    if key not in _closing:
        cached = _cached_closing(str(home.root), thread)
        if cached is not None:
            _closing[key] = cached
        else:
            progressed()
            _closing[key] = _closing_commit(home, path, revision)
    return _closing[key]


def _closing_commit(home: Home, path: str, revision: str = "main") -> tuple[str, str, str]:
    text = git(home.root / "self", "log", "-1", "-G", "^status:", "--format=%H%n%s%n%(trailers:key=Loom-Strand,valueonly)",
               revision, "--", path, check=False).stdout.splitlines()
    if len(text) < 2:
        return "", "", ""
    commit, subject, *writer = text
    return commit, subject.partition(": ")[2] or subject, writer[0].strip() if writer else ""


def closing_commits(home: Home, threads, tree: tuple[str, dict[str, str]] | None = None) -> dict[str, tuple[str, str, str]]:
    """Batched :func:`closing_commit`: one history walk for every thread needing one.

    Cache answers stay valid across main moves unless the path's status
    history changed since the cached revision (change-and-revert included);
    untouched body edits carry their answer to the new blob; replaced history
    drops the cache. The history walk is pinned to the tree revision so the
    blobs and the commits they are judged against are the same tree.
    """
    ref, blobs = tree if tree is not None else main_tree(home.root / "self")
    revision = ref or "main"
    _sync_closing(home, revision)
    results = {}
    missing = []
    for thread in threads:
        path = f"threads/{thread}/README.md"
        blob = blobs.get(path, "")
        key = (str(home.root), thread, blob)
        if key in _closing:
            results[thread] = _closing[key]
            continue
        cached = _cached_closing(str(home.root), thread)
        if cached is not None:
            _closing[key] = cached
            results[thread] = cached
            continue
        missing.append((thread, path, key))
    if missing:
        progressed()
        found = _closing_commits(home, [path for _, path, _ in missing], revision)
        for thread, path, key in missing:
            value = found.get(path, ("", "", ""))
            _closing[key] = value
            results[thread] = value
    return results


#: Above this many threads, one walk over every README is cheaper than naming each.
GLOB_PATHS = 8


def _closing_commits(home: Home, paths, revision: str = "main") -> dict[str, tuple[str, str, str]]:
    found: dict[str, tuple[str, str, str]] = {}
    wanted = set(paths)
    if not wanted:
        return found
    # Git tries every path on every commit: 289 closed threads took 9.7 s of the
    # tick after a reload, the one glob 1.1 s (2026-12-26). A README moved from
    # another thread stays an added file, as a log of its own path sees it.
    where = sorted(wanted) if len(wanted) <= GLOB_PATHS else [":(glob)threads/*/README.md"]
    text = git(home.root / "self", "log", "-p", "--unified=0", "--no-renames", "-G", "^status:",
               "--format=%x1e%H%n%s%n%(trailers:key=Loom-Strand,valueonly)%x1f",
               revision, "--", *where, check=False).stdout
    for block in text.split("\x1e"):
        head, sep, diff = block.partition("\x1f")
        if not sep:
            continue
        lines = head.splitlines()
        if len(lines) < 2:
            continue
        sha, subject = lines[0].strip(), lines[1]
        writer = lines[2].strip() if len(lines) > 2 else ""
        commit = (sha, subject.partition(": ")[2] or subject, writer)
        current = None
        for line in diff.splitlines():
            if line.startswith("diff --git "):
                match = re.match(r"diff --git a/(.*) b/(.*)$", line)
                current = match.group(2) if match else None
            elif (current in wanted and current not in found
                  and (line.startswith("+status:") or line.startswith("-status:"))):
                found[current] = commit
        if len(found) == len(wanted):
            break
    return found

_MAIN_SNAPSHOTS = {}
_MAIN_TREES = {}
_READMES = {}
_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


_TIPS = {}
#: Each repo's two ref files as strings: the tick asks hundreds of times, and building the
#: two ``Path`` objects cost more than the two stats.
_REF_FILES: dict = {}


def _ref_stat(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def main_tip(repo: Path) -> str:
    """The commit main names. Read from the ref itself when it can be: the
    tick asks many times, and a git process each time was most of its cost.
    The ref files are reread only when one is replaced or rewritten: git
    renames a new ref into place, so its inode or mtime always moves.
    Inside :func:`~.home.one_main` the ref is read once for the block."""
    return pinned(("tip", repo), lambda: _main_tip(repo))


def _main_tip(repo: Path) -> str:
    files = _REF_FILES.get(repo)
    if files is None:
        files = _REF_FILES[repo] = (str(repo / ".git/refs/heads/main"), str(repo / ".git/packed-refs"))
    key = (_ref_stat(files[0]), _ref_stat(files[1]))
    cached = _TIPS.get(repo)
    if cached and cached[0] == key and (key[0] or key[1]):
        return cached[1]
    tip = _read_tip(repo)
    _TIPS[repo] = (key, tip)
    return tip


def _read_tip(repo: Path) -> str:
    try:
        loose = (repo / ".git/refs/heads/main").read_text().strip()
        if _SHA.fullmatch(loose):
            return loose
    except OSError:
        pass
    try:
        for line in (repo / ".git/packed-refs").read_text().splitlines():
            sha, _, name = line.partition(" ")
            if name == "refs/heads/main" and _SHA.fullmatch(sha):
                return sha
    except OSError:
        pass
    return git(repo, "rev-parse", "main").stdout.strip()


def main_tree(repo: Path) -> tuple[str, dict[str, str]]:
    """main's commit and the blob of each file under threads/: one git call per new commit."""
    tip = main_tip(repo)
    cached = _MAIN_TREES.get(repo)
    if cached and cached[0] == tip:
        return cached
    blobs = {}
    for line in git(repo, "ls-tree", "-r", tip, "--", "threads").stdout.splitlines():
        meta, tab, path = line.partition("\t")
        if tab and len(meta.split()) == 3:
            blobs[path] = meta.split()[2]
    _MAIN_TREES[repo] = (tip, blobs)
    return tip, blobs


def readme_at(home: Home, thread: str, blob: str, ref: str) -> dict:
    """A landed README parsed once per content: a commit elsewhere rereads nothing."""
    key = (home.root / "self", thread, blob)
    if key not in _READMES:
        try:
            _READMES[key] = read_thread(home, thread, ref)
        except ValueError:
            _READMES[key] = {}
    return _READMES[key]


def _bulk_readmes(home: Home, repo: Path, ref: str, items) -> dict:
    """Read many README blobs in one ``git cat-file --batch`` call.

    ``read_thread`` starts one git process per thread; a CLI read over ~430
    threads spent seconds there. The batch call returns the same parsed rows.
    """
    input_text = "".join(blob + "\n" for _thread, blob in items)
    try:
        proc = measured_run(["git", "cat-file", "--batch"], cwd=repo, env=_env_without_pin(),
                              input=input_text.encode(), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, check=False)
    except OSError:
        return {}
    if proc.returncode:
        return {}
    out, data, pos = {}, proc.stdout, 0
    for thread, blob in items:
        nl = data.find(b"\n", pos)
        if nl < 0:
            break
        header = data[pos:nl].split()
        pos = nl + 1
        if len(header) < 3 or header[1] != b"blob":
            out[(thread, blob)] = {}
            continue
        try:
            size = int(header[2])
        except ValueError:
            out[(thread, blob)] = {}
            continue
        body = data[pos:pos + size]
        pos += size
        if data[pos:pos + 1] == b"\n":
            pos += 1
        try:
            text = body.decode("utf-8")
            parsed = parse_readme(text)
            parsed["plan_rows"] = parse_plan(text)
            parsed["done"] = parse_done(text)
        except (OSError, ReadmeError, UnicodeDecodeError, ValueError):
            parsed = {}
        out[(thread, blob)] = parsed
    return out


def main_snapshot(home: Home, tree: tuple[str, dict[str, str]] | None = None) -> dict[str, dict]:
    """Pin main once; both inventory and README fields come from that tree.

    A caller that also walks main's tree passes the ``main_tree`` it read, so a
    commit landing between two reads cannot split one view across two tips.
    """
    repo = home.root / "self"
    versioned = is_git(repo)
    if versioned:
        ref, blobs = tree or main_tree(repo)
        cached = _MAIN_SNAPSHOTS.get(repo)
        if cached and cached[0] == ref:
            return cached[1]
        missing = []
        for path, blob in blobs.items():
            parts = path.split("/")
            if len(parts) == 3 and parts[2] == "README.md" and blob:
                key = (home.root / "self", parts[1], blob)
                if key not in _READMES:
                    missing.append((parts[1], blob))
        if missing:
            for (thread, blob), parsed in _bulk_readmes(home, repo, ref, missing).items():
                _READMES[(home.root / "self", thread, blob)] = parsed
    else:
        ref = "main"
        blobs = {p.relative_to(repo).as_posix(): "" for p in (repo / "threads").glob("*/README.md")}
    result = {}
    for path, blob in blobs.items():
        progressed()
        parts = path.split("/")
        if len(parts) == 3 and parts[2] == "README.md":
            try:
                data = readme_at(home, parts[1], blob, ref) if blob else read_thread(home, parts[1], ref)
            except ValueError:
                continue
            if data:
                result[parts[1]] = data
    if is_git(repo):
        _MAIN_SNAPSHOTS[repo] = (ref, result)
        for key in [k for k in _READMES if k[0] == repo and blobs.get(f"threads/{k[1]}/README.md") != k[2]]:
            del _READMES[key]
    return result
