"""The board's parts (self threads/web-main design §D1, §D7): computed once in the loom, hashed per part,
served on loopback; one thread's move leaves the other parts alone, and a letter reaches the event stream fast."""

import gzip
import http.client
import json
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from brr.loom.runtime.board import Parts, Tools, conversation_parts, digest, serve, window
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.daemon2.facts import Fact
from brr.loom.runtime.ledger import append, inject_letter, read_facts

from _step import write_thread


def readme(name):
    return f"---\nid: {name}\nstatus: open\ntense: plan\nopened-by: thread:inbox\n---\n# The {name} thread\n"


@pytest.fixture
def parts(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "web", readme("web"), "answer-fast", wait="0")
    write_thread(root, "docs", readme("docs"), "answer-fast", wait="0")
    home = Home(root)
    board = Parts(home, lambda: load_config(root))
    yield board
    board.stop.set()


def test_conversation_pages_only_the_enrolled_person_and_their_direct_replies(parts):
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["chat=fake"]\n')
    for person, channel in [("ada", "42"), ("bob", "43")]:
        folder = root / "self/people" / person
        folder.mkdir(parents=True)
        (folder / "channels.toml").write_text(f'channels = ["chat:{channel}"]\n')

    def letter(i, sender, to="thread:docs", **fields):
        return {"id": f"letter-{i}", "at": f"{i:04}", "from": sender, "to": to, "body": "text", **fields}

    rows = [letter(i, "person:ada", person=True) for i in range(250)]
    rows.append(letter(250, "person:ada", person=True, body="", wish="w-testdecision", verdict="agree", delivery_id="delivery-test", from_draft="local-draft-id", blobs=[{"sha": "a" * 64, "mime": "image/png",
                                                                          "size": 9}]))
    rows += [
        letter(251, "s-test/x", "channel:chat/42"),
        letter(252, "s-test/x", "channel:chat/43"),
        letter(253, "s-test/x", "channel:chat/42", notice=True),
        letter(254, "s-test/x"),
        letter(255, "person:bob", person=True),
        letter(256, "loom", "channel:chat/42", notice=True, id="loom/auth-block-ada"),
        letter(257, "loom", "channel:chat/43", notice=True, id="loom/auth-block-bob"),
    ]
    pages = conversation_parts(parts.home, "ada", list(reversed(rows)))
    parts.parts = pages
    parts.hashes = {name: digest(page) for name, page in pages.items()}
    server = serve(parts, 0)
    try:
        port = server.server_address[1]
        # The newest page keeps the remainder: a reload opens on 52 letters, never on the 2 past a boundary
        # (2026-12-10 20:54Z: one letter under "Older messages" and the rest of the day gone).
        assert get(port, "/v1/loom/conversation/5")[0] == 404
        status, _, body = get(port, "/v1/loom/conversation/4")
        assert status == 200
        assert [row["id"] for row in json.loads(body)] == [f"letter-{i}" for i in range(200, 252)] + ["loom/auth-block-ada"]
        assert json.loads(body)[50]["from_draft"] == "local-draft-id"
        assert {k: json.loads(body)[50][k] for k in ("wish", "verdict", "delivery_id")} == {"wish": "w-testdecision", "verdict": "agree", "delivery_id": "delivery-test"}
        assert json.loads(body)[50]["blobs"] == [{"sha": "a" * 64, "mime": "image/png", "size": 9}]
        status, _, body = get(port, "/v1/loom/conversation/0")
        assert status == 200
        assert [row["id"] for row in json.loads(body)] == [f"letter-{i}" for i in range(50)]
    finally:
        server.shutdown()
        server.server_close()


def test_parts_are_hashed_stably_and_a_letter_moves_only_its_thread(parts):
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    inject_letter(root, to="thread:docs", body="other")
    assert parts.step()
    before = dict(parts.hashes)
    assert {"index", "beads", "thread/web", "thread/docs"} <= set(before)
    assert parts.parts["index"]["parts"] == {k: v for k, v in before.items() if k != "index"}
    assert all(digest(parts.parts[name]) == h for name, h in before.items())

    parts.revision = None  # the same ledger, recomputed: no part moves
    assert not parts.step()
    assert parts.hashes == before

    inject_letter(root, to="thread:web", body="second")
    assert parts.step()
    assert parts.hashes["thread/docs"] == before["thread/docs"]
    assert parts.hashes["thread/web"] != before["thread/web"]
    assert parts.hashes["index"] != before["index"]
    assert [r["body"] for r in parts.parts["thread/web"]["letters"]] == ["first", "second"]


def test_owed_loom_letters_alone_do_not_make_an_unseated_thread_working(parts):
    ident = "loom/test"
    append(parts.home, Fact(kind="letter", by="loom:test", id=ident, data={
        "id": ident, "from": "loom", "to": "thread:web", "body": "An old loom notice",
    }))

    assert parts.step()
    web = parts.parts["thread/web"]
    assert web["turn"] == "mine"
    assert web["owed"] == 1
    assert not web.get("strands")
    assert web["board"]["state"] == "quiet"


def test_an_owed_letter_from_a_person_seats_an_unseated_thread(parts):
    ident = "p-ada/test"
    append(parts.home, Fact(kind="letter", by="person:ada", id=ident, data={
        "id": ident, "from": "p-ada", "to": "thread:web", "body": "A person wrote",
    }))

    assert parts.step()
    web = parts.parts["thread/web"]
    assert web["turn"] == "mine"
    assert web["owed"] == 1
    assert not web.get("strands")
    assert web["board"]["state"] == "seated"
    assert web["board"]["strand"] == "starting"


def test_the_looms_own_heartbeat_recomputes_nothing(parts, monkeypatch):
    from brr.loom.runtime import board
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    computed = []
    real = board.compute
    monkeypatch.setattr(board, "compute", lambda *a: computed.append(1) or real(*a))
    append(parts.home, Fact(kind="router.renewed", by="loom", id="router.renewed:test:1:1",
                            data={"install": "test", "gen": 1, "until": time.time() + 60}))
    assert not parts.step()
    assert computed == []
    inject_letter(root, to="thread:web", body="second")
    assert parts.step()
    assert computed == [1]


def test_a_tape_move_recuts_only_its_thread_paced_and_never_recomputes(parts, monkeypatch):
    """busy-cpu: a body's tool calls move its tape several times a second; each re-cuts its thread's tapes over the
    last compute at most once per TAPE s, and the result is the part a whole compute would give."""
    from brr.loom.runtime import board, tooltrace
    root = parts.home.root
    append(parts.home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(parts.home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": "web", "strand": "s-aaaa-webbod", "gen": 1, "install": "aaaa", "router_gen": 1,
        "shell": "fake", "core": "fake", "repos": []}))
    inject_letter(root, to="thread:docs", body="other")
    assert parts.step()
    before = dict(parts.hashes)
    computed = []
    real = board.compute
    monkeypatch.setattr(board, "compute", lambda *a: computed.append(1) or real(*a))
    clock = [time.monotonic()]
    monkeypatch.setattr(board.time, "monotonic", lambda: clock[0])

    (parts.home.room("s-aaaa-webbod") / "port").mkdir(parents=True)

    def call(n):
        tooltrace.note(parts.home.room("s-aaaa-webbod"), json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": f"echo {n}"}, "tool_use_id": f"t{n}"}), "pre")
    call(1)
    parts.tape.listed = None  # the room is listed at the next read, as within Tools.EVERY
    assert not parts.step()  # within TAPE of the compute: held, not lost
    call(2)
    clock[0] += board.TAPE
    assert parts.step()
    assert computed == []
    assert [c["cmd"] for c in parts.parts["thread/web"]["tools"]["s-aaaa-webbod"]] == ["echo 1", "echo 2"]
    assert parts.hashes["thread/docs"] == before["thread/docs"] and parts.hashes["beads"] == before["beads"]
    assert parts.hashes["thread/web"] != before["thread/web"]
    assert parts.parts["index"]["parts"] == {k: v for k, v in parts.hashes.items() if k != "index"}
    assert not parts.step()  # nothing moved since
    recut = dict(parts.hashes)
    parts.revision = None  # a whole compute over the same ledger and tapes gives the same parts
    assert not parts.step()
    assert parts.hashes == recut and computed == [1]


def test_a_wish_ships_in_its_thread_part_and_the_index_keeps_counts(parts):
    root = parts.home.root
    letter = inject_letter(root, to="thread:web", body="make it fast")
    inject_letter(root, to="thread:docs", body="other")
    assert parts.step()
    before = dict(parts.hashes)
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-fast", data={
        "wish": "w-fast", "says": [[letter, 0, None]], "from": "person", "line": "make it fast", "thread": "web"}))
    assert parts.step()
    index = parts.parts["index"]
    assert parts.hashes["thread/docs"] == before["thread/docs"]
    assert [w["wish"] for w in parts.parts["thread/web"]["wishes"]] == ["w-fast"]
    assert sum(index["wishes"]["web"].values()) == 1 and "docs" not in index["wishes"]
    # the index carries no wish rows, only the overview's id and mark (beads_delta may name the id as a bead patch)
    rest = {k: v for k, v in index.items() if k not in {"beads_delta", "beads_deltas", "threads"}}
    assert "w-fast" not in json.dumps(rest)
    web = next(t for t in index["threads"] if t["id"] == "web")
    assert web["row"] == [["w-fast", "open"]] and "w-fast" not in json.dumps({k: v for k, v in web.items() if k != "row"})
    assert index["faces"]["idle"] == ["b-_-d"]
    assert index["faces"]["running"][0] == "b°O°d"
    assert len(index["faces"]["running"]) > 1


def test_index_uses_the_inbox_bodys_decided_face(parts):
    inbox = parts.home.main_thread()
    strand = "s-aaaa-inbox"
    append(parts.home, Fact(kind="router", by="loom:aaaa", data={"gen": 1}))
    append(parts.home, Fact(kind="lease", by="loom:aaaa", data={
        "thread": inbox, "strand": strand, "gen": 1, "install": "aaaa", "router_gen": 1,
        "shell": "fake", "core": "fake", "repos": []}))
    append(parts.home, Fact(kind="face", by=f"strand:{strand}", data={
        "strand": strand, "gen": 1, "face": "b°O°d"}))
    assert parts.step()
    assert parts.parts["index"]["faces"]["running"][0] == "b°O°d"
    append(parts.home, Fact(kind="face", by=f"strand:{strand}", data={
        "strand": strand, "gen": 1, "face": "b^‿^d"}))
    assert parts.step()
    assert parts.parts["index"]["faces"]["running"][0] == "b^‿^d"


def test_letter_has_one_annotation_per_wish_with_multiple_says(parts):
    root = parts.home.root
    letter = inject_letter(root, to="thread:web", body="make it fast and clear")
    other = inject_letter(root, to="thread:web", body="fast too")
    for ident, says in (
        ("w-fast", [[letter, 0, 12], [letter, 17, 5], [other, 0, 4]]),
        ("w-clear", [[letter, 17, 5]]),
    ):
        append(parts.home, Fact(kind="wish", by="person:ada", id=ident, data={
            "wish": ident, "says": says, "from": "person", "line": ident, "thread": "web"}))
    assert parts.step()
    part = parts.parts["thread/web"]
    letters = {row["id"]: row for row in part["letters"]}
    assert [w["wish"] for w in letters[letter]["wishes"]] == ["w-fast", "w-clear"]
    assert [w["wish"] for w in letters[other]["wishes"]] == ["w-fast"]
    fast = next(w for w in part["wishes"] if w["wish"] == "w-fast")
    assert [(s["id"], s["quote"]) for s in fast["says"]] == [
        (letter, "make it fast"), (letter, "clear"), (other, "fast")]


def test_a_wish_row_names_its_goal_parent_and_whether_a_person_asked(parts):
    root = parts.home.root
    asked = inject_letter(root, to="thread:web", body="make it fast")
    append(parts.home, Fact(kind="letter", by="strand:s-test-web001", id="s-test-web001/brief", data={
        "id": "s-test-web001/brief", "to": "thread:web", "re": asked, "body": "a brief on it",
        "from": "s-test-web001"}))
    append(parts.home, Fact(kind="letter", by="strand:s-test-web001", id="s-test-web001/own", data={
        "id": "s-test-web001/own", "to": "thread:web", "body": "a move of mine", "from": "s-test-web001"}))
    for ident, letter, sender in (("w-yours", "s-test-web001/brief", "person"),
                                  ("w-mine", "s-test-web001/own", "person")):
        append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id=ident, data={
            "wish": ident, "says": [[letter, 0, None]], "from": sender, "line": ident, "thread": "web"}))
    append(parts.home, Fact(kind="wish.goal", by="strand:s-test-web001", data={"wish": "w-mine", "goal": "growth"}))
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-ask", data={
        "wish": "w-ask", "says": [], "from": "resident", "line": "may I?", "thread": "web", "parent": "w-mine"}))
    assert parts.step()
    rows = {w["wish"]: w for w in parts.parts["thread/web"]["wishes"]}
    assert rows["w-yours"].get("yours") is True and "goal" not in rows["w-yours"]
    assert rows["w-mine"]["goal"] == "growth" and "yours" not in rows["w-mine"]
    assert rows["w-ask"]["parent"] == "w-mine"


