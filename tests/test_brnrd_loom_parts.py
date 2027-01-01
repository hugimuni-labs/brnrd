"""The board's parts in the cloud: the loom pushes them, a signed-in person reads them."""

from __future__ import annotations

import gzip
import json

import pytest

pytest.importorskip("fastapi")

from test_brnrd_loom import _account, _relay_token, _repo, _signed_in, client  # noqa: E402,F401

LETTERS = [{"id": f"letter:{i}", "at": f"2026-10-28T00:{i:02d}:00Z", "body": f"secret {i}"} for i in range(5)]
PARTS = {
    "index": {"v": 1, "threads": [{"id": "web-main"}], "parts": {"thread/web-main": "t1", "beads": "b1"}},
    "thread/web-main": {"id": "web-main", "count": 5, "letters": LETTERS, "wishes": [], "tools": {}, "live": {}},
    "beads": {"items": []},
}



def _gated(root):
    """A home whose gate the pusher finds: ``root/gates`` holds a cloud.json with a URL and a token."""
    from types import SimpleNamespace
    (root / "gates").mkdir(parents=True, exist_ok=True)
    (root / "gates/cloud.json").write_text(json.dumps({"brnrd_url": "http://x", "token": "t"}))
    return SimpleNamespace(root=root)

def _push(client, relay, parts=PARTS, keys=None, hashes=None, gz=True):
    hashes = hashes or {k: f"h-{k}" for k in parts}
    doc = {"keys": list(keys if keys is not None else parts),
           "parts": {k: {"hash": hashes[k], "part": v} for k, v in parts.items()}}
    raw = json.dumps(doc).encode()
    headers = {**relay, "Content-Type": "application/json"}
    if gz:
        raw, headers["Content-Encoding"] = gzip.compress(raw), "gzip"
    return client.put("/v1/daemons/loom/parts", content=raw, headers=headers)


