"""Durable same-room retry for a thread's first assignment."""

import fcntl
import json
from functools import wraps
from hashlib import sha256
from pathlib import Path

from brr.daemon2.facts import Fact

from .home import atomic_write, home_of_room, is_channel, thread_of


def finish(room: Path, pending: Path, state: dict, *, retry: bool = False) -> str:
    from .ledger import append, read_kinds
    from .library import record_repo
    from .port import write_port

    home = home_of_room(room)
    for row in state["facts"]:
        append(home, Fact.from_row(row))
    for source in state["repos"]:
        if source != "none":
            record_repo(room, "opened", source, thread=state["thread"],
                        wishes=state["wishes"], home=home)
    letter = state["letter"]
    # A previous attempt may have queued the letter and the router drained it.
    stem = letter.rsplit("/", 1)[1]
    if not retry or not (
        (room / "port" / "out" / f"{stem}.md").exists()
        or any(fact.data.get("id") == letter for fact in read_kinds(home, ("letter",)))
    ):
        write_port(room, stem, state["text"])
    # Keep only the receipt once the assignment and its facts are durable.
    receipt = {"request": state["request"], "letter": letter, "complete": True}
    atomic_write(pending, json.dumps(receipt), sync_directory=True)
    return letter


def retryable(send):
    @wraps(send)
    def locked(room, **kwargs):
        from .port import PortError

        to = kwargs["to"]
        if is_channel(to):
            return send(room, **kwargs)
        room = Path(room)
        thread = thread_of(to)
        directory = room / "port" / "opening"
        directory.mkdir(parents=True, exist_ok=True)
        pending = directory / f"{thread}.json"
        with (directory / f"{thread}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            request = json.dumps({k: v for k, v in kwargs.items() if k != "echo"}, sort_keys=True)
            fingerprint = sha256(request.encode()).hexdigest()
            if pending.exists():
                from .lifecycle import resume_opening

                state = json.loads(pending.read_text())
                if state.get("complete"):
                    if state["request"] == fingerprint:
                        return state["letter"]
                else:
                    if state["request"] != fingerprint:
                        raise PortError(f"send: retry the interrupted opening of {thread} with its original arguments")
                    resume_opening(room, state["message"], state["files"], state["letter"])
                    return finish(room, pending, state, retry=True)
            return send(room, **kwargs, _opening_pending=(pending, fingerprint))
    return locked



def unfinished(room: Path) -> bool:
    """An interrupted opening still owns its room even with an empty outbox."""
    for path in (room / "port" / "opening").glob("*.json"):
        try:
            if not json.loads(path.read_text()).get("complete"):
                return True
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return True
    return False
