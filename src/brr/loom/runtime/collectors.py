"""A fuel collector's error is an ask to the person, with the act that fixes it.

Each usage refresh writes ``loom/usage/<shell>.json`` with the collector's
``error`` (an expired grok key, a claude login gone). Read alone, the error
only showed as a missing row in the fuel line. On the tick the loom asks the
person, once per error: on the home thread, under its own standing wish (as
setup's onboarding asks are), mailed to the person's direct chat with the ask
linked so a reply answers it. The same error read again files nothing, even
after the person dropped or answered the ask; a different error on the same
collector ends the old ask and files a fresh one; a reading with windows and
no error ends the open ask as moot, and is kept (``<shell>.clean``) so the
same error coming back after it is a new fault that asks again, whatever the
person did with the last ask. A reading whose state is ``unmetered``, with no
error and no windows, is a known steady state: the open ask ends (``is
unmetered``), nothing is filed, and the same marker is written so a later
error is a new fault. The marker is this home's: a router that moves
to another install has none there and stays quiet, the side that never asks
twice. An actionable error asks only once two readings carry it. Grok billing
failures without evidence of an authentication problem stay on the fuel display.
The ask is mailed only for a shell this home has run a body on (a lease with
that shell) or one the person named in their preferences or config; another
shell's ask stays on the board and in the ledger.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from brr.daemon2.facts import Fact

from .home import mint
from .ledger import append
from .providers import PROVIDERS, configured

FUEL_WISH = "every fuel collector reads"
#: What fixes a collector's error, by shell; others get the generic line.
FIXES = {
    "grok": "log in to grok again (`grok login`) or set a new key",
    "claude": "log in to claude again (`claude`, then /login)",
    "codex": "log in to codex again (`codex login`), or check the account it runs on",
    **{name: f"check {name}.key in loom/providers.toml" for name in PROVIDERS},
}
# Keep ambiguous billing and transport failures on the fuel display. A stored
# access key past its expiry is not one: the grok CLI renews it on its next run,
# so a drained or idle grok reads "expired" while still logged in (2026-12-10:
# three login asks in three days, each wrong).
_GROK_AUTH_ERRORS = (
    "grok billing HTTP 401;",
    "grok access key absent or auth.json unreadable",
    "grok first-party access key absent",
)
#: How many refreshes in a row must carry the same error before it is an ask.
READINGS = 2
#: The drop ref that marks an ask the loom ended; the same error may ask again after it.
MOOT = "loom: the collector "
_SEEN: dict[tuple[Path, str], tuple[str, tuple[float, ...]]] = {}


def line(shell: str, error: str) -> str:
    fix = FIXES.get(shell, f"check what the {shell} usage collector needs")
    return f"{_prefix(shell)}fails ({' '.join(error.split())[:160]}); {fix}"


def _prefix(shell: str) -> str:
    return f"fuel: the {shell} collector "


def _reading(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("at"), (int, float)):
        return None
    return payload


def _held(home, shell: str, payload: dict) -> str | None:
    """The error this shell's collector has carried for ``READINGS`` refreshes, or None."""
    key = (home.root, shell)
    error = payload.get("error")
    if not isinstance(error, str) or not error.strip():
        _SEEN.pop(key, None)
        return None
    seen, ats = _SEEN.get(key, (error, ()))
    at = float(payload["at"])
    ats = (ats if seen == error else ()) + (() if at in ats else (at,))
    _SEEN[key] = (error, ats[-READINGS:])
    return error if len(ats) >= READINGS else None


def _clean_path(home, shell: str) -> Path:
    return home.root / "loom/usage" / f"{shell}.clean"


def _last_clean(home, shell: str) -> float:
    """When this shell's collector last read clean, durably: 0 if never seen."""
    try:
        return float(_clean_path(home, shell).read_text().strip())
    except (OSError, ValueError):
        return 0.0


