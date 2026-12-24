"""Named roles against CVs and certificates (staff.py). Every person, CV and paper is made up; no model, no PMS."""
from __future__ import annotations

import json
import re
from datetime import date

import pytest

from backend.app.kind_gate import gate, kinds as gate_kinds
from backend.app.qualify import asked, link, pipeline, staff
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, PARTIAL, UTV, finalize

BID = date(2026, 2, 1)
ASKED = {"evidence_required": "CVs of the key personnel"}


def cv_text(title, since, degree="B.E. (Computer), Example University, 2006 - 2010", extra=""):
    return f"Curriculum Vitae\n{title}\nWork Experience\n{title}, Virtual Galaxy Infotech Ltd ({since} - Present)\n{extra}\nEducation\n{degree}\n"


class PMS:
    def __init__(self, people, papers=()):
        self.people, self.docs, self.reads = [], {}, []
        for n, p in enumerate(map(dict, people), 1):
            ids = []
            for k, text in enumerate(p.pop("cvs", [])):
                ids.append(f"cv{n}-{k}")
                self.docs[ids[-1]] = ({"id": ids[-1], "file_name": f"{ids[-1]}.pdf", "document_type": "Resume CV"}, {"1": text})
            self.people.append({"id": f"p{n}", "employee_code": f"E{n}", "full_name": f"Asha{n} Example", "company": "VGIL", "date_of_joining": "1997-01-01",
                                "cv_document_ids": ids, **p})
        for n, text in enumerate(papers, 1):
            self.docs[f"c{n}"] = ({"id": f"c{n}", "file_name": f"c{n}.pdf", "document_type": "Certification"}, {"1": text})
        self.stats = {"network_calls": 0, "cache_hits": 0, "replayed": 0, "errors": 0, "seconds": 0.0, "by_command": {}}

    def get(self, command, **a):
        self.reads.append((command, a))
        if command == "staff_stats":
            return {"by_company": [["VGIL", 100], ["Fintech", 5], ["Unknown", 7]]}
        if command == "staff":
            got = [dict(p) for p in self.people if a.get("designation", "") in str(p.get("designation") or "").upper() and (p["company"] or "Unknown") == a.get("company", p["company"])
                   and (not a.get("cert") or any(a["cert"].lower() in c.lower() for c in p.get("certifications") or []))]
            return {"count": len(got), "staff": got}
        if command == "search":
            return {"results": [{"id": i} for i, (m, t) in self.docs.items() if m["document_type"] == a.get("type")]}
        if command == "doc":
            meta, pages = self.docs[a["id"]]
            return {"document": dict(meta), "pages_available": [1], "pages": dict(pages)}
        return {"company_documents": [], "projects": [], "results": []}

    def close(self):
        pass


def row(n=1, role="Project Manager", count=1, years=None, qualification=None, more=None, **kw):
    text = f"The bidder must propose {count} {role}" + (f" with {years} years of experience" if years else "") + (f", {qualification}" if qualification else "")
    return {"id": f"ST-{n}", "title": role, "requirement": text, "category": "personnel", "stage": "bid",
            "personnel": [{"role": role, "count": count, "experience_years": years, "qualification": qualification, **(more or {})}], **ASKED, **kw}


def judge(people, *rows, papers=(), pms=None, who=None):
    pms = pms or PMS(people, papers)
    if who:
        pms.people[0]["full_name"] = who
    ctx = Ctx(staff.OwnStaff(pms), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
    ctx.staff_rows = [r for r in rows if staff.role_row(r)]
    out = []
    for r in rows:
        bag = EvidenceBag(r["id"])
        out.append(finalize(r, staff.check_roles(ctx, r, bag), bag.items))
    return out


def manager(since="Jan 2012", **kw):
    return {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", since)], **kw}


def verdicts(result):
    return {p["part"].split(": ")[1]: p["verdict"] for p in result["parts"]}


def test_one_person_who_shows_everything_meets_the_role_with_the_lines_that_show_it():
    [got] = judge([manager()], row(years=10, qualification="B.E. / B.Tech"))
    assert got["verdict"] == MEETS and verdicts(got) == {"work in the role": MEETS, "degree": MEETS, "years of experience": MEETS}
    assert all(e["quote_verified"] and e["page"] == 1 and e["extracted_by"] == "pattern" for e in got["evidence"])
    assert "14.1 years" in got["explanation"] and "staff E1" in got["explanation"] and "Asha" not in json.dumps([got["explanation"], got["gaps"], got["parts"]])
    assert got["needs_review"] and staff.STILL_HERE in got["review_reasons"]


def test_two_people_who_each_show_half_do_not_make_one_manager():
    long_ = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2010", degree="B.Com, Example College")]}
    [got] = judge([long_, manager("Jan 2020")], row(years=10, qualification="B.E."))
    assert got["verdict"] == PARTIAL and MEETS in verdicts(got).values() and UTV in verdicts(got).values()


def test_the_staff_list_alone_shows_nothing():
    [got] = judge([{"designation": "PROJECT MANAGER", "career_start_date": "2000-01-01", "education": ["BE"]}], row(years=10, qualification="B.E."))
    assert got["verdict"] == UTV and not got["evidence"] and any("no readable CV on file" in g for g in got["gaps"])


@pytest.mark.parametrize("proof, verdict", [
    ("CVs of the key personnel", MEETS), ("Curriculum vitae in Form F-7", MEETS), ("", PARTIAL), ("HR certificate", PARTIAL), ("CV with degree certificates", PARTIAL),
    ("CVs with documentary proof", PARTIAL),
])
def test_a_cv_proves_degree_and_years_only_where_the_tender_takes_it_as_the_proof(proof, verdict):
    [got] = judge([manager()], row(years=10, qualification="B.E.", evidence_required=proof))
    assert got["verdict"] == verdict
    assert verdict == MEETS or any("stands in the CV only" in g for g in got["gaps"])


def test_one_person_fills_one_role_over_all_rows_and_the_flexible_one_moves():
    both = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2012", extra="Business Analyst, Trial Labs (Jan 2010 - Jan 2012)")]}
    one = row(1, "Project Manager", years=5), row(2, "Business Analyst", years=5)
    first, second = judge([both], *one)
    assert (first["verdict"], second["verdict"]) == (MEETS, UTV)
    # with a second manager the person who can do both is left for the analyst
    first, second = judge([both, manager()], *one)
    assert (first["verdict"], second["verdict"]) == (MEETS, MEETS) and "staff E2" in first["explanation"] and "staff E1" in second["explanation"]
    shared = [{**r, "requirement": r["requirement"] + ". The same person may hold more than one role."} for r in one]
    assert [r["verdict"] for r in judge([both], *shared)] == [MEETS, MEETS]


def test_a_count_is_filled_by_different_people_and_the_number_is_said():
    [got] = judge([manager(), manager("Jan 2013")], row(count=3, years=10))
    assert got["verdict"] == PARTIAL and "2 of 3 shown" in got["explanation"]
    assert judge([manager(), manager("Jan 2013")], row(count=2, years=10))[0]["verdict"] == MEETS


@pytest.mark.parametrize("change", [{"company": "Another Ltd"}, {"date_of_joining": "2026-03-01"}, {"company": "Fintech", "date_of_joining": "2026-03-01"}])
def test_people_of_another_company_and_people_who_joined_later_are_not_proposed(change):
    [got] = judge([manager(**change)], row(years=10))
    assert got["verdict"] == UTV and any("nobody" in g for g in got["gaps"])


def test_fintech_staff_are_own_staff_and_the_row_says_where_they_work():  # DECISIONS 20
    [got] = judge([manager(company="Fintech"), manager("Jan 2013")], row(count=2, years=10))
    assert got["verdict"] == MEETS and "staff E1 (Fintech)" in got["explanation"] and "staff E2 (" not in got["explanation"]


@pytest.mark.parametrize("employer", ["Unknown", None])
def test_people_without_a_recorded_employer_are_shown_and_not_counted(employer):  # DECISIONS 20
    [got] = judge([manager(company=employer)], row(years=10))
    assert got["verdict"] == UTV and not got["evidence"]
    [said] = [r for r in got["review_reasons"] if "employer not recorded" in r]
    assert "staff E1" in said and "years of experience" in said and "Asha" not in said
    [got] = judge([manager(company=employer), manager()], row(count=2, years=10))
    assert got["verdict"] == PARTIAL and "1 of 2 shown" in got["explanation"]


def _run(tmp_path, block, rows, people):
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps({"tender_meta": {"final_submission_date": "01/02/2026"}, block: rows}))
    out = pipeline.run(path, tmp_path / block, pms=PMS(people), llm=QualifyLLM(enabled=False, unguarded="test of the rules alone"),
                       block=None if block == "pq_criteria" else block)
    return out["verdicts"]["criteria"][0]


CEH = "Certificate\nAsha{n} Example\nhas passed all requirements\nCertified Ethical\nHacker\nIssued on 5 May 2024, valid until 4 May 2027"


def _certified_run(tmp_path, block, people, papers, names=("CEH",), count=2):
    path = tmp_path / "rubric.json"
    asked = [{"id": "ST-1", "requirement": f"At least {count} IT resources having {' / '.join(names) or 'any'} certification", "category": "personnel", "stage": "bid",
              "personnel": [{"role": "IT resources" if names else "certified professionals", "count": count, "certifications": list(names)}]}]
    path.write_text(json.dumps({"tender_meta": {"final_submission_date": "01/02/2026"}, block: asked}))
    pms = PMS(people, papers)
    for n, p in enumerate(pms.people, 1):
        p["full_name"] = f"Asha{'abcdefg'[n]} Example"
    for i, (meta, pages) in pms.docs.items():
        if meta["document_type"] == "Certification":
            n = int(re.search(r"Asha(\d)", pages["1"]).group(1))
            meta["employee_id"], pages["1"] = f"p{n}", pages["1"].replace(f"Asha{n}", f"Asha{'abcdefg'[n]}")
    out = pipeline.run(path, tmp_path / block, pms=pms, llm=QualifyLLM(enabled=False, unguarded="test of the rules alone"), block=None if block == "pq_criteria" else block)
    return out["verdicts"]["criteria"][0]


def _people(*companies, **more):
    return [{"company": c, "certifications": ["Certified Ethical Hacker (CEH)"], **more} for c in companies]


def test_a_certified_person_counts_with_the_paper_and_fintech_counts_too(tmp_path):
    people = _people("VGIL", "Fintech", "Unknown")
    papers = [CEH.replace("{n}", str(n)) for n in (1, 2, 3)]
    got = _certified_run(tmp_path, "staff_requirements", people, papers)
    p = next(p for p in got["parts"] if p["check_type"] == "certified_people")
    assert p["verdict"] == MEETS and "2 of 2 shown by the certificate itself" in p["explanation"] and "(Fintech)" in p["explanation"]
    assert "1 distinct people" in _certified_run(tmp_path, "pq_criteria", people, papers)["explanation"]  # the eligibility side stays as it was measured


def test_the_staff_register_alone_certifies_nobody(tmp_path):
    p = next(p for p in _certified_run(tmp_path, "staff_requirements", _people("VGIL", "VGIL"), [])["parts"] if p["check_type"] == "certified_people")
    assert p["verdict"] == UTV and "0 of 2" in p["explanation"]
    p = next(p for p in _certified_run(tmp_path, "staff_requirements", _people("VGIL", "VGIL"), [CEH.replace("{n}", "1"), CEH.replace("{n}", "2").replace("2024", "2026")])["parts"]
             if p["check_type"] == "certified_people")
    assert p["verdict"] == PARTIAL and any("issued on 05.05.2026, after the date asked" in g for g in p["gaps"])


def test_certified_people_without_a_named_certificate_are_for_a_person_to_judge(tmp_path):
    got = _certified_run(tmp_path, "staff_requirements", _people("VGIL", "VGIL"), [CEH.replace("{n}", "1"), CEH.replace("{n}", "2")], names=())
    assert got["verdict"] == UTV and "does not say which certificate counts" in got["explanation"]


@pytest.mark.parametrize("role, line, fits", [
    ("Mobile Lead", "Mobile: +91 98 in Pune", False), ("Mobile Lead", "Mobile App Lead, Virtual Galaxy", True), ("Mobile Lead", "Mobile developer", False),
    ("AI/ML Lead", "AI tools: Copilot", False), ("AI/ML Lead", "Lead - Machine Learning", False), ("AI/ML Lead", "Machine Learning Team Lead", True), ("AI/ML Lead", "Head of AI", True),
    ("Solution/Security Architect", "Solution provider", False), ("Solution/Security Architect", "Security Architect at Sample Ltd", True), ("Solution/Security Architect", "Solutions Architect", True),
    ("Test lead", "QA Lead | Example", True), ("Test lead", "Software Tester", False), ("Project Manager", "Assistant Project Manager", False), ("Project Manager", "Sr. Project Manager", True),
    ("Project Manager", "Manager, Project support", False), ("Database Administrator", "DBA, Sample Bank", True), ("GIS lead", "Lead developer, GIS", False),
])
def test_a_title_is_the_role_only_with_its_head_word_and_its_field_together(role, line, fits):
    assert staff._names_role(role, line) is fits


@pytest.mark.parametrize("role, is_role", [("employees in India", False), ("employees overall", False), ("full-time software employees in Delhi NCR", False), ("IT professionals", False),
                                           ("qualified professionals in AI/ML, cloud", True), ("Project Manager", True), ("Test lead", True)])
def test_what_is_a_role_and_what_a_headcount(role, is_role):
    assert staff.role_row({"personnel": [{"role": role, "count": 5}]}) is is_role


def test_a_group_described_by_a_field_is_never_met_on_a_word_in_a_cv():
    who = {"designation": "AI ENGINEER", "cvs": ["Work Experience\nqualified professionals in AI, Sample Ltd (Jan 2010 - Present)"]}
    [got] = judge([who], row(role="qualified professionals in AI"))
    assert got["verdict"] in (PARTIAL, UTV)


@pytest.mark.parametrize("said, rule", [
    ("Credentials, turnover and manpower of parent, subsidiary or group companies shall not be considered.", "out"),
    ("Employees of sister concerns will not be counted.", "out"),
    ("Turnover, net worth, experience and certifications shall be reckoned in respect of the bidding entity itself.", "ask"),
    ("The experience of a subsidiary shall not be considered.", "ask"),
    ("Turnover of the parent company shall not be considered.", ""),
    ("The bidder and its subsidiaries must not be blacklisted.", ""),
    ("A group of employees shall not be considered as a team.", ""),
    ("The bidder shall have 100 employees.", ""),
])
def test_what_a_tender_says_about_the_staff_of_related_companies(said, rule):
    assert staff.staff_of_others({"pq_criteria": [{"requirement": "The bidder is a company. " + said}]})[0] == rule
    assert staff.staff_of_others({"pq_criteria": [{"requirement": said, "status": "deleted"}]})[0] == ""


def test_the_tenders_own_words_come_before_the_rule_on_fintech(tmp_path):
    def run(said, name):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"tender_meta": {"final_submission_date": "01/02/2026"}, "pq_criteria": [{"id": "PQ-9", "requirement": said}], "staff_requirements": [
            row(1, years=10), {"id": "ST-2", "requirement": "At least 100 employees on its payroll", "stage": "bid", "category": "manpower_strength"}]}))
        got = pipeline.run(path, tmp_path / name, pms=PMS([manager(company="Fintech")]), llm=QualifyLLM(enabled=False, unguarded="test of the rules alone"), block="staff_requirements")
        return got["verdicts"]["criteria"]

    out, count = run("Manpower of group companies shall not be considered.", "out")
    assert out["verdict"] == UTV and not out["evidence"]
    assert any("staff E1 (Fintech) not counted: the tender says 'Manpower of group" in r for r in out["review_reasons"])
    assert any("5 Fintech staff are not counted" in r for r in count["review_reasons"])
    ask, count = run("Experience shall be reckoned in respect of the bidding entity itself.", "ask")
    assert ask["verdict"] == MEETS and all(any("counted as own staff, but the tender says" in r for r in x["review_reasons"]) for x in (ask, count))
    plain, _ = run("The bidder must be registered.", "plain")
    assert plain["verdict"] == MEETS and not any("the tender says" in r for r in plain["review_reasons"])


