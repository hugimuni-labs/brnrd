"""The RAM hold for files put on brnrd.dev (``brnrd.web_files``): what drops a file, and whose it is."""

from brnrd import web_files
from brnrd.web_files import WebFileStore, clean_name


def test_a_file_is_only_its_accounts():
    store = WebFileStore()
    token = store.put("a", "x.png", "image/png", b"png")
    assert store.get(token, "a").content == b"png"
    assert store.get(token, "b") is None
    assert store.get("nope", "a") is None


def test_ttl_and_the_grace_after_a_fetch_drop_it(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(web_files.time, "time", lambda: now[0])
    store = WebFileStore(ttl_s=100, fetched_grace_s=10)
    kept, fetched = store.put("a", "1", "image/png", b"1"), store.put("a", "2", "image/png", b"2")
    store.fetched(fetched)
    now[0] += 11
    assert store.get(fetched, "a") is None
    assert store.get(kept, "a") is not None
    now[0] += 90
    assert store.get(kept, "a") is None
    assert store.held() == 0


def test_an_account_and_the_process_are_capped_oldest_out_first():
    store = WebFileStore(account_bytes=10, total_bytes=25)
    a1, a2 = store.put("a", "1", "x", b"x" * 6), store.put("a", "2", "x", b"x" * 6)
    assert store.get(a1, "a") is None and store.get(a2, "a") is not None
    b1 = store.put("b", "1", "x", b"x" * 10)
    c1 = store.put("c", "1", "x", b"x" * 10)
    assert store.held() <= 25
    assert store.get(a2, "a") is None and store.get(b1, "b") is not None and store.get(c1, "c") is not None


def test_names_lose_their_path_and_strange_bytes():
    assert clean_name("../../etc/passwd") == "passwd"
    assert clean_name("C:\\Users\\me\\shot 1.png") == "shot 1.png"
    assert clean_name("a\x00b<script>.png") == "a_b_script_.png"
    assert clean_name("") == "file"
