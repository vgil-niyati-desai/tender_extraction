"""Round 4 (R1-R7): validation corrects with exact evidence, flags, or nulls only an invented date / amount - it never
drops or nulls a correct value because a matcher failed. Mocked HTTP only."""
from __future__ import annotations

import datetime as dt
import json

from backend.app.rubric.extract import (AMENDMENT_INSTRUCTION, MAX_AMENDMENT_CALLS, Session, amendment_contexts,
                                        build_section_contexts, run_amendment_section)
from backend.app.rubric.metrics import Metrics
from backend.app.rubric.normalise import normalise
from backend.app.rubric.validate import Page, amounts_in, dates_in, non_change_reply
from rubric_helpers import Recorder, amendments, base_pages, completion, make_settings
from test_rubric_validate import _rubric, _run, _sources

D = dt.date


def _src_with(name: str, text: str, pages: int = 1):
    src = _sources()
    src.amendments.append((name, [Page(name, i, text, text, "digital", "amendment") for i in range(1, pages + 1)]))
    return src


# R1 ---------------------------------------------------------------------------------------------------------------


def test_one_date_parser_reads_every_format_and_ignores_times():
    for text in ("13.10.26", "13-10-26 15:00", "13/10/2026", "13.10.2026 at 3 PM", "2026-10-13", "13-Oct-2026",
                 "13th October 2026", "October 13, 2026", "13 Oct 2026, 15:00 hrs"):
        assert dates_in(text) == [D(2026, 10, 13)], text
    assert dates_in("FY 2024-25 and version 1.2.3") == []


def test_two_digit_year_dates_are_never_nulled():
    """Regression (PHED): the model copied '13.10.26' etc. correctly and every date was nulled."""
    notice = ("Bid submission end date 10.11.26 17:00. Technical bid opening 12.11.26 at 11:00. "
              "Original last date 13.10.26; original opening 15.10.26.")
    src = _src_with("corrigendum-1.pdf", notice)
    r = _rubric()
    r["tender_meta"].update(original_submission_date="13.10.26", final_submission_date="10.11.26 17:00",
                            original_bid_open_date="15.10.26", final_bid_open_date="12.11.26")
    r["corrigenda_changes"] = [{"source_file": "corrigenda-1.pdf", "before": "13.10.26", "after": "10.11.26", "impact": "date"}]
    r, v = _run(r, src)
    tm = r["tender_meta"]
    assert (tm["final_submission_date"], tm["final_bid_open_date"], tm["original_bid_open_date"]) == \
        ("10.11.26 17:00", "12.11.26", "15.10.26")
    assert not v["nulled_fields"]


# R2 ---------------------------------------------------------------------------------------------------------------


def test_amounts_match_in_any_form_including_lakh_and_crore():
    assert {35_000_000.0} <= amounts_in("INR 3.5 Crore") and 3_500_000.0 in amounts_in("Rs. 35,00,000/-")
    src = _src_with("nit.html", "Estimated cost: Rs. 350 lakh. EMD Rs 35 Lakhs only. Tender fee Rs.5000 + GST.")
    r = _rubric()
    r["tender_meta"].update(estimated_value="INR 3.5 Crore", emd_amount="Rs. 35,00,000", tender_fee="Rs. 5,000")
    r, v = _run(r, src)
    assert r["tender_meta"]["estimated_value"] == "INR 3.5 Crore" and r["tender_meta"]["emd_amount"] == "Rs. 35,00,000"
    r = _rubric()
    r["tender_meta"].update(estimated_value="INR 7.2 Crore")
    r, v = _run(r, src)
    assert r["tender_meta"]["estimated_value"] is None  # no form of it anywhere: invented, nulled


