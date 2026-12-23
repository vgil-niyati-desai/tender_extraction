"""A condition that only the software's original developer / owner may bid is a product-ownership condition (a
copyright registration of the product the tender buys), never the company-registration check."""
from __future__ import annotations

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import DNM, MEETS, UTV

from backend.tests.test_qualify_pq_fixes import BID, _pms

COPYRIGHT = [{"id": "cr", "document_type": "Copyright Registration",
              "file_name": "Copyright registration - LEDGERONE Core Banking Solution.pdf"},
             {"id": "cr2", "document_type": "Copyright Registration",
              "file_name": "Copyright registration - Integrated Business Suite.pdf"}]
PAGES = {"cr": {1: "Extracts from the Register of Copyrights\nTitle of the work: LEDGERONE CORE\nBANKING SOLUTION\n"
                   "Class: computer software work"},
         "cr2": {1: "Extracts from the Register of Copyrights\nTitle of the work: INTEGRATED BUSINESS SUITE"}}


def _ctx(tmp_path, tender):
    return Ctx(_pms(tmp_path, COPYRIGHT, PAGES), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, tender)


def test_developer_wording_is_routed_to_product_ownership():
    for req in ("Only Original Software Developer (OSD) shall be eligible to submit the Bid",
                "The bidder should be the IPR owner of the proposed solution.",
                "The bidder must be the product owner of the offered application.",
                "The bidder shall be the developer of the proposed software."):
        crit = {"category": "legal_entity", "title": "Eligibility", "requirement": req}
        assert C.classify(crit)[0] == ["product_ownership"], req


def test_developer_condition_with_no_product_named_uses_the_tenders_product(tmp_path):
    ctx = _ctx(tmp_path, {"title": "Implementation of Core Banking Solution and allied services",
                          "scope_summary": "Implementation and migration of Core Banking Solution (CBS)."})
    crit = {"id": "A", "requirement": "Only Original Software Developer (OSD) shall be eligible to submit the Bid"}
    got = C.check_product_ownership(ctx, crit, EvidenceBag("A"))
    assert len(got) == 1 and got[0]["verdict"] == MEETS and "LEDGERONE" in got[0]["explanation"]


def test_developer_condition_without_a_matching_registration_is_not_refuted(tmp_path):
    ctx = _ctx(tmp_path, {"title": "Supply of a hospital information system"})
    crit = {"id": "A", "requirement": "Only Original Software Developer (OSD) shall be eligible to submit the Bid"}
    got = C.check_product_ownership(ctx, crit, EvidenceBag("A"))
    assert got[0]["verdict"] == UTV and got[0]["verdict"] != DNM


def test_must_not_change_company_registration_and_officer_wording():
    # a company-registration row stays with the entity check
    reg = {"category": "legal_entity", "requirement": "The bidder shall be a company registered under the Companies "
           "Act, 2013."}
    assert C.classify(reg)[0] == ["legal_entity"]
    # 'OSD' as an officer (Officer on Special Duty) is no ownership condition
    officer = {"category": "legal_entity", "requirement": "The bid shall be addressed to the OSD (IT) and the bidder "
               "shall be a company registered under the Companies Act."}
    assert C.classify(officer)[0] == ["legal_entity"]
    # the developer named only as who must hold another condition: that condition's check alone
    holder = {"category": "certification", "title": "OSD Certifications (ISO/CMMI)", "requirement": "The Original "
              "Software Developer [OSD] should have an ISO9001, ISO27001 & CMMI level 3 and above Certification."}
    assert C.classify(holder)[0] == ["certification"]


def test_must_not_change_a_named_product_is_still_matched_by_its_own_words(tmp_path):
    ctx = _ctx(tmp_path, {"title": "Implementation of Core Banking Solution"})
    crit = {"id": "A", "requirement": "The bidder must be the OEM of Integrated Business Suite."}
    got = C.check_product_ownership(ctx, crit, EvidenceBag("A"))
    assert got[0]["verdict"] == MEETS and "Integrated Business Suite" in got[0]["explanation"]
