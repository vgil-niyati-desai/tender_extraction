"""The CV reader. Every person and CV is made up."""
from __future__ import annotations

from datetime import date

import pytest

from backend.app.qualify import cv

REF = date(2026, 2, 1)
CV = {1: """ASHA EXAMPLE
Project Manager
Work Experience:
Project Manager, Example Soft Pvt Ltd (Jun 2019 - Present)
Senior Developer, Sample Systems | 04/2014 to 05/2019
Developer at Trial Labs, March 2012 – April 2014
KEY PROJECTS
Portal for a bank, 2008 - 2011
EDUCATION
B.E. (Computer), Example University, 2006 - 2010
M.B.A. (pursuing), 2024 - Present""", 2: """Certifications
PMP, 2021
Declaration
I declare the above to be true since 2001"""}


def months(text, ref=REF):
    return cv.months_worked(cv.jobs({1: "Experience\n" + text}), ref)


def test_jobs_are_read_with_their_line_and_studies_and_projects_are_no_jobs():
    got = cv.jobs(CV)
    assert [(j["start"], j["end"]) for j in got] == [(date(2019, 6, 1), None), (date(2014, 4, 1), date(2019, 5, 1)), (date(2012, 3, 1), date(2014, 4, 1))]
    assert got[1] == {"start": date(2014, 4, 1), "end": date(2019, 5, 1), "page": 1, "quote": "Senior Developer, Sample Systems | 04/2014 to 05/2019"}
    assert cv.months_worked(got, REF) == 25 + 61 + 80


def test_jobs_that_overlap_count_once_and_nothing_counts_after_the_date_asked():
    assert months("A, Jan 2015 - Jan 2020\nB, Jan 2018 - Jan 2021") == 72
    assert months("A, Jan 2015 - Present", date(2018, 1, 1)) == 36
    assert months("A, Jan 2015 - Jan 2020", date(2018, 1, 1)) == 36
    assert months("A, Jan 2020 - Present", date(2018, 1, 1)) == 0


def test_a_bare_year_never_lengthens_a_job():
    assert months("A, 2015 - 2018") == 25  # Dec 2015 to Jan 2018: the least the line can mean
    assert months("A, 2015 - 2015") == 0


@pytest.mark.parametrize("line, want", [
    ("Lead, Jan'2015 to Jan 2016", 12), ("Lead 01-01-2015 to 01-01-2016", 12), ("Lead, 1st January 2015 till January, 2016", 12),
    ("Lead, since Feb 2025", 12), ("Working from February 2025 till date", 12), ("Lead (Feb 2025 — till now)", 12),
    ("Lead, Jan 2016 - Jan 2015", 0), ("Lead, 13/2015 - 14/2016", 0), ("Turnover grew from 2015 to a record", 0), ("Phone 2015-2016-7788", 0), ("Version 1.2015 to come", 0),
    ("Managed 2015 users", 0), ("B.Tech with work placement 2010 - 2014", 0),
])
def test_ways_to_write_a_period(line, want):
    assert months(line) == want


def test_without_a_heading_for_work_nothing_is_counted():
    assert cv.jobs({1: "Asha Example\nManager, Jan 2010 - Jan 2020"}) == []
    assert cv.jobs({1: "Work Experience\nManager, Jan 2010 - Jan 2012\nAcademic Details\nCollege, Jan 2004 - Jan 2008"})[0]["end"] == date(2012, 1, 1)


def test_a_section_runs_over_the_page_break():
    assert len(cv.jobs({1: "Employment History\nA, Jan 2010 - Jan 2012", 2: "B, Jan 2012 - Jan 2014"})) == 2


def test_degrees_stand_under_education_and_an_unfinished_one_is_not_held():
    assert [(d["degree"], d["page"]) for d in cv.degrees(CV)] == [("BE", 1)]
    said = lambda t: [d["degree"] for d in cv.degrees({1: "Academic Qualifications\n" + t})]  # noqa: E731
    assert said("Bachelor of Technology in IT") == ["BTECH"] and said("Master of Computer Applications") == ["MCA"] and said("B.Sc Physics") == ["BSC"]
    assert said("I want to be a manager and it suits me") == [] and said("Appeared for MCA") == [] and said("SBEC school, MEDICAL camp") == []
    assert cv.degrees({1: "Work Experience\nTaught B.E. students"}) == []


def test_the_role_is_named_by_a_job_or_the_head_of_the_cv_not_by_a_project_line():
    fits = lambda line: "project manager" in line.lower()  # noqa: E731
    assert cv.says_role(CV, fits)["quote"].startswith("Project Manager, Example Soft")
    assert cv.says_role({1: "Projects\nReported to the project manager"}, fits) is None
