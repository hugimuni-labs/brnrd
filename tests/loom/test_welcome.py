"""A fresh local page gets one welcome from the first wake; the first body learns send syntax safely."""

import json

from brr.daemon2.facts import Fact
from brr.loom.runtime import welcome
from brr.loom.runtime.board import Parts
from brr.loom.runtime.config import load_config, set_value
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.port import parse_frontmatter
from brr.loom.runtime.selfrepo import init_self
from test_lifecycle import bodies
from test_wishes import command, ledger  # noqa: F401  (ledger is a fixture)
from _step import Loom, home_with_install, kill_bodies, wait_until, write_thread


def fresh_home(tmp_path):
    """An isolated fresh home: a seeded self, the local web door, and setup's onboarding asks."""
    from brr.loom.runtime import setup_channel
    root = tmp_path / "home"
    init_self(root, person="ada")
    home = home_with_install(root, "aaaa")
    set_value(root, "connectors", ["web=web"])
    write_thread(root, "inbox", "Home", "home", wait="0")
    (root / "self/people/ada").mkdir(parents=True, exist_ok=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["web:local"]\n')
    (root / "self/core/onboarding.md").write_text(
        "# Onboarding\n\n- What should I call you?\n- What do you want help with first?\n")
    setup_channel.onboarding_asks(home)
    return home


def page_letters(home, channel="channel:web/local"):
    return [f for f in read_facts(home) if f.kind == "letter" and f.data.get("to") == channel]


def chat_rows(home):
    board = Parts(home, lambda: load_config(home.root))
    board.step()
    rows = [row for name, rows in sorted(board.parts.items())
            if name.startswith("conversation/") for row in rows]
    board.stop.set()
    return rows


def test_a_fresh_local_page_gets_one_welcome_from_the_first_wake_and_no_duplicate_after_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("BRNRD_LOOM_PASS", raising=False)  # the pass is armed: the first wake must still be the welcome
    home = fresh_home(tmp_path)
    set_value(home.root, "pass_hour", 0)
    asks_before = [(f.id, f.data["line"]) for f in read_facts(home)
                   if f.kind == "wish" and f.data.get("from") == "resident"]
    marker = tmp_path / "first-wake.json"
    bodies(home.root, f'''import json, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
owed = ctx.owed()
marker = Path({str(marker)!r})
if not marker.exists():
    ctx.handoff(marker, json.dumps([{{"id": l.id, "body": l.body}} for l in owed]))
for letter in owed:
    if letter.body.startswith("welcome:"):
        ctx.send("thread:inbox", note="read", re=letter.id)
    else:
        ctx.send("thread:inbox", note="read", re=letter.id)
''')
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(marker.exists, 20, loom.dump)
        first_wake = json.loads(marker.read_text())
        assert [row["body"].splitlines()[0].split(":")[0] for row in first_wake if "welcome:" in row["body"]] == [
            "welcome"], first_wake
        assert not any("A moment to look up." in row["body"] for row in first_wake), first_wake
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors

    facts = read_facts(home)
    first_wakes = [f for f in facts if f.kind == "letter" and f.id == welcome.first_wake_id()]
    assert len(first_wakes) == 1
    assert "brnrd runtime send --help" in first_wakes[0].data["body"]
    assert "use --chatter even if the reply contains a question" in first_wakes[0].data["body"]
    assert "core/onboarding.md" in first_wakes[0].data["body"]
    page = page_letters(home)
    welcomes = [f for f in page if f.id.startswith("loom/welcome-")]
    assert len(welcomes) == 1 and welcomes[0].id == welcome.welcome_id("channel:web/local")
    assert welcomes[0].data["body"].startswith("Hello — I'm brnrd.")
    assert "What should I call you?" in welcomes[0].data["body"]
    assert "What do you want help with first?" in welcomes[0].data["body"]
    # The page reads the welcome in its conversation, without ledger ids.
    rows = chat_rows(home)
    assert any(row["id"] == welcomes[0].id and "Hello — I'm brnrd." in row["body"] for row in rows)
    # Setup's onboarding asks stay exactly as written.
    asks_after = [(f.id, f.data["line"]) for f in facts if f.kind == "wish" and f.data.get("from") == "resident"]
    assert asks_after == asks_before and len(asks_after) == 3

    from brr.loom.runtime import loom as loom_mod
    ticks, real_tick = [], loom_mod.tick_once
    monkeypatch.setattr(loom_mod, "tick_once", lambda *a, **kw: ticks.append(1) or real_tick(*a, **kw))
    restarted = Loom(home.root)
    restarted.start()
    try:
        wait_until(lambda: len(ticks) >= 2, 20, restarted.dump)
    finally:
        restarted.halt()
        kill_bodies(restarted)
    assert not restarted.errors, restarted.errors
    assert len([f for f in page_letters(home) if f.id.startswith("loom/welcome-")]) == 1
    assert len([f for f in read_facts(home) if f.kind == "letter" and f.id == welcome.first_wake_id()]) == 1


def test_a_person_writing_first_gets_an_answer_and_no_duplicate_greeting(tmp_path):
    home = fresh_home(tmp_path)
    board = Parts(home, lambda: load_config(home.root))
    sent = board.send("Hello from the page")
    from brr.loom.runtime.connector import drain
    drain(home, "web", home.root / "loom/connectors/web/state/in", {})
    board.stop.set()
    assert any(f.kind == "letter" and f.data.get("from") == "person:ada" for f in read_facts(home))
    marker = tmp_path / "first-wake.json"
    bodies(home.root, f'''import json, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
owed = ctx.owed()
marker = Path({str(marker)!r})
if not marker.exists():
    ctx.handoff(marker, json.dumps([{{"id": l.id, "body": l.body}} for l in owed]))
for letter in owed:
    if letter.body.startswith("welcome:"):
        ctx.send("thread:inbox", note="read", re=letter.id)
    elif letter.body == "Hello from the page":
        ctx.send("channel:web/local", "Hello — I'm brnrd.", re=letter.id)
''')
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(marker.exists, 20, loom.dump)
        wait_until(lambda: any(f.kind == "letter" and f.data.get("from", "").startswith("s-aaaa-")
                               and f.data.get("to") == "channel:web/local" for f in read_facts(home)), 20, loom.dump)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors
    assert not [f for f in read_facts(home) if f.id.startswith("loom/welcome-")]
    assert not [f for f in page_letters(home) if f.id.startswith("loom/welcome-")]
    answers = [f for f in page_letters(home) if f.data.get("body", "").startswith("Hello — I'm brnrd.")]
    assert len(answers) == 1 and answers[0].data.get("from", "").startswith("s-aaaa-")
    first_wake = json.loads(marker.read_text())
    notice_lines = next(row for row in first_wake if row["body"].startswith("welcome:"))
    assert "wrote first" in notice_lines["body"] and "no separate welcome" in notice_lines["body"]
    stored = [f for f in read_facts(home) if f.id == welcome.first_wake_id()]
    assert len(stored) == 1 and "brnrd runtime send --help" in stored[0].data["body"]
    assert "wrote first on their local page (channel:web/local)" in stored[0].data["body"]
    rows = chat_rows(home)
    bodies_shown = [row["body"] for row in rows]
    assert sum("Hello — I'm brnrd." in body for body in bodies_shown) == 1
    assert not any("I'm brnrd. I live on this computer" in body for body in bodies_shown)
    # The person's message is answered; only the answer greets them.
    assert len([f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "person:ada"]) == 1


def test_an_established_home_gets_no_welcome_and_no_first_wake_notice(tmp_path):
    home = fresh_home(tmp_path)
    append(home, Fact(kind="letter", by="loom:aaaa", id="loom/cond-oldpass000", data={
        "id": "loom/cond-oldpass000", "from": "loom", "to": "thread:inbox",
        "body": "pass: an earlier day."}))
    bodies(home.root, '''import sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
for letter in ctx.owed():
    ctx.send("thread:inbox", note="read", re=letter.id)
''')
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(lambda: any(f.kind == "body.started" for f in read_facts(home)), 20, loom.dump)
        wait_until(lambda: not [f for f in read_facts(home) if f.kind == "letter"
                                and f.id not in ("loom/cond-oldpass000",)
                                and not f.data.get("from", "").startswith("s-")], 5, loom.dump)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors
    facts = read_facts(home)
    assert not [f for f in facts if f.id.startswith("loom/welcome-")]
    assert not [f for f in facts if f.id == welcome.first_wake_id()]


def test_an_existing_ask_outside_onboarding_makes_a_home_established(tmp_path):
    home = fresh_home(tmp_path)
    append(home, Fact(kind="wish", by="loom:aaaa", id="w-ask0000000000", data={
        "wish": "w-ask0000000000", "says": [], "from": "resident", "line": "Ship the parser?",
        "thread": "inbox", "parent": "w-missingparent"}))
    assert welcome.fresh_local(home, read_facts(home)) is None
    assert not welcome.first_wake_pending(home, read_facts(home))


def test_send_help_writes_nothing_and_an_intentional_short_reply_still_sends(ledger):  # noqa: F811
    home, seat = ledger
    before = [(f.kind, f.id) for f in read_facts(home)]
    assert any(f.kind == "lease" for f in read_facts(home))  # the fixture ledger --room below resolves to
    out = seat / "port/out"
    before_files = sorted(p.name for p in out.glob("*")) if out.is_dir() else []
    helped = command(home, seat, "send", "--help")
    assert "--re" in helped and "--chatter" in helped
    assert [(f.kind, f.id) for f in read_facts(home)] == before
    after_files = sorted(p.name for p in out.glob("*")) if out.is_dir() else []
    assert after_files == before_files == []

    letter = inject_letter(home.root, to="thread:work", body="Please check the parser.")
    sent = command(home, seat, "send", "--re", letter, "--to", "thread:other", "--chatter", "ok")
    assert sent
    files = sorted(out.glob("*.md"))
    assert len(files) == 1
    fm = parse_frontmatter(files[0].read_text())
    assert fm["body"].strip() == "ok" and fm["chatter"] == letter


def test_a_restart_between_the_page_welcome_and_the_first_wake_notice_writes_each_once(tmp_path, monkeypatch):
    monkeypatch.delenv("BRNRD_LOOM_PASS", raising=False)  # pass due and armed: the first wake is still the welcome
    home = fresh_home(tmp_path)
    set_value(home.root, "pass_hour", 0)
    # The tick that wrote the page welcome died before the first-wake notice; only that notice is missing.
    from brr.loom.runtime.loom import notice
    seeded = notice(home, read_facts(home), welcome.WELCOME_KIND, "channel:web/local",
                    welcome.welcome_text(home), "", channel="channel:web/local")
    assert seeded is True
    wel_id = welcome.welcome_id("channel:web/local")
    ids = {f.id for f in read_facts(home)}
    assert wel_id in ids and welcome.first_wake_id() not in ids
    assert welcome.first_wake_pending(home, read_facts(home))
    marker = tmp_path / "first-wake.json"
    bodies(home.root, f'''import json, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
owed = ctx.owed()
marker = Path({str(marker)!r})
if not marker.exists():
    ctx.handoff(marker, json.dumps([{{"id": l.id, "body": l.body}} for l in owed]))
for letter in owed:
    ctx.send("thread:inbox", note="read", re=letter.id)
''')
    loom = Loom(home.root)
    loom.start()
    try:
        wait_until(marker.exists, 20, loom.dump)
        first_wake = json.loads(marker.read_text())
        assert not any("A moment to look up." in row["body"] for row in first_wake), first_wake
        assert any(row["body"].startswith("welcome:") for row in first_wake), first_wake
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors
    facts = read_facts(home)
    welcomes = [f for f in page_letters(home) if f.id.startswith("loom/welcome-")]
    assert [f.id for f in welcomes] == [wel_id]
    notices = [f for f in facts if f.kind == "letter" and f.id == welcome.first_wake_id()]
    assert len(notices) == 1
    assert "already on the page" in notices[0].data["body"]
    assert "brnrd runtime send --help" in notices[0].data["body"]


def test_a_first_letter_on_another_connector_is_not_described_as_the_local_page(tmp_path):
    from brr.loom.runtime.connector import ingest
    home = fresh_home(tmp_path)
    set_value(home.root, "connectors", ["web=web", "mine=fake"])
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["web:local", "mine:ada"]\n')
    ingest(home, "mine", dict(id="m1", kind="letter", to="channel:mine/ada", **{"from": "mine:ada"},
                              body="Hello from chat", thread="inbox"), [])
    facts = read_facts(home)
    person = [f for f in facts if f.kind == "letter" and f.data.get("from") == "person:ada"]
    assert len(person) == 1 and person[0].data.get("place") == "channel:mine/ada"
    assert welcome.local_page(home) == "channel:web/local"
    assert welcome.fresh_local(home, facts) == ("channel:web/local", True, "channel:mine/ada")
    welcome.observe_welcome(home, facts, True)
    facts = read_facts(home)
    assert not [f for f in facts if f.id.startswith("loom/welcome-")]  # the reply to the letter is the greeting
    stored = [f for f in facts if f.kind == "letter" and f.id == welcome.first_wake_id()]
    assert len(stored) == 1
    body = stored[0].data["body"]
    assert "the person wrote first at channel:mine/ada, not on the local page (channel:web/local)" in body
    assert "wrote first on their local page" not in body
    assert "no separate welcome" in body


def test_established_compact_home_does_not_build_all_ids(ledger, monkeypatch):
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    home, _ = ledger
    rows = [Fact(kind='body.started', id='start:one', by='loom:aaaa',
                 data={'strand': 's-one', 'gen': 1})]
    calls = []
    original = welcome._ids
    monkeypatch.setattr(welcome, '_ids', lambda facts: (calls.append(True), original(facts))[1])
    facts = SharedFacts(RouterState.from_facts(rows))
    welcome.observe_welcome(home, facts, True)
    welcome.observe_welcome(home, facts, True)
    assert calls == []
    assert welcome.fresh_local(home, rows) is None
