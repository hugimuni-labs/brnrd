"""A refused parts batch does not stop the next, and a thread push keeps a bounded history."""

import gzip
import json
import threading
from types import SimpleNamespace

from brr.loom.runtime.board import BoardWithheld, PARTS_CAP, PUSH_HISTORY, Pusher


def _board(tmp_path, held, notes):
    return SimpleNamespace(
        parts=held, hashes={k: f"h-{k}" for k in held}, changed=threading.Condition(),
        home=SimpleNamespace(root=tmp_path), log=lambda home, msg: notes.append(msg))


def _cloud(monkeypatch, refuse):
    """A cloud that 413s a batch whose parts intersect ``refuse``, and remembers what landed."""
    from brr.gates import cloud
    landed = {}
    sent = []

    def send(method, url, **kwargs):
        doc = json.loads(gzip.decompress(kwargs["data"]))
        keys = list(doc["parts"])
        sent.append(keys)
        if refuse & set(keys):
            return SimpleNamespace(status_code=413, text='{"detail":"loom parts push exceeds 4 MB"}', json=dict)
        landed.update({k: doc["parts"][k]["hash"] for k in keys})
        return SimpleNamespace(status_code=200, json=lambda: {"hashes": dict(landed)})

    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://x", "token": "t"})
    monkeypatch.setattr(cloud, "_send", send)
    return sent, landed


def test_a_413_on_one_batch_still_sends_the_next(monkeypatch, tmp_path):
    notes = []
    held = {
        "thread/bad": {"id": "bad", "count": 1, "letters": [{"id": "a"}]},
        "thread/ok": {"id": "ok", "count": 1, "letters": [{"id": "b"}]},
        "index": {"v": 1},
    }
    sent, landed = _cloud(monkeypatch, {"thread/bad"})
    pusher = Pusher(_board(tmp_path, held, notes))
    pusher.BATCH = 1
    pusher._put(tmp_path, held, {k: f"h-{k}" for k in held}, sync_pages=False)
    assert ["thread/bad"] in sent and ["thread/ok"] in sent
    assert sent.index(["thread/ok"]) > sent.index(["thread/bad"])
    assert "thread/ok" in landed and "thread/bad" not in landed
    assert pusher.failing is None
    assert any(n.startswith("parts withheld thread/bad") for n in notes)
    notes.clear()
    sent.clear()
    pusher._put(tmp_path, held, {k: f"h-{k}" for k in held}, sync_pages=False)
    assert sent == [] and notes == [] and pusher.over.get("thread/bad") == "h-thread/bad"


def test_ten_thousand_letters_push_a_part_under_the_cap(monkeypatch, tmp_path):
    letters = [{"id": f"letter:{i}", "at": f"{i:05d}", "body": "x" * 40} for i in range(10_000)]
    tools = {"s-1": [{"at": str(i), "tool": "read"} for i in range(PUSH_HISTORY + 80)]}
    held = {
        "thread/inbox": {"id": "inbox", "count": len(letters), "letters": letters, "tools": tools},
        "index": {"v": 1},
    }
    sent, landed = _cloud(monkeypatch, set())
    notes = []
    pusher = Pusher(_board(tmp_path, held, notes))
    pusher._put(tmp_path, held, {k: f"h-{k}" for k in held}, sync_pages=False)
    assert len(sent) == 1 and len(sent[0]) == 2
    raw = pusher.batches(held, {k: f"h2-{k}" for k in held})
    assert raw and all(len(b) < PARTS_CAP for b in raw)
    doc = json.loads(gzip.decompress(raw[0]))
    part = doc["parts"]["thread/inbox"]["part"]
    assert len(part["letters"]) == PUSH_HISTORY
    assert part["letters"][0]["id"] == "letter:9500"
    assert part["letters"][-1]["id"] == "letter:9999"
    assert part["count"] == 10_000
    assert len(part["tools"]["s-1"]) == PUSH_HISTORY
    assert len(held["thread/inbox"]["letters"]) == 10_000
    assert "thread/inbox" in landed and notes == []


def test_a_part_over_the_cap_is_named_once_and_not_sent(monkeypatch, tmp_path):
    real = Pusher._wrapped

    def wrapped(self, keys, batch):
        raw = real(self, keys, batch)
        if set(batch) == {"thread/fat"}:
            return raw + b"\x00" * (PARTS_CAP + 1)
        return raw

    monkeypatch.setattr(Pusher, "_wrapped", wrapped)
    notes = []
    held = {
        "thread/fat": {"id": "fat", "letters": [{"id": "n", "body": "y"}]},
        "thread/ok": {"id": "ok", "letters": [{"id": "b"}]},
        "index": {"v": 1},
    }
    sent, _landed = _cloud(monkeypatch, set())
    pusher = Pusher(_board(tmp_path, held, notes))
    hashes = {k: f"h-{k}" for k in held}
    pusher._put(tmp_path, held, hashes, sync_pages=False)
    assert all("thread/fat" not in keys for keys in sent)
    assert any("thread/ok" in keys for keys in sent)
    assert sum(n.startswith("parts withheld thread/fat") for n in notes) == 1
    notes.clear()
    sent.clear()
    pusher._put(tmp_path, held, hashes, sync_pages=False)
    assert sent == [] and notes == []


def test_a_451_on_the_first_batch_sends_no_second_and_ends_withheld(monkeypatch, tmp_path):
    from brr.gates import cloud
    sent = []

    def send(method, url, **kwargs):
        doc = json.loads(gzip.decompress(kwargs["data"]))
        sent.append(list(doc["parts"]))
        return SimpleNamespace(
            status_code=451,
            text='{"detail":"this repo\'s publish scope withholds the activity lane"}',
            json=dict)

    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda d: {"brnrd_url": "http://x", "token": "t"})
    monkeypatch.setattr(cloud, "_send", send)
    held = {
        "thread/a": {"id": "a", "letters": [{"id": "a"}]},
        "thread/b": {"id": "b", "letters": [{"id": "b"}]},
    }
    pusher = Pusher(_board(tmp_path, held, []))
    pusher.BATCH = 1
    pusher._put(tmp_path, held, {k: f"h-{k}" for k in held}, sync_pages=False)
    assert len(sent) == 1
    assert isinstance(pusher.failing[0], BoardWithheld)
