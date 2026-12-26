"""FastAPI application factory for the brnrd backend."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from brr import __version__
from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

from .config import Settings, get_settings, record_telegram_derived_bot_username, telegram_username_is_valid
from .db import Base, make_engine, make_session_factory
from .inbox import Forwarder, make_default_forwarder
from .migrations import run_startup_migrations
from . import handoff_relay
from .pack_relay import PackRelayStore
from .platforms.apple import configured_client, retry_revocations
from .web_files import WebFileStore
from .file_proxy import FileProxy
from .page_views import PROMO_STATUS, PageViewMiddleware
from .routers import accounts, admin, apple_signin, billing, config_approval, daemons, dev, github_app, ios, pairing, pages, render, stats, webhooks
from .routers import dashboard as dashboard_router
from .routers import loom as loom_router
from .routers import repo_actions as repo_actions_router
from .routers import web_auth as web_auth_router
from .security_headers import CSPReportOnlyMiddleware, HSTSMiddleware, csp_report_only_value
from .spa import (
    backend_namespaces,
    declared_paths,
    mount_frontend,
    mount_installer,
    resolve_frontend_dir,
    resolve_installer,
)

_STATIC_DIR = Path(__file__).with_name("static")


def _maybe_derive_telegram_bot_username(settings: Settings) -> None:
    """Derive the bot's username from its own token via `getMe` (#1463).

    Same seam and posture as `_maybe_register_telegram_webhook` below: short
    timeout, side-effect-free, never blocks startup, one warning on
    failure. The token defines the bot, so a successful call here beats
    `BRNRD_TELEGRAM_BOT_USERNAME` — a hand-typed duplicate of a fact the
    token already carries, and one that has already drifted invisibly
    twice (#1242, then again nine days later against a different
    consumer). The derived value is cached in `config.py`, keyed by token;
    `config.telegram_effective_bot_username` is what every consumer reads.
    """
    if not settings.telegram_bot_token:
        return
    from .platforms import telegram

    try:
        me = telegram.get_me(settings.telegram_bot_token, timeout=10.0)
    except Exception as e:
        print(f"[brnrd] telegram getMe failed: {e}")
        return
    username = str(me.get("username") or "").lstrip("@")
    if not username or not telegram_username_is_valid(username):
        print(f"[brnrd] telegram getMe returned no usable username: {me!r}")
        return
    env_username = settings.telegram_bot_username.lstrip("@")
    if env_username and telegram_username_is_valid(env_username) and env_username != username:
        print(
            f"[brnrd] BRNRD_TELEGRAM_BOT_USERNAME={settings.telegram_bot_username!r} "
            f"disagrees with the token's own getMe username (@{username}) — "
            "using the token-derived value; update or remove the env var."
        )
    record_telegram_derived_bot_username(settings.telegram_bot_token, username)


def _maybe_register_telegram_webhook(settings: Settings) -> None:
    if not settings.telegram_auto_webhook:
        return
    if not (settings.telegram_bot_token and settings.telegram_webhook_secret):
        return
    base = settings.public_base_url.rstrip("/")
    if not base.startswith("https://"):
        return
    from .platforms import telegram

    url = f"{base}/v1/webhooks/telegram"
    try:
        telegram.set_webhook(
            settings.telegram_bot_token,
            url,
            secret_token=settings.telegram_webhook_secret,
            timeout=10.0,
        )
    except Exception as e:
        print(f"[brnrd] telegram webhook registration failed: {e}")
    try:
        telegram.set_commands(settings.telegram_bot_token, telegram.WAKE_COMMANDS, timeout=10.0)
    except Exception as e:
        print(f"[brnrd] telegram command menu registration failed: {e}")


def _derive_messenger_identities(settings: Settings):
    """#1465 — same seam, same failure posture as the webhook registration
    above: a startup-only, best-effort read (the WhatsApp Cloud API's
    phone lookup; Telegram's username is *read* from
    `_maybe_derive_telegram_bot_username`'s own #1463 memo above, never
    derived a second time), never blocking boot on a slow or unreachable
    upstream. `messenger_doors.derive_messenger_identities` already
    catches per-platform failures; this wrapper is belt-and-suspenders
    against anything else going wrong in a way that must never take the
    app down. See `messenger_doors.py`'s module docstring for why this
    must stay a lifespan-only call and never move into a request path."""
    from .messenger_doors import MessengerIdentities, derive_messenger_identities

    try:
        return derive_messenger_identities(settings)
    except Exception as e:
        print(f"[brnrd] messenger identity derivation failed: {e}")
        return MessengerIdentities()


def create_app(
    settings: Settings | None = None,
    *,
    forwarder: Forwarder | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _maybe_derive_telegram_bot_username(settings)
        _maybe_register_telegram_webhook(settings)
        _app.state.messenger_identities = _derive_messenger_identities(settings)
        async def apple_revocation_loop():
            while True:
                await asyncio.sleep(60)
                try:
                    await asyncio.to_thread(retry_revocations, _app.state.SessionLocal, _app.state.apple_client)
                except Exception:
                    logging.getLogger(__name__).error("Apple revocation queue sweep failed")

        task = asyncio.create_task(apple_revocation_loop())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    # Same source as `brnrd --version` and the dashboard's `daemon_version`
    # (#674): this one is published in the OpenAPI schema, so a literal here
    # is a hand-maintained copy that goes stale in public.
    app = FastAPI(title="brnrd", version=__version__, lifespan=lifespan)

    # Transport security travels with the image, not with a host's route
    # table — the 2026-07-31 finding is written up in `security_headers.py`.
    app.add_middleware(HSTSMiddleware, max_age=settings.hsts_max_age)

    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    run_startup_migrations(engine)

    app.state.apple_client = configured_client(settings)
    app.state.settings = settings
    app.state.engine = engine
    app.state.SessionLocal = make_session_factory(engine)
    # Server-side funnel counters — see page_views.py. A counter table, no
    # tracker, no PII; public marketing routes only.
    app.add_middleware(
        PageViewMiddleware,
        factory=app.state.SessionLocal,
        campaigns=frozenset(settings.campaign_paths),
        session_cookie=settings.session_cookie,
    )
    # The forwarder is the seam where a response body leaves brnrd
    # without being persisted. Default dispatches through a per-platform
    # routing table (``inbox.make_default_forwarder``, keyed on
    # ``reply_to["platform"]`` — telegram, github, whatsapp today); tests
    # install a capturing forwarder.
    app.state.forwarder = forwarder or make_default_forwarder(settings)
    # Transient, RAM-only relay for diffense review packs. Never touches
    # the database — brnrd renders a relayed pack, it does not store it.
    app.state.pack_relay = PackRelayStore(default_ttl_s=settings.pack_relay_ttl_s)
    # Files a person attaches on the board wait here, RAM-only, until the loom pulls them (web_files).
    app.state.web_files = WebFileStore()
    # A chat picture on brnrd.dev comes live from the person's loom, through RAM only (file_proxy).
    app.state.file_proxy = FileProxy()
    # In-process daily call, run and budget counters for the free handoff relay.
    app.state.handoff_relay = handoff_relay.HandoffRelayStore(
        settings.handoff_relay_daily_usd
    )

    # One list, in registration order — and the same object the SPA fallback
    # reads its namespace set from below (#847). Anything appended here is
    # claimed by the backend automatically; there is no second list to update.
    routers = [
        accounts.router,
        billing.router,
        pairing.router,
        ios.router,
        apple_signin.router,
        config_approval.router,
        daemons.router,
        render.router,
        pages.router,
        webhooks.router,
        github_app.router,
        stats.router,
        admin.router,
        admin.pages,
        handoff_relay.router,
    ]
    if settings.enable_dev_endpoints:
        routers.append(dev.router)
    routers += [dashboard_router.router, loom_router.router, repo_actions_router.router, web_auth_router.router]
    for router in routers:
        app.include_router(router)

    # Static assets for the server-rendered auth/approve pages. The prefix was
    # `/static/brnrd_web/` while a `src/brnrd_web` package existed; that package
    # is gone and the only producer of these URLs is web_auth.py, so the name no
    # longer refers to anything (#850). `/static` is disjoint from the SvelteKit
    # route tree, which test_spa_serving.py asserts rather than assumes.
    app.mount(
        "/static",
        StaticFiles(directory=_STATIC_DIR),
        name="brnrd_static",
    )

    def _campaign_redirect() -> RedirectResponse:
        return RedirectResponse("/", status_code=PROMO_STATUS, headers={"Cache-Control": "no-store"})

    for path in settings.campaign_paths:
        app.add_api_route(
            path,
            _campaign_redirect,
            methods=["GET", "HEAD"],
            include_in_schema=False,
            name=f"campaign_{path.strip('/')}",
        )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "service": "brnrd"}

    from brr.loom.runtime.site import frontend_tree

    @app.get("/v1/site")
    def site():
        return JSONResponse({
            "deployment": "cloud",
            "tree": frontend_tree(frontend_dir),
            "features": ["account", "consent", "dashboard", "settings"],
        }, headers={"Cache-Control": "no-cache"})

    installer = resolve_installer(settings.installer_path)
    if installer is not None:
        mount_installer(app, installer)

    # Last, on purpose: the SvelteKit build is served by this process, not by
    # whatever router happens to sit in front of it (#847). Registration order
    # is the priority order, so every route declared above still wins and only
    # unmatched requests fall through to the SPA shell. See spa.py for why the
    # backend/SPA boundary is derived from the route table rather than listed.
    # Published on app.state so it is readable without a build directory —
    # tests/test_spa_serving.py asserts it stays disjoint from the SvelteKit
    # route tree, which is the check that keeps the boundary honest.
    app.state.backend_namespaces = backend_namespaces(declared_paths(app, routers))
    frontend_dir = resolve_frontend_dir(settings.frontend_dir)
    if frontend_dir is not None:
        mount_frontend(app, frontend_dir, app.state.backend_namespaces)

    # Report-Only CSP, hashed against whatever SvelteKit build is actually
    # being served (see security_headers.py for why this can't be SvelteKit's
    # own `kit.csp` under this app's static-adapter architecture). No build to
    # hash against ⇒ no header, same "not an error" stance as the mount above.
    csp_value = csp_report_only_value(frontend_dir)
    if csp_value is not None:
        app.add_middleware(CSPReportOnlyMiddleware, value=csp_value)

    return app
