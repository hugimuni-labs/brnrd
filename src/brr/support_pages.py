"""Render and check public catalog facts. Run scripts/support_pages.py --write.

Markdown keeps generated blocks so GitHub and search crawlers see the same
facts without a running backend. Blocks are named renderers, never arbitrary
trusted text. The guard checks their exact contents and checks prose outside
blocks for catalog assertions and installation commands. Contextual mentions,
worked examples and descriptions of other products are not a support roster.
"""

from __future__ import annotations

import json
from pathlib import Path
import re

from . import support_matrix as source

BLOCK = re.compile(r"<!-- support:([\w/-]+) -->\n(.*?)\n<!-- /support -->", re.S)


INLINE = re.compile(r'<span data-support="([\w/-]+)">(.*?)</span>', re.S)
FENCES = {
    "fence/1": "```bash\n{{main}}\nbrnrd setup\n```",
    "fence/2": "```bash\n{{development}}\npytest\n```",
    "fence/3": "```bash\n{{main}}\n```",
    "fence/4": "```bash\n{{npm}}\nbrnrd --version\n```",
    "fence/5": "```bash\n"
    "{{main}}\n"
    "# or: {{npm}}     # if you have Node: the same installer, pinned "
    "to its release\n"
    "brnrd --version\n"
    "```",
    "fence/6": "```bash\n{{npm}}\nbrnrd setup\n```",
    "fence/7": "```bash\n{{main}}     # or: {{npm}}\nbrnrd --version\n```",
}


def inline_render(name: str) -> str:
    from html import escape

    def code(value):
        return "<code>" + escape(value) + "</code>"

    def joined(items, conjunction="or"):
        return (
            (
                ", ".join(items[:-1])
                + (", " if len(items) > 2 else " ")
                + conjunction
                + " "
                + items[-1]
            )
            if len(items) > 1
            else "".join(items)
        )

    if name == "self-hosted-live-list":
        names = [r["label"] for r in source.shell_catalog()]
        names += [
            ("the web dashboard" if d.is_brnrd_dev else d.label)
            + (
                " (self-hosted gate)"
                if not d.cloud_settings and not d.is_brnrd_dev
                else ""
            )
            for d in source.DOORS
            if d.shipped()
        ]
        return joined(names, "and")
    if name.startswith("command/"):
        return code(source.INSTALL_ROUTES[name.split("/", 1)[1]]["command"])
    if name.startswith("label/"):
        return escape(source.SHELL_LABELS[name.split("/", 1)[1]])
    if name.startswith("shells/"):
        style = name.split("/", 1)[1]
        return joined(
            [
                code(r["slug"])
                if style == "slugs"
                else escape(r["label"])
                + (" (" + code(r["slug"]) + ")" if style == "code" else "")
                for r in source.shell_catalog()
            ]
        )
    if name.startswith("gates/"):
        names = source.gate_names()
        if name.endswith("/other"):
            names = [n for n in names if n != "telegram"]
        return joined(
            [code(n) for n in names], "and" if name.endswith("/other") else "or"
        )
    if name == "cores/grok":
        row = next(r for r in source.shell_catalog() if r["slug"] == "grok")
        return ", ".join(
            code(c["model"]) for c in row["cores"] if c["model"] != "CLI default"
        )
    raise ValueError(f"unknown inline support fragment: {name}")


def inline(name: str) -> str:
    return f'<span data-support="{name}">{inline_render(name)}</span>'


