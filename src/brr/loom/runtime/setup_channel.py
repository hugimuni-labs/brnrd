"""Pair a named channel by driving exactly the folder's in/out contract."""
import argparse
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from brr import style

from .adapters import resolve
from .config import load_config, read_array, seed_config, set_value
from .connector import addressed, environment, instances
from .home import Home, atomic_write, channel_parts, resolve_home
from .port import _front, parse_frontmatter
from .selfrepo import SelfError, identity_note, init_self, restore_self


def _door(folder, env, code=None):
    """An optional door's ``{name, link}``: the bot, and a link that sends the code by itself.

    Two optional keys: ``code``, what to type into that bot when it is not
    ours (a shared bot knows only the code its server minted), and ``qr``,
    false where a picture of the link is not offered. With no ``code`` the
    door binds the chat where the connector's ``bound`` reads it back.
    """
    if not (folder / 'door').is_file():
        return None
    try:
        # Its stderr is kept: a broken door falls back to the plain code, never a traceback.
        result = subprocess.run([str(folder / 'door'), *([code] if code else [])], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, timeout=30)
        door = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not (isinstance(door, dict) and isinstance(door.get('name'), str)
            and isinstance(door.get('link'), str)):
        return None
    if not isinstance(door.get('code'), str) or not door['code']:
        if not code:
            return None
        door['code'] = code
    return door


def _bound(folder, env):
    """The chats a connector's server already binds to this person, or None when it keeps none.

    A ``bound`` executable prints ``[{"from", "platform", "who"}]``, ``from``
    the sender as ``in`` writes it. Such a chat needs no code: the server
    verified who it is when it was bound.
    """
    if not (folder / 'bound').is_file():
        return None
    result = subprocess.run([str(folder / 'bound')], env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, timeout=30)
    try:
        rows = json.loads(result.stdout) if result.returncode == 0 else None
    except ValueError:
        rows = None
    if not (isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get('from'), str)
                                           and r['from'] for r in rows)):
        why = (result.stderr.strip().splitlines() or [f'bound exited {result.returncode}'])[-1]
        if why.startswith('brnrd.dev refused'):
            raise ValueError(why)
        raise ValueError(f'Could not read which chats are bound: {why}')
    return rows


def _enroll(home, kind, name, person, keys):
    """Save ``keys`` as ``person``'s and enable the channel; the config is written last."""
    channels = home.root / 'self/people' / person / 'channels.toml'
    previous = read_array(channels, 'channels')
    added = [key for key in keys if key not in previous]
    if added:
        atomic_write(channels, 'channels = ' + json.dumps([*previous, *added]) + '\n')
    # Commit the config last: a failed pairing never enables input.
    seed_config(home.root)
    enabled = load_config(home.root).connectors
    if f'{name}={kind}' not in enabled:  # a door bound again is still one connector
        set_value(home.root, 'connectors', [*enabled, f'{name}={kind}'])


#: Telegram's reason for not writing (its error description, lowercased) → what the person does.
NOT_SENT = {
    'blocked by the user': "the bot is blocked in your Telegram: open its chat and press Restart (or Unblock)",
    "can't initiate conversation": "open the bot's chat in Telegram and press Start, so it may write to you",
    'user is deactivated': 'that Telegram account is deactivated; pair from the account you use',
}


def _what_to_do(why, bot):
    """One sentence on making the bot able to write, from Telegram's own reason."""
    low = why.lower()
    for said, do in NOT_SENT.items():
        if said in low:
            return do
    if '403' in why:
        return (f"Telegram would not let {bot or 'the bot'} write to you: open its chat, press Start "
                "(Restart if you stopped it), then write to it once more")
    return ''


#: How a platform reads in a sentence.
PLATFORMS = {'telegram': 'Telegram', 'whatsapp': 'WhatsApp', 'web': 'In your browser'}


def _bind(home, kind, name, person, folder, env, chats, *, timeout, out, qr, links):
    """The account path: a chat already bound is used as it is; else a link binds one, read back.

    No code reaches the loom here: the server binds the chat on the
    person's tap and ``bound`` lists it. The first letter is the proof.
    The approver's verified web chat (platform ``loom``) is enough to
    enable the channel and start the service.
    """
    web = [chat for chat in chats if chat.get('platform') == 'loom']
    chats = [chat for chat in chats if chat.get('platform') != 'loom']
    door = _door(folder, env) if not chats else None
    if not (chats or web or door):
        raise ValueError('brnrd.dev gave no link to bind a chat; nothing was enabled. Run brnrd setup again.')
    if door:
        shown = door.get('qr', True) is not False
        picture = qr_code(door['link']) if shown and (sys.stdout.isatty() if qr is None else qr) else ''
        also = ", or scan the code below with your phone's camera" if picture else ''
        # The same code binds on either app: the link fills it in, typed it is the whole message.
        whatsapp = (f"open {door['whatsapp']} and send the text it fills in" if door.get('whatsapp') else
                    f"text {door['code']} by itself to brnrd's WhatsApp number")
        intro = ("Optional: connect Telegram or WhatsApp here or in Account on brnrd.dev." if web else
                 "No chat is bound to your brnrd account yet. Bind one, or both:")
        wait = "" if web else f"\nWaiting up to {timeout:g}s."
        out(f"{intro}\n"
            f"  Telegram: open {door['link']} where you use the app and press Start{also}, "
            f"or open {door['name']} yourself and send the code {door['code']}.\n"
            f"  WhatsApp: {whatsapp}.{wait}")
        if picture:
            out(picture)
        if web:
            # Pick up any phone chat already available without polling for one.
            try:
                current = _bound(folder, env) or []
            except (OSError, subprocess.SubprocessError, ValueError):
                current = []
            chats = [chat for chat in current if chat.get('platform') != 'loom']
    if not web and not chats:
        deadline = time.monotonic() + timeout
        while not chats:
            if time.monotonic() >= deadline:
                raise TimeoutError('No chat was bound in time; channel was not enabled')
            time.sleep(BOUND_POLL_S)
            chats = [chat for chat in _bound(folder, env) if chat.get('platform') != 'loom']
    keys = [f"{name}:{chat['from']}" for chat in [*chats, *web]]
    _enroll(home, kind, name, person, keys)
    for chat in web:
        out(f"your brnrd.dev chat ({chat.get('who') or chat['from']}) is saved for {person}")
    for chat in chats:
        if chat.get('platform') == 'web':
            continue
        where = PLATFORMS.get(chat.get('platform'), chat.get('platform') or kind)
        out(f"your {where} chat is bound to your brnrd account (as {chat.get('who') or chat['from']}); "
            f"saved it for {person}")
    for chat in [*chats, *web]:
        if chat.get('link'):
            links.append((PLATFORMS.get(chat.get('platform'), 'brnrd.dev' if chat.get('platform') == 'loom'
                                        else chat.get('platform') or kind), chat['link']))
    return keys[0]


#: How often the unbound path asks the server whether the tap has bound a chat.
BOUND_POLL_S = 2.0


def _instructions(door, code, timeout, scan=False):
    """Say which way pairing runs: the person writes first; nothing arrives before."""
    tail = (f"The bot does not write first; it answers 'Paired ✓'. "
            f'Waiting up to {timeout:g}s.')
    if door:
        also = ", or scan the code below with your phone's camera" if scan else ''
        return (f"Open {door['link']} where you use the app and press Start{also}: that sends "
                f"your code. Or open {door['name']} yourself and send the code {door['code']}. " + tail)
    return (f'Open the chat with your bot yourself (press Start if the app asks) '
            f'and send the code {code}. ' + tail)


def _answer(folder, env, state, chat, answers, ident, text):
    """Say ``text`` in ``chat`` through the connector's out; its completed process."""
    with tempfile.TemporaryDirectory(prefix='pair-', dir=state) as directory:
        reply = Path(directory) / 'reply.md'
        reply.write_text(_front(dict(kind='letter', id=ident, to=chat, re=answers), text))
        return subprocess.run([str(folder / 'out'), str(reply)], env=env,
                              capture_output=True, text=True, timeout=60)


#: Letters a person reads off a screen and types without a second look: no 0/O, 1/I/L.
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'


def pairing_code():
    """A code to type, never hex: six such letters, ``K7Q-M9X``."""
    picked = ''.join(secrets.choice(ALPHABET) for _ in range(6))
    return f'{picked[:3]}-{picked[3:]}'


def _says_code(body, code):
    """Is ``body`` the code, typed or sent by Start? Case, spaces and dashes are forgiven."""
    plain = re.sub(r'[^A-Z0-9]', '', body.upper())
    want = re.sub(r'[^A-Z0-9]', '', code.upper())
    return plain in (want, 'START' + want)


def qr_code(link):
    """``link`` as a QR code for a terminal, or "" when segno is missing.

    Each module is painted black or white, not left to the terminal's own
    colours: a light theme would otherwise invert the code.
    """
    try:
        import segno
    except ImportError:
        return ''
    rows = segno.make(link, error='l').matrix_iter(border=2)
    return '\n'.join(''.join('\x1b[40m  ' if dark else '\x1b[47m  ' for dark in row) + '\x1b[0m'
                     for row in rows)


