"""A question to a person is an ask, and an unchanged ask is raised once a day (requests R3b): real verbs."""
import os
import time

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.loom import _prepare
from brr.loom.runtime.project import sender_threads
from brr.loom.runtime.selfrepo import room
from brr.loom.runtime.port import fact_from_port, parse_frontmatter
from brr.loom.runtime.raises import ask_line, questions
from brr.loom.runtime.wishes import wishes
from test_wake import cli
from test_wishes import command, ledger  # noqa: F401  (ledger is a fixture)

TO = "channel:mine/42"


def person_wish(home, seat, line):
    letter = inject_letter(home.root, to="thread:work", body=line)
    return command(home, seat, "wish", "new", "--line", line, "--say", letter)


def sent(seat, letter_id):
    path = seat / "port" / "out" / f"{letter_id.rsplit('/', 1)[1]}.md"
    return parse_frontmatter(path.read_text())


def asks(home):
    return [w for w in wishes(read_facts(home)).values() if w.sender == "resident"]


def channel(home):
    (home.root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')


def test_questions_skip_quoted_and_code_lines():
    body = "Done.\nMerge it?\n> did you mean?\n```\nwhy?\n```\n    also?\nok"
    assert questions(body) == ["Merge it?"]


def test_an_asks_line_is_its_first_question_whole_and_counts_the_rest():
    # A clean single question keeps its words.
    assert ask_line("Parser is green.\nMerge it now?") == "Merge it now?"
    assert ask_line("It needs Ada once. Can you sign in tonight?") == "It needs Ada once. Can you sign in tonight?"
    # Numbered: the first is whole though words follow its question; the number goes; prose around it is not asked.
    numbered = ("**Why it stalls**\nThe form is long.\n\n"
                "1. When did the kiln stop at the right heat, or run past it? Tell one story.\n"
                "2. You fire it every day. What did that teach you?\n"
                "3. Where does it still crack? What would you fix?\n"
                "4. Why clay, and not glass?\n\nSend me the four.")
    assert ask_line(numbered) == "When did the kiln stop at the right heat, or run past it? (+3 more)"
    assert ask_line("Pick:\n- Keep the old glaze?\n* Buy the new one?") == "Keep the old glaze? (+1 more)"
    # Quoted and code lines are someone else's questions.
    assert ask_line("> 1. did you mean this?\n```\nwhy?\n```\n1) Ship it?") == "Ship it?"


def test_an_asks_line_too_long_keeps_the_question_and_cuts_at_a_word():
    context = "The kiln was fired nine times this week and every shelf held. " * 3
    assert ask_line(context + "Shall I fire it again, e.g. Monday?") == "Shall I fire it again, e.g. Monday?"
    long = "Shall I fire the kiln again " + "with another shelf of small bowls " * 8 + "tonight?"
    for body, tail in ((long, ""), (f"1. {long}\n2. Or wait?", " (+1 more)")):
        line = ask_line(body)
        assert len(line) <= 160 and line.endswith("…" + tail)
        kept = line.removesuffix("…" + tail)
        assert long.startswith(kept + " "), "cut between words"


def test_a_question_to_a_person_files_an_ask_under_the_threads_one_wish(ledger):
    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    letter = command(home, seat, "send", "--to", TO, "Parser is green.\nMerge it now?")
    ask, = asks(home)
    assert (ask.parent, ask.thread, ask.line) == (root, "work", "Merge it now?")
    assert sent(seat, letter)["links"].split() == [ask.id]
    # A letter with no question, or one that opts out, files nothing.
    command(home, seat, "send", "--to", TO, "Parser is green.")
    command(home, seat, "send", "--to", TO, "--chatter", "How was the trip?")
    assert len(asks(home)) == 1


def test_several_open_wishes_and_no_for_is_refused(ledger):
    home, seat = ledger
    channel(home)
    first = person_wish(home, seat, "Ship the parser")
    second = person_wish(home, seat, "Ship the lexer")
    stderr = command(home, seat, "send", "--to", TO, "Which first?", ok=False)
    assert f"--for {first}" in stderr and f"--for {second}" in stderr
    assert asks(home) == []
    command(home, seat, "send", "--to", TO, "--for", second, "Which first?")
    ask, = asks(home)
    assert ask.parent == second


def test_an_unchanged_ask_is_raised_once_a_day_until_the_person_writes(ledger):
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    first = command(home, seat, "send", "--to", TO, "Merge the parser?")
    ask, = asks(home)
    # Linking the ask is a raise of it, never a second ask.
    stderr = command(home, seat, "send", "--to", TO, f"Still: merge it? &{ask.id}", ok=False)
    assert f"{ask.id} was raised at" in stderr and "nothing moved since" in stderr
    # Over a day ago, it may be raised again.
    path = seat / "port" / "out" / f"{first.rsplit('/', 1)[1]}.md"
    day_ago = time.time() - 25 * 3600
    os.utime(path, (day_ago, day_ago))
    again = command(home, seat, "send", "--to", TO, f"Still: merge it? &{ask.id}")
    assert len(asks(home)) == 1
    # A letter of theirs since the last raise moves it.
    inject_letter(home.root, to="thread:work", body="back now")
    command(home, seat, "send", "--to", TO, f"Merge it? &{ask.id}")
    assert sent(seat, again)["links"].split() == [ask.id]


def test_a_reply_to_a_letter_from_a_thread_with_an_open_ask_says_whether_it_answers(ledger):
    """12805, 2026-12-07: the cut list went to him from a thread with an open ask and
    linked nothing, so his reply to it answered nothing. Now that letter carries the
    ask as ``about`` (not a raise), and the body's reply to his letter must say
    whether it answers: --wish <ask> stamps it as the answer, --not-answer leaves it open."""
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "Cut these three?")
    ask, = asks(home)
    cut = command(home, seat, "send", "--to", TO, "The cut list: a, b, c.")
    fm = sent(seat, cut)
    assert fm["about"].split() == [ask.id] and "links" not in fm
    append(home, fact_from_port(fm, "s-aaaa-test", 1))

    agreed = inject_letter(home.root, to="thread:work", body="yes, cut all three", re=cut)
    refused = command(home, seat, "send", "--re", agreed, "--to", TO, "--chatter", "on it", ok=False)
    assert ask.id in refused and "--not-answer" in refused and "--wish <ask>" in refused
    command(home, seat, "send", "--re", agreed, "--to", TO, "--wish", ask.id, "on it")
    assert wishes(read_facts(home))[ask.id].answer == agreed

    # A reply that answers nothing says so once; the next reply to the same letter is not asked again.
    command(home, seat, "send", "--to", TO, "Rename it too?")
    second = next(w for w in asks(home) if w.open and w.id != ask.id)
    note = command(home, seat, "send", "--to", TO, "Renames are cheap.")
    append(home, fact_from_port(sent(seat, note), "s-aaaa-test", 1))
    aside = inject_letter(home.root, to="thread:work", body="how was lunch", re=note)
    passed = command(home, seat, "send", "--re", aside, "--to", TO, "--chatter", "--not-answer", second.id, "fine")
    append(home, fact_from_port(sent(seat, passed), "s-aaaa-test", 1))
    command(home, seat, "send", "--re", aside, "--to", TO, "--chatter", "and dessert")
    assert wishes(read_facts(home))[second.id].open


