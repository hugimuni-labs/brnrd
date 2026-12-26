"""Startup migrations and the live revision's requests, on a real Postgres.

deploy-gap, 2026-12-08. The startup migrations run in ``create_app`` before
uvicorn opens the port, against the database the previous revision is still
serving. Two things went wrong there, and SQLite (the rest of the suite)
cannot show either, because it has no table locks:

- every start sent ``ADD COLUMN IF NOT EXISTS`` and friends, which lock their
  table before finding nothing to do; queued behind one open read, they
  stalled every later request on that table (brnrd#3067);
- a daemon's inbox long-poll held its auth read on ``tokens`` for the whole
  wait, so a start with a *real* change could never get its lock: measured,
  all 20 ``lock_timeout`` attempts failed behind one poller re-polling.

Runs against a throwaway server from ``pgserver`` (a wheel that bundles
Postgres, in the ``dev`` extra). Locally, skipped when the wheel is absent or
the host refuses the shared memory Postgres needs (macOS sandboxes do). On CI
(``CI`` set) either of those fails instead: a green run made of skips would
protect nothing, and SQLite cannot show this class of defect at all.
"""

from __future__ import annotations

import importlib
import os
import tempfile
import threading
import time

import pytest


def _unavailable(reason: str):
    if os.environ.get("CI"):
        pytest.fail(f"Postgres tests cannot run on CI: {reason}", pytrace=False)
    pytest.skip(reason, allow_module_level=True)


try:
    pgserver = importlib.import_module("pgserver")
    importlib.import_module("psycopg")
except ImportError as exc:
    _unavailable(f"missing {exc.name}")
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import brnrd.models  # noqa: E402,F401  (registers every table)
from brnrd import create_app, migrations  # noqa: E402
from brnrd.config import Settings  # noqa: E402
from brnrd.db import Base, make_engine  # noqa: E402
from brnrd.inbox import CapturingForwarder  # noqa: E402
from _helpers import approve_pair, brnrd_account_headers  # noqa: E402


@pytest.fixture(scope="module")
def pg_uri():
    root = tempfile.mkdtemp(prefix="brnrd-pg-")
    try:
        server = pgserver.get_server(root, cleanup_mode="delete")
    except Exception as exc:  # pragma: no cover - host-dependent
        _unavailable(f"no local Postgres: {type(exc).__name__}: {exc}")
    uri = server.get_uri().replace("postgresql://", "postgresql+psycopg://")
    yield uri
    server.cleanup()


@pytest.fixture()
def db(pg_uri):
    """A fresh, settled schema: what production looks like between deploys."""
    engine = make_engine(pg_uri)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    Base.metadata.create_all(engine)
    migrations.run_startup_migrations(engine)
    yield engine
    engine.dispose()


def _hold_reads(engine):
    """A session that has read every table and not ended its transaction."""
    conn = engine.connect()
    conn.begin()
    for table in Base.metadata.sorted_tables:
        conn.execute(text(f'SELECT 1 FROM "{table.name}" LIMIT 1'))
    return conn


def _timed_read(engine, budget_s=5.0):
    with engine.connect() as conn:
        conn.execute(text(f"SET statement_timeout = {int(budget_s * 1000)}"))
        started = time.monotonic()
        conn.execute(text("SELECT count(*) FROM accounts")).scalar_one()
        return time.monotonic() - started


