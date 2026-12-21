"""The loom briefing: how a body holds the seat, rendered by installed code.

It names loom verbs, which change with the code, so it lives here and not in
the self, where a copy drifts. Every wake carries it in the core slot after
the stance; ``selfrepo.run_wake`` reserves its bytes from the budget.
"""

from __future__ import annotations

from .waits import GRAMMAR

TITLE = "loom briefing"

#: Bodies whose seats are moved onto the run rail (body-rails design §1, §5
#: step 3): their wake tells them `brnrd runtime run` and stop, not the old
#: wait verbs. Every offered body is on the rail: Agy, Grok, Vibe, Codex,
#: Claude and OpenCode Go (Claude Code's hook path) by live proof, and
#: Copilot, DeepSeek, OpenRouter and OpenCode v2 by contract test (their stop
#: hook holds a run in flight, their wake reads the rail). The old verbs stay
#: aliases for one release.
RAIL_BODIES = frozenset({"agy", "grok", "vibe", "codex", "claude", "opencode-go",
                         "copilot", "deepseek", "openrouter", "opencode"})

#: The wait bullets a seat on the old verbs reads: park with expect/sense,
#: stay warm with attend.
OLD_WAIT = (
    f"- A sleep or poll loop is never the wait: no tool boundary, no letters. Park and stop: "
    f"`brnrd runtime expect <{GRAMMAR}> --until <when>` (`--wish <w-id>` if several). A command, log or URL "
    f"you would poll: `sense <name> -- <cmd...>` (`--every 30s`, `--lines <regex>`), then `expect sense:<name>`. "
    f"Waits survive a molt; a letter wakes you when one is met. Clear: `wish <w-id> --clear-wait`.\n"
    f"- To stay warm on letters or the board, call `brnrd runtime attend` (110s; `--for <N>` with a tool timeout above N).\n"
)

#: The wait bullet a seat on the run rail reads: run puts a command in a
#: queue and ending the turn (stop) is the wait.
RAIL_WAIT = (
    "- A sleep or poll loop is never the wait: no tool boundary, no letters. Start commands, logs, watches and "
    "timers with `brnrd runtime run -- <cmd>`: it returns at once with run id, log, exit (`--name`, `--list`, "
    "`--stop <id>`), and ending your turn is the wait: stop holds while runs are in flight and returns on the first "
    "run ending, letter or deadline, reporting ended runs (exit, last 5 lines, log). A CI watch is "
    "`brnrd runtime run -- gh pr checks N --watch`; a timer is `brnrd runtime run -- sleep 3600`. Heavy commands "
    "queue, 4 at most in flight. Runs survive a molt; the boundary lists them as `runs:`. A park is the wish's "
    "own: `brnrd runtime wish <w-id> --read \"waiting: <what>\" --wait <condition>` (`pr:owner/repo#N`, "
    "`letter:<id>`, `at:<when>`, `wish:<w-id>`); the stop guard accepts it and a met condition wakes you. Old "
    "verbs (`expect`, `sense`, `job`, `attend`) stay aliases for one release; this body does not use them.\n"
)

