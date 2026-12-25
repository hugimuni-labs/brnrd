"""Daemon-facing inbox endpoints — register, long-poll, respond, deregister."""

from __future__ import annotations

import functools
import gzip
import io
import json
import logging
import mimetypes
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from typing import Any, Callable

import anyio
import httpx
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import ValidationError

from brr.gates.cloud_publisher import PUBLISH_WITHHELD_STATUS
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import (
    home_access,
    home_trial,
    ids,
    inbox as inbox_service,
    limits,
    publish_scope,
    run_release_requests,
    run_respawn_requests,
    run_stop_requests,
    schemas,
    telegram_holds,
    wake_requests,
)
from ..activity_records import ACTIVITY_STALE_TTL
from ..auth import Principal, get_db, release_read, require_daemon
from ..looms import LOOM_DAEMON_NAME
from ..models import Account, ActivityRecord, ChannelRoute, Daemon, DaemonRepo, LoomPart, Event, GitHubInstallation, GitHubInstalledRepo, Repo
from ..platforms import apns
from ..platforms import github_app as github_app_client

router = APIRouter(prefix="/v1/daemons", tags=["daemons"])
logger = logging.getLogger(__name__)

# Presence, the relay half (design-the-continuous-seat.md §Presence): at
# most one `sendChatAction` per chat per this window, even though the
# publish tick that carries `composing` can arrive far more often
# (`src/brr/gates/cloud.py`'s ~3s live-runs publish loop). Telegram's own
# indicator already decays after ~5s, so 4s keeps it visibly alive without
# hammering the API once per publish tick.
_TYPING_MIN_INTERVAL_S = 4.0
# Process-local and unbounded-by-TTL on purpose: a chat's key is retired
# implicitly (a stale entry is a few bytes; the process recycles on deploy),
# and this is a rate limiter, not a durable record — nothing here is read
# back except "how long ago did we last send".
_last_typing_sent: dict[tuple[str, str], float] = {}


def _should_send_typing(platform: str, chat_id: str, *, now: float | None = None) -> bool:
    """True at most once per ``(platform, chat_id)`` per
    ``_TYPING_MIN_INTERVAL_S`` — records the attempt as spent the moment it
    answers True, so a caller that goes on to fail the actual send still
    doesn't retry inside the same window (a failed send is not evidence the
    correspondent needs *another* one sooner)."""
    now = now if now is not None else time.monotonic()
    key = (platform, chat_id)
    last = _last_typing_sent.get(key)
    if last is not None and now - last < _TYPING_MIN_INTERVAL_S:
        return False
    _last_typing_sent[key] = now
    return True


_CEILING_NOTICE = (
    "⌁ brnrd.dev: your brnrd is calling the server far faster than real use, so its {lane} "
    "are refused for now ({message}). Nothing is lost on the server; it resumes by itself "
    "once the install slows down. If it keeps happening, restart it: `brnrd loom restart`."
)


def _tell_ceiling(settings, db: Session, account_id: str, lane: str, decision: limits.LimitDecision) -> None:
    """Once per episode, told in the account's latest chat on the first platform that has one; best effort, never raises."""
    for platform, sender in _MESSAGE_SENDERS.items():
        try:
            reply_to = _most_recent_reply_to(db, account_id, platform)
            if reply_to is None:
                continue
            sender(settings, reply_to, _CEILING_NOTICE.format(lane=lane, message=decision.message))
        except Exception as e:  # the notice must never turn a 429 into a 500
            logger.warning("ceiling notice failed account=%s platform=%s: %s", account_id, platform, e)
        return


def _ceiling(lane: str) -> Callable[..., Principal]:
    """The home gate, then the account's all-tier ceiling for *lane* (limits.Ceiling): 429 + Retry-After.

    The gate goes first, so a refused call is never counted against the ceiling.
    """

    def admit(request: Request, principal: Principal = Depends(home_access.daemon_gate), db: Session = Depends(get_db)) -> Principal:
        settings = request.app.state.settings
        decision = limits.CEILING.admit(settings, principal.account_id, lane)
        if not decision.allowed:
            if limits.CEILING.first_in_episode(settings, principal.account_id, lane):
                logger.warning("install ceiling account=%s lane=%s path=%s: %s",
                               principal.account_id, lane, request.url.path, decision.message)
                _tell_ceiling(settings, db, principal.account_id, lane, decision)
            limits.raise_if_denied(decision)
        return principal

    return admit


#: The account's install sends (a person's chat, or the pack relay's memory) and reports (publishes, presence).
admit_send = _ceiling("sends")
admit_report = _ceiling("reports")
#: iPhone alerts for loom chat letters: their own lane, never the chat platforms' sends.
admit_ios_alert = _ceiling("ios_alerts")


def _cloud_chat_target(stream: str) -> tuple[str, str, int | None] | None:
    """Parse a live-run row's ``stream`` into ``(platform, chat_id,
    topic_id)``, or ``None`` when it names no reachable chat.

    ``stream`` is the run's gate-thread key (``presence.register``'s
    ``stream=``, straight off ``brr.conversations.gate_thread_key``). A
    hosted daemon's cloud-relayed conversations render as
    ``cloud:<platform>:<chat_id>:<topic_id-or-empty>``
    (``brr.channels.registry``'s ``cloud`` ``ThreadRule``) — the one shape
    this relay can resolve back to a chat it can message. Anything else (a
    self-hosted ``telegram:...`` key with no cloud carrier, a strand's
    ``spawn:default``, an unset stream) has no chat identity *this* server
    can reach, so it answers ``None`` rather than guess — "never on a
    thread with no chat identity" (presence, the relay half).
    """
    parts = (stream or "").split(":")
    if len(parts) < 3 or parts[0] != "cloud" or not parts[1] or not parts[2]:
        return None
    platform, chat_id = parts[1], parts[2]
    topic_id: int | None = None
    if len(parts) > 3 and parts[3]:
        try:
            topic_id = int(parts[3])
        except ValueError:
            topic_id = None
    return platform, chat_id, topic_id


def _send_typing_indicator(settings, platform: str, chat_id: str, topic_id: int | None) -> None:
    """Best-effort chat action — a failure here must never break the daemon's
    ``PUT /live-runs`` (the same "never let a side signal fail the report"
    stance ``post_card``/``_reply`` already take for ordinary replies)."""
    if platform == "telegram":
        if not settings.telegram_bot_token:
            return
        from ..platforms import telegram as tg

        try:
            tg.send_chat_action(settings.telegram_bot_token, chat_id, topic_id=topic_id)
        except Exception as e:
            logger.warning("telegram typing indicator failed chat=%s: %s", chat_id, e)
        return
    # WhatsApp: no typing-out method exists in `platforms/whatsapp.py` today
    # (task 1's "else name it as not done") — Meta's Cloud API can mark a
    # message read with a typing indicator attached, but that is a distinct,
    # unbuilt send shape, not a gap in this dispatch.


def _touch_daemon(db: Session, principal: Principal) -> None:
    daemon = db.execute(
        select(Daemon).where(
            Daemon.account_id == principal.account_id,
            Daemon.token_id == principal.token.id,
        )
    ).scalar_one_or_none()
    if daemon is None:
        return
    daemon.online = True
    daemon.last_seen_at = datetime.now(timezone.utc)
    db.commit()


def _current_daemon(db: Session, principal: Principal) -> Daemon | None:
    return db.execute(
        select(Daemon).where(
            Daemon.account_id == principal.account_id,
            Daemon.token_id == principal.token.id,
        )
    ).scalar_one_or_none()


def _account_repos(db: Session, principal: Principal) -> list[Repo]:
    return list(
        db.execute(
            select(Repo).where(Repo.account_id == principal.account_id)
        ).scalars()
    )


def _replace_daemon_repos(db: Session, daemon: Daemon, names: list[str]) -> None:
    repos = list(db.execute(select(Repo).where(
        Repo.account_id == daemon.account_id,
        Repo.repo_full_name.in_(set(names)),
    )).scalars()) if names else []
    repo_ids = {repo.id for repo in repos}
    db.execute(delete(DaemonRepo).where(
        DaemonRepo.daemon_id == daemon.id,
        DaemonRepo.repo_id.notin_(repo_ids) if repo_ids else True,
    ))
    existing = set(db.execute(select(DaemonRepo.repo_id).where(
        DaemonRepo.daemon_id == daemon.id,
    )).scalars())
    for repo in repos:
        if repo.id not in existing:
            # Seed the principal repo's row from the legacy singular reading:
            # register fires on every daemon boot, and a fresh row with None
            # readings would flip a lit `repo-initialised` to `unobservable`
            # until the next quota tick — a flicker with no new information.
            own = repo.id == daemon.repo_id
            db.add(DaemonRepo(
                id=ids.daemon_repo_id(),
                daemon_id=daemon.id,
                repo_id=repo.id,
                agents_md_missing=daemon.repo_agents_md_missing if own else None,
                kb_missing=daemon.repo_kb_missing if own else None,
            ))


def _inbox_scope(
    session_factory,
    principal: Principal,
    since_seq: int,
) -> tuple[set[str], dict[str, str], int]:
    """Resolve the account cursor in a short worker-thread DB visit."""

    with session_factory() as db:
        repos = _account_repos(db, principal)
        repo_ids = {repo.id for repo in repos}
        repo_labels = {repo.id: repo.repo_full_name for repo in repos}
        if since_seq > 0:
            since_seq = inbox_service.clamp_since_many(db, repo_ids, since_seq)
    return repo_ids, repo_labels, since_seq


def _touch_daemon_from_factory(session_factory, principal: Principal) -> None:
    with session_factory() as db:
        _touch_daemon(db, principal)


def _account_event(
    db: Session, principal: Principal, event_id: str,
) -> Event | None:
    return db.execute(
        select(Event)
        .join(Repo, Repo.id == Event.repo_id)
        .where(
            Event.event_id == event_id,
            Event.source != inbox_service.LOOM_DRAFT_SOURCE,
            Repo.account_id == principal.account_id,
        )
    ).scalar_one_or_none()


def _activity_out(row: ActivityRecord) -> schemas.ActivityRecordOut:
    try:
        runner = json.loads(row.runner_json or "{}")
    except ValueError:
        runner = {}
    try:
        links = json.loads(row.links_json or "{}")
    except ValueError:
        links = {}
    return schemas.ActivityRecordOut(
        id=row.record_id,
        repo_id=row.repo_id,
        kind=row.kind,
        source=row.source,
        conversation_key=row.conversation_key,
        summary=row.summary,
        runner=runner if isinstance(runner, dict) else {},
        status=row.status,
        phase=row.phase,
        branch=row.branch,
        pr_number=row.pr_number,
        started_at=row.started_at,
        updated_at=row.updated_at,
        scheduled_for=row.scheduled_for,
        defer_until=row.defer_until,
        links=links if isinstance(links, dict) else {},
        reported_at=row.reported_at,
    )


