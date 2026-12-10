"""Loom step 5 slice 2: the loom speaks to people through the relay, at most once per part."""

from __future__ import annotations

import pytest

from brr.daemon2.facts import Fact
from brr.daemon2.leases import LocalLeaseAuthority
from brr.loom.runtime import speak as speak_mod
import connector_support as relay
from brr.loom.runtime.config import loom_clock
from brr.loom.runtime.home import Home
from brr.loom.runtime.ledger import append, read_facts
from brr.loom.runtime.port import PortError, fact_from_port, parse_boundary, render_boundary, write_send
from brr.loom.runtime.project import fold
from brr.loom.runtime.router import _answers_event, _header


@pytest.fixture
def home(tmp_path):
    h = Home(tmp_path / "home")
    h.root.mkdir(parents=True)
    person = h.root / "self" / "people" / "ada"
    person.mkdir(parents=True)
    (person / "channels.toml").write_text('channels = ["relay:telegram:42"]\n')
    relay.enable(h)
    return h


@pytest.fixture
def lease(home):
    authority = LocalLeaseAuthority(home.root / "ledger" / "leases", clock=loom_clock)
    got = authority.acquire("router", home.install_id(), 600)
    assert got is not None
    return got


class FakeClient:
    def __init__(self, fail_on: set[int] | None = None, status: int | None = None):
        self.sent: list[dict] = []
        self.fail_on = fail_on or set()
        self.status = status

    def send(self, payload):
        n = len(self.sent) + 1
        self.sent.append(payload)
        if n in self.fail_on:
            err = RuntimeError(f"brnrd POST -> {self.status}" if self.status else "connection reset after write")
            err.status_code = self.status
            raise err
        return {"message_id": 1000 + n}

    files: list[tuple] = []
    file_status: int | None = 0

    def send_file(self, platform, chat, path, name, reply_to=None):
        self.files = [*self.files, (platform, chat, open(path, "rb").read(), name, reply_to)]
        if self.file_status != 0:
            err = RuntimeError(f"brnrd POST /v1/daemons/files -> {self.file_status}")
            err.status_code = self.file_status
            raise err
        return {"platform": platform, "message_id": "2001"}


def _blob(home, data=b"\x89PNG board"):
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    (home.root / "blobs").mkdir(exist_ok=True)
    (home.root / "blobs" / sha).write_bytes(data)
    return sha


@pytest.fixture
def client(monkeypatch, home):
    c = FakeClient()
    relay.install_out(monkeypatch, home, c)
    return c


def test_long_answer_splits_and_a_lost_part_is_never_resent(home, lease, monkeypatch):
    c = FakeClient(fail_on={2})
    relay.install_out(monkeypatch, home, c)
    body = "\n".join(f"line {i:04d} " + "x" * 80 for i in range(100))  # ~9,000 chars
    status, fact, unsure = speak_mod.speak(home, lease, "s-a/answer", body,
                                           channel="channel:relay/telegram:42")
    assert len(c.sent) == 2  # per-letter: a failed part stops the connector
    assert status == "maybe-sent" and fact.data["state"] == "intended"
    assert unsure == ["s-a/answer"]
    assert not any(f.kind == "speech.part" for f in read_facts(home))
    speak_mod.speak(home, lease, "s-a/answer", body, channel="channel:relay/telegram:42")
    assert len(c.sent) == 2


def test_answer_to_an_event_posts_its_event_id(home, lease, client):
    status, *_ = speak_mod.speak(home, lease, "s-a/re", "hi", channel="channel:relay/telegram:42",
                                context={"re": "ev_7"})
    assert status == "sent"
    assert client.sent == [{"body_markdown": "hi", "event_id": "ev_7"}]


def test_unprompted_send_names_the_platform_never_a_chat(home, lease, client):
    speak_mod.speak(home, lease, "s-a/hey", "hey", channel="channel:relay/telegram:42")
    assert client.sent == [{"body_markdown": "hey", "platform": "telegram", "chat_id": "42"}]


