"""Reach: your own board on your own phone, through a tunnel you run, with nothing of ours in the path.

brnrd listens on 127.0.0.1 only. The person's own tool (``tailscale serve``, ``cloudflared``, ``ngrok``)
forwards an HTTPS name to ``reach_port``, and this door answers only on the names in ``reach_hosts``.
Nothing but the login answers without a session:

- ``brnrd reach link`` mints a one-use link (10 minutes) and prints it with a QR code;
- opening the link shows a button; only the button's POST spends it, so a chat's link preview cannot;
- the POST sets a 30-day session cookie (HttpOnly, Secure, SameSite=Lax);
- links and sessions are kept as sha256 hashes under ``<home>/loom/reach/`` (a 0700 folder), never in the
  self repo or the ledger; ``brnrd reach logout`` ends every session;
- failed logins are rate limited: after ``FAILS`` bad codes in ``WINDOW`` seconds a bad code is answered
  429 until the window passes. A good link always signs in, so a stranger's wrong guesses cannot lock the
  owner out (a 24-byte code cannot be guessed anyway).

Behind the login the request goes to the same board handler as the loopback (``board.handler``), with
its Host and Origin checks bound to the reach names. The docs page is docs/src/content/docs/guides/reach.md.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import json
import os
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from pathlib import Path

COOKIE = "brnrd_reach"
SESSION_DAYS = 30
LINK_TTL = 600  # seconds a login link stays good
FAILS = 10  # bad codes per WINDOW before a bad code is answered 429 (a good one always passes)
WINDOW = 600
DEFAULT_PORT = 4778
# Headers a reverse proxy or tunnel adds. The loopback board refuses a request carrying any of them: a tunnel
# pointed at the unguarded port by mistake reaches nothing.
FORWARDED = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-Ip",
             "Cf-Connecting-Ip", "Cf-Ray", "Tailscale-User-Login", "Ngrok-Trace-Id")


def forwarded(headers) -> bool:
    return any(headers.get(name) is not None for name in FORWARDED)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def parse_hosts(raw) -> list[str]:
    """``reach_hosts`` as names: comma or space separated, lowercased, any scheme or path dropped.
    A leading dot (``.trycloudflare.com``) matches any name under it."""
    names = []
    for word in str(raw or "").replace(",", " ").split():
        word = word.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]
        if word and word not in names:
            names.append(word)
    return names


class Store:
    """Links and sessions as hashes in ``<home>/loom/reach/``. The CLI mints, the loom spends: one lock file
    serialises them across processes."""

    def __init__(self, root: Path):
        self.dir = Path(root) / "loom" / "reach"
        self._lock = threading.Lock()

    @contextlib.contextmanager
    def _held(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        import fcntl
        with self._lock, open(self.dir / ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _read(self, name: str) -> dict[str, float]:
        try:
            data = json.loads((self.dir / name).read_text())
        except (OSError, ValueError):
            return {}
        return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _write(self, name: str, rows: dict[str, float]) -> None:
        from .home import atomic_write
        atomic_write(self.dir / name, json.dumps(rows))
        os.chmod(self.dir / name, 0o600)

    def mint(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        code = secrets.token_urlsafe(24)
        with self._held():
            links = {k: v for k, v in self._read("links.json").items() if v > now}
            links[_hash(code)] = now + LINK_TTL
            self._write("links.json", links)
        return code

    def spend(self, code: str, now: float | None = None) -> str | None:
        """A fresh session for a live link, which is gone after; None for anything else."""
        now = time.time() if now is None else now
        if not code or len(code) > 128:
            return None
        with self._held():
            links = self._read("links.json")
            good = links.pop(_hash(code), 0) > now
            self._write("links.json", {k: v for k, v in links.items() if v > now})
            if not good:
                return None
            session = secrets.token_urlsafe(32)
            sessions = {k: v for k, v in self._read("sessions.json").items() if v > now}
            sessions[_hash(session)] = now + SESSION_DAYS * 86400
            self._write("sessions.json", sessions)
        return session

    def passes(self, session: str | None, now: float | None = None) -> bool:
        if not session or len(session) > 128:
            return False
        now = time.time() if now is None else now
        return self._read("sessions.json").get(_hash(session), 0) > now

    def end(self, session: str) -> None:
        with self._held():
            sessions = self._read("sessions.json")
            sessions.pop(_hash(session), None)
            self._write("sessions.json", sessions)

    def end_all(self) -> int:
        with self._held():
            count = len(self._read("sessions.json"))
            self._write("sessions.json", {})
            self._write("links.json", {})
        return count

    def counts(self, now: float | None = None) -> tuple[int, int]:
        now = time.time() if now is None else now
        live = lambda name: sum(1 for v in self._read(name).values() if v > now)  # noqa: E731
        return live("sessions.json"), live("links.json")


PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>brnrd · sign in</title><style>body{font:17px/1.5 system-ui,sans-serif;max-width:26em;margin:15vh auto;
padding:0 20px;color:#222}button{font:inherit;padding:12px 22px;border-radius:8px;border:1px solid #888;
background:#fff}code{font-size:15px}</style><h2>brnrd</h2>%s"""