def _start_in_thread(engine):
    outcome: dict = {}

    def run():
        try:
            migrations.run_startup_migrations(engine)
            outcome["ok"] = True
        except Exception as exc:  # pragma: no cover - reported by the assert
            outcome["error"] = repr(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def test_a_settled_start_waits_on_no_open_read(db):
    held = _hold_reads(db)
    try:
        thread, outcome = _start_in_thread(make_engine(db.url.render_as_string(hide_password=False)))
        thread.join(10)
        assert outcome == {"ok": True}
        assert _timed_read(db) < 1.0
    finally:
        held.close()


def test_a_real_change_never_stalls_the_live_revision_past_its_lock_timeout(db, monkeypatch):
    with db.begin() as conn:
        conn.execute(text("ALTER TABLE accounts DROP COLUMN home_trial_started_at"))
    monkeypatch.setattr(migrations, "STARTUP_LOCK_PAUSE_S", 0.2)
    held = _hold_reads(db)
    try:
        thread, outcome = _start_in_thread(make_engine(db.url.render_as_string(hide_password=False)))
        time.sleep(0.5)
        # Queued behind the migration's wait at most once, never for good.
        assert _timed_read(db) < migrations.STARTUP_LOCK_TIMEOUT_MS / 1000 + 1.0
    finally:
        held.close()
    thread.join(30)
    assert outcome == {"ok": True}
    assert migrations._column_exists(db.connect(), "accounts", "home_trial_started_at")


def _daemon_client(pg_uri, **settings_kw):
    settings = Settings(
        database_url=pg_uri,
        **{"inbox_long_poll_max_s": 3.0, "inbox_poll_interval_s": 0.05, **settings_kw},
    )
    client = TestClient(create_app(settings, forwarder=CapturingForwarder()))
    headers = brnrd_account_headers(client.app, login="pg", email="pg@example.com")
    repo = client.post("/v1/accounts/repos", json={"repo_full_name": "Gurio/pg"}, headers=headers)
    assert repo.status_code == 201, repo.text
    pair = client.post("/v1/accounts/pair").json()
    approve = approve_pair(
        client,
        pair["pair_code"],
        {"repo_id": repo.json()["repo_id"], "approve_secret": pair["approve_secret"]},
        headers=headers,
    )
    assert approve.status_code == 200, approve.text
    token = client.get(
        f"/v1/accounts/pair/{pair['pair_code']}", params={"poll_secret": pair["poll_secret"]}
    ).json()["daemon_token"]
    return client, {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def app_client(db, pg_uri):
    return _daemon_client(pg_uri)


def _locked_relations(engine) -> set[str]:
    """Tables some *other* session holds a granted lock on right now."""
    with engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    "SELECT c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
                    "WHERE l.pid <> pg_backend_pid() AND c.relkind = 'r' AND l.granted"
                )
            ).scalars()
        )


def _locks_seen_while_waiting(engine, request_thread, reached_wait, *, samples=10, every_s=0.1):
    """Every table locked by another session, sampled while the request waits.

    Starts only once ``reached_wait()`` says the request is inside its wait
    (never after a guessed sleep), and every sample counts only if the
    request thread is still alive after it, so a request that finished
    early cannot read as a clean wait.
    """
    deadline = time.monotonic() + 15.0
    while not reached_wait():
        assert request_thread.is_alive(), "the request ended before reaching its wait"
        assert time.monotonic() < deadline, "the request never reached its wait"
        time.sleep(0.02)
    seen: list[set[str]] = []
    for _ in range(samples):
        seen.append(_locked_relations(engine))
        assert request_thread.is_alive(), "the request stopped waiting before the samples ended"
        time.sleep(every_s)
    return seen


def test_a_waiting_inbox_long_poll_holds_no_lock_on_tokens(app_client, db, monkeypatch):
    from brnrd import inbox as inbox_service

    client, daemon = app_client
    entered = threading.Event()
    real_long_poll = inbox_service.long_poll_many

    async def marked_long_poll(*args, **kwargs):
        entered.set()
        return await real_long_poll(*args, **kwargs)

    monkeypatch.setattr(inbox_service, "long_poll_many", marked_long_poll)
    done: dict = {}

    def poll():
        done["status"] = client.get(
            "/v1/daemons/inbox", params={"since": 0, "wait": 4.0}, headers=daemon
        ).status_code

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    seen = _locks_seen_while_waiting(db, thread, entered.is_set)
    thread.join(15)
    assert done == {"status": 200}
    # The poll's own short reads lock ``events`` for a moment; the defect
    # was the auth read on ``tokens`` held through the whole wait.
    assert not any("tokens" in sample for sample in seen), f"tokens held while waiting: {seen}"


def test_a_held_refusal_holds_no_lock_on_tokens(db, pg_uri):
    from datetime import datetime, timedelta

    from brnrd import home_access

    client, daemon = _daemon_client(pg_uri, home_gate_hold_s=4.0)
    with db.begin() as conn:  # a free account whose trial ended: the gate refuses and holds
        conn.execute(
            text("UPDATE accounts SET home_trial_started_at = :t, tier = 'free'"),
            {"t": datetime.utcnow() - timedelta(days=30)},
        )
    done: dict = {}

    def poll():
        done["status"] = client.put("/v1/daemons/activity", headers=daemon, json={"records": []}).status_code

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    seen = _locks_seen_while_waiting(db, thread, lambda: home_access._holds_open > 0)
    thread.join(15)
    assert done == {"status": 429}
    assert not any("tokens" in sample for sample in seen), f"tokens held while held: {seen}"


