"""Request / response bodies for the brnrd API."""

from __future__ import annotations

import re
from datetime import datetime
from types import UnionType
from typing import Any, ClassVar, Literal, Union, get_args, get_origin

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class RepoCreate(BaseModel):
    repo_full_name: str = Field(min_length=1, max_length=255)
    forge: str = Field(default="github", min_length=1, max_length=32)
    forge_repo_id: str | None = Field(default=None, max_length=64)
    default_branch: str | None = Field(default=None, max_length=255)
    # Explicit publish-scope consent, same vocabulary as the browser connect
    # flow (`publish_scope.normalize_publish_layers`, which 422s on a typo).
    # Omitting it is not a way to get the permissive state: absent records the
    # explicit opt-out sentinel `publish_scope.OFF`, never NULL. An API-key
    # client that wants mirroring has to say which lanes, in as many words.
    publish_layers: str | None = Field(default=None, max_length=255)


class RepoOut(BaseModel):
    repo_id: str
    forge: str
    repo_full_name: str
    repo_owner: str
    repo_name: str
    forge_repo_id: str | None = None
    default_branch: str | None = None
    created_at: datetime
    # Surfaced so an API-key client can see what it consented to — and see a
    # `null` (legacy row, publishing paused) instead of having to infer it.
    publish_layers: str | None = None


class PairStartRequest(BaseModel):
    """What the connecting daemon already knows about its own checkout.

    Sent once, unauthenticated (there's no token yet — pairing is how one
    gets minted), on the initial `POST /v1/accounts/pair`. Every field is
    optional and best-effort: a daemon run outside a git checkout, or an
    older CLI that predates this, sends none of it, and the handshake falls
    back to the pre-existing pick-from-a-list approval flow unchanged.
    """

    repo_full_name: str = ""
    git_remote: str = ""
    branch: str = ""
    default_branch: str = ""
    # "github" (the historical implicit default) or "local" — a checkout
    # with no forge behind it, `owner/name` synthesized client-side from the
    # folder (`gates.cloud.local_repo_identity`). Never trusted alone: it
    # only ever labels a `repo_full_name` sent in the same payload.
    forge: str = ""
    # The requesting computer as it names itself, shown beside the code on
    # the approve page so a link someone else sent reads as someone else's
    # computer. Self-reported, so a hint, never proof.
    hostname: str = ""
    os_user: str = ""
    # "loom" when a loom pairs its self repo: the person approves a
    # computer, and the repo is the loom's storage, never shown or picked.
    # Display-only, like `forge`.
    kind: str = ""
    device_label: str = ""
    # A loom's terminal asked to show its board on brnrd.dev: the approve
    # page's board box starts ticked. The yes is the signed-in click.
    board: bool = False


class PairStarted(BaseModel):
    pair_code: str
    pair_url: str
    poll_secret: str
    # The human-entered device code, returned under the compatibility name
    # existing API clients already present back at approve.
    approve_secret: str
    expires_at: datetime


class TelegramPairStarted(BaseModel):
    pair_code: str
    instructions: str
    deep_link: str | None = None
    # brr/every-door-on-the-page: the caller needs this to render a visible
    # countdown and know when a remint is due — `settings.messenger_pair_ttl_s`
    # from the moment of mint (or of the still-active row this response
    # reused, `_active_telegram_pair`), never recomputed client-side.
    expires_at: datetime


class MessengerPairStarted(BaseModel):
    """`POST /v1/dashboard/pair`'s response — the registry-generalized
    twin of `TelegramPairStarted` above, carrying which platform it minted
    for since the endpoint itself is no longer platform-specific. The
    request body has no schema of its own: `dashboard_pair_api` parses
    `{"platform": str}` by hand (`await request.json()`), matching this
    router's own established convention for POST bodies
    (`dashboard_runners_wake_request` does the same) rather than
    `pairing.py`'s pydantic-`Body` one."""

    pair_code: str
    instructions: str
    deep_link: str | None = None
    platform: str
    expires_at: datetime


class PairStatus(BaseModel):
    status: str
    account_id: str | None = None
    repo_id: str | None = None
    daemon_token: str | None = None
    telegram_pair: TelegramPairStarted | None = None


class ConfigChangeRequestCreate(BaseModel):
    """Daemon-initiated loom-envelope Phase 2 proposal (`POST /v1/daemons/config-requests`).

    ``proposal_id`` is the daemon's own local proposal filename stem — the
    join key `decide_core` writes back into the account dispatch channel so
    the daemon's existing approve/reject reply convention (CS6's
    runner-policy pattern) resolves it without a new lookup mechanism.
    """

    proposal_id: str = Field(min_length=1, max_length=96)
    config_key: str = Field(min_length=1, max_length=128)
    current_value: str = ""
    requested_value: str = Field(min_length=1, max_length=256)
    reason: str = ""


class ConfigChangeRequestOut(BaseModel):
    request_id: str
    status: str
    approve_url: str | None = None


class DaemonRegister(BaseModel):
    daemon_name: str = Field(min_length=1, max_length=128)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    repos: list[str] | None = None


class DaemonRegistered(BaseModel):
    daemon_id: str
    repo_id: str | None = None


class DaemonDoorStart(BaseModel):
    # The loom's own pairing code (`setup_channel.pairing_code`: `K7Q-M9X`;
    # 8 hex digits from a loom older than that).
    # None: bind the chat to the account (`GET /v1/daemons/chats` reads it back).
    code: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{8}|[A-HJKMNP-Z2-9]{3}-[A-HJKMNP-Z2-9]{3})$")


class DaemonDoor(BaseModel):
    """Where a person opens the shared bot to pair with this daemon's loom:
    the shape a connector's `door` prints."""
    name: str
    link: str
    # The same code texted alone to brnrd's WhatsApp number binds too
    # (`webhooks`' WhatsApp redeem); None where this deployment has none.
    whatsapp: str | None = None


class DaemonChat(BaseModel):
    """One chat bound to the account: where to write (``platform``,
    ``chat_id``, ``topic_id``) and who it is (the verified sender)."""
    id: str
    platform: str
    chat_id: str
    topic_id: str | None = None
    principal_id: str
    principal_display: str | None = None
    chat_title: str | None = None
    paired_at: datetime


class DaemonChats(BaseModel):
    chats: list[DaemonChat]
    # The account's own brnrd.dev chat: the composer stamps its letters with
    # this login (`enqueue_loom_letter`), and only this account's session can
    # write them, so the loom enrols it as the approving person's.
    login: str | None = None
    # Where the person opens each shared chat with no code, by platform
    # (`https://t.me/<bot>`, `https://wa.me/<digits>`): setup's last step
    # links every chat it enabled.
    links: dict[str, str] = {}


class DaemonWhoami(BaseModel):
    """The identity a daemon token resolves to — nothing more.

    Exists so a credential can be *checked* without being *spent*. Every other
    authenticated daemon read has a side effect: `/inbox` advances a cursor and
    touches `last_seen`, an attachment fetch needs an event that may not exist.
    A resident that wanted to know whether its own token still worked therefore
    had no read-only way to ask, and kept the answer in a note instead — which
    is the rot `brr.lane_liveness` exists to end (`w-71`).

    Carries only what the caller already holds: the account and repo its own
    token names. Never the token, never a count, never anything a probe could
    be tempted to poll for its content rather than its status code.
    """

    account_id: str
    repo_id: str | None = None
    kind: str = "daemon"


class PublishingCredential(BaseModel):
    token: str
    expires_at: datetime
    login: str


class PublishingCredentialRequest(BaseModel):
    repo_full_name: str


class EventOut(BaseModel):
    event_id: str
    seq: int
    source: str
    repo_label: str | None = None
    body: str | None
    reply_to: dict[str, Any] = Field(default_factory=dict)
    # #525 — image-attachment pointers ({file_id, filename, kind[, file_size]});
    # the daemon fetches bytes through the attachment proxy at ingestion time.
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class ServerBuildOut(BaseModel):
    """``version_info.build_info()``, straight through — never fabricated."""

    commit: str | None = None
    built_at: str | None = None
    started_at: str | None = None


