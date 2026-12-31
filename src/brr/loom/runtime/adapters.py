"""A shell is a folder; a home's folder wins over the bundled one."""

import json
import os
from functools import lru_cache
from pathlib import Path
import re


#: The directory holding the bundled ``bodies/`` (and other groups' folders).
BUNDLED = Path(__file__).parent


def _locate(home, shell: str, group: str = "bodies") -> tuple[Path, bool]:
    """The folder for ``shell`` and whether it is the home's own override."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", shell):
        raise ValueError(f"invalid {group} name {shell!r}")
    local = home.root / "loom" / group / shell
    override = local.is_dir() if group == "bodies" else (local / "carries").is_file()
    path = local if override else BUNDLED / group / shell
    if not path.is_dir() or (group == "bodies" and not (path / "run").is_file()):
        raise ValueError(f"no {group} folder for {shell!r}")
    return path, override


def resolve(home, shell: str, group: str = "bodies") -> Path:
    path, override = _locate(home, shell, group)
    if group == "bodies":
        from .manifest import check_body

        check_body(path, bundled=not override)
    return path.resolve()


#: Tanks a body label may name after ``@``; a body declares its own in bodies/<shell>/tanks.
TANK_NAMES = ("plan", "native", "key")
_TANK_SUFFIX = re.compile(r"^(?P<body>.+)@(?P<tank>[A-Za-z0-9][A-Za-z0-9._-]*)$")


def helpers(home, shell: str) -> tuple[str, ...]:
    """Command basenames or globs a body folder declares as its harness's own helpers.

    ``bodies/<shell>/helpers``: one basename or glob per line, ``#`` starts a
    comment. Read beside ``run``, ``usage`` and ``tanks``; a missing file is
    no helpers.
    """
    try:
        folder = resolve(home, shell)
    except ValueError:
        return ()
    try:
        raw = (folder / "helpers").read_text().splitlines()
    except OSError:
        return ()
    found = []
    for line in raw:
        text = line.split("#", 1)[0].strip()
        if text:
            found.append(text)
    return tuple(found)


def parse_choice(choice) -> tuple[str, str, str]:
    """``(shell, core, tank)`` from ``shell[/core][@tank]``.

    A bare shell has the empty core: the harness's own model choice. The tank
    is empty unless the label names one (``@plan``, ``@native``, ``@key``);
    whether the shell declares and supports it is ``check_tank``'s question.
    """
    text = str(choice).strip()
    tank = ""
    match = _TANK_SUFFIX.fullmatch(text)
    if match:
        text, tank = match.group("body").strip(), match.group("tank")
        if tank not in TANK_NAMES:
            raise ValueError(f"body must be shell or shell/core (optionally @plan, @native, @key): "
                             f"unknown tank {tank!r} in {choice!r}")
    shell, slash, core = text.partition("/")
    shell, core = shell.strip(), core.strip()
    if not shell or (slash and not core):
        raise ValueError(f"body must be shell or shell/core: {choice!r}")
    return shell, core, tank


def parse_body(choice) -> tuple[str, str]:
    """``(shell, core)`` from ``shell/core[@tank]`` or a bare ``shell[@tank]``."""
    shell, core, _tank = parse_choice(choice)
    return shell, core


def body_label(shell: str, core: str, tank: str = "") -> str:
    """``shell/core``, or the bare shell when the harness picks the model; ``@tank`` when named."""
    label = f"{shell}/{core}" if core else shell
    return f"{label}@{tank}" if tank else label


def check_tank(home, shell: str, tank: str) -> str:
    """Why ``shell`` cannot run on the named ``tank``, in words; "" when it can."""
    if not tank:
        return ""
    from . import tanks
    try:
        declared = tanks.declared(home, shell)
    except ValueError as exc:
        return str(exc)
    found = next((entry for entry in declared if entry.name == tank), None)
    if found is None:
        have = ", ".join(entry.name for entry in declared)
        return f"body {shell!r} has no {tank} tank (tanks: {have})"
    if not found.supported:
        return f"body {shell!r} does not support the {tank} tank"
    return ""


def tank_refusal(home, shell: str, tank: str) -> str:
    """Why a send or molt cannot seat ``shell`` on ``tank`` now, in words; "" when it can."""
    if not tank:
        return ""
    reason = check_tank(home, shell, tank)
    if reason:
        return reason
    if tank == "key":
        from . import tanks
        from .config import load_config
        problem = tanks.key_problem(home, shell, load_config(home.root))
        if problem:
            return problem
    return ""


def unproven_cores(facts) -> set[tuple[str, str]]:
    """``(shell, core)`` pairs whose every lease failed before the body did any work.

    A lease whose attempt ended as ``failed`` without reading its boundary or
    writing a first word names a core the account refused (``codex/core`` on a
    ChatGPT account, for one). It stays on record as a lease, but no menu may
    offer it again as a choice that runs: a core with any lease still open or
    any lease that worked is proven."""
    from .ledger import kind_facts
    ended = {}
    for fact in kind_facts(facts, "attempt.ended"):
        data = fact.data
        key = (data.get("strand"), data.get("gen"))
        evidence = data.get("evidence") if isinstance(data.get("evidence"), dict) else {}
        ended[key] = bool(data.get("cause") == "failed"
                          and not evidence.get("reads") and not evidence.get("first_word_s"))
    seen: dict[tuple[str, str], bool] = {}
    for fact in kind_facts(facts, "lease"):
        data = fact.data
        shell, core = data.get("shell"), data.get("core")
        if not shell or not core:
            continue
        failed = ended.get((data.get("strand"), data.get("gen")), False)
        seen[(shell, core)] = seen.get((shell, core), False) or not failed
    return {pair for pair, proven in seen.items() if not proven}


def lease_cores(facts, *, proven_only: bool = True) -> dict[str, list[str]]:
    """The cores on record per shell, from the ledger's leases.

    With ``proven_only`` a core every lease of which failed before any work is
    left out: the menu lists only what has run or may still run."""
    from .ledger import kind_facts
    bad = {pair for pair in unproven_cores(facts)} if proven_only else set()
    cores: dict[str, set] = {}
    for fact in kind_facts(facts, "lease"):
        shell, core = fact.data.get("shell"), fact.data.get("core")
        if shell and core and (shell, core) not in bad:
            cores.setdefault(shell, set()).add(core)
    return {shell: sorted(values) for shell, values in cores.items()}


DISCOVERABLE_SHELLS = frozenset({"claude", "codex", "grok", "vibe"})


def selectable_cores(shell, recorded=(), refused=(), *, allow_help=False, include_unavailable=False):
    """Known IDs from the registry, leases and best-effort local discovery."""
    from brr.runner_cores import all_cores, probe_shell_models
    known = set(recorded)
    known.update(entry["model"] for entry in all_cores().values()
                 if entry["shell"] == shell and entry.get("model"))
    if shell in DISCOVERABLE_SHELLS:
        known.update(probe_shell_models(shell, allow_help=allow_help))
    return {core for core in known if include_unavailable or ((shell, core) not in refused and not core_refusal(shell, core))}


def body_menu(home, cores: dict[str, list[str]] | None = None, default: str = "", facts=None, *, include_unavailable=False) -> list[dict]:
    """Every body the loom can seat now, as records in menu order.

    Harness bodies come from the cores on record and the home's default. Every
    installed bundled body in ``bodies/order`` is listed with its default core
    (empty: the harness picks its own model) even before its first lease. A
    provider shell is listed only when ``loom/providers.toml`` names its key,
    with its model and the harness it runs on; its key is never read. A body
    whose tanks include a supported, keyed key tank gets a ``@key`` choice with
    today's spend against the cap in words. ``choice`` is what a seat,
    ``molt --body`` or ``send --body`` names, and ``words`` is the one wording
    every menu surface shows.
    """
    from . import tanks
    from .config import load_config
    from .providers import PROVIDERS, configured_providers, settings
    entries: dict[str, dict] = {}
    recorded = cores or {}
    bad = unproven_cores(facts or ())
    for shell, values in recorded.items():
        for core in values:
            choice = body_label(shell, core)
            entries[choice] = {"choice": choice, "words": choice, "shell": shell, "core": core}
    for name, said in configured_providers(home):
        entries.setdefault(name, {"choice": name, "words": said, "shell": name, "core": "", "model": settings(home, name).get("model") or PROVIDERS[name].model})
    if default:
        try:
            shell, core, _tank = parse_choice(default)
        except ValueError:
            shell, core = default, ""
        entries.setdefault(default, {"choice": default, "words": default, "shell": shell, "core": core})
    for shell in body_order(home):
        if shell in PROVIDERS or any(entry["shell"] == shell for entry in entries.values()):
            continue
        try:
            resolve(home, shell)
        except ValueError:
            continue
        entries[shell] = {"choice": shell, "words": shell, "shell": shell, "core": ""}
    for shell in set(body_order(home)) & DISCOVERABLE_SHELLS:
        for core in selectable_cores(shell, recorded.get(shell, ()), bad, include_unavailable=include_unavailable):
            choice = body_label(shell, core)
            entries.setdefault(choice, {"choice": choice, "words": choice, "shell": shell, "core": core})
    for choice in [choice for choice, entry in entries.items()
                   if (entry["shell"], entry["core"]) in bad or core_refusal(entry["shell"], entry["core"])]:
        if not include_unavailable:
            del entries[choice]
    config = load_config(home.root)
    for entry in list(entries.values()):
        shell = entry["shell"]
        if "@" in entry["choice"]:
            continue
        said = tanks.key_menu_words(home, shell, config, facts=facts)
        if said:
            choice = body_label(shell, entry["core"], "key")
            entries[choice] = {"choice": choice, "words": f"{choice} · {said}",
                               "shell": shell, "core": entry["core"]}
    return sorted(entries.values(), key=lambda entry: (entry["choice"] != default, entry["choice"]))


def format_menu(found: dict) -> str:
    """``can run: claude/opus (default), ..., opencode-go (model, Claude Code on OpenCode Go)``."""
    choices = found.get("choices") or []
    if not choices:
        return ""
    words = found.get("words") or {}
    default = found.get("default")
    return "can run: " + ", ".join(
        words.get(choice, choice) + (" (default)" if choice == default else "")
        for choice in choices)


def home_body_menu(home, cores: dict[str, list[str]] | None = None, fallback: str = "", facts=None, *, include_unavailable=False) -> dict:
    """The ``bodies`` document: default, choices, and words where they differ.

    One source for ``runtime body``, the board snapshot, help and errors.
    """
    try:
        default = default_body(home)
    except ValueError:
        default = fallback
    kept = []
    unavailable = {}
    bad = unproven_cores(facts or ())
    for entry in body_menu(home, cores, default, facts=facts, include_unavailable=include_unavailable):
        reason = "not available on this login" if core_refusal(entry["shell"], entry["core"]) else ""
        if (entry["shell"], entry["core"]) in bad:
            reason = "failed when last tried"
        try:
            if resolve(home, entry["shell"]):
                kept.append(entry)
        except ValueError as exc:
            reason = "not set up on this computer"
            if include_unavailable:
                kept.append(entry)
        if reason:
            unavailable[entry["choice"]] = reason
    from .seatmodel import menu_models
    found = {"default": default, "choices": [entry["choice"] for entry in kept if entry["choice"] not in unavailable],
             "models": {choice: model for choice, model in menu_models(kept, facts).items() if model}}
    if include_unavailable and unavailable:
        found["unavailable"] = unavailable
    words = {entry["choice"]: entry["words"] for entry in kept if entry["words"] != entry["choice"]}
    if words:
        found["words"] = words
    return {key: value for key, value in found.items() if value}


def menu_line(home, *, cores: dict[str, list[str]] | None = None, facts=None) -> str:
    """The one ``can run:`` line, from the same menu every surface lists."""
    if cores is None:
        if facts is None:
            try:
                from .ledger import read_facts
                facts = read_facts(home)
            except Exception:  # help and refusals never fail on a missing ledger
                facts = []
        cores = lease_cores(facts)
    return format_menu(home_body_menu(home, cores, facts=facts))


def codex_model() -> str | None:
    """The person's own codex default: top-level ``model`` in codex's config."""
    path = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser() / "config.toml"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if line.startswith("["):
            return None
        match = re.fullmatch(r'model\s*=\s*"([^"]+)"\s*(#.*)?', line)
        if match:
            return match.group(1)
    return None


def codex_login() -> str:
    """Codex's own login from its auth file: ``chatgpt``, ``apikey``, or "" when unknown."""
    path = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser() / "auth.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    mode = str(data.get("auth_mode") or "").strip().lower()
    if mode:
        return mode
    if data.get("OPENAI_API_KEY"):
        return "apikey"
    tokens = data.get("tokens")
    return "chatgpt" if isinstance(tokens, dict) and tokens else ""


