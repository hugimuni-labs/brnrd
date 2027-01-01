"""Desk reads the same sources on replay and keeps approvals revision-scoped."""
import json

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.board import compute, calls_of, goal_progress, letters_of
from brr.loom.runtime.config import load_config
from brr.loom.runtime.connector import ingest
from brr.loom.runtime.desk import projects
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.loom import _ingest, _reply_context
from brr.loom.runtime.wishes import wishes, Wish
from brr.loom.runtime.wishviews import WishState
from test_wake import commit
from test_wishes import command, heard, ledger  # noqa: F401


def chat(home, ident, words, **extra):
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    person = home.root / "self/people/test"
    person.mkdir(parents=True, exist_ok=True)
    (person / "channels.toml").write_text('channels = ["mine:42"]\n')
    fields = dict(id=ident, kind="letter", to="channel:mine/42", body=words, thread="work",
                  **{"from": "mine:42"}, **extra)
    ingest(home, "mine", fields, [])
    return next(f for f in read_facts(home) if f.id == "letter:mine:" + ident)


def test_scoped_delivery_keeps_unfinished_work_and_previous_revision(ledger):
    home, seat = ledger
    wid = heard(home, seat, "Write guide and rehearse launch")
    command(home, seat, "wish", wid, "--need", "rehearse launch", "--source", "plan.md")
    ask = command(home, seat, "ask", "Sign in to the launch console?", "--for", wid)
    delivery = ("wish", wid, "--result", "url:https://example.org/guide", "--line", "Guide",
                "--deliver", "--not-yet", "1")
    command(home, seat, *delivery)
    first = wishes(read_facts(home))[wid].results[-1]["delivery_id"]
    for _ in range(2):
        chat(home, "press", "agree", wish=wid, delivery_id=first, verdict="agree", desk="{}")
    facts = read_facts(home)
    assert len([f for f in facts if f.kind == "wish.verdict"]) == 1
    found = wishes(facts)
    assert found[wid].state == "granting" and found[wid].verdict["delivery_only"]
    assert found[ask].open
    calls = calls_of([{"id": "work", "status": "open"}], found, facts)
    assert [row["wish"] for row in calls["work"]] == [ask]
    assert "on this wish" in command(home, seat, *delivery, "--replaces", "unknown", ok=False)
    command(home, seat, *delivery, "--replaces", first)
    late = chat(home, "late", "agree", wish=wid, delivery_id=first, verdict="agree", desk="{}")
    assert "verdict" not in late.data
    before = list(read_facts(home))
    assert "stale" in _reply_context(before, "work", [late])[late.id]
    for _ in range(2):
        _, rows = letters_of(before)
        row = next(w for w in rows if w["wish"] == wid)
        assert row["state"] == "delivered" and row["verdict"] is None
        previous, current = row["results"]
        assert previous["decision"] == "agree" and current["replaces"] == first
        assert previous["decision_at"] == found[wid].verdict["at"][:19] + "Z"
        assert "decision" not in current
        assert row["needs"]["open"] == 1
    assert list(read_facts(home)) == before


def test_chat_judgement_carries_one_source_across_work_and_correction(ledger):
    home, seat = ledger
    request = chat(home, "start", "Write a checklist", desk="{}")
    facts = read_facts(home)
    assert not wishes(facts)
    assert "--wish" in _reply_context(facts, "work", [request])[request.id]
    command(home, seat, "send", "--to", "thread:other", "--re", request.id,
            "--wish", "new:Prepare launch checklist", "Drafting it.")
    wid, = wishes(read_facts(home))
    reference = dict(kind="wish", thread="work", id=wid, label="checklist")
    follow = chat(home, "edit", "Include rollback", desk=json.dumps({"about": reference}))
    facts = read_facts(home)
    context = _reply_context(facts, "work", [follow])[follow.id]
    assert "no grant" in context and wid in context
    assert not wishes(facts)[wid].needs
    command(home, seat, "send", "--to", "thread:other", "--re", follow.id,
            "--wish", wid, "--need", "Include rollback", "I will include it.")
    _, rows = letters_of(read_facts(home))
    row, = rows
    assert [say["id"] for say in row["says"]] == [request.id, follow.id]
    assert row["needs"]["rows"][0]["letter"] == follow.id


