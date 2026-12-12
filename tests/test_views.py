"""The view contract (src/brr/loom/runtime/views.py): its web copy is current, the design's example is a valid view, and
each rule a client relies on is refused when broken."""

from __future__ import annotations

import copy

import pytest

from brr import marks
from brr.loom.runtime import views


def example() -> dict:
    """The example of threads/server-ui/design.md section 2: one ask with a Yes and a Reply."""
    return {
        "view": "yours",
        "v": 1,
        "at": "2026-12-08T21:40:00Z",
        "title": "Yours",
        "sections": [
            {
                "id": "goal:example",
                "title": "A goal",
                "rows": [
                    {
                        "key": "call:w-example0001:",
                        "kind": "ask",
                        "mark": {"kind": "ask", "state": "open"},
                        "title": "Ship the pricing page?",
                        "line": "first: holds the example goal; open since 3 days",
                        "at": "2026-12-05T10:00:00Z",
                        "moved_at": "2026-12-08T09:12:00Z",
                        "open": {"view": "thread", "id": "pricing-words"},
                        "actions": [
                            {
                                "id": "yes",
                                "label": "Yes",
                                "style": "primary",
                                "post": "/v1/loom/letters",
                                "body": {"wish": "w-example0001", "ask_action": "done"},
                                "hides": True,
                            },
                            {"id": "reply", "label": "Reply", "compose": {"wish": "w-example0001"}},
                        ],
                    }
                ],
            }
        ],
    }


def test_the_web_copy_is_the_contract():
    assert views.TS_PATH.read_text(encoding="utf-8") == views.render_ts(), "run: python -m brr.loom.runtime.views"


def test_the_web_copy_declares_every_shape_and_field():
    ts = views.render_ts()
    for shape, fields in views.SHAPES.items():
        assert f"export interface {shape} {{" in ts
        for f in fields:
            assert f"\t{f.name}{'' if f.required else '?'}: " in ts


def test_the_designs_example_is_a_valid_view():
    assert views.problems(example()) == []


def test_a_bare_row_and_an_empty_view_are_valid():
    v = example()
    v["sections"][0]["rows"] = [{"key": "k", "kind": "thread", "mark": {"kind": "thread", "state": "one"}, "title": "t"}]
    assert views.problems(v) == []
    v["sections"] = []
    assert views.problems(v) == []


def test_every_field_type_names_a_scalar_or_a_shape():
    for fields in views.SHAPES.values():
        for f in fields:
            base = f.type.removesuffix("[]")
            assert base in views.SHAPES or base in views._SCALAR, f"{f.name}: {f.type}"


def broken(edit) -> list[str]:
    v = example()
    edit(v)
    return views.problems(v)


def row(v: dict) -> dict:
    return v["sections"][0]["rows"][0]


@pytest.mark.parametrize(
    "edit, says",
    [
        (lambda v: v.pop("title"), "view.title: is missing"),
        (lambda v: v.update(extra=1), "view.extra: is not a field of View"),
        (lambda v: v.update(v="1"), "view.v: is not int"),
        (lambda v: v.update(v=True), "view.v: is not int"),
        (lambda v: v.update(v=2), "view.v: 2 is not 1"),
        (lambda v: v.update(view="home"), "view.view: 'home' is not one of"),
        (lambda v: v.update(at="2026-12-08 21:40"), "is not a UTC time ending in Z"),
        (lambda v: v.update(at="2026-12-08T21:40:00+01:00"), "is not a UTC time ending in Z"),
        (lambda v: v.update(sections={}), "view.sections: is not a list"),
        (lambda v: row(v).pop("mark"), "rows[0].mark: is missing"),
        (lambda v: row(v).update(colour="#d33"), "rows[0].colour: is not a field of Row"),
        (lambda v: row(v)["mark"].update(colour="#d33"), "mark.colour: is not a field of Mark"),
        (lambda v: row(v)["mark"].update(state="maybe"), "rows[0].mark: ask/maybe is not in the mark table"),
        (lambda v: row(v)["mark"].update(kind="star"), "rows[0].mark: star/open is not in the mark table"),
        (lambda v: row(v)["open"].update(view="settings"), "open.view: 'settings' is not thread"),
        (lambda v: v["sections"][0]["rows"].append(copy.deepcopy(row(v))), "rows[1].key: 'call:w-example0001:' is not unique"),
        (lambda v: row(v)["actions"][1].update(id="yes"), "actions[1].id: 'yes' is not unique in the row"),
        (lambda v: row(v)["actions"][0].pop("post"), "actions[0]: needs exactly one of post and compose"),
        (lambda v: row(v)["actions"][1].update(post="/x"), "actions[1]: needs exactly one of post and compose"),
        (lambda v: row(v)["actions"][1].update(hides=True), "actions[1]: body and hides go with post"),
        (lambda v: row(v)["actions"][0].update(post="https://x/y"), "post: 'https://x/y' is not a path"),
        (lambda v: row(v)["actions"][0].update(style="red"), "style: 'red' is not one of"),
        (lambda v: row(v)["actions"][0].update(body="done"), "actions[0].body: is not object"),
    ],
)
def test_a_broken_rule_is_named_with_its_path(edit, says):
    found = broken(edit)
    assert any(says in p for p in found), found