def _upsert_daemon(db: Session, principal: Principal, payload: schemas.DaemonRegister) -> Daemon:
    """Bind ``payload.daemon_name`` on this account to the calling token (uncommitted)."""
    repo_id = principal.repo_id
    caps = json.dumps(payload.capabilities)
    daemon = db.execute(
        select(Daemon).where(
            Daemon.account_id == principal.account_id,
            Daemon.daemon_name == payload.daemon_name,
        )
    ).scalar_one_or_none()
    if daemon is not None:
        daemon.online = True
        daemon.last_seen_at = datetime.now(timezone.utc)
        daemon.capabilities = caps
        daemon.token_id = principal.token.id
        daemon.repo_id = repo_id
    else:
        daemon = Daemon(id=ids.daemon_id(), account_id=principal.account_id, repo_id=repo_id, token_id=principal.token.id, daemon_name=payload.daemon_name, capabilities=caps, online=True)
        db.add(daemon)
    if payload.repos is not None:
        _replace_daemon_repos(db, daemon, payload.repos)
    return daemon


@router.post("/register", response_model=schemas.DaemonRegistered)
def register(payload: schemas.DaemonRegister, principal: Principal = Depends(home_access.daemon_gate), db: Session = Depends(get_db)):
    daemon = _upsert_daemon(db, principal, payload)
    home_trial.start_once(db, principal.account_id)
    db.commit()
    return schemas.DaemonRegistered(daemon_id=daemon.id, repo_id=principal.repo_id)


@router.post("/door", response_model=schemas.DaemonDoor)
def door(payload: schemas.DaemonDoorStart, request: Request, principal: Principal = Depends(home_access.daemon_gate), db: Session = Depends(get_db)):
    """A one-tap link to the shared bot that binds a chat.

    The shared bot binds a chat only to a code the server minted, and a
    daemon token cannot mint through the account routes. With no ``code``
    the link binds the chat to the account, the way the dashboard's does:
    the loom then reads it back from ``GET /chats``. With the loom's own
    pairing code it is pinned to the token's repo and redeeming it hands
    the daemon that code as the chat's first message
    (`webhooks._handle_start`), which is what an older loom pairs on.
    """
    from ..messenger_doors import mint_deep_link
    from .dashboard import _messenger_identities
    from .pairing import telegram_pair_core

    if payload.code is not None and principal.repo_id is None:
        raise HTTPException(status_code=409, detail="daemon token names no repo")
    repo_id = principal.repo_id if payload.code is not None else None
    started = telegram_pair_core(db, request.app.state.settings, principal.account_id, repo_id,
                                 relay_text=payload.code)
    if not started.deep_link:
        raise HTTPException(status_code=503, detail="no shared Telegram bot is configured")
    name = started.deep_link.removeprefix("https://t.me/").split("?", 1)[0]
    identities = _messenger_identities(request, request.app.state.settings)
    whatsapp = mint_deep_link("whatsapp", identities, started.pair_code) if payload.code is None else None
    return schemas.DaemonDoor(name="@" + name, link=started.deep_link, whatsapp=whatsapp)


@router.get("/chats", response_model=schemas.DaemonChats)
def chats(request: Request, principal: Principal = Depends(require_daemon), db: Session = Depends(get_db)) -> schemas.DaemonChats:
    """The chats bound to the token's account, newest first.

    A chat binds to the account, not to a loom (#1457), so a loom set up on
    a new computer finds the person's chats here instead of pairing again.
    Only a route with a verified sender is listed: the rest authorize
    nobody (`webhooks._authorized`). ``login`` is the account's own web
    chat: the token was minted for the account that approved the pairing,
    and only that account's session can queue a composer letter into its
    repos (`enqueue_loom_letter`), so it names the approver and no one else.
    """
    routes = db.execute(
        select(ChannelRoute)
        .where(ChannelRoute.account_id == principal.account_id, ChannelRoute.paired_principal_id.is_not(None))
        .order_by(ChannelRoute.created_at.desc())
    ).scalars()
    account = db.get(Account, principal.account_id)
    from .dashboard import _messenger_identities

    identities = _messenger_identities(request, request.app.state.settings)
    links = {platform: link for platform, link in (
        ("telegram", f"https://t.me/{identities.telegram_bot_username}" if identities.telegram_bot_username else ""),
        ("whatsapp", f"https://wa.me/{identities.whatsapp_e164}" if identities.whatsapp_e164 else ""),
    ) if link}
    return schemas.DaemonChats(links=links, chats=[
        schemas.DaemonChat(id=r.id, platform=r.platform, chat_id=r.channel_id, topic_id=r.topic_id,
                           principal_id=r.paired_principal_id, principal_display=r.paired_user_display,
                           chat_title=r.chat_title, paired_at=r.created_at)
        for r in routes
    ], login=account.github_login if account is not None else None)


@router.delete("/chats/{route_id}")
def unbind_chat(route_id: str, principal: Principal = Depends(require_daemon), db: Session = Depends(get_db)) -> dict[str, bool]:
    """Unbind one of the account's chats: the CLI's half of the settings
    page's revoke (`dashboard_paired_chat_revoke_api`), same effect. A
    daemon token may take a binding away but never make one: binding
    always needs a tap on the person's own phone."""
    route = db.execute(
        select(ChannelRoute).where(ChannelRoute.id == route_id, ChannelRoute.account_id == principal.account_id)
    ).scalar_one_or_none()
    if route is None:
        raise HTTPException(status_code=404, detail="chat not found")
    db.delete(route)
    db.commit()
    return {"ok": True}


@router.get("/whoami", response_model=schemas.DaemonWhoami)
def whoami(principal: Principal = Depends(require_daemon)) -> schemas.DaemonWhoami:
    """Is this daemon token still alive? The status code is the whole answer.

    **Deliberately side-effect free**, and that is the entire reason it exists.
    `/inbox` — the only other authenticated daemon GET — advances a cursor and
    touches `last_seen`, so probing with it makes the probe indistinguishable
    from work and races the gate loop's own poll. This route touches nothing:
    no DB write, no `last_seen`, no cursor. `require_daemon` has already done
    the only thing being asked (resolve the bearer, refuse a non-daemon kind),
    so the handler's body is the receipt that it succeeded.

    A caller is expected to read the **status code**, not the body: 200 alive,
    401 no such token, 403 wrong token kind. The body carries only the account
    and repo the caller's own token already names, so there is nothing here
    worth polling for content.
    """
    return schemas.DaemonWhoami(
        account_id=principal.account_id,
        repo_id=principal.repo_id,
    )


