"""The "Try it free" relay for the browser handoff, through create_app.

Every test runs the production FastAPI app (``create_app``) with a local
OpenAI-compatible upstream stub. The stub records each request so a test can
prove what left this server: fixed model, fixed path, clamped max_tokens,
server-side key only. Nothing here reaches Otari or holds a real key.
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from brnrd.app import create_app
from brnrd.config import Settings
from brnrd.handoff_relay import (
    CALL_RESERVE_MICROS,
    FIXED_MODEL,
    MAX_RUNS_PER_VISITOR_DAY,
    HandoffRelayStore,
)
from brnrd.spa import HANDOFF_PEER_ORIGIN

KEY = "otk_v1_eu_RELAY_SECRET_CANARY_4f1c9a"
ORIGIN = HANDOFF_PEER_ORIGIN
RELAY_PATH = "/v1/demos/handoff/relay/chat/completions"
VISITOR = "visitor-aaaaaaaa"
RUN = "run-bbbbbbbbbb"


class Upstream:
    """Loopback OpenAI-compatible SSE stub, recording every request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.usage: dict = {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "total_tokens": 140,
        }
        self.include_usage = True
        self.status = 200
        self.error_body = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length)
                outer.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": json.loads(raw),
                    }
                )
                if outer.status >= 400:
                    data = outer.error_body.encode("utf-8")
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                chunks = [
                    b'data: {"id":"stub","choices":[{"delta":{"content":"Hello"}}]}\n\n'
                ]
                if outer.include_usage:
                    chunks.append(
                        b"data: "
                        + json.dumps({"id": "stub", "choices": [], "usage": outer.usage}).encode()
                        + b"\n\n"
                    )
                chunks.append(b"data: [DONE]\n\n")
                data = b"".join(chunks)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/api/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def upstream():
    stub = Upstream()
    yield stub
    stub.close()


def _app(upstream: Upstream, **overrides):
    options = {
        "database_url": "sqlite://",
        "telegram_auto_webhook": False,
        "handoff_relay_enabled": True,
        "handoff_relay_key": KEY,
        "handoff_relay_upstream_base": upstream.base,
    }
    options.update(overrides)
    return create_app(Settings(**options))


def _post(client: TestClient, body: dict | None = None, **kwargs):
    payload = (
        {
            "model": FIXED_MODEL,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "max_tokens": 512,
        }
        if body is None
        else body
    )
    headers = {
        "Origin": ORIGIN,
        "X-Handoff-Visitor": VISITOR,
        "X-Handoff-Run": RUN,
    }
    headers.update(kwargs.pop("headers", {}))
    return client.post(RELAY_PATH, json=payload, headers=headers, **kwargs)


def test_kill_switch_off_or_missing_key_answers_503_with_cors(upstream):
    for overrides in (
        {"handoff_relay_enabled": False},
        {"handoff_relay_key": ""},
    ):
        app = _app(upstream, **overrides)
        with TestClient(app) as client:
            response = _post(client)
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("text/plain")
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert "switched off" in response.text
        assert upstream.requests == []