def test_pushed_parts_read_back_for_their_account(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    r = _push(client, relay)
    assert r.status_code == 200, r.text
    assert r.json()["hashes"] == {"index": "h-index", "thread/web-main": "h-thread/web-main", "beads": "h-beads"}

    _signed_in(client, session)
    index = client.get("/v1/loom/index")
    assert index.status_code == 200 and index.json() == PARTS["index"]
    assert index.headers["etag"] == '"h-index"'
    assert client.get("/v1/loom/index", headers={"If-None-Match": '"h-index"'}).status_code == 304
    assert client.get("/v1/loom/beads").json() == {"items": []}
    assert client.get("/v1/loom/beads", params={"since": "b0"}).json() == {"items": []}
    thread = client.get("/v1/loom/thread/web-main").json()
    assert [row["id"] for row in thread["letters"]] == [row["id"] for row in LETTERS]
    older = client.get("/v1/loom/thread/web-main", params={"before": "letter:3"}).json()
    assert [row["id"] for row in older["letters"]] == ["letter:0", "letter:1", "letter:2"]
    assert client.get("/v1/loom/thread/nope").status_code == 404


def test_beads_since_reads_the_index_delta(client):
    """GET /v1/loom/beads?since=<hash> is the index's last patch, so a letter does not refetch the part."""
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    delta = {"since": "b0", "hash": "b1", "set": {"letter:new": [None, "person", "p-ada", "t", "hi"]}, "drop": []}
    parts = {
        "index": {"v": 1, "threads": [], "parts": {"beads": "b1"}, "beads_delta": delta},
        "beads": {"letter:old": [None, "person", "p-ada", "t", "old"], "letter:new": delta["set"]["letter:new"]},
    }
    assert _push(client, relay, parts=parts, hashes={"index": "h-index", "beads": "b1"}).status_code == 200
    _signed_in(client, session)
    assert client.get("/v1/loom/beads", params={"since": "b0"}).json() == delta
    assert client.get("/v1/loom/beads", params={"since": "b1"}).json() == {
        "since": "b1", "hash": "b1", "set": {}, "drop": [],
    }


def test_beads_since_composes_two_index_deltas(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    a = [None, "person", "p-ada", "t", "one"]
    b = [None, "person", "p-ada", "t", "two"]
    d0 = {"since": "b0", "hash": "b1", "set": {"letter:a": a}, "drop": []}
    d1 = {"since": "b1", "hash": "b2", "set": {"letter:b": b}, "drop": []}
    parts = {
        "index": {"v": 1, "threads": [], "parts": {"beads": "b2"},
                  "beads_delta": d1, "beads_deltas": {"b0": d0, "b1": d1}},
        "beads": {"letter:a": a, "letter:b": b},
    }
    assert _push(client, relay, parts=parts, hashes={"index": "h-index", "beads": "b2"}).status_code == 200
    _signed_in(client, session)
    got = client.get("/v1/loom/beads", params={"since": "b0"}).json()
    assert got["hash"] == "b2" and got["set"] == {"letter:a": a, "letter:b": b}


def test_a_second_account_sees_none_of_the_parts(client):
    headers, _ = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    other_headers, other_session = _account(client, login="mallory")
    # The other account has a loom of its own; arseni's pushes last, so the
    # newest index on the cloud is not theirs.
    other_relay = _relay_token(client, other_headers, _repo(client, other_headers, name="hers"))
    mine = {"index": {"v": 1, "threads": [], "parts": {}}}
    assert _push(client, other_relay, parts=mine).status_code == 200
    assert _push(client, relay).status_code == 200

    _signed_in(client, other_session)
    assert client.get("/v1/loom/index").json() == mine["index"]
    assert client.get("/v1/loom/thread/web-main").status_code == 404
    assert client.get("/v1/loom/beads").status_code == 404
    for path in ("/v1/loom/index", "/v1/loom/thread/web-main", "/v1/loom/beads"):
        assert "secret" not in client.get(path).text


def test_signed_out_reads_are_401(client):
    _signed_in(client, None)
    assert client.get("/v1/loom/index").status_code == 401
    assert client.get("/v1/loom/events").status_code == 401


def test_parts_need_a_daemon_token(client):
    headers, session = _account(client)
    _repo(client, headers)
    _signed_in(client, session)
    assert _push(client, {}).status_code in (401, 403)
    assert _push(client, headers).status_code == 403


def test_a_part_that_left_the_keys_leaves_the_store(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert _push(client, relay).status_code == 200
    r = _push(client, relay, parts={}, keys=["index", "beads"])
    assert set(r.json()["hashes"]) == {"index", "beads"}
    _signed_in(client, session)
    assert client.get("/v1/loom/thread/web-main").status_code == 404


def test_consent_off_withholds_and_drops_the_parts(client):
    from brnrd import publish_scope
    from brnrd.models import Repo

    headers, session = _account(client)
    repo_id = _repo(client, headers)
    relay = _relay_token(client, headers, repo_id)
    assert _push(client, relay).status_code == 200
    with client.app.state.SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        publish_scope.purge_removed_scope(db, repo=repo, new_publish_layers="quota")
        repo.publish_layers = "quota"
        db.commit()
    _signed_in(client, session)
    assert client.get("/v1/loom/index").status_code == 404
    _signed_in(client, None)
    assert _push(client, relay).status_code == 451
    _signed_in(client, session)
    assert client.get("/v1/loom/index").status_code == 404


def test_unthreaded_is_a_part_the_cloud_serves(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    rows = [{"wish": "w-x", "line": "loose", "state": "heard", "thread": None}]
    index = {**PARTS["index"], "parts": {"unthreaded": "u"}}
    assert _push(client, relay, parts={"index": index, "unthreaded": rows}).status_code == 200
    _signed_in(client, session)
    assert client.get("/v1/loom/unthreaded").json() == rows


def test_bad_pushes_are_refused(client):
    headers, _ = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert _push(client, relay, parts={"../etc": {}}).status_code == 422
    assert _push(client, relay, keys=["index"]).status_code == 422
    assert _push(client, relay, parts={**PARTS, "view/other": {}}).status_code == 422


def test_a_view_part_is_taken(client):
    """The server-ui design's views: the cloud takes view/<name> and serves it back, as the loopback does."""
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert _push(client, relay, parts={**PARTS, "view/yours": {"view": "yours"}}).status_code == 200
    _signed_in(client, session)
    got = client.get("/v1/loom/view/yours")
    assert got.status_code == 200 and got.json() == {"view": "yours"}
    assert got.headers["etag"] == '"h-view/yours"'
    assert client.get("/v1/loom/view/yours", headers={"If-None-Match": '"h-view/yours"'}).status_code == 304
    assert client.get("/v1/loom/view/work").status_code == 404, "a view the loom has not pushed"
    assert client.get("/v1/loom/view/other").status_code == 404
    assert client.put("/v1/daemons/loom/parts", content=b"not gzip",
                      headers={**relay, "Content-Encoding": "gzip"}).status_code == 400


def test_events_send_the_index_hash(client, monkeypatch):
    from brnrd.routers import loom

    monkeypatch.setattr(loom, "EVENTS_LIFE_S", 0.3)
    monkeypatch.setattr(loom, "EVENTS_POLL_S", 0.05)
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert _push(client, relay).status_code == 200
    _signed_in(client, session)
    r = client.get("/v1/loom/events")
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: index\ndata: h-index\n\n" in r.text


def test_opening_a_tab_clears_its_badge_for_every_screen(client, monkeypatch):
    """Server-ui design §4: POST /v1/loom/seen {view}; counts on the stream, per person (the answer to §7 q1)."""
    from brnrd.routers import loom

    monkeypatch.setattr(loom, "EVENTS_LIFE_S", 0.3)
    monkeypatch.setattr(loom, "EVENTS_POLL_S", 0.05)
    rows = [{"key": f"call:w-{i}:", "kind": "ask", "mark": {"kind": "ask", "state": "open"}, "title": str(i),
             "moved_at": at} for i, at in enumerate(("2020-01-01T00:00:00Z", "2999-01-01T00:00:00Z"))]
    yours = {"view": "yours", "v": 1, "at": "2999-01-01T00:00:00Z", "title": "Yours",
             "sections": [{"id": "asks", "title": "Asks", "rows": rows}]}
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert client.post("/v1/loom/seen", json={"view": "yours"}).status_code == 401
    assert _push(client, relay, parts={**PARTS, "view/yours": yours}).status_code == 200
    _signed_in(client, session)
    r = client.get("/v1/loom/events")
    assert "event: index\ndata: h-index\n\nevent: counts\ndata: {\"yours\":2}\n\n" in r.text
    assert client.post("/v1/loom/seen", json={"view": "other"}).status_code == 400
    got = client.post("/v1/loom/seen", json={"view": "yours"})
    assert got.status_code == 200 and got.json() == {"counts": {"yours": 1}}
    assert 'event: counts\ndata: {"yours":1}' in client.get("/v1/loom/events").text
    assert client.post("/v1/loom/seen", json={"view": "yours"}).json() == {"counts": {"yours": 1}}, "upserts"


def test_a_board_letter_goes_through_the_relay(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    r = client.post("/v1/loom/letters", json={"body": "ship it", "wish": "w-abc123", "verdict": "agree"})
    assert r.status_code == 200, r.text
    assert r.json()["thread"] == "inbox"
    routed = client.post("/v1/loom/letters", json={"body": "write here", "thread": "docs-v2"})
    assert routed.status_code == 200, routed.text
    assert routed.json()["thread"] == "docs-v2"
    _signed_in(client, None)
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay).json()["events"]
    assert events[0]["body"] == "ship it"
    assert events[0]["reply_to"]["wish"] == "w-abc123"
    assert events[1]["reply_to"]["thread"] == "docs-v2"
    _signed_in(client, session)
    assert client.post("/v1/loom/letters", json={"body": "  "}).status_code == 400


def test_a_board_wish_reply_goes_through_the_relay_without_a_verdict(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    body = {"body": "Following up", "wish": "w-abc123", "from_draft": "old-press"}
    for invalid in ({"wish": None, "verdict": "agree"}, {"delivery_id": "wish.result:one"},
                    {"aside": True}, {"aside": True, "verdict": "agree"}):
        assert client.post("/v1/loom/letters", json={**body, **invalid}).status_code == 400
    too_long = client.post("/v1/loom/letters", json={**body, "body": "x" * 20_001})
    assert too_long.status_code == 400
    assert too_long.json()["error"] == "brnrd could not accept this message. Review it and try again."
    invalid_link = client.post("/v1/loom/letters", json={**body, "wish": "invalid"})
    assert invalid_link.status_code == 400
    assert "could not be linked" in invalid_link.json()["error"]
    reply = client.post("/v1/loom/letters", json=body)
    assert reply.status_code == 200, reply.text
    _signed_in(client, None)
    event, = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay).json()["events"]
    assert event["body"] == "Following up"
    assert event["reply_to"]["wish"] == "w-abc123"
    assert "verdict" not in event["reply_to"]


def test_a_repeat_verdict_on_the_same_wish_is_the_same_letter(client):
    """10099: a slow agree pressed three times queued three; a repeat answers the first one's id and queues nothing."""
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    agree = {"body": "agree &w-abc123", "wish": "w-abc123", "verdict": "agree"}
    ids = [client.post("/v1/loom/letters", json=agree).json()["id"] for _ in range(3)]
    assert len(set(ids)) == 1
    other = client.post("/v1/loom/letters", json={**agree, "wish": "w-def456"}).json()["id"]
    correct = client.post("/v1/loom/letters", json={**agree, "verdict": "correct"}).json()["id"]
    assert len({ids[0], other, correct}) == 3
    _signed_in(client, None)
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay).json()["events"]
    assert [(e["reply_to"]["wish"], e["reply_to"]["verdict"]) for e in events] == [
        ("w-abc123", "agree"), ("w-def456", "agree"), ("w-abc123", "correct")]


def test_a_board_letter_id_is_the_tail_of_the_ledger_letter_the_loom_files(client, tmp_path):
    """The cloud's answer to a sent letter names the letter the loom files, so its pending copy resolves by id."""
    import connector_support as relay
    from brr.loom.runtime.home import Home
    from test_loom_relay import FakeClient, kinds

    headers, session = _account(client)
    relay_headers = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    sent = client.post("/v1/loom/letters", json={"body": "look"}).json()
    _signed_in(client, None)
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay_headers).json()["events"]
    home = Home(tmp_path, install="aaaa")
    home.thread_dir("inbox").mkdir(parents=True)
    (home.thread_dir("inbox") / "README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    relay.pull_once(home, FakeClient(events, cursor=1), 0)
    letter, = kinds(home, "letter")
    assert sent["id"] != letter.data["id"] and letter.data["id"].endswith(":" + sent["id"])


def test_a_file_attached_on_brnrd_dev_reaches_the_loom_as_the_letters_blob(client, tmp_path):
    """POST /v1/loom/files, then a letter naming it: the event carries a web pointer, the daemon's attachment route
    serves the same bytes to the relay (and to no other account), and the loom files them as the letter's blob with
    the attachment line a Telegram picture gets. Nothing is written to the database but the pointer."""
    import hashlib
    import connector_support as relay
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.port import letter_attachments
    from brr.loom.runtime.ledger import read_facts
    from test_loom_relay import FakeClient, kinds
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    # A 4x3 PNG, as a phone's screenshot is one.
    shot = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 3, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\x00" + b"\x00\xff\x00" * 4) * 3)) + chunk(b"IEND", b""))
    headers, session = _account(client)
    relay_headers = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, None)
    assert client.post("/v1/loom/files", content=shot).status_code == 401
    _signed_in(client, session)
    assert client.post("/v1/loom/files", content=b"").status_code == 400
    big = client.post("/v1/loom/files", content=b"\0" * ((10 << 20) + 1), headers={"Content-Type": "image/png"})
    assert big.status_code == 413 and "at most 10 MB" in big.json()["error"]
    gone = client.post("/v1/loom/letters", json={"body": "see", "files": ["x" * 32]})
    assert gone.status_code == 410 and "attach it again" in gone.json()["error"]
    asked = client.post("/v1/loom/letters", json={"body": "", "files": ["x" * 32], "wish": "w-abc123",
                                                   "ask_action": "later", "ask_request": "2026-12-09"})
    assert asked.status_code == 400 and "carries no file" in asked.json()["error"]

    put = client.post("/v1/loom/files", params={"name": "../IMG_0001.PNG"}, content=shot,
                      headers={"Content-Type": "application/octet-stream"})
    assert put.status_code == 200, put.text
    held = put.json()
    assert (held["name"], held["mime"], held["size"]) == ("IMG_0001.PNG", "image/png", len(shot))
    sent = client.post("/v1/loom/letters", json={"body": "", "files": [held["file"]]})
    assert sent.status_code == 200, sent.text
    _signed_in(client, None)

    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay_headers).json()["events"]
    event, = events
    pointer, = event["attachments"]
    assert pointer == {"platform": "web", "token": held["file"], "filename": "IMG_0001.PNG",
                       "mime_type": "image/png", "file_size": len(shot), "kind": "photo"}
    route = f"/v1/daemons/events/{event['event_id']}/attachments/0"
    fetched = client.get(route, headers=relay_headers)
    assert fetched.status_code == 200 and fetched.content == shot
    other, other_session = _account(client, login="mallory")
    stranger = _relay_token(client, other, _repo(client, other, name="mallory"))
    assert client.get(route, headers=stranger).status_code == 404
    # Another account's session cannot put Arseni's file on its own letter either.
    _signed_in(client, other_session)
    stolen = client.post("/v1/loom/letters", json={"body": "mine now", "files": [held["file"]]})
    assert stolen.status_code == 410
    _signed_in(client, None)

    class Through(FakeClient):
        """The relay's download, through the server's own route with the daemon's token."""

        def download_attachment(self, ident, index, dest):
            got = client.get(f"/v1/daemons/events/{ident}/attachments/{index}", headers=relay_headers)
            dest.write_bytes(got.content)
            return got.status_code == 200

    home = Home(tmp_path, install="aaaa")
    home.thread_dir("inbox").mkdir(parents=True)
    (home.thread_dir("inbox") / "README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    relay.pull_once(home, Through(events, cursor=1), 0)
    letter, = kinds(home, "letter")
    assert letter.data["id"].endswith(":" + sent.json()["id"])
    sha = hashlib.sha256(shot).hexdigest()
    assert (home.root / "blobs" / sha).read_bytes() == shot
    line, = letter_attachments(home.root, read_facts(home))[letter.id]
    assert line.startswith("attachment: photo (image/png · 4x3 · ") and f"blobs/{sha}.png · part of this letter" in line


def test_the_loom_pusher_lands_only_moved_parts_through_the_cloud(client, monkeypatch, tmp_path):
    """brr's Pusher against this app: the first push lands every part, the next only the moved one."""
    import threading
    from types import SimpleNamespace

    from brr.gates import cloud
    from brr.loom.runtime.board import Pusher

    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    token = relay["Authorization"].split(" ", 1)[1]
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://testserver", "token": token})
    puts = []

    def request(method, url, *, data, headers, timeout):
        puts.append(json.loads(gzip.decompress(data))["parts"])
        _signed_in(client, None)
        return client.request(method, url.removeprefix("http://testserver"), content=data, headers=headers)

    monkeypatch.setattr(cloud._SESSION, "request", request)
    board = SimpleNamespace(parts=dict(PARTS), hashes={k: f"h-{k}" for k in PARTS}, changed=threading.Condition(),
                          home=_gated(tmp_path))
    pusher = Pusher(board)
    pusher.EVERY = 0
    config = SimpleNamespace(relay_state=str(tmp_path))

    pusher.step(config)
    pusher.worker.join(30)
    assert set(puts[0]) == set(PARTS) and list(puts[0])[-1] == "index"
    assert pusher.sent == board.hashes

    moved = dict(PARTS["thread/web-main"], letters=LETTERS[:2])
    board.parts = {**PARTS, "thread/web-main": moved}
    board.hashes = {**board.hashes, "thread/web-main": "h-moved"}
    pusher.step(config)
    pusher.worker.join(30)
    assert set(puts[1]) == {"thread/web-main"}
    pusher.step(config)  # nothing moved: no push
    assert len(puts) == 2 and pusher.failing is None

    _signed_in(client, session)
    got = client.get("/v1/loom/thread/web-main").json()
    assert [row["id"] for row in got["letters"]] == ["letter:0", "letter:1"]


def test_the_loom_pusher_raises_a_refused_push(client, monkeypatch, tmp_path):
    import threading
    from types import SimpleNamespace

    from brr.gates import cloud
    from brr.loom.runtime.board import Pusher

    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://x", "token": "t"})
    monkeypatch.setattr(cloud._SESSION, "request",
                        lambda *a, **k: SimpleNamespace(status_code=403, text="withheld", json=dict))
    # a 403 that is not the consent refusal stays a plain failure
    board = SimpleNamespace(parts={"index": {}}, hashes={"index": "h"}, changed=threading.Condition(),
                          home=_gated(tmp_path))
    pusher = Pusher(board)
    config = SimpleNamespace(relay_state=str(tmp_path))
    try:
        pusher.step(config)  # the worker may already have failed when the step checks
    except RuntimeError:
        pass
    pusher.worker.join(30)
    with pytest.raises(RuntimeError, match="403"):
        pusher.step(config)


def test_the_loom_pusher_names_a_withheld_board(monkeypatch, tmp_path):
    import threading
    from types import SimpleNamespace

    from brr.gates import cloud
    from brr.loom.runtime.board import BoardWithheld, Pusher

    detail = '{"detail":"this repo\'s publish scope withholds the activity lane"}'
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://x", "token": "t"})
    monkeypatch.setattr(cloud._SESSION, "request",
                        lambda *a, **k: SimpleNamespace(status_code=451, text=detail, json=dict))
    board = SimpleNamespace(parts={"index": {}}, hashes={"index": "h"}, changed=threading.Condition(),
                          home=_gated(tmp_path))
    pusher = Pusher(board)
    config = SimpleNamespace(relay_state=str(tmp_path))
    try:
        pusher.step(config)
    except RuntimeError:
        pass
    pusher.worker.join(30)
    with pytest.raises(BoardWithheld, match="said yes"):
        pusher.step(config)


def _loom_without_consent(client):
    """A loom connected as `brnrd account connect` does it: no scope sent, so `none`, and one refused push."""
    headers, session = _account(client)
    repo_id = _repo(client, headers, publish_layers=None)
    relay = _relay_token(client, headers, repo_id)
    assert _push(client, relay).status_code == 451
    return session, relay, repo_id


def test_consent_is_none_without_a_loom_and_401_signed_out(client):
    _, session = _account(client)
    _signed_in(client, None)
    assert client.get("/v1/loom/consent").status_code == 401
    assert client.post("/v1/loom/consent", json={"send": True}).status_code == 401
    _signed_in(client, session)
    assert client.get("/v1/loom/consent").json() == {"state": "none"}
    assert client.post("/v1/loom/consent", json={"send": True}).status_code == 404


def test_a_new_loom_is_asked_and_a_yes_lets_its_board_in(client):
    from brnrd.models import BoardConsent, Repo

    session, relay, repo_id = _loom_without_consent(client)
    # installs before the withheld status read the refusal by its text, so the 451 keeps it
    assert _push(client, relay).json()["detail"] == "this repo's publish scope withholds the activity lane"
    _signed_in(client, session)
    got = client.get("/v1/loom/consent").json()
    assert got["state"] == "ask" and got["repo"] == "Gurio/demo" and got["last_seen_at"]
    assert client.get("/v1/loom/index").status_code == 404
    assert client.post("/v1/loom/consent", json={"send": "yes"}).status_code == 400

    assert client.post("/v1/loom/consent", json={"send": True}).json() == {"state": "granted"}
    assert client.get("/v1/loom/consent").json()["state"] == "granted"
    with client.app.state.SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        assert repo.publish_layers == "activity" and db.get(BoardConsent, repo_id) is not None
    _signed_in(client, None)
    assert _push(client, relay).status_code == 200
    _signed_in(client, session)
    assert client.get("/v1/loom/index").json() == PARTS["index"]


def test_a_no_is_remembered_and_drops_the_copy_but_keeps_other_lanes(client):
    from brnrd.models import Repo

    headers, session = _account(client)
    repo_id = _repo(client, headers, publish_layers="activity,quota,authored")
    relay = _relay_token(client, headers, repo_id)
    assert _push(client, relay).status_code == 200
    _signed_in(client, session)
    assert client.get("/v1/loom/consent").json()["state"] == "granted"

    assert client.post("/v1/loom/consent", json={"send": False}).json() == {"state": "declined"}
    assert client.get("/v1/loom/consent").json()["state"] == "declined"
    assert client.get("/v1/loom/index").status_code == 404
    with client.app.state.SessionLocal() as db:
        assert db.get(Repo, repo_id).publish_layers == "quota,authored"
    _signed_in(client, None)
    assert _push(client, relay).status_code == 451

    _signed_in(client, session)
    client.post("/v1/loom/consent", json={"send": True})
    with client.app.state.SessionLocal() as db:
        assert db.get(Repo, repo_id).publish_layers == "activity,quota,authored"


def test_consent_is_scoped_to_the_signed_in_account(client):
    session, _, _ = _loom_without_consent(client)
    _, other = _account(client, login="sasha")
    _signed_in(client, other)
    assert client.get("/v1/loom/consent").json() == {"state": "none"}
    assert client.post("/v1/loom/consent", json={"send": True}).status_code == 404
    _signed_in(client, session)
    assert client.get("/v1/loom/consent").json()["state"] == "ask"


def test_the_pusher_names_a_withheld_board_until_a_yes_on_brnrd_dev_clears_it(client, monkeypatch, tmp_path):
    """Against the real app: `account connect`'s scope `none` refuses with the withheld status, the pusher raises the
    named condition (the health guard tells it once), and the person's yes lets the next push land and clears it."""
    import threading
    from types import SimpleNamespace

    from brr.gates import cloud
    from brr.loom.runtime.board import BoardWithheld, Pusher

    session, relay, _ = _loom_without_consent(client)
    token = relay["Authorization"].split(" ", 1)[1]
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://testserver", "token": token})

    def request(method, url, *, data, headers, timeout):
        _signed_in(client, None)
        return client.request(method, url.removeprefix("http://testserver"), content=data, headers=headers)

    monkeypatch.setattr(cloud._SESSION, "request", request)
    hashes = {k: f"h-{k}" for k in PARTS}
    pusher = Pusher(SimpleNamespace(parts=dict(PARTS), hashes=hashes, changed=threading.Condition(),
                          home=_gated(tmp_path)))
    pusher._put(tmp_path, dict(PARTS), hashes)  # the worker's body, run here so no thread races the asserts
    assert isinstance(pusher.failing[0], BoardWithheld) and "board withheld" in str(pusher.failing[0])

    _signed_in(client, session)
    assert client.post("/v1/loom/consent", json={"send": True}).status_code == 200
    pusher._put(tmp_path, dict(PARTS), hashes)
    assert pusher.failing is None and pusher.sent == hashes


def test_the_pusher_finds_the_gate_migrate_gates_moved(monkeypatch, tmp_path):
    """A home whose relay_state migrate:gates commented out still pushes, through loom/gates, as the snapshot does:
    the pusher returning on a bare relay_state left brnrd.dev's chat at 10-29 17:09 (self thread web-chat-out)."""
    import threading
    from types import SimpleNamespace

    from brr.gates import cloud
    from brr.loom.runtime.board import Pusher

    _gated(tmp_path / "loom")
    seen = []
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: seen.append(d) or {"brnrd_url": "http://x", "token": "t"})
    monkeypatch.setattr(cloud._SESSION, "request",
                        lambda *a, **k: SimpleNamespace(status_code=200, json=lambda: {"hashes": {"index": "h"}}))
    board = SimpleNamespace(parts={"index": {}}, hashes={"index": "h"}, changed=threading.Condition(),
                            home=SimpleNamespace(root=tmp_path))
    pusher = Pusher(board)
    pusher.step(SimpleNamespace(relay_state=None))
    pusher.worker.join(30)
    assert seen == [tmp_path / "loom"] and pusher.sent == {"index": "h"} and pusher.failing is None

    bare = Pusher(SimpleNamespace(parts={"index": {}}, hashes={"index": "h"}, changed=threading.Condition(),
                                  home=SimpleNamespace(root=tmp_path / "elsewhere")))
    bare.step(SimpleNamespace(relay_state=None))  # no gate anywhere: not connected, nothing to push
    assert bare.worker is None


def test_board_draft_goes_through_the_cloud_relay_without_becoming_a_letter(client, tmp_path):
    import connector_support as relay
    from brr.loom.runtime.drafts import open_drafts
    from brr.loom.runtime.home import Home
    from brr.loom.runtime.ledger import read_facts
    from test_loom_relay import FakeClient

    headers, session = _account(client)
    relay_headers = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    home = Home(tmp_path, install="aaaa")
    home.thread_dir("inbox").mkdir(parents=True)
    (home.thread_dir("inbox") / "README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    person = home.root / "self/people/ada"
    person.mkdir(parents=True)
    draft = {"id": "draft-test", "body": "merge it", "rev": 1}
    assert client.post("/v1/loom/drafts", json={**draft, "rev": 0}).status_code == 400
    assert client.post("/v1/loom/drafts", json=draft).status_code == 200
    path = "/v1/daemons/inbox"
    assert not client.get(path, params={"wait": 0}, headers=relay_headers).json()["events"]
    events = client.get(path, params={"wait": 0, "loom_drafts": True}, headers=relay_headers).json()["events"]
    event, = events
    login = event["reply_to"]["user_id"]
    (person / "channels.toml").write_text(f'channels = ["relay:loom:{login}"]\n')
    relay.pull_once(home, FakeClient(events, cursor=1), 0)
    facts = read_facts(home)
    active, = open_drafts(facts)
    assert active.data["body"] == draft["body"]
    assert not any(f.kind in {"source", "letter"} for f in facts)

    sent = client.post("/v1/loom/letters", json={"body": "merge it", "from_draft": "draft-test"})
    assert sent.status_code == 200, sent.text
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay_headers).json()["events"]
    relay.pull_once(home, FakeClient(events, cursor=2), 1)
    facts = read_facts(home)
    assert not open_drafts(facts)
    letter, = [f for f in facts if f.kind == "letter"]
    assert letter.id.endswith(":" + sent.json()["id"])
    second = {"body": "wait for review", "from_draft": "draft-test"}
    sent_again = client.post("/v1/loom/letters", json=second)
    assert sent_again.status_code == 200
    assert sent_again.json()["id"] != sent.json()["id"]
    assert client.post("/v1/loom/letters", json=second).json() == sent_again.json()
    page = client.get(path, params={"wait": 0, "since": 2}, headers=relay_headers).json()
    relay.pull_once(home, FakeClient(page["events"], cursor=page["cursor"]), 2)
    letters = [f for f in read_facts(home) if f.kind == "letter"]
    assert [f.data["body"] for f in letters] == ["merge it", "wait for review"]
    assert letters[1].id.endswith(":" + sent_again.json()["id"])



def test_draft_events_are_only_visible_to_the_opted_in_relay(client):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    from brnrd import funnel, inbox, limits
    from brnrd.models import Account, Event, Repo
    from brnrd.routers import daemons, dashboard, webhooks

    headers, _ = _account(client, "draft-reader")
    repo_id = _repo(client, headers)
    other_id = _repo(client, headers, "other")
    with client.app.state.SessionLocal() as db:
        repo = db.get(Repo, repo_id)
        principal = SimpleNamespace(account_id=repo.account_id)
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=3)
        started = old - timedelta(days=4)
        db.get(Account, repo.account_id).home_trial_started_at = started.replace(tzinfo=None)

        def day3():
            counts = funnel.build(db, client.app.state.settings, today=now.date())
            return [row["active_day3"] for row in counts["days"] if row["period"] == started.date().isoformat()]
        address = {"platform": "telegram", "chat_id": 42, "media_group_id": "album"}
        draft = inbox.enqueue(db, repo_id=repo_id, source=inbox.LOOM_DRAFT_SOURCE,
                              body="Unsent thought", reply_to=address, created_at=old)
        draft_id = draft.event_id
        assert day3() == [0]
        assert inbox._find_open_media_group(
            db, repo_id=repo_id, media_group_id="album", chat_id=42, now=old) is None
        assert inbox.fetch_since(db, repo_id, 0) == []
        assert daemons._account_event(db, principal, draft_id) is None
        assert daemons._most_recent_reply_to(db, repo.account_id, "telegram") is None
        assert dashboard._outbound_event_views(db, [repo]) == []
        say = {"event": draft_id}
        dashboard._enrich_ask_says({"asks": [{"says": [say]}]}, db, {repo_id})
        assert not say.get("excerpt")
        assert limits._account_event_count(db, repo.account_id, since=old - timedelta(days=1)) == 0
        assert not limits._free_window_full(
            db, repo.account_id, since=old - timedelta(days=1), limit=1, telegram_album=None)
        assert inbox.record_response(
            db, repo_id=repo_id, event_id=draft_id, body_markdown="reply",
            status="done", forwarder=inbox.CapturingForwarder()) is None

        letter = inbox.enqueue(db, repo_id=repo_id, source="telegram", body="Sent letter",
                               reply_to=address, created_at=old)
        assert inbox._find_open_media_group(
            db, repo_id=repo_id, media_group_id="album", chat_id=42, now=old) == letter
        assert inbox.fetch_since(db, repo_id, 0) == [letter]
        assert daemons._account_event(db, principal, letter.event_id) == letter
        assert daemons._most_recent_reply_to(db, repo.account_id, "telegram") == address
        assert len(dashboard._outbound_event_views(db, [repo])) == 1
        assert limits._account_event_count(db, repo.account_id, since=old - timedelta(days=1)) == 1
        assert limits._free_window_full(
            db, repo.account_id, since=old - timedelta(days=1), limit=1, telegram_album=None)
        sent_say = {"event": letter.event_id}
        dashboard._enrich_ask_says({"asks": [{"says": [sent_say]}]}, db, {repo_id})
        assert sent_say["excerpt"] == "Sent letter"
        assert day3() == [1]

        inbox.enqueue(db, repo_id=other_id, source=inbox.LOOM_DRAFT_SOURCE, body="Another draft", created_at=old)
        route = SimpleNamespace(account_id=repo.account_id, repo_id=None)
        assert webhooks._route_target_repo(db, route).id == repo_id

        assert inbox._expire_stale_queued(db, now=now, horizon=timedelta(days=2)) == 1
        assert draft.status == Event.STATUS_QUEUED
        assert letter.status == Event.STATUS_RESPONDED
        draft_seq = draft.seq
        inbox.gc_events(db, now=now, force=True)
        assert db.get(Event, draft_seq) is None