def test_a_real_change_on_tokens_lands_while_daemons_long_poll_back_to_back(db, pg_uri, monkeypatch):
    """The measured starvation, through the app.

    A waiting long-poll held its auth read on ``tokens`` (and only there), so
    a migration with a real change to ``tokens`` met an open read at every
    attempt: three staggered pollers re-polling at once beat all of them.
    No migration touches ``tokens`` today (the #2523 one was reverted); this
    is the next one.

    Scaled down with production's shape kept: a poll (8 s here, 25 s live)
    outlasts the lock wait (1 s here, 3 s live), so a lock queued behind a
    waiting poll times out instead of riding out its tail.
    """
    client, daemon = _daemon_client(pg_uri, inbox_long_poll_max_s=8.0)
    real_change = "ALTER TABLE tokens ADD COLUMN IF NOT EXISTS last_used_at TIMESTAMP"
    monkeypatch.setattr(migrations, "_apply_migrations", lambda conn: conn.execute(text(real_change)))
    monkeypatch.setattr(migrations, "STARTUP_LOCK_TIMEOUT_MS", 1000)
    monkeypatch.setattr(migrations, "STARTUP_LOCK_ATTEMPTS", 5)
    monkeypatch.setattr(migrations, "STARTUP_LOCK_PAUSE_S", 0.2)
    stop = threading.Event()

    def poller():
        while not stop.is_set():
            client.get("/v1/daemons/inbox", params={"since": 0, "wait": 8.0}, headers=daemon)

    pollers = [threading.Thread(target=poller, daemon=True) for _ in range(3)]
    for p in pollers:
        p.start()
        time.sleep(8.0 / 3)  # staggered: some poll always has seconds left to wait
    try:
        migrations.run_startup_migrations(make_engine(db.url.render_as_string(hide_password=False)))
    finally:
        stop.set()
        for p in pollers:
            p.join(15)
    with db.connect() as conn:
        assert migrations._column_exists(conn, "tokens", "last_used_at")


def test_identities_backfill_lands_on_the_old_schema_and_rolls_back(db):
    """server-ui sign-in.md PR 1, on the schema production has today.

    Production's ``accounts`` has ``github_id``/``github_login`` NOT NULL and
    no ``account_identities``. A start of this revision must make both
    nullable, create the table, write one ``github`` row per live account and
    none for an erased one, and stay that way on the next start (the old
    tightening loop must not set NOT NULL again). Then the rollback the PR
    names must run: drop the table, set the columns NOT NULL again.
    """
    with db.begin() as conn:
        # Reproduce the older schema without the later Apple identity tables.
        conn.execute(text("DROP TABLE apple_credentials, apple_signins, apple_revocations"))
        conn.execute(text("DROP TABLE account_identities"))
        conn.execute(text("ALTER TABLE accounts ALTER COLUMN github_id SET NOT NULL"))
        conn.execute(text("ALTER TABLE accounts ALTER COLUMN github_login SET NOT NULL"))
    from datetime import datetime

    from sqlalchemy.orm import Session

    from brnrd.models import Account

    with Session(db) as session:
        session.add(Account(id="acc_live", github_id="11", github_login="live"))
        session.add(Account(id="acc_gone", github_id="deleted-0123", github_login="", deleted_at=datetime(2026, 1, 1)))
        session.commit()

    Base.metadata.create_all(db)
    migrations.run_startup_migrations(db)
    migrations.run_startup_migrations(db)

    with db.connect() as conn:
        assert migrations._column_nullable(conn, "accounts", "github_id")
        assert migrations._column_nullable(conn, "accounts", "github_login")
        rows = conn.execute(text("SELECT account_id, provider, subject FROM account_identities")).all()
        assert [tuple(r) for r in rows] == [("acc_live", "github", "11")]

    with db.begin() as conn:
        # Reproduce the older schema without the later Apple identity tables.
        conn.execute(text("DROP TABLE apple_credentials, apple_signins, apple_revocations"))
        conn.execute(text("DROP TABLE account_identities"))
        conn.execute(text("ALTER TABLE accounts ALTER COLUMN github_id SET NOT NULL"))
        conn.execute(text("ALTER TABLE accounts ALTER COLUMN github_login SET NOT NULL"))
    with db.connect() as conn:
        assert not migrations._table_exists(conn, "account_identities")
        assert not migrations._column_nullable(conn, "accounts", "github_id")


def test_board_alert_batch_claim_returns_each_ref_once(db):
    from types import SimpleNamespace

    from sqlalchemy.orm import Session

    from brnrd.models import Account
    from brnrd.platforms.apns import claim_board_alerts

    alerts = [("w-question", "ask"), ("wish.result:delivered", "delivery")]
    index = {
        "parts": {"thread/inbox": "ready"},
        "ios_alerts": {ref: {"kind": kind, "thread": "inbox"} for ref, kind in alerts},
    }
    held = {"thread/inbox": SimpleNamespace(hash="ready")}
    with Session(db) as session:
        session.add(Account(id="acc_alerts", github_id="219", github_login="alerts"))
        session.commit()
        assert claim_board_alerts(session, "acc_alerts", index, held) == alerts
        session.commit()
    with Session(db) as session:
        assert claim_board_alerts(session, "acc_alerts", index, held) == []
