"""The shells-and-doors support matrix — one place both landings answer from.

brnrd.dev's own landing (``Landing.svelte``) and the docs site
(``docs/src/content/docs/index.md``) each render a "what does brnrd
support" shelf. #1070 shipped the docs shelf with hand-typed ``soon`` tags
justified by a one-time grep of ``src/brr/gates/`` — and it went stale in a
single day (#1072 landed the Signal gate, #1074 the WhatsApp cloud lane,
neither commit touched the shelf). A hand-typed claim with no test behind
it rots the moment the code it described moves.

This module is the fix: **a status is only as true as the last time
someone checked it**, so make the check itself the source instead of a
memory of having done it once.

Two different questions, both answered from the same six-door roster:

- **"Can I get this running if I self-host?"** — :func:`shipped_status`.
  True the moment the gate's code exists on ``main``, because every
  self-hosted gate needs *some* operator setup (a bot token, a linked
  device, a PAT) regardless of live/soon — that per-operator cost is not
  what the tag is answering. This is the criterion #1070 already used by
  hand for the docs page; :data:`DOORS` plus this function just make it
  mechanical instead of a one-time grep.
- **"Is brnrd.dev's own hosted convenience layer wired up today?"** —
  :func:`hosted_status`. A door only has a hosted axis when brnrd.dev's
  backend actually mediates it (Telegram's managed bot, the WhatsApp cloud
  lane, the managed GitHub App) — those read live ``Settings`` fields.
  Slack and Signal never touch brnrd.dev's backend at all (self-hosted
  gates, full stop — see their own module docstrings), so they have no
  ``cloud_settings``; the web dashboard *is* brnrd.dev, so it is
  unconditionally live (``is_brnrd_dev=True``). This is deliberately not
  one global switch: the maintainer's "future things which we enable as I
  finalise the set up and testing" is true of brnrd.dev's own WhatsApp
  deployment specifically (Meta business verification, not yet done as of
  this writing) and does not make WhatsApp any less real for someone who
  runs their own backend with their own Meta credentials — the docs page
  is talking to that person, the app landing is talking to a brnrd.dev
  visitor, and they get different, both-honest answers to the same door.

**A third state, ``"ready"``, for "shipped but nobody has vouched for an
identity yet".** #1072 and #1074 shipped Signal and WhatsApp's gate code a
day after the docs shelf was hand-tagged ``soon`` for both — and the fix
for *that* staleness (making ``shipped_status`` mechanical) quietly
created a second, opposite failure: the instant a door's code lands,
``hosted_status`` used to jump straight to ``"live"`` for Slack and Signal
(no ``cloud_settings`` to fail) while still correctly saying ``"soon"``
for a shipped-but-unconfigured WhatsApp — two different reasons for "no
confirmed identity on brnrd.dev today", rendered as two different, both
wrong, answers (one over-promising, one indistinguishable from
"not shipped"). A reader who sees a live Signal tile reasonably assumes
there is a Signal address to message; there is not one, and getting one is
on the maintainer, not the code. ``"ready"`` names that state once,
uniformly, for both causes: code shipped, no confirmed brnrd.dev identity
yet. It reads as neither an apology nor a promise with a date attached.

What ``hosted_status`` still cannot check: whether a door's *credentials*
actually work end to end (a bot token can be present and revoked) —
``hosted_status`` answers "configured", not "healthy". A configured-but-
broken hosted gate still reads ``live`` here. And for Slack and Signal
specifically, ``"ready"`` is a static ceiling under the current
architecture, not a value in flight toward ``"live"``: there is no
``cloud_settings`` for either because brnrd.dev's backend does not mediate
them at all (see their gate module docstrings) — the same mechanism that
promotes WhatsApp from ``"ready"`` to ``"live"`` the moment its Meta
credentials land has nothing to read for Slack or Signal until a future
change decides what a brnrd.dev-hosted lane for them would even mean, and
gives them ``cloud_settings`` of their own. That is a product decision,
not a status computation, and this module does not make it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol


class _SettingsLike(Protocol):
    def __getattr__(self, name: str) -> Any: ...


def _module_shipped(dotted: str) -> bool:
    """Best-effort "does this gate module exist and import cleanly" check.

    ``importlib`` rather than a filesystem path so this stays correct if
    gates are ever repackaged; a missing/broken module answers ``False``
    rather than raising, since a broken import is itself "not shipped".
    Broadly caught: a module can fail import with more than
    ``ImportError`` (a bad top-level statement raises ``SyntaxError``, a
    broken dependency can raise anything at import time), and this feeds
    the live ``/v1/stats/support`` endpoint — one door's broken import
    must read as "not shipped", not 500 the whole matrix.
    """
    import importlib

    try:
        importlib.import_module(dotted)
    except Exception:  # noqa: BLE001 - a broken import is "not shipped", not a crash
        return False
    return True


def _whatsapp_shipped() -> bool:
    """WhatsApp has no standalone ``gates/whatsapp.py`` — it is a platform
    branch inside ``gates/cloud.py`` (the brnrd-inbox-draining gate shared
    with Telegram's hosted mode). Presence is therefore "does cloud.py's own
    response-limit table know the platform" rather than a module import —
    the same signal #1074 introduced, mechanized instead of grepped."""
    if not _module_shipped("brr.gates.cloud"):
        return False
    from brr.gates import cloud

    return "whatsapp" in getattr(cloud, "_RESPONSE_LIMITS", {})


@dataclass(frozen=True)
class Door:
    slug: str
    label: str
    tag: str | None = None
    shipped: Callable[[], bool] = lambda: True  # noqa: E731 - trivial default, no lambda gymnastics needed
    # Settings attribute names that must ALL be truthy for brnrd.dev's own
    # backend to consider this door hosted-and-configured. Empty = no
    # hosted axis exists for this door — either it *is* brnrd.dev
    # (`is_brnrd_dev=True`, see below) or it is self-hosted-only and
    # hosted_status has nothing to read for it, so it reads "ready" once
    # shipped rather than a fabricated "live".
    cloud_settings: tuple[str, ...] = ()
    # True only for the door that *is* brnrd.dev's own backend (the web
    # dashboard) — the one legitimate case where "no cloud_settings" means
    # "trivially always live" rather than "no confirmed identity yet".
    is_brnrd_dev: bool = False
    carrier: str = ""
    live_note: str = ""


DOORS: tuple[Door, ...] = (
    Door(
        "telegram",
        "Telegram",
        carrier="direct Telegram gate or managed cloud gate",
        shipped=lambda: _module_shipped("brr.gates.telegram"),
        cloud_settings=("telegram_bot_token", "telegram_bot_username"),
    ),
    Door(
        "slack",
        "Slack",
        carrier="self-hosted Slack gate",
        live_note="self-hosted gate",
        shipped=lambda: _module_shipped("brr.gates.slack"),
    ),
    Door(
        "github",
        "GitHub",
        carrier="GitHub gate or managed GitHub App",
        tag="notifications",
        shipped=lambda: _module_shipped("brr.gates.github"),
        cloud_settings=("github_app_id", "github_app_private_key_b64"),
    ),
    Door(
        "dashboard",
        "Web dashboard",
        carrier="built-in web control surface",
        is_brnrd_dev=True,
    ),
    Door(
        "whatsapp",
        "WhatsApp",
        carrier="managed cloud gate; no standalone WhatsApp gate",
        live_note="through brnrd.dev's managed cloud gate",
        shipped=_whatsapp_shipped,
        cloud_settings=(
            "whatsapp_access_token",
            "whatsapp_phone_number_id",
        ),
    ),
    Door(
        "signal",
        "Signal",
        carrier="self-hosted Signal gate",
        live_note="self-hosted gate",
        shipped=lambda: _module_shipped("brr.gates.signal"),
    ),
)

_DOORS_BY_SLUG: dict[str, Door] = {door.slug: door for door in DOORS}


def door(slug: str) -> Door:
    return _DOORS_BY_SLUG[slug]


def shipped_status(target: Door | str) -> str:
    """ "Can a self-hoster get this running today?" — ``"live"`` once the
    gate's code exists on ``main``, ``"soon"`` otherwise. This is what the
    docs page's shelf renders."""
    d = target if isinstance(target, Door) else door(target)
    return "live" if d.shipped() else "soon"


def hosted_status(target: Door | str, settings: _SettingsLike) -> str:
    """ "Is brnrd.dev's own backend wired up for this today?" — reads live
    ``Settings`` for doors brnrd.dev's backend actually mediates. This is
    what the app landing's shelf renders.

    Three outcomes, not two: ``"soon"`` means the gate's code does not
    exist on ``main`` yet — nothing to configure regardless. ``"live"``
    means brnrd.dev itself is reachable through this door today. Anything
    shipped short of that — no hosted axis at all (Slack, Signal), or an
    axis that exists but is not fully configured (WhatsApp pre-Meta-
    verification) — reads ``"ready"``: the code is done, brnrd.dev just
    has not vouched for an identity on it yet. Collapsing that case into
    ``"soon"`` would misreport finished code as unwritten; collapsing it
    into ``"live"`` (the old behaviour for doors with no ``cloud_settings``)
    would misreport a door nobody can message yet as one that works today.
    """
    d = target if isinstance(target, Door) else door(target)
    if not d.shipped():
        return "soon"
    if not d.cloud_settings:
        return "live" if d.is_brnrd_dev else "ready"
    configured = all(bool(getattr(settings, key, "")) for key in d.cloud_settings)
    return "live" if configured else "ready"


# ---------------------------------------------------------------------------
# Shells
# ---------------------------------------------------------------------------

# Human display labels only. Shell and core membership comes from both runner
# registries below; an unknown shell falls back to its registry id.
# Insertion order is display order, not a quality/cost ranking.
SHELL_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "grok": "Grok Build",
    "vibe": "Mistral Vibe",
}


