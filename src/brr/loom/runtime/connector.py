"""Enabled folders declare channels and exchange the port's letter files."""

import hashlib
import mimetypes
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from brr.daemon2.facts import Fact, union
from .adapters import resolve
from . import drafts
from .config import config_path, load_config, read_array
from .home import HOME_THREAD, atomic_write, channel_parts, mint
from .labels import guard_off, is_stranger
from .ledger import append, read_facts
from .port import clean_accepts, parse_frontmatter
from .project import fold, sender_threads
from .refs import link, miss_words
from .selfrepo import _python_on_path
from .wishes import delivery_id, wishes


def instances(home):
    cfg = load_config(home.root)
    return dict(v.split('=', 1) if '=' in v else (v, v) for v in cfg.connectors)


def carries(home):
    found = {}
    for name, kind in instances(home).items():
        folder = resolve(home, kind, "connectors")
        flags = (folder / "carries").read_text().split()
        if len(set(flags)) != len(flags) or not set(flags) <= {"edit", "attach"}:
            raise ValueError(f"{folder}/carries: expected only optional edit and attach lines")
        found[name] = (name, folder, frozenset(flags))
    return found


def environment(home, name):
    state = home.root / "loom/connectors" / name / "state"
    state.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE"}}
    src = str(Path(__file__).resolve().parents[3])
    _python_on_path(env)
    env.update(BRNRD_HOME=str(home.root.resolve()), BRNRD_STATE=str(state.resolve()),
               BRNRD_CONFIG=str(config_path(home.root).resolve()),
               PYTHONPATH=src + os.pathsep + env.get("PYTHONPATH", ""))
    return env


class Inputs:
    """One supervised input per enabled folder. A directory input is passive."""
    def __init__(self, home, authorize=None):
        carries(home)  # validate the complete declaration before starting any child
        self.home, self.children, self.failures = home, {}, {}
        self.authorize = authorize
        self.names = instances(home)
        from .connector_presence import Presence
        self.presence = Presence(home, authorize=authorize)

    def step(self):
        # Read at every step: a channel paired while the loom runs is heard
        # without a restart, and one taken away stops being polled.
        names = instances(self.home)
        if names != self.names:
            carries(self.home)
            for name in [n for n in self.children if self.names.get(n) != names.get(n)]:
                self._stop(self.children.pop(name)[0])
            self.names = names
        for name, kind in self.names.items():
            from .connector_ownership import allowed
            if not allowed(self.home, name, self.authorize):
                if name in self.children:
                    self._stop(self.children.pop(name)[0])
                continue
            folder = resolve(self.home, kind, "connectors")
            drop = self.home.root / "loom/connectors" / name / "state/in"
            drop.mkdir(parents=True, exist_ok=True)
            command = folder / "in"
            child, due, delay = self.children.get(name, (None, 0, 1))
            if command.is_file() and (child is None or child.poll() is not None):
                if child is not None:
                    due, child = time.monotonic() + delay, None
                    delay = min(delay * 2, 60)
                if time.monotonic() >= due:
                    try:
                        if not allowed(self.home, name, self.authorize):
                            continue
                        child = subprocess.Popen([str(command), str(drop.resolve())],
                                                 env=environment(self.home, name))
                    except OSError:
                        due, delay = time.monotonic() + delay, min(delay * 2, 60)
                self.children[name] = (child, due, delay)
            drain(self.home, name, drop, self.failures, self.authorize)

    def close(self):
        self.presence.close()
        for child, _due, _delay in self.children.values():
            self._stop(child)
        self.children.clear()

    @staticmethod
    def _stop(child):
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def addressed(name, fm):
    """The one inbound boundary: native ids become instance addresses."""
    fields = dict(fm, to=f"channel:{name}/{fm['to']}")
    channel_parts(fields['to'])
    if fm.get('from'):
        fields['from'] = f"{name}:{fm['from']}"
    return fields