@router.post("/publishing-credential", response_model=schemas.PublishingCredential)
def publishing_credential(
    request: Request,
    response: Response,
    payload: schemas.PublishingCredentialRequest | None = None,
    principal: Principal = Depends(home_access.daemon_gate),
    db: Session = Depends(get_db),
):
    """Mint the installation identity used by managed runner publishing.

    The requested repo selects and authorizes the GitHub App installation; it
    does not narrow the resulting token back to that one repository.  A
    resident is account-scoped and may legitimately continue work in a sibling
    checkout during the same thought.  GitHub already confines the token to
    repositories the operator granted to this installation, so an additional
    one-repo restriction only removes intended authority and makes a correct
    cross-repo commit impossible to publish.
    """
    if payload is None:
        repo = db.get(Repo, principal.repo_id)
    else:
        repo = db.execute(select(Repo).where(
            Repo.account_id == principal.account_id,
            Repo.repo_full_name == payload.repo_full_name,
        )).scalar_one_or_none()
    if repo is None and payload is None:
        raise HTTPException(status_code=404, detail=(
            "GitHub repo not found: this daemon is bound to no repo; name one "
            "(brnrd runtime forge-token --repo OWNER/NAME) that the brnrd GitHub App "
            "is installed on"))
    if repo is not None and repo.forge != "github":
        raise HTTPException(status_code=404, detail=(
            f"GitHub repo not found: {repo.repo_full_name} is not a GitHub repo"))
    # The App grant can predate a cloud connection. A named checkout must
    # select its account's installation without first becoming a relay Repo.
    requested_name = repo.repo_full_name if repo is not None else payload.repo_full_name
    # Match by forge repo id first: it is stable across transfers and renames,
    # where the name is not. Order by installed-row freshness (last_seen_at)
    # rather than installation sync time — a stale row's last_seen_at freezes
    # when the repo leaves its installation, so freshness discriminates
    # correctly where installation-level last_synced_at does not (#transfer
    # incident 2026-07-22).
    base_query = (
        select(GitHubInstalledRepo, GitHubInstallation)
        .join(
            GitHubInstallation,
            GitHubInstallation.id == GitHubInstalledRepo.github_installation_id,
        )
        .where(GitHubInstallation.account_id == principal.account_id)
        .order_by(GitHubInstalledRepo.last_seen_at.desc())
    )
    installed = None
    if repo is not None and repo.forge_repo_id:
        installed = db.execute(
            base_query.where(
                GitHubInstalledRepo.forge_repo_id == repo.forge_repo_id
            )
        ).first()
    if installed is None:
        installed = db.execute(
            base_query.where(
                GitHubInstalledRepo.repo_full_name == requested_name
            )
        ).first()
    if installed is None:
        if repo is None:
            raise HTTPException(status_code=404, detail=(
                f"GitHub repo not found: no brnrd GitHub App installation on this account "
                f"covers {requested_name}; install the App on its owner or grant it the repo"))
        raise HTTPException(status_code=409, detail="GitHub App is not installed for this repo")
    installed_repo, installation = installed
    if repo is not None and installed_repo.repo_full_name != repo.repo_full_name:
        # forge_repo_id matched under a different name ⇒ the repo was
        # transferred or renamed. Self-heal the Repo row so name-keyed paths
        # (webhook routing included) recover without operator surgery.
        owner, _, name = installed_repo.repo_full_name.partition("/")
        if owner and name:
            repo.repo_full_name = installed_repo.repo_full_name
            repo.repo_owner = owner
            repo.repo_name = name
            db.commit()
    try:
        credential = github_app_client.installation_access_credential(
            request.app.state.settings,
            installation.installation_id,
        )
    except github_app_client.GitHubAppConfigError as exc:
        # The App identity is missing from this deployment's environment.
        # Every *other* failure in this handler is typed (404 / 409 / 502);
        # this one was not, so it surfaced as a bare 500 with an empty body
        # and the daemon logged `publishing credential unavailable:
        # ... -> 500: Internal Server Error` — true, unactionable, and
        # indistinguishable from a database fault. `GitHubAppConfigError`
        # already carries the variable name; it just had no reader.
        # (2026-07-31: six hours of a dead publishing lane after the Scaleway
        # cutover, diagnosed by elimination because this arm did not exist.)
        raise HTTPException(
            status_code=503,
            detail=(
                f"this deployment cannot mint App credentials: {exc}. "
                "Set it in the container environment and redeploy."
            ),
        ) from exc
    except httpx.HTTPStatusError as exc:
        gh_status = exc.response.status_code
        hint = (
            "; the installation likely no longer covers this repo — "
            "re-sync the GitHub App installation"
            if gh_status == 422
            else ""
        )
        raise HTTPException(
            status_code=502,
            detail=(
                f"GitHub declined the installation token mint with "
                f"status {gh_status}{hint}"
            ),
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return schemas.PublishingCredential(
        token=credential["token"],
        expires_at=credential["expires_at"],
        login=f"{request.app.state.settings.github_app_slug}[bot]",
    )


@router.put("/activity", response_model=schemas.ActivityList)
def put_activity(request: Request, payload: schemas.ActivityReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon token's current Activity snapshot for its repo.

    Delete-then-insert is atomic per transaction but not against a
    *concurrent* PUT for the same (repo, token): both delete, both insert,
    the second commit hits ``uq_activity_repo_token_record``. Snapshots are
    full replacements published every few seconds, so on that race the
    loser rolls back and defers to the winner instead of 500ing.
    """
    daemon = _current_daemon(db, principal)
    # #502: the event queue's hourly GC rides this publish tick — same
    # piggyback economics as the stale-activity delete below. #1388: the
    # horizon is a live setting (`inbox_stale_event_horizon_hours`), not a
    # module constant, so an operator override takes effect on the very
    # next tick with no redeploy of `inbox.py` itself.
    settings = request.app.state.settings
    inbox_service.gc_events(
        db,
        stale_event_horizon=timedelta(
            hours=settings.inbox_stale_event_horizon_hours,
        ),
        tell=functools.partial(_tell_expired, settings, {}),
    )
    now = datetime.now(timezone.utc)
    db.execute(
        delete(ActivityRecord).where(
            ActivityRecord.repo_id == principal.repo_id,
            ActivityRecord.token_id == principal.token.id,
        )
    )
    db.execute(
        delete(ActivityRecord).where(
            ActivityRecord.repo_id == principal.repo_id,
            ActivityRecord.reported_at < now - ACTIVITY_STALE_TTL,
        )
    )
    # Server-side enforcement at the publish seam (#417 legal pack item 2) —
    # not only the daemon's own `.brr/config` gate. A repo with a recorded
    # consent that excludes this lane gets its rows deleted above and no new
    # ones inserted below, the same "nothing this tick" shape as the
    # daemon-side gate; a repo with no recorded consent (legacy) is
    # unaffected.
    records = (
        payload.records
        if publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="activity")
        else []
    )
    rows: list[ActivityRecord] = []
    seen: set[str] = set()
    for record in records:
        if record.id in seen:
            continue
        seen.add(record.id)
        row = ActivityRecord(
            id=ids.activity_id(),
            repo_id=principal.repo_id,
            token_id=principal.token.id,
            daemon_id=daemon.id if daemon else None,
            record_id=record.id,
            kind=record.kind,
            source=record.source,
            conversation_key=record.conversation_key,
            summary=record.summary,
            runner_json=json.dumps(record.runner, separators=(",", ":")),
            status=record.status,
            phase=record.phase,
            branch=record.branch,
            pr_number=None if record.pr_number is None else str(record.pr_number),
            started_at=record.started_at,
            updated_at=record.updated_at,
            scheduled_for=record.scheduled_for,
            defer_until=record.defer_until,
            links_json=json.dumps(record.links, separators=(",", ":")),
            reported_at=now,
        )
        db.add(row)
        rows.append(row)
    if daemon is not None:
        daemon.online = True
        daemon.last_seen_at = now
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        current = list(
            db.execute(
                select(ActivityRecord).where(
                    ActivityRecord.repo_id == principal.repo_id,
                    ActivityRecord.token_id == principal.token.id,
                )
            ).scalars()
        )
        return schemas.ActivityList(activity=[_activity_out(row) for row in current])
    return schemas.ActivityList(activity=[_activity_out(row) for row in rows])


@router.put("/surface", response_model=schemas.SurfaceOut)
def put_surface(payload: schemas.SurfaceReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace the account's discovered corpus mirror (surface + knowledge).

    Paths are home-relative (``surface/…``, ``knowledge/…``) since the corpus
    join (#PR corpus-join); the traversal guard rejects absolute/``..``/hidden
    parts exactly as it did for the surface-relative convention.
    """

    # Server-side enforcement at the publish seam (#417 legal pack item 2).
    # Corpus is account-wide by construction (one home, shared across every
    # repo the account connects), so no single repo's consent can own it
    # alone — `corpus_slices_permitted` intersects the recorded consent of
    # every connected repo that has one, and returns `None` (unenforced) only
    # when none of them do. A slice this account has not jointly consented to
    # is dropped here, before it ever reaches storage.
    allowed_slices = publish_scope.corpus_slices_permitted(db, principal.account_id)

    seen: set[str] = set()
    files: list[dict[str, object]] = []
    accepted: list = []
    for item in payload.files:
        # Shape first, consent second. The consent filter used to sit above
        # these guards, so a file the account had not consented to skipped
        # them: a traversal path in a filtered layer got a 200 instead of the
        # 422 it earns. Latent while most repos were unenforced, and universal
        # for a repo with no recorded consent once that stopped meaning
        # "publish everything" — a malformed payload must be rejected on its
        # own terms whether or not any of it would have shipped.
        path = PurePosixPath(item.path)
        if path.is_absolute() or ".." in path.parts or any(part.startswith(".") for part in path.parts):
            raise HTTPException(status_code=422, detail=f"invalid surface path: {item.path}")
        normalized = path.as_posix()
        if normalized in seen:
            raise HTTPException(status_code=422, detail=f"duplicate surface path: {normalized}")
        seen.add(normalized)
        if allowed_slices is not None and item.layer not in allowed_slices:
            continue
        files.append(
            {
                "path": normalized,
                "markdown": item.markdown,
                "layer": item.layer,
                "truncated": item.truncated,
                "committed_at": item.committed_at,
            }
        )
        accepted.append(item)

    # Files have account-wide slice consent; each base names its own repo.
    bases = publish_scope.permitted_rows(
        db,
        [base.model_copy(update={"repo_label": label}) for label, base in payload.bases.items()],
        account_id=principal.account_id,
        publisher_repo_id=principal.repo_id,
        lane="corpus",
    )

    now = datetime.now(timezone.utc)
    account = db.get(Account, principal.account_id)
    if account is not None:
        account.surface_json = json.dumps(files, separators=(",", ":"))
        account.surface_updated_at = now
        account.bases_json = json.dumps(
            {
                base.repo_label: base.model_dump(exclude={"repo_label"})
                for base in bases
                if base.repo_label
            },
            separators=(",", ":"),
        )
    db.commit()
    return schemas.SurfaceOut(
        files=accepted, bases={base.repo_label: base for base in bases}, surface_updated_at=now,
    )


@router.put("/quota", response_model=schemas.QuotaOut)
def put_quota(payload: schemas.QuotaReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's runner-quota snapshot (#237).

    Mirrors the Activity/Plans publish shape: the daemon owns the read
    (`src/brr/gates/cloud.py::_quota_snapshot`), this endpoint just stores
    the latest report so `/dashboard` doesn't need to reach the daemon's
    own `.brr/` cache directly.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    # Server-side enforcement at the publish seam (#417 legal pack item 2):
    # a repo with a recorded consent excluding "quota" stores nothing this
    # tick — same shape as the daemon-side gate, one hop further out.
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="quota")
    shells = payload.shells if permitted else []
    gates = payload.gates if permitted else []
    daemon.quota_json = json.dumps([shell.model_dump() for shell in shells], separators=(",", ":"))
    daemon.gate_health_json = json.dumps(
        [gate.model_dump() for gate in gates], separators=(",", ":")
    )
    # #1268: same consent gate as `shells`/`gates` above — repo-derived
    # content piggybacked on this tick, withheld exactly like the rest of
    # it when the connecting repo hasn't consented to the "quota" lane.
    repo_agents_md_missing = payload.repo_agents_md_missing if permitted else None
    repo_kb_missing = payload.repo_kb_missing if permitted else None
    daemon.repo_agents_md_missing = repo_agents_md_missing
    daemon.repo_kb_missing = repo_kb_missing
    if payload.repo_states is not None:
        repos_by_name = {
            repo.repo_full_name: repo
            for repo in db.execute(select(Repo).where(
                Repo.account_id == principal.account_id,
                Repo.repo_full_name.in_({row.repo_full_name for row in payload.repo_states}),
            )).scalars()
        }
        joins = {
            row.repo_id: row
            for row in db.execute(select(DaemonRepo).where(
                DaemonRepo.daemon_id == daemon.id,
            )).scalars()
        }
        for state in payload.repo_states:
            repo = repos_by_name.get(state.repo_full_name)
            join = joins.get(repo.id) if repo is not None else None
            if join is None or not publish_scope.lane_permitted(db, repo_id=repo.id, lane="quota"):
                continue
            join.agents_md_missing = state.agents_md_missing
            join.kb_missing = state.kb_missing
            join.last_seen_at = now
    daemon.quota_updated_at = now
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    return schemas.QuotaOut(
        shells=shells,
        gates=gates,
        repo_agents_md_missing=repo_agents_md_missing,
        repo_kb_missing=repo_kb_missing,
        quota_updated_at=now,
    )


@router.put("/news", response_model=schemas.NewsOut)
def put_news(payload: schemas.NewsReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's news-lane snapshot (the-user-hears-it-first).

    Same last-write-wins mirror shape as `put_quota`: the daemon owns the
    read (`brr.news_lane.collect`, published from `_publish_news` in
    `gates/cloud_publisher.py`), this endpoint just stores the latest
    observation so `/dashboard` doesn't need to reach the daemon's own
    `.brr/` cache directly. Repo-scoped consent, same "quota"-shaped gate.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="news")
    items = payload.items if permitted else []
    daemon.news_json = json.dumps([item.model_dump() for item in items], separators=(",", ":"))
    daemon.news_updated_at = now
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    return schemas.NewsOut(items=items, news_updated_at=now)


_MAX_LOOM_BYTES = 1_000_000


@router.put("/loom", response_model=schemas.LoomOut)
def put_loom(doc: dict[str, Any] = Body(...), principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Store the loom snapshot v1 verbatim (threads/inbox/loom-snapshot.md)."""
    if doc.get("v") != 1:
        raise HTTPException(status_code=422, detail="loom snapshot must carry v: 1")
    # Name the resident-row keys. Validation does not replace the blob: a dump of a
    # partial model is how a key the model forgot gets dropped on the way to the board.
    try:
        if isinstance(doc.get("presence"), dict):
            schemas.LoomPresenceIn.model_validate(doc["presence"])
        fuel = doc.get("fuel")
        if isinstance(fuel, list):
            for row in fuel:
                schemas.LoomFuelIn.model_validate(row)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    blob = json.dumps(doc, separators=(",", ":"))
    if len(blob.encode("utf-8")) > _MAX_LOOM_BYTES:
        raise HTTPException(status_code=413, detail="loom snapshot exceeds 1 MB")
    daemon = _current_daemon(db, principal)
    if daemon is None:
        daemon = _upsert_daemon(db, principal, schemas.DaemonRegister(daemon_name=LOOM_DAEMON_NAME))
    now = datetime.now(timezone.utc)
    # Threads, strands and log heads are the loom's activity: the token's
    # repo consent for that lane decides, and a refusal also drops the copy.
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="activity")
    daemon.loom_json = blob if permitted else None
    daemon.loom_updated_at = now
    if permitted:
        home_trial.start_once(db, principal.account_id)
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    if not permitted:
        raise HTTPException(status_code=PUBLISH_WITHHELD_STATUS, detail="this repo's publish scope withholds the activity lane")
    return schemas.LoomOut(loom_updated_at=now)


#: A part push is gzip JSON ``{"keys": [every part the loom holds], "parts":
#: {key: {"hash": h, "part": {...}}}}``: the changed parts, and the whole key
#: set so a thread that left the board leaves the store.
_MAX_PARTS_GZIP = 4_000_000
_MAX_PARTS_BYTES = 40_000_000
_PART_KEY = re.compile(
    r"^(index|beads|topics|unthreaded|conversation/[0-9]{1,10}|thread/[A-Za-z0-9._-]{1,180}|view/(yours|work|made))$")


#: Said to a person whose message waited past the horizon unread (Arseni's 12610, the inbox's 4lrn1).
_EXPIRED_TEXT = (
    "brnrd · automatic notice\n"
    "This message was not delivered: the brnrd on your computer did not come back within {wait}, "
    "and a message waits that long at most. Please send it again when your computer is on."
)


def _tell_expired(settings, sweep, origin) -> bool:
    """Tell a Telegram sender their message expired unread. False only when a notice was owed and did not go.

    *sweep* is one dict per sweep: after the first failed send, the rest of the sweep calls Telegram
    no more and keeps its rows for the next one, so a Telegram outage cannot hold a publish for minutes.
    """
    if origin.get('platform') != 'telegram' or not origin.get('chat_id') or not settings.telegram_bot_token:
        return True  # Nobody this cloud can tell; the row closes as before.
    if sweep.get('down'):
        return False
    from ..platforms import telegram as tg
    hours = settings.inbox_stale_event_horizon_hours
    wait = "two days" if hours == 48 else f"{hours:g} hours"
    try:
        message = origin.get('message_id')
        topic = origin.get('topic_id')
        tg.send_message(settings.telegram_bot_token, origin['chat_id'], _EXPIRED_TEXT.format(wait=wait),
                        topic_id=int(topic) if topic else None,
                        reply_to_message_id=int(message) if message else None, timeout=5)
    except Exception:
        logger.warning('expired-message notice failed chat=%s; kept for the next sweep', origin.get('chat_id'))
        sweep['down'] = True
        return False
    return True


def _letter_presence(settings, origin, verb, on):
    """Only stored event origins reach native clients. Feedback never sends words."""
    platform = origin.get('platform')
    if verb == 'working' and not on:
        return  # These platforms expire typing; GitHub has no typing primitive.
    if platform == 'telegram' and settings.telegram_bot_token:
        from ..platforms import telegram as tg
        if verb == 'seen':
            tg.mark_seen(settings.telegram_bot_token, origin['chat_id'], origin['message_id'])
        elif _should_send_typing(platform, str(origin['chat_id'])):
            tg.send_chat_action(settings.telegram_bot_token, origin['chat_id'],
                                topic_id=origin.get('topic_id'), timeout=2)
    elif platform == 'whatsapp' and settings.whatsapp_access_token and settings.whatsapp_phone_number_id:
        from ..platforms import whatsapp as wa
        if verb == 'seen' or _should_send_typing(platform, str(origin['chat_id'])):
            wa.presence(settings.whatsapp_access_token, settings.whatsapp_phone_number_id,
                        origin['chat_id'], origin['message_id'], working=verb == 'working',
                        api_base_url=settings.whatsapp_api_base_url, api_version=settings.whatsapp_api_version)
    elif platform == 'github' and verb == 'seen' and origin.get('comment_id'):
        from ..platforms import github as gh
        repo = origin['repo']
        token = settings.github_bot_token
        if origin.get('installation_id'):
            token = github_app_client.installation_access_credential(settings,
                str(origin['installation_id']), repositories=[repo.rsplit('/', 1)[-1]])['token']
        if token:
            gh.add_reaction(token, settings.github_api_base_url, settings.github_api_version, repo,
                target='review_comment' if origin.get('kind') == 'pr-review-comment' else 'issue_comment',
                target_id=int(origin['comment_id']), timeout=2)


@router.post('/loom/presence')
def loom_presence(request: Request, operations: list[schemas.LetterPresence] = Body(...),
                  principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Authorize each event against its owning account, then use its stored origin."""
    if len(operations) > 100:
        raise HTTPException(status_code=422, detail='at most 100 presence operations')
    failed = []
    for op in operations:
        event = _account_event(db, principal, op.event_id)
        if op.verb == 'disposed':
            # Retained events close silently; a purged or inaccessible event
            # has no row this account can close. Replay is harmless.
            if event is not None:
                inbox_service.close_noted(db, event)
            continue
        if event is None:
            failed.append(f'{op.event_id} {op.verb}: unknown event')
            continue
        try:
            _letter_presence(request.app.state.settings, inbox_service.reply_to_of(event), op.verb, op.on)
        except Exception as exc:
            logger.warning('letter presence failed event=%s verb=%s', op.event_id, op.verb)
            # The cloud holds shared bot credentials: its exception text leaves only redacted.
            from brr.redact import redact_detail
            detail = redact_detail(_safe_detail(str(exc)))[:200]
            failed.append(f'{op.event_id} {op.verb}: {type(exc).__name__}: {detail}')
    # The loom logs what failed: a mark nobody sees must not fail silently.
    return {'ok': not failed, 'failed': failed}


@router.post("/loom/typing")
def loom_typing(request: Request, chats: list[str] = Body(...),
                principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Typing for person letters a live local room still owes, renewed without a model.

    Authorize each chat against the account's pairing; a daemon cannot type
    at arbitrary Telegram users. A batch is bounded and coalesced by chat.
    """
    if len(chats) > 100:
        raise HTTPException(status_code=422, detail="at most 100 typing targets")
    settings = request.app.state.settings
    for stream in set(chats):
        target = _cloud_chat_target(stream)
        if target is None or target[0] != "telegram":
            continue
        platform, chat_id, topic_id = target
        route = db.execute(select(ChannelRoute).where(
            ChannelRoute.account_id == principal.account_id,
            ChannelRoute.platform == platform, ChannelRoute.channel_id == chat_id,
            ChannelRoute.topic_id == (str(topic_id) if topic_id is not None else None),
        )).scalar_one_or_none()
        if route is not None and _should_send_typing(platform, chat_id):
            _send_typing_indicator(settings, platform, chat_id, topic_id)
    return {"ok": True}


@router.get("/loom/files/wanted")
async def loom_files_wanted(request: Request, wait: float | None = Query(default=None, ge=0),
                            principal: Principal = Depends(require_daemon), db: Session = Depends(get_db)):
    """The picture shas a browser waits on for this account (``file_proxy``), long-polled like the inbox."""
    account_id = principal.account_id
    release_read(db, principal)
    db.rollback()
    limit = request.app.state.settings.inbox_long_poll_max_s
    shas = await request.app.state.file_proxy.wanted(account_id, limit if wait is None else min(wait, limit))
    return {"shas": shas}


def _loom_file_answer(sha: str, request: Request, principal: Principal, db: Session,
                      found: tuple[str, bytes] | None, permitted: bool) -> Response:
    account_id = principal.account_id
    release_read(db, principal)
    db.rollback()
    if not permitted:
        request.app.state.file_proxy.answer(account_id, sha, None)
        raise HTTPException(status_code=PUBLISH_WITHHELD_STATUS,
                            detail="this repo's publish scope withholds the activity lane")
    waited = request.app.state.file_proxy.answer(account_id, sha, found)
    return Response(status_code=200 if waited else 204)


@router.put("/loom/files/{sha}")
async def put_loom_file(sha: str, request: Request, principal: Principal = Depends(require_daemon),
                        db: Session = Depends(get_db)):
    """A wanted picture's bytes, handed to the browser waiting on it; never written to the database or disk."""
    import hashlib
    from brr.loom.runtime.attachment import sniff
    from ..file_proxy import IMAGE_TYPES

    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise HTTPException(status_code=404, detail="no file")
    cap = 50 << 20  # the resident send path also carries documents up to 50 MB
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > cap:
            request.app.state.file_proxy.answer(principal.account_id, sha, None)
            raise HTTPException(status_code=413, detail="file too large")
    raw = bytes(body)
    if hashlib.sha256(raw).hexdigest() != sha:
        raise HTTPException(status_code=422, detail="sha does not match the body")
    mime = sniff(raw[:64])
    if mime not in IMAGE_TYPES:
        # Active formats (HTML/SVG included) are downloads, never same-origin pages.
        mime = "application/octet-stream"
    # The board's lane: a repo whose publish scope withholds activity hands no picture on.
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="activity")
    return _loom_file_answer(sha, request, principal, db, (mime, raw), permitted)


@router.delete("/loom/files/{sha}")
async def refuse_loom_file(sha: str, request: Request, principal: Principal = Depends(require_daemon),
                           db: Session = Depends(get_db)):
    """The loom does not hold that picture, or will not show it: the browser stops waiting and draws its label."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise HTTPException(status_code=404, detail="no file")
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="activity")
    return _loom_file_answer(sha, request, principal, db, None, permitted)


@router.put("/loom/parts")
async def put_loom_parts(request: Request, background: BackgroundTasks, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Store the board parts whose hash moved; answer every hash now held.

    Only the body read is async. The rest (gunzip up to 40 MB, the parse, a re-gzip per part, the writes) runs on
    a worker thread: on the event loop it stalled every other request for each push, every 2 s while a loom is busy,
    the board's own agree included (10099).
    """
    raw = await request.body()
    permitted = functools.partial(publish_scope.lane_permitted, db, repo_id=principal.repo_id, lane="activity")
    if not await anyio.to_thread.run_sync(permitted):
        await anyio.to_thread.run_sync(_drop_loom_parts, principal, db)
        raise HTTPException(status_code=PUBLISH_WITHHELD_STATUS, detail="this repo's publish scope withholds the activity lane")
    hashes, events = await anyio.to_thread.run_sync(
        _store_loom_parts, raw, request.headers.get("content-encoding"), principal, db
    )
    if events:
        background.add_task(apns.send_board_alerts, request.app.state.SessionLocal,
                            request.app.state.settings, principal.account_id, events)
    return hashes


def _drop_loom_parts(principal: Principal, db: Session) -> None:
    """A refusal also drops the copy, as the snapshot does. The daemon row stays: brnrd.dev asks consent of it."""
    from .pages import drop_pages
    daemon = _current_daemon(db, principal)
    if daemon is None:
        daemon = _upsert_daemon(db, principal, schemas.DaemonRegister(daemon_name=LOOM_DAEMON_NAME))
    db.execute(delete(LoomPart).where(LoomPart.daemon_id == daemon.id))
    drop_pages(db, principal.account_id, principal.repo_id)
    db.commit()


def _store_loom_parts(raw: bytes, encoding: str | None, principal: Principal, db: Session) -> tuple[dict, list]:
    if len(raw) > _MAX_PARTS_GZIP:
        raise HTTPException(status_code=413, detail="loom parts push exceeds 4 MB")
    if (encoding or "").strip() == "gzip":
        try:
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(_MAX_PARTS_BYTES + 1)
        except (OSError, EOFError) as exc:
            raise HTTPException(status_code=400, detail="loom parts: bad gzip") from exc
        if len(raw) > _MAX_PARTS_BYTES:
            raise HTTPException(status_code=413, detail="loom parts exceed 40 MB")
    try:
        doc = json.loads(raw)
        keys = set(doc["keys"])
        parts = dict(doc.get("parts") or {})
        if not all(isinstance(k, str) and _PART_KEY.match(k) for k in keys | set(parts)):
            raise ValueError("a part key is index, beads, topics, unthreaded, conversation/<n>, thread/<id> or view/<name>")
        if not set(parts) <= keys:
            raise ValueError("a pushed part is not in keys")
        rows = {k: (str(v["hash"])[:64], v["part"]) for k, v in parts.items()}
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=_safe_detail(f"loom parts: {exc}")) from exc
    daemon = _current_daemon(db, principal)
    if daemon is None:
        daemon = _upsert_daemon(db, principal, schemas.DaemonRegister(daemon_name=LOOM_DAEMON_NAME))
    now = datetime.now(timezone.utc)
    held = {row.key: row for row in db.execute(select(LoomPart).where(LoomPart.daemon_id == daemon.id)).scalars()}
    for key in set(held) - keys:
        db.delete(held.pop(key))
    for key, (digest, part) in rows.items():
        body = gzip.compress(json.dumps(part, separators=(",", ":")).encode(), 6)
        row = held.get(key)
        if row is None:
            row = held[key] = LoomPart(daemon_id=daemon.id, key=key)
            db.add(row)
        row.account_id, row.repo_id = principal.account_id, principal.repo_id
        row.hash, row.body, row.updated_at = digest, body, now
    daemon.online = True
    daemon.last_seen_at = now
    home_trial.start_once(db, principal.account_id)
    events = apns.claim_board_alerts(db, principal.account_id, rows.get("index", ("", {}))[1], held)
    db.commit()
    return {"hashes": {key: row.hash for key, row in held.items()}}, events


@router.put("/runners", response_model=schemas.RunnersOut)
def put_runners(payload: schemas.RunnersReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's runner-catalog snapshot (#328 spool rack).

    Same last-write-wins mirror shape as `put_quota` above: the daemon owns
    the discovery (`src/brr/gates/cloud.py::_runners_snapshot` reads the
    locally-probed catalog), this endpoint just stores the latest projection
    so the dashboard can render which bodies the account's daemons can
    actually wake, and which one the config currently pins.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    # Server-side enforcement at the publish seam (#417 legal pack item 2).
    # Content only — the wake-request piggyback below is the dashboard's
    # inbound control channel, not outbound repo-derived content, and #417
    # already flagged that channel as bidirectional and unresolved; this
    # consent step narrows what leaks, not whether "wake this runner" works.
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="runners")
    profiles = payload.profiles if permitted else []
    environments = payload.environments if permitted else []
    daemon.runners_json = json.dumps(
        [profile.model_dump(by_alias=True, exclude_none=True) for profile in profiles],
        separators=(",", ":"),
    )
    daemon.runners_default = payload.default if permitted else None
    daemon.daemon_config_json = json.dumps(
        [entry.model_dump() for entry in payload.config] if permitted else [],
        separators=(",", ":"),
    )
    daemon.environment_default = payload.environment_default if permitted else None
    daemon.environments_json = json.dumps(
        [option.model_dump(exclude_none=True) for option in environments],
        separators=(",", ":"),
    )
    # #932 conversation-sticky mirror. The daemon owns the record; this is
    # the rack's read of it. The release ask (`runner_sticky_release_at`)
    # clears once the reported sticky is gone or postdates the ask — either
    # way the ask is spent.
    sticky = payload.sticky if permitted else None
    daemon.runner_sticky_json = (
        json.dumps(sticky.model_dump(mode="json", exclude_none=True), separators=(",", ":"))
        if sticky is not None
        else None
    )
    release_at = daemon.runner_sticky_release_at
    if release_at is not None:
        claimed = sticky.claimed_at if sticky is not None else None
        if sticky is None or (
            claimed is not None
            and claimed.replace(tzinfo=claimed.tzinfo or timezone.utc)
            > release_at.replace(tzinfo=release_at.tzinfo or timezone.utc)
        ):
            daemon.runner_sticky_release_at = None
            release_at = None
    daemon.runners_updated_at = now
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    # #328 tap-to-request piggyback, now one-way (#733): hand back the
    # account's still-pending tap (if any) so the daemon learns one exists
    # within a publish tick. Retiring it is no longer the daemon's to report
    # — `claim_wake_request` below decides and retires in one transaction.
    pending = wake_requests.pending_for_account(db, principal.account_id)
    return schemas.RunnersOut(
        profiles=profiles,
        default=payload.default if permitted else None,
        environment_default=payload.environment_default if permitted else None,
        environments=environments,
        runners_updated_at=now,
        pending_wake_request=(
            schemas.RunnerWakeRequestOut(**wake_requests.view(pending))
            if pending is not None
            else None
        ),
        sticky_release_at=release_at,
    )


def _published_profile_names(daemon: Daemon) -> set[str] | None:
    """Profile names in this daemon's last published rack, or None.

    None means "no usable catalog" — an unregistered or unparseable one, or
    a publish-scope denial that blanked the lane — and the claim ladder skips
    the availability rung rather than refusing every tap. Refusing on an
    absent catalog would turn a consent setting into a silent wake-tap
    outage, which is precisely the invisible failure #733 is about.
    """
    try:
        rows = json.loads(daemon.runners_json or "[]")
    except ValueError:
        return None
    if not isinstance(rows, list):
        return None
    names = {
        str(row.get("name") or "").strip()
        for row in rows
        if isinstance(row, dict) and str(row.get("name") or "").strip()
    }
    return names or None


@router.post("/runners/wake-request/claim", response_model=schemas.WakeRequestClaimOut)
def claim_wake_request(payload: schemas.WakeRequestClaim, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Decide a spool-rack tap's fate for one dispatching wake (#733).

    The one claim point. A daemon calls this at dispatch, once, and only
    when its presence-bit mirror says a tap exists at all; the answer comes
    back with the row already at its final status, so there is no window in
    which the two sides disagree about whether the tap was spent.

    Same daemon-principal auth as `put_runners` above, and for the same
    reason: the rack this claim is judged against is the one *this* daemon
    published. Current daemons send the same catalog's names with the claim,
    so an older published snapshot cannot veto newly discovered profiles.
    Older daemons continue to use their last published rack.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    daemon.online = True
    daemon.last_seen_at = datetime.now(timezone.utc)
    db.commit()
    result = wake_requests.claim(
        db,
        principal.account_id,
        request_id=payload.request_id,
        event_id=payload.event_id,
        source=payload.source,
        event_created=payload.event_created,
        daemon_now=payload.daemon_now,
        known_profiles=(
            set(payload.known_profiles)
            if payload.known_profiles is not None and publish_scope.lane_permitted(
                db, repo_id=principal.repo_id, lane="runners",
            )
            else _published_profile_names(daemon)
        ),
    )
    return schemas.WakeRequestClaimOut(**result)


@router.put("/live-runs", response_model=schemas.LiveRunsOut)
def put_live_runs(request: Request, payload: schemas.LiveRunsReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's live/coexisting-runs snapshot (#258).

    Same last-write-wins shape as `put_quota` above: the daemon owns the
    read (`src/brr/gates/cloud.py::_live_runs_snapshot`, sourced from the
    local presence registry), this endpoint just stores the latest report.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    # Server-side enforcement at the publish seam (#417 legal pack item 2).
    # Content only (`card_text` is the sharpest fact in this whole lane) —
    # the run-stop piggyback below is the dashboard's inbound control
    # channel, same unresolved-bidirectionality note as `put_runners`.
    #
    # Per *row*, not per token (#714): this lane's rows each name their own
    # `repo_label` and the daemon collects them across every repo in the
    # account context, so gating on the publishing token's repo let a
    # sibling's token ship a repo that had recorded `none`.
    # Per *row*, not per report (#685 ask 2). This lane publishes every live
    # run on the daemon in one PUT, so a typed `list[LiveRunIn]` on the
    # request body meant one over-long field on one row 422'd the batch and
    # took the whole live surface dark — re-attempted every 3s. Rows are
    # validated one at a time here: display fields truncate inside `LiveRunIn`,
    # and a row whose *identity* is unusable costs that row alone.
    intake = schemas.isolate_live_runs(payload.runs)
    runs = publish_scope.permitted_rows(
        db,
        intake.runs,
        account_id=principal.account_id,
        publisher_repo_id=principal.repo_id,
        lane="live_runs",
    )
    # `daemon_mood` is the *daemon's* face, not any one repo's content — it
    # has no `repo_label` to resolve, so the publishing token's consent is
    # the only consent that could speak for it. Left token-keyed on purpose
    # (#714): per-row keying here would have nothing to key on.
    permitted = publish_scope.lane_permitted(db, repo_id=principal.repo_id, lane="live_runs")
    daemon.live_runs_json = json.dumps([run.model_dump() for run in runs], separators=(",", ":"))
    daemon.live_runs_updated_at = now
    daemon.spawn_max_concurrent = payload.spawn_max_concurrent
    daemon.daemon_mood_json = (
        json.dumps(payload.daemon_mood.model_dump(), separators=(",", ":"))
        if permitted and payload.daemon_mood is not None
        else None
    )
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    # Presence, the relay half (design-the-continuous-seat.md §Presence,
    # task 1): a row reporting `composing` gets one platform chat action,
    # rate-limited per chat — over the *permitted* rows, so a repo whose
    # consent excludes "live_runs" never has its correspondent typed at
    # either.
    settings = request.app.state.settings
    for run in runs:
        if not run.composing:
            continue
        target = _cloud_chat_target(run.stream)
        if target is None:
            continue
        platform, chat_id, topic_id = target
        if not _should_send_typing(platform, chat_id):
            continue
        _send_typing_indicator(settings, platform, chat_id, topic_id)
    # #476 wyrd §3 stop piggyback, mirroring the #328 wake-request handshake
    # on `put_runners`: retire the stops this daemon just dispatched into the
    # kill path, then hand back the account's still-pending ones so a user's
    # tap reaches a burning run within one publish tick.
    run_stop_requests.mark_consumed(
        db, principal.account_id, payload.consumed_run_stop_request_ids,
    )
    pending_stops = run_stop_requests.pending_for_account(db, principal.account_id)
    # the-parked-seat-has-two-buttons: same ack-then-serve handshake, for a
    # held seat's release and respawn-on-another-core.
    run_release_requests.mark_consumed(
        db, principal.account_id, payload.consumed_run_release_request_ids,
    )
    pending_releases = run_release_requests.pending_for_account(db, principal.account_id)
    run_respawn_requests.mark_consumed(
        db, principal.account_id, payload.consumed_run_respawn_request_ids,
    )
    pending_respawns = run_respawn_requests.pending_for_account(db, principal.account_id)
    return schemas.LiveRunsOut(
        runs=runs,
        live_runs_updated_at=now,
        spawn_max_concurrent=payload.spawn_max_concurrent,
        pending_run_stop_requests=[
            schemas.RunStopRequestOut(**run_stop_requests.view(row))
            for row in pending_stops
        ],
        pending_run_release_requests=[
            schemas.RunReleaseRequestOut(**run_release_requests.view(row))
            for row in pending_releases
        ],
        pending_run_respawn_requests=[
            schemas.RunRespawnRequestOut(**run_respawn_requests.view(row))
            for row in pending_respawns
        ],
        # Say what was dropped (#685 ask 2, guard C). A row that silently
        # stops appearing and a daemon with nothing to report look identical
        # from the outside — #632's shape exactly.
        runs_rejected=intake.rejected,
        fields_truncated=intake.truncated,
    )


@router.put("/pr-review-queue", response_model=schemas.PRReviewQueueOut)
def put_pr_review_queue(payload: schemas.PRReviewQueueReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's open-PR review queue snapshot (#259).

    Same last-write-wins shape as `put_live_runs`: the daemon owns the
    `gh pr list` read, this endpoint stores the latest account-scoped queue
    for the dashboard.
    """
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    # Server-side enforcement at the publish seam (#417 legal pack item 2),
    # keyed per row on the repo each PR is *about* (#714) — the queue is
    # account-scoped by construction (`cloud.py::_pr_review_repo_labels`
    # iterates the whole account context), so the publishing token's repo
    # was never the right subject.
    prs = publish_scope.permitted_rows(
        db,
        payload.prs,
        account_id=principal.account_id,
        publisher_repo_id=principal.repo_id,
        lane="pr_review_queue",
    )
    daemon.pr_review_queue_json = json.dumps([pr.model_dump() for pr in prs], separators=(",", ":"))
    daemon.pr_review_queue_updated_at = now
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    return schemas.PRReviewQueueOut(prs=prs, pr_review_queue_updated_at=now)


@router.put("/run-ledger", response_model=schemas.RunLedgerOut)
def put_run_ledger(payload: schemas.RunLedgerReport, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Replace this daemon's closed-run receipt snapshot (#271)."""
    daemon = _current_daemon(db, principal)
    if daemon is None:
        raise HTTPException(status_code=404, detail="no daemon registered for this token")
    now = datetime.now(timezone.utc)
    # Server-side enforcement at the publish seam (#417 legal pack item 2),
    # keyed per row on the repo each receipt is *about* (#714) — a closed-run
    # row carries its own `repo_label` and the ledger spans the account.
    rows = publish_scope.permitted_rows(
        db,
        payload.rows,
        account_id=principal.account_id,
        publisher_repo_id=principal.repo_id,
        lane="run_ledger",
    )
    daemon.run_ledger_json = json.dumps([row.model_dump() for row in rows], separators=(",", ":"))
    daemon.run_ledger_updated_at = now
    daemon.online = True
    daemon.last_seen_at = now
    db.commit()
    return schemas.RunLedgerOut(rows=rows, run_ledger_updated_at=now)


@router.get("/inbox", response_model=schemas.InboxResponse)
async def inbox(request: Request, since: int | None = Query(default=None), wait: float | None = Query(default=None),
                loom_drafts: bool = False, principal: Principal = Depends(home_access.daemon_gate),
                db: Session = Depends(get_db)):
    settings = request.app.state.settings
    # The auth read must not outlive this line: the wait below is up to 25 s,
    # and every read after it uses its own short session (auth.release_read).
    release_read(db, principal)
    since_seq = since if since is not None else 0
    repo_ids, repo_labels, since_seq = await anyio.to_thread.run_sync(
        _inbox_scope,
        request.app.state.SessionLocal,
        principal,
        since_seq,
    )
    max_wait = settings.inbox_long_poll_max_s if wait is None else max(0.0, min(wait, settings.inbox_long_poll_max_s))
    # Touch on arrival as well as on return: a daemon parked in a long-poll is
    # listening, and the webhook's 2-minute liveness read must see it so. A
    # touch only on return let one dropped poll plus the client's timeout read
    # as "isn't reachable" while the loom was up (web-main, 2026-10-29).
    await anyio.to_thread.run_sync(
        _touch_daemon_from_factory,
        request.app.state.SessionLocal,
        principal,
    )
    @contextmanager
    def poll_session():
        with request.app.state.SessionLocal() as db:
            telegram_holds.release_due(db, settings, principal.account_id, repo_ids)
            yield db

    events = await inbox_service.long_poll_many(
        poll_session,
        repo_ids,
        since_seq,
        max_wait_s=max_wait,
        interval_s=settings.inbox_poll_interval_s,
        limit=settings.inbox_page_limit,
        # A relay that predates drafts would turn them into actionable letters.
        allow_drafts=loom_drafts,
    )
    cursor = max((e.seq for e in events), default=since_seq)
    await anyio.to_thread.run_sync(
        _touch_daemon_from_factory,
        request.app.state.SessionLocal,
        principal,
    )
    return schemas.InboxResponse(
        events=[
            schemas.EventOut(
                **inbox_service.event_to_dict(
                    event, repo_label=repo_labels.get(event.repo_id),
                )
            )
            for event in events
        ],
        cursor=cursor,
        server=_server_fingerprint(settings),
    )


def _server_fingerprint(settings) -> schemas.ServerFingerprint:
    """What prod is actually running, riding the inbox long-poll for free.

    Booleans only for the two credential fields — see
    ``schemas.ServerGithubOut``. Everything else is the *effective* config
    already visible to anyone who reads an issue the bot commented on.
    """
    from .. import version_info

    return schemas.ServerFingerprint(
        build=schemas.ServerBuildOut(**version_info.build_info()),
        github=schemas.ServerGithubOut(
            bot_login=str(settings.github_bot_login or "").strip().lstrip("@"),
            app_slug=str(settings.github_app_slug or ""),
            trigger_label=str(settings.github_trigger_label or ""),
            trigger_aliases=[
                a.strip()
                for a in str(settings.github_trigger_aliases or "").split(",")
                if a.strip()
            ],
            webhook_secret_set=bool(settings.github_webhook_secret),
            bot_token_set=bool(settings.github_bot_token),
            app_id_set=bool(str(settings.github_app_id or "").strip()),
            app_key_set=bool(str(settings.github_app_private_key_b64 or "").strip()),
        ),
    )


def _safe_detail(text: str) -> str:
    """Last line before an exception string becomes an HTTP body.

    The source boundary in :mod:`..platforms.telegram` already redacts, and
    that is where the fix belongs. This is the *mechanism* under it: the
    boundary is a habit six call sites keep today, and a class defined by
    listing its members meets the member nobody listed — the seventh
    ``httpx`` call added here next month will not remember. Redaction is
    structural (it needs no token in hand), so a sink can afford to run it
    unconditionally. Cheap, idempotent, and it never changes a status code
    or removes a diagnosis.
    """
    from ..platforms.telegram import redact_secrets

    return redact_secrets(text)


@router.post("/responses", response_model=schemas.ResponseAck)
def post_response(request: Request, payload: schemas.ResponsePost, principal: Principal = Depends(admit_send), db: Session = Depends(get_db)):
    owned_event = _account_event(db, principal, payload.event_id)
    if owned_event is None:
        raise HTTPException(status_code=404, detail="event not found for this account")
    try:
        result = inbox_service.record_response(db, repo_id=owned_event.repo_id, event_id=payload.event_id, body_markdown=payload.body_markdown, status=payload.status, forwarder=request.app.state.forwarder, conversation_id=payload.conversation_id)
    except inbox_service.DeliveryError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_safe_detail(f"forward to platform failed: {e}")) from e
    if result is None:
        raise HTTPException(status_code=404, detail="event not found for this account")
    _touch_daemon(db, principal)
    return schemas.ResponseAck(event_id=payload.event_id, forwarded=True, message_id=result.message_id)


#: Bound the legacy latest-chat search. Explicit destinations must be
#: checked against all retained account events; stream that search in
#: batches of the same size rather than loading the history into memory.
_MESSAGE_SCAN_LIMIT = 200


def _account_repo_ids(db: Session, account_id: str) -> set[str]:
    return set(db.execute(select(Repo.id).where(Repo.account_id == account_id)).scalars())


def _most_recent_reply_to(db: Session, account_id: str, platform: str, chat_id: str | int | None = None) -> dict[str, Any] | None:
    """Latest matching address, restricted to ``chat_id`` when supplied.

    #1205's fresh-send primitive has no inbound event to answer against, so
    it borrows the address of whichever conversation last had one — read
    straight off the events table's own ``reply_to`` targets, the same
    per-event addressing every ordinary reply already resolves through
    (``inbox_service.reply_to_of``). Deliberately **not** ``ChannelRoute``:
    that table records *pairing* (when a chat first linked a repo), never
    *activity* (which chat spoke last) — resolving "most recently active"
    from it would be guessing from the wrong column. The issue that asked
    for this endpoint said it plainly: study what the server can already
    answer before inventing a new table to hold a fact one already carries.
    """
    repo_ids = _account_repo_ids(db, account_id)
    if not repo_ids:
        return None
    query = (
        select(Event.reply_to)
        .where(Event.repo_id.in_(repo_ids), Event.source != inbox_service.LOOM_DRAFT_SOURCE)
        # `seq` (autoincrement) as the tiebreak: two events minted within
        # the same `created_at` tick (same-millisecond enqueues, a burst)
        # would otherwise order arbitrarily against each other.
        .order_by(Event.created_at.desc(), Event.seq.desc())
    )
    if chat_id is None:
        query = query.limit(_MESSAGE_SCAN_LIMIT)
    else:
        query = query.execution_options(yield_per=_MESSAGE_SCAN_LIMIT)
    with db.execute(query) as rows:
        for blob in rows.scalars():
            reply_to = inbox_service.decode_reply_to(blob)
            target = reply_to.get("chat_id")
            if reply_to.get("platform") == platform and target not in (None, ""):
                if chat_id is None or str(target) == str(chat_id):
                    return reply_to
    return None


def _telegram_fresh_send(settings, reply_to: dict[str, Any], body_markdown: str) -> str:
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=503, detail="telegram is not configured on this deployment")
    from ..platforms import telegram as tg

    message_id = tg.send_fresh_message(
        settings.telegram_bot_token,
        reply_to["chat_id"],
        body_markdown,
        topic_id=reply_to.get("topic_id") or None,
    )
    if message_id is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="telegram accepted the send but returned no message id",
        )
    return message_id


def _whatsapp_fresh_send(settings, reply_to: dict[str, Any], body_markdown: str) -> str:
    if not (settings.whatsapp_access_token and settings.whatsapp_phone_number_id):
        raise HTTPException(status_code=503, detail="whatsapp is not configured on this deployment")
    from ..platforms import whatsapp as wa

    try:
        message_id = wa.send_message(
            settings.whatsapp_access_token,
            settings.whatsapp_phone_number_id,
            str(reply_to["chat_id"]),
            body_markdown,
            api_base_url=settings.whatsapp_api_base_url,
            api_version=settings.whatsapp_api_version,
        )
    except wa.WindowClosed as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_safe_detail(f"whatsapp 24h window closed: {e}"),
        ) from e
    if message_id is None:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="whatsapp accepted the send but returned no message id",
        )
    return message_id


