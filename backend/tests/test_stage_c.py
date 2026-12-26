"""Stage C: schema v2 (C1), no gap-filling prompts (C6), and the later phases. Mocked / offline only."""
from __future__ import annotations

from backend.app.rubric.extract import SECTION_INSTRUCTIONS, SECTION_KEYS
from backend.app.rubric.normalise import normalise
from backend.app.rubric.prompt import SCHEMA_HINT
from test_rubric_validate import _rubric, _run


def test_c1_schema_v2_is_in_the_prompt_and_details_owns_contract_terms():
    for field in ('"stage"', '"category"', '"applies_to_bidder_type"', '"alternatives"', '"formula"', '"personnel"',
                  '"equipment"', '"certifications"', '"lots"', '"envelopes"', '"price_preferences"', '"jv_rules"',
                  '"contract_terms"', '"bid_security"', '"qualitative"'):
        assert field in SCHEMA_HINT, field
    assert "contract_terms" in SECTION_KEYS["details"] and "contract_terms" in SECTION_INSTRUCTIONS["details"]
    assert "only the values of this tender's package" in SECTION_INSTRUCTIONS["details"]


def test_c1_normalise_gives_v2_fields_one_form():
    r = normalise({"pq_criteria": [{"id": "PQ-1", "applies_to_bidder_type": "manufacturer / importer",
                                    "personnel": {"role": "Engineer"}, "Stage": None, "status": "Not Applicable"},
                                   {"id": "PQ-2", "stage": "Post-Award"}],
                   "contract_terms": "none"})
    a, b = r["pq_criteria"]
    assert a["stage"] == "bid" and a["status"] == "not_applicable"
    assert a["applies_to_bidder_type"] == ["manufacturer", "importer"] and a["personnel"] == [{"role": "Engineer"}]
    assert b["stage"] == "post_award" and b["status"] == "active" and r["contract_terms"] == {}


def test_c1_threshold_alternatives_are_checked_against_the_source():
    r = _rubric()
    r["pq_criteria"][0]["numeric_rule"]["alternatives"] = [{"count": 3, "pct_of_estimate": 40, "unit": "%"}]
    r, v = _run(r)
    assert any("alternative 1 pct_of_estimate = 40 not found" in w["message"] for w in v["warnings"])


def test_c6_no_prompt_asks_the_model_to_fill_a_gap():
    import backend.app.rubric.extract as ex
    import backend.app.rubric.pipeline as pl

    src = open(ex.__file__).read() + open(pl.__file__).read()
    assert "rubric_targeted_retry" not in src and "rubric_validation_retry" not in src and "repair(" not in src


# C2 / C3 ------------------------------------------------------------------------------------------------------------

import json  # noqa: E402
import re  # noqa: E402

from backend.app.rubric.harvest import candidates, file_roles, harvest, merge_rows, segment  # noqa: E402
from rubric_helpers import Recorder, completion, make_settings  # noqa: E402

ITB = ("1.3 Eligible Bidders\n1.3.1 A Bidder shall be a registered contractor of Kerala PWD with valid registration.\n"
       "1.3.2 The bidders shall have valid GST registration.\n3.5 Bid Validity\n3.5.1 Bids shall remain valid for 60 days.\n"
       "5.1 Bid Opening\n5.1.1 Bids shall be opened on the specified date by the tender inviting authority.\n"
       "7.1 The successful Bidder shall furnish a performance guarantee of 5% within 15 days of award.\n")


def _pages():
    return [{"file": "sbd.pdf", "page": 8, "text": ITB, "typed": ITB, "method": "digital"}]


def test_c3_segmentation_and_prefilter():
    cl = segment(_pages())
    assert [c.id for c in cl] == ["1.3", "1.3.1", "1.3.2", "3.5", "3.5.1", "5.1", "5.1.1", "7.1"]
    assert cl[1].heading == "Eligible Bidders" and cl[1].pages == [8]
    ids = [c.id for c in candidates(cl)]
    assert "1.3.1" in ids and "1.3.2" in ids and "3.5" not in ids  # a bare heading is not a requirement


