"""Fix round 3 (A-G, new bid/no-bid fields, metrics.json). Mocked HTTP only."""
from __future__ import annotations

import json
from pathlib import Path

from backend.app import rubric_cli
from backend.app.rubric.evidence import clause_text, snap_quote
from backend.app.rubric.extract import (MAX_SECTIONED_CALLS, amendment_contexts, build_context, build_section_context,
                                        build_section_contexts, extract_rubric)
from backend.app.rubric.normalise import normalise
from backend.app.rubric.validate import Page, Sources, validate
from rubric_helpers import (Recorder, amendment_paths, amendments, base_pages, bihar_like_pdf, completion,
                            make_settings, scanned_pdf)
from test_rubric_modes import DETAILS, PQ, TQ, RUN1
from test_rubric_validate import _rubric, _run, _sources

SRC = Sources(base_pages(), amendments())


# A ----------------------------------------------------------------------------------------------------------------


def test_snap_aligns_typos_and_stitched_columns_to_exact_page_text():
    q = ("The bidder must hold a valid ISO/IEC 27001 (Information Security Managment) certificate, given the "
         "on-premise data-privacy mandate of the project. Copy of valid ISO 27001 certificate")  # typo + 2 columns
    res = snap_quote(q, SRC.base)
    assert res and res["coverage"] >= 0.9 and {s["page"] for s in res["spans"]} == {11}
    page11 = next(p.text for p in SRC.base if p.page == 11)
    assert all(s["text"] in page11 for s in res["spans"])  # exact substrings
    assert snap_quote("The bidder must have ten years of experience in core banking deployments", SRC.base) is None


def test_validation_snaps_rows_and_keeps_the_models_quote():
    r = _rubric()
    typo = ("Minimum average annual turnovr of INR 20 Crore over the previous three financial years (FY 2022-23, "
            "2023-24, 2024-25), from IT / software / systems-integration services.")  # 1 typo in 22 words
    r["pq_criteria"][0]["source_quote"] = typo
    r["pq_criteria"][1]["source_quote"] = ""  # empty: the requirement text is used
    r["pq_criteria"][1]["requirement"] = "The bidder must hold a valid ISO/IEC 27001 certificate."
    r, v = _run(r)
    row = r["pq_criteria"][0]
    assert row["quote_by_model"] == typo and "annual turnover of INR 20 Crore" in row["source_quote"]
    assert row["source_spans"][0]["page"] == 5 and row["rfp_page"] == "p.5"
    assert next(x for x in v["rows"] if x["id"] == "PQ-1")["evidence_status"] == "snapped_to_source"
    assert r["pq_criteria"][1]["source_quote"] == "The bidder must hold a valid ISO/IEC 27001 certificate."
    assert r["pq_criteria"][1]["source_spans"][0]["page"] == 6
    assert v["corrections"]["quotes_snapped"] >= 1
    # one wrong word in nine is below the 90% threshold: not snapped, flagged instead
    r2 = _rubric()
    r2["pq_criteria"][1]["source_quote"] = "The bidder must hold a vaild ISO/IEC 27001 certificate."
    r2, v2 = _run(r2)
    assert next(x for x in v2["rows"] if x["id"] == "PQ-2")["evidence_status"] == "not_found_in_source"


# C ----------------------------------------------------------------------------------------------------------------


def test_clause_expansion_runs_to_the_next_clause_across_pages_and_tables():
    q = "The bidder should have successfully completed or be currently operating similar projects during the last seven"
    res = snap_quote(q, SRC.base)
    ct = clause_text("5", res["spans"], SRC.base)
    assert ct.startswith("5 ") and "Three (3) projects, each of value not less than INR" in ct and "2 Crore." in ct
    assert "Data-security" not in ct  # stops before clause 6
    text = ("3.9 Staff on payroll.\n3.10 Key team. The team shall be:\n| Role | Nos |\n| Team Lead | 1 |\n| Analyst | 4 |\n"
            "3.11 Blacklisting declaration.\n")
    pages = [Page("r.pdf", 4, text, text, "digital", "rfp")]
    ct2 = clause_text("3.10", [{"file": "r.pdf", "page": 4, "text": "Key team. The team shall be:"}], pages)
    assert "| Analyst | 4 |" in ct2 and "3.11" not in ct2