def core_refusal(shell: str, core: str) -> str:
    """Why ``shell/core`` cannot run on the login this machine has now, in words; "" when it can.

    Codex on a ChatGPT login refuses the model named ``core`` at turn start, so
    it is not offered and not seated; every other codex core is left alone.
    """
    if shell == "codex" and core == "core" and codex_login() == "chatgpt":
        return ("Codex on a ChatGPT login refuses the model 'core' at turn start; "
                "use codex (its own model) or a model it serves, such as codex/gpt-6.1-sol")
    return ""


_SEAT_KEYS = {"body", "repo", "watch"}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class RepoSeatError(ValueError):
    """A seat's ``repo:`` lines cannot be used."""


# (self repo, thread) -> (main tip, seat): the router asks every tick, and a
# git process per thread per tick was a fifth of the live loop (loom-cpu).
_SEATS: dict = {}


def seat_text(home, thread: str) -> str:
    """The seat as it landed on main, or the file when the self is not git yet."""
    from .selfrepo import git
    if (home.root / "self/.git").exists():
        from .lifecycle import main_tip
        from .selfrepo import SelfError
        repo = home.root / "self"
        try:
            tip = main_tip(repo)
        except SelfError:
            return ""
        cached = _SEATS.get((repo, thread))
        if cached and cached[0] == tip:
            return cached[1]
        proc = git(repo, "show", f"{tip}:threads/{thread}/seat", check=False)
        text = proc.stdout if proc.returncode == 0 else ""
        _SEATS[(repo, thread)] = (tip, text)
        return text
    path = home.thread_dir(thread) / "seat"
    return path.read_text() if path.exists() else ""


