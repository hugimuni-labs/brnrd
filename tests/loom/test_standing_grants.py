"""Standing grants (threads/kept-word, PR 4): a person's sentence kept with their words, cited by a final mark.

The replay is the slip of 2026-12-07: a standing word ("you can always …") lived only in prose, so
nothing read it at the moment a hand was refused. Here it is a fact a body can write only from a
person's letter that holds the quoted words, and a final mark cites it by id.
"""

import json
import subprocess

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime import grants, jack
from brr.loom.runtime.jack import execute
from brr.loom.runtime.ledger import append, read_facts
from test_final_rule import _letter, _room
from test_guards import STRAND, _call

HIS = "cloud:telegram:1:2610"
WORDS = "PRs on brnrd: you can always merge green ones yourself, no need to ask"


def _grant(monkeypatch, room, *argv):
    monkeypatch.setenv("BRNRD_ROOM", str(room))
    monkeypatch.setenv("BRNRD_THREAD", "ta")
    return grants.main(list(argv))


def _standing(home):
    return [f for f in read_facts(home) if f.kind == grants.STANDING]


def _pre(room, command):
    return json.loads(execute("pre", room, _call("Bash", command=command)))["hookSpecificOutput"]


def test_a_grant_keeps_their_words_and_a_final_mark_cites_it(tmp_path, monkeypatch, capsys):
    room, home = _room(tmp_path, [_letter(HIS, WORDS)])
    assert _grant(monkeypatch, room, "--re", "2610", "--quote", "merge green ones   yourself",
                  "--hand", "gh pr merge", "merge green PRs on brnrd") == 0
    fact, = _standing(home)
    assert fact.data["letter"] == HIS and fact.data["person"] == "person:arseni"
    assert fact.data["quote"] == "merge green ones yourself" and fact.data["label"] == "merge green PRs on brnrd"
    ident = fact.data["grant"]
    assert f"grant:{ident} · gh pr merge · merge green PRs on brnrd (2610)" in capsys.readouterr().out
    monkeypatch.setenv("BRNRD_WALL", "1")
    said = _pre(room, f'BRNRD_SAY="final · merge brnrd#12 · grant:{ident}" gh pr merge 12')
    assert said["permissionDecision"] == "allow"
    assert f"granted: merge brnrd#12 (final) by {HIS}" in said["additionalContext"]
    receipt, = [f for f in read_facts(home) if f.kind == "guard.granted"]
    assert receipt.data["letter"] == HIS


def test_a_body_cannot_grant_itself_nor_put_words_in_a_persons_mouth(tmp_path, monkeypatch, capsys):
    own = "s-aaaa-ta/x1"
    room, home = _room(tmp_path, [_letter(own, "I may always merge green ones myself", sender="s-aaaa-ta"),
                                  _letter(HIS, WORDS)])
    # Its own letter: refused at the grant.
    assert _grant(monkeypatch, room, "--re", own, "--quote", "merge green ones myself",
                  "--hand", "gh pr merge", "merge green PRs") == 1
    assert "only a person grants" in capsys.readouterr().err
    # His letter, words he did not write: refused at the grant.
    assert _grant(monkeypatch, room, "--re", "2610", "--quote", "merge anything yourself",
                  "--hand", "gh pr merge", "merge PRs") == 1
    assert "--quote is not in " + HIS in capsys.readouterr().err
    # Too few words to be a sentence of his: refused.
    assert _grant(monkeypatch, room, "--re", "2610", "--quote", "yourself",
                  "--hand", "gh pr merge", "merge PRs") == 1
    assert _standing(home) == []
    # A fact written past the verb, with words the letter lacks, stands for nothing: the mark is refused too.
    append(home, Fact(kind=grants.STANDING, by=f"strand:{STRAND}", id="grant.standing:forged1",
                      data={"grant": "forged1", "letter": HIS, "person": "person:arseni",
                            "quote": "merge anything yourself", "hand": "gh pr merge", "label": "merge PRs",
                            "thread": "ta", "strand": STRAND}))
    append(home, Fact(kind=grants.STANDING, by=f"strand:{STRAND}", id="grant.standing:forged2",
                      data={"grant": "forged2", "letter": own, "person": "s-aaaa-ta",
                            "quote": "merge green ones myself", "hand": "gh pr merge", "label": "merge PRs",
                            "thread": "ta", "strand": STRAND}))
    assert grants.standing(read_facts(home)) == []
    monkeypatch.setenv("BRNRD_WALL", "1")
    for forged in ("forged1", "forged2", "nosuch"):
        said = _pre(room, f'BRNRD_SAY="final · merge brnrd#12 · grant:{forged}" gh pr merge 12')
        assert said["permissionDecision"] == "deny"
        assert f"grant:{forged} names no standing grant" in said["permissionDecisionReason"]
    assert [f for f in read_facts(home) if f.kind == "guard.granted"] == []


