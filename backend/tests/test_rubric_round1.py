"""Benchmark round 1 fixes (F1-F6) and the new defaults. Mocked HTTP only."""
from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from backend.app import settings as settings_module
from backend.app.rubric.extract import (IMAGE_NOTE, SECTION_INSTRUCTIONS, build_context, build_section_contexts,
                                        extract_rubric, tq_page_images)
from backend.app.rubric.normalise import normalise
from backend.app.rubric.repair import clause_runs, missing_clause_numbers, validation_gaps
from backend.app.rubric.validate import Page, Sources
from rubric_helpers import Recorder, amendments, base_pages, bihar_like_pdf, completion, make_settings, run_files
from test_rubric_modes import DETAILS, PQ, TQ, _section_of
from test_rubric_validate import _rubric, _run, _sources


def test_defaults_are_the_round1_winner():
    s = settings_module.Settings.from_env()
    assert (s.rubric_mode, s.rubric_first_think, s.rubric_repair, s.rubric_tq_images) == ("sectioned", False, False, True)


# F1 ---------------------------------------------------------------------------------------------------------------


def test_original_opening_date_from_the_change_chain_or_the_final_date():
    r, v = _run(_rubric())
    assert r["tender_meta"]["original_bid_open_date"] == "30.10.2026"  # earliest 'before' of the opening chain
    r = normalise({"tender_meta": {"final_bid_open_date": "14.12.2026"}, "corrigenda_changes": []})
    assert r["tender_meta"]["original_bid_open_date"] == "14.12.2026"  # no amendment changes it
    r = normalise({"tender_meta": {"final_bid_open_date": "14.12.2026", "original_bid_open_date": "01.12.2026"}})
    assert r["tender_meta"]["original_bid_open_date"] == "01.12.2026"  # the model's own value is kept
    r = _rubric()
    r["tender_meta"]["original_bid_open_date"] = "13.11.2026"
    r, v = _run(r)
    # an amended date taken for the original one is put back to the date the RFP prints; the model's value is kept beside it
    assert r["tender_meta"]["original_bid_open_date"] == "30.10.2026" and r["tender_meta"]["original_bid_open_date_by_model"] == "13.11.2026"


def test_details_prompt_asks_for_the_original_opening_date_and_the_new_rules():
    instr = SECTION_INSTRUCTIONS["details"]
    for phrase in ("never the publication or issue date", "original_bid_open_date",
                   "restates the tender's own details is not an amendment", "use the tender document's value",
                   "Never fill a field the documents do not state"):
        assert phrase in instr
    assert "COMPLETE clause text up to the next numbered clause" in SECTION_INSTRUCTIONS["pq"]


# F2 ---------------------------------------------------------------------------------------------------------------


def test_restated_details_are_not_changes():
    r = _rubric()
    r["corrigenda_changes"] += [
        {"source_file": "ext-1.txt", "before": "", "after": "71000", "impact": "boq"},
        {"source_file": "ext-1.txt", "before": "28.10.2026", "after": "28.10.2026", "impact": "date"},
        {"source_file": "portal.html", "before": "Tender fee 1,180", "after": "INR 10,000/- (Rupees Ten Thousand only)",
         "impact": "eligibility"},
    ]
    src = _sources()
    portal = "Tender portal page. Tender fee INR 10,000/-."
    src.amendments.append(("portal.html", [Page("portal.html", 1, portal, portal, "digital", "amendment")]))
    r, v = _run(r, src)
    reasons = sorted(c["drop_reason"] for c in v["dropped_changes"])
    assert reasons == ["notice without amendment wording: a source of tender details, not an amendment",
                       "restated: before and after mean the same"]
    # R3: an entry with an empty 'before' is never dropped for that alone; it is flagged instead
    assert any(c["after"] == "71000" for c in r["corrigenda_changes"])
    assert any("'after' value is not in ext-1.txt" in w["message"] for w in v["warnings"])


# F3 ---------------------------------------------------------------------------------------------------------------


