"""Task 2B — dynamic Core registry for brr's cost-aware Shell/Core selection.

When a new model ships, it should be available to the selector as soon as
this file is updated — no new runner profile entry required. This module is
the "live source" the selector reads; static ``runners.md`` profile metadata
becomes *defaults/overrides* on top of it
(``kb/plan-repo-gardening.md`` §2B).

**Design:** neither ``claude`` nor ``codex`` expose a model-list CLI subcommand
today. The probe is therefore: if the Shell binary is on PATH, all Cores
declared for that Shell in the bundled registry are available. The registry
ships as a typed Python dict (no separate data file needed at this scale; split
if it grows past ~100 entries). Each Core entry carries the same metadata shape
as a ``RunnerProfile`` so :func:`available_cores` can hand the result directly
to :func:`runner_select.select_runner`. The daemon resolver uses
``generated_profile_entries()`` to turn the same registry rows into concrete
profiles with model flags inserted into the Shell command.

Capability metadata is layered on top from the packaged
``runner-capabilities.json`` cache. Hand-set ``class`` on a Core entry wins;
when it is absent, the capability cache may derive economy/balanced/strong from
benchmark scores. Empty benchmark scores stay empty rather than inventing a
capability claim.

**Claude aliases vs. exact IDs:** Claude Code's ``--model`` flag accepts short
aliases (``haiku``, ``sonnet``, ``opus``, ``fable``) that always resolve to the
latest model in that family. The bundled Claude entries use these aliases so the
rack stays fresh without a brr release on every model bump. The ledger attests
the *actual* Core from the Shell result on every wake, so alias drift is visible
after the fact even when we do not know the resolved ID at request time.

When reproducibility matters more than freshness, add a ``pin:`` field with an
exact model ID (e.g. ``"claude-sonnet-4-6"``). When ``pin:`` is set it overrides
the alias as the ``--model`` flag value; ``model:`` still shows in the catalog as
the logical tier name. Codex entries use exact IDs (no alias family exists);
their staleness is handled by :func:`stale_entries`.

**TTL / staleness:** the registry is static within a brr release. Operators
who need to add a model before the next brr release add an entry to their own
``<account home>/runners.md`` — those profile records override and extend this
registry. A ``freshness_date`` field records when an entry was last verified;
:func:`stale_entries` flags entries older than a configurable threshold.
"""

from __future__ import annotations

import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import time
from typing import Any

from . import account, runner_capabilities, runner_select

# Shells brnrd ships first-class knowledge for. No single prior definition
# existed in code (closest anchors: the `_BUNDLED_CORES` shells below, the
# hook flavours `hooks.render_native` knows, and `runner_quota._provider_key`'s
# prefix list — all agree on these two, and all must move in lockstep with
# this set). Model probing / Core fabrication (`_probed_core_entries`) is
# restricted to these shells: splicing a probed `--model X` into a *custom*
# declared cmd fabricates `<name>-<model>` variants that auto-selection then
# prefers over the profile the user actually declared. Custom profiles opt in
# per-profile with `probe_models: true`.
BUNDLED_SHELLS: frozenset[str] = frozenset({"claude", "codex"})

# The Claude family aliases known at the time of writing.  Documentation, not
# the test — see :func:`is_alias_tracked` for why the *check* is structural.
CLAUDE_ALIASES: frozenset[str] = frozenset({"haiku", "sonnet", "opus", "fable"})

# What separates an alias from an exact model ID, structurally: an exact ID
# carries a version (``claude-fable-5``, ``gpt-5.6-sol``) and therefore a digit
# or a separator; an alias is a bare family word.  This is the property, and
# the membership list above is only a record of today's members.
_BARE_FAMILY_WORD = re.compile(r"^[a-z]+$")