def _entries(text: str):
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, colon, value = line.partition(":")
        key = key.strip()
        if not colon or key not in _SEAT_KEYS:
            raise ValueError(f"invalid seat line: {line!r}")
        yield key, value.strip().strip('"')


def seat_body(text: str) -> str:
    """The body a seat pins (its ``body:`` line), or ``""`` when it pins none."""
    try:
        return next((value for key, value in reversed(list(_entries(text))) if key == "body"), "")
    except ValueError:
        return ""


def repo_dirname(source: str) -> str:
    """Last path segment of a repo source, without a trailing ``.git``."""
    text = source.strip().rstrip("/")
    if not text:
        raise RepoSeatError("repo source is empty")
    if text.startswith("-"):
        raise RepoSeatError(f"repo source {text!r} begins with '-'")
    if ":" not in text and not text.startswith("/"):
        # git resolves a relative path against whichever directory it runs
        # in, and the mirror, the room and the checkout are three of them.
        raise RepoSeatError(f"repo source {text!r} is neither a URL nor a path from /")
    name = text.rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[: -len(".git")]
    if name == "self" or not _NAME.fullmatch(name):
        raise RepoSeatError(f"repo name {name!r} from {source!r} is not a directory name")
    return name


def repos(text: str, home=None) -> list[tuple[str, str]]:
    """``repo:`` lines of a seat: ``(directory name, source)`` in seat order.

    A bare name is a library entry (``library/<name>.md``) with a source, or
    with a path to a git repo on this machine, resolved through ``home``
    (``library.sources``); with no home it is checked as a name only.
    Two lines whose sources name the same directory are refused. ``body:`` and
    ``watch:`` are ignored here.
    """
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    shelf = None
    rows = list(_entries(text))
    if ("repo", "none") in rows:
        if sum(key == "repo" for key, _ in rows) != 1:
            raise RepoSeatError("--repo none must stand alone")
        return []
    for key, value in rows:
        if key != "repo":
            continue
        if _NAME.fullmatch(value) and value != "self":
            name = value
            if home is not None:
                if shelf is None:
                    from .library import sources
                    shelf = sources(home)
                if name not in shelf:
                    from .library import unseated
                    raise RepoSeatError(f"repo {name!r}: {unseated(home, name)}")
                value = shelf[name]
        else:
            name = repo_dirname(value)
        if name in seen:
            raise RepoSeatError(f"repo name {name!r} is declared twice")
        seen.add(name)
        found.append((name, value))
    return found


_ROLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _preferences(home):
    """``loom/preferences.toml``: model keys, ``bodies.order``, ``spend.burn``, ``spend.keep``, ``quota.<role>``.

    ``spend.keep`` inside ``spend.burn`` is a ``ConfigError``: the keep shell is
    not a handoff target, so the file cannot name it as both.
    """
    path = home.root / "loom" / "preferences.toml"
    try:
        stat = path.stat()
        stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    except FileNotFoundError:
        stamp = None
    return _checked_preferences(path, stamp)


@lru_cache(maxsize=64)
def _checked_preferences(path: Path, stamp):
    """Reparse and validate only when the preferences file changes."""
    from .config import ConfigError, read_values
    found = read_values(path)
    known = "model.default, model.inbox, model.<thread>, bodies.order, spend.burn, spend.keep, quota.<role>"
    for key, value in found.items():
        if key.startswith("quota.") and _ROLE.fullmatch(key[6:]):
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ConfigError(f"{path}: {key} is a list of bodies, e.g. [\"codex\"]")
            try:
                for body in value:
                    shell, _core, tank = parse_choice(body)
                    if tank:
                        reason = check_tank(type("H", (), {"root": path.parent.parent})(), shell, tank)
                        if reason:
                            raise ValueError(reason)
            except ValueError as exc:
                raise ConfigError(f"{path}: {key}: {exc}") from exc
            continue
        if key == "bodies.order":
            if not (isinstance(value, list) and all(isinstance(v, str) and _ROLE.fullmatch(v) for v in value)):
                raise ConfigError(f"{path}: bodies.order is a list of shells, e.g. [\"claude\", \"codex\"]")
            continue
        if key == "spend.burn":
            if not (isinstance(value, list) and all(isinstance(v, str) and _ROLE.fullmatch(v) for v in value)):
                raise ConfigError(f"{path}: spend.burn is a list of shells, e.g. [\"grok\", \"codex\"]")
            continue
        if key == "spend.keep":
            if not (isinstance(value, str) and _ROLE.fullmatch(value)):
                raise ConfigError(f"{path}: spend.keep is one shell, e.g. \"claude\"")
            continue
        if not key.startswith("model.") or not _ROLE.fullmatch(key[6:]):
            raise ConfigError(f"{path}: unknown key {key!r} (known: {known})")
    burn, keep = found.get("spend.burn"), found.get("spend.keep")
    if isinstance(burn, list) and isinstance(keep, str) and keep in burn:
        raise ConfigError(f"{path}: spend.keep {keep!r} is also in spend.burn")
    return path, found


def default_order() -> list[str]:
    """The harnesses setup offers, best first: ``bodies/order``, the one file that ranks them."""
    text = (Path(__file__).parent / "bodies" / "order").read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def body_order(home) -> list[str]:
    """The person's harnesses, best first, the ones switched off left out: ``bodies.order``, else ``bodies/order``."""
    chosen = _preferences(home)[1].get("bodies.order")
    return list(chosen) if isinstance(chosen, list) else default_order()


def set_order(home, shells: list[str]) -> None:
    """Write ``bodies.order``; every other line of ``loom/preferences.toml`` stays as written."""
    from .config import _render_value, _set_key
    from .home import atomic_write
    if not shells or not all(_ROLE.fullmatch(s) for s in shells):
        raise ValueError(f"bodies.order needs at least one shell: {shells!r}")
    path, _found = _preferences(home)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    lines = [line for line in lines if _set_key(line) != "bodies.order"]
    lines.append(f"bodies.order = {_render_value(list(shells))}")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, "\n".join(lines) + "\n")


def fall_down(home, choice: tuple[str, str], usable) -> tuple[str, str]:
    """``choice``, or the next shell on the person's list when ``choice``'s cannot run now.

    Only a ranked shell falls (a seat's ``fake`` or a home's own folder never
    does), and only to one ``usable(shell)`` says can run: installed, with fuel.
    The fallback runs with the harness's own model.
    """
    order = body_order(home)
    if choice[0] not in default_order() or usable(choice[0]):
        return choice
    for shell in order:
        if shell != choice[0] and usable(shell):
            return shell, ""
    return choice


