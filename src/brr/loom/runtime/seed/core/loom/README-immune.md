# Protecting main

A push to `main` is judged by `core/immune` from the incumbent tip. Only
an all-zero old tip (the first push) uses the incoming script. Missing or
empty or non-executable scripts refuse. Strand branches bypass the checks.

## Installing the gate

`install_pre_receive` in `brr.loom.runtime.merge` writes the shim. On a
bare self it lives at `hooks/pre-receive`; on a working self it lives at
`.git/hooks/pre-receive` and sets `receive.denyCurrentBranch=updateInstead`.
An accepted push updates the checked-out self. A dirty worktree still
refuses the push. Replacing a script beside the repo does not change the
committed script that judges the next push.

By hand, install the same shim: extract `git show <old>:core/immune` into
a temporary file, refuse failed extraction, an empty file or a committed
mode other than `100755`, then make the temporary file executable and run
`<file> <old> <new> <ref>` through its own shebang. On the first push
extract from `<new>`. Do not pipe extraction into an interpreter: an empty
script can exit zero.
Deletion uses the incumbent script, which refuses deletion of `main`.
Non-fast-forward updates to `main` also refuse.

On GitHub, copy `ci/immune.yml` to `.github/workflows/immune.yml`, run it
once, and require the `immune` status for `main` through branch protection
or a ruleset. The workflow is the outside witness of a gate that already
judged each push where it landed. It runs once a day over everything
pushed since its last green run, and on a PR over its base/head, and
extracts the incumbent script with the same fail-closed rule. It does not
run on every push: GitHub bills a private repository a full minute per
run, and a self that lands a hundred times a day spends the account's
whole free allowance on it. A day with no push is a no-op; a last green
run that cannot be read, or whose commit is gone, refuses. A red run stays
red until the range from the last green run passes; where it never can
(history was rewritten and the person accepts it), start the workflow by
hand with `from` set to the commit to judge from. The workflow itself must be protected: a PR can edit it. Give
strands contents-write tokens without administration rights, so they
cannot lift protection. The seed does not configure forge protections.

## Updating an existing self

`init` seeds a fresh home with this shim; running it again does not refresh
an existing self. After upgrading brnrd, replace the installed shim before
the Python transition, using the upgraded installation's interpreter:

```sh
python3 -c 'import sys; from brr.loom.runtime.merge import install_pre_receive; print(install_pre_receive(sys.argv[1]))' /absolute/path/to/home/self
```

In a room cloned from that self, copy `core/immune`, all eight seed checks
and this page from the upgraded seed, keep the scripts executable, commit
and push with an enrolled committer or a clean label. The incumbent shell
gate runs its shell checks and the incoming Python checks. The next push
runs the Python gate. Copy the new `ci/immune.yml` to the self's
`.github/workflows/immune.yml` too; an old workflow still forces `sh`.

## Checks

`core/immune` runs executable files in `core/immune.d/` at both tips, in
byte-sorted name order, even after a failure. Incumbent failures carry an
`old/` prefix. A change that deletes or rewrites a check must still pass
the incumbent checks as well as the incoming checks. The first push runs
only the incoming set. An absent check directory adds no checks.

Keep `10-readme`, `20-labels`, `30-index`, `40-guards`, `40-links`,
`45-scars`, `50-core-notice` and `55-floor` executable. Copying the
seed without their executable bits silently drops the checks. A failed
check's stderr is prefixed with its name; a silent failure is still
named. The gate and seed checks use Python 3 and only its standard library
plus git; they do not import brnrd. The hook and CI launcher stay shell,
and execute the committed gate directly. Checks may use any interpreter:
each executable runs through its own shebang. There is no interpreter
override (`LOOM_IMMUNE_SH` is removed).

`10-readme` refuses changed thread READMEs with missing or unclosed
frontmatter, malformed or duplicate keys, unbalanced quotes or lists,
missing required fields, unknown status or tense, reference tense without
settled status, a missing or invalid heading, or an id different from the
folder. `for` must be a string. The first push checks every README. The
shell grammar is preserved: whitespace-only lines are not empty, required
list values remain literal strings, and keys are ASCII names.
`30-index` extracts `core/loom/index` from the incoming tip and runs it
as `--rev <new> --check --old <old>`: it refuses when `INDEX.md` is not what
the recipe derives from that tree, when `CLAUDE.md` is not a copy of
`AGENTS.md`, or when either was deleted. A file absent at both tips passes,
so a self from before the index lands its first one through `send-self`.
The same run judges each `memory/scars/<domain>/index.md`: refused when it
differs from what the folder's scars derive, when it is missing (a folder
that had scars and no index at the old tip passes until one lands), or when it has no
scar beside it. A tip without the recipe adds no check.

