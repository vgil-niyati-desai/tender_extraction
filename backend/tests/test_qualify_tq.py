"""Technical scoring (backend.app.qualify_tq): marking schemes, row types, units from PQ verdicts, marks, verify.

data/tq_wordings.json: 70 fictional rows written by someone who had not seen the code. No PMS, no LLM, no network.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.qualify_tq import evidence as E
from backend.app.qualify_tq import lists as L
from backend.app.qualify_tq import items as I
from backend.app.qualify_tq import match as M
from backend.app.qualify_tq import reading as R
from backend.app.qualify_tq import scheme as S
from backend.app.qualify_tq import verify as V

ROWS = json.loads((Path(__file__).parent / "data" / "tq_wordings.json").read_text(encoding="utf-8"))
KINDS = {"count": {"bands", "base_increment"}, "value": {"bands"}, "per_unit": {"per_unit"}, "compound": {"compound"},
         "named": {"named"}, "all_or_nothing": {"all_or_nothing"}, "proportional": {"proportional"}, "person": {"person"}}


@pytest.mark.parametrize("row", ROWS, ids=[r["id"] for r in ROWS])
def test_wording_set(row):
    s = S.read(row)
    assert s["kind"] in KINDS[row["expect"]["scheme"]]
    for c in row["expect"]["cases"]:
        assert S.marks_for(s, c["input"]) == pytest.approx(c["marks"]), c
    assert I.row_type(row, s)["type"] == row["expect"]["type"]


def item(title, description, max_marks=10, slabs=(), proof="", mode="deterministic_slab", **kw):
    return {"id": "TQ-1", "title": title, "description": description, "max_marks": max_marks, "slabs": list(slabs),
            "evidence_required": proof, "evaluation_mode": mode, **kw}


# ---------------------------------------------------------------- schemes: what must NOT be read


def test_slab_marks_not_printed_in_the_row_are_not_believed():
    s = S.read(item("Projects", "Marks as decided for projects of the bidder.", slabs=[{"label": "2 projects", "min": 2, "max": None, "marks": 7}]))
    assert s["kind"] == "person" and any("not used" in f for f in s["flags"])


def test_the_rows_own_maximum_in_brackets_is_no_band():
    s = S.read(item("Strength", "Cumulative turnover of the last 3 years. Points would be awarded as below: (6 Points) >5 Crores -3 "
                    "Points; 5to15 Crores-3 Points", 6))
    assert [b["marks"] for b in s["bands"]] == [3.0, 3.0] and s["measure"] == "rupees" and s["unprinted"] == 3.0


def test_numbered_slabs_are_not_read_as_marks():
    s = S.read(item("Banks live", "Number of banks live. Slabs: 1. 200 or more banks - 10 marks; 2. 100 to 199 banks - 5 marks.", 10))
    assert [(b["lo"], b["marks"]) for b in s["bands"]] == [(100.0, 5.0), (200.0, 10.0)]


@pytest.mark.parametrize("label, value, inside", [
    ("more than 5 and up to 10", 5, False), ("more than 5 and up to 10", 10, True), ("5 to 10 yrs", 10, True), (">10yrs", 10, False),
    ("Rs. 1 Cr to below Rs. 3 Cr", 3e7, False), (">= 6 & < 10 banks", 10, False), ("20 <= T.R <= 35", 35, True),
    ("3 nos. or more", 9, True), ("20+ projects", 25, True)])
def test_bounds(label, value, inside):
    assert S.inside(value, S.bounds(label)) is inside


def test_look_back_years_and_standard_numbers_are_not_counts():
    assert S.read(item("Projects", "Full marks if at least 2 projects are completed in the last 7 years."))["target"] == 2
    assert S.bounds("Any two of ISO 9001, ISO 27001")["lo"] == 2


@pytest.mark.parametrize("text", ["Marks shall be given in proportion to the highest turnover quoted by the bidders.",
                                  "Evaluated based on quality of the documents.", "Marks at the discretion of the committee."])
def test_no_printed_rule_needs_a_person(text):
    s = S.read(item("Past work", text))
    assert s["kind"] == "person" and s["person_reason"] and S.marks_for(s, 100) == 0


# ---------------------------------------------------------------- types: a misleading word never decides


@pytest.mark.parametrize("title, text, proof, expected", [
    ("Certified consultants team", "3 marks per certified resource person for core modules.", "Details of resource persons", I.PERSON),
    ("Certificate of the work done", "2 marks per certificate.", "Work completion certificate of the client", I.EXPERIENCE),
    ("Live roll-out in societies", "20 live societies: 5 marks; 10-19: 3 marks", "Client reference certificates", I.EXPERIENCE),
    ("Proven web based software", "The bidder should be the OEM of a fully web-based solution.", "IPR / copyright certificate", I.OWNERSHIP),
    ("Presence in software development (years of operation)", "5 to 10 yrs = 5 marks; > 10 yrs = 10 marks", "", I.YEARS),
    ("Experience in training delivery", "2 marks per project", "Work orders", I.EXPERIENCE),
    ("Training approach for users", "Evaluation of the training plan.", "Training plan", I.PERSON),
    ("ERP for companies with turnover above Rs. 20 Cr", "5 marks per project", "Completion certificate", I.EXPERIENCE),
])
def test_row_type(title, text, proof, expected):
    assert I.row_type(item(title, text, proof=proof))["type"] == expected


def test_marking_words_leave_the_conditions_and_conditions_stay():
    t = I.strip_marking("Work for departments (last five financial years; value >= 250 Lakhs each). Basis of Marking: 1 project: 8; "
                        "2 or more projects: 10.")
    assert "last five financial years; value >= 250 Lakhs each" in t and "Basis" not in t and "10" not in t
    assert I.strip_marking("Full marks if all modules are implemented and live; otherwise nil.").startswith("all modules are implemented")
    assert I.strip_marking("ERP for factories covering finance and stores. 5 marks per project.") == "ERP for factories covering finance and stores"


# ---------------------------------------------------------------- units from a PQ verdict

AWARD_ONLY = "only award documents (LoI / work order / contract): award is shown, completed work is not"


def ev(i, pid, client="Alpha Board", quote="Implementation of the portal", doc=None, dtype="Completion Certificate"):
    return {"id": i, "pms_doc_id": doc or f"d-{i}", "file_name": f"{i}.pdf", "document_type": dtype, "page": 1, "quote": quote,
            "client": client, "values": {"project_id": pid}, "extracted_by": "llm", "fact": quote}


def assessed(name, pid, ids, status="match", caveats=(), work_type="same", missing=(), options=()):
    return {"project": name, "project_id": pid, "status": status, "evidence_ids": list(ids), "date_evidence_ids": [],
            "value_evidence_ids": [], "caveats": list(caveats), "missing": list(missing), "work_type": work_type, "dates": [],
            "judge_reason": "", "alternatives_quoted": [{"option": o, "quoted_as": o} for o in options]}


def pq(assessments, evidence, verdict="Meets", parts=(), review=(), gaps=()):
    return {"id": "TQ-1", "requirement": "r", "check_types": ["similar_experience"], "verdict": verdict, "explanation": "e",
            "review_reasons": list(review), "evidence": evidence, "considered_not_used": [], "fixable": [], "trace": {"parts": []},
            "parts": [{"part": "work", "check_type": "similar_experience", "verdict": verdict, "explanation": "e", "attributes": [],
                       "assessments": assessments, "gaps": list(gaps)}, *parts]}


CTX = SimpleNamespace(llm=SimpleNamespace(enabled=False), bid_date=date(2026, 6, 1), identity={}, tender={},
                      pms=SimpleNamespace(get=lambda *a, **k: {"documents": []}))
CTX.company_docs = lambda: []


def ask(monkeypatch, *verdicts):
    calls, left = [], list(verdicts)

    def fake(ctx, it, requirement, category, **kw):
        calls.append(requirement)
        return left.pop(0) if len(left) > 1 else left[0]
    monkeypatch.setattr(E, "ask_pq", fake)
    return calls


def adds_up(row):
    assert row["proven_marks"] + row["possible_marks"] + row["needs_person_marks"] + row["not_available_marks"] == \
        pytest.approx(row["max_marks"])


SLABS = item("Experience in licensing portals", "Experience in licensing portals. 1 project: 8 marks; 2 or more projects: 10 marks",
             proof="Completion certificate")


def test_award_only_work_is_possible_never_proven_and_names_the_certificate(monkeypatch):
    ask(monkeypatch, pq([assessed("Board portal", "p1", ["e1"]), assessed("Mines portal", "p2", ["e2"], "close", [AWARD_ONLY])],
                        [ev("e1", "p1"), ev("e2", "p2", "Mines Department", dtype="Work Order")]))
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"], row["possible_marks"], row["verdict"]) == (8.0, 2.0, I.PARTIAL)
    assert row["to_get"] == ["completion / go-live certificate of Mines portal (Mines Department)"]
    adds_up(row)


def test_only_award_documents_prove_nothing(monkeypatch):
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"], "close", [AWARD_ONLY]), assessed("B", "p2", ["e2"], "close", [AWARD_ONLY])],
                        [ev("e1", "p1"), ev("e2", "p2", "Beta Board")], "Partially Meets"))
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, 10.0)


def test_documents_of_one_project_count_once(monkeypatch):
    ask(monkeypatch, pq([assessed("Board portal", "p1", ["e1"]), assessed("Board portal phase 2", "p1", ["e2"])],
                        [ev("e1", "p1"), ev("e2", "p1")]))
    assert M.evaluate_item(CTX, SLABS)["proven_marks"] == 8.0


@pytest.mark.parametrize("kw", [
    {"parts": [{"part": "Condition not checked: x", "check_type": "other", "verdict": "Unable to Verify", "formality": True,
                "unchecked_condition": "the portal must be in Hindi"}]},
    {"parts": [{"part": "300 employees", "check_type": "personnel", "verdict": "Partially Meets"}]},
    {"review": ["Board portal: the judge's own reason says 'not shown' for a project it rated as fully matching"]},
    {"gaps": ["none of the projects shows a PSU client (the projects must include one)"]}])
def test_an_open_condition_of_the_row_keeps_marks_possible(monkeypatch, kw):
    ask(monkeypatch, pq([assessed("Board portal", "p1", ["e1"])], [ev("e1", "p1")], **kw))
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, 8.0) and row["units"][0]["why"]


def test_related_work_is_listed_not_counted(monkeypatch):
    ask(monkeypatch, pq([assessed("Weighing scale app", "p1", ["e1"], "related", ["a different kind of work"], "different")],
                        [ev("e1", "p1")], "Unable to Verify"))
    row = M.evaluate_item(CTX, SLABS)
    assert row["verdict"] == I.UTV and row["not_available_marks"] == 10 and "Weighing scale app" in row["not_counted"][0]


def test_evidence_runs_when_the_marks_cannot_be_calculated(monkeypatch):
    calls = ask(monkeypatch, pq([assessed("Bank migration", "p1", ["e1"])], [ev("e1", "p1")]))
    row = M.evaluate_item(CTX, item("Migration experience and audits", "Based on past migration audit reports; full marks for >=3 "
                                    "satisfactory audits.", 5, proof="Migration audit reports, client references"))
    assert calls and row["units"] and row["verdict"] == I.PARTIAL  # audit reports are counted, projects are not reports
    assert (row["proven_marks"], row["needs_person_marks"], row["marks_calculated"]) == (0.0, 5.0, False)
    adds_up(row)


def test_all_of_a_list_needs_every_thing(monkeypatch):
    row_ = item("UPI, IMPS, BBPS, Aadhaar Pay", "Full marks if all modules implemented.", 5, proof="Completion letters")
    calls = ask(monkeypatch, pq([assessed("A", "p1", ["e1"], options=["UPI", "IMPS"]), assessed("B", "p2", ["e2"], options=["BBPS"])],
                                [ev("e1", "p1"), ev("e2", "p2", "Beta Bank")]))
    row = M.evaluate_item(CTX, row_)
    assert "UPI, IMPS, BBPS or Aadhaar Pay" in calls[0]
    assert (row["proven_marks"], row["possible_marks"], row["evidence_verdict"]) == (0.0, 0.0, I.PARTIAL)
    assert any("Aadhaar Pay" in x for x in row["to_confirm"])
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"], options=["UPI", "IMPS", "Aadhaar Pay"]), assessed("B", "p2", ["e2"], options=["BBPS"])],
                        [ev("e1", "p1"), ev("e2", "p2", "Beta Bank")]))
    assert M.evaluate_item(CTX, row_)["proven_marks"] == 5.0


def gap_ctx(answer, kind="client_size"):
    """Both models read SLABS as printed; the gap question gets `answer` and says what the condition is about."""
    bands = {"earns": "experience", "kind": "bands", "counts": "projects", "bands": [{"from": 1, "to": 1, "marks": 8}, {"from": 2, "to": None, "marks": 10}]}

    def reply(purpose, *a, **k):
        return bands if purpose == "tq_read" else {"answers": [{"project": 1, "condition": 2, "kind": kind, "answer": answer}]} if answer else None
    return SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({"file_name": "letter.pdf"}, {1: "The board portal."}),
                              "llm": SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=reply)})


def short(**kw):
    a = {**assessed("Board portal", "p1", ["e1"], "related", missing=[2]), "shows": [1], **kw}
    v = pq([a], [ev("e1", "p1")], "Unable to Verify")
    v["parts"][0]["attributes"] = [{"n": 1, "text": "licensing portal"}, {"n": 2, "text": "client turnover of Rs 20 Cr"}]
    return v


@pytest.mark.parametrize("answer, kw, possible", [
    ("not_stated", {}, 8.0), ("contradicted", {}, 0.0), (None, {}, 0.0),
    ("not_stated", {"caveats": ["latest quote-backed date 2015-01-01 is before the look-back start 2021-01-01"]}, 0.0),
    ("not_stated", {"work_type": "different"}, 0.0), ("not_stated", {"missing": [2, 3, 4]}, 0.0), ("not_stated", {"shows": []}, 0.0)])
def test_a_condition_the_papers_do_not_state_is_possible_a_contradicted_one_is_not(monkeypatch, answer, kw, possible):
    ask(monkeypatch, short(**kw))
    row = M.evaluate_item(gap_ctx(answer), SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, possible)
    if possible:
        assert "client turnover of Rs 20 Cr" in row["to_get"][0]


@pytest.mark.parametrize("kind, possible", [("scale", 8.0), ("client_size", 8.0), ("previous_vendor", 8.0), ("date", 8.0), ("proof_paper", 8.0),
                                            ("work", 0.0), ("client", 0.0), ("place", 0.0), (None, 0.0), ("something else", 0.0)])
def test_only_a_side_condition_may_be_left_unsaid(monkeypatch, kind, possible):
    """The work asked, the kind of client and its place are shown or they are not: a paper that is silent on them is no evidence."""
    ask(monkeypatch, short())
    row = M.evaluate_item(gap_ctx("not_stated", kind), SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, possible)
    assert row["evidence_verdict"] == (I.PARTIAL if possible else I.UTV)


@pytest.mark.parametrize("dates, possible", [
    ([("2026-09-03", "award")], 0.0),  # ordered after the bid date (1 June 2026)
    ([("2015-01-01", "award"), ("2018-12-14", "done_by")], 0.0),  # finished before the five years
    ([("2015-01-01", "award"), ("2024-02-01", "done_by")], 8.0), ([], 8.0)])
def test_a_project_taken_up_again_still_meets_the_dates(monkeypatch, dates, possible):
    v = short(dates=dates)
    v["requirement"] = "Experience in licensing portals in the last five years."
    ask(monkeypatch, v)
    row = M.evaluate_item(gap_ctx("not_stated"), SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, possible)
    if not dates:
        assert any("date not shown" in w for w in row["units"][0]["why"])


def test_a_fitting_order_without_a_readable_date_is_possible(monkeypatch):
    ask(monkeypatch, short(missing=[], caveats=[AWARD_ONLY, "date not shown in the documents (no quote-backed date)"]))
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, 8.0) and row["to_get"]


def test_a_template_completion_letter_next_to_a_real_order_is_not_proof(monkeypatch):
    form = {**ev("e1", "p1"), "template": {"level": "template", "signals": []}}
    ask(monkeypatch, pq([assessed("Board portal", "p1", ["e1", "e2"])], [form, ev("e2", "p1", dtype="Work Order")]))
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, 8.0) and "signed completion paper" in row["to_get"][0]
    real = ev("e3", "p1")
    ask(monkeypatch, pq([assessed("Board portal", "p1", ["e1", "e2", "e3"])], [form, ev("e2", "p1", dtype="Work Order"), real]))
    assert M.evaluate_item(CTX, SLABS)["proven_marks"] == 8.0


@pytest.mark.parametrize("thing, name", [("Material Requirement Planning (MRP)", "MRP"), ("Sales and Invoicing", "Sales"),
                                         ("Inventory Accounting & Control", "Inventory Accounting"), ("Mobile Banking", "Mobile Banking"),
                                         ("e-KYC", "e-KYC"), ("Management Information Systems", "Management Information"),
                                         ("Quality Control-Incoming, inline and Outbound", "Quality Control"), ("DoT-DIP", "DoT-DIP")])
def test_short_name(thing, name):
    assert E.short_name(thing) == name


def test_listed_things_reach_pq_as_whole_names():
    from backend.app.qualify.alternatives import split_rule
    things = ["Mobile Banking", "UPI", "IMPS", "Aadhaar Pay"]
    assert split_rule(E.list_requirement("", things))["options"] == things


def test_order_value_slabs_use_the_value_not_the_number_of_projects(monkeypatch):
    row_ = item("ERP for public bodies", "ERP for public bodies. Order value < 5 Cr : 5 marks; Order value > 5 Cr : 10 marks",
                proof="Completion certificate")
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"])], [ev("e1", "p1", quote="Total contract value Rs. 8,00,00,000 exclusive of GST")]))
    assert M.evaluate_item(CTX, row_)["proven_marks"] == 10.0
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"])], [ev("e1", "p1", quote="Grand Total Rs. 5,40,00,000 including GST")]))
    row = M.evaluate_item(CTX, row_)
    assert (row["proven_marks"], row["possible_marks"]) == (5.0, 5.0)  # above the slab only with tax


def test_several_projects_of_one_bank_are_one_bank(monkeypatch):
    row_ = item("Banks live on the software", "2 or more banks: 10 marks; 1 bank: 4 marks", proof="Letter from the bank")
    ask(monkeypatch, pq([assessed("CBS", "p1", ["e1"]), assessed("Switch", "p2", ["e2"])],
                        [ev("e1", "p1", "Alpha Urban Bank Ltd"), ev("e2", "p2", "Alpha Urban Bank Ltd")]))
    assert M.evaluate_item(CTX, row_)["proven_marks"] == 4.0


def test_project_value_ignores_tax_inclusive_totals():
    assert E.project_value(["Grand Total 5,47,00,013/- incl. GST"])[0] == 0.0
    assert E.project_value(["Rs. 4,62,78,299 exclusive of GST"])[0] == 46278299.0


# ---------------------------------------------------------------- certificates, years, ownership


def cert(verdict, page_text="Certificate ISO/IEC 27001:2022", unchecked=None):
    e = ev("e1", None, dtype="Certificate", quote="x")
    return {"id": "TQ-1.c1", "verdict": verdict, "explanation": "e", "review_reasons": [], "fixable": [], "considered_not_used": [],
            "evidence": [e] if verdict != "Unable to Verify" else [], "check_types": ["certification"], "trace": {},
            "parts": [{"part": "c", "check_type": "certification", "verdict": verdict, "explanation": "e",
                       "evidence_ids": ["e1"] if verdict != "Unable to Verify" else [], "unchecked_condition": unchecked}]}


def test_either_of_two_certificates_is_enough(monkeypatch):
    calls = ask(monkeypatch, cert("Unable to Verify"), cert("Meets"))
    row = M.evaluate_item(CTX, item("Quality certifications - ISO 27001 or ISO 20000", "ISO 27001 or ISO 20000 = 5 marks.", 5))
    assert row["proven_marks"] == 5.0 and len(calls) == 2 and "20000" in calls[1]


BODY = "Certificate of Compliance issued by Some Certification Limited"


@pytest.mark.parametrize("page, text, proven", [
    ("CMMI Institute Partner. Lead Appraiser: X", "CMM Lev. 3 & up = 5 marks.", 5.0),
    (BODY, "CMM Lev. 3 & up = 5 marks.", 5.0),  # any certification body, its name shown to the reader
    (BODY, "CMMI Level 3 appraised by the CMMI Institute = 5 marks.", 0.0), (BODY, "CMMI Level 3, listed on PARS = 5 marks.", 0.0)])
def test_who_issued_a_cmmi_level_matters_only_when_the_tender_asks(monkeypatch, page, text, proven):
    ask(monkeypatch, cert("Meets"))
    ctx = SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({}, {1: page})})
    row = M.evaluate_item(ctx, item("Quality certifications - CMM Lev. 3 & up", text, 5))
    assert row["proven_marks"] == proven and row["evidence_verdict"] == (I.MEETS if proven else I.UTV)
    if page == BODY:
        assert "does not name the CMMI Institute" in " ".join(row["needs_review"] + row["units"][0]["why"])


def test_age_of_the_firm_does_not_prove_years_in_a_field(monkeypatch):
    age = {"id": "a", "verdict": "Meets", "explanation": "", "parts": [{"part": "y", "check_type": "years_in_business", "verdict": "Meets",
           "evidence_ids": ["e1"], "explanation": ""}], "evidence": [ev("e1", None)], "considered_not_used": [], "trace": {}}
    ask(monkeypatch, age, pq([], [], "Unable to Verify"))
    ctx = SimpleNamespace(**{**CTX.__dict__, "identity": {"incorporated": date(2000, 1, 1)}})
    slabs = "5 to 10 yrs = 5 marks; > 10 yrs = 10 marks"
    row = M.evaluate_item(ctx, item("Presence of the bidder in software development (year of operations)", slabs))
    assert (row["proven_marks"], row["possible_marks"]) == (0.0, 10.0)
    ask(monkeypatch, age)
    assert M.evaluate_item(ctx, item("Years since incorporation", f"Bidder in existence for: {slabs}"))["proven_marks"] == 10.0


@pytest.mark.parametrize("text, field", [("Presence of the bidder in Software Development. (Year of operations)", "Software Development"),
                                         ("Years since incorporation of the company", None),
                                         ("Bidder should be operating in GIS domain for not less than 7 years", "GIS")])
def test_field_of_work(text, field):
    assert E.field_of_work(text) == field


def test_a_row_that_names_no_product_means_the_tenders_software():
    assert E.names_no_product("The bidder should be the OEM of a fully web-based solution that complies with the functional requirements")
    assert not E.names_no_product("The bidder should be the OEM of the billing engine")


# ---------------------------------------------------------------- run-level


def test_heading_row_without_marks_gives_its_conditions_to_its_children():
    rows = M.with_parents([{"id": "A", "rfp_sl_no": "1.2", "title": "ERP", "description": "The bidder should have done at least 2 ERP projects for dairies.", "max_marks": 0},
                           {"id": "B", "rfp_sl_no": "1.2(a)", "title": "Modules", "description": "8 modules: 5 marks", "max_marks": 5},
                           {"id": "C", "rfp_sl_no": "1.20", "title": "Other", "description": "x", "max_marks": 5}])
    assert "dairies" in rows[1]["_parent_text"] and "_parent_text" not in rows[2]
    assert "dairies" in E.conditions(rows[1])


def test_a_bare_heading_is_no_condition():
    rows = M.with_parents([{"id": "A", "rfp_sl_no": "2", "title": "Strength of the firm", "description": "Strength of the firm", "max_marks": 0},
                           {"id": "B", "rfp_sl_no": "2.1", "title": "Projects", "description": "x", "max_marks": 5}])
    assert "_parent_text" not in rows[1]


@pytest.mark.parametrize("check, printed, words", [
    ({"verdict": "total_corrected", "stated_total": 80.0, "note": "the technical part carries 80 marks"}, 80, "corrected to 80"),
    ({"verdict": "rows_recovered", "rows": ["Local office: 5"]}, 80, "Local office: 5"),
    ({"verdict": "tender_inconsistent", "note": "every printed row is there; a contradiction in the tender"}, 100, "contradiction in the tender"),
    ({"verdict": "unresolved", "unclaimed": ["p.4 Training: 20"]}, 100, "p.4 Training: 20"),
    (None, 100, "the reason is not known"), (None, 80, None), (None, None, None)])
def test_the_total_uses_the_extractions_own_marks_check(check, printed, words):
    t = M.totals([{"max_marks": 80, "needs_person_marks": 80}], printed, check)
    assert (words in t["warnings"][0]) if words else not t["warnings"]


def test_person_rows_keep_their_marks_in_the_total(monkeypatch):
    row = M.evaluate_item(CTX, item("Technical presentation", "Presentation before the committee.", 30, mode="committee_hitl"))
    assert row["needs_person_marks"] == 30 and row["verdict"] is None and row["person_reason"]
    t = M.totals([row], 100.0)
    assert t["max_marks"] == 30 and t["warnings"]


def test_a_failed_row_gets_no_marks_and_needs_a_person():
    row = M._failed({"id": "x", "max_marks": 5}, ValueError("boom"))
    assert row["needs_person_marks"] == 5 and row["proven_marks"] is None


@pytest.mark.parametrize("scheme_text, n", [("1 project: 8 marks; 2 or more projects: 10 marks", 2), ("5 marks per project, max 10 marks", 1),
                                            ("Full marks for 4 projects or more, otherwise proportionate.", 3)])
def test_verify_recomputes_the_same_marks(monkeypatch, scheme_text, n):
    names = ["Alpha", "Beta", "Gamma", "Delta"][:n]
    ask(monkeypatch, pq([assessed(f"{x} portal", x, [x]) for x in names], [ev(x, x, f"{x} Board") for x in names]))
    row = M.evaluate_item(CTX, item("Experience in portals", scheme_text, 10, proof="Completion certificate"))
    assert row["proven_marks"] > 0 and V.recompute(row) == pytest.approx(row["proven_marks"])
    row["proven_marks"] += 1
    assert V.recompute(row) != row["proven_marks"]


def test_nothing_in_the_package_names_a_client_or_a_tender():
    import re
    src = " ".join(p.read_text(encoding="utf-8") for p in Path(M.__file__).parent.glob("*.py"))
    assert not re.search(r"keltron|nilambur|bcpl|dhamul|affiliation|e-?banker|birdev|vgil|\bTQ-\d", src, re.I)

# ---------------------------------------------------------------- three readings of a row


def llm_says(fast, judge):
    return SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=lambda *a, model=None, **k: {"f": fast, "j": judge}[model])


ODD = item("Works", "For every eligible engagement successfully completed the bidder shall be credited with 3 marks, not exceeding 15.", 15)
PER = {"earns": "experience", "kind": "per_unit", "counts": "projects", "marks_per_step": 3, "units_per_step": 1, "max_units": 5}


def test_two_models_that_agree_outvote_the_rules():
    s, kind, how = R.read(ODD, llm_says(PER, PER))
    assert S.marks_for(s, 4) == 12 and kind["type"] == I.EXPERIENCE and how["agreed"]


def test_readings_that_give_different_marks_go_to_a_person():
    other = {**PER, "kind": "bands", "bands": [{"from": 1, "to": None, "marks": 15}]}
    s, _, how = R.read(ODD, llm_says(PER, other))
    assert how["agreed"] is None and not s["readable"] and S.marks_for(s, 9) == 0


def test_a_number_the_row_does_not_print_is_refused():
    assert R.to_scheme({**PER, "marks_per_step": 7}, ODD) is None
    assert R.to_scheme({"kind": "bands", "counts": "projects", "bands": [{"from": 40, "to": None, "marks": 15}]}, ODD) is None


@pytest.mark.parametrize("raw, value", [("40 crore", 4e8), ("Rs. 80 lakh", 8e6), ("1,00,000", 1e5), ("three", 3), (7, 7), ("2.5 Cr.", 2.5e7), (None, None)])
def test_figures_are_converted_by_code(raw, value):
    assert R._figure(raw) == value


def test_same_marks_in_another_form_agree():
    a = S.read(item("Projects", "1 project: 5 marks; 2 or more projects: 10 marks"))
    b = R.to_scheme({"kind": "per_unit", "counts": "projects", "marks_per_step": 5, "units_per_step": 1}, item("Projects", "5 marks 10", 10))
    assert R.same(a, b)
    assert not R.same(a, S.read(item("Projects", "2 or more projects: 10 marks")))


def test_without_the_llm_the_rules_stand_alone():
    s, _, how = R.read(SLABS, SimpleNamespace(enabled=False))
    assert s["kind"] == "bands" and how["agreed"] is None


def test_no_answer_from_the_models_is_not_agreement():
    s, _, _ = R.read(SLABS, llm_says(None, None))
    assert not s["readable"]


def test_a_unit_printed_once_in_the_title_reaches_every_figure():
    row = item("Avg. turnover (INR in Crores)", "5 - 10 : 4 marks\n>10 - 20 : 6 marks\n>20 : 8 marks", 8)
    raw = {"earns": "turnover", "kind": "bands", "counts": "rupees", "bands": [{"from": "5", "to": "10", "marks": 4},
           {"from": "10", "from_included": False, "to": "20", "marks": 6}, {"from": "20", "from_included": False, "to": None, "marks": 8}]}
    assert S.marks_for(R.to_scheme(raw, row), 1.2e8) == 6 and R.same(R.to_scheme(raw, row), S.read(row))


def test_readings_that_differ_only_at_a_limit_give_the_lower_marks():
    row = item("Engineers", "> 25 persons : 6 marks\n> 15 to 25 persons : 4 marks\n> 5 to 15 persons : 2 marks", 6)
    raw = {"earns": "headcount", "kind": "bands", "counts": "employees", "bands": [{"from": "25", "from_included": False, "to": None, "marks": 6},
           {"from": "15", "to": "25", "marks": 4}, {"from": "5", "to": "15", "marks": 2}]}
    s, _, _ = R.read(row, llm_says(raw, raw))
    assert [S.marks_for(s, n) for n in (5, 6, 15, 16, 26)] == [0, 2, 2, 4, 6]


# ---------------------------------------------------------------- evidence never depends on who gives the marks

PEOPLE = {"earns": "person", "kind": "all_or_nothing", "counts": "other", "target": None}


def paper_ctx(text, words, reading=None):
    """A completion paper with ``text``; the model copies ``words`` ({thing number: words}) for it, None when it does not answer."""
    def reply(purpose, *a, **k):
        if purpose == "tq_done":
            return None if words is None else {"answers": [{"paper": 1, "thing": n, "words": w} for n, w in words.items()]}
        return reading if purpose == "tq_read" else None
    return SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({"file_name": "letter.pdf"}, {1: text}),
                              "llm": SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=reply)})


LIST_ROW = item("UPI, IMPS, BBPS, Aadhaar Pay", "Full marks if all modules implemented.", 5, proof="Completion letters")


@pytest.mark.parametrize("text, words, done", [
    ("We confirm that UPI and IMPS services are operational.", {1: "UPI and IMPS services are operational", 2: "UPI and IMPS services are operational"}, ["UPI", "IMPS"]),
    ("We confirm that the IMPS Switch is live.", {1: None, 2: "the IMPS Switch is live"}, ["IMPS"]),  # the order alone names UPI
    ("Modules implemented:\n* cIMPS\n* IMPS\n* HR", {1: None, 2: "* IMPS"}, ["IMPS"]),  # a bare name of a module list
    ("The Unified Payments Interface is operational.", {1: "The Unified Payments Interface is operational", 2: None}, ["UPI"]),
    ("Thank you for your support during the audit.", {1: "UPI is operational", 2: None}, []),  # words that are not on the paper
    ("The switch is live since May.", {1: "The switch is live since May", 2: None}, []),  # words that do not name it
    ("We confirm that UPI is live.", None, [])])  # no answer: never proven
def test_a_listed_thing_is_proven_only_by_a_completion_paper_that_names_it(monkeypatch, text, words, done):
    bands = {"earns": "experience", "kind": "all_or_nothing", "counts": "other", "target": None}
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"], options=["UPI", "IMPS"])], [ev("e1", "p1")]))
    row = M.evaluate_item(paper_ctx(text, words, bands), LIST_ROW)
    u = row["units"][0]
    assert u["proven_items"] == done and u["status"] == ("proven" if done else "possible")
    assert row["evidence_verdict"] == I.PARTIAL
    if len(done) < 2:
        assert u["to_get"] and any("completion paper" in w for w in u["why"])


def voting_ctx(answer):
    return SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({"file_name": "letter.pdf"}, {1: "UPI is live."}), "llm": SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=lambda purpose, *a, **k:
                                                                     answer if purpose == "tq_read" else None)})


@pytest.mark.parametrize("title, text", [
    ("Disaster recovery set-up and drills", "Full marks if a DR drill was done with audit trail; partial if done but no audit."),
    ("UPI, IMPS, BBPS, e-KYC", "Full marks if all modules implemented and compliant."),
    ("Hospital modules rolled out", "Full marks for live implementation at a client.")])
def test_people_give_the_marks_but_the_evidence_is_still_checked(monkeypatch, title, text):
    calls = ask(monkeypatch, pq([assessed("A", "p1", ["e1"], options=["UPI"])], [ev("e1", "p1")]))
    row = M.evaluate_item(voting_ctx(PEOPLE), item(title, text, 3, proof="Client completion letters"))
    assert calls and row["verdict"] and row["evidence_verdict"] and row["evidence"]
    assert any("could not be checked" in w for w in row["units"][0]["why"])  # the model that reads the letter did not answer
    assert (row["proven_marks"], row["needs_person_marks"], row["marks_calculated"]) == (0.0, 3.0, False)
    assert "people give these marks" in row["person_reason"]
    adds_up(row)


@pytest.mark.parametrize("title, text", [("Technical presentation", "Presentation before the committee."),
                                         ("Project Manager", "CV of the proposed Project Manager."), ("Work plan", "Quality of the work plan.")])
def test_rows_only_people_can_judge_get_no_verdict(monkeypatch, title, text):
    calls = ask(monkeypatch, pq([], []))
    row = M.evaluate_item(voting_ctx(PEOPLE), item(title, text, 10, mode="committee_hitl"))
    assert not calls and row["verdict"] is None and row["needs_person_marks"] == 10


def test_company_registrations_are_evidence(monkeypatch):
    calls = ask(monkeypatch, {**cert("Meets"), "check_types": ["tax_registration"]})
    row = M.evaluate_item(voting_ctx(PEOPLE), item("Regulatory documentation (GST, PAN, COI)", "Marks for submission of GST, PAN and COI.", 5))
    assert calls and row["type"] == I.REGISTRATION and row["verdict"] == I.MEETS


def test_a_certificate_level_is_no_number_of_certificates(monkeypatch):
    ask(monkeypatch, cert("Meets"))
    ctx = SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({}, {1: "Lead Appraiser: X"})})
    row = M.evaluate_item(ctx, item("CMMI maturity level 3 or above", "CMMI Leve 3 or above = 10 Marks.", 10))
    assert (row["verdict"], row["proven_marks"]) == (I.MEETS, 10.0)


@pytest.mark.parametrize("clients, units", [
    (("Birch Sahakari Bank Ltd, Townley", "Nadir Mahanagarpalika Karmachari Sahakari Bank Ltd, Nadir"), 2),
    (("Birch Sahakari Bank Ltd, Townley", "The Birch Sahakari Bank Ltd"), 1)])
def test_like_titles_of_two_clients_are_two_projects(monkeypatch, clients, units):
    names = ["ATM switch and card system", "ATM switch system with cards"]
    ask(monkeypatch, pq([assessed(names[0], "p1", ["e1"], "close", [AWARD_ONLY]), assessed(names[1], "p2", ["e2"])],
                        [ev("e1", "p1", clients[0]), ev("e2", "p2", clients[1])]))
    row = M.evaluate_item(CTX, item("Switch projects", "1 project: 5 marks; 2 or more projects: 10 marks", proof="Completion letter"))
    assert len(row["units"]) == units and row["proven_marks"] == 5.0  # the finished one is never hidden behind the other bank


@pytest.mark.parametrize("title, proven, possible", [("Product certifications (e.g., ISO 27001, STQC etc.)", 1.0, 1.0),
                                                     ("ISO certificates of the bidder", 2.0, 0.0)])
def test_a_certificate_the_row_does_not_name_is_the_buyers_choice(monkeypatch, title, proven, possible):
    monkeypatch.setattr(E.C, "_held_iso", lambda ctx, fams: [{"family": "27001"}, {"family": "9001"}])
    monkeypatch.setattr(E, "ask_pq", lambda c, i, req, cat, **k: cert("Meets" if "ISO" in req else "Unable to Verify"))
    ctx = SimpleNamespace(**{**CTX.__dict__, "company_docs_of": lambda *a: []})
    row = M.evaluate_item(ctx, item(title, "Full marks for 3 or more valid certifications, otherwise proportionate.", 3))
    assert (row["proven_marks"], row["possible_marks"]) == (proven, possible)


# ---------------------------------------------------------------- the question asked is the row's own

@pytest.mark.parametrize("title, text, asked", [
    ("Integration with Regulators (RBI, NPCI, UIDAI etc.)", "Full marks if proven live integration with all.", "Proven live integration with RBI, NPCI or UIDAI."),
    ("Property Tax, Water Billing, Trade Licence", "Full marks if all modules implemented and in use.", "Property Tax, Water Billing or Trade Licence implemented and in use."),
    ("Hospital system (OPD, IPD, Pharmacy)", "Full marks if all modules are in production in a Government hospital.",
     "OPD, IPD or Pharmacy are in production in a Government hospital."),
    ("Channels: ATM, POS, Micro ATM & Kiosk", "Full marks if all are live.", None),  # one item or two: not for the rule to say
    ("Portal for Central Govt, State Govt, PSU", "5 marks per project.", None)])
def test_a_plain_list_takes_the_place_of_all(title, text, asked):
    got = L.by_rule(title, text)
    assert (L.question(got) if got else None) == asked


ROW = "Delivery channels\nThe bidder should have integrated ATM Switch, SMS Gateway and Micro ATM with the CBS of a co-operative bank, live since one year. 5 marks."


@pytest.mark.parametrize("things, asked, wrong", [
    (["ATM Switch", "SMS Gateway", "Micro ATM"], "integrated {LIST} with the CBS of a co-operative bank, live since one year", None),
    (["ATM Switch", "SMS Gateway"], "integrated {LIST} with the CBS of a co-operative bank, live since one year", "left out|lost"),
    (["ATM Switch", "SMS Gateway", "Micro ATM"], "integrated {LIST} with the CBS", "conditions lost"),
    (["ATM Switch", "SMS Gateway", "Micro ATM"], "successfully integrated {LIST} with the CBS of a co-operative bank, live since one year", "does not use"),
    (["ATM Switch", "SMS Gateway", "UPI"], "integrated {LIST} with the CBS of a co-operative bank, live since one year", "not printed"),
    (["ATM Switch", "SMS Gateway", "Micro ATM"], "integrated with the CBS of a co-operative bank, live since one year", "must hold")])
def test_a_models_list_question_is_checked_against_the_row(things, asked, wrong):
    got = "; ".join(L.problems(ROW, things, asked))
    assert (not got) if wrong is None else __import__("re").search(wrong, got), got


@pytest.mark.parametrize("text, tender, asked", [
    ("Live implementation in Urban Co-op Banks", "RFP for Implementation of Core Banking Solution (CBS)", "of Core Banking Solution in Urban"),
    ("Successful deployment at Municipal Corporations", "Selection of agency for Property Tax System", "deployment of Property Tax System at"),
    ("Live implementation of payroll software in Urban Co-op Banks", "Implementation of Core Banking Solution", "of payroll software in Urban"),
    ("Experience in Municipal Corporations", "Selection of agency for Property Tax System", "Experience in Municipal Corporations")])
def test_a_row_that_names_no_software_means_the_tenders(text, tender, asked):
    got = E.experience_requirement(text, S.read(item(text, "", 5)), None, {"title": tender})
    assert asked in got and ("Property Tax" in got) == ("Property Tax" in asked)


@pytest.mark.parametrize("text, field", [("Experience in years of completed similar works in India", "similar works in India"),
                                         ("Years of similar projects", "similar projects"), ("Years of experience in India in payroll software", "payroll software")])
def test_a_place_is_no_field_of_work(text, field):
    assert E.field_of_work(text) == field


def test_the_number_is_added_only_when_more_projects_must_be_read():
    small, large = (S.read(item("ERP projects", t, 20)) for t in ("5 marks per project, max 4 projects.", "1 mark per project, max 20 projects."))
    assert "At least" not in E.experience_requirement("ERP projects", small, None)
    assert "At least 20 projects" in E.experience_requirement("ERP projects", large, None)


@pytest.mark.parametrize("client, status", [("Riverside Smart City Ltd", "possible"), ("Riverside Municipal Corporation", "proven"), ("Nagar Nigam Riverside", "proven")])
def test_a_company_is_not_the_municipal_body_it_works_for(monkeypatch, client, status):
    v = pq([assessed("Stores software", "p1", ["e1"])], [ev("e1", "p1", client)])
    v["requirement"] = "Experience in Municipal Corporations."
    ask(monkeypatch, v)
    row = M.evaluate_item(CTX, item("Experience in Municipal Corporations", "1 project: 8 marks; 2 or more projects: 10 marks.", 10, proof="Completion certificates"))
    assert row["units"][0]["status"] == status


def test_a_ranking_of_the_maker_is_not_answered_by_our_copyright(monkeypatch):
    calls = ask(monkeypatch, {**cert("Unable to Verify"), "check_types": ["other"]})
    r = M.ownership(CTX, item("OEM Leadership (e.g. a published ranking)", "Full marks if the router OEM is listed as Leader.", 5), S.read(item("x", "Full marks if listed.", 5)))
    assert r.evidence_verdict == I.UTV and not r.proven_marks and "owner of the proposed software" not in " ".join(calls)


def test_ownership_alone_does_not_prove_web_based_and_in_use(monkeypatch):
    calls = ask(monkeypatch, {**cert("Meets"), "check_types": ["product_ownership"]})
    r = M.ownership(CTX, item("Ready-made and proven web based software", "The bidder should be the OEM of a web-based solution that complies with the "
                              "functional requirements of the RFP.", 5, proof="Copyright certificate"), S.read(item("x", "Full marks if met.", 5)))
    assert any("web based" in c or "web-based" in c for c in calls[1:]) and r.evidence_verdict == I.PARTIAL and not r.proven_marks
    assert any("compliance statement" in str(u.get("to_get")) for u in r.units)


@pytest.mark.parametrize("kind, words, possible", [
    ("separate_thing", "the licensing portal is live", True),   # one of two things asked is proven: Partially Meets, the other named
    ("separate_thing", None, False),                            # its completion paper does not name the part either
    ("work", "the licensing portal is live", False)])           # a property of the same thing is no second thing
def test_a_proven_part_of_several_things_counts_and_names_the_rest(monkeypatch, kind, words, possible):
    v = short()
    v["parts"][0]["attributes"] = [{"n": 1, "text": "licensing portal", "core": True}, {"n": 2, "text": "payment reconciliation", "core": True}]
    ask(monkeypatch, v)
    gap = gap_ctx("not_stated", kind)
    old = gap.llm.json_call
    ctx = SimpleNamespace(**{**gap.__dict__, "doc": lambda *a, **k: ({"file_name": "letter.pdf"}, {1: "We confirm the licensing portal is live."}),
                             "llm": SimpleNamespace(enabled=True, fast_model="f", judge_model="j", json_call=lambda purpose, *a, **k: {
                                 "answers": [{"paper": 1, "thing": 1, "words": words}]} if purpose == "tq_done" else old(purpose))})
    row = M.evaluate_item(ctx, SLABS)
    assert row["evidence_verdict"] == (I.PARTIAL if possible else I.UTV) and row["proven_marks"] == 0.0
    if possible:
        assert "payment reconciliation" in row["to_get"][0]


@pytest.mark.parametrize("thing, paper, there", [
    ("ATM switch integration", "completed the integration of IMPS Switch services", False), ("ATM switch integration", "ATM EFT Payments Switch", True),
    ("CBS implementation", "delivered the Core Banking Solution", True), ("ERP implementation", "an Enterprise Resource Planning system", True),
    ("Interbank integration (e.g., NFS)", "integration with other banks", True), ("Payroll software", "a payroll module", True)])
def test_an_abbreviation_of_the_asked_thing_stands_in_the_paper(thing, paper, there):
    assert E._abbreviations_there(thing, paper) is there


@pytest.mark.parametrize("thing, state", [("Live/Operational status", True), ("Successfully completed", True), ("ATM switch live", False), ("Reconciliation module", False)])
def test_a_state_is_no_thing(thing, state):
    assert E._is_state(thing) is state


@pytest.mark.parametrize("text", ["CMMI Leve 3 or above = 10 Marks.", "CMMI Level-5: 10 marks", "Valid CMMI Lev. 4 certificate = 10 marks"])
def test_a_level_read_as_a_count_still_earns_the_marks(monkeypatch, text):
    ask(monkeypatch, cert("Meets"))
    ctx = SimpleNamespace(**{**CTX.__dict__, "doc": lambda *a, **k: ({}, {1: "Lead Appraiser: X"})})
    n = float(__import__("re").search(r"\d", text).group(0))
    r = M.certification(ctx, item("CMMI maturity level", text, 10), {**S.read(item("x", "Full marks if held.", 10)), "kind": "all_or_nothing", "measure": "certificates", "target": n})
    assert (r.evidence_verdict, r.proven_marks) == (I.MEETS, 10.0)


@pytest.mark.parametrize("asked, client, is_kind", [
    ("Core banking live in Urban Co-operative Banks", "Shivaji Nagari Sahakari Bank Ltd, Karad", True), ("live in UCBs", "The Merchant's Co-op. Bank Ltd", True),
    ("live in UCBs", "The Satara District Central Co-operative Bank Ltd", False), ("live in UCBs", "Sikkim State Co-operative Bank Ltd", False),
    ("live in UCBs", "Tripura Co-operative Apex Bank Ltd", False), ("live in UCBs", "Jai Hind Credit Co-operative Society Ltd", False),
    ("live in UCBs", "Water Project (World Bank), Dept. of Co-operation", False), ("live at District Central Co-operative Banks", "Satara DCC Bank", True),
    ("live at commercial clients", "Shivaji Nagari Sahakari Bank Ltd", None)])
def test_the_kind_of_bank_follows_from_its_name(asked, client, is_kind):
    assert E.client_is(asked, client) is is_kind


@pytest.mark.parametrize("client, verdict", [("Karad Nagari Sahakari Bank Ltd", I.PARTIAL), ("The Satara District Central Co-operative Bank Ltd", I.UTV)])
def test_a_kind_of_bank_no_quote_states_is_settled_by_the_name(monkeypatch, client, verdict):
    v = pq([{**assessed("CBS", "p1", ["e1"], "related", missing=[2]), "shows": [1]}], [ev("e1", "p1", client)], "Unable to Verify")
    v["requirement"] = "Live implementation of Core Banking Solution in Urban Co-op Banks."
    v["parts"][0]["attributes"] = [{"n": 1, "text": "Live implementation of CBS", "core": True}, {"n": 2, "text": "Client is an Urban Co-op Bank", "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(CTX, item("Live implementation in Urban Co-op Banks", "3 banks: 5 marks; 1 bank: 2 marks", 5, proof="Client certificates"))
    assert row["evidence_verdict"] == verdict and bool(row["units"]) == (verdict == I.PARTIAL)


def test_a_name_that_is_only_mentioned_is_no_evidence(monkeypatch):
    bands = {"earns": "experience", "kind": "all_or_nothing", "counts": "other", "target": None}
    ask(monkeypatch, pq([assessed("A", "p1", ["e1"], options=["UPI", "IMPS"])], [ev("e1", "p1")]))
    ctx = paper_ctx("IMPS is live.", {1: "IMPS is live"}, bands)
    old = ctx.llm.json_call
    ctx.llm.json_call = lambda purpose, *a, **k: {"answers": [{"project": 1, "name": "UPI", "answer": "mentioned", "why": "only its guidelines"},
                                                              {"project": 1, "name": "IMPS", "answer": "ordered"}]} if purpose == "tq_item" else old(purpose)
    u = M.evaluate_item(ctx, LIST_ROW)["units"][0]
    assert u["shown_items"] == ["IMPS"] and u["proven_items"] == ["IMPS"] and any("only mentioned" in w for w in u["why"])


@pytest.mark.parametrize("text, count", [
    ("Minimum number of clients: 11", True), ("Minimum number of projects: At least 4", True), ("Number of banks (at least 20)", True),
    ("Total number of similar projects", True), ("Number of users: 500", False), ("Number of branches at least 100", False),
    ("Client is a Municipal Corporation", False), ("Number of projects in cloud based ERP", False)])
def test_how_many_is_counted_in_code_and_no_condition_of_one_project(monkeypatch, text, count):
    v = pq([{**assessed("Tax portal", "p1", ["e1"], "related", missing=[2]), "shows": [1]}], [ev("e1", "p1")], "Unable to Verify")
    v["parts"][0]["attributes"] = [{"n": 1, "text": "Tax portal", "core": True}, {"n": 2, "text": text, "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(CTX, SLABS)
    assert (row["proven_marks"] > 0) is count


def test_an_order_does_not_prove_an_ongoing_work(monkeypatch):
    v = pq([assessed("Portal", "p1", ["e1"])], [ev("e1", "p1", dtype="LOI")])
    v["requirement"] = "Experience in ongoing/completed similar works."
    ask(monkeypatch, v)
    ctx = paper_ctx("", {})
    row = M.experience(ctx, item("Experience in ongoing/completed similar works", "1 project: 8 marks; 2 or more projects: 10 marks.", 10, proof="Work orders or completion certificates"),
                       S.read(SLABS))
    assert [u["status"] for u in row.units] == ["possible"] and row.evidence_verdict == I.PARTIAL


@pytest.mark.parametrize("thing, quote, own", [
    ("BBPS", "BBPS (Bharat Bill Payment System)\nBus Ticketing facility", True), ("CKYC", "Modules:\n* cKYC\n* HR", True), ("Payroll", "2. Payroll - Rs. 3,20,000", True),
    ("RBI", "HR Module/RBI Returns.", False), ("RBI", "* RBI Returns\n* HR", False), ("Trade Licence", "Trade Licence is being run by another agency", False),
    ("DLP", "DLP was dropped from the order", False), ("HR", "Dy. Manager (HR) will be the nodal officer", False), ("UPI", "integration as per UPI guidelines", False)])
def test_an_entry_of_an_orders_list(thing, quote, own):
    assert E._own_line(thing, quote) is own


@pytest.mark.parametrize("thing, quote, paper, named", [
    ("ATM switch", "completed the implementation of an EFT Payments Switch", "RE: ATM EFT Payments Switch Implementation", True),
    ("ATM switch", "completed the integration of IMPS Switch services", "RE: IMPS Switch implementation", False),
    ("Building Plan Approval", "online approval of building plans is in use", "", True), ("Mobile Banking", "net banking is live", "", False),
    ("Property Tax", "the tax portal is live", "", False), ("UPI", "the switch is live", "", False)])
def test_a_quote_names_a_thing_word_by_word(thing, quote, paper, named):
    assert E._names(thing, quote, paper or quote) is named


@pytest.mark.parametrize("text, is_list", [("Full marks for live integration with ATM switch and interbank networks.", False),
                                           ("Full marks if live integration with both ATM switch and interbank networks.", True)])
def test_a_pair_is_a_list_only_when_the_row_says_both(text, is_list):
    llm = SimpleNamespace(enabled=True, fast_model="f", json_call=lambda *a, **k: {"things": ["ATM switch", "interbank networks"], "asked": "live integration with {LIST}"})
    assert bool((L.ask(llm, "Switch integration", text) or {}).get("things")) is is_list


@pytest.mark.parametrize("text, work", [("Work performed in India", False), ("Client is a Government department", False), ("Value of Rs 2 crore", False),
                                        ("Work executed in Maharashtra within last 5 years", False), ("Development of a web portal", True), ("ERP implementation", True),
                                        ("Live/Operational status", True)])
def test_a_completion_paper_is_asked_only_for_the_work(text, work):
    assert E.about_the_work(text) is work


def years_run(monkeypatch, dtype, dates, slabs, gaps=(), title="Experience in software development"):
    """A project judged as matching from 2014, a second one with a completion letter from ``dates``."""
    first = {**assessed("Old ERP", "p1", ["e1"]), "dates": [("2014-06-01", "award")]}
    second = {**assessed("Tax portal", "p2", ["e2"]), "dates": dates}
    v = pq([first, second], [ev("e1", "p1", dtype=dtype), ev("e2", "p2", "Beta Bank")])
    v["parts"][0]["gaps"] = list(gaps)
    v["parts"][0]["duration"] = {"years_since_first": 12.0, "anchored_on": "match", "first_project": "Old ERP", "first_date": "2014-06-01", "evidence_ids": ["e1"]}
    age = {"id": "a", "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "considered_not_used": [], "trace": {}}
    ask(monkeypatch, age, v)
    row = item(title, slabs, 10, proof="Work orders and completion certificates")
    return M.years(CTX if dtype != "LOI" else paper_ctx("The tax portal is live.", {1: "The tax portal is live"}), row, S.read(row))


def test_years_run_from_finished_work_not_from_an_order(monkeypatch):
    r = years_run(monkeypatch, "LOI", [("2021-06-01", "done_by")], "3 years: 5 marks; more than 10 years: 10 marks",
                  title="Experience in completed software projects")
    assert r.units[0]["status"] == "proven" and r.units[0]["years"] == 5.0 and "Tax portal" in r.units[0]["unit"]
    assert r.evidence_verdict == I.PARTIAL and r.units[-1]["status"] == "possible" and "Old ERP" in r.units[-1]["unit"]


def test_fewer_years_than_the_top_step_are_not_simply_met(monkeypatch):
    r = years_run(monkeypatch, "Completion Certificate", [("2021-06-01", "done_by")], "1 mark per year, maximum 15 marks")
    assert r.units[0]["years"] == 12.0 and r.units[0]["status"] == "proven"
    r = years_run(monkeypatch, "Completion Certificate", [("2021-06-01", "done_by")], "3 years: 5 marks; more than 15 years: 10 marks")
    assert r.evidence_verdict == I.PARTIAL


def test_slabs_of_years_make_a_row_about_years():
    bands = {"earns": "experience", "kind": "bands", "counts": "years", "bands": [{"from": "2", "to": "5", "marks": 5}, {"from": "5", "from_included": False, "to": None, "marks": 10}]}
    _, kind, _ = __import__("backend.app.qualify_tq.reading", fromlist=["read"]).read(
        item("Experience in years of similar works", "2 to 5 years - 5 marks, more than 5 years - 10 marks", 10, proof="work orders"), voting_ctx(bands).llm)
    assert kind["type"] == I.YEARS


@pytest.mark.parametrize("n, slabs, verdict", [
    (1, "10 marks per project, maximum 20 marks", I.PARTIAL), (2, "10 marks per project, maximum 20 marks", I.MEETS),
    (1, "1 project: 8 marks; 2 or more projects: 20 marks", I.PARTIAL), (1, "Full marks if the bidder has such experience", I.MEETS)])
def test_the_evidence_answer_counts_what_the_row_asks_for(monkeypatch, n, slabs, verdict):
    names = (("Sugar factory accounts", "Riverside Sugar Mills"), ("Hospital stores", "Hilltop Medical Trust"))[:n]
    ask(monkeypatch, pq([assessed(x, f"p{k}", [f"e{k}"]) for k, (x, _) in enumerate(names)], [ev(f"e{k}", f"p{k}", c) for k, (_, c) in enumerate(names)]))
    row = M.evaluate_item(CTX, item("ERP projects executed", slabs, 20, proof="Completion certificates"))
    assert row["evidence_verdict"] == verdict
    assert any("of the 2" in x for x in row["notes"]) is (verdict == I.PARTIAL)


@pytest.mark.parametrize("words, shown", [("The tax portal is live", True), (None, False)])
def test_a_possible_project_shows_the_part_its_letter_proves_and_stays_possible(monkeypatch, words, shown):
    a = {**assessed("Portal", "p1", ["e1"], "close", missing=[2]), "shows": [1]}
    v = pq([a], [ev("e1", "p1")], "Partially Meets")
    v["parts"][0]["attributes"] = [{"n": 1, "text": "tax portal", "core": True}, {"n": 2, "text": "payment gateway", "core": False}]
    ask(monkeypatch, v)
    u = M.evaluate_item(paper_ctx("The tax portal is live.", {1: words}), SLABS)["units"][0]
    assert u["status"] == "possible" and bool(u["named_when_done"]) is shown and not any("does not name" in w for w in u["why"])


def test_too_few_years_do_not_unprove_the_project_they_run_from(monkeypatch):
    r = years_run(monkeypatch, "Completion Certificate", [("2021-06-01", "done_by")], "3 to 15 years: 5 marks; more than 15 years: 10 marks",
                  ["15 years of experience not proven by a quote-backed start date"])
    assert r.units[0]["status"] == "proven" and r.units[0]["years"] == 12.0 and r.proven_marks == 5.0 and r.evidence_verdict == I.PARTIAL


MAIL = "From\nR. Naik\ngm@bank.example\nTo\nSales desk\nsales@firm.example\nDate  5 Sep 2024 at 11:52 AM\nThe tax portal is live."


@pytest.mark.parametrize("text, asked, status", [
    ("The tax portal is live.", "Experience in tax portals.", "proven"),
    ("The tax portal is live. We thank the company for this CSR activity.", "Experience in tax portals.", "possible"),
    ("The tax portal is live, developed free of cost for the Corporation.", "Experience in tax portals.", "possible"),
    ("The tax portal is live. We thank the company for this CSR activity.", "Tax portals for clients, each with a work order.", None),
    ("The tax portal is live. Warranty support was free of cost for one year.", "Experience in tax portals.", "proven"),
    (MAIL, "Experience in tax portals.", "possible")])
def test_unpaid_work_and_printed_mails_prove_nothing_alone(monkeypatch, text, asked, status):
    v = pq([assessed("Tax portal", "p1", ["e1"])], [ev("e1", "p1")])
    v["requirement"] = asked
    v["parts"][0]["attributes"] = [{"n": 1, "text": "tax portal", "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx(text, {1: "The tax portal is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == ([status] if status else [])
    assert (row["evidence_verdict"] == I.UTV) is (status is None) and (status == "proven" or row["proven_marks"] == 0.0)


LETTER = ("Email: info@bank.example\nCLIENT REFERENCE LETTER\nDate: 5 June 2026\nTO WHOM IT MAY CONCERN\nContract Period\nFrom 2015 to date\nThe tax portal is live.\n"
          "Authorized Signatory:\nEmail: head@bank.example")


@pytest.mark.parametrize("text, mail", [
    (MAIL, True), (LETTER, False), ("Date: 12 October 2020\nTo, The Managing Director\nRef: your e-mail dated 12 October 2020\nEmail ID: office@corp.example", False),
    (MAIL + "\n\nCompletion certificate\nFor the Bank\nAuthorised Signatory (seal)", False)])  # a signed letter that was sent by e-mail
def test_only_a_plain_mail_body_is_no_letter(text, mail):
    assert E.is_email({1: text}) is mail


@pytest.mark.parametrize("text, time_in_field", [
    ("Experience of the company in the software development domain (1 mark per year)", True), ("Presence of the bidder in Software Development (Years of operation)", True),
    ("The firm should be working in the IT field for 5 completed years", True), ("Years of experience in ongoing/completed similar works", False),
    ("Years of experience in delivering portals to Government clients", False), ("Number of years implementing ERP", False)])
def test_time_in_a_field_or_years_of_delivered_work(text, time_in_field):
    assert E.asks_time_in_field(text) is time_in_field


REGISTER = ("Extract from the Register of Copyrights\n4. Class and description of the work : COMPUTER SOFTWARE WORK\n9. Year and country of first publication and name, address : 2009 INDIA\n"
            "and nationality of the publisher FIRM LTD\n10. Years and countries of subsequent publications : ONLY IN INDIA")


@pytest.mark.parametrize("title, years", [("Experience of the company in software development", 16.4), ("Experience of the company in completed software projects", 12.0),
                                          ("Experience of the company in civil construction", 12.0)])
def test_the_copyright_register_shows_time_in_the_software_field_only(monkeypatch, title, years):
    first = {**assessed("Old ERP", "p1", ["e1"]), "dates": [("2014-06-01", "award")]}
    v = pq([first], [ev("e1", "p1")])
    v["parts"][0]["duration"] = {"years_since_first": 12.0, "anchored_on": "match", "first_project": "Old ERP", "first_date": "2014-06-01", "evidence_ids": ["e1"]}
    age = {"id": "a", "verdict": "Unable to Verify", "explanation": "", "parts": [], "evidence": [], "considered_not_used": [], "trace": {}}
    ask(monkeypatch, age, v)
    ctx = SimpleNamespace(**{**CTX.__dict__, "company_docs": lambda: [{"id": "c1", "document_type": "Copyright Registration", "file_name": "register.pdf"}],
                             "doc": lambda *a, **k: ({}, {1: REGISTER})})
    row = item(title, "1 mark per year, maximum 15 marks", 15)
    r = M.years(ctx, row, S.read(row))
    assert r.units[0]["years"] == years and r.units[0]["status"] == "proven"
    assert r.evidence_verdict == (I.MEETS if years > 15 else I.PARTIAL)


def test_an_order_shows_when_the_activity_began(monkeypatch):
    r = years_run(monkeypatch, "LOI", [("2021-06-01", "done_by")], "3 to 15 years: 5 marks; more than 15 years: 10 marks")
    assert r.units[0]["years"] == 12.0 and r.units[0]["status"] == "proven" and "began" in r.units[0]["why"][0]


@pytest.mark.parametrize("print_, units", [("one-paper", 1), (None, 2)])
def test_one_paper_filed_under_two_clients_is_one_project(monkeypatch, print_, units):
    e1, e2 = ev("e1", "p1", "Riverside Sugar Mills"), ev("e2", "p2", "Hilltop Medical Trust")
    if print_:
        e1["same_paper"] = e2["same_paper"] = print_
    ask(monkeypatch, pq([assessed("ERP for stores", "p1", ["e1"]), assessed("ERP for stores", "p2", ["e2"])], [e1, e2]))
    assert len(M.evaluate_item(CTX, SLABS)["units"]) == units


@pytest.mark.parametrize("missing", [[], [2]])
def test_a_project_the_two_readings_dispute_is_possible_and_never_counted(monkeypatch, missing):
    """PQ hands it over as close work with both reasons; nothing settled here afterwards may turn it into a proven one."""
    a = {**assessed("Tax portal", "p1", ["e1"], "close" if not missing else "related", missing=missing), "shows": [1], "work_type": "close",
         "caveats": ["two judge readings disagree on this project"]}
    v = pq([a], [ev("e1", "p1", "Karad Nagari Sahakari Bank Ltd")], "Partially Meets" if not missing else "Unable to Verify")
    v["requirement"] = "Tax portal live in Urban Co-op Banks."
    v["parts"][0]["attributes"] = [{"n": 1, "text": "tax portal", "core": True}, {"n": 2, "text": "Client is an Urban Co-op Bank", "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx("The tax portal is live.", {1: "The tax portal is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == ["possible"] and row["evidence_verdict"] == I.PARTIAL and row["proven_marks"] == 0.0


@pytest.mark.parametrize("letter_date, words, status", [
    ("2025-09-21", "The tax portal is live", "proven"),    # the certificate was there before the bid (1 June 2026), only an extra agreement came later
    ("2026-07-10", "The tax portal is live", "possible"),  # the certificate itself is late
    (None, "The tax portal is live", "possible"),          # nobody knows when it was written
    ("2025-09-21", None, "possible")])                     # in time, but it does not name the work
def test_a_later_extra_paper_takes_nothing_from_a_timely_certificate(monkeypatch, letter_date, words, status):
    a = {**assessed("Tax portal", "p1", ["e1", "e2"], "close"), "shows": [1], "caveats": ["partly shown by papers dated after 2026-06-01: later agreement.pdf (2026-08-01)"]}
    v = pq([a], [{**ev("e1", "p1"), "document_date": letter_date}, {**ev("e2", "p1", dtype="Agreement"), "document_date": "2026-08-01"}], "Partially Meets")
    v["requirement"] = "Experience in tax portals."
    v["parts"][0]["attributes"] = [{"n": 1, "text": "tax portal", "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx("The tax portal is live.", {1: words}), SLABS)
    u = row["units"][0]
    assert u["status"] == status and ("e2" in u["evidence_ids"]) is (letter_date != "2025-09-21")  # the late paper is set aside with a timely one


# ---------------------------------------------------------------- the judge may only ask what the row says

WIDENED = __import__("json").loads((__import__("pathlib").Path(__file__).parent / "data" / "tq_widened_conditions.json").read_text(encoding="utf-8"))
PORTAL = "Development of web portal, chatbot, or WhatsApp bot"


@pytest.mark.parametrize("case", WIDENED, ids=[c["id"] for c in WIDENED])
def test_what_the_judge_adds_is_cut_and_what_the_row_says_stays(case):
    from backend.app.qualify_tq import own_words as O
    got, added = O.narrow(case["row"], case["condition"])
    flat = lambda x: " ".join(__import__("re").findall("[a-z0-9]+", x.lower()))  # noqa: E731
    assert bool(added) is case["added"] and flat(got) == flat(case["narrow"])


@pytest.mark.parametrize("row_text, words, status", [
    ("Experience in similar works in India.", None, "possible"),                                       # its letter shows an ERP, no portal
    ("Experience in similar works in India.", "The tax portal is live", "proven"),                     # its letter names what is left of the condition
    ("Web portal or similar integrated IT systems developed in India.", "The tax portal is live", "proven")])  # the row's own widening stays
def test_a_widened_condition_proves_only_what_the_row_asks(monkeypatch, row_text, words, status):
    v = pq([{**assessed("Stores ERP", "p1", ["e1"]), "shows": [1]}], [ev("e1", "p1")])
    v["requirement"] = row_text
    v["parts"][0]["attributes"] = [{"n": 1, "text": PORTAL + " (or similar integrated digital ecosystem/IT system development)", "core": True}]
    ask(monkeypatch, v)
    u = M.evaluate_item(paper_ctx("The tax portal is live.", {1: words}), SLABS)["units"][0]
    assert u["status"] == status
    assert any("had widened" in w for w in u["why"]) is ("similar works" in row_text)


def two_readings(shows, text="interbank networks", quoted="NFS network", work=("same", "same")):
    a = {**assessed("Switch", "p1", ["e1"], "related", missing=[2]), "shows": [1]}
    e = {**ev("e1", "p1"), "quote": "ATM switch with NFS network connectivity"}
    v = pq([a], [e], "Unable to Verify")
    v["requirement"] = "Integration with ATM switch connected to interbank networks."
    v["parts"][0]["attributes"] = [{"n": 1, "text": "ATM switch", "core": True}, {"n": 2, "text": text, "core": True}]
    r = [{"projects": [{"project": "Switch", "evidence_ids": ["e1"], "work_type": w, "shows": x, "options_shown": {"2": [{"option": text, "quoted_as": quoted}]} if 2 in x else {}}]}
         for x, w in zip(shows, work)]
    v["trace"] = {"parts": [{"judge_raw": r[0], "judge_raw_second": r[1]}]}
    return v


@pytest.mark.parametrize("kw, possible", [
    ({"shows": ([1, 2], [1])}, True), ({"shows": ([1], [1, 2])}, True),                      # one of two readings sees the second part
    ({"shows": ([1], [1])}, False),                                                          # neither does
    ({"shows": ([1, 2], [1]), "quoted": "SWIFT"}, False),                                    # it quotes words that are not in the papers
    ({"shows": ([1, 2], [1]), "quoted": "ATM switch ... NFS network"}, True),                # two quotes joined with dots
    ({"shows": ([1, 2], [1]), "quoted": "ATM switch ... SWIFT"}, False),                     # one of the two is not there
    ({"shows": ([1, 2], [1]), "work": ("same", "close")}, True),                             # one calls it the same work, the other close
    ({"shows": ([1, 2], [1]), "work": ("same", "different")}, False),                        # PQ's own rule answers 'different' from one reading
    ({"shows": ([1, 2], [1]), "text": "Client is a Government department"}, True)])           # the readings differ on the client: a doubt, shown
def test_a_part_only_one_reading_sees_is_disputed_possible_and_shown(monkeypatch, kw, possible):
    ask(monkeypatch, two_readings(**kw))
    row = M.evaluate_item(paper_ctx("The ATM switch is live.", {1: "The ATM switch is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == (["possible"] if possible else []) and row["proven_marks"] == 0.0
    if possible:
        assert "one of two readings sees" in " ".join(row["units"][0]["why"]) and "ATM switch" in row["units"][0]["named_when_done"]


@pytest.mark.parametrize("row, one, other, separate", [
    ("Experience in payment gateway integration and AI based field inspection systems", "payment gateway integration", "AI based field inspection systems", True),
    ("Development of citizen portal & grievance mobile app for ULBs", "grievance mobile app", "citizen portal", True),
    ("Supply of queue management software, as well as token display systems", "queue management software", "token display systems", True),
    ("Development of web portal and live in production", "web portal", "live in production", False),                   # a state
    ("ERP software and cloud based", "ERP software", "cloud based", False),                                          # a property
    ("Cloud services, for hosting ERP applications", "Cloud services", "for hosting ERP applications", False),       # what it is for
    ("Citizen portal or mobile application", "Citizen portal", "mobile application", False),                         # one of the two is enough
    ("Hospital software for Government and PSU clients", "Hospital software", "Government and PSU clients", False),  # the client
    ("Tax portal. Bidder shall also show payroll software", "Tax portal", "payroll software", False)])               # not side by side: the judge decides
def test_two_things_side_by_side_are_a_fact_of_the_row(row, one, other, separate):
    from backend.app.qualify_tq import evidence as E
    assert E.separately_asked(row, one, other) is separate


def test_one_of_two_things_asked_side_by_side_is_partly_shown_whatever_the_gap_question_says(monkeypatch):
    v = two_readings(([1], [1]), quoted="SWIFT")
    v["requirement"] = "Integration with ATM switch and interbank networks."
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx("The ATM switch is live.", {1: "The ATM switch is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == ["possible"] and row["proven_marks"] == 0.0 and row["evidence_verdict"] != "Meets"
    assert "not shown: interbank networks" in " ".join(row["units"][0]["why"])


def service_row(doc_type, kind, said, requirement="Experience in hosting of cloud applications."):
    """One project PQ accepted, and what PQ found about its papers (DECISIONS 10)."""
    v = pq([{**assessed("Hosting", "p1", ["e1"]), "shows": [1]}], [{**ev("e1", "p1"), "document_type": doc_type, "quote": "hosting of the cloud application"}])
    v["requirement"] = requirement
    v["parts"][0]["attributes"] = [{"n": 1, "text": "hosting of cloud applications", "core": True}]
    v["trace"] = {"parts": [{"work_kind": kind, "client_papers": {"p1": said}}]}
    return v


@pytest.mark.parametrize("doc_type, kind, said, status", [
    ("Work Order", "service", {"ok": True, "why": "its service began on 2024-04-01 by the order"}, "proven"),            # 10b: an order plus a start that has passed
    ("Work Order", "service", {"ok": False, "why": "its service follows go-live"}, "possible"),
    ("Work Order", "service", {"ok": True, "why": ""}, "possible"),                                                      # yes without a reason: not told apart
    ("Work Order", "build", {"ok": True, "why": "", "state": "began", "words": "Phase 1 accepted"}, "proven"),           # 10c: an accepted milestone
    ("Work Order", "completed", {"ok": True, "why": "", "state": "began", "words": "Phase 1 accepted"}, "possible"),     # 10d: asked as completed
    ("Work Order", "build", {}, "possible"), ("Work Order", "orders", {}, "proven")])                                    # 10c, 10a: the order alone
def test_rule_ten_what_an_order_proves_follows_from_what_the_row_asks(monkeypatch, doc_type, kind, said, status):
    ask(monkeypatch, service_row(doc_type, kind, said))
    row = M.evaluate_item(paper_ctx("Order for hosting.", {1: None}), SLABS)
    assert [u["status"] for u in row["units"]] == [status]


@pytest.mark.parametrize("state, status", [("contract", "proven"), ("asked", "possible")])
def test_rule_ten_a_paper_that_closes_the_contract_closes_the_work_in_it(monkeypatch, state, status):
    ask(monkeypatch, service_row("Completion Certificate", "completed", {"ok": True, "why": "", "state": state, "words": "work order 12 is completed"}))
    row = M.evaluate_item(paper_ctx("Work order 12 is completed.", {1: None}), SLABS)  # my own reading finds the hosting not named in it
    assert [u["status"] for u in row["units"]] == [status]


def test_rule_eleven_the_tenders_contradictions_reach_technical_rows(monkeypatch, tmp_path):
    import json
    seen = []
    monkeypatch.setattr(M, "evaluate_item", lambda ctx, it: seen.append(ctx.ambiguities) or (_ for _ in ()).throw(ValueError("enough")))
    monkeypatch.setattr(M.C, "id_crosscheck", lambda ctx: None)
    note = {"quote": "turnover of 5 crore", "issue": "The clause on p.5 says 5 crore, but the notice says 7 crore."}
    (tmp_path / "rubric.json").write_text(json.dumps({"tender_meta": {}, "ambiguities": [note, "x"], "tq_criteria": [{"id": "TQ-1", "title": "Turnover", "max_marks": 5}]}))
    M.run(tmp_path / "rubric.json", tmp_path / "out", use_llm=False, offline=True)
    assert seen == [[note]]


def test_a_label_both_readings_see_but_no_quote_names_is_possible_with_its_reason(monkeypatch):
    ask(monkeypatch, two_readings(([1, 2], [1, 2]), quoted="Interbank"))
    row = M.evaluate_item(paper_ctx("The ATM switch is live.", {1: "The ATM switch is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == ["possible"] and row["proven_marks"] == 0.0
    why = " ".join(row["units"][0]["why"])
    assert "both readings see interbank networks, but its own word stands in no quote" in why and "not shown:" not in why


@pytest.mark.parametrize("extra, statuses", [(None, ["possible"]), ("dated 2027-01-01, which is after the bid", []), ("the client is not of the kind asked", [])])
def test_only_maintenance_against_two_readings_is_possible_and_a_hard_fact_still_drops(monkeypatch, extra, statuses):
    v = two_readings(([1, 2], [1, 2]))
    v["parts"][0]["assessments"][0].update(work_type="different", shows=[], missing=[1, 2],
                                           caveats=["its quotes show only supply, hosting or maintenance"] + ([extra] if extra else []))
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx("The ATM switch is live.", {1: "The ATM switch is live"}), SLABS)
    assert [u["status"] for u in row["units"]] == statuses and row["proven_marks"] == 0.0


@pytest.mark.parametrize("words, named", [("development of web based ERP software", False), ("the Financial Inclusion Portal has been developed", True), ("Mobile App and Web Management Portals", True),
                                          ("a WhatsApp chatbot for citizens", True), ("support for the web site and mobile application", False)])
def test_after_a_widening_the_paper_names_a_listed_thing_by_its_noun(words, named):
    assert E.names_a_listed_noun(PORTAL, words) is named


def test_a_fast_models_generosity_does_not_undo_the_cut(monkeypatch):
    v = pq([{**assessed("Stores ERP", "p1", ["e1"]), "shows": [1]}], [ev("e1", "p1")])
    v["requirement"] = "Experience in similar works in India."
    v["parts"][0]["attributes"] = [{"n": 1, "text": PORTAL + " (or similar IT system development)", "core": True}]
    ask(monkeypatch, v)
    row = M.evaluate_item(paper_ctx("We certify the development of web based ERP software.", {1: "development of web based ERP software"}), SLABS)
    assert [u["status"] for u in row["units"]] == ["possible"] and row["evidence_verdict"] == I.PARTIAL
