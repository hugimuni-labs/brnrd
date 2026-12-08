"""A start with nothing to migrate must not lock a table the live revision reads.

deploy-gap, 2026-12-08: the startup migrations ran ``ALTER TABLE ... ADD
COLUMN IF NOT EXISTS`` (and ``CREATE INDEX IF NOT EXISTS``, ``DROP NOT NULL``)
on every start. Each takes its table lock before it finds nothing to do, so
one of them waiting on a long-poll's open read queued every later request on
that table: the old revision stopped answering while the new one had not yet
opened its port. Against a real Postgres (the thread's repro), main stalled a
fresh read past 5 s; with this change the read answers at once and a settled
start finishes in 0.04 s.

CI has no Postgres, so these tests drive the real migration functions
through a connection double that answers the catalog the way a settled
production database does, and assert what reaches it.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

from brnrd import migrations


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalar_one(self):
        return self._value

    def scalars(self):
        return iter(self._value or [])


class SettledCatalog:
    """Every table, column and index already exists, as in production."""

    ABSENT_COLUMNS = {("channel_routes", "paired_user_id")}

    def __init__(self) -> None:
        self.sent: list[str] = []

    def execute(self, statement, params=None):
        sql = str(statement)
        params = params or {}
        if "information_schema.tables" in sql:
            return _Result(1)
        if "pg_indexes" in sql:
            return _Result(1)
        if "information_schema.columns" in sql:
            if "SELECT is_nullable" in sql:
                return _Result("YES")
            if "is_nullable = 'YES'" in sql:  # required columns already NOT NULL
                return _Result([])
            if "SELECT data_type" in sql:
                column = params.get("column_name") or "response_ms"
                return _Result("bigint" if column == "response_ms" else "character varying")
            key = (params.get("table_name"), params.get("column_name"))
            return _Result(None if key in self.ABSENT_COLUMNS else 1)
        self.sent.append(" ".join(sql.split()))
        return _Result(0)


def _ddl(statements):
    return [s for s in statements if s.split(" ", 1)[0].upper() in {"ALTER", "CREATE", "DROP"}]


def test_a_settled_start_sends_no_ddl():
    conn = SettledCatalog()
    skipping = migrations._SkipSettled(conn)

    migrations._apply_migrations(skipping)

    assert _ddl(conn.sent) == []
    # The guard did real work: the shapes it knows were all seen and dropped.
    assert any("ADD COLUMN IF NOT EXISTS" in s for s in skipping.skipped)
    assert any("INDEX IF NOT EXISTS" in s for s in skipping.skipped)
    assert any("DROP NOT NULL" in s for s in skipping.skipped)
    assert any("CREATE TABLE IF NOT EXISTS" in s for s in skipping.skipped)


def test_a_missing_column_is_still_added():
    conn = SettledCatalog()
    conn.ABSENT_COLUMNS = SettledCatalog.ABSENT_COLUMNS | {("accounts", "home_trial_started_at")}

    migrations._apply_migrations(migrations._SkipSettled(conn))

    assert _ddl(conn.sent) == [
        "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS home_trial_started_at TIMESTAMP"
    ]


def test_an_unknown_shape_is_sent_as_written():
    conn = SettledCatalog()

    migrations._SkipSettled(conn).execute("ALTER TABLE events ALTER COLUMN response_ms TYPE BIGINT")

    assert conn.sent == ["ALTER TABLE events ALTER COLUMN response_ms TYPE BIGINT"]


class _PgError(Exception):
    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


class _Engine:
    """Fails its first ``failures`` transactions with ``sqlstate``."""

    class dialect:
        name = "postgresql"

    def __init__(self, failures, sqlstate):
        self.failures = failures
        self.sqlstate = sqlstate
        self.begun = 0
        self.statements: list[str] = []

    def begin(self):
        engine = self

        class _Tx:
            def __enter__(self):
                engine.begun += 1
                if engine.begun <= engine.failures:
                    raise OperationalError("SET", {}, _PgError(engine.sqlstate))
                conn = SettledCatalog()
                engine.statements = conn.sent
                return conn

            def __exit__(self, *exc):
                return False

        return _Tx()


def test_a_lock_timeout_rolls_back_and_retries():
    engine = _Engine(failures=2, sqlstate="55P03")
    pauses: list[float] = []

    migrations.run_startup_migrations(engine, sleep=pauses.append)

    assert engine.begun == 3
    assert pauses == [migrations.STARTUP_LOCK_PAUSE_S] * 2
    assert engine.statements[0] == f"SET LOCAL lock_timeout = {migrations.STARTUP_LOCK_TIMEOUT_MS}"


def test_a_lock_timeout_that_never_clears_fails_the_start():
    engine = _Engine(failures=10_000, sqlstate="55P03")

    with pytest.raises(OperationalError):
        migrations.run_startup_migrations(engine, sleep=lambda _s: None)

    assert engine.begun == migrations.STARTUP_LOCK_ATTEMPTS


def test_any_other_database_error_is_not_retried():
    engine = _Engine(failures=1, sqlstate="42703")  # undefined_column

    with pytest.raises(OperationalError):
        migrations.run_startup_migrations(engine, sleep=lambda _s: None)

    assert engine.begun == 1
