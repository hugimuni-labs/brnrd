"""A thread's allocation: spend read from the harness, a warning past it, a raise by letter."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import loom, spend
from brr.loom.runtime.home import Home
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import fact_from_port, parse_boundary, parse_frontmatter, render_boundary
from brr.loom.runtime.selfrepo import init_self, room
from test_wake import cli, commit, write_thread

CHILD, PARENT = "s-aaaa-kid001", "s-aaaa-par001"


def _turn(ident, *, cache_read=0, cache_creation=0, output=0, inp=0, blocks=3):
    """One assistant message as Claude Code writes it: a row per content block."""
    usage = {"input_tokens": inp, "cache_read_input_tokens": cache_read,
             "cache_creation_input_tokens": cache_creation, "output_tokens": output}
    return "".join(json.dumps({"type": "assistant", "requestId": "r" + ident,
                               "message": {"id": ident, "usage": usage}}) + "\n" for _ in range(blocks))


def _transcripts(projects: Path, seat: Path) -> Path:
    folder = projects / re.sub(r"[^A-Za-z0-9]", "-", str(seat.resolve() / "self"))
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("BRNRD_ROOM", raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setattr(spend, "TTL", 0.0)
    spend._FILES.clear()
    spend._SESSIONS.clear()
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root / "self", "parent", "The parent")
    folder = root / "self" / "threads" / "work"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(
        "---\nid: work\nstatus: open\ntense: plan\nopened-by: thread:parent\n---\n# Work\n")
    commit(root / "self", "threads")
    home = Home(root, install="aaaa")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    for strand, thread in ((CHILD, "work"), (PARENT, "parent")):
        room(root, strand)
        append(home, Fact(kind="lease", by="loom:aaaa", data={
            "thread": thread, "strand": strand, "gen": 1, "install": "aaaa",
            "router_gen": 1, "shell": "claude", "core": "opus", "repos": []}))
    return home


def _letter(home, sender, to, body, budget=None):
    data = {"id": f"{sender}/{len(read_facts(home)):05d}", "to": to, "from": sender, "body": body, "gen": 1}
    if budget is not None:
        data["budget"] = budget
    append(home, Fact(kind="letter", by=f"strand:{sender}", id=data["id"], data=data))


def test_claude_spend_counts_each_message_once_and_its_subagents(home, tmp_path):
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    session = folder / "s1.jsonl"
    session.write_text(_turn("m1", cache_read=100_000, output=1_000) + _turn("m2", cache_creation=8_000))
    (folder / "s1" / "subagents").mkdir(parents=True)
    (folder / "s1" / "subagents" / "agent-a.jsonl").write_text(_turn("m9", inp=4_000, blocks=2))
    # 100k*0.1 + 1k*5 + 8k*1.25 + 4k: the rows repeated per block count once.
    assert spend.claude_spent(home.room(CHILD)) == 10_000 + 5_000 + 10_000 + 4_000
    with session.open("a") as handle:
        handle.write(_turn("m3", output=200) + '{"type":"assistant","message":{"id":"m4","us')
    assert spend.claude_spent(home.room(CHILD)) == 30_000
    with session.open("a") as handle:
        handle.write('age":{"output_tokens":100}}}\n')
    assert spend.claude_spent(home.room(CHILD)) == 30_500


def test_codex_spend_is_the_rollouts_last_cumulative_total(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    seat = tmp_path / "seat"
    (seat / "port").mkdir(parents=True)
    ident = "01a14a3b-a921-7043-a1d8-44d2ba165bc8"
    (seat / "port" / "body.log").write_text(json.dumps({"type": "thread.started", "thread_id": ident},
                                                        separators=(",", ":")) + "\n")
    day = tmp_path / "codex" / "sessions" / "2026" / "10" / "21"
    day.mkdir(parents=True)
    rows = [{"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {
        "input_tokens": total, "cached_input_tokens": total - 1_000, "output_tokens": 100}}}}
        for total in (10_000, 50_000)]
    (day / f"rollout-2026-10-21T00-00-00-{ident}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert spend.codex_spent(seat) == 1_000 + 49_000 * 0.1 + 500


def test_mail_reaches_the_port_while_allocation_is_blocked(home, tmp_path, monkeypatch):
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    (folder / "s1.jsonl").write_text(_turn("m1", output=500_000))
    _letter(home, PARENT, "thread:work", "New mail during the overrun.", budget=3_000_000)
    facts = read_facts(home)
    letter = next(fact for fact in facts if fact.by == f"strand:{PARENT}")
    context = SimpleNamespace(thread="work", fuel="", why="")
    path = home.room(CHILD) / "port/in/boundary.md"
    entered, resume = Event(), Event()
    allocation = spend._allocation

    def blocked(*args):
        entered.set()
        if not resume.wait(15):
            raise TimeoutError("test failed to release allocation")
        return allocation(*args)

    monkeypatch.setattr(spend, "_allocation", blocked)
    with ThreadPoolExecutor(max_workers=1) as pool:
        render = pool.submit(loom._boundary, home, facts, CHILD, 1, context)
        try:
            assert entered.wait(10)
            assert not render.done()
            parsed = parse_boundary(path.read_text())
            assert (parsed.strand, parsed.gen) == (CHILD, 1)
            assert letter.id in parsed.ids
        finally:
            resume.set()
        render.result(timeout=10)
    assert letter.id in parse_boundary(path.read_text()).ids


def test_past_its_allocation_the_strand_is_warned_at_the_crossing_and_every_5pct_and_the_opener_raises_it(home, tmp_path):
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    (folder / "s1.jsonl").write_text(_turn("m1", output=500_000))  # 2.5M weighted
    _letter(home, PARENT, "thread:work", "Build it.", budget=3_000_000)
    facts = read_facts(home)
    context = SimpleNamespace(thread="work", fuel="", why="")
    loom._boundary(home, facts, CHILD, 1, context)
    boundary = home.room(CHILD) / "port" / "in" / "boundary.md"
    text = boundary.read_text()
    assert "· spent 2.5M/3M" in text and "budget:" not in text

    (folder / "s1.jsonl").write_text(_turn("m1", output=500_000) + _turn("m2", output=200_000))
    loom._boundary(home, facts, CHILD, 1, context)
    text = boundary.read_text()
    assert "· spent 3.5M/3M" in text.splitlines()[1]
    parse_boundary(text)  # the warning line is not a letter
    # Said at the crossing, then not again at every call (his 10095).
    said = json.loads(execute("post", home.room(CHILD), "{}"))["hookSpecificOutput"]["additionalContext"]
    assert ("budget: thread work is over its allocation by 500k (3.5M of 3M, +16%); this body 3.5M, its boot 2.5M. "
            "thread:parent has the notice and sets the new total; you go on.") in said.splitlines()
    assert "budget:" not in execute("post", home.room(CHILD), "{}")
    # Within the same +5% step: quiet; the next step says it again, once.
    over = next(line for line in text.splitlines() if line.startswith("budget: "))
    for pct, again in ((19, False), (20, True), (21, False)):
        line = over.replace(", +16%)", f", +{pct}%)")
        boundary.write_text(render_boundary(CHILD, 1, "work", [], set(), {}, budget="spent 3.5M/3M", over=line))
        said = execute("post", home.room(CHILD), "{}")
        assert (json.loads(said)["hookSpecificOutput"]["additionalContext"].partition(chr(10))[2] == line) if again else said == ""

    # The child cannot raise its own: refused at send, and ignored in the fold.
    refused = cli(["send", "--room", str(home.room(CHILD)), "--to", "thread:parent", "--budget", "5m", "more"])
    assert refused.returncode == 1 and "only its opener (none)" in refused.stderr
    _letter(home, CHILD, "thread:work", "forged", budget=10_000_000)

    sent = cli(["send", "--room", str(home.room(PARENT)), "--to", "thread:work", "--budget", "5m", "Go on."])
    assert sent.returncode == 0, sent.stderr
    out = home.room(PARENT) / "port" / "out" / (sent.stdout.strip().split("/")[1] + ".md")
    fact = fact_from_port(parse_frontmatter(out.read_text()), PARENT, 1, home.room(PARENT))
    assert fact.data["budget"] == 5_000_000
    append(home, fact)
    loom._boundary(home, read_facts(home), CHILD, 1, context)
    text = boundary.read_text()
    assert "· spent 3.5M/5M" in text and "budget:" not in text
    assert "budget:" not in execute("post", home.room(CHILD), "{}")

    # The crossing wrote one notice to the opener, sized in boots; the raise is a new allocation.
    notices = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "loom"]
    assert [(f.data["to"], f.id) for f in notices] == [("thread:parent", notices[0].id)]
    assert notices[0].data["body"].startswith(
        "thread work is over its allocation by 500k (3.5M of 3M). A boot there costs about 2.5M: "
        "the current total 3M is about 1 boot. Read")


def test_an_opener_that_never_runs_here_hands_the_breach_and_the_raise_to_the_inbox(home, tmp_path):
    """brnrd#2619: thread:arseni's `for:` refuses sends, so the door is the home thread."""
    write_thread(home.root / "self", "inbox", "The inbox")
    readme = home.root / "self" / "threads" / "parent" / "README.md"
    readme.write_text(readme.read_text().replace("---\n#", 'for: "the conversation with the maintainer"\n---\n#', 1))
    commit(home.root / "self", "threads")
    inbox = "s-aaaa-inb001"
    room(home.root, inbox)
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "inbox", "strand": inbox, "gen": 1, "install": "aaaa",
        "router_gen": 1, "shell": "claude", "core": "opus", "repos": []}))
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    (folder / "s1.jsonl").write_text(_turn("m1", output=40_000) + _turn("m2", output=400_000))
    _letter(home, PARENT, "thread:work", "Build it.", budget=1_000_000)
    context = SimpleNamespace(thread="work", fuel="", why="")
    loom._boundary(home, read_facts(home), CHILD, 1, context)
    loom._boundary(home, read_facts(home), CHILD, 1, context)
    text = (home.room(CHILD) / "port" / "in" / "boundary.md").read_text()
    assert ("budget: thread work is over its allocation by 1.2M (2.2M of 1M, +120%); this body 2.2M, its boot 200k. "
            "thread:inbox has the notice") in text
    notices = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("from") == "loom"]
    assert [f.data["to"] for f in notices] == ["thread:inbox"]
    assert "A boot there costs about 200k: the current total 1M is about 5 boots." in notices[0].data["body"]
    # The parent cannot raise it (it never runs here); the inbox can, and the fold counts it.
    assert "only thread:inbox may" in cli(["send", "--room", str(home.room(PARENT)), "--to", "thread:work",
                                            "--budget", "1m", "more"]).stderr
    sent = cli(["send", "--room", str(home.room(inbox)), "--to", "thread:work", "--budget", "3m", "Go on."])
    assert sent.returncode == 0, sent.stderr
    out = home.room(inbox) / "port" / "out" / (sent.stdout.strip().split("/")[1] + ".md")
    append(home, fact_from_port(parse_frontmatter(out.read_text()), inbox, 1, home.room(inbox)))
    assert loom._budget(home, "work", read_facts(home), CHILD) == {"budget": "spent 2.2M/3M", "over": ""}