# One platform -> resolver mapping, in the shape ``inbox.make_default_forwarder``'s
# own ``handlers`` table already uses for the *reply* direction (#1205): the set
# of platforms this endpoint can actually originate a fresh send on is exactly
# this dict's keys, so adding one is adding one entry here rather than widening
# an ``if platform != "telegram"`` that would silently overclaim coverage for
# whatever comes after it. Unsupported platforms answer 501.
_MESSAGE_SENDERS: dict[str, Callable[[Any, dict[str, Any], str], str]] = {
    "telegram": _telegram_fresh_send,
    "whatsapp": _whatsapp_fresh_send,
}


@router.post("/messages", response_model=schemas.MessageAck)
def post_message(
    request: Request,
    payload: schemas.MessagePost,
    principal: Principal = Depends(admit_send),
    db: Session = Depends(get_db),
):
    """#1205's fresh-send primitive — an unaddressed send, no inbound event.

    Keyed on platform chat identity rather than an ``event_id``:
    An explicit ``chat_id`` must match an event owned by the account; it
    never falls back to another chat. Without it, ``_most_recent_reply_to``
    resolves the most recently active conversation on ``payload.platform``.
    A platform with no resolver in
    ``_MESSAGE_SENDERS`` is an honest 501; a resolver that finds nothing to
    address is an honest 404 — neither path ever returns 200 having sent
    nothing, the exact failure mode this endpoint exists to retire (see the
    issue's "corpses on disk" autopsy).
    """
    settings = request.app.state.settings
    handler = _MESSAGE_SENDERS.get(payload.platform)
    if handler is None:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"platform {payload.platform!r} has no fresh-send primitive yet",
        )
    reply_to = _most_recent_reply_to(db, principal.account_id, payload.platform, payload.chat_id)
    if reply_to is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"unknown {payload.platform} chat {payload.chat_id!r} for this account"
                if payload.chat_id is not None
                else f"no resolvable {payload.platform} conversation for this account"
            ),
        )
    try:
        message_id = handler(settings, reply_to, payload.body_markdown)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=_safe_detail(f"{payload.platform} send failed: {e}"),
        ) from e
    _touch_daemon(db, principal)
    return schemas.MessageAck(platform=payload.platform, message_id=message_id)