def test_not_answer_all_settles_every_listed_ask_and_a_stamp_still_answers(ledger):
    """sez84, 2026-12-08: the inbox carries a dozen open asks, so a reply typed one
    --not-answer per ask is a minute per message, typed blind. The refusal lists them
    one per line with its age, oldest last; 'all' settles each listed one it does not
    stamp, prints them as it passes, and a second reply to the same letter is not asked."""
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    for question in ("Cut the alpha?", "Rename bravo?", "Drop charlie?"):
        command(home, seat, "send", "--to", TO, question)
    first, *rest = sorted(asks(home), key=lambda w: w.born)
    assert len(rest) == 2
    status = command(home, seat, "send", "--to", TO, "Where it stands.")
    fm = sent(seat, status)
    assert sorted(fm["about"].split()) == sorted(a.id for a in asks(home))
    append(home, fact_from_port(fm, "s-aaaa-test", 1))

    reply = inject_letter(home.root, to="thread:work", body="yes cut alpha", re=status)
    refused = command(home, seat, "send", "--re", reply, "--to", TO, "--chatter", "ok", ok=False)
    # With no flag only the plausible answer is asked for (the two tests below).
    listed = [line for line in refused.splitlines() if line.startswith("  w-")]
    assert len(listed) == 1 and first.id in listed[0] and "--not-answer all" in refused

    result = cli(["send", "--room", str(seat), "--re", reply, "--to", TO,
                  "--wish", first.id, "--not-answer", "all", "cutting a"])
    assert result.returncode == 0, result.stderr
    assert "not answering 2" in result.stderr and all(a.id in result.stderr for a in rest)
    fm = sent(seat, result.stdout.strip())
    assert sorted(fm["not_answer"].split()) == sorted(a.id for a in rest)
    append(home, fact_from_port(fm, "s-aaaa-test", 1))
    found = wishes(read_facts(home))
    assert found[first.id].answer == reply
    assert all(found[a.id].open for a in rest)
    command(home, seat, "send", "--re", reply, "--to", TO, "--chatter", "and done")
    assert all(wishes(read_facts(home))[a.id].open for a in rest)


