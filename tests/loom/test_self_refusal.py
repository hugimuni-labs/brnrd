"""Home-caused refusals through the live tick and attempt-end path."""
import pytest

from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import inject_letter
from brr.loom.runtime.lifecycle import main_snapshot
from brr.loom.runtime.owners import letter_owners
from brr.loom.runtime.selfrepo import git
from _step import Loom, wait_until, write_thread, kill_bodies


@pytest.mark.parametrize("fault", ["plan", "identity", "stance"])
def test_a_home_that_cannot_build_its_wake_boots_on_the_minimal_wake(tmp_path, fault):
    """A start is never refused for the home's sake (his 11737, 2026-11-23): the first attempt boots.

    A plan no recipe can fit boots on the minimal wake. A long identity or stance boots on the whole one."""
    root = tmp_path / "home"
    write_thread(root, "work", "The ask", "answer-fast", wait="0")
    clone = root / "self"
    recipe = clone / "core/loom/wake"
    if fault == "plan":
        # A home owns its recipe. fit_fixed folds and then cuts; disabling
        # either site alone still fits a fat plan, and this case never
        # reaches minimal.
        text = recipe.read_text()
        fold_line = "    body = fold(body, excess)\n"
        clip_line = "        body = clip(body, over, limit, readme_named)\n"
        assert fold_line in text and clip_line in text
        text = text.replace(fold_line, "    body = body\n", 1)
        recipe.write_text(text.replace(clip_line, "        body = body\n", 1))
        path = clone / "threads/work/README.md"
        path.write_text(path.read_text() + "\n## Plan\n- [ ] " + "x" * 30000 + "\n")
    else:
        path = clone / ("core/identity.md" if fault == "identity" else "memory/stance.md")
        path.write_text("x" * 30000)
    git(clone, "add", "-A")
    git(clone, "commit", "-m", "Home state no recipe can fit")
    ident = inject_letter(root, to="thread:work", body="Please answer")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: letter_owners(loom.facts(), main_snapshot(loom.home))[ident].done,
                   15, loom.dump)
        facts = loom.facts()
        ends = [f for f in facts if f.kind == "attempt.ended" and f.data["thread"] == "work"]
        assert not any(f.data["evidence"].get("home_failure") for f in ends)
        fallbacks = [f for f in facts if f.kind == "wake.fallback" and f.data.get("want") == "minimal"]
        if fault == "plan":
            [minimal] = fallbacks
            assert "wake exited 3" in minimal.data["error"]
            [sizes] = [f for f in facts if f.kind == "wake.sizes" and f.data["strand"] == minimal.data["strand"]]
            assert sizes.data["folded"] == ["minimal"]
            wake = (loom.home.room(minimal.data["strand"]) / "port/wake.md").read_text()
            assert "[Minimal wake: the recipe could not build this one (wake exited 3" in wake
            assert "Please answer" in wake and "x" * 30000 not in wake
        else:
            # A long identity or stance no longer costs the rest of the wake: the default budget
            # leaves both outside itself (selfrepo.core_room), so the recipe builds this one whole.
            assert not fallbacks
            [sizes] = [f for f in facts if f.kind == "wake.sizes" and f.data["thread"] == "work"]
            assert "minimal" not in (sizes.data.get("folded") or [])
            wake = (loom.home.room(sizes.data["strand"]) / "port/wake.md").read_text()
            assert "Minimal wake" not in wake
            assert "Please answer" in wake and "x" * 30000 in wake
        assert not any(f.kind == "letter" and f.id.startswith(("loom/self-refusal-", "loom/start-failed-"))
                       for f in facts)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_an_oversized_letter_is_cut_in_the_wake_and_kept_whole_in_port(tmp_path):
    """No input-failure path either (his 11739): the letter boots, cut, with where it is whole."""
    root = tmp_path / "home"
    write_thread(root, "work", "The ask", "answer-fast", wait="0")
    body = "head-of-the-letter " + "x" * 30000 + " tail-of-the-letter"
    ident = inject_letter(root, to="thread:work", body=body)
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: letter_owners(loom.facts(), main_snapshot(loom.home))[ident].done, 15, loom.dump)
        facts = loom.facts()
        ends = [f for f in facts if f.kind == "attempt.ended" and f.data["thread"] == "work"]
        assert not any(f.data["cause"] == "failed" for f in ends)
        [cut] = [f for f in facts if f.kind == "wake.fallback" and f.data.get("want") == "letter"]
        assert cut.data["letter"] == ident
        room = loom.home.room(cut.data["strand"])
        wake = (room / "port/wake.md").read_text()
        assert "head-of-the-letter" in wake and "tail-of-the-letter" not in wake
        assert f"the whole letter is at {cut.data['path']}.]" in wake
        from pathlib import Path
        assert Path(cut.data["path"]).read_text() == body
        assert not any(f.kind == "letter" and f.id.startswith(("loom/failed-message-", "loom/self-refusal-"))
                       for f in facts)
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


