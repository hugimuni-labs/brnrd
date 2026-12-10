"""One external effect per letter. An uncertain attempt is never repeated."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from brr.daemon2.facts import Fact
from brr.daemon2.leases import LocalLeaseAuthority, StaleLease
from .config import loom_clock
from .connector import carries, environment, instances
from .home import channel_parts
from .ledger import append
from .port import _front

def speak(home, router_lease, key, text, *, channel=None, context=None, authorize=None):
    if not key:
        raise ValueError('speak: empty key')
    if channel is None:
        names = instances(home)
        if len(names) != 1:
            raise ValueError('speak requires an explicit channel when there is not exactly one instance')
        channel = f'channel:{next(iter(names))}'
    name, chat = channel_parts(channel, home)
    from .connector_ownership import allowed, require, Unavailable
    if not allowed(home, name, authorize):
        return 'unavailable', None, []
    _name, folder, flags = carries(home)[name]
    fields = dict(kind='letter', id=key, **(context or {}), to=chat or '')
    if fields.get('edit') and 'edit' not in flags:
        raise ValueError(f'{name} does not carry edits')
    # A file rides only where the channel takes files; elsewhere the text
    # already names its path on the host.
    attach = fields.pop('attach', None)
    carried = None  # what became of the file, for the ledger and the sender
    if attach and 'attach' in flags:
        from .port import _blob_of
        fields['attach'] = str(_blob_of(home.root, attach))
        fields['attach-name'] = attach.partition(' ')[2]
    elif attach:
        carried = dict(sent=False, why=f'{name} does not carry files')
    authority = LocalLeaseAuthority(home.root / 'ledger/leases', clock=loom_clock)
    if not authority.authorize(router_lease):
        return 'stepped-down', None, []
    safe = hashlib.sha256(key.encode()).hexdigest()
    prior = list(authority.sends.read('sends', safe))
    receipt = next((f.data['receipt'] for f in prior if f.kind == 'sent'), None)
    intended = max((i for i, f in enumerate(prior) if f.kind == 'intended'), default=-1)
    aborted = max((i for i, f in enumerate(prior) if f.kind == 'aborted'), default=-1)
    if receipt is None and intended > aborted:
        status, receipt = 'maybe-sent', {}
    else:
        def run(_key, _gen):
            with tempfile.TemporaryDirectory(prefix='loom-letter-') as tmp:
                path = Path(tmp) / 'letter.md'
                path.write_text(_front(fields, text), encoding='utf-8')
                try:
                    require(home, name, authorize)
                except Unavailable:
                    # The local intention exists, but transport was never
                    # invoked. Durable proof permits this draft to recover.
                    authority.sends.record('sends', safe, 'aborted', router_lease.holder,
                                           {'key': key, 'gen': router_lease.gen})
                    raise
                proc = subprocess.run([str(folder / 'out'), str(path)], env=environment(home, name),
                                      capture_output=True, text=True,
                                      timeout=600 if 'attach' in fields else 60)
            if proc.returncode == 3:
                return dict(status='not-sent', reason=proc.stderr.strip(), ids=[])
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or f'out exited {proc.returncode}')
            result = json.loads(proc.stdout)
            if not isinstance(result, dict) or not isinstance(result.get('ids'), list) or any(
                    not isinstance(i, (str, int)) or isinstance(i, bool) for i in result['ids']):
                raise ValueError('out must print {"ids": [message ids]}')
            said = result.get('attach')
            if 'attach' in fields and not (isinstance(said, dict) and isinstance(said.get('sent'), bool)):
                # The text went; an out that cannot say whether the file did is uncertain.
                raise ValueError('out must print "attach": {"sent": true|false} for a letter with a file')
            return dict(result, status='sent')
        try:
            receipt = receipt if receipt is not None else authority.effect_once(router_lease, safe, run)
            status = receipt['status']
        except StaleLease:
            return 'stepped-down', None, []
        except Unavailable:
            return 'unavailable', None, []
        except Exception as exc:  # an intended effect may have reached the person
            status, receipt = 'maybe-sent', {}
            # The fact stays as a retry writes it; the cause goes to the loom log, where a
            # broken out contract was invisible (s-ae66-ni0q7m/vkt97).
            try:
                from .loom import _log
                _log(home, f'speak: {key} to {channel} is uncertain: {type(exc).__name__}: {exc}'[:400])
            except Exception:
                pass
    ids = receipt.get('ids', [])
    if isinstance(receipt.get('attach'), dict):
        carried = dict(sent=receipt['attach']['sent'], why=str(receipt['attach'].get('why') or ''))
    elif status != 'sent':
        carried = None
    for n, ident in enumerate(ids, 1):
        part = dict(message_id=ident)
        if n == len(ids) and isinstance(receipt.get('attach'), dict):
            # The last part is the file, or the note said in its place.
            part['attach'] = 'sent' if carried['sent'] else 'refused'
        append(home, Fact(kind='speech.part', by=f'loom:{home.install_id()}', id=f'speech.part:{key}#{n}',
               data=dict(key=key, part=f'{key}#{n}', channel=channel, receipt=part)))
    state = 'intended' if status == 'maybe-sent' else status
    data = dict(key=key, state=state, router_gen=router_lease.gen, reason=receipt.get('reason', ''))
    if carried is not None and attach:
        data['attach'] = dict(carried, name=attach.partition(' ')[2])
    fact = append(home, Fact(kind='speech', by=f'loom:{home.install_id()}', id=f'speech:{state}:{key}',
                  data=data))
    return status, fact, [key] if status == 'maybe-sent' else []