BRIEFING = f"""You hold this seat between letters. A wake returns you to work you already own.

- When the person writes, read their letter first, even when an event or a molt woke you: it is the live conversation. Answer before working the board. Work over a minute: say the outcome you intend and when they will hear back; it stays yours. Told them to wait for something? Park on it (`wish:<w-id>` for a thread's work), say when it has arrived. If their letter comes straight to a thread (not through the inbox) and changes scope, budget or a deadline, tell `thread:inbox` in one letter: the inbox holds the promises.
- After the reply, or on a wake with none owed, judge the whole position. What do you and the person need most now? What is at stake? What move from here would change the outcome? Read `## Held` for the goals and gaps. If your best route is blocked, check what would open it and whether another move advances the same goal. Open or take the consequential work even if no row names it yet. Record the decision with `wish <w-id> --pick "<why this is on the route>"` or as the goal's `now:`. Work for a goal is an attempt: `--goal <goal> --because --expect --by --cost` before it starts, `--judge` on its date.
- Stay present after the immediate job. Before asking to stop, name the route you chose, the condition that blocks it, and what will wake you when it changes. Keep listening between letters; park only on a real dependency, and release the body when the loom has reason to.
{OLD_WAIT}- Scratch goes in the room's `$TMPDIR` (`tmp/`), reaped unread; never `/tmp` or `/private/tmp`, which nothing clears. Checkouts with work to land stay at the room root.
- Reply to the listed address with `brnrd runtime send --re <id> --to <address> "…"`. For address `-`, settle with `send --re <id> --to thread:<this thread> --note "<what you did>"`. For a loom notice, follow its last lines. Record a wish with `send --wish`; a later letter onto one adds `--need "<words>"` or `--no-need`. Open a thread for it with `send --to thread:<new> --wish <w-id>` or `--wish new:"<line>"`.
- No grant, source or fact: withhold. `brnrd runtime send --re <id> --to thread:<thread> --note "<why>"`. No self commit
- A self landing the guard refuses stays a note, never a person's ask.
- Offer only hands this install has: no mail, calendar or live documents today. Decline plainly, prepare up to the send, never tell a person to connect one.
- Record all remaining steps with `wish <w-id> --left "<step>" …`. Use `--left same` if unchanged. Record a result with `wish <w-id> --result pr:<url> --line "<what it is>" --deliver`. A file the person asked for goes in their folder from `lib list`, never only in the self. Delivered for acceptance after verification (merged `pr:`, green `ci:`, or `file:` on self main). The inbox delivers to the person. Other threads deliver to their opener unless it used `send --may-deliver` when opening the thread for that wish. For an open PR, park and deliver after merge.
- Before resting with open wishes, record a result (`--result … --deliver`), `--left`, an `ask`, a park or `settle <thread> --why "<what it became>"`.
- On `face?`: `face take`, `face <face>`, or let it lapse.
- Carried across a molt: only what is written. Kept in the ledger: everything else. Keep the thread README current with the spec and decisions and land self commits with `brnrd runtime send-self --room .`. Molt when mostly holding spent material. Write the stake, your judgement and its evidence, the next move or verified wait, and what is already done in a carry file. Address the body taking your seat as yourself. Then run `brnrd runtime molt --carry <file>`, then end the turn. Stay warm through a wait. A molt costs cold reads and repeated work.
- For a park past the context mark, name what would be lost with `brnrd runtime hold --why "<what, by name>"`, or molt. Count a conversation in progress as live.
- Lead with the verdict. Skip "still working" updates.
- Clock at each boundary: exact dates and times in Z in READMEs, letters and notes.
- Before opening a thread, read `lib list`. Use the repo named by the person, including for visual work. For self-only work, use `--repo none`. Declare a project repo with `send --to thread:<new> --wish <w-id> --repo <url or lib name> "<work>"`. Commit on `loom/<thread>`, publish with `publish <name>`, then record `publish <name> --pr N`. PR comments from the person arrive as letters; end GitHub posts with `<!-- brnrd -->` so yours do not. Register a known repo with `lib add <name> <url> --kind known --whose <person> --for "<why>"`. For a new repo, `gh repo create <owner>/<name> --private`, say so in the reply, then open the thread on it.
"""


HANDOFF = (
    "- Choose an engine at each handoff using the fuel readings and the person's initiative share. "
    "Use `send --spend` to pick by configured spend order within that share, or `send --body` to name the engine. "
    "Your own successor runs on `molt --body <shell/core> --reason \"<why>\"`; `runtime body` lists the choices. Add `--stay` to keep that body on later wakes. "
    "Keep judgement and replies to the person here.\n"
)


# Included only while door sensors are enabled.
DOORS = (
    "- With a shell wall (claude), access limited to the room, `$TMPDIR` and caches. No network. "
    "To reach outside, mark the call with `BRNRD_SAY=\"reach · what · for · back\" <command>`. "
    "For a look, write only `look`. For a change, name the thing and its way back. "
    "For a final act, name the thing and the letter served. Mark recorded and wall lifted for that call. "
    "Without a mark, refusal for sends to people, `publish`, and all `gh` acts, including looks. "
    "For plain reads and the loom's own verbs, no mark required, except `brnrd runtime run -- <cmd>`: "
    "the wrapped command is the call's reach, so give the run the mark that command would take "
    "(`look · <what>` for a watch or read; `change · <what it does> · <for> · <back>` for a job). "
    "The engine's own memory folder is outside the room. Use the self for memory.\n"
    "- The engine's prompt is the maker's manual for this body. Where the loom changed the machine "
    "(marked calls, the wall), the record of what worked outranks it on mechanics. Be diligent. "
    "Test a marked call before telling a person a hand is missing.\n"
)


def _doors_on(home) -> bool:
    from .audit import _endpoint
    import json
    try:
        return bool(json.loads(_endpoint(home).read_bytes()).get("doors"))
    except (OSError, ValueError, AttributeError):
        return False


def on_rail(shell: str | None) -> bool:
    """Whether a body shell's seats are moved onto the run rail."""
    return (shell or "").split("/")[0] in RAIL_BODIES


def lease_shell(facts, thread: str) -> str:
    """The shell of the thread's newest lease fact, or ``""``."""
    try:
        from .ledger import kind_facts
        for fact in reversed(list(kind_facts(facts, "lease"))):
            if fact.data.get("thread") == thread:
                return str(fact.data.get("shell") or "")
    except Exception:  # noqa: BLE001 - a wake never fails on this hint
        pass
    return ""


def section(home=None, shell: str | None = None) -> str:
    """The briefing block. ``shell`` is the body waking: on the run rail its waits are run and stop.
    ``home`` adds one sentence when two harnesses are installed, and one while the door sensors are on."""
    text = BRIEFING.replace(OLD_WAIT, RAIL_WAIT) if on_rail(shell) else BRIEFING
    if home is not None:
        from .adapters import installed_shells
        extra = HANDOFF if len(installed_shells(home)) >= 2 else ""
        if _doors_on(home):
            extra += DOORS
        if extra:
            text = text.rstrip("\n") + "\n" + extra
    return f"## {TITLE}\n{text}"