def test_publication_date_as_original_deadline_triggers_one_details_retry():
    r = _rubric()
    r["tender_meta"]["original_submission_date"] = "07.10.2026"
    r, v = _run(r)
    r["validation"] = v
    gaps = validation_gaps(r, _sources())
    assert list(gaps) == ["details"] and "deadline line gives 28.10.2026" in gaps["details"][0]


# F4 ---------------------------------------------------------------------------------------------------------------


def test_values_not_in_any_document_are_nulled():
    r = _rubric()
    r["tender_meta"].update(bid_validity_days=180, tender_fee="INR 10,000/-", emd_amount="INR 5,00,000")
    r, v = _run(r)
    assert r["tender_meta"]["bid_validity_days"] is None and r["tender_meta"]["emd_amount"] is None
    assert r["tender_meta"]["tender_fee"] == "INR 10,000/-"  # printed on p.2
    assert v["nulled_fields"] == {"bid_validity_days": 180, "emd_amount": "INR 5,00,000"}
    assert sum(1 for w in v["warnings"] if w["check"] == "value_not_in_documents") == 2


# F5 ---------------------------------------------------------------------------------------------------------------


def test_amended_row_evidence_is_found_in_the_amendment_and_cited_there():
    am = ("[Corrigendum published 01-11-2026]\nClause 1 is replaced by: Minimum average annual turnover of INR 15 Crore "
          "over the previous three financial years (FY 2023-24, 2024-25, 2025-26).")
    src = _sources()
    src.amendments.append(("corr-1.txt", [Page("corr-1.txt", 1, am, am, "digital", "amendment")]))
    r = _rubric()
    r["pq_criteria"][0].update(source_quote="Minimum average annual turnover of INR 15 Crore over the previous three "
                                            "financial years (FY 2023-24, 2024-25, 2025-26)", amended_by="corr-1.txt",
                               numeric_rule={"min_value": 15, "unit": "INR_Cr"})
    r, v = _run(r, src)
    row = next(x for x in v["rows"] if x["id"] == "PQ-1")
    assert row["evidence_status"] == "found_in_amendment" and r["pq_criteria"][0]["rfp_page"] == "corr-1.txt p.1"
    assert not [w for w in v["warnings"] if w["row"] == "PQ-1" and w["check"] in ("evidence_missing", "value_not_in_source")]


def test_rows_found_nowhere_get_a_targeted_pq_retry_naming_them():
    r = _rubric()
    r["pq_criteria"][1]["source_quote"] = "The bidder must hold ISO 27001 and ISO 9001 certificates as on bid date."
    r, v = _run(r)
    r["validation"] = v
    gaps = validation_gaps(r, _sources())
    assert "PQ-2" in gaps["pq"][0] and "apply an amendment only to the clause it names" in gaps["pq"][0]


def test_missing_clause_numbers_dotted_and_parenthesised():
    text = "3. Eligibility\n3.1 Turnover\n3.2 Net worth\n3.3 Projects\n3.4 ISO\n3.5 Staff\n4.1 Scope\n"
    pages = [Page("f.pdf", 5, text, text, "digital", "rfp")]
    rows = [{"rfp_sl_no": s} for s in ("3.1", "3.3", "3.4")]
    assert missing_clause_numbers(rows, pages) == ["3.2", "3.5"]
    text2 = "7.2 Experience\n(1) one project\n(2) two projects\n(3) three projects\n"
    pages2 = [Page("f.pdf", 9, text2, text2, "digital", "rfp")]
    assert missing_clause_numbers([{"rfp_sl_no": "7.2(1)"}, {"rfp_sl_no": "7.2(2)"}], pages2) == ["3"]
    assert ["1", "2", "3"] in clause_runs(pages2)
    # unrelated numbering (section headings) is not taken for the table
    assert missing_clause_numbers([{"rfp_sl_no": "1"}, {"rfp_sl_no": "2"}], pages) == []


# F6 ---------------------------------------------------------------------------------------------------------------


