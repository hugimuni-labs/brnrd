from brr.daemon2.facts import Fact
from brr.loom.runtime.board import letters_of
from brr.loom.runtime.ledger import read_facts
from test_wishes import heard, ledger  # noqa: F401


def test_board_results_use_the_recipient_of_each_delivery_receipt(ledger):
    home, seat = ledger
    wish = heard(home, seat, "A timed transcript")
    facts = read_facts(home)
    for name, target in [
        ("worker", "thread:inbox"),
        ("inbox", "channel:cloud/loom:ada"),
        ("legacy", None),
    ]:
        delivery_id = f"wish.result:{name}"
        facts.append(Fact(kind="wish.result", by="strand:s-aaaa-test", id=delivery_id, data={
            "wish": wish, "kind": "file", "ref": "screens.md", "line": name, "delivered": True,
        }))
        if target:
            facts.append(Fact(kind="letter", by="strand:s-aaaa-test", id=f"letter:{name}", data={
                "to": target, "body": "The transcript is ready.", "delivery_receipt": delivery_id,
            }))
    _, rows = letters_of(facts)
    results = {r["line"]: r for row in rows if row["wish"] == wish for r in row["results"]}
    assert results["worker"]["audience"] == "thread:inbox"
    assert results["inbox"]["audience"] == "person"
    assert "audience" not in results["legacy"]
