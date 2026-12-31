"""Enforce certificate-verified RDS TLS before the app can start."""

import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def database_url(value: str) -> str:
    try:
        url = make_url(value)
    except ArgumentError:
        raise SystemExit("Invalid PostgreSQL connection configuration") from None
    if (
        url.drivername != "postgresql+psycopg"
        or not url.host
        or not url.host.endswith(".eu-west-3.rds.amazonaws.com")
        or not url.database
        or url.username in (None, "brnrd_admin")
        or not url.password
        or url.query
    ):
        raise SystemExit("Expected an RDS application connection URL without query overrides")
    return url.update_query_dict({
        "sslmode": "verify-full",
        "sslrootcert": "/etc/brnrd/rds-ca.pem",
    }).render_as_string(hide_password=False)


if __name__ == "__main__":
    os.environ["BRNRD_DATABASE_URL"] = database_url(os.environ.get("BRNRD_DATABASE_URL", ""))
    os.execvp("uvicorn", [
        "uvicorn", "brnrd:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"
    ])