def test_a_dropped_grant_no_longer_lets_a_final_act_through(tmp_path, monkeypatch, capsys):
    room, home = _room(tmp_path, [_letter(HIS, WORDS)])
    assert _grant(monkeypatch, room, "--re", HIS, "--quote", "merge green ones yourself",
                  "--hand", "gh pr merge", "merge green PRs") == 0
    ident = _standing(home)[0].data["grant"]
    assert _grant(monkeypatch, room, "--drop", f"grant:{ident}") == 0
    assert grants.standing(read_facts(home)) == []
    capsys.readouterr()
    assert _grant(monkeypatch, room, "--list") == 0
    assert capsys.readouterr().out == "no standing grants"


def test_the_wake_section_is_eight_lines_of_at_most_120_chars():
    facts = [_letter(HIS, WORDS)]
    for i in range(10):
        facts.append(Fact(kind=grants.STANDING, by=f"strand:{STRAND}", id=f"grant.standing:g{i}",
                          at=f"2026-12-08T10:0{i}:00+00:00",
                          data={"grant": f"g{i}", "letter": HIS, "person": "person:arseni",
                                "quote": "merge green ones yourself", "hand": "gh pr merge",
                                "label": "merge green PRs " + "and more words " * 12,
                                "thread": "ta", "strand": STRAND}))
    text = grants.grants_section(facts)
    lines = text.splitlines()
    assert lines[0] == "## Grants" and lines[-1] == "[2 more: brnrd runtime grant --list]"
    rows = lines[1:-1]
    assert len(rows) == 8 and all(len(r) <= grants.LINE_MAX for r in rows)
    assert rows[0].startswith("- grant:g9 · gh pr merge · merge green PRs") and rows[0].endswith("… (2610)")
    assert grants.grants_section([_letter(HIS, WORDS)]) == ""


def test_a_refused_hand_names_itself_and_its_grants(tmp_path, monkeypatch):
    room, home = _room(tmp_path, [_letter(HIS, WORDS)])
    assert _grant(monkeypatch, room, "--re", "2610", "--quote", "merge green ones yourself",
                  "--hand", "gh pr merge", "merge green PRs") == 0
    ident = _standing(home)[0].data["grant"]
    monkeypatch.setenv("BRNRD_WALL", "1")
    # By the wall: an unmarked gh call the sandbox stopped.
    hit = json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr merge 12"},
                      "hook_event_name": "PostToolUseFailure",
                      "tool_response": {"stdout": "", "stderr": "error connecting: host is not on the allow list"}})
    said = jack._wall_hit(room, hit)
    assert "the wall held this call" in said
    assert f"refused: gh by wall; its grants (a final mark may cite one):\n- grant:{ident} · gh pr merge" in said
    # By a site: a marked call that left and failed, once per hand per body.
    site = json.dumps({"tool_name": "Bash", "tool_input": {"command": "BRNRD_SAY=look curl https://reddit.com/r/x"},
                       "hook_event_name": "PostToolUseFailure", "error": "Exit code 22\nHTTP 403"})
    said = jack._site_refused(room, site)
    assert said == "refused: curl by site; no grant on this hand (1 on other hands: brnrd runtime grant --list)"
    assert jack._site_refused(room, site) == ""
    # By a guard: a final mark that cites nothing.
    said = _pre(room, 'BRNRD_SAY="final · merge brnrd#12 · soon" gh pr merge 12')
    assert said["permissionDecision"] == "deny"
    assert f"refused: gh by guard; its grants (a final mark may cite one):\n- grant:{ident}" in said[
        "permissionDecisionReason"]