def pair(home, kind, name, person, *, timeout=180, out=print, qr=None, env=None, links=None):
    """Pair ``name`` and enrol it for ``person``; returns the chat's key.

    ``links`` gathers ``(where, link)`` for each chat now enabled, for
    setup's last step to show.
    """
    links = [] if links is None else links
    if not all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', v) for v in (name, person)):
        raise ValueError('Channel and person names use letters, digits, dots, dashes or underscores')
    if instances(home).get(name, kind) != kind:
        raise ValueError(f'Channel name {name!r} is already in use')
    folder = resolve(home, kind, 'connectors')
    if not (folder / 'out').is_file():
        raise ValueError(f'{kind} is an input pipe, not a messaging channel')
    extra, env = env or {}, environment(home, name)
    env.update(extra)
    state = Path(env['BRNRD_STATE'])
    setup = folder / 'setup'
    if setup.is_file():
        sys.stdout.flush()  # the connector writes to the same terminal, after what is already said
        if subprocess.run([str(setup)], env=env).returncode != 0:
            raise ValueError('Nothing was enabled; run brnrd again when you have it.')
    chats = _bound(folder, env)
    if chats is not None:
        return _bind(home, kind, name, person, folder, env, chats, timeout=timeout, out=out, qr=qr, links=links)
    code = pairing_code()
    # Use the normal drop directory: unrelated letters survive pairing for the
    # loom to ingest once enabled. The connector advances its usual cursor.
    drop = state / 'in'
    drop.mkdir(parents=True, exist_ok=True)
    command = folder / 'in'
    child = subprocess.Popen([str(command), str(drop)], env=env) if command.is_file() else None

    def stop():
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    door = _door(folder, env, code)
    shown = door and door.get('qr', True) is not False
    picture = qr_code(door['link']) if shown and (sys.stdout.isatty() if qr is None else qr) else ''
    out(_instructions(door, code, timeout, scan=bool(picture)))
    if picture:
        out(picture)
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            for path in sorted(drop.glob('*.md')):
                if path.is_symlink():
                    continue
                fm = addressed(name, parse_frontmatter(path.read_text()))
                body = fm.get('body', '').strip()
                address, chat = channel_parts(fm.get('to', ''))
                direct = address == name and fm.get('from', '') == f'{name}:{chat}'
                if body == '/start' and direct and fm.get('id'):
                    # A plain Start pairs nothing: several homes may be
                    # waiting at once, and only the code says which one.
                    # Ask for it in the chat, the next step there.
                    asked = _answer(folder, env, state, chat, fm['id'], 'ask-' + code,
                                    'Send me the code your terminal shows, and this chat is paired.')
                    path.unlink()
                    if path.with_suffix('.d').exists():
                        shutil.rmtree(path.with_suffix('.d'))
                    out(f"Start was pressed without the code; send {door['code'] if door else code} in that chat."
                        + ('' if asked.returncode == 0 else ' (The chat could not be told.)'))
                    continue
                if direct and _pairing_refused(body):
                    # The server refused this chat: it is already paired to
                    # another account. Stop with those words. Do not enrol.
                    path.unlink()
                    if path.with_suffix('.d').exists():
                        shutil.rmtree(path.with_suffix('.d'))
                    raise ValueError(body.strip())
                if not _says_code(body, code):
                    continue
                if not direct:
                    out('Pairing needs a direct message from your own account; ignored this message.')
                    continue
                result = _answer(folder, env, state, chat, fm['id'], 'pair-' + code,
                                 'Paired ✓ This chat now reaches brnrd; write here any time.')
                if result.returncode != 0:
                    # The heard code is the proof: it came from this chat, so
                    # the channel is enabled either way. Only the answer
                    # failed; say why (the connector's last stderr line is the
                    # server's own reason) and go on.
                    why = (result.stderr.strip().splitlines() or [f'{kind}/out exited {result.returncode}'])[-1]
                    sent = 'was not sent' if result.returncode == 3 else 'may or may not have been sent'
                    do = _what_to_do(why, door and door['name'])
                    out(f"Your code arrived, so this chat is paired, but the 'Paired ✓' answer {sent}: {why}"
                        + (f". To fix it, {do}." if do else ''))
                else:
                    # A zero exit is a receipt only with the same output grammar.
                    receipt = json.loads(result.stdout)
                    if (not isinstance(receipt, dict) or not isinstance(receipt.get('ids'), list) or
                            any(not isinstance(i, (str, int)) or isinstance(i, bool) for i in receipt['ids'])):
                        raise ValueError('Pairing out returned no ids receipt')
                path.unlink()
                if path.with_suffix('.d').exists():
                    shutil.rmtree(path.with_suffix('.d'))
                key = f'{name}:{chat}'
                # Stop reading the bot first: once enabled, the loom's own in
                # reads it, and two readers make Telegram refuse one (409).
                stop()
                _enroll(home, kind, name, person, [key])
                if door:
                    links.append((PLATFORMS.get(kind, kind), door['link'].partition('?')[0]))
                out(f'heard you as {chat}; saved {key} for {person}')
                return key
            if child is not None and child.poll() is not None:
                raise ValueError(f'{kind}/in exited before hearing the code')
            time.sleep(.05)
        raise TimeoutError('No matching direct message arrived; channel was not enabled')
    finally:
        stop()
        # The code said twice (the start link, then typed) leaves a second
        # copy; once the loom polls this channel it would be a stray letter.
        for path in drop.glob('*.md'):
            if not path.is_symlink() and _says_code(parse_frontmatter(path.read_text()).get('body', ''), code):
                path.unlink()
                if path.with_suffix('.d').exists():
                    shutil.rmtree(path.with_suffix('.d'))


def first_letter(home, person, *, timeout=600, out=print, running=None, sleep=time.sleep, before=None):
    """Wait for a delivered reply to a new letter from ``person``; return its strand."""
    from .firstword import first_word
    from .ledger import read_facts
    from .service import _lock_held
    sender = f'person:{person}'
    if before is None:
        before = {f.id for f in read_facts(home) if f.kind == 'letter'}
    running = running or (lambda: _lock_held(home.root))
    told = landed = False
    reading = {}
    failed = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        facts = read_facts(home)
        new = {str(f.data.get('id', f.id)) for f in facts
               if f.kind == 'letter' and f.id not in before and f.data.get('from') == sender}
        if new and not landed:
            out(f"  {style.check()} brnrd got your message")
            landed = True
            first = next(str(f.data.get('id', f.id)) for f in facts
                         if f.kind == 'letter' and f.id not in before and f.data.get('from') == sender)
            try:
                if first_word(home, person, first):
                    out(f"  {style.check()} your house rules are on, citing that message: "
                        f"people/{person}/agreement.md is yours to edit")
            except (SelfError, subprocess.SubprocessError, OSError) as exc:
                out(f"  {style.dot()} your house rules were not written ({exc}); brnrd setup writes them next time")
        for fact in facts:
            if fact.kind == 'shown' and new & set(fact.data.get('ids') or ()):
                strand = fact.data['strand']
                reading[strand] = fact.data['gen']
        replies = {f.id: f.data.get('from') for f in facts if f.kind == 'letter'
                   and f.data.get('from') in reading and f.data.get('re') in new}
        for fact in facts:
            key = fact.data.get('key')
            if (fact.kind == 'speech' and fact.data.get('state') == 'sent'
                    and key in replies and _answer_observed(facts, key)):
                strand = replies[key]
                out(f"  {style.check()} brnrd answered in that chat ({strand})")
                return strand
        for fact in facts:
            if (fact.kind == 'body.exited' and fact.data.get('code', 0) != 0
                    and fact.data.get('strand') in reading
                    and fact.data.get('gen') == reading[fact.data['strand']]):
                failed = fact
                attempt = next((f for f in facts if f.kind == 'attempt.ended'
                                and f.data.get('strand') == fact.data['strand']
                                and f.data.get('gen') == fact.data['gen']), None)
                # The exit and its evidence are separate writes; wait for both.
                if attempt is not None:
                    tail = attempt.data.get('evidence', {}).get('tail', '')
                    started = next((f for f in facts if f.kind == 'body.started'
                                    and f.data.get('strand') == fact.data['strand']
                                    and f.data.get('gen') == fact.data.get('gen')), None)
                    gauge = ''
                    if started is not None and started.data.get('shell'):
                        try:
                            from .usage import fuels as fuel_line
                            gauge = fuel_line(home, started.data['shell'])
                        except Exception:  # noqa: BLE001 - a missing gauge never hides the failure
                            gauge = ''
                    raise TimeoutError(f"brnrd could not answer: body {fact.data['strand']} exited "
                                       f"{fact.data['code']}. {tail}\n"
                                       "Check `brnrd loom status`; if it says not logged in, "
                                       "run brnrd setup ai and pick the fuel you use."
                                       + (f"\n{gauge}" if gauge else "")
                                       + "\nRun brnrd setup and write again.")
        if not landed and not told and not running():
            out(f"  {style.dot()} brnrd isn't running here yet: start it with `brnrd loom install`, "
                "and your message will go through.")
            told = True
        sleep(.5)
    if failed is not None:
        raise TimeoutError(f"brnrd could not answer: body {failed.data['strand']} exited "
                           f"{failed.data['code']}; exit details did not arrive. "
                           "Check `brnrd loom status`, run brnrd setup and write again.")
    if reading:
        raise TimeoutError('brnrd read your message, but no reply was delivered yet; '
                           'see `brnrd loom status`.')
    if landed:
        raise TimeoutError('Your message reached brnrd, but nothing has started reading it yet; '
                           'see `brnrd loom status`.')
    raise TimeoutError("No message from you reached brnrd; the chat is paired, so once "
                       "`brnrd loom status` shows it running, write again.")


#: What a person picks from, in plain words; a kind not named here shows by its own name.
#: ``fake`` is a test pipe: reachable with ``--kind fake``, never offered.
CHOICES = {
    'relay': 'brnrd cloud: Telegram or WhatsApp through brnrd\'s own bot, and a chat on brnrd.dev',
    'telegram': 'Your own Telegram bot (two minutes, in the Telegram app)',
    'web': 'A page on this computer, in your browser (nothing to sign in to)',
}
#: What a first setup starts with ticked: brnrd cloud, and the page, which needs nothing.
START = ('relay', 'web')
HIDDEN = {'fake'}


def _step(label):
    print(f"\n{style.bold('→')} {style.bold(label)}")


def _ok(text):
    print(f"  {style.check()} {text}")


def old_daemon_installed() -> str | None:
    """The old service's unit, if its file is on this machine. Does not start or stop it."""
    from brr.daemon_install import linux, macos
    if linux.supported() and linux.unit_path().is_file():
        return linux.SERVICE_UNIT
    if sys.platform == 'darwin' and macos.plist_path(label=macos.LABEL).is_file():
        return macos.LABEL
    return None


def _offer_remove_old_daemon():
    """Ask once to remove the pre-loom service. No is an answer; setup goes on."""
    found = old_daemon_installed()
    if not found:
        return
    print(f"  An old brnrd service is installed ({found}). It is the service from before the loom.")
    answer = _ask('Remove it?')
    if answer.lower() in ('y', 'yes'):
        from brr import daemon_install
        daemon_install.uninstall(prompt_linger=False, assume_yes_disable_linger=True)
        _ok('removed the old service')
    else:
        print('  Left the old service in place.')


def _ask(question, default=''):
    hint = f" {style.dim('(Enter for ' + default + ')')}" if default else ''
    try:
        return input(f"  {style.qmark()} {style.bold(question)}{hint} ").strip() or default
    except EOFError:
        raise ValueError('No answer: input closed; nothing was changed') from None


def door_states(home):
    """``{name: (kind, live, what)}`` for every enabled connector, read from the connector, not the config.

    ``live`` is True when it still reaches the person (the account still
    binds a chat; the bot still answers), False when it went dark (a chat
    unbound on brnrd.dev, a revoked token), None when it cannot say.
    """
    found = {}
    for name, kind in instances(home).items():
        try:
            folder = resolve(home, kind, 'connectors')
        except (ValueError, OSError):
            found[name] = (kind, False, 'its connector is not installed')
            continue
        env = environment(home, name)
        if (folder / 'bound').is_file():
            try:
                chats = [c for c in _bound(folder, env) if c.get('platform') != 'loom']
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                found[name] = (kind, None, str(exc))
                continue
            where = ', '.join(sorted({PLATFORMS.get(c.get('platform'), c.get('platform') or '?') for c in chats}))
            said = (f"at {chats[0]['link']}" if chats and chats[0].get('platform') == 'web' else
                    f'{where} bound' if chats else 'no chat bound any more')
            found[name] = (kind, bool(chats), said)
        elif (folder / 'door').is_file():
            door = _door(folder, env, 'status')
            found[name] = (kind, door is not None,
                           f"{door['name']} answers" if door else 'the bot does not answer (token revoked?)')
        else:
            found[name] = (kind, None, '')
    return found


