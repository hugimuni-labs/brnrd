"""List main's prose sentences absent from changed Markdown/Svelte pages.

Svelte catalog expressions are evaluated for matching; changed generated fragments
are reported with an explicit review explanation rather than silently ignored.
Run from the repository root. This is a review receipt, not a substitute for review.
"""

import html
import re
import subprocess
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from brr import support_matrix as catalog  # noqa: E402


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


def prose(text):
    text = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
    text = re.sub(r"<(script|style)\b.*?</\1>", "", text, flags=re.S)
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = text.replace("<command>", "&lt;command&gt;")
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text)
    return re.sub(
        r"\s+", " ", html.unescape(text).replace("`", "").replace("**", "")
    ).strip()


def audit():
    files = git(
        "diff", "--name-only", "origin/main", "--", "*.md", "*.svelte"
    ).splitlines()
    reasons = {
        (
            "docs/src/content/docs/getting-started/connect.md",
            "## Self-hosted: bring your own gate Telegram is the shortest setup path: The CLI also recognizes slack, github, signal, and cloud gate names.",
        ): "Only "
        "accepted "
        "gate-name "
        "fragment "
        "changes "
        "order "
        "to "
        "registry "
        "order; "
        "surrounding "
        "sentence "
        "retained.",
        (
            "docs/src/content/docs/guides/models.md",
            "A pinned core (grok-4.7, grok-4.6, grok-4.5, grok-4.7-build-fast) sets -m for that invocation only.",
        ): "Only "
        "pinned "
        "Grok "
        "core-name "
        "fragment "
        "changes "
        "order "
        "to "
        "registry "
        "order; "
        "every "
        "named "
        "core "
        "and "
        "surrounding "
        "sentence "
        "retained.",
        (
            "docs/src/content/docs/guides/vps-install.md",
            "Install a coding-agent CLI, and authenticate it brnrd drives Claude Code, Codex, or Grok — it doesn't replace them, so one has to be on the box first, authenticated with your own subscription or API key.",
        ): "Only "
        "CLI-name "
        "fragment "
        "expands "
        "from "
        "three "
        "to "
        "all "
        "four "
        "registered "
        "shells; "
        "requirement, "
        "non-replacement "
        "and "
        "authentication "
        "clauses "
        "retained.",
        (
            "docs/src/content/docs/index.md",
            "## Shells and doors Shells ClaudeClaude Code { }Codex Connectors TelegramTelegram #Slack GitHubGitHubnotifications Web dashboardWeb dashboard WhatsAppWhatsApp SignalSignal Live today: Claude Code, Codex, Telegram, Slack (self-hosted gate), GitHub, the web dashboard, WhatsApp, and Signal (self-hosted gate).",
        ): "Intro "
        "door "
        "fragment "
        "expands "
        "from "
        "four "
        "to "
        "six "
        "shipped "
        "surfaces. "
        "Old "
        "decorative "
        "HTML "
        "shelf "
        "(including "
        "SVG "
        "titles) "
        "becomes "
        "the "
        "generated "
        "shell "
        "list "
        "and "
        "carried-door "
        "table; "
        "all "
        "old "
        "members "
        "remain. "
        "Live-today "
        "list "
        "expands "
        "to "
        "all "
        "registered "
        "shells; "
        "its "
        "following "
        "explanatory "
        "prose "
        "remains "
        "verbatim.",
        (
            "docs/src/content/docs/index.md",
            "Send a task from Telegram, Slack, GitHub, or the web.",
        ): "Intro "
        "door "
        "fragment "
        "expands "
        "from "
        "four "
        "to "
        "six "
        "shipped "
        "surfaces. "
        "Old "
        "decorative "
        "HTML "
        "shelf "
        "(including "
        "SVG "
        "titles) "
        "becomes "
        "the "
        "generated "
        "shell "
        "list "
        "and "
        "carried-door "
        "table; "
        "all "
        "old "
        "members "
        "remain. "
        "Live-today "
        "list "
        "expands "
        "to "
        "all "
        "registered "
        "shells; "
        "its "
        "following "
        "explanatory "
        "prose "
        "remains "
        "verbatim.",
        (
            "docs/src/content/docs/reference/cli.md",
            "| | brnrd gate auth | Authenticate telegram, slack, github, signal, or cloud.",
        ): "Only "
        "accepted "
        "gate-name "
        "fragment "
        "changes "
        "order "
        "to "
        "registry "
        "order; "
        "surrounding "
        "reference "
        "sentence "
        "retained.",
        (
            "packaging/npm/README.md",
            "# brnrd brnrd runs Claude Code or Codex on your Mac or Linux machine using the coding subscription you already have.",
        ): "Only "
        "shell-name "
        "fragment "
        "expands "
        "from "
        "two "
        "to "
        "all "
        "four "
        "registered "
        "shells; "
        "subscription "
        "and "
        "machine "
        "clauses "
        "retained.",
    }
    missing = 0
    unexplained = 0
    for name in files:
        old = git("show", "origin/main:" + name)
        new = Path(name).read_text()
        # These expressions evaluate to exactly the original visible text today.
        if name.endswith(".svelte"):
            new = new.replace(
                "{INSTALL_NPM}", catalog.INSTALL_ROUTES["npm"]["command"]
            ).replace("{INSTALL_NPX}", catalog.INSTALL_ROUTES["npx"]["command"])
            new = new.replace(
                "{hostedReachSentence}",
                f"brnrd.dev carries letters from {catalog.join_or(catalog.reach_labels(hosted_only=True))} to your loom and shows its board.",
            )
        current = prose(new)
        absent = []
        for sentence in re.split(r"(?<=[.!?])\s+", prose(old)):
            if sentence and sentence not in current:
                absent.append(sentence)
        print(f"{name}: {len(absent)} unmatched prose segment(s)")
        for sentence in absent:
            print("  MAIN: " + sentence)
            reason = reasons.get((name, sentence))
            print("  WHY: " + (reason or "UNEXPLAINED"))
            unexplained += not bool(reason)
        missing += len(absent)
    print(
        f"{len(files)} files; {missing} named prose changes; {unexplained} unexplained. Tables, fences and generated fragments require the accompanying diff review."
    )
    return unexplained


if __name__ == "__main__":
    raise SystemExit(audit())