def test_text_and_structured_fields_are_kept_with_an_evidence_status():
    """Regression (PHED): 'JV not allowed', submission 'both' and the pre-bid venue were nulled."""
    r = _rubric()
    r["tender_meta"].update(consortium_jv_allowed={"allowed": False, "conditions": None}, submission_mode="both",
                            pre_bid_meeting={"date": "28.10.2026", "venue": "Conference Hall, PHED HQ"},
                            scope_summary="Water supply works.", domain_keywords=["water", "pipeline"],
                            contract_duration="18 months", performance_security="5%")
    r, v = _run(r)
    tm = r["tender_meta"]
    assert tm["consortium_jv_allowed"] == {"allowed": False, "conditions": None} and tm["submission_mode"] == "both"
    assert tm["pre_bid_meeting"]["venue"] == "Conference Hall, PHED HQ" and tm["contract_duration"] == "18 months"
    assert tm["performance_security"] == "5%" and tm["domain_keywords"] == ["water", "pipeline"]
    assert v["meta_evidence"]["submission_mode"] == "no_evidence_quote" and v["meta_evidence"]["scope_summary"] == "summary"
    assert not set(v["nulled_fields"]) & {"consortium_jv_allowed", "submission_mode", "pre_bid_meeting"}


# R3 / R4 ----------------------------------------------------------------------------------------------------------


def test_amendment_entries_are_kept_without_a_before_and_restating_notices_are_dropped():
    """Regression (HMSCL): a corrigendum stating only the new text lost 18 of 20 changes."""
    corr = "Corrigendum-1. Clause 4.3 shall be read as: average turnover of INR 15 Crore. Form T-4 replaced by new Form T-4A."
    src = _src_with("Corrigendum-1.pdf", corr)
    portal = "Portal page. Tender fee INR 10,000/-."
    src.amendments.append(("portal.html", [Page("portal.html", 1, portal, portal, "digital", "amendment")]))
    r = _rubric()
    r["corrigenda_changes"] = [
        {"source_file": "Corrigendum-1.pdf", "clause_ref": "4.3", "before": "", "after": "average turnover of INR 15 Crore"},
        {"source_file": "Corrigendum-1.pdf", "clause_ref": "Form T-4", "before": "Form T-4 (old format)",
         "after": "new Form T-4A"},
        {"source_file": "portal.html", "before": "", "after": "INR 10,000/-"},
    ]
    r, v = _run(r, src)
    afters = [c["after"] for c in r["corrigenda_changes"]]
    assert "average turnover of INR 15 Crore" in afters and "new Form T-4A" in afters
    assert [c["drop_reason"] for c in v["dropped_changes"]] == [
        "notice without amendment wording: a source of tender details, not an amendment"]


def test_replies_without_new_text_are_not_changes():
    """Regression (PHED): 48 pages of 'As per RFP' replies became 11 changes."""
    for t in ("As per RFP", "As per RFP/Corrigendum-2", "As per RFP & Corrigendum 1.", "No change", "Remains same",
              "Not accepted.", "Clarified", "Clarification only", "Refer Corrigendum-1", "Please refer to clause 4.2"):
        assert non_change_reply(t), t
    for t in ("As per RFP. However clause 4.2 now reads: turnover INR 10 crore", "Turnover reduced to INR 10 crore",
              "Accepted: EMD reduced to Rs. 5 lakh"):
        assert not non_change_reply(t), t
    src = _src_with("Pre-bid replies.pdf", "Query 1 reply As per RFP. Query 2 reply Turnover reduced to INR 10 crore.")
    r = _rubric()
    r["corrigenda_changes"] = [{"source_file": "Pre-bid replies.pdf", "before": "INR 20 crore", "after": "As per RFP"},
                               {"source_file": "Pre-bid replies.pdf", "before": "INR 20 crore",
                                "after": "Turnover reduced to INR 10 crore"}]
    r, v = _run(r, src)
    assert [c["after"] for c in r["corrigenda_changes"]] == ["Turnover reduced to INR 10 crore"]
    for phrase in ("as per RFP", "remains same", "refer Corrigendum-N", "NOT a change"):
        assert phrase in AMENDMENT_INSTRUCTION


# R5 / R6 ----------------------------------------------------------------------------------------------------------