def test_desk_reply_and_reference_are_not_answers_even_in_an_incremental_fold(ledger):
    home, seat = ledger
    wid = heard(home, seat, "Prepare a launch")
    ask = command(home, seat, "ask", "Proceed with the launch rehearsal?", "--for", wid)
    facts = list(read_facts(home))
    state = WishState().ingest(facts)
    for i, extra in enumerate(({}, {"wish": ask, "verdict": "agree"})):
        ident = f"letter:mine:{i}"
        letter = Fact(kind="letter", id=ident, by="loom:aaaa", data={
            "id": ident, "from": "person:test", "to": "thread:work", "desk": {},
            "re": ask, "links": [ask], "body": "Reference" if not i else "Yes", **extra})
        facts.append(letter)
        state.ingest([letter])
        assert wishes(facts)[ask].open == state.to_wishes()[ask].open == (i == 0)


def test_multiple_project_memberships_and_no_implicit_access(ledger):
    home, _ = ledger
    repo = home.root / "self"
    directory = repo / "projects"
    directory.mkdir(exist_ok=True)
    page = directory / "handbook.md"
    page.write_text("---\nthreads: [work, other, missing, work]\nresources: [manual]\ngrants: [all]\n---\n")
    commit(repo, "Project membership")
    page.write_text("---\nthreads: []\n---\n")
    threads = [{"id": "work"}, {"id": "other", "opened_for": [{"wish": "w-test"}]}]
    wish = Wish("w-test", thread="work", goal="reading")
    assert projects(home, threads, {wish.id: wish}, [{"id": "reading", "next": "One reader"}]) == [
        {"id": "handbook", "threads": ["other", "work"], "goals": [], "resources": ["manual"]},
        {"id": "reading", "threads": ["other", "work"], "goals": ["reading"], "aim": "One reader",
         "whole_threads": [], "wishes": ["w-test"]}]


def test_review_identity_survives_replay_but_changes_on_reschedule(ledger):
    home, seat = ledger
    wid = heard(home, seat, "Review first replies")
    facts = list(read_facts(home))
    goal = {"id": "readership"}
    for i, due in enumerate(("2030-01-03T00:00:00Z", "2030-01-05T00:00:00Z")):
        ident = f"wish.goal:check{i}"
        facts.append(Fact(kind="wish.goal", by="strand:s-aaaa-test", id=ident, data={
            "wish": wid, "goal": goal["id"], "expect": "One reply", "by": due,
            "because": "Test interest", "cost": "Reading only"}))
        for _ in range(2):
            [row] = goal_progress([goal], wishes(facts), {})
            [review] = row["trying"]
            assert (review["id"], review["by"], review["moved"]) == (ident, due, i)
            assert not review["sent"] and not row["judged"]


def test_cross_thread(ledger):
    home, seat = ledger
    letter = chat(home, "brief", "Make a reader handbook", desk="{}")
    assert not wishes(read_facts(home))
    command(home, seat, "send", "--to", "thread:other", "--re", letter.id,
            "--wish", "new:Prepare handbook", "Take the handbook.")
    wid, = wishes(read_facts(home))
    command(home, seat, "wish", wid, "--thread", "other")
    _ingest(home)
    facts = list(read_facts(home))
    for _ in range(2):
        data = compute(home, facts, load_config(home.root), {}, {}, person="test")
        source, = [l for l in data["thread/work"]["letters"] if l["id"] == letter.id]
        assert source["to"] == "thread:work"
        assert source["wishes"][0]["wish"] == wid and source["wishes"][0]["thread"] == "other"
        moved, = data["thread/other"]["wishes"]
        assert moved["wish"] == wid and moved["says"][0]["id"] == letter.id
        assert data["thread/work"]["wishes"] == []
        chat_rows = [l for k, page in data.items() if k.startswith("conversation/") for l in page]
        assert [l["id"] for l in chat_rows].count(letter.id) == 1
        assert any(l.get("re") == letter.id and "work" in l["threads"] for l in data["thread/other"]["letters"])
    assert list(read_facts(home)) == facts