class Door:
    """The login in front of the board on the reach port."""

    def __init__(self, root: Path, hosts: list[str]):
        self.store = Store(root)
        self.hosts = hosts
        self.fails: list[float] = []
        self.lock = threading.Lock()

    def host_ok(self, host: str | None) -> bool:
        host = (host or "").lower()
        if host.endswith(":443"):
            host = host[:-4]
        if not host or ":" in host or host.startswith("."):
            return False
        return any(host.endswith(h) if h.startswith(".") else host == h for h in self.hosts)

    def origin_ok(self, origin: str | None, host: str | None) -> bool:
        host = (host or "").lower().removesuffix(":443")
        return bool(origin) and origin.lower().removesuffix(":443") == f"https://{host}"

    def _limited(self, now: float) -> bool:
        with self.lock:
            self.fails = [t for t in self.fails if now - t < WINDOW]
            return len(self.fails) >= FAILS

    def _failed(self, now: float) -> None:
        with self.lock:
            self.fails.append(now)

    @staticmethod
    def _session(request) -> str | None:
        jar = SimpleCookie()
        try:
            jar.load(request.headers.get("Cookie") or "")
        except CookieError:
            return None
        morsel = jar.get(COOKIE)
        return morsel.value if morsel else None

    @staticmethod
    def _page(request, body: str, status=HTTPStatus.OK, *, cookie: str | None = None,
              location: str | None = None) -> None:
        raw = (PAGE % body).encode()
        request.send_response(status)
        request.send_header("Content-Type", "text/html; charset=utf-8")
        request.send_header("Cache-Control", "no-store")
        request.send_header("Referrer-Policy", "no-referrer")
        request.send_header("X-Frame-Options", "DENY")
        request.send_header("Content-Security-Policy",
                            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        if cookie is not None:
            age = SESSION_DAYS * 86400 if cookie else 0
            request.send_header("Set-Cookie", f"{COOKIE}={cookie}; Max-Age={age}; Path=/; HttpOnly; Secure; SameSite=Lax")
        if location:
            request.send_header("Location", location)
        request.send_header("Content-Length", str(len(raw)))
        request.end_headers()
        if request.command != "HEAD":
            request.wfile.write(raw)

    def admit(self, request) -> bool:
        """True when ``request`` goes on to the board. Otherwise this answered it: a wrong name is 403, the
        login paths are served here, and without a session a page is sent to the login and an API call gets 401."""
        if not self.host_ok(request.headers.get("Host")):
            request.send_error(HTTPStatus.FORBIDDEN, "host")
            return False
        path = request.path.split("?", 1)[0]
        method = request.command
        now = time.time()
        if path == "/login" or path.startswith("/login/"):
            if method == "POST" and request.headers.get("Origin") not in (None, "null") \
                    and not self.origin_ok(request.headers.get("Origin"), request.headers.get("Host")):
                request.send_error(HTTPStatus.FORBIDDEN, "origin")
                return False
            code = path.removeprefix("/login").removeprefix("/")
            if not code:
                self._page(request, "<p>To sign in, run this on the computer where brnrd runs:</p>"
                                    "<p><code>brnrd reach link</code></p><p>Then open the link it shows on this phone.</p>")
            elif method == "POST":
                # The spend comes first: the limit answers only bad codes, so it can never lock out the owner.
                session = self.store.spend(code, now)
                if session is None and self._limited(now):
                    self._page(request, "<p>Too many wrong links. Wait ten minutes, then make a new link.</p>",
                               HTTPStatus.TOO_MANY_REQUESTS)
                elif session is None:
                    self._failed(now)
                    self._page(request, "<p>This link was already used or has expired.</p>"
                                        "<p>Run <code>brnrd reach link</code> again for a new one.</p>",
                               HTTPStatus.FORBIDDEN)
                else:
                    self._page(request, '<p>Signed in. <a href="/">Open the board</a>.</p>',
                               HTTPStatus.SEE_OTHER, cookie=session, location="/")
            else:
                self._page(request, f'<form method="post" action="/login/{html.escape(code, quote=True)}">'
                                    "<p>Sign in to your board on this device for 30 days.</p>"
                                    "<button>Sign in</button></form>")
            return False
        session = self._session(request)
        if not self.store.passes(session, now):
            if method == "GET" and not path.startswith("/v1/"):
                self._page(request, '<p>Not signed in. <a href="/login">How to sign in</a>.</p>',
                           HTTPStatus.SEE_OTHER, location="/login")
            else:
                request.send_error(HTTPStatus.UNAUTHORIZED, "login")
            return False
        if path == "/logout" and method == "POST":
            if not self.origin_ok(request.headers.get("Origin"), request.headers.get("Host")):
                request.send_error(HTTPStatus.FORBIDDEN, "origin")
                return False
            self.store.end(session)
            self._page(request, "<p>Signed out on this device.</p>", cookie="")
            return False
        return True


def serve(parts, port: int, hosts: list[str], spa=None):
    """The reach door on 127.0.0.1:``port``: ``board.handler`` behind ``Door``."""
    from http.server import ThreadingHTTPServer
    from .board import handler, spa_root
    if not hosts:
        raise ValueError("reach_hosts is empty: name the address your tunnel gives you")
    door = Door(parts.home.root, hosts)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(parts, port, spa or spa_root, door=door))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="reach-http", daemon=True).start()
    return server


