"""The facts a body's lifecycle writes or reads, declared once.

One row per kind, read top-down:

- resource: what the fact is about.
- fields: the keys of ``data``. ``name?`` may be absent; every other one is
  written, though its value may be null.
- writer: the role in ``by`` (``loom:<install>``, ``strand:<id>``, ``person:<name>``).
- scope: ``global`` is true on any machine that reads it. ``machine`` is
  only meaningful where it was written: it names a process, a local clock or
  a local gauge reading.
- once: at most one per strand and generation, so its id is the kind, the
  strand and the generation, and a second write with other content is a
  ledger conflict.

A resource in ``CLOSED`` is declared in full: ``admit`` refuses, at the
ledger's one write path, a kind under its name that has no row here, a writer
the row does not name, and fields the row does not list. The body's table
folds ``body`` rows by strand and generation; the other closed resources
(wishes, pull request receipts, loom starts, a board post) are declared for that check
alone. Rows of any other resource document observations, including inputs the body's
table reads; their writers are not checked and kinds beside them stay undeclared.
"""

from __future__ import annotations

from dataclasses import dataclass

from brr.daemon2.facts import Fact


class UndeclaredFact(ValueError):
    """A fact of a closed resource that the registry does not allow."""


@dataclass(frozen=True)
class Kind:
    kind: str
    resource: str
    fields: tuple[str, ...]
    writer: tuple[str, ...]
    scope: str
    once: bool

    def names(self) -> tuple[str, ...]:
        return tuple(field.rstrip("?") for field in self.fields)

    def required(self) -> tuple[str, ...]:
        return tuple(field for field in self.fields if not field.endswith("?"))


def _kind(kind: str, resource: str, fields: str, writer: str, scope: str, once: bool = False) -> Kind:
    return Kind(kind, resource, tuple(fields.split()), tuple(writer.split()), scope, once)


CLOSED = ("body", "wish", "pr", "loom", "board", "rest", "draft", "page", "block", "grant", "sense", "run", "goal", "process", "view")
ROLES = ("loom", "strand", "person")
SCOPES = ("global", "machine")