def _choose_doors(home, kinds):
    """Which doors to connect, one or several: brnrd needs at least one to reach the person.

    A first setup starts on brnrd cloud and the page on this computer. Run again, a door that
    still reaches the person starts off (it needs nothing), and one that
    went dark starts on, so Enter mends it.
    """
    offered = [k for k in CHOICES if k in kinds] + [k for k in kinds if k not in CHOICES and k not in HIDDEN]
    states = {}
    for _name, (kind, live, what) in door_states(home).items():
        states.setdefault(kind, (live, what))
    rows = []
    for kind in offered:
        live, what = states.get(kind, (None, ''))
        note = '' if kind not in states else style.dim(' · connected' if live else f' · {what or "not reaching you"}')
        rows.append((kind, CHOICES.get(kind, kind) + note, ''))
    start = {k for k in offered if k in states and states[k][0] is not True}
    no_account = False
    if not states:
        start = {k for k in START if k in offered} or {offered[0]}
        if 'relay' in start and not _gh_signed_in():  # its approve page signs in with GitHub
            start.discard('relay')
            start = start or {offered[0]}
            no_account = True
    _step('How should brnrd reach you? Pick one or more')
    if no_account:
        print(f"  {style.dim('The page on this computer and your own Telegram bot need no account; brnrd cloud signs in with GitHub.')}")
    while True:
        picked = checklist(rows, start=start)
        if picked or any(live for live, _ in states.values()):
            return [k for k in offered if k in picked]
        print(f"  {style.cross()} brnrd needs at least one way to reach you; switch one on.")


def _label(kind):
    return CHOICES.get(kind, kind).split(':')[0].split(' (')[0].split(',')[0]


def _page_url(home):
    """The local page's address when that door already reaches the person, else ''."""
    for _name, (kind, live, what) in door_states(home).items():
        if kind == 'web' and live and isinstance(what, str) and what.startswith('at http'):
            return what.removeprefix('at ').strip()
    return ''


def _walk_doors(home, doors, kinds, connect):
    """Connect each ticked door in turn; ``(paired, missed)``. Any one can be skipped, none is a dead end.

    Ctrl-C at a door asks once: go on, back to the list, or stop. A door that
    fails or is skipped is missed; the others still reach the person. The page
    on this computer comes last and needs nothing, so with it ticked setup
    always ends connected; switched off and nothing else connected, the list
    comes back once, with one line, then setup stops. A page that already
    reaches the person is that ending: its address, not a claim that nothing does.
    """
    paired, done, tried, again, page = [], set(), [], True, ''
    queue = sorted(doors, key=lambda k: k == 'web')
    while queue or (not done and again and 'web' in kinds and 'web' not in tried):
        if not queue:
            page = _page_url(home)
            if page:
                break
            again = False
            print(f"  {style.dot()} No door connected yet; pick again (the page on this computer needs nothing).")
            queue = sorted(_choose_doors(home, kinds), key=lambda k: k == 'web')
            continue
        kind = queue.pop(0)
        tried.append(kind)
        _step(f"Connect {_label(kind)}")
        print(f"  {style.dim('Ctrl-C skips this one')}")
        try:
            paired.append(connect(kind))
            done.add(kind)
        except (ValueError, TimeoutError) as exc:
            print(f"  {style.cross()} {exc}")
        except KeyboardInterrupt:
            print()
            answer = _ask('Skipped. Enter goes on, b goes back to the list, q stops setup:').lower()
            if answer.startswith('q'):
                raise
            if answer.startswith('b'):
                queue = sorted((k for k in _choose_doors(home, kinds) if k not in done), key=lambda k: k == 'web')
    missed = [k for k in dict.fromkeys(tried) if k not in done]
    if not done:
        if page:
            print(f"  {style.dot()} brnrd reaches you on the page for now: {page}")
            return paired, missed
        raise ValueError('No door was connected, so brnrd cannot reach you yet; run brnrd setup again.')
    if done == {'web'} and missed:
        page = _page_url(home)
        print(f"  {style.dot()} brnrd reaches you on the page for now{': ' + page if page else ''}; add more: brnrd setup channel")
    elif missed:
        print(f"  {style.dot()} brnrd setup channel connects the rest later.")
    return paired, missed


def _say_hello(home, person, links, wait, before):
    """After brnrd runs: where to talk to it, the hello step, and the wait for its first reply."""
    if wait > 0:
        _step('Say hello: send brnrd any message in ' + ('one of your chats' if len(links) > 1 else 'that chat'))
    for where, link in links:
        if wait > 0 or where == PLATFORMS['web']:
            print(f"    {where}: {style.accent(link)}")
    if wait > 0:
        first_letter(home, person, timeout=wait, before=before)


def _no_ai_yet(links):
    """No AI to answer yet: still say where the page is, and what happens once one is signed in."""
    for where, link in links:
        if where == PLATFORMS['web']:
            print(f"    {where}: {style.accent(link)}")
    print('  It answers once an AI is signed in: brnrd setup ai '
          '(free: Antigravity with a Google account, or OpenCode with none).')


def _person(home, args):
    people = sorted(p.name for p in (home.root / 'self/people').glob('*') if p.is_dir())
    if args.person or len(people) == 1:
        return args.person or people[0]
    # An internal key, never asked: brnrd asks the name itself in its
    # first conversation (core/onboarding.md, seeded as asks).
    import getpass
    return _person_id(getpass.getuser())


def _channel_name(home, kind):
    """The channel's name: the one this kind already has (a door bound again), else the kind, numbered when taken."""
    taken = instances(home)
    mine = next((name for name, k in taken.items() if k == kind), None)
    return mine or next(n for n in (kind, *(f'{kind}-{i}' for i in range(2, 100))) if n not in taken)


SELF_REPO = 'brnrd-self'
APP_URL = 'https://github.com/apps/brnrd-dev/installations/new'
#: What brnrd asks later for an offer setup left off, in the person's chat; one line each, never twice.
LATER = {
    'repo': "Back up my memory to a private GitHub repo? (setup left it off)",
    'app': "Install the brnrd-dev GitHub App, so brnrd.dev can reach your repos? (setup left it off)",
}


def _gh_login():
    """``(login, '')`` for the account gh is signed in as here, else ``(None, why not)``."""
    from brr import home_link
    if not home_link.gh_available():
        return None, 'needs the GitHub CLI (gh): https://cli.github.com'
    login = home_link.detect_identity()
    return (login, '') if login else (None, 'needs gh signed in: run gh auth login, then brnrd setup channel')


def _gh_signed_in():
    """Whether the cloud door's GitHub sign-in can work from here."""
    return bool(_gh_login()[0])


def offers(home, kind, login=None, why='', repo=SELF_REPO):
    """What setup switches on unless the person says no: ``(key, label, why not)`` rows.

    A row with a reason cannot be picked and starts off. The repo row goes once
    the self has an origin; the App row only on a cloud path
    that still signs in, where the approve page is still ahead.
    """
    from . import gates
    from .selfrepo import git
    rows = []
    if not git(home.root / 'self', 'remote', 'get-url', 'origin', check=False).stdout.strip():
        where = f' ({login}/{repo})' if login else ''
        rows.append(('repo', f"Back up brnrd's memory to a private GitHub repo{where}", why))
    if kind == 'relay' and gates.state_dir(home.root, load_config(home.root)) is None:
        rows.append(('app', 'Let brnrd.dev reach your GitHub repos (the brnrd-dev GitHub App)', ''))
    return rows