def bundled_shells() -> tuple[str, ...]:
    """Distinct bundled shells, including profiles without pinned cores."""
    return tuple(sorted(row["slug"] for row in shell_catalog()))


# Installation routes are product facts, shared by docs and the web bundle.
# Retired Python package routes are intentionally absent: this is a checkout
# installer, with npm acting as a launcher for that same installer.
INSTALL_ROUTES = {
    "main": {
        "label": "Main checkout",
        "command": "curl -fsSL https://brnrd.dev/install | sh",
    },
    "release": {
        "label": "Release checkout",
        "command": "curl -fsSL https://brnrd.dev/install | BRNRD_REF=vX.Y.Z sh",
    },
    "npm": {"label": "npm launcher", "command": "npm install -g brnrd"},
    "npx": {"label": "One-off npm launcher", "command": "npx brnrd"},
    "development": {
        "label": "Development checkout",
        "command": 'git clone https://github.com/hugimuni-labs/brnrd\ncd brnrd\npip install -e ".[dev]"',
    },
    "npx-account": {
        "label": "npm launcher with account setup",
        "command": "npx brnrd account connect",
    },
    "npm-update": {
        "label": "Update the npm launcher",
        "command": "npm update -g brnrd",
    },
}


def shell_catalog() -> list[dict[str, Any]]:
    """Bundled shells and cores, independent of this machine's login/probes.

    Read both registries: an auth/provider profile can add a core without
    changing runner_cores, and a core can ship without a runners.toml edit.
    Unknown shells get their own name rather than silently disappearing.
    """
    import shlex
    from . import runner_cores

    profiles = _bundled_runner_profiles()
    cores = runner_cores.all_cores()
    rows: dict[str, dict[str, Any]] = {}
    for name, entry in {**profiles, **cores}.items():
        shell = (
            entry.get("shell")
            or entry.get("binary")
            or shlex.split(entry.get("cmd", name))[0]
        )
        row = rows.setdefault(
            shell, {"slug": shell, "label": SHELL_LABELS.get(shell, shell), "cores": []}
        )
        core = {
            "id": name,
            "model": entry.get("model") or "CLI default",
            "provider": entry.get("provider", ""),
        }
        row["cores"].append(core)
    order = list(SHELL_LABELS)
    return sorted(
        rows.values(),
        key=lambda row: (
            order.index(row["slug"]) if row["slug"] in order else len(order),
            row["slug"],
        ),
    )