def test_two_cvs_that_differ_about_the_same_job_the_shorter_count_is_used_and_it_is_said():
    two = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2008"), cv_text("Project Manager", "Jan 2014")]}
    [got] = judge([two], row(years=10))
    assert got["verdict"] == MEETS and "12.1 years" in got["explanation"] and any("CVs differ" in r for r in got["review_reasons"])
    assert judge([two], row(years=15))[0]["verdict"] == PARTIAL


def test_a_cv_that_leaves_jobs_out_does_not_speak_against_the_full_one():
    full = cv_text("Project Manager", "Jan 2014", extra="Developer, Trial Labs (Jan 2008 - Jan 2014)")
    [got] = judge([{"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2014"), full]}], row(years=15))
    assert got["verdict"] == MEETS and "18.1 years" in got["explanation"] and not any("CVs differ" in r for r in got["review_reasons"])


def test_long_experience_in_something_else_fills_no_role():
    [got] = judge([{"designation": "MOBILE LEAD", "cvs": [cv_text("Sales Officer", "Jan 1998")]}], row(role="Mobile Lead", years=5))
    assert got["verdict"] == UTV and not got["evidence"]


STEPS = "More than 100 and up to 150 employees on its payroll - 5 marks; more than 150 employees - 10 marks"


def ecr_pages(members, listed=None, names=()):
    """A payroll return with one line per member: a made-up 12-digit number each."""
    lines = [f"{n} {100000000000 + n} {names[n - 1] if n <= len(names) else 'MEMBER'} {n} 15000" for n in range(1, (members if listed is None else listed) + 1)]
    return {"1": "\n".join(["EMPLOYEE'S PROVIDENT FUND", "ELECTRONIC CHALLAN CUM RETURN STATEMENT", "Return File Id", "999999999999", *lines[:50]]), "2": "\n".join(lines[50:])}


def _scored(tmp_path, row_, *, wage="Dec 2025", filed="2026-01-10", listed=None, bid="01/02/2026", payroll=None, on_return=(), people=(), papers=(), tq=(), guarded=False, register=100):
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps({"tender_meta": {"final_submission_date": bid} if bid else {}, "tq_criteria": list(tq), "staff_requirements": [{"id": "ST-1", "stage": "scoring", **row_}]}))
    pms = PMS(people, papers)
    ask_pms = pms.get
    paper = {"id": "e1", "document_type": "PF Return (ECR)", "issue_date": filed, "file_name": f"EPF ECR return, wage month {wage} ({payroll} members).pdf"}
    pms.docs["e1"] = (paper, ecr_pages(payroll or 0, listed, on_return))
    pms.get = lambda command, **a: {"company_documents": [dict(paper)] if payroll else []} if command == "company" else \
        {"by_company": [["VGIL", register], ["Fintech", 5]]} if command == "staff_stats" else ask_pms(command, **a)
    llm = QualifyLLM(enabled=False, **({} if guarded else {"unguarded": "test of the rules alone"}))
    return pipeline.run(path, tmp_path / "run", pms=pms, llm=llm, block="staff_requirements")["verdicts"]


HEADS = {"requirement": STEPS, "category": "manpower_strength", "max_marks": 10}


@pytest.mark.parametrize("payroll, proven, possible, verdict", [(103, 5, 5, PARTIAL), (160, 10, 0, MEETS), (60, 0, 10, UTV), (None, 0, 10, UTV)])
def test_a_scored_headcount_earns_the_step_its_payroll_paper_reaches(tmp_path, payroll, proven, possible, verdict):
    got = _scored(tmp_path, HEADS, payroll=payroll, register=200)["criteria"][0]
    assert (got["proven_marks"], got["possible_marks"], got["verdict"]) == (proven, possible, verdict)


def test_full_marks_never_pass_a_check_that_held_the_row_back(tmp_path):
    got = _scored(tmp_path, HEADS, payroll=160, register=200, guarded=True)["criteria"][0]
    assert got["verdict"] == UTV and got["proven_marks"] == 0 and got["possible_marks"] == 10


def test_a_payroll_paper_does_not_say_who_is_qualified(tmp_path):
    got = _scored(tmp_path, {**HEADS, "requirement": STEPS.replace("employees on", "software professionals on")}, payroll=160)["criteria"][0]
    assert got["proven_marks"] == 0 and got["possible_marks"] == 10 and "does not say who is 'software professionals'" in got["explanation"]


def test_the_steps_are_read_from_the_row_of_the_marks_table(tmp_path):
    tq = [{"id": "TQ-6", "title": "Human resources", "description": STEPS, "max_marks": 10}]
    got = _scored(tmp_path, {"requirement": "More than 100 employees on its payroll", "category": "manpower_strength", "scored_by": "TQ-6"}, payroll=103, tq=tq)["criteria"][0]
    assert (got["proven_marks"], got["max_marks"]) == (5, 10)


def test_marks_of_a_role_a_team_without_a_rule_and_the_closed_gate(tmp_path):
    good = row(years=10, stage="scoring", max_marks=4)
    out = _scored(tmp_path, good, people=[manager()])
    got = out["criteria"][0]
    assert (got["proven_marks"], got["verdict"]) == (4, MEETS)
    shut = gate.gate_pq(out)["criteria"][0]
    assert (shut["proven_marks"], shut["possible_marks"], shut["verdict"]) == (0, 4, UTV) and "Meets" not in shut["explanation"]
    assert gate.app_view(gate.gate_pq(out))["criteria"][0]["proven_marks"] == 4
    short = _scored(tmp_path, {**good, "personnel": [{"role": "Project Manager", "count": 1, "experience_years": 20}]}, people=[manager()])["criteria"][0]
    assert (short["proven_marks"], short["possible_marks"], short["verdict"]) == (0, 4, UTV)
    team = _scored(tmp_path, {"requirement": "Profiles of the proposed employees to be enclosed", "personnel": [{"role": "Team Leader"}, {"role": "Developer"}], "max_marks": 20}, people=[manager()])["criteria"][0]
    assert team["verdict"] == UTV and team["needs_person_marks"] == 20 and team["proven_marks"] == 0


def test_a_bid_cv_that_puts_the_person_forward_for_something_else_is_said():
    other = "Proposed Position\nRisk & Compliance Lead\n" + cv_text("Manager", "Jan 2012")
    [got] = judge([manager(cvs=[cv_text("Project Manager", "Jan 2012"), other])], row(years=10))
    assert got["verdict"] == UTV and any("puts this person forward as 'Risk & Compliance Lead', not as Project Manager" in r and "staff E1" in r for r in got["review_reasons"])
    same = "Position Title: Senior Project Manager\n" + cv_text("Manager", "Jan 2012")
    [got] = judge([manager(cvs=[cv_text("Project Manager", "Jan 2012"), same])], row(years=10))
    assert not any("forward" in r for r in got["review_reasons"])


def test_a_role_only_one_of_two_cvs_gives_is_possible_and_not_proven(tmp_path):  # DECISIONS 21
    split = manager(cvs=[cv_text("Project Manager", "Jan 2012"), cv_text("Senior Developer", "Jan 2012")])
    [got] = judge([split], row(years=10))
    assert got["verdict"] == UTV and verdicts(got) == {"work in the role": UTV, "years of experience": UTV}
    assert got["evidence"] and all("(disputed)" in e["fact"] for e in got["evidence"]) and any("does not name the role Project Manager" in r for r in got["review_reasons"])
    [other] = judge([split, manager()], row(years=10))  # somebody whose papers agree comes first
    assert other["verdict"] == MEETS and "staff E2" in other["explanation"]
    marks = _scored(tmp_path, row(years=10, stage="scoring", max_marks=4), people=[split])["criteria"][0]
    assert (marks["proven_marks"], marks["possible_marks"], marks["verdict"]) == (0, 4, UTV)


def test_a_cv_that_starts_at_the_company_long_before_the_register_does_not_prove_the_years():
    here = "Curriculum Vitae\nProject Manager\nWork Experience\nProject Manager, Virtual Galaxy Infotech Ltd (Jan 2012 - Present)\nEducation\nB.E. (Computer), Example University, 2006 - 2010\n"
    [got] = judge([manager(cvs=[here], date_of_joining="2025-09-02")], row(years=10))
    assert verdicts(got)["years of experience"] == UTV and got["verdict"] != MEETS and any("the staff register since 2025-09-02" in r for r in got["review_reasons"])
    assert judge([manager(cvs=[here], date_of_joining="2012-01-02")], row(years=10))[0]["verdict"] == MEETS


@pytest.mark.parametrize("more, says", [
    ({"wage": "Mar 2026", "filed": "2026-04-10"}, "a later one does not prove"),  # after the bid
    ({"wage": "Feb 2026", "filed": "2026-03-10"}, "a later one does not prove"),  # the month of the bid: filed after it
    ({"listed": 150}, "could not be confirmed on the pages"), ({"bid": None}, "is not known")])
def test_a_payroll_return_proves_a_headcount_only_when_dated_by_the_bid_and_countable(tmp_path, more, says):  # DECISIONS 21
    got = _scored(tmp_path, HEADS, payroll=160, register=200, **more)["criteria"][0]
    assert (got["proven_marks"], got["possible_marks"], got["verdict"]) == (0, 10, UTV) and any(says in g for g in got["gaps"])
    if "wage" in more:
        assert any(e["document_date"] == more["filed"] and e["id"] in got["parts"][0]["evidence_ids"] for e in got["evidence"])


def test_a_headcount_that_is_met_cites_the_page_of_the_return_and_nobodys_data(tmp_path):  # DECISIONS 21
    got = _scored(tmp_path, HEADS, payroll=160, register=200)["criteria"][0]
    assert any(e.get("page") == 1 and "RETURN STATEMENT" in str(e.get("quote")) for e in got["evidence"]) and "MEMBER" not in json.dumps(got["evidence"])


def test_pf_and_esi_are_two_things_to_show(tmp_path):
    got = _scored(tmp_path, {"requirement": "At least 100 employees registered under PF and ESI", "category": "manpower_strength", "stage": "bid"}, payroll=160, register=200)["criteria"][0]
    assert got["verdict"] == PARTIAL and any(p["part"].endswith("under ESI") and p["verdict"] == UTV for p in got["parts"])


EXPERTS = {"title": "Technical experts", "requirement": "The bidder must have at least 3 technical experts on its payroll", "category": "manpower_strength", "stage": "bid",
           "personnel": [{"role": "technical experts", "count": 3}]}
NAMES = ("ASHA KUMAR", "RAVI SHAH", "MEENA RAO", "ASHA B KUMAR")


