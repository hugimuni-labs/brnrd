"""A park that waits on a person's act the loom cannot see is refused until an ask puts it on the board."""
import re

from brr.loom.runtime.ledger import read_facts
from types import SimpleNamespace

import pytest

from brr.loom.runtime.unasked import check, person_act
from brr.loom.runtime.wishes import wishes
from test_wishes import command, heard, ledger  # noqa: F401 - fixture

# The park that opened this check, verbatim: w-udz2vgl24fpf, 2026-12-08 01:56Z, at: a time, no ask.
TONIGHT = ("waiting: verified 01:55Z: 21 GiB free (16 at 19:25Z), cleanup-time snapshots aged out; "
           "Waits his pick of list B and a quiet machine for the rest")


def test_a_clock_park_on_his_pick_is_refused_with_the_ask_to_file(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Free disk space")
    refused = command(home, seat, "wish", ident, "--read", TONIGHT,
                      "--wait", "at:2030-01-01T07:00:00Z", ok=False)
    assert "his pick" in refused and "no open ask" in refused
    # The night route is named: the ask is the body's to file at the park's time.
    assert '"at 2030-01-01T07:00:00Z file the ask for his pick" waits on you' in refused
    # The refusal ends with the ask to file, copyable, keeping the park's time as the ask's default.
    example = refused.rsplit("e.g. ", 1)[1]
    assert re.match(rf'brnrd runtime ask ".+\?" --for {ident} --rec ".+" --default-at 2030-01-01T07:00:00Z', example)
    assert not any(r["reading"] == TONIGHT for r in wishes(read_facts(home))[ident].reads)
    # Filed, the ask is on the board; the same park then passes.
    command(home, seat, "ask", "Which of list B may I delete?", "--for", ident, "--rec", "the caches")
    command(home, seat, "wish", ident, "--read", TONIGHT, "--wait", "at:2030-01-01T07:00:00Z")


def test_a_prose_park_on_his_word_is_refused(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Draw the pictures")
    refused = command(home, seat, "wish", ident, "--read", "waiting: his word on the pictures, through the inbox",
                      ok=False)
    assert "his word" in refused and "--default-at" not in refused


def test_parks_the_loom_can_end_pass(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Ship it")
    # A morning pass: a time, for a send in his day, nothing asked of him.
    command(home, seat, "wish", ident, "--read", "waiting: his morning, 07:00Z, for the one message and the delivery",
            "--wait", "at:2030-01-01T07:00:00Z")
    command(home, seat, "wish", ident, "--read", "waiting: 07:00Z pass; #12 merged by him, he was told in ke6pa",
            "--wait", "at:2030-01-01T07:00:00Z")
    # The machine ends these; the words name what comes after.
    command(home, seat, "wish", ident, "--read", "waiting: CI on #12, then his merge",
            "--wait", "ci:owner/repo@abcdef1")
    command(home, seat, "wish", ident, "--read", "waiting: his merge of #12", "--wait", "pr:owner/repo#12")


def test_a_delivered_wish_waits_on_his_verdict_in_plain_view(ledger, tmp_path):
    home, seat = ledger
    ident = heard(home, seat, "Ship it")
    shipped = tmp_path / "out.txt"
    shipped.write_text("x")
    command(home, seat, "wish", ident, "--result", f"file:{shipped}", "--line", "shipped", "--deliver")
    command(home, seat, "wish", ident, "--read", "waiting: his acceptance of the delivery",
            "--wait", "at:2030-01-01T07:00:00Z")


def test_the_words_that_name_his_act():
    names = ("arseni",)
    for text in ("his pick of list B", "his explicit go for the friction verb", "Arseni's decision on the v7 film",
                 "Arseni’s signed-in rehearsal near noon", "held until he accepts the redrawn picture",
                 "his phone check of the live landing", "his three picks", "his yes on publishing 0.9.0",
                 "a reply from the person", "his word on the pictures, through the inbox"):
        assert person_act(text, names), text
    for text in ("his morning, 07:00Z", "deliver in his day citing 12434", "brnrd#2979 merged by him",
                 "he was told in 4ecq9", "send it to him before 21:30Z", "the inbox's signed-in check",
                 "the morning pass for his line and the cap proposal", "his metrics screenshot then",
                 "inbox decides after the sixth letter", "it is 01:07 his time",
                 # The inbox acts first; the wait is on it, and his merge comes after.
                 "inbox opens the PR from loom/install-line 6474feaa and he merges"):
        assert not person_act(text, names), text


def test_a_night_park_that_files_the_ask_at_its_time_waits_on_the_body(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Free disk space")
    night = "waiting: at the 07:00Z pass file the ask for his pick of list B, in his day"
    command(home, seat, "wish", ident, "--read", night, "--wait", "at:2030-01-01T07:00:00Z")
    # With no clock to wake on, the same words wait on nobody: refused.
    other = heard(home, seat, "Draw the pictures")
    refused = command(home, seat, "wish", other, "--read", night, ok=False)
    assert "his pick" in refused


def _wish(ident, sender, parent=None):
    return SimpleNamespace(id=ident, sender=sender, parent=parent, state="heard", open=True)


def test_only_an_ask_is_skipped_an_own_wish_on_his_word_is_checked():
    reading = "waiting: his word on the pictures"
    ask = {"w-p": _wish("w-p", "person"), "w-a": _wish("w-a", "resident", parent="w-p")}
    check(ask, "w-a", None, reading)  # the ask is itself the board's record
    for wish in (_wish("w-o", "self"), _wish("w-o", "resident")):  # own-origin; onboarding (no parent)
        with pytest.raises(ValueError, match="his word"):
            check({"w-o": wish}, "w-o", None, reading)


# The two parks that held a promised list 15 hours, verbatim: 2026-12-25 19:32Z and 2026-12-26 09:00Z.
SHEET = ("waiting: the one-screen meeting sheet goes to him 2026-12-27 09:00Z; one open act left, the email to HR")
LIST = "waiting: whether Arseni posts the reply to Steve_Canada; he is asleep, asked again in the morning list"


@pytest.mark.parametrize("reading, on", [
    (SHEET, "any(letter:any, at:2030-01-01T09:00:00Z)"), (LIST, "any(letter:any, at:2030-01-01T09:00:00Z)"),
    (LIST, "letter:any"), (LIST, "any(letter:any, pr:owner/repo#12)")])
def test_a_park_on_any_letter_that_names_the_person_is_refused(ledger, reading, on):
    home, seat = ledger
    ident = heard(home, seat, "The morning list")
    refused = command(home, seat, "wish", ident, "--read", reading, "--wait", on, ok=False)
    assert "no open ask" in refused and "send it now" in refused and f"--for {ident}" in refused
    assert ("--default-at 2030-01-01T09:00:00Z" in refused) == ("at:" in on)
    assert not wishes(read_facts(home))[ident].reads


def test_the_exits_the_refusal_names_all_pass(ledger):
    home, seat = ledger
    on = "any(letter:any, at:2030-01-01T09:00:00Z)"
    # The body's own act on a clock: the timer alone.
    ident = heard(home, seat, "The meeting sheet")
    command(home, seat, "wish", ident, "--read", SHEET, "--wait", "at:2030-01-01T09:00:00Z")
    # The ask, on this wish; and from another wish that names it.
    ask = command(home, seat, "ask", "Will you post the reply?", "--for", ident, "--rec", "post it")
    command(home, seat, "wish", ident, "--read", LIST, "--wait", on)
    other = heard(home, seat, "The Reddit asker")
    command(home, seat, "wish", other, "--read", LIST, "--wait", on, ok=False)
    command(home, seat, "wish", other, "--read", f"{LIST} (ask {ask})", "--wait", on)


def test_a_park_on_a_threads_letter_passes(ledger):
    home, seat = ledger
    ident = heard(home, seat, "Ship it")
    # Recorded parks, verbatim; the last names him after the worker.
    for reading in ("waiting: the bedrock-tank worker's draft PR report",
                    "waiting: board-cost's green letter for the publisher PR",
                    "waiting: the note-reaches worker's PR, as a letter; Arseni is mid-form on n8n"):
        command(home, seat, "wish", ident, "--read", reading, "--wait", "any(letter:any, at:2030-01-01T09:00:00Z)")
