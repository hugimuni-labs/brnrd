"""What a thread shipped: its pull requests, read from the ledger, never stored.

``publish <repo> --pr N`` writes ``pr.opened`` and ``publish <repo> --merged
N`` writes ``pr.merged``, each only after git on the source showed it. The
loom writes ``loom.started`` each time it starts or re-executes, naming the
commit its own source is at and the merged pull requests that commit holds.
A pull request merged with no ``pr.merged`` still counts: the start finds the
commit that landed an opened pull request, merged or squashed, in its own
history and names it in ``merges``. The same history delivers a wish whose
result is a pull request the latest start holds (``held_merge``). Whether a
merge is loaded is read from the latest start alone, so a rollback unloads
it. A loom whose source is not a git checkout knows no commit: its
merges are drawn as unknown, never as not loaded.
"""

from __future__ import annotations

import functools
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .ledger import Fact, append, kind_facts
from .selfrepo import git

#: The load word of a merged pull request, by what the latest start knows.
LOAD = {True: "loaded", False: "not loaded", None: "unknown"}


@dataclass(frozen=True)
class Receipt:
    thread: str
    repo: str
    number: int
    url: str
    head: str
    merge_commit: str | None
    #: In the latest start's list; ``None`` when unmerged or the start knows no commit.
    loaded: bool | None

    def state(self) -> str:
        return "merged" if self.merge_commit else "opened"

    def load(self) -> str | None:
        return LOAD[self.loaded] if self.merge_commit else None

    def line(self) -> str:
        word = self.state() + (f", {self.load()}" if self.merge_commit else "")
        return f"{self.repo}#{self.number} {word}" + (f" {self.url}" if self.url else "")


def source_root() -> Path:
    """The checkout the running loom imports, when it runs from one.

    ``BRNRD_LOOM_SOURCE`` is test-only: the suite points it away from the
    checkout under test, so no test loom fetches or moves it.
    """
    if override := os.environ.get("BRNRD_LOOM_SOURCE"):
        return Path(override)
    import brr
    from .tick_inputs import once
    return once("source-root", brr.__file__, lambda: Path(brr.__file__).resolve().parents[2])


def record_start(home, facts=None, *, root: Path | None = None, state=None) -> Fact:
    """``loom.started`` for this process. ``.git`` is looked for at the root
    itself: a site-packages install inside some other repo is not that repo.

    ``facts`` (or a checkpointed ``startupviews.StartupState``) supplies only
    the pull-request, start and update rows this needs. The git checks are
    memoized by commit and range, so a 10x ledger's repeated copies cost one
    subprocess each, not ten.
    """
    from .startupviews import StartupState
    if state is None:
        state = StartupState.from_facts(facts or ())
    root = source_root() if root is None else root
    commit, loaded, merges = None, [], {}
    if (root / ".git").exists():
        proc = git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False)
        commit = proc.stdout.strip() or None
    if commit:
        recorded = set()
        held_commits = {}
        for repo, number, merge_commit in state.merged:
            name = f"{repo}#{number}"
            recorded.add(name)
            key = str(merge_commit)
            if key not in held_commits:
                held_commits[key] = git(root, "merge-base", "--is-ancestor", key,
                                        commit, check=False).returncode == 0
            if held_commits[key]:
                loaded.append(name)
        merges = _merges_held(root, commit, state.opened, recorded)
        loaded.extend(merges)
    install = home.install_id()
    first = state.first_commit(install)
    if commit and first:
        loaded.extend(_landed_since(root, first, commit))
    if commit:
        # The resident's merge puts upstream's PRs on a second-parent line.
        # Retain the precise upstream range each checked take brought in;
        # counting all branch subjects would mistake private commits for PRs.
        from .update import merges as between
        root_text = str(root.resolve())
        ancestors, ranges = {}, {}
        for t_install, t_root, ok, new, base, tip, _mode, _own in state.updates:
            if not (t_install == install and t_root == root_text and ok):
                continue
            key = str(new)
            if key not in ancestors:
                ancestors[key] = git(root, "merge-base", "--is-ancestor", key,
                                     commit, check=False).returncode == 0
            if not ancestors[key]:
                continue
            span = (str(base), str(tip))
            if span not in ranges:
                ranges[span] = {int(number[1:]) for number in between(root, span[0], span[1])}
            numbers = ranges[span]
            for landed, _head, number in _merge_log(root, span[1]):
                if number in numbers:
                    name = f"{_repo_name(root)}#{number}"
                    loaded.append(name)
                    merges[name] = landed
    data = {"install": install, "pid": os.getpid(), "loaded": sorted(set(loaded))}
    if commit:
        data["commit"] = commit
        if merges:
            data["merges"] = merges
    before = state.last_commits().get(install)
    started = append(home, Fact(kind="loom.started", by=f"loom:{install}", data=data))
    if commit and before and before != commit:
        # Whoever moved it, the updater or a hand: the seated bodies hear it once.
        from .update import merges as between
        taken = state.latest_update(install, str(root.resolve()))
        detail = {}
        if taken and taken["ok"] and taken["new"] == commit:
            detail = {"mode": taken["mode"], "own": taken["own"]}
            landed = between(root, taken["base"], taken["tip"])
        else:
            landed = between(root, before, commit)
        append(home, Fact(kind="loom.moved", by=f"loom:{install}", id=f"loom.moved:{started.id}", data={
            "install": install, "from": before, "to": commit,
            "merges": landed, "started": started.id, **detail}))
    return started


