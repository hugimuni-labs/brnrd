from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship, synonym

from .db import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _publish_store(lane: str, purge: str) -> dict[str, str]:
    """Mark a persisted mirror field with its canonical publish lane.

    ``publish_scope`` discovers these markers from SQLAlchemy's model
    metadata.  Keeping the purge coordinate on the storage field makes a new
    lane incomplete until its stored copy also says how withdrawal removes
    it.
    """
    return {"publish_lane": lane, "publish_purge": purge}


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Sign-in without GitHub (server-ui sign-in.md, PR 1): how a person signs
    # in now lives in ``AccountIdentity``. These two stay written for every
    # GitHub sign-in, so a rollback to a revision that reads them finds them
    # filled; they are nullable so an account made by another provider can
    # exist. Apple-only accounts use this path.
    github_id: Mapped[str | None] = mapped_column(String(32), unique=True, index=True, nullable=True)
    github_login: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)

    @property
    def loom_sender(self) -> str:
        """Keep enrolled GitHub senders. Apple-only accounts have no GitHub login."""
        return self.github_login or self.id

    # w-57 (2026-08-16): dead going forward. brnrd stopped requesting the
    # `user:email` GitHub scope and stopped writing this column
    # (routers/accounts.py::account_for_github_identity); migrations.py
    # backfills every existing row to NULL. Left in place, nullable, rather
    # than dropped this PR: account_deletion.py's Art-17 tombstone still
    # clears it by name (a no-op now, and harmless), and dropping a column
    # a running deploy might still reference needs its own migration once
    # nothing reads it at all.
    email: Mapped[str | None] = mapped_column(String(320), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # Terms acceptance is NOT a column pair here any more (#735). It was
    # ``hosted_terms_accepted_at`` / ``hosted_terms_version``, one slot for one
    # document, which could hold neither the general Terms of Service nor a
    # second acceptance after a version bump. See ``TermsAcceptance``; the
    # legacy columns are migrated into it and left unread on existing
    # deployments pending a drop.
    repos: Mapped[list["Repo"]] = relationship(back_populates="account")
    # The discovered user/resident-authored work surface. The JSON is a read
    # replica of home/surface, not a second authoring store.
    #
    # ``deferred`` because this is the one column on ``Account`` that is
    # unbounded by construction — 10 MB in production (#956) — and every
    # authenticated dashboard handler opens with ``db.get(Account, id)``. Left
    # undeferred, ``SELECT accounts.*`` dragged the whole corpus out of
    # Postgres to answer a 65-byte response, which is the shared ~3 s the
    # dashboard was paying on every endpoint including the zero-byte 304.
    # Deferring is the structural fix: one writer (``PUT /v1/daemons/surface``)
    # and one reader (``GET /v1/dashboard/surface``) pay for it, nobody else
    # does, and a new handler cannot reintroduce the cost by forgetting.
    #
    # Deferring changes the loading strategy only. The column stays in
    # ``mapper.columns``/``__table__.columns``, so ``publish_scope._purge_targets``
    # still discovers its ``publish_lane``/``publish_purge`` marker and Art-17
    # erasure still clears it by name; both are pinned by tests. The one new
    # failure mode is reading it off a *detached* instance
    # (``DetachedInstanceError``) — every reader in the tree is inside a live
    # session (``dashboard.py`` handler, ``publish_scope.purge_removed_scope``).
    surface_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        deferred=True,
        info=_publish_store("corpus", "slice"),
    )
    surface_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Repo-keyed URL bases ride the corpus mirror but support per-repo withdrawal.
    bases_json: Mapped[str] = mapped_column(
        Text,
        default="{}",
        info=_publish_store("corpus", "corpus_repo"),
    )
    # Billing (#53, kb design-billing.md). ``tier`` flips only from Stripe
    # webhook state transitions; the Stripe subscription is source of truth.
    TIER_FREE = "free"
    TIER_SUBSCRIBED = "subscribed"
    tier: Mapped[str] = mapped_column(String(32), default=TIER_FREE)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # Once per account; reconnects and additional computers never restart it.
    home_trial_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Art 17 erasure (account_deletion.py). The row is anonymized in place
    # rather than dropped: BillingLedgerEntry.account_id is a NOT NULL FK
    # with no ON DELETE clause, and the ledger is the one store deletion
    # deliberately retains, so the parent row has to keep existing for that
    # FK to stay valid. ``deleted_at`` is the tombstone marker; every other
    # PII-bearing column is cleared alongside it.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TermsAcceptance(Base):
    """#735 — one row per (account, document, version) a user actually accepted.

    The general Terms of Service had no acceptance record anywhere while the
    site was already selling, and the record the hosted-execution addendum
    *did* have could not reproduce what was accepted: ``hosted_terms_version``
    named a Svelte component git could change underneath it. Both defects are
    the same defect — evidence stored as a label instead of as the document.

    So a row is append-only and carries the document itself by hash. It is
    never updated in place: re-consent after a version bump writes a *second*
    row, because the earlier acceptance is what governed the earlier conduct
    and overwriting it destroys the only evidence of the contract that was
    actually in force then. That is the whole reason this is a table and not
    two more columns on ``Account``.

    ``sha256`` resolves back to the exact text through ``brnrd.terms``. It is
    empty on exactly one class of row: acceptances migrated out of the legacy
    ``accounts.hosted_terms_*`` columns, which predate pinning and whose text
    genuinely cannot be reconstructed. Empty means "not recoverable", and
    saying so is the honest report — it is not a placeholder to be filled in.

    Deliberately absent: IP address and user-agent. They are the conventional
    contents of a consent record and they are not needed to prove that this
    account accepted this text at this time, so under Art 5(1)(c) they are not
    collected.
    """

    __tablename__ = "terms_acceptances"
    __table_args__ = (
        UniqueConstraint("account_id", "document", "version", name="uq_terms_acceptance"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # ``brnrd.terms.DOC_TOS`` / ``DOC_HOSTED``.
    document: Mapped[str] = mapped_column(String(32), index=True)
    # The operator's label for the text — what re-consent is decided on.
    version: Mapped[str] = mapped_column(String(32), default="")
    # The evidence: sha256 of the pinned plain text as of acceptance.
    sha256: Mapped[str] = mapped_column(String(64), default="")
    accepted_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Repo(Base):
    __tablename__ = "repos"
    __table_args__ = (UniqueConstraint("account_id", "repo_full_name", name="uq_repo_name"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    forge: Mapped[str] = mapped_column(String(32), default="github")
    repo_full_name: Mapped[str] = mapped_column(String(255), index=True)
    repo_owner: Mapped[str] = mapped_column(String(255), index=True)
    repo_name: Mapped[str] = mapped_column(String(255), index=True)
    forge_repo_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # Explicit publish-scope consent, captured at connect (legal pack item 2,
    # #417 follow-on). ``None`` = no consent recorded — a repo connected
    # before this column existed; current behaviour is untouched for it and
    # nothing here is enforced. A recorded value (including the sentinel
    # ``"none"``) uses ``publish.layers``'s own grammar
    # (`brnrd.publish_scope`, reusing `brr.gates.cloud`'s parser) and is
    # enforced server-side at the `PUT /v1/daemons/*` publish seam, not only
    # hidden in the connect UI.
    publish_layers: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # brnrd-bot's own marker-collaborator state (#874, rescoped 2026-07-29).
    # ``None`` = never determined — no bot token configured, never checked
    # yet, or the last check was ambiguous (see
    # ``github_marker.check_repository_collaborator``, which only ever
    # returns True/False from GitHub's own documented 204/404 contract for
    # this endpoint, raising on anything else so the caller can record
    # "unknown" instead of guessing).
    github_bot_collaborator: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    # Last acceptance/check failure class (a ``MarkerCheckState`` value),
    # cleared on the next successful check.  Older rows may contain prose;
    # ``github_marker.marker_check_state`` safely maps those to ``unknown``
    # instead of forwarding transport text to the UI (#969).
    github_bot_notice: Mapped[str | None] = mapped_column(Text, nullable=True)
    github_bot_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    account: Mapped["Account"] = relationship(back_populates="repos")


class AccountIdentity(Base):
    """One way a person signs in to an account (server-ui sign-in.md §2).

    ``provider`` names the way in (``github`` today; ``email``, ``passkey``,
    ``apple`` and ``google`` later) and ``subject`` is what that provider
    calls the person: the numeric GitHub user id, never the login, which a
    person can rename. One ``(provider, subject)`` reaches one account; one
    account may hold several identities.

    Created by ``create_all``; ``migrations._backfill_github_identities``
    writes one ``github`` row per existing account. Erased with the account
    (``account_deletion``), so a deleted account's GitHub id signs up fresh.
    """

    __tablename__ = "account_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_account_identity_provider_subject"),)
    PROVIDER_GITHUB = "github"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class AppleSignIn(Base):
    __tablename__ = "apple_signins"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str | None] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    subject: Mapped[str | None] = mapped_column(String(320))
    encrypted_token: Mapped[str | None] = mapped_column(Text)
    github_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    link_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    link_proof_hash: Mapped[str | None] = mapped_column(String(64))


class AppleCredential(Base):
    __tablename__ = "apple_credentials"
    identity_id: Mapped[int] = mapped_column(ForeignKey("account_identities.id", ondelete="CASCADE"), primary_key=True)
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)