def _row(row, on, at=None, number=None):
    _, label, why = row
    box = style.dim('[ ]') if why else (f"[{style.check()}]" if on else '[ ]')
    lead = f"{number}." if number is not None else (style.accent('›') if at else ' ')
    return f"    {lead} {box} {style.dim(label) if why else label}" + (f" {style.dim('· ' + why)}" if why else '')


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def screen_lines(text, width):
    """How many terminal lines ``text`` takes in a window ``width`` wide."""
    shown = len(_ANSI.sub('', text))
    return max(1, -(-shown // max(1, width)))


def checklist(rows, *, keys=None, start=None):
    """Every pickable row starts on, or those in ``start``: Enter confirms, arrows move, space switches one.

    ``keys`` stands in for a terminal (tests); without a terminal it reads one
    line instead: Enter keeps them, numbers switch those. Returns the keys on.
    """
    on = [not why and (start is None or key in start) for key, _, why in rows]
    if not rows:
        return set()
    tty = keys is not None or sys.stdin.isatty()
    if all(why for _, _, why in rows):  # nothing to pick: say why, ask nothing
        for row in rows:
            print(_row(row, False))
        return set()
    if not tty:
        for i, row in enumerate(rows):
            print(_row(row, on[i], number=i + 1))
        for token in _ask('Enter to confirm, or the numbers to switch:').replace(',', ' ').split():
            if token.isdigit() and 1 <= int(token) <= len(rows) and not rows[int(token) - 1][2]:
                on[int(token) - 1] = not on[int(token) - 1]
        return {row[0] for row, picked in zip(rows, on) if picked}
    print(f"  {style.dim('Enter confirms · ↑ ↓ move · space switches one off or on')}")
    at = 0
    drawn = 0

    def draw(again):
        # A row wider than the window wraps onto more than one line; going up
        # one line per row then lands inside the list and every redraw leaves
        # copies (letter 11752). Go up the lines last drawn, clear down, draw.
        nonlocal drawn
        if again and drawn:
            sys.stdout.write(f"\x1b[{drawn}A\r\x1b[J")
        width = shutil.get_terminal_size().columns
        drawn = 0
        for i, row in enumerate(rows):
            text = _row(row, on[i], at=i == at)
            sys.stdout.write(text + "\n")
            drawn += screen_lines(text, width)
        sys.stdout.flush()

    draw(False)
    restore = None
    if keys is None:
        import termios
        import tty as tty_mode
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        restore = lambda: termios.tcsetattr(fd, termios.TCSADRAIN, saved)  # noqa: E731
        tty_mode.setcbreak(fd)
        keys = iter(lambda: os.read(fd, 3).decode(errors='ignore'), None)
    try:
        for key in keys:
            if key in ('\r', '\n', ''):
                break
            if key in ('\x1b[A', 'k'):
                at = (at - 1) % len(rows)
            elif key in ('\x1b[B', 'j'):
                at = (at + 1) % len(rows)
            elif key == ' ' and not rows[at][2]:
                on[at] = not on[at]
            draw(True)
    finally:
        if restore:
            restore()
    return {row[0] for row, picked in zip(rows, on) if picked}


def _gh_git(*args):
    """``git`` with gh's credential and no prompt: a repo the person can read, never a password asked."""
    return subprocess.run(['git', '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential',
                           *args], capture_output=True, text=True, timeout=60,
                          env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})


def _repo_url(login, name):
    return f'https://github.com/{login}/{name}.git'


def _pairing_refused(body):
    """The server's own refusal: this chat stays on the account that holds it."""
    text = (body or '').strip()
    return 'already paired' in text and 'revoke this chat' in text


def _answer_observed(facts, key):
    """A sent speech the person could see: a chat receipt, or a ledger-kept page.

    Telegram, WhatsApp and GitHub count only with a message id. The local
    page, the hosted board and the test double keep the reply on the ledger
    and record no chat id; a sent speech to one of those is the reply.
    """
    sent = any(fact.kind == 'speech' and fact.data.get('state') == 'sent'
               and fact.data.get('key') == key for fact in facts)
    if not sent:
        return False
    if any(fact.kind == 'speech.part' and fact.data.get('key') == key
           and (fact.data.get('receipt') or {}).get('message_id') not in (None, '')
           for fact in facts):
        return True
    letter = next((fact for fact in facts if fact.kind == 'letter' and fact.id == key), None)
    to = str((letter.data.get('to') if letter else '') or '')
    _head, _, rest = to.partition('/')
    platform = rest.split(':', 1)[0] if rest else ''
    return platform not in ('telegram', 'whatsapp', 'github')


def _origin_url(self_dir):
    from .selfrepo import git
    found = git(self_dir, 'remote', 'get-url', 'origin', check=False)
    return found.stdout.strip() if found.returncode == 0 else ''


def _same_place(left, right):
    def norm(value):
        return (value or '').strip().rstrip('/').removesuffix('.git')
    return bool(norm(left)) and norm(left) == norm(right)


def _remote_main(url):
    """The sha of ``url``'s ``main``, or '' when the repo is empty."""
    found = _gh_git('ls-remote', '--heads', url, 'main')
    if found.returncode != 0:
        raise ValueError(f"could not read {url.removesuffix('.git')}: "
                         + (found.stderr.strip().splitlines() or ['git ls-remote failed'])[-1])
    line = found.stdout.strip().split()
    return line[0] if line else ''


def _is_ancestor(self_dir, sha):
    """True when ``sha`` is already in this self and is an ancestor of ``main``.

    No fetch: a check must not change the remote.
    """
    if not sha:
        return False
    from .selfrepo import git
    have = git(self_dir, 'cat-file', '-e', sha + '^{commit}', check=False)
    if have.returncode != 0:
        return False
    return git(self_dir, 'merge-base', '--is-ancestor', sha, 'main', check=False).returncode == 0


def _holds_a_self(url):
    """Has ``url`` a ``main``? An empty repo is adoptable; one with history is a self already."""
    found = _gh_git('ls-remote', '--heads', url, 'main')
    if found.returncode != 0:
        raise ValueError(f"could not read {url.removesuffix('.git')}: "
                         + (found.stderr.strip().splitlines() or ['git ls-remote failed'])[-1])
    return bool(found.stdout.strip())


def backup_repo(home, login, *, ask=None):
    """The backup repo's name, after offering to restore brnrd's memory from an earlier install's.

    A private ``login/brnrd-self`` with history is that memory, and it is
    the person's: restoring is the default. Declined, setup never seeds
    over it and picks the next free name (``brnrd-self-2``, ...), so the
    mirror never meets a history it diverged from. A home with a self
    already, or no gh login, asks nothing.
    """
    from brr import home_link
    if (home.root / 'self/.git').exists() or not login:
        return SELF_REPO
    ask = ask or _ask
    asked = False
    for name in (SELF_REPO, *(f'{SELF_REPO}-{i}' for i in range(2, 20))):
        found = home_link._repo_view(login, name)
        if not found:
            return name
        if str(found.get('visibility', '')).upper() != 'PRIVATE':
            continue  # never brnrd's memory, and never pushed to
        url = _repo_url(login, name)
        try:
            holds = _holds_a_self(url)
        except ValueError as exc:
            # Unread is not empty: a new name is safe, a push over a memory is not.
            print(f"  {style.dot()} {exc}; this install backs up to a new repo")
            continue
        if not holds:
            return name  # private and empty: adopted as it is
        if not asked:
            asked = True
            _step('brnrd remembers you')
            print(f"  {style.dot()} {login}/{name} holds brnrd's memory from an earlier install.")
            if ask('Restore it here? (yes/no)', 'yes').lower() in ('y', 'yes'):
                sha = restore_self(home.root, url)
                _ok(f"memory restored from {login}/{name} ({sha})")
                return name
            print(f"  {style.dot()} kept as it is; this install backs up to a new repo")
    raise ValueError(f'{login} has {SELF_REPO} up to -19 taken; back up by hand: git remote add origin <url>')


class OtherMemory(ValueError):
    """A private repo that holds a different self. The message is what the person reads."""


def back_up_self(home, login, repo=SELF_REPO):
    """A private ``login/<repo>`` as the self's origin, pushed once; the loom's mirror keeps it current.

    An existing repo of that name is adopted only when GitHub calls it private
    (the self holds people's pages) and it is empty: one with history is
    another install's memory, never pushed over.
    """
    from brr import home_link
    from .selfrepo import git
    found = home_link._repo_view(login, repo)
    url = _repo_url(login, repo)
    self_dir = home.root / 'self'
    if found and str(found.get('visibility', '')).upper() != 'PRIVATE':
        raise ValueError(f'{login}/{repo} exists and is not private; brnrd never pushes its memory there')
    origin = _origin_url(self_dir)
    remote = _remote_main(url) if found else ''
    # This install's own backup: the origin is already that repo, or the
    # remote main is an ancestor of local main. Say so and change nothing.
    if _same_place(origin, url) or (remote and _is_ancestor(self_dir, remote)):
        return url, True, True
    if found and remote:
        raise OtherMemory(
            f"{login}/{repo} holds brnrd's memory from another computer or an earlier install. "
            f"This install did not push, and its memory stays on this computer. "
            f"https://github.com/{login}/{repo}")
    if not found:
        home_link._repo_create(login, repo)
    git(self_dir, 'remote', 'add', 'origin', url)
    pushed = git(self_dir, '-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential',
                 'push', '-u', 'origin', 'main', check=False)
    return url, pushed.returncode == 0, False


def _take_offers(home, picked, rows, login, repo=SELF_REPO):
    """Do the picked offers that need no page; say what each did. Returns the keys left off."""
    for key, label, _why in rows:
        if key not in picked:
            continue
        if key == 'repo':
            try:
                url, pushed, already = back_up_self(home, login, repo)
            except OtherMemory as exc:
                print(f"  {style.cross()} {exc}")
                picked = picked - {'repo'}
                continue
            except (ValueError, OSError, subprocess.SubprocessError, RuntimeError) as exc:
                print(f"  {style.cross()} backup not set up: {exc}")
                picked = picked - {'repo'}
                continue
            if already:
                _ok(f"already backed up to {url.removesuffix('.git')}")
            else:
                _ok(f"memory backs up to {url.removesuffix('.git')}"
                    + ('' if pushed else ' (first push waits for the loom)'))
    return [key for key, _, _ in rows if key not in picked]


def onboarding_asks(home, also=()):
    """``core/onboarding.md``'s list, as asks on the home thread: what brnrd
    asks a new person, carried like any ask and answered in chat.

    Each ``- `` line is one ask under one wish, in the file's order. The list
    is the self's to edit; ``also`` adds lines after it (what setup left
    off). A line already asked is never asked twice. Returns
    the ask ids written. The loom writes them as the resident's own: the
    person said nothing yet, and a person's word is only a letter they sent.
    """
    from .ledger import append, read_facts
    from .verbs_wishes import wish_fact
    from .wishes import ONBOARDING_WISH, wishes
    listed = home.root / 'self/core/onboarding.md'
    lines = [line[2:].strip() for line in listed.read_text().splitlines()
             if line.startswith('- ') and line[2:].strip()] if listed.is_file() else []
    lines += [line for line in also if line not in lines]
    if not lines:
        return []
    by, thread = f'loom:{home.install_id()}', home.main_thread()
    facts = read_facts(home)
    found = wishes(facts)
    parent = next((w.id for w in found.values() if (w.thread, w.line) == (thread, ONBOARDING_WISH)), None)
    if parent is None:
        # The resident's own wish, the one the asks unblock: nobody said it,
        # and it unblocks nothing above it (wish_fact would ask for a parent).
        from brr.daemon2.facts import Fact
        from .home import mint
        parent = 'w-' + mint(12)
        append(home, Fact(kind='wish', by=by, id=parent, data={
            'wish': parent, 'says': [], 'from': 'resident', 'line': ONBOARDING_WISH, 'thread': thread}))
        facts = read_facts(home)
        found = wishes(facts)
    asked = {w.line for w in found.values() if w.parent == parent and w.sender == 'resident'}
    written = []
    for line in lines:
        if line in asked:
            continue
        fact = append(home, wish_fact(facts, by=by, ident='new', line=line, thread=thread,
                                      sender='resident', parent=parent))
        facts = read_facts(home)
        written.append(fact.data['wish'])
    return written


def _person_id(name):
    """A people/ folder name from the OS login."""
    slug = re.sub(r'[^a-z0-9._-]+', '-', name.strip().lower()).strip('-._')
    return slug or 'me'


SLOW = object()
FUEL_TIMEOUT = 3.0
#: A known reading with no quota to show (free OpenCode models): fuel, never an error.
UNMETERED = 'unmetered'


def _read_fuel(root, shells, read, timeout=FUEL_TIMEOUT):
    """Every shell's fuel read at once, ``{shell: windows | UNMETERED | reason | SLOW}``:
    the menu waits for the slowest up to ``timeout``, never their sum. A
    reader still out is SLOW; its daemon thread never holds setup's exit."""
    import threading
    found, threads = {}, []
    for shell in shells:
        def one(shell=shell):
            try:
                windows = read(root, shell)
                if not windows:
                    try:
                        payload = json.loads((root / 'loom/usage' / f'{shell}.json').read_text())
                        if payload.get('state') == 'unmetered' and not payload.get('error'):
                            found[shell] = UNMETERED
                            return
                        reason = payload.get('error') or "couldn't check that it is signed in and has use left"
                    except (OSError, ValueError, TypeError):
                        reason = "couldn't check that it is signed in and has use left"
                    found[shell] = reason
                else:
                    found[shell] = windows
            except Exception as exc:
                found[shell] = str(exc) or "couldn't check that it is signed in and has use left"
        thread = threading.Thread(target=one, daemon=True)
        thread.start()
        threads.append(thread)
    end = time.monotonic() + timeout
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    return {shell: found.get(shell, SLOW) for shell in shells}


def _has_binary(shell):
    """Whether the harness's CLI is here: opencode and agy by their install paths, the rest on PATH."""
    if shell == 'opencode':
        from brr.opencode_body import find_binary
        return bool(find_binary())
    if shell == 'agy':
        from brr.agy_body import find_binary
        return bool(find_binary())
    if shell == 'copilot':
        from brr.copilot_body import find_binary
        return bool(find_binary())
    return bool(shutil.which("kiro-cli" if shell == "kiro" else shell))


def _say_install(shell: str, doing: bool = False) -> None:
    """The harness's own install line (read from its page), printed before setup sends anyone to it."""
    line, page, date = INSTALL_LINES[shell]
    lead = 'Installing it now' if doing else 'Install it first'
    print(f"     {shell} is not installed yet. {lead} ({page}, read {date}):")
    print(f"       {line}")


#: What a harness with no quota gauge costs and limits, in plain words: shell -> the note beside "unmetered".
UNMETERED_NOTES = {
    'opencode': 'free models: no account, a daily request limit',
    'agy': 'free with a Google account: a weekly limit',
    'copilot': 'Copilot Free has a small monthly allowance GitHub does not publish',
}


def _unmetered_note(shell: str) -> str:
    return UNMETERED_NOTES.get(shell, 'no quota to show')


def _readings_ok(reading):
    """A fuel reading setup can act on: quota windows, or a known unmetered state."""
    return isinstance(reading, list) or reading == UNMETERED


def _at_floor(reading, floor):
    """Whether a quota reading has a window at or below the floor: usable, waiting for its refill."""
    return isinstance(reading, list) and any(w['left_pct'] <= floor for w in reading)


def _fuel_usable(reading, floor):
    """A harness setup can take as the AI: signed in and readable — unmetered, quota windows (even
    at or below the floor: it waits for the refill), or a read still running (SLOW) — claude's probe
    can outlast FUEL_TIMEOUT and setup gives SLOW the benefit of the doubt. Only signed out,
    unreadable or broken (a reason string, or None) is unusable."""
    return reading is SLOW or reading == UNMETERED or isinstance(reading, list)


def _fuel_has_use(reading, floor):
    """Whether the harness has use left right now: unmetered, SLOW (benefit of the doubt), or every
    quota window above the floor. Used to order: an AI with use left goes first."""
    return reading is SLOW or reading == UNMETERED or (
        isinstance(reading, list) and not any(w['left_pct'] <= floor for w in reading))


def _fuel_rank(reading, floor):
    """Sort key for the found list: 0 has use left, 1 signed in at the floor, 2 unusable."""
    if _fuel_has_use(reading, floor):
        return 0
    return 1 if _fuel_usable(reading, floor) else 2


def _refill_time(reading, floor):
    """When the at-floor windows refill, as ``Fri 01:32 CET``; None unless every one is known."""
    if not _at_floor(reading, floor):
        return None
    resets = []
    for window in reading:
        if window['left_pct'] > floor:
            continue
        raw = window.get('resets_at')
        if not isinstance(raw, str) or not raw:
            return None
        try:
            resets.append(datetime.fromisoformat(raw.replace('Z', '+00:00')).timestamp())
        except ValueError:
            return None
    from .clock import person_time
    return person_time(max(resets), '%a %H:%M')


def _fuel_text(windows):
    """``session 91% · week 76% left``: the one wording every setup line uses for windows."""
    return ' · '.join(f"{w['name']} {w['left_pct']:g}%" for w in windows) + ' left'


def _interactive():
    """Whether a prompt can be read from a person: stdin is a terminal."""
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, ValueError):
        return False


