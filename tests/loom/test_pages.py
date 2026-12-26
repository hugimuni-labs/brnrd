"""A live page: the verb, the ledger, and the loopback route that must beat the SPA shell."""

from __future__ import annotations

import http.client
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from brr.daemon2.facts import Fact
from brr.loom.runtime import __main__ as cli
from brr.loom.runtime.board import Parts, Pusher, letters_of, serve
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.pages import PAGE_MAX, PHONE, fold_pages, page_headers, read_page
from brr.loom.runtime.port import fact_from_port

STRAND = "s-test"


def _home(tmp_path):
    root = tmp_path / "home"
    home = Home(root, install="aaaa")
    room = home.room(STRAND)
    room.mkdir(parents=True)
    (root / "loom").mkdir(parents=True)
    (root / "loom" / "config.toml").write_text('board_port = "4777"\n')
    append(home, Fact(kind="lease", by="loom:aaaa", id="lease:s-test", data={
        "strand": STRAND, "thread": "live-pages", "gen": 1}))
    return home, room


def _html(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text)
    return path


def _run(room, path, *extra):
    return cli.main(["page", "--room", str(room), *extra, str(path)] if path else
                    ["page", "--room", str(room), *extra])


def _token(url: str) -> str:
    return url.strip().split("/p/")[-1]


def test_the_verb_refuses_what_is_not_a_page(tmp_path, capsys):
    home, room = _home(tmp_path)
    notes = _html(tmp_path, "notes.txt", "hello")
    assert _run(room, notes) == 1
    assert "not an .html file" in capsys.readouterr().err

    big = tmp_path / "big.html"
    big.write_bytes(b"x" * (PAGE_MAX + 1))
    assert _run(room, big) == 1
    assert "2 MB" in capsys.readouterr().err

    odd = _html(tmp_path, "-.html", "<html></html>")
    assert _run(room, odd) == 1
    assert "--name" in capsys.readouterr().err

    assert cli.main(["page", "--room", str(room), "--revoke"]) == 1
    assert "--name" in capsys.readouterr().err
    assert not list((home.root / "blobs").glob("*")) if (home.root / "blobs").exists() else True