def ingest(home, name, fm, attachments, authorize=None):
    from .connector_ownership import require
    require(home, name, authorize)
    ident = fm['id']
    source_id = f'source:{name}:{ident}'
    facts = read_facts(home)
    if fm["kind"] in drafts.KINDS:
        platform, _chat = channel_parts(fm["to"], home)
        raw_sender = fm.get("from", "")
        sender = _sender(home, platform, raw_sender.partition(":")[2]
                         if raw_sender.startswith(platform + ":") else None)
        drafts.ingest(home, fm, sender, facts)
        return
    source = next((f for f in facts if f.id == source_id), None)
    # The same message through a twin door, or a new lead's stale cursor, is held already.
    from .connector_ownership import twins
    held = {f'source:{twin}:{ident}' for twin in twins(home, name)}
    if source is None and held and any(f.id in held for f in facts):
        return
    action = source.data.get("ask_action") if source else fm.get("ask_action")
    if action is not None:
        _ingest_ask_action(home, name, fm, facts, source, source_id, action, authorize)
        return
    answered = source.data.get('re') if source else fm.get('re')
    placed = {}
    binding = (reply_for_letter(facts, answered)
               or reply_for_message(facts, source.data['channel'] if source else fm['to'], answered))
    if source is None:
        platform, chat = channel_parts(fm['to'], home)
        raw_sender = fm.get('from', '')
        sender = _sender(home, platform, raw_sender.partition(':')[2]
                         if raw_sender.startswith(platform + ':') else None)
        clean = clean_accepts(home.root / 'self', fm['kind'], fm.get('refs', '').split(), fm['body'])
        # A connector may name the thread a letter was written on; else route it. A reply written in the
        # conversation (the main thread) goes where the letter it answers lives, as a chat's reply does.
        to = (f"thread:{fm['thread']}" if fm.get('thread') and not (binding and fm['thread'] == home.main_thread()) else
              route_bare(facts, f'{platform}/{chat}', binding[1] if binding else None,
                         home.main_thread()))
        context = drafts.desk_context(fm) if sender.startswith("person:") else {}
        if context:
            to = f"thread:{fm.get('thread') or home.main_thread()}"
        # A bare yes is the agree or the answer it can only mean, the newest when it is safe to guess (oks.py).
        if sender.startswith('person:') and not context:
            from .oks import ok_of
            placed = ok_of(home, facts, sender, binding[0] if binding else None, fm)
            if 'verdict' in placed:
                fm = dict(fm, verdict=placed['verdict'], wish=placed['wish'])
        # A verdict belongs to the thread that owns its wish, wherever it was given.
        owner = wishes(facts).get(fm.get('wish')) if fm.get('verdict') and sender.startswith('person:') else None
        if context and owner is not None and to != f'thread:{owner.thread}':
            raise ValueError('decision recipient changed')
        if owner is not None and home.routable(owner.thread):
            to = f'thread:{owner.thread}'
        if not home.routable(to.removeprefix('thread:')):
            if context:
                # The relay may already have acknowledged the press. Preserve the refused envelope
                # (including files) and make the text available on the person's draft shelf.
                ident = fm.get('from_draft')
                if ident and fm['body'].strip():
                    rev = max((f.data['rev'] for f in facts if f.kind == 'draft' and f.data['id'] == ident), default=0)
                    if not any(f.kind == 'draft' and f.data['id'] == ident and f.data['rev'] == rev
                               and f.data['thread'] == fm['thread'] and f.data['body'] == fm['body'] for f in facts):
                        drafts.ingest(home, dict(fm, kind='draft', draft_id=ident, rev=rev + 1), sender, facts)
                raise ValueError('desk thread unavailable')
            to = f'thread:{home.main_thread()}'
        # An aside skips the inbox: its own small thread, opened by the person (aside.py).
        aside, refused = None, None
        if fm.get('aside') == 'yes' and sender.startswith('person:') and not fm.get('verdict'):
            from .aside import AsideRefused, open_aside
            try:
                aside = open_aside(home, facts, source_id, sender, fm['body'])
                to = f'thread:{aside}'
            except AsideRefused as exc:
                refused, to = str(exc), f'thread:{home.main_thread()}'
        blobs, blob_ids = [], []
        for index, path in enumerate(attachments):
            payload = path.read_bytes()
            sha = hashlib.sha256(payload).hexdigest()
            dest = home.root / 'blobs' / sha
            if not dest.exists():
                atomic_write(dest, payload, sync_directory=True)
            blob_id = f'blob:{name}:{ident}#{path.name.split(".")[0]}'
            append(home, Fact(kind='blob', by=f'loom:{home.install_id()}', id=blob_id,
                   data=dict(sha=sha, mime=mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                             size=len(payload), origin=blob_id.removeprefix('blob:'))))
            blobs.append(sha)
            blob_ids.append(blob_id)
        data = dict(origin=f'{name}:{ident}', platform=platform, chat=chat, channel=fm['to'],
                    **{'from': sender}, text=fm['body'], blobs=blobs, to=to,
                    label=dict(taint=not clean and not guard_off(home.root / 'self') and (sender.startswith('stranger:') or
                               is_stranger(sender, home.root / 'self')), audience=['self']))
        data.update(context)
        if (draft_id := fm.get("from_draft")) and sender.startswith("person:"):
            if not re.fullmatch(drafts.ID, draft_id):
                raise ValueError("invalid from_draft")
            if any(f.kind == "draft" and f.data["id"] == draft_id and f.by != sender for f in facts):
                raise ValueError("draft belongs to another person")
            if not any(f.kind == "draft.sent" and f.data["id"] == draft_id for f in facts):
                data["from_draft"] = draft_id
        if fm.get('pressed_at') and sender.startswith('person:'):
            from .send_trace import press_time
            data['pressed_at'] = press_time(fm['pressed_at'])
        if fm.get('re'):
            data['re'] = fm['re']
        if aside:
            data['aside'] = aside
        if refused:
            data['aside_refused'] = refused
        for key in ('wake', 'wish', 'verdict', 'delivery_id'):
            if fm.get(key):
                data[key] = fm[key]
        if fm.get('missing'):
            data['blobs_missing'] = [int(n) for n in fm['missing'].split()]
        if fm.get('large'):
            # ``index:bytes`` (bytes ``?`` when unknown): past the connector's cap, never fetched.
            data['blobs_large'] = [[int(i), int(b) if b.isdecimal() else None]
                                   for i, _, b in (item.partition(':') for item in fm['large'].split())]
        if clean:
            data.update(clean=fm['kind'], refs=fm['refs'].split())
        # A ref that names nothing never refuses the person's letter: it lands without that link.
        from .lifecycle import main_snapshot
        links, misses = link(facts, main_snapshot(home), fm['body'])
        # The composer names the ask in metadata; typed answers need not repeat
        # its &ref in their prose for the ask projection to count the answer.
        if owner is not None and owner.sender == 'resident' and owner.id not in links:
            links = [*links, owner.id]
        if placed.get('answers'):
            links = [*links, placed['answers']]
        if links:
            data['links'] = links
        if misses:
            data['refs_missing'] = misses
        require(home, name, authorize)
        source = append(home, Fact(kind='source', by=f'loom:{home.install_id()}',
                                   id=source_id, after=tuple(blob_ids), data=data))
    letter_id = source_id.replace('source:', 'letter:', 1)
    if not any(f.id == letter_id for f in facts):
        data = source.data
        sender = data['from']
        fields = dict(id=letter_id, **{'from': sender}, to=data['to'], body=data['text'],
                      cites=source.id, label=data['label'])
        scope = data.get('delivery_id')
        if scope and delivery_id(wishes(facts).get(data.get('wish'))) != scope:
            # Preserve the person's words when the delivery changed in transit.
            data = {k: v for k, v in data.items() if k != 'verdict'}
        if binding:
            fields['re'] = str(binding[0].data.get('id') or binding[0].id)
        for key in ('clean', 'refs', 'links', 'wake', 'wish', 'verdict', 'delivery_id', 'pressed_at', 'desk'):
            if key in data:
                fields[key] = data[key]
        if data.get('channel'):
            fields['place'] = data['channel']
        require(home, name, authorize)
        reopen_error = None
        if sender.startswith('person:') and not data.get('verdict'):
            thread = data['to'].removeprefix('thread:')
            if thread != home.main_thread():
                from .lifecycle import reopen_from_person
                from .selfrepo import SelfError
                try:
                    reopen_from_person(home, thread, f"letter {letter_id}")
                except SelfError as exc:
                    reopen_error = exc
        append(home, Fact(kind='letter', by=f'loom:{home.install_id()}', id=letter_id,
                          after=(source.id,), data=fields))
        if reopen_error is not None:
            from .loom import notice
            notice(home, read_facts(home), 'letter-reopen-failed', letter_id,
                   f"Could not reopen {thread} for {letter_id}: {reopen_error}",
                   'The letter landed and follows the usual routing for a closed thread.',
                   thread=home.main_thread(), passive=True)
        # Most letters are the inbox's. Reading the ledger again to learn that
        # is the cost the review refused: the letter's own `to` already says.
        if data.get('aside') or data.get('aside_refused'):
            from .aside import line
            from .loom import notice
            what = (line(data['aside'], sender, data['text']) if data.get('aside') else
                    f"aside refused for {letter_id} from {sender}: {data['aside_refused']}; it landed here")
            notice(home, read_facts(home), 'aside', letter_id, what,
                   'nothing owed: the aside answers the person itself' if data.get('aside')
                   else 'answer the letter here, as any other', thread=home.main_thread(), passive=True)
        elif 'verdict' not in fields and fields.get('to') != f'thread:{home.main_thread()}':
            from .loom import route_header
            fresh = read_facts(home)
            route_header(home, fresh, next(f for f in fresh if f.id == letter_id),
                         'thread' if fm.get('thread') else 'reply')
    if placed.get('took') or placed.get('which'):
        from .oks import open_which, tell_took
        facts = read_facts(home)
        letter = next(f for f in facts if f.id == letter_id)
        if placed.get('which'):
            open_which(home, facts, placed['which'], letter, source.data.get('channel'))
        else:
            tell_took(home, facts, placed['took'], letter, source.data.get('channel'))
    if draft_id := source.data.get("from_draft"):
        append(home, Fact(kind="draft.sent", by=source.data["from"], id=f"draft.sent:{draft_id}",
                          data={"id": draft_id, "letter": letter_id}, after=(letter_id,)))
    if source.data.get('refs_missing'):
        from .loom import notice
        facts = read_facts(home)
        letter = next(f for f in facts if f.id == letter_id)
        words = miss_words(source.data['refs_missing'])
        notice(home, facts, 'ref-unknown', letter_id, f"{letter_id} from {source.data['from']}: {words}",
               'nothing to look for: those ids do not exist',
               thread=source.data['to'].removeprefix('thread:'), passive=True)
        if source.data['from'].startswith('person:'):
            notice(home, facts, 'ref-told', letter_id, f'Your letter landed; {words}.',
                   'Check the id and send the ref again if it matters.',
                   about=letter, channel=source.data['channel'], passive=True)
    # A person's agree on a delivered wish is its acceptance; a correct is the letter.
    verdict_id = f'wish.verdict:{letter_id}'
    scope = source.data.get('delivery_id')
    found = wishes(facts) if scope or source.data.get('verdict') == 'agree' else {}
    current_delivery = not scope or delivery_id(found.get(source.data.get('wish'))) == scope
    if (current_delivery and source.data.get('verdict') == 'agree' and source.data['from'].startswith('person:')
            and not any(f.id == verdict_id for f in facts)):
        wish = found.get(source.data.get('wish'))
        if wish is not None and wish.state in {'delivered', 'expired'}:
            from .needs import waiting
            # A scoped press approves the offered revision. Outstanding requirements
            # still need their own evidence, including ones predating the delivery.
            limited = scope and wish.sender == 'person' and (
                waiting(wish) or (wish.left and wish.left['steps'])
                or any(child.parent == wish.id and child.open for child in found.values())
            )
            append(home, Fact(kind='wish.verdict', by=source.data['from'], id=verdict_id,
                              data={'wish': wish.id, 'as': 'accepted', 'evidence': 'word', 'ref': letter_id,
                                    **({'delivery_only': True} if limited else {}),
                                    **({'delivery_id': scope} if scope else {})}))
    if current_delivery and source.data.get('verdict') and source.data['from'].startswith('person:'):
        heard(home, letter_id, source.data)
    if source.data.get('blobs_missing'):
        from .loom import notice
        notice(home, read_facts(home), 'blobs-missing', source.id,
               f"{name}: gave up on attachment(s) {source.data['blobs_missing']} of {letter_id} after 3 pulls",
               'ask the sender to send the files again if they matter',
               thread=source.data['to'].removeprefix('thread:'))


