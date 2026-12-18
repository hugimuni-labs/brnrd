"""A delivered wish carries what it cost, counted from the engine's own transcript, through the real verbs."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import _ingest
from brr.loom.runtime.selfrepo import room
from brr.loom.runtime.wishes import wishes
from test_wake import cli
from test_wishes import command, heard, ledger  # noqa: F401 - fixture


def _claude_seat(home, thread, strand):
    clone = room(home.root, strand)
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": thread, "strand": strand, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "claude", "core": "opus", "repos": [],
    }))
    return clone.parent


def _row(ident, at, usage, block="text"):
    return json.dumps({"type": "assistant", "timestamp": at, "requestId": "req-" + ident,
                       "message": {"id": ident, "model": "claude-opus-5-5", "usage": usage,
                                   "content": [{"type": block}]}})


def _transcript(config: Path, seat: Path) -> None:
    """One session as Claude Code writes it: a message's usage repeated on each of its
    content blocks, a subagent beside it, and a message from before the wish."""
    folder = config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(seat.resolve() / "self"))
    (folder / "s1" / "subagents").mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    big = {"input_tokens": 10, "output_tokens": 2_000, "cache_read_input_tokens": 900_000,
           "cache_creation_input_tokens": 40_000}
    (folder / "s1.jsonl").write_text("\n".join([
        _row("msg_old", "2020-01-01T00:00:00Z", big),
        _row("msg_a", now, big, "thinking"),
        _row("msg_a", now, big, "text"),
        _row("msg_a", now, big, "tool_use"),
        _row("msg_b", now, {"input_tokens": 5, "output_tokens": 1_000, "cache_read_input_tokens": 950_000,
                            "cache_creation_input_tokens": 0}),
    ]) + "\n")
    (folder / "s1" / "subagents" / "agent-1.jsonl").write_text(_row("msg_sub", now, {
        "input_tokens": 100, "output_tokens": 500, "cache_read_input_tokens": 50_000,
        "cache_creation_input_tokens": 10_000}) + "\n")


def test_the_delivered_line_carries_the_cost_read_from_the_transcript(ledger, tmp_path):
    home, opener = ledger
    parent = heard(home, opener, "Parent work")
    ident = command(home, opener, "wish", "new", "--line", "Do the work", "--parent", parent, "--from", "resident")
    command(home, opener, "send", "--to", "thread:worker", "--wish", ident, "Do the work")
    seat = _claude_seat(home, "worker", "s-aaaa-worker")
    config = tmp_path / "claude"
    _transcript(config, seat)

    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"], env={"CLAUDE_CONFIG_DIR": str(config)})
    assert result.returncode == 0, result.stderr
    _ingest(home)
    facts = read_facts(home)
    [delivered] = [r for r in wishes(facts)[ident].results if r["delivered"]]
    kept = delivered["cost"]
    # msg_a counted once, not three times; msg_old is before the wish; the subagent is in.
    assert kept["usage"] == {"input": 115, "output": 3_500, "cache_read": 1_900_000, "cache_write": 50_000}
    assert kept["weighted"] == 115 + 5 * 3_500 + 1_900_000 // 10 + 50_000 * 5 // 4 == 270_115
    assert kept["engines"] == ["claude"] and kept["bodies"] == 1 and kept["threads"] == ["worker"]
    [receipt] = [f for f in facts if f.kind == "letter" and
                 f.data.get("body", "").startswith(f"delivered &{ident}:")]
    lines = receipt.data["body"].splitlines()
    assert lines[2].startswith("cost 270k weighted (2M raw, 97% cache reads) · ")
    # The thread that told the wish read and reviewed it, in a body that held other work:
    # the line says it is left out instead of looking complete.
    assert lines[2].endswith(" · 1 body · not counted: work's reading and review")

    shown = cli(["cost", "--room", str(seat), ident], env={"CLAUDE_CONFIG_DIR": str(config)})
    assert shown.returncode == 0, shown.stderr
    worker = next(row for row in shown.stdout.splitlines() if row.startswith("s-aaaa-worker"))
    # Deduped 270,115 beside the naive row sum, which counts msg_a three times.
    assert "270,115" in worker and "570,135" in worker


def test_a_delivery_with_no_readable_body_still_delivers(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Do the work")
    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"])
    assert result.returncode == 0, result.stderr
    [delivered] = [r for r in wishes(read_facts(home))[ident].results if r["delivered"]]
    kept = delivered["cost"]
    assert kept["unread"] == ["fake"] and kept["weighted"] == 0 and kept["bodies"] == 1
    from brr.loom.runtime.cost import line
    assert line(kept).endswith(" · 1 body · not counted: fake bodies")


def test_a_wish_worked_only_in_the_inbox_carries_no_cost(ledger):
    from brr.loom.runtime.ledger import inject_letter
    home, _ = ledger
    seat = _claude_seat(home, "inbox", "s-aaaa-face")
    letter = inject_letter(home.root, to="thread:inbox", body="Please: a small thing")
    ident = command(home, seat, "wish", "new", "--line", "A small thing", "--say", letter)
    command(home, seat, "wish", ident, "--result", "url:https://example.com/result", "--line", "Done", "--deliver")
    [delivered] = [r for r in wishes(read_facts(home))[ident].results if r["delivered"]]
    assert "cost" not in delivered


def test_a_body_whose_room_was_reaped_is_named_not_read_as_zero(ledger, tmp_path):
    home, opener = ledger
    parent = heard(home, opener, "Parent work")
    ident = command(home, opener, "wish", "new", "--line", "Do the work", "--parent", parent, "--from", "resident")
    command(home, opener, "send", "--to", "thread:worker", "--wish", ident, "Do the work")
    # An earlier Codex body of the same thread: its room, and the log naming its rollouts, are gone.
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "worker", "strand": "s-aaaa-gone", "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "codex", "core": "gpt", "repos": [],
    }))
    seat = _claude_seat(home, "worker", "s-aaaa-worker")
    config = tmp_path / "claude"
    _transcript(config, seat)

    result = cli(["wish", "--room", str(seat), ident, "--result", "url:https://example.com/result",
                  "--line", "Finished", "--deliver"], env={"CLAUDE_CONFIG_DIR": str(config)})
    assert result.returncode == 0, result.stderr
    _ingest(home)
    facts = read_facts(home)
    [delivered] = [r for r in wishes(facts)[ident].results if r["delivered"]]
    assert delivered["cost"]["lost"] == ["codex"] and delivered["cost"]["weighted"] == 270_115
    [receipt] = [f for f in facts if f.kind == "letter" and
                 f.data.get("body", "").startswith(f"delivered &{ident}:")]
    assert receipt.data["body"].splitlines()[2].endswith(
        " · 2 bodies · not counted: codex bodies with no record left, work's reading and review")


def test_cost_weighs_each_engine_on_its_own_table():
    from brr.loom.runtime import cost
    usage = {"input": 10_000, "output": 0, "cache_read": 1_000_000, "cache_write": 0}
    assert cost.weighted(usage) == 110_000
    assert cost.weighted(usage, "opencode-go") == 30_000


def test_the_window_ends_at_the_newest_delivery_not_the_first_receipt():
    from brr.loom.runtime.cost import _delivered
    from brr.loom.runtime.wishes import Wish
    wish = Wish("w-x", results=[
        {"at": "2026-12-08T10:17:23+00:00", "delivered": True, "line": "PR #1 opened"},
        {"at": "2026-12-08T10:20:24+00:00", "delivered": False, "line": "a step"},
        {"at": "2026-12-08T13:03:51+00:00", "delivered": True, "line": "fixed, live"},
    ])
    assert _delivered(wish)["line"] == "fixed, live"
