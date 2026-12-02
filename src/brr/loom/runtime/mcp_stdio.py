"""One bounded MCP stdio connection. A room's process group owns the child."""

from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

LIMIT = 1024 * 1024
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def decode(raw: bytes):
    def invalid_constant(value):
        raise ValueError("nonfinite JSON value")
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            invalid_constant(value)
        return number

    return json.loads(raw.decode("utf-8"), parse_constant=invalid_constant, parse_float=finite_float)


class ProtocolError(ValueError):
    """Fixed diagnostic. Never carries server-supplied payloads."""


class Connection:
    def __init__(self, process):
        self.process = process
        self.sequence = 0

    @classmethod
    async def open(cls, command: list[str], scratch: Path, values: dict[str, str]):
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(scratch),
            "TMPDIR": str(scratch),
            "LANG": "C.UTF-8",
            **values,
        }
        process = await asyncio.create_subprocess_exec(
            *command, cwd=scratch, env=env, limit=LIMIT,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return cls(process)

    async def close(self):
        process = self.process
        process.stdin.close()
        # Drain stdout so a child blocked writing can see EOF on stdin.
        async def finish():
            while await process.stdout.read(65536):
                pass
            await process.wait()

        try:
            await asyncio.wait_for(finish(), 0.5)
            return
        except asyncio.TimeoutError:
            pass
        for stop in (process.terminate, process.kill):
            try:
                stop()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(finish(), 0.5)
                return
            except asyncio.TimeoutError:
                pass
        # A descendant retaining stdout is not the supervised server.
        await process.wait()

    async def send(self, **message):
        wire = json.dumps(dict(jsonrpc="2.0", **message), allow_nan=False).encode() + b"\n"
        if len(wire) > LIMIT:
            raise ProtocolError("MCP request exceeds the message limit")
        self.process.stdin.write(wire)
        await self.process.stdin.drain()

    async def request(self, method, params):
        self.sequence += 1
        await self.send(id=self.sequence, method=method, params=params)
        while True:
            try:
                raw = await self.process.stdout.readline()
                if not raw.endswith(b"\n") or len(raw) > LIMIT:
                    raise ProtocolError("MCP server disconnected or exceeded the message limit")
                message = decode(raw)
            except (ValueError, RecursionError):
                raise ProtocolError("MCP server sent an invalid message") from None
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                raise ProtocolError("MCP server sent an invalid envelope")
            ident = message.get("id")
            if "method" in message:
                if ident is not None:
                    if message["method"] == "ping":
                        await self.send(id=ident, result={})
                    else:
                        await self.send(id=ident, error={"code": -32601, "message": "Method not supported"})
                continue
            if type(ident) is not int or ident != self.sequence:
                raise ProtocolError("MCP server sent an unexpected response id")
            if "error" in message:
                raise ProtocolError(f"MCP server returned a JSON-RPC error for {method}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise ProtocolError("MCP server response has no result object")
            return result

    async def initialize(self):
        result = await self.request("initialize", {
            "protocolVersion": VERSIONS[0], "capabilities": {},
            "clientInfo": {"name": "brnrd", "version": "1"},
        })
        if result.get("protocolVersion") not in VERSIONS:
            raise ProtocolError("unsupported MCP protocol version")
        capabilities = result.get("capabilities")
        if not isinstance(capabilities, dict) or "tools" not in capabilities:
            raise ProtocolError("MCP server does not advertise tools")
        await self.send(method="notifications/initialized")

    async def tools(self):
        tools = {}
        params = {}
        seen = set()
        for _ in range(100):
            page = await self.request("tools/list", params)
            entries = page.get("tools")
            if not isinstance(entries, list):
                raise ProtocolError("MCP server returned an invalid tool list")
            for tool in entries:
                name = tool.get("name") if isinstance(tool, dict) else None
                if not isinstance(name, str) or not name or name in tools:
                    raise ProtocolError("MCP server returned an invalid or duplicate tool name")
                tools[name] = tool.get("inputSchema")
            cursor = page.get("nextCursor")
            if cursor is None:
                return tools
            if not isinstance(cursor, str) or cursor in seen:
                raise ProtocolError("MCP server returned an invalid tool cursor")
            seen.add(cursor)
            params = {"cursor": cursor}
        raise ProtocolError("MCP server exceeded the tool page limit")