def test_not_an_object_is_one_problem():
    assert views.problems([]) == ["view: is not an object"]


def test_every_mark_of_the_table_is_accepted():
    for kind, k in marks.KINDS.items():
        for state in k["states"]:
            v = example()
            row(v)["mark"] = {"kind": kind, "state": state}
            assert views.problems(v) == [], (kind, state)


# view/yours, built by the loom (board.yours_view) and held to the board the web's focusLists is held to.

FIXTURE = views.TS_PATH.parent / "board" / "yours.fixture.json"


def _yours(fx: dict | None = None) -> tuple[dict, dict]:
    import json
    from types import SimpleNamespace

    from brr.loom.runtime.board import yours_view

    fx = fx or json.loads(FIXTURE.read_text(encoding="utf-8"))
    told = {w["wish"]: SimpleNamespace(id=w["wish"], goal=w.get("goal"), parent=w.get("parent")) for w in fx["wishes"]}
    return yours_view(fx["threads"], told), fx


def test_yours_gives_the_shared_fixture_the_lists_focus_lists_gives():
    view, fx = _yours()
    assert views.problems(view) == []
    rows = {s["id"]: s["rows"] for s in view["sections"]}
    # The web hides a call its own pending letter answers; the view sends it with an action that hides it.
    pending = {letter["wish"] for letter in fx["pending"]}
    for sid in ("asks", "judge"):
        got = [{"wish": r["key"].split(":")[1], "thread": r["open"]["id"], **({"goal": r["goal"]} if "goal" in r else {})}
               for r in rows[sid] if r["key"].split(":")[1] not in pending]
        assert got == fx["expect"][sid], sid
    sent = next(r for r in rows["asks"] if r["key"] == "call:w-sent:")
    assert sent["actions"][0]["hides"] is True


def test_yours_rows_carry_what_the_web_card_does():
    view, _ = _yours()
    assert [s["id"] for s in view["sections"]] == ["asks", "judge"]
    ask = next(r for r in view["sections"][0]["rows"] if r["key"] == "call:w-growth:")
    assert ask["mark"] == {"kind": "ask", "state": "open"} and ask["line"] == "holds the growth goal"
    # board-lens rule 3: no done; each named choice sends its words, and other opens the box on the ask
    first, second, other = ask["actions"]
    assert first["post"] == "/v1/loom/letters" and first["hides"] is True and first["style"] == "primary"
    assert first["body"] == {"body": "all four &w-growth", "wish": "w-growth", "verdict": "agree"}
    assert second["label"] == "only the first two" and "style" not in second
    assert other == {"id": "answer", "label": "other", "compose": {"wish": "w-growth", "verdict": "agree"}}
    live = next(r for r in view["sections"][0]["rows"] if r["key"] == "call:w-live:")
    assert live["moved_at"] == "2026-12-01T08:00:00Z", "his later letter on it is its last move"
    assert "line" not in live, "no why line without a goal"
    assert [(a["id"], a["label"]) for a in live["actions"]] == [("answer", "reply")], "a reply always has its button"
    sent = view["sections"][0]["rows"][2]
    assert [a["label"] for a in sent["actions"]] == ["done"], "a press keeps one button named by what it does"
    verdict = view["sections"][1]["rows"][0]
    assert verdict["key"] == "call:w-goal:d-1" and verdict["mark"] == {"kind": "delivery", "state": "open"}
    assert verdict["line"] == "research.md" and verdict["actions"][0]["body"]["delivery_id"] == "d-1"
    assert view["at"] == "2026-12-01T08:00:00Z", "the newest moment a row shows, not the clock"