def test_successful_call_cors_server_key_only_model_and_path_forced(upstream):
    app = _app(upstream)
    with TestClient(app) as client:
        body = {
            "model": FIXED_MODEL,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "max_tokens": 512,
            "tools": [
                {
                    "type": "function",
                    "function": {"name": "website_save_handoff", "parameters": {}},
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": "website_save_handoff"}},
        }
        response = _post(
            client,
            body,
            headers={"Authorization": "Bearer VISITOR_CANARY_MUST_NOT_FORWARD"},
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in response.headers
    assert "set-cookie" not in response.headers
    assert "Hello" in response.text
    assert KEY not in response.text
    assert "VISITOR_CANARY_MUST_NOT_FORWARD" not in response.text
    assert len(upstream.requests) == 1
    sent = upstream.requests[0]
    assert sent["path"] == "/api/v1/chat/completions"
    assert sent["headers"]["authorization"] == f"Bearer {KEY}"
    assert "VISITOR_CANARY_MUST_NOT_FORWARD" not in json.dumps(sent["headers"])
    assert sent["body"] == {
        "model": FIXED_MODEL,
        "messages": body["messages"],
        "stream": True,
        "max_tokens": 512,
        "tools": body["tools"],
        "tool_choice": body["tool_choice"],
    }


def test_preflight_and_origin_rules_allow_only_the_pages_origin(upstream):
    app = _app(upstream)
    with TestClient(app) as client:
        preflight = client.options(RELAY_PATH, headers={"Origin": ORIGIN})
        wrong_preflight = client.options(
            RELAY_PATH, headers={"Origin": "https://evil.example"}
        )
        wrong_post = _post(client, headers={"Origin": "https://evil.example"})
        no_origin = client.post(
            RELAY_PATH,
            json={
                "model": FIXED_MODEL,
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
            headers={"X-Handoff-Visitor": VISITOR, "X-Handoff-Run": RUN},
        )
    assert preflight.status_code == 204
    assert preflight.headers["access-control-allow-origin"] == ORIGIN
    assert preflight.headers["access-control-allow-methods"] == "POST, OPTIONS"
    allowed_headers = preflight.headers["access-control-allow-headers"]
    assert "Content-Type" in allowed_headers
    assert "X-Handoff-Visitor" in allowed_headers
    assert "X-Handoff-Run" in allowed_headers
    assert "Authorization" not in allowed_headers
    assert "access-control-allow-credentials" not in preflight.headers
    assert wrong_preflight.status_code == 403
    assert "access-control-allow-origin" not in wrong_preflight.headers
    assert wrong_post.status_code == 403
    assert "access-control-allow-origin" not in wrong_post.headers
    assert no_origin.status_code == 200
    assert "access-control-allow-origin" not in no_origin.headers
    assert len(upstream.requests) == 1


@pytest.mark.parametrize(
    "body,needle",
    [
        ({"messages": [{"role": "user", "content": "hi"}], "temperature": 2}, "Unsupported request field"),
        ({"model": "alibaba/qwen3-14b", "messages": [{"role": "user", "content": "hi"}]}, "fixed demo model"),
        ({"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}], "stream": False}, "stream must be true"),
        ({"model": FIXED_MODEL, "messages": []}, "messages"),
        ({"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}], "max_tokens": "2048"}, "max_tokens"),
        ({"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}], "max_tokens": True}, "max_tokens"),
        ({"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}], "tools": "x"}, "tools"),
        ({"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}], "tool_choice": 1}, "tool_choice"),
    ],
)
def test_request_fields_are_strictly_allowlisted(upstream, body, needle):
    app = _app(upstream)
    with TestClient(app) as client:
        response = _post(client, body)
    assert response.status_code == 400
    assert needle in response.text
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert upstream.requests == []


def test_missing_ids_and_oversized_body_are_refused_before_upstream(upstream):
    app = _app(upstream)
    with TestClient(app) as client:
        missing = client.post(
            RELAY_PATH,
            json={"model": FIXED_MODEL, "messages": [{"role": "user", "content": "hi"}]},
            headers={"Origin": ORIGIN},
        )
        bad_id = _post(client, headers={"X-Handoff-Run": "short"})
        huge = _post(
            client,
            {
                "model": FIXED_MODEL,
                "messages": [{"role": "user", "content": "x" * 70_000}],
                "stream": True,
            },
        )
    assert missing.status_code == 400
    assert bad_id.status_code == 400
    assert huge.status_code == 413
    assert upstream.requests == []


def test_max_tokens_is_clamped_and_defaults_to_2048(upstream):
    app = _app(upstream)
    with TestClient(app) as client:
        for requested, sent in ((4096, 2048), (64, 128), (1500, 1500), (None, 2048)):
            body = {
                "model": FIXED_MODEL,
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            }
            if requested is not None:
                body["max_tokens"] = requested
            assert _post(client, body).status_code == 200
    assert [r["body"]["max_tokens"] for r in upstream.requests] == [2048, 128, 1500, 2048]


def test_twelve_calls_per_run_and_three_runs_per_visitor_per_day(upstream):
    app = _app(upstream)
    with TestClient(app) as client:
        for run_index in range(MAX_RUNS_PER_VISITOR_DAY):
            for _ in range(12):
                assert _post(client, headers={"X-Handoff-Run": f"run-{run_index}-aaaaaaaa"}).status_code == 200
            over = _post(client, headers={"X-Handoff-Run": f"run-{run_index}-aaaaaaaa"})
            assert over.status_code == 429
            assert "12 free model calls" in over.text
        fourth = _post(client, headers={"X-Handoff-Run": "run-3-aaaaaaaa"})
        assert fourth.status_code == 429
        assert "used today's free runs" in fourth.text
        other = _post(client, headers={"X-Handoff-Visitor": "visitor-cccccccc"})
        assert other.status_code == 200
    assert len(upstream.requests) == MAX_RUNS_PER_VISITOR_DAY * 12 + 1


def test_daily_budget_reserves_settles_and_stops(upstream):
    app = _app(upstream, handoff_relay_daily_usd=0.005)
    with TestClient(app) as client:
        # prompt 100 / completion 40 at 0.15 / 0.45 micro-USD per token = 33.
        for _ in range(3):
            assert _post(client).status_code == 200
        snapshot = app.state.handoff_relay.snapshot()
        assert snapshot["spent_micros"] == 99
        assert snapshot["daily_budget_micros"] == 5000
        # Without a usage chunk the full reservation stands: 99 + 4000 fits,
        # the next 4000 does not.
        upstream.include_usage = False
        assert _post(client).status_code == 200
        assert app.state.handoff_relay.snapshot()["spent_micros"] == 4099
        stopped = _post(client)
        assert stopped.status_code == 429
        assert "allowance is used up" in stopped.text
    assert len(upstream.requests) == 4


def test_upstream_failure_is_sanitized_releases_reservation_and_never_logs_key(
    upstream, caplog
):
    upstream.status = 500
    upstream.error_body = json.dumps({"error": f"invalid credential {KEY} for upstream"})
    app = _app(upstream, handoff_relay_daily_usd=0.004)
    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            failed = _post(client)
            assert failed.status_code == 502
            assert failed.headers["access-control-allow-origin"] == ORIGIN
            assert failed.headers["content-type"].startswith("text/plain")
            assert KEY not in failed.text
            assert "could not reach the model" in failed.text
            assert app.state.handoff_relay.snapshot()["spent_micros"] == 0
            upstream.status = 200
            upstream.error_body = ""
            ok = _post(client)
            assert ok.status_code == 200
    assert KEY not in caplog.text
    assert "[credential redacted]" in caplog.text
    assert KEY not in ok.text
    assert "handoff relay call settled" in caplog.text


def test_normal_call_logs_never_contain_the_key(upstream, caplog):
    app = _app(upstream)
    with caplog.at_level(logging.DEBUG):
        with TestClient(app) as client:
            assert _post(client).status_code == 200
    assert KEY not in caplog.text
    assert "handoff relay call settled" in caplog.text


def test_usage_cost_field_is_used_when_supplied(upstream):
    upstream.usage = {"prompt_tokens": 10, "completion_tokens": 10, "cost": 0.0009}
    app = _app(upstream)
    with TestClient(app) as client:
        assert _post(client).status_code == 200
    # reported cost 900 micros beats computed 6; the larger is kept.
    assert app.state.handoff_relay.snapshot()["spent_micros"] == 900


def test_store_day_rollover_resets_counters():
    day = ["2026-12-16"]
    store = HandoffRelayStore(0.30, day=lambda: day[0])
    ticket, reason = store.reserve("visitor-aaaaaaaa", "run-aaaaaaaa")
    assert ticket is not None and reason == ""
    store.settle(ticket, 33)
    assert store.snapshot()["spent_micros"] == 33
    day[0] = "2026-12-17"
    assert store.snapshot()["spent_micros"] == 0
    assert store.snapshot()["runs"] == 0
    assert CALL_RESERVE_MICROS == 4000
