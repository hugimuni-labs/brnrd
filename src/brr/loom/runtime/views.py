"""The view contract: the one JSON shape the loom sends any client (web, phone, desktop) to draw a list screen.

A view is a part the loom will compute next to the others (``view/yours``, ``view/work``, ``view/made``), on the same
hash, push, ETag and SSE path. A client knows five shapes and nothing else: view, section, row, action, mark. It draws
them in the order sent and never decides what they say. The design is threads/server-ui/design.md section 2 in the
resident's self.

This file is the contract's only source. ``SHAPES`` lists every field of every shape; ``problems`` checks a view against
it, and ``python -m brr.loom.runtime.views`` writes the same shapes to ``src/frontend/src/lib/views.gen.ts``.
``tests/test_views.py`` fails when that file differs. No view is sent yet: this is step 1 of the design's section 3.

Rules a client keeps, so an old app reads a newer loom:

- ``v`` is the major version. Adding a field, a row ``kind`` or a mark does not change it; a field that changes meaning
  does, and then the loom sends both ``view/<name>`` and ``view/<name>@2`` for a while.
- Unknown row ``kind``: draw ``title`` and ``line`` as plain text, with the mark if known. Unknown mark: a plain dot.
  Unknown action, or one with neither ``post`` nor ``compose``: leave it out. Unknown field: ignore it.
- ``key`` is stable across pushes; counters, selection and hiding after an answer use it.
- ``title`` and ``line`` are final words. Order is the order in the JSON. No colour is ever sent as a value: ``mark``
  names a kind and state of ``brr.marks``, and the client looks it up in its generated copy.
- An action is data: POST ``body`` to ``post``, or open the composer with ``compose``. ``hides``: after the POST, hide
  the row until the next view arrives.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from brr import marks

VERSION = 1

# The list screens a view draws, each a part named view/<name>.
VIEWS = ("yours", "work", "made")

# How an action's button is drawn.
STYLES = ("primary", "plain")


class Field(NamedTuple):
    name: str
    type: str  # "str", "int", "bool", "time" (UTC ISO-8601 ending in Z), "object", a shape, or "<shape>[]"
    required: bool
    doc: str


SHAPES: dict[str, tuple[Field, ...]] = {
    "View": (
        Field("view", "str", True, "the view's name, one of VIEWS"),
        Field("v", "int", True, "the contract's major version"),
        Field("at", "time", True, "the newest moment a row shows (EPOCH when empty), so an unchanged view keeps its hash"),
        Field("title", "str", True, "the screen's title"),
        Field("sections", "Section[]", True, "in the order drawn"),
    ),
    "Section": (
        Field("id", "str", True, "stable across pushes"),
        Field("title", "str", True, "the section's heading"),
        Field("rows", "Row[]", True, "in the order drawn"),
    ),
    "Row": (
        Field("key", "str", True, "stable across pushes, unique in the view"),
        Field("kind", "str", True, "what the row is; an unknown kind is drawn as plain text"),
        Field("mark", "Mark", True, "a kind and state of the mark table"),
        Field("title", "str", True, "final words"),
        Field("line", "str", False, "final words, under the title"),
        Field("at", "time", False, "when the thing began"),
        Field("moved_at", "time", False, "when it last moved"),
        Field("goal", "str", False, "the goal it holds up, by name; a client may group rows by it"),
        Field("open", "Open", False, "where a tap goes"),
        Field("url", "str", False, "the thing itself at its own address (a page, a file): a tap opens it, not open"),
        Field("letter", "str", False, "the letter that carried the thing, by id; its trail opens there"),
        Field("actions", "Action[]", False, "buttons under the row, in order"),
    ),
    "Mark": (
        Field("kind", "str", True, "a kind of brr.marks.KINDS"),
        Field("state", "str", True, "a state of that kind"),
    ),
    "Open": (
        Field("view", "str", True, "the screen to open; for now only thread, the web thread page"),
        Field("id", "str", True, "what to open in it"),
    ),
    "Action": (
        Field("id", "str", True, "unique in its row"),
        Field("label", "str", True, "the button's words"),
        Field("style", "str", False, "one of STYLES; plain when absent"),
        Field("post", "str", False, "a path to POST body to"),
        Field("body", "object", False, "sent as is with post"),
        Field("hides", "bool", False, "after the POST, hide the row until the next view"),
        Field("compose", "object", False, "open the composer with these fields, instead of a POST"),
    ),
}

EPOCH = "1970-01-01T00:00:00Z"

_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
_SCALAR: dict[str, tuple[type, ...]] = {"str": (str,), "int": (int,), "bool": (bool,), "time": (str,), "object": (dict,)}


def problems(view: Any) -> list[str]:
    """Every way *view* breaks the contract, each as one line naming its path; an empty list is a valid view.

    The loom checks what it sends against this. A client does not: it follows the rules in this module's head.
    """
    out: list[str] = []
    _check("View", view, "view", out)
    if out:
        return out
    if view["view"] not in VIEWS:
        out.append(f"view.view: {view['view']!r} is not one of {VIEWS}")
    if view["v"] != VERSION:
        out.append(f"view.v: {view['v']} is not {VERSION}")
    keys: set[str] = set()
    for si, section in enumerate(view["sections"]):
        for ri, row in enumerate(section["rows"]):
            at = f"view.sections[{si}].rows[{ri}]"
            if row["key"] in keys:
                out.append(f"{at}.key: {row['key']!r} is not unique in the view")
            keys.add(row["key"])
            kind, state = row["mark"]["kind"], row["mark"]["state"]
            if state not in marks.KINDS.get(kind, {}).get("states", {}):
                out.append(f"{at}.mark: {kind}/{state} is not in the mark table")
            if "open" in row and row["open"]["view"] != "thread":
                out.append(f"{at}.open.view: {row['open']['view']!r} is not thread")
            ids: set[str] = set()
            for ai, action in enumerate(row.get("actions", [])):
                aat = f"{at}.actions[{ai}]"
                if action["id"] in ids:
                    out.append(f"{aat}.id: {action['id']!r} is not unique in the row")
                ids.add(action["id"])
                if ("post" in action) == ("compose" in action):
                    out.append(f"{aat}: needs exactly one of post and compose")
                if "post" not in action and ("body" in action or "hides" in action):
                    out.append(f"{aat}: body and hides go with post")
                # "//host" and "/\\host" are read by a browser as another host, not a path on this one.
                if "post" in action and (not action["post"].startswith("/") or action["post"][1:2] in {"/", "\\"}):
                    out.append(f"{aat}.post: {action['post']!r} is not a path on this host")
                if action.get("style", "plain") not in STYLES:
                    out.append(f"{aat}.style: {action['style']!r} is not one of {STYLES}")
    return out


def _check(shape: str, value: Any, at: str, out: list[str]) -> None:
    if not isinstance(value, dict):
        out.append(f"{at}: is not an object")
        return
    fields = {f.name: f for f in SHAPES[shape]}
    for name in value.keys() - fields.keys():
        out.append(f"{at}.{name}: is not a field of {shape}")
    for f in SHAPES[shape]:
        if f.name not in value:
            if f.required:
                out.append(f"{at}.{f.name}: is missing")
            continue
        _check_type(f.type, value[f.name], f"{at}.{f.name}", out)


def _check_type(type_: str, value: Any, at: str, out: list[str]) -> None:
    if type_.endswith("[]"):
        if not isinstance(value, list):
            out.append(f"{at}: is not a list")
            return
        for i, item in enumerate(value):
            _check_type(type_[:-2], item, f"{at}[{i}]", out)
    elif type_ in SHAPES:
        _check(type_, value, at, out)
    elif not isinstance(value, _SCALAR[type_]) or (type_ == "int" and isinstance(value, bool)):
        out.append(f"{at}: is not {type_}")
    elif type_ == "time" and not _TIME.fullmatch(value):
        out.append(f"{at}: {value!r} is not a UTC time ending in Z")


#: Whose "last seen" a counter reads: the person, shared by every screen (design §4, the answer to §7 question 1).
#: The store keeps a client column anyway, so counting per screen later changes only this value.
SEEN_BY = "*"


def _instant(stamp: Any) -> datetime | None:
    if not isinstance(stamp, str) or not _TIME.fullmatch(stamp):
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def counts(views: dict[str, Any], seen: dict[str, datetime]) -> dict[str, int]:
    """The badge on each tab: rows of a held view that moved after the person last opened that tab (design §4).

    ``views`` maps a name of ``VIEWS`` to its view; ``seen`` maps a name to an aware UTC time. A row moved when its
    ``moved_at`` (else ``at``) is later than seen; a row with neither never counts once its tab was opened. A tab never
    opened counts every row. Only the views given are counted, so a loom that does not send ``view/work`` has no
    count for it. Both servers count with this, so a badge reads the same on the loopback and on brnrd.dev.
    """
    out = {}
    for name in VIEWS:
        view = views.get(name)
        if not isinstance(view, dict):
            continue
        since = seen.get(name)
        n = 0
        for section in view.get("sections") or ():
            for row in section.get("rows") or ():
                moved = _instant(row.get("moved_at") or row.get("at"))
                if since is None or (moved is not None and moved > since):
                    n += 1
        out[name] = n
    return out


TS_PATH = Path(__file__).resolve().parents[3] / "frontend" / "src" / "lib" / "views.gen.ts"

_TS = {"str": "string", "int": "number", "bool": "boolean", "time": "string", "object": "Record<string, unknown>"}


def render_ts() -> str:
    """The contract as TypeScript, the web client's copy. Written by ``python -m brr.loom.runtime.views``."""
    lines = [
        "// Generated by `python -m brr.loom.runtime.views` from src/brr/loom/runtime/views.py, the view contract."
        " Do not edit.",
        f"export const VERSION = {VERSION};",
        f"export const VIEWS = {json.dumps(list(VIEWS))} as const;",
        f"export const STYLES = {json.dumps(list(STYLES))} as const;",
    ]
    for shape, fields in SHAPES.items():
        lines.append(f"export interface {shape} {{")
        for f in fields:
            base = f.type.removesuffix("[]")
            ts = (base if base in SHAPES else _TS[base]) + ("[]" if f.type.endswith("[]") else "")
            lines.append(f"\t/** {f.doc} */")
            lines.append(f"\t{f.name}{'' if f.required else '?'}: {ts};")
        lines.append("}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    TS_PATH.write_text(render_ts(), encoding="utf-8")
    sys.stdout.write(f"wrote {TS_PATH}\n")
