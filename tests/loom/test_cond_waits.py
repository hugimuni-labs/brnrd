"""cond: waits: the tick's sweeps as conditions, each firing told once, to its seat or to a cond: park."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import conditions, waits
from brr.loom.runtime.config import set_value
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.loom import notice, notice_id
from test_wishes import command, heard, ledger, view  # noqa: F401  (ledger is a fixture)


def later(**span):
    return datetime.now(timezone.utc) + timedelta(**span)


def told(home, now=None):
    """One evaluation; the letters it wrote."""
    facts = read_facts(home)
    before = {f.id for f in facts}
    conditions.observe_conditions(home, facts, True, now, force=True)
    return [f for f in read_facts(home) if f.kind == "letter" and f.id not in before]


def elsewhere(home, seat, line):
    """A wish on thread:other, which no seat holds."""
    letter = inject_letter(home.root, to="thread:other", body="Please: " + line)
    return command(home, seat, "wish", "new", "--line", line, "--say", letter, "--thread", "other")


def subscribe(home, seat, on="cond:all"):
    """The inbox's standing park: work's seat parks a wish on every condition."""
    ident = heard(home, seat, "Tend the house")
    command(home, seat, "wish", ident, "--read", "waiting: the house", "--wait", on)
    return ident


def test_a_cond_park_stands_and_names_its_conditions(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Tend")
    with pytest.raises(ValueError, match="expected all or a comma list"):
        waits.canonical("cond:sometimes", later())
    assert waits.canonical("cond:wish-stale, ask-moot", later()) == "cond:ask-moot,wish-stale"
    assert waits.canonical("cond:all", later()) == "cond:" + ",".join(sorted(conditions.NAMES))
    from test_wake import cli
    parked = cli(["wish", ident, "--room", str(seat), "--read", "waiting: the house", "--wait", "cond:all"])
    assert parked.returncode == 0, parked.stderr
    wait = view(home, ident).reads[-1]["wait"]
    assert "until" not in wait and "turn" not in wait, "a subscription has no deadline and no turn"
    assert "parked: wakes thread:work on each firing of cond:ask-moot," in parked.stderr
    from brr.loom.runtime.wishes import told as found_of
    facts = read_facts(home)
    found = found_of(facts)
    [(wish, read)] = [row for row in waits.live(found) if row[0].id == ident]
    assert waits.outcome(wish, read, facts, found, {}, later(days=400)) is None, "it never resolves itself"


def test_a_moot_ask_wakes_the_seat_that_holds_its_thread_once(ledger):
    home, seat = ledger
    root = heard(home, seat, "Decide")
    ask = command(home, seat, "ask", "Which name?", "--for", root)
    assert told(home) == []
    command(home, seat, "wish", root, "--drop", "decided without it")
    [letter] = told(home)
    assert letter.id == notice_id("cond", f"ask-moot|{ask}|dropped")
    assert letter.data["to"] == "thread:work", "the seat holds work: no park needed"
    assert f"ask-moot: {ask}" in letter.data["body"] and f"{root}, which is dropped" in letter.data["body"]
    assert f"Your question {ask} is still open." in letter.data["body"]
    assert f"wish {ask} --parent <wish-id>" in letter.data["body"]
    assert "--drop" not in letter.data["body"]
    assert told(home) == [], "the id derives from the firing: one letter"


def test_a_stale_wish_on_an_unheld_thread_waits_for_a_park_then_goes_to_it(ledger):
    home, seat = ledger
    stale = elsewhere(home, seat, "Forgotten")
    assert told(home, now=later(days=6)) == []
    assert told(home, now=later(days=8)) == [], "nobody holds other and nobody parks: not told yet"
    subscribe(home, seat, "cond:wish-stale")
    [letter] = [f for f in told(home, now=later(days=8))]
    assert letter.data["to"] == "thread:work", "the parker's thread, not the wish's"
    assert f"wish-stale: {stale}" in letter.data["body"] and "no left yet" in letter.data["body"]
    assert told(home, now=later(days=9)) == []
    command(home, seat, "wish", stale, "--left", "find out who wanted it")
    assert told(home, now=later(days=1)) == [], "touched: a new week starts"
    [again] = told(home, now=later(days=8))
    assert "last left: find out who wanted it" in again.data["body"], "stale again is a new episode"


def test_a_parked_or_asked_or_delivered_wish_is_never_stale(ledger):
    home, seat = ledger
    subscribe(home, seat)
    parked = elsewhere(home, seat, "Parked")
    command(home, seat, "wish", parked, "--read", "waiting: CI", "--wait", "at:+30d")
    root = elsewhere(home, seat, "Delivered")
    command(home, seat, "wish", root, "--result", "url:https://example.com/1", "--line", "Done", "--deliver")
    letters = told(home, now=later(days=8))
    bodies = "\n".join(f.data["body"] for f in letters)
    assert parked not in bodies and root not in bodies


def test_an_unread_signal_goes_to_the_park_and_a_settled_one_never(ledger):
    home, seat = ledger
    subscribe(home, seat, "cond:signal-unread")
    facts = read_facts(home)
    notice(home, facts, "mirror", "push failed", "mirror: push to origin failed twice", "fix the remote",
           thread="other")
    ident = notice_id("mirror", "push failed")
    notice(home, read_facts(home), "seen", "passive", "cleared", "nothing", thread="other", passive=True)
    assert told(home, now=later(hours=23)) == []
    [letter] = told(home, now=later(hours=25))
    assert letter.data["to"] == "thread:work"
    assert f"signal-unread: {ident} to thread:other" in letter.data["body"]
    assert "mirror: push to origin failed twice" in letter.data["body"]
    assert told(home, now=later(hours=48)) == [], "its own notice is no new signal"


def test_a_kept_room_whose_pr_merged_is_told(ledger):
    home, seat = ledger
    subscribe(home, seat, "cond:room-kept")
    from brr.loom.runtime.reap import KEPT
    path = home.root / KEPT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kept": {"s-aaaa-test": "leftovers in brnrd: 2 commits, 0 edits"}, "told": []}))
    assert told(home) == [], "no merge yet"
    append(home, Fact(kind="pr.merged", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 31, "head": "loom/work", "merge_commit": "feedface00"}))
    [letter] = told(home)
    assert "room-kept: s-aaaa-test (thread:work) is kept for leftovers in brnrd" in letter.data["body"]
    assert "brnrd#31 merged as feedface" in letter.data["body"]
    assert "reap s-aaaa-test --force" in letter.data["body"]
    path.write_text(json.dumps({"kept": {"s-aaaa-test": "loose files: notes.txt"}, "told": []}))
    assert told(home) == [], "loose files are not in any pull request"


def _local(hour, minute=0, days=0):
    """A local clock time ``days`` ahead, on the machine's zone, as the pass reads it."""
    zone = datetime.now().astimezone()
    day = zone.date() + timedelta(days=days)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone.tzinfo)