def _experts(tmp_path, row_=EXPERTS, *, papers=(0, 1, 2), on_return=NAMES[:3], text="has been awarded the degree of B.Tech in Computer Engineering\n12.06.2012", cvs=None, payroll=160):
    """People 0 to 2 of the register, each with a paper filed as theirs, against a payroll return."""
    people = [{"full_name": n.title(), "cvs": [cvs] if cvs else []} for n in NAMES[:3]]
    make = PMS.__init__

    def filed(self, *a, **kw):
        make(self, *a, **kw)
        for k in papers:
            self.docs[f"d{k}"] = ({"id": f"d{k}", "file_name": f"d{k}.pdf", "document_type": "Educational Certificate", "employee_id": f"p{k + 1}"}, {"1": f"{NAMES[k].title()}\n{text}"})

    with pytest.MonkeyPatch.context() as m:
        m.setattr(PMS, "__init__", filed)
        return _scored(tmp_path, row_, payroll=payroll, people=people, on_return=on_return)["criteria"][0]


def test_a_payroll_total_alone_never_meets_a_headcount_of_experts(tmp_path):  # DECISIONS 21.4
    got = _experts(tmp_path, papers=())
    assert got["verdict"] == PARTIAL and any("'technical experts' shown for 0 of the 3" in g for g in got["gaps"])


def test_enough_people_of_the_return_with_a_paper_of_their_own_meet_it(tmp_path):  # DECISIONS 21.4
    got = _experts(tmp_path)
    assert got["verdict"] == MEETS and any("line 2 of the payroll return" in e["fact"] for e in got["evidence"]) and any("namesakes" in r for r in got["review_reasons"])
    assert _experts(tmp_path, papers=(0, 1))["verdict"] == PARTIAL


@pytest.mark.parametrize("case", [
    {"on_return": NAMES[:2]},  # the third is not on the return
    {"on_return": (*NAMES[:3], NAMES[3])},  # two members could be the same person
    {"text": "has completed Software Basics 101, 12.06.2012"}, {"text": "Certificate of Participation, Software workshop, 12.06.2012"},  # courses
    {"text": "has been awarded the degree of B.Tech in Computer Engineering\n12.05.2026"},  # after the bid
    {"papers": (), "cvs": cv_text("Software Developer", "Jan 2012")}])  # the tender does not take CVs
def test_who_does_not_count_as_an_expert_of_the_return(tmp_path, case):  # DECISIONS 21.4
    assert _experts(tmp_path, **case)["verdict"] == PARTIAL


def test_a_cv_shows_the_kind_only_where_the_tender_takes_cvs_and_every_cv_says_it(tmp_path):
    asks = {**EXPERTS, "requirement": "The bidder must have at least 3 software developers on its payroll", "evidence_required": "CVs of the staff"}
    assert _experts(tmp_path, asks, papers=(), cvs=cv_text("Software Developer", "Jan 2012"))["verdict"] == MEETS
    assert _experts(tmp_path, asks, papers=(), cvs=cv_text("Sales Officer", "Jan 2012"))["verdict"] == PARTIAL


def test_work_the_people_must_do_is_for_a_person_to_confirm(tmp_path):
    got = _experts(tmp_path, {**EXPERTS, "requirement": EXPERTS["requirement"] + " working on mobile applications"})
    assert got["verdict"] == PARTIAL and any("for a person to confirm" in g for g in got["gaps"])


def test_a_scored_headcount_of_experts_with_only_the_total_shown_has_no_proven_marks_and_is_unable(tmp_path):  # DECISIONS 15 before 21.4
    steps = {"requirement": "Technically qualified professionals on payroll", "marking": "50 to 100 - 5 marks; more than 100 - 10 marks", "category": "manpower_strength", "max_marks": 10,
             "stage": "scoring", "personnel": [{"role": "technically qualified professionals", "count": 50}]}
    got = _experts(tmp_path, steps)
    assert (got["proven_marks"], got["possible_marks"], got["verdict"]) == (0, 10, UTV) and "does not say who is" in got["explanation"] and any("of the 50 people asked" in g for g in got["gaps"])
    assert _experts(tmp_path, steps, payroll=30)["verdict"] == UTV  # the number of people is not proven either


def test_a_group_on_the_payroll_is_a_headcount_and_a_total_with_examples_is_a_plain_one():
    group = {"requirement": "on its payroll minimum 20 IT professionals/software developers", "personnel": [{"role": "IT professionals/software developers", "count": 20}]}
    assert not staff.role_row(group) and staff.kind_asked(group)
    assert staff.kind_asked({"requirement": "minimum of 100 employees, including technical and support staff"}) is None
    assert staff.kind_asked({"requirement": "The firm must know software. It must have 100 employees on its payroll"}) is None


def test_other_conditions_beside_the_headcount_stay_unchecked(tmp_path):
    got = _experts(tmp_path, {**EXPERTS, "requirement": EXPERTS["requirement"] + ". The bidder must have run a call desk for 24 hours"})
    assert got["verdict"] != MEETS and any("call desk" in g for g in got["gaps"])


OFFICE = "minimum 100 fulltime employees{} at their office in Noida & Delhi NCR"


def test_a_headcount_at_a_place_is_partial_and_names_every_gap(tmp_path):  # DECISIONS 21.4
    row_ = {"title": "Staff in Delhi NCR", "requirement": OFFICE.format(" working on Software Development"), "category": "manpower_strength", "stage": "bid",
            "personnel": [{"role": "full-time software employees in Delhi NCR", "count": 100}]}
    got = _scored(tmp_path, row_, payroll=160, register=200)["criteria"][0]
    assert got["verdict"] == PARTIAL and any("Delhi NCR not shown" in g for g in got["gaps"]) and any("shown for 0 of the 100" in g for g in got["gaps"])
    assert _scored(tmp_path, row_, payroll=60, register=200)["criteria"][0]["verdict"] == UTV  # the number is not proven
    assert _scored(tmp_path, row_, payroll=160, register=200, wage="Mar 2026", filed="2026-04-10")["criteria"][0]["verdict"] == UTV  # after the bid


def test_a_scored_headcount_at_a_place_earns_nothing_from_the_company_total(tmp_path):
    row_ = {"requirement": OFFICE.format(""), "marking": "100 to 150 employees - 5 marks; more than 150 employees - 10 marks", "max_marks": 10, "category": "manpower_strength",
            "personnel": [{"role": "employees in Delhi NCR", "count": 100}]}
    got = _scored(tmp_path, row_, payroll=140, register=200)["criteria"][0]
    assert (got["proven_marks"], got["verdict"]) == (0, UTV) and any("not shown" in g for g in got["gaps"])


# ---------------------------------------------------------------- DECISIONS 22: education on the PMS staff record

FLAG = "degree from PMS record, certificate not attached"


def _graduate(*education, **kw):
    return manager(education=["SSC", "HSC", *education], cvs=[cv_text("Project Manager", "Jan 2012", degree="")], **kw)


def test_a_degree_on_the_staff_record_counts_and_is_marked():
    [got] = judge([_graduate("BE(IT)")], row(qualification="B.E. / B.Tech"))
    assert got["verdict"] == MEETS and verdicts(got)["degree"] == MEETS
    assert any(FLAG in r and "staff E1" in r for r in got["review_reasons"]) and any("BE(IT)" in e["quote"] and FLAG in e["fact"] and "Asha" not in e["quote"] for e in got["evidence"])
    assert any("degree certificate" in f for f in got["fixable"])


@pytest.mark.parametrize("proof", ["CVs and degree certificates", "CV with copies of degrees", "CV, educational qualification certificates", "CVs with mark sheets"])
def test_a_recorded_degree_is_only_possible_where_the_tender_wants_the_certificates(proof):
    [got] = judge([_graduate("BE(IT)")], {**row(qualification="B.E. / B.Tech"), "evidence_required": proof})
    assert verdicts(got)["degree"] == UTV and got["verdict"] != MEETS and any("possible, not proven: BE(IT) stands on the PMS record" in r for r in got["review_reasons"])


@pytest.mark.parametrize("education, asked, shown", [
    ("BE(COMPUTER)", "B.E. in Computer Science / IT", True), ("BE", "B.E. in Computer Science / IT", False), ("BE(MECH)", "B.E. in Computer Science / IT", False),
    ("MCA", "MCA or B.Tech in Computer Science", True), ("BCOM", "B.E. / B.Tech", False), ("BE(ME)", "M.E.", False), ("MCA PURSUING", "MCA", False), ("BTECH", "B.E.", True),
    ("BE(CIVIL)", "graduate in any discipline", True), ("DIPLOMA IN COMPUTER ENGINEERING", "graduate in any discipline", False), ("BE(IT)", "B.E. in Marine Studies", False),
    ("MBA(FINANCE)", "MBA and a graduate in Engineering", False)])
def test_the_recorded_degree_must_be_the_one_asked_in_the_field_asked(education, asked, shown):
    [got] = judge([_graduate(education)], row(qualification=asked))
    assert (verdicts(got)["degree"] == MEETS) is shown and (got["verdict"] == MEETS) is shown


def test_two_degrees_asked_are_two_to_hold_and_a_named_institute_stays_open():
    both = _graduate("MBA(FINANCE)", "BE(CIVIL)")
    assert judge([both], row(qualification="MBA and a graduate in Engineering"))[0]["verdict"] == MEETS
    got = judge([both], row(qualification="MBA from a premier institute and a graduate in Engineering"))[0]
    assert got["verdict"] == PARTIAL and any("premier" in g for g in got["gaps"])


def test_a_certificate_on_the_record_still_proves_nothing():  # DECISIONS 14 and 22
    [got] = judge([_graduate("BE(IT)", certifications=["PMP"])], row(qualification="B.E. and PMP certified"))
    assert verdicts(got)["degree"] == MEETS and verdicts(got)["certificate"] == UTV and got["verdict"] != MEETS


def _educated(tmp_path, *education, proof=None, **kw):
    people = [{"full_name": n.title(), "education": [e]} for n, e in zip(NAMES, education)]
    asks = {"title": "IT staff", "requirement": "The bidder must have at least 2 IT professionals on its payroll", "category": "manpower_strength", "stage": "bid", "evidence_required": proof,
            "personnel": [{"role": "IT professionals", "count": 2}]}
    return _scored(tmp_path, {**asks, **kw}, payroll=160, people=people, on_return=NAMES[:3])["criteria"][0]


def test_people_of_the_return_count_with_the_degree_on_their_record(tmp_path):
    got = _educated(tmp_path, "BE(IT)", "BCOM", "MCA")
    assert got["verdict"] == MEETS and any(FLAG in r and "staff E1, staff E3" in r for r in got["review_reasons"])
    assert _educated(tmp_path, "BE(IT)", "BCOM", "BE(MECH)")["verdict"] == PARTIAL
    bare = _educated(tmp_path, "BE(IT)", "BCOM", "BE")
    assert bare["verdict"] == PARTIAL and any("1 more have an engineering degree whose field is not recorded" in g for g in bare["gaps"])


def test_a_headcount_with_degree_certificates_asked_does_not_count_the_record(tmp_path):
    got = _educated(tmp_path, "BE(IT)", "MCA", proof="List of staff with copies of degree certificates")
    assert got["verdict"] == PARTIAL and any("2 more have the degree on the PMS record, but the tender asks for the certificates" in g for g in got["gaps"])


def test_a_degree_makes_nobody_a_developer_and_a_skill_course_no_expert(tmp_path):
    jobs = {"requirement": "The bidder must have at least 2 software developers on its payroll", "personnel": [{"role": "software developers", "count": 2}]}
    assert _educated(tmp_path, "BE(IT)", "MCA", **jobs)["verdict"] == UTV  # a named role, for which a CV must speak
    assert _experts(tmp_path, text="Microsoft Certificate for Skill Competency 12.06.2012")["verdict"] == PARTIAL


# ---------------------------------------------------------------- review of bd11b7a: each of these must not end as Meets

def _jobs(head, job):
    return f"Curriculum Vitae\n{head}\nWork Experience\n{job}\nEducation\nB.E. (Computer), Example University, 2006 - 2010\n"


SALES = "Sales Officer, Virtual Galaxy Infotech Ltd (Jan 2012 - Present)"


@pytest.mark.parametrize("head, job", [
    ("Seeking a position as Project Manager", SALES), ("Project Manager", SALES), ("Office Assistant", SALES + "\nPrepared weekly reports for the Project Manager"),
    ("Trainer", "Trainer, Virtual Galaxy Infotech Ltd (Jan 2012 - Present)\nTraining to Project Manager and team"), ("Clerk", "Clerk, Virtual Galaxy Infotech Ltd (Jan 2012 - Present)\nDaily meetings, Project Manager, client")])
def test_r1_a_line_that_names_the_role_is_no_job(head, job):
    [got] = judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs(head, job)]}], row(years=5))
    assert got["verdict"] == UTV


@pytest.mark.parametrize("job", ["Project Manager, Virtual Galaxy Infotech Ltd (Jan 2012 - Present)", "Virtual Galaxy Infotech Ltd (Jan 2012 - Present)\nProject Manager", "Designation: Project Manager\nVirtual Galaxy Infotech Ltd (Jan 2012 - Present)",
                                 "Project Manager\nVirtual Galaxy Infotech Ltd, Nagpur\nJan 2012 - Present", "Jan 2012 - Present\nVirtual Galaxy Infotech Ltd\nWorking as a Project Manager"])