#: Telegram's own ceiling for a bot's upload: a larger body is refused unread.
_MAX_FILE_BYTES = 50 * 1024 * 1024


@router.post("/files", response_model=schemas.MessageAck)
async def post_file(
    request: Request,
    platform: str = Query("telegram", min_length=1, max_length=32),
    chat_id: str = Query(..., min_length=1, max_length=64),
    name: str = Query(..., min_length=1, max_length=255),
    reply_to: str | None = Query(None, max_length=64),
    principal: Principal = Depends(admit_send),
    db: Session = Depends(get_db),
):
    """Send one file to a known account chat: the outbound twin of the attachment proxy.

    The body is the file's bytes. They pass through memory to the platform
    and are never stored, as an incoming attachment is never stored. The chat
    must be one an event of this account came from, as for ``/messages``.
    ``reply_to`` threads the file under a message already sent (the text it
    belongs to). A picture goes as a photo, anything else as a document.
    """
    if platform != "telegram":
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"platform {platform!r} cannot carry a file yet",
        )
    declared = request.headers.get("content-length")
    if declared and declared.isdecimal() and int(declared) > _MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail="file exceeds the 50 MB a Telegram bot may send")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_FILE_BYTES:
            raise HTTPException(status_code=413, detail="file exceeds the 50 MB a Telegram bot may send")
        chunks.append(chunk)
    content = b"".join(chunks)
    if reply_to is not None and not reply_to.isdecimal():
        raise HTTPException(status_code=422, detail="reply_to is not a Telegram message id")
    if not content:
        raise HTTPException(status_code=422, detail="empty file")
    settings = request.app.state.settings

    def send() -> str:
        address = _most_recent_reply_to(db, principal.account_id, platform, chat_id)
        if address is None:
            raise HTTPException(status_code=404, detail=f"unknown {platform} chat {chat_id!r} for this account")
        if not settings.telegram_bot_token:
            raise HTTPException(status_code=503, detail="telegram is not configured on this deployment")
        from ..platforms import telegram as tg
        try:
            message_id = tg.send_file(
                settings.telegram_bot_token, address["chat_id"], name, content,
                topic_id=address.get("topic_id") or None,
                reply_to_message_id=None if reply_to is None else int(reply_to),
            )
        except httpx.HTTPError as e:
            # No answer from Telegram: the file may have arrived. 504 keeps
            # it uncertain for the daemon. 422 below is Telegram's refusal:
            # never sent, and a gateway's own 502 cannot be mistaken for it.
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=_safe_detail(f"{platform} file send gave no answer: {e}"),
            ) from e
        except Exception as e:
            raise HTTPException(
                status_code=422,
                detail=_safe_detail(f"{platform} refused the file: {e}"),
            ) from e
        if message_id is None:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="telegram accepted the file but returned no message id",
            )
        _touch_daemon(db, principal)
        return message_id

    message_id = await anyio.to_thread.run_sync(send)
    return schemas.MessageAck(platform=platform, message_id=message_id)