def public_catalog() -> dict[str, Any]:
    """Build-time facts only; hosted availability still comes from Settings."""
    return {
        "shells": shell_catalog(),
        "gates": gate_names(),
        "gates": gate_names(),
        "providers": provider_catalog(),
        "doors": [
            {"slug": d.slug, "label": d.label, **({"tag": d.tag} if d.tag else {})}
            for d in DOORS
        ],
        "reachGroups": REACH_GROUPS,
        "copy": {"hostedReachNames": reach_labels(hosted_only=True)},
        "installRoutes": INSTALL_ROUTES,
    }


# Reach topology: a platform can have hosted and bring-your-own routes.
REACH_GROUPS = [
    {
        "slug": "hosted",
        "label": "hosted identities",
        "description": "brnrd-operated identities — no bot token or phone number to provision.",
        "surfaces": [
            {
                "id": "telegram-hosted",
                "label": "Telegram",
                "detail": "Message the shared brnrd bot; brnrd.dev relays the letter to the loom "
                "on your machine.",
                "icon": "telegram",
                "doorSlug": "telegram",
                "statusMode": "hosted",
                "loomConnector": True,
                "platformSlug": "telegram",
            },
            {
                "id": "whatsapp-hosted",
                "label": "WhatsApp",
                "detail": "Message the brnrd number; brnrd.dev relays the letter to the loom on "
                "your machine.",
                "icon": "whatsapp",
                "doorSlug": "whatsapp",
                "statusMode": "hosted",
                "loomConnector": True,
                "platformSlug": "whatsapp",
            },
        ],
    },
    {
        "slug": "apps",
        "label": "installable apps",
        "description": "brnrd gets an identity inside a workspace or repository you own.",
        "surfaces": [
            {
                "id": "github-app",
                "label": "GitHub App",
                "detail": "Issues, review requests, replies, and a managed identity for the "
                "resident’s pushes.",
                "icon": "github",
                "doorSlug": "github",
                "statusMode": "hosted",
                "loomConnector": True,
                "platformSlug": "github",
            },
            {
                "id": "slack-app",
                "label": "Slack App",
                "detail": "Workspace-installed ingress.",
                "icon": "slack-mono",
                "doorSlug": "slack",
                "statusMode": "hosted",
                "loomConnector": False,
                "platformSlug": "slack",
            },
        ],
    },
    {
        "slug": "byo",
        "label": "bring your own",
        "description": "your credentials, your identity, wired straight to the loom on your machine.",
        "surfaces": [
            {
                "id": "telegram-byo",
                "label": "Telegram bot",
                "detail": "Run your own bot token directly against the loom.",
                "icon": "telegram",
                "statusMode": "byo",
                "loomConnector": True,
                "platformSlug": "telegram",
            },
            {
                "id": "signal-byo",
                "label": "Signal",
                "detail": "Your own Signal number or device.",
                "icon": "signal",
                "statusMode": "byo",
                "loomConnector": False,
                "platformSlug": "signal",
            },
        ],
    },
    {
        "slug": "control",
        "label": "control",
        "description": "a surface for seeing and steering the resident, not another messaging identity.",
        "surfaces": [
            {
                "id": "web-dashboard",
                "label": "Web dashboard",
                "detail": "Your resident’s threads and receipts on brnrd.dev.",
                "icon": "dashboard",
                "doorSlug": "dashboard",
                "statusMode": "hosted",
                "loomConnector": True,
                "platformSlug": "dashboard",
                "heroLabel": "brnrd.dev",
                "diagramLabel": "web chat",
            }
        ],
    },
]


