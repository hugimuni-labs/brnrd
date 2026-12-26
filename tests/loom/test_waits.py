"""A park names what it waits on; the loom checks it every tick and wakes the thread once."""
import json
import os
import time
import pytest
from datetime import datetime, timedelta, timezone

from brr.daemon2.facts import Fact
from brr.loom.runtime import waits
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.loom import notice_id
from brr.loom.runtime.wishes import wishes
from test_wishes import command, heard, ledger, view  # noqa: F401  (ledger is a fixture)

REPO = "hugimuni-labs/brnrd"


def test_rest_names_only_the_two_nearest_parks():
    # rest_parks adds the machine's own clock beside the Z time (clock.beside_z); pin TZ so the
    # expected label does not depend on where this test runs.
    prior = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    parks = [(None, {"wait": wait}) for wait in (
        {"on": f"pr:{REPO}#7", "until": "2026-11-23T10:00:00Z"},
        {"on": "cond:memory"},
        {"on": "at:2026-11-23T09:00:00Z"},
        {"on": "file:/room/tmp/check", "until": "2026-11-23T09:30:00Z"},
    )]
    try:
        assert waits.rest_parks(parks) == [
            "2026-11-23 09:00Z", "the result in check (2 more parks)",
        ]
    finally:
        if prior is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = prior
        time.tzset()


def test_indexed_observer_skips_unchanged_and_resolved_parks(ledger, monkeypatch):
    from brr.loom.runtime.ledger import LedgerView
    home, seat = ledger
    ident = heard(home, seat, "Wait for the forge")
    read = park(home, seat, ident, "--wait", f"pr:{REPO}#7")
    facts = LedgerView(read_facts(home))
    calls, real = [], waits.outcome

    def outcome(*args):
        calls.append(args[0].id)
        return real(*args)

    monkeypatch.setattr(waits, "outcome", outcome)
    now = datetime.now(timezone.utc)
    waits.observe_waits(home, facts, True, now=now)
    assert calls == [ident]
    calls.clear()
    waits.observe_waits(home, facts, True, now=now + timedelta(seconds=1))
    assert calls == []
    forge = {f"pr:{REPO}#7": {"state": "open"}}
    waits.observe_waits(home, facts, True, forge, now)
    assert calls == [ident]
    calls.clear()
    forge[f"pr:{REPO}#7"]["state"] = "closed"
    waits.observe_waits(home, facts, True, forge, now)
    assert calls == [ident]
    # A repair replaces the view: the already written notice is still sufficient.
    facts = LedgerView(read_facts(home))
    calls.clear()
    waits.observe_waits(home, facts, True, forge, now + timedelta(days=8))
    assert calls == []
    assert notice_id("wait", waits.subject(view(home, ident), read)) in facts.by_id


def test_indexed_observer_checks_files_and_deadlines_at_the_next_tick(ledger, tmp_path):
    from brr.loom.runtime.ledger import LedgerView
    home, seat = ledger
    clock, file = heard(home, seat, "Clock"), heard(home, seat, "File")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due = now + timedelta(minutes=10)
    path = tmp_path / "finished"
    park(home, seat, clock, "--wait", "at:" + waits._iso(due))
    park(home, seat, file, "--wait", f"file:{path}")
    facts = LedgerView(read_facts(home))
    waits.observe_waits(home, facts, True, now=now)
    before = {f.id for f in read_facts(home)}
    path.write_text("")
    waits.observe_waits(home, facts, True, now=due - timedelta(seconds=1))
    assert {f.id for f in read_facts(home)} == before
    path.write_text("0\n")
    waits.observe_waits(home, facts, True, now=due)
    letters = [f for f in read_facts(home) if f.id not in before and f.kind == "letter"]
    assert len(letters) == 2


def test_indexed_observer_retries_a_failed_notice_on_the_next_tick(ledger, monkeypatch):
    from brr.loom.runtime import loom
    from brr.loom.runtime.ledger import LedgerView
    home, seat = ledger
    ident = heard(home, seat, "Await the merge")
    park(home, seat, ident, "--wait", f"pr:{REPO}#7")
    facts = LedgerView(read_facts(home))
    real = loom.notice

    def broken(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(loom, "notice", broken)
    forge = {f"pr:{REPO}#7": {"state": "closed"}}
    with pytest.raises(OSError):
        waits.observe_waits(home, facts, True, forge)
    monkeypatch.setattr(loom, "notice", real)
    waits.observe_waits(home, facts, True, forge)
    assert any("wait on " + ident in f.data.get("body", "") for f in read_facts(home))


def later(**span):
    return datetime.now(timezone.utc) + timedelta(**span)


def told(home, now=None, forge=None):
    """One tick's observation; the notices it wrote, by subject."""
    facts = read_facts(home)
    before = {f.id for f in facts}
    waits.observe_waits(home, facts, True, forge or {}, now)
    return [f for f in read_facts(home) if f.kind == "letter" and f.id not in before]


def park(home, seat, ident, *args):
    command(home, seat, "wish", ident, "--read", "waiting: the merge", *args)
    return view(home, ident).reads[-1]


def test_a_pr_wait_resolves_on_the_merge_and_tells_the_thread_once(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Ship it")
    read = park(home, seat, ident, "--wait", f"pr:{REPO}#12")
    assert read["wait"]["on"] == f"pr:{REPO}#12"
    assert read["wait"]["until"] > later(days=6).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert told(home) == []
    # publish writes the library name as ``repo``; only pr.opened carries the url.
    append(home, Fact(kind="pr.merged", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 12, "head": "loom/x", "merge_commit": "abcdef1234"}))
    assert told(home) == [], "a merge of brnrd#12 names no owner until a pr.opened does"
    append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 12, "head": "loom/x",
        "url": f"https://github.com/{REPO}/pull/12"}))
    [letter] = told(home)
    assert letter.id == notice_id("wait", waits.subject(view(home, ident), read))
    assert letter.data["to"] == "thread:work" and letter.data["from"] == "loom"
    assert f"wait on {ident} resolved: pr:{REPO}#12 merged (abcdef12)" in letter.data["body"]
    assert told(home) == [], "the notice id derives from the read: one letter per park"


