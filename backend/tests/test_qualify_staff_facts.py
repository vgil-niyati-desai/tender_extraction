"""What the last check of staff rows takes from code without asking: years, numbers of people, whose name stands on a paper. Tried to be broken here, as nothing behind it would notice (coordinator, 24 Dec).
Every person and paper is made up; the last day for bids is 1 February 2026."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import asked, cv, staff
from backend.app.qualify.policy import MEETS, PARTIAL
from test_qualify_staff_roles import PMS, _scored, cv_text, judge, row

HERE, TITLED = "Virtual Galaxy Infotech Ltd", "The bidder must propose 1 Project Manager with 10 years of experience as Project Manager"


def job(a, b, employer=HERE, title="Project Manager"):
    return f"{title}, {employer} ({a} - {b})"


def years(*jobs, words=None, **person):
    text = "Curriculum Vitae\nProject Manager\nWork Experience\n" + "\n".join(jobs) + "\nEducation\nB.E. (Computer), Example University, 2004 - 2008\n"
    return judge([{"designation": "PROJECT MANAGER", "cvs": [text], "date_of_joining": "2005-01-01", **person}], {**row(years=10), **({"requirement": words} if words else {})})[0]["verdict"] == MEETS


@pytest.mark.parametrize("jobs, words, meets", [
    ([job("Jan 2018", "Jan 2024"), job("Jan 2018", "Jan 2024", "Trial Soft Ltd")], None, False),  # two jobs at the same time are one time
    ([job("Jan 2018", "Jan 2024"), job("Jan 2018", "Jan 2024")], None, False),  # the same job told twice
    ([job("Jan 2010", "Jan 2016"), job("Jan 2014", "Dec 2019", "Trial Soft Ltd")], None, False),  # 9 years 11 months
    ([job("Jan 2010", "Jan 2016"), job("Jan 2014", "Jan 2020", "Trial Soft Ltd")], None, True),
    ([job("Jan 2008", "Jan 2012"), job("Jan 2020", "Jan 2025", "Trial Soft Ltd")], None, False),  # a gap is no work
    ([job("Jan 2018", "Dec 2030")], None, False),  # nothing counts after the last day for bids
    ([job("Jan 2018", "Jan 2024"), job("Jan 2027", "Jan 2037", "Trial Soft Ltd")], None, False),
    ([job("Jan 2024", "Jan 2010")], None, False),  # an end before the start is never turned round
    ([job("Mar 2016", "Present")], None, False), ([job("Feb 2016", "Present")], None, True),  # one month short, and just enough
    ([job("Jan 2018", "Jan 2024"), job("Jan 2008", "Jan 2024", "Trial Mills Ltd", "Clerk")], TITLED, False),  # another job beside the role
    ([job("Jan 2008", "Jan 2012"), job("Jan 2012", "Jan 2020", "Trial Mills Ltd", "Clerk"), job("Jan 2020", "Jan 2025", "Trial Soft Ltd")], TITLED, False),  # or between two such jobs
    (["Over 20 years of experience since 2000 in projects", job("Jan 2020", "Jan 2025")], None, False),  # a summary is no job
    (["Career in software since 2000", job("Jan 2020", "Jan 2025")], None, False), (["Using Java since 2005", job("Jan 2020", "Jan 2025")], None, False),
    (["Project Manager at Trial Soft Ltd since Jan 2012"], None, True)])
def test_years_are_never_longer_than_the_dated_work(jobs, words, meets):
    joined = {"date_of_joining": "2026-01-15"} if "since Jan 2012" in jobs[0] else {}
    assert years(*jobs, words=words, **joined) is meets


@pytest.mark.parametrize("jobs, words, meets", [
    ([job("Jan 2010", "Jan 2014", "Alpha Soft Pvt Ltd"), f"{gap} (Jan 2014 - Jan 2022)"], None, False) for gap in ("Career break", "Sabbatical, family reasons", "Not working, exam preparation", "Member, Computer Society", "Volunteer, temple committee", "On long leave")] + [
    (["Working in the IT field since 2005", job("Jan 2020", "Jan 2024")], None, False), (["In the software industry since 2005", job("Jan 2020", "Jan 2024")], None, False),
    ([job("Jan 2015", "Present", "Alpha Soft Pvt Ltd")], None, False), ([job("Jan 2015", "Present")], None, True),  # still running somewhere else, though on the bidder's register since 2005
    ([f"Project Manager (Jan 2011 - Dec 2012), Clerk (Jan 2013 - Present), {HERE}"], TITLED, False), (["Clerk | Jan 2010 - Dec 2020 | Project Manager | Jan 2021 - Present"], TITLED, False),
    ([f"{job('Jan 2010', 'Present')}, as Clerk until Dec 2023"], TITLED, False), ([job("Jan 2010", "Present"), "Joined as Clerk, promoted to Project Manager in Jan 2024"], TITLED, False),
    ([job("Jan 2010", "Present"), "Runs the delivery of web portals", "Redesignated as Project Manager in 2023"], TITLED, False), ([job("Jan 2010", "Present"), "Project Manager from Jan 2024, before that Clerk"], TITLED, False),
    ([job("Jan 2010", "Present"), "Runs the delivery of web portals"], TITLED, True), (["Project Manager", f"{HERE}, Nagpur", "Jan 2010 - Present"], TITLED, True), (["Work Duration: Jan 2010 - Present", HERE, "Designation: Project Manager"], None, True)])
def test_a_period_is_work_of_the_person_under_the_one_title_it_has(jobs, words, meets):
    assert years(*jobs, words=words) is meets


@pytest.mark.parametrize("dropped", [job("Jan 2025", "Present", "Alpha Soft Pvt Ltd"), "Career break (Jan 2025 - Jan 2026)", "Jan 2025 - Dec 2025"])
def test_a_period_left_out_never_moves_a_title_to_another_job(dropped):
    clerk, manager = job("Jan 2010", "Dec 2024", "Trial Mills Ltd", "Clerk"), job("Jan 2005", "Jan 2009", "Beta Soft Pvt Ltd")
    assert not years(dropped, "", clerk, words=TITLED) and not years(manager, "", dropped, "", clerk, words=TITLED) and not years(clerk, "", dropped, "", manager, words=TITLED)
    assert years(dropped, "", job("Jan 2010", "Dec 2024", "Trial Mills Ltd"), words=TITLED)


BESIDE = ["Clerk: 2010 to 2020, Project Manager: 2021 to date", "Clerk (Jan 2010 - Dec 2020)\nProject Manager (Jan 2021 - Present)", "First ten years as Clerk", "Current designation since 2023", "Served as Clerk before the present post",
          "Designation history: Clerk, Senior Clerk, Project Manager", "Clerk", "Manages web portals\nWas Clerk for 8 years", "Post held earlier: Clerk", "Project Manager for the last three years"]


@pytest.mark.parametrize("line", BESIDE)
def test_a_line_beside_a_job_that_gives_another_title_or_time_makes_the_years_in_the_role_unsure(line):
    assert not years(job("Jan 2010", "Present"), *line.split("\n"), words=TITLED)
    assert not years(f"{HERE} (Jan 2010 - Present)", "Project Manager", *line.split("\n"), words=TITLED)


@pytest.mark.parametrize("line", ["Reports to the Project Director", "Coordinates with the client's Technical Officer and a team of developers", "Managing developers and testers", "Senior stakeholders from three departments", "Project Manager for web portals"])
def test_other_peoples_titles_in_the_duties_do_not(line):
    assert years(job("Jan 2010", "Present"), line, words=TITLED)


ALPHA = [job("Jan 2010", "Jan 2014", "Alpha Soft Pvt Ltd"), "Plans and budget of web portals"]


@pytest.mark.parametrize("lines", [["Travel abroad", "Jan 2014 - Jan 2022", "Beta Mills Pvt Ltd", "Clerk", "Feb 2022 - Mar 2022"], ["Own studies", "Jan 2014 - Jan 2022", "Beta Mills Pvt Ltd", "Clerk", "Feb 2022 - Mar 2022"],
                                   ["Career break after Alpha Soft Pvt Ltd closed down (Jan 2014 - Jan 2022)"], ["Study leave from Alpha Soft Pvt Ltd (Jan 2014 - Jan 2022)"]])
def test_a_period_takes_no_employer_from_another_job(lines):
    assert not years(*ALPHA, *lines)


@pytest.mark.parametrize("lines", [["Alpha Soft Pvt Ltd", "Clerk", "Jan 2010 - Jan 2014", "Beta Mills Pvt Ltd", "Clerk", "Jan 2014 - Jan 2022"], ["Jan 2010 - Jan 2014", "Alpha Soft Pvt Ltd", "Clerk", "Jan 2014 - Jan 2022", "Beta Mills Pvt Ltd", "Clerk"],
                                   ["Clerk", "Jan 2010 - Jan 2014", "Alpha Soft Pvt Ltd", "Clerk", "Jan 2014 - Jan 2022", "Beta Mills Pvt Ltd"]])
def test_the_usual_lists_of_jobs_still_count(lines):
    text = "Curriculum Vitae\nAsha\nWork Experience\n" + "\n".join(lines) + "\nEducation\nB.E."
    assert cv.months_worked([j for j in cv.jobs({1: text}) if j["named"]], date(2026, 2, 1)) == 144


@pytest.mark.parametrize("role", ["Information Security Auditor", "Surveyor", "Scrum Master", "Technical Writer"])
def test_a_role_with_a_less_common_title_can_be_met(role):
    text = f"Curriculum Vitae\nAsha\nWork Experience\n{role}, {HERE} (Jan 2012 - Present)\nEducation\nB.E."
    assert judge([{"designation": role.upper(), "cvs": [text], "date_of_joining": "2012-01-01"}], row(role=role, years=10))[0]["verdict"] == MEETS


def test_what_is_not_counted_in_a_cv_is_said():
    text = f"Curriculum Vitae\n{{}}\nWork Experience\n{job('Jan 2012', 'Present')}\n\n{job('Jan 2016', 'Present', 'Alpha Soft Pvt Ltd')}\nEducation\nB.E. (Computer), Example University, 2004 - 2008\n"
    ask = lambda head: judge([{"designation": "PROJECT MANAGER", "cvs": [text.format(head)], "date_of_joining": "2012-01-01"}], row(years=10))[0]  # noqa: E731
    assert ask("Asha")["verdict"] == MEETS and any("does not name the bidder as its employer" in r for r in ask("Asha")["review_reasons"])
    assert any("after the last day for bids" in r for r in ask("Date: 05/05/2027")["review_reasons"]) and not any("after the last day" in r for r in ask("Asha")["review_reasons"])


ASHA = {"full_name": "Asha Kumar"}
IT = {"title": "IT staff", "category": "manpower_strength", "stage": "bid"}


@pytest.mark.parametrize("people, lines, need, meets", [
    ([ASHA], ("ASHA KUMAR",), 1, True), ([ASHA], ("ASHA KUMAR", "ASHA KUMAR"), 1, False),  # two members of one name: which is it?
    ([ASHA, ASHA], ("ASHA KUMAR",), 1, False), ([ASHA, ASHA], ("ASHA KUMAR", "ASHA KUMAR"), 2, False),
    ([ASHA, {**ASHA, "company": "Unknown"}], ("ASHA KUMAR",), 1, False), ([ASHA, {**ASHA, "company": None}], ("ASHA KUMAR",), 1, False),  # the member could be the one without an employer
    ([ASHA, {**ASHA, "company": "Other Ltd"}], ("ASHA KUMAR",), 1, False), ([ASHA, {**ASHA, "date_of_joining": "2026-01-20"}], ("ASHA KUMAR",), 1, True),
    ([{**ASHA, "company": "Unknown"}], ("ASHA KUMAR",), 1, False), ([{**ASHA, "company": "Fintech"}], ("ASHA KUMAR",), 1, True),  # DECISIONS 20
    ([{**ASHA, "company": "Other Ltd"}], ("ASHA KUMAR",), 1, False), ([ASHA, {**ASHA, "company": "Fintech"}], ("ASHA KUMAR",), 1, False),
    ([{"full_name": "Asha Bharat Kumar"}], ("ASHA DINESH KUMAR",), 1, False), ([{"full_name": "Asha B Kumar"}], ("ASHA DINESH KUMAR",), 1, False),
    ([{"full_name": "Asha D Kumar"}], ("ASHA DINESH KUMAR",), 1, True), ([ASHA], ("ASHA DINESH KUMAR", "ASHA BHARAT KUMAR"), 1, False),
    ([{"full_name": "Kumar"}], ("ASHA KUMAR",), 1, False), ([{"full_name": "Asha Kumar Shah"}], ("ASHA KUMAR",), 1, False)])
def test_a_line_of_the_payroll_return_belongs_to_one_known_person(tmp_path, people, lines, need, meets):
    ask = {**IT, "requirement": f"The bidder must have at least {need} IT professionals on its payroll", "personnel": [{"role": "IT professionals", "count": need}]}
    got = _scored(tmp_path, ask, payroll=160, people=[{"education": ["BE(IT)"], **p} for p in people], on_return=lines)["criteria"][0]
    assert (got["verdict"] == MEETS) is meets


CISA = "{}\nThis is to certify that the above has passed all requirements\nCertified Information Systems Auditor\nCISA\nCertification number 4411\nIssued 05.05.2024, valid until 04.05.2027"


def _certified(tmp_path, people, papers, need, page=CISA):
    """papers: (name printed, staff id it is filed under or None)."""
    make = PMS.__init__

    def filed(self, *a, **kw):
        make(self, *a, **kw)
        for n, (name, whose) in enumerate(papers):
            self.docs[f"d{n}"] = ({"id": f"d{n}", "file_name": f"d{n}.pdf", "document_type": "Certification", **({"employee_id": whose} if whose else {})}, {"1": page.format(name)})

    with pytest.MonkeyPatch.context() as m:
        m.setattr(PMS, "__init__", filed)
        return _scored(tmp_path, {"requirement": f"The bidder must have at least {need} staff with CISA certification", "stage": "bid", "category": "personnel", "evidence_required": "Copies of certificates",
                                  "personnel": [{"role": "staff", "count": need, "certifications": ["CISA"]}]}, people=[{"certifications": ["CISA"], **p} for p in people])["criteria"][0]


RAVI = {"full_name": "Ravi Shah"}


@pytest.mark.parametrize("people, papers, need, meets", [
    ([ASHA, RAVI], [("Asha Kumar", "p1"), ("Ravi Shah", "p2")], 2, True), ([ASHA, RAVI], [("Asha Kumar", None), ("Ravi Shah", None)], 2, True),
    ([ASHA, ASHA], [("Asha Kumar", None)], 2, False), ([ASHA, ASHA], [("Asha Kumar", None)], 1, False),  # one paper, and nobody knows whose
    ([ASHA, {**ASHA, "company": "Fintech"}], [("Asha Kumar", "p1"), ("Asha Kumar", "p2")], 2, False),  # one person with two records, until a person says otherwise
    ([ASHA, {**ASHA, "company": "Unknown"}], [("Asha Kumar", None)], 1, False), ([ASHA, {**ASHA, "company": "Unknown"}], [("Asha Kumar", "p1")], 1, True),
    ([{**ASHA, "company": "Unknown"}], [("Asha Kumar", "p1")], 1, False), ([{**ASHA, "company": "Fintech"}], [("Asha Kumar", "p1")], 1, True),
    ([{"full_name": "Asha Bharat Kumar"}], [("Asha Dinesh Kumar", None)], 1, False), ([{"full_name": "Asha D Kumar"}], [("Asha Dinesh Kumar", None)], 1, True),
    ([ASHA], [("Asha Rao\nExaminer: Ravi Kumar", None)], 1, False)])  # first and last name of two people
def test_a_certificate_counts_for_one_person_whose_it_is(tmp_path, people, papers, need, meets):
    assert (_certified(tmp_path, people, papers, need)["verdict"] == MEETS) is meets


@pytest.mark.parametrize("text", ["Your examination is booked. Bring this confirmation to the test centre", "has attended a five day preparatory course", "Appointment confirmation", "The examination is to be held in May",
                                  "Membership card. The above is a member of the student chapter", "This is to certify the above", "Card holder"])
def test_a_page_about_an_examination_awards_nothing(text):
    assert staff._is_award("has passed all requirements\nCertified Information Systems Auditor\nCertification number 4411\nvalid until 04.05.2027") and not staff._is_award(f"{text}\nCertification number 4411\nvalid until 04.05.2027")


PASSED = "This is to certify that the above has passed all requirements"


@pytest.mark.parametrize("old, new, meets", [
    (PASSED, PASSED, True), ("04.05.2027", "31.01.2026", False), ("04.05.2027", "01.02.2026", True), ("Issued 05.05.2024", "Issued 02.02.2026", False),  # the last day for bids is 1 February 2026
    (PASSED, "Your examination is booked. Bring this confirmation to the test centre", False), (PASSED, "has attended a five day preparatory course", False),
    (PASSED, "Membership card. The above is a member of the student chapter", False), (PASSED, "has provisionally registered; the result is awaited", False), (PASSED, "", False)])
def test_a_page_that_the_last_check_might_take_for_a_certificate_is_stopped_before_it(tmp_path, old, new, meets):
    assert (_certified(tmp_path, [ASHA], [("Asha Kumar", "p1")], 1, CISA.replace(old, new))["verdict"] == MEETS) is meets


MANAGER = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Jan 2012")]}
SECOND = {"designation": "PROJECT MANAGER", "cvs": [cv_text("Project Manager", "Mar 2013")]}


@pytest.mark.parametrize("people, count, meets", [
    ([{**MANAGER, **ASHA}, {**SECOND, **RAVI}], 2, True), ([{**MANAGER, **ASHA}, {**MANAGER, **ASHA, "company": "Fintech"}], 2, False),
    ([{**MANAGER, "full_name": "Asha D Kumar"}, {**MANAGER, **ASHA}], 2, False), ([{**MANAGER, "full_name": "Asha Dinesh Kumar"}, {**SECOND, "full_name": "Asha Bharat Kumar"}], 2, True),
    ([{**MANAGER, **ASHA, "date_of_birth": "1980-01-01"}, {**SECOND, **ASHA, "date_of_birth": "1985-05-05"}], 2, True),
    ([{**MANAGER, **ASHA}, {**SECOND, "full_name": "Mr Asha Kumar"}], 2, False), ([{**MANAGER, **ASHA}, {**SECOND, "full_name": "A. Kumar"}], 2, False),
    ([{**MANAGER, **ASHA}, {**MANAGER, "full_name": "Asha Kumaar"}], 2, False), ([{**MANAGER, **ASHA}, {**MANAGER, "full_name": "Asha"}], 2, False),  # one CV under two spellings
    ([{**MANAGER, "company": "Unknown"}], 1, False), ([{**MANAGER, "company": "Fintech"}], 1, True), ([{**MANAGER, "company": "Other Ltd"}], 1, False), ([{**MANAGER, "date_of_joining": "2026-03-01"}], 1, False)])
def test_a_role_is_filled_by_known_people_and_a_name_fills_one_place(people, count, meets):
    assert (judge(people, row(years=10, count=count))[0]["verdict"] == MEETS) is meets


# ---------------------------------------------------------------- a number of people and a role in one row (coordinator, 24 Dec)

HEADS, DBA = {"role": "employees", "count": 100}, {"role": "Database Administrator", "count": 1, "experience_years": 5}
ADMIN = {"designation": "DATABASE ADMINISTRATOR", "cvs": [cv_text("Database Administrator", "Jan 2014")]}
D5, HUNDRED = "Database Administrator with 5 years of experience", "The bidder must have 100 employees on its payroll"


def both(tmp_path, words, *roles, payroll=160, people=(ADMIN,), proof="CVs and payroll return"):
    return _scored(tmp_path, {"requirement": words, "stage": "bid", "category": "personnel", "evidence_required": proof, "personnel": list(roles)}, payroll=payroll, register=200, people=list(people))["criteria"][0]


@pytest.mark.parametrize("words", [f"{HUNDRED} and 1 {D5}", f"{HUNDRED} and one {D5}", f"{HUNDRED}, including 1 {D5}", f"{HUNDRED}. It must have one {D5}", f"The bidder must have 1 {D5} and 100 employees on its payroll",
                                   f"The bidder must have a {D5}, and at least 100 employees on its payroll"])
def test_a_headcount_and_a_role_in_one_row_meet_when_both_are_proven_and_only_then(tmp_path, words):
    for n, (more, verdict) in enumerate([({}, MEETS), ({"payroll": 60}, PARTIAL), ({"people": ()}, PARTIAL), ({"people": ({**ADMIN, "cvs": [cv_text("Database Administrator", "Jan 2023")]},)}, PARTIAL)]):
        (tmp_path / str(n)).mkdir()
        assert both(tmp_path / str(n), words, HEADS, DBA, **more)["verdict"] == verdict, more


@pytest.mark.parametrize("words", [
    f"{HUNDRED} and 1 {D5} in banking", f"{HUNDRED} and 1 {D5}, all with B.E.", f"{HUNDRED}, all with B.E., and 1 {D5}", f"The bidder must have 1 {D5} and 100 engineers on its payroll",
    f"The bidder must have 100 software developers on its payroll and 1 {D5}", f"{HUNDRED} and 1 {D5} and all employees must speak Marathi", f"{HUNDRED} at Nagpur and 1 {D5}", f"{HUNDRED} and 1 {D5}, each with CCNA certification",
    f"{HUNDRED} and 1 {D5} and 20 testers", f"The bidder must have 1 {D5} and 100 employees working on ERP", f"{HUNDRED}, including 10 engineers and 1 {D5}", f"{HUNDRED} and 2 {D5}"])
def test_a_condition_beside_the_two_is_never_lost_between_them(tmp_path, words):
    assert both(tmp_path, words, HEADS, DBA)["verdict"] != MEETS


@pytest.mark.parametrize("words, meets", [("including technical and support staff", True), ("including 10 certified engineers", False), ("including ten engineers", False), ("including engineers", False), ("consisting of engineers", False), ("comprising only women", False),
                                          ("covering all districts of Maharashtra", False), ("including technical staff, each of them a graduate", False), ("including engineers holding security clearance", False), ("including technical, implementation, and support personnel", True)])
def test_only_plain_names_of_staff_describe_a_total(tmp_path, words, meets):
    assert (both(tmp_path, f"{HUNDRED}, {words}", HEADS, proof="EPF return")["verdict"] == MEETS) is meets


@pytest.mark.parametrize("words", ["Minimum 100 employees shall be on the payroll of the bidder", "At least 100 employees should be on its payroll", "There must be 100 employees on the payroll of the bidder"])
def test_a_verb_is_no_kind_of_people(tmp_path, words):
    assert both(tmp_path, words, HEADS, proof="EPF return")["verdict"] == MEETS


# ---------------------------------------------------------------- 'submit PF challan of the latest month': to enclose (coordinator, 24 Dec; DECISIONS 16)

@pytest.mark.parametrize("words", ["Submit PF challan of the latest month.", "PF challan of the latest month to be submitted.", "Copy of the PF challan for the last month shall be enclosed.", "Submit latest month's PF challan.", "Submit CV and PF challan (latest month).",
                                   "Submit ESI challan for the most recent month.", "Submit latest EPF challan."])
def test_the_latest_challan_is_a_paper_to_enclose_and_the_facts_need_their_own_proof(tmp_path, words):
    asks = [(f"{HUNDRED}. {words}", HEADS, "EPF return"), (f"The bidder must propose 1 {D5}. {words}", DBA, "CVs")]
    for n, (said, role, proof) in enumerate(asks):
        for k in "ab":
            (tmp_path / f"{n}{k}").mkdir()
        got = both(tmp_path / f"{n}a", said, role, proof=proof)
        assert got["verdict"] == MEETS and any(a.startswith("to enclose with the bid: latest ") and "challan" in a for a in got["actions"])
        assert both(tmp_path / f"{n}b", said, role, proof=proof, payroll=60, people=())["verdict"] != MEETS


@pytest.mark.parametrize("words", ["Submit PF challans of the last 3 months.", "Submit PF challans of the last three months.", "Submit PF challan of March 2026.", "Submit PF challan showing 100 employees.", "Submit PF challan of the previous employer for the last month.",
                                   "Submit PF challan of the latest month with the names of 50 engineers.", "Submit PF challan of each month.", "Submit PF challan of the latest month and salary slip.", "Submit PF challan of the last month of 2025.",
                                   "PF must be paid for the last month for engineers in Nagpur."])
def test_a_challan_with_a_number_a_date_or_somebody_tied_to_it_stays_a_condition(tmp_path, words):
    for n, (said, role, proof) in enumerate([(f"{HUNDRED}. {words}", HEADS, "EPF return"), (f"The bidder must propose 1 {D5}. {words}", DBA, "CVs")]):
        (tmp_path / str(n)).mkdir()
        assert both(tmp_path / str(n), said, role, proof=proof)["verdict"] != MEETS


@pytest.mark.parametrize("stretch, ours, rest", [("PF challan latest", ["latest PF challan"], ""), ("CV and PF challan latest", ["latest PF challan"], "CV"), ("PF challan of the client", [], "PF challan of the client"), ("salary slip and EPF challan", ["EPF challan"], "salary slip")])
def test_only_a_plain_challan_is_taken_out_of_the_papers_asked(stretch, ours, rest):
    assert asked.to_enclose(stretch) == (ours, rest)