def test_an_opening_without_budget_takes_the_homes_default_and_a_parentless_thread_has_none(home, tmp_path):
    _transcripts(tmp_path / "claude" / "projects", home.room(PARENT)).joinpath("s.jsonl").write_text(
        _turn("m1", output=1_000))
    _letter(home, PARENT, "thread:work", "Build it.")
    facts = read_facts(home)
    assert loom._budget(home, "work", facts) == {"budget": "spent 0/2M", "over": ""}
    assert loom._budget(home, "parent", facts) == {"budget": "spent 5k", "over": ""}
    assert spend.parse_tokens("1.5m") == 1_500_000
    with pytest.raises(ValueError):
        spend.parse_tokens("lots")


def test_go_transcripts_weigh_cache_reads_at_go_prices_and_claude_keeps_its_own(home, tmp_path):
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    (folder / "s1.jsonl").write_text(_turn("m1", cache_read=1_000_000, inp=10_000))
    assert spend.thread_spent(home, read_facts(home), "work") == 110_000
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": CHILD, "gen": 2, "install": "aaaa",
        "router_gen": 1, "shell": "opencode-go", "core": "deepseek-v4.1-flash", "repos": []}))
    facts = read_facts(home)
    assert spend.thread_spent(home, facts, "work") == 30_000
    assert spend.body_spent(home.room(CHILD), "opencode-go") == (30_000, 30_000)
    assert spend.body_spent(home.room(CHILD), "claude") == (110_000, 110_000)
    assert loom._budget(home, "work", facts, CHILD)["budget"] == "spent 30k/2M"
    spend._SESSIONS.clear()
    spend.claude_spent(home.room(CHILD), "claude")
    spend.claude_spent(home.room(CHILD))
    assert len(spend._SESSIONS) == 1


