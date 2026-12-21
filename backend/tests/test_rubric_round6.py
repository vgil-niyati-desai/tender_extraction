"""Round 6: confidence calibration (C1-C8) - review only what is likely wrong. Mocked / offline only."""
from __future__ import annotations

import datetime as dt

from backend.app.rubric.classify import is_notice
from backend.app.rubric.confidence import _numbers_ok, _slab_marks_by_labels
from backend.app.rubric.evidence import snap_quote
from backend.app.rubric.normalise import normalise
from backend.app.rubric.validate import Page, Sources, same_value, schedule, validate
from rubric_helpers import amendments, base_pages
from test_rubric_validate import _rubric, _run, _sources

D = dt.date


def _src_with(name: str, text: str, src=None):
    src = src or _sources()
    src.amendments.append((name, [Page(name, 1, text, text, "digital", "amendment")]))
    return src


def test_c1_group_header_is_not_restored_and_unprinted_sub_numbers_take_the_criterion_number():
    import json
    from rubric_helpers import run_files

    r = json.loads(run_files("1-gemma-nothink")[0])
    tq6 = next(c for c in r["tq_criteria"] if c["rfp_sl_no"] == "6")
    r["tq_criteria"] += [dict(tq6, id=f"TQ-6.{i}", rfp_sl_no=f"6.{i}", max_marks=m, title=t)
                         for i, (m, t) in enumerate([(5, "Project Manager"), (5, "AI/ML"), (3, "Backend"), (2, "OCR")], 1)]
    r = normalise(r)
    v = validate(r, Sources(base_pages(), amendments()))
    header = next(c for c in r["tq_criteria"] if c["id"] == "TQ-6")
    assert header["is_group"] and header["max_marks"] == 0.0 and header["group_max"] == 15
    subs = [c for c in r["tq_criteria"] if c.get("sub_no")]
    assert [c["rfp_sl_no"] for c in subs] == ["6"] * 4 and [c["sub_no"] for c in subs] == ["6.1", "6.2", "6.3", "6.4"]
    assert sum(c["max_marks"] for c in r["tq_criteria"]) == 100 and v["status"] == "complete"


def test_c2_total_mismatch_is_one_section_item_not_every_row():
    r = _rubric()
    r["evaluation_method"]["total_technical_marks"] = 20
    r, v = _run(r)
    items = r["confidence_summary"]["review_items"]
    assert any(i["item"] == "section total" for i in items)
    assert all("total_mismatch" not in c["confidence"]["reasons"] for c in r["tq_criteria"])


def test_c3_exact_spans_without_clause_boundaries_are_enough():
    r = _rubric()
    r["pq_criteria"][1]["rfp_sl_no"] = "9"  # no clause '9' printed: boundaries cannot be located
    r, v = _run(r)
    row = r["pq_criteria"][1]
    assert row.get("source_spans") and not row.get("clause_text") and row["confidence"]["status"] == "verified"


def test_c4_only_changes_to_an_existing_rows_value_must_show_in_the_row():
    r = _rubric()
    r["corrigenda_changes"] += [
        {"source_file": "ext-2.txt", "clause_ref": "Technical Specification - Lens (Sr No 2)", "before": "3.6mm",
         "after": "4mm or better", "impact": "technical"},
        {"source_file": "ext-2.txt", "clause_ref": "Annexure-D format", "before": "old", "after": "new format",
         "impact": "eligibility"},
        {"source_file": "ext-2.txt", "clause_ref": "Eligibility clause 1", "before": "INR 20 Crore",
         "after": "INR 12 Crore", "impact": "eligibility"},
        {"source_file": "ext-2.txt", "clause_ref": "Eligibility clause 1", "before": "INR 25 Crore",
         "after": "INR 20 Crore", "impact": "eligibility"},
    ]
    r, v = _run(r)
    conf = {c["after"]: c["confidence"]["reasons"] for c in r["corrigenda_changes"]}
    assert "change_not_applied" not in conf["4mm or better"] and "change_not_applied" not in conf["new format"]
    assert "change_not_applied" in conf["INR 12 Crore"]
    assert "change_not_applied" not in conf["INR 20 Crore"]  # the row carries it: applied by meaning


def test_c5_code_finds_meta_evidence_itself():
    r = _rubric()
    r["tender_meta"].update(tender_fee="Rs. 10,000", field_sources={})  # no model quote at all
    r, v = _run(r)
    assert r["field_confidence"]["tender_fee"]["status"] == "verified"
    assert same_value("6 months", "180 days") and same_value("Rs. 1,000/-", "1,180")
    assert same_value("Rs. 1000 + 18% GST", "Rs. 1180") and not same_value("120 days", "180 days")


