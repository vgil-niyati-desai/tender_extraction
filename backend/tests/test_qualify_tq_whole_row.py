"""Nothing a row prints is lost between its text and the question asked. No model."""
import re
from datetime import date
from types import SimpleNamespace

import pytest

from backend.app.qualify_tq import evidence as E
from backend.app.qualify_tq import match as M
from backend.app.qualify_tq import stand
from backend.app.qualify_tq import whole_row as W

@pytest.fixture(autouse=True)
def _own_guard(monkeypatch):
    """These tests are about the rows, not about who has the last word: our own guard, whatever the setting in the code."""
    from backend.app.qualify_tq import stand as last
    monkeypatch.setattr(last, "MODE", "own"), monkeypatch.setattr(last, "WINNER", None)



def item(title, description, marks=10, **kw):
    return {"id": "TQ-1", "title": title, "description": description, "max_marks": marks, "evidence_required": None, **kw}


@pytest.mark.parametrize("title, text, won", [
    ("Dairy ERP", "10 Marks per project shall be awarded to bidders who have successfully executed a dairy ERP under a single work order valued at Rs 20 lakhs or more.", "single work order valued at Rs 20 lakhs"),
    ("Tax software", "Tax software in any 1 municipal corporation = 15 Marks.", "in any 1 municipal corporation"),
    ("Similar works", "(i) One work of road resurfacing of value Rs. 8 crore or above - 8 marks (ii) Two such works - 12 marks (iii) Three such works - 15 marks", "road resurfacing of value Rs. 8"),
    ("Past projects", "3 or more projects for a State Government: 10 marks; 1 to 2 projects for a State Government: 5 marks", "projects for a State Government")])
def test_a_condition_in_the_marks_sentence_is_asked(title, text, won):
    assert won.lower() in E.conditions(item(title, text)).lower()


@pytest.mark.parametrize("title, text", [
    ("ERP projects", "1-2 projects: 5 marks; 3 or more projects: 10 marks"), ("ERP projects", "5 marks per project (Max 4 projects), otherwise nil."), ("ERP projects", "Full marks if complied, else zero."),
    ("Market position", "Leader: 5 marks; Challenger: 3 marks; Niche: 1 mark"),                        # each slab names something else: the scheme's business
    ("Order value of ERP projects", "Order value < 5cr : 5 marks; Order value > 5cr : 10 marks"), ("ERP projects", "2 marks/project. (Note: the column says 20 marks.)")])
def test_plain_marking_adds_no_condition(title, text):
    assert W.from_marks(item(title, text), f"{title}.") == ""


def test_what_no_question_held_is_named():
    row = item("Technical staff", "At least 20 certified welders: 10 marks")
    assert W.unasked(row, ["at least 20 employees on its payroll"]) == ["certified", "welders"]
    assert W.unasked(item("Live UCBs", "Live CBS in UCBs"), ["Live core banking solution in urban co-operative banks"]) == []


@pytest.mark.parametrize("text, each", [
    ("Valid ISO 9001 and ISO 27001 certificates", ["ISO 9001", "ISO 27001"]), ("ISO 9001, 27001 & CMMI Level 3", ["ISO 9001", "ISO 27001", "CMMI Level 3"]), ("ISO 9001 or ISO 27001", []),
    ("ISO 9001:2015, ISO 27001:2022 or ISO 20000", []), ("ISO 9001 and (ISO 27001 or ISO 20000)", ["ISO 9001", "ISO 27001 or ISO 20000"]), ("any one of ISO 9001, ISO 27001 and ISO 20000", []),
    ("ISO 9001, ISO 9001:2015", [])])
def test_certificates_joined_by_and_are_each_asked(text, each):
    assert M._all_of(text) == each


CTX = SimpleNamespace(llm=SimpleNamespace(enabled=False, unguarded="test of the rules alone"), tender={}, bid_date=date(2026, 6, 1), identity={}, company_docs_of=lambda *a: [])


def unit(status):
    return lambda ctx, it, label, n, marks=None: {"unit": label, "marks": marks, "status": status[label], "evidence_ids": [], "_evidence": [], "why": [], "to_get": None}


@pytest.mark.parametrize("held, verdict, marks", [({"ISO 9001": "proven", "ISO 27001": "proven"}, "Meets", 10.0), ({"ISO 9001": "proven", "ISO 27001": "not shown"}, "Unable to Verify", 0.0)])
def test_two_certificates_give_the_marks_only_together(monkeypatch, held, verdict, marks):
    monkeypatch.setattr(E, "cert_unit", unit(held))
    row = M.evaluate_item(CTX, item("Quality certification", "Bidder holding valid ISO 9001 and ISO 27001 certificates: 10 marks, otherwise nil."))
    assert (row["evidence_verdict"], row["proven_marks"]) == (verdict, marks)


@pytest.mark.parametrize("text, status", [("At least 50 employees on its payroll: 10 marks, else nil.", "proven"), ("At least 50 crane operators on its payroll: 10 marks, else nil.", "possible")])
def test_a_kind_of_staff_is_not_proven_by_a_number_of_employees(monkeypatch, text, status):
    asked = []

    def ask(ctx, it, requirement, category, **kw):
        asked.append(requirement)
        e = {"id": "e1", "pms_doc_id": "d", "file_name": "epf.pdf", "document_type": "Other", "page": 1, "quote": "120 employees", "values": {}}
        return {"id": "TQ-1", "requirement": requirement, "check_types": ["personnel"], "verdict": "Meets", "explanation": "met", "evidence": [e], "gaps": [], "fixable": [], "review_reasons": [],
                "parts": [{"part": "staff", "check_type": "personnel", "verdict": "Meets", "explanation": "met", "evidence_ids": ["e1"], "gaps": []}]}
    monkeypatch.setattr(E, "ask_pq", ask)
    row = M.evaluate_item(CTX, item("Staff on payroll", text))
    assert "50 employees" in asked[0] and [u["status"] for u in row["units"]] == [status]


@pytest.mark.parametrize("title, text, asked, left", [
    ("School buildings", "1-2 buildings: 4 marks; 3-4 buildings: 8 marks", ["School buildings"], []),                                     # what the slabs count
    ("Hospital software", "1 hospital of 300 beds: 4 marks; 2 hospitals: 8 marks", ["Hospital software"], ["beds", "300"]),               # a size in one slab
    ("Ambulance fleet", "Fleet with 100 ambulances: 6 marks; fleet with 50 ambulances: 3 marks", ["Ambulance fleet"], ["100", "50"]),
    ("Turnover", "Turnover with a net worth of Rs. 90 crore: 5 marks.", ["turnover with a positive net worth"], ["90"]),                 # one label is no scale
    ("Core banking", "Core banking | 2 projects - 4 marks | 3 projects - 7 marks (only projects in scheduled banks count)", ["Core banking"], ["scheduled", "banks"])])
def test_what_a_flattened_table_prints_is_not_lost(title, text, asked, left):
    assert W.unasked(item(title, text), asked, ["2", "3", "1"]) == left