SHELL_SETUP = {
    "claude": "[Anthropic's setup guide](https://code.claude.com/docs/en/setup)",
    "codex": "[OpenAI's CLI guide](https://developers.openai.com/codex/cli/)",
    "grok": "[Grok's CLI guide](https://x.ai/cli)",
    "vibe": "[Vibe's setup guide](https://docs.mistral.ai/mistral-vibe/)",
}


def _bundled_runner_profiles() -> dict[str, dict[str, Any]]:
    import tomllib
    from pathlib import Path

    return tomllib.loads(Path(__file__).with_name("runners.toml").read_text())[
        "profiles"
    ]


def provider_catalog() -> list[dict[str, Any]]:
    """Registered loom bodies on a shared harness, not extra CLI installs.

    Defaults come only from the runtime registry. No home configuration or
    secret source is read to build public documentation.
    """
    from .loom.runtime import providers

    return [
        {
            "body": provider.name,
            "harness": providers.harness(provider.name),
            "model": provider.model,
            "url": provider.url,
            "usageUrl": provider.usage_url,
            "budgetUsd": provider.budget_usd,
            "runsOn": provider.runs_on or provider.name,
            "fuelReading": (
                provider.fuel_reading
                or (
                    "provider usage endpoint"
                    if provider.usage_url
                    else "recorded requests this calendar month against `budget_usd` ({budget:g})"
                )
            ).format(budget=provider.budget_usd),
        }
        for provider in providers.PROVIDERS.values()
    ]


def join_or(names: list[str]) -> str:
    return (
        ", ".join(names[:-1]) + " or " + names[-1] if len(names) > 1 else "".join(names)
    )


def reach_labels(*, hosted_only: bool = False, diagram: bool = False) -> list[str]:
    """Working loom routes, deduplicated by platform, in the catalog's order."""
    labels = {}
    for group in REACH_GROUPS:
        if hosted_only and group["slug"] not in {"hosted", "apps"}:
            continue
        for surface in group["surfaces"]:
            if not surface["loomConnector"]:
                continue
            slug = surface["platformSlug"]
            label = surface.get("diagramLabel") if diagram else None
            labels.setdefault(
                slug, label or surface.get("heroLabel") or door(slug).label
            )
    return list(labels.values())


def self_hosted_labels(*, diagram: bool = False) -> list[str]:
    return [
        ("dashboard" if diagram else "the web") if d.is_brnrd_dev else d.label
        for d in DOORS
        if d.shipped()
    ]


INSTALL_ROUTES["legacy-uv"] = {
    "label": "Retired uv install",
    "command": "uv tool install brnrd",
    "retired": True,
}
INSTALL_ROUTES["npx-command"] = {
    "label": "One-off launcher command",
    "command": "npx brnrd <command>",
}


def gate_names() -> list[str]:
    from .gates import BUILTIN_GATES

    return list(BUILTIN_GATES)