@pytest.mark.parametrize("move_allowed, crash_after_move", [(False, False), (True, False), (True, True)])
def test_quota_failure_refreshes_gauge_keeps_ask_and_parks(tmp_path, monkeypatch, move_allowed, crash_after_move):
    import json
    import sys
    import time
    from datetime import datetime, timezone
    from brr.loom.runtime import usage
    root = tmp_path / 'home'
    write_thread(root, 'work', 'Quota proof', 'answer-fast', wait='0')
    seat = root / 'self/threads/work/seat'
    seat.write_text('body: quota/proof\n')
    git(root / 'self', 'add', 'threads')
    git(root / 'self', 'commit', '-m', 'Seat the quota shell')
    folder = root / 'loom/bodies/quota'
    folder.mkdir(parents=True)
    marker = root / 'spent'
    reset = datetime.fromtimestamp(time.time() + 3600, timezone.utc).isoformat()
    for name, body in {
        'run': f'import sys\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\nsys.exit(1)\n',
        'usage': f'import json\nfrom pathlib import Path\nprint(json.dumps({{"windows": [{{"name": "session", "left_pct": 0 if Path({str(marker)!r}).exists() else 4, "resets_at": {reset!r}}}]}}))\n',
    }.items():
        path = folder / name
        path.write_text(f'#!{sys.executable}\n' + body)
        path.chmod(0o755)
    (folder / 'jack').write_text('hand\n')
    # A recent successful collector and its throttle must both be bypassed.
    cache = root / 'loom/usage/quota.json'
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({'at': time.time(), 'windows': [
        {'name': 'session', 'left_pct': 4, 'resets_at': reset}]}))
    cache.with_suffix('.lock').write_text(str(time.time()))
    if move_allowed:
        import os
        import shutil
        from pathlib import Path
        backup = root / "loom/bodies/backup"
        backup.mkdir(parents=True)
        bundled = Path(usage.__file__).parent / "bodies/fake"
        for name in ("run", "jack"):
            shutil.copy2(bundled / name, backup / name)
        executable = tmp_path / "backup"
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
        (backup / "usage").write_text(f"#!{sys.executable}\nimport json\nprint(json.dumps({{'windows': [{{'name': 'session', 'left_pct': 90, 'resets_at': {reset!r}}}]}}))\n")
        (backup / "usage").chmod(0o755)
        (cache.parent / "backup.json").write_text(json.dumps({"at": time.time(), "windows": [
            {"name": "session", "left_pct": 90, "resets_at": reset}]}))
        preferences = root / "loom/preferences.toml"
        preferences.write_text('bodies.order = ["quota", "backup"]\n')
    ident = inject_letter(root, to='thread:work', body='Please answer')
    loom = Loom(root)
    from brr.loom.runtime import loom as runtime
    real_end = runtime._hand_end
    if crash_after_move:
        def stop_after_decision(x, command, step):
            if any(f.kind == "body.moved" and f.data.get("strand") == x.o.strand for f in x.facts):
                return False
            return real_end(x, command, step)
        monkeypatch.setitem(runtime.HANDS, "end", stop_after_decision)
    loom.start()
    try:
        wait_until(lambda: any(f.kind == 'body.parked' for f in loom.facts()), 15, loom.dump)
        facts = loom.facts()
        assert not letter_owners(facts, main_snapshot(loom.home))[ident].done
        ended = next(f for f in facts if f.kind == 'attempt.ended')
        assert ended.data['cause'] == 'paced'
        assert ended.data['dispositions'] == [{'id': ident, 'outcome': 'retry', 'reason': 'paced'}]
        parked = next(f for f in facts if f.kind == 'body.parked')
        assert parked.data['until'] == usage.dry_until(loom.home, 'quota')
        assert json.loads(cache.read_text())['windows'][0]['left_pct'] == 0
        assert not any(f.id.startswith(('loom/bounce-', 'loom/failed-message-')) for f in facts)
        assert not any(f.kind == "body.moved" for f in facts)
        if not move_allowed:
            # No quota preferences: post-exit exhaustion still parks the same
            # generation, and a fresh refill retries its original shell.
            loom.halt()
            from brr.loom.runtime.bodies import TABLE, row_for
            observation, context = runtime._observe_body(
                loom.home, facts, parked.data['strand'], 'work', parked.data['gen'], {})
            assert observation.gauge == 'empty'
            assert not observation.target
            assert context.shell == 'quota'
            assert TABLE[row_for(facts, observation)].next == 'parked'
            value = json.loads(cache.read_text())
            value['at'] = time.time()
            value['credits'] = {'available': True, 'balance': 50}
            cache.write_text(json.dumps(value))
            observation, context = runtime._observe_body(
                loom.home, facts, parked.data['strand'], 'work', parked.data['gen'], {})
            assert observation.gauge == 'ok'
            assert not observation.target
            assert (context.shell, context.core) == ('quota', 'proof')
            assert TABLE[row_for(facts, observation)].next == 'running'
            assert usage.dry_until(loom.home, 'quota') is None
            assert 'on credits' in usage.fuels(loom.home, 'quota')
            runtime._observe_body(loom.home, facts, parked.data['strand'], 'work', parked.data['gen'], {})
            assert len([fact for fact in loom.facts() if fact.kind == 'body.credits']) == 1

            value['credits'] = {'available': None}
            value['windows'][0]['left_pct'] = 75
            cache.write_text(json.dumps(value))
            observation, context = runtime._observe_body(
                loom.home, facts, parked.data['strand'], 'work', parked.data['gen'], {})
            assert observation.gauge == 'ok'
            assert not observation.target
            assert context.shell == 'quota'
            assert TABLE[row_for(facts, observation)].next == 'running'
        if move_allowed:
            # Permission arrives after the real failure/park, without a restart.
            preferences.write_text(preferences.read_text() + 'quota.work = ["backup"]\n')
            from brr.loom.runtime.adapters import quota_choice
            assert quota_choice(loom.home, "work", "quota") == ("backup", "")
            if crash_after_move:
                wait_until(lambda: any(f.kind == "body.moved" for f in loom.facts()), 15, loom.dump)
                loom.halt()
                monkeypatch.setitem(runtime.HANDS, "end", real_end)
                loom = Loom(root)
                loom.start()
            wait_until(lambda: letter_owners(loom.facts(), main_snapshot(loom.home))[ident].done,
                       20, loom.dump)
            facts = loom.facts()
            moves = [f for f in facts if f.kind == "body.moved"]
            assert len(moves) == 1
            move = moves[0]
            assert move.data == dict(thread="work", strand=parked.data["strand"], gen=parked.data["gen"],
                                     from_shell="quota", from_core="proof", to_shell="backup", to_core="",
                                     window="session", left_pct=0, until=parked.data["until"], park=parked.id)
            successor = next(f for f in facts if f.kind == "lease" and f.data.get("shell") == "backup")
            assert successor.data["strand"] != parked.data["strand"] or successor.data["gen"] != parked.data["gen"]
            assert any(f.kind == "body.started" and f.data["strand"] == successor.data["strand"] for f in facts)
            assert any(f.kind == "letter" and "continuing on backup" in str(f.data.get("body")) for f in facts)

    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors


