"""Optional body fuel, refreshed off the tick and cached per home and shell."""

import fcntl
import json
import math
import os
import re
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from brr.grok_usage import LOCAL_KEY_EXPIRED

from .adapters import resolve
from .home import atomic_write
from .providers import PROVIDERS, configured
from .selfrepo import _env_without_pin
from .tick_inputs import once, read_json, read_json_value, read_value

CACHE_TTL = 300
REFRESH_INTERVAL = 600
PROBE_INTERVAL = 60
# A refresh still running past this reads as unknown fuel, so a wanted body
# starts: on 10-31 one blocked refresh held every wake pending for ten hours.
STUCK_AFTER = 120
#: Seconds a collector gets before its probe is killed.
PROBE_TIMEOUT = 15
#: Shells whose probe needs longer under load: claude's TUI scrape boots a
#: terminal, codex's app-server takes a backend round trip, kiro boots its agent.
PROBE_TIMEOUTS = {"claude": 25, "codex": 20, "kiro": 25}
#: A reading older than this shows its age on the strip and the status line.
STALE_AFTER = 600
_REFRESHING = set()
_STARTED: dict[Path, float] = {}


class StuckRefresh(RuntimeError):
    """A usage refresh that has not returned within ``STUCK_AFTER``."""


def shells(home):
    names = set()
    for root in (Path(__file__).parent / "bodies", home.root / "loom/bodies"):
        if root.is_dir():
            names.update(p.name for p in root.iterdir() if p.is_dir())
    for name in sorted(names):
        # A provider is a shell only once its key is named.
        if name in PROVIDERS and not configured(home, name):
            continue
        try:
            folder = resolve(home, name)
        except ValueError:
            continue
        if (folder / "usage").is_file():
            yield name


def print_windows(rows, *, error: str | None = None, state: str | None = None,
                  reason: str | None = None, credits: dict | None = None) -> None:
    windows = [{"name": name, "left_pct": left,
                "resets_at": datetime.fromtimestamp(reset, timezone.utc).isoformat() if reset else None}
               for name, left, reset in rows if left is not None]
    # An error wins over a named state. Unmetered with no windows is a reading.
    known = state == "unmetered" and not error
    if not windows and not error and not known:
        raise SystemExit(1)
    payload = {"windows": windows, "credits": credit_reading({"credits": credits})}
    if error:
        payload["error"] = error
    elif known:
        payload["state"] = "unmetered"
        if isinstance(reason, str) and reason.strip():
            payload["reason"] = reason
    print(json.dumps(payload))


def _windows(rows) -> list[dict]:
    """Validated window rows from a reading's ``windows`` list."""
    found = []
    for window in rows if isinstance(rows, list) else []:
        if not isinstance(window, dict):
            continue
        left = window.get("left_pct")
        if (isinstance(left, (int, float)) and not isinstance(left, bool)
                and math.isfinite(left) and left <= 100
                and isinstance(window.get("name"), str) and window["name"]):
            found.append(window)
    return found