# F ----------------------------------------------------------------------------------------------------------------


def test_marks_structure_printed_max_per_unit_and_duplicate_slabs():
    r = normalise(json.loads(json.dumps(RUN1)))
    tq3 = next(c for c in r["tq_criteria"] if c["rfp_sl_no"] == "3")
    tq1 = next(c for c in r["tq_criteria"] if c["rfp_sl_no"] == "1")
    tq1["max_marks"] = 12  # wrong; the clause prints "Max Marks: 10"
    tq1["slabs"].append(dict(tq1["slabs"][0]))  # exact duplicate
    r = normalise(r)
    assert len(tq1["slabs"]) == 3
    v = validate(r, SRC)
    assert tq1["max_marks"] == 10.0 and tq1["max_marks_by_model"] == 12
    assert tq3["marks_per_unit"] == 2.0 and tq3["cap"] == 10.0 and "additional similar project" in tq3["unit"]
    assert all("Additional" not in str(s.get("label")) for s in tq3["slabs"])
    assert v["corrections"]["max_marks_corrected"] == 1 and v["corrections"]["slabs_deduped"] == 1
    r2 = normalise(json.loads(json.dumps(RUN1)))
    t1 = next(c for c in r2["tq_criteria"] if c["rfp_sl_no"] == "1")
    t1["slabs"][-1]["marks"] = 12  # a slab above the printed maximum
    validate(r2, SRC)
    assert any(a.get("origin") == "validation" and "above the row's maximum of 10" in a["issue"] for a in r2["ambiguities"])


# G + E ------------------------------------------------------------------------------------------------------------


def test_opening_before_submission_is_nulled_and_original_deadline_defaults_to_final():
    r = _rubric()
    r["tender_meta"]["final_bid_open_date"] = "30.10.2026"  # the extension did not restate the opening
    r, v = _run(r)
    # the impossible date is nulled; the latest amendment's opening date (schedule + recorded change) then fills it
    assert v["corrections"]["impossible_dates_nulled"] == 1 and v["corrections"]["final_date_from_amendment"] == 1
    assert r["tender_meta"]["final_bid_open_date"] == "14-12-2026"
    base = [p for p in _sources().base]
    src = Sources([{"file": p.file, "page": p.page, "text": p.text, "typed": p.typed} for p in base], [])
    r2 = normalise({"tender_meta": {"original_submission_date": "07.10.2026", "final_submission_date": "28.10.2026"},
                    "pq_criteria": [], "tq_criteria": []})
    v2 = validate(r2, src)
    assert r2["tender_meta"]["original_submission_date"] == "28.10.2026"
    assert r2["tender_meta"]["original_submission_date_by_model"] == "07.10.2026"
    assert v2["corrections"]["original_deadline_set_to_final"] == 1
    r3 = normalise({"tender_meta": {"tender_processing_fee": "INR 11,800/-"}})
    assert r3["tender_meta"]["processing_fee"] == "INR 11,800/-"


def test_details_key_pages_always_include_fee_emd_and_validity_pages():
    filler = "General terms of the contract and the scope of work for the selected agency. " * 70
    pages = [{"file": "big.pdf", "page": n, "text": filler, "typed": filler, "method": "read2"} for n in range(1, 206)]
    pages[149]["text"] = "Scanned page read by OCR. EMD of Rs. 1000 to be paid online. " + filler[:2000]
    ctx = build_section_context(pages, [], make_settings(), "details")
    assert ctx.mode == "key_pages" and "[big.pdf p.150]" in ctx.user


# D + new fields ---------------------------------------------------------------------------------------------------