def test_r1_the_title_of_a_dated_job_is_the_role_in_every_usual_layout(job):
    assert judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs("Asha", job)]}], row(years=5))[0]["verdict"] == MEETS


@pytest.mark.parametrize("proof", ["Experience certificates from the employers", "HR certificate", None])
def test_r2_a_cv_shows_the_role_only_where_a_cv_is_the_proof(proof):
    assert judge([manager()], {**row(), "evidence_required": proof})[0]["verdict"] == PARTIAL


@pytest.mark.parametrize("who, verdict", [("software engineers", PARTIAL), ("network engineers", PARTIAL), ("technical support engineers", PARTIAL), ("software professionals", PARTIAL), ("engineers", PARTIAL),
                                          ("graduate engineers", MEETS), ("technically qualified persons", MEETS), ("IT professionals", MEETS)])
def test_r3_a_degree_shows_a_qualification_and_never_a_job(tmp_path, who, verdict):
    assert _educated(tmp_path, "BE(IT)", "MCA", requirement=f"The bidder must have at least 2 {who} on its payroll", personnel=[{"role": "employees", "count": 2}])["verdict"] == verdict


@pytest.mark.parametrize("name, more, meets", [("Asha Prakash Kumar", {}, False), ("Asha P Kumar", {}, False), ("Asha D Kumar", {}, True), ("Asha Dinesh Kumar", {}, True), ("Asha Kumar", {}, True), ("Mr Asha Kumar", {}, True),
                                               ("Asha Kumar", {"date_of_joining": "2026-01-20"}, False)])
def test_r4_a_name_on_the_payroll_return_must_agree_in_full_and_the_person_have_joined(tmp_path, name, more, meets):
    asks = {"title": "IT staff", "requirement": "The bidder must have at least 1 IT professionals on its payroll", "category": "manpower_strength", "stage": "bid", "personnel": [{"role": "IT professionals", "count": 1}]}
    got = _scored(tmp_path, asks, payroll=160, people=[{"full_name": name, "education": ["BE(IT)"], **more}], on_return=("ASHA DINESH KUMAR",))["criteria"][0]
    assert (got["verdict"] == MEETS) is meets
    assert any("a person confirms: staff E1 (line 1)" in r for r in got["review_reasons"]) is (not meets and not more)


NO_DEGREE = ["Statement of Marks\nhas passed the degree of Bachelor of Engineering (Computer) Semester I\nResult: FAIL\n12.06.2008", "Bonafide Certificate\nis a student of the degree of Bachelor of Engineering (Computer)\n12.06.2008",
             "has been awarded the degree of Bachelor of Engineering (Computer)\n12.06.2026", "Bachelor of Engineering (Computer)\n12.06.2008"]


@pytest.mark.parametrize("text, meets", [("has been awarded the degree of Bachelor of Engineering (Computer)\n12.06.2008", True), *((t, False) for t in NO_DEGREE)])
def test_r5_a_paper_that_only_names_a_degree_confers_none(text, meets):
    pms = PMS([manager(cvs=[cv_text("Project Manager", "Jan 2012", degree="")])])
    pms.people[0]["full_name"] = "Asha Example"
    pms.docs["d"] = ({"id": "d", "file_name": "d.pdf", "document_type": "Educational Certificate", "employee_id": "p1"}, {"1": "Asha Example\n" + text})
    [got] = judge(None, {**row(qualification="B.E."), "evidence_required": "CVs and degree certificates"}, pms=pms)
    assert (verdicts(got)["degree"] == MEETS) is meets


@pytest.mark.parametrize("text", ["Example Institute of Technology\nhas been awarded the degree of Bachelor of Commerce\n12.06.2012", "Example College of Engineering\nTransfer Certificate\n12.06.2012",
                                  "Diploma in Computer Engineering\nhas been awarded\n12.06.2012", "Example Software Ltd\nBest Salesperson Award\n12.06.2012", *NO_DEGREE])
def test_r5_a_technical_word_on_a_paper_makes_nobody_qualified(tmp_path, text):
    row_ = {**EXPERTS, "requirement": "The bidder must have at least 3 technically qualified professionals on its payroll"}
    assert _experts(tmp_path, row_, text=text)["verdict"] == PARTIAL


def test_r5_a_professional_certificate_with_a_known_name_does(tmp_path):
    assert _experts(tmp_path, text="AWS Certified Solutions Architect - Associate\nVALIDATION NUMBER: b39be94\nVALIDATE AT: https://example.org/verification\nIssue Date: 12.06.2025, valid until 12.06.2028")["verdict"] == MEETS


@pytest.mark.parametrize("text", ["PMP Mock Test Score Report\n05.05.2024", "Your application for PMP has been received\n05.05.2024", "PMP examination admit card\n05.05.2024", "Invoice: PMP certified training voucher\n05.05.2024",
                                  "This certifies registration for PMP\n05.05.2024"])
def test_r6_a_page_that_names_a_certificate_awards_none(text):
    pms = PMS([manager()])
    pms.people[0]["full_name"] = "Asha Example"
    pms.docs["c"] = ({"id": "c", "file_name": "c.pdf", "document_type": "Certification", "employee_id": "p1"}, {"1": "Asha Example\n" + text})
    [got] = judge(None, row(qualification="PMP certified"), pms=pms)
    assert verdicts(got)["certificate"] == UTV


def test_r7_a_job_that_still_runs_in_an_old_cv_ends_with_the_cv():
    old = "Curriculum Vitae\nProject Manager\nDate: 5 May 2016\nWork Experience\nProject Manager, Example Soft Pvt Ltd (Jan 2014 - Present)\n"
    [got] = judge([{"designation": "PROJECT MANAGER", "cvs": [old], "date_of_joining": "2025-06-01"}], row(years=10))
    assert got["verdict"] != MEETS and any("counted up to 05.2016" in g for g in got["gaps"])
    undated = old.replace("Date: 5 May 2016\n", "")
    [got] = judge([{"designation": "PROJECT MANAGER", "cvs": [undated], "date_of_joining": "2025-06-01"}], row(years=10))
    assert got["verdict"] == MEETS and "11.4 years" in got["explanation"] and any("counted up to 06.2025" in r for r in got["review_reasons"])


@pytest.mark.parametrize("said, rule", [
    ("Employees of group companies will be ignored.", "out"), ("Staff of sister concerns shall be disregarded.", "out"), ("The staff of the parent company or subsidiaries is ineligible.", "out"),
    ("Only employees on the direct rolls of the bidder, and not of its group companies, count.", "out"), ("The bidder may have subsidiary companies. Their staff shall not be counted.", "out"),
    ("Employees of group companies need a separate annexure.", "ask"), ("Staff of subsidiaries shall also be considered.", ""), ("The bidder must have 100 employees.", "")])
def test_r8_words_about_related_companies_and_staff_are_never_passed_over(said, rule):
    assert staff.staff_of_others({"pq_criteria": [{"requirement": said}]})[0] == rule


def test_r9_a_recorded_degree_carries_the_degree_and_nothing_else():
    from backend.app.qualify.policy import enforce_part
    proof = [{"id": "E1", "quote_verified": True, "extracted_by": "pms_record", "values": {"recorded_degree": True}}]
    ask = lambda name, kind: enforce_part({"part": name, "check_type": kind, "verdict": MEETS, "evidence_ids": ["E1"]}, proof)["verdict"]  # noqa: E731
    assert ask("Project Manager: degree", "staff_roles") == MEETS
    assert ask("Project Manager: years of experience", "staff_roles") == PARTIAL and ask("ISO: degree", "certification") == PARTIAL


# ---------------------------------------------------------------- finished rows of another author (integration/STAFF_RUN_CONTRACT.md)

def test_a_row_with_a_number_of_people_and_a_role_is_checked_for_both(tmp_path):
    both = {"requirement": "The bidder must have at least 100 employees on its payroll and a Project Manager", "stage": "bid", "category": "personnel", "evidence_required": "CVs",
            "personnel": [{"role": "employee", "count": 100}, {"role": "Project Manager", "count": 1}]}
    got = _scored(tmp_path, both, payroll=160, register=200, people=[manager()])["criteria"][0]
    assert got["verdict"] == MEETS and {p["part"].split(":")[0] for p in got["parts"]} >= {"Project Manager"} and any(p["part"].startswith("At least 100") for p in got["parts"])
    assert _scored(tmp_path, both, payroll=60, register=200, people=[manager()])["criteria"][0]["verdict"] == PARTIAL
    assert _scored(tmp_path, both, payroll=160, register=200)["criteria"][0]["verdict"] == PARTIAL


@pytest.mark.parametrize("said", ["employees are needed", "Forty employees are needed", "Staff strength"])
def test_a_number_that_stands_only_beside_the_role_is_read(tmp_path, said):
    row_ = {"requirement": said, "stage": "bid", "category": "personnel", "personnel": [{"role": "employee", "count": 40}]}
    assert _scored(tmp_path, row_, payroll=60)["criteria"][0]["verdict"] == MEETS
    assert _scored(tmp_path, row_, payroll=30)["criteria"][0]["verdict"] != MEETS


@pytest.mark.parametrize("role", ["proposed team", "key personnel", "Team structure", "Project team", "key experts"])
def test_a_team_without_positions_is_judged_by_a_person(tmp_path, role):
    lead = {"designation": "TEAM LEADER", "cvs": [cv_text("Team Leader", "Jan 2012")]}
    row_ = {"requirement": "Quality of the proposed team", "stage": "scoring", "category": "personnel", "max_marks": 10, "evidence_required": "CVs", "personnel": [{"role": role, "count": None}]}
    got = _scored(tmp_path, row_, people=[lead])["criteria"][0]
    assert (got["verdict"], got["proven_marks"], got["needs_person_marks"]) == (UTV, 0, 10)


@pytest.mark.parametrize("words, every", [("A person holding CEH and CISA", True), ("A person holding CEH, CISA", True), ("A person holding CEH or CISA", False), ("any one of CEH, CISA", False), ("a security expert", True)])
def test_a_list_of_certificates_asks_each_unless_the_tender_says_or(words, every):
    ctx = Ctx(staff.OwnStaff(PMS([])), QualifyLLM(enabled=False, unguarded="test"), BID, {})
    [(_, asks, _, _)] = staff._roles(ctx, {"requirement": words, "personnel": [{"role": "Security Officer", "certifications": ["CEH", "CISA"]}]})
    assert asks.get("certificate" if every else "certificate_any") == {"CEH", "CISA"} and ("certificate_any" in asks) is not every


@pytest.mark.parametrize("words, rule", [
    ("employees of the bidder; staff of sister companies are not considered", "out"), ("Only own payroll; no group company staff", "out"), ("excludes subsidiaries", "out"), ("group companies count too: they shall be considered", ""),
    ("own payroll", "ask"), ("not only the bidder but also its group companies", "ask")])
def test_the_words_a_row_carries_on_whose_staff_counts(words, rule):
    assert staff.words_on_staff(words)[0] == rule


def test_each_row_goes_by_its_own_words_on_whose_staff_counts():
    someone = manager(company="Fintech")
    open_, shut = {**row(1), "who_counts": None, "who_counts_silent": True}, {**row(2), "who_counts": "staff of group companies are not considered", "who_counts_silent": False}
    pms = staff.OwnStaff(PMS([someone]))
    ctx = Ctx(pms, QualifyLLM(enabled=False, unguarded="test"), BID, {})
    for r, verdict in ((open_, MEETS), (shut, UTV), (open_, MEETS)):
        ctx.staff_rows, ctx._staff_plans = [r], {}
        pms.for_row(r)
        bag = EvidenceBag(r["id"])
        assert finalize(r, staff.check_roles(ctx, r, bag), bag.items)["verdict"] == verdict


# ---------------------------------------------------------------- re-check of b1f72f1: only what is known to say it counts, everything else stays open

def _ten(words, role="Project Manager", since="Jan 2025", extra="Clerk, Trial Labs (Jan 2010 - Dec 2024)", **more):
    asks = {**row(role=role, years=10, more=more), "requirement": words}
    return judge([{"designation": role.upper(), "cvs": [cv_text(role, since, extra=extra)]}], asks)[0]


@pytest.mark.parametrize("words", [
    "Project Manager with 10 years of experience as Project Manager", "Project Manager with 10 years of experience in the role", "Project Manager with 10 years of experience in project management", "Project Manager with 10 years of relevant experience",
    "Project Manager with 10 years of IT experience", "Project Manager with total 10 years of experience, of which 5 years as Project Manager", "The person must have worked as Project Manager for at least 10 years",
    "Project Manager, minimum 10 years post-qualification experience", "Project Manager who has managed at least 3 e-governance projects and has 10 years of experience",
    # own wordings
    "Project Manager having ten (10) years experience in a similar position", "Project Manager: 10+ yrs in PMO of government departments", "Project Manager with 10 years hands-on experience", "10 years' experience as a Project Manager",
    "Project Manager with 10 years experience after graduation", "Project Manager with 10 years of managerial experience", "Project Manager with 10 years of experience, handled two similar projects", "Project Manager with experience in the last 10 years",
    "Project Manager, senior level"])
def test_r13_years_that_the_tender_ties_to_something_are_not_shown_by_any_job(words):
    assert _ten(words)["verdict"] != MEETS, words


def test_r13_years_of_any_work_and_years_under_the_title_do_count():
    assert _ten("Project Manager with minimum 10 years of total work experience")["verdict"] == MEETS
    got = _ten("Project Manager with 10 years of experience as Project Manager", since="Jan 2014", extra="")
    assert got["verdict"] == MEETS and "12.1 years in jobs with this title" in got["explanation"]


