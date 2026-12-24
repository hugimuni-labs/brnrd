"""An attempt is a wish linked to a goal with what it expects; its verdict is judged on its date.

The expectation rides on the goal link (``wish.goal``: because, expect, by, cost); the verdict is
``wish.judged``, apart from the wish's own state. ``attempt-due`` brings a body back on the date.
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import conditions, idle, registry, verbs_wishes
from brr.loom.runtime.board import goal_progress
from brr.loom.runtime.home import HOME_THREAD
from brr.loom.runtime.ledger import LedgerView, append, read_facts
from brr.loom.runtime.snapshot import _iso
from brr.loom.runtime.wishes import wishes

from test_requests_lifecycle import NOW, at, delivered, letter, wish
from test_wishes import command, heard, ledger  # noqa: F401

GOAL = {"id": "growth", "stands": "s", "next": "n", "now": "w", "stake": "k"}
BY = (NOW + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
PARTS = {"because": "they asked for it", "expect": "1 of 3 books a call", "by": BY, "cost": "0 euros, 3 calls"}


def link(ident, when, goal="growth", ident_fact=None, **parts):
    return Fact(kind="wish.goal", by="strand:s-aaaa-work", at=when, id=ident_fact or f"wish.goal:{ident}-{when}",
                data={"wish": ident, "goal": goal, **parts})


def judged(ident, of, when, verdict="stop", hit=False, came="no reply in 7 days"):
    return Fact(kind="wish.judged", by="strand:s-aaaa-work", at=when, id=f"wish.judged:{ident}-{when}",
                data={"wish": ident, "of": of, "verdict": verdict, "came": came, "hit": hit})


def base():
    return [letter("L1", at(30)), letter("L2", at(30)),
            wish("w-runs", at(20), says=["L1"]), wish("w-hero", at(20), says=["L2"])]


def test_the_projection_reads_an_old_link_and_a_new_one_through_a_ledger_view():
    old = link("w-hero", at(19))
    new = link("w-runs", at(19), ident_fact="wish.goal:new", **PARTS)
    found = wishes(LedgerView([*base(), old, new]))
    assert found["w-hero"].goal == "growth" and found["w-hero"].attempts == [], "an old link is a link, not an attempt"
    assert found["w-hero"].attempt is None and not found["w-hero"].attempt_open
    runs = found["w-runs"]
    assert runs.goal == "growth" and runs.attempt_open
    assert {k: runs.attempt[k] for k in PARTS} == PARTS and runs.attempt["id"] == "wish.goal:new"
    found = wishes(LedgerView([*base(), old, new, judged("w-runs", "wish.goal:new", at(1))]))
    assert not found["w-runs"].attempt_open and found["w-runs"].attempt["judged"]["verdict"] == "stop"
    assert found["w-runs"].state == "heard", "the verdict is the attempt's, never the wish's"


def test_both_new_facts_pass_the_closed_registry():
    assert registry.problems(link("w-runs", at(1), **PARTS)) == []
    assert registry.problems(link("w-runs", at(1))) == [], "an old link without the parts still admits"
    assert registry.problems(judged("w-runs", "wish.goal:x", at(1))) == []
    assert registry.problems(Fact(kind="wish.judged", by="loom:aaaa", data={"wish": "w"})) != []


@pytest.fixture
def goal_command(tmp_path, monkeypatch):
    from brr.loom.runtime.home import Home

    home = Home(tmp_path, install="aaaa")
    for fact in base():
        append(home, fact)
    who = {"by": "strand:s-aaaa-work"}
    monkeypatch.setattr(verbs_wishes, "_context", lambda args: (home, who["by"], "work"))
    monkeypatch.setattr(idle, "active_goals", lambda home: [GOAL])
    return SimpleNamespace(home=home, who=who, facts=lambda: read_facts(home))


def run(*argv):
    return verbs_wishes._wish(list(argv))


def four(by="+7d"):
    return ["--because", PARTS["because"], "--expect", PARTS["expect"], "--by", by, "--cost", PARTS["cost"]]


def test_a_body_cannot_link_work_to_a_goal_without_its_expectation(goal_command, capsys):
    before = goal_command.facts()
    assert run("w-runs", "--goal", "growth") == 1
    err = capsys.readouterr().err
    assert "work for a goal is an attempt; name --because, --expect, --by, --cost" in err
    assert run("w-runs", "--goal", "growth", "--because", "x", "--expect", "y") == 1
    assert "name --by, --cost" in capsys.readouterr().err
    assert run("w-runs", "--expect", "y") == 1, "the parts go with --goal"
    assert goal_command.facts() == before
    assert run("w-runs", "--goal", "growth", *four()) == 0
    fact = goal_command.facts()[-1]
    assert fact.kind == "wish.goal" and fact.data["expect"] == PARTS["expect"]
    assert fact.data["by"].endswith("Z") and fact.data["by"] > NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert run("w-runs", "--goal", "growth", "--pick", "next on the route") == 0, "the standing attempt covers it"
    runs = wishes(goal_command.facts())["w-runs"]
    assert len(runs.attempts) == 1 and runs.attempt_open and runs.pick["why"] == "next on the route"


def test_a_person_links_without_one_and_the_tree_says_the_body_owes_it(goal_command):
    goal_command.who["by"] = "person:arseni"
    assert run("w-hero", "--goal", "growth") == 0
    row = goal_progress([GOAL], wishes(goal_command.facts()), {}, now=NOW.timestamp())[0]
    assert row["unexpected"] == 1 and row["trying"] == []
    tree = "\n".join(idle.goal_tree(row))
    assert "1 linked with no expectation" in tree and "no open attempt: what are we trying" in tree


def test_judge_stop_records_the_verdict_and_closes_the_attempt(goal_command, capsys):
    assert run("w-runs", "--judge", "stop", "--came", "x", "--hit", "no") == 1
    assert "has no open attempt to judge" in capsys.readouterr().err
    run("w-runs", "--goal", "growth", *four())
    assert run("w-runs", "--judge", "stop", "--hit", "no") == 1
    assert "--judge needs --came" in capsys.readouterr().err
    assert run("w-runs", "--judge", "stop", "--came", "x", "--hit", "no", "--by", "+3d") == 1
    assert "--judge stop takes no --expect or --by" in capsys.readouterr().err
    link_id = goal_command.facts()[-1].id
    assert run("w-runs", "--judge", "stop", "--came", "no reply, read in his Gmail 12-20", "--hit", "no",
               "--spent", "0 euros") == 0
    fact = goal_command.facts()[-1]
    fact.data.pop("tokens", None)  # the wish's measured tokens, when its thread has bodies to count
    assert fact.kind == "wish.judged" and fact.data == {
        "wish": "w-runs", "of": link_id, "verdict": "stop", "came": "no reply, read in his Gmail 12-20",
        "hit": False, "spent": "0 euros"}
    assert not wishes(goal_command.facts())["w-runs"].attempt_open


def test_keep_and_change_write_the_next_expectation_and_the_old_one_stays_judged(goal_command):
    run("w-runs", "--goal", "growth", *four())
    assert run("w-runs", "--judge", "keep", "--came", "one reply", "--hit", "no") == 1, "keep needs a new --by"
    assert run("w-runs", "--judge", "keep", "--came", "one reply", "--hit", "no", "--by", "+14d") == 0
    *_, verdict, nxt = goal_command.facts()
    assert verdict.kind == "wish.judged" and nxt.kind == "wish.goal"
    assert nxt.data["expect"] == PARTS["expect"] and nxt.data["because"] == PARTS["because"]
    assert run("w-runs", "--judge", "change", "--came", "c", "--hit", "no", "--by", "+3d") == 1
    assert run("w-runs", "--judge", "change", "--came", "c", "--hit", "yes", "--expect", "2 calls", "--by", "+3d") == 0
    runs = wishes(goal_command.facts())["w-runs"]
    assert [a["expect"] for a in runs.attempts] == [PARTS["expect"], PARTS["expect"], "2 calls"]
    assert [bool(a["judged"]) for a in runs.attempts] == [True, True, False] and runs.attempt_open


def test_an_open_attempt_is_never_dropped_or_unlinked_unjudged(goal_command, capsys):
    run("w-runs", "--goal", "growth", *four())
    assert run("w-runs", "--drop", "not worth it") == 1
    assert "judge it first" in capsys.readouterr().err
    assert run("w-runs", "--goal", "none") == 1
    assert "judge it before unlinking" in capsys.readouterr().err
    run("w-runs", "--judge", "stop", "--came", "nothing", "--hit", "no")
    assert run("w-runs", "--goal", "none") == 0


def test_an_open_attempt_is_never_closed_as_a_duplicate_unjudged(goal_command, capsys):
    run("w-runs", "--goal", "growth", *four())
    before = goal_command.facts()
    assert run("w-runs", "--same-as", "w-hero") == 1
    assert "--same-as: w-runs has an open attempt under goal growth: judge it first" in capsys.readouterr().err
    assert goal_command.facts() == before
    run("w-runs", "--judge", "stop", "--came", "the same ask as w-hero", "--hit", "no")
    assert run("w-runs", "--same-as", "w-hero") == 0
    assert not wishes(goal_command.facts())["w-runs"].open


def test_an_open_attempt_is_never_left_behind_by_a_link_to_another_goal(goal_command, monkeypatch, capsys):
    monkeypatch.setattr(idle, "active_goals", lambda home: [GOAL, {**GOAL, "id": "earning"}])
    run("w-runs", "--goal", "growth", *four())
    before = goal_command.facts()
    assert run("w-runs", "--goal", "earning", *four()) == 1
    assert "open attempt under goal growth: judge it before linking it to goal earning" in capsys.readouterr().err
    assert goal_command.facts() == before
    goal_command.who["by"] = "person:arseni"
    assert run("w-runs", "--goal", "earning") == 0, "the person may move it; the attempt stays open under growth"
    runs = wishes(goal_command.facts())["w-runs"]
    assert runs.goal == "earning" and runs.attempt_open and runs.attempt["goal"] == "growth"


def test_a_new_attempt_prints_what_the_goal_already_judged_dead(goal_command, capsys):
    run("w-hero", "--goal", "growth", *four())
    run("w-hero", "--judge", "stop", "--came", "read as an ad", "--hit", "no")
    capsys.readouterr()
    assert run("w-runs", "--goal", "growth", *four()) == 0
    err = capsys.readouterr().err
    assert "goal growth: judged before, read before this one:" in err
    assert "stop · w-hero" in err and "came read as an ad" in err


def test_attempt_due_fires_on_the_date_and_again_each_week_until_judged():
    facts = [*base(), link("w-runs", at(19), ident_fact="wish.goal:a", **PARTS)]
    due = datetime.strptime(BY, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    home = SimpleNamespace(routable=lambda thread: thread == "work")
    from brr.loom.runtime import lifecycle
    read = lifecycle.read_thread
    lifecycle.read_thread = lambda home, thread, ref="main": {"status": "open"}
    try:
        assert conditions.attempt_due(home, wishes(facts), due - timedelta(hours=1)) == []
        [first] = conditions.attempt_due(home, wishes(facts), due + timedelta(hours=1))
        assert first.thread == "work" and first.key == f"w-runs|{BY}|0"
        assert '"1 of 3 books a call"' in first.what and "--judge keep|change|stop" in first.can
        [again] = conditions.attempt_due(home, wishes(facts), due + timedelta(days=8))
        assert again.key == f"w-runs|{BY}|1", "an unjudged attempt is told again a week on"
        gone = SimpleNamespace(routable=lambda thread: False)
        assert conditions.attempt_due(gone, wishes(facts), due + timedelta(hours=1))[0].thread == HOME_THREAD
        closed = [*facts, judged("w-runs", "wish.goal:a", at(0))]
        assert conditions.attempt_due(home, wishes(closed), due + timedelta(days=30)) == []
    finally:
        lifecycle.read_thread = read
    assert "attempt-due" in conditions.NAMES and "attempt-due" in conditions.DIRECT


def test_the_goal_tree_shows_attempts_and_verdicts_and_no_deliveries():
    rows = [*base(), link("w-hero", at(19), ident_fact="wish.goal:h", **{**PARTS, "by": at(5)}),
            delivered("w-hero", at(10)), judged("w-hero", "wish.goal:h", at(2), came="no list merged"),
            link("w-runs", at(19), ident_fact="wish.goal:r1", **PARTS),
            link("w-runs", at(9), ident_fact="wish.goal:r2", **{**PARTS, "expect": "2 calls"})]
    row = goal_progress([GOAL], wishes(rows), {}, now=NOW.timestamp())[0]
    assert "done" not in row, "a delivery is output, not progress"
    assert row["score"] == {"judged": 1, "hit": 0}
    [trying] = row["trying"]
    assert trying["wish"] == "w-runs" and trying["expect"] == "2 calls" and trying["moved"] == 1
    assert not trying["overdue"]
    tree = "\n".join(idle.goal_tree(row))
    assert "  trying · w-runs: w-runs · expects 2 calls · by " in tree and "moved 1× before judging" in tree
    assert "  stop · w-hero (" in tree and "did not come true; no list merged" in tree
    assert "  judged 1 · came true 0" in tree and "done ·" not in tree
    [stopped] = row["judged"]
    assert stopped["sent"] == _iso(at(10)), "the delivery shows under the attempt it served"
    assert f"(delivered {at(10)[5:10]}, judged {at(2)[5:10]})" in tree
    assert trying["sent"] == "", "a delivery before this attempt began belongs to none of it"
    late = goal_progress([GOAL], wishes(rows), {}, now=NOW.timestamp() + 8 * 86400)[0]
    assert "  overdue · w-runs" in "\n".join(idle.goal_tree(late))


def test_wake_labels_an_unjudged_attempts_delivery(ledger):
    from test_goal_confirm import _goal
    from test_wake import commit

    home, seat = ledger
    _goal(home, "growth", "Find a customer", "One paid invoice")
    commit(home.root / "self", "goals")
    ident = heard(home, seat, "Ship the offer")
    command(home, seat, "wish", ident, "--goal", "growth", "--because", PARTS["because"],
            "--expect", PARTS["expect"], "--by", BY, "--cost", PARTS["cost"])
    command(home, seat, "wish", ident, "--result", "url:https://example.com/offer",
            "--line", "Offer shipped", "--deliver")
    wake = command(home, seat, "wake", "--thread", "work")
    row = next(line for line in wake.splitlines() if f"trying · {ident}" in line)
    delivery_date = wishes(read_facts(home))[ident].results[-1]["at"][5:10]
    assert row.endswith(f" · delivered {delivery_date}")