def test_tq_section_sends_bounded_page_images_with_the_authority_note(tmp_path: Path):
    pdf = bihar_like_pdf(tmp_path / "Bihar-ITES-RFP.pdf")
    with pymupdf.open(pdf) as d:
        pages = [{"file": pdf.name, "page": i + 1, "text": p.get_text(), "typed": p.get_text(), "method": "digital",
                  "path": str(pdf)} for i, p in enumerate(d)]
    images = tq_page_images(pages)
    assert 1 <= len(images) <= 4 and all(u.startswith("data:image/jpeg;base64,") for _, u in images)
    labels = [lab for lab, _ in images]
    assert "[Bihar-ITES-RFP.pdf p.11]" in labels and "[Bihar-ITES-RFP.pdf p.12]" in labels
    cfg = make_settings(rubric_mode="sectioned", rubric_first_think=False, rubric_tq_images=True)
    rec = Recorder(lambda body, i: completion(json.dumps({"details": DETAILS, "pq": PQ, "tq": TQ}[_section_of_any(body)])))
    with rec.gateway(cfg) as gw:
        extract_rubric(gw, build_context(pages, amendments(), cfg), cfg, build_section_contexts(pages, amendments(), cfg))
    tq_req = next(b for b in rec.requests if _section_of_any(b) == "tq")
    content = tq_req["messages"][1]["content"]
    assert isinstance(content, list) and IMAGE_NOTE in content[0]["text"]
    assert sum(1 for c in content if c["type"] == "image_url") == len(images)
    others = [b for b in rec.requests if _section_of_any(b) != "tq"]
    assert all(isinstance(b["messages"][1]["content"], str) for b in others)  # images only for the tq section


def _section_of_any(body: dict) -> str:
    content = body["messages"][1]["content"]
    if isinstance(content, list):
        content = content[0]["text"]
    return _section_of({"messages": [None, {"content": content}]})


def test_image_size_is_bounded(tmp_path: Path):
    import base64

    pdf = bihar_like_pdf(tmp_path / "r.pdf")
    with pymupdf.open(pdf) as d:
        pages = [{"file": pdf.name, "page": i + 1, "text": p.get_text(), "path": str(pdf)} for i, p in enumerate(d)]
    _, url = tq_page_images(pages)[0]
    img = pymupdf.Pixmap(base64.b64decode(url.split(",", 1)[1]))
    assert max(img.width, img.height) <= 1601
    assert run_files("1-gemma-nothink") and base_pages() and Sources(base_pages(), amendments())


def test_f4_is_format_insensitive_and_only_nulls_values_absent_in_every_form():
    """Regression: a date written differently on the portal page, and an amount inside 'Rs. 5000 + 18% GST =
    Rs.5900', were nulled although present."""
    portal = ("<html><body><td>Bid Opening Date</td><td>04-Dec-2026 04:00 PM</td>"
              "<td>Tender Fee</td><td>Rs. 5000 + 18% GST = Rs.5900</td></body></html>")
    src = _sources()
    src.amendments.append(("portal.txt", [Page("portal.txt", 1, portal, portal, "digital", "amendment")]))
    for opening in ("04-Dec-2026 04:00 PM", "04.12.2026", "4th December 2026", "2026-12-04", "04/12/2026"):
        for fee in ("Rs. 5900", "INR 5,900/-", "5900"):
            r = _rubric()
            r["tender_meta"].update(original_bid_open_date=opening, tender_fee=fee)
            r, v = _run(r, src)
            assert r["tender_meta"]["original_bid_open_date"] == opening, (opening, v["nulled_fields"])
            assert r["tender_meta"]["tender_fee"] == fee and "tender_fee" not in v["nulled_fields"]
    r = _rubric()
    r["tender_meta"].update(original_bid_open_date="05-Dec-2026", tender_fee="Rs. 5800")
    r, v = _run(r, src)
    assert v["nulled_fields"] == {"original_bid_open_date": "05-Dec-2026", "tender_fee": "Rs. 5800"}
