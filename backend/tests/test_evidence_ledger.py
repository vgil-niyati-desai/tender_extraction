"""Condition-ledger matcher (backend/app/evidence): one test per mechanism, with counter-cases. Offline: a scripted
LLM and in-memory documents."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from backend.app.evidence import company, ledger, pipeline, projects
from backend.app.qualify.context import EvidenceBag


class FakeLLM:
    enabled = True
    judge_model = "judge"
    fast_model = "fast"

    def __init__(self, replies: dict):
        self.replies = replies
        self.calls: list = []
        self.seen: list = []

    def json_call(self, purpose, system, user, **kw):
        self.seen.append((purpose, user))
        r = self.replies.get(purpose)
        return r(user) if callable(r) else r


class Ctx:
    def __init__(self, llm, bid=date(2026, 6, 1)):
        self.llm, self.bid_date = llm, bid


# ------------------------------------------------------------------ ledger

REQ = ("The bidder must be a company registered under the Companies Act, since last 07 years as on 31st March 2026. "
       "The bidder must have GST registration & up-to-date Income Tax Return, PAN Number as on 31st March 2026. "
       "Bidder must submit a notarized affidavit declaring that the project shall not be subcontracted.")


def test_tender_words_must_be_in_the_criterion():
    llm = FakeLLM({"ledger_split": {"conditions": [
        {"kind": "entity", "tender_words": "company registered under the Companies Act", "core": True},
        {"kind": "registration", "tender_words": "GST certificate valid", "core": False}]}})
    out = ledger.split(llm, "PQ-1", "The bidder must be a company registered under the Companies Act.")
    assert [c["tender_words"] for c in out["conditions"]] == ["company registered under the Companies Act"]
    assert out["rejected"][0]["tender_words"] == "GST certificate valid"


def test_completeness_check_lists_skipped_conditions_as_not_checked():
    llm = FakeLLM({"ledger_split": {"conditions": [
        {"kind": "entity", "tender_words": "company registered under the Companies Act", "core": True},
        {"kind": "age", "tender_words": "since last 07 years as on 31st March 2026"}]}})
    out = ledger.split(llm, "PQ-1", REQ)
    st = {c["tender_words"].lower(): c.get("forced_status") for c in out["conditions"]}
    assert st["gst"] == "not_checked" and st["pan"] == "not_checked" and st["income tax return"] == "not_checked"
    assert st["affidavit"] == "declaration"  # a declaration phrase is a declaration, never 'not checked'
    assert "as on 31st march 2026" in out["qualifiers"]  # a reference date is not a condition of its own


def test_completeness_counter_case_everything_covered():
    llm = FakeLLM({"ledger_split": {"conditions": [
        {"kind": "registration", "tender_words": "GST registration"},
        {"kind": "registration", "tender_words": "PAN Number"}]}})
    out = ledger.split(llm, "X", "The bidder must have GST registration and PAN Number.")
    assert all(c["source"] == "llm" for c in out["conditions"]) and not out["uncovered_phrases"]


def test_ellipsis_tender_words_are_verified_fragment_by_fragment():
    llm = FakeLLM({"ledger_split": {"conditions": [
        {"kind": "declaration", "tender_words": "notarized affidavit ... not be subcontracted"}]}})
    out = ledger.split(llm, "X", REQ)
    assert any(c["kind"] == "declaration" and c["source"] == "llm" for c in out["conditions"])
    llm2 = FakeLLM({"ledger_split": {"conditions": [{"kind": "declaration", "tender_words": "subcontracted ... notarized"}]}})
    assert ledger.split(llm2, "X", REQ)["rejected"]  # fragments out of order are not the tender's words


def test_sentences_repeating_the_proof_list_are_not_conditions():
    row = {"requirement": "Minimum eight (8) years of experience in software development. Certificate of "
                          "Incorporation and Memorandum of Association showing software development as an object.",
           "evidence_required": "Certificate of Incorporation and Memorandum of Association showing software "
                                "development as an object; earliest Work Order."}
    assert ledger.condition_text(row) == "Minimum eight (8) years of experience in software development."
    row2 = {"requirement": "Minimum eight (8) years of experience in software development.",
            "evidence_required": "Work orders showing eight years of experience in software development"}
    assert ledger.condition_text(row2) == row2["requirement"]  # counter-case: the condition itself stays


def test_negative_undertakings_are_declarations():
    llm = FakeLLM({"ledger_split": {"conditions": [{"kind": "financial", "tender_words": "Positive net worth"}]}})
    out = ledger.split(llm, "X", "Positive net worth; not under insolvency or liquidation proceedings.")
    assert [c.get("forced_status") for c in out["conditions"] if c["source"] != "llm"] == ["declaration", "declaration"]


def test_document_lists_and_marks_are_not_conditions():
    row = {"requirement": "Turnover of Rs. 50 Crore in the last 3 financial years. Documents to be Submitted: Copy of "
                          "GST registration and PAN."}
    text = ledger.condition_text(row)
    assert "GST" not in text and "turnover" in text.lower()
    tq = {"description": "Experience in workflow-based Government application last five financial years; value ≥ "
                         "250Lakhs each. 1 project: 8; 2 or more projects: 10"}
    t = ledger.condition_text(tq, "TQ")
    assert "project: 8" not in t and "workflow-based Government application" in t


def test_no_subject_means_no_project_conditions():
    llm = FakeLLM({"ledger_split": {"conditions": [
        {"kind": "period", "tender_words": "last 3 financial years", "applies_to": "project"},
        {"kind": "financial", "tender_words": "Net Worth", "core": True}]}})
    out = ledger.split(llm, "X", "Net Worth positive in the last 3 financial years.")
    assert all(c["applies_to"] == "company" for c in out["conditions"])


# ------------------------------------------------------------------ verdict rule

def _c(status, kind="other", core=False, applies="company"):
    return {"status": status, "kind": kind, "core": core, "applies_to": applies, "evidence_ids": ["E1"]}


def test_meets_only_when_every_condition_is_proven():
    assert pipeline.verdict([_c("proven", core=True), _c("proven")])[0] == "Meets"
    assert pipeline.verdict([_c("proven", core=True), _c("not_checked")])[0] == "Partially Meets"
    assert pipeline.verdict([_c("proven", core=True), _c("declaration")])[0] == "Meets"
    assert pipeline.verdict([_c("not_proven", core=True), _c("proven")])[0] == "Unable to Verify"
    assert pipeline.verdict([_c("close", "subject", True), _c("proven")])[0] == "Partially Meets"  # close caps
    assert pipeline.verdict([_c("contradicted"), _c("proven", core=True)])[0] == "Does Not Meet"
    assert pipeline.verdict([_c("declaration")]) == ("Unable to Verify", "declaration")


def test_certificate_with_unproven_scope_is_unable_to_verify():
    assert pipeline.verdict([_c("proven", "certificate", True), _c("not_proven", "scope")])[0] == "Unable to Verify"
    assert pipeline.verdict([_c("proven", "certificate", True), _c("not_proven", "other")])[0] == "Partially Meets"


# ------------------------------------------------------------------ code checks on project conditions

def _bag_with(quote):
    bag = EvidenceBag("X")
    meta = {"_id": "d1", "file_name": "f.pdf", "document_type": "Work Order"}
    eid = bag.add_quote(meta, {1: quote}, quote, fact="", supports="C1", extracted_by="llm", page=1)
    return bag, eid


def _check(kind, words, quote, **res):
    bag, eid = _bag_with(quote)
    conds = [{"id": "C1", "kind": kind, "tender_words": words}]
    out = {"conditions": {"C1": {"status": "proven", "evidence_ids": [eid], **res}}}
    projects._code_checks(Ctx(FakeLLM({})), words, conds, out, bag)
    return out["conditions"]["C1"]


def test_amount_must_be_the_contract_value():
    q = "Performance bank guarantee of Rs. 54,70,000 shall be furnished"
    assert _check("value", "value not less than Rs. 50 Lakh", q, amount_kind="bank_guarantee")["status"] == "not_proven"
    q2 = "The Contract price is Rs. 3,53,00,000/- exclusive of GST"
    assert _check("value", "value not less than Rs. 2 Crore", q2, amount_kind="contract_value")["status"] == "proven"
    assert _check("value", "value not less than Rs. 5 Crore", q2, amount_kind="contract_value")["status"] == "not_proven"


def test_tax_inclusive_total_is_not_proof_of_the_minimum():
    q = "Grand Total including GST Rs. 5,47,00,013/-"
    r = _check("value", "value of at least Rs. 5 Crore", q, amount_kind="contract_value_with_tax")
    assert r["status"] == "not_proven" and r.get("possible")


def test_award_is_not_completion_and_window_is_checked():
    assert _check("completion", "completed", "Work order is hereby issued", completed=False)["status"] == "not_proven"
    q = "Completion certificate dated 21.09.2023 for the work"
    assert _check("period", "in the last five years", q, date="21.09.2023")["status"] == "proven"
    q2 = "Completion certificate dated 21.09.2015 for the work"
    assert _check("period", "in the last five years", q2, date="21.09.2015")["status"] == "not_proven"


def test_printed_dates_are_read():
    assert projects._date("21 Sep 2023") == date(2023, 9, 21)
    assert projects._date("September 21, 2023") == date(2023, 9, 21)
    assert projects._date("21/09/23") == date(2023, 9, 21)
    assert projects._date("no date") is None


# ------------------------------------------------------------------ company judge, refutation

def _company_bag():
    bag = EvidenceBag("X")
    meta = {"_id": "d1", "file_name": "epf.pdf", "document_type": "EPF Return"}
    eid = bag.add_quote(meta, {1: "Total members 103 in the return for March 2026"},
                        "Total members 103 in the return for March 2026", fact="", supports="", extracted_by="pattern",
                        page=1)
    return bag, eid


def test_staff_shortfall_is_never_contradicted_and_uncited_proof_fails():
    bag, eid = _company_bag()
    llm = FakeLLM({"judge_company": {"conditions": [
        {"id": "C1", "status": "contradicted", "evidence_ids": [eid], "reason": "103 < 300"},
        {"id": "C2", "status": "proven", "evidence_ids": ["X/E99"], "reason": "made up"}]},
        "refute_company": {"claims": []}})
    conds = [{"id": "C1", "kind": "staff", "tender_words": "300 employees", "must_show": ""},
             {"id": "C2", "kind": "registration", "tender_words": "EPF registration", "must_show": ""}]
    out = company.judge(Ctx(llm), {"id": "X"}, "t", conds, bag, [])
    # a payroll shortfall is Partially Meets ('close'), never Does Not Meet; an uncited proof is not proof
    assert out["C1"]["status"] == "close" and out["C2"]["status"] == "not_proven"


def _refute_case(objection_quote, valid):
    bag, eid = _company_bag()
    llm = FakeLLM({"judge_company": {"conditions": [{"id": "C1", "status": "proven", "evidence_ids": [eid]}]},
                   "refute_company": {"claims": [{"id": "C1", "broken": True, "reason": "wrong period",
                                                  "quote": objection_quote}]},
                   "adjudicate": {"items": [{"id": "C1", "valid": valid, "why": "x"}]}})
    conds = [{"id": "C1", "kind": "staff", "tender_words": "EPF return for March 2026", "must_show": ""}]
    return company.judge(Ctx(llm), {"id": "X"}, "t", conds, bag, [])["C1"], llm


def test_refutation_needs_a_verified_quote_and_is_settled():
    r, llm = _refute_case("this text is not anywhere", True)
    assert r["status"] == "proven" and "without a verified quote" in r["review"]
    assert not any(p == "adjudicate" for p, _ in llm.seen)
    r, _ = _refute_case("Total members 103", True)
    assert r["status"] == "not_proven" and r["refuted"]
    r, _ = _refute_case("Total members 103", False)
    assert r["status"] == "proven" and "judged invalid" in r["review"]


# ------------------------------------------------------------------ project aggregation

def _proj(title, statuses, client_type="govt"):
    return {"title": title, "project_id": title, "client_type": client_type,
            "conditions": {k: {"status": v, "evidence_ids": [f"{title}-{k}"]} for k, v in statuses.items()}}


def test_count_and_government_exclusion():
    conds = [{"id": "C1", "kind": "subject", "tender_words": "software"}, {"id": "C2", "kind": "value", "tender_words": "v"}]
    judged = [_proj("A", {"C1": "proven", "C2": "proven"}), _proj("B", {"C1": "proven", "C2": "not_proven"})]
    res, summ = pipeline.aggregate_projects(Ctx(FakeLLM({})), {"requirement": ""}, "", conds, judged, 2, "PQ")
    assert summ["count_short"] == "1 of 2 projects proven" and res["C2"]["status"] == "proven"
    res, summ = pipeline.aggregate_projects(Ctx(FakeLLM({})), {"requirement": ""}, "", conds, judged, 1, "PQ")
    assert res["C1"]["status"] == "proven" and res["C1"]["evidence_ids"] == ["A-C1"]
    excl = {"requirement": "projects for clients other than Govt. sector"}
    res, summ = pipeline.aggregate_projects(Ctx(FakeLLM({})), excl, "", conds, judged, 1, "PQ")
    assert summ["excluded"] and res["C1"]["status"] != "proven" or not summ["qualifying"]


def test_package_reads_pms_only_through_get():
    src = "".join(p.read_text(encoding="utf-8") for p in Path(pipeline.__file__).parent.glob("*.py"))
    assert ".post(" not in src and ".put(" not in src and "httpx" not in src