#: Sources that name a body chosen for this seat: its own pin in the thread's
#: seat file, or a person's wake word / continue command. A dry plan on such a
#: seat keeps its model on the body's key tank before any other body's plan;
#: a default or a preference falls to another body's plan first.
SEAT_PIN = "this thread's seat pin"
PIN_FALLBACK = "seat pin failed to start"
PINNED_SOURCES = frozenset({SEAT_PIN, "wake word", "continue command"})


def pinned_body(source: str | None) -> bool:
    """True when ``source`` names a body chosen for this seat, not a default."""
    return str(source or "") in PINNED_SOURCES


def body_pinned(home, thread: str, shell: str, core: str, source: str | None = None) -> bool:
    """Is this seat pinned to ``shell``/``core``: a pinned source, or the thread's seat pin."""
    if pinned_body(source):
        return True
    pinned = next((value for key, value in reversed(list(_entries(seat_text(home, thread))))
                   if key == "body"), None)
    if not pinned:
        return False
    try:
        pinned_shell, pinned_core = parse_body(pinned)
    except ValueError:
        return False
    return pinned_shell == shell and (not pinned_core or not core or pinned_core == core)


def key_pays_for_plan(home, shell: str, window=None) -> bool:
    """True when this body's key tank may pay for its dry plan window now.

    Only a plan window (session or week) puts a seat on its key tank; another
    window at the floor is never covered by the key. With no window given the
    gauge is read: the key pays when the plan windows are dry, nothing else is,
    native credits are not usable, and the key tank itself is usable.
    """
    from . import tanks
    from .config import load_config
    from .usage import reading
    config = load_config(home.root)
    if window is None:
        return tanks.key_needed(home, shell, reading(home, shell, cached_only=True), config)
    return tanks.is_plan_window(window) and tanks.key_usable(home, shell, config)


def next_for_dry_plan(home, shell: str, core: str, *, pinned: bool, other, window=None):
    """The next seat when ``shell``'s plan is dry: the one order the router and the quota target use.

    ``other()`` returns ``(shell, core)`` for the first plan-funded alternative
    that can run, or None. A pinned seat tries its own key tank first and the
    alternative after it; an unpinned seat tries the alternative first and
    takes the key tank only when no plan alternative can run. Returns
    ``(shell, core, funding)`` with funding "api-credits" for the key tank or
    "" for another body's plan; None when none can run.
    """
    def key():
        return (shell, core, "api-credits") if key_pays_for_plan(home, shell, window) else None

    def plan():
        found = other()
        return (found[0], found[1], "") if found else None

    return (key() or plan()) if pinned else (plan() or key())


def quota_target(home, thread: str, source: str) -> tuple[str, str, str] | None:
    """An explicitly permitted, installed target with a fresh healthy gauge: ``(shell, core, tank)``.

    Inbox and body-pinned seats never inherit the default permission.
    Empty role lists disable moves. Birth and spend preferences grant
    no authority here; unknown or failed collectors never authorize a move.
    """
    from .config import load_config
    from .tanks import plan_ok
    from .usage import reading
    found = _preferences(home)[1]
    roles = [thread]
    if thread == home.main_thread():
        roles.append("inbox")
    elif (f"quota.{thread}" not in found and found.get("quota.default")
          and not any(key == "body" for key, _ in _entries(seat_text(home, thread)))):
        roles.append("default")
    targets = next((found[f"quota.{role}"] for role in roles if f"quota.{role}" in found), [])
    if not targets:
        return None
    installed = set(installed_shells(home))
    config = load_config(home.root)
    for target in targets:
        shell, core, tank = parse_choice(target)
        if shell == source or shell not in installed:
            continue
        if check_tank(home, shell, tank):
            continue
        gauge = reading(home, shell, cached_only=True)
        if plan_ok(gauge, config):
            return shell, core, tank
    return None


def quota_choice(home, thread: str, source: str) -> tuple[str, str] | None:
    """``(shell, core)`` of ``quota_target``; the tank stays with ``quota_target``."""
    found = quota_target(home, thread, source)
    return found[:2] if found else None


def plan_return_choice(home, shell: str, core: str) -> tuple[str, str] | None:
    """Back on the plan, same body and model, once its gauge is no longer binding."""
    from . import tanks
    from .config import load_config
    from .usage import collector_failed, reading

    if not core or shell not in installed_shells(home):
        return None
    gauge = reading(home, shell, cached_only=True)
    if gauge is None or collector_failed(gauge) or not gauge.get("windows"):
        return None
    if not tanks.plan_ok(gauge, load_config(home.root)):
        return None
    return (shell, core)


