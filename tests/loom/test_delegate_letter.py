"""A background delegate finishing reaches its body, held in stop, as a letter."""

import json

from brr.loom.runtime.ledger import inject_letter

from _step import Loom, wait_until, write_thread
from test_lifecycle import bodies


def test_held_body_receives_its_background_delegate_report_as_a_letter(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "work", "Worker", "work", wait="120")
    seen = root / "seen.json"
    report = "PINEAPPLE " + "x" * 2000
    bodies(root, f'''import json, sys, threading, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
own = ctx.thread
for letter in ctx.owed():
    ctx.send(f"thread:{{own}}", note="delegated", re=letter.id)
while ctx.jack("post").letters:
    time.sleep(0.03)
# A foreground delegate answered in its tool result: no letter.
ctx.jack("subagent-stop", {{"agent_id": "fg1", "agent_type": "general-purpose",
                            "last_assistant_message": "inline", "background_tasks": []}})
finished = []
def finish():
    # The delegate ends once the stop is holding. Its hook is a process of this body, so one
    # still running at the stop's first look is a reason of its own to block, with no letter.
    state = ctx.room / "port/jack-state.json"
    while not json.loads(state.read_text()).get("held_at"):
        time.sleep(0.02)
    ctx.jack("subagent-stop", {{
        "agent_id": "bg1", "agent_type": "general-purpose", "last_assistant_message": {report!r},
        "background_tasks": [{{"id": "bg1", "type": "subagent", "status": "running"}}]}})
    finished.append(time.monotonic())
threading.Thread(target=finish, daemon=True).start()
view = ctx.jack("stop")
held = time.monotonic() - finished[0] if finished else None
for letter in view.letters:
    ctx.send(f"thread:{{own}}", note="read", re=letter.id)
ctx.handoff({str(seen)!r}, json.dumps({{
    "kind": view.kind, "held": held, "room": str(ctx.room),
    "letters": [[letter.id, letter.reply, letter.body] for letter in view.letters]}}))
''')
    (root / "loom/bodies/fake/jack").write_text("hooks\n")
    inject_letter(root, to="thread:work", body="delegate the mock")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(seen.exists, 60, loom.dump)
    finally:
        loom.halt()
    assert not loom.errors
    got = json.loads(seen.read_text())
    assert got["kind"] == "block"
    room = got["room"]
    strand = room.rsplit("/", 1)[1]
    [[ident, reply, body]] = got["letters"]
    path = f"{room}/delegates/bg1.md"
    assert ident.startswith(f"{strand}/") and reply == "-"
    assert body.startswith(f"delegate general-purpose bg1 finished; full report: {path}\nPINEAPPLE x")
    head = body.rstrip("\n").split("\n", 1)[1]
    assert head.endswith("…") and len(head) == 800
    assert open(path).read() == report + "\n"
    assert not (tmp_path / "home/rooms" / strand / "delegates/fg1.md").exists()
    # One tick, not the 120 s wait: the letter is due in the tick that drains it.
    assert got["held"] is None or got["held"] < 30, got["held"]