def _ingest_ask_action(home, name, fm, facts, source, source_id, action, authorize):
    """The typed action binds to the ask without becoming an ordinary person reply."""
    from .ask_actions import action_message_id, answer_matches, apply_ask_action, check_action, resident_close
    from .board import person_of
    from .connector_ownership import require
    from .lifecycle import main_snapshot
    from .wishes import waits_on

    if source is None:
        platform, chat = channel_parts(fm["to"], home)
        prefix = platform + ":"
        raw = fm.get("from", "")
        sender = _sender(home, platform, raw.removeprefix(prefix) if raw.startswith(prefix) else None)
        wish = fm.get("wish")
        check_action(wish, action, verdict=fm.get("verdict"), aside=fm.get("aside"),
                     from_draft=fm.get("from_draft"), delivery_id=fm.get("delivery_id"))
        if not sender.startswith("person:"):
            return
        found = wishes(facts)
        close = None
        if action == "reopen":
            from .project import reply_channels

            item = found.get(wish)
            if not (close := resident_close(item)):
                return
            chats = reply_channels(facts, home)
            target = next((chats[s.letter] for s in reversed(item.says) if s.letter in chats), None)
            head = person_dm(home, target) if target else "operator"
            token = close["id"].removeprefix("wish.verdict:")
            expected = action_message_id(wish, action, token)
            if fm["id"].rsplit(":", 1)[-1] != expected:
                return
        else:
            head = waits_on(found, main_snapshot(home), include_deferred=True).get(wish)
        item = found.get(wish)
        if not answer_matches(item, action, fm["id"].rsplit(":", 1)[-1]):
            return
        if head == "operator":
            try:
                head = "person:" + person_of(home, None)[0]
            except LookupError:
                return
        if head != sender:
            return
        require(home, name, authorize)
        source = append(home, Fact(kind="source", by=f"loom:{home.install_id()}", id=source_id, data={
            "origin": f"{name}:{fm['id']}", "platform": platform, "chat": chat, "channel": fm["to"],
            "from": sender, "text": fm["body"], "to": f"thread:{found[wish].thread}", "blobs": [],
            "label": {"taint": False, "audience": ["self"]}, "wish": wish, "ask_action": action,
            **({"close": close["id"]} if close else {}),
            **({"presentation": item.presentation} if item and item.presentation else {}),
        }))
    require(home, name, authorize)
    apply_ask_action(home, source.data["wish"], action, request_id=source.id,
                     close=source.data.get("close"), source=source)


