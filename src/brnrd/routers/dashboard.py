"""Dashboard activity aggregation for the brnrd web control deck."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from brnrd import (
    bench_store,
    github_marker,
    ids,
    inbox as inbox_service,
    limits,
    publish_scope,
    run_release_requests,
    run_respawn_requests,
    run_stop_requests,
    wake_requests,
)
from brnrd import home_access
from brnrd.looms import loom_repos
from brnrd.routers.pairing import telegram_pair_core
from brnrd.activity_records import dedupe_activity_records, fresh_activity_records
from brnrd.auth import get_db
from brnrd.capabilities import evaluate_capabilities
from brnrd.messenger_doors import (
    env_only_identities,
    mint_deep_link,
    pair_instructions,
)
from brnrd.messenger_doors import messenger_doors as list_messenger_doors
from brnrd.models import (
    Account,
    ActivityRecord,
    ChannelRoute,
    ConfigChangeRequest,
    Daemon,
    Event,
    GitHubInstallation,
    GitHubInstalledRepo,
    Repo,
    TgPairCode,
)
from brnrd import schemas
from pydantic import ValidationError
from brr.asks import asks_from_files, repo_hint, resolve_receipts, run_repo_slugs
from brr import says as says_mod

from ._session import (
    _account_id,
    _json_body,
    _age_label,
    _dt,
    _github_background_refresh_needed,
    _github_oauth_ready,
    _github_sync_configured,
    _installations,
    _installed_repos,
    _machine_views,
    _notice_text,
    _repo_views,
    _repos,
    _start_github_background_refresh,
    _time_label,
    PAIR_REPO_PLACEHOLDER,
    pairing_command,
)

router = APIRouter(tags=["web"])


_RUNNING_STATUSES = {"running", "active", "in_progress", "draining", "started"}
_PENDING_STATUSES = {"pending", "queued", "waiting", "blocked", "accepted"}
_SCHEDULED_STATUSES = {"scheduled", "deferred", "sleeping"}
_FAILED_STATUSES = {"failed", "error", "errored", "cancelled", "canceled"}
_COMPLETED_STATUSES = {"complete", "completed", "done", "responded", "success", "succeeded"}
_PARKED_STATUSES = {"parked", "respawn", "respawned"}
_DISPATCH_ENVIRONMENTS = {"worktree", "sandbox", "docker", "solitary"}


def _withheld_lane(repos: list[Repo], lane: str) -> dict[str, Any]:
    """Mark a provably consent-empty lane without repeating account state.

    Emitted only when the claim is provable — absent, never ``null``-as-maybe,
    so a reader cannot mistake "we did not check" for "consent is fine".

    Carries **which repos** are holding the lane shut when that is knowable, so
    the panel can name the act that reopens it instead of stating a condition
    the reader then has to go hunt the cause of. That distinction was already
    computed — ``repos_without_publish_consent`` splits "never asked" from "you
    told us no" — and had no production caller until here: a diagnosis built,
    tested, and wired to nothing. Either list may be empty (a repo can permit
    some lanes and not this one, which is neither case), and an empty list is
    omitted rather than sent as ``[]`` — same rule as the marker itself.

    Takes the repo list the caller already loaded. Every one of the seven
    callers is on the 2 s dashboard poll, so a signature that re-queried would
    have spent a round trip per lane per tick to answer "not withheld".

    ``unrecorded_ids``/``opted_out_ids`` ride alongside the name lists,
    same order, so the in-place consent popover can call
    ``POST /v1/repos/{id}/publish-layers`` directly instead of sending the
    reader to ``/repos`` to resolve a name back to an id by hand. Additive:
    a name list with no id twin (there isn't one — both are minted from the
    same ``repos_without_publish_consent`` call) never occurs, but a caller
    reading only the name keys sees no shape change.
    """
    if lane not in publish_scope.lanes_withheld(repos):
        return {}
    blocked = publish_scope.repos_without_publish_consent(repos)
    marker: dict[str, Any] = {"lane": lane}
    if blocked.unrecorded:
        marker["unrecorded"] = list(blocked.unrecorded)
        marker["unrecorded_ids"] = list(blocked.unrecorded_ids)
    if blocked.opted_out:
        marker["opted_out"] = list(blocked.opted_out)
        marker["opted_out_ids"] = list(blocked.opted_out_ids)
    return {"withheld": marker}


def _duration_label(start: datetime | None, end: datetime | None = None) -> str:
    start = _dt(start)
    if start is None:
        return ""
    end = _dt(end) or datetime.now(timezone.utc)
    seconds = max(0, int((end - start).total_seconds()))
    if seconds < 90:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 90:
        return f"{minutes}m {seconds % 60:02d}s"
    hours = minutes // 60
    if hours < 48:
        return f"{hours}h {minutes % 60:02d}m"
    days = hours // 24
    return f"{days}d {hours % 24:02d}h"


def _short_time_label(value: datetime | None) -> str:
    value = _dt(value)
    if value is None:
        return ""
    return value.strftime("%H:%M:%S")


def _json_obj(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _compact(value: str | None, *, limit: int = 160) -> str:
    value = " ".join((value or "").split())
    if not value:
        return "untitled activity"
    return value[:limit] + ("…" if len(value) > limit else "")


def _activity_bucket(row: ActivityRecord) -> str:
    status = (row.status or "").strip().casefold()
    phase = (row.phase or "").strip().casefold()
    kind = (row.kind or "").strip().casefold()

    if kind == "scheduled" or status in _SCHEDULED_STATUSES or row.scheduled_for is not None:
        return "scheduled"
    if status in _RUNNING_STATUSES or phase in _RUNNING_STATUSES:
        return "running"
    if status in _PENDING_STATUSES or phase in _PENDING_STATUSES:
        return "pending"
    if status in _FAILED_STATUSES:
        return "failed"
    if status in _COMPLETED_STATUSES:
        return "completed"
    if kind == "respawn" or status in _PARKED_STATUSES or row.defer_until is not None:
        return "parked"
    return status or kind or "activity"


def _status_class(bucket: str) -> str:
    return {
        "running": "ok",
        "pending": "warn",
        "scheduled": "info",
        "parked": "warn",
        "failed": "danger",
        "completed": "muted",
    }.get(bucket, "info")


def _runner_parts(runner: dict[str, Any]) -> tuple[str, str, str]:
    shell = str(runner.get("shell") or runner.get("name") or "").strip()
    core = str(runner.get("core") or runner.get("model") or "").strip()
    summary = " / ".join(part for part in (shell, core) if part)
    if not summary:
        summary = str(runner.get("summary") or "").strip()
    return shell or "unknown", core, summary


def _activity_views(
    db: Session,
    repos: list[Repo],
    *,
    repo_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    repo_by_id = {repo.id: repo for repo in repos}
    repo_ids = set(repo_by_id)
    if repo_id:
        repo_ids = {repo_id} if repo_id in repo_ids else set()
    if not repo_ids:
        return []

    daemon_by_id = {
        daemon.id: daemon
        for daemon in db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    }

    stmt = select(ActivityRecord).where(ActivityRecord.repo_id.in_(repo_ids))
    if kind:
        stmt = stmt.where(ActivityRecord.kind == kind)
    if status:
        stmt = stmt.where(ActivityRecord.status == status)
    rows = db.execute(
        stmt.order_by(
            ActivityRecord.updated_at.desc().nullslast(),
            ActivityRecord.reported_at.desc(),
        )
    ).scalars()
    rows = dedupe_activity_records(fresh_activity_records(rows))

    out: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for record in rows:
        runner = _json_obj(record.runner_json)
        links = _json_obj(record.links_json)
        shell, core, runner_summary = _runner_parts(runner)
        repo = repo_by_id.get(record.repo_id)
        daemon = daemon_by_id.get(record.daemon_id or "")
        bucket = _activity_bucket(record)
        when = record.scheduled_for or record.defer_until or record.updated_at or record.started_at or record.reported_at
        elapsed_end = None if bucket in {"running", "pending"} else (record.updated_at or record.reported_at or now)
        out.append(
            {
                "record": record,
                "repo": repo,
                "repo_name": repo.repo_full_name if repo else record.repo_id,
                "runner": runner,
                "shell": shell,
                "core": core,
                "runner_summary": runner_summary,
                "bucket": bucket,
                "status_class": _status_class(bucket),
                "source_label": record.source or "daemon",
                "daemon_name": daemon.daemon_name if daemon else "",
                "summary_compact": _compact(record.summary or record.record_id),
                "when_label": _time_label(when),
                "short_when_label": _short_time_label(when),
                "started_label": _time_label(record.started_at),
                "elapsed_label": _duration_label(record.started_at, elapsed_end),
                "updated_label": _age_label(record.updated_at or record.reported_at),
                "links": links,
            }
        )
    return out


def _runner_stats(activity_views: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for view in activity_views:
        shell = view["shell"] or "unknown"
        row = rows.setdefault(
            shell,
            {
                "shell": shell,
                "running": 0,
                "pending": 0,
                "scheduled": 0,
                "completed": 0,
                "failed": 0,
                "parked": 0,
                "total": 0,
            },
        )
        bucket = view["bucket"]
        if bucket in {"running", "pending", "scheduled", "completed", "failed", "parked"}:
            row[bucket] += 1
        row["total"] += 1
    return sorted(rows.values(), key=lambda row: (row["running"], row["pending"], row["scheduled"], row["total"], row["shell"]), reverse=True)


def _outbound_event_views(db: Session, repos: list[Repo]) -> list[dict[str, Any]]:
    repo_by_id = {repo.id: repo for repo in repos}
    repo_ids = set(repo_by_id)
    if not repo_ids:
        return []
    rows = db.execute(
        select(Event)
        .where(Event.repo_id.in_(repo_ids), Event.source != inbox_service.LOOM_DRAFT_SOURCE)
        .order_by(Event.created_at.desc())
    ).scalars()
    out: list[dict[str, Any]] = []
    for event in rows:
        repo = repo_by_id.get(event.repo_id)
        status_label = event.response_status or event.status or "queued"
        status_class = "danger" if status_label in {"failed", "error"} else ("ok" if status_label in {"responded", "sent", "success"} else "info")
        out.append(
            {
                "repo_name": repo.repo_full_name if repo else event.repo_id,
                "source": event.source or "event",
                "status": status_label,
                "status_class": status_class,
                "time_label": _short_time_label(event.responded_at or event.created_at),
                "summary": _compact(event.body or event.reply_to or event.event_id, limit=120),
            }
        )
    return out[:8]


def _activity_stats(
    repo_views: list[dict[str, Any]],
    activity_views: list[dict[str, Any]],
    outbound_events: list[dict[str, Any]],
    installed: list[GitHubInstalledRepo],
) -> dict[str, int]:
    buckets: dict[str, int] = {}
    for view in activity_views:
        buckets[view["bucket"]] = buckets.get(view["bucket"], 0) + 1
    return {
        "synced_repos": len(installed),
        "daemons_online": sum(1 for row in repo_views if row["daemon_status"] == "online"),
        "daemons_stale": sum(1 for row in repo_views if row["daemon_status"] == "offline"),
        # #1243: a distinct bucket from "stale" — this daemon registered and
        # never completed a publish cycle, so it never had a heartbeat to go
        # stale from. See `_repo_views`' own `ever_ran` comment.
        "daemons_never_started": sum(1 for row in repo_views if row["daemon_status"] == "never_started"),
        "daemons_waiting": sum(1 for row in repo_views if row["daemon_status"] == "missing"),
        "active_runs": buckets.get("running", 0),
        "pending_runs": buckets.get("pending", 0),
        "scheduled_runs": buckets.get("scheduled", 0),
        "completed_runs": buckets.get("completed", 0),
        "failed_runs": buckets.get("failed", 0),
        "parked_runs": buckets.get("parked", 0),
        "outbound_events": len(outbound_events),
        "outbound_failures": sum(1 for row in outbound_events if row["status_class"] == "danger"),
    }


_QUOTA_STALE_SECONDS = 300  # daemon publishes on its ~25-30s poll loop (#237)


def _parse_scrape_updated_at(value: Any) -> datetime | None:
    """Parse a collector's own ``updated_at`` timestamp, or ``None``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _stale_quota_windows(windows: Any, *, as_of: Any) -> list[dict[str, Any]]:
    """Keep stale rows and their explicitly dated last-known measurements."""
    if not isinstance(windows, list):
        return []
    out: list[dict[str, Any]] = []
    for window in windows:
        if not isinstance(window, dict):
            continue
        last_known = {
            field: window.get(field)
            for field in ("used", "limit", "percent", "reset", "resets_at")
        }
        stale_window = {
            **window,
            "used": None,
            "limit": None,
            "percent": None,
            "reset": None,
            "resets_at": None,
        }
        if isinstance(as_of, str) and as_of and any(
            value is not None for value in last_known.values()
        ):
            stale_window["last_known"] = last_known
        out.append(stale_window)
    return out


