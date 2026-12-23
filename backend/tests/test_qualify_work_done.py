"""An order or contract shows the award: work asked as DONE is proven only by a completion paper; and a project never borrows the
date of the client's other contract."""
from datetime import date

import pytest

from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.experience import asks_work_done, assess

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


@pytest.mark.parametrize("text, done", [
    ("The bidder should have implemented a control centre", True), ("must have successfully executed one ERP project", True),
    ("Experience of successful completion of two works", True), ("The bidder should have received at least two orders for software", False),
    ("should have executed or be executing on-going works", False), ("The bidder should have experience of hosting for a government body", True), ("Bidder must show expertise in web portals", True),
    ("Bidder should have experience, with two orders received or on-going", False), ("Copies of two agreements", False),
])
def test_which_conditions_ask_for_work_done(text, done):
    assert asks_work_done(text) is done


def test_an_order_plus_a_certificate_asks_for_both():
    from backend.app.qualify.experience import needs_completion_proof
    assert needs_completion_proof("1. Work Order + Work Completion Certificates from the client OR 2. Work Order + Certificate by CA")
    assert not needs_completion_proof("Work orders / completion certificates")
