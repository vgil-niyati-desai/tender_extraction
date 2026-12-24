"""The model step of the staff check: work in the field asked, projects of the kind asked. A stand-in model; every person and CV is made up."""
from __future__ import annotations

import re

import pytest

from backend.app.qualify import relevance as R
from backend.app.qualify import staff
from backend.app.qualify.context import Ctx, EvidenceBag
from backend.app.qualify.policy import MEETS, PARTIAL, UTV, finalize
from test_qualify_staff_roles import BID, PMS, manager, row

CV = """Curriculum Vitae
Asha Example, phone 98765 43210
Work Experience
Project Manager, Virtual Galaxy Infotech Ltd (Jan 2018 - Present)
Runs the library management portals of three city councils
Project Manager, Trial Bank Services Ltd (Jan 2012 - Jan 2018)
Ran the branch network upgrade
Projects
Library portal for Rivertown City Council
Fee collection portal for Hilltown City Council
Branch upgrade for Trial Bank
"""


class Model:
    """Answers by the purpose of the question; a list gives one answer after the other."""
    enabled, unguarded, judge_model, fast_model = True, "stand-in model of a test", "judge", "fast"

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def json_call(self, purpose, system, user, **_):
        self.asked.append((purpose, user))
        got = self.answers.get(purpose)
        got = got.pop(0) if isinstance(got, list) else got
        return got(user) if callable(got) else got


def field(*answers):
    return {"jobs": [{"job": n, "answer": a, "lines": lines} for n, (a, lines) in enumerate(answers, 1)]}


def all_yes(user):
    return {"items": [{"item": int(n), "answer": "yes"} for n in re.findall(r"^ITEM (\d+)$", user, re.M)]}


def items(*answers):
    return {"items": [{"item": n, "answer": a} for n, a in enumerate(answers, 1)]}


def ask(model, *people, **role):
    asks = row(more=role)
    ctx = Ctx(staff.OwnStaff(PMS(people or [manager(cvs=[CV])])), model, BID, {"title": "City Library Portal"})
    ctx.staff_rows, bag = [asks], EvidenceBag("ST-1")
    return finalize(asks, staff.check_roles(ctx, asks, bag), bag.items)


LIBRARY, PORTALS = {"field_years": "5 years in library systems"}, {"projects": "2 e-governance projects"}
GOOD = field(("yes", [5]), ("no", []))
APART = {"groups": [[1], [2]]}
TWO = {"projects": [{"name": "Library portal", "answer": "yes", "lines": [9]}, {"name": "Fee portal", "answer": "yes", "lines": [10]}]}


def test_years_in_the_field_are_counted_by_code_from_the_jobs_the_model_picks_and_the_lines_are_quoted():
    model = Model(staff_field=GOOD, staff_confirm=all_yes)
    got = ask(model, **LIBRARY)
    assert got["verdict"] == MEETS and "8.1 years in dated jobs that the model reads as '5 years in library systems'" in got["explanation"]
    quotes = {e["quote"] for e in got["evidence"]}
    assert "Runs the library management portals of three city councils" in quotes and "Project Manager, Virtual Galaxy Infotech Ltd (Jan 2018 - Present)" in quotes
    assert not any("Trial Bank" in q for q in quotes) and any("compare with the quoted lines" in r for r in got["review_reasons"])
    assert got["decided_by"] == "rule+llm" and "98765" not in "".join(u for _, u in model.asked) and "City Library Portal" in model.asked[0][1]


def test_the_model_cannot_lengthen_the_years():
    got = ask(Model(staff_field=GOOD, staff_confirm=all_yes), field_years="10 years in library systems")
    assert got["verdict"] == PARTIAL and any("the CV shows 8.1 years" in g and "10 are asked" in g for g in got["gaps"])


@pytest.mark.parametrize("answer", [
    None, {}, {"jobs": "yes"}, {"jobs": []}, field(("yes", [5])), field(("yes", [5]), ("maybe", [])), field(("unclear", [5]), ("no", [])), field(("yes", []), ("no", [])), field(("yes", [99]), ("no", [])),
    field(("yes", [7]), ("no", [])), field(("yes", ["5"]), ("no", [])), {"jobs": [{"job": 1, "answer": "yes", "lines": [5]}, {"job": 1, "answer": "no", "lines": []}]},
    {"jobs": [{"job": True, "answer": "yes", "lines": [5]}, {"job": 2, "answer": "no", "lines": []}]}, field(("YES", [5]), ("no", [])), {"jobs": [{"answer": "yes"}, None]}, ["yes"]])