def test_c3_harvest_classifies_then_structures_only_the_given_clauses():
    def script(body, i):
        user = body["messages"][1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            stages = {"1.3.1": "bid", "1.3.2": "bid", "3.5.1": "submission", "5.1.1": "none", "7.1": "post_award"}
            listed = re.findall(r"(?m)^C(\d+): (?:\([^)]*\) )?([\d.]*\d)", user)  # answers name clauses by position
            return completion(json.dumps({"clauses": [{"n": int(n), "stage": stages[cid]} for n, cid in listed
                                                      if cid in stages]}))
        assert "[1.3.1 | sbd.pdf p.8 | stage: bid]" in user and "7.1" not in user.split("CLAUSES:")[1]
        return completion(json.dumps({"pq_criteria": [
            {"rfp_sl_no": "1.3.1", "title": "Registered contractor", "stage": "bid", "category": "registration_class",
             "requirement": "A Bidder shall be a registered contractor of Kerala PWD with valid registration."},
            {"rfp_sl_no": "1.3.2", "title": "GST", "stage": "bid", "category": "tax_registration",
             "requirement": "The bidders shall have valid GST registration."},
            {"rfp_sl_no": "3.5.1", "title": "Bid validity 60 days", "stage": "submission",
             "requirement": "Bids shall remain valid for 60 days."}]}))

    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        h = harvest(_pages(), gw, cfg)
    assert h.by_stage == {"bid": 2, "submission": 1, "none": 1, "post_award": 1}
    assert [r["rfp_sl_no"] for r in h.rows] == ["1.3.1", "1.3.2", "3.5.1"] and all(r["harvested"] for r in h.rows)
    # each row carries the verbatim clause it was read from
    assert all(r["clause_text"] and r["clause_text"] in ITB for r in h.rows)
    assert h.rows[1]["clause_text"].startswith("1.3.2") and h.rows[0]["rfp_page"] == "p.8"
    assert h.calls == 2


def test_c3_merge_keeps_table_rows_and_adds_only_new_requirements():
    table = [{"id": "PQ-1", "rfp_sl_no": "2", "requirement": "The bidders shall have valid GST registration and PAN.",
              "rfp_page": "p.8"}]
    harvested = [{"rfp_sl_no": "1.3.2", "requirement": "The bidders shall have valid GST registration.",
                  "category": "tax_registration", "rfp_page": "p.8"},
                 {"rfp_sl_no": "1.3.1", "requirement": "A Bidder shall be a registered contractor of Kerala PWD.",
                  "rfp_page": "p.8", "stage": "bid"}]
    rows, dup = merge_rows(table, harvested)
    assert dup == 1 and len(rows) == 2 and rows[0]["category"] == "tax_registration"
    assert rows[1]["id"] == "PQ-H2" and rows[1]["rfp_sl_no"] == "1.3.1"


def test_c2_file_roles_from_one_question():
    rec = Recorder([completion(json.dumps({"files": [{"name": "corr.pdf", "role": "amendment"},
                                                     {"name": "nit.html", "role": "notice"},
                                                     {"name": "x.pdf", "role": "something-else"}]}))])
    cfg = make_settings()
    files = [(n, [{"text": "text of " + n}]) for n in ("corr.pdf", "nit.html", "x.pdf")]
    with rec.gateway(cfg) as gw:
        roles = file_roles(files, ["rfp.pdf"], gw, cfg)
    assert roles == {"corr.pdf": "amendment", "nit.html": "notice"} and len(rec.requests) == 1


# ---- C4: pre-bid reply / corrigendum tables row by row ----

def test_c4_table_rows_from_ocr_html():
    from backend.app.rubric.qa import table_rows

    page = {"page": 3, "text": "<table><tr><th>Clause</th><th>Query</th><th>Reply</th></tr>"
                               "<tr><td>5.2</td><td>Reduce turnover</td><td>No change</td></tr>"
                               "<tr><td></td><td>only one cell</td><td></td></tr></table>"}
    rows = table_rows([page])
    assert [r["cells"] for r in rows] == [["Clause", "Query", "Reply"], ["5.2", "Reduce turnover", "No change"]]
    assert rows[0]["page"] == 3


def test_c4_only_amendment_rows_become_changes():
    from types import SimpleNamespace

    from backend.app.rubric.qa import classify_rows

    sent = []

    class GW:
        def chat(self, **kw):
            sent.append(kw)
            return SimpleNamespace(finish_reason="stop", content=json.dumps({"rows": [
                {"n": 1, "class": "no_change"},
                {"n": 2, "class": "clarification"},
                {"n": 3, "class": "amendment", "clause_ref": "5.3", "before": "Rs 10 crore", "after": "Rs 8 crore",
                 "impact": "eligibility"}]}))

    rows = [{"page": 1, "cells": ["Clause", "Query", "Reply"]}] + [
        {"page": 2, "cells": [f"5.{i}", "q", "r"]} for i in (1, 2, 3)]
    res = classify_rows("Prebid.pdf", rows, GW(), None)
    assert res.calls == 1 and res.rows == 4
    assert res.by_class == {"no_change": 1, "clarification": 1, "amendment": 1}
    assert res.changes == [{"source_file": "Prebid.pdf", "clause_ref": "5.3", "before": "Rs 10 crore",
                            "after": "Rs 8 crore", "impact": "eligibility", "page": "p.2", "extracted_by": "qa_rows"}]
    assert "HEADER: Clause | Query | Reply" in sent[0]["messages"][1]["content"]


def test_c4_apply_changes_only_to_one_named_row():
    from backend.app.rubric.amend import apply_changes

    long_after = "The bidder shall have an average annual turnover of Rs 8 crore in the last three financial years."
    rubric = {"pq_criteria": [{"rfp_sl_no": "5.3", "requirement": "Turnover Rs 10 crore"},
                              {"rfp_sl_no": "5.4", "requirement": "Experience"},
                              {"rfp_sl_no": "6.1", "requirement": "A"}, {"rfp_sl_no": "6.1", "requirement": "B"}],
              "corrigenda_changes": [
                  {"clause_ref": "Clause 5.3", "after": long_after, "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "5.4", "after": "5 years", "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "6.1", "after": long_after, "impact": "eligibility", "source_file": "C1.pdf"},
                  {"clause_ref": "5.4", "after": long_after, "impact": "date", "source_file": "C1.pdf"}]}
    assert apply_changes(rubric) == 2
    r53, r54, a, b = rubric["pq_criteria"]
    assert r53["requirement"] == long_after and r53["requirement_before"] == "Turnover Rs 10 crore"
    assert r53["amended_by"] == "C1.pdf"
    assert r54["requirement"] == "Experience. [Amended by C1.pdf: 5 years]" and r54["amendment_text"] == "5 years"  # the judged text has it
    assert r54["needs_review"] and r54["requirement_before"] == "Experience"
    assert "amendment_text" not in a and "amendment_text" not in b  # ambiguous target: left alone


# ---- C5: cross-model second opinion ----

def _c5_rubric():
    return {
        "pq_criteria": [
            {"id": "PQ1", "rfp_sl_no": "4.1", "requirement": "Average annual turnover Rs 10 crore", "stage": "bid",
             "status": "active", "clause_text": "4.1 Average annual turnover of Rs 12 crore in the last 3 years.",
             "confidence": {"status": "verified", "reasons": []}},
            {"id": "PQ2", "rfp_sl_no": "4.2", "requirement": "Valid GST registration", "stage": "bid", "status": "active",
             "clause_text": "4.2 The bidder shall have valid GST registration.",
             "confidence": {"status": "verified", "reasons": []}},
            {"id": "PQ3", "rfp_sl_no": "9.1", "requirement": "Performance security 5%", "stage": "post_award",
             "status": "active", "clause_text": "9.1 Performance security of 5%.",
             "confidence": {"status": "verified", "reasons": []}},
        ],
        "tq_criteria": [], "corrigenda_changes": [],
        "tender_meta": {"emd_amount": "Rs 2,00,000"}, "evaluation_method": {},
        "field_confidence": {"emd_amount": {"status": "verified", "reasons": []}},
    }


def test_c5_second_model_checks_bid_rows_and_meta_against_their_evidence():
    from types import SimpleNamespace

    from backend.app.rubric.second import second_opinion
    from backend.app.rubric.validate import Sources
    from backend.app.settings import SECOND_MODEL

    sent = []

    class GW:
        def chat(self, **kw):
            sent.append(kw)
            return SimpleNamespace(finish_reason="stop", content=json.dumps({"items": [
                {"n": 1, "evidence_value": "Rs 12 crore turnover", "verdict": "disagree"},
                {"n": 2, "evidence_value": "valid GST", "verdict": "agree"},
                {"n": 3, "evidence_value": "Rs 2 lakh", "verdict": "agree"}]}))

    pages = [{"file": "RFP.pdf", "page": 2, "text": "Earnest Money Deposit (EMD): Rs 2,00,000 by bank guarantee."}]
    op = second_opinion(_c5_rubric(), Sources(pages, []), GW(), None)
    assert sent[0]["model"] == SECOND_MODEL == "qwen3.8-27b" and sent[0]["purpose"] == "rubric_second_opinion"
    prompt = sent[0]["messages"][1]["content"]
    assert "Rs 12 crore" in prompt and "EMD" in prompt and "Performance security" not in prompt  # stage=bid only
    assert op.items == 3 and op.calls == 1
    assert op.opinions["pq:PQ1"]["verdict"] == "disagree" and op.opinions["meta:emd_amount"]["verdict"] == "agree"


def test_c5_disagreement_goes_to_review_with_both_values_and_is_replayed():
    from backend.app.rubric.confidence import apply_opinions, summarise

    r = _c5_rubric()
    summarise(r, [])
    r["second_opinion"] = {
        "pq:PQ1": {"model": "qwen3.8-27b", "verdict": "disagree", "value": "Rs 12 crore", "extracted": "Rs 10 crore"},
        "pq:PQ2": {"model": "qwen3.8-27b", "verdict": "agree", "value": "valid GST", "extracted": "GST"},
        "meta:emd_amount": {"model": "qwen3.8-27b", "verdict": "unclear", "value": "", "extracted": "Rs 2,00,000"}}
    tally = apply_opinions(r)
    assert tally == {"disagree": 1, "agree": 1, "unclear": 1}
    pq1, pq2, _ = r["pq_criteria"]
    assert pq1["confidence"]["status"] == "review" and pq1["confidence"]["reasons"] == ["models_disagree"]
    assert pq1["confidence"]["second_value"] == "Rs 12 crore"
    assert pq2["confidence"]["status"] == "verified" and pq2["confidence"]["second_verdict"] == "agree"
    s = r["confidence_summary"]
    assert s["eligibility"] == {"verified": 2, "review": 1}
    [item] = s["review_items"]
    assert item["item"] == "PQ1" and item["values"] == {"extracted": "Rs 10 crore", "qwen3.8-27b": "Rs 12 crore"}
    assert apply_opinions(r) == tally and len(r["confidence_summary"]["review_items"]) == 1  # replay is stable


def test_c5_an_unavailable_second_model_stops_after_one_call():
    from backend.app.rubric.gateway import GatewayError
    from backend.app.rubric.second import BATCH, second_opinion
    from backend.app.rubric.validate import Sources

    calls = []

    class GW:
        def chat(self, **kw):
            calls.append(kw)
            raise GatewayError("LLMTHING_MODEL_UNAVAILABLE", "cannot run")

    r = _c5_rubric()
    r["pq_criteria"] = [dict(r["pq_criteria"][0], id=f"PQ{i}") for i in range(BATCH * 3)]
    op = second_opinion(r, Sources([], []), GW(), None)
    assert len(calls) == 1 and op.calls == 1 and op.error == "LLMTHING_MODEL_UNAVAILABLE" and op.opinions == {}


def test_c1_numeric_rule_years_count_becomes_period_years():
    r = normalise({"pq_criteria": [
        {"id": "PQ-1", "numeric_rule": {"min_value": 10, "years": 3, "alternatives": [{"count": 3}, "x"]}},
        {"id": "PQ-2", "numeric_rule": {"years": "2022-23, 2023-24 and 2024-25"}},
        {"id": "PQ-3", "numeric_rule": {"years": 5, "period_years": 7}}]})
    a, b, c = (x["numeric_rule"] for x in r["pq_criteria"])
    assert a["years"] == [] and a["period_years"] == 3 and a["alternatives"] == [{"count": 3}]
    assert b["years"] == ["2022-23", "2023-24", "2024-25"]
    assert c["years"] == [] and c["period_years"] == 7


def test_c3_new_harvested_bid_rows_are_rechecked_and_restatements_merge_by_category():
    from backend.app.rubric.harvest import verify_new_rows

    table = [{"id": "PQ-1", "rfp_sl_no": "3.1", "category": "turnover",
              "requirement": "The bidder must have average annual turnover of Rs 20 crore over three years"},
             {"id": "PQ-2", "rfp_sl_no": "3.2", "category": "personnel", "requirement": "Key staff on payroll"}]
    harvested = [
        {"rfp_sl_no": "6.2", "category": "turnover", "requirement": "Audited balance sheets of the last three years"},
        {"rfp_sl_no": "6.3", "category": "turnover", "requirement": "Turnover of Rs 50 crore in the last year"},
        {"rfp_sl_no": "3.3", "category": "personnel", "requirement": "A team of nine resource persons at site"},
        {"rfp_sl_no": "21.1", "category": "other", "stage": "bid", "requirement": "The SI shall keep all components supported"},
        {"rfp_sl_no": "4", "category": "jv_consortium", "stage": "bid", "requirement": "Partners sign the agreement format"}]
    for h in harvested:
        h.setdefault("stage", "bid")
        h["harvested"] = True
    rows, dup = merge_rows(table, harvested)
    assert dup == 1  # balance sheets restate the turnover row; Rs 50 crore is a new value; 3.3 is a missed table row
    assert [r["rfp_sl_no"] for r in rows] == ["3.1", "3.2", "6.3", "3.3", "21.1", "4"]

    def script(body, i):
        text = body["messages"][1]["content"]
        assert text.count("[clause ") == 1  # one question per row: its stage does not depend on its neighbours
        stage = "post_award" if "[clause 21.1" in text else "none" if "[clause 4]" in text else "bid"
        return completion(json.dumps({"rows": [{"n": 1, "stage": stage}]}))

    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        out, tally = verify_new_rows(rows, gw, cfg)
    changed = tally.pop("changed")
    assert tally == {"bid": 2, "post_award": 1, "none": 1}
    assert [(c["rfp_sl_no"], c["to"]) for c in changed] == [("21.1", "post_award"), ("4", "none")]
    from backend.app.rubric.harvest import MERGE_NOTES
    merge_rows(table, harvested)
    assert [(n["rfp_sl_no"], n["into"], n["by_category"]) for n in MERGE_NOTES.get()] == [("6.2", "3.1", True)]
    assert [(r["rfp_sl_no"], r.get("stage")) for r in out if r.get("harvested")] == [
        ("6.3", "bid"), ("3.3", "bid"), ("21.1", "post_award"), ("4", "submission")]
    assert [r["rfp_sl_no"] for r in out if r.get("stage_check") == "none"] == ["4"]  # 'none' never makes a text disappear


def test_c5_code_reconciles_a_disagreement_by_meaning():
    from backend.app.rubric.second import reconcile

    assert reconcile("disagree", "180 days", "6 months") == "agree"
    assert reconcile("disagree", "clause 3: Turnover of Rs 25 lakh. Accounts audited.", "Turnover of Rs 25 lakh") == "agree"
    assert reconcile("disagree", "clause 3: The bidder shall be registered with GST and PAN. Copies attached.",
                     "The bidder shall be registered with GST and PAN") == "unclear"
    assert reconcile("disagree", "clause 4.1: Average annual turnover Rs 10 crore", "Rs 12 crore") == "disagree"
    assert reconcile("disagree", "11.12.2026 5:00 PM", "28.10.2026 till 5:00 PM") == "disagree"
    assert reconcile("agree", "x", "y") == "agree"


def test_c3_parts_of_one_clause_become_one_row():
    from backend.app.rubric.harvest import _combine_parts

    clause = "2.1.14 A non-performer is not eligible: (a) insolvency admitted; (b) expelled or terminated; (c) barred."
    rows = [{"title": "Insolvency", "requirement": "No insolvency admitted.", "category": "blacklisting_debarment",
             "clause_text": clause},
            {"title": "Expulsion", "requirement": "Not expelled or terminated.", "category": "blacklisting_debarment",
             "clause_text": clause},
            {"title": "JV", "requirement": "JV not allowed.", "category": "jv_consortium", "clause_text": clause},
            {"title": "Other", "requirement": "Something else.", "category": "blacklisting_debarment",
             "clause_text": "another clause"}]
    out = _combine_parts(rows)
    assert [r["title"] for r in out] == ["Insolvency", "JV", "Other"]
    assert out[0]["requirement"] == "No insolvency admitted. Not expelled or terminated."
    assert [p["title"] for p in out[0]["parts"]] == ["Insolvency", "Expulsion"]


def test_c3_a_row_from_a_long_clause_carries_the_whole_clause():
    long_text = "2.1 Eligible bidders. The Bidder shall have valid registration. " + "Filler words here. " * 250 + \
        "The Bidder shall have a net worth of Rs 10 crore."
    pages = [{"file": "rfp.pdf", "page": 3, "text": long_text, "typed": long_text, "method": "digital"}]
    assert len([c for c in segment(pages) if c.id.startswith("2.1")]) == 2  # split into pieces

    def script(body, i):
        user = body["messages"][1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            listed = re.findall(r"(?m)^C(\d+): (?:\([^)]*\) )?([\d.]*\d)", user)
            return completion(json.dumps({"clauses": [{"n": int(n), "stage": "bid"} for n, _ in listed]}))
        return completion(json.dumps({"pq_criteria": [
            {"rfp_sl_no": "2.1 (cont. 2)", "category": "net_worth", "stage": "bid",
             "requirement": "The Bidder shall have a net worth of Rs 10 crore."}]}))

    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        h = harvest(pages, gw, cfg)
    ct = h.rows[0]["clause_text"]
    assert ct.startswith("2.1 Eligible bidders") and ct.rstrip().endswith("Rs 10 crore.")


def test_c5_agreement_clears_only_the_calibrated_reasons():
    from backend.app.rubric.confidence import apply_opinions, summarise

    r = _c5_rubric()
    r["pq_criteria"][0]["confidence"] = {"status": "review", "reasons": ["number_not_in_clause"]}
    r["pq_criteria"][1]["confidence"] = {"status": "review", "reasons": ["no_exact_span"]}
    summarise(r, [{"section": "eligibility", "item": "PQ1", "reasons": ["number_not_in_clause"], "page": None},
                  {"section": "eligibility", "item": "PQ2", "reasons": ["no_exact_span"], "page": None}])
    agree = {"model": "qwen3.8-27b", "verdict": "agree", "value": "v", "extracted": "v"}
    r["second_opinion"] = {"pq:PQ1": agree, "pq:PQ2": agree}
    apply_opinions(r)
    assert r["pq_criteria"][0]["confidence"]["status"] == "verified"
    assert r["pq_criteria"][1]["confidence"]["reasons"] == ["no_exact_span"]
    assert [i["item"] for i in r["confidence_summary"]["review_items"]] == ["PQ2"]


def test_marks_conflict_is_reread_once_and_kept_only_when_consistent():
    from types import SimpleNamespace

    from backend.app.rubric.repair import recheck_marks

    raw = {"tender_meta": {}, "evaluation_method": {"total_technical_marks": 100},
           "tq_criteria": [{"id": "TQ-1", "rfp_sl_no": "1", "max_marks": 60}, {"id": "TQ-2", "rfp_sl_no": "2", "max_marks": 45}],
           "pq_criteria": []}
    ctx = SimpleNamespace(mode="full_text", user="RFP TEXT", full_user="RFP TEXT", images=[])

    class S:
        remaining = 3
        cfg = SimpleNamespace(rubric_retry_max_tokens=12000)

        def __init__(self, answer):
            self.answer, self.users = answer, []

        def call(self, purpose, section, think, max_tokens, user, images):
            self.users.append((purpose, section, user))
            return self.answer

    good = S({"tq_criteria": [{"id": "TQ-1", "rfp_sl_no": "1", "max_marks": 60}, {"id": "TQ-2", "rfp_sl_no": "2", "max_marks": 40}]})
    fixed, entry = recheck_marks(good, raw, ctx, "technical rows add up to 105 but the tender's total is 100")
    assert entry["outcome"] == "accepted" and [r["max_marks"] for r in fixed["tq_criteria"]] == [60, 40]
    assert good.users[0][:2] == ("rubric_marks_recheck", "tq") and "CONFLICT (not a gap)" in good.users[0][2]
    still = S({"tq_criteria": [{"id": "TQ-1", "rfp_sl_no": "1", "max_marks": 70}, {"id": "TQ-2", "rfp_sl_no": "2", "max_marks": 45}]})
    fixed, entry = recheck_marks(still, raw, ctx, "technical rows add up to 105 but the tender's total is 100")
    assert fixed is None and entry["outcome"].startswith("rejected: still in conflict")


def test_c3_one_requirement_restated_across_clauses_becomes_one_row():
    from backend.app.rubric.harvest import combine_topics

    rows = [{"id": "PQ-1", "rfp_sl_no": "3.1", "category": "bid_security", "stage": "bid", "requirement": "EMD Rs 1 lakh"},
            {"id": "PQ-H2", "harvested": True, "rfp_sl_no": "6.6", "category": "bid_security", "stage": "bid",
             "title": "Bid security form", "requirement": "Bank guarantee or DD"},
            {"id": "PQ-H3", "harvested": True, "rfp_sl_no": "6.7", "category": "bid_security", "stage": "bid",
             "title": "Exemption", "requirement": "MSEs are exempt"},
            {"id": "PQ-H4", "harvested": True, "rfp_sl_no": "2.2", "category": "experience_similar_works", "stage": "bid",
             "requirement": "Two similar works"},
            {"id": "PQ-H5", "harvested": True, "rfp_sl_no": "2.3", "category": "experience_similar_works", "stage": "bid",
             "requirement": "One work of 80%"},
            {"id": "PQ-H6", "harvested": True, "rfp_sl_no": "9.1", "category": "bid_security", "stage": "submission",
             "requirement": "Upload the EMD receipt"}]
    out, n = combine_topics(rows)
    assert n == 1 and [r["id"] for r in out] == ["PQ-1", "PQ-H2", "PQ-H4", "PQ-H5", "PQ-H6"]
    assert [p["rfp_sl_no"] for p in out[1]["parts"]] == ["6.6", "6.7"]  # table rows and other categories untouched


def test_report_builds_when_a_row_is_longer_than_a_page(tmp_path):
    from backend.app.rubric.report import write_rubric_report

    r = _rubric()
    r = normalise(r)
    r["pq_criteria"][0]["requirement"] = "The bidder shall comply with every condition stated here. " * 400
    r["pq_criteria"][0]["clause_text"] = "x " * 9000
    out = tmp_path / "report.pdf"
    write_rubric_report(out, r, {}, True)
    assert out.stat().st_size > 1000


def test_c5_second_opinion_is_off_by_default(monkeypatch):
    from backend.app.settings import Settings

    monkeypatch.delenv("RUBRIC_SECOND_OPINION", raising=False)
    assert Settings.from_env().rubric_second_opinion is False
    monkeypatch.setenv("RUBRIC_SECOND_OPINION", "1")
    assert Settings.from_env().rubric_second_opinion is True


def test_rc2_sub_clauses_are_segmented_with_their_own_text():
    text = ("2.2.1 For determining the eligibility of Bidder the following shall apply:\n"
            "(a) The Bidder may be a single entity or a group of entities.\n"
            "(b) A Bidder shall not have a conflict of interest that affects the bidding.\n"
            "(i) common controlling shareholders;\n(ii) the same legal representative;\n"
            "the conditions in clause\n2.1.11 above.\n"
            "(c) Bidders from a country sharing a land border must be registered.\n"
            "Annexure - I\nFINANCIAL REQUIREMENT\nA.\nThe bidder should have completed either of the below:\n"
            "a) three similar works of 20% each; or\nb) two similar works of 30% each; or\nc) one similar work of 50%.\n"
            "B.\nThe bidder shall have an average turnover of 50% of the cost.\n")
    cl = segment([{"file": "rfp.pdf", "page": 7, "text": text}])
    ids = [c.id for c in cl]
    assert ids == ["2.2.1", "2.2.1(a)", "2.2.1(b)", "2.2.1(c)", "Annexure-I", "Annexure-I(A)", "Annexure-I(B)"]
    b = cl[2]
    assert "(ii) the same legal representative" in b.text and "2.1.11 above." in b.text  # romans and wrapped refs stay
    assert b.heading.startswith("2.2.1 For determining")  # the parent's lead-in gives the context
    assert "c) one similar work of 50%" in cl[5].text  # alternatives of one requirement stay together


def test_rc2_thresholds_as_a_share_of_the_estimate_are_computed_in_code():
    from backend.app.rubric.derive import derive_thresholds

    r = {"tender_meta": {"estimated_value": "904.70 Lacs",
                         "lots": []},
         "pq_criteria": [
             {"requirement": "three similar works each of 20% of the estimated cost; or one of 50% of the estimated cost"},
             {"requirement": "Bid capacity of 2.5 times the estimated cost"},
             {"requirement": "Turnover of Rs 5 crore; 25% equity of the lead member; see clause 5 of the estimate"},
             {"requirement": "40% of PAC", "status": "deleted"}]}
    assert derive_thresholds(r) == 2
    a, b, c, d = r["pq_criteria"]
    assert [(x["formula"], x["value_inr"], x["value_lakh"], x["derived"]) for x in a["derived_values"]] == [
        ("20% of Rs 90,470,000", 18094000, 180.94, True), ("50% of Rs 90,470,000", 45235000, 452.35, True)]
    assert b["derived_values"][0]["value_crore"] == 22.6175 and "derived_values" not in c and "derived_values" not in d
    assert a["requirement"].startswith("three similar works")  # the row's own text is not changed
    # per lot when the lots carry their own estimates
    r = {"tender_meta": {"lots": [{"id": "A", "estimated_value": "Rs 100 crore"}, {"id": "B", "estimated_value": "Rs 10 crore"}]},
         "pq_criteria": [{"requirement": "Average turnover of 30% of the estimated cost", "applies_to_lot": ["B"]}]}
    derive_thresholds(r)
    assert [(x["lot"], x["value_crore"]) for x in r["pq_criteria"][0]["derived_values"]] == [("B", 3.0)]
    r = {"tender_meta": {}, "pq_criteria": [{"requirement": "20% of the estimated cost"}]}
    assert derive_thresholds(r) == 0  # no estimate known: nothing is guessed


def test_rc2_notice_clauses_are_harvested_and_cite_their_own_file():
    nit = "4. The bidder shall be registered as Class-A contractor with the PWD and hold a valid GST registration.\n"
    pages = _pages() + [{"file": "NIT.pdf", "page": 2, "text": nit, "typed": nit, "doc_role": "notice"}]

    def script(body, i):
        user = body["messages"][1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            listed = re.findall(r"(?m)^C(\d+): (?:\([^)]*\) )?([\d.]*\d)", user)
            return completion(json.dumps({"clauses": [{"n": int(n), "stage": "bid" if cid == "4" else "none"}
                                                      for n, cid in listed]}))
        return completion(json.dumps({"pq_criteria": [{"rfp_sl_no": "4", "category": "registration_class", "stage": "bid",
                                                        "requirement": "Class-A contractor with the PWD"}]}))

    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        h = harvest(pages, gw, cfg)
    [row] = h.rows
    assert row["rfp_page"] == "NIT.pdf p.2" and row["source_file"] == "NIT.pdf" and row["clause_text"].startswith("4.")


def test_rc2_a_merged_restatement_keeps_its_detail_on_the_row():
    table = [{"id": "PQ-1", "rfp_sl_no": "7", "category": "bid_security", "requirement": "EMD of Rs 1,00,000",
              "rfp_page": "p.3"}]
    harvested = [{"rfp_sl_no": "7", "category": "bid_security", "harvested": True, "rfp_page": "p.12",
                  "requirement": "EMD of Rs 1,00,000 shall be paid online through the payment gateway only"}]
    rows, dup = merge_rows(table, harvested)
    assert dup == 1 and len(rows) == 1
    assert rows[0]["parts"] == [{"title": None, "rfp_sl_no": "7", "rfp_page": "p.12",
                                 "requirement": "EMD of Rs 1,00,000 shall be paid online through the payment gateway only"}]
    rows2, _ = merge_rows(rows, harvested)  # the same detail is not added twice
    assert len(rows2[0]["parts"]) == 1


def test_report_cells_are_capped_by_column_width():
    from reportlab.lib.units import mm

    from backend.app.rubric.report import MAX_CELL_LINES, _cell
    from backend.app.rubric.report import _styles as styles_fn

    styles = styles_fn()
    long = "word " * 3000
    narrow = _cell(long, styles, 20 * mm).getPlainText()
    wide = _cell(long, styles, 120 * mm).getPlainText()
    assert len(narrow) < len(wide) < len(long) and narrow.endswith("full text in rubric.json)")
    many_lines = "\n".join(f"item {i}" for i in range(300))
    assert _cell(many_lines, styles, 120 * mm).getPlainText().endswith("full text in rubric.json)")
    assert MAX_CELL_LINES == 40


def test_rc2_a_failed_classification_batch_is_asked_again_in_two_halves():
    calls = []

    def script(body, i):
        user = body["messages"][1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            listed = re.findall(r"(?m)^C(\d+): (?:\([^)]*\) )?([\d.]*\d)", user)
            calls.append(len(listed))
            if len(calls) == 1:
                return completion("not json at all")  # the first, full batch fails
            return completion(json.dumps({"clauses": [{"n": int(n), "stage": "none"} for n, _ in listed]}))
        return completion(json.dumps({"pq_criteria": []}))

    text = "".join(f"{k}.1 The bidder shall have registration number {k} with the department.\n" for k in range(1, 9))
    rec = Recorder(script)
    cfg = make_settings()
    with rec.gateway(cfg) as gw:
        h = harvest([{"file": "rfp.pdf", "page": 1, "text": text}], gw, cfg)
    assert calls[:3] == [8, 4, 4] and h.by_stage == {"none": 8}  # then the second look at bid wording


def test_m0_full_clause_never_collides_across_sections():
    """M0: two clauses with the same number in different sections must not merge pages in full_clause()."""
    from backend.app.rubric.harvest import segment
    pages = [
        {"file": "rfp.pdf", "page": 3, "text": "2.1 Overview of project scope for bidders shall be read carefully."},
        {"file": "rfp.pdf", "page": 42, "text": "2.1 Bidder shall have minimum annual turnover of Rs 50 crore in last 3 years."},
    ]
    clauses = segment(pages)
    c21 = [c for c in clauses if c.id == "2.1"]
    assert len(c21) == 2
    assert c21[0].group_id != c21[1].group_id


def test_m0_extract_retries_by_splitting_on_none(tmp_path):
    """M0: a failed harvest_extract batch splits in two halves instead of silently dropping clauses."""
    from backend.app.rubric.harvest import harvest

    pages = [
        {"file": "rfp.pdf", "page": 10, "text": (
            "4.1 Bidder shall have minimum annual turnover of Rs 10 crore.\n"
            "4.2 Bidder must have completed one similar work of Rs 5 crore."
        )},
    ]
    calls = []
    def handler(body, i):
        calls.append(body)
        user = body["messages"][-1]["content"]
        if body["messages"][0]["content"].startswith("You classify"):
            return completion('{"clauses": [{"n": 1, "stage": "bid"}, {"n": 2, "stage": "bid"}]}')
        # First extract call with both clauses fails (empty/cut off); split retries succeed
        if "4.1" in user and "4.2" in user:
            return completion("")
        if "4.1" in user:
            return completion('{"pq_criteria": [{"rfp_sl_no": "4.1", "title": "Turnover", "requirement": "Turnover Rs 10 crore", "stage": "bid", "source_quote": "minimum annual turnover of Rs 10 crore"}]}')
        return completion('{"pq_criteria": [{"rfp_sl_no": "4.2", "title": "Experience", "requirement": "Similar work Rs 5 crore", "stage": "bid", "source_quote": "completed one similar work of Rs 5 crore"}]}')

    rec = Recorder(handler)
    cfg = make_settings()
    res = harvest(pages, rec.gateway(cfg), cfg)
    sls = {r.get("rfp_sl_no") for r in res.rows}
    assert "4.1" in sls and "4.2" in sls


def test_m3_page_filter_catches_toc_and_templates_not_real_itb():
    """M3: TOC pages and fill-in proformas/templates are filtered; Appendix to ITB and real clauses stay."""
    from backend.app.rubric.page_filter import (
        is_employer_procedure_clause, is_template_clause, is_template_form_page, is_toc_page
    )
    toc = "TABLE OF CONTENTS\n1. Introduction ...... 4\n2.1 Eligibility ...... 12\n2.3 Conflict of Interest ...... 18\n"
    assert is_toc_page(toc) is True

    form = "QUALIFICATION INFORMATION\nThe information to be filled in by the bidder in the following pages will be used for post qualification as provided for in Clause 4."
    assert is_template_form_page(form) is True

    ref_form = "APPENDIX-I\nForm-5\nFinancial Capacity of the Applicant\n(Refer Clause 2.2.2 (B))"
    assert is_template_form_page(ref_form) is True

    real_apx = "Appendix to ITB\n(4.4 A) (b) Rs. 20.50 Lakhs\n(3.1) Eligible Bidders are Class I contractors."
    assert is_template_form_page(real_apx) is False
    assert is_toc_page(real_apx) is False

    assert is_template_clause("We, the Surety Insurer, do hereby unconditionally undertake to pay...") is True
    assert is_template_clause("14. I/We hereby irrevocably waive any right or remedy...") is True
    assert is_employer_procedure_clause("27.1 Subject to Clause 30, the Employer will award the Contract to the Bidder...") is True


def test_m3_combine_topics_dedups_bid_validity_and_bid_capacity():
    """M3: duplicate harvested bid validity and bid capacity rows collapse into one row with parts kept."""
    from backend.app.rubric.harvest import combine_topics
    rows = [
        {"id": "PQ-H1", "harvested": True, "stage": "bid", "category": "other", "title": "Validity of Offer",
         "requirement": "Valid for 120 days", "rfp_sl_no": "10", "rfp_page": "p.39"},
        {"id": "PQ-H2", "harvested": True, "stage": "bid", "category": "other", "title": "Bid Validity",
         "requirement": "Valid for 120 days from due date", "rfp_sl_no": "17", "rfp_page": "p.40"},
        {"id": "PQ-H3", "harvested": True, "stage": "bid", "category": "bid_capacity", "title": "Bid Capacity Requirement",
         "requirement": "A*N*2 - B", "rfp_sl_no": "4.7", "rfp_page": "p.15"},
        {"id": "PQ-H4", "harvested": True, "stage": "bid", "category": "bid_capacity", "title": "Bid Capacity Calculation",
         "requirement": "Available bid capacity must exceed estimated cost", "rfp_sl_no": "4.7.1", "rfp_page": "p.16"},
    ]
    out, merged = combine_topics(rows)
    assert merged == 2
    assert len(out) == 2


def test_m12_bds_join_extracts_parenthesised_and_sequential_appendix_entries():
    """M1+M2: bds_join parses both PMGSY '(4.4 A) (b)' and sequential '3. Required minimum turnover' entries."""
    from backend.app.rubric.bds_join import enrich_rubric_rows, extract_bds_entries

    pages_pmgsy = [
        {"file": "sbd.pdf", "page": 31, "text": (
            "Appendix to ITB\n"
            "(3.1) Eligible Bidders are Class I contractors & other State bidders meeting ITB 4.\n"
            "(4.4 A) (b) Rs. 20.50 Lakhs [one-third of estimated cost]\n"
            "(4.4 B) (b)(ii) Technical Personnel: Degree Holder in Civil Engineering 2 (5 years)\n"
        )},
    ]
    ents = extract_bds_entries(pages_pmgsy)
    refs = {e.norm_ref for e in ents}
    assert "3.1" in refs and "4.4a(b)" in refs and "4.4b(b)(ii)" in refs

    rub = {
        "tender_meta": {"emd_amount": "Rs 18,100"},
        "pq_criteria": [
            {"id": "PQ-1", "rfp_sl_no": "4.4A(b)", "stage": "bid", "category": "experience_similar_works",
             "title": "Similar work", "requirement": "One similar work as specified in Appendix to ITB"},
            {"id": "PQ-2", "rfp_sl_no": "16", "stage": "bid", "category": "bid_security",
             "title": "Bid Security", "requirement": "As per NIT"},
        ],
    }
    n = enrich_rubric_rows(rub, pages_pmgsy)
    assert n == 2
    assert any("20.50" in pt["requirement"] for pt in rub["pq_criteria"][0]["parts"])
    assert any("18,100" in pt["requirement"] for pt in rub["pq_criteria"][1]["parts"])


def test_m12_synthetic_tq_subrows_collapse_to_printed_stem():
    """M2/TQ: synthetic sub-rows like 3a-A / 3a-B collapse to printed parent 3(a) with sub_no preserved."""
    from backend.app.rubric.validate import Sources, validate
    pages = [{"file": "rfp.pdf", "page": 48, "method": "digital", "typed": "",
              "text": "3(a) Senior Technical Expert (20 marks): (A) Eligible Assignments 15 marks (B) Experience 5 marks."}]
    rub = {
        "tender_meta": {}, "evaluation_method": {"type": "QCBS", "total_technical_marks": 100},
        "pq_criteria": [],
        "tq_criteria": [
            {"id": "TQ-1", "rfp_sl_no": "3a-A", "title": "STE Assignments", "max_marks": 15, "rfp_page": "p.48",
             "description": "Eligible Assignments 15 marks", "source_quote": "Eligible Assignments 15 marks"},
            {"id": "TQ-2", "rfp_sl_no": "3a-B", "title": "STE Experience", "max_marks": 5, "rfp_page": "p.48",
             "description": "Experience 5 marks", "source_quote": "Experience 5 marks"},
        ],
        "corrigenda_changes": [],
    }
    validate(rub, Sources(pages, []))
    assert [r["rfp_sl_no"] for r in rub["tq_criteria"]] == ["3(a)", "3(a)"]
    assert [r["sub_no"] for r in rub["tq_criteria"]] == ["3a-A", "3a-B"]


def test_w2_devanagari_digits_crosscheck_and_local_clause_window():
    """W2: Devanagari digits normalise for OCR cross-check (keeping printed quotes intact) + local_clause_window."""
    from backend.app.rubric.evidence import local_clause_window
    from backend.app.rubric.page_reader import value_tokens, _digits
    from backend.app.rubric.validate import Page

    assert "11.12.2026" in value_tokens("अंतिम तिथि ११.१२.२०२६ तक")
    assert _digits("₹५०,०००") == "50000"

    pg = Page(
        file="nit.pdf", page=4, typed="", method="digital", role="rfp",
        text="3.1 Turnover\nMinimum turnover Rs 10 Cr.\n\n3.2 EMD\nBidder shall submit EMD of Rs 3 Cr valid for 180 days; bid without EMD summarily rejected.\n\n3.3 Bid Validity\nValid 90 days.",
    )
    win = local_clause_window([{"file": "nit.pdf", "page": 4, "text": "EMD of Rs 3 Cr"}], [pg])
    assert win is not None and "180 days" in win and "summarily rejected" in win and "3.3 Bid Validity" not in win


def test_w2_synthetic_tq_subrows_without_dot_collapse():
    """W2: synthetic TQ labels like 3(a)A / 3(a)B (no separator after ')') collapse to 3(a)."""
    from backend.app.rubric.validate import Sources, validate
    pages = [{"file": "rfp.pdf", "page": 48, "method": "digital", "typed": "",
              "text": "3(a) Team Leader (20 marks): (A) Assignments 15 marks (B) Experience 5 marks."}]
    rub = {
        "tender_meta": {}, "evaluation_method": {"type": "QCBS", "total_technical_marks": 100},
        "pq_criteria": [],
        "tq_criteria": [
            {"id": "TQ-1", "rfp_sl_no": "3(a)A", "title": "Assignments", "max_marks": 15, "rfp_page": "p.48",
             "description": "Assignments 15 marks", "source_quote": "Assignments 15 marks"},
            {"id": "TQ-2", "rfp_sl_no": "3(a)B", "title": "Experience", "max_marks": 5, "rfp_page": "p.48",
             "description": "Experience 5 marks", "source_quote": "Experience 5 marks"},
        ],
        "corrigenda_changes": [],
    }
    validate(rub, Sources(pages, []))
    assert [r["rfp_sl_no"] for r in rub["tq_criteria"]] == ["3(a)", "3(a)"]


def test_w3_same_category_does_not_swallow_numberless_distinct_clause():
    """W3-F1: empty vals set() must NOT swallow a distinct numbered clause of the same category."""
    from backend.app.rubric.harvest import merge_rows
    table = [
        {"id": "PQ-1", "rfp_sl_no": "5.2.1(vii)", "category": "turnover",
         "requirement": "Average annual turnover of Rs 41.05 Cr over 3 years"},
        {"id": "PQ-2", "rfp_sl_no": "5.2.2", "category": "oem_authorization",
         "requirement": "Manufacturer authorisation letter required"},
    ]
    harvested = [
        {"rfp_sl_no": "5.2.3", "category": "turnover", "stage": "bid", "harvested": True,
         "requirement": "Turnover must be the bidder entity's own; group or sister company turnover is not counted."},
        {"rfp_sl_no": "5.2.7", "category": "oem_authorization", "stage": "bid", "harvested": True,
         "requirement": "Manufacturer and its authorised dealer cannot both bid for the same item."},
    ]
    rows, dup = merge_rows(table, harvested)
    assert dup == 0
    sls = {r.get("rfp_sl_no") for r in rows}
    assert "5.2.3" in sls and "5.2.7" in sls


def test_w3_spec_standard_clauses_captures_unnumbered_goods_certs():
    """W3-F2: unnumbered IEC/ISO/CDSCO spec lines without a 'bidder' word are captured as SPEC candidates."""
    from backend.app.rubric.harvest import _spec_standard_clauses
    pages = [{"file": "rfp.pdf", "page": 62, "text": (
        "Technical Specifications - Patient Monitor\n"
        "• Safety standard: Quoted model must be certified to IEC 80601-2-49.\n"
        "• Quality: Manufacturer holds valid EN ISO 13485 certificate.\n"
        "• Regulatory: Device must be registered with CDSCO licence to manufacture/import.\n"
    )}]
    extra = _spec_standard_clauses(pages, [])
    blob = " ".join(c.text for c in extra)
    assert "IEC 80601-2-49" in blob and "ISO 13485" in blob and "CDSCO" in blob


def test_consolidate_guards_bidder_class_standards_and_direction():
    """Hybrid v4 consolidate_bid_rows guards: A (mfr vs distributor), B ([T] vs [H] direction), C (distinct standards)."""
    import json
    from types import SimpleNamespace
    from backend.app.rubric.consolidate import consolidate_bid_rows
    from backend.app.settings import Settings

    rows = [
        {"id": "PQ-1", "rfp_sl_no": "5.2.1(vii)", "rfp_page": "p.15", "stage": "bid", "status": "active",
         "category": "turnover", "applies_to_bidder_type": "manufacturer",
         "title": "Turnover (Manufacturer)", "requirement": "Manufacturer must have average annual turnover of Rs 40 Crore over last 3 FYs."},
        {"id": "PQ-2", "rfp_sl_no": "5.2.2(iv)", "rfp_page": "p.17", "stage": "bid", "status": "active",
         "category": "turnover", "applies_to_bidder_type": "distributor",
         "title": "Turnover (Authorised Distributor)", "requirement": "Authorised Distributor must have average annual turnover of Rs 15 Crore."},
        {"id": "PQ-3", "rfp_sl_no": "4.2(b)", "rfp_page": "p.12", "stage": "bid", "status": "active",
         "category": "turnover", "title": "Turnover Checklist Stub",
         "requirement": "Furnish audited balance sheets and turnover statements for the last 5 financial years as per Form."},
        {"id": "PQ-H4", "harvested": True, "rfp_sl_no": "4.4A(a)", "rfp_page": "p.14", "stage": "bid", "status": "active",
         "category": "turnover", "title": "Minimum Annual Financial Turnover",
         "requirement": "To qualify for award of the contract, each bidder must have achieved in any one of the last five financial years a minimum annual financial turnover of Rs 36.89 Lakh."},
        {"id": "PQ-H5", "harvested": True, "rfp_sl_no": "SPEC-p.58.1", "rfp_page": "p.58", "stage": "bid", "status": "active",
         "category": "product_certification", "title": "USFDA / CE Certification",
         "requirement": "Quoted model must be USFDA 510(k) or EU-CE certified."},
        {"id": "PQ-H6", "harvested": True, "rfp_sl_no": "SPEC-p.58.2", "rfp_page": "p.58", "stage": "bid", "status": "active",
         "category": "product_certification", "title": "IEC 80601 Standard",
         "requirement": "Quoted model must comply with IEC 80601-2-49 safety standard."},
    ]
    fake_ans = json.dumps({
        "merges": [
            {"from_id": "PQ-1", "into_id": "PQ-2", "reason": "same turnover across bidder classes"},
            {"from_id": "PQ-3", "into_id": "PQ-H4", "reason": "checklist stub into threshold"},
            {"from_id": "PQ-H5", "into_id": "PQ-H6", "reason": "product certs"},
        ],
        "retag": [],
    })

    class FakeGW:
        def chat(self, **kw):  # a proposed merge is re-asked pair by pair: only a restatement may be folded
            if kw["purpose"] == "rubric_relate":
                return SimpleNamespace(content='{"rows": [{"n": 2, "relation": "same", "of": 1}]}', finish_reason="stop")
            return SimpleNamespace(content=fake_ans, finish_reason="stop")

    out, stats = consolidate_bid_rows(rows, FakeGW(), Settings.from_env())
    ids = {r["id"] for r in out}
    # Guard A: Manufacturer (PQ-1) NOT merged into Distributor (PQ-2)
    assert "PQ-1" in ids and "PQ-2" in ids
    # Guard B (Opus fix): shorter checklist stub PQ-3 (no amount) stays merged INTO richer threshold PQ-H4
    assert "PQ-H4" in ids and "PQ-3" not in ids
    # Guard C: SPEC-* / distinct standards (USFDA vs IEC) NOT merged
    assert "PQ-H5" in ids and "PQ-H6" in ids


def test_normalise_personnel_experience_years_and_emd_is_a_submission_formality():
    from backend.app.rubric.normalise import normalise
    from backend.app.rubric.pipeline import _fix_core_bid_stages

    raw = {
        "tender_meta": {},
        "pq_criteria": [
            {"id": "PQ-1", "rfp_sl_no": "4.3(f)", "title": "Key Personnel", "stage": "bid",
             "requirement": "Project Manager with 15 years exp", "category": "personnel",
             "personnel": [{"role": "Project Manager", "count": 1, "qualification": "B.E. Civil + 15 Years Exp."}]},
            {"id": "PQ-H2", "harvested": True, "rfp_sl_no": "6(b)", "title": "Bid Security Submission",
             "stage": "submission", "category": "bid_security",
             "requirement": "Bid security of 2% of estimated cost Rs 16,00,000 must be deposited."},
            {"id": "PQ-3", "rfp_sl_no": "7", "title": "EMD", "stage": "bid", "category": "bid_security", "requirement": "EMD of Rs 16,00,000"},
            {"id": "PQ-4", "rfp_sl_no": "8", "title": "Turnover", "stage": "submission", "category": "turnover", "requirement": "Turnover of Rs 2 crore"},
        ],
        "tq_criteria": [],
        "corrigenda_changes": [],
    }
    normed = normalise(raw)
    assert normed["pq_criteria"][0]["personnel"][0]["experience_years"] == 15
    fixed = _fix_core_bid_stages(normed)
    assert fixed == 2
    # the EMD keeps its own row, never judged; a real condition filed under 'documents to be submitted' is still judged
    assert [r["stage"] for r in normed["pq_criteria"][1:]] == ["submission", "submission", "bid"]


def test_validate_parenthesised_synthetic_tq_subrows_collapse():
    from backend.app.rubric.validate import Sources, validate

    base_pages = [{"file": "rfp.pdf", "page": 47, "method": "digital",
                   "text": "3(a) Senior Technical Expert cum Team Leader 10 marks. Educational qualification 3 marks. Experience 7 marks."}]
    rubric = {
        "tender_meta": {"evaluation_type": "QCBS", "technical_max_marks": 100},
        "pq_criteria": [],
        "tq_criteria": [
            {"id": "TQ-1", "rfp_sl_no": "3(a)(A)", "description": "Educational qualification", "max_marks": 3,
             "rfp_page": "p.47", "source_quote": "Educational qualification 3 marks"},
            {"id": "TQ-2", "rfp_sl_no": "3(a)(B)", "description": "Experience", "max_marks": 7,
             "rfp_page": "p.47", "source_quote": "Experience 7 marks"},
        ],
        "corrigenda_changes": [],
    }
    validate(rubric, Sources(base_pages, []), [], {})
    assert [r["rfp_sl_no"] for r in rubric["tq_criteria"]] == ["3(a)", "3(a)"]
    assert [r["sub_no"] for r in rubric["tq_criteria"]] == ["3(a)(A)", "3(a)(B)"]
