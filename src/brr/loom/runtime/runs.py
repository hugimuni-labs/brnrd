"""The run rail: ``brnrd runtime run -- <command>`` starts a command detached and
returns; ending the turn is the wait.

A run is a loom-owned process recorded in the ledger (``run``) and on disk under
``loom/jobs/<run-id>/`` with its metadata (``run.json``), combined log
(``output.log``) and exit marker (``exit``), the same machinery ``job`` uses.
The record is written before the child is released: a body that dies, a hook
that is killed or a stop that outlives its deadline leaves a pending run the
loom still observes.

- The post hook reports every run of the thread that ended since the last call
  (id, exit code, time, last 5 lines, log path), batched in one block.
- The stop hook holds while runs are in flight and returns on the first of a
  run ending, a letter, or its deadline. With nothing in flight it rests as
  before. Past the deadline the body ends and the loom starts a fresh body
  when a run ends: ``observe`` writes one notice to the thread (a letter), so
  the completion survives a dead hook, a deadline or a retry cap.
- A completion goes to the body once: a per-run ``claim`` file is taken by
  whichever side reports it (a live hook or the loom's notice), and
  ``delivered`` is written only once delivery is confirmed. A dropped post or
  stop response never writes ``delivered``, so the result is reported again.

Old verbs (``job``, ``sense``, ``expect``, ``attend``) stay for one release;
this module does not remove them.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon2.facts import Fact
from . import gate
from .home import Home, atomic_write, mint
from .ledger import LedgerConflict, append, kind_facts
from .refusals import Parser, refuse

# The pipe keeps the command behind its ledger write. EOF without a line means
# the launcher failed before committing the run. The wrapper catches TERM so
# the leader stays alive (and identifiable) while a TERM-ignoring child is
# killed by --stop; a caught signal is default in the child, so a normal one
# still ends on TERM.
_RUN = r"""
trap ':' TERM
read -r start || exit 125
exit_path=$1
shift
("$@") </dev/null
printf '%s\n' "$?" > "$exit_path.pending" && mv -- "$exit_path.pending" "$exit_path"
"""

# A heavy command waits for a slot in the detached child: the launcher returns
# at once and must not hold one (gate.py).
_GATED = r"""
trap ':' TERM
read -r start || exit 125
exit_path=$1
take=$2
shift 2
__brnrd_gate=$(eval "$take")
("$@") </dev/null
printf '%s\n' "$?" > "$exit_path.pending" && mv -- "$exit_path.pending" "$exit_path"
"""

#: The last lines of log a result carries.
TAIL_LINES = 5
#: How much of the log is read to find them.
TAIL_BYTES = 65536
#: One tail line is cut to this many characters.
LINE_CAP = 240
#: Run ids are claimed by the ``run`` verb and nothing else in ``loom/jobs``.
_RUN_ID = re.compile(r"^r-[A-Za-z0-9]{6,32}$")
#: How long ``run --stop`` waits after SIGTERM before SIGKILL, and after SIGKILL.
STOP_GRACE = 2.0
STOP_KILL_WAIT = 2.0
#: A per-run claim lock older than this belongs to a suspended holder and may be broken.
CLAIM_STALE = 5.0
#: Finished, delivered run folders kept under ``loom/jobs``; older ones are pruned
#: when a new run starts, with their logs and markers.
KEEP_FINISHED = 100
#: Parsed run metadata cached per jobs folder, keyed by its mtime: the stop poll
#: wakes five times a second and must not re-read every run of every thread.
_META_CACHE: dict[str, tuple[tuple[int, int], list[dict]]] = {}
_META_CACHE_MAX = 32


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock(text: str) -> str:
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return str(text)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def folder(home: Home, rid: str) -> Path:
    return home.root / "loom" / "jobs" / rid


def read_meta(home: Home, rid: str) -> dict | None:
    if not _RUN_ID.fullmatch(str(rid)):
        return None
    path = folder(home, rid) / "run.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") == rid else None


def _metas(home: Home) -> list[dict]:
    """Every run's metadata in ``loom/jobs``, oldest first, cached by the folder's mtime.

    The folder's own mtime moves when a run folder is created or removed; a run's
    ``run.json`` never changes once written. A folder whose record cannot be read
    yet is never cached, so the next call reads it. Exit markers and delivery files
    are read fresh by the callers."""
    root = home.root / "loom" / "jobs"
    try:
        info = root.stat()
    except OSError:
        return []
    key = str(root)
    signature = (info.st_mtime_ns, info.st_ino)
    cached = _META_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    try:
        names = sorted(entry.name for entry in root.iterdir() if entry.is_dir())
    except OSError:
        return []
    rows: list[dict] = []
    complete = True
    for name in names:
        if not _RUN_ID.fullmatch(name):
            continue
        meta = read_meta(home, name)
        if meta is None:
            complete = False
            continue
        rows.append(meta)
    rows.sort(key=lambda meta: (str(meta.get("started") or ""), str(meta.get("id") or "")))
    if complete:
        if len(_META_CACHE) >= _META_CACHE_MAX:
            _META_CACHE.clear()
        _META_CACHE[key] = (signature, rows)
    else:
        _META_CACHE.pop(key, None)
    return rows


def active(home: Home, thread: str | None = None) -> list[dict]:
    """This home's runs, oldest first, optionally one thread's only."""
    rows = _metas(home)
    if thread is None:
        return list(rows)
    return [meta for meta in rows if meta.get("thread") == thread]


def prune(home: Home, keep: int = KEEP_FINISHED) -> int:
    """Remove the oldest finished, delivered run folders beyond ``keep``.

    A folder goes only when its run has an exit marker, its ``delivered`` file and
    a recorded ``run.ended`` fact: a running, undelivered or delivered run the
    loom has not yet recorded is never touched. Returns how many went."""
    root = home.root / "loom" / "jobs"
    try:
        names = [entry.name for entry in root.iterdir() if _RUN_ID.fullmatch(entry.name)]
    except OSError:
        return 0
    if len(names) <= keep:
        return 0
    from .ledger import read_kinds
    try:
        ended = {str(f.data.get("run") or "")
                 for f in kind_facts(read_kinds(home, ("run.ended",)), "run.ended")}
    except Exception:  # noqa: BLE001 - an unreadable ledger prunes nothing
        return 0
    done: list[tuple[float, str]] = []
    for name in names:
        if name not in ended:
            continue
        here = root / name
        try:
            if not (here / "delivered").is_file():
                continue
            mtime = (here / "exit").stat().st_mtime
        except OSError:
            continue
        done.append((mtime, name))
    done.sort()
    removed = 0
    for _, name in done[: max(len(done) - keep, 0)]:
        shutil.rmtree(root / name, ignore_errors=True)
        if not (root / name).exists():
            removed += 1
    return removed


def tail_lines(log: Path | str, n: int = TAIL_LINES) -> list[str]:
    """The last ``n`` non-empty lines of ``log``, each cut to ``LINE_CAP`` characters.

    The read is bounded to ``TAIL_BYTES`` from the measured end of the file: a log
    growing while it is read cannot pull the tail into memory unbounded."""
    path = Path(log)
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            handle.seek(max(size - TAIL_BYTES, 0))
            data = handle.read(TAIL_BYTES).decode("utf-8", "replace")
    except OSError:
        return []
    lines = data.splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    out = []
    for line in lines[-n:]:
        text = line.rstrip()
        out.append(text if len(text) <= LINE_CAP else text[: LINE_CAP - 1] + "…")
    return out


def _head(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            data = handle.read(200).decode("utf-8", "replace").strip()
    except OSError:
        return ""
    return data.splitlines()[0] if data else ""


def _exit_code(home: Home, meta: dict) -> int | None:
    """The run's exit code once its marker is there, else None while it runs.

    A dead launcher without a marker is 125 (``jobs.mark_death``), the same
    reading ``job`` waits use. Only a marker inside this home's job folder is
    read. A caller whose identity probe is refused (a body's sandbox: EPERM for a
    process another command started) reads the run as still going and writes no
    death marker: only a caller that can see the process judges it dead."""
    from .jobs import group_alive, liveness, mark_death

    path = Path(str(meta.get("exit") or ""))
    if path.name != "exit" or path.parent.parent != home.root / "loom" / "jobs":
        return 125
    head = _head(path)
    if not head:
        pid = int(meta.get("pid") or 0)
        ident = meta["identity"] if isinstance(meta.get("identity"), str) else None
        if pid:
            state = liveness(pid, ident) if ident is not None else group_alive(pid)
            if state is None or state:
                return None
        # The wrapper may have written its marker between the read and the pid check.
        head = _head(path)
        if not head:
            try:
                mark_death(path)
            except OSError:
                # An unwritable marker never turns a dead run into a raised tick.
                return 125
            head = _head(path)
    try:
        return int(head.split()[0])
    except (ValueError, IndexError):
        return 125


def result(home: Home, meta: dict) -> dict | None:
    """``{"rid", "code", "at", "tail", "log", "name"}`` once ended, else None."""
    code = _exit_code(home, meta)
    if code is None:
        return None
    path = Path(str(meta.get("exit") or ""))
    try:
        at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    except OSError:
        at = _now()
    log = str(meta.get("log") or "")
    return {"rid": str(meta.get("id")), "code": code, "at": at, "tail": tail_lines(log),
            "log": log, "name": str(meta.get("name") or ""), "command": str(meta.get("command") or "")}


def report_line(res: dict) -> str:
    """The stable line a delivered result carries; also the proof a transcript shows it."""
    return f"run {res['rid']} ended: exit {res['code']} at {res['at']}"


def report(res: dict) -> str:
    """One ended run as the body reads it: id, exit code, time, log, last 5 lines."""
    head = report_line(res)
    if res.get("name"):
        head += f" · {res['name']}"
    lines = [head, f"  log: {res['log']}"]
    if res["tail"]:
        lines.append("  last lines:")
        lines.extend(f"    {line}" for line in res["tail"])
    else:
        lines.append("  last lines: (none)")
    return "\n".join(lines)


def report_block(results: list[dict]) -> str:
    rows = "\n".join(report(res) for res in results)
    return "runs ended:\n" + rows if rows else ""


def in_flight_block(metas: list[dict]) -> str:
    """The undelivered runs still going, as a stop block names them: id, name, start, log."""
    if not metas:
        return ""
    rows = []
    for meta in metas:
        label = " ".join(str(meta.get("name") or "").split()) or "command"
        rows.append(f"run {meta.get('id')} · {label} · started {_clock(str(meta.get('started') or ''))}"
                    f"\n  log: {meta.get('log') or ''}")
    return "runs in flight:\n" + "\n".join(rows)


def ready(home: Home, thread: str) -> list[tuple[dict, dict | None]]:
    """This thread's undelivered runs as ``(meta, result)``; result None while running."""
    out = []
    for meta in active(home, thread):
        if delivered(home, meta):
            continue
        out.append((meta, result(home, meta)))
    return out