def test_a_second_thing_beside_a_certificate_is_not_proven_by_it(monkeypatch):
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: {"unit": label, "marks": marks, "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None})
    row = M.evaluate_item(CTX, item("Quality certification", "Valid ISO 9001 certificate issued by a body accredited in Norway: 10 marks."))
    assert row["evidence_verdict"] == "Unable to Verify" and any("a person decides" in x for x in row["needs_review"]) and row["proven_marks"] == 0.0 and "Norway" in " ".join(row["to_confirm"])


@pytest.mark.parametrize("row_type, questions, field, kinds", [
    ("experience", ["experience_similar_works"], False, ["past work"]), ("turnover", ["net_worth"], False, ["turnover", "net worth"]), ("other_financial", ["solvency"], False, ["solvency"]),
    ("years", ["years_in_business"], False, ["company age"]), ("years", ["years_in_business", "experience_similar_works"], True, ["years in a field"]),
    ("ownership", ["", "experience_similar_works"], False, ["OEM", "past work"]), ("person", [], False, ["person"]), ("other_financial", [""], False, ["other"])])
def test_every_row_carries_the_kinds_of_its_conditions(row_type, questions, field, kinds):
    from backend.app.qualify_tq import items as I
    assert I.condition_kinds(row_type, questions, field) == kinds and set(kinds) <= set(I.CONDITION_KINDS)


def test_a_failed_row_and_a_row_for_a_person_carry_a_kind_too():
    assert M._failed(item("x", "y"), ValueError("z"))["condition_kinds"] == ["other"]
    assert M.evaluate_item(CTX, item("Technical presentation", "Presentation before the committee: 10 marks"))["condition_kinds"] == ["person"]


def test_of_a_choice_one_whole_branch_is_enough():
    asked = [{"words": "NABL accreditation", "either": "a1"}, {"words": "recognition by BIS", "either": "a2"}, {"words": "own laboratory", "either": None}]
    assert stand.choices_asked(asked, W.limits("a valid NABL accreditation")) == {"a"} and stand.choices_asked(asked, W.limits("a laboratory")) == set()


def test_numbers_in_words_and_joining_words_raise_no_alarm(monkeypatch):
    def ask(ctx, it, requirement, category, **kw):
        e = {"id": "e1", "pms_doc_id": "d", "file_name": "epf.pdf", "document_type": "Other", "page": 1, "quote": "900 employees", "values": {}}
        return {"id": "TQ-1", "requirement": requirement, "check_types": ["personnel"], "verdict": "Meets", "explanation": "met", "evidence": [e], "gaps": [], "fixable": [], "review_reasons": [],
                "parts": [{"part": "staff", "check_type": "personnel", "verdict": "Meets", "explanation": "met", "evidence_ids": ["e1"], "gaps": []}]}
    monkeypatch.setattr(E, "ask_pq", ask)
    for text in ("The agency should have at least 500 employees. For having five hundred employees full 10 marks, else nil.", "At least 75 employees on its payroll. It is a yes/no criterion: 10 marks."):
        row = M.evaluate_item(CTX, item("Manpower strength", text))
        assert [u["status"] for u in row["units"]] == ["proven"], row["to_confirm"]


@pytest.mark.parametrize("page, says", [
    ("The annual turnover of M/s Alpha Software Technologies Pvt. Ltd. for FY 2023-24 is Rs. 12 crore.", False),                            # only its name
    ("The annual turnover of Alpha Software Ltd from software development and implementation for FY 2023-24 is Rs. 12 crore.", True),
    ("Turnover for FY 2023-24 is Rs. 12 crore. The company also sells software.", False), ("Revenue from development of software: Rs. 9 crore", True)])
def test_a_turnover_limit_is_not_proven_by_the_companys_name(page, says):
    assert E.states_the_segment(page, ["software", "development"], "Alpha Software Technologies Pvt. Ltd.") is says


REGISTER = "Extracts from the Register of Copyrights. Class and description of the work: Computer Software Work. Title of the work: HOSPITAL SMART. Year and country of first publication: 2008 IND"


@pytest.mark.parametrize("field, shown", [("software development", True), ("IT services", True), ("hospital software", True), ("GIS software", False), ("ERP", False), ("e-governance applications", False), ("road works", False)])
def test_a_software_copyright_shows_years_in_its_own_field_only(field, shown):
    ctx = SimpleNamespace(company_docs=lambda: [{"id": "c1", "document_type": "Copyright Registration", "file_name": "c.pdf"}], doc=lambda *a, **k: ({"file_name": "c.pdf"}, {1: REGISTER}))
    assert bool(E.registered_since(ctx, field)) is shown


def test_two_editions_are_one_certificate(monkeypatch):
    monkeypatch.setattr(E.C, "_held_iso", lambda ctx, x: [{"family": "9001:2008"}, {"family": "9001:2015"}, {"family": "20000-1"}])
    ctx = SimpleNamespace(company_docs_of=lambda *a: [])
    assert [n for n, _ in E.held_certificates(ctx, "ISO 9001:2015, ISO 9001 etc.")] == ["ISO 9001", "ISO 20000-1"]


@pytest.mark.parametrize("client, quotes, state", [
    ("Goa State Co-operative Bank", ["Alpha Ltd, Nagpur, Maharashtra"], ["Goa"]), ("City Bank Ltd", ["M/s Alpha Software Ltd, Nagpur, Maharashtra", "City Bank, Mysuru, Karnataka"], ["Karnataka"]),
    ("City Bank Ltd", ["M/s Alpha Software Ltd, Nagpur, Maharashtra"], []), ("City Bank Ltd", ["branches in Kerala and Goa"], [])])
def test_a_project_counts_for_its_clients_state_not_the_bidders(client, quotes, state):
    assert E._clients_state(client, [{"quote": q, "project_title": ""} for q in quotes], "Alpha Software Ltd") == state


@pytest.mark.parametrize("text, marks", [("Full marks if all modules are implemented in a single project.", 0.0), ("Full marks if all modules are implemented.", 10.0)])
def test_a_single_project_is_not_made_of_two(monkeypatch, text, marks):
    units = [{"unit": n, "status": "proven", "shown_items": x, "proven_items": x, "evidence_ids": [], "_evidence": [], "why": [], "to_get": None} for n, x in (("A", ["Payroll", "Stores"]), ("B", ["Accounts"]))]
    monkeypatch.setattr(E, "project_units", lambda *a, **k: ([dict(u) for u in units], []))
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: {"id": "x", "requirement": req, "check_types": [], "verdict": "Meets", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    row = M.evaluate_item(CTX, item("Modules (Payroll, Stores, Accounts)", text, proof="", evidence_required="work order"))
    assert row["proven_marks"] == marks and (row["evidence_verdict"] == "Meets") is (marks > 0)


def turnover_of(crore):
    return lambda ctx, it, s, text: {"fys": ["2023-24"], "period_how": "", "how": "average", "segment": None, "values": {"2023-24": crore * 1e7}, "open": [], "missing": [], "measure": crore * 1e7, "_evidence": []}


@pytest.mark.parametrize("text, proven", [("Average annual turnover from at least 3 government clients: 10 marks", 0.0), ("Average annual turnover of at least Rs. 3 crore: 10 marks", 10.0)])
def test_rupees_are_never_held_against_a_number_of_clients(monkeypatch, text, proven):
    monkeypatch.setattr(E, "turnover", turnover_of(9))
    row = M.evaluate_item(CTX, item("Average annual turnover", text))
    assert (row["proven_marks"] or 0.0) == proven and (row["evidence_verdict"] == "Meets") is (proven > 0)


def test_a_share_of_the_staff_is_no_number_of_employees(monkeypatch):
    asked = []
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: asked.append(req))
    row = M.evaluate_item(CTX, item("Staff on payroll", "At least 50% of the staff on payroll should be women: 10 marks"))
    assert not asked and not row["proven_marks"] and row["evidence_verdict"] == "Unable to Verify" and "share of the staff" in row["person_reason"]


@pytest.mark.parametrize("printed, rupees", [("1.85 Cr.", 1.85e7), ("3,00,00,000", 3e7), ("Rs. 24,00,000/-", 2.4e6), ("455130680.2", 455130680.2), ("0", None), (None, None), ("Refer document", None)])
def test_the_estimated_cost_comes_from_the_tenders_facts(printed, rupees):
    assert M.estimated_cost({"estimated_value": printed}) == (pytest.approx(rupees) if rupees else None)


def test_the_rows_maximum_is_no_part_of_the_question():
    assert "15" not in E.conditions(item("ERP projects", "ERP projects for dairies in Goa. Maximum Marks: 15", 15)) and "Goa" in E.conditions(item("ERP projects", "ERP projects for dairies in Goa. Maximum Marks: 15", 15))


@pytest.mark.parametrize("guard, stands", [(lambda ctx, row: [], True), (lambda ctx, row: ["the place was not checked"], False), (lambda ctx, row: 1 / 0, False)])
def test_one_place_decides_whether_a_meets_may_stand_and_it_fails_closed(monkeypatch, guard, stands):
    seen = []
    monkeypatch.setattr(stand, "GUARD", lambda ctx, row: seen.append(row) or guard(ctx, row))
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: {"unit": label, "marks": marks, "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None})
    row = M.evaluate_item(CTX, item("Quality certification", "Valid ISO 9001 certificate: 10 marks."))
    assert (row["evidence_verdict"], row["proven_marks"]) == (("Meets", 10.0) if stands else ("Unable to Verify", 0.0))
    assert {"item", "kind", "asked", "tested", "units", "pq"} <= set(seen[0])


@pytest.mark.parametrize("text, only", [
    ("The bidder should be registered in India for at least 5 years.", True), ("Incorporated at least 5 years before the bid date.", True), ("Company should be operational since last 5 years.", True),
    ("The agency should be a company registered under the Companies Act, 1956/2013 for the last 5 years.", True), ("The firm must have been established at least five years ago.", True), ("Minimum age of the company: 5 years.", True),
    ("Registered as contractor with PWD for at least 5 years.", False), ("In the business of software development for at least 5 years.", False), ("Operating a call centre for at least 5 years.", False),
    ("Registered office in Goa for at least 5 years.", False), ("Turnover of the last 5 years.", False), ("Running hospitals for 5 years.", False), ("The company should be registered in India.", False)])
def test_plain_wordings_of_the_companys_age_and_nothing_else(text, only):
    assert W.asks_company_age_only(text) is only


def age_ctx(year):
    return SimpleNamespace(**{**CTX.__dict__, "identity": {"incorporated": date(year, 1, 1)}})


@pytest.mark.parametrize("year, verdict, marks", [(2000, "Meets", 10.0), (2024, "Does Not Meet", 0.0)])
def test_the_companys_age_is_a_fact(monkeypatch, year, verdict, marks):
    e = {"id": "e1", "pms_doc_id": "d", "file_name": "coi.pdf", "document_type": "Certificate of Incorporation", "page": 1, "quote": "incorporated", "values": {}}
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: {"id": "x", "requirement": req, "check_types": ["years_in_business"], "verdict": "Meets", "explanation": "", "evidence": [e], "review_reasons": [],
                                                                     "parts": [{"part": "age", "check_type": "years_in_business", "verdict": "Meets", "explanation": "", "evidence_ids": ["e1"]}]})
    row = M.evaluate_item(age_ctx(year), item("Age of the company", "The bidder should be registered in India for at least 5 years: 10 marks."))
    assert (row["evidence_verdict"], row["verdict"], row["proven_marks"]) == (verdict, verdict, marks)


@pytest.mark.parametrize("crore, both", [(9, "Meets"), (4, "Partially Meets"), (1, "Does Not Meet")])
def test_the_rows_answer_and_its_marks_say_the_same(monkeypatch, crore, both):
    monkeypatch.setattr(E, "turnover", turnover_of(crore))
    row = M.evaluate_item(CTX, item("Average annual turnover", "Average annual turnover: Rs. 3 crore to Rs. 5 crore: 5 marks; above Rs. 5 crore: 10 marks"))
    assert (row["evidence_verdict"], row["verdict"]) == (both, both)


def test_a_failed_call_is_no_missing_paper(monkeypatch):
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: {"id": "x", "requirement": req, "check_types": [], "verdict": "Unable to Verify", "explanation": "", "evidence": [], "review_reasons": [], "fixable": [], "gaps": [],
                                                                     "parts": [{"part": "p", "check_type": "personnel", "verdict": "Unable to Verify", "explanation": "the LLM judge did not answer; evidence was found but not judged", "evidence_ids": []}]})
    row = M.evaluate_item(CTX, item("Staff on payroll", "At least 50 employees on its payroll: 10 marks."))
    assert row["not_available_marks"] == 0.0 and row["needs_person_marks"] == 10.0 and "technical error" in row["person_reason"] and row["evidence_verdict"] == "Unable to Verify"


