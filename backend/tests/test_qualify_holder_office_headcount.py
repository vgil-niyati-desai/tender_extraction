"""Who holds a condition, an office at a named place, and headcount wording: each mechanism is tested on reworded
requirements (normal Indian tender phrasing) and on wordings it must NOT change."""
from __future__ import annotations

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import EvidenceBag
from backend.app.qualify.policy import DNM, MEETS, PARTIAL, UTV
from backend.tests.test_qualify_pq_fixes import IDENTITY_DOCS, IDENTITY_PAGES, _ctx


# ---------------------------------------------------------------- the bidder as one of the allowed holders

_CSP_SECTION = ("Pre-qualification criteria for Cloud Service Provider\nSr No Basic Requirement Eligibility Criteria\n"
                "1 Legal Entity The bidder / consortium partner should be a registered company.\n"
                "4 Certification A valid copy of ISO 27001 and ISO 20000-1 certificates.")


@pytest.mark.parametrize("crit", [
    {"title": "Turnover", "applies_to_bidder_type": ["CSP"],
     "requirement": "A bidder / consortium partner should have an average annual turnover of Rs 80 crore."},
    {"title": "Security Operations Centre", "applies_to_bidder_type": ["CSP"],
     "requirement": "The Bidder/CSP should have set up a SOC for a Government client in India."},
    {"title": "GST", "applies_to_bidder_type": ["cloud_service_provider"],
     "requirement": "The tenderer or its cloud service provider must hold a valid GST registration and PAN."},
    {"title": "Net worth", "applies_to_bidder_type": ["OEM"],
     "requirement": "The OEM or the bidder shall have a positive net worth in each of the last 3 years."},
    {"title": "Data centre certificates", "applies_to_bidder_type": ["CSP"], "clause_text": _CSP_SECTION,
     "requirement": "Certification; a valid copy of ISO 27001 and ISO/IEC 20000-1 certificates."},
])
def test_bidder_named_among_the_holders_is_its_own_condition(crit):
    assert C.bidder_is_allowed_holder(crit)
    assert C.condition_holder(crit) is None


@pytest.mark.parametrize("crit, holder", [
    # the condition is placed solely on the other company: stays a third party's
    ({"title": "Turnover", "applies_to_bidder_type": ["CSP"],
      "requirement": "Offering IaaS in India for more than 5 years with average cloud turnover of Rs 400 crore."},
     "CSP"),
    ({"title": "Quality", "requirement": "The OEM should have ISO 9001 and ISO 27001 certificates."}, "OEM"),
    # the section names the bidder beside the CSP, but this row's own subject is the OEM alone
    ({"title": "Quality", "clause_text": _CSP_SECTION,
      "requirement": "The OEM should have a support centre in India."}, "OEM"),
    # 'Bidder and CSP' (both sign) is not a choice of holder
    ({"title": "SLA", "applies_to_bidder_type": ["csp"],
      "clause_text": "CSP criteria\nPQ 4 Uptime of 99.5%. Undertaking from Bidder and CSP",
      "requirement": "Uptime of 99.5% for a single VM."}, "CSP"),
])
def test_condition_solely_on_another_company_stays_third_party(crit, holder):
    assert C.condition_holder(crit) == holder


def test_own_turnover_shortfall_can_be_does_not_meet_when_bidder_may_hold_it():
    crit = {"applies_to_bidder_type": ["CSP"],
            "requirement": "The bidder / consortium partner should have an average turnover of Rs 100 crore."}
    dnm = C.part("Turnover", "turnover", DNM, "average Rs 54 crore < Rs 100 crore", ["E1"], noncompliance=["E1"])
    holder = C.condition_holder(crit)
    parts = C.third_party_parts(crit, [dnm], holder) if holder else [dnm]
    assert parts[0]["verdict"] == DNM
    sole = {"applies_to_bidder_type": ["CSP"], "requirement": "Average cloud turnover of Rs 100 crore."}
    dnm2 = C.part("Turnover", "turnover", DNM, "average Rs 54 crore < Rs 100 crore", ["E1"], noncompliance=["E1"])
    assert C.third_party_parts(sole, [dnm2], C.condition_holder(sole))[0]["verdict"] == UTV


# ---------------------------------------------------------------- an office at a named place

_SHOP_NAGPUR = {"id": "se", "document_type": "Shop and Establishment Registration", "file_name": "Shop and Establishment "
                "intimation receipt.pdf", "issuing_organisation": "Nagpur Municipal Corporation"}
_LEASE_PUNE = {"id": "ls", "document_type": "Lease Agreement", "file_name": "Office lease deed.pdf"}


@pytest.mark.parametrize("req", [
    "The bidder must have an office in Mumbai/ Mumbai Suburban district. Address proof: Shop & Establishment licence.",
    "Bidder should have a functional office at Mumbai. Shop and Establishment certificate to be submitted.",
    "The agency shall have its local office within Greater Mumbai; copy of Shop & Establishment registration.",
])
def test_proof_with_another_citys_address_proves_nothing(tmp_path, req):
    ctx = _ctx(tmp_path, [_SHOP_NAGPUR], {"se": {1: "Form G intimation receipt. Place: Nagpur. 9 workers."}})
    parts = C.presence_proof_parts(ctx, {"requirement": req}, EvidenceBag("A"))
    assert parts and all(p["verdict"] == UTV for p in parts)
    assert "Mumbai" in parts[0]["explanation"] and "Nagpur" in parts[0]["explanation"]