def _stamp_row_freshness(
    rows: list[dict[str, Any]], *, now: datetime, stale_after_seconds: int
) -> None:
    """Stamp `daemon_reported_at` / `daemon_stale` on each row, in place.

    Every account-scoped dashboard view below merges daemon-reported rows by
    key **across every daemon on the account**, freshest report wins per key —
    so a retired daemon's row can merge-survive looking exactly as fresh as
    the account's newest report, as long as no live daemon ever reports a row
    under the same key (#1502 "the rack of dead spools", #1503/#1504 "the
    tank of dead quotas", #1505). This is the one place that shape gets fixed:
    pop the merge-internal `_reported_at` a caller stashed on each row (per
    the same `existing["_reported_at"] >= reported_at` collision pattern each
    call site already uses) and re-stamp it as two public facts a reader can
    gate on *per row*, distinct from whatever single account-wide
    `newest`/`stale` flag the caller also computes and keeps returning
    unchanged. `stale_after_seconds` is deliberately a parameter, not a
    shared constant — each view's own staleness window (`_QUOTA_STALE_SECONDS`
    et al.) reflects that view's own publish cadence, not a universal one.
    """
    for row in rows:
        row_reported_at = row.pop("_reported_at", None)
        row["daemon_reported_at"] = row_reported_at.isoformat() if row_reported_at else None
        row["daemon_stale"] = (
            row_reported_at is None
            or (now - row_reported_at).total_seconds() > stale_after_seconds
        )


def _quota_views(db: Session, repos: list[Repo], runner_stats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Real per-shell quota windows from the daemons' own reports (#237)."""
    repo_ids = {repo.id for repo in repos}
    real: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)
    if repo_ids:
        daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
        for daemon in daemons:
            reported_at = _dt(daemon.quota_updated_at)
            if reported_at is None:
                continue
            try:
                shells = json.loads(daemon.quota_json or "[]")
            except ValueError:
                shells = []
            if not isinstance(shells, list):
                continue
            for shell in shells:
                if not isinstance(shell, dict):
                    continue
                name = str(shell.get("shell") or "").strip()
                if not name:
                    continue
                existing = real.get(name)
                if existing is not None and existing["_reported_at"] >= reported_at:
                    continue
                scrape_updated_at = _parse_scrape_updated_at(shell.get("updated_at"))
                scrape_at = scrape_updated_at or reported_at
                stale = (now - scrape_at).total_seconds() > _QUOTA_STALE_SECONDS
                as_of = shell.get("updated_at") if scrape_updated_at is not None else None
                real[name] = {
                    "shell": name,
                    "status": "stale" if stale else str(shell.get("status") or "unknown"),
                    "windows": (
                        _stale_quota_windows(
                            shell.get("windows"), as_of=as_of
                        )
                        if stale else shell.get("windows") or []
                    ),
                    **({"as_of": as_of} if stale and as_of is not None else {}),
                    "credits": shell.get("credits"),
                    "reset_credits": shell.get("reset_credits"),
                    "spend": shell.get("spend"),
                    "burn": None if stale else shell.get("burn"),
                    "_reported_at": reported_at,
                }
    out = list(real.values())
    # Reuses `_QUOTA_STALE_SECONDS` — the same threshold this function already
    # applies to scrape-level staleness above — rather than minting a second,
    # unrelated staleness window. See `_stamp_row_freshness` for why this
    # exists at all.
    _stamp_row_freshness(out, now=now, stale_after_seconds=_QUOTA_STALE_SECONDS)
    for row in runner_stats:
        shell = row["shell"]
        if shell == "unknown" or shell in real:
            continue
        out.append(
            {
                "shell": shell,
                "status": "unknown",
                "windows": [
                    {"label": "5h window", "used": None, "limit": None, "percent": None},
                    {"label": "weekly", "used": None, "limit": None, "percent": None},
                ],
            }
        )
    return sorted(out, key=lambda row: row["shell"])[:6]


# News refreshes on a ~daily clock (release_availability's own TTL), not a
# ~10s heartbeat like quota — three missed daily ticks, not three missed
# ~10s ones, is the honest "nobody's reporting this any more" threshold.
_NEWS_STALE_SECONDS = 3 * 24 * 60 * 60


def _news_views(db: Session, repos: list[Repo]) -> list[dict[str, Any]]:
    """Real news-lane items from the daemons' own reports (the-user-hears-it-first).

    Same merge shape as `_quota_views`: one row per item identity
    (`kind:subject`, mirroring `brr.news_lane.NewsItem.key`), freshest
    daemon report wins across every daemon on the account. This is a pure
    read — the once-per-value chat dedup lives entirely on the daemon side
    (`news_lane`'s own ledger); nothing here decides what has been "said".
    """
    repo_ids = {repo.id for repo in repos}
    real: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)
    if repo_ids:
        daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
        for daemon in daemons:
            reported_at = _dt(daemon.news_updated_at)
            if reported_at is None:
                continue
            try:
                items = json.loads(daemon.news_json or "[]")
            except ValueError:
                items = []
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("kind") or "").strip()
                subject = str(item.get("subject") or "").strip()
                if not kind or not subject:
                    continue
                key = f"{kind}:{subject}"
                existing = real.get(key)
                if existing is not None and existing["_reported_at"] >= reported_at:
                    continue
                real[key] = {
                    "kind": kind,
                    "subject": subject,
                    "prior": item.get("prior"),
                    "current": item.get("current"),
                    "source": item.get("source"),
                    "expires_at": item.get("expires_at"),
                    "_reported_at": reported_at,
                }
    out = list(real.values())
    _stamp_row_freshness(out, now=now, stale_after_seconds=_NEWS_STALE_SECONDS)
    return sorted(out, key=lambda row: (row["kind"], row["subject"]))


_RUNNERS_STALE_SECONDS = 600


