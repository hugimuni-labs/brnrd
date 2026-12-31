"""Each install's ledger folder travels on ``refs/ledger/<install>`` of the lease remote.

``pack`` commits this install's ``ledger/facts/<install>/`` as a flat tree:
every strand file as it is, and ``loom.jsonl`` cut at line ends into sealed
segments of about ``SEGMENT`` bytes, ``loom.<n>.jsonl``, so a push carries
the one open segment and a tree, never the whole 19 MB file. Each commit's
parent is the previous one, so a ref only fast-forwards and "has the reader
caught up to sha X" is ``merge-base --is-ancestor``.

Blob names are computed here, and git is called once for all the bytes it does
not hold yet: a loom that just started knows no file's blob, and one
``hash-object`` per file cost a minute of a core (2026-12-26, 3,652 files).

``sync`` fetches the peers' refs that moved and writes their trees into
``ledger/facts/<peer>/``, appending in place when a file only grew, so the
ledger reader takes the new lines without re-reading everything. Only
complete lines travel. The design: brnrd-self threads/machines/design.md,
section 3.2.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from .gitlease import ALIVE, LEDGERS, GitLeaseAuthority
from .home import Home, check_install
from .installs import TRAILER, here
from .ledger import bump_generation, facts_lock, mark_changed
from .renewals import NAME as RENEWAL_STATE

SEGMENT = 1 << 20
HEARTBEAT = 60.0
ALIVE_INTERVAL = 120.0


def _complete(raw: bytes) -> bytes:
    return raw[:raw.rfind(b"\n") + 1]


def segments(raw: bytes, size: int = SEGMENT) -> list[bytes]:
    """Cut at the first line end at or past each ``size`` bytes; the last
    piece is the open one. The cut depends only on the bytes, so a file that
    grew keeps every sealed segment it had."""
    out, start = [], 0
    while start < len(raw):
        end = raw.find(b"\n", start + size - 1)
        end = len(raw) if end < 0 else end + 1
        out.append(raw[start:end])
        start = end
    return out


def _blob_sha(raw: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw, usedforsecurity=False).hexdigest()


class Shuttle:
    def __init__(self, home: Home, gate: GitLeaseAuthority, *,
                 size: int = SEGMENT, heartbeat: float = HEARTBEAT):
        self.home = home
        self.gate = gate
        self.size = size
        self.heartbeat = heartbeat
        self.mine = home.install_id()
        self.ref = LEDGERS + self.mine
        self.state_path = home.root / "ledger" / "shuttle.json"
        self._forget()
        self._beat: float | None = None
        self._checked_restart = False
        self._seeded = False
        self._alive_beat: float | None = None

    # -- local plumbing -------------------------------------------------

    def _git(self, *args: str, stdin: bytes | None = None) -> str:
        proc = subprocess.run(["git", "-C", str(self.gate.repo), *args], input=stdin,
                              capture_output=True, check=True)
        return proc.stdout.decode().strip()

    def _forget(self) -> None:
        self.blobs: dict[str, tuple[tuple, str]] = {}  # name -> (stamp, blob)
        self.sealed: list[str] = []  # blob shas of sealed loom segments, in order
        self.sealed_bytes = 0
        self.loom_inode = None
        self.stored: set[str] | None = None  # the last tree's blobs; None until read
        self.pending: dict[str, bytes] = {}  # blob -> bytes git does not hold yet

    def _blob(self, raw: bytes) -> str:
        sha = _blob_sha(raw)
        if sha not in self.stored:
            self.pending[sha] = raw
        return sha

    def _store(self) -> None:
        """Write the pending blobs in one call. The bytes go through stdin, not
        as paths, so a file that grows meanwhile cannot change its blob."""
        if len(self.pending) == 1:
            self._git("hash-object", "-w", "--stdin", stdin=next(iter(self.pending.values())))
        elif self.pending:
            stream = b"".join(part for raw in self.pending.values()
                              for part in (b"blob\ndata %d\n" % len(raw), raw, b"\n"))
            self._git("fast-import", "--quiet", stdin=stream)
        self.pending = {}

    def _check_history(self, previous: str, tree: str) -> None:
        """Check the first snapshot even when only the working files rolled back."""
        changes = self._git("diff", "--name-status", "--no-renames", "--diff-filter=DMT", "-z",
                            previous, tree, "--", "*.jsonl").split("\0")[:-1]
        checked_segments = False
        for status, name in zip(changes[::2], changes[1::2], strict=True):
            if status == "M" and self._snapshot_bytes(tree, name).startswith(self._snapshot_bytes(previous, name)):
                continue
            if name.startswith("loom.") and name[5:-6].isdigit():
                # Compacting legacy heartbeats can move every segment boundary.
                if not checked_segments:
                    current = self._durable_lines(tree)
                    if any(line != next(current, None) for line in self._durable_lines(previous)):
                        raise RuntimeError(f"cannot recover {self.ref}: missing published facts in loom")
                    checked_segments = True
                continue
            raise RuntimeError(f"cannot recover {self.ref}: {name} is missing published facts")

    def _durable_lines(self, tree: str):
        from brr.daemon2.facts import Fact
        from .renewals import replaceable

        names = self._git("ls-tree", "--name-only", tree).splitlines()
        segments = [n for n in names if n.startswith("loom.") and n.endswith(".jsonl")
                    and n[5:-6].isdigit()]
        for name in sorted(segments, key=lambda n: int(n[5:-6])):
            for line in self._snapshot_bytes(tree, name).splitlines(keepends=True):
                if b'"router.renewed"' in line and replaceable(Fact.from_row(json.loads(line))):
                    continue
                yield line

    def _snapshot_bytes(self, tree, name):
        return subprocess.check_output(
            ["git", "-C", str(self.gate.repo), "show", f"{tree}:{name}"], stderr=subprocess.PIPE)

    def _tree(self, parent: str) -> str:
        """The folder's tree, every blob stored; "" when the folder is empty."""
        try:
            if self.stored is None:
                listing = self._git("ls-tree", parent) if parent else ""
                self.stored = {line.split()[2] for line in listing.splitlines()}
            entries = self._entries()
            self._store()
            if not entries:
                return ""
            listing = "".join(f"100644 blob {sha}\t{name}\n" for name, sha in entries)
            tree = self._git("mktree", stdin=listing.encode())
        except BaseException:
            self._forget()  # a cached blob may not have been written
            raise
        self.stored = {sha for _, sha in entries}
        return tree

    def _local_sha(self, ref: str) -> str:
        try:
            return self._git("rev-parse", "--verify", "-q", ref + "^{commit}")
        except subprocess.CalledProcessError:
            return ""

    def _recovery_parent(self, parent: str, tree: str) -> str:
        """Keep the last published commit if the local ref rolled back."""
        seen = self.gate.seen.get(self.ref)
        if seen is None or seen.sha == parent:
            return ""
        remote = seen.sha
        if not self._local_sha(remote):
            self.gate.git(["fetch", "--no-tags", "--quiet", self.gate.remote, self.ref])
            if not self._local_sha(remote):
                raise RuntimeError(f"cannot recover {self.ref}: published commit is unavailable; will retry")
        if parent and self._is_ancestor(remote, parent):
            return ""
        # A power loss can lose a local ref update even after the
        # remote accepted its push. Keep both histories, but only if this
        # install owns the published tip and its facts survive in the new tree.
        if TRAILER + here(self.home) not in self._git("show", "-s", "--format=%B", remote).splitlines():
            raise RuntimeError(f"cannot recover {self.ref}: published commit has no matching Loom-Host")
        changes = self._git("diff", "--name-status", "--no-renames", "--diff-filter=DMT", "-z",
                            remote, tree, "--", "*.jsonl").split("\0")[:-1]
        for status, name in zip(changes[::2], changes[1::2], strict=True):
            if status != "M" or not self._blob_bytes(tree, name).startswith(self._blob_bytes(remote, name)):
                raise RuntimeError(f"cannot recover {self.ref}: {name} is missing published facts")
        return remote

    def _blob_bytes(self, tree: str, name: str) -> bytes:
        return subprocess.run(["git", "-C", str(self.gate.repo), "cat-file", "blob", f"{tree}:{name}"],
                              capture_output=True, check=True).stdout

    def _is_ancestor(self, older: str, newer: str) -> bool:
        return subprocess.run(["git", "-C", str(self.gate.repo), "merge-base",
                               "--is-ancestor", older, newer],
                              capture_output=True).returncode == 0

    def _state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self, state: dict) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True))
        os.replace(tmp, self.state_path)

    # -- this install's folder ------------------------------------------

    def _entries(self) -> list[tuple[str, str]]:
        entries = []
        for path in sorted([*self.home.facts_dir().glob("*.jsonl"),
                            *self.home.facts_dir().glob(RENEWAL_STATE)]):
            stat = path.stat()
            stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            if path.name == "loom.jsonl":
                entries.extend(self._loom(path, stat))
                continue
            cached = self.blobs.get(path.name)
            if cached is None or cached[0] != stamp:
                cached = (stamp, self._blob(_complete(path.read_bytes())))
                self.blobs[path.name] = cached
            entries.append((path.name, cached[1]))
        return entries

    def _loom(self, path: Path, stat) -> list[tuple[str, str]]:
        with path.open("rb") as handle:
            stat = os.fstat(handle.fileno())
            if self.loom_inode != stat.st_ino or stat.st_size < self.sealed_bytes:
                self.sealed, self.sealed_bytes = [], 0
            self.loom_inode = stat.st_ino
            handle.seek(self.sealed_bytes)
            tail = _complete(handle.read())
        pieces = segments(tail, self.size)
        # Every piece but the last is sealed: its cut no longer moves.
        for piece in pieces[:-1]:
            self.sealed.append(self._blob(piece))
            self.sealed_bytes += len(piece)
        shas = list(self.sealed)
        if pieces:
            shas.append(self._blob(pieces[-1]))
        return [(f"loom.{n:04d}.jsonl", sha) for n, sha in enumerate(shas)]

    def pack(self) -> str:
        """Commit the folder onto ``refs/ledger/<me>`` when its tree changed;
        the ref's sha either way ("" when the folder is empty)."""
        parent = self._local_sha(self.ref)
        if not parent and not self._seeded:
            # A fresh gate repo: start from the remote's copy of our ref, or
            # our first commit would not fast-forward it and the atomic lease
            # push it rides would be refused with it.
            self._seeded = True
            self.gate.git(["fetch", "--no-tags", "--quiet", self.gate.remote,
                           f"+{self.ref}:{self.ref}"])
            parent = self._local_sha(self.ref)
        try:
            tree = self._tree(parent)
        except subprocess.CalledProcessError:
            # The repo lost a blob its last tree names: store every file again.
            tree = self._tree("")
        if not self._checked_restart:
            if not tree and (parent or self.gate.seen.get(self.ref)):
                raise RuntimeError(f"cannot recover {self.ref}: empty folder, missing published facts")
            if parent:
                self._check_history(parent, tree)
            self._checked_restart = True
        if not tree:
            return parent
        recovery = self._recovery_parent(parent, tree)
        if not recovery and parent and self._git("rev-parse", parent + "^{tree}") == tree:
            return parent
        subject = f"ledger {self.mine}" + (" (recover published history)" if recovery else "")
        args = ["-c", "user.name=brnrd", "-c", "user.email=loom@brnrd.dev",
                "commit-tree", tree, "-m", f"{subject}\n\n{TRAILER}{here(self.home)}"]
        if recovery:
            args += ["-p", recovery]
        if parent:
            args += ["-p", parent]
        sha = self._git(*args)
        self._git("update-ref", self.ref, sha, parent)
        return sha

    def riders(self) -> dict[str, str]:
        """For the gate: this install's ledger rides every lease push."""
        sha = self.pack()
        return {self.ref: sha} if sha else {}

    # -- the peers' folders ---------------------------------------------

    def sync(self, *, holding: bool) -> list[str]:
        """Poll, heartbeat our ref when not holding (the holder's rides its
        renewals), fetch the peers' refs that moved, and write their folders.
        Returns the peers whose folder changed. Network failures leave
        everything as it was."""
        from .gitlease import Unreachable

        now = self.gate.clock()
        if self._beat is not None and now - self._beat < self.heartbeat:
            return []
        self._beat = now
        if not holding:
            if self._alive_beat is None or now - self._alive_beat >= ALIVE_INTERVAL:
                self._alive_beat = now
                try:
                    alive = self.gate._commit({"at": time.time()})
                    self.gate.git(["push", "--force", "--porcelain", self.gate.remote,
                                   f"{alive}:{ALIVE}{self.mine}"])
                except (OSError, subprocess.SubprocessError):
                    pass  # Presence failure never blocks the ledger or lease poll.
            sha = self.pack()
            seen = self.gate.seen.get(self.ref)
            if sha and (seen is None or seen.sha != sha):
                self.gate.git(["push", "--porcelain", self.gate.remote, f"{sha}:{self.ref}"])
        try:
            refs = self.gate.poll()
        except Unreachable:
            return []
        state = self._state()
        done = state.setdefault("materialized", {})
        wanted = {}
        for ref, sha in refs.items():
            if not ref.startswith(LEDGERS) or ref == self.ref:
                continue
            peer = ref[len(LEDGERS):]
            try:
                check_install(peer)
            except ValueError:
                continue
            if done.get(peer) != sha:
                wanted[peer] = sha
        if not wanted:
            return []
        fetch = self.gate.git(["fetch", "--no-tags", "--quiet", self.gate.remote,
                               *(f"+{LEDGERS}{peer}:{LEDGERS}{peer}" for peer in wanted)])
        if fetch.returncode != 0:
            return []
        changed = []
        for peer, sha in wanted.items():
            if self._local_sha(LEDGERS + peer) != sha:
                continue
            self._write(peer, sha)
            done[peer] = sha
            changed.append(peer)
        self._save(state)
        return changed

    def _write(self, peer: str, sha: str) -> None:
        folder = self.home.root / "ledger" / "facts" / peer
        folder.mkdir(parents=True, exist_ok=True)
        names = set()
        for line in self._git("ls-tree", sha).splitlines():
            meta, _, name = line.partition("\t")
            blob = meta.split()[2]
            if "/" in name or not (name.endswith(".jsonl") or name == RENEWAL_STATE):
                continue
            names.add(name)
            raw = subprocess.run(["git", "-C", str(self.gate.repo), "cat-file", "blob", blob],
                                 capture_output=True, check=True).stdout
            path = folder / name
            try:
                have = path.read_bytes()
            except FileNotFoundError:
                have = None
            if have == raw:
                continue
            if have is not None and raw.startswith(have):
                with path.open("ab") as handle:
                    handle.write(raw[len(have):])
            else:
                tmp = folder / f".{name}.tmp"
                tmp.write_bytes(raw)
                # A replacement is never a prefix growth: bump the folder's
                # generation under its exclusive lock so every checkpoint
                # frontier taken before it mismatches by construction.
                with facts_lock(folder, shared=False):
                    bump_generation(folder, path)
                    os.replace(tmp, path)
            mark_changed(folder.parent, path)
        # Compaction can remove sealed segments. Keeping a prior tree's files
        # would resurrect its archived renewals at every peer cold start.
        for path in folder.glob("*.jsonl"):
            if path.name not in names:
                path.unlink()
                mark_changed(folder.parent, path)

    def caught_up(self, holder: str, sha: str) -> bool:
        """The previous holder's ledger at ``sha`` is in our folder for it."""
        if not sha or holder == self.mine:
            return True
        done = self._state().get("materialized", {}).get(holder)
        if not done:
            return False
        return self._is_ancestor(sha, done)
