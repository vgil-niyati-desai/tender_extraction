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


@pytest.mark.parametrize("text, left", [
    ("Marks for GST, PAN and COI. No slab table or sub-criteria are provided in the RFP; the 5 marks are allocated to this single criterion.", "Marks for GST, PAN and COI."),
    ("5 marks per project, maximum 25. (Note: Column indicates 20 marks allocated, but text says max 25).", "5 marks per project, maximum 25. .")])
def test_what_the_reading_wrote_about_the_row_is_not_asked(text, left):
    from backend.app.qualify_tq import whole_row as W
    assert " ".join(W.without_notes(text).split()) == left


@pytest.mark.parametrize("text", ["(Note: projects below Rs. 5 crore are not counted.)", "No marks for projects outside Goa.", "No marks shall be given for incomplete projects.", "(Note: the tenderer states the number of users.)",
                                  "(Note: RFP cost is to be paid online.)", "No slab above 100 mm thickness."])
def test_must_not_take_a_condition_for_a_note_of_the_reading(text):
    from backend.app.qualify_tq import whole_row as W
    assert W.without_notes(text) == text


def test_an_abbreviated_paper_is_written_out_in_the_question(monkeypatch):
    seen = []
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: seen.append(req) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=None, identity={}, ambiguities=[])
    for text in ("GST, PAN and COI: 5 marks", "GST, PAN and Certificate of Incorporation (COI): 5 marks"):
        M.evaluate_item(ctx, {"id": "T", "title": "Regulatory documentation (GST, PAN)", "description": text, "max_marks": 5, "evidence_required": ""})
    assert all(q.count("Certificate of Incorporation") == 1 and "COI" not in q for q in seen) and len(seen) == 2


# ---------------------------------------------------------------- 'similar works' that the row does not define


def _judged(attributes, **kw):
    a = {"project": "Portal of a labour board", "status": "close", "work_type": "close", "shows": [1, 2], "missing": [], "caveats": ["related but different kind of system (work type close): counts at most as Partially Meets"], **kw}
    return {"attributes": [{"n": n, "text": t, "core": c} for n, (t, c) in enumerate(attributes, 1)], "assessments": [a]}


SCOPE = [("Development of a web portal, chatbot and WhatsApp bot", True), ("Work performed in India", True)]                  # taken from the tender's subject, not from the row
SIMILAR = "The bidder should have minimum 5 years of experience in similar works in India."


def test_similar_work_that_nobody_defined_may_be_of_a_close_kind():
    part = _judged(SCOPE)
    E.settle_similar(part, SIMILAR)
    assert part["assessments"][0]["status"] == "match" and part["assessments"][0]["caveats"] == []


@pytest.mark.parametrize("part, requirement", [
    (_judged(SCOPE, shows=[2], missing=[1]), SIMILAR), (_judged(SCOPE, shows=[2]), SIMILAR), (_judged(SCOPE, work_type="different"), SIMILAR), (_judged(SCOPE, status="related"), SIMILAR), (_judged(SCOPE, disputed=True), SIMILAR),
    (_judged(SCOPE, caveats=["related but different kind of system (work type close): counts at most as Partially Meets", "only one of the two readings lists it"]), SIMILAR),
    (_judged(SCOPE, caveats=["its papers are dated after the bid"]), SIMILAR),
    (_judged(SCOPE), "Experience in similar works. Similar work means a web portal for a sports body."), (_judged(SCOPE), "Two similar ERP projects in India."),
    (_judged([("Road resurfacing works", True)], shows=[1]), "Similar works of road resurfacing in the last 5 years."),        # the row names its kind; no word table knows it
    (_judged([("Hospital housekeeping", True)], shows=[1]), "Three such contracts for hospital housekeeping."), (_judged([], shows=[]), SIMILAR)])
def test_must_not_make_another_kind_of_work_similar(part, requirement):
    before = [dict(a) for a in part["assessments"]]
    E.settle_similar(part, requirement)
    assert part["assessments"] == before


# ---------------------------------------------------------------- years in a line of work: the official register first


def _years_row(monkeypatch, since, text, marks=10):
    asked = []
    monkeypatch.setattr(E, "registered_since", lambda ctx, field: {"year": since, "clear": True, "evidence": {"id": "r", "pms_doc_id": "d", "file_name": "copyright.pdf", "page": 1, "quote": f"{since} IND"}} if since else None)
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: asked.append(cat) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    from datetime import date
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={"incorporated": date(1997, 1, 1)}, ambiguities=[])
    return M.evaluate_item(ctx, {"id": "T", "title": "Years in software development", "description": text, "max_marks": marks, "evidence_required": ""}), asked


SLABS = "Experience of the company in software development. 5 to 10 yrs = 5 marks; > 10 yrs = 10 marks"


def test_the_register_alone_settles_a_years_row_without_the_judge(monkeypatch):
    row, asked = _years_row(monkeypatch, 2008, SLABS)
    assert (row["verdict"], row["proven_marks"]) == ("Meets", 10.0) and "experience_similar_works" not in asked and "Copyright Register since 2008" in row["summary"]


@pytest.mark.parametrize("since, text", [(2019, SLABS), (None, SLABS), (2008, "Years of completed software projects delivered to clients. 5 to 10 yrs = 5 marks; > 10 yrs = 10 marks")])
def test_past_work_is_still_read_when_the_register_is_not_enough(monkeypatch, since, text):
    row, asked = _years_row(monkeypatch, since, text)
    assert "experience_similar_works" in asked and row["proven_marks"] < 10.0


