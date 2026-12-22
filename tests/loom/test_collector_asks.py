"""A fuel collector's error reaches the person as an ask, through the tick."""
import json
import time

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import collectors
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.loom import tick_once
from brr.loom.runtime.router import Router
from brr.loom.runtime.wishes import wishes
from test_wishes import command, ledger  # noqa: F401  (ledger is a fixture)


@pytest.fixture
def home(ledger):
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    collectors._SEEN.clear()
    for gen, shell in enumerate(("grok", "claude", "codex", "vibe"), start=1):
        ran(home, shell, gen=gen)
    yield home, seat
    collectors._SEEN.clear()


@pytest.fixture
def fresh(ledger):
    """A brand-new home whose person has a direct chat; only the ledger fixture's lease, shell fake."""
    home, seat = ledger
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    collectors._SEEN.clear()
    yield home
    collectors._SEEN.clear()


def ran(home, shell, *, gen=1):
    """Record a past body without leaving a lease the tick can start."""
    seat = {"thread": "other", "strand": f"s-aaaa-{shell}", "gen": gen, "install": "aaaa"}
    append(home, Fact(kind="lease", by="loom:aaaa", id=f"lease:{shell}:{gen}", data={
        **seat, "router_gen": 1, "shell": shell, "core": "", "repos": [],
    }))
    append(home, Fact(kind="released", by="loom:aaaa", id=f"released:other:{gen}", data={
        **seat, "why": "body ended",
    }))


_LAST = [0.0]


def _now():
    """A refresh's ``at`` is the wall clock, as usage._refresh writes it, and never repeats."""
    _LAST[0] = max(time.time(), _LAST[0] + 0.001)
    return _LAST[0]


def reads(home, shell, error=None, windows=()):
    """What a usage refresh writes, then one tick reads it."""
    path = home.root / "loom/usage" / f"{shell}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"at": _now(), "windows": [{"name": n, "left_pct": 50, "resets_at": None} for n in windows]}
    if error:
        payload["error"] = error
    path.write_text(json.dumps(payload) + "\n")
    tick_once(home, {}, "fake", "haiku", router=Router(home))


def asks(home, shell="grok"):
    return sorted((w for w in wishes(read_facts(home)).values()
                   if w.line.startswith(f"fuel: the {shell} collector")), key=lambda w: w.born)


def mails(home, ident):
    return [f for f in read_facts(home) if f.kind == "letter" and ident in (f.data.get("links") or ())]


def test_an_error_held_two_readings_is_one_ask_mailed_with_its_fix(home):
    home, _seat = home
    reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    assert asks(home) == []  # one reading is a blip
    reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    ask, = asks(home)
    assert ask.open and ask.sender == "resident" and ask.thread == "inbox"
    assert "HTTP 401" in ask.line and "grok login" in ask.line
    parent = wishes(read_facts(home))[ask.parent]
    assert parent.line == collectors.FUEL_WISH and parent.sender == "resident"
    mail, = mails(home, ask.id)
    assert mail.data["to"] == "channel:mine/42" and mail.data["from"] == "loom"
    assert f"ask {ask.id} from thread:inbox: " in mail.data["body"]
    assert f"answer &{ask.id}" in mail.data["body"]
    # The same error, read again and again, files nothing more.
    reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    assert [a.id for a in asks(home)] == [ask.id] and len(mails(home, ask.id)) == 1
    # His reply to the mail, bound by the connector's receipt, answers the ask.
    from brr.loom.runtime.connector import ingest
    append(home, Fact(kind="speech.part", by="loom:aaaa", id="part:42:9", data={
        "key": mail.data["id"], "channel": "channel:mine/42", "receipt": {"message_id": "42:9"}}))
    ingest(home, "mine", dict(id="r1", kind="letter", to="channel:mine/42", **{"from": "mine:42"},
                              re="42:9", body="logged in again"), [])
    assert asks(home)[0].state == "answered"
    # It waits on him, not on the loom: the inbox relays to the person.
    from brr.loom.runtime.asks import asks as board
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.wishes import waits_on
    assert waits_on(wishes(read_facts(home)), main_snapshot(home)).get(ask.id) is None  # answered: no wait
    # Weeks later, after a clean reading, the same error is a new fault: a second ask, a second mail.
    reads(home, "grok", windows=["week"])
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    first, second = asks(home)
    assert first.id == ask.id and second.open and second.line == ask.line
    assert len(mails(home, second.id)) == 1
    facts = read_facts(home)
    assert waits_on(wishes(facts), main_snapshot(home))[second.id] == "operator"
    yours = board(facts, main_snapshot(home), install="aaaa").split("yours\n")[1].split("\nunanswered")[0]
    assert any(second.id in row and row.endswith("their word moves: operator") for row in yours.splitlines())