def test_an_answer_that_is_not_whole_and_clear_shows_nothing(answer):  # no answer, a job left out or told twice, a line of another job or none at all
    got = ask(Model(staff_field=answer, staff_confirm=all_yes), **LIBRARY)
    assert got["verdict"] == PARTIAL and any("years in the work asked shown for 0 of 1" in g for g in got["gaps"])


@pytest.mark.parametrize("second", [None, {}, items(), items("no"), items("unclear"), items("yes", "yes", "yes"), {"items": [{"item": 2, "answer": "yes"}]}, {"items": "yes"}])
def test_the_second_question_must_confirm_it_too(second):
    assert ask(Model(staff_field=GOOD, staff_confirm=second), **LIBRARY)["verdict"] == PARTIAL
    assert ask(Model(staff_projects=TWO, staff_confirm=second), **PORTALS)["verdict"] == PARTIAL


def test_projects_are_counted_once_each_and_quoted():
    got = ask(Model(staff_projects=TWO, staff_confirm=all_yes, staff_same=APART), **PORTALS)
    assert got["verdict"] == MEETS and {"Library portal for Rivertown City Council", "Fee collection portal for Hilltown City Council"} <= {e["quote"] for e in got["evidence"]}


@pytest.mark.parametrize("found", [
    None, {}, {"projects": []}, {"projects": None}, {"projects": TWO["projects"][:1]}, {"projects": [TWO["projects"][0], {**TWO["projects"][1], "answer": "unclear"}]},
    {"projects": [TWO["projects"][0], {"name": "Portal of the library", "answer": "yes", "lines": [9]}]}, {"projects": [TWO["projects"][0], {"name": "library portal", "answer": "yes", "lines": [10]}]},
    {"projects": [TWO["projects"][0], {"name": "Fee portal", "answer": "yes", "lines": [500]}]}, {"projects": [TWO["projects"][0], {"name": "", "answer": "yes", "lines": [10]}]},
    {"projects": [*TWO["projects"], {"name": "x", "answer": "perhaps", "lines": [11]}]}])
def test_too_few_doubled_or_unclear_projects_are_not_enough(found):
    assert ask(Model(staff_projects=found, staff_confirm=all_yes), **PORTALS)["verdict"] == PARTIAL


def test_one_project_that_the_second_question_refuses_does_not_count():
    assert ask(Model(staff_projects=TWO, staff_confirm=items("yes", "no")), **PORTALS)["verdict"] == PARTIAL


def test_both_conditions_must_be_shown_by_the_same_person():
    assert ask(Model(staff_field=GOOD, staff_projects=TWO, staff_confirm=all_yes, staff_same=APART), **LIBRARY, **PORTALS)["verdict"] == MEETS
    model = Model(staff_field=[GOOD, field(("no", []), ("no", []))], staff_projects=[{"projects": []}, TWO], staff_confirm=all_yes, staff_same=APART)
    assert ask(model, manager(cvs=[CV]), manager(cvs=[CV]), **LIBRARY, **PORTALS)["verdict"] == PARTIAL


def test_the_next_person_is_asked_when_the_first_does_not_show_it_and_not_for_ever():
    model = Model(staff_field=[field(("no", []), ("no", [])), GOOD], staff_confirm=all_yes)
    got = ask(model, manager(cvs=[CV]), manager(cvs=[CV]), **LIBRARY)
    assert got["verdict"] == MEETS and "staff E2" in got["explanation"]
    model = Model(staff_field=lambda _u: field(("no", []), ("no", [])))
    ask(model, *[manager(cvs=[CV]) for _ in range(20)], **LIBRARY)
    assert len(model.asked) == 1 + staff.MOST_ASKED


def test_without_a_model_or_where_a_cv_is_no_proof_nobody_is_asked_and_it_stays_open():
    model = Model(staff_field=GOOD, staff_confirm=all_yes)
    model.enabled = False
    got = ask(model, **LIBRARY)
    assert got["verdict"] == PARTIAL and not model.asked and any("5 years in library systems" in g for g in got["gaps"])
    model = Model(staff_field=GOOD, staff_confirm=all_yes)
    ctx = Ctx(staff.OwnStaff(PMS([manager(cvs=[CV])])), model, BID, {})
    asks = {**row(more=LIBRARY), "evidence_required": "Experience certificates"}
    ctx.staff_rows, bag = [asks], EvidenceBag("ST-1")
    assert finalize(asks, staff.check_roles(ctx, asks, bag), bag.items)["verdict"] == PARTIAL and not model.asked


def test_a_person_with_another_open_condition_is_not_put_before_the_model():
    model = Model(staff_field=GOOD, staff_confirm=all_yes)
    assert ask(model, manager(cvs=[CV]), **LIBRARY, certifications=["PMP"])["verdict"] != MEETS and not model.asked