@pytest.mark.parametrize("change, gone", [({"status": "deleted"}, True), ({"description": "This criterion stands deleted vide Corrigendum-2."}, True), ({"description": "Deleted as per Corrigendum 1"}, True), ({}, False),
                                          ({"description": "Software from which old records are deleted: 10 marks"}, False)])
def test_a_deleted_row_is_not_scored(change, gone):
    assert M.is_deleted({**item("ERP", "ERP projects: 10 marks"), **change}) is gone
    if gone:
        row = M.evaluate_item(CTX, {**item("ERP", "ERP projects: 10 marks"), **change})
        assert row["max_marks"] == 0 and "deleted" in row["person_reason"]


@pytest.mark.parametrize("ids, percent, state", [(["A", "B"], 40, "reached"), (["A", "B"], 70, "open"), (["A", "B"], 90, "not reached"), ([], 60, "open"), (["A"], None, None)])
def test_the_least_marks_per_heading(ids, percent, state):
    rows = [{"id": "A", "max_marks": 10, "proven_marks": 8, "not_available_marks": 0}, {"id": "B", "max_marks": 10, "proven_marks": 0, "not_available_marks": 5}]
    got = M.heading_minimums(rows, {"category_minimums": [{"name": "Experience", "criterion_ids": ids, "min_percent": percent}]})
    assert [x["state"] for x in got] == ([state] if state else [])