def _runners_views(db: Session, repos: list[Repo]) -> dict[str, Any]:
    """Account-scoped runner catalog: the spool rack (#328)."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return {"profiles": [], "default": None, "stale": False, "reported_at": None}
    now = datetime.now(timezone.utc)
    profiles: dict[str, dict[str, Any]] = {}
    default: str | None = None
    sticky: dict[str, Any] | None = None
    newest: datetime | None = None
    daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    for daemon in daemons:
        reported_at = _dt(daemon.runners_updated_at)
        if reported_at is None:
            continue
        try:
            rows = json.loads(daemon.runners_json or "[]")
        except ValueError:
            rows = []
        if not isinstance(rows, list):
            continue
        if newest is None or reported_at > newest:
            newest = reported_at
            default = daemon.runners_default
            sticky = _live_sticky(daemon.runner_sticky_json, now)
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            existing = profiles.get(name)
            if existing is not None and existing["_reported_at"] >= reported_at:
                continue
            entry = dict(row)
            entry["_reported_at"] = reported_at
            profiles[name] = entry
    out = list(profiles.values())
    # A ghost row: a daemon that reported on 08-14 and never again still
    # listed `codex-gpt-5.4`; the live daemon's report no longer does, and the
    # merge-by-name above keeps the old row beside the fresh ones (2026-09-09,
    # his "the gpt-5.4 and mini is still rendered there"). A stale report is
    # evidence only where nothing fresher speaks: drop its rows for every
    # shell a fresh report covers; keep them when every report is old.
    fresh_shells = {
        str(row.get("shell") or "")
        for row in out
        if (now - row["_reported_at"]).total_seconds() <= _RUNNERS_STALE_SECONDS
    }
    if fresh_shells:
        out = [
            row for row in out
            if (now - row["_reported_at"]).total_seconds() <= _RUNNERS_STALE_SECONDS
            or str(row.get("shell") or "") not in fresh_shells
        ]
    # `daemon_stale` here is distinct from the daemon's own per-row `stale`
    # (`runner.py`'s freshness_date/benchmark staleness, a different fact
    # entirely — `_stamp_row_freshness` writes `daemon_stale`, never `stale`,
    # so it can't collide with a key a row already carries). See
    # `_stamp_row_freshness` for why this exists at all.
    _stamp_row_freshness(out, now=now, stale_after_seconds=_RUNNERS_STALE_SECONDS)
    out.sort(
        key=lambda row: (
            row.get("cost_rank") is None,
            row.get("cost_rank") if row.get("cost_rank") is not None else 0,
            str(row.get("name") or ""),
        )
    )
    stale = newest is not None and (now - newest).total_seconds() > _RUNNERS_STALE_SECONDS
    return {
        "profiles": out,
        "default": default,
        "sticky": sticky,
        "stale": stale,
        "reported_at": newest.isoformat() if newest else None,
    }


def _daemon_config_view(db: Session, repos: list[Repo]) -> list[dict[str, Any]]:
    """Newest daemon-owned config mirror for this account."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return []
    daemons = list(
        db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    )
    daemons.sort(key=lambda row: _dt(row.runners_updated_at) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    for daemon in daemons:
        try:
            rows = json.loads(daemon.daemon_config_json or "[]")
        except ValueError:
            continue
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _live_sticky(raw: str | None, now: datetime) -> dict[str, Any] | None:
    """Parse a mirrored #932 sticky, dropping one already past its expiry.

    The daemon publishes only live records, but the mirror outlives a daemon
    that stops publishing — without this check a dead promise would sit on
    the rack looking current for as long as the daemon stays offline.
    """
    if not raw:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(record, dict) or not str(record.get("profile") or "").strip():
        return None
    expires = record.get("expires_at")
    if not record.get("persistent") and isinstance(expires, str):
        try:
            expires_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
        except ValueError:
            expires_dt = None
        if expires_dt is not None:
            if expires_dt.tzinfo is None:
                expires_dt = expires_dt.replace(tzinfo=timezone.utc)
            if now >= expires_dt:
                return None
    return record


_LIVE_RUNS_STALE_SECONDS = 300


def _live_runs_views(db: Session, repos: list[Repo]) -> dict[str, Any]:
    """Account-scoped live/coexisting-runs view (#258)."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return {
            "runs": [],
            "stale": False,
            "generated_at": None,
            "spawn_max_concurrent": None,
            "daemon_mood": None,
        }
    now = datetime.now(timezone.utc)
    runs: dict[str, dict[str, Any]] = {}
    newest_reported_at: datetime | None = None
    spawn_max_concurrent: int | None = None
    daemon_mood: dict[str, Any] | None = None
    daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    for daemon in daemons:
        reported_at = _dt(daemon.live_runs_updated_at)
        if reported_at is None:
            continue
        if newest_reported_at is None or reported_at > newest_reported_at:
            newest_reported_at = reported_at
            spawn_max_concurrent = daemon.spawn_max_concurrent
            try:
                daemon_mood = (
                    json.loads(daemon.daemon_mood_json)
                    if daemon.daemon_mood_json
                    else None
                )
            except ValueError:
                daemon_mood = None
        try:
            entries = json.loads(daemon.live_runs_json or "[]")
        except ValueError:
            entries = []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            run_key = str(entry.get("id") or entry.get("run_id") or "")
            if not run_key:
                continue
            existing = runs.get(run_key)
            if existing is not None and existing["_reported_at"] >= reported_at:
                continue
            row = dict(entry)
            row["_reported_at"] = reported_at
            runs[run_key] = row
    out = list(runs.values())
    # Same shape as `_runners_views`/`_quota_views` (#1502, #1503/#1504,
    # #1505): the merge above keeps a retired daemon's run keyed only by its
    # own `run_id`, so it can merge-survive looking as fresh as the
    # account-wide `stale` below. See `_stamp_row_freshness`.
    _stamp_row_freshness(out, now=now, stale_after_seconds=_LIVE_RUNS_STALE_SECONDS)
    out.sort(key=lambda row: row.get("started_at") or "")
    stale = bool(newest_reported_at) and (now - newest_reported_at).total_seconds() > _LIVE_RUNS_STALE_SECONDS
    return {
        "runs": out,
        "stale": stale,
        "generated_at": newest_reported_at.isoformat() if newest_reported_at else None,
        "spawn_max_concurrent": spawn_max_concurrent,
        "daemon_mood": daemon_mood,
    }


_PR_REVIEW_QUEUE_STALE_SECONDS = 300


def _pr_review_queue_views(db: Session, repos: list[Repo]) -> dict[str, Any]:
    """Account-scoped open-PR review queue (#259)."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return {"prs": [], "stale": False, "generated_at": None}
    now = datetime.now(timezone.utc)
    prs: dict[str, dict[str, Any]] = {}
    newest_reported_at: datetime | None = None
    daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    for daemon in daemons:
        reported_at = _dt(daemon.pr_review_queue_updated_at)
        if reported_at is None:
            continue
        if newest_reported_at is None or reported_at > newest_reported_at:
            newest_reported_at = reported_at
        try:
            entries = json.loads(daemon.pr_review_queue_json or "[]")
        except ValueError:
            entries = []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            repo_label = str(entry.get("repo_label") or "")
            number = entry.get("number")
            if not (repo_label and number):
                continue
            pr_key = f"{repo_label.casefold()}#{number}"
            existing = prs.get(pr_key)
            if existing is not None and existing["_reported_at"] >= reported_at:
                continue
            row = dict(entry)
            row["_reported_at"] = reported_at
            prs[pr_key] = row
    out = list(prs.values())
    # Same shape as `_runners_views`/`_quota_views` (#1502, #1503/#1504,
    # #1505): the merge above keeps a retired daemon's PR keyed only by
    # `repo#number`, so it can merge-survive looking as fresh as the
    # account-wide `stale` below. See `_stamp_row_freshness`.
    _stamp_row_freshness(out, now=now, stale_after_seconds=_PR_REVIEW_QUEUE_STALE_SECONDS)
    out.sort(key=lambda row: row.get("created_at") or "")
    stale = bool(newest_reported_at) and (now - newest_reported_at).total_seconds() > _PR_REVIEW_QUEUE_STALE_SECONDS
    return {
        "prs": out,
        "stale": stale,
        "generated_at": newest_reported_at.isoformat() if newest_reported_at else None,
    }


_RUN_LEDGER_STALE_SECONDS = 300
# Match the daemon's published envelope; the row cap bounds the response even
# when the cloth asks for its full 30-day window.
_RUN_LEDGER_API_LIMIT = 256
_RUN_LEDGER_API_MAX_SPAN_SECONDS = 30 * 24 * 3600


def _run_ledger_views(
    db: Session,
    repos: list[Repo],
    limit: int,
    *,
    span_seconds: int | None = None,
) -> dict[str, Any]:
    """Account-scoped closed-run receipt feed (#271)."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return {"rows": [], "stale": False, "generated_at": None}
    now = datetime.now(timezone.utc)
    rows: dict[str, dict[str, Any]] = {}
    newest_reported_at: datetime | None = None
    daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    for daemon in daemons:
        reported_at = _dt(daemon.run_ledger_updated_at)
        if reported_at is None:
            continue
        if newest_reported_at is None or reported_at > newest_reported_at:
            newest_reported_at = reported_at
        try:
            entries = json.loads(daemon.run_ledger_json or "[]")
        except ValueError:
            entries = []
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            ended_value = entry.get("ended_at")
            if isinstance(ended_value, str):
                try:
                    ended_value = datetime.fromisoformat(ended_value.replace("Z", "+00:00"))
                except ValueError:
                    ended_value = None
            ended_at = _dt(ended_value) if isinstance(ended_value, datetime) else None
            if (
                span_seconds is not None
                and (ended_at is None or (now - ended_at).total_seconds() > span_seconds)
            ):
                continue
            run_key = str(entry.get("run_id") or "")
            if not run_key:
                continue
            existing = rows.get(run_key)
            if existing is not None and existing["_reported_at"] >= reported_at:
                continue
            row = dict(entry)
            row["_reported_at"] = reported_at
            rows[run_key] = row
    out = list(rows.values())
    # Same shape as `_runners_views`/`_quota_views` (#1502, #1503/#1504,
    # #1505): the merge above keeps a retired daemon's closed run keyed only
    # by its own `run_id`, so it can merge-survive looking as fresh as the
    # account-wide `stale` below. See `_stamp_row_freshness`.
    _stamp_row_freshness(out, now=now, stale_after_seconds=_RUN_LEDGER_STALE_SECONDS)
    out.sort(key=lambda row: row.get("ended_at") or "", reverse=True)
    stale = bool(newest_reported_at) and (now - newest_reported_at).total_seconds() > _RUN_LEDGER_STALE_SECONDS
    return {
        "rows": out[:limit],
        "stale": stale,
        "generated_at": newest_reported_at.isoformat() if newest_reported_at else None,
    }


def _config_change_requests_view(db: Session, repos: list[Repo], settings: Any) -> dict[str, Any]:
    """Account-scoped pending config-change requests (loom-envelope Phase 2)."""
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return {"requests": [], "generated_at": None}
    repo_labels = {repo.id: repo.repo_full_name for repo in repos}
    rows = db.execute(
        select(ConfigChangeRequest)
        .where(ConfigChangeRequest.repo_id.in_(repo_ids))
        .where(ConfigChangeRequest.status == ConfigChangeRequest.STATUS_PENDING)
        .order_by(ConfigChangeRequest.created_at)
    ).scalars()
    base_url = str(getattr(settings, "public_base_url", "") or "").rstrip("/")
    out = []
    for row in rows:
        out.append(
            {
                "id": row.id,
                "repo_label": repo_labels.get(row.repo_id, ""),
                "config_key": row.config_key,
                "current_value": row.current_value,
                "requested_value": row.requested_value,
                "reason": row.reason,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
                "approve_url": f"{base_url}/config-approve/{row.id}" if base_url else f"/config-approve/{row.id}",
            }
        )
    return {
        "requests": out,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _iso(value: datetime | None) -> str | None:
    value = _dt(value)
    return value.isoformat() if value else None


def _repo_view_out(row: dict[str, Any], *, bot_login: str = "") -> dict[str, Any]:
    repo: Repo = row["repo"]
    marker_state = github_marker.marker_check_state(repo)
    marker_text = (
        github_marker.marker_state_text(marker_state, bot_login) if marker_state else None
    )
    return {
        "id": repo.id,
        "dispatch_default": bool(row.get("dispatch_default")),
        "repo_full_name": repo.repo_full_name,
        "forge": repo.forge,
        "forge_repo_id": repo.forge_repo_id,
        "repo_owner": repo.repo_owner,
        "repo_name": repo.repo_name,
        "default_branch": repo.default_branch,
        "created_at": _iso(repo.created_at),
        "updated_at": _iso(repo.updated_at),
        "created_label": _age_label(repo.created_at),
        "updated_label": _age_label(repo.updated_at),
        "daemon_count": row["daemon_count"],
        "daemon_status": row["daemon_status"],
        "daemon_label": row["daemon_label"],
        "daemon_last_seen": row["daemon_last_seen"],
        "daemon_last_seen_at": _iso(row.get("daemon_last_seen_at")),
        "latest_daemon_name": row["latest_daemon_name"],
        "gates": row["gates"],
        "environment_default": row.get("environment_default"),
        "environments": row.get("environments", []),
        "setup_command": row["setup_command"],
        # The channel directory, whole (brr/the-directory-reaches-the-wire).
        # This line is the point of that branch and it was the one place the
        # branch did not reach: `_repo_views` assembled `channels` and this
        # serializer, which builds an explicit dict, dropped it — the fix
        # stopping one layer below the lie (#786's class). A reader can tell
        # three states apart here: a platform absent from the list (never
        # attempted on this repo), present with `paired: false` (attempted,
        # no principal — #885's rule), present with `paired: true`.
        "channels": row.get("channels", []),
        # DEPRECATED, superseded by `channels` above. Derived from it in
        # `_repo_views`, so the two cannot drift. Still read by
        # `src/frontend/src/lib/repos.ts` and `/repos/+page.svelte`; it goes
        # when the directory list replaces the per-transport button.
        "telegram_paired": bool(row.get("telegram_paired")),
        # None = no consent recorded (legacy repo, connected before the
        # publish-scope consent step shipped) — the settings UI renders that
        # distinctly from an explicit "none".
        "publish_layers": repo.publish_layers,
        # #874 — brnrd-bot's own marker-collaborator state. `None` = unknown
        # (no bot token configured, never checked, or the last check was
        # ambiguous) — the frontend must render that distinctly from a
        # checked-and-false "not a collaborator", never guess optimistic.
        "github_bot_collaborator": repo.github_bot_collaborator,
        "github_bot_checked_at": _iso(repo.github_bot_checked_at),
        # Pre-rendered age of the check above, "never" when it hasn't run —
        # same `_age_label` every other timestamp on this row already uses.
        # Read by the lit rendering (`MarkerNotice.svelte`): the satisfied
        # case (`github_bot_collaborator is True`) previously had no line at
        # all, byte-identical in the UI to "never checked" (#1141).
        "github_bot_checked_label": _age_label(repo.github_bot_checked_at),
        # The renderer consumes the class, never the stored sentence.  The
        # two notice fields below stay as safe compatibility copy for clients
        # deployed before #969; neither can expose a legacy/raw exception.
        "github_bot_status": marker_state.value if marker_state else None,
        # The plain one-sentence absence line, pre-rendered server-side (one
        # wording, not duplicated in the frontend) — present only when we
        # positively know the marker isn't a collaborator.
        "github_bot_marker_notice": (
            marker_text
            if marker_state is github_marker.MarkerCheckState.NOT_A_COLLABORATOR
            else None
        ),
        # Last acceptance/check *failure*, distinct from the absence line
        # above — never silence (#874 ask 2).
        "github_bot_notice": (
            marker_text
            if marker_state is not github_marker.MarkerCheckState.NOT_A_COLLABORATOR
            else None
        ),
    }


def _installation_out(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "installation_id": row.installation_id,
        "target_login": row.target_login,
        "target_type": row.target_type,
        "created_at": _iso(row.created_at),
        "last_synced_at": _iso(row.last_synced_at),
        "last_synced_label": _age_label(row.last_synced_at),
    }


def _installed_repo_out(row: GitHubInstalledRepo, *, connected_names: set[str]) -> dict[str, Any]:
    return {
        "id": row.id,
        "github_installation_id": row.github_installation_id,
        "repo_full_name": row.repo_full_name,
        "forge_repo_id": row.forge_repo_id,
        "is_private": row.is_private,
        "default_branch": row.default_branch,
        "github_pushed_at": _iso(row.github_pushed_at),
        "github_updated_at": _iso(row.github_updated_at),
        "last_seen_at": _iso(row.last_seen_at),
        "pushed_label": _age_label(row.github_pushed_at),
        "updated_label": _age_label(row.github_updated_at),
        "last_seen_label": _age_label(row.last_seen_at),
        "connected": row.repo_full_name.casefold() in connected_names,
        # The retired "enable" button's replacement: running this from the
        # checkout *is* the connect step now — best-guess local dir name from
        # the repo's own short name, same idiom `setup_command` already uses
        # on a connected repo below.
        "setup_command": pairing_command(row.repo_full_name.rsplit("/", 1)[-1] or PAIR_REPO_PLACEHOLDER),
    }


def _machines_summary_out(db: Session, account_id: str) -> dict[str, Any]:
    """Account-level machine presence, for ColdStart's gate (#1365).

    A compact summary rather than a full per-machine list — the
    same account-scoped `_machine_views` query threaded onto this payload
    instead of a second round-trip, since the cold-start block only ever
    needs two bits: *has anything paired* and *does any paired machine
    carry an enabled repo*. The per-machine detail (name, liveness, which repos) is not carried here.
    """
    views = _machine_views(db, account_id)
    return {
        "paired": len(views) > 0,
        "any_enabled_repo": any(view["enabled_repos"] for view in views),
    }


def _messenger_identities(request: Request, settings):
    """The registry's ground truth for this request (#1465). Startup
    (`app.py`'s lifespan) derives it once and caches it on
    `app.state.messenger_identities`; a request that finds nothing there —
    chiefly this test suite's bare `TestClient(app)`, which never runs the
    ASGI lifespan — reads the env-only fallback instead. **Never derive
    here**: `messenger_doors.py`'s module docstring is the full reasoning,
    but in short, a request path must not make a live getMe / WhatsApp
    Cloud API call."""
    cached = getattr(request.app.state, "messenger_identities", None)
    if cached is not None:
        return cached
    return env_only_identities(settings)


@router.post("/v1/dashboard/telegram-pair", dependencies=[Depends(home_access.session_gate)])
def dashboard_telegram_pair_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """#1457 — mint an *account-level* pair code from the browser session.

    The repo-scoped mints (`/v1/pair/telegram`, repo actions) all 404
    without a connected repo, which made the messenger door unconstructible
    for exactly the visitor who needs it most — a phone signup with no
    machine and no repo. This endpoint needs only the session: the code it
    mints binds the chat to the account, and which project answers is
    resolved per message (`webhooks._route_target_repo`).
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    started = telegram_pair_core(db, request.app.state.settings, account_id, None)
    return JSONResponse(started.model_dump(mode="json"))


@router.post("/v1/dashboard/pair", dependencies=[Depends(home_access.session_gate)])
async def dashboard_pair_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """#1465 — the registry-generalized mint: one endpoint, a `platform`
    field, covering every connector `messenger_doors` declares
    `deep_link_available` for (Telegram, WhatsApp today) instead of one
    endpoint per platform. `telegram-pair` above stays live rather than
    becoming a thin alias — it predates this by a day (#1457) and the
    just-shipped frontend consumer still calls it directly; nothing forces
    its removal. This is the door a *new* connector actually joins
    through: its registry entry alone is what makes `platform=<new>` work
    here, no new route.

    Mints the same account-level, channel-neutral pair code
    `dashboard_telegram_pair_api` does (`telegram_pair_core`, `repo_id`
    unset — #1237: the code itself carries no platform, only the response
    shaping below does) and reshapes the response for the requested
    platform instead of hardcoding Telegram's.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    try:
        payload = await request.json()
    except ValueError:
        payload = None
    platform = str((payload or {}).get("platform") or "telegram").strip().lower()
    settings = request.app.state.settings
    identities = _messenger_identities(request, settings)
    doors_by_platform = {d.platform: d for d in list_messenger_doors(identities)}
    door = doors_by_platform.get(platform)
    if door is None:
        return JSONResponse({"detail": f"unknown messenger platform {platform!r}"}, status_code=404)
    if not door.deep_link_available:
        return JSONResponse(
            {"detail": f"{platform} has no deep-link door configured on this deployment"},
            status_code=409,
        )
    started = telegram_pair_core(db, settings, account_id, None)
    code = started.pair_code
    deep_link = mint_deep_link(platform, identities, code)
    instructions = pair_instructions(platform, code, deep_link)
    return JSONResponse(
        schemas.MessengerPairStarted(
            pair_code=code,
            instructions=instructions,
            deep_link=deep_link,
            platform=platform,
            expires_at=started.expires_at,
        ).model_dump(mode="json")
    )


@router.get("/v1/dashboard/pair/{code}")
def dashboard_pair_status_api(code: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """#1464 — the minting session's outcome readback.

    The one moment a hijacked or wrong-phone redeem is caught by the person
    who minted the code: ColdStart polls this while its panel is open,
    keyed on the `pair_code` the mint above already handed it. Scoped to
    the *minting* account — a code belongs to whoever minted it, and a
    session for a different account learns nothing about it, not even
    whether it exists (a 404 either way).

    Sits on `/pair/{code}`, not `/telegram-pair/{code}`: the code itself is
    channel-neutral (#1237) and `POST /v1/dashboard/pair` above mints one
    for whichever platform asked, so a WhatsApp redeem reads back through
    exactly this route. Naming it after Telegram would have been the
    registry's own special-case bug (#1465) in a second colour.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    pc = db.execute(
        select(TgPairCode).where(TgPairCode.code == code, TgPairCode.account_id == account_id)
    ).scalar_one_or_none()
    if pc is None:
        return JSONResponse({"detail": "unknown pair code"}, status_code=404)
    return JSONResponse({"consumed": bool(pc.consumed), "display": pc.redeemed_display})


def _paired_chat_out(route: ChannelRoute, *, repo_full_name: str | None) -> dict[str, Any]:
    return {
        "id": route.id,
        "platform": route.platform,
        "paired": route.paired_principal_id is not None,
        # None = a private/untitled chat (Telegram) or any WhatsApp route —
        # see `models.ChannelRoute.chat_title`; the frontend renders that
        # distinctly from an empty string, never as "untitled".
        "chat_title": route.chat_title,
        # None = a route written before #409's principal column, or before
        # #1464 started capturing a display — authorizes nobody either way
        # (see `webhooks._authorized`), so it is safe to revoke sight
        # unseen; the row still belongs in this list precisely because it
        # is the one a reader most wants a revoke button on.
        "principal_display": route.paired_user_display,
        "paired_at": _iso(route.created_at),
        "paired_at_label": _age_label(route.created_at),
        # None = account-level (repo resolved per message); a name = pinned.
        "repo_full_name": repo_full_name,
    }


def _messenger_door_rows(db: Session, account_id: str, identities: Any) -> list[dict[str, Any]]:
    """Join connector capability to the account's actual paired state."""
    routes = list(
        db.execute(
            select(ChannelRoute)
            .where(
                ChannelRoute.account_id == account_id,
                ChannelRoute.paired_principal_id.is_not(None),
            )
            .order_by(ChannelRoute.created_at.desc())
        ).scalars()
    )
    by_platform: dict[str, list[ChannelRoute]] = {}
    for route in routes:
        by_platform.setdefault(route.platform.casefold(), []).append(route)

    rows: list[dict[str, Any]] = []
    for door in list_messenger_doors(identities):
        paired = by_platform.get(door.platform.casefold(), [])
        latest = paired[0] if paired else None
        row = door.to_wire()
        row.update({
            "paired": bool(paired),
            "paired_count": len(paired),
            "paired_display": (
                (latest.paired_user_display or latest.chat_title) if latest is not None else None
            ),
        })
        rows.append(row)
    return rows


@router.get("/v1/dashboard/paired-chats")
def dashboard_paired_chats_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """#1464 — the transparency + revocation floor: every `ChannelRoute`
    that can reach this account's resident, in one list, with what a
    reader needs to recognise and revoke one (platform / chat title if
    known / principal display / paired-at). Session-scoped; a route
    belongs to the account, never a repo, so this reads the whole account
    the same way `_account_channel_directory` does for the repo panel."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    routes = list(
        db.execute(select(ChannelRoute).where(ChannelRoute.account_id == account_id).order_by(ChannelRoute.created_at.desc())).scalars()
    )
    repo_ids = {r.repo_id for r in routes if r.repo_id is not None}
    repos_by_id = {r.id: r for r in db.execute(select(Repo).where(Repo.id.in_(repo_ids))).scalars()} if repo_ids else {}
    return JSONResponse(
        {
            "paired_chats": [
                _paired_chat_out(route, repo_full_name=(repos_by_id.get(route.repo_id).repo_full_name if route.repo_id and repos_by_id.get(route.repo_id) else None))
                for route in routes
            ]
        }
    )


@router.delete("/v1/dashboard/paired-chats/{route_id}")
def dashboard_paired_chat_revoke_api(route_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """#1464 — the revoke half of the floor. Deletes the `ChannelRoute` row
    outright rather than clearing `paired_principal_id`: the chat/topic must
    stop authorizing *and* stop existing as a routing target, the same
    "re-pair from scratch" state a chat that was never paired is in. This
    is deliberately **not** #1459's disconnect semantics (which un-pins a
    *repo* from a route, leaving the pairing itself intact) — revoke kills
    the principal, full stop.

    The authz consequence is structural, not a flag this endpoint sets:
    `webhooks._channel_route` looks the row up by `(platform, channel_id,
    topic_id)` on every inbound message, so a deleted row makes the next
    message from that chat read as never-paired — `_UNPAIRED_TEXT`, not a
    silently-refused one.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    route = db.execute(
        select(ChannelRoute).where(ChannelRoute.id == route_id, ChannelRoute.account_id == account_id)
    ).scalar_one_or_none()
    if route is None:
        return JSONResponse({"detail": "paired chat not found"}, status_code=404)
    db.delete(route)
    db.commit()
    return JSONResponse({"ok": True})


@router.get("/v1/dashboard/repos")
def dashboard_repos_api(
    request: Request,
    installation_id: str | None = None,
    notice: str | None = None,
    db: Session = Depends(get_db),
    view: str | None = None,
) -> JSONResponse:
    """Account-scoped repo-management JSON twin for the SvelteKit `/repos` route (#327)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    # #885 — never block this GET on GitHub: staleness is decided here, on
    # the request's own session, and the actual sync (if any) runs on a
    # background thread with its own session. The response below is
    # whatever is already in the DB, and carries no auto-sync notice of its
    # own — `notice` is only ever the query-param passthrough from the setup
    # redirect flow.
    if _github_background_refresh_needed(request, db, account.id):
        _start_github_background_refresh(request, account.id)
    settings = request.app.state.settings
    identities = _messenger_identities(request, settings)
    repos = _repos(db, account.id)
    installed = _installed_repos(db, account.id)
    connected_names = {repo.repo_full_name.casefold() for repo in repos}
    account_view = {
        "account": {"id": account.id, "github_login": account.github_login},
        "installed_repos": [
            _installed_repo_out(row, connected_names=connected_names) for row in installed
        ],
        "install_url": settings.github_install_url,
        "notice": _notice_text(notice),
        "messenger_doors": _messenger_door_rows(db, account.id, identities),
    }
    if view == "account":
        return JSONResponse(account_view)
    repo_views = _repo_views(db, repos)
    installations = _installations(db, account.id)
    return JSONResponse(
        {
            **account_view,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "connected_repos": [
                _repo_view_out(row, bot_login=settings.github_bot_login)
                for row in repo_views
            ],
            "connected_count": len(repos),
            "installations": [_installation_out(row) for row in installations],
            # design-capability-panel.md build step 1: one server-evaluated
            # registry, additive to this response — no existing field
            # changes, nothing removed. Flat (each row carries its own
            # `scope`/`subject`); grouping is the renderer's job, not ours.
            "capabilities": [cap.to_wire() for cap in evaluate_capabilities(db, account, settings)],
            "github_sync_configured": _github_sync_configured(request),
            "oauth_ready": _github_oauth_ready(request),
            "github_app_slug": settings.github_app_slug,
            "github_bot_login": settings.github_bot_login.strip().lstrip("@"),
            "setup_installation_id": installation_id or "",
            # The same three lines each connected repo carries as
            # `setup_command`, with a placeholder where a real checkout's
            # name would go — for the dashboard's cold-start block, which
            # renders precisely when `connected_repos` is empty and so has
            # no repo row to read the command off. Account-level like
            # `install_url` and `github_app_slug` beside it.
            "pairing_command": pairing_command(PAIR_REPO_PLACEHOLDER),
            # Deprecated (#1465), kept one release: superseded by
            # `messenger_doors[platform=telegram].deep_link_available` +
            # the generalized `POST /v1/dashboard/pair`. Left in place so
            # the just-shipped (#1457) frontend consumer doesn't break
            # underneath itself; `""` when unset *or* shape-invalid (#1242
            # — a deep link built on a bad handle is worse than none), same
            # contract as before, now backed by `identities` (getMe-derived
            # when reachable, env fallback otherwise) rather than raw
            # settings alone.
            "telegram_bot_username": identities.telegram_bot_username,
            # design-machines-and-guests.md R1 / #1365 — account-level
            # machine presence, additive: a backend that predates this still
            # omits the key and the frontend falls back to the pre-fix,
            # repo-scoped-only gate (see `ColdStart.svelte`'s `machines` prop).
            "machines": _machines_summary_out(db, account.id),
        }
    )


@router.get("/v1/dashboard/quota", dependencies=[Depends(home_access.session_gate)])
def dashboard_quota_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """JSON twin of ``runner_quotas`` for the SvelteKit frontend."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    activity_views = _activity_views(db, repos)
    runner_stats = _runner_stats(activity_views)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "runner_quotas": _quota_views(db, repos, runner_stats),
            **_withheld_lane(repos, "quota"),
        }
    )