def test_source_conflicts_resolved_in_code_and_new_fields_validated():
    portal = "Tender portal page. Bid validity: 180 days. Bid submission online through eProc."
    src = _sources()
    src.amendments.append(("portal.html", [Page("portal.html", 1, portal, portal, "digital", "amendment")]))
    rfp_page2 = next(p for p in src.base if p.page == 2)
    rfp_page2.text += "\nBid validity period: 120 days from the last date. Bids are submitted online only.\n"
    rfp_page2._n = rfp_page2._r = ""
    r = _rubric()
    r["tender_meta"].update(
        bid_validity_days=180, submission_mode="online", estimated_value="INR 3.5 Crore",
        consortium_jv_allowed={"allowed": True, "conditions": "up to 3 members"},
        field_sources={
            "bid_validity_days": [{"file": "portal.html", "page": "p.1", "value": 180, "quote": "Bid validity: 180 days"},
                                  {"file": "rfp.pdf", "page": "p.2", "value": 120, "quote": "Bid validity period: 120 days"}],
            "submission_mode": [{"file": "rfp.pdf", "page": "p.2", "value": "online", "quote": "Bids are submitted online only"}],
            "consortium_jv_allowed": [{"file": "rfp.pdf", "page": "p.2", "value": "yes", "quote": "Consortium of up to 3 members"}],
        })
    r, v = _run(r, src)
    tm = r["tender_meta"]
    assert tm["bid_validity_days"] == 120 and tm["bid_validity_days_by_model"] == 180
    assert any("bid_validity_days" in a["issue"] and "rfp.pdf is used" in a["issue"] for a in r["ambiguities"])
    assert tm["submission_mode"] == "online"  # its quote is on p.2
    assert tm["estimated_value"] is None  # an amount on no page is nulled
    assert tm["consortium_jv_allowed"] == {"allowed": True, "conditions": "up to 3 members"}  # R2: kept, flagged
    assert v["meta_evidence"]["consortium_jv_allowed"] == "quote_not_found"
    assert v["corrections"]["source_conflicts"] == 1


# B ----------------------------------------------------------------------------------------------------------------


def _reply_table() -> tuple[str, list[dict]]:
    rows = "\n".join(f"{i}. Query on clause 4.{i}: reply - clause amended to read as revised text {i}." for i in range(1, 9))
    pages = [{"file": "prebid-replies.pdf", "page": n, "text": rows, "typed": rows, "method": "digital"} for n in (1, 2, 3)]
    return "prebid-replies.pdf", pages


def test_amendment_files_get_their_own_call_first_and_feed_the_sections():
    name, pages = _reply_table()
    am = amendments() + [(name, pages)]
    actxs = amendment_contexts(am, make_settings(rubric_mode="sectioned"))
    assert [n for n, _ in actxs] == [name]  # the two 2-line eProc notices are not picked
    assert "Query on clause 4.3" in actxs[0][1].user and "eProc-extension" not in actxs[0][1].user
    change = {"source_file": name, "clause_ref": "4.3", "before": "old text", "after": "revised text 3", "impact": "eligibility"}
    stray = {"source_file": name, "clause_ref": "4.5", "before": "x", "after": "invented by details", "impact": "eligibility"}

    def script(body, i):
        user = body["messages"][1]["content"]
        user = user if isinstance(user, str) else user[0]["text"]
        if "THIS CALL COVERS ONLY the changes made by the ONE amendment file" in user:
            return completion(json.dumps({"corrigenda_changes": [change, {"after": "", "before": ""}]}))
        assert "AMENDMENT CHANGES ALREADY EXTRACTED" in user and "revised text 3" in user
        if "COVERS ONLY: tender_meta" in user:
            return completion(json.dumps(dict(DETAILS, corrigenda_changes=DETAILS["corrigenda_changes"] + [stray])))
        return completion(json.dumps(PQ if "COVERS ONLY pq_criteria" in user else TQ))

    cfg = make_settings(rubric_mode="sectioned", rubric_first_think=False)
    rec = Recorder(script)
    with rec.gateway(cfg) as gw:
        ex = extract_rubric(gw, build_context(base_pages(), am, cfg), cfg, build_section_contexts(base_pages(), am, cfg),
                            amend_ctxs=actxs)
    assert [c["section"] for c in ex.calls] == ["amendments", "details", "pq", "tq"]
    afters = [c["after"] for c in ex.rubric["corrigenda_changes"]]
    assert "revised text 3" in afters and "invented by details" not in afters  # covered file: details keeps dates only
    assert sum(1 for c in ex.rubric["corrigenda_changes"] if c.get("impact") == "date") == 2
    assert ex.session.ceiling == MAX_SECTIONED_CALLS == 12


