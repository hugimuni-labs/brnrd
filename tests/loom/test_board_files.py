"""The parts worker sends conversation images without pacing the board."""
import hashlib
import threading
from types import SimpleNamespace

import pytest

from brr.gates import cloud
from brr.loom.runtime.board import Pusher


@pytest.mark.parametrize("held,status", [(False, 200), (True, 200), (False, 500)])
def test_picture_push_worker(tmp_path, monkeypatch, held, status):
    raw = b"\x89PNG\r\n\x1a\nphoto"
    sha = hashlib.sha256(raw).hexdigest()
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / sha).write_bytes(raw)
    (tmp_path / "gates").mkdir()
    (tmp_path / "gates" / "cloud.json").write_text('{"brnrd_url":"http://cloud","token":"secret"}')
    state = {"brnrd_url": "http://cloud", "token": "secret"}
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda _: state)
    rows = [{"at": "2026-12-10T00:00:00Z", "blobs": [
        {"sha": "f" * 64, "mime": "application/pdf", "size": 1},
        {"sha": sha, "mime": "image/png", "size": len(raw)},
    ]}]
    parts = SimpleNamespace(home=SimpleNamespace(root=tmp_path), parts={"conversation/0": rows},
                            hashes={"conversation/0": "h1"}, changed=threading.Condition())
    calls, logs = [], []
    parts.log = lambda home, message: logs.append(message)
    caller = threading.get_ident()

    def send(method, url, **kwargs):
        assert threading.get_ident() != caller
        assert kwargs["headers"]["Authorization"] == "Bearer secret"
        if url.endswith("/parts"):
            return SimpleNamespace(status_code=200, json=lambda: {"hashes": parts.hashes})
        calls.append(method)
        assert url.endswith("/files/" + sha)
        if method == "PUT":
            assert kwargs["data"] == raw
        return SimpleNamespace(status_code=(200 if held else 404) if method == "HEAD" else status)

    monkeypatch.setattr(cloud, "_send", send)
    pusher = Pusher(parts)
    pusher.EVERY = 0
    config = SimpleNamespace(relay_state=str(tmp_path))
    pusher.step(config)
    pusher.worker.join(5)
    assert not pusher.worker.is_alive()
    expected = ["HEAD"] if held else ["HEAD", "PUT"]
    assert calls == expected
    assert pusher.failing is None
    parts.hashes = {"conversation/0": "h2"}
    pusher.step(config)
    pusher.worker.join(5)
    assert calls == expected * (2 if status == 500 else 1)
    assert len(logs) == (1 if status == 500 else 0)
    assert pusher.failing is None


def test_newest_twenty_then_continue_without_parts_moving(tmp_path, monkeypatch):
    (tmp_path / "gates").mkdir()
    (tmp_path / "gates" / "cloud.json").write_text('{"brnrd_url":"http://cloud","token":"secret"}')
    (tmp_path / "blobs").mkdir()
    rows = []
    for n in range(23):
        sha = f"{n:064x}"
        (tmp_path / "blobs" / sha).write_bytes(b"picture")
        rows.append({"at": f"2026-12-10T00:00:{n:02d}Z", "blobs": [{"sha": sha, "mime": "image/png"}]})
    parts = SimpleNamespace(home=SimpleNamespace(root=tmp_path), parts={"conversation/0": rows},
                            hashes={"conversation/0": "h"}, changed=threading.Condition())
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda _: {"brnrd_url": "http://cloud", "token": "t"})
    uploads = []

    def send(method, url, **kwargs):
        if url.endswith("/parts"):
            return SimpleNamespace(status_code=200, json=lambda: {"hashes": parts.hashes})
        if method == "PUT":
            uploads.append(url.rsplit("/", 1)[-1])
        return SimpleNamespace(status_code=404 if method == "HEAD" else 200)

    monkeypatch.setattr(cloud, "_send", send)
    pusher = Pusher(parts)
    pusher.EVERY = 0
    config = SimpleNamespace(relay_state=str(tmp_path))
    pusher.step(config)
    pusher.worker.join(5)
    assert uploads == [f"{n:064x}" for n in range(22, 2, -1)]
    pusher.step(config)
    pusher.worker.join(5)
    assert uploads == [f"{n:064x}" for n in range(22, -1, -1)]


@pytest.mark.parametrize("failure", ["missing", 413, 422, 415])
def test_a_permanent_picture_failure_does_not_block_the_next(tmp_path, monkeypatch, failure):
    root = tmp_path
    (root / "blobs").mkdir()
    bad, good = "a" * 64, "b" * 64
    (root / "blobs" / good).write_bytes(b"picture")
    if failure != "missing":
        (root / "blobs" / bad).write_bytes(b"bad picture")
    rows = [{"at": str(n), "blobs": [{"sha": sha, "mime": "image/png"}]} for n, sha in [(2, bad), (1, good)]]
    logs, uploads = [], []
    parts = SimpleNamespace(home=SimpleNamespace(root=root), log=lambda home, message: logs.append(message))
    pusher = Pusher(parts)

    def send(method, url, **kwargs):
        sha = url.rsplit("/", 1)[-1]
        if method == "PUT":
            uploads.append(sha)
        return SimpleNamespace(status_code=404 if method == "HEAD" else failure if sha == bad else 200)

    monkeypatch.setattr(cloud, "_send", send)
    state = {"brnrd_url": "http://cloud", "token": "t"}
    held = {"conversation/0": rows}
    pusher._sync_files(state, held)
    assert good in pusher.files_sent
    assert bad in pusher.files_skipped
    assert not pusher.files_pending
    assert len(logs) == 1
    before = list(uploads)
    pusher._sync_files(state, held)
    assert uploads == before and len(logs) == 1


def test_only_the_newest_300_distinct_images_are_uploaded(tmp_path, monkeypatch):
    (tmp_path / "blobs").mkdir()
    rows = []
    for n in range(305):
        sha = f"{n:064x}"
        (tmp_path / "blobs" / sha).write_bytes(b"picture")
        rows.append({"at": f"{n:04d}", "blobs": [{"sha": sha, "mime": "image/png"}]})
    # A repeated reference must not spend another place in the cap.
    rows.append(rows[-1])
    pusher = Pusher(SimpleNamespace(home=SimpleNamespace(root=tmp_path)))
    uploads = []

    def send(method, url, **kwargs):
        if method == "PUT":
            uploads.append(url.rsplit("/", 1)[-1])
        return SimpleNamespace(status_code=404 if method == "HEAD" else 200)

    monkeypatch.setattr(cloud, "_send", send)
    for _ in range(16):
        pusher._sync_files({"brnrd_url": "http://cloud", "token": "t"}, {"conversation/0": rows})
    assert uploads == [f"{n:064x}" for n in range(304, 4, -1)]
    assert not pusher.files_pending