# ---------------------------------------------------------------- words that stood in no question: do they ask for more?

ROW = "ISO 9001 or ISO 14001 certificate\nBidder shall hold ISO 9001 or ISO 14001 certificate. Any one of the two is sufficient for 3 marks."
CLEAR = {"more": [], "nothing_more": [{"words": "Any one of the two is sufficient for 3 marks", "why": "marks"}]}


def _two(first, second):
    answers = {"a": first, "b": second}
    calls = []
    return SimpleNamespace(enabled=True, fast_model="a", judge_model="b", json_call=lambda p, s, u, model=None, **k: calls.append(model) or answers[model]), calls


def test_words_about_the_marking_are_cleared_when_both_models_say_so():
    from backend.app.qualify_tq import asked as A
    llm, calls = _two(CLEAR, CLEAR)
    assert A.leftover_asks_nothing(llm, ROW, ["The bidder should have a valid ISO 9001 certificate."], ["sufficient"]) and calls == ["a", "b"]


@pytest.mark.parametrize("answer", [
    None, {}, [], {"more": [{"words": "sufficient", "asks": "x"}], "nothing_more": CLEAR["nothing_more"]}, {"more": [], "nothing_more": []}, {"nothing_more": CLEAR["nothing_more"]},
    {"more": [], "nothing_more": [{"words": "Any one of the two", "why": "marks"}]},                               # the word itself is not accounted for
    {"more": [], "nothing_more": [{"words": "One is sufficient for marks", "why": "marks"}]},                      # not the row's words
    {"more": [], "nothing_more": [{"words": "Any one of the two is sufficient for 3 marks", "why": "unclear"}]},
    {"more": [], "nothing_more": [{"words": "Any one of the two is sufficient for 3 marks", "why": "repeats", "question": 7}]}, {"more": [], "nothing_more": [{"words": "Any one of the two is sufficient for 3 marks", "why": "repeats"}]}])
@pytest.mark.parametrize("order", [0, 1])
def test_must_not_clear_a_word_without_two_full_answers(answer, order):
    from backend.app.qualify_tq import asked as A
    llm, _ = _two(*((answer, CLEAR) if order == 0 else (CLEAR, answer)))
    assert not A.leftover_asks_nothing(llm, ROW, ["The bidder should have a valid ISO 9001 certificate."], ["sufficient"])


def test_must_not_clear_a_figure_with_its_unit_whatever_the_models_say():
    from backend.app.qualify_tq import asked as A
    row = "Experience\nOne dairy project of Rs. 5 crore: 10 marks"
    yes = {"more": [], "nothing_more": [{"words": "One dairy project of Rs. 5 crore: 10 marks", "why": "marks"}]}
    llm, calls = _two(yes, yes)
    assert not A.leftover_asks_nothing(llm, row, ["One dairy project"], ["5"]) and not calls
    assert not A.leftover_asks_nothing(llm, row, [], ["project"]) and not calls                                  # nothing was asked at all


@pytest.mark.parametrize("text, asked", [
    ("Cumulative turnover (in INR crores) with positive net worth in the last 3 financial years. More than 5 crores: 3 marks; 15 crores and above: 6 marks", None),
    ("Average annual turnover of Rs. 5 crore in the last three financial years and a positive net worth of Rs. 7 crore as on 31.03.2025: 6 marks.", "7"),
    ("Average annual turnover of Rs. 5 crore in the last three financial years and a net worth of not less than Rs. 5 crore: 6 marks.", "5")])
def test_a_slab_of_the_turnover_is_no_least_net_worth(monkeypatch, text, asked):
    from datetime import date
    from backend.tests.test_qualify_tq_whole_row import turnover_of
    said = []
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "turnover", lambda *a: {**turnover_of(20)(*a), "net_worth": "Meets"})
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: said.append(req) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Meets", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {}))
    M.evaluate_item(ctx, {"id": "T", "title": "Annual turnover", "description": text, "max_marks": 6, "evidence_required": ""})
    assert [q for q in said if "not less than" in q] == ([] if asked is None else [q for q in said if f"Rs. {asked} Crore" in q]) and bool(asked) == any("not less than" in q for q in said)


@pytest.mark.parametrize("text, asked", [
    ("Award of marks for submission of regulatory documentation including GST, PAN, and COI.", "The bidder should have GST registration, PAN and Certificate of Incorporation."),
    ("Regulatory documentation (GST, PAN). Copies of GST registration certificate and PAN card shall be attached", "The bidder should have GST registration and PAN."), ("GST registration certificate", "The bidder should have GST registration."),
    ("GST registration in the State of Goa", None), ("GST, PAN and MSME certificate", None), ("GST registration valid for five years", None), ("GST or PAN", None), ("GST, PAN etc.", None), ("Class-I contractor registration and GST", None),
    ("GST registration of the consortium partner", None), ("PAN and GST with no pending returns", None), ("GST registration for at least 3 years", None), ("Udyam registration", None), ("GST active since 2018", None)])
def test_only_the_three_papers_the_check_reads_are_asked_in_our_own_words(text, asked):
    assert M.only_three_papers(text) == asked
