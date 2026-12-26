"""Kiro's credits reach the fuel strip from ``_kiro/account/getUsage``, with no prompt sent."""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from brr import kiro_quota
from brr.loom.runtime import usage

NOW = datetime(2026, 12, 26, 1, 11, tzinfo=timezone.utc).timestamp()
USAGE_SCRIPT = Path(kiro_quota.__file__).parent / "loom/runtime/bodies/kiro/usage"

# The reply kiro-cli 3.14.0 gave for a free account on 2026-12-26, verbatim.
FREE = {
    "success": True,
    "message": "Plan: KIRO FREE | 1 usage breakdowns",
    "data": {
        "planName": "KIRO FREE", "billingCycleReset": "2027-01-01",
        "overagesEnabled": False, "isEnterprise": False,
        "usageBreakdowns": [{
            "resourceType": "CREDIT", "displayName": "Credits", "used": 0.08, "limit": 50,
            "percentage": 0, "currentOverages": 0, "overageRate": 0.04, "overageCharges": 0,
            "currency": "USD", "hasLimit": True,
        }],
        "bonusCredits": [], "addOnCredits": [], "overageCapable": False,
    },
}

FAKE_ACP = """#!{python}
import json, sys
if sys.argv[1:] != ["acp"]:
    sys.exit(64)
reply = json.loads({reply!r})
for line in sys.stdin:
    message = json.loads(line)
    if message["method"] == "initialize":
        print(json.dumps({{"jsonrpc": "2.0", "method": "_kiro/memory/syncStatus", "params": {{}}}}), flush=True)
        print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": {{"protocolVersion": 1}}}}), flush=True)
    elif message["method"] == "_kiro/account/getUsage":
        print(json.dumps({{"jsonrpc": "2.0", "id": message["id"], "result": reply}}), flush=True)
    else:
        sys.exit(65)
"""


def fake_cli(tmp_path, reply):
    exe = tmp_path / "bin" / "kiro-cli"
    exe.parent.mkdir()
    exe.write_text(FAKE_ACP.format(python=sys.executable, reply=json.dumps(reply)))
    exe.chmod(0o755)
    return exe


def test_free_plan_reads_as_a_month_of_fifty_credits():
    window = kiro_quota.credit_window(FREE, NOW)

    assert window == {"name": "month", "left_pct": 99.84,
                      "resets_at": "2027-01-01T00:00:00+00:00", "ai_credit_total": 50}
    assert usage.window_text(usage._windows([window])[0]) == "≈49.9 / 50 AI credits left · resets 2027-01-01 00:00Z"


def test_spent_plan_is_empty_and_never_negative():
    spent = json.loads(json.dumps(FREE))
    spent["data"]["usageBreakdowns"][0]["used"] = 50.31

    assert kiro_quota.credit_window(spent, NOW)["left_pct"] == 0


def test_no_window_from_a_failed_or_shapeless_reply():
    refused = {"success": False, "message": "Failed to retrieve usage information:\n Authentication failed"}
    past = json.loads(json.dumps(FREE))
    past["data"]["billingCycleReset"] = "2026-12-01"
    unlimited = json.loads(json.dumps(FREE))
    unlimited["data"]["usageBreakdowns"][0]["hasLimit"] = False

    for reply in (None, {}, refused, past, unlimited, {"success": True, "data": {"usageBreakdowns": []}}):
        assert kiro_quota.credit_window(reply, NOW) is None
    assert kiro_quota.failure(refused) == "Kiro usage: Failed to retrieve usage information: Authentication failed"
    assert "whoami" in kiro_quota.failure(None)


def test_account_usage_asks_over_acp_and_skips_notifications(tmp_path):
    assert kiro_quota.account_usage(str(fake_cli(tmp_path, FREE)), timeout=10) == FREE


def test_account_usage_is_none_when_the_cli_cannot_answer(tmp_path):
    silent = tmp_path / "kiro-cli"
    silent.write_text("#!/bin/sh\nexit 0\n")
    silent.chmod(0o755)

    assert kiro_quota.account_usage(str(silent), timeout=5) is None
    assert kiro_quota.account_usage(str(tmp_path / "absent"), timeout=5) is None


def test_usage_collector_prints_the_window_or_a_named_error(tmp_path):
    later = json.loads(json.dumps(FREE))
    later["data"]["billingCycleReset"] = "2999-01-01"  # the collector reads the real clock
    exe = fake_cli(tmp_path, later)
    src = Path(kiro_quota.__file__).parents[1]

    def collect(path):
        env = dict(os.environ, PATH=path, PYTHONPATH=str(src))
        out = subprocess.run([sys.executable, str(USAGE_SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)

    found = collect(f"{exe.parent}{os.pathsep}/usr/bin{os.pathsep}/bin")
    assert found == {"windows": [{"name": "month", "left_pct": 99.84,
                                  "resets_at": "2999-01-01T00:00:00+00:00", "ai_credit_total": 50}]}

    assert collect("/usr/bin" + os.pathsep + "/bin")["error"] == "kiro-cli is not on PATH"