_PROBE_TIMEOUT_S = 2.0
_VERSION_PROBE_TIMEOUT_S = 2.0
# A vendor feed omission is not evidence that a previously listed core died.
# Keep the last observation usable for one day, then keep the row only as an
# explicit unavailable pin/role instead of silently deleting it.
CODEX_FEED_GRACE_SECONDS = 24 * 60 * 60
_CODEX_FEED_CACHE_SCHEMA = 1
_CODEX_FEED_CACHE_NAME = "codex-model-catalog.json"
_VERSION_RE = re.compile(r"\b\d+(?:\.\d+){1,3}\b")
_MODEL_TOKEN_RE = re.compile(
    r"\b(?:claude|gpt|o\d|llama|mistral|qwen|deepseek|devstral|grok)"
    r"[A-Za-z0-9_.:/+-]*\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Bundled Core registry
# ---------------------------------------------------------------------------
# Format per entry:
#   "profile_name": {         # becomes RunnerProfile.name / .profile
#     "shell": "<cli_name>",  # binary that must be on PATH
#     "model": "<alias>",     # the Core — alias for claude, exact ID for codex
#     "pin": "<exact_id>",    # optional: overrides model as --model flag value
#     "provider": "...",
#     "class": "economy"|"balanced"|"strong",
#     "cost_rank": <int>,     # lower = cheaper (tune freely)
#     "freshness_date": "YYYY-MM-DD",
#   }
#
# Claude entries use the short alias ("haiku", "sonnet", "opus", "fable") so
# the rack stays current across model bumps without a brr release.  Add "pin:"
# with an exact model ID for reproducible pinning.
#
# Entries where "class" is omitted stay unclassed (the selector treats them
# as unknown-cost, sorted after all classed profiles).

_BUNDLED_CORES: dict[str, dict[str, Any]] = {
    # Shell blocks follow popularity (grok, then vibe), not class or cost.
    # Grok Build selects with `-m`. These ids are the menu shipped with the
    # CLI (headless guide examples plus grok-4.5 / grok-4.7 / the build-fast
    # variant). No row claims a price: quota is not instrumented, and an
    # unclassed core stays out of cost-aware auto-selection. Pin one by name.
    "grok-4.5": {
        "shell": "grok", "model": "grok-4.5",
        "provider": "xai", "class": None, "cost_rank": None,
        "freshness_date": "2026-10-05",
    },
    "grok-4.6": {
        "shell": "grok", "model": "grok-4.6",
        "provider": "xai", "class": None, "cost_rank": None,
        "freshness_date": "2026-10-05",
    },
    "grok-4.7": {
        "shell": "grok", "model": "grok-4.7",
        "provider": "xai", "class": None, "cost_rank": None,
        "freshness_date": "2026-10-05",
    },
    "grok-4.7-build-fast": {
        "shell": "grok", "model": "grok-4.7-build-fast",
        "provider": "xai", "class": None, "cost_rank": None,
        "freshness_date": "2026-10-05",
    },
    # Vibe uses config aliases and an invocation-scoped environment override,
    # not a --model option. Local requires the user's own inference server;
    # none of these rows claims its availability, billing or relative cost.
    "vibe-mistral-medium-3.5": {
        "shell": "vibe", "model": "mistral-medium-3.5",
        "provider": "mistral", "class": None, "cost_rank": None,
        "freshness_date": "2026-09-29",
    },
    "vibe-glm-5-3": {
        "shell": "vibe", "model": "glm-5-3",
        "provider": "mistral", "class": None, "cost_rank": None,
        "freshness_date": "2026-09-29",
    },
    "vibe-local": {
        "shell": "vibe", "model": "local",
        "provider": "local", "class": None, "cost_rank": None,
        "freshness_date": "2026-09-29",
    },
    # ── Claude (Anthropic) ──────────────────────────────────────────────
    # Claude Code's --model flag accepts short aliases ("haiku", "sonnet",
    # "opus", "fable") that always resolve to the latest model in that
    # family.  We use aliases here so the rack stays fresh by construction;
    # add a "pin:" field (exact model ID) when reproducibility matters more.
    "claude-haiku": {
        "shell": "claude",
        "model": "haiku",
        "provider": "anthropic",
        "class": "economy",
        "cost_rank": 10,
        "freshness_date": "2026-07-20",
    },
    "claude-sonnet": {
        "shell": "claude",
        "model": "sonnet",
        "provider": "anthropic",
        "class": "balanced",
        "cost_rank": 30,
        "freshness_date": "2026-07-20",
    },
    "claude-opus": {
        "shell": "claude",
        "model": "opus",
        "provider": "anthropic",
        "class": "strong",
        "cost_rank": 50,
        "freshness_date": "2026-07-20",
    },
    "claude-fable": {
        "shell": "claude",
        "model": "fable",
        "provider": "anthropic",
        # Priciest core in the rack (maintainer-confirmed 2026-07-11);
        # was mislabeled economy/rank-15 in the 2026-06-29 seed.
        "class": "strong",
        "cost_rank": 55,
        "freshness_date": "2026-07-20",
    },
    # ── Codex (OpenAI) ──────────────────────────────────────────────────
    # codex exec -m <model> selects the Core. The GPT-5.6 family maps onto
    # the three tiers: luna (economy) / terra (balanced) / sol (frontier).
    # IDs verified against ~/.codex/models_cache.json + a live exec on
    # 2026-07-11 (codex-cli 0.144.1); gpt-5-codex no longer exists.
    # Older families (5.5, 5.4, 5.4-mini) still resolve and are surfaced
    # by the models-cache probe rather than pinned here.
    "codex-gpt-5.6-luna": {
        "shell": "codex",
        "model": "gpt-5.6-luna",
        "provider": "openai",
        "class": "economy",
        "cost_rank": 20,
        "freshness_date": "2026-07-11",
    },
    "codex-gpt-5.6-terra": {
        "shell": "codex",
        "model": "gpt-5.6-terra",
        "provider": "openai",
        "class": "balanced",
        "cost_rank": 30,
        "freshness_date": "2026-07-11",
    },
    "codex-gpt-5.6-sol": {
        "shell": "codex",
        "model": "gpt-5.6-sol",
        "provider": "openai",
        "class": "strong",
        "cost_rank": 45,
        "freshness_date": "2026-07-11",
    },
}


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------


def all_cores() -> dict[str, dict[str, Any]]:
    """The full bundled Core registry, keyed by profile name."""
    return dict(_BUNDLED_CORES)


def is_alias_tracked(entry: dict[str, Any]) -> bool:
    """True when *entry* resolves via a Shell alias that always tracks the latest model.

    An alias-tracked Core is never stale: the Shell resolves the alias to the
    latest model in that family at dispatch time, so ``freshness_date`` carries
    no staleness signal for these entries.  A ``pin:`` field overrides the alias
    with an exact model ID, making the entry behave as pinned — the pin can age.

    Only the ``claude`` Shell exposes named family aliases; :data:`CLAUDE_ALIASES`
    records the ones known today but is *not* what this checks.  The test is
    structural — a bare family word (no version, no separator) as opposed to an
    exact model ID — so a family Anthropic ships tomorrow is classified right
    without an edit here.  A ``pin:`` always defeats alias tracking, whatever
    the shell.
    """
    if _str(entry.get("pin")):
        return False  # explicit pin → pinned semantics, can age
    shell = (_str(entry.get("shell")) or "").lower()
    model = (_str(entry.get("model")) or "").lower()
    if shell != "claude" or not model:
        return False
    # Structural, not a membership test against CLAUDE_ALIASES. A class defined
    # by listing its members meets the member nobody listed: the day Anthropic
    # ships a new family word, a list-based check would quietly classify it as
    # pinned and render it stale forever — which is the exact inversion this
    # function exists to end, arriving one alias later. The property is that an
    # exact model ID carries a version and an alias does not.
    return bool(_BARE_FAMILY_WORD.match(model))


def stale_entries(
    registry: dict[str, dict[str, Any]],
    now: datetime.date | str | None = None,
    threshold_days: int = 30,
) -> dict[str, dict[str, Any]]:
    """Registry entries whose ``freshness_date`` is older than *threshold_days*.

    Returns the subset of *registry* whose entries have a parseable
    ``freshness_date`` that predates *now* by more than *threshold_days*.
    Entries with no ``freshness_date`` or an unparseable one are excluded
    from the result (not flagged as stale — absence of data is not staleness).

    **Alias-tracked entries are always excluded** regardless of their
    ``freshness_date``.  An alias-tracked Core (e.g. Claude's ``sonnet``)
    resolves to the latest model in that family at dispatch time, so the
    registry date has no staleness meaning.  Pinned entries (exact model IDs,
    or alias entries that carry a ``pin:`` field) are checked normally.

    *now* defaults to today's date when omitted; pass a ``datetime.date`` or
    an ISO-8601 string to compare against a fixed point (useful in tests).
    """
    if now is None:
        today = datetime.date.today()
    elif isinstance(now, str):
        today = datetime.date.fromisoformat(now)
    else:
        today = now
    threshold = datetime.timedelta(days=threshold_days)
    out: dict[str, dict[str, Any]] = {}
    for name, entry in registry.items():
        if is_alias_tracked(entry):
            continue  # alias-tracked: resolves at dispatch, date has no staleness meaning
        raw = _str(entry.get("freshness_date"))
        if not raw:
            continue
        try:
            freshness = datetime.date.fromisoformat(raw)
        except ValueError:
            continue
        if today - freshness > threshold:
            out[name] = entry
    return out


def effective_model(entry: dict[str, Any]) -> str | None:
    """The ``--model`` flag value for *entry*: ``pin`` when set, else ``model``.

    ``model`` holds the logical tier name (alias for Claude, exact ID for
    Codex).  ``pin`` is the optional reproducibility override — an exact model
    ID that takes precedence over the alias when set.  The command builder and
    any consumer that needs to pass a value to ``--model`` should call this
    rather than reading ``model`` directly.
    """
    return _str(entry.get("pin")) or _str(entry.get("model"))


def probe_shell_models(
    shell_name: str,
    *,
    timeout: float = _PROBE_TIMEOUT_S,
    allow_help: bool = True,
) -> tuple[str, ...]:
    """Best-effort model discovery from the Shell itself.

    Menus set `allow_help=False` so they only read local data and never launch a CLI.

    Some CLIs expose model choices in help output while offering no stable
    ``list models`` subcommand. This probe is deliberately small and bounded:
    run the Shell's local help path with a short timeout, parse only model-ish
    tokens on model-related lines, and fall back to the bundled registry when
    nothing is exposed. It never touches the network intentionally.

    The expensive part (the subprocess probe) is memoized; whether the Shell
    is *on PATH at all* is not — that check runs live on every call and feeds
    the cache key (see :func:`_probe_shell_models_cached`), so a Shell that
    goes from absent to present is picked up on the very next call, in-process,
    with no daemon restart and no TTL to wait out. Before this split the whole
    function — PATH check included — sat behind one ``lru_cache``: a shell
    probed while not yet installed memoized ``()`` for the rest of the
    process's life, and installing the shell afterwards changed nothing until
    a restart (#1519 — a codex-only adopter's spool rack stayed dark on a
    working machine).

    Disk discovery (:func:`_models_from_disk`) is merged *here*, live, on
    every call — the cache below memoizes only the subprocess spawn. Codex
    rewrites ``models_cache.json`` on its own schedule, so no key this cache
    could carry would make caching that read safe; it has to sit outside
    the boundary entirely.
    """
    shell = shell_name.strip()
    if not shell:
        return ()
    on_path = shutil.which(shell) is not None
    if not on_path:
        return ()
    models = _models_from_disk(shell)
    if models or not allow_help:
        # Codex's model feed is authoritative. Its help usually describes the
        # flag without enumerating models, so skip the cold subprocess probe.
        return tuple(models)
    return _probe_shell_models_cached(shell, on_path, timeout=timeout)


@lru_cache(maxsize=32)
def _probe_shell_models_cached(
    shell_name: str,
    on_path: bool,
    *,
    timeout: float = _PROBE_TIMEOUT_S,
) -> tuple[str, ...]:
    """The memoized half of :func:`probe_shell_models`: the subprocess spawn only.

    Disk discovery lives one level up (see :func:`probe_shell_models`) —
    only the expensive, slow-changing subprocess call belongs behind a cache.

    Keyed on ``on_path`` (in addition to ``shell_name``/``timeout``) so a
    PATH flip is a cache *miss*, not a stale hit — the fix is the key, not a
    TTL. ``probe_shell_models.cache_clear`` (below) still resets this table;
    existing callers/tests that reach for it by that name keep working
    unchanged.
    """
    if not on_path:
        return ()
    binary = shutil.which(shell_name)
    if not binary:
        return ()
    models: list[str] = []
    for cmd in _probe_commands(shell_name, binary):
        try:
            proc = subprocess.run(
                cmd,
                input="",
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        models.extend(
            _models_from_text((proc.stdout or "") + "\n" + (proc.stderr or ""))
        )
    return tuple(dict.fromkeys(models))


# Preserve the pre-split public API: every existing caller/test reaches for
# ``probe_shell_models.cache_clear()`` by that name (`tests/test_runner_cores.py`,
# `tests/test_runner.py`) to reset state between probe scenarios. Proxying it
# here means none of them need to change for the split above.
probe_shell_models.cache_clear = _probe_shell_models_cached.cache_clear
probe_shell_models.cache_info = _probe_shell_models_cached.cache_info


def available_cores(
    *,
    extra: dict[str, dict[str, Any]] | None = None,
) -> list[runner_select.RunnerProfile]:
    """Cores whose Shell binary is on PATH, as :class:`~runner_select.RunnerProfile` records.

    *extra* lets the caller inject project-level override entries (from
    ``runners.md`` frontmatter) that extend or supersede the bundled
    registry. Entries in *extra* win over bundled entries with the same name.

    The result is sorted cheapest-first (by cost_rank, then name), matching
    the convention :func:`runner_select.select_runner` expects. Only
    local-Shell profiles (no relay) are included — relay Cores are never
    auto-available here.
    """
    registry = dict(_BUNDLED_CORES)
    registry.update(_probed_core_entries(set(_registry_shells(registry))))
    if extra:
        registry.update(extra)

    out: list[runner_select.RunnerProfile] = []
    for name, entry in registry.items():
        shell = str(entry.get("shell") or name).strip()
        if not shell or shutil.which(shell) is None:
            continue
        # Look up capability by the effective model (pin overrides alias).
        cap_meta = runner_capabilities.metadata_for_model(effective_model(entry))
        profile = runner_select.RunnerProfile(
            name=name,
            profile=shell,  # invoke the base Shell; Core is in cmd/model
            shell=shell,
            model=_str(entry.get("model")),
            provider=_str(entry.get("provider")),
            owner="user",
            cost_class=_class_for_entry(entry),
            cost_rank=_int(entry.get("cost_rank")),
            capability_score=_float(cap_meta.get("capability_score")),
            capability_source=_str(cap_meta.get("capability_source")),
            capability_freshness=_str(cap_meta.get("capability_freshness")),
        )
        if profile.is_relay:
            continue
        out.append(profile)

    out.sort(key=lambda p: (p.rank, p.name))
    return out


def cores_for_shell(shell_name: str) -> list[runner_select.RunnerProfile]:
    """All bundled Cores declared for *shell_name*, regardless of PATH."""
    shell_lower = shell_name.strip().lower()
    out: list[runner_select.RunnerProfile] = []
    for name, entry in _BUNDLED_CORES.items():
        declared_shell = str(entry.get("shell") or "").strip().lower()
        if declared_shell != shell_lower:
            continue
        cap_meta = runner_capabilities.metadata_for_model(entry.get("model"))
        out.append(
            runner_select.RunnerProfile(
                name=name,
                profile=declared_shell,
                shell=declared_shell,
                model=_str(entry.get("model")),
                provider=_str(entry.get("provider")),
                owner="user",
                cost_class=_class_for_entry(entry),
                cost_rank=_int(entry.get("cost_rank")),
                capability_score=_float(cap_meta.get("capability_score")),
                capability_source=_str(cap_meta.get("capability_source")),
                capability_freshness=_str(cap_meta.get("capability_freshness")),
            )
        )
    out.sort(key=lambda p: (p.rank, p.name))
    return out


def generated_profile_entries(
    declared_profiles: dict[str, dict[str, Any]] | None = None,
    *,
    probe: bool = True,
) -> dict[str, dict[str, Any]]:
    """Invokable profile entries generated from the bundled Core registry.

    ``available_cores()`` exposes registry entries as selector records. The
    daemon also needs a concrete profile name it can pass to ``_build_cmd``.
    This helper derives those profiles from the Shell's declared base profile:
    copy hook/quota metadata from the base Shell, insert the Core's model flag
    into the base command, and keep project-declared profiles authoritative
    *per field*: the caller (``runner._selection_profiles``) overlays declared
    fields on top of the generated twin, so a declaration that only pins
    ``cmd`` still inherits the registry's model/class/cost metadata instead
    of silently shedding it.
    If a declared base profile carries an ``auth_variant`` flag (for example
    Claude's ``--bare`` / ``ANTHROPIC_API_KEY`` path), generate the same Core
    names under that base profile too. The Core metadata still comes from this
    registry; the profile supplies only the authentication/command variant.

    A registry Core is generated only when its Shell has a declared base profile
    in the active ``runners.md`` source. That keeps an operator's own
    ``<account home>/runners.md`` from unexpectedly reintroducing bundled
    Shells it chose not to declare.

    CLI-help model probing (and the ``<name>-<model>`` profiles it
    fabricates) runs only for bundled Shells (:data:`BUNDLED_SHELLS`) and
    for custom declared profiles that set ``probe_models: true`` — see
    :func:`_probe_eligible_shells`.
    """
    declared = declared_profiles or {}
    registry = dict(_BUNDLED_CORES)
    if probe:
        registry.update(
            _probed_core_entries(_probe_eligible_shells(declared), registry)
        )
    out: dict[str, dict[str, Any]] = {}
    for core_name, entry in registry.items():
        shell = _str(entry.get("shell"))
        model = _str(entry.get("model"))
        if not shell or not model:
            continue
        bases = _base_profiles_for_shell(declared, shell)
        if not bases:
            continue
        # ``pin`` overrides the alias as the actual ``--model`` flag value.
        pin = _str(entry.get("pin"))
        model_flag = pin or model
        for base_name, base in bases:
            name = _generated_profile_name(core_name, shell, base_name)
            if name in out:
                continue
            cmd = _cmd_with_model(shell, _str(base.get("cmd")) or shell, model_flag)
            generated: dict[str, Any] = {
                "binary": _str(base.get("binary")) or shell,
                "cmd": cmd,
                "shell": shell,
                "model": model,
                "provider": _str(entry.get("provider")) or _str(base.get("provider")),
                "owner": _str(entry.get("owner")) or _str(base.get("owner")) or "user",
                "class": _class_for_entry(entry),
                "cost_rank": _int(entry.get("cost_rank")),
                "freshness_date": _str(entry.get("freshness_date")),
                "freshness_source": _str(entry.get("freshness_source")),
                "generated_core": True,
            }
            if pin:
                generated["pin"] = pin
            if _int(entry.get("vendor_priority")) is not None:
                generated["vendor_priority"] = _int(entry.get("vendor_priority"))
            display = _str(entry.get("display_name"))
            if not display and shell == "codex":
                # Hand-authored registry rows never met the feed; the feed
                # still knows their display name by slug.
                display = _str((_codex_disk_entries().get(model) or {}).get("display_name"))
            if display:
                generated["display_name"] = display
            upgrade = entry.get("upgrade")
            if isinstance(upgrade, dict):
                generated["upgrade"] = upgrade
            generated.update(runner_capabilities.metadata_for_model(model))
            hooks = _str(entry.get("hooks")) or _str(base.get("hooks"))
            if hooks:
                generated["hooks"] = hooks
            quota_source = _str(entry.get("quota_source")) or _str(
                base.get("quota_source")
            )
            if quota_source:
                generated["quota_source"] = quota_source
            auth_variant = _str(base.get("auth_variant"))
            if auth_variant:
                generated["auth_variant"] = auth_variant
            auth_env = _str(base.get("auth_env"))
            if auth_env:
                generated["auth_env"] = auth_env
            out[name] = generated
    return out


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _registry_shells(registry: dict[str, dict[str, Any]]) -> list[str]:
    shells: list[str] = []
    for entry in registry.values():
        shell = _str(entry.get("shell"))
        if shell:
            shells.append(shell)
    return list(dict.fromkeys(shells))


def _flag(value: Any) -> bool:
    """A frontmatter boolean: real bool, or a truthy string spelling."""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"true", "yes", "on", "1"}


def _probe_eligible_shells(
    declared_profiles: dict[str, dict[str, Any]],
) -> set[str]:
    """Declared shells that model probing may fabricate Core variants for.

    Bundled shells (:data:`BUNDLED_SHELLS`) are always eligible — brnrd owns
    their probe semantics. A custom/declared shell is eligible only when at
    least one of its profiles sets ``probe_models: true``; without that
    opt-in, a declared profile is exactly what the user wrote — no
    fabricated ``<name>-<model>`` siblings for auto-selection to prefer.
    """
    shells: set[str] = set()
    for name, profile in declared_profiles.items():
        profile = profile if isinstance(profile, dict) else {}
        shell = _str(profile.get("shell")) or _str(profile.get("binary")) or name
        if not shell:
            continue
        if shell in BUNDLED_SHELLS or _flag(profile.get("probe_models")):
            shells.add(shell)
    return shells


def _probe_commands(shell: str, binary: str) -> list[list[str]]:
    if shell == "codex":
        return [[binary, "exec", "--help"], [binary, "--help"]]
    return [[binary, "--help"]]


def _codex_cache_path() -> Path:
    home = os.environ.get("CODEX_HOME") or str(Path.home() / ".codex")
    return Path(home) / "models_cache.json"


def _codex_feed_cache_path() -> Path:
    """Machine-scoped last-known Codex feed, separate from vendor state."""
    return account.state_root() / _CODEX_FEED_CACHE_NAME


def _codex_cache_payload() -> dict[str, Any]:
    """The full parsed ``models_cache.json``, or ``{}`` when absent/malformed.

    Not memoized — codex refreshes this file from its own network calls, and
    the read is a single small local JSON parse (no subprocess), so a cache
    here would only risk staleness for no measured cost saved. Callers that
    need the model list only (:func:`_codex_disk_entries`) and callers that
    need the feed's own freshness (:func:`_codex_feed_fetched_at`,
    :func:`stale_entries`'s live half) share this one read.
    """
    try:
        payload = json.loads(_codex_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _codex_disk_entries() -> dict[str, dict[str, Any]]:
    """Full parsed rows from ``models_cache.json``, keyed by slug.

    Carries every field the old ``_models_from_disk`` threw away: ``priority``
    (:func:`_probed_core_entries`'s rank signal) and the vendor's own
    ``upgrade`` block (``{model, retirement_at, migration_markdown}`` — read
    by :func:`retirement_status`) when a Core is being retired. Hidden
    entries (``visibility: "hide"``) are internal models, not selectable
    Cores, same exclusion as before.
    """
    return _codex_feed_entries()


def _codex_feed_fetched_at() -> str | None:
    """The live codex feed's own ``fetched_at`` — the measured freshness signal.

    Codex refreshes ``models_cache.json`` from its own network calls; this
    timestamp records when that last happened, independent of any hand-typed
    ``freshness_date`` in brnrd's own registry.
    """
    return _str(_codex_cache_payload().get("fetched_at"))


def _feed_epoch(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = _str(value)
    if not text:
        return None
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _feed_iso(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.datetime.fromtimestamp(
        epoch, tz=datetime.timezone.utc
    ).isoformat().replace("+00:00", "Z")


def _codex_feed_cache_key() -> str:
    try:
        return str(_codex_cache_path().resolve())
    except OSError:
        return str(_codex_cache_path())


def _load_codex_feed_cache() -> dict[str, Any]:
    try:
        payload = json.loads(
            _codex_feed_cache_path().read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_codex_feed_cache(payload: dict[str, Any]) -> None:
    path = _codex_feed_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        # Discovery remains fail-open if the state directory is read-only.
        pass


def _parse_codex_models(payload: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    """Parse a valid vendor model list; ``None`` means no measured feed."""
    entries = payload.get("models")
    if not isinstance(entries, list):
        return None
    out: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("visibility") or "").strip().lower() == "hide":
            continue
        slug = _str(entry.get("slug"))
        if not slug or not _valid_model_token(slug):
            continue
        row: dict[str, Any] = {}
        priority = entry.get("priority")
        if isinstance(priority, (int, float)) and not isinstance(priority, bool):
            row["priority"] = priority
        for key in ("display_name", "description"):
            text = _str(entry.get(key))
            if text:
                row[key] = text[:200]
        upgrade = entry.get("upgrade")
        if isinstance(upgrade, dict):
            trimmed = {
                key: upgrade.get(key)
                for key in ("model", "retirement_at", "migration_markdown")
                if upgrade.get(key) is not None
            }
            if trimmed:
                row["upgrade"] = trimmed
        out[slug] = row
    return out


def _codex_feed_entries() -> dict[str, dict[str, Any]]:
    """Merge the current Codex feed with a bounded last-known-good cache.

    A valid feed refresh updates the per-model observation time. A model that
    disappears is retained as ``last-known`` through the grace window and as
    ``expired`` afterwards. An invalid/missing feed never refreshes age.
    """
    payload = _codex_cache_payload()
    current = _parse_codex_models(payload)
    now = time.time()
    cache = _load_codex_feed_cache()
    feeds = cache.get("feeds")
    if not isinstance(feeds, dict):
        feeds = {}
    key = _codex_feed_cache_key()
    prior = feeds.get(key)
    if not isinstance(prior, dict):
        prior = {}
    remembered = prior.get("models")
    if not isinstance(remembered, dict):
        remembered = {}

    observed_at = _feed_epoch(payload.get("fetched_at")) if current is not None else None
    if observed_at is None and current is not None:
        observed_at = now
    if current is not None:
        for model, row in current.items():
            remembered[model] = {
                "row": row,
                "last_seen_at": observed_at,
            }
        feeds[key] = {
            "models": remembered,
            "updated_at": now,
        }
        cache = {"schema": _CODEX_FEED_CACHE_SCHEMA, "feeds": feeds}
        _save_codex_feed_cache(cache)

    result: dict[str, dict[str, Any]] = {}
    current_models = set(current or {})
    for model, saved in remembered.items():
        if not isinstance(saved, dict) or not isinstance(saved.get("row"), dict):
            continue
        last_seen = _feed_epoch(saved.get("last_seen_at"))
        age = None if last_seen is None else max(0.0, now - last_seen)
        state = "working" if model in current_models else (
            "last-known" if age is not None and age <= CODEX_FEED_GRACE_SECONDS else "expired"
        )
        row = dict(saved["row"])
        row.update({
            "feed_state": state,
            "feed_last_seen_at": _feed_iso(last_seen),
            "feed_age_seconds": int(age) if age is not None else None,
        })
        result[model] = {key: value for key, value in row.items() if value is not None}
    return result


def codex_feed_status(
    model: str, *, now: float | None = None,
) -> dict[str, Any]:
    """Return measured feed truth for one Codex model, without probing it."""
    model = model.strip()
    entries = _codex_feed_entries()
    if model in entries:
        status = dict(entries[model])
        if now is not None and status.get("feed_last_seen_at"):
            last_seen = _feed_epoch(status["feed_last_seen_at"])
            if last_seen is not None:
                age = max(0.0, now - last_seen)
                status["feed_age_seconds"] = int(age)
                if status.get("feed_state") != "working":
                    status["feed_state"] = (
                        "last-known" if age <= CODEX_FEED_GRACE_SECONDS else "expired"
                    )
        return status
    if _parse_codex_models(_codex_cache_payload()) is not None:
        return {"feed_state": "not-listed"}
    return {"feed_state": "unmeasured"}


def _models_from_disk(shell: str) -> list[str]:
    """Model IDs the Shell itself keeps on disk — the authoritative probe.

    Codex maintains ``$CODEX_HOME/models_cache.json`` (refreshed by the CLI
    on its own network calls; we only read it). Help-text probing never
    surfaces codex model lists, so this file is the primary discovery source
    for that Shell.
    """
    if shell != "codex":
        return []
    return list(_codex_feed_entries().keys())


def retirement_status(
    entry: dict[str, Any], *, now: "datetime.datetime | None" = None
) -> dict[str, Any] | None:
    """The vendor's own retirement verdict for *entry*'s effective model.

    Reads ``upgrade`` straight off *entry* when the registry already carries
    it (a discovered codex Core, populated by :func:`_probed_core_entries`
    from the live feed at discovery time); otherwise falls back to a live
    disk lookup, so a *bundled*, hand-authored row is not exempt from the
    same check the day its pinned model is the one that gets retired.

    Returns ``None`` when there is nothing to report (no ``upgrade`` block —
    not retired, and no successor named); otherwise a dict with ``retired``
    (bool — has ``retirement_at`` already passed), ``retirement_at``,
    ``successor`` (the vendor-named replacement model), and
    ``migration_markdown`` (the vendor's own migration prose, when present).

    A core whose retirement has passed still resolves here — this function
    only reports the verdict; :func:`~brr.runner._catalog_record` (the live
    catalog projection) is where that verdict becomes a visible mark rather
    than a plain selectable option, per the maintainer's stated prior:
    shown, marked, with the successor named — hiding it makes a pinned
    config fail silently, the same disease one layer down.
    """
    upgrade = entry.get("upgrade")
    if not isinstance(upgrade, dict):
        shell = (_str(entry.get("shell")) or "").lower()
        model = effective_model(entry)
        if shell == "codex" and model:
            disk = _codex_disk_entries().get(model.strip())
            upgrade = disk.get("upgrade") if disk else None
    if not isinstance(upgrade, dict):
        return None
    retirement_at = _str(upgrade.get("retirement_at"))
    successor = _str(upgrade.get("model"))
    migration = _str(upgrade.get("migration_markdown"))
    if not retirement_at and not successor:
        return None
    retired = False
    if retirement_at:
        try:
            deadline = datetime.datetime.fromisoformat(
                retirement_at.replace("Z", "+00:00")
            )
        except ValueError:
            deadline = None
        if deadline is not None:
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=datetime.timezone.utc)
            current = now or datetime.datetime.now(datetime.timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=datetime.timezone.utc)
            retired = current >= deadline
    return {
        "retired": retired,
        "retirement_at": retirement_at,
        "successor": successor,
        "migration_markdown": migration,
    }


def catalog_freshness(
    entry: dict[str, Any],
    *,
    now: "datetime.date | str | None" = None,
    threshold_days: int = 30,
) -> dict[str, Any]:
    """Re-derive one catalog row's staleness from a *measured* signal.

    Three sources, tried in the order that actually applies — never more
    than one is true for a given entry:

    1. **The live codex feed.** When *entry*'s effective model is currently
       known to ``models_cache.json``, judge freshness against the feed's
       own ``fetched_at`` (:func:`_codex_feed_fetched_at`) — how old the
       *vendor's* answer is — not a hand-typed ``freshness_date`` several
       commits old. This is the inversion fix: a codex row backed by a feed
       fetched minutes ago no longer flags stale because nobody bumped a
       string, and a row the feed no longer lists at all falls through to
       case 3 rather than reading as artificially fresh.
    2. **Alias tracking.** A Claude alias (``sonnet``) resolves to the
       latest model in its family at dispatch time — never stale, by
       construction, regardless of any date (:func:`is_alias_tracked`).
    3. **The hand-authored floor.** What's left once neither measurement
       applies: a ``pin:`` (exact model ID — reproducibility chosen over
       freshness) on a Shell with no live discovery feed. Today that means
       Claude pins only. Nothing *measures* whether a pinned Claude model ID
       is still current — the entitlement probe that would (a live
       ``-p "ok"`` call) is unbuilt — so ``freshness_date`` stays the honest
       floor for exactly this case: it records "last verified by a human",
       never "still true".

    Returns ``{"stale": bool, "source": "codex-feed" | "alias-tracked" |
    "pinned-date" | "unmeasured", "measured_at": str | None}``.
    """
    if now is None:
        today = datetime.date.today()
    elif isinstance(now, str):
        today = datetime.date.fromisoformat(now)
    else:
        today = now
    threshold = datetime.timedelta(days=threshold_days)

    shell = (_str(entry.get("shell")) or "").lower()
    model = effective_model(entry)
    if shell == "codex" and model:
        feed_status = codex_feed_status(model)
        feed_state = feed_status.get("feed_state")
        if feed_state == "expired":
            return {
                "stale": True,
                "source": "codex-feed-expired",
                "measured_at": feed_status.get("feed_last_seen_at"),
            }
        if feed_state == "last-known":
            return {
                "stale": True,
                "source": "codex-feed-last-known",
                "measured_at": feed_status.get("feed_last_seen_at"),
            }
        fetched_at = _codex_feed_fetched_at()
        if feed_state == "working":
            # A currently listed model is live feed evidence even when the
            # vendor's fetched_at is absent; the measured timestamp, when
            # present, still supplies the honest age.
            if not fetched_at:
                return {"stale": False, "source": "codex-feed", "measured_at": None}
            try:
                fetched_date = datetime.datetime.fromisoformat(
                    fetched_at.replace("Z", "+00:00")
                ).date()
            except ValueError:
                fetched_date = None
            if fetched_date is not None:
                return {
                    "stale": (today - fetched_date) > threshold,
                    "source": "codex-feed",
                    "measured_at": fetched_at,
                }
            return {"stale": False, "source": "codex-feed", "measured_at": None}

    if is_alias_tracked(entry):
        return {"stale": False, "source": "alias-tracked", "measured_at": None}

    raw = _str(entry.get("freshness_date"))
    if not raw:
        return {"stale": False, "source": "unmeasured", "measured_at": None}
    try:
        freshness = datetime.date.fromisoformat(raw)
    except ValueError:
        return {"stale": False, "source": "unmeasured", "measured_at": None}
    return {
        "stale": (today - freshness) > threshold,
        "source": "pinned-date",
        "measured_at": raw,
    }


def shell_version(shell_name: str, *, timeout: float = _VERSION_PROBE_TIMEOUT_S) -> str | None:
    """The installed Shell binary's own version — the ceiling on every selectable model name.

    No model name in the catalog can be trusted past what the installed
    binary actually knows about (an alias resolves *within* that binary; a
    ``pin:`` either exists in it or fails loud at dispatch — see the rc-0
    fix in ``runner.py``). This was previously unmeasured: no ``claude
    --version`` / ``codex --version`` call existed anywhere in ``src/``.

    Cheap, cached, and it must never block or slow a dispatch: a
    ``--version`` call, bounded and memoized exactly like
    :func:`probe_shell_models` (same PATH-flip-safe split — see
    :func:`_shell_version_cached`). No published-version comparison is
    attempted here: that needs a network call this module deliberately never
    makes (the same contract :func:`probe_shell_models` already holds); a
    caller that can afford one composes it on top of this installed-version
    reading rather than this function inventing a "latest" it cannot source.
    """
    shell = shell_name.strip()
    if not shell:
        return None
    binary = shutil.which(shell)
    identity = None
    if binary:
        try:
            resolved = Path(binary).resolve()
            stat = resolved.stat()
            identity = (str(resolved), stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            pass
    return _shell_version_cached(shell, binary is not None, identity, timeout=timeout)


@lru_cache(maxsize=32)
def _shell_version_cached(
    shell_name: str, on_path: bool, identity=None, *, timeout: float = _VERSION_PROBE_TIMEOUT_S
) -> str | None:
    if not on_path:
        return None
    binary = shutil.which(shell_name)
    if not binary:
        return None
    try:
        proc = subprocess.run(
            [binary, "--version"],
            input="",
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    match = _VERSION_RE.search(text)
    return match.group(0) if match else None


shell_version.cache_clear = _shell_version_cached.cache_clear
shell_version.cache_info = _shell_version_cached.cache_info


def _models_from_text(text: str) -> list[str]:
    models: list[str] = []
    for line in text.splitlines():
        lower = line.lower()
        if "model" not in lower and "core" not in lower:
            continue
        for match in _MODEL_TOKEN_RE.findall(line):
            token = match.strip("`'\".,;:()[]{}<>")
            if _valid_model_token(token):
                models.append(token)
    return list(dict.fromkeys(models))


def _valid_model_token(token: str) -> bool:
    if len(token) < 4:
        return False
    lower = token.lower()
    if lower in {"model", "models", "core", "cores"}:
        return False
    return any(ch.isdigit() for ch in token) or "-" in token


def _probed_core_entries(
    shells: set[str],
    registry: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    if not shells:
        return {}
    registry = registry or _BUNDLED_CORES
    known = {
        (
            str(entry.get("shell") or "").strip().lower(),
            str(entry.get("model") or "").strip().lower(),
        )
        for entry in registry.values()
    }
    out: dict[str, dict[str, Any]] = {}
    for shell in sorted(shells):
        disk = _codex_disk_entries() if shell == "codex" else {}
        for model in probe_shell_models(shell):
            key = (shell.lower(), model.lower())
            if key in known:
                continue
            name = _unique_name(f"{shell}-{_slug_model(model)}", registry, out)
            entry: dict[str, Any] = {
                "shell": shell,
                "model": model,
                "provider": _provider_for_shell(shell),
                "class": runner_capabilities.derived_cost_class(model),
                # Ranked below when the live feed names a priority; None
                # (→ last place, runner_select._UNKNOWN_COST_RANK) is only
                # the fallback for shells with no such signal (claude), or a
                # codex model found by help-text probing rather than the
                # feed. A discovered core that can never win a cost-aware
                # race is a list, not a discovery mechanism.
                "cost_rank": None,
                "freshness_source": "cli-help",
            }
            disk_meta = disk.get(model.strip())
            if disk_meta:
                entry["freshness_source"] = "codex-cache"
                for key in ("feed_state", "feed_last_seen_at", "feed_age_seconds"):
                    if disk_meta.get(key) is not None:
                        entry[key] = disk_meta[key]
                if not entry["class"]:
                    entry["class"] = class_from_feed_words(disk_meta)
                if disk_meta.get("display_name"):
                    # The vendor's own display name (`GPT-6-Astra`) — the one
                    # uniform "what is this model called" field a feed has.
                    entry["display_name"] = str(disk_meta["display_name"])
                priority = disk_meta.get("priority")
                if isinstance(priority, (int, float)):
                    # The feed's `priority` is the vendor's *display order*
                    # (1 = the flagship it wants seen first) — not a price.
                    # Read as a cost it sorted GPT-6-Astra to the top of the
                    # rack as the bargain (2026-09-09, his "the order feels
                    # random"). Rank = the tier's band + where the vendor
                    # places it within the tier, flagship most expensive.
                    entry["cost_rank"] = feed_cost_rank(entry["class"], int(priority))
                    entry["vendor_priority"] = int(priority)
                upgrade = disk_meta.get("upgrade")
                if isinstance(upgrade, dict):
                    entry["upgrade"] = upgrade
            out[name] = entry
            known.add(key)
    return out


_FEED_STRONG_WORDS = ("most capable", "most powerful", "most intelligent", "frontier", "demanding")
_FEED_ECONOMY_WORDS = ("fast", "light", "mini", "small", "cheap", "quick", "efficient")
# One band per tier, matching the hand-authored registry's own spread
# (haiku 10 · mini 20 · codex 25 · sonnet/terra 30 · full 45 · opus 50 ·
# fable 55). A feed core lands inside its tier's band, never above/below it.
_TIER_BAND: dict[str | None, int] = {
    runner_select.ECONOMY: 12,
    runner_select.BALANCED: 26,
    runner_select.STRONG: 46,
}


def class_from_feed_words(meta: dict[str, Any]) -> str | None:
    """The tier a vendor's own sentence names — `"Our most capable model for
    complex, demanding work."` → strong; `"fast, lightweight"` → economy;
    a described model that says neither → balanced; no words → ``None``
    (rendered *unclassed*, never blank)."""
    text = " ".join(
        str(meta.get(key) or "") for key in ("description", "display_name")
    ).lower()
    if not text.strip():
        return None
    if any(word in text for word in _FEED_STRONG_WORDS):
        return runner_select.STRONG
    if any(word in text for word in _FEED_ECONOMY_WORDS):
        return runner_select.ECONOMY
    return runner_select.BALANCED


def feed_cost_rank(cost_class: str | None, priority: int) -> int | None:
    """Tier band + the vendor's placement within it: priority 1 (the
    flagship) is the tier's most expensive seat, later ones cheaper.
    ``None`` when the tier is unknown — last place, never a guess."""
    band = _TIER_BAND.get(cost_class)
    if band is None:
        return None
    return band + max(0, 9 - min(priority, 9))


def _provider_for_shell(shell: str) -> str | None:
    return {
        "claude": "anthropic",
        "codex": "openai",
    }.get(shell)


def _slug_model(model: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-").lower()
    return slug or "model"


def _unique_name(
    candidate: str,
    registry: dict[str, dict[str, Any]],
    out: dict[str, dict[str, Any]],
) -> str:
    name = candidate
    idx = 2
    while name in registry or name in out:
        name = f"{candidate}-{idx}"
        idx += 1
    return name


def _class_for_entry(entry: dict[str, Any]) -> str | None:
    return _str(entry.get("class")) or runner_capabilities.derived_cost_class(
        _str(entry.get("model"))
    )


def _base_profiles_for_shell(
    declared_profiles: dict[str, dict[str, Any]],
    shell: str,
) -> list[tuple[str, dict[str, Any]]]:
    """Declared base profiles that can host generated Cores for *shell*."""
    out: list[tuple[str, dict[str, Any]]] = []
    seen: set[str] = set()
    for name, profile in declared_profiles.items():
        if not isinstance(profile, dict):
            continue
        declared_shell = (
            _str(profile.get("shell")) or _str(profile.get("binary")) or name
        )
        if declared_shell != shell:
            continue
        model = _str(profile.get("model"))
        has_auth_variant = bool(_str(profile.get("auth_variant")))
        # Model-pinned profiles are generated outputs or user overrides, not
        # base commands for every Core. Auth variants are the intentional alias
        # base exception (`claude-bare-api-only`).
        if model and not has_auth_variant:
            continue
        # A same-shell profile with no auth variant is the canonical base
        # profile; arbitrary aliases are exact pins, not extra catalogs.
        if name != shell and not has_auth_variant:
            continue
        if name in seen:
            continue
        seen.add(name)
        out.append((name, profile))
    return out


def _generated_profile_name(core_name: str, shell: str, base_name: str) -> str:
    if base_name == shell:
        return core_name
    prefix = f"{shell}-"
    suffix = core_name[len(prefix):] if core_name.startswith(prefix) else core_name
    return f"{base_name}-{suffix}"


def _cmd_with_model(shell: str, base_cmd: str, model: str) -> str:
    parts = shlex.split(base_cmd) if base_cmd else [shell]
    if not parts:
        parts = [shell]

    if shell == "vibe":
        # Vibe has no --model CLI flag. A per-process config override leaves
        # the operator's config and simultaneous invocations independent.
        return shlex.join(["env", "VIBE_ACTIVE_MODEL=" + model, *parts])

    if shell == "grok":
        # The profile command is the stdin adapter, not `grok -m`. The
        # adapter reads this and passes `-m`, so simultaneous pins do not
        # share one config file.
        return shlex.join(["env", "GROK_ACTIVE_MODEL=" + model, *parts])

    for flag in ("--model", "-m"):
        if flag not in parts:
            continue
        idx = parts.index(flag)
        if idx + 1 < len(parts):
            parts[idx + 1] = model
        else:
            parts.append(model)
        return shlex.join(parts)

    insert_at = 1
    if shell == "codex" and len(parts) > 1 and parts[1] == "exec":
        insert_at = 2
    return shlex.join([*parts[:insert_at], "--model", model, *parts[insert_at:]])


# ---------------------------------------------------------------------------
# Observed model ids — the vendor's own name for a core alias, as the Shell
# actually reported it. ``fable`` is brnrd's alias; ``claude-fable-5-1`` is
# what ran. The maintainer's 2026-09-08 steer (evt-…-403h): "vendor named
# (codex), ideally explicitly versioned (claude) … sonnet instead of
# sonnet-5, fable instead of fable-5.1, opus instead of opus-4.8 (or maybe
# 5.0, i'm honestly not sure, and that's a sign as well)". The version is
# not typed here — it is read off the run ledger, where every closed run
# records ``runner_core`` as the Shell attested it (run_ledger.py, #255).

_OBSERVED_CACHE: dict[str, tuple[int, dict[tuple[str, str], dict[str, str]]]] = {}
_OBSERVED_TAIL_BYTES = 512 * 1024


def _alias_tokens(alias: str) -> set[str]:
    return {t for t in re.split(r"[-_.\s]+", alias.lower()) if t}


def _primary_segment(observed: str, alias: str) -> str | None:
    """Pick the segment of a ``a+b+c`` attestation that names *this* alias.

    A run that spawned Shell subagents attests every model it drove, joined
    by ``+`` — and the order is arrival order, not rank: a sonnet run with
    a haiku subagent reads ``claude-haiku-4-5-20251001+claude-sonnet-5``.
    So the segment is chosen by the alias's own tokens, never by position.
    """
    wanted = _alias_tokens(alias)
    if not wanted:
        return None
    for raw in observed.split("+"):
        segment = re.sub(r"\[[^\]]*\]$", "", raw.strip())
        if not segment or segment.lower() == alias.lower():
            continue
        if wanted <= _alias_tokens(segment):
            return segment
    return None


def observed_model_ids(repo_root: Path | None) -> dict[tuple[str, str], dict[str, str]]:
    """``(shell, alias) → {"model": <vendor id>, "at": <iso>}`` from the ledger tail.

    Latest wins. Reads the last ~512 KB of ``.brr/run-ledger.jsonl`` and
    caches on the file's size, so a catalog render costs one ``stat`` when
    nothing closed since. Empty when there is no ledger — the catalog then
    shows the alias alone, which is the honest reading, not a guess.
    """
    if repo_root is None:
        return {}
    from . import run_ledger

    try:
        path = run_ledger.ledger_path(repo_root)
        size = path.stat().st_size
    except OSError:
        return {}
    key = str(path)
    cached = _OBSERVED_CACHE.get(key)
    if cached and cached[0] == size:
        return cached[1]
    out: dict[tuple[str, str], dict[str, str]] = {}
    try:
        with path.open("rb") as fh:
            if size > _OBSERVED_TAIL_BYTES:
                fh.seek(size - _OBSERVED_TAIL_BYTES)
                fh.readline()  # drop the partial line
            raw_lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for raw in raw_lines:
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        shell = str(row.get("runner_shell") or "").strip().lower()
        alias = str(row.get("core_expected") or "").strip()
        observed = str(row.get("runner_core") or "").strip()
        if not (shell and alias and observed):
            continue
        model = _primary_segment(observed, alias)
        if not model:
            continue
        stamp = str(row.get("ended_at") or row.get("started_at") or "")
        prev = out.get((shell, alias))
        if prev is None or stamp >= prev["at"]:
            out[(shell, alias)] = {"model": model, "at": stamp}
    _OBSERVED_CACHE[key] = (size, out)
    return out