class ServerGithubOut(BaseModel):
    """Effective GitHub-trigger config off ``settings`` — booleans for secrets.

    A leaked webhook secret or bot token is not a fingerprint, so those two
    fields never carry the value, only whether one is configured. Everything
    else here is already visible to anyone who reads an issue the bot
    commented on.

    ``app_id_set`` / ``app_key_set`` are the *publishing* credential, added
    2026-07-31 after a whole night was spent inferring them. This surface
    answered "what GitHub config is prod running" with the webhook secret and
    the fallback bot PAT — and stayed silent about the App identity, which is
    the only credential a managed runner can push with. Prod read
    ``webhook secret set · bot token set`` while
    ``POST /v1/daemons/publishing-credential`` had been 500ing for six hours.
    Booleans, same policy as the two above: the id is not a secret but pairing
    it with the key here keeps one clause answering one question.
    """

    bot_login: str
    app_slug: str
    trigger_label: str
    trigger_aliases: list[str]
    webhook_secret_set: bool
    bot_token_set: bool
    app_id_set: bool = False
    app_key_set: bool = False


class ServerFingerprint(BaseModel):
    """What prod is actually running — carried on the channel the daemon
    already polls (``GET /v1/daemons/inbox``) so the wake can answer "is my
    merge live?" without a new request (2026-07-30 incident)."""

    build: ServerBuildOut
    github: ServerGithubOut


class InboxResponse(BaseModel):
    events: list[EventOut]
    cursor: int
    # Optional: older daemons ignore an unknown key; a daemon that reads it
    # persists it locally (`brr.gates.cloud`) for the wake to render.
    server: ServerFingerprint | None = None


class ResponsePost(BaseModel):
    event_id: str
    body_markdown: str
    status: str = "done"
    # #61 — the daemon's conversation_key; optional so pre-#61 daemons that
    # omit it keep working unchanged.
    conversation_id: str | None = Field(default=None, max_length=255)


class ResponseAck(BaseModel):
    event_id: str
    forwarded: bool
    message_id: str | None = None


class CardPost(BaseModel):
    event_id: str
    text: str
    message_id: int | str | None = None


class CardAck(BaseModel):
    event_id: str
    message_id: int | str | None = None


class MessagePost(BaseModel):
    """Fresh send to a known account chat, without answering an event.

    Omit ``chat_id`` to use the most recently active chat on ``platform``.
    """

    body_markdown: str = Field(min_length=1)
    platform: str = Field(default="telegram", min_length=1, max_length=32)
    chat_id: str | int | None = None


class MessageAck(BaseModel):
    platform: str
    message_id: str


