"""A boundary render reads main once, however many wishes are parked."""

from pathlib import Path
from types import SimpleNamespace

from brr.loom.runtime import lifecycle
from brr.loom.runtime.ledger import read_facts
from brr.loom.runtime.loom import _render_boundary
from test_waits import park
from test_wishes import heard, ledger  # noqa: F401

REPO = "hugimuni-labs/brnrd"


def _reads(home, room, monkeypatch):
    """How often one render stats main's ref files and asks whether the self has history."""
    counts = {"ref": 0, "git": 0}
    stat, exists = lifecycle._ref_stat, Path.exists

    def counted_stat(path):
        counts["ref"] += 1
        return stat(path)

    def counted_exists(path, *args, **kwargs):
        if path == home.root / "self" / ".git":
            counts["git"] += 1
        return exists(path, *args, **kwargs)

    context = SimpleNamespace(thread="work", fuel="", why=None, shell="fake")
    facts = read_facts(home)
    with monkeypatch.context() as patch:
        patch.setattr(lifecycle, "_ref_stat", counted_stat)
        patch.setattr(Path, "exists", counted_exists)
        text = _render_boundary(home, facts, room.name, 1, context)
    return counts, text


def test_a_render_reads_main_once_whatever_is_parked(ledger, monkeypatch):
    home, room = ledger
    ident = heard(home, room, "Ship the first")
    park(home, room, ident, "--wait", f"pr:{REPO}#1")
    one, _ = _reads(home, room, monkeypatch)
    for number in (2, 3, 4, 5):
        ident = heard(home, room, f"Ship number {number}")
        park(home, room, ident, "--wait", f"pr:{REPO}#{number}")
    five, text = _reads(home, room, monkeypatch)
    assert "5 waiting, none to act on: 5 on CI/PRs" in text, "the parks reach the render, as one count"
    assert five == one, "a parked wish adds no read of main"
    assert five == {"ref": 2, "git": 1}, "main's ref is read once, and the self's history asked once"