`40-guards` judges the push's net change to `core/guards/`. A guard whose
`set-by` is `letter:<id>` is lifted when it is deleted, stops parsing,
changes `set-by` or `scope`, or loses any `[[paths]]` or `[[match]]`
entry; that needs a commit in the push carrying `Guard-Lifted: <id>`.
Adding entries or rewording `says` lands without one. The trailer proves
the citation exists, not what the letter says. A guard whose `set-by` is
`scar:<path>#<title-slug>` is read at every push: the path must be a file
under `memory/scars/` at the incoming tip and the slug one of its
headings', so splitting or deleting a scar refuses the landing until its
guard is repointed.

`40-links` reads every changed `.md` file at the incoming tip (every `.md`
on the first push) and refuses a relative markdown link whose target is not
a file or folder in that tree, a link into `people/` from outside `people/`,
or a wiki link. A link to `INDEX.md`, `CLAUDE.md` or the `index.md` of a
scar folder that holds a scar passes even before they exist: `send-self`
derives them at every landing. Inline links and
images are read; fenced blocks and inline code are not. Targets with a scheme and bare fragments pass. `40-links
--file PATH` judges one working file. A dead link that landed before the
check refuses only when its file is next changed.
`45-scars` reads every changed `.md` under `memory/scars/<domain>/` (every
one on the first push) and refuses a scar without a `trigger:` line or
without a YYYY-MM-DD date in its head: the frontmatter plus the first 10
non-blank lines after it, title included. A `trigger:` frontmatter key
counts. The folder's `index.md` and a file directly under `memory/scars/`
are not judged, and content is never judged. `45-scars --file PATH` judges
one working file.
`50-core-notice` never refuses: changes under `core/` print
`core changed: <paths>` for the person's notice.
`55-floor` refuses a push whose Held floor is past 8192 bytes. The floor
is the goal line, the now line and the no-open-attempt line of each active
goal at the incoming tip, plus the `## Held` heading. An attempt is a ledger
fact, not a git object, so this check counts open attempts as 0. The wish
verb refuses a link, and send-self refuses a goal write, when the same floor
with the live attempts is past the room. The message is three facts: the
floor's size, the room, and the open-attempt count per goal.
`55-floor --print <repo> <tip>` writes that floor.

## Labels and widening

`20-labels` walks every new commit. No `Loom-Label` refuses unless the
committer's email is in the incumbent `core/loom/people-commit` list
(the incoming list on the first push). Empty lists enroll nobody;
comments and blank lines are ignored. A push cannot enroll itself.
`init` enrolls the person's global git email for hand commits and stamps
the seed with its own clean label. Bodies receive one unenrolled identity
from the environment: the home's `author` when it is set, otherwise
`brnrd-loom <loom@localhost>`. A home whose author is enrolled starts no body.

A labeled commit is checked regardless of enrollment. `taint=1` requires
a `Widening` citing `people/<name>/agreement.md#<clause-id>`, with a
`{#clause-id}` marker at the incoming tip. Every widening citation is
validated, including on clean or unlabeled commits. Checks prove existence,
not the meaning of the clause. Audience must contain `self`. A taint
refusal names the strand.

`send_to_self` stamps each outgoing commit from the strand's fact fold,
overwrites body-written labels and drops body-written widening citations.
Only a widening supplied to the send call is stamped. Shown letters,
the parent at birth, taint facts, URL sources and non-empty jack error
logs feed the fold; leased strand senders contribute their own fold.

The jack observes `WebFetch` and `WebSearch`. Bash does not taint:
tainting every shell call would erase the label's usefulness. The sandbox
owns shell reach. A failed taint write is logged, and a non-empty jack
error log fails closed on the label while the work stays open.

On this host these controls stop accidents and honest injections. A body
running as the person can override its git identity, forge trailers or
rewrite facts and hooks. Enforcement needs protected forge checks and a
sandbox that fences the push credential and those writable surfaces.

## Merge drivers

`merge=union` applies to `memory/scars`, `memory/itches`, `memory/moves`
and `threads/*/notes`. Git provides it without driver configuration.
`threads/*/README.md` uses `loom-readme`: the configured text merge body
returns a README, and invalid output stops the rebase. `memory/stance.md`
uses git's ordinary merge because it has no README frontmatter. The
strand resolves a stop in its room and retries; the third stop aborts
that send. The driver does not judge the prose's meaning.