@pytest.mark.parametrize("remaining", ["ask", "left", "with_delivery"])
def test_acceptance_preserves_linked_work_until_final_delivery(ledger, remaining):
    home, seat = ledger
    wid = heard(home, seat, "Write guide and open the reading room")
    extra = ()
    if remaining == "ask":
        ask = command(home, seat, "ask", "Sign in to unlock the room?", "--for", wid)
    elif remaining == "left":
        command(home, seat, "wish", wid, "--left", "Unlock the room")
    else:
        extra = ("--left", "Unlock the room")
    command(home, seat, "wish", wid, "--result", "url:https://example.org/guide",
            "--line", "Guide", "--deliver", *extra)
    first = wishes(read_facts(home))[wid].results[-1]["delivery_id"]
    for ident in ("press", "repeat"):
        chat(home, ident, "agree", wish=wid, delivery_id=first, verdict="agree", desk="{}")
    facts = read_facts(home)
    assert len([f for f in facts if f.kind == "wish.verdict"]) == 1
    parent = wishes(facts)[wid]
    assert parent.open and parent.verdict["delivery_only"]
    if remaining == "ask":
        assert wishes(facts)[ask].open
        chat(home, "unlock", "Signed in", wish=ask, verdict="agree", desk="{}")
        assert not wishes(read_facts(home))[ask].open
        extra = ()
    else:
        assert parent.left["steps"] == ["Unlock the room"]
        extra = ("--left", "none")
    command(home, seat, "wish", wid, "--result", "url:https://example.org/room",
            "--line", "Room open", "--deliver", *extra)
    final = wishes(read_facts(home))[wid].results[-1]["delivery_id"]
    chat(home, "finish", "agree", wish=wid, delivery_id=final, verdict="agree", desk="{}")
    facts = read_facts(home)
    assert wishes(facts)[wid].state == WishState().ingest(facts).to_wishes()[wid].state == "accepted"


def test_held_delivery_cannot_clear_steps(ledger, monkeypatch):
    from brr.loom.runtime import verify
    from test_done_is_true import FakeForge, REPO

    home, seat = ledger
    wid = heard(home, seat, "Open the room")
    command(home, seat, "wish", wid, "--left", "Unlock the room")
    monkeypatch.setattr(verify, "forge_for", lambda home: FakeForge(merged=False))
    command(home, seat, "wish", wid, "--result", f"pr:https://github.com/{REPO}/pull/7",
            "--line", "Room", "--deliver", "--left", "none", ok=False)
    assert wishes(read_facts(home))[wid].left["steps"][-1] == "Unlock the room"


def test_shared_inbox_goal_membership_tracks_descendants_and_explicit_threads(ledger):
    home, _ = ledger
    repo = home.root / "self"
    directory = repo / "projects"
    directory.mkdir(exist_ok=True)
    (directory / "group.md").write_text("---\nthreads: [work]\ngoals: [a]\n---\n")
    commit(repo, "Group one goal with a whole thread")
    rows = [Wish("w-a", goal="a"), Wish("w-b", goal="b"), Wish("w-third"),
            Wish("w-child", parent="w-a"), Wish("w-ask", parent="w-child", sender="resident")]
    for w in rows:
        w.thread = "inbox"
    groups = projects(home, [{"id": "inbox"}, {"id": "work"}], {w.id: w for w in rows},
                      [{"id": name, "next": name} for name in ("a", "b")])
    assert groups == [
        {"id": "group", "threads": ["inbox", "work"], "goals": ["a"],
         "whole_threads": ["work"], "wishes": ["w-a", "w-ask", "w-child"]},
        {"id": "b", "threads": ["inbox"], "goals": ["b"], "aim": "b",
         "whole_threads": [], "wishes": ["w-b"]}]