@router.get("/v1/dashboard/news", dependencies=[Depends(home_access.session_gate)])
def dashboard_news_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """JSON twin of the news lane (`brr.news_lane`) for the SvelteKit frontend.

    Stateless read, matching the daemon side's own pull model
    (`news_lane.collect`): whatever the freshest report says is true right
    now, every poll. The daemon's own chat lane already decided what's been
    *said*; this endpoint only ever answers what *is*.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "items": _news_views(db, repos),
            **_withheld_lane(repos, "news"),
        }
    )


@router.get("/v1/dashboard/loom", dependencies=[Depends(home_access.session_gate)])
def dashboard_loom_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """The account's newest loom snapshot v1, unchanged, plus ``stale_s``."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    daemon = db.execute(
        select(Daemon)
        .where(Daemon.account_id == account_id, Daemon.loom_json.is_not(None), Daemon.loom_updated_at.is_not(None))
        .order_by(Daemon.loom_updated_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    try:
        doc = json.loads(daemon.loom_json) if daemon is not None else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        return JSONResponse({"detail": "no loom snapshot"}, status_code=404)
    stale_s = max(0, int((datetime.now(timezone.utc) - _dt(daemon.loom_updated_at)).total_seconds()))
    return JSONResponse({**doc, "stale_s": stale_s})


def _loom_letter_repo_id(db: Session, account_id: str) -> str | None:
    """The last seen loom's repo when there is one, else the oldest repo."""
    looms = loom_repos(db, account_id)
    if looms:
        return looms[0][0].id
    return db.execute(
        select(Repo.id).where(Repo.account_id == account_id).order_by(Repo.created_at, Repo.id).limit(1)
    ).scalar_one_or_none()


@router.post("/v1/dashboard/loom/letters", dependencies=[Depends(home_access.session_gate)])
async def dashboard_loom_letter(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """The board's composer: queue a letter the relay delivers to a loom thread."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    try:
        payload = schemas.LoomLetterPost.model_validate(await _json_body(request))
    except ValidationError as exc:
        return JSONResponse({"detail": exc.errors(include_url=False, include_context=False)}, status_code=422)
    queued = enqueue_loom_letter(request, db, account, payload)
    if isinstance(queued, JSONResponse):
        return queued
    return JSONResponse({"ok": True, "event_id": queued.event_id}, status_code=202)


def enqueue_loom_letter(request: Request, db: Session, account: Account, payload: schemas.LoomLetterPost,
                        *, draft: dict | None = None):
    """Queue one letter for the relay to deliver to a loom thread: the event, or a 409 response."""
    from brr.loom.runtime.ask_actions import action_message_id
    from brr.loom.runtime.drafts import send_id

    repo_id = _loom_letter_repo_id(db, account.id)
    if repo_id is None:
        return JSONResponse({"detail": "connect a repo first: the loom's relay inbox is repo-scoped"}, status_code=409)
    if payload.wish and payload.verdict and not payload.from_draft:
        again = _same_verdict(db, repo_id, account.loom_sender, payload.wish, payload.verdict, payload.delivery_id)
        if again is not None:
            return again
    pointers = []
    for token in payload.files:
        held = request.app.state.web_files.get(token, account.id)
        if held is None:
            return JSONResponse({"detail": "a file is gone from the server: attach it again"}, status_code=410)
        kind = "photo" if held.mime.startswith("image/") else "document"
        pointers.append({"platform": "web", "token": token, "filename": held.name, "mime_type": held.mime,
                         "file_size": len(held.content), "kind": kind})
    limits.raise_if_denied(
        limits.check_event_admission(db, request.app.state.settings, account, body=payload.text,
                                     attachment_count=len(pointers), draft=draft is not None)
    )
    ask_id = action_message_id(payload.wish, payload.ask_action, payload.ask_request)
    reply_to: dict[str, Any] = {
        "platform": "loom",
        "thread": payload.thread,
        "message_id": ask_id or (send_id(payload.from_draft, payload.text) if payload.from_draft
                                 else ids.loom_letter_id()),
        "user_id": account.loom_sender,
    }
    if payload.body:
        reply_to["body"] = payload.body
    if payload.ask_action:
        reply_to.update(wish=payload.wish, ask_action=payload.ask_action)
    elif payload.wish:
        reply_to["wish"] = payload.wish
        if payload.verdict:
            reply_to["verdict"] = payload.verdict
    if payload.delivery_id:
        reply_to["delivery_id"] = payload.delivery_id
    if payload.re and not payload.aside and not payload.ask_action:
        reply_to["re"] = payload.re
    if draft:
        reply_to.update(draft)
    if payload.desk is not None:
        reply_to["desk"] = payload.desk
    if payload.from_draft:
        reply_to["from_draft"] = payload.from_draft
    if payload.pressed_at:
        reply_to["pressed_at"] = payload.pressed_at
    if payload.aside:
        reply_to["aside"] = True
    return inbox_service.enqueue(db, repo_id=repo_id, body=payload.text,
                                 source=inbox_service.LOOM_DRAFT_SOURCE if draft else "web", reply_to=reply_to,
                                 attachments=pointers or None)


#: A repeat of the same verdict on the same wish within this window is the same letter (10099: a slow agree
#: pressed three times landed three); brr's loopback board folds by the same window (VERDICT_REPEAT_S).
VERDICT_REPEAT = timedelta(minutes=10)


def _same_verdict(db: Session, repo_id: str, login: str, wish: str, verdict: str,
                  delivery_id: str | None = None) -> Event | None:
    """The board letter already queued from this person with this verdict on this wish, inside the window."""
    since = datetime.now(timezone.utc).replace(tzinfo=None) - VERDICT_REPEAT
    rows = db.execute(
        select(Event)
        .where(Event.repo_id == repo_id, Event.source == "web", Event.created_at >= since,
               Event.reply_to.contains(json.dumps(wish)))
        .order_by(Event.seq.desc())
    ).scalars()
    for row in rows:
        r = json.loads(row.reply_to or "{}")
        if (r.get("platform"), r.get("user_id"), r.get("wish"), r.get("verdict"), r.get("delivery_id")) == (
                "loom", login, wish, verdict, delivery_id):
            return row
    return None


@router.get("/v1/dashboard/runners", dependencies=[Depends(home_access.session_gate)])
def dashboard_runners_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """JSON twin for the spool-rack panel (#328)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    views = _runners_views(db, repos)
    pending = wake_requests.pending_for_account(db, account.id)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            **views,
            "wake_request": wake_requests.view(pending) if pending else None,
            **_withheld_lane(repos, "runners"),
        }
    )


@router.get("/v1/dashboard/config")
def dashboard_config_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Read the daemon-owned account settings mirrored by the live daemon."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account_id)
    return JSONResponse({"config": _daemon_config_view(db, repos)})


def _bench_home(request: Request) -> Path | None:
    raw = str(getattr(request.app.state.settings, "bench_home", "") or "")
    return Path(raw) if raw else None


@router.get("/v1/dashboard/bench", dependencies=[Depends(home_access.session_gate)])
def dashboard_bench_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """List the resident's bench (design-the-loom.md §6/§18) — see
    `bench_store` for the store's shape and this endpoint's own scope
    (single local root, no per-account sync yet)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    return JSONResponse({"files": bench_store.list_bench_files(_bench_home(request))})


@router.get("/v1/dashboard/bench/{repo}/{rest:path}", dependencies=[Depends(home_access.session_gate)])
def dashboard_bench_file_api(
    repo: str, rest: str, request: Request, db: Session = Depends(get_db)
) -> JSONResponse:
    """Render one bench file's frontmatter + body.

    `{rest:path}` swallows `<place>/<commit>` as one segment (`place` may
    itself contain `/`, per the store's own nested-dir layout) — split
    from the right, since the file name is always the last component.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    place, _, commit = rest.rpartition("/")
    record = bench_store.read_bench_file(_bench_home(request), repo, place, commit)
    if record is None:
        return JSONResponse({"detail": "bench file not found"}, status_code=404)
    return JSONResponse(record)


@router.post("/v1/dashboard/runners/wake-request", dependencies=[Depends(home_access.session_gate)])
async def dashboard_runners_wake_request(
    request: Request, db: Session = Depends(get_db)
) -> JSONResponse:
    """Park a one-shot wake request for the next thought (#328)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    try:
        payload = await request.json()
    except ValueError:
        payload = None
    profile = str((payload or {}).get("profile") or "").strip()
    if not profile or len(profile) > 64:
        return JSONResponse({"detail": "profile name required"}, status_code=422)
    repo_label = str((payload or {}).get("repo_label") or "").strip() or None
    environment = str((payload or {}).get("environment") or "").strip() or None
    if repo_label is not None:
        repo = db.execute(
            select(Repo).where(
                Repo.account_id == account_id,
                Repo.repo_full_name == repo_label,
            )
        ).scalar_one_or_none()
        if repo is None:
            return JSONResponse({"detail": "repo_label is not connected to this account"}, status_code=422)
    if environment is not None and environment not in _DISPATCH_ENVIRONMENTS:
        return JSONResponse({"detail": "unknown dispatch environment"}, status_code=422)
    row = wake_requests.create(
        db,
        account_id,
        profile,
        repo_label=repo_label,
        environment=environment,
    )
    return JSONResponse({"wake_request": wake_requests.view(row)})


@router.post("/v1/dashboard/runners/sticky-release")
def dashboard_runners_sticky_release(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Ask the daemon to drop its #932 conversation-sticky (the exit tap).

    The daemon owns the record; this parks a timestamped ask that rides
    back on its next catalog publish tick. Tense-guarded on the daemon's
    side: a sticky claimed after this stamp survives it.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account_id)
    repo_ids = {repo.id for repo in repos}
    if not repo_ids:
        return JSONResponse({"detail": "no connected repos"}, status_code=404)
    now = datetime.now(timezone.utc)
    asked = 0
    daemons = db.execute(select(Daemon).where(Daemon.repo_id.in_(repo_ids))).scalars()
    for daemon in daemons:
        if daemon.runner_sticky_json:
            daemon.runner_sticky_release_at = now
            asked += 1
    db.commit()
    if not asked:
        return JSONResponse({"detail": "no sticky in force"}, status_code=404)
    return JSONResponse({"requested_at": now.isoformat(), "daemons": asked})


@router.delete("/v1/dashboard/runners/wake-request/{request_id}")
def dashboard_runners_wake_request_cancel(
    request_id: str, request: Request, db: Session = Depends(get_db)
) -> JSONResponse:
    """Cancel a pending wake request."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    row = wake_requests.cancel(db, account_id, request_id)
    if row is None:
        return JSONResponse({"detail": "unknown wake request"}, status_code=404)
    return JSONResponse({"wake_request": wake_requests.view(row)})


@router.get("/v1/dashboard/live-runs", dependencies=[Depends(home_access.session_gate)])
def dashboard_live_runs_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Account-scoped live/coexisting-runs view (#258)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    view = _live_runs_views(db, repos)
    # #476 wyrd §3: a stop is asynchronous — the daemon consumes it on its
    # next sync. Marking the row here (rather than letting the client hold
    # the fact in memory) is what lets the cell keep saying "stopping"
    # across a reload, and keeps it from claiming a terminal state the
    # system has not reached yet.
    stopping = run_stop_requests.pending_run_ids(db, account_id)
    releasing = run_release_requests.pending_run_ids(db, account_id)
    respawning = run_respawn_requests.pending_run_ids(db, account_id)
    runs = [
        {
            **row,
            "stop_requested": bool(
                stopping & {str(row.get("run_id") or ""), str(row.get("id") or "")}
            ),
            # the-parked-seat-has-two-buttons: same "survive a reload"
            # reasoning as `stop_requested` above, for a held row's two
            # affordances.
            "release_requested": bool(
                releasing & {str(row.get("run_id") or ""), str(row.get("id") or "")}
            ),
            "respawn_requested": bool(
                respawning & {str(row.get("run_id") or ""), str(row.get("id") or "")}
            ),
        }
        for row in view["runs"]
    ]
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "runs": runs,
            "stale": view["stale"],
            "reported_at": view["generated_at"],
            "spawn_max_concurrent": view["spawn_max_concurrent"],
            "daemon_mood": view["daemon_mood"],
            **_withheld_lane(repos, "live_runs"),
        }
    )


@router.post("/v1/dashboard/runs/{run_id}/stop")
def dashboard_run_stop(run_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Park a stop for a burning run (#476 wyrd §3, the user-side affordance).

    Authority note. The ``stop:`` outbox verb is deliberately restricted to a
    run's own dispatchees, so a run cannot reach sideways and kill a sibling
    it knows nothing about. That restriction is about *runs* as principals —
    it bounds an agent's blast radius to work it started. A human account
    owner is a different principal: every run on their daemons burns their
    quota, on their machine, under their authority, and the whole point of
    this affordance is the case the dispatch-edge rule cannot serve — a
    top-level resident thought nobody dispatched. So the check here is
    account scope and nothing narrower: any run the account can *see* on its
    live-runs view, it may stop. The daemon still enforces its own half (it
    only kills runs in its own control registry), so an account cannot reach
    into someone else's daemon by guessing a run id.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    run_id = str(run_id or "").strip()
    if not run_id or len(run_id) > 64:
        return JSONResponse({"detail": "run id required"}, status_code=422)
    repos = _repos(db, account_id)
    live = _live_runs_views(db, repos)["runs"]
    known = {str(row.get("run_id") or "") for row in live} | {
        str(row.get("id") or "") for row in live
    }
    if run_id not in known:
        # Not 404-as-authorization: the account genuinely has nothing burning
        # under that handle, and parking a stop for it would sit pending
        # until its TTL and then expire silently.
        return JSONResponse({"detail": "no live run with that id"}, status_code=404)
    row = run_stop_requests.create(db, account_id, run_id)
    return JSONResponse({"stop_request": run_stop_requests.view(row)})


def _known_held_run_id(live: list[dict[str, Any]], run_id: str) -> bool:
    """Whether *run_id* names a row on *live* whose own status is ``held``.

    Release and respawn are deliberately narrower than stop's "any live run
    the account can see" (`dashboard_run_stop` above): both act on a
    *parked* seat specifically — there is no process to end and no native
    resume to decline — so a run that is merely burning, or one the account
    cannot see at all, is refused the same "no live run with that id" way
    stop refuses an unknown handle, plus a second, explicit reason when the
    id is known but not held.
    """
    for row in live:
        if run_id in {str(row.get("run_id") or ""), str(row.get("id") or "")}:
            return str(row.get("status") or "") == "held"
    return False


@router.post("/v1/dashboard/runs/{run_id}/release")
def dashboard_run_release(run_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Park a release for a held seat (the-parked-seat-has-two-buttons).

    Authority: same account-scope reasoning as `dashboard_run_stop` — any
    held seat the account can see on its live-runs view, its owner may
    release. Scope is narrower than stop's, not looser: only a row whose
    published `status` is `"held"` qualifies (see `_known_held_run_id`) —
    release applies to a parked seat only; a run that is still live is
    refused rather than silently treated as a stop.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    run_id = str(run_id or "").strip()
    if not run_id or len(run_id) > 64:
        return JSONResponse({"detail": "run id required"}, status_code=422)
    repos = _repos(db, account_id)
    live = _live_runs_views(db, repos)["runs"]
    known = {str(row.get("run_id") or "") for row in live} | {
        str(row.get("id") or "") for row in live
    }
    if run_id not in known:
        return JSONResponse({"detail": "no live run with that id"}, status_code=404)
    if not _known_held_run_id(live, run_id):
        return JSONResponse({"detail": "run is not a held seat"}, status_code=409)
    row = run_release_requests.create(db, account_id, run_id)
    return JSONResponse({"release_request": run_release_requests.view(row)})


@router.post("/v1/dashboard/runs/{run_id}/respawn", dependencies=[Depends(home_access.session_gate)])
async def dashboard_run_respawn(run_id: str, request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Park a respawn-on-another-core for a held seat.

    Body: ``{shell?, core?}`` — either or both omitted asks the daemon to
    respawn on the seat's own current runner. When given, each is checked
    against the account's own published runner catalog (`_runners_views`,
    the same source `SpoolRack.svelte`'s picker reads) by `shell`/`core`
    field, the same "is this a name the daemon actually offers" posture
    `dashboard_runners_wake_request` uses for `environment` — an unknown
    pair is refused rather than parked for a daemon to silently drop.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    run_id = str(run_id or "").strip()
    if not run_id or len(run_id) > 64:
        return JSONResponse({"detail": "run id required"}, status_code=422)
    try:
        payload = await request.json()
    except ValueError:
        payload = None
    shell = str((payload or {}).get("shell") or "").strip()
    core = str((payload or {}).get("core") or "").strip()
    repos = _repos(db, account_id)
    if shell or core:
        profiles = _runners_views(db, repos)["profiles"]
        # An empty catalog means no daemon has published one yet — refusing
        # every respawn until then would strand the one case a fresh pairing
        # most needs this affordance for. Only refuse a *known* catalog that
        # genuinely doesn't offer the pair; the daemon's own respawn path
        # (`_queue_respawn_request`) is no stricter than this either.
        matches = not profiles or any(
            (not shell or str(p.get("shell") or "") == shell)
            and (not core or str(p.get("core") or "") == core)
            for p in profiles
        )
        if not matches:
            return JSONResponse(
                {"detail": "shell/core not in this account's runner catalog"},
                status_code=422,
            )
    live = _live_runs_views(db, repos)["runs"]
    known = {str(row.get("run_id") or "") for row in live} | {
        str(row.get("id") or "") for row in live
    }
    if run_id not in known:
        return JSONResponse({"detail": "no live run with that id"}, status_code=404)
    if not _known_held_run_id(live, run_id):
        return JSONResponse({"detail": "run is not a held seat"}, status_code=409)
    row = run_respawn_requests.create(db, account_id, run_id, shell=shell, core=core)
    return JSONResponse({"respawn_request": run_respawn_requests.view(row)})


@router.get("/v1/dashboard/pr-review-queue", dependencies=[Depends(home_access.session_gate)])
def dashboard_pr_review_queue_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Account-scoped open-PR review queue (#259)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    view = _pr_review_queue_views(db, repos)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "prs": view["prs"],
            "stale": view["stale"],
            "reported_at": view["generated_at"],
            **_withheld_lane(repos, "pr_review_queue"),
        }
    )


@router.get("/v1/dashboard/run-ledger", dependencies=[Depends(home_access.session_gate)])
def dashboard_run_ledger_api(
    request: Request,
    limit: int = 10,
    span_seconds: int | None = None,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Account-scoped closed-run receipt feed (#271)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    capped = max(1, min(limit, _RUN_LEDGER_API_LIMIT))
    span = (
        None
        if span_seconds is None
        else max(1, min(span_seconds, _RUN_LEDGER_API_MAX_SPAN_SECONDS))
    )
    view = _run_ledger_views(db, repos, capped, span_seconds=span)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "rows": view["rows"],
            "stale": view["stale"],
            "reported_at": view["generated_at"],
            "span_seconds_served": span,
            **_withheld_lane(repos, "run_ledger"),
        }
    )


@router.get("/v1/dashboard/config-requests")
def dashboard_config_requests_api(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Account-scoped pending config-change requests (loom-envelope Phase 2)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    view = _config_change_requests_view(db, repos, request.app.state.settings)
    return JSONResponse(
        {
            "generated_at": view["generated_at"],
            "requests": view["requests"],
        }
    )


def _surface_etag(account: Account) -> str:
    """Weak validator for the corpus mirror: bumps only when the daemon republishes.

    ``surface_updated_at`` is already the row's own publish timestamp — reused
    here rather than minted fresh, so two dashboard reloads between publishes
    carry the same ETag and the second can 304 instead of re-shipping all
    ~2,841 pages with full markdown (#946).
    """
    if account.surface_updated_at is None:
        return 'W/"surface-unset"'
    return f'W/"surface-{account.surface_updated_at.isoformat()}"'


def _if_none_match_hits(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    candidates = [part.strip() for part in if_none_match.split(",")]
    return etag in candidates or "*" in candidates


@router.get("/v1/dashboard/surface", dependencies=[Depends(home_access.session_gate)])
def dashboard_surface_api(request: Request, db: Session = Depends(get_db)) -> Response:
    """Account-scoped discovered work surface for the SvelteKit frontend."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    etag = _surface_etag(account)
    if _if_none_match_hits(request.headers.get("if-none-match"), etag):
        # No body on a 304 (RFC 9110 §15.4.5) — the corpus this saves shipping
        # is the whole point (#946), so the empty response is the fix, not an
        # oversight.
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
    try:
        files = json.loads(account.surface_json or "[]")
    except ValueError:
        files = []
    if not isinstance(files, list):
        files = []
    # The one lane endpoint that had no repo list of its own; the corpus is
    # account-wide, so it never needed one until the consent question arrived.
    repos = _repos(db, account.id)
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "files": files,
            "reported_at": account.surface_updated_at.isoformat() if account.surface_updated_at else None,
            **_withheld_lane(repos, "corpus"),
        },
        headers={"ETag": etag, "Cache-Control": "no-cache"},
    )


#: Served asks per account: ``account_id -> (surface etag, monotonic stamp,
#: payload)``. 30 s, and never past a fresher publish — the etag is the
#: surface row's own publish stamp, so a new mirror invalidates at once.
_ASKS_CACHE: dict[str, tuple[str, float, dict[str, Any]]] = {}
_ASKS_CACHE_SECONDS = 30.0


def _say_excerpt(body: str, *, limit: int = 120) -> str:
    """Whitespace-collapsed, clipped — the say line's own "first 120
    chars", never `_compact`'s "untitled activity" fallback: that filler
    is right for an activity-feed row with no summary, wrong for a quoted
    utterance that simply has none (an aged-out `Event.body`, #502's 14-day
    sweep nulls it) — a blank excerpt there should stay blank, not lie."""
    text = " ".join(body.split())
    return text[:limit] + ("…" if len(text) > limit else "")


def _enrich_ask_says(payload: dict[str, Any], db: Session, repo_ids: set[str]) -> None:
    """The 17:51Z steer on the-panel-third-pass (his: "all the evt-say
    lines say nothing"): a say's `excerpt` already rides the payload when
    an `.asks.jsonl` binding row carried one (none do yet, but the field
    is honored first — never overwritten); the rest resolve here, joining
    `says[].event` against the cloud's own message store (`Event.body`,
    keyed by `event_id`) the same way `_outbound_event_views` above does.
    Account-scoped by `repo_ids` — asks are account-wide (`Account.
    surface_json`), a bare event id is not proof it is this account's.

    `url` rides every say too, always `None` today: the steer also wants
    "links to the thread/message when a route exists" — none does (no
    dashboard page resolves a specific `Event` to a URL; confirmed by
    survey, not assumed). Writing the key now, always `None`, means the
    day a message route lands this is a one-line change here, not a new
    field the frontend has to learn about."""
    rows = (*payload.get("asks", []), *payload.get("done", []))
    missing: set[str] = set()
    for row in rows:
        for say in row.get("says") or []:
            # A say kept at home (brr/says.py) arrives with its forge link
            # already derived from the mirrored id index; the rest stay None.
            say.setdefault("url", None)
            if not say.get("excerpt") and say.get("event"):
                missing.add(say["event"])
    if not missing or not repo_ids:
        return
    bodies: dict[str, str] = {
        event_id: body
        for event_id, body in db.execute(
            select(Event.event_id, Event.body).where(
                Event.repo_id.in_(repo_ids), Event.event_id.in_(missing),
                Event.source != inbox_service.LOOM_DRAFT_SOURCE,
            )
        )
        if body
    }
    if not bodies:
        return
    for row in rows:
        for say in row.get("says") or []:
            if not say.get("excerpt"):
                body = bodies.get(say.get("event") or "")
                if body:
                    say["excerpt"] = _say_excerpt(body)


def _account_bases(account: Account) -> dict[str, Any]:
    """Malformed cached bases degrade to an empty mapping."""
    try:
        bases = json.loads(account.bases_json or "{}")
    except ValueError:
        return {}
    return bases if isinstance(bases, dict) else {}


def _enrich_ask_receipts(
    payload: dict[str, Any], bases: Mapping[str, Any], files: list[Any] | None = None
) -> None:
    """Resolve receipt references on both open and completed asks.

    With several connected repos a bare ``#N`` needs a repo: the row's own
    runs name it, or the one repo every mirrored run belongs to
    (``brr.asks.repo_hint``) — measured 2026-09-29: two repos, 0 of 41
    receipts linked."""
    run_slugs = run_repo_slugs(
        str(f.get("path", "")) for f in (files or []) if isinstance(f, dict)
    )
    for row in (*payload.get("asks", []), *payload.get("done", [])):
        row["receipts"] = resolve_receipts(row, bases, hint=repo_hint(row, bases, run_slugs))


@router.get("/v1/dashboard/warp/asks.json", dependencies=[Depends(home_access.session_gate)])
def dashboard_warp_asks_api(request: Request, db: Session = Depends(get_db)) -> Response:
    """The console's list of asks — the warp read as the user's LRU.

    Same auth as the surface feed; rows are computed from the mirrored warp
    item files (``brr.asks``), so nothing here needs the daemon's disk.
    """
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    etag = _surface_etag(account)
    cached = _ASKS_CACHE.get(str(account_id))
    if cached and cached[0] == etag and time.monotonic() - cached[1] < _ASKS_CACHE_SECONDS:
        payload = cached[2]
    else:
        try:
            files = json.loads(account.surface_json or "[]")
        except ValueError:
            files = []
        payload = asks_from_files(files if isinstance(files, list) else [])
        repo_ids = {repo.id for repo in _repos(db, account_id)}
        _enrich_ask_says(payload, db, repo_ids)
        bases = _account_bases(account)
        payload["bases"] = bases
        _enrich_ask_receipts(payload, bases, files if isinstance(files, list) else [])
        _ASKS_CACHE[str(account_id)] = (etag, time.monotonic(), payload)
    return JSONResponse(payload, headers={"Cache-Control": "private, max-age=30"})


def _fetch_home_say(settings: Any, installation_id: str, full_name: str, branch: str, event_id: str) -> str | None:
    """Read one say file off the home repo through the GitHub App — in passing.

    A repo-scoped installation credential, one contents read, the bytes handed
    straight back. Nothing is written, cached, or logged: his 2026-09-29 line
    is that his messages are *shown* on brnrd.dev and never *kept* there.
    """
    import httpx

    from brnrd.platforms import github_app

    credential = github_app.installation_access_credential(
        settings, installation_id, repositories=[full_name.split("/", 1)[1]]
    )
    url = (
        f"{settings.github_api_base_url.rstrip('/')}/repos/{full_name}/contents/"
        f"{says_mod.SAYS_PREFIX}{event_id}.md"
    )
    with httpx.Client(timeout=15) as client:
        response = client.get(
            url,
            params={"ref": branch},
            headers={
                "Authorization": f"Bearer {credential['token']}",
                "Accept": "application/vnd.github.raw+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.text


def _home_installation(db: Session, account_id: str, full_name: str) -> str | None:
    """This account's App installation that can see *full_name*, if any."""
    row = db.execute(
        select(GitHubInstallation.installation_id)
        .join(GitHubInstalledRepo, GitHubInstalledRepo.github_installation_id == GitHubInstallation.id)
        .where(
            GitHubInstallation.account_id == account_id,
            GitHubInstalledRepo.repo_full_name.ilike(full_name),
        )
        .limit(1)
    ).first()
    return str(row[0]) if row else None


@router.get("/v1/dashboard/warp/says/{event_id}", dependencies=[Depends(home_access.session_gate)])
def dashboard_warp_say(event_id: str, request: Request, db: Session = Depends(get_db)) -> Response:
    """A say's words, read from the home repo at request time (never stored).

    Only an id the account's own mirrored ``says/index.md`` lists can be read,
    and only from the home repo that index names — the path is built here from
    a validated event id, never taken from the client.
    """
    no_store = {"Cache-Control": "no-store"}
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401, headers=no_store)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401, headers=no_store)
    if not says_mod.is_event_id(event_id):
        return JSONResponse({"detail": "not a say"}, status_code=404, headers=no_store)
    try:
        files = json.loads(account.surface_json or "[]")
    except ValueError:
        files = []
    index_text = next(
        (
            str(f.get("markdown", ""))
            for f in files if isinstance(f, dict) and f.get("path") == says_mod.INDEX_PATH
        ),
        None,
    )
    index = says_mod.parse_index(index_text or "")
    url = says_mod.say_url(index, event_id)
    if url is None:
        return JSONResponse({"detail": "not kept at home"}, status_code=404, headers=no_store)
    full_name = str(index["home"]).removeprefix("https://github.com/")
    if full_name == index["home"] or full_name.count("/") != 1:
        return JSONResponse({"detail": "home is not on github", "url": url}, status_code=404, headers=no_store)
    installation_id = _home_installation(db, str(account_id), full_name)
    if installation_id is None:
        return JSONResponse(
            {"detail": "the GitHub App cannot see the home repo", "url": url},
            status_code=404,
            headers=no_store,
        )
    try:
        markdown = _fetch_home_say(
            request.app.state.settings, installation_id, full_name, index["branch"], event_id
        )
    except Exception:  # noqa: BLE001 - the link still works; say so, keep no trace
        return JSONResponse({"detail": "home read failed", "url": url}, status_code=502, headers=no_store)
    if markdown is None:
        return JSONResponse({"detail": "not on the home branch yet", "url": url}, status_code=404, headers=no_store)
    return JSONResponse({"event": event_id, "url": url, "markdown": markdown}, headers=no_store)


def _activity_row_out(view: dict[str, Any]) -> dict[str, Any]:
    record: ActivityRecord = view["record"]

    def utc_iso(value: datetime | None) -> str | None:
        if value is None:
            return None
        # Activity timestamps are UTC on ingestion, but the database columns
        # predate timezone-aware storage and return naive datetimes. A bare
        # ISO string is parsed as browser-local time, making every scheduled
        # wake appear offset by the viewer's timezone (and often "overdue").
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    return {
        "id": record.record_id,
        "kind": record.kind,
        "source": view["source_label"],
        "status": record.status,
        "phase": record.phase,
        "bucket": view["bucket"],
        "summary": view["summary_compact"],
        "repo_label": view["repo_name"],
        "daemon_name": view["daemon_name"],
        "conversation_key": record.conversation_key,
        "runner": {"shell": view["shell"], "core": view["core"], "summary": view["runner_summary"]},
        "branch": record.branch,
        "pr_number": record.pr_number,
        "started_at": utc_iso(record.started_at),
        "updated_at": utc_iso(record.updated_at),
        "scheduled_for": utc_iso(record.scheduled_for),
        "defer_until": utc_iso(record.defer_until),
        "reported_at": utc_iso(record.reported_at),
        "links": view["links"],
    }


@router.get("/v1/dashboard/activity", dependencies=[Depends(home_access.session_gate)])
def dashboard_activity_api(
    request: Request,
    repo_id: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 100,
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Account-scoped activity feed (#327 Jinja-removal, /activity half)."""
    account_id = _account_id(request, db)
    if account_id is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    account = db.get(Account, account_id)
    if account is None:
        return JSONResponse({"detail": "unauthenticated"}, status_code=401)
    repos = _repos(db, account.id)
    base_views = _activity_views(db, repos, repo_id=repo_id or None)
    views = _activity_views(db, repos, repo_id=repo_id or None, kind=kind or None, status=status or None)
    capped = max(1, min(limit, 300))
    kinds = sorted({view["record"].kind for view in base_views} | {"run", "scheduled", "respawn"})
    statuses = sorted({view["record"].status for view in base_views if view["record"].status} | {"running", "pending", "scheduled"})
    return JSONResponse(
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "rows": [_activity_row_out(view) for view in views[:capped]],
            "total": len(views),
            "kinds": kinds,
            "statuses": statuses,
            "repos": [{"id": repo.id, "label": repo.repo_full_name} for repo in repos],
            **_withheld_lane(repos, "activity"),
        }
    )


# `/repos` and `/activity` used to 308 to "/" here — shims that existed only
# because a bare `uvicorn` could not serve the SPA, and that never fired in
# production because the router of the PaaS this backend then ran on claimed
# those paths first. Removed with #847: the app now serves the shell itself,
# so a backend route on an SPA-owned path would *break* the deep link it used
# to stand in for.