def _family(facts, thread: str):
    """The standing fuel wish on ``thread`` and every ask under it, oldest first.

    One answer for every shell, read off the view's kept wishes. A projection per
    shell over the raw rows folded every wish and letter again for each collector
    whenever one letter arrived.
    """
    from .project import cached_projection
    from .wishes import WISH_KINDS, told

    def family(_rows):
        wishes = told(facts).values()
        parent = next((w.id for w in wishes if (w.thread, w.line) == (thread, FUEL_WISH)), None)
        return parent, sorted((w for w in wishes if parent and w.parent == parent),
                              key=lambda w: (w.born, w.id))
    return cached_projection(facts, "collector-family", thread, family, kinds=WISH_KINDS)


def observe_collectors(home, facts, armed: bool):
    """File, end or leave each collector's ask from what its last refresh wrote."""
    if not armed:
        return facts
    from . import usage
    by, thread = f"loom:{home.install_id()}", home.main_thread()
    for shell in usage.shells(home):
        payload = _reading(home.root / "loom/usage" / f"{shell}.json")
        if payload is None:
            continue
        error = _held(home, shell, payload)
        clean = not payload.get("error") and bool(payload.get("windows"))
        # No windows and no error is unknown, unless the collector named unmetered.
        unmetered = usage.known_unmetered(payload) and not payload.get("windows")
        if (clean or unmetered) and float(payload["at"]) > _last_clean(home, shell):
            from .home import atomic_write
            atomic_write(_clean_path(home, shell), f"{payload['at']}\n")
        if error is None and not clean and not unmetered:
            continue
        parent, mine = _family(facts, thread)
        mine = [w for w in mine if w.line.startswith(_prefix(shell))]
        actionable = error and (shell != "grok" or error.startswith(_GROK_AUTH_ERRORS))
        want = line(shell, error) if actionable else None
        for ask in mine:
            if ask.open and ask.line != want:
                why = "is unmetered" if unmetered else "reads again" if clean else "fails otherwise now"
                facts.append(append(home, Fact(kind="wish.verdict", by=by, id="wish.verdict:" + mint(12), data={
                    "wish": ask.id, "as": "dropped", "evidence": "word", "ref": MOOT + why})))
        if want is None:
            continue
        last = mine[-1] if mine else None
        # The same error asks once; a clean reading since the last ask makes it a new fault.
        if (last is not None and last.line == want
                and datetime.fromisoformat(last.born).timestamp() > _last_clean(home, shell)):
            continue
        # Read from main, so only when there is an ask to file: an idle tick starts no git.
        if not home.routable(thread):
            continue
        if parent is None:
            # The loom's own wish, the one these asks unblock: nobody said it.
            parent = "w-" + mint(12)
            facts.append(append(home, Fact(kind="wish", by=by, id=parent, data={
                "wish": parent, "says": [], "from": "resident", "line": FUEL_WISH, "thread": thread})))
        ident = "w-" + mint(12)
        facts.append(append(home, Fact(kind="wish", by=by, id=ident, data={
            "wish": ident, "says": [], "from": "resident", "line": want, "thread": thread,
            "parent": parent})))
        if shell in _known(home, facts):
            _mail(home, facts, ident, want, thread)
        else:
            from .loom import _log
            _log(home, f"collectors: ask {ident} is on the board only: no {shell} body ran in this home")
    return facts


def _known(home, facts) -> set[str]:
    """The shells this home has used or the person named: a lease's shell, or a hand-set preference.

    A collector reads whatever key the machine holds; an engine the person never
    set up is not theirs to be told about. ``bodies.order`` does not count: setup
    writes every ranked shell there, installed or not.
    """
    from .adapters import named_shells
    from .ledger import kind_facts
    ran = {str(f.data.get("shell")) for f in kind_facts(facts, "lease")}
    return ran | named_shells(home) | {name for name in PROVIDERS if configured(home, name)}


def _mail(home, facts, ident: str, what: str, thread: str) -> None:
    """The ask goes where the person is; with no direct chat it stays on the board."""
    from .loom import _log, notice
    from .verbs_wishes import _person_dm
    to = _person_dm(home, facts, None)
    if to is None:
        _log(home, f"collectors: ask {ident} is on the board only: no person has a direct channel")
        return
    notice(home, facts, "collector", ident, f"ask {ident} from thread:{thread}: {what}",
           f"Reply to this message to answer &{ident}.", channel=to, links=[ident])
