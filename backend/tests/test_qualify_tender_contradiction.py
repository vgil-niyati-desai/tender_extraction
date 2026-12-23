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