@pytest.mark.parametrize("words, role, more", [
    ("The bidder must have 10 staff with CISA", "staff", {}), ("At least 10 employees holding CISA certification", "employees", {}), ("10 employees on its payroll with CISA", "employees", {}),
    ("10 staff with CISA", "employee", {"certifications": ["CISA"]}), ("10 employees on its payroll with CISA", "employee", {"certifications": ["CISA"]}),
    ("10 employees on its payroll", "employee", {"certifications": ["CISA"]}), ("10 employees on its payroll", "employees", {"certifications": ["Example Maker Certified Expert"]}),
    ("At least 10 persons on the rolls of the company who are CEH", "persons", {}), ("Not less than 10 employees, each PMP certified, on its payroll", "employees", {})])
def test_r14_a_certificate_asked_of_a_number_of_people_never_gets_lost(tmp_path, words, role, more):
    got = _scored(tmp_path, {"requirement": words, "stage": "bid", "category": "personnel", "personnel": [{"role": role, "count": 10, **more}]}, payroll=160, register=200)["criteria"][0]
    assert got["verdict"] != MEETS and any("shown for 0 of 10" in g or "a person decides which certificates count" in g for g in got["gaps"])


@pytest.mark.parametrize("words, any_", [
    ("B.E./B.Tech, CISA and CISSP certified", False), ("any graduate, with CISA and CISSP", False), ("CISA in force on or before the bid date and CISSP", False), ("CISA and CISSP / CISM", False), ("either sex, CISA, CISSP", False),
    ("one manager with CISA, CISSP", False), ("CISA, CISSP as applicable or relevant", False), ("CISA & CISSP", False), ("CISA or CISSP", True), ("CISA/CISSP", True), ("CISA, CISSP or CISM", True), ("any one of the following certifications: CISA, CISSP", True),
    ("CISA certified or CISSP certified", True)])
def test_r15_any_of_is_read_only_between_the_names_or_right_before_them(words, any_):
    names = {m for m in ("CISA", "CISSP", "CISM") if m in words}
    assert staff._any_of(names, {"requirement": words}) is any_


NEXT_LINE = ["Project Manager: Ravi Shah", "Project Manager - Ravi Shah", "Project Manager for client: Ravi Shah", "Under Project Manager", "Supported Project Manager, clients", "Project Manager was my superior",
             "Project Manager, Ravi Shah", "Project Manager (Ravi Shah)", "Escalated issues to Project Manager", "Project Manager at client side was Ravi", "With Project Manager", "Project Manager and me", "Acting for Project Manager"]
SAME_LINE = ["Sales Officer under Project Manager, Virtual Galaxy", "Sales Officer, Virtual Galaxy, Project Manager Ravi Shah", "Office of the Project Manager, Clerk", "Project Manager (Trainee)", "Project Manager certification course, Example Institute",
             "Clerk to Project Manager", "Secretary / Project Manager office", "Project Manager: Ravi Shah", "Junior to Project Manager", "Internship as Project Manager"]


@pytest.mark.parametrize("job", [*(f"{who}\n{line}" for line in NEXT_LINE for who in (SALES, "Virtual Galaxy Infotech Ltd (Jan 2012 - Present)\nSales Officer")), f"{SALES}\nTeam Lead: Ravi\nProject Manager, Ravi Shah",
                                 *(f"{line} (Jan 2012 - Present)" for line in SAME_LINE)])
def test_r16_every_dated_job_has_one_title_and_it_must_be_the_role(job):
    assert judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs("Asha", job)]}], row(years=5))[0]["verdict"] != MEETS


@pytest.mark.parametrize("job", ["Working with Virtual Galaxy as Project Manager since Jan 2012", "Project Manager | Virtual Galaxy | Jan 2012 - Present", "1. Virtual Galaxy Infotech Ltd, Project Manager, 01/2012 to till date", "Senior IT Project Manager, Virtual Galaxy (Jan 2012 - Present)",
                                 "Organisation: Virtual Galaxy\nDesignation: Project Manager\nDuration: Jan 2012 - Present", "Project Manager - IT Infrastructure\nVirtual Galaxy Infotech Ltd\nJan 2012 - Present"])
def test_r16_the_usual_ways_to_write_a_job_are_still_read(job):
    assert judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs("Asha", job)]}], row(years=5))[0]["verdict"] == MEETS


@pytest.mark.parametrize("words", ["2 IT professionals certified in ITIL", "2 IT consultants", "2 IT professionals such as developers and testers", "2 technical experts in GIS", "2 technical manpower with MCA/B.Tech in the field of AI", "2 civil graduates engineers",
                                   "2 IT professionals posted at Delhi", "2 technically qualified persons for data centre work", "2 mechanical graduates", "2 IT professionals of Indian nationality", "2 IT professionals (5 years experience)", "2 postgraduates", "2 chartered accountants", "2 drivers", "2 women employees"])
def test_r19_what_stands_behind_the_people_is_a_further_condition(tmp_path, words):
    got = _educated(tmp_path, "BE(IT)", "BE(IT)", requirement=f"The bidder must have at least {words} on its payroll", personnel=[{"role": "employees", "count": 2}])
    assert got["verdict"] != MEETS


@pytest.mark.parametrize("words", ["100 employees with 5 years of experience on its payroll", "100 employees trained in cyber security", "100 employees who speak Marathi"])
def test_r19_a_plain_headcount_with_a_condition_is_not_met_by_the_number(tmp_path, words):
    assert _scored(tmp_path, {"requirement": f"The bidder must have at least {words}", "stage": "bid", "category": "manpower_strength", "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0]["verdict"] != MEETS


@pytest.mark.parametrize("words", ["100 employees on its payroll", "100 employees on the rolls of the company as on the date of bid submission", "100 regular employees in India", "100 (one hundred) employees on its own payroll as on 31.12.2025"])
def test_r19_words_that_ask_nothing_more_do_not_stop_a_headcount(tmp_path, words):
    assert _scored(tmp_path, {"requirement": f"The bidder must have at least {words}", "stage": "bid", "category": "manpower_strength", "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0]["verdict"] == MEETS


@pytest.mark.parametrize("text", ["This is to certify that the above is eligible for the PMP examination\n05.05.2024", "This certifies that the above has earned 35 PDUs\nPMP exam prep\n05.05.2024", "PMP\nyour certification has been revoked\nCertification Number 123\n05.05.2024",
                                  "This is to certify that the above is a candidate for PMP\n05.05.2024", "Congratulations on starting PMP\n05.05.2024", "PMP handbook, certified copy\n05.05.2024"])
def test_r20_only_the_words_of_a_granted_certificate_count(text):
    assert not staff._is_award("Asha Example\n" + text)


def test_r20_a_certificate_may_speak_of_best_practice():
    assert staff._is_award("This is to certify that the above holds the PMP credential, best practice in project management")


@pytest.mark.parametrize("said", ["Employees of the parent company may be counted, but those of subsidiaries shall not.", "Staff of affiliates will not be evaluated.", "Staff of group companies may be counted up to 20 percent.", "Employees of sister concerns are allowed only if deputed."])
def test_r21_words_taken_in_on_terms_are_never_silent(said):
    assert staff.staff_of_others({"pq_criteria": [{"requirement": said}]})[0] in ("out", "ask") and staff.words_on_staff(said)[0] in ("out", "ask")


def test_r21_group_staff_with_prior_approval_warns():
    assert staff.words_on_staff("Employees of group companies may be counted with prior approval")[0] == "ask"


def test_r24_a_row_always_says_what_is_open(tmp_path):
    got = _scored(tmp_path, {"requirement": "Project staff as per the scope", "stage": "bid", "category": "personnel", "personnel": [{"role": "Project staff", "count": 20}]}, payroll=160)["criteria"][0]
    assert got["parts"] and got["gaps"] and got["verdict"] != MEETS
    ctx = Ctx(staff.OwnStaff(PMS([])), QualifyLLM(enabled=False), BID, {})
    assert staff.check_roles(ctx, {"requirement": "Project staff", "personnel": [{"role": "Project staff", "count": 20}]}, EvidenceBag("a"))[0]["verdict"] == UTV


# ---------------------------------------------------------------- decisions of 24 Dec on degrees: IT and technical staff, diplomas

@pytest.mark.parametrize("who", ["IT staff", "IT professionals", "IT manpower", "IT personnel"])
def test_it_people_are_shown_by_a_computing_degree_and_by_no_other_engineering_degree(tmp_path, who):
    ask = lambda *e: _educated(tmp_path, *e, requirement=f"The bidder must have at least 2 {who} on its payroll", personnel=[{"role": "employees", "count": 2}])  # noqa: E731
    assert ask("BE(IT)", "BSC(CS)")["verdict"] == ask("MCA", "BTECH(CSE)")["verdict"] == MEETS
    got = ask("BE(IT)", "BE(CIVIL)")
    assert got["verdict"] == PARTIAL and any("1 more have an engineering degree in another field: possible, a person decides" in g for g in got["gaps"])
    assert ask("BE(IT)", "GNIIT")["verdict"] == PARTIAL  # the tender does not speak of diplomas


@pytest.mark.parametrize("who", ["technical staff", "technical experts", "technically qualified persons"])
def test_technical_people_are_shown_by_any_engineering_or_computing_degree(tmp_path, who):
    ask = lambda *e: _educated(tmp_path, *e, requirement=f"The bidder must have at least 2 {who} on its payroll", personnel=[{"role": "employees", "count": 2}])  # noqa: E731
    assert ask("BE(CIVIL)", "MCA")["verdict"] == MEETS and ask("BE(CIVIL)", "BCOM")["verdict"] == PARTIAL


@pytest.mark.parametrize("words, second, meets", [
    ("2 IT professionals on its payroll. Diploma holders are also accepted", "GNIIT", True), ("2 IT staff with a degree or diploma in computer science on its payroll", "DIPLOMA(IT)", True), ("2 IT staff with degree/diploma in IT on its payroll", "POLY(CS)", True),
    ("2 IT staff with a degree in computer science on its payroll", "MCA", True), ("2 IT staff with a degree in computer science on its payroll", "DIPLOMA(IT)", False), ("2 IT staff with a degree or diploma in computer science on its payroll", "DIPLOMA(MECHANICAL)", False),
    ("2 IT staff on its payroll. Diploma holders are not accepted", "GNIIT", False), ("2 IT staff with a degree and a diploma in computer science on its payroll", "DIPLOMA(IT)", False), ("2 IT staff with a degree or diploma in computer science on its payroll", "DIPLOMA(IT) PURSUING", False),
    ("2 IT staff with MCA on its payroll", "BE(IT)", False), ("2 IT staff with a degree in marine science on its payroll", "BE(IT)", False), ("2 IT staff with a degree in computer science and 5 years of experience on its payroll", "BE(IT)", False),
    ("2 IT staff with a degree or diploma in computer science on its payroll", "MS-CIT", False)])
def test_a_diploma_counts_only_where_the_tender_takes_diplomas(tmp_path, words, second, meets):
    got = _educated(tmp_path, "MCA", second, requirement=f"The bidder must have at least {words}", personnel=[{"role": "employees", "count": 2}])
    assert (got["verdict"] == MEETS) is meets


# ---------------------------------------------------------------- every word is used by a check, known to ask nothing, or open (qualify/asked.py)

ROLE_ROWS = ["The bidder must propose 1 Project Manager with 10 years of experience", "One Project Manager having B.E. and 10 years of experience as Project Manager, PMP certified", "Project Manager: 10+ years of overall experience",
             "The proposed Project Manager shall have at least ten (10) years of total work experience. CVs to be submitted."]
HEAD_ROWS = ["The bidder must have at least 100 employees on its payroll", "Minimum of one hundred (100) employees on the rolls of the company as on the date of bid submission", "At least 100 IT professionals on its payroll as on 31.12.2025",
             "The bidder should have not less than 100 regular employees in India. HR certificate to be submitted."]
SOMETHING = ["Marathi", "married", "GIS", "banking", "local", "bilingual", "experienced-in-SAP", "17", "Nagpur-based", "ISO", "women", "armed", "senior-most", "IT", "certified", "below 45", "zorgled"]


def _with(text, word):
    """The word at every place between two words of the text."""
    parts = text.split(" ")
    return [" ".join([*parts[:n], word, *parts[n:]]) for n in range(1, len(parts) + 1)]


@pytest.mark.parametrize("text", ROLE_ROWS)
def test_no_word_put_into_a_role_row_is_dropped(text):
    person = {"designation": "PROJECT MANAGER", "education": ["BE(IT)"], "cvs": [cv_text("Project Manager", "Jan 2012")]}
    pms = PMS([person])
    pms.people[0]["full_name"] = "Asha Example"
    pms.docs["c"] = ({"id": "c", "file_name": "c.pdf", "document_type": "Certification", "employee_id": "p1"}, {"1": "Asha Example\nhas passed all requirements\nProject Management Professional PMP\nCertification number 12\n05.05.2024, valid until 04.05.2027"})
    asks = {**row(years=10, more={"certifications": ["PMP"]} if "PMP" in text else {}), "requirement": text}
    assert judge(None, asks, pms=pms)[0]["verdict"] == MEETS, text
    lost = [t for word in SOMETHING if not ("PMP" in text and word in ("certified", "IT")) for t in _with(text, word) if judge(None, {**asks, "requirement": t}, pms=pms)[0]["verdict"] == MEETS]
    assert not [t for t in lost if "CVs" not in t.partition("10) years of total work experience.")[2] or t.index(next(w for w in SOMETHING if w in t)) < t.index("CVs")], lost[:5]


@pytest.mark.parametrize("text", HEAD_ROWS)
def test_no_word_put_into_a_headcount_row_is_dropped(text):
    crit = {"requirement": text, "counted": [{"role": "employees", "count": 100}]}
    say = lambda c: staff.left_open(c, staff.kind_asked(c)) or (staff.kind_asked(c) or "").replace("IT professionals", "")  # noqa: E731  what is open, or a kind that needs proof of its own
    assert say(crit) == ""
    lost = [t for word in SOMETHING for t in _with(text, word) if not say({**crit, "requirement": t}) and not staff.certified_asks({**crit, "requirement": t})]
    assert not [t for t in lost if "HR certificate" not in t or t.index(next(w for w in SOMETHING if w in t)) < t.index("HR certificate")], lost[:5]


@pytest.mark.parametrize("role, tail", [
    ("GIS Expert", "10 years of GIS experience"), ("GIS Expert", "10 years of experience in GIS"), ("Security Expert", "10 years experience in security"), ("Project Manager", "10 years of project experience"), ("Project Manager", "10 years of experience, all in banking software"),
    ("Project Manager", "10 years of experience with GIS systems"), ("Project Manager", "10 years of experience and all of it in e-governance"), ("Project Manager", "10 years of experience. The experience must be in banking"),
    ("Project Manager", "120 months of experience as Project Manager"), ("Project Manager", "a decade of experience as Project Manager"), ("Project Manager", "fifteen years as Project Manager"), ("Project Manager", "10 years of experience and must speak Marathi"),
    ("Project Manager", "10 years of experience, age below 45"), ("Project Manager", "one decade as Project Manager"), ("Project Manager", "one hundred and twenty months as Project Manager"), ("Project Manager", "10 years of experience and a driving licence")])
def test_r25_the_words_around_the_years_are_kept(role, tail):
    for years in (10, None):
        asks = {**row(role=role, years=years), "requirement": f"The bidder must propose 1 {role} with {tail}"}
        short = {"designation": role.upper(), "cvs": [cv_text(role, "Jan 2025", extra="Clerk, Trial Labs (Jan 2008 - Dec 2024)")]}
        assert judge([short], asks)[0]["verdict"] != MEETS, (years, tail)


TITLE = "Example Mills (Jan 2010 - Dec 2010)\nProject Manager\nVirtual Galaxy Infotech Ltd (Jan 2011 - Present)\n"


@pytest.mark.parametrize("job", [TITLE + "Selling cloth", TITLE + "Sales Officer (Trainee)", TITLE + "Reports: Head Clerk", "Project Development Manager, Virtual Galaxy (Jan 2011 - Present)", "Project Office Manager, Virtual Galaxy (Jan 2011 - Present)",
                                 "Clerk\nExample Mills (Jan 2011 - Present)\nProject Manager\nVirtual Galaxy Infotech Ltd (Jan 2010 - Dec 2010)"])
def test_r27_years_in_the_role_need_a_title_that_can_belong_to_no_other_job(job):
    asks = {**row(years=10), "requirement": "The bidder must propose 1 Project Manager with 10 years as Project Manager"}
    assert judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs("Asha", job)]}], asks)[0]["verdict"] != MEETS