def _on_credits(home, shell):
    """Whether a dry plan on ``shell`` is being covered by its credits tanks (the board's "on credits")."""
    from . import usage
    try:
        payload = json.loads((home.root / 'loom/usage' / f'{shell}.json').read_text())
        return usage.on_credits(home, shell, payload, load_config(home.root))
    except Exception:  # noqa: BLE001 - a fuel line is never worth a failed screen
        return False


class BodyChoice(NamedTuple):
    """What choosing the AI found: a harness with fuel, and whether Screen B already ran."""
    harness: bool
    fuel_shown: bool = False

    def __bool__(self) -> bool:
        return self.harness


def _choose_body(home) -> BodyChoice:
    """The harnesses brnrd thinks with, best first: every one setup knows, found or not, with its fuel.

    Found ones are numbered in the person's order (``bodies.order``), else
    ``bodies/order``'s. Enter keeps it; typed numbers are the new order, and
    one left out is switched off. The first is ``model.default``; the loom
    falls down the list when it is missing or out of fuel. When nothing is
    installed, Screen A offers the free OpenCode start instead of a list of
    not-installed harnesses. A harness signed in at or below the floor is usable:
    it stays ticked with the refill time when known, and Screen A is offered
    beside it (the default, Enter, keeps it). Returns whether setup found a
    harness here, and whether Screen B was already shown on the way (the caller
    shows it once).
    """
    from .adapters import _preferences, body_label, body_order, default_order, parse_body, set_order
    from .service import _body_choice, _defaults, _windows, _write_body
    seed_config(home.root)
    current = _body_choice(home.root)
    floor = load_config(home.root).hold_floor_pct
    ranked = [shell for shell, _core in _defaults()]
    chosen = _preferences(home)[1].get("bodies.order")
    mine = [s for s in body_order(home) if s in ranked] if chosen else []
    known = [*mine, *(s for s in ranked if s not in mine)]
    if current and parse_body(current)[0] not in known:
        known.append(parse_body(current)[0])
    off = {s for s in known if chosen and s in ranked and s not in mine}
    if current and parse_body(current)[0] in known and parse_body(current)[0] not in off:
        known.remove(parse_body(current)[0])
        known.insert(0, parse_body(current)[0])
    installed = [shell for shell in known if _has_binary(shell)]
    if not installed:
        # Nothing to list: Screen A (free OpenCode) replaces the all-not-installed list.
        if not known:
            return BodyChoice(False)
        return _free_start(home)
    _step('Which AI should brnrd think with? Best first')
    print(f"    {style.dim('· checking ' + ', '.join(installed) + ' …')}", flush=True)
    readings = _read_fuel(home.root, installed, _windows)
    # An AI with use left goes ahead of one at the floor or a failed read; unusable ones last.
    installed.sort(key=lambda shell: _fuel_rank(readings.get(shell), floor))
    known = [*installed, *(shell for shell in known if shell not in installed)]
    found, usable, with_use = [], [], []
    for shell in known:
        if not _has_binary(shell):
            print(f"    {style.dim('·')} {shell}: {style.dim('not installed')}")
            continue
        reading = readings.get(shell)
        if reading is SLOW:
            fuel = style.dim("found, couldn't check that it is signed in and has use left")
        elif reading == UNMETERED:
            fuel = style.dim(f'unmetered ({_unmetered_note(shell)})')
        elif not isinstance(reading, list):
            reason = str(reading or "couldn't check that it is signed in and has use left")
            if shell == 'claude':
                reason += "; if it isn't signed in: run claude, then /login"
            fuel = style.dim(reason)
        else:
            fuel = _fuel_text(reading)
            if _on_credits(home, shell):
                fuel += ' (on credits)'
            if _at_floor(reading, floor):
                when = _refill_time(reading, floor)
                fuel += style.dim(' (low: it waits until this refills' + (f', {when}' if when else '') + ')')
        found.append(shell)
        usable.append(_fuel_usable(reading, floor))
        with_use.append(_fuel_has_use(reading, floor))
        print(f"    {len(found)}. {shell}: {fuel}" + (style.dim(' (off)') if shell in off else ''))
    if not any(usable):
        # Found but none signed in and readable: never tick one as the AI; offer Screen A.
        return _free_start(home, unusable=bool(found))
    # Enter keeps the order, the one already set first, else the first with use left, else the first usable.
    keep = [i for i, shell in enumerate(found) if shell not in off]
    current_i = next((i for i, shell in enumerate(found) if current and shell == parse_body(current)[0]), None)
    if current_i is None or current_i not in keep or not with_use[current_i]:
        first = next((i for i in keep if with_use[i]),
                     next((i for i in keep if usable[i]), keep[0] if keep else 0))
        keep = [first, *(i for i in keep if i != first)]
    picked = keep or [0]
    if len(found) > 1:
        while True:
            answer = _ask('Enter keeps this order; or type the numbers best first (one left out is off):',
                          ' '.join(str(i + 1) for i in picked))
            tokens = answer.replace(',', ' ').split()
            if tokens and all(t.isdigit() and 1 <= int(t) <= len(found) for t in tokens):
                break
            print(f"  {style.dot()} Type numbers from the list, e.g. 2 1.")
        picked = list(dict.fromkeys(int(t) - 1 for t in tokens))
    order = [found[i] for i in picked]
    head = order[0]
    choice = current if current and parse_body(current)[0] == head else body_label(head, '')
    if choice != current:
        _write_body(home.root, choice)
    # Ranked harnesses not installed here stay on the list, after the found ones: installed later, they just work.
    rest = [s for s in default_order() if s not in found and s not in off]
    set_order(home, [s for s in [*order, *rest] if s in ranked] or [head])
    _ok(f"{choice} (kept)" if choice == current else choice)
    if len(order) > 1:
        print(f"  {style.dim('then ' + ', '.join(order[1:]) + ' when ' + head + ' is out of fuel or missing')}")
    print(f"  {style.dim('Change it any time: brnrd setup ai, or bodies.order in loom/preferences.toml.')}")
    # Out of quota is still signed in and usable: the AI stays ticked and the loom starts; the free
    # start is offered beside it (skipping keeps this AI), never instead of it.
    if _at_floor(readings.get(head), floor):
        return _free_start(home, beside=head, refill=_refill_time(readings.get(head), floor))
    return BodyChoice(True)