REGISTRY = (
    _kind("view.checkpoint", "view", "view version counts digests frontier? max_order? missing? views? wishes_zlib? wishes_index? wishes_rows? wishes_state? wishes_small? projections_zlib? startup_zlib? router_zlib? next_check? count? digest? threads?", "loom", "global"),
    _kind("draft",         "draft", "id rev body thread from desk?", "person", "global"),
    _kind("draft.sent",    "draft", "id letter",              "person", "global"),
    _kind("draft.dropped", "draft", "id",                     "person", "global"),
    _kind("draft.read",    "draft", "draft",                  "strand", "global"),
    _kind("letter.presence", "letter", "letter step at channel? native? chat? strand? gen?", "loom", "global"),
    _kind("letter.read", "letter", "letter strand", "strand", "global"),
    _kind("letter.routed", "letter", "letter to strand how read shown gen", "strand", "global"),
    #     kind                resource   fields                                              writer         scope
    _kind("core.refilled",     "usage",   "shell core refusal", "loom", "global", once=True),
    _kind("body.pending",      "body",    "strand gen shell core why?",                       "loom",        "machine", once=True),
    _kind("body.parked",       "body",    "strand gen shell core window left_pct until",      "loom",        "machine"),
    _kind("body.started",      "body",    "strand gen pid shell core readme lstart",          "loom",        "machine", once=True),
    _kind("body.leaving",      "body",    "strand gen deadline",                              "loom",        "machine"),
    _kind("body.stayed",       "body",    "strand gen",                                       "loom",        "machine"),
    _kind("body.credits",      "usage",   "thread strand gen shell core window left_pct", "loom", "global"),
    _kind("body.moved",        "body",    "thread strand gen from_shell from_core to_shell to_core window left_pct until park funding? reason? tank?", "loom", "global", once=True),
    _kind("body.stopped",      "body",    "strand gen pid why",                               "loom",        "machine", once=True),
    _kind("body.unidentified", "body",    "strand gen pid why",                               "loom",        "machine"),
    _kind("body.exited",       "body",    "strand gen code why? failure_origin? failure_letters?",                             "loom",        "global",  once=True),
    _kind("wish",              "wish",    "wish says from line thread parent? rec? kind? answered_by? choices? friction? ask_type? steps? merges? default_at? default?",     "strand person loom", "global"),
    _kind("ask.presentation",  "wish",    "wish ask_type steps rec",                        "strand person", "global"),
    _kind("ask.deferred",      "wish",    "wish seconds",                                    "loom",        "global"),
    # The seat was told once that an ask is too old to wait on; ``touched`` is the touch it aged from.
    _kind("ask.told",          "wish",    "wish touched strand gen",                         "strand",      "global"),
    _kind("ask.answer",        "wish",    "wish as ref",                                      "strand person loom", "global"),
    _kind("wish.read",         "wish",    "wish reading by wait? thread?",                             "strand person loom", "global"),
    _kind("wish.result",       "wish",    "wish kind ref line delivered cmd? sha256? size? name? mime? verified? word? unverified? weakened? not_yet? cost? ios_alert? replaces?", "strand loom", "global"),
    _kind("wish.delivery.grant", "wish",  "thread wishes",                                    "strand",        "global"),
    _kind("wish.reopened",     "wish",    "wish close",                                          "loom",        "global"),
    _kind("wish.verdict",      "wish",    "wish as evidence ref delivery_id? delivery_only? same_as?",                              "strand person loom", "global"),
    _kind("wish.need",         "wish",    "wish n state words? source? of? replaces? ref? why? verified? word?", "strand person", "global"),
    _kind("wish.left",         "wish",    "wish steps gen same?",                              "strand",        "global"),
    _kind("wish.top",          "wish",    "wish ref",                                          "strand person", "global"),
    _kind("wish.pick",         "wish",    "wish why",                                          "strand",        "global"),
    _kind("wish.same",         "wish",    "wish candidates letter",                            "strand",        "global"),
    # A link with ``expect`` is an attempt (threads/attempts): why, what must come back, by when, at what cost.
    _kind("wish.goal",         "wish",    "wish goal because? expect? by? cost?",              "strand person", "global"),
    # The attempt's verdict, on the link fact it judges (``of``); the wish's own state stays apart.
    _kind("wish.judged",       "wish",    "wish of verdict came hit spent? tokens?",          "strand person", "global"),
    # One confirm of one goal, for one body (strand:gen). Who is ``by``, when is ``at``.
    # ``why`` is what the route waits on and on whom; a move is recorded by its own act.
    # ``tried`` is the move this body tried and what stopped it; the next wakes show it under the goal.
    _kind("goal.confirm",      "goal",    "goal body why tried?",                             "strand",        "global"),
    _kind("left.asked",        "wish",    "strand gen wishes letters?",                        "strand",        "global"),
    _kind("thread.reopened",   "wish",    "thread wish was closed? why?",                      "strand",        "global"),
    _kind("pr.opened",         "pr",      "thread repo number url head",                       "strand",        "global"),
    _kind("pr.merged",         "pr",      "thread repo number head merge_commit",              "strand",        "global"),
    # Read by the body's table, owned elsewhere, not enforced here.
    _kind("lease",             "thread",  "thread strand gen install router_gen shell core repos parent? pin? body_source? tank? wake_letter? probe_core?", "loom", "global", once=True),
    _kind("released",          "thread",  "thread strand gen why install router_gen?",        "loom",        "global",  once=True),
    _kind("shown",             "letter",  "strand gen ids wait? read?",                             "loom strand", "global"),
    _kind("reincarnate",              "letter",  "strand gen why fresh? cites? carry? friction? body? body_reason? continuation?", "strand",      "global"),
    # What cost a body, and the sink it went to (friction.py); an own wish names it back.
    _kind("friction",          "friction", "line sink thread strand version install at? gen? wish? home?", "strand", "global"),
    # A person's hold on the molt (blocks.py): the body sets it from their letter.
    _kind("block.set",         "block",   "thread strand until letter",                     "strand",      "global"),
    _kind("block.lifted",      "block",   "block",                                          "person",      "global"),
    _kind("hold",              "letter",  "strand gen why context",                           "strand",      "global"),
    _kind("rest.why",          "rest",    "strand gen why wishes",                            "strand",      "global"),
    # What one hook output asked of the body, or one rest (cuelog.py): counted, never shown.
    _kind("cue.shown",         "cue",     "strand gen event asks shell? ahead? runs?",         "strand",      "global"),
    _kind("guard.granted",     "letter",  "strand gen thread class target letter wish",       "strand",      "global"),
    _kind("guard.refused",     "letter",  "strand gen thread class target",                   "strand",      "global"),
    # A person's standing sentence, kept with their words (grants.check); a final mark cites grant:<id>.
    _kind("grant.standing",    "grant",   "grant letter person quote hand label thread strand", "strand",     "global"),
    _kind("grant.dropped",     "grant",   "grant thread strand why? letter?",                 "strand person", "global"),
    # A person's words kept whole for one thread's every wake (grants.words). Its drop carries why or letter.
    _kind("grant.pinned",      "grant",   "grant letter person quote thread strand",          "strand",        "global"),
    _kind("attempt.ended",     "attempt", "thread strand gen ids cause code dispositions evidence", "loom",  "global",  once=True),
    _kind("wake.sizes",        "wake",    "thread strand gen budget total parts folded? foldable? goals_tip?",     "loom",        "global",  once=True),
    # Measured on the wake a molt opened, at its first act that moved something.
    _kind("molt.cost",         "molt",    "thread strand gen opened first_s? tokens reset repeated carry_bytes read_bytes", "loom", "global", once=True),
    # The model the body's engine named at its first reply (seatmodel.py): with no core, the engine's own default.
    _kind("seat.model",        "seat",    "thread strand gen shell model core? cli_version?",                    "loom",        "global",  once=True),
    _kind("port.drained",      "port",    "thread strand gen",                                "loom",        "global",  once=True),
    _kind("update.offered", "update", "install root offer subject old new own dirty pulls omitted?", "loom", "machine"),
    _kind("update.decided", "update", "install root offer tip action why", "loom", "machine"),
    _kind("update.checked", "update", "install root offer old new tip base mode own ok", "loom", "machine"),
    _kind("loom.started",      "loom",    "install pid commit? loaded merges?",               "loom",        "global"),
    _kind("loom.degraded",     "loom",    "install step error where since episode? dips? seconds? bodies? stack?","loom",        "machine"),
    _kind("loom.github-credential", "loom", "install refused", "loom", "machine"),
    _kind("loom.recovered",    "loom",    "install step since count last episode? told? grade? up? seconds? bodies?", "loom",        "machine"),
    _kind("loom.moved",        "loom",    "install from to merges started mode? own?",                   "loom",        "global"),
    _kind("loom.pruned",       "loom",    "install ran bytes",                                "loom",        "machine"),
    _kind("loom.stopped",      "loom",    "install pid age command",                          "loom",        "machine"),
    _kind("process.ended",     "process", "pid command age? path strand stopped",             "loom",        "machine"),
    _kind("lease.fenced",      "loom",    "install gen why",                                  "loom",        "global"),
    _kind("lease.handed",      "loom",    "install gen prefer to",                            "loom",        "global",  once=True),
    _kind("machines.name",     "loom",    "install name",                                    "loom",        "global"),
    _kind("connector.declared", "loom",   "name kind scope owner identity?",                  "loom",        "global"),
    _kind("machines.prefer",   "loom",    "install from",                                     "person",      "global"),
    _kind("machines.pin",      "loom",    "thread install? from",                             "person",      "global"),
    _kind("self.healed",       "loom",    "thread commit",                                    "loom",        "global",  once=True),
    _kind("library.problem",   "loom",    "install name problem text since",                  "loom",        "machine"),
    _kind("library.cleared",   "loom",    "install name problem",                             "loom",        "machine"),
    _kind("place.touched",     "place",   "place kind act shown thread strand letters wishes root?", "strand",      "global"),
    _kind("place.offered",     "place",   "place",                                            "loom",        "global"),
    _kind("place.dismissed",   "place",   "place",                                            "strand",      "global"),
    # What the loopback saw on an accepted POST. Never the body; an overview joins on letter.
    _kind("board.post",        "board",   "origin route letter wish? verdict?",           "loom",        "machine"),
    # A sense: a command the loom keeps for a thread (senses.py). The run is the fact's id.
    _kind("sense",             "sense",   "sense thread command every for lines pid install log",     "strand person", "global"),
    _kind("sense.said",        "sense",   "sense run line code?",                                       "loom",        "global"),
    _kind("sense.exited",      "sense",   "sense run code last why",                                    "loom",        "global"),
    # A run: a command a thread started detached (runs.py). The run is the fact's id, "run:<rid>".
    _kind("run",               "run",     "id thread strand name command pid install log exit started heavy? identity?", "strand",   "global"),
    _kind("run.ended",         "run",     "run thread code at tail log",                               "loom",        "global"),
    # A live page. The token is the capability; a later fact with the same token revokes it or replaces the bytes.
    _kind("page",              "page",    "thread name sha token made revoked? replace?",              "strand",      "global"),
)

