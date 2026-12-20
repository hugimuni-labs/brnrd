"""The harness template: what every body folder ``bodies/<shell>/`` gives the loom.

A harness is a folder with a ``run`` script, a ``jack`` mode, a ``usage``
script, a ``tanks`` file and a ``manifest`` that declares the same fields for
every harness, so the loom and the contract tests ask one question of any body
instead of reading five scripts. The hook fields name the jack's shared
vocabulary (Bash, Read, Write, Edit); a harness whose own hook format differs
translates into it in its own folder.

``bodies/<shell>/manifest``, one field per line (``#`` starts a comment)::

    run headless
    start context
    pre.deny
    pre.rewrite updated-input
    pre.context
    post.context
    stop.block
    usage windows credits
    wall one-call
    spend transcript
    cache 3600
    contract shell-guard

Required fields (``REQUIRED``) must be given, and cannot be ``unsupported``.
Declared fields (``DECLARED``) must also appear in every manifest; a harness
that cannot give one writes ``<field> unsupported``, so an absent ability is
stated, never skipped silently.

Every bundled production body must carry a manifest, and ``resolve`` refuses
one that is missing or malformed on every call; the test body ``fake`` and a
home-local override without a manifest keep working. A body whose ``tanks``
file declares a supported ``native`` or ``key`` tank must declare ``credits``
in ``usage``.

``tanks`` stays its own file (``tanks.declared``); this is the rest of the
template. ``cache`` must agree with the folder's ``cache`` file: the number of
seconds a warm hold may rely on the prompt cache, or ``unsupported``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

#: Fields every harness must give; ``unsupported`` is refused.
REQUIRED = ("run", "pre.deny", "post.context", "stop.block", "usage", "contract")
#: Fields every manifest must declare, as a value or as ``unsupported``.
DECLARED = ("start", "pre.rewrite", "pre.context", "wall", "spend", "cache")
FIELDS = (
    "run", "start", "pre.deny", "pre.rewrite", "pre.context", "post.context",
    "stop.block", "usage", "wall", "spend", "cache", "contract",
)
#: Allowed values per field; ``None`` means a positive whole number (cache seconds).
VALUES: dict[str, tuple[str, ...] | None] = {
    "run": ("headless",),
    "start": ("context",),
    "pre.deny": (),
    "pre.rewrite": ("updated-input", "overwrite"),
    "pre.context": (),
    "post.context": (),
    "stop.block": (),
    "usage": ("windows", "windows credits", "unmetered"),
    "wall": ("one-call",),
    "spend": ("transcript",),
    "cache": None,
    "contract": ("shell-guard",),
}
UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class Template:
    """One body folder's harness template, as declared in its ``manifest``."""

    shell: str
    values: dict[str, str]

    def __getitem__(self, field: str) -> str:
        return self.values[field]

    def __contains__(self, field: str) -> bool:
        return field in self.values

    def supports(self, field: str) -> bool:
        """Whether the harness gives ``field``.

        ``usage unmetered`` is still a given usage gauge (the body's ``usage``
        script says "unmetered" with its reason); only a literal
        ``unsupported`` means the harness cannot give the field.
        """
        return self.values[field] != UNSUPPORTED


def _cache_value(raw: str, path: Path, number: int) -> str:
    if raw == UNSUPPORTED:
        return raw
    if not raw.isdigit() or int(raw) <= 0:
        raise ValueError(f"{path}:{number}: field 'cache' expects positive seconds or 'unsupported'")
    return str(int(raw))