@router.post("/card", response_model=schemas.CardAck)
def post_card(request: Request, payload: schemas.CardPost, principal: Principal = Depends(admit_send), db: Session = Depends(get_db)):
    settings = request.app.state.settings
    event = _account_event(db, principal, payload.event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="event not found for this account")
    # Deliberately no responded-guard here: a respawn continuation run rides
    # its parent's event, so cards must keep flowing after the parent's
    # terminal close (2026-07-21 — the mega run whose status card vanished).
    # Card sends/edits are already idempotent via message_id.
    reply_to = inbox_service.reply_to_of(event)
    platform = reply_to.get("platform")
    if platform == "whatsapp" and settings.whatsapp_access_token and settings.whatsapp_phone_number_id:
        from ..platforms import whatsapp as wa

        # The Cloud API has no operation for editing an already-sent message.
        # A WhatsApp card is therefore one bounded, threaded working notice;
        # later lifecycle packets retain its receipt without sending again.
        # The ordinary response relay remains the terminal transition.
        if payload.message_id is not None:
            _touch_daemon(db, principal)
            return schemas.CardAck(event_id=payload.event_id, message_id=payload.message_id)
        try:
            mid = wa.send_message(
                settings.whatsapp_access_token,
                settings.whatsapp_phone_number_id,
                reply_to["chat_id"],
                payload.text,
                api_base_url=settings.whatsapp_api_base_url,
                api_version=settings.whatsapp_api_version,
                reply_to_message_id=reply_to.get("message_id") or None,
            )
            _touch_daemon(db, principal)
            return schemas.CardAck(event_id=payload.event_id, message_id=mid)
        except wa.WindowClosed as e:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=_safe_detail(f"whatsapp card relay failed: {e}"),
            ) from e
        except Exception as e:
            # Meta/network error strings can echo request material. The
            # transport class is enough diagnosis here; keep the raw detail
            # server-side rather than reflecting it through the daemon API.
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="whatsapp card relay failed",
            ) from e
    if platform != "telegram" or not settings.telegram_bot_token:
        return schemas.CardAck(event_id=payload.event_id, message_id=None)
    from ..platforms import telegram as tg
    try:
        if payload.message_id is None:
            mid = tg.send_card(settings.telegram_bot_token, reply_to["chat_id"], payload.text, topic_id=reply_to.get("topic_id") or None, reply_to_message_id=reply_to.get("message_id") or None)
            _touch_daemon(db, principal)
            return schemas.CardAck(event_id=payload.event_id, message_id=mid)
        tg.edit_card(settings.telegram_bot_token, reply_to["chat_id"], payload.message_id, payload.text)
        _touch_daemon(db, principal)
        return schemas.CardAck(event_id=payload.event_id, message_id=payload.message_id)
    except tg.CardGone as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_safe_detail(f"card not editable: {e}")) from e
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_safe_detail(f"card relay failed: {e}")) from e