def test_republish_keeps_the_token_and_revoke_and_expiry_are_gone(tmp_path, capsys):
    home, room = _home(tmp_path)
    first = _html(tmp_path, "drawing.html", "<html><p>one</p></html>")
    assert _run(room, first) == 0
    url = capsys.readouterr().out
    assert url.startswith("http://127.0.0.1:4777/p/")
    assert PHONE in url
    token = _token(url.splitlines()[0])

    second = _html(tmp_path, "drawing.html", "<html><p>two</p></html>")
    assert _run(room, second) == 0
    again = capsys.readouterr().out
    assert _token(again.splitlines()[0]) == token
    assert read_page(home, token) == b"<html><p>two</p></html>"

    assert cli.main(["page", "--room", str(room), "--revoke", "--name", "drawing"]) == 0
    assert capsys.readouterr().out.startswith("revoked drawing")
    assert read_page(home, token) is None

    # A revoked name mints a new token. The old one stays dead.
    assert _run(room, second) == 0
    fresh = _token(capsys.readouterr().out.splitlines()[0])
    assert fresh != token
    assert read_page(home, token) is None
    assert read_page(home, fresh) == b"<html><p>two</p></html>"

    made = (datetime.now(timezone.utc) - timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    append(home, Fact(kind="page", by=f"strand:{STRAND}", id="page:old", data={
        "thread": "live-pages", "name": "drawing", "sha": "ab" * 32, "token": fresh, "made": made}))
    assert read_page(home, fresh) is None


def test_loopback_serves_the_page_and_not_the_shell(tmp_path, capsys):
    home, room = _home(tmp_path)
    path = _html(tmp_path, "drawing.html", "<html><p>live</p></html>")
    assert _run(room, path) == 0
    token = _token(capsys.readouterr().out.splitlines()[0])
    build = tmp_path / "build"
    build.mkdir()
    (build / "200.html").write_text("<p>shell</p>")
    (build / "index.html").write_text("<p>root</p>")
    board = Parts(home, lambda: load_config(home.root))
    server = serve(board, 0, lambda: build)
    port = server.server_address[1]

    def fetch(url):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("GET", url, headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        body = resp.read()
        headers = {key.lower(): value for key, value in resp.getheaders()}
        conn.close()
        return resp.status, headers, body

    try:
        status, headers, body = fetch(f"/p/{token}")
        assert status == 200
        assert body == b"<html><p>live</p></html>"
        for key, value in page_headers():
            assert headers[key.lower()] == value
        missing, _, missing_body = fetch("/p/" + "a" * 43)
        assert missing == 404
        assert missing_body == b"not found"
        assert fetch("/no-such")[2] == b"<p>shell</p>"
    finally:
        board.stop.set()
        server.shutdown()
        server.server_close()


def test_a_letter_carries_the_page(tmp_path):
    home, room = _home(tmp_path)
    home.thread_dir("other").mkdir(parents=True)
    (home.thread_dir("other") / "README.md").write_text("# other\n")
    from brr.loom.runtime.port import write_send
    write_send(room, to="thread:other", sender=STRAND, body="look", re=f"{STRAND}/earlier",
               page=("http://127.0.0.1:4777/p/" + "a" * 43, "drawing"))
    text = next((room / "port" / "out").glob("*.md")).read_text()
    assert "page_url: http://127.0.0.1:4777/p/" in text
    assert "page_name: drawing" in text
    fact = fact_from_port(
        {"kind": "letter", "id": f"{STRAND}/p", "to": "thread:other", "body": "look",
         "page_url": "http://127.0.0.1:4777/p/" + "b" * 43, "page_name": "drawing"},
        STRAND, 1, room)
    assert fact.data["page"]["name"] == "drawing"
    append(home, fact)
    rows, _wishes = letters_of(read_facts(home))
    assert rows[-1]["page"] == {"url": "http://127.0.0.1:4777/p/" + "b" * 43, "name": "drawing"}


class _Resp:
    def __init__(self, code):
        self.status_code = code
        self.text = ""

    def json(self):
        return {"hashes": {}}


def test_the_pusher_sends_a_page_once_and_a_revoke_once(tmp_path, monkeypatch, capsys):
    home, room = _home(tmp_path)
    calls = []

    def fake(method, url, **kwargs):
        calls.append((method, url))
        return _Resp(200)

    monkeypatch.setattr("brr.gates.cloud._load_state_from_dir",
                        lambda _dir: {"brnrd_url": "https://brnrd.test", "token": "t"})
    monkeypatch.setattr("brr.gates.cloud._send", fake)
    path = _html(tmp_path, "drawing.html", "<html><p>one</p></html>")
    assert _run(room, path) == 0
    capsys.readouterr()
    bag = SimpleNamespace(home=home, parts={}, hashes={}, changed=None)
    pusher = Pusher(bag)
    pusher._put(tmp_path, {}, {}, True)
    puts = [url for method, url in calls if method == "PUT"]
    assert len(puts) == 1 and "/v1/daemons/pages/" in puts[0]
    assert "/loom/parts" not in puts[0]
    pusher._put(tmp_path, {}, {}, True)
    assert [method for method, _url in calls].count("PUT") == 1

    assert cli.main(["page", "--room", str(room), "--revoke", "--name", "drawing"]) == 0
    pusher._put(tmp_path, {}, {}, True)
    assert [method for method, url in calls if method == "DELETE" and "/v1/daemons/pages/" in url] == ["DELETE"]
    pusher._put(tmp_path, {}, {}, True)
    assert [method for method, _url in calls].count("DELETE") == 1


def test_a_pages_only_push_on_a_bare_home_sends_nothing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr("brr.gates.cloud._load_state_from_dir",
                        lambda _dir: {"brnrd_url": "https://brnrd.test", "token": "t"})
    monkeypatch.setattr("brr.gates.cloud._send", lambda *a, **k: calls.append(a) or _Resp(200))
    bag = SimpleNamespace(home=SimpleNamespace(root=tmp_path), parts={}, hashes={}, changed=None)
    Pusher(bag)._put(tmp_path, {}, {}, True)
    assert calls == []


def _gate(home):
    gates = home.root / "loom" / "gates"
    gates.mkdir(parents=True)
    (gates / "cloud.json").write_text('{"brnrd_url": "https://brnrd.test", "token": "t"}\n')


def test_an_idle_loom_folds_pages_once_a_minute(tmp_path, monkeypatch, capsys):
    """No page moved: thirty ticks read the ledger once, not once per tick."""
    home, room = _home(tmp_path)
    assert _run(room, _html(tmp_path, "drawing.html", "<html><p>one</p></html>")) == 0
    capsys.readouterr()
    _gate(home)
    page = next(iter(fold_pages(read_facts(home)).values()))
    board = Parts(home, lambda: load_config(home.root))
    pusher = Pusher(board)
    pusher.page_sha[page.token] = page.sha
    import brr.loom.runtime.pages as pages_mod
    reads = {"n": 0}
    real = pages_mod.read_facts

    def counting(one):
        reads["n"] += 1
        return real(one)

    monkeypatch.setattr(pages_mod, "read_facts", counting)
    config = load_config(home.root)
    for _ in range(30):
        pusher.step(config)
    assert reads["n"] == 1
    assert pusher.worker is None


def test_a_page_refusal_does_not_hold_the_parts_lane(tmp_path, monkeypatch, capsys):
    """Parts keep EVERY while a page PUT returns 500. The board does not degrade."""
    import brr.loom.runtime.board as board_mod
    home, room = _home(tmp_path)
    assert _run(room, _html(tmp_path, "drawing.html", "<html><p>one</p></html>")) == 0
    capsys.readouterr()
    _gate(home)
    calls = []

    def fake(method, url, **kwargs):
        calls.append((method, url))
        return _Resp(500 if "/daemons/pages/" in url else 200)

    monkeypatch.setattr("brr.gates.cloud._load_state_from_dir",
                        lambda _dir: {"brnrd_url": "https://brnrd.test", "token": "t"})
    monkeypatch.setattr("brr.gates.cloud._send", fake)
    clock = {"t": 1_000.0}
    monkeypatch.setattr(board_mod.time, "monotonic", lambda: clock["t"])
    board = Parts(home, lambda: load_config(home.root))
    board.parts = {"index": {"n": 1}}
    board.hashes = {"index": "h1"}
    pusher = Pusher(board)
    config = load_config(home.root)
    pusher.step(config)
    pusher.worker.join(timeout=30)
    clock["t"] += pusher.EVERY
    pusher.step(config)
    pusher.worker.join(timeout=30)
    parts = [url for method, url in calls if method == "PUT" and "/loom/parts" in url]
    pages = [url for method, url in calls if "/daemons/pages/" in url]
    assert len(parts) == 2
    assert len(pages) == 1
    assert pusher.failing is None
    assert pusher.page_failing is not None


def test_two_identical_page_refusals_are_one_loom_log_line(tmp_path, monkeypatch, capsys):
    """The same page error is logged once. A later success forgets it, so the next one is said again."""
    home, room = _home(tmp_path)
    assert _run(room, _html(tmp_path, "drawing.html", "<html><p>one</p></html>")) == 0
    capsys.readouterr()
    page = next(iter(fold_pages(read_facts(home)).values()))
    monkeypatch.setattr("brr.gates.cloud._send", lambda *args, **kwargs: _Resp(500))
    from brr.loom.runtime.loom import _log

    board = Parts(home, lambda: load_config(home.root), _log)
    pusher = Pusher(board)
    state = {"brnrd_url": "https://brnrd.test", "token": "t"}
    pusher._sync_pages(state)
    pusher._sync_pages(state)
    lines = (home.root / "loom" / "loom.log").read_text().splitlines()
    assert len(lines) == 1
    assert "PUT /v1/daemons/pages -> 500" in lines[0]
    assert page.token not in lines[0]
    assert pusher.failing is None
    monkeypatch.setattr("brr.gates.cloud._send", lambda *args, **kwargs: _Resp(200))
    pusher._sync_pages(state)
    assert pusher.page_told is None
    pusher.page_sha.clear()
    monkeypatch.setattr("brr.gates.cloud._send", lambda *args, **kwargs: _Resp(500))
    pusher._sync_pages(state)
    lines = (home.root / "loom" / "loom.log").read_text().splitlines()
    assert len(lines) == 2
    assert page.token not in lines[1]


def test_replace_takes_back_the_link_and_a_later_push_still_says_so(tmp_path, monkeypatch, capsys):
    """page --replace: the PUT asks the cloud to keep no earlier version, and so does the re-push after a restart."""
    from brr.loom.runtime.pages import REPLACE_HEADER
    home, room = _home(tmp_path)
    puts = []

    def fake(method, url, **kwargs):
        if method == "PUT":
            puts.append(kwargs.get("headers", {}).get(REPLACE_HEADER))
        return _Resp(200)

    monkeypatch.setattr("brr.gates.cloud._load_state_from_dir",
                        lambda _dir: {"brnrd_url": "https://brnrd.test", "token": "t"})
    monkeypatch.setattr("brr.gates.cloud._send", fake)
    pusher = Pusher(SimpleNamespace(home=home, parts={}, hashes={}, changed=None))
    for text, extra in (("<p>one</p>", ()), ("<p>a mistake</p>", ()), ("<p>fixed</p>", ("--replace",))):
        assert _run(room, _html(tmp_path, "drawing.html", text), *extra) == 0
        pusher._put(tmp_path, {}, {}, True)
    capsys.readouterr()
    assert puts == [None, None, "none"]
    # a restart: a new pusher's sent map is empty, so it pushes the live page again, still a replace
    Pusher(SimpleNamespace(home=home, parts={}, hashes={}, changed=None))._put(tmp_path, {}, {}, True)
    assert puts == [None, None, "none", "none"]
    [page] = fold_pages(read_facts(home)).values()
    assert page.replace