class AppleRevocation(Base):
    __tablename__ = "apple_revocations"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class Token(Base):
    __tablename__ = "tokens"
    KIND_API_KEY = "account_api_key"
    KIND_SESSION = "session"
    KIND_DAEMON = "daemon"
    KIND_IOS = "ios"
    ACCOUNT_KINDS = (KIND_API_KEY, KIND_SESSION)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(128), default="")
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IOSDevice(Base):
    __tablename__ = "ios_devices"

    device_token: Mapped[str] = mapped_column(String(512), primary_key=True)
    environment: Mapped[str] = mapped_column(String(10), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("tokens.id", ondelete="CASCADE"), index=True)
    registration_id: Mapped[str] = mapped_column(String(32))


class IOSAlert(Base):
    """Claimed once per account, independently of board revisions and daemon retries."""

    __tablename__ = "ios_alerts"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    ref: Mapped[str] = mapped_column(String(128), primary_key=True)


class Daemon(Base):
    __tablename__ = "daemons"
    __table_args__ = (UniqueConstraint("account_id", "daemon_name", name="uq_daemon_account_name"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    # Compatibility/default routing metadata for tokens minted by the
    # repo-picker pairing UI. Connection identity is account_id.
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True, index=True)
    token_id: Mapped[str] = mapped_column(ForeignKey("tokens.id"))
    daemon_name: Mapped[str] = mapped_column(String(128))
    capabilities: Mapped[str] = mapped_column(Text, default="")
    online: Mapped[bool] = mapped_column(Boolean, default=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # Runner-quota snapshot (5h/weekly windows per local Shell), mirrored from
    # this daemon's own `.brr/` cache via `PUT /v1/daemons/quota` — the
    # dashboard-side half of #237; see kb/design-dashboard-live-surface.md.
    quota_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("quota", "repo"),
    )
    quota_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Per-ingestion-path liveness (#360), piggybacked on the quota publish.
    # Each row carries the source poll timestamp so a quiet gate remains
    # distinguishable from a dead one.
    gate_health_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("quota", "repo"),
    )
    # `repo-initialised` capability source (#1268), same piggyback shape as
    # `gate_health_json` above: the daemon's own boot-kernel measurement for
    # the repo it's paired to (`bootscore.BootHost.agents_md_missing` /
    # `.kb_missing`, #1261), carried on the existing quota publish tick
    # rather than a new endpoint. `None` on both = this daemon hasn't
    # published a boot reading yet (older client, or first tick still
    # pending) — `capabilities._detect_repo_initialised` reads that as
    # `unobservable`, the same "none means never checked" shape every other
    # detector in that module already uses.
    repo_agents_md_missing: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    repo_kb_missing: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    # Live/coexisting-runs snapshot (#258), mirrored from the local presence
    # registry via `PUT /v1/daemons/live-runs` — see
    # kb/design-dashboard-live-surface.md §"Reconsidered 2026-07-06".
    live_runs_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("live_runs", "repo_label"),
    )
    live_runs_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Configured `spawn:` pool width (`spawn.max_concurrent`), piggybacked on
    # the same live-runs publish tick — the loom-envelope Phase 1 "limits"
    # panel's one piece of data slice 1 didn't already emit (the *active*
    # count is just `is_subspawn` runs in live_runs_json above).
    # kb/design-multi-workstream-concurrency.md §"Loom envelope".
    spawn_max_concurrent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # #566 slice 0: the daemon-level telemetry face (state/name/glyph/frames/
    # pitch as JSON), piggybacked on the same live-runs publish tick. What
    # the board wears when no run is live; per-run resident moods ride
    # inside live_runs_json entries instead.
    daemon_mood_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        info=_publish_store("live_runs", "repo"),
    )
    # PR-review queue snapshot (#259), mirrored from `gh pr list` via
    # `PUT /v1/daemons/pr-review-queue`. Calendar age, not runner quota, is
    # the meaningful clock for this lane.
    pr_review_queue_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("pr_review_queue", "repo_label"),
    )
    pr_review_queue_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Closed-run cost ledger snapshot (#271), mirrored from local
    # `.brr/run-ledger.jsonl` rows via `PUT /v1/daemons/run-ledger`.
    run_ledger_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("run_ledger", "repo_label"),
    )
    run_ledger_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Runner-catalog snapshot (#328 spool rack): the locally-discovered
    # Shell+Core profiles this daemon can dispatch, plus its current default
    # pin, mirrored via `PUT /v1/daemons/runners`. Discovery is daemon-owned
    # and network-free (`src/brr/runner.py::available_runner_catalog`).
    runners_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("runners", "repo"),
    )
    runners_default: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        info=_publish_store("runners", "repo"),
    )
    runners_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    daemon_config_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("runners", "repo"),
    )
    environment_default: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        info=_publish_store("runners", "repo"),
    )
    environments_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("runners", "repo"),
    )
    # #932 conversation-sticky mirror: the profile a claimed tap bound to a
    # conversation, with its expiry — the rack's "who actually answers this
    # thread's wakes" chip. Null when none is in force.
    runner_sticky_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        info=_publish_store("runners", "repo"),
    )
    # The dashboard's "release the sticky" ask, as a timestamp the daemon
    # compares against its record's claimed_at (a sticky claimed *after* the
    # ask survives it). The daemon owns the record; this column only carries
    # the ask until the daemon's next publish shows it honoured or obsolete.
    runner_sticky_release_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The news lane (the-user-hears-it-first): typed, receipted facts about
    # the product itself — a newer release available today, a shell version
    # or model-availability change once a sibling producer exists — mirrored
    # from `brr.news_lane.collect()` via `PUT /v1/daemons/news`. Repo-scoped
    # like `quota_json`: this is what makes the fact reach the dashboard at
    # all, since the web service never reads a daemon's own `.brr/` cache
    # directly.
    news_json: Mapped[str] = mapped_column(
        Text,
        default="[]",
        info=_publish_store("news", "repo"),
    )
    news_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Loom snapshot v1 (threads/inbox/loom-snapshot.md), stored verbatim from
    # `PUT /v1/daemons/loom` for the home board. Gated on the token repo's
    # `activity` consent: no loom lane exists in `_PUBLISH_TICK_ORDER`.
    loom_json: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        info=_publish_store("activity", "repo"),
    )
    loom_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class BoardConsent(Base):
    """When a repo's person last answered the board prompt on brnrd.dev (yes or no); no row = never asked.

    `brnrd account connect` records scope ``none``, so without this an unasked loom and one whose person said no
    look alike. Its own table, made by ``create_all`` with no foreign key, never a startup ``ALTER`` on ``repos``:
    every push reads ``repos``, and an ``ALTER`` there holds ACCESS EXCLUSIVE across live requests (the #2523 outage).
    """

    __tablename__ = "board_consents"

    repo_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    answered_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ViewSeen(Base):
    """When a person last opened a board tab (``view``): the counter on that tab is the view's rows moved since.

    ``client`` is ``brr.loom.runtime.views.SEEN_BY`` today, one row per person shared by every screen (design §4);
    the column is kept so counting per screen later needs no new table.
    """

    __tablename__ = "view_seen"
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    client: Mapped[str] = mapped_column(String(64), primary_key=True)
    view: Mapped[str] = mapped_column(String(32), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class LoomPart(Base):
    """One board part a loom pushed (`PUT /v1/daemons/loom/parts`): ``index``,
    ``thread/<id>`` or ``beads``, gzip JSON, with the loom's own hash of it.

    The board's threads and letters are the loom's activity, so the rows sit
    under that lane and a withdrawal deletes them by repo, as ActivityRecord.
    """

    __publish_lane__ = "activity"
    __publish_purge__ = "repo"

    __tablename__ = "loom_parts"
    daemon_id: Mapped[str] = mapped_column(ForeignKey("daemons.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True, index=True)
    hash: Mapped[str] = mapped_column(String(64))
    body: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


class LivePage(Base):
    """One HTML page a loom published (`PUT /v1/daemons/pages/<token>`).

    Its own table, made by ``create_all``, with no foreign key: a startup
    ``ALTER`` on ``tokens`` or ``accounts`` held ACCESS EXCLUSIVE across live
    requests (the #2523 outage). Account deletion deletes these rows by
    ``account_id``. The activity lane still applies, so a withdrawn consent
    deletes the bytes by ``repo_id``.
    """

    __publish_lane__ = "activity"
    __publish_purge__ = "repo"

    __tablename__ = "live_pages"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    repo_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(81))
    sha: Mapped[str] = mapped_column(String(64))
    body: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LivePageVersion(Base):
    """An earlier body of a live page, kept when a republish replaced it.

    Its own table for the reason ``LivePage`` is: ``create_all`` makes it and
    no startup ``ALTER`` runs. ``n`` counts versions of one token from 1; the
    live row is the newest and is not here. It lives as long as its page: a
    revoke, an expiry, a withheld lane or an account deletion takes it too,
    and the hourly sweep drops any left without its page.
    """

    __publish_lane__ = "activity"
    __publish_purge__ = "repo"

    __tablename__ = "live_page_versions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    n: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    repo_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sha: Mapped[str] = mapped_column(String(64))
    body: Mapped[bytes] = mapped_column(LargeBinary)
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DaemonRepo(Base):
    """A repo served by a machine-scoped daemon, with repo-local readings."""

    __tablename__ = "daemon_repos"
    __table_args__ = (
        UniqueConstraint("daemon_id", "repo_id", name="uq_daemon_repo"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    daemon_id: Mapped[str] = mapped_column(ForeignKey("daemons.id"), index=True)
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id"), index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    agents_md_missing: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    kb_missing: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)


class ActivityRecord(Base):
    # Unlike the JSON snapshots above, activity is a row store.  The same
    # model-level marker lets publish_scope derive its purge coverage from the
    # canonical lane vocabulary without keeping a second table list.
    __publish_lane__ = "activity"
    __publish_purge__ = "repo"

    __tablename__ = "activity_records"
    __table_args__ = (
        UniqueConstraint(
            "repo_id", "token_id", "record_id",
            name="uq_activity_repo_token_record",
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id"), index=True)
    token_id: Mapped[str] = mapped_column(ForeignKey("tokens.id"), index=True)
    daemon_id: Mapped[str | None] = mapped_column(ForeignKey("daemons.id"), nullable=True, index=True)
    record_id: Mapped[str] = mapped_column(String(128), index=True)
    kind: Mapped[str] = mapped_column(String(32), default="run", index=True)
    source: Mapped[str] = mapped_column(String(32), default="")
    conversation_key: Mapped[str] = mapped_column(String(255), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    runner_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(32), default="")
    phase: Mapped[str] = mapped_column(String(64), default="")
    branch: Mapped[str] = mapped_column(String(255), default="")
    pr_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    defer_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    links_json: Mapped[str] = mapped_column(Text, default="{}")
    reported_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Event(Base):
    __tablename__ = "events"
    STATUS_QUEUED = "queued"
    STATUS_RESPONDED = "responded"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id"), index=True)
    runtime_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="dev")
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    reply_to: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default=STATUS_QUEUED)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    response_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    response_len: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # BigInteger, not Integer: response_ms is a wall-clock delta in
    # milliseconds since Event.created_at, and any event still open past
    # 2**31-1 ms (~24.855 days) overflowed a 32-bit column at commit time —
    # unhandled on postgres, and in the done path this landed *after*
    # forwarder(...) had already posted, so every daemon retry re-delivered
    # the same reply (#1377). See migrations.py::_migrate_events for the
    # existing-row backfill.
    response_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # sha256 of the last forwarded response body — the retry-dedupe handle
    # that lets a responded event keep forwarding continuation messages
    # while still ACKing an exact terminal-retry duplicate quietly.
    response_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # #61 — the daemon's conversation_key (the human-readable gate
    # fingerprint, e.g. ``telegram:-100123:``), reported on response POSTs.
    # Set once when first reported; never overwritten — git trailers remain
    # the source of truth, this column is a cache for the metadata index.
    conversation_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    # #525 — image-attachment *pointers* (JSON list of {file_id, filename,
    # kind[, file_size]}), never bytes: the server is a bounded mirror (#543
    # data minimization, #542 pointer-not-copy). A daemon streams the actual
    # bytes through GET /v1/daemons/events/{event_id}/attachments/{index}.
    # Cleared alongside ``body`` when the event closes or its body ages out.
    attachments_json: Mapped[str] = mapped_column(Text, default="[]")


class TelegramHold(Base):
    """Bounded inbound overflow awaiting a fresh inbox sequence."""

    __tablename__ = "telegram_holds"
    __table_args__ = (UniqueConstraint("account_id", "chat_id", "message_id"),)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    repo_id: Mapped[str] = mapped_column(String(64), index=True)
    chat_id: Mapped[str] = mapped_column(String(64))
    message_id: Mapped[int] = mapped_column(BigInteger)
    body: Mapped[str] = mapped_column(Text)
    reply_to: Mapped[str] = mapped_column(Text)
    attachments_json: Mapped[str] = mapped_column(Text)
    retry_at: Mapped[datetime] = mapped_column(DateTime)


class ChannelRoute(Base):
    __tablename__ = "channel_routes"
    __table_args__ = (UniqueConstraint("platform", "channel_id", "topic_id", name="uq_channel_route"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), default="telegram")
    channel_id: Mapped[str] = mapped_column(String(64), index=True)
    topic_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # #1457 — the chat's pairing is to the *account*; the repo is a routing
    # detail. NULL = account-level route: the target repo is resolved at
    # message time (`routers/webhooks.py::_route_target_repo` — explicit
    # `/repo` pin first, else the account's own activity decides). A
    # non-NULL value is a per-chat pin, set by `/repo owner/name` and
    # cleared by `/repo auto`. Legacy repo-scoped routes keep working
    # unchanged — a pin and a legacy binding are the same row.
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    # The platform's verified sender identity, captured when the route is
    # paired. Telegram stores ``from.id``; WhatsApp stores the sender's
    # E.164 number. A route with no principal authorizes nobody. This is a
    # string because the connector registry is not a Telegram schema.
    paired_principal_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Transitional Python spelling for pre-rename callers. One mapped
    # column remains the single source of truth.
    paired_user_id = synonym("paired_principal_id")
    # #1464 — a best-effort human label for the paired-chats surface: the
    # Telegram `@username` (falls back to the first name Telegram always
    # supplies) or the WhatsApp profile name, captured at the moment of
    # pairing. Rendering only — `paired_principal_id` above stays the sole
    # authorization principal; this column is never read by `_authorized`.
    # Nullable because it predates rows written before this column existed
    # and because a re-pair always refreshes it, so a stale display is only
    # ever "no display captured yet", never a wrong one left behind.
    paired_user_display: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The chat's own title, captured at pairing time, when the platform
    # supplies one (Telegram group/supergroup `chat.title`). A private
    # Telegram chat and every WhatsApp route carry no title concept at all
    # — `None` there means "not applicable", not "unknown"; nothing
    # re-fetches this later, so a chat later renamed keeps the name it had
    # when it paired.
    chat_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Read status where the platform has it (WhatsApp delivered/read status
    # webhooks; Telegram never — bots receive no read receipts at all). The
    # *last* read receipt for a message the relay sent on this thread —
    # `None` until the first one lands. Deliberately on the same thread
    # record: design-the-continuous-seat.md §Presence
    # names both as facets of the one "correspondent" picture, and this
    # route row is the only per-thread store the relay keeps.
    last_read_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GitHubInstallation(Base):
    __tablename__ = "github_installations"
    __table_args__ = (UniqueConstraint("installation_id", name="uq_github_installation"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    installation_id: Mapped[str] = mapped_column(String(64), index=True)
    target_login: Mapped[str] = mapped_column(String(255), default="", index=True)
    target_type: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GitHubInstalledRepo(Base):
    __tablename__ = "github_installed_repos"
    __table_args__ = (UniqueConstraint("github_installation_id", "repo_full_name", name="uq_github_installed_repo"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    github_installation_id: Mapped[str] = mapped_column(ForeignKey("github_installations.id"), index=True)
    repo_full_name: Mapped[str] = mapped_column(String(255), index=True)
    forge_repo_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)
    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    github_pushed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    github_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class TgPairCode(Base):
    __tablename__ = "tg_pair_codes"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    # #1457 — NULL = an account-level code: consuming it binds the chat to
    # the account with no repo pin (`ChannelRoute.repo_id` NULL). Minted by
    # the session-auth dashboard endpoint so a phone visitor with no repo
    # yet still gets a constructible `t.me/<bot>?start=<code>` deep link.
    repo_id: Mapped[str | None] = mapped_column(ForeignKey("repos.id"), nullable=True)
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    # #1464 — the principal display captured at redemption (mirrors
    # `ChannelRoute.paired_user_display` at the same instant), so the
    # session that minted this code can read back *who* redeemed it:
    # `GET /v1/dashboard/pair/{code}` polls this row. `None` until
    # consumed; stays `None` forever for a code that expires unused.
    redeemed_display: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # A loom's own pairing code, minted through `POST /v1/daemons/door`: on
    # redemption the webhook hands it to the daemon as the chat's first
    # message, so one tap binds the chat here and pairs the person there.
    relay_text: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PairRequest(Base):
    __tablename__ = "pair_requests"
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_CONSUMED = "consumed"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pair_code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    poll_secret_hash: Mapped[str] = mapped_column(String(64))
    # Proof that the account approving this pairing is the one that
    # *initiated* it. Minted beside the poll secret at `start_pair`,
    # returned only to the connecting daemon, and carried to the browser in
    # the approval URL's fragment — so the short, enumerable `pair_code` is
    # no longer a bearer capability for approval. Hashed at rest, like the
    # poll secret; `pairing.approve_core` is the only reader.
    #
    # `""` means "this row carries no proof" — a row written before this
    # column existed. Approval is **refused** in that case rather than
    # waved through: a pairing with no initiator proof is exactly the shape
    # the account-hijack used, and the pair TTL is 600s, so the whole cost
    # of failing closed is one re-run of `brnrd account connect` inside a
    # single deploy window.
    approve_secret_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    account_id: Mapped[str | None] = mapped_column(nullable=True)
    repo_id: Mapped[str | None] = mapped_column(nullable=True)
    minted_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the connecting daemon already knows about its own checkout
    # (repo_full_name / git_remote / branch / default_branch — see
    # `gates/cloud._repo_capabilities`), JSON-encoded, sent once on the
    # initial `POST /v1/accounts/pair` and read back by the browser approval
    # page. The web "enable a repository" click used to be the only thing
    # that could name which repo a new daemon belongs to; a daemon pairing
    # from a real checkout already knows — this carries that fact across the
    # handshake so the approval page can bind (and, if needed, create) the
    # right repo without a human picking it from a dropdown. `None` for any
    # pairing that predates this column or ran outside a git checkout.
    capabilities_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class ConfigChangeRequest(Base):
    """Loom-envelope Phase 2 — a daemon-proposed ``.brr/config`` key change,
    parked until the account owner approves it from a browser.

    Same device-flow shape as ``PairRequest`` above (mint -> approve-page
    click while logged in -> outcome observed), but daemon-initiated rather
    than account-initiated, and carrying a structured key/value instead of
    a repo binding. See ``kb/design-multi-workstream-concurrency.md``
    §"Named forks - round 2" for why this exists: the agent asking for more
    of a user-tunable ceiling than it currently has must never apply the
    change itself or accept a chat-typed approval - it has to ride the same
    auth boundary as everything else that touches account state.
    """

    __tablename__ = "config_change_requests"
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_EXPIRED = "expired"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    repo_id: Mapped[str] = mapped_column(ForeignKey("repos.id"), index=True)
    # The daemon's own local proposal id (``account.config_change_proposals_path``
    # filename stem) - the join key between this server-side row and the
    # local proposal file the daemon applies against on approval.
    proposal_id: Mapped[str] = mapped_column(String(96), index=True)
    config_key: Mapped[str] = mapped_column(String(128))
    current_value: Mapped[str] = mapped_column(String(256), default="")
    requested_value: Mapped[str] = mapped_column(String(256), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class RunnerWakeRequest(Base):
    """#328 spool-rack tap — "next wake on this Shell+Core, please".

    The inversion of ``ConfigChangeRequest``: browser-initiated (the account
    owner taps a rack row while logged in), daemon-consumed. Deliberately a
    *one-shot* request — the next dispatched wake runs on the requested
    profile and the request is spent; a durable default change stays on the
    conversational config-change path. No approve step: the tapper is the
    account owner approving their own ask, and a second confirm would be
    ceremony (thread decision, 2026-07-11).

    *Notice* rides the existing catalog publish tick: the daemon's
    ``PUT /v1/daemons/runners`` response carries the account's pending
    request, so a tap reaches the daemon within a tick with no new polling
    loop — the same piggyback economics as the config-approval flow riding
    the inbox long-poll.

    *Deciding* does not (#733). The daemon mirrors only the fact that a tap
    exists and calls ``POST /v1/daemons/runners/wake-request/claim`` at
    dispatch; ``wake_requests.claim`` runs the whole guard ladder and moves
    this row to its final status in that one transaction. There is no ack,
    because the daemon never forms an opinion to acknowledge — it used to,
    and its 900s mirror horizon quietly outranked the 24h ``expires_at``
    below that the dashboard chip was truthfully reporting. Cancelable (chip
    tap) until a wake claims it; cancellation propagates within one tick.
    """

    __tablename__ = "runner_wake_requests"
    STATUS_PENDING = "pending"
    STATUS_CONSUMED = "consumed"
    STATUS_CANCELED = "canceled"
    STATUS_EXPIRED = "expired"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # Profile name as published in the rack (`RunnerProfileIn.name`).
    profile: Mapped[str] = mapped_column(String(64))
    repo_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    environment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    # #1492 (starved-tap half): how many times the "parked after this event
    # existed" rung has refused this row. `wake_requests.claim` bounds the
    # starvation on this counter — a re-queued event can otherwise survive in
    # the dispatch queue long enough to refuse the same tap indefinitely.
    parked_after_refusals: Mapped[int] = mapped_column(Integer, default=0)
    # The most recent reason a still-pending row was refused, so the person
    # who parked the tap has something to read besides silence (#1492's
    # "make the deferral visible" ask). Meaningful only while STATUS_PENDING;
    # a decided row's reason is carried in the claim/cancel response instead.
    blocked_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class RunStopRequest(Base):
    """#476 wyrd §3 — "stop that run", parked by the account owner.

    Same browser-initiated / daemon-consumed inversion as
    ``RunnerWakeRequest`` above, and for the same structural reason: a
    browser cannot reach into a daemon's process table, so the tap becomes a
    row the daemon picks up on its next sync tick. Delivery rides the
    live-runs publish (``PUT /v1/daemons/live-runs``) rather than the
    catalog publish — that is already the tick on which the daemon tells the
    server which runs are burning, so it is the tick on which the server can
    answer "stop this one".

    Unlike a wake request these are *per run*, not one-per-account: two runs
    can burn at once and both may deserve stopping. A second tap on a run
    that already has a pending request is idempotent (the existing row is
    returned) rather than superseding — there is nothing to supersede, the
    intent is identical.

    No ``canceled`` status: a stop is not undoable once the daemon consumes
    it, and a cancel window measured in one sync tick would be a lie the UI
    had to keep. The confirmation lives in the client gesture instead.
    """

    __tablename__ = "run_stop_requests"
    STATUS_PENDING = "pending"
    STATUS_CONSUMED = "consumed"
    STATUS_EXPIRED = "expired"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # The daemon-side run id (`Run.id`) or the spawn event id — whichever
    # handle the live-runs entry carried. `daemon.py::_find_run_control`
    # resolves either.
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class RunReleaseRequest(Base):
    """the-parked-seat-has-two-buttons — "release that held seat", parked by
    the account owner.

    Close sibling of ``RunStopRequest`` above, aimed at a *parked* seat
    instead of a burning one: a held run has no process for the daemon to
    kill, only a ``Run.meta["resource_hold"]`` record to mark released. Same
    per-run, idempotent-on-a-second-tap, no-``canceled`` shape — see that
    class's docstring for the reasoning, which applies unchanged here.

    Delivery rides the same ``PUT /v1/daemons/live-runs`` tick as a stop —
    the endpoint that already reports which runs (now including held ones)
    exist to be acted on.
    """

    __tablename__ = "run_release_requests"
    STATUS_PENDING = "pending"
    STATUS_CONSUMED = "consumed"
    STATUS_EXPIRED = "expired"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class RunRespawnRequest(Base):
    """the-parked-seat-has-two-buttons — "respawn this held seat on another
    core", parked by the account owner.

    Same shape as ``RunReleaseRequest`` with one addition: the runner the
    user picked (``shell``/``core``, both optional — an empty pair asks the
    daemon to respawn on its current runner). Consumption releases the hold
    the same way a release does, but mints a fresh event for the same
    conversation instead of ending it (``daemon.py::_apply_run_respawn``).
    """

    __tablename__ = "run_respawn_requests"
    STATUS_PENDING = "pending"
    STATUS_CONSUMED = "consumed"
    STATUS_EXPIRED = "expired"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    shell: Mapped[str] = mapped_column(String(64), default="")
    core: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default=STATUS_PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Subscription(Base):
    """#53 — local mirror of the account's Stripe subscription.

    One row per Stripe subscription id; at most one non-canceled row per
    account in practice. ``cohort`` pins which price pair the subscriber
    signed up on (supporter vs public) — grandfathering is Stripe-native
    (existing subscriptions keep their ``Price``), this column just makes
    the cohort countable without a Stripe API call.
    """

    __tablename__ = "subscriptions"
    STATUS_ACTIVE = "active"
    STATUS_PAST_DUE = "past_due"
    STATUS_CANCELED = "canceled"
    COHORT_SUPPORTER = "supporter"
    COHORT_PUBLIC = "public"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    stripe_subscription_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    stripe_price_id: Mapped[str] = mapped_column(String(64), default="")
    cohort: Mapped[str] = mapped_column(String(16), default=COHORT_SUPPORTER)
    cadence: Mapped[str] = mapped_column(String(16), default="monthly")  # monthly | annual
    status: Mapped[str] = mapped_column(String(16), default=STATUS_ACTIVE, index=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class CreditBucket(Base):
    """#53/#54 — one wallet grant/purchase, drained in place.

    The bucketed-ledger contract from kb design-billing.md §"Credit buckets
    and expiry policy": append-only rows, ``remaining_credits`` drained by
    debits (#54's machinery), ``stripe_ref`` carries the idempotency key —
    ``payment_intent`` id for purchases, invoice id for subscriber grants.
    """

    __tablename__ = "credit_buckets"
    SOURCE_FREE_SIGNUP_BONUS = "free_signup_bonus"
    SOURCE_SUBSCRIBER_MONTHLY = "subscriber_monthly"
    SOURCE_PURCHASED = "purchased"
    SOURCE_PROMOTIONAL = "promotional"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    granted_credits: Mapped[int] = mapped_column(Integer)
    remaining_credits: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stripe_ref: Mapped[str | None] = mapped_column(String(96), nullable=True, unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class BillingLedgerEntry(Base):
    """#53 — append-only billing audit ledger (kb design-billing.md §"Audit
    log entries"). ``credits_delta`` is signed; pure-audit ops carry 0."""

    __tablename__ = "billing_ledger"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    op: Mapped[str] = mapped_column(String(64), index=True)
    credits_delta: Mapped[int] = mapped_column(Integer, default=0)
    bucket_id: Mapped[str | None] = mapped_column(ForeignKey("credit_buckets.id"), nullable=True)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class StripeEvent(Base):
    """#53 — processed Stripe webhook event ids (idempotency guard)."""

    __tablename__ = "stripe_events"
    stripe_event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), default="")
    processed_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
