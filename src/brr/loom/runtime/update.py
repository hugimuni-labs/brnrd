"""A green main tip, or with ``update = stable`` the newest green release tag, is offered to the resident;
clean updates without own commits are taken automatically by default. Both move the same checkout the same way: stable is a target, not an install kind.

Offers and decisions live in the ledger. The loop polls off-thread, sends one
notice per open offer, and re-execs only after take checked the merged tree.
The existing CI gate judgment is shared; checked reloads have a bounded idle wait.
Followers instead take the current inbox holder's running commit from shared
receipts, only when upstream contains it and the checkout is clean with no own
commits. They use the same checked take, but never force a reload past idle.
"""

from __future__ import annotations

import json
import os
import sys
import fcntl
from functools import lru_cache
from contextlib import contextmanager
import re
import subprocess
import threading
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .config import resolve_secret
from .selfrepo import git

EVERY = 300
#: Seconds between looks for an idle tick while an offer waits: a look reads the ledger.
LOOK_EVERY = 5
#: Red/pending all-check CI reads use the normal poll cadence, not the idle look cadence.
RETRY_EVERY = EVERY
#: Check conclusions that count as passed; any other completed one is red.
PASSED = {"success", "neutral", "skipped"}
#: Seconds a ``since`` judgment with no run started since reads pending: GitHub
#: registers a rerun's check runs a few seconds after ``gh run rerun`` returns.
RERUN_GRACE = 120
#: How many unchecked commits on main's tip ``poll`` steps over: the receipt line's push after a release is one.
UNCHECKED = 5
# UTF-8 bytes for the PR detail shared by the letter and its offer fact.
DETAIL_BYTES = 4500
BODY_CHARS = 300


def _moment(text) -> datetime | None:
    """A GitHub or fact timestamp, aware; None when absent or unreadable."""
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
#: A checked tree waits at most five minutes for open calls to end. Re-exec
#: preserves live body processes; the next image inherits their rooms.
MAX_WAIT = 300
_MERGE = re.compile(r"^Merge pull request #(\d+)")
#: GitHub's squash and rebase-squash title: the pull request's title, then `` (#N)``.
_SQUASH = re.compile(r"\(#(\d+)\)$")


def pull_of(subject: str) -> int | None:
    """The pull request a commit on main lands, by the subject GitHub writes:
    ``Merge pull request #N …`` for a merge commit, ``… (#N)`` for a squash."""
    m = _MERGE.match(subject) or _SQUASH.search(subject.rstrip())
    return int(m.group(1)) if m else None


class Refused(Exception):
    """The checkout is not one the updater may touch; the message says why."""


@dataclass(frozen=True)
class Offer:
    old: str
    new: str
    pulls: tuple[dict, ...] = ()
    #: What ``new`` is: ``main``, or the release tag stable follows (``v0.7.2``).
    name: str = "main"


@dataclass(frozen=True)
class Held:
    """Main's tip is red on a check its pull request had to pass: the loom stays on ``head``."""
    tip: str
    head: str
    check: str


def slug(url: str) -> str | None:
    """``owner/repo`` of a GitHub remote, https or ssh."""
    if url.startswith("git@github.com:"):
        path = url.partition(":")[2]
    else:
        parts = urlsplit(url)
        if parts.hostname != "github.com":
            return None
        path = parts.path
    path = path.strip("/").removesuffix(".git")
    return path if path.count("/") == 1 else None


def gh_login() -> str:
    """This machine's gh token; ``""`` when gh is missing or signed out."""
    try:
        gh = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True,
                            timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return gh.stdout.strip() if gh.returncode == 0 else ""


