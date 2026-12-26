"""A chat picture on brnrd.dev comes live from the person's loom (``brnrd.file_proxy``), and is never stored."""

from __future__ import annotations

import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from brnrd import file_proxy  # noqa: E402
from brnrd.models import Base  # noqa: E402
from test_brnrd_loom import _account, _relay_token, _repo, _signed_in, client  # noqa: E402,F401

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
SHA = hashlib.sha256(PNG).hexdigest()


def _browser_get(client, sha, out):
    out.append(client.get(f"/v1/loom/file/{sha}"))


def _wanted(client, relay, expect):
    """Long-poll as the loom until ``expect`` is wanted (the browser's thread may not have asked yet)."""
    for _ in range(20):
        shas = client.get("/v1/daemons/loom/files/wanted", params={"wait": 1}, headers=relay).json()["shas"]
        if expect in shas:
            return shas
    raise AssertionError(f"{expect} never wanted")


@pytest.mark.parametrize("raw,mime", [(PNG, "image/png"), (b"%PDF-1.7 report", "application/octet-stream")])
def test_the_browser_gets_the_picture_from_the_loom_and_nothing_is_stored(client, monkeypatch, raw, mime):
    PNG, SHA = raw, hashlib.sha256(raw).hexdigest()
    monkeypatch.setattr(file_proxy, "WAIT_S", 10.0)
    with client:
        headers, session = _account(client)
        relay = _relay_token(client, headers, _repo(client, headers))
        _signed_in(client, session)
        got: list = []
        browser = threading.Thread(target=_browser_get, args=(client, SHA, got))
        browser.start()
        assert _wanted(client, relay, SHA) == [SHA]
        answer = client.put(f"/v1/daemons/loom/files/{SHA}", content=PNG, headers=relay)
        browser.join(15)
        assert answer.status_code == 200, answer.text
        assert got[0].status_code == 200 and got[0].content == PNG
        assert got[0].headers["content-type"] == mime
        assert "immutable" in got[0].headers["cache-control"]
        # A reload within KEEP_S is served from RAM: the loom is not asked again.
        assert client.get(f"/v1/loom/file/{SHA}").content == PNG
        assert client.get("/v1/daemons/loom/files/wanted", params={"wait": 0}, headers=relay).json() == {"shas": []}
        # No table holds picture bytes.
        assert not [t for t in Base.metadata.tables if "file" in t]


def test_a_loom_without_the_picture_ends_the_wait_and_an_offline_loom_times_out(client, monkeypatch):
    monkeypatch.setattr(file_proxy, "WAIT_S", 10.0)
    with client:
        headers, session = _account(client)
        relay = _relay_token(client, headers, _repo(client, headers))
        _signed_in(client, session)
        got: list = []
        browser = threading.Thread(target=_browser_get, args=(client, SHA, got))
        browser.start()
        _wanted(client, relay, SHA)
        assert client.delete(f"/v1/daemons/loom/files/{SHA}", headers=relay).status_code == 200
        browser.join(15)
        assert got[0].status_code == 404 and got[0].headers["cache-control"] == "no-store"

        monkeypatch.setattr(file_proxy, "WAIT_S", 0.2)
        assert client.get(f"/v1/loom/file/{'b' * 64}").status_code == 404


