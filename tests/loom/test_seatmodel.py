"""The model a body runs, read from its engine, and shown on the seat in plain words (issue 3074)."""

import json
from datetime import datetime, timedelta, timezone

from brr.daemon2.facts import Fact
from brr.loom.runtime import seatmodel, snapshot
from brr.loom.runtime.config import load_config
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import append, kind_facts, read_facts
from brr.loom.runtime.registry import problems
from _step import home_with_install, write_thread

SEAT = "s-aaaa-seat"


def _at(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_the_first_model_in_a_claude_transcript_skips_synthetic_lines(tmp_path):
    path = _lines(tmp_path / "t.jsonl", [
        {"type": "user", "message": {"content": "hi"}},
        {"type": "assistant", "message": {"model": "<synthetic>"}},
        {"type": "assistant", "message": {"model": "claude-opus-5-5"}},
        {"type": "assistant", "message": {"model": "claude-haiku-5-5"}},
    ])
    assert seatmodel.from_transcript(path) == "claude-opus-5-5"


def test_a_codex_rollout_names_its_model_in_turn_context(tmp_path):
    path = _lines(tmp_path / "r.jsonl", [
        {"type": "session_meta", "payload": {"id": "x"}},
        {"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
    ])
    assert seatmodel.from_transcript(path) == "gpt-6.1-sol"
    assert seatmodel.from_transcript(tmp_path / "missing.jsonl") is None


def test_a_hook_that_names_the_model_wins_over_the_transcript(tmp_path):
    path = _lines(tmp_path / "t.jsonl", [{"type": "assistant", "message": {"model": "claude-opus-5-5"}}])
    stdin = json.dumps({"transcript_path": str(path), "model": "claude-sonnet-5-5"})
    assert seatmodel.from_hook(stdin) == ("claude-sonnet-5-5", str(path))
    assert seatmodel.from_hook(json.dumps({"transcript_path": str(path)}))[0] == "claude-opus-5-5"
    assert seatmodel.from_hook("not json") == (None, "")


def _home(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "inbox", "The inbox.\n", "quit-now")
    return home_with_install(root, "aaaa")


def _lease(home, strand=SEAT, gen=1, core="", source="runtime default", at=-120):
    append(home, Fact(kind="lease", by="loom:aaaa", id=f"lease:inbox:{strand}", at=_at(at), data={
        "thread": "inbox", "strand": strand, "gen": gen, "shell": "claude", "core": core,
        "body_source": source}))


def _room(home, strand=SEAT, gen=1):
    room = home.room(strand)
    (room / "port" / "in").mkdir(parents=True, exist_ok=True)
    (room / "port" / "out").mkdir(exist_ok=True)
    (room / "port" / "in" / "boundary.md").write_text(f"<!-- port {strand} gen {gen} · owed -->\n")
    return room


def test_the_first_boundary_records_the_model_once(tmp_path):
    home = _home(tmp_path)
    _lease(home)
    room = _room(home)
    transcript = _lines(tmp_path / "t.jsonl", [{"type": "assistant", "message": {"model": "claude-opus-5-5"}}])
    for n in (1, 2):
        payload = {"tool_name": "Read", "tool_input": {}, "tool_use_id": f"t{n}",
                   "transcript_path": str(transcript)}
        execute("pre", room, json.dumps(payload))
        execute("post", room, json.dumps(dict(payload, tool_response="", duration_ms=1)))
    facts = read_facts(home)
    rows = kind_facts(facts, "seat.model")
    assert [(f.data["strand"], f.data["gen"], f.data["shell"], f.data["model"]) for f in rows] == [
        (SEAT, 1, "claude", "claude-opus-5-5")]
    assert not problems(rows[0])


def test_how_a_body_was_chosen_reads_as_a_person_would_say_it():
    assert seatmodel.chosen("runtime default", "") == "default"
    assert seatmodel.chosen("preferences model.default", "") == "default"
    assert seatmodel.chosen("preferences model.inbox", "opus") == "pinned in settings"
    assert seatmodel.chosen("this thread's seat pin", "haiku") == "pinned for this thread"
    assert seatmodel.chosen("wake word", "") == "asked for in a letter"
    assert seatmodel.chosen("quota recovery", "") == "moved here when fuel ran low"
    assert seatmodel.chosen("body order after config body", "") == "fallback, first choice unavailable"


def _model(home, strand, gen, model, at):
    append(home, Fact(kind="seat.model", by="loom:aaaa", id=f"seat.model:{strand}:{gen}", at=_at(at), data={
        "thread": "inbox", "strand": strand, "gen": gen, "shell": "claude", "model": model}))


def test_the_seat_shows_the_model_how_it_was_chosen_and_when_the_default_moved(tmp_path, monkeypatch):
    home = _home(tmp_path)
    _lease(home, strand="s-aaaa-old", gen=1, at=-900)
    _model(home, "s-aaaa-old", 1, "claude-opus-5-4", -890)
    append(home, Fact(kind="released", by="loom:aaaa", id="released:old", at=_at(-800), data={
        "thread": "inbox", "strand": "s-aaaa-old", "gen": 1, "why": "done", "install": "aaaa"}))
    _lease(home, gen=2)
    _model(home, SEAT, 2, "claude-opus-5-5", -100)
    monkeypatch.setattr("brr.loom.runtime.loom.body_alive", lambda room: True)
    seat = snapshot.assemble(home, read_facts(home), load_config(home.root))["presence"]
    assert seat["body"] == "claude"
    assert seat["model"] == "claude-opus-5-5"
    assert seat["chosen"] == "default"
    assert seat["model_was"] == "claude-opus-5-4"
    from brnrd import schemas
    schemas.LoomPresenceIn.model_validate(seat)


def test_boundary_preserves_launch_cli_version_after_upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("BRNRD_BODY_CLI_VERSION", "2.1.353")
    monkeypatch.setattr("brr.runner_cores.shell_version", lambda shell: "2.1.355")
    home = _home(tmp_path)
    _lease(home, core="opus")
    room = _room(home)
    transcript = _lines(tmp_path / "launch.jsonl", [{"type": "assistant", "message": {"model": "claude-opus-5-5"}}])
    execute("pre", room, json.dumps({"tool_name": "Read", "tool_input": {}, "tool_use_id": "launch", "transcript_path": str(transcript)}))
    execute("post", room, json.dumps({"tool_name": "Read", "tool_input": {}, "tool_use_id": "launch", "transcript_path": str(transcript), "tool_response": "", "duration_ms": 1}))
    rows = kind_facts(read_facts(home), "seat.model")
    assert rows[0].data["cli_version"] == "2.1.353"
