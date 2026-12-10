"""The cloud client's wire operations, shared by the two folder executables."""

import json
import os
import time
from pathlib import Path
from urllib.parse import quote
from brr.gates import cloud
from brr.loom.runtime import gates
from brr.loom.runtime.config import load_config
from brr.loom.runtime.home import atomic_write


def settings():
    root = Path(os.environ['BRNRD_CONFIG']).parent.parent
    config = load_config(root)
    return config, Path(os.environ['BRNRD_STATE']), gates.state_dir(root, config)


def refused_link(state) -> str:
    """What a person reads when brnrd.dev rejects the key this home saved.

    The account is the one stored beside the key. A 401 body does not name
    a login, and this sentence does not invent one.
    """
    account = state.get('account_id') if isinstance(state, dict) else None
    if isinstance(account, str) and account.strip():
        who = f"account {account.strip()}"
    else:
        who = "it names no account"
    return (f"brnrd.dev refused this computer's saved link ({who}). "
            "The saved key was not accepted.")


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


#: After brnrd.dev says the account has no iPhone, chat letters skip the alert
#: call this long; a phone paired meanwhile gets its first alert within it.
IOS_NONE_HOLD_S = 600


def message_id(platform, chat, ident):
    return f'{platform}:{quote(str(chat), safe="")}:{quote(str(ident), safe="")}'


class RelayClient:
    def __init__(self, state_dir):
        self.state_dir = Path(state_dir)

    def _state(self):
        state = cloud._load_state_from_dir(self.state_dir)
        if not state.get('brnrd_url') or not state.get('token'):
            raise RuntimeError('relay: cloud state has no URL or token')
        return state

    def pull(self, cursor):
        state = self._state()
        return cloud._request(state['brnrd_url'], 'GET', '/v1/daemons/inbox', token=state['token'],
                              params=dict(since=cursor, wait=cloud._POLL_WAIT_S, loom_drafts=True),
                              timeout=cloud._POLL_TIMEOUT_S)

    def send(self, payload):
        state = self._state()
        if payload.get('event_id'):
            payload = dict(payload, status='done')
            path = '/v1/daemons/responses'
        else:
            path = '/v1/daemons/messages'
        return cloud._request(state['brnrd_url'], 'POST', path, token=state['token'], json=payload, retry=False)

    def notify_ios(self, letter, *, now=None):
        """Ask brnrd.dev to alert the account's iPhones; the letter's text stays here.

        The server answers how many iPhones are registered. With none, the
        next ``IOS_NONE_HOLD_S`` of chat letters make no call at all.
        """
        now = time.time() if now is None else now
        hold = self.state_dir / 'ios-alerts.json'
        if read(hold, {}).get('none_until', 0) > now or not letter.get('body', '').strip():
            return
        state = self._state()
        answer = cloud._request(
            state["brnrd_url"], "POST", "/v1/daemons/loom/ios-notifications",
            token=state["token"], retry=False, timeout=3.0,
            json={
                "letter_id": letter["id"],
                "kind": letter.get("notification_kind", "letter"),
                "ref": letter.get("notification_ref") or None,
            },
        )
        if answer.get('devices') == 0:
            atomic_write(hold, json.dumps({'none_until': now + IOS_NONE_HOLD_S}))
        elif hold.exists():
            hold.unlink(missing_ok=True)

    def send_file(self, platform, chat, path, name, reply_to=None):
        """POST the file's bytes to /files; the server's ack, or RuntimeError with status_code."""
        state = self._state()
        params = dict(platform=platform, chat_id=chat, name=name)
        if reply_to not in (None, ''):
            params['reply_to'] = reply_to
        url = state['brnrd_url'].rstrip('/') + '/v1/daemons/files'
        headers = {'Authorization': f"Bearer {state['token']}", 'Content-Type': 'application/octet-stream'}
        try:
            with open(path, 'rb') as body:
                resp = cloud._send('POST', url, params=params, data=body, headers=headers,
                                   timeout=300, repeat=False)
        except cloud.requests.RequestException as exc:
            raise RuntimeError(f'relay: file upload failed ({type(exc).__name__})') from None
        if not 200 <= resp.status_code < 300:
            err = RuntimeError(f'brnrd POST /v1/daemons/files -> {resp.status_code}: {resp.text[:200]}')
            err.status_code = resp.status_code
            raise err
        return resp.json() if resp.content else {}

    def presence(self, operations):
        state = self._state()
        return cloud._request(state['brnrd_url'], 'POST', '/v1/daemons/loom/presence',
                              token=state['token'], json=operations, retry=False, timeout=5)

    def typing(self, chats):
        state = self._state()
        return cloud._request(state['brnrd_url'], 'POST', '/v1/daemons/loom/typing',
                              token=state['token'], json=chats, retry=False, timeout=5)

    def download_attachment(self, event_id, index, dest):
        """True once the bytes are in ``dest``; ``too_large`` says whether a miss was the cap."""
        state = self._state()
        status = []
        ok = cloud._download_attachment(state['brnrd_url'], state['token'], event_id, index, dest, status)
        self.too_large = not ok and 413 in status
        return ok