def test_an_empty_yours_has_no_sections_and_a_still_time():
    view, _ = _yours({"threads": [{"id": "a", "board": {}}], "wishes": []})
    assert views.problems(view) == []
    assert view["sections"] == [] and view["at"] == views.EPOCH


# view/work, built by the loom (board.work_view) and held to the board the web's workLists is held to.

WORK_FIXTURE = views.TS_PATH.parent / "board" / "work.fixture.json"


def _work() -> tuple[dict, dict]:
    import json

    from brr.loom.runtime.board import work_view

    fx = json.loads(WORK_FIXTURE.read_text(encoding="utf-8"))
    return work_view(fx["threads"], fx["wishes"], fx["inbox"]), fx


def test_work_gives_the_shared_fixture_the_lists_work_lists_gives():
    view, fx = _work()
    assert views.problems(view) == []
    rows = {s["id"]: s["rows"] for s in view["sections"]}
    for sid in ("live", "quiet", "settled"):
        assert [r["key"].removeprefix("thread:") for r in rows[sid]] == fx["expect"][sid], sid
    words = {r["title"]: r["line"].split(" · ")[0] for s in view["sections"] for r in s["rows"]}
    assert words == fx["expect"]["words"]


def test_work_rows_carry_what_the_web_row_does():
    view, _ = _work()
    assert [(s["id"], s["title"]) for s in view["sections"]] == [("live", "Threads"), ("quiet", "Quiet"),
                                                                 ("settled", "Settled")]
    rows = {r["title"]: r for s in view["sections"] for r in s["rows"]}
    assert "inbox" not in rows, "the inbox is the chat, not a row of Work"
    new = rows["new-seat"]
    assert new["mark"] == {"kind": "thread", "state": "one"} and new["open"] == {"view": "thread", "id": "new-seat"}
    assert new["line"] == "working · #12 merged", "the newest activity is the row's headline"
    assert new["moved_at"] == "2026-12-10T09:30:00Z" and new["at"] == "2026-12-02T00:00:00Z"
    assert rows["old-seat"]["line"] == "working · An older seat", "the title when nothing happened"
    assert rows["stalled"]["line"] == "waiting · work left"
    assert view["at"] == "2026-12-10T11:00:00Z", "the newest moment a row shows, not the clock"


def test_a_work_time_with_an_offset_is_sent_in_utc_and_a_bad_one_left_out():
    from brr.loom.runtime.board import work_view

    view = work_view([{"id": "a", "opened_at": "2026-12-10T12:00:00+01:00", "last_at": "soon"}], [], "inbox")
    assert views.problems(view) == []
    row = view["sections"][0]["rows"][0]
    assert row["at"] == row["moved_at"] == "2026-12-10T11:00:00Z"



# view/made, built by the loom (board.made_view) and held to the ledger the web's judgedDeliveries is held to.

MADE_FIXTURE = views.TS_PATH.parent / "board" / "made.fixture.json"


def _made() -> tuple[dict, dict]:
    import json

    from brr.loom.runtime.board import made_view

    fx = json.loads(MADE_FIXTURE.read_text(encoding="utf-8"))
    return made_view(fx["wishes"], fx["letters"], fx["inbox"]), fx


def test_made_gives_the_shared_fixture_the_rows_judged_deliveries_gives():
    view, fx = _made()
    assert views.problems(view) == []
    assert [r["key"] for s in view["sections"] for r in s["rows"]] == fx["expect"]["keys"]
    assert {s["id"]: [r["key"] for r in s["rows"]] for s in view["sections"]} == fx["expect"]["days"]
    assert {r["key"]: r["mark"]["state"] for s in view["sections"] for r in s["rows"]} == fx["expect"]["verdicts"]