def test_a_reply_with_no_verdict_leaves_asks_it_plainly_does_not_answer_open(ledger):
    """2026-12-26: every letter to the person carries every open ask as ``about``, so each reply
    owed a verdict on all of them. With no flag, an ask the reply is no plausible answer to
    (raises.plausible_answers) is recorded as not answered and printed, as --not-answer all would."""
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    for question in ("Cut the alpha?", "Rename bravo?"):
        command(home, seat, "send", "--to", TO, question)
    status = command(home, seat, "send", "--to", TO, "Where it stands.")
    fm = sent(seat, status)
    assert sorted(fm["about"].split()) == sorted(a.id for a in asks(home)) and "links" not in fm
    append(home, fact_from_port(fm, "s-aaaa-test", 1))

    aside = inject_letter(home.root, to="thread:work", body="how was lunch", re=status)
    result = cli(["send", "--room", str(seat), "--re", aside, "--to", TO, "--chatter", "fine"])
    assert result.returncode == 0, result.stderr
    assert "not answering 2 ask(s), each stays open:" in result.stderr
    assert all(a.id in result.stderr for a in asks(home))
    fm = sent(seat, result.stdout.strip())
    assert sorted(fm["not_answer"].split()) == sorted(a.id for a in asks(home))
    append(home, fact_from_port(fm, "s-aaaa-test", 1))
    command(home, seat, "send", "--re", aside, "--to", TO, "--chatter", "and dessert")
    assert all(a.open and not a.answer for a in asks(home))


def test_the_open_asks_list_puts_the_oldest_last_with_its_age():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from brr.loom.runtime.raises import ask_lines
    now = datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc)
    old = SimpleNamespace(id="w-old", born="2026-11-15T19:00:00+00:00", line="Merge it?")
    new = SimpleNamespace(id="w-new", born="2026-12-08T18:00:00+00:00", line="Cut it?")
    assert ask_lines([old, new], now) == ['  w-new · 1h · "Cut it?"', '  w-old · 23d · "Merge it?"']


def test_the_owner_table_reads_a_letter_about_open_asks(ledger):
    """2026-12-08 21:52Z: the first delivery from a thread with open asks carried ``about`` as a
    list of wish ids. ``OwnerProjection.read`` used it as a dict key, and every board render and
    boundary raised ``unhashable type: 'list'`` from then on, since the fact stays in the ledger."""
    from brr.loom.runtime.ledger import LedgerView
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.owners import letter_owners, letters_for
    home, seat = ledger
    channel(home)
    person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "Cut these three?")
    ask, = asks(home)
    cut = command(home, seat, "send", "--to", TO, "The cut list: a, b, c.")
    fact = fact_from_port(sent(seat, cut), "s-aaaa-test", 1)
    assert fact.data["about"] == [ask.id]
    append(home, fact)
    # The loom reads through a LedgerView (its incremental owner projection): that is the path that raised.
    view = LedgerView(read_facts(home))
    table = letter_owners(view, main_snapshot(home))
    assert cut in table
    letters_for(view, main_snapshot(home), "work")


