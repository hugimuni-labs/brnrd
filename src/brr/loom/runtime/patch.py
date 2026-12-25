"""Read the paths from a custom apply_patch call's patchText."""

import re

_HEADER = re.compile(r"\*\*\* (Add|Delete|Update) File: (.+)")


def paths(args: object) -> list[str]:
    """Accept the patch envelope and file/hunk grammar or raise ValueError."""
    patch = args.get("patchText") if isinstance(args, dict) else None
    if not isinstance(patch, str) or "\0" in patch:
        raise ValueError("expected patch text")
    lines = patch.strip().split("\n")
    lines = [line.removesuffix("\r") for line in lines]
    if len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        raise ValueError("expected begin and end markers with at least one file")
    files = []
    end = len(lines) - 1
    i = 1
    while i < end:
        header = _HEADER.fullmatch(lines[i])
        if not header:
            raise ValueError("expected a file header")
        op, path = header.groups()
        files.append(_path(path))
        i += 1
        if op == "Add":
            while i < end and lines[i].startswith("+"):
                i += 1
        elif op == "Update":
            if i < end and lines[i].startswith("*** Move to: "):
                files.append(_path(lines[i].removeprefix("*** Move to: ")))
                i += 1
            hunks = 0
            while i < end and (lines[i] == "@@" or lines[i].startswith("@@ ")):
                i += 1
                start = i
                while i < end and lines[i][:1] in {" ", "+", "-"}:
                    i += 1
                if i == start:
                    raise ValueError("empty update hunk")
                if i < end and lines[i] == "*** End of File":
                    i += 1
                hunks += 1
            if not hunks:
                raise ValueError("expected an update hunk")
    return files


def _path(path: str) -> str:
    if not path or path != path.strip() or "\r" in path:
        raise ValueError("invalid file path")
    return path
