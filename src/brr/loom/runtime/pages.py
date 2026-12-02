"""A live page: one self-contained HTML file behind a capability URL.

``brnrd runtime page`` stores the bytes in the home's blob store and records
a page fact. The loopback board and the cloud both serve ``GET /p/<token>``
with :func:`page_headers`. The sandbox, without ``allow-same-origin``, is the
whole safety case: the page gets an opaque origin, so it cannot read the
person's cookies, storage, or ``/v1``.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from brr.daemon2.facts import Fact

from .home import home_of_room, mint, strand_of_room
from .ledger import append, read_facts
from .refusals import Parser, refuse

PAGE_MAX = 2_000_000
PAGE_DAYS = 30
PHONE = "A page on this board is loopback too: a phone that cannot reach 127.0.0.1 cannot open it."
NOT_YET = "the cloud does not have it yet; the loom pushes it on its next push"
WITHHELD = "the publish lane withheld it"

# token_urlsafe(32) is 43 chars. Anything else is not a token we minted.
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
# On a PUT: "none" deletes every earlier version of the page (page --replace).
REPLACE_HEADER = "X-Page-Keep"

# One tuple, so the browser test and both servers cannot drift apart.
# One line per header: the browser test reads these strings out of this file.
PAGE_HEADERS = (
    ("Content-Security-Policy", "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; form-action 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Type", "text/html; charset=utf-8"),
    # no-transform: the proxy in front of brnrd.dev rewrites an email address in
    # the text into a link that needs its own external script, which the policy
    # above refuses. What is published is what is served (brnrd#2955).
    ("Cache-Control", "no-store, no-transform"),
    ("Referrer-Policy", "no-referrer"),
)


class PageError(ValueError):
    """A page the verb will not publish, with the reason in the message."""


def page_headers() -> tuple[tuple[str, str], ...]:
    """Headers on every page response, local and cloud.

    Both servers call this. The values live in :data:`PAGE_HEADERS` so a test
    can read the same strings without importing the servers.
    """
    return PAGE_HEADERS


def token_ok(token: str) -> bool:
    return isinstance(token, str) and TOKEN_RE.fullmatch(token) is not None


def name_ok(name: str) -> bool:
    return isinstance(name, str) and NAME_RE.fullmatch(name) is not None


@dataclass(frozen=True)
class Page:
    thread: str
    name: str
    sha: str
    token: str
    made: str
    revoked: bool
    # --replace: the cloud deletes every earlier version; the link shows only this body
    replace: bool = False


@dataclass(frozen=True)
class Published:
    """What a publish or revoke did. ``url`` is the line to paste; empty when there is none."""

    url: str
    name: str
    token: str
    note: str
    problem: str


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(made: str) -> datetime | None:
    try:
        return datetime.strptime(made, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def expired(made: str, *, now: datetime | None = None) -> bool:
    """True 30 days after the last publish, and true when ``made`` is unreadable."""
    when = _when(made)
    if when is None:
        return True
    return when + timedelta(days=PAGE_DAYS) <= (now or datetime.now(timezone.utc))


def _pages(facts) -> list[Page]:
    found = []
    for fact in facts:
        if fact.kind != "page":
            continue
        data = fact.data
        token = data.get("token")
        if not token_ok(token):
            continue
        found.append(Page(
            thread=str(data.get("thread") or ""),
            name=str(data.get("name") or ""),
            sha=str(data.get("sha") or ""),
            token=token,
            made=str(data.get("made") or ""),
            revoked=bool(data.get("revoked")),
            replace=bool(data.get("replace")),
        ))
    return found


def fold_pages(facts) -> dict[str, Page]:
    """The latest fact for each token. A later revoke is the one that counts."""
    out: dict[str, Page] = {}
    for page in _pages(facts):
        out[page.token] = page
    return out


def page_named(facts, thread: str, name: str) -> Page | None:
    found = None
    for page in _pages(facts):
        if page.thread == thread and page.name == name:
            found = page
    return found


def _blob(home, sha: str) -> bytes | None:
    if not SHA_RE.fullmatch(sha or ""):
        return None
    path = home.root / "blobs" / sha
    if not path.is_file():
        return None
    body = path.read_bytes()
    if len(body) > PAGE_MAX:
        return None
    return body


def read_page(home, token: str, *, now: datetime | None = None) -> bytes | None:
    """The page bytes, or None when the token is unknown, revoked, expired or has no blob."""
    if not token_ok(token):
        return None
    page = fold_pages(read_facts(home)).get(token)
    if page is None or page.revoked or expired(page.made, now=now):
        return None
    return _blob(home, page.sha)


def _room_thread(home, room: Path) -> tuple[str, str]:
    strand = strand_of_room(room)
    lease = next((fact for fact in reversed(read_facts(home))
                  if fact.kind == "lease" and str(fact.data.get("strand")) == strand
                  and fact.data.get("thread")), None)
    if lease is None:
        raise PageError("page: this room has no thread")
    return strand, str(lease.data["thread"])


def _name_of(path: Path, name: str | None) -> str:
    chosen = path.stem if name is None else name
    if not name_ok(chosen):
        raise PageError(
            f"page: {chosen!r} is not a page name; --name takes letters, digits, dots, underscores or hyphens"
        )
    return chosen


def _store(home, path: Path) -> tuple[str, bytes]:
    if not path.is_file():
        raise PageError(f"page: no file at {path}")
    if path.suffix.lower() != ".html":
        raise PageError(f"page: {path.name} is not an .html file")
    size = path.stat().st_size
    if size > PAGE_MAX:
        raise PageError(f"page: {path.name} is {size} bytes, past the 2 MB a page may be")
    folder = home.root / "blobs"
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".page.{os.getpid()}.{mint(6)}.tmp"
    digest = hashlib.sha256()
    total = 0
    try:
        with path.open("rb") as source, tmp.open("wb") as copy:
            while chunk := source.read(1 << 16):
                total += len(chunk)
                if total > PAGE_MAX:
                    raise PageError(f"page: {path.name} is past the 2 MB a page may be")
                digest.update(chunk)
                copy.write(chunk)
            copy.flush()
            os.fsync(copy.fileno())
        sha = digest.hexdigest()
        os.replace(tmp, folder / sha)
    finally:
        tmp.unlink(missing_ok=True)
    return sha, (folder / sha).read_bytes()


def _record(home, strand: str, *, thread: str, name: str, sha: str, token: str,
            made: str, revoked: bool = False, replace: bool = False) -> None:
    data = {"thread": thread, "name": name, "sha": sha, "token": token, "made": made}
    if revoked:
        data["revoked"] = True
    if replace:
        data["replace"] = True
    append(home, Fact(kind="page", by=f"strand:{strand}", id="page:" + mint(12), data=data))


def _gate(home):
    """The cloud state, or None when this home has no usable gate."""
    from brr.gates import cloud

    from .config import load_config
    from .gates import state_dir
    gate = state_dir(home.root, load_config(home.root))
    if gate is None:
        return None
    try:
        state = cloud._load_state_from_dir(gate)
    except Exception:
        return None
    if not state.get("brnrd_url") or not state.get("token"):
        return None
    return state


def _transmit(state, token: str, *, method: str, body: bytes | None = None,
              name: str | None = None, sha: str | None = None, replace: bool = False):
    from brr.gates import cloud
    headers = {"Authorization": f"Bearer {state['token']}"}
    url = state["brnrd_url"].rstrip("/") + "/v1/daemons/pages/" + token
    if method == "PUT":
        headers["Content-Type"] = "text/html; charset=utf-8"
        headers["X-Page-Sha"] = sha or ""
        headers["X-Page-Name"] = name or ""
        if replace:
            headers[REPLACE_HEADER] = "none"
        return cloud._send("PUT", url, data=body, headers=headers, timeout=60)
    return cloud._send("DELETE", url, headers=headers, timeout=60)


def _judge(resp, *, delete: bool = False) -> str:
    from brr.gates.cloud_publisher import PUBLISH_WITHHELD_STATUS
    code = getattr(resp, "status_code", None)
    if delete and code == 404:
        return "landed"
    if isinstance(code, int) and 200 <= code < 300:
        return "landed"
    if code == PUBLISH_WITHHELD_STATUS:
        return "withheld"
    return "failed"


def _push(state, token: str, *, method: str, body: bytes | None = None,
          name: str | None = None, sha: str | None = None, replace: bool = False) -> str:
    """The verb's push. A failure leaves the local fact; the loom pushes again."""
    try:
        resp = _transmit(state, token, method=method, body=body, name=name, sha=sha, replace=replace)
    except Exception:
        return "failed"
    return _judge(resp, delete=method == "DELETE")


