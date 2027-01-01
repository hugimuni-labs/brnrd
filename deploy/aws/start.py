"""Start the AWS backend or the isolated database rehearsal server."""

import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

CA_FILE = "/etc/brnrd/rds-ca.pem"


def database_url(value: str, expected_host: str | None = None) -> str:
    try:
        url = make_url(value)
        port = url.port
    except (ArgumentError, ValueError):
        raise SystemExit("Invalid PostgreSQL connection configuration") from None
    if (
        url.drivername != "postgresql+psycopg"
        or not url.host
        or not url.host.endswith(".eu-west-3.rds.amazonaws.com")
        or (expected_host is not None and (url.host != expected_host or port not in (None, 5432)))
        or not url.database
        or not url.username
        or url.username == "brnrd_admin"
        or not url.password
        or url.query
    ):
        raise SystemExit("Expected an RDS application connection URL without query overrides")
    return url.update_query_dict({
        "sslmode": "verify-full",
        "sslrootcert": CA_FILE,
    }).render_as_string(hide_password=False)


def launch(environ: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    mode = environ.get("BRNRD_AWS_MODE")
    expected_host = environ.get("BRNRD_AWS_DB_HOST")
    if mode == "shadow" and expected_host:
        # Keep only the runtime paths and the verified DB configuration.
        # The base image's baked frontend and installer settings are unused.
        child_env = {key: environ[key] for key in ("PATH", "LANG", "PYTHONUNBUFFERED") if key in environ}
        factory = "brnrd_aws_start:shadow_app"
    elif mode == "production" and expected_host == "":
        child_env = environ.copy()
        expected_host = None
        factory = "brnrd:create_app"
    else:
        raise SystemExit("Expected an explicit AWS deployment mode and matching database binding")
    child_env["BRNRD_DATABASE_URL"] = database_url(
        environ.get("BRNRD_DATABASE_URL", ""), expected_host
    )
    return [
        "uvicorn", factory, "--factory", "--app-dir", "/usr/local/bin",
        "--host", "127.0.0.1" if mode == "shadow" else "0.0.0.0", "--port", "8000"
    ], child_env


def shadow_app():
    from fastapi import FastAPI, Response
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError

    from brnrd import models  # noqa: F401 — register the same tables as the backend
    from brnrd.db import Base, make_engine
    from brnrd.migrations import run_startup_migrations

    engine = make_engine(os.environ["BRNRD_DATABASE_URL"])
    Base.metadata.create_all(engine)
    run_startup_migrations(engine)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    def healthz():
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return Response(status_code=503)
        return {"status": "ok", "service": "brnrd-shadow"}

    return app


if __name__ == "__main__":
    argv, child_env = launch(dict(os.environ))
    os.execvpe(argv[0], argv, child_env)