def _api_credit_return(home, facts, thread: str):
    """Seat a thread whose last seat was funded by a key tank.

    A refilled plan takes the seat back on the same body and model; while the
    plan is still binding and the key tank has room, the seat stays on the key.
    A manual pin to another body or model wins. A seat that named ``@key`` is
    not an automatic key seat: its own label keeps it on the key.
    """
    from . import tanks
    from .config import load_config
    from .ledger import kind_facts

    leases = [f for f in kind_facts(facts, "lease") if f.data.get("thread") == thread]
    if not leases:
        return None
    lease = leases[-1]
    if lease.data.get("body_source") != "API credits":
        return None
    shell = str(lease.data.get("shell") or "")
    if not shell:
        return None
    model = str(lease.data.get("core") or "")
    if not model:
        for fact in reversed(kind_facts(facts, "seat.model")):
            if (fact.data.get("strand") == lease.data.get("strand")
                    and fact.data.get("gen") == lease.data.get("gen")):
                model = str(fact.data.get("model") or "")
                break
    pinned = next((value for key, value in reversed(list(_entries(seat_text(home, thread))))
                   if key == "body"), None)
    if pinned:
        pinned_shell, pinned_core = parse_body(pinned)
        if pinned_shell != shell or (pinned_core and model and pinned_core != model):
            return None
    if not model:
        return None
    back = plan_return_choice(home, shell, model)
    if back:
        return (*back, "back on the plan")
    if tanks.key_usable(home, shell, load_config(home.root)):
        return (shell, model, "API credits")
    return None


def _tank_boot(home, shell: str, core: str, source: str, tank: str = ""):
    """``(shell, core, source, tank)`` for a seat; a pinned dry-plan seat boots on its key tank.

    A label that named a tank keeps it: ``@key`` boots on the key whatever the plan reads.
    """
    if source in {"API credits", "back on the plan"}:
        return shell, core, source, tank
    if tank:
        return shell, core, source, tank
    found = next_for_dry_plan(home, shell, core, pinned=True, other=lambda: None)
    if found and found[2] == "api-credits":
        return shell, core, "API credits", ""
    return shell, core, source, ""


def preferred_body(home, thread: str) -> str:
    """The person's body for ``thread`` from ``loom/preferences.toml``, or "".

    ``model.<thread>`` first, then ``model.inbox`` for the home thread
    whatever its folder is called, then ``model.default``. A seat's ``body:``
    still wins over all of them; ``config.toml``'s ``body`` is the fallback.
    """
    _path, found = _preferences(home)
    roles = [thread]
    if thread == home.main_thread():
        roles.append("inbox")
    for role in [*roles, "default"]:
        if found.get(f"model.{role}"):
            return str(found[f"model.{role}"])
    return ""


def default_body(home) -> str:
    """The home's default body: ``model.default``, else ``config.toml``'s ``body``, else ""."""
    from .config import load_config
    choice = _preferences(home)[1].get("model.default") or load_config(home.root).body
    return str(choice).strip() if choice else ""


def named_shells(home) -> set[str]:
    """Shells the person named by hand: ``model.*``, ``quota.*``, ``spend.*``, ``config.toml``'s ``body``, or a home body folder.

    ``bodies.order`` is left out: setup fills it with every ranked shell.
    """
    from .config import load_config
    found = _preferences(home)[1]
    named: set[str] = set()
    for key, value in found.items():
        if key == "bodies.order":
            continue
        for choice in value if isinstance(value, list) else [value]:
            try:
                named.add(parse_body(choice)[0])
            except ValueError:
                continue
    body = load_config(home.root).body
    if body:
        try:
            named.add(parse_body(body)[0])
        except ValueError:
            pass
    folder = home.root / "loom" / "bodies"
    if folder.is_dir():
        named.update(p.name for p in folder.iterdir() if p.is_dir())
    return named


def installed_shells(home) -> list[str]:
    """Harnesses this machine has: ``body_order()`` shells whose binary is on PATH,
    and each provider whose key is named.

    A collector that fails still counts. A shell switched off in ``bodies.order`` does not.
    """
    from .providers import PROVIDERS, installed
    order = body_order(home)
    return [shell for shell in [*order, *(p for p in PROVIDERS if p not in order)] if installed(home, shell)]


def _spend_readings(home, installed, candidates, reserved, now):
    """Yield the current displayed windows for candidate engines above the floor."""
    import json

    from .config import load_config
    from .usage import _past_reset, collector_failed, gauge_windows, week_pace

    floor = load_config(home.root).hold_floor_pct
    for shell in candidates:
        if shell == reserved or shell not in installed:
            continue
        path = home.root / "loom" / "usage" / f"{shell}.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        windows = gauge_windows(value)
        if not windows or collector_failed(value) or _past_reset(value, now):
            continue
        week = next((window for window in windows if window["name"] == "week"), None)
        if week is None or week_pace(week, now) is None:
            continue
        if all(window["left_pct"] > floor for window in windows):
            yield shell, windows


def burn_fuel(home) -> tuple[str, float] | None:
    """The first explicitly configured burn engine above its fuel floor."""
    import time

    preferences = _preferences(home)[1]
    candidates = preferences.get("spend.burn", [])
    if candidates:
        for shell, windows in _spend_readings(
            home, installed_shells(home), candidates, preferences.get("spend.keep"), time.time()
        ):
            return shell, min(window["left_pct"] for window in windows)
    return None