def _last_good(previous) -> tuple[float, list[dict]] | None:
    """The previous reading's windows and their own ``at``, when it had a good reading."""
    if not isinstance(previous, dict):
        return None
    try:
        at = float(previous["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(at):
        return None
    windows = _windows(previous.get("windows"))
    return (at, windows) if windows else None


def _refresh(path, script, after=0) -> None:
    at, windows = time.time(), []
    error = None
    state = None
    reason = None
    credits = {"available": None}
    proc = None
    claim = None
    attempted = False
    previous = None
    try:
        # The persistent file records attempts, including collectors that fail
        # or whose jack process exits. flock releases on process death, so no
        # stale claim can survive the collector's 15-second lifetime.
        path.parent.mkdir(parents=True, exist_ok=True)
        claim = path.with_suffix(".lock").open("a+")
        try:
            fcntl.flock(claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        claim.seek(0)
        previous_claim = claim.read().strip()
        if previous_claim and float(previous_claim) >= after and 0 <= at - float(previous_claim) < PROBE_INTERVAL:
            return
        claim.seek(0)
        claim.truncate()
        claim.write(str(at))
        claim.flush()
        attempted = True
        valid, old = read_json(path)
        if valid and isinstance(old, dict):
            previous = old
        env = _env_without_pin()
        # A hook starts this too and exits first. The probe is the loom's: with the room in its environment or its
        # cwd, the stop's check for leftover processes took it for the body's own and held the rest on it.
        env.pop("BRNRD_ROOM", None)
        env["BRNRD_GAUGE_HOME"] = str(path.parents[2])
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[3]) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.Popen([str(script)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=env, cwd=path.parents[2], start_new_session=True)
        timeout = PROBE_TIMEOUTS.get(path.stem, PROBE_TIMEOUT)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            out = b""
            error = f"probe timed out after {timeout}s"
        if error is None and proc.returncode != 0:
            error = f"probe exited {proc.returncode}"
        if error is None:
            try:
                payload = json.loads(out)
                if not isinstance(payload, dict) or not isinstance(payload.get("windows"), list):
                    raise ValueError("no windows list")
            except (ValueError, TypeError):
                error = "probe wrote no reading"
            else:
                if isinstance(payload.get("error"), str) and payload["error"].strip():
                    error = payload["error"]
                elif payload.get("state") == "unmetered":
                    state = "unmetered"
                    if isinstance(payload.get("reason"), str) and payload["reason"].strip():
                        reason = payload["reason"]
                windows = _windows(payload["windows"])
                credits = credit_reading(payload)
    except (OSError, ValueError, KeyError, TypeError):
        if attempted and error is None:
            error = "probe failed"
        windows, state, reason = [], None, None
    finally:
        try:
            if proc is not None and proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                # A child stuck in the kernel ignores SIGKILL: leave it rather
                # than hold the gauge on an unbounded wait.
                proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            if attempted:
                attempted_at = at
                if path.stem == "grok" and error == LOCAL_KEY_EXPIRED:
                    windows = _exhausted_week(path, at)
                    if windows:
                        error = None
                elif error and not windows:
                    # A failed probe keeps the last good windows with their own
                    # `at`, so the row shows as stale with its age instead of
                    # vanishing.
                    kept = _last_good(previous)
                    if kept is not None:
                        at, windows = kept
                body = {"at": at, "windows": windows, "credits": credits}
                if error:
                    body["error"] = error
                    body["failed_at"] = attempted_at
                elif state == "unmetered":
                    body["state"] = state
                    if reason:
                        body["reason"] = reason
                samples = _kept_samples(path, at)
                if samples:
                    body["samples"] = samples
                atomic_write(path, json.dumps(body) + "\n")
        finally:
            if claim is not None:
                claim.close()
            _REFRESHING.discard(path)
            _STARTED.pop(path, None)
            if attempted:
                # A start waits on this reading: the loop should not wait a breath to see it.
                from .wake import NAME, poke_path
                poke_path(path.parent.parent / NAME)


def _stuck(path) -> float | None:
    """How long the refresh of ``path`` has run, once past ``STUCK_AFTER``."""
    started = _STARTED.get(path) if path in _REFRESHING else None
    age = time.monotonic() - started if started is not None else 0
    return age if age >= STUCK_AFTER else None


def check_stuck() -> None:
    """Raise for refreshes past ``STUCK_AFTER``: the loop's guard makes it ``loom.degraded``."""
    stuck = sorted((path.stem, age) for path in list(_REFRESHING) if (age := _stuck(path)) is not None)
    if stuck:
        raise StuckRefresh("usage refresh stuck, gauge read as unknown: " + ", ".join(
            f"{name} for {age:.0f}s" for name, age in stuck))


def reading(home, shell: str, after: float = 0, *, fresh=False, cached_only=False, display=None):
    """None while refreshing; an empty reading means the gauge is unknown,
    as does a refresh still running past ``STUCK_AFTER``.

    ``cached_only`` never starts a collector; stale or absent fuel is None.
    ``display`` watches a render consumer's projection while returning the raw reading.
    """
    path = home.root / "loom/usage" / f"{shell}.json"

    def collector():
        try:
            script = resolve(home, shell) / "usage"
        except ValueError:
            return None
        return script if script.is_file() else None

    script = once("usage-collector", (home.root, shell), collector)
    if script is None:
        return {"windows": []}

    def current(payload, _stamp):
        value = _current_reading(payload, after, fresh)
        return display(value), value

    if display is None:
        valid, payload = read_json(path)
        value = _current_reading(payload if valid else None, after, fresh)
    else:
        value = read_json_value(path, current)
    if value is None and not cached_only:
        path = once("usage-path", path, path.resolve)
        if _stuck(path) is not None:
            value = {"windows": []}
        elif path not in _REFRESHING:
            _REFRESHING.add(path)
            _STARTED[path] = time.monotonic()
            threading.Thread(target=_refresh, args=(path, script, after) if fresh else (path, script), daemon=True).start()
    return value


def _current_reading(payload, after, fresh, *, allow_stale=False):
    # A reset invalidates older readings, even within the usual cache TTL.
    try:
        if payload is not None:
            now = time.time()
            windows = payload["windows"]
            after = max([after] + [_reset(w) for w in windows if _reset(w) <= now])
            age = now - payload["at"]
            if age >= 0 and (allow_stale or age < CACHE_TTL) and (
                    payload["at"] > after or not fresh and not windows):
                return payload
            # The display keeps the old windows and their age. A completed
            # failed probe still releases a start or a post-exit check. Otherwise
            # every retry looks pending and resets the stuck-probe timer.
            failed = payload.get("failed_at")
            if (not allow_stale and collector_failed(payload) and failed is not None
                    and failed > after and 0 <= now - failed < CACHE_TTL):
                return {"at": failed, "windows": [], "error": payload["error"]}
    except (ValueError, KeyError, TypeError):
        pass
    return None


def last_reading(home, shell: str):
    """The newest reading on disk, however old, until a reset passes it. Starts no collector: for a
    verb that decides now and must not read "refreshing" as "no fuel"."""
    valid, payload = read_json(home.root / "loom/usage" / f"{shell}.json")
    if not valid or not isinstance(payload, dict) or collector_failed(payload):
        return None
    return _current_reading(payload, 0, False, allow_stale=True)


def _reset(window) -> float:
    try:
        return datetime.fromisoformat(window["resets_at"]).timestamp()
    except (ValueError, TypeError, KeyError):
        return 0


def _exhausted_week(path: Path, at: float) -> list[dict]:
    # Local expiry prevented a billing request. Keep the last confirmed dry
    # week until its reset. A rejection from billing takes the usual error path.
    valid, previous = read_json(path)
    if not valid or not isinstance(previous, dict) or previous.get("error"):
        return []
    windows = previous.get("windows")
    if not isinstance(windows, list):
        return []
    return [window for window in windows
            if isinstance(window, dict) and window.get("name") == "week"
            and window.get("left_pct") == 0 and _reset(window) > at]


def credit_reading(payload) -> dict:
    """Normalize optional collector evidence, including older gauges."""
    credits = (payload or {}).get("credits")
    if (payload or {}).get("error") or not isinstance(credits, dict):
        return {"available": None}
    available = credits.get("available")
    result = {"available": available if isinstance(available, bool) else None}
    for key in ("balance", "limit", "used"):
        amount = credits.get(key)
        if type(amount) in (float, int) and math.isfinite(amount):
            result[key] = amount
    for key in ("currency", "resets_at"):
        if isinstance(credits.get(key), str):
            result[key] = credits[key]
    return result


def on_credits(home, shell: str, payload, config, now=None, facts=None) -> bool:
    """A dry plan window this body's credits tanks cover: native credits, or its key."""
    from . import tanks

    now = time.time() if now is None else now
    dry = [window for window in gauge_windows(payload) or ()
           if isinstance(window.get("left_pct"), (int, float))
           and window["left_pct"] <= config.hold_floor_pct]
    if not dry or any(not tanks.is_plan_window(window) for window in dry):
        return False
    return (tanks.native_usable(home, shell, payload, config, now)
            or tanks.key_usable(home, shell, config, now, facts=facts))


def dry_until(home, shell: str):
    """When an exhausted window refills, or None. None also while refreshing
    or unknown: a caller that is already parked keeps waiting on None."""
    return _dry_until(home, shell, on_key=False)


def dry_until_for(home, shell: str, *, on_key: bool = False, tank: str = ""):
    """``dry_until`` for a seated body; ``on_key`` says it is booted on its key tank,
    so a dry plan window that tank covers does not hold it; ``tank`` is a tank named
    in the body label (``key``, ``native``, ``plan``)."""
    if not on_key and not tank:
        return dry_until(home, shell)
    return _dry_until(home, shell, on_key=on_key, tank=tank)


def dry_window(home, shell: str, *, on_key: bool = False, tank: str = "", held=False):
    """The dry window of the latest reading that refills last, and its reset (epoch seconds).

    ``(window, until)`` in the same terms as ``dry_until``: a dry window with
    no reset ahead falls back to fifteen minutes from now. None when the
    reading is unknown or no window gates this seat. A confirmed hook hold
    may describe its last reading while the collector refreshes it.
    """
    from .config import load_config
    from . import tanks

    value = reading(home, shell)
    if value is None and held:
        valid, payload = read_json(home.root / "loom/usage" / f"{shell}.json")
        if valid:
            value = _current_reading(payload, 0, False, allow_stale=True)
    dry = tanks.dry_windows(home, shell, value, load_config(home.root), on_key=on_key, tank=tank)
    if not dry:
        return None
    now = time.time()

    def refill(window):
        at = _reset(window)
        return at if at > now else now + 900

    return max(dry, key=refill), max(refill(window) for window in dry)


def _dry_until(home, shell: str, *, on_key: bool = False, tank: str = ""):
    found = dry_window(home, shell, on_key=on_key, tank=tank)
    return found[1] if found else None


def fuel(home, shell: str) -> str:
    def display(value):
        parts = [f"{w['name']} {w['left_pct']:g}%" for w in value["windows"]] if value else []
        return f"fuel {shell} " + " ".join(parts) if parts else ""

    return display(reading(home, shell, display=display))


_SHELL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
#: Board error code for an unsuccessful quota reading.
FAILS = "fails"
QUOTA_UNAVAILABLE = "quota unavailable"
#: A known steady state: the plan exposes no quota, so the line does not say ``fails``.
UNMETERED = "unmetered"
#: What a person reads for a shell whose collector knows there is no gauge: never "free".
NO_USAGE_READOUT = "no usage readout"
#: One wording for a stored grok key past its expiry, on the strip and the status line.
KEY_EXPIRED_WORDS = "key expired, run grok once"


def error_words(payload) -> str | None:
    """A plain, safe wording for a known collector error; None means use the surface's own word."""
    if isinstance(payload, dict) and payload.get("error") == LOCAL_KEY_EXPIRED:
        return KEY_EXPIRED_WORDS
    return None


def reading_age(payload, now: float | None = None) -> float | None:
    """Seconds since the reading's own ``at``, or None when it has no usable stamp."""
    if not isinstance(payload, dict):
        return None
    try:
        at = float(payload["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(at):
        return None
    now = time.time() if now is None else now
    return max(0.0, now - at)


def age_words(seconds: float) -> str:
    """A short age: ``<1m``, ``15m``, ``2h``, ``3d``."""
    if seconds < 60:
        return "<1m"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    return f"{hours}h" if hours < 24 else f"{hours // 24}d"


def _stale_words(payload, now: float) -> str:
    """The stale/age suffix for a status-line row, or '' when the reading is fresh."""
    failed = collector_failed(payload)
    age = reading_age(payload, now)
    if not failed and (age is None or age < STALE_AFTER):
        return ""
    when = f"{age_words(age)} ago" if age is not None else "age unknown"
    return f" (stale, read {when})" if failed else f" (read {when})"


def gauge_windows(payload) -> list[dict] | None:
    """Windows the status line would show, or None when the file is not a reading.

    An empty list is a reading with nothing to draw. The board header uses this
    same list, so a gauge the status line hides stays off the header.
    """
    if not isinstance(payload, dict):
        return None
    windows = payload.get("windows")
    if not isinstance(windows, list):
        return None
    try:
        at = float(payload["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(at):
        return None
    found = []
    for window in windows:
        if not isinstance(window, dict):
            continue
        left, name = window.get("left_pct"), window.get("name")
        if isinstance(left, bool) or not isinstance(left, (int, float)) or not math.isfinite(left):
            continue
        if left > 100 or not isinstance(name, str) or not name:
            continue
        row = {"name": name, "left_pct": left}
        if window.get("resets_at"):
            row["resets_at"] = window["resets_at"]
        total = window.get("ai_credit_total")
        if type(total) is int and 0 < total <= 2**53 - 1 and 0 <= left <= 100 and _reset(row):
            row["ai_credit_total"] = total
        found.append(row)
    return found


def collector_failed(payload) -> bool:
    """True when the collector wrote an error string. The text stays in the file."""
    if not isinstance(payload, dict):
        return False
    error = payload.get("error")
    return isinstance(error, str) and bool(error.strip())


def known_unmetered(payload) -> bool:
    """True when the collector named ``unmetered`` and wrote no error.

    An error string wins, so a failed probe is never read as this state.
    Windows, when the reading has any, still draw ahead of the word.
    """
    return isinstance(payload, dict) and payload.get("state") == UNMETERED and not collector_failed(payload)


def week_pace(window, now=None):
    """Time remaining at even weekly spend, and days of fuel ahead of it."""
    now = time.time() if now is None else now
    reset = _reset(window)
    if not now < reset <= now + 7 * 86400:
        return None
    days = (reset - now) / 86400
    return days, days / 7 * 100, window["left_pct"] / 100 * 7 - days


def window_text(window):
    if total := window.get("ai_credit_total"):
        left = total * window["left_pct"] / 100
        reset = datetime.fromtimestamp(_reset(window), timezone.utc)
        return f"≈{left:.1f}".removesuffix(".0") + f" / {total} AI credits left · resets {reset:%Y-%m-%d %H:%MZ}"
    text = f"{window['name']} {window['left_pct']:g}%"
    pace = week_pace(window) if window['name'] == 'week' else None
    if pace is not None:
        days, left, ahead = pace
        text += (f" left · {days:.1f}d to reset · pace {left:.0f}%"
                 f" · {abs(ahead):.1f}d {'ahead' if ahead > 0 else 'behind'}")
    return text


# A sample younger than this is noise, not an hour's burn.
_PACE_MIN = 20 * 60
# Keep two hours, so the hour the line needs is still in the file.
_SAMPLE_KEEP = 2 * 3600


def _sample_row(payload) -> dict | None:
    """One reading reduced to the time and each window's level."""
    if not isinstance(payload, dict):
        return None
    try:
        at = float(payload["at"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(at):
        return None
    windows = []
    for window in payload.get("windows") or []:
        if not isinstance(window, dict) or not isinstance(window.get("name"), str):
            continue
        left = window.get("left_pct")
        if isinstance(left, bool) or not isinstance(left, (int, float)) or not math.isfinite(left):
            continue
        windows.append({"name": window["name"], "left_pct": left})
    return {"at": at, "windows": windows}


def _kept_samples(path, at: float) -> list[dict]:
    """Earlier readings still inside two hours, including the file about to be replaced."""
    try:
        previous = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    rows = []
    if isinstance(previous, dict):
        for raw in previous.get("samples") or []:
            if isinstance(raw, dict):
                row = _sample_row(raw)
                if row is not None:
                    rows.append(row)
        current = _sample_row(previous)
        if current is not None:
            rows.append(current)
    kept = {}
    for row in rows:
        if 0 < at - row["at"] <= _SAMPLE_KEEP:
            kept[row["at"]] = row
    return [kept[stamp] for stamp in sorted(kept)][-48:]


def _session_level(row) -> float | None:
    for window in row.get("windows") or []:
        if isinstance(window, dict) and window.get("name") == "session":
            left = window.get("left_pct")
            if isinstance(left, (int, float)) and not isinstance(left, bool):
                return float(left)
    return None


def session_pace(payload, now=None) -> dict | None:
    """Burn of the session window over the last hour.

    None when the reading has no session window. ``known`` is false until a
    sample at least twenty minutes old exists: one reading cannot say a burn.
    ``falling`` is false when the level did not drop. ``about_h`` is the dry
    time rounded to an hour, so the sentence stays still while a percent ticks.
    """
    if not isinstance(payload, dict):
        return None
    windows = gauge_windows(payload)
    if not windows:
        return None
    session = next((window for window in windows if window["name"] == "session"), None)
    if session is None:
        return None
    now = time.time() if now is None else now
    try:
        read_at = float(payload["at"])
    except (KeyError, TypeError, ValueError):
        return None
    found = []
    for raw in payload.get("samples") or []:
        if not isinstance(raw, dict):
            continue
        try:
            stamp = float(raw["at"])
        except (KeyError, TypeError, ValueError):
            continue
        left = _session_level(raw)
        if left is None or not _PACE_MIN <= now - stamp <= _SAMPLE_KEEP:
            continue
        found.append((stamp, left))
    pace = {"left_pct": session["left_pct"], "read_at": read_at,
            "resets_at": session.get("resets_at"), "known": False, "falling": False}
    if not found:
        return pace
    old_at, old_left = min(found, key=lambda row: abs((now - row[0]) - 3600))
    hours = (read_at - old_at) / 3600
    if hours <= 0:
        return pace
    burn = (old_left - session["left_pct"]) / hours
    pace["known"] = True
    pace["burn_pct_per_h"] = burn
    if burn <= 0:
        return pace
    dry_h = session["left_pct"] / burn
    dry_at = read_at + dry_h * 3600
    reset = _reset(session)
    pace.update(falling=True, dry_h=dry_h, dry_at=dry_at,
                about_h=0 if dry_h < 0.5 else max(1, round(dry_h)),
                before_reset=bool(reset) and dry_at < reset)
    return pace


def session_pace_line(pace) -> str:
    """The sentence the board and the body's boundary both say."""
    if not pace:
        return ""
    if not pace.get("known"):
        return "session pace: one reading, burn not known yet"
    if not pace.get("falling"):
        return "session pace: not falling"
    when = "under 1h" if pace.get("about_h") == 0 else f"about {pace['about_h']}h"
    which = "before" if pace.get("before_reset") else "after"
    return f"session pace: dry in {when}, {which} the reset"


def _past_reset(payload, now: float) -> bool:
    """True when ``at`` is older than the newest reset that has already passed.

    A reset still in the future does not count: every sample is older than a
    clock that has not arrived, and the mark would sit on every gauge.
    """
    passed = [_reset(window) for window in payload["windows"]
              if isinstance(window, dict) and 0 < _reset(window) <= now]
    return bool(passed) and float(payload["at"]) < max(passed)


def usage_files(home):
    folder = home.root / "loom" / "usage"

    def observe():
        files = once("usage-files", folder, lambda: sorted(folder.glob("*.json")))
        return tuple(files), files

    files = read_value(folder, observe)
    names = {path.name for path in files}
    if "opencode-go.json" in names and configured(home, "opencode-go"):
        # opencode reads the same OpenCode Go plan through opencode-go when its key is named.
        files = [path for path in files if path.name != "opencode.json"]
    return files


def _shell_readings(home):
    for path in usage_files(home):
        name = path.stem
        if not _SHELL_NAME.fullmatch(name):
            continue
        valid, payload = read_json(path)
        if valid and (windows := gauge_windows(payload)) is not None:
            yield name, payload, windows


def _lapsing(name, payload):
    windows = gauge_windows(payload)
    if windows is None:
        return ""
    now = time.time()
    failed = collector_failed(payload)
    live = [] if failed else [
        f"{w['name']} {max(0, w['left_pct']):g}% at "
        f"{datetime.fromtimestamp(_reset(w), timezone.utc):%Y-%m-%d %H:%MZ}"
        for w in windows if _reset(w) > now]
    if live:
        return f"{name} " + ", ".join(live)
    if failed and windows:
        age = reading_age(payload, now)
        when = f"read {age_words(age)} ago" if age is not None else "age unknown"
        return f"{name} stale, {when}"
    if known_unmetered(payload):
        return f"{name} {NO_USAGE_READOUT}"
    return f"{name} lapse unknown"


def lapsing_fuel(home) -> str:
    """Report each live window separately because quotas can overlap."""
    readings = []
    for path in usage_files(home):
        name = path.stem
        if not _SHELL_NAME.fullmatch(name):
            continue

        def project(payload, _stamp, name=name):
            text = _lapsing(name, payload)
            return text, text

        if text := read_json_value(path, project):
            readings.append(text)
    return "fuel lapsing if unspent: " + (" · ".join(readings) or "no readings")


def shell_fuels(home, facts=None) -> dict[str, str]:
    """Window text per shell with a reading in ``loom/usage``.

    A shell with no file, or a file that yields no windows and no error, is
    omitted. A collector error with no window is shown as quota unavailable,
    or the known fault's own words (grok's expired key). A reading whose
    state is ``unmetered``, with no window and no error, is "no usage readout": a
    known gap, not a failure and never "free". A reading older than its newest
    reset that has already passed is kept and marked with ``?``
    (``grok week 45%?``): dropping it is how a full tank was read as dry. A failed probe hides historical percentages but keeps their age.
    """
    from .config import load_config
    config = load_config(home.root)
    now, found = time.time(), {}
    for name, payload, windows in _shell_readings(home):
        parts = [window_text(window) for window in windows]
        if parts and collector_failed(payload):
            found[name] = (error_words(payload) or QUOTA_UNAVAILABLE) + _stale_words(payload, now)
        elif parts:
            text = " ".join(parts) + ("?" if _past_reset(payload, now) else "")
            if on_credits(home, name, payload, config, now):
                text += " (on credits)"
            found[name] = text + _stale_words(payload, now)
        elif gauge_windows(payload) is not None and known_unmetered(payload):
            found[name] = NO_USAGE_READOUT
            if name == "agy" and payload.get("reason"):
                found[name] += f" ({payload['reason']})"
        elif gauge_windows(payload) is not None and collector_failed(payload):
            found[name] = error_words(payload) or QUOTA_UNAVAILABLE
    if facts is not None:
        from .ledger import ANSWER_EVIDENCE_SHELLS
        outcomes = getattr(facts, "body_outcomes", None) or {}
        install = home.install_id()
        from .adapters import installed_shells
        available = set(found)
        if not available.issuperset(ANSWER_EVIDENCE_SHELLS):
            available.update(installed_shells(home))
        for shell in ANSWER_EVIDENCE_SHELLS:
            answer = outcomes.get((install, shell, "answer"))
            failure = outcomes.get((install, shell, "failure"))
            if shell not in available and not (answer or failure):
                continue
            words = [found.get(shell, QUOTA_UNAVAILABLE),
                     f"last answer {answer[1]}" if answer else "answer unverified"]
            if failure and (not answer or answer[0] <= failure[0]):
                words.append(f"last {failure[2]} {failure[1]}")
            if shell == "copilot":
                words.append("check quota in Copilot /usage")
            found[shell] = "; ".join(words)
    return found


def fuels(home, shell: str, facts=None) -> str:
    """Every shell with a reading, with the seated shell first."""
    found = shell_fuels(home, facts)
    if not found:
        return ""
    order = sorted(found, key=lambda name: (name != shell, name))
    return "fuel " + " · ".join(f"{name} {found[name]}" for name in order)


def below_floor(home, shell: str, after: float = 0) -> bool:
    """Unknown fuel has no opinion; any exhausted window ends a hold."""
    from .config import load_config
    from . import tanks
    value = reading(home, shell, after)
    return bool(tanks.dry_windows(home, shell, value, load_config(home.root)))