def test_a_clean_reading_ends_the_ask_and_the_error_back_asks_again(home):
    home, _seat = home
    for _ in range(2):
        reads(home, "claude", "no quota buckets parsed from /usage screen")
    first, = asks(home, "claude")
    assert "/login" in first.line
    # No windows and no error is an unknown gauge, not a cure.
    reads(home, "claude")
    assert asks(home, "claude")[0].open
    reads(home, "claude", windows=["session"])
    first, = asks(home, "claude")
    assert first.state == "dropped" and first.verdict["ref"].startswith(collectors.MOOT)
    for _ in range(2):
        reads(home, "claude", "no quota buckets parsed from /usage screen")
    old, again = asks(home, "claude")
    assert old.id == first.id and again.open and again.line == first.line


def test_a_different_error_ends_the_old_ask_and_files_a_fresh_one(home):
    home, _seat = home
    for _ in range(2):
        reads(home, "codex", "token expired")
    old, = asks(home, "codex")
    for _ in range(2):
        reads(home, "codex", "account unreachable")
    old, new = asks(home, "codex")
    assert old.state == "dropped" and new.open and "account unreachable" in new.line
    assert "codex login" in new.line
    # Another collector's asks are its own, under the same standing wish.
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    grok, = asks(home, "grok")
    assert grok.parent == new.parent and asks(home, "codex")[1].open


def test_grok_billing_request_failure_stays_on_fuel_display_without_an_ask(home):
    from brr.loom.runtime import usage

    home, _seat = home
    for _ in range(2):
        reads(home, "grok", "grok billing request failed")
    assert usage.reading(home, "grok")["error"] == "grok billing request failed"
    assert asks(home) == []

    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    auth_ask, = asks(home)
    assert auth_ask.open

    for _ in range(2):
        reads(home, "grok", "grok billing request failed")
    old, = asks(home)
    assert old.id == auth_ask.id and old.state == "dropped"
    assert len(mails(home, old.id)) == 1


def test_an_expired_stored_grok_key_is_not_a_login_ask(home):
    # 2026-12-10: grok drained, nothing ran on it, its stored key passed expiry, and the loom
    # asked him to log in three days running while he was logged in all along.
    from brr.grok_usage import LOCAL_KEY_EXPIRED
    from brr.loom.runtime import usage

    home, _seat = home
    for _ in range(3):
        reads(home, "grok", LOCAL_KEY_EXPIRED)
    assert usage.reading(home, "grok")["error"] == LOCAL_KEY_EXPIRED
    assert asks(home) == []


def test_vibe_unmetered_shows_on_the_fuel_line_and_files_no_ask(home):
    """The real script's reading is the fuel line's word, and the ask path ends the old failure."""
    from pathlib import Path

    from brr.loom.runtime import usage
    from brr.loom.runtime.snapshot import _fuel

    home, _seat = home
    old = "vibe account quota unavailable; session journals contain token totals only"
    for _ in range(2):
        reads(home, "vibe", old)
    ask, = asks(home, "vibe")
    assert ask.open and "fails" in ask.line
    script = Path(usage.__file__).resolve().parent / "bodies/vibe/usage"
    assert 'state="unmetered"' in script.read_text()
    usage._refresh(home.root / "loom/usage/vibe.json", script)
    assert usage.shell_fuels(home)["vibe"] == "no usage readout"
    assert "vibe no usage readout" in usage.fuels(home, "vibe")
    result = usage.reading(home, "vibe")
    assert result["windows"] == [] and result["state"] == "unmetered"
    assert "quota API" in result["reason"] and "browser session" in result["reason"]
    assert "error" not in result
    for _ in range(2):
        tick_once(home, {}, "fake", "haiku", router=Router(home))
    found = asks(home, "vibe")
    assert [a.id for a in found] == [ask.id]
    assert found[0].state == "dropped"
    assert found[0].verdict["ref"] == collectors.MOOT + "is unmetered"
    row = next(r for r in _fuel(home, {}, 10) if r["shell"] == "vibe")
    assert row["state"] == "unmetered" and row["gauges"] == [] and "error" not in row
    assert row["reason"] == result["reason"]
    # The same fault after the known state is new: the clean marker was written.
    for _ in range(2):
        reads(home, "vibe", old)
    again = [a for a in asks(home, "vibe") if a.open]
    assert len(again) == 1 and again[0].id != ask.id and again[0].line == ask.line