def spend_choice(home, *, paced: bool = True, exclude: str = "") -> str | None:
    """Pin an eligible engine in spend order when there is a choice of engines.

    ``paced`` is the resident's own initiative rule (``send --spend``): the engine must also be ahead of
    its initiative pace. A person's letter, such as an aside, passes ``paced=False``: the first engine in
    spend order above the fuel floor answers it, behind pace or not. ``spend.keep`` stays reserved either way.
    """
    import time

    from .idle import ahead, share_for
    from .usage import fuels

    installed = installed_shells(home)
    if len(installed) < 2:
        return None
    preferences = _preferences(home)[1]
    candidates = preferences.get("spend.burn", installed)
    now = time.time()
    for shell, windows in _spend_readings(home, installed, candidates, preferences.get("spend.keep"), now):
        if shell == exclude:
            continue
        if not paced or ahead({"windows": windows}, now, share=share_for(home, shell)):
            return shell
    line = fuels(home, installed[0])
    where = f" ({line})" if line else ""
    pace = " and ahead of its initiative pace" if paced else ""
    raise ValueError(f"send: --spend found no eligible engine above the fuel floor{pace}{where}")


def prefer(home, role: str, body: str | None) -> None:
    """Set ``model.<role>`` to ``body`` in ``loom/preferences.toml``; None or "" clears it.

    ``role`` is ``default``, ``inbox`` or a thread id; ``body`` is checked as
    ``shell`` or ``shell/core``. Every other line stays as written.
    """
    from .config import _render_value, _set_key
    from .home import atomic_write
    if not _ROLE.fullmatch(role):
        raise ValueError(f"preference role must be default, inbox or a thread id: {role!r}")
    if body:
        shell, core, tank = parse_choice(body)
        reason = check_tank(home, shell, tank)
        if reason:
            raise ValueError(f"prefer: {reason}")
        body = body_label(shell, core, tank)
    path, _found = _preferences(home)
    key = f"model.{role}"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    live = [i for i, line in enumerate(lines) if _set_key(line) == key]
    if body and live:
        lines[live[0]] = f"{key} = {_render_value(body)}"
        live = live[1:]
    elif body:
        lines.append(f"{key} = {_render_value(body)}")
    lines = [line for i, line in enumerate(lines) if i not in live]
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, "\n".join(lines) + "\n" if lines else "")


def failed_at_start(data, *, include_auth=False):
    from brr.runner_failures import HOST_SUSPENDED, TRANSPORT_ERROR, classify_failure

    evidence = data.get("evidence", {})
    return (data.get("cause") == "failed" and not evidence.get("home_failure")
            and not evidence.get("core_limit") and (include_auth or not evidence.get("auth_block"))
            and not evidence.get("reads")
            and not any(value is not None for value in (evidence.get("first_word_s") or {}).values())
            and classify_failure(detail=evidence.get("tail")) not in {HOST_SUSPENDED, TRANSPORT_ERROR})


def _pin_fallback(home, facts, thread, pin, source, ending=None, *, threshold=2):
    """A credit refusal or two startup failures make an alternative eligible."""
    from brr.runner_failures import CREDIT_BALANCE_TOO_LOW

    from .ledger import LedgerView, kind_facts
    from .usage import collector_failed, dry_until_for, reading

    # An omitted tank and @plan both boot the subscription.
    pin_choice = (pin[0], pin[1], pin[2] or "plan")
    history = (facts.seat_history.get(thread, ()) if isinstance(facts, LedgerView)
               else kind_facts(facts, "lease", "attempt.ended"))
    ends = {}
    if ending is not None:
        ends[(ending["strand"], ending["gen"])] = ending
    failures = []
    completed = None
    funded = None
    credit_refused = False
    auth = None
    for fact in reversed(history):
        data = fact.data
        if data.get("thread") != thread:
            continue
        key = (data.get("strand"), data.get("gen"))
        if fact.kind == "attempt.ended":
            ends[key] = data
            continue
        ended = ends.get(key)
        if ended is None:
            continue
        tank = data.get("tank") or ("key" if data.get("body_source") == "API credits" else "")
        choice = (data["shell"], data["core"], tank)
        finished = (ended.get("cause") in {"idle", "stopped", "reincarnated", "settled"}
                    and (ended.get("code") in (None, 0) or ended.get("evidence", {}).get("reads")))
        same_body = (choice[0], choice[1], tank or "plan") == pin_choice
        if same_body and len(failures) < threshold and not credit_refused:
            if data.get("body_source") == source:
                blocked = ended.get("evidence", {}).get("auth_block")
                if not failed_at_start(ended, include_auth=True):
                    return None
                if failures and (blocked or {}).get("episode") != (auth or {}).get("episode"):
                    return None
                if not failures:
                    auth = blocked
                failures.append(ended)
                tail = str(ended.get("evidence", {}).get("tail") or "")
                credit_refused = tank == "key" and CREDIT_BALANCE_TOO_LOW.search(tail) is not None
            elif finished:
                return None
        if not same_body and finished:
            if completed is None:
                completed = choice
            if funded is None and tank != "key":
                funded = choice
        if credit_refused and funded is not None:
            shell, core, tank = funded
            if dry_until_for(home, shell, tank=tank) is None:
                break
            funded = None
        if not credit_refused and len(failures) == threshold and completed is not None:
            break
    if not credit_refused:
        if len(failures) < threshold:
            return None
        funded = completed
        if auth:
            from .loom import AUTH_RETRY_SECONDS

            after = auth.get("blocked_at", auth["retry_at"] - AUTH_RETRY_SECONDS)
            gauge = reading(home, "claude", after=after, fresh=True) if ending is None else None
            if (gauge and gauge.get("at", 0) > after and gauge.get("windows")
                    and not collector_failed(gauge)):
                return None
            if funded and (funded[0] == "claude" or
                           dry_until_for(home, funded[0], tank=funded[2]) is not None):
                funded = None
    if funded is None:
        try:
            shell = (spend_choice(home, paced=False) if credit_refused
                     else spend_choice(home, paced=False, exclude=pin[0]))
        except ValueError:
            return None
        if shell is None:
            return None
        funded = (shell, "", "plan")
    shell, core, tank = funded
    last = failures[-1] if credit_refused else failures[0]
    tail = " ".join(str(last.get("evidence", {}).get("tail") or "").split())
    why = "Claude Code is logged out" if auth else tail or f"exit {last.get('code')}"
    return shell, core, f"{PIN_FALLBACK}: {body_label(*pin)}: {why}", tank


