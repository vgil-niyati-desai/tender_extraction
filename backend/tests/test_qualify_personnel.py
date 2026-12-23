"""Personnel check: payroll evidence dated after the count date, the register/EPF gap, and key-personnel roles that ask
for more than a job title (degree, years, project cycles, certificates)."""
from __future__ import annotations

from datetime import date

import httpx
import pytest

from backend.app.qualify import checks as C
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.policy import MEETS, PARTIAL, UTV, finalize
from backend.tests.test_qualify import _cfg


def _ecr(i, month, members, issued):
    return {"id": i, "document_type": "PF Return (ECR)", "issue_date": issued,
            "file_name": f"EPF ECR return, wage month {month} ({members} members).pdf"}


EARLY = _ecr("jun", "Jun 2025", 260, "2025-07-10")
LATE = _ecr("apr", "Apr 2026", 103, "2026-05-06")
BID = date(2025, 8, 12)


def _person(i, designation, education=(), certs=(), start=None, joined="2015-01-01"):
    return {"id": i, "full_name": f"P{i}", "designation": designation, "education": list(education),
            "certifications": list(certs), "career_start_date": start, "date_of_joining": joined}


def _ctx(tmp_path, docs, staff=(), register=484, bid=BID):
    tmp_path.mkdir(parents=True, exist_ok=True)
    def handler(request):
        path = request.url.path
        if path.endswith("/staff_stats"):
            return httpx.Response(200, json={"by_company": [["VGIL", register]]})
        if path.endswith("/staff"):
            kw = (request.url.params.get("designation") or "").upper()
            hits = [s for s in staff if kw in s["designation"].upper()]
            return httpx.Response(200, json={"count": len(hits), "staff": hits})
        return httpx.Response(200, json={"company_documents": docs})

    pms = ReadOnlyPMS(tmp_path / "c", config_path=_cfg(tmp_path), transport=httpx.MockTransport(handler), min_interval=0)
    return Ctx(pms, QualifyLLM(enabled=False, unguarded="test of the rules alone"), bid, {})


# ---------------------------------------------------------------- staff evidence dates

@pytest.mark.parametrize("req", [
    "The agency should have on its payroll at least 100 employees.",
    "Minimum 100 employees on the rolls of the bidder.",
    "Bidder must have not less than 100 permanent staff on its payroll.",
])
def test_an_epf_return_after_the_bid_date_does_not_prove_the_count(tmp_path, req):
    # it lists enough members within a year of the date: proof for the wrong month, so Partially Meets, never Meets
    p = C.check_personnel(_ctx(tmp_path, [LATE], register=150), {"id": "A", "requirement": req}, EvidenceBag("A"))[0]
    assert p["verdict"] == PARTIAL
    assert "wage month Apr 2026" in p["explanation"] and "after the bid date (12/08/2025)" in p["explanation"]
    assert p["needs_review"]


def test_the_latest_return_on_or_before_the_bid_date_is_used(tmp_path):
    ctx = _ctx(tmp_path, [EARLY, LATE], register=300)
    p = C.check_personnel(ctx, {"id": "A", "requirement": "at least 250 employees on payroll"}, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS and "wage month Jun 2025" in p["explanation"] and "260 members" in p["explanation"]


@pytest.mark.parametrize("req", [
    "at least 50 employees on payroll as on bid date",
    "The bidder shall have minimum 50 employees on its payroll.",
])
def test_a_return_before_the_bid_date_stays_meets(tmp_path, req):
    ctx = _ctx(tmp_path, [_ecr("jul", "Jul 2025", 80, "2025-08-05")], register=90)
    parts = C.check_personnel(ctx, {"id": "A", "requirement": req}, EvidenceBag("A"))
    assert [p["verdict"] for p in parts] == [MEETS] and not parts[0].get("needs_review")


def test_the_rows_own_reference_date_limits_the_return(tmp_path):
    ctx = _ctx(tmp_path, [EARLY, LATE], register=300, bid=date(2026, 12, 1))
    req = "Minimum 100 employees on the rolls as on 31.03.2026."
    p = C.check_personnel(ctx, {"id": "A", "requirement": req}, EvidenceBag("A"))[0]
    assert "wage month Jun 2025" in p["explanation"]  # April 2026 is after 31.03.2026


def test_a_wide_register_and_epf_gap_is_flagged(tmp_path):
    ctx = _ctx(tmp_path, [_ecr("jul", "Jul 2025", 103, "2025-08-05")], register=484)
    p = C.check_personnel(ctx, {"id": "A", "requirement": "at least 100 employees on payroll"}, EvidenceBag("A"))[0]
    assert p["verdict"] == MEETS
    assert any("far apart (484 vs 103)" in r for r in p["needs_review"])
    assert "under half of the 484 people" in p["explanation"]
    # a close pair is not flagged
    q = C.check_personnel(_ctx(tmp_path / "b", [_ecr("jul", "Jul 2025", 400, "2025-08-05")], register=484),
                          {"id": "B", "requirement": "at least 100 employees on payroll"}, EvidenceBag("B"))[0]
    assert q["verdict"] == MEETS and not q.get("needs_review")


# ---------------------------------------------------------------- key personnel beyond a job title

DEVS = [_person(f"d{i}", "SOFTWARE DEVELOPER", ["BE(COMPUTER)", "HSC"], start="2012-01-01") for i in range(3)] + \
    [_person(f"x{i}", "SOFTWARE DEVELOPER", ["BSC", "HSC"], start="2012-01-01") for i in range(5)]


def test_a_title_alone_never_meets_when_the_role_asks_for_degree_years_and_cycles(tmp_path):
    crit = {"id": "K", "requirement": "Key personnel to be deployed.", "personnel": [
        {"role": "Development Lead - Finance module", "count": 1, "experience_years": 5,
         "qualification": "Full Time B.Tech/B.E/MCA; Should have completed 1 full cycle of ERP implementation as a "
                          "module lead"},
        {"role": "Developer", "count": 1, "experience_years": 5, "qualification": "MCA / B.Tech / BE (IT or CS)"}]}
    bag = EvidenceBag("K")
    parts = C.check_personnel(_ctx(tmp_path, [], DEVS), crit, bag)
    untested = [p for p in parts if p["part"].endswith("conditions not tested")]
    assert len(untested) == 2 and all(p["verdict"] == UTV and p["needs_review"] for p in untested)
    assert "project / implementation cycles" in untested[0]["explanation"]
    assert "full-time" in untested[0]["explanation"]
    assert finalize(crit, parts, bag.items)["verdict"] == PARTIAL
    # degree and years are read from the register: only the three engineers count
    lead = next(p for p in parts if p["part"] == "Development Lead - Finance module")
    assert lead["verdict"] == MEETS and lead["explanation"].startswith("3 of the 8")


def test_the_same_person_is_not_counted_for_two_roles(tmp_path):
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": f"Developer {i}", "count": 1, "experience_years": 5, "qualification": "B.E / B.Tech / MCA"}
        for i in range(4)]}
    parts = [p for p in C.check_personnel(_ctx(tmp_path, [], DEVS), crit, EvidenceBag("K"))
             if not p["part"].endswith("not tested")]
    assert [p["verdict"] for p in parts] == [MEETS, MEETS, MEETS, UTV]  # three engineers for four roles
    shared = dict(crit, requirement="Team. The same person may hold more than one role.")
    parts = C.check_personnel(_ctx(tmp_path / "s", [], DEVS), shared, EvidenceBag("K"))
    assert all(p["verdict"] == MEETS for p in parts)


