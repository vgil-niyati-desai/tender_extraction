"""An order or contract shows the award: work asked as DONE is proven only by a completion paper; and a project never borrows the
date of the client's other contract."""
from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import assess, completion_needed, work_state

BID = date(2024, 9, 12)
REQ = "The bidder should have implemented a leak control centre for a water board. Copy of contract document"


def run(*items, req=REQ):
    """items: (project id, document type, page date or None, role)."""
    b, ids = EvidenceBag("X"), []
    for n, (pid, kind, when, role) in enumerate(items, 1):
        base = {"id": f"X/E{n}", "pms_doc_id": f"d{n}", "file_name": f"p{n}.pdf", "document_type": kind, "page": 1, "client": "Lakeside Water Board",
                "project_title": pid, "extracted_by": "llm", "quote_verified": True, "fact": "f", "quote": "implementation of the leak control centre",
                "values": {"project_id": pid}}
        b.items.append(base)
        ids.append(base["id"])
        if when:
            b.items.append({**base, "id": f"X/E{n + 50}", "extracted_by": "pattern", "quote": f"dated {when}",
                            "values": {"project_id": pid, "date": when, "role": role, "document_type": kind}})
    r = {"attributes": [{"n": 1, "text": "Leak control centre implemented", "core": True, "options": []}], "projects": [{
        "project": "Leak control centre", "evidence_ids": ids, "work_type": "same", "client_type": "govt", "shows": [1], "missing": [],
        "options_shown": {}, "reason": "r"}]}
    return assess(req, r, b, window=None, bid_date=BID, years_n=None, proof="Copy of contract document", alts=None)


def test_a_later_order_does_not_borrow_the_date_of_the_clients_other_contract():
    r = run(("new", "Completion Certificate", "2025-01-27", "document"), ("new", "Purchase Order", "2025-01-27", "award"),
            ("old", "Completion Certificate", "2024-09-05", "document"))
    assert r["verdict"] == "Partially Meets" and "belongs to another contract" in r["explanation"]


def test_a_contract_copy_shows_the_award_only():
    r = run(("p", "Contract", "2023-02-02", "award"))
    assert r["verdict"] == "Partially Meets" and "completed work is not" in r["explanation"]
    assert run(("p", "Completion Certificate", "2023-02-02", "document"))["verdict"] == "Meets"


@pytest.mark.parametrize("text, proof, needed", [
    # no paper named: experience means work done, unless the condition accepts unfinished work
    ("The bidder should have implemented a control centre", "", True), ("Bidder must show expertise in web portals", None, True),
    ("The bidder should have experience of hosting for a government body", "", True),
    ("The bidder should have received at least two orders for software", "", False),
    ("should have executed or be executing on-going works", "", False),
    # the papers the tender names govern
    ("The bidder should have experience of hosting for a government body", "Copies of work orders", False),
    ("The bidder should have experience of hosting for a government body", "Work order along with completion certificate", True),
    ("The bidder should have experience of hosting", "Any one of: (i) purchase order, (ii) completion certificate", False),
    ("The bidder should have experience of hosting", "Purchase orders and completion certificates against each", True),
    # ... unless its own words ask for finished work
    ("must have successfully executed one ERP project", "Copies of work orders", True),
    ("Experience of three branches in the last three completed financial years", "Copies of work orders", False),
])
def test_when_a_completion_paper_is_needed(text, proof, needed):
    assert completion_needed(text, proof) is needed


class _LLM:
    enabled = True

    def __init__(self, **got):
        self.got = got

    def json_call(self, *a, **k):
        return self.got


@pytest.mark.parametrize("got, state", [
    ({"state": "unfinished_accepted", "words": "is presently engaged"}, "unfinished_accepted"),
    ({"state": "unfinished_accepted", "words": "ongoing works are accepted"}, "not_said"),  # not the condition's words
    ({"state": "finished", "words": "experience of supplying"}, "not_said"),  # says nothing about finished work
    ({"state": "finished", "words": "has supplied"}, "finished"), ({"state": "maybe"}, "not_said"), ({}, "not_said"),
    ({"state": "unfinished_accepted", "words": "is presently engaged by a school"}, "unfinished_accepted")])
def test_the_models_reading_counts_only_with_the_conditions_own_words(got, state):
    from types import SimpleNamespace

    from backend.app.qualify.experience import ask_work_state
    text = "Bidder with experience of supplying desks has supplied or is presently engaged by a school"
    assert ask_work_state(SimpleNamespace(llm=_LLM(**got)), {"id": "X"}, text) == state


def test_an_order_plus_a_certificate_asks_for_both():
    from backend.app.qualify.experience import needs_completion_proof
    assert needs_completion_proof("1. Work Order + Work Completion Certificates from the client OR 2. Work Order + Certificate by CA")
    assert not needs_completion_proof("Work orders / completion certificates")


def test_an_installation_certificate_and_a_panel_letter_are_read_but_prove_no_completed_work():
    assert run(("p", "Installation Certificate", "2023-02-02", "document"))["verdict"] == "Partially Meets"
    assert run(("p", "Empanelment Letter", "2023-02-02", "document"))["verdict"] == "Unable to Verify"


@pytest.mark.parametrize("proof, needed", [
    ("Any one of the followings: 1. Work Order + Work Completion Certificates from the client OR 2. Work Order + Certificate of Completion "
     "(Certified by CA) OR 3. Work Order + Certificates of phase completion", True),
    ("Any one of: (i) purchase order, (ii) completion certificate", False),
    ("Either a) work order with completion certificate or b) agreement and go-live certificate", True),
    ("Either a) work order with completion certificate or b) signed agreement", False),
    ("Work Order OR Completion Certificate", False), ("Work Order or Completion Certificates from the Govt/PSU Clients", False),
    ("LOI and completion certificate OR contract and client certificate", True)])
def test_a_choice_of_proofs_accepts_the_order_only_where_one_choice_is_the_order_alone(proof, needed):
    from backend.app.qualify.experience import needs_completion_proof
    assert needs_completion_proof(proof) is needed


@pytest.mark.parametrize("text, proof, kind", [
    ("experience of completed/ongoing software projects", "Any one of: 1. Work Order + Completion Certificate OR 2. Work Order + Certificate from the client", "build"),
    ("experience of completed/ongoing software projects", "Copies of work orders", "orders"),
    ("experience of software development", "Work order along with completion certificate", "completed"),
    ("experience of software development", "Work order or completion certificate", "build"),
    ("experience of hosting and maintenance", "Work order", "service"), ("should have received two orders for software", "Copies of work orders", "orders")])
def test_the_kind_of_condition_and_a_certificate_the_tender_demands(text, proof, kind):
    from backend.app.qualify.experience import work_kind
    assert work_kind(text, proof) == kind
