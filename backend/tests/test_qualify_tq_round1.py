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
    ("Furnish details of similar works stating client name, value and date.", "Furnish details of similar works."),
    ("Marks will be awarded based on the documents submitted. Three dairies computerised.", "Three dairies computerised.")])
def test_the_columns_of_a_list_to_hand_in_are_no_condition_of_a_project(text, asked):
    assert E.without_columns(text) == asked


def test_the_question_itself_is_free_of_such_columns():
    asked = E.conditions({"title": "Past experience of similar assignments (Website/Software/Mobile App)", "description": "5 Marks per project (Max 4 Projects). Score will be given on the basis of documentary proofs. Bidder must attach list "
                          "of main assignments performed during last 3 years indicating Subject of assignment, Year, and Customer with contact details (fax, phone, e-mail)."})
    assert "last 3 years" in asked and asked.count("last 3 years") == 1 and not any(w in asked for w in ("Subject", "Customer", "phone", "documentary"))


@pytest.mark.parametrize("text", [
    "Attach list of works indicating client name, value and year of completion for a State Government.",       # a kind of client
    "Submit a list of projects showing completion in the last 3 years.", "Furnish details of similar works stating client name and date of completion.", "Submit a list of works showing details for each location.", "Attach list indicating projects above Rs. 5 crore.",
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
    got = I.with_printed_slabs(row)
    assert got["description"] == row["description"] and (got is row or got["slabs"] == [])                      # untouched where the row prints its marks or no clause is there; else the list is gone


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
    got = M.only_three_papers(text)
    assert (got and got[0]) == asked


@pytest.mark.parametrize("text", ["GST, PAN and company registration certificate: full marks", "GST, PAN and firm registration", "GST registration and statutory registrations and legal documents", "GST, PAN and trade licence", "PAN and GST, other documents",
                                  "Statutory documents: GST, PAN, labour registration", "GST, PAN, legal documents", "GST and certificates", "GST and PAN of the bidder and its firm"])
def test_another_paper_the_row_asks_for_is_never_dropped(monkeypatch, text):
    assert M.only_three_papers(text) is None
    asked = []
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: asked.append((req, k.get("ours"))) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=None, identity={}, ambiguities=[])
    M.registration(ctx, {"id": "T", "title": "", "description": text, "max_marks": 5}, {"kind": "all_or_nothing", "bands": [], "target": None, "max_marks": 5.0, "readable": True})
    assert asked and not asked[0][1] and text.split(",")[0].split(" and ")[0] in asked[0][0]                    # the row's own text, with PQ's last word


# ---------------------------------------------------------------- independent review of a28eda9 (24 Dec): each of these read Meets, or gave marks nobody proved


def _past(monkeypatch, points, text, title="Dairy projects", **kw):
    """The whole row; the judge's list of points is ``points``, the project shows all of them and is finished."""
    from datetime import date
    from backend.app.qualify import pipeline

    def judged(c, crit):
        e = {"id": "e1", "pms_doc_id": "d", "file_name": "done.pdf", "document_type": "Completion Certificate", "document_date": "2025-01-01", "page": 1, "quote": kw.get("quote", "has successfully completed the dairy project"), "values": {}, "client": "A Dairy"}
        a = {"project": kw.get("project", "Dairy one"), "project_id": "p1", "status": "match", "work_type": "same", "shows": list(range(1, len(points) + 1)), "missing": [], "caveats": [], "evidence_ids": ["e1"], "date_evidence_ids": [],
             "value_evidence_ids": [], "dates": [], "judge_reason": "", "alternatives_quoted": []}
        return {"id": crit["id"], "requirement": crit["requirement"], "check_types": ["similar_experience"], "verdict": "Meets", "explanation": "", "evidence": [e], "gaps": [], "fixable": [], "review_reasons": [],
                "parts": [{"part": "asked", "check_type": "similar_experience", "verdict": "Meets", "explanation": "", "evidence_ids": ["e1"], "gaps": [], "attributes": [{"n": n, "text": t, "core": True} for n, t in enumerate(points, 1)], "assessments": [a]}]}
    monkeypatch.setattr(pipeline, "_judge_row", judged)
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}), pms=SimpleNamespace(get=lambda *a, **k: {"documents": []}))
    return M.evaluate_item(ctx, {"id": "T", "title": title, "description": text, "max_marks": 10, "evidence_required": ""})


def test_past_work_whose_every_word_is_a_point_of_the_judge_stands(monkeypatch):
    assert _past(monkeypatch, ["dairy project"], "One completed dairy project: 10 marks.")["verdict"] == "Meets"
    assert _past(monkeypatch, ["dairy project", "for a private client"], "One completed dairy project for a private client: 10 marks.")["verdict"] == "Meets"