def _agree_press(data, found):
    """Only words equivalent to a button may be settled without a reply."""
    import unicodedata

    text = data.get('text', '').strip()
    wish = data.get('wish', '')
    if wish and text.endswith('&' + wish):
        text = text[:-(len(wish) + 1)].rstrip()
    text = text.casefold()
    if text in {'', 'agree', 'done'} or (found and text in {c.casefold() for c in found.choices}):
        return True
    acknowledgement = ''.join(c for c in text if not (
        c.isspace() or unicodedata.category(c).startswith('P') or c == '\ufe0f'))
    return acknowledgement in {'ok', 'okay', 'yes', '👍'}


def heard(home, letter_id, data):
    """Presses are passive notices; corrections and typed answers stay owed."""
    from .loom import notice
    facts = read_facts(home)
    found = wishes(facts).get(data.get('wish'))
    passive = data['verdict'] == 'agree' and _agree_press(data, found)
    from .waits import board_press
    if (passive or data['verdict'] == 'correct') and found is not None and found.answered_by == 'press' and board_press(letter_id, data):
        if not any(f.kind == 'note' and f.data.get('re') == letter_id for f in facts):
            append(home, Fact(kind='note', by=f'loom:{home.install_id()}', id=f'note:verdict:{letter_id}',
                              data={'re': letter_id, 'body': 'the ask closure carries this board press'}))
        return
    line = f' "{found.line}"' if found is not None and found.line else ''
    thread = data['to'].removeprefix('thread:')
    words = f"verdict: {data['verdict']} on {data['wish']}{line} from {data['from']} ({letter_id})"
    if not passive and data.get('text', '').strip():
        words += f' — {data["text"].strip().splitlines()[0]}'
    # A correct is itself the letter owed on its thread; that thread needs no notice of it.
    # Nor does a closed thread need one of an agree: no body reads it there, so it would
    # climb to an open ancestor and reach the inbox beside the inbox's own.
    from .lifecycle import CLOSED, read_thread
    closed = (read_thread(home, thread) or {}).get('status') in CLOSED
    targets = {home.main_thread()} | ({thread} if passive and not closed else set())
    if passive:
        if not any(f.kind == 'note' and f.data.get('re') == letter_id for f in facts):
            append(home, Fact(kind='note', by=f'loom:{home.install_id()}', id=f'note:verdict:{letter_id}',
                              data={'re': letter_id, 'body': 'an agree is a notice: no reply owed'}))
    else:
        targets.discard(thread)
    can = 'nothing owed' if passive else f'nothing owed here; the letter is owed on thread {thread}'
    # A settled thread may still hold delivered wishes (silence archives a
    # thread, never accepts a wish). A letter to a closed thread climbs to its
    # open ancestor (owners); with none, a correct would wait on nobody, so
    # the inbox owes it instead.
    orphan = not passive and not _open_ancestor(home, thread)
    if orphan:
        targets.discard(thread)
        can = (f'thread {thread} is settled: reopen it with a letter to thread:{thread} '
               'that carries the correction, or answer the person here')
    for target in sorted(targets):
        notice(home, read_facts(home), f'verdict-{target}', letter_id, words, can, thread=target,
               passive=not orphan)


