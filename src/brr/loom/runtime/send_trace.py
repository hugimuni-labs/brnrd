"""Bounded diagnostics. Only known enums and scalars ever reach a log."""
import json
import re
import unicodedata

TRACE_CAP = 16_384


def clean_trace(raw: bytes) -> list[dict]:
    if len(raw) > TRACE_CAP:
        return []
    try:
        rows = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return []
    if not isinstance(rows, list) or len(rows) > 20:
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # No arbitrary diagnostic string: it could contain message text or a file name.
        def text(key):
            value = row.get(key)
            if not isinstance(value, str) or len(value) > 200:
                return ""
            return "".join(c for c in value if not unicodedata.category(c).startswith("C") and c not in "\r\n\u2028\u2029")
        step, error, at = text("step"), text("error"), text("at")
        if step not in {"owner", "files", "letters", "drafts"} or error != "no answer":
            continue
        if not re.fullmatch(r"[0-9T:Z.+-]{1,40}", at):
            continue
        attempt = row.get("attempt")
        if type(attempt) is not int or not 0 <= attempt <= 10000:
            continue
        out.append(dict(at=at, step=step, error=error, online=row.get("online") is True, attempt=attempt))
    return out


def press_time(value):
    """Client metadata only: it never replaces the ledger's arrival timestamp."""
    from datetime import datetime
    if not isinstance(value, str) or len(value) != 24:
        raise ValueError("invalid press time")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        raise ValueError("invalid press time") from None
    return value