@pytest.mark.parametrize("text, word", [
    ("One completed dairy project, not as a sub-contractor: 10 marks.", "contractor"), ("One completed dairy project with a team resident in Goa: 10 marks.", "Goa"), ("One completed dairy project for a private client only: 10 marks.", "private"),
    ("One completed dairy project, not as a consortium partner: 10 marks.", "consortium"), ("One completed dairy project, not for a contractor: 10 marks.", "contractor"), ("One completed dairy project as a consultant: 10 marks.", "consultant"),
    ("One completed dairy project other than as an agent: 10 marks.", "agent"), ("One completed dairy project without consultants: 10 marks.", "consultants")])
def test_a_condition_the_judge_left_out_of_its_points_holds_the_row(monkeypatch, text, word):
    row = _past(monkeypatch, ["dairy project"], text)
    assert (row["verdict"], row["proven_marks"], row["possible_marks"]) == ("Unable to Verify", 0.0, 10.0) and word in " ".join(row["to_confirm"])


@pytest.mark.parametrize("text", [
    "The contractor should enclose the certificate.", "10 marks, not exceeding 10 marks in total.", "Marks will not be added for further projects.", "No marks for incomplete bids.", "It is a yes/no criterion.", "Bidders not submitting the paper get nil.",
    "The bidder or its consortium partner should have done the work.", "No extra credit for more centres.", "Decision of the committee shall be final and not open to claim."])
def test_a_not_about_marks_or_the_bid_is_no_condition(text):
    from backend.app.qualify_tq import whole_row as W
    assert W.negated(text, []) == []


def test_a_party_the_judge_did_look_at_holds_nothing(monkeypatch):
    assert _past(monkeypatch, ["dairy project", "not as a consortium partner"], "One completed dairy project, not as a consortium partner: 10 marks.")["verdict"] == "Meets"


def test_the_name_of_a_project_answers_no_condition(monkeypatch):
    assert _past(monkeypatch, ["dairy project"], "One completed dairy project in Goa: 10 marks.", project="Dairy project in Goa")["proven_marks"] == 0.0


@pytest.mark.parametrize("quote, stands", [("completed the dairy project, work order 12, total value Rs. 25,00,000/-", True), ("completed the dairy project", False)])
def test_a_single_order_of_a_value_needs_one_paper_that_states_it(monkeypatch, quote, stands):
    row = _past(monkeypatch, ["dairy project", "value of Rs. 20 lakhs or more"], "10 marks per completed dairy project under a single work order valued at Rs. 20 lakhs or more.", quote=quote)
    assert (row["proven_marks"] == 10.0) is stands


def _cert(monkeypatch, text):
    from backend.app.qualify import pipeline
    from backend.tests.test_qualify_tq_whole_row import pq_answer
    monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit: pq_answer("certification", "met")(c, None, crit["requirement"], None))
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=None, identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}), company_docs=lambda: [])
    return M.evaluate_item(ctx, {"id": "T", "title": "Quality certificate", "description": text, "max_marks": 10, "evidence_required": ""})


@pytest.mark.parametrize("text", [
    "Valid ISO 27001 certificate: 10 marks. (Note: only certificates issued by a NABCB body for the Goa office are counted.)", "Valid ISO 27001 certificate: 10 marks. Note: the certificate must cover the Goa office.",
    "Valid ISO 27001 certificate: 10 marks. (Note: the tender states that only certificates issued by a NABCB body are counted.)", "Valid ISO 27001 certificate: 10 marks. (* certificate of the Goa office only)"])
def test_what_a_note_asks_is_a_condition(monkeypatch, text):
    assert _cert(monkeypatch, "Valid ISO 27001 certificate: 10 marks.")["verdict"] == "Meets"
    row = _cert(monkeypatch, text)
    assert (row["verdict"], row["proven_marks"]) == ("Unable to Verify", 0.0) and row["to_confirm"]


@pytest.mark.parametrize("text, amount", [
    ("Average annual turnover of Rs. 5 crore and a positive net worth not below Rs. 10 crore: 10 marks.", "10"), ("Average annual turnover of Rs. 5 crore and a positive net worth (minimum Rs. 7 crore): 10 marks.", "7"),
    ("Average annual turnover of Rs. 5 crore and a positive net worth in excess of Rs. 8 crore: 10 marks.", "8"), ("Average annual turnover of Rs. 5 crore and positive net worth as on 31.03.2025 amounting to Rs. 9 crore: 10 marks.", "9"),
    ("Average annual turnover with positive net worth of Rs. 10 crore. Slabs: 5 crore = 5 marks; 10 crore = 10 marks.", "10"), ("Average annual turnover with positive net worth of not less than Rs. 10 crore. Slabs: 5 crore = 5 marks; 10 crore = 10 marks.", "10")])
def test_an_amount_asked_of_the_net_worth_is_always_asked(monkeypatch, text, amount):
    from datetime import date
    from backend.tests.test_qualify_tq_whole_row import turnover_of
    said = []
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "turnover", lambda *a: {**turnover_of(20)(*a), "net_worth": "Meets"})
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: said.append(req) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {}))
    row = M.evaluate_item(ctx, {"id": "T", "title": "Annual turnover", "description": text, "max_marks": 10, "evidence_required": ""})
    assert any(f"not less than Rs. {amount} Crore" in q for q in said) and row["proven_marks"] == 0.0 and row["verdict"] != "Meets"


