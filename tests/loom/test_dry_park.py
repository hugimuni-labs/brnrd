"""A body that ends on a dry engine window parks its thread's wish on that window's reset."""

import json
import os
import time
from datetime import datetime, timezone

from _step import Loom, kill_bodies, mail, wait_until, write_thread
from brr.loom.runtime.home import Home, atomic_write
from brr.loom.runtime.ledger import LedgerView, inject_letter, read_facts
from brr.loom.runtime.selfrepo import git, init_self
from brr.loom.runtime.wishes import told


def test_a_body_that_ends_on_a_dry_window_parks_the_thread_on_its_reset(tmp_path):
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "opener", "Opener", "answer-fast", wait="0")
    write_thread(root, "work", "---\nid: work\nstatus: open\ntense: plan\n"
                 "opened-by: thread:opener\n---\n# Worker\n", "work", wait="0.8")
    (root / "self/threads/work/seat").write_text("body: gauge/quiet\n")
    git(root / "self", "add", "threads")
    git(root / "self", "commit", "-m", "Choose the gauge body.")
    folder = root / "loom/bodies/gauge"
    folder.mkdir(parents=True)
    (folder / "jack").write_text("hooks\n")
    ready, go, wish_file = root / "ready", root / "go", root / "wish"
    reset = int(time.time()) + 7 * 86400
    run = folder / "run"
    run.write_text(f'''#!/usr/bin/env python3
import os, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
def verb(*args):
    proc = subprocess.run([sys.executable, "-m", "brr.loom.runtime", *args[:1], "--room", str(ctx.room), *args[1:]],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()
for letter in ctx.owed():
    if not Path({str(wish_file)!r}).exists():
        ctx.handoff({str(wish_file)!r}, verb("wish", "new", "--line", "Soften the landing page", "--say", letter.id))
    ctx.send("thread:work", note="read", re=letter.id)
# The window turns dry while this body is still working; wait for the test to
# age the gauge, then stop the way a harness does, answering any stop letter.
ctx.handoff({str(ready)!r}, str(os.getpid()))
while not Path({str(go)!r}).exists():
    time.sleep(0.02)
while True:
    view = ctx.jack("stop")
    if not view.letters:
        break
    for letter in view.letters:
        ctx.send("thread:work", note="seen", re=letter.id)
''')
    run.chmod(0o755)
    usage = folder / "usage"
    usage.write_text(f'''#!/usr/bin/env python3
import json
from datetime import datetime, timezone
from pathlib import Path
left = 0 if Path(__file__).with_name('low').exists() else 100
print(json.dumps({{'windows': [{{'name': 'session', 'left_pct': left,
    'resets_at': datetime.fromtimestamp({reset}, timezone.utc).isoformat()}}]}}))
''')
    usage.chmod(0o755)
    letter = inject_letter(root, to="thread:work", body="soften the landing page")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(ready.exists, 20, loom.dump)
        (folder / "low").touch()
        # Advance the gauge's collection cycle so the loom reads the dry window.
        gauge = root / "loom/usage/gauge.json"
        cached = json.loads(gauge.read_text())
        cached["at"] = time.time() - 301
        atomic_write(gauge, json.dumps(cached))
        gauge.with_suffix(".lock").write_text(str(time.time() - 301))
        wait_until(lambda: json.loads(gauge.read_text())["windows"][0]["left_pct"] == 0, 10, loom.dump)
        go.touch()
        def ended():
            return [f for f in loom.facts() if f.kind == "attempt.ended" and f.data["thread"] == "work"]
        wait_until(ended, 20, loom.dump)
        facts = loom.facts()
        assert ended()[0].data["cause"] == "idle"
        assert any(f.kind == "body.exited" and f.data["code"] == 0 for f in facts)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors, loom.errors
    facts = read_facts(Home(root))
    wish = wish_file.read_text().strip()
    assert letter not in [l.data["id"] for l in mail(root, facts, "work")]
    parks = [f for f in facts if f.kind == "wish.read" and f.data.get("wish") == wish]
    assert len(parks) == 1, [f for f in facts if f.kind == "wish.read"]
    park = parks[0]
    iso = datetime.fromtimestamp(reset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert park.data["thread"] == "work"
    assert park.data["wait"]["on"] == f"at:{iso}"
    assert park.data["reading"].startswith("waiting: ")
    assert "session window ran dry" in park.data["reading"] and "0% left" in park.data["reading"]
    assert told(facts)[wish].reads[-1]["reading"] == park.data["reading"]
    # At the reset the wait observer writes the thread one letter that says why.
    home = Home(root)
    from brr.loom.runtime import waits
    waits.observe_waits(home, LedgerView(read_facts(home)), True,
                        now=datetime.fromtimestamp(reset + 1, timezone.utc))
    after = read_facts(home)
    woken = [f for f in after if f.kind == "letter" and f.id.startswith("loom/wait-")]
    assert len(woken) == 1, [f.id for f in after if f.kind == "letter"]
    body = woken[0].data["body"]
    assert woken[0].data["to"] == "thread:work"
    assert f"{iso} has passed" in body and "session window ran dry" in body


def test_a_rate_limit_refusal_parks_at_the_limit_reset_when_the_gauge_shows_no_dry_window(tmp_path, monkeypatch):
    from brr.daemon2.facts import Fact
    from brr.loom.runtime import lifecycle, loom

    root = tmp_path / "home"
    write_thread(root, "work", "Work", "")
    home = Home(root)
    now = time.time()
    reset = now + 7 * 86400
    gauge = root / "loom/usage/grok.json"
    gauge.parent.mkdir(parents=True, exist_ok=True)
    gauge.write_text(json.dumps({"at": now, "windows": [{
        "name": "week", "left_pct": 23,
        "resets_at": datetime.fromtimestamp(reset, timezone.utc).isoformat()}]}))
    strand = "s-ab12-aaaaaa"

    def fact(kind, **data):
        return Fact(by="loom:aaaa", kind=kind, data={"strand": strand, "gen": 1, **data})

    lease = fact("lease", shell="grok", core="echo", thread="work")
    wish = Fact(by="person:test", kind="wish", id="w-would-test", data={
        "wish": "w-would-test", "from": "person", "line": "Work", "thread": "work", "says": []})
    started = fact("body.started", pid=1, shell="grok")
    exited = Fact(by="loom:aaaa", kind="body.exited", at=datetime.fromtimestamp(
        now - 10, timezone.utc).isoformat(), data={"strand": strand, "gen": 1, "code": 1})
    room = home.room(strand)
    (room / "port").mkdir(parents=True, exist_ok=True)
    (room / "port/body.log").write_text("You've hit your usage limit. Upgrade to Pro.\n")
    monkeypatch.setattr(loom, "body_alive", lambda room: False)
    monkeypatch.setattr(lifecycle, "read_thread", lambda *a: {"status": "open"})
    facts = loom._advance_body(home, strand, "work", 1, {}, [lease, wish, started, exited])
    reads = [f for f in facts if f.kind == "wish.read"]
    assert len(reads) == 1, [f.kind for f in facts]
    read = reads[0]
    assert read.data["wish"] == "w-would-test" and read.data["thread"] == "work"
    on = read.data["wait"]["on"]
    assert on.startswith("at:") and on.endswith("Z")
    when = datetime.strptime(on[3:], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    assert abs(when - (now + 900)) < 60
    assert "usage limit" in read.data["reading"]