def test_made_rows_carry_what_the_web_row_does():
    view, _ = _made()
    assert [(s["id"], s["title"]) for s in view["sections"]] == [("2026-12-10", "10 Dec"), ("2026-12-09", "9 Dec")]
    rows = {r["key"]: r for s in view["sections"] for r in s["rows"]}
    closed = rows["made:d4"]
    assert closed["kind"] == "closed" and closed["line"] == "brnrd closed it · pr:4 merged"
    assert closed["title"] == "fixed" and closed["open"] == {"view": "thread", "id": "fixes"}
    page = rows["made:d1"]
    assert page["kind"] == "delivery" and page["line"] == "agreed" and page["goal"] == "growth"
    assert page["mark"] == {"kind": "verdict", "state": "agree"} and page["moved_at"] == "2026-12-10T09:00:00Z"
    note = rows["made:w-dropped2026-12-09T10:00:00Z"]
    assert note["title"] == "a note", "the wish's line when the result has none"
    assert note["open"] == {"view": "thread", "id": "inbox"}, "a wish with no thread opens the conversation"
    assert view["at"] == "2026-12-10T14:00:00Z", "the newest moment a row shows (the page sent last), not the clock"


def test_made_lists_what_my_letters_carried_to_a_person_once_each():
    view, fx = _made()
    rows = {r["key"]: r for s in view["sections"] for r in s["rows"]}
    got = {key: {"kind": r["kind"], "title": r["title"], **({"url": r["url"]} if "url" in r else {}),
                 "letter": r["letter"], "thread": r["open"]["id"]}
           for key, r in rows.items() if r["mark"] == {"kind": "letter", "state": "res"}}
    assert got == fx["expect"]["sent"]
    page = next(k for k in got if k.startswith("made:page:"))
    assert rows[page]["at"] == "2026-12-10T14:00:00Z", "a page sent twice is one row, at its latest send"
    assert not any(k.endswith("/a.png") and "shots" not in k for k in rows), "a judged delivery names a.png: one row"


def test_made_reads_a_page_title_and_a_self_heading_and_says_a_page_is_gone(tmp_path):
    from brr.loom.runtime.board import made_look, made_view
    from brr.loom.runtime.home import Home

    from brr.daemon2.facts import Fact

    token, gone = "p" * 43, "q" * 43
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / ("a" * 64)).write_text("<html><title>Where the buyers &amp; sellers are</title></html>")
    (tmp_path / "self" / ".git").mkdir(parents=True)
    (tmp_path / "self" / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/o/self.git\n')
    (tmp_path / "self" / "threads" / "x").mkdir(parents=True)
    (tmp_path / "self" / "threads" / "x" / "design.md").write_text("---\nid: x\n---\n# The design, decided\n\nbody\n")
    facts = [Fact(kind="page", by="strand:s", id="page:1", data={"thread": "t", "name": "buyers", "sha": "a" * 64,
                                                                  "token": token, "made": "2099-01-01T00:00:00Z"}),
             Fact(kind="page", by="strand:s", id="page:2", data={"thread": "t", "name": "old", "sha": "a" * 64,
                                                                  "token": gone, "made": "2020-01-01T00:00:00Z"})]
    letters = [{"id": "r1", "at": "2026-12-10T14:00:00Z", "to": "channel:x/1", "threads": ["t"],
                "body": f"Ready: https://brnrd.dev/p/{token} and https://brnrd.dev/p/{gone}\n"
                        "https://github.com/o/self/blob/main/threads/x/design.md "
                        "https://github.com/o/self/blob/main/../../etc/passwd.md "
                        "https://github.com/o/other/blob/main/threads/x/design.md"}]
    view = made_view([], letters, "inbox", made_look(Home(tmp_path), facts))
    assert views.problems(view) == []
    rows = {r["key"]: r for s in view["sections"] for r in s["rows"]}
    assert rows[f"made:page:{token}"]["title"] == "Where the buyers & sellers are"
    assert "line" not in rows[f"made:page:{token}"]
    old = rows[f"made:page:{gone}"]
    assert old["line"] == "page expired" and "url" not in old, "a gone page opens its letter, not a dead link"
    assert rows["made:file:o/self/threads/x/design.md"]["title"] == "The design, decided"
    assert rows["made:file:o/other/threads/x/design.md"]["title"] == "design.md", "another repo's file is not read"
    assert rows["made:file:o/self/../../etc/passwd.md"]["title"] == "passwd.md", "a path out of the self is not read"

    # A letter is kept forever: a path no file can have still gives a row, and the view still builds.
    odd = [{"id": "r2", "at": "2026-12-10T15:00:00Z", "to": "channel:x/1",
            "body": "https://github.com/o/self/blob/main/a\x00b.md and https://github.com/o/self/blob/main/"
                    + "n" * 300 + ".md"}]
    view = made_view([], odd, "inbox", made_look(Home(tmp_path), facts))
    assert views.problems(view) == [] and sum(len(s["rows"]) for s in view["sections"]) == 2


def test_an_empty_made_has_no_sections_and_a_still_time():
    from brr.loom.runtime.board import made_view

    view = made_view([], [], "inbox")
    assert views.problems(view) == [] and view["sections"] == [] and view["at"] == views.EPOCH

@pytest.mark.parametrize("post", ["//evil.example/x", "/\\evil.example/x", "https://evil.example/x", "letters"])
def test_a_post_to_another_host_is_refused(post):
    view = example()
    view["sections"][0]["rows"][0]["actions"][0]["post"] = post
    assert any("is not a path on this host" in p for p in views.problems(view))


def test_the_pusher_sends_view_parts():
    import threading
    from types import SimpleNamespace

    from brr.loom.runtime import board

    started = []
    held = SimpleNamespace(parts={"index": {}, "view/yours": {}}, hashes={"index": "h1", "view/yours": "h2"},
                           changed=threading.Condition(), home=SimpleNamespace(root=None))
    pusher = board.Pusher(held)

    class Thread:
        def __init__(self, target, args, **_):
            started.append(args[2])

        def start(self):
            pass

        def is_alive(self):
            return False

    import brr.loom.runtime.gates as gates
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gates, "state_dir", lambda root, config: "gate")
        mp.setattr(board.threading, "Thread", Thread)
        pusher.step(None)
    assert started == [{"index": "h1", "view/yours": "h2"}]


