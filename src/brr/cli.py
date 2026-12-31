"""brnrd CLI — thin dispatch layer over the library modules.

The surface is **nouns first**: a handful of blessed shortcuts for the verbs
every doc already uses (``init``, ``run``, ``review``, ``up``, ``down``), then
one noun per subsystem (``daemon``, ``gate``, ``account``, …). Machine-facing
endpoints (``hook``, ``statusline``) and developer probes (``prompts``,
``worktree-hygiene``) still parse but are hidden from ``--help``: they are
called by the runner's lifecycle or by a resident that was told the spelling,
never discovered by a user reading the verb list. ``ALL_COMMANDS`` /
``PUBLIC_COMMANDS`` pin both sets so drift becomes a test failure.
"""

from __future__ import annotations

import argparse
import os
import textwrap
from pathlib import Path

from . import closekeyword
from . import gates as _gates

#: Every gate brnrd knows how to auth/bind/configure — **derived, never
#: re-listed**. ``gates.BUILTIN_GATES`` owns the set; this was a second copy
#: of the same literal until 2026-08-05, and both files carried a comment
#: calling themselves its single source of truth. Signal joining stayed
#: consistent by hand, which is the property a derived name does not need.
GATES = _gates.BUILTIN_GATES

#: Platforms that reach brnrd through a gate of a *different* name. A user who
#: types the channel they actually use is asking a real question and deserves
#: a pointer, not "unknown gate": WhatsApp is publicly listed as a supported
#: door (``support_matrix.DOORS``) while being a platform branch inside the
#: cloud gate rather than a gate of its own.
GATE_BY_PLATFORM: dict[str, tuple[str, str]] = {
    "whatsapp": (
        "cloud",
        "whatsapp is not a gate: it is a platform on the managed cloud lane, "
        "so there is nothing to configure locally. Connect the number on "
        "brnrd.dev, then run `brnrd gate setup cloud` to pair this repo.",
    ),
}

#: Top-level spellings retired by the noun consolidation (#49). Pre-release,
#: these do not survive as silent aliases — each fails with a one-line pointer
#: at the noun that absorbed it. Kept as parsers (not deleted outright) so the
#: error is a *pointer* rather than argparse's bare "invalid choice".
RETIRED_COMMANDS = {
    "auth": "brnrd gate auth <gate>",
    "bind": "brnrd gate bind <repo> <gate>",
    "connect": "brnrd account connect [url]",
}

#: Verbs listed by ``brnrd --help`` — the user-facing surface.
PUBLIC_COMMANDS = (
    "init", "run", "review", "up", "down",
    "daemon", "gate", "account", "home", "config",
    "kb", "docs", "portal", "runners", "bench", "agent", "ergonomics",
    "completions", "gc",
    "resume", "drop",
)

#: Verbs that parse but are hidden from ``--help``.
#
# ``config`` lands here, not in ``PUBLIC_COMMANDS``, on a test-suite
# constraint, not a discoverability judgment: ``test_help_stays_small_
# enough_to_read`` pins an 18-verb ceiling on the public list and it was
# already full. ``brnrd config promote`` is a rare, operator-run,
# one-time migration (issue #533) — closer in shape to ``prompts``/
# ``worktree-hygiene`` (parses, documented, not a everyday verb) than to
# the daily-use nouns the ceiling protects. It still parses, keeps its
# docstring, and is named explicitly in onboarding docs; if a future
# maintainer wants it front-and-center, retiring or folding another verb
# to make room is the tradeoff to make deliberately, not by accident here.
#
# ``relic`` is hidden for the same reason as ``emotes``: it is the
# resident's, not the operator's — it only does anything inside a live wake,
# and ``daemon-substrate.md`` / ``brnrd docs portals`` point a resident at
# the spelling directly. It also could not be public without evicting
# something from the 18-verb ceiling.
#
# ``close-check`` is hidden on the same reasoning: it is the resident's half
# of #839. ``gate: forge`` PR bodies are checked in the daemon whether anyone
# calls this or not; the verb exists for the hand-``gh pr create`` path, where
# a run gates on it deliberately and ``brnrd docs portals`` carries the
# spelling. An operator browsing ``--help`` has no use for it, and the public
# list is at its ceiling.
#
# ``mood`` (the mood seam's ergonomics ask, 2026-08-03) is the resident's
# front door onto `.mood`, same shape as ``relic``/``promise``: it only does
# anything inside a live wake, and it collapses the lookup-then-write
# round-trip ``brnrd emotes`` used to leave to the resident by hand.
#
# ``notes`` (2026-08-07) is the same shape once more: the map of the
# *resident's* own durable writing surfaces — where each lives, who parses
# it, what grammar it wants, and what the deterministic preflight found.
# An operator browsing ``--help`` has no use for it; a resident about to
# write into a half-remembered surface does, and the substrate points at
# the spelling.
#
# ``cut`` (design-the-bolt.md, 2026-08-07) is the resident's own front door
# onto the bolt — the run-completion declaration, sibling of ``do``/``await``
# in shape and reasoning: a live-wake verb, not an operator's terminal.
HIDDEN_COMMANDS = (
    "prompts", "hook", "statusline", "worktree-hygiene", "emotes",
    "relic", "gate-run", "close-check", "promise", "act", "mood", "do", "notes",
    "await", "cut", "legend", "item", "asks", "goal", "queue", "envoy",
    "dominion", "hud", "states", "threads", "publish", "setup", "wish", "wishes", "graph",
    "add",
)

#: What ``brnrd promise`` accepts, spelled here so building the parser costs
#: no import of :mod:`brr.promises` (every verb's help text is built on every
#: invocation, including ``--help``). Held equal to ``promises.PROMISABLE``
#: by a test rather than by a comment — the honest form of "keep these in
#: sync" is one that goes red.
_PROMISABLE = (
    "commit", "branch", "pr", "merge", "kb", "issue", "comment", "message",
    "file",
)

#: Promisable kinds the daemon already derives without anyone writing a
#: relic by hand: commits/branch from ``git log``, ``merge`` from a merge
#: commit's own shape, ``kb`` from the pages the knowledge capture commits
#: at closeout (see ``relics.derive_auto`` / ``knowledge.capture``). A
#: promise naming one of these is answered by work that happens anyway, so
#: ``relic`` owes no subcommand for it. Everything else in ``_PROMISABLE``
#: is the hand-attested half — the only half a promise is really for — and
#: needs one (#1060). Checked against the live ``relic`` subcommand set by
#: a test that goes red on drift, same idiom as the ``_PROMISABLE`` /
#: ``promises.PROMISABLE`` pair above.
_RELIC_AUTO_DERIVED = frozenset({"commit", "branch", "merge", "kb"})

#: Everything ``brnrd <verb>`` accepts, retired pointers included.
ALL_COMMANDS = tuple(
    sorted(PUBLIC_COMMANDS + HIDDEN_COMMANDS + tuple(RETIRED_COMMANDS))
)

#: Set by the npm launcher (``packaging/npm/bin/brnrd.js``) when the process
#: was started through ``npx brnrd``. Absent for every other install shape.
LAUNCHER_ENV = "BRNRD_LAUNCHER"


def brnrd_cmd() -> str:
    """How the user must spell a brnrd command **on this machine**.

    ``npx brnrd init`` installs into a managed virtualenv under
    ``~/.local/share/brnrd`` and execs the binary inside it; it never puts
    ``brnrd`` on the user's PATH. So every line that ends "then run ``brnrd
    up``" is a lie to that user — and the first one they meet is the last
    line of their first session. The launcher is the only component that
    knows which spelling brought it here, so it says so in the environment
    and this reads it back.

    Read at *call* time, never captured at import: the value is process
    environment, tests monkeypatch it, and a launcher that sets it after
    this module is imported still has to count.

    Compose with it rather than around it — ``f"{brnrd_cmd()} up"`` — so a
    third spelling (should one ever arrive) lands here and nowhere else.
    """
    if os.environ.get(LAUNCHER_ENV) == "npx":
        return "npx brnrd"
    return "brnrd"


class _OrderedAppend(argparse.Action):
    """Append ``(dest, value)`` to one shared, command-line-ordered list.

    ``brnrd do``'s ``--reply``/``--gate`` verbs each need the *next*
    ``--body-file``/``--body`` on the command line, not any later one — and
    ``--body-file`` is legitimately reused by both verbs. Plain
    ``action="append"`` gives four independent lists with the cross-verb
    ordering thrown away; routing all four options through this one action
    (into ``namespace._do_ops``) preserves command-line order so
    ``cli._reconstruct_do_ops`` can pair each body to the verb that
    immediately preceded it, the same way a shell reads the flags left to
    right.
    """

    def __call__(self, parser, namespace, values, option_string=None):
        items = getattr(namespace, "_do_ops", None)
        if items is None:
            items = []
            namespace._do_ops = items
        items.append((self.dest, values))