def _utc(hour, minute=0, days=0):
    return _local(hour, minute, days).astimezone(timezone.utc)


def _arm_pass(monkeypatch):
    """The suite holds the pass off. These tests are the ones that drive it."""
    monkeypatch.delenv("BRNRD_LOOM_PASS", raising=False)


def _home_body(home, gen, at, *, running=False):
    strand = "s-aaaa-inbox"
    append(home, Fact(kind="lease", at=at.isoformat(), by="loom:aaaa", data={
        "thread": "inbox", "strand": strand, "gen": gen,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    append(home, Fact(kind="body.started", at=at.isoformat(), by="loom:aaaa", data={
        "strand": strand, "gen": gen, "pid": 123, "shell": "fake",
        "core": "fake", "readme": "", "lstart": "",
    }))
    if not running:
        _home_exit(home, gen, at)


def _home_exit(home, gen, at):
    append(home, Fact(kind="body.exited", at=at.isoformat(), by="loom:aaaa",
                      data={"strand": "s-aaaa-inbox", "gen": gen, "code": 0}))


def _fuel(monkeypatch, now, left):
    reset = (now + timedelta(days=3)).isoformat()
    reading = {"windows": [{"name": "week", "left_pct": left, "resets_at": reset}]}
    monkeypatch.setattr("brr.loom.runtime.usage.reading", lambda *args, **kwargs: reading)


def test_quiet_pass_fires_once_per_home_body_start(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    start = _utc(10)
    _fuel(monkeypatch, start, 90)
    append(home, Fact(kind="letter", id="p-test/quiet", by="person:p-test",
                      at=(start - timedelta(hours=1)).isoformat(),
                      data={"id": "p-test/quiet", "from": "p-test", "to": "thread:inbox", "body": "Hello"}))
    _home_body(home, 1, start)
    due = start + timedelta(hours=4)
    assert conditions.next_pass(home, read_facts(home), start) == due
    assert told(home, due - timedelta(seconds=1)) == []
    [first] = told(home, due)
    assert first.data["to"] == "thread:inbox"
    assert first.data["body"].startswith(
        "It has been quiet for 4h. Last person letter: 5h ago. Last home body ended: 4h ago."
    )
    assert told(home, due + timedelta(minutes=1)) == []
    assert conditions.next_pass(home, read_facts(home), due) > due, "only a daily pass is left"
    restart = due + timedelta(minutes=2)
    _home_body(home, 2, restart)
    [second] = told(home, restart + timedelta(hours=4))
    assert second.id != first.id


def test_quiet_pass_waits_until_four_hours_after_home_exit(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    start = _utc(10)
    ended = start + timedelta(hours=5)
    due = ended + timedelta(hours=4)
    _fuel(monkeypatch, start, 90)
    _home_body(home, 1, start, running=True)

    assert told(home, ended) == []
    assert conditions.next_pass(home, read_facts(home), ended) == due
    _home_exit(home, 1, ended)
    assert told(home, due - timedelta(seconds=1)) == []
    [notice] = told(home, due)
    assert notice.data["to"] == "thread:inbox"
    assert told(home, due + timedelta(minutes=1)) == []


def test_a_missing_week_reading_leaves_only_the_daily_pass(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    start = _utc(10)
    _home_body(home, 1, start)
    for value in (None, {"windows": []}):
        monkeypatch.setattr("brr.loom.runtime.usage.reading", lambda *args, **kwargs: value)
        assert told(home, start + timedelta(minutes=1)) == []

    def behind(home, shell, *, cached_only=False):
        if not cached_only:
            return None
        return {"windows": [{"name": "week", "left_pct": 10,
                             "resets_at": (start + timedelta(days=3)).isoformat()}]}

    monkeypatch.setattr("brr.loom.runtime.usage.reading", behind)
    due = start + timedelta(hours=24)
    assert told(home, due - timedelta(seconds=1)) == []
    [notice] = told(home, due)
    assert notice.data["to"] == "thread:inbox"
    assert told(home, due + timedelta(minutes=1)) == []


def _wrote(home, at, sender="person:p-test", to="thread:inbox"):
    ident = f"p-test/{at:%m%d%H%M}-{sender[:4]}-{to[7:]}"
    append(home, Fact(kind="letter", id=ident, by=sender, at=at.isoformat(),
                      data={"id": ident, "from": sender, "to": to, "body": "Hello"}))


def _pass_id(day):
    return notice_id("cond", f"pass-due|{day.isoformat()}")


def test_the_daily_pass_comes_an_hour_before_the_usual_session_start(ledger, monkeypatch):
    """Learned from the person's own letters: evenings past midnight, strands and other threads do not move it."""
    from brr.loom.runtime.loom import _next_wake
    from brr.loom.runtime.project import fold

    _arm_pass(monkeypatch)
    home, _ = ledger
    _fuel(monkeypatch, _utc(12), 10)
    for back, minute in ((1, 20), (2, 30), (3, 40), (4, 30), (5, 30)):
        _wrote(home, _utc(14, minute, days=-back))
        _wrote(home, _utc(21, days=-back))
        _wrote(home, _utc(0, 40, days=1 - back))
        _wrote(home, _utc(5, days=-back), sender="s-aaaa-other")
        _wrote(home, _utc(6, days=-back), sender="loom")
        _wrote(home, _utc(7, days=-back), to="thread:other")
    for back in range(20, 40):
        _wrote(home, _utc(9, days=-back))
    _home_body(home, 1, _utc(1))
    facts = read_facts(home)
    due = _utc(13, 30)
    assert conditions.next_pass(home, facts, _utc(2)) == due
    assert told(home, due - timedelta(seconds=1)) == []
    [letter] = told(home, due)
    assert letter.id == _pass_id(_local(13).date())
    _home_body(home, 2, _utc(15))
    assert told(home, _utc(23, 59)) == [], "one for the local date"
    facts = read_facts(home)
    wake = conditions.next_pass(home, facts, datetime.now(timezone.utc))
    assert wake == _utc(13, 30, days=1)
    assert f"{wake:%H:%MZ}" in _next_wake(home, facts, fold(facts), "inbox")
    [again] = told(home, wake)
    assert again.id != letter.id


def test_session_starts_around_midnight_are_one_usual_time(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    for back, hour, minute in ((2, 23, 50), (4, 0, 10), (6, 0, 20), (8, 23, 40), (10, 0, 10)):
        _wrote(home, _utc(hour, minute, days=-back))
    _home_body(home, 1, _utc(1))
    assert conditions.next_pass(home, read_facts(home), _utc(2)) == _utc(23, 10)


def test_todays_first_letters_do_not_make_a_pass_due_on_a_new_home(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    _fuel(monkeypatch, _utc(9), 10)
    _wrote(home, _utc(9))
    _home_body(home, 1, _utc(9, 5))
    assert told(home, _utc(9, 10)) == []
    assert conditions.next_pass(home, read_facts(home), _utc(9, 10)) == _utc(9, 5) + timedelta(hours=24)
    assert conditions.next_pass(home, read_facts(home), _utc(0, 1, days=1)) == _utc(8, days=1)


def test_with_nothing_learned_the_pass_comes_a_day_after_the_last_one(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    now = datetime.now(timezone.utc)
    _fuel(monkeypatch, now, 10)
    rest = now - timedelta(hours=30)
    _home_body(home, 1, rest)
    assert told(home, rest + timedelta(hours=24, seconds=-1)) == []
    [first] = told(home, now)
    _home_body(home, 2, now + timedelta(hours=3))
    due = datetime.fromisoformat(first.at) + timedelta(hours=24)
    assert conditions.next_pass(home, read_facts(home), now + timedelta(hours=4)) == due, "the pass, not the rest"
    assert told(home, due - timedelta(seconds=1)) == []
    [second] = told(home, due)
    assert second.id != first.id


@pytest.mark.parametrize("left", [10, 90], ids=["behind", "ahead"])
def test_a_home_that_never_goes_quiet_still_gets_its_daily_pass(ledger, monkeypatch, left):
    """The minimum holds whatever the pace, also while one body runs for days."""
    _arm_pass(monkeypatch)
    home, _ = ledger
    _fuel(monkeypatch, _utc(12), left)
    for back in (1, 2, 3):
        _wrote(home, _utc(10, days=-back))
    _home_body(home, 1, _utc(1, days=-1), running=True)
    seen = []
    for day in range(3):
        for hour in range(24):
            seen += [(day, hour) for _ in told(home, _utc(hour, days=day))]
    assert seen == [(0, 9), (1, 9), (2, 9)]


def test_a_quiet_pass_just_before_the_daily_one_stands_for_it(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _ = ledger
    now = datetime.now(timezone.utc)
    _fuel(monkeypatch, now, 90)
    session = now.astimezone() + timedelta(minutes=90)  # the daily pass would come in 30 minutes
    for back in (2, 3, 4):
        _wrote(home, session - timedelta(days=back))
    _home_body(home, 1, now - timedelta(hours=5))
    [quiet] = told(home, now)
    assert quiet.id not in {_pass_id(now.astimezone().date() + timedelta(days=d)) for d in (0, 1)}
    assert told(home, now + timedelta(minutes=31)) == []


def test_the_learned_hour_keeps_its_local_time_across_a_clock_change(ledger, monkeypatch):
    import time

    _arm_pass(monkeypatch)
    home, _ = ledger
    monkeypatch.setenv("TZ", "Europe/Paris")
    time.tzset()
    try:
        # Paris goes from UTC+1 to UTC+2 on 2027-03-28 at 01:00Z.
        def utc(day, hour, minute=0):
            return datetime(2027, 3, day, hour, minute, tzinfo=timezone.utc)

        _fuel(monkeypatch, utc(27, 0), 10)
        for day in (24, 25, 26):
            _wrote(home, utc(day, 8))  # 09:00 in Paris
        _home_body(home, 1, utc(26, 20))
        assert conditions.next_pass(home, read_facts(home), utc(27, 0)) == utc(27, 7)
        assert len(told(home, utc(27, 7))) == 1
        assert conditions.next_pass(home, read_facts(home), utc(27, 12)) == utc(28, 6), "08:00 in Paris still"
        assert told(home, utc(28, 5, 59)) == []
        assert len(told(home, utc(28, 6))) == 1
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_morning_pass_fires_once_at_or_after_the_hour_to_the_home_thread(ledger, monkeypatch):
    """At the hour, to inbox, with pace and at most three candidates; not before, not twice, again tomorrow."""
    _arm_pass(monkeypatch)
    home, seat = ledger
    set_value(home.root, "pass_hour", 8)
    monkeypatch.setattr("brr.loom.runtime.loom._turn_pace",
                        lambda *args: (lambda thread: "week 90% left, 40% of it to go"))
    monkeypatch.setattr("brr.loom.runtime.idle.candidates",
                        lambda *args, **kwargs: ["move one", "move two", "move three", "move four"])
    subscribe(home, seat, "cond:all")
    assert told(home, _utc(7, 59)) == [], "before the hour, a park does not make it due"
    day = _local(8).date().isoformat()
    [letter] = told(home, _utc(8, 0))
    assert letter.data["to"] == "thread:inbox", "the home thread, not the parker's"
    body = letter.data["body"]
    assert letter.id == notice_id("cond", f"pass-due|{day}")
    assert body.startswith("A quiet moment. Last person letter:")
    assert "week 90% left, 40% of it to go.\nA moment to look up." in body
    assert "Is there a move from here I would sign?" in body
    assert "If there is not, one line saying what the route waits on is a whole answer." in body
    assert "Things in reach, not a list to work through:" in body
    assert "move one" in body and "move two" in body and "move three" in body
    assert "move four" not in body
    assert told(home, _utc(23, 30)) == [], "one notice for the local date"
    tomorrow = _local(8, days=1).date().isoformat()
    [again] = told(home, _utc(8, days=1))
    assert again.id == notice_id("cond", f"pass-due|{tomorrow}")


def test_a_late_first_tick_fires_for_today_and_a_missed_day_is_not_made_up(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _seat = ledger
    set_value(home.root, "pass_hour", 8)
    today = _local(15).date().isoformat()
    [letter] = told(home, _utc(15))
    assert letter.data["to"] == "thread:inbox"
    assert letter.id == notice_id("cond", f"pass-due|{today}")
    missed = _local(9, days=1).date().isoformat()
    later = _local(9, days=2).date().isoformat()
    [again] = told(home, _utc(9, days=2))
    assert again.id == notice_id("cond", f"pass-due|{later}")
    assert notice_id("cond", f"pass-due|{missed}") not in {f.id for f in read_facts(home)}
    assert told(home, _utc(12, days=2)) == []


def test_a_zero_share_sends_no_pass_and_any_share_above_still_fires(ledger, monkeypatch):
    """Share 0 on the home shell is no morning pass. Share 50 still fires, with no pace line when behind."""
    _arm_pass(monkeypatch)
    home, _seat = ledger
    set_value(home.root, "pass_hour", 8)
    now = datetime.now(timezone.utc).timestamp()
    reset = datetime.fromtimestamp(now + 0.24 * 7 * 86400, timezone.utc).isoformat()
    behind = {"at": now, "windows": [{"name": "week", "left_pct": 33, "resets_at": reset}]}
    monkeypatch.setattr("brr.loom.runtime.usage.reading", lambda *args, **kwargs: behind)
    set_value(home.root, "body", "claude")
    set_value(home.root, "initiative_share_claude", 0)
    assert told(home, _utc(8)) == []
    set_value(home.root, "initiative_share_claude", 50)
    [letter] = told(home, _utc(8))
    assert letter.data["to"] == "thread:inbox"
    assert not any(line.startswith("week ") for line in letter.data["body"].splitlines())


def test_both_pass_modes_off_send_nothing(ledger, monkeypatch):
    _arm_pass(monkeypatch)
    home, _seat = ledger
    set_value(home.root, "pass_hour", 8)
    [letter] = told(home, _utc(10))
    assert letter.data["to"] == "thread:inbox", "the same clock reaches the writer while the hour is on"
    set_value(home.root, "pass_hour", "off")
    set_value(home.root, "pass_quiet_hours", "off")
    assert conditions.next_pass(home, read_facts(home), _utc(10, days=1)) is None
    assert told(home, _utc(10, days=1)) == []
    assert told(home, _utc(23, days=1)) == []


@pytest.mark.parametrize("fixed_hour", [True, False], ids=["fixed", "quiet"])
def test_the_pass_notice_wakes_the_home_thread(tmp_path, monkeypatch, fixed_hour):
    """The letter is the wake: route starts the home thread, the same path as any owed notice."""
    from _step import Loom, kill_bodies, wait_until, write_thread
    from test_lifecycle import bodies
    root = tmp_path / "home"
    write_thread(root, "inbox", "Home", "home", wait="0")
    if fixed_hour:
        set_value(root, "pass_hour", 0)
        _arm_pass(monkeypatch)
    else:
        set_value(root, "pass_quiet_hours", 1 / 3600)
        _fuel(monkeypatch, datetime.now(timezone.utc), 90)
        monkeypatch.setattr(conditions, "EVERY", 0)
        inject_letter(root, to="thread:inbox", body="Start the first body.")
    woken = root / "woken"
    bodies(root, f'''import sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
for letter in ctx.owed():
    if letter.id.startswith("loom/cond-"):
        ctx.handoff({str(woken)!r}, ctx.wake())
    ctx.send("thread:inbox", note="the pass", re=letter.id)
''')
    loom = Loom(root)
    loom.start()
    try:
        if not fixed_hour:
            from brr.loom.runtime.ledger import kind_facts
            wait_until(lambda: kind_facts(loom.facts(), "body.exited"), 20, loom.dump)
            [start] = kind_facts(loom.facts(), "body.started")
            quiet_id = notice_id("cond", f"pass-due|quiet|{start.id}")
            _arm_pass(monkeypatch)
        wait_until(woken.exists, 20, loom.dump)
        text = woken.read_text()
        assert ("\nA quiet moment." if fixed_hour else "\nIt has been quiet for ") in text
        assert "Is there a move from here I would sign?" in text
        if not fixed_hour:
            assert any(row.id == quiet_id for row in loom.facts())
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors


def test_the_inbox_parks_once_and_the_loom_wakes_it_with_the_fact(tmp_path, monkeypatch):
    """Through the jack: the body parks on cond:all and stops; a moot ask starts it with the fact."""
    from brr.loom.runtime.project import holder
    from brr.loom.runtime.selfrepo import init_self
    from _step import Loom, kill_bodies, wait_until, write_thread
    from test_lifecycle import bodies

    monkeypatch.setattr(conditions, "EVERY", 0)
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "work", "Work", "parker", wait="0")
    bodies(root, f'''import json, subprocess, sys
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
from brr.loom.runtime.home import atomic_write
ctx = Ctx(Path(sys.argv[1]))
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args[:1], "--room", str(ctx.room), *args[1:]],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
for letter in ctx.owed():
    if letter.body == "tend the house":
        tend = verb("wish", "new", "--line", "Tend the house", "--say", letter.id)
        root = verb("wish", "new", "--line", "Name it", "--say", letter.id)
        ask = verb("ask", "Which name?", "--for", root)
        verb("wish", tend, "--read", "waiting: the house", "--wait", "cond:all")
        atomic_write(Path({str(root / "parked")!r}), json.dumps({{"root": root, "ask": ask}}))
    else:
        atomic_write(Path({str(root / "woken")!r}), json.dumps({{"id": letter.id, "body": letter.body}}))
    ctx.send("thread:work", note="read", re=letter.id)
''')
    inject_letter(root, to="thread:work", body="tend the house")
    loom = Loom(root)
    loom.start()
    try:
        wait_until((root / "parked").exists, 20, loom.dump)
        wait_until(lambda: holder(loom.facts(), "work") is None, 20, loom.dump)
        assert not (root / "woken").exists(), "a standing park wakes nobody on its own"
        made = json.loads((root / "parked").read_text())
        from test_wake import cli
        dropped = cli(["wish", made["root"], "--home", str(root), "--drop", "named it myself"])
        assert dropped.returncode == 0, dropped.stderr
        wait_until((root / "woken").exists, 20, loom.dump)
        woken = json.loads((root / "woken").read_text())
        assert woken["id"].startswith("loom/cond-")
        assert f"ask-moot: {made['ask']}" in woken["body"] and "which is dropped" in woken["body"]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors


def test_a_running_home_body_reads_its_pass_as_an_interval_that_does_not_move(ledger, monkeypatch):
    """The quiet pass counts from the body's rest: a clock time would change at every boundary."""
    from brr.loom.runtime.loom import _next_wake
    from brr.loom.runtime.project import fold

    _arm_pass(monkeypatch)
    home, _ = ledger
    start = datetime.now(timezone.utc) - timedelta(minutes=30)
    _fuel(monkeypatch, start, 90)
    _home_body(home, 1, start, running=True)
    facts = read_facts(home)
    assert conditions.pass_after_rest(home, facts, start) == timedelta(hours=4)
    line = _next_wake(home, facts, fold(facts), "inbox")
    assert line == "the pass in inbox, 4h after its body rests, or the next letter"
    assert _next_wake(home, facts, fold(facts), "inbox") == line
    # At rest the pass has an instant again.
    ended = datetime.now(timezone.utc)
    _home_exit(home, 1, ended)
    facts = read_facts(home)
    assert conditions.pass_after_rest(home, facts, ended) is None
    assert "(pass in inbox, " in _next_wake(home, facts, fold(facts), "inbox")


def test_a_quiet_stop_names_the_fixed_pass_that_will_wake_the_resident(ledger, monkeypatch):
    from brr.loom.runtime import jack
    from brr.loom.runtime.loom import _prepare
    from brr.loom.runtime.project import sender_threads

    _arm_pass(monkeypatch)
    home, _ = ledger
    set_value(home.root, "pass_hour", 8)
    facts = read_facts(home)
    now = datetime.now(timezone.utc)
    # Choose a wall-clock hour still ahead, or mark today's pass sent.
    if now.astimezone().hour >= 8:
        told(home, now)
        facts = read_facts(home)
    wake = conditions.next_pass(home, facts, now)
    strand = "s-aaaa-rest"
    room = _prepare(home, strand, "inbox", 1, [], sender_threads(facts), facts, "hold")
    (room / "port/wait").write_text("0\n")
    monkeypatch.setenv("BRNRD_BODY_JACK", "hand")
    from brr.loom.runtime.clock import beside_z

    # The line carries the person's local time beside Z wherever the host is off UTC.
    assert f"wakes at: {wake:%H:%MZ}{beside_z(wake)} (pass in inbox, {wake:%Y-%m-%d}), or the next letter" in (
        (room / "port/in/boundary.md").read_text())
    assert jack.execute("stop", room, "{}") == ""
    assert told(home, wake - timedelta(seconds=1)) == []
    [letter] = told(home, wake)
    assert letter.data["to"] == "thread:inbox"
    assert letter.id == notice_id("cond", f"pass-due|{wake.astimezone().date().isoformat()}")
