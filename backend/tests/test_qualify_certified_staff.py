"""Staff counted by the certificates they hold ('at least 5 certified professionals', 'N staff holding <certificate>
(or any OEM certification)'): the staff register's certifications field is searched and distinct holders are counted;
it is never a job-title search for 'Certified Professional'."""
from __future__ import annotations

from datetime import date

import httpx
import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.policy import MEETS, PARTIAL, UTV
from backend.tests.test_qualify import _cfg

BID = date(2026, 6, 15)


def _person(i, designation, certs=(), joined="2018-01-01"):
    return {"id": f"id{i}", "employee_code": str(i), "full_name": f"P{i}", "designation": designation,
            "education": ["BE"], "certifications": list(certs), "date_of_joining": joined}


def _ctx(tmp_path, staff, cap=60, seen=None):
    tmp_path.mkdir(parents=True, exist_ok=True)

    def handler(request):
        path = request.url.path
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [["VGIL", 400]]})
        if path.endswith("/staff"):
            params = dict(request.url.params)
            if seen is not None:
                seen.append(params)
            cert = params.get("cert", "").lower()
            kw = params.get("designation", "").upper()
            hits = [s for s in staff if kw in s["designation"].upper()
                    and (not cert or any(cert in c.lower() for c in s["certifications"]))]
            return httpx.Response(200, json={"count": len(hits), "staff": hits[:cap]})
        return httpx.Response(200, json={"company_documents": []})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})


FIVE = "The bidder must have a dedicated technical support team with at least 5 certified professionals."
ROLE = {"id": "K", "requirement": FIVE, "personnel": [{"role": "Certified Professional", "count": 5,
                                                       "qualification": "Certified"}]}
PROS = [_person(1, "SYSTEM ADMINISTRATOR", ["AWS Certified Solutions Architect - Associate"]),
        _person(2, "SOFTWARE DEVELOPER", ["Redhat Linux Global Certification"]),
        _person(3, "DATABASE ADMINISTRATOR", ["Oracle Cloud Infrastructure 2025 Certified Architect Associate"]),
        _person(4, "NETWORK ENGINEER", ["Fortinet Certified Associate in Cybersecurity"]),
        _person(5, "SOFTWARE DEVELOPER", ["Google Cloud Certified Professional Data Engineer"])]
COURSES = [_person(6, "SOFTWARE DEVELOPER", ["AWS Certification Course (Udemy)"]),
           _person(7, "SOFTWARE TESTING ENGINEER", ["Introduction to Generative AI certificate"]),
           _person(8, "SOFTWARE DEVELOPER", ["MCA passing certificate"])]


# ---------------------------------------------------------------- positives