@pytest.mark.parametrize("why, comes_back", [
    ("its quotes show only supply / hosting / maintenance, not development", True), ("its order is dated 2015-04-01, before the period the condition asks for (from 2019-04-01)", False),
    ("client City District Bank: another kind of bank than asked", False), ("its papers are dated after 2026-03-11, the date the requirement is judged at: order.pdf", False),
    ("it is the award of this tender itself (reference X on order.pdf); never past experience", False), ("only a panel letter: it shows neither an order nor work done", False)])
def test_a_project_pq_dropped_for_a_hard_fact_stays_dropped(why, comes_back):
    a = {"project": "Core banking", "status": "related", "work_type": "same", "shows": [1], "missing": [], "caveats": [why], "evidence_ids": ["e1"], "dates": []}
    ctx = SimpleNamespace(bid_date=date(2026, 3, 11), llm=SimpleNamespace(enabled=False))
    E.one_step_short(ctx, {"attributes": [{"n": 1, "text": "core banking"}], "assessments": [a]}, {"e1": {"id": "e1", "quote": "core banking"}}, "TQ-1", "Core banking in urban banks")
    assert (a["status"] == "close") is comes_back


ROWS = [{"id": "TQ-1", "title": "Quality certification", "description": "Valid ISO 9001 certificate: 60 marks.", "max_marks": 60}, {"id": "TQ-2", "title": "Presentation", "description": "Presentation: 40 marks", "max_marks": 40}]


@pytest.mark.parametrize("method, extra, note", [
    ({"marks_reliable": True, "total_technical_marks": 520}, [], None), ({"marks_reliable": False, "marks_note": "the scheme is printed twice", "total_technical_marks": 100}, [], "the scheme is printed twice"),
    ({"marks_reliable": False, "total_technical_marks": 100}, [], "could not be read reliably"), ({"total_technical_marks": 100}, [], None), ({"total_technical_marks": 520}, [], "add to 100 marks, the tender prints 520"),
    ({}, [], "total of technical marks is not known"), ({"marks_reliable": None, "total_technical_marks": "100"}, [], None),
    ({"total_technical_marks": 100}, [{"id": "TQ-3", "title": "x", "description": "y", "max_marks": 9, "status": "deleted"}], None)])
def test_when_nothing_may_be_scored(method, extra, note):
    got = M.why_no_marks({"evaluation_method": method, "tq_criteria": ROWS + extra})
    assert got is None if note is None else note in got


@pytest.mark.parametrize("reliable", [True, False])
def test_a_tender_with_unreliable_marks_shows_evidence_and_no_marks(monkeypatch, tmp_path, reliable):
    import json
    real = M.QualifyLLM
    monkeypatch.setattr(M, "QualifyLLM", lambda enabled: real(enabled=enabled, unguarded="test of the rules alone"))
    monkeypatch.setattr(M.C, "id_crosscheck", lambda ctx: None)
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: {"unit": label, "marks": marks, "status": "proven", "evidence_ids": ["e1"], "_evidence": [
        {"id": "e1", "pms_doc_id": "d", "file_name": "iso.pdf", "page": 1, "quote": "ISO 9001"}], "why": [], "to_get": None})
    method = {"marks_reliable": reliable, "marks_note": "the scheme is printed twice for two kinds of bidder", "total_technical_marks": 100, "category_minimums": [{"name": "All", "criterion_ids": ["TQ-1"], "min_percent": 50}]}
    (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {}, "evaluation_method": method, "tq_criteria": ROWS}))
    out = M.run(tmp_path / "rubric.json", tmp_path / "out", use_llm=False, offline=True)
    row, text = out["items"][0], (tmp_path / "out" / "tq_report.md").read_text()
    assert row["evidence_verdict"] == "Meets" and row["evidence"][0]["file_name"] == "iso.pdf"
    if reliable:
        assert row["proven_marks"] == 60.0 and out["totals"]["proven_marks"] == 60.0 and out["heading_minimums"][0]["state"] == "reached"
    else:
        assert all(x[k] is None for x in out["items"] for k in M.MARK_FIELDS) and all(out["totals"][k] is None for k in (*M.MARK_FIELDS, "max_marks", "tender_total")) and not out["heading_minimums"]
        assert "a person decides" in row["person_reason"] and "printed twice" in text and "proven_marks" not in text and " proven," not in text


STEP_ROW = "Average annual turnover: Rs. 3 crore to Rs. 5 crore: 5 marks; above Rs. 5 crore: 10 marks"


def staff_of(n):
    def ask(ctx, it, requirement, category, **kw):
        need = int(re.search(r"at least (\d+)", requirement).group(1)); met = n >= need
        e = {"id": "e1", "pms_doc_id": "d", "file_name": "epf.pdf", "document_type": "Other", "page": 1, "quote": f"{n} employees", "values": {}}
        return {"id": "x", "requirement": requirement, "check_types": ["personnel"], "verdict": "Meets" if met else "Unable to Verify", "explanation": "", "evidence": [e] if met else [], "gaps": [], "fixable": [], "review_reasons": [],
                "parts": [{"part": "staff", "check_type": "personnel", "verdict": "Meets" if met else "Unable to Verify", "explanation": "", "evidence_ids": ["e1"] if met else [], "gaps": []}]}
    return ask


@pytest.mark.parametrize("crore, answer, reached, nxt", [(9, "Meets", "above", None), (4, "Partially Meets", "3 crore", "above"), (1, "Does Not Meet", None, "3 crore")])
def test_rule_fifteen_turnover_has_one_answer_by_the_proven_marks(monkeypatch, crore, answer, reached, nxt):
    monkeypatch.setattr(E, "turnover", turnover_of(crore))
    row = M.evaluate_item(CTX, item("Average annual turnover", STEP_ROW))
    assert row["evidence_verdict"] == row["verdict"] == answer
    assert (reached in (row["step"]["reached"] or "").lower()) if reached else row["step"]["reached"] is None
    assert (nxt in (row["step"]["next"] or "").lower()) if nxt else row["step"]["next"] is None


@pytest.mark.parametrize("people, answer, marks", [(120, "Meets", 10.0), (60, "Partially Meets", 5.0), (10, "Unable to Verify", 0.0)])
def test_rule_fifteen_staff_numbers_answer_like_turnover(monkeypatch, people, answer, marks):
    monkeypatch.setattr(E, "ask_pq", staff_of(people))
    row = M.evaluate_item(CTX, item("Employees on payroll", "50 to 99 employees on payroll: 5 marks; 100 or more employees on payroll: 10 marks"))
    assert row["evidence_verdict"] == row["verdict"] == answer and row["proven_marks"] == marks