def test_a_question_names_its_short_replies_with_choice(ledger):
    """board-lens rule 3: each --choice is a button on his card that sends its words; none is the default."""
    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "--for", root, "--choice", "merge", "--choice", "not yet",
            "Parser is green.\nMerge it now?")
    ask, = asks(home)
    assert ask.choices == ["merge", "not yet"]
    for refused, why in ((["--choice", "other"], "the card's own button"), (["--choice", " "], "empty"),
                         (["--choice", "x" * 41], "at most 40 characters")):
        assert why in command(home, seat, "send", "--to", TO, "--for", root, *refused, "Ask it once again?", ok=False)
    assert "--choice goes with --for" in command(home, seat, "send", "--to", TO, "--choice", "yes", "Fine?",
                                                 ok=False)
    assert len(asks(home)) == 1
    # a letter that files no ask (no question, or one already open) gives the choices nothing to sit on: refused,
    # never dropped
    assert "it files none" in command(home, seat, "send", "--to", TO, "--for", root, "--choice", "now",
                                      "Parser is green.", ok=False)


def test_choices_added_to_an_ask_he_already_has_are_not_mailed_again(ledger):
    """12-10: twelve asks filed by send --for had no choices; adding them with the ask verb re-sent each to him.
    A restated ask the person already has in their chat rides on the wish alone, and the card shows the choices."""
    home, seat = ledger
    channel(home)
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    root = person_wish(home, seat, "Ship the parser")
    command(home, seat, "send", "--to", TO, "--for", root, "Parser is green.\nMerge it now?")
    ask, = asks(home)
    before = sorted((seat / "port" / "out").iterdir())
    out = cli(["ask", "Merge it now?", "--for", root, "--choice", "merge", "--choice", "not yet",
               "--room", str(seat)])
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ask.id
    assert sorted((seat / "port" / "out").iterdir()) == before
    assert "already sent to" in out.stderr
    again, = asks(home)
    assert again.choices == ["merge", "not yet"]


@pytest.mark.parametrize("explicit", [False, True])
def test_cross_thread_ask_links_and_must_be_dispositioned_in_a_reply(ledger, explicit):
    home, seat = ledger
    channel(home)
    (home.root / "self/people/test/channels.toml").write_text('channels = ["mine:42", "mine:44"]\n')
    person_wish(home, seat, "Record a clean setup")
    first = command(home, seat, "send", "--to", TO, "May I reuse the key for a clean setup?")
    ask, = asks(home)
    earlier = datetime.now(timezone.utc) - timedelta(days=8)
    append(home, replace(fact_from_port(sent(seat, first), "s-aaaa-test", 1), at=earlier.isoformat()))

    strand = "s-aaaa-other"
    other = room(home.root, strand).parent
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "other", "strand": strand, "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    hidden = command(home, other, "send", "--to", TO,
                     f"Example:\nhttps://example.test/?ask={ask.id}\n```\n{ask.id}\n```")
    assert "links" not in sent(other, hidden)
    token = f"&{ask.id}" if explicit else ask.id
    result = cli(["send", "--room", str(other), "--to", "channel:mine/44",
                  f"Still open: the key ({token})."])
    assert result.returncode == 0, result.stderr
    assert result.stderr.splitlines().count(f'linked {ask.id}: "{ask.line}"') == 1
    parent = result.stdout.strip()
    fm = sent(other, parent)
    assert fm["links"].split() == [ask.id]
    assert "about" not in fm
    append(home, fact_from_port(fm, strand, 1))

    re_raise = command(home, other, "send", "--to", TO, f"Still open: the key ({ask.id}).", ok=False)
    assert f"{ask.id} was raised at" in re_raise

    reply = inject_letter(home.root, to="thread:other", body="What do you plan to do with it?", re=parent)
    facts = read_facts(home)
    letter = next(f for f in facts if f.id == reply)
    _prepare(home, strand, "other", 1, [letter], sender_threads(facts), facts, "hand")
    wake = (other / "port/wake.md").read_text()
    assert "unsettled asks carried by the letter this person replied to:" in wake
    # The one open ask is the carried one: it is listed there and not again as a recent raise.
    assert "recent open asks raised to this person" not in wake
    assert sum(row.strip().startswith(f"{ask.id} · ") for row in wake.splitlines()) == 1

    refused = command(home, other, "send", "--re", reply, "--to", TO, "--chatter", "A clean setup.", ok=False)
    assert f"--not-answer {ask.id}" in refused
    if explicit:
        command(home, other, "send", "--re", reply, "--to", TO, "--wish", ask.id, "A clean setup.")
        assert wishes(read_facts(home))[ask.id].answer == reply
    else:
        settled = command(home, other, "send", "--re", reply, "--to", TO, "--chatter",
                          "--not-answer", ask.id, "A clean setup.")
        append(home, fact_from_port(sent(other, settled), strand, 1))
        assert wishes(read_facts(home))[ask.id].open
        command(home, other, "send", "--re", reply, "--to", TO, "--chatter", "I'll send the recording.")