_PLAIN_MEDIA_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*/[A-Za-z0-9][A-Za-z0-9.+-]*")


def _pointer_media_type(pointer: dict) -> str:
    """The pointer's mime_type comes from the sender's client: keep it only
    when it is a plain type/subtype, else guess from the name."""
    declared = str(pointer.get("mime_type") or "").strip()
    if _PLAIN_MEDIA_TYPE.fullmatch(declared):
        return declared
    return mimetypes.guess_type(str(pointer.get("filename") or ""))[0] or "application/octet-stream"


@router.get("/events/{event_id}/attachments/{index}")
def event_attachment(event_id: str, index: int, request: Request, principal: Principal = Depends(home_access.daemon_gate), db: Session = Depends(get_db)):
    """#525 — read-through proxy for a queued event's image attachment.

    The server holds only *pointers* (models.Event.attachments_json); this
    endpoint resolves the platform pointer fresh on every request and streams
    the bytes through memory — nothing lands at rest server-side (#543 bounded
    mirror, #542 pointer-not-copy). The same daemon credential as the inbox
    pull scopes access to its repo. Upstream media links can expire: failures
    surface as honest HTTP errors (502/413) for the daemon to annotate, never
    fabricated or silently empty bytes.
    """
    settings = request.app.state.settings
    event = _account_event(db, principal, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="event not found for this repo")
    pointers = inbox_service.attachments_of(event)
    if not 0 <= index < len(pointers):
        # Also the shape a closed/aged-out event answers with — pointers are
        # cleared alongside the body, so "no such attachment" is honest.
        raise HTTPException(status_code=404, detail="no such attachment")
    pointer = pointers[index]
    max_bytes = max(1, int(settings.telegram_media_max_mb)) * 1024 * 1024
    platform = str(pointer.get("platform") or event.source or "telegram")
    if platform == "whatsapp":
        if not settings.whatsapp_access_token:
            raise HTTPException(status_code=503, detail="whatsapp is not configured")
        from ..platforms import whatsapp as wa
        try:
            info = wa.resolve_media(
                settings.whatsapp_access_token,
                str(pointer.get("media_id") or ""),
                api_base_url=settings.whatsapp_api_base_url,
                api_version=settings.whatsapp_api_version,
            )
            declared = info.get("file_size")
            if isinstance(declared, int) and declared > max_bytes:
                raise wa.MediaTooLarge("declared media size exceeds cap")
            content = wa.fetch_media_bytes(
                settings.whatsapp_access_token,
                str(info["url"]),
                max_bytes=max_bytes,
            )
        except wa.MediaNotFound as e:
            raise HTTPException(status_code=404, detail="whatsapp attachment not found") from e
        except wa.MediaTooLarge as e:
            raise HTTPException(status_code=413, detail=f"attachment exceeds the {settings.telegram_media_max_mb} MB cap") from e
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail="whatsapp attachment unavailable") from e
        _touch_daemon(db, principal)
        media_type = str(info.get("mime_type") or pointer.get("mime_type") or "application/octet-stream")
        return Response(content=content, media_type=media_type)
    if platform == "web":
        # A file picked on the board: the bytes wait in RAM until this fetch (web_files), never on disk.
        token = str(pointer.get("token") or "")
        held = request.app.state.web_files.get(token, principal.account_id)
        if held is None:
            raise HTTPException(status_code=404, detail="web attachment expired")
        request.app.state.web_files.fetched(token)
        _touch_daemon(db, principal)
        return Response(content=held.content, media_type=held.mime)
    if platform != "telegram":
        raise HTTPException(status_code=502, detail="unsupported attachment platform")
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=503, detail="telegram is not configured")
    from ..platforms import telegram as tg
    # A bot's getFile fails outright past 20 MB, so the size the pointer
    # already carries is the only place a too-large file can be told from a
    # missing one: answer 413 before asking.
    pointed = pointer.get("file_size")
    if isinstance(pointed, int) and pointed > max_bytes:
        raise HTTPException(status_code=413, detail=f"attachment exceeds the {settings.telegram_media_max_mb} MB cap")
    try:
        info = tg.resolve_file(settings.telegram_bot_token, str(pointer.get("file_id") or ""))
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_safe_detail(f"telegram file unavailable: {e}")) from e
    declared = info.get("file_size")
    if isinstance(declared, int) and declared > max_bytes:
        raise HTTPException(status_code=413, detail=f"attachment exceeds the {settings.telegram_media_max_mb} MB cap")
    try:
        content = tg.fetch_file_bytes(settings.telegram_bot_token, str(info.get("file_path") or ""), max_bytes=max_bytes)
    except tg.FileTooLarge as e:
        raise HTTPException(status_code=413, detail=f"attachment exceeds the {settings.telegram_media_max_mb} MB cap") from e
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_safe_detail(f"telegram file unavailable: {e}")) from e
    _touch_daemon(db, principal)
    return Response(content=content, media_type=_pointer_media_type(pointer))


