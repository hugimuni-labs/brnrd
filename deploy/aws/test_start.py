"""Launcher policy checks with synthetic settings."""

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from start import launch, shadow_app

HOST = "rehearsal.abc.eu-west-3.rds.amazonaws.com"
DSN = f"postgresql+psycopg://brnrd_app:synthetic@{HOST}/brnrd"
SHADOW = {"BRNRD_AWS_MODE": "shadow", "BRNRD_AWS_DB_HOST": HOST, "BRNRD_DATABASE_URL": DSN}


class LauncherTests(unittest.TestCase):
    def test_shadow_only_passes_runtime_paths_and_verified_dsn(self):
        args, env = launch({
            **SHADOW, "PATH": "/bin", "BRNRD_TELEGRAM_BOT_TOKEN": "synthetic",
            "AWS_ACCESS_KEY_ID": "synthetic", "PGHOSTADDR": "192.0.2.1",
        })
        self.assertIn("brnrd_aws_start:shadow_app", args)
        self.assertIn("127.0.0.1", args)
        self.assertEqual(set(env), {"PATH", "BRNRD_DATABASE_URL"})
        url = make_url(env["BRNRD_DATABASE_URL"])
        self.assertEqual(url.host, HOST)
        self.assertEqual(url.query["sslmode"], "verify-full")

    def test_invalid_mode_binding_or_dsn_fails_closed(self):
        for override in (
            {"BRNRD_AWS_MODE": ""}, {"BRNRD_AWS_MODE": "typo"}, {"BRNRD_AWS_DB_HOST": ""},
            {"BRNRD_AWS_DB_HOST": "live.abc.eu-west-3.rds.amazonaws.com"},
            {"BRNRD_DATABASE_URL": DSN + "?sslmode=disable"},
            {"BRNRD_DATABASE_URL": DSN.replace(HOST, HOST + ":5433")},
            {"BRNRD_DATABASE_URL": DSN.replace("brnrd_app", "brnrd_admin")},
            {"BRNRD_DATABASE_URL": "not-a-url"},
        ):
            with self.subTest(override=override), self.assertRaises(SystemExit):
                launch({**SHADOW, **override})

    def test_production_uses_normal_factory(self):
        args, env = launch({**SHADOW, "BRNRD_AWS_MODE": "production", "BRNRD_AWS_DB_HOST": "",
                            "BRNRD_TELEGRAM_AUTO_WEBHOOK": "0"})
        self.assertIn("brnrd:create_app", args)
        self.assertIn("0.0.0.0", args)
        self.assertEqual(env["BRNRD_TELEGRAM_AUTO_WEBHOOK"], "0")

    def test_shadow_serves_only_database_health_and_reports_connection_loss(self):
        with patch.dict("os.environ", {"BRNRD_DATABASE_URL": DSN}), \
             patch("brnrd.db.make_engine") as make_engine, \
             patch("brnrd.db.Base.metadata.create_all"), \
             patch("brnrd.migrations.run_startup_migrations"), \
             patch("brnrd.app.asyncio.create_task", side_effect=AssertionError("worker started")), \
             patch("brnrd.app._derive_messenger_identities", side_effect=AssertionError("provider called")):
            with TestClient(shadow_app()) as client:
                self.assertEqual(client.get("/healthz").status_code, 200)
                self.assertEqual(client.post("/v1/webhooks/telegram").status_code, 404)
                self.assertEqual(client.get("/openapi.json").status_code, 404)
                engine = make_engine.return_value
                engine.connect.side_effect = OperationalError(None, None, OSError())
                self.assertEqual(client.get("/healthz").status_code, 503)
