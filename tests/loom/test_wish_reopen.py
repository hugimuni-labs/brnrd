"""A wish placed on a settled thread opens it again, and the next wake says so."""
import subprocess

import pytest

from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, inject_letter, read_facts
from brr.loom.runtime.selfrepo import init_self, room
from brr.loom.runtime.wishes import wake_wishes, wishes
from _step import home_with_install
from test_wake import cli, commit, write_thread


def settle(root, thread="work"):
    readme = root / f"self/threads/{thread}/README.md"
    readme.write_text(readme.read_text().replace("status: open", "status: settled"))
    commit(root / "self", f"settle {thread}: the switch shipped")


@pytest.fixture
def inbox(tmp_path):
    root = tmp_path / "home"
    init_self(root, person="test")
    write_thread(root / "self", "work", "Work")
    commit(root / "self", "threads")
    settle(root)
    clone = room(root, "s-aaaa-test")
    home = home_with_install(root, "aaaa")
    append(home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "inbox", "strand": "s-aaaa-test", "gen": 1,
        "install": "aaaa", "router_gen": 1, "shell": "fake", "core": "fake", "repos": [],
    }))
    return home, clone.parent


def run(*args):
    result = cli(list(args))
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def state(home, thread):
    """The thread's state as the threads verb reads it, and its status line on main."""
    table = run("threads", "--home", str(home.root)).splitlines()
    head = table[0].split(" · ")
    row = next(dict(zip(head, line.split(" · "))) for line in table[1:] if line.startswith(thread + " · "))
    main = subprocess.run(["git", "show", f"main:threads/{thread}/README.md"], cwd=home.root / "self",
                          capture_output=True, text=True, check=True).stdout
    status = next(line.partition(": ")[2] for line in main.splitlines() if line.startswith("status:"))
    return row["now"], status


def test_a_forward_with_a_new_wish_reopens_a_settled_thread(inbox):
    home, seat = inbox
    assert state(home, "work")[0].startswith("settled")
    letter = inject_letter(home.root, to="thread:inbox", body="The switch flickers, fix it")
    run("send", "--room", str(seat), "--re", letter, "--to", "thread:work",
        "--wish", "new:The switch stops flickering", "Yours")
    now, status = state(home, "work")
    assert status == "open" and not now.startswith("settled"), now
    facts = read_facts(home)
    [wish] = [w for w in wishes(facts).values() if w.line == "The switch stops flickering"]
    assert wish.thread == "work"
    [reopened] = [f for f in facts if f.kind == "thread.reopened"]
    assert reopened.data["thread"] == "work" and reopened.data["wish"] == wish.id
    assert reopened.data["was"] == "settled" and reopened.data["why"] == "the switch shipped"
    wake = wake_wishes(facts, "work")
    assert f"reopened {reopened.at[5:16].replace('T', ' ')}: {wish.id} placed by s-aaaa-test" in wake
    assert "the switch shipped" in wake


def test_a_steer_on_a_settled_threads_wish_reopens_it(inbox):
    home, seat = inbox
    first = inject_letter(home.root, to="thread:inbox", body="Build the switch")
    ident = run("wish", "new", "--room", str(seat), "--line", "Build the switch", "--say", first,
                "--thread", "work")
    run("wish", ident, "--room", str(seat), "--accept", "word")
    settle(home.root)
    assert state(home, "work")[1] == "settled"
    steer = inject_letter(home.root, to="thread:inbox", body="Make it dimmable too")
    run("wish", ident, "--room", str(seat), "--say", steer, "--no-need")
    assert state(home, "work")[1] == "open"
    assert wishes(read_facts(home))[ident].open
    assert [f.data["wish"] for f in read_facts(home) if f.kind == "thread.reopened"] == [ident, ident]


