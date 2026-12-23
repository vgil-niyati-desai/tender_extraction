"""Every part and every row carries its kind of condition."""
import pytest

from backend.app.qualify import kinds as K
from backend.app.qualify import single as S


def test_every_check_of_the_app_has_a_kind():
    from backend.app.qualify import checks as C

    assert not set(C.TYPE_WORDS) - set(K.OF_CHECK) - {"other"}
    assert {t for t, _ in S._TYPES} <= set(K.OF_CHECK) and set(K.OF_CHECK.values()) <= set(K.KINDS)


@pytest.mark.parametrize("part, types, kind", [
    ({"part": "Average turnover", "check_type": "turnover"}, ["turnover"], K.TURNOVER),
    ({"part": "Years in the line of work: ferries", "check_type": "years_in_business"}, ["years_in_business"], K.FIELD),
    ({"part": "Condition not checked: x", "check_type": "other", "unchecked_condition": "The bidder must hold ISO 22301"}, ["turnover"], K.CERTIFICATES),
    ({"part": "Condition not checked: x", "check_type": "other", "unchecked_condition": "in the State of Sikkim"}, ["tax_registration"], K.REGISTRATION),
    ({"part": "Harbour pilots", "check_type": "other"}, ["other"], K.OTHER)])
def test_the_kind_of_a_part(part, types, kind):
    assert K.of_part(part, types) == kind


def test_unread_words_of_two_kinds_are_two_parts():
    met = {"part": "GST", "verdict": "Meets", "explanation": "x", "check_type": "tax_registration"}
    got = K.label(S._hold({"verdict": "Meets", "check_types": ["tax_registration"], "parts": [met]}, ["in Sikkim", "a positive net worth"], [], None))
    assert [p["kind"] for p in got["parts"]] == [K.REGISTRATION, K.REGISTRATION, K.WORTH] and got["kinds"] == [K.WORTH, K.REGISTRATION]
    assert got["explanation"].startswith("Not checked: 'in Sikkim'; 'a positive net worth'. Proven: GST") and got["verdict"] == "Unable to Verify"


def test_a_declaration_and_an_empty_row_have_a_kind():
    row = {"check_types": ["declaration"], "parts": [{"part": "Declaration", "check_type": "declaration", "formality": True}]}
    assert K.label(row)["kinds"] == [K.DECLARATION] and K.label({"check_types": [], "parts": []})["kinds"] == [K.OTHER]