@pytest.mark.parametrize("slabs, clause", [
    ([("1 project", 10), ("5 projects", 10)], "Dairy projects \n1 project \n4 \n10 \n5 projects \n10"),                 # 10 is the column of the maximum, 4 the slab's own marks
    ([("1 project", 10)], "Dairy projects \n1 project 4, 5 projects 10"), ([("1 project", 4)], "Dairy projects \n1 project 4, 5 projects 10")])  # the reading left a slab out
def test_marks_that_are_not_the_slabs_own_are_not_taken(slabs, clause):
    got = I.with_printed_slabs(_apart("Dairy projects completed", slabs, clause))
    assert "Slabs" not in got["description"] and got["slabs"] == []


def test_a_row_whose_marks_table_is_not_confirmed_is_scored_by_a_person(monkeypatch):
    from backend.app.qualify import pipeline
    from backend.tests.test_qualify_tq_whole_row import pq_answer
    monkeypatch.setattr(pipeline, "_judge_row", lambda c, crit: pq_answer("certification", "met")(c, None, crit["requirement"], None))
    ctx = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=None, identity={}, ambiguities=[], doc=lambda *a, **k: ({}, {1: "x"}), company_docs=lambda: [])
    row = M.evaluate_item(ctx, _apart("Valid ISO 9001 certificate", [("ISO 9001", 10)], "Valid ISO 9001 certificate \n4 \n10"))
    assert (row["marks_calculated"], row["proven_marks"], row["needs_person_marks"], row["verdict"]) == (False, 0.0, 10.0, "Unable to Verify") and "a person scores it" in row["summary"].lower()


def test_readings_that_count_different_things_are_never_put_side_by_side():
    def bands(measure, *b):
        return {"kind": "bands", "readable": True, "measure": measure, "max_marks": 10, "flags": [], "bands": [{"lo": lo, "lo_inc": True, "hi": hi, "hi_inc": False, "marks": m, "label": str(lo)} for lo, hi, m in b]}
    assert R.side_by_side(bands("years", (5, 10, 5), (10, None, 10)), [bands("projects", (5, 10, 5), (10, None, 10)), bands("years", (6, 10, 5), (10, None, 10))]) is None
    assert R.side_by_side(bands("years", (5, 10, 5), (10, None, 10)), [bands("years", (6, 10, 5), (10, None, 10)), bands("years", (5, 10, 4), (10, None, 10))]) is not None


@pytest.mark.parametrize("row, left", [
    ("Turnover\nTurnover audited by a firm empanelled with the CAG: 10 marks", ["empanelled"]), ("Certificate\nISO 9001 issued to the bidder: 5 marks", ["issued"]), ("Staff\n50 employees resident in Goa: 5 marks", ["Goa"]),
    ("Certificate\nISO 9001 of a NABCB body: 5 marks", ["NABCB"]), ("Projects\nOne dairy project except pilot works: 5 marks", ["except"])])
def test_must_not_clear_a_word_that_always_asks_for_something(row, left):
    from backend.app.qualify_tq import asked as A
    llm, calls = _two(*[{"more": [], "nothing_more": [{"words": row.split("\n")[1], "why": "marks"}]}] * 2)
    assert not A.leftover_asks_nothing(llm, row, ["x"], left) and not calls


def test_the_models_are_told_only_what_was_answered_with_yes():
    from backend.app.qualify_tq import stand
    past = {"id": "T", "requirement": "One dairy project in Goa", "verdict": "Unable to Verify", "parts": [{"attributes": [{"n": 1, "text": "dairy project", "core": True}]}]}
    assert stand.answered({"kind": M.I.EXPERIENCE, "pq": [past], "past": [past], "units": []}) == [] and stand.answered({"kind": M.I.TURNOVER, "pq": [], "units": []}) == []
    said = stand.answered({"kind": M.I.EXPERIENCE, "pq": [past], "past": [past], "units": [{"unit": "Dairy one", "status": "proven"}]})
    assert said == ["every project that is counted shows: dairy project", "shown and proven: Dairy one"]


@pytest.mark.parametrize("field", ["software support and maintenance services", "IT enabled services"])
def test_the_register_alone_settles_only_years_of_development(monkeypatch, field):
    row, asked = _years_row(monkeypatch, 2008, f"Experience of the company in {field}. 5 to 10 yrs = 5 marks; > 10 yrs = 10 marks")
    assert "experience_similar_works" in asked


def test_two_certificates_joined_by_and_are_no_plain_name():
    assert not E.only_a_name("ISO 9001 and ISO 27001") and E.only_a_name("ISO 9001 or ISO 27001")