def parse(folder: Path) -> Template:
    """Read and check ``<folder>/manifest``; raise ValueError naming the hole.

    A missing or unknown field, a duplicate, a value outside the field's
    vocabulary, ``unsupported`` on a required field, and a ``cache`` value that
    disagrees with the folder's own ``cache`` file are all refused.
    """
    folder = Path(folder)
    shell = folder.name
    path = folder / "manifest"
    if not path.is_file():
        raise ValueError(f"{folder}: no manifest (every body folder declares its harness template in manifest)")
    seen: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        field = parts[0]
        value = " ".join(parts[1:])
        if field not in FIELDS:
            raise ValueError(f"{path}:{number}: unknown field {field!r} (fields: {', '.join(FIELDS)})")
        if field in seen:
            raise ValueError(f"{path}:{number}: field {field!r} declared twice")
        if value == UNSUPPORTED and field in REQUIRED:
            raise ValueError(f"{path}:{number}: field {field!r} is required and cannot be 'unsupported'")
        if value != UNSUPPORTED:
            allowed = VALUES[field]
            if field == "cache":
                value = _cache_value(value, path, number)
            elif allowed == ():
                if value:
                    raise ValueError(f"{path}:{number}: field {field!r} takes no value, got {value!r}")
            elif allowed is not None and value not in allowed:
                said = " / ".join(f"'{option}'" for option in allowed)
                raise ValueError(f"{path}:{number}: field {field!r} expects {said}, got {value!r}")
        seen[field] = value
    for field in FIELDS:
        if field not in seen:
            if field in REQUIRED:
                raise ValueError(f"{path}: body {shell!r} is missing required field {field!r}")
            raise ValueError(
                f"{path}: body {shell!r} is missing declared field {field!r} "
                f"(write '{field} {UNSUPPORTED}' when the harness cannot give it)")
    template = Template(shell, seen)
    _check_folder(folder, path, template)
    return template


def _check_folder(folder: Path, path: Path, template: Template) -> None:
    """The folder's own files agree with what the manifest says about them."""
    if not (folder / "run").is_file():
        raise ValueError(f"{path}: body {template.shell!r} declares run but the folder has no run script")
    if not (folder / "usage").is_file():
        raise ValueError(f"{path}: body {template.shell!r} declares usage but the folder has no usage script")
    cache_path = folder / "cache"
    declared = template["cache"]
    if declared == UNSUPPORTED:
        if cache_path.exists():
            raise ValueError(
                f"{path}: field 'cache' says 'unsupported' but the folder has a cache file ({cache_path})")
    elif not cache_path.is_file():
        raise ValueError(
            f"{path}: field 'cache' is {declared} seconds but the folder has no cache file ({cache_path})")
    elif cache_path.read_text(encoding="utf-8").strip() != declared:
        raise ValueError(
            f"{path}: field 'cache' is {declared} seconds but the folder's cache file says "
            f"{cache_path.read_text(encoding='utf-8').strip()!r}")
    from .tanks import read as read_tanks

    credit = [tank.name for tank in read_tanks(folder) if tank.supported and tank.name in ("native", "key")]
    usage = template["usage"]
    if credit and "credits" not in usage.split():
        raise ValueError(
            f"{path}: field 'usage' is {usage!r} but the body's tanks include {', '.join(credit)}: "
            "a harness with a credits tank must declare 'credits' in usage")


def check_body(folder, *, bundled: bool) -> Template | None:
    """Check a body folder's manifest when it has one; that check runs on every resolve.

    Every bundled production body must have a valid manifest; ``fake`` is the
    test harness, and a home-local override from before manifests may still
    run without one. A manifest that is present is always parsed and refused
    when malformed.
    """
    folder = Path(folder)
    if not (folder / "manifest").is_file():
        if bundled and folder.name != "fake":
            raise ValueError(
                f"{folder}: no manifest (every bundled body declares its harness template in manifest)")
        return None
    return parse(folder)


def declared(home, shell: str) -> Template:
    """The template ``shell`` declares, read from its body folder, parsed once."""
    from .adapters import _locate

    folder, override = _locate(home, shell)
    template = check_body(folder, bundled=not override)
    if template is None:
        raise ValueError(f"{folder}: no manifest (every body folder declares its harness template in manifest)")
    return template