def test_a_forge_state_resolves_a_wait_the_ledger_never_saw(ledger):
    home, seat = ledger
    pr, ci = heard(home, seat, "Merged elsewhere"), heard(home, seat, "Green elsewhere")
    park(home, seat, pr, "--wait", f"pr:{REPO}#7")
    key = waits.want(park(home, seat, ci, "--wait", f"ci:{REPO}@abc1234"))
    assert key.startswith(f"ci:{REPO}@abc1234 since ")
    assert waits.forge_wants(wishes(read_facts(home))) == {f"pr:{REPO}#7", key}
    assert told(home, forge={key: {"state": "pending"}}) == []
    letters = told(home, forge={f"pr:{REPO}#7": {"state": "closed", "at": "x", "url": "u"},
                                key: {"state": "red"}})
    heads = {letter.data["body"].split()[2]: letter.data["body"] for letter in letters}
    assert heads[ci].startswith(f"wait on {ci} resolved: ci:{REPO}@abc1234 is red")
    assert heads[pr].startswith(f"wait on {pr} resolved: pr:{REPO}#7 closed")


def test_a_ci_park_made_after_a_rerun_waits_for_the_new_attempt(ledger, monkeypatch):
    """w-qzo8uh4vluk4: parked in the seconds between `gh run rerun` and GitHub registering
    the new attempt, the wait read the old attempt's red and resolved on it."""
    import io
    from brr.loom.runtime import update
    home, seat = ledger
    ident = heard(home, seat, "Rerun it")
    runs = [{"name": "Backend tests", "status": "completed", "conclusion": "failure",
             "started_at": "2026-11-01T01:00:00Z", "completed_at": "2026-11-01T01:05:00Z"},
            {"name": "Lint", "status": "completed", "conclusion": "success",
             "started_at": "2026-11-01T01:00:00Z", "completed_at": "2026-11-01T01:01:00Z"}]
    monkeypatch.setattr(update.urllib.request, "urlopen",
                        lambda req, timeout: io.BytesIO(json.dumps({"check_runs": runs}).encode()))
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    forge, watcher = waits.Forge(checks), waits.Watcher()
    read = park(home, seat, ident, "--wait", f"ci:{REPO}@abc1234")
    since = waits._instant(read["at"])

    def tick(seconds):
        monkeypatch.setattr(update, "datetime", type("Clock", (datetime,), {
            "now": classmethod(lambda cls, tz=None: since + timedelta(seconds=seconds))}))
        watcher._poll(forge, waits.forge_wants(wishes(read_facts(home))))
        return told(home, forge=watcher.states)

    assert tick(5) == [], "the old attempt's red is not this park's verdict"
    stamp = (since + timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs[0] = {"name": "Backend tests", "status": "queued", "conclusion": None,
               "started_at": None, "completed_at": None}
    assert tick(30) == [], "the rerun is queued"
    runs[0].update(status="in_progress", started_at=stamp)
    assert tick(600) == [], "past the grace, the live rerun still holds it"
    runs[0].update(status="completed", conclusion="success", completed_at=stamp)
    [letter] = tick(660)
    assert f"ci:{REPO}@abc1234 is green" in letter.data["body"], "Lint's old green counts; the old red does not"


def test_a_ci_park_with_no_run_since_judges_what_is_there_after_the_grace(ledger, monkeypatch):
    import io
    from brr.loom.runtime import update
    runs = [{"name": "Backend tests", "status": "completed", "conclusion": "failure",
             "started_at": "2026-11-01T01:00:00Z", "completed_at": "2026-11-01T01:05:00Z"}]
    monkeypatch.setattr(update.urllib.request, "urlopen",
                        lambda req, timeout: io.BytesIO(json.dumps({"check_runs": runs}).encode()))
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    url, since = "https://github.com/o/r.git", "2026-11-02T03:00:00+00:00"
    start = datetime(2026, 11, 2, 3, 0, tzinfo=timezone.utc)
    assert checks.judge(url, "abc", since=since, now=start + timedelta(seconds=10))[0] == "pending"
    assert checks.judge(url, "abc", since=since, now=start + timedelta(seconds=200)) == ("red", "Backend tests")
    assert checks.verdict(url, "abc") == "red", "no since: as before"
    # Parked mid-run: a job started before the park and failed after it still counts.
    runs[:] = [{"name": "Backend tests", "status": "completed", "conclusion": "failure",
                "started_at": "2026-11-02T02:58:00Z", "completed_at": "2026-11-02T03:02:00Z"},
               {"name": "Lint", "status": "completed", "conclusion": "success",
                "started_at": "2026-11-02T03:01:00Z", "completed_at": "2026-11-02T03:03:00Z"}]
    assert checks.judge(url, "abc", since=since, now=start) == ("red", "Backend tests")


def test_a_ci_park_keeps_a_red_no_run_of_its_name_replaced(monkeypatch):
    """a806f808, 2026-12-08: a shard failed at 08:23Z, the park came after it, and the publishes main
    started at 08:49Z made the park read green. Another check starting is no rerun of the red one."""
    import io
    from brr.loom.runtime import update
    runs = [{"name": "Backend shard 3/3", "status": "completed", "conclusion": "failure",
             "started_at": "2026-12-08T08:18:20Z", "completed_at": "2026-12-08T08:23:26Z"},
            {"name": "publish", "status": "completed", "conclusion": "success",
             "started_at": "2026-12-08T08:33:36Z", "completed_at": "2026-12-08T08:34:46Z"},
            {"name": "publish", "status": "completed", "conclusion": "skipped",
             "started_at": "2026-12-08T08:49:05Z", "completed_at": "2026-12-08T08:49:05Z"}]
    monkeypatch.setattr(update.urllib.request, "urlopen",
                        lambda req, timeout: io.BytesIO(json.dumps({"check_runs": runs}).encode()))
    checks = update.GitHubChecks("t")
    monkeypatch.setattr(checks, "_token", lambda: "t")
    url, since = "https://github.com/o/r.git", "2026-12-08T08:40:00+00:00"
    now = datetime(2026, 12, 8, 8, 50, tzinfo=timezone.utc)
    assert checks.judge(url, "abc", since=since, now=now) == ("red", "Backend shard 3/3")
    # The shard's own rerun, started after the park, is what replaces its red.
    runs.append({"name": "Backend shard 3/3", "status": "completed", "conclusion": "success",
                 "started_at": "2026-12-08T09:10:00Z", "completed_at": "2026-12-08T09:14:00Z"})
    assert checks.judge(url, "abc", since=since, now=now) == ("green", "")


def test_a_wish_wait_resolves_on_a_settled_state_or_a_citing_letter(ledger):
    home, seat = ledger
    waiter, target = heard(home, seat, "Waiter"), heard(home, seat, "Target")
    park(home, seat, waiter, "--wait", f"wish:{target}")
    assert "no wish w-nope" in command(home, seat, "wish", waiter, "--read", "waiting: x",
                                       "--wait", "wish:w-nope", ok=False)
    command(home, seat, "wish", target, "--read", "Reading it")
    assert told(home) == [], "a reading is not an outcome"
    command(home, seat, "wish", target, "--drop", "not needed", "--force")
    [letter] = told(home)
    assert f"{target} is dropped" in letter.data["body"]
    # The second park on a fresh target resolves when a letter cites it.
    other = heard(home, seat, "Other")
    park(home, seat, waiter, "--wait", f"wish:{other}")
    # The port turns a body's &ref into the letter's links; this is that letter.
    append(home, Fact(kind="letter", by="person:p-test", id="p-test/cite1", data={
        "id": "p-test/cite1", "to": "thread:work", "from": "p-test",
        "body": f"answering &{other}: yes", "links": [other]}))
    [letter] = told(home)
    assert f"{other} was answered by" in letter.data["body"]
    # A body's own progress letter citing the wish is not an outcome (inbox pc379).
    third = heard(home, seat, "Third")
    park(home, seat, waiter, "--wait", f"wish:{third}")
    append(home, Fact(kind="letter", by="strand:s-aaaa-test", id="s-aaaa-test/progress", data={
        "id": "s-aaaa-test/progress", "to": "thread:inbox", "from": "s-aaaa-test",
        "body": f"&{third} halfway there", "links": [third]}))
    assert told(home) == []


@pytest.mark.parametrize("case", ["refused", "force", "no_waiter", "resolved"])
def test_drop_checks_open_waits_on_the_target(ledger, case):
    home, seat = ledger
    waiter = heard(home, seat, "Waiter")
    target = heard(home, seat, "Target")
    park(home, seat, waiter, "--wait", f"wish:{target}")

    # Establish the open dependency before exercising each allowed drop.
    message = command(home, seat, "wish", target, "--drop", "stop", ok=False)
    assert message.splitlines() == [
        f'{waiter} · thread:work · "waiting: the merge"',
        "Write to the waiting thread(s) first, or pass --force.",
    ]
    assert view(home, target).open

    if case == "refused":
        return
    flags = ()
    if case == "force":
        flags = ("--force",)
    elif case == "no_waiter":
        target = heard(home, seat, "Unrelated wish")
    else:
        append(home, Fact(kind="letter", by="person:p-test", id="p-test/drop-answer", data={
            "id": "p-test/drop-answer", "to": "thread:work", "from": "p-test",
            "body": "Answered", "links": [target],
        }))
        [notice] = told(home)
        assert f"{target} was answered by" in notice.data["body"]

    command(home, seat, "wish", target, "--drop", "stop", *flags)
    assert view(home, target).state == "dropped"


def test_letter_and_at_waits(ledger):
    home, seat = ledger
    one, two = heard(home, seat, "Reply"), heard(home, seat, "Clock")
    question = inject_letter(home.root, to="thread:other", body="Any word?")
    park(home, seat, one, "--wait", f"letter:{question}")
    read = park(home, seat, two, "--wait", "at:+2h")
    assert read["wait"]["on"].startswith("at:20") and read["wait"]["on"].endswith("Z")
    assert told(home) == []
    inject_letter(home.root, to="thread:work", body="word", re=question)
    [letter] = told(home)
    assert f"{question} was answered by" in letter.data["body"]
    [letter] = told(home, now=later(hours=3))
    assert "has passed" in letter.data["body"] and two in letter.data["body"]


def test_a_typed_wait_runs_out_at_its_until_and_says_re_judge(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Slow")
    park(home, seat, ident, "--wait", f"pr:{REPO}#3", "--until", "+1h")
    [letter] = told(home, now=later(hours=2))
    assert f"wait on {ident} ran out: nothing resolved by" in letter.data["body"]
    assert "re-judge" in letter.data["body"]


def test_a_prose_park_backs_off_and_asks_for_a_typed_wait(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Prose")
    steps = []
    for _ in range(4):
        read = park(home, seat, ident)
        steps.append((read["wait"]["step"], read["wait"]["until"]))
    assert [step for step, _ in steps] == [1, 2, 3, 3]
    # +24h, then +3d, then +7d, each from its own re-park.
    spans = [datetime.strptime(until, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
             - datetime.now(timezone.utc) for _, until in steps]
    assert [round(span / timedelta(hours=1)) for span in spans] == [24, 72, 168, 168]
    assert told(home, now=later(days=6)) == []
    [letter] = told(home, now=later(days=8))
    assert "re-check 3 of a prose park" in letter.data["body"] and "--wait" in letter.data["body"]
    # A typed park in between restarts the back-off.
    park(home, seat, ident, "--wait", f"pr:{REPO}#1")
    assert park(home, seat, ident)["wait"]["step"] == 1


def test_delivery_or_the_owners_next_read_ends_the_wait(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Ends")
    park(home, seat, ident, "--wait", "at:+1h")
    command(home, seat, "wish", ident, "--read", "Doing it now")
    assert told(home, now=later(hours=2)) == []
    park(home, seat, ident, "--wait", "at:+1h")
    command(home, seat, "wish", ident, "--result", "url:https://example.com/1", "--line", "Done", "--deliver")
    assert told(home, now=later(hours=2)) == []

    park(home, seat, ident, "--wait", "at:+1h")
    command(home, seat, "wish", ident, "--clear-wait")
    assert told(home, now=later(hours=2)) == []


def test_two_threads_keep_and_resolve_separate_parks_on_the_same_wish(ledger):
    from brr.loom.runtime.selfrepo import room

    home, seat = ledger
    strand = "s-aaaa-other"
    other = room(home.root, strand).parent
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "other", "strand": strand, "gen": 1, "install": "aaaa",
        "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    ident = heard(home, seat, "Ship it")
    ci, pr = f"ci:{REPO}@abc1234", f"pr:{REPO}#42"
    first = park(home, seat, ident, "--wait", ci)
    command(home, seat, "wish", ident, "--read", "Scope it to the first change", person=True)
    command(home, other, "wish", ident, "--read", "Review it")
    assert waits.thread_lines(home, read_facts(home), "work") == [
        f"waiting: {ident} on {ci} since {first['at']}"
    ]
    park(home, other, ident, "--wait", pr)
    command(home, other, "wish", ident, "--clear-wait")
    assert not waits.thread_lines(home, read_facts(home), "other")
    second = park(home, other, ident, "--wait", pr)

    url = f"https://github.com/{REPO}/pull/42"
    append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 42, "url": url, "head": "loom/work",
    }))
    from brr.loom.runtime.loom import _grant_opened
    _grant_opened(home, read_facts(home))
    assert any(r["ref"] == url and not r["delivered"] for r in view(home, ident).results)

    facts = read_facts(home)
    assert waits.thread_lines(home, facts, "work") == [f"waiting: {ident} on {ci} since {first['at']}"]
    assert waits.thread_lines(home, facts, "other") == [f"waiting: {ident} on {pr} since {second['at']}"]
    forge = {waits.want(first): {"state": "green"}, pr: {"state": "merged", "url": url}}
    notices = told(home, forge=forge)
    assert {letter.data["to"] for letter in notices} == {"thread:work", "thread:other"}
    wish = view(home, ident)
    assert {letter.id for letter in notices} == {
        notice_id("wait", waits.subject(wish, read)) for read in (first, second)
    }
    assert told(home, forge=forge) == []


@pytest.mark.parametrize("cancelled_by", ["another read", "an opened PR"])
def test_a_cancelled_legacy_park_stays_ended_after_upgrade(ledger, cancelled_by):
    home, seat = ledger
    ident = heard(home, seat, "Legacy work")
    strand = "strand:s-aaaa-test"
    due = later(hours=1).isoformat()
    append(home, Fact(kind="wish.read", by=strand, id="wish.read:legacy-park", data={
        "wish": ident, "by": "resident", "reading": "waiting: legacy timer",
        "wait": {"thread": "work", "on": f"at:{due}"},
    }))
    facts = read_facts(home)
    assert waits.thread_lines(home, facts, "work"), "the historical park starts out live"

    if cancelled_by == "another read":
        append(home, Fact(kind="wish.read", by="strand:s-aaaa-other", id="wish.read:legacy-read", data={
            "wish": ident, "by": "resident", "reading": "reviewing",
        }))
    else:
        url = f"https://github.com/{REPO}/pull/42"
        append(home, Fact(kind="wish.result", by="loom:aaaa", id="wish.result:legacy-pr", data={
            "wish": ident, "kind": "pr", "ref": url, "line": "opened it", "delivered": False,
        }))

    facts = read_facts(home)
    assert not waits.live(wishes(facts))
    assert told(home, now=later(hours=2)) == []


def test_wait_flags_need_a_park_and_a_known_grammar(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Flags")
    assert "go with --read" in command(home, seat, "wish", ident, "--wait", "at:+1h", ok=False)
    assert "expected one of" in command(home, seat, "wish", ident, "--read", "waiting: x",
                                        "--wait", "merge soon", ok=False)
    # --wait on a reading without the prefix makes it a park.
    command(home, seat, "wish", ident, "--read", "the deploy", "--wait", "at:+1h")
    assert view(home, ident).reads[-1]["reading"] == "waiting: the deploy"


def test_ask_default_at_parks_the_parent_and_wakes_it_with_the_rec(ledger):
    home, seat = ledger
    root = heard(home, seat, "Decide")
    assert "needs --rec" in command(home, seat, "ask", "Which name?", "--for", root, "--default-at", "+1h", ok=False)
    ask = command(home, seat, "ask", "Which name?", "--for", root, "--rec", "Call it loom",
                  "--default-at", "+1h")
    read = view(home, root).reads[-1]
    assert read["wait"]["on"] == f"wish:{ask}" and read["wait"]["default"] == "Call it loom"
    assert told(home) == []
    [letter] = told(home, now=later(hours=2))
    assert "nobody answered" in letter.data["body"] and "Your rec was: Call it loom" in letter.data["body"]


def test_a_pr_wait_outlives_reincarnation_and_wakes_the_thread(tmp_path, monkeypatch):
    """Drive the CLI, jack, and loom across reincarnation and a forge resolution."""
    import json
    from brr.loom.runtime.project import holder
    from brr.loom.runtime.selfrepo import init_self
    from _step import Loom, kill_bodies, wait_until, write_thread
    from test_lifecycle import bodies

    state = {"state": "open", "url": "u"}
    polled = []

    class Forge:
        def pull(self, repo, number):
            polled.append((repo, number))
            return dict(state)

        def ci(self, repo, sha, since=None):
            return {"state": "pending"}

    monkeypatch.setattr(waits, "forge_for", lambda config: Forge())
    monkeypatch.setattr(waits, "EVERY", 0)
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
wake = ctx.wake() + (ctx.room / "port/in/boundary.md").read_text()
if "carry the PR wait" in wake:
    atomic_write(Path({str(root / "successor")!r}), wake)
for letter in ctx.owed():
    if letter.body == "begin":
        wish = verb("wish", "new", "--line", "Ship it", "--say", letter.id)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", "pr:{REPO}#5")
        atomic_write(Path({str(root / "parked")!r}), wish)
        ctx.send("thread:work", note="waiting for the merge", re=letter.id)
        ctx.reincarnate("carry the PR wait")
        assert ctx.jack("stop").raw == ""
        break
    if letter.id.startswith("loom/wait-"):
        atomic_write(Path({str(root / "woken")!r}), json.dumps({{"id": letter.id, "body": letter.body, "wake": wake}}))
    ctx.send("thread:work", note="read", re=letter.id)
''')
    inject_letter(root, to="thread:work", body="begin")
    loom = Loom(root)
    loom.start()
    try:
        wait_until((root / "successor").exists, 60, loom.dump)
        wish = (root / "parked").read_text()
        # A fresh PR park is counted, not named (linking step 4); the next-wake line still names it.
        waiting = "1 waiting, none to act on: 1 on CI/PRs"
        successor = (root / "successor").read_text()
        assert waiting in successor
        next_wake = f"wakes at: pull request {REPO}#5"
        assert next_wake in successor
        assert any(f.kind == "attempt.ended" and f.data["cause"] == "reincarnated" for f in loom.facts())
        wait_until(lambda: holder(loom.facts(), "work") is None, 60, loom.dump)
        wait_until(lambda: polled, 10, loom.dump)
        assert not (root / "woken").exists(), "an open PR wakes nobody"
        state.update(state="merged", at="2026-10-27T12:00:00Z")
        wait_until((root / "woken").exists, 60, loom.dump)
        woken = json.loads((root / "woken").read_text())
        assert waiting not in woken["wake"]
        assert next_wake not in woken["wake"]
        assert woken["id"].startswith("loom/wait-")
        assert f"wait on {wish} resolved: pr:{REPO}#5 merged" in woken["body"]
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors
    assert sum(1 for f in loom.facts() if f.kind == "letter" and f.id.startswith("loom/wait-")) == 1


def test_goal_review_baseline_with_a_live_park(tmp_path, monkeypatch):
    """Replay a due goal review and capture the ordinary wake as a positive control."""
    import json
    from brr.loom.runtime.project import holder
    from brr.loom.runtime.selfrepo import _commit, git, init_self
    from _step import Loom, kill_bodies, wait_until, write_thread
    from test_lifecycle import bodies

    state = {"state": "open", "url": "u"}
    polled = []

    class Forge:
        def pull(self, repo, number):
            polled.append((repo, number))
            return dict(state)

        def ci(self, repo, sha, since=None):
            return {"state": "pending"}

    monkeypatch.setattr(waits, "forge_for", lambda config: Forge())
    monkeypatch.setattr(waits, "EVERY", 0)
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "inbox", "Inbox", "parker", wait="0")
    goals = root / "self" / "goals"
    goals.mkdir(exist_ok=True)
    (goals / "growth.md").write_text(
        "---\nstatus: active\nstands: An interested contact awaits rehearsal.\n"
        "next: Find qualified maintainers through public project research.\n"
        "now: Review the route after the planned rehearsal remains parked.\n"
        "stake: Build a repeatable route to a paying pilot.\n"
        "review-at: '2020-01-01T00:00:00Z'\n---\n# Growth\n"
    )
    git(root / "self", "add", "goals/growth.md")
    _commit(root / "self", "Seed growth goal.\n\nLoom-Label: taint=0; audience=self\n")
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
wake = ctx.wake() + (ctx.room / "port/in/boundary.md").read_text()
if "carry the PR wait" in wake:
    atomic_write(Path({str(root / "successor")!r}), wake)
for letter in ctx.owed():
    if letter.body == "begin":
        wish = verb("wish", "new", "--line", "Ship it", "--say", letter.id)
        verb("wish", wish, "--read", "waiting: the merge", "--wait", "pr:{REPO}#5")
        atomic_write(Path({str(root / "parked")!r}), wish)
        ctx.send("thread:inbox", note="waiting for the merge", re=letter.id)
        ctx.reincarnate("carry the PR wait")
        assert ctx.jack("stop").raw == ""
        break
    if letter.body == "Review the current route":
        atomic_write(Path({str(root / "woken")!r}), json.dumps({{"id": letter.id, "body": letter.body, "wake": wake}}))
    ctx.send("thread:inbox", note="read", re=letter.id)
''')
    inject_letter(root, to="thread:inbox", body="begin")
    loom = Loom(root)
    loom.start()
    try:
        wait_until((root / "successor").exists, 60, loom.dump)
        wish = (root / "parked").read_text()
        # A fresh PR park is counted, not named (linking step 4); the next-wake line still names it.
        waiting = "1 waiting, none to act on: 1 on CI/PRs"
        successor = (root / "successor").read_text()
        assert waiting in successor
        next_wake = f"wakes at: pull request {REPO}#5"
        assert next_wake in successor
        assert any(f.kind == "attempt.ended" and f.data["cause"] == "reincarnated" for f in loom.facts())
        wait_until(lambda: holder(loom.facts(), "inbox") is None, 60, loom.dump)
        ended = [f.id for f in loom.facts() if f.kind == "attempt.ended"]
        assert len(ended) >= 2  # Initial session and its successor.
        polls_before = len(polled)
        wait_until(lambda: len(polled) >= polls_before + 3, 20, loom.dump)
        assert holder(loom.facts(), "inbox") is None
        assert [f.id for f in loom.facts() if f.kind == "attempt.ended"] == ended
        inject_letter(root, to="thread:inbox", body="Review the current route")
        wait_until((root / "woken").exists, 60, loom.dump)
        woken = json.loads((root / "woken").read_text())
        assert "goal growth: next: Find qualified maintainers through public project research." in woken["wake"]
        assert waiting in woken["wake"]
        assert woken["body"] == "Review the current route"
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors



def test_a_file_wait_resolves_when_the_path_exists_and_says_what_it_holds(ledger, tmp_path, monkeypatch):
    home, seat = ledger
    ident = heard(home, seat, "Suite")
    monkeypatch.chdir(tmp_path)
    assert waits.canonical("file:out/done", later()) == f"file:{tmp_path}/out/done"
    done = tmp_path / "done"
    read = park(home, seat, ident, "--wait", f"file:{done}")
    assert read["wait"]["on"] == f"file:{done}"
    assert told(home) == []
    done.write_text("")  # `> path` has opened it; `echo $?` has not written yet
    assert told(home) == []
    done.write_text("1\n")
    [letter] = told(home)
    assert f"wait on {ident} resolved: {done} exists (1)" in letter.data["body"]
    assert told(home) == []


def test_a_body_parks_on_its_own_command_and_the_loom_wakes_it_when_it_ends(tmp_path):
    """The old `brnrd await --file`: no sleep loop, the body stops and the file's notice starts it again."""
    from brr.loom.runtime.project import holder
    from brr.loom.runtime.selfrepo import init_self
    from _step import Loom, kill_bodies, wait_until, write_thread
    from test_lifecycle import bodies

    root = tmp_path / "home"
    go, done = root / "go", root / "suite.done"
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
    if letter.body == "run the suite":
        wish = verb("wish", "new", "--line", "Suite green", "--say", letter.id)
        subprocess.Popen(["/bin/sh", "-c", "while [ ! -e {go} ]; do sleep 0.05; done; echo 0 > {done}"],
                         start_new_session=True)
        verb("wish", wish, "--read", "waiting: the suite", "--wait", "file:{done}")
        atomic_write(Path({str(root / "parked")!r}), wish)
    else:
        atomic_write(Path({str(root / "woken")!r}), json.dumps({{"id": letter.id, "body": letter.body}}))
    ctx.send("thread:work", note="read", re=letter.id)
''')
    inject_letter(root, to="thread:work", body="run the suite")
    loom = Loom(root)
    loom.start()
    try:
        wait_until((root / "parked").exists, 20, loom.dump)
        wait_until(lambda: holder(loom.facts(), "work") is None, 20, loom.dump)
        assert not (root / "woken").exists(), "a running command wakes nobody"
        go.write_text("")
        wait_until((root / "woken").exists, 20, loom.dump)
        woken = json.loads((root / "woken").read_text())
        wish = (root / "parked").read_text()
        assert woken["id"].startswith("loom/wait-")
        assert f"wait on {wish} resolved: {done} exists (0)" in woken["body"]
    finally:
        go.write_text("")
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors


def test_the_board_row_carries_the_standing_wait(ledger):
    from brr.loom.runtime import snapshot
    from brr.loom.runtime.config import load_config
    home, seat = ledger
    ident = heard(home, seat, "Shown")
    read = park(home, seat, ident, "--wait", f"pr:{REPO}#9")

    def row():
        doc = snapshot.assemble(home, read_facts(home), load_config(home.root))
        return next(w for w in doc["wishes"] if w["id"] == ident)
    wait = row()["wait"]
    assert wait["on"] == f"pr:{REPO}#9" and wait["until"] == read["wait"]["until"]
    assert wait["since"].endswith("Z")
    command(home, seat, "wish", ident, "--read", "Back on it")
    assert "wait" not in row()


def test_watcher_writes_pr_cards_and_never_rereads_a_closed_one(tmp_path):
    """wake-vision (3): open PRs land in loom/prs.json; the thread line reads them."""
    from brr.loom.runtime.threads import pr_word
    from brr.loom.runtime.waits import Watcher

    class Fake:
        def __init__(self):
            self.read = []

        def card(self, repo, number):
            self.read.append(number)
            if number == 2:
                return {"state": "closed"}
            return {"state": "open", "draft": True, "head": "abc", "ci": "green",
                    "pushed": "2026-10-27T00:00:00Z"}

    path = tmp_path / "prs.json"
    watcher, forge = Watcher(path), Fake()
    watcher._poll(forge, set(), {"o/r#1", "o/r#2"})
    cards = json.loads(path.read_text())
    assert watcher.failing is None and sorted(forge.read) == [1, 2]
    now = datetime(2026, 10, 27, 14, tzinfo=timezone.utc).timestamp()
    assert pr_word(1, cards["o/r#1"], now) == "#1 draft green 14h"
    assert pr_word(2, cards["o/r#2"], now) == ""
    assert pr_word(3, None, now) == "#3"
    watcher.prs = {"o/r#1", "o/r#2"}
    opened = {key for key in watcher.prs if watcher.cards.get(key, {}).get("state") not in ("merged", "closed")}
    assert opened == {"o/r#1"}


def test_a_bare_pr_wait_takes_its_owner_from_the_opened_url_and_refuses_none(ledger, monkeypatch):
    """pr.opened stores the library name as repo; a bare #N stored as pr:brnrd#N is a 404 forever."""
    from brr.loom.runtime import verbs_wishes
    home, seat = ledger
    ident = heard(home, seat, "Bare")
    append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 31, "head": "abc",
        "url": f"https://github.com/{REPO}/pull/31"}))
    assert park(home, seat, ident, "--wait", "pr:#31")["wait"]["on"] == f"pr:{REPO}#31"
    now = datetime.now(timezone.utc)
    for named in ("brnrd", "", None):
        try:
            waits.canonical("pr:#40", now, repo=lambda number: named)
        except ValueError as exc:
            assert "name the repo" in str(exc)
        else:
            raise AssertionError(f"{named!r} is no owner/repo")
    monkeypatch.setattr(verbs_wishes, "_repo", lambda facts, number: "brnrd")
    assert "name the repo" in command(home, seat, "wish", ident, "--read", "waiting: x",
                                      "--wait", "pr:#40", ok=False)


def test_one_failing_read_leaves_the_other_waits_resolving(ledger):
    """gen 4: one 404 in Watcher._poll degraded every wait; now each condition fails alone."""
    import urllib.error
    from brr.loom.runtime.waits import Watcher
    home, seat = ledger
    merged, broken, gone = (heard(home, seat, line) for line in ("Merged", "Broken", "Gone"))
    park(home, seat, merged, "--wait", f"pr:{REPO}#1")
    park(home, seat, broken, "--wait", f"pr:{REPO}#2")
    park(home, seat, gone, "--wait", "pr:o/nothing#3")

    class Forge:
        down = {2}

        def pull(self, repo, number):
            if number in self.down:
                raise urllib.error.URLError("timed out")
            if repo == "o/nothing":
                raise urllib.error.HTTPError("u", 404, "Not Found", None, None)
            return {"state": "merged", "at": "2026-10-27T18:00:00Z", "url": "u"}

        def ci(self, repo, sha, since=None):
            raise AssertionError("no ci wait")

    watcher, forge = Watcher(), Forge()
    watcher.states = {f"pr:{REPO}#2": {"state": "open", "url": "u"}, "pr:gone#9": {"state": "open"}}
    watcher._poll(forge, waits.forge_wants(wishes(read_facts(home))))
    assert watcher.failing is None, "one failing read is not an outage"
    assert set(watcher.errors) == {f"pr:{REPO}#2"}
    assert watcher.states[f"pr:{REPO}#2"] == {"state": "open", "url": "u"}, "a failed read keeps its last state"
    assert "pr:gone#9" not in watcher.states
    letters = told(home, forge=watcher.states)
    bodies = {letter.data["body"].split()[2]: letter.data["body"] for letter in letters}
    assert set(bodies) == {merged, gone}
    assert f"pr:{REPO}#1 merged" in bodies[merged]
    assert "pr:o/nothing#3 cannot be read: HTTP 404" in bodies[gone]
    assert "corrected" in bodies[gone]
    forge.down = {1, 2}
    watcher._poll(forge, {f"pr:{REPO}#1", f"pr:{REPO}#2"})
    assert isinstance(watcher.failing[0], urllib.error.URLError), "every read failing is an outage"


def test_the_cards_poll_the_owner_the_opened_url_names(ledger):
    """Live 18:xx: watcher.prs held brnrd#N (the library name), so every card read was a 404."""
    from brr.loom.runtime.receipts import receipts
    home, _seat = ledger
    for number, merged in ((51, False), (52, True)):
        append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test", data={
            "thread": "work", "repo": "brnrd", "number": number, "head": "abc",
            "url": f"https://github.com/{REPO}/pull/{number}"}))
    append(home, Fact(kind="pr.merged", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 52, "head": "abc", "merge_commit": "def"}))
    assert waits.open_claims(receipts(read_facts(home), "i")) == {f"{REPO}#51"}


def test_a_wait_wakes_the_thread_that_parked_not_the_wishs(ledger):
    """w-fu0i49mzlfa3: a body parked on another thread's wish is the one the notice wakes."""
    from test_wake import cli
    home, seat = ledger
    letter = inject_letter(home.root, to="thread:other", body="Please: ship other")
    ident = command(home, seat, "wish", "new", "--line", "Ship other", "--say", letter, "--thread", "other")
    parked = cli(["wish", ident, "--room", str(seat), "--read", "waiting: the merge", "--wait", f"pr:{REPO}#12"])
    assert parked.returncode == 0, parked.stderr
    assert view(home, ident).reads[-1]["wait"]["thread"] == "work"
    assert f"parked: wakes thread:work when pr:{REPO}#12 resolves" in parked.stderr
    append(home, Fact(kind="pr.opened", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 12, "head": "loom/x",
        "url": f"https://github.com/{REPO}/pull/12"}))
    append(home, Fact(kind="pr.merged", by="strand:s-aaaa-test", data={
        "thread": "work", "repo": "brnrd", "number": 12, "head": "loom/x", "merge_commit": "abcdef1234"}))
    [notice] = told(home)
    assert notice.data["to"] == "thread:work"


def test_a_wake_names_only_the_waits_it_could_act_on_and_counts_the_rest(ledger):
    # linking step 4: thirteen inbox waits printed at every boundary taught the body to skim past them.
    home, seat = ledger
    fresh, old, dated, prose, person = (heard(home, seat, line) for line in ("CI", "PR", "Date", "Prose", "Mine"))
    park(home, seat, fresh, "--wait", f"ci:{REPO}@abc1234")
    stale = park(home, seat, old, "--wait", f"pr:{REPO}#7")
    park(home, seat, dated, "--wait", "at:+2d")
    command(home, seat, "wish", prose, "--read", "waiting: the vendor's reply")
    park(home, seat, person, "--wait", f"wish:{fresh}")  # a person's wish: on them, an ask's business
    now = later(hours=1)
    assert waits.shown_lines(home, read_facts(home), "work", now) == [
        f"waiting: {prose} on the vendor's reply since {view(home, prose).reads[-1]['at']}"
        " · prose, the loom cannot watch it: test it",
        "4 waiting, none to act on: 1 on you · 1 on dates · 2 on CI/PRs",
    ]
    lines = waits.shown_lines(home, read_facts(home), "work", later(days=3))
    assert f"waiting: {old} on pr:{REPO}#7 since {stale['at']} · overdue, past 2d" in lines
    assert any(line.startswith(f"waiting: {fresh} on ci:") and line.endswith("overdue, past 2h") for line in lines)
    assert lines[-1] == "2 waiting, none to act on: 1 on you · 1 on dates", "never overdue: a date, a wait on him"
    assert waits.shown_lines(home, read_facts(home), "other", now) == []


@pytest.mark.parametrize("same_revision", [True, False])
def test_joined_rig_reminder(ledger, monkeypatch, same_revision):
    from brr.loom.runtime import verify
    from brr.loom.runtime.conditions import signal_unread
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.project import fold
    from brr.loom.runtime.verbs_wishes import _verified

    home, seat = ledger
    ident = heard(home, seat, "Ship")
    condition = f"pr:{REPO}#7"
    read = park(home, seat, ident, "--wait", condition)
    revision = "7996575c" + "0" * 32
    other = "12345678" + "0" * 32
    payload = {"merged_at": "2026-12-20T05:00:00Z", "merge_commit_sha": revision}
    forge = verify.Forge(None)
    monkeypatch.setattr(forge, "_call", lambda path, **kw: "" if kw else payload)
    monkeypatch.setattr(verify, "forge_for", lambda _: forge)
    observed = revision if same_revision else other
    from io import StringIO
    from types import SimpleNamespace
    monkeypatch.setattr(waits.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: StringIO(json.dumps({**payload, "merge_commit_sha": observed})))
    waited = waits.Forge(SimpleNamespace(_token=lambda: "fixture")).pull(REPO, 7)
    now = datetime.now(timezone.utc)
    notices = told(home, now, {condition: waited})
    key = notice_id("wait", waits.subject(view(home, ident), read))
    notice, = notices
    assert notice.id == key
    assert f"merged ({observed[:8]})" in notice.data["body"]
    data = {"wish": ident, "kind": "pr", "ref": f"https://github.com/{REPO}/pull/7",
            "line": "Shipped", "delivered": True}
    assert _verified(home, read_facts(home), data) is None
    assert data["verified"] == f"{REPO}#7 merged at {revision[:8]}"
    append(home, Fact(kind="wish.result", by="strand:" + seat.name, data=data))
    replay = LedgerView(read_facts(home))
    state = fold(replay)
    assert (key in state.handled) == same_revision
    assert (key in {row.key for row in signal_unread(replay, state, now + timedelta(days=2))}) != same_revision
    assert key in replay.by_id


def test_indexed_observer_skips_unchanged_and_resolved_parks_compact(ledger, monkeypatch):
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.wishviews import WishState
    def LedgerView(rows):
        rows = list(rows)
        return SharedFacts(RouterState.from_facts(rows), wishes=WishState().ingest(rows).found)
    home, seat = ledger
    ident = heard(home, seat, "Wait for the forge")
    read = park(home, seat, ident, "--wait", f"pr:{REPO}#7")
    facts = LedgerView(read_facts(home))
    calls, real = [], waits.outcome

    def outcome(*args):
        calls.append(args[0].id)
        return real(*args)

    monkeypatch.setattr(waits, "outcome", outcome)
    now = datetime.now(timezone.utc)
    waits.observe_waits(home, facts, True, now=now)
    assert calls == [ident]
    calls.clear()
    waits.observe_waits(home, facts, True, now=now + timedelta(seconds=1))
    assert calls == []
    forge = {f"pr:{REPO}#7": {"state": "open"}}
    waits.observe_waits(home, facts, True, forge, now)
    assert calls == [ident]
    calls.clear()
    forge[f"pr:{REPO}#7"]["state"] = "closed"
    waits.observe_waits(home, facts, True, forge, now)
    assert calls == [ident]
    # A repair replaces the view: the already written notice is still sufficient.
    facts = LedgerView(read_facts(home))
    calls.clear()
    waits.observe_waits(home, facts, True, forge, now + timedelta(days=8))
    assert calls == []
    assert notice_id("wait", waits.subject(view(home, ident), read)) in {f.id for f in facts}



def test_indexed_observer_checks_files_and_deadlines_at_the_next_tick_compact(ledger, tmp_path):
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.wishviews import WishState
    def LedgerView(rows):
        rows = list(rows)
        return SharedFacts(RouterState.from_facts(rows), wishes=WishState().ingest(rows).found)
    home, seat = ledger
    clock, file = heard(home, seat, "Clock"), heard(home, seat, "File")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    due = now + timedelta(minutes=10)
    path = tmp_path / "finished"
    park(home, seat, clock, "--wait", "at:" + waits._iso(due))
    park(home, seat, file, "--wait", f"file:{path}")
    facts = LedgerView(read_facts(home))
    waits.observe_waits(home, facts, True, now=now)
    before = {f.id for f in read_facts(home)}
    path.write_text("")
    waits.observe_waits(home, facts, True, now=due - timedelta(seconds=1))
    assert {f.id for f in read_facts(home)} == before
    path.write_text("0\n")
    waits.observe_waits(home, facts, True, now=due)
    letters = [f for f in read_facts(home) if f.id not in before and f.kind == "letter"]
    assert len(letters) == 2



def test_indexed_observer_retries_a_failed_notice_on_the_next_tick_compact(ledger, monkeypatch):
    from brr.loom.runtime import loom
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.wishviews import WishState
    def LedgerView(rows):
        rows = list(rows)
        return SharedFacts(RouterState.from_facts(rows), wishes=WishState().ingest(rows).found)
    home, seat = ledger
    ident = heard(home, seat, "Await the merge")
    park(home, seat, ident, "--wait", f"pr:{REPO}#7")
    facts = LedgerView(read_facts(home))
    real = loom.notice

    def broken(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(loom, "notice", broken)
    forge = {f"pr:{REPO}#7": {"state": "closed"}}
    with pytest.raises(OSError):
        waits.observe_waits(home, facts, True, forge)
    monkeypatch.setattr(loom, "notice", real)
    waits.observe_waits(home, facts, True, forge)
    assert any("wait on " + ident in f.data.get("body", "") for f in read_facts(home))


def later(**span):
    return datetime.now(timezone.utc) + timedelta(**span)


def told(home, now=None, forge=None):
    """One tick's observation; the notices it wrote, by subject."""
    facts = read_facts(home)
    before = {f.id for f in facts}
    waits.observe_waits(home, facts, True, forge or {}, now)
    return [f for f in read_facts(home) if f.kind == "letter" and f.id not in before]


def park(home, seat, ident, *args):
    command(home, seat, "wish", ident, "--read", "waiting: the merge", *args)
    return view(home, ident).reads[-1]



def test_live_join_is_shared_but_expires_on_the_clock(monkeypatch):
    from brr.loom.runtime import wishes as wishmod
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.wishes import Wish
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    class Clock(datetime):
        instant = at
        @classmethod
        def now(cls, tz=None):
            return cls.instant
    monkeypatch.setattr(waits, 'datetime', Clock)
    monkeypatch.setattr(wishmod, 'datetime', Clock)
    wish = Wish('w-clock', thread='one', results=[{'at': at.isoformat(), 'delivered': True}],
                reads=[{'at': at.isoformat(), 'thread': 'one', 'reading': 'waiting: later',
                        'wait': {'on': 'at:2027-01-01T00:00:00Z'}}])
    found, facts = {wish.id: wish}, LedgerView([])
    calls, original = [], waits.live
    monkeypatch.setattr(waits, 'live', lambda rows: (calls.append(True), original(rows))[1])
    assert waits.unresolved(found, facts) == original(found)
    waits.unresolved(found, facts)
    assert len(calls) == 1
    Clock.instant = at + wishmod.EXPIRES + timedelta(microseconds=1)
    assert waits.unresolved(found, facts) == original(found) == []
    assert len(calls) == 2


def test_compact_pending_index_rebuilds_when_held_wishes_mutate(ledger, monkeypatch):
    from brr.loom.runtime.routerviews import RouterState, SharedFacts
    from brr.loom.runtime.wishviews import WishState
    home, seat = ledger
    ident = heard(home, seat, 'Await reply')
    park(home, seat, ident, '--wait', 'letter:reply-target')
    rows = read_facts(home)
    found = WishState().ingest(rows).found
    facts = SharedFacts(RouterState.from_facts(rows), wishes=found)
    waits.observe_waits(home, facts, True)
    first = facts._pending_waits
    # The checkpoint's wishes mapping keeps its identity while a tail moves.
    extra = Fact(kind='letter', by='person:ada', id='reply-event',
                 data={'from': 'person:ada', 'to': 'thread:inbox', 'body': 'reply', 're': 'reply-target'})
    facts.append(extra)
    waits.observe_waits(home, facts, True)
    assert facts._pending_waits is not first