def _open_ancestor(home, thread):
    """``thread`` itself when open, else the nearest open opener thread, else None."""
    from .lifecycle import CLOSED, read_thread
    seen = set()
    while thread and thread not in seen:
        seen.add(thread)
        data = read_thread(home, thread)
        if not data or data.get('status') not in CLOSED:
            return thread if data else None
        opener = str(data.get('opened-by', ''))
        thread = opener.removeprefix('thread:') if opener.startswith('thread:') else None
    return None


def drain(home, name, drop, failures=None, authorize=None):
    from .connector_ownership import allowed, Unavailable
    failures = failures if failures is not None else {}
    for path in sorted(drop.glob('*.md'), key=lambda p: (p.lstat().st_mtime_ns, p.name)):
        if not allowed(home, name, authorize):
            return
        attachments = path.with_suffix('.d')
        valid = False
        fm = {}
        try:
            fm = addressed(name, parse_frontmatter(path.read_text(encoding='utf-8')))
            if path.is_symlink() or fm.get('id') != path.stem or not re.fullmatch(r'[A-Za-z0-9_%:#.-]+', fm.get('id', '')) or not fm.get('kind'):
                raise ValueError('letter requires a safe id and kind')
            channel_parts(fm['to'], home)
            if fm['kind'] not in drafts.KINDS | {'letter'} and not clean_accepts(
                    home.root / 'self', fm['kind'], fm.get('refs', '').split(), fm['body']):
                raise ValueError('kind must be letter or a clean letter with valid refs')
            if fm.get('missing') and not all(n.isdecimal() for n in fm['missing'].split()):
                raise ValueError('missing must contain attachment numbers')
            if fm.get('large') and not all(re.fullmatch(r'\d+:(\d+|\?)', n) for n in fm['large'].split()):
                raise ValueError('large must contain <attachment number>:<bytes or ?>')
            files = sorted(attachments.iterdir()) if attachments.exists() else []
            for file in files:
                if not file.is_file() or file.is_symlink():
                    raise ValueError('attachment must be a regular file')
                file.read_bytes()
            valid = True
            if authorize is None:
                ingest(home, name, fm, files)
            else:
                ingest(home, name, fm, files, authorize)
        except Unavailable:
            return  # Retain complete drops and attachments; loss is not poison.
        except Exception as exc:
            if valid:
                failures[path] = failures.get(path, 0) + 1
                if failures[path] < 3:
                    raise  # leave the original drop for recovery
                exc = f'ingest failed 3 times: {type(exc).__name__}: {exc}'
            refused = drop / 'refused'
            refused.mkdir(exist_ok=True)
            target = refused / path.name
            if target.exists() or target.is_symlink():
                target = refused / f'{path.stem}-{mint(5)}.md'
            if attachments.exists():
                attachments.replace(target.with_suffix('.d'))
            if path in failures:
                atomic_write(target.with_suffix('.failures'), str(failures[path]))
            path.replace(target)
            from .loom import notice
            if fm.get("kind") not in drafts.KINDS:
                notice(home, read_facts(home), 'connector-reject', f'{name}:{path.stem}',
                       f'{name}: refused {path.name}: {exc}', 'repair the refused letter before resubmitting', taint=True)
        else:
            path.unlink()
            if attachments.exists():
                shutil.rmtree(attachments)
        failures.pop(path, None)


