"""Reach: the board on a person's phone through their own tunnel. Every case goes through the real server
on a real socket: without a session nothing of the board answers, a link signs in once, the cookie passes,
and the plain loopback board refuses whatever a tunnel forwarded to it."""

import http.client
import json
import re

import pytest

from brr.loom.runtime import reach
from brr.loom.runtime.board import Parts, serve
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import Home

from _step import write_thread

NAME = "mac.tail1234.ts.net"


def readme(name):
    return f"---\nid: {name}\nstatus: open\ntense: plan\nopened-by: thread:inbox\n---\n# The {name} thread\n"


@pytest.fixture
def parts(tmp_path):
    root = tmp_path / "home"
    write_thread(root, "docs", readme("docs"), "answer-fast", wait="0")
    (root / "loom/config.toml").write_text('connectors = ["mine=fake"]\n')
    (root / "self/people/ada").mkdir(parents=True)
    (root / "self/people/ada/channels.toml").write_text('channels = ["mine:42"]\n')
    board = Parts(Home(root), lambda: load_config(root))
    board.step()
    yield board
    board.stop.set()


@pytest.fixture
def door(parts):
    server = reach.serve(parts, 0, [NAME])
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def call(port, method, path, *, host=NAME, body=None, **headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, body=body, headers={"Host": host, **headers})
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    return resp.status, dict(resp.getheaders()), raw


def sign_in(port, root):
    code = reach.Store(root).mint()
    status, headers, _ = call(port, "POST", f"/login/{code}", Origin=f"https://{NAME}")
    assert status == 303, status
    return re.match(r"brnrd_reach=([^;]+);", headers["Set-Cookie"]).group(1)


def test_without_a_session_the_board_gives_nothing(parts, door):
    for path in ("/v1/loom/index", "/v1/loom/thread/docs", "/v1/loom/events", "/v1/site"):
        status, _, body = call(door, "GET", path)
        assert status == 401, path
        assert b"docs" not in body
    # A page (the board, a published page) is sent to the sign-in instead.
    for path in ("/", "/p/abc", "/threads/docs"):
        status, headers, body = call(door, "GET", path)
        assert (status, headers["Location"]) == (303, "/login"), path
        assert b"docs" not in body
    status, _, _ = call(door, "POST", "/v1/loom/letters", body=json.dumps({"body": "x"}).encode(),
                        **{"Content-Type": "application/json", "Origin": f"https://{NAME}", "Sec-Fetch-Site": "same-origin"})
    assert status == 401
    assert not list(parts.home.root.glob("loom/connectors/mine/state/in/*"))
    # A forged or stale cookie is no session.
    status, _, _ = call(door, "GET", "/v1/loom/index", Cookie="brnrd_reach=forged")
    assert status == 401


def test_only_the_named_hosts_answer(parts, door):
    root = parts.home.root
    cookie = sign_in(door, root)
    for host in (f"127.0.0.1:{door}", "evil.test", f"{NAME}:8443", f"x{NAME}", ""):
        status, _, _ = call(door, "GET", "/v1/loom/index", host=host, Cookie=f"brnrd_reach={cookie}")
        assert status == 403, host
    assert call(door, "GET", "/v1/loom/index", host=f"{NAME}:443", Cookie=f"brnrd_reach={cookie}")[0] == 200


def test_a_link_signs_in_once_and_the_cookie_opens_the_board(parts, door):
    root = parts.home.root
    code = reach.Store(root).mint()
    # Opening the link (what a chat's link preview does) does not spend it.
    for _ in range(2):
        status, _, body = call(door, "GET", f"/login/{code}")
        assert status == 200 and b"<form method=\"post\"" in body
    status, headers, _ = call(door, "POST", f"/login/{code}", Origin=f"https://{NAME}")
    assert status == 303 and headers["Location"] == "/"
    cookie = headers["Set-Cookie"]
    for flag in ("HttpOnly", "Secure", "SameSite=Lax", "Path=/", f"Max-Age={30 * 86400}"):
        assert flag in cookie
    session = re.match(r"brnrd_reach=([^;]+);", cookie).group(1)
    # Spent: the same link a second time is refused.
    assert call(door, "POST", f"/login/{code}", Origin=f"https://{NAME}")[0] == 403

    status, _, body = call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={session}")
    assert status == 200
    assert "docs" in {t["id"] for t in json.loads(body)["threads"]}
    # The stored file holds hashes, never the session or the link.
    stored = (root / "loom/reach/sessions.json").read_text() + (root / "loom/reach/links.json").read_text()
    assert session not in stored and code not in stored
    assert (root / "loom/reach").stat().st_mode & 0o777 == 0o700


