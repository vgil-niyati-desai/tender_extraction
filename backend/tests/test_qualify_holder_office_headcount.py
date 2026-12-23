"""Who holds a condition, an office at a named place, and headcount wording: each mechanism is tested on reworded
requirements (normal Indian tender phrasing) and on wordings it must NOT change."""
from __future__ import annotations

import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.policy import DNM, MEETS, UTV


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