def _sender(home, instance, user_id):
    # Only a connector's authenticated identity enters the person lookup.
    key = f"{instance}:{user_id}"
    matches = [p.parent.name for p in sorted((home.root / 'self/people').glob('*/channels.toml'))
               if user_id not in (None, '') and key in read_array(p, 'channels')]
    return f'person:{matches[0]}' if len(matches) == 1 else f'stranger:{instance}:{"" if user_id is None else user_id}'


def person_dm(home, channel):
    """Only a unique enrolled person's direct chat may be spoken to."""
    try:
        instance, chat = channel_parts(channel, home)
    except ValueError:
        return None
    sender = _sender(home, instance, chat)
    return sender if chat is not None and sender.startswith('person:') else None


def _speech(facts, channel, kind):
    """Join trusted receipts to the strand which actually drafted the letter.

    A letter the loom wrote (a collector's ask) binds to the home thread,
    where an unbound reply lands anyway: the reply keeps its ``re``, so it
    answers what the letter links."""
    ordered = union(facts)
    letters = {str(f.data.get('id') or f.id): f for f in fold(ordered).accepted if f.kind == 'letter'}
    threads = sender_threads(ordered)
    for fact in ordered:
        if fact.kind != kind or not fact.by.startswith('loom:'):
            continue
        letter = letters.get(str(fact.data.get('key')))
        if letter is None or letter.data.get('to') != channel:
            continue
        if letter.by.startswith('strand:'):
            thread = threads.get(letter.by.removeprefix('strand:'))
        else:
            thread = HOME_THREAD if letter.by.startswith('loom:') else None
        if thread:
            yield fact.data, letter, thread