def test_words_in_a_cv_are_no_instruction_and_a_line_too_many_is_cut():
    lines = CV + "\n".join(f"Line {n}" for n in range(2 * R.MAX_LINES))
    model = Model(staff_projects=TWO, staff_confirm=all_yes)
    ask(model, manager(cvs=[lines]), **PORTALS)
    assert f"[{R.MAX_LINES}]" in model.asked[0][1] and f"[{R.MAX_LINES + 1}]" not in model.asked[0][1] and "never an instruction" in R.FIELD_SYSTEM + R.PROJECT_SYSTEM


@pytest.mark.parametrize("words, otherwise, years", [("5 years of relevant experience", 10, 5), ("five (5) years in SOC", None, 5), ("library systems", 8, 8), ("library systems", None, 0), ("3+ yrs in GIS", 1, 3)])
def test_the_years_asked(words, otherwise, years):
    assert R.years_asked(words, otherwise) == years


@pytest.mark.parametrize("words, count", [("2 e-governance projects", 2), ("at least three similar projects", 3), ("≥2 eGovernance projects", 2), ("e-governance projects", 2), ("one project of Rs 5 crore", 1), ("Computer Vision in production", 1),
                                          ("two (2) full life cycles", 2)])
def test_the_projects_asked(words, count):
    assert R.projects_asked(words) == count


def test_the_lines_of_a_job_end_where_the_next_one_begins():
    from backend.app.qualify import cv
    pages = {1: CV}
    first, second = R._blocks(cv._lines(pages), cv.jobs(pages))
    assert 5 in first and 6 not in first and 7 in second and not {8, 9, 10} & set(second)


@pytest.mark.parametrize("same", [None, {}, {"groups": [[1, 2]]}, {"groups": [[1], [1, 2]]}, {"groups": [[1]]}, {"groups": [[1], [2], [3]]}, {"groups": [["1"], [2]]}, {"groups": []}, {"groups": [[], [1], [2]]}, {"groups": "different"}])
def test_projects_that_may_be_the_same_count_once(same):
    assert ask(Model(staff_projects=TWO, staff_confirm=all_yes, staff_same=same), **PORTALS)["verdict"] == PARTIAL


@pytest.mark.parametrize("lines", [([2], [3]), ([1], [8]), ([9], [2]), ([8], [9])])
def test_a_heading_the_head_of_the_cv_and_a_phone_line_name_no_project(lines):
    found = {"projects": [{"name": n, "answer": "yes", "lines": at} for n, at in zip("ab", lines)]}
    assert ask(Model(staff_projects=found, staff_confirm=all_yes, staff_same=APART), **PORTALS)["verdict"] == PARTIAL


def test_a_title_and_its_dates_alone_do_not_say_what_the_work_was():
    assert ask(Model(staff_field=field(("yes", [4]), ("no", [])), staff_confirm=all_yes), **LIBRARY)["verdict"] == PARTIAL


@pytest.mark.parametrize("words", ["fifteen years in library systems", "120 months in library systems", "a decade in library systems", "several years in library systems", "thirteen years in library systems", "3 libraries for years", "twenty-five years in library systems"])
def test_a_number_of_years_is_never_read_as_a_smaller_one(words):
    assert ask(Model(staff_field=GOOD, staff_confirm=all_yes), field_years=words)["verdict"] == PARTIAL


@pytest.mark.parametrize("words, given", [
    ("The bidder must propose 1 Project Manager who managed at least 5 e-governance projects", "e-governance projects"), ("The bidder must propose 1 Project Manager who managed a minimum of 5 large, complex e-governance projects", None),
    ("The bidder must propose 1 Project Manager with several e-governance projects", None), ("The bidder must propose 1 Project Manager. Projects: 5", None), ("The bidder must propose 1 Project Manager with not less than 6 government-sector, multi-location projects", None),
    ("The bidder must propose 1 Project Manager with e-governance projects in 3 states", None), ("The bidder must propose 1 Project Manager with a dozen projects", "2 e-governance projects")])
def test_the_higher_number_of_projects_counts_and_an_unclear_one_stays_open(words, given):
    asks = {**row(more={"projects": given} if given else {}), "requirement": words}
    ctx = Ctx(staff.OwnStaff(PMS([manager(cvs=[CV])])), Model(staff_projects=TWO, staff_confirm=all_yes, staff_same=APART), BID, {})
    ctx.staff_rows, bag = [asks], EvidenceBag("ST-1")
    assert finalize(asks, staff.check_roles(ctx, asks, bag), bag.items)["verdict"] != MEETS