def test_a_later_budget_sets_the_allocation_only_when_marked(home):
    """Old budget letters were raises and still add; a marked later letter sets the total (w-k7f8ipp7t3ga)."""
    _letter(home, PARENT, "thread:work", "Build it.", budget=2_000_000)
    writers = {PARENT: "parent"}
    _letter(home, PARENT, "thread:work", "More.", budget=4_000_000)
    assert spend.allocation(read_facts(home), "work", "thread:parent", writers, 2_000_000) == 6_000_000
    for sent, expected in (("3m", 3_000_000), ("5m", 5_000_000)):
        proc = cli(["send", "--room", str(home.room(PARENT)), "--to", "thread:work", "--budget", sent, "Set."])
        assert proc.returncode == 0, proc.stderr
        out = home.room(PARENT) / "port" / "out" / (proc.stdout.strip().split("/")[1] + ".md")
        fact = fact_from_port(parse_frontmatter(out.read_text()), PARENT, 1, home.room(PARENT))
        assert fact.data["budget"] == expected and fact.data.get("budget_sets") is True
        append(home, fact)
        assert spend.allocation(read_facts(home), "work", "thread:parent", writers, 2_000_000) == expected


def test_released_spend_reuses_totals_and_observes_late_writes_and_reseat(home, tmp_path, monkeypatch):
    folder = _transcripts(tmp_path / "claude" / "projects", home.room(CHILD))
    transcript = folder / "s.jsonl"
    transcript.write_text(_turn("m1", inp=100))
    data = {"thread": "work", "strand": CHILD, "gen": 1, "install": "aaaa"}
    append(home, Fact(kind="released", by="loom:aaaa", data=data))
    monkeypatch.setattr(spend, "HOLD", 0)
    original = spend._sum_sessions
    reads = []

    def count(*args):
        reads.append(args[0])
        return original(*args)

    monkeypatch.setattr(spend, "_sum_sessions", count)
    for _ in range(3):
        assert spend.thread_spent(home, read_facts(home), "work") == 100
    assert reads == [folder]
    with transcript.open("a") as out:
        out.write(_turn("m2", inp=10))
    assert spend.thread_spent(home, read_facts(home), "work") == 110

    subagents = folder / "s" / "subagents"
    subagents.mkdir(parents=True)
    (subagents / "agent.jsonl").write_text(_turn("m3", inp=20))
    assert spend.thread_spent(home, read_facts(home), "work") == 130
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        **data, "gen": 2, "router_gen": 1, "shell": "claude", "core": "opus", "repos": []}))
    for _ in range(2):
        assert spend.thread_spent(home, read_facts(home), "work") == 130
    assert reads == [folder] * 5