_MAX_PACK_BYTES = 4 * 1024 * 1024


@router.post("/pack", response_model=schemas.PackRelayAck)
def post_pack(request: Request, payload: schemas.PackRelayPost, principal: Principal = Depends(admit_send)):
    blob = json.dumps(payload.pack, separators=(",", ":"))
    if len(blob.encode("utf-8")) > _MAX_PACK_BYTES:
        raise HTTPException(status_code=413, detail="review pack too large to relay")
    token, expires_at = request.app.state.pack_relay.put(payload.pack, ttl_s=payload.ttl_s)
    base = request.app.state.settings.public_base_url.rstrip("/")
    return schemas.PackRelayAck(token=token, render_url=f"{base}/r/{token}", expires_at=expires_at)


@router.post("/revoke")
def revoke(principal: Principal = Depends(require_daemon), db: Session = Depends(get_db)):
    """Retire the calling token: the server half of a disconnect.

    ``deregister`` only marks a daemon offline and its token still works, so
    a machine that is wiped or given away left a live credential on the
    account with no verb to end it short of deleting the account. This
    revokes the token itself and takes every daemon registered under it
    offline. The rows stay: activity and repo links point at them by FK.
    """
    token = principal.token
    daemons = db.execute(select(Daemon).where(Daemon.token_id == token.id)).scalars().all()
    for daemon in daemons:
        daemon.online = False
        daemon.last_seen_at = datetime.now(timezone.utc)
    token.revoked = True
    db.commit()
    return {"ok": True, "daemons": [d.daemon_name for d in daemons]}


@router.put("/pages/{token}")
async def put_page(token: str, request: Request, principal: Principal = Depends(admit_report),
                   db: Session = Depends(get_db)):
    """Store one HTML page under its capability token. A withheld activity lane drops the repo's pages."""
    import hashlib

    from brr.loom.runtime.pages import REPLACE_HEADER

    from .pages import drop_pages, page_put_checks, read_capped, store_page
    page_put_checks(token, request.headers.get("content-type"), request.headers.get("content-length"),
                    request.headers.get("x-page-name"), request.headers.get("x-page-sha"))
    permitted = functools.partial(publish_scope.lane_permitted, db, repo_id=principal.repo_id, lane="activity")
    if not await anyio.to_thread.run_sync(permitted):
        def _drop():
            drop_pages(db, principal.account_id, principal.repo_id)
            db.commit()
        await anyio.to_thread.run_sync(_drop)
        raise HTTPException(status_code=PUBLISH_WITHHELD_STATUS,
                            detail="this repo's publish scope withholds the activity lane")
    body = await read_capped(request)
    sha = request.headers.get("x-page-sha") or ""
    if hashlib.sha256(body).hexdigest() != sha:
        raise HTTPException(status_code=422, detail="X-Page-Sha does not match the body")
    name = request.headers.get("x-page-name") or ""
    await anyio.to_thread.run_sync(
        lambda: store_page(db, token=token, account_id=principal.account_id, repo_id=principal.repo_id,
                           name=name, sha=sha, body=body,
                           keep=request.headers.get(REPLACE_HEADER, "").lower() != "none"))
    return {"ok": True}


@router.delete("/pages/{token}")
async def delete_page(token: str, principal: Principal = Depends(admit_report), db: Session = Depends(get_db)):
    """Revoke one token. Another account's token is a 404. A withheld lane drops the repo's pages."""
    from ..models import LivePage
    from .pages import drop_pages, drop_versions
    from brr.loom.runtime.pages import token_ok
    if not token_ok(token):
        raise HTTPException(status_code=404, detail="not found")
    permitted = functools.partial(publish_scope.lane_permitted, db, repo_id=principal.repo_id, lane="activity")
    if not await anyio.to_thread.run_sync(permitted):
        def _drop():
            drop_pages(db, principal.account_id, principal.repo_id)
            db.commit()
        await anyio.to_thread.run_sync(_drop)
        raise HTTPException(status_code=PUBLISH_WITHHELD_STATUS,
                            detail="this repo's publish scope withholds the activity lane")
    row = db.get(LivePage, token)
    if row is not None and row.account_id != principal.account_id:
        raise HTTPException(status_code=404, detail="not found")
    if row is not None:
        db.delete(row)
        drop_versions(db, [token])  # a revoke takes every version
        db.commit()
    return Response(status_code=204)
