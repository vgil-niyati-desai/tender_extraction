"""Fix round 1 (DECISIONS 17), technical rows: causes that cost a right answer, each with the way it must not be turned round."""
from types import SimpleNamespace

import pytest

from backend.app.qualify_tq import evidence as E
from backend.app.qualify_tq import reading as R
from backend.app.qualify_tq import scheme as S


@pytest.mark.parametrize("text, asked", [
    ("Score will be given on the basis of documentary proofs. Bidder must attach list of main projects performed during last 3 years indicating Subject of work, Year, and Customer with contact details (fax, phone, e-mail).",
     "Bidder must attach list of main projects performed during last 3 years."),
    ("Furnish details of similar works stating client name, value and date of completion.", "Furnish details of similar works."),
    ("Marks will be awarded based on the documents submitted. Three dairies computerised.", "Three dairies computerised.")])
def test_the_columns_of_a_list_to_hand_in_are_no_condition_of_a_project(text, asked):
    assert E.without_columns(text) == asked


@pytest.mark.parametrize("text", [
    "Attach list of works indicating client name, value and year of completion for a State Government.",       # a kind of client
    "Submit a list of projects showing completion in the last 3 years.", "Attach list indicating projects above Rs. 5 crore.",
    "Provide details of installations indicating number of users and modules in use.", "A dairy ERP showing stock, date and location of each batch.",  # no list to hand in
    "Score will be given on the basis of completed projects."])
def test_must_not_drop_a_condition_that_stands_in_such_a_tail(text):
    assert E.without_columns(text) == text


def _row(text, marks=20):
    return {"id": "T", "title": "Years in the field", "description": text, "max_marks": marks, "evidence_required": ""}


def _models(*bands):
    answers = iter([{"earns": "years", "kind": "bands", "counts": "years", "bands": [{"from": str(lo), "from_included": inc, "to": hi and str(hi), "to_included": True, "marks": m} for lo, inc, hi, m in b]}
                    if isinstance(b, list) else b for b in bands])
    return SimpleNamespace(enabled=True, fast_model="a", judge_model="b", json_call=lambda *a, **k: next(answers))


ODD = "Experience in years. Slabs: More than or equal to 2 years - 10 Marks; More than or equal to 2 years and up to 5 years - 15 Marks; More than 5 years - 20 Marks."


def test_readings_that_agree_at_the_bidders_value_give_the_marks():
    s, kind, how = R.read(_row(ODD), _models([(2, False, 2, 10), (2, False, 5, 15), (5, False, None, 20)], [(2, True, 5, 15), (5, False, None, 20)]))
    assert how["agreed"] == "compared at the value" and s["readable"] and S.marks_range(s, 11)[:2] == (20.0, 20.0)
    certain, possible, why = S.marks_range(s, 3)                                                              # there they differ: the lowest is certain, the highest possible
    assert (certain, possible) == (10.0, 15.0) and why and S.marks_range(s, 1)[:2] == (0.0, 0.0)


def test_must_not_give_marks_when_a_reading_says_a_person_does_or_is_missing():
    good = [(2, False, 2, 10), (2, False, 5, 15), (5, False, None, 20)]
    for other in ({"earns": "person", "kind": "person", "counts": None, "bands": []}, None, {"earns": "years", "kind": "bands", "counts": "rupees", "bands": [{"from": "2", "to": None, "marks": 20}]}):
        s, _, how = R.read(_row(ODD), _models(good, other))
        assert how["agreed"] != "compared at the value", other