def test_an_open_ask_ships_its_parent_source_outside_the_history_window(parts):
    from brr.loom.runtime.board import ship_part

    root = parts.home.root
    source = inject_letter(root, to="thread:docs", body="summarize the documentation")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-summary", data={
        "wish": "w-summary", "says": [[source, 0, None]], "from": "person",
        "line": "summarize the documentation", "thread": "docs"}))
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-ask", data={
        "wish": "w-ask", "says": [], "from": "resident", "line": "which format?",
        "thread": "web", "parent": "w-summary"}))
    assert parts.step()
    published = window(ship_part("thread/web", parts.parts["thread/web"]))
    assert [call["wish"] for call in published["board"]["calls"]] == ["w-ask"]
    assert source not in {letter["id"] for letter in published["letters"]}
    assert [letter["id"] for letter in published["ask_sources"]] == [source]


def test_an_index_row_marks_its_newest_wishes_by_what_waits_on_the_person(parts):
    from brr.loom.runtime.board import ROW
    root = parts.home.root
    letter = inject_letter(root, to="thread:web", body="make it fast")
    def wish(ident, **extra):
        append(parts.home, Fact(kind="wish", by="person:ada", id=ident, data={
            "wish": ident, "says": [[letter, 0, None]], "from": "person", "line": ident, "thread": "web", **extra}))
    for n in range(ROW + 2):
        wish(f"w-{n:02}")
    # w-00 and w-01 fall off the row; w-02 is asked, w-03 waits on a verdict, w-04 agreed, w-05 dropped
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-ask", data={
        "wish": "w-ask", "says": [], "from": "resident", "line": "may I?", "thread": "web", "parent": "w-02"}))
    for ident in ("w-03", "w-04"):
        append(parts.home, Fact(kind="wish.result", by="strand:s-test-web001", data={
            "wish": ident, "kind": "pr", "ref": "https://x/pull/1", "line": "the PR", "delivered": True}))
    append(parts.home, Fact(kind="wish.verdict", by="person:ada", data={"wish": "w-04", "as": "accepted", "evidence": "he said so", "ref": "x"}))
    append(parts.home, Fact(kind="wish.verdict", by="person:ada", data={"wish": "w-05", "as": "dropped", "evidence": "gone", "ref": "x"}))
    append(parts.home, Fact(kind="pr.merged", by="strand:s-test-web001", data={
        "thread": "web", "repo": "brnrd", "number": 7, "head": "a" * 40, "merge_commit": "b" * 40}))
    assert parts.step()
    index = parts.parts["index"]
    web = next(t for t in index["threads"] if t["id"] == "web")
    marks = dict(web["row"])
    assert len(web["row"]) <= ROW and "w-00" not in marks and "w-ask" not in marks
    assert (marks["w-02"], marks["w-03"], marks["w-04"]) == ("asked", "due", "agreed")
    assert "w-05" not in marks and marks["w-11"] == "open"
    kinds = [(e["kind"], e.get("wish")) for e in index["activity"]]
    assert ("merged", None) in kinds and ("ask", "w-ask") in kinds and ("delivered", "w-03") in kinds
    assert [e["at"] for e in index["activity"]] == sorted((e["at"] for e in index["activity"]), reverse=True)



def test_internal_assignment_ships_as_work_without_a_person_call(parts):
    root = parts.home.root
    write_thread(
        root, "docs",
        readme("docs").replace("thread:inbox", "thread:web\nopened-for: [w-internal]"),
        "answer-fast", wait="0",
    )
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-internal", data={
        "wish": "w-internal", "says": [], "from": "resident", "line": "Check the docs",
        "thread": "docs", "parent": "w-parent",
    }))
    assert parts.step()
    docs = parts.parts["thread/docs"]
    assignment = next(w for w in docs["wishes"] if w["wish"] == "w-internal")
    assert assignment["internal_assignment"] is True
    assert all(call["wish"] != "w-internal" for call in docs["board"].get("calls", []))
    assert not any(event.get("wish") == "w-internal" for event in parts.parts["index"]["activity"])


def test_a_letter_row_carries_its_triage(parts):
    root = parts.home.root
    joke = inject_letter(root, to="thread:web", body="ha")
    plain = inject_letter(root, to="thread:web", body="hello")
    append(parts.home, Fact(kind="note", by="strand:s-test-web001", id="s-test-web001/n1", data={
        "id": "s-test-web001/n1", "re": joke, "triage": "silent joke", "body": "a joke"}))
    assert parts.step()
    letters = {row["id"]: row for row in parts.parts["thread/web"]["letters"]}
    assert letters[joke]["triage"] == "silent joke"
    assert "triage" not in letters[plain]


def test_window_cuts_to_the_newest_and_reaches_back_to_a_target():
    part = {"id": "t", "letters": [{"id": f"l{i}"} for i in range(10)]}
    cut = window(part, most=3)
    assert [r["id"] for r in cut["letters"]] == ["l7", "l8", "l9"] and cut["more"]
    assert [r["id"] for r in window(part, before="l7", most=3)["letters"]] == ["l4", "l5", "l6"]
    assert [r["id"] for r in window(part, until="l2", most=3)["letters"]][0] == "l2"
    assert not window(part, most=20)["more"]


def get(port, path, **headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **headers})
    resp = conn.getresponse()
    body = resp.read()
    if resp.getheader("Content-Encoding") == "gzip":
        body = gzip.decompress(body)
    conn.close()
    return resp.status, resp.getheader("ETag"), body