@pytest.mark.parametrize("year, answer", [(2000, "Meets"), (2019, "Partially Meets"), (2024, "Does Not Meet")])
def test_rule_fifteen_company_age_answers_like_turnover(monkeypatch, year, answer):
    e = {"id": "e1", "pms_doc_id": "d", "file_name": "coi.pdf", "document_type": "Certificate of Incorporation", "page": 1, "quote": "incorporated", "values": {}}
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: {"id": "x", "requirement": req, "check_types": ["years_in_business"], "verdict": "Meets", "explanation": "", "evidence": [e], "review_reasons": [],
                                                                     "parts": [{"part": "age", "check_type": "years_in_business", "verdict": "Meets", "explanation": "", "evidence_ids": ["e1"]}]})
    row = M.evaluate_item(age_ctx(year), item("Years in existence", "Company in existence for 5 to 10 years: 5 marks; more than 10 years: 10 marks"))
    assert row["evidence_verdict"] == row["verdict"] == answer


def test_a_certificate_row_with_nothing_proven_is_not_partly_met(monkeypatch):
    monkeypatch.setattr(E, "cert_unit", unit({"ISO 9001": "proven", "ISO 27001": "possible"}))
    row = M.evaluate_item(CTX, item("Quality certification", "Bidder holding valid ISO 9001 and ISO 27001 certificates: 10 marks, otherwise nil."))
    assert row["step"] is None and row["proven_marks"] == 0.0 and row["evidence_verdict"] == row["verdict"] == "Unable to Verify"


def shown(name, status, why=()):
    return {"unit": name, "client": name, "status": status, "why": list(why)}


@pytest.mark.parametrize("row, begins, holds, never", [
    ({"units": [shown("Alpha Bank", "possible", ["only award documents: completed work is not shown"]), shown("Beta Bank", "possible", ["only award documents: completed work is not shown"])], "possible_marks": 10.0, "max_marks": 10},
     "Found, but not proven: Alpha Bank; Beta Bank; up to 10 of 10 marks are possible.", "only award documents", "Nothing found"),
    ({"units": [{**shown("Alpha Bank", "proven"), "proven_items": ["IMPS"], "shown_items": ["IMPS", "UPI"]}, shown("Beta Bank", "possible", ["only award documents"])], "proven_marks": 0.0, "possible_marks": 0.0, "max_marks": 5,
      "marks_calculated": False, "person_reason": "people give these marks; see below"}, "Proven: IMPS (Alpha Bank). Found, not proven: Beta Bank.", "A person scores it: people give these marks", "UPI"),
    ({"units": [], "possible_marks": 0.0, "max_marks": 10}, "Nothing found in PMS", "", "Found, but"), ({"units": [shown("x", "not shown")], "possible_marks": 0.0, "max_marks": 10}, "Nothing found in PMS", "", "Proven"),
    ({"units": [shown("Alpha Bank", "proven")], "proven_marks": 0.0, "possible_marks": 0.0, "max_marks": 5, "step": {"text": ""}, "marks_calculated": True}, "Proven: Alpha Bank.", "below the lowest step", "Nothing found"),
    ({"units": [shown(n, "possible", ["the row also says 'Goa', which no check has looked at"]) for n in "ABCDE"], "possible_marks": 4.0, "max_marks": 10}, "Found, but not proven: A; B; C and 2 more; up to 4 of 10", "Goa", "Nothing found"),
    ({"units": [], "needs_review": ["technical error: no answer"], "possible_marks": 0.0, "max_marks": 10}, "Not checked to the end", "", "Nothing found")])
def test_the_first_line_says_what_was_found_and_why_it_is_only_possible(row, begins, holds, never):
    line = M.first_line(row)
    assert line.startswith(begins) and holds in line and never not in line


OK, NO = (lambda ctx, x: []), (lambda ctx, x: ["the place is not shown"])                      # our guard: reasons
YES_W, NO_W = (lambda ctx, x: {"stands": True, "not_shown": [], "error": None}), (lambda ctx, x: {"stands": False, "not_shown": ["in Norway"], "error": None})  # the winner: PQ's answer form


def _boom(ctx, x):
    raise ValueError("x")


@pytest.mark.parametrize("mode, own, winner, stands", [
    ("own", OK, None, True), ("own", NO, YES_W, False),
    ("replace", NO, YES_W, True), ("replace", OK, NO_W, False), ("replace", OK, None, False), ("replace", OK, _boom, False), ("replace", OK, lambda ctx, x: None, False), ("replace", OK, lambda ctx, x: [], False),
    ("behind", OK, YES_W, True), ("behind", NO, YES_W, False), ("behind", OK, NO_W, False), ("behind", OK, None, False), ("behind", OK, _boom, False), ("something", OK, YES_W, False)])
def test_one_setting_decides_who_is_asked_and_every_way_fails_closed(monkeypatch, mode, own, winner, stands):
    monkeypatch.setattr(stand, "GUARD", own), monkeypatch.setattr(stand, "WINNER", winner), monkeypatch.setattr(stand, "MODE", mode)
    ctx = SimpleNamespace(**{**CTX.__dict__, "llm": SimpleNamespace(enabled=True)})
    monkeypatch.setattr(stand, "as_case", lambda ctx, row: {})
    got = stand.last_word(ctx, {})
    assert got["stands"] is stands and bool(got["why"]) is not stands


@pytest.mark.parametrize("mode", ["own", "replace", "behind"])
@pytest.mark.parametrize("llm, unanswered, stands", [(SimpleNamespace(enabled=False), None, False), (SimpleNamespace(enabled=True), "client_papers got no answer", False), (SimpleNamespace(enabled=True), None, True)])
def test_without_a_model_or_an_answer_nothing_stands_whoever_proved_it(monkeypatch, mode, llm, unanswered, stands):
    monkeypatch.setattr(stand, "GUARD", OK), monkeypatch.setattr(stand, "WINNER", YES_W), monkeypatch.setattr(stand, "MODE", mode), monkeypatch.setattr(stand, "as_case", lambda ctx, row: {})
    got = stand.last_word(SimpleNamespace(llm=llm), {"unanswered": unanswered})
    assert got["stands"] is stands and (stands or got["error"] and not got["not_confirmed"] and "could not be checked" in got["why"][0] and "run this row again" in got["why"][0])


def test_our_guard_is_not_followed_by_a_costly_question_when_it_already_says_no(monkeypatch):
    calls = []
    monkeypatch.setattr(stand, "GUARD", NO), monkeypatch.setattr(stand, "WINNER", lambda ctx, case: calls.append(1) or YES_W(ctx, case)), monkeypatch.setattr(stand, "MODE", "behind")
    assert stand.last_word(CTX, {})["why"] == ["the place is not shown"] and not calls