def test_certificates_are_read_from_the_register_and_desirable_ones_are_not_asked(tmp_path):
    staff = [_person("n1", "NETWORK ENGINEER", ["BE"], ["CCNA Routing", "CCNP Enterprise"], start="2015-01-01"),
             _person("n2", "NETWORK ENGINEER", ["BE"], ["CCNA"], start="2015-01-01")]
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Network Administrator", "count": 2, "experience_years": 3,
         "qualification": "B.Tech / BE with CCNA, CCNP certification"}]}
    p = C.check_personnel(_ctx(tmp_path, [], staff), crit, EvidenceBag("K"))[0]
    assert p["verdict"] == PARTIAL and p["explanation"].startswith("1 of the 2")
    pm = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Network Administrator", "count": 1, "experience_years": 3,
         "qualification": "B.Tech / BE; Certification: PMP is desirable"}]}
    parts = C.check_personnel(_ctx(tmp_path / "p", [], staff), pm, EvidenceBag("K"))
    assert [p["verdict"] for p in parts] == [MEETS]  # nothing untested is left


def test_people_who_joined_after_the_bid_date_do_not_count(tmp_path):
    staff = [_person("a", "SOFTWARE DEVELOPER", ["MCA"], start="2010-01-01", joined="2026-02-01")]
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Developer", "count": 1, "experience_years": 5, "qualification": "MCA"}]}
    p = C.check_personnel(_ctx(tmp_path, [], staff), crit, EvidenceBag("K"))[0]
    assert p["verdict"] == UTV


@pytest.mark.parametrize("personnel", [
    [{"role": "Software Developers", "count": 5}],
    [{"role": "Software Developer", "count": 3, "qualification": None, "experience_years": None}],
    [{"role": "Developer", "count": 2}, {"role": "Tester", "count": 1}],
])
def test_a_headcount_only_role_row_is_unchanged(tmp_path, personnel):
    staff = DEVS + [_person("t1", "SOFTWARE TESTING ENGINEER")]
    parts = C.check_personnel(_ctx(tmp_path, [], staff), {"id": "K", "requirement": "Staff", "personnel": personnel},
                              EvidenceBag("K"))
    assert parts and all(p["verdict"] == MEETS for p in parts)
    assert not any("not tested" in p["part"] for p in parts)


def test_a_slash_list_of_certificates_is_any_one_of_them(tmp_path):
    staff = [_person("s1", "CYBER SECURITY ANALYST", ["BE"], ["CEH v11"], start="2015-01-01")]
    crit = {"id": "K", "requirement": "Team", "personnel": [
        {"role": "Security Analyst", "count": 1, "qualification": "CISA/ CEH/ CISSP/ CISM/ CRISC"}]}
    assert [p["verdict"] for p in C.check_personnel(_ctx(tmp_path, [], staff), crit, EvidenceBag("K"))] == [MEETS]


@pytest.mark.parametrize("text, counts", [
    ("One project of the stated value. PQ 5 Manpower Strength", []),
    ("Sr. No. 5 Staff details to be given in Form 3", []),
    ("Clause 7 personnel requirements apply", []),
    ("PQ 5 Manpower: the bidder must have at least 50 employees", ["50"]),
    ("The bidder should have a minimum of 120 employees and 30 engineers", ["120"]),
    ("Work order No. 14 with 25 employees on site", ["25"]),
    ("Minimum 80 (Eighty) technically qualified staff on its rolls", ["80"]),
    ("At least 60 nos. of employees on the payroll", ["60"]),
    ("14 Personnel: every person carries an identity card. 15 Staff Welfare: labour laws apply", []),
])
def test_a_row_label_is_no_number_of_staff(text, counts):
    from backend.app.qualify.checks import _headcounts
    assert [m.group(1) for m in _headcounts(text)][:max(1, len(counts))] == counts