class GitHubChecks:
    """A commit's check runs, read with the home's forge token, else the machine's gh
    login, else no token: GitHub's public API reads a public repository's checks."""

    def __init__(self, forge_token: str | None, token: str | None = None):
        #: ``token``, when given, is the value itself; ``""`` reads a public repository with none.
        self.forge_token, self.token = forge_token, token

    def _token(self) -> str:
        if self.token is not None:
            return self.token
        if self.forge_token:
            return resolve_secret(self.forge_token)
        # A stranger who never ran `gh auth login` follows main anonymously; a raise
        # here was re-raised every tick and reached their chat (stranger-walk, snag 2).
        return gh_login()

    def _get(self, repo: str, path: str) -> dict:
        token = self._token()
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/{path}",
            headers={"Accept": "application/vnd.github+json",
                     **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)

    def description(self, url: str, number: int) -> dict:
        data = self._get(slug(url), f"pulls/{number}")
        return {"number": number, "title": data["title"], "body": data.get("body") or ""}

    def _runs(self, repo: str, sha: str) -> list[dict]:
        path = f"commits/{sha}/check-runs?per_page=100"
        data = self._get(repo, path)
        runs = list(data.get("check_runs") or [])
        page = 1
        while len(runs) < data.get("total_count", len(runs)):
            page += 1
            more = self._get(repo, f"{path}&page={page}").get("check_runs") or []
            if not more:
                raise Refused("incomplete CI check listing; not taking update")
            runs.extend(more)
        return runs

    def ran(self, url: str, sha: str) -> bool:
        """Whether any check ran on ``sha``. A push made with a workflow's own token starts none: receipt-line.yml's
        README commit after every release sat on main's tip with no runs, read pending for ever, and held every
        following loom until the next merge (0.7.1, 2026-11-10: #2679 merged 15:37Z, unloaded at 16:15Z)."""
        repo = slug(url)
        return repo is None or bool(self._runs(repo, sha))

    def gates(self, url: str, pull: int | None) -> set[str] | None:
        """The checks pull request ``pull`` had to pass: those that ran on its head, not skipped.

        A check main runs that its pull request never did is a deploy, not a gate: 29f304c9
        held the loom ~2 h on publish-container's "Build and publish image", a registry push
        that failed with every code check green (2026-11-01). ``None``, every check counts,
        when the commit names no pull request or its head ran none."""
        repo = slug(url)
        if pull is None or repo is None:
            return None
        try:
            head = str((self._get(repo, f"pulls/{pull}").get("head") or {}).get("sha") or "")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        ran = {str(r.get("name")) for r in self._runs(repo, head) if r.get("conclusion") != "skipped"} if head else set()
        return ran or None

    def judge(self, url: str, sha: str, gates: set[str] | None = None, since: str | None = None,
              now: datetime | None = None) -> tuple[str, str]:
        """(``verdict``, the first red check's name or ``""``), over ``gates`` when given.

        ``since``, a park's time, drops a run that had concluded before it once
        a run of the same name started at or after it: a park made after ``gh run rerun``
        waits for the new attempt, not the old red. With none started since, the first
        ``RERUN_GRACE`` seconds read pending (the rerun not yet registered), then
        every run counts, as without ``since``."""
        repo = slug(url)
        if repo is None:
            raise Refused(f"origin {url} is not on GitHub: no CI to read")
        runs = [r for r in self._runs(repo, sha) if gates is None or r.get("name") in gates]
        parked = _moment(since) if since else None
        if parked is not None:
            def before(r, field):
                moment = _moment(r.get(field))
                return moment is not None and moment < parked
            # A run queued but not started counts as started since: it is the rerun.
            again = {r.get("name") for r in runs if not before(r, "started_at")}
            if again:
                # Only a check that ran again drops its old attempt. A deploy main starts after the park
                # reruns nothing: a806f808 read green over a red shard, on six publishes (2026-12-08).
                runs = [r for r in runs if not (before(r, "completed_at") and r.get("name") in again)]
            elif ((now or datetime.now(timezone.utc)) - parked).total_seconds() < RERUN_GRACE:
                return "pending", ""
        # A run with a conclusion is done, even when GitHub left its status in_progress.
        done = [r for r in runs if r.get("status") == "completed" or r.get("conclusion")]
        # A failure that ended before a live run started is being rerun: #2506's
        # "Backend tests" read red for 5 minutes while its shard reran (2026-10-29).
        live = [str(r.get("started_at") or "~") for r in runs if r not in done]
        for r in done:
            if (r.get("conclusion") not in PASSED
                    and not (r.get("completed_at") and any(start > r["completed_at"] for start in live))):
                return "red", str(r.get("name") or "?")
        if not runs or len(done) < len(runs):
            return "pending", ""
        return "green", ""

    def verdict(self, url: str, sha: str, since: str | None = None) -> str:
        """``green`` when every run passed, ``red`` when one failed, else ``pending``."""
        return self.judge(url, sha, since=since)[0]


#: Main's tip as this process last fetched it, for the wake's ``loom:`` line.
SEEN: dict = {}