def test_the_winner_sees_a_technical_row_in_the_arenas_format(monkeypatch):
    seen = []
    e = {"id": "e1", "pms_doc_id": "d1", "file_name": "iso.pdf", "document_type": "Certificate", "document_date": "2025-01-01", "page": 2, "quote": "ISO 9001", "extracted_by": "rule", "fact": "valid"}
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: {"unit": label, "marks": marks, "status": "proven", "evidence_ids": ["e1"], "_evidence": [e], "why": [], "to_get": None})
    winner = lambda ctx, case: seen.append(case) or {"stands": False, "not_shown": ["issued in Norway"], "error": None}  # noqa: E731
    monkeypatch.setattr(stand, "WINNER", winner), monkeypatch.setattr(stand, "MODE", "replace")
    ctx = SimpleNamespace(**{**CTX.__dict__, "identity": {"legal_name": "Alpha Ltd"}, "doc": lambda *a, **k: ({}, {2: "Certificate ISO 9001 for Alpha Ltd"})})
    row = M.evaluate_item(ctx, item("Quality certification", "Valid ISO 9001 certificate issued in Norway: 10 marks."))
    case = seen[0]
    assert set(case) == {"id", "condition", "proof_asked", "bid_date", "tender", "bidder", "row", "evidence", "pages"} and "issued in Norway" in case["condition"]
    assert case["evidence"][0]["paper"] == "iso.pdf" and case["pages"] == {"iso.pdf": {"2": "Certificate ISO 9001 for Alpha Ltd"}} and case["row"]["parts"][0]["evidence"] == ["e1"] and case["row"]["checks"] == ["certification"]
    assert row["evidence_verdict"] == "Unable to Verify" and "not confirmed by the second check: 'issued in Norway'" in row["to_confirm"] and row["last_word"]["not_confirmed"] == ["issued in Norway"]