def test_only_a_known_persons_direct_chat_is_speakable(home):
    assert relay.person_dm(home, "channel:relay/telegram:42") == "person:ada"
    assert relay.person_dm(home, "channel:relay/telegram:-100123") is None  # a group
    assert relay.person_dm(home, "channel:relay/whatsapp:42") is None
    assert relay.person_dm(home, "channel:fake") is None


def test_header_and_event_resolution_from_the_fold(home):
    append(home, Fact(kind="letter", by="loom:aaaa", id="letter:relay:ev_9",
                      data={"id": "letter:relay:ev_9", "from": "person:ada",
                            "to": "thread:brnrd", "body": "q",
                            "cites": "source:relay:ev_9"}))
    append(home, Fact(kind="router", by="loom:aaaa", id="router:1",
                      data={"gen": 1, "until": loom_clock() + 600, "install": "aaaa"}))
    append(home, Fact(kind="lease", by="loom:aaaa", id="lease:inbox:1",
                      data={"thread": "brnrd", "strand": "s-aaaa-one", "gen": 1,
                            "router_gen": 1, "install": "aaaa"}))
    state = fold(read_facts(home))
    answer = Fact(kind="letter", by="strand:s-aaaa-one", id="s-aaaa-one/a",
                  data={"id": "s-aaaa-one/a", "from": "s-aaaa-one",
                        "to": "channel:relay/telegram:42", "re": "letter:relay:ev_9"})
    assert _answers_event(state, answer) == "ev_9"
    assert _header(state, answer) == "b·_·d ⌁ [ brnrd ]"


def test_port_accepts_relay_channels_and_refuses_unknown_kinds(tmp_path):
    room = tmp_path / "home" / "rooms" / "s-aaaa-one"
    (room / "port" / "out").mkdir(parents=True)
    for platform in ("whatsapp", "slack"):
        with pytest.raises(PortError):
            write_send(room, to=f"channel:{platform}/42", sender="s-aaaa-one", body="b")
    with pytest.raises(PortError):
        write_send(room, to="channel:email/x", sender="s-aaaa-one", body="b")
    with pytest.raises(PortError):
        write_send(room, to="channel:relay/telegram:../../x", sender="s-aaaa-one", body="b")


def test_a_reply_binds_to_the_letter_its_message_carried(home, lease, client):
    speak_mod.speak(home, lease, "s-a/answer", "hi", channel="channel:relay/telegram:42")
    from test_loom_relay import speak as spoke
    spoke(home, "s-a", "first", chat="relay/telegram:42", receipt=False)
    facts = read_facts(home)
    assert relay.thread_for_message(facts, "channel:relay/telegram:42", "telegram:42:1001") == "first"
    assert relay.thread_for_message(facts, "channel:relay/telegram:42", "telegram:42:1001") == "first"
    # Same id, another chat or platform: binds nothing.
    assert relay.thread_for_message(facts, "channel:relay/telegram:43", 1001) is None
    assert relay.thread_for_message(facts, "channel:relay/whatsapp:42", 1001) is None
    assert relay.thread_for_message(facts, "channel:relay/telegram:42", 9999) is None
    # A strand can't plant a receipt: only the loom's own speech.part counts.
    forged = Fact(kind="speech.part", by="strand:s-x", id="speech.part:forged",
                  data={"key": "s-x/evil", "channel": "channel:relay/telegram:42",
                        "receipt": {"message_id": 7}})
    assert relay.thread_for_message([forged], "channel:relay/telegram:42", 7) is None


def test_a_split_event_answer_responds_once_then_follows_with_messages(home, lease, client):
    body = "\n".join("y" * 90 for _ in range(90))  # > one Telegram part
    speak_mod.speak(home, lease, "s-a/long", body, channel="channel:relay/telegram:42",
                    context={"re": "ev_1"})
    assert len(client.sent) >= 2
    assert client.sent[0].get("event_id") == "ev_1"
    assert all("event_id" not in p and p["platform"] == "telegram" for p in client.sent[1:])