def _aside_home(tmp_path, login):
    from brr.loom.runtime.home import Home
    home = Home(tmp_path, install="aaaa")
    home.thread_dir("inbox").mkdir(parents=True)
    (home.thread_dir("inbox") / "README.md").write_text("---\nid: inbox\nstatus: open\ntense: plan\n---\n# inbox\n")
    person = home.root / "self/people/ada"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text(f'channels = ["relay:loom:{login}"]\n')
    return home


@pytest.mark.parametrize("fuelled", [True, False])
def test_a_held_send_on_brnrd_dev_opens_its_own_thread_through_the_relay(client, tmp_path, monkeypatch, fuelled):
    """The flag rides the POST body, the relay's reply_to and the drop file to the intake: an aside that lost
    it on the way would land in the inbox, the failure the aside exists to remove."""
    import connector_support as relay
    from brr.loom.runtime import adapters
    from brr.loom.runtime.aside import REFUSED
    from brr.loom.runtime.ledger import read_facts
    from test_loom_relay import FakeClient

    def choose(home, **_):
        if not fuelled:
            raise ValueError("send: --spend found no eligible engine")
        return "codex"
    monkeypatch.setattr(adapters, "spend_choice", choose)
    headers, session = _account(client)
    relay_headers = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    assert client.post("/v1/loom/letters", json={"body": "x", "aside": True, "wish": "w-abc123",
                                                 "verdict": "agree"}).status_code == 400
    sent = client.post("/v1/loom/letters", json={"body": "Draft the launch post for Friday", "aside": True})
    assert sent.status_code == 200, sent.text
    assert sent.json()["aside"] is True
    _signed_in(client, None)
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay_headers).json()["events"]
    event, = events
    assert event["reply_to"]["aside"] is True
    home = _aside_home(tmp_path, event["reply_to"]["user_id"])
    relay.pull_once(home, FakeClient(events, cursor=1), 0)

    facts = read_facts(home)
    letter, = [f for f in facts if f.kind == "letter" and f.data.get("from") == "person:ada"]
    assert letter.id.endswith(":" + sent.json()["id"])
    notice, = [f for f in facts if f.kind == "letter" and f.data.get("from") == "loom"]
    assert notice.data["to"] == "thread:inbox" and notice.data["notice"] is True
    first = notice.data["body"].splitlines()[0]
    if fuelled:
        assert letter.data["to"] == "thread:draft-the-launch-post"
        readme = (home.thread_dir("draft-the-launch-post") / "README.md").read_text()
        assert "opened-by: person:ada\n" in readme
        assert (home.thread_dir("draft-the-launch-post") / "seat").read_text() == "body: codex\n"
        assert first == "aside draft-the-launch-post opened by person:ada: Draft the launch post for Friday"
    else:
        # Too late to refuse to the composer: it lands in the inbox, and the inbox is told why.
        assert letter.data["to"] == "thread:inbox"
        assert not home.thread_dir("draft-the-launch-post").exists()
        assert first == f"aside refused for {letter.id} from person:ada: {REFUSED}; it landed here"