def test_only_matching_bytes_are_taken_and_active_documents_download(client):
    with client:
        headers, session = _account(client)
        relay = _relay_token(client, headers, _repo(client, headers))
        _signed_in(client, session)
        html = b"<html><script>alert(1)</script></html>"
        assert client.put(f"/v1/daemons/loom/files/{SHA}", content=html, headers=relay).status_code == 422
        sha = hashlib.sha256(html).hexdigest()
        assert client.put(f"/v1/daemons/loom/files/{sha}", content=html, headers=relay).status_code == 204
        downloaded = client.get(f"/v1/loom/file/{sha}", params={"name": 'report.html\r\nX-Evil: yes'})
        assert downloaded.content == html
        assert downloaded.headers["content-type"] == "application/octet-stream"
        assert downloaded.headers["content-disposition"].startswith("attachment; filename*=UTF-8''report.html%0D%0A")
        assert "x-evil" not in downloaded.headers
        assert downloaded.headers["content-security-policy"] == "sandbox"
        svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
        assert client.put(f"/v1/daemons/loom/files/{hashlib.sha256(svg).hexdigest()}", content=svg,
                          headers=relay).status_code == 204
        assert client.put("/v1/daemons/loom/files/..%2Fx", content=PNG, headers=relay).status_code == 404
        assert client.get("/v1/daemons/loom/files/wanted", params={"wait": 0}).status_code in (401, 403)


def test_another_accounts_loom_cannot_answer_and_signed_out_is_401(client, monkeypatch):
    monkeypatch.setattr(file_proxy, "WAIT_S", 1.0)
    with client:
        headers, session = _account(client)
        _relay_token(client, headers, _repo(client, headers))
        other_headers, _ = _account(client, "mallory")
        other = _relay_token(client, other_headers, _repo(client, other_headers, "other"))
        _signed_in(client, session)
        got: list = []
        browser = threading.Thread(target=_browser_get, args=(client, SHA, got))
        browser.start()
        # The other loom sees no want of this account, and its answer lands on its own account only.
        assert client.get("/v1/daemons/loom/files/wanted", params={"wait": 0.3}, headers=other).json() == {"shas": []}
        client.put(f"/v1/daemons/loom/files/{SHA}", content=PNG, headers=other)
        browser.join(30)
        assert got[0].status_code == 404
        _signed_in(client, None)
        assert client.get(f"/v1/loom/file/{SHA}").status_code == 401


def test_the_loom_answers_a_held_picture_and_refuses_any_other_blob(tmp_path, monkeypatch):
    from brr.gates import cloud
    from brr.loom.runtime.board import FileAnswers

    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / SHA).write_bytes(PNG)
    unheld = hashlib.sha256(b"secret").hexdigest()
    (tmp_path / "blobs" / unheld).write_bytes(b"secret")
    monkeypatch.setattr(cloud, "_load_state_from_dir", lambda _: {"brnrd_url": "http://cloud", "token": "t"})
    parts = SimpleNamespace(home=SimpleNamespace(root=tmp_path), changed=threading.Condition(),
                            parts={"conversation/0": [{"id": "l1", "blobs": [{"sha": SHA, "mime": "image/png"}]}]})
    calls = []

    def send(method, url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer t"
        calls.append((method, url.rsplit("/", 1)[-1], kwargs.get("data")))
        if url.endswith("/wanted"):
            return SimpleNamespace(status_code=200, json=lambda: {"shas": [SHA, unheld, "../../x"]})
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(cloud, "_send", send)
    # No board in the cloud yet: nothing is asked.
    assert FileAnswers(parts, tmp_path, ready=lambda: False).once() == FileAnswers.RETRY and calls == []
    assert FileAnswers(parts, lambda: tmp_path, ready=lambda: True).once() == 0.0
    assert calls == [("GET", "wanted", None), ("PUT", SHA, PNG), ("DELETE", unheld, None)]

    monkeypatch.setattr(cloud, "_send", lambda method, url, **kw: SimpleNamespace(status_code=404))
    assert FileAnswers(parts, tmp_path).once() == FileAnswers.ABSENT
    logs = []
    parts.log = lambda home, message: logs.append(message)

    def down(method, url, **kw):
        raise ConnectionError("cloud down")

    monkeypatch.setattr(cloud, "_send", down)
    answers = FileAnswers(parts, tmp_path)
    assert answers.once() == FileAnswers.RETRY and answers.once() == FileAnswers.RETRY
    assert json.dumps(logs).count("cloud down") <= 1