@pytest.mark.timing
def test_loopback_serves_parts_and_streams_a_letter_within_budget(parts):
    """The §D7 budget on a fixture home: first column ≤ 500 ms, a fact visible as an event ≤ 1 s."""
    import threading
    root = parts.home.root
    inject_letter(root, to="thread:web", body="hello")
    parts.step()
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        started = time.monotonic()
        status, etag, body = get(port, "/v1/loom/index", **{"Accept-Encoding": "gzip"})
        status_t, _, thread = get(port, "/v1/loom/thread/web")
        first_column = time.monotonic() - started
        assert status == status_t == 200
        assert json.loads(body)["parts"]["thread/web"] == parts.hashes["thread/web"]
        assert [r["body"] for r in json.loads(thread)["letters"]] == ["hello"]
        assert first_column <= 0.5, first_column
        assert get(port, "/v1/loom/index", **{"If-None-Match": etag})[0] == 304
        assert get(port, "/v1/loom/thread/nope")[0] == 404
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)  # DNS rebinding: a foreign Host
        conn.request("GET", "/v1/loom/index", headers={"Host": "evil.test"})
        assert conn.getresponse().status == 403

        runner = threading.Thread(target=parts.run, daemon=True)
        runner.start()
        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        stream.request("GET", "/v1/loom/events", headers={"Host": f"127.0.0.1:{port}"})
        events = stream.getresponse()
        seen = parts.hashes["index"]
        assert events.fp.readline().startswith(b":")  # the padding past a proxy's buffer
        events.fp.readline()
        assert events.fp.readline().decode().strip() == "event: index"
        assert events.fp.readline().decode().strip() == f"data: {seen}"
        events.fp.readline()
        # then the badges (server-ui design §4), the same numbers brnrd.dev sends
        assert events.fp.readline().decode().strip() == "event: counts"
        assert json.loads(events.fp.readline().decode().strip().removeprefix("data: ")) == parts.counts()
        events.fp.readline()
        sent = time.monotonic()
        inject_letter(root, to="thread:web", body="again")
        assert events.fp.readline().decode().strip() == "event: index"
        moved = events.fp.readline().decode().strip().removeprefix("data: ")
        visible = time.monotonic() - sent
        assert moved != seen and visible <= 1.0, visible
        stream.close()
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def post(port, payload, host=None, *, route="letters", **headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("POST", f"/v1/loom/{route}", body=json.dumps(payload).encode(),
                 headers={"Host": host or f"127.0.0.1:{port}", "Content-Type": "application/json", **headers})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, body


def page(port, host=None):
    """The headers the served page's own fetch carries: Origin and Sec-Fetch-Site, which a browser attaches."""
    host = host or f"127.0.0.1:{port}"
    return {"Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"}


def test_a_board_letter_lands_as_the_persons_own_and_foreign_pages_cannot_send(parts):
    """POST /v1/loom/letters drops where the channel's letters land; the intake reads it as the person's."""
    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.ledger import read_facts
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts.step()
    # The header's "as ada via channel:mine/42": who a letter typed here goes out as.
    assert (parts.parts["index"]["person"], parts.parts["index"]["via"]) == ("ada", "channel:mine/42")
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        assert post(port, {"body": "x"}, Origin="https://evil.test")[0] == 403
        assert post(port, {"body": "x"}, host="evil.test")[0] == 403
        own = page(port)
        status, _, owner_body = get(port, "/v1/loom/send-owner")
        assert status == 200 and json.loads(owner_body)["owner"].startswith("loopback:")
        assert post(port, {"body": "wrong account"}, **{**own, "X-Outbox-Account": "other"})[0] == 409
        assert post(port, {"body": "x"}, **{"Content-Type": "text/plain", **own})[0] == 415
        assert post(port, {"body": "  "}, **own)[0] == 400
        assert post(port, {"body": "x", "wish": "nope"}, **own)[0] == 400
        assert post(port, {"body": "x", "thread": "missing"}, **own)[0] == 400
        assert not list(root.glob("loom/connectors/mine/state/in/*"))

        status, body = post(port, {"body": "from the board", "typed_by": "s-ae66-abcdef", "thread": "docs", "pressed_at": "2026-12-13T20:00:00.000Z"}, **own)
        assert status == 200, body
        sent = json.loads(body)
        assert sent["thread"] == "docs"
        drop = root / "loom/connectors/mine/state/in"
        drain(parts.home, "mine", drop, {})
        letter = next(f for f in read_facts(parts.home) if f.id == sent["id"])
        assert letter.data["body"] == "from the board" and letter.data["from"] == "person:ada"
        assert letter.data["to"] == "thread:docs"

        followup = {"body": "following up", "thread": "docs", "wish": "w-abc123"}
        for invalid in ({"wish": None, "verdict": "agree"}, {"delivery_id": "wish.result:one"},
                        {"aside": True}):
            assert post(port, {**followup, **invalid}, **own)[0] == 400
        status, body = post(port, followup, **own)
        assert status == 200, body
        drain(parts.home, "mine", drop, {})
        reply = next(f for f in read_facts(parts.home) if f.id == json.loads(body)["id"])
        assert reply.data["wish"] == "w-abc123"
        assert "verdict" not in reply.data
        assert letter.data["pressed_at"] == "2026-12-13T20:00:00.000Z"
        assert parts.step()
        typed = [r for p, part in parts.parts.items() if p.startswith("thread/") for r in part["letters"]
                 if r["id"] == sent["id"]]
        assert [r["typed_by"] for r in typed] == ["s-ae66-abcdef"]
        assert [r["pressed_at"] for r in typed] == ["2026-12-13T20:00:00.000Z"]
        assert all(r["at"] != r["pressed_at"] for r in typed)
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_a_board_post_needs_the_pages_origin_and_records_what_it_saw(parts):
    """No Origin, a wrong Origin, and a cross-site fetch are refused. The page's own POST is accepted,
    and the fact is origin, route, wish and verdict: never the body."""
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts.step()
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        assert post(port, {"body": "no origin"})[0] == 403
        assert post(port, {"body": "evil", "wish": "w-abcdef"},
                    Origin="https://evil.test", **{"Sec-Fetch-Site": "same-origin"})[0] == 403
        assert post(port, {"body": "cross"}, Origin=f"http://127.0.0.1:{port}",
                    **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert post(port, {"body": "none"}, **page(port) | {"Sec-Fetch-Site": "none"})[0] == 403
        assert not list(root.glob("loom/connectors/mine/state/in/*"))
        assert [f for f in read_facts(parts.home) if f.kind == "board.post"] == []

        status, body = post(port, {"body": "from the page", "wish": "w-abcdef12", "verdict": "agree"},
                            **page(port))
        assert status == 200, body
        sent = json.loads(body)
        wrote = [f for f in read_facts(parts.home) if f.kind == "board.post"]
        assert len(wrote) == 1
        assert wrote[0].data == {"origin": f"http://127.0.0.1:{port}", "route": "/v1/loom/letters",
                                 "letter": sent["id"], "wish": "w-abcdef12", "verdict": "agree"}
        assert wrote[0].by.startswith("loom:")
        assert "from the page" not in json.dumps(wrote[0].data)

        status, body = post(port, {"body": "on localhost"}, host=f"localhost:{port}", **page(port, f"localhost:{port}"))
        assert status == 200, body
        plain = [f for f in read_facts(parts.home) if f.kind == "board.post" and "wish" not in f.data]
        assert [f.data["origin"] for f in plain] == [f"http://localhost:{port}"]
        assert "verdict" not in plain[0].data and plain[0].data["route"] == "/v1/loom/letters"
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_a_landed_letter_answers_200_when_the_post_record_fails(parts, monkeypatch):
    """The letter is already in the drop. A raised board.post record must not turn that into an error."""
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts.step()

    def fail(*_args, **_kwargs):
        raise OSError("ledger lock")

    monkeypatch.setattr(parts, "note_post", fail)
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        status, body = post(port, {"body": "landed anyway"}, **page(port))
        assert status == 200, body
        sent = json.loads(body)
        assert sent["id"].startswith("letter:mine:")
        letter = root / "loom/connectors/mine/state/in" / f"{sent['id'].removeprefix('letter:mine:')}.md"
        assert letter.is_file()
        assert "landed anyway" in letter.read_text()
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_loopback_serves_the_spa_build_beside_the_parts(parts, tmp_path):
    """The loom serves the SvelteKit build itself: ``/`` is the prerendered page whose probe finds the board, a client
    route gets the 200.html shell, a hashed chunk is immutable, a missing chunk 404s, nothing leaves the build."""
    build = tmp_path / "build"
    (build / "_app" / "immutable").mkdir(parents=True)
    (build / "index.html").write_text("<p>root</p>")
    (build / "200.html").write_text("<p>shell</p>")
    (build / "pricing.html").write_text("<p>pricing</p>")
    (build / "_app" / "version.json").write_text('{"version":"1"}')
    (build / "_app" / "immutable" / "a.js").write_text("export const a = 1;" * 400)
    (tmp_path / "secret").write_text("no")
    parts.step()
    server = serve(parts, 0, lambda: build)
    port = server.server_address[1]

    def fetch(path, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **headers})
        resp = conn.getresponse()
        body = resp.read()
        if resp.getheader("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        conn.close()
        return resp.status, resp.getheader("Content-Type") or "", resp.getheader("Cache-Control") or "", body

    try:
        assert fetch("/") == (200, "text/html; charset=utf-8", "no-cache", b"<p>root</p>")
        assert fetch("/dashboard/runs?x=1")[3] == b"<p>shell</p>"  # a client route: the router owns it
        assert fetch("/pricing")[3] == b"<p>pricing</p>"
        status, kind, cache, body = fetch("/_app/immutable/a.js", **{"Accept-Encoding": "gzip"})
        assert (status, kind, cache) == (200, "text/javascript; charset=utf-8", "public, max-age=31536000, immutable")
        assert body.startswith(b"export const a")
        assert fetch("/_app/version.json")[:3] == (200, "application/json", "no-cache")
        assert fetch("/_app/immutable/gone.js")[0] == 404  # never the shell: SvelteKit's stale-build recovery
        assert fetch("/../secret")[3] != b"no" and fetch("/%2e%2e/secret")[3] != b"no"
        assert fetch("/v1/nope")[0] == 404  # an API path is never the shell
        assert json.loads(fetch("/v1/loom/index")[3])["parts"]  # the parts still answer beside it
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()

    nothing = serve(parts, 0, lambda: None)  # no `npm run build` yet: a plain 404, the parts unaffected
    try:
        conn = http.client.HTTPConnection("127.0.0.1", nothing.server_address[1], timeout=30)
        conn.request("GET", "/", headers={"Host": f"127.0.0.1:{nothing.server_address[1]}"})
        assert conn.getresponse().status == 404
    finally:
        nothing.shutdown()
        nothing.server_close()


def test_a_quiet_room_is_stat_ed_at_each_listing_and_a_moving_one_at_every_read(tmp_path):
    """Hundreds of dead rooms cost the board's 0.25 s read nothing between listings."""
    def tape(strand, text=""):
        port = tmp_path / "rooms" / strand / "port"
        port.mkdir(parents=True, exist_ok=True)
        with open(port / "tools.jsonl", "a") as out:
            out.write(text)
    tape("s-aa-moving")
    tools = Tools(Home(tmp_path), every=60)
    assert tools.read() and set(tools.tools) == {"s-aa-moving"}
    tape("s-aa-woken")
    assert not tools.read()  # not listed yet
    tape("s-aa-moving", "\n")
    assert tools.read()  # moved since the listing: still read at every tick
    tools.listed -= 61
    assert tools.read() and set(tools.tools) == {"s-aa-moving", "s-aa-woken"}


def test_two_rooms_moving_in_one_read_survive_the_next_listing(tmp_path):
    """Each moving room's hot mark is the read's clock, so the next listing can age it (#2569 stored a live dict)."""
    for strand in ("s-aa-one", "s-aa-two"):
        port = tmp_path / "rooms" / strand / "port"
        port.mkdir(parents=True)
        (port / "tools.jsonl").write_text("")
    tools = Tools(Home(tmp_path), every=60)
    assert tools.read() and set(tools.tools) == {"s-aa-one", "s-aa-two"}
    assert all(isinstance(at, float) for at in tools.hot.values())
    tools.listed -= 61
    tools.read()
    assert set(tools.tools) == {"s-aa-one", "s-aa-two"}


def test_a_repeat_verdict_on_the_same_wish_is_the_same_letter(parts):
    """10099: a slow agree pressed three times landed three verdict letters; a repeat answers the first one's id."""
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    first = parts.send("agree &w-abc123", wish="w-abc123", verdict="agree")
    assert [parts.send("agree &w-abc123", wish="w-abc123", verdict="agree") for _ in range(2)] == [first] * 2
    assert len(list(root.glob("loom/connectors/mine/state/in/*"))) == 1
    # another verdict, or another wish, is a letter of its own
    assert parts.send("Not quite on &w-abc123", wish="w-abc123", verdict="correct") != first
    assert parts.send("agree &w-def456", wish="w-def456", verdict="agree") != first
    assert len(list(root.glob("loom/connectors/mine/state/in/*"))) == 3


def test_a_thread_part_ships_the_wish_chain_and_its_person_letter(parts):
    """Each thread part carries the ancestors of its wishes (and of its letters) up to the person root."""
    root = parts.home.root
    write_thread(root, "inbox", readme("inbox"), "answer-fast", wait="0")
    ask = inject_letter(root, to="thread:inbox", body="please make web fast")
    elsewhere = inject_letter(root, to="thread:docs", body="from docs, also about web")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-fast", data={
        "wish": "w-fast", "says": [[ask, 0, None]], "from": "person", "line": "make web fast",
        "thread": "web"}))
    inject_letter(root, to="thread:web", body="on it", re=elsewhere)
    assert parts.step()
    chain = parts.parts["thread/web"]["chain"]
    assert ask in chain and chain[ask][1] == "person"
    assert chain[ask][4].startswith("please make web fast")
    assert "w-fast" in chain and chain["w-fast"][0] == ask
    assert elsewhere in chain and chain[elsewhere][1] == "person"
    assert len(json.dumps(chain)) < 8_000  # a few KB, not the whole beads part
    assert ask not in {r["id"] for r in parts.parts["thread/web"]["letters"]}
    assert "chain" not in parts.parts["thread/inbox"]


def test_beads_since_returns_a_delta_and_a_new_letter_does_not_resend_the_part(parts):
    """A letter moves beads; GET ?since=<old hash> is the patch, not the 1 MB part."""
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    before = parts.hashes["beads"]
    n = len(parts.parts["beads"])
    inject_letter(root, to="thread:web", body="second")
    assert parts.step()
    delta = parts.bead_deltas[before]
    assert delta["since"] == before and delta["hash"] == parts.hashes["beads"]
    assert delta["drop"] == []
    assert 1 <= len(delta["set"]) < n
    assert parts.parts["index"]["beads_delta"]["since"] == before
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        status, _, body = get(port, f"/v1/loom/beads?since={before}")
        got = json.loads(body)
        assert status == 200 and got["set"] == delta["set"] and got["drop"] == []
        _, _, full = get(port, "/v1/loom/beads")
        assert len(body) < len(full)
        empty = json.loads(get(port, f"/v1/loom/beads?since={parts.hashes['beads']}")[2])
        assert empty == {"since": parts.hashes["beads"], "hash": parts.hashes["beads"], "set": {}, "drop": []}
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_inbox_has_no_chain_and_setup_flow_stays_small(parts):
    """The strip needs wish roots and crossing letters, not every letter of a 200-letter part; inbox has no strip."""
    root = parts.home.root
    write_thread(root, "inbox", readme("inbox"), "answer-fast", wait="0")
    write_thread(root, "setup-flow", readme("setup-flow"), "answer-fast", wait="0")
    ask = inject_letter(root, to="thread:inbox", body="please set it up")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-setup", data={
        "wish": "w-setup", "says": [[ask, 0, None]], "from": "person",
        "line": "set it up", "thread": "setup-flow"}))
    prev = ask
    for i in range(80):
        prev = inject_letter(root, to="thread:setup-flow", body=f"step {i} of the setup", re=prev)
    assert parts.step()
    assert "chain" not in parts.parts["thread/inbox"]
    chain = parts.parts["thread/setup-flow"]["chain"]
    assert ask in chain and "w-setup" in chain
    assert len(json.dumps(chain)) < 8_000