def test_unnumbered_rows_found_nowhere_are_dropped_and_logged_numbered_ones_kept():
    """Regression (PHED): 17 'Unspecified Clause' rows from pre-bid content."""
    r = _rubric()
    r["pq_criteria"] += [
        {"id": "PQ-3", "rfp_sl_no": "Unspecified Clause", "source_quote": "Bidder shall depute a site engineer daily."},
        {"id": "PQ-4", "rfp_sl_no": "", "source_quote": "The bidder must hold a valid ISO/IEC 27001 certificate."},
        {"id": "PQ-5", "rfp_sl_no": "7", "source_quote": "Bidder must own a laboratory accredited by NABL for testing."},
    ]
    r, v = _run(r)
    ids = [c["id"] for c in r["pq_criteria"]]
    assert "PQ-3" not in ids and "PQ-4" in ids and "PQ-5" in ids  # numbered-but-unfound is kept and flagged
    assert v["dropped_rows"][0]["id"] == "PQ-3" and v["corrections"]["rows_dropped"] == 1


def test_amended_rows_cite_the_amendment_file():
    corr = "Corrigendum-1: Clause 1 shall read: Minimum average annual turnover of INR 15 Crore over the last three years."
    src = _src_with("Corrigendum-1.pdf", corr)
    r = _rubric()
    r["pq_criteria"][0].update(source_quote="Minimum average annual turnover of INR 15 Crore over the last three years.",
                               amended_by="Corrigendum-1.pdf", numeric_rule={"min_value": 15})
    r["pq_criteria"][1].update(source_quote="text that no document contains at all, anywhere in the pack",
                               amended_by="Corrigendum-1.pdf", rfp_page="p.3")
    r, v = _run(r, src)
    assert r["pq_criteria"][0]["rfp_page"] == "Corrigendum-1.pdf p.1"
    assert r["pq_criteria"][1]["rfp_page"] == "Corrigendum-1.pdf p.3"  # never a bare page read as the RFP's


# R7 ---------------------------------------------------------------------------------------------------------------


def _pages(name, n, text="Query 1: reply - clause amended to read as revised. Query 2: reply - clarified."):
    return [{"file": name, "page": i, "text": f"{text} (page {i})", "typed": text, "method": "digital"} for i in range(1, n + 1)]


def test_long_amendment_files_are_read_in_chunks_up_to_six_calls():
    am = amendments() + [("Pre-bid replies.pdf", _pages("Pre-bid replies.pdf", 48)),
                         ("Corrigendum-2.pdf", _pages("Corrigendum-2.pdf", 30))]
    ctxs = amendment_contexts(am, make_settings(rubric_mode="sectioned"))
    labels = [c.mode for _, c in ctxs]
    assert len(ctxs) == MAX_AMENDMENT_CALLS == 6
    assert labels[:4] == ["Pre-bid replies.pdf p.1-15", "Pre-bid replies.pdf p.16-30", "Pre-bid replies.pdf p.31-45",
                          "Pre-bid replies.pdf p.46-48"]
    assert labels[4:] == ["Corrigendum-2.pdf p.1-15", "Corrigendum-2.pdf p.16-30"]
    assert "(page 16)" in ctxs[1][1].user and "(page 15)" not in ctxs[1][1].user
    cfg = make_settings(rubric_mode="sectioned")
    rec = Recorder(lambda body, i: completion(json.dumps({"corrigenda_changes": [
        {"clause_ref": f"c{i}", "before": "x", "after": f"revised {i}"}]})))
    with rec.gateway(cfg) as gw:
        session = Session(gw, cfg, 12)
        changes, covered = run_amendment_section(session, ctxs, build_section_contexts(base_pages(), am, cfg))
    assert len(rec.requests) == 6 and len(changes) == 6 and covered == {"Pre-bid replies.pdf", "Corrigendum-2.pdf"}
    assert [c["detail"] for c in session.calls] == labels and session.remaining == 6
    m = Metrics().summary(pages=[], calls=session.calls, rubric={"validation": {
        "dropped_changes": [{"source_file": "x.pdf", "after": "As per RFP", "drop_reason": "reply without new text"}]}})
    assert m["section_wall_seconds"]["amendments"] >= 0 and m["dropped_changes"][0]["reason"] == "reply without new text"
    assert m["model_calls"][0]["detail"] == "Pre-bid replies.pdf p.1-15"


def test_original_opening_from_a_two_digit_year_chain():
    r = normalise({"tender_meta": {"final_bid_open_date": "12.11.26"}, "corrigenda_changes": [
        {"before": "15.10.26", "after": "12.11.26", "clause_ref": "bid opening"}]})
    assert r["tender_meta"]["original_bid_open_date"] == "15.10.2026"
