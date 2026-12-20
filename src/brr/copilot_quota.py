"""Read the Copilot CLI account quota without starting an inference session."""

import json
import os
import re
import selectors
import signal
import subprocess
import time
from datetime import datetime

_OUTPUT_LIMIT = 64 * 1024
_REQUEST = b'{"jsonrpc":"2.0","id":1,"method":"account.getQuota","params":{}}'


def _reply(stream, deadline):
    pending = b""
    received = 0
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        while received < _OUTPUT_LIMIT and time.monotonic() < deadline:
            if not selector.select(max(0, deadline - time.monotonic())):
                break
            chunk = os.read(stream.fileno(), min(4096, _OUTPUT_LIMIT - received))
            if not chunk:
                break
            received += len(chunk)
            pending += chunk
            while b"\r\n\r\n" in pending:
                header, body = pending.split(b"\r\n\r\n", 1)
                length = re.fullmatch(rb"Content-Length: ([0-9]{1,6})", header, re.IGNORECASE)
                if length is None or int(length[1]) > _OUTPUT_LIMIT:
                    return None
                size = int(length[1])
                if len(body) < size:
                    break
                pending = body[size:]
                message = json.loads(body[:size])
                if isinstance(message, dict) and type(message.get("id")) is int and message["id"] == 1:
                    if message.get("jsonrpc") == "2.0" and "error" not in message:
                        return message.get("result")
                    return None
    return None


def account_quota(exe, *, timeout=8):
    env = {k: v for k, v in os.environ.items() if k not in {"GH_TOKEN", "GITHUB_TOKEN"}}
    try:
        proc = subprocess.Popen(
            [exe, "--headless", "--no-auto-update", "--stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, start_new_session=True, bufsize=0,
        )
    except OSError:
        return None
    try:
        deadline = time.monotonic() + timeout
        proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(_REQUEST) + _REQUEST)
        proc.stdin.flush()
        return _reply(proc.stdout, deadline)
    except (OSError, ValueError, RecursionError):
        return None
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except PermissionError:
            proc.kill()
        except ProcessLookupError:
            pass
        proc.stdin.close()
        proc.stdout.close()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass


def unmetered_reason(result):
    """Describe explicitly unmetered chat plans in a successful reply."""
    try:
        chat = result["quotaSnapshots"]["chat"]
        flags = (chat.get("isUnlimitedEntitlement", False), chat.get("unlimited", False))
        if not all(type(flag) is bool for flag in flags):
            return None
        if any(flags):
            return "Copilot reports an unlimited chat entitlement"
        billing, quota = chat.get("tokenBasedBilling"), chat.get("hasQuota")
        if type(billing) is bool and type(quota) is bool and (not billing or not quota):
            return "Copilot does not report this plan in AI credits"
    except (KeyError, TypeError, AttributeError):
        return None
    return None


def credit_window(result, now):
    """Use only the finite, active token-billed chat entitlement."""
    try:
        chat = result["quotaSnapshots"]["chat"]
        if chat["tokenBasedBilling"] is not True or chat["hasQuota"] is not True:
            return None
        if chat.get("isUnlimitedEntitlement", False) is not False:
            return None
        if chat.get("unlimited", False) is not False:
            return None
        total, remaining = chat["entitlementRequests"], chat["remainingPercentage"]
        if type(total) is not int or not 0 < total <= 2**53 - 1:
            return None
        if type(remaining) not in (int, float) or not 0 <= remaining <= 100:
            return None
        reset = datetime.fromisoformat(chat["resetDate"].replace("Z", "+00:00"))
        if reset.utcoffset() is None or not reset.timestamp() > now:
            return None
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError):
        return None
    return {
        "name": "month", "left_pct": remaining, "resets_at": reset.isoformat(),
        "ai_credit_total": total,
    }
