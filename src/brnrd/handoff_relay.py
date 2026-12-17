"""Server-side "Try it free" relay for the browser client-brief handoff.

The handoff page lives on GitHub Pages and, without a key, shows a scripted
replay. A visitor with their own Otari key calls Otari directly from the
browser (the own-key mode). This router is the other free path: the page
calls this server on brnrd.dev with no key at all, and the server forwards
one fixed model on one fixed upstream with the operator's key held in the
container's environment. The key never reaches the browser, a response, a
log line or a trace.

Contract, all enforced here rather than in the page:

- One upstream: ``<BRNRD_HANDOFF_RELAY_UPSTREAM>/chat/completions`` (default
  ``https://eu.api.otari.ai/api/v1``), POST only.
- One model: ``alibaba/qwen3.8-flash``. A request naming another model is
  refused; the upstream body is built here, never forwarded as received.
- Only the fields the entry sends: ``model``, ``messages``, ``stream``
  (must be true), ``max_tokens`` (clamped to 128..2048), ``tools`` (up to
  12) and ``tool_choice``. Any other top-level field is refused. A client
  ``Authorization`` header is dropped; the upstream sees only this server's
  key.
- Limits: 12 calls per run, 3 runs per visitor per UTC day, and a daily
  server-side budget (``BRNRD_HANDOFF_RELAY_DAILY_USD``, default 0.30 USD).
  Each call reserves ``CALL_RESERVE_MICROS`` before it is forwarded and is
  settled to its real token cost when the stream carries usage. 0.30 USD a
  day is 9.90 USD over the 33 days from 2026-12-17 through 2027-01-18,
  inside the 10 USD Otari voucher, even if drained daily.
- Kill switch: the relay answers 503 unless ``BRNRD_HANDOFF_RELAY`` is
  truthy *and* ``BRNRD_HANDOFF_RELAY_KEY`` is set. Own-key mode is a direct
  browser call and does not touch this route.
- CORS: only ``BRNRD_HANDOFF_RELAY_ORIGIN`` (default: the Pages origin the
  runtime is served from, ``https://hugimuni-labs.github.io``). No
  credentials, no cookies.

Counters are in-process memory: one container instance enforces them, a
restart resets them, and the Otari key's own daily cap is the backstop.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from .spa import HANDOFF_PEER_ORIGIN

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/demos/handoff/relay", tags=["handoff"])

FIXED_MODEL = "alibaba/qwen3.8-flash"
UPSTREAM_DEFAULT_BASE = "https://eu.api.otari.ai/api/v1"
MAX_RUN_CALLS = 12
MAX_RUNS_PER_VISITOR_DAY = 3
MAX_BODY_BYTES = 65_536
MAX_MESSAGES = 40
MAX_TOOLS = 12
MAX_TOKENS_MIN = 128
MAX_TOKENS_MAX = 2048
MAX_TOKENS_DEFAULT = 2048

# Conservative prices, micro-USD per token (USD per million tokens: 0.15 in,
# 0.45 out). The 2026-12-16 real-key pass measured about 0.113 in and 0.382
# out on alibaba/qwen3.8-flash; rounding up keeps the budget on the safe side.
PRICE_IN_MICROS_PER_TOKEN = 0.15
PRICE_OUT_MICROS_PER_TOKEN = 0.45
# One call may carry up to MAX_BODY_BYTES of prompt and MAX_TOKENS_MAX of
# completion; at the prices above the worst case is under 0.0034 USD.
CALL_RESERVE_MICROS = 4000
DEFAULT_DAILY_BUDGET_USD = 0.30

REQUEST_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)

ALLOWED_FIELDS = frozenset({"model", "messages", "stream", "max_tokens", "tools", "tool_choice"})
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MAX_VISITORS_PER_DAY = 20_000

_MESSAGES = {
    "kill": (
        "Try it free is switched off right now. "
        "Use your own key in AI model settings or the scripted replay."
    ),
    "run": (
        "This run has used its 12 free model calls. "
        "Clear the local run to start a new one, or use your own key."
    ),
    "visitor": (
        "This browser has used today's free runs. "
        "Try again tomorrow, use your own key, or use the scripted replay."
    ),
    "budget": (
        "The free shared allowance is used up for today. "
        "Try again tomorrow, use your own key, or use the scripted replay."
    ),
    "upstream": (
        "The free relay could not reach the model. "
        "Try again shortly, use your own key, or use the scripted replay."
    ),
}


@dataclass
class _RunUse:
    calls: int = 0


@dataclass
class _VisitorUse:
    runs: dict[str, _RunUse] = field(default_factory=dict)


@dataclass(frozen=True)
class _Ticket:
    visitor: str
    run: str
    reserved_micros: int


def _utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


class HandoffRelayStore:
    """Daily call, run and budget counters for the free relay.

    A call is counted against its run and visitor as soon as it is accepted;
    a rejected call changes nothing. Reservation happens before the upstream
    request leaves, so concurrent streams cannot overspend the daily budget.
    """

    def __init__(
        self,
        daily_budget_usd: float = DEFAULT_DAILY_BUDGET_USD,
        *,
        max_run_calls: int = MAX_RUN_CALLS,
        max_runs_per_visitor_day: int = MAX_RUNS_PER_VISITOR_DAY,
        reserve_micros: int = CALL_RESERVE_MICROS,
        day=_utc_day,
    ) -> None:
        self.daily_budget_micros = max(0, int(round(daily_budget_usd * 1_000_000)))
        self.max_run_calls = max_run_calls
        self.max_runs_per_visitor_day = max_runs_per_visitor_day
        self.reserve_micros = reserve_micros
        self._day = day
        self._lock = threading.Lock()
        self._current_day = day()
        self._spent_micros = 0
        self._visitors: dict[str, _VisitorUse] = {}

    def reset(self) -> None:
        """Test seam: forget every counter."""
        with self._lock:
            self._current_day = self._day()
            self._spent_micros = 0
            self._visitors.clear()

    def _roll(self) -> None:
        today = self._day()
        if today != self._current_day:
            self._current_day = today
            self._spent_micros = 0
            self._visitors.clear()

    def reserve(self, visitor: str, run: str) -> tuple[_Ticket | None, str]:
        with self._lock:
            self._roll()
            use = self._visitors.get(visitor)
            if use is None:
                if len(self._visitors) >= _MAX_VISITORS_PER_DAY:
                    return None, "visitor"
                use = _VisitorUse()
                self._visitors[visitor] = use
            run_use = use.runs.get(run)
            if run_use is None:
                if len(use.runs) >= self.max_runs_per_visitor_day:
                    return None, "visitor"
                run_use = _RunUse()
            if run_use.calls >= self.max_run_calls:
                return None, "run"
            if self._spent_micros + self.reserve_micros > self.daily_budget_micros:
                return None, "budget"
            use.runs[run] = run_use
            run_use.calls += 1
            self._spent_micros += self.reserve_micros
            return _Ticket(visitor, run, self.reserve_micros), ""

    def settle(self, ticket: _Ticket, actual_micros: int | None) -> None:
        """Replace the reservation with the measured cost.

        ``actual_micros is None`` (no usage chunk seen) keeps the whole
        reservation, which can only overstate spend, never understate it.
        """
        with self._lock:
            self._roll()
            if actual_micros is None:
                return
            delta = max(0, int(actual_micros)) - ticket.reserved_micros
            self._spent_micros = max(0, self._spent_micros + delta)

    def release(self, ticket: _Ticket) -> None:
        """Give the reservation back after a failure that never streamed."""
        with self._lock:
            self._roll()
            self._spent_micros = max(0, self._spent_micros - ticket.reserved_micros)

    def snapshot(self) -> dict[str, object]:
        """Test seam: current counters, never identities from a response."""
        with self._lock:
            self._roll()
            return {
                "day": self._current_day,
                "spent_micros": self._spent_micros,
                "daily_budget_micros": self.daily_budget_micros,
                "visitors": len(self._visitors),
                "runs": sum(len(v.runs) for v in self._visitors.values()),
            }


def relay_origin(settings) -> str:
    return settings.handoff_relay_origin or HANDOFF_PEER_ORIGIN


def _cors(origin: str, allowed: str) -> dict[str, str]:
    headers = {"Cache-Control": "no-store"}
    if origin and origin == allowed:
        headers["Access-Control-Allow-Origin"] = allowed
        headers["Vary"] = "Origin"
    return headers


def _refuse(status: int, message: str, headers: dict[str, str]) -> PlainTextResponse:
    return PlainTextResponse(message, status_code=status, headers=headers)


def _sanitize(text: str, key: str) -> str:
    if not key:
        return text
    return text.replace(key, "[credential redacted]")


def _usage_micros(usage: dict) -> int | None:
    """Token cost of one upstream call from its ``usage`` object.

    A numeric USD cost field, when the upstream supplies one, is preferred
    and the computed token price is a floor. Without token counts the call
    has no measured cost and the whole reservation stands.
    """
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    computed: int | None = None
    if (
        isinstance(prompt, (int, float))
        and not isinstance(prompt, bool)
        and isinstance(completion, (int, float))
        and not isinstance(completion, bool)
    ):
        computed = int(
            round(
                max(0, prompt) * PRICE_IN_MICROS_PER_TOKEN
                + max(0, completion) * PRICE_OUT_MICROS_PER_TOKEN
            )
        )
    reported: int | None = None
    for name in ("cost", "cost_usd", "total_cost", "total_cost_usd"):
        value = usage.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            reported = int(round(value * 1_000_000))
            break
    if reported is not None:
        return max(reported, computed or 0)
    return computed


def _validated_upstream_body(payload: object) -> tuple[dict | None, str]:
    """The upstream request built from the allowed fields, or an error."""
    if not isinstance(payload, dict):
        return None, "Request body must be a JSON object."
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        return None, f"Unsupported request field: {unknown[0]}."
    model = payload.get("model", FIXED_MODEL)
    if model != FIXED_MODEL:
        return None, f"Only the fixed demo model {FIXED_MODEL} is served."
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > MAX_MESSAGES:
        return None, f"messages must be a non-empty array of at most {MAX_MESSAGES} entries."
    if not all(isinstance(item, dict) for item in messages):
        return None, "messages entries must be objects."
    if payload.get("stream", True) is not True:
        return None, "stream must be true."
    max_tokens = payload.get("max_tokens", MAX_TOKENS_DEFAULT)
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
        return None, "max_tokens must be a positive integer."
    max_tokens = max(MAX_TOKENS_MIN, min(MAX_TOKENS_MAX, max_tokens))
    body: dict = {
        "model": FIXED_MODEL,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
    }
    tools = payload.get("tools")
    if tools is not None:
        if not isinstance(tools, list) or len(tools) > MAX_TOOLS:
            return None, f"tools must be an array of at most {MAX_TOOLS} entries."
        if tools:
            body["tools"] = tools
    tool_choice = payload.get("tool_choice")
    if tool_choice is not None:
        string_ok = isinstance(tool_choice, str) and tool_choice in {"auto", "none", "required"}
        object_ok = (
            isinstance(tool_choice, dict)
            and set(tool_choice) <= {"type", "function"}
            and isinstance(tool_choice.get("function"), dict)
            and isinstance(tool_choice["function"].get("name"), str)
        )
        if not (string_ok or object_ok):
            return None, "tool_choice must be auto, none, required or a named function."
        body["tool_choice"] = tool_choice
    return body, ""


@router.options("/chat/completions")
def chat_completions_preflight(request: Request) -> Response:
    allowed = relay_origin(request.app.state.settings)
    origin = request.headers.get("origin", "")
    if origin != allowed:
        return Response(status_code=403)
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": allowed,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Handoff-Visitor, X-Handoff-Run",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
            "Cache-Control": "no-store",
        },
    )


@router.post("/chat/completions")
async def chat_completions(request: Request) -> Response:
    settings = request.app.state.settings
    allowed = relay_origin(settings)
    origin = request.headers.get("origin", "")
    headers = _cors(origin, allowed)
    if origin and origin != allowed:
        return _refuse(403, "Origin not allowed.", {"Cache-Control": "no-store"})
    key = settings.handoff_relay_key
    if not (settings.handoff_relay_enabled and key):
        return _refuse(503, _MESSAGES["kill"], headers)

    visitor = request.headers.get("x-handoff-visitor", "")
    run = request.headers.get("x-handoff-run", "")
    if not _ID_RE.match(visitor) or not _ID_RE.match(run):
        return _refuse(
            400,
            "Missing or invalid X-Handoff-Visitor / X-Handoff-Run header.",
            headers,
        )
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return _refuse(413, "Request body too large.", headers)
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return _refuse(413, "Request body too large.", headers)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _refuse(400, "Request body must be valid JSON.", headers)
    body, problem = _validated_upstream_body(payload)
    if body is None:
        return _refuse(400, problem, headers)

    store: HandoffRelayStore = request.app.state.handoff_relay
    ticket, reason = store.reserve(visitor, run)
    if ticket is None:
        return _refuse(429, _MESSAGES[reason], headers)

    upstream_url = settings.handoff_relay_upstream_base.rstrip("/") + "/chat/completions"
    upstream_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Authorization": f"Bearer {key}",
    }
    client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT)
    try:
        upstream_request = client.build_request(
            "POST", upstream_url, json=body, headers=upstream_headers
        )
        upstream = await client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        store.release(ticket)
        detail = _sanitize(f"{type(exc).__name__}: {exc}", key)
        logger.warning("handoff relay upstream error: %s", detail[:500])
        return _refuse(502, _MESSAGES["upstream"], headers)

    if upstream.status_code >= 400:
        try:
            error_body = (await upstream.aread()).decode("utf-8", "replace")
        except httpx.HTTPError:
            error_body = ""
        finally:
            await upstream.aclose()
            await client.aclose()
        store.release(ticket)
        detail = _sanitize(error_body, key)
        logger.warning(
            "handoff relay upstream status %s: %s", upstream.status_code, detail[:500]
        )
        return _refuse(502, _MESSAGES["upstream"], headers)

    return StreamingResponse(
        _relay_stream(upstream, client, store, ticket, key),
        status_code=upstream.status_code,
        media_type="text/event-stream",
        headers=headers,
    )


async def _relay_stream(upstream, client: httpx.AsyncClient, store: HandoffRelayStore, ticket: _Ticket, key: str):
    """Pass the upstream SSE stream through, settling the budget from usage.

    The bytes are passed exactly as the upstream sent them; a small parser
    only watches for a JSON chunk carrying ``usage``. A stream that ends
    without usage keeps the full reservation.
    """
    usage: dict | None = None
    buffer = ""
    try:
        async for chunk in upstream.aiter_bytes():
            yield chunk
            buffer += chunk.decode("utf-8", "ignore")
            lines = buffer.split("\n")
            buffer = lines.pop()
            for line in lines:
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except ValueError:
                    continue
                if isinstance(event, dict) and isinstance(event.get("usage"), dict):
                    usage = event["usage"]
    except httpx.HTTPError as exc:
        logger.warning(
            "handoff relay stream error: %s",
            _sanitize(f"{type(exc).__name__}: {exc}", key)[:500],
        )
    finally:
        try:
            await upstream.aclose()
        finally:
            await client.aclose()
        actual = _usage_micros(usage) if usage is not None else None
        store.settle(ticket, actual)
        logger.info(
            "handoff relay call settled run=%s measured=%s micro_usd=%s",
            ticket.run[:8],
            actual is not None,
            actual if actual is not None else ticket.reserved_micros,
        )