def test_an_ask_the_replied_letter_carries_is_not_also_a_recent_raise(ledger, monkeypatch):
    from brr.loom.runtime import raises, wishes as wishes_module
    from brr.loom.runtime.loom import _reply_context
    from brr.loom.runtime.wishes import Wish

    home, seat = ledger
    carried = Wish("w-carried", thread="work", sender="resident", line="Merge it?")
    reply = inject_letter(home.root, to="thread:work", body="Hm.", re="s-aaaa-test/sent")
    facts = read_facts(home)
    letter = next(f for f in facts if f.id == reply)
    rows = ["recent open asks raised to this person (last 7 days):",
            '  w-carried · thread:work · raised 5m ago · "Merge it?"']
    monkeypatch.setattr(wishes_module, "wishes", lambda facts: {carried.id: carried})
    monkeypatch.setattr(raises, "unsettled", lambda *a: [carried])
    monkeypatch.setattr(raises, "recent_by_person", lambda home, facts, found, people: {p: rows for p in people})
    context = _reply_context(facts, "work", [letter], seat)[reply]
    assert context.count("w-carried") == 1 and "recent open asks" not in context
    rows.append('  w-other · thread:work · raised 9m ago · "Ship it?"')
    context = _reply_context(facts, "work", [letter], seat)[reply]
    assert context.count("w-carried") == 1 and context.count("w-other") == 1
    assert context.index("unsettled asks carried") < context.index("recent open asks raised") < context.index("w-other")


def test_recent_asks_are_ranked_by_raise_across_only_that_persons_channels(ledger):
    from brr.loom.runtime.raises import recent_by_person
    from brr.loom.runtime.wishes import Wish

    home, _ = ledger
    channel(home)
    people = home.root / "self/people"
    (people / "test/channels.toml").write_text('channels = ["mine:42", "mine:44"]\n')
    (people / "other").mkdir()
    (people / "other/channels.toml").write_text('channels = ["mine:43"]\n')
    now = datetime.now(timezone.utc)
    found = {f"w-{i:012d}": Wish(f"w-{i:012d}", thread="work" if i % 2 else "other",
                                sender="resident", line=f"Question {i}?") for i in range(13)}

    def raise_at(i, to, ago):
        return Fact(kind="letter", by="strand:s-aaaa-test", at=(now - ago).isoformat(),
                    data={"to": to, "links": [f"w-{i:012d}"]})

    facts = [raise_at(i, TO if i % 2 else "channel:mine/44", timedelta(hours=25 - i)) for i in range(10)]
    facts.extend([
        raise_at(0, "channel:mine/44", timedelta(minutes=5)),
        raise_at(10, TO, timedelta(days=8)),
        raise_at(11, "channel:mine/43", timedelta(minutes=1)),
        raise_at(12, TO, timedelta(minutes=1)),
    ])
    found["w-000000000012"].answer = "p-test/answered"
    rows = recent_by_person(home, facts, found, {"person:test"}, now)["person:test"]
    assert rows[1] == '  w-000000000000 · thread:other · raised 5m ago · "Question 0?"'
    assert [int(row.split()[0].removeprefix("w-")) for row in rows[1:-1]] == [0, 9, 8, 7, 6, 5, 4, 3]
    assert rows[-1] == "  2 more"


