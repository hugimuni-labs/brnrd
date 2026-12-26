"""What a shell call does, read from its command positions (threads/note-fit).

A note or a stamp asks one thing of a call: which program ran, with which
subcommand. So the call is split as the shell splits it, and each simple command
becomes a :class:`Command`: its ``chain`` (the program and its subcommands,
``gh pr merge``) and the ``words`` after it. A mark, an env prefix and a wrapper
(``sudo``, ``timeout 60``, ``xargs``) are stepped over; ``bash -c '…'``, ``$(…)``,
``uv run`` and ``brnrd runtime run --`` are entered, since what they carry runs.
Each stage of a pipeline is a command. Quoted text with a space in it is prose and
heredoc bodies are input: neither is ever a word of the call.

How deep a program's subcommands go is its own fact (:data:`DEPTH`): the ``merge``
of ``gh pr merge`` is a subcommand, the ``merge`` of ``grep merge x.md`` is an
argument, and so is the ``take`` of ``brnrd runtime update take``.

:func:`names` says whether a trigger phrase names a command. A phrase starts at a
command position; words after the chain are reached only from there
(``send --to channel:``). A command that only reads is named only by a phrase that
spells the read out (``gh pr checks``, never ``gh`` or ``grep``).
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple


@dataclass(frozen=True)
class Command:
    chain: tuple[str, ...]
    words: tuple[str, ...] = ()  # everything after the program that is not in the chain; prose as ""
    origin: str = ""  # the first program of the simple command: ``timeout`` for ``timeout 5 gh …``
    piped: bool = False  # it reads another command's output
    launched: bool = False  # ``brnrd runtime run -- <it>``: this call starts it and does not see its end

    @property
    def helps(self) -> bool:
        """It prints a usage text and does nothing else."""
        words = self.words[:self.words.index("--")] if "--" in self.words else self.words
        return "--help" in words or "help" in self.chain[1:2]

    @property
    def reads(self) -> bool:
        program, words = self.chain[0], self.words
        if self.helps:
            return True
        if program == "sed":
            return not any(re.match(r"-[a-zA-Z]*i|--in-place", w) for w in words)
        if program == "find":
            return not any(re.match(r"-(?:delete|exec|ok|fprint|fls)", w) for w in words)
        if program in READS:
            return True
        if program not in DEPTH or self.chain[1:2] == ("run",) and program in {"npm", "pnpm", "yarn", "bun"}:
            return False
        if self.chain[:2] == ("gh", "api"):
            return not any(re.match(r"-[XfF]|--(?:method|field|raw-field|input)\b", w) for w in words)
        if self.chain[:2] == ("brnrd", "runtime") and "--list" in (words[:words.index("--")] if "--" in words else words):
            return True
        return any(word in READ_VERBS for word in self.chain[1:])


class Word(NamedTuple):
    text: str  # the word with its prose out
    op: bool = False
    raw: str = ""  # as the shell hands it over
    subs: tuple[str, ...] = ()  # the commands substituted into it


#: How many words after the program name its subcommand; a program not here has none.
DEPTH = {
    "git": 1, "gh": 2, "glab": 2, "brnrd": 1, "npm": 1, "pnpm": 1, "yarn": 1, "bun": 1, "uv": 1, "pip": 1,
    "docker": 1, "podman": 1, "kubectl": 1, "systemctl": 1, "launchctl": 1, "brew": 1, "cargo": 1, "go": 1,
    "scw": 3, "aws": 2, "gcloud": 3, "stripe": 2, "upsun": 1, "flutter": 2, "xcrun": 1, "codex": 1,
    "claude": 1, "grok": 1, "opencode": 1, "sbx": 1, "ruff": 1, "alembic": 1, "terraform": 1, "playwright": 1,
}
#: A first subcommand that has subcommands of its own.
DEEPER = {("brnrd", "runtime"): 1, ("brnrd", "runtime", "lib"): 1, ("brnrd", "runtime", "kit"): 1,
          ("brnrd", "runtime", "mcp"): 1, ("npm", "run"): 1, ("pnpm", "run"): 1, ("yarn", "run"): 1, ("bun", "run"): 1,
          ("docker", "compose"): 1, ("git", "stash"): 1, ("git", "worktree"): 1}
#: Flags that take a value and may stand before a subcommand: ``git -C dir commit``.
LEADING = {
    "git": {"-C", "-c", "--git-dir", "--work-tree"}, "gh": {"-R", "--repo", "--hostname"},
    "npm": {"--prefix", "-w", "--workspace"}, "pnpm": {"-C", "--dir", "--filter"}, "docker": {"--context", "-H"},
    "kubectl": {"-n", "--namespace", "--context"}, "scw": {"-p", "--profile", "-c", "--config", "-o", "--output"},
    "aws": {"--profile", "--region", "--output"}, "uv": {"--project", "--directory"},
}
#: Programs that print and change nothing.
READS = frozenset({
    "cat", "head", "tail", "less", "more", "bat", "grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "jq", "yq",
    "cut", "tr", "sort", "uniq", "wc", "column", "nl", "fold", "comm", "cmp", "diff", "ls", "tree", "find", "fd",
    "stat", "file", "du", "df", "date", "cal", "echo", "printf", "pwd", "cd", "pushd", "popd", "which", "type",
    "whereis", "basename", "dirname", "realpath", "readlink", "ps", "pgrep", "lsof", "uptime", "whoami", "id",
    "hostname", "uname", "env", "printenv", "true", "false", "test", "[", "[[", "sleep", "wait", "shasum",
    "md5", "sha256sum", "xxd", "od", "strings", "man", "ffprobe",
})
#: Subcommands that print and change nothing, in any program that has subcommands.
READ_VERBS = frozenset({
    "view", "list", "ls", "status", "checks", "diff", "log", "logs", "show", "search", "watch", "info", "describe",
    "inspect", "version", "blame", "grep", "rev-parse", "rev-list", "ls-files", "ls-tree", "cat-file", "merge-base",
    "for-each-ref", "show-ref", "shortlog", "name-rev",
})
#: A program that runs the command after it: its flags that take a value, and its own operands.
WRAPPERS = {
    "sudo": ({"-u", "-g"}, 0), "doas": ({"-u"}, 0), "env": ({"-u", "--unset", "-C", "-S"}, 0), "nohup": (set(), 0),
    "time": (set(), 0), "command": (set(), 0), "exec": ({"-a"}, 0), "nice": ({"-n"}, 0), "setsid": (set(), 0),
    "caffeinate": ({"-t", "-w"}, 0), "stdbuf": ({"-i", "-o", "-e"}, 0), "timeout": ({"-k", "-s"}, 1),
    "gtimeout": ({"-k", "-s"}, 1), "xargs": ({"-n", "-I", "-P", "-L", "-d", "-s", "-E", "-a", "-J", "-R"}, 0),
}
SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
#: Interpreters whose first operand is the program: flags with a value, and flags that carry the code itself.
SCRIPTS = {"node": ({"-r", "--import", "--loader"}, {"-e", "-p", "--eval", "--print"}), "ruby": (set(), {"-e"}),
           "perl": (set(), {"-e", "-E"}), "python3": ({"-W", "-X"}, {"-c", "-m", "-"})}
_UV_VALUES = {"--with", "--python", "-p", "--extra", "--group", "--project", "--directory", "--env-file"}
# Shell grammar, not programs: a keyword opens a block around the command that acts, or closes one.
_OPENS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"}
_CLOSES = {"done", "fi", "esac", "}", "for", "case", "select", "in", "function"}
_OPS = ("&&", "||", "|", ";", "&", "\n", "(", ")", "`")
_HEREDOC = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1")
_PLAIN = re.compile(r"[A-Za-z][A-Za-z0-9_:-]*")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_PYTHON = re.compile(r"python[\d.]*")
_NESTED = 4


def _unheredoc(command: str) -> str:
    """The command without its heredoc bodies: what a heredoc feeds a program is its input, not the act."""
    out, lines, i = [], command.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        ends = [m.group(2) for m in _HEREDOC.finditer(line)]
        i += 1
        for end in ends:
            while i < len(lines) and lines[i].strip() != end:
                i += 1
            i += 1
    return "\n".join(out)


def _closing(text: str, i: int) -> int:
    """Where the ``)`` stands that closes a ``$(`` whose inside starts at ``i``; -1 when nothing does."""
    depth, quote = 1, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote:
            if quote == '"' and text.startswith("$(", i):
                end = _closing(text, i + 2)
                if end < 0:
                    return -1
                i = end
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if not depth:
                return i
        i += 1
    return -1


def _split(command: str) -> list[Word]:
    """Shell words and operators. A quoted part with a space in it is prose (a message, a pattern)
    and leaves its word's text; one without (``"$f"``, ``'gh'``) stays. Comments are dropped."""
    out: list[Word] = []
    text, raw, subs, has = [], [], [], False
    i, n = 0, len(command)

    def flush():
        nonlocal text, raw, subs, has
        if has:
            out.append(Word("".join(text), False, "".join(raw), tuple(subs)))
        text, raw, subs, has = [], [], [], False

    while i < n:
        c = command[i]
        if command.startswith("$(", i) and (end := _closing(command, i + 2)) >= 0:
            subs.append(command[i + 2:end])
            raw.append(command[i:end + 1])
            has, i = True, end + 1
            continue
        if c in "'\"":
            j, buf = i + 1, []
            while j < n and command[j] != c:
                if c == '"' and command.startswith("$(", j) and (end := _closing(command, j + 2)) >= 0:
                    subs.append(command[j + 2:end])
                    buf.append(command[j:end + 1])
                    j = end + 1
                    continue
                if c == '"' and command[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(command[j])
                j += 1
            quoted = "".join(buf)
            raw.append(quoted)
            if not any(ch.isspace() for ch in quoted):
                text.append(quoted)
            has, i = True, j + 1
            continue
        if c == "\\" and i + 1 < n:
            if command[i + 1] != "\n":
                text.append(command[i + 1])
                raw.append(command[i + 1])
                has = True
            i += 2
            continue
        if c in "<>" and command.startswith("&", i + 1) or c == "&" and command.startswith(">", i + 1):
            # ``2>&1``, ``<&3``, ``&>log``: a redirect is one word, not an operator.
            text.append(command[i:i + 2])
            raw.append(command[i:i + 2])
            has, i = True, i + 2
            continue
        if c == "#" and not has:
            while i < n and command[i] != "\n":
                i += 1
            continue
        op = next((o for o in _OPS if command.startswith(o, i)), None)
        if op:
            flush()
            out.append(Word(op, True, op))
            i += len(op)
            continue
        if c.isspace():
            flush()
        else:
            text.append(c)
            raw.append(c)
            has = True
        i += 1
    flush()
    return out


def read(command: str, _depth: int = 0) -> tuple[Command, ...]:
    """Every command a shell line runs, in order."""
    out: list[Command] = []
    current: list[Word] = []
    piped = False

    def end(next_piped: bool) -> None:
        nonlocal current, piped
        for word in current:
            if _depth < _NESTED:
                for sub in word.subs:
                    out.extend(read(sub, _depth + 1))
        out.extend(replace(c, piped=c.piped or piped) for c in _simple(current, _depth))
        current, piped = [], next_piped

    for word in _split(_unheredoc(command)):
        if word.op:
            end(word.text == "|")
        else:
            current.append(word)
    end(False)
    return tuple(out)


def _after_flags(words: list[Word], valued: set[str], stop: set[str] = frozenset()) -> int:
    """The index of the first operand, or of a flag in ``stop``."""
    i = 0
    while i < len(words) and words[i].text.startswith("-") and words[i].text not in stop:
        if words[i].text == "--":
            return i + 1
        i += 2 if words[i].text in valued else 1
    return i


def _simple(words: list[Word], depth: int) -> list[Command]:
    """The commands of one simple command: itself, and the ones it carries."""
    origin = ""
    while words:
        text = words[0].text
        if _ASSIGNMENT.match(text) or text in _OPENS:
            words = words[1:]
            continue
        name = Path(text).name
        if not name or name in _CLOSES:
            return []
        origin = origin or name
        if name not in WRAPPERS:
            break
        if name == "command" and len(words) > 1 and words[1].text in {"-v", "-V"}:
            return [Command(("which",), (), origin)]
        valued, operands = WRAPPERS[name]
        words = words[1:]
        words = words[_after_flags(words, valued):][operands:]
    if not words:
        return []
    return [replace(c, origin=origin) for c in _program(Path(words[0].text).name, words[1:], depth)]


def _program(name: str, rest: list[Word], depth: int) -> list[Command]:
    if _PYTHON.fullmatch(name):
        name = "python3"
        if [w.text for w in rest[:2]] == ["-m", "brr.loom.runtime"]:
            name, rest = "brnrd", [Word("runtime", False, "runtime"), *rest[2:]]
    chain, want, i, skipped = [name], DEPTH.get(name, 0), 0, []
    lead = LEADING.get(name, set())
    while want and i < len(rest):
        text = rest[i].text
        if text.startswith("-") and text != "--":
            step = 2 if text in lead else 1
            skipped += rest[i:i + step]
            i += step
            continue
        if not _PLAIN.fullmatch(text):
            break
        chain.append(text)
        want += DEEPER.get(tuple(chain), 0) - 1
        i += 1
    words = [*skipped, *rest[i:]]
    this = Command(tuple(chain), tuple(w.text for w in words))
    inner: list[Command] = []
    if depth >= _NESTED:
        return [this]
    if name in SHELLS:
        at = next((k for k, w in enumerate(rest) if re.fullmatch(r"-[a-z]*c", w.text)), None)
        if at is not None and at + 1 < len(rest):
            inner = list(read(rest[at + 1].raw, depth + 1))
        elif at is None:
            inner = _carried(rest[_after_flags(rest, {"-o"}):], depth)
    elif name in SCRIPTS:
        valued, code = SCRIPTS[name]
        script = rest[_after_flags(rest, valued, code):]
        if script and script[0].text == "-m":
            inner = _carried(script[1:], depth)
        elif script and script[0].text not in code:
            inner = _carried(script, depth)
    elif name == "npx" or chain[:2] == ["uv", "run"]:
        inner = _carried(words[_after_flags(words, _UV_VALUES if name == "uv" else {"-p", "--package"}):], depth)
    elif chain[:3] == ["brnrd", "runtime", "run"]:
        at = next((k for k, w in enumerate(words) if w.text == "--"), None)
        if at is not None:
            this = replace(this, words=this.words[:at])
            inner = [replace(c, launched=True) for c in _carried(words[at + 1:], depth)]
    return [this, *inner]


def _carried(words: list[Word], depth: int) -> list[Command]:
    return _simple(words, depth + 1) if words else []


# --- phrases ----------------------------------------------------------------

@lru_cache(maxsize=4096)
def _tokens(phrase: str) -> tuple[str, ...]:
    """A phrase as a command's words: ``python -m brr.loom.runtime`` is ``brnrd runtime``."""
    tokens = tuple(phrase.split())
    if tokens and _PYTHON.fullmatch(tokens[0]):
        tokens = ("python3", *tokens[1:])
        if tokens[1:3] == ("-m", "brr.loom.runtime"):
            tokens = ("brnrd", "runtime", *tokens[3:])
    return tokens


def _word_is(token: str, word: str) -> bool:
    """A token names a word whole; one that ends in ``:`` or ``/`` is a prefix, and a path names what is in it."""
    if token == word:
        return True
    if token.startswith("<<") or token[-1:] in (":", "/"):
        return word.startswith(token)
    return "/" in token and bool(re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", word))


def _rest_named(tokens: tuple[str, ...], command: Command) -> bool:
    """The phrase's tokens past the chain: a flag the command has, the value a flag has, an operand."""
    words, value, used = command.words, None, set()
    for token in tokens:
        if token.startswith("-") and len(token) > 1:
            at = next((i for i, w in enumerate(words)
                       if i not in used and (w == token or w.startswith(token + "="))), None)
            if at is None:
                return False
            used.add(at)  # ``send --re --re`` is a send with two of them
            _, eq, joined = words[at].partition("=")
            value = joined if eq else words[at + 1] if at + 1 < len(words) else ""
        elif value is not None:
            if not _word_is(token, value):
                return False
            value = None
        elif command.reads or not any(_word_is(token, w) for w in words):
            return False  # what a read looks at is its pattern or its file
    return True


def names(phrase: str, command: Command, any_read: bool = False) -> bool:
    """Whether a phrase names this command: it starts at a command position and goes on from there.

    A read is named only when spelled out to its last subcommand or by a flag, and a usage text
    only by its ``--help``; ``any_read`` drops that, for a stamp of what a call reached."""
    tokens, chain = _tokens(phrase), command.chain
    if not tokens:
        return False
    if command.helps and not any_read and "--help" not in tokens:
        return False
    for start, verb in enumerate(chain):
        if verb != tokens[0]:
            continue
        run = 1
        while run < len(tokens) and start + run < len(chain) and tokens[run] == chain[start + run]:
            run += 1
        left, at_end = tokens[run:], start + run == len(chain)
        if left and not at_end and not left[0].startswith("-"):
            continue
        if command.reads and not any_read and (len(tokens) == 1 or not (left or at_end)):
            continue
        if _rest_named(left, command):
            return True
    return False


#: The subcommands a phrase may start at, by what stands before them. A phrase that starts at
#: another one is still matched at the call; :func:`callable_phrase` only cannot vouch for it.
SUBCOMMANDS = {
    "git": frozenset({
        "add", "am", "apply", "bisect", "branch", "checkout", "cherry-pick", "clean", "clone", "commit", "config",
        "fetch", "filter-branch", "filter-repo", "gc", "init", "merge", "mv", "pull", "push", "rebase", "remote", "reset", "restore", "revert", "rm",
        "stash", "submodule", "switch", "tag", "update-ref", "worktree", *READ_VERBS}),
    "gh pr": frozenset({"checkout", "close", "comment", "create", "edit", "merge", "ready", "reopen", "review",
                        "update-branch", *READ_VERBS}),
    "gh": frozenset({"api", "auth", "issue", "pr", "release", "repo", "run", "secret", "workflow"}),
    "npm": frozenset({"ci", "install", "publish", "run", "test"}),
    "docker": frozenset({"build", "compose", "exec", "prune", "run"}),
    "brnrd runtime update": frozenset({"hold", "show", "take"}),
}


#: Programs a call here runs that may not be on the PATH of the process that checks a note.
PROGRAMS = frozenset({
    "pytest", "ffmpeg", "curl", "wget", "ssh", "scp", "rsync", "rm", "cp", "mv", "mkdir", "touch", "chmod", "ln", "tar",
    "kill", "pkill", "open", "osascript", "screen", "screencapture", "swiftc", "sqlite3", "psql", "make", "crontab",
})


def callable_phrase(phrase: str, runtime_verbs: Iterable[str] = ()) -> bool:
    """Whether some shell call could be named by this phrase: it starts with a program or a
    subcommand, goes on in arguments and not in prose (``loom suite stalls``), and the command
    it spells is one :func:`names` answers to."""
    tokens = _tokens(phrase)
    if not tokens:
        return False
    heads = [prefix for prefix, verbs in SUBCOMMANDS.items() if tokens[0] in verbs]
    if tokens[0] in runtime_verbs:
        heads.append("brnrd runtime")
    if any(tokens[0] in known for known in (PROGRAMS, DEPTH, READS, WRAPPERS, SHELLS, SCRIPTS)) or shutil.which(tokens[0]):
        heads.append("")
    spelled = " ".join(tokens)
    return any(names(phrase, command) and _arguments(command)
               for head in heads for command in read(f"{head} {spelled}"))


def _arguments(command: Command) -> bool:
    """Each word is a flag, a flag's value, a word its verb takes, or no plain word: a path, an address, a number."""
    words, own = command.words, SUBCOMMANDS.get(" ".join(command.chain), frozenset())
    return all(word.startswith("-") or (i and words[i - 1].startswith("-")) or word in own
               or not re.fullmatch(r"[A-Za-z'-]+", word) for i, word in enumerate(words))


def person(command: Command) -> str:
    """The address a send to a person goes to; ``""`` for any other command, a thread or a note."""
    if command.chain[:3] != ("brnrd", "runtime", "send") or "--note" in command.words or command.helps:
        return ""
    words = command.words
    for i, word in enumerate(words):
        to = word[5:] if word.startswith("--to=") else words[i + 1] if word == "--to" and i + 1 < len(words) else ""
        if to:
            return "" if to.startswith("thread:") or to == "-" else to
    return ""