def _where(home, token: str, result: str) -> Published:
    """Pick the URL to paste. A withheld lane does not hand back a dead cloud link."""
    from .config import load_config
    state = _gate(home)
    cloud = (state["brnrd_url"].rstrip("/") + "/p/" + token) if state else ""
    port = load_config(home.root).board_port
    local = f"http://127.0.0.1:{port}/p/{token}" if port else ""
    if result == "landed" and cloud:
        return Published(cloud, "", token, "", "")
    if result == "failed" and cloud:
        return Published(cloud, "", token, NOT_YET, "")
    if result == "withheld":
        if local:
            return Published(local, "", token, WITHHELD + "\n" + PHONE, "")
        return Published("", "", token, "", f"page: {WITHHELD} and the local board is off")
    if local:
        return Published(local, "", token, PHONE, "")
    return Published("", "", token, "", "page: no cloud gate is connected and the local board is off")


def _finish(home, token: str, result: str, name: str) -> Published:
    done = _where(home, token, result)
    return Published(done.url, name, token, done.note, done.problem)


def publish_file(home, room: Path, raw: str, name: str | None = None, *, replace: bool = False) -> Published:
    """Store ``raw``, keep the token when this thread and name already has one, and push.

    ``replace`` takes back what the link showed: the cloud deletes every earlier version, and
    the new body is the only thing under the link.
    """
    path = Path(os.path.expanduser(raw)).resolve()
    strand, thread = _room_thread(home, room)
    chosen = _name_of(path, name)
    sha, body = _store(home, path)
    facts = read_facts(home)
    previous = page_named(facts, thread, chosen)
    token = previous.token if previous is not None and not previous.revoked else secrets.token_urlsafe(32)
    made = _stamp()
    _record(home, strand, thread=thread, name=chosen, sha=sha, token=token, made=made, replace=replace)
    state = _gate(home)
    result = (_push(state, token, method="PUT", body=body, name=chosen, sha=sha, replace=replace)
              if state else "absent")
    return _finish(home, token, result, chosen)