def test_client_routes_answers_to_responses_and_the_rest_to_messages(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(relay.cloud, "_load_state_from_dir",
                        lambda d: {"brnrd_url": "https://relay", "token": "t"})
    monkeypatch.setattr(relay.cloud, "_request",
                        lambda url, method, path, **kw: calls.append((path, kw["json"])) or {})
    c = relay.RelayClient(tmp_path)
    c.send({"event_id": "ev_1", "body_markdown": "a"})
    c.send({"platform": "telegram", "body_markdown": "b"})
    assert calls == [
        ("/v1/daemons/responses", {"event_id": "ev_1", "body_markdown": "a", "status": "done"}),
        ("/v1/daemons/messages", {"platform": "telegram", "body_markdown": "b"}),
    ]


def test_response_without_message_id_has_no_binding_receipt(home, lease, monkeypatch):
    class ResponseClient:
        def send(self, payload):
            return {"event_id": payload["event_id"], "forwarded": True}
    relay.install_out(monkeypatch, home, ResponseClient())
    status, *_ = speak_mod.speak(home, lease, "s-a/answer#2", "hi",
                               channel="channel:relay/telegram:42", context={"re": "ev_1"})
    assert status == "sent"
    assert not any(f.kind == "speech.part" for f in read_facts(home))


def test_port_cannot_claim_another_strands_sender(home):
    from test_loom_relay import speak as spoke
    spoke(home, "s-writer", "first", receipt=False)
    spoke(home, "s-other", "second", receipt=False)
    letter = fact_from_port({"kind": "letter", "id": "s-writer/spoof",
                             "to": "channel:relay/telegram:42", "from": "s-other",
                             "body": "hello"}, "s-writer", 1)
    assert letter.by == "strand:s-writer"
    assert letter.data["from"] == "s-writer"
    state = fold(read_facts(home))
    assert _header(state, letter) == "b·_·d ⌁ [ first ]"
    boundary = render_boundary("s-reader", 1, "brnrd", [letter], set(),
                               {"s-writer": "first", "s-other": "second"})
    shown, = parse_boundary(boundary).letters
    assert shown.sender == "s-writer" and shown.reply == "thread:first"


@pytest.mark.parametrize('reply', [False, True], ids=['fresh', 'multipart-answer'])
def test_github_part_is_refused_before_any_request(home, lease, monkeypatch, reply):
    client = FakeClient()
    relay.install_out(monkeypatch, home, client)
    text = 'x' * 65537 if reply else 'hello'
    status, fact, unsure = speak_mod.speak(home, lease, 's-a/no-fresh', text,
        channel='channel:relay/github:42', context={'re': 'ev_1'} if reply else {})
    assert status == 'not-sent' and not unsure
    assert client.sent == []
    assert 'answered with gh' in fact.data['reason']


@pytest.mark.parametrize('code', [404, 409, 501])
def test_server_refusal_of_the_first_part_is_not_sent(home, lease, monkeypatch, code):
    client = FakeClient(fail_on={1}, status=code)
    relay.install_out(monkeypatch, home, client)
    status, fact, unsure = speak_mod.speak(home, lease, 's-a/wa', 'hello',
                                           channel='channel:relay/whatsapp:42')
    assert status == 'not-sent' and not unsure
    assert client.sent[0]['chat_id'] == '42'
    assert str(code) in fact.data['reason']


def test_server_refusal_after_a_part_went_is_maybe_sent(home, lease, monkeypatch):
    client = FakeClient(fail_on={2}, status=409)
    relay.install_out(monkeypatch, home, client)
    status, _fact, unsure = speak_mod.speak(home, lease, 's-a/wa2', 'x' * 5000,
                                            channel='channel:relay/whatsapp:42')
    assert status == 'maybe-sent' and unsure == ['s-a/wa2']
    assert len(client.sent) == 2


def test_a_file_goes_under_the_text_and_both_parts_are_in_the_receipt(home, lease, client):
    sha = _blob(home)
    status, fact, unsure = speak_mod.speak(home, lease, "s-a/pic", "the board", channel="channel:relay/telegram:42",
                                           context={"attach": f"{sha} board.png"})
    assert (status, unsure) == ("sent", [])
    assert client.sent == [{"body_markdown": "the board", "platform": "telegram", "chat_id": "42"}]
    assert client.files == [("telegram", "42", b"\x89PNG board", "board.png", "1001")]
    parts = [f.data["receipt"] for f in read_facts(home) if f.kind == "speech.part"]
    assert parts == [{"message_id": "telegram:42:1001"},
                     {"message_id": "telegram:42:2001", "attach": "sent"}]
    assert fact.data["attach"] == {"sent": True, "why": "", "name": "board.png"}


@pytest.mark.parametrize("code", [413, 422, 501])
def test_a_refused_file_is_said_in_the_chat_and_the_letter_stays_sent(home, lease, client, code):
    client.file_status = code
    sha = _blob(home)
    status, fact, unsure = speak_mod.speak(home, lease, "s-a/big", "here", channel="channel:relay/telegram:42",
                                           context={"attach": f"{sha} big.png"})
    assert (status, unsure) == ("sent", [])
    assert [p["body_markdown"] for p in client.sent][1].startswith("big.png did not come through")
    assert "stays on the host" in client.sent[1]["body_markdown"]
    # The note's part reads as a refusal, never as the file (s-ae66-s6n3ck/v7bo4).
    last = [f.data["receipt"] for f in read_facts(home) if f.kind == "speech.part"][-1]
    assert last["attach"] == "refused"
    assert fact.data["attach"]["sent"] is False and fact.data["attach"]["name"] == "big.png"
    assert str(code) in fact.data["attach"]["why"]


def test_a_file_upload_with_no_answer_is_maybe_sent_and_never_resent(home, lease, client):
    client.file_status = None  # connection reset after the bytes went
    sha = _blob(home)
    status, _fact, unsure = speak_mod.speak(home, lease, "s-a/lost", "here", channel="channel:relay/telegram:42",
                                            context={"attach": f"{sha} x.png"})
    assert status == "maybe-sent" and unsure == ["s-a/lost"]
    speak_mod.speak(home, lease, "s-a/lost", "here", channel="channel:relay/telegram:42",
                    context={"attach": f"{sha} x.png"})
    assert len(client.files) == 1 and len(client.sent) == 1


def test_a_github_answer_with_a_file_is_refused_before_any_request(home, lease, client):
    sha = _blob(home)
    status, fact, _ = speak_mod.speak(home, lease, "s-a/gh", "hi", channel="channel:relay/github:42",
                                      context={"re": "ev_1", "attach": f"{sha} x.png"})
    assert status == "not-sent" and client.sent == [] and client.files == []
    assert "carries no file" in fact.data["reason"]


def test_a_file_to_the_board_chat_is_sent_and_says_where_the_file_is(home, lease, client):
    # s-ae66-ni0q7m/vkt97: a picture to channel:cloud/loom:<who> drew maybe-sent within a second.
    # brnrd.dev reads the letter from the loom's snapshot, so out sends nothing and must still
    # say what became of the file.
    sha = _blob(home)
    status, fact, unsure = speak_mod.speak(home, lease, "s-a/board", "the lens", channel="channel:relay/loom:ada",
                                           context={"attach": f"{sha} lens.png"})
    assert (status, unsure) == ("sent", [])
    assert client.sent == [] and client.files == []
    assert fact.data["attach"] == {"sent": False, "why": "the board chat does not show files yet", "name": "lens.png"}


def test_an_out_that_breaks_its_contract_leaves_the_reason_on_the_speech(home, lease, monkeypatch):
    import json
    import subprocess
    def broken(*a, **k):  # an out that answers a file with no word on it
        return subprocess.CompletedProcess(a[0], 0, json.dumps({"ids": []}), "")
    monkeypatch.setattr(speak_mod.subprocess, "run", broken)
    sha = _blob(home)
    status, fact, _ = speak_mod.speak(home, lease, "s-a/why", "hi", channel="channel:relay/telegram:42",
                                      context={"attach": f"{sha} x.png"})
    assert status == "maybe-sent" and fact.data["state"] == "intended"
    log = (home.root / "loom" / "loom.log").read_text()
    assert "speak: s-a/why to channel:relay/telegram:42 is uncertain: ValueError: out must print" in log
