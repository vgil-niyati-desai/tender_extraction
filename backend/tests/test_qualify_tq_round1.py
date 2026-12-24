"""Fix round 1 (DECISIONS 17), technical rows: causes that cost a right answer, each with the way it must not be turned round."""
from types import SimpleNamespace

import pytest

from backend.app.qualify_tq import evidence as E
from backend.app.qualify_tq import items as I
from backend.app.qualify_tq import match as M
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


def _apart(text, slabs, clause, marks=10, **kw):
    """A row whose marks table a reading keeps apart from its text."""
    return {"id": "T", "title": "A row", "description": text, "max_marks": marks, "evidence_required": "", "slabs": [{"label": a, "marks": m} for a, m in slabs], "clause_text": clause, **kw}


@pytest.mark.parametrize("row, kind, at", [
    (_apart("Presence of the bidder in dairy software. (Year of operations).", [("5 to 10 yrs.", 5), ("> 10yrs", 10)], "1. \nPresence of the bidder in dairy software. (Year of \noperations). \n5 to 10 yrs. \n5 \n \n10 \n> 10yrs \n10"), "bands", {7: 5.0, 12: 10.0}),
    (_apart("Experience in dairy ERP.", [("5 marks per Project / Implementation", 5)], "Experience in dairy ERP. \n5 marks per Project \n/ Implementation \n10"), "per_unit", {1: 5.0, 2: 10.0}),
    (_apart("Experience in dairy ERP in last 5 years", [("Order value < 5cr", 5), ("Order value> 5cr", 10)], "Experience in dairy ERP in last 5 years \nOrder value < 5cr : 5 \n \nOrder value> 5cr :10 \n10"), "bands", {4e7: 5.0, 6e7: 10.0})])
def test_a_marks_table_kept_apart_from_the_text_is_read(row, kind, at):
    s = S.read(I.with_printed_slabs(row))
    assert (s["kind"], s["readable"]) == (kind, True) and {v: S.marks_for(s, v) for v in at} == at


def test_certificates_that_stand_only_in_the_marks_table_are_looked_for(monkeypatch):
    seen = []
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: seen.append(label) or {"unit": label, "marks": marks, "status": "possible", "evidence_ids": [], "_evidence": [], "why": ["x"], "to_get": None})
    row = _apart("Quality Certifications (Attach Copy of Certificates)", [("ISO 27001 or ISO 20000", 5), ("CMM Lev. 3 & up", 5)],
                 "7. Quality Certifications (Attach Copy of Certificates) \nISO 27001 or \nISO 20000 \n5 \n10  \nCMM Lev. 3 & up \n5")
    got = M.evaluate_item(SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=None, identity={}, ambiguities=[]), row)
    assert seen == ["ISO 27001 or ISO 20000", "CMM Lev. 3 & up"] and got["marks_calculated"] and got["possible_marks"] == 10.0


@pytest.mark.parametrize("row", [
    _apart("Turnover of the company", [("Rs. 2 to 5 Crore", 5), ("> Rs. 5 Crore", 10)], "Turnover of the company \nRs. 2 to 5 Crore \n5"),                                  # the clause is cut: one slab is not printed there
    _apart("a) Cloud ERP b) Mobile add-on", [("2 Marks / project", 2)], "a) Cloud ERP b) Mobile add-on \n2 Marks / project \n2 Marks / project \n10"),                         # a rate for each of two parts
    _apart("Experience", [("1 project", 5), ("2 projects", 10)], "Experience \n1 project 4 \n2 projects 10"),                                                                 # another figure than the printed one
    _apart("Experience", [("1 project", 50)], "Experience 1 project 50"),                                                                                                     # more than the row's maximum
    _apart("Experience", [("1 project", 5)], ""),
    _apart("Experience. 1 project: 4 marks", [("1 project", 5)], "Experience 1 project 5"), _apart("Basis of Marking: 1 project: 8; 2 or more projects: 10", [("1 project", 5)], "1 project 5")])
def test_must_not_use_a_slab_the_tender_does_not_print_so(row):
    assert I.with_printed_slabs(row) is row
