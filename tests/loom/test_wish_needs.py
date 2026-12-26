"""A wish's requirements as rows (wish.need): written by a stamp, shown at the wake, answered at delivery."""
import re

from brr.loom.runtime.ledger import inject_letter, read_facts
from brr.loom.runtime.wishes import wake_wishes, wishes
from test_wake import cli
from test_wishes import command, heard, ledger  # noqa: F401 - fixture


def rows(home, ident):
    return wishes(read_facts(home))[ident].needs


def test_a_stamp_of_a_new_letter_says_what_it_asks(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    later = inject_letter(home.root, to="thread:work", body="Keep the mock's headline and type")
    refused = command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident, "on it", ok=False)
    assert "--need" in refused and "--no-need" in refused
    command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident,
            "--need", "the mock's headline and type", "on it")
    row = rows(home, ident)[1]
    assert (row["words"], row["state"], row["source"]["letter"]) == ("the mock's headline and type", "open", later)
    # The same letter again is a reply, not a new say: no row owed.
    command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident, "still on it")
    third = inject_letter(home.root, to="thread:work", body="thanks")
    command(home, seat, "send", "--re", third, "--to", "thread:other", "--wish", ident, "--no-need", "ok")
    assert len(rows(home, ident)) == 1


def test_wish_say_alone_is_held_to_the_same_rule(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    later = inject_letter(home.root, to="thread:work", body="and the wheel on the first screen")
    assert "--need" in command(home, seat, "wish", ident, "--say", later, ok=False)
    command(home, seat, "wish", ident, "--say", later, "--need", "the wheel on the first screen")
    assert rows(home, ident)[1]["words"] == "the wheel on the first screen"


def test_a_change_is_a_new_row_and_the_old_one_stays_readable(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    command(home, seat, "wish", ident, "--need", "five camera shots", "--proposed")
    command(home, seat, "wish", ident, "--need", "1:six screens from his handover file",
            "--source", "brnrd-landing-handover.html")
    found = rows(home, ident)
    assert found[1]["state"] == "changed" and found[1]["by_row"] == 2
    assert found[2]["replaces"] == 1 and found[2]["source"] == {"file": "brnrd-landing-handover.html"}
    listing = command(home, seat, "wish", ident, "--needs")
    assert "rows: 1 · 0 met · 1 open" in listing and "[changed] five camera shots · by row 2" in listing
    assert "no row 9" in command(home, seat, "wish", ident, "--need", "9:words", ok=False)
    assert "names its source" in command(home, seat, "wish", ident, "--need", "unsourced", ok=False)


def test_delivery_is_held_by_waiting_rows_unless_it_names_them(ledger, tmp_path):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    command(home, seat, "wish", ident, "--need", "the headline", "--source", "mock.html")
    command(home, seat, "wish", ident, "--need", "the story shots", "--source", "mock.html")
    shipped = tmp_path / "landing.html"
    shipped.write_text("<h1>")
    deliver = ("wish", ident, "--result", f"file:{shipped}", "--line", "the landing", "--deliver")
    refused = command(home, seat, *deliver, ok=False)
    assert "2 waiting row(s)" in refused and "--not-yet 1,2" in refused
    command(home, seat, "wish", ident, "--need", "1", "--met", f"file:{shipped}")
    assert rows(home, ident)[1]["state"] == "met"
    assert "--not-yet 2" in command(home, seat, *deliver, ok=False)
    assert "no waiting row 1" in command(home, seat, *deliver, "--not-yet", "1", ok=False)
    command(home, seat, *deliver, "--not-yet", "2")
    result = wishes(read_facts(home))[ident].results[-1]
    assert result["delivered"] and result["not_yet"] == [2]
    # The letter the loom writes for the delivery says what it leaves, in words.
    sent = [p.read_text() for p in sorted((seat / "port" / "out").glob("*.md"))]
    told = [text for text in sent if f"delivered &{ident}" in text]
    assert told and "\nrows: 1 of 2 met; not in this delivery: 2. the story shots\n" in told[-1], sent


def test_an_answered_send_is_held_by_the_same_gate(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    command(home, seat, "wish", ident, "--need", "the headline", "--source", "mock.html")
    later = inject_letter(home.root, to="thread:work", body="is it up?")
    send = ("send", "--re", later, "--to", "thread:other", "--wish", ident, "--no-need", "--answered")
    refused = command(home, seat, *send, "here it is", ok=False)
    assert "1 waiting row(s)" in refused and "--not-yet 1" in refused
    assert not wishes(read_facts(home))[ident].results
    assert "--answered" in command(home, seat, "send", "--re", later, "--to", "thread:other",
                                   "--wish", ident, "--no-need", "--not-yet", "1", "ok", ok=False)
    command(home, seat, *send, "--not-yet", "1", "here it is, the headline next")
    result = wishes(read_facts(home))[ident].results[-1]
    assert result["delivered"] and result["not_yet"] == [1]


def test_only_a_person_letter_drops_a_row(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    command(home, seat, "wish", ident, "--need", "a playground", "--proposed")
    assert "--say" in command(home, seat, "wish", ident, "--need", "1", "--dropped", ok=False)
    letter = inject_letter(home.root, to="thread:work", body="no playground")
    command(home, seat, "wish", ident, "--need", "1", "--dropped", "--say", letter)
    assert rows(home, ident)[1]["state"] == "dropped"
    assert "rows: 0" in command(home, seat, "wish", ident, "--needs")


def test_a_child_takes_the_parents_waiting_rows_and_meets_them_back(ledger):
    home, seat = ledger
    parent = heard(home, seat, "Make the landing")
    command(home, seat, "wish", parent, "--need", "the headline", "--source", "mock.html")
    command(home, seat, "wish", parent, "--need", "the shots", "--source", "mock.html")
    command(home, seat, "wish", parent, "--need", "1", "--met", "letter:x")
    child = command(home, seat, "wish", "new", "--line", "the shots", "--parent", parent, "--thread", "other")
    carried = rows(home, child)
    assert list(carried) == [1] and carried[1]["of"] == {"wish": parent, "n": 2}
    command(home, seat, "wish", child, "--need", "1", "--met", "letter:y")
    assert rows(home, parent)[2]["state"] == "met" and rows(home, parent)[2]["via"] == child


def test_the_wake_shows_a_count_line_and_the_first_waiting_rows(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    for i in range(7):
        command(home, seat, "wish", ident, "--need", f"row {i}", "--source", "mock.html")
    assert "bare number" in command(home, seat, "wish", ident, "--need", "8", "--proposed", ok=False)
    command(home, seat, "wish", ident, "--need", "a proposal", "--proposed")
    command(home, seat, "wish", ident, "--need", "1", "--met", "letter:x")
    section = wake_wishes(read_facts(home), "work")
    assert f"rows: 8 · 1 met · 6 open · 1 proposed, waiting on the person · whole list: wish {ident} --needs" in section
    assert "2. [open] row 1" in section and "6. [open] row 5" in section and "7. [open]" not in section


def test_the_board_data_carries_counts_for_the_bar(ledger):
    from brr.loom.runtime.needs import board_rows
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    command(home, seat, "wish", ident, "--need", "a", "--source", "f")
    command(home, seat, "wish", ident, "--need", "b", "--proposed")
    command(home, seat, "wish", ident, "--need", "1", "--met", "letter:x")
    data = board_rows(wishes(read_facts(home))[ident])
    assert {k: data[k] for k in ("total", "met", "open", "proposed")} == {"total": 2, "met": 1, "open": 0, "proposed": 1}
    assert [r["n"] for r in data["rows"]] == [2, 1]


def test_the_bar_tells_a_checked_row_from_one_met_on_word(ledger, tmp_path):
    from brr.loom.runtime.needs import board_rows
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    for words in ("a", "b"):
        command(home, seat, "wish", ident, "--need", words, "--source", "f")
    shipped = tmp_path / "landing.html"
    shipped.write_text("<h1>")
    command(home, seat, "wish", ident, "--need", "1", "--met", f"file:{shipped}")
    command(home, seat, "wish", ident, "--need", "2", "--met", "letter:x")
    data = board_rows(wishes(read_facts(home))[ident])
    assert (data["met"], data["checked"]) == (2, 1)
    assert {r["n"]: r["met_by"] for r in data["rows"]} == {1: "checked", 2: "word"}


def _rooms_wish(home, seat):
    """w-udz2vgl24fpf as it stood on 2026-12-07: two rows from two of his letters."""
    ident = heard(home, seat, "The rooms folder stops growing")
    clean = inject_letter(home.root, to="thread:work", body="rooms get cleaned when a worker ends")
    same = inject_letter(home.root, to="thread:work", body="a strand that molts starts in the same room")
    command(home, seat, "wish", ident, "--say", clean, "--need", "rooms are cleaned when a worker ends")
    command(home, seat, "wish", ident, "--say", same, "--need", "a molt reuses its room")
    return ident, clean.rsplit("/", 1)[-1].rsplit(":", 1)[-1], same.rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def test_a_left_written_from_memory_cannot_drop_his_rows(ledger):
    home, seat = ledger
    ident, clean, same = _rooms_wish(home, seat)
    steps = ["PR #1 reaper", f"reuse ({same})"]
    notice = command(home, seat, "wish", ident, "--left", steps[0], "--left", steps[1])
    first = f"1. [open] rooms are cleaned when a worker ends ({clean})"
    assert notice.splitlines() == [f"--left kept 1 waiting row(s) on {ident}: {first}", ident]
    assert wishes(read_facts(home))[ident].left["steps"] == steps
    assert rows(home, ident)[1]["state"] == "open"
    assert first in command(home, seat, "wish", ident, "--needs")

    later = inject_letter(home.root, to="thread:work", body="Keep the exit log")
    command(home, seat, "wish", ident, "--say", later, "--need", "keep the exit log")
    third = f"3. [open] keep the exit log ({later.rsplit('/', 1)[-1].rsplit(':', 1)[-1]})"
    notice = command(home, seat, "wish", ident, "--left", "same")
    assert notice.splitlines() == [f"--left kept 2 waiting row(s) on {ident}: {first} | {third}", ident]
    assert wishes(read_facts(home))[ident].left["steps"] == steps
    assert all(row["state"] == "open" for row in rows(home, ident).values())
    listed = command(home, seat, "wish", ident, "--needs")
    assert first in listed and third in listed


def test_the_inbox_wake_shows_another_threads_rows_with_their_letters(ledger):
    # Gen 652 woke in the inbox and saw the wish as one held line, no rows.
    from io import StringIO
    from brr.loom.runtime.selfrepo import room, run_wake
    from brr.loom.runtime.snapshot import _wish_rows
    home, seat = ledger
    ident, clean, same = _rooms_wish(home, seat)
    step = "measure the rooms folder"
    command(home, seat, "wish", ident, "--left", step)
    for i in range(5):
        command(home, seat, "wish", ident, "--need", f"extra {i}", "--source", "notes.md")
    command(home, seat, "wish", ident, "--left", "same")
    out = StringIO()
    assert run_wake(room(home.root, "s-aaaa-inbox"), home.main_thread(), stdout=out) == 0
    held = out.getvalue().split("## Held\n", 1)[1].split("\n## ", 1)[0]
    lines = held.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith(f"held {ident}"))
    assert lines[at].endswith(f" · next: {step}")
    assert lines[at + 1] == f"  1. [open] rooms are cleaned when a worker ends ({clean})"
    assert lines[at + 2] == f"  2. [open] a molt reuses its room ({same})"
    assert lines[at + 6] == f"  +2 more: wish {ident} --needs"

    facts = read_facts(home)
    board = next(row for row in _wish_rows(wishes(facts), facts) if row["id"] == ident)
    assert board["left"]["steps"] == [step]
    assert [(row["n"], row["state"], row["words"]) for row in board["needs"]["rows"][:2]] == [
        (1, "open", "rooms are cleaned when a worker ends"),
        (2, "open", "a molt reuses its room"),
    ]


def test_the_threads_own_wake_says_how_many_rows_it_did_not_print(ledger):
    home, seat = ledger
    ident, clean, _ = _rooms_wish(home, seat)
    for i in range(4):
        command(home, seat, "wish", ident, "--need", f"extra {i}", "--source", "notes.md")
    section = wake_wishes(read_facts(home), "work")
    assert f"    1. [open] rooms are cleaned when a worker ends ({clean})" in section
    assert f"    +1 more: wish {ident} --needs" in section


def test_needs_with_no_wish_lists_every_waiting_row(ledger, tmp_path):
    # His 01:03Z question, "was anything dropped?", has one command for an answer.
    home, seat = ledger
    ident, clean, same = _rooms_wish(home, seat)
    other = heard(home, seat, "The landing")
    command(home, seat, "wish", other, "--need", "slide 04 for a stranger", "--source", "notes.md")
    shipped = tmp_path / "x.html"
    shipped.write_text("x")
    command(home, seat, "wish", other, "--result", f"file:{shipped}", "--line", "landing", "--deliver", "--not-yet", "1")
    listing = command(home, seat, "wish", "--needs")
    assert f"1. [open] rooms are cleaned when a worker ends ({clean})" in listing
    assert f"{other} · delivered" in listing and "slide 04 for a stranger" in listing
    assert "only --needs" in command(home, seat, "wish", "--left", "x", ok=False)


def test_a_held_cut_names_the_wishes_that_carry_his_rows(ledger):
    # Today's inbox: 71 held wishes, a 4000-byte Held, 69 cut. A cut wish's rows are named, never silent.
    from brr.loom.runtime.queues import held_rows_for
    from brr.loom.runtime.selfrepo import fit_held
    from brr.loom.runtime.wishes import waits_on
    home, seat = ledger
    ident, _, _ = _rooms_wish(home, seat)
    found = wishes(read_facts(home))
    rows = held_rows_for(found, waits_on(found, {}), home.main_thread(), home.main_thread())
    filler = [f"held w-fill{i:02} · work · \"{'x' * 80}\"" for i in range(30)]
    held = fit_held([], [], filler + rows, 1200)
    assert f"held {ident}" not in held
    assert f"[The person's waiting rows on cut wishes: {ident} 2. Read: brnrd runtime wish --needs]" in held
    assert len(held.encode("utf-8")) <= 1200


def test_a_queue_note_that_overflows_keeps_the_goal_and_counts_the_cut():
    # 2026-12-14 inbox gen 805: forty bearing rows made a note bigger than the
    # remainder, and fit_held threw the goal rows away with it.
    from brr.loom.runtime.selfrepo import fit_held
    goal = "goal earning: " + ("x" * 260)
    rows = [f"held w-{i:04} · work · \"row\"\n  waiting: on a letter that names nothing\n" for i in range(40)]
    held = fit_held([goal], [], rows, 500)
    assert held
    assert goal in held
    assert "The person's waiting rows on cut wishes" not in held
    assert len(held.encode("utf-8")) <= 500
    note = re.search(r"\[Cut (\d+) queue rows\. Whole in brnrd runtime wishes\.\]", held)
    assert note
    shown = sum(1 for row in rows if row in held)
    assert int(note.group(1)) == len(rows) - shown


def test_a_cut_count_narrows_the_goal_so_the_line_still_fits():
    # The short count is smaller than the named note and still has to fit when the goal
    # has already taken the budget. A goal that fits beside the count stays.
    from brr.loom.runtime.selfrepo import fit_held
    small = "SMALL-GOAL"
    big = "BIG-GOAL " + ("y" * 300)
    rows = [f"held w-{i} · work\n  1. [open] " + ("z" * 160) + f" {i}\n" for i in range(3)]
    heading = len("## Held\n".encode("utf-8"))
    small_line = len(f"{small}\n".encode("utf-8"))
    big_line = len(f"{big}\n".encode("utf-8"))
    short = len("[Cut 3 queue rows. Whole in brnrd runtime wishes.]\n".encode("utf-8"))
    # Both goals fit, and one byte less than the count remains. The count stays by dropping the big goal.
    budget = heading + small_line + big_line + short - 1
    held = fit_held([small, big], [], rows, budget)
    assert held
    assert "SMALL-GOAL" in held
    assert "BIG-GOAL" not in held
    assert "The person's waiting rows on cut wishes" not in held
    assert len(held.encode("utf-8")) <= budget
    note = re.search(r"\[Cut (\d+) queue rows\. Whole in brnrd runtime wishes\.\]", held)
    assert note
    shown = sum(1 for row in rows if row in held)
    assert int(note.group(1)) == len(rows) - shown


def test_a_letter_after_delivery_is_work_again_never_nothing(ledger, tmp_path):
    """12754, 2026-12-07: his letter came at 15:36Z after the 06:59Z delivery, was stamped
    --no-need, and the wish stayed delivered. Now --no-need there passes with the row and the verdict
    printed, and a row written after the delivery reads the wish as granting until the next delivery."""
    home, seat = ledger
    ident = heard(home, seat, "Make the landing")
    shipped = tmp_path / "landing.html"
    shipped.write_text("<h1>")
    deliver = ("wish", ident, "--result", f"file:{shipped}", "--line", "the landing", "--deliver")
    command(home, seat, *deliver)
    assert wishes(read_facts(home))[ident].state == "delivered"
    thanks = inject_letter(home.root, to="thread:work", body="nice, thanks")
    passed = cli(["send", "--room", str(seat), "--re", thanks, "--to", "thread:other", "--wish", ident,
                  "--no-need", "ok"])
    assert passed.returncode == 0, passed.stderr
    assert f"--no-need on {ident} (delivered)" in passed.stderr and "--accept" in passed.stderr
    assert wishes(read_facts(home))[ident].state == "delivered"
    later = inject_letter(home.root, to="thread:work", body="the wheel should turn on scroll")
    command(home, seat, "send", "--re", later, "--to", "thread:other", "--wish", ident,
            "--need", "the wheel turns on scroll", "on it")
    assert wishes(read_facts(home))[ident].state == "granting"
    # The next delivery answers the row like any other, and the wish reads delivered again.
    command(home, seat, "wish", ident, "--need", "1", "--met", f"file:{shipped}")
    command(home, seat, *deliver)
    assert wishes(read_facts(home))[ident].state == "delivered"