@pytest.mark.parametrize("action", ["your-call", "later", "reopen"])
def test_a_phone_ask_action_reaches_the_ledger_through_the_cloud_relay(client, tmp_path, action):
    import connector_support as relay
    from brr.daemon2.facts import Fact
    from brr.loom.runtime.ledger import append, read_facts
    from brr.loom.runtime.wishes import wishes
    from test_loom_relay import FakeClient

    headers, session = _account(client)
    relay_headers = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    payload = {"body": "Please make a decision about this ask.", "thread": "inbox",
               "wish": "w-abc123", "ask_action": action, "ask_request": "same-request"}
    close = "wish.verdict:same-request"
    for invalid in ({"wish": None}, {"verdict": "agree"}, {"aside": True}, {"ask_request": None}):
        assert client.post("/v1/loom/letters", json=payload | invalid).status_code == 400
    sent = client.post("/v1/loom/letters", json=payload)
    again = client.post("/v1/loom/letters", json=payload)
    assert sent.status_code == again.status_code == 200
    assert sent.json()["id"] == again.json()["id"]

    _signed_in(client, None)
    events = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay_headers).json()["events"]
    assert events
    assert all(e["reply_to"]["ask_action"] == action and "verdict" not in e["reply_to"] for e in events)
    home = _aside_home(tmp_path, events[0]["reply_to"]["user_id"])
    readme = home.thread_dir("inbox") / "README.md"
    readme.write_text(readme.read_text().replace("status: open\n", "status: open\nopened-by: person:ada\n"))
    append(home, Fact(kind="wish", by="strand:s-aaaa-test", id=payload["wish"], data={
        "wish": payload["wish"], "from": "resident", "thread": "inbox", "line": "Pick an approach?",
        "parent": "w-parent", "says": [],
    }))
    if action == "reopen":
        append(home, Fact(kind="wish.verdict", by="strand:s-aaaa-test", id=close,
                          data={"wish": payload["wish"], "as": "accepted",
                                "evidence": "implied", "ref": "Checked the result"}))
    relay.pull_once(home, FakeClient(events, cursor=len(events)), 0)
    facts = read_facts(home)
    [source] = [f for f in facts if f.kind == "source"]
    assert source.id.endswith(":" + sent.json()["id"])
    assert source.data["ask_action"] == action and source.data["text"] == payload["body"]
    ask = wishes(facts)[payload["wish"]]
    if action == "reopen":
        assert ask.open and ask.verdict is None
        [reopened] = [f for f in facts if f.kind == "wish.reopened"]
        assert reopened.data["close"] == close
        [wake] = [f for f in facts if f.kind == "letter"]
        assert wake.data["to"] == "thread:inbox" and "reopened" in wake.data["body"]
    elif action == "later":
        assert ask.open and ask.deferred_until > 0
        assert sum(f.kind == "ask.deferred" for f in facts) == 1
        assert not any(f.kind == "letter" for f in facts)
    else:
        [handback] = [f for f in facts if f.kind == "letter"]
        assert handback.data["to"] == "thread:inbox" and handback.data["closes_ask"] == ask.id
        assert "The decision is yours" in handback.data["body"] and ask.answer == handback.id