@pytest.mark.parametrize("crit", [ROLE, {"id": "K", "requirement": FIVE}])
def test_five_certified_professionals_are_counted_from_the_certifications_field(tmp_path, crit):
    seen: list = []
    parts = C.check_personnel(_ctx(tmp_path, PROS + COURSES, seen=seen), crit, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [MEETS]
    assert parts[0]["explanation"].startswith("5 distinct people on the staff register hold a certification")
    assert "Fortinet Certified Associate" in parts[0]["explanation"]
    assert not any("designation" in s for s in seen)  # never a job-title search
    assert C.personnel_mode(crit)[0] == "certified"


def test_courses_and_degree_papers_are_not_certifications(tmp_path):
    parts = C.check_personnel(_ctx(tmp_path, PROS[:3] + COURSES), ROLE, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [PARTIAL]
    assert parts[0]["explanation"].startswith("3 distinct people") and "(needed 5)" in parts[0]["explanation"]


def test_no_certificate_holder_is_unable_to_verify(tmp_path):
    parts = C.check_personnel(_ctx(tmp_path, COURSES), ROLE, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [UTV]


def test_a_named_certificate_counts_only_its_holders(tmp_path):
    staff = [_person(11, "NETWORK ENGINEER", ["CISCO CERTIFIED NETWORK ASSOCIATE (CCNA)"]),
             _person(12, "SYSTEM SUPPORT ENGINEER", ["CCNA", "MCP"]),
             _person(13, "NETWORK ENGINEER", ["CCNA course"]),
             PROS[0]]
    seen: list = []
    crit = {"id": "K", "requirement": "The bidder shall have at least 3 staff holding CCNA certification."}
    parts = C.check_personnel(_ctx(tmp_path, staff, seen=seen), crit, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [PARTIAL]
    assert parts[0]["explanation"].startswith("2 distinct people on the staff register hold CCNA")
    assert {"cert": "CCNA", "company": "VGIL"} in seen


def test_or_any_oem_certification_also_counts_other_certificates(tmp_path):
    staff = [_person(11, "NETWORK ENGINEER", ["CISCO CERTIFIED NETWORK ASSOCIATE (CCNA)"])] + PROS[:2]
    crit = {"id": "K", "requirement": "At least 3 staff holding CCNA certification (or any OEM certification)."}
    parts = C.check_personnel(_ctx(tmp_path, staff), crit, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [MEETS]
    assert "CCNA (or any certification)" in parts[0]["explanation"]


def test_a_named_certificate_on_the_role_record(tmp_path):
    staff = [_person(21, "SYSTEM ADMINISTRATOR", ["AWS Certified Solutions Architect - Associate"]),
             _person(22, "SYSTEM ADMINISTRATOR", ["AWS Certified Cloud Practitioner"])]
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Staff", "count": 2, "certifications": ["AWS Certified Solutions Architect"]}]}
    parts = C.check_personnel(_ctx(tmp_path, staff), crit, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [PARTIAL] and parts[0]["explanation"].startswith("1 distinct")


def test_people_who_joined_after_the_bid_date_are_not_counted(tmp_path):
    staff = PROS[:4] + [_person(9, "SOFTWARE DEVELOPER", ["AWS Certified Developer - Associate"], joined="2026-09-01")]
    parts = C.check_personnel(_ctx(tmp_path, staff), ROLE, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [PARTIAL]
    assert "1 more joined after 15.06.2026 and are not counted" in parts[0]["explanation"]


def test_a_partly_returned_register_is_said_and_not_called_incomplete_silently(tmp_path):
    parts = C.check_personnel(_ctx(tmp_path, COURSES + PROS, cap=6), ROLE, EvidenceBag("K"))
    p = parts[0]
    assert p["verdict"] == PARTIAL and "partly returned ('certif': 6 of 8 matching records returned)" in p["explanation"]
    assert p["needs_review"]


def test_a_headcount_beside_certified_professionals_keeps_both(tmp_path):
    crit = {"id": "K", "requirement": "At least 100 employees on payroll, including 5 certified professionals."}
    parts = C.check_personnel(_ctx(tmp_path, PROS), crit, EvidenceBag("K"))
    assert parts[0]["part"].startswith("At least 100 employees") and parts[-1]["verdict"] == MEETS
    assert C.personnel_mode(crit)[0] == "mixed"


# ---------------------------------------------------------------- must not change

def test_a_certified_role_with_a_job_title_stays_a_designation_search(tmp_path):
    seen: list = []
    crit = {"id": "K", "requirement": "The bidder must have at least 2 certified network engineers.",
            "personnel": [{"role": "Network Engineer", "count": 2}]}
    parts = C.check_personnel(_ctx(tmp_path, PROS, seen=seen), crit, EvidenceBag("K"))
    assert {"designation": "NETWORK", "company": "VGIL"} in seen and not any("cert" in s for s in seen)
    assert parts[0]["part"] == "Network Engineer" and C.personnel_mode(crit)[0] == "roles"


@pytest.mark.parametrize("req", [
    "The bidder should have at least 50 technically qualified employees on bidder's payroll.",
    "The bidder must have minimum 5 years experience in certified ERP implementation.",
])
def test_rows_without_a_certificate_count_are_unchanged(tmp_path, req):
    seen: list = []
    C.check_personnel(_ctx(tmp_path, PROS, seen=seen), {"id": "K", "requirement": req}, EvidenceBag("K"))
    assert not any("cert" in s for s in seen)
    assert C.personnel_mode({"requirement": req})[0] != "certified"


def test_a_slash_list_of_certificates_for_a_titled_role_is_unchanged(tmp_path):
    staff = [_person(1, "CYBER SECURITY ANALYST", ["CEH v11"])]
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Security Analyst", "count": 1, "qualification": "CISA/ CEH/ CISSP/ CISM/ CRISC"}]}
    assert [p["verdict"] for p in C.check_personnel(_ctx(tmp_path, staff), crit, EvidenceBag("K"))] == [MEETS]