class _DeprecatedNoPromise(argparse.Action):
    """Accept the retired spelling while recording that it needs a pointer."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, True)
        namespace.used_no_promise_alias = True


def build_parser() -> argparse.ArgumentParser:
    """Build the full argparse tree.

    Split out of ``main`` so the CLI surface is inspectable without running a
    command — the completions generator walks this tree, and the surface test
    pins it.
    """
    from . import __version__
    parser = argparse.ArgumentParser(
        prog=brnrd_cmd(),
        description="Resident agent runtime for local and managed repo work",
        epilog=(
            "The loom, the service the resident runs on: `brnrd loom --help`. "
            "Where this home stands: `brnrd` or `brnrd setup`. "
            "Add or change the AI: `brnrd setup ai`. "
            "Add or mend a channel: `brnrd setup channel`. "
            "Talk without the shared inbox using brnrd local. "
            "Local board: `brnrd setup channel --kind web --wait 0`. "
            "A body's verbs (send, wish, ask, settle, send-self, publish, lib): "
            "`brnrd runtime --help`."
        ),
    )
    parser.add_argument("--version", action="version", version=f"brnrd {__version__}")

    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p = sub.add_parser(
        "plan-check", help="check unused Claude Code and Codex quota",
        description=(
            "Runs your signed-in claude and codex once each to read quota. "
            "They may update their usual state, and the check sends no prompt."
        ),
    )
    p.set_defaults(func=cmd_plan_check)

    p = sub.add_parser("init", help="set up a repo for brnrd")
    p.add_argument("url", nargs="?", default=None, help="clone URL (optional)")
    # #507: `brnrd init` is one verb. The interview wake is what init *is*
    # on a TTY with a working Runner; everything else degrades to the
    # mechanical install automatically, with one line saying why. No flag —
    # a mode switch here would ask the user to choose between two things
    # they have no way to tell apart yet (maintainer decision, 2026-07-22).
    # `-i` survives only as a no-op alias so muscle memory still lands on
    # the friendlier path instead of an argparse error.
    p.add_argument("-i", "--interactive", action="store_true",
                   help="deprecated no-op — the interview is the default")
    # #1746: folded in from the now-retired `brnrd enable` — the one thing
    # worth keeping from that verb. A borrowed checkout (you don't own it,
    # or don't want to dirty its tree) gets every file this install step
    # seeds excluded via `.git/info/exclude` instead of left to commit.
    p.add_argument(
        "--borrowed", action="store_true",
        help="keep every file this install step seeds local to this checkout",
    )
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("run", help="run a task through the runner")
    p.add_argument("instruction", help="what to do")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser(
        "gc", help="prune daemon-accumulated state per retention windows")
    p.add_argument("--dry-run", action="store_true",
                   help="print what would be deleted (counts + bytes per store) without deleting")
    p.set_defaults(func=cmd_gc)

    # Hidden: the resident's spelling for satisfying the `hooks.gate_command`
    # Stop-hook obligation, not a verb a human browsing `--help` picks —
    # same shape as `hook`/`worktree-hygiene` (parses, documented directly
    # at the point of use, no --help line spent).
    p = sub.add_parser("gate-run")
    p.add_argument(
        "--override-command", default=None,
        help="run this instead of the configured hooks.gate_command",
    )
    p.set_defaults(func=cmd_gate_run)

    # Omitting `help=` is what hides a subparser: argparse only adds it to the
    # help listing when the kwarg is present (`help=argparse.SUPPRESS` renders a
    # literal "==SUPPRESS==" line instead). Developer probe, not an operator verb.
    p = sub.add_parser("worktree-hygiene")
    p.set_defaults(func=cmd_worktree_hygiene)

    p = sub.add_parser("review", help="work with diffense review packs")
    p.add_argument("pack", help="path to a review pack JSON file")
    p.add_argument("--check", action="store_true",
                   help="validate the pack's schema, card graph, and locators")
    p.add_argument("--pr-body", action="store_true",
                   help="project the pack into a Markdown pull-request body")
    p.add_argument("--pr-title", action="store_true",
                   help="print the pull-request title derived from the pack")
    p.add_argument("--fallback-title", default=None,
                   help="fallback title when the pack has no better title")
    p.add_argument("--render-url", default=None,
                   help="interactive review URL to include in the PR body")
    p.add_argument("--render-base-url", default=None,
                   help="renderer shell base URL for gist-backed review links")
    p.add_argument("--relay", action="store_true",
                   help="publish a rich review link: secret gist first, brnrd relay fallback")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_review)

    # The opt-in half of #839. `gate: forge` PR bodies are checked at the
    # outbox drain, where refusal is enforced; a PR opened by hand with
    # `gh pr create` passes through no brnrd code at all, so the honest
    # coverage there is a verb a run can call on the body file before it
    # shells out — not a wrapper pretending to be a chokepoint.
    p = sub.add_parser("close-check")
    p.add_argument(
        "path", nargs="?", default="-",
        help="file to check; '-' or omitted reads stdin",
    )
    p.add_argument(
        "--channel", default="pr-body", choices=sorted(closekeyword.CHANNELS),
        help="which surface this text is headed for (default: pr-body)",
    )
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.add_argument("--resolve", action="store_true",
                   help="look up the current state of each close ref on the forge")
    p.add_argument("--repo", metavar="OWNER/NAME",
                   help="repo --resolve looks the refs up in (default: whatever "
                        "gh resolves from the working directory)")
    p.set_defaults(func=cmd_close_check)

    # Help text lives in setup_channel.build_setup_parser, so `brnrd setup -h`
    # and `brnrd setup help` stay one text. No help= here: `setup` stays off
    # the front-door verb list while PUBLIC_COMMANDS is at its ceiling.
    from .loom.runtime.setup_channel import build_setup_parser
    parent = build_setup_parser(add_help=False)
    p = sub.add_parser(
        "setup",
        parents=[parent],
        description=parent.description,
        epilog=parent.epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.set_defaults(func=cmd_setup_channel)

    from .loom.runtime.mcp_keys import add_parser as add_mcp_key_parser
    add_mcp_key_parser(sub)

    gate_help = f"gate name ({', '.join(GATES)})"

    gate_p = sub.add_parser(
        "gate",
        help="configure the gates brnrd speaks through",
        epilog="A chat or the local board is `brnrd setup channel`, not a gate. "
               "Add or change the AI: `brnrd setup ai`.",
    )
    gate_sub = gate_p.add_subparsers(dest="gate_command", required=True)

    p = sub.add_parser("add", help="add the project in this folder to the brnrd setup made")
    p.add_argument("folder", nargs="?", default=".",
                   help="project folder to add (default: this folder)")
    p.add_argument("--home", help="loom home to add the project to")
    p.set_defaults(func=lambda args: __import__(
        "brr.loom.runtime.addproject", fromlist=["main"]).main(
            [args.folder] + (["--home", args.home] if args.home else [])))

    p = gate_sub.add_parser("setup", help="configure a gate in one step (auth + bind)")
    p.add_argument("gate", help=gate_help)
    p.set_defaults(func=cmd_setup)

    p = gate_sub.add_parser("auth", help="authenticate a gate")
    p.add_argument("gate", help=gate_help)
    p.set_defaults(func=cmd_auth)

    p = gate_sub.add_parser("bind", help="bind a repo-local gate to this repo")
    p.add_argument("repo", help="repo path to bind")
    p.add_argument("gate", help=gate_help)
    p.set_defaults(func=cmd_bind)

    p = gate_sub.add_parser("list", help="show which gates are configured here")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_gate_list)

    account_p = sub.add_parser(
        "account", help="the connected account home and the repos under it")
    account_sub = account_p.add_subparsers(dest="account_command", required=True)

    p = account_sub.add_parser("add", help="add a repo to the connected account home")
    p.add_argument("repo", help="repo path to add")
    p.add_argument("--default", action="store_true",
                   help="also make it the account default (where schedules fire)")
    p.set_defaults(func=cmd_add)

    p = account_sub.add_parser("connect", help="link this daemon to brnrd")
    p.add_argument("url", nargs="?", default=None,
                   help="brnrd base URL (default: $BRNRD_URL or https://brnrd.dev)")
    p.add_argument("--url", dest="url_option", default=None,
                   help="brnrd base URL (same as positional URL)")
    p.add_argument("--daemon-name", default=None,
                   help="name to register this daemon under (default: hostname)")
    p.add_argument(
        "--no-service",
        action="store_true",
        help="pair only; do not install or start the systemd/launchd service",
    )
    p.add_argument(
        "--defaults",
        action="store_true",
        help=(
            "skip the conversational setup interview on an uninitialized "
            "repo; write today's `brnrd init` defaults directly instead"
        ),
    )
    p.add_argument(
        "--local-memory",
        action="store_true",
        help=(
            "keep the account home and knowledge base only on this machine; "
            "by default connect creates or adopts private GitHub backups"
        ),
    )
    linger = p.add_mutually_exclusive_group()
    linger.add_argument(
        "--yes-linger",
        action="store_true",
        help="linux: enable systemd linger without prompting",
    )
    linger.add_argument(
        "--no-linger",
        action="store_true",
        help="linux: skip the linger prompt",
    )
    p.add_argument(
        "--pair",
        action="store_true",
        help=(
            "pair a fresh account even when this machine already has one; "
            "by default connect reuses the existing machine account and "
            "only adds this repo to it"
        ),
    )
    p.set_defaults(func=cmd_brnrd_connect)

    p = account_sub.add_parser(
        "disconnect",
        help="unlink this daemon (and the loom home, if any) from brnrd and revoke its token there")
    p.add_argument("--home", default=None,
                   help="also disconnect this loom home's gate (e.g. ~/brnrd); never implied")
    p.set_defaults(func=cmd_brnrd_disconnect)

    p = account_sub.add_parser(
        "relabel",
        help="follow a repo that changed address, carrying its memory with it")
    p.add_argument("old_label", metavar="<old>", help="current label, e.g. Gurio/brr")
    p.add_argument("new_label", metavar="<new>",
                   help="new label, e.g. hugimuni-labs/brnrd")
    p.add_argument("--dry-run", action="store_true",
                   help="print the moves without performing them")
    p.add_argument("--yes", action="store_true",
                   help="skip the confirmation prompt (required when not on a TTY)")
    p.set_defaults(func=cmd_account_relabel)

    p = account_sub.add_parser(
        "status", help="show the resolved home, its kind, and the repos under it")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_account_status)

    home_p = sub.add_parser("home", help="manage the resolved brnrd home")
    home_sub = home_p.add_subparsers(dest="home_command", required=True)
    p = home_sub.add_parser(
        "link",
        help="back up the agent's memory + knowledge base to private GitHub repos",
    )
    p.add_argument("--yes", action="store_true",
                   help="skip the confirmation prompt (required when not on a TTY)")
    p.add_argument("--owner", default=None,
                   help="GitHub owner/org for the backup repos (default: `gh api user` login)")
    p.add_argument("--dominion-name", default=None,
                   help="repo name for the memory backup (default: brnrd-home)")
    p.add_argument("--knowledge-name", default=None,
                   help="repo name for the knowledge backup (default: brnrd-knowledge)")
    p.add_argument("--ssh", action="store_true",
                   help="use SSH remotes explicitly (default: HTTPS through gh credentials)")
    p.set_defaults(func=cmd_home_link)

    p = home_sub.add_parser(
        "manifest",
        help="count what the resolved home actually holds — kb pages, "
             "warp items, topics, run records, surface pages, git state",
    )
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_home_manifest)

    p = home_sub.add_parser(
        "sweep-orphans",
        help="list (and, with --delete, remove) project homes holding "
             "nothing but default scaffold — #1193 rec 4",
    )
    p.add_argument("--delete", action="store_true",
                   help="actually remove the orphaned homes found (default: dry run, lists only)")
    p.add_argument("--yes", action="store_true",
                   help="skip the confirmation prompt (required with --delete when not on a TTY)")
    p.set_defaults(func=cmd_home_sweep_orphans)

    # Hidden per HIDDEN_COMMANDS: a one-time migration, not a daily verb.
    dominion_p = sub.add_parser("dominion")
    dominion_sub = dominion_p.add_subparsers(dest="dominion_command", required=True)
    p = dominion_sub.add_parser(
        "consolidate",
        help="move the per-repo dominions into one dominion at the home root, "
             "and knowledge/_cross-repo to knowledge/global (default: dry run)",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="print the plan and move nothing (the default)")
    p.add_argument("--apply", action="store_true",
                   help="git mv and commit in the home and knowledge repos")
    p.add_argument("--primary", default=None,
                   help="repo label whose dominion becomes the one dominion "
                        "(default: the account's default repo)")
    p.set_defaults(func=cmd_dominion_consolidate)
    p = dominion_sub.add_parser(
        "places",
        help="show (or, with --apply, repair) derived dominion place mounts",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="show the mount pass without changing files (the default)")
    p.add_argument("--apply", action="store_true",
                   help="create or repair derived place mounts")
    p.set_defaults(func=cmd_dominion_places)

    # Hidden per HIDDEN_COMMANDS above (help ceiling, not obscurity) — omit
    # `help=` here too, or it leaks into the listing despite the constant.
    config_p = sub.add_parser(
        "config", help="show and set the knobs — runner default, seat, spawn")
    # Bare `brnrd config` shows, for the same reason bare `brnrd runners`
    # lists: a person arriving at this noun is asking "what is set?", and
    # `show` is that question's answer and mutates nothing. The nouns with no
    # single obvious read — `gate`, `account`, `home`, `daemon` — keep
    # `required=True`, because inventing a default *there* would be the
    # opposite mistake.
    config_sub = config_p.add_subparsers(dest="config_command")
    config_p.set_defaults(func=cmd_config_show)

    p = config_sub.add_parser(
        "promote",
        help="move security-defining keys (runner_cmd, trust.*, docker.*, "
             "solitary.*, environment/env/default_env) and the runner "
             "profile catalog (.brr/runners.md) out of the repo-writable "
             ".brr/ into the daemon-owned home",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="print the plan; change nothing")
    p.add_argument("--force", action="store_true",
                   help="overwrite a security.config value that differs "
                        "from .brr/config's, instead of refusing")
    p.set_defaults(func=cmd_config_promote)

    p = config_sub.add_parser("show", help="show effective config values and their source files")
    p.set_defaults(func=cmd_config_show)

    p = config_sub.add_parser("set", help="set an account-level daemon knob")
    p.add_argument("key")
    p.add_argument("value")
    p.set_defaults(func=cmd_config_set)

    p = config_sub.add_parser("unset", help="remove an account-level daemon knob")
    p.add_argument("key")
    p.set_defaults(func=cmd_config_unset)

    # `up` / `down` are blessed shortcuts — the muscle-memory verbs every doc
    # uses — but they are *thin aliases*, not a second implementation. Before
    # #49 the top-level pair called `daemon.start`/`stop` directly and silently
    # skipped the installed service, so `brnrd up` and `brnrd daemon up` did
    # different things under the same name. Both spellings now build the same
    # parser and land on the same function.
    def _add_up(target, name: str = "up"):
        q = target.add_parser(name, help="start the daemon")
        q.add_argument("--foreground", action="store_true",
                       help="run the foreground daemon instead of the installed service")
        q.add_argument("--dev-reload", action="store_true", default=None,
                       help="developer: re-exec daemon when brnrd package files change")
        q.add_argument("--engine", choices=("1", "2"), default="1",
                       help="daemon engine (default: 1; 2 is the opt-in replacement)")
        q.set_defaults(func=cmd_daemon_up)
        return q

    def _add_down(target, name: str = "down"):
        q = target.add_parser(name, help="stop the daemon")
        q.set_defaults(func=cmd_daemon_down)
        return q

    _add_up(sub)
    _add_down(sub)

    daemon_p = sub.add_parser("daemon", help="daemon lifecycle")
    daemon_sub = daemon_p.add_subparsers(dest="daemon_command", required=True)

    _add_up(daemon_sub)
    _add_down(daemon_sub)

    p = daemon_sub.add_parser("status", help="show daemon status")
    p.set_defaults(func=cmd_daemon_status)

    p = daemon_sub.add_parser("install", help="install the native user service")
    p.add_argument("--no-start", action="store_true",
                   help="write the service file without starting it now")
    linger = p.add_mutually_exclusive_group()
    linger.add_argument("--yes-linger", action="store_true",
                        help="linux: enable systemd linger without prompting")
    linger.add_argument("--no-linger", action="store_true",
                        help="linux: skip the linger prompt")
    p.set_defaults(func=cmd_daemon_install)

    p = daemon_sub.add_parser("uninstall", help="remove the native user service")
    disable_linger = p.add_mutually_exclusive_group()
    disable_linger.add_argument("--yes-disable-linger", action="store_true",
                                help="linux: disable linger if brr enabled it earlier")
    disable_linger.add_argument("--no-disable-linger", action="store_true",
                                help="linux: leave linger enabled without prompting")
    p.set_defaults(func=cmd_daemon_uninstall)

    p = daemon_sub.add_parser("logs", help="tail daemon service logs")
    p.add_argument("-n", "--lines", type=int, default=80,
                   help="number of existing log lines to show first")
    p.add_argument("--no-follow", action="store_true",
                   help="print existing log lines and exit")
    p.set_defaults(func=cmd_daemon_logs)

    erg_p = sub.add_parser(
        "ergonomics", help="inspect locally captured agent-ergonomics records")
    erg_sub = erg_p.add_subparsers(dest="ergonomics_command", required=True)

    p = erg_sub.add_parser("summary", help="top issues with counts over a window")
    p.add_argument("--days", type=int, default=7,
                   help="window in days (default: 7)")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_ergonomics_summary)

    p = erg_sub.add_parser("list", help="raw records, newest last")
    p.add_argument("--issue", default=None, help="filter to one issue identifier")
    p.add_argument("--days", type=int, default=None, help="window in days")
    p.add_argument("--limit", type=int, default=50,
                   help="max records to show (default: 50)")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_ergonomics_list)

    p = erg_sub.add_parser("clear", help="delete locally stored records")
    p.add_argument("--before", default=None,
                   help="YYYY-MM-DD; delete days strictly before this (default: all)")
    p.set_defaults(func=cmd_ergonomics_clear)

    p = sub.add_parser(
        "docs", help="read bundled tool docs (omit topic to list)")
    p.add_argument("topic", nargs="?", default=None,
                   help="doc topic to print (e.g. portals, execution-map)")
    p.set_defaults(func=cmd_docs)

    # No `help=`: hidden commands stay off `--help` (pinned by
    # `test_hidden_commands_parse_but_are_not_listed`), which is the whole
    # point — this one is the resident's, and `daemon-substrate.md` points
    # it there directly.
    p = sub.add_parser("emotes")
    p.add_argument("query", nargs="*", help="a feeling, a handle, or words from a trigger")
    p.add_argument("--all", action="store_true", help="every face, not the top matches")
    p.add_argument("--telemetry", action="store_true", help="the daemon's derived set too")
    p.set_defaults(func=cmd_emotes)

    # Hidden per HIDDEN_COMMANDS, same reasoning as `emotes`: the boot-time
    # legend question design-the-live-loop.md §Round 2026-08-07 left open
    # ("render it once at boot… or purely on-demand") answered on the
    # cheap, pull-not-push side — a resident opaque on what a chip means
    # calls this instead of grepping `hooks.py` for `BAR_SEGMENTS`.
    p = sub.add_parser("legend")
    p.set_defaults(func=cmd_legend)

    # Hidden: an inspectable engineering artifact, not an everyday operator
    # verb. Bare renders all machines; ``check`` verifies it against source.
    p = sub.add_parser("states")
    p.add_argument("machine", nargs="?", choices=("seat", "strand", "await", "check"))
    p.set_defaults(func=cmd_states)

    # Hidden per HIDDEN_COMMANDS — the resident's front door onto the
    # `.relics.jsonl` produce manifest, the same "control file with a command
    # in front of it" shape as `.card` / `.keepalive`.
    relic_p = sub.add_parser("relic")
    relic_sub = relic_p.add_subparsers(dest="relic_command", required=True)

    p = relic_sub.add_parser(
        "issue", help="record an issue this run opened or closed")
    p.add_argument("number", help="issue number (686 or #686)")
    action_flags = p.add_mutually_exclusive_group()
    action_flags.add_argument(
        "--opened", dest="action", action="store_const", const="opened",
        help="this run filed the issue")
    action_flags.add_argument(
        "--closed", dest="action", action="store_const", const="closed",
        help="this run closed the issue")
    p.add_argument(
        "--repo", default=None, metavar="owner/name",
        help="the issue's project, when it is not this checkout's origin")
    p.set_defaults(func=cmd_relic_issue, action=None)

    # The second PR self-report front door (#317 follow-up): the ``.pr``
    # control holds exactly one PR per run, so a run that opens more than
    # one had no legal way to record the rest until now — this mirrors
    # `relic issue`'s shape onto the same `{"kind": "pr", "number": N}`
    # grammar `collect()` already parses (and, after the numberless-pr fix,
    # normalises from a bare ref/URL).
    p = relic_sub.add_parser(
        "pr", help="record a PR this run opened, beyond the `.pr` control")
    p.add_argument("number", help="PR number, #N, or a full forge URL")
    p.add_argument(
        "--repo", default=None, metavar="owner/name",
        help="the PR's project, when it is not this checkout's origin — "
             "inferred from a full URL's own owner/repo when omitted")
    p.add_argument(
        "--summary", default=None, metavar="TEXT",
        help="one line describing the PR")
    p.set_defaults(func=cmd_relic_pr)

    p = relic_sub.add_parser(
        "merge", help="record a merge this run performed remotely")
    p.add_argument(
        "ref", help="merged PR number, #N, full forge PR URL, or commit sha")
    p.add_argument(
        "--repo", default=None, metavar="owner/name",
        help="the merge's project, when it is not this checkout's origin — "
             "inferred from a full URL's own owner/repo when omitted")
    p.set_defaults(func=cmd_relic_merge)

    # The blueprint's front door — `.promises.jsonl`, the opposite tense of
    # the relics manifest (#1008). Its own top-level verb rather than a
    # `relic` subcommand: a promise is not produce, the two live in different
    # files for that reason, and the whole feature turns on writing a promise
    # being cheaper than breaking one.
    promise_p = sub.add_parser("promise")
    promise_p.add_argument(
        "what",
        help="what this run is promising to make: " + ", ".join(_PROMISABLE))
    promise_p.add_argument(
        "--count", type=int, default=1, metavar="N",
        help="how many (default 1)")
    promise_p.add_argument(
        "--ref", default=None, metavar="LABEL",
        help="what to call it when the boundary says it is still owed "
             "(e.g. --ref 'the rollout split'). A label, never a key: "
             "matching is on count, so shipping the same work under another "
             "name still keeps the promise")
    promise_p.add_argument(
        "--release", action="store_true",
        help="release --count units of this kind (default 1), not the "
             "whole row — a kind promised 4 times and released once is "
             "still owed 3; requires --why")
    promise_p.add_argument(
        "--why", default=None, metavar="REASON",
        help="why these units are being withdrawn (required with "
             "--release; rides the row for the units this call releases, "
             "not a statement about every promise of this kind)")
    promise_p.set_defaults(func=cmd_promise)

    # The action ledger's front door — `.actions.jsonl`, the world-facing
    # acts a seam cannot see (design-the-action-ledger.md §The one verb).
    # Hidden like `promise`: a live-wake verb. `observed` is deliberately not
    # offered — it is the daemon's alone.
    act_p = sub.add_parser("act")
    act_p.set_defaults(func=cmd_act, act_command=None)
    act_sub = act_p.add_subparsers(dest="act_command")
    p = act_sub.add_parser("attempt")
    p.add_argument("act", help='"<verb> <target>" — written BEFORE the act')
    p.add_argument("--why", default="", metavar="TEXT")
    p.add_argument("--idempotent", action="store_true",
                   help="re-firing the act is harmless")
    p.add_argument("--after", action="append", default=[], metavar="ID",
                   help="an act this one follows (repeatable)")
    p.set_defaults(func=cmd_act)
    p = act_sub.add_parser("confirm")
    p.add_argument("id")
    p.add_argument("--evidence", required=True, metavar="URL|SHA|PATH")
    p.set_defaults(func=cmd_act)
    p = act_sub.add_parser("fail")
    p.add_argument("id")
    p.add_argument("--why", required=True, metavar="TEXT")
    p.set_defaults(func=cmd_act)

    # The mood seam's front door: collapses the lookup-then-write round trip
    # `brnrd emotes <query>` then a hand-written `.mood` used to leave to the
    # resident. Hidden per HIDDEN_COMMANDS, same reasoning as `emotes` and
    # `relic` — it is the resident's, and `daemon-substrate.md` names the
    # spelling directly.
    mood_p = sub.add_parser("mood")
    mood_p.add_argument(
        "feeling",
        help="a feeling, or a handle (`brnrd emotes <query>` finds one)")
    mood_p.add_argument(
        "narration", nargs="*",
        help="optional narration lines, written after the resolved handle")
    mood_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="the run's outbox dir, when the environment does not name one "
             "(BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    mood_p.set_defaults(func=cmd_mood)

    p = relic_sub.add_parser(
        "item", help="record the warp item this run ignited from")
    p.add_argument(
        "address",
        help="item id (the file's basename in surface/warp/, e.g. w-42)")
    p.set_defaults(func=cmd_relic_item)

    # The remaining three fronts onto `_PROMISABLE`'s hand-attested half
    # (#1060): `comment`/`message`/`file` were promisable and rendered fine
    # (`relics.label`) but had no subcommand at all — only a hand-written
    # `.relics.jsonl` line could keep a promise of one of these kinds, and
    # the CLI never said that was the escape hatch. Same shape as
    # `issue`/`item`: one positional for the field the grammar already
    # reads, the same outside-a-run and failed-append refusals.
    p = relic_sub.add_parser(
        "comment", help="record a comment this run left on an issue, PR, or thread")
    p.add_argument(
        "on",
        help="what the comment was on, e.g. 'issue #903 — stale-open sweep'")
    p.set_defaults(func=cmd_relic_comment)

    p = relic_sub.add_parser(
        "message",
        help="record an outbound message this run sent, outside its own reply")
    p.add_argument("note", help="what the message said or was about")
    p.add_argument(
        "--channel", default=None, metavar="NAME",
        help="where it went, e.g. telegram, slack")
    p.set_defaults(func=cmd_relic_message)

    p = relic_sub.add_parser(
        "file", help="record a file this run produced, outside a commit")
    p.add_argument("path", help="the file's path")
    p.set_defaults(func=cmd_relic_file)

    # The warp item space (2026-08-11): `brnrd item` are the maintenance
    # verbs over `surface/warp/` — writes are verbs, not prose, so a weak
    # core can only be asked to do what the system can check it did
    # (design-decision-surface.md §Maintenance contract).
    # `item` is hidden for the same reason as `relic`: it is the resident's
    # maintenance verb over the account's warp (`surface/warp/`), pointed at
    # from the wake's own warp-index block, not an operator's daily noun.
    # `asks` (design-the-ask.md §Build cut, step 1): the LRU list of the
    # warp's open items, read-only. Hidden like `item` — the resident's
    # verb over the account's warp, until the console draws the same rows.
    # A loom home (--home or BRNRD_HOME) reads the loom's four buckets instead.
    asks_p = sub.add_parser("asks")
    asks_p.add_argument("--json", action="store_true", help="rows as a JSON list")
    asks_p.add_argument(
        "--all", action="store_true", help="include done/retired items")
    asks_p.add_argument("--home", help="a loom home: the loom's asks over every thread")
    asks_p.add_argument("--room", help=argparse.SUPPRESS)
    asks_p.add_argument("--thread", help="with a loom home, one thread's asks")
    asks_p.add_argument("--calibrate", action="store_true",
                        help="with a loom home, per ask kind: asks, answered, took-rec, lapsed, age at answer")
    asks_p.add_argument("--days", type=float, default=30, help="the window --calibrate reads")
    asks_p.set_defaults(func=cmd_asks)
    item_p = sub.add_parser("item")
    item_sub = item_p.add_subparsers(dest="item_cmd", required=True)
    p = item_sub.add_parser("list", help="the open-items index (--all for everything)")
    p.add_argument("--all", action="store_true", help="include done/retired items")
    p.set_defaults(func=cmd_item_list)
    p = item_sub.add_parser("new", help="mint a new item file, id allocated")
    p.add_argument("headline", help="the item's one-line headline")
    p.add_argument(
        "--type", required=True,
        choices=("decision", "preparation", "action", "goal"),
        dest="item_type")
    p.add_argument("--topics", default=None, help="topic ids, space-separated")
    p.add_argument("--needs", default=None, help="blocking item ids, space-separated")
    p.add_argument(
        "--advances", default=None,
        help="goal ids this item advances, space-separated (legal on any "
        "type, including a goal itself for sub-goals)")
    p.add_argument(
        "--metric", default=None, help="goal-only: the number this goal moves")
    p.add_argument(
        "--target", default=None, help="goal-only: the finish line")
    p.add_argument(
        "--horizon", default=None, help="goal-only: the timeframe")
    p.add_argument("--prompt", default=None, help="the dispatch mandate, one line")
    p.add_argument("--refs", default=None, help="refs row, `·`-separated")
    p.add_argument(
        "--sign", default=None, metavar="SLUG",
        help="a callsign short enough to say in chat (`accept <sign>`); "
             "must be unique across the warp — refused against a sign "
             "already in use, nothing written")
    p.add_argument("--body", default=None, help="free markdown body")
    p.set_defaults(func=cmd_item_new)
    p = item_sub.add_parser("done", help="stamp an item's completion receipt")
    p.add_argument("id", help="item id, or a unique fragment of its headline")
    p.add_argument("--run", default=None, help="run id for the receipt "
                   "(default: this run, via BRR_RUN_ID)")
    p.set_defaults(func=cmd_item_done)
    p = item_sub.add_parser("retire", help="retire an item without completing it")
    p.add_argument("id", help="item id, or a unique fragment of its headline")
    p.add_argument("--why", default=None, help="one line on why")
    p.set_defaults(func=cmd_item_retire)
    p = item_sub.add_parser(
        "stamp",
        help="hash the item's prose body and write body-version: to frontmatter "
             "(run after updating State/Next to silence the staleness notice)",
    )
    p.add_argument("id", help="item id, or a unique fragment of its headline")
    p.set_defaults(func=cmd_item_stamp)
    p = item_sub.add_parser(
        "says",
        help="keep every stamped say's message at home (surface/warp/says/), "
             "copied from the local conversation stores; ids-only index for the mirror",
    )
    p.set_defaults(func=cmd_item_says)

    # `brnrd goal` (design-goal-oriented-engineering.md §"a metrics block in
    # the wake"): the readings store's maintenance verbs, mirroring `item`'s
    # shape — same `_item_context`/id-resolution helpers, same read/refuse
    # style. Hidden for the same reason as `item`: the resident's own
    # measuring hand, recorded on its own schedule (collectors are explicitly
    # out of scope — this CLI is the one grammar both a human and a resident
    # write through).
    goal_p = sub.add_parser("goal")
    goal_sub = goal_p.add_subparsers(dest="goal_cmd", required=True)
    p = goal_sub.add_parser("record", help="append a reading + echo the latest")
    p.add_argument("id", help="goal id, or a unique fragment of its headline")
    p.add_argument("key", help="the metric key this sample is for")
    p.add_argument("value", type=float, help="the sample's numeric value")
    p.add_argument("--source", default=None, help="where the number came from")
    p.add_argument(
        "--basis", default=None,
        help="the measurement population this sample belongs to (e.g. "
        "'window5' vs 'lifetime') — two same-key readings only get a Δ "
        "when their basis matches; unset falls back to --source")
    p.add_argument("--note", default=None, help="optional free-text note")
    p.set_defaults(func=cmd_goal_record)
    p = goal_sub.add_parser(
        "withdraw", help="withdraw one reading by timestamp, preserving the audit trail")
    p.add_argument("id", help="goal id, or a unique fragment of its headline")
    p.add_argument("key", help="the metric key of the sample to withdraw")
    p.add_argument("timestamp", help="the exact timestamp printed when the sample was recorded")
    p.add_argument(
        "--why", required=True, metavar="REASON",
        help="why this reading is being withdrawn (required; rides the tombstone row)")
    p.set_defaults(func=cmd_goal_withdraw)
    p = goal_sub.add_parser(
        "show", help="metric/target/horizon header, then latest reading per key")
    p.add_argument("id", help="goal id, or a unique fragment of its headline")
    p.set_defaults(func=cmd_goal_show)

    # The public queue (`envoys.py`): mail that arrived at envoy standing —
    # it can never ignite a run; a sweep on the resident's own clock closes
    # each item `answered` / `noted` / `dropped`.
    # Hidden per HIDDEN_COMMANDS (same reasoning as `item`/`goal`: the
    # resident's own verbs, pointed at from the wake and the sweep contract,
    # not an operator's daily noun — the dashboard drawer is the operator
    # read surface). No `help=` on the top-level parsers, so they stay off
    # `--help` (see the comment on `do` below).
    queue_p = sub.add_parser("queue")
    queue_sub = queue_p.add_subparsers(dest="queue_cmd")
    p = queue_sub.add_parser("list", help="queue items, oldest first (default verb)")
    p.add_argument("--status", default=None, help="filter: arrived/answered/noted/dropped")
    p.set_defaults(func=cmd_queue_list)
    p = queue_sub.add_parser("show", help="one item, whole")
    p.add_argument("id", help="queue item id")
    p.set_defaults(func=cmd_queue_show)
    p = queue_sub.add_parser(
        "record", help="file one arrived item (sweep scripts' write verb)")
    p.add_argument("--channel", required=True, help="medium it arrived on (x, github, ...)")
    p.add_argument("--body", default=None, help="the item's text")
    p.add_argument("--body-file", default=None, help="read the text from a file (- for stdin)")
    p.add_argument(
        "--meta", action="append", default=[], metavar="KEY=VALUE",
        help="context fields (author=..., ref=..., envoy=...), repeatable")
    p.set_defaults(func=cmd_queue_record)
    p = queue_sub.add_parser("close", help="close one item with a verb")
    p.add_argument("id", help="queue item id")
    p.add_argument(
        "--as", required=True, dest="verb", choices=("answered", "noted", "dropped"),
        help="the close verb")
    p.add_argument("--why", default=None, help="one line on why (required for dropped)")
    p.set_defaults(func=cmd_queue_close)
    queue_p.set_defaults(func=cmd_queue_list, status=None)

    envoy_p = sub.add_parser("envoy")
    envoy_sub = envoy_p.add_subparsers(dest="envoy_cmd")
    p = envoy_sub.add_parser("list", help="registry rows (default verb)")
    p.set_defaults(func=cmd_envoy_list)
    envoy_p.set_defaults(func=cmd_envoy_list)

    # Hidden per HIDDEN_COMMANDS — porcelain over the outbox verb grammar
    # (`docs/portals.md`), meant for the resident's own shell inside a live
    # wake, not an operator's terminal. `-- <command> [args...]` is split out
    # of argv before this parser ever sees it (see `main`), so it never
    # appears as an argparse-level option here.
    # No `help=`: hidden commands stay off `--help` (see the comment on
    # `emotes` above) — passing one is exactly what made `do` show up in
    # `_choices_actions` and fail `test_hidden_commands_parse_but_are_not_listed`.
    do_p = sub.add_parser("do")
    do_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to act on (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    do_p.add_argument(
        "--timeout", type=float, default=None, metavar="SECONDS",
        help="how long to wait for a staged directive to drain "
             "(default 30s)")
    do_p.add_argument(
        "--mood", default=None, metavar="WORD",
        help="resolve a word (or a pre-rework handle) through the twelve-"
             "word emotes vocabulary and write .mood; an unresolved word "
             "is refused with the list, never silently guessed")
    do_p.add_argument(
        "--mood-note", default=None, metavar="TEXT",
        help="narration after the resolved mood word (only with --mood)")
    do_p.add_argument(
        "--strict", action="store_true",
        help="accepted for backward compatibility; refusing an unresolved "
             "--mood is now the only behaviour, strict or not")
    do_p.add_argument(
        "--link", default=None, metavar="INTENT",
        help="open a priced decision link: what you are about to do. Closes "
             "whichever link was open (a chain does not nest). Pair with "
             "--why, and --boundary/--link-item where they apply")
    do_p.add_argument(
        "--why", default=None, metavar="TEXT",
        help="one line: why this decision is worth its cost (only with "
             "--link). Required — the line is the point of the verb")
    do_p.add_argument(
        "--cut-at", dest="cut_at", default=None, metavar="TOKENS",
        help="the ceiling you are committing to for this link (integer, or "
             "120k/2m — `allowance:` grammar). Nothing halts at it: passing it "
             "makes the link project a handoff into .cut/, named in the "
             "output. A ceiling that stopped a run would be set high by "
             "everyone; one that only reported would be inert")
    do_p.add_argument(
        "--link-item", default=None, metavar="ITEM-ID",
        help="bind this link to a warp item that exists, so the item "
             "accumulates its own cost across runs. Optional on purpose — a "
             "link with no item renders ∅, and a run of those is course "
             "drift measured rather than inferred. Refused against an "
             "unknown id, nothing written")
    do_p.add_argument(
        "--link-close", action="store_true",
        help="close the open link without opening another; closing nothing "
             "is not an error")
    do_p.add_argument(
        "--link-note", default=None, metavar="TEXT",
        help="a closing line on the link (with --link-close)")
    do_p.add_argument(
        "--cut", dest="cut_rest", nargs="?", const="", default=None,
        metavar="WHAT-REMAINS",
        help="write the link's handoff into .cut/ on close, with what "
             "remains — the one thing no record can supply. Automatic when "
             "the ceiling was passed; the text stays yours either way")
    do_p.add_argument(
        "--note", dest="note", action="append", default=None,
        metavar="EVENT-ID",
        help="retire a pending event deliberately, no message goes out "
             "(repeatable)")
    do_p.add_argument(
        "--reply", dest="reply", action=_OrderedAppend, default=None,
        metavar="EVENT-ID",
        help="reply to a pending event; pair with --body-file/--body "
             "(repeatable)")
    do_p.add_argument(
        "--gate", dest="gate", action=_OrderedAppend, default=None,
        metavar="NAME",
        help="send to a destination with no waiting event; pair with "
             "--body-file (repeatable)")
    do_p.add_argument(
        "--to-thread", dest="to_thread", action=_OrderedAppend, default=None,
        metavar="CONVERSATION-KEY",
        help="send to a known account user's thread; pair with --body-file "
             "(repeatable)")
    do_p.add_argument(
        "--item", dest="item", action=_OrderedAppend, default=None,
        metavar="ITEM-ID",
        help="bind the immediately preceding --reply to a warp item that "
             "exists (`brnrd item list`); repeatable — one reply may "
             "answer several items. Refused (nothing staged) against an "
             "unknown id or with no preceding --reply. Records the join "
             "in .asks.jsonl once that reply's own drain verdict is "
             "accepted")
    do_p.add_argument(
        "--new-item", dest="new_item", action=_OrderedAppend, default=None,
        metavar="HEADLINE",
        help="mint a new warp item for an ask the immediately preceding "
             "--reply answers, and bind the reply to it — the ask heard in "
             "this event is new, not a say on an existing one (repeatable; "
             "several distinct asks in one event mint several items). "
             "Minted only once that reply's own drain verdict is accepted, "
             "so a refused reply leaves no item for a message nobody got; "
             "`refs:`/`says:` carry the event id. Type: --new-item-type "
             "(default action)")
    do_p.add_argument(
        "--new-item-type", dest="new_item_type", default="action",
        choices=("decision", "preparation", "action"),
        help="the type every --new-item in this call mints (default action)")
    do_p.add_argument(
        "--no-ask", dest="no_ask", default=None, metavar="WHY",
        help="with --reply, when the account has a warp: this call's "
             "reply(ies) extract no ask — the deliberate zero, recorded "
             "with its reason in .asks.jsonl. Never a default: a reply "
             "with neither --item/--new-item nor --no-ask is refused")
    do_p.add_argument(
        "--part", dest="part", action=_OrderedAppend, default=None,
        metavar="TEXT",
        help="a quoted excerpt of the reply binding the immediately "
             "preceding --item to that specific part of it; repeatable "
             "per --item (several --part after one --item write several "
             "excerpt rows for it). Refused (nothing staged) with no "
             "preceding --item. Rides the same .asks.jsonl row as `part`; "
             "the asks reader surfaces it as that say's `excerpt`")
    do_p.add_argument(
        "--body-file", dest="body_file", action=_OrderedAppend, default=None,
        metavar="FILE",
        help="body for the immediately preceding --reply, --gate or --to-thread")
    do_p.add_argument(
        "--body", dest="body", action=_OrderedAppend, default=None,
        metavar="TEXT",
        help="inline body for the immediately preceding --reply "
             "(--gate takes --body-file only)")
    do_p.add_argument(
        "--card", default=None, metavar="FILE",
        help="overwrite .card with this file's contents")
    # The reply-debt contract (evt-1787161641746642000-s0vo, 2026-08-19):
    # every call that carries a --reply must own exactly one of these — the
    # explicit debt or the explicit zero. A mutually exclusive group refuses
    # both at once with argparse's own error, before this file's code ever
    # runs; the "neither given" refusal (only relevant when --reply is also
    # present) is cmd_do's own, since argparse has no concept of "required
    # only when a *different* flag repeats." One decision per call, not one
    # per --reply — see cmd_do's docstring for why multiple replies still
    # share a single promise/follow-up choice.
    promise_group = do_p.add_mutually_exclusive_group()
    promise_group.add_argument(
        "--promise", default=None, metavar="WHAT",
        help="with --reply: what this call's reply(ies) put the run on the "
             "hook for, same vocabulary as `brnrd promise`: "
             + ", ".join(_PROMISABLE) + ". Appends the same row `brnrd "
             "promise` would, only once the reply's own drain verdict "
             "comes back ✓")
    promise_group.add_argument(
        "--no-follow-up", dest="no_follow_up", action="store_true",
        help="the correspondent's event carries no follow-up to derive: "
             "nothing owed beyond this reply")
    promise_group.add_argument(
        "--no-promise", dest="no_follow_up", action=_DeprecatedNoPromise,
        nargs=0, help=argparse.SUPPRESS)
    do_p.add_argument(
        "--promise-count", type=int, default=1, metavar="N",
        help="how many, with --promise (default 1)")
    do_p.set_defaults(func=cmd_do)

    # Hidden per HIDDEN_COMMANDS, same reason as `do`: a resident's own verb
    # inside a live wake, not an operator's terminal. The whole surface is
    # `brnrd await` with nothing after it — every flag below is optional, and
    # omitting all of them is the shape the prose teaches (#959, #1187).
    await_p = sub.add_parser("await")
    await_p.add_argument(
        "--timeout", default=None, metavar="DURATION",
        help="ceiling on the wait (30m, 1h30m, or seconds); default: this "
             "run's own remaining budget, or no ceiling at all when no "
             "budget is configured — the seat stays open until the next "
             "reply")
    await_p.add_argument(
        "--file", default=None, metavar="PATH",
        help="also resolve when this path appears — an extra trigger for "
             "what the daemon cannot see; never narrows the wait")
    await_p.add_argument(
        "--ceiling", default=None, metavar="DURATION",
        help="how long this one call may hold its lease before returning "
             "`pending` (30m, 2h, or seconds; at most 6h); default 50m — "
             "under the prompt cache's 1h TTL — or the run's remaining "
             "budget when shorter. The wait itself stands past it")
    await_p.add_argument(
        "--json", action="store_true", help="emit the outcome as JSON")
    await_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to act on (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    await_p.set_defaults(func=cmd_await)

    # Not hidden: an operator-facing pair, read by a person watching a run's
    # `.card` show `paused: … · brnrd resume | brnrd drop` (pause-not-kill,
    # #see hooks._read_paused) and deciding what to do about a live tool
    # call the daemon SIGSTOPped for a correspondent message. No daemon
    # round-trip — `.paused.json` already names the real OS pid, and
    # `src/brr/pause.py`'s signal primitives are shared with the daemon.
    resume_p = sub.add_parser(
        "resume", help="resume a paused live tool child (SIGCONT)")
    resume_p.add_argument(
        "pid", nargs="?", type=int, default=None,
        help="resume only this pid (default: every paused pid)")
    resume_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to act on (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    resume_p.set_defaults(func=cmd_resume)

    drop_p = sub.add_parser(
        "drop",
        help="give up on a paused live tool child: SIGCONT, SIGTERM, "
             "then SIGKILL any survivor after 5s")
    drop_p.add_argument(
        "pid", nargs="?", type=int, default=None,
        help="drop only this pid (default: every paused pid)")
    drop_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to act on (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    drop_p.set_defaults(func=cmd_drop)

    # Hidden per HIDDEN_COMMANDS, same shape as `do`/`await`: the resident's
    # own front door onto the bolt (design-the-bolt.md), not an operator's
    # terminal. Positional FILE is the resident-authored declaration —
    # frontmatter (`asks:`/`produce:`/`owed:`/...) plus a woven body.
    cut_p = sub.add_parser("cut")
    cut_p.add_argument(
        "file", metavar="FILE",
        help="the declaration to stage: frontmatter + woven body")
    cut_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to act on (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    cut_p.add_argument(
        "--timeout", type=float, default=None, metavar="SECONDS",
        help="how long to wait for the daemon's verdict (default 30s)")
    cut_p.set_defaults(func=cmd_cut)

    # Hidden per HIDDEN_COMMANDS, same family as `do`/`await`/`cut`: the
    # seat reading its own instruments as data (move 5 of the daemon
    # rewrite). Read-only — it stages nothing and waits on nothing.
    hud_p = sub.add_parser("hud")
    hud_mode = hud_p.add_mutually_exclusive_group()
    hud_mode.add_argument(
        "--json", action="store_true",
        help="print the run's HUD as JSON — portal-state.json read through the "
             "schema (an older portal's missing keys print as null)")
    hud_mode.add_argument(
        "--produce", action="store_true",
        help="print what the frame attests as produce: the loom's four kinds, "
             "the last refs, and the relic counts")
    hud_mode.add_argument(
        "--card", action="store_true",
        help="print the card's two halves: the weaver's (every heading but "
             "## Said / ## Ledger) as the file holds it, and the frame's as it "
             "would write them now — read-only, for comparing against .card")
    hud_mode.add_argument(
        "--topic", default=None, metavar="SLUG",
        help="print a topic's index — the acts assigned to it (and its "
             "aliases), oldest first; the rendering `topic: show` writes to the bench")
    hud_p.add_argument(
        "--since", default=None, metavar="SPAN",
        help="with --topic: only acts newer than SPAN (e.g. 2h, 3d)")
    hud_p.add_argument(
        "--kinds", default=None, metavar="LIST",
        help="with --topic: the acts to show, comma-separated — messages, strands, "
             "bolts, folds, produce, events (default: messages, produce)")
    hud_p.add_argument(
        "--depth", default=None, metavar="heads|cut|whole",
        help="with --topic: how much of each message (and inbound event) renders — "
             "its first line, its first and last paragraphs, or all of it (default: whole)")
    hud_p.add_argument(
        "--outbox", default=None, metavar="DIR",
        help="outbox dir to read (default: this run's own, via "
             "BRR_OUTBOX_DIR / BRR_PORTAL_STATE)")
    hud_p.set_defaults(func=cmd_hud)


    p = sub.add_parser("kb", help="search home/repo knowledge; omit query to print graph shape")
    p.add_argument("query", nargs="?", default=None,
                   help="search term, 'mount', or 'migrate'")
    p.add_argument("repo_path", nargs="?", help="source checkout for kb migrate")
    p.add_argument("--apply", action="store_true",
                   help="apply kb mount or migrate (dry-run by default)")
    p.add_argument("--limit", type=int, default=20,
                   help="maximum matching lines to print")
    p.set_defaults(func=cmd_kb)

    # Hidden, like `relic` / `promise` / `mood`, and for the same reason:
    # it is the *resident's* front door onto its own note surfaces, not the
    # operator's. `daemon-substrate.md` and `brnrd docs portals` point a
    # resident at the spelling. The public list is also at its 19-verb
    # ceiling, and this verb has not earned a slot off another one.
    p = sub.add_parser("notes")
    p.add_argument(
        "surface", nargs="?", default=None,
        help="a surface key (see `brnrd notes`) for its grammar, readers and "
             "findings; or `check` to run the checks with full detail")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.set_defaults(func=cmd_notes)

    portal_p = sub.add_parser("portal", help="inspect daemon portal state")
    portal_sub = portal_p.add_subparsers(dest="portal_command", required=True)

    p = portal_sub.add_parser(
        "state", help="show the live daemon-state portal for a running wake")
    p.add_argument("--json", action="store_true",
                   help="emit raw portal JSON")
    p.add_argument("--path", default=None,
                   help="read this portal-state.json path instead of auto-detecting")
    p.set_defaults(func=cmd_portal_state)

    p = portal_sub.add_parser(
        "facets",
        help="list the boundary facet catalogue — what the implemented facets "
             "are, and (inside a wake) which are populated right now")
    p.add_argument("--json", action="store_true",
                   help="emit the facet catalogue as JSON")
    p.add_argument("--path", default=None,
                   help="read this portal-state.json path for live status")
    p.set_defaults(func=cmd_portal_facets)

    # Machine-facing endpoints: called by the runner's native lifecycle hooks
    # and by Claude's TUI footer, never typed. They stay parseable and keep
    # their docstrings; they just don't spend a line of the operator's --help.
    p = sub.add_parser("hook")
    p.add_argument(
        "phase",
        help="abstract phase: post-tool | stop | session-start | pre-tool",
    )
    p.set_defaults(func=cmd_hook)

    p = sub.add_parser("statusline")
    p.set_defaults(func=cmd_statusline)

    agent_p = sub.add_parser(
        "agent", help="resident-agent helpers (wake-context, dominion)")
    agent_sub = agent_p.add_subparsers(dest="agent_command", required=True)

    p = agent_sub.add_parser(
        "inject",
        help="print the full wake-context a daemon task receives — dominion "
             "digest + pitfalls + recent kb/log + mode-toggle blocks "
             "(diffense, introspection) when their config toggles are on")
    p.add_argument(
        "--task", default=None,
        help="task text to match pitfalls against (a pitfall's triggers key "
             "off how a request is phrased)")
    p.set_defaults(func=cmd_agent_inject)

    runners_p = sub.add_parser(
        "runners", help="inspect configured Shell/Core runner profiles")
    # Bare `brnrd runners` lists, rather than raising an argparse error
    # (measured 2026-09-10, the maintainer's own terminal). Every subcommand
    # under this noun is a read, so there is one obvious answer to "runners,
    # then?" and erroring instead of giving it is a papercut with no upside.
    # Mutating nouns keep `required=True` deliberately — there is no safe
    # default for `brnrd gate` or `brnrd account`, and guessing one there
    # would be the opposite mistake.
    runners_sub = runners_p.add_subparsers(dest="runners_command")
    runners_p.set_defaults(func=cmd_runners_list, json=False, all=False)

    p = runners_sub.add_parser("_vibe", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_vibe_runner)

    p = runners_sub.add_parser("_grok", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_grok_runner)

    p = runners_sub.add_parser(
        "list",
        help="list runner profiles from the unified catalog projection")
    p.add_argument("--json", action="store_true",
                   help="emit machine-readable JSON instead of text")
    p.add_argument("--all", action="store_true",
                   help="include profiles whose Shell is not on PATH (shown by default with ✗)")
    p.set_defaults(func=cmd_runners_list)

    p = runners_sub.add_parser(
        "doctor",
        help="check runner catalog health: stale cores, missing shells, auth issues")
    p.set_defaults(func=cmd_runners_doctor)

    # Resident-facing introspection: the boot text tells a wake the spelling
    # (`brnrd prompts show`), so it needs no discovery slot in the operator's
    # verb list. Hidden, not retired — the surface is load-bearing.
    prompts_p = sub.add_parser("prompts")
    prompts_sub = prompts_p.add_subparsers(dest="prompts_command", required=True)

    p = prompts_sub.add_parser(
        "show",
        help="print the boot source manifest — every block considered for a "
             "wake, with owner, authority, freshness, and location. "
             "Deterministic and network-free.")
    p.add_argument(
        "--json", action="store_true",
        help="emit machine-readable JSON instead of human-readable text")
    p.add_argument(
        "--runner", default=None,
        help="runner profile to score for (e.g. claude-sonnet, codex) — also "
             "resolves that Shell's real hook capability")
    p.set_defaults(func=cmd_prompts_show)

    p = prompts_sub.add_parser(
        "transcript",
        help="materialize the wake as a resumable session — the boot as "
             "evidence of having oriented, instead of prose telling you to. "
             "Prints the exact command to resume it.")
    p.add_argument(
        "--runner", default=None,
        help="runner profile to build for (e.g. claude-haiku) — the floor is "
             "the instrument for boot work, so name a weak core deliberately. "
             "Only claude-Shell profiles have a mount; codex is refused, loudly")
    p.add_argument(
        "--write", action="store_true",
        help="write the session file where the Shell looks for it")
    p.set_defaults(func=cmd_prompts_transcript)

    p = prompts_sub.add_parser(
        "wake",
        help="print a past run's context as the runner received it — the boot "
             "prompt plus every hook boundary injection after it, in order. "
             "Defaults to the most recent run.")
    p.add_argument(
        "run_id", nargs="?", default=None,
        help="run id (default: the most recent run directory)")
    p.add_argument(
        "--boundaries", type=int, default=None,
        help="show only the first N boundaries (default: all)")
    p.add_argument(
        "--no-boot", action="store_true",
        help="skip the boot prompt and print only the boundaries")
    p.set_defaults(func=cmd_prompts_wake)

    p = prompts_sub.add_parser(
        "replay",
        help="rebuild a captured run's prompt under modified prompt files "
             "and report which blocks would have changed — w-56 rung 1. "
             "Substitutes only file-backed blocks (run.md, weave.md, "
             "register.md, daemon-substrate.md, identity-core.md, "
             "diffense.md, introspection.md, the portals.md verb-grammar "
             "extract); every other byte of the captured wake is held "
             "identical. On a boot.mount run, reconstitutes the full "
             "assembly from prompt.md plus its prompt-mounted.json sidecar "
             "before substituting (#1753). Refuses rather than guessing "
             "when the captured run's block layout cannot be verified — "
             "including a mounted run captured before the sidecar existed.")
    p.add_argument("run_id", help="run id to replay (must have a captured prompt.md + boot-score.json)")
    p.add_argument(
        "--prompts", required=True, metavar="DIR",
        help="directory of replacement prompt files, named like the "
             "bundled originals (weave.md, daemon-substrate.md, ...)")
    p.add_argument(
        "--block", action="append", default=None, metavar="BLOCK_KEY",
        help="restrict substitution to this block_key (repeatable); every "
             "other file-backed block still reports as unchanged")
    p.add_argument(
        "--json", action="store_true",
        help="emit machine-readable JSON instead of a human diff")
    p.set_defaults(func=cmd_prompts_replay)

    bench_p = sub.add_parser(
        "bench",
        help="probe daemon/runner seams with a scripted lesser-light run")
    bench_sub = bench_p.add_subparsers(dest="bench_command", required=True)

    p = bench_sub.add_parser("scenarios", help="list bench scenarios")
    p.set_defaults(func=cmd_bench_scenarios)

    p = bench_sub.add_parser(
        "run",
        help="run one scenario in a sandbox (spends real runner quota)")
    p.add_argument("--scenario", default="simple-ask",
                   help="scenario name (see `brnrd bench scenarios`)")
    p.add_argument("--shell", default="claude-haiku",
                   help="runner profile to pin in the sandbox")
    p.add_argument("--root", default=None,
                   help="sandbox root directory (default: ~/.cache/brr/bench/<stamp>)")
    p.add_argument("--timeout", type=int, default=None,
                   help="override the scenario timeout in seconds")
    p.add_argument("--config", action="append", default=[], metavar="KEY=VALUE",
                   help="extra .brr/config line for the sandbox (repeatable) — "
                        "this is how an A/B arm is expressed, e.g. "
                        "--config boot.mount=true")
    p.set_defaults(func=cmd_bench_run)

    p = bench_sub.add_parser(
        "boot",
        help="score a real ad-hoc run of THIS repo against a scripted "
             "scenario, per (runner x prompts-dir) pair (spends real "
             "runner quota)")
    p.add_argument("--runner", action="append", required=True, dest="runners",
                   metavar="PROFILE",
                   help="runner profile to dispatch, e.g. claude-haiku (repeatable)")
    p.add_argument("--prompts", action="append", required=True, dest="prompts_dirs",
                   metavar="DIR",
                   help="a prompts directory staged as .brr/prompts/ for the "
                        "dispatched run (repeatable)")
    p.add_argument("--scenario", required=True, metavar="FILE",
                   help="path to a YAML boot scenario (see bench/scenarios/)")
    p.add_argument("--out", required=True, metavar="DIR",
                   help="output directory for per-pair row JSON + summary.md")
    p.add_argument("--timeout", type=int, default=900,
                   help="hard per-run timeout in seconds (default 900)")
    p.set_defaults(func=cmd_bench_boot)

    p = sub.add_parser(
        "completions",
        help="print a shell completion script (bash, zsh, fish)")
    p.add_argument("shell", choices=("bash", "zsh", "fish"),
                   help="shell to generate completions for")
    p.set_defaults(func=cmd_completions)

    from .loom.runtime.verbs_wishes import add_wishes_parsers
    add_wishes_parsers(sub)
    from .loom.runtime.verbs_threads import add_threads_parser
    add_threads_parser(sub)
    from .loom.runtime.verbs_asks import add_graph_parser
    add_graph_parser(sub)
    from .loom.runtime.publish import add_publish_parser
    add_publish_parser(sub)

    # Retired top-level spellings — parsed only to fail with a pointer.
    for retired, replacement in RETIRED_COMMANDS.items():
        p = sub.add_parser(retired, add_help=False)
        p.add_argument("rest", nargs=argparse.REMAINDER)
        p.set_defaults(func=_retired_command(retired, replacement))

    return parser


def _retired_command(name: str, replacement: str):
    def _fail(args):
        del args
        import sys

        print(
            f"brnrd: `{name}` moved — use `{replacement}`",
            file=sys.stderr,
        )
        raise SystemExit(2)

    return _fail


def _drop_inherited_git_pin() -> None:
    """Drop ``GIT_DIR`` / ``GIT_WORK_TREE`` from this process's environment.

    #703 pins both into a strand run's environment so a bare ``git commit``
    from a drifted cwd cannot reach the shared host checkout. Those two
    variables outrank *every* cwd-based discovery mechanism — ``cwd=``,
    ``-C <path>``, an absolute pathspec — so any tool that inherits them
    addresses the pinned worktree no matter which repository it names.

    ``brnrd`` is such a tool, and it is invoked from inside a pinned run on
    two live paths: the runner hook endpoint (``brnrd hook <phase>``, see
    ``hooks.hook_command``) and any ``brnrd`` command the resident itself
    types. Every git call brnrd makes names the repository it means, so the
    pin can only make brnrd report the wrong tree — confidently, exit 0.
    Dropping it here is the single floor for the whole package: it covers
    modules that call ``subprocess.run`` directly, and modules added later
    that never hear about this. The per-wrapper scrub in
    ``gitops.explicit_repo_env`` is the same invariant stated locally, for
    library importers that never come through this entrypoint.

    Not a behaviour change for a normal invocation: brnrd resolves its
    repository from cwd and config, never from ``GIT_DIR``.
    """
    for var in ("GIT_DIR", "GIT_WORK_TREE"):
        os.environ.pop(var, None)


def main(argv: list[str] | None = None) -> None:
    from .install_diagnostics import warn_multiple_installations

    _drop_inherited_git_pin()
    import sys

    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["local"]:
        from .loom.runtime.local_chat import main as chat
        sys.exit(chat(raw[1:]))
    # Keep launcher and hook traffic quiet; this diagnostic is for operators.
    if (not raw or raw in (["--help"], ["-h"])
            or raw[:1] == ["setup"]
            or (raw[:1] == ["loom"] and raw[1:2] in (
                ["--help"], ["-h"], ["status"], ["install"], ["uninstall"],
                ["start"], ["stop"], ["restart"], ["logs"]))):
        warn_multiple_installations()
    elif raw[:1] not in (["runtime"], ["doctor"]):
        # A person's verb at a terminal: say once a day when another install shadows this one.
        from .loom.runtime.doctor import warn_shadow
        warn_shadow()
    # `brnrd do [verbs…] -- <command> [args…]` — split the passthrough command
    # out of argv before argparse ever sees it, rather than fighting
    # argparse's own (subparser-inconsistent) `--` handling with
    # `nargs=REMAINDER`. Only "do" gets this treatment; every other
    # subcommand's own `--` (if it ever has one) is untouched. `args.passthrough`
    # is always set on the parsed namespace, `None` when there was no `--`, so
    # `cmd_do` never has to special-case a missing attribute.
    passthrough: list[str] | None = None
    if raw[:1] == ["do"] and "--" in raw:
        idx = raw.index("--")
        passthrough = raw[idx + 1:]
        raw = raw[:idx]
    from . import gitops

    try:
        if not raw:
            # Bare `brnrd` — the loom's guided setup, the same one as
            # `brnrd setup` (the daemon-era `front_door` ladder set up a
            # machine the loom no longer reads). Handled here
            # rather than as an argparse default because the subparsers are
            # `required=True` and must stay that way: `brnrd <verb>` is the
            # CLI it has always been, and a mistyped verb must still be an
            # argparse error, not a guided setup. The only argv this
            # intercepts is the empty one, which argparse could previously
            # only answer with "the following arguments are required".
            from .loom.runtime.setup_channel import main as guided_setup

            return guided_setup([])
        if raw[:1] == ["add"]:
            # `brnrd add [folder]` adds a project to the resident setup made,
            # through the same loom home: no pairing, no account home.
            from .loom.runtime.addproject import main as add_project
            return add_project(raw[1:])
        if raw[:1] == ["runtime"]:
            # The console script lands here, not in __main__: the `brnrd`
            # an install puts on PATH must answer the verbs its help names.
            from .loom.runtime.__main__ import main as runtime
            code = runtime(raw[1:])
            if code:
                raise SystemExit(code)
            return
        if raw[:1] == ["update"]:
            # `brnrd update`: this install to its newest green main or release, now, from a terminal.
            from .loom.runtime.update_now import main as update_now
            code = update_now(raw[1:])
            if code:
                raise SystemExit(code)
            return
        if raw[:1] == ["doctor"]:
            # `brnrd doctor`: every brnrd on this machine, and which one a shell and the service run.
            from .loom.runtime.doctor import main as doctor
            code = doctor(raw[1:])
            if code:
                raise SystemExit(code)
            return
        if raw[:1] == ["reach"]:
            # `brnrd reach`: the board on your own phone, through a tunnel you run.
            from .loom.runtime.reach import main as reach
            code = reach(raw[1:])
            if code:
                raise SystemExit(code)
            return
        if raw[:2] == ["loom", "check"]:
            from .loom.runtime.check import run
            return run(raw[2:])
        if (
            len(raw) >= 2
            and raw[0] == "loom"
            and raw[1] in {"install", "uninstall", "start", "stop", "restart", "status", "logs", "config", "where", "-h", "--help", "help"}
        ) or raw == ["loom"]:
            from .loom.runtime.service import main as loom_service
            code = loom_service(raw[1:])
            if code:
                raise SystemExit(code)
            return
        args = build_parser().parse_args(raw)
        args.passthrough = passthrough
        return args.func(args)
    except gitops.RepoTreeUnusable as exc:
        # #1108: the one failure where a traceback actively misleads. It
        # names a path the user never typed, points at `subprocess.py`, and
        # says nothing about the git config that caused it — so the operator
        # reads "brnrd is broken" instead of "one line in .git/config is".
        # Every frame between here and there is machinery; the message is
        # the whole product.
        raise SystemExit(f"[brnrd] {exc}") from None
    except gitops.NotAGitRepository as exc:
        # The sibling of the above: a fresh user runs `brnrd account connect`
        # from a folder that is not a git checkout and, before this, got the
        # full subprocess/RuntimeError traceback as the product's first
        # impression. The message names the cwd and both ways out; a front
        # door owes a plain sentence, not a stack.
        raise SystemExit(f"[brnrd] {exc}") from None


def _repo_root() -> Path:
    from . import gitops
    return gitops.ensure_git_repo()


def _repo_root_from_arg(raw: str) -> Path:
    import subprocess

    path = Path(raw).expanduser()
    if not path.is_absolute():
        try:
            path = Path.cwd() / path
        except OSError:
            raise SystemExit(
                f"[brnrd] cannot resolve relative path {raw!r}: "
                "the working directory no longer exists"
            )
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"not a git repository: {raw}")
    return Path(result.stdout.strip())


def _brr_dir() -> Path:
    from . import gitops

    return gitops.shared_brr_dir(_repo_root())


def _brr_dir_for_repo(repo_root: Path) -> Path:
    from . import gitops

    return gitops.shared_brr_dir(repo_root)


def _maybe_brr_dir() -> Path | None:
    try:
        return _brr_dir()
    except (RuntimeError, SystemExit):
        return None


def _maybe_repo_root() -> Path | None:
    try:
        return _repo_root()
    except (RuntimeError, SystemExit):
        return None


def cmd_plan_check(args):
    from .plan_check import run

    run()


def cmd_init(args):
    from . import adopt
    adopt.init_repo(
        args.url,
        interactive=getattr(args, "interactive", False),
        borrowed=bool(getattr(args, "borrowed", False)),
    )


def cmd_gc(args):
    """``brnrd gc [--dry-run]`` — retention sweep over daemon state (#501).

    Same code path the daemon's periodic pass uses, so the dry run prints
    exactly the counts and bytes a real run deletes.
    """
    from . import account as account_mod
    from . import config as conf
    from . import retention

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    windows = retention.Windows.from_config(cfg)
    try:
        ctx = account_mod.resolve_context(repo_root, cfg, create=False)
    except Exception:
        ctx = None
    _plan, reports = retention.gc(
        repo_root, ctx, windows, dry_run=bool(args.dry_run))
    print(retention.render_report(reports, windows, dry_run=bool(args.dry_run)))


def cmd_gate_run(args):
    """``brnrd gate-run`` — run this repo's declared ``hooks.gate_command``
    and write the receipt ``hooks._gate_closeout_clause`` checks for (the
    obligation nothing could satisfy: only this repo's own unshipped
    ``scripts/gate.py`` ever wrote one; every other adopter's
    ``hooks.gate_command`` was first-run poison).

    Only writes anything from inside a brnrd run — ``BRR_OUTBOX_DIR`` is the
    daemon's own signal for "there is a Stop-hook obligation watching this",
    the same env var ``scripts/gate.py`` keys off. A bare shell invocation
    with nothing watching writes no receipt, on purpose: there is nothing for
    one to satisfy.
    """
    from . import config as conf
    from . import gate_receipt

    repo_root = _repo_root()
    command = args.override_command or conf.load_config(repo_root).get("hooks.gate_command")
    if not command:
        raise SystemExit(
            "[brnrd] gate-run: no command to run — set hooks.gate_command in "
            ".brr/config, or pass one: brnrd gate-run --override-command '<cmd>'"
        )
    command = str(command)

    outbox = os.environ.get("BRR_OUTBOX_DIR")
    if not outbox:
        raise SystemExit(
            "[brnrd] gate-run: BRR_OUTBOX_DIR is unset — this only writes a "
            "receipt from inside a brnrd run (the Stop-hook obligation reads "
            "one per run, never a standing global fact)"
        )
    run_id = os.environ.get("BRR_RUN_ID", "")
    rc = gate_receipt.run_and_write_receipt(
        repo_root, Path(outbox), command, run_id=run_id)
    raise SystemExit(rc)


def cmd_run(args):
    from . import daemon as daemon_mod
    brr = _brr_dir()
    pid = daemon_mod.read_pid(brr)
    if pid:
        print(f"[brnrd] warning: daemon running (pid {pid}) — concurrent writes possible")

    from . import runner
    runner.run_task(args.instruction)


def cmd_worktree_hygiene(args):
    del args

    from . import worktree

    return worktree.main_worktree_hygiene()


def cmd_prompts_show(args):
    """``brnrd prompts show [--json] [--runner PROFILE]``.

    Prints the boot source manifest: every block that would enter a wake here,
    with owner, authority, freshness/revision, location, and whether it is
    currently present or silent.  Deterministic and network-free.
    """
    import json
    import sys

    from . import bootscore, prompts, runner

    repo_root = _maybe_repo_root()

    # Resolve an optional runner profile to its Shell + Core.  The catalog is
    # the public surface that already answers this (it is what the wake's own
    # Runner block is built from) — the earlier code reached into runner_select
    # for a `.shell` attribute RunnerProfile does not have, and a bare
    # `except Exception` swallowed the AttributeError into a wrong answer.
    runner_medium: str | None = None
    runner_core: str | None = None
    if getattr(args, "runner", None):
        name = str(args.runner)
        catalog = runner.available_runner_catalog(repo_root, selected=name)
        match = next((r for r in catalog if r.get("name") == name), None)
        if match is None:
            known = ", ".join(sorted(str(r.get("name")) for r in catalog)) or "none"
            print(
                f"brnrd: unknown runner profile {name!r}. Known profiles: {known}",
                file=sys.stderr,
            )
            return 1
        runner_medium = match.get("shell") or name
        runner_core = match.get("model")

    # Hook facts, in order of authority: inside a wake the hooks are provably
    # wired (and their fired stamps are readable); with a Shell named, probe
    # its real capability; otherwise the honest answer is "unknown from here".
    import os

    wake_outbox = os.environ.get("BRR_OUTBOX_DIR") or os.environ.get("BRR_PORTAL_STATE")
    in_wake = bool(os.environ.get("BRR_RUNNER") and wake_outbox)
    if in_wake:
        hooks_installed: bool | None = True
        hook_stamps = prompts.read_hook_stamps(Path(wake_outbox))
    else:
        hooks_installed = prompts.probe_shell_hook_capability(runner_medium)
        hook_stamps = {}

    score = prompts.build_boot_score(
        repo_root,
        is_daemon=True,
        is_strand=False,
        runner_shell=runner_medium,
        runner_core=runner_core,
        hooks_installed=hooks_installed,
        hook_stamps=hook_stamps,
    )

    if getattr(args, "json", False):
        print(json.dumps(bootscore.to_dict(score), indent=2))
    else:
        print(bootscore.format_manifest(score))
    return 0


def _wake_dump(run_dir: Path, *, boot: bool, limit: int | None) -> str:
    """Render one run's whole received context as readable Markdown.

    Pure apart from the two file reads, so the tests drive it directly. The
    ordering is the run's own: the boot prompt the daemon assembled, then each
    hook boundary in the order it fired. That order *is* the point — reading
    the wake alone answers "what was it told", and only the boundaries answer
    "what did it keep being told".
    """
    import json

    parts: list[str] = [f"# Received context — `{run_dir.name}`\n"]
    prompt_path = run_dir / "prompt.md"
    boundaries_path = run_dir / "boundaries.jsonl"

    if boot:
        if prompt_path.exists():
            body = prompt_path.read_text(encoding="utf-8", errors="replace")
            parts.append(
                f"## Boot — the assembled wake ({len(body.encode())} B)\n\n"
                f"{body.rstrip()}\n"
            )
        else:
            parts.append(
                "## Boot — the assembled wake\n\n"
                "_absent: no `prompt.md` in this run directory._\n"
            )

    # Absent and empty are different answers, and the boundary transcript is
    # young enough that "no file" usually means "this run predates it" rather
    # than "this run had no boundaries" — say which.
    if not boundaries_path.exists():
        parts.append(
            "## Boundaries\n\n"
            "_no `boundaries.jsonl` — this run predates the boundary "
            "transcript, or ran with no boot-score path armed._\n"
        )
        return "\n".join(parts)

    records = []
    for line in boundaries_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            records.append({"phase": "?", "inject": line, "malformed": True})

    total = len(records)
    shown = records if limit is None else records[:limit]
    header = f"## Boundaries — {total} hook fire(s)"
    if len(shown) != total:
        header += f", showing the first {len(shown)}"
    parts.append(header + "\n")
    acts = [
        record.get("act")
        for record in records
        if isinstance(record.get("act"), str)
    ]
    if acts:
        counts = {act: acts.count(act) for act in sorted(set(acts))}
        distribution = " · ".join(f"{act} {count}" for act, count in counts.items())
        parts.append(
            f"act distribution: {len(counts)} distinct / {len(acts)} classified"
            f" · {distribution}\n"
        )
    for index, record in enumerate(shown, start=1):
        phase = record.get("phase", "?")
        at = record.get("at", "?")
        inject = record.get("inject")
        blocked = " · **BLOCKED**" if record.get("block") else ""
        parts.append(f"### {index}. `{phase}` · {at}{blocked}\n")
        if inject:
            parts.append("```\n" + str(inject).rstrip() + "\n```\n")
        else:
            # A fired-but-silent boundary is a result, not a gap: it is the
            # hook deciding the runner already has this text. Rendering it
            # keeps the count honest against the fire count.
            parts.append("_silent — nothing injected at this boundary._\n")
        if record.get("block_reason"):
            parts.append(
                "block reason:\n\n```\n"
                + str(record["block_reason"]).rstrip()
                + "\n```\n"
            )
    return "\n".join(parts)


def _default_wake_run(runs_dir: Path) -> Path | None:
    """The run to print when the caller named none.

    ``BRR_RUN_ID`` first, most-recent-by-mtime second — and the order matters
    more than it looks. Called from *inside* a run that has spawned a strand,
    newest-directory-wins resolves to the **child's** run, silently: the
    command answers a different question than the one asked and nothing about
    the output says so. A run asking for "the wake" means its own.
    """
    current = (os.environ.get("BRR_RUN_ID") or "").strip()
    if current:
        mine = runs_dir / current
        if mine.is_dir():
            return mine
    candidates = [d for d in runs_dir.iterdir() if d.is_dir()]
    if not candidates:
        return None
    return max(candidates, key=lambda d: d.stat().st_mtime)


def cmd_prompts_wake(args):
    """``brnrd prompts wake [RUN_ID]`` — a run's context, both halves.

    The daemon has always written `prompt.md` per run; nothing wrote what the
    hooks injected afterwards, so the only inspectable record of a runner's
    environment ended at t=0. `hooks.record_boundary` writes the other half
    and this prints them together, which is the whole of what a run was ever
    told.
    """
    import sys

    repo_root = _maybe_repo_root()
    if repo_root is None:
        print("brnrd: not inside a git repository", file=sys.stderr)
        return 1
    runs_dir = repo_root / ".brr" / "runs"
    if not runs_dir.is_dir():
        print(f"brnrd: no run directory at {runs_dir}", file=sys.stderr)
        return 1

    if args.run_id:
        run_dir = runs_dir / args.run_id
        if not run_dir.is_dir():
            print(f"brnrd: unknown run {args.run_id!r}", file=sys.stderr)
            return 1
    else:
        run_dir = _default_wake_run(runs_dir)
        if run_dir is None:
            print(f"brnrd: no runs under {runs_dir}", file=sys.stderr)
            return 1

    sys.stdout.write(
        _wake_dump(
            run_dir,
            boot=not getattr(args, "no_boot", False),
            limit=getattr(args, "boundaries", None),
        )
    )
    return 0


def cmd_prompts_replay(args):
    """``brnrd replay <run-id> --prompts <dir> [--block NAME]... [--json]``.

    w-56 rung 1 — rebuild a captured run's assembled prompt (reconstituted
    from ``prompt.md`` plus its ``prompt-mounted.json`` sidecar on a
    ``boot.mount`` run, #1753) with its file-backed blocks substituted from
    ``--prompts <dir>``, print the substitution roster and diff, hold every
    other byte identical. See :mod:`brr.replay` for the locate mechanism
    and why it refuses rather than guesses on a run it cannot verify.
    """
    import json
    import sys

    from . import replay as replay_mod

    repo_root = _maybe_repo_root()
    if repo_root is None:
        print("brnrd: not inside a git repository", file=sys.stderr)
        return 1
    # `shared_brr_dir`, not a bare `repo_root / ".brr"`: inside a linked
    # worktree (where a strand's own run always executes) the runtime dir
    # — including `runs/` — lives beside the *host* checkout's common git
    # dir, not under the worktree itself. `cmd_prompts_wake` above uses the
    # bare form and is consequently unable to find its own run's directory
    # from inside a worktree; noted in the rung-1 report rather than fixed
    # here (out of this change's scope — `_wake_dump`'s caller, not the
    # function itself, and a pre-existing behavior this task didn't ask
    # for).
    runs_dir = _brr_dir_for_repo(repo_root) / "runs"
    run_dir = runs_dir / args.run_id
    if not run_dir.is_dir():
        print(f"brnrd: unknown run {args.run_id!r} (looked under {runs_dir})", file=sys.stderr)
        return 1

    prompts_dir = Path(args.prompts)
    if not prompts_dir.is_dir():
        print(f"brnrd: --prompts {args.prompts!r} is not a directory", file=sys.stderr)
        return 1

    try:
        result = replay_mod.plan_replacement(
            run_dir, prompts_dir, block_filter=getattr(args, "block", None)
        )
    except replay_mod.ReplayLocateError as exc:
        print(f"replay: {exc}", file=sys.stderr)
        return 1

    if getattr(args, "json", False):
        print(json.dumps(replay_mod.to_dict(result), indent=2))
    else:
        sys.stdout.write(replay_mod.format_human(result))
    return 0


def cmd_prompts_transcript(args):
    """Materialize the wake as a session the Shell can resume.

    The verification surface for Slice 4, and it exists because the resident that
    built Slice 4 **could not verify it**: a nested ``claude`` is inert inside a
    ``claude`` session, so the one thing that matters — does the Shell actually
    resume a session brnrd forged — is not answerable from inside a wake. This
    prints the artifact and the exact command, so a human shell can answer it.
    """
    import subprocess
    import sys

    from . import prompts, runner, transcript as tx

    repo_root = _maybe_repo_root()

    runner_medium: str | None = None
    runner_core: str | None = None
    if getattr(args, "runner", None):
        name = str(args.runner)
        catalog = runner.available_runner_catalog(repo_root, selected=name)
        match = next((r for r in catalog if r.get("name") == name), None)
        if match is None:
            known = ", ".join(sorted(str(r.get("name")) for r in catalog)) or "none"
            print(
                f"brnrd: unknown runner profile {name!r}. Known profiles: {known}",
                file=sys.stderr,
            )
            return 1
        runner_medium = match.get("shell") or name
        runner_core = match.get("model")

        # The IR is Shell-agnostic; the mount is not. Without this, `--runner
        # codex` scored the wake for codex, stamped a codex core on the seeded
        # turns, rendered them in *claude's* JSONL, wrote them to *claude's*
        # session directory, and printed a `claude --resume` command — while
        # reporting `body: codex / default` the whole way. A tool that cannot
        # distinguish "mounted for codex" from "mounted for claude wearing a
        # codex label" is this week's bug in a fourth costume. Refuse instead.
        if runner_medium not in tx.MOUNTED_SHELLS:
            have = ", ".join(sorted(tx.MOUNTED_SHELLS))
            print(
                f"brnrd: no transcript mount for shell {runner_medium!r} — only "
                f"{have} can resume a session brnrd forged.\n"
                f"  The IR is Shell-agnostic; the mount is not, and only "
                f"render_claude_jsonl() exists today.\n"
                f"  This is a missing renderer, not a safety wall: `Perceive` "
                f"carries a path, and each Shell's renderer spells it in its own "
                f"verb\n"
                f"  (claude: Read; codex: `cat` through exec, authored by the "
                f"renderer, never inspected).\n"
                f"  Not built yet because the boot's benefit is unmeasured — see "
                f"transcript.MOUNTED_SHELLS.",
                file=sys.stderr,
            )
            return 1

    score = prompts.build_boot_score(
        repo_root,
        is_daemon=True,
        is_strand=False,
        runner_shell=runner_medium,
        runner_core=runner_core,
        hooks_installed=prompts.probe_shell_hook_capability(runner_medium),
        hook_stamps={},
    )

    # Reconstruct each file-backed block from disk via `prompts.mountable_block_text`
    # — a raw file read for most blocks (exactly what the wake received; a trimmed
    # one gets `_trim_note`), or a block's own extractor for the few blocks that
    # mount a curated slice of a larger file rather than the whole thing. Blocks at
    # `location == "computed"` are live state and stay prose — they are not on
    # disk and a Read returning them would be fiction.
    block_text: dict[str, str] = {}
    for entry in score.contracts:
        if not entry.present or entry.location == tx.COMPUTED:
            continue
        try:
            block_text[entry.block_key] = prompts.mountable_block_text(
                entry, repo_root
            )
        except OSError:
            continue

    branch = ""
    try:
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root, capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except Exception:
        pass

    t = tx.build_orientation_transcript(
        score,
        block_text=block_text,
        cwd=str(repo_root),
        git_branch=branch,
        model=runner_core or "",
    )

    seen = list(t.perceptions())
    if not seen:
        print("[brnrd] no file-backed blocks in this wake — nothing to mount.")
        return 1

    body = tx.render_claude_jsonl(t)
    print(f"seeded turns : {len(seen)} perception{'s' if len(seen) != 1 else ''}, "
          f"each with its result")
    for c in seen:
        print(f"  {tx.CLAUDE_READ_TOOL} {c.location}  → {len(c.result):,} B")
    print(f"session      : {t.session_id}")
    print(f"body         : {runner_medium} / {runner_core or 'default'}")

    if not args.write:
        print("\n(dry run — pass --write to place the session file)")
        return 0

    path = tx.claude_session_path(t.cwd, t.session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    print(f"written      : {path} ({len(body.encode()):,} B)")
    print(
        f"\nresume it (from a plain shell, NOT inside a claude session):\n"
        f"  claude --resume {t.session_id} --fork-session --print \\\n"
        f"    'Without using any tools: what did you just read, and what is it "
        f"asking of you?'"
    )
    return 0


def cmd_agent_inject(args):
    import sys

    from . import prompts

    repo_root = _maybe_repo_root()
    if repo_root is None:
        print("[brnrd agent inject] not inside a git repo", file=sys.stderr)
        return 2
    text = prompts.build_injected_context(repo_root, task_text=args.task)
    if not text.strip():
        print("[brnrd agent inject] no dominion here yet — bootstrap one with "
              "`brnrd init` or by starting the daemon", file=sys.stderr)
        return 1
    print(text)
    return 0


def cmd_docs(args):
    import sys

    from . import docs

    repo_root = _maybe_repo_root()
    if args.topic is None:
        print(docs.format_listing(repo_root))
        return 0
    text = docs.read_topic(args.topic, repo_root=repo_root)
    if text is None:
        print(f"[brnrd docs] unknown topic: {args.topic}", file=sys.stderr)
        print(docs.format_listing(repo_root), file=sys.stderr)
        return 1
    print(text)
    return 0


def cmd_emotes(args):
    """Print matching faces — the palette's index (#566).

    A resident writes one handle into `.mood` and until now had no way to
    learn a second one: the boot names `brr.emotes` and gives a single
    example. Pull-not-push on purpose (see `emotes.search`), so this costs
    a wake nothing until it wants a face.

    One line per face: handle, the frames it plays, its resting frame when
    that differs, the body-axis pitch, and the trigger — which is the part
    that actually matters, because the honesty bar is "wear it only when
    the trigger line is true right now", and a handle without its trigger
    is an invitation to lie politely.
    """
    from . import emotes as emo

    query = " ".join(args.query or [])
    if args.all:
        rows = [
            e for e in emo.EMOTES.values()
            if args.telemetry or e.kind == "situational"
        ]
    else:
        rows = emo.search(query, limit=200 if args.telemetry else 12)
        if not args.telemetry:
            rows = [e for e in rows if e.kind == "situational"] or rows

    if not rows:
        # #1117: a miss is a bridge, not a scold. The old line said "try a
        # feeling, not a handle" to someone who had just typed `confused`,
        # which *is* a feeling — it told them to do the thing they did, and
        # the docs meanwhile promised a miss would name near faces.
        #
        # Two honest answers, in order of how likely they are to be the
        # one wanted. A typo gets the face it was reaching for. A word that
        # is simply not ours — `confused`, where the family is `puzzled` —
        # gets the vocabulary, because there is no thesaurus here and a
        # bridge built by string distance would either miss it or, tuned
        # looser, confidently offer something unrelated.
        did_you_mean = emo.nearest(query)
        if did_you_mean:
            names = " · ".join(e.name for e in did_you_mean)
            print(f"[brnrd emotes] no face named {query!r}. Did you mean: {names}")
        else:
            print(f"[brnrd emotes] no face named {query!r}.")
        vocabulary = emo.families()
        if vocabulary:
            print(
                "[brnrd emotes] the palette is organised by these feelings — "
                "any of them finds its faces:"
            )
            for line in textwrap.wrap(" · ".join(vocabulary), width=72):
                print(f"    {line}")
        return 1

    print("feeling → face  (write the feeling; legacy handles still resolve)")
    for e in rows:
        family = e.family or e.kind
        print(f"{family:<17} → {e.resting_frame} {e.name}")
        print(f"                    {e.trigger}")
    if not args.all and len(rows) >= 12:
        print("[brnrd emotes] top matches only — narrow the query, or --all")
    return 0


#: The hand-declared row for the one chip `BAR_SEGMENTS` cannot carry itself
#: (design-the-live-loop.md §Round 2026-08-07): `pending_unknown` renders
#: inline in `_render_bar` when the pending count is unreadable, so it has a
#: `SEGMENT_CLASS` entry but no `_BarSegment` vocabulary row to read a
#: `meaning` off. Declared once, here, rather than left for `cmd_legend` to
#: invent prose at print time.
_PENDING_UNKNOWN_MEANING = (
    "the pending-event count is unreadable this boundary — the portal "
    "capsule did not provide one. Never rendered as a false zero: this "
    "chip stands in for the unknown until a real count comes back."
)


def cmd_legend(args):
    """Print the boundary bar's fixed chip vocabulary — `brnrd legend`.

    One source of truth, read out rather than restated: every row here is a
    live field off :data:`brr.hooks.BAR_SEGMENTS`, so the command can never
    drift from what the bar actually renders (design-the-live-loop.md's
    "#1200 is not new design work — it is a specific gap inside a shape
    already built" — `BAR_SEGMENTS.meaning` was always ready to print, only
    the wire didn't carry it). Read-only, no options, no state: the cheapest
    of the three shapes that round left open (full-at-boot /
    first-seen-only / on-demand) — a resident opaque on `!N` or `mood?`
    calls this instead of grepping `hooks.py`.
    """
    from . import hooks

    for segment in hooks.BAR_SEGMENTS:
        print(f"{segment.glyph} · {segment.key} · {segment.klass} — {segment.meaning}")
    print(f"✉? · pending_unknown · {hooks.WAITING} — {_PENDING_UNKNOWN_MEANING}")
    return 0


def cmd_states(args):
    """Render or check the checked seat/strand/await state artifact."""
    from . import states

    if args.machine == "check":
        problems = states.check(_repo_root())
        if problems:
            for problem in problems:
                print(problem)
            return 1
        print("states: ok")
        return 0
    names = (args.machine,) if args.machine else tuple(states.load()["machines"])
    for index, name in enumerate(names):
        if index:
            print()
        print(states.render_mermaid(name), end="")
    return 0


def _wake_outbox_dir() -> Path | None:
    """This run's outbox directory, or ``None`` outside a wake.

    Deliberately not a second resolution path: ``hooks.HookContext`` is the
    one place that reads ``BRR_OUTBOX_DIR`` and falls back to the portal
    file's parent, and it is what every other control-file consumer already
    trusts. Constructing it is pure environment parsing — no I/O.
    """
    from . import hooks

    return hooks.HookContext(dict(os.environ)).outbox_dir


def _resolve_explicit_outbox(raw: str) -> tuple[Path | None, str | None]:
    """Absolutize and validate an *explicit* ``--outbox`` argument.

    Call this only for a caller-typed ``--outbox`` value — never for the
    env-derived fallback (``_wake_outbox_dir()``), which must stay lenient:
    an absent live run there is a legitimate "nothing to report", and
    ``do.read_portal_state`` is deliberately built to read that case as
    absence rather than error. An *explicit* path that isn't a real
    directory is unambiguously a caller mistake, so this fails loud, naming
    the path it tried, instead of a relative ``Path`` surviving unresolved
    into I/O and surfacing as a raw ``OSError`` traceback deep inside
    ``tempfile.mkstemp`` (issue #1337).

    Resolution base is deliberately left as plain ``Path.resolve()``
    (process cwd) — *which* anchor a relative ``--outbox`` should resolve
    against (cwd vs. a repo-root env var) is a design call out of scope for
    this fix; this only turns a late, ugly crash into an early, named one
    at the same resolved path.

    Returns ``(path, None)`` on success, or ``(None, message)`` naming the
    resolved path that failed the ``is_dir()`` check.
    """
    resolved = Path(raw).expanduser().resolve()
    if not resolved.is_dir():
        return None, f"--outbox {raw!r} resolved to {resolved} — no such directory"
    return resolved, None


def cmd_mood(args):
    """Resolve a feeling to a face and write `.mood` in one shot.

    Collapses the round trip `brnrd emotes <query>` then a hand-written
    `.mood` used to leave to the resident: resolve the query through
    `brr.emotes`'s own resolver — the one `lookup` every other reader of
    `.mood` (the boundary chip, the dashboard) already trusts, per that
    module's own history (#601/#603 shipped two resolvers for one question
    and the tolerant one never reached the wire) — write the resolved
    handle, and echo the face straight back so the resident sees and owns
    it in the same boundary instead of trusting a write it cannot see
    confirmed.

    This older standalone verb accepts handles, feelings, synonyms, and
    small typos. A completely unknown word writes nothing and names the
    nearest faces, the same resolver ``brnrd do --mood`` uses.

    `--outbox` overrides the environment for anything driving this outside
    a live wake's own process (a script, a test); environment resolution
    (`BRR_OUTBOX_DIR` / `BRR_PORTAL_STATE`, `_wake_outbox_dir`'s job) is the
    default and applies whenever the flag is not given — the same
    precedence the daemon itself uses to find a run's outbox.
    """
    import sys

    from . import emotes as emo
    from . import hooks

    explicit = str(getattr(args, "outbox", "") or "").strip()
    if explicit:
        outbox_dir, outbox_error = _resolve_explicit_outbox(explicit)
        if outbox_error:
            print(f"[brnrd mood] {outbox_error}. Nothing was written.", file=sys.stderr)
            return 1
    else:
        outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd mood] no run outbox in this environment — `brnrd mood` "
            "sets the `.mood` control file for a live brnrd run; point it "
            "at one with BRR_OUTBOX_DIR / BRR_PORTAL_STATE, or --outbox. "
            "Nothing was written.",
            file=sys.stderr,
        )
        return 1

    feeling = str(getattr(args, "feeling", "") or "").strip()
    emote = emo.lookup(feeling) if feeling else None
    if emote is None:
        near = emo.near_misses(feeling, limit=4) if feeling else []
        if near:
            names = " · ".join(e.name for e in near)
            print(
                f"[brnrd mood] no face matches {feeling!r} — nearest: "
                f"{names}. Nothing was written.",
                file=sys.stderr,
            )
        else:
            print(
                f"[brnrd mood] no face matches {feeling!r} — try a "
                "feeling, not a handle. Nothing was written.",
                file=sys.stderr,
            )
        return 1

    narration = " ".join(getattr(args, "narration", None) or []).strip()
    text = emote.name + ("\n" + narration if narration else "") + "\n"

    mood_path = outbox_dir / hooks.MOOD_NAME
    try:
        mood_path.parent.mkdir(parents=True, exist_ok=True)
        mood_path.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(
            f"[brnrd mood] could not write {mood_path}: {exc}. Nothing "
            "was written.",
            file=sys.stderr,
        )
        return 1

    face = emo.glyph(emote.name)
    prefix = f"{face} " if face else ""
    note = f" — {narration}" if narration else ""
    print(f"[brnrd mood] {prefix}{emote.name}{note}")
    return 0


def cmd_relic_issue(args):
    """Append an ``issue`` relic to this run's produce manifest (#686).

    The grammar always accepted ``{"kind": "issue", "number": N, "action":
    "closed"}`` — end to end, rendered and linked and counted. What it never
    had was a front door: the record only existed if the resident remembered
    the JSON shape *and* remembered that closing an issue is produce at all.
    Filing feels like output; closing feels like tidying up, so the misses
    skewed one way and a produce block reading "3 issues" was as likely to be
    a run whose closes went unrecorded as a run that filed three.

    The action flag is **required**, and that is the judgement call this
    command makes. Defaulting the bare form to ``opened`` would manufacture
    exactly the asymmetry #686 exists to remove — a resident recording a
    close in a hurry would silently file the opposite fact — and defaulting
    to *no* action would write a record that :func:`relics.issue_actions`
    counts in neither bucket, i.e. a front door onto the room the resident
    was already standing in. One retype teaches the vocabulary once; a wrong
    fact in the manifest outlives the run.

    Nothing here talks to the forge. Whether issue #686 is really closed is
    the forge's knowledge; what this run *did* is the resident's, and the
    manifest records the second.
    """
    import sys

    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    raw = str(getattr(args, "number", "") or "").strip()
    number_text = raw[1:] if raw.startswith("#") else raw
    if not number_text.isdigit() or int(number_text) <= 0:
        print(
            f"[brnrd relic] not an issue number: {raw!r} — want a positive "
            "integer, e.g. `brnrd relic issue 686 --closed` (a leading # is "
            "fine). Nothing was written.",
            file=sys.stderr,
        )
        return 1
    number = int(number_text)

    action = getattr(args, "action", None)
    if action is None:
        print(
            "[brnrd relic] say which: --opened or --closed. An issue relic "
            "with no action counts as neither created nor completed, so the "
            "flag is the record, not decoration on it. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    repo = str(getattr(args, "repo", None) or "").strip().strip("/")
    if repo and repo.count("/") != 1:
        print(
            f"[brnrd relic] not a repo: {repo!r} — want owner/name, e.g. "
            "`--repo hugimuni-labs/brnrd`. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    # ``relics.append`` is the same writer the daemon's own auto-derivation
    # uses: append-only, one JSON line, and it drops the record rather than
    # corrupting a file the resident may have hand-written into. That
    # best-effort posture is right on the closeout path and wrong at a
    # prompt — a silent drop there is a resident who believes the close is
    # recorded, which is the exact failure #686 is about — so confirm the
    # file actually grew rather than reporting the intent.
    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "issue", number=number, action=action,
                  repo=repo or None)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    where = f" in {repo}" if repo else ""
    print(f"[brnrd relic] issue #{number} {action}{where}")
    return 0


def cmd_relic_pr(args):
    """Append a ``pr`` relic to this run's produce manifest.

    ``.pr`` (the daemon's own auto-derivation control) holds exactly one
    PR — the shape assumes a run makes at most one. A run that opens a
    second PR had no legal front door onto the same
    ``{"kind": "pr", "number": N}`` grammar :func:`relics.collect` already
    parses, so it silently under-counted against the promise blueprint.
    This is that front door, the same shape as :func:`cmd_relic_issue`:
    parse the number (bare, ``#N``, or a full forge URL, via
    :func:`forges.parse_pull_request_ref`), refuse with the shape it
    wanted on failure, and confirm the file actually grew rather than
    reporting the intent — ``relics.append`` is best-effort by design,
    right at closeout and wrong at a prompt.

    #1461: a full PR URL names its own ``owner/repo`` — the repo a sibling
    strand (or a resident recording a PR on a project other than this
    checkout's origin) actually opened the PR in. Reducing that to a bare
    number, the way :func:`forges.parse_pull_request_number` used to be the
    only option, threw the one fact away that a multi-repo run needs kept.
    ``--repo`` mirrors :func:`cmd_relic_issue`'s flag — explicit and wins
    over a URL's own reading, the same "declaration outranks inference"
    order :func:`relics._ForgeLinks._thread_repo` already uses; omitted, a
    URL's own ``owner/repo`` is kept rather than discarded, and a bare
    number/``#N`` still means "this checkout's origin", unchanged.
    """
    import sys

    from . import forges
    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    raw = str(getattr(args, "number", "") or "").strip()
    parsed = forges.parse_pull_request_ref(raw)
    if not parsed:
        print(
            f"[brnrd relic] not a PR number or URL: {raw!r} — want a "
            "positive integer, `#N`, or a full forge PR URL, e.g. "
            "`brnrd relic pr 1175` or "
            "`brnrd relic pr https://github.com/o/r/pull/1175`. Nothing "
            "was written.",
            file=sys.stderr,
        )
        return 1
    url_repo, number_text = parsed
    number = int(number_text)

    repo = str(getattr(args, "repo", None) or "").strip().strip("/")
    if repo and repo.count("/") != 1:
        print(
            f"[brnrd relic] not a repo: {repo!r} — want owner/name, e.g. "
            "`--repo hugimuni-labs/brnrd`. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    if not repo and url_repo:
        repo = url_repo

    summary = str(getattr(args, "summary", None) or "").strip() or None

    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "pr", number=number, summary=summary,
                  repo=repo or None)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    where = f" in {repo}" if repo else ""
    print(f"[brnrd relic] pr #{number}{where}")
    return 0


def cmd_relic_merge(args):
    """Append a self-reported ``merge`` relic to this run's manifest.

    Local merge commits are already derived by :func:`relics.derive_auto`.
    This front door covers the deliberately non-derivable case: a merge
    performed on the forge whose resulting commit never entered the run's
    checkout.  Its records mirror the derived grammar — PR merges carry
    ``pr`` and sha-only merges carry ``sha`` — and use the same forge link
    resolver as collection.
    """
    import re
    import sys

    from . import forges
    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    raw = str(getattr(args, "ref", "") or "").strip()
    parsed_pr = forges.parse_pull_request_ref(raw)
    sha = (
        raw.lower()
        if not parsed_pr and re.fullmatch(r"[0-9a-fA-F]{7,64}", raw)
        else None
    )
    if not parsed_pr and not sha:
        print(
            f"[brnrd relic] not a PR number, PR URL, or commit sha: {raw!r} "
            "— want a positive integer, `#N`, a full forge PR URL, or a "
            "7-64 character hexadecimal commit sha. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    repo = str(getattr(args, "repo", None) or "").strip().strip("/")
    if repo and repo.count("/") < 1:
        print(
            f"[brnrd relic] not a repo: {repo!r} — want owner/name, e.g. "
            "`--repo hugimuni-labs/brnrd`. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    if parsed_pr and not repo and parsed_pr[0]:
        repo = parsed_pr[0]

    links = relics.forge_links(_maybe_repo_root())
    # ``repo`` names *another* project, per the flag's own help text — this
    # checkout's own origin is implicit, and ``derive_auto`` never writes it.
    # Carrying it anyway would make the same merge wear two identities
    # depending on how the resident spelled it (``relics._identity`` keys on
    # ``repo``), so a full PR URL for this very repo would double-count
    # against the row archaeology derives later. Driven, not reasoned:
    # ``dedupe([url_form, derived])`` returned two rows before this line.
    if repo and links.repo_path and repo == links.repo_path:
        repo = ""
    fields = {"repo": repo or None}
    if parsed_pr:
        number = int(parsed_pr[1])
        fields.update(pr=number, url=links.pull_request(number, repo or None))
        label = f"pr #{number}"
    else:
        fields.update(sha=sha, url=links.commit(sha, repo or None))
        label = f"commit {sha}"

    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "merge", **fields)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was written.",
            file=sys.stderr,
        )
        return 1
    where = f" in {repo}" if repo else ""
    print(f"[brnrd relic] merge {label}{where}")
    return 0


def _act_by(outbox_dir: Path) -> str:
    """``strand:<run>`` when this run is a strand, else ``seat``.

    Read from the daemon's own ``portal-state.json`` (``strand.is_strand``),
    the fact the strand hold clause trusts — never from a flag the model types.
    """
    import json

    try:
        portal = json.loads((outbox_dir / "portal-state.json").read_text(encoding="utf-8"))
        strand = portal.get("strand") if isinstance(portal, dict) else None
        if isinstance(strand, dict) and strand.get("is_strand"):
            run_id = (os.environ.get("BRR_RUN_ID") or "").strip()
            return f"strand:{run_id}" if run_id else "strand"
    except (OSError, ValueError):
        pass
    return "seat"


def cmd_act(args):
    """``brnrd act`` — the action ledger's verb: attempt / confirm / fail / list.

    Writes ``.actions.jsonl`` in this run's outbox. ``attempt`` goes *before*
    the act and prints only the id; ``confirm`` / ``fail`` resolve it. Never
    writes ``observed`` (the daemon's alone).
    """
    import sys

    from . import actions

    def _die(msg: str) -> int:
        print(f"[brnrd act] {msg}", file=sys.stderr)
        return 1

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None or not Path(outbox_dir).is_dir():
        return _die("no run outbox in this environment — nothing written.")
    sub = getattr(args, "act_command", None)

    if sub is None:
        latest = actions.read(outbox_dir)
        rows = sorted(latest.values(), key=lambda r: str(r.get("ts") or ""), reverse=True)
        # Same-second rows keep file order newest-first (dict order = file order).
        order = {k: i for i, k in enumerate(latest)}
        rows.sort(key=lambda r: (str(r.get("ts") or ""), order.get(str(r["id"]), 0)), reverse=True)
        for row in rows:
            print(" · ".join([
                str(row.get("state") or ""), str(row.get("verb") or ""),
                str(row.get("target") or "-"), str(row.get("evidence") or "-"),
            ]))
        return 0

    if sub == "attempt":
        parts = str(args.act or "").strip().split(None, 1)
        if not parts:
            return _die('want "<verb> <target>" — nothing written.')
        act_id = actions.append(
            outbox_dir, verb=parts[0], target=parts[1] if len(parts) > 1 else "",
            state="attempted", by=_act_by(Path(outbox_dir)),
            why=str(args.why or ""), idempotent=bool(args.idempotent),
            after=list(args.after or []) or None,
        )
        if not act_id:
            return _die("could not write the row — nothing recorded.")
        print(act_id)
        return 0

    if str(args.id) not in actions.read(outbox_dir):
        return _die(f"unknown act id {args.id!r}.")
    if sub == "confirm":
        ok = actions.transition(outbox_dir, args.id, "confirmed", evidence=str(args.evidence))
    else:  # fail
        ok = actions.transition(outbox_dir, args.id, "failed", why=str(args.why))
    return 0 if ok else _die("could not write the row — nothing recorded.")


def cmd_promise(args):
    """Append one row to this run's blueprint — ``.promises.jsonl`` (#1008).

    The opposite tense of ``brnrd relic``: what this run *said it would
    make*, so the boundary can say what is still owed and the closeout can
    say what was not. The whole feature turns on one economics — **it works
    only if writing the promise is cheaper than breaking it** — so this verb
    is short, takes one required word, and validates nothing it does not
    have to.

    ``--release`` is the counter, and it requires ``--why``. Without a way
    out, an abandoned intent sits owed forever and the line becomes a soft
    nag with no counter — which fires at every boundary for a non-reason and
    stops being read, the death this whole family is written against.
    Requiring the reason is what keeps a withdrawal a decision rather than a
    default, and the reason rides the row so the record of the abandonment
    lives where the abandonment happened.

    **Release semantics, the call made explicit (#1060).** ``--release``
    drops ``--count`` units of *this kind* (default 1) — ``blueprint``
    subtracts the count from the kind's running total, same arithmetic as a
    positive promise, just negative. It does **not** withdraw the whole
    row: ``promise pr --count 4`` then ``promise pr --release --why …``
    (default count 1) leaves 3 still promised, even though ``--why`` reads
    like a statement about the row as a whole. Left as-is rather than
    changed to "withdraw everything of this kind" — that reading would make
    ``--why`` swallow a wider undertaking than the caller may have meant to
    take back, silently, on a single flag most callers reach for after
    shipping *some* but not all of a batch. The behavior was already
    correct; only the help text and this docstring were silent on it.
    """
    import sys

    from . import promises

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd promise] no run outbox in this environment — `brnrd "
            "promise` records the blueprint of a live brnrd run, and the "
            "daemon names the outbox through BRR_OUTBOX_DIR / "
            "BRR_PORTAL_STATE. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    what = str(getattr(args, "what", "") or "").strip().lower()
    if what == "kb_page":
        what = "kb"
    if what not in promises.PROMISABLE:
        print(
            f"[brnrd promise] not promisable: {what!r} — want one of "
            + ", ".join(promises.PROMISABLE)
            + ". A promise names something the run's own manifest can attest;"
            " anything else would sit owed forever. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    raw_count = getattr(args, "count", 1)
    # Not `or 1`: `0 or 1` is 1, so the falsy-default idiom silently turns
    # the one value this check exists to reject into the default. Caught by
    # `test_cli_rejects_a_nonpositive_count`, which is why it is there.
    if raw_count is None:
        raw_count = 1
    try:
        count = int(raw_count)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        print(
            f"[brnrd promise] --count must be a positive integer, got "
            f"{getattr(args, 'count', None)!r}. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    release = bool(getattr(args, "release", False))
    why = str(getattr(args, "why", "") or "").strip()
    if release and not why:
        print(
            "[brnrd promise] --release needs --why. Withdrawing a promise is "
            "a decision, not a default; the reason rides the row so the "
            "record lives where the abandonment happened. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    if why and not release:
        print(
            "[brnrd promise] --why only applies to --release. Use --ref to "
            "label a promise you are making. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    ref = str(getattr(args, "ref", "") or "").strip() or None

    # How much of this kind the run had *already* produced when the claim
    # was made. Without it a promise is satisfiable by its own past — driven
    # and caught on the run that wrote this feature (see
    # `promises.blueprint`). Read off the live portal snapshot the daemon
    # already maintains; unreadable snapshot ⇒ no baseline, which falls back
    # to the lenient old behaviour rather than guessing a number.
    baseline: int | None = None
    if not release:
        try:
            import json as _json

            state = _json.loads(
                (outbox_dir / "portal-state.json").read_text(encoding="utf-8")
            )
            counts = state.get("produce", {}).get("counts", {})
            if isinstance(counts, dict):
                baseline = int(counts.get(what, 0) or 0)
        except Exception:
            baseline = None

    # Same confirmed-append posture as `cmd_relic_issue` / `cmd_relic_item`:
    # `promises.append` is best-effort by design, which is right inside a
    # closeout and wrong at a prompt — verify the file grew rather than
    # report the intent. A promise that silently failed to be written is the
    # one failure this feature cannot tolerate: it would report a clean
    # blueprint for a run that made a claim.
    control = outbox_dir / promises.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    promises.append(
        outbox_dir, what, count=count, ref=ref,
        released=release, why=why or None, baseline=baseline,
    )
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd promise] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    plan = promises.blueprint(promises.read(outbox_dir), None)
    owed = sum(plan.owed.values())
    verb = "released" if release else "promised"
    label = f" ({ref})" if ref else ""
    reason = f" — {why}" if why else ""
    print(f"[brnrd promise] {verb} {count} {what}{label}{reason} · owed {owed}")
    return 0


def cmd_relic_item(args):
    """Append an ``item`` relic — the warp item this run serves (#972).

    THE WELD's manifest half: the run's produce manifest carries the
    id of the warp item that ignited it, so the item and
    the run's cloth line can point at each other through resolver addresses
    instead of re-listing each other's content. The daemon writes this relic
    itself when the dispatching event body names the address
    (``weld.annotate_ignition``); this front door is for the run that only
    learns mid-flight which item it is serving.

    Validation is grammar-only and strict: an id outside the slug grammar
    (lowercase ``[a-z0-9-]``, starting alphanumeric) is refused with the
    shape it wanted and **never written** — a malformed id in the manifest
    would be an unresolvable claim every downstream renderer has to carry.
    Whether the id *resolves* (the item file exists in the account home) is
    deliberately not checked here: the account surface is the daemon's
    knowledge, not the run environment's, and capture skips an unresolvable
    id with a log line rather than guessing.
    """
    import sys

    from . import relics
    from . import weld

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    address = str(getattr(args, "address", "") or "").strip()
    if not weld.is_item_address(address):
        print(
            f"[brnrd relic] not an item id: {address!r} — want the item "
            "file's basename in surface/warp/, lowercase [a-z0-9-], e.g. "
            "`brnrd relic item w-42`. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    # Same confirmed-append posture as `cmd_relic_issue`: `relics.append` is
    # best-effort by design, which is right at closeout and wrong at a
    # prompt — verify the file grew rather than report the intent.
    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "item", address=address)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    print(f"[brnrd relic] item {address}")
    return 0


def cmd_relic_comment(args):
    """Append a ``comment`` relic to this run's produce manifest (#1060).

    Issue produce got its own front door in #686 because filing/closing an
    issue is the one relic kind the daemon cannot see happen (``gh`` runs
    inside the resident's shell). A comment left without an issue action
    attached — a review comment, a reply on someone else's thread — is the
    same species of invisible-to-the-daemon fact, and until now had no
    subcommand at all: ``relics.label`` already renders
    ``{"kind": "comment", "on": …}`` for the ``## Produce`` block (the
    ``on`` field names what the comment was posted on), but reaching it
    meant hand-writing the JSONL line.
    """
    import sys

    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    on = str(getattr(args, "on", "") or "").strip()
    if not on:
        print(
            "[brnrd relic] say what the comment was on, e.g. `brnrd relic "
            "comment 'issue #903 — stale-open sweep'`. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "comment", on=on)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    print(f"[brnrd relic] comment on {on}")
    return 0


def cmd_relic_message(args):
    """Append a ``message`` relic to this run's produce manifest (#1060).

    The manifest's catch-all for outbound communication that is neither the
    run's own terminal reply (auto-reported as a ``reply`` relic at
    closeout) nor a forge comment (``brnrd relic comment``) — a message sent
    by hand through a tool outside brnrd's own delivery portals. ``note`` is
    what it said or was about; ``--channel`` is where it went, the same
    grammar ``relics.label`` and ``docs/portals.md`` already document:
    ``{"kind": "message", "channel": "telegram", "note": "design fork
    answered"}``.
    """
    import sys

    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    note = str(getattr(args, "note", "") or "").strip()
    if not note:
        print(
            "[brnrd relic] say what the message was, e.g. `brnrd relic "
            "message 'design fork answered' --channel telegram`. Nothing "
            "was written.",
            file=sys.stderr,
        )
        return 1
    channel = str(getattr(args, "channel", None) or "").strip() or None

    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "message", note=note, channel=channel)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    where = f" via {channel}" if channel else ""
    print(f"[brnrd relic] message{where}: {note}")
    return 0


def cmd_relic_file(args):
    """Append a ``file`` relic to this run's produce manifest (#1060).

    For a file this run produced outside a commit on the tracked branch — a
    report handed off by path, an artifact written to a share. ``relics.
    label`` already renders ``{"kind": "file", "path": …}`` for the
    ``## Produce`` block; this is the front door onto that grammar, same
    shape as ``brnrd relic item``'s single-field address.
    """
    import sys

    from . import relics

    outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd relic] no run outbox in this environment — `brnrd relic` "
            "records produce for a live brnrd run, and the daemon names the "
            "outbox through BRR_OUTBOX_DIR / BRR_PORTAL_STATE. Nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1

    path = str(getattr(args, "path", "") or "").strip()
    if not path:
        print(
            "[brnrd relic] say which file, e.g. `brnrd relic file "
            "/tmp/report.md`. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    control = outbox_dir / relics.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    relics.append(outbox_dir, "file", path=path)
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        print(
            f"[brnrd relic] could not append to {control} — nothing was "
            "written.",
            file=sys.stderr,
        )
        return 1
    print(f"[brnrd relic] file {path}")
    return 0


def _reconstruct_do_ops(ordered_ops):
    """Pair ``--reply``/``--gate``/``--to-thread`` with ``--item``/``--part``/
    ``--body-file``/``--body`` that immediately follow them in
    ``ordered_ops`` (command-line order, from ``_OrderedAppend`` — only
    ``reply``/``gate``/``to_thread``/``item``/``part``/``body_file``/``body``
    entries, ``--note`` is not routed through this list).

    Returns ``(replies, gates, threads, error)``: ``gates`` and ``threads``
    are lists of ``(target, body_text)``; ``replies`` is a list of
    ``(target, body_text, item_bindings)`` — ``item_bindings`` is a list of
    ``(item_id, parts)`` pairs, one per ``--item`` that landed between this
    ``--reply`` and its body, in command-line order (``[]`` when none did);
    ``parts`` is every ``--part`` that landed between that ``--item`` and
    whatever follows it (another ``--item``, or the body), also in order —
    design-the-water-line.md §The asks lane rung 3's ``--part``, repeatable
    per ``--item`` the same way ``--item`` itself is repeatable per
    ``--reply``. ``error`` is a human string naming the first
    unpaired/misplaced flag, or ``None``. A ``--body-file`` reads its file
    eagerly here so a bad path fails before anything is staged, not
    mid-batch.
    """
    from . import do as do_mod

    replies: list[tuple[str, str, list[tuple[object, list[str]]]]] = []
    gates: list[tuple[str, str]] = []
    threads: list[tuple[str, str]] = []
    pending: tuple[str, str] | None = None
    pending_items: list[list] = []  # each entry: [item_id, parts]
    for dest, value in ordered_ops:
        if dest in ("reply", "gate", "to_thread"):
            if pending is not None:
                kind, target = pending
                return replies, gates, threads, (
                    f"--{kind.replace('_', '-')} {target} has no --body-file/--body before "
                    f"the next --{dest.replace('_', '-')}"
                )
            pending = (dest, value)
            pending_items = []
            continue
        if dest in ("item", "new_item"):
            flag = "--item" if dest == "item" else "--new-item"
            if pending is None:
                return replies, gates, threads, (
                    f"{flag} given with no preceding --reply. There is no "
                    "reply to bind"
                )
            kind, target = pending
            if kind != "reply":
                return replies, gates, threads, (
                    f"{flag} {value} follows --{kind.replace('_', '-')} {target}, not --reply "
                    "— this send has no event to bind"
                )
            # A new ask rides the same binding list as an existing one —
            # `NewItem` marks it so the two use sites (existence check,
            # post-drain binding) can tell a headline from an id without a
            # second list to keep in step.
            pending_items.append([do_mod.NewItem(value) if dest == "new_item" else value, []])
            continue
        if dest == "part":
            if pending is None:
                return replies, gates, threads, (
                    "--part given with no preceding --reply. There is no "
                    "reply to bind"
                )
            kind, target = pending
            if kind != "reply":
                return replies, gates, threads, (
                    f"--part {value!r} follows --{kind.replace('_', '-')} {target}, not "
                    "--reply — this send has no event to bind"
                )
            if not pending_items:
                return replies, gates, threads, (
                    f"--part {value!r} given with no preceding --item. There is no "
                    "item to bind it to"
                )
            pending_items[-1][1].append(value)
            continue
        # dest in ("body_file", "body")
        if pending is None:
            flag = "--body-file" if dest == "body_file" else "--body"
            return replies, gates, threads, f"{flag} given with no preceding --reply/--gate/--to-thread"
        kind, target = pending
        if dest == "body_file":
            try:
                text = Path(value).read_text(encoding="utf-8")
            except OSError as exc:
                return replies, gates, threads, f"could not read {value!r}: {exc}"
        else:
            if kind != "reply":
                return replies, gates, threads, f"--{kind.replace('_', '-')} only pairs with --body-file, not --body"
            text = value
        if kind == "reply":
            replies.append((target, text, [(item_id, parts) for item_id, parts in pending_items]))
        elif kind == "gate":
            gates.append((target, text))
        else:
            threads.append((target, text))
        pending = None
        pending_items = []
    if pending is not None:
        kind, target = pending
        return replies, gates, threads, f"--{kind.replace('_', '-')} {target} has no --body-file/--body"
    return replies, gates, threads, None


def _do_render(verb: str, label: str, status: str, detail: str) -> tuple[str, bool]:
    from . import do as do_mod

    if status == do_mod.OK:
        return f"{verb} {label} ✓", True
    if status == do_mod.ADVISORY:
        # brnrd#1693: the directive was accepted and acted on — the daemon's
        # own `kind="advisory"` notice is an FYI riding along, not evidence
        # the act failed. Rendered distinctly from a bare `✓` (there is
        # something worth reading) and from `✗` (nothing here means the act
        # didn't happen) — a reader keeps a reason to trust `✗`.
        return f"{verb} {label} ✓ (advisory: {detail})", True
    if status == do_mod.QUEUED:
        return f"{verb} {label} ? {detail or 'still queued'}", False
    return f"{verb} {label} ✗ {detail}", False


def _do_unread_echo(
    event: dict | None, outbox_dir: Path,
) -> str | None:
    """``unread #4 (7.1KB since his last message)`` for a just-sent reply (#1914).

    Reads the conversation store fresh — this call's own reply artifact is
    already appended by the time the drain verdict comes back ✓, so the
    pile this computes includes the message just sent (it *is* unread #N,
    not "N more besides this one"). ``None`` when *event* carries no
    correspondent identity (a schedule/spawn-minted target — brnrd#1914 is
    about a person, not internal bookkeeping) or this environment has no
    resolvable ``brr_dir`` — best-effort, never a reason to fail the reply
    it rides.
    """
    if not isinstance(event, dict):
        return None
    from . import conversations as conversations_mod

    correspondent_key = conversations_mod.correspondent_key_for_event(event)
    if not correspondent_key:
        return None
    conversation_key = conversations_mod.conversation_key_for_event(event)
    if not conversation_key:
        return None
    brr_dir = _maybe_brr_dir()
    if brr_dir is None:
        return None
    pile = conversations_mod.unread_pile(brr_dir, conversation_key, correspondent_key)
    if not pile or not pile.get("count"):
        return None
    size_kb = pile.get("bytes", 0) / 1024
    return f"unread #{pile['count']} ({size_kb:.1f}KB since his last message)"


def _do_mood(
    do_mod, emo, outbox_dir: Path, feeling: str, note: str | None,
    *, strict: bool = False,
) -> tuple[str, bool]:
    """Resolve *feeling* through the vocabulary and write ``.mood`` — or
    refuse.

    design-the-pre-attentive-channel.md's rework rule: an unknown word is
    refused once, with the list, never silently resolved to the nearest
    face. `--strict` is accepted for backward compatibility (older scripts
    still pass it) but no longer changes behaviour — this is now the only
    path; ``resolve_nearest`` stays exported for callers that explicitly
    want a guess (`brnrd mood`'s own non-strict UX does not use it either).
    """
    del strict  # kept for CLI compatibility only — see docstring
    resolved = emo.lookup(feeling)
    if resolved is None:
        misses = emo.near_misses(feeling)
        tail = " — try: " + ", ".join(e.name for e in misses) if misses else (
            " — try: " + ", ".join(emo.families())
        )
        return f"mood {feeling} ✗ no match{tail}", False
    do_mod.write_mood(outbox_dir, resolved.name, note)
    glyph = resolved.resting_frame if resolved.frames else resolved.name
    return f"mood {glyph} {resolved.name} ✓", True


def _do_stage_note(do_mod, outbox_dir: Path, event_id: str, index: int):
    """Stage one ``note:`` directive without waiting — see the batch note on
    :func:`cmd_do` for why staging and waiting are split (#1337)."""
    from . import hooks as hooks_mod

    short = hooks_mod._short_event_id(event_id)
    path = do_mod.stage_note(outbox_dir, event_id, index=index)
    return "note", short, do_mod.Directive(path, ("note", event_id))


def _do_stage_reply(do_mod, outbox_dir: Path, event_id: str, body: str, index: int):
    """Stage one ``event:`` reply directive without waiting."""
    from . import hooks as hooks_mod

    short = hooks_mod._short_event_id(event_id)
    path = do_mod.stage_reply(outbox_dir, event_id, body, index=index)
    return "reply", short, do_mod.Directive(path, ("reply", event_id))


def _do_stage_thread(do_mod, outbox_dir: Path, key: str, body: str, index: int):
    path = do_mod.stage_thread(outbox_dir, key, body, index=index)
    return "thread", key, do_mod.Directive(path, ("thread", key))


def _do_stage_gate(do_mod, outbox_dir: Path, gate_name: str, body: str, index: int):
    """Stage one ``gate:`` directive without waiting."""
    path = do_mod.stage_gate(outbox_dir, gate_name, body, index=index)
    return "gate", gate_name, do_mod.Directive(path, ("gate", gate_name))


def _do_card(do_mod, outbox_dir: Path, filename: str) -> tuple[str, bool]:
    try:
        text = Path(filename).read_text(encoding="utf-8")
    except OSError as exc:
        return f"card ✗ could not read {filename}: {exc}", False
    do_mod.write_card(outbox_dir, text)
    return "card ✓", True


def _do_mint_item(headline: str, event_id: str, item_type: str) -> str | None:
    """Mint one warp item for an ask heard in *event_id* — the exact write
    ``brnrd item new`` makes (``items.allocate_id`` + ``items.new_item_text``,
    one file), plus the say: ``refs:`` and ``says:`` carry the event id, so
    the item is born already joined to the message that asked for it.
    Returns the new id, or ``None`` (printed) when the warp is unreachable
    or the write fails — the caller renders the miss; nothing else moves."""
    import sys

    from . import asks as asks_mod
    from . import items as items_mod

    warp_root, err = _item_context(create_dir=True)
    if err:
        print(f"[brnrd do] --new-item: {err}", file=sys.stderr)
        return None
    headline = " ".join(headline.split()).strip()
    if not headline:
        print("[brnrd do] --new-item: empty headline", file=sys.stderr)
        return None
    item_id = items_mod.allocate_id(warp_root, item_type)
    text = items_mod.new_item_text(headline, item_type=item_type, refs=event_id)
    path = warp_root / f"{item_id}.md"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"[brnrd do] --new-item: could not write {path}: {exc}", file=sys.stderr)
        return None
    asks_mod.stamp_say(warp_root, item_id, event_id, repo_roots=_say_repo_roots())
    return item_id


def _say_repo_roots() -> list[Path]:
    """Where conversation stores live: this repo plus every repo the account
    knows — a say's words are copied home from there (``brr.says``)."""
    from . import account as account_mod
    from . import config as conf
    from . import says as says_mod

    roots: list[Path] = []
    try:
        repo_root = _repo_root()
        roots.append(repo_root)
        ctx = account_mod.resolve_context(repo_root, conf.load_config(repo_root), create=False)
        roots.extend(r for r in says_mod.account_repo_roots(ctx) if r not in roots)
    except Exception:  # noqa: BLE001 - no roots ⇒ the say row still lands, the file waits for backfill
        pass
    return roots


def _do_stamp_say(item_id: str, event_id: str, part: str | None = None) -> None:
    """Best-effort ``asks.stamp_say`` for an existing item bound with
    ``--item`` — the file write that makes the say visible where the
    dashboard reads. Silent on any failure: the ``.asks.jsonl`` row already
    landed and is the run's own record."""
    from . import asks as asks_mod

    warp_root, err = _item_context()
    if err:
        return
    asks_mod.stamp_say(warp_root, item_id, event_id, repo_roots=_say_repo_roots(), part=part)


def _do_promise(outbox_dir: Path, what: str, count: int) -> tuple[str, bool]:
    """Append one blueprint row for ``do --reply --promise`` — through
    :func:`promises.append`, the same writer ``brnrd promise`` uses, never a
    second one (evt-1787161641746642000-s0vo: "a fact stored twice is
    repaired once"). Mirrors ``cmd_promise``'s own validation (kind check,
    positive count, baseline-against-produce so the promise is not
    satisfiable by work that predates it) but renders as a
    ``_do_render``-shaped segment rather than ``cmd_promise``'s standalone
    message, since it joins the same summary line as the reply(ies) it is
    attached to. Called only after the batch's reply verdict(s) come back
    ✓ — see ``cmd_do``.
    """
    import json as _json

    from . import promises

    norm = str(what or "").strip().lower()
    if norm == "kb_page":
        norm = "kb"
    if norm not in promises.PROMISABLE:
        return (
            f"promise {what} ✗ not promisable — want one of "
            + ", ".join(promises.PROMISABLE),
            False,
        )
    if count <= 0:
        return (
            f"promise {what} ✗ --promise-count must be a positive integer, "
            f"got {count!r}",
            False,
        )

    # Same baseline logic as `cmd_promise`: how much of `norm` the run had
    # already produced when the promise was made, so it is not satisfiable
    # by work that predates the claim. Unreadable snapshot -> no baseline
    # (the lenient fallback `cmd_promise` also takes), never a guess.
    baseline: int | None = None
    try:
        state = _json.loads(
            (outbox_dir / "portal-state.json").read_text(encoding="utf-8")
        )
        counts = state.get("produce", {}).get("counts", {})
        if isinstance(counts, dict):
            baseline = int(counts.get(norm, 0) or 0)
    except Exception:
        baseline = None

    control = outbox_dir / promises.CONTROL_NAME
    try:
        before = control.stat().st_size
    except OSError:
        before = 0
    promises.append(
        outbox_dir, norm, count=count, ref=None, released=False, why=None,
        baseline=baseline,
    )
    try:
        after = control.stat().st_size
    except OSError:
        after = before
    if after <= before:
        return f"promise {norm} ✗ could not append to {control}", False
    return f"promise {norm} ✓", True


def _run_weighted_spend(outbox_dir) -> "int | None":
    """This run's weighted spend right now, or ``None`` when unmeasurable.

    ``None``, never ``0``: a link whose endpoints could not be read has no
    measurement, and rendering that as zero is the empty-column failure this
    repo keeps rediscovering — a field's name is not a measurement. The
    weighting is :data:`allowance.TOKEN_WEIGHTS`, the one the bar already
    prints, so a link's arithmetic and the bar's can never disagree.
    """
    from . import allowance as allowance_mod
    from . import do as do_mod

    payload = do_mod.read_portal_state(outbox_dir) or {}
    resources = payload.get("resources")
    if not isinstance(resources, dict):
        return None
    facet = resources.get("allowance")
    if isinstance(facet, dict):
        for key in ("spent_weighted", "spent"):
            value = facet.get(key)
            if isinstance(value, int):
                return value
    usage = resources.get("usage")
    if isinstance(usage, dict):
        try:
            return allowance_mod.weighted_tokens(
                input=usage.get("input", 0) or 0,
                output=usage.get("output", 0) or 0,
                cache_read=usage.get("cache_read", 0) or 0,
                cache_creation=usage.get("cache_creation", 0) or 0,
            )
        except (TypeError, ValueError):
            return None
    return None


def _do_link(
    outbox_dir, *, intent, why, boundary, item, close, note, rest=None,
) -> "tuple[str | None, bool]":
    """Open or close a decision link. ``(None, False)`` = refused, nothing written.

    Refusals are total and happen before any write, the same guarantee
    ``--item`` already gives on replies: a half-written chain is worse than
    no chain, because the gap reads as an unpriced decision that was in fact
    a rejected one.
    """
    import sys

    from . import allowance as allowance_mod
    from . import items as items_mod
    from . import links as links_mod

    if close:
        spend = _run_weighted_spend(outbox_dir)
        breached = links_mod.over_boundary(
            links_mod.open_row(outbox_dir), spend_now=spend,
        )
        row = links_mod.close_link(outbox_dir, note=note, spend=spend)
        if row is None:
            return ("link ∅ (nothing open)", True)
        used = links_mod.spent(row)
        tail = f" · {allowance_mod.format_tokens(used)}" if used is not None else ""
        # A breach writes the handoff whether or not one was asked for: the
        # whole point of the ceiling is that passing it leaves something a
        # successor can pick up, and a resident who blew past it is exactly
        # the one least likely to stop and ask for the file.
        if breached or rest is not None:
            path = links_mod.write_cut(outbox_dir, row, rest=rest or None)
            if path is not None:
                tail += f" · cut to {path}"
                if breached and not rest:
                    tail += " (what remains: unstated)"
        return (f"link closed: {row.get('intent')}{tail}", True)

    ceiling = None
    if boundary:
        ceiling = allowance_mod.parse_tokens(boundary)
        if ceiling is None:
            print(
                f"[brnrd do] --boundary {boundary!r} is not a token count "
                "(try 400k, 2m, or a plain integer). Nothing was written.",
                file=sys.stderr,
            )
            return (None, False)

    if item:
        warp_root, warp_err = _item_context()
        if warp_err:
            print(f"[brnrd do] {warp_err}. Nothing was written.", file=sys.stderr)
            return (None, False)
        if items_mod.resolve_item(warp_root, item) is None:
            print(
                f"[brnrd do] --link-item {item}: no such warp item "
                "(`brnrd item list`). Nothing was written — an invented item "
                "is worse than a missing one, which is why the flag is "
                "optional and ∅ is legal.",
                file=sys.stderr,
            )
            return (None, False)

    spend = _run_weighted_spend(outbox_dir)
    row = links_mod.open_link(
        outbox_dir, intent=intent, why=why, boundary=ceiling,
        item=item, spend=spend,
    )
    if row is None:
        return (None, False)
    bits = [f"link opened: {intent}"]
    if ceiling:
        bits.append(allowance_mod.format_tokens(ceiling))
    bits.append(item if item else "∅")
    return (" · ".join(bits), True)


def cmd_do(args):
    """``brnrd do`` — stage outbox verbs, read the daemon's verdict back in
    the same boundary as the act (`kb/design-...`, evts dt2m/khiw/nkq5).

    Porcelain over the existing outbox grammar (``docs/portals.md``), not a
    new channel: every verb here stages exactly the file a resident would
    stage by hand, then waits for the daemon's own drain to consume it and
    diffs ``portal-state.json`` -> ``notices`` for a refusal it names. See
    ``brr.do``'s module docstring for the verdict-observation contract per
    verb and its one named daemon-side gap (a notice carries no
    per-directive source id, so correlation is a text-substring heuristic).

    ``--note``/``--reply``/``--gate`` directives are staged together, then
    waited on together via :func:`do.await_verdict_batch` — N verbs share
    one ``--timeout`` deadline, not N independent ones (#1337).

    **The reply-debt contract** (evt-1787161641746642000-s0vo, 2026-08-19).
    A call carrying any ``--reply`` must also carry exactly one of
    ``--promise``/``--no-follow-up`` — refused client-side, before anything is
    staged, when neither is given (argparse itself refuses both at once).
    The decision is per **call**, not per ``--reply``: several replies
    staged together share one promise-or-none choice, so ``--promise`` (when
    given) appends exactly one blueprint row for the whole batch, never one
    per reply. That row is written only once every staged reply's own drain
    verdict comes back ✓ — a refused reply must not leave a debt row for a
    message nobody got. ``--note``/``--mood``/``--card``/pure ``--gate``
    calls carry no such requirement; a gate handoff's debt is the PR itself.

    **The reply-pending pre-check** (brnrd#1698 half 2). Before anything is
    staged, every ``--reply`` target is checked against this run's own live
    ``inbox.json`` (``do.reply_target_status``); a target that reads as
    anything other than pending there refuses the *whole* call, the same
    all-or-nothing shape as the reply-debt contract above. This catches the
    common case client-side — a resident believing a reply landed when the
    daemon actually dropped it (``... found ... but status=... (not
    pending)``) because the old verdict layer only asked whether the drain
    *consumed* the staged file, never whether the event was still
    answerable. Deliberately fail-open: ``inbox.json`` only ever lists
    pending (or provably-orphaned processing) events, so it can name an
    *actual* status only in the rare case one is present with something
    other than ``"pending"``; an inconclusive read (no file, an ambiguous
    short-id) never blocks a call this check cannot verify. The other half
    of #1698 — the daemon-side race where a refusal notice lands *after*
    this module's own notices-diff window closes — is not this change; see
    ``do.py``'s module docstring for that gap.

    **The asks join** (design-the-water-line.md §The asks lane, rung 2).
    ``--item <id>``, repeatable, binds the immediately preceding ``--reply``
    to a warp item — one reply may answer several asks. Checked client-side
    before anything is staged, same all-or-nothing shape as the two
    contracts above: an id that doesn't resolve (``items.resolve_item``)
    refuses the whole call, and an ``--item`` with no preceding ``--reply``
    (or trailing a ``--gate``, which has no event to bind) is a pairing
    error from ``_reconstruct_do_ops``. Unlike the promise row, the write is
    **per reply, not per call** — each staged reply's own drain verdict
    gates only its own item rows in ``.asks.jsonl`` (``do.append_ask``), so
    one refused reply in a multi-``--reply`` batch never blocks another
    reply's bindings.

    **Rung 3, the inbound stamp** (design-the-water-line.md §The asks lane
    rung 3). ``--part <text>``, repeatable, binds the immediately preceding
    ``--item`` to a specific excerpt of the reply — several ``--part`` after
    one ``--item`` write several excerpt rows for it, and an ``--item`` with
    none keeps the plain two-field row rung 2 already writes. Same pairing
    discipline as ``--item``/``--reply``: a ``--part`` with no preceding
    ``--item``, or trailing a verb that isn't ``--reply``, is a pairing
    error before anything is staged.

    ``-- <command> [args…]`` (split out of argv in ``main`` before this
    parser ever sees it) runs after the verbs are staged: verdict lines move
    to stderr (so the command's own stdout stays pipeable) and the command
    replaces this process via ``os.execvp`` — argv passthrough, execvp
    semantics, never ``sh -c`` — so its stdout/stderr/exit code become
    ``brnrd do``'s own. No ``--`` -> the verdict lines are the only output,
    same as before this existed.
    """
    import os
    import sys

    from . import do as do_mod
    from . import emotes as emo

    passthrough = getattr(args, "passthrough", None)
    out = sys.stderr if passthrough else sys.stdout
    timeout = args.timeout if args.timeout is not None else do_mod.DEFAULT_TIMEOUT_SECONDS

    if getattr(args, "used_no_promise_alias", False):
        print(
            "[brnrd do] --no-promise is deprecated; use --no-follow-up",
            file=sys.stderr,
        )

    if args.mood_note and not args.mood:
        print("[brnrd do] --mood-note only applies with --mood", file=sys.stderr)
        return 1
    if args.strict and not args.mood:
        print("[brnrd do] --strict only applies with --mood", file=sys.stderr)
        return 1

    ordered_ops = getattr(args, "_do_ops", None) or []
    replies, gates, threads, pairing_error = _reconstruct_do_ops(ordered_ops)
    if pairing_error:
        print(f"[brnrd do] {pairing_error}. Nothing was staged.", file=sys.stderr)
        return 1

    # One reply can answer a burst; its sibling events are notes. Accepting
    # byte-identical bodies for several event ids made the mechanically easy
    # spelling send the same chat message once per event. Refuse that batch
    # before any file exists, and name the economy shape the caller wanted.
    duplicate_targets: dict[str, list[str]] = {}
    for event_id, body, _item_ids in replies:
        duplicate_targets.setdefault(body, []).append(event_id)
    repeated = next((ids for ids in duplicate_targets.values() if len(ids) > 1), None)
    if repeated is not None:
        print(
            "[brnrd do] identical reply body targets multiple events "
            f"({', '.join(repeated)}). Reply once and --note the sibling "
            "event(s); otherwise each --reply sends another chat message. "
            "Nothing was staged.",
            file=sys.stderr,
        )
        return 1

    # `--item` names an item that exists (design-the-water-line.md §The asks
    # lane, rung 2). Checked once for the whole batch, before anything is
    # staged — the same all-or-nothing "nothing was staged" guarantee the
    # promise-debt and live-inbox checks below already give: a binding to
    # `w-999` is worse than no binding, so it refuses the call rather than
    # silently dropping just that `--item`. `items.resolve_item` is the
    # exact-id authority `brnrd item list` itself is built on — no fuzzy
    # headline match here, unlike `_resolve_item_arg`, since a caller typing
    # a wrong id should be told the id is wrong, not have it silently
    # resolved to something else it happens to fuzzy-match.
    from . import do as do_mod

    all_item_ids = [
        item_id for _e, _b, item_bindings in replies for item_id, _parts in item_bindings
        if not isinstance(item_id, do_mod.NewItem)
    ]
    any_new_items = any(
        isinstance(item_id, do_mod.NewItem)
        for _e, _b, item_bindings in replies for item_id, _parts in item_bindings
    )
    if all_item_ids or any_new_items:
        from . import items as items_mod

        warp_root, warp_err = _item_context(create_dir=any_new_items)
        # Two failures, and only one of them is the caller's typo. With no
        # warp resolvable, `resolve_item(None, …)` answers None for *every*
        # id — so the unknown-id branch below would tell a caller its
        # correct id does not exist. Name the ambiguity instead of asserting
        # the half that happens to be cheaper to print (#792).
        if warp_err is not None:
            print(
                f"[brnrd do] --item needs the account's warp, and {warp_err}. "
                "Nothing was staged.",
                file=sys.stderr,
            )
            return 1
        unknown = sorted({
            item_id for item_id in all_item_ids
            if items_mod.resolve_item(warp_root, item_id) is None
        })
        if unknown:
            print(
                "[brnrd do] --item names an item that doesn't exist: "
                + ", ".join(unknown)
                + ". Nothing was staged.",
                file=sys.stderr,
            )
            return 1

    # The reply-debt contract: a call with any --reply must own exactly one
    # of --promise/--no-follow-up (argparse's mutually-exclusive group already
    # refuses both at once — this is the "neither given" half, which
    # argparse has no way to express since it only applies when --reply is
    # also present). Checked before anything is staged, so a refusal here
    # never half-happens.
    if replies and not (args.promise or args.no_follow_up):
        print(
            "[brnrd do] --reply needs --promise \"<what>\" or --no-follow-up "
            "— every reply either creates a promise or explicitly creates "
            "none. Nothing was staged.",
            file=sys.stderr,
        )
        return 1
    if (args.promise or args.no_follow_up) and not replies:
        print(
            "[brnrd do] --promise/--no-follow-up only apply to --reply. "
            "Nothing was staged.",
            file=sys.stderr,
        )
        return 1
    # The ask contract (his 2026-09-23 steer, design-the-ask.md §The ask at
    # the reply): every correspondent event yields at least one ask, and
    # each is a say on an existing item (`--item`) or a new one
    # (`--new-item`) — never defaulting to existing, never silently none.
    # `--no-ask <why>` is the deliberate zero, recorded. Structural gate,
    # not a config: an account with no warp has nothing to bind to, so the
    # contract does not fire there (and ad-hoc callers stay unchanged).
    if replies and not args.no_ask:
        unbound = [event_id for event_id, _b, bindings in replies if not bindings]
        if unbound:
            _warp_root, warp_err = _item_context()
            if warp_err is None:
                print(
                    "[brnrd do] --reply " + ", ".join(unbound) + " carries no ask: "
                    "bind it with --item <id> (a say on an existing item) or "
                    "--new-item \"<headline>\" (a new ask — several per event "
                    "are fine), or state the deliberate zero with --no-ask "
                    "\"<why>\". Never a default. Nothing was staged.",
                    file=sys.stderr,
                )
                return 1
    if args.no_ask and not replies:
        print("[brnrd do] --no-ask only applies to --reply. Nothing was staged.", file=sys.stderr)
        return 1

    notes = args.note or []
    link_open = str(getattr(args, "link", "") or "").strip()
    link_close = bool(getattr(args, "link_close", False))
    if link_open and not str(getattr(args, "why", "") or "").strip():
        print(
            "[brnrd do] --link requires --why. The line is the verb's whole "
            "point: a cost you have to say out loud is a plan you have to "
            "look at. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    for flag, value in (
        ("--why", getattr(args, "why", None)),
        ("--cut-at", getattr(args, "cut_at", None)),
        ("--link-item", getattr(args, "link_item", None)),
    ):
        if value and not link_open:
            print(
                f"[brnrd do] {flag} given with no --link. Nothing was written.",
                file=sys.stderr,
            )
            return 1
    if link_open and link_close:
        print(
            "[brnrd do] --link and --link-close in one call: opening a link "
            "already closes the open one. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    has_verbs = bool(
        args.mood or notes or replies or gates or threads or args.card
        or link_open or link_close
    )

    explicit_outbox = str(getattr(args, "outbox", "") or "").strip()
    if explicit_outbox:
        outbox_dir, outbox_error = _resolve_explicit_outbox(explicit_outbox)
        if outbox_error:
            print(f"[brnrd do] {outbox_error}. Nothing was staged.", file=sys.stderr)
            return 1
    else:
        outbox_dir = _wake_outbox_dir()

    if not has_verbs:
        if outbox_dir is None:
            print(
                "[brnrd do] no run outbox in this environment — pass "
                "--outbox, or run inside a daemon wake.",
                file=sys.stderr,
            )
            return 1
        payload = do_mod.read_portal_state(outbox_dir)
        if not payload:
            print(
                f"[brnrd do] no live portal-state.json under {outbox_dir}",
                file=sys.stderr,
            )
            return 1
        print(
            do_mod.format_snapshot(payload, owned_prs=do_mod.owned_pr_checks(outbox_dir)),
            file=out,
        )
        if not passthrough:
            return 0
    else:
        if outbox_dir is None:
            print(
                "[brnrd do] no run outbox in this environment — `brnrd do` "
                "stages directives into a live run's outbox; pass "
                "--outbox, or run inside a daemon wake. Nothing was "
                "written.",
                file=sys.stderr,
            )
            return 1

        # brnrd#1698 half 2: a `--reply` against an event the daemon will
        # refuse ("found ... but status=... (not pending)") used to still
        # report ✓ — the drain consumed the file, and the verdict layer
        # only ever asked "was it consumed", not "was it actually
        # deliverable". Catch the common case client-side, the same
        # before-anything-is-staged way the promise-debt check above does:
        # read this run's own `inbox.json` (what the daemon's own
        # pending-event view already reflects) and refuse the whole call —
        # not just the offending `--reply` — when any reply target reads as
        # not pending there. Fail-open by construction
        # (`do.reply_target_status` returns `None` rather than a status
        # whenever the file can't be trusted): no `inbox.json`, or an
        # ambiguous short-id match, never blocks a call this check cannot
        # actually verify.
        # Captured once, before any reply retires its target — the events
        # this call is about to answer are still `pending` in this run's own
        # `inbox.json` right now (`_pending_events_for_agent`'s full event
        # frontmatter, not a trimmed view), which is the one place their
        # correspondent/thread identity is still readable after the drain
        # takes the event off the pending list. Reused below (#1914) to
        # resolve the unread-pile echo per reply.
        live_inbox_payload = do_mod.read_live_inbox(outbox_dir)
        live_inbox_events = {
            str(ev.get("id") or ""): ev
            for ev in (live_inbox_payload.get("events") or [])
            if isinstance(ev, dict)
        }
        non_pending: list[str] = []
        for event_id, _body, _item_ids in replies:
            status = do_mod.reply_target_status(live_inbox_payload, event_id)
            if status is None or status == "pending":
                continue
            detail = f"status={status}" if status else "not found among pending events"
            non_pending.append(f"{event_id} ({detail})")
        if non_pending:
            print(
                "[brnrd do] --reply targets a non-pending event: "
                + "; ".join(non_pending)
                + " — a resident cannot re-open a closed letter with "
                "`event:`; send a bare message to the waking thread "
                "instead. Nothing was staged.",
                file=sys.stderr,
            )
            return 1

        segments: list[str] = []
        any_failed = False

        if link_open or link_close:
            seg, ok = _do_link(
                outbox_dir,
                intent=link_open,
                why=getattr(args, "why", None),
                boundary=getattr(args, "cut_at", None),
                item=getattr(args, "link_item", None),
                close=link_close,
                note=getattr(args, "link_note", None),
                rest=getattr(args, "cut_rest", None),
            )
            if seg is None:
                return 1
            segments.append(seg)
            any_failed = any_failed or not ok

        if args.mood:
            seg, ok = _do_mood(
                do_mod, emo, outbox_dir, args.mood, args.mood_note,
                strict=args.strict,
            )
            segments.append(seg)
            any_failed = any_failed or not ok

        # Stage every note/reply/gate directive first, then wait once
        # against one shared deadline (#1337, second half): the daemon's
        # drain clears the whole outbox in one heartbeat tick, so N
        # directives staged together should cost roughly one `--timeout`
        # wait, not N sequential ones. `before` is one notices snapshot
        # taken before the *first* stage — re-snapshotting per verb, the
        # way the old sequential calls did, would make an earlier verb's
        # own drain invisible to a later verb's notices diff.
        if notes or replies or gates or threads:
            before = do_mod.notices_of(do_mod.read_portal_state(outbox_dir))
            waitable = [
                _do_stage_note(do_mod, outbox_dir, event_id, i)
                for i, event_id in enumerate(notes)
            ]
            waitable += [
                _do_stage_reply(do_mod, outbox_dir, event_id, body, i)
                for i, (event_id, body, _item_ids) in enumerate(replies)
            ]
            waitable += [
                _do_stage_gate(do_mod, outbox_dir, gate_name, body, i)
                for i, (gate_name, body) in enumerate(gates)
            ]
            waitable += [
                _do_stage_thread(do_mod, outbox_dir, key, body, i)
                for i, (key, body) in enumerate(threads)
            ]
            verdicts = do_mod.await_verdict_batch(
                outbox_dir, [entry[2] for entry in waitable], before,
                timeout_seconds=timeout,
            )
            reply_verdicts = []
            reply_index = 0
            for (verb, label, _directive), (status, detail) in zip(waitable, verdicts):
                seg, ok = _do_render(verb, label, status, detail)
                segments.append(seg)
                any_failed = any_failed or not ok
                if verb == "reply":
                    reply_verdicts.append(status)
                    # The asks.jsonl write: per-reply, not per-batch — a
                    # binding for a reply that never landed is the same
                    # debt-row lie `--promise` already refuses to leave
                    # (design-the-water-line.md §The asks lane). Each
                    # reply's own drain verdict gates its own item rows, so
                    # one refused reply in a multi-`--reply` batch does not
                    # block another reply's bindings from being recorded.
                    event_id, _body, item_bindings = replies[reply_index]
                    if item_bindings and do_mod.accepted(status):
                        # rung 3 (design-the-water-line.md §The asks lane):
                        # a `--part` bound to this `--item` writes its own
                        # row (one row per excerpt) so several quotes
                        # against one item are several says, not one; an
                        # item with no `--part` keeps the old two-field row.
                        for item_id, parts in item_bindings:
                            minted = False
                            if isinstance(item_id, do_mod.NewItem):
                                # The mint rides the accepted reply, never
                                # the staging: the acknowledgment *is* the
                                # `understood` stage (design-the-ask.md),
                                # so an item exists exactly when the
                                # correspondent was told it was heard.
                                new_id = _do_mint_item(
                                    item_id.headline, event_id, args.new_item_type,
                                )
                                if new_id is None:
                                    segments.append(
                                        f"item {item_id.headline!r} ✗ mint failed"
                                    )
                                    any_failed = True
                                    continue
                                item_id, minted = new_id, True
                            if parts:
                                for part in parts:
                                    do_mod.append_ask(outbox_dir, event_id, item_id, part=part)
                                segments.append(
                                    f"item {item_id}{' minted' if minted else ''} part×{len(parts)} ✓"
                                )
                            else:
                                do_mod.append_ask(outbox_dir, event_id, item_id)
                                segments.append(f"item {item_id}{' minted' if minted else ''} ✓")
                            if not minted:
                                # The say reaches the item *file*, not only
                                # this run's `.asks.jsonl`: the dashboard
                                # reads the pushed item files and never the
                                # run's disk, so a say bound mid-thought was
                                # invisible until closeout captured the run
                                # (measured 2026-09-23: three items bound over
                                # eight hours, `says: 0` on the console).
                                for part in parts or [None]:
                                    _do_stamp_say(item_id, event_id, part)
                    if not item_bindings and args.no_ask and do_mod.accepted(status):
                        do_mod.append_no_ask(outbox_dir, event_id, args.no_ask)
                        segments.append("no ask ✓")
                    if do_mod.accepted(status):
                        # #1914: the pile echo at the moment of sending — the
                        # boundary where the choice about length is still
                        # open, not the next heartbeat's chip. Best-effort:
                        # an unresolvable identity or brr_dir renders no
                        # segment, never a failure of the reply itself.
                        seg = _do_unread_echo(
                            live_inbox_events.get(event_id), outbox_dir,
                        )
                        if seg:
                            segments.append(seg)
                    reply_index += 1

            # The promise write: one row for the whole call (never one per
            # --reply — see cmd_do's docstring), and only once every staged
            # reply's own drain verdict is OK. A refused reply must not
            # leave a debt row for a message nobody got — `--no-follow-up`
            # writes nothing by design, the explicit zero.
            # `accepted`, not `== OK`: an advisory verdict means the reply
            # *was* delivered, so the debt it promises is real. Asking for OK
            # alone would drop the blueprint row for a message that landed —
            # the same class as brnrd#1693 one call site over, and hidden
            # behind the fact that no advisory the daemon emits today names a
            # `reply` directive.
            if args.promise and reply_verdicts and all(
                do_mod.accepted(status) for status in reply_verdicts
            ):
                seg, ok = _do_promise(outbox_dir, args.promise, args.promise_count)
                segments.append(seg)
                any_failed = any_failed or not ok

        if args.card:
            seg, ok = _do_card(do_mod, outbox_dir, args.card)
            segments.append(seg)
            any_failed = any_failed or not ok

        print(" · ".join(segments), file=out)

        if not passthrough:
            return 1 if any_failed else 0

    # passthrough present (verbs or not): argv replacement, not a subprocess
    # spawn — this process becomes the command, so its stdout/stderr/exit
    # code are structurally "brnrd do's own" rather than something this
    # function has to relay.
    out.flush()
    try:
        os.execvp(passthrough[0], passthrough)
    except OSError as exc:
        print(
            f"[brnrd do] passthrough command not found: {passthrough[0]!r} "
            f"({exc})",
            file=sys.stderr,
        )
        return 127
    return 0  # pragma: no cover — unreachable: execvp never returns on success


def _item_context(*, create_dir: bool = False):
    """Resolve the account's warp directory from the current repo.

    Returns ``(warp_root, error)`` — exactly one is non-None. Read verbs
    pass ``create_dir=False`` and get an error when no warp exists;
    ``brnrd item new`` scaffolds the directory on first use (a mint is an
    act, and the first item is what brings the warp into being).
    """
    from . import account as account_mod
    from . import config as conf

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account_mod.resolve_context(repo_root, cfg, create=False)
    if ctx is None or not getattr(ctx, "enabled", False):
        return None, "no enabled account home for this repo — the warp lives there"
    surface = account_mod.work_surface_path(ctx)
    from .items import WARP_DIRNAME

    warp_root = surface / WARP_DIRNAME
    if not warp_root.is_dir():
        if not create_dir:
            return None, (
                f"no warp yet — nothing under {warp_root}. "
                "`brnrd item new` mints the first item."
            )
        warp_root.mkdir(parents=True, exist_ok=True)
    return warp_root, None


def _resolve_item_arg(warp_root, raw: str):
    """An id, or a unique case-insensitive fragment of an open item's
    headline. Returns ``(item, error)`` — ambiguity is an error, never a
    coin flip."""
    from . import items as items_mod

    raw = (raw or "").strip()
    path = items_mod.resolve_item(warp_root, raw)
    if path is not None:
        return items_mod.parse_item(path), None
    candidates = [
        item
        for item in items_mod.load_items(warp_root)
        if item.state == "open" and raw.lower() in item.headline.lower()
    ]
    if len(candidates) == 1:
        return candidates[0], None
    if not candidates:
        return None, f"nothing matches {raw!r} — not an id, not an open headline"
    names = " · ".join(f"{item.id} ({item.headline})" for item in candidates[:6])
    return None, f"{raw!r} is ambiguous: {names}"


def _resolve_goal_arg(warp_root, raw: str):
    """Same resolution as ``_resolve_item_arg``, plus the goal-only gate:
    an id/headline that resolves to a non-goal item is refused, the same
    way an unknown id is — "goal record" and "goal show" only ever touch
    ``type: goal`` files."""
    from . import items as items_mod

    item, err = _resolve_item_arg(warp_root, raw)
    if err:
        return None, err
    if item.type != items_mod.GOAL_TYPE:
        return None, f"{item.id} is a {item.type or 'untyped'} item, not a goal"
    return item, None


def cmd_item_list(args):
    from . import items as items_mod
    from . import marks as marks_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd item] {err}")
        return 0
    if getattr(args, "all", False):
        for item in items_mod.load_items(warp_root):
            mark = marks_mod.glyph(*marks_mod.item_mark(item.type, item.state))
            topics = (" [" + " ".join(item.topics) + "]") if item.topics else ""
            retired = " · retired" if item.state == "retired" else ""
            print(f"{mark} {item.id} {item.type or 'untyped'}{topics}{retired} — {item.headline}")
        return 0
    # `render_index` already puts goals in their own leading band, ahead of
    # ready/held — this list verb and the wake's composed index are the
    # same function, so they never drift (design-goal-oriented-
    # engineering.md §"the wake's composed open-items index").
    index = items_mod.render_index(warp_root)
    print(index if index else "[brnrd item] the warp is bare")
    return 0


def cmd_asks(args):
    """One screen: goals, then open warp items by last touch, stale below."""
    import json as _json

    if args.home or os.environ.get("BRNRD_HOME"):
        from .loom.runtime.verbs_asks import cmd_asks as loom_asks
        return loom_asks(args)

    from . import account as account_mod
    from . import asks as asks_mod
    from . import config as conf

    warp_root, err = _item_context()
    if err:
        print("[]" if getattr(args, "json", False) else f"[brnrd asks] {err}")
        return 0
    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    days = asks_mod.stale_after_days(cfg)
    show_all = bool(getattr(args, "all", False))
    payload = asks_mod.list_asks(
        warp_root.parent,
        runs_dir=warp_root.parent.parent / account_mod.RUNS_PATH,
        outbox_root=repo_root / ".brr" / "outbox",
        stale_after_days=days,
    )
    if getattr(args, "json", False):
        rows = asks_mod.ordered_rows(payload, include_done=show_all)
        print(_json.dumps([asks_mod.public_row(r) for r in rows], indent=2))
    else:
        print(asks_mod.render(payload, include_done=show_all))
    return 0


def cmd_item_new(args):
    import sys

    from . import items as items_mod

    warp_root, err = _item_context(create_dir=True)
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    sign = (getattr(args, "sign", None) or "").strip() or None
    if sign:
        from . import asks as asks_mod

        if not asks_mod.SIGN_RE.fullmatch(sign):
            print(
                f"[brnrd item] --sign {sign!r} is not a callsign `accept`/"
                "`reroute` can ever match (3-8 letters, no digits or "
                "hyphens). Nothing was written.",
                file=sys.stderr,
            )
            return 1
        colliding = asks_mod.resolve_sign(warp_root, sign)
        if colliding is not None:
            print(
                f"[brnrd item] --sign {sign!r} is already {colliding}'s — "
                "signs are unique across the warp. Nothing was written.",
                file=sys.stderr,
            )
            return 1
    item_id = items_mod.allocate_id(warp_root, args.item_type)
    text = items_mod.new_item_text(
        args.headline.strip(),
        item_type=args.item_type,
        topics=(args.topics or "").split() or None,
        needs=(args.needs or "").split() or None,
        advances=(args.advances or "").split() or None,
        metric=(args.metric or None),
        target=(args.target or None),
        horizon=(args.horizon or None),
        prompt=(args.prompt or None),
        refs=(args.refs or None),
        sign=sign,
        body=(args.body or None),
    )
    path = warp_root / f"{item_id}.md"
    path.write_text(text, encoding="utf-8")
    print(f"{item_id} — {path}")
    return 0


def _item_receipt_date() -> str:
    import datetime as _dt

    return _dt.date.today().isoformat()


def cmd_item_done(args):
    import os
    import sys

    from . import items as items_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    item, err = _resolve_item_arg(warp_root, args.id)
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    run_id = (args.run or os.environ.get("BRR_RUN_ID") or "").strip() or None
    if not items_mod.mark_done(item.path, date=_item_receipt_date(), run_id=run_id):
        print(
            f"[brnrd item] {item.id} is already {item.state} — a second "
            "receipt would rewrite history. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    print(f"{item.id} done — {item.headline}")
    return 0


def cmd_item_retire(args):
    import sys

    from . import items as items_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    item, err = _resolve_item_arg(warp_root, args.id)
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    if not items_mod.mark_retired(
        item.path, date=_item_receipt_date(), why=(args.why or None)
    ):
        print(
            f"[brnrd item] {item.id} is already {item.state}. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    print(f"{item.id} retired — {item.headline}")
    return 0


def cmd_item_says(args):
    """Backfill ``surface/warp/says/<evt>.md`` for every say already stamped."""
    import sys

    from . import says as says_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    counts = says_mod.backfill(warp_root, _say_repo_roots())
    print(
        f"[brnrd item says] written {counts['written']} · already home {counts['present']}"
        f" · not in any local store {counts['missing']}"
    )
    return 0


def cmd_item_stamp(args):
    """Hash the item's prose body and write ``body-version:`` to frontmatter."""
    import sys

    from . import asks as asks_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    item, err = _resolve_item_arg(warp_root, args.id)
    if err:
        print(f"[brnrd item] {err}", file=sys.stderr)
        return 1
    digest = asks_mod.stamp_body_version(warp_root, item.id)
    if digest is None:
        print(f"[brnrd item] {item.id} — stamp failed (read error)", file=sys.stderr)
        return 1
    print(f"{item.id} body-version: {digest} — {item.headline}")
    return 0


def cmd_goal_record(args):
    import sys

    from . import items as items_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    goal, err = _resolve_goal_arg(warp_root, args.id)
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    key = args.key.strip()
    if not key:
        print("[brnrd goal] key must not be empty", file=sys.stderr)
        return 1
    basis = (args.basis or "").strip() or None
    prior = next(
        (sample for sample in reversed(items_mod.active_readings(
            items_mod.load_readings(warp_root, goal.id)))
         if sample.key == key),
        None,
    )
    if prior is not None:
        standing_basis = items_mod.reading_basis(prior)
        if basis is None:
            print(
                f"[brnrd goal] standing basis for {key}: {standing_basis}",
                file=sys.stderr,
            )
        elif basis != standing_basis:
            print(
                f"[brnrd goal] warning: standing basis for {key} is "
                f"{standing_basis}; given basis is {basis}; the Δ will be refused",
                file=sys.stderr,
            )
    reading = items_mod.append_reading(
        warp_root,
        goal.id,
        key,
        args.value,
        source=(args.source or "").strip(),
        note=(args.note or None),
        basis=basis,
    )
    source_note = f" via {reading.source}" if reading.source else ""
    print(f"{goal.id} {reading.key} = {items_mod.format_value(reading.value)}{source_note} ({reading.ts})")
    return 0


def cmd_goal_withdraw(args):
    import sys

    from . import items as items_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    goal, err = _resolve_goal_arg(warp_root, args.id)
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    key = args.key.strip()
    target_ts = args.timestamp.strip()
    why = args.why.strip()
    if not why:
        print(
            "[brnrd goal] withdraw needs --why. Withdrawing a reading is a "
            "decision, not a default; nothing was written.",
            file=sys.stderr,
        )
        return 1
    rows = items_mod.load_readings(warp_root, goal.id)
    matching = [
        row for row in rows
        if isinstance(row, items_mod.Reading) and row.key == key and row.ts == target_ts
    ]
    if not matching:
        print(
            f"[brnrd goal] no reading for {key} at {target_ts}. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    already = any(
        isinstance(row, items_mod.ReadingWithdrawal)
        and row.key == key and row.withdrawn_ts == target_ts
        for row in rows
    )
    if already:
        print(
            f"[brnrd goal] {key} at {target_ts} is already withdrawn. Nothing was written.",
            file=sys.stderr,
        )
        return 1
    withdrawal = items_mod.append_reading_withdrawal(
        warp_root, goal.id, key, target_ts, why=why
    )
    print(f"{goal.id} {key} at {target_ts} withdrawn ({withdrawal.ts})")
    return 0


def cmd_goal_show(args):
    import sys

    from . import items as items_mod

    warp_root, err = _item_context()
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    goal, err = _resolve_goal_arg(warp_root, args.id)
    if err:
        print(f"[brnrd goal] {err}", file=sys.stderr)
        return 1
    print(f"{goal.id} — {goal.headline}")
    spine = " ".join(
        f"{label}: {value}"
        for label, value in (
            ("metric", goal.metric), ("target", goal.target), ("horizon", goal.horizon)
        )
        if value
    )
    if spine:
        print(spine)
    readings = items_mod.load_readings(warp_root, goal.id)
    if not readings:
        print("no readings yet")
        return 0
    summary = items_mod.reading_summary(readings)
    withdrawals = items_mod.reading_withdrawal_counts(readings)
    for key in sorted(set(summary) | set(withdrawals)):
        if key not in summary:
            count = withdrawals[key]
            plural = "" if count == 1 else "s"
            print(f"{key}: no active samples · {count} withdrawal{plural}")
            continue
        info = summary[key]
        if info.delta is not None:
            delta = f" (Δ{items_mod.format_delta(info.delta)} vs previous)"
        elif info.basis_mismatch:
            delta = " (Δ refused: basis differs from previous sample)"
        else:
            delta = ""
        sample_plural = "" if info.count == 1 else "s"
        withdrawal = ""
        if key in withdrawals:
            count = withdrawals[key]
            withdrawal_plural = "" if count == 1 else "s"
            withdrawal = f" · {count} withdrawal{withdrawal_plural}"
        print(
            f"{key}: {items_mod.format_value(info.latest.value)}{delta} "
            f"· {info.count} sample{sample_plural} "
            f"· min {items_mod.format_value(info.min)} · max {items_mod.format_value(info.max)}"
            f"{withdrawal}"
        )
    return 0


def _home_root_context():
    """Resolve the account home root from the current repo.

    Returns ``(home_root, error)`` — exactly one is non-None. Mirrors
    ``_item_context``: the queue and the envoy registry are account
    organs, so no enabled account home means neither exists here.
    """
    from . import account as account_mod
    from . import config as conf

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account_mod.resolve_context(repo_root, cfg, create=False)
    if ctx is None or not getattr(ctx, "enabled", False):
        return None, "no enabled account home for this repo"
    return account_mod.context_home_root(ctx), None


def _queue_item_line(item) -> str:
    status = str(item.get("status") or "?")
    from . import marks as marks_mod

    # a letter that arrived is sent, not processed yet; answered, noted or dropped, something came of it
    mark = marks_mod.glyph("letter", "sent" if status == "arrived" else "processed")
    source = str(item.get("source") or "?")
    author = str(item.get("author") or "")
    who = f" {author}" if author else ""
    kind = str(item.get("kind") or "")
    kind_s = f" [{kind}]" if kind else ""
    body = " ".join(str(item.get("body") or "").split())
    if len(body) > 80:
        body = body[:77] + "…"
    return f"{mark} {item.get('id')} {source}{who}{kind_s} {status} — {body}"


def cmd_queue_list(args):
    import sys

    from . import envoys as envoys_mod

    home_root, err = _home_root_context()
    if err:
        print(f"[brnrd queue] {err}", file=sys.stderr)
        return 1
    items = envoys_mod.list_items(home_root, status=getattr(args, "status", None))
    if not items:
        arrived = envoys_mod.list_items(home_root, status=envoys_mod.QUEUE_OPEN_STATUS)
        scope = f"status={args.status} " if getattr(args, "status", None) else ""
        print(f"[brnrd queue] no {scope}items ({len(arrived)} arrived in the drawer)")
        return 0
    for item in items:
        print(_queue_item_line(item))
    return 0


def cmd_queue_show(args):
    import sys

    from . import envoys as envoys_mod

    home_root, err = _home_root_context()
    if err:
        print(f"[brnrd queue] {err}", file=sys.stderr)
        return 1
    path = envoys_mod.queue_dir(home_root) / f"{args.id}.md"
    if not path.is_file():
        print(f"[brnrd queue] no item {args.id}", file=sys.stderr)
        return 1
    print(path.read_text(encoding="utf-8"), end="")
    return 0


def cmd_queue_record(args):
    import sys

    from . import envoys as envoys_mod

    home_root, err = _home_root_context()
    if err:
        print(f"[brnrd queue] {err}", file=sys.stderr)
        return 1
    if bool(args.body) == bool(args.body_file):
        print("[brnrd queue] exactly one of --body / --body-file", file=sys.stderr)
        return 2
    if args.body_file:
        body = (
            sys.stdin.read()
            if args.body_file == "-"
            else Path(args.body_file).read_text(encoding="utf-8")
        )
    else:
        body = args.body
    meta: dict[str, object] = {}
    for pair in args.meta:
        if "=" not in pair:
            print(f"[brnrd queue] --meta wants KEY=VALUE, got {pair!r}", file=sys.stderr)
            return 2
        key, value = pair.split("=", 1)
        meta[key.strip()] = value.strip()
    try:
        path = envoys_mod.record(home_root, args.channel, body, **meta)
    except ValueError as exc:
        print(f"[brnrd queue] {exc}", file=sys.stderr)
        return 2
    print(f"[brnrd queue] recorded {path.stem}")
    return 0


def cmd_queue_close(args):
    import sys

    from . import envoys as envoys_mod

    home_root, err = _home_root_context()
    if err:
        print(f"[brnrd queue] {err}", file=sys.stderr)
        return 1
    if args.verb == "dropped" and not args.why:
        print("[brnrd queue] dropped needs --why", file=sys.stderr)
        return 2
    try:
        envoys_mod.close(home_root, args.id, args.verb, why=args.why)
    except ValueError as exc:
        print(f"[brnrd queue] {exc}", file=sys.stderr)
        return 1
    print(f"[brnrd queue] {args.id} → {args.verb}")
    return 0


def cmd_envoy_list(args):
    import sys

    from . import envoys as envoys_mod

    home_root, err = _home_root_context()
    if err:
        print(f"[brnrd envoy] {err}", file=sys.stderr)
        return 1
    rows = envoys_mod.list_envoys(home_root)
    if not rows:
        print(
            "[brnrd envoy] no envoys — the registry is "
            f"{envoys_mod.envoys_dir(home_root)}"
        )
        return 0
    for row in rows:
        state = "on " if row.get("enabled") else "off"
        platform = str(row.get("platform") or "?")
        handle = str(row.get("handle") or "?")
        policy = str(row.get("policy") or envoys_mod.DEFAULT_POLICY)
        print(f"{state} {row['slug']} · {platform} {handle} · policy: {policy}")
    return 0


def cmd_kb(args):
    from . import account as account_mod
    from . import config as conf
    from . import knowledge

    if args.query == "migrate":
        from . import kb_migrate

        if not getattr(args, "repo_path", None):
            print("[brnrd kb migrate] requires a source repo path")
            return 1
        repo_root = Path(args.repo_path).expanduser().resolve()
        cfg = conf.load_config(repo_root)
        ctx = account_mod.resolve_context(repo_root, cfg, create=False)
        report = kb_migrate.migrate(
            repo_root, account_mod.context_home_root(ctx),
            account_mod.repo_label(repo_root, cfg), apply=bool(getattr(args, "apply", False)),
        )
        for line in report.lines():
            print(f"[brnrd kb migrate] {line}")
        return 1 if report.conflicts else 0
    if getattr(args, "repo_path", None):
        print("[brnrd kb] a repo path requires 'kb migrate'")
        return 1
    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    # Resolve read-only first: `brnrd kb` is a read, never an act that means
    # to create a home. `create=False` never scaffolds a project/account
    # home (nor the `.brnrd-kb` checkout below), only reports which one
    # `resolve_context` would pick and why (#1193) — a read that used to
    # silently mint an empty project home and then report cleanly on it,
    # indistinguishable from a genuinely empty, real kb.
    resolved_ctx = account_mod.resolve_context(repo_root, cfg, create=False)
    if args.query == "mount":
        applying = bool(getattr(args, "apply", False))
        report = knowledge.ensure_mount(
            repo_root, account_mod.context_home_root(resolved_ctx),
            account_mod.repo_label(repo_root, cfg), apply=applying,
        )
        for line in report.lines(applying=applying):
            print(f"[brnrd kb mount] {line}")
        return 1 if report.refusal else 0
    if getattr(args, "apply", False):
        print("[brnrd kb] --apply requires 'kb mount' or 'kb migrate'")
        return 1
    reason = account_mod.resolution_reason(resolved_ctx, repo_root)
    checkout = knowledge.mounted_kb_dir(repo_root)
    if checkout is None:
        checkout = knowledge.ensure_checkout(repo_root, cfg, create=False)

    if not args.query:
        from . import kb_health
        kb_dir = knowledge.active_kb_dir(repo_root, cfg)
        # `active_kb_dir` documents None as a *finding* — "this repo has no kb
        # at all yet" — but `compute_graph_stats(root, None)` reads the same
        # value as "unspecified" and quietly defaults to ``repo_root / "kb"``
        # (kb_health.py, `kb_dir.resolve() if kb_dir is not None else ...`).
        # One value, two meanings, meeting at this call site: passing the None
        # straight through converts "there is no kb here" into a confident
        # report about a different directory. Refuse instead.
        if kb_dir is None:
            print("[brnrd kb] no kb resolved for this root — nothing to report")
            print(f"[brnrd kb] repo root: {repo_root} — {reason}")
            print(f"[brnrd kb] checkout: {checkout}")
            return 1
        stats = kb_health.compute_graph_stats(repo_root, kb_dir)
        report = kb_health.format_graph_stats(stats)
        # A zero-page kb renders as the empty string. Printing that and
        # returning 0 is a silent success — strictly worse than the `exit 2`
        # this command replaced, which at least said something was wrong.
        if not report.strip():
            print(f"[brnrd kb] kb dir holds no pages: {kb_dir} — {reason}")
            return 1
        # Name the directory that was walked. There are several plausible
        # knowledge roots for one repo — the account-scoped home, a
        # project-scoped home, the `.brnrd-kb` checkout clone, a committed
        # `kb/` — and which one wins depends on where this command was run
        # from. A wake comparing this report against the page counts in its own
        # kb-health block cannot reconcile the two unless the report says which
        # corpus it walked. One line, and the ambiguity stops being a
        # twenty-minute investigation. The reason (account-linked vs. project
        # fallback) says *why* that corpus, not just which (#1193).
        print(f"[brnrd kb] graph for: {kb_dir} — {reason}")
        print(report)
        return 0

    hits = knowledge.search(repo_root, args.query, cfg, limit=args.limit)
    if not hits:
        print(f"[brnrd kb] no matches for {args.query!r}")
        print(f"[brnrd kb] checkout: {checkout} — {reason}")
        return 1
    for hit in hits:
        rel = hit.path
        try:
            rel = hit.path.relative_to(repo_root)
        except ValueError:
            pass
        print(f"{hit.source}: {rel}:{hit.line_no}: {hit.line}")
    return 0


def _notes_age(mtime: float | None) -> str:
    """``mtime`` as a coarse "how long since anyone wrote here"."""
    import time

    if not mtime:
        return "—"
    delta = max(0.0, time.time() - mtime)
    for size, unit in ((86400.0, "d"), (3600.0, "h"), (60.0, "m")):
        if delta >= size:
            return f"{int(delta // size)}{unit} ago"
    return "just now"


def _notes_verdicts(findings: list) -> dict[str, list]:
    """Group findings by the surface filename they name.

    A finding's ``target`` leads with the file it is about
    (``pitfalls.md § …``, ``workflow.md §Autonomy``,
    ``surface/ledger/decisions.md``), so the map can put a verdict on the
    row it belongs to without the checks having to know the registry's key
    names. Anything that matches no row is still printed — under
    ``unattributed``, never dropped, because a finding filtered out of a
    map reads exactly like a clean surface.

    The key is the target's **path suffix**, not its basename. Two
    registered surfaces are called ``index.md`` (``surface/index.md`` and
    the kb's), so a basename key paints one surface's finding onto the
    other's row and makes a healthy surface exit non-zero.
    """
    out: dict[str, list] = {}
    for finding in findings:
        head = str(finding.target).split(" ")[0].split("§")[0].strip()
        out.setdefault(head.strip("/"), []).append(finding)
    return out


def _notes_match_verdicts(resolved, verdicts: dict[str, list]) -> list:
    """The findings belonging to one resolved surface row.

    A target matches when a resolved path *ends with* it as a whole path
    segment — ``surface/index.md`` matches
    ``…/home/surface/index.md`` and not ``…/knowledge/repos/x/index.md``.
    """
    candidates = [p.as_posix() for p in resolved.paths]
    candidates.append(resolved.surface.path_hint)
    hits: list = []
    for head, findings in verdicts.items():
        if not head:
            continue
        if any(c == head or c.endswith("/" + head) for c in candidates):
            hits.extend(findings)
    return hits


def cmd_notes(args):
    """``brnrd notes`` — the map, one surface, or the checks in full.

    Three shapes, one verb, matching the three questions a resident
    actually asks about its own note surfaces:

    - bare — **the map**: every registered surface, what is on disk for
      it, how it rides a wake, and its check verdict. The answer to
      "which of these am I even maintaining, and is any of it broken?"
    - ``<surface>`` — that surface's grammar, its readers, its budget
      rule, and its current findings. The answer to "what shape does this
      file want *before* I write into it" — which is the whole problem
      this verb exists for: a resident that writes the wrong key gets
      silence, not an error.
    - ``check`` — the same checks the wake preflight runs, printed in
      full rather than wake-sized.

    ``--json`` on any of the three. The map's per-block byte costs come
    from the same contract manifest the wake builds, so a cost printed
    here is the cost a wake pays, not an estimate of one.
    """
    import json as json_mod

    from . import account as account_mod
    from . import config as conf
    from . import notes, notes_preflight

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    target = args.surface

    if target == "check":
        # Read-only resolution, same contract as `brnrd kb` (#1193):
        # `create=False` never scaffolds a home, and the reason names
        # whether the surfaces below are an account-linked home's or a
        # project-path fallback's — the two render identically otherwise,
        # and a freshly-would-be-created fallback answering "no findings"
        # is not the same claim as an account's "no findings".
        resolved_ctx = account_mod.resolve_context(repo_root, cfg, create=False)
        reason = account_mod.resolution_reason(resolved_ctx, repo_root)
        findings, scope = notes_preflight.scan_scoped(repo_root, cfg)
        if args.json:
            # The scope rides the JSON too. A consumer reading a bare `[]`
            # cannot tell "healthy" from "read nothing", and that is the
            # whole defect this shape exists to close.
            print(json_mod.dumps({
                "scope": {
                    "located": scope.located,
                    "registered": scope.registered,
                    "unresolved_roots": list(scope.unresolved_roots),
                },
                "resolution": reason,
                "findings": [
                    {"type": f.type, "target": f.target,
                     "severity": f.severity, "description": f.description}
                    for f in findings
                ],
            }, indent=2))
            return 0 if not findings else 1
        # **Never a bare "clean".** A clean verdict is a claim about the
        # surfaces that were actually read, so it always carries how many
        # that was — and it is not clean at all when a root went missing,
        # which `check_roots` has already turned into a finding above.
        print(f"[brnrd notes] {scope.line()} — {reason}")
        if not findings:
            print("[brnrd notes] no findings on the surfaces above")
            return 0
        for finding in findings:
            print(finding.render())
        return 1

    resolved, _roots = notes.resolve_with_roots(repo_root, cfg)
    findings, scope = notes_preflight.scan_scoped(repo_root, cfg)
    verdicts = _notes_verdicts(findings)

    if target:
        row = next((r for r in resolved if r.surface.key == target), None)
        if row is None:
            keys = ", ".join(r.surface.key for r in resolved)
            print(f"[brnrd notes] no surface named {target!r}")
            print(f"[brnrd notes] known: {keys}")
            return 1
        return _print_one_surface(row, _notes_match_verdicts(row, verdicts),
                                  json_mod, as_json=args.json)

    return _print_notes_map(
        repo_root, resolved, verdicts, findings, scope, json_mod,
        as_json=args.json,
    )


def _print_one_surface(row, hits, json_mod, *, as_json: bool) -> int:
    surface = row.surface
    if as_json:
        print(json_mod.dumps({
            "key": surface.key, "root": surface.root,
            "role": surface.role, "grammar": surface.grammar,
            "parser": surface.parser, "readers": list(surface.readers),
            "lifetime": surface.lifetime, "budget": surface.budget,
            "rides": surface.rides, "traits": list(surface.traits),
            "paths": [str(p) for p in row.paths], "bytes": row.bytes,
            "findings": [
                {"type": f.type, "severity": f.severity,
                 "target": f.target, "description": f.description}
                for f in hits
            ],
        }, indent=2))
        return 1 if hits else 0

    print(f"{surface.key} — {surface.role}")
    print(f"  root      {surface.root} ({surface.lifetime})")
    print(f"  path      {surface.path_hint}")
    for path in row.paths:
        print(f"            {path}")
    if row.note:
        print(f"  note      {row.note}")
    if not row.paths:
        print("            (nothing on disk here — not itself a finding)")
    print(f"  bytes     {row.bytes:,}   last write {_notes_age(row.mtime)}")
    print(f"  grammar   {surface.grammar}")
    if surface.parser:
        print(f"  parsed by {surface.parser}")
    print(f"  readers   {', '.join(surface.readers)}")
    print(f"  budget    {surface.budget or '—  (no ceiling)'}")
    print(f"  rides     {surface.rides or '—  (read on demand, never injected)'}")
    if surface.traits:
        print(f"  traits    {', '.join(surface.traits)}")
    print()
    if not hits:
        print("  verdict   clean")
        return 0
    print("  verdict   " + f"{len(hits)} finding(s)")
    for finding in hits:
        print(f"  {finding.render()}")
    return 1


def _print_notes_map(
    repo_root, resolved, verdicts, findings, scope, json_mod, *, as_json: bool,
) -> int:
    from . import notes

    if as_json:
        print(json_mod.dumps({
            "scope": {
                "located": scope.located,
                "registered": scope.registered,
                "unresolved_roots": list(scope.unresolved_roots),
            },
            "surfaces": [
                {
                    "key": r.surface.key, "root": r.surface.root,
                    "path_hint": r.surface.path_hint,
                    "paths": [str(p) for p in r.paths],
                    "bytes": r.bytes, "mtime": r.mtime,
                    "rides": r.surface.rides,
                    "grammar": r.surface.grammar,
                    "parser": r.surface.parser,
                    "findings": len(_notes_match_verdicts(r, verdicts)),
                }
                for r in resolved
            ],
            "findings": [
                {"type": f.type, "severity": f.severity, "target": f.target}
                for f in findings
            ],
        }, indent=2))
        return 1 if findings else 0

    # The block costs, measured once from the manifest the wake itself
    # builds. Reported per *block* rather than smeared across the rows that
    # feed it — several surfaces share one budget, and splitting a shared
    # number between them would invent precision nobody measured.
    costs: dict[str, int] = {}
    try:
        from . import prompts

        _keyed, contracts, _whole = prompts._build_injected_blocks_with_contracts(
            repo_root
        )
        costs = {c.block_key: c.bytes for c in contracts if c.present}
    except Exception:
        pass

    unresolved = notes.unresolvable_keys()
    if unresolved:
        print(f"[brnrd notes] registry entries with no resolver: "
              f"{', '.join(unresolved)}")

    attributed: set[int] = set()
    header = f"{'surface':<18} {'bytes':>9}  {'last write':<11} {'rides':<18} {'?':<3} grammar"
    for root in notes.ROOT_ORDER:
        rows = [r for r in resolved if r.surface.root == root]
        if not rows:
            continue
        print(f"\n── {root} — {notes.ROOT_BLURBS.get(root, '')}")
        print(header)
        for row in rows:
            hits = _notes_match_verdicts(row, verdicts)
            attributed.update(id(f) for f in hits)
            worst = ""
            if hits:
                rank = {"error": "!!", "warning": "!", "info": "?"}
                worst = min(
                    (rank.get(f.severity, "?") for f in hits),
                    key=lambda mark: {"!!": 0, "!": 1, "?": 2}[mark],
                )
            size = f"{row.bytes:,}" if row.paths else "—"
            print(
                f"{row.surface.key:<18} {size:>9}  "
                f"{_notes_age(row.mtime):<11} {row.surface.rides or '—':<18} "
                f"{worst:<3} {row.surface.grammar.splitlines()[0][:70]}"
            )

    # A finding that matched no row is printed here rather than dropped.
    # Filtered out, it would read exactly like a clean surface — which is
    # the failure this whole verb exists to end.
    orphans = [f for f in findings if id(f) not in attributed]
    if orphans:
        print("\n── findings not attributable to a registered surface")
        for finding in orphans:
            print(f"  {finding.render()}")

    if costs:
        print("\n── what those blocks cost this wake (shared per block, "
              "not per surface)")
        for key in ("dominion", "work-surface", "recent-activity",
                    "knowledge-sources", "kb-health", "notes-health"):
            if key in costs:
                print(f"  {key:<20} {costs[key]:>9,} B")

    # The denominator, always. A row rendered `—` is a surface that did not
    # resolve, and a reader who takes the absence of a mark for health has
    # been misled by a table that looked complete.
    print(
        f"\n{scope.line()} · {len(findings)} finding(s) — "
        "`brnrd notes check` for detail, `brnrd notes <surface>` for one "
        "surface's grammar and readers"
    )
    return 1 if findings else 0


def _fmt_duration(seconds: object, *, none_label: str = "-") -> str:
    if seconds is None:
        return none_label
    try:
        secs = int(float(seconds))
    except (TypeError, ValueError):
        return "-"
    mins, sec = divmod(secs, 60)
    if mins:
        return f"{mins}m{sec:02d}s"
    return f"{sec}s"


def _format_portal_state(payload: dict) -> str:
    run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
    attention = (
        payload.get("attention")
        if isinstance(payload.get("attention"), dict) else {}
    )
    inbound = payload.get("inbound") if isinstance(payload.get("inbound"), dict) else {}
    outbound = (
        payload.get("outbound")
        if isinstance(payload.get("outbound"), dict) else {}
    )
    budget = payload.get("budget") if isinstance(payload.get("budget"), dict) else {}
    card = payload.get("card") if isinstance(payload.get("card"), dict) else {}
    resources = (
        payload.get("resources")
        if isinstance(payload.get("resources"), dict) else {}
    )
    lines = [
        "[brnrd portal state] "
        f"run={run.get('id') or '-'} "
        f"event={run.get('event_id') or '-'} "
        f"phase={run.get('phase') or '-'} "
        f"attempt={run.get('attempt') or '-'} "
        f"token={payload.get('change_token') or '-'}",
        "attention: "
        f"{attention.get('pending_event_count', 0)} pending event(s), "
        f"{attention.get('pending_outbox_file_count', 0)} pending outbox file(s)",
        "delivery: "
        f"current={outbound.get('replies_current', 0)} "
        f"other={outbound.get('replies_other', 0)} "
        f"outbound={outbound.get('outbound_messages', 0)}"
        + ("" if outbound.get("any_sent") else "  ⚠ nothing sent yet"),
        "budget: "
        f"elapsed={_fmt_duration(budget.get('elapsed_seconds'), none_label='-')}",
    ]
    if resources:
        # Three-state honesty: a 'known' facet shows its value; an 'absent' or
        # 'unimplemented' one names the state and its reason so the gaps read as
        # data, not as a flat "unavailable". Projects from the shared facet
        # schema so this view can never drift from the woven line / JSON.
        from . import facets

        lines.append(
            "resources: "
            + " | ".join(
                f"{spec.label}={facets.facet_value(resources.get(spec.key))}"
                for spec in facets.FACETS
            )
        )
    card_text = str(card.get("text") or "").strip()
    if card_text:
        lines.append(f"card: {card_text.splitlines()[0][:160]}")
    events = inbound.get("events") if isinstance(inbound.get("events"), list) else []
    if events:
        lines.append("pending events:")
        for ev in events:
            if not isinstance(ev, dict):
                continue
            summary = str(ev.get("summary") or "").strip()
            lines.append(
                f"- {ev.get('id') or '-'} {ev.get('source') or '-'}: {summary[:200]}"
            )
    pending_files = outbound.get("pending_outbox_files")
    if isinstance(pending_files, list) and pending_files:
        lines.append("pending outbox files: " + ", ".join(map(str, pending_files)))
    return "\n".join(lines)


def cmd_vibe_runner(args):
    from . import vibe_runner

    raise SystemExit(vibe_runner.main())


def cmd_grok_runner(args):
    from . import grok_runner

    raise SystemExit(grok_runner.main())


def cmd_runners_list(args):
    """List the unified runner catalog — the one projection for all consumers.

    Uses ``runner.available_runner_catalog()`` as the authoritative source,
    the same projection the wake prompt and dashboard spool rack consume.
    Every profile is shown; unavailable ones (Shell not on PATH, or auth env
    missing) are marked with ✗.  Stale entries (freshness_date > 30 days)
    are flagged.  A ★ marks the currently resolved runner.

    ``--all`` is accepted for backwards-compat but is now a no-op: unavailable
    profiles are always included (with marks) by the unified projection.
    """
    import json as _json
    import sys

    from . import runner as runner_mod

    repo_root = _maybe_repo_root()

    current_runner: str | None = None
    current_runner_err: str | None = None
    try:
        if repo_root:
            current_runner = runner_mod.resolve_runner(repo_root)
    except Exception as exc:  # noqa: BLE001
        current_runner_err = str(exc)

    catalog = runner_mod.available_runner_catalog(repo_root, selected=current_runner)

    if getattr(args, "json", False):
        print(_json.dumps({
            "current_runner": current_runner,
            "current_runner_error": current_runner_err,
            "profiles": catalog,
        }, indent=2, sort_keys=True))
        return 0

    # ── Text output ──────────────────────────────────────────────────
    if current_runner_err and not current_runner:
        print(f"[brnrd runners] note: could not resolve current runner — "
              f"{current_runner_err}", file=sys.stderr)

    available_count = sum(1 for r in catalog if r.get("available"))
    stale_count = sum(1 for r in catalog if r.get("stale"))
    stale_note = f", {stale_count} stale" if stale_count else ""
    print(
        f"runner catalog — {len(catalog)} profile(s), "
        f"{available_count} available{stale_note}  "
        "(★ = selected, ✓ = available, ✗ = unavailable, ⚠ = stale):"
    )

    if not catalog:
        print("  (none — install claude or codex, or declare runners.md profiles)")
        return 0

    for row in catalog:
        is_current = row.get("selected") or row.get("name") == current_runner
        sel_mark = "★" if is_current else " "
        avail = "✓" if row.get("available") else "✗"
        stale_mark = " ⚠" if row.get("stale") else ""
        name = str(row.get("name") or "")
        shell = str(row.get("shell") or "")
        model = str(row.get("model") or "—")
        if row.get("pin"):
            model = f"{model} (pin:{row['pin']})"
        cls = str(row.get("class") or "—")
        cost = row.get("cost_rank")
        cost_str = f"rank={cost}" if cost is not None else "rank=—"
        parts = [
            f"{sel_mark} {avail} {name:<28}",
            f"{shell:<8}",
            f"{model:<28}",
            f"{cls:<10}",
            cost_str,
        ]
        extras = []
        if row.get("freshness_date"):
            extras.append(f"fresh={row['freshness_date']}{stale_mark.strip()}")
        if row.get("hooks"):
            extras.append(f"hooks={row['hooks']}")
        if row.get("quota_source"):
            extras.append(f"quota={row['quota_source']}")
        if row.get("availability") not in (None, "available"):
            extras.append(row["availability"])
        if row.get("feed_state") in {"last-known", "expired", "not-listed"}:
            extras.append(f"feed={row['feed_state']}")
        if extras:
            parts.append(f"  [{', '.join(extras)}]")
        print("  " + "  ".join(parts))

    if stale_count:
        print(f"\n  ⚠ {stale_count} stale profile(s) — run `brnrd runners doctor` for details")

    return 0


def cmd_runners_doctor(args):
    """Check runner catalog health: stale cores, missing shells, auth issues.

    Prints a summary of health issues found in the catalog.  Exit code 0 when
    clean; 1 when warnings are present.
    """
    import sys

    from . import runner as runner_mod

    repo_root = _maybe_repo_root()
    catalog = runner_mod.available_runner_catalog(repo_root)

    issues: list[str] = []

    stale = [r for r in catalog if r.get("stale")]
    if stale:
        issues.append(f"stale cores ({len(stale)}):")
        for r in stale:
            issues.append(
                f"  {r['name']} — fresh={r.get('freshness_date', '?')} "
                f"(shell={r.get('shell')}, model={r.get('model')})"
            )

    unavail = [r for r in catalog if not r.get("available")]
    if unavail:
        issues.append(f"unavailable profiles ({len(unavail)}):")
        for r in unavail:
            issues.append(
                f"  {r['name']} — {r.get('availability', 'unknown')} "
                f"(shell={r.get('shell')})"
            )

    idle_sleep_warning = runner_mod.idle_sleep_doctor_warning()
    if idle_sleep_warning:
        issues.append(idle_sleep_warning)

    if not issues:
        print("brnrd runners doctor: catalog is healthy ✓")
        return 0

    print("brnrd runners doctor: issues found", file=sys.stderr)
    for line in issues:
        print(f"  {line}", file=sys.stderr)
    return 1


def cmd_bench_scenarios(args):
    from . import bench

    for scenario in bench.SCENARIOS.values():
        followups = f", {len(scenario.followups)} follow-up(s)" if scenario.followups else ""
        print(f"{scenario.name:<16} probes: {', '.join(scenario.probes)}{followups}")
        print(f"{'':<16} {scenario.description}")
    return 0


def cmd_bench_run(args):
    import dataclasses

    from . import bench

    scenario = bench.SCENARIOS.get(args.scenario)
    if scenario is None:
        print(f"[brnrd] unknown scenario '{args.scenario}' — see `brnrd bench scenarios`")
        return 2
    if args.timeout:
        scenario = dataclasses.replace(scenario, timeout_seconds=args.timeout)
    if args.config:
        overrides: dict[str, str] = {}
        for item in args.config:
            key, sep, value = item.partition("=")
            if not sep:
                print(f"[brnrd] bad --config {item!r} — expected KEY=VALUE")
                return 2
            overrides[key.strip()] = value.strip()
        scenario = dataclasses.replace(
            scenario, config={**scenario.config, **overrides},
        )
    root = (
        Path(args.root).expanduser().resolve()
        if args.root
        else bench.default_root(scenario.name, args.shell)
    )
    print(f"[brnrd] bench: {scenario.name} @ {args.shell} → {root}")
    print("[brnrd] bench: spawning sandbox daemon (spends real runner quota)…")
    transcript, results = bench.run_scenario(scenario, shell=args.shell, root=root)
    passed = sum(1 for r in results if r.passed)
    for r in results:
        mark = "✓" if r.passed else "✗"
        print(f"  {mark} {r.name}: {r.detail}")
    status = "TIMED OUT — " if transcript.timed_out else ""
    print(f"[brnrd] bench: {status}{passed}/{len(results)} probes ✓")
    print(f"[brnrd] bench: report → {root / 'report.md'}")
    print(f"[brnrd] bench: transcript → {root / 'transcript.md'}")
    return 0 if passed == len(results) else 1


def cmd_bench_boot(args):
    from . import bench

    scenario_path = Path(args.scenario).expanduser().resolve()
    try:
        scenario = bench.load_boot_scenario(scenario_path)
    except (ValueError, OSError) as exc:
        print(f"[brnrd] bench boot: bad scenario {scenario_path}: {exc}")
        return 2

    prompts_dirs = [Path(p).expanduser().resolve() for p in args.prompts_dirs]
    for pd in prompts_dirs:
        if not pd.is_dir():
            print(f"[brnrd] bench boot: --prompts {pd} is not a directory")
            return 2

    out_dir = Path(args.out).expanduser().resolve()
    repo_root = _repo_root()

    print(
        f"[brnrd] bench boot: {scenario.name} x {len(args.runners)} runner(s) "
        f"x {len(prompts_dirs)} prompt set(s) → {out_dir}"
    )
    print("[brnrd] bench boot: dispatching real ad-hoc runs (spends real runner quota)…")
    rows = bench.run_boot_matrix(
        scenario, args.runners, prompts_dirs, out_dir, repo_root,
        timeout_seconds=args.timeout,
    )
    all_passed = True
    for row in rows:
        mark = "✓" if row["first_divergence"] is None else "✗"
        print(
            f"  {mark} {row['runner']} x {row['prompts']}: "
            f"{row['passed']}/{row['total']} "
            f"(first divergence: {row['first_divergence'] or 'none'})"
        )
        if row["first_divergence"] is not None:
            all_passed = False
    print(f"[brnrd] bench boot: summary → {out_dir / 'summary.md'}")
    return 0 if all_passed else 1


def cmd_portal_state(args):
    import json
    import sys

    path = _portal_state_path(args.path)
    payload, _token, error = _read_portal_state(path)
    if payload is None:
        if error and path is not None:
            print(
                f"[brnrd portal state] could not read {path}: {error}",
                file=sys.stderr,
            )
            return 2
        print(
            "[brnrd portal state] no live portal-state.json found "
            "(run inside a daemon wake or pass --path)",
            file=sys.stderr,
        )
        return 1
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(_format_portal_state(payload))
    return 0


def cmd_portal_facets(args):
    """List the boundary facet catalogue for an operator.

    The schema is always printable (it is defined in code, not in a run), so
    this works outside a wake and answers "what are the implemented facets?".
    Inside a wake — or with ``--path`` — it also folds in the live status of
    each facet from ``portal-state.json``, answering "which are populated now?".
    """
    import json
    import sys

    from . import facets

    resources = None
    path = _portal_state_path(args.path)
    if path is not None:
        payload, _token, _error = _read_portal_state(path)
        if isinstance(payload, dict):
            res = payload.get("resources")
            resources = res if isinstance(res, dict) else None

    rows = facets.describe_facets(resources)
    if args.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0

    live = resources is not None
    header = "[brnrd portal facets] boundary facet catalogue"
    print(header + (" (with live status)" if live else " (schema only)"))
    for row in rows:
        flag = "required" if row["required"] else "optional"
        head = f"  {row['label']} [{row['kind']}, {flag}]"
        if live:
            status = row.get("status") or "unimplemented"
            value = row.get("value") or status
            head += f" — {status}: {value}"
        print(head)
        print(f"      {row['fills']}")
    if not live:
        print(
            "\n  no live run detected — run inside a daemon wake or pass "
            "--path to also see which facets are populated right now."
        )
    return 0


#: How long one ``brnrd await`` call may block before it returns
#: ``pending`` on its own terms. **Not a brnrd protocol number** — the older
#: 15s ceiling was justified by "a long blocking call is a blind stretch",
#: and that argument dies with the collapsed verb: the only things that
#: would want to interrupt this run are the very things that *resolve* the
#: wait, so a blocking call returns the moment one arrives. What actually
#: bounds a call is the Shell's own per-tool-call cap, which is the CLI's
#: problem, not something a resident should reason about — so this keys off
#: the Shell reported on ``BRR_RUNNER`` and sits under *that* Shell's own cap
#: with margin, so the call ends by returning an answer rather than by being
#: killed mid-wait.
#:
#: Measured: claude's Bash tool ends a call at 10 minutes — 9m20s (560s), counted from the call start
#: leaves 20s of margin, up from the old one-size-fits-all 480s (8 min),
#: which was under-using two full minutes of claude's own budget every
#: single slice. Codex's own per-call cap is unmeasured here — named rather
#: than guessed at; key it into the table below the day it is measured.
#: ``480.0`` stays as the conservative fallback for codex and any Shell name
#: this CLI has not seen. The runner catalog (``runner_select.RunnerProfile``)
#: carries no call-cap field yet — when it does, prefer reading it there over
#: this table so a profile-level override does not require a CLI release.
_AWAIT_SLICE_CEILING_BY_SHELL: dict[str, float] = {
    "claude": 560.0,
}
_AWAIT_SLICE_CEILING_SECONDS = 480.0


def _await_slice_ceiling_seconds(shell: str | None = None) -> float:
    """This call's own block ceiling, keyed off the Shell running it.

    *shell* defaults to ``BRR_RUNNER`` (the flavour the daemon stamps into
    every wake's environment, e.g. ``claude`` / ``codex``) so a bare call at
    a live boundary picks the right number without the caller naming it.
    An unset or unrecognized shell falls back to the prior one-size-fits-all
    default rather than guessing a larger number for an unmeasured Shell.
    """
    slug = shell if shell is not None else os.environ.get("BRR_RUNNER") or ""
    return _AWAIT_SLICE_CEILING_BY_SHELL.get(
        slug.strip().lower(), _AWAIT_SLICE_CEILING_SECONDS
    )

#: How often the slice re-reads ``portal-state.json``. Cheap: a local file
#: read. The daemon's own evaluation tick runs independently, so a
#: resolution landing mid-sleep is reported on the next read with no extra
#: round trip.
_AWAIT_POLL_INTERVAL_SECONDS = 1.0

#: Every this many polls the lease re-parses ``portal-state.json`` even when
#: its stat stamp did not move — a floor under the stat gate, not the path.
_AWAIT_FORCED_READ_POLLS = 30

#: Floor for the budget-derived default, so a run in its last seconds still
#: arms something the daemon can evaluate at least once.
_AWAIT_MIN_TIMEOUT_SECONDS = 30.0


def _await_default_timeout(payload: dict) -> float | None:
    """The run's own remaining budget, as the default ceiling — or ``None``.

    The daemon already knows how long this run has left; asking the resident
    to restate it is the same mistake ``spawn:<id>`` was — enumerating what
    the daemon already tracks. The daemon caps the arming again on its side
    against the hard budget ceiling (and says so via an ``advisory`` notice),
    so this is a default, not a promise.

    No readable budget (an ad-hoc ``--outbox`` caller, a portal-state file
    without a budget block, or simply a run with no configured
    ``runner.timeout_seconds`` — this account's own case) used to fall back
    to a fixed 30-minute ceiling on the theory that "a wait with no ceiling
    is a hang." It isn't: this wait resolves on any pending event on every
    heartbeat, and a configured hard cap still bounds it when one exists.
    No budget to default from ⇒ no ceiling — the seat stays open.
    """
    budget = payload.get("budget") if isinstance(payload.get("budget"), dict) else {}
    total = budget.get("budget_seconds")
    elapsed = budget.get("elapsed_seconds")
    try:
        remaining = float(total) - float(elapsed)
    except (TypeError, ValueError):
        return None
    return max(_AWAIT_MIN_TIMEOUT_SECONDS, remaining)


def _await_continued_timeout(previous: dict) -> float | None:
    """Seconds left on a *standing* arming — or ``None``.

    ``pending`` is this **call's** ceiling, never the wait's: the daemon's
    arming is still up, with its own deadline, and *call again* continues the
    same vigil. Re-deriving the default from the run's remaining budget on
    each re-call silently re-arms it longer every time — a deliberate
    12-minute hold becomes hours by the third call, with nothing on any
    surface saying so.

    Inheriting is not a convenience; it is the verb's own design rule applied
    to its own re-call. ``spawn:<id>`` died because it asked the caller to
    restate what the daemon already tracks (#1187), and the deadline is
    tracked — it is in ``portal-state.json`` before this process starts. An
    explicit ``--timeout`` still wins: that is the caller deliberately
    re-arming, which is a different act from continuing.

    ``None`` here means "nothing to continue" — no standing arming, an
    already-resolved one, or a deadline that has quietly expired without
    the daemon marking it resolved yet — and the caller's own ``or``
    fallback to the budget-derived default is correct for all three: there
    is genuinely nothing standing worth continuing.

    A standing arming with an **explicit no-deadline** (a prior
    ``timeout: none``) is a fourth case, and it is *not* handled here:
    ``cmd_await`` intercepts it before ever calling this function, because
    only the call site has enough context (the standing-arming check itself)
    to tell "no deadline because open-ended" apart from "no deadline because
    nothing is standing" — the two things this function's own ``None``
    cannot distinguish. Falling through to the default for an open-ended
    wait would silently put a ceiling back on it every re-call.
    """
    if not previous.get("armed") or previous.get("resolved"):
        return None
    raw = previous.get("deadline")
    if not isinstance(raw, str):
        return None
    from datetime import datetime, timezone

    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    import time as _time

    remaining = parsed.timestamp() - _time.time()
    return remaining if remaining > 0 else None


def _await_parse_timeout(raw: str) -> float | None:
    """``30m`` / ``1h30m`` / a bare number of seconds → seconds, or ``None``."""
    from . import schedule as schedule_mod

    parsed = schedule_mod.parse_duration(raw)
    if parsed is not None:
        return parsed
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _paused_outbox_dir(args, verb: str) -> "tuple[Path | None, int | None]":
    """Shared ``--outbox``/wake-env resolution for ``resume``/``drop``.

    Returns ``(outbox_dir, None)`` on success or ``(None, exit_code)`` after
    printing the same error shape :func:`cmd_await` uses.
    """
    import sys

    explicit_outbox = str(getattr(args, "outbox", "") or "").strip()
    if explicit_outbox:
        outbox_dir, outbox_error = _resolve_explicit_outbox(explicit_outbox)
        if outbox_error:
            print(f"[brnrd {verb}] {outbox_error}", file=sys.stderr)
            return None, 1
    else:
        outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            f"[brnrd {verb}] no run outbox in this environment — pass "
            "--outbox, or run inside a daemon wake.",
            file=sys.stderr,
        )
        return None, 1
    return outbox_dir, None


def cmd_resume(args):
    """``brnrd resume [pid]`` — SIGCONT a paused live tool child, or all of them.

    Reads ``.paused.json`` from this run's own outbox (or ``--outbox``) and
    resumes the matching pid(s), clearing them from the record. No daemon
    round-trip: the record already names the real OS pid, and
    :mod:`brr.pause` (the daemon's own signal primitives) is what this calls
    directly.
    """
    from . import pause as pause_mod

    outbox_dir, err = _paused_outbox_dir(args, "resume")
    if err is not None:
        return err
    resumed = pause_mod.resume_pids(outbox_dir, only_pid=args.pid)
    if not resumed:
        if args.pid is not None:
            print(f"[brnrd resume] pid {args.pid} is not in the paused record")
        else:
            print("[brnrd resume] nothing paused")
        return 0
    print(
        f"[brnrd resume] resumed {len(resumed)} process(es): "
        f"{pause_mod.describe_paused(resumed)}"
    )
    return 0


def cmd_drop(args):
    """``brnrd drop [pid]`` — give up on a paused call.

    SIGCONT then SIGTERM immediately, SIGKILL any survivor after a 5s
    grace. Same record semantics as :func:`cmd_resume` — the operator's
    "stop waiting on this one" word.
    """
    from . import pause as pause_mod

    outbox_dir, err = _paused_outbox_dir(args, "drop")
    if err is not None:
        return err
    dropped = pause_mod.drop_pids(outbox_dir, only_pid=args.pid)
    if not dropped:
        if args.pid is not None:
            print(f"[brnrd drop] pid {args.pid} is not in the paused record")
        else:
            print("[brnrd drop] nothing paused")
        return 0
    print(
        f"[brnrd drop] dropped {len(dropped)} process(es): "
        f"{pause_mod.describe_paused(dropped)}"
    )
    return 0


def cmd_hud(args):
    """``brnrd hud`` — print this run's HUD: the bar line, ``--json``, or ``--produce``.

    The default is the chip's bar line rendered by the hooks' own renderer from
    the same :class:`brr.hud.HUD` object ``--json`` prints, so the verb and the
    chip cannot drift. Exit 1 when there is no portal to read (outside a wake,
    or before the daemon's first write).
    """
    import sys

    from . import hud as hud_mod

    if getattr(args, "topic", None):
        return _hud_topic(args)
    if args.outbox:
        outbox_dir, error = _resolve_explicit_outbox(args.outbox)
        if error:
            print(error, file=sys.stderr)
            return 1
    else:
        outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "brnrd hud: no run outbox — run it inside a wake "
            "(BRR_OUTBOX_DIR / BRR_PORTAL_STATE) or pass --outbox DIR",
            file=sys.stderr,
        )
        return 1
    path = Path(outbox_dir) / hud_mod.PORTAL_STATE_NAME
    current = hud_mod.HUD.load(path)
    if current is None:
        print(
            f"brnrd hud: no readable {hud_mod.PORTAL_STATE_NAME} at {path} — "
            "the daemon writes it on the run's first heartbeat",
            file=sys.stderr,
        )
        return 1
    if args.json:
        sys.stdout.write(current.to_json())
    elif args.produce:
        print(hud_mod.render_produce(current))
    elif getattr(args, "card", False):
        print(_hud_card_halves(Path(outbox_dir), current.to_dict()))
    else:
        print(hud_mod.render_bar(current, outbox_dir=Path(outbox_dir)))
    return 0


def _hud_card_halves(outbox_dir: Path, payload: dict) -> str:
    """``brnrd hud --card`` — the two halves the frame would write, read-only.

    The frame's half is rebuilt with :func:`brr.card_frame.build_ledger` from
    the same sources the heartbeat reads: this portal, the run's
    ``produce.jsonl`` (under the ``.brr`` dir the outbox lives in),
    ``.relics.jsonl`` and the live ``inbox.json`` events. Two differences from
    the daemon's pass, named: the heddles are the portal's (the heartbeat
    passes the ones it has just lit), and finished strands are every pending
    return — the "since your last card write" cut lives on the run's meta,
    which only the daemon holds. ``## Said`` is printed as the card holds it:
    its rows come from the delivery record, not from anything this verb reads.
    """
    import json

    from . import card_frame, hud as hud_mod

    card_path = outbox_dir / card_frame.CARD_NAME
    try:
        card_text = card_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        card_text = ""
    run_id = str((payload.get("run") or {}).get("id") or "")
    brr_dir = outbox_dir.parent.parent
    try:
        live = json.loads((outbox_dir / "inbox.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        live = {}
    events = [e for e in (live.get("events") or []) if isinstance(e, dict)] if isinstance(live, dict) else []
    produce_rows = hud_mod.read_produce_ledger(brr_dir, run_id)
    relics = card_frame._read_jsonl(outbox_dir / ".relics.jsonl")
    try:
        forge = json.loads((brr_dir / "forge-pr-state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        forge = {}
    forge_rows = [r for r in (forge.get("prs") or []) if isinstance(r, dict)] if isinstance(forge, dict) else []
    facts = card_frame.gather_facts(produce_rows=produce_rows, relics=relics, forge_prs=forge_rows)
    lines = card_frame.build_ledger(
        payload,
        produce_rows=produce_rows,
        relics=relics,
        events=events,
        merged=card_frame.ledger_merges(
            facts, card_text=card_text, produce_rows=produce_rows, relics=relics,
            meta={"branch_name": (payload.get("run") or {}).get("branch")}, run_id=run_id,
        ),
    )
    weaver, _ = card_frame.card_halves(card_text)
    said_span = card_frame._section_span(card_text, "## Said")
    said = card_text[said_span[0]:said_span[1]].strip("\n") if said_span else ""
    frame = card_frame.render_ledger(lines)
    ledger_note = "" if lines else "\n(nothing to project — the frame writes no heading on a card without one)"
    out = [
        "── the weaver's half (as .card holds it) ──",
        weaver or "(empty)",
        "",
        "── the frame's half (as the frame would write it now) ──",
        frame + ledger_note,
    ]
    if said:
        out += ["", said]
    return "\n".join(out)


def _hud_topic(args) -> int:
    """``brnrd hud --topic <slug> [--since <span>] [--kinds a,b] [--depth d]``
    — read-only: the rendering ``topic: show`` delivers for the same query,
    printed whole (the 24 KB inline cap is the ask event's, not a terminal's;
    ``bench:`` has no flag here because this verb never writes)."""
    import sys

    from . import account
    from . import config as conf
    from . import gitops
    from . import topic_show

    parts = [str(args.topic or "").strip()]
    since = getattr(args, "since", None)
    kinds = getattr(args, "kinds", None)
    depth = getattr(args, "depth", None)
    if since is not None:
        parts.append(f"since {since}")
    if kinds is not None:
        parts.append(f"kinds: {kinds}")
    if depth is not None:
        parts.append(f"depth: {depth}")
    query = topic_show.parse_query(" ".join(parts))
    if isinstance(query, str):
        print(f"brnrd hud: --topic {' '.join(parts)!r} — {query}", file=sys.stderr)
        return 1
    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)
    home = account.context_home_root(ctx)
    brr_dir = gitops.shared_brr_dir(repo_root)
    inbox_dirs = [brr_dir / "inbox"]
    try:
        inbox_dirs.append(ctx.dispatch_inbox)
    except AttributeError:
        pass
    print(topic_show.render(
        home, query.slug, since=query.since, inbox_dirs=inbox_dirs, runs_dirs=[brr_dir / "runs"],
        kinds=query.kinds, depth=query.depth,
    ), end="")
    return 0


def cmd_await(args):
    """``brnrd await`` — block until the daemon has something for this run.

    The whole surface, and deliberately: no positional arguments, no
    condition flags, nothing to forget and nothing to typo. "Wake me when
    something arrives" is the entire meaning — a message, a dispatched child
    finishing, a schedule firing; all of them reach a run as pending events.
    ``--file`` is a footnote for the one thing the daemon genuinely cannot
    observe (an external CI run, a human dropping a file); it *adds* a
    resolution trigger and can never narrow the wait, so omitting it gives
    the correct default rather than a broken wait. That asymmetry is why it
    survives where ``spawn:<id>`` did not (#959, #1187).

    One call does three things in one boundary:

    1. stages the ``await:`` directive — porcelain over the same outbox
       grammar ``brnrd do`` already wraps, not a second channel;
    2. **reports its own arming verdict**, by diffing ``notices`` exactly the
       way ``brnrd do`` does. That is what kills #1187 by construction: a
       directive that fails to arm fails in the call that made it, instead of
       leaving a stale ``resolved: true`` in place looking like an answer;
    3. **holds a lease** (move 2c): watches ``portal-state.json`` until the
       daemon resolves the wait (``event`` / ``condition`` / ``timeout`` /
       ``park``) or the lease ceiling passes (``--ceiling``, at most
       ``await_verb.LEASE_MAX_SECONDS``; default
       ``await_verb.LEASE_DEFAULT_SECONDS``, the cache-warm length). The
       Shell's per-call kill deadline is honoured only as far as it is
       *known* — stamped by the pre-tool hook into
       ``await_verb.CALL_CAP_ENV`` — and falls back to the per-Shell slice
       when it is not. Either early return is ``pending``, and *call again*
       is the entire instruction. Every return leaves
       ``await_verb.LEASE_RECORD_FILE`` for the next boundary's chip.

    The daemon does the evaluating, on its own heartbeat, whether or not
    this command is running — that is what makes this a listening wait
    rather than a sleeping one.
    """
    import json
    import sys
    import time

    from . import await_verb
    from . import do as do_mod

    explicit_outbox = str(getattr(args, "outbox", "") or "").strip()
    if explicit_outbox:
        outbox_dir, outbox_error = _resolve_explicit_outbox(explicit_outbox)
        if outbox_error:
            print(f"[brnrd await] {outbox_error}", file=sys.stderr)
            return 1
    else:
        outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd await] no run outbox in this environment — `brnrd await` "
            "holds a live run; pass --outbox, or run inside a daemon wake.",
            file=sys.stderr,
        )
        return 1

    payload = do_mod.read_portal_state(outbox_dir)
    if not payload:
        print(
            f"[brnrd await] no live portal-state.json under {outbox_dir}",
            file=sys.stderr,
        )
        return 1

    previous = payload.get("await") if isinstance(payload.get("await"), dict) else {}
    previous_generation = previous.get("generation")

    requested_ceiling = None
    if getattr(args, "ceiling", None) is not None:
        requested_ceiling = _await_parse_timeout(str(args.ceiling))
        if requested_ceiling is None or requested_ceiling <= 0:
            print(
                f"[brnrd await] --ceiling {args.ceiling!r} is not a positive "
                "duration (e.g. 30m, 2h, 90s, or a bare number of seconds)",
                file=sys.stderr,
            )
            return 1
    lease_seconds = await_verb.lease_ceiling(
        payload.get("budget") if isinstance(payload.get("budget"), dict) else None,
        requested_ceiling,
    )

    if args.timeout is not None:
        timeout_seconds = _await_parse_timeout(str(args.timeout))
        if timeout_seconds is None or timeout_seconds <= 0:
            print(
                f"[brnrd await] --timeout {args.timeout!r} is not a positive "
                "duration (e.g. 30m, 1h30m, 90s, or a bare number of seconds)",
                file=sys.stderr,
            )
            return 1
    elif previous.get("initiative_default"):
        # The heartbeat recomputes this default against live pace and activity.
        # Do not turn its projected deadline into an explicit timeout on re-arm.
        timeout_seconds = None
    elif (
        previous.get("armed")
        and not previous.get("resolved")
        and previous.get("deadline") is None
    ):
        # A standing, unresolved arming with an explicit *no* deadline (a
        # prior `timeout: none`) — continues open. Checked before the
        # `_await_continued_timeout` fallback below because that function's
        # own `None` is ambiguous (no standing arming at all vs. one with no
        # deadline); only *this* call site holds enough context — the
        # standing-arming check itself — to tell the two apart, so it must
        # decide here rather than falling through to a budget re-derivation
        # that would silently put a ceiling back on an open-ended wait.
        timeout_seconds = None
    else:
        # A bare re-call *continues* the standing vigil at its own deadline;
        # nothing standing (or nothing left of it — resolved, absent, or an
        # expired deadline) falls through to the budget-derived default.
        timeout_seconds = (
            _await_continued_timeout(previous) or _await_default_timeout(payload)
        )

    before = do_mod.notices_of(payload)
    call_started = time.monotonic()
    staged = do_mod.stage_await(
        outbox_dir, timeout_seconds=timeout_seconds, file_path=args.file,
        initiative_default=args.timeout is None and timeout_seconds is None,
    )
    status, detail = do_mod.await_verdict(
        outbox_dir, staged, before, ("await",),
        timeout_seconds=do_mod.DEFAULT_TIMEOUT_SECONDS,
    )
    if status == do_mod.ADVISORY:
        # The directive armed — e.g. the daemon capped the requested
        # timeout to this run's own budget ceiling — and the notice is an
        # FYI riding along, not a refusal. Say it, then fall through to the
        # same wait an OK verdict takes (brnrd#1693's verdict layer applies
        # here too, not only to `brnrd do`).
        print(f"[brnrd await] armed (advisory: {detail})", file=sys.stderr)
    elif not do_mod.accepted(status):
        # The arming verdict, in the call that armed it. `failed` = the
        # daemon refused/dropped the directive and named it in a notice;
        # `unarmed` = the drain never consumed the file, so nothing is
        # waiting on anything. Neither is a wait, and neither is reported as
        # one.
        outcome = "failed" if status == do_mod.FAILED else "unarmed"
        result = {"outcome": outcome, "detail": detail or "still queued"}
        if args.json:
            print(json.dumps(result))
        else:
            print(f"[brnrd await] ✗ not armed — {result['detail']}", file=sys.stderr)
        return 1

    def _emit(state: dict, outcome: str, *, returned_on: str | None = None) -> int:
        result = {
            "outcome": outcome,
            "which": state.get("which"),
            "deadline": state.get("deadline"),
        }
        if outcome == "timeout" and state.get("initiative"):
            result["initiative"] = True
        if outcome == "pending":
            # Why this call returned without an answer: `ceiling` = the lease
            # ran its full length; `shell_cap` = the Shell would have killed
            # the call first (no hook stamp, or a cap under the lease). The
            # wait stands either way — `call again` continues it.
            result["returned_on"] = returned_on
        if outcome == "park":
            # design-the-seat-that-never-quits.md §machinery slice 3:
            # holding has cost more than a boot — the daemon resolved this
            # wait with its own outcome rather than the caller's. The ratio
            # rides `state` (``daemon._hold_ratio_facet`` stamps it onto the
            # await projection precisely so this print never has to reach
            # into a second file for it).
            result["ratio"] = state.get("ratio")
        slept = time.monotonic() - lease_started
        result["slept_seconds"] = round(slept, 3)
        # The chip's one-time `slept … · woke: …` segment reads this at the
        # next boundary — the lease emitted none of its own.
        await_verb.write_lease_record(
            outbox_dir,
            generation=state.get("generation"),
            slept_seconds=slept,
            outcome=returned_on if outcome == "pending" and returned_on else outcome,
        )
        if args.json:
            print(json.dumps(result))
        elif outcome == "park":
            ratio = result["ratio"]
            ratio_text = f"{ratio:.1f}" if isinstance(ratio, (int, float)) else "?"
            print(
                f"[brnrd await] parking — holding has cost {ratio_text}·boot; "
                "end the turn and the seat parks (anything addressed to it "
                "resumes it)"
            )
        elif outcome == "pending" and returned_on == "ceiling":
            print(
                "[brnrd await] pending — lease ceiling "
                f"{await_verb.format_slept(lease_seconds)} reached; the wait "
                "still stands — call again"
            )
        else:
            tail = f" ({result['which']})" if result["which"] else ""
            note = " — call again" if outcome == "pending" else ""
            if result.get("initiative"):
                note = " — initiative"
            print(f"[brnrd await] {outcome}{tail}{note}")
        return 0

    # The lease (move 2c): hold until the daemon resolves the wait or the
    # lease ceiling passes. The only earlier return is the Shell's own kill
    # deadline, and that is known only when the pre-tool hook stamped the
    # timeout it gave this call (`await_verb.CALL_CAP_ENV`); no stamp ⇒ the
    # per-Shell slice this command always used.
    #
    # Both count from the *call's* start, not from the arm: the staging +
    # drain-verdict wait above (up to 30s under a busy daemon) is inside the
    # Shell's per-call cap too. Measured 2026-09-06 20:1xZ: 580s from the arm
    # + a 30s drain wait = the claude Bash tool killing the call at 10m
    # instead of it returning `pending`.
    lease_started = time.monotonic()
    stamped_cap = await_verb.call_cap_seconds(dict(os.environ))
    if stamped_cap is not None:
        call_bound = max(
            1.0, stamped_cap - await_verb.CALL_CAP_MARGIN_SECONDS,
        )
    else:
        call_bound = _await_slice_ceiling_seconds()
    if lease_seconds <= call_bound:
        deadline, returned_on = call_started + lease_seconds, "ceiling"
    else:
        deadline, returned_on = call_started + call_bound, "shell_cap"

    state_path = outbox_dir / do_mod.PORTAL_STATE_NAME
    last_stamp = None
    state: dict = {}
    polls = 0
    while True:
        # A stat per poll, a parse only when the daemon rewrote the file (the
        # heartbeat replaces it atomically, so the inode/mtime move) — plus a
        # full re-read every `_AWAIT_FORCED_READ_POLLS` as a safety net for a
        # filesystem with coarse mtimes.
        try:
            info = state_path.stat()
            stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        if stamp != last_stamp or polls % _AWAIT_FORCED_READ_POLLS == 0:
            last_stamp = stamp
            read = do_mod.read_portal_state(outbox_dir).get("await")
            state = read if isinstance(read, dict) else {}
        polls += 1
        # Generation-gated: a portal-state file written *before* this tick's
        # drain still carries the previous call's sticky-resolved outcome,
        # and reporting that as this wait's answer is the very stale-answer
        # failure this command exists to end.
        fresh = state.get("generation") != previous_generation
        if fresh and state.get("resolved"):
            return _emit(state, str(state.get("outcome") or "event"))
        if time.monotonic() >= deadline:
            return _emit(state, "pending", returned_on=returned_on)
        time.sleep(_AWAIT_POLL_INTERVAL_SECONDS)


def cmd_cut(args):
    """``brnrd cut FILE`` — stage the bolt, read the daemon's verdict back.

    Sibling of ``do``/``await`` in shape: stage the declaration, wait for
    the daemon's own drain to consume it, and report the verdict in the
    same call — ``accepted`` / ``bounced — <named diff>`` / ``queued``.
    Exit 0 only on ``accepted``, matching the porcelain contract in
    ``docs/portals.md``.
    """
    import sys

    from . import do as do_mod

    explicit_outbox = str(getattr(args, "outbox", "") or "").strip()
    if explicit_outbox:
        outbox_dir, outbox_error = _resolve_explicit_outbox(explicit_outbox)
        if outbox_error:
            print(f"[brnrd cut] {outbox_error}. Nothing was written.", file=sys.stderr)
            return 1
    else:
        outbox_dir = _wake_outbox_dir()
    if outbox_dir is None:
        print(
            "[brnrd cut] no run outbox in this environment — `brnrd cut` "
            "stages this run's completion declaration; pass --outbox, or "
            "run inside a daemon wake. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    file_path = Path(args.file)
    if not file_path.is_file():
        print(f"[brnrd cut] {args.file!r} is not a file", file=sys.stderr)
        return 1

    timeout = args.timeout if args.timeout is not None else do_mod.DEFAULT_TIMEOUT_SECONDS
    before = do_mod.notices_of(do_mod.read_portal_state(outbox_dir))
    staged, stage_error = do_mod.stage_cut(outbox_dir, file_path)
    if staged is None:
        print(f"[brnrd cut] ✗ {stage_error}", file=sys.stderr)
        return 1

    status, detail = do_mod.await_verdict(
        outbox_dir, staged, before, ("cut",),
        timeout_seconds=timeout, source_file=staged.name,
    )
    if do_mod.accepted(status):
        # A drain verdict of OK-or-advisory only means the directive was
        # consumed with no *refusal* notice naming it — it is not proof the
        # accept branch's own
        # `task.meta["bolt"]` write has reached this run's portal-state.json
        # yet (the same intra-tick race `await_verdict` already grace-polls
        # for, applied to a different facet — #1221). Confirm the bolt
        # facet actually landed before ever printing "accepted".
        bolt_facet = do_mod.await_bolt_facet(outbox_dir)
        if bolt_facet is None:
            print(
                "[brnrd cut] ? unconfirmed — no bolt facet after "
                f"{int(do_mod.BOLT_GRACE_SECONDS)}s; check notices",
                file=sys.stderr,
            )
            return 1
        # An annotated accept (cap-3 forced) exits 0 like a clean one — the
        # bolt stands either way — but the daemon's dissent must be visible
        # in the same call, not only in the delivered body.
        annotated = int(bolt_facet.get("annotated") or 0)
        # Name where the bolt lands (his 2026-08-08 ask: the interface must
        # explain itself) — a resident reading "accepted" otherwise has no
        # way to know what surface should change, and the first bolt night
        # produced a misdiagnosis for exactly that reason.
        where = (
            "bolt rides state.md + the run ledger; the dashboard's summons "
            "strip and cloth lane pick it up on the next mirror tick"
        )
        if annotated:
            print(
                f"[brnrd cut] accepted, annotated — {annotated} check(s) "
                f"unresolved; the daemon's dissent rides the delivered body. {where}"
            )
        else:
            print(f"[brnrd cut] accepted — {where}")
        return 0
    if status == do_mod.QUEUED:
        print(f"[brnrd cut] ? {detail or 'still queued'}", file=sys.stderr)
        return 1
    print(f"[brnrd cut] bounced — {detail}", file=sys.stderr)
    return 1


def cmd_hook(args):
    import sys

    from . import hooks

    phase = str(args.phase or "").strip()
    if phase not in hooks.PHASES:
        print("{}", end="")
        return 0
    return hooks.main(phase)


def cmd_statusline(args):
    from . import statusline

    return statusline.main()


def cmd_close_check(args):
    """Report close keywords GitHub would act on. Exit 1 when any fire.

    The exit code is the point: a run about to `gh pr create --body-file x.md`
    can gate on `brnrd close-check x.md` in the same command line. Coverage
    here is opt-in — nothing forces a hand-`gh` path through it — which is
    stated plainly rather than dressed up as enforcement (#839).
    """
    import json as _json
    import sys as _sys
    import subprocess as _subprocess

    if args.path in ("-", ""):
        text = _sys.stdin.read()
        label = "<stdin>"
    else:
        path = Path(args.path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            print(f"[brnrd close-check] {e}")
            return 2
        label = str(path)

    findings = closekeyword.check(text, channel=args.channel)
    refs = closekeyword.extract_close_refs(text, channel=args.channel)

    # When --resolve is requested, look up the state of each ref.
    #
    # #1433 — the whole point of this command is that a verdict must not read
    # as a safety clearance it did not earn, so the lookup's *failure* wording
    # is as load-bearing as its success wording. `NOT_FOUND` says "this ref
    # does not exist", which a reader takes as *harmless*. An unauthenticated
    # `gh`, a missing `gh`, the wrong working directory, a rate limit or a dead
    # network all exit non-zero too — and answering `NOT_FOUND` to any of them
    # is a confident lie in the optimistic direction about a live open issue.
    # Driven, 2026-08-17, against two genuinely OPEN issues: an empty
    # `GH_CONFIG_DIR` reported `NOT_FOUND` for both, and so did running from a
    # directory outside the repo.
    #
    # So `NOT_FOUND` is claimed only when gh says *that specific thing*
    # ("Could not resolve to an issue or pull request with the number of N");
    # every other non-zero exit is `UNKNOWN`. A remedy is part of a
    # diagnostic's truth claim: cannot tell which case ⇒ name the ambiguity,
    # never the confident branch.
    ref_states = {}
    if args.resolve and refs:
        for ref in refs:
            cmd = ["gh", "issue", "view", ref.ref, "--json", "state"]
            if args.repo:
                # Without this, gh resolves against the *working directory's*
                # repo — so the same body checked from two places can get two
                # answers, and neither says which repo it answered about.
                cmd += ["--repo", args.repo]
            try:
                result = _subprocess.run(
                    cmd, capture_output=True, text=True, timeout=5,
                )
                if result.returncode == 0:
                    state_data = _json.loads(result.stdout)
                    ref_states[ref.ref] = state_data.get("state", "UNKNOWN")
                elif "could not resolve to an issue" in (result.stderr or "").lower():
                    ref_states[ref.ref] = "NOT_FOUND"
                else:
                    ref_states[ref.ref] = "UNKNOWN"
            except Exception:
                ref_states[ref.ref] = "UNKNOWN"

    if args.json:
        refs_data = [
            {
                "ref": r.ref,
                "line_number": r.line_number,
                **({"state": ref_states.get(r.ref)} if args.resolve else {}),
            }
            for r in refs
        ]
        print(_json.dumps({
            "ok": not findings,
            "source": label,
            "channel": args.channel,
            "findings": [
                {
                    "rule": f.rule,
                    "line_number": f.line_number,
                    "line": f.line,
                    "headline": f.headline,
                    "remedies": list(f.remedies),
                }
                for f in findings
            ],
            "close_refs": refs_data,
        }))
        return 1 if findings else 0

    if findings:
        print(closekeyword.render(findings, channel=args.channel))
        return 1

    # No findings: display what will be closed
    if refs:
        print(f"[brnrd close-check] {label}: will close {len(refs)} issue(s) ({args.channel})")
        for ref in refs:
            state_suffix = ""
            if args.resolve:
                state = ref_states.get(ref.ref, "UNKNOWN")
                state_suffix = f" ({state})"
            print(f"  Closes #{ref.ref}{state_suffix}")
    else:
        print(f"[brnrd close-check] {label}: no close keywords ({args.channel})")
    return 0


def cmd_review(args):
    import json as _json

    from .diffense import pack as pack_mod
    from .diffense import prbody

    path = Path(args.pack)
    try:
        loaded = pack_mod.load_pack(path)
    except pack_mod.PackError as e:
        if args.json:
            print(_json.dumps({"ok": False, "error": str(e)}))
        else:
            print(f"[brnrd review] {e}")
        return 2

    if args.pr_title:
        print(prbody.pr_title(loaded, fallback=args.fallback_title or path.stem))
        return 0

    if args.pr_body:
        render_url = args.render_url
        pack_url = None
        if args.relay and not render_url:
            from .diffense import gist
            render_base_url = args.render_base_url or _diffense_render_base_url()
            if gist.renderer_shell_available(render_base_url):
                published = gist.create_pack_gist(
                    loaded, repo=_diffense_current_repo()
                )
                if published is not None:
                    render_url = gist.render_url(
                        published.raw_url,
                        base_url=render_base_url,
                    )
                    pack_url = published.html_url
            if not render_url:
                brr_dir = _maybe_brr_dir()
                if brr_dir is not None:
                    from .gates import cloud
                    if cloud.is_configured(brr_dir):
                        candidate = cloud.relay_pack(brr_dir, loaded)
                        if candidate and gist.review_url_available(candidate):
                            render_url = candidate
        print(prbody.project_pr_body(loaded, render_url=render_url, pack_url=pack_url))
        return 0

    if not args.check:
        print("[brnrd review] pass `--check`, `--pr-title`, or `--pr-body` "
              "(the local render/serve surface is a follow-up)")
        return 0

    repo_root = _maybe_repo_root()
    issues = pack_mod.check_pack(loaded, repo_root=repo_root)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level == "warning"]

    if args.json:
        print(_json.dumps(
            {
                "ok": not errors,
                "errors": len(errors),
                "warnings": len(warnings),
                "issues": [i.__dict__ for i in issues],
            },
            indent=2,
        ))
    else:
        for issue in issues:
            print(f"  {issue.format()}")
        n_cards = len(loaded.get("cards") or [])
        scope = "against repo" if repo_root else "structure-only (no repo)"
        print(f"[brnrd review] {path.name}: {n_cards} cards, "
              f"{len(errors)} error(s), {len(warnings)} warning(s) — {scope}")
    return 1 if errors else 0


def _diffense_render_base_url() -> str:
    from .diffense import gist

    repo_root = _maybe_repo_root()
    if repo_root is not None:
        from . import config as conf

        cfg = conf.load_config(repo_root)
        value = cfg.get("diffense.render_base_url", cfg.get("diffense_render_base_url"))
        if isinstance(value, str) and value.strip():
            return value.strip()
    return gist.DEFAULT_RENDER_BASE_URL


def _diffense_current_repo() -> str | None:
    repo_root = _maybe_repo_root()
    if repo_root is None:
        return None
    from . import gitops
    from .gates.github import parse_origin_url

    remote = gitops.default_remote(repo_root)
    if not remote:
        return None
    url = gitops.remote_url(repo_root, remote)
    return parse_origin_url(url or "")


def cmd_auth(args):
    gate_mod = _load_gate(args.gate)
    gate_mod.auth(_brr_dir())


def cmd_bind(args):
    from . import account
    from . import config as conf

    repo_root = _repo_root_from_arg(args.repo)
    cfg = dict(conf.load_config(repo_root))
    cfg["home.kind"] = "project"
    ctx = account.resolve_context(repo_root, cfg)
    gate_mod = _load_gate(args.gate)
    gate_mod.bind(_brr_dir_for_repo(repo_root))
    print(f"[brnrd] bound {args.gate} for {account.repo_label(repo_root, cfg)}")
    print(f"[brnrd] project home: {ctx.dominion_repo}")


def cmd_add(args):
    from . import account
    from . import config as conf

    account_repo_root = _repo_root()
    cfg = conf.load_config(account_repo_root)
    ctx = account.resolve_context(account_repo_root, cfg)
    if ctx.kind != "account":
        raise SystemExit(
            f"{brnrd_cmd()} account add requires a connected account home; "
            f"run `{brnrd_cmd()} account connect` first"
        )
    repo_root = _repo_root_from_arg(args.repo)
    target_cfg = conf.load_config(repo_root)
    label = account.repo_label(repo_root, target_cfg)
    make_default = bool(getattr(args, "default", False))
    # Adding a repo used to make it the account default as a side effect.
    # The default decides where every schedule fires and which runtime the
    # cloud loop reads, so a strand registering a sibling checkout
    # (2026-09-29, Gurio/mistral-vibe) silently moved the whole residency
    # there. Moving the default is now its own explicit act.
    account.register_repo(ctx, repo_root, label=label, make_default=make_default)
    print(f"[brnrd] added {label} to account home {ctx.dominion_repo}")
    if make_default:
        print(f"[brnrd] {label} is now the account default")
    else:
        print(
            f"[brnrd] account default unchanged: {ctx.default_repo.label} "
            f"(`{brnrd_cmd()} account add --default` moves it)"
        )


def _print_link_ceremony(owner: str, dominion_name: str, knowledge_name: str) -> None:
    """Name the moment `home link` is: two repos, founded for the user.

    Everything printed here is a fact `link_home` acts on anyway — the
    resolved owner, the names, the private-only invariant, what each slot
    pushes. The ceremony is saying them *before* acting, at the one seam
    where the user is standing (design-repo-birth-ceremony.md)."""
    print()
    print("[brnrd] home link — putting your resident's two repos in your hands:")
    print()
    print(f"  memory     {owner}/{dominion_name}")
    print("             the dominion: the agent's working memory — notes, plans,")
    print("             run records; the daemon commits here after every thought")
    print(f"  knowledge  {owner}/{knowledge_name}")
    print("             the pages your projects taught it — designs, decisions,")
    print("             pitfalls")
    print()
    print("  · created under your GitHub login, with your credentials —")
    print("    brnrd's App owns nothing here")
    print("  · always private: an existing public repo with one of these names")
    print("    is refused, never pushed to")
    print("  · these names are brnrd's defaults, not yours — rename with")
    print("    --dominion-name / --knowledge-name")
    print("  · each repo carries a README deed: what it is, who writes it,")
    print("    where it lives, and how to leave (plain git)")


def cmd_home_link(args):
    import sys

    from . import config as conf
    from . import home_link

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    dominion_name = args.dominion_name or home_link.DEFAULT_DOMINION_NAME
    knowledge_name = args.knowledge_name or home_link.DEFAULT_KNOWLEDGE_NAME

    # Best-effort owner resolution for the ceremony text only — link_home
    # re-resolves lazily for the actual work, so a failure here degrades the
    # display, never the link.
    owner = args.owner or ""
    if not owner and home_link.gh_available():
        try:
            owner = home_link.resolve_owner(None)
        except home_link.HomeLinkError:
            owner = ""
    _print_link_ceremony(owner or "<your GitHub login>", dominion_name, knowledge_name)

    if not args.yes:
        if not sys.stdin.isatty():
            raise SystemExit(
                "[brnrd] `brnrd home link` needs --yes when not running interactively"
            )
        from .adopt import _confirm

        print()
        if not _confirm(
            "Back up the agent's memory and knowledge base to private GitHub repos?",
            default=True,
        ):
            print("[brnrd] cancelled — nothing changed")
            return

    def _report(result: "home_link.RepoLinkResult") -> None:
        state = "pushed" if result.pushed else "already up to date"
        print(f"[brnrd] {result.slot}: {result.action} → {result.remote_url} ({state})")

    try:
        home_link.link_home(
            repo_root,
            cfg,
            owner=args.owner,
            dominion_name=dominion_name,
            knowledge_name=knowledge_name,
            ssh=bool(args.ssh),
            on_result=_report,
        )
    except home_link.HomeLinkError as exc:
        raise SystemExit(f"[brnrd] {exc}")


def cmd_home_manifest(args):
    """``brnrd home manifest [--json]`` — what the resolved home actually holds.

    The reusable half of the front door's missing memory step
    (``front_door._step_memory``): read-only by construction
    (``resolve_context(create=False)``, mirroring ``cmd_account_status``),
    so running this command never materializes or seeds the thing it
    reports on.
    """
    import json as _json

    from . import account
    from . import config as conf

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)
    home_root = account.context_home_root(ctx)
    manifest = account.home_manifest(ctx)

    if getattr(args, "json", False):
        print(_json.dumps({
            "home": str(home_root),
            "kb_pages": manifest.kb_pages,
            "warp_items": manifest.warp_items,
            "topics": manifest.topics,
            "run_records": manifest.run_records,
            "surface_pages": manifest.surface_pages,
            "commit_count": manifest.commit_count,
            "origin_url": manifest.origin_url,
            "knowledge_origin_url": manifest.knowledge_origin_url,
            "has_memory": manifest.has_memory,
        }, indent=2, sort_keys=True))
        return 0

    print(f"[brnrd home manifest] {home_root}")
    print(f"  kb pages         : {manifest.kb_pages:,}")
    print(f"  warp items       : {manifest.warp_items:,}")
    print(f"  topics           : {manifest.topics:,}")
    print(f"  run records      : {manifest.run_records:,}")
    print(f"  surface pages    : {manifest.surface_pages:,}")
    print(f"  git commits      : {manifest.commit_count:,}")
    print(f"  memory origin    : {manifest.origin_url or '(none — local only)'}")
    print(f"  knowledge origin : {manifest.knowledge_origin_url or '(none — local only)'}")
    if not manifest.has_memory:
        print("\n  no memory yet — this resident is starting fresh")
    return 0


def cmd_dominion_consolidate(args):
    """``brnrd dominion consolidate [--dry-run | --apply]`` — move 1 of
    design-one-resident-per-machine.md. Dry run unless ``--apply``."""

    from . import account
    from . import config as conf
    from . import dominion_consolidate as consolidate

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)
    plan = consolidate.build_plan(ctx, primary_label=args.primary)
    applying = bool(args.apply) and not bool(args.dry_run)
    print(consolidate.render_plan(plan, applying=applying))
    if not applying:
        return 0
    if plan.blockers:
        return 1
    try:
        for line in consolidate.apply_plan(plan):
            print(line)
    except consolidate.ConsolidateError as exc:
        print(f"[brnrd dominion consolidate] refused: {exc}")
        return 1
    return 0


def cmd_dominion_places(args):
    """``brnrd dominion places [--dry-run | --apply]`` — move 2(a)."""

    from . import account
    from . import config as conf
    from . import dominion

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)
    home = account.context_home_root(ctx)
    applying = bool(args.apply) and not bool(args.dry_run)
    report = dominion.mount_places(
        home, dominion.registered_place_repos(home), apply=applying)
    for line in report.lines(applying=applying):
        print(f"[brnrd dominion places] {line}")
    return 1 if report.refusal else 0


def cmd_home_sweep_orphans(args):
    """``brnrd home sweep-orphans`` — #1193 rec 4.

    Rec 3 keyed the fallback project home on repo identity instead of raw
    checkout path, so a worktree, a scratch clone, or a container mount no
    longer mints its own empty home. It does nothing about the ones the old
    keying already minted before that fix landed — this lists them
    (:func:`account.survey_project_home` does the actual classification,
    read-only) and only deletes on an explicit ``--delete``, itself gated
    by ``--yes`` off a TTY exactly like ``brnrd home link``.
    """
    from . import account

    homes = account.list_project_homes()
    if not homes:
        print("[brnrd home sweep-orphans] no project homes found under "
              "~/.local/state/brnrd/projects/ (or $XDG_STATE_HOME/brnrd/projects/)")
        return 0

    surveys = [account.survey_project_home(home) for home in homes]
    orphans = [s for s in surveys if s.default_scaffold]
    kept = [s for s in surveys if not s.default_scaffold]

    print(f"[brnrd home sweep-orphans] {len(homes)} project home(s) scanned: "
          f"{len(orphans)} default-scaffold, {len(kept)} carrying real content")
    for s in orphans:
        print(f"  orphan  {s.home}")
    for s in kept:
        print(f"  keep    {s.home}  ({'; '.join(s.reasons)})")

    if not orphans:
        return 0

    if not args.delete:
        print()
        print(f"[brnrd home sweep-orphans] dry run — nothing deleted. "
              f"Re-run with --delete to remove the {len(orphans)} orphan(s) above.")
        return 0

    if not args.yes:
        import sys

        if not sys.stdin.isatty():
            raise SystemExit(
                "[brnrd home sweep-orphans] --delete needs --yes when not running interactively"
            )
        from .adopt import _confirm

        print()
        if not _confirm(
            f"Delete {len(orphans)} default-scaffold project home(s)?",
            default=False,
        ):
            print("[brnrd home sweep-orphans] cancelled — nothing changed")
            return 0

    import shutil

    for s in orphans:
        # Remove the whole `projects/<name>/` directory, not just its
        # `home/` child — an emptied `<name>/` left behind is the same
        # noise this tool exists to clear.
        shutil.rmtree(s.home.parent)
        print(f"  deleted {s.home.parent}")
    return 0


def cmd_config_promote(args):
    """``brnrd config promote`` — move security keys out of ``.brr/config``.

    Issue #533: ``runner_cmd`` / ``trust.*`` / ``docker.*`` / ``solitary.*``
    / ``environment``/``env``/``default_env`` are security-defining —
    ``config.load_config`` has already stopped honouring them from the
    repo-writable ``.brr/config``. This is the operator-run migration that
    carries any already sitting there into the daemon-owned
    ``security.config``, once. Always prints the plan before touching
    anything; ``--dry-run`` stops there.

    Issue #693 added the *file* half: a repo-side ``.brr/runners.md``
    declares runner profiles, and a profile carries ``cmd:`` — the argv
    brnrd executes — so it joined the same domain and moves in the same
    command. One verb, because the two are one migration from the
    operator's side: "the things my repo used to decide about execution,
    moved to where only the daemon can write them."
    """
    from . import config as conf

    repo_root = _repo_root()
    plan = conf.plan_promote(repo_root)

    if plan.is_empty:
        print(
            "[brnrd config promote] no security-defining keys or runner "
            "profile file in .brr/ — nothing to do"
        )
        return 0

    if plan.security_path is None:
        print(
            "[brnrd config promote] could not resolve the daemon-owned "
            "home for this repo — nothing to promote into"
        )
        return 2

    if plan.moves:
        print(
            f"[brnrd config promote] moving {len(plan.moves)} key(s) from "
            f".brr/config to {plan.security_path}:"
        )
    for key in sorted(plan.moves):
        if key in plan.conflicts:
            old, new = plan.conflicts[key]
            tag = (
                f"  (--force: overwrites existing security.config value {old!r})"
                if args.force
                else f"  (CONFLICTS with existing security.config value {old!r} — needs --force)"
            )
        else:
            tag = ""
        print(f"  {key}={plan.moves[key]!r}{tag}")

    if plan.profiles_moves:
        print("[brnrd config promote] moving runner profiles:")
        for source, dest in plan.profiles_moves:
            if dest.exists():
                tag = (
                    "  (--force: replaces the existing home copy)"
                    if args.force
                    else "  (CONFLICTS with the existing home copy — needs --force)"
                )
            else:
                tag = ""
            print(f"  {source} -> {dest}{tag}")

    if (plan.conflicts or plan.profiles_conflict) and not args.force:
        print(
            "[brnrd config promote] refusing to overwrite differing "
            "security.config value(s) or an existing home profile catalog "
            "without --force"
        )
        return 2

    if args.dry_run:
        print("[brnrd config promote] --dry-run: nothing changed")
        return 0

    try:
        conf.apply_promote(repo_root, plan, force=args.force)
    except conf.ConfigPromoteError as exc:
        print(f"[brnrd config promote] {exc}")
        return 2

    done = []
    if plan.moves:
        done.append(f"{len(plan.moves)} promoted key(s)")
    if plan.profiles_moves:
        done.append(
            f"{len(plan.profiles_moves)} runner profile catalog(s)"
        )
    print(
        f"[brnrd config promote] done — {plan.security_path.parent} holds "
        f"{' and '.join(done)}, mode 0600"
    )
    return 0


def cmd_config_show(args):
    """Show the one merged config view, including source provenance."""
    from . import config as conf

    rows = conf.load_config_table(_repo_root())
    if not rows:
        print("key\tvalue\tsource")
        return 0
    print("key\tvalue\tsource")
    for row in rows:
        print(f"{row['key']}\t{row['value']}\t{row['source']}")
    return 0


def cmd_config_set(args):
    """Set one daemon-owned account value."""
    from . import config as conf

    if not conf.is_daemon_key(args.key) or args.key in conf._LEGACY_RUNNER_KEYS:
        print(
            f"[brnrd config set] {args.key!r} is not a daemon.config key; "
            "runner selection uses runner.default / runner.default_class"
        )
        return 2
    path = conf.write_daemon_config(
        _repo_root(), {args.key: conf._parse_value(args.value)},
    )
    if path is None:
        print("[brnrd config set] could not resolve the account daemon.config")
        return 2
    print(f"[brnrd config set] {args.key}={conf._parse_value(args.value)} ({path})")
    return 0


def cmd_config_unset(args):
    """Unset one daemon-owned account value."""
    from . import config as conf

    if not conf.is_daemon_key(args.key) or args.key in conf._LEGACY_RUNNER_KEYS:
        print(f"[brnrd config unset] {args.key!r} is not a daemon.config key")
        return 2
    path = conf.unset_daemon_config(_repo_root(), args.key)
    if path is None:
        print("[brnrd config unset] could not resolve the account daemon.config")
        return 2
    print(f"[brnrd config unset] {args.key} ({path})")
    return 0


def cmd_setup_channel(args):
    from .loom.runtime.setup_channel import main
    # A bare `brnrd setup` on a set-up home only shows its state. `ai` chooses
    # the harness, `channel` adds a door, and any other step is usage, not a
    # pointer at `brnrd gate setup`.
    argv = [args.step] if args.step else []
    for key in ('home', 'kind', 'name', 'person', 'timeout', 'wait'):
        value = getattr(args, key, None)
        if value is not None:
            argv.extend(['--' + key, str(value)])
    return main(argv)


def cmd_setup(args):
    gate_mod = _load_gate(args.gate)
    brr_dir = _brr_dir()
    setup = getattr(gate_mod, "setup", None)
    if setup is not None:
        setup(brr_dir)
        return
    gate_mod.auth(brr_dir)
    gate_mod.bind(brr_dir)


def cmd_gate_list(args):
    """``brnrd gate list [--json]`` — which gates are configured in this repo.

    Every gate module owns an ``is_configured`` predicate; this reads them
    rather than second-guessing each gate's on-disk state layout. Outside a
    repo there is no ``.brr`` to inspect, so the catalogue still prints and
    every gate reports unknown — the honest answer, not a false "no".
    """
    import json as _json

    brr_dir = _maybe_brr_dir()
    rows = []
    for name in GATES:
        configured: bool | None = None
        if brr_dir is not None:
            try:
                configured = bool(_load_gate(name).is_configured(brr_dir))
            except Exception:  # noqa: BLE001 — a broken gate is "unknown", not a crash
                configured = None
        rows.append({"name": name, "configured": configured})

    if getattr(args, "json", False):
        print(_json.dumps(
            {"brr_dir": str(brr_dir) if brr_dir else None, "gates": rows},
            indent=2, sort_keys=True,
        ))
        return 0

    if brr_dir is None:
        print("[brnrd gate list] not inside a brnrd repo — showing the catalogue only")
    for row in rows:
        mark = {True: "✓", False: "·", None: "?"}[row["configured"]]
        state = {True: "configured", False: "not configured", None: "unknown"}[
            row["configured"]
        ]
        print(f"  {mark} {row['name']:<10} {state}")
    if brr_dir is not None:
        print("\nconfigure one with `brnrd gate setup <gate>`")
    return 0


def cmd_account_relabel(args):
    """``brnrd account relabel <old> <new>`` — move a repo's memory to a new address.

    A repo's resident memory — knowledge, dominion, plans, runner policy, run
    history, archived replies — is keyed by a slug derived from the origin
    remote. Move the repo (``Gurio/brr`` → ``hugimuni-labs/brnrd``) and every
    one of those scopes silently re-keys: nothing errors, nothing warns, and
    the next wake starts from zero on a mature project. This carries them over.

    Order doesn't matter: run it before or after ``git remote set-url``. The
    labels are explicit precisely so the command never has to guess from a
    remote that may already have moved.
    """
    import sys

    from . import account
    from . import config as conf
    from . import gitops

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)

    if ctx.kind != "account":
        print(f"[brnrd account relabel] home kind is {ctx.kind!r}, not 'account'.")
        print("  A project home is keyed by repo slug *and* path hash, so a")
        print("  relabel alone would not find it. Connect an account first")
        print("  (`brnrd account connect`), or move the home directory by hand.")
        return 2

    try:
        moves = account.plan_relabel(ctx, args.old_label, args.new_label)
    except account.RelabelError as exc:
        print(f"[brnrd account relabel] {exc}")
        return 2

    # Gate identity is project-side state (.brr/gates/*.json): a cloud gate
    # still carrying the old repo_full_name keeps stamping events with the
    # old label, re-splitting the memory this command just unified (#546).
    try:
        brr_dir = gitops.shared_brr_dir(repo_root)
    except Exception:
        brr_dir = None
    gate_rewrites = (
        account.plan_relabel_gates(brr_dir, args.old_label, args.new_label)
        if brr_dir is not None
        else []
    )

    if not moves and not any(rw.fields for rw in gate_rewrites):
        print(f"[brnrd account relabel] no memory found under {args.old_label!r}.")
        print("  Nothing to move. (Already relabelled? Check `brnrd account status`.)")
        for rw in gate_rewrites:
            for field in rw.warnings:
                print(f"  ⚠ gate {rw.gate} still says {args.old_label} in {field}")
        return 0

    print(f"[brnrd account relabel] {args.old_label} → {args.new_label}")
    for move in moves:
        print(f"  {move.scope:<14} {move.src}")
        print(f"  {'':<14}   → {move.dst}")
    for rw in gate_rewrites:
        if not rw.fields:
            continue
        print(f"  {'gate-config':<14} {rw.path}")
        for field, old, new in rw.fields:
            print(f"  {'':<14}   {field}: {old} → {new}")
    print(f"  registry       account/repos.json: rekey entry"
          + (" + default_repo" if ctx.default_repo.label == args.old_label else ""))
    for rw in gate_rewrites:
        for field in rw.warnings:
            print(f"  ⚠ gate {rw.gate} still says {args.old_label} in {field}")

    if args.dry_run:
        print("\n  --dry-run: nothing moved.")
        return 0

    if not args.yes:
        if not sys.stdin.isatty():
            print("\n[brnrd account relabel] refusing to move without --yes "
                  "on a non-TTY.")
            return 2
        answer = input("\nMove these? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("  aborted; nothing moved.")
            return 1

    account.relabel_repo(ctx, args.old_label, args.new_label)
    account.relabel_gates(gate_rewrites, args.old_label)

    # Commit both homes. The knowledge dir is a nested repo the dominion
    # gitignores, so it needs its own commit — a relabel that lands in only
    # one of them is exactly the half-migration this command exists to avoid.
    message = f"relabel: {args.old_label} -> {args.new_label}"
    home_root = account.context_home_root(ctx)
    knowledge_root = account.knowledge_path(ctx)
    for label, path in (("home", home_root), ("knowledge", knowledge_root)):
        if not (path / ".git").exists():
            continue
        if not gitops.worktree_dirty(path):
            continue
        if gitops.commit_all(path, message):
            print(f"  committed {label}: {path}")
        else:
            print(f"  ⚠ could not commit {label} ({path}) — commit it by hand.")

    rewritten_gates = sum(1 for rw in gate_rewrites if rw.fields)
    if rewritten_gates:
        print(f"  rewrote gate identity in {rewritten_gates} gate config(s).")
    print(f"\n  done. {len(moves)} scope(s) moved; the next wake reads them "
          f"under {args.new_label}.")
    print("  Remaining: point the repo's origin remote at the new address if "
          "you haven't yet.")
    return 0


def cmd_account_status(args):
    """``brnrd account status [--json]`` — the resolved home and its repos.

    Read-only by construction: ``resolve_context(create=False)`` inspects
    without materializing a home on disk. A status command that created the
    thing it reports would be lying about the state it found.
    """
    import json as _json

    from . import account
    from . import config as conf

    repo_root = _repo_root()
    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=False)
    roots = account.selectable_roots(ctx)

    if getattr(args, "json", False):
        print(_json.dumps({
            "kind": ctx.kind,
            "account_id": ctx.account_id or None,
            "home_id": ctx.home_id or None,
            "dominion_repo": str(ctx.dominion_repo),
            "enabled": ctx.enabled,
            "default_repo": ctx.default_repo.label,
            "repos": [
                {
                    "label": root.label,
                    "root": str(root.root),
                    "kind": root.kind,
                    "default": root.default,
                }
                for root in roots
            ],
        }, indent=2, sort_keys=True))
        return 0

    print(f"[brnrd account status] home kind: {ctx.kind}")
    if ctx.account_id:
        print(f"  account id   : {ctx.account_id}")
    print(f"  home         : {ctx.dominion_repo}")
    print(f"  enabled      : {'yes' if ctx.enabled else 'no'}")
    print(f"  roots        : {len(roots)}")
    for root in roots:
        star = "★" if root.default else " "
        kind = f"[{root.kind}]"
        print(f"    {star} {root.label:<24} {kind:<8} {root.root}")
    if ctx.kind != "account":
        print(
            f"\n  this is a project home — `{brnrd_cmd()} account connect` "
            "links it to brnrd."
        )
    return 0


_COMPLETION_PREAMBLE = (
    "# brnrd shell completions — generated by `brnrd completions {shell}`.\n"
    "# Regenerate after upgrading brnrd; the verb list is baked in.\n"
)


def _subcommand_names(parser: argparse.ArgumentParser) -> list[str]:
    """Subcommand names directly under *parser* (empty for a leaf verb)."""
    names: list[str] = []
    for action in parser._actions:  # noqa: SLF001 — argparse exposes no public walk
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            names.extend(action.choices)
    return names


def _completion_tree() -> dict[str, list[str]]:
    """Map each public verb to its subcommands, walked off the live parser.

    Walked, not hand-listed: a hand-maintained completion table would be a
    second source of truth for the surface this slice spent its whole diff
    unifying, and it would drift the first time someone adds a subcommand.
    Hidden and retired verbs are skipped — completing a spelling that answers
    with "use the other one" is worse than not completing it.
    """
    parser = build_parser()
    tree: dict[str, list[str]] = {}
    for action in parser._actions:  # noqa: SLF001
        if not isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            continue
        for name, subparser in action.choices.items():
            if name in PUBLIC_COMMANDS:
                tree[name] = sorted(_subcommand_names(subparser))
    return tree


def cmd_completions(args):
    shell = args.shell
    tree = _completion_tree()
    verbs = " ".join(sorted(tree))
    out = [_COMPLETION_PREAMBLE.format(shell=shell)]

    if shell == "bash":
        out.append("_brnrd_completions() {\n"
                   '  local cur prev\n'
                   '  cur="${COMP_WORDS[COMP_CWORD]}"\n'
                   '  prev="${COMP_WORDS[COMP_CWORD-1]}"\n'
                   f'  if [ "$COMP_CWORD" -eq 1 ]; then\n'
                   f'    COMPREPLY=( $(compgen -W "{verbs}" -- "$cur") )\n'
                   "    return\n"
                   "  fi\n"
                   "  case \"${COMP_WORDS[1]}\" in\n")
        for verb, subs in sorted(tree.items()):
            if subs:
                out.append(f'    {verb}) COMPREPLY=( $(compgen -W '
                           f'"{" ".join(subs)}" -- "$cur") ) ;;\n')
        out.append("  esac\n"
                   "}\n"
                   "complete -F _brnrd_completions brnrd\n")
    elif shell == "zsh":
        out.append("#compdef brnrd\n_brnrd() {\n"
                   "  local -a verbs\n"
                   f'  verbs=({verbs})\n'
                   "  if (( CURRENT == 2 )); then\n"
                   '    _describe "brnrd command" verbs\n'
                   "    return\n"
                   "  fi\n"
                   '  case "${words[2]}" in\n')
        for verb, subs in sorted(tree.items()):
            if subs:
                out.append(f'    {verb}) _values "{verb} subcommand" '
                           f'{" ".join(subs)} ;;\n')
        out.append("  esac\n"
                   "}\n"
                   "compdef _brnrd brnrd\n")
    else:  # fish
        for verb in sorted(tree):
            out.append(f'complete -c brnrd -n "__fish_use_subcommand" '
                       f'-a "{verb}"\n')
        for verb, subs in sorted(tree.items()):
            for s in subs:
                out.append(f'complete -c brnrd -n "__fish_seen_subcommand_from '
                           f'{verb}" -a "{s}"\n')

    print("".join(out), end="")
    return 0


def cmd_up(args):
    """Start the foreground daemon directly, bypassing any installed service.

    Not bound to a parser: this is the ``--foreground`` half of
    ``cmd_daemon_up``, which both ``brnrd up`` and ``brnrd daemon up`` reach.
    """
    from . import daemon as daemon_mod
    from . import gitops

    # #1108: the daemon is the one caller allowed to *repair* rather than
    # only diagnose, and only for brnrd's own garbage — a `core.worktree`
    # naming a deleted `.brr/worktrees/<run-id>`. Two reasons the line sits
    # exactly here. Without it the boot cannot proceed at all: this pin
    # crash-looped the service 312 times in 27 minutes on the very next
    # statement, so "report and exit" is a loop with better prose. And the
    # daemon owns those worktrees — it created them and it tore them down,
    # which is what makes the value provably dead rather than merely
    # suspicious. A read-only verb like `daemon status` still gets the
    # diagnosis and leaves the operator's config alone; being asked a
    # question is not consent to edit git config.
    try:
        gitops.heal_stale_brnrd_worktree_pin(Path.cwd())
    except OSError:
        pass  # dead cwd — skip the heal; the error below will name it
    try:
        root = _repo_root()
    except RuntimeError:
        # Under an installed service this cwd comes from the unit's
        # WorkingDirectory pin; a raw traceback in the journal helps nobody.
        try:
            cwd_str = str(Path.cwd())
        except OSError:
            cwd_str = "<working directory deleted>"
        raise SystemExit(
            "[brnrd] `daemon up` must run from inside a project repository "
            f"(cwd: {cwd_str}) — under a service, re-run "
            "`brnrd daemon install` from the repo to refresh the pinned "
            "working directory"
        )
    if getattr(args, "engine", "1") == "2":
        import os
        import signal
        from . import account, config as conf, dev_reload
        from .daemon2.runtime import Daemon2

        brr_dir = gitops.shared_brr_dir(root)
        if daemon_mod.read_pid(brr_dir):
            raise SystemExit("[brnrd] daemon already running")
        ctx = account.resolve_context(root, conf.load_config(root))
        if ctx.enabled:
            home = ctx.home_root or ctx.dispatch_inbox.parent.parent
            inbox, responses = ctx.dispatch_inbox, ctx.responses_dir
        else:
            home = brr_dir
            inbox, responses = brr_dir / "inbox", brr_dir / "responses"
        replacement = Daemon2(root, home, runtime_dir=brr_dir,
                              inbox_dir=inbox, responses_dir=responses,
                              dev_reload_enabled=args.dev_reload)
        dev_reload.clear_reexec_marker()
        dev_reload.capture_image_fingerprint()
        previous_term = signal.getsignal(signal.SIGTERM)
        previous_int = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGTERM, lambda _sig, _frame: replacement.stop())
        signal.signal(signal.SIGINT, lambda _sig, _frame: replacement.stop())
        brr_dir.mkdir(parents=True, exist_ok=True)
        daemon_mod._write_pid(brr_dir)
        engine_marker = brr_dir / "daemon2.active"
        engine_marker.write_text(str(os.getpid()) + "\n")
        import subprocess
        from .daemon2.runtime import strand_worker_argv, strand_worker_count
        log_path = brr_dir / "daemon2-strand-workers.log"
        workers: list[subprocess.Popen] = []
        try:
            with open(log_path, "ab") as worker_log:
                for _ in range(strand_worker_count(conf.load_config(root))):
                    workers.append(subprocess.Popen(
                        strand_worker_argv(root, home, brr_dir, inbox, responses),
                        stdin=subprocess.DEVNULL, stdout=worker_log,
                        stderr=worker_log))
            # With followers carrying strands, the resident loop serves only
            # resident letters: a strand it picked up would hold the self
            # seat (and every message) for the strand's whole life.
            replacement.serve(role="resident" if workers else "any")
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.terminate()
            for worker in workers:
                try:
                    worker.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    worker.kill()
            if daemon_mod.read_pid(brr_dir) == os.getpid():
                daemon_mod._clear_pid(brr_dir)
                engine_marker.unlink(missing_ok=True)
            signal.signal(signal.SIGTERM, previous_term)
            signal.signal(signal.SIGINT, previous_int)
        return 0
    daemon_mod.start(root, dev_reload=args.dev_reload)


def cmd_down(args):
    """Stop a directly-started daemon. The fallback half of ``cmd_daemon_down``."""
    from . import daemon as daemon_mod
    brr = _brr_dir()
    if daemon_mod.stop(brr):
        print("[brnrd] daemon stopped")
    else:
        print("[brnrd] daemon not running")


def cmd_daemon_up(args):
    """The one implementation behind both ``brnrd up`` and ``brnrd daemon up``.

    Prefers the installed user service; falls back to a direct foreground start
    when no service is installed (``start_service`` returns ``None``), or when
    ``--foreground`` or ``--dev-reload`` asks for one explicitly —
    ``--dev-reload`` is a foreground concept the service cannot carry, and
    delegating would silently drop it.
    """
    if getattr(args, "engine", "1") == "2":
        return cmd_up(args)
    if not args.foreground and args.dev_reload is None:
        from . import daemon_install
        code = daemon_install.start_service()
        if code is not None:
            if code == 0:
                from . import release_availability
                observation = release_availability.refresh_if_stale(Path.cwd())
                if observation and (fact := observation.render()):
                    print(f"[brnrd] {fact}")
            return code
    return cmd_up(args)


def cmd_daemon_down(args):
    from . import daemon as daemon_mod
    brr_dir = _maybe_brr_dir()
    if brr_dir is not None and (brr_dir / "daemon2.active").exists():
        if daemon_mod.stop(brr_dir):
            print("[brnrd] daemon2 stopping")
            return 0
        (brr_dir / "daemon2.active").unlink(missing_ok=True)
    from . import daemon_install
    code = daemon_install.stop_service()
    if code is not None:
        return code
    return cmd_down(args)


def cmd_daemon_status(args):
    from . import daemon as daemon_mod
    brr_dir = _maybe_brr_dir()
    if brr_dir is not None and (brr_dir / "daemon2.active").exists():
        pid = daemon_mod.read_pid(brr_dir)
        if pid is not None:
            print(f"[brnrd] daemon2 running (pid {pid})")
            return 0
        (brr_dir / "daemon2.active").unlink(missing_ok=True)
    from . import daemon_install
    return daemon_install.status(direct_brr_dir=_maybe_brr_dir())


def _loom_home_beside() -> Path | None:
    """A loom home already on this machine. The old daemon must not install beside it."""
    from .loom.runtime.home import found_homes, is_home
    env = os.environ.get("BRNRD_HOME")
    if env:
        path = Path(env).expanduser()
        if is_home(path):
            return path.resolve()
    found = found_homes()
    return found[0] if found else None


def _refuse_old_daemon_beside_loom() -> None:
    """The old connect and install stop here. The loom calls the install library itself."""
    home = _loom_home_beside()
    if home is None:
        return
    import sys
    sys.stderr.write(
        "This command installs the old brnrd service. A loom home is already here "
        f"({home}), so nothing was installed.\n"
        "Run `brnrd setup channel` to link a chat or brnrd.dev.\n"
    )
    raise SystemExit(1)


def cmd_daemon_install(args):
    _refuse_old_daemon_beside_loom()
    from . import daemon_install
    return daemon_install.install(
        no_start=args.no_start,
        prompt_linger=not args.no_linger,
        assume_yes_linger=args.yes_linger,
    )


def cmd_daemon_uninstall(args):
    from . import daemon_install
    return daemon_install.uninstall(
        prompt_linger=not args.no_disable_linger,
        assume_yes_disable_linger=args.yes_disable_linger,
    )


def cmd_daemon_logs(args):
    from . import daemon_install
    return daemon_install.logs(follow=not args.no_follow, lines=args.lines)


def _connect_interrupted(step: str) -> "SystemExit":
    """#1244 fork 2, signed rider: a single ^C here must say what happened,
    not abandon the terminal to a raw traceback. Same contract
    ``init_wake.py``'s own ``_on_sigint`` already gives the (now-retired)
    terminal interview: nothing is corrupted, name the step that was cut
    off, name the exact command that resumes it. No double-press — a single
    ^C during a blocking wait (the pairing-approval poll, the linger
    prompt) is unambiguous; it is the *silence* about what survived that
    this rider objects to, not the single keystroke.
    """
    return SystemExit(
        f"\n[brnrd] interrupted during {step} — nothing was left half-done; "
        f"re-run `{brnrd_cmd()} account connect` to continue."
    )


def cmd_brnrd_connect(args):
    import os
    import socket
    import sys

    from .gates import cloud

    _refuse_old_daemon_beside_loom()
    repo_root = _repo_root()
    brr_dir = _brr_dir_for_repo(repo_root)
    url = args.url_option or args.url or os.environ.get("BRNRD_URL", "https://brnrd.dev")
    daemon_name = args.daemon_name or socket.gethostname()
    local_memory = bool(args.local_memory)
    # Machine pairing ≠ adding a project: with a valid machine account for
    # this URL, reuse it and register this repo instead of pairing again.
    # `--pair` is the explicit opt-out; an unpaired machine pairs as before.
    if not args.pair and not cloud.is_configured(brr_dir):
        if _connect_join_machine_account(repo_root, brr_dir, url):
            return _connect_after_pairing_tail(
                args, repo_root, brr_dir, local_memory,
            )
    try:
        cloud.connect(brr_dir, brnrd_url=url, daemon_name=daemon_name)
    except (cloud.CloudUnavailableError, TimeoutError) as exc:
        raise SystemExit(f"[brnrd] {exc}") from None
    except KeyboardInterrupt:
        # Nothing is written to disk until the server reports `paired`
        # (`cloud.connect` only calls `_save_state` after that) — a ^C
        # during the pairing-approval poll leaves the pending pair code to
        # expire server-side on its own TTL and this machine untouched.
        raise _connect_interrupted("pairing approval") from None
    return _connect_after_pairing_tail(args, repo_root, brr_dir, local_memory)


def _connect_after_pairing_tail(
    args,
    repo_root: Path,
    brr_dir: Path,
    local_memory: bool,
):
    """Everything `account connect` does once the repo *has* an account —
    memory durability, the background service, first-run setup — shared
    verbatim by the pairing and the reuse paths. `local_memory` arrives as
    the parsed flag; the durability question below may still flip it.
    """
    import sys
    # The durability question, asked *after* pairing and only when the
    # answer can still change something.
    #
    # It used to be asked here-but-earlier, above `cloud.connect`, on every
    # interactive run. At that point nothing has resolved *whose* memory is
    # being discussed: `account.resolve_context` reads the account id out of
    # this repo's own cloud state, and a repo being connected for the first
    # time has none. So a user adding a second repo to an account whose home
    # had been living in two private GitHub repos for weeks was asked to
    # consent to that backup again, with no way for the prompt to know it
    # was describing finished work (2026-08-29, connecting `hugimuni`).
    #
    # Pairing is what makes the home resolvable, so the question moves below
    # it and behind a read. `link_home` was always idempotent — answering
    # `y` was harmless — but a prompt that cannot see its own answer teaches
    # the reader that brnrd does not know its own state, which is the more
    # expensive loss.
    # Only the *question* is skipped, never the call: `_connect_memory`
    # still runs `link_home`, which reports each already-linked slot with
    # its remote and touches no network. Short-circuiting to
    # `local_only=True` here would have printed "memory: local-only
    # (explicit --local-memory)" at someone whose memory is on GitHub —
    # trading a redundant question for a false receipt.
    if not local_memory and sys.stdin.isatty():
        from . import home_link

        if home_link.existing_home_remotes(repo_root) is None:
            from .adopt import _confirm

            print()
            if not _confirm(
                "Back up the resident home and knowledge to two private GitHub repos?",
                default=True,
            ):
                local_memory = True
    _connect_memory(repo_root, local_only=local_memory)
    if args.no_service:
        print(
            "[brnrd] Connected without a background service. "
            f"Run `{brnrd_cmd()} up --foreground` to begin draining the brnrd inbox."
        )
        return

    # Used to skip the service install entirely here when `AGENTS.md` was
    # missing: `daemon.start` hard-exited before it ever wrote a pidfile
    # (daemon.py, the `run brnrd init first` guard), so installing anyway
    # handed launchd/systemd a job whose first line was that exit — a
    # throttled crash loop under `KeepAlive`/`Restart=on-failure`, "loaded"
    # forever, never a pidfile (#1238). #1244 fork 1 made that boot path
    # itself safe (`daemon.start` now boots, pairs, and polls with no
    # `AGENTS.md` — it prints and continues instead of exiting), so the
    # premise for skipping is gone: install proceeds unconditionally below,
    # same as an initialized repo.

    from . import daemon_install

    # A background service is machine-scoped: one LaunchAgent / one systemd
    # unit, serving every connected repo. Installing again from a second
    # repo does not add a daemon — it boots the running one out, repoints
    # it at this checkout, and races launchd's teardown on the way back up.
    # Measured 2026-08-29: connecting a second repo took the first repo's
    # daemon down for five minutes, lost the bootstrap race, and killed
    # this command before it finished setting the *new* repo up. So when a
    # daemon is already alive here, leave it alone and say where it lives;
    # `brnrd daemon install` stays the explicit verb for repointing it.
    running = daemon_install.service_alive()
    if running is not None:
        pid, workdir = running
        print(f"[brnrd] background service already running (pid {pid}) from {workdir}")
        if Path(workdir).resolve() != repo_root.resolve():
            print(
                "[brnrd] one daemon serves every connected repo — this one is "
                "now connected too, nothing to install"
            )
            print(
                f"[brnrd] to run the service from this checkout instead: "
                f"`{brnrd_cmd()} daemon install` here"
            )
        _connect_finish_setup(repo_root, brr_dir, defaults=bool(args.defaults))
        return

    try:
        result = daemon_install.install(
            no_start=False,
            prompt_linger=not args.no_linger,
            assume_yes_linger=args.yes_linger,
        )
    except KeyboardInterrupt:
        # The one remaining interactive terminal moment in this command:
        # `maybe_enable_linger`'s confirm prompt (linux only; reached unless
        # ``--yes-linger``/``--no-linger`` opted out already). Pairing above
        # already landed and was reported — a ^C here only cuts off the
        # service install, which is independently re-runnable.
        raise _connect_interrupted("service install") from None
    if result == 0:
        print("[brnrd] Connected and listening in the background.")
    else:
        print(
            "[brnrd] Connected, but the background service did not come up.\n"
            "  The error above names the cause.  Common next steps:\n"
            "    1. If the error mentions a missing or deleted working "
            "directory, re-run `brnrd daemon install` from your project "
            "checkout to refresh the service, then restart it.\n"
            "    2. Run `brnrd daemon status` to see the current service "
            "state and any recent error output.\n"
            "  Your account is connected — only the local service needs "
            "attention."
        )

    _connect_finish_setup(repo_root, brr_dir, defaults=bool(args.defaults))


def _connect_join_machine_account(
    repo_root: Path, brr_dir: Path, url: str,
) -> bool:
    """Reuse this machine's existing account instead of pairing a new one.

    Discovers the account machine-side (``cloud.machine_account``) and
    registers this repo into it through the same ``register_repo`` path
    ``account add`` walks — the repair is the flow itself, not a printed
    workaround. Several valid accounts are never silently chosen: the
    command stops and names the way to pick. Registration preserves the
    account's ``default_repo`` (``account add`` may flip it deliberately;
    an ordinary connect must not redirect unrelated incoming chat).

    Returns ``True`` when the repo now resolves the machine account (the
    caller continues with connect's shared tail), ``False`` when there is
    nothing valid to reuse or the join could not be verified — the caller
    pairs, exactly as before.
    """
    from . import account, config as conf
    from .gates import cloud

    machine = cloud.machine_account(brnrd_url=url)
    if machine is None:
        return False
    if "ambiguous" in machine:
        print("[brnrd] several accounts on this machine are already paired:")
        for candidate in machine["ambiguous"]:
            print(
                f"[brnrd]   {candidate['account_id']} — {candidate['home_root']}"
            )
        print("[brnrd] pick one and re-run:")
        print(
            f"[brnrd]   BRNRD_HOME=<home> {brnrd_cmd()} account connect"
        )
        print(
            f"[brnrd] or pair a fresh account with `{brnrd_cmd()} account "
            "connect --pair`"
        )
        raise SystemExit(2)
    account_id = machine["account_id"]
    # Resolve with an explicit id + account kind so the registry write lands
    # in the home that owns this machine's pairing, not a project fallback.
    cfg = dict(conf.load_config(repo_root))
    cfg["account.id"] = account_id
    cfg["home.kind"] = "account"
    # Probe before creating: `resolve_context` writes this repo into the
    # registry as a side effect and even returns it from a `create=False`
    # read (`repos.setdefault`), so only the registry itself answers "is
    # this repo already in the account" truthfully on a fresh folder.
    already = account.repo_is_registered(machine["home_root"], repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=True)
    label = account.repo_label(repo_root, conf.load_config(repo_root))
    print(
        f"[brnrd] this machine is already paired to account {account_id} "
        "— reusing it"
    )
    if already:
        print(f"[brnrd] {label} is already registered with that account")
    else:
        account.register_repo(ctx, repo_root, label=label, make_default=False)
        print(
            f"[brnrd] added {label} to the account home — no new pairing needed"
        )
        print(
            f"to pair a different account instead: `{brnrd_cmd()} account "
            "connect --pair`"
        )
    if not cloud.is_configured(brr_dir):
        # Registration landed but this repo still resolves no cloud state —
        # say nothing here and let the caller pair rather than report a
        # wiring we could not verify.
        return False
    return True


def _connect_memory(repo_root: Path, *, local_only: bool) -> None:
    """Make account memory durable as part of pairing, unless explicitly local."""
    from . import account, config as conf, home_link, knowledge

    cfg = conf.load_config(repo_root)
    ctx = account.resolve_context(repo_root, cfg, create=True)
    if ctx.kind != "account":
        return
    checkout = knowledge.ensure_checkout(repo_root, cfg)
    topic = account.work_surface_path(ctx) / "topics" / "adoption.md"
    if not topic.exists():
        topic.parent.mkdir(parents=True, exist_ok=True)
        topic.write_text(
            "# Adoption\n\n"
            "Getting brnrd from first connection to a resident that can work, remember, and be reached.\n",
            encoding="utf-8",
        )
    if local_only:
        print(
            f"[brnrd] memory: local-only (explicit --local-memory); "
            f"knowledge checkout ready at {checkout}"
        )
        return
    if not home_link.gh_available():
        print(
            f"[brnrd] memory is local-only for now — `gh` is unavailable; "
            f"run `{brnrd_cmd()} home link --yes` after installing/signing in"
        )
        return
    try:
        results = home_link.link_home(repo_root, cfg)
    except home_link.HomeLinkError as exc:
        print(
            f"[brnrd] memory is local-only for now — {exc}; "
            f"resume with `{brnrd_cmd()} home link --yes`"
        )
        return
    rendered = "; ".join(
        f"{r.slot}: {r.action} → {r.remote_url}" for r in results
    )
    print(f"[brnrd] private memory ready — {rendered}")


def _connect_finish_setup(repo_root: Path, brr_dir: Path, *, defaults: bool) -> None:
    """#1244 fork 2 — what `connect` does about an uninitialized repo.

    ``--defaults`` (the signed opt-out rider): skip the conversational
    interview and write today's `brnrd init` defaults directly — the exact
    same headless path `brnrd init` already takes with no TTY, so this is
    not a second init implementation, only a second caller of the first
    one. Otherwise: queue the first-wake greeting event (see
    :mod:`connect_greeting`) so the resident's next dispatch is the
    interview, conducted over whichever door just proved live — never both.
    """
    if (repo_root / "AGENTS.md").exists():
        return
    if defaults:
        from . import adopt

        print("[brnrd] --defaults: writing brnrd init defaults, no interview")
        adopt.init_repo(defaults=True, knowledge_shape="home")
        return

    from . import connect_greeting

    outcome = connect_greeting.queue_greeting(repo_root, brr_dir)
    if outcome.queued:
        print(
            f"[brnrd] no AGENTS.md yet — queued the setup interview as the "
            f"resident's first wake over {outcome.door} ({outcome.event_id}). "
            f"It reaches you there once `{brnrd_cmd()} up` is polling; "
            f"`{brnrd_cmd()} account connect --defaults` writes plain "
            "defaults instead, any time."
        )
    else:
        print(f"[brnrd] no AGENTS.md yet, and no interview queued: {outcome.reason}.")
        print(
            f"[brnrd] run `{brnrd_cmd()} init` at the terminal, or "
            f"`{brnrd_cmd()} account connect --defaults` for plain defaults."
        )


def _loom_gate_dir(flag: str | None) -> Path | None:
    """The cloud-gate directory (``relay_state``) of the loom home named by ``--home``.

    Only an explicit ``--home``: this feeds a delete, and an implied home
    (BRNRD_HOME, ~/brnrd) once let a test run wipe a live install's gate.
    """
    from .loom.runtime.config import ConfigError, load_config
    from .loom.runtime.home import resolve_home

    if flag is None:
        return None
    try:
        home, _how = resolve_home(flag)
    except SystemExit:
        return None
    try:
        relay_state = load_config(home).relay_state
    except (ConfigError, OSError):
        relay_state = None
    return Path(relay_state) if relay_state else home / "loom"


def cmd_brnrd_disconnect(args):
    from .gates import cloud

    brr_dir = _maybe_brr_dir()
    extra = tuple(d for d in (_loom_gate_dir(getattr(args, "home", None)),) if d is not None)
    revoked: list[str] = []
    unrevoked = False
    for state_dir in cloud.gate_dirs(brr_dir, *extra):
        if cloud.runtime.state_path(state_dir, "cloud").exists():
            names = cloud.revoke(state_dir)
            if names is None:
                unrevoked = True
            else:
                revoked += names
    removed = cloud.disconnect(brr_dir, state_dirs=extra)
    if not removed:
        print("[brnrd] This daemon is not connected to brnrd.")
        return
    print(
        "[brnrd] Disconnected this daemon from brnrd. "
        "Local home, knowledge, and repo registration were kept."
    )
    if revoked:
        print(f"[brnrd] brnrd revoked its token and took {', '.join(revoked)} offline.")
    if unrevoked:
        print(
            "[brnrd] brnrd did not confirm the token was revoked; it may still be live there. "
            "Deleting the account on the brnrd.dev dashboard revokes every token."
        )


def _fmt_ts(epoch: float) -> str:
    from datetime import datetime, timezone

    try:
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%SZ"
        )
    except (OverflowError, OSError, ValueError):
        return str(epoch)


def _ergonomics_empty_hint() -> None:
    print("[brnrd ergonomics] no records found. This view reads the on-disk "
          "store, which only `ergonomics=local` writes to. The default "
          "(`ergonomics=log`) surfaces findings on the daemon log instead; "
          "set `ergonomics=local` in .brr/config to persist them here.")


def cmd_ergonomics_summary(args):
    import json as _json

    from . import ergonomics

    brr_dir = _brr_dir()
    records = ergonomics.read_records(brr_dir, days=args.days)
    summaries = ergonomics.summarize(records)

    if args.json:
        print(_json.dumps(
            {"days": args.days, "total": len(records),
             "issues": [s.as_dict() for s in summaries]},
            indent=2,
        ))
        return 0

    if not summaries:
        _ergonomics_empty_hint()
        return 0

    print(f"[brnrd ergonomics] {len(records)} record(s) over {args.days}d, "
          f"{len(summaries)} issue(s):")
    for s in summaries:
        print(
            f"- {s.issue_id}: {s.count}×, first { _fmt_ts(s.first_seen) }, "
            f"last { _fmt_ts(s.last_seen) }"
        )
        for msg in s.examples:
            print(f"    · {msg}")
    return 0


def cmd_ergonomics_list(args):
    import json as _json

    from . import ergonomics

    brr_dir = _brr_dir()
    records = ergonomics.read_records(brr_dir, days=args.days, limit=args.limit)
    if args.issue:
        records = [r for r in records if r.issue_id == args.issue]

    if args.json:
        print(_json.dumps([r.as_dict() for r in records], indent=2))
        return 0

    if not records:
        _ergonomics_empty_hint()
        return 0

    for r in records:
        print(f"{ _fmt_ts(r.ts) } {r.issue_id} {r.message}")
    return 0


def cmd_ergonomics_clear(args):
    from datetime import datetime, timezone

    from . import ergonomics

    before_ts = None
    if args.before:
        before_ts = datetime.fromisoformat(args.before).replace(tzinfo=timezone.utc).timestamp()
    removed = ergonomics.clear_records(_brr_dir(), before_ts=before_ts)
    print(f"[brnrd ergonomics] cleared {removed} record(s)")
    return 0


def _portal_state_path(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit)
    # Inside a wake the daemon hands the resident the live portal path as
    # ``BRR_PORTAL_STATE`` (the delivery contract). Honour it first so
    # ``brnrd portal state`` / ``brnrd portal facets`` resolve on demand without a
    # ``--path``, which is the whole point of "see them on demand".
    import os

    env_path = os.environ.get("BRR_PORTAL_STATE")
    if env_path:
        return Path(env_path)
    brr_dir = _maybe_brr_dir()
    if brr_dir is None:
        return None
    for candidate in (brr_dir / "portal-state.json", brr_dir / "state" / "portal-state.json"):
        if candidate.exists():
            return candidate
    return None


def _read_portal_state(path: Path | None):
    if path is None:
        return None, None, None
    import json
    try:
        raw = path.read_text(encoding="utf-8")
        return json.loads(raw), None, None
    except Exception as e:
        return None, None, e


def _load_gate(name: str):
    """Import a gate module by name, or exit with a pointer.

    Was an if-chain naming each gate twice (once in the test, once in the
    import) beside a ``GATES`` literal that was itself a copy of
    ``gates.BUILTIN_GATES``. Three spellings of one list, and a new gate had
    to touch all three to exist. Now the owning module answers.
    """
    if name in GATES:
        return _gates.import_gate(name)
    redirect = GATE_BY_PLATFORM.get(name)
    if redirect is not None:
        raise SystemExit(redirect[1])
    raise SystemExit(f"unknown gate: {name} (known: {', '.join(GATES)})")
