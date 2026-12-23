"""'Vendor's authorisation letter, if applicable': not due when the bidder owns a product of the kind asked, shown by its
copyright registration AND a client's document that gives the product that kind. The product's name alone never decides."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pipeline import evaluate
from backend.app.qualify.policy import MEETS, UTV

from backend.tests.test_qualify_pq_fixes import _pms

REG = ("Extract from the Register of Copyrights\n3. Nature of the applicant's interest : OWNER\n4. Class and description of the "
       "work : COMPUTER SOFTWARE WORK\n5.\nTitle of the work\n:\n'ZEN - ENTERPRISE DESK SUITE'\n6. Language of the work : JAVA")
TENDER = {"title": "Supply and implementation of an HRMS for the Board", "scope_summary": "HRMS software with 3 years support"}


def _ctx(tmp_path, order="Supply of ZEN - HRMS software for our offices", doc_type="Work Order", tender=TENDER):
    docs = [{"id": "c", "document_type": "Copyright Registration", "file_name": "Copyright - ZEN.pdf"}]
    pms = _pms(tmp_path, docs, {"c": {1: REG}, "o": {1: f"To Example Ltd\nSubject: {order}\nAmount Rs 10 lakh"}})
    real = pms.get
    projects = [{"id": "p", "title": "HRMS for a trust", "client": "A Trust",
                 "documents": [{"id": "o", "document_type": doc_type, "file_name": "Order HRMS.pdf"}]}]
    pms.get = lambda cmd, **a: {"projects": projects} if cmd == "projects" else real(cmd, **a)
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), date(2026, 5, 1), tender)


def _row(text):
    return {"id": "A", "title": "Vendor letter", "category": "oem_authorization", "requirement": text,
            "evidence_required": "Authorisation letter"}


@pytest.mark.parametrize("text", [
    "The bidder should be the authorised service provider of the HRMS product vendor. The HRMS vendor's authorisation letter "
    "shall be attached, if applicable.",
    "Manufacturer's authorisation for the HRMS software is to be enclosed where applicable.",
    "In case of a third party HRMS, the OEM authorisation letter must be submitted.",
])
def test_no_letter_is_due_for_the_bidders_own_product(tmp_path, text):
    r = evaluate(_ctx(tmp_path), _row(text))
    assert r["verdict"] == MEETS, r["explanation"]
    assert len({e["document_type"] for e in r["evidence"]}) == 2 and r["needs_review"] and r["actions"]


@pytest.mark.parametrize("kw", [
    {"order": "Supply of ZEN - payroll software for our offices"},               # a client gives it another kind
    {"doc_type": "Technical Proposal"},                                           # the bidder's own claim
    {"tender": {"title": "Supply of an e-Library", "scope_summary": "e-Library"}},  # the tender buys something else
])
def test_must_not_assume_the_product_is_of_the_kind_asked(tmp_path, kw):
    r = evaluate(_ctx(tmp_path, **kw), _row("HRMS vendor's authorisation letter to be provided, if applicable."))
    assert (r["verdict"], r["basis"]) == (UTV, "declaration")


def test_must_not_waive_a_letter_the_tender_always_asks_for():
    crit = _row("The bidder must be an authorised partner of the HRMS OEM. OEM authorisation letter is mandatory.")
    assert C.classify(crit)[0] == ["oem_authorisation"]