def _qr(link: str) -> str:
    from .setup_channel import qr_code
    return qr_code(link)


def main(argv: list[str] | None = None) -> int:
    """``brnrd reach on|off|link|logout|status``."""
    from .config import ConfigError, load_config, set_value
    from .service import _service_home

    parser = argparse.ArgumentParser(prog="brnrd reach",
                                     description="Open your own board from your phone, through a tunnel you run.")
    parser.add_argument("--home", default=None)
    sub = parser.add_subparsers(dest="verb", required=True)
    on = sub.add_parser("on", help="serve the guarded board for your tunnel's address")
    on.add_argument("host", nargs="+", help="the HTTPS name your tunnel gives you, e.g. mac.tail1234.ts.net")
    on.add_argument("--port", type=int, default=None, help=f"local port (default {DEFAULT_PORT})")
    sub.add_parser("off", help="stop serving the guarded board")
    link = sub.add_parser("link", help="print a one-use sign-in link for a phone (10 minutes)")
    link.add_argument("--host", default=None, help="which of your names the link uses")
    link.add_argument("--no-qr", action="store_true")
    sub.add_parser("logout", help="sign out every device")
    sub.add_parser("status", help="show the port, the names and the signed-in devices")
    args = parser.parse_args(argv)
    home, _ = _service_home(args.home)
    try:
        config = load_config(home)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    hosts = parse_hosts(config.reach_hosts)
    port = config.reach_port
    if args.verb == "on":
        names = parse_hosts(" ".join(args.host))
        port = str(args.port or (port if port and str(port).isdigit() else DEFAULT_PORT))
        set_value(home, "reach_port", port)
        set_value(home, "reach_hosts", ", ".join(names))
        print(f"The guarded board will listen on 127.0.0.1:{port} for {', '.join(names)}.")
        print("1. Restart the loom so it starts:   brnrd loom restart")
        print("2. Point your tunnel at it, for example:")
        print(f"     tailscale serve --bg {port}")
        print(f"     cloudflared tunnel --url http://127.0.0.1:{port}")
        print("3. Sign in your phone:               brnrd reach link")
        return 0
    if args.verb == "off":
        set_value(home, "reach_port", "")
        print("Reach is off after the next loom restart:   brnrd loom restart")
        return 0
    store = Store(home)
    if args.verb == "logout":
        count = store.end_all()
        print(f"Signed out {count} device{'s' if count != 1 else ''}. Unused links are gone too.")
        return 0
    if args.verb == "status":
        sessions, links = store.counts()
        print(f"reach: {'127.0.0.1:' + str(port) if port else 'off'}")
        print(f"names: {', '.join(hosts) if hosts else '-'}")
        print(f"signed-in devices: {sessions} · unused links: {links}")
        return 0
    exact = [h for h in hosts if not h.startswith(".")]
    host = (parse_hosts(args.host) or [None])[0] if args.host else (exact[0] if exact else None)
    if not port or not hosts:
        print("Reach is off. Turn it on first:   brnrd reach on <your tunnel's name>", file=sys.stderr)
        return 1
    if host is None or not Door(home, hosts).host_ok(host):
        print("Name the address with --host; it must be one of: " + ", ".join(hosts), file=sys.stderr)
        return 1
    url = f"https://{host}/login/{store.mint()}"
    print("Open this on your phone within 10 minutes. It works once.")
    if not args.no_qr and (qr := _qr(url)):
        print(qr)
    print(url)
    return 0
