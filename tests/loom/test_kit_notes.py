"""A kit's skill is named at the moment its work matches, through the real hook and the real letter path."""
from __future__ import annotations

import json

from brr.loom.runtime import jack, kit_notes, notes
from brr.loom.runtime.jack import attend_letters, execute
from brr.loom.runtime.ledger import read_facts

from test_notes import _body, _call, _context
from test_project_repos import _kill

COMMIT = "a" * 40
SKILL = '''---
name: cold-email
description: "When the user wants cold outbound: cold emails, follow-ups, deliverability, reviews. For lists, see prospecting."
---

# SECRET-BODY never leaves this file
'''


def _kit(home) -> str:
    target = home.root / "kits" / "growth" / COMMIT
    (target / "skills" / "cold-email").mkdir(parents=True)
    (target / "skills" / "cold-email" / "SKILL.md").write_text(SKILL)
    (target / "LICENSE").write_text("MIT")
    (target / "manifest.json").write_text(json.dumps({
        "version": 1, "id": "growth", "description": "Draft outreach and research customers",
        "source": {"url": "https://github.com/a/b", "commit": COMMIT, "license": "MIT"},
        "skills": [{"id": "cold-email", "files": ["skills/cold-email/SKILL.md"]}],
        "hands": [], "mcp_servers": [], "requirements": {}, "script_count": 0,
        "review": {"state": "read", "by": "t", "at": "2026-12-01T00:00:00Z", "notes": "read"},
    }))
    return str(target / "skills" / "cold-email" / "SKILL.md")


def _letter(room, body: str) -> None:
    """The loom's boundary file with one new owed letter, as ``render_boundary`` writes it."""
    boundary = room / "port" / "in" / "boundary.md"
    text = boundary.read_text()
    header = text.splitlines()[0]
    strand, gen = header.split()[2], header.split()[4]
    boundary.write_text(
        f"<!-- port {strand} gen {gen} · owed x/new1 -->\n"
        f"status: thread work\nowed:\n- x/new1 · from x · reply thread:inbox — {body}\n")


def test_a_matching_command_shows_the_skill_once_and_never_its_body(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        path = _kit(home)
        assert "kit growth" not in _context(execute("pre", room, _call("ls -la")))
        said = _context(execute("pre", room, _call("npm run cold-email")))
        assert (f"kit growth has a skill for this: cold-email (kit: Draft outreach and research customers)"
                f" · open {path}") in said
        assert "SECRET-BODY" not in said and "When the user" not in said
        assert "kit growth" not in _context(execute("pre", room, _call("npm run cold-email")))
        # Another session in the same gen has heard it too: once per body generation.
        assert "kit growth" not in _context(execute("pre", room, _call("npm run cold-email", session="s2")))
    finally:
        _kill(read_facts(home))


def test_a_letter_whose_words_match_shows_the_skill(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        path = _kit(home)
        execute("start", room, "{}")
        _letter(room, "Please write cold emails to these twelve people.")
        said = _context(execute("post", room, _call("ls", event="PostToolUse")))
        assert "cold emails to these twelve" in said
        assert f"open {path}" in said and "SECRET-BODY" not in said
        assert "kit growth" not in _context(execute("pre", room, _call("npm run cold-email")))
    finally:
        _kill(read_facts(home))


def test_a_letter_at_boot_and_a_wish_line_are_matched(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        _kit(home)
        readme = room / "self" / "threads" / "work" / "README.md"
        readme.parent.mkdir(parents=True, exist_ok=True)
        readme.write_text('---\nid: work\nwish-w-1: "Improve our follow-ups"\n---\n# work\n')
        assert "kit growth has a skill" in execute("start", room, "{}")
    finally:
        _kill(read_facts(home))


def test_phrases_come_from_the_declared_name_and_list_not_lone_ordinary_words():
    got = kit_notes.phrases("cold-email", kit_notes._front(SKILL))
    assert {"cold-email", "cold email", "cold emails", "follow-ups"} <= set(got)
    assert "reviews" not in got and "deliverability" not in got
    note = notes.Note("p", "h", got)
    assert notes.touched([note], notes.prose_act("please review the diff")) == []
    assert notes.touched([note], notes.prose_act("Draft a Cold Email today"))


def test_a_letter_that_arrives_at_attend_shows_the_skill(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        _kit(home)
        execute("start", room, "{}")
        _letter(room, "How is our cold email going?")
        assert "kit growth has a skill" in attend_letters(room)
    finally:
        _kill(read_facts(home))


def test_a_letter_that_wakes_a_stopped_body_shows_the_skill(tmp_path, monkeypatch):
    home, room = _body(tmp_path, monkeypatch)
    try:
        _kit(home)
        execute("start", room, "{}")
        _letter(room, "How is our cold email going?")
        monkeypatch.setattr(jack, "_stop_block", lambda *args, **kw: "")
        monkeypatch.setattr(jack, "_rest_hold", lambda *args, **kw: "")
        said = execute("stop", room, "{}")
        assert "How is our cold email going?" in said and "kit growth has a skill" in said
    finally:
        _kill(read_facts(home))
