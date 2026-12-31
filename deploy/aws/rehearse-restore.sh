#!/usr/bin/env bash
# Use a private, disposable PostgreSQL cluster containing synthetic data only.
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
scratch=$(mktemp -d /tmp/brnrd-pg.XXXXXXXX)
trap 'pg_ctl -D "$scratch/data" -m immediate -w stop >/dev/null 2>&1 || true; rm -rf "$scratch"' EXIT

# Override inherited libpq connection parameters before issuing any SQL.
unset PGHOSTADDR PGSERVICE PGSERVICEFILE PGOPTIONS PGUSER PGPASSWORD PGDATABASE
export PGHOST="$scratch" PGPORT=5432
export LC_ALL=C
export BRNRD_TELEGRAM_AUTO_WEBHOOK=0
initdb -D "$scratch/data" --auth=trust --encoding=UTF8 --no-locale > "$scratch/init.log"
pg_ctl -D "$scratch/data" -l "$scratch/server.log" -o "-c listen_addresses= -k $scratch" -w start || { cat "$scratch/server.log" >&2; exit 1; }
createuser brnrd_app
createdb -O brnrd_app brnrd_source
createdb -O brnrd_app brnrd_target
createdb -O brnrd_app brnrd_rollback
export SYNTHETIC_APPLE_KEY=$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')

initialize_app() {
  BRNRD_DATABASE_URL="postgresql+psycopg://brnrd_app@/$1?host=$scratch" \
    PYTHONPATH="$root/src" python - "$2" <<'PY'
from datetime import datetime, timedelta, timezone
import os
import sys

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from brnrd import create_app
from brnrd.models import AppleRevocation

# These requests run without starting messenger or revocation workers.
app = create_app()
client = TestClient(app)
assert client.get("/healthz").json()["status"] == "ok"
assert client.get("/v1/stats/version").status_code == 200

cipher = Fernet(os.environ["SYNTHETIC_APPLE_KEY"].encode())
with app.state.SessionLocal() as db:
    if sys.argv[1] == "seed":
        db.add(AppleRevocation(
            id="synthetic-revocation",
            encrypted_token=cipher.encrypt(b"synthetic-token").decode(),
            expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=1),
        ))
        db.commit()
    else:
        row = db.get(AppleRevocation, "synthetic-revocation")
        assert cipher.decrypt(row.encrypted_token.encode()) == b"synthetic-token"
PY
}

initialize_app brnrd_source seed
psql -X -v ON_ERROR_STOP=1 -U brnrd_app -d brnrd_source <<'SQL'
CREATE TABLE restore_probe (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, payload bytea NOT NULL);
INSERT INTO restore_probe (payload) VALUES (decode('00017fff', 'hex'));
SQL

pg_dump -Fc --no-owner --no-acl -U brnrd_app -d brnrd_source -f "$scratch/source.dump"
pg_restore --single-transaction --exit-on-error --no-owner --no-acl \
  -U brnrd_app -d brnrd_target "$scratch/source.dump"
initialize_app brnrd_target verify

schema() {
  psql -X -At -v ON_ERROR_STOP=1 -U brnrd_app -d "$1" -c \
    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
}
diff -u <(schema brnrd_source) <(schema brnrd_target)
test "$(psql -X -At -U brnrd_app -d brnrd_target -c "SELECT encode(payload, 'hex') FROM restore_probe")" = 00017fff
test "$(psql -X -At -U brnrd_app -d brnrd_target -c "INSERT INTO restore_probe (payload) VALUES ('') RETURNING id" | head -n 1)" = 2
pg_dump -Fc --no-owner --no-acl -U brnrd_app -d brnrd_target -f "$scratch/reverse.dump"
pg_restore --single-transaction --exit-on-error --no-owner --no-acl \
  -U brnrd_app -d brnrd_rollback "$scratch/reverse.dump"
initialize_app brnrd_rollback verify
diff -u <(schema brnrd_target) <(schema brnrd_rollback)
test "$(psql -X -At -U brnrd_app -d brnrd_rollback -c 'SELECT max(id) FROM restore_probe')" = 2
echo 'PostgreSQL forward and reverse restores preserved app startup, encrypted data and post-cutover writes.'
