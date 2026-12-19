"""Write-ahead record for an acknowledgment and its explicit dispositions."""

import fcntl
import json
from hashlib import sha256

from brr.daemon2.facts import Fact

from .home import atomic_write
from .ledger import append, read_kinds


def resume(room, home, request, router_gen, prepared=None):
    """Retry the same reply in this room with the original fact and send IDs."""
    from .port import PortError, write_port

    # One acknowledgment per incoming letter in this room. Use a fixed-width
    # filename because source IDs can contain slashes or be long.
    directory = room / "port" / "acknowledgments"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (sha256(request[2].encode()).hexdigest() + ".json")
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            record = json.loads(path.read_text())
            if record["request"] != request:
                raise PortError("send --ack: this letter already has an acknowledgment; retry the original command")
        elif prepared is None:
            return None
        else:
            record = {**prepared, "request": request, "router_gen": router_gen}
            atomic_write(path, json.dumps(record), sync_directory=True)

        ident = record["id"]
        stem = ident.rsplit("/", 1)[1]
        # The drain records the letter before removing the outbox file.
        if (room / "port" / "out" / f"{stem}.md").exists() or any(
            fact.data.get("id") == ident for fact in read_kinds(home, ("letter",))
        ):
            return ident
        if router_gen != record["router_gen"]:
            raise PortError("send --ack: inbox lease changed since preparation; review the pending acknowledgment")
        for row in record["facts"]:
            append(home, Fact.from_row(row))
        write_port(room, stem, record["text"])
        return ident
