"""A contradiction the extraction recorded about a row's own sentence is shown on that row; remarks on wording are not."""
import pytest

from backend.app.qualify.checks import carry_variants, tender_contradictions

ROW = {"id": "A", "requirement": "The bidder must be a registered society in India, operating for the last five years on the bid date."}
QUOTE = "must be a registered society in India, operating for the last five years"
TWO = "Page 12 states 'registered society in India', but the portal notice states 'registered society in Lakeside State'. This is contradictory."


def test_the_warning_comes_first_and_changes_no_verdict():
    v = {"verdict": "Meets", "explanation": "registered in 1999", "review_reasons": ["x"]}
    carry_variants(ROW, v, [{"quote": QUOTE, "issue": TWO}])
    assert v["verdict"] == "Meets" and v["explanation"].startswith("WARNING: the tender contradicts itself") and v["needs_review"]
    assert "Lakeside State" in v["review_reasons"][0] and v["review_reasons"][1] == "x"


@pytest.mark.parametrize("quote, issue", [
    (QUOTE, "The phrase 'operating for the last five years' is grammatically unclear."),
    (QUOTE, "Page 12 numbers the list '1)' and '2)' while the form numbers it '3)' and '4)'. A typographical inconsistency."),
    (QUOTE, "Page 12 says 'five years of operation' but page 14 says '5 years of operation', a conditional rule rather than a contradiction."),
    (QUOTE, "The phrase 'operating for the last five years' is slightly contradictory (usually 'established for five years'), however 'last' is clear."),
    ("The turnover must be Rs 5 crore in any one of three years", TWO),
])
def test_must_not_warn(quote, issue):
    assert tender_contradictions(ROW, [{"quote": quote, "issue": issue}]) == []


def test_versions_carried_on_the_row_are_not_said_twice():
    v = {"verdict": "Meets", "explanation": "e"}
    carry_variants({**ROW, "variants": [{"text": "registered society in Lakeside State", "governs": True}]}, v, [{"quote": QUOTE, "issue": TWO}])
    assert "WARNING" not in v["explanation"] and "more than one version" in str(v["review_reasons"])


@pytest.mark.parametrize("requirement, quote, issue", [
    ("At least 40 engineers on the payroll.", "The bidder must have minimum 40 engineers on its payroll.",
     "The table asks for 40 engineers, the checklist at page 9 speaks of 60. The two do not match."),
    ("Joint ventures are not allowed for this work.", "Bids from a joint venture for this work shall not be entertained.",
     "Section 2 bars joint ventures, while Section 7 permits one with two members."),
])
def test_a_contradiction_in_other_words(requirement, quote, issue):
    assert tender_contradictions({"requirement": requirement}, [{"quote": quote, "issue": issue}]) == [issue]


def test_places_that_agree_are_no_contradiction():
    issue = "Clause 4 says five years, while the checklist says 5 years. Both ask for the same condition."
    assert tender_contradictions(ROW, [{"quote": QUOTE, "issue": issue}]) == []