def test_an_ask_the_person_dropped_is_not_filed_again_while_the_error_holds(home):
    home, _seat = home
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    ask, = asks(home)
    append(home, Fact(kind="wish.verdict", by="person:ada", id="wish.verdict:mine", data={
        "wish": ask.id, "as": "dropped", "evidence": "word", "ref": "later"}))
    for _ in range(3):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    assert [a.id for a in asks(home)] == [ask.id]
    # A clean reading in between makes it a new fault.
    reads(home, "grok", windows=["week"])
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    old, new = asks(home)
    assert old.id == ask.id and new.open and new.line == ask.line


def test_a_collector_for_an_engine_never_run_here_stays_on_the_board(fresh):
    """The rehearsal's case: a fresh home, this Mac's grok key failing, no grok body ever leased."""
    home = fresh
    assert usage_shells(home) >= {"grok", "claude"}
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    ask, = asks(home)
    assert ask.open  # in the ledger and on the board
    assert mails(home, ask.id) == []
    assert not [f for f in read_facts(home) if f.kind == "letter" and f.data.get("to") == "channel:mine/42"]
    # Positive control: the engine that does run bodies here reaches the person, through the same tick.
    ran(home, "claude")
    for _ in range(2):
        reads(home, "claude", "no quota buckets parsed from /usage screen")
    mine, = asks(home, "claude")
    mail, = mails(home, mine.id)
    assert mail.data["to"] == "channel:mine/42"


def test_an_engine_the_person_named_reaches_them_before_any_body_ran(fresh):
    home = fresh
    (home.root / "loom/preferences.toml").write_text('bodies.order = ["claude", "codex", "grok"]\n')
    for _ in range(2):
        reads(home, "grok", "grok billing HTTP 401; no authentication refresh attempted")
    quiet, = asks(home)
    assert mails(home, quiet.id) == []  # setup writes every ranked shell to bodies.order
    (home.root / "loom/preferences.toml").write_text('spend.burn = ["grok"]\n')
    reads(home, "codex", windows=["week"])
    for _ in range(2):
        reads(home, "codex", "token expired")
    assert mails(home, asks(home, "codex")[0].id) == []
    (home.root / "loom/preferences.toml").write_text('model.default = "codex/gpt-5"\n')
    for _ in range(2):
        reads(home, "codex", "account unreachable")
    named = next(a for a in asks(home, "codex") if a.open)
    assert len(mails(home, named.id)) == 1


def usage_shells(home):
    from brr.loom.runtime import usage
    return set(usage.shells(home))


def test_unchanged_compact_collectors_reuse_wish_family_and_see_refresh(home, monkeypatch):
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.wishviews import WishState
    from brr.loom.runtime import wishes as wishmod
    home, _ = home
    path = home.root / 'loom/usage/claude.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {'at': _now(), 'windows': [{'name': 'week', 'left_pct': 50}]}
    path.write_text(json.dumps(payload))
    rows = read_facts(home)
    facts = SharedFacts(RouterState.from_facts(rows), wishes=WishState().ingest(rows).found)
    called = []
    original = wishmod.told
    monkeypatch.setattr(wishmod, 'told', lambda rows: (called.append(True), original(rows))[1])
    collectors.observe_collectors(home, facts, True)
    called.clear()
    collectors.observe_collectors(home, facts, True)
    assert called == []
    # File refreshes are still consumed even when the wish projection is unchanged.
    payload['at'] = _now()
    path.write_text(json.dumps(payload))
    collectors.observe_collectors(home, facts, True)
    assert collectors._last_clean(home, 'claude') == payload['at']