class ActivityRecordIn(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    kind: str = Field(default="run", min_length=1, max_length=32)
    source: str = Field(default="", max_length=32)
    conversation_key: str = Field(default="", max_length=255)
    summary: str = ""
    runner: dict[str, Any] = Field(default_factory=dict)
    status: str = Field(default="", max_length=32)
    phase: str = Field(default="", max_length=64)
    branch: str = Field(default="", max_length=255)
    pr_number: str | int | None = None
    started_at: datetime | None = None
    updated_at: datetime | None = None
    scheduled_for: datetime | None = None
    defer_until: datetime | None = None
    links: dict[str, Any] = Field(default_factory=dict)


class ActivityReport(BaseModel):
    # Abuse ceiling (limits.py family): a snapshot is a full replacement of
    # this daemon's live activity — 1000 rows is far beyond any real daemon
    # and bounds a runaway publisher. 422s with the field named, not silent.
    records: list[ActivityRecordIn] = Field(default_factory=list, max_length=1000)


class ActivityRecordOut(ActivityRecordIn):
    repo_id: str
    reported_at: datetime


class ActivityList(BaseModel):
    activity: list[ActivityRecordOut]


class SurfaceFileIn(BaseModel):
    """One discovered Markdown page in the unified corpus, home-relative.

    ``path`` is relative to the brnrd home (``surface/index.md``,
    ``knowledge/repos/<slug>/foo.md``) so cross-layer links resolve. ``layer``
    places it in the authored surface, the knowledge base, or the durable run
    nodes; ``truncated`` marks a mirror capped for payload size (the file
    still appears in the listing — see the cloud gate's corpus publisher).
    ``committed_at`` is the file's last git commit time in the daemon's own
    surface repo (uncommitted ⇒ its mtime), stamped by the publisher so the
    hosted asks reader can order by real touch time the same way the disk
    door (``brr.asks.list_asks``) already does (design-the-ask.md §Done,
    reopened, linked — "the hosted order needs the publisher to stamp each
    surface file's last commit time").
    """

    path: str = Field(min_length=1, max_length=512)
    markdown: str = Field(default="", max_length=300_000)
    layer: str = Field(default="authored", max_length=32)
    truncated: bool = False
    committed_at: str | None = Field(default=None, max_length=40)


class RepoBaseIn(BaseModel):
    """Forge and knowledge URLs, keyed by repo label in the surface report."""

    # Filled from the map key before the shared per-repo consent filter.
    repo_label: str = Field(default="", max_length=256, exclude=True)
    forge: str | None = Field(default=None, max_length=512)
    forge_kind: str | None = Field(default=None, max_length=32)
    kb: str | None = Field(default=None, max_length=512)


class SurfaceReport(BaseModel):
    """The complete corpus (surface + knowledge + runs) from one daemon."""

    files: list[SurfaceFileIn] = Field(default_factory=list, max_length=4000)
    bases: dict[str, RepoBaseIn] = Field(default_factory=dict, max_length=500)


class SurfaceOut(SurfaceReport):
    surface_updated_at: datetime | None = None


class QuotaWindowIn(BaseModel):
    """One quota bucket (``5h window`` / ``weekly``) for a shell."""

    label: str = Field(min_length=1, max_length=40)
    used: float | None = None
    limit: float | None = None
    percent: float | None = None
    reset: str | None = None
    # Machine-parseable reset instant (unix epoch seconds) alongside the
    # display-text `reset` above — added for the window-track visual's
    # time-remaining axis (2026-07-06, kb/design-dashboard-live-surface.md
    # "Shipped" gap this closes). Without a declared field here, pydantic's
    # default extra="ignore" would silently drop it from `model_dump()`.
    resets_at: float | None = None


class QuotaCreditsIn(BaseModel):
    """Shell credit evidence: account credit balance plus proven per-run spend.

    Claude's interactive ``/usage`` panel can expose usage credits (amount
    spent / cap / reset). Claude's headless result JSON separately reports
    ``total_cost_usd`` for a completed run; that becomes a real charge once a
    subscription window is exhausted and the account falls through to metered
    credits. See ``src/brr/gates/cloud.py::_claude_credits_block``.
    """

    total_cost_usd: float | None = None
    summary: str | None = None
    updated_at: str | None = None
    enabled: bool | None = None
    used_percentage: float | None = None
    remaining_percentage: float | None = None
    spent_amount: float | None = None
    limit_amount: float | None = None
    currency: str | None = None
    reset: str | None = None
    resets_at: float | None = None
    run_spend_summary: str | None = None


class QuotaShellIn(BaseModel):
    shell: str = Field(min_length=1, max_length=32)
    status: str = Field(default="unknown", max_length=32)
    windows: list[QuotaWindowIn] = Field(default_factory=list)
    # The underlying scrape's own capture time (ISO-8601), distinct from
    # when the daemon last PUT this payload — a cached Claude ``/usage``
    # scrape only refreshes while a run is active, so it can be hours older
    # than the publish itself. Without this, staleness can only be measured
    # against the daemon's publish cadence, which is always "fresh" — the
    # reported "lying Claude usage panel" bug, 2026-07-07.
    updated_at: str | None = None
    credits: QuotaCreditsIn | None = None


class GateHealthIn(BaseModel):
    gate: str = Field(min_length=1, max_length=32)
    last_poll_ok: str | None = None
    age_seconds: int | None = Field(default=None, ge=0)
    last_error: str | None = None
    status: Literal["ok", "degraded", "never"]


class QuotaReport(BaseModel):
    """Runner-quota snapshot a daemon pushes for itself (#237).

    Replaces this daemon token's whole quota list, same last-write-wins
    shape as the Activity/Surface mirrors (`ActivityReport`/`SurfaceReport`) —
    see `src/brr/gates/cloud.py::_quota_snapshot` for the daemon-side
    collector this feeds from.
    """

    shells: list[QuotaShellIn] = Field(default_factory=list)
    gates: list[GateHealthIn] = Field(default_factory=list)
    # #1268: this daemon's own boot-kernel measurement for the repo it's
    # paired to (`bootscore.BootHost.agents_md_missing`/`.kb_missing`,
    # #1261) — piggybacked on this same tick, not a new endpoint. `None`
    # (the default) is what an older daemon build's payload looks like: the
    # field is simply absent, same as a pre-#360 payload had no `gates`.
    repo_agents_md_missing: bool | None = None
    repo_kb_missing: bool | None = None
    repo_states: list["RepoStateIn"] | None = None


class RepoStateIn(BaseModel):
    repo_full_name: str
    agents_md_missing: bool
    kb_missing: bool


class QuotaOut(BaseModel):
    shells: list[QuotaShellIn]
    gates: list[GateHealthIn] = Field(default_factory=list)
    repo_agents_md_missing: bool | None = None
    repo_kb_missing: bool | None = None
    quota_updated_at: datetime | None = None


class NewsItemIn(BaseModel):
    """One item from `brr.news_lane.NewsItem`, wire shape for `PUT /v1/daemons/news`.

    Field-for-field mirror of the dataclass the daemon collects locally —
    this endpoint's whole job is to make that fact reach a machine the
    daemon isn't running on, not to reshape it.
    """

    kind: str = Field(min_length=1, max_length=64)
    subject: str = Field(min_length=1, max_length=128)
    prior: str | None = Field(default=None, max_length=128)
    current: str = Field(min_length=1, max_length=128)
    observed_at: float
    source: str = Field(default="", max_length=512)
    expires_at: str | None = Field(default=None, max_length=64)


class NewsReport(BaseModel):
    """The news lane's own publish payload — see `brr.news_lane.collect`.

    Replaces this daemon's whole news snapshot, same last-write-wins shape
    as `QuotaReport`: the dashboard renders exactly what the most recent
    tick observed to be true, never an accumulation this endpoint would
    otherwise have to dedupe itself.
    """

    items: list[NewsItemIn] = Field(default_factory=list)


class NewsOut(BaseModel):
    items: list[NewsItemIn] = Field(default_factory=list)
    news_updated_at: datetime | None = None


class LoomPresenceLetter(BaseModel):
    """One letter the resident row says this seat has read, and how it was filed."""

    model_config = {"extra": "allow"}

    id: str
    filed: Literal["wish", "chatter", "open"]
    wish: str | None = None
    state: str | None = None


class LoomPresenceIn(BaseModel):
    """The inbox seat on snapshot v1. Extra keys stay: the put stores the blob, not this dump.

    ``doing`` is ``plan`` when ``now`` is the plan's next wish line and ``moved`` when it is the
    wish the seat moved last. It is a plain string here: the loom and this server deploy at
    different times, and a word this model has not met must not refuse the whole snapshot (a
    ``Literal["plan"]`` did, 2026-12-01, and the board went stale). ``wait`` is the
    sentence the row shows, and it says the next message only when nothing else will wake the seat.
    ``pace`` is not here: it rides on the fuel row of the seated shell.
    """

    model_config = {"extra": "allow"}

    strand: str | None = None
    thread: str | None = None
    state: str | None = None
    since: str | None = None
    now: str | None = None
    doing: str | None = None
    step: str | None = None
    owed: int | None = None
    body: str | None = None
    last_body: str | None = None
    shell: str | None = None
    letters: list[LoomPresenceLetter] = Field(default_factory=list)
    letters_more: int | None = None
    wait: str | None = None
    starting: str | None = None


class LoomFuelGaugeIn(BaseModel):
    model_config = {"extra": "allow"}

    window: str
    left_pct: float
    resets_at: str | None = None


class LoomFuelIn(BaseModel):
    """One engine's fuel. ``read_at`` is when the reading was taken. ``pace`` is the short-window sentence."""

    model_config = {"extra": "allow"}

    shell: str
    state: str | None = None
    gauges: list[LoomFuelGaugeIn] = Field(default_factory=list)
    read_at: str | None = None
    pace: str | None = None
    error: str | None = None
    initiative_share: int | None = None


class LoomOut(BaseModel):
    loom_updated_at: datetime


class LoomLetterPost(BaseModel):
    """The board's composer: one letter to a loom thread, via the relay inbox."""

    thread: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    text: str = Field(default="", max_length=20_000)
    body: str | None = Field(default=None, pattern=r"^[a-z0-9._-]+/[A-Za-z0-9._-]+$", max_length=128)
    # Tokens ``POST /v1/loom/files`` answered: the letter's files, in the order picked.
    files: list[str] = Field(default_factory=list, max_length=10)
    # The board's verdict on a delivered wish; the text is the person's word.
    wish: str | None = Field(default=None, pattern=r"^w-[A-Za-z0-9]{1,32}$")
    verdict: Literal["agree", "correct"] | None = None
    delivery_id: str | None = Field(default=None, pattern=r"^wish\.result:[A-Za-z0-9_.:-]{1,128}$")
    desk: dict | None = None
    from_draft: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    pressed_at: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$", max_length=24)
    # Held send, aside: the loom opens a small thread of its own for it, never the inbox (brr aside.py).
    aside: bool = False
    # The ledger id of the letter this one answers: the loom binds it as a chat's reply (connector.reply_for_letter).
    # The cloud holds no ledger, so an id naming no letter lands unbound at the loom rather than refused here.
    re: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.:/%#-]{1,200}$")
    ask_action: Literal["your-call", "later", "reopen", "done", "decline"] | None = None
    ask_request: str | None = None

    @field_validator("files")
    @classmethod
    def _files_are_tokens(cls, value: list[str]) -> list[str]:
        if not all(isinstance(t, str) and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", t) for t in value):
            raise ValueError("files are upload tokens")
        return value

    @model_validator(mode="after")
    def _verdict_names_its_wish(self) -> "LoomLetterPost":
        from brr.loom.runtime.drafts import desk_fields
        desk_fields(self.desk)
        if not self.text.strip() and not self.files:
            raise ValueError("text must not be blank")
        if self.files and self.ask_action:
            # The loopback board's own rule (board.Parts.send): one rule on both boards.
            raise ValueError("an answer to an ask carries no file")
        from brr.loom.runtime.ask_actions import action_message_id
        if action_message_id(self.wish, self.ask_action, self.ask_request, verdict=self.verdict,
                             aside=self.aside, from_draft=self.from_draft, delivery_id=self.delivery_id):
            return self
        if self.verdict is not None and self.wish is None:
            raise ValueError("wish and verdict come together")
        if self.aside and self.wish:
            raise ValueError("an aside is a new letter, not a verdict")
        if self.delivery_id and not self.verdict:
            raise ValueError("a delivery id needs a verdict")
        return self


class RunnerAuthErrorIn(BaseModel):
    """#1867: the auth mark on a core, as the daemon reports it — the row
    stays tappable, the ledger line says `auth failed <since> · sign in`."""

    since: str | None = Field(default=None, max_length=64)
    seen_on: str | None = Field(default=None, max_length=64)
    probe: str | None = Field(default=None, max_length=255)
    hint: str | None = Field(default=None, max_length=255)


class RunnerProfileIn(BaseModel):
    """One selectable Shell+Core profile from a daemon's local catalog (#328).

    Mirrors `src/brr/runner.py::_catalog_record` — the same projection the
    Run Context Bundle's "Runner catalog" block injects into every wake.
    ``class`` is the wire name for the cost class (economy/balanced/strong);
    pydantic can't use the keyword, hence the alias.
    """

    name: str = Field(min_length=1, max_length=64)
    shell: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    provider: str | None = Field(default=None, max_length=64)
    owner: str | None = Field(default=None, max_length=32)
    cost_class: str | None = Field(default=None, max_length=32, alias="class")
    cost_rank: int | None = None
    quota_source: str | None = Field(default=None, max_length=64)
    capability_score: float | None = None
    capability_source: str | None = Field(default=None, max_length=255)
    capability_freshness: str | None = Field(default=None, max_length=64)
    generated_core: bool | None = None
    availability: str | None = Field(default=None, max_length=32)
    available: bool | None = None
    on_path: bool | None = None
    stale: bool | None = None
    pin: str | None = Field(default=None, max_length=128)
    selected: bool | None = None
    # The rows below are what the daemon has learned to *say* about a core
    # since this schema was cut, and what the shared frontend reads
    # (`src/frontend/src/lib/runners.ts`). Pydantic drops unknown keys on
    # the way into `runners_json`, so until they were named here the hosted
    # dashboard rendered #1867's locked-shell state, #1868's observed core
    # id and #1876's vendor display name as if none had shipped — the
    # local dashboard showed them, the hosted one could not (2026-09-09,
    # THE SCHEMA THAT DROPPED THE NEWS: "the cores selector is still not
    # what we discussed"). A field the frontend reads is a field this
    # schema must carry; add both or neither.
    shell_version: str | None = Field(default=None, max_length=64)
    display_name: str | None = Field(default=None, max_length=128)
    observed_model: str | None = Field(default=None, max_length=128)
    observed_at: str | None = Field(default=None, max_length=64)
    alias_tracked: bool | None = None
    freshness_date: str | None = Field(default=None, max_length=64)
    freshness_source: str | None = Field(default=None, max_length=64)
    # Codex feed truth is separate from shell invocability: a grace-retained
    # row can still resolve while its vendor listing is only last-known.
    feed_state: str | None = Field(default=None, max_length=32)
    feed_last_seen_at: str | None = Field(default=None, max_length=64)
    feed_age_seconds: int | None = None
    auth_error: RunnerAuthErrorIn | None = None
    retired: bool | None = None
    retirement_at: str | None = Field(default=None, max_length=64)
    successor: str | None = Field(default=None, max_length=64)
    migration_markdown: str | None = Field(default=None, max_length=4000)

    model_config = {"populate_by_name": True}


class EnvironmentOptionIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    available: bool = True
    reason: str | None = Field(default=None, max_length=255)


class RunnerStickyIn(BaseModel):
    """#932's conversation-sticky, mirrored so the rack can render it.

    A claimed tap binds its profile to the claiming conversation until it is
    changed or released; deployments can opt back into #932's TTL
    (daemon-owned, `src/brr/wake_request.py`). Until this rode the runners
    lane the record decided every wake in the bound thread while the rack
    kept showing the config pin as `selected` — the 2026-08-08 "the core tap
    is lying" defect. ``persistent`` names the regime; when false,
    ``expires_at`` is computed daemon-side from the same TTL dispatch honours,
    so the dashboard's timer and dispatch agree.
    """

    profile: str = Field(min_length=1, max_length=64)
    persistent: bool = False
    claimed_at: datetime | None = None
    expires_at: datetime | None = None
    correspondent_key: str | None = Field(default=None, max_length=255)
    conversation_key: str | None = Field(default=None, max_length=255)
    request_id: str | None = Field(default=None, max_length=64)


class DaemonConfigEntry(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    value: str | int | float | bool
    source: str = Field(min_length=1, max_length=64)


class RunnersReport(BaseModel):
    """Runner-catalog snapshot a daemon pushes for itself (#328 spool rack).

    Same last-write-wins mirror shape as `QuotaReport`; see
    `src/brr/gates/cloud.py::_runners_snapshot` for the daemon-side collector.
    ``default`` names the profile `resolve_runner` would pick for the next
    default wake (the config pin, or the cost-aware choice when unpinned).
    """

    profiles: list[RunnerProfileIn] = Field(default_factory=list)
    default: str | None = Field(default=None, max_length=64)
    environment_default: str | None = Field(default=None, max_length=32)
    environments: list[EnvironmentOptionIn] = Field(default_factory=list)
    # #932: the live conversation-sticky, or None when none is in force.
    sticky: RunnerStickyIn | None = None
    config: list[DaemonConfigEntry] = Field(default_factory=list)
    # No `consumed_wake_request_ids` here any more (#733). Retiring a tap was
    # a piggybacked *ack* — the daemon deciding locally that a row was spent
    # and telling the server one publish tick later. The claim endpoint
    # decides and retires in the same transaction, so there is nothing left
    # to acknowledge. An older daemon still sending the field is ignored, and
    # correctly so: its opinion was never the one that mattered.


class RunnerWakeRequestOut(BaseModel):
    """A spool-rack tap (#328): "next wake on this profile"."""

    request_id: str
    profile: str
    repo_label: str | None = None
    environment: str | None = None
    requested_at: datetime | None = None
    status: str
    # #1492: why a still-pending row keeps losing the race, if it has lost at
    # least once. None on a fresh tap and on any decided row.
    blocked_reason: str | None = None


class WakeRequestClaim(BaseModel):
    """A dispatching daemon asking the server to decide a tap's fate (#733).

    Sent at most once per dispatched wake, and only when the daemon's
    presence-bit mirror says a tap exists at all — so the common dispatch,
    and every local-only account, sends this never. Everything the server
    needs to run the whole guard ladder is here: which tap, which wake, what
    woke it, and when that wake's event came into being.
    """

    request_id: str = Field(max_length=64)
    event_id: str | None = Field(default=None, max_length=128)
    source: str | None = Field(default=None, max_length=64)
    event_created: datetime | None = None
    # The daemon's own clock at claim time. Sent so the parked-after-the-event
    # rung can compare two *durations* — how old the tap is by the server's
    # clock against how old the event is by the daemon's — instead of two
    # absolute stamps taken from different machines. Absolute comparison was
    # skew-sensitive in exactly the direction that refuses real taps: a daemon
    # clock a few seconds behind the server made every tap look parked after
    # the event it was parked for, every time, not once.
    daemon_now: datetime | None = None
    # Dispatch-time discovery outranks the asynchronously published mirror.
    # None preserves compatibility with daemons that only publish catalogs;
    # an empty list is an explicit observation, not missing information.
    known_profiles: list[str] | None = None


class WakeRequestClaimOut(BaseModel):
    """The server's verdict on a claim, with the row already at its final
    status (#733) — there is no second round trip and no ack.

    ``apply`` is the only bit dispatch acts on. ``reason`` is what the
    daemon writes into ``.brr/wake-request-receipt.json`` and onto the run's
    ``resources.runner.wake_request`` facet, so "you asked for X, you got Y,
    because Z" survives the machine that decided it. ``status`` is the row's
    status *after* the transaction: anything but ``pending`` means the
    daemon may drop its mirror now rather than wait a publish tick.
    """

    apply: bool
    reason: str | None = None
    request_id: str
    status: str
    profile: str | None = None
    repo_label: str | None = None
    environment: str | None = None


class RunnersOut(BaseModel):
    profiles: list[RunnerProfileIn]
    default: str | None = None
    environment_default: str | None = None
    environments: list[EnvironmentOptionIn] = Field(default_factory=list)
    runners_updated_at: datetime | None = None
    # Piggyback channel: the account's pending wake request, if any, rides
    # back on the daemon's own catalog publish tick — no extra polling loop.
    pending_wake_request: RunnerWakeRequestOut | None = None
    # #932 release ask piggyback: the dashboard asked, at this stamp, for
    # the conversation-sticky to be dropped. The daemon honours it only
    # against a record claimed at or before the stamp — a newer tap wins.
    sticky_release_at: datetime | None = None


# The visible mark a truncated display value ends with (#685 ask 2). Mirrors
# the *idea* of `src/brr/card.py::_TRUNCATION_MARK` without importing across
# the package boundary — `src/brr` (daemon) and `src/brnrd` (API) ship
# separately. A value that merely stops reads as a value that ended; this is
# how a reader can tell the difference.
LIVE_RUN_TRUNCATION_MARK = "…"

# Values something is **matched** against, where a truncated value is *wrong
# data* rather than shortened data. These keep hard rejection; every other
# bounded string on `LiveRunIn` is only ever *shown* and truncates instead.
#
# The split is **matched vs shown**, not display vs identity. `id`/`run_id`/
# `parent_run_id` are row and parent-child joins. `repo_label` reads like
# display and is matched: `publish_scope._subject_permits` resolves a row's
# consent through it, and an unresolvable label falls back to the *publisher's*
# consent — so truncating it here publishes an opted-out repo's row under
# someone else's permission, which is #714 through a new door. `stream` is
# deliberately absent: it looks like a key and nothing in `src/brnrd` matches
# on it.
#
# Deliberately the *closed* class, so the open one is the default (#685). This
# repo has paid four times (#417, #674, #709, #721) for a class defined by
# listing its members: the member nobody listed shows up later. The polarity
# chosen here makes a new *shown* field safe with no edit; the cost is that a
# new *matched* field defaults to the wrong side, and
# `test_every_matched_field_rejects_rather_than_truncates` is what charges it.
LIVE_RUN_IDENTITY_FIELDS = frozenset({"id", "run_id", "parent_run_id", "repo_label"})


def _is_str_annotation(annotation: Any) -> bool:
    """True for ``str`` and ``str | None``, false for ``list``/``dict`` fields.

    `max_length` means *characters* on a `str` and *items* on a `list`, and
    `LiveRunIn` carries both (`mood_frames` is `max_length=4` sequences). A
    bound table that failed to tell them apart would tell the daemon to
    truncate `mood_frames` to four characters.
    """
    if annotation is str:
        return True
    if get_origin(annotation) in (Union, UnionType):
        return any(arg is str for arg in get_args(annotation))
    return False


def string_bounds(model: type[BaseModel]) -> dict[str, int]:
    """``{field: max_length}`` for every ``str``-typed field of ``model``.

    Read off the model itself rather than hand-listed, so a field that gains
    a bound later joins with no edit here. This is the generator behind
    `tests/fixtures/live_run_bounds.json`, which pins the daemon-side copy in
    `src/brr/gates/cloud.py` (#723: pin duplications to an external fixture
    table; parity tests are the wrong pin, since copies that agree can be
    wrong together).
    """
    bounds: dict[str, int] = {}
    for name, field in model.model_fields.items():
        if not _is_str_annotation(field.annotation):
            continue
        for meta in field.metadata:
            cap = getattr(meta, "max_length", None)
            if cap is not None:
                bounds[name] = cap
                break
    return bounds


def truncate_marked(text: str, limit: int) -> str:
    """``text`` cut to ``limit`` characters with the truncation mark visible."""
    if len(text) <= limit:
        return text
    keep = max(0, limit - len(LIVE_RUN_TRUNCATION_MARK))
    return text[:keep] + LIVE_RUN_TRUNCATION_MARK[: limit]


class LiveRunRoomIn(BaseModel):
    """Where a live run's hands are (the-overlay-that-shows-the-room).

    Derived daemon-side from the run manifest plus a live ``git rev-parse``
    (`cloud_publisher._room_payload`) — the branch is the tree's *current*
    branch, because a run legitimately renames its branch mid-flight and the
    manifest only records the seed. All display, no identity: every field
    truncates rather than rejects, and an absent room stays ``None`` on the
    row (an ad-hoc session has no run dir to derive one from).
    """

    env: str | None = Field(default=None, max_length=16)
    branch: str | None = Field(default=None, max_length=256)
    dir: str | None = Field(default=None, max_length=256)
    # WHAT THE RUN TOUCHED, attested by git rather than mined out of argv
    # (`cloud_publisher._run_paths`). The room used to grow terrain from
    # paths spotted in `edge.detail`, which loses a heredoc's target
    # entirely, joins a relative path against the wrong chamber, and in any
    # case only ever sees a bounded crossing tail rather than the run. Git
    # answers all three exactly: the diff against the run's fork point plus
    # what is untracked, repo-relative, whichever cwd it was typed from.
    # Empty on a daemon predating the field *and* on a run that has touched
    # nothing — the two are told apart by `room` itself being absent, never
    # by reading a zero as an answer.
    paths: list[str] = Field(default_factory=list, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def _truncate(cls, data: Any) -> Any:
        return _truncate_to_bounds(cls, data)

    @field_validator("paths")
    @classmethod
    def _bound_paths(cls, value: list[str]) -> list[str]:
        """Per-item bound — ``max_length`` only counts the outer list."""
        return [str(p)[:256] for p in value if str(p).strip()]


class LiveRunEdgeIn(BaseModel):
    """The latest attested tool boundary of a live run.

    A bounded tail read of the run's ``boundaries.jsonl``
    (`cloud_publisher._edge_payload`): the classified act, tool names, the
    already-redacted detail summary (`hooks._tool_detail` masks secrets and
    caps at write time — this model only bounds a hostile payload), the
    response byte count, and whether the daemon injected context at that
    boundary. Subagent boundaries never reach this row (#1095).
    """

    at: str | None = None
    phase: str | None = Field(default=None, max_length=16)
    act: str | None = Field(default=None, max_length=32)
    tools: list[str] = Field(default_factory=list, max_length=16)
    detail: str | None = Field(default=None, max_length=500)
    out_bytes: int | None = None
    injected: bool = False
    # WHAT crossed, not merely that something did. `boundaries.jsonl` has
    # always stored the injected block verbatim; the publisher used to write
    # `bool(record.get("inject"))` and the text died at that cast, which is
    # why a pager asked for four times rendered the *command* a boundary rode
    # in on instead of the block it carried. Bounded and newline-collapsed
    # daemon-side (`cloud_publisher._wire_injection`); this bound is the
    # hostile-payload backstop, not the design bound. `None` on a daemon
    # predating the field — absent stays absent, and a reader must not read
    # that as "nothing was injected" when `injected` says otherwise.
    injection: str | None = Field(default=None, max_length=500)
    # Where the act ran, already relativized daemon-side against the run's
    # own tree (`cloud_publisher._edge_dir`) — never a host-absolute path.
    dir: str | None = Field(default=None, max_length=256)

    @model_validator(mode="before")
    @classmethod
    def _truncate(cls, data: Any) -> Any:
        return _truncate_to_bounds(cls, data)

    @field_validator("tools")
    @classmethod
    def _bound_tools(cls, value: list[str]) -> list[str]:
        """Per-item bound — ``max_length`` only counts the outer list."""
        return [str(name)[:64] for name in value if str(name).strip()]


def _truncate_to_bounds(model: type[BaseModel], data: Any) -> Any:
    """Truncate over-long ``str`` fields to the model's bounds, marked.

    The nested-model twin of ``LiveRunIn._truncate_display_fields`` — same
    contract (a truncated field beats a dark dashboard, #685 ask 2), shared
    here because nested rows carry no identity fields at all.
    """
    if not isinstance(data, dict):
        return data
    out: dict[str, Any] | None = None
    for field, cap in string_bounds(model).items():
        value = data.get(field)
        if isinstance(value, str) and len(value) > cap:
            if out is None:
                out = dict(data)
            out[field] = truncate_marked(value, cap)
    return data if out is None else out


class LiveRunPortalsIn(BaseModel):
    """Correspondence waiting at a live run's portal (the message ceremony).

    Derived daemon-side from the run's own portal capsule
    (`cloud_publisher._portals_payload` reads ``inbound.events`` off
    ``portal-state.json``): how many pending events stand at the run's
    door and when the oldest arrived. Counts and one timestamp only — the
    wire carries the *fact* of a waiting message, never its content, so a
    dashboard can draw *sent → resting, put to read → folded in* without a
    second telemetry truth or a body leak.
    """

    pending: int = Field(default=0, ge=0)
    oldest_at: str | None = None


class LiveRunCourseIn(BaseModel):
    """Bounded checkbox progress derived from the run's full card."""

    done: int = Field(ge=0)
    total: int = Field(ge=1)
    current: str | None = Field(default=None, max_length=256)


class LiveRunKbPageIn(BaseModel):
    """One kb page a live run has committed (design-the-water-line.md "The
    kb is the reef") — path, plus a link when the daemon could derive one.

    Derived daemon-side from the same portal capsule ``relics_counts``
    reads, one field further in (`brr.relics.live_portal_kb_pages`): a
    committed page, never one merely planned or in-flight. All display, no
    identity — a hostile/over-long value truncates rather than rejects the
    row, same posture as every other nested live-run model here.
    """

    path: str = Field(min_length=1, max_length=256)
    url: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="before")
    @classmethod
    def _truncate(cls, data: Any) -> Any:
        return _truncate_to_bounds(cls, data)


class LiveRunIn(BaseModel):
    """One entry from the local presence registry (``src/brr/presence.py``)
    — a thought currently awake on this daemon, or an ad-hoc session
    alongside it (#258)."""

    id: str = Field(min_length=1, max_length=64)
    kind: str = Field(default="", max_length=32)
    stream: str = Field(default="", max_length=256)
    label: str = Field(default="", max_length=256)
    name: str = Field(default="", max_length=60)
    run_id: str = Field(default="", max_length=64)
    repo_label: str = Field(default="", max_length=256)
    started_at: str | None = None
    last_seen: str | None = None
    # Same join key as RunLedgerRowIn's fields below — a concurrent
    # `spawn:` child now carries these while still live (presence.py),
    # not only after it closes into the ledger
    # (kb/design-multi-workstream-concurrency.md "Ranked moves" #1).
    parent_run_id: str | None = Field(default=None, max_length=64)
    is_subspawn: bool = False
    # Shell+Core identity from the daemon presence registry. Keep the
    # existing cloud payload's small, sparse shape (``{}`` when a runner has
    # not been selected) so the API does not discard the fields before the
    # dashboard reads the stored snapshot.
    runner: dict[str, str] = Field(default_factory=dict)
    # #200's remaining slice (progress-card richness): the run's current
    # lifecycle phase and live `.card` note text, projected by
    # `src/brr/run_progress.py::project_run` at publish time
    # (`cloud.py::_live_runs_snapshot`). `None` when there's no
    # conversation record yet or no card note has been written.
    phase: str | None = Field(default=None, max_length=32)
    card_text: str | None = Field(default=None, max_length=4096)
    course: LiveRunCourseIn | None = None
    card_updated_at: str | None = None
    # #342 relics-so-far: counts of the run's attested produce mid-flight
    # (`{"commit": 2, "kb": 1}`), read by the daemon from its own
    # heartbeat-refreshed portal capsule (`brr.relics.live_portal_counts`)
    # at publish time. `None` = nothing attested (ad-hoc session, no
    # capsule yet); `{}` = known, no produce yet. Kind names are gated to
    # a conservative identifier shape daemon-side; the cap here only
    # bounds a hostile payload.
    relics_counts: dict[str, int] | None = None
    # design-the-water-line.md "The kb is the reef": the kb pages this run
    # has committed so far, named — read by the daemon from the same
    # capsule as `relics_counts`, one field further in
    # (`brr.relics.live_portal_kb_pages`). `None` = nothing attested (same
    # three cases as `relics_counts`); `[]` = known, no page committed yet.
    # A committed page is already sunk (the doctrine's own bar for "in the
    # reef"), so this can be non-empty on a run that is still weaving.
    relics_kb_pages: list[LiveRunKbPageIn] | None = None
    # #566 slice 0: resident-authored mood. `mood` is the raw handle from
    # the run's `.mood` control file; glyph/pitch are resolved daemon-side
    # against `brr.emotes` (`cloud.py::_mood_payload`) so this API and the
    # frontend never own an emote table. All three `None` when unset; an
    # unknown handle arrives name-only (glyph/pitch stay None) and renders
    # as a bare name, never a guessed face.
    mood: str | None = Field(default=None, max_length=64)
    mood_glyph: str | None = Field(default=None, max_length=16)
    # Every breath the face can take: a list of base->expression->base
    # sequences (`Emote.sequences` - primary cycle first, then alternates).
    # `mood_glyph` is only the *resting* frame, which is why it could never
    # animate and, across 98 situational emotes, collapsed onto 15 distinct
    # values; a renderer with `mood_frames` should prefer these and keep
    # `mood_glyph` for surfaces that cannot move. None when unset or when the
    # handle didn't resolve daemon-side - absent resolution stays absent data.
    mood_frames: list[list[str]] | None = Field(default=None, max_length=4)
    # The frame a resting surface holds — per emote, unlike `mood_glyph`
    # (= `frames[0]`, shared across a face family by design).
    mood_rest: str | None = Field(default=None, max_length=16)
    mood_pitch: float | None = Field(default=None, ge=0.0, le=1.0)
    # The run's claimed topic slugs (the-run-that-claims-its-thread): raw
    # from the resident's `.topics` control via the presence heartbeat
    # (`presence.py` → `cloud.py::_live_runs_snapshot`), no resolution
    # here — the dashboard resolves against its own warp graph, same
    # "this API owns no table" stance as `mood`. Empty for an unclaimed
    # run; bounded against a hostile payload only (the daemon already
    # slug-filters and caps at 32; 8 is generous for honest use).
    topics: list[str] = Field(default_factory=list, max_length=8)
    # the-overlay-that-shows-the-room: where the work happens, published by
    # the daemon rather than guessed browser-side (design-resident-field.md
    # §Data and delivery). `lifecycle` is the derived execution state —
    # starting | weaving | awaiting | closing — where AWAITING is a positive
    # fact read off the run's own portal `await` facet (armed, unresolved)
    # and CLOSING is the attested finalizing phase; both must stay
    # distinguishable from "between wakes" (no runner at all). `await_until`
    # is the wait's deadline when one is armed. `room`/`edge` document their
    # own derivations on their models above. All `None` for an ad-hoc
    # session or a daemon predating the fields — absent stays absent.
    lifecycle: str | None = Field(default=None, max_length=16)
    await_until: str | None = None
    room: LiveRunRoomIn | None = None
    edge: LiveRunEdgeIn | None = None
    # The bounded local boundary ledger tail, newest first.  This deliberately
    # shares `LiveRunEdgeIn` with the cursor (`edge`) and injection-only tail
    # (`crossings`): the dashboard gets one redacted, relative-path-safe
    # boundary shape rather than three nearly-identical disclosures.
    boundaries: list[LiveRunEdgeIn] = Field(default_factory=list, max_length=16)
    # THE CROSSINGS, distinct from `edge` above and for one reason: `edge` is
    # a **cursor** — whichever boundary is current at publish time. A client
    # polling on an interval sees whichever edge that poll caught, so two
    # injections inside one window means one was never published at all, and
    # a "messages read" count counted polls-that-landed rather than crossings
    # (measured 2026-08-28). A cursor cannot be sampled into a stream, so the
    # stream is published as one: the bounded tail of boundaries that carried
    # an injection, newest first, from `cloud_publisher._crossings_payload`.
    # Empty is a real answer — nothing crossed since the transcript tail
    # began — and absent stays absent on a daemon predating the field.
    crossings: list[LiveRunEdgeIn] = Field(default_factory=list, max_length=8)
    # the-field-takes-its-body: pending correspondence at the run's portal
    # — the *put to read* half of the message ceremony. Documented on its
    # model above; `None` for an ad-hoc session or a daemon predating the
    # field — absent stays absent.
    portals: LiveRunPortalsIn | None = None
    # design-the-continuous-seat.md §Presence: this run is writing to the
    # correspondent right now (a `*.tmp` draft in its outbox, or an outbox
    # file written in the last ~10s), observed daemon-side by
    # `cloud_publisher._composing`. The relay turns it into the platform's
    # own typing indicator — Telegram's `sendChatAction`, which a bot may
    # *send* even though it can never *receive* typing or read status.
    # Defaulted so a daemon predating the field still validates: absent
    # reads as "not composing", which is the safe direction — a typing
    # indicator nobody is behind is worse than none.
    composing: bool = False
    # the-parked-seat-has-two-buttons: a held row's own status rides here
    # rather than overloading `lifecycle` (starting|weaving|awaiting|closing
    # — all describe a *live* process; `held` has none). `None` for every
    # ordinary live/ad-hoc row — a daemon that has never held a seat never
    # sends this field, and an older daemon's rows are unaffected.
    status: str | None = Field(default=None, max_length=16)
    # The `resource_hold` record's portal-safe projection
    # (`resource_hold.portal_projection`), `dict[str, Any]` rather than a
    # named model on purpose: the starvation-hold branch (parallel, same
    # day) adds fields to that record (`starve_floor_pct`,
    # `refill_floor_pct`, `binding_remaining_pct`) this schema must render
    # when present without needing a matching release here — a strict model
    # would 422 the whole row the first time the daemon sends a field this
    # API doesn't know about yet. `None` for a live/ad-hoc row.
    resource_hold: dict[str, Any] | None = None
    # Presence, the relay half (design-the-continuous-seat.md §Presence):
    # true while this run has an outbox draft (`*.tmp`) in flight or is
    # otherwise mid-reply. The relay turns it into one platform typing
    # indicator per chat per rate window (`routers/daemons.py::put_live_runs`).
    # Default `False` reads identically to "not composing" for a daemon that
    # predates this field, so no version gate is needed on either side.
    composing: bool = False

    @classmethod
    def string_bounds(cls) -> dict[str, int]:
        """This model's ``{field: max_length}`` for its ``str`` fields."""
        return string_bounds(cls)

    @model_validator(mode="before")
    @classmethod
    def _truncate_display_fields(cls, data: Any) -> Any:
        """Cut over-long *display* strings to their bound instead of 422ing.

        #685 ask 2, the truncate half. A truncated `name` on the dashboard is
        strictly better than a dark dashboard, and until this existed one
        over-long field on one row rejected the daemon's entire live-runs
        publish — every run on that daemon went dark, re-attempted every 3s
        (`src/brr/gates/cloud.py::_DASHBOARD_PUBLISH_INTERVAL_S`).

        It lives here, not on the caller, because a caller can forget. It runs
        off `string_bounds(cls)` rather than a list of fields, because a list
        of fields can go stale: add a bounded display field to this model and
        it is covered the moment it exists. `LIVE_RUN_IDENTITY_FIELDS` is the
        only exception and stays hard-rejecting — see its comment.
        """
        if not isinstance(data, dict):
            return data
        out: dict[str, Any] | None = None
        for field, cap in cls.string_bounds().items():
            if field in LIVE_RUN_IDENTITY_FIELDS:
                continue
            value = data.get(field)
            if isinstance(value, str) and len(value) > cap:
                if out is None:
                    out = dict(data)
                out[field] = truncate_marked(value, cap)
        return data if out is None else out

    @field_validator("mood_frames")
    @classmethod
    def _bound_mood_frames(
        cls, value: list[list[str]] | None,
    ) -> list[list[str]] | None:
        """Clamp a hostile payload; an empty result is no frames at all.

        Nested lists need their own bound - `max_length=4` only counts the
        outer one, so without this a daemon could hand over four sequences
        of a million glyphs each. Same shape as `DaemonMoodIn._bound_frames`
        one level down. A sequence that clamps to nothing is dropped rather
        than kept as `[]`, and no sequences left means `None`: the whole
        mood contract is that absent data renders as nothing, never as a
        default face, and `[]` is a value a renderer has to remember to
        treat as absent.
        """
        if value is None:
            return None
        bounded = [
            [str(frame)[:16] for frame in seq[:8]]
            for seq in value[:4]
            if isinstance(seq, list) and seq
        ]
        bounded = [seq for seq in bounded if seq]
        return bounded or None

    @field_validator("relics_counts")
    @classmethod
    def _bound_relics_counts(
        cls, value: dict[str, int] | None,
    ) -> dict[str, int] | None:
        if value is None:
            return None
        return {
            str(kind)[:32]: count
            for kind, count in list(value.items())[:24]
        }

    @field_validator("relics_kb_pages")
    @classmethod
    def _bound_relics_kb_pages(
        cls, value: list[LiveRunKbPageIn] | None,
    ) -> list[LiveRunKbPageIn] | None:
        if value is None:
            return None
        return value[:24]


class LiveRunsReport(BaseModel):
    """Live/coexisting-runs snapshot a daemon pushes for itself (#258).

    Same last-write-wins shape as Activity/Plans/Quota — see
    `src/brr/gates/cloud.py::_live_runs_snapshot` for the daemon-side
    collector this feeds from.
    """

    # Deliberately *not* `list[LiveRunIn]` (#685 ask 2). FastAPI validates the
    # whole request body before the handler runs, so a typed list here means
    # one unparseable row 422s the entire batch and every live run on that
    # daemon goes dark. Rows are validated one at a time by
    # `isolate_live_runs` below, which the handler calls.
    #
    # `Any` and not `dict[str, Any]`, which was the first cut here: a `null` or
    # a bare string in the list fails `dict` at the *report* level and 422s the
    # whole batch again — the very class this change exists to close. The row
    # type has to be unconstrained for the isolation below to be the only thing
    # that can reject a row.
    #
    # The cost is that OpenAPI describes this as a list of anything rather than
    # of `LiveRunIn`; the response model still documents the row shape in full,
    # and this is a daemon-token-authenticated machine lane, not a browsable
    # one.
    runs: list[Any] = Field(default_factory=list)
    # The row model `runs` is validated against, declared rather than inferred.
    #
    # `runs` had to lose its item type for per-row isolation to be possible at
    # all (see above), and that erased the row shape from the one place a
    # *different* guard was reading it: #714's per-row-consent test derives
    # "does this lane's payload name its own repo" by walking the request
    # model's item types for a `repo_label` field. Typing this list as `Any`
    # blinded that derivation — the lane still gated correctly, and the test
    # that proves it stopped being able to see the lane. Exactly #722's shape:
    # a guard anchored one level off reads like no guard at all.
    #
    # So the row type stays machine-readable here. A lane that adopts per-row
    # isolation later must declare this too, and
    # `test_a_row_isolating_report_declares_its_row_model` fails it if not.
    ROW_MODEL: ClassVar[type[BaseModel]] = LiveRunIn
    # Stop-request ids this daemon has dispatched into the kill path since
    # its last publish (#476 wyrd §3) — same ack economics as
    # `RunnersReport.consumed_wake_request_ids`.
    consumed_run_stop_request_ids: list[str] = Field(default_factory=list)
    # Same ack economics, for the two held-seat affordances
    # (the-parked-seat-has-two-buttons): release ends the seat, respawn
    # mints a fresh event on the same thread. Both ride this tick rather
    # than a new endpoint — see `RunReleaseRequestOut`/`RunRespawnRequestOut`
    # below for the served-row shape.
    consumed_run_release_request_ids: list[str] = Field(default_factory=list)
    consumed_run_respawn_request_ids: list[str] = Field(default_factory=list)
    # Configured `spawn:` pool width (`spawn.max_concurrent`), piggybacked
    # here rather than a new endpoint — loom-envelope Phase 1's one piece of
    # data the live-runs publish didn't already carry (the active count is
    # just a count of `is_subspawn` entries in `runs` above). None when the
    # daemon hasn't reported yet.
    spawn_max_concurrent: int | None = None
    # #566 slice 0: the daemon-level telemetry face for the board at rest
    # (`cloud.py::_daemon_mood_payload`) — the NOW seam / wordmark carrier
    # when no run is live. Same piggyback economics as
    # `spawn_max_concurrent` above.
    daemon_mood: DaemonMoodIn | None = None


class DaemonMoodIn(BaseModel):
    """The daemon's derived telemetry face (#566 slice 0)."""

    state: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    glyph: str = Field(min_length=1, max_length=16)
    frames: list[str] = Field(default_factory=list, max_length=8)
    # The alternates, on the same shape `LiveRunIn.mood_frames` uses. `frames`
    # stays the primary cycle for a dashboard deployed before this existed.
    sequences: list[list[str]] | None = Field(default=None, max_length=4)
    rest: str | None = Field(default=None, max_length=16)
    pitch: float = Field(ge=0.0, le=1.0)

    @field_validator("frames")
    @classmethod
    def _bound_frames(cls, value: list[str]) -> list[str]:
        return [str(frame)[:16] for frame in value[:8]]

    @field_validator("sequences")
    @classmethod
    def _bound_sequences(
        cls, value: list[list[str]] | None,
    ) -> list[list[str]] | None:
        if value is None:
            return None
        bounded = [
            [str(frame)[:16] for frame in seq[:8]]
            for seq in value[:4]
            if isinstance(seq, list) and seq
        ]
        return [seq for seq in bounded if seq] or None


class RunStopRequestOut(BaseModel):
    """A user-issued "stop that run" (#476 wyrd §3)."""

    request_id: str
    run_id: str
    requested_at: datetime | None = None
    status: str


class RunReleaseRequestOut(BaseModel):
    """A user-issued "release that held seat" (the-parked-seat-has-two-buttons)."""

    request_id: str
    run_id: str
    requested_at: datetime | None = None
    status: str


class RunRespawnRequestOut(BaseModel):
    """A user-issued "respawn this held seat on another core"."""

    request_id: str
    run_id: str
    shell: str | None = None
    core: str | None = None
    requested_at: datetime | None = None
    status: str


class LiveRunRejection(BaseModel):
    """One live-run row the server refused, and why (#685 ask 2, guard C).

    An absent reading renders as "fine" (#632): a silently dropped row is how
    this comes back. The daemon prints these on its own success path
    (`src/brr/gates/cloud.py::_publish_live_runs`).
    """

    index: int
    # Best-effort — the row's own `id` is often the thing that failed.
    id: str | None = None
    fields: list[str] = Field(default_factory=list)
    detail: str = ""


class LiveRunsIntake(BaseModel):
    """What per-row validation kept, cut, and threw away."""

    runs: list[LiveRunIn] = Field(default_factory=list)
    rejected: list[LiveRunRejection] = Field(default_factory=list)
    # `"<row id>.<field>"` for every display value the server shortened.
    truncated: list[str] = Field(default_factory=list)


def isolate_live_runs(rows: list[Any]) -> LiveRunsIntake:
    """Validate live-run rows one at a time, so one bad row costs one row.

    #685 ask 2, the isolation half — the load-bearing one. Display fields are
    already truncated by `LiveRunIn._truncate_display_fields`, so the only
    rows that fail here are ones whose *identity* is unusable, and a row
    without a usable join key is a row nothing can render anyway.

    Truncation is detected by diffing the raw row against the validated model
    over `LiveRunIn.string_bounds()`, not by a second copy of the cap list.
    """
    kept: list[LiveRunIn] = []
    rejected: list[LiveRunRejection] = []
    truncated: list[str] = []
    bounds = LiveRunIn.string_bounds()
    for index, row in enumerate(rows):
        try:
            model = LiveRunIn.model_validate(row)
        except ValidationError as exc:
            raw_id = row.get("id") if isinstance(row, dict) else None
            rejected.append(
                LiveRunRejection(
                    index=index,
                    id=str(raw_id)[:64] if isinstance(raw_id, str) else None,
                    fields=sorted({
                        str(error["loc"][0])
                        for error in exc.errors()
                        if error.get("loc")
                    }),
                    detail="; ".join(
                        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                        for error in exc.errors()[:4]
                    )[:500],
                )
            )
            continue
        kept.append(model)
        if isinstance(row, dict):
            for field in bounds:
                before = row.get(field)
                if isinstance(before, str) and before != getattr(model, field, before):
                    truncated.append(f"{model.id}.{field}")
    return LiveRunsIntake(runs=kept, rejected=rejected, truncated=truncated)


class LiveRunsOut(BaseModel):
    runs: list[LiveRunIn]
    live_runs_updated_at: datetime | None = None
    spawn_max_concurrent: int | None = None
    # #685 ask 2, guard C — additive, so a dashboard deployed before this
    # existed is unaffected. Rows the server refused and display values it
    # shortened, said out loud on the success path rather than left for a
    # reader to infer from a row that quietly stopped appearing.
    runs_rejected: list[LiveRunRejection] = Field(default_factory=list)
    fields_truncated: list[str] = Field(default_factory=list)
    # Piggyback channel: the account's pending run stops ride back on the
    # daemon's own live-runs publish tick, so a tap reaches the kill path
    # within one tick without a new polling loop.
    pending_run_stop_requests: list[RunStopRequestOut] = Field(default_factory=list)
    # Same piggyback, for a held seat's release / respawn-on-another-core.
    pending_run_release_requests: list[RunReleaseRequestOut] = Field(default_factory=list)
    pending_run_respawn_requests: list[RunRespawnRequestOut] = Field(default_factory=list)


class PRReviewItemIn(BaseModel):
    """One open PR from the daemon's account-scoped review queue (#259)."""

    number: int = Field(ge=1)
    title: str = Field(default="", max_length=500)
    url: str = Field(default="", max_length=2048)
    repo_label: str = Field(default="", max_length=256)
    created_at: str | None = None
    draft: bool = False
    author: str = Field(default="", max_length=255)


class PRReviewQueueReport(BaseModel):
    """Open-PR review queue a daemon pushes for itself (#259).

    Same last-write-wins mirror as Activity/Plans/Quota/Live-runs — see
    `src/brr/gates/cloud.py::_pr_review_snapshot` for the daemon-side
    collector this feeds from.
    """

    prs: list[PRReviewItemIn] = Field(default_factory=list)


class PRReviewQueueOut(BaseModel):
    prs: list[PRReviewItemIn]
    pr_review_queue_updated_at: datetime | None = None


class RunLedgerRowIn(BaseModel):
    """One closed-run receipt row from ``src/brr/run_ledger.py`` (#271).

    This is a mirrored receipt, not a validation surface: the local ledger is
    best-effort and may leave any field null when the runner or quota source
    cannot prove it.
    """

    run_id: str | None = None
    event_id: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    wall_clock_seconds: float | None = None
    runner_shell: str | None = None
    runner_core: str | None = None
    # Core attestation: what the config pinned at dispatch vs. what the
    # Shell's own result JSON observed (`runner_core` above holds the
    # observed value once the run closes). `core_mismatch` is the alarm
    # bit; None = unverifiable (no observation / unpinned dispatch).
    core_expected: str | None = None
    core_mismatch: bool | None = None
    repo_label: str | None = None
    source_system: str | None = None
    name: str | None = None
    external_refs: list[Any] | None = None
    parent_run_id: str | None = None
    is_subspawn: bool | None = None
    tokens_input: int | None = None
    tokens_output: int | None = None
    tokens_cache_read: int | None = None
    tokens_cache_creation: int | None = None
    context_window_used: float | None = None
    weekly_pct_delta: float | None = None
    five_hour_pct_delta: float | None = None
    usd_subscription_attributed: float | None = None
    usd_credits_equivalent: float | None = None
    # Which Runner substitution happened at dispatch and why — the rack's
    # substitution display reads this (`runLedger.ts`); a row without it
    # renders as "dispatched as asked" even when it wasn't.
    substitution_reason: str | None = None
    # #1929: the Runner that *died*, when brr swapped Shells mid-run. Without
    # it `substitution_reason` is the only evidence a swap happened, and it is
    # read from the Claude result envelope — which a non-Claude substitute
    # never writes, and a fallback crosses failure domains by construction, so
    # the substitute is usually not Claude. The local ledger also keeps the
    # full `runner_substitutions` list; that stays host-side (see the
    # mirror-parity guard's WITHHELD note) because these two fields carry the
    # fact and the reason, and a nested audit list has no cloud reader.
    runner_substituted_from: str | None = None
    # #743's five-value channel attribution ("gate-sole" / "dispatch-edge" /
    # …) — debug detail, mirrored so the receipt a human drills into agrees
    # with the local ledger.
    terminal_route: str | None = None
    # The bolt (design-the-bolt.md, fork 4 signed): "accepted" / "annotated"
    # / absent. The dashboard's summons strip and cloth-head lane key on
    # this field — a model that drops it renders every cut run as boltless
    # (the 2026-08-08 defect: writer and reader both shipped, this schema
    # silently stripped the field at the PUT).
    bolt: str | None = None
    # The bounded declaration accepted by ``cut:``.  Absent on legacy rows;
    # an explicit ``{"omitted": true, ...}`` means the source declaration
    # exceeded persistence caps and was skipped whole, never truncated.
    bolt_declaration: dict[str, Any] | None = None

    # Deliberately NOT mirrored from the local row (tests/test_run_ledger_
    # mirror_parity.py enforces that this omission stays a decision, not a
    # hole):
    #   reply_archive — a host-local filesystem path; no cloud reader, and
    #   mirroring host paths into the dashboard store leaks layout for
    #   nothing.


class RunLedgerReport(BaseModel):
    """Closed-run receipt rows a daemon pushes for itself (#271)."""

    rows: list[RunLedgerRowIn] = Field(default_factory=list)


class RunLedgerOut(BaseModel):
    rows: list[RunLedgerRowIn]
    run_ledger_updated_at: datetime | None = None


class PackRelayPost(BaseModel):
    pack: dict[str, Any]
    ttl_s: int | None = None


class PackRelayAck(BaseModel):
    token: str
    render_url: str
    expires_at: float


class DevEnqueue(BaseModel):
    repo_id: str
    body: str
    source: str = "dev"
    reply_to: dict[str, Any] = Field(default_factory=dict)
    # #525 — attachment pointers, same shape the telegram webhook captures.
    attachments: list[dict[str, Any]] = Field(default_factory=list)


class DevEnqueued(BaseModel):
    event_id: str
    seq: int


# --- billing (#53) -----------------------------------------------------------


class SubscriptionOut(BaseModel):
    tier: str
    status: str | None = None
    cohort: str | None = None
    cadence: str | None = None
    cancel_at_period_end: bool = False
    current_period_end: datetime | None = None
    # Set only for one of the first paying subscribers while subscribed
    # (billing.install_session_link): where to book a free install session.
    install_session_url: str | None = None
    # How many first seats there are, for the copy ("one of our first 20");
    # set exactly when install_session_url is.
    first_subscribers_seats: int | None = None
    # The home gate's answer (home_access.decide), apart from the tier: a
    # member is admitted with no subscription, so ``tier`` alone reads "free".
    access: str | None = None


class SubscriptionCheckoutIn(BaseModel):
    cadence: str = Field(default="monthly", pattern="^(monthly|annual)$")


class CheckoutOut(BaseModel):
    checkout_url: str
    cohort: str | None = None


class PortalOut(BaseModel):
    portal_url: str


class WalletOut(BaseModel):
    balances: dict[str, int] = Field(default_factory=dict)
    total_credits: int = 0
    cumulative_purchased_credits_lifetime: int = 0


class TopupCheckoutIn(BaseModel):
    amount_usd: int


class BillingLedgerEntryOut(BaseModel):
    seq: int
    op: str
    credits_delta: int
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class BillingLedgerList(BaseModel):
    entries: list[BillingLedgerEntryOut]


# --- account deletion (Art 17) ------------------------------------------------


class AccountDeletionConfirm(BaseModel):
    """The re-typed confirmation step — the account's own GitHub login,
    matched exactly (case-sensitive) server-side. No token round-trip: the
    typed match *is* the confirmation, the same convention GitHub itself
    uses for "type the repo name to confirm"."""

    confirm_login: str = Field(min_length=1, max_length=255)


class RetainedStoreOut(BaseModel):
    store: str
    reason: str


class AccountDeletionOut(BaseModel):
    ok: bool = True
    deleted_at: datetime
    stripe_subscription_canceled: bool
    retained: list[RetainedStoreOut] = Field(default_factory=list)


class LetterPresence(BaseModel):
    event_id: str = Field(min_length=1, max_length=64)
    verb: Literal['seen', 'working', 'disposed']
    on: bool = False


class HomeTrialOut(BaseModel):
    member: bool = False
    subscribed: bool = False
    status: Literal["not_started", "active", "expired"]
    started_at: datetime | None = None
    ends_at: datetime | None = None
    # The home gate is always on (home_access.py); the field stays for clients that read it.
    enforcement_enabled: bool = True
