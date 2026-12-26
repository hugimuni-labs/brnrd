"""The model a body actually runs, and how its body was chosen, in plain words.

A lease names a shell and, when the person or the resident pinned one, a core.
With no core the engine picks its own default and nothing recorded which model
that was. Claude Code's SessionStart hook does not carry the model; the first
assistant line of its transcript does (``message.model``). Codex writes it in
the rollout's ``turn_context``. The jack reads it at the body's first tool
boundary and records ``seat.model`` once per strand and generation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

#: How far into a transcript to look for the first model line.
SCAN_BYTES = 4 * 1024 * 1024


def _model_of(row: dict) -> str | None:
    if row.get("type") == "assistant":
        message = row.get("message")
        model = message.get("model") if isinstance(message, dict) else None
    elif row.get("type") == "turn_context":
        payload = row.get("payload")
        model = payload.get("model") if isinstance(payload, dict) else None
    else:
        return None
    # Claude Code writes "<synthetic>" on lines it made itself.
    if isinstance(model, str) and model.strip() and not model.startswith("<"):
        return model.strip()
    return None


def from_transcript(path: str | Path) -> str | None:
    """The first model named in a Claude transcript or a Codex rollout."""
    try:
        with open(path, "rb") as fh:
            read = 0
            for raw in fh:
                read += len(raw)
                if read > SCAN_BYTES:
                    return None
                if b'"model"' not in raw:
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(row, dict) and (model := _model_of(row)):
                    return model
    except OSError:
        return None
    return None


def from_hook(stdin_text: str) -> tuple[str | None, str]:
    """``(model, transcript)`` from a hook's stdin: its own ``model`` key first."""
    try:
        payload = json.loads(stdin_text) if stdin_text and stdin_text.strip() else {}
    except ValueError:
        return None, ""
    if not isinstance(payload, dict):
        return None, ""
    transcript = str(payload.get("transcript_path") or "")
    model = payload.get("model")
    if isinstance(model, dict):  # some harnesses nest {id, display_name}
        model = model.get("id")
    if isinstance(model, str) and model.strip() and not model.startswith("<"):
        return model.strip(), transcript
    return (from_transcript(transcript) if transcript else None), transcript


def observe(room: Path, stdin_text: str) -> None:
    """At a tool boundary: record ``seat.model`` once for this body. Fails open."""
    from .jack import _set_state, _state

    room = Path(room)
    if _state(room).get("model_seen"):
        return
    model, _ = from_hook(stdin_text)
    if not model:
        return
    try:
        record(room, model)
    finally:
        _set_state(room, model_seen=model)


def record(room: Path, model: str) -> None:
    from brr.daemon2.facts import Fact

    from .bodies import fact_for
    from .home import home_of_room
    from .ledger import LedgerConflict, append, read_facts
    from .moltcost import _place

    home = home_of_room(room)
    facts = read_facts(home)
    place = _place(room, facts)
    if place is None:
        return
    strand, gen, thread = place
    lease = fact_for(facts, "lease", strand, gen)
    shell = str((lease.data.get("shell") if lease else None) or os.environ.get("BRNRD_BODY_SHELL") or "")
    try:
        append(home, Fact(kind="seat.model", by=f"loom:{home.install_id()}",
                          id=f"seat.model:{strand}:{gen}",
                          data={"thread": thread, "strand": strand, "gen": gen,
                                "shell": shell, "core": str((lease.data.get("core") if lease else None) or ""),
                                "cli_version": os.environ.get("BRNRD_BODY_CLI_VERSION", ""), "model": model}))
    except LedgerConflict:
        pass


def chosen(source: str | None, core: str | None, tank: str | None = None) -> str:
    """How the body was chosen, as a person would say it.

    ``default``: nobody named a model, the engine picked its own. A seat that
    named ``@key`` or was funded by API credits says ``on API credits``; a seat
    returned to the plan keeps the reason in its words.
    """
    source = str(source or "").strip()
    if source.startswith("seat pin failed to start:"):
        return source
    if tank == "key":
        return "on API credits"
    if source.startswith("body order after"):
        return "fallback, first choice unavailable"
    if source in {"wake word", "continue command"}:
        return "asked for in a letter"
    if source.startswith("chosen by brnrd"):
        return source
    if source == "API credits":
        return "on API credits"
    if source == "back on the plan" or source.startswith("back on the plan:"):
        return source
    if source == "quota recovery":
        return "moved here when fuel ran low"
    if source == "this thread's seat pin":
        return "pinned for this thread"
    if not core:
        return "default"
    if source.startswith("preferences model.") or source == "config body":
        return "pinned in settings"
    return "pinned" if source else ""


def seat(facts_by_body: dict, leases: list, strand: str | None, lease) -> dict:
    """``model``, ``chosen`` and ``model_was`` for the presence of ``lease``.

    ``facts_by_body`` maps ``(strand, gen)`` to the recorded model fact. ``leases``
    is every lease in ledger order. ``model_was`` is the model the previous body
    on the same shell and core ran, when it differs: an engine's default moved.
    """
    if lease is None:
        return {}
    data = lease.data
    shell, core = data.get("shell") or "", data.get("core") or ""
    out = {"chosen": chosen(data.get("body_source"), core, data.get("tank"))}
    seen = facts_by_body.get((strand, data.get("gen")))
    if seen is None:
        return out
    model = str(seen.data.get("model") or "")
    out["model"] = model
    for prior in reversed(leases):
        if prior is lease or prior.data.get("strand") == strand:
            continue
        if (prior.data.get("shell") or "", prior.data.get("core") or "") != (shell, core):
            continue
        before = facts_by_body.get((prior.data.get("strand"), prior.data.get("gen")))
        if before is None or before.at > seen.at:
            continue
        was = str(before.data.get("model") or "")
        if was and was != model:
            out["model_was"] = was
        break
    return out


def menu_models(entries: list[dict], facts) -> dict:
    """Concrete pins or observations tied to this installed CLI; never alias history alone."""
    import re
    from brr.runner_cores import shell_version

    from .ledger import kind_facts

    observed = {}
    for fact in kind_facts(facts or (), "seat.model"):
        data = fact.data
        observed[(data.get("shell"), data.get("core"), data.get("cli_version"))] = data.get("model")
    from . import modelcatalog
    catalog = modelcatalog.read()
    versions = {}
    result = {}
    for entry in entries:
        shell, core = entry["shell"], entry["core"]
        model = entry.get("model") or (core if re.search(r"\d", core) else None)
        if model is None and shell == "claude":
            model = catalog.get(core or "default")
        if model is None:
            if shell not in versions:
                versions[shell] = shell_version(shell)
            version = versions[shell]
            if version:
                model = observed.get((shell, core, version)) or None
        result[entry["choice"]] = model
    return result