def test_disappeared_install_does_not_spend_a_letters_crash_allowance(tmp_path):
    from types import SimpleNamespace
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.router import Router
    root = tmp_path / 'home'
    write_thread(root, 'work', 'Recover another install', '', wait='0')
    home = Home(root)
    ident = inject_letter(root, to='thread:work', body='Please answer')
    strand = 's-dead-remote'
    for kind, data in [
        ('lease', dict(thread='work', strand=strand, gen=1, install='dead')),
        ('shown', dict(strand=strand, gen=1, ids=[ident])),
    ]:
        append(home, Fact(kind=kind, by='loom:dead' if kind == 'lease' else 'strand:' + strand,
                          id=kind + ':remote', data=data, at='2026-01-01T00:00:00+00:00', hlc=(1, 0, 'dead')))
    router = Router(home)
    router.lease = SimpleNamespace(gen=1)
    facts = router._release_abandoned(read_facts(home), 'work', lambda room: False)
    fate = letter_owners(facts, main_snapshot(home))[ident]
    assert not fate.done and fate.reason == 'home-caused failure'
    notices = [f for f in facts if f.id.startswith('loom/self-refusal-')]
    assert len(notices) == 1 and notices[0].data['to'] == 'thread:work'
    assert not any(f.id.startswith(('loom/bounce-', 'loom/failed-message-')) for f in facts)