def _working_inbox_body(facts, thread, configured):
    """Replay successful recoveries only within the current seat configuration."""
    from .ledger import LedgerView, kind_facts

    history = (facts.seat_history.get(thread, ()) if isinstance(facts, LedgerView)
               else kind_facts(facts, "lease", "attempt.ended"))
    ends = {}
    for fact in reversed(history):
        data = fact.data
        if data.get("thread") != thread:
            continue
        key = (data.get("strand"), data.get("gen"))
        if fact.kind == "attempt.ended":
            ends[key] = data
            continue
        if data.get("configured_pin") != configured:
            break
        ended = ends.pop(key, None)
        if (configured and ended and ended.get("evidence", {}).get("core_limit")
                and parse_choice(configured)[:2] == (data["shell"], data["core"])):
            # An earlier fallback cannot stand in for recovery from a new refusal.
            return configured
        if not ended or not data.get("remember_body"):
            continue
        if (ended.get("cause") in {"idle", "stopped", "reincarnated", "settled"}
                and ended.get("code") in (None, 0) and data.get("tank") != "key"):
            if configured:
                shell, core, _ = parse_choice(configured)
                if data.get("body_source") == SEAT_PIN:
                    if (shell, core) == (data["shell"], data["core"]):
                        return configured
                    # A replay inherits the original choice, including its expiry.
                    continue
                if (data.get("body_source") == "quota recovery" and shell == data["shell"]
                        and core and core != data["core"]):
                    from .body_limits import dry_core
                    if not dry_core(facts, shell, core):
                        return configured
            return body_label(data["shell"], data["core"])
    return None


def resolve_seat(home, facts, thread: str, default=("fake", "haiku"), text=None):
    """``(shell, core, source, tank)``: one precedence rule, with a readable receipt of the winning setting."""
    from .config import load_config
    from .loom import _continuation_choice_full, _wake_selection_full
    woken = _wake_selection_full(facts, thread)
    if woken:
        return woken
    continued = _continuation_choice_full(facts, thread)
    if continued:
        # A standing continuation retries like a seat pin. A fresh wake above still wins.
        fallback = _pin_fallback(home, facts, thread, continued, "continue command")
        return fallback or (continued[0], continued[1], "continue command", continued[2])
    seat = _api_credit_return(home, facts, thread)
    if text is None:
        text = seat_text(home, thread)
    pinned = next((value for key, value in reversed(list(_entries(text))) if key == "body"), None)
    # Only inbox leases carry configured_pin. Other seats stop at the first lease.
    working = _working_inbox_body(facts, thread, pinned or "")
    if working and working != pinned:
        pinned, seat = working, None
    if pinned:
        shell, core, tank = parse_choice(pinned)
        boot = (*seat, "") if seat and not tank else _tank_boot(home, shell, core, SEAT_PIN, tank)
        boot_shell, boot_core, source, boot_tank = boot
        if source != "back on the plan":
            effective_tank = "key" if source == "API credits" else boot_tank
            fallback = _pin_fallback(home, facts, thread, (boot_shell, boot_core, effective_tank), source)
            if fallback:
                return fallback
        reason = core_refusal(shell, core) or check_tank(home, shell, tank)
        if reason:
            raise ValueError(f"seat body {pinned!r}: {reason}; fix threads/{thread}/seat on self main")
        return boot
    if seat:
        return (*seat, "")
    found = _preferences(home)[1]
    roles = [thread, "inbox"] if thread == home.main_thread() else [thread]
    for role in [*roles, "default"]:
        if found.get(f"model.{role}"):
            shell, core, tank = parse_choice(found[f"model.{role}"])
            reason = check_tank(home, shell, tank)
            if reason:
                raise ValueError(f"preferences model.{role}: {reason}")
            # A preference is not a pin: the router falls to another body's plan first.
            return shell, core, f"preferences model.{role}", tank
    configured = load_config(home.root).body
    if configured:
        shell, core, tank = parse_choice(configured)
        reason = check_tank(home, shell, tank)
        if reason:
            raise ValueError(f"config body {configured!r}: {reason}")
        return shell, core, "config body", tank
    return default[0], default[1], "runtime default", ""


def resolve_body(home, facts, thread: str, default=("fake", "haiku"), text=None):
    """``(shell, core, source)``: the winning body, its receipt, no tank."""
    return resolve_seat(home, facts, thread, default, text)[:3]


def at_birth(home, thread: str, default: tuple[str, str],
             text: str | None = None) -> tuple[str, str]:
    return resolve_body(home, [], thread, default, text)[:2]