def in_flight(home: Home, thread: str) -> list[dict]:
    return [meta for meta, res in ready(home, thread) if res is None]


# --- per-run claim and delivery files -------------------------------------


def _claim_path(home: Home, meta: dict) -> Path:
    return folder(home, str(meta["id"])) / "claim"


def _delivered_path(home: Home, meta: dict) -> Path:
    return folder(home, str(meta["id"])) / "delivered"


def delivered(home: Home, meta: dict) -> bool:
    return _delivered_path(home, meta).is_file()


def mark_delivered(home: Home, meta: dict, via: str, strand: str = "", gen: int | None = None) -> None:
    path = _delivered_path(home, meta)
    if path.is_file():
        return
    try:
        atomic_write(path, json.dumps({"via": via, "strand": strand, "gen": gen, "at": time.time()},
                                      sort_keys=True) + "\n")
    except OSError:
        pass


def read_claim(home: Home, meta: dict) -> dict:
    try:
        data = json.loads(_claim_path(home, meta).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_claim(home: Home, meta: dict, claim: dict) -> None:
    """Write a new claim atomically (temp then rename); an OSError propagates, never ownership."""
    atomic_write(_claim_path(home, meta), json.dumps(claim, sort_keys=True) + "\n")


def _replace_claim(home: Home, meta: dict, claim: dict) -> None:
    """Replace an existing claim. An OSError propagates: a failed write never reports ownership."""
    atomic_write(_claim_path(home, meta), json.dumps(claim, sort_keys=True) + "\n")


def _room_gen(home: Home, strand: str) -> int | None:
    """The generation the room's boundary names now, or None when unreadable."""
    try:
        text = (home.room(strand) / "port" / "in" / "boundary.md").read_text()
    except OSError:
        return None
    match = re.match(r"<!-- port \S+ gen (\d+)", text)
    return int(match.group(1)) if match else None


def claim_body_alive(home: Home, claim: dict) -> bool:
    """Is the hook generation that wrote ``claim`` still the room's live body?

    The room's ``.body`` lock is held by whichever generation is alive now; a
    claim from an earlier generation in the same room is stale even while a
    successor holds that lock, so the successor can take the result."""
    strand = str(claim.get("strand") or "")
    if not strand:
        return False
    try:
        from .loom import body_alive
        room = home.room(strand)
        if not body_alive(room):
            return False
        gen = _room_gen(home, strand)
        if gen is None:
            # Without a boundary generation the claim cannot be proven current.
            return False
        try:
            claimed = int(claim.get("gen"))
        except (TypeError, ValueError):
            return False
        return claimed == gen
    except Exception:  # noqa: BLE001 - a claim check never costs a report
        return False


def _claim_lock_path(home: Home, meta: dict) -> Path:
    return folder(home, str(meta.get("id") or "")) / "claim.lock"


def claim_lock_busy(home: Home, meta: dict) -> bool:
    """Is a fresh holder still inside the run's claim lock? A stale lock is not busy.

    A read-only probe: it never creates or breaks the lock file."""
    path = _claim_lock_path(home, meta)
    try:
        if not path.is_file():
            return False
        if time.time() - path.stat().st_mtime >= CLAIM_STALE:
            return False
        with path.open("rb") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def _under_claim_lock(home: Home, meta: dict, decide) -> str:
    """Run ``decide`` under the run's exclusive claim lock without waiting.

    A fresh holder means ``busy`` so the loom's synchronous tick and a stop hook
    never hang. A lock older than ``CLAIM_STALE`` is broken (its holder is
    suspended); the breaker checks that its own descriptor still names the lock
    path before deciding. An OSError is ``error``, never ownership, and lets the
    caller report without a durable claim rather than go silent."""
    here = folder(home, str(meta.get("id") or ""))
    if not here.is_dir():
        return "busy"
    path = here / "claim.lock"
    try:
        while True:
            handle = path.open("a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                try:
                    age = time.time() - path.stat().st_mtime
                except OSError:
                    return "busy"
                if age < CLAIM_STALE:
                    return "busy"
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    return "error"
                continue
            except OSError:
                handle.close()
                return "error"
            try:
                try:
                    current = path.stat().st_ino
                except OSError:
                    handle.close()
                    return "busy"
                if os.fstat(handle.fileno()).st_ino != current:
                    handle.close()
                    continue
                handle.seek(0)
                handle.truncate()
                handle.write(f"{os.getpid()} {time.time():.3f}\n")
                handle.flush()
                return decide()
            finally:
                try:
                    fcntl.flock(handle, fcntl.LOCK_UN)
                except OSError:
                    pass
                try:
                    handle.close()
                except OSError:
                    pass
    except OSError:
        return "error"


def _take_claim(home: Home, meta: dict, claim: dict, same: tuple[str, int] | None) -> str:
    if delivered(home, meta):
        return "done"
    path = _claim_path(home, meta)
    if not path.exists():
        # Creation is atomic under the claim lock: an interrupted write leaves no claim.
        _write_claim(home, meta, claim)
        return "new"
    try:
        current = json.loads(path.read_text())
    except (OSError, ValueError):
        return "busy"  # unreadable ownership is never replaced
    if not isinstance(current, dict) or current.get("by") not in {"hook", "notice"}:
        return "busy"
    if current.get("by") == "notice":
        return "notice"
    if current.get("by") == "hook":
        if same is not None and current.get("strand") == same[0]:
            if current.get("gen") == same[1]:
                return "same"
            caller_gen, claimed_gen = same[1], current.get("gen")
            if (isinstance(caller_gen, int) and caller_gen
                    and isinstance(claimed_gen, int) and claimed_gen):
                if caller_gen > claimed_gen:
                    # A newer generation of this same room replaces an older claim.
                    _replace_claim(home, meta, claim)
                    return "new"
                if caller_gen < claimed_gen:
                    return "busy"
        if claim_body_alive(home, current):
            return "busy"
        _replace_claim(home, meta, claim)
        return "new"
    return "busy"


def claim_hook(home: Home, meta: dict, strand: str, gen: int) -> str:
    """A live hook takes a run to report. One of ``new``, ``same``, ``notice``, ``done``, ``busy``, ``error``."""
    claim = {"by": "hook", "strand": strand, "gen": gen, "at": time.time()}
    return _under_claim_lock(home, meta, lambda: _take_claim(home, meta, claim, (strand, gen)))


def claim_notice(home: Home, meta: dict) -> str:
    """The loom takes a run to wake the thread with. One of ``new``, ``notice``, ``done``, ``busy``, ``error``."""
    claim = {"by": "notice", "at": time.time()}
    return _under_claim_lock(home, meta, lambda: _take_claim(home, meta, claim, None))


# --- the loom's observer -------------------------------------------------


def _live_body(home: Home, facts, thread: str) -> bool:
    from .loom import body_alive
    from .project import fold
    holder = fold(facts).holder.get(thread)
    if not holder:
        return False
    try:
        return bool(body_alive(home.room(holder[0])))
    except Exception:  # noqa: BLE001 - an unreadable room is not a live body
        return False


def in_flight_lines(home: Home, facts, thread: str, install: str | None = None) -> list[str]:
    """``runs:`` lines for the boundary: this thread's undelivered runs still going.

    Ages move, so the line holds only the start clock (stable between boundaries);
    ``_news`` skips ``runs:`` lines so they never churn a post.
    """
    install = install or home.install_id()
    ended = {str(f.data.get("run")) for f in kind_facts(facts, "run.ended")}
    lines = []
    for fact in kind_facts(facts, "run"):
        data = fact.data
        rid = str(data.get("id") or "")
        if data.get("thread") != thread or data.get("install") != install or rid in ended:
            continue
        label = " ".join(str(data.get("name") or "").split()) or "command"
        lines.append(f"{rid} {label} · started {_clock(str(data.get('started') or ''))}")
    return lines


def observe(home: Home, facts, armed: bool = True):
    """Record any ended run and wake a thread whose body is gone, once.

    Runs while the holder's body is alive are the live hooks' to report (post
    and stop read the exit markers themselves). A run whose body died — a
    killed hook, an expired deadline, an exhausted retry cap — gets a notice
    letter to the thread, which the router starts a fresh body on. The notice
    id derives from the run, so a restart or a second tick writes it once.
    """
    if not armed:
        return facts
    from .home import notice_id
    from .ledger import LedgerView
    from .loom import notice

    install = home.install_id()
    started = kind_facts(facts, "run")
    if not started:
        return facts
    ended = {str(f.data.get("run")) for f in kind_facts(facts, "run.ended")}
    for fact in started:
        data = fact.data
        if data.get("install") != install:
            continue
        rid = str(data.get("id") or fact.id.removeprefix("run:"))
        try:
            # A delivered run whose end is already recorded costs no file open.
            if rid in ended and delivered(home, {"id": rid}):
                continue
            if rid in ended and not folder(home, rid).is_dir():
                continue  # an ended run whose folder was pruned: nothing to observe
            meta = read_meta(home, rid) or data
            res = result(home, meta)
            if res is None:
                continue
            if rid not in ended:
                try:
                    append(home, Fact(kind="run.ended", by=f"loom:{install}", id=f"run.ended:{rid}", data={
                        "run": rid, "thread": str(data.get("thread") or ""), "code": res["code"],
                        "at": res["at"], "tail": res["tail"], "log": res["log"],
                    }))
                except LedgerConflict:
                    pass
                ended.add(rid)
            if delivered(home, meta):
                continue
            thread = str(data.get("thread") or "")
            if not thread:
                continue
            if _live_body(home, facts, thread):
                continue
            verdict = claim_notice(home, meta)
            if verdict in {"busy", "done"}:
                continue
            ident = notice_id("run", rid)
            known = ident in facts.by_id if isinstance(facts, LedgerView) else any(f.id == ident for f in facts)
            if not known:
                head = f"run {rid} ended: exit {res['code']} at {res['at']}"
                if res.get("name"):
                    head += f" · {res['name']}"
                detail = f"log: {res['log']}"
                if res["tail"]:
                    detail += "\nlast lines:\n" + "\n".join(f"  {line}" for line in res["tail"])
                else:
                    detail += "\nlast lines: (none)"
                notice(home, facts, "run", rid, head, detail, thread=thread)
            mark_delivered(home, meta, "notice")
        except Exception:  # noqa: BLE001 - one run's I/O never skips the rest of the tick
            continue
    return facts


# --- the verb ------------------------------------------------------------


def _list(home: Home, thread: str) -> int:
    rows = active(home, thread)
    if not rows:
        print("no runs on this thread")
        return 0
    for meta in rows[-20:]:
        res = result(home, meta)
        state = "running" if res is None else f"exit {res['code']} at {res['at']}"
        print(f"{meta['id']} · {state} · {meta.get('name', '')} · log {meta.get('log', '')}")
    return 0


def _wait_ended(home: Home, meta: dict, wait: float) -> dict | None:
    deadline = time.monotonic() + wait
    while True:
        res = result(home, meta)
        if res is not None:
            return res
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


#: How long a caller that cannot see the run's process waits for the loom's tick to serve
#: its stop request before it reports the request as left with the loom.
STOP_REQUEST_WAIT = 30.0
#: Outbox folders last scanned with no stop request, by (inode, mtime) then: the tick scans
#: every room each time, and an unchanged empty outbox costs one stat.
_STOP_SCANS: dict[str, tuple[int, int]] = {}


def _same_process(pid: int, ident: str) -> bool:
    """True only when ``pid`` reads as the recorded process start; empty never matches.

    Raises PermissionError when the probe cannot see the process (a body's sandbox)."""
    from .jobs import identities_equal, identity
    if not ident:
        return False
    current = identity(pid)
    return bool(current) and identities_equal(ident, current)


def _stop_request_path(room: Path, rid: str) -> Path:
    return room / "port" / "out" / f"stop-{rid}.json"


def _drop_request(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _request_stop(home: Home, meta: dict, room: Path | None) -> int:
    """Ask the loom, which can see every process, to stop a run this caller cannot see.

    A body's sandbox shows only the processes it started itself, so run --stop from a
    walled call cannot verify the run's identity or signal its group. The request goes
    into the caller's own room outbox (the one place its sandbox lets it write), and the
    loom's tick serves it: identity check, SIGTERM, grace, SIGKILL."""
    rid = str(meta["id"])
    if room is None:
        print(f"run {rid} was not signalled: this caller cannot see its process")
        return 1
    path = _stop_request_path(room, rid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps({"rid": rid, "pid": meta.get("pid"),
                                       "identity": meta.get("identity"), "at": _now()},
                                      sort_keys=True) + "\n")
    except OSError:
        print(f"run {rid} was not signalled: this caller cannot see its process and left no request")
        return 1
    res = _wait_ended(home, meta, STOP_REQUEST_WAIT)
    if res is not None:
        print(f"stopped {rid}: exit {res['code']}")
        return 0
    print(f"stop requested for {rid}: this caller cannot see the run's process; "
          "the loom will signal it on its next tick")
    return 0


def _stop(home: Home, thread: str, wanted: str, room: Path | None = None) -> int:
    """End a run, signalling only the process this run started, and report what was observed.

    A caller that cannot see the process leaves a stop request for the loom instead and
    waits for the exit marker the loom's signal produces."""
    rows = [meta for meta in active(home, thread) if str(meta.get("id", "")).startswith(wanted)]
    if len(rows) != 1:
        raise ValueError(f"name one run on this thread: brnrd runtime run --list")
    meta = rows[0]
    rid = str(meta["id"])
    res = result(home, meta)
    if res is not None:
        print(f"run {rid} already ended: exit {res['code']} at {res['at']}")
        return 0
    pid = int(meta.get("pid") or 0)
    ident = str(meta.get("identity") or "")
    if not pid:
        raise ValueError(f"run {rid} has no pid to stop")
    try:
        same = _same_process(pid, ident)
    except PermissionError:
        return _request_stop(home, meta, room)
    if not same:
        observed = result(home, meta)
        if observed is not None:
            print(f"run {rid} already ended: exit {observed['code']} at {observed['at']}")
            return 0
        print(f"run {rid} was not signalled: pid {pid} is gone or belongs to another process")
        return 1
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except PermissionError:
        return _request_stop(home, meta, room)
    res = _wait_ended(home, meta, STOP_GRACE)
    if res is None:
        if _same_process(pid, ident):
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        res = _wait_ended(home, meta, STOP_KILL_WAIT)
    if res is None:
        print(f"run {rid} did not end after stop: no exit observed")
        return 1
    print(f"stopped {rid}: exit {res['code']}")
    return 0


def _serve_stop(home: Home, strand: str, path: Path) -> int:
    """Serve one stop request from a room's outbox; drop it once the loom could judge it."""
    from .jobs import liveness
    from .lifecycle import own_thread
    try:
        request = json.loads(path.read_text())
    except (OSError, ValueError):
        request = None
    rid = str(request.get("rid") or "") if isinstance(request, dict) else ""
    meta = read_meta(home, rid) if rid else None
    try:
        thread = own_thread(home.room(strand))
    except Exception:  # noqa: BLE001 - a room with no thread owns no run
        thread = None
    if meta is None or thread is None or meta.get("thread") != thread:
        # An unreadable request, a pruned run, or another thread's run: never signal it.
        _drop_request(path)
        return 0
    if result(home, meta) is not None:
        _drop_request(path)
        return 0
    pid = int(meta.get("pid") or 0)
    ident = meta.get("identity") if isinstance(meta.get("identity"), str) else ""
    state = liveness(pid, ident) if pid else False
    if state is None:
        return 0  # even here the identity is out of view: leave the request for a later tick
    if not state:
        _drop_request(path)
        return 1  # gone or another process: nothing to signal; observe records the death
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    res = _wait_ended(home, meta, STOP_GRACE)
    if res is None and liveness(pid, ident) is True:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        res = _wait_ended(home, meta, STOP_KILL_WAIT)
    _drop_request(path)
    return 1


def service_stops(home: Home) -> int:
    """Serve stop requests that callers who cannot see a run's process left in their rooms.

    A walled body writes ``stop-<rid>.json`` into its own room's outbox; the loom runs
    outside every sandbox, so it verifies the run's identity and signals its process
    group here. Called by the tick. Returns how many requests were served."""
    rooms = home.root / "rooms"
    try:
        names = sorted(entry.name for entry in os.scandir(rooms) if entry.is_dir())
    except OSError:
        return 0
    served = 0
    for strand in names:
        out = rooms / strand / "port" / "out"
        try:
            info = out.stat()
        except OSError:
            continue
        key = str(out)
        stamp = (info.st_ino, info.st_mtime_ns)
        if _STOP_SCANS.get(key) == stamp:
            continue
        try:
            requests = sorted(out.glob("stop-*.json"))
        except OSError:
            continue
        if not requests:
            _STOP_SCANS[key] = stamp
            continue
        _STOP_SCANS.pop(key, None)
        for path in requests:
            try:
                served += _serve_stop(home, strand, path)
            except Exception:  # noqa: BLE001 - one request never costs the rest of the tick
                continue
    return served


def main(argv: list[str]) -> int:
    parser = Parser(verb="run", prog="brnrd runtime run",
                    description="Start a command detached; the post and stop hooks report its end.")
    parser.add_argument("--room", help=argparse.SUPPRESS)
    parser.add_argument("--name", help="label for the run")
    parser.add_argument("--list", action="store_true", help="this thread's runs and their state")
    parser.add_argument("--stop", metavar="RUN", help="end a run's process group and its command")
    # Everything after the first ``--`` is the command, whatever its flags look like.
    cut = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:cut])
    args.command = argv[cut:]
    try:
        from .verbs_wishes import _context
        args.home = None
        home, by, thread = _context(args)
        if thread is None or not home.routable(thread):
            raise ValueError("start a run from a thread room")
        if args.list:
            return _list(home, thread)
        if args.stop:
            strand = by.removeprefix("strand:") if by.startswith("strand:") else ""
            return _stop(home, thread, args.stop, room=home.room(strand) if strand else None)
        if len(args.command) < 2 or args.command[0] != "--":
            raise ValueError("use -- followed by a command and its arguments")
        command = args.command[1:]
        from .config import load_config
        limit = int(load_config(home.root).run_limit)
        root = home.root / "loom" / "jobs"
        root.mkdir(parents=True, exist_ok=True)
        proc = None
        here = None
        created = recorded = False
        rid = None
        # The cap check and the reservation are one critical section: a second
        # client waits on this lock until the first run is on disk and in the ledger.
        with (root / ".limit.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if limit:
                    running = in_flight(home, thread)
                    if len(running) >= limit:
                        rows = "\n".join(f"  {meta['id']} · {meta.get('name', '')} · exit {meta.get('exit')}"
                                         for meta in running)
                        raise ValueError(
                            f"at most {limit} runs in flight on thread {thread} (run_limit); running:\n{rows}\n"
                            "wait for one to end, or stop one: brnrd runtime run --stop <id>")
                rid = "r-" + mint(10)
                here = root / rid
                here.mkdir(parents=True, exist_ok=False)
                created = True
                log, exit_path = here / "output.log", here / "exit"
                name = " ".join((args.name or Path(command[0]).name).split())
                heavy = (gate.heavy(shlex.join(command), gate.patterns(home.root))
                         if gate.limit(home.root) > 0 else None)
                if heavy:
                    take = gate.invocation(home.root, f"{heavy} from {by.removeprefix('strand:')}", "$$")
                    script = ["/bin/sh", "-c", _GATED, "brnrd run", str(exit_path), take]
                else:
                    script = ["/bin/sh", "-c", _RUN, "brnrd run", str(exit_path)]
                # A run outlives the call that started it, so a slot that call holds is not its own.
                env = {k: v for k, v in os.environ.items() if k != gate.HELD}
                with log.open("wb") as stream:
                    proc = subprocess.Popen(
                        [*script, *command],
                        stdin=subprocess.PIPE, stdout=stream, stderr=subprocess.STDOUT,
                        start_new_session=True, bufsize=0, env=env,
                    )
                from .jobs import identity
                start_identity = identity(proc.pid)
                if not start_identity:
                    raise RuntimeError("cannot read the run's start identity")
                meta = {
                    "id": rid, "name": name, "command": shlex.join(command), "thread": thread,
                    "strand": by.removeprefix("strand:"), "by": by, "install": home.install_id(),
                    "log": str(log), "exit": str(exit_path), "started": _now(),
                    "cwd": os.getcwd(), "pid": proc.pid, "identity": start_identity,
                    "heavy": heavy,
                }
                # The record is on disk and in the ledger before the child is released.
                atomic_write(here / "run.json", json.dumps(meta, sort_keys=True) + "\n")
                with proc.stdin:
                    append(home, Fact(kind="run", by=by, id="run:" + rid, data={
                        "id": rid, "thread": thread, "strand": meta["strand"], "name": name,
                        "command": meta["command"], "pid": proc.pid, "install": meta["install"],
                        "log": meta["log"], "exit": meta["exit"], "started": meta["started"],
                        "heavy": heavy, "identity": meta["identity"],
                    }))
                    recorded = True
                    try:
                        proc.stdin.write(b"start\n")
                    except BrokenPipeError:
                        # The record is already durable. The observer reports the death.
                        pass
            except BaseException:
                if proc is not None:
                    try:
                        proc.stdin.close()
                    except Exception:  # noqa: BLE001 - closing an already-broken pipe
                        pass
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1)
                    except Exception:  # noqa: BLE001 - a failed cleanup never hides the cause
                        pass
                # Remove only a reservation this call made, and never a durable record's folder.
                durable = recorded
                if created and not durable and rid is not None:
                    try:
                        from .ledger import read_kinds
                        durable = any(f.kind == "run" and f.id == f"run:{rid}"
                                      for f in read_kinds(home, ("run",)))
                    except Exception:  # noqa: BLE001 - unsure means keep it
                        durable = True
                if created and not durable:
                    shutil.rmtree(here, ignore_errors=True)
                raise
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
        prune(home)
        print(f"run: {rid}\npid: {proc.pid}\nlog: {log}\nexit: {exit_path}")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        return refuse("run", exc)
