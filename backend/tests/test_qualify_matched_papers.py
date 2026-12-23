"""A paper the search found is read when it names something of the requirement that its project's chosen papers do not."""
from datetime import date

import pytest

from backend.app.qualify import experience as X
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM

TEXT = "The bidder should have set up a SCADA centre for a water board."


class PMS:
    def __init__(self, texts):
        self.texts = texts

    def get(self, command, **a):
        assert command == "doc"
        return {"document": {"_id": a["id"]}, "pages": [{"page": 1, "text": self.texts[a["id"]]}], "pages_available": [1]}


def picked(order, agreement, text=TEXT, dated="2021-02-18", kind="Agreement"):
    ctx = Ctx(PMS({"o": order, "a": agreement, "x": "Supply of pipes", "y": "Supply of pumps", "z": "Billing software"}),
              QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2024, 9, 12), {})
    p, q = {"id": "p"}, {"id": "q"}
    found = {"projects": [p, q], "matched": {"p": {"a": {"id": "a", "document_type": kind, "document_date": dated}}}}
    targets = [({"id": "o"}, p)] + [({"id": i}, q) for i in "xyz"]
    return [(d["id"], w) for d, _, w in X.matched_papers(ctx, {"id": "A"}, text, found, targets, None, date(2024, 9, 12))]


def test_the_agreement_behind_the_order_is_read():
    assert picked("Order for a billing system", "The vendor shall set up a SCADA room") == [("a", ["scada"])]


@pytest.mark.parametrize("order, agreement, more", [
    ("Order for a SCADA room", "The vendor shall set up a SCADA room", {}),                        # the order says it already
    ("Order for a billing system", "The vendor shall train the staff", {}),                        # says nothing new
    ("Order for a billing system", "The vendor shall set up a SCADA room", {"dated": "2026-03-24"}),   # after the bid date
    ("Order for a billing system", "The vendor shall set up a SCADA room", {"kind": "Technical Proposal"}),
    ("Order for a billing system", "We set up a centre for a water board", {"text": "The bidder should have set up a control centre for a water board."}),
])
def test_must_not_read_more_than_needed(order, agreement, more):
    assert picked(order, agreement, **more) == []


def test_reporting_is_found_under_the_name_orders_use():
    text = "Experience in data migration and regulatory reporting."
    assert "RBI returns" in X.other_names(text) and X.other_names("Experience in data migration.") == []
    assert picked("Order for a billing system", "Modules: Head office, RBI Returns, Fixed assets", text=text)[0][0] == "a"