def render(name: str) -> str:
    if name.startswith("install/"):
        route = source.INSTALL_ROUTES[name.split("/", 1)[1]]
        return f"```bash\n{route['command']}\n```"
    if name == "reach-line":
        own = [
            s["label"]
            for g in source.REACH_GROUPS
            if g["slug"] == "byo"
            for s in g["surfaces"]
            if s["loomConnector"]
        ]
        text = f"**Reach it from {source.join_or(source.reach_labels())}.**"
        if own:
            text += f" On this machine, use the local board or pair your own {source.join_or(own)}."
        return text
    if name == "docs-intro":
        return (
            f"Send a task from {source.join_or(source.self_hosted_labels())}. Watch the progress card\n"
            "change while the agent works. Correct course at runner boundaries. Get a\n"
            "branch, a pull request, or an answer back in the same thread."
        )
    if name in {"readme-diagram", "docs-diagram"}:
        shells = " · ".join(row["slug"].capitalize() for row in source.shell_catalog())
        if name == "readme-diagram":
            lines = [
                "you, from anywhere",
                " · ".join(source.reach_labels(diagram=True)),
                "│",
                "▼",
                "the loom · your machine",
                "│",
                "▼",
                shells,
                "│",
                "▼",
                "progress · replies · git",
            ]
        else:
            lines = [
                "you · " + " / ".join(source.self_hosted_labels(diagram=True)),
                "│",
                "▼",
                "a small gate",
                "│",
                "▼",
                "brnrd daemon · your machine · your repo",
                "│",
                shells,
                "│",
                "▼",
                "progress · replies · git",
            ]
        width = max(map(len, lines))
        return (
            "```text\n"
            + "\n".join(line.center(width).rstrip() for line in lines)
            + "\n```"
        )
    if name in FENCES:
        text = FENCES[name]
        for route, fields in source.INSTALL_ROUTES.items():
            text = text.replace("{{" + route + "}}", fields["command"])
        return text
    if name == "shells":
        return inline_render("shells/code")
    if name == "doors":
        return "\n".join(
            [
                "| Door | Carried by | Code shipped | Hosted configuration |",
                "| --- | --- | --- | --- |",
                *[
                    f"| {d.label} | {d.carrier} | {'yes' if d.shipped() else 'no'} | "
                    f"{'built in' if d.is_brnrd_dev else 'deployment dependent' if d.cloud_settings else 'self-hosted only'} |"
                    for d in source.DOORS
                ],
                "",
                "Code shipped does not mean configured or healthy. Each self-hosted door needs its own setup; brnrd.dev reports its current hosted configuration separately.",
            ]
        )
    if name == "shell-setup":
        return "\n".join(
            f"- **{row['label']}** (`{row['slug']}`): follow {source.SHELL_SETUP.get(row['slug'], 'the CLI vendor setup instructions')} and sign in on this machine."
            for row in source.shell_catalog()
        )
    if name == "reach":
        return "\n\n".join(
            f"**{group['label'].capitalize()}:** "
            + " ".join(
                f"{surface['label']}: {surface['detail']}"
                + (" Not yet a loom connector." if not surface["loomConnector"] else "")
                for surface in group["surfaces"]
            )
            for group in source.REACH_GROUPS
        )
    if name == "providers":
        return "\n".join(
            [
                "| Body | Runs on | Default model | Fuel reading |",
                "| --- | --- | --- | --- |",
                *[
                    f"| `{p['body']}` | {p['runsOn']} | `{p['model']}` | {p['fuelReading']} |"
                    for p in source.provider_catalog()
                ],
            ]
        )
    if name == "cores":
        return "\n".join(
            [
                "| Shell | Profile | Bundled core | Provider |",
                "| --- | --- | --- | --- |",
                *[
                    f"| {row['label']} | `{core['id']}` | `{core['model']}` | {core['provider']} |"
                    for row in source.shell_catalog()
                    for core in row["cores"]
                ],
                "",
                "This is the bundled catalog, not a claim about your sign-in or available quota. Run `brnrd runners list --all` for this machine's profiles.",
            ]
        )
    raise ValueError(f"unknown support block: {name}")


def block(name: str) -> str:
    return f"<!-- support:{name} -->\n{render(name)}\n<!-- /support -->"


def refresh(text: str) -> str:
    return BLOCK.sub(lambda m: block(m[1]), INLINE.sub(lambda m: inline(m[1]), text))


def pages(root: Path) -> list[Path]:
    """All public docs and frontend content, including future routes."""
    return sorted(
        {
            root / "README.md",
            *(root / "packaging").rglob("*.md"),
            *(
                p
                for base in (root / "docs/src/content/docs", root / "src/frontend/src")
                for p in base.rglob("*")
                if p.suffix in {".md", ".mdx", ".svelte", ".ts"}
                and not p.name.endswith(".test.ts")
            ),
        }
    )


