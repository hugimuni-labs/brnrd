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