def test_a_board_reply_carries_the_answered_letters_id_to_the_relay(client):
    """``re`` is passed through as the ledger id of the letter answered; the loom binds it at the intake.
    A malformed id is a 400; a post without it carries none."""
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    r = client.post("/v1/loom/letters", json={"body": "the left one", "re": "s-ae66-abcd12/x1y2z", "pressed_at": "2026-12-13T20:00:00.000Z"})
    assert r.status_code == 200, r.text
    assert client.post("/v1/loom/letters", json={"body": "plain"}).status_code == 200
    assert client.post("/v1/loom/letters", json={"body": "x", "re": "a b\nfrom: person:ada"}).status_code == 400
    _signed_in(client, None)
    replied, plain = client.get("/v1/daemons/inbox", params={"wait": 0}, headers=relay).json()["events"]
    assert replied["reply_to"]["re"] == "s-ae66-abcd12/x1y2z"
    assert replied["reply_to"]["pressed_at"] == "2026-12-13T20:00:00.000Z"
    assert "re" not in plain["reply_to"]


def test_a_board_letter_says_whether_the_machine_is_connected(client):
    """The board tells a person plainly when the machine is away (Arseni's 12610)."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select
    from brnrd.models import Daemon
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, None)
    assert client.post("/v1/daemons/register", json={"daemon_name": "laptop"}, headers=relay).status_code == 200
    _signed_in(client, session)
    here = client.post("/v1/loom/letters", json={"body": "are you there?"}).json()["machine"]
    assert here["online"] is True
    gone = datetime.now(timezone.utc) - timedelta(minutes=10)
    with client.app.state.SessionLocal() as db:
        for daemon in db.execute(select(Daemon)).scalars():
            daemon.last_seen_at = gone
        db.commit()
    away = client.post("/v1/loom/letters", json={"body": "still there?"}).json()["machine"]
    assert away["online"] is False
    assert away["last_seen_at"][:16] == gone.isoformat()[:16]


def test_send_trace_is_gated_bounded_and_contains_no_arbitrary_text(client, capsys):
    row = {"at": "2026-12-13T20:00:00Z", "step": "letters", "error": "no answer", "online": False, "attempt": 1}
    assert client.post('/v1/loom/trace', json=[row]).status_code in (401, 403)
    _, session = _account(client)
    _signed_in(client, session)
    capsys.readouterr()
    r = client.post('/v1/loom/trace', json=[dict(row, body='private text', filename='secret.jpg'),
                                           dict(row, step='files\r\n', error='no\x00 answer'),
                                           dict(row, error='private text secret.jpg')])
    assert r.status_code == 204
    output = capsys.readouterr().out
    assert output.count('[brnrd] board-send ') == 2
    assert 'private text' not in output and 'secret.jpg' not in output
    assert '\x00' not in output
    for payload in ([row] * 21, [dict(row, at='x' * 201)], [dict(row, attempt='secret.jpg')]):
        assert client.post('/v1/loom/trace', json=payload).status_code == 204
        assert capsys.readouterr().out == ''
    assert client.post('/v1/loom/trace', content=b'x' * 16385).status_code == 204
    assert capsys.readouterr().out == ''
    assert client.post('/v1/loom/trace', content=b'[' * 2000 + b'0' + b']' * 2000).status_code == 204
    assert capsys.readouterr().out == ''


def test_outbox_owner_and_send_are_scoped_to_the_current_session(client):
    _, session = _account(client)
    _signed_in(client, session)
    r = client.get('/v1/loom/send-owner')
    assert r.status_code == 200 and r.json()['owner']
    assert r.headers['cache-control'] == 'no-store'
    owner = r.json()['owner']
    assert client.post('/v1/loom/letters', headers={'X-Outbox-Account': owner + '-other'},
                       json={'body': 'must not land'}).status_code == 409
    assert client.post('/v1/loom/files?name=test.txt', headers={'X-Outbox-Account': owner + '-other',
                       'Content-Type': 'text/plain'}, content=b'must not upload').status_code == 409


def test_press_time_header_reaches_the_relay_without_changing_letter_json(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    _signed_in(client, session)
    pressed = '2026-12-13T20:00:00.000Z'
    reply = client.post('/v1/loom/letters', headers={'X-Pressed-At': pressed},
                        json={'body': 'header metadata', 'from_draft': 'header-test'})
    assert reply.status_code == 200, reply.text
    _signed_in(client, None)
    event = client.get('/v1/daemons/inbox', params={'wait': 0}, headers=relay).json()['events'][0]
    assert event['body'] == 'header metadata'
    assert event['reply_to']['pressed_at'] == pressed


def test_desk_checks_the_destination_and_carries_context_on_drafts_and_letters(client):
    headers, session = _account(client)
    relay = _relay_token(client, headers, _repo(client, headers))
    assert _push(client, relay).status_code == 200
    _signed_in(client, session)
    desk = {"about": {"thread": "web-main", "kind": "result", "id": "wish.result:a", "label": "Guide"}}
    payload = {"thread": "web-main", "desk": desk, "body": "What changed?"}
    post = "/v1/loom/letters"
    assert client.post(post, json={**payload, "thread": "gone"}).status_code == 409
    assert client.post(post, json={**payload, "desk": {"verdict": "agree"}}).status_code == 400
    assert client.post("/v1/loom/drafts", json={**payload, "id": "check", "rev": 1}).status_code == 200
    assert client.post(post, json={**payload, "from_draft": "check"}).status_code == 200
    assert client.post(post, json={"body": "About the guide", "desk": desk}).status_code == 200
    events = client.get("/v1/daemons/inbox", params={"wait": 0, "loom_drafts": True}, headers=relay).json()["events"]
    assert sorted(e["reply_to"]["thread"] for e in events) == ["inbox", "web-main", "web-main"]
    for event in events:
        origin = event["reply_to"]
        assert origin["desk"] == desk
        assert not {"verdict", "wish", "re"}.intersection(origin)