def test_c6_notice_wording_is_read_in_the_heading_area_and_fills_are_not_changes():
    menu = "e-Procurement portal\nTender details page\n" + ("Tender ID 1234 fee 500. " * 30) + \
        "\nMenu: Home | Corrigendum | Results | Archive"
    assert is_notice("eproc_page.html", menu)
    assert not is_notice("notice.pdf", "OFFICE OF THE COMMISSIONER\nCORRIGENDUM NO. 2\nThe last date is extended.")
    portal = "Tender portal page. Tender Fee Rs. 10,000. Bid opening 30-10-2026."
    src = _src_with("portal-copy.pdf", portal + " Corrigendum issued earlier remains valid.")
    r = _rubric()
    r["corrigenda_changes"].append({"source_file": "ext-1.txt", "before": "", "after": "INR 10,000/-", "impact": "fee"})
    r["tender_meta"]["tender_fee"] = "INR 10,000/-"
    r, v = _run(r, src)
    assert any(c["drop_reason"].startswith("fill: equals the tender detail") for c in v["dropped_changes"])


def test_c7_an_unamended_row_reprinted_in_a_corrigendum_cites_the_rfp():
    reprint = ("Corrigendum-1. Existing clause: The bidder must hold a valid ISO/IEC 27001 certificate. "
               "Amended clause: unchanged.")
    src = _src_with("Corrigendum-1.pdf", reprint)
    r = _rubric()
    r["pq_criteria"][1]["amended_by"] = "Corrigendum-1.pdf"
    r, v = _run(r, src)
    assert r["pq_criteria"][1]["rfp_page"] == "p.6"


def test_c8_dates_next_to_their_own_label_prose_schedules_and_extensions():
    prose = ("The Proposals must be uploaded on the e-procurement portal no later than:\nDate: 03/10/2025\n"
             "The Proposals will be opened online by the Client's Evaluation Committee at the date and time indicated "
             "below.\nDate: 06/10/2025")
    assert schedule(prose) == {"submission": [D(2025, 10, 3)], "opening": [D(2025, 10, 6)]}
    ext = "The due date of opening of Enquiry No. 369 is extended from 07.12.2026 to 22.12.2026."
    assert schedule(ext) == {"opening": [D(2026, 12, 7), D(2026, 12, 22)]}
    fy = "Financial year 2026-27. The due date of opening of bids is 07.12.2026."
    assert schedule(fy) == {"opening": [D(2026, 12, 7)]}  # 'financial year' is not a financial-bid opening
    r = _rubric()
    r["tender_meta"]["original_bid_open_date"] = "28.10.2026"  # a real date, but the deadline, not the opening
    r, v = _run(r)
    assert r["field_confidence"]["original_bid_open_date"]["reasons"] == ["schedule_mismatch"]
    r = _rubric()
    r, v = _run(r)
    assert r["field_confidence"]["original_bid_open_date"]["status"] == "verified"
    assert r["field_confidence"]["final_bid_open_date"]["status"] == "verified"


def test_number_checks_tolerate_formats_and_ocr_html():
    assert _numbers_ok("as on 31st March 2026 for FY 22-23, 2023-2024; Rs. 5 Lakh", "31.03.2026", "2022-23", "2023–24",
                       500000)
    assert not _numbers_ok("Max Marks: 20 \n10 marks", "2010")
    page = Page("ocr.pdf", 3, "<tr><td>4</td><td>The bidder must have issued a minimum of 5,00,000 (Five Lakh) "
                              "blockchain-based certificates cumulatively</td><td>&gt;= 500000 = 05 Marks</td></tr>",
                "", "read2", "rfp")
    res = snap_quote("The bidder must have issued a minimum of 5,00,000 (Five Lakh) blockchain-based certificate", [page])
    assert res and res["spans"][0]["text"] in page.text


def test_slab_marks_must_sit_next_to_their_labels():
    row = {"clause_text": "Quality certifications Max Marks: 5. ISO 9001 - 3 marks; ISO 27001 - 2 marks",
           "slabs": [{"label": "ISO 9001", "marks": 3}, {"label": "ISO 27001", "marks": 2}]}
    assert _slab_marks_by_labels(row)
    row["slabs"][0]["marks"] = 5
    assert not _slab_marks_by_labels(row)