def test_a_signed_in_phone_sends_a_letter_only_from_its_own_page(parts, door):
    root = parts.home.root
    session = sign_in(door, root)
    own = {"Cookie": f"brnrd_reach={session}", "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}
    letter = json.dumps({"body": "from my phone", "thread": "docs"}).encode()
    for origin in (f"http://127.0.0.1:{door}", "https://evil.test", f"http://{NAME}"):
        assert call(door, "POST", "/v1/loom/letters", body=letter, **own, Origin=origin)[0] == 403, origin
    assert not list(root.glob("loom/connectors/mine/state/in/*"))
    status, _, body = call(door, "POST", "/v1/loom/letters", body=letter, **own, Origin=f"https://{NAME}")
    assert status == 200, body
    assert json.loads(body)["thread"] == "docs"
    assert list(root.glob("loom/connectors/mine/state/in/*"))


def test_the_reach_port_takes_no_confirm_press(parts, door):
    session = sign_in(door, parts.home.root)
    own = {"Cookie": f"brnrd_reach={session}", "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin",
           "Origin": f"https://{NAME}"}
    status, _, body = call(door, "POST", "/v1/loom/confirms/c-000000000000", body=b'{"decision": "approve"}', **own)
    assert status == 404 and b"Unknown confirmation" not in body


def test_an_expired_link_is_refused(parts, door):
    store = reach.Store(parts.home.root)
    old = store.mint(now=1000.0)  # minted long ago: its ten minutes are over
    assert call(door, "POST", f"/login/{old}", Origin=f"https://{NAME}")[0] == 403


def test_bad_codes_are_rate_limited_and_a_good_link_still_signs_in(parts, door):
    # A stranger who knows the address sends wrong codes: they get 429, the owner does not get locked out.
    for _ in range(reach.FAILS):
        assert call(door, "POST", "/login/not-a-link", Origin=f"https://{NAME}")[0] == 403
    assert call(door, "POST", "/login/not-a-link", Origin=f"https://{NAME}")[0] == 429
    good = reach.Store(parts.home.root).mint()
    assert call(door, "GET", f"/login/{good}")[0] == 200
    status, headers, _ = call(door, "POST", f"/login/{good}", Origin=f"https://{NAME}")
    assert status == 303
    cookie = re.match(r"brnrd_reach=([^;]+);", headers["Set-Cookie"]).group(1)
    assert call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={cookie}")[0] == 200


def test_a_login_post_from_another_site_is_refused(parts, door):
    good = reach.Store(parts.home.root).mint()
    assert call(door, "POST", f"/login/{good}", Origin="https://evil.test")[0] == 403
    assert call(door, "POST", f"/login/{good}", Origin=f"https://{NAME}")[0] == 303


def test_logout_ends_every_session(parts, door):
    root = parts.home.root
    session = sign_in(door, root)
    other = sign_in(door, root)
    assert call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={session}")[0] == 200
    # One device signs itself out from its own page.
    status, headers, _ = call(door, "POST", "/logout", Cookie=f"brnrd_reach={session}", Origin=f"https://{NAME}")
    assert status == 200 and "Max-Age=0" in headers["Set-Cookie"]
    assert call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={session}")[0] == 401
    assert call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={other}")[0] == 200
    # `brnrd reach logout` ends the rest.
    assert reach.main(["--home", str(root), "logout"]) == 0
    assert call(door, "GET", "/v1/loom/index", Cookie=f"brnrd_reach={other}")[0] == 401


def test_the_loopback_board_refuses_what_a_tunnel_forwarded(parts):
    server = serve(parts, 0)
    port = server.server_address[1]
    try:
        local = f"127.0.0.1:{port}"
        assert call(port, "GET", "/v1/loom/index", host=local)[0] == 200
        # A tunnel that rewrites Host to the loopback name still adds its own headers.
        for header in ("X-Forwarded-For", "Cf-Connecting-Ip", "Tailscale-User-Login", "Forwarded"):
            status, _, body = call(port, "GET", "/v1/loom/index", host=local, **{header: "203.0.113.9"})
            assert status == 403 and b"docs" not in body, header
    finally:
        server.shutdown()
        server.server_close()


def test_the_cli_turns_reach_on_and_its_link_signs_in(parts, door, capsys):
    root = parts.home.root
    assert reach.main(["--home", str(root), "link"]) == 1  # off: says how to turn it on
    assert "brnrd reach on" in capsys.readouterr().err
    assert reach.main(["--home", str(root), "on", f"https://{NAME}/", "--port", "4799"]) == 0
    config = load_config(root)
    assert (config.reach_port, config.reach_hosts) == ("4799", NAME)
    capsys.readouterr()
    assert reach.main(["--home", str(root), "link", "--no-qr"]) == 0
    url = capsys.readouterr().out.strip().splitlines()[-1]
    assert url.startswith(f"https://{NAME}/login/")
    path = url.removeprefix(f"https://{NAME}")
    assert call(door, "POST", path, Origin=f"https://{NAME}")[0] == 303
    assert call(door, "POST", path, Origin=f"https://{NAME}")[0] == 403
    assert reach.main(["--home", str(root), "off"]) == 0
    assert not load_config(root).reach_port


def test_reach_hosts_parse_and_wildcards_match_only_below():
    assert reach.parse_hosts("https://A.ts.net/, b.example.com  .trycloudflare.com") == [
        "a.ts.net", "b.example.com", ".trycloudflare.com"]
    door = reach.Door("/nonexistent", [".trycloudflare.com"])
    assert door.host_ok("x-y.trycloudflare.com")
    assert not door.host_ok("trycloudflare.com") and not door.host_ok(".trycloudflare.com")
    assert not door.host_ok("x.trycloudflare.com.evil.test")