def handwritten(text: str, *, shells=None, providers=None) -> list[tuple[int, str]]:
    """Find owned assertions, using registry vocabulary, not today's strings.

    A catalog assertion either says support/availability explicitly or
    enumerates three or more catalog members. A single named example (or a
    comparison between two products) is prose, not an exhaustive catalog.
    Installation command syntax is always owned, even inside a code fence.
    """
    # Keep line coordinates stable after removing verified generated blocks.
    text = BLOCK.sub(lambda m: "\n" * m[0].count("\n"), text)
    text = INLINE.sub(lambda m: "\n" * m[0].count("\n"), text)
    shells = source.shell_catalog() if shells is None else shells
    providers = source.provider_catalog() if providers is None else providers
    labels = [r["label"] for r in shells] + [d.label for d in source.DOORS]
    labels += [p["body"] for p in providers]
    # Slugs in backticks are also catalog members; plain 'signal' is a word.
    tokens = labels + [f"`{r['slug']}`" for r in shells]
    provider_pattern = "|".join(
        re.escape(p["body"]).replace(r"\-", r"[-\s]+") for p in providers
    )
    entity_pattern = "|".join(
        re.escape(t) for t in sorted(set(tokens), key=len, reverse=True)
    )
    if provider_pattern:
        entity_pattern += f"|(?i:{provider_pattern})"
    entity = re.compile(entity_pattern)
    install = re.compile(
        r"(?:curl|wget)\b[^\n]*https?://brnrd\.dev/install\b|"
        r"\b(?:npm\s+(?:install|i|update)\s+(?:-[\w-]+\s+)*brnrd\b|npx\s+brnrd\b)|"
        r"\b(?:pipx\s+install|uv\s+tool\s+install|pip\s+install)\s+brnrd\b",
        re.I,
    )
    exact_commands = [
        line
        for route in source.INSTALL_ROUTES.values()
        for line in route["command"].splitlines()
        if line != "cd brnrd"
    ]
    findings = []
    # Paragraphs cover wrapped Markdown; code_facts extracts individual JS
    # string literals before reaching here.
    offset = 0
    for part in re.split(r"(\n\s*\n)", text):
        chunks = [part] if "```" in part else re.split(r"(?<=[.!?;])\s+", part)
        for chunk in chunks:
            # Links, URLs, image alt text, dated output, and diagrams aren't
            # support predicates. Only count distinct members of prose lists.
            prose = re.sub(r"https?://[^\s)\"']+", "", chunk)
            prose = re.sub(r"\*\*|`", "", prose)
            names = {m[0].lower() for m in entity.finditer(chunk)}
            predicate = re.search(
                r"\bbrnrd\s+(?:supports?|drives|works? with)\b|"
                r"(?:^|[\n.!?]\s*)(?:available|bundled|live today)[^.!?]*[:—]|"
                r"(?:shells|coding.agent CLI|doors)\s*(?:on[^:—]*)?[:—]",
                prose,
                re.I,
            )
            direct_claim = re.search(
                rf"(?:{entity.pattern})\s+(?:(?:CLI|shell|door)\s+)?(?:is|are)\s+(?:supported|available|live)\b|"
                rf"\b(?:supported|available)\s+(?:{entity.pattern})|"
                rf"\bbrnrd\s+(?:can\s+)?runs?\s+(?:{entity.pattern})",
                prose,
                re.I,
            )
            shell_names = {
                row["slug"]
                for row in shells
                if row["label"] in chunk or f"`{row['slug']}`" in chunk
            }
            door_names = {d.slug for d in source.DOORS if d.label in chunk}
            enumeration = (
                len(shell_names) >= 3
                and re.search(
                    r"\b(?:CLI|shells|medium|coding.agent)[^.!?]*(?:[:—]|is the medium)",
                    prose,
                    re.I,
                )
            ) or (
                len(door_names) >= 3
                and re.search(
                    r"(?:reach|send a task|letters)\b[^.!?]*\bfrom\b", prose, re.I
                )
            )
            diagram_roster = (
                "│" in chunk
                and max(len(shell_names), len(door_names)) >= 2
                and "```" in chunk
            )
            provider_heading = (
                provider_pattern
                and re.search(provider_pattern, chunk, re.I)
                and re.search(r"\b(?:providers|bodies)\s*[:—]", prose, re.I)
            )
            provider_ids = {p["body"] for p in providers if f"`{p['body']}`" in chunk}
            provider_roster = bool(provider_ids) and re.search(
                r"^\|.*\b(?:body|provider|default model)\b", chunk, re.I | re.M
            )
            if (
                install.search(chunk)
                or any(cmd in chunk for cmd in exact_commands)
                or (names and (predicate or direct_claim))
                or enumeration
                or diagram_roster
                or provider_roster
                or provider_heading
            ):
                findings.append((text[:offset].count("\n") + 1, chunk.strip()))
            offset += len(chunk)
    return findings


