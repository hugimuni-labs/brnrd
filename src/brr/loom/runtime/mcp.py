"""Engine-independent access to a signed kit's reviewed local MCP executable."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import signal
from tempfile import TemporaryDirectory
import time

from . import audit, grants, kits, mark, mcp_install, mcp_keys
from .home import home_for, home_of_room, strand_of_room
from .mcp_stdio import Connection, LIMIT, ProtocolError, decode
from .refusals import MARK, Parser, refuse

TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
LAUNCHERS = {"npx", "npm", "pnpm", "pnpx", "yarn", "bunx", "uvx", "uv", "pip", "pipx",
             "sh", "bash", "zsh", "fish", "dash", "env", "curl", "wget", "docker"}
TIMEOUT = 30


@dataclass(frozen=True)
class Server:
    name: str
    version: str
    spec: dict
    needs_keys: bool
    base: Path

    @property
    def pin(self):
        return f"{self.name}@{self.version}"

    def keys(self):
        if self.needs_keys or self.spec.get("key"):
            raise ValueError('this MCP declaration names a key in a legacy field; declare it in "keys"')
        return mcp_keys.names(self.spec)

    def command(self):
        if self.spec.get("transport", "stdio") != "stdio" or "url" in self.spec:
            raise ValueError("only stdio MCP servers are available")
        if mcp_install.pin(self.spec):
            command, *args = mcp_install.command(self.base, self.spec)
        elif set(self.spec) - {"id", "transport", "command", "args", "key", "keys"}:
            raise ValueError("reviewed MCP entry contains unsupported launcher fields")
        else:
            command = self.spec.get("command")
            args = self.spec.get("args", [])
        if (not isinstance(command, str) or not Path(command).is_absolute()
                or not isinstance(args, list)
                or any(not isinstance(arg, str) or "\0" in arg for arg in [command, *args])):
            raise ValueError("MCP launch needs an absolute executable and literal string arguments")
        path = Path(command).resolve(strict=True)
        if ({Path(command).name, path.name} & LAUNCHERS
                or not path.is_file() or not os.access(path, os.X_OK)):
            raise ValueError("MCP launch needs an installed executable, without a shell or package launcher")
        # Keep argv[0] at the reviewed path. A symlinked venv interpreter
        # finds its environment relative to that path.
        return [command, *args]


def servers(root: Path, installed=None):
    # Draft discoveries are inert. Only entries in the reviewed launcher list
    # participate, including manifests signed before the draft verb existed.
    for path, data, _ in kits._installed(root) if installed is None else installed:
        for spec in data["mcp_servers"]:
            ident = spec.get("id") if isinstance(spec, dict) else None
            if isinstance(ident, str) and kits.NAME.fullmatch(ident):
                yield Server(f"{data['id']}/{ident}", data["source"]["commit"], spec,
                             bool(data["requirements"].get("keys")), path.parent)


def select(root: Path, name: str):
    matches = [server for server in servers(root) if name in (server.name, server.pin)]
    if not matches:
        raise ValueError("unknown MCP server; see `brnrd runtime mcp list`")
    if len(matches) != 1:
        raise ValueError("ambiguous MCP server; select a unique server and full kit commit from mcp list")
    return matches[0]


def validate(schema, arguments):
    from jsonschema import Draft202012Validator, exceptions
    from jsonschema.validators import validator_for
    from referencing import Registry
    from referencing.exceptions import Unresolvable

    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ProtocolError("MCP tool has no object input schema")
    cls = validator_for(schema, default=Draft202012Validator if "$schema" not in schema else None)
    if cls is None:
        raise ProtocolError("MCP tool uses an unsupported JSON Schema dialect")
    try:
        cls.check_schema(schema)
        cls(schema, registry=Registry()).validate(arguments)
    except exceptions.ValidationError:
        raise ValueError("MCP input does not match the tool schema") from None
    except (exceptions.SchemaError, Unresolvable, RecursionError):
        raise ProtocolError("MCP tool has an invalid or unresolved input schema") from None


async def exchange(room, command, tool, arguments, values):
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        with TemporaryDirectory(prefix="mcp-", dir=room / "tmp") as work:
            launch = asyncio.create_task(Connection.open(command, Path(work), values))
            try:
                connection = await asyncio.shield(launch)
            except asyncio.CancelledError:
                # A teardown can arrive after fork but before the connection
                # is handed back. Finish acquiring ownership so we can reap.
                connection = await launch
                await connection.close()
                raise
            try:
                async def run():
                    await connection.initialize()
                    schemas = await connection.tools()
                    if tool is None:
                        return sorted(schemas)
                    if tool not in schemas:
                        raise ValueError("unknown MCP tool")
                    if arguments is None:
                        return schemas[tool]
                    validate(schemas[tool], arguments)
                    return await connection.request("tools/call", {"name": tool, "arguments": arguments})

                return await asyncio.wait_for(run(), TIMEOUT)
            finally:
                await connection.close()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def operate(room, server, action, tool, arguments):
    home = home_of_room(room)
    request = audit.digest(arguments)
    target = f"mcp {action} {server.pin}" + (f" {tool}" if tool else "")
    if action == "call":
        target += f" sha256:{request}"
    keys = server.keys()
    if keys:
        target += " with keys " + ",".join(keys)
    marked, _ = mark.parse(os.environ.get(mark.SAY))
    reach = "final" if action == "call" else "look"
    judged = (grants.judge(room, target, marked.for_)
              if marked and marked.reach == reach and marked.what == target else None)
    grant = judged.grant if judged and judged.granted else None
    receipt = secrets.token_hex(16)

    def journal(outcome, result=None, redacted=False):
        audit.record_mcp(home, {
            "id": receipt if outcome != "pending" else receipt + "-pending",
            "at_ns": time.time_ns(), "mode": "runtime-mcp", "phase": "pre" if outcome == "pending" else "post",
            "identity": strand_of_room(room), "strand": strand_of_room(room),
            "thread": os.environ.get("BRNRD_THREAD", ""),
            "engine": os.environ.get("BRNRD_BODY_SHELL", "unknown"),
            "server": server.name, "version": server.version, "operation": action, "tool": tool,
            "input_digest": request, "output_digest": audit.digest(result),
            "source_digest": audit.digest(target), "grant_letter": grant.letter if grant else None,
            "outcome": outcome, "redacted": redacted,
        })

    if grant is None:
        # Keep the challenge visible even if capture is down. No process can start here.
        scopes = "\n".join(grants.mcp_scopes(target))
        instruction = (f"owner authorization required. Ask for one scope line:\n{scopes}\n"
                       f"Then cite the owner's letter with BRNRD_SAY=\"{reach} · {target} · LETTER_ID\"")
        try:
            journal("refused")
        except OSError as exc:
            raise ValueError(f"MCP audit unavailable ({exc}). {instruction}") from None
        command = f"brnrd runtime mcp {action} {server.pin}" + (f" {tool}" if tool else "")
        if action == "call":
            command += " --input FILE"  # the digest above is this same input
        raise ValueError(f"{instruction} (receipt {receipt}){MARK}BRNRD_SAY=\"{reach} · {target} · LETTER_ID\" {command}")
    command = server.command()
    try:
        values = mcp_keys.load(home.root, server.name, keys)
    except mcp_keys.StoreError as exc:
        journal("refused")
        raise ValueError(f"{exc} (receipt {receipt})") from None
    (room / "tmp").mkdir(exist_ok=True)
    journal("pending")
    if action == "call":
        grants.note(room, judged)
    try:
        result = asyncio.run(exchange(room, command, tool, arguments, values))
        tool_error = action == "call" and result.get("isError") is True
        result, redacted = mcp_keys.redact(result, values.values())
    except (asyncio.TimeoutError, asyncio.CancelledError, KeyboardInterrupt):
        journal("outcome-unknown")
        raise ValueError(f"MCP interrupted or timed out; outcome may be unknown (receipt {receipt})") from None
    except (OSError, ValueError, RecursionError) as exc:
        journal("error")
        reason = str(exc) if isinstance(exc, ValueError) else "MCP transport failed; outcome may be unknown"
        reason, _ = mcp_keys.redact(reason, values.values())
        raise ValueError(f"{reason} (receipt {receipt})") from None
    try:
        journal("tool-error" if tool_error else "ok", result, redacted)
    except OSError:
        raise ValueError(f"MCP completed but its result receipt could not be committed (pending {receipt})") from None
    return receipt, result, tool_error, redacted


def main(argv: list[str]) -> int:
    parser = Parser(verb="mcp", prog="brnrd runtime mcp")
    commands = parser.add_subparsers(dest="action", required=True)
    listing = commands.add_parser("list", help="read installed MCP names locally")
    listing.add_argument("--home")
    tools = commands.add_parser("tools", help="list tools or print one input schema")
    tools.add_argument("server")
    tools.add_argument("tool", nargs="?")
    call = commands.add_parser("call", help="call a tool with a JSON input file")
    call.add_argument("server")
    call.add_argument("tool")
    call.add_argument("--input", type=Path, required=True)
    try:
        args = parser.parse_args(argv)
        if args.action == "list":
            for server in servers(home_for(args.home).root):
                print(server.pin)
            return 0
        if not (room_name := os.environ.get("BRNRD_ROOM")):
            raise ValueError("MCP connections require a room (BRNRD_ROOM is unset)")
        room = Path(room_name).resolve(strict=True)
        server = select(home_of_room(room).root, args.server)
        if args.tool is not None and not TOOL_NAME.fullmatch(args.tool):
            raise ValueError("invalid MCP tool name")
        arguments = None
        if args.action == "call":
            with args.input.open("rb") as stream:
                raw = stream.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("MCP input file exceeds the message limit")
            arguments = decode(raw)
            if not isinstance(arguments, dict):
                raise ValueError("MCP input must be a JSON object")
        receipt, result, tool_error, redacted = operate(room, server, args.action, args.tool, arguments)
        if args.action == "call":
            response = {"receipt": receipt, "result": result}
            if redacted:
                response["redacted"] = True
            print(json.dumps(response, ensure_ascii=True))
            return int(tool_error)
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return 0
    except (OSError, ValueError, RecursionError) as exc:
        return refuse("mcp", exc)
