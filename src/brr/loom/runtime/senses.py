"""The kept ``sense:`` leaf: parks already made on a sense still judge and stream.

``brnrd runtime sense`` was removed with the old wait verbs; a command is now a
``brnrd runtime run``. What stays here is everything an existing ``sense:``
park needs: :func:`judge` answers a ``sense:<name>`` or ``sense:<name>~/<regex>/``
condition from the sense facts in the ledger, and :func:`observe` streams a
running sense's said and exited facts to its thread's live body (stream.py).
"""

from __future__ import annotations

import re
from pathlib import Path

from brr.daemon2.facts import Fact
from .home import Home
from .ledger import kind_facts


def folder_of(root: Path | str, key: str, run: str) -> Path:
    return Path(root) / "loom" / "senses" / key.replace("/", "__") / run.replace(":", "-")


def runs(facts, key: str) -> list[Fact]:
    """The runs of the sense ``<thread>/<name>``, oldest first."""
    return [fact for fact in kind_facts(facts, "sense") if fact.data.get("sense") == key]


def parse(on: str) -> tuple[str, str | None]:
    """``sense:<thread>/<name>[~/<regex>/]`` as (key, regex or None)."""
    body = on.removeprefix("sense:")
    key, tilde, rest = body.partition("~/")
    return key, (rest[:-1] if tilde else None)


def _clip(text, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _ended(fact: Fact) -> str:
    code, why, last = fact.data.get("code"), fact.data.get("why") or "exited", fact.data.get("last") or ""
    head = f"exited {code}" if why == "exited" else f"{why} (code {code})"
    return head + (f": {_clip(last)}" if last else "")


def judge(facts, on: str, at: str, home: Home | None) -> tuple[str, bool] | None:
    """A ``sense:`` condition for a park made at ``at``: ``(words, as hoped)`` or None.

    The run it waits on is the newest started at or before the park, else the first
    after it: a strand starts the sense, then parks on it, and a fast command can end
    between the two."""
    key, pattern = parse(on)
    started = runs(facts, key)
    if not started:
        return None
    before = [fact for fact in started if str(fact.at) <= at]
    run = before[-1] if before else started[0]
    name = key.rpartition("/")[2]
    exited = next((f for f in kind_facts(facts, "sense.exited") if f.data.get("run") == run.id), None)
    if pattern is not None:
        rx = re.compile(pattern)
        for said in kind_facts(facts, "sense.said"):
            if said.data.get("run") == run.id and rx.search(str(said.data.get("line") or "")):
                return f"sense {name} said: {_clip(said.data.get('line'))}", True
        if exited is not None:
            return f"sense {name} {_ended(exited)}, with no line matching /{pattern}/", False
    elif exited is not None:
        return f"sense {name} {_ended(exited)}", exited.data.get("code") == 0
    if exited is None and home is not None and run.data.get("install") == home.install_id():
        from .jobs import alive
        pid = int(run.data.get("pid") or 0)
        # The runner leaves ``ended`` only after its exit fact is on disk: then the
        # fact is on its way to this view, and the runner did not die.
        ended = folder_of(home.root, key, run.id) / "ended"
        if pid and not alive(pid) and not ended.exists():
            return f"sense {name} died without an exit (pid {pid})", False
    return None


#: How many said and exited facts each home's stream has been told of (``observe``).
_HEARD: dict[str, tuple[int, int]] = {}


def observe(home: Home, facts) -> None:
    """Stream what a sense heard to its thread's live body: a line per said or exited
    fact since the last pass. A park on the sense still gets its notice; this is the
    body that is present seeing it as it happens. The first pass only takes the count."""
    said, exited = kind_facts(facts, "sense.said"), kind_facts(facts, "sense.exited")
    seen = _HEARD.get(str(home.root))
    _HEARD[str(home.root)] = (len(said), len(exited))
    if seen is None:
        return
    fresh = [*said[seen[0]:], *exited[seen[1]:]]
    if not fresh:
        return
    from .stream import say
    started = {fact.id: fact for fact in kind_facts(facts, "sense")}
    for fact in fresh:
        run = started.get(str(fact.data.get("run")))
        if run is None:
            continue
        name = str(fact.data.get("sense", "")).rpartition("/")[2]
        what = _clip(fact.data.get("line"), 240) if fact.kind == "sense.said" else _ended(fact)
        say(home, facts, str(run.data.get("thread")), f"sense {name}", what, "fyi")