@pytest.mark.parametrize("retire_after_drain", [False, True])
def test_ack_recovers_three_outcomes_in_a_fresh_room(ledger, monkeypatch, capsys, retire_after_drain):
    from brr.loom.runtime import acknowledgments, port
    from brr.loom.runtime.loom import _ingest
    from brr.loom.runtime.verbs_loom import _send

    home, seat = ledger
    channel(home)
    art = person_wish(home, seat, "Revise the art")
    command(home, seat, "send", "--to", TO, "Approve the outreach?")
    unrelated, = asks(home)
    command(home, seat, "send", "--to", TO, "Use the blue palette?")
    palette = next(w for w in asks(home) if w.id != unrelated.id)
    outgoing = command(home, seat, "send", "--to", TO, "Here is the current work.")
    append(home, fact_from_port(sent(seat, outgoing), seat.name, 1))
    incoming = inject_letter(
        home.root, to="thread:work", re=outgoing,
        body="Use the blue palette. Revise the art. Assess the rig. Find one technical user.",
    )
    outcomes = [(art, "Revise the art"), ("new:Assess the rig", "Assess the rig"),
                ("new:Find one technical user", "Find one technical user")]
    args = ["--to", TO, "--re", incoming, "--ack"]
    for target, words in outcomes:
        args += ["--wish", target, "--need", words, "--says", words + "."]
    args += ["--answer", palette.id, "I have the three outcomes."]

    def interrupted(home, fact):
        if fact.kind == "wish.need":
            raise OSError("injected ledger failure")
        return append(home, fact)

    with monkeypatch.context() as patch:
        patch.setattr(acknowledgments, "append", interrupted)
        assert _send(["--room", str(seat), *args]) == 1
    assert not any(parse_frontmatter(p.read_text()).get("re") == incoming
                   for p in (seat / "port/out").glob("*.md"))
    assert wishes(read_facts(home))[palette.id].answer == incoming

    if retire_after_drain:
        original = command(home, seat, "send", *args)
        assert "not_answer" not in sent(seat, original)
        _ingest(home)
        assert not list((seat / "port/out").glob("*.md"))

    seat.rename(home.root / "retired")
    successor = room(home.root, "s-aaaa-next").parent
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": successor.name, "gen": 2,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    with monkeypatch.context() as patch:
        patch.setenv("BRNRD_MARKS", "1")
        patch.delenv("BRNRD_SAY", raising=False)
        assert "refused at the door" in command(home, successor, "send", *args, ok=False)
    if not retire_after_drain:
        with monkeypatch.context() as patch:
            patch.setattr(port, "_newest_router", lambda _: (2, "aaaa"))
            assert _send(["--room", str(successor), *args]) == 1
            assert "inbox lease changed since preparation" in capsys.readouterr().err
        assert not list((successor / "port/out").glob("*.md"))

    ack = command(home, successor, "send", *args)
    assert ack.startswith(seat.name + "/")
    assert command(home, successor, "send", *args) == ack
    if retire_after_drain:
        assert ack == original
        assert not list((successor / "port/out").glob("*.md"))
    else:
        assert "not_answer" not in sent(successor, ack)
        assert len(list((successor / "port/out").glob("*.md"))) == 1
        _ingest(home)
    replies = [f for f in read_facts(home) if f.kind == "letter" and f.data.get("re") == incoming]
    assert [f.id for f in replies] == [ack]
    assert not list((successor / "port/out").glob("*.md"))

    found = wishes(read_facts(home))
    assert found[palette.id].answer == incoming
    assert found[unrelated.id].open and not found[unrelated.id].answer
    for _, words in outcomes:
        outcome, = [w for w in found.values() if w.line == words]
        row, = outcome.needs.values()
        assert row["source"]["letter"] == incoming
        assert row["state"] == "open"
    assert not any(f.kind.startswith("grant") for f in read_facts(home))