def test_home_retry_fallback_survives_router_restart(tmp_path):
    from datetime import datetime, timedelta, timezone
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.router import Router
    root = tmp_path / 'home'
    write_thread(root, 'work', 'The ask', 'answer-fast', wait='0')
    home = Home(root)
    revision = git(root / 'self', 'rev-parse', 'main').stdout.strip()
    now = datetime.now(timezone.utc)
    def attempt(age):
        return Fact(kind='attempt.ended', id='end', by='loom:test',
                    at=(now - timedelta(seconds=age)).isoformat(), data={
                        'thread': 'work', 'evidence': {'self_revision': revision},
                        'dispositions': [{'id': 'ask', 'outcome': 'retry',
                                          'reason': 'home-caused failure'}]})
    assert Router(home)._home_retry_waiting([attempt(599)], 'work')
    assert not Router(home)._home_retry_waiting([attempt(601)], 'work')


def test_a_person_whose_letter_waits_on_a_broken_home_hears_once_per_streak(tmp_path, monkeypatch):
    """Inbox 2026-11-23 17:41Z: the letter waited ten minutes in silence. The chat is faked.

    Size never refuses a start now; a home whose start still fails (the minimal
    wake failing too) tells the person once per streak, on their channel."""
    from brr.loom.runtime import loom as loom_module
    from brr.loom.runtime.selfrepo import SelfError
    root = tmp_path / "home"
    write_thread(root, "work", "The ask", "answer-fast", wait="0")
    clone = root / "self"
    build = loom_module._build_wake
    broken = [True]

    def build_wake(*args, **kwargs):
        if broken[0]:
            raise SelfError("the recipe and its fallbacks failed")
        return build(*args, **kwargs)

    monkeypatch.setattr(loom_module, "_build_wake", build_wake)
    asks = []
    monkeypatch.setattr(loom_module, "reply_channels",
                        lambda facts, home=None: {ident: "fake" for ident in asks})
    asks.append(inject_letter(root, to="thread:work", body="Please answer"))
    loom = Loom(root)
    loom.start()
    ends = lambda: [f for f in loom.facts() if f.kind == "attempt.ended" and f.data["thread"] == "work"]
    words = lambda: [f for f in loom.facts() if f.kind == "letter" and f.id.startswith("loom/start-failed-")]
    try:
        wait_until(lambda: len(ends()) >= 1, 15, loom.dump)
        wait_until(lambda: len(words()) == 1, 5, loom.dump)
        [word] = words()
        assert word.data["to"] == "fake" and word.data["notice"] and word.data["about"] == asks[0]
        assert word.data["body"].startswith("I couldn't start just now, so your message is waiting. "
                                            "I'll try again by about ")
        # Self moves without the repair: the router retries, the home fails again, same streak.
        (clone / "threads/work/note.md").write_text("still broken\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-m", "Not the repair")
        wait_until(lambda: len(ends()) >= 2, 15, loom.dump)
        assert all(f.data["evidence"].get("home_failure") for f in ends())
        assert len(words()) == 1
        broken[0] = False
        (clone / "threads/work/note.md").write_text("repaired\n")
        git(clone, "add", "-A")
        git(clone, "commit", "-m", "Repair the home")
        wait_until(lambda: letter_owners(loom.facts(), main_snapshot(loom.home))[asks[0]].done,
                   15, loom.dump)
        assert len(words()) == 1
    finally:
        loom.halt()
        kill_bodies(loom)
    assert not loom.errors