#: The OpenCode install line, pinned to the verified 2.5.1 (opencode.ai/docs, read 2026-12-16 20:21Z).
#: The installer accepts `-v/--version <version>` (https://opencode.ai/v2/install, read 2026-12-17 16:04Z)
#: and @opencode/cli-darwin-arm64 2.5.1 is on npm (read 2026-12-17 16:05Z); the unpinned line installs 2.6.1.
OPENCODE_INSTALL = 'curl -fsSL https://opencode.ai/v2/install | bash -s -- --version 2.5.1'
#: Body choice written on the free OpenCode start: shell opencode, core opencode/deepseek-v4.1-flash-free.
OPENCODE_FREE_CHOICE = 'opencode/opencode/deepseek-v4.1-flash-free'
#: The Antigravity install line (antigravity.google/docs/getting-started, read 2026-12-17 10:34Z).
AGY_INSTALL = 'curl -fsSL https://antigravity.google/cli/install.sh | bash'
#: Body choice written on the free Antigravity start: the agy body, its own model pick.
AGY_CHOICE = 'agy'
#: The GitHub Copilot CLI install line (github.com/github/copilot-cli README, read 2026-12-17 11:46Z).
COPILOT_INSTALL = 'curl -fsSL https://gh.io/copilot-install | PREFIX="$HOME/.local" bash'
#: The day every price below was read from the providers' own pages; printed beside them.
FUEL_READ_DATE = '2026-12-16'
#: The day the install lines below were read from each provider's own page; printed beside them.
FUEL_INSTALL_READ_DATE = '2026-12-17'
#: shell -> (install line, the page it was read from, the date read).
INSTALL_LINES: dict[str, tuple[str, str, str]] = {
    'claude': ('curl -fsSL https://claude.ai/install.sh | bash',
               'code.claude.com/docs/en/setup', FUEL_INSTALL_READ_DATE),
    'codex': ('curl -fsSL https://chatgpt.com/codex/install.sh | sh',
              'developers.openai.com/codex/cli', FUEL_INSTALL_READ_DATE),
    'agy': (AGY_INSTALL, 'antigravity.google/docs/getting-started', FUEL_INSTALL_READ_DATE),
    'copilot': (COPILOT_INSTALL, 'github.com/github/copilot-cli', FUEL_INSTALL_READ_DATE),
    'opencode': (OPENCODE_INSTALL, 'opencode.ai/docs', FUEL_INSTALL_READ_DATE),
}


class FuelRow(NamedTuple):
    """One paid fuel row: the same fields Screen B and the docs page show."""
    key: str
    name: str
    note: str
    price_line: str
    url: str
    read_date: str
    connect: str
    tank: str
    shell: str
    kind: str   # sign-in or paste
    core: str = ''


FUEL_ROWS: tuple[FuelRow, ...] = (
    FuelRow('1', 'Claude (Pro · Max · Ultra)', 'Claude Code',
            'Pro $20/mo ($17/mo yearly, $200 up front) · Max $100/mo · Ultra $200/mo',
            'claude.com/pricing', FUEL_READ_DATE,
            'sign in: run `claude`, then /login; come back and press Enter.',
            'plan', 'claude', 'sign-in'),
    FuelRow('2', 'ChatGPT / Codex', 'Codex CLI',
            'Plus €23/mo · Pro from €103/mo · Go €8/mo · Free €0   (shown in EUR)',
            'chatgpt.com/pricing', FUEL_READ_DATE,
            'sign in: run `codex login`; come back and press Enter.',
            'plan', 'codex', 'sign-in'),
    FuelRow('3', 'OpenCode Go', 'the OpenCode body',
            'Go $10/mo · Go Plus $40/mo (+ VAT/tax) · 12 months of Go $108',
            'opencode.ai/pricing', FUEL_READ_DATE,
            'paste a key from the OpenCode Console: saved to ~/.config/brnrd/opencode-go-key',
            'plan', 'opencode', 'paste', 'opencode-go/deepseek-v4.1-flash'),
    FuelRow('4', 'An Anthropic API key', 'pay as you go',
            'Sonnet 5.5 $2 in / $10 out per MTok · Opus 5.5 $4 / $20 · Haiku 5.5 $0.10 / $0.50',
            'claude.com/pricing', FUEL_READ_DATE,
            'paste a key from the Claude Console: saved to ~/.config/brnrd/anthropic-api-key-default',
            'key', 'claude', 'paste'),
)


def _run_installer(command=OPENCODE_INSTALL, timeout=300):
    """Run the OpenCode install line; a test stubs this, the person never sees it hang."""
    return subprocess.run(['sh', '-c', command], capture_output=True, text=True, timeout=timeout)


def _install_opencode():
    """Install OpenCode and read its version back; return ``(exe, version)`` or raise ValueError."""
    from brr import opencode_body
    try:
        done = _run_installer()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(str(exc) or type(exc).__name__) from None
    if done.returncode != 0:
        lines = (done.stderr or done.stdout or '').strip().splitlines() or ['the installer failed']
        raise ValueError(lines[-1])
    exe = opencode_body.find_binary()
    if not exe:
        raise ValueError('the installer finished but opencode was not found')
    reported = opencode_body.probe_version(exe)
    match = re.search(r'(\d+)\.(\d+)(?:\.(\d+))?', reported)
    if not match or (match.group(1), match.group(2)) != opencode_body.PINNED_SERIES:
        raise ValueError(
            f'OpenCode 2.5.x is needed (verified on {opencode_body.PINNED}); '
            f'found {reported or "no version"}')
    return exe, match.group(0)


