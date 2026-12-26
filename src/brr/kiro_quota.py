"""Read the Kiro account's credits without sending a prompt.

``kiro-cli acp`` speaks newline-delimited JSON-RPC. After ``initialize`` its
extension method ``_kiro/account/getUsage`` returns the plan, the credit
breakdown and the day the billing cycle resets. No session is opened, so the
read spends no credits. A prompt of ``/usage`` in headless chat does not do
this: it goes to the model and is billed.
"""

import json
import math
import os
import selectors
import signal
import subprocess
import time
from datetime import date, datetime, time as clock, timezone

_OUTPUT_LIMIT = 256 * 1024
_INITIALIZE = {"protocolVersion": 1, "clientCapabilities": {},
               "clientInfo": {"name": "brnrd-usage", "version": "1"}}
_USAGE = "_kiro/account/getUsage"


def _send(stream, ident: int, method: str, params: dict) -> None:
    stream.write(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}).encode() + b"\n")
    stream.flush()


def _reply(stream, ident: int, deadline: float, state: dict):
    """The result for ``ident``, skipping notifications. None on error, EOF or deadline."""
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while state["received"] < _OUTPUT_LIMIT and time.monotonic() < deadline:
            while b"\n" in state["pending"]:
                line, state["pending"] = state["pending"].split(b"\n", 1)
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict) or message.get("id") != ident or "method" in message:
                    continue
                return message.get("result") if "error" not in message else None
            if not selector.select(max(0, deadline - time.monotonic())):
                break
            chunk = os.read(stream.fileno(), 4096)
            if not chunk:
                break
            state["received"] += len(chunk)
            state["pending"] += chunk
    return None


def account_usage(exe, *, timeout=20):
    """The ``getUsage`` result (``success``, ``message``, ``data``), or None when it could not be asked."""
    try:
        proc = subprocess.Popen(
            [exe, "acp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, bufsize=0,
        )
    except OSError:
        return None
    try:
        deadline = time.monotonic() + timeout
        state = {"pending": b"", "received": 0}
        _send(proc.stdin, 1, "initialize", _INITIALIZE)
        if _reply(proc.stdout, 1, deadline, state) is None:
            return None
        _send(proc.stdin, 2, _USAGE, {})
        result = _reply(proc.stdout, 2, deadline, state)
        return result if isinstance(result, dict) else None
    except (OSError, ValueError):
        return None
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _reset(value) -> datetime | None:
    """Kiro gives the reset as a bare date. Read it as midnight UTC: Kiro names no zone."""
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), clock(), timezone.utc)
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.utcoffset() is not None else when.replace(tzinfo=timezone.utc)


def credit_window(result, now):
    """The plan's credit row as a ``month`` window, or None when it is not a finite credit plan."""
    try:
        if result.get("success") is not True:
            return None
        data = result["data"]
        row = next(r for r in data["usageBreakdowns"]
                   if isinstance(r, dict) and r.get("resourceType") == "CREDIT")
        used, limit = row["used"], row["limit"]
        if not _number(used) or not _number(limit) or row.get("hasLimit") is not True or limit <= 0:
            return None
        reset = _reset(data.get("billingCycleReset"))
        if reset is None or not reset.timestamp() > now:
            return None
    except (AttributeError, KeyError, StopIteration, TypeError, OverflowError, OSError):
        return None
    window = {"name": "month", "left_pct": round(max(0.0, min(1.0, 1 - used / limit)) * 100, 2),
              "resets_at": reset.isoformat()}
    if float(limit).is_integer() and limit <= 2**53 - 1:
        window["ai_credit_total"] = int(limit)
    return window


def failure(result) -> str:
    """One line for the strip when no credit window came back."""
    if result is None:
        return "Kiro usage probe returned nothing: run kiro-cli whoami"
    message = result.get("message") if isinstance(result, dict) else None
    if isinstance(result, dict) and result.get("success") is not True and isinstance(message, str) and message.strip():
        return "Kiro usage: " + " ".join(message.split())[:160]
    return "Kiro usage probe returned no finite credit plan"
