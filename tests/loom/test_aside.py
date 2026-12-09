"""The aside (self threads/aside): a held send opens a small thread of its own, never the inbox."""

import json

import pytest

from brr.loom.runtime import adapters
from brr.loom.runtime.aside import ASIDE_BUDGET, REFUSED, budget, open_aside, slug
from brr.loom.runtime.board import Parts, serve
from brr.loom.runtime.config import load_config
from brr.loom.runtime.connector import drain
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.selfrepo import git

from _step import write_thread
from test_board_parts import page, post, readme


@pytest.fixture
def board(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "web", readme("web"), "answer-fast", wait="0")
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts = Parts(Home(root), lambda: load_config(root))
    server = serve(parts, 0)
    yield parts, server.server_address[1]
    parts.stop.set()
    server.shutdown()
    server.server_close()


def test_the_name_is_the_first_words_in_ascii_and_never_an_existing_thread():
    assert slug("Check the flaky e2e run on main, please", set()) == "check-the-flaky-e2e"
    assert slug("Café: Übersicht für morgen", set()) == "cafe-ubersicht-fur-morgen"
    assert slug("check the flaky e2e", {"check-the-flaky-e2e", "check-the-flaky-e2e-2"}) == "check-the-flaky-e2e-3"
    assert slug("🙂 !!", set()) == "aside"
    assert slug("🙂", {"aside"}) == "aside-2"


def test_a_held_send_from_the_board_opens_its_own_thread_and_the_inbox_gets_one_line(board, monkeypatch):
    parts, port = board
    root = parts.home.root
    monkeypatch.setattr(adapters, "spend_choice", lambda home, **_: "codex")
    status, body = post(port, {"body": "Look at why the e2e run flakes\nmore below", "aside": True,
                               "thread": "web"}, **page(port))
    assert status == 200, body
    sent = json.loads(body)
    assert sent["aside"] is True
    drain(parts.home, "mine", root / "loom/connectors/mine/state/in", {})

    facts = read_facts(parts.home)
    letter = next(f for f in facts if f.id == sent["id"])
    assert letter.data["from"] == "person:ada" and letter.data["to"] == "thread:look-at-why-the"
    assert letter.data["place"] == "channel:mine/42"
    # Opened by the person on self main, seated on the engine spend order chose.
    shown = git(root / "self", "show", "main:threads/look-at-why-the/README.md").stdout
    assert "opened-by: person:ada\n" in shown and "# Look at why the e2e run flakes\n" in shown
    assert git(root / "self", "show", "main:threads/look-at-why-the/seat").stdout == "body: codex\n"
    assert parts.home.routable("look-at-why-the")
    # The inbox: one passive line, owed by nobody, and no routing header beside it.
    inbox = [f for f in facts if f.kind == "letter" and f.data.get("to") == "thread:inbox"]
    line, = inbox
    assert line.data["from"] == "loom" and line.data["notice"] is True
    assert line.data["body"].splitlines()[0] == (
        "aside look-at-why-the opened by person:ada: Look at why the e2e run flakes more below")
    assert budget(facts, "look-at-why-the") == ASIDE_BUDGET


def test_with_no_engine_fuelled_the_board_refuses_the_aside_and_drops_nothing(board, monkeypatch):
    parts, port = board
    root = parts.home.root
    # The real chooser: two engines installed and neither has a reading above the floor.
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex"])
    status, body = post(port, {"body": "Look at it", "aside": True}, **page(port))
    assert status == 400
    assert json.loads(body)["error"] == REFUSED
    assert not list(root.glob("loom/connectors/mine/state/in/*"))


def _gauge(root, shell, left, *, reset_in):
    import time
    from datetime import datetime, timezone
    path = root / "loom/usage" / f"{shell}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    reset = datetime.fromtimestamp(now + reset_in, timezone.utc).isoformat()
    path.write_text(json.dumps({"at": now, "windows": [{"name": "week", "left_pct": left, "resets_at": reset}]}))


def _spend_home(root, monkeypatch, grok_left):
    """2026-12-08 19:10Z: burn = [grok, codex], keep = claude; grok above the floor but behind its pace."""
    monkeypatch.setattr(adapters, "installed_shells", lambda home: ["claude", "codex", "grok"])
    (root / "loom/preferences.toml").write_text('spend.burn = ["grok", "codex"]\nspend.keep = "claude"\n')
    day = 86400
    _gauge(root, "grok", grok_left, reset_in=5.6 * day)  # 20% left with 80% of the week to go: behind pace
    _gauge(root, "codex", 2, reset_in=1.7 * day)  # under the 3% floor
    _gauge(root, "claude", 72, reset_in=1.7 * day)  # kept: never spent on an aside


def test_an_aside_runs_on_a_burn_engine_above_the_floor_even_behind_its_initiative_pace(board, monkeypatch):
    parts, port = board
    root = parts.home.root
    _spend_home(root, monkeypatch, grok_left=20)
    with pytest.raises(ValueError, match="initiative pace"):
        adapters.spend_choice(parts.home)  # send --spend still waits for pace
    status, body = post(port, {"body": "Check the grok gauge", "aside": True}, **page(port))
    assert status == 200, body
    drain(parts.home, "mine", root / "loom/connectors/mine/state/in", {})
    assert git(root / "self", "show", "main:threads/check-the-grok-gauge/seat").stdout == "body: grok\n"
    assert parts.home.routable("check-the-grok-gauge")


def test_an_aside_with_every_burn_engine_under_the_floor_is_refused(board, monkeypatch):
    parts, port = board
    root = parts.home.root
    _spend_home(root, monkeypatch, grok_left=2)
    status, body = post(port, {"body": "Check the grok gauge", "aside": True}, **page(port))
    assert status == 400
    assert json.loads(body)["error"] == REFUSED
    assert not list(root.glob("loom/connectors/mine/state/in/*"))


def test_an_aside_is_never_a_verdict(board):
    parts, port = board
    status, body = post(port, {"body": "agree", "aside": True, "wish": "w-abc123", "verdict": "agree"},
                        **page(port))
    assert status == 400 and "not a verdict" in json.loads(body)["error"]


def test_a_retried_intake_lands_the_same_thread_once(tmp_path, monkeypatch):
    home = Home(tmp_path)
    (tmp_path / "self/threads/inbox").mkdir(parents=True)
    (tmp_path / "self/threads/inbox/README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    monkeypatch.setattr(adapters, "spend_choice", lambda home, **_: None)
    first = open_aside(home, read_facts(home), "source:x:1", "person:ada", "sort the notes")
    again = open_aside(home, read_facts(home), "source:x:1", "person:ada", "sort the notes")
    assert first == again == "sort-the-notes"
    assert not (tmp_path / "self/threads/sort-the-notes/seat").exists()
    assert open_aside(home, read_facts(home), "source:x:2", "person:ada", "sort the notes") == "sort-the-notes-2"


def test_the_inbox_hears_an_asides_overrun(tmp_path, monkeypatch):
    from brr.loom.runtime import loom, spend
    home = Home(tmp_path)
    (tmp_path / "self/threads/inbox").mkdir(parents=True)
    (tmp_path / "self/threads/inbox/README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    monkeypatch.setattr(adapters, "spend_choice", lambda home, **_: None)
    thread = open_aside(home, read_facts(home), "source:x:1", "person:ada", "sort the notes")
    monkeypatch.setattr(spend, "thread_spent", lambda home, facts, thread: 3_000_000)
    over = loom._over(home, thread, read_facts(home), None)
    assert (over["door"], over["allocated"]) == ("inbox", ASIDE_BUDGET)
    assert over["line"]
