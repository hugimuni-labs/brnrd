"""The loom CLI dispatches once; command parsers receive only their arguments."""

from __future__ import annotations

import importlib
import sys

VERBS = {
    "ledger": ("threadviews", "main"),
    "audit": ("audit", "main"),
    "scars": ("scars", "main"),
    "where": ("service", "cmd_where"),
    "config": ("service", "cmd_config"),
    "loom": ("verbs_loom", "_loom"),
    "send": ("verbs_loom", "_send"),
    "settle": ("verbs_loom", "_settle"),
    "molt": ("verbs_loom", "_molt"),
    "body": ("verbs_loom", "_body"),
    "block": ("verbs_loom", "_block"),
    "friction": ("friction", "main"),
    "hold": ("verbs_loom", "_hold"),
    "rest": ("verbs_loom", "_rest"),
    "compact": ("compact", "main"),
    "jack": ("verbs_loom", "_jack"),
    "preview": ("stop_preview", "main"),
    "receipt": ("outbound_receipts", "main"),
    "attend": ("attend", "main"),
    "letter": ("intake", "main"),
    "drafts": ("intake", "drafts"),
    "letter-wait": ("letter_wait", "main"),
    "resume": ("verbs_loom", "_resume"),
    "drop": ("verbs_loom", "_drop"),
    "wish": ("verbs_wishes", "_wish"),
    "run": ("runs", "main"),
    "job": ("jobs", "main"),
    "sense": ("senses", "main"),
    "expect": ("expect", "main"),
    "wishes": ("verbs_wishes", "_wishes"),
    "cost": ("cost", "main"),
    "ask": ("verbs_wishes", "_ask"),
    "goal": ("verbs_wishes", "_goal"),
    "grant": ("grants", "main"),
    "recall": ("verbs_wishes", "_recall"),
    "threads": ("verbs_threads", "_threads"),
    "asks": ("verbs_asks", "_asks"),
    "graph": ("verbs_asks", "_graph"),
    "face": ("verbs_faces", "_face"),
    "machines": ("verbs_machines", "_machines"),
    "attention": ("verbs_loom", "_attention"),
    "init": ("verbs_self", "cmd_init"),
    "wake": ("verbs_self", "cmd_wake"),
    "gauge": ("gauge", "main"),
    "trust": ("trust", "main"),
    "lib": ("verbs_self", "cmd_lib"),
    "kit": ("kits", "main"),
    "mcp": ("mcp", "main"),
    "send-self": ("verbs_merge", "main"),
    "publish": ("publish", "main"),
    "page": ("pages", "main"),
    "update": ("update", "main"),
    "forge-token": ("gates", "main"),
    "mark": ("mark", "main"),
    "reap": ("reap", "main"),
    "merge-driver": ("merge_driver", "main"),
}

# One line per verb for ``brnrd runtime --help``; a verb's own ``--help`` has the rest.
SUMMARY = {
    "ledger": "check checkpointed wake and allocation views against row-zero replay",
    "audit": "verify the local record-only tool journal",
    "scars": "scar displays and failures over the last seven days",
    "send": "send a letter: a reply (--re), a note, a new thread, a timer (--at)",
    "wish": "what is left on a wish (--left), its result, a park (--wait)",
    "run": "start a command detached; the post and stop hooks report its end",
    "job": "start a detached command and park its wish until the command exits",
    "sense": "hand the loom a command to keep (once or --every); its end or lines are news",
    "expect": "park this thread's wish on a condition (sense:, pr:, ci:, then(…)…), then stop",
    "ask": "ask a person for a decision or an act, --for the wish it unblocks",
    "goal": "confirm that an active goal's route only waits, and on whom, for this body",
    "grant": "keep a person's standing grant with their words (--re, --quote, --hand); --list",
    "recall": "the topic pages (with heads) and threads closest to some words",
    "settle": "close a thread whose work is done",
    "molt": "end the context and carry a file across",
    "body": "this seat's body, the bodies it can run, their fuel; switch with molt --body",
    "block": "a person's hold on the molt, until they resolve an ask or wish",
    "friction": "record what cost you and where it went: a scar, a fit, or upstream",
    "hold": "keep the seat past the context mark, naming what would die",
    "rest": "give a reason to rest with runnable work",
    "compact": "move a README section's oldest dated entries whole to its archive, one line in their place (--dry-run)",
    "send-self": "land this room's self commits on main",
    "publish": "push a project branch and record its pull request",
    "page": "publish one HTML file at a capability URL, or revoke it",
    "update": "take an offered code update, or hold it with --why",
    "lib": "the library: folders and repos the self works in",
    "kit": "import reviewed kits and list installed files",
    "mcp": "list, inspect and call reviewed kit MCP servers",
    "threads": "every thread, who owes it and what can start it",
    "asks": "what is in hand, asked and unanswered, over every thread",
    "wishes": "the wishes of a thread",
    "cost": "what a wish or thread cost: tokens by kind, time, bodies, from the engines' records",
    "graph": "threads and their strands",
    "attention": "parked bodies and notices nobody has settled",
    "face": "wear, change or drop a face",
    "machines": "the machines this home runs on",
    "where": "where the home, rooms and self are",
    "config": "show, set or edit the home config",
    "resume": "resume a paused tool child",
    "drop": "give up on a paused tool child",
    "init": "create a home and its self",
    "wake": "print the wake a room's body would get",
    "gauge": "the wake gauge: boots, spend, wake size, reads before a first line, molt cost (--days 7)",
    "trust": "the two trust numbers: irreversible acts without a grant, took-rec per ask kind (--days 14)",
    "forge-token": "print the forge token bodies use",
    "mark": 'a one-shot mark for the next MCP call: mark "change · what · for · back"',
    "reap": "remove a finished strand's room",
    "loom": "the loom process itself (loom machinery)",
    "jack": "a body's hook (loom machinery)",
    "preview": "inspect stop obligations without changing the room",
    "receipt": "inspect outbound delivery evidence by message ID",
    "attend": "wait warm on letters or the board",
    "letter": "print a letter by id and record the read, including a letter this strand does not hold",
    "drafts": "list open drafts or print a draft by id and record the read",
    "letter-wait": "read how long letters waited for a thread’s boundaries",
    "merge-driver": "git merge driver for the self (loom machinery)",
}


def usage() -> str:
    width = max(len(verb) for verb in VERBS)
    rows = [f"  {verb:<{width}}  {SUMMARY.get(verb, '')}".rstrip() for verb in VERBS]
    return "usage: brnrd runtime <verb> ...\n\nverbs:\n" + "\n".join(rows) + "\n\n`brnrd runtime <verb> --help` shows a verb's flags.\n"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] in (["-h"], ["--help"], ["help"]):
        sys.stdout.write(usage())
        return 0
    if argv[:1] == ["_gh"]:
        from .forge_origin import main as gh_main
        return gh_main(argv[1:])
    target = VERBS.get("molt" if argv[0] == "reincarnate" else argv[0]) if argv else None
    if target is None:
        if argv:
            sys.stderr.write(f"brnrd runtime: no verb {argv[0]!r}\n")
        sys.stderr.write(usage())
        return 2
    module, function = target
    command = getattr(importlib.import_module(f"brr.loom.runtime.{module}"), function)
    return int(command(argv[1:]))


if __name__ == "__main__":
    sys.exit(main())
