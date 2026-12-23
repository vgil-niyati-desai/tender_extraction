"""A duty to supply information about the bidder's clients (contact details, references, names, addresses and phone
numbers) is a document the bidder attaches, not an experience condition: a declaration (Unable to Verify, basis
declaration) with the action to attach the client list. A real experience row that merely asks for client
certificates or client contacts as its proof stays an experience row."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import UTV

BID = date(2026, 12, 2)


def _crit(req, cat="experience_similar_works", ev="", title="Client references"):
    return {"id": "R1", "title": title, "category": cat, "requirement": req, "evidence_required": ev}


def _types(crit):
    return C.routed_types(crit, C.classify(crit)[0])


# ---------------------------------------------------------------- the duty to supply client information

@pytest.mark.parametrize("req", [
    "The tenderer shall furnish contact details of its clients so that the completed assignments can be verified.",
    "Bidder should share client contact information for the purpose of reference checks.",
    "The agency must give names, full addresses and telephone numbers of the clients for whom such systems were "
    "delivered.",
    "Provide a list of customers along with their contact persons and phone numbers.",
    "The bidder shall submit three customer references with contact numbers.",
    "Bidders are required to furnish client contacts to enable verification of the work done.",
])
def test_a_duty_to_supply_client_information_is_a_declaration(req):
    crit = _crit(req)
    assert C.information_duty(crit)
    assert _types(crit) == ["declaration"]


def test_the_information_duty_is_judged_on_the_requirement_not_the_category():
    for cat in ("experience_similar_works", "technical_capacity", "other", ""):
        assert _types(_crit("The bidder shall provide client contact details for verification.", cat=cat)) == \
            ["declaration"]


def test_check_declaration_names_the_information_and_the_action():
    class _PMS:
        def get(self, cmd, **kw):
            return {"results": []}

    ctx = Ctx(_PMS(), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    crit = _crit("The tenderer shall furnish contact details of its clients for verification of past assignments.")
    parts, _ = C.check_declaration(ctx, crit, None)
    p = parts[0]
    assert p["verdict"] == UTV and "not an experience condition" in p["explanation"]
    assert p["actions"] == ["attach the client list with contacts (client names, addresses, phone numbers)"]


def test_the_row_runs_as_a_declaration_through_the_pipeline():
    from backend.app.qualify import pipeline

    class _PMS:
        def get(self, cmd, **kw):
            return {"results": []}

    ctx = Ctx(_PMS(), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    out = pipeline.evaluate(ctx, _crit("Bidder should share client contact information for reference checks.",
                                       ev="Client contact details"))
    assert out["verdict"] == UTV and out["basis"] == "declaration"
    assert out["actions"] == ["attach the client list with contacts (client names, addresses, phone numbers)"]
    assert out["evidence"] == []


# ---------------------------------------------------------------- must not change: real experience rows

@pytest.mark.parametrize("req,ev", [
    ("The bidder must have successfully deployed a similar student information system at no fewer than four state "
     "universities.", "Work orders / completion certificates, client contact details"),
    ("The bidder should have completed two similar projects in the last five years. A certificate from the client "
     "with the client's contact details is to be submitted.", ""),
    ("The agency must have executed at least one e-governance project and shall provide contact details of the "
     "clients.", ""),
    ("The bidder has implemented the solution at three banks. Provide client references for verification.",
     "Client references"),
    ("Experience of at least 5 years in hospital software. Furnish client contact details for each project.", ""),
])
def test_experience_rows_that_ask_for_client_proof_stay_experience(req, ev):
    crit = _crit(req, ev=ev)
    assert not C.information_duty(crit)
    assert _types(crit)[0] == "similar_experience"


@pytest.mark.parametrize("cat,req,want", [
    ("tax_registration", "The bidder shall submit a copy of the GST registration certificate for reference.",
     "tax_registration"),
    ("experience_similar_works", "Copies of work orders from clients along with contact details to be enclosed.",
     "similar_experience"),
    ("legal_entity", "The bidder must be a company registered in India. Provide the name of the client and the "
     "contract value for each project.", "legal_entity"),
])
def test_rows_without_a_client_information_duty_keep_their_check(cat, req, want):
    crit = _crit(req, cat=cat)
    assert not C.information_duty(crit)
    assert _types(crit)[0] == want


def test_an_ordinary_declaration_keeps_the_affidavit_action():
    from backend.app.qualify import pipeline

    class _PMS:
        def get(self, cmd, **kw):
            return {"results": []}

    ctx = Ctx(_PMS(), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    out = pipeline.evaluate(ctx, _crit("The bidder shall not be blacklisted by any government department.",
                                       cat="blacklisting_debarment", title="Blacklisting"))
    assert out["basis"] == "declaration" and out["actions"] == ["bidder self-declaration/affidavit required"]


def test_a_particulars_form_stays_a_form():
    crit = _crit("Name of the firm, registered address, phone number, e-mail address and contact person of the "
                 "bidder.", cat="other", title="Bidder particulars")
    assert _types(crit) == ["declaration"] and not C.information_duty(crit)
