"""The last check of a Meets of a staff row (staff_last.py): only a whole and clear answer keeps it, and no other row ever comes to it. A stand-in model; all people are made up."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from backend.app.qualify import asked, cover, proof_check, relevance, staff, staff_last, stand

PAGE = "Asha Example Certified Information Systems Auditor valid until 04.05.2027"
CASE = {"id": "ST-1", "condition": "1 Project Manager with 10 years of experience as Project Manager and CISA", "bid_date": "2026-10-14",
        "row": {"checks": ["personnel"], "parts": [
            {"part": "Project Manager: work in the role", "explanation": "1 of 1 shown", "evidence": ["a"]},
            {"part": "Project Manager: years of experience", "explanation": "1 of 1 shown, 10 years asked (staff E1: 14.8 years in dated jobs up to 14.10.2026 (10 years asked))", "evidence": ["a"]},
            {"part": "Project Manager: years in this role", "explanation": "1 of 1 shown (staff E1: 14.8 years in jobs with this title up to 14.10.2026 (10 years asked))", "evidence": ["a"]},
            {"part": "Project Manager: certificate", "explanation": "1 of 1 shown", "evidence": ["b", "r"]},
            {"part": "Undertaking", "explanation": "to enclose", "evidence": [], "formality": True}]},
        "evidence": [{"id": "a", "paper": "cv.pdf", "type": "Resume CV", "page": 1, "quote": "Project Manager, Example Soft (Jan 2012 - Present)", "fact": "a dated job"},
                     {"id": "b", "paper": "cisa.pdf", "type": "Certification", "page": 1, "quote": "Certified Information Systems Auditor", "fact": "staff E1: certificate for CISA in the person's name"},
                     {"id": "r", "paper": "record", "page": None, "quote": "105 people on the staff register", "fact": "register"}],
        "pages": {"cv.pdf": {"1": "the whole CV"}, "cisa.pdf": {"1": PAGE}}}
PARTS = 3  # the finding on all years is implied by the one on the years in the role, the undertaking is no finding


def yes(n=PARTS, **more):
    return {"findings": [{"finding": i, "answer": "yes"} for i in range(1, n + 1)], "open": [], **more}


class Model:
    judge_model = "judge"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def json_call(self, purpose, system, user, **_):
        self.asked.append((purpose, user))
        return self.answer


def ask(answer, case=CASE):
    model = Model(answer)
    return staff_last.winner(SimpleNamespace(llm=model), case), model


def test_a_whole_clear_answer_keeps_it_and_the_question_holds_what_the_check_needs():
    got, model = ask(yes())
    assert got["stands"] and got["error"] is None and model.asked[0][0] == "staff_last"
    text = model.asked[0][1]
    assert "FINDING 3." in text and "FINDING 4." not in text and PAGE in text and "the whole CV" not in text  # a certificate is shown whole, a CV is not
    assert "staff register" not in text and "Undertaking" not in text and "years in this role" in text and "years in this role, and 10 years of experience in all" in text and "whatever the work" not in text and "in all" not in CASE["row"]["parts"][2]["part"]


@pytest.mark.parametrize("answer", [None, {}, [], "yes", {"findings": yes()["findings"]}, {"open": []}, yes(2), yes(4), {**yes(), "open": None}, {**yes(), "open": "none"}, {**yes(), "open": [""]}, {**yes(), "open": [None]},
                                    {"findings": [{"finding": 1, "answer": "yes"}] * 3, "open": []}, {"findings": [{"finding": True, "answer": "yes"}, *yes()["findings"][1:]], "open": []},
                                    {"findings": [{"finding": 1, "answer": "YES"}, *yes()["findings"][1:]], "open": []}, {"findings": [None, *yes()["findings"][1:]], "open": []}])
def test_no_answer_or_half_an_answer_keeps_nothing(answer):
    got, _ = ask(answer)
    assert not got["stands"] and got["error"]


@pytest.mark.parametrize("word", ["no", "unclear"])
def test_one_doubt_is_enough_and_is_named(word):
    answer = yes()
    answer["findings"][1] = {"finding": 2, "answer": word, "why": "another title"}
    got, _ = ask(answer)
    assert not got["stands"] and got["not_shown"] == ["Project Manager: years in this role, and 10 years of experience in all"] and got["why"] == ["another title"]
    got, _ = ask(yes(open=["speaks Marathi"]))
    assert not got["stands"] and got["not_shown"] == ["speaks Marathi"]


def test_the_lines_around_a_job_are_shown_also_over_the_page_break_and_without_a_phone_number():
    pages = {"1": "Work Experience\nPhone 98765 43210, a@example.org\nExample Soft\nProject Manager (Jan 2012 - Present)", "2": "First ten years as Clerk\nClerk (Jan 2012 - Dec 2020)\nMore\nTester, Other Ltd (Jan 2005 - Dec 2010)\nNot of this job"}
    case = {**CASE, "row": {"checks": [], "parts": [CASE["row"]["parts"][2]]}, "evidence": [{"id": "a", "paper": "cv.pdf", "page": 1, "quote": "Project Manager (Jan 2012 - Present)", "fact": "14.8 years in jobs with this title"}], "pages": {"cv.pdf": pages}}
    text = staff_last.question(case)[0]
    assert "First ten years as Clerk" in text and "Clerk (Jan 2012 - Dec 2020)" in text and "Example Soft" in text and "98765" not in text and "a@example" not in text and "Not of this job" not in text
    more = {"1": "x"}
    ctx = SimpleNamespace(doc=lambda i, pages=None, max_chars=0: ({}, {1: "x", 2: "y", 3: "z"}))
    evidence = {"evidence": [{"pms_doc_id": "d", "page": 1, "file_name": "cv.pdf", "fact": "a dated job in the CV"}]}
    staff_last.pages_beside(ctx, evidence, found := {"cv.pdf": more})
    assert found == {"cv.pdf": {"1": "x", "2": "y"}}


def test_a_finding_without_a_paper_is_refused_without_asking():
    case = copy.deepcopy(CASE)
    case["row"]["parts"][1]["evidence"] = []
    got, model = ask(yes(), case)
    assert not got["stands"] and got["not_shown"] == ["Project Manager: years of experience"] and not model.asked


def test_every_paper_is_looked_at_also_where_there_are_many():
    many = lambda n: {**CASE, "row": {"checks": [], "parts": [CASE["row"]["parts"][0], {"part": "staff", "explanation": "shown", "evidence": [f"c{i}" for i in range(n)]}]},  # noqa: E731
                      "evidence": [CASE["evidence"][0], *({"id": f"c{i}", "paper": f"paper{i}.pdf", "page": 1, "quote": f"line {i}.", "fact": "x"} for i in range(n))], "pages": {}}
    model = Model(None)
    model.json_call = lambda purpose, system, user, **_: model.asked.append(user) or yes(user.count("FINDING "))
    assert staff_last.winner(SimpleNamespace(llm=model), many(90))["stands"] and len(model.asked) == 3
    assert all(any(f"line {i}." in u for u in model.asked) for i in range(90)) and "work in the role" not in model.asked[1]
    model.json_call = lambda purpose, system, user, **_: {"findings": [{"finding": 1, "answer": "no", "why": "a course"}], "open": []} if "line 85." in user else yes(user.count("FINDING "))
    assert not staff_last.winner(SimpleNamespace(llm=model), many(90))["stands"]
    model.json_call = lambda purpose, system, user, **_: yes(user.count("FINDING "))
    assert not staff_last.winner(SimpleNamespace(llm=model), many(staff_last.MOST_TURNS * staff_last.MOST_LINES + 1))["stands"]


def test_a_row_without_a_finding_is_never_kept():
    assert not ask({"findings": [], "open": []}, {**CASE, "row": {"checks": [], "parts": [CASE["row"]["parts"][-1]]}})[0]["stands"]


@pytest.mark.parametrize("change", [lambda ps: ps[2].update(explanation="1 of 1 shown (staff E1: 9.9 years in jobs with this title (5 years asked))"), lambda ps: ps[2].update(part="Test Lead: years in this role"),
                                    lambda ps: ps[2].update(explanation="1 of 1 shown"), lambda ps: ps[2].update(explanation="staff E1: 14.8 years in jobs with this title; staff E2: 6.0 years in jobs with this title")])
def test_the_finding_on_all_years_is_left_out_only_where_the_other_reaches_the_same_number(change):
    case = copy.deepcopy(CASE)
    change(case["row"]["parts"])
    assert "years of experience in all, whatever the work" in staff_last.question(case)[0] and len(staff_last.question(case)[1]) == PARTS + 1


def test_the_count_on_the_staff_register_is_no_claim_and_the_kind_of_people_is_named():
    said = "105 on the staff register; the EPF ECR return (wage month Aug 2026) lists 110 members Counted as own staff: 100 VGIL and 5 Fintech on the staff register."
    demand, claim = staff_last._told({"part": "At least 100 employees", "explanation": said})
    assert demand == "At least 100 employees" and claim == "the EPF ECR return (wage month Aug 2026) lists 110 members."
    demand, claim = staff_last._told({"part": "At least 100 employees", "explanation": f"{said} The payroll return proves the number of people only. 3 of its 110 members were each matched; 2 of these are shown to be 'IT professionals' (2 asked)."})
    assert demand == "At least 2 IT professionals on the payroll" and "105" not in claim


def test_only_rows_of_the_staff_block_come_to_this_check(monkeypatch):
    came = []
    for name, module in (("staff", staff_last), ("proof", proof_check), ("cover", cover)):
        monkeypatch.setattr(module, "winner", lambda ctx, case, name=name: came.append(name) or {"stands": True})
    stand.by_kind(SimpleNamespace(staff_rows=[{"id": "ST-1"}]), CASE)
    stand.by_kind(SimpleNamespace(staff_rows=[]), CASE)
    stand.by_kind(SimpleNamespace(), CASE)
    stand.by_kind(SimpleNamespace(), {**CASE, "row": {"checks": ["turnover"], "parts": []}})
    assert came[0] == "staff" and "staff" not in came[1:] and came[1] == came[2]


@pytest.mark.parametrize("said, read", [
    ("100 employees, including technical and support staff. PAN card", "100 employees. PAN card"), ("100 employees including 10 engineers", None), ("100 employees, including technical staff, with experience including five Java developers", "100 employees with experience including five Java developers"), ("100 employees consisting of engineers", None), ("100 employees, including technical staff, each of them a graduate", "100 employees each of them a graduate"),
    ("The Project Manager must have 5 years including 2 in banking", None), ("Minimum 90 regular employees on the rolls", "Minimum 90 employees on the rolls"), ("90 permanent engineers", None), ("At least 100 employees as on 31.03.2026", "At least 100 employees"), ("At least 100 employees as on the date of bid submission", "At least 100 employees")])
def test_the_row_loses_only_words_that_ask_nothing(said, read):
    crit = {"id": "x", "requirement": said, "_types": ["personnel"]}
    assert staff.as_checked(crit)["requirement"] == (read or said) and crit["requirement"] == said


def test_a_date_stays_in_a_row_about_a_role():
    crit = {"id": "x", "requirement": "Project Manager with 10 years of experience as on 31.03.2026"}
    assert staff.as_checked(crit) is crit


@pytest.mark.parametrize("words, kind", [
    ("5 years of relevant experience", "work as a Test Lead, or the same kind of work"), ("minimum 5 years of experience in software testing", "experience in software testing"), ("2 e-governance projects", "e-governance projects"),
    ("5+ years of relevant experience in banking", "relevant experience in banking"), ("at least two projects for a state government", "projects for a state government")])
def test_the_second_question_asks_the_kind_and_no_number(words, kind):
    assert relevance._kind_only(words, "Test Lead") == kind


@pytest.mark.parametrize("words, told", [("5 years in e-governance", True), ("2 government projects", True), ("5 years of software testing", False), ("2 PSU projects", False)])
def test_what_government_work_is_is_told_only_where_it_is_asked(words, told):
    assert (relevance._GOVERNMENT in relevance._head(SimpleNamespace(tender={"title": "State e-governance portal"}), "Test Lead", "KIND", words)) is told


def test_what_stands_far_behind_the_last_job_is_not_its_work():
    lines = [(1, "Work Experience"), (1, "Tester, A Ltd (Jan 2010 - Jan 2012)"), (1, "tests"), (1, "Lead, B Ltd (Jan 2012 - Present)")] + [(1, f"line {n}") for n in range(100)]
    jobs = [{"page": 1, "quote": lines[1][1]}, {"page": 1, "quote": lines[3][1]}]
    assert max(relevance._blocks(lines, jobs)[1]) < 30
    assert max(relevance._blocks(lines[2:], jobs[1:])[0]) == len(lines) - 2  # a single job: nothing to compare with


@pytest.mark.parametrize("paper, kind", [("CVs and experience certificate from HR", "other"), ("experience certificates of the company HR", "other"), ("qualification certificates from HR", "other"), ("HR certificate confirming the experience", "own"), ("HR certificate", "own")])
def test_an_experience_certificate_is_no_paper_of_the_bidder(paper, kind):
    assert asked._kind_of_paper(paper.split(" and ")[-1], [])[0] == kind
    assert staff.cv_is_proof({"requirement": "1 Project Manager with 10 years of experience", "title": "Project Manager", "personnel": [], "evidence_required": f"CV and {paper.split(' and ')[-1]}"}) is (kind == "own")


@pytest.mark.parametrize("text, years, projects", [("Project Manager with 5 years of experience in e-governance projects", True, False), ("Project Manager with 5 years of experience and 2 e-governance projects", True, True), ("Project Manager with 5 years of experience in several e-governance projects", True, True)])
def test_years_in_projects_of_a_kind_are_years_and_not_a_number_of_projects(text, years, projects):
    got = asked.role(text, "Project Manager", 1, 5, [], [])
    assert bool(got["projects"]) is projects