# metrics ----------------------------------------------------------------------------------------------------------


def test_cli_writes_metrics_with_stages_calls_validation_steps_and_corrections(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(rubric_cli, "settings", cfg)
    fixed = dict(RUN1, tender_meta=dict(RUN1["tender_meta"], original_submission_date="28.10.2026"))
    rec = Recorder(lambda body, i: completion(json.dumps(fixed)))
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    scan = scanned_pdf(tmp_path / "scan-notice.pdf", ["Notice", "Last date 11.12.2026"])
    out = tmp_path / "out"
    args = ["--rfp", str(pdf), "--amendment", str(scan)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) \
        + ["--out", str(out)]
    monkeypatch.setattr("backend.app.rubric.page_reader.tesseract_text", lambda *_a: "")
    code = rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(cfg, on_call=cb))
    assert code in (0, 2)
    m = json.loads((out / "metrics.json").read_text())
    stages = [s["stage"] for s in m["stages"]]
    for st in ("file_classification", "text_extraction", "key_page_selection", "model_extraction", "validation",
               "report_build"):
        assert st in stages
    assert m["model_calls"][0]["tokens_in"] == 10 and m["model_calls"][0]["section"] == "all"
    assert {"snap", "clause_expansion", "completeness", "amendments", "nulling", "dates"} <= set(m["validation_steps"])
    assert m["counts"]["pages"] >= 16 and m["counts"]["ocr_pages"] == 1 and m["counts"]["pq_rows"] == 10
    assert {"main_reader_seconds", "check_reader_seconds"} <= set(m["ocr_pages"][0])
    assert "clauses_expanded" in m["counts"]["corrections"] and "retries_fired" in m["counts"]["corrections"]
    assert m["normalise_seconds"] is not None and m["counts"]["ocr_calls"] >= 2


def test_field_sources_as_a_list_or_garbage_never_breaks_validation():
    r = _rubric()
    r["tender_meta"].update(bid_validity_days=180, field_sources=[
        {"field": "bid_validity_days", "file": "rfp.pdf", "value": 120, "quote": "x"}, "junk", {"no": "field"}])
    r, v = _run(r)
    assert r["tender_meta"]["field_sources"] == {"bid_validity_days": [
        {"field": "bid_validity_days", "file": "rfp.pdf", "value": 120, "quote": "x"}]}
    for junk in ("text", 5, {"bid_validity_days": "not a list"}, {"submission_mode": [{"quote": 7, "value": "online"}]}):
        r = _rubric()
        r["tender_meta"].update(field_sources=junk, submission_mode="online")
        _run(r)  # no exception


def test_list_field_sources_without_names_are_matched_by_value():
    r = normalise({"tender_meta": {"final_submission_date": "11.12.2026 5:00 PM", "emd_amount": "INR 15,00,000/-",
                                   "field_sources": [
                                       {"file": "ext-2.txt", "value": "11-12-2026 05:00 PM", "quote": "Due Date 11-12-2026"},
                                       {"file": "rfp.pdf", "value": "15,00,000", "quote": "EMD INR 15,00,000/-"},
                                       {"file": "rfp.pdf", "value": "unrelated", "quote": "x"}]}})
    fs = r["tender_meta"]["field_sources"]
    assert set(fs) == {"final_submission_date", "emd_amount"} and fs["emd_amount"][0]["file"] == "rfp.pdf"
