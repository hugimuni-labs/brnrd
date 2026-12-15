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


def render(name: str) -> str:
    if name.startswith("install/"):
        route = source.INSTALL_ROUTES[name.split("/", 1)[1]]
        return f"```bash\n{route['command']}\n```"
    if name == "shells":
        return (
            "Bundled coding-agent shells: "
            + ", ".join(
                f"{row['label']} (`{row['slug']}`)" for row in source.shell_catalog()
            )
            + ". Sign in to at least one on the machine that runs brnrd."
        )
    if name == "doors":
        return "\n".join(
            [
                "| Self-hosted door | Code shipped | Hosted configuration |",
                "| --- | --- | --- |",
                *[
                    f"| {d.label} | {'yes' if d.shipped() else 'no'} | "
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
                for surface in group["surfaces"]
            )
            for group in source.REACH_GROUPS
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
    return BLOCK.sub(lambda m: block(m[1]), text)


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


def handwritten(text: str) -> list[tuple[int, str]]:
    """Find owned assertions, using registry vocabulary, not today's strings.

    A catalog assertion either says support/availability explicitly or
    enumerates three or more catalog members. A single named example (or a
    comparison between two products) is prose, not an exhaustive catalog.
    Installation command syntax is always owned, even inside a code fence.
    """
    # Keep line coordinates stable after removing verified generated blocks.
    text = BLOCK.sub(lambda m: "\n" * m[0].count("\n"), text)
    labels = [r["label"] for r in source.shell_catalog()] + [
        d.label for d in source.DOORS
    ]
    # Slugs in backticks are also catalog members; plain 'signal' is a word.
    tokens = labels + [f"`{r['slug']}`" for r in source.shell_catalog()]
    entity = re.compile(
        "|".join(re.escape(t) for t in sorted(set(tokens), key=len, reverse=True)),
    )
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
    # Paragraphs cover wrapped markdown. TS/Svelte are checked one line at a
    # time: a whole object/component must not become one giant enumeration.
    offset = 0
    for part in re.split(r"(\n\s*\n)", text):
        chunks = [part]
        for chunk in chunks:
            # Links, URLs, image alt text, dated output, and diagrams aren't
            # support predicates. Only count distinct members of prose lists.
            prose = re.sub(r"https?://[^\s)\"']+", "", chunk)
            prose = re.sub(r"\*\*|`", "", prose)
            names = {m[0].lower() for m in entity.finditer(chunk)}
            predicate = re.search(
                r"\bbrnrd\s+(?:supports?|drives|works? with)\b|"
                r"(?:^|[\n.!?]\s*)(?:supported|available|bundled|live today)[^.!?]*[:—]|"
                r"(?:shells|coding.agent CLI|doors)\s*(?:on[^:—]*)?[:—]",
                prose,
                re.I,
            )
            shell_names = {
                row["slug"]
                for row in source.shell_catalog()
                if row["label"] in chunk or f"`{row['slug']}`" in chunk
            }
            door_names = {d.slug for d in source.DOORS if d.label in chunk}
            enumeration = max(len(shell_names), len(door_names)) >= 3 and re.search(
                r"(?:reach|send a task|letters)\b[^.!?]*\bfrom\b|"
                r"\b(?:CLI|shells|medium|coding.agent)[^.!?]*(?:[:—]|is the medium)",
                prose,
                re.I,
            )
            if (
                install.search(chunk)
                or any(cmd in chunk for cmd in exact_commands)
                or (names and predicate)
                or enumeration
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


def code_facts(text: str) -> list[tuple[int, str]]:
    # Strip comments before extracting JS string literals. Backtick template
    # strings are included, so adding a literal to a template cannot evade CI.
    text = re.sub(r"/\*.*?\*/|(?m:^\s*//.*$)", "", text, flags=re.S)
    strings = re.finditer(r"(['\"`])((?:\\.|(?!\1).)*?)\1", text, re.S)
    return [
        (text[: m.start()].count("\n") + 1, fact)
        for m in strings
        for _, fact in handwritten(m[2])
    ]


def check(root: Path) -> list[str]:
    errors = []
    for path in pages(root):
        if not path.exists():
            continue
        text = path.read_text()
        try:
            if refresh(text) != text:
                errors.append(
                    f"{path.relative_to(root)}: stale generated support block"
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