def test_r27_a_clear_layout_still_counts_the_years():
    asks = {**row(years=10), "requirement": "The bidder must propose 1 Project Manager with 10 years as Project Manager"}
    job = "Project Manager\nVirtual Galaxy Infotech Ltd (Jan 2012 - Present)\nProject Manager\nExample Mills (Jan 2010 - Jan 2012)"
    assert judge([{"designation": "PROJECT MANAGER", "cvs": [_jobs("Asha", job)]}], asks)[0]["verdict"] == MEETS


@pytest.mark.parametrize("words", ["100 employees on its payroll. All of them must be engineers.", "100 employees at the time of bidding with security clearance", "100 employees as on 31.12.2025 having 5 years of experience each", "100 employees as on the bid date with ITIL training",
                                   "100 employees on its payroll. Each must hold a degree in computer science.", "100 employees on its payroll continuously for the last 3 years", "100 employees on its payroll; half of them in Nagpur"])
def test_r29_a_condition_behind_a_date_or_in_the_next_sentence_is_kept(tmp_path, words):
    assert _scored(tmp_path, {"requirement": f"The bidder must have at least {words}", "stage": "bid", "category": "manpower_strength", "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0]["verdict"] != MEETS


def test_a_step_of_a_headcount_earns_marks_only_as_a_row_that_is_met(tmp_path):
    row_ = {"id": "ST-1", "stage": "scoring", **HEADS}
    ctx = Ctx(staff.OwnStaff(PMS([])), QualifyLLM(enabled=False), BID, {})
    part_ = {"part": "At least 100 employees", "check_type": "personnel", "verdict": MEETS, "evidence_ids": ["E1"], "payroll_shown": 103, "gaps": []}
    verdict = {"verdict": MEETS, "parts": [part_], "evidence": [{"id": "E1", "quote_verified": True, "extracted_by": "pattern"}], "explanation": ""}
    seen = []
    says = lambda answer: lambda _ctx, crit: (seen.append(crit["requirement"]), {"verdict": answer})[1]  # noqa: E731
    marks = lambda judge_: (lambda g: (g["proven_marks"], g["possible_marks"], g["verdict"]))(staff.with_marks(ctx, row_, verdict, [], judge_))  # noqa: E731
    assert marks(says(MEETS)) == (5, 0, PARTIAL) and seen == ["The bidder must have at least 103 employees on its payroll"]
    assert marks(says(UTV)) == marks(None) == marks(lambda *_: 1 / 0) == (0, 5, UTV)


@pytest.mark.parametrize("words", ["The Project Manager should be MCA", "Project Manager, MCA", "The Project Manager must hold MCA. CVs to be submitted"])
def test_a_degree_only_the_sentence_names_is_asked_and_be_is_a_word(words):
    asks = {**row(), "requirement": words}
    assert judge([_graduate("BE(IT)")], asks)[0]["verdict"] != MEETS and judge([_graduate("MCA")], asks)[0]["verdict"] == MEETS


@pytest.mark.parametrize("words, meets", [
    ("The bidder must have at least 100 employees on its payroll. Staff of group companies shall not be considered.", True), ("The bidder must have at least 100 employees on its payroll, excluding subsidiaries", True),
    ("The bidder must have at least 100 employees on its payroll, not of group companies and all of them engineers", False), ("The bidder must have at least 100 employees on its payroll. Staff of group companies shall not be considered and each must speak Marathi.", False),
    ("The bidder must have at least 100 employees on its payroll. Employees of the parent company shall not be counted unless on site in Nagpur.", False)])
def test_another_condition_in_a_sentence_about_group_companies_is_kept(tmp_path, words, meets):
    got = _scored(tmp_path, {"requirement": words, "stage": "bid", "category": "manpower_strength", "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0]
    assert (got["verdict"] == MEETS) is meets, got["gaps"]


@pytest.mark.parametrize("tail, meets", [(". One person may hold more than one role.", True), (". The same person may hold more than one role and must speak Marathi.", False), (". Experience in group companies shall not be counted", True), (". Experience in group companies in banking shall be counted", False)])
def test_another_condition_in_a_sentence_about_one_person_or_group_experience_is_kept(tail, meets):
    asks = {**row(years=10), "requirement": f"The bidder must propose 1 Project Manager with 10 years of experience{tail}"}
    assert (judge([manager()], asks)[0]["verdict"] == MEETS) is meets


# ---------------------------------------------------------------- review of 55e9b7e: the words ON the lists of asked.py must do no harm either

def _reads(text, role="Project Manager", others=(), **kw):
    return asked.role(text, role, 1, None, list(others), [], **kw)


HARMLESS_TIES = {"minimum", "min", "least", "total", "overall", "years", "year", "yrs", "yr", "experience", "experiences", "exp", "work", "working", "total"}


@pytest.mark.parametrize("tie", ["in", "with", "as", "at", "for", "of", "under", "from", "not in", "in the same", "in such a", "in a", "with the"])
def test_no_word_of_the_lists_behind_years_and_a_preposition_is_read_as_nothing(tie):
    for word in sorted((asked.NOTHING | asked.PLAIN | set(asked._YEARS.split())) - HARMLESS_TIES):
        got = _reads(f"The bidder must propose 1 Project Manager with 10 years of experience {tie} {word} zone")
        assert got["field"] or got["unread"] or got["projects"], (tie, word)
        if word in {"role", "roles", "position", "positions", "post", "posts"} or word in asked._GRAMMAR.split():
            continue  # 'in the role' ties the years to the title; a word of grammar alone is no thing they could be tied to
        got = _reads(f"The bidder must propose 1 Project Manager with 10 years of experience {tie} {word}")
        assert got["field"] or got["unread"] or got["in_role"] or got["projects"], (tie, word)


@pytest.mark.parametrize("word", ["group", "holding", "associate", "associates", "affiliate", "parent", "sister", "one person", "same person", "subsidiary", "group companies", "parent company", "holding company", "substitute", "replacement", "submit", "enclose", "undertaking",
                                  "annexure", "form", "project", "signed by the authorised signatory", "in Form T-7", "for the execution of the project", "to this effect"])
def test_a_condition_in_a_sentence_with_a_word_of_a_class_is_kept(tmp_path, word):
    for text in (f"The Project Manager must speak Marathi, {word}", f"The {word} Project Manager must speak Marathi", f"The Project Manager {word} must speak Marathi and hold a licence"):
        assert _reads(text)["unread"] or _reads(text)["projects"], text
    for text in (f"The bidder must have at least 100 employees on its payroll, {word}, who speak Marathi", f"The bidder must have at least 100 employees on its payroll. The {word} must speak Marathi"):
        assert "Marathi" in staff.left_open({"requirement": text, "counted": [{"role": "employees", "count": 100}]}, None), text


@pytest.mark.parametrize("words", [
    "The bidder must propose 1 Project Manager holding a valid driving licence", "The Project Manager holding 10 years of experience in banking must be proposed", "One person speaking Marathi must be proposed as Project Manager",
    "The Project Manager must have handled a group of 50 engineers", "The Project Manager must speak Marathi and be from the bidder or its parent company", "The Project Manager must have 10 years of experience in banking, in the bidder or its group companies",
    "The Project Manager must have relevant experience, enclose CV", "The Project Manager must be a member of a professional body", "The Project Manager must not be named in another tender"])
def test_r33_no_sentence_is_skipped(words):
    assert judge([manager()], {**row(), "requirement": words})[0]["verdict"] != MEETS


@pytest.mark.parametrize("words", ["a Project Manager and a Team Lead with 20 years of experience", "a Team Lead and a Project Manager with 20 years of experience", "a Project Manager, a Team Lead with 20 years of experience", "a Project Manager / Team Lead with 20 years of experience",
                                   "1 Project Manager (1 No.) & 2 Team Leads having 20 years of experience", "a Project Manager and a Team Lead, each with 20 years of experience", "with 20 years of experience a Project Manager and a Team Lead"])
def test_r34_a_condition_behind_roles_that_are_joined_belongs_to_each(words):
    for role, other in (("Project Manager", "Team Lead"), ("Team Lead", "Project Manager")):
        assert _reads(f"The bidder must propose {words}", role, [other])["total"] == 20, (words, role)
    assert _reads("a Project Manager with 5 years of experience and a Team Lead with 20 years of experience", "Project Manager", ["Team Lead"])["total"] == 5


@pytest.mark.parametrize("words", ["CISA certified, with 10 years of experience in CISA", "with 10 years as CISA holder", "CISA certified for 10 years", "with CISA since 10 years"])
def test_r36_years_beside_a_certificate_are_not_years_of_any_work(words):
    got = asked.role(f"The bidder must propose 1 Project Manager, {words}", "Project Manager", 1, None, [], ["CISA"], asked.CERTIFICATE)
    assert got["field"] and not got["total"]


@pytest.mark.parametrize("words, marks, years, unread", [("Project Manager - years of experience: 20", {20.0}, 0, True), ("Project Manager with 10 years of experience: 4", {4.0}, 10, False), ("Project Manager with 10 years of experience: 4", {5.0}, 10, True),
                                                         ("Project Manager with 10 years of experience - 4 marks", {4.0}, 10, False), ("Project Manager, minimum age: 4", {4.0}, 0, True),
                                                         ("Project Manager (≥10 yrs, ≥2 eGovernance projects): 4", {4.0}, 10, False)])
def test_r37_a_number_is_taken_as_marks_only_when_it_is_the_marks(words, marks, years, unread):
    got = _reads(words, marks=marks)
    assert got["total"] == years and bool(got["unread"]) is unread


@pytest.mark.parametrize("words, marks, need", [("Project Manager, projects: 5", {5.0}, 5), ("Project Manager with 2 projects: 5", {5.0}, 2), ("Project Manager, 10 years, projects handled: 5", {5.0}, 5)])
def test_r37_the_number_of_projects_is_not_taken_as_marks(words, marks, need):
    assert [p["need"] for p in _reads(words, marks=marks)["projects"]] == [need]


# classes of wordings that ask nothing more, found on real rows of the development tenders (benchmark/open_words.py); each beside a condition that stays

ROLE_CLASSES = ["CV signed by the authorised signatory to be enclosed.", "Submit CV in Form T-7.", "CV to be submitted in the prescribed format.", "CVs duly attested by the HR head shall be attached as per Annexure XIII.",
                "Key personnel shall not be substituted after award without the prior written approval of the Authority.", "Any substitute shall be of equal or better qualification.", "The same person may not hold more than one role."]
HEAD_CLASSES = ["The bidder should submit an undertaking to this effect on its letterhead.", "Self-declaration duly signed by the authorised signatory to be enclosed.", "The most recent Provident Fund or ESI return shall be attached."]


@pytest.mark.parametrize("sentence", ROLE_CLASSES)
def test_a_known_class_of_sentence_does_not_keep_a_role_from_meets(sentence):
    asks = {**row(years=10), "requirement": f"The bidder must propose 1 Project Manager with 10 years of experience for the timely execution of the project. {sentence}"}
    got = judge([manager()], asks)[0]
    assert got["verdict"] == MEETS, got["gaps"]
    assert judge([manager()], {**asks, "requirement": asks["requirement"] + " He must speak Marathi."})[0]["verdict"] != MEETS
    assert judge([manager()], {**asks, "requirement": asks["requirement"][:-1] + " and Marathi."})[0]["verdict"] != MEETS


@pytest.mark.parametrize("sentence", HEAD_CLASSES)
def test_a_known_class_of_sentence_does_not_keep_a_headcount_from_meets(tmp_path, sentence):
    ask = lambda t, d: (lambda p: (p.mkdir(), _scored(p, {"requirement": t, "stage": "bid", "category": "manpower_strength", "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0])[1])(tmp_path / d)  # noqa: E731
    text = f"The bidder should have on its payroll not fewer than 100 employees overall for the proper execution of the Project. {sentence}"
    assert ask(text, "a")["verdict"] == MEETS, ask(text, "b")["gaps"]
    assert ask(text + " All are engineers.", "c")["verdict"] != MEETS and ask(text.replace("overall", "with ITIL"), "d")["verdict"] != MEETS


@pytest.mark.parametrize("sentence", ["A certificate of the Human Resources head together with the most recent Provident Fund or ESI return shall be attached.", "Appointment letters shall be furnished in support."])
def test_a_sentence_about_papers_leaves_no_word_unread(sentence):  # whether the paper is there is for the check of the proof
    assert staff.left_open({"requirement": f"The bidder must have at least 100 employees on its payroll. {sentence}", "counted": [{"role": "employees", "count": 100}]}, None) == ""


def test_a_list_of_other_positions_asks_nothing_of_this_one_and_is_named_unless_another_row_checks_it():
    words = "The bidder must propose a Project Manager, a Technical Architect, a GIS lead and a Test lead, each with not less than five (5) years of total experience"
    assert (_reads(words)["total"], _reads(words)["unread"]) == (5, [])
    assert _reads("The bidder must propose a Project Manager, a qualified engineer")["unread"]  # one title beside it can be a condition
    one = {**row(1, years=5), "requirement": words}
    alone = judge([manager()], one)[0]
    assert alone["verdict"] == PARTIAL and any("other positions named in this row are not checked: Technical Architect; GIS lead; Test lead" in g for g in alone["gaps"])
    rest = [{**row(n, role=r, years=5), "requirement": words} for n, r in enumerate(("Technical Architect", "GIS lead", "Test lead"), 2)]
    assert judge([manager()], one, *rest)[0]["verdict"] == MEETS


def test_either_kind_named_with_a_slash_is_enough(tmp_path):
    asks = {"requirement": "The bidder must have on its payroll at least 2 IT professionals/software developers", "personnel": [{"role": "IT professionals/software developers", "count": 2}]}
    assert _educated(tmp_path, "MCA", "BE(IT)", **asks)["verdict"] == MEETS and _educated(tmp_path, "MCA", "BA", **asks)["verdict"] != MEETS


@pytest.mark.parametrize("words", ["at each position", "required for the post", "in three shifts", "from the bidder company", "as key staff", "not on contract", "under the bidder"])
def test_a_preposition_that_is_left_ties_a_headcount(words):
    assert staff.left_open({"requirement": f"The bidder must have at least 100 employees on its payroll {words}", "counted": [{"role": "employees", "count": 100}]}, None)


@pytest.mark.parametrize("words, meets", [
    ("The bidder shall depute one qualified Project Manager having at least 10 years of work experience for the project", True), ("The bidder must propose a qualified Project Manager with MCA", True), ("Qualified Project Manager with 10 years of experience", True),
    ("The bidder must propose a qualified Project Manager", False), ("One qualified Project Manager for the project", False),  # nothing of its own: for a person
    ("The bidder must propose one Project Manager with 10 years of experience, qualified in PMP", False), ("The bidder must propose one Project Manager qualified in networking with 10 years of experience", False),
    ("The bidder must propose one technically qualified Project Manager with 10 years of experience", False), ("The bidder must propose one GIS qualified Project Manager with 10 years of experience", False),
    ("The bidder must propose one qualified and certified Project Manager with 10 years of experience", False), ("The bidder must propose one Project Manager with 10 years of experience, who must be qualified", False),
    ("The bidder must propose one qualified Marathi Project Manager with 10 years of experience", False)])
def test_qualified_right_before_a_role_asks_nothing_beyond_the_roles_own_requirements(words, meets):
    got = judge([_graduate("MCA")], {**row(), "requirement": words})[0]
    assert (got["verdict"] == MEETS) is meets, got["gaps"]


def test_a_qualified_role_without_requirements_names_the_word_as_open():
    got = judge([_graduate("MCA")], {**row(), "requirement": "The bidder must propose a qualified Project Manager"})[0]
    assert got["verdict"] == PARTIAL and any("qualified Project Manager" in g for g in got["gaps"])


def test_a_role_whose_requirement_stands_only_in_its_field_is_not_held_by_the_word():
    asks = {**row(more={"qualification": "MCA"}), "requirement": "The bidder must propose a qualified Project Manager"}
    assert judge([_graduate("MCA")], asks)[0]["verdict"] == MEETS and judge([_graduate("BCOM")], asks)[0]["verdict"] != MEETS


def test_qualified_people_of_a_headcount_still_need_a_degree(tmp_path):  # DECISIONS 21.4
    asks = {"requirement": "The bidder must have at least 2 qualified professionals on its payroll", "personnel": [{"role": "qualified professionals", "count": 2}]}
    assert _educated(tmp_path, "BE(IT)", "MCA", **asks)["verdict"] == MEETS and _educated(tmp_path, "BE(IT)", "BCOM", **asks)["verdict"] == PARTIAL


# ---------------------------------------------------------------- review of e6b4e56: a list holds for one stretch of a sentence, never for the sentence

CLASS_WORDS = sorted((asked.PAPERS | asked.REPLACING | asked.WHOSE) - {"not", "no", "be", "shall", "must", "never", "cannot", "experience", "most", "also"})


@pytest.mark.parametrize("text", ["must have 10 years {} experience, submit CV", "must have 10 years of {} experience and enclose copy of CV", "must have a {} certificate, enclose copy", "must have 10 years {} experience and shall not be replaced",
                                  "must have a {} background and shall not be substituted", "must be a {} and submit CV", "must have 10 years {} experience, no replacement without approval", "submit CV and must have {} skills", "must have {}, staff of group companies shall not be counted"])
def test_r40_no_word_of_a_class_is_dropped_outside_its_stretch(text):
    read = {word: _reads(f"The Project Manager {text.format(word)}") for word in CLASS_WORDS if "experience" in text or "certificate" in text or word not in asked.NOTHING}  # 'must be a bidder' says nothing of a person
    assert [w for w, got in read.items() if not (got["unread"] or got["field"])] == []


@pytest.mark.parametrize("words", ["100 human resources support staff on its payroll, submit PF returns", "100 employees with certificates, enclose copies", "100 employees with higher qualification, no replacement", "100 employees of the client department without replacement",
                                   "100 employees as per Annexure 5", "100 employees in the project", "100 employees holding certificates", "100 employees with approval of the authority and submit list"])
def test_r40_nor_in_a_headcount(words):
    assert staff.left_open({"requirement": f"The bidder must have at least {words}", "counted": [{"role": "employees", "count": 100}]}, staff.kind_asked({"requirement": f"The bidder must have at least {words}"}))


@pytest.mark.parametrize("words", [
    "The Project Manager, a civil engineer, a GIS specialist, must be proposed", "1 Project Manager, a graduate engineer, and a certified scientist", "The Project Manager must have experience as per Form T-7", "The Project Manager must work as per Annexure 5",
    "The Project Manager must have relevant certificates", "The Project Manager must have a certificate, enclose copy", "The Project Manager must have a human resources certificate, enclose copy", "The Project Manager must be head of human resources and submit CV",
    "The Project Manager must have 10 years of experience in the project", "The Project Manager must have 10 years of experience on the project", "The Project Manager must have a higher qualification and shall not be replaced"])
def test_r42_to_r45_must_not_be_met(words):
    assert judge([manager()], {**row(), "requirement": words})[0]["verdict"] != MEETS


@pytest.mark.parametrize("sentence", ["Submit relevant certificates.", "Copies of relevant documents shall be submitted.", "Enclose CV.", "The Project Manager shall not be replaced without prior written approval of the client.", "No replacement after award.",
                                      "CV and undertaking to be submitted in Form PQ-4.", "Staff of group companies shall not be counted."])
def test_the_stretches_themselves_ask_nothing(sentence):
    assert judge([manager()], {**row(years=10), "requirement": f"The bidder must propose 1 Project Manager with 10 years of experience. {sentence}"})[0]["verdict"] == MEETS


# ---------------------------------------------------------------- review of 18b0c91: a second paper asked beside the CV or the payroll return

PLAIN_ASK = "The bidder must propose 1 Project Manager with 10 years of experience"


@pytest.mark.parametrize("proof, words, held", [
    ("CVs", "", None), ("CVs of the key personnel", "", None), ("CVs in Form F-7", "", None), ("CVs (PQ Form 4 Part B)", "", None), ("Detailed and updated CV of the proposed Project Manager", "", None), ("CV as per Annexure XIII", "", None), ("Resume", "", None),
    ("CV or appointment letter", "", None), ("CVs and undertaking", "", None), ("CVs; self declaration", "", None), (None, ". Submit CV", None), ("CVs", ". Enclose CV in the prescribed format", None),
    ("CVs and HR certificate", "", None), ("HR certificate; CVs (PQ Form 4 Part B)", "", None), ("CVs of the key personnel", ". HR certificate to be submitted", None),
    ("CVs and HR certificate of the previous employer", "", "HR certificate of the previous employer"), ("CVs and appointment letters", "", "appointment letters"), ("CVs, relieving letters", "", "relieving letters"), ("CV/salary slip", "", "salary slip"),
    ("CV with ID proof", "", "ID proof"), ("CV + experience certificates", "", "experience certificates"), ("CV & PAN card", "", "PAN card"), ("CVs, certifications", "", "certifications"), ("CV and photograph", "", "photograph"), ("CV and a letter of the client", "", "letter of the client"),
    ("CVs of the key personnel", ". Submit appointment letters", "appointment letters"), ("CVs", ", enclose CV and copy of appointment letter", "appointment letter"),
    ("HR certificate", "", ""), ("notarised affidavit", "", "affidavit")])
def test_r46_a_cv_is_the_proof_only_where_no_other_paper_is_asked(proof, words, held):
    got = judge([manager()], {**row(years=10), "requirement": PLAIN_ASK + words, "evidence_required": proof})[0]
    assert (got["verdict"] == MEETS) is (held is None), (got["gaps"], got["verdict"])
    if held:
        assert got["verdict"] == PARTIAL and any("the tender's own proof is still to be added" in g and held in g for g in got["gaps"])


@pytest.mark.parametrize("proof, says", [("CVs and undertaking", "undertaking"), ("CV signed by the HR head", "CV signed by the HR head"), ("CVs duly attested by the candidate", "CV duly attested by the candidate")])
def test_r46_what_the_bidder_writes_or_signs_is_named_to_enclose(proof, says):  # DECISIONS 16
    got = judge([manager()], {**row(years=10), "requirement": PLAIN_ASK, "evidence_required": proof})[0]
    assert got["verdict"] == MEETS and (f"to arrange: {says}" if says.startswith("CV") else f"to enclose with the bid: {says}") in got["actions"]
    assert any("not seen on the CV on file" in r for r in got["review_reasons"]) is ("signed" in proof or "attested" in proof)


def test_r46_certificates_are_the_certificate_part_where_one_is_asked():
    crit = {"requirement": "x", "evidence_required": "CVs and certificates", "personnel": [{"role": "Engineer"}]}
    assert staff.cv_is_proof(crit, {"CISA"}) and not staff.cv_is_proof(crit) and not staff.cv_is_proof({**crit, "evidence_required": "CVs and experience certificates"}, {"CISA"})


@pytest.mark.parametrize("proof, words, own", [("EPF return", ". Submit self declaration", "self declaration"), ("EPF return and list of employees", "", "list of employees"), ("EPF return", "", None), ("PF challan or ESI return", "", None), ("latest EPF ECR for March 2026", "", None), (None, "", None),
                                               ("declaration by HR, CA or auditor", "", "declaration by HR"), ("undertaking on the bidder's letterhead", "", "undertaking on the bidder's letterhead"), ("latest PF or ESI return or appointment letters (p76)", "", None)])
def test_r47_a_headcount_names_the_papers_the_bidder_writes(tmp_path, proof, words, own):
    got = _heads(tmp_path, proof, words)
    assert got["verdict"] == MEETS and [a for a in got["actions"] if a.startswith("to enclose")] == ([f"to enclose with the bid: {own}"] if own else []), got["gaps"]


def _heads(tmp_path, proof, words=""):
    tmp_path.mkdir(exist_ok=True)
    return _scored(tmp_path, {"requirement": f"The bidder must have at least 100 employees on its payroll{words}", "stage": "bid", "category": "manpower_strength", "evidence_required": proof, "personnel": [{"role": "employees", "count": 100}]}, payroll=160, register=200)["criteria"][0]


JOINERS = [" and ", " with ", " along with ", ", ", "; ", " & ", "/", "\n", " + ", " together with ", " as well as ", " besides ", " (including "]
OTHERS = ["appointment letters", "salary slips", "relieving letter", "experience certificates", "ID proof", "Form 16", "Form 26AS", "declaration from the previous employer", "undertaking of the client", "list of projects certified by the client", "certificate of the labour department",
          "bank statement of salaries", "certificate from the statutory auditor", "letter issued by the department", "photograph", "self declaration attested by a notary"]


@pytest.mark.parametrize("cv_", ["CV", "CVs of the key personnel", "CV signed by the candidate", "CVs in Form F-7", "Detailed CV certified by the HR head"])
def test_r48_no_other_paper_beside_a_cv_is_lost(cv_):
    assert staff.cv_is_proof({**row(), "evidence_required": cv_})
    assert not [(j, o) for j in JOINERS for o in OTHERS for text in (f"{cv_}{j}{o}", f"{o}{j}{cv_}") if staff.cv_is_proof({**row(), "evidence_required": text})]


def test_r48_the_case_is_not_met(tmp_path):
    for proof in ("CV signed by the candidate and salary slips", "CV and declaration from the previous employer", "CV and Form 16"):
        assert judge([manager()], {**row(years=10), "requirement": PLAIN_ASK, "evidence_required": proof})[0]["verdict"] == PARTIAL


def test_r49_no_paper_of_somebody_else_beside_the_payroll_return_is_lost():
    crit = {"requirement": "at least 100 employees", "personnel": [], "also": True}
    for own in ("EPF return", "PF challan and undertaking", "latest ESI return"):
        assert not staff.proofs_asked({**crit, "evidence_required": own})["other"]
        assert not [(j, o) for j in JOINERS for o in OTHERS if not staff.proofs_asked({**crit, "evidence_required": f"{own}{j}{o}"})["other"]]


@pytest.mark.parametrize("proof", ["EPF return and certificate of the labour department", "EPF return with bank statement of salaries", "Certificate from the statutory auditor", "EPF return countersigned by the auditor"])
def test_r49_a_headcount_without_the_paper_of_somebody_else_is_not_met(tmp_path, proof):
    got = _heads(tmp_path, proof)
    assert got["verdict"] == PARTIAL and any("asked as proof and not shown" in g for g in got["gaps"])


@pytest.mark.parametrize("own", [True, False])
def test_an_hr_certificate_is_treated_alike_beside_a_cv_and_a_payroll_return(tmp_path, monkeypatch, own):
    monkeypatch.setattr(asked, "HR_CERTIFICATE_IS_OWN", own)
    role_ = judge([manager()], {**row(years=10), "requirement": PLAIN_ASK, "evidence_required": "HR certificate; CVs (PQ Form 4 Part B)"})[0]
    for n, got in enumerate((role_, _heads(tmp_path / "a", "HR certificate"), _heads(tmp_path / "b", "EPF return", ". HR certificate to be submitted"))):
        assert got["verdict"] == (MEETS if own else PARTIAL), n
        assert any("to enclose with the bid: HR certificate" in a for a in got["actions"]) is own
    assert not staff.cv_is_proof({**row(), "evidence_required": "CV and HR certificate of the previous employer"}) and not staff.cv_is_proof({**row(), "evidence_required": "CV and HR certificate countersigned by the auditor"})


def test_r50_the_payroll_return_of_a_mixed_row_is_the_headcounts_paper(tmp_path):
    both = {"requirement": "The bidder must have at least 100 employees on its payroll and a Project Manager", "stage": "bid", "category": "personnel", "evidence_required": "CVs and payroll return", "personnel": [{"role": "employee", "count": 100}, {"role": "Project Manager", "count": 1}]}
    assert _scored(tmp_path, both, payroll=160, register=200, people=[manager()])["criteria"][0]["verdict"] == MEETS
    assert not staff.cv_is_proof({**row(), "evidence_required": "CVs and payroll return"})


@pytest.mark.parametrize("proof", ["CVs to be submitted", "Submit CVs", "CVs shall be enclosed in the prescribed format", "CV duly signed and stamped by the authorised signatory", "CVs of the proposed team members, signed", "Copy of CV", "Curriculum Vitae (CV) of each expert", "CV in Annexure V format", "CV in Form No. 4", "CVs (PQ Form 4 Part B)", "CV as per Annexure-XIII"])
def test_r51_plain_ways_to_ask_for_a_cv(proof):
    assert staff.cv_is_proof({**row(), "evidence_required": proof})


@pytest.mark.parametrize("proof", ["CV with copies", "CV (with certificates)", "CV supported by documents", "CV or experience letters, and PAN", "CVs, signed by the auditor", "CV signed by previous employer", "CV certified by employer client", "CVs duly attested by the employer", "CV attested by the client",
                                   "CV and ITR Form V", "CV, form 12", "CV and Form No. 16"])
def test_r48_a_paper_that_is_not_named_clearly_holds_too(proof):
    assert not staff.cv_is_proof({**row(), "evidence_required": proof})


@pytest.mark.parametrize("proof", ["Copies of certificates", "Certificates", "Valid certificates of the staff", None])
@pytest.mark.parametrize("words, role", [("The bidder must have 2 staff with CISA", "staff"), ("The bidder must have at least 2 CISA certified professionals", "professionals"), ("At least 2 employees holding CISA certification", "employees")])
def test_r52_a_count_of_certified_people_is_met_by_their_certificates(tmp_path, words, role, proof):
    ask = {"requirement": words, "stage": "bid", "category": "personnel", "evidence_required": proof, "personnel": [{"role": role, "count": 2}]}
    for n, payroll in enumerate((160, None)):
        got = _with_cisa(tmp_path / str(n), ask, 2, payroll)
        assert got["verdict"] == MEETS, (payroll, got["gaps"])
        assert _with_cisa(tmp_path / f"{n}-one", ask, 1, payroll)["verdict"] == PARTIAL
        assert _with_cisa(tmp_path / f"{n}-none", ask, 0, payroll)["verdict"] == UTV  # the payroll return says nothing of certificates


def test_r52_another_paper_beside_the_certificates_still_holds(tmp_path):
    ask = {"requirement": "The bidder must have 2 employees on its payroll with CISA", "stage": "bid", "category": "personnel", "evidence_required": "Copies of certificates and appointment letters", "personnel": [{"role": "employees", "count": 2}]}
    assert any("appointment letters" in g for g in _with_cisa(tmp_path, ask, 2, 160)["gaps"])


def _with_cisa(tmp_path, ask, holders, payroll):
    tmp_path.mkdir(parents=True, exist_ok=True)
    make = PMS.__init__

    def filed(self, *a, **kw):
        make(self, *a, **kw)
        for k in range(holders):
            self.docs[f"d{k}"] = ({"id": f"d{k}", "file_name": f"d{k}.pdf", "document_type": "Certification", "employee_id": f"p{k + 1}"},
                                  {"1": f"{NAMES[k].title()}\nhas passed all requirements\nCertified Information Systems Auditor\nCISA\nCertification number 12\n05.05.2024, valid until 04.05.2027"})

    with pytest.MonkeyPatch.context() as m:
        m.setattr(PMS, "__init__", filed)
        return _scored(tmp_path, ask, payroll=payroll, people=[{"full_name": n.title(), "certifications": ["CISA"]} for n in NAMES[:2]], on_return=NAMES[:2])["criteria"][0]


COUNTED = [("The bidder must have 2 staff with CISA", "staff"), ("The bidder must have 2 employees on its payroll with CISA", "employees")]


@pytest.mark.parametrize("words, role", COUNTED)
def test_r54_another_paper_beside_a_count_of_certified_people_is_never_lost(tmp_path, words, role):
    ask = {"requirement": words, "stage": "bid", "category": "personnel", "personnel": [{"role": role, "count": 2}]}
    for n, other in enumerate(OTHERS):
        for k, proof in enumerate((f"Copies of certificates and {other}", other)):
            got = _with_cisa(tmp_path / f"{n}-{k}", {**ask, "evidence_required": proof}, 2, 160)
            assert got["verdict"] == PARTIAL and any("asked as proof and not shown" in g for g in got["gaps"]), proof


@pytest.mark.parametrize("words, role", COUNTED)
@pytest.mark.parametrize("proof, enclose", [("Certificates and undertaking", "undertaking"), ("CVs and certificates", "CVs"), ("CISA certificates", None), ("Copies of valid CISA certificates", None)])
def test_r54_the_bidders_own_papers_are_named_to_enclose(tmp_path, words, role, proof, enclose):
    got = _with_cisa(tmp_path, {"requirement": words, "stage": "bid", "category": "personnel", "evidence_required": proof, "personnel": [{"role": role, "count": 2}]}, 2, 160)
    assert got["verdict"] == MEETS and [a for a in got["actions"] if a.startswith("to enclose")] == ([f"to enclose with the bid: {enclose}"] if enclose else [])


@pytest.mark.parametrize("proof, enough", [("CV and CISA certificate", True), ("CVs and certificates", True), ("CV, copy of CISA certificate", True), ("CV and CISA/CEH certificates", False), ("CV and PMP certificate", False), ("CV and CISA certificate issued by the client", False), ("CV and certificates of the certified staff", True), ("CV and certificates of the clients", False), ("CV and certificate of employment", False), ("CV and CISA", True)])
def test_r55_the_name_of_a_certificate_with_a_part_of_its_own_is_covered(proof, enough):
    assert staff.cv_is_proof({**row(), "evidence_required": proof}, {"CISA"}) is enough
    assert not staff.cv_is_proof({**row(), "evidence_required": proof})


@pytest.mark.parametrize("paper", ["HR certificate", "HR certificate confirming staff on roll", "Certificate from the HR head of the bidder", "certificate of the human resources department on the company's letterhead", "HR certificate stating the number of employees", "HR certificate signed by the authorised signatory",
                                   "HR letter confirming the experience"])
def test_the_bidders_own_hr_certificate_is_his_to_enclose_and_the_facts_need_their_own_proof(tmp_path, paper):  # coordinator, 24 Dec; DECISIONS 16, 21, 22
    ask = {**row(years=10), "requirement": PLAIN_ASK, "evidence_required": f"{paper}; CVs"}
    got = judge([manager()], ask)[0]
    assert got["verdict"] == MEETS and any(a.startswith("to enclose with the bid: ") and "HR" in a.upper().replace("HUMAN RESOURCES", "HR") for a in got["actions"])
    assert judge([manager("Jan 2022")], ask)[0]["verdict"] != MEETS and judge([], ask)[0]["verdict"] == UTV  # the certificate states nothing the CV does not show
    assert judge([manager()], {**ask, "evidence_required": paper})[0]["verdict"] == PARTIAL  # and without a CV asked, a CV alone is not the proof
    heads = _heads(tmp_path / "a", paper)
    assert heads["verdict"] == MEETS and any(a.startswith("to enclose") for a in heads["actions"])
    short = _scored(tmp_path, {"requirement": "The bidder must have at least 200 employees on its payroll", "stage": "bid", "category": "manpower_strength", "evidence_required": paper, "personnel": [{"role": "employees", "count": 200}]}, payroll=160, register=300)["criteria"][0]
    assert short["verdict"] != MEETS


@pytest.mark.parametrize("paper", ["HR certificate of the previous employer", "HR certificate countersigned by the auditor", "certificate from the client's HR", "HR certificate issued by the labour department", "HR certificate attested by a notary", "HR certificates of the group companies", "HR certificate and salary slips"])
def test_an_hr_certificate_of_somebody_else_still_holds(tmp_path, paper):
    assert not staff.cv_is_proof({**row(), "evidence_required": f"CVs; {paper}"}) and _heads(tmp_path, paper)["verdict"] == PARTIAL


@pytest.mark.parametrize("words, noted", [("100 permanent employees on its payroll", True), ("100 full time regular employees on its payroll", True), ("100 employees permanently employed", True), ("100 employees on its payroll", False), ("100 full time employees on its payroll", False)])
def test_a_payroll_return_shows_permanent_staff_with_a_note(tmp_path, words, noted):  # coordinator, 24 Dec
    ask = lambda payroll, d: (lambda p: (p.mkdir(), _scored(p, {"requirement": f"The bidder must have at least {words}", "stage": "bid", "category": "manpower_strength", "evidence_required": "EPF return", "personnel": [{"role": "employees", "count": 100}]}, payroll=payroll, register=200)["criteria"][0])[1])(tmp_path / d)  # noqa: E731
    got = ask(160, "a")
    assert got["verdict"] == MEETS and (staff.NOT_PERMANENCE in got["review_reasons"]) is noted
    assert ask(60, "b")["verdict"] != MEETS  # the note changes nothing about the number
