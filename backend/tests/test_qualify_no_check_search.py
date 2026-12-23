"""A row no check type covers is no longer left with 'PMS was not searched': PMS text is searched for the row's
subject (at most two searches). A client order / agreement of the bidder that shows the subject gives at most
Partially Meets with a review flag, never Meets; nothing found is Unable to Verify naming the searches. A row that
reads as a formality (own resources save permitted sub-contracting, a compliance statement) stays a declaration."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import PMSError
from backend.app.qualify.policy import MEETS, PARTIAL, UTV

BID = date(2026, 12, 2)

SUPPORT_PAGE = ("3. Scope of services. The vendor shall maintain the loan management software and keep it functional "
                "round the clock. Helpdesk support shall be available 24 x 7 through phone and e-mail for all branches "
                "of the society. 4. Payment terms.")


class _PMS:
    """search -> the given results; doc -> the given pages; library -> nothing; records every call."""

    def __init__(self, results=None, pages=None, fail_search=False):
        self.results, self.pages, self.fail_search, self.calls = results or {}, pages or {}, fail_search, []

    def get(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd == "search":
            if self.fail_search:
                raise PMSError(f"offline: no cached PMS response for search {kw}")
            for key, res in self.results.items():
                if key.lower() in kw["q"].lower():
                    return {"results": res}
            return {"results": []}
        if cmd == "doc":
            doc_id = kw["id"]
            return {"document": {"file_name": f"{doc_id}.pdf", "document_type": "Work Order"},
                    "pages": {"2": self.pages.get(doc_id, "")}}
        return {"results": []}


def _hit(doc_id, doc_type, snippet, page=2):
    return {"id": doc_id, "file_name": f"{doc_id}.pdf", "document_type": doc_type, "client": "A Credit Society",
            "project_id": "p1", "matches": [{"page": page, "text": snippet}]}


def _ctx(pms):
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})


def _crit(req, title="Support", cat="technical_capacity"):
    return {"id": "R9", "title": title, "category": cat, "requirement": req, "evidence_required": ""}


ROUND_THE_CLOCK = _crit("The tenderer should be able to offer 24/7 helpdesk support to the users during the contract.",
                        title="Round-the-clock helpdesk")


# ---------------------------------------------------------------- the subject that is searched

@pytest.mark.parametrize("req,phrase", [
    ("The tenderer should be able to offer 24/7 helpdesk support to the users during the contract.",
     ["24x7", "helpdesk", "support"]),
    ("Ability to give on-site and ongoing maintenance support.", ["on-site", "ongoing", "maintenance", "support"]),
    ("The applicant / JV partner must run its own managed network operations centre along with a DR site.",
     ["managed", "network", "operations", "centre"]),
    ("The bidder should have either an own payment switch or be authorised by a switch provider.",
     ["payment", "switch"]),
])
def test_the_subject_is_the_object_of_the_condition(req, phrase):
    assert C.no_check_subject(_crit(req))["phrase"] == phrase


def test_a_vendor_named_after_of_is_a_second_search_and_must_be_on_the_page():
    got = C.no_check_subject(_crit("Bidder / JV partner should be a certified reseller/service partner (SP) Of "
                                   "Oracle/NetSuite."))
    assert got["phrase"] == ["certified", "reseller"] and got["names"] == ["Oracle", "NetSuite"]
    assert got["queries"] == ["certified reseller", "Oracle NetSuite"]


def test_a_round_the_clock_subject_is_also_searched_as_written_in_documents():
    assert C.no_check_subject(ROUND_THE_CLOCK)["queries"] == ["24x7 helpdesk support", "24 x 7 helpdesk support"]


def test_one_plain_word_is_not_searched():
    pms = _PMS()
    parts, basis, _ = C.no_check_parts(_ctx(pms), _crit("Possess the necessary professional, technical and "
                                                        "managerial resources."), EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV and "no subject words could be read" in parts[0]["explanation"]
    assert not [c for c in pms.calls if c[0] == "search"]


# ---------------------------------------------------------------- found in a client order: at most Partially Meets

def test_a_client_order_that_shows_the_subject_gives_partially_meets_with_review():
    pms = _PMS({"24 x 7": [_hit("WO-17", "Work Order", "Helpdesk support shall be available 24 x 7 through phone")]},
               {"WO-17": SUPPORT_PAGE})
    bag = EvidenceBag("R9")
    parts, basis, trace = C.no_check_parts(_ctx(pms), ROUND_THE_CLOCK, bag)
    p = parts[0]
    assert p["verdict"] == PARTIAL and basis is None
    assert p["needs_review"] == ["condition has no automatic check; found in WO-17.pdf"]
    assert p.get("unchecked_condition")
    ev = bag.items[0]
    assert ev["quote_verified"] and "24 x 7" in ev["quote"] and ev["page"] == 2 and ev["quote"] in SUPPORT_PAGE
    assert trace["no_check_search"]["hits"][0]["pms_doc_id"] == "WO-17"
    assert len([c for c in pms.calls if c[0] == "search"]) <= 2


def test_the_row_never_reads_meets_through_the_pipeline():
    from backend.app.qualify import pipeline

    pms = _PMS({"24 x 7": [_hit("WO-17", "Work Order", "Helpdesk support shall be available 24 x 7 through phone")]},
               {"WO-17": SUPPORT_PAGE})
    out = pipeline.evaluate(_ctx(pms), ROUND_THE_CLOCK)
    assert out["check_types"] == ["other"] and out["verdict"] == PARTIAL and out["verdict"] != MEETS
    assert out["needs_review"] and out["evidence"]
    assert out["trace"]["retrieval"]["no_check_search"]["queries"]


def test_a_negated_mention_is_not_the_subject():
    page = "The price does not include the disaster recovery site or 24x7 helpdesk support of any kind."
    pms = _PMS({"24x7": [_hit("AG-3", "Agreement", page)]}, {"AG-3": page})
    parts, _, _ = C.no_check_parts(_ctx(pms), ROUND_THE_CLOCK, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV and "with no result" in parts[0]["explanation"]


def test_a_mention_outside_client_orders_is_noted_not_used():
    snippet = "We provide 24x7 helpdesk support to all our customers."
    pms = _PMS({"24x7": [_hit("CP-1", "Company Profile", snippet)]}, {"CP-1": snippet})
    parts, _, _ = C.no_check_parts(_ctx(pms), ROUND_THE_CLOCK, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV
    assert any("not a client's order or agreement" in n for n in parts[0]["notes"])


def test_tender_documents_in_the_search_are_skipped():
    hit = {**_hit("RFP-1", "Tender Document", "24x7 helpdesk support shall be provided"), "category": "Tender",
           "tender_id": "t1"}
    pms = _PMS({"24x7": [hit]}, {"RFP-1": "24x7 helpdesk support shall be provided"})
    parts, _, _ = C.no_check_parts(_ctx(pms), ROUND_THE_CLOCK, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV


def test_a_named_vendor_absent_from_the_page_gives_no_partial():
    page = "The agency is the certified reseller for the accounting software at all district offices."
    pms = _PMS({"certified reseller": [_hit("WO-5", "Work Order", page)]}, {"WO-5": page})
    crit = _crit("Bidder / JV partner should be a certified reseller/service partner (SP) Of Oracle/NetSuite.")
    parts, _, _ = C.no_check_parts(_ctx(pms), crit, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV


def test_a_product_specification_found_in_a_past_order_stays_unable_to_verify():
    page = "Supply of thin clients: the proposed terminal shall have 8 GB RAM and a quad-core processor."
    pms = _PMS({"GB RAM": [_hit("PO-2", "Purchase Order", page)]}, {"PO-2": page})
    crit = _crit("The proposed terminal should have 8 GB RAM.", cat="spec_compliance")
    parts, _, _ = C.no_check_parts(_ctx(pms), crit, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV and "specification of the offered product" in parts[0]["explanation"]


# ---------------------------------------------------------------- nothing found / search not available

def test_nothing_found_names_the_searches():
    pms = _PMS()
    parts, basis, _ = C.no_check_parts(_ctx(pms), ROUND_THE_CLOCK, EvidenceBag("R9"))
    p = parts[0]
    assert p["verdict"] == UTV and basis is None
    assert "not checked automatically; PMS searched for '24x7 helpdesk support', '24 x 7 helpdesk support' with " \
           "no result" in p["explanation"]
    assert "PMS was not searched" not in p["explanation"]
    assert p["needs_review"] == ["condition not checked automatically"]


def test_a_search_that_cannot_be_made_is_said():
    parts, _, trace = C.no_check_parts(_ctx(_PMS(fail_search=True)), ROUND_THE_CLOCK, EvidenceBag("R9"))
    assert parts[0]["verdict"] == UTV and "could not be made" in parts[0]["explanation"]
    assert len(trace["no_check_search"]["unavailable"]) == 2


# ---------------------------------------------------------------- formalities stay declarations

@pytest.mark.parametrize("req", [
    "The Contractor shall be able to perform the whole of the services with its own staff, except to the extent "
    "sub-contracting is allowed under the contract.",
    "Tenderers shall confirm compliance against each item of the technical schedule at Form T-3.",
])
def test_a_formality_without_a_check_is_a_declaration(req):
    pms = _PMS()
    parts, basis, _ = C.no_check_parts(_ctx(pms), _crit(req, title="Own staff"), EvidenceBag("R9"))
    assert basis == "declaration" and parts[0]["check_type"] == "declaration"
    assert not [c for c in pms.calls if c[0] == "search"]


def test_a_consortium_holder_does_not_make_a_declaration():
    pms = _PMS()
    crit = _crit("The bidder / consortium partner should run at least two certified data centres in different "
                 "seismic zones.")
    parts, basis, _ = C.no_check_parts(_ctx(pms), crit, EvidenceBag("R9"))
    assert basis is None and [c for c in pms.calls if c[0] == "search"]


def test_a_grade_named_by_the_row_must_be_on_the_page():
    crit = _crit("The bidder should have at least 3 different Tier 3 Rated Data Centres in India.")
    wide = "Networking for all branches, Head Office, Data Centre and Disaster Recovery Centre, 3 sites."
    pms = _PMS({"Tier": [_hit("AG-1", "Agreement", wide)]}, {"AG-1": wide})
    assert C.no_check_parts(_ctx(pms), crit, EvidenceBag("R9"))[0][0]["verdict"] == UTV
    good = "The bank's systems run from three Tier-III rated Data Centres of the vendor."
    pms = _PMS({"Tier": [_hit("AG-2", "Agreement", good)]}, {"AG-2": good})
    assert C.no_check_parts(_ctx(pms), crit, EvidenceBag("R9"))[0][0]["verdict"] == PARTIAL
    assert not C._distinctive("3") and C._distinctive("27001") and C._distinctive("24x7")
