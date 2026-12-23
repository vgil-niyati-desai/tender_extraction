"""Classification by mechanism: the subject (who) never chooses the check (what); keyword checks are added to the
category's check, never a silent replacement; 'OEM or authorised partner' lets the bidder's own product satisfy;
a self-declaration accepted proof makes a declaration; every condition of a multi-condition row is checked or shown."""
from __future__ import annotations

import pytest

from backend.app.qualify import checks as C

SUBJECTS = ["The bidder/OEM", "The lead bidder or its OEM", "The SI or OEM", "The service provider",
            "The OEM and/or authorised partner", "The Principal Bidder/OEM or Authorised partner"]


def _types(crit):
    return C.routed_types(crit, C.classify(crit)[0])


# ---------------------------------------------------------------- 1. the subject never chooses the check

@pytest.mark.parametrize("subject", SUBJECTS)
def test_turnover_with_any_subject_stays_turnover(subject):
    crit = {"category": "turnover", "requirement": f"{subject} must have a minimum average annual turnover of Rs. 50 "
            "Crores in the last three financial years."}
    assert _types(crit)[0] == "turnover"
    assert "oem_authorisation" not in _types(crit)


@pytest.mark.parametrize("subject", SUBJECTS)
def test_certification_with_any_subject_stays_certification(subject):
    crit = {"category": "certification", "requirement": f"{subject} should be ISO 27001 and CMMI Level 5 certified.",
            "evidence_required": "Relevant certificate"}
    assert _types(crit) == ["certification"]


@pytest.mark.parametrize("subject", SUBJECTS)
def test_years_of_experience_with_any_subject_stays_experience(subject):
    crit = {"category": "experience_similar_works", "requirement": f"{subject} should have been engaged in providing "
            "core banking software for more than 7 years. Work orders to be submitted.",
            "evidence_required": "Work orders"}
    assert _types(crit) == ["similar_experience"]


@pytest.mark.parametrize("subject", SUBJECTS)
def test_personnel_with_any_subject_stays_personnel(subject):
    crit = {"category": "manpower", "requirement": f"{subject} shall have at least 100 technical staff on its payroll.",
            "evidence_required": "HR certificate with list of employees"}
    assert _types(crit)[0] == "personnel"


def test_subject_is_set_aside_but_a_demanded_authorisation_is_added():
    crit = {"category": "turnover", "requirement": "The bidder must have an annual turnover of Rs. 20 Crores and must "
            "be an authorised partner of the OEM. Manufacturer's Authorisation Form (MAF) to be enclosed."}
    types = _types(crit)
    assert types[0] == "turnover" and "oem_authorisation" in types
    notes = C.classification_notes(crit, types)
    assert notes and "both are checked" in notes[0]


def test_predicate_text_drops_holder_subjects():
    assert C.predicate_text("The OEM and/or its Authorised Partner must have turnover.").strip().startswith("must")
    assert "OEM" not in C.predicate_text("Only individual entities (OEM or authorized partner) are eligible.")
    assert "OEM" in C.predicate_text("The bidder should be an authorised partner of the OEM.")


@pytest.mark.parametrize("req", [
    "The bidder should not be involved in any legal case that may affect the solvency of the firm.",
    "The SI should not face litigation which can affect its solvency or existence.",
    "The service provider shall not be under any proceeding affecting its solvency / existence.",
    "Bidder/OEM must not have any pending case that would affect solvency of the company.",
    "The lead bidder or its OEM should not be involved in litigation affecting solvency.",
])
def test_solvency_word_inside_a_litigation_row_is_not_a_solvency_certificate(req):
    crit = {"category": "conflict_of_interest", "requirement": req}
    assert "solvency" not in _types(crit)
    assert _types(crit) == ["declaration"]


def test_real_solvency_certificate_stays_solvency():
    for req in ["The bidder must submit a solvency certificate of Rs. 2 Crore from a scheduled bank.",
                "Bank solvency of minimum Rs. 50 lakh issued by any nationalised bank.",
                "The bidder should have solvency of Rs. 1 crore."]:
        assert _types({"category": "financial", "requirement": req})[0] == "solvency", req


# ---------------------------------------------------------------- must not change

def test_real_maf_row_stays_oem_authorisation():
    for crit in [
        {"category": "oem_authorization", "requirement": "The bidder has to be the OEM authorized implementation "
         "partner for at least 3 years till 2025-26 and ongoing."},
        {"category": "oem_authorization", "requirement": "Bidder must submit the Manufacturer Authorisation Form (MAF) "
         "from the OEM for all offered hardware.", "evidence_required": "MAF"},
        {"category": "other", "requirement": "Authorisation letter from the OEM for the proposed database.",
         "evidence_required": "OEM authorisation letter"},
        {"category": "oem_authorization", "requirement": "The bidder should be authorized for the supply of SDWAN "
         "devices by the OEM.", "evidence_required": "MAF"},
    ]:
        assert _types(crit) == ["oem_authorisation"], crit["requirement"]


def test_plain_rows_stay_as_they_were():
    assert _types({"category": "turnover", "requirement": "The bidder should have average annual turnover of Rs. 10 "
                   "Crore during the last three financial years."})[0] == "turnover"
    assert _types({"category": "legal_entity", "requirement": "The bidder must be a company registered under the "
                   "Companies Act, 2013.", "evidence_required": "Certificate of Incorporation"}) == ["legal_entity"]
    assert _types({"category": "blacklisting_debarment", "requirement": "The bidder should not be blacklisted.",
                   "evidence_required": "Self-declaration"}) == ["declaration"]
    assert _types({"category": "oem_authorization", "requirement": "The bidder must be the OEM of the proposed "
                   "software."}) == ["product_ownership"]


