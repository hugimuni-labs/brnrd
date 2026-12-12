from brr.daemon2.facts import Fact
from brr.loom.runtime.reply_times import reply_times


def test_response_times_require_display_and_same_channel_delivery():
    def event(kind, ident, second, *, by="loom:x", **data):
        return Fact(kind, by, data, id=ident, at=f"2026-12-12T10:00:{second:02}+00:00")

    channel = "channel:cloud/ada"
    incoming = "letter:message"
    strand = "s-x-1"
    start = event("body.started", "start", 5, strand=strand, gen=2)
    display = event("shown", "wake", 4, strand=strand, gen=2, wait={
        "boundary_at": 1797069604, "letters": [{"letter": incoming}],
    })
    facts = [
        event("source", "source:message", 1, channel=channel),
        event("letter", incoming, 2, cites="source:message", **{"from": "person:ada"}),
        event("letter", "unread", 3, **{"from": "person:ada"}),
        event("letter", "other-person", 3, **{"from": "person:bob"}),
        display,
        start,
        event("shown", "later", 7, read=[incoming], ids=["unread", incoming]),
        event("letter.read", "explicit-open", 8, letter=incoming),
        event("letter", "wrong-channel", 8, by=f"strand:{strand}", re=incoming, to="channel:other/ada"),
        event("speech", "wrong-sent", 9, key="wrong-channel", state="sent"),
        event("letter", "draft", 10, by=f"strand:{strand}", re="message", to=channel),
        event("speech", "refused", 11, key="draft", state="not-sent"),
        event("letter", "reply", 12, by=f"strand:{strand}", re="message", to=channel),
        event("speech", "reply-sent", 14, key="reply", state="sent"),
    ]
    rows, days = reply_times(facts, "ada")
    assert set(rows) == {incoming, "unread"}
    assert rows[incoming] == {"day": "2026-12-12", "intake_to_read": 4,
                              "read_to_reply": 9, "replied": True}
    assert rows["unread"]["intake_to_read"] is None
    assert days[0]["messages"] == 2
    assert days[0]["read_to_reply"] == {"n": 1, "median": 9, "p90": 9}
    assert days[1]["messages"] == 0
    assert reply_times([f for f in facts if f is not start], "ada")[0][incoming]["intake_to_read"] == 6