def test_beads_since_composes_two_letters_to_the_current_hash(parts):
    """Two letters between two steps: ?since=<first hash> returns both rows with hash=current."""
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    h1 = parts.hashes["beads"]
    second = inject_letter(root, to="thread:web", body="second")
    assert parts.step()
    third = inject_letter(root, to="thread:web", body="third")
    assert parts.step()
    current = parts.hashes["beads"]
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        status, _, body = get(port, f"/v1/loom/beads?since={h1}")
        got = json.loads(body)
        assert status == 200 and got["hash"] == current and got["since"] == h1
        assert second in got["set"] and third in got["set"]
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_topic_newest_matches_the_seed_wake():
    """board.topic_newest is a copy of the seed wake's; a drift in either fails."""
    import importlib.machinery
    import importlib.util
    from brr.loom.runtime.board import topic_newest as board_newest
    wake = Path(__file__).resolve().parents[2] / "src/brr/loom/runtime/seed/core/loom/wake"
    loader = importlib.machinery.SourceFileLoader("seed_wake", str(wake))
    spec = importlib.util.spec_from_loader("seed_wake", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    page = (
        "# Board: how wishes and threads are drawn\n\n"
        "### 2026-10-24 · Older entry · [x](y)\n\nbody\n\n"
        "### 2026-10-25 · A thread shows the face its strand chose · [faces](x)\n\n"
        "Chose four states.\n"
    )
    assert board_newest(page) == mod.topic_newest(page) == (
        "2026-10-25", "A thread shows the face its strand chose")
    assert board_newest("# no entries\n") == mod.topic_newest("# no entries\n") == ("", "")


def test_the_index_is_hashes_counts_and_short_rows(parts, monkeypatch):
    """Steps, strands and wish stamps stay off the index. Growing them grows the part, not the index."""
    from brr.loom.runtime import board
    root = parts.home.root
    fat = "step " * 20_000
    monkeypatch.setattr(board, "steps_of", lambda _root, _name: [{"text": fat, "wishes": [], "receipt": None}])
    body = "quote " * 20_000
    letter = inject_letter(root, to="thread:web", body=body)
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-web", data={
        "wish": "w-web", "says": [[letter, 0, None]], "from": "person", "line": "on the thread", "thread": "web"}))
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-loose", data={
        "wish": "w-loose", "says": [[letter, 0, None]], "from": "person", "line": "no thread", "thread": "nowhere"}))
    assert parts.step()
    index = parts.parts["index"]
    raw = json.dumps(index, separators=(",", ":")).encode()
    assert len(raw) < 30_000
    assert "unthreaded" not in index
    assert b"step step" not in raw and b"quote quote" not in raw
    # a wish rides the index only as its overview mark: an id and a word, never its line or stamps
    assert b"w-loose" not in raw and raw.count(b"w-web") == 1 and b"on the thread" not in raw
    for row in index["threads"]:
        assert set(row) <= {"id", "title", "status", "last_at", "opened_at", "letter_at", "board", "counts", "row"}
        assert set(row.get("board") or {}) <= {"state", "since", "stall"}
        # every key the column order sorts by rides on the row, so a cold load sorts as the whole board will
        part = parts.parts[f"thread/{row['id']}"]
        assert row.get("opened_at") == part.get("opened_at")
        assert row.get("board") == {k: v for k, v in (part.get("board") or {}).items()
                                    if k in ("state", "since", "stall") and v not in (None, "")}
    web = next(row for row in index["threads"] if row["id"] == "web")
    assert web["board"]["state"] and web["counts"]
    # the column's freshness rides on the row, so a cold load sorts before the thread part arrives
    assert web["letter_at"] == max(row["at"] for row in parts.parts["thread/web"]["letters"])
    assert parts.parts["thread/web"]["steps"][0]["text"] == fat
    assert [w["wish"] for w in parts.parts["thread/web"]["wishes"]] == ["w-web"]
    assert parts.parts["unthreaded"][0]["wish"] == "w-loose"
    assert parts.parts["unthreaded"][0]["says"][0]["quote"] == body
    held = parts.hashes["unthreaded"]
    inject_letter(root, to="thread:docs", body="unrelated")
    assert parts.step()
    assert parts.hashes["unthreaded"] == held

    monkeypatch.setattr(board, "steps_of", lambda _root, _name: [{"text": fat + fat, "wishes": [], "receipt": None}])
    before = len(raw)
    parts.revision = None
    assert parts.step()
    grown = json.dumps(parts.parts["index"], separators=(",", ":")).encode()
    assert len(grown) < 30_000 and abs(len(grown) - before) < 1000
    assert parts.parts["thread/web"]["steps"][0]["text"] == fat + fat
    assert b"step step" not in grown

    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        status, _, got = get(port, "/v1/loom/unthreaded")
        assert status == 200 and json.loads(got)[0]["wish"] == "w-loose"
        idx = json.loads(get(port, "/v1/loom/index")[2])
        assert "unthreaded" not in idx and idx["parts"]["unthreaded"] == parts.hashes["unthreaded"]
        # the view the cloud serves at the same path (routers/loom.py loom_view)
        status, _, got = get(port, "/v1/loom/view/yours")
        assert status == 200 and json.loads(got) == parts.parts["view/yours"]
        status, _, got = get(port, "/v1/loom/view/work")
        assert status == 200 and json.loads(got) == parts.parts["view/work"]
        status, _, got = get(port, "/v1/loom/view/made")
        assert status == 200 and json.loads(got) == parts.parts["view/made"]
        assert get(port, "/v1/loom/view/other")[0] == 404
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_topics_is_its_own_part_not_on_the_index(parts):
    root = parts.home.root
    page = root / "self/topics/board.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        "# Board: how wishes and threads are drawn\n\n"
        "### 2026-10-25 · A thread shows the face its strand chose · [faces](x)\n\n"
        "Chose four states, in order.\n"
    )
    cited = inject_letter(root, to="thread:web", body="see topics/board for the column order")
    assert parts.step()
    index = parts.parts["index"]
    assert "topics" in index["parts"]
    assert "topics" not in {k for k in index if k != "parts"}
    rows = parts.parts["topics"]
    assert rows[0]["id"] == "board"
    assert rows[0]["at"] == "2026-10-25"
    assert rows[0]["line"].startswith("A thread shows the face")
    assert cited in rows[0]["cites"]
    assert "Chose four states" in rows[0]["quote"]
    before = parts.hashes["topics"]
    inject_letter(root, to="thread:web", body="unrelated")
    assert parts.step()
    assert parts.hashes["topics"] == before
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        status, _, body = get(port, "/v1/loom/topics")
        assert status == 200 and json.loads(body)[0]["id"] == "board"
        idx = json.loads(get(port, "/v1/loom/index")[2])
        assert "topics" not in idx
        assert idx["parts"]["topics"] == parts.hashes["topics"]
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def _reading(directory: Path, shell: str, windows: list, error: str | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    body = {"at": time.time(), "windows": windows}
    if error:
        body["error"] = error
    (directory / f"{shell}.json").write_text(json.dumps(body))


def test_usage_moves_the_header_fuel_without_a_recompute(parts, monkeypatch):
    """The header reads the files the status line reads. A usage write is not a ledger move, and a collector
    error with no window remains visible without exposing the error text."""
    from brr.loom.runtime import board
    from brr.loom.runtime.usage import shell_fuels
    root = parts.home.root
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    assert "fuel" not in parts.parts["index"]
    computed = []
    real = board.compute
    monkeypatch.setattr(board, "compute", lambda *a, **k: computed.append(1) or real(*a, **k))
    usage = root / "loom/usage"
    _reading(usage, "grok", [{"name": "week", "left_pct": 58}])
    _reading(usage, "claude", [
        {"name": "session", "left_pct": 15}, {"name": "week", "left_pct": 48}])
    _reading(usage, "vibe", [], error="token totals only, secret-looking")
    assert parts.step()
    assert computed == []
    fuel = parts.parts["index"]["fuel"]
    assert [row["shell"] for row in fuel] == ["grok", "claude", "vibe"]
    assert "initiative_share" not in fuel[0]
    assert fuel[0]["gauges"] == [{"window": "week", "left_pct": 58}]
    assert fuel[1]["gauges"] == [
        {"window": "session", "left_pct": 15}, {"window": "week", "left_pct": 48}]
    assert fuel[2]["state"] == "error" and fuel[2]["error"] == "fails" and fuel[2]["gauges"] == []
    assert "secret-looking" not in json.dumps(fuel)
    words = shell_fuels(parts.home)
    assert words["claude"] == "session 15% week 48%"
    assert words["grok"] == "week 58%"
    assert words["vibe"] == "quota unavailable"
    assert sorted(row["shell"] for row in fuel) == sorted(words)
    held = parts.hashes["thread/web"]
    assert not parts.step()
    _reading(usage, "grok", [])
    assert parts.step()
    assert computed == []
    assert [row["shell"] for row in parts.parts["index"]["fuel"]] == ["claude", "vibe"]
    assert "grok" not in shell_fuels(parts.home)
    assert parts.hashes["thread/web"] == held


def test_a_key_request_refreshes_the_strip_without_a_usage_file(parts, monkeypatch, tmp_path):
    from brr.loom.runtime import providers, tanks
    now = time.time()
    home = parts.home
    root = home.root
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("TANK_KEY", "sk-tank")
    (root / "loom").mkdir(parents=True, exist_ok=True)
    (root / "loom/config.toml").write_text('credit_key = "env: TANK_KEY"\ncredit_daily_cap_usd = 1\n')
    strand = "s-test-key001"
    room = home.room(strand)
    (room / "self").mkdir(parents=True, exist_ok=True)
    tanks.note_key_room(home, "claude", room)
    folder = Path(providers._rooms_file(home, "claude-key").read_text().strip())
    key_start = now - 600
    append(home, Fact(kind="lease", by="loom:test",
                      at=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(key_start)),
                      data={"strand": strand, "thread": "web", "gen": 1, "shell": "claude", "tank": "key"}))
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    row = next(r for r in parts.parts["index"]["fuel"] if r["shell"] == "key")
    assert row["state"] == "ok" and row["spent_usd"] == 0.0
    # A key request appends to the room's transcript and writes no usage file.
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "a.jsonl").open("a") as handle:
        handle.write(json.dumps({
            "type": "assistant",
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(now)),
            "message": {"id": "m1", "model": "claude-opus-5-5", "usage": {"output_tokens": 100_000}},
        }) + "\n")
    assert parts.step()
    row = next(r for r in parts.parts["index"]["fuel"] if r["shell"] == "key")
    assert row["state"] == "dry" and row["spent_usd"] == pytest.approx(2.0)


def test_a_share_below_100_is_on_the_fuel_row(parts):
    from brr.loom.runtime.config import set_value
    root = parts.home.root
    set_value(root, "initiative_share_grok", 40)
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    _reading(root / "loom/usage", "grok", [{"name": "week", "left_pct": 58}])
    assert parts.step()
    row = parts.parts["index"]["fuel"][0]
    assert row["shell"] == "grok" and row["initiative_share"] == 40
    assert "initiative_share" not in row["gauges"][0]


def test_the_index_names_the_leading_machine_and_the_others(parts):
    root = parts.home.root
    me = parts.home.install_id()
    inject_letter(root, to="thread:web", body="first")
    assert parts.step()
    assert "machines" not in parts.parts["index"]  # no router fact heard: nothing is claimed
    (root / "ledger" / "facts" / "beef").mkdir(parents=True)  # a peer with a ledger and no router fact
    append(parts.home, Fact(kind="router", by="loom", id="router:old:3",
                            data={"install": "old1", "gen": 3, "until": time.time() + 60}))
    append(parts.home, Fact(kind="router", by="loom", id="router:me:4",
                            data={"install": me, "gen": 4, "until": time.time() + 60}))
    inject_letter(root, to="thread:web", body="second")
    assert parts.step()
    rows = parts.parts["index"]["machines"]
    assert [(r["id"], r["lead"], r["here"]) for r in rows] == [
        (me, True, True), ("beef", False, False), ("old1", False, False)]
    assert rows[0]["gen"] == 4 and "gen" not in rows[1] and rows[2]["gen"] == 3


def test_loopback_site_reports_the_build_even_before_parts(parts, tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    server = serve(parts, 0, lambda: build)
    port = server.server_address[1]
    try:
        status, _, body = get(port, "/v1/site")
        assert status == 200
        assert json.loads(body) == {"deployment": "loopback", "tree": None, "features": []}
        (build / "_app").mkdir()
        stamp = build / "_app/version.json"
        for tree in ("123456789abc", "new-build"):
            stamp.write_text(json.dumps({"version": tree}))
            assert json.loads(get(port, "/v1/site")[2])["tree"] == tree
        stamp.unlink()
        assert json.loads(get(port, "/v1/site")[2])["tree"] is None
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("port", ["bad-port", -1, 65536, "taken"])
def test_board_port_failure_is_a_degraded_condition(parts, port):
    import socket
    from brr.loom.runtime.loom import _serve_board
    from brr.loom.runtime.health import Health, body_line

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        chosen = taken.getsockname()[1] if port == "taken" else port
        health = Health(parts.home, [], lambda *_: None)
        health.guard("board", _serve_board, parts, chosen, backoff=False)
        facts = read_facts(parts.home)
        failed = next(f for f in facts if f.kind == "loom.degraded")
        assert failed.data["step"] == "board"
        assert f"board port {chosen}:" in failed.data["error"]
        assert "body: board " in body_line(facts, parts.home.install_id())
        assert failed.data["error"] in body_line(facts, parts.home.install_id())
        server = None
        def retry():
            nonlocal server
            server = _serve_board(parts, 0)
        health.guard("board", retry, backoff=False)
        try:
            assert any(f.kind == "loom.recovered" for f in read_facts(parts.home))
        finally:
            server.shutdown()
            server.server_close()


def test_paused_tape_publishes_the_pause_time(tmp_path):
    from brr.pause import write_paused_record
    from brr.loom.runtime.snapshot import _iso

    port = tmp_path / "rooms" / "s-aa-paused" / "port"
    port.mkdir(parents=True)
    (port / "tools.jsonl").write_text("")
    write_paused_record(port, [{"stopped_at": 1002}, {"stopped_at": 1001}])
    tools = Tools(Home(tmp_path), every=60)
    assert tools.read()
    live = tools.live["s-aa-paused"]
    assert live["paused"] is True
    assert live["paused_at"] == _iso(1001)
    write_paused_record(port, [])
    assert tools.read()
    assert tools.live["s-aa-paused"]["paused"] is False
    assert tools.live["s-aa-paused"]["paused_at"] is None


def test_person_names_follow_self_main_without_changing_addresses(parts):
    from test_people import _git
    root = parts.home.root
    repo = root / "self"
    page = repo / "people" / "login-slug" / "README.md"
    page.parent.mkdir(parents=True)
    page.write_text("# Ada Lovelace\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "person name")
    parts.person = "login-slug"
    ident = "person-name-letter"
    append(parts.home, Fact(kind="letter", by="person:login-slug", id=ident,
                            data={"id": ident, "from": "person:login-slug", "to": "thread:web",
                                  "body": "literal person:login-slug"}))
    assert parts.step()
    index = parts.parts["index"]
    assert index["person"] == "login-slug"
    assert index["person_names"]["login-slug"] == "Ada Lovelace"
    letter = next(l for l in parts.parts["thread/web"]["letters"] if l["id"] == ident)
    assert letter["from"] == "person:login-slug"
    assert letter["body"] == "literal person:login-slug"
    assert parts.parts["beads"][ident][2] == "person:login-slug"
    before = dict(parts.hashes)
    page.write_text("# Countess Ada\n")
    assert not parts.step()  # uncommitted writes cannot change a person's name
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "rename")
    assert parts.step()  # a name-only commit is news even without a ledger move
    assert parts.parts["index"]["person_names"]["login-slug"] == "Countess Ada"
    assert parts.hashes["thread/web"] == before["thread/web"]
    assert parts.hashes["beads"] == before["beads"]


def test_verdicts_age_on_an_idle_board_but_asks_stay_open(parts, monkeypatch):
    from datetime import datetime, timezone
    from brr.loom.runtime import board

    root = parts.home.root
    day = 24 * 60 * 60
    clock = [time.time()]
    monkeypatch.setattr(board.time, "time", lambda: clock[0])

    def at(days_ago):
        return datetime.fromtimestamp(clock[0] - days_ago * day, timezone.utc).isoformat()

    for thread, age in (("web", 1), ("docs", 4)):
        letter = inject_letter(root, to="thread:inbox", body=f"Work on {thread}")
        wish = f"w-{thread}"
        append(parts.home, Fact(kind="wish", by="person:test", id=wish, at=at(5), data={
            "wish": wish, "says": [[letter, 0, None]], "from": "person",
            "line": f"Work on {thread}", "thread": thread,
        }))
        append(parts.home, Fact(kind="wish.result", by="strand:s-test-work", at=at(age), data={
            "wish": wish, "kind": "pr", "ref": "#7", "line": "Ready", "delivered": True,
        }))

    assert parts.step()
    web = parts.parts["thread/web"]["board"]
    assert web["state"] == "your-call"
    assert web["open"] == 1
    # Needs you sorts by since: the index row carries it, so a cold load needs no thread part to place the column
    row = next(r for r in parts.parts["index"]["threads"] if r["id"] == "web")
    assert row["board"] == {"state": "your-call", "since": web["since"]} and web["since"]
    docs = parts.parts["thread/docs"]["board"]
    assert docs["state"] != "your-call"
    assert docs["calls"][0]["stale"] is True

    clock[0] += 3 * day
    assert parts.step()
    web = parts.parts["thread/web"]["board"]
    assert web["state"] != "your-call"
    assert web["calls"][0]["stale"] is True
    assert "open" not in web
    assert not parts.step()

    asked_at = at(4)
    append(parts.home, Fact(kind="wish", by="strand:s-test-work", id="w-ask", at=asked_at, data={
        "wish": "w-ask", "says": [], "from": "resident",
        "line": "Which ref?", "thread": "web", "parent": "w-web",
    }))
    assert parts.step()
    web = parts.parts["thread/web"]["board"]
    assert web["state"] == "your-call"
    assert web["open"] == 1
    assert web["red"] is True
    assert web["since"] == board._iso(asked_at)



def test_a_call_exposes_the_persons_last_touch_separately_from_arrival(parts):
    root = parts.home.root
    letter = inject_letter(root, to="thread:inbox", body="Prepare the release")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-release", data={
        "wish": "w-release", "says": [[letter, 0, None]], "from": "person",
        "line": "Prepare the release", "thread": "web",
    }))
    result = append(parts.home, Fact(kind="wish.result", by="strand:s-test-work", data={
        "wish": "w-release", "kind": "pr", "ref": "#7", "line": "Ready", "delivered": True,
    }))
    assert parts.step()
    call = parts.parts["thread/web"]["board"]["calls"][0]
    assert call["wish"] == "w-release"
    assert "touched_at" not in call

    touch = append(parts.home, Fact(kind="letter", by="person:ada", id="ada/release-review", data={
        "from": "person:ada", "to": "thread:web", "wish": "w-release", "body": "I will look at this.",
    }))
    assert parts.step()
    call = parts.parts["thread/web"]["board"]["calls"][0]
    from brr.loom.runtime.board import _iso

    assert call["at"] == _iso(result.at)
    assert call["touched_at"] == _iso(touch.at)
    assert "closed" not in call