def reply_for_letter(facts, letter_id):
    """The letter a ledger id names and its thread: the board answers the letter it shows, whatever door it left by.

    A letter of a strand lives in that strand's thread, one the loom wrote in the home thread, a person's in the
    thread it was sent to. None when no accepted letter has that id (a channel's native id falls to the receipts).
    """
    if not letter_id:
        return None
    ordered = union(facts)
    letter = next((f for f in fold(ordered).accepted
                   if f.kind == 'letter' and str(f.data.get('id') or f.id) == str(letter_id)), None)
    if letter is None:
        return None
    if letter.by.startswith('strand:'):
        thread = sender_threads(ordered).get(letter.by.removeprefix('strand:'))
    elif letter.by.startswith('loom:'):
        thread = HOME_THREAD
    else:
        to = str(letter.data.get('to') or '')
        thread = to.removeprefix('thread:') if to.startswith('thread:') else None
    return letter, thread


def reply_for_message(facts, channel, message_id):
    """The outbound letter and its thread, bound by a trusted same-chat receipt."""
    if message_id not in (None, ''):
        for data, letter, thread in _speech(facts, channel, 'speech.part'):
            if data.get('channel') == channel and str((data.get('receipt') or {}).get('message_id')) == str(message_id):
                return letter, thread
    return None


def thread_for_message(facts, channel, message_id):
    binding = reply_for_message(facts, channel, message_id)
    return binding[1] if binding else None


def route_bare(facts, chat, reply_thread=None, fallback='inbox'):
    """A reply's thread, else the home thread: never the last thread that spoke.

    The person's rule (5474, 5482): any thread may write to them, but only a reply-to carries
    their answer back there; the inbox places their other letters.
    """
    try:
        _platform, chat_id = channel_parts(f'channel:{chat}')
    except ValueError:
        return f'thread:{fallback}'
    if chat_id is None or not reply_thread:
        return f'thread:{fallback}'
    return f'thread:{reply_thread}'