def test_marked_gh_pending_checks_are_not_a_site_refusal(tmp_path, monkeypatch):
    room, _ = _room(tmp_path, [])
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\nprintf 'build\tpending\n'\nexit 8\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("BRNRD_WALL", "1")
    command = 'BRNRD_SAY="look" gh pr checks 3404'
    assert _pre(room, command)["permissionDecision"] == "allow"
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    assert result.returncode == 8
    assert result.stdout == "build\tpending\n"

    def post(error):
        payload = {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
                   "tool_input": {"command": command}, "error": error,
                   "tool_response": {"stdout": result.stdout, "stderr": result.stderr}}
        return execute("post", room, json.dumps(payload))

    assert "refused: gh by site" not in post(f"Exit code {result.returncode}\n{result.stdout}")
    assert "refused: gh by site" in post("Exit code 1\nHTTP 403: Forbidden")
    assert "refused: gh by site" not in post("Exit code 1\nHTTP 403: Forbidden")


def test_a_message_that_says_a_wall_refused_is_held_once_with_the_grants(tmp_path, monkeypatch, capsys):
    """PR 5 (cant.py): "Reddit refuses me" handed nothing over, so the old hold let it through.
    Now any cannot / refuses / blocked / no access to a person is held once, with the grants."""
    room, home = _room(tmp_path, [_letter(HIS, WORDS)])
    assert _grant(monkeypatch, room, "--re", "2610", "--quote", "merge green ones yourself",
                  "--hand", "gh pr merge", "merge green PRs on brnrd") == 0
    ident = _standing(home)[0].data["grant"]
    send = "brnrd runtime send --to channel:cloud/telegram:1 'GitHub refuses me the merge of #12, it is green.'"
    execute("start", room, "{}")
    first = _pre(room, send)
    assert first["permissionDecision"] == "deny" and "held once" in first["permissionDecisionReason"]
    assert f"grant:{ident} · gh pr merge · merge green PRs on brnrd (2610)" in first["permissionDecisionReason"]
    # Never a block: the same message goes through the second time.
    assert "held once" not in execute("pre", room, _call("Bash", command=send))
    # A send to a thread is the body talking to itself: never held.
    execute("start", room, "{}")
    assert "held once" not in execute("pre", room, _call("Bash", command=send.replace(
        "channel:cloud/telegram:1", "thread:inbox")))


def test_with_no_grant_the_hold_says_so(tmp_path, monkeypatch):
    room, home = _room(tmp_path, [_letter(HIS, WORDS)])
    execute("start", room, "{}")
    said = _pre(room, "brnrd runtime send --to channel:cloud/telegram:1 'I have no access to the Reddit inbox.'")
    assert said["permissionDecision"] == "deny"
    assert "No standing grant" in said["permissionDecisionReason"]

@pytest.mark.parametrize(("hand", "command", "diagnostic"), [
    ("gh", "gh pr checks 3404", "GraphQL: Resource not accessible by integration (repository)"),
    ("curl", "curl https://example.com", "curl: (22) The requested URL returned error: 403"),
    ("git", "git ls-remote https://example.com/example/repo", "remote: Permission to example/repo.git denied to bot."),
    ("gh", "gh pr checks 3404", "gh: Bad credentials"),
])
def test_marked_access_denials_report_the_site(tmp_path, hand, command, diagnostic):
    room, _ = _room(tmp_path)
    payload = {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
               "tool_input": {"command": 'BRNRD_SAY="look" ' + command},
               "error": "Exit code 1",
               "tool_response": {"stdout": "", "stderr": diagnostic}}
    assert f"refused: {hand} by site" in execute("post", room, json.dumps(payload))