class DevSource:
    """A git checkout that can merge origin main into any current branch."""

    def __init__(self, root: Path, forge):
        self.root, self.forge = root, forge
        self.descriptions = {}
        #: Read each landing pull request's description for the offer. ``brnrd update`` prints none, so it
        #: turns this off: one request per merged PR spent an anonymous hour's 60 on an install 197 merges behind.
        self.describe = True

    def _git(self, *args: str, check: bool = True) -> str:
        return git(self.root, *args, check=check).stdout.strip()

    def _ancestor(self, older: str, newer: str) -> bool:
        return git(self.root, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0

    def refusal(self) -> str:
        """Why the checkout may not move now; empty when it may."""
        dirty = self._git("status", "--porcelain", "--untracked-files=no").splitlines()
        if dirty:
            return (f"checkout {self.root} has {len(dirty)} uncommitted change"
                    f"{'s' * (len(dirty) > 1)} ({dirty[0].strip()}): commit tracked changes first; not touched")
        return ""

    def poll(self) -> Offer | Held | None:
        """Off the loop: the move main's green tip offers, the red check holding a red one."""
        url = self._git("remote", "get-url", "origin")
        self._git("fetch", "--quiet", "--no-tags", "origin", "refs/heads/main")
        tip, head = self._git("rev-parse", "FETCH_HEAD"), self._git("rev-parse", "HEAD")
        SEEN.update(tip=tip, at=time.time(), name="main")
        if tip == head or self._ancestor(tip, head):
            return None
        # A tip no check ran on and no pull request gated is never judged: the move goes as far as its first parent
        # that is (``GitHubChecks.ran``). A merge whose runs are not registered yet still waits, as pending.
        target = tip
        subject = self._git("log", "-1", "--format=%s", target)
        for _ in range(UNCHECKED):
            if pull_of(subject) is not None or self.forge.ran(url, target):
                break
            parent = self._git("rev-parse", f"{target}^1")
            if self._ancestor(parent, head):
                return None
            target = parent
            subject = self._git("log", "-1", "--format=%s", target)
        return self._judged(url, head, target, subject)

    def _judged(self, url: str, head: str, target: str, subject: str, name: str = "main") -> Offer | Held | None:
        """The offer ``target`` makes once its checks are green; the red check holding it; else nothing yet."""
        state, red = self.forge.judge(url, target, self.forge.gates(url, pull_of(subject)))
        if state == "red":
            return Held(target, head, red)
        if state != "green":
            return None
        if self._ancestor(target, head):
            return None
        base = self._git("merge-base", head, target)
        pulls = []
        subjects = self._git("log", "--first-parent", "--reverse", "--format=%s", f"{base}..{target}")
        for subject in subjects.splitlines():
            number = pull_of(subject)
            if number is None:
                continue
            key = (url, number)
            if key not in self.descriptions:
                data = {"number": number, "title": subject, "body": ""}
                if self.describe:
                    try:
                        data = self.forge.description(url, number)
                    except Exception:
                        # Descriptive enrichment must never block a green update.
                        pass
                self.descriptions[key] = pull_summary(url, number, data)
            pulls.append(self.descriptions[key])
        return Offer(head, target, tuple(pulls), name)

    def apply(self, offer: Offer, *, fast_forward: bool = False) -> tuple[str, str, int]:
        """Merge on the current branch; abort conflicts without retaining tree changes."""
        if why := self.refusal():
            raise Refused(why)
        if self._git("rev-parse", "--verify", "-q", "MERGE_HEAD", check=False):
            raise Refused("a merge is already in progress; finish or abort it first")
        before = self._git("rev-parse", "HEAD")
        own = int(self._git("rev-list", "--count", f"{offer.new}..{before}"))
        if fast_forward and (own or self._git("status", "--porcelain")):
            raise Refused("automatic take requires a clean checkout with no own commits")
        mode = "merge" if own else "fast-forward"
        if self._ancestor(offer.new, before):
            return before, "merge" if own else "fast-forward", own
        result = git(self.root, "-c", "core.hooksPath=/dev/null", "merge", "--no-edit",
                     "--no-autostash", "--ff-only" if fast_forward else "--ff", offer.new, check=False)
        if result.returncode:
            conflicts = self._git("diff", "--name-only", "--diff-filter=U")
            if self._git("rev-parse", "--verify", "-q", "MERGE_HEAD", check=False):
                self._git("merge", "--abort")
            raise Refused("update merge aborted; checkout left as it was. "
                          + ("Conflicting files: " + conflicts.replace("\n", ", ") if conflicts
                             else result.stderr.strip()))
        return before, mode, own


#: A release tag stable follows: ``v`` and three numbers. A suffix (``v0.8.0rc1``) is a pre-release, never followed.
RELEASE = re.compile(r"refs/tags/v(\d+)\.(\d+)\.(\d+)")


def newest_release(listing: str) -> tuple[str, str] | None:
    """``(tag, commit)`` of the highest release in ``git ls-remote --tags`` output; an annotated tag's
    peeled ``^{}`` line names its commit."""
    commits, numbers = {}, {}
    for line in listing.splitlines():
        sha, _, ref = line.partition("\t")
        peeled = ref.endswith("^{}")
        ref = ref.removesuffix("^{}")
        if not (match := RELEASE.fullmatch(ref)):
            continue
        tag = ref.removeprefix("refs/tags/")
        numbers[tag] = tuple(map(int, match.groups()))
        if peeled or tag not in commits:
            commits[tag] = sha
    if not numbers:
        return None
    tag = max(numbers, key=numbers.get)
    return tag, commits[tag]


class ReleaseSource(DevSource):
    """The same checkout, offered origin's newest release tag instead of main's tip.

    A release tag is a merge on main (release.yml checks it), so it is judged by main's own gate, merged by
    ``apply`` like any offer and rolled back by the same take check. A checkout ahead of every release (one
    installed from main, then set to stable) stays where it is until a release passes it."""

    def poll(self) -> Offer | Held | None:
        url = self._git("remote", "get-url", "origin")
        found = newest_release(self._git("ls-remote", "--tags", "origin", "refs/tags/v*"))
        if found is None:
            return None
        tag, _ = found
        # main beside the tag: a tag clone's own refspec names only its first tag, and spabuild takes upstream as
        # the merge base with origin/main; left at install time, the next release's frontend reads as a local edit.
        # FETCH_HEAD's first line is the first refspec, the tag.
        self._git("fetch", "--quiet", "--no-tags", "origin", f"refs/tags/{tag}",
                  "+refs/heads/main:refs/remotes/origin/main")
        tip, head = self._git("rev-parse", "FETCH_HEAD^{commit}"), self._git("rev-parse", "HEAD")
        SEEN.update(tip=tip, at=time.time(), name=tag)
        if tip == head or self._ancestor(tip, head):
            return None
        return self._judged(url, head, tip, self._git("log", "-1", "--format=%s", tip), tag)


SOURCES = {"dev": DevSource, "stable": ReleaseSource}


def forge_for(config):
    return GitHubChecks(config.forge_token)


def checkout_mode(root: Path) -> str:
    """What ``update = auto`` follows from ``root``: its own ``brnrd.update`` (stable|dev),
    else dev; off when it is no checkout. The Updater and the friction install kind both
    read it here, so the two never disagree about how this loom follows."""
    if not (root / ".git").exists():
        return "off"
    try:
        found = subprocess.run(["git", "-C", str(root), "config", "--get", "brnrd.update"],
                               capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        found = ""
    return found if found in ("stable", "dev") else "dev"


class Updater:
    """Polls its source off the loop; moves only when the loop says it is idle."""

    def __init__(self, home, log, root: Path):
        self.home, self.log, self.root = home, log, root
        self.checked: float | None = None
        self.worker: threading.Thread | None = None
        self.taker: threading.Thread | None = None
        self.retry_after: tuple[str, float] | None = None
        self.failing: tuple[Exception, object] | None = None
        self.offer: Offer | None = None
        self.held: Held | None = None
        self.moved: Offer | None = None
        self.reconciled = None
        self.pending = self.loading = False
        self.looked = 0.0
        self.source = None
        self.source_mode = None
        self.follow_checked: tuple[tuple, float] | None = None
        #: Monotonic time a green move first waited for an idle tick; cleared by the move.
        self.waiting: float | None = None
        self.said: set[str] = set()
        #: (stat of .git/config, the mode its brnrd.update gave) for ``update = auto``.
        self.checkout_mode: tuple[tuple | None, str] | None = None

    def _say_once(self, text: str) -> None:
        if text not in self.said:
            self.said.add(text)
            self.log(self.home, f"update: {text}")

    def _checkout_mode(self) -> str:
        """``auto``: the checkout's own ``brnrd.update`` (stable|dev), else dev; off when it is no checkout.

        The npm launcher installs a release tag's checkout before any home config exists, so the
        checkout carries its following setting itself; an explicit home ``update =`` still wins.
        """
        if not (self.root / ".git").exists():
            return "off"
        try:  # read again only when the checkout's config changed: step runs every tick
            seen = (self.root / ".git" / "config").stat()
            stamp = (seen.st_mtime_ns, seen.st_ino, seen.st_size)
        except OSError:
            stamp = None
        if self.checkout_mode is None or self.checkout_mode[0] != stamp:
            self.checkout_mode = (stamp, checkout_mode(self.root))
        return self.checkout_mode[1]

    def _source(self, config):
        mode = config.update
        if mode == "auto":
            mode = self._checkout_mode()
        if mode == "off":
            return None
        if mode not in SOURCES:
            self._say_once(f"update = {mode} has no source yet; staying at this version")
            return None
        if not (self.root / ".git").exists():
            self._say_once(f"update = {mode}, but {self.root} is not a git checkout; staying put")
            return None
        # A source lives across polls: an open offer must not repeatedly fetch
        # descriptions already read (including unavailable descriptions).
        if self.source is None or self.source_mode != (mode, config.forge_token):
            self.source = SOURCES[mode](self.root, forge_for(config))
            self.source_mode = (mode, config.forge_token)
        return self.source

    def step(self, config, idle, *, following=None) -> None:
        """Offer, start eligible takes at idle, and load only a checked tree."""
        from .ledger import shared_reader, kind_facts
        source = self._source(config)
        self.pending = self.loading = False
        if source is None:
            self.failing = self.offer = self.waiting = None
            return
        # refresh, not now: the loop steps this 2.5 times a second, and a step that finds the marker unmoved reads nothing
        facts = shared_reader(self.home).refresh(self.home)
        self.pending = open_offer(facts, self.home, self.root) is not None
        checked = latest(facts, self.home, self.root, "update.checked")
        self.reconciled = checked.id if checked else None
        # A start containing the checked tree consumed this take. A later own
        # commit, hand pull or rollback must not turn that old take pending again.
        started = next((f for f in reversed(kind_facts(facts, "loom.started"))
                        if f.data.get("install") == self.home.install_id()), None)
        consumed = checked and started and started.at >= checked.at and (
            started.at > checked.at or (
                started.data.get("commit") and source._ancestor(checked.data["new"], started.data["commit"])))
        if checked and checked.data["ok"] and not consumed:
            self.loading = True
            if source._git("rev-parse", "HEAD") != checked.data["new"]:
                raise Refused("checkout changed after update take; run update take again to check it")
            if why := source.refusal():
                raise Refused(why)
            if self.waiting is None:
                at = _moment(checked.at)
                age = max(0, (datetime.now(timezone.utc) - at).total_seconds()) if at else 0
                self.waiting = time.monotonic() - age
                self._say_once(f"{checked.data['new'][:8]} checked; waiting for an idle tick")
            forced = (not checked.data["offer"].startswith("follow:")
                      and time.monotonic() - self.waiting >= MAX_WAIT)
            if forced or time.monotonic() - self.looked >= LOOK_EVERY:
                self.looked = time.monotonic()
                if forced or idle(None):
                    self.moved = Offer(checked.data["old"], checked.data["new"])
                    gate = f"{MAX_WAIT:g}s wait ceiling reached" if forced else "any open call held it"
                    self.log(self.home, f"update: loading checked {checked.data['mode']} "
                             f"{checked.data['new'][:8]} ({gate})")
            return
        self.waiting = None
        if following is not None:
            # A follower takes only the holder's running version, never a forge
            # offer left by a previous term as leader. Pinned local bodies use
            # the same idle gate, without the leader's forced-reload ceiling.
            self.offer = self.held = self.failing = None
            target = self._following_target(following, facts)
            if target is None or (started and started.data.get("commit") == target[2]):
                return  # the normal follower tick does no idle scan, git or worker work
            if (config.update_take == "on" and time.monotonic() - self.looked >= LOOK_EVERY
                    and not (self.taker and self.taker.is_alive())):
                self.looked = time.monotonic()
                if idle(None):
                    if (self.follow_checked is None
                            or self.follow_checked[0] != target
                            or time.monotonic() - self.follow_checked[1] >= EVERY):
                        self.follow_checked = (target, time.monotonic())
                        self.taker = threading.Thread(target=self._follow, args=(source, target, following, idle),
                                                      name="loom-follow-take", daemon=True)
                        self.taker.start()
            return
        if self.offer is not None:
            found, self.offer = self.offer, None
            if not source._ancestor(found.new, source._git("rev-parse", "HEAD")):
                offer_update(self.home, self.root, facts, found)
        # The loop already holds the checkout lock. Start work off-thread so CI,
        # dependency installation and candidate imports never stall the tick.
        offered = open_offer(facts, self.home, self.root)
        failed = checked and not checked.data["ok"] and offered and checked.data["tip"] == offered.data["new"]
        retry_ready = (self.retry_after is None or offered is None
                       or self.retry_after[0] != offered.data["new"]
                       or time.monotonic() >= self.retry_after[1])
        if (config.update_take == "on" and offered and not failed and retry_ready
                and time.monotonic() - self.looked >= LOOK_EVERY
                and not (self.taker and self.taker.is_alive())):
            self.looked = time.monotonic()
            if idle(None):
                self.taker = threading.Thread(target=self._take, args=(source, offered.data["new"], idle),
                                              name="loom-auto-take", daemon=True)
                self.taker.start()
        self._attempt(source)
        if (held := self.held) is not None:
            self._say_once(f"{held.tip[:8]} is red on {held.check}; staying on {held.head[:8]}")
        if self.failing is not None:
            raise self.failing[0].with_traceback(self.failing[1])

    def _following_target(self, following, facts):
        from .ledger import kind_facts
        lease = following()
        if lease is None or lease[0] == self.home.install_id():
            return None
        receipt = next((f for f in reversed(kind_facts(facts, "loom.started", "loom.moved"))
                        if f.data.get("install") == lease[0]), None)
        if receipt is None:
            return None
        commit = receipt.data.get("commit" if receipt.kind == "loom.started" else "to")
        # A receipt is data, never a git revision expression or a fetch refspec.
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            return None
        return (*lease, commit)

    def _follow(self, source, target, following, idle):
        from .config import load_config
        from .ledger import read_facts
        try:
            with checkout_lock(self.root):
                def authorized():
                    config = load_config(self.home.root)
                    mode = checkout_mode(self.root) if config.update == "auto" else config.update
                    return (mode == ("stable" if isinstance(source, ReleaseSource) else "dev")
                            and config.update_take == "on"
                            and self._following_target(following, read_facts(self.home)) == target
                            and idle(None))

                if not authorized():
                    return
                holder, gen, tip = target
                before = source._git("rev-parse", "HEAD")
                if before == tip:
                    return
                # Fetch the upstream branch, never an arbitrary holder SHA. A
                # holder's private commit is followed only after it lands there.
                source._git("fetch", "--quiet", "--no-tags", "origin",
                            "+refs/heads/main:refs/remotes/origin/main")
                if not source._ancestor(tip, "refs/remotes/origin/main"):
                    raise Refused(f"holder {holder} runs {tip[:8]} outside upstream main; staying put")
                if isinstance(source, ReleaseSource):
                    released = newest_release(source._git("ls-remote", "--tags", "origin", "refs/tags/v*"))
                    if released is None:
                        raise Refused("stable follower has no release to follow; staying put")
                    tag, _ = released
                    source._git("fetch", "--quiet", "--no-tags", "origin", f"refs/tags/{tag}")
                    if not source._ancestor(tip, "FETCH_HEAD^{commit}"):
                        raise Refused(f"holder {holder} runs outside stable release {tag}; staying put")
                if source._ancestor(tip, before):
                    raise Refused("checkout is ahead of holder; staying put")
                if (source._git("status", "--porcelain")
                        or not source._ancestor(before, tip)):
                    raise Refused("following requires a clean checkout with no own commits; staying put")
                if not authorized():
                    return
                # Record the holder's decision, without offering it to a resident
                # who does not run here. _decide retains the normal checked-take
                # receipt, dependency validation and rollback.
                from .home import mint
                offered = record(self.home, self.root, "update.offered", offer=f"follow:{mint(12)}",
                                 subject=f"follow:{holder}:{gen}", old=before, new=tip,
                                 own=0, dirty=False, pulls=[], omitted=0, ref=f"holder {holder}")
                _decide(self.home, self.root, source, read_facts(self.home), "take", automatic=True,
                        offered=offered, authorize=authorized)
        except Exception as exc:
            self._say_once(f"following refused: {exc}")

    def _take(self, source, tip, idle):
        from .ledger import read_facts
        from .loom import notice
        try:
            with checkout_lock(self.root):
                facts = read_facts(self.home)
                offered = open_offer(facts, self.home, self.root)
                if not offered or offered.data["new"] != tip:
                    return
                from .config import load_config
                config = load_config(self.home.root)
                if config.update == "off" or config.update_take != "on":
                    return
                if (source._git("status", "--porcelain")
                        or int(source._git("rev-list", "--count", f"{tip}..HEAD"))):
                    return
                url = source._git("remote", "get-url", "origin")
                # No gate-name filtering: every check on this exact offered SHA
                # must have passed, including a deploy the ordinary poll omits.
                self.retry_after = (tip, time.monotonic() + RETRY_EVERY)
                if source.forge.judge(url, tip, None)[0] != "green":
                    return
                self.retry_after = None
                before = source._git("rev-parse", "HEAD")
                if source._ancestor(tip, before):
                    return
                # CI may take seconds to read; a body can open a call meanwhile.
                if not idle(None):
                    return
                _decide(self.home, self.root, source, facts, "take", automatic=True)
                pulls = ", ".join(merges(self.root, before, tip)) or "no merged pull requests"
                notice(self.home, read_facts(self.home), "update-taken", offered.id,
                       f"Automatically took loom update {before} → {tip}; carried {pulls}. "
                       "The checked tree loads at the next idle tick.", "No action needed.", passive=True)
        except Exception as exc:
            self.log(self.home, f"update: automatic take failed: {exc}")

    def _attempt(self, source) -> None:
        if self.worker and self.worker.is_alive():
            return
        now = time.monotonic()
        if self.checked is not None and now - self.checked < EVERY:
            return
        self.checked = now
        self.worker = threading.Thread(target=self._poll, args=(source,), name="loom-update",
                                       daemon=True)
        self.worker.start()

    def _poll(self, source) -> None:
        try:
            found = source.poll()
            self.offer = found if isinstance(found, Offer) else None
            self.held = found if isinstance(found, Held) else None
            self.failing = None
        except Exception as exc:
            self.offer = self.held = None
            self.failing = (exc, exc.__traceback__)


def merges(root: Path, old: str, new: str) -> list[str]:
    """``#N`` of each pull request landed between two commits, oldest first,
    merged or squashed. Main's own line only: a branch's commits are not landings."""
    proc = git(root, "log", "--first-parent", "--reverse", "--format=%s", f"{old}..{new}", check=False)
    return [f"#{n}" for line in proc.stdout.splitlines() if (n := pull_of(line)) is not None]


def moved_text(fact) -> str:
    data = fact.data or {}
    loaded = ", ".join(data.get("merges") or ()) or "no merged pull requests"
    method = (f", {data['mode']} over {data.get('own', 0)} own commits" if data.get("mode") else "")
    return f"loom moved {str(data.get('from'))[:8]} → {str(data.get('to'))[:8]}, loaded {loaded}{method}"


def moved_line(facts, strand: str, gen: int, install: str) -> str:
    """``moved:`` for a body seated through a move; a body woken after it reads it in its wake."""
    from .bodies import fact_for
    from .health import _seconds
    from .ledger import kind_facts
    began = fact_for(facts, "body.started", strand, gen)
    if began is None:
        return ""
    moves = [moved_text(f) for f in kind_facts(facts, "loom.moved")
             if f.data.get("install") == install and _seconds(f.at) >= _seconds(began.at)]
    return "moved: " + "; ".join(moves) if moves else ""


def wake_line(facts, install: str, root: Path) -> str:
    """``loom:`` for a wake: the commit this loom runs against main as last fetched,
    the pull requests main holds that it has not loaded, and what its last move loaded."""
    from .entry import VERB
    from .ledger import kind_facts
    running = next((str(f.data["commit"]) for f in reversed(kind_facts(facts, "loom.started"))
                    if f.data.get("install") == install and f.data.get("commit")), "")
    if not running:
        return ""
    tip, name = str(SEEN.get("tip") or ""), SEEN.get("name") or "main"
    if not tip:
        main = "main not fetched by this loom (update off, or not polled yet)"
    elif tip == running or git(root, "merge-base", "--is-ancestor", tip, running, check=False).returncode == 0:
        main = f"{name} {tip[:8]}, nothing behind"
    else:
        count = git(root, "rev-list", "--count", f"{running}..{tip}", check=False).stdout.strip() or "?"
        pending = merges(root, running, tip)
        main = (f"{name} {tip[:8]} is {count} commit{'s' * (count != '1')} ahead"
                + (f", not loaded: {', '.join(pending)}" if pending else ""))
    last = next((f for f in reversed(kind_facts(facts, "loom.moved")) if f.data.get("install") == install), None)
    status = offer_status(facts, install, root)
    if status:
        main += f"; {status['line']}"
    return (f"loom: runs {running[:8]}; {main}" + (f"; last {moved_text(last)}" if last else "")
            + f"; where its code lives and how a change reaches it: `{VERB} lib list`\n")


@lru_cache(maxsize=8)
def lock_path(root: Path) -> Path:
    common = git(root, "rev-parse", "--git-common-dir").stdout.strip()
    return (root / common).resolve() / "brnrd-update.lock"


@contextmanager
def checkout_lock(root: Path, *, blocking=True):
    """Serialize take and the loop's source observer, including across homes."""
    with lock_path(root).open("a") as held:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)


def latest(facts, home, root, kind):
    from .ledger import kind_facts
    return next((f for f in reversed(kind_facts(facts, kind)) if f.kind == kind
                 and f.data.get("install") == home.install_id()
                 and f.data.get("root") == str(root.resolve())), None)


def open_offer(facts, home, root):
    offered = latest(facts, home, root, "update.offered")
    closed = latest(facts, home, root, "update.decided")
    return offered if offered and (not closed or closed.data["offer"] != offered.data["offer"]) else None


def offer_status(facts, install: str, root: Path | None = None, now=None) -> dict | None:
    """Age of this install's open offer, preserved when its target advances."""
    from .ledger import kind_facts
    # Resolved once: every boundary render asks, and the ledger holds every
    # offer this install ever made (288 live on 2026-12-21), one realpath each.
    resolved = None if root is None else str(root.resolve())
    offers = [f for f in kind_facts(facts, "update.offered")
              if f.data.get("install") == install
              and (resolved is None or f.data.get("root") == resolved)]
    if not offers:
        return None
    offered = offers[-1]
    data = offered.data
    closed = next((f for f in reversed(kind_facts(facts, "update.decided"))
                   if f.data.get("install") == install and f.data.get("root") == data["root"]), None)
    if closed and closed.data["offer"] == data["offer"]:
        return None
    opened = next(f.at for f in offers if f.data["offer"] == data["offer"])
    at = _moment(opened)
    if at is None:
        return None
    age = max(0, ((now or datetime.now(timezone.utc)) - at).total_seconds())
    span = f"{int(age // 3600)}h" if age >= 3600 else f"{int(age // 60)}m"
    return {"opened": opened, "age": age, "new": data["new"],
            "line": f"offer open {span} · {data['new'][:8]} · {data['own']} own commits"
                    + (" · dirty" if data["dirty"] else "")}


def offer_line(facts, install: str, root: Path, now=None) -> str:
    status = offer_status(facts, install, root, now)
    return f"update: {status['line']}" if status and status["age"] >= 6 * 3600 else ""


def record(home, root, kind, **data):
    from .ledger import Fact, append
    return append(home, Fact(kind=kind, by=f"loom:{home.install_id()}",
                            data={"install": home.install_id(), "root": str(root.resolve()), **data}))


def offer_update(home, root, facts, found):
    from .home import mint
    from .loom import notice, notice_id
    previous = latest(facts, home, root, "update.offered")
    current = open_offer(facts, home, root)
    if previous and previous.data["new"] == found.new and not current:
        return  # A hold or take suppresses repeat notices for this tip.
    subject = current.data["subject"] if current else f"{home.install_id()}:{mint(12)}"
    letter = notice_id("update", subject)
    source = DevSource(root, None)
    own = int(source._git("rev-list", "--count", f"{found.new}..HEAD"))
    dirty = bool(source._git("status", "--porcelain"))
    pulls, details, omitted = offer_details(found.pulls)
    # The notice id is stable while its target advances. Record first, so take
    # reads the offered target even if the loop exits before sending the notice.
    offered = previous
    if not previous or previous.data["new"] != found.new:
        offered = record(home, root, "update.offered", offer=letter, subject=subject, old=found.old,
                         new=found.new, own=own, dirty=dirty, pulls=pulls, omitted=omitted, ref=found.name)
    if not any(f.id == letter for f in facts):
        what = (("Main has a green update" if found.name == "main" else f"Release {found.name} is out and green")
                + f", {found.new[:8]}, for {root}. "
                f"Your checkout carries {own} own commits; "
                f"checkout files {'have uncommitted changes' if dirty else 'are committed'}.\n\n"
                + (details or "No merged pull requests since the merge base.") +
                "\n\nRead what changed; look over your own additions, lessons and habits. "
                "Take it when you judge it right, or hold and say why. "
                "Tell your person only what concerns them, as they have said they prefer. "
                "A newer green tip updates this offer without a second letter; brnrd runtime update shows its current contents.")
        # notice derives its id; reuse exactly the subject minted above.
        notice(home, facts, "update", subject, what,
               "brnrd runtime update take; or brnrd runtime update hold --why 'your reason'")
    return offered


def pull_summary(url, number, data):
    """Keep identity and a stated excerpt, never a whole PR body."""
    body = str(data.get("body") or "").strip().split("\n\n", 1)[0]
    if len(body) > BODY_CHARS:
        body = body[:BODY_CHARS] + f"… [excerpt: first {BODY_CHARS} characters]"
    elif body != str(data.get("body") or "").strip():
        body += " [excerpt: first paragraph]"
    repo = slug(url)
    return {"number": number, "title": str(data.get("title") or ""),
            "url": f"https://github.com/{repo}/pull/{number}" if repo else f"{url}#pull/{number}",
            "body": body}


def offer_details(pulls):
    """One bounded detail shared by the fact and notice; show lists all landings."""
    kept, chunks, used = [], [], 0
    for pull in pulls:
        chunk = f"#{pull['number']} · {pull['title']}\n{pull['body']}\n{pull['url']}"
        size = max(len(chunk.encode("utf-8")), len(json.dumps(pull).encode("utf-8"))) + 2
        if used + size > DETAIL_BYTES:
            break
        kept.append(pull)
        chunks.append(chunk)
        used += size
    omitted = len(pulls) - len(kept)
    if omitted:
        chunks.append(f"and {omitted} more: brnrd runtime update")
    return kept, "\n\n".join(chunks), omitted


def check_tree(root: Path, home) -> None:
    """Fresh interpreter, candidate imports and the real home's config; no service starts.
    ``home`` None (``brnrd update`` on a machine with no home yet) checks the imports alone."""
    code = """
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'src'))
import brr
assert Path(brr.__file__).resolve().is_relative_to(root / 'src'), brr.__file__
from brr.loom.runtime import loom, __main__
from brr.loom.runtime.config import load_config
if len(sys.argv) > 2:
    load_config(Path(sys.argv[2]))
"""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    try:
        # Ignore existing bytecode as well as avoiding writes into the checkout:
        # git can give two different sources the same timestamp and byte length.
        with tempfile.TemporaryDirectory(prefix="brnrd-update-check-") as cache:
            result = subprocess.run([sys.executable, "-B", "-X", f"pycache_prefix={cache}",
                                     "-c", code, str(root.resolve()), *([str(home.root)] if home else [])],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise Refused("merged tree check timed out after 60s") from exc
    if result.returncode:
        raise Refused("merged tree check failed: " + (result.stderr or result.stdout).strip())


def no_offer(home) -> str:
    """Why there is nothing to take. A refused cloud key stops every offer, and is said as that:
    a home on yellowcat sat 720 commits behind main reading only "no open update offer" (2026-12-07)."""
    from .config import ConfigError, load_config
    from .gates import REFUSED, key_refused
    try:
        refused = key_refused(home.root, load_config(home.root))
    except ConfigError:
        refused = False
    return f"no open update offer: {REFUSED}" if refused else "no open update offer"


def decide(home, root, action, why=""):
    from .config import load_config
    from .ledger import read_facts
    with checkout_lock(root):
        updater = Updater(home, lambda *args: None, root)
        source = updater._source(load_config(home.root))
        if source is None:
            raise Refused("updates are off or this install has no update source")
        return _decide(home, root, source, read_facts(home), action, why)


def _decide(home, root, source, facts, action, why="", *, automatic=False,
            offered=None, authorize=None):
    """The checked take, called only while holding the checkout lock."""
    from .ledger import Fact, append
    offered = offered or open_offer(facts, home, root)
    if offered is None and action == "take":
        decided = latest(facts, home, root, "update.decided")
        if decided and decided.data["action"] in ("hold", "take"):
            offered = latest(facts, home, root, "update.offered")
    if offered is None:
        raise Refused(no_offer(home))
    data = offered.data
    if action == "hold":
        if not why.strip():
            raise Refused("holding an update requires --why")
        record(home, root, "update.decided", offer=data["offer"], tip=data["new"],
               action="hold", why=why)
    else:
        print(f"Taking offered {data.get('ref', 'main')} {data['new']} into {source._git('rev-parse', '--abbrev-ref', 'HEAD')}")
        before = source._git("rev-parse", "HEAD")
        mode, own, ok = "merge", 0, False
        # Bind every module the post-apply path touches to the code this
        # process already speaks before the checkout moves: a lazy import
        # after apply() would load the new tree's ledger_spool beside the old
        # ledger.py in memory, and a take at 07:47Z deadlocked on exactly that
        # (old ledger → new submit waiting for a writer lane the running
        # old-protocol Writer never had). The record path (append → offline
        # commit → mark_changed) lazily reaches renewals and wake as well.
        from . import ledger_spool, renewals, wake  # noqa: F401
        from .launcher import dependencies, reinstall
        try:
            if authorize is not None and not authorize():
                raise Refused("holder or idle state changed before take")
            before, mode, own = source.apply(Offer(data["old"], data["new"]), fast_forward=automatic)
            changed = dependencies(root, before, source._git("rev-parse", "HEAD"))
            try:
                if changed:
                    reinstall(root, sys.executable)
                check_tree(root, home)
                if authorize is not None and not authorize():
                    raise Refused("holder or idle state changed during take")
            except BaseException as failure:
                source._git("reset", "--hard", before)
                if changed:
                    try:
                        reinstall(root, sys.executable)
                    except Exception as restore:
                        raise Refused(f"take failed ({failure}); checkout restored to {before}, "
                                      f"but dependency restoration failed ({restore}); "
                                      "the launcher will retry it before starting") from failure
                raise
            ok = True
        finally:
            record(home, root, "update.checked", offer=data["offer"], old=before,
                   new=source._git("rev-parse", "HEAD"), tip=data["new"],
                   base=source._git("merge-base", data["old"], data["new"]),
                   mode=mode, own=own, ok=ok)
        why = f"checked {mode} over {own} own commits; reload at the next idle tick"
        record(home, root, "update.decided", offer=data["offer"], tip=data["new"],
               action="take", why=why)
    append(home, Fact(kind="note", by=f"loom:{home.install_id()}",
                      data={"re": data["offer"], "why": why}))
    return why


def main(argv=None):
    from .home import home_for
    from .config import ConfigError
    from .receipts import source_root
    from .refusals import Parser, refuse
    parser = Parser(verb="update", prog="brnrd runtime update")
    parser.add_argument("action", nargs="?", default="show", choices=("show", "take", "hold"))
    parser.add_argument("--why", default="")
    parser.add_argument("--home")
    parser.add_argument("--room")
    args = parser.parse_args(argv)
    try:
        home, root = home_for(args.home, args.room), source_root()
        if args.action == "show":
            from .ledger import read_facts
            facts = read_facts(home)
            offered = open_offer(facts, home, root)
            held = None
            if offered is None:
                decided = latest(facts, home, root, "update.decided")
                if decided and decided.data["action"] == "hold":
                    held = decided
                    offered = latest(facts, home, root, "update.offered")
            if offered is None:
                raise Refused(no_offer(home))
            data = dict(offered.data)
            if held is not None:
                data["held"] = {"why": held.data["why"]}
            # The durable offer and wake stay bounded; inspection can list every
            # landing directly from the offered range without a forge request.
            source = DevSource(root, None)
            base = source._git("merge-base", data["old"], data["new"])
            url = source._git("remote", "get-url", "origin")
            subjects = source._git("log", "--first-parent", "--reverse", "--format=%s", f"{base}..{data['new']}")
            data["landings"] = [pull_summary(url, n, {"title": line})
                                for line in subjects.splitlines() if (n := pull_of(line)) is not None]
            print(json.dumps(data, indent=2))
        else:
            print(decide(home, root, args.action, args.why))
        return 0
    except (Refused, subprocess.SubprocessError, OSError, ConfigError) as exc:
        return refuse("update", exc)