def test_receipt_that_says_it_is_no_proof_of_business_place_proves_nothing(tmp_path):
    shop = {**_SHOP_NAGPUR, "issuing_organisation": "Municipal Corporation of Greater Mumbai"}
    ctx = _ctx(tmp_path, [shop], {"se": {1: "Intimation receipt, Mumbai. This receipt is not a proof of place of "
                                            "business."}})
    req = "The bidder must have an office in Mumbai. Shop & Establishment licence to be submitted."
    p = C.presence_proof_parts(ctx, {"requirement": req}, EvidenceBag("A"))[0]
    assert p["verdict"] == UTV and "not proof of a place of business" in p["explanation"]


def test_proof_at_the_asked_place_and_rows_with_no_place_keep_their_reading(tmp_path):
    ctx = _ctx(tmp_path, [_LEASE_PUNE], {"ls": {1: "Lease deed for office premises at Baner, Pune 411045."}})
    at = {"requirement": "The bidder should have an office in Pune. Lease agreement to be enclosed."}
    assert C.presence_proof_parts(ctx, at, EvidenceBag("A"))[0]["verdict"] == PARTIAL
    india = {"requirement": "The bidder should have an office in India. Lease agreement to be enclosed."}
    assert C.presence_proof_parts(ctx, india, EvidenceBag("B"))[0]["verdict"] == PARTIAL
    plain = {"requirement": "Copy of the lease agreement of the support office to be submitted."}
    assert C.presence_proof_parts(ctx, plain, EvidenceBag("C"))[0]["verdict"] == PARTIAL


@pytest.mark.parametrize("req", [
    "The bidder must have an office in Mumbai. Those bidders who do not have an existing office in Mumbai shall "
    "establish one within one month of the work order.",
    "Bidder should have an office at Pune. Self-certified undertaking on company letterhead, signed by the authorised "
    "signatory, confirming that the bidder will establish an office in Pune within 30 days of award.",
])
def test_office_at_a_named_city_offers_the_undertaking_the_tender_accepts(tmp_path, req):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    p = C.check_local_presence(ctx, {"requirement": req}, EvidenceBag("A"))
    assert p["verdict"] == UTV and p.get("formality") and p["actions"]
    assert "undertaking" in p["actions"][0]


def test_office_at_a_city_with_no_undertaking_is_not_a_formality(tmp_path):
    ctx = _ctx(tmp_path, IDENTITY_DOCS, IDENTITY_PAGES)
    p = C.check_local_presence(ctx, {"requirement": "The bidder must have an office in Bhopal."}, EvidenceBag("A"))
    assert p["verdict"] == UTV and not p.get("formality") and "Bhopal" in p["explanation"]


# ---------------------------------------------------------------- headcount wording

@pytest.mark.parametrize("req, n", [
    ("The bidder should have at least 50 technically qualified employees on bidder's payroll as on the bid date.", 50),
    ("The agency must have a team of 50-100 experts in e-governance applications.", 50),
    ("The bidder / consortium partner must have the strength of at least 200 IT Professionals on their payroll.", 200),
    ("Minimum 120 full-time qualified software professionals as on 31.03.2025.", 120),
    ("The firm shall have not less than 75 people on the firm's payroll.", 75),
])
def test_a_number_of_staff_is_a_headcount(req, n):
    mode, counts = C.personnel_mode({"requirement": req})
    assert mode == "headcount" and counts[0] == n


def test_generic_total_beside_named_specialists_is_a_headcount_plus_roles():
    crit = {"requirement": "At least 200 IT Professionals on payroll; at least 10 of them with 5 years in cloud.",
            "personnel": [{"role": "IT Professionals", "count": 200},
                          {"role": "Senior Cloud Professionals", "count": 10, "experience_years": 5}]}
    assert C.personnel_mode(crit)[0] == "mixed"


@pytest.mark.parametrize("crit, mode", [
    ({"requirement": "The bidder shall deploy 1 Project Manager and 2 Java Developers.",
      "personnel": [{"role": "Project Manager", "count": 1}, {"role": "Java Developer", "count": 2}]}, "roles"),
    ({"requirement": "The bidder must have at least 5 certified network engineers.",
      "personnel": [{"role": "Network Engineer", "count": 5}]}, "roles"),
    ({"requirement": "The bidder must have experience of 5 projects with 100 users each."}, "none"),
])
def test_named_roles_and_non_staff_numbers_are_not_a_headcount(crit, mode):
    assert C.personnel_mode(crit)[0] == mode


def test_headcount_row_is_counted_on_the_register_not_searched_as_a_job_title(tmp_path):
    ctx = _ctx(tmp_path, [], {})
    crit = {"requirement": "The bidder should have at least 50 technically qualified employees on bidder's payroll."}
    parts = C.check_personnel(ctx, crit, EvidenceBag("A"))
    assert parts[0]["part"].startswith("At least 50 employees")
    assert "names no roles or headcount" not in parts[0]["explanation"]
    mixed = {"requirement": "At least 200 IT Professionals on payroll; at least 10 with 5 years in cloud.",
             "personnel": [{"role": "IT Professionals", "count": 200},
                           {"role": "Senior Cloud Professionals", "count": 10, "experience_years": 5}]}
    names = [p["part"] for p in C.check_personnel(ctx, mixed, EvidenceBag("B"))]
    assert names[0].startswith("At least 200 employees") and "IT Professionals" not in names
    assert "Senior Cloud Professionals" in names
    degree = {"requirement": "At least 50 technically qualified professionals with B.E/MCA on its payroll.",
              "personnel": [{"role": "technically qualified professionals", "count": 50,
                             "qualification": "B.E/MCA or equivalent"}]}
    names = [p["part"] for p in C.check_personnel(ctx, degree, EvidenceBag("C"))]
    assert names[0].startswith("At least 50 employees") and any("conditions not tested" in n for n in names)
