"""Round 5: S1 (change = different meaning), S2 (notices / duplicates), S3 (parent/child marks) and confidence gating.
Mocked HTTP only."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from backend.app import rubric_cli
from backend.app.rubric.classify import is_notice, rfp_overlap, _shingles
from backend.app.rubric.extract import amendment_contexts
from backend.app.rubric.normalise import normalise
from backend.app.rubric.validate import Page, file_kind, same_meaning
from rubric_helpers import (Recorder, amendment_paths, amendments, base_pages, bihar_like_pdf, completion,
                            make_settings, run_files, source_pages)
from test_rubric_validate import _rubric, _run, _sources


def _src_with(name: str, text: str):
    src = _sources()
    src.amendments.append((name, [Page(name, 1, text, text, "digital", "amendment")]))
    return src


# S1 ---------------------------------------------------------------------------------------------------------------


def test_same_meaning_dates_amounts_and_qualifiers():
    assert same_meaning("16/07/2025", "16/07/2025 at 15.00 Hrs")
    assert same_meaning("19.11.2026 up to 05:29 PM", "19-11-2026 17:29:00")
    assert same_meaning("Rs. 5000 + 18% GST", "INR 5,000/- (plus GST)")
    assert same_meaning("Bid validity 180 days", "Bid validity 180 days from the last date of submission")
    assert not same_meaning("28.10.2026", "11.11.2026")
    assert not same_meaning("INR 20 Crore", "INR 15 Crore")
    assert not same_meaning("Bid validity 180 days", "Bid validity 120 days")
    assert same_meaning("ISO certificate", "valid ISO certificate")
    # added parties or a new sentence widen a requirement: a change, not a restatement
    assert not same_meaning("Regulatory Commissions / Public or Private Electrical Utilities in India",
                            "Regulatory Commissions / Public or Private Electrical Utilities in India / MOP / CEA / SLDC")
    assert not same_meaning("the value of assignments specified above.",
                            "a CA certificate of the fee received; the fee shall be equal to or more than the value of "
                            "assignments specified above.")


def test_restated_changes_and_fills_are_not_amendments():
    r = _rubric()
    r["tender_meta"]["processing_fee"] = None
    r["corrigenda_changes"] += [
        {"source_file": "ext-1.txt", "before": "28.10.2026", "after": "28-10-2026 17:00:00", "impact": "date"},
        {"source_file": "ext-2.txt", "clause_ref": "Tender fee", "before": "Not stated", "after": "INR 10,000/-",
         "impact": "fee"},
    ]
    r, v = _run(r)
    reasons = sorted(c["drop_reason"] for c in v["dropped_changes"])
    assert reasons == ["fill, not an amendment: the value is already stated in the RFP / a notice",
                       "restated: before and after mean the same"]
    assert len(r["corrigenda_changes"]) == 4


# S2 ---------------------------------------------------------------------------------------------------------------


def test_notices_never_create_changes_or_rows():
    notice = "e-Tender Notice. NIT No. 12. Last date of submission 28.10.2026. EMD Rs. 15,00,000. Turnover 20 Crore."
    assert is_notice("eproc-page.html", notice) and not is_notice("x.pdf", "Corrigendum No. 2: date extended")
    src = _src_with("eproc-page.html", notice)
    assert file_kind("eproc-page.html", src) == "notice" and file_kind("ext-1.txt", src) == "amendment"
    assert file_kind("some-other-file.pdf", src) == "unknown"
    r = _rubric()
    r["corrigenda_changes"].append({"source_file": "eproc-page.html", "before": "Not stated", "after": "EMD Rs. 15,00,000"})
    r["corrigenda_changes"].append({"source_file": "some-other-file.pdf", "before": "x", "after": "new value 42"})
    r["pq_criteria"].append({"id": "PQ-3", "rfp_sl_no": "3", "source_quote": "Last date of submission 28.10.2026. EMD Rs. 15,00,000."})
    r, v = _run(r, src)
    assert not any(c["source_file"] == "eproc-page.html" for c in r["corrigenda_changes"])
    assert any(c["source_file"] == "some-other-file.pdf" for c in r["corrigenda_changes"])  # unknown file: flagged, kept
    assert [d["id"] for d in v["dropped_rows"]] == ["PQ-3"]
    table_like = notice + " Query 1 response: noted. Query 2 response: noted. Query 3 response: noted."
    pages = [{"file": "eproc-page.html", "page": i, "text": table_like, "typed": ""} for i in (1, 2, 3)]
    assert amendment_contexts([("eproc-page.html", pages)], make_settings()) == []  # notices get no amendments call


def test_a_copy_of_the_rfp_is_ignored_entirely(tmp_path: Path, monkeypatch):
    base_text = "\n".join(source_pages().values())
    assert rfp_overlap(base_text[:6000], _shingles(base_text)) >= 0.99
    assert rfp_overlap("Corrigendum 1: the last date is extended to 11.11.2026 for all bidders of this tender. "
                       "All other terms remain unchanged as per the original notice inviting tenders.",
                       _shingles(base_text)) < 0.2
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(rubric_cli, "settings", cfg)
    copy_txt = tmp_path / "RFQ-notice-copy.txt"
    copy_txt.write_text(base_text)
    fixed = dict(json.loads(run_files("1-gemma-nothink")[0]))
    fixed["tender_meta"] = dict(fixed["tender_meta"], original_submission_date="28.10.2026")
    rec = Recorder(lambda body, i: completion(json.dumps(fixed)))
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    out = tmp_path / "out"
    args = ["--rfp", str(pdf), "--amendment", str(copy_txt)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) \
        + ["--out", str(out)]
    rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(cfg, on_call=cb))
    r = json.loads((out / "rubric.json").read_text())
    assert "RFQ-notice-copy.txt" in r["extraction"]["duplicates_removed"]
    assert "RFQ-notice-copy.txt" not in r["tender_meta"]["corrigendum_files"]
    assert "RFQ-notice-copy" not in rec.requests[0]["messages"][1]["content"]


# S3 ---------------------------------------------------------------------------------------------------------------


def test_parent_rows_whose_children_add_up_become_headers():
    r = normalise({"evaluation_method": {"total_technical_marks": 100}, "tq_criteria": [
        {"id": "TQ-5", "rfp_sl_no": "5", "max_marks": 25, "title": "Key personnel"},
        {"id": "TQ-5.1", "rfp_sl_no": "5.1", "max_marks": 10}, {"id": "TQ-5.2", "rfp_sl_no": "5(b)", "max_marks": 15},
        {"id": "TQ-6", "rfp_sl_no": "6", "max_marks": 75}]})
    p = r["tq_criteria"][0]
    assert p["is_group"] is True and p["max_marks"] == 0.0 and p["group_max"] == 25
    from backend.app.rubric.normalise import rubric_problem, tq_groups

    assert sum(tq_groups(r).values()) == 100 and rubric_problem(dict(r, tender_meta={"t": 1}, pq_criteria=[{}])) == ""
    r2 = normalise({"tq_criteria": [{"id": "TQ-5", "rfp_sl_no": "5", "max_marks": 25},
                                    {"id": "TQ-5a", "rfp_sl_no": "5a", "max_marks": 10}]})
    assert "group_mismatch" in r2["tq_criteria"][0] and r2["tq_criteria"][0]["max_marks"] == 25  # both kept, flagged
    r3 = normalise({"tq_criteria": [{"id": "A", "rfp_sl_no": "7", "max_marks": 2.5},
                                    {"id": "B", "rfp_sl_no": "7", "max_marks": 2.5}, {"id": "C", "rfp_sl_no": "7", "max_marks": 20}]})
    assert not any(c.get("is_group") for c in r3["tq_criteria"])  # parts of one criterion, no header


# gating -----------------------------------------------------------------------------------------------------------


def test_pq_rows_verified_only_with_exact_spans_and_their_numbers():
    r = _rubric()
    r["pq_criteria"][0]["requirement"] = "Minimum average annual turnover of INR 25 Crore"  # 25: not in the clause
    r, v = _run(r)
    assert r["pq_criteria"][0]["confidence"]["status"] == "review"
    assert "number_not_in_clause" in r["pq_criteria"][0]["confidence"]["reasons"]
    r = _rubric()
    r, v = _run(r)
    assert r["tq_criteria"][0]["confidence"]["status"] == "verified"
    r = _rubric()
    r["pq_criteria"][1]["source_quote"] = "words that are on no page of this tender at all, nowhere"
    r, v = _run(r)
    assert "no_exact_span" in r["pq_criteria"][1]["confidence"]["reasons"]


def test_unconfirmed_ocr_values_and_total_mismatch_go_to_review():
    src = _sources({6: "read2"})
    for p in src.base:
        if p.page == 6:
            p.text = p.text.replace("Max Marks: 10", "Max Marks: 10⟨?⟩")
            p._n = p._r = ""
    r = _rubric()
    r["tq_criteria"][0]["source_quote"] = "Years in operation Max Marks: 10⟨?⟩"
    r, v = _run(r, src)
    assert "unconfirmed_ocr" in r["tq_criteria"][0]["confidence"]["reasons"]
    r = _rubric()
    r["evaluation_method"]["total_technical_marks"] = 20
    r, v = _run(r)
    # C2: the section total is its own review item; rows whose own marks are printed are not all flagged
    assert "total_mismatch" not in r["tq_criteria"][0]["confidence"]["reasons"]
    assert any(i["item"] == "section total" and i["reasons"] == ["total_mismatch"]
               for i in r["confidence_summary"]["review_items"])
    assert "total_mismatch" in r["field_confidence"]["total_technical_marks"]["reasons"]


def test_changes_meta_and_method_confidence():
    r = _rubric()
    r["corrigenda_changes"].append({"source_file": "ext-2.txt", "clause_ref": "Eligibility clause 1",
                                    "before": "INR 20 Crore", "after": "INR 12 Crore", "impact": "eligibility"})
    r, v = _run(r)
    conf = [c["confidence"] for c in r["corrigenda_changes"]]
    assert [c["status"] for c in conf[:4]] == ["verified"] * 4
    assert set(conf[4]["reasons"]) == {"amendment_text_not_found", "change_not_applied"}
    fc = r["field_confidence"]
    assert fc["final_submission_date"]["status"] == "verified" and fc["original_submission_date"]["status"] == "verified"
    assert fc["type"]["status"] == "verified" and fc["min_technical_score"]["status"] == "verified"
    r = _rubric()
    r["tender_meta"].update(original_submission_date="07.10.2026", tender_fee="INR 10,000/-", emd_amount="INR 9,99,999",
                            field_sources={"tender_fee": [{"file": "rfp.pdf", "value": "10,000"},
                                                          {"file": "ext-1.txt", "value": "12,000"}]})
    r, v = _run(r)
    fc = r["field_confidence"]
    assert fc["original_submission_date"]["reasons"] == ["schedule_mismatch"]  # the start date, not the deadline
    assert "conflict" in fc["tender_fee"]["reasons"]
    assert "emd_amount" not in fc  # an amount on no page was nulled, so there is nothing to gate
    cs = r["confidence_summary"]
    assert cs["total"]["review"] == len(cs["review_items"]) and cs["top_reasons"]


def test_confidence_on_the_real_bakeoff_answers_is_calibrated():
    from backend.app.rubric.validate import Sources, validate

    r = normalise(json.loads(run_files("1-gemma-nothink")[0]))
    validate(r, Sources(base_pages(), amendments()))
    items = {(i["section"], i["item"]): i["reasons"] for i in r["confidence_summary"]["review_items"]}
    assert items[("tender details", "original_submission_date")] == ["schedule_mismatch"]  # the known model error
    assert all(c["confidence"]["status"] == "verified" for c in r["pq_criteria"])  # correct rows are not flagged
    assert r["confidence_summary"]["total"]["verified"] >= 25


def test_report_and_metrics_carry_the_review_list(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    monkeypatch.setattr(rubric_cli, "settings", cfg)
    rec = Recorder(lambda body, i: completion(run_files("1-gemma-nothink")[0]))
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    out = tmp_path / "out"
    args = ["--rfp", str(pdf)] + sum((["--amendment", str(p)] for p in amendment_paths()), []) + ["--out", str(out)]
    rubric_cli.main(args, gateway_factory=lambda cb: rec.gateway(cfg, on_call=cb))
    m = json.loads((out / "metrics.json").read_text())
    assert m["counts"]["confidence"]["total"]["verified"] > 0 and "review_items" not in m["counts"]["confidence"]
    with pymupdf.open(out / "rubric-report.pdf") as doc:
        text = "\n".join(p.get_text() for p in doc)
    assert "Needs review" in text and "need review" in text


def test_found_by_the_smoke_numbers_on_adjacent_lines_pq_page_and_structured_values():
    from backend.app.rubric.confidence import _digits, _text_found, number_ok, _values
    from backend.app.rubric.validate import Sources, validate

    ct = "Max Marks: 20 \n10 marks for: One (1) project of INR 6 Crore"
    assert number_ok("20", ct, _digits(ct), _values(ct)) and number_ok("10", ct, _digits(ct), _values(ct))
    assert not number_ok("2010", ct, _digits(ct), _values(ct))
    # the same criterion wording printed in the eligibility table (p.10) and the technical table (p.11)
    r = normalise(json.loads(run_files("1-gemma-nothink")[0]))
    r["pq_criteria"][2]["rfp_page"] = "p.12"  # a misleading citation pulls towards the technical table
    validate(r, Sources(base_pages(), amendments()))
    assert r["pq_criteria"][2]["rfp_page"] == "p.10" and r["pq_criteria"][2]["confidence"]["status"] == "verified"
    pages = Sources(base_pages(), []).base
    assert _text_found("Patna", pages) and not _text_found("Lucknow", pages)
    r2 = _rubric()
    r2["tender_meta"]["location"] = {"state": "Nowhere-state", "district": "Atlantis"}
    r2, v2 = _run(r2)
    assert r2["field_confidence"]["location"]["reasons"] == ["inferred_no_evidence"]


def test_a_change_whose_after_is_a_comment_not_a_value_is_dropped():
    r = _rubric()
    r["corrigenda_changes"].append({"source_file": "ext-2.txt", "clause_ref": "Schedule", "impact": "date",
                                    "after": "Technical opening date: [Not specified in text, but implies extension]"})
    r, v = _run(r)
    assert not any("Not specified" in str(c.get("after")) for c in r["corrigenda_changes"])
    assert any("no new value" in str(d.get("drop_reason")) for d in v["dropped_changes"])