@functools.lru_cache(maxsize=8)
def _merge_log(root: Path, commit: str) -> tuple[tuple[str, str, int], ...]:
    """``(commit, second parent or "", pull request)`` for each landing on
    ``commit``'s first-parent line, newest first: a merge commit or a squash,
    by ``update.pull_of``. A commit never changes, so one walk serves it."""
    from .update import pull_of
    text = git(root, "log", "--first-parent", "--format=%H %P%x09%s", commit, check=False).stdout
    rows = []
    for line in text.splitlines():
        hashes, _tab, subject = line.partition("\t")
        commits = hashes.split()
        if commits and (number := pull_of(subject)) is not None:
            rows.append((commits[0], commits[2] if len(commits) >= 3 else "", number))
    return tuple(rows)


def _merges_held(root: Path, commit: str, opened_rows, recorded: set[str]) -> dict[str, str]:
    """``repo#N`` to the commit that landed it in ``commit``'s history, for each
    opened pull request with no ``pr.merged``. A merge commit counts when its
    second parent is an opened head and its subject names ``#N``, as
    ``publish --merged`` proves it; a squash keeps no head, so its ``(#N)`` counts for
    the loom's own repo alone."""
    heads: dict[str, tuple[str, int]] = {}
    own: dict[int, str] = {}
    repo = _repo_name(root)
    for repo_name, number, head in opened_rows:
        name = f"{repo_name}#{number}"
        if name in recorded:
            continue
        if head:
            heads[str(head)] = (name, number)
        if repo_name == repo:
            own[number] = name
    found = {}
    for landed, head, number in (_merge_log(root, commit) if heads or own else ()):
        if head in heads and heads[head][1] == number:
            found.setdefault(heads[head][0], landed)
        elif number in own:
            # GitHub titles its own repo's landings: the number holds even
            # when the branch moved after its last ``pr.opened``.
            found.setdefault(own[number], landed)
    return found


def _landed_since(root: Path, first: str, commit: str) -> list[str]:
    """``repo#N`` for every landing on ``commit``'s first-parent line that
    ``first``, this install's first start, did not hold: what the loom has
    loaded since it began, whether or not any body recorded it. Nothing when
    ``first`` is not in ``commit``'s history (a rollback past it)."""
    if git(root, "merge-base", "--is-ancestor", first, commit, check=False).returncode != 0:
        return []
    repo = _repo_name(root)
    held = {landed for landed, _head, _n in _merge_log(root, first)}
    return [f"{repo}#{n}" for landed, _head, n in _merge_log(root, commit) if landed not in held]


#: A wish result's pull request: ``pr:N`` (the loom's own repo) or its URL.
_PULL = re.compile(r"/([^/]+)/pull/(\d+)/?$")


@functools.lru_cache(maxsize=8)
def _repo_name(root: Path) -> str:
    url = git(root, "remote", "get-url", "origin", check=False).stdout.strip()
    return (url.rstrip("/").rsplit("/", 1)[-1] if url else root.name).removesuffix(".git")


def held_merge(result: dict, start: dict | None, *, root: Path | None = None) -> str | None:
    """The merge commit in the start's commit of the pull request a wish
    result names, if the loom's source holds one: a merge commit or a squash
    that GitHub titled for it (``update.pull_of``). A ``pr:N`` names the loom's own repo;
    a URL must name it too. ``None`` when the start knows no commit."""
    commit = (start or {}).get("commit")
    if not commit:
        return None
    root = source_root() if root is None else root
    if not (root / ".git").exists():
        return None
    ref = str(result.get("ref") or "")
    if result.get("kind") == "pr" and ref.isdigit():
        number = ref
    elif (match := _PULL.search(ref)) and match.group(1) == _repo_name(root):
        number = match.group(2)
    else:
        return None
    checked = (start.get("merges") or {}).get(f"{_repo_name(root)}#{number}")
    if checked:
        return checked
    return next((landed for landed, _head, n in _merge_log(root, commit) if n == int(number)), None)


def receipts(facts, install: str) -> dict[str, list[Receipt]]:
    """Each thread's pull requests in the order first claimed; a later
    ``pr.opened`` of the same one names its newer head. Loaded is read from
    ``install``'s latest start: another machine's loom runs its own checkout.
    Read off the ledger's kind index, so a tick's thread table walks no old
    ledger."""
    if hasattr(facts, "receipts_for"):
        return facts.receipts_for(install)
    opened, merged, start = {}, {}, None
    for fact in kind_facts(facts, "pr.opened", "pr.merged", "loom.started"):
        if fact.kind in ("pr.opened", "pr.merged"):
            data = fact.data or {}
            key = (str(data.get("thread")), str(data.get("repo")), data.get("number"))
            (opened if fact.kind == "pr.opened" else merged)[key] = data
            opened.setdefault(key, None)
        elif fact.kind == "loom.started" and (fact.data or {}).get("install") == install:
            start = fact.data
    held = (set(start.get("loaded") or ()) if start and start.get("commit") else None)
    found_merges = (start.get("merges") or {}) if held is not None else {}
    found: dict[str, list[Receipt]] = {}
    for key in opened:
        thread, repo, number = key
        was, done = opened[key] or {}, merged.get(key)
        commit = (done or {}).get("merge_commit") or found_merges.get(f"{repo}#{number}")
        found.setdefault(thread, []).append(Receipt(
            thread, repo, number, str(was.get("url") or ""),
            str((done or was).get("head") or ""), commit,
            None if held is None or not commit else f"{repo}#{number}" in held))
    return found