@pytest.mark.parametrize("text, reason", [("Marks as decided by the committee.", "prints no rule"), ("Slabs: x marks for A type, y marks for B type 5 marks 7 marks", "could not be read")])
def test_without_a_readable_rule_for_its_marks_a_row_never_reads_meets(monkeypatch, text, reason):
    monkeypatch.setattr(E, "cert_unit", lambda ctx, it, label, n, marks=None: {"unit": "ISO 9001", "marks": marks, "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None})
    monkeypatch.setattr(stand, "GUARD", OK)
    monkeypatch.setattr(M.reading, "read", lambda it, llm: ({"kind": "person", "readable": False, "person_reason": "no two readings agree", "flags": [], "wording": it["description"], "max_marks": 10.0, "bands": [], "measure": None},
                                                             {"type": "certification", "why": ""}, {}))
    row = M.evaluate_item(CTX, item("ISO 9001 certification", text))
    assert row["evidence_verdict"] == row["verdict"] == "Unable to Verify" and row["needs_person_marks"] == 10 and not row["proven_marks"]
    assert reason in row["person_reason"] and "a person scores it" in row["person_reason"] and row["summary"].startswith("Proven: ISO 9001.") and "a person scores it" in row["summary"]


def by_papers(papers):
    """A stand-in for the winner: every restricting word of the condition it is given must stand in the papers."""
    def winner(ctx, case):
        left = {w for w in W.limits(case["condition"].replace("The step to be shown", "")) if not w[0].isdigit()} - W.limits(papers)
        return {"stands": not left, "not_shown": sorted(left), "error": None}
    return winner


FIVE = "Completed dairy projects for a state undertaking. 1 to 2 projects: 5 marks; 3 or more projects: 10 marks"
UPPER = "3 or more completed dairy projects for a state undertaking: 10 marks; 1 to 2 such projects: 5 marks"   # the general condition is printed with the higher step only
PLUS = "Completed dairy projects for a state undertaking. 1 to 2 projects: 5 marks; 3 or more projects: 10 marks. Only projects in Goa will be counted."


@pytest.mark.parametrize("text, papers, stands", [
    (FIVE, "two dairy projects of the state undertaking are completed", True), (FIVE, "two dairy projects of a private firm are completed", False), (FIVE, "two dairy projects of the state undertaking have been ordered", False),
    (UPPER, "two dairy projects of the state undertaking are completed", True), (UPPER, "two dairy projects of a private firm are completed", False),
    (PLUS, "two dairy projects of the state undertaking in Goa are completed", True), (PLUS, "two dairy projects of the state undertaking are completed", False)])
@pytest.mark.parametrize("mode", ["replace", "behind"])
def test_the_winner_is_asked_about_the_step_that_is_proven(monkeypatch, mode, text, papers, stands):
    units = [{"unit": n, "client": n, "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None, "shown_items": [], "dates": [], "states": [], "value_without_tax": 0.0, "value_any": 0.0} for n in ("A", "B")]
    monkeypatch.setattr(E, "project_units", lambda *a, **k: ([dict(u) for u in units], []))
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: {"id": "x", "requirement": req, "check_types": [], "verdict": "Meets", "explanation": "", "parts": [{"part": "x", "check_type": "similar_experience", "verdict": "Meets", "explanation": "", "evidence_ids": [], "attributes": [{"n": 1, "text": req, "core": True}]}], "evidence": [], "review_reasons": []})
    monkeypatch.setattr(stand, "WINNER", by_papers(papers)), monkeypatch.setattr(stand, "MODE", mode)
    row = M.evaluate_item(CTX, item("Dairy projects", text))
    if stands:
        assert (row["evidence_verdict"], row["proven_marks"]) == ("Partially Meets", 5.0), row["to_confirm"]
    else:  # the marks of the step fall with it: possible only
        assert (row["evidence_verdict"], row["proven_marks"], row["possible_marks"]) == ("Unable to Verify", 0.0, 5.0)


@pytest.mark.parametrize("text, marks, holds, lacks", [
    ("5 completed projects for a dairy union of Rs 2 crore each: 10 marks; 3 projects: 6 marks", 6, ["dairy union", "2 crore", "completed", "3 projects"], ["5 completed"]),
    ("Turnover from software in the last three years. Rs. 2 to 5 Crore = 5 marks; > Rs. 5 Crore = 10 marks", 5, ["software", "last three years", "2 to 5 Crore"], ["> Rs"]),
    ("ERP in dairies: 5 marks for each completed project, maximum 10 marks", 5, ["dairies", "completed", "at least 1 project"], ["maximum"])])
def test_the_higher_steps_are_left_out_and_what_holds_for_all_stays(text, marks, holds, lacks):
    from backend.app.qualify_tq import scheme as S
    x = item("Experience", text)
    got = stand.step_condition(x, S.read(x), marks)
    assert all(h.lower() in got.lower() for h in holds) and not any(n.lower() in got.lower() for n in lacks)


def test_in_doubt_and_for_the_last_step_the_whole_text_is_asked():
    from backend.app.qualify_tq import scheme as S
    x = item("ERP projects", "1-2 projects: 5 marks; 3 or more projects, one of them for a bank: 10 marks")
    assert stand.step_condition(x, S.read(x), 5) is None and stand.step_condition(item("Dairy projects", FIVE), S.read(item("Dairy projects", FIVE)), 10) is None


BID = SimpleNamespace(**{**CTX.__dict__, "bid_date": date(2026, 6, 1)})


@pytest.mark.parametrize("text, asked", [
    ("Net worth of at least Rs. 5 crore as on 31.03.2025: 10 marks.", "net worth of not less than Rs. 5 Crore as on 31.03.2025"),
    ("Positive net worth in the last three financial years ending 31.03.2024: 10 marks.", "positive net worth in FY 2021-22, 2022-23, 2023-24"),
    ("Net profit in FY 2022-23, 2023-24 and 2024-25: 10 marks.", "net profit after tax in FY 2022-23, 2023-24, 2024-25"),            # named years were lost before
    ("Net profit in each of the three years preceding FY 2024-25: 10 marks.", "in each of FY 2021-22, 2022-23, 2023-24"),
    ("Net profit in any two of the last three financial years: 10 marks.", "in at least 2 of the last 3 financial years"), ("Net profit in 3 years out of the last three financial years: 10 marks.", "net profit after tax in FY 2023-24, 2024-25, 2025-26")])
def test_a_financial_question_carries_the_period_the_reader_found(monkeypatch, text, asked):
    said = []
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: said.append(req) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    M.evaluate_item(BID, item("Net worth" if "profit" not in text else "Net profit", text))
    assert asked in said[0]


def test_the_net_worth_beside_a_turnover_is_asked_with_its_own_amount_and_date(monkeypatch):
    said = []
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "turnover", lambda *a: {**turnover_of(9)(*a), "net_worth": "Meets"})
    monkeypatch.setattr(E, "ask_pq", lambda ctx, it, req, cat, **k: said.append(req) or {"id": "x", "requirement": req, "check_types": [cat], "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "review_reasons": []})
    row = M.evaluate_item(BID, item("Annual turnover", "Average annual turnover of Rs. 5 crore in the last three financial years and a net worth of Rs. 7 crore as on 31.03.2025: 10 marks."))
    assert said == ["The bidder should have a net worth of not less than Rs. 7 Crore as on 31.03.2025."] and row["evidence_verdict"] != "Meets" and not row["proven_marks"]


def test_years_up_to_a_named_one_are_read_by_the_shared_reader():
    got = E.R.read("Turnover since last three Years (till 2025-26)", date(2026, 6, 1), financial=True)
    assert got["fys"] == ["2023-24", "2024-25", "2025-26"] and "last 3 years" in " ".join(E.period_words("Turnover since last three Years (till 2025-26)"))


def pq_answer(kind, how):
    """PQ's answer for one question: 'met', 'held' (its own safeguard takes the Meets away and names what was not checked), or 'nothing' found."""
    from backend.app.qualify import single

    def ask(ctx, it, requirement, category, **kw):
        found = how != "nothing"
        e = {"id": "e1", "pms_doc_id": "d", "file_name": "paper.pdf", "document_type": "Certificate", "document_date": "2025-01-01", "page": 1, "quote": "x", "values": {}}
        v = {"id": "x", "requirement": requirement, "check_types": [kind], "verdict": "Meets" if found else "Unable to Verify", "explanation": "", "evidence": [e] if found else [], "gaps": [], "fixable": [], "review_reasons": [],
             "parts": [{"part": "asked", "check_type": kind, "verdict": "Meets" if found else "Unable to Verify", "explanation": "", "evidence_ids": ["e1"] if found else [], "gaps": []}]}
        return single._hold(v, ["issued by an accredited body"], [], None) if how == "held" else v
    return ask


HELD_ROWS = [("certification", "Quality certification", "Valid ISO 27001 certificate: 10 marks."), ("tax_registration", "GST registration", "GST registration certificate: 10 marks."),
             ("product_ownership", "Ownership of the software", "The bidder should be the owner of the core banking software: 10 marks."), ("personnel", "Employees on payroll", "At least 50 employees on its payroll: 10 marks."),
             ("local_presence", "Office", "The bidder should have its office in Nagpur: 10 marks."), ("net_worth", "Net worth", "Positive net worth in the last financial year: 10 marks.")]


@pytest.mark.parametrize("how, status, proven, possible", [("met", "proven", 10.0, 0.0), ("held", "possible", 0.0, 10.0), ("nothing", None, 0.0, 0.0)])
@pytest.mark.parametrize("kind, title, text", HELD_ROWS)
def test_an_answer_pq_holds_back_is_possible_and_nothing_found_is_not(monkeypatch, kind, title, text, how, status, proven, possible):
    monkeypatch.setattr(E, "ask_pq", pq_answer(kind, how))
    monkeypatch.setattr(stand, "GUARD", OK)
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    row = M.evaluate_item(BID, item(title, text, evidence_required="copyright registration" if kind == "product_ownership" else None))
    assert (row["proven_marks"], row["possible_marks"]) == (proven, possible)
    assert [u["status"] for u in row["units"] if u["status"] in ("proven", "possible")] == ([status] if status else [])
    if how == "held":
        assert row["evidence_verdict"] != "Meets" and "Found, but not proven" in row["summary"] and "issued by an accredited body" in row["summary"] and row["not_available_marks"] == 0.0
    if how == "nothing":
        assert row["summary"].startswith("Nothing found") and row["not_available_marks"] == 10.0


@pytest.mark.parametrize("how, proven", [("met", 10.0), ("held", 0.0)])
def test_a_held_back_age_or_turnover_is_never_proven(monkeypatch, how, proven):
    monkeypatch.setattr(E, "ask_pq", pq_answer("years_in_business", how))
    row = M.evaluate_item(age_ctx(2000), item("Age of the company", "The company should be in existence for at least 5 years: 10 marks."))
    assert row["proven_marks"] == proven and row["proven_marks"] + row["possible_marks"] == 10.0
    v = pq_answer("turnover", how)(None, None, "x", "turnover")
    assert bool(E.held_back(v)) is (how == "held")


def test_what_is_not_held_back_is_not_called_so():
    assert E.held_back({"verdict": "Unable to Verify", "parts": [{"verdict": "Unable to Verify", "evidence_ids": [], "unchecked_condition": "x"}]}) is None      # nothing found
    assert E.held_back({"verdict": "Unable to Verify", "parts": [{"verdict": "Meets", "evidence_ids": ["e1"]}]}) is None                                             # no reason given: not a held answer
    assert E.held_back({"verdict": "Does Not Meet", "not_checked": ["x"], "parts": [{"verdict": "Meets", "evidence_ids": ["e1"]}]}) is None


def test_the_first_line_says_when_an_answer_was_missing():
    line = M.first_line({"units": [shown("Alpha Bank", "possible", ["its client's paper does not name the asked work"])], "possible_marks": 10.0, "max_marks": 20, "needs_review": ["technical error: 1 question(s) to the model were not answered (client_papers)"]})
    assert line.startswith("Found, but not proven: Alpha Bank") and line.endswith("was not answered, so this may change: run this row again.")


def every_kind(monkeypatch, llm, how="met"):
    """One row of every kind that has its proof, by whatever way this package proves it: PQ's answer, a certificate, the Copyright Register, the company's age, turnover, projects."""
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "turnover", turnover_of(9))
    unit_ = {"unit": "A", "client": "A", "status": "proven", "evidence_ids": [], "_evidence": [], "why": [], "to_get": None, "shown_items": ["Payroll", "Stores", "Accounts"], "proven_items": ["Payroll", "Stores", "Accounts"], "dates": [],
             "states": ["Goa"], "value_without_tax": 9e7, "value_any": 9e7}
    monkeypatch.setattr(E, "project_units", lambda *a, **k: ([dict(unit_)], []))
    reg = {"id": "r", "pms_doc_id": "d", "file_name": "copyright.pdf", "page": 1, "quote": "2008 IND"}
    monkeypatch.setattr(E, "registered_since", lambda ctx, field: {"year": 2008, "clear": True, "evidence": reg})
    ctx = SimpleNamespace(**{**CTX.__dict__, "identity": {"incorporated": date(2000, 1, 1)}, "llm": llm})
    rows = [*[(k, t, x) for k, t, x in HELD_ROWS], ("years_in_business", "Age of the company", "The company should be in existence for at least 5 years: 10 marks."),
            ("similar_experience", "Years in software development", "Experience of the company in software development. 5 to 10 yrs = 5 marks; > 10 yrs = 10 marks"),
            ("similar_experience", "Dairy projects", "One completed dairy project: 10 marks, else nil."), ("similar_experience", "Modules (Payroll, Stores, Accounts)", "Full marks if all modules are implemented."),
            ("similar_experience", "Order value of dairy projects", "Order value < 5cr : 5 marks; Order value > 5cr : 10 marks"), ("turnover", "Average annual turnover", STEP_ROW)]
    out = []
    for kind, title, text in rows:
        monkeypatch.setattr(E, "ask_pq", pq_answer(kind, how))
        out.append((title, M.evaluate_item(ctx, item(title, text, evidence_required="copyright registration" if kind == "product_ownership" else None))))
    return out


def test_no_row_of_any_kind_reads_meets_past_the_one_place(monkeypatch):
    rules = SimpleNamespace(enabled=False, unguarded="test of the rules alone")
    monkeypatch.setattr(stand, "GUARD", OK)
    free = every_kind(monkeypatch, rules)
    assert [t for t, r in free if r["evidence_verdict"] != "Meets"] == []                      # each of these rows does read Meets when the one place lets it stand
    for how in ("no", "crash", "left out", "no model"):
        with monkeypatch.context() as m:
            if how == "no":
                m.setattr(stand, "last_word", lambda ctx, row: {"stands": False, "why": ["not looked at"]})
            if how == "crash":
                m.setattr(stand, "GUARD", _boom)
            if how == "left out":                                                               # somebody takes the call away
                m.setattr(M, "_may_stand", lambda *a, **k: None)
            rows = every_kind(m, SimpleNamespace(enabled=False) if how == "no model" else rules)
        assert [t for t, r in rows if "Meets" in (r["evidence_verdict"], r["verdict"]) or r["proven_marks"]] == [], how
        assert [t for t, r in rows if r["possible_marks"] != 10.0] == [], how                   # and the marks are not gone
        assert all(any("a person decides" in x for x in r["needs_review"]) for _, r in rows), how


ONE_ANSWER = [*HELD_ROWS, ("years_in_business", "Age of the company", "The company should be in existence for at least 5 years: 10 marks."),
              ("turnover", "Average annual turnover", "Average annual turnover of at least 5 crore in the last three financial years: 10 marks."),
              ("similar_experience", "Dairy projects", "One completed dairy project: 10 marks, else nil.")]


def _one_row(monkeypatch, kind, title, text, how):
    """The row of one kind when its proof is there ('met'), is found but not certain ('held'), or is not there ('nothing')."""
    status = {"met": "proven", "held": "possible"}.get(how)
    monkeypatch.setattr(stand, "GUARD", OK)
    monkeypatch.setattr(E.C, "fy_period", lambda ctx, t, d=None: E.R.read(t, ctx.bid_date, financial=True))
    monkeypatch.setattr(E, "ask_pq", pq_answer(kind, how))
    monkeypatch.setattr(E, "project_units", lambda *a, **k: ([{"unit": "A", "client": "A", "status": status, "evidence_ids": [], "_evidence": [], "why": ["the completion paper is not there"], "to_get": None,
                                                              "shown_items": [], "proven_items": [], "dates": [], "states": [], "value_without_tax": 9e7, "value_any": 9e7}] if status else [], []))
    if kind == "turnover":
        monkeypatch.setattr(E, "turnover", turnover_of(9))
        if how == "held":
            monkeypatch.setattr(stand, "GUARD", lambda ctx, row: ["the auditor's signature was not seen"])
    ctx = SimpleNamespace(**{**BID.__dict__, "identity": {"incorporated": date(2000, 1, 1)}})
    if kind == "years_in_business" and how == "held":
        monkeypatch.setattr(stand, "GUARD", lambda ctx, row: ["the date of incorporation was not read from the certificate itself"])
    return M.evaluate_item(ctx, item(title, text, evidence_required="copyright registration" if kind == "product_ownership" else None))


@pytest.mark.parametrize("kind, title, text", ONE_ANSWER, ids=[k for k, _, _ in ONE_ANSWER])
def test_every_kind_without_steps_answers_by_its_proven_marks(monkeypatch, kind, title, text):
    met = _one_row(monkeypatch, kind, title, text, "met")
    assert (met["proven_marks"], met["evidence_verdict"], met["verdict"]) == (10.0, "Meets", "Meets")
    held = _one_row(monkeypatch, kind, title, text, "held")
    assert (held["proven_marks"], held["possible_marks"], held["evidence_verdict"], held["verdict"]) == (0.0, 10.0, "Unable to Verify", "Unable to Verify")
    assert held["summary"].startswith("Found, but not proven") and "10" in held["summary"].split("Why only possible")[0]


def test_some_proven_marks_are_partly_met_without_steps(monkeypatch):
    monkeypatch.setattr(stand, "GUARD", OK)
    monkeypatch.setattr(E, "cert_unit", unit({"ISO 9001": "proven", "ISO 27001": "possible"}))
    row = M.evaluate_item(CTX, item("Quality certification", "ISO 9001: 5 marks; ISO 27001: 5 marks"))
    assert (row["proven_marks"], row["possible_marks"], row["evidence_verdict"], row["verdict"]) == (5.0, 5.0, "Partially Meets", "Partially Meets")