def test_released_codex_spend_does_not_reread_the_body_log(home, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    data = {"thread": "work", "strand": CHILD, "gen": 2, "install": "aaaa"}
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        **data, "router_gen": 1, "shell": "codex", "core": "gpt-5", "repos": []}))
    append(home, Fact(kind="released", by="loom:aaaa", data=data))
    log = home.room(CHILD) / "port" / "body.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    ident = "01a14a3b-a921-7043-a1d8-44d2ba165bc8"
    log.write_text(f'{{"type":"thread.started","thread_id":"{ident}"}}\n')
    monkeypatch.setattr(spend, "_ROLLOUTS", {})
    archive = tmp_path / "codex" / "archived_sessions"
    archive.mkdir(parents=True)
    rollout = archive / f"rollout-test-{ident}.jsonl"

    def usage(tokens):
        rollout.write_text(json.dumps({"type": "token_count", "payload": {"info": {
            "total_token_usage": {"input_tokens": tokens}}}}) + "\n")

    assert spend.thread_spent(home, read_facts(home), "work") == 0
    usage(10)
    assert spend.thread_spent(home, read_facts(home), "work") == 10
    original = Path.read_text
    reads = []

    def track(path, *args, **kwargs):
        if path == log:
            reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", track)
    assert spend.thread_spent(home, read_facts(home), "work") == 10
    assert reads == []
    usage(100)
    assert spend.thread_spent(home, read_facts(home), "work") == 100