def test_joined_rig_restart_and_successor_edit(ledger):
    import signal
    import subprocess
    import sys

    from brr.loom.runtime.loom import _ingest
    from test_wake import ROOT, SRC, _env

    home, seat = ledger
    channel(home)
    art = person_wish(home, seat, "Revise the art")
    command(home, seat, "send", "--to", TO, "Approve the outreach?")
    unrelated, = asks(home)
    incoming = inject_letter(home.root, to="thread:work", body="Revise art, assess rig, and find a user.")
    opening = command(home, seat, "send", "--to", "thread:rig-joined-child",
                      "--repo", "none", "--wish", "new:Review opening",
                      "--re", incoming, "Review opening")
    _ingest(home)
    args = ["--to", TO, "--re", incoming, "--ack"]
    outcomes = [(art, "Revise the art"), ("new:Assess the rig", "Assess the rig"),
                ("new:Find one user", "Find one user")]
    for target, words in outcomes:
        args += ["--wish", target, "--need", words, "--says", words + "."]
    args += ["I have the three outcomes."]
    crash = """
import os, signal, sys
from brr.loom.runtime import acknowledgments
from brr.loom.runtime.__main__ import main

original = acknowledgments.append
def stop(home, fact):
    if fact.kind == "wish.need":
        os.kill(os.getpid(), signal.SIGKILL)
    return original(home, fact)

acknowledgments.append = stop
sys.exit(main())
"""
    interrupted = subprocess.run(
        [sys.executable, "-c", crash, "send", "--room", str(seat), *args],
        cwd=ROOT, env=_env(PYTHONPATH=str(SRC)), capture_output=True, timeout=60)
    assert interrupted.returncode == -signal.SIGKILL, interrupted.stderr
    seat.rename(home.root / "retired")
    successor = room(home.root, "s-aaaa-next").parent
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "work", "strand": successor.name, "gen": 2,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    ack = command(home, successor, "send", *args)
    _ingest(home)
    facts = read_facts(home)
    found = wishes(facts)
    assess, = [wish for wish in found.values() if wish.line == "Assess the rig"]
    command(home, successor, "wish", assess.id, "--need",
            "1:Assess the cold-start rig", "--say", incoming)

    facts = read_facts(home)
    assignments = [fact for fact in facts if fact.kind == "letter"
                   and fact.data.get("to") == "thread:rig-joined-child"]
    assert [fact.id for fact in assignments] == [opening]
    replies = [fact for fact in facts if fact.kind == "letter" and fact.data.get("re") == incoming
               and fact.data.get("to") == TO]
    assert [fact.id for fact in replies] == [ack]
    found = wishes(facts)
    assert found[unrelated.id].open and not found[unrelated.id].answer
    for _, words in outcomes:
        wish, = [wish for wish in found.values() if wish.line == words]
        active, = [row for row in wish.needs.values() if row["state"] == "open"]
        assert active["words"] == ("Assess the cold-start rig" if wish.id == assess.id else words)
        assert active["source"]["letter"] == incoming


@pytest.mark.parametrize("may_deliver", [False, True])
def test_worker_ask_routes_through_opener_unless_granted(ledger, may_deliver):
    from brr.loom.runtime.selfrepo import land_files

    home, seat = ledger
    channel(home)
    (home.root / "self/people/ada").mkdir(parents=True)
    (home.root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    path = "threads/work/README.md"
    original = (home.root / "self" / path).read_text()
    land_files(home.root, {path: original.replace("status: open", "status: open\nopened-by: thread:inbox")},
               "Set worker opener\n\n")
    root = person_wish(home, seat, "Ship the parser")
    if may_deliver:
        append(home, Fact(kind="lease", by="loom:aaaa",
                          data={"thread": "inbox", "strand": "s-aaaa-inbox", "gen": 1,
                                "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": []}))
        append(home, Fact(kind="wish.delivery.grant", by="strand:s-aaaa-inbox",
                          data={"thread": "work", "wishes": [root]}))
    ident = command(home, seat, "ask", "May I ship?", "--for", root)
    outgoing, = (seat / "port/out").glob("*.md")
    letter = parse_frontmatter(outgoing.read_text())
    assert letter["to"] == (TO if may_deliver else "thread:inbox")
    assert ident in letter["links"].split()
    command(home, seat, "ask", "May I ship?", "--for", root)
    assert list((seat / "port/out").glob("*.md")) == [outgoing]


def test_person_reply_carrying_a_wish_does_not_reopen_its_settled_thread(ledger):
    from brr.loom.runtime.lifecycle import read_thread

    home, seat = ledger
    channel(home)
    root = person_wish(home, seat, "Ship the parser")
    reply = inject_letter(home.root, to="thread:work", body="Keep that on file.")
    command(home, seat, "settle", "work", "--word", reply, "--why", "Done")
    assert read_thread(home, "work")["status"] == "settled"
    letter = command(home, seat, "send", "--to", TO, "--re", reply,
                     "--wish", root, "--no-need", "Recorded.")
    assert sent(seat, letter)["re"] == reply
    assert reply in {say.letter for say in wishes(read_facts(home))[root].says}
    assert read_thread(home, "work")["status"] == "settled"
    assert not any(f.kind == "thread.reopened" for f in read_facts(home))