def page_facts(path: Path, text: str) -> list[tuple[int, str]]:
    if path.suffix in {".md", ".mdx"}:
        return handwritten(text)
    if path.suffix == ".svelte":
        # Comments/CSS/identifiers are not page copy. Script strings and HTML
        # text both are; inspect both without treating code as a sentence.
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", text, re.S)
        body = re.sub(r"<(script|style)[^>]*>.*?</\1>|<!--.*?-->", "", text, flags=re.S)
        body = re.sub(r"<[^>]+>", "", body)
        return handwritten(body) + [
            hit for script in scripts for hit in code_facts(script)
        ]
    return code_facts(text)


def _js_strings(text: str):
    """Linear scan of quoted JS copy, skipping line/block comments.

    A regex with nested alternatives over a whole TypeScript file can spend
    exponential time on escaped quotes. This scan always advances once.
    Regex literals are skipped when they occur where an expression starts.
    """
    i = 0
    previous = ""
    while i < len(text):
        c = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i + 2)
            i = len(text) if end < 0 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        if c in {"'", '"', "`"}:
            start, quote = i, c
            i += 1
            content_start = i
            while i < len(text):
                if text[i] == "\\":
                    i += 2
                elif text[i] == quote:
                    yield start, text[content_start:i]
                    i += 1
                    break
                else:
                    i += 1
            previous = quote
            continue
        if c == "/" and previous in "=(:,[!&|?{;":
            # Ignore quotes in /["']/ and similar regex character classes.
            i += 1
            in_class = False
            while i < len(text) and text[i] != "\n":
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "[":
                    in_class = True
                elif text[i] == "]":
                    in_class = False
                elif text[i] == "/" and not in_class:
                    i += 1
                    break
                i += 1
            previous = "/"
            continue
        if not c.isspace():
            previous = c
        i += 1


def code_facts(text: str) -> list[tuple[int, str]]:
    shells = source.shell_catalog()
    providers = source.provider_catalog()
    strings = list(_js_strings(text))
    findings = [
        (text[:offset].count("\n") + 1, fact)
        for offset, value in strings
        for _, fact in handwritten(value, shells=shells, providers=providers)
    ]
    # A hand-authored roster is still a copy even if each label occupies its
    # own string literal. Match the data shape and registry members, not a
    # particular variable name or this release's four shell labels.
    literal_values = {value for _, value in strings}
    roster_members = max(
        len({row["slug"] for row in shells if row["label"] in literal_values}),
        len({door.slug for door in source.DOORS if door.label in literal_values}),
        len({p["body"] for p in providers if p["body"] in literal_values}),
    )
    if (
        roster_members >= 2
        and re.search(r"\bslug\s*:", text)
        and re.search(r"\blabel\s*:", text)
    ):
        findings.append(
            (
                1,
                "hand-written catalog roster (slug/label records); import the generated catalog",
            )
        )
    return findings


def check(root: Path) -> list[str]:
    errors = []
    for path in pages(root):
        if not path.exists():
            continue
        text = path.read_text()
        try:
            if refresh(text) != text:
                errors.append(
                    f"{path.relative_to(root)}: stale generated support block; run python scripts/support_pages.py --write"
                )
        except (ValueError, KeyError) as exc:
            errors.append(f"{path.relative_to(root)}: {exc}")
        # Unmatched markers must not hide a fact from the scanner.
        if text.count("<!-- support:") != len(BLOCK.findall(text)):
            errors.append(f"{path.relative_to(root)}: malformed support block")
        errors.extend(
            f"{path.relative_to(root)}:{line}: hand-written catalog fact: {fact[:180]}"
            for line, fact in page_facts(path, text)
        )
    artifact = root / "src/frontend/src/lib/supportCatalog.json"
    if (
        not artifact.exists()
        or json.loads(artifact.read_text()) != source.public_catalog()
    ):
        errors.append(
            "supportCatalog.json: stale; run python scripts/support_pages.py --write"
        )
    return errors
