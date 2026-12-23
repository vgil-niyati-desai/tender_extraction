"""No Meets on a part whose condition the row does not state, or whose stated condition has no evidence of its own:
the entity check on rows that name no entity kind, a consortium members' power of attorney, staff at a named place.
"""
from __future__ import annotations

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.policy import MEETS, UTV
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx

NO_ENTITY_CONDITION = [
    "The criteria relating to Legal Entity, Years of Operation and Statutory Compliance shall be met by each member "
    "of the Consortium individually.",
    "A Single Entity shall meet, on its own, all the Eligibility Criteria specified in this Section.",
    "As an exception to the foregoing clauses: firms and individuals of a country may be ineligible if so indicated "
    "in the Bid Data Sheet; state-owned enterprises may be eligible only if they are legally and financially "
    "autonomous; government officials are not eligible to be included as members of the team.",
    "In case of a JV, each partner shall individually satisfy the legal entity and blacklisting criteria.",
    "The Lead Bidder shall meet the eligibility criteria of entity status, turnover and experience on its own.",
]
ENTITY_CONDITION = [
    "The bidder should be a company registered under the Companies Act, 1956 / 2013.",
    "Bidder must be incorporated in India.",
    "The bidder should be a legal entity in India.",
    "Bidder shall be registered in India.",
    "The bidder should be a Public Limited Company or Private Limited Company.",
]


@pytest.mark.parametrize("req", NO_ENTITY_CONDITION)
def test_entity_check_gives_no_meets_on_a_row_that_states_no_entity_condition(tmp_path, req):
    p = C.check_legal_entity(_ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES), {"id": "A", "requirement": req},
                             EvidenceBag("A"))
    assert p["verdict"] == UTV and p.get("no_entity_condition") and "no entity type" in p["explanation"]


@pytest.mark.parametrize("req", ENTITY_CONDITION)
def test_a_real_entity_row_still_meets(tmp_path, req):
    p = C.check_legal_entity(_ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES), {"id": "A", "requirement": req},
                             EvidenceBag("A"))
    assert p["verdict"] == MEETS


BR_DOCS = IDENTITY_DOCS + [{"id": "br", "document_type": "Board Resolution", "file_name": "Board resolution.pdf"}]
BR_PAGES = {**IDENTITY_PAGES, "br": {1: "RESOLVED THAT Mr. A, Director, be and is hereby authorised to sign tender "
                                        "documents"}}


@pytest.mark.parametrize("req", [
    "The Consortium shall nominate one member as the Lead Member through a Power of Attorney executed by all members.",
    "Power of Attorney in favour of the Lead Partner executed by each JV partner.",
    "In case of a joint venture, a Power of Attorney from the other members authorising the lead member.",
    "The members of the Consortium shall submit a Power of Attorney nominating the Prime Bidder.",
])
def test_a_consortium_members_power_of_attorney_is_never_met_by_the_bidders_board_resolution(tmp_path, req):
    p = C.check_authorisation_document(_ctx(tmp_path, BR_DOCS, BR_PAGES), {"id": "A", "requirement": req},
                                       EvidenceBag("A"))[0]
    assert p["verdict"] == UTV and "single bidder" in p["explanation"]


@pytest.mark.parametrize("req", [
    "Power of Attorney / Board Resolution in favour of the authorised signatory of the bidder.",
    "In case of consortium, the Lead Member shall submit a Power of Attorney authorising its signatory to sign the bid.",
])
def test_the_bidders_own_signatory_authorisation_still_meets(tmp_path, req):
    p = C.check_authorisation_document(_ctx(tmp_path, BR_DOCS, BR_PAGES), {"id": "A", "requirement": req},
                                       EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS


ECR = [{"id": "apr", "document_type": "PF Return (ECR)", "issue_date": "2026-05-06",
        "file_name": "EPF ECR return, wage month Apr 2026 (103 members).pdf"}]


@pytest.mark.parametrize("req,place", [
    ("Bidder should have minimum 100 fulltime employees working on Software Development & IT services at their "
     "office in Noida & Delhi NCR/ Delhi.", "Noida & Delhi NCR/ Delhi"),
    ("The bidder must have at least 100 technical staff based at Bhubaneswar.", "Bhubaneswar"),
    ("Minimum 100 employees on payroll at its development centre in Pune.", "Pune"),
    ("The agency should have not less than 100 technical staff stationed in Guwahati.", "Guwahati"),
    ("At least 100 employees working from the bidder's office located in Kolkata as on the bid date.", "Kolkata"),
])
def test_a_headcount_at_a_named_place_has_a_location_part(tmp_path, req, place):
    parts = C.check_personnel(_ctx(tmp_path, ECR, {}), {"id": "A", "requirement": req}, EvidenceBag("A"))
    assert parts and all(p["verdict"] == UTV and p["place"] == place for p in parts)
    assert any(f"staff at {place}" in p["explanation"] for p in parts)


@pytest.mark.parametrize("req", [
    "The bidder should have at least 100 employees on payroll.",
    "Minimum 100 employees based in India on its payroll.",
    "Bidder should have minimum 100 fulltime employees working on Software Development & IT services.",
])
def test_a_plain_headcount_stays_meets(tmp_path, req):
    parts = C.check_personnel(_ctx(tmp_path, ECR, {}), {"id": "A", "requirement": req}, EvidenceBag("A"))
    assert [p["verdict"] for p in parts] == [MEETS]
