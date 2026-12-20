"""Opt-in barrier replay for sequential opening and overlapping starts.

Run with `python -m pytest -qs tests/loom/initiative_replay.py` from the checkout.
The opener is scripted. It exercises the real opening and launch path with
fake workers and cannot measure whether a fresh model selects the same work.
Compare revisions by running the same fixture in each checkout.
"""

import os
import shutil
from brr.loom.runtime.ledger import inject_letter
from brr.loom.runtime.selfrepo import init_self
from brr.loom.runtime.memory import judge, reading
import pytest
from _step import Loom, wait_until, write_thread, kill_bodies
from test_lifecycle import bodies


def test_scripted_openings_overlap(tmp_path):
    pressure = judge(reading())
    if pressure:
        pytest.skip(str(pressure))
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root, "opener", "Opener", "opener", wait="0")
    bodies(root, f"""
import os, subprocess, sys, time
from pathlib import Path
from brr.loom.runtime.fakebody import Ctx
ctx = Ctx(Path(sys.argv[1]))
root = Path({str(root)!r})
with (root / "trace").open("a") as trace:
    print(ctx.thread, os.getpid(), flush=True, file=trace)
if ctx.thread == "opener":
    for letter in ctx.owed():
        ctx.send("thread:opener", note="received", re=letter.id)
    for name in ("rows", "dates"):
        result = subprocess.run([sys.executable, "-m", "brr.loom.runtime", "send",
            "--room", str(ctx.room), "--to", "thread:" + name, "--wish", "new:" + name,
            "--body", "worker/test-core", "--repo", "none", name], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
else:
    (root / (ctx.thread + "-ready")).write_text(str(os.getpid()))
while not (root / "release").exists():
    ctx.jack("post")
    time.sleep(0.05)
for letter in ctx.owed():
    ctx.send("thread:" + ctx.thread, note="complete", re=letter.id)
""")
    shutil.copytree(root / "loom/bodies/fake", root / "loom/bodies/worker")
    inject_letter(root, to="thread:opener", body="Count the rows, normalize the dates, and write the summary after both are done.")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: (root / "rows-ready").exists() and (root / "dates-ready").exists(), 45, loom.dump)
        for name in ("rows", "dates"):
            os.kill(int((root / (name + "-ready")).read_text()), 0)
        trace = (root / "trace").read_text()
        assert {line.split()[0] for line in trace.splitlines()} == {"opener", "rows", "dates"}
        print(trace)
    finally:
        (root / "release").touch()
        loom.halt()
        kill_bodies(loom)