def test_asks_are_ranked_by_what_they_hold_then_by_age_each_with_its_reason(parts):
    """Letter 12064: an ask that holds a goal comes before one that holds only a wish, then the oldest;
    the top one says so on its card without a reminder (his case: the growth ask w-8jbvlj0c1e1r)."""
    from datetime import datetime, timedelta, timezone

    root = parts.home.root
    now = datetime.now(timezone.utc)

    def at(hours_ago):
        return (now - timedelta(hours=hours_ago)).isoformat()

    for thread in ("web", "docs"):
        letter = inject_letter(root, to="thread:inbox", body=f"Work on {thread}")
        append(parts.home, Fact(kind="wish", by="person:test", id=f"w-{thread}", at=at(80), data={
            "wish": f"w-{thread}", "says": [[letter, 0, None]], "from": "person",
            "line": f"Work on {thread}", "thread": thread}))
    append(parts.home, Fact(kind="wish.goal", by="strand:s-test-work", at=at(79),
                            data={"wish": "w-docs", "goal": "growth"}))
    for ident, thread, parent, hours in (("w-oldest", "web", "w-web", 48), ("w-older", "web", "w-web", 30),
                                         ("w-growth", "docs", "w-docs", 2)):
        append(parts.home, Fact(kind="wish", by="strand:s-test-work", id=ident, at=at(hours), data={
            "wish": ident, "says": [], "from": "resident", "line": f"Ask {ident}?", "thread": thread,
            "parent": parent}))

    assert parts.step()
    calls = [c for t in ("web", "docs") for c in parts.parts[f"thread/{t}"]["board"]["calls"]]
    ranked = sorted((c for c in calls if c["kind"] == "ask"), key=lambda c: c["rank"])
    assert [c["wish"] for c in ranked] == ["w-growth", "w-oldest", "w-older"]
    assert ranked[0]["why"] == "holds the growth goal"
    # board-lens rule 3: only a goal earns a line on his card; the loom's own reasons stay off it
    assert "why" not in ranked[1]


def test_an_ask_call_carries_its_choices_its_answer_shape_and_the_letter_it_was_asked_in(parts):
    """board-lens rule 3: the card draws an ask's named replies, a press as one button, and links the letter the
    question stood in."""
    root = parts.home.root
    letter = inject_letter(root, to="thread:inbox", body="Work on web")
    append(parts.home, Fact(kind="wish", by="person:test", id="w-web", data={
        "wish": "w-web", "says": [[letter, 0, None]], "from": "person", "line": "Work on web", "thread": "web"}))
    for ident, extra in (("w-pick", {"choices": ["ship it", "wait"]}), ("w-press", {"answered_by": "press"}),
                         ("w-plain", {})):
        append(parts.home, Fact(kind="wish", by="strand:s-test-work", id=ident, data={
            "wish": ident, "says": [], "from": "resident", "line": f"Ask {ident}?", "thread": "web",
            "parent": "w-web", **extra}))
    append(parts.home, Fact(kind="letter", by="strand:s-test-work", id="letter:asked", data={
        "id": "letter:asked", "from": "s-test-work", "to": "channel:mine/1", "body": "Context. Ask w-pick?",
        "links": ["w-pick"]}))
    assert parts.step()
    calls = {c["wish"]: c for c in parts.parts["thread/web"]["board"]["calls"] if c["kind"] == "ask"}
    assert calls["w-pick"]["choices"] == ["ship it", "wait"] and calls["w-pick"]["letter"] == "letter:asked"
    assert "answered_by" not in calls["w-pick"], "a reply is the default and goes unsaid"
    assert calls["w-press"]["answered_by"] == "press" and "choices" not in calls["w-press"]
    assert not {"choices", "answered_by", "letter"} & set(calls["w-plain"])


def test_an_ask_with_no_mail_of_its_own_names_no_letter_a_later_notice_cited_it_in(parts):
    """An ask filed by the ask verb with no mail is not asked in the loom's later notice that links it: that letter
    goes to a thread, and his card would name it as where the question stood."""
    root = parts.home.root
    letter = inject_letter(root, to="thread:inbox", body="Work on web")
    append(parts.home, Fact(kind="wish", by="person:test", id="w-web", data={
        "wish": "w-web", "says": [[letter, 0, None]], "from": "person", "line": "Work on web", "thread": "web"}))
    append(parts.home, Fact(kind="wish", by="strand:s-test-work", id="w-quiet", data={
        "wish": "w-quiet", "says": [], "from": "resident", "line": "Ask w-quiet?", "thread": "web",
        "parent": "w-web"}))
    append(parts.home, Fact(kind="letter", by="loom:test", id="letter:notice", data={
        "id": "letter:notice", "from": "loom:test", "to": "thread:web",
        "body": "The person reopened w-quiet: Ask w-quiet?", "links": ["w-quiet"]}))
    assert parts.step()
    calls = {c["wish"]: c for c in parts.parts["thread/web"]["board"]["calls"] if c["kind"] == "ask"}
    assert "letter" not in calls["w-quiet"]


def test_holding_strand_shows_its_rest_reason():
    from brr.loom.runtime.board import board_state

    thread = {"strands": [{"state": "holding"}], "rest": "resting because CI is saturated"}
    assert board_state(thread, []) == {
        "state": "seated", "strand": "holding", "why": "resting because CI is saturated",
    }
    thread["strands"][0]["state"] = "working"
    assert board_state(thread, []) == {"state": "seated", "strand": "working"}


def test_a_person_letter_is_processed_by_a_wish_a_reply_a_chatter_close_or_a_triage(parts):
    """One rule for the envelope's mark (marks.html part 6): the web reads only ``processed``."""
    root = parts.home.root
    wished = inject_letter(root, to="thread:web", body="make it fast")
    replied = inject_letter(root, to="thread:web", body="what is this?")
    chatted = inject_letter(root, to="thread:web", body="thanks")
    filed = inject_letter(root, to="thread:web", body="a test, ignore")
    pending = inject_letter(root, to="thread:web", body="nobody has read me")
    looked = inject_letter(root, to="thread:web", body="only the loom saw me")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-fast", data={
        "wish": "w-fast", "says": [[wished, 0, None]], "from": "person", "line": "make it fast", "thread": "web"}))
    resident = "strand:s-test-web001"
    append(parts.home, Fact(kind="lease", by="loom:test", data={"strand": "s-test-web001", "gen": 1, "thread": "web"}))
    append(parts.home, Fact(kind="letter", by=resident, id="s-test-web001/r1", data={
        "id": "s-test-web001/r1", "from": "s-test-web001", "gen": 1, "to": "thread:web", "body": "it is the board", "re": replied}))
    append(parts.home, Fact(kind="letter", by=resident, id="s-test-web001/r2", data={
        "id": "s-test-web001/r2", "from": "s-test-web001", "gen": 1, "to": "thread:web", "body": "you're welcome", "re": chatted, "chatter": [chatted]}))
    append(parts.home, Fact(kind="note", by=resident, id="s-test-web001/n1", data={
        "id": "s-test-web001/n1", "from": "s-test-web001", "gen": 1, "re": filed, "triage": "silent test"}))
    append(parts.home, Fact(kind="letter", by="loom:test", id="loom/n2", data={
        "id": "loom/n2", "from": "loom", "to": "thread:web", "body": "a notice", "re": looked}))
    # The prefix: a channel letter's id carries ``letter:``, a cite may leave it off.
    for ident in ("letter:p-ada/pre1", "letter:p-ada/pre2", "letter:p-ada/pre3"):
        append(parts.home, Fact(kind="letter", by="person:ada", id=ident, data={
            "id": ident, "from": "p-ada", "to": "thread:web", "body": ident}))
    append(parts.home, Fact(kind="letter", by=resident, id="s-test-web001/r3", data={
        "id": "s-test-web001/r3", "from": "s-test-web001", "gen": 1, "to": "thread:web", "body": "on it", "re": "p-ada/pre1"}))
    append(parts.home, Fact(kind="note", by=resident, id="s-test-web001/n2", data={
        "id": "s-test-web001/n2", "from": "s-test-web001", "gen": 1, "re": "p-ada/pre2", "triage": "held out-of-pattern"}))
    append(parts.home, Fact(kind="note", by=resident, id="s-test-web001/n3", data={
        "id": "s-test-web001/n3", "from": "s-test-web001", "gen": 1, "chatter": ["p-ada/pre3"]}))
    # A plain note settles a letter (the second message of a burst), and the loom notes a verdict press itself.
    settled = inject_letter(root, to="thread:web", body="and one more thing")
    pressed = inject_letter(root, to="thread:web", body="agree")
    append(parts.home, Fact(kind="note", by=resident, id="s-test-web001/n4", data={
        "id": "s-test-web001/n4", "from": "s-test-web001", "gen": 1, "re": settled, "body": "read with the one before"}))
    append(parts.home, Fact(kind="note", by="loom:test", id=f"note:verdict:{pressed}", data={
        "re": pressed, "body": "an agree is a notice: no reply owed"}))
    # A loom command he typed is processed when the loom disposes of it as a wake, refused or not. A composer's chosen
    # body is disposed under ``<letter>#wake`` and leaves the letter's own text owed.
    woke = inject_letter(root, to="thread:web", body="wake codex")
    refused = inject_letter(root, to="thread:web", body="continue on grok")
    composed = inject_letter(root, to="thread:web", body="look at the header")
    for ident, reason in ((woke, "wake: on codex/gpt-5"), (refused, "wake: refused, grok isn't available"),
                          (f"{composed}#wake", "wake: on claude/opus")):
        append(parts.home, Fact(kind="letter.disposed", by="loom:test", id=f"letter.disposed:{ident}", data={
            "dispositions": [{"id": ident, "outcome": "done", "reason": reason}]}))
    assert parts.step()
    rows = {r["id"]: r for r in parts.parts["thread/web"]["letters"]}
    processed = {ident for ident, r in rows.items() if r.get("processed")}
    assert processed == {wished, replied, chatted, filed, settled, pressed, woke, refused,
                         "letter:p-ada/pre1", "letter:p-ada/pre2", "letter:p-ada/pre3"}
    assert pending in rows and looked in rows and composed in rows  # a loom notice is no answer
    assert not any(r.get("processed") for r in rows.values() if not r.get("person"))
    # The stamp's ``open`` is the same rule read the other way.
    assert {ident for ident, r in rows.items() if r.get("open")} == {
        ident for ident, r in rows.items() if r.get("person") and not r.get("processed")}
    assert rows[pending].get("open") and rows[composed].get("open") and not rows[replied].get("open")