def _install_agy():
    """Install Antigravity (agy) and read its version back; return ``(exe, version)`` or raise ValueError."""
    from brr import agy_body
    try:
        done = _run_installer(AGY_INSTALL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(str(exc) or type(exc).__name__) from None
    if done.returncode != 0:
        lines = (done.stderr or done.stdout or '').strip().splitlines() or ['the installer failed']
        raise ValueError(lines[-1])
    exe = agy_body.find_binary()
    if not exe:
        raise ValueError('the installer finished but agy was not found')
    reported = agy_body.probe_version(exe)
    version = agy_body.version_of(reported)
    if not version:
        raise ValueError(f'agy did not report a version ({reported or "no version"})')
    return exe, version


def _run_agy_login(exe: str, *, no_browser: bool = False) -> None:
    """Run ``agy login`` with this terminal attached: it opens a browser, or prints a URL and reads the pasted code."""
    args = [exe, 'login'] + (['--no-browser'] if no_browser else [])
    try:
        subprocess.run(args, timeout=300)
    except (OSError, subprocess.SubprocessError):
        pass


def _install_copilot():
    """Install GitHub Copilot CLI and read its version back; return ``(exe, version)`` or raise ValueError."""
    from brr import copilot_body
    try:
        done = _run_installer(COPILOT_INSTALL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(str(exc) or type(exc).__name__) from None
    if done.returncode != 0:
        lines = (done.stderr or done.stdout or '').strip().splitlines() or ['the installer failed']
        raise ValueError(lines[-1])
    exe = copilot_body.find_binary()
    if not exe:
        raise ValueError('the installer finished but copilot was not found')
    reported = copilot_body.probe_version(exe)
    version = copilot_body.version_of(reported)
    if not version:
        raise ValueError(f'copilot did not report a version ({reported or "no version"})')
    return exe, version


def _run_copilot_login(exe: str) -> None:
    """Run ``copilot login`` with this terminal attached: browser/loopback, or a device code when headless."""
    try:
        subprocess.run([exe, 'login'], timeout=300)
    except (OSError, subprocess.SubprocessError):
        pass


def _keep_hint(beside: str = '') -> str:
    """What option 5 does on Screen A: keep the out-of-quota AI beside it, or skip."""
    return f'keep {beside}' if beside else 'skip'


def _copilot_start(home, *, beside: str = '') -> BodyChoice:
    """Screen A choice 3: install Copilot CLI, run its GitHub sign-in, check it again, put it first."""
    from brr import copilot_body
    if not _has_binary('copilot'):
        _say_install('copilot', doing=True)
        try:
            exe, version = _install_copilot()
        except KeyboardInterrupt:
            print(f"\n  {style.cross()} GitHub Copilot install was cancelled. "
                  f"Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            return BodyChoice(False)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"  {style.cross()} GitHub Copilot could not be installed ({exc}). It needs the network once: "
                  "run the command above by hand, or pick 2 to start on OpenCode instead.")
            return BodyChoice(False)
        _ok(f"GitHub Copilot {version} installed")
    else:
        exe = copilot_body.find_binary()
    state = copilot_body.signed_in()
    if state is not True:
        print('     Sign in with your GitHub account: a browser tab or device code opens; finish there and come back.')
        try:
            _run_copilot_login(exe)
        except KeyboardInterrupt:
            print(f"\n  {style.cross()} GitHub Copilot sign-in was cancelled. "
                  f"Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            return BodyChoice(False)
        state = copilot_body.signed_in()
    if state is None:
        print(f"  {style.cross()} Could not check whether GitHub Copilot is signed in (its config file could not "
              "be read). Pick 2 to start on OpenCode's free models instead, or run `copilot login` and then "
              "`brnrd setup ai`.")
        return BodyChoice(False)
    if state is False:
        print(f"  {style.cross()} GitHub Copilot is not signed in yet. Pick 2 to start on OpenCode's free models "
              "instead, or run `copilot login` and then `brnrd setup ai`.")
        return BodyChoice(False)
    _ok('GitHub Copilot is signed in')
    if not _check_fuel(home, 'copilot', label='GitHub Copilot', prefer=True):
        print(f"  {style.cross()} GitHub Copilot is signed in, but its fuel check failed: "
              "pick 2 to start on OpenCode's free models instead.")
        return BodyChoice(False)
    _ok('brnrd will think with GitHub Copilot')
    return BodyChoice(True)


def _agy_start(home, *, beside: str = '') -> BodyChoice:
    """Screen A choice 1: install Antigravity, run its Google sign-in, check it again, put it first."""
    from brr import agy_body
    if not _has_binary('agy'):
        _say_install('agy', doing=True)
        try:
            exe, version = _install_agy()
        except KeyboardInterrupt:
            print(f"\n  {style.cross()} Antigravity install was cancelled. "
                  f"Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            return BodyChoice(False)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"  {style.cross()} Antigravity could not be installed ({exc}). It needs the network once: "
                  "run the command above by hand, or pick 2 to start on OpenCode instead.")
            return BodyChoice(False)
        _ok(f"Antigravity {version} installed")
    else:
        exe = agy_body.find_binary()
    state = agy_body.signed_in(exe)
    if state is not True:
        print('     Sign in with your Google account: a browser tab opens; finish there and come back.')
        try:
            _run_agy_login(exe)
        except KeyboardInterrupt:
            print(f"\n  {style.cross()} Antigravity sign-in was cancelled. "
                  f"Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            return BodyChoice(False)
        state = agy_body.signed_in(exe)
    if state is not True:
        print('     If no browser opened, sign in with a link instead: one is printed here, open it')
        print('     and paste the code back.')
        try:
            _run_agy_login(exe, no_browser=True)
        except KeyboardInterrupt:
            print(f"\n  {style.cross()} Antigravity sign-in was cancelled. "
                  f"Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            return BodyChoice(False)
        state = agy_body.signed_in(exe)
    if state is None:
        print(f"  {style.cross()} Could not check whether Antigravity is signed in (agy login --status did not "
              "answer). Pick 2 to start on OpenCode's free models instead, or run `agy login` and then "
              "`brnrd setup ai`.")
        return BodyChoice(False)
    if state is False:
        print(f"  {style.cross()} Antigravity is not signed in yet. Pick 2 to start on OpenCode's free models "
              "instead, or run `agy login` and then `brnrd setup ai`.")
        return BodyChoice(False)
    _ok('Antigravity is signed in with Google')
    if not _check_fuel(home, 'agy', label='Antigravity', prefer=True):
        print(f"  {style.cross()} Antigravity is signed in, but its fuel check failed: "
              "pick 2 to start on OpenCode's free models instead.")
        return BodyChoice(False)
    _ok('brnrd will think with Antigravity')
    return BodyChoice(True)


def _opencode_start(home) -> BodyChoice:
    """Screen A choice 2: install OpenCode and start on its free models (no account, no card)."""
    from .adapters import default_order, set_order
    from .service import _write_body
    _say_install('opencode', doing=True)
    try:
        _exe, version = _install_opencode()
    except KeyboardInterrupt:
        print(f"\n  {style.cross()} OpenCode install was cancelled. Nothing past the last ✓ was changed.")
        return BodyChoice(False)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"  {style.cross()} OpenCode could not be installed ({exc}). It needs the network once: "
              "run the command above by hand, or pick 4 to use an AI you have.")
        return BodyChoice(False)
    _ok(f"OpenCode {version} installed")
    _ok("brnrd will think with OpenCode's free models (no account, no card)")
    _write_body(home.root, OPENCODE_FREE_CHOICE)
    set_order(home, ['opencode', *(s for s in default_order() if s != 'opencode')])
    return BodyChoice(True)


def _free_start(home, *, unusable: bool = False, beside: str = '', refill: str | None = None) -> BodyChoice:
    """Screen A: no usable AI yet, or ``beside`` an AI that is signed in but out of quota: offer
    Antigravity (Google sign-in) first, OpenCode free second, GitHub Copilot third, the paid list,
    or skip. With ``beside`` the free start is offered beside the ticked AI: skipping (default)
    keeps it and its body choice stands."""
    if not _interactive():
        return BodyChoice(bool(beside))
    from .adapters import default_order
    from .service import _windows
    floor = load_config(home.root).hold_floor_pct
    _step('Which AI should brnrd think with?')
    if beside:
        until = f' (it waits until {refill})' if refill else ''
        print(f'  {beside} is out of quota right now{until}. You can also start free on Google Antigravity:')
    elif unusable:
        print('  No AI here is signed in with use left yet. brnrd can start free on Google Antigravity:')
    else:
        print('  No AI is installed on this computer yet. brnrd can start free on Google Antigravity:')
    print('  your Google account signs in, no card, a weekly limit on the free plan. Or on')
    print("  OpenCode's free models, which need no account at all (a daily request limit).")
    print()
    while True:
        print('  1. Install Antigravity and sign in with Google to start free' + ('' if beside else '   (default)'))
        print('  2. Install OpenCode and start free (no account, no card)')
        print('  3. I have GitHub Copilot: install its CLI and sign in with GitHub')
        print('     Copilot works on any plan; Copilot Free has a small monthly allowance GitHub does not publish.')
        print('  4. I have Claude, ChatGPT or another AI to connect')
        print(f'  5. Keep {beside} and wait for it to refill   (default)' if beside else '  5. Skip AI for now')
        answer = _ask('Choose', '5' if beside else '1')
        if answer == '1':
            choice = _agy_start(home, beside=beside)
            if choice:
                return choice
            print(f"  {style.dot()} Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            print()
            continue
        if answer == '2':
            choice = _opencode_start(home)
            if choice or not beside:
                return choice
            print(f"  {style.dot()} Keeping {beside}; it waits for its refill.")
            return BodyChoice(True)
        if answer == '3':
            choice = _copilot_start(home, beside=beside)
            if choice:
                return choice
            print(f"  {style.dot()} Pick 2 to start on OpenCode's free models instead, or 5 to {_keep_hint(beside)}.")
            print()
            continue
        if answer == '4':
            for shell in default_order():
                print(f"    {style.dim('·')} {shell}: {style.dim('not installed')}")
            _fuel_step(home)
            ready = [shell for shell in default_order() if _has_binary(shell)]
            readings = _read_fuel(home.root, ready, _windows)
            if beside:
                return BodyChoice(True)
            return BodyChoice(any(_fuel_usable(readings.get(shell), floor) for shell in ready), fuel_shown=True)
        if answer == '5':
            return BodyChoice(True) if beside else BodyChoice(False)
        print(f"  {style.dot()} Type 1, 2, 3, 4 or 5.")


def _now_fuel(home) -> str:
    """The ``Now:`` line on Screen B: what is feeding brnrd here at this moment."""
    from .adapters import default_body, parse_body
    try:
        shell = parse_body(default_body(home) or 'opencode')[0]
    except ValueError:
        shell = 'opencode'
    if shell == 'opencode':
        from brr.opencode_body import go_key
        if go_key(home):
            return 'OpenCode Go — the OpenCode body'
        return 'OpenCode free models — $0, no account, no card, a daily request limit.'
    if shell == 'agy':
        return 'Antigravity — free with your Google account, a weekly limit on the free plan.'
    if shell == 'copilot':
        return ('GitHub Copilot — any plan includes the CLI; Copilot Free has a small monthly allowance '
                'GitHub does not publish.')
    row = next((row for row in FUEL_ROWS if row.shell == shell and row.kind == 'sign-in'), None)
    return f"{row.name} — {row.note}" if row else shell


def _paste_key(prompt) -> str:
    """Read a secret from the terminal without echoing it; empty when nothing was typed."""
    import getpass
    try:
        return getpass.getpass(f"  {style.qmark()} {style.bold(prompt)}: ").strip()
    except (EOFError, OSError):
        return ''


def _write_secret(path: Path, value: str) -> None:
    """Write a secret file readable by its owner alone (0600); the value is never echoed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(value.strip() + '\n')
    os.chmod(path, 0o600)


def _set_provider_key(home, name: str, spec: str) -> None:
    """Set ``<name>.key`` in ``loom/providers.toml``, keeping every other line as written."""
    from .config import _render_value
    from .home import atomic_write
    path = home.root / 'loom' / 'providers.toml'
    lines = path.read_text(encoding='utf-8').splitlines() if path.is_file() else []
    setting = f"{name}.key = {_render_value(spec)}"
    live = [i for i, line in enumerate(lines) if line.partition('=')[0].strip() == f'{name}.key']
    if live:
        lines[live[-1]] = setting
        for index in live[:-1]:
            lines[index] = '# ' + lines[index]
    else:
        lines.append(setting)
    atomic_write(path, '\n'.join(lines) + '\n')


def _prefer_head(home, shell: str, core: str = '') -> None:
    """Put ``shell`` first in bodies.order and as model.default; the free OpenCode stays on the list."""
    from .adapters import body_label, default_order, set_order
    from .service import _write_body
    _write_body(home.root, body_label(shell, core))
    set_order(home, [shell, *(s for s in default_order() if s != shell)])


def _check_fuel(home, shell: str, *, label: str, core: str = '', prefer: bool = False) -> bool:
    """Re-read one shell's fuel and say it in plain words; move it to the head when told to."""
    from .service import _windows
    reading = _read_fuel(home.root, [shell], _windows).get(shell)
    if reading == UNMETERED:
        _ok(f"{label}: unmetered ({_unmetered_note(shell)})")
    elif isinstance(reading, list):
        text = _fuel_text(reading)
        if _on_credits(home, shell):
            text += ' (on credits)'
        _ok(f"{label}: {text}")
    else:
        print(f"  {style.cross()} {label}: {reading}")
        return False
    if prefer:
        _prefer_head(home, shell, core)
    return True


def _paste_opencode_go(home, row: FuelRow) -> bool:
    """Row 3: install OpenCode if it is missing, save a Go key (0600), name it, then re-read the gauge."""
    if not _has_binary('opencode'):
        line, page, date = INSTALL_LINES['opencode']
        print(f"     opencode is not installed yet; installing it first (about a minute) "
              f"({page}, read {date}):")
        print(f"       {line}")
        try:
            _exe, version = _install_opencode()
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"  {style.cross()} OpenCode could not be installed ({exc}). It needs the network once: "
                  "run the line above by hand, then brnrd setup ai.")
            return False
        _ok(f"OpenCode {version} installed")
    key = _paste_key('Paste your OpenCode Console API key (not shown)')
    if not key:
        print(f"  {style.dot()} No key pasted; nothing changed.")
        return False
    path = Path.home() / '.config' / 'brnrd' / 'opencode-go-key'
    _write_secret(path, key)
    _set_provider_key(home, 'opencode-go', 'file: ~/.config/brnrd/opencode-go-key')
    return _check_fuel(home, 'opencode', label=row.name, core=row.core, prefer=True)


def _paste_anthropic_key(home, row: FuelRow) -> bool:
    """Row 4: save an Anthropic API key (0600) where #3221's credit_key reads it; the body is Claude."""
    from . import tanks
    key = _paste_key('Paste your Anthropic API key (not shown)')
    if not key:
        print(f"  {style.dot()} No key pasted; nothing changed.")
        return False
    _write_secret(tanks._default_key_path(), key)
    _ok("Anthropic API key saved (no balance endpoint; brnrd prices its own requests, floor $5, cap $10/day)")
    if _has_binary('claude'):
        _prefer_head(home, 'claude')
    return True


def _fuel_step(home) -> None:
    """Screen B: the paid fuel list, the same rows as the docs page. Enter keeps what is set."""
    if not _interactive():
        return
    _step('Fuel: what keeps brnrd thinking')
    print(f"  Now: {_now_fuel(home)}")
    print('  Paid fuel is optional and can be added any time.')
    print()
    for row in FUEL_ROWS:
        print(f"  {row.key}  {row.name:<31} {row.note:<19} prices: {row.url}")
        print(f"     {row.price_line}")
        if not _has_binary(row.shell):
            _say_install(row.shell)
        print(f"     {row.connect}")
    print(f"  Prices read {FUEL_ROWS[0].read_date} from the providers' own pages; they change.")
    print()
    answer = _ask('Pick a number to add fuel, or Enter to stay as we are', '')
    row = next((row for row in FUEL_ROWS if row.key == answer), None)
    if row is None:
        return
    if row.kind == 'sign-in':
        if not _has_binary(row.shell):
            _say_install(row.shell)
        print(f"     {row.connect}")
        _ask('Press Enter when done', '')
        _check_fuel(home, row.shell, label=row.name, core=row.core, prefer=True)
    elif row.shell == 'opencode':
        _paste_opencode_go(home, row)
    else:
        if not _has_binary(row.shell):
            _say_install(row.shell)
            _ask('Press Enter when done', '')
            if not _has_binary(row.shell):
                print(f"  {style.cross()} {row.shell} is still not installed; "
                      "run the line above, then brnrd setup ai.")
                return
        _paste_anthropic_key(home, row)


def _sign_in_command(shell, reason):
    """The login command when ``reason`` is a sign-in failure, else None.

    A fuel check that failed for some other reason is not a sign-in.
    """
    text = (reason or '').lower()
    loginish = any(word in text for word in (
        'not logged', 'not signed', 'sign in', '/login', 'log in', 'login',
    ))
    grok_auth = shell == 'grok' and any(bit in text for bit in (
        '401', 'access key', 'auth.json',
    ))
    if not loginish and not grok_auth:
        return None
    return {
        'claude': 'run claude, then /login',
        'codex': 'run codex login',
        'grok': 'run grok login',
        'agy': 'run agy login',
        'copilot': 'run copilot login',
        'opencode': 'run brnrd setup ai',
    }.get(shell, f'sign in to {shell}')


def _say_harnesses(home):
    """Installed harnesses left out of the order, and ones that are not signed in."""
    from .adapters import _preferences, default_order
    from .service import _windows
    chosen = _preferences(home)[1].get('bodies.order')
    order = list(chosen) if isinstance(chosen, list) else None
    installed = [shell for shell in default_order() if _has_binary(shell)]
    if not installed:
        return
    readings = _read_fuel(home.root, installed, _windows)
    for shell in installed:
        if order is not None and shell not in order:
            print(f"  {style.dot()} {shell} is installed and not in the order: brnrd setup ai")
        reading = readings.get(shell, SLOW)
        if reading is SLOW or _readings_ok(reading):
            continue
        command = _sign_in_command(shell, str(reading or ''))
        if command:
            print(f"  {style.dot()} {shell} is not signed in: {command}")


def _say_next():
    """The two commands a set-up home can run next, dark door or not."""
    print(f"  {style.dim('Change or add the AI: brnrd setup ai')}")
    print(f"  {style.dim('Add or mend a channel: brnrd setup channel')}")


def _status(home):
    """What a set-up home has, said without asking anything; None when it has no channel yet."""
    from .service import _body_choice, _lock_held
    config = load_config(home.root)
    if not config.connectors:
        return None
    _step('brnrd is set up here')
    try:
        body = _body_choice(home.root)
    except (ValueError, OSError):
        body = None
    if body:
        _ok(f"thinks with {body}")
    else:
        print(f"  {style.cross()} no AI chosen yet: run brnrd setup ai")
    _say_harnesses(home)
    for name, (_kind, live, what) in door_states(home).items():
        if live is False:
            print(f"  {style.cross()} talks over {name}, but {what}: brnrd setup channel connects it again")
        else:
            _ok(f"talks over {name}" + (f" ({what})" if what else ''))
    if _lock_held(home.root):
        _ok('running')
    else:
        print(f"  {style.dot()} not running: start it with `brnrd loom install`")
    _say_next()
    return 0


def _loom_settings(home):
    from .gates import state_dir
    config = load_config(home.root)
    return config, state_dir(home.root, config)


def _start_failure_words(home, reason):
    """What a person reads when the loom would not start: the cause in plain words, never the receipt."""
    if 'Bootstrap failed: 125' in reason or 'Domain does not support specified action' in reason:
        return (
            "brnrd did not start. It runs as a login service, and that needs someone signed in "
            "at this Mac's screen; this shell has none (an ssh session, usually).\n"
            f"  To run it from this shell now: brnrd runtime loom --home {home.root} (keep the window open).\n"
            "  For good: sign in at the Mac, open Terminal and run `brnrd loom start`."
        )
    return (f"brnrd did not start: {reason or 'no reason given'}\n"
            "  `brnrd loom status` shows it again as `last start`.")


def _run_loom(home, before):
    """Pair first, then let the existing service verbs serve the new doors."""
    from . import service
    installed = service._installed_home(None, None)
    running = service._lock_held(home.root)
    changed = before != _loom_settings(home)
    if installed is not None and installed.resolve() != home.root.resolve():
        print(f'  brnrd already runs here for {installed}; '
              f'`brnrd loom install --home {home.root}` switches it to this one')
        return
    if installed is None:
        command = ['install', '--home', str(home.root)]
        # An editable install is the installer's --dev path. The updater's
        # auto policy follows main whenever the package lives in a checkout.
        if service._brr_source() is not None:
            command.append('--dev')
    else:
        command = ['restart' if running and changed else 'start']
    receipt = io.StringIO()
    try:
        with redirect_stdout(receipt):
            failed = service.main(command)
    except (Exception, SystemExit):
        print(receipt.getvalue(), end='')
        raise
    if failed:
        raise ValueError(_start_failure_words(home, service.first_error(receipt.getvalue())))
    _ok('restarted brnrd so the page opens' if command == ['restart']
        else 'brnrd is running')


def build_setup_parser(*, add_help=True):
    """The `brnrd setup` parser. `-h` and `setup help` both print this."""
    parser = argparse.ArgumentParser(
        prog='brnrd setup',
        description=(
            'Set up brnrd, or change what is already set up.\n'
            '\n'
            'Steps:\n'
            '  ai       choose which AI brnrd thinks with\n'
            '  channel  add or mend a door, and reconnect a chat\n'
            '\n'
            'Omit the step on a set-up home to see where things stand.\n'
            'Omit it on a new home to run first setup.'
        ),
        epilog=(
            'First setup: brnrd setup\n'
            'Add or change the AI: brnrd setup ai\n'
            'Reconnect a chat: brnrd setup channel\n'
            'Local board: brnrd setup channel --kind web --wait 0'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=add_help,
    )
    parser.add_argument(
        'step', nargs='?',
        help='ai, channel, or help; omit it to see this home or to run first setup',
    )
    parser.add_argument('--home', help='loom home to use; default is the one the loom service runs')
    parser.add_argument('--kind', help='connect this one door and skip the door menu')
    parser.add_argument('--name', help='name for the new channel')
    parser.add_argument('--person', help='person folder to pair as')
    parser.add_argument(
        '--timeout', type=float, default=180,
        help='seconds to wait while a door pairs',
    )
    parser.add_argument(
        '--wait', type=float, default=600,
        help='seconds to wait for brnrd to answer the first message; 0 skips',
    )
    return parser


def main(argv=None):
    parser = build_setup_parser()
    args = parser.parse_args(argv)
    if args.step not in (None, 'ai', 'channel'):
        parser.print_help()
        raise SystemExit(0 if args.step == 'help' else 2)
    # Pair the home the operator controls with loom status/where/install.
    from .ledger import read_facts
    from .service import _lock_held, _service_home
    home = Home(_service_home(args.home)[0])
    bundled = Path(__file__).parent / 'connectors'
    kinds = sorted({p.name for root in (bundled, home.root / 'loom/connectors')
                    for p in root.glob('*') if (p / 'carries').is_file() and (p / 'out').is_file()})
    from brr import __version__
    print(f"{style.bold('brnrd')} {style.dim(__version__)} {style.dim('· guided setup')}")
    print(f"{style.dim('home:')} {style.accent(str(home.root))}")
    if args.step == 'ai':
        try:
            choice = _choose_body(home)
            if not choice:
                print('  It answers once an AI is signed in: brnrd setup ai '
                      '(free: Antigravity with a Google account, or OpenCode with none).')
            elif not getattr(choice, 'fuel_shown', False):
                _fuel_step(home)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise SystemExit(str(exc)) from None
        except KeyboardInterrupt:
            print()
            raise SystemExit('Stopped; nothing past the last ✓ was changed.') from None
        return 0
    if args.step is None and not args.kind and _status(home) is not None:
        return 0
    try:
        _offer_remove_old_daemon()
        before = _loom_settings(home)
        choice = _choose_body(home)
        has_harness = bool(choice)
        fuel_shown = bool(getattr(choice, 'fuel_shown', False))
        doors = [args.kind] if args.kind else _choose_doors(home, kinds)
        if not doors:
            _ok('every door still reaches you; nothing to connect')
            page = _page_url(home)
            links = [(PLATFORMS['web'], page)] if page else []
            if not has_harness:
                _no_ai_yet(links)
                return 0
            person = _person(home, args)
            letters = [f for f in read_facts(home) if f.kind == 'letter']
            # A returning person has already said hello before this setup starts the loom.
            wrote = any(f.data.get('from') == f'person:{person}' for f in letters)
            if not _lock_held(home.root):
                _run_loom(home, before)
            _say_hello(home, person, links, 0 if wrote else args.wait, {f.id for f in letters})
            return 0
        if not args.kind:
            for kind in doors:
                _ok(_label(kind))
        login, why = _gh_login()
        # Before any seed: an earlier install's memory is restored, never seeded over.
        repo = backup_repo(home, login)
        person = _person(home, args)
        # A letter lands only on a thread on the self's main: seed it before pairing.
        if init_self(home.root, person=person).startswith('initialized '):
            _ok(identity_note(home.root / 'self'))
        rows = offers(home, 'relay' if 'relay' in doors else doors[0], login, why, repo)
        picked = set()
        if rows:
            _step('brnrd will also')
            picked = checklist(rows, start={key for key, _, _ in rows if key != 'app' or _gh_signed_in()})
        left = _take_offers(home, picked, rows, login, repo)
        links = []
        relay_paired = False

        def connect(kind):
            nonlocal relay_paired
            chat = pair(home, kind, args.name or _channel_name(home, kind), person, timeout=args.timeout, links=links)
            if kind == 'relay':
                relay_paired = True
            return chat

        try:
            if args.kind:  # one door named on the command line: it connects or setup says why
                _step(f"Connect {_label(args.kind)}")
                paired = [connect(args.kind)]
            else:
                paired, _ = _walk_doors(home, doors, kinds, connect)
            # Pairing has finished. The loom can ingest a message during startup.
            letters_before = None
            if has_harness and args.wait > 0 and any(paired):
                letters_before = {f.id for f in read_facts(home) if f.kind == 'letter'}
        finally:
            if 'app' in picked and not relay_paired:
                left.append('app')
            onboarding_asks(home, also=[LATER[key] for key in left])
        if 'app' in picked and relay_paired:
            print(f"  {style.dot()} Next, if you want brnrd.dev to reach your repos: install the GitHub App at {APP_URL}")
            if sys.stdout.isatty():
                import webbrowser
                webbrowser.open(APP_URL)
        if not has_harness:
            _no_ai_yet(links)
            return 0
        if any(paired):
            _run_loom(home, before)
            _say_hello(home, person, links, args.wait, letters_before)
            if args.wait > 0 and not fuel_shown:
                _fuel_step(home)
    except (ValueError, OSError, TimeoutError, subprocess.SubprocessError, SelfError) as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        print()
        raise SystemExit('Stopped; nothing past the last ✓ was changed.') from None
    return 0