def test_an_open_thread_takes_a_wish_without_a_reopen(inbox):
    home, seat = inbox
    first = inject_letter(home.root, to="thread:inbox", body="One")
    run("send", "--room", str(seat), "--re", first, "--to", "thread:work", "--wish", "new:One", "Yours")
    second = inject_letter(home.root, to="thread:inbox", body="Two")
    run("send", "--room", str(seat), "--re", second, "--to", "thread:work", "--wish", "new:Two", "Yours")
    assert len([f for f in read_facts(home) if f.kind == "thread.reopened"]) == 1


def test_a_wish_placed_from_no_room_on_a_settled_thread_is_refused(inbox):
    home, _ = inbox
    letter = inject_letter(home.root, to="thread:inbox", body="Build the switch")
    result = cli(["wish", "new", "--home", str(home.root), "--line", "Build it", "--say", letter,
                  "--thread", "work"])
    assert result.returncode == 1 and "reopens it" in result.stderr
    assert state(home, "work")[1] == "settled"
    assert not [w for w in wishes(read_facts(home)).values() if w.thread == "work"]


def test_an_ask_from_a_body_whose_thread_settled_reopens_it(inbox):
    home, seat = inbox
    letter = inject_letter(home.root, to="thread:inbox", body="Build the switch")
    ident = run("wish", "new", "--room", str(seat), "--line", "Build the switch", "--say", letter)
    settle(home.root, "inbox")
    assert state(home, "inbox")[1] == "settled"
    ask = run("ask", "Which colour?", "--room", str(seat), "--for", ident).splitlines()[0]
    assert state(home, "inbox")[1] == "open"
    assert [f.data["wish"] for f in read_facts(home) if f.kind == "thread.reopened"] == [ask]


def test_a_cite_on_a_delivered_wish_leaves_its_thread_settled_and_says_so(inbox):
    """w-fu0i49mzlfa3: citing a letter on a delivered wish is no new work; nobody wakes."""
    home, seat = inbox
    first = inject_letter(home.root, to="thread:inbox", body="Build the switch")
    placed = cli(["wish", "new", "--room", str(seat), "--line", "Build the switch", "--say", first,
                  "--thread", "work"])
    assert placed.returncode == 0 and "reopened work (was settled)" in placed.stderr
    ident = placed.stdout.strip()
    run("wish", ident, "--room", str(seat), "--result", "url:https://example.com/1", "--line", "Done", "--deliver")
    settle(home.root)
    cite = inject_letter(home.root, to="thread:inbox", body="nice, as I said in the switch letter")
    said = cli(["wish", ident, "--room", str(seat), "--say", cite, "--no-need"])
    assert said.returncode == 0, said.stderr
    assert f"recorded on work (settled); nobody wakes: {ident} is not back in hand" in said.stderr
    assert state(home, "work")[1] == "settled"
    assert wishes(read_facts(home))[ident].state == "delivered"
    assert len([f for f in read_facts(home) if f.kind == "thread.reopened"]) == 1


@pytest.mark.parametrize("delivered", [False, True])
def test_board_reopen_wakes_the_wishs_settled_thread(inbox, delivered):
    from brr.loom.runtime.ask_actions import apply_ask_action

    home, seat = inbox
    letter = inject_letter(home.root, to="thread:inbox", body="Build the switch")
    ident = run("wish", "new", "--room", str(seat), "--line", "Build the switch", "--say", letter,
                "--thread", "work")
    if delivered:
        run("wish", ident, "--room", str(seat), "--result", "url:https://example.com/switch",
            "--line", "The switch is built", "--deliver")
    run("wish", ident, "--room", str(seat), "--accept", "implied", "--ref", "Checked the switch")
    close = wishes(read_facts(home))[ident].verdict["id"]
    settle(home.root)
    assert state(home, "work")[1] == "settled"

    apply_ask_action(home, ident, "reopen", request_id="first", close=close)
    assert state(home, "work")[1] == "open"
    facts = read_facts(home)
    assert wishes(facts)[ident].state == ("delivered" if delivered else "heard")
    [wake] = [f for f in facts if f.kind == "letter" and f.data.get("body", "").startswith("The person reopened")]
    assert wake.data["to"] == "thread:work"