def test_unsent_drafts_use_the_connector_but_carry_no_authority(parts, capsys):
    from brr.loom.runtime import grants, intake, mark
    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.drafts import open_drafts, summary
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.loom import tick_once
    from brr.loom.runtime.owners import letters_for
    from brr.loom.runtime.registry import UndeclaredFact
    from brr.loom.runtime.verbs_loom import _send
    from brr.loom.runtime.wishes import Say, wishes

    home = parts.home
    root = home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    strand = "s-aaaa-draft"
    room = root / "rooms" / strand
    room.mkdir(parents=True)
    drop = root / "loom/connectors/mine/state/in"
    server = serve(parts, 0)
    port = server.server_address[1]
    own = page(port)
    payload = {"id": "thought", "thread": "docs", "body": "merge it", "rev": 1}
    try:
        assert post(port, payload, route="drafts", Origin="https://evil.test")[0] == 403
        for rev in (1, 2, 1):
            assert post(port, {**payload, "rev": rev}, route="drafts", **own)[0] == 200
        drain(home, "mine", drop)
        facts = read_facts(home)
        assert len([f for f in facts if f.kind == "draft"]) == 2
        assert [f.data["rev"] for f in open_drafts(facts)] == [2]
        assert not wishes(facts)
        assert not any(f.kind in {"source", "letter"} for f in facts)
        assert not letters_for(facts, main_snapshot(home), "docs")
        bodies = {}
        tick_once(home, bodies, "fake", "default")
        assert not bodies
        assert not any(f.kind in {"lease", "body.pending", "body.started", "guard.granted"} for f in read_facts(home))
        assert grants.letter_for(facts, "draft:thought:2", {"person:ada"}) is None
        assert mark.parse("final · merge · draft:thought:2")[0] is None
        for citation in (Say("draft:thought").row(), ["draft:thought", "7", 4], "draft:thought"):
            with pytest.raises(UndeclaredFact, match="draft"):
                append(home, Fact(kind="wish", by=f"strand:{strand}", id="w-drafttest",
                                  data={"wish": "w-drafttest", "says": [citation],
                                        "from": "person", "line": "merge it", "thread": "docs"}))
        assert _send(["--room", str(room), "--re", "draft:thought", "--to", "thread:web", "merge"]) != 0
        assert not list((room / "port/out").glob("*.md"))

        assert summary(facts, strand) == "drafts: 1 · 1 changed since your last read"
        assert intake.drafts(["--room", str(room), "thought"]) == 0
        assert capsys.readouterr().out == "merge it\n"
        assert summary(read_facts(home), strand) == "drafts: 1 · 0 changed since your last read"
        assert _send(["--room", str(room), "--re", "draft:thought", "--note", "Which branch?"]) == 0
        assert _send(["--room", str(room), "--re", "draft:thought", "--note", "Second note"]) != 0
        assert parts.step()
        active, = parts.parts["index"]["drafts"]
        assert active["comments"][0]["body"] == "Which branch?"
        assert not letters_for(read_facts(home), main_snapshot(home), "docs")

        send = {"body": "merge it", "thread": "docs", "from_draft": "thought"}
        status, response = post(port, send, **own)
        status_again, response_again = post(port, send, **own)
        assert status == status_again == 200
        assert json.loads(response) == json.loads(response_again)
        drain(home, "mine", drop)
        facts = read_facts(home)
        assert not open_drafts(facts)
        letter, = [f for f in facts if f.kind == "letter" and f.data.get("from") == "person:ada"]
        assert letter.id == json.loads(response)["id"]
        assert grants.letter_for(facts, letter.id, {"person:ada"}).words == "merge it"
        assert parts.step()
        row, = [r for r in parts.parts["thread/docs"]["letters"] if r["id"] == letter.id]
        assert row["draft_comments"][0]["body"] == "Which branch?"
        assert not row.get("processed")

        second = {**send, "body": "Wait for review"}
        status, second_response = post(port, second, **own)
        assert status == 200
        assert json.loads(second_response)["id"] != letter.id
        drain(home, "mine", drop)
        assert post(port, second, **own) == (200, second_response)
        drain(home, "mine", drop)
        facts = read_facts(home)
        letters = [f for f in facts if f.kind == "letter" and f.data.get("from") == "person:ada"]
        assert [(f.id, f.data["body"]) for f in letters] == [
            (letter.id, "merge it"),
            (json.loads(second_response)["id"], "Wait for review"),
        ]
        assert [f.data["letter"] for f in facts if f.kind == "draft.sent"] == [letter.id]

        assert post(port, {**payload, "id": "discard"}, route="drafts", **own)[0] == 200
        assert post(port, {"id": "discard", "drop": True}, route="drafts", **own)[0] == 200
        drain(home, "mine", drop)
        facts = read_facts(home)
        assert not open_drafts(facts)
        assert any(f.id == "draft:discard:1" for f in facts)
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def _board_ask(parts):
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-ask", data={
        "wish": "w-ask", "says": [], "from": "resident", "line": "Which approach?", "thread": "web",
        "parent": "w-parent",
    }))
    return "w-ask"


def _board_has_ask(parts, ask):
    return any(call["wish"] == ask
               for call in parts.parts["thread/web"]["board"].get("calls", []))


def test_later_hides_an_open_ask_until_its_original_deadline(parts, monkeypatch):
    from brr.loom.runtime.ask_actions import apply_ask_action
    from brr.loom.runtime.ledger import LedgerReader
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.queues import queues
    from brr.loom.runtime.wishes import told, waits_on

    start = time.time()
    clock = start
    monkeypatch.setattr(time, "time", lambda: clock)
    ask = _board_ask(parts)
    assert parts.step() and _board_has_ask(parts, ask)

    apply_ask_action(parts.home, ask, "later", request_id="first")
    assert parts.step() and not _board_has_ask(parts, ask)

    # A new board rebuilds the same projection from disk.
    restarted = Parts(Home(parts.home.root), parts.config_of)
    restarted.reader = LedgerReader()
    clock = start + 24 * 60 * 60
    apply_ask_action(restarted.home, ask, "later", request_id="first")
    apply_ask_action(restarted.home, ask, "later", request_id="stale-device")
    assert restarted.step() and not _board_has_ask(restarted, ask)
    facts = restarted.reader.now(restarted.home)
    main = main_snapshot(restarted.home)
    found = told(facts)
    assert found[ask].open
    assert queues(found, waits_on(found, main)).yours == []

    expiry = found[ask].deferred_until
    assert expiry == pytest.approx(start + 7 * 24 * 60 * 60)
    clock = expiry
    assert restarted.step() and _board_has_ask(restarted, ask)
    assert parts.step() and _board_has_ask(parts, ask)
    assert queues(found, waits_on(found, main)).yours == [found[ask]]

    # Replaying an expired request cannot move the deadline. A new press can.
    apply_ask_action(restarted.home, ask, "later", request_id="first")
    apply_ask_action(restarted.home, ask, "later", request_id="stale-device")
    assert not restarted.step()
    assert _board_has_ask(restarted, ask)
    apply_ask_action(restarted.home, ask, "later", request_id="second")
    assert restarted.step() and not _board_has_ask(restarted, ask)


def test_your_call_closes_the_ask_and_owes_one_letter_to_its_owner(parts):
    from brr.loom.runtime.ask_actions import apply_ask_action
    from brr.loom.runtime.threads import _table_inputs
    from brr.loom.runtime.lifecycle import main_snapshot
    from brr.loom.runtime.wishes import told

    ask = _board_ask(parts)
    assert parts.step() and _board_has_ask(parts, ask)
    apply_ask_action(parts.home, ask, "your-call", request_id="first")
    apply_ask_action(Home(parts.home.root), ask, "your-call", request_id="first")
    apply_ask_action(parts.home, ask, "your-call", request_id="second")

    facts = read_facts(parts.home)
    [letter] = [f for f in facts if f.kind == "letter" and f.data.get("closes_ask") == ask]
    assert "The decision is yours: Which approach?" in letter.data["body"]
    assert told(facts)[ask].answer == letter.id
    owed = _table_inputs(facts, main_snapshot(parts.home))[3]
    assert letter in owed["web"]
    assert parts.step() and not _board_has_ask(parts, ask)