# ---------------------------------------------------------------- 2. OEM or authorised partner: own product counts

@pytest.mark.parametrize("req", [
    "The bidder should be the OEM or an authorised partner of the OEM for the proposed Core Banking Solution.",
    "Participation is limited to CBS providers with proven implementations, or their authorized partners duly "
    "certified by the OEM.",
    "The bidder should have either their own payment switch or the bidder should be authorized by the switch OEM.",
    "The SI must be an authorised partner of the OEM or the OEM itself. Partner certificate to be enclosed.",
    "Bidder shall be OEM or OEM's authorised reseller of the offered software; MAF required if not the OEM.",
])
def test_oem_or_authorised_partner_lets_the_own_product_satisfy(req):
    crit = {"category": "oem_authorization", "requirement": req}
    assert _types(crit)[0] == "own_or_oem", req


# ---------------------------------------------------------------- 3. self-declaration accepted proof

@pytest.mark.parametrize("subject,cond,ev", [
    ("The bidder/OEM", "should have integration with NPCI in at least 100 banks.", "Self-Declaration"),
    ("The lead bidder or its OEM", "should have a project office in India with 50 experts.", "Undertaking"),
    ("The SI or OEM", "should offer a browser based solution implemented in 3 banks.", "Self declaration on letterhead"),
    ("The service provider", "shall provide 24x7 helpdesk support.", "Undertaking on bidder letterhead"),
    ("The OEM and/or authorised partner", "should have DR drills twice a year.", "Self-certified letter"),
])
def test_self_declaration_proof_makes_a_declaration(subject, cond, ev):
    crit = {"category": "technical_capacity", "requirement": f"{subject} {cond}", "evidence_required": ev}
    assert C.declaration_proof(crit)
    assert C.classify(crit) == (["declaration"], "rule")


@pytest.mark.parametrize("ev", [
    "Copy of the audited Annual Reports and/or CA certificate / Self declaration",
    "Undertaking on letter head and list of on-roll employees",
    "Self-declaration with copies of work orders",
    "Self-attested PAN, GST certificate",
    "Undertaking along with supporting documents",
])
def test_declaration_with_real_documentary_proof_is_not_a_declaration(ev):
    crit = {"category": "turnover", "requirement": "The bidder must have turnover of Rs. 5 Crore.",
            "evidence_required": ev}
    assert not C.declaration_proof(crit)
    assert C.classify(crit)[0][0] == "turnover"


# ---------------------------------------------------------------- 4. every condition is checked or shown

def test_multi_condition_row_shows_each_condition():
    crit = {"category": "jv_consortium", "requirement": "Participation is strictly limited to CBS providers having proven "
            "implementations in the banking sector, or their authorized partners duly certified by the OEM. Only "
            "individual entities (OEM or authorized partner) of Tier-1 CBS solutions are eligible to participate. "
            "Consortium bids, joint ventures, or sub-contracting arrangements will not be permitted."}
    types = _types(crit)
    assert types == ["own_or_oem", "declaration"]
    extra = C.unchecked_parts(crit, types)
    assert len(extra) == 1 and "Tier-1" in extra[0]["unchecked_condition"]
    assert extra[0]["verdict"] == "Unable to Verify" and extra[0]["needs_review"] and extra[0]["formality"]


@pytest.mark.parametrize("subject", ["The bidder/OEM", "The lead bidder or its OEM", "The SI or OEM",
                                     "The service provider", "The OEM and/or authorised partner"])
def test_uncovered_second_condition_is_named(subject):
    crit = {"category": "certification", "requirement": f"{subject} should be ISO 27001 certified. The data centre "
            "must be located in two different seismic zones."}
    extra = C.unchecked_parts(crit, _types(crit))
    assert [p["unchecked_condition"] for p in extra] == ["The data centre must be located in two different seismic "
                                                          "zones."]


def test_covered_conditions_and_notes_add_nothing():
    crit = {"category": "turnover", "requirement": "The bidder must have turnover of Rs. 2 Crores (Rupees two Crores "
            "Only) in each of the last three years. Note - turnover of group companies shall not be considered."}
    assert C.unchecked_parts(crit, _types(crit)) == []
    single = {"category": "certification", "requirement": "The SI or OEM should be CMMI Level 5 certified."}
    assert C.unchecked_parts(single, _types(single)) == []


# ---------------------------------------------------------------- condition holder stays consistent

@pytest.mark.parametrize("req,holder", [
    ("The OEM should have an annual turnover of Rs. 100 Crore.", "OEM"),
    ("The bidder/OEM should have an annual turnover of Rs. 100 Crore.", None),
    ("The bidder or its OEM should have an annual turnover of Rs. 100 Crore.", None),
    ("The OEM and/or authorised partner should have an annual turnover of Rs. 100 Crore.", None),
])
def test_condition_holder_with_mixed_subjects(req, holder):
    crit = {"category": "turnover", "requirement": req}
    assert C.condition_holder(crit) == holder
    assert _types(crit)[0] == "turnover"