def revoke_name(home, room: Path, name: str) -> Published:
    if not name_ok(name):
        raise PageError(f"page: {name!r} is not a page name")
    strand, thread = _room_thread(home, room)
    previous = page_named(read_facts(home), thread, name)
    if previous is None or previous.revoked:
        raise PageError(f"page: no page {name}")
    _record(home, strand, thread=thread, name=name, sha=previous.sha, token=previous.token,
            made=previous.made, revoked=True)
    state = _gate(home)
    result = _push(state, previous.token, method="DELETE") if state else "absent"
    # The dead link is not a thing to paste. The local fact is already revoked.
    extra = WITHHELD if result == "withheld" else NOT_YET if result == "failed" else ""
    note = "\n".join(line for line in (f"revoked {name}", extra) if line)
    return Published("", name, previous.token, note, "")


def report(published: Published) -> str:
    lines = [line for line in (published.url, published.note, published.problem) if line]
    return "\n".join(lines) + ("\n" if lines else "")


def classified(home) -> tuple[dict[str, Page], list[str]]:
    """Live pages by token, and tokens the cloud should no longer serve."""
    live: dict[str, Page] = {}
    dead: list[str] = []
    for page in fold_pages(read_facts(home)).values():
        if page.revoked or expired(page.made):
            dead.append(page.token)
        else:
            live[page.token] = page
    return live, dead


def pages_unsynced(home, sent: dict, gone: set) -> bool:
    """True when a live page's bytes are not the ones last pushed, or a dead token was not revoked there."""
    live, dead = classified(home)
    for token, page in live.items():
        if sent.get(token) != page.sha and _blob(home, page.sha) is not None:
            return True
    return any(token not in gone for token in dead)


def sync_cloud(home, state: dict, sent: dict, gone: set) -> None:
    """PUT each live page whose sha moved and DELETE each revoked or expired token.

    Raises on a non-2xx (404 on DELETE counts as done). The message names the
    route, not the token: the link is the key. A 451 carries ``status_code``
    so the pusher's withheld path sees it. A missing blob is skipped, not marked
    sent, so a later tick tries again.
    """
    if not state.get("brnrd_url") or not state.get("token"):
        return
    live, dead = classified(home)
    for token, page in live.items():
        if sent.get(token) == page.sha:
            continue
        body = _blob(home, page.sha)
        if body is None:
            continue
        resp = _transmit(state, token, method="PUT", body=body, name=page.name, sha=page.sha,
                         replace=page.replace)
        if not (200 <= resp.status_code < 300):
            err = RuntimeError(f"PUT /v1/daemons/pages -> {resp.status_code}")
            err.status_code = resp.status_code  # type: ignore[attr-defined]
            raise err
        sent[token] = page.sha
    for token in dead:
        if token in gone:
            continue
        resp = _transmit(state, token, method="DELETE")
        if resp.status_code == 404 or 200 <= resp.status_code < 300:
            gone.add(token)
            continue
        err = RuntimeError(f"DELETE /v1/daemons/pages -> {resp.status_code}")
        err.status_code = resp.status_code  # type: ignore[attr-defined]
        raise err


def main(argv: list[str]) -> int:
    parser = Parser(verb="page")
    parser.add_argument("path", nargs="?", help="an .html file, everything inline, at most 2 MB")
    parser.add_argument("--name", help="the slug; republishing the same thread and name keeps the token")
    parser.add_argument("--revoke", action="store_true", help="kill the token for --name")
    parser.add_argument("--replace", action="store_true",
                        help="the link shows only this: every earlier version is deleted")
    parser.add_argument("--room")
    args = parser.parse_args(argv)
    try:
        from .verbs_loom import _room
        room = _room(args.room)
        home = home_of_room(room)
        if args.revoke:
            if args.path:
                raise PageError("page: --revoke takes no file")
            if not args.name:
                raise PageError("page: --revoke needs --name")
            published = revoke_name(home, room, args.name)
        else:
            if not args.path:
                parser.error("a file is required")
            published = publish_file(home, room, args.path, args.name, replace=args.replace)
        if published.problem and not published.url:
            raise PageError(published.problem)
    except (PageError, ValueError, OSError) as exc:
        return refuse("page", exc)
    sys.stdout.write(report(published))
    return 0