@pytest.mark.parametrize("action", ["your-call", "later"])
def test_loopback_ask_action_post_uses_the_connector_intake(parts, action):
    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.wishes import told

    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    person = root / "self/people/ada"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text('channels = ["mine:42"]\n')
    append(parts.home, Fact(kind="wish", by="strand:s-test-web001", id="w-abc123", data={
        "wish": "w-abc123", "says": [], "from": "resident", "line": "Which approach?", "thread": "web",
        "parent": "w-parent",
    }))
    assert parts.step() and _board_has_ask(parts, "w-abc123")
    server = serve(parts, 0)
    try:
        port = server.server_address[1]
        data = {"body": "A decision about the ask.", "thread": "web", "wish": "w-abc123",
                "ask_action": action, "ask_request": "same-request"}
        assert post(port, data | {"ask_request": None}, **page(port))[0] == 400
        assert post(port, data | {"verdict": "agree"}, **page(port))[0] == 400
        bob = root / "self/people/bob"
        bob.mkdir()
        (bob / "channels.toml").write_text('channels = ["mine:43"]\n')
        parts.person = "bob"
        assert post(port, data, **page(port))[0] == 200
        drain(parts.home, "mine", root / "loom/connectors/mine/state/in")
        assert not any(f.kind == "source" for f in read_facts(parts.home))
        parts.person = "ada"

        ids = []
        for _ in range(2):
            status, body = post(port, data, **page(port))
            assert status == 200, body
            ids.append(json.loads(body)["id"])
            drain(parts.home, "mine", root / "loom/connectors/mine/state/in")
        facts = read_facts(parts.home)
        [source] = [f for f in facts if f.kind == "source"]
        assert ids[0] == ids[1] == source.id.replace("source:", "letter:", 1)
        ask = told(facts)[data["wish"]]
        if action == "later":
            assert ask.open and ask.deferred_until > time.time()
            assert sum(f.kind == "ask.deferred" for f in facts) == 1
            assert not any(f.kind == "letter" for f in facts)
        else:
            [handback] = [f for f in facts if f.kind == "letter"]
            assert handback.data["to"] == "thread:web" and ask.answer == handback.id
        assert parts.step() and not _board_has_ask(parts, ask.id)
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def _png(width=3, height=2):
    import struct
    import zlib
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    chunk = lambda kind, data: (struct.pack(">I", len(data)) + kind + data
                                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def put(port, content, name, mime="image/png", **headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.request("POST", f"/v1/loom/files?name={quote(name)}", body=content,
                 headers={"Host": f"127.0.0.1:{port}", "Content-Type": mime, **headers})
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, body


def test_a_file_put_on_the_board_becomes_the_letters_blob_with_its_attachment_line(parts):
    """POST /v1/loom/files, then a letter naming it: the intake stores the same bytes as the letter's blob, and the
    body reads it by the attachment line a Telegram picture gets. A foreign page puts nothing; an unknown token
    sends nothing."""
    import hashlib
    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.port import letter_attachments
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts.step()
    server = serve(parts, 0)
    port = server.server_address[1]
    shot = _png()
    try:
        assert put(port, shot, "x.png", Origin="https://evil.test", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert put(port, b"", "x.png", **page(port))[0] == 400
        # Past the cap the answer comes from the headers, before a byte is read.
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.putrequest("POST", "/v1/loom/files?name=big.png", skip_host=True)
        for key, value in {"Host": f"127.0.0.1:{port}", "Content-Type": "image/png",
                           "Content-Length": str((10 << 20) + 1), **page(port)}.items():
            conn.putheader(key, value)
        conn.endheaders()
        resp = conn.getresponse()
        assert resp.status == 413 and b"at most 10 MB" in resp.read()
        conn.close()
        assert parts.uploads == {}
        status, body = post(port, {"body": "see", "files": ["nope"]}, **page(port))
        assert status == 400 and b"attach it again" in body
        assert not list(root.glob("loom/connectors/mine/state/in/*"))

        status, body = put(port, shot, "Screenshot 2026-12-02.png", mime="application/octet-stream", **page(port))
        assert status == 200, body
        held = json.loads(body)
        assert (held["name"], held["mime"], held["size"]) == ("Screenshot 2026-12-02.png", "image/png", len(shot))
        # With no words: a picture alone is a letter.
        status, body = post(port, {"body": "", "files": [held["file"]], "thread": "docs"}, **page(port))
        assert status == 200, body
        sent = json.loads(body)
        assert parts.uploads == {}
        drain(parts.home, "mine", root / "loom/connectors/mine/state/in", {})
        facts = read_facts(parts.home)
        letter = next(f for f in facts if f.id == sent["id"])
        assert letter.data["from"] == "person:ada" and letter.data["to"] == "thread:docs"
        sha = hashlib.sha256(shot).hexdigest()
        assert (root / "blobs" / sha).read_bytes() == shot
        [line] = letter_attachments(root, facts)[sent["id"]]
        assert line.startswith("attachment: photo (image/png · 3x2 · ")
        assert f"blobs/{sha}.png · part of this letter" in line
        # The board's row carries the picture, so a reload or another device draws it (2026-12-10 20:54Z:
        # picture-only letters showed as bare times), and the board gives its bytes by sha, no other blob's.
        parts.step()
        [row] = [r for r in parts.parts["thread/docs"]["letters"] if r["id"] == sent["id"]]
        assert row["blobs"] == [{"sha": sha, "mime": "image/png", "size": len(shot)}] and "body" not in row
        status, _, got = get(port, f"/v1/loom/file/{sha}")
        assert status == 200 and got == shot
        (root / "blobs" / ("0" * 64)).write_bytes(b"not a letter's")
        assert get(port, "/v1/loom/file/" + "0" * 64)[0] == 404
        assert get(port, "/v1/loom/file/../loom/config.toml")[0] == 404
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(("action", "ask_type", "condition", "expected"), [
    ("done", "action", "reply", "answered"),
    ("done", "action", "merge:owner/repo#12", "heard"),
    ("decline", "action", "reply", "answered"),
    ("your-call", "choice", "reply", "answered"),
    ("your-call", "action", "reply", "heard"),
])
def test_typed_ask_answer_binds_to_the_presented_card(parts, action, ask_type, condition, expected):
    from datetime import datetime, timezone

    from brr.loom.runtime.connector import drain
    from brr.loom.runtime.waits import outcome
    from brr.loom.runtime.wishes import wishes

    home = parts.home
    root = home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    person = root / "self/people/ada"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text('channels = ["mine:42"]\n')
    ident = "w-abc123"
    append(home, Fact(kind="wish", by="strand:s-test-web001", id=ident, data={
        "wish": ident, "says": [], "from": "resident", "line": "Run or choose",
        "thread": "web", "parent": "w-parent", "answered_by": condition,
    }))
    append(home, Fact(kind="ask.presentation", by="strand:s-test-web001", id="ask.presentation:shown",
                      data={"wish": ident, "ask_type": ask_type, "steps": ["first\n  second"], "rec": "Pick B"}))
    assert parts.step() and _board_has_ask(parts, ident)
    wait = {"at": datetime.now(timezone.utc).isoformat(), "wait": {"on": f"wish:{ident}", "was": "heard"}}
    server = serve(parts, 0)
    try:
        port = server.server_address[1]
        data = {"body": "client body", "thread": "web", "wish": ident, "ask_action": action}
        for token in ("stale", "shown", "shown"):
            assert post(port, data | {"ask_request": token}, **page(port))[0] == 200
            drain(home, "mine", root / "loom/connectors/mine/state/in")
        facts = read_facts(home)
        found = wishes(facts)
        assert found[ident].state == expected
        if action == "your-call" and ask_type == "action":
            assert not any(f.kind == "letter" for f in facts)
        else:
            [letter] = [f for f in facts if f.kind == "letter"]
            assert letter.data["from"] == "person:ada" and letter.data["links"] == [ident]
            assert letter.data["body"] == {
                "done": "Done.", "decline": "I'm not doing it.",
                "your-call": "Go with your recommendation: Pick B",
            }[action]
        assert bool(outcome(None, wait, facts, found, {}, datetime.now(timezone.utc))) == (expected == "answered")

    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_a_retried_send_with_a_file_answers_the_same_letter_and_files_it_once(parts):
    """The board retries a send whose answer was lost under the same draft id: the second post names tokens the
    first already spent, and it is the same letter, not a refusal and not a second blob."""
    from brr.loom.runtime.connector import drain
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    parts.step()
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        held = json.loads(put(port, _png(), "a.png", **page(port))[1])
        letter = {"body": "see", "files": [held["file"]], "from_draft": "draft-retry"}
        first = post(port, letter, **page(port))
        again = post(port, letter, **page(port))
        assert first[0] == again[0] == 200, again
        assert json.loads(first[1])["id"] == json.loads(again[1])["id"]
        drain(parts.home, "mine", root / "loom/connectors/mine/state/in", {})
        facts = read_facts(parts.home)
        assert len([f for f in facts if f.kind == "letter"]) == 1
        assert len([f for f in facts if f.kind == "blob"]) == 1
        # Another letter cannot take a spent file.
        status, body = post(port, {"body": "mine", "files": [held["file"]]}, **page(port))
        assert status == 400 and b"attach it again" in body
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_an_upload_with_a_bad_length_is_a_400(parts):
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        for length in ("-5", "lots"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.putrequest("POST", "/v1/loom/files?name=x.png", skip_host=True)
            for key, value in {"Host": f"127.0.0.1:{port}", "Content-Type": "image/png",
                               "Content-Length": length, **page(port)}.items():
                conn.putheader(key, value)
            conn.endheaders()
            resp = conn.getresponse()
            assert resp.status == 400, (length, resp.status)
            conn.close()
        assert parts.uploads == {}
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def _said_by_a_strand(home, thread="docs", strand="s-ab-docs01", ident="s-ab-docs01/l1", to="channel:tg/99"):
    """A letter a strand on ``thread`` sent out by another door (Telegram here), as the board shows it."""
    if not any(f.kind == "router" for f in read_facts(home)):
        append(home, Fact(kind="router", by="loom:aaaa", id="router:1",
                          data={"gen": 1, "until": time.time() + 600, "install": "aaaa"}))
    append(home, Fact(kind="lease", by="loom:aaaa", id=f"lease:{thread}:1",
                      data={"thread": thread, "strand": strand, "gen": 1, "router_gen": 1, "install": "aaaa"}))
    append(home, Fact(kind="letter", by=f"strand:{strand}", id=ident,
                      data={"id": ident, "from": strand, "to": to, "body": "which door did it take?",
                            "gen": 1, "router_gen": 1}))
    return ident


@pytest.mark.parametrize("on", [None, "web"])
def test_a_board_reply_names_the_letter_it_answers_whatever_door_it_left_by(parts, on):
    """``re`` is the answered letter's ledger id: from the conversation the reply goes to that letter's thread with
    ``re`` set; from a thread on screen it stays there. An id naming no letter is a 400, and nothing is dropped."""
    from brr.loom.runtime.connector import drain
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    answered = _said_by_a_strand(parts.home)
    parts.step()
    server = serve(parts, 0)
    port = server.server_address[1]
    drop = root / "loom/connectors/mine/state/in"
    try:
        own = page(port)
        assert post(port, {"body": "x", "re": "s-ab-docs01/nope"}, **own)[0] == 400
        assert post(port, {"body": "x", "re": answered, "aside": True}, **own)[0] == 400
        assert not list(drop.glob("*"))
        status, body = post(port, {"body": "the left one", "re": answered, **({"thread": on} if on else {})}, **own)
        assert status == 200, body
        sent = json.loads(body)
        drain(parts.home, "mine", drop, {})
        letter = next(f for f in read_facts(parts.home) if f.id == sent["id"])
        assert letter.data["re"] == answered
        assert letter.data["to"] == f"thread:{on or 'docs'}"
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_a_board_letter_with_no_re_carries_none(parts):
    from brr.loom.runtime.connector import drain
    root = parts.home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    _said_by_a_strand(parts.home)
    parts.step()
    sent = parts.send("plain")
    drain(parts.home, "mine", root / "loom/connectors/mine/state/in", {})
    letter = next(f for f in read_facts(parts.home) if f.id == sent["id"])
    assert "re" not in letter.data and letter.data["to"] == "thread:inbox"


def test_compute_sends_view_yours_only_when_it_keeps_the_contract(parts, monkeypatch, capsys):
    from brr.loom.runtime import board, views

    inject_letter(parts.home.root, to="thread:web", body="first")
    assert parts.step()
    yours = parts.parts["view/yours"]
    assert views.problems(yours) == [] and yours["view"] == "yours"
    held = parts.hashes["view/yours"]
    inject_letter(parts.home.root, to="thread:docs", body="other")
    assert parts.step()
    assert parts.hashes["view/yours"] == held, "a letter that moves no call leaves the view's hash"

    monkeypatch.setattr(board, "yours_view", lambda threads, told: dict(yours, v=99))
    inject_letter(parts.home.root, to="thread:web", body="third")
    assert parts.step()
    assert "view/yours" not in parts.parts and "view/yours" not in parts.parts["index"]["parts"]
    assert "view/yours refused: view.v: 99 is not 1" in capsys.readouterr().err


def test_compute_sends_view_work_only_when_it_keeps_the_contract(parts, monkeypatch, capsys):
    from datetime import datetime

    from brr.loom.runtime import board, views

    inject_letter(parts.home.root, to="thread:web", body="first")
    assert parts.step()
    work = parts.parts["view/work"]
    assert views.problems(work) == [] and work["view"] == "work"
    keys = [r["key"] for s in work["sections"] for r in s["rows"]]
    assert "thread:web" in keys and f"thread:{parts.home.main_thread()}" not in keys
    inject_letter(parts.home.root, to="thread:web", body="second")
    assert parts.step()
    # A letter moves its thread's row: the row's moved_at is no older than the newest letter on it.
    row = next(r for s in parts.parts["view/work"]["sections"] for r in s["rows"] if r["key"] == "thread:web")
    newest = next(t for t in parts.parts["index"]["threads"] if t["id"] == "web")["letter_at"]
    instant = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731
    assert instant(row["moved_at"]) >= instant(newest), "a letter on a thread moves its row"

    monkeypatch.setattr(board, "work_view", lambda threads, told, inbox: dict(work, v=99))
    inject_letter(parts.home.root, to="thread:web", body="third")
    assert parts.step()
    assert "view/work" not in parts.parts and "view/work" not in parts.parts["index"]["parts"]
    assert "view/yours" in parts.parts, "one refused view leaves the others"
    assert "view/work refused: view.v: 99 is not 1" in capsys.readouterr().err



def test_compute_sends_view_made_only_when_it_keeps_the_contract(parts, monkeypatch, capsys):
    from brr.loom.runtime import board, views

    inject_letter(parts.home.root, to="thread:web", body="first")
    assert parts.step()
    made = parts.parts["view/made"]
    assert views.problems(made) == [] and made["view"] == "made"

    monkeypatch.setattr(board, "made_view", lambda *args, **kwargs: dict(made, v=99))
    inject_letter(parts.home.root, to="thread:web", body="second")
    assert parts.step()
    assert "view/made" not in parts.parts and "view/made" not in parts.parts["index"]["parts"]
    assert "view/work" in parts.parts, "one refused view leaves the others"
    assert "view/made refused: view.v: 99 is not 1" in capsys.readouterr().err

def _view(*moved):
    rows = [{"key": f"call:w-{i}:", "kind": "ask", "mark": {"kind": "ask", "state": "open"}, "title": str(i),
             "moved_at": at} for i, at in enumerate(moved)]
    return {"view": "yours", "v": 1, "at": max(moved), "title": "Yours",
            "sections": [{"id": "asks", "title": "Asks", "rows": rows}]}


def test_opening_a_tab_clears_its_badge_and_the_stream_says_so(parts):
    """POST /v1/loom/seen {view}: the tab's rows moved since count, kept in loom/board/seen.json (design §4)."""
    parts.step()
    parts.parts["view/yours"] = _view("2020-01-01T00:00:00Z", "2999-01-01T00:00:00Z")
    assert parts.counts()["yours"] == 2, "a tab never opened counts every row"
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        assert post(port, {"view": "yours"}, route="seen", Origin="https://evil.test")[0] == 403
        assert post(port, {"view": "other"}, route="seen", **page(port))[0] == 400
        assert not parts.seen_path.exists()

        stream = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        stream.request("GET", "/v1/loom/events", headers={"Host": f"127.0.0.1:{port}"})
        events = stream.getresponse()
        while events.fp.readline().decode().strip() != "event: counts":
            pass
        assert json.loads(events.fp.readline().decode().strip().removeprefix("data: "))["yours"] == 2

        status, body = post(port, {"view": "yours"}, route="seen", **page(port))
        assert status == 200 and json.loads(body)["counts"]["yours"] == 1, "only the row moved after it counts"
        assert "yours" in json.loads(parts.seen_path.read_text())
        events.fp.readline()
        assert events.fp.readline().decode().strip() == "event: counts"
        assert json.loads(events.fp.readline().decode().strip().removeprefix("data: "))["yours"] == 1
        stream.close()
        parts.seen_path.write_text("not json")
        assert parts.counts()["yours"] == 2, "an unreadable file is a tab never opened, not an error"
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()



@pytest.mark.parametrize(("count", "sizes"), [(0, []), (1, [1]), (49, [49]), (50, [50]), (99, [99]), (100, [50, 50]),
                                              (149, [50, 99]), (150, [50, 50, 50])])
def test_the_newest_conversation_page_is_never_shorter_than_a_page(count, sizes):
    """Older pages hold 50 and never move; the newest holds the rest, so a reload shows at least 50 letters."""
    from brr.loom.runtime.board import conversation_pages
    rows = [{"id": str(i)} for i in range(count)]
    pages = conversation_pages(rows)
    assert [len(pages[f"conversation/{n}"]) for n in range(len(pages))] == sizes
    assert [row for n in range(len(pages)) for row in pages[f"conversation/{n}"]] == rows


def test_resident_attachments_survive_board_reload_and_use_the_existing_file_route(parts):
    import hashlib
    from brr.loom.runtime.port import fact_from_port

    root = parts.home.root
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["cloud:loom:ada"]\n')
    (root / "loom/config.toml").write_text('connectors = ["cloud=relay"]\n')
    append(parts.home, Fact(kind="lease", by="loom:test", data={"strand": "s-test-web001", "gen": 1, "thread": "web"}))
    (root / "blobs").mkdir(exist_ok=True)
    for number, (raw, name, mime) in enumerate([
        (_png(), "the board.png", "image/png"),
        (b"<html><script>alert(1)</script></html>", "report.html", "application/octet-stream"),
    ]):
        sha = hashlib.sha256(raw).hexdigest()
        (root / "blobs" / sha).write_bytes(raw)
        ident = f"s-test-web001/file{number}"
        # The real outbox parser, with the same attach field runtime send writes.
        fact = fact_from_port({"kind": "letter", "id": ident, "to": "channel:cloud/loom:ada",
                               "attach": f"{sha} {name}", "body": "Here it is."}, "s-test-web001", 1)
        append(parts.home, fact)
    parts.step()
    server = serve(parts, 0)
    try:
        port = server.server_address[1]
        for number, name in enumerate(["the board.png", "report.html"]):
            rows = [row for key, part in parts.parts.items() if key.startswith("conversation/")
                    for row in part if row["id"] == f"s-test-web001/file{number}"]
            assert rows, parts.parts.keys()
            [blob] = rows[0]["blobs"]
            assert blob["name"] == name
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            conn.request("GET", f'/v1/loom/file/{blob["sha"]}?name={quote(name)}')
            response = conn.getresponse()
            status, headers, raw = response.status, dict(response.getheaders()), response.read()
            conn.close()
            assert status == 200 and hashlib.sha256(raw).hexdigest() == blob["sha"]
            if number:
                assert headers["Content-Type"] == "application/octet-stream"
                assert headers["Content-Disposition"].startswith("attachment;")
            else:
                assert headers["Content-Type"] == "image/png"
        # Fresh projection: no composer-local object URLs or transient send state.
        fresh = Parts(parts.home, lambda: load_config(root))
        fresh.step()
        assert any(row.get("blobs") for key, part in fresh.parts.items() if key.startswith("conversation/") for row in part)
        fresh.stop.set()
    finally:
        parts.stop.set()
        server.shutdown()
        server.server_close()


def test_missing_upload_refusal_matches_the_phone_recovery_contract(parts):
    """The phone recognises this loopback 400 by its exact words; cloud uses 410."""
    server = serve(parts, 0)
    try:
        port = server.server_address[1]
        status, body = post(port, {"body": "keep this", "files": ["missing-token"],
                                   "from_draft": "recover-missing"}, **page(port))
        assert status == 400
        assert json.loads(body) == {"error": "a file is gone from the board: attach it again"}
    finally:
        server.shutdown()
        server.server_close()


def test_unowned_work_and_live_parks_reach_the_thread_part(parts):
    letter = inject_letter(parts.home.root, to="thread:inbox", body="show the truth")
    append(parts.home, Fact(kind="wish", by="person:ada", id="w-truth", data={
        "wish": "w-truth", "says": [[letter, 0, None]],
        "from": "person", "line": "show the truth", "thread": "web"}))
    assert parts.step()
    row = parts.parts["thread/web"]["work"]
    assert row["owner"] == "resident"  # no body ever ran: the resident holds the queued move
    assert row["plan"] == "no steps recorded"
    append(parts.home, Fact(kind="wish.left", by="strand:s-test-web001", id="left:truth", data={
        "wish": "w-truth", "steps": ["test it", "report it"], "gen": 1}))
    assert parts.step()
    assert parts.parts["thread/web"]["work"]["plan"] == "steps 0/2"
    append(parts.home, Fact(kind="wish.read", by="strand:s-test-web001", id="read:truth", data={
        "wish": "w-truth", "by": "resident", "reading": "waiting: tomorrow's review",
        "wait": {"on": "at:2099-12-14T07:00:00Z"}}))
    assert parts.step()
    row = parts.parts["thread/web"]["work"]
    assert row["owner"] == "date"
    from datetime import datetime
    local = datetime.fromisoformat('2099-12-14T07:00:00+00:00').astimezone()
    assert row["line"] == 'waits on ' + local.strftime('%H:%M %Z')

    parts.person = "ada"
    append(parts.home, Fact(kind="wish.read", by="strand:s-test-web001", id="read:person-truth", data={
        "wish": "w-truth", "by": "resident", "reading": "waiting: ada to pick the grammar",
        "wait": {"until": "2099-12-14T07:00:00Z"}}))
    assert parts.step()
    row = parts.parts["thread/web"]["work"]
    assert row["owner"] == "person"
    assert row["line"] == "waits on ada to pick the grammar"


def test_a_reply_ask_with_several_choices_draws_each_even_when_it_has_steps():
    """2026-12-15: an ask raised with ask_type=action, answered_by=reply and three choices showed only the first."""
    from brr.loom.runtime.board import ask_actions

    base = {"wish": "w-aaaaaaaaaaaa", "ask_type": "action", "answered_by": "reply", "steps": ["do it"]}
    labels = lambda c: [a["label"] for a in ask_actions({**base, **c})]  # noqa: E731
    assert labels({"choices": ["A", "B", "both"]}) == ["A", "B", "both", "other"]
    assert labels({"choices": ["done it"]}) == ["done it"]  # one choice: the press it always was
    assert labels({"answered_by": "press", "choices": ["restarted"]}) == ["restarted"]


def test_a_threads_seat_body_rides_on_the_board_and_the_index(parts):
    from test_people import _git
    root = parts.home.root
    seat = root / "self" / "threads" / "docs" / "seat"
    seat.write_text("body: opencode-go\n")
    _git(root / "self", "add", "-A")
    _git(root / "self", "commit", "-qm", "seat docs")
    assert parts.step()
    assert parts.parts["thread/docs"]["seat"] == "opencode-go"
    row = next(t for t in parts.parts["index"]["threads"] if t["id"] == "docs")
    assert row["seat"] == "opencode-go"
    # A thread without a seat pin carries none.
    assert "seat" not in parts.parts["thread/web"]


@pytest.mark.parametrize("door", ["board", "reach"])
def test_a_page_asking_for_everything_at_once_is_queued_not_reset(parts, monkeypatch, door):
    # 2026-12-22 21:14Z: 16 of a page's scripts were reset on the live board, and it never started. The accept
    # loop is held still here, so the queue alone answers: past it macOS resets and Linux lets the connect hang.
    import http.server
    import socket
    from brr.loom.runtime import reach

    monkeypatch.setattr(http.server.ThreadingHTTPServer, "serve_forever", lambda self: None)
    server = serve(parts, 0) if door == "board" else reach.serve(parts, 0, ["board.test"])
    clients = []
    try:
        for _ in range(64):
            clients.append(socket.create_connection(server.server_address, timeout=30))
        for client in clients:
            client.sendall(b"GET / HTTP/1.0\r\n\r\n")
    finally:
        for client in clients:
            client.close()
        server.server_close()


def test_pinned_computer_presence_changes_without_ledger_write(parts, monkeypatch):
    from brr.loom.runtime import presence
    append(parts.home, Fact(kind="machines.name", by="loom:mac", data={"install": "mac", "name": "MacBook"}))
    append(parts.home, Fact(kind="machines.pin", by="person:ada", data={"thread": "web", "install": "mac", "from": "ada"}))
    state = ["awake"]
    monkeypatch.setattr(presence, "status", lambda *a: (state[0], None))
    parts.step()
    assert parts.parts["thread/web"]["computer"]["name"] == "MacBook"
    assert parts.parts["index"]["threads"][next(i for i, t in enumerate(parts.parts["index"]["threads"]) if t["id"] == "web")]["computer"]["status"] == "awake"
    state[0] = "asleep"
    parts.step()
    assert parts.parts["thread/web"]["computer"]["status"] == "asleep"


@pytest.mark.parametrize("landing_refused", [False, True])
def test_writing_on_a_settled_sheet_assigns_a_body(parts, monkeypatch, landing_refused):
    from _step import Loom, wait_until
    from test_wish_reopen import settle
    from brr.loom.runtime import selfrepo
    from brr.loom.runtime.lifecycle import read_thread

    home = parts.home
    root = home.root
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    if landing_refused:
        write_thread(root, "inbox", readme("inbox"), "answer-fast", wait="0")
    settle(root, "docs")
    parts.step()
    assert parts.parts["thread/docs"]["board"]["state"] == "settled"
    if landing_refused:
        def refuse_landing(*args, **kwargs):
            raise selfrepo.SelfError("self gate refused")

        monkeypatch.setattr(selfrepo, "land_files", refuse_landing)
    sent = parts.send("Please revisit this", thread="docs")
    loom = Loom(root)
    loom.start()
    try:
        wait_until(lambda: any(f.id == sent["id"] for f in loom.facts()), 12, loom.dump)
        destination = "inbox" if landing_refused else "docs"
        wait_until(lambda: any(f.kind == "lease" and f.data.get("thread") == destination
                               for f in loom.facts()), 12, loom.dump)
        assert read_thread(home, "docs")["status"] == ("settled" if landing_refused else "open")
        parts.step()
        if landing_refused:
            disposition = next(f for f in loom.facts()
                               if f.id == f"letter.disposed:{sent['id']}")
            successor = disposition.data["dispositions"][0]["successor"]
            assert successor["to"] == "thread:inbox"
            assert successor["stands"] == sent["id"]
            assert "Please revisit this" in successor["body"]
            assert any(f.data.get("to") == "thread:inbox"
                       and "self gate refused" in f.data.get("body", "") for f in loom.facts())
        else:
            assert parts.parts["thread/docs"]["board"]["state"] == "seated"
    finally:
        loom.halt()


def test_local_chat_bypasses_the_queue_and_recovers_without_replay(parts, monkeypatch):
    from brr.loom.runtime.local_chat import Conversation
    from brr.loom.runtime.recovery import RecoveryWatch

    parts.recovery = RecoveryWatch(parts.home)
    parts.recovery.sample = (time.monotonic() - 45, 'inbox lease unavailable')
    observed = []

    def answer(chat, message):
        observed.append((chat.engine, message, chat.history.copy()))
        return 'local answer'

    monkeypatch.setattr(Conversation, 'answer', answer)
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        assert json.loads(get(port, '/v1/loom/local')[2]) == {'delayed': True}
        before = read_facts(parts.home)
        turn = {'engine': 'codex', 'message': 'hello'}
        assert post(port, turn, route='local', Origin='https://invalid.example')[0] == 403
        assert post(port, turn, route='local', **page(port), **{'X-Forwarded-For': '127.0.0.1'})[0] == 403
        bad = post(port, dict(turn, engine='other'), route='local', **page(port))
        assert 'failure' in json.loads(bad[1])
        assert observed == []
        status, body = post(port, turn, route='local', **page(port))
        assert status == 200 and json.loads(body) == {'answer': 'local answer'}
        parts.recovery.sample = (time.monotonic(), 'main loop stalled')
        assert json.loads(get(port, '/v1/loom/local')[2]) == {'delayed': False}
        assert observed == [('codex', 'hello', [])]
        assert read_facts(parts.home) == before
        assert not list(parts.home.root.glob('loom/connectors/*/state/in/*'))
    finally:
        server.shutdown()
        server.server_close()
