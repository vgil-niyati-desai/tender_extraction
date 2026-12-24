"""Named roles against CVs and certificates (staff.py). Every person, CV and paper is made up; no model, no PMS."""
from __future__ import annotations

import json
from datetime import date

import pytest

from backend.app.kind_gate import gate, kinds as gate_kinds
from backend.app.qualify import link, pipeline, staff
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.policy import MEETS, PARTIAL, UTV, finalize

BID = date(2026, 2, 1)
ASKED = {"evidence_required": "CVs of the key personnel"}


def cv_text(title, since, degree="B.E. (Computer), Example University, 2006 - 2010", extra=""):
    return f"Curriculum Vitae\n{title}\nWork Experience\n{title}, Example Soft Pvt Ltd ({since} - Present)\n{extra}\nEducation\n{degree}\n"


class PMS:
    def __init__(self, people, papers=()):
        self.people, self.docs, self.reads = [], {}, []
        for n, p in enumerate(map(dict, people), 1):
            ids = []
            for k, text in enumerate(p.pop("cvs", [])):
                ids.append(f"cv{n}-{k}")
                self.docs[ids[-1]] = ({"id": ids[-1], "file_name": f"{ids[-1]}.pdf", "document_type": "Resume CV"}, {"1": text})
            self.people.append({"id": f"p{n}", "employee_code": f"E{n}", "full_name": f"Asha{n} Example", "company": "VGIL", "date_of_joining": "2015-01-01",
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


def judge(people, *rows, papers=(), pms=None):
    ctx = Ctx(staff.OwnStaff(pms or PMS(people, papers)), QualifyLLM(enabled=False, unguarded="test of the rules alone"), BID, {})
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


def test_certified_people_and_headcounts_of_the_staff_rows_count_fintech_and_say_so(tmp_path):
    people = [{"company": c, "certifications": ["Certified Ethical Hacker (CEH)"]} for c in ("VGIL", "Fintech", "Unknown")]
    asked = [{"id": "ST-1", "requirement": "At least 2 IT resources having CEH certification", "category": "personnel", "stage": "bid",
              "personnel": [{"role": "IT resources", "count": 2, "certifications": ["CEH"]}]}]
    got = _run(tmp_path, "staff_requirements", asked, people)
    assert "2 distinct people" in got["explanation"] and "100 VGIL and 5 Fintech" in got["explanation"]
    assert any("7 people on the staff register have no recorded employer" in r for r in got["review_reasons"])
    assert "1 distinct people" in _run(tmp_path, "pq_criteria", asked, people)["explanation"]  # the eligibility side stays as it was measured


def test_too_few_years_is_said_and_never_refuses():
    [got] = judge([manager("Jan 2020")], row(years=10))
    assert verdicts(got) == {"work in the role": MEETS, "years of experience": UTV} and got["verdict"] == PARTIAL
    assert any("add up to 6.1 years, 10 years are asked" in g for g in got["gaps"])


def test_two_cvs_that_disagree_the_shorter_one_counts_and_it_is_said():
    two = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2008"), cv_text("Project Manager", "Jan 2014")]}
    [got] = judge([two], row(years=10))
    assert got["verdict"] == MEETS and "12.1 years" in got["explanation"] and any("CVs differ" in r for r in got["review_reasons"])
    assert judge([two], row(years=15))[0]["verdict"] == PARTIAL


@pytest.mark.parametrize("paper, verdict", [
    ("Certificate\nAsha1 Example\nProject Management Professional (PMP)", MEETS),
    ("Certificate\nRavi Sample\nProject Management Professional (PMP)", PARTIAL),  # another person's
    ("Asha1 Example\nIntroduction to PMP, an online course", PARTIAL),  # a course
    ("Asha1 Example\nCertified Ethical Hacker (CEH)", PARTIAL),
])
def test_a_certificate_is_the_paper_itself_in_the_persons_own_name(paper, verdict):
    [got] = judge([manager(certifications=["PMP"])], row(years=10, qualification="PMP certified"), papers=[paper])
    assert got["verdict"] == verdict


def test_reporting_to_a_manager_is_not_being_one():
    text = "Work Experience\nReported to the Project Manager, Example Soft (Jan 2010 - Present)"
    [got] = judge([{"designation": "PROJECT MANAGER", "cvs": [text]}], row())
    assert got["verdict"] == UTV


def test_what_the_rules_cannot_read_stays_open_and_is_named():
    [got] = judge([manager()], row(years=10, more={"projects": "2 e-governance projects", "field_years": "3 years in SOC"}))
    assert got["verdict"] == PARTIAL and any("2 e-governance projects" in g for g in got["gaps"]) and any("3 years in SOC" in g for g in got["gaps"])
    [got] = judge([manager()], row(qualification="B.E. in Computer Science, full time"))
    assert got["verdict"] == PARTIAL and any("degree branch" in g for g in got["gaps"])


def test_assignment_fills_as_many_roles_as_it_can():
    a = lambda i, ok=True: {"person": {"id": i}, "shown": {"role": 1}, "open": {} if ok else {"years": "x"}, "review": []}  # noqa: E731
    got = staff.assign([("s1", [a("p1"), a("p2")]), ("s2", [a("p1")]), ("s3", [a("p1"), a("p3", False)])])
    assert {k: v["person"]["id"] for k, v in got.items()} == {"s1": "p2", "s2": "p1", "s3": "p3"}
    assert staff.assign([("s1", [a("p1", False), a("p2")])])["s1"]["person"]["id"] == "p2"  # who shows everything comes before who stands first


# ---------------------------------------------------------------- the whole run

def test_a_run_over_the_staff_block_uses_the_existing_pipeline_gate_and_link(tmp_path):
    rubric = {"tender_meta": {"final_submission_date": "01/02/2026"}, "pq_criteria": [{"id": "PQ-1", "requirement": "x", "stage": "bid"}],
              "staff_requirements": [row(1, years=10), row(2, "Business Analyst", stage="post_award"), row(3, "Test Lead", status="deleted"),
                                     {"id": "ST-4", "requirement": "At least 100 employees on its payroll", "stage": "scoring", "category": "manpower_strength"}]}
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps(rubric))
    llm = QualifyLLM(enabled=False, unguarded="test of the rules alone")
    out = pipeline.run(path, tmp_path / "run", pms=PMS([manager()]), llm=llm, block="staff_requirements")["verdicts"]
    got = {r["id"]: r for r in out["criteria"]}
    assert set(got) == {"ST-1", "ST-4"} and got["ST-1"]["verdict"] == MEETS and got["ST-1"]["check_types"] == ["staff_roles"]
    assert got["ST-4"]["check_types"] == ["personnel"]
    assert gate_kinds.pq_kinds(got["ST-1"]) == ["staff_roles"] and gate_kinds.pq_kinds(got["ST-4"]) == ["staff"]
    shut = gate.gate_pq(out)["criteria"][0]
    assert shut["verdict"] == UTV and shut["person_decides"] and shut["documents_found"]
    assert link.check_link(tmp_path / "run", path)["status"] == "current"
    rubric["pq_criteria"] = []
    path.write_text(json.dumps(rubric))
    assert link.check_link(tmp_path / "run", path)["status"] == "equivalent"  # another block changed, not this one
    rubric["staff_requirements"][0]["personnel"][0]["experience_years"] = 12
    path.write_text(json.dumps(rubric))
    assert link.check_link(tmp_path / "run", path)["status"] == "outdated"


def test_without_a_model_the_app_never_says_meets(tmp_path):
    path = tmp_path / "rubric.json"
    path.write_text(json.dumps({"tender_meta": {"final_submission_date": "01/02/2026"}, "staff_requirements": [row(years=10)]}))
    out = pipeline.run(path, tmp_path / "run", pms=PMS([manager()]), llm=QualifyLLM(enabled=False), block="staff_requirements")["verdicts"]
    assert out["criteria"][0]["verdict"] == UTV
    with pytest.raises(ValueError):
        pipeline.load_criteria({}, None, "commercial_terms")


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
