"""Write-ahead record for an acknowledgment and its explicit dispositions."""

import fcntl
import json
from hashlib import sha256

from brr.daemon2.facts import Fact

from .home import atomic_write, durable_mkdir
from .ledger import append, shared_reader


def resume(room, home, request, router_gen, prepared=None):
    """Retry the same reply from a room on the same thread with the original fact and send IDs."""
    from .port import PortError, write_port

    # One acknowledgment per incoming letter and thread. Use a fixed-width
    # filename because source IDs can contain slashes or be long.
    directory = home.root / "ledger" / "acknowledgments"
    durable_mkdir(directory)
    path = directory / (sha256(json.dumps([request[0], request[2]]).encode()).hexdigest() + ".json")
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            record = json.loads(path.read_text())
            if record["request"] != request:
                raise PortError("send --ack: this letter already has an acknowledgment; retry the original command")
        elif prepared is None:
            return None
        else:
            record = {**prepared, "request": request, "router_gen": router_gen, "room": room.name}
            atomic_write(path, json.dumps(record), sync_directory=True)

        ident = record["id"]
        stem = ident.rsplit("/", 1)[1]
        # The drain records the letter before removing the outbox file.
        queued_room = home.root / "rooms" / record["room"]
        if (queued_room / "port" / "out" / f"{stem}.md").exists():
            return ident
        if ident in shared_reader(home).now(home).named_letters:
            return ident
        if router_gen != record["router_gen"]:
            raise PortError("send --ack: inbox lease changed since preparation; review the pending acknowledgment")
        for row in record["facts"]:
            append(home, Fact.from_row(row))
        if record["room"] != room.name:
            record["room"] = room.name
            atomic_write(path, json.dumps(record), sync_directory=True)
        write_port(room, stem, record["text"])
        return ident