KINDS = {row.kind: row for row in REGISTRY}


def resource_of(kind: str) -> str:
    """A declared kind's resource; otherwise the name before the first dot."""
    row = KINDS.get(kind)
    return row.resource if row else kind.split(".", 1)[0]


def problems(fact: Fact) -> list[str]:
    """What the registry has against ``fact``. A kind with no row has one problem."""
    row = KINDS.get(fact.kind)
    if row is None:
        return [f"kind {fact.kind} is not declared"]
    found = []
    role = fact.by.split(":", 1)[0]
    if role not in row.writer:
        found.append(f"{fact.kind} is written by {' or '.join(row.writer)}, not {role}")
    missing = [name for name in row.required() if name not in fact.data]
    if missing:
        found.append(f"{fact.kind} lacks {', '.join(missing)}")
    extra = sorted(set(fact.data) - set(row.names()))
    if extra:
        found.append(f"{fact.kind} does not declare {', '.join(extra)}")
    return found


def _cited_letter(say):
    if isinstance(say, dict):
        return say.get("letter")
    if isinstance(say, (list, tuple)):
        return say[0] if say else None
    return say


def admit(fact: Fact) -> None:
    """Refuse a fact of a closed resource the registry has anything against.

    A wish is born for someone: the fact that creates one (its id is the
    wish) cites a letter in ``says`` or names a ``parent`` wish, unless the
    loom writes it as the resident's own (setup's onboarding wish); one a
    resident makes of a person (an ask) names the wish it unblocks, so it
    always has a ``parent``. Any other
    ``wish`` fact is a touch, id ``wish:…``; one with neither shape would be
    a birth the rule never saw, since the fold creates a wish from whichever
    fact names it first. Whether a touched wish exists is the verb's check:
    admit sees one fact, not the ledger. The facts already in the ledger are
    not checked: only ``append`` admits.
    """
    if resource_of(fact.kind) not in CLOSED:
        return
    found = problems(fact)
    if fact.kind == "wish" and not found:
        if any(isinstance(letter, str) and letter.startswith("draft:")
               for letter in map(_cited_letter, fact.data["says"])):
            raise UndeclaredFact("a draft cannot be cited in a wish")
        if fact.id == fact.data["wish"]:
            # The loom, the home's trusted writer, may bear the resident's own
            # wish (setup's onboarding); everyone else cites what was said.
            loom_resident = fact.by.startswith("loom:") and fact.data["from"] == "resident"
            if fact.by.startswith("loom:") and not loom_resident:
                found.append("the loom writes only the resident's own wishes")
            elif loom_resident:
                pass
            elif fact.data["from"] == "self":
                # The resident's own work item, born of a friction a body recorded: it cites that.
                if not fact.by.startswith("strand:") or not fact.data.get("friction"):
                    found.append("an own wish is a body's, born of its friction")
            elif not fact.data["says"] and not fact.data.get("parent"):
                found.append("a new wish needs --say <letter> or --parent <wish>")
            elif fact.data["from"] == "resident" and not fact.data.get("parent"):
                found.append("an ask needs the wish it unblocks: ask --for <wish>")
        elif not fact.id.startswith("wish:"):
            found.append("a wish fact is a birth (id = the wish) or a touch (id wish:…)")
        if "friction" in fact.data and fact.data["from"] != "self":
            found.append("only an own wish carries a friction")
        if "rec" in fact.data and fact.data["from"] != "resident":
            found.append("only an ask carries a rec")
        if "answered_by" in fact.data and fact.data["from"] != "resident":
            found.append("only an ask carries an answer shape")
        if {"merges", "default_at", "default"} & fact.data.keys() and fact.data["from"] != "resident":
            found.append("only an ask carries a merge or a default")
    if found:
        raise UndeclaredFact(f"registry refused {fact.id}: " + "; ".join(found))