def test_a_parked_ask_with_no_time_and_a_key_twice_still_make_a_view():
    view, _ = _yours({"threads": [
        {"id": "a", "board": {"calls": [{"kind": "ask", "wish": "w-p", "line": "", "at": ""}]}},
        {"id": "b", "board": {"calls": [{"kind": "ask", "wish": "w-p", "line": "again", "at": "2026-12-01T00:00:00Z"}]}},
    ], "wishes": []})
    assert views.problems(view) == []
    (row,) = view["sections"][0]["rows"]
    assert row["open"]["id"] == "b", "a dated ask precedes an undated duplicate"
    assert row["title"] == "again" and row["at"] == row["moved_at"] == "2026-12-01T00:00:00Z"
    assert view["at"] == "2026-12-01T00:00:00Z"


def test_counts_are_rows_moved_since_the_tab_was_opened():
    from datetime import datetime, timezone

    def row(key, **at):
        return {"key": key, "kind": "ask", "mark": {"kind": "ask", "state": "open"}, "title": key, **at}

    yours = {"view": "yours", "v": 1, "at": views.EPOCH, "title": "Yours", "sections": [
        {"id": "asks", "title": "Asks", "rows": [row("a", moved_at="2026-12-10T10:00:00Z"),
                                                  row("b", at="2026-12-10T12:00:00.5Z"),
                                                  row("c")]}]}
    seen = datetime(2026, 12, 10, 11, tzinfo=timezone.utc)
    assert views.counts({"yours": yours}, {}) == {"yours": 3}, "never opened: every row"
    assert views.counts({"yours": yours}, {"yours": seen}) == {"yours": 1}, "b moved after, a before, c has no time"
    assert views.counts({"yours": yours}, {"work": seen}) == {"yours": 3}
    assert views.counts({}, {}) == {}, "no view held, no badge"
    late = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    assert views.counts({"yours": yours}, {"yours": late}) == {"yours": 1}, "a fraction of a second is later"


def test_yours_asks_newest_first_even_when_rank_or_touch_favours_old():
    calls = [
        {"kind": "ask", "wish": "old", "line": "old", "at": "2026-11-01T00:00:00Z", "rank": 1,
         "touched_at": "2026-12-12T00:00:00Z"},
        {"kind": "ask", "wish": "new", "line": "new", "at": "2026-12-11T00:00:00Z", "rank": 99},
        {"kind": "ask", "wish": "undated", "line": "undated", "at": "", "rank": 0},
    ]
    view, _ = _yours({"threads": [{"id": "t", "board": {"calls": calls}}], "wishes": []})
    assert [r["title"] for r in view["sections"][0]["rows"]] == ["new", "old", "undated"]
    assert view["sections"][0]["rows"][0]["at"] == "2026-12-11T00:00:00Z"
