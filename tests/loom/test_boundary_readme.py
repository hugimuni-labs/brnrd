"""Measure README checks at the boundary that publishes them."""

import subprocess
from time import perf_counter
from types import SimpleNamespace

from brr.loom.runtime import compact, idle, loom, nextboot
from brr.loom.runtime.ledger import read_facts
from test_compact import _notes, core_bytes
from test_wishes import ledger  # noqa: F401


def test_boundary_checks_readme_without_spawning(ledger, monkeypatch, capsys):
    home, room = ledger
    readme = home.root / "self/threads/work/README.md"
    monkeypatch.setenv("LOOM_BUDGET_BYTES", "1000000")
    monkeypatch.setattr("brr.loom.runtime.nextboot.reserved", lambda room: 0)
    context = SimpleNamespace(thread="work", fuel="", why=None, shell="fake")
    facts = read_facts(home)
    spawns = []
    popen = subprocess.Popen

    def counted(args, *positional, **kwargs):
        if str(args[0]).endswith("/core/loom/wake"):
            spawns.append(args[0])
        return popen(args, *positional, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", counted)
    readme.write_text(_notes(range(1, 30)), encoding="utf-8")
    wake, why = nextboot.render(room, "work", 0, clone=home.root / "self")
    assert not why
    monkeypatch.setenv("LOOM_BUDGET_BYTES", str(len(wake.encode()) - core_bytes(home.root / "self") - 1000))
    spawns.clear()
    receipt = room / "port/in/unease.md"
    started = perf_counter()
    for _ in range(3):
        receipt.unlink(missing_ok=True)
        loom._render_boundary(home, facts, room.name, 1, context)
    print(f"three renders: {perf_counter() - started:.3f}s, {len(spawns)} wake spawns")
    over = receipt.read_text()
    assert "README bytes at wake" in over
    readme.write_text(_notes(range(1, 4)), encoding="utf-8")
    loom._render_boundary(home, facts, room.name, 1, context)
    under = receipt.read_text()
    next_render = under
    receipt.unlink()
    loom._render_boundary(home, facts, room.name, 1, context)
    under = receipt.read_text()
    for body, line in ((_notes(range(1, 30)), over), (_notes(range(1, 4)), under)):
        readme.write_text(body, encoding="utf-8")
        idle._CUT.clear()
        assert compact.main(["work", "--home", str(home.root), "--dry-run"]) == 0
        with capsys.disabled():
            print(repr((line, capsys.readouterr().out)))
    assert next_render == under == ""
    assert len(spawns) == 2  # the two compact invocations alone
